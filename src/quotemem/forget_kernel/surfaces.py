"""Every place a text can be read from, and the readers of the enforced ones.

The registry names each row kind, artifact kind, control family and plugin state file with its
treatment: ``enforced`` (a hit decides the verdict), ``shadow`` (a hit is logged), ``sealed``
(its text is kept sealed under the store key), ``excluded`` (it holds ids, digests or settings,
no free text) or ``local`` (plugin state the plugin's own check reads). A test fails when the
store or the plugin gains a kind this registry does not name.

The enforced readers yield one `Row` per readable text at the confirm's pin. Withheld bytes are
U+0000, so no needle matches across them. An Evidence message is read whole, its parts joined,
so a value cut by a part boundary is found.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from enum import StrEnum, auto
from html import escape
from typing import Any, Final, Protocol, cast

from pydantic import BaseModel

from quotemem.core.errors import QuoteMemError
from quotemem.forget_kernel.api import Surface


class Tier(StrEnum):
    """How the kernel treats a place."""

    ENFORCED = auto()
    SHADOW = auto()
    SEALED = auto()
    EXCLUDED = auto()
    LOCAL = auto()


@dataclass(frozen=True, slots=True)
class Entry:
    """One registered place."""

    tier: Tier
    surface: Surface | None


class RowKind(StrEnum):
    """The store's row kinds (``store.entities.ENTITY_IDENTIFIERS``)."""

    ITEM = auto()
    REVISION = auto()
    LINK = auto()
    CANDIDATE = auto()
    EVIDENCE = auto()
    ENTITY = auto()
    ENTITY_NAME = auto()
    TOMBSTONE = auto()
    CONTROL = auto()
    RUN = auto()
    ARTIFACT = auto()
    RECALL = auto()


ID_ONLY_JSON: Final[Mapping[RowKind, frozenset[str]]] = {
    RowKind.ENTITY: frozenset({"identity"}),
}
"""JSON columns an excluded row kind may hold: their model holds only ids, byte offsets and
closed codes, never text (the entity's ``identity``, ``identity.records.IdentityFieldsV1``)."""


ROW_KINDS: Final[Mapping[RowKind, Entry]] = {
    RowKind.ITEM: Entry(Tier.ENFORCED, Surface.MEMORY_HEAD),  # statement, keywords, names
    RowKind.REVISION: Entry(Tier.ENFORCED, Surface.REVISION),  # versions shown as history
    RowKind.LINK: Entry(Tier.EXCLUDED, None),  # revision ids and keys
    RowKind.CANDIDATE: Entry(Tier.ENFORCED, Surface.CANDIDATE),  # pending proposals
    RowKind.EVIDENCE: Entry(Tier.ENFORCED, Surface.EVIDENCE),  # messages, parts joined
    RowKind.ENTITY: Entry(Tier.EXCLUDED, None),  # type and keys; names are name rows
    RowKind.ENTITY_NAME: Entry(Tier.ENFORCED, Surface.ENTITY_NAME),
    RowKind.TOMBSTONE: Entry(Tier.SEALED, None),  # forgotten statements, sealed
    RowKind.CONTROL: Entry(Tier.SHADOW, Surface.CONTROL),  # per family, below
    RowKind.RUN: Entry(Tier.SHADOW, Surface.RUN),
    RowKind.ARTIFACT: Entry(Tier.SHADOW, Surface.ARTIFACT),  # per kind, below
    # Stored Search queries: no read shows one, and every forget queues the scrub that takes
    # their words out (``store.records_scrub.queue_queries``).
    RowKind.RECALL: Entry(Tier.SHADOW, Surface.RECALL_ROW),
}


class ArtifactKind(StrEnum):
    """The store's artifact kinds (``store.entities.ENUMS``)."""

    LLM_OUTPUT = auto()
    DECISION_SET = auto()
    PROPOSAL_SNAPSHOT = auto()
    SEMANTIC_EMBEDDING = auto()
    PUBLISH_PLAN = auto()
    WRITE_SET = auto()
    RESULT_INDEX = auto()
    REQUEST_LEDGER = auto()
    RUN_INPUT = auto()
    AUTH_CONTEXT = auto()
    POLICY_CONFIG = auto()
    POLICY_RELEASE = auto()
    ERASURE_PLAN = auto()
    RECEIPT = auto()
    FINALIZE_PLAN = auto()
    MANIFEST = auto()
    PART = auto()


_SETTINGS_KINDS: Final = frozenset({ArtifactKind.AUTH_CONTEXT, ArtifactKind.POLICY_CONFIG,
                              ArtifactKind.POLICY_RELEASE})
ARTIFACT_KINDS: Final[Mapping[ArtifactKind, Entry]] = {
    kind: Entry(Tier.EXCLUDED, None) if kind in _SETTINGS_KINDS
    else Entry(Tier.SHADOW, Surface.ARTIFACT)
    for kind in ArtifactKind
}


