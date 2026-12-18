"""One user's system data, read safely, for the console's system data view:
``POST /memory/system/tables``, ``/memory/system/rows`` and ``/memory/system/stats``.

This module owns every read of the view, and none of its reads can show what a forget took.
Forget seals and withholds content in place, and a raw read of the store opens what it
sealed, so nothing here reads rows of the store directly (``test_memory_system_reads``
fails if this module imports the Writer at run time, the sealed-row codec or a database
driver, or calls a raw row read). Content comes from two places only:

- **Browsable stores** come from the registered Search pin, inside the same guarded
  callback ``/memory/list`` and ``/memory/graph`` use (`quotemem.api.memory_list`): the
  memories a plain read admits (`quotemem.core.recall.agent_listing`, the agent forget gate,
  so a memory quoting a marked sentence or a forget request, or one the forget shadow
  matches, is dropped), less what an accepted forget withholds (``withheld_in``), retried
  when a forget is accepted meanwhile (``hold_generation``). Every other row is derived from
  those listed memories alone: their quotes exactly as Search's delivery projection
  presents them (``p_span``, so a withheld byte is never shown), their head versions and the
  versions a revise replaced (metadata; only the current statement is shown, earlier
  wordings stay in the memory's history), their links to other listed memories and their
  subjects, the subjects they anchor (types mapped to a closed list, the stored text never
  sent) and the names the graph's rule admits (`quotemem.api.memory_graph.entity_names`). A
  link, subject or name of a hidden memory therefore never appears.
- **Counts-only stores** come from content-free aggregates (`IndexedReader`'s ``system_*``
  methods): COUNT and GROUP BY over closed code columns, creation-time ranges and quantiles
  of durations and sizes, each run under the pin's ``check_operation``. The group counts,
  which the indexes answer, are read before and after the rest, and a change between the
  two fails the read (``reception_stale``) instead of mixing two states. Tombstones give one
  number.

Every answer is encoded inside the guarded callback, so a privacy commit that revokes the
pin fails the read. What the service hides at read (kept secrets while hidden, a forgotten
value whose sweep has not finished) is masked in every stored text before any row is
selected, searched, counted or measured (`masked`), so no total or statistic answers for
it. Column treatments (AS-IS, MASKED, META, NEVER) come from the fixed descriptors in
``memory_system_schema.json``: only AS-IS columns are sorted, filtered or counted by value, a
MASKED text column gives only a length histogram and a substring search, and META and NEVER
columns are never a row field. A user the store has never seen gets empty stores, and is not
registered. The last derived rows are kept for a minute while the store does not change
(`DerivedCache`).
"""

from __future__ import annotations

import bisect
import json
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator

from quotemem.api.bench_search import Hiding, ShadowKey, quote_speakers, scope_hiding
from quotemem.api.memory_graph import Naming, entity_names, graph_type
from quotemem.core.delivery import delivery_projections
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import scope_id
from quotemem.core.query import ReturnedMemoryV1, ScopeV1
from quotemem.core.readability import Readability
from quotemem.core.recall import ListedMemory
from quotemem.core.recall_snapshot import RecallSnapshot
from quotemem.core.technical_types import ExternalId
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.metadata import StrictModel
from quotemem.store.read_model import SnapshotReadGuard, StoreReadModel
from quotemem.store.session_labels import stored_labels

if TYPE_CHECKING:  # Annotations only: this module never reads through the Writer.
    from quotemem.store.writer import Writer

SCHEMA_PATH: Final = Path(__file__).with_name("memory_system_schema.json")
MAX_ROWS_LIMIT: Final = 200
DEFAULT_ROWS_LIMIT: Final = 50
MAX_OFFSET: Final = 1_000_000
MAX_FILTERS: Final = 8
MAX_QUERY_CHARS: Final = 200
MAX_STAT_VALUES: Final = 50
MAX_GROUP_VALUES: Final = 12
PROJECTION_CHUNK: Final = 500
_PAGE_ATTEMPTS: Final = 3
LENGTH_BUCKETS: Final = (0, 50, 100, 200, 400, 800, 1600)
"""The lower bounds of a MASKED text column's length histogram (characters)."""
QUANTILES: Final = (0.0, 0.25, 0.5, 0.75, 1.0)

type BrowsableStore = Literal["memories", "quotes", "links", "subjects", "names", "versions"]
type Store = Literal["memories", "original_text", "quotes", "links", "subjects", "names",
                     "versions", "candidates", "runs", "records", "controls", "searches",
                     "tombstones"]
STORES: Final[tuple[str, ...]] = (
    "memories", "original_text", "quotes", "links", "subjects", "names", "versions",
    "candidates", "runs", "records", "controls", "searches", "tombstones")
"""Every store of the view, in the order the console lists them."""
BROWSABLE: Final[frozenset[str]] = frozenset(
    {"memories", "quotes", "links", "subjects", "names", "versions"})
COUNTED: Final[Mapping[str, str]] = {
    "candidates": "candidate", "runs": "run", "records": "artifact", "searches": "recall"}
