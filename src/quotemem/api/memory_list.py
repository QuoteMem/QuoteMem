"""List one user's memories for the agent profile: ``POST /memory/list`` and ``memories``.

A plugin user has no other place to see everything the service remembers about them.
`MemoryListing` reads the scope through the same registered Search pin as an
interactive Search (`StoreReadModel.begin_search` / ``pin_search``), lists every memory
a plain read admits (`quotemem.core.recall.agent_listing`), and gives each the status Search's
``Status:`` line gives it, read from the whole store (`quotemem.core.recall_agent.standing`):
``current`` (still holds, including a past event that is still true), ``past`` (replaced,
retracted or ended) or ``possibly_outdated`` (a newer memory contradicts it, or a newer
user message that no memory holds says it changed, and no memory settled it).

A committed forget changes the rows. Each listing uses the readable rows at
its pin. Only complete, readable groups supply quotes. The
counts count only what is listed. The response is encoded inside the guarded callback, so
a privacy commit that revokes the pin fails the read instead of releasing withdrawn bytes.

Order: ``updated_at_ms`` descending, then ``memory_id`` ascending. The cursor is the last
listed memory's key, so a page boundary stays stable while memories are added. A user
the store has never seen gets an empty list, never an error, and is not registered.
``memory_ids`` narrows a page to the listed memories it names (a detail view reads one
memory's fields this way); the counts and every link are still read over every listed memory,
so a narrowed page shows a memory exactly as the full listing does, and a name that is not
listed (forgotten, withheld, hidden or unknown) is simply absent.

Each listed memory's ``source`` (`ListedSourceV1`: the tool whose Add saved it) is null in
the store's own listing; the agent gateway fills it from ``quotemem.agent.sources``.

Every stored field a person can read is listed with the memory, read from its current
version at the same pin (`listed_fields`):

- ``subjects``: its primary anchor and the entities it is about, each with a type and names
  exactly as ``/memory/graph`` sends them (`quotemem.api.memory_graph.entity_names`, over
  every listed memory: a name leaves with the memory that gave it) and the tie to the user
  the version states (``tie``, a closed code); never the stored type text or an entity's
  free text.
- ``values``: the values the statement states (place, time, number, money, contact, id),
  each by its words in the statement, sent only when the listed statement shows them. Both
  come from the version's structure, and only while it was located in this very version
  (`quotemem.structure.read.structure_of`).
- ``time``: its own time: the bounds, granularity and anchor, and the source's time words
  only when the statement or a listed quote shows them.
- ``trust``, ``origin``, ``security_level``, ``sensitivity`` and its ``sensitivity_basis``
  (stated by the source or classified by policy), ``importance``, ``keywords``,
  ``activation``, ``last_confirmed_at_ms`` and ``versions`` (its version number).
- ``links``: every link between two listed memories, either way, with the other memory's
  statement: ``supersedes`` / ``superseded_by`` (with the relation), ``contradicts`` /
  ``contradicted_by`` and ``corrects_history`` / ``corrected_by``. A link to a memory that
  is not listed (forgotten, withheld or hidden) is left out.
- ``support_groups``: the usable support groups (``p_quote``) as indexes of the listed
  quotes that support the statement together; ``quotes_omitted`` counts the readable quotes
  past the four a listing shows (History lists them all).
- Each quote's ``source_kind`` and ``trust``: what kind of message it quotes (a user's,
  an assistant's, a tool's) and the trust that message was stored with.
"""

from __future__ import annotations

import base64
import binascii
import json
import unicodedata
from collections.abc import Callable, Sequence
from functools import cached_property
from typing import Annotated, Final, Literal, TypedDict

from pydantic import ConfigDict, Field, ValidationError, field_validator