class ControlFamily(StrEnum):
    """The store's control families (``core.controls.CONTROL_MODELS``)."""

    BINDING_WORKSPACE = "binding:workspace"
    COUNTER = auto()
    POLICY_RECALL = "policy:recall"
    POLICY_EXTRACTION = "policy:extraction"
    POLICY_EXTRACTION_FAST = "policy:extraction_fast"
    POLICY_EMBEDDING_SPACE_ACTIVE = "policy:embedding_space:active"
    LEASE_WRITER = "lease:writer"
    SCOPE = auto()
    SCOPE_QUARANTINE = auto()
    REQUEST_LEDGER = auto()
    LEASE_FINALIZE_PREPARING = "lease:finalize:preparing"
    LEASE_FINALIZE_HELD = "lease:finalize:held"
    LEASE_FINALIZE_RELEASED = "lease:finalize:released"
    LEASE_FINALIZE_CANCELLED = "lease:finalize:cancelled"
    FINALIZED = auto()
    ADD_OUTCOME = auto()
    ADD_REVIEW = auto()
    REQUEST_COMPLETION = auto()
    FINALIZE_BUDGET = auto()
    FINALIZE_BUDGET_V4 = "finalize_budget:v4"
    SOURCE_LABELS_BUDGET = auto()
    EXTRACTION_BUDGET = auto()
    SOURCE_LABELS_MESSAGE = auto()
    PREFIX_COMPLETED = "completed_prefix"
    ADD_COMPLETION = auto()
    JOB = auto()
    CHECKED_SOURCE = auto()
    JUDGE_OUTPUT = auto()
    EVIDENCE_INVALIDATION = "maintenance:evidence_invalidation:active"
    INTENT_FORGET_ACTIVE = "intent:forget:active"
    INTENT_FORGET_CONSUMED = "intent:forget:consumed"
    INTENT_FORGET_EXPIRED = "intent:forget:expired"
    ERASURE = auto()
    EVIDENCE_HOLD = auto()
    MARKS_OF_FORGET = "forget_marks"
    FORGET_WITHDRAWN = auto()
    FORGET_SHADOW = auto()
    FORGET_HANDLED = auto()
    FORGET_ADD = auto()
    FORGET_KEPT = auto()
    FORGET_PLAN_KEPT = auto()
    FORGET_ARMED = auto()
    FORGET_VALUES = auto()
    FORGOTTEN_BASE = auto()
    SCRUB_PENDING = "scrub:pending"
    SCRUB_QUEUE = "scrub:queue"
    SCRUB_V1 = "scrub:v1"
    SCRUB_RECORDS = "scrub:records"
    FORGET_NEEDLES = auto()
    FORGET_SERIES = auto()
    FORGET_REQUEST = auto()
    FORGET_OPEN = auto()
    REFERENCE_SET = auto()
    FORGET_PLAN = auto()
    FORGET_PLAN_ITEM = auto()
    FORGET_CHECK = auto()
    FORGET_REQUEST_PLAN = auto()
    FORGET_TURN_REQUESTS = auto()


_ID_CONTROL_KINDS: Final = frozenset({
    ControlFamily.BINDING_WORKSPACE, ControlFamily.COUNTER, ControlFamily.POLICY_RECALL,
    ControlFamily.POLICY_EXTRACTION, ControlFamily.POLICY_EXTRACTION_FAST,
    ControlFamily.POLICY_EMBEDDING_SPACE_ACTIVE, ControlFamily.LEASE_WRITER,
    ControlFamily.SCOPE, ControlFamily.SCOPE_QUARANTINE,
    ControlFamily.LEASE_FINALIZE_PREPARING, ControlFamily.LEASE_FINALIZE_HELD,
    ControlFamily.LEASE_FINALIZE_RELEASED, ControlFamily.LEASE_FINALIZE_CANCELLED,
    ControlFamily.FINALIZED, ControlFamily.REQUEST_COMPLETION, ControlFamily.FINALIZE_BUDGET,
    ControlFamily.FINALIZE_BUDGET_V4, ControlFamily.SOURCE_LABELS_BUDGET,
    ControlFamily.EXTRACTION_BUDGET, ControlFamily.FORGET_PLAN, ControlFamily.FORGET_PLAN_ITEM,
    ControlFamily.FORGET_CHECK, ControlFamily.FORGET_REQUEST_PLAN,
    ControlFamily.FORGOTTEN_BASE,
    ControlFamily.FORGET_TURN_REQUESTS, ControlFamily.FORGET_OPEN,
    ControlFamily.ADD_REVIEW,  # known tool id and closed byte positions only
})
_SEALED_CONTROL_KINDS: Final = frozenset({ControlFamily.FORGET_NEEDLES, ControlFamily.FORGET_ARMED,
                                          ControlFamily.FORGET_VALUES,
                                          ControlFamily.FORGET_SERIES,
                                          ControlFamily.FORGET_REQUEST,
                                          ControlFamily.REFERENCE_SET})