"""The counts-only stores read by group counts, and their tables."""
_GROUPS: Final[Mapping[str, tuple[str, ...]]] = {
    "candidates": ("status", "reason_code"),
    "runs": ("run_kind", "status", "failure_code"),
    "records": ("artifact_kind",),
    "searches": ("trigger", "delivered_kind"),
}
_MEASURES: Final[Mapping[str, tuple[tuple[str, tuple[float, ...]], ...]]] = {
    "runs": (("duration_ms", (0.5, 0.9)),),
    "searches": (("latency_ms", (0.5,)), ("injected_tokens", (0.5,)), ("returned", (0.5,))),
}
type Scalar = str | int | bool | None


def load_schema() -> dict[str, Any]:
    """The fixed column descriptors of every store (``memory_system_schema.json``)."""
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


_SCHEMA: Final = load_schema()


def columns(store: str) -> list[dict[str, Any]]:
    """One store's column descriptors."""
    return list(_SCHEMA["stores"][store]["columns"])


def row_fields(store: str) -> tuple[str, ...]:
    """The fields of one browsable store's rows: its AS-IS and MASKED columns, plus a
    MASKED text's length."""
    return tuple(column["field"] for column in columns(store)
                 if column["treatment"] in {"AS-IS", "MASKED"}
                 or column["field"] == "text_length")


def _treated(store: str, treatment: str) -> dict[str, dict[str, Any]]:
    return {column["field"]: column for column in columns(store)
            if column["treatment"] == treatment}


# Requests ------------------------------------------------------------------------------

