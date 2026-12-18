"""Occurrence records: what a forget need not read again, kept per stored row.

A forget asks of every row of its scope where a text form occurs: the kernel looks for its
needles in each view of each row, and the prepare cuts every Evidence part into sentences and
asks of each whether it is a forget request. The answers to those questions depend on the row's
text alone, never on the request, yet they were derived again for every row by every forget.

A record keeps, for one row, values that hold no text:

- a signature of its kernel view texts: one bit for each of their characters and each of their
  pairs of adjacent characters. A needle can occur in a view text only when every pair of the
  needle (its one character, for a needle of one) is in the signature, so a row whose
  signature lacks one cannot hold the needle and its scan finds nothing. A row is signed the
  second time a forget reads it unchanged: signing costs about what one scan does, and most
  rows are read by one forget in a process lifetime;
- whether the text writes a currency amount (currency needles compare amounts, not characters);
- for an Evidence part, its sentence ranges, each with whether it is a forget request.

A record is served only for the text it was made from: it holds a keyed digest of that text
(the key is random per process and never stored) and a lookup compares it with the digest of
the text in hand. No write path can therefore leave a record that answers for another text,
whichever path wrote the row. A record is stored under the keys of the rows its text came from
and the Writer's retirement token read before those rows were read, exactly as a memoized scan
is (``row_cache.ScanMemo``): an erasure retires each row it changes, and
``Writer.release_erased_caches`` drops the records of retired rows with the other proofs.

The setting ``QUOTEMEM_FORGET_INDEX`` is ``off`` (records are not used), ``shadow`` (the scans
decide as before; beside each, the record is asked, and a row the scan found something in that
the record would have skipped is logged by its id and counted) or ``on`` (a row its record
rules out is not scanned). Under ``on`` every `AUDIT_EVERY`-th reader also runs in shadow, and
one mismatch switches the records off for the rest of the process.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import TYPE_CHECKING, Any, Final

from quotemem.store.row_cache import RowCache

if TYPE_CHECKING:
    from quotemem.forget_kernel.api import Hit
    from quotemem.forget_kernel.matcher import Matcher
    from quotemem.forget_kernel.surfaces import Row


class Mode(StrEnum):
    """How the records are used."""

    OFF = auto()
    SHADOW = auto()
    ON = auto()


SETTING: Final = "QUOTEMEM_FORGET_INDEX"
DEFAULT: Final = Mode.ON
AUDIT_EVERY: Final = 16
"""Under ``on``, one reader in this many compares every row with its scan."""
OCCURRENCE_BYTES: Final = 256 * 1024 * 1024
"""Resident bytes of records before new ones are no longer kept (their rows are then read as
without records)."""
BITS_PER_CHARACTER: Final = 16
MIN_BITS: Final = 256
LOG: Final = logging.getLogger("quotemem.forget_index")
_KEY: Final = secrets.token_bytes(32)
_DIGEST_BYTES: Final = 16
_UTF8: Final = "utf-8"
_SURROGATES: Final = "surrogatepass"
_RECORD_BYTES: Final = 256
_SENTENCE_BYTES: Final = 96

Keys = tuple[tuple[str, str], ...]
Sentences = tuple[tuple[int, int, bool], ...]
"""A part's sentence ranges, in characters, each with whether it is a forget request."""


def mode() -> Mode:
    """The setting's value; anything else than its three words is the default."""
    value = os.environ.get(SETTING, "").strip().lower()
    return Mode(value) if value in tuple(Mode) else DEFAULT


def text_digest(text: str) -> bytes:
    """The process-keyed digest a record is bound to its text by."""
    return hashlib.blake2b(text.encode(_UTF8, _SURROGATES), key=_KEY,
                           digest_size=_DIGEST_BYTES).digest()


@dataclass(frozen=True, slots=True)
class Signature:
    """The characters and adjacent pairs of some texts, as bits."""

    bits: int
    field: int

    @classmethod
    def of(cls, texts: Iterable[str]) -> Signature:
        """The signature of ``texts`` together: what occurs in one of them is in it."""
        grams: set[object] = set()
        length = 0
        for text in texts:
            length += len(text)
            grams.update(text)
            grams.update(zip(text, text[1:], strict=False))
        bits = max(MIN_BITS, 1 << (BITS_PER_CHARACTER * length - 1).bit_length())
        mask = bits - 1
        raw = bytearray(bits >> 3)
        for gram in grams:
            place = hash(gram) & mask
            raw[place >> 3] |= 1 << (place & 7)
        return cls(bits, int.from_bytes(raw, "little"))

    @property
    def size(self) -> int:
        """Its resident bytes, about."""
        return (self.bits >> 3) + 64


