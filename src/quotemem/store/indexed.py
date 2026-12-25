"""Bounded scalar reads through the pinned HeavenBase storage owner.

The private table, lock, and codec access is isolated here because HB's public
Query.limit applies after fetching scalar matches. These reads issue SQL LIMIT
and keyset predicates through HB's Database.orm_execute, at most 32 values per
IN and 512 rows per page; each NL (natural-language) query family filters by one declared index.
Each page is coherent with owned writes; multiple pages are not a snapshot.
Authorization and cross-row projection validation remain caller responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from functools import partial
from itertools import batched
from operator import itemgetter
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, cast

from pydantic import Field, TypeAdapter, ValidationError, model_validator
from pydantic_core import from_json
from sqlalchemy import (
    LargeBinary,
    Select,
    Table,
    Text,
    and_,
    case,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.sql.elements import ColumnElement

from quotemem.core.entities import (
    CandidateStatus,
    EntityRef,
    EntityState,
    EvidenceState,
    LinkType,
    MemoryLifecycle,
    RouteState,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ULID, ArtifactId, ControlId, ScopeId
from quotemem.core.ingestion_limits import MAX_EVIDENCE_PART_BYTES
from quotemem.core.query import ScopeV1
from quotemem.core.semantic import (
    ScopeKind,
    SystemTimestamp,
)
from quotemem.core.statement import MAX_NAME_NORM_CHARS, HexDigest
from quotemem.core.technical_types import (
    ExternalId,
    HistoricalTimestamp,
    NonNegativeInt,
    SessionHash,
)
from quotemem.core.work import FinalizeSourceHeaderV1
from quotemem.service.cost_attribution import attribute_cost, cost_count, cost_span
from quotemem.store.domain import (
    PENDING_RUN_STATUSES,
    EvidenceRowV1,
    RecallObservationId,
    RunKind,
    TenantId,
)
from quotemem.store.entities import ENUMS
from quotemem.store.metadata import StrictModel
from quotemem.store.normalization import REMOVED_FIELDS
from quotemem.store.row_cache import (
    MEMBERSHIP_ANY,
    membership_family,
    membership_key,
    note_reads,
    note_unprovable_read,
)
from quotemem.store.sealed_rows import SEALED_KINDS, open_row, registered_seal

if TYPE_CHECKING:
    import heavenbase as hb

    from quotemem.core.work import FinalizeSourceHeaderV1
    from quotemem.store.scope_heads import ForgetReads

MAX_PAGE_SIZE = 512
MAX_IN_VALUES = 32
type ScopeNamespace = Literal["scope", "scope_quarantine", "user_deletion"]
"""The Control namespaces `IndexedReader.scope_controls` pages."""
EVIDENCE_TEXT_FIELDS: tuple[str, ...] = (
    "object_id", "scope_kind", "scope_id", "session_id", "request_id", "ordinal", "part_no",
    "byte_start", "byte_end", "state", "text", "withheld_spans", "ingested_commit_seq",
)
"""The Evidence fields `IndexedReader.evidence_texts` pages: what reads a message's text."""
EVIDENCE_PART_FIELDS: tuple[str, ...] = tuple(
    name for name in EvidenceRowV1.model_fields
    if name not in {"embedding", *REMOVED_FIELDS["evidence"]})
"""The stored Evidence fields `IndexedReader.evidence_parts` pages: all but the vector."""
_AT_A_CUT = 320
"""The characters on either side of a cut between two parts that are read as one text: more than
an email address has, or a phone number with what stands between its digits."""
_BETWEEN_DIGITS = " .-()"
"""What may stand between two digits of one phone number (``core.privacy_rule``)."""
_OTHER_DIGITS = "*[\uff10-\uff19\U0001d7ce-\U0001d7ff\U0001fbf0-\U0001fbf9]*"
"""The pattern of a text with digits that are written in other characters than 0 to 9 and are
the same digits (NFKC)."""
_STORED_SNAPSHOT = "_aml_stored_snapshot"
"""The label under which a statement selects the ``snapshot`` column's own text."""
IdempotencyKey = Annotated[str, Field(pattern=r"^idem_[A-Za-z0-9_-]{43}$")]


class RunRows(StrictModel):
    """Select one immutable Run family using its composite unique-index prefix.

    run_kind supports session_ingestion, finalize, publish, evaluate, retention,
    policy_release, and embedding_switch, matching the implemented Run model.
    """

    run_kind: RunKind
    idempotency_key: IdempotencyKey


class RunFamilies(StrictModel):
    """Select several idempotency families of one Run kind in one statement.

    A reader of many families read one statement for each: a scope's reception
    census reads every request's family. The rows are those the families'
    ``RunRows`` pages return together, in ascending object_id order, and a page
    shorter than its limit holds every row of every family named.
    """

    run_kind: RunKind
    idempotency_keys: Annotated[
        tuple[IdempotencyKey, ...], Field(min_length=1, max_length=MAX_IN_VALUES)]


class ScopedRunRows(StrictModel):
    """Page one exact scope's Run kind for content-free recovery discovery.

    This query does not establish authorization or a stable multi-page view.
    The recovery reader must verify complete selected authorities and retain
    its normal generation fence before using any discovered Run.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    run_kind: RunKind
    target_ids: Annotated[tuple[str, ...], Field(max_length=MAX_IN_VALUES)] = ()
    """Exact targets, as one session's: only their runs instead of every run of the scope."""


class ArtifactRows(StrictModel):
    """Select one creator's physical artifacts, including direct and manifest rows.

    An empty kinds tuple includes all physical kinds. Nonempty tuples accept only
    the declared artifact_kind values in the physical schema, without duplicates.
    Logical manifest-kind validation remains Writer.read_logical's responsibility.
    """

    created_by_run_id: ULID
    kinds: Annotated[tuple[str, ...], Field(max_length=MAX_IN_VALUES)] = ()

    @model_validator(mode="after")
    def check_kinds(self) -> Self:
        """Reject duplicate or undeclared physical Artifact kinds.

        Args:
            None.

        Returns:
            Self: The validated query.

        Raises:
            ValueError: If a kind is duplicated or absent from the physical schema.
        """
        if len(self.kinds) != len(set(self.kinds)) or any(
            value not in ENUMS["artifact_kind"] for value in self.kinds
        ):
            raise ValueError("Artifact kinds must be distinct declared physical kinds")
        return self


class EvidenceRows(StrictModel):
    """Select exact-scope Evidence, optionally bounded by session and visibility.

    high_watermark includes only ingested_commit_seq at or below the frozen
    value. after_ingested_commit_seq selects rows strictly newer than that
    lower bound. Neither freezes later expiration, invalidation, or privacy changes.
    scope_kind supports user, project, agent, and organization; each selects only
    that exact kind and scope_id pair, without ancestor expansion.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    session_id: ExternalId | None = None
    request_id: ExternalId | None = None
    high_watermark: NonNegativeInt | None = None
    after_ingested_commit_seq: NonNegativeInt | None = None


_FINALIZE_TRUST_RANK: dict[str, Literal[0, 1, 2, 3]] = {
    "verified": 3, "reported": 2, "inferred": 1, "untrusted": 0,
}


def finalize_source_order(header: FinalizeSourceHeaderV1) -> tuple[int, int, str]:
    """Order frozen metadata exactly like the full Evidence support-order query."""
    observed = (
        header.ingested_at if header.source_observed_at is None else header.source_observed_at
    )
    return -_FINALIZE_TRUST_RANK[header.trust_tier], -observed, header.object_id


class FinalizeEvidenceQuery(StrictModel):
    """Fix the exact scope and eligibility time for one finalize input scan.

    The caller supplies tenant_id from its Writer, never from HB workspace.id.
    SQL deliberately does not filter tenant: an eligible same-scope row with a
    different tenant must be rejected instead of omitted from the input proof.
    This model carries no authorization or held-finalize capability.
    """

    tenant_id: TenantId
    scope: ScopeV1
    freeze_time: SystemTimestamp
    receipt_high_watermark: NonNegativeInt


def _finalize_evidence_predicate(
    table: Table, query: FinalizeEvidenceQuery, tenant: ColumnElement[Any],
) -> ColumnElement[bool]:
    """Select whole original messages at one time and tenant-commit boundary."""
    peer = table.alias("finalize_expired_peer")
    peer_tenant = peer.c.tenant_id if "tenant_id" in peer.c else tenant
    expired_peer = select(literal(1)).where(
        peer_tenant == tenant,
        *(peer.c[name] == table.c[name] for name in (
            "scope_kind", "scope_id", "session_id", "request_id", "ordinal",
        )),
        peer.c.ingested_commit_seq <= query.receipt_high_watermark,
        peer.c.expires_at.is_not(None), peer.c.expires_at <= query.freeze_time,
    ).correlate(table).exists()
    return and_(
        table.c.scope_kind == query.scope.scope_kind, table.c.scope_id == query.scope.scope_id,
        table.c.state == "active",
        table.c.ingested_commit_seq <= query.receipt_high_watermark,
        or_(table.c.expires_at.is_(None), table.c.expires_at > query.freeze_time),
        ~expired_peer,
    )


class FinalizeEvidenceCursor(StrictModel):
    """Exclusive support-order position; it is not a proof of preceding pages.

    rank uses verified=3, reported=2, inferred=1 and untrusted=0. observed_at
    preserves signed historical timestamps, using ingestion time only when
    source_observed_at is None. evidence_id is the binary ascending tie-breaker.
    """

    rank: Literal[0, 1, 2, 3]
    observed_at: HistoricalTimestamp
    evidence_id: ULID

    @classmethod
    def from_evidence(cls, row: EvidenceRowV1) -> Self:
        """Derive the next page boundary from its final fully validated row.

        Args:
            row: Last Evidence returned by finalize_evidence_page.

        Returns:
            Its exact rank, observation time and Evidence identity.

        Raises:
            ValidationError: If a supplied or subsequently mutated row is invalid.
        """
        value = EvidenceRowV1.model_validate(row.model_dump(mode="python"))
        return cls(
            rank=_FINALIZE_TRUST_RANK[value.trust_tier],
            observed_at=(
                value.ingested_at if value.source_observed_at is None
                else value.source_observed_at
            ),
            evidence_id=value.object_id,
        )

    @classmethod
    def at(cls, row: EvidenceRowV1 | FinalizeSourceHeaderV1) -> Self:
        """Return the support-order position of one already validated row or header.

        Args:
            row: A row or header a finalize read returned and validated.

        Returns:
            Its exact rank, observation time and Evidence identity.

        Raises:
            ValidationError: If the position itself is out of range.
        """
        return cls(
            rank=_FINALIZE_TRUST_RANK[row.trust_tier],
            observed_at=row.ingested_at if row.source_observed_at is None
            else row.source_observed_at,
            evidence_id=row.object_id,
        )


def _support_position(row: EvidenceRowV1) -> tuple[int, int, str]:
    """A row's place in the support order (`FinalizeEvidenceCursor`), as a sort key."""
    position = FinalizeEvidenceCursor.at(row)
    return -position.rank, -position.observed_at, position.evidence_id


def _check_finalize_evidence(
    rows: Sequence[EvidenceRowV1 | FinalizeSourceHeaderV1], selected: FinalizeEvidenceQuery,
    cursor: FinalizeEvidenceCursor | None, limit: int, session_id: str | None,
) -> None:
    """Refuse a finalize page that left its tenant, scope, eligibility or support order."""
    if len(rows) > limit:
        raise ValueError("Finalize Evidence page exceeded its bound")
    preceding = cursor
    for row in rows:
        if (
            row.tenant_id != selected.tenant_id
            or row.scope_kind != selected.scope.scope_kind
            or row.scope_id != selected.scope.scope_id
            or row.state != "active"
            or row.expires_at is not None and row.expires_at <= selected.freeze_time
            or row.ingested_commit_seq > selected.receipt_high_watermark
            or session_id is not None and row.session_id != session_id
        ):
            raise ValueError("Finalize Evidence changed tenant, scope or eligibility")
        current = FinalizeEvidenceCursor.at(row)
        if preceding is not None and not (
            current.rank < preceding.rank
            or (current.rank == preceding.rank
                and current.observed_at < preceding.observed_at)
            or (current.rank == preceding.rank
                and current.observed_at == preceding.observed_at
                and current.evidence_id > preceding.evidence_id)
        ):
            raise ValueError("Finalize Evidence violates its exclusive support order")
        preceding = current


class LabeledRecallRows(StrictModel):
    """Select every retained nonbenchmark used/feedback row in one exact scope.

    The immutable parent, actual target version and label meaning remain the
    caller's responsibility. There is no sampling, outcome filter or guard-count
    truncation; callers must exhaust pages under an unchanged generation proof.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId


class RecallDeliveries(StrictModel):
    """Select one exact scope's Search deliveries through ``ix_recall_scope``.

    The ``replayable_delivery`` and ``minimal_ref_delivery`` rows, each with
    its ``returned`` identities. Forget pages them for the deliveries that
    returned a forgotten memory or an Evidence row it withholds;
    the caller filters ``returned``.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId


class RecallChildren(StrictModel):
    """Select the complete retained interaction family of one delivery.

    Include expanded rows and every environment/outcome: they can extend the
    actual parent's retention even when they are not themselves guard labels.
    Callers prove parent identity, child parity and complete paginated discovery.
    """

    parent_recall_id: ULID


class RevisionLinks(StrictModel):
    """Select the complete stored Link set for one current or historical Revision."""

    source_revision_id: ULID


def _one_index(prefix: bool, *families: bool) -> None:
    """Refuse a filter set that is not one declared index prefix."""
    if not prefix or sum(families) > 1:
        raise ValueError("A page filters by one declared index prefix")


class MemoryTableRows(StrictModel):
    """Page one scope's memories by one declared index.

    Without a filter the page enumerates the scope, as a cold rebuild does.
    ``entity_id``, optionally with ``lifecycle_state``, uses ``ix_item_entity``
    (``""`` selects erased heads); ``statement_digest`` uses ``ix_item_digest``;
    ``after_commit_seq`` selects the rows a later transaction changed
    (``ix_item_commit``).
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    entity_id: EntityRef | Literal[""] | None = None
    lifecycle_state: MemoryLifecycle | None = None
    statement_digest: HexDigest | None = None
    after_commit_seq: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check_index(self) -> Self:
        """Use one of the three memory indexes."""
        _one_index(
            self.lifecycle_state is None or self.entity_id is not None,
            self.entity_id is not None, self.statement_digest is not None,
            self.after_commit_seq is not None,
        )
        return self


class RevisionRows(StrictModel):
    """Page one memory's versions through ``unique (memory_id, version)``."""

    memory_id: ULID


class RunRevisionRows(StrictModel):
    """Page the versions one Run wrote (``ix_revision_run``)."""

    origin_run_id: ULID


class SupersedingRows(StrictModel):
    """Page all supersession links of one scope by the prefix of ix_link_target."""

    scope_kind: ScopeKind
    scope_id: ScopeId
    link_type: Literal["supersedes"] = "supersedes"


class LinkTargetRows(StrictModel):
    """Page the links of one type that target one key in one scope (``ix_link_target``).

    The key is a memory for ``supersedes`` and ``contradicts``, a corrected
    revision for ``corrects_history`` and an ``EntityRef`` for ``about_entity``.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    link_type: LinkType
    target_key: Annotated[str, Field(min_length=1, max_length=64)]


class CandidateRows(StrictModel):
    """Page one scope's candidates by one declared index.

    ``status`` alone uses ``ix_candidate_status``; ``entity_id``, optionally with
    ``status``, uses ``ix_candidate_entity``; ``after_commit_seq`` selects the
    rows a later transaction changed (``ix_candidate_commit``).
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    status: CandidateStatus | None = None
    entity_id: EntityRef | None = None
    after_commit_seq: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check_index(self) -> Self:
        """Use one of the three candidate indexes."""
        _one_index(
            True, self.status is not None or self.entity_id is not None,
            self.after_commit_seq is not None,
        )
        return self


class CandidatePosition(StrictModel):
    """Select the candidate of one position through the candidates' unique key.

    A position is its owner Run, unit and position in the unit, and at most one
    candidate holds it; the query names no scope, so its reader checks the row's.
    """

    owner_run_id: ULID
    unit_no: NonNegativeInt
    position: NonNegativeInt