def _valid_user(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The user id must contain valid Unicode") from None
    return value


class SystemTablesRequestV1(StrictModel):
    """``POST /memory/system/tables``: every store of one user, with counts and summaries."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        return _valid_user(value)

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class OrderV1(StrictModel):
    """Sort by one AS-IS column."""

    model_config = ConfigDict(frozen=True)
    field: Annotated[str, Field(min_length=1, max_length=64)]
    dir: Literal["asc", "desc"] = "asc"


type FilterValue = Annotated[str, Field(max_length=256)] | int | bool | None


class SystemRowsRequestV1(SystemTablesRequestV1):
    """``POST /memory/system/rows``: one page of one browsable store."""

    store: BrowsableStore
    filter: Annotated[dict[Annotated[str, Field(max_length=64)], FilterValue],
                      Field(max_length=MAX_FILTERS)] = Field(default_factory=dict)
    q: Annotated[str, Field(max_length=MAX_QUERY_CHARS)] | None = None
    order: OrderV1 | None = None
    offset: Annotated[int, Field(ge=0, le=MAX_OFFSET)] = 0
    limit: Annotated[int, Field(ge=1, le=MAX_ROWS_LIMIT)] = DEFAULT_ROWS_LIMIT


class SystemStatsRequestV1(SystemTablesRequestV1):
    """``POST /memory/system/stats``: one column's statistics in one browsable store."""

    store: BrowsableStore
    field: Annotated[str, Field(min_length=1, max_length=64)]
    filter: Annotated[dict[Annotated[str, Field(max_length=64)], FilterValue],
                      Field(max_length=MAX_FILTERS)] = Field(default_factory=dict)
    q: Annotated[str, Field(max_length=MAX_QUERY_CHARS)] | None = None


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError("A request key appears twice")
        found[key] = value
    return found


def _refuse_constant(name: str) -> object:
    raise ValueError(f"{name} is not JSON")


def parse_request[T: StrictModel](model: type[T], body: bytes) -> T:
    """Parse one system data request; ``invalid_request`` for any body it does not accept
    (a duplicate key, an unknown store or a field the store does not allow included)."""
    try:
        json.loads(body, object_pairs_hook=_unique_keys, parse_constant=_refuse_constant)
        parsed = model.model_validate_json(body)
    except (ValueError, RecursionError, ValidationError):
        raise QuoteMemError("invalid_request", "System data request is invalid") from None
    if isinstance(parsed, SystemRowsRequestV1):
        check_rows(parsed)
    elif isinstance(parsed, SystemStatsRequestV1):
        check_stats(parsed)
    return parsed


def check_rows(request: SystemRowsRequestV1) -> None:
    """Refuse a filter or order on anything but an AS-IS column (``invalid_request``)."""
    shown = _treated(request.store, "AS-IS")
    if any(name not in shown for name in request.filter) or (
            request.order is not None and request.order.field not in shown):
        raise QuoteMemError("invalid_request", "Only shown columns filter or sort a store")


def check_stats(request: SystemStatsRequestV1) -> None:
    """Refuse statistics of a column that is not AS-IS or MASKED text (``invalid_request``)."""
    found = {column["field"]: column for column in columns(request.store)}.get(request.field)
    if found is None or found["stat"] == "none" or found["treatment"] not in {
            "AS-IS", "MASKED"} or (found["treatment"] == "MASKED" and found["stat"] != "length"):
        raise QuoteMemError("invalid_request", "This column has no statistics")
    if any(name not in _treated(request.store, "AS-IS") for name in request.filter):
        raise QuoteMemError("invalid_request", "Only shown columns filter a store")


# Answers -------------------------------------------------------------------------------

class GroupValueV1(StrictModel):
    """One closed code word of a counts-only store and how many rows have it."""

    model_config = ConfigDict(frozen=True)
    value: str | None
    count: int
    last_ms: int | None = None


class GroupV1(StrictModel):
    """A count of a counts-only store's rows by one code column."""

    model_config = ConfigDict(frozen=True)
    name: str
    values: list[GroupValueV1]
    truncated: bool = False


class MeasureV1(StrictModel):
    """A content-free number of a counts-only store: quantiles, or a total and maximum."""

    model_config = ConfigDict(frozen=True)
    name: str
    median: int | None = None
    p90: int | None = None
    total: int | None = None
    largest: int | None = None


class SummaryV1(StrictModel):
    """What a counts-only store's card shows."""

    model_config = ConfigDict(frozen=True)
    groups: list[GroupV1] = Field(default_factory=list[GroupV1])
    measures: list[MeasureV1] = Field(default_factory=list[MeasureV1])
    first_ms: int | None = None
    last_ms: int | None = None


class StoreV1(StrictModel):
    """One store of the list: its mode, its count and, for counts-only stores, its card."""

    model_config = ConfigDict(frozen=True)
    store: Annotated[str, Field(pattern=r"^[a-z_]{1,32}$")]
    mode: Literal["page", "link", "rows", "counts", "total"]
    total: int
    summary: SummaryV1 | None = None


class SystemTablesV1(StrictModel):
    """``POST /memory/system/tables`` response."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    forget_mark: str | None
    stores: list[StoreV1]
    schema_: dict[str, Any] = Field(alias="schema")


class SystemRowsV1(StrictModel):
    """``POST /memory/system/rows`` response."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    store: BrowsableStore
    columns: list[str]
    rows: list[dict[str, Scalar]]
    total: int
    offset: int
    has_more: bool
    forget_mark: str | None


class StatValueV1(StrictModel):
    model_config = ConfigDict(frozen=True)
    value: Scalar
    count: int


class MonthV1(StrictModel):
    model_config = ConfigDict(frozen=True)
    month: str
    count: int


class BucketV1(StrictModel):
    model_config = ConfigDict(frozen=True)
    bucket: str
    count: int


class SystemStatsV1(StrictModel):
    """``POST /memory/system/stats`` response."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    store: BrowsableStore
    field: str
    kind: Literal["category", "time", "number", "length"]
    total: int
    nulls: int
    values: list[StatValueV1] | None = None
    truncated: bool | None = None
    range: dict[str, int] | None = None
    months: list[MonthV1] | None = None
    percentiles: dict[str, int | float] | None = None
    lengths: list[BucketV1] | None = None


# Rows derived from the listed memories (pure) -------------------------------------------

@dataclass(slots=True)
class Derived:
    """Every browsable store's rows at one pin, and the readable message count.

    ``fresh_until`` is the earliest future expiry of a source the rows or the count read
    (None when none expires): from then on a quote of it is no longer readable, so kept rows
    must not answer (`DerivedCache`).
    """

    rows: dict[str, list[dict[str, Scalar]]]
    messages: int
    fresh_until: int | None = None


@dataclass(frozen=True, slots=True)
class PresentedMemory:
    """One listed memory after Search's delivery projection."""

    memory: ListedMemory
    statement: str
    quotes: tuple[tuple[str | None, int, str | None, str | None, int | None, int, int, str], ...]
    """(session, ordinal, role, speaker, said time, span start, span end, text) of each
    delivered quote."""


def derive(root: RecallSnapshot, presented: Sequence[PresentedMemory], scope: ScopeV1,
           now: int) -> Derived:
    """Every browsable store's rows from the listed memories alone (see the module
    docstring)."""
    listed = {entry.memory.document.memory_id: entry for entry in presented}
    owner_of_revision: dict[str, str] = {}
    for memory_id, entry in listed.items():
        row = entry.memory.document.row
        owner_of_revision[row.current_revision_id] = memory_id
        for replaced in row.replaced:
            owner_of_revision[replaced.revision_id] = memory_id
    memories: list[dict[str, Scalar]] = []
    quotes: list[dict[str, Scalar]] = []
    versions: list[dict[str, Scalar]] = []
    anchored: Counter[str] = Counter()
    namings: list[Naming] = []
    name_rows: list[dict[str, Scalar]] = []
    for memory_id, entry in listed.items():
        document = entry.memory.document
        row, snapshot = document.row, document.snapshot
        memories.append({"memory_id": memory_id, "status": entry.memory.status,
                         "lifecycle": row.lifecycle_state, "kind": snapshot.kind,
                         "created_at_ms": row.created_at, "updated_at_ms": row.updated_at})
        for session, ordinal, role, speaker, said, start, end, text in entry.quotes:
            quotes.append({"memory_id": memory_id, "session_id": session, "ordinal": ordinal,
                           "role": role, "speaker": speaker, "said_at_ms": said,
                           "span_start": start, "span_end": end, "text": text,
                           "text_length": len(text)})
        versions.append({"memory_id": memory_id, "version": row.version, "op": row.op,
                         "reason_code": row.reason_code, "recorded_at_ms": row.recorded_at,
                         "current": True, "statement": entry.statement})
        versions.extend({"memory_id": memory_id, "version": old.version, "op": old.op,
                         "reason_code": old.reason_code, "recorded_at_ms": old.recorded_at,
                         "current": False, "statement": None} for old in row.replaced)
        for anchor in set(snapshot.anchors or ("user",)) | set(snapshot.about_entity_ids):
            anchored[anchor] += 1
        active = row.lifecycle_state == "active"
        for naming in snapshot.naming:
            one = Naming(naming.entity_id, naming.name, naming.name_kind, entry.statement,
                         0, active)
            namings.append(one)
            for shown in entity_names([one]).get(naming.entity_id, []):
                name_rows.append({"name": shown.name, "name_kind": shown.kind,
                                  "subject_id": naming.entity_id, "memory_id": memory_id})
    links: list[dict[str, Scalar]] = []
    for memory_id, entry in listed.items():
        for link in entry.memory.document.row.links:
            target, kind = link.target_key, "memory"
            if link.link_type == "about_entity":
                if target not in anchored:
                    continue
                kind = "subject"
            elif link.link_type == "corrects_history":
                owner = owner_of_revision.get(target)
                if owner is None:
                    continue
                target = owner
            elif target not in listed:
                continue
            links.append({"from_id": memory_id, "link_type": link.link_type,
                          "relation": link.relation, "effective_at_ms": link.effective_at,
                          "to_id": target, "to_kind": kind})
    names = entity_names(namings)
    subjects: list[dict[str, Scalar]] = []
    for subject, count in anchored.items():
        stored = None if subject == "user" else root.get_entity(subject)
        in_scope = stored is not None and (stored.scope_kind, stored.scope_id) == (
            scope.scope_kind, scope.scope_id)
        shown = names.get(subject, [])
        subjects.append({
            "subject_id": subject,
            "type": "user" if subject == "user" else graph_type(stored.entity_type)
            if stored is not None and in_scope else "other",
            "state": "active" if subject == "user" or in_scope else "unknown",
            "memories": count, "name": shown[0].name if shown else None})
    read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
    readable = [source for source in root.scope_sources(scope.scope_id) if read.p_src(source)]
    messages = len({(source.session_id, source.request_id, source.ordinal)
                    for source in readable})
    # Every quote shown is of a readable source of this scope, so their earliest expiry bounds
    # how long these rows stay true.
    expiring = [source.expires_at for source in readable if source.expires_at is not None]
    return Derived(rows={"memories": memories, "quotes": quotes, "versions": versions,
                         "links": links, "subjects": subjects, "names": name_rows},
                   messages=messages, fresh_until=min(expiring, default=None))


MASKED_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "quotes": ("text", "speaker", "session_id"), "versions": ("statement",),
    "subjects": ("name",), "names": ("name",)}