class Probe:
    """Needle texts asked of signatures: whether one of them can occur in a text."""

    __slots__ = ("_grams", "_masks")

    def __init__(self, texts: Iterable[str]) -> None:
        self._grams: list[tuple[int, ...]] = [
            tuple({hash(pair) for pair in zip(text, text[1:], strict=False)} or {hash(text)})
            for text in dict.fromkeys(texts) if text]
        self._masks: dict[int, tuple[int, ...]] = {}

    def may_occur(self, signature: Signature) -> bool:
        """False only when no text of the probe can be a substring of the signed text."""
        masks = self._masks.get(signature.bits)
        if masks is None:
            low = signature.bits - 1
            masks = self._masks[signature.bits] = tuple(
                sum({1 << (gram & low) for gram in grams}) for grams in self._grams)
        held = signature.field
        return any(mask & held == mask for mask in masks)


@dataclass(slots=True)
class _Record:
    token: int
    keys: Keys
    digest: bytes
    views: dict[str, Signature] = field(default_factory=lambda: dict[str, Signature]())
    seen: bool = False
    amount: bool | None = None
    sentences: Sentences | None = None
    size: int = _RECORD_BYTES


class Occurrences:
    """The records of one Writer's process."""

    def __init__(self, cache: RowCache, budget: int = OCCURRENCE_BYTES) -> None:
        self._cache = cache
        self._lock = threading.Lock()
        self._records: dict[tuple[str, str], _Record] = {}
        self._bytes = 0
        self._readers = 0
        self.budget = budget
        self.mismatches = 0
        """Rows a scan found something in that their record would have skipped."""
        self.checked = 0
        """Rows compared with their scan."""
        self.skipped = 0
        """Rows not scanned because their record ruled them out."""
        self.disabled = False
        """Set by the first mismatch under ``on``: the scans decide again."""

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    @property
    def resident_bytes(self) -> int:
        """The estimated resident size of every record."""
        with self._lock:
            return self._bytes

    @property
    def token(self) -> int:
        """The retirement token a reader takes before it reads rows."""
        return self._cache.token

    def clear(self) -> None:
        """Drop every record."""
        with self._lock:
            self._records.clear()
            self._bytes = 0

    def release_stale(self) -> int:
        """Drop every record one of whose rows was retired since it was stored; how many."""
        with self._lock:
            stale = [key for key, record in self._records.items()
                     if self._cache.token != record.token
                     and self._cache.changed_since(record.keys, record.token)]
            for key in stale:
                self._bytes -= self._records.pop(key).size
        return len(stale)

    def start(self) -> tuple[Mode, bool]:
        """A new reader's mode and whether it compares every row with its scan."""
        chosen = mode()
        if chosen is Mode.OFF or self.disabled:
            return Mode.OFF, False
        if chosen is Mode.SHADOW:
            return chosen, True
        with self._lock:
            self._readers += 1
            return chosen, self._readers % AUDIT_EVERY == 1

    def mismatch(self, rule: str, row_ref: str) -> None:
        """Count and log (ids only) a row its record would have skipped wrongly."""
        with self._lock:
            self.mismatches += 1
            if mode() is Mode.ON:
                self.disabled = True
        LOG.error("forget index mismatch rule=%s row=%s", rule, row_ref)

    def record(self, keys: Keys, text: str, token: int) -> _Record:
        """The record of ``text``, read from the rows ``keys`` at or after ``token``: the kept
        one when it was made from this very text, else a new one, kept unless one of the rows
        was retired since ``token`` or the budget is spent."""
        digest = text_digest(text)
        with self._lock:
            known = self._records.get(keys[0])
            if known is not None and known.digest == digest and known.keys == keys:
                return known
        made = _Record(token, keys, digest)
        if self._cache.changed_since(keys, token):
            return made
        with self._lock:
            if self._cache.changed_since(keys, token):
                return made
            previous = self._records.pop(keys[0], None)
            if previous is not None:
                self._bytes -= previous.size
            if self._bytes + made.size <= self.budget:
                self._records[keys[0]] = made
                self._bytes += made.size
        return made

    def grown(self, record: _Record, size: int) -> None:
        """Charge ``size`` more bytes to a record."""
        with self._lock:
            record.size += size
            if self._records.get(record.keys[0]) is record:
                self._bytes += size


def of(store: object) -> Occurrences | None:
    """The records of the Writer behind ``store`` (a Writer or a store with ``writer``)."""
    writer: object = getattr(store, "writer", store)
    found: Any = getattr(writer, "occurrences", None)
    if not callable(found):
        return None
    table: object = found()
    return table if isinstance(table, Occurrences) else None


# --- the kernel's needle scan ---------------------------------------------------------------