class NamedCandidates(StrictModel):
    """Page one scope's candidates that name one of some memories or versions.

    No index holds those names: the database compares the scope's rows, and only the ones
    found are decoded.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    names: Annotated[tuple[ULID, ...], Field(min_length=1, max_length=MAX_IN_VALUES)]


class OwnedCandidates(StrictModel):
    """Page the candidates of one owner Run through their unique key. The query names no scope,
    so its reader checks the row's."""

    owner_run_id: ULID


class EntityRows(StrictModel):
    """Page one scope's entities in one state (``ix_entity_state``) or changed later
    (``ix_entity_commit``)."""

    scope_kind: ScopeKind
    scope_id: ScopeId
    state: EntityState | None = None
    after_commit_seq: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check_index(self) -> Self:
        """Use one of the two entity indexes."""
        _one_index(True, self.state is not None, self.after_commit_seq is not None)
        return self


class EntityNameRows(StrictModel):
    """Page one scope's derived names by one declared index.

    ``name_norms`` (at most 32, distinct) uses ``ix_name_lookup``;
    ``entity_id`` uses ``ix_name_entity``; ``after_commit_seq`` selects the rows a
    later transaction wrote (``ix_name_commit``). A row counts only under ``p_name``,
    which its reader applies.
    """

    scope_kind: ScopeKind
    scope_id: ScopeId
    name_norms: Annotated[
        tuple[Annotated[str, Field(min_length=1, max_length=MAX_NAME_NORM_CHARS)], ...],
        Field(max_length=MAX_IN_VALUES),
    ] = ()
    entity_id: EntityRef | None = None
    after_commit_seq: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check_index(self) -> Self:
        """Use one of the three name indexes, with distinct names."""
        if len(set(self.name_norms)) != len(self.name_norms):
            raise ValueError("Name lookups are distinct")
        _one_index(
            True, bool(self.name_norms), self.entity_id is not None,
            self.after_commit_seq is not None,
        )
        return self


class TombstoneRows(StrictModel):
    """Page one scope's tombstones by digest (``ix_tomb_digest``) or written after a
    ``tombstone_seq`` (``ix_tomb_seq``); only the TombstoneIndex and the Writer guard
    read them."""

    scope_kind: ScopeKind
    scope_id: ScopeId
    statement_digest: HexDigest | None = None
    after_tombstone_seq: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check_index(self) -> Self:
        """Use one of the two scoped tombstone indexes."""
        _one_index(True, self.statement_digest is not None, self.after_tombstone_seq is not None)
        return self


class ForgetTombstoneRows(StrictModel):
    """Page the tombstones one forget run wrote (``ix_tomb_run``)."""

    forget_run_id: ULID


IndexedQuery = (
    RunRows | ScopedRunRows | ArtifactRows | EvidenceRows | LabeledRecallRows | RecallDeliveries
    | RecallChildren | RevisionLinks | MemoryTableRows | RevisionRows | RunRevisionRows
    | SupersedingRows | LinkTargetRows | CandidateRows | EntityRows | EntityNameRows | TombstoneRows
    | ForgetTombstoneRows | CandidatePosition | RunFamilies | NamedCandidates | OwnedCandidates
)
_QUERY_KINDS: dict[type[StrictModel], str] = {
    RunRows: "run",
    RunFamilies: "run",
    ScopedRunRows: "run",
    ArtifactRows: "artifact",
    EvidenceRows: "evidence",
    LabeledRecallRows: "recall",
    RecallDeliveries: "recall",
    RecallChildren: "recall",
    RevisionLinks: "link",
    MemoryTableRows: "item",
    RevisionRows: "revision",
    RunRevisionRows: "revision",
    SupersedingRows: "link",
    LinkTargetRows: "link",
    CandidateRows: "candidate",
    CandidatePosition: "candidate",
    NamedCandidates: "candidate",
    OwnedCandidates: "candidate",
    EntityRows: "entity",
    EntityNameRows: "entity_name",
    TombstoneRows: "tombstone",
    ForgetTombstoneRows: "tombstone",
}
_LOWER_BOUNDS = {"after_commit_seq": "commit_seq", "after_tombstone_seq": "tombstone_seq",
                 "after_ingested_commit_seq": "ingested_commit_seq"}
"""Query fields that select rows strictly after a sequence, and the column they bound."""


def _page_membership(query: IndexedQuery) -> tuple[tuple[str, str], ...] | None:
    """Name the set a page enumerates when a membership key covers every member.

    Every Evidence upsert retires its exact scope's Evidence set, or the
    Evidence wildcard when its post-image omits the scope, and every Run upsert
    retires its idempotency family or the Run wildcard. An Evidence
    or Run-family page is therefore proven by those keys and the rows it
    returned; a receipt inventory that pages a request's parts and receipt
    Runs can then be memoized by its reads. Every other page stays unprovable.
    """
    if isinstance(query, EvidenceRows):
        return (
            membership_family("evidence"),
            membership_key("evidence", f"{query.scope_kind}:{query.scope_id}"),
        )
    if isinstance(query, RunRows):
        return membership_family("run"), membership_key("run", query.idempotency_key)
    if isinstance(query, RunFamilies):
        return (membership_family("run"),
                *(membership_key("run", key) for key in query.idempotency_keys))
    return None


_ULID: TypeAdapter[str] = TypeAdapter(ULID)
_RECALL_ID: TypeAdapter[str] = TypeAdapter(RecallObservationId)
_ARTIFACT_ID = TypeAdapter(ArtifactId)
_SCOPE_ID: TypeAdapter[str] = TypeAdapter(ScopeId)
_CONTROL_KEY: TypeAdapter[str] = TypeAdapter(Annotated[str, Field(min_length=1, max_length=1024)])
_CONTROL_ID: TypeAdapter[str] = TypeAdapter(ControlId)
_SESSION_HASH: TypeAdapter[str] = TypeAdapter(SessionHash)
_EXTERNAL_ID: TypeAdapter[str] = TypeAdapter(ExternalId)
_REQUEST_KEY: TypeAdapter[tuple[str, str]] = TypeAdapter(tuple[ExternalId, ExternalId])
_TENANT: TypeAdapter[str] = TypeAdapter(TenantId)
_ROW_IDS: dict[str, TypeAdapter[Any]] = {
    "artifact": _ARTIFACT_ID, "control": _CONTROL_ID, "recall": _RECALL_ID,
}
"""The kinds whose rows have an ``object_id`` other than a ULID."""


def _in_order(
    rows: list[dict[str, Any]], after: Any, cursor: TypeAdapter[Any], *by: str,
) -> list[dict[str, Any]]:
    """Return a page whose rows lead on: each key is a cursor above the one before it, and the
    first is above ``after``.

    A damaged key can stand out of its place: SQLite sorts every BLOB above every text, and an
    index entry keeps the place of its old value. The page after such a key can be the same
    page again, without end.

    Args:
        rows: The page, read in the ascending order of its key.
        after: The key the page was read from, or None for the first page.
        cursor: What a key of these rows must be.
        by: The columns of the key; ``object_id`` without any.

    Raises:
        QuoteMemError: ``schema_invalid`` for any other page.
    """
    key = itemgetter(*by or ("object_id",))
    for row in rows:
        try:
            current = cursor.validate_python(key(row), strict=True)
        except ValidationError as error:
            raise QuoteMemError("schema_invalid", "A stored row has a damaged id") from error
        if after is not None and current <= after:
            raise QuoteMemError("schema_invalid", "The stored ids are out of order")
        after = current
    return rows


def _walk(
    read: Callable[[Callable[[Table], Select[Any]]], list[dict[str, Any]]],
    statement: Callable[[Table], Select[Any]], cursor: TypeAdapter[str],
    key: str = "object_id", first: str | None = None,
) -> Iterable[dict[str, Any]]:
    """Give every row of a statement, read page by page in the ascending order of its key.

    SQLite searches the index for the first row of a page, and one damaged entry on the way
    leads the search past healthy rows. So each page has to begin with the last row of the
    page before it: then no row between the two was passed over. When it does not, the page
    that ended with that row is read again. Either the row is gone, deleted since, or it is
    still there, and the index is damaged.

    No lock is held while a page is consumed, so the rows are not a snapshot.

    Args:
        read: Runs one statement and returns its rows.
        statement: What to read, without its order, its limit and a lower bound of the key.
        cursor: What the key of these rows must be.
        key: The column of the key, which no two rows share.
        first: The least key; None reads a damaged key that sorts below every text too.

    Raises:
        QuoteMemError: ``schema_invalid`` when a page does not lead on (`_in_order`) or the
            next page passes over its last row.
    """
    ends: list[str] = []
    given, passed = "", None

    def page(table: Table) -> Select[Any]:
        column = table.c[key]
        rows = statement(table).order_by(column).limit(MAX_PAGE_SIZE)
        start = ends[-1] if ends else first
        return rows if start is None else rows.where(column >= start)

    while True:
        rows = _in_order(read(page), None, cursor, key)
        keys: list[str] = [row[key] for row in rows]
        if ends and keys[:1] != ends[-1:]:
            passed = ends.pop()
            continue
        if passed in keys:
            raise QuoteMemError("schema_invalid", "The stored ids are out of order")
        passed = None
        yield from (row for row, at in zip(rows, keys, strict=True) if at > given)
        if len(rows) < MAX_PAGE_SIZE:
            return
        ends.append(keys[-1])
        given = max(given, keys[-1])


class _EvidenceReferenceHeader(StrictModel):
    """Typed locator ownership only, without Evidence content or eligibility."""

    object_id: ULID
    tenant_id: TenantId
    scope_kind: ScopeKind
    scope_id: ScopeId


class _EvidenceReadHeader(StrictModel):
    """What decides whether a part's bytes are readable (``core.readability``): its scope,
    state, route, expiry and withheld ranges; never its text or vector."""

    object_id: ULID
    scope_kind: ScopeKind
    scope_id: ScopeId
    state: EvidenceState
    route_state: RouteState
    expires_at: SystemTimestamp | None
    withheld_spans: list[dict[str, Any]] | None


class _EntityHeader(StrictModel):
    """The content-free columns of one entity row that reception's check reads."""

    object_id: ULID
    scope_kind: ScopeKind
    scope_id: ScopeId
    entity_type: Annotated[str, Field(max_length=64)]
    state: EntityState
    commit_seq: NonNegativeInt


_EFFECT_PRODUCERS: tuple[tuple[str, str], ...] = (
    ("run", "parent_run_id"),
    ("candidate", "owner_run_id"),
    ("revision", "origin_run_id"),
    ("evidence", "origin_run_id"),
    ("entity", "created_by_run_id"),
    ("tombstone", "forget_run_id"),
)
"""Every row that names the Run that produced it: a child, an owned position and the
revisions, Evidence, entities and tombstones a Run writes (the zero-effect probes)."""
_SCOPE_OWNERS = ("run", "evidence", "item", "candidate", "recall", "artifact")
"""The direct scope owners whose probes decide scope occupancy on the NL tables."""
_ENTITY_STATE: TypeAdapter[EntityState] = TypeAdapter(EntityState)


class _RequestLedgerHeader(StrictModel):
    """A reception directory entry, without any source or request payload."""

    object_id: ControlId
    key: str
    version: NonNegativeInt


def _ledger_session(value: _RequestLedgerHeader, prefix: str) -> str:
    """The session hash of a request ledger of the ``prefix`` namespace; refuses another
    namespace or a Control id that is not its key's."""
    from quotemem.core.identity import control_id

    if not value.key.startswith(prefix + ":") or value.object_id != control_id(value.key):
        raise ValueError("Reception directory changed its namespace identity")
    return _SESSION_HASH.validate_python(value.key[len(prefix) + 1:], strict=True)


def request_ledger_header(raw: Mapping[str, Any] | None, scope: ScopeV1,
                          ) -> dict[str, Any] | None:
    """The reception-directory header ``scoped_request_ledger_headers`` lists for one
    stored Control row, or None when the row is absent or is no request ledger of
    ``scope`` (`quotemem.store.scope_ledgers`).

    Raises:
        QuoteMemError: ``schema_invalid`` for a malformed ledger of ``scope``.
    """
    prefix = f"request_ledger:{scope.scope_id}"
    if raw is None or not str(raw.get("key", "")).startswith(prefix + ":"):
        return None
    try:
        value = _RequestLedgerHeader.model_validate(
            {name: raw[name] for name in _RequestLedgerHeader.model_fields})
        _ledger_session(value, prefix)
    except (KeyError, ValidationError, ValueError) as error:
        raise QuoteMemError("schema_invalid", "Invalid stored reception directory") from error
    return value.model_dump(mode="json")


class BenchScopeActivity(StrictModel):
    """Durable notification chronology, without source content or eligibility."""

    scope_id: ScopeId
    last_ingested_at: SystemTimestamp
    last_input_seq: NonNegativeInt


class _ActivityTimestamp(StrictModel):
    """Nullable scalar aggregate over actual persisted activity timestamps."""

    last_activity: SystemTimestamp | None


class _TargetCount(StrictModel):
    """A count of distinct Run targets."""

    targets: NonNegativeInt


SYSTEM_GROUPS: Mapping[str, frozenset[str]] = {
    "candidate": frozenset({"status", "reason_code"}),
    "run": frozenset({"run_kind", "status", "failure_code"}),
    "artifact": frozenset({"artifact_kind"}),
    "recall": frozenset({"trigger", "delivered_kind"}),
}
"""The closed code columns the system data view may count rows by, per table."""
SYSTEM_EXTENTS: frozenset[str] = frozenset({"candidate", "run", "artifact", "recall"})
"""The tables whose row count and creation-time range the view may read."""
SYSTEM_MEASURES: Mapping[str, frozenset[str]] = {
    "run": frozenset({"duration_ms"}),
    "recall": frozenset({"latency_ms", "injected_tokens", "returned"}),
}
"""The content-free numbers whose quantiles the view may read, per table."""
_CODE_WORD = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]


class _GroupCount(StrictModel):
    """One group of a content-free count: a closed code word (or null) and its rows."""

    group_value: _CODE_WORD | None
    group_count: NonNegativeInt


class _FamilyCount(StrictModel):
    """One Control key family's count and last update."""

    group_value: _CODE_WORD
    group_count: NonNegativeInt
    last: int | None


class _Extent(StrictModel):
    """A row count and the first and last creation time."""

    rows: NonNegativeInt
    first: int | None
    last: int | None


class _Newest(StrictModel):
    newest: int | None


class _MeasureCount(StrictModel):
    rows: NonNegativeInt


class _Measure(StrictModel):
    measure: int | None


class _Sizes(StrictModel):
    total: NonNegativeInt
    largest: NonNegativeInt


class _SourceCoordinate(StrictModel):
    """Exact receipt identity scalars, without Evidence content or liveness authority."""

    object_id: ULID
    tenant_id: TenantId
    scope_kind: ScopeKind
    scope_id: ScopeId
    session_id: ExternalId
    request_id: ExternalId
    ordinal: NonNegativeInt
    part_no: NonNegativeInt
    ingested_commit_seq: NonNegativeInt


class _SourceOrderingHeader(_SourceCoordinate):
    """Original chronology only; separate from the receipt coordinate identity."""

    source_observed_at: HistoricalTimestamp | None


class _EvidenceEligibilityHeader(_EvidenceReferenceHeader):
    """Fixed ownership and liveness scalars, never original source content."""

    state: Literal["active", "invalidated", "expired", "erased"]
    expires_at: SystemTimestamp | None


_SESSION_TAIL_COLUMNS: tuple[str, ...] = (
    "object_id", "tenant_id", "scope_kind", "scope_id", "session_id", "request_id", "ordinal",
    "part_no", "text", "byte_start", "byte_end", "state", "route_state", "expires_at",
    "ingested_commit_seq",
)
"""Evidence columns an active session tail returns; the embedding vector stays in storage."""
_SESSION_REQUEST_COLUMNS: tuple[str, ...] = (
    "object_id", "scope_kind", "scope_id", "session_id", "request_id", "kind", "ordinal",
    "part_no", "text", "byte_start", "byte_end", "withheld_spans", "source_participant",
    "source_observed_at", "state", "expires_at", "ingested_commit_seq",
)
"""Evidence columns `IndexedReader.session_request_rows` returns: the parts of one request as
extraction shows them (text, withheld ranges, roles, order and source headers), never a
vector."""