"""The row fields that carry stored text or a caller's own words (a session id), which a
read's mask covers."""
WORD_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "quotes": ("speaker", "session_id"), "subjects": ("name",), "names": ("name",)}
"""The masked fields that hold one word a store derives (a speaker's label, a subject's
name): the read's word mask writes the marker over a whole word that shows a hidden value in
any case (``agent.privacy_projection.PrivacySnapshot.word_mask``)."""


def masked(store: str, rows: Sequence[dict[str, Scalar]], mask: Callable[[str], str],
           words: Callable[[str], str] | None = None) -> list[dict[str, Scalar]]:
    """One store's rows with every stored text passed through ``mask`` (kept secrets while
    hidden, a forgotten value whose sweep has not finished), each word it derives
    (`WORD_FIELDS`) through ``words`` when given, and each quote's length from its masked
    text. A quote whose text the mask changed has no span: its offsets in the original message
    would tell the hidden value's length. Rows are selected, searched, counted and measured
    only after this, so no total, page or statistic depends on a hidden value."""
    fields_ = MASKED_FIELDS.get(store, ())
    if not fields_:
        return list(rows)
    whole = WORD_FIELDS.get(store, ()) if words is not None else ()
    word = mask if words is None else words
    found: list[dict[str, Scalar]] = []
    for row in rows:
        shown = {name: (word if name in whole else mask)(value)
                 if name in fields_ and isinstance(value, str) else value
                 for name, value in row.items()}
        if shown.get("session_id") != row.get("session_id"):
            shown["session_id"] = None
        if store == "quotes" and isinstance(shown.get("text"), str):
            shown["text_length"] = len(str(shown["text"]))
            if shown["text"] != row["text"]:
                shown["span_start"] = shown["span_end"] = None
        found.append(shown)
    return found


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def select_rows(store: str, rows: Sequence[dict[str, Scalar]], *,
                filters: Mapping[str, Scalar], q: str | None,
                order: OrderV1 | None) -> list[dict[str, Scalar]]:
    """The rows a filter, a text search over MASKED text and an order select, in a stable
    order: the order's column (nulls last), then every field as the tie-break."""
    masked = [name for name, column in _treated(store, "MASKED").items()
              if column["type"] == "text"]
    needle = _folded(q.strip()) if q and q.strip() else None
    chosen = [row for row in rows
              if all(row.get(name) == value for name, value in filters.items())
              and (needle is None or any(isinstance(row.get(name), str)
                                         and needle in _folded(str(row[name]))
                                         for name in masked))]
    fields_ = row_fields(store)

    def tie(row: dict[str, Scalar]) -> tuple[str, ...]:
        return tuple("" if row.get(name) is None else str(row.get(name)) for name in fields_)

    chosen.sort(key=tie)
    if order is not None:
        present = [row for row in chosen if row.get(order.field) is not None]
        absent = [row for row in chosen if row.get(order.field) is None]
        present.sort(key=lambda row: _sortable(row[order.field]),
                     reverse=order.dir == "desc")
        chosen = present + absent
    return chosen