_ROW_KINDS: Final[Mapping[str, str]] = {
    "memory_head": "item", "revision": "revision", "entity_name": "entity_name",
}
_EVIDENCE: Final = "evidence"
KERNEL_RULE: Final = "kernel_needles"
SENTENCE_RULE: Final = "request_sentences"


def _row_keys(row: Row) -> Keys | None:
    """The stored rows a kernel row's text came from; None for a row that is always scanned
    (a pending candidate, a part not yet stored, what Search returned)."""
    surface = str(row.surface)
    if surface == _EVIDENCE:
        return tuple((_EVIDENCE, ref) for _, ref in row.parts) or None
    kind = _ROW_KINDS.get(surface)
    return None if kind is None else ((kind, row.row_ref),)


class KernelReader:
    """One verdict's use of the records: which rows its needles cannot occur in."""

    def __init__(self, table: Occurrences, matcher: Matcher) -> None:
        from quotemem.forget_kernel.api import ValueType

        self._table = table
        self._token = table.token
        self._mode, self._audit = table.start()
        self._matcher = matcher
        self._probes = {view: Probe(text for _, text in pairs)
                        for view, pairs in matcher.pairs.items()}
        self._amounts = any(needle.value_type is ValueType.CURRENCY_AMOUNT
                            for needle in matcher.needles.values())

    def may_hit(self, row: Row) -> bool:
        """False only when the matcher's scan of ``row`` finds nothing."""
        from quotemem.forget.written_amount import written_amount_spans
        from quotemem.forget_kernel.views import view_text

        if not row.text:
            return False
        keys = _row_keys(row)
        if keys is None:
            return True
        table = self._table
        record = table.record(keys, row.text, self._token)
        if self._amounts:
            if record.amount is None:
                record.amount = any(written_amount_spans(row.text))
            if record.amount:
                return True
        missing = [view for view in self._probes if view not in record.views]
        if missing and not record.seen:
            record.seen = True  # Read for the first time: scanned, signed when read again.
            return True
        if missing:
            # One signature for the views not signed yet: their distinct texts together.
            signature = Signature.of(dict.fromkeys(view_text(view, row.text) for view in missing))
            table.grown(record, signature.size)
            for view in missing:
                record.views[view] = signature
        return any(probe.may_occur(record.views[view]) for view, probe in self._probes.items())

    def scan(self, row: Row) -> list[Hit]:
        """The matcher's hits on ``row``; under ``on``, none for a row its record rules out."""
        if self._mode is Mode.OFF or self._table.disabled:
            return self._matcher.scan(row)
        may = self.may_hit(row)
        table = self._table
        if not may and not self._audit:
            table.skipped += 1
            return []
        found = self._matcher.scan(row)
        table.checked += 1
        if found and not may:
            table.mismatch(KERNEL_RULE, row.row_ref)
        return found


def kernel_reader(store: object, matcher: Matcher) -> KernelReader | None:
    """A reader for one verdict, or None when the records are off or the store keeps none."""
    table = of(store)
    if table is None or table.disabled or mode() is Mode.OFF:
        return None
    return KernelReader(table, matcher)


# --- the sentences of an Evidence part --------------------------------------------------------


class SentenceReader:
    """One walk's use of the records: each part's sentence ranges and request flags.

    ``cut`` gives a text's sentence ranges and ``asks`` says whether a sentence is a forget
    request; with the records off, a call is exactly those two functions.
    """

    def __init__(self, store: object, cut: Callable[[str], Sequence[tuple[int, int]]],
                 asks: Callable[[str], bool]) -> None:
        table = of(store)
        self._table = table
        self._cut = cut
        self._asks = asks
        self._token = 0 if table is None else table.token
        self._mode, self._audit = (Mode.OFF, False) if table is None else table.start()

    def _read(self, text: str) -> Sentences:
        return tuple((start, end, self._asks(text[start:end])) for start, end in self._cut(text))

    def __call__(self, row: Mapping[str, Any]) -> Sentences:
        """The sentence ranges of the part ``row`` (its ``text``), each with its request flag."""
        text: str = row["text"]
        table = self._table
        if table is None or self._mode is Mode.OFF or table.disabled:
            return self._read(text)
        record = table.record(((_EVIDENCE, str(row["object_id"])),), text, self._token)
        kept = record.sentences
        if kept is None:
            kept = record.sentences = self._read(text)
            table.grown(record, _SENTENCE_BYTES * len(kept))
            return kept
        if not self._audit:
            table.skipped += 1
            return kept
        fresh = self._read(text)
        table.checked += 1
        if fresh != kept:
            table.mismatch(SENTENCE_RULE, str(row["object_id"]))
        return fresh