CONTROL_FAMILIES: Final[Mapping[ControlFamily, Entry]] = {
    family: Entry(Tier.SEALED, None) if family in _SEALED_CONTROL_KINDS
    else Entry(Tier.EXCLUDED, None) if family in _ID_CONTROL_KINDS
    else Entry(Tier.SHADOW, Surface.CONTROL)
    for family in ControlFamily
}

PLUGIN_FILES: Final[tuple[str, ...]] = (
    "owner.json", "chat-forgets.json", "contact.json", "probe.json", "forgets.json",
    "recall-breaker.json", "state.json", "flusher.lock", "<owner>.json", "<owner>.time.json",
    "sessions/<id>.json", "folders/<id>.json", "results/<id>.json", "queue/<job>.json",
    "config.json", "direct-start.json", "forgets.json.lock", "hooks.json", "hooks.v1.json",
    "secrets.json", "service.json", "service.lock", "runtime.json", "bundle.json",
    "capture-loss.json", "capture-retention.lock", "lifecycle.json", "lifecycle.lock",
    "history-ranges.json", "history-ranges.lock", "history-ranges.d/<id>.json",
)
"""Local plugin state. The desktop runtime and bundle records hold paths and versions.

Even a whole-user forget leaves the capture loss notice's pause ID and the installation's
lifecycle controls alone. Neither holds a message. Desktop uninstall keeps that ID and
writes a paused, uninstalled lifecycle record so old hooks cannot restart the service.
Only the queue trimmer and lifecycle gate release their respective locks. Neither forget
nor uninstall may remove another worker's lock.

``history-ranges.json`` and the records waiting beside it in ``history-ranges.d`` hold what
the service last answered for old chat messages: keyed digests of message texts and of the
user id (HMAC under the service token), character ranges, times and generation ids. No
message, value or vector, so no forget has text to remove there. A completed forget's
answer changes the generation, after which earlier ranges count as outdated until the next
answered check; an entry unused for 30 days expires, and so does a user of an earlier
token. Deleting a user through the launcher and desktop uninstall remove the file and the
waiting records in every plugin state folder; ``history-ranges.lock`` is released by its
holder alone.
"""

PLUGIN_STATIC_FILES: Final = ("capture-notices.json",)
"""Shipped translations read beside the hook module, outside the user's state folder."""

ENFORCED: Final[frozenset[Surface]] = frozenset({
    Surface.MEMORY_HEAD, Surface.REVISION, Surface.EVIDENCE, Surface.ENTITY_NAME,
    Surface.CANDIDATE, Surface.EARLY_PART, Surface.SEARCH_STATE,
})
"""The surfaces whose hits decide the verdict (1-7)."""