def _sortable(value: Scalar) -> tuple[int, float, str]:
    if isinstance(value, bool):
        return 0, float(value), ""
    if isinstance(value, int):
        return 0, float(value), ""
    return 1, 0.0, _folded(str(value))


def page_of(rows: Sequence[dict[str, Scalar]], offset: int, limit: int,
            ) -> tuple[list[dict[str, Scalar]], int, bool]:
    """One page (``limit`` + 1 read for ``has_more``); an offset past the end snaps back to
    the last real page."""
    if offset >= len(rows) and rows:
        offset = (len(rows) - 1) // limit * limit
    elif not rows:
        offset = 0
    window = list(rows[offset:offset + limit + 1])
    return window[:limit], offset, len(window) > limit


def month_of(ms: int) -> str:
    """The UTC month of an epoch-millisecond time, as ``YYYY-MM``."""
    moment = datetime.fromtimestamp(ms / 1000, tz=UTC)
    return f"{moment.year:04d}-{moment.month:02d}"


def nearest_rank(values: Sequence[int], quantile: float) -> int:
    """The nearest-rank quantile of sorted values."""
    rank = max(1, min(len(values), int(quantile * len(values) + 0.999999)))
    return values[rank - 1]


def column_stats(store: str, field_name: str, rows: Sequence[dict[str, Scalar]],
                 ) -> SystemStatsV1:
    """One column's statistics: counts per value, a time range and monthly histogram,
    number percentiles, or (MASKED text) a length histogram only."""
    column = {item["field"]: item for item in columns(store)}[field_name]
    kind = column["stat"]
    values = [row.get(field_name) for row in rows]
    present = [value for value in values if value is not None]
    base: dict[str, Any] = {"store": store, "field": field_name, "kind": kind,
                            "total": len(values), "nulls": len(values) - len(present)}
    if kind == "category":
        counted = Counter(present)
        ordered = sorted(counted.items(), key=lambda item: (-item[1], str(item[0])))
        return SystemStatsV1(**base, values=[
            StatValueV1(value=value, count=count) for value, count in ordered[:MAX_STAT_VALUES]],
            truncated=len(ordered) > MAX_STAT_VALUES)
    if kind == "time":
        times = sorted(value for value in present if isinstance(value, int))
        months = Counter(month_of(value) for value in times)
        return SystemStatsV1(**base, range={"min": times[0], "max": times[-1]} if times else None,
                             months=[MonthV1(month=month, count=count)
                                     for month, count in sorted(months.items())])
    if kind == "number":
        numbers = sorted(value for value in present if isinstance(value, int))
        return SystemStatsV1(**base, percentiles={
            f"p{round(quantile * 100)}": nearest_rank(numbers, quantile)
            for quantile in QUANTILES} if numbers else None)
    lengths = [len(str(value)) for value in present]
    counts = [0] * len(LENGTH_BUCKETS)
    for length in lengths:
        counts[bisect.bisect_right(LENGTH_BUCKETS, length) - 1] += 1
    labels = [f"{low}-{high - 1}" for low, high in zip(LENGTH_BUCKETS, LENGTH_BUCKETS[1:],
                                                         strict=False)]
    labels.append(f"{LENGTH_BUCKETS[-1]}+")
    return SystemStatsV1(**base, lengths=[
        BucketV1(bucket=label, count=count) for label, count in zip(labels, counts, strict=True)])


# Counts-only stores ----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Counted:
    """The group counts of the counts-only stores, read from the indexes (`Aggregates`)."""

    groups: dict[tuple[str, str], list[tuple[str | None, int]]]
    families: list[tuple[str, int, int | None]]
    tombstones: int


