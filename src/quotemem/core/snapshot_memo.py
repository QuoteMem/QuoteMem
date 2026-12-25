"""Process-wide memos of decoded memory snapshots and their unit vectors.

Every Add and Search view decodes the head snapshot of each memory of its scope
(``RecallSnapshot`` keeps ``snapshot_json``, the canonical text), and every
nomination, novelty and dense score divides each head's embedding by its norm.
Each view used to repeat both for every head of the scope, so an Add cost time
linear in its user's history several times over: in a 10-user LoCoMo run
(fixed provider) decoding alone was 8% of the service's CPU.

A snapshot is a pure function of its canonical text and a unit vector of its
embedding, so both are remembered here:

- ``decoded_snapshot`` keeps at most ``SNAPSHOT_MEMO_SIZE`` decoded snapshots by
  their exact text. Projection rows keep the same text object while their
  head is unchanged, so a lookup hashes it once. Every view reads all heads of
  its scope in turn, so a scope with more heads than the memo holds would make
  any recency eviction miss on every read (a single-user chain past 4,096
  memories did, and its service's memory ran away). The memo therefore evicts
  only snapshots not read for ``_STALE_READS`` reads, sweeps for them at most
  once per ``_SWEEP_INTERVAL`` refused admissions, and otherwise decodes
  without keeping: an oversized scope then hits for the heads it holds.
- ``snapshot_unit`` keeps the unit vector of a decoded snapshot for as long as
  that very snapshot object lives (``IdentityMemo``).

A privacy epoch change empties both memos (``clear_snapshot_memos``). A forget's
privacy publish changes the epoch twice or more, and each change used to throw
away the decoding and unit vector of every memory the forget left alone: its own
checks then decoded the whole store again, 11 of 60 seconds of one confirmation
over 18,000 memories. A decoding depends on its text alone, so a publish names
the texts its root still carries (``keeping_published``) and the change drops
exactly the others: nothing decoded from a text the published root no longer
holds outlives the publish, and nothing the root holds is decoded twice.

Callers must treat returned snapshots as read-only, as every view already had
to: one decoded snapshot was already shared by all readers of its view.
"""

from __future__ import annotations

import hashlib
import threading
from array import array
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from operator import countOf
from typing import Any, Final, cast

from pydantic_core import from_json

from quotemem.core import privacy_epoch
from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.gc_safe import IdentityMemo
from quotemem.core.identity import canonical_json, vector_encodings
from quotemem.core.vector_score import UnitArray, UnitRows, UnitVector, unit_array, unit_vector

SNAPSHOT_MEMO_SIZE: Final = 131072
"""Decoded snapshots kept per process; each holds its embedding (about 38 KiB at 1024).

A full memo holds about 4.8 GiB. At 4,096 a single scope of 12.9k memories (during a
deployment run) decoded about 8.8k heads again on every view of it, roughly 0.25-0.5 ms
each. 32,768 held the largest scopes until a single textual user passed 59k memories
(during a deployment run) and every Search decoded its overflow again; 131,072 holds it.
"""

_SWEEP_INTERVAL: Final = SNAPSHOT_MEMO_SIZE // 8
"""Refused admissions between two sweeps of a full memo."""

_STALE_READS: Final = 16 * SNAPSHOT_MEMO_SIZE
"""Memo reads after its last read that make a kept snapshot evictable.

A scope's views read each of its heads once per pass, so a head of a scope
with fewer heads than this is read again before it turns stale; a head
replaced by a newer version is never read again and leaves at a sweep.
"""

_decoded: dict[str, list[MemorySnapshotV2 | int]] = {}
"""Each kept text's ``[snapshot, memo read count at its last read]``."""
_decoded_lock = threading.Lock()
_reads = 0
_refused = 0
_units: IdentityMemo[MemorySnapshotV2, UnitVector] = IdentityMemo()
_arrays: IdentityMemo[MemorySnapshotV2, UnitArray] = IdentityMemo()


_VECTOR_KEY: Final = '"embedding":['
"""How the vector starts in canonical text; no string value holds it, whose quotes are escaped."""

_STORED_VECTOR_KEY: Final = '\\"embedding\\": ['
"""How it starts in the ``snapshot`` column, which holds the snapshot's JSON text as one JSON
string with a space after every separator."""


