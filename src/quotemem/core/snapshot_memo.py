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
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final, cast

from pydantic_core import to_json

from quotemem.core import privacy_epoch
from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.gc_safe import IdentityMemo
from quotemem.core.identity import canonical_json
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


def _vector_text(vector: list[float]) -> str:
    """Format a finite vector using Python's scientific-notation thresholds.

    The fast encoder writes the same shortest round-trip digits, but differs
    for small decimals and negative exponents. Let Python spell those numbers
    itself. Searching for either marker can include extra numbers (10.00001,
    for example), which Python simply formats the same way.
    """
    text = to_json(vector).decode("ascii")
    for marker in ("0.0000", "e-"):
        position = text.find(marker)
        if position < 0:
            continue
        chunks: list[str] = []
        offset = 0
        while position >= 0:
            start = max(1, text.rfind(",", offset, position) + 1, offset)
            end = text.find(",", position)
            if end < 0:
                end = len(text) - 1
            chunks.extend((text[offset:start], repr(float(text[start:end]))))
            offset = end
            position = text.find(marker, end)
        chunks.append(text[offset:])
        text = "".join(chunks)
    return text


def _snapshot_text(snapshot: MemorySnapshotV2) -> str:
    """Format only the validated finite vector with the fast numeric encoder."""
    values = snapshot.model_dump(mode="json", exclude={"embedding"})
    values["embedding"] = None
    return canonical_json(values).replace(
        '"embedding":null', '"embedding":' + _vector_text(snapshot.embedding), 1,
    )


class ProjectionSnapshots:
    """Carry the exact canonical bytes proved by revision validation into a cold root."""

    def __init__(self) -> None:
        self._by_text: dict[str, MemorySnapshotV2] = {}
        self._by_hash: dict[str, str] = {}

    def record(self, snapshot: MemorySnapshotV2, digest: str) -> None:
        """Prove the same canonical digest as an ordinary revision read."""
        text = _snapshot_text(snapshot)
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
            # The ordinary encoder remains authoritative on any disagreement.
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