# --- rows --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """One readable text. ``parts`` maps a character offset to the row that holds it, for a
    text read from several rows (an Evidence message's parts)."""

    surface: Surface
    row_ref: str
    row_seq: int
    text: str
    parts: tuple[tuple[int, str], ...] = field(default=())
    kept: tuple[tuple[int, int], ...] = field(default=())
    """The character ranges a memory the prepare's judge kept reads (its statement, the words
    it quotes, the name of a person it is about): readable on purpose."""

    bearer: str | None = None
    """Primary stored entity for memory versions, never inferred from the wording."""

    session: str | None = field(default=None, repr=False)
    byte_starts: tuple[int, ...] = ()
    """Absolute message offsets of the source parts, in the same order as parts."""

    def ref_at(self, offset: int) -> str:
        """The row holding character ``offset``."""
        found = self.row_ref
        for start, ref in self.parts:
            if start > offset:
                break
            found = ref
        return found


BARRIER: Final = "\x00"
_UTF8: Final = "utf-8"
_REPLACE: Final = "replace"
_ERASED_STATE: Final = "erased"
_ERASE_OP: Final = "erase"
_REQUOTE_OP: Final = "requote"
_PENDING_STATUS: Final = "pending"
_JSON: Final = "json"


def _joined(*texts: str) -> str:
    return BARRIER.join(text for text in texts if text)


def strings_of(value: object) -> Iterator[str]:
    """Every string inside a value shaped like JSON."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in cast("Mapping[str, object]", value).values():
            yield from strings_of(item)
    elif isinstance(value, list | tuple):
        for item in cast("Sequence[object]", value):
            yield from strings_of(item)


def snapshot_text(snapshot: Mapping[str, Any]) -> str:
    """The readable text of a memory version: statement, keywords and names."""
    naming = cast("list[object]", snapshot.get("naming", []))
    names = [str(cast("Mapping[str, object]", entry).get("name", "")) for entry in naming
             if isinstance(entry, Mapping)]
    return _joined(str(snapshot.get("statement", "")),
                   *(str(word) for word in snapshot.get("keywords", [])), *names)


def withheld_text(text: str, part_start: int, ranges: Iterable[tuple[int, int]]) -> str:
    """A part's text with every withheld byte (message coordinates) as U+0000."""
    raw = bytearray(text.encode(_UTF8))
    for start, end in ranges:
        low, high = max(start - part_start, 0), min(end - part_start, len(raw))
        if low < high:
            raw[low:high] = b"\x00" * (high - low)
    return raw.decode(_UTF8, errors=_REPLACE)


def message_rows(parts: Iterable[Mapping[str, Any]],
                 kept: Mapping[str, Sequence[tuple[int, int]]] | None = None) -> Iterator[Row]:
    """One row per Evidence message, its readable parts joined in order, with the character
    ranges of ``kept`` (by part: the byte ranges, in message coordinates, that a kept memory
    quotes)."""
    messages: dict[tuple[str, str, int], list[Mapping[str, Any]]] = {}
    for part in parts:
        if part.get("state") not in _READABLE_STATES or not part.get("text"):
            continue
        key = (str(part["session_id"]), str(part["request_id"]), int(part["ordinal"]))
        messages.setdefault(key, []).append(part)
    for group in messages.values():
        group.sort(key=lambda part: int(part["part_no"]))
        pieces: list[str] = []
        offsets: list[tuple[int, str]] = []
        quoted: list[tuple[int, int]] = []
        length = 0
        for part in group:
            spans = cast("list[Mapping[str, Any]]", part.get("withheld_spans") or [])
            ranges = [(int(span["byte_start"]), int(span["byte_end"])) for span in spans]
            text = withheld_text(str(part["text"]), int(part["byte_start"]), ranges)
            raw = str(part["text"]).encode(_UTF8)
            for start, end in (kept or {}).get(str(part["object_id"]), ()):
                low = max(start - int(part["byte_start"]), 0)
                high = min(end - int(part["byte_start"]), len(raw))
                if low < high:
                    quoted.append((length + len(raw[:low].decode(_UTF8, errors="ignore")),
                                   length + len(raw[:high].decode(_UTF8, errors="ignore"))))
            offsets.append((length, str(part["object_id"])))
            pieces.append(text)
            length += len(text)
        first = group[0]
        yield Row(Surface.EVIDENCE, str(first["object_id"]),
                  max(int(part.get("ingested_commit_seq") or 0) for part in group),
                  "".join(pieces), tuple(offsets), tuple(quoted),
                  session=str(first["session_id"]),
                  byte_starts=tuple(int(part["byte_start"]) for part in group))


# --- the store's readers ------------------------------------------------------------------


class ReadableEvidenceState(StrEnum):
    """Evidence states whose readable bytes the kernel can check."""

    ACTIVE = auto()
    INVALIDATED = auto()


_READABLE_STATES: Final = frozenset(ReadableEvidenceState)


class KernelStore(Protocol):
    """What the readers need of the Writer."""

    def indexed_reader(self) -> Any: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]: ...

    def iter_rows(self, kind: str) -> Iterator[dict[str, Any]]: ...

    def read_logical(self, reference: str, expected_kind: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class _Range:
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class _Span:
    evidence_id: str
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class _Version:
    """A stored version snapshot as `Readability.p_ver` reads it."""

    statement: str
    quote_spans: tuple[_Span, ...]
    support_groups: tuple[tuple[int, ...], ...]

    @classmethod
    def of(cls, snapshot: Mapping[str, Any]) -> _Version:
        spans = cast("list[Mapping[str, Any]]", snapshot.get("quote_spans", []))
        groups = cast("list[list[int]]", snapshot.get("support_groups", []))
        return cls(str(snapshot.get("statement", "")),
                   tuple(_Span(str(span["evidence_id"]), int(span["byte_start"]),
                               int(span["byte_end"])) for span in spans),
                   tuple(tuple(int(index) for index in group) for group in groups))


@dataclass(frozen=True, slots=True)
class _Evidence:
    """An Evidence row's header as `Readability` reads it."""

    object_id: str
    scope_kind: str
    scope_id: str
    state: str
    route_state: str
    expires_at: int | None
    withheld_spans: tuple[_Range, ...]

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> _Evidence:
        withheld = cast("list[Mapping[str, Any]]", row.get("withheld_spans") or [])
        return cls(str(row["object_id"]), str(row["scope_kind"]), str(row["scope_id"]),
                   str(row["state"]), str(row["route_state"]), row.get("expires_at"),
                   tuple(_Range(int(span["byte_start"]), int(span["byte_end"]))
                         for span in withheld))


@dataclass(slots=True)
class _MemoryRead:
    """The stored rows one reading of a scope's memories was derived from, by id: the items
    its page listed, the revisions read (heads and earlier versions), the Evidence rows whose
    headers decided readability, and the memories whose version chain was paged."""

    items: list[str] = field(default_factory=lambda: list[str]())
    revisions: list[str] = field(default_factory=lambda: list[str]())
    evidence: list[str] = field(default_factory=lambda: list[str]())
    chains: list[str] = field(default_factory=lambda: list[str]())


_Reading = dict[tuple[int, str, str], tuple[Callable[[], bool], list[tuple["Row", str]]]]
_READING: ContextVar[_Reading | None] = ContextVar("forget_kernel_reading", default=None)
_Parts = dict[tuple[int, str, str], tuple[Callable[[], bool], list[dict[str, Any]]]]
_PARTS: ContextVar[_Parts | None] = ContextVar("forget_kernel_parts", default=None)
"""The Evidence parts a reading paged, by store and scope, with the proof they still hold."""


@contextmanager
def one_reading() -> Iterator[None]:
    """Let the checks of one confirmation share what they read of a scope's memories.

    After a forget is applied, the kernel's verdict and the outcome judge each read every
    readable memory row of the scope: the items, their heads and the support headers that
    decide whether a version can be read. Inside this body the second reader takes the rows
    the first derived, while the store proves that none of the rows they were derived from
    changed and none joined the scope (``memory_reading_proof``); otherwise it reads again.
    The Evidence parts of the scope are paged once in the same way
    (``evidence_reading_proof``). Nothing is kept after the body.

    A body inside another shares the outer one's reading: a selection of memories applies
    every member first and then checks each against the same final state, so its members'
    checks read that state once together instead of once each.
    """
    if _READING.get() is not None:
        yield
        return
    token = _READING.set({})
    parts = _PARTS.set({})
    try:
        yield
    finally:
        _PARTS.reset(parts)
        _READING.reset(token)


PAGE: Final = 512
PROBE_TRIES: Final = 2
"""Times the Search probe is asked before its surface counts as unchecked."""


class _ProbeBusy(StrEnum):
    """The Search refusals that say "not now" (a moving snapshot, a rebuilding index)."""

    DELIVERY_BUSY = auto()
    INDEX_REBUILDING = auto()


_PROBE_BUSY: Final = frozenset(_ProbeBusy)
LOG: Final = logging.getLogger("quotemem.forget_kernel")
TextSource = Callable[[str], Iterable[tuple[str, str]]]
"""An in-process source of readable texts of one scope: ``(row ref, text)`` pairs."""


@dataclass(frozen=True, slots=True)
class _KeptReads:
    ids: frozenset[str]
    quotes: Mapping[str, Sequence[tuple[int, int]]]
    entities: frozenset[str]
    sources: Mapping[str, Sequence[tuple[str, int, int]]]


def _whole(text: str, kept: bool) -> tuple[tuple[int, int], ...]:
    return ((0, len(text)),) if kept else ()


@dataclass
class StoreSurfaces:
    """The enforced surfaces of one store, read for one scope.

    ``early_parts`` and ``search_probe`` are the in-process sources (searchable early parts and
    Search's derived state); a missing source makes its surface unchecked.
    """

    store: KernelStore
    early_parts: TextSource | None = None
    search_probe: Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None = None
    skip_missing: bool = False
    """Leave a surface out, instead of marking it unchecked, when its source is not given."""
    kept: Sequence[str] = ()
    """The memories the plan's judge kept: what they read is marked on their rows (`Row.kept`)."""
    referents: Sequence[str] = ()
    """The forget's referent entities: their names are never marked kept."""
    unchecked: set[Surface] = field(default_factory=lambda: set[Surface]())
    kept_values: tuple[tuple[str, int, int], ...] = ()
    _evidence: dict[str, _Evidence | None] = field(
        default_factory=lambda: dict[str, _Evidence | None](), init=False, repr=False)
    _kept_reads: _KeptReads | None = field(default=None, init=False, repr=False)

    def kept_reads(self) -> _KeptReads:
        """What the kept memories read: their quoted byte ranges by part and the entities
        they are about (not the referents), from their current versions."""
        if self._kept_reads is None:
            quotes: dict[str, list[tuple[int, int]]] = {}
            for ref, start, end in self.kept_values:
                quotes.setdefault(ref, []).append((start, end))
            sources: dict[str, list[tuple[str, int, int]]] = {}
            entities: set[str] = set()
            items = self.store.get_rows(RowKind.ITEM, sorted(set(self.kept))) if self.kept else []
            heads = self.store.get_rows(RowKind.REVISION, sorted(
                str(item["current_revision_id"]) for item in items if item is not None))
            for head in heads:
                snapshot = _snapshot_map(head)
                for span in cast("list[Mapping[str, Any]]", snapshot.get("quote_spans", [])):
                    ref = str(span["evidence_id"])
                    low, high = int(span["byte_start"]), int(span["byte_end"])
                    quotes.setdefault(ref, []).append((low, high))
                    if head and head.get("memory_id"):
                        sources.setdefault(ref, []).append((str(head["memory_id"]), low, high))
                entities.update(str(entity) for entity in (
                    snapshot.get("entity_id"), *cast("list[object]",
                                                     snapshot.get("about_entity_ids", [])))
                    if entity)
            self._kept_reads = _KeptReads(frozenset(self.kept), quotes,
                                          frozenset(entities - set(self.referents)), sources)
        return self._kept_reads

    def _headers(self, ids: Sequence[str]) -> None:
        """Read the Evidence headers of ``ids`` by their readability fields alone
        (`IndexedReader.evidence_read_headers`): a whole part holds its text and vector."""
        found = self.store.indexed_reader().evidence_read_headers(ids)
        for evidence_id in ids:
            row = found.get(evidence_id)
            self._evidence[evidence_id] = None if row is None else _Evidence.of(row)

    def _head(self, evidence_id: str) -> _Evidence | None:
        if evidence_id not in self._evidence:
            self._headers([evidence_id])
        return self._evidence[evidence_id]

    def _prefetch(self, rows: Iterable[Mapping[str, Any] | None]) -> set[str]:
        """Read the Evidence headers the versions ``rows`` quote, in one read; the ids of
        every Evidence row they quote."""
        wanted: set[str] = set()
        for row in rows:
            snapshot = _snapshot_map(row)
            spans = cast("list[Mapping[str, Any]]", snapshot.get("quote_spans", []))
            wanted.update(str(span["evidence_id"]) for span in spans)
        self._headers(sorted(wanted - self._evidence.keys()))
        return wanted

    def _readable(self, scope_kind: str, scope_id: str) -> Callable[[Mapping[str, Any]], bool]:
        """``p_ver`` over the store's Evidence as the readers apply it: a version is readable
        while the Evidence of one of its support groups is. Expiry is not read (no clock
        here), so an expired grounding counts as readable: the check fails closed."""
        from quotemem.core.readability import Readability

        read = Readability(scope_kind, scope_id, 0, self._head)

        def readable(row: Mapping[str, Any]) -> bool:
            snapshot = _snapshot_map(row)
            return bool(snapshot) and read.p_ver(_Version.of(snapshot))

        return readable

    def _pages(self, query: Any) -> Iterator[dict[str, Any]]:
        reader = self.store.indexed_reader()
        after: str | None = None
        while True:
            page: list[dict[str, Any]] = reader.page(query, after=after, limit=PAGE)
            yield from page
            if len(page) < PAGE:
                return
            after = str(page[-1]["object_id"])

    def memories(self, scope_kind: str, scope_id: str) -> Iterator[Row]:
        """Current statements (memory heads) and their earlier versions.

        Inside `one_reading`, a later read of the same store and scope at the same storage
        epoch takes the rows the first read derived; each reader marks what its own kept
        memories read."""
        shared = _READING.get()
        proof: Any = getattr(self.store, "memory_reading_proof", None)
        if shared is None or proof is None:
            yield from self._memories(scope_kind, scope_id)
            return
        key = (id(getattr(self.store, "writer", self.store)), scope_kind, scope_id)
        known = shared.get(key)
        if known is None or not known[0]():
            read = _MemoryRead()
            # The proof's token is read before the first row is.
            unchanged: Callable[[], bool] = proof(scope_kind, scope_id, read)
            derived = list(self._derived(scope_kind, scope_id, read))
            known = shared[key] = (unchanged, derived)
        yield from self._marked(known[1])

    def _memories(self, scope_kind: str, scope_id: str) -> Iterator[Row]:
        yield from self._marked(self._derived(scope_kind, scope_id, _MemoryRead()))

    def _marked(self, derived: Iterable[tuple[Row, str]]) -> Iterator[Row]:
        """``derived`` rows, each marked whole when this reader's kept memories read it."""
        for row, memory_id in derived:
            yield replace(row, kept=_whole(row.text, True)) if (
                memory_id in self.kept_reads().ids) else row

    def _derived(self, scope_kind: str, scope_id: str,
                 read: _MemoryRead) -> Iterator[tuple[Row, str]]:
        """Each readable memory row with no kept mark, and the memory it is a version of;
        ``read`` receives every stored row the rows were derived from."""
        from quotemem.core.readability import Readability
        from quotemem.store.indexed import MemoryTableRows, RevisionRows

        query = MemoryTableRows.model_validate({"scope_kind": scope_kind, "scope_id": scope_id})
        listed = list(self._pages(query))
        read.items.extend(str(row["object_id"]) for row in listed)
        items = [row for row in listed if row["lifecycle_state"] != _ERASED_STATE]
        current = {str(row["current_revision_id"]): row for row in items}
        read.revisions.extend(sorted(current))
        heads = self.store.get_rows(RowKind.REVISION, sorted(current))
        readable = self._readable(scope_kind, scope_id)
        read.evidence.extend(self._prefetch(heads))
        for head in heads:
            if head is None or not readable(head):
                continue
            item = current[str(head["object_id"])]
            text = _snapshot_of(head)
            yield Row(Surface.MEMORY_HEAD, str(item["object_id"]), int(item["commit_seq"]),
                      text, bearer=_snapshot_map(head).get("entity_id")), str(item["object_id"])
        told_from = {str(row["object_id"]): row.get("history_from") for row in items}
        # Only a memory whose head is a later version has earlier versions to read.
        later = sorted(str(head["memory_id"]) for head in heads
                       if head is not None and int(head["version"]) > 1)
        for memory_id in later:
            chain = list(self._pages(RevisionRows.model_validate({"memory_id": memory_id})))
            read.chains.append(memory_id)
            read.revisions.extend(str(revision["object_id"]) for revision in chain)
            read.evidence.extend(self._prefetch(chain))
            cut = redacted_through(chain)
            for revision in chain:
                if str(revision["object_id"]) in current or int(revision["version"]) <= cut or (
                        not Readability.p_old(int(revision["version"]), told_from[memory_id])
                        or not readable(revision)):
                    continue
                text = _snapshot_of(revision)
                if text:
                    yield Row(Surface.REVISION, str(revision["object_id"]),
                              int(revision["commit_seq"]), text,
                              bearer=_snapshot_map(revision).get("entity_id")), memory_id

    def evidence(self, scope_kind: str, scope_id: str) -> Iterator[Row]:
        """Every message, parts joined: the parts are paged with their text fields only
        (`IndexedReader.evidence_texts`), never their vectors."""
        from quotemem.core.query import ScopeV1

        scope = ScopeV1.model_validate({"scope_kind": scope_kind, "scope_id": scope_id})
        reader = self.store.indexed_reader()

        def parts() -> Iterator[dict[str, Any]]:
            after: str | None = None
            while True:
                page: list[dict[str, Any]] = reader.evidence_texts(scope, after=after,
                                                                    limit=PAGE)
                yield from page
                if len(page) < PAGE:
                    return
                after = str(page[-1]["object_id"])

        shared = _PARTS.get()
        proof: Any = getattr(self.store, "evidence_reading_proof", None)
        if shared is None or proof is None:
            yield from message_rows(parts(), self.kept_reads().quotes)
            return
        # Inside `one_reading`, a later reader takes the parts the first paged while no
        # Evidence row was written or deleted since; each reader joins and marks its own.
        key = (id(getattr(self.store, "writer", self.store)), scope_kind, scope_id)
        known = shared.get(key)
        if known is None or not known[0]():
            # The proof's token is read before the first part is.
            unchanged: Callable[[], bool] = proof()
            known = shared[key] = (unchanged, list(parts()))
        yield from message_rows(known[1], self.kept_reads().quotes)

    def names(self, scope_kind: str, scope_id: str) -> Iterator[Row]:
        """Every entity name row."""
        from quotemem.store.indexed import EntityNameRows

        for row in self._pages(EntityNameRows.model_validate(
                {"scope_kind": scope_kind, "scope_id": scope_id})):
            name = str(row["name"])
            yield Row(Surface.ENTITY_NAME, str(row["object_id"]), int(row["commit_seq"]), name,
                      kept=_whole(name, str(row.get("entity_id", "")) in (
                          self.kept_reads().entities)))

    def candidates(self, scope_kind: str, scope_id: str) -> Iterator[Row]:
        """Every pending candidate's proposal text."""
        from quotemem.store.indexed import CandidateRows

        for row in self._pages(CandidateRows.model_validate(
                {"scope_kind": scope_kind, "scope_id": scope_id, "status": _PENDING_STATUS})):
            body = self.store.read_logical(str(row["proposal_ref"]), ArtifactKind.PROPOSAL_SNAPSHOT)
            dumped = body.model_dump(mode=_JSON) if isinstance(body, BaseModel) else body
            yield Row(Surface.CANDIDATE, str(row["object_id"]), int(row["commit_seq"]),
                      _joined(*strings_of(dumped)))

    def early(self, scope_id: str) -> Iterator[Row]:
        """Searchable parts not yet stored."""
        if self.early_parts is None:
            if not self.skip_missing:
                self.unchecked.add(Surface.EARLY_PART)
            return
        for ref, text in self.early_parts(scope_id):
            yield Row(Surface.EARLY_PART, ref, 0, text)

    def search(self, scope_id: str, probes: Sequence[str]) -> Iterator[Row]:
        """What Search still returns for the probes (lexical only)."""
        if not probes:
            return
        if self.search_probe is None:
            if not self.skip_missing:
                self.unchecked.add(Surface.SEARCH_STATE)
            return
        for _attempt in range(PROBE_TRIES):
            try:
                found = list(self.search_probe(scope_id, probes))
            except QuoteMemError as error:
                if error.code not in _PROBE_BUSY:
                    raise
                LOG.info("forget kernel: the Search probe was busy (%s)", error.code)
                continue
            for ref, text in found:
                yield Row(Surface.SEARCH_STATE, ref, 0, text)
            return
        # Search could not answer (its snapshot kept moving under concurrent writes): the
        # surface is unchecked, so the verdict is not clear (it fails closed, never busy).
        self.unchecked.add(Surface.SEARCH_STATE)

    def rows(self, scope_kind: str, scope_id: str, probes: Sequence[str] = ()) -> Iterator[Row]:
        """Every enforced row of the scope."""
        # Search renders a statement and quoted passages together.
        # Carry the same keep intervals as List and Evidence, only for
        # this id and its current, byte-identical readable support.
        kept: dict[str, list[str]] = {}
        for row in self.memories(scope_kind, scope_id):
            if row.surface == Surface.MEMORY_HEAD and row.kept and probes:
                kept[row.row_ref] = [row.text.partition(BARRIER)[0]]
            yield row
        for message in self.evidence(scope_kind, scope_id):
            if kept:
                self._project_quotes(message, kept)
            yield message
        yield from self.names(scope_kind, scope_id)
        yield from self.candidates(scope_kind, scope_id)
        yield from self.early(scope_id)
        for hit in self.search(scope_id, probes):
            fields = kept.get(hit.row_ref)
            if fields and fields[0] and escape(fields[0], quote=False) in hit.text:
                ranges: list[tuple[int, int]] = []
                # A quote can also occur inside the statement. Attribute
                # at most one later occurrence for each actual citation.
                after = 0
                for value in fields:
                    text = escape(value, quote=False)
                    start = hit.text.find(text, after)
                    if start >= 0:
                        after = start + len(text)
                        ranges.append((start, after))
                hit = replace(hit, kept=tuple(ranges))
            yield hit

    def _project_quotes(self, message: Row, kept: Mapping[str, list[str]]) -> None:
        sources = self.kept_reads().sources
        for i, (at, ref) in enumerate(message.parts):
            if ref not in sources:
                continue
            stop = message.parts[i + 1][0] if i + 1 < len(message.parts) else len(message.text)
            raw = message.text[at:stop].encode()
            offset = message.byte_starts[i]
            for memory, low, high in sources[ref]:
                if memory in kept and offset <= low < high <= offset + len(raw):
                    text = raw[low - offset:high - offset].decode(errors="replace")
                    if BARRIER not in text:
                        kept[memory].append(text)


def _digest_of(row: Mapping[str, Any]) -> str:
    value: object = row.get("snapshot")
    if isinstance(value, str):
        value = json.loads(value)
    return str(cast("Mapping[str, Any]", value).get("statement_digest", "")) if isinstance(
        value, Mapping) else ""


def redacted_through(chain: Sequence[Mapping[str, Any]]) -> int:
    """The version at or before which History redacts a memory's versions: the last privacy
    erase, and every version before a forget's rewording (``publication.history``)."""
    by_version = {int(row["version"]): row for row in chain}
    erased = max((int(row["version"]) for row in chain if row["op"] == _ERASE_OP), default=0)
    reworded = max((int(row["version"]) - 1 for row in chain if row["op"] == _REQUOTE_OP
                    and (earlier := by_version.get(int(row["version"]) - 1)) is not None
                    and _digest_of(earlier) != _digest_of(row)), default=0)
    return max(erased, reworded)


def _snapshot_map(row: Mapping[str, Any] | None) -> Mapping[str, Any]:
    value: object = None if row is None else row.get("snapshot")
    if isinstance(value, str):
        value = json.loads(value)
    return cast("Mapping[str, Any]", value) if isinstance(value, Mapping) else {}


def _snapshot_of(row: Mapping[str, Any]) -> str:
    value: object = row.get("snapshot")
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, Mapping):
        return ""
    from quotemem.core.entities import is_sealed_statement

    snapshot = cast("Mapping[str, Any]", value)
    statement = str(snapshot.get("statement", ""))
    digest = str(snapshot.get("statement_digest", ""))
    if not statement or is_sealed_statement(statement, digest):
        return ""
    return snapshot_text(snapshot)