@dataclass(frozen=True, slots=True)
class StoredSnapshot:
    """One stored snapshot whose text is proven against its ``content_hash``.

    The vector is most of a snapshot's text and nothing of what the start's audits read, so
    it stays text until `numbers` is asked for.

    Attributes:
        text: The canonical text; its SHA-256 is the version's ``content_hash``.
        fields: Every field, with an empty list in the place of the vector.
        vector: Where the vector's numbers start and end in ``text``.
    """

    text: str
    fields: dict[str, Any]
    vector: tuple[int, int]

    @classmethod
    def read(cls, column: str, digest: str) -> StoredSnapshot | None:
        """Prove the text of a ``snapshot`` column against the digest stored beside it.

        Args:
            column: The column's text, as the storage holds it.
            digest: The row's ``content_hash``.

        Returns:
            The proven snapshot, or None when the text is not the stored spelling of canonical
            JSON with this digest: a sealed version, or a damaged one. The ordinary reader
            then decides.
        """
        start = column.find(_STORED_VECTOR_KEY) + len(_STORED_VECTOR_KEY)
        end = column.find("]", start)
        if start < len(_STORED_VECTOR_KEY) or end < 0:
            return None
        spelled = column[start:end]
        numbers = spelled.replace(", ", ",")
        try:
            fields = from_json(from_json(column[:start] + column[end:], cache_strings=False),
                               cache_strings=False)
            head, key, tail = canonical_json(fields).partition(_VECTOR_KEY)
            text = f"{head}{key}{numbers}{tail}"
            proven = key and hashlib.sha256(text.encode("utf-8")).hexdigest() == digest
        except (TypeError, ValueError):
            return None
        if not proven:
            return None
        first = len(head) + len(key)
        return cls(text, fields, (first, first + len(numbers)))

    def numbers(self) -> list[float] | None:
        """Decode the vector, or return None when its text is not the canonical one of floats."""
        first, last = self.vector
        text = f"[{self.text[first:last]}]"
        numbers: list[float] = from_json(text)
        if countOf(map(type, numbers), float) != len(numbers):
            return None
        with vector_encodings():  # the one that spells a vector fast
            return numbers if canonical_json(numbers) == text else None

    def states(self, snapshot: MemorySnapshotV2) -> bool:
        """Whether a snapshot validated from ``fields`` and ``numbers`` is what the text says:
        no field left out, no value of another type."""
        values = snapshot.model_dump(mode="json", exclude={"embedding"})
        values["embedding"] = []
        first, last = self.vector
        return canonical_json(values) == self.text[:first] + self.text[last:]

    @property
    def size(self) -> int:
        """Estimated bytes of ``fields`` with the vector as packed doubles."""
        first, last = self.vector
        return 8 * (self.text.count(",", first, last) + 1) + 3 * (len(self.text) - last + first)


class ProjectionSnapshots:
    """Carry the exact canonical bytes proved by revision validation into a cold root."""

    def __init__(self) -> None:
        self._by_text: dict[str, MemorySnapshotV2] = {}
        self._by_hash: dict[str, str] = {}
        self._stored: dict[str, StoredSnapshot] = {}

    def expect(self, digest: str, stored: StoredSnapshot) -> None:
        """Name the proven text of the revision validated next, whose vector was decoded once."""
        self._stored[digest] = stored

    def prove(self, snapshot: MemorySnapshotV2, digest: str) -> None:
        """Require the digest of a validated snapshot, encoding its vector only when no proven
        text states it.

        Raises:
            ValueError: When ``digest`` is not the snapshot's.
        """
        stored = self._stored.pop(digest, None)
        if stored is not None and stored.states(snapshot):
            text = stored.text
        else:
            text = canonical_json(snapshot)
            if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
                raise ValueError("content_hash is not the snapshot digest")
        self._by_text[text] = snapshot
        self._by_hash[digest] = text

    def text(self, digest: str) -> str:
        """Return the canonical bytes just checked for this revision."""
        return self._by_hash[digest]

    @contextmanager
    def projecting(self) -> Iterator[None]:
        """Limit reuse to the synchronous projection of this batch of validated rows."""
        token = _projecting.set(self)
        try:
            yield
        finally:
            _projecting.reset(token)

    @classmethod
    def proved(cls, text: str, digest: str) -> MemorySnapshotV2 | None:
        """Match both the canonical text and the content hash before reusing a model."""
        batch = _projecting.get()
        if batch is not None and batch._by_hash.get(digest) == text:
            return batch._by_text[text]
        return None


_projecting: ContextVar[ProjectionSnapshots | None] = ContextVar("projecting", default=None)


def decoded_snapshot(snapshot_json: str) -> MemorySnapshotV2:
    """Return the snapshot that canonical text decodes to, decoding it at most once while kept.

    Args:
        snapshot_json (str): A head's stored canonical snapshot text.

    Returns:
        MemorySnapshotV2: Its decoded snapshot, shared read-only.

    Raises:
        ValidationError: When the text is not a valid snapshot.
    """
    global _reads
    # The count is advisory: a lost increment under concurrent readers only
    # delays an eviction.
    _reads += 1
    entry = _decoded.get(snapshot_json)
    if entry is not None:
        entry[1] = _reads
        return cast(MemorySnapshotV2, entry[0])
    snapshot = MemorySnapshotV2.model_validate_json(snapshot_json)
    remember_snapshot(snapshot_json, snapshot)
    return snapshot