from quotemem.api.bench_search import (
    ShadowKey,
    note_listed,
    quote_speakers,
    scope_hiding,
)
from quotemem.core.delivery import MemoryPresentation, delivery_projections, diary_date
from quotemem.core.entities import (
    ActivationMode,
    EvidenceKind,
    MemorySnapshotV2,
    Origin,
    SensitivityBasis,
    SupersedeRelation,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import scope_id
from quotemem.core.query import ReturnedMemoryV1, ScopeV1
from quotemem.core.readability import Readability
from quotemem.core.recall import ListedMemory, agent_hidden
from quotemem.core.recall_agent import Status
from quotemem.core.recall_snapshot import MemoryLinkV2, RecallSnapshot
from quotemem.core.semantic import (
    SecurityLevel,
    SourceTimeExpressionV1,
    TimeGranularity,
    TrustTier,
)
from quotemem.core.sensitivity import SensitivityClass
from quotemem.core.technical_types import ExternalId
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.metadata import StrictModel
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer
from quotemem.structure.read import StructureAbsent, structure_of, tie_of
from quotemem.structure.records import StructureValueV1, TieKind, ValueKind

MAX_LIST_LIMIT: Final = 200
DEFAULT_LIST_LIMIT: Final = 50
STATUSES: Final[tuple[Status, ...]] = ("current", "past", "possibly_outdated")

type StatusFilter = Literal["current", "past", "possibly_outdated", "all"]


class MemoryListRequestV1(StrictModel):
    """``POST /memory/list``: one page of a user's memories; ``memory_ids`` keeps only the
    listed memories it names."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    user_id: Annotated[ExternalId, Field(repr=False)]
    status: StatusFilter = "all"
    limit: Annotated[int, Field(ge=1, le=MAX_LIST_LIMIT)] = DEFAULT_LIST_LIMIT
    cursor: Annotated[str | None, Field(max_length=512)] = None
    memory_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]],
        Field(min_length=1, max_length=MAX_LIST_LIMIT),
    ] | None = None

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("The user id must contain valid Unicode") from None
        return value

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class ListedQuoteV1(StrictModel):
    """One quoted line: who said it, when (null when the source had no time) and what.
    ``utc_offset_minutes`` is the sender's UTC offset when the message stated one, so a
    reader can show the sender's own day; null for UTC or none stated. ``source_kind`` is
    the kind of message it quotes and ``trust`` the trust that message was stored with
    (a user's message is ``reported``, an assistant's ``inferred``)."""

    model_config = ConfigDict(frozen=True)
    role: str | None
    speaker: str | None = None
    said_at_ms: int | None
    utc_offset_minutes: int | None = None
    text: str
    source_kind: EvidenceKind | None = None
    trust: TrustTier | None = None
    diary_date: str | None = Field(default=None, exclude_if=lambda value: value is None)


type ListedNameKind = Literal["name", "alias", "former", "descriptive"]
type ListedLinkKind = Literal["supersedes", "superseded_by", "contradicts", "contradicted_by",
                              "corrects_history", "corrected_by", "possible_match"]


class ListedNameV1(StrictModel):
    """One name of a subject, as ``/memory/graph`` sends it."""

    model_config = ConfigDict(frozen=True)
    name: str
    kind: ListedNameKind


class ListedSubjectV1(StrictModel):
    """One entity a memory is anchored to: its primary anchor or one it is about. The type
    is one of ``/memory/graph``'s entity types (``user`` for the user's own); ``tie``
    is how this version states the entity is tied to the user (a closed code), when it does."""

    model_config = ConfigDict(frozen=True)
    entity_id: str
    entity_type: str
    role: Literal["primary", "about"]
    names: list[ListedNameV1]
    possible_matches: Annotated[list[str], Field(exclude_if=lambda value: not value)] = []
    tie: TieKind | None = None


class ListedValueV1(StrictModel):
    """One value the statement states (a place, a time, an amount...): its kind and its words
    in the statement as listed."""

    model_config = ConfigDict(frozen=True)
    kind: ValueKind
    text: str


class ListedTimeV1(StrictModel):
    """When a memory's fact holds, as stored with it.

    ``expression`` is the source's time words, sent only when the statement or a listed
    quote shows them (null otherwise, with its ``expression_kind`` still sent);
    ``valid_from_ms`` / ``valid_to_ms`` are the stored bounds (epoch milliseconds, read at
    ``granularity`` in the sender's ``utc_offset_minutes``); ``anchored_from`` says what
    the time was read from, and ``anchor_time_ms`` the message time it was read against.
    """

    model_config = ConfigDict(frozen=True)
    expression: str | None
    expression_kind: Literal["none", "absolute", "relative"]
    valid_from_ms: int | None
    valid_to_ms: int | None
    granularity: TimeGranularity
    anchored_from: Literal[
        "source_observed_at", "absolute_source_text", "unanchored", "not_applicable"]
    anchor_time_ms: int | None
    utc_offset_minutes: int | None


class ListedLinkV1(StrictModel):
    """One link between two listed memories, read from this memory's side: ``memory_id``
    and ``statement`` are the other memory's. ``relation`` and ``effective_at_ms`` belong to
    a ``supersedes`` / ``superseded_by`` link (an update's date, when it has one)."""

    model_config = ConfigDict(frozen=True)
    kind: ListedLinkKind
    memory_id: str
    statement: str
    relation: SupersedeRelation | None = None
    effective_at_ms: int | None = None


class ListedSourceV1(StrictModel):
    """The Add behind one memory: the tool its request named (``x-quotemem-client``, not a
    verified identity; ``unknown`` without one), its version, when the service saw the Add,
    and what the Add did to the memory."""

    model_config = ConfigDict(frozen=True)
    client: str
    version: str | None
    at_ms: int
    action: Literal["added", "corrected", "supplemented", "unchanged"]


class ListedMemoryV1(StrictModel):
    """One listed memory.

    ``source`` is the tool whose Add saved it, as that tool named itself
    (``quotemem.agent.sources``); null when the service kept no record of it.
    """

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    status: Status
    kind: str
    created_at_ms: int
    updated_at_ms: int
    quotes: list[ListedQuoteV1]
    supersedes: list[str]
    superseded_by: str | None
    source: ListedSourceV1 | None = None
    subjects: list[ListedSubjectV1] = []
    time: ListedTimeV1 | None = None
    trust: TrustTier | None = None
    origin: Origin | None = None
    security_level: SecurityLevel | None = None
    sensitivity: list[SensitivityClass] = []
    sensitivity_basis: list[SensitivityBasis] = []
    importance: float | None = None
    keywords: list[str] = []
    values: list[ListedValueV1] = []
    activation: ActivationMode | None = None
    last_confirmed_at_ms: int | None = None
    versions: int = 1
    links: list[ListedLinkV1] = []
    support_groups: list[list[int]] = []
    quotes_omitted: int = 0
    source_removed: bool = Field(default=False, exclude_if=lambda value: not value)
    """A forget withheld words the memory quotes: it keeps its statement and ``quotes`` hold
    what is left of them, perhaps nothing. Sent only then."""


class StatusCountsV1(StrictModel):
    """How many listed memories have each status (every status, whatever the filter)."""

    model_config = ConfigDict(frozen=True)
    current: int = 0
    past: int = 0
    possibly_outdated: int = 0


class MemoryListV1(StrictModel):
    """``POST /memory/list`` response."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    memories: list[ListedMemoryV1]
    next_cursor: str | None
    counts: StatusCountsV1
    pending_forget: bool = False


_PAGE_ATTEMPTS = 3
"""How often a listing is built again because a forget was accepted while it was built."""


def parse_list_request(body: bytes) -> MemoryListRequestV1:
    """Parse one ``/memory/list`` body; ``invalid_request`` for any body it does not accept."""
    try:
        return MemoryListRequestV1.model_validate_json(body)
    except ValidationError:
        raise QuoteMemError("invalid_request", "Memory list request is invalid") from None


def encode_cursor(updated_at_ms: int, memory_id: str) -> str:
    """The opaque cursor after one listed memory."""
    raw = json.dumps([updated_at_ms, memory_id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, str]:
    """The (updated_at_ms, memory_id) key a cursor names; ``invalid_request`` otherwise."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value = json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise QuoteMemError("invalid_request", "The cursor is invalid") from None
    if not (isinstance(value, list) and len(value) == 2 and type(value[0]) is int  # pyright: ignore[reportUnknownArgumentType]
            and isinstance(value[1], str)):
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return value[0], value[1]


def _order(memory: ListedMemory) -> tuple[int, str]:
    return -memory.document.row.updated_at, memory.document.memory_id


class ListedFieldValues(TypedDict):
    """The `ListedMemoryV1` fields `ListedFields.of` reads."""

    subjects: list[ListedSubjectV1]
    time: ListedTimeV1
    trust: TrustTier
    origin: Origin
    security_level: SecurityLevel
    sensitivity: list[SensitivityClass]
    sensitivity_basis: list[SensitivityBasis]
    importance: float
    keywords: list[str]
    values: list[ListedValueV1]
    activation: ActivationMode
    last_confirmed_at_ms: int | None
    versions: int
    links: list[ListedLinkV1]
    support_groups: list[list[int]]
    quotes_omitted: int


_LINK_ORDER: Final[dict[str, int]] = {
    "supersedes": 0, "superseded_by": 1, "contradicts": 2, "contradicted_by": 3,
    "corrects_history": 4, "corrected_by": 5}
_FORWARD: Final[dict[str, ListedLinkKind]] = {
    "supersedes": "supersedes", "contradicts": "contradicts",
    "corrects_history": "corrects_history"}
_BACKWARD: Final[dict[str, ListedLinkKind]] = {
    "supersedes": "superseded_by", "contradicts": "contradicted_by",
    "corrects_history": "corrected_by"}


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


class ListedFields:
    """The person-readable stored fields of a listing's memories (see the module docstring).

    Built once per page over every listed memory at the listing's pin, so a link or a name
    reaches only memories the listing itself admits.

    Args:
        root: The pin's snapshot the listing read.
        listed: Every listed memory.
        scope: The listing's exact scope.
        now: The read's trusted clock.
    """

    def __init__(self, root: RecallSnapshot, listed: Sequence[ListedMemory], scope: ScopeV1,
                 now: int) -> None:
        # Imported here: the graph module imports this one.
        from quotemem.api.memory_graph import Naming, entity_names, graph_type

        self._root, self._scope, self._graph_type = root, scope, graph_type
        self._read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
        self._by_id = {memory.document.memory_id: memory for memory in listed}
        self._types: dict[str, str] = {}
        revisions: dict[str, str] = {}
        for memory in listed:
            row = memory.document.row
            revisions[row.current_revision_id] = memory.document.memory_id
            for entry in row.replaced:
                revisions[entry.revision_id] = memory.document.memory_id
        found: dict[str, dict[tuple[str, str], ListedLinkV1]] = {}

        def add(own: str, kind: ListedLinkKind, other: str, link: MemoryLinkV2) -> None:
            relation = link.relation if link.link_type == "supersedes" else None
            found.setdefault(own, {}).setdefault((kind, other), ListedLinkV1(
                kind=kind, memory_id=other,
                statement=self._by_id[other].document.snapshot.statement, relation=relation,
                effective_at_ms=link.effective_at if relation is not None else None))

        for memory in listed:
            own = memory.document.memory_id
            for link in memory.document.row.links:
                if link.link_type == "about_entity":
                    continue
                other = (revisions.get(link.target_key) if link.link_type == "corrects_history"
                         else link.target_key)
                if other is None or other == own or other not in self._by_id:
                    continue
                add(own, _FORWARD[link.link_type], other, link)
                add(other, _BACKWARD[link.link_type], own, link)
        self._links = {own: sorted(links.values(), key=lambda link: (
            _LINK_ORDER[link.kind], link.memory_id)) for own, links in found.items()}
        names = entity_names([
            Naming(naming.entity_id, naming.name, naming.name_kind,
                   memory.document.snapshot.statement, memory.document.row.created_at,
                   memory.document.row.lifecycle_state == "active")
            for memory in listed for naming in memory.document.snapshot.naming])
        self._names = {entity: [ListedNameV1(name=name.name, kind=name.kind) for name in given]
                       for entity, given in names.items()}
        self._possible = root.possible_matches(
            scope.scope_id, (anchor for item in listed
                             if item.document.row.retired_at is None
                             for anchor in item.document.snapshot.anchors))
        if self._possible:
            by_entity: dict[str, list[str]] = {}
            for item in listed:
                if item.document.row.retired_at is not None:
                    continue
                for entity in item.document.snapshot.anchors:
                    by_entity.setdefault(entity, []).append(item.document.memory_id)
            for item in listed:
                other_ids = {key for entity in item.document.snapshot.anchors
                             for candidate in self._possible.get(entity, ())
                             for key in by_entity.get(candidate, ())}
                own = item.document.memory_id
                for key in sorted(other_ids - {own}):
                    self._links.setdefault(own, []).append(ListedLinkV1(
                        kind="possible_match", memory_id=key,
                        statement=self._by_id[key].document.snapshot.statement))


    def _type(self, entity_id: str) -> str:
        """``user`` for the user's own; an active entity of the scope's mapped type, else
        ``other`` (the stored type text is never sent)."""
        if entity_id == "user":
            return "user"
        known = self._types.get(entity_id)
        if known is None:
            row = self._root.get_entity(entity_id)
            in_scope = row is not None and (row.scope_kind, row.scope_id) == (
                self._scope.scope_kind, self._scope.scope_id)
            known = self._graph_type(row.entity_type) if row is not None and in_scope else "other"
            self._types[entity_id] = known
        return known

    def of(self, memory: ListedMemory, presented: MemoryPresentation,
           quotes: Sequence[ListedQuoteV1], spans: Sequence[tuple[str, int, int]],
           ) -> ListedFieldValues:
        """One listed memory's fields, given its listed quotes and their spans."""
        document = memory.document
        snapshot, row = document.snapshot, document.row
        structure = structure_of(snapshot)
        return ListedFieldValues(
            subjects=[ListedSubjectV1(
                entity_id=anchor, entity_type=self._type(anchor),
                possible_matches=self._possible.get(anchor, []),
                role="primary" if index == 0 else "about", names=self._names.get(anchor, []),
                tie=None if isinstance(structure, StructureAbsent) else tie_of(structure, anchor))
                for index, anchor in enumerate(snapshot.anchors)],
            time=_time(snapshot, presented.statement, quotes),
            trust=snapshot.trust_tier, origin=snapshot.origin,
            security_level=snapshot.security_level,
            sensitivity=list(snapshot.sensitivity_classes),
            sensitivity_basis=list(snapshot.sensitivity_basis), importance=snapshot.importance,
            keywords=list(snapshot.keywords),
            values=[] if isinstance(structure, StructureAbsent) else listed_values(
                snapshot, structure.values, presented.statement),
            activation=row.activation_mode,
            last_confirmed_at_ms=snapshot.last_confirmed_at, versions=row.version,
            links=self._links.get(document.memory_id, []),
            support_groups=self._groups(snapshot, spans),
            quotes_omitted=presented.quotes.omitted,
        )

    def _groups(self, snapshot: MemorySnapshotV2, spans: Sequence[tuple[str, int, int]],
                ) -> list[list[int]]:
        """The usable support groups (``p_quote``) as indexes of the listed quotes; a group
        none of whose quotes is listed is left out, and each group is listed once."""
        listed = {key: index for index, key in enumerate(spans)}
        groups: list[list[int]] = []
        for group in self._read.p_quote(snapshot).groups:
            members = sorted({listed[key] for position in snapshot.support_groups[group]
                              if (key := _span_key(snapshot, position)) in listed})
            if members and members not in groups:
                groups.append(members)
        return sorted(groups)


def listed_values(snapshot: MemorySnapshotV2, values: Sequence[StructureValueV1], statement: str,
            ) -> list[ListedValueV1]:
    """The values the statement states, each by its first statement span's words. A value
    with no statement span, or whose words the listed statement does not show, is left out:
    a value sends no byte the statement does not already show."""
    found: list[ListedValueV1] = []
    for value in values:
        if not value.statement:
            continue
        start, end = value.statement[0]
        text = snapshot.statement[start:end].strip()
        listed = ListedValueV1(kind=value.kind, text=text)
        if text and text in statement and listed not in found:
            found.append(listed)
    return found


def _span_key(snapshot: MemorySnapshotV2, position: int) -> tuple[str, int, int]:
    span = snapshot.quote_spans[position]
    return span.evidence_id, span.byte_start, span.byte_end


def _time(snapshot: MemorySnapshotV2, statement: str, quotes: Sequence[ListedQuoteV1],
          ) -> ListedTimeV1:
    """A memory's own time; its source words only when the statement or a listed quote
    shows them."""
    expression = snapshot.time_expr
    words: str | None = None
    if isinstance(expression, SourceTimeExpressionV1):
        folded = _folded(expression.text)
        if folded in _folded(statement) or any(folded in _folded(quote.text) for quote in quotes):
            words = expression.text
    anchor = snapshot.anchored_from
    return ListedTimeV1(
        expression=words, expression_kind=expression.kind, valid_from_ms=snapshot.valid_from,
        valid_to_ms=snapshot.valid_to, granularity=snapshot.time_granularity,
        anchored_from=anchor.kind, anchor_time_ms=anchor.source_time,
        utc_offset_minutes=anchor.utc_offset_minutes)


def listing_page(
    root: RecallSnapshot,
    listed: tuple[ListedMemory, ...],
    request: MemoryListRequestV1,
    *,
    now: int,
    pending_forget: bool = False,
    speakers: Callable[[tuple[ListedMemory, ...]], dict[tuple[str, int, int], str | None]],
) -> MemoryListV1:
    """One page of a listing, its quotes re-derived by Search's delivery projection.

    Args:
        root: The pin's snapshot the listing read.
        listed: Every listed memory with its status.
        request: The page request.
        now: The read's trusted clock.
        pending_forget: Search is hiding memories pending a forget decision.
        speakers: Resolves the page's quoted spans' speakers.

    Returns:
        The page, its cursor and the counts of every listed memory.

    Raises:
        QuoteMemError: ``invalid_request`` for a bad cursor; the projection's refusals.
    """
    ordered = sorted(listed, key=_order)
    counts = {status: 0 for status in STATUSES}
    for memory in ordered:
        counts[memory.status] += 1
    wanted = None if request.memory_ids is None else frozenset(request.memory_ids)
    selected = [memory for memory in ordered
                if (request.status == "all" or memory.status == request.status)
                and (wanted is None or memory.document.memory_id in wanted)]
    if request.cursor is not None:
        updated, memory_id = decode_cursor(request.cursor)
        selected = [memory for memory in selected if _order(memory) > (-updated, memory_id)]
    page = tuple(selected[:request.limit])
    more = len(selected) > request.limit
    shown = {memory.document.memory_id for memory in ordered}
    successors: dict[str, ListedMemory] = {}
    for memory in ordered:  # Newest first: the newest successor wins.
        for link in memory.document.row.links:
            if link.link_type == "supersedes" and link.target_key in shown:
                successors.setdefault(link.target_key, memory)
    scope = request.scope
    projections = delivery_projections(
        root, scope=scope, returned=tuple(ReturnedMemoryV1(
            kind="memory", object_id=memory.document.memory_id,
            revision_id=memory.document.row.current_revision_id,
            content_hash=memory.document.row.content_hash, rank=rank, score=0.0,
        ) for rank, memory in enumerate(page, 1)),
        mode="plain", at_time=now, speakers=speakers(page), replaced=True,
    ) if page else ()
    fields = ListedFields(root, ordered, scope, now) if page else None
    memories: list[ListedMemoryV1] = []
    for memory, projection in zip(page, projections, strict=True):
        presented = projection.memory
        if presented is None or fields is None:
            raise QuoteMemError("service_unhealthy", "A listed memory has no presentation")
        quotes: list[ListedQuoteV1] = []
        spans: list[tuple[str, int, int]] = []
        for line in presented.quotes.lines:
            source = root.get_source(line.evidence_id)
            if source is None or not line.quote:
                continue
            quotes.append(ListedQuoteV1(role=line.role, speaker=line.speaker,
                                        said_at_ms=source.source_observed_at,
                                        utc_offset_minutes=source.utc_offset_minutes or None,
                                        text=line.quote, source_kind=source.kind,
                                        trust=source.trust_tier,
                                        diary_date=diary_date(
                                            source.kind, source.session_id,
                                            source.source_observed_at, source.utc_offset_minutes)))
            spans.append((line.evidence_id, line.byte_start, line.byte_end))
        row = memory.document.row
        successor = successors.get(memory.document.memory_id)
        memories.append(ListedMemoryV1(
            memory_id=memory.document.memory_id, statement=presented.statement,
            status=memory.status, kind=presented.kind, created_at_ms=row.created_at,
            updated_at_ms=row.updated_at, quotes=quotes,
            supersedes=sorted(link.target_key for link in row.links
                              if link.link_type == "supersedes" and link.target_key in shown),
            superseded_by=None if successor is None else successor.document.memory_id,
            source_removed=presented.source_removed,
            **fields.of(memory, presented, quotes, spans),
        ))
    last = page[-1].document if page else None
    return MemoryListV1(
        memories=memories,
        next_cursor=encode_cursor(last.row.updated_at, last.memory_id)
        if more and last is not None else None,
        counts=StatusCountsV1(**counts), pending_forget=pending_forget,
    )


class MemoryListing:
    """List one user's memories through the registered Search pin (see the module docstring).

    Args:
        writer: The sole Writer, read only.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        clock: Trusted wall clock in epoch milliseconds.
    """

    def __init__(
        self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider, *,
        clock: Callable[[], int],
    ) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "Listing requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth, self._clock = writer, publisher, auth, clock

    @cached_property
    def _shadow_key(self) -> ShadowKey:
        return ShadowKey(self._writer.bind_content)

    def consume(self, request: MemoryListRequestV1, consumer: Callable[[MemoryListV1], None],
                ) -> None:
        """Deliver one page to ``consumer`` while the scope's pin is held.

        Raises:
            QuoteMemError: ``invalid_request`` for a bad cursor; the authorization, pin and
                projection refusals of a Search (``index_rebuilding`` while a forget or
                erasure is unfinished).
        """
        if request.cursor is not None:
            decode_cursor(request.cursor)
        scope = request.scope
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            # Never registered: nothing to list, and a listing registers nothing.
            consumer(MemoryListV1(memories=[], next_cursor=None, counts=StatusCountsV1()))
            return
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        context = self._publisher.begin_search(grant, query_time=self._clock())
        now = context.query_time
        # An Add of the scope builds its listing in the background for a while
        # (`SearchUseCase.warm`), so the next page finds it built.
        note_listed(self._publisher, scope.scope_id)
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                # What an accepted forget withholds is left out, as its erasure will leave
                # it out; a forget accepted while the page is built makes it build again.
                for _ in range(_PAGE_ATTEMPTS):
                    holds = hold_generation(self._writer, request.scope.scope_id)
                    page = self._page(root, request, now)
                    if hold_generation(self._writer, request.scope.scope_id) == holds:
                        consumer(page)
                        return
                raise QuoteMemError("delivery_busy", "Forgets kept changing the listing")

            guard.consume_search(context, operation)

    def _page(self, root: RecallSnapshot, request: MemoryListRequestV1, now: int) -> MemoryListV1:
        """One page of the scope's listing at ``root``, without withheld memories."""
        scope = request.scope
        hiding = scope_hiding(self._writer, root, scope, now=now, digest=self._shadow_key)
        listed = hiding.listing(root, scope, now=now, cache=self._publisher.recall_corpora(root))
        return listing_page(
            root, listed, request, now=now, pending_forget=bool(hiding.held),
            speakers=lambda page: quote_speakers(
                self._writer, root, scope,
                [memory.document.snapshot for memory in page], now=now),
        )

    def hidden(self, scope: ScopeV1, *, agent: bool = True,
               ranges: list[tuple[str, int, int]] | None = None) -> frozenset[str]:
        """The memories of ``scope`` an agent read never shows (`agent_hidden`), read
        through the registered Search pin as a listing reads them; none for a scope never
        registered. The bench profile uses the stored rows directly, without the
        overviews a forget withdrew.
        Accepted holds are also checked independently by MemoryRows.

        Raises:
            QuoteMemError: The authorization, pin and projection refusals of a Search.
        """
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            return frozenset()
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        context = self._publisher.begin_search(grant, query_time=self._clock())
        now = context.query_time
        found: list[frozenset[str]] = []
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                hiding = scope_hiding(self._writer, root, scope, now=now,
                                      digest=self._shadow_key if agent else None)
                if hiding.agent is None:
                    found.append(hiding.withdrawn)
                    return
                cache = self._publisher.recall_corpora(root)
                found.append(agent_hidden(
                    root, scope_kind=scope.scope_kind, scope_id=scope.scope_id, now=now,
                    context=hiding.agent, cache=cache, hidden=hiding.hidden)
                    | hiding.excluded(scope, cache) | hiding.withdrawn)

            guard.consume_search(context, operation)
        return found[0]

    def encoded(self, request: MemoryListRequestV1) -> bytes:
        """One page as the JSON bytes ``/memory/list`` answers, encoded under the pin."""
        body: list[bytes] = []
        self.consume(request, lambda page: body.append(
            page.model_dump_json().encode("utf-8")))
        if len(body) != 1:
            raise QuoteMemError("service_unhealthy", "The listing did not deliver one page")
        return body[0]