class Aggregates:
    """The counts-only stores' summaries, read under one pin's guard (see the module
    docstring).

    Args:
        writer: The sole Writer whose publisher issued ``guard``; only its content-free
            aggregate reads are used.
        scope: The exact read scope.
        guard: The pinned guard whose scoped callback runs on this thread.
    """

    def __init__(self, writer: Writer, scope: ScopeV1, guard: SnapshotReadGuard) -> None:
        self._writer, self._scope, self._guard = writer, scope, guard
        self._reader = writer.indexed_reader()

    def _checked[T](self, read: Callable[[], T]) -> T:
        self._guard.check_operation(self._writer, self._scope)
        return read()

    def read(self) -> dict[str, tuple[int, SummaryV1 | None]]:
        """Each counts-only store's total and card.

        The group counts, which the indexes answer, are read before and after the rest
        (time ranges, quantiles and stored sizes, which read rows once) and must agree: a row
        added, removed or moved to another group meanwhile fails the read instead of mixing
        two states.

        Raises:
            QuoteMemError: ``reception_stale`` when the store changed while it was read; the
                guard's refusal.
        """
        before = self._counted()
        found = self._cards(before)
        if self._counted() != before:
            raise QuoteMemError("reception_stale", "System data changed while it was read")
        return found

    def _counted(self) -> _Counted:
        reader, scope = self._reader, self._scope
        groups: dict[tuple[str, str], list[tuple[str | None, int]]] = {}
        for store, table in COUNTED.items():
            for name in _GROUPS[store]:
                groups[store, name] = self._checked(
                    lambda table=table, name=name: reader.system_groups(table, scope, name))
        return _Counted(
            groups=groups,
            families=self._checked(lambda: reader.system_control_families(scope.scope_id)),
            tombstones=self._checked(lambda: reader.system_tombstones(scope)))

    def _cards(self, counted: _Counted) -> dict[str, tuple[int, SummaryV1 | None]]:
        reader, scope = self._reader, self._scope
        found: dict[str, tuple[int, SummaryV1 | None]] = {}
        for store, table in COUNTED.items():
            total, first, last = self._checked(lambda table=table: reader.system_extent(
                table, scope))
            groups: list[GroupV1] = []
            for name in _GROUPS[store]:
                values = counted.groups[store, name]
                groups.append(GroupV1(name=name, values=[
                    GroupValueV1(value=value, count=count)
                    for value, count in values[:MAX_GROUP_VALUES]],
                    truncated=len(values) > MAX_GROUP_VALUES))
            measures: list[MeasureV1] = []
            for name, quantiles in _MEASURES.get(store, ()):
                picked = self._checked(lambda table=table, name=name, quantiles=quantiles:
                                       reader.system_quantiles(table, scope, name, quantiles))
                measures.append(MeasureV1(name=name, median=picked.get(0.5),
                                          p90=picked.get(0.9)))
            if store == "records":
                total_bytes, largest = self._checked(lambda: reader.system_record_sizes(scope))
                measures.append(MeasureV1(name="body_bytes", total=total_bytes,
                                          largest=largest))
            found[store] = total, SummaryV1(groups=groups, measures=measures, first_ms=first,
                                            last_ms=last)
        families = counted.families
        found["controls"] = sum(count for _, count, _ in families), SummaryV1(groups=[GroupV1(
            name="family", values=[GroupValueV1(value=family, count=count, last_ms=last)
                                   for family, count, last in families])],
            last_ms=max((last for _, _, last in families if last is not None), default=None))
        found["tombstones"] = counted.tombstones, None
        return found


def empty_aggregates() -> dict[str, tuple[int, SummaryV1 | None]]:
    """The counts-only stores of a user the store has never seen."""
    found: dict[str, tuple[int, SummaryV1 | None]] = {
        store: (0, SummaryV1(groups=[GroupV1(name=name, values=[]) for name in _GROUPS[store]]))
        for store in COUNTED}
    found["controls"] = 0, SummaryV1(groups=[GroupV1(name="family", values=[])])
    found["tombstones"] = 0, None
    return found


def tables_document(derived: Derived | None, counted: Mapping[str, tuple[int, SummaryV1 | None]],
                    mark: str | None) -> SystemTablesV1:
    """The tables answer: every store in list order with its mode and count."""
    rows = {} if derived is None else derived.rows
    stores: list[StoreV1] = []
    for store in STORES:
        if store == "memories":
            stores.append(StoreV1(store="memories", mode="page",
                                  total=len(rows.get("memories", []))))
        elif store == "original_text":
            stores.append(StoreV1(store="original_text", mode="link",
                                  total=0 if derived is None else derived.messages))
        elif store in BROWSABLE:
            stores.append(StoreV1(store=store, mode="rows", total=len(rows.get(store, []))))
        else:
            total, summary = counted[store]
            stores.append(StoreV1(store=store, mode="total" if store == "tombstones"
                                  else "counts", total=total, summary=summary))
    return SystemTablesV1(forget_mark=mark, stores=stores, schema=_SCHEMA["stores"])


# The kept derived rows --------------------------------------------------------------------