def remember_snapshot(snapshot_json: str, snapshot: MemorySnapshotV2) -> None:
    """Keep a snapshot just decoded from exactly ``snapshot_json``, when the memo has room.

    Args:
        snapshot_json (str): The canonical text.
        snapshot (MemorySnapshotV2): What that text decodes to.
    """
    global _refused
    evicted: list[list[MemorySnapshotV2 | int]] = []
    with _decoded_lock:
        if len(_decoded) >= SNAPSHOT_MEMO_SIZE:
            if _refused < _SWEEP_INTERVAL:
                _refused += 1
                return
            _refused = 0
            oldest = _reads - _STALE_READS
            for key, entry in list(_decoded.items()):
                if cast(int, entry[1]) < oldest:
                    evicted.append(_decoded.pop(key))
            if len(_decoded) >= SNAPSHOT_MEMO_SIZE:
                return
        _decoded[snapshot_json] = [snapshot, _reads]
    # Released outside the lock: a dying snapshot runs the unit memo's callback.
    evicted.clear()


def snapshot_unit(snapshot: MemorySnapshotV2) -> UnitVector:
    """Return the unit vector of a snapshot's embedding, computed once per snapshot object.

    Args:
        snapshot (MemorySnapshotV2): A content-bearing snapshot.

    Returns:
        UnitVector: The exact ``unit_vector(snapshot.embedding)`` values in
            immutable packed float64 storage.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a zero or non-finite embedding, as
            ``unit_vector`` raises.
    """
    unit = _units.recall(snapshot)
    if unit is None:
        unit = unit_vector(snapshot.embedding)
        _units.remember(snapshot, unit)
    return unit


def remember_unit(snapshot: MemorySnapshotV2, vector: array[float]) -> None:
    """Keep the unit vector of a snapshot whose embedding the caller already holds packed.

    Args:
        snapshot (MemorySnapshotV2): A content-bearing snapshot.
        vector (array): Its embedding as packed doubles.
    """
    _units.remember(snapshot, unit_vector(memoryview(vector)))


def snapshot_unit_array(snapshot: MemorySnapshotV2) -> UnitArray:
    """Return `snapshot_unit` as a read-only float64 array, converted once per snapshot object.

    Args:
        snapshot (MemorySnapshotV2): A content-bearing snapshot.

    Returns:
        numpy.ndarray: ``unit_array(snapshot_unit(snapshot))``, to stack into ``UnitRows``.
    """
    array = _arrays.recall(snapshot)
    if array is None:
        array = unit_array(snapshot_unit(snapshot))
        _arrays.remember(snapshot, array)
    return array


def snapshot_rows(snapshots: Sequence[MemorySnapshotV2]) -> UnitRows:
    """Stack the unit vectors of content-bearing snapshots, in order, for batched cosines.

    Args:
        snapshots (Sequence[MemorySnapshotV2]): Snapshots that are not erased.

    Returns:
        UnitRows: Their unit vectors, scored by one product per query.
    """
    return UnitRows([snapshot_unit(snapshot) for snapshot in snapshots],
                    [snapshot_unit_array(snapshot) for snapshot in snapshots])


_published: ContextVar[Callable[[], Iterable[str]] | None] = ContextVar(
    "published_snapshots", default=None)


@contextmanager
def keeping_published(texts: Callable[[], Iterable[str]]) -> Iterator[None]:
    """Let the privacy epoch changes of the ``with`` body keep the decodings a root carries.

    The store's read model publishes a privacy root and then changes the epoch. Inside this
    body ``clear_snapshot_memos`` keeps the snapshots decoded from exactly the texts
    ``texts`` yields, with their unit vectors, and drops every other one; outside it, and
    for every other epoch change, it drops them all.

    Args:
        texts: Yields the canonical snapshot text of every version the published root
            carries, read when the epoch changes.
    """
    token = _published.set(texts)
    try:
        yield
    finally:
        _published.reset(token)


def clear_snapshot_memos() -> None:
    """Forget every kept snapshot and unit vector, but those of the texts a privacy publish
    still carries (`keeping_published`)."""
    global _refused, _reads
    texts = _published.get()
    kept: dict[str, list[MemorySnapshotV2 | int]] = {}
    with _decoded_lock:
        if texts is not None:
            for text in texts():
                entry = _decoded.get(text)
                if entry is not None:
                    kept[text] = entry
        released = [entry for text, entry in _decoded.items() if text not in kept]
        _decoded.clear()
        _decoded.update(kept)
        _refused = 0
        if not kept:
            _reads = 0
    if not kept:
        released.clear()
        _units.clear()
        _arrays.clear()
        return
    live = [cast(MemorySnapshotV2, entry[0]) for entry in kept.values()]
    _units.keep_only(live)
    _arrays.keep_only(live)
    released.clear()


privacy_epoch.owned(clear_snapshot_memos)