def _query_membership(query: object) -> tuple[tuple[str, str], ...] | None:
    """Name the set a page enumerates when every upsert into it retires that key.

    A Run upsert retires its idempotency family's key, an Evidence upsert its
    scope's key and an Artifact upsert its creator's key, so pages over one
    family, one scope or one creator are provable by those keys and the rows
    returned. Other queries stay unprovable.
    """
    if isinstance(query, RunRows):
        return membership_family("run"), membership_key("run", query.idempotency_key)
    if isinstance(query, ArtifactRows):
        return membership_family("artifact"), membership_key(
            "artifact", query.created_by_run_id,
        )
    if isinstance(query, EvidenceRows):
        return membership_family("evidence"), membership_key(
            "evidence", f"{query.scope_kind}:{query.scope_id}",
        )
    return None


class BatchedHeaders:
    """Point headers of a known locator set, read together at the first lookup.

    A caller that resolves many locators one point query each instead names
    them all up front: the first lookup reads every distinct locator through
    ``read_many`` (32 per statement), and each lookup then returns a copy of
    what its own point query returns. Should ``read_many`` refuse (an invalid
    locator or malformed metadata), every lookup reads alone through
    ``read_one``, so each refusal keeps its point query's order and code. The
    caller keeps the storage view fixed across its lookups, as it did across
    its point queries, and owns every check of the returned headers.
    """

    __slots__ = ("_headers", "_identifiers", "_read_many", "_read_one")

    def __init__(
        self,
        read_many: Callable[[Sequence[str]], dict[str, dict[str, Any] | None]],
        read_one: Callable[[str], dict[str, Any] | None],
        identifiers: Iterable[str],
    ) -> None:
        self._read_many, self._read_one = read_many, read_one
        self._identifiers = tuple(dict.fromkeys(identifiers))
        self._headers: dict[str, dict[str, Any] | None] | None = None

    def __call__(self, identifier: str) -> dict[str, Any] | None:
        if self._headers is None:
            try:
                self._headers = self._read_many(self._identifiers)
            except QuoteMemError:
                self._headers = {}
        if identifier not in self._headers:
            return self._read_one(identifier)
        header = self._headers[identifier]
        return None if header is None else dict(header)