SYSTEM_CACHE_TTL_MS: Final = 60_000
"""How long kept derived rows may answer again (`DerivedCache`)."""
type DerivedKey = tuple[str, int, int, str, tuple[object, ...] | None]
"""Scope, commit sequence, hold generation, pinned root and Search hiding identity."""


class DerivedCache:
    """The last derived rows built, answered again under the same key, as `GraphCache`
    keeps the last graph: paging a store or reading a column's statistics does not list the
    scope again while nothing changed.

    The key is read inside the pinned read, before the build: the scope, the Writer's
    commit sequence, hold generation, pinned root and Search hiding identity.
    An incomparable identity clears the cache. Rows are kept only when the commit
    sequence and hold generation are the same after the build, for at most
    `SYSTEM_CACHE_TTL_MS`, since time-based statuses move with the clock, and never past the
    rows' ``fresh_until``, when a source they read expires. A read with any
    other key drops them, and every forget, forget confirmation and user deletion clears
    them (``AgentStore.forget_graphs``), so a forgotten memory's text does not stay in the
    process.

    Args:
        clock: Trusted wall clock in epoch milliseconds.
        ttl_ms: How long kept rows may answer.
    """

    def __init__(self, clock: Callable[[], int], ttl_ms: int = SYSTEM_CACHE_TTL_MS) -> None:
        self._clock, self._ttl_ms = clock, ttl_ms
        self._lock = threading.Lock()
        self._kept: tuple[DerivedKey, Derived, int] | None = None

    def get(self, key: DerivedKey) -> Derived | None:
        """The rows kept under ``key`` while they are fresh; any other key drops them."""
        with self._lock:
            kept = self._kept
            if kept is None:
                return None
            now = self._clock()
            ends = kept[1].fresh_until
            if kept[0] != key or now - kept[2] >= self._ttl_ms or (
                    ends is not None and now >= ends):
                self._kept = None
                return None
            return kept[1]

    def put(self, key: DerivedKey, derived: Derived) -> None:
        """Keep ``derived`` under ``key`` in place of any kept rows."""
        with self._lock:
            self._kept = key, derived, self._clock()

    def clear(self) -> None:
        """Drop the kept rows (a forget, its confirmation or a user deletion)."""
        with self._lock:
            self._kept = None

    @property
    def keeps(self) -> bool:
        """Whether rows are kept."""
        with self._lock:
            return self._kept is not None


# The service ------------------------------------------------------------------------------

class SystemData:
    """Read one user's system data through the registered Search pin (see the module
    docstring).

    Args:
        writer: The sole Writer, used only for the pin's guard, Controls the listing reads
            and content-free aggregates.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        clock: Trusted wall clock in epoch milliseconds.
        cache: The kept derived rows to answer from and to fill; None builds every time.
    """

    def __init__(self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider, *,
                 clock: Callable[[], int], cache: DerivedCache | None = None) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "System data requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth, self._clock = writer, publisher, auth, clock
        self._cache = cache

    @cached_property
    def _shadow_key(self) -> ShadowKey:
        return ShadowKey(self._writer.bind_content)

    def tables(self, request: SystemTablesRequestV1, mark: str | None) -> bytes:
        """The tables answer as JSON bytes, encoded under the pin."""
        return self._pinned(request.scope, lambda derived, counted: tables_document(
            derived, counted, mark).model_dump_json(by_alias=True).encode("utf-8"),
            aggregates=True, empty=lambda: tables_document(
                None, empty_aggregates(), mark).model_dump_json(by_alias=True).encode("utf-8"))

    def rows(self, request: SystemRowsRequestV1, mark: str | None,
             mask: Callable[[str], str] | None = None,
             words: Callable[[str], str] | None = None) -> bytes:
        """One page of one browsable store as JSON bytes, encoded under the pin; ``mask``
        hides what the read hides before any row is selected, ``words`` in the words a store
        derives (`masked`)."""
        check_rows(request)

        def answer(rows: Sequence[dict[str, Scalar]]) -> bytes:
            chosen = select_rows(request.store, rows, filters=request.filter, q=request.q,
                                 order=request.order)
            page, offset, more = page_of(chosen, request.offset, request.limit)
            fields_ = row_fields(request.store)
            return SystemRowsV1(
                store=request.store, columns=list(fields_),
                rows=[{name: row.get(name) for name in fields_} for row in page],
                total=len(chosen), offset=offset, has_more=more, forget_mark=mark,
            ).model_dump_json().encode("utf-8")

        return self._pinned(request.scope, lambda derived, _: answer(
            _shown(derived, request.store, mask, words)), aggregates=False,
            empty=lambda: answer([]))

    def stats(self, request: SystemStatsRequestV1,
              mask: Callable[[str], str] | None = None,
              words: Callable[[str], str] | None = None) -> bytes:
        """One column's statistics as JSON bytes, encoded under the pin; ``mask`` and
        ``words`` as for `rows`."""
        check_stats(request)

        def answer(rows: Sequence[dict[str, Scalar]]) -> bytes:
            chosen = select_rows(request.store, rows, filters=request.filter, q=request.q,
                                 order=None)
            return column_stats(request.store, request.field, chosen).model_dump_json(
                exclude_none=True).encode("utf-8")

        return self._pinned(request.scope, lambda derived, _: answer(
            _shown(derived, request.store, mask, words)), aggregates=False,
            empty=lambda: answer([]))

    def _pinned(
        self, scope: ScopeV1,
        build: Callable[[Derived, Mapping[str, tuple[int, SummaryV1 | None]]], bytes], *,
        aggregates: bool, empty: Callable[[], bytes],
    ) -> bytes:
        """Build one answer inside the scope's pinned Search callback.

        Raises:
            QuoteMemError: The authorization, pin and projection refusals of a Search
                (``index_rebuilding`` while a forget or erasure is unfinished);
                ``delivery_busy`` when forgets kept changing the store; ``reception_stale``
                when a counts-only store changed while it was read.
        """
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            return empty()  # Never registered: nothing to show, and a read registers nothing.
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        context = self._publisher.begin_search(grant, query_time=self._clock())
        now = context.query_time
        body: list[bytes] = []
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                # What an accepted forget withholds is left out, as its erasure will leave
                # it out; a forget accepted meanwhile makes the answer build again.
                # The cache key is read here, under the pin and before the build; derived rows
                # are kept only when no commit and no hold changed while they were built.
                cache = self._cache
                for _ in range(_PAGE_ATTEMPTS):
                    holds = hold_generation(self._writer, scope.scope_id)
                    hiding = scope_hiding(self._writer, root, scope, now=now,
                                          digest=self._shadow_key)
                    hides = hiding.identity
                    if hides is None and cache is not None:
                        cache.clear()
                    key: DerivedKey = (scope.scope_id, self._writer.get_counter("commit_seq"),
                                     holds, root.root_identity, hides)
                    kept = None if cache is None or hides is None else cache.get(key)
                    derived = kept if kept is not None else self._derive(root, scope, now, hiding)
                    counted = (Aggregates(self._writer, scope, guard).read() if aggregates
                               else {})
                    built = build(derived, counted)
                    if hold_generation(self._writer, scope.scope_id) == holds:
                        guard.check_operation(self._writer, scope)
                        if kept is None and cache is not None and hides is not None and (
                                self._writer.get_counter("commit_seq") == key[1]):
                            cache.put(key, derived)
                        body.append(built)
                        return
                raise QuoteMemError("delivery_busy", "Forgets kept changing the system data")

            guard.consume_search(context, operation)
        if len(body) != 1:
            raise QuoteMemError("service_unhealthy", "System data was not delivered once")
        return body[0]

    def _derive(self, root: RecallSnapshot, scope: ScopeV1, now: int, hiding: Hiding) -> Derived:
        listed = hiding.listing(root, scope, now=now, cache=self._publisher.recall_corpora(root))
        labels = stored_labels(self._writer, scope, pending=bool(hiding.held))
        return derive(root, self._present(root, listed, scope, now, labels), scope, now)

    def _present(self, root: RecallSnapshot, listed: tuple[ListedMemory, ...], scope: ScopeV1,
                 now: int, labels: Callable[[str], str | None]) -> list[PresentedMemory]:
        """Each listed memory's statement and quotes as Search's delivery projection
        presents them, `PROJECTION_CHUNK` memories at a time."""
        found: list[PresentedMemory] = []
        for start in range(0, len(listed), PROJECTION_CHUNK):
            chunk = listed[start:start + PROJECTION_CHUNK]
            projections = delivery_projections(
                root, scope=scope, returned=tuple(ReturnedMemoryV1(
                    kind="memory", object_id=memory.document.memory_id,
                    revision_id=memory.document.row.current_revision_id,
                    content_hash=memory.document.row.content_hash, rank=rank, score=0.0,
                ) for rank, memory in enumerate(chunk, 1)),
                mode="plain", at_time=now, replaced=True,
                speakers=quote_speakers(self._writer, root, scope,
                                        [memory.document.snapshot for memory in chunk],
                                        now=now),
            )
            for memory, projection in zip(chunk, projections, strict=True):
                presented = projection.memory
                if presented is None:
                    raise QuoteMemError("service_unhealthy",
                                        "A listed memory has no presentation")
                quotes: list[tuple[str | None, int, str | None, str | None, int | None, int, int,
                                   str]] = []
                for line in presented.quotes.lines:
                    source = root.get_source(line.evidence_id)
                    if source is None or not line.quote:
                        continue
                    quotes.append((labels(source.session_id), source.ordinal, line.role,
                                   line.speaker, source.source_observed_at, line.byte_start,
                                   line.byte_end, line.quote))
                found.append(PresentedMemory(memory, presented.statement, tuple(quotes)))
        return found


def _shown(derived: Derived, store: str, mask: Callable[[str], str] | None,
           words: Callable[[str], str] | None = None) -> Sequence[dict[str, Scalar]]:
    rows = derived.rows[store]
    return rows if mask is None else masked(store, rows, mask, words)