class IndexedReader:
    """Read bounded pages from one explicitly owned, already registered workspace.

    The caller retains ownership of the workspace and its lifetime. Construction
    performs no database access. No query can supply SQL, operators, table names,
    JSON paths, or custom sorting. Page size is a local resource bound, not an
    external Add limit. SQL LIMIT bounds returned rows, not SQLite rows examined.
    """

    def __init__(
        self, workspace: hb.HeavenBase, entities: Mapping[str, type[hb.Entity]],
        *, tenant_id: str | None = None,
        artifact_image: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        evidence_image: Callable[[], Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
        forget_reads: ForgetReads | None = None,
    ) -> None:
        """Bind this reader to existing HeavenBase authorities.

        Args:
            workspace (hb.HeavenBase): Explicit workspace owned by the service.
            entities (Mapping[str, type[hb.Entity]]): Registered QuoteMem entity classes.
            tenant_id: Verified workspace tenant, required when normalized rows
                omit tenant identity. Never inferred from workspace or Control IDs.
            artifact_image: Restores one exact decoded physical Artifact row in
                place of ``restore_row_image``, returning exactly its image:
                the Writer's projection memo (``Writer.indexed_reader``).
            forget_reads: Proven item pages and support headers during a forget walk.
            evidence_image: Called before each Evidence statement executes; the
                restorer it returns replaces ``restore_row_image`` for the
                statement's rows and returns exactly their images: the Writer's
                Evidence projection memo (``Writer.indexed_reader``).

        Returns:
            None: Stores references without opening storage or registering schemas.
        """
        self._workspace: Any = workspace
        self._entities = dict(entities)
        self._artifact_image = artifact_image
        self._evidence_image = evidence_image
        self._forget_reads = forget_reads
        try:
            self._tenant_id = None if tenant_id is None else _TENANT.validate_python(
                tenant_id, strict=True,
            )
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Indexed workspace tenant is invalid") from error

    def page(
        self, query: IndexedQuery, *, after: str | None = None, limit: int = 128
    ) -> list[dict[str, Any]]:
        """Read one fully drained page in ascending physical object_id order.

        Args:
            query (IndexedQuery): One of the closed query models documented above.
            after (str | None): Exclusive last object_id from the previous page.
                Artifact queries require an ArtifactId; other queries require a ULID.
            limit (int): Inclusive page bound from 1 through MAX_PAGE_SIZE (512).

        Returns:
            list[dict[str, Any]]: At most limit HB-decoded rows. A short or empty
                page exhausts the current view. No connection or lock escapes.

        Raises:
            QuoteMemError: If query, cursor, page bound, or physical routing is invalid.
            RuntimeError: If the workspace or its backend is closed.

        Notes:
            Concurrent mutations may change later pages. Callers must use their
            protocol's immutable watermark or generation/fence checks; this method
            does not promise a multi-page snapshot or perform authorization.
            An Evidence or Run-family page names its set to active read records.
        """
        return self._read(
            query, after=after, limit=limit, latest=False, membership=_page_membership(query),
        )

    def finalize_evidence_page(
        self,
        query: FinalizeEvidenceQuery,
        *,
        after: FinalizeEvidenceCursor | None = None,
        limit: int = 128,
        session_id: str | None = None,
    ) -> tuple[EvidenceRowV1, ...]:
        """Read eligible full Evidence in the frozen support order.

        Args:
            query: Exact scope, Writer tenant and fixed eligibility timestamp.
            after: Exclusive final cursor of the preceding page, or None to start.
            limit: SQL result bound from 1 through 512, inclusive.
            session_id: Return only this session's rows, in the same order the
                unnarrowed scan returns them. A consumer that wants one
                session's members read the whole scope and discarded the rest,
                once per session and once per cohort child, and every discarded
                row still decoded its embedding vector (3.4 GB of scope pages in eighteen minutes).
                The predicate narrows the same statement; it changes no row's
                eligibility, its order or its cursor.

        Returns:
            Fully validated Evidence rows, preserving both pending and indexed
            routes, in descending trust/time and binary ascending identity order.
            All rows in a page validate before any is returned.

        Raises:
            QuoteMemError: Invalid request, malformed/substituted stored row or page,
                or incompatible physical registration/routing.
            RuntimeError: The borrowed workspace or backend is closed.

        Notes:
            SQL LIMIT bounds returned rows, not work examined or index cost.
            Pages are not a stable snapshot. The caller owns authorization,
            content lifetime, held owner/lease proof, fixed freeze_time, complete
            traversal from None, and before/after generation or input tokens.
            Expiry is exclusive: expires_at == freeze_time is ineligible.
        """
        selected, cursor = self._finalize_evidence_bounds(query, after, limit, session_id)
        statement = self._finalize_evidence_statement(
            selected, cursor, limit, session_id, lambda table: (table,),
        )
        try:
            rows = tuple(EvidenceRowV1.model_validate(row) for row in self._select(
                "evidence", statement,
            ))
            _check_finalize_evidence(rows, selected, cursor, limit, session_id)
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored finalize Evidence page") from error
        return rows

    def finalize_evidence_rows(
        self, query: FinalizeEvidenceQuery, object_ids: Sequence[str],
    ) -> dict[str, EvidenceRowV1 | None]:
        """Read eligible full Evidence rows by locator, ``MAX_IN_VALUES`` per statement.

        Each row returned is one ``finalize_evidence_page`` returns under the same query:
        the statement applies the same eligibility predicate (tenant, exact scope, state,
        commit cutoff, expiry and expired peers) and the page's checks. A page ordered by
        computed support positions sorts every row of the scope, with the expired-peer
        test on each, to return a few: a freeze reading the few rows its memo lacks read
        the whole scope (a second a call at 1k memories).

        Returns:
            Each distinct locator's row, or None when it is absent or not eligible.

        Raises:
            QuoteMemError: Invalid request, or a malformed or substituted stored row.
        """
        selected, _ = self._finalize_evidence_bounds(query, None, 1, None)
        identifiers = list(dict.fromkeys(self._run_id(value) for value in object_ids))
        result: dict[str, EvidenceRowV1 | None] = dict.fromkeys(identifiers)
        for offset in range(0, len(identifiers), MAX_IN_VALUES):
            chunk = identifiers[offset:offset + MAX_IN_VALUES]

            def statement(table: Table, chunk: list[str] = chunk) -> Select[Any]:
                return select(table).where(
                    table.c.object_id.in_(chunk), _finalize_evidence_predicate(
                        table, selected, self._column("evidence", table, "tenant_id"),
                    ))

            try:
                rows = sorted(
                    (EvidenceRowV1.model_validate(row)
                     for row in self._select("evidence", statement, membership=())),
                    key=_support_position)
                _check_finalize_evidence(rows, selected, None, len(chunk), None)
                for row in rows:
                    if row.object_id not in chunk or result[row.object_id] is not None:
                        raise ValueError("Finalize Evidence changed its exact locators")
                    result[row.object_id] = row
            except (ValidationError, ValueError) as error:
                raise QuoteMemError("schema_invalid",
                                    "Invalid stored finalize Evidence rows") from error
        return result

    def _finalize_evidence_bounds(
        self, query: FinalizeEvidenceQuery, after: FinalizeEvidenceCursor | None, limit: int,
        session_id: str | None,
    ) -> tuple[FinalizeEvidenceQuery, FinalizeEvidenceCursor | None]:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request",
                                "Indexed page size is outside its resource bound")
        if session_id is not None and (type(session_id) is not str or not session_id):
            raise QuoteMemError("invalid_request", "Invalid finalize Evidence session")
        try:
            selected = FinalizeEvidenceQuery.model_validate(query.model_dump(mode="python"))
            cursor = None if after is None else FinalizeEvidenceCursor.model_validate(
                after.model_dump(mode="python")
            )
        except (AttributeError, ValidationError) as error:
            raise QuoteMemError("invalid_request", "Invalid finalize Evidence page") from error
        return selected, cursor

    def _finalize_evidence_statement(
        self, selected: FinalizeEvidenceQuery, cursor: FinalizeEvidenceCursor | None,
        limit: int, session_id: str | None, columns: Callable[[Table], Sequence[Any]],
    ) -> Callable[[Table], Select[Any]]:
        def statement(table: Table) -> Select[Any]:
            rank = case(_FINALIZE_TRUST_RANK, value=table.c.trust_tier, else_=4)
            observed = func.coalesce(table.c.source_observed_at, table.c.ingested_at)
            identity = table.c.object_id.collate("BINARY")
            value = select(*columns(table)).where(_finalize_evidence_predicate(
                table, selected, self._column("evidence", table, "tenant_id"),
            ))
            if session_id is not None:
                value = value.where(table.c.session_id == session_id)
            if cursor is not None:
                value = value.where(or_(
                    # Unknown trust must surface even if this scan resumes after
                    # a valid cursor; NULL CASE results would be silently lost.
                    rank == 4,
                    rank < cursor.rank,
                    and_(rank == cursor.rank, observed < cursor.observed_at),
                    and_(rank == cursor.rank, observed == cursor.observed_at,
                         identity > cursor.evidence_id),
                ))
            return value.order_by(rank.desc(), observed.desc(), identity.asc()).limit(limit)

        return statement

    def latest_run(self, run_kind: RunKind, idempotency_key: str) -> dict[str, Any] | None:
        """Read the highest stored generation of exactly one Run family.

        Args:
            run_kind (RunKind): Uses the Run kind values documented on RunRows.
            idempotency_key (str): The canonical idem_ family digest.

        Returns:
            dict[str, Any] | None: The complete HB-decoded latest Run, or None.

        Raises:
            QuoteMemError: If the family identity or physical routing is invalid.
            RuntimeError: If the workspace or its backend is closed.

        Notes:
            The caller must compare admission_digest under its Writer/session
            protocol before deciding whether to reuse or admit another generation.
        """
        try:
            query = RunRows(run_kind=run_kind, idempotency_key=idempotency_key)
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Invalid indexed Run family") from error
        rows = self._read(query, after=None, limit=1, latest=True, membership=(
            membership_family("run"), membership_key("run", idempotency_key),
        ))
        return rows[0] if rows else None

    def latest_scope_owner(self, scope: ScopeV1) -> dict[str, Any] | None:
        """Locate one actual scope Run for a content-free quarantine receipt.

        This read grants no mutation authority. The Writer must re-read the
        selected Run and any active finalize lease before recording a failure.
        """
        scope = ScopeV1.model_validate(scope.model_dump(mode="json"))

        def statement(table: Table) -> Select[Any]:
            return select(table).where(
                table.c.scope_kind == scope.scope_kind, table.c.scope_id == scope.scope_id,
            ).order_by(table.c.object_id.desc()).limit(1)

        rows = self._select("run", statement)
        return rows[0] if rows else None

    def has_scope_rows(self, scope_kind: ScopeKind, scope_id: str) -> bool:
        """Check whether a direct physical owner already occupies this canonical ID.

        Args:
            scope_kind (ScopeKind): Uses the exact scope kinds documented on EvidenceRows.
            scope_id (str): Canonical sc_ scope identity.

        Returns:
            bool: Whether a Run, Evidence, memory, Candidate, Recall or Artifact
                row has a matching scope ID, including a corrupt different-kind
                owner. Each table uses SELECT object_id with LIMIT 1; all but
                Recall seek their scope index with every declared scope kind.

        Raises:
            QuoteMemError: If the scope identity or physical routing is invalid.
            RuntimeError: If the workspace or its backend is closed.

        Notes:
            Both requested scope fields are validated before SQL. Occupancy is
            an integrity check, so a wrong-kind row cannot masquerade as absence.
            One shared workspace lock covers all probes. Revision and Link
            ownership is reached through the memory. Entity, entity_name and
            Tombstone rows are written only by Runs of their scope, so they are
            not probed. This is not an orphan-integrity scan or an authorization decision.
        """
        query = self._scope_query(scope_kind, scope_id)

        def statement(kind: str, table: Table) -> Select[Any]:
            if kind == "recall" and self._normalized(kind):
                parent = table.alias("recall_parent")
                interaction = table.c.record_class == "interaction"
                invalid = and_(interaction, or_(
                    parent.c.object_id.is_(None), parent.c.record_class == "interaction",
                ))
                scope = case((interaction, parent.c.scope_id), else_=table.c.scope_id)
                return select(
                    table.c.object_id, invalid.label("_aml_authority_invalid"),
                ).select_from(table.outerjoin(
                    parent, table.c.parent_recall_id == parent.c.object_id,
                )).where(or_(scope == query.scope_id, invalid)).limit(1)
            return (
                select(table.c.object_id)
                .where(
                    table.c.scope_kind.in_(ENUMS["scope_kind"]),
                    table.c.scope_id == query.scope_id,
                )
                .limit(1)
            )

        with self._workspace._lock.read():
            self._workspace._need_live()
            return any(
                self._select(kind, lambda table, selected=kind: statement(selected, table),
                             complete=False)
                for kind in _SCOPE_OWNERS
            )

    def bench_job_controls(self, *, after: str | None = None) -> list[dict[str, Any]]:
        """Read the next two job Controls through their indexed key range.

        The consumer continues by the last key; two jobs prove competing ownership.
        The exact bare namespace key is included for strict rejection;
        malformed suffixes are never filtered out. The caller validates each
        complete decoded row and its initialized bench profile.

        Returns:
            At most two complete Control rows, in ascending binary key order.

        Raises:
            QuoteMemError: If the physical owner or response projection is invalid.
            RuntimeError: If the workspace or backend has closed.
        """
        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            selected = select(table).where(or_(
                key == "job", and_(key >= "job:", key < "job;"),
            ))
            if after is not None:
                selected = selected.where(key > after)
            return selected.order_by(key).limit(2)

        return _in_order(self._select("control", statement), after, _CONTROL_KEY, "key")

    def scope_controls(
        self, namespace: ScopeNamespace, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the Controls of one namespace, one a scope at most, in key order.

        Args:
            namespace: ``scope`` (registrations), ``scope_quarantine`` (receipts) or
                ``user_deletion`` (deletions that have not ended).
            after: The exclusive last canonical scope id of the previous page.
            limit: The page bound, 1 through MAX_PAGE_SIZE.

        Returns:
            Complete decoded Control rows; a short page exhausts the namespace.
            Concurrent registrations may change later pages; no snapshot is promised.

        Raises:
            QuoteMemError: If the cursor, page bound or physical routing is invalid.
        """
        self._check_page(after, limit, _SCOPE_ID)
        prefix = namespace + ":"

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            selected = select(table).where(key >= prefix, key < namespace + ";")
            if after is not None:
                selected = selected.where(key > prefix + after)
            return selected.order_by(key).limit(limit)

        return _in_order(self._select("control", statement),
                         None if after is None else prefix + after, _CONTROL_KEY, "key")

    def scope_family_controls(
        self, family: str, scope_id: str, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page one family's Controls of one scope (``{family}:{scope_id}:...``) in key order.

        Args:
            family: The Control family, without its separator.
            scope_id: The exact scope id.
            after: The exclusive last key of the previous page.
            limit: The page bound, 1 through MAX_PAGE_SIZE.

        Returns:
            Complete decoded Control rows; a short page exhausts the family. No snapshot is
            promised.

        Raises:
            QuoteMemError: If the cursor, page bound or physical routing is invalid.
        """
        self._check_page(after, limit, _CONTROL_KEY)
        prefix = f"{family}:{scope_id}:"

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            selected = select(table).where(key >= prefix, key < f"{family}:{scope_id};")
            if after is not None:
                selected = selected.where(key > after)
            return selected.order_by(key).limit(limit)

        return _in_order(self._select("control", statement), after, _CONTROL_KEY, "key")

    def forget_intents(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the forget intents (``intent:{s}:{p}:forget:{binding}:{nonce}``) in key order.

        Args:
            after: The exclusive last key of the previous page.
            limit: The page bound, 1 through MAX_PAGE_SIZE.

        Returns:
            Complete decoded Control rows; a short page exhausts the namespace. No snapshot
            is promised.

        Raises:
            QuoteMemError: If the cursor, page bound or physical routing is invalid.
        """
        self._check_page(after, limit, _CONTROL_KEY)

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            selected = select(table).where(key >= "intent:", key < "intent;")
            if after is not None:
                selected = selected.where(key > after)
            return selected.order_by(key).limit(limit)

        return _in_order(self._select("control", statement), after, _CONTROL_KEY, "key")

    def forget_requests(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the stored forget requests of every scope (``forget_request:{s}:{id}``) in key
        order, as `forget_intents` pages the intents."""
        return self._namespace("forget_request", after, limit)

    def erasure_fences(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the erasure fences of every scope (``erasure:{s}:{controller}``)."""
        return self._namespace("erasure", after, limit)

    def waiting_adds(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the messages of every scope that wait to be read again
        (``add_waiting:{scope}:{request_key}``) in key order."""
        return self._namespace("add_waiting", after, limit)

    def owed_adds(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page the Adds of every scope whose forget work is not done
        (``add_owed:{scope}:{request_key}``) in key order."""
        return self._namespace("add_owed", after, limit)

    def _namespace(self, name: str, after: str | None, limit: int) -> list[dict[str, Any]]:
        """Page the Controls of one namespace in key order.

        Raises:
            QuoteMemError: If the cursor, page bound or physical routing is invalid.
        """
        self._check_page(after, limit, _CONTROL_KEY)

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            selected = select(table).where(key >= f"{name}:", key < f"{name};")
            if after is not None:
                selected = selected.where(key > after)
            return selected.order_by(key).limit(limit)

        return _in_order(self._select("control", statement), after, _CONTROL_KEY, "key")

    def forgotten_memory_count(self, scope: ScopeV1) -> int:
        """Count the distinct memories the exact scope's succeeded memory forgets removed.

        One aggregate over the scope's ``forget`` Runs (``ix_run_scope``) whose
        target is a memory and whose status is ``succeeded``; no Run row is
        decoded and no target id leaves this method. A forget of sentences alone
        (a scope target) and a forget not yet completed are not counted.

        Raises:
            QuoteMemError: If the scope or the stored aggregate is invalid.
            RuntimeError: If the workspace or its backend is closed.
        """
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            return select(func.count(table.c.target_id.distinct()).label("targets")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.run_kind == "forget", table.c.target_kind == "memory",
                table.c.status == "succeeded",
            )

        try:
            rows = self._select("run", statement, complete=False)
            if len(rows) != 1:
                raise ValueError("The forgotten count is not exactly one scalar")
            return _TargetCount.model_validate(rows[0]).targets
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored forgotten count") from error

    # Content-free aggregates of the system data view (``api.memory_system``) ---------------

    def system_groups(self, kind: str, scope: ScopeV1, column: str) -> list[tuple[str | None, int]]:
        """Count the exact scope's rows of ``kind`` by one closed code column.

        Only the columns `SYSTEM_GROUPS` names are grouped: statuses, kinds and reason or
        failure codes, never text, ids or digests. One GROUP BY over the scope's index; no
        row is decoded and no row leaves this method.

        Raises:
            QuoteMemError: ``invalid_request`` for a column not in `SYSTEM_GROUPS`;
                ``schema_invalid`` for an invalid stored aggregate.
        """
        if column not in SYSTEM_GROUPS.get(kind, frozenset()):
            raise QuoteMemError("invalid_request", "The column is not a system data group")
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            value = table.c[column]
            return select(value.label("group_value"), func.count().label("group_count")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
            ).group_by(value)

        try:
            rows = self._select(kind, statement, complete=False)
            found = [_GroupCount.model_validate(row) for row in rows]
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored system group") from error
        return sorted(((row.group_value, row.group_count) for row in found),
                      key=lambda pair: (-pair[1], pair[0] or ""))

    def system_extent(self, kind: str, scope: ScopeV1) -> tuple[int, int | None, int | None]:
        """The exact scope's row count of ``kind`` and its first and last ``created_at``.

        Raises:
            QuoteMemError: ``invalid_request`` for a kind the view does not count;
                ``schema_invalid`` for an invalid stored aggregate.
        """
        if kind not in SYSTEM_EXTENTS:
            raise QuoteMemError("invalid_request", "The table is not a system data table")
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            created = table.c.created_at
            return select(func.count().label("rows"), func.min(created).label("first"),
                          func.max(created).label("last")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id)

        try:
            rows = self._select(kind, statement, complete=False)
            if len(rows) != 1:
                raise ValueError("A system extent is exactly one row")
            extent = _Extent.model_validate(rows[0])
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored system extent") from error
        return extent.rows, extent.first, extent.last

    def newest_time(self) -> int:
        """The newest time any write of this store's Writer carries; 0 for an empty store.

        Every such write changes a Control or a Run at its own time.

        Raises:
            QuoteMemError: ``schema_invalid`` for an invalid stored aggregate.
        """
        def statement(table: Table) -> Select[Any]:
            return select(func.max(table.c.updated_at).label("newest"))

        try:
            return max(_Newest.model_validate(row).newest or 0 for kind in ("control", "run")
                       for row in self._select(kind, statement, complete=False))
        except ValidationError as error:
            raise QuoteMemError("schema_invalid", "Invalid stored time") from error

    def system_tombstones(self, scope: ScopeV1) -> int:
        """How many tombstones the exact scope holds: one number, read by one COUNT over
        ``ix_tomb_seq``; no column of any tombstone (time, subject or digest) is read.

        Raises:
            QuoteMemError: ``schema_invalid`` for an invalid stored aggregate.
        """
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            return select(func.count().label("rows")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id)

        try:
            rows = self._select("tombstone", statement, complete=False)
            if len(rows) != 1:
                raise ValueError("A tombstone count is exactly one row")
            return _MeasureCount.model_validate(rows[0]).rows
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored tombstone count") from error

    def system_quantiles(self, kind: str, scope: ScopeV1, measure: str,
                         quantiles: Sequence[float]) -> dict[float, int | None]:
        """The nearest-rank quantiles of one content-free measure of the scope's rows.

        ``measure`` is one of `SYSTEM_MEASURES`: a Run's duration, a Search's latency,
        injected tokens or number of returned items. Each quantile is one indexed
        ``ORDER BY ... LIMIT 1 OFFSET k`` after a count; null without a value.

        Raises:
            QuoteMemError: ``invalid_request`` for a measure not in `SYSTEM_MEASURES`;
                ``schema_invalid`` for an invalid stored aggregate.
        """
        if measure not in SYSTEM_MEASURES.get(kind, frozenset()):
            raise QuoteMemError("invalid_request", "The measure is not a system data measure")
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def value_of(table: Table) -> Any:
            if measure == "duration_ms":
                return table.c.finished_at - table.c.started_at
            if measure == "returned":
                return func.json_array_length(table.c.returned)
            return table.c[measure]

        def counted(table: Table) -> Select[Any]:
            value = value_of(table)
            return select(func.count(value).label("rows")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                value.is_not(None))

        try:
            rows = self._select(kind, counted, complete=False)
            if len(rows) != 1:
                raise ValueError("A system measure count is exactly one row")
            total = _MeasureCount.model_validate(rows[0]).rows
            found: dict[float, int | None] = {}
            for quantile in quantiles:
                if total == 0:
                    found[quantile] = None
                    continue
                offset = min(total - 1, max(0, int(quantile * total + 0.999999) - 1))

                def ranked(table: Table, offset: int = offset) -> Select[Any]:
                    value = value_of(table)
                    return select(value.label("measure")).where(
                        table.c.scope_kind == query.scope_kind,
                        table.c.scope_id == query.scope_id, value.is_not(None),
                    ).order_by(value).limit(1).offset(offset)

                picked = self._select(kind, ranked, complete=False)
                found[quantile] = (_Measure.model_validate(picked[0]).measure
                                   if picked else None)
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored system measure") from error
        return found

    def system_record_sizes(self, scope: ScopeV1) -> tuple[int, int]:
        """The total and largest stored body size in bytes of the scope's Artifacts; the
        bodies themselves never leave the engine.

        Raises:
            QuoteMemError: ``schema_invalid`` for an invalid stored aggregate.
        """
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            size = func.length(sql_cast(table.c.body, LargeBinary))
            return select(func.coalesce(func.sum(size), 0).label("total"),
                          func.coalesce(func.max(size), 0).label("largest")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id)

        try:
            rows = self._select("artifact", statement, complete=False)
            if len(rows) != 1:
                raise ValueError("A record size is exactly one row")
            sizes = _Sizes.model_validate(rows[0])
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored record size") from error
        return sizes.total, sizes.largest

    def system_control_families(self, scope_id: str) -> list[tuple[str, int, int | None]]:
        """Count one exact scope's Controls by key family, with each family's last update.

        A Control key names its scope as its second ``:`` field (``family:scope:...``);
        only the family word, the count and the latest ``updated_at`` leave, never a key
        or a value. The table has no scope column, so this is one bounded scan of the
        Control keys (tens per scope).

        Raises:
            QuoteMemError: ``invalid_request`` for a scope that is not canonical;
                ``schema_invalid`` for an invalid stored aggregate.
        """
        try:
            canonical = _SCOPE_ID.validate_python(scope_id, strict=True)
        except ValidationError:
            raise QuoteMemError("invalid_request",
                                "Control counts require a canonical scope") from None

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            colon = func.instr(key, ":")
            family = func.substr(key, 1, colon - 1)
            rest = func.substr(key, colon + 1)
            named = or_(rest == canonical, func.substr(rest, 1, len(canonical) + 1)
                        == canonical + ":")
            return select(family.label("group_value"), func.count().label("group_count"),
                          func.max(table.c.updated_at).label("last")).where(
                colon > 1, named).group_by(family)

        try:
            rows = self._select("control", statement, complete=False)
            found = [_FamilyCount.model_validate(row) for row in rows]
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored control count") from error
        return sorted(((row.group_value, row.group_count, row.last) for row in found),
                      key=lambda item: (-item[1], item[0]))

    def scope_fences(self, scope_id: str) -> list[dict[str, Any]]:
        """Read at most three fence owners in one exact canonical scope.

        Args:
            scope_id (str): Canonical sc_ identity; no raw scope or SQL input.

        Returns:
            list[dict[str, Any]]: Complete decoded erasure/maintenance Control
                rows, ordered by key after the bounded read. One of each may
                coexist during takeover. Three rows prove duplicate namespace
                ownership; callers must fail closed rather than treat this as
                an exhaustive list. Unknown suffixes are returned for the
                caller's integrity gate, never silently discarded.

        Raises:
            QuoteMemError: If the scope identity or physical routing is invalid.
            RuntimeError: If the workspace or its backend is closed.

        Notes:
            Scope ownership is assigned through these key namespaces.
            The fixed ASCII colon-to-semicolon successor bounds each prefix
            under BINARY collation. SQL LIMIT 3 and the key index bound this
            read; it does not scan or parse every Control value. Existing
            shared-lock, codec, and response-drain rules apply through _select.
        """
        try:
            canonical = _SCOPE_ID.validate_python(scope_id, strict=True)
        except ValidationError:
            raise QuoteMemError("invalid_request",
                                "Fence lookup requires a canonical scope") from None

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            return (
                select(table)
                .where(
                    or_(
                        *[
                            and_(key >= prefix + ":", key < prefix + ";")
                            for prefix in (
                                f"erasure:{canonical}",
                                f"maintenance:{canonical}",
                            )
                        ]
                    )
                )
                .limit(3)
            )

        return sorted(self._select("control", statement), key=lambda row: row["key"])

    def bench_scope_activity(
        self, tenant_id: str, *, after: str | None = None, limit: int = 128,
    ) -> tuple[BenchScopeActivity, ...]:
        """Page exact-tenant user reception metadata for background discovery.

        All Evidence states contribute chronology. Eligibility must be proven
        independently from full Evidence. SQL bounds returned headers; grouping
        work itself is not constant time.
        """
        self._check_page(after, limit, _SCOPE_ID)
        tenant_adapter: TypeAdapter[str] = TypeAdapter(TenantId)
        tenant = tenant_adapter.validate_python(tenant_id, strict=True)

        def statement(table: Table) -> Select[Any]:
            identity = table.c.scope_id.collate("BINARY")
            selected = select(
                table.c.scope_id,
                func.max(table.c.ingested_at).label("last_ingested_at"),
                func.max(table.c.ingested_commit_seq).label("last_input_seq"),
            ).where(self._column("evidence", table, "tenant_id") == tenant,
                    table.c.scope_kind == "user")
            if after is not None:
                selected = selected.where(identity > after)
            return selected.group_by(identity).order_by(identity).limit(limit)

        try:
            values = tuple(BenchScopeActivity.model_validate(row) for row in _in_order(
                self._select("evidence", statement, complete=False), after, _SCOPE_ID, "scope_id",
            ))
            if len(values) > limit:
                raise ValueError("Scope activity changed its exact page")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored scope activity") from error
        return values

    def has_available_evidence(self, scope: ScopeV1, tenant_id: str, at_time: int) -> bool:
        """Check live Evidence membership without hydrating any source body.

        This scheduling hint grants no frozen eligibility or execution authority.
        Expiry is exclusive, matching the actual finalize Evidence scan.
        """
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))
        tenant_adapter: TypeAdapter[str] = TypeAdapter(TenantId)
        time_adapter: TypeAdapter[int] = TypeAdapter(SystemTimestamp)
        tenant = tenant_adapter.validate_python(tenant_id, strict=True)
        now = time_adapter.validate_python(at_time, strict=True)

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns(
                "evidence", table, _EvidenceReferenceHeader.model_fields,
            )).where(
                self._column("evidence", table, "tenant_id") == tenant,
                table.c.scope_kind == query.scope_kind,
                table.c.scope_id == query.scope_id, table.c.state == "active",
                or_(table.c.expires_at.is_(None), table.c.expires_at > now),
            ).limit(1)

        try:
            values = tuple(_EvidenceReferenceHeader.model_validate(row) for row in self._select(
                "evidence", statement, complete=False,
            ))
            if len(values) > 1 or any(
                (value.tenant_id, value.scope_kind, value.scope_id)
                != (tenant, query.scope_kind, query.scope_id) for value in values
            ):
                raise ValueError("Available Evidence changed its exact membership")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid available Evidence membership") from error
        return bool(values)

    def latest_bench_activity(self, scope: ScopeV1, tenant_id: str) -> int | None:
        """Read latest durable Add/execution activity without hydrating source or input.

        Evidence uses its bound tenant authority; Run has scope columns only. The
        two bounded scalar reads are not a snapshot. The idle scheduler must
        recheck its Writer mutation witness before using this admission hint.
        """
        query = ScopeV1.model_validate(scope.model_dump(mode="python"))
        tenant_adapter: TypeAdapter[str] = TypeAdapter(TenantId)
        tenant = tenant_adapter.validate_python(tenant_id, strict=True)
        if query.scope_kind != "user":
            raise QuoteMemError("invalid_request", "Bench activity requires an exact user")

        def reception(table: Table) -> Select[Any]:
            return select(func.max(table.c.ingested_at).label("last_activity")).where(
                self._column("evidence", table, "tenant_id") == tenant,
                table.c.scope_kind == query.scope_kind,
                table.c.scope_id == query.scope_id,
            ).limit(1)

        def execution(table: Table) -> Select[Any]:
            activity = func.coalesce(
                table.c.updated_at, table.c.finished_at, table.c.started_at, table.c.created_at,
            )
            return select(func.max(activity).label("last_activity")).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.run_kind.in_(("session_ingestion", "finalize")),
            ).limit(1)

        values: list[int] = []
        try:
            for kind, statement in (("evidence", reception), ("run", execution)):
                rows = self._select(kind, statement, complete=False)
                if len(rows) != 1:
                    raise ValueError("Activity aggregate did not return exactly one scalar")
                value = _ActivityTimestamp.model_validate(rows[0]).last_activity
                if value is not None:
                    values.append(value)
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored activity timestamp") from error
        return max(values) if values else None

    def pending_finalizes(
        self, *, after: str | None = None, limit: int = 128,
    ) -> list[dict[str, Any]]:
        """Page nonterminal finalize roots for strict startup classification.

        The returned complete Run grants no epoch adoption or execution ticket.
        """
        self._check_page(after, limit, _ULID)

        def statement(table: Table) -> Select[Any]:
            selected = select(table).where(
                table.c.run_kind == "finalize", table.c.commit_mode == "orchestrator",
                table.c.parent_run_id.is_(None),
                table.c.status.in_(("queued", "running", "manual_attention")),
            )
            if after is not None:
                selected = selected.where(table.c.object_id > after)
            return selected.order_by(table.c.object_id).limit(limit)

        return _in_order(self._select("run", statement), after, _ULID)

    def active_finalize_leases(
        self, *, after: str | None = None, limit: int = 128,
    ) -> tuple[dict[str, Any], ...]:
        """Page durable preparing/held leases without retaining the active backlog.

        Full strict Controls are validated, including malformed states selected
        for rejection. Callers must recheck each current lease under the Writer
        before using its existing issued ticket; a page grants no authority.
        """
        from quotemem.core.controls import (
            ControlRowV1,
            HeldFinalizeLeaseV1,
            PreparingFinalizeLeaseV1,
        )

        self._check_page(after, limit, _SCOPE_ID)
        prefix = "lease:finalize:"

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            state = self._control_state(
                table.c.value, ("preparing", "held", "released", "cancelled"),
            )
            selected = select(table).where(
                key >= prefix, key < "lease:finalize;",
                or_(state.not_in(("released", "cancelled")), state.is_(None)),
            )
            if after is not None:
                selected = selected.where(key > prefix + after)
            return selected.order_by(key).limit(limit)

        try:
            values = tuple(_in_order(self._select("control", statement),
                                     None if after is None else prefix + after,
                                     _CONTROL_KEY, "key"))
            for raw in values:
                row = ControlRowV1.model_validate(raw)
                if not row.key.startswith(prefix) or not isinstance(
                    row.value, PreparingFinalizeLeaseV1 | HeldFinalizeLeaseV1,
                ):
                    raise ValueError("Active finalize lease changed its selected namespace")
                _SCOPE_ID.validate_python(row.key[len(prefix):], strict=True)
            if len(values) > limit:
                raise ValueError("Active finalize leases changed their exact page")
        except (ValueError, ValidationError) as error:
            raise QuoteMemError("schema_invalid", "Invalid active finalize lease page") from error
        return values

    def _control_state(self, column: Any, states: tuple[str, ...]) -> Any:
        """Project a closed state through the bound HB JSON compiler.

        HB's native JSON column can contain the string produced by Json.encode.
        Its dialect compiler handles that storage envelope and scalar kinds.
        Unknown, null and malformed payloads stay NULL for strict caller rejection.
        The caller invokes this inside the existing workspace/backend read lock.
        """
        dialect = self._json_dialect()
        return case(*(
            (dialect.json_get_expression(column, ("state",), "eq", state), state)
            for state in states
        ), else_=None)

    def _json_dialect(self) -> Any:
        """Resolve JSON semantics only from the already-bound main backend."""
        from heavenbase.backends.sql.capabilities import sql_dialect_spec

        backend = self._workspace.backends.get("main")
        return sql_dialect_spec(backend.type, resolver=backend.module_resolver)

    def evidence_texts(
        self, scope: ScopeV1, *, after: str | None = None, limit: int = MAX_PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        """Page a scope's Evidence parts of every state with only the fields that read their
        text: identity, message coordinates, state, text, withheld spans and ingest commit.

        A reader of every message's text (the forget kernel's Evidence surface) pays for a
        page of whole parts with each part's vector and image; this page selects
        ``EVIDENCE_TEXT_FIELDS`` alone, in ascending object_id order after the exclusive
        cursor. It is provable by the scope's Evidence membership, as an ``EvidenceRows``
        page is; it grants no eligibility and applies no state filter.

        Raises:
            QuoteMemError: For invalid scope or page arguments, or a malformed or
                substituted stored row.
        """
        return self._evidence_page(scope, EVIDENCE_TEXT_FIELDS, after, limit)

    def evidence_parts(
        self, scope: ScopeV1, tenant_id: str, *, after: str | None = None,
        limit: int = MAX_PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        """Page a scope's Evidence as an ``EvidenceRows`` page gives it, without the vectors.

        A vector is most of a part's bytes and of the time that reads it, and what reads the
        messages of a user for their words never asks for one. It grants no more than
        ``evidence_texts`` does, and raises as it does.
        """
        from quotemem.store.normalized_row_codec import evidence_part_image

        return [evidence_part_image(row, tenant_id=tenant_id)
                for row in self._evidence_page(scope, EVIDENCE_PART_FIELDS, after, limit)]

    def _evidence_page(
        self, scope: ScopeV1, fields: tuple[str, ...], after: str | None, limit: int,
    ) -> list[dict[str, Any]]:
        self._check_page(after, limit, _ULID)
        query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)

        def statement(table: Table) -> Select[Any]:
            selected = select(*self._columns("evidence", table, fields)).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id)
            if after is not None:
                selected = selected.where(table.c.object_id > after)
            return selected.order_by(table.c.object_id).limit(limit)

        rows = self._select("evidence", statement, complete=False,
                            membership=_page_membership(query))
        if len(rows) > limit or any(
            set(row) != set(fields)
            or (row["scope_kind"], row["scope_id"]) != (query.scope_kind, query.scope_id)
            for row in rows
        ):
            raise QuoteMemError("schema_invalid", "Evidence text projection changed its page")
        return _in_order(rows, after, _ULID)

    def evidence_saying(self, scope: ScopeV1, contacts: Collection[str]) -> list[str]:
        """The texts of a scope's active messages that may say one of ``contacts``, each an email
        address in small letters or the digits of a phone number.

        SQLite looks for them, so no other message is hydrated: for an address in either case,
        for a number whatever stands between its digits. A text is one Evidence part, or what
        stands around the cut between two parts of a message, since a value can lie across it.
        The caller reads each by the rule. It grants no eligibility.
        """
        def says(text: Any) -> Any:
            small, digits = func.lower(text), text
            for sign in _BETWEEN_DIGITS:
                digits = func.replace(digits, sign, "")
            found = [func.instr(small if "@" in one else digits, one) > 0 for one in contacts]
            if any("@" not in one for one in contacts):
                found.append(text.op("GLOB")(_OTHER_DIGITS))
            return or_(*found)

        def member(table: Table) -> Any:
            return and_(table.c.scope_kind == scope.scope_kind,
                        table.c.scope_id == scope.scope_id, table.c.state == "active")

        def whole(table: Table) -> Select[Any]:
            return select(table.c.text).where(member(table), says(table.c.text))

        def cut(table: Table) -> Select[Any]:
            def following(value: Any) -> Any:
                return func.lead(value).over(
                    partition_by=(table.c.session_id, table.c.request_id, table.c.ordinal),
                    order_by=table.c.part_no)

            parts = select(
                func.substr(table.c.text, -_AT_A_CUT).label("before"),
                following(func.substr(table.c.text, 1, _AT_A_CUT)).label("after"),
                (following(table.c.part_no) - table.c.part_no).label("step"),
            ).where(member(table), or_(
                table.c.part_no > 0,
                self._column("evidence", table, "byte_end") > MAX_EVIDENCE_PART_BYTES - 4,
            )).subquery()
            around = parts.c.before.concat(parts.c.after)
            return select(around.label("text")).where(parts.c.step == 1, says(around))

        return [cast(str, row["text"]) for statement in (whole, cut) if contacts
                for row in self._select("evidence", statement, complete=False)]

    def latest_finalize_input(self, scope: ScopeV1, *, before: int) -> str | None:
        """Locate the latest earlier owner input for incremental inventory reuse.

        This is only a hint. The consumer validates its exact artifact scope,
        expanded members and semantic binding before borrowing any suffix.
        """
        selected = ScopeV1.model_validate(scope.model_dump(mode="python"))

        def statement(table: Table) -> Select[Any]:
            return select(table.c.input_ref).where(
                table.c.scope_kind == selected.scope_kind,
                table.c.scope_id == selected.scope_id,
                table.c.run_kind == "finalize", table.c.parent_run_id.is_(None),
                table.c.created_at < before, table.c.input_ref.is_not(None),
            ).order_by(table.c.created_at.desc(), table.c.object_id.desc()).limit(1)

        rows = self._select("run", statement, complete=False)
        return None if not rows else str(rows[0]["input_ref"])

    def scoped_request_ledger_headers(
        self, scope: ScopeV1, *, after: str | None = None, limit: int = 128,
    ) -> tuple[dict[str, Any], ...]:
        """Enumerate every exact-scope reception ledger, including retired sessions."""
        self._check_page(after, limit, _SESSION_HASH)
        selected = ScopeV1.model_validate(scope.model_dump(mode="json"))
        prefix = f"request_ledger:{selected.scope_id}"

        def statement(table: Table) -> Select[Any]:
            key = table.c.key.collate("BINARY")
            query = select(table.c.object_id, table.c.key, table.c.version).where(
                key >= prefix + ":", key < prefix + ";",
            )
            if after is not None:
                query = query.where(key > prefix + ":" + after)
            return query.order_by(key).limit(limit)

        try:
            values = tuple(_RequestLedgerHeader.model_validate(row) for row in _in_order(
                self._select("control", statement, complete=False),
                None if after is None else f"{prefix}:{after}", _CONTROL_KEY, "key",
            ))
            if len(values) > limit:
                raise ValueError("Reception directory changed its exact page")
            for value in values:
                _ledger_session(value, prefix)
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored reception directory") from error
        return tuple(value.model_dump(mode="json") for value in values)

    def add_receipt_heads(self) -> Iterable[dict[str, Any]]:
        """Page the latest request ledger per session, including retired sessions."""
        return _walk(
            partial(self._select, "control"),
            lambda table: select(table).where(table.c.key < "request_ledger;"),
            _CONTROL_KEY, "key", "request_ledger:",
        )

    def stored_rows(self, kind: str) -> Iterable[dict[str, Any]]:
        """Scan every row of a kind as it is stored, in id order: decoded by its HB codec, its
        seals closed and a normalized row not restored (``Writer.iter_rows`` does both)."""
        yield from self._table_pages(kind, select, complete=False)

    def cold_rows(self, kind: str) -> Iterable[dict[str, Any]]:
        """Scan every row of a kind that is never sealed, in id order, as ``Writer.iter_rows``
        gives them; an Evidence image also goes into the Writer's memo.

        Args:
            kind: The Entity kind.

        Yields:
            The rows, decoded and restored; each is the caller's own.
        """
        assert kind not in SEALED_KINDS
        yield from self._table_pages(kind, select, complete=True)

    def cold_revisions(self) -> Iterable[dict[str, Any]]:
        """Scan every revision as it is stored, in id order: its ``snapshot`` is the column's
        own text, sealed or not and also when it is stored as a BLOB, and every other field is
        decoded by its HB codec."""
        def statement(table: Table) -> Select[Any]:
            return select(*(
                sql_cast(column, Text).label(_STORED_SNAPSHOT)
                if column is table.c.snapshot else column for column in table.c
            ))

        yield from self._table_pages("revision", statement, complete=False)

    def _table_pages(
        self, kind: str, statement: Callable[[Table], Select[Any]], *, complete: bool,
    ) -> Iterable[dict[str, Any]]:
        """Read every row of a kind in id order (`_walk`), a damaged id that sorts below every
        text too."""
        note_unprovable_read()
        yield from _walk(partial(self._selected, kind, complete=complete, physical=True),
                         statement, _ROW_IDS.get(kind, _ULID))

    def physical_revisions(
        self, ids: Sequence[str],
    ) -> list[dict[str, Any] | None]:
        """Read one Writer cache batch, preserving seals until the logical read."""
        if not ids:
            return []
        if len(ids) > MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request", "Revision page too large")

        def statement(table: Table) -> Select[Any]:
            return select(*(
                column.label("_aml_snapshot") if column is table.c.snapshot else column
                for column in table.c
            )).where(or_(*(table.c.object_id.in_(batch)
                           for batch in batched(ids, MAX_IN_VALUES))))

        rows = self._selected("revision", statement, physical=True)
        found = {row["object_id"]: row for row in rows}
        return [found.get(key) for key in ids]

    def pending_runs(self, kind: str) -> Iterable[dict[str, Any]]:
        """Page unfinished bootstrap runs through the status and kind index."""
        for status in PENDING_RUN_STATUSES:
            yield from _walk(
                partial(self._select, "run"),
                lambda table, status=status: select(table).where(
                    table.c.status == status, table.c.run_kind == kind), _ULID)

    def open_runs(self, kinds: Sequence[str], scope_id: str) -> Iterable[dict[str, Any]]:
        """Page one scope's unfinished runs of some kinds through the status and kind index."""
        return _walk(partial(self._select, "run"), lambda table: select(table).where(
            table.c.status.in_(PENDING_RUN_STATUSES), table.c.run_kind.in_(kinds),
            table.c.scope_id == scope_id), _ULID)

    def versions_of(self, memory_ids: Iterable[str]) -> Iterable[dict[str, Any]]:
        """Every version of the named memories, opened, by its unique (memory, version)."""
        for chunk in batched(memory_ids, MAX_IN_VALUES):
            yield from self._select("revision", lambda table, chunk=chunk: select(table).where(
                table.c.memory_id.in_(chunk)).order_by(table.c.memory_id, table.c.version))

    def inputless_adds(self, *, after: str | None = None, limit: int = 128) -> list[dict[str, Any]]:
        """Page the exact inputless ordinary Add startup header.

        Args:
            after (str | None): Exclusive last Run ULID from the preceding page.
            limit (int): SQL page bound from 1 through MAX_PAGE_SIZE (512).

        Returns:
            list[dict[str, Any]]: Complete session_ingestion/orchestrator Run
                rows with queued status, await_input stage, and NULL input_ref,
                in object_id order. Header selection does not authorize recovery,
                adoption, abandonment, or restoration of any orphan receipt.

        Raises:
            QuoteMemError: If the cursor, page size, or physical routing is invalid.
            RuntimeError: If the workspace or backend is closed.

        Notes:
            Each page uses the current stored view. The recovery owner must
            revalidate its final proof under the applicable Writer protocol.
        """
        self._check_page(after, limit, _ULID)

        def statement(table: Table) -> Select[Any]:
            query = select(table).where(
                table.c.run_kind == "session_ingestion",
                table.c.commit_mode == "orchestrator",
                table.c.status == "queued",
                table.c.stage == "await_input",
                table.c.input_ref.is_(None),
            )
            if after is not None:
                query = query.where(table.c.object_id > after)
            return query.order_by(table.c.object_id).limit(limit)

        return _in_order(self._select("run", statement), after, _ULID)

    def inputless_adds_of(
        self, scope_kind: ScopeKind, scope_id: str, *, limit: int = 64,
    ) -> list[str]:
        """List one scope's saved Adds that are not ordered yet, oldest first.

        The same header as `inputless_adds` (queued ``session_ingestion``/``orchestrator``
        Runs in ``await_input`` with a NULL ``input_ref``), read through the scope prefix of
        the Run index.

        Args:
            scope_kind: The exact scope kind.
            scope_id: The canonical scope id.
            limit: SQL page bound from 1 through MAX_PAGE_SIZE (512).

        Returns:
            Their Run ids in object_id order, at most ``limit``.

        Raises:
            QuoteMemError: If the page size is invalid.
            RuntimeError: If the workspace or backend is closed.
        """
        self._check_page(None, limit, _ULID)

        def statement(table: Table) -> Select[Any]:
            return select(table).where(
                table.c.scope_kind == scope_kind,
                table.c.scope_id == scope_id,
                table.c.run_kind == "session_ingestion",
                table.c.commit_mode == "orchestrator",
                table.c.status == "queued",
                table.c.stage == "await_input",
                table.c.input_ref.is_(None),
            ).order_by(table.c.object_id).limit(limit)

        return [cast(str, row["object_id"]) for row in self._select("run", statement)]

    def pending_privacy(
        self, scope_id: str | None = None, *, after: str | None = None, limit: int = 128
    ) -> list[dict[str, Any]]:
        """Page unresolved affected-set retention owners before ordinary Add recovery.

        Args:
            scope_id: Optional canonical exact scope, never a raw external identity.
            after: Exclusive last Run ULID from the preceding page.
            limit: Actual SQL page bound from 1 through 512.

        Returns:
            Complete queued/running retention/destructive_scan/affected_set headers.
            A caller must prove the strict input or reserve an inputless owner;
            this selector never assumes an orphan Artifact is an attached input.

        Raises:
            QuoteMemError: For invalid scalar bounds or physical routing.

        Notes:
            The Run kind index narrows candidates; status/mode/target predicates
            are residual filters. LIMIT bounds returned rows, not examined rows.
        """
        self._check_page(after, limit, _ULID)
        try:
            canonical = (
                None if scope_id is None else _SCOPE_ID.validate_python(scope_id, strict=True)
            )
        except ValidationError:
            raise QuoteMemError("invalid_request",
                                "Privacy lookup requires a canonical scope") from None

        def statement(table: Table) -> Select[Any]:
            query = select(table).where(
                table.c.run_kind == "retention",
                table.c.commit_mode == "destructive_scan",
                table.c.target_kind == "affected_set",
                table.c.status.in_(("queued", "running")),
            )
            if canonical is not None:
                query = query.where(table.c.scope_id == canonical)
            if after is not None:
                query = query.where(table.c.object_id > after)
            return query.order_by(table.c.object_id).limit(limit)

        return _in_order(self._select("run", statement), after, _ULID)

    def run_children(
        self, run_id: str, *, after: str | None = None, limit: int = 128
    ) -> list[dict[str, Any]]:
        """Read one parent's complete child headers with bound keyset paging.

        Args:
            run_id: Canonical parent Run ULID.
            after: Exclusive last child ULID.
            limit: Actual SQL page bound from 1 through 512.

        Returns:
            Full children ordered by object_id, selected through parent_run_id.

        Raises:
            QuoteMemError: For invalid identities, bounds, or physical routing.
        """
        identifier = self._run_id(run_id)
        self._check_page(after, limit, _ULID)

        def statement(table: Table) -> Select[Any]:
            query = select(table).where(table.c.parent_run_id == identifier)
            if after is not None:
                query = query.where(table.c.object_id > after)
            return query.order_by(table.c.object_id).limit(limit)

        # Every Run upsert retires its parent's child set, so this page is
        # proven by that membership and the rows it returned.
        return _in_order(self._select("run", statement, membership=(
            membership_family("run-child"), membership_key("run-child", identifier),
        )), after, _ULID)

    def run_effects(self, run_id: str, *, include_children: bool = True) -> bool:
        """Probe direct persisted effects with bounded SQL.

        Args:
            run_id (str): Exact producer/parent Run ULID.
            include_children (bool): Include child headers by default. False
                proves direct domain effects only; callers must inspect children.

        Returns:
            bool: Whether a child Run, a candidate it owns, or a revision,
                Evidence row, entity or tombstone it wrote names this Run
                through its physical producer field. All probes share one
                workspace read lock; each fully drains its LIMIT 1 response.
                Artifact/Control exemptions and request-bound Evidence without
                origin_run_id require separate caller proofs.

        Raises:
            QuoteMemError: If the Run identity or physical routing is invalid.
            RuntimeError: If the workspace or backend is closed.

        Notes:
            This is a narrow zero-effect prerequisite, not a complete
            graph traversal or permission to abandon the Run. Each producer
            column has an index, so an absent effect costs six
            index searches, never a table scan.
        """
        identifier = self._run_id(run_id)
        with self._workspace._lock.read():
            self._workspace._need_live()
            for kind, field in _EFFECT_PRODUCERS:
                if kind not in self._entities:
                    continue
                if kind == "run" and not include_children:
                    continue
                if self._select(
                    kind,
                    lambda table, column=field: select(table.c.object_id)
                    .where(table.c[column] == identifier)
                    .limit(1),
                    complete=False,
                ):
                    return True
            return False

    def control_provenance(
        self, run_id: str, *, after: str | None = None, limit: int = 128
    ) -> list[dict[str, Any]]:
        """Page full Controls last updated by one exact Run for exemption checks.

        Args:
            run_id (str): Producer Run ULID matched by updated_by_run_id.
            after (str | None): Exclusive last ControlId from the preceding page.
            limit (int): SQL page bound from 1 through MAX_PAGE_SIZE (512).

        Returns:
            list[dict[str, Any]]: Complete decoded Controls in object_id order,
                read through ix_control_run. No value or namespace
                is suppressed: only the recovery owner proves an exemption, such
                as a spent extraction allowance.

        Raises:
            QuoteMemError: If the Run, cursor, page bound, or routing is invalid.
            RuntimeError: If the workspace or backend is closed.
        """
        identifier = self._run_id(run_id)
        self._check_page(after, limit, _CONTROL_ID)

        def statement(table: Table) -> Select[Any]:
            query = select(table).where(table.c.updated_by_run_id == identifier)
            if after is not None:
                query = query.where(table.c.object_id > after)
            return query.order_by(table.c.object_id).limit(limit)

        return _in_order(self._select("control", statement), after, _CONTROL_ID)

    @staticmethod
    def _run_id(run_id: str) -> str:
        try:
            return _ULID.validate_python(run_id, strict=True)
        except ValidationError:
            raise QuoteMemError(
                "invalid_request", "Indexed producer must be a canonical Run ID"
            ) from None

    def artifact_headers(
        self, creator: str, kind: str, *, limit: int = 2,
    ) -> list[dict[str, Any]]:
        """Read bounded physical ownership headers without selecting Artifact body bytes.

        These headers establish locators and envelope ownership only. Logical
        content/address verification remains the authorized scoped reader's job.
        SQL applies the creator/kind predicates and the bound before decoding.
        """
        self._check_page(None, limit, _ARTIFACT_ID)
        try:
            query = ArtifactRows(created_by_run_id=creator, kinds=(kind,))
        except ValidationError:
            raise QuoteMemError(
                "invalid_request", "Artifact headers require a declared creator/kind",
            ) from None

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns("artifact", table, (
                "object_id", "artifact_kind", "schema_version", "tenant_id", "scope_kind",
                "scope_id", "created_by_run_id",
            ))).where(
                table.c.created_by_run_id == query.created_by_run_id,
                table.c.artifact_kind == kind,
            ).order_by(table.c.object_id).limit(limit)

        return self._select("artifact", statement, complete=False)

    def artifact_ids(
        self, creator: str, *, after: str | None = None, limit: int = 128
    ) -> tuple[str, ...]:
        """Read only bounded physical identities for a creator's RowOp budget.

        The actual SQL uses the creator index and a keyset cursor. This method
        does not decode retained content or prove logical Artifact integrity;
        consumers use the normal logical reader when those proofs are needed.
        """
        identifier = self._run_id(creator)
        self._check_page(after, limit, _ARTIFACT_ID)

        def statement(table: Table) -> Select[Any]:
            query = select(table.c.object_id).where(table.c.created_by_run_id == identifier)
            if after is not None:
                query = query.where(table.c.object_id > after)
            return query.order_by(table.c.object_id).limit(limit)

        rows = self._select("artifact", statement, complete=False)
        return tuple(row["object_id"] for row in _in_order(rows, after, _ARTIFACT_ID))

    def session_request_ids(
        self, scope: ScopeV1, session_id: str, *, after: str | None = None, limit: int = 128,
    ) -> tuple[str, ...]:
        """Page distinct raw request identities from every Evidence lifecycle.

        SQL selects only request_id for the exact scope/session, in ascending
        request_id order after the exclusive raw-ID cursor. No content, state,
        TTL or route filter is applied. The caller proves receipt completeness
        and a stable multi-page view under its existing generation/lifetime.

        Raises:
            QuoteMemError: For invalid scope/session/page arguments or malformed
                returned identifiers, ordering or page size.
        """
        try:
            selected_session = _EXTERNAL_ID.validate_python(session_id, strict=True)
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Invalid indexed session identity") from error
        query = self._scope_query(scope.scope_kind, scope.scope_id, selected_session)
        self._check_page(after, limit, _EXTERNAL_ID)

        def statement(table: Table) -> Select[Any]:
            selected = select(table.c.request_id).distinct().where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.session_id == query.session_id,
            )
            if after is not None:
                selected = selected.where(table.c.request_id > after)
            return selected.order_by(table.c.request_id).limit(limit)

        rows = self._select("evidence", statement, complete=False)
        try:
            if any(set(row) != {"request_id"} for row in rows):
                raise ValueError("Request identity projection has other columns")
            if len(rows) > limit:
                raise ValueError("Request identity projection violates its exact page")
            values = tuple(cast(str, row["request_id"])
                           for row in _in_order(rows, after, _EXTERNAL_ID, "request_id"))
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored session request identities") from error
        return values

    def scope_request_keys(
        self, scope: ScopeV1, *, after: tuple[str, str] | None = None,
        limit: int = MAX_PAGE_SIZE,
    ) -> tuple[tuple[str, str], ...]:
        """Page the distinct ``(session_id, request_id)`` pairs of a scope's Evidence.

        SQL selects only the two identities, from every Evidence lifecycle, in ascending
        pair order after the exclusive pair cursor: a check whether any request of the
        scope has Evidence reads one short pair per request, never a part's text or vector.

        Raises:
            QuoteMemError: For invalid scope or page arguments, or malformed returned
                identities, ordering or page size.
        """
        query = self._scope_query(scope.scope_kind, scope.scope_id)
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request",
                                "Indexed page size is outside its resource bound")
        try:
            cursor = None if after is None else _REQUEST_KEY.validate_python(after, strict=True)
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Invalid indexed page cursor") from error

        def statement(table: Table) -> Select[Any]:
            selected = select(table.c.session_id, table.c.request_id).distinct().where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
            )
            if cursor is not None:
                selected = selected.where(or_(
                    table.c.session_id > cursor[0],
                    and_(table.c.session_id == cursor[0], table.c.request_id > cursor[1]),
                ))
            return selected.order_by(table.c.session_id, table.c.request_id).limit(limit)

        rows = self._select("evidence", statement, complete=False)
        try:
            if any(set(row) != {"session_id", "request_id"} for row in rows):
                raise ValueError("Request key projection has other columns")
            if len(rows) > limit:
                raise ValueError("Request key projection violates its exact page")
            values = tuple((cast(str, row["session_id"]), cast(str, row["request_id"]))
                           for row in _in_order(rows, cursor, _REQUEST_KEY,
                                                "session_id", "request_id"))
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored scope request identities") from error
        return values

    def session_source_coordinates(
        self, scope: ScopeV1, session_id: str, request_id: str,
        *, after: str | None = None, limit: int = 128,
    ) -> tuple[dict[str, Any], ...]:
        """Page only immutable receipt coordinates, including canonical tombstones.

        The exact scope/session/request predicates and exclusive object_id cursor
        run before decoding. Returned rows contain the nine _SourceCoordinate
        fields only; they grant no Evidence content, eligibility or erasure proof.

        Raises:
            QuoteMemError: For invalid coordinates/page arguments or malformed stored
                fields, scope/identity substitutions, ordering or page size.
        """
        self._check_page(after, limit, _ULID)
        try:
            query = EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                session_id=_EXTERNAL_ID.validate_python(session_id, strict=True),
                request_id=_EXTERNAL_ID.validate_python(request_id, strict=True),
            )
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Invalid indexed source coordinates") from error

        def statement(table: Table) -> Select[Any]:
            selected = select(*self._columns(
                "evidence", table, _SourceCoordinate.model_fields,
            )).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.session_id == query.session_id, table.c.request_id == query.request_id,
            )
            if after is not None:
                selected = selected.where(table.c.object_id > after)
            return selected.order_by(table.c.object_id).limit(limit)

        try:
            values = tuple(_SourceCoordinate.model_validate(row) for row in _in_order(
                self._select("evidence", statement, complete=False,
                             membership=_query_membership(query)), after, _ULID,
            ))
            if len(values) > limit or any(
                (value.scope_kind, value.scope_id, value.session_id, value.request_id)
                != (query.scope_kind, query.scope_id, query.session_id, query.request_id)
                for value in values
            ):
                raise ValueError("Source coordinate projection violates its exact page")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored session source coordinates") from error
        return tuple(value.model_dump(mode="json") for value in values)

    def source_coordinate(self, object_id: str) -> dict[str, Any] | None:
        """Recheck one exact receipt coordinate without hydrating Evidence content.

        This fixed lookup complements a previously complete issued inventory.
        Its caller retains scope, receipt, generation and privacy authority.

        Raises:
            QuoteMemError: For an invalid ULID or malformed/substituted stored metadata.
        """
        identifier = self._run_id(object_id)

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns("evidence", table, _SourceCoordinate.model_fields)).where(
                table.c.object_id == identifier,
            ).limit(1)

        rows = self._select("evidence", statement, complete=False)
        if not rows:
            return None
        try:
            value = _SourceCoordinate.model_validate(rows[0])
            if len(rows) != 1 or value.object_id != identifier:
                raise ValueError("Source coordinate projection changed its exact locator")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored source coordinate") from error
        return value.model_dump(mode="json")

    def source_ordering_header(self, object_id: str) -> dict[str, Any] | None:
        """Read exact original ordering metadata without hydrating Evidence content.

        The caller joins the nine coordinates to a complete actual receipt proof
        and seals this separate timestamp projection for fixed final rechecks.
        It grants no content, source eligibility, or whole-session authority.
        """
        identifier = self._run_id(object_id)

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns(
                "evidence", table, _SourceOrderingHeader.model_fields,
            )).where(
                table.c.object_id == identifier,
            ).limit(1)

        rows = self._select("evidence", statement, complete=False)
        if not rows:
            return None
        try:
            value = _SourceOrderingHeader.model_validate(rows[0])
            if len(rows) != 1 or value.object_id != identifier:
                raise ValueError("Ordering header changed its exact locator")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored source ordering header") from error
        return value.model_dump(mode="json")

    def evidence_reference_header(self, object_id: str) -> dict[str, Any] | None:
        """Read typed Evidence existence and ownership without content hydration.

        Args:
            object_id: Canonical Evidence locator in this reader's owned table.

        Returns:
            Only object_id, tenant_id, scope_kind and scope_id, or None for an
            absent locator. Erased, expired and inactive rows remain valid
            reference targets; the caller checks tenant and reference scope.
            This metadata grants no content or source eligibility authority.

        Raises:
            QuoteMemError: For an invalid locator or malformed/substituted metadata.
        """
        identifier = self._run_id(object_id)

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns(
                "evidence", table, _EvidenceReferenceHeader.model_fields,
            )).where(
                table.c.object_id == identifier,
            ).limit(1)

        rows = self._select("evidence", statement, complete=False)
        if not rows:
            return None
        try:
            value = _EvidenceReferenceHeader.model_validate(rows[0])
            if len(rows) != 1 or value.object_id != identifier:
                raise ValueError("Evidence reference header changed its exact locator")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored Evidence reference header") from error
        return value.model_dump(mode="json")

    def evidence_reference_headers(
        self, object_ids: Sequence[str],
    ) -> dict[str, dict[str, Any] | None]:
        """Read ``evidence_reference_header`` for several locators, 32 per statement.

        Returns:
            Each distinct locator's header, or None for an absent locator,
            validated exactly as the single read validates it.

        Raises:
            QuoteMemError: For any invalid locator or malformed/substituted metadata.
        """
        return self._headers_by_identity(
            object_ids, _EvidenceReferenceHeader, "Invalid stored Evidence reference header",
        )

    def evidence_read_headers(
        self, object_ids: Sequence[str],
    ) -> dict[str, dict[str, Any] | None]:
        """Read what decides each part's readability, 32 per statement: scope, state,
        route, expiry and withheld ranges (`_EvidenceReadHeader`), never text or vectors.

        Returns:
            Each distinct locator's header, or None for an absent locator.

        Raises:
            QuoteMemError: For any invalid locator or malformed/substituted metadata.
        """
        return self._headers_by_identity(
            object_ids, _EvidenceReadHeader, "Invalid stored Evidence read header",
        )

    def source_ordering_headers(
        self, object_ids: Sequence[str],
    ) -> dict[str, dict[str, Any] | None]:
        """Read ``source_ordering_header`` for several locators, 32 per statement.

        Returns:
            Each distinct locator's header, or None for an absent locator,
            validated exactly as the single read validates it.

        Raises:
            QuoteMemError: For any invalid locator or malformed/substituted metadata.
        """
        return self._headers_by_identity(
            object_ids, _SourceOrderingHeader, "Invalid stored source ordering header",
        )

    def _headers_by_identity(
        self, object_ids: Sequence[str], header: type[StrictModel], message: str,
    ) -> dict[str, dict[str, Any] | None]:
        identifiers = list(dict.fromkeys(self._run_id(value) for value in object_ids))
        result: dict[str, dict[str, Any] | None] = dict.fromkeys(identifiers)
        for offset in range(0, len(identifiers), MAX_IN_VALUES):
            chunk = identifiers[offset:offset + MAX_IN_VALUES]

            def read(rows: Iterable[Mapping[str, Any]] | None = None,
                     chunk: list[str] = chunk) -> dict[str, Any]:
                found: dict[str, Any] = dict.fromkeys(chunk)

                def statement(table: Table) -> Select[Any]:
                    return select(*self._columns("evidence", table, header.model_fields)).where(
                        table.c.object_id.in_(chunk),
                    )

                stored = self._select("evidence", statement, complete=False) if rows is None else (
                    {name: row[name] for name in header.model_fields} for row in rows)
                try:
                    for row in stored:
                        value = header.model_validate(row).model_dump(mode="json")
                        identifier = value["object_id"]
                        if identifier not in chunk or found[identifier] is not None:
                            raise ValueError("Evidence headers changed their exact locators")
                        found[identifier] = value
                except (ValidationError, ValueError) as error:
                    raise QuoteMemError("schema_invalid", message) from error
                return found

            if header is _EvidenceReadHeader and self._forget_reads is not None:
                result.update(self._forget_reads.headers(chunk, read))
            else:
                result.update(read())
        return result

    def entity_header(
        self, scope: ScopeV1, entity_id: str, *, state: EntityState = "active",
    ) -> dict[str, Any] | None:
        """Read one entity's content-free header when it has ``state`` in exactly ``scope``.

        This is the bounded single-row read reception's admission uses to check
        that an SDK-bound entity is active in the scope:
        the primary key with exact scope and state predicates.

        Args:
            scope: The exact scope the entity must belong to.
            entity_id: The entity ULID; the virtual ``user`` has no row.
            state: The state the entity must have, ``active`` unless stated.

        Returns:
            ``object_id``, ``scope_kind``, ``scope_id``, ``entity_type``, ``state``
            and ``commit_seq``, or None when the entity is absent, belongs to
            another scope or has another state.

        Raises:
            QuoteMemError: For an invalid scope, identity or state, or a malformed row.
        """
        scope = ScopeV1.model_validate(scope.model_dump(mode="json"))
        try:
            identifier = _ULID.validate_python(entity_id, strict=True)
            wanted = _ENTITY_STATE.validate_python(state, strict=True)
        except ValidationError:
            raise QuoteMemError("invalid_request", "Invalid indexed entity or state") from None

        def statement(table: Table) -> Select[Any]:
            return select(*(table.c[name] for name in _EntityHeader.model_fields)).where(
                table.c.object_id == identifier,
                table.c.scope_kind == scope.scope_kind,
                table.c.scope_id == scope.scope_id,
                table.c.state == wanted,
            ).limit(2)

        rows = self._select("entity", statement, complete=False)
        if not rows:
            return None
        try:
            value = _EntityHeader.model_validate(rows[0])
            if len(rows) != 1 or value.object_id != identifier:
                raise ValueError("Entity header changed its exact locator")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored entity header") from error
        return value.model_dump(mode="json")

    def evidence_eligibility_header(self, object_id: str) -> dict[str, Any] | None:
        """Read fixed-key source state and TTL before authorizing any content hydration."""
        identifier = self._run_id(object_id)

        def statement(table: Table) -> Select[Any]:
            return select(*self._columns(
                "evidence", table, _EvidenceEligibilityHeader.model_fields,
            )).where(table.c.object_id == identifier).limit(1)

        rows = self._select("evidence", statement, complete=False)
        if not rows:
            return None
        try:
            value = _EvidenceEligibilityHeader.model_validate(rows[0])
            if len(rows) != 1 or value.object_id != identifier:
                raise ValueError("Evidence eligibility header changed its exact locator")
        except (ValidationError, ValueError) as error:
            raise QuoteMemError(
                "schema_invalid", "Invalid stored Evidence eligibility header",
            ) from error
        return value.model_dump(mode="json")

    def scope_headers(
        self, scope: ScopeV1, *, high_watermark: int | None = None,
        after: str | None = None, limit: int = MAX_PAGE_SIZE,
    ) -> tuple[FinalizeSourceHeaderV1, ...]:
        """Page the fixed source headers of a scope's Evidence of every state.

        Args:
            scope: The exact scope whose Evidence is paged.
            high_watermark: Only rows ingested at or before this commit, or all.
            after: Exclusive last object_id of the previous page.
            limit: Inclusive page bound from 1 through 512.

        Returns:
            The headers in ascending object_id order, without text or vectors.
            The page is provable by the scope's Evidence membership, as an
            ``EvidenceRows`` page is.

        Notes:
            The reception census reads every Evidence row of its exact scope,
            whatever its state or receipt. Discovering each page and then
            reading each member's header with a point query of its own cost one
            statement per row: three census passes of 564 parts issued 1,692 of
            them in one Add of a long replay. One statement returns the same
            rows in the same order. Neither content, liveness nor source
            eligibility is returned or granted.

        Raises:
            QuoteMemError: Invalid request or malformed/substituted stored header.
        """
        from quotemem.core.work import FinalizeSourceHeaderV1

        self._check_page(after, limit, _ULID)
        query = ScopeV1.model_validate(scope.model_dump(mode="json"))

        def statement(table: Table) -> Select[Any]:
            selected = select(*self._columns(
                "evidence", table, FinalizeSourceHeaderV1.model_fields,
            )).where(table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id)
            if high_watermark is not None:
                selected = selected.where(table.c.ingested_commit_seq <= high_watermark)
            if after is not None:
                selected = selected.where(table.c.object_id > after)
            return selected.order_by(table.c.object_id).limit(limit)

        rows = self._select("evidence", statement, complete=False, membership=(
            membership_family("evidence"),
            membership_key("evidence", f"{query.scope_kind}:{query.scope_id}"),
        ))
        try:
            members = tuple(_EvidenceReferenceHeader.model_validate(
                {name: row[name] for name in _EvidenceReferenceHeader.model_fields},
            ) for row in _in_order(rows, after, _ULID))
            if len(members) > limit or any(
                (value.scope_kind, value.scope_id) != (query.scope_kind, query.scope_id)
                for value in members
            ):
                raise ValueError("Finalize membership changed its exact page")
        except (KeyError, ValidationError, ValueError) as error:
            raise QuoteMemError("schema_invalid", "Invalid stored finalize membership") from error
        try:
            values = tuple(FinalizeSourceHeaderV1.model_validate(row) for row in rows)
        except ValidationError as error:
            raise QuoteMemError("schema_invalid",
                                "Invalid stored finalize source header") from error
        if high_watermark is not None and any(
            value.ingested_commit_seq > high_watermark for value in values
        ):
            raise QuoteMemError("schema_invalid", "Invalid stored scope source metadata")
        return values

    def source_headers(
        self, object_ids: Sequence[str],
    ) -> dict[str, FinalizeSourceHeaderV1 | None]:
        """Read the fixed source headers of several Evidence rows, 32 per statement.

        Args:
            object_ids: Evidence locators, of any scope and state.

        Returns:
            Each distinct locator's header as ``scope_headers`` returns it, or
            None for an absent row. No scope is implied: the caller compares
            each header's scope with the set it maintains.

        Raises:
            QuoteMemError: For an invalid locator or a malformed stored header.
        """
        from quotemem.core.work import FinalizeSourceHeaderV1

        identifiers = list(dict.fromkeys(self._run_id(value) for value in object_ids))
        result: dict[str, FinalizeSourceHeaderV1 | None] = dict.fromkeys(identifiers)
        for offset in range(0, len(identifiers), MAX_IN_VALUES):
            chunk = identifiers[offset:offset + MAX_IN_VALUES]

            def statement(table: Table, chunk: list[str] = chunk) -> Select[Any]:
                return select(*self._columns(
                    "evidence", table, FinalizeSourceHeaderV1.model_fields,
                )).where(table.c.object_id.in_(chunk))

            try:
                for row in self._select("evidence", statement, complete=False, membership=()):
                    value = FinalizeSourceHeaderV1.model_validate(row)
                    if value.object_id not in chunk or result[value.object_id] is not None:
                        raise ValueError("Evidence headers changed their exact locators")
                    result[value.object_id] = value
            except (ValidationError, ValueError) as error:
                raise QuoteMemError("schema_invalid",
                                    "Invalid stored finalize source header") from error
        return result

    @staticmethod
    def _check_page[T: str](after: str | None, limit: int, adapter: TypeAdapter[T]) -> None:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request",
                                "Indexed page size is outside its resource bound")
        try:
            if after is not None:
                adapter.validate_python(after, strict=True)
        except ValidationError:
            raise QuoteMemError("invalid_request", "Indexed page cursor is invalid") from None

    def active_session_tail(
        self,
        scope_kind: ScopeKind,
        scope_id: str,
        session_id: str,
        *,
        now_ms: int,
        byte_budget: int = 512,
    ) -> list[dict[str, Any]]:
        """Read the original rows covering the active session's newest text suffix.

        Args:
            scope_kind (ScopeKind): Uses the exact scope kinds documented on EvidenceRows.
            scope_id (str): Canonical sc_ scope identity.
            session_id (str): Original external session identity, matched exactly.
            now_ms (int): Nonnegative trusted time in epoch milliseconds; expired
                rows (expires_at <= now_ms) and non-active rows are excluded.
            byte_budget (int): UTF-8 suffix budget from 1 through 512 bytes.

        Returns:
            list[dict[str, Any]]: Complete decoded Evidence in chronological
                (ingested_commit_seq, ordinal, part_no, object_id) order. The
                newest rows cover at least byte_budget bytes when available.
                The oldest boundary row remains complete, preserving byte offsets
                for the caller's scanner; fewer than byte_budget bytes may remain.

        Raises:
            QuoteMemError: If scope, session, time, budget, routing, or active text is invalid.
            RuntimeError: If the workspace or its backend is closed.

        Notes:
            At most byte_budget rows are fetched with SQL LIMIT, since each active
            Evidence must have nonempty text. This is a bounded page, not a retained
            snapshot. Callers must recheck identity before writing or using a tail.
            Pending and indexed routes are both included; text is never rewritten.
        """
        query = self._scope_query(scope_kind, scope_id, session_id)
        if type(now_ms) is not int or now_ms < 0:
            raise QuoteMemError("invalid_request",
                                "Session tail time must be nonnegative milliseconds")
        if type(byte_budget) is not int or not 1 <= byte_budget <= 512:
            raise QuoteMemError("invalid_request",
                                "Session tail byte budget must be between 1 and 512")

        def statement(table: Table) -> Select[Any]:
            # The tail feeds prior-context spans (identity, text, byte range);
            # the embedding vector is never read from it, so the projection
            # leaves the vector column in storage instead of decoding it for
            # every Add (375 MB of vectors in six minutes).
            return (
                select(*self._columns("evidence", table, _SESSION_TAIL_COLUMNS))
                .where(
                    table.c.scope_kind == query.scope_kind,
                    table.c.scope_id == query.scope_id,
                    table.c.session_id == query.session_id,
                    table.c.state == "active",
                    or_(table.c.expires_at.is_(None), table.c.expires_at > now_ms),
                )
                .order_by(
                    table.c.ingested_commit_seq.desc(),
                    table.c.ordinal.desc(),
                    table.c.part_no.desc(),
                    table.c.object_id.desc(),
                )
                .limit(byte_budget)
            )

        rows = self._select("evidence", statement, complete=False)
        total = 0
        selected: list[dict[str, Any]] = []
        for row in rows:
            text = row["text"]
            if not isinstance(text, str) or not text:
                raise QuoteMemError("parity_mismatch",
                                    "Active session Evidence has no original text")
            selected.append(row)
            total += len(text.encode("utf-8"))
            if total >= byte_budget:
                break
        return list(reversed(selected))

    def history_tombstones(self, scope: ScopeV1) -> list[dict[str, Any]]:
        """Read sealed statements and source links for a chat's history check.

        The outgoing request needs no embedding. Keep the digest beside
        each statement so the regular row reader authenticates it.
        """
        def statement(table: Table) -> Select[Any]:
            return select(
                table.c.object_id, table.c.scope_id, table.c.statement, table.c.statement_digest,
                table.c.source_evidence_ids, table.c.forget_run_id,
            ).where(table.c.scope_kind == scope.scope_kind, table.c.scope_id == scope.scope_id,
                    table.c.tombstone_seq > 0)

        return list(_walk(partial(self._select, "tombstone", complete=False), statement, _ULID))

    def tombstone_count(self, scope_kind: ScopeKind, scope_id: str, *, limit: int) -> int:
        """Count one scope's tombstones up to ``limit``, reading their ids only.

        Args:
            scope_kind (ScopeKind): The exact scope kind.
            scope_id (str): Canonical sc_ scope identity.
            limit (int): The count's bound, from 1 through MAX_PAGE_SIZE (512).

        Returns:
            int: How many tombstone rows the scope has, at most ``limit``. No statement,
                digest or vector column is read.

        Raises:
            QuoteMemError: If the scope or the bound is invalid.
            RuntimeError: If the workspace or its backend is closed.
        """
        query = self._scope_query(scope_kind, scope_id)
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request", "Tombstone count bound is invalid")

        def statement(table: Table) -> Select[Any]:
            return select(table.c.object_id).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
            ).limit(limit)

        return len(self._select("tombstone", statement, complete=False))

    def session_request_rows(
        self, scope_kind: ScopeKind, scope_id: str, session_id: str, *, now_ms: int,
        max_parts: int = 64,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Read every part of a session's newest stored request, and its latest source time.

        Args:
            scope_kind (ScopeKind): The exact scope kind.
            scope_id (str): Canonical sc_ scope identity.
            session_id (str): Original external session identity, matched exactly.
            now_ms (int): Nonnegative trusted time in epoch milliseconds.
            max_parts (int): Parts read, from 1 through 511; one more is read so a caller
                sees a request past it.

        Returns:
            tuple[list[dict[str, Any]], int | None]: The parts, in any state, of the request
                whose part was stored last, by (ingested_commit_seq, ordinal, part_no), in
                (ordinal, part_no) order, at most ``max_parts`` + 1, with the columns of
                `_SESSION_REQUEST_COLUMNS` (no vector); and the latest
                ``source_observed_at`` of the session's active parts. ([], None) for a
                session with no stored part.

        Raises:
            QuoteMemError: If scope, session, time or bound is invalid.
            RuntimeError: If the workspace or its backend is closed.
        """
        query = self._scope_query(scope_kind, scope_id, session_id)
        if type(now_ms) is not int or now_ms < 0:
            raise QuoteMemError("invalid_request", "Session read time must be nonnegative")
        if type(max_parts) is not int or not 1 <= max_parts < MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request", "Session request part bound is invalid")

        def newest(table: Table) -> Select[Any]:
            return select(table.c.request_id).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.session_id == query.session_id,
            ).order_by(
                table.c.ingested_commit_seq.desc(), table.c.ordinal.desc(),
                table.c.part_no.desc(), table.c.object_id.desc(),
            ).limit(1)

        found = self._select("evidence", newest, complete=False)
        if not found:
            return [], None
        request_id = found[0]["request_id"]

        def parts(table: Table) -> Select[Any]:
            return select(*self._columns("evidence", table, _SESSION_REQUEST_COLUMNS)).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.session_id == query.session_id, table.c.request_id == request_id,
            ).order_by(table.c.ordinal, table.c.part_no, table.c.object_id).limit(max_parts + 1)

        def latest(table: Table) -> Select[Any]:
            return select(table.c.source_observed_at).where(
                table.c.scope_kind == query.scope_kind, table.c.scope_id == query.scope_id,
                table.c.session_id == query.session_id, table.c.state == "active",
                table.c.source_observed_at.is_not(None),
                or_(table.c.expires_at.is_(None), table.c.expires_at > now_ms),
            ).order_by(table.c.source_observed_at.desc()).limit(1)

        rows = self._select("evidence", parts, complete=False)
        times = self._select("evidence", latest, complete=False)
        return rows, (times[0]["source_observed_at"] if times else None)

    @staticmethod
    def _scope_query(
        scope_kind: ScopeKind, scope_id: str, session_id: str | None = None
    ) -> EvidenceRows:
        try:
            return EvidenceRows(scope_kind=scope_kind, scope_id=scope_id, session_id=session_id)
        except ValidationError as error:
            raise QuoteMemError("invalid_request", "Invalid indexed scope or session") from error

    def _normalized(self, kind: str) -> bool:
        """Inspect bound declarations only; registration is checked inside _select."""
        from quotemem.store.normalization import LOGICAL_IMAGE_KINDS, NORMALIZED_SCHEMA_SPECS

        if kind not in LOGICAL_IMAGE_KINDS:
            return False
        entity: Any = self._entities.get(kind)
        if entity is None:
            raise QuoteMemError("schema_mismatch", "Indexed Entity is not registered")
        fields = set(entity.schema().fields)
        if fields == {"object_id", *NORMALIZED_SCHEMA_SPECS[kind].fields}:
            return True
        raise QuoteMemError("schema_mismatch", "Indexed Entity has an unsupported physical layout")

    def _tenant(self) -> str:
        if self._tenant_id is None:
            raise QuoteMemError("authority_unavailable",
                                "Normalized reads require workspace tenant")
        return self._tenant_id

    def _column(self, kind: str, table: Table, name: str) -> Any:
        """Resolve only the removed header scalars from their declared authorities."""
        if name in table.c:
            return table.c[name]
        if not self._normalized(kind):
            raise QuoteMemError("schema_mismatch", "Indexed header column is absent")
        if name == "tenant_id" and kind in {"evidence", "artifact", "recall"}:
            return literal(self._tenant()).label(name)
        if name == "byte_end" and kind == "evidence":
            return (
                table.c.byte_start + func.length(sql_cast(table.c.text, LargeBinary))
            ).label(name)
        raise QuoteMemError("schema_mismatch", "Indexed header has no declared scalar authority")

    def _columns(self, kind: str, table: Table, names: Collection[str]) -> list[Any]:
        columns = [self._column(kind, table, name) for name in names]
        if kind == "evidence" and "byte_end" in names and "byte_end" not in table.c:
            encoding = func.pragma_encoding().table_valued("encoding")
            columns.append(select(encoding.c.encoding).scalar_subquery().label("_aml_encoding"))
        return columns

    def _recall_statement(
        self, table: Table, query: LabeledRecallRows | RecallChildren,
        after: str | None, limit: int,
    ) -> Select[Any]:
        """Select interaction authority in the same bounded statement as the child."""
        parent = table.alias("recall_parent")
        selected = select(
            *table.c, *(column.label("_parent__" + column.name) for column in parent.c),
        ).select_from(table.outerjoin(parent, table.c.parent_recall_id == parent.c.object_id))
        if isinstance(query, RecallChildren):
            selected = selected.where(table.c.parent_recall_id == query.parent_recall_id)
        else:
            invalid = or_(
                parent.c.object_id.is_(None), parent.c.record_class == "interaction",
                parent.c.scope_kind.is_(None), parent.c.scope_id.is_(None),
                parent.c.environment.is_(None),
            )
            selected = selected.where(
                table.c.record_class == "interaction",
                or_(invalid, and_(
                    parent.c.scope_kind == query.scope_kind,
                    parent.c.scope_id == query.scope_id,
                    parent.c.environment != "benchmark",
                    table.c.interaction.in_(("used", "feedback")),
                )),
            )
        if after is not None:
            selected = selected.where(table.c.object_id > after)
        return selected.order_by(table.c.object_id).limit(limit)

    def _restore_recall(self, row: dict[str, Any]) -> dict[str, Any]:
        from quotemem.store.domain import DOMAIN_ADAPTERS
        from quotemem.store.normalization import NORMALIZED_SCHEMA_SPECS
        from quotemem.store.normalized_row_codec import restore_row_image

        fields = {"object_id", *NORMALIZED_SCHEMA_SPECS["recall"].fields}
        if set(row) != fields | {"_parent__" + field for field in fields}:
            raise QuoteMemError("schema_mismatch", "Recall join has an unexpected physical shape")
        physical = {field: row[field] for field in fields}
        parent = {field: row["_parent__" + field] for field in fields}
        if parent["object_id"] is None:
            raise QuoteMemError("reference_missing", "Recall interaction has no retained delivery")
        entity: Any = self._entities["recall"]
        decoded = self._workspace._row_codec.decode_schema_row(entity.schema(), parent)
        if decoded["record_class"] == "interaction":
            raise QuoteMemError("parity_mismatch",
                                "Recall interaction cannot own another interaction")
        authority = DOMAIN_ADAPTERS["recall"].validate_python(
            restore_row_image("recall", decoded, tenant_id=self._tenant()),
        )
        return restore_row_image(
            "recall", physical, tenant_id=self._tenant(), parent_recall=authority,
        )

    def _read(
        self, query: IndexedQuery, *, after: str | None, limit: int, latest: bool,
        membership: tuple[tuple[str, str], ...] | None = None,
    ) -> list[dict[str, Any]]:
        kind = _QUERY_KINDS.get(type(query))
        if kind is None:
            raise QuoteMemError("unsupported_variant", "Indexed query type is not declared")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise QuoteMemError("invalid_request",
                                "Indexed page size is outside its resource bound")
        cursor = _ROW_IDS.get(kind, _ULID)
        try:
            # Revalidate model_copy/construct inputs at the actual storage boundary.
            query = type(query).model_validate(vars(query))
            if after is not None:
                cursor.validate_python(after, strict=True)
        except (ValidationError, ValueError) as error:
            raise QuoteMemError("invalid_request",
                                "Invalid indexed query or page cursor") from error

        if (self._forget_reads is not None and isinstance(query, MemoryTableRows)
                and not latest and query.model_dump(exclude_none=True).keys() == {
                    "scope_kind", "scope_id",
                }):
            page = self._forget_reads.items((query.scope_kind, query.scope_id), after, limit)
            if page is not None:
                return page

        normalized = isinstance(
            query, LabeledRecallRows | RecallChildren,
        ) and self._normalized(kind)
        if normalized:
            self._tenant()

        keyed: str | None = None
        if isinstance(query, TombstoneRows) and query.statement_digest is not None:
            # A tombstone stores its digest keyed, or plain as an earlier version wrote it.
            seal = registered_seal(self._workspace)
            if seal is None:
                raise QuoteMemError("service_unhealthy",
                                    "A tombstone digest is looked up only with the store's key")
            keyed = seal.forgotten_key(query.statement_digest)

        def statement(table: Table) -> Select[Any]:
            if normalized and isinstance(query, LabeledRecallRows | RecallChildren):
                return self._recall_statement(table, query, after, limit)
            return self._statement(table, query, after, limit, latest, keyed=keyed)

        if normalized and isinstance(query, LabeledRecallRows | RecallChildren):
            rows = [
                self._restore_recall(row)
                for row in self._select(kind, statement, complete=False)
            ]
            for row in rows:
                if isinstance(query, LabeledRecallRows) and (
                    (row["scope_kind"], row["scope_id"]) != (query.scope_kind, query.scope_id)
                ):
                    raise QuoteMemError("schema_invalid", "Normalized page changed its exact scope")
                if isinstance(query, RecallChildren) and (
                    row["parent_recall_id"] != query.parent_recall_id
                ):
                    raise QuoteMemError("schema_invalid", "Normalized page changed its delivery")
                if isinstance(query, LabeledRecallRows) and (
                    row["record_class"] != "interaction"
                    or row["interaction"] not in {"used", "feedback"}
                    or row["environment"] == "benchmark"
                ):
                    raise QuoteMemError("schema_invalid",
                                        "Normalized page changed its label selection")
            if len(rows) > limit:
                raise QuoteMemError("schema_invalid", "Normalized page changed its exact bounds")
            return _in_order(rows, after, cursor)
        if membership is None:
            membership = _query_membership(query)
        if self._forget_reads is not None and not latest and isinstance(
                query, RevisionRows | RevisionLinks | LinkTargetRows | EntityNameRows):
            return self._forget_reads.page(
                kind, (type(query).__name__, *vars(query).values(), after, limit),
                lambda: _in_order(self._select(kind, statement, membership=membership),
                                  after, cursor))
        rows = self._select(kind, statement, membership=membership)
        return rows if latest else _in_order(rows, after, cursor)

    @attribute_cost("storage.indexed_read")
    def _select(
        self, kind: str, statement: Callable[[Table], Select[Any]], *, complete: bool = True,
        membership: tuple[tuple[str, str], ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Run one statement; ``membership`` names the set it enumerates, if provable.

        Active read records receive that set's membership keys and every row
        returned. Without them a scan cannot be proven by row keys, so it makes
        every active record unprovable.
        """
        if membership is None:
            note_unprovable_read()
        rows = self._selected(kind, statement, complete=complete)
        if membership is not None:
            note_reads((MEMBERSHIP_ANY, *membership,
                        *((kind, str(row["object_id"])) for row in rows)))
        return rows

    def _selected(
        self, kind: str, statement: Callable[[Table], Select[Any]], *, complete: bool = True,
        physical: bool = False,
    ) -> list[dict[str, Any]]:
        workspace = self._workspace
        with workspace._lock.read():
            workspace._need_live()
            entity: Any = self._entities.get(kind)
            if entity is None:
                raise QuoteMemError("schema_mismatch", "Indexed Entity is not registered")
            schema = entity.schema()
            registered = workspace.entities.get(schema.entity_id)
            plan = workspace.storage_plans.get(schema.entity_id)
            if (
                registered is not entity
                or plan is None
                or any(
                    binding.backend != "main"
                    or binding.strategy not in {"inline", "json", "vector"}
                    for binding in plan.bindings
                )
            ):
                raise QuoteMemError("schema_mismatch",
                                    "Indexed reads require registered main routing")
            backend = workspace.backends.get("main")
            # The backend lock covers only the liveness check and the table and
            # database references this read needs, exactly as HeavenBase's own
            # read methods hold it; the statement executes on its own pooled
            # connection while other readers and the Writer proceed. Reads share
            # the workspace lock for the whole read, per HeavenBase's model.
            with backend._lock:
                backend._need_db()
                table = cast(Table, backend.tables[schema.entity_id])
                if set(table.c.keys()) != set(schema.fields):
                    raise QuoteMemError(
                        "schema_mismatch", "Indexed rows require inline physical columns"
                    )
                database = backend.db
                selected = statement(table)
            # The Evidence restorer reads its admission token now, before the
            # statement reads any row (``Writer._evidence_images``).
            evidence_image = (
                self._evidence_image()
                if complete and kind == "evidence" and self._evidence_image is not None
                else None
            )
            response = database.orm_execute(selected, readonly=True)
            try:
                if evidence_image is not None or physical:
                    # Only this reader owns the response. Its iterator returns fresh
                    # dictionaries, so avoid deepcopy of every vector coordinate.
                    response.cache()
                    raw = [row for row in response]
                else:
                    raw = response.to_dicts()
            finally:
                response.close()
            del response
            decoded: list[dict[str, Any]] = []
            with cost_span("storage.decode"):
                for row in raw:
                    if "_aml_authority_invalid" in row and row.pop("_aml_authority_invalid"):
                        raise QuoteMemError("reference_missing",
                                            "Normalized header lacks its authority")
                    if "_aml_encoding" in row and row.pop("_aml_encoding") != "UTF-8":
                        raise QuoteMemError("schema_mismatch",
                                            "Byte projection requires UTF-8 storage")
                    encoded = row.pop("_aml_snapshot", None)
                    stored = row.pop(_STORED_SNAPSHOT, None)
                    value = workspace._row_codec.decode_schema_row(schema, row)
                    if stored is not None:
                        value["snapshot"] = stored
                    if encoded is not None:
                        value["snapshot"] = from_json(encoded, cache_strings=False)
                    if kind in SEALED_KINDS and not physical:
                        value = open_row(lambda: registered_seal(workspace), kind, value)
                    if complete:
                        workspace._materializer.assert_query_row_schema(entity, value)
                        if self._normalized(kind):
                            from quotemem.store.normalized_row_codec import restore_row_image

                            tenant = self._tenant()
                            if kind == "artifact" and self._artifact_image is not None:
                                value = self._artifact_image(value)
                            elif evidence_image is not None:
                                value = evidence_image(value)
                            else:
                                value = restore_row_image(kind, value, tenant_id=tenant)
                    decoded.append(value)
                    cost_count("storage.rows_decoded")
            return decoded

    @staticmethod
    def _statement(
        table: Table, query: IndexedQuery, after: str | None, limit: int, latest: bool,
        *, keyed: str | None = None,
    ) -> Select[Any]:
        statement = select(table)
        fields = query.model_dump()
        if isinstance(query, RunFamilies):
            # The families are one IN-list; the kind is compared like any other field.
            del fields["idempotency_keys"]
            statement = statement.where(table.c.idempotency_key.in_(query.idempotency_keys))
        if isinstance(query, NamedCandidates):
            del fields["names"]
            statement = statement.where(
                table.c.memory_id.in_(query.names) | table.c.revision_id.in_(query.names))
        for field, value in fields.items():
            if value is None or field in {"kinds", "target_ids", "high_watermark", "name_norms",
                                          *_LOWER_BOUNDS}:
                continue
            if field == "statement_digest" and keyed is not None:
                statement = statement.where(table.c[field].in_((keyed, value)))
                continue
            statement = statement.where(table.c[field] == value)
        for field, column in _LOWER_BOUNDS.items():
            bound = getattr(query, field, None)
            if bound is not None:
                statement = statement.where(table.c[column] > bound)
        if isinstance(query, EntityNameRows) and query.name_norms:
            statement = statement.where(table.c.name_norm.in_(query.name_norms))
        if isinstance(query, ScopedRunRows) and query.target_ids:
            statement = statement.where(table.c.target_id.in_(query.target_ids))
        if isinstance(query, ArtifactRows) and query.kinds:
            statement = statement.where(table.c.artifact_kind.in_(query.kinds))
        if isinstance(query, LabeledRecallRows):
            statement = statement.where(
                table.c.record_class == "interaction",
                table.c.interaction.in_(("used", "feedback")),
                table.c.environment != "benchmark",
            )
        if isinstance(query, RecallDeliveries):
            statement = statement.where(
                table.c.record_class.in_(("replayable_delivery", "minimal_ref_delivery")),
            )
        if isinstance(query, EvidenceRows) and query.high_watermark is not None:
            statement = statement.where(table.c.ingested_commit_seq <= query.high_watermark)
        if after is not None:
            statement = statement.where(table.c.object_id > after)
        ordering = table.c.run_generation.desc() if latest else table.c.object_id.asc()
        return statement.order_by(ordering).limit(limit)
