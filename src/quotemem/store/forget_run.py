"""The forget producer on the single Writer: admission, effects, final scan, receipts.

Phases, each a durable Writer transaction whose progress lives in
the scope's ``erasure:{scope}:{controller}`` fence value (``ErasureFenceV1``):

* ``prepare``: a bounded ``intent:…:forget:…`` Control bound to the exact head.
* ``admit``: (a) the global ``erasure_controller`` Run is written first, alone:
  a Control's ``updated_by_run_id`` must name a Run that already exists. One
  transaction then admits the scoped ``forget`` worker, consumes the intent and
  installs the fence with the frozen plan (the stating span set S, tombstone ids,
  entity candidates); both Controls name the controller as their writer. S is
  every span the forgotten versions cite, less the phrase a surviving readable
  naming memory of a version's primary entity quotes as its own support, less a
  bare name a neutral-type-only naming memory quotes, and less the "my" phrase a
  surviving memory quotes as its own subject (``plan_stating_spans``): the
  forget hides what states the forgotten fact, not the name or the referring phrase
  of an entity it was about. Sensitive keeper heads keep nothing; bare names keep
  nothing when any forgotten version is sensitive. The worker has
  no parent Run (a parent shares its child's exact scope, and the controller is
  global); its admission and the fence bind it to its controller. (b) the
  worker's first NL (natural-language) transaction writes the tombstones, each statement
  sealed under the store's key (``store.withheld_bytes``), reusing an existing
  ``(entity_id, statement_digest)`` row, advances ``tombstone_seq``/
  ``erase_epoch``/``scope_seq``/``commit_seq`` together and withholds the first
  spans of S (up to ``MAX_TX_ROWS``). The fence installed in (a) bars every reader
  and writer of the scope, so (a)+(b) is atomic to every observer; a crash between
  them leaves phase ``admitting`` and resume redoes (b) from the frozen plan.
* ``delete``: bounded batches inside the fence withhold the rest of S, requote
  every dependent failing ``p_ver`` after the fence's cursor
  (``choose_compensation(mode="forget_dependent")``, never erase; one it leaves unreadable keeps the
  readable parts of a group whose words carry it, its statement showing no word of S or of a
  forgotten statement and its keywords dropping any, ``trimmed_support``; every other readable
  survivor drops, in a keyword-only revision, each keyword carrying a word of what a forgotten
  statement says about its subject that its statement and readable quotes do not show,
  ``forgotten_keywords``), delete the
  ``supersedes``/``contradicts`` links other memories carry to the retention unit's
  memories, and expire the pending candidates left without a usable group
  (``evidence_invalidated``) in id order after their own cursor. Then one
  transaction deletes the unit's own rows (the memory with its revisions, their
  links, its names and candidates, and every memory correcting its history),
  erases the extraction entities left without an anchor (a participant only with
  its last source) and freezes into the fence the retention records of the
  deleted positions and the Search deliveries that returned a deleted memory or an
  Evidence row of S. Later batches delete those Artifacts, Controls and
  deliveries. Every batch rereads its rows. ``admit`` refuses, before any
  write, a unit whose own rows cannot fit that transaction or whose records
  exceed the fence's bounds: its fence could never finish.
* ``scan``: six checks over durable storage and the read view (one of them reruns the
  dependent and entity choices, which must find nothing left to do); the keyed
  scan digest is bound into the fence, then into ``ForgetReceiptV3``.
* ``scrub``: bounded batches, in id order, fill every withheld byte of the Evidence
  parts of S (``core.scrub.scrub_text``) and seal the original bytes under the
  store's key (``store.withheld_bytes``), so those rows keep no withheld word in
  plain text; the forget code reads them back sealed. Then bounded batches store
  sealed every earlier version of each memory the forget wrote a version of or
  reworded (``store.sealed_rows``); every reader reads them opened.
* ``release``: receipts written and verified, ``privacy_quiescence``, the fence
  removed and both Runs succeed.

A forget of sentences (`ForgetOwner.prepare_spans`) runs the same phases
without a memory: S is the selected sentences less what a surviving memory keeps of them (the
keeper paths of ``plan_stating_spans``, the sentences cited by the seed's statement), D
holds only the present wordings of the memories it rewords (``_wording_versions``), its one
other tombstone is the seed the intent froze (the user's words of the fact and their
vector, the user's state), ``delete`` withholds S, compensates the dependents
citing it, expires the candidates it leaves without a usable
group and deletes the deliveries that returned its Evidence; the scan has no memory to prove gone.

A complete forget (``explicit-request-v2``, the ``agent`` Add mode) differs in two ways:

* its clause keeper cuts a quote in any script at its clauses (``clause_spans``,
  ``any_script``), so a Chinese or mixed sentence stating the forgotten fact and another
  memory's keeps that memory's clause readable; the trim does the same
  (``trimmed_support``), as the fence records (``ErasureFenceV1.any_script``);
* a memory that bundles the fact asked with an unrelated one is forgotten under the user's
  words (``ForgetOwner.prepare``'s ``seed``): that one tombstone stands for
  the head's statement, so a later Add may teach the unrelated fact again; the memory's
  earlier statements and its chain's keep their own tombstones.

An intent that expires unconfirmed keeps only its binding (``expire_intents``, and the
admission that meets it): the seed, the user's words and their vector, is dropped.

``resume`` continues from the fence phase without redoing a committed write;
boot step 13 calls ``recover_forgets``, which first adopts the fence's Runs under
the new Writer epoch.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal, cast

from pydantic import ValidationError

from quotemem.core.artifacts import ManifestV1
from quotemem.core.controls import (
    MAX_FORGET_SHADOW_TERMS,
    MAX_SHADOW_TOPIC_TERMS,
    ActiveEmbeddingSpaceV1,
    CancelledFinalizeLeaseV1,
    ControlRowV1,
    EvidenceHoldV1,
    ForgetShadowV1,
)
from quotemem.core.entities import (
    USER,
    LinkType,
    MemorySnapshotV2,
    QuoteSpanV1,
    RevisionReason,
    given_naming,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import forgets_completely
from quotemem.core.failure_reason import failure_reason
from quotemem.core.forget import (
    MAX_FORGET_SOURCES,
    MAX_FORGET_TOMBSTONES,
    ForgetCountsV1,
    ForgetInternalRetentionV1,
    ForgetPrepareReceiptV3,
    ForgetReceiptV3,
    ForgetWithheldSourceV1,
)
from quotemem.core.forget_consent import (
    PART_VERSIONS,
    PART_WHOLE,
    VOTE_NOT_ASKED,
    ConsentV1,
    ItemRef,
)
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute,
    attribute_reworded,
    breed_remainder,
    detail_question,
    detail_request,
    detail_values,
    detail_words,
    existence_leads,
    names_only,
)
from quotemem.core.forget_forms import FormIndexV1
from quotemem.core.forget_match import TIES, asks_name, naming_tie, other_subject
from quotemem.core.forget_parts import KeepObligation, advance_retained, current_parts
from quotemem.core.forget_protocol import verify_forget_receipt_pair
from quotemem.core.forget_receipts import ErasureReceiptResultIndexV1, ForgetChangedV1
from quotemem.core.forget_remainder import FORGET_REASONS, remainder_text, stored_remainder
from quotemem.core.forget_reword import (
    MAX_REWORDINGS,
    Projection,
    code_forms,
    contrasted_values,
    forgotten_values,
    han_forms,
    kin_word,
    kind_of,
    left_out,
    member_removed,
    name_kinds,
    named_part,
    quoted_projections,
    replaced_values,
    reworded_statement,
    shows,
    tie_descriptions,
    value_pattern,
)
from quotemem.core.forget_state import (
    CONVERSATION_PURPOSE,
    INTENT_TTL_MS,
    MAX_FORGET_ARTIFACTS,
    MAX_FORGET_CHAIN,
    MAX_FORGET_CONTROLS,
    MAX_FORGET_ENTITIES,
    MAX_FORGET_RECALLS,
    MAX_FORGET_SPANS,
    MAX_RESTATING_SPANS,
    ErasureFenceV1,
    ErasurePhase,
    ForgetIntentV1,
    ForgetRewordV1,
    ForgetSeedV1,
)
from quotemem.core.forgotten_names import gives, occurrences, tie_of
from quotemem.core.identity import ContentBindingDigest, canonical_json, new_ulid
from quotemem.core.inference import DEFAULT_PROVIDER_TIMEOUT_MS, default_retry_policy
from quotemem.core.judge_records import (
    JudgeCallManifestV1,
    JudgeResultIndexV8,
    JudgmentRunInputV1,
    judgment_targets,
)
from quotemem.core.privacy import (
    TrimmedSupport,
    choose_compensation,
    english,
    fact_terms,
    kept_beside,
    naming_value,
    reached,
    shown_terms,
    support_words,
    trimmed_support,
)
from quotemem.core.proposal import ProposalV2
from quotemem.core.query import ScopeV1
from quotemem.core.readability import WITHHELD_MARKER, ByteRange, EvidenceHeader, Readability
from quotemem.core.recall_agent import SHADOW_PURPOSE, ForgetShadowTerms, shadow_terms
from quotemem.core.retained_policy import read_released_extraction_config
from quotemem.core.sensitivity_rules import classify
from quotemem.core.snapshot_memo import decoded_snapshot
from quotemem.core.statement import (
    MAX_KEYWORDS,
    MAX_SUPPORT_GROUPS,
    MAX_TOMBSTONE_SOURCES,
    MAX_WITHHELD_SPANS,
    canonical_statement,
    name_norm,
    own_token,
    statement_digest,
    token_contained,
)
from quotemem.forget.guard import bound_spans
from quotemem.forget.remainders import shared_role_terms
from quotemem.forget.request_record import ConsentRefused, ForgetRequestV1
from quotemem.forget.request_record import allowed as allowed_change
from quotemem.forget.seams import Carried
from quotemem.forget.substitute import deletes_span
from quotemem.forget.units import Footprint, subtract_spans
from quotemem.ingestion.authorization import check_add_grant
from quotemem.ingestion.forget_requests import is_request
from quotemem.providers.auth import PrincipalGrant
from quotemem.providers.contracts import EmbeddingProvider, EmbeddingRequest
from quotemem.service.forget_hooks import (
    HOOKS,
    ApplyEffects,
    Refusal,
    SpanRef,
    applied,
    facts_of,
    in_apply,
    running,
)
from quotemem.store.add_outcome import request_key
from quotemem.store.add_review import late_reviews, offer_late
from quotemem.store.consent import PlanExceeds, changed
from quotemem.store.domain import EntityNameRowV1, MemoryRow, RevisionRowV2, TombstoneRowV1
from quotemem.store.entity_ops import (
    Row,
    TxnRows,
    ended_by,
    erase_unanchored_entities,
    rekey,
    requote_on,
    reworded_view,
)
from quotemem.store.erasure_gate import (
    FORGET_WAIT_SECONDS,
    QUEUE_WAIT_SECONDS,
    background,
    check_request_end,
    gate_for,
    note_admitted,
    on_event_loop,
    one_operation,
    patient_deadline,
    user_request,
    wait_deadline,
)
from quotemem.store.failures import is_runtime_failure
from quotemem.store.forget_admission import (
    EMBED_FAILURES,
    CorrectionEdge,
    ForgetVersionSelection,
    ForgottenCitation,
    KeeperGroup,
    asks_colour,
    bare_name_spans,
    carried_words,
    correction_chain,
    event_participant,
    forbidden_words,
    forgotten_keywords,
    mentions,
    named_by_type,
    names_another,
    names_replaced,
    naming_parts,
    plan_earlier_wordings,
    plan_forget_admission,
    plan_stating,
    possession_entailed,
    predicate_words,
    replaced_parts,
    restated_by_vector,
    said_terms,
    states_value,
    value_phrases,
)
from quotemem.store.forget_final_scan import privacy_quiescence
from quotemem.store.forget_guard import (
    checked_edit,
    crosses_quote,
    grounded,
    identity_support,
    projected_edit,
    referent_support,
    role_support,
    selected_names,
    shared_words,
    surface,
)
from quotemem.store.forget_request import (
    ForgetRequests,
    admitted,
    agreed_spans,
    carried,
    renewed,
    still_shown,
    verify,
)
from quotemem.store.forget_values import (
    MAX_VALUES,
    freeze_gates,
    sealed_values,
    thaw_gates,
    values_key,
)
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    EntityNameRows,
    LinkTargetRows,
    MemoryTableRows,
    RecallDeliveries,
    RevisionRows,
    ScopedRunRows,
    TombstoneRows,
)
from quotemem.store.judge_records import LOCATOR_PURPOSE
from quotemem.store.memory_commit import (
    GroupsOf,
    expire_unusable,
    proposal_groups,
    readability,
    withheld_row,
    withhold_spans,
)
from quotemem.store.privacy_compensation import (
    participant_has_source,
    unsealed_earlier_versions,
)
from quotemem.store.read_model import StoreReadModel
from quotemem.store.readable_effect import EntryKind, ReadableRows, StoredRows, remaining, returns
from quotemem.store.records_scrub import nudge as records_nudge
from quotemem.store.records_scrub import pending_rows
from quotemem.store.scope_heads import Postings, remember, retrieve
from quotemem.store.withheld_bytes import (
    filled_row,
    merged_ranges,
    opened_tombstone,
    opened_tombstones,
    original_row,
    sealed_tombstone,
)
from quotemem.store.writer import MAX_TX_ROWS, RowWrite, Writer, WriteTicket

FORGET_RECEIPT_KINDS = frozenset({
    "receipt:forget_prepare", "receipt:forget_final", "result_index:erasure_receipt",
})
"""The only artifacts the erasure controller writes."""
_CLAUSE_MARKS = re.compile(r"[,;，；、。！？!?\n]|\.(?=\s|$)")
"""Where a replacer's quote is cut into clauses (``ForgetOwner._mentioning``)."""
_HAN_RUNS: Final = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
"""A run of Han characters."""
_SPAN_BATCH = 256
MAX_REMAINDERS: Final = 64
"""The most Evidence parts one forget embeds the readable rest of (``ForgetOwner._prefill``);
a later forget embeds those left."""
type PrefilledValues = tuple[str, list[list[float]], FormIndexV1 | None]
type FormLookup = Callable[[Mapping[str, str]], dict[str, FormIndexV1]]
type RemainderEmbedder = Callable[[Sequence[str]], tuple[str, list[tuple[float, ...]]]]
"""Embeds readable texts in the workspace's space: that space and one vector per text."""
"""Spans withheld per ``admit`` or ``delete`` transaction; each touches at most this many
Evidence rows."""
_CASCADE_LIMIT = 64
"""Historical correcting memories one forget may cascade to before refusing."""
_PLAN_ROUNDS: Final = 4
"""Times a preview reads its plans again without the memories they left unreadable
(``ForgetOwner.preview_plan``): each round only adds losses, so a few reach what the forgets,
run one after another, leave."""
_DEPENDENT_BATCH = 64
"""Dependent memories compensated per ``delete`` transaction."""
_LINK_BATCH = 512
"""Links other memories carry to the retention unit's memories, deleted per ``delete``
transaction."""
_EXPIRY_BATCH = 512
"""Pending candidates expired per ``delete`` transaction."""
_UNIT_OVERHEAD = 3
"""RowOps the unit's ``delete`` transaction adds besides its rows: the fence, ``commit_seq`` and
``scope_seq``."""
_PURGE_BATCH = 256
"""Retention-unit Artifacts and Controls deleted per ``delete`` transaction."""
_COHORT_BATCH = 256
"""Children ended, or candidates deleted, per cancelled-cohort ``delete`` transaction."""
_ENDED = frozenset({"succeeded", "failed"})
"""Run statuses a cancelled cohort leaves as they are."""


class _Residual(QuoteMemError):
    """The final scan's refusal: its own scope's content, not the runtime."""


def _forget_alone(error: Exception) -> bool:
    """Whether a failure is one forget's own: the runtime is sound (``is_runtime_failure``)
    and the Writer still owns the store."""
    return isinstance(error, _Residual) or not (is_runtime_failure(error) or (
        isinstance(error, QuoteMemError) and error.code == "lease_lost"))


_TRANSIENT_CODES: Final = frozenset({
    "provider_unavailable", "authorization_unavailable", "authorization_expired",
    "index_rebuilding", "delivery_busy", "erasure_in_progress", "finalize_pending",
    "extraction_busy",
})
"""The refusals a later attempt of a running forget outlives: provider, authorization, index
and queue states. Never a bound (``budget_exceeded``: a batch over a size bound is the same
batch at every resume) or a changed selection (``reception_stale``), which the forget routes
answer as final."""


def _transient(error: Exception) -> bool:
    """Whether a refusal is one a later attempt may outlive (`_TRANSIENT_CODES`): a forget
    never gives up trimming its dependents for it (``ForgetOwner._delete``)."""
    return isinstance(error, QuoteMemError) and error.code in _TRANSIENT_CODES


def _cancelled_post_image(run: Mapping[str, Any], now: int) -> dict[str, Any]:
    """A cancelled cohort Run's post-image: failed ``erase_fenced``."""
    return dict(run, status="failed", failure_code="erase_fenced", updated_at=now,
                finished_at=now)


def owns_erasure_fence(run: Mapping[str, Any], control: Mapping[str, Any]) -> bool:
    """Whether ``run`` is the controller or worker the scope's erasure fence names."""
    raw: object = control.get("value")
    if not isinstance(raw, Mapping):
        return False
    fence = cast(Mapping[str, Any], raw)
    if fence.get("schema_version") != 1:
        return False
    return run.get("object_id") in {fence.get("controller_run_id"), fence.get("worker_run_id")}


def fence_erase_epoch(control: Mapping[str, Any]) -> int:
    """The ``erase_epoch`` the fence owner writes at: pre-bump before ``admit`` commits, then +1."""
    fence = ErasureFenceV1.model_validate(control["value"])
    return fence.erase_epoch if fence.phase == "admitting" else fence.erase_epoch + 1


def check_controller_artifact(
    writer: Writer, ticket: WriteTicket, kind: str, security_level: str, source: object,
) -> None:
    """The receipt write proof: only the fence's controller, only after the scan.

    The controller writes exactly its receipt pair and their selection, at
    ``restricted``, while its ``erasure`` fence is in the ``scrubbed`` phase; a
    final receipt must carry the fence's bound ``final_scan_digest``.

    Raises:
        QuoteMemError: ``invalid_write_mode`` for another kind, level, phase, scan
            digest, or a controller whose fence is gone.
    """
    receipt = isinstance(
        source, ForgetPrepareReceiptV3 | ForgetReceiptV3 | ErasureReceiptResultIndexV1,
    )
    if kind not in {"receipt", "result_index"} or not receipt or security_level != "restricted":
        raise QuoteMemError("invalid_write_mode", "The erasure controller writes only its receipts")
    control = None if ticket.run_id is None else _fence_of_controller(writer, ticket.run_id)
    if control is None:
        raise QuoteMemError("invalid_write_mode", "Forget receipts require the controller's fence")
    fence = ErasureFenceV1.model_validate(control["value"])
    if fence.controller_run_id != ticket.run_id or fence.phase != "scrubbed":
        raise QuoteMemError("invalid_write_mode", "Forget receipts follow the bound final scan")
    if isinstance(source, ForgetReceiptV3) and source.final_scan_digest != fence.scan_digest:
        raise QuoteMemError("invalid_write_mode", "The final receipt names another scan")


_HELD: ContextVar[str | None] = ContextVar("forget_held_fence", default=None)
"""The key of the fence whose controller is writing its receipts (`_holding`)."""


@contextmanager
def _holding(key: str) -> Iterator[None]:
    """Name the fence a controller holds while it writes its receipts.

    The receipt write proof finds the controller's fence among the Controls
    (`_fence_of_controller`). A controller has one fence, and each of its three receipts
    read every Control of the store to find it: a store's Controls grow with every forget,
    so a selection of memories read them all three times per member. The owner names the
    fence's key here, and the proof reads that one row by its key.
    """
    token = _HELD.set(key)
    try:
        yield
    finally:
        _HELD.reset(token)


def _is_fence_of(row: Row, controller_run_id: str) -> bool:
    key = cast(str, row["key"])
    return key.startswith("erasure:") and key.endswith(f":{controller_run_id}")


def _fence_of_controller(writer: Writer, controller_run_id: str) -> Row | None:
    """The fence a controller holds: the Control keyed ``erasure:{scope}:{controller}``.

    The row a controller names (`_holding`) is read by its key and taken only when it is
    this controller's fence by the test every Control is read with, so it is the row that
    reading them all returns; with no such row named, every Control is read.
    """
    run = writer.get_row("run", controller_run_id)
    if run is None:
        return None
    held = _HELD.get()
    named = None if held is None else writer.get_control(held)
    if named is not None and _is_fence_of(named, controller_run_id):
        return named
    for row in writer.iter_rows("control"):
        if _is_fence_of(row, controller_run_id):
            return row
    return None


_LISTED: ContextVar[frozenset[str]] = ContextVar("forget_listed", default=frozenset())
"""What every forget prepared under the current `ForgetOwner.listing` may take or change."""

_CONSENT_REFUSALS: Final = frozenset({
    "consent_exceeded", "consent_refused", "operation_conflict", "budget_exceeded",
    "scope_denied", "reference_missing",
})
"""The reason codes with which one forget of a consent is refused before any write
(`ForgetOwner.carry_out`): the others of the list still run."""

_PREPARED: ContextVar[list[str] | None] = ContextVar("forget_prepared_intents", default=None)
"""The intents prepared under the current `ForgetOwner.refusing`, which expires them when a
hook refuses the forget."""


def _listed(memory_id: str | None, listed: Iterable[str] | None) -> tuple[str, ...] | None:
    """The list a prepared forget is bound to: what its caller named and what the plan it
    belongs to agreed to (`ForgetOwner.listing`); None when neither names anything."""
    shared = _LISTED.get()
    return None if listed is None and not shared else tuple(sorted({
        *shared, *(listed or ()), *(() if memory_id is None else (memory_id,))}))


def _note_prepared(intent: str) -> None:
    prepared = _PREPARED.get()
    if prepared is not None:
        prepared.append(intent)


def intent_key(scope_id: str, principal_id: str, binding: str, nonce: str) -> str:
    """``intent:{scope}:{principal}:forget:{binding}:{ulid}``."""
    return f"intent:{scope_id}:{principal_id}:forget:{binding}:{nonce}"


def fence_key(scope_id: str, controller_run_id: str) -> str:
    """``erasure:{scope}:{controller}``."""
    return f"erasure:{scope_id}:{controller_run_id}"


def admitted_worker(writer: Writer, scope: ScopeV1, intent: str,
                    value: ForgetIntentV1) -> dict[str, Any] | None:
    """The scoped worker Run the admission of a consumed intent (``intent``, its key)
    created, found by its admission family; its tombstones name it
    (``ForgetTombstoneRows``). None for an intent no admission consumed."""
    if value.controller_run_id is None:
        return None
    target = ({"target_kind": "memory", "target_id": value.memory_id}
              if value.memory_id is not None
              else {"target_kind": "scope", "target_id": scope.scope_id})
    return writer.indexed_reader().latest_run("forget", _family(writer, _admission(
        "forget", "destructive_scan", value.principal_id, scope, target, intent,
        value.controller_run_id)))


@dataclass(frozen=True)
class ForgetPrepared:
    """The durable intent and the exact head it binds."""

    intent_key: str
    memory_id: str
    expected_revision_id: str
    expected_content_hash: str
    expires_at: int


@dataclass(frozen=True)
class SpansPrepared:
    """A forget of sentences' durable intent (`ForgetOwner.prepare_spans`)."""

    intent_key: str
    expires_at: int



@dataclass(frozen=True)
class _AdmissionPlan:
    """What a forget's admission installs (``ForgetOwner._admission_plan``), with the groups
    its keepers keep (``kept``), the memories it rewords (``rewords``) and what it cites
    (``cited``), which a preview reads."""

    chain: tuple[str, ...]
    replacers: tuple[str, ...]
    reworded: tuple[str, ...]
    versions: tuple[ForgetVersionSelection, ...]
    entity_ids: tuple[str, ...]
    sensitive: bool
    spans: tuple[QuoteSpanV1, ...]
    any_script: bool
    kept: frozenset[tuple[str, tuple[QuoteSpanV1, ...]]] = frozenset()
    rewords: tuple[str, ...] = ()
    cited: tuple[ForgottenCitation, ...] = ()


@dataclass(frozen=True)
class ForgetOutcome:
    """A verified forget: the controller, its receipt pair and the published scope state.

    ``tombstone_ids`` are the tombstones it enforces, created or reused, when this call ran
    or resumed it; empty when it only read back the outcome of a forget that had finished.
    They are not compared: a repeated confirmation returns the same outcome.
    """

    controller_run_id: str
    prepare_ref: str
    receipt_ref: str
    receipt: ForgetReceiptV3
    tombstone_ids: tuple[str, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class FinalScan:
    """The scan's six counts over durable storage and the read view, all zero when verified.

    ``records`` counts the retention-unit rows left besides the memory's own: a
    candidate naming the memory, a frozen Artifact, Control or Search delivery,
    or a delivery that returned the memory or an Evidence row of S.
    ``unwithheld_spans`` counts the spans of S no withheld range of their row
    covers; a privacy-erased row keeps no ranges and needs none.
    ``pending_unusable`` counts the pending candidates with a quote overlapping
    S and no usable group left: the expiry must have ended them. A
    pending sibling that keeps a usable group, on a disjoint span of the same
    part included, is not residual work. ``dependents`` and
    ``entities`` count the effects still to apply: a
    dependent the chooser would still requote or a readable survivor still carrying a
    keyword the forget drops, an entity it would still erase.
    """

    item: int
    revision: int
    link: int
    records: int
    unwithheld_spans: int
    pending_unusable: int
    tombstones_missing: int
    dependents: int
    entities: int
    read_view: int

    def verified(self) -> bool:
        """Every check found nothing left."""
        return not any((self.item, self.revision, self.link, self.records,
                        self.unwithheld_spans, self.pending_unusable, self.tombstones_missing,
                        self.dependents, self.entities, self.read_view))


def _no_checkpoint(_name: str) -> None:
    """The default crash-point hook: no injected failure."""


SCRUB_BATCH: Final = 256
"""The most Evidence parts one scrub batch fills and seals (``ForgetOwner._scrub``)."""
SCRUB_SINCE_MARGIN_MS: Final = 600_000
"""How much earlier than the forgotten content's reception the records scrub starts reading Add
owners (``store.records_scrub``): an owner is created when its first request is taken."""


def _probe(wording: ForgetRewordV1, statement: str = "") -> str:
    """What a rewording of ``statement`` says besides its tie and the kinds standing for the
    values it leaves out (`kind_of`), which its support must carry (`_carried`): its new
    statement less them ("is an architect." of "The user's wife is an architect.", "Ruby goes
    to ." of "Ruby goes to an elementary school.")."""
    rest = wording.statement
    if wording.tie is not None:
        rest = re.sub(re.escape(wording.tie), " ", rest, flags=re.IGNORECASE)
    for value in left_out(statement, wording.statement) if statement else ():
        if (kind := kind_of(value)) is not None:
            rest = re.sub(rf"\b{re.escape(kind)}\b", " ", rest, flags=re.IGNORECASE)
    return " ".join(rest.split())


def _clock_contrast(statement: str, wording: str, withheld: Sequence[str]) -> list[str]:
    """Recognize a clock removed by the same registered contrast renderer."""
    from quotemem.forget.past import clock_values

    asked = {value for text in withheld for value in clock_values(text)}
    if len(asked) != 1 or len(clock_values(wording)) != 1:
        return []
    removed = [value for value in clock_values(statement) if value in asked]
    return removed if len(removed) == 1 else []


def _contrast_values(statement: str, wording: ForgetRewordV1,
                     forgotten: _Forgotten) -> list[str]:
    """The forgotten values a rewording leaves out with the phrases naming them as replaced,
    when that is all it changes (`replaced_values`, `reworded_statement`): "14 Oak Street" of
    "The user lives at 27 Pine Lane now, not 14 Oak Street." reworded "The user lives at 27
    Pine Lane now.", "启明幼儿园" of "The user's son has transferred from 启明幼儿园 to
    蓝湾幼儿园." reworded "The user's son has transferred to 蓝湾幼儿园."; none for any other
    rewording. A name the wording leaves out with a clause or a departure naming it as
    replaced counts though no tombstone of this forget shows it in its script: the prepare
    planned the wording against every forget of the plan, which the first one may precede
    ("Qiming Kindergarten" of "... no longer attends Qiming Kindergarten and has transferred
    to Lanwan Kindergarten." under a forget tombstoned by "启明幼儿园")."""
    if wording.tie is not None:
        return []
    values = replaced_values(statement, [*forgotten.statements, *forgotten.said]) or [
        value for value in left_out(statement, wording.statement)
        if replaced_values(statement, [value])]
    if not values:
        values = _clock_contrast(statement, wording.statement, forgotten.said)
    found = reworded_statement(statement, names={}, values=values) if values else None
    if found is None or found[1] is not None or (
            canonical_statement(found[0]) != canonical_statement(wording.statement)):
        return []
    return values


@dataclass(frozen=True)
class _Forgotten:
    """What a forget's trimmed dependents may not show.

    Attributes:
        words: ``support_words`` of every span of S.
        statements: The statements of the forget's tombstones.
        any_script: Whether the trim cuts a piece in any script (``ErasureFenceV1.any_script``).
        terms: ``fact_terms`` of every span of S, which the trim reads given ``any_script``.
        vectors: The tombstones' statement vectors, each with its embedding space.
        modifier: Whether the forget is of a modifier alone (``ForgetIntentV1.modifier_only``).
    """

    words: frozenset[str]
    statements: tuple[str, ...]
    any_script: bool = False
    terms: frozenset[str] = frozenset()
    vectors: tuple[tuple[tuple[float, ...], str], ...] = ()
    modifier: bool = False
    name_asked: bool = False
    """Whether the user asked to forget a name: a rewording then reads only the name's words
    of what is withheld as forgotten (``ForgetOwner._wording_words``)."""
    kept: frozenset[str] = frozenset()
    """The names the user kept of a forgotten statement naming an asked value beside them
    (``ForgetOwner._kept_names``): no rewording reads them as forgotten."""
    projections: Mapping[str, Projection] = field(default_factory=dict[str, Projection])
    """Quote cuts recomputed from the base revisions, keyed by statement digest."""
    said: tuple[str, ...] = ()
    """The texts of S: a contrast tail naming a value one shows names a forgotten value
    (`_contrast_values`), as one naming a value of a tombstone's statement does."""


def _holds_text(value: object, texts: Sequence[str]) -> bool:
    """Whether a stored query bundle (its query, options and choices) holds one of
    ``texts`` whole in one of its strings."""
    if isinstance(value, str):
        return any(text.strip() and text in value for text in texts)
    if isinstance(value, Mapping):
        return any(_holds_text(item, texts) for item in cast(Mapping[str, object], value).values())
    if isinstance(value, list | tuple):
        return any(_holds_text(item, texts) for item in cast(Sequence[object], value))
    return False


type PublishedHead = Callable[[str], tuple[str, str, str] | None]
"""The revision id, content hash and canonical snapshot text of the head the published root
carries for a memory id (``StoreReadModel.published_head``); None without one."""

type _HeadWords = tuple[str, tuple[str, ...]]
"""A head's statement and keywords: all `ForgetOwner._drops_keywords` reads of it."""


class _ScopeIndex:
    """One scope's memories as a transaction that writes nothing reads them, read once.

    A forget's plans read the whole scope for each target in each round (`_left_unreadable`,
    `_keeper_groups`, `_reworded`, ``preview_plan``): a prepare of 600 targets over a user's
    1,000 memories paged the scope and read every head about a million times, eight minutes
    in all. The index pages the scope once and holds, by place in page order, each item and
    its head as the transaction reads it, the places of the heads citing each Evidence row
    and of those carrying each verdict; it reads each head's snapshot, each memory's
    revisions and each revision's and target's links the first time they are asked. The
    readers keep every test they made of each row, and only skip the rows that cannot pass
    one (a head citing none of the withheld Evidence), so each reads what a page of the
    stored rows gives. `ForgetOwner._scope_index` keeps it while the transaction writes
    nothing and the stored rows stay as they were (``Writer.storage_epoch``).
    """

    __slots__ = ("_citing", "_links_of", "_links_to", "_published", "_readable", "_reading",
                 "_revisions", "_carried", "_carriers", "_snapshots", "_txn", "_verdicts",
                 "epoch", "heads", "items", "scope", "token")

    def __init__(self, txn: TxnRows, items: Iterable[Row], scope: tuple[str, str],
                 previous: _ScopeIndex | None = None,
                 published: PublishedHead | None = None) -> None:
        self._txn = txn
        self._published = published
        self.scope = scope
        self._reading: Readability | None = None
        self._readable: dict[int, bool] = {}
        self._revisions: dict[str, list[Row]] = {}
        self._links_of: dict[str, list[Row]] = {}
        self._links_to: dict[tuple[str, str], list[Row]] = {}
        self.epoch = txn.writer.storage_epoch
        self.token = None if txn.written or txn.deleted else txn.writer.head_token()
        # A different transaction starts with fresh Evidence, readability, link and history
        # reads. Only the item/head pairs and what follows from them alone can be shared.
        # The token changes on every item or revision mutation and at request boundaries.
        if (previous is not None and self.token is not None and self.token is previous.token
                and scope == previous.scope):
            self.items, self.heads = previous.items, previous.heads
            self._citing, self._verdicts = previous._citing, previous._verdicts
            self._snapshots = previous._snapshots
            self._carried, self._carriers = previous._carried, previous._carriers
            return
        table = retrieve(txn.writer, scope) if self.token is not None else None
        if table is not None:
            self.items = tuple(dict(row) for row in table.items)
        else:
            advanced = None if self.token is None else self._advanced(previous)
            self.items = tuple(items) if advanced is None else advanced
        self._snapshots: dict[int, MemorySnapshotV2] = {}
        # What follows from a head's own content alone, by place; borrowed with the head.
        self._carried: dict[int, frozenset[str] | None] = {}
        self._carriers: list[tuple[dict[str, list[int]], tuple[int, ...]]] = []
        self.heads = tuple(self._heads(previous))
        if table is None:
            table = Postings(self.items)
            for place, head in enumerate(self.heads):
                if head is not None:
                    table.add(place, head.get("evidence_ids", ()),
                              head["snapshot"].get("verdict_ref"))
            if self.token is not None:
                remember(txn.writer, self.epoch, scope, table)
        self._citing = table.citing
        self._verdicts = table.verdicts

    def _advanced(self, previous: _ScopeIndex | None) -> tuple[Row, ...] | None:
        """The scope's items now, from those ``previous`` read and the Items written or
        deleted since, read one by one, in page order; None when only a page can tell.

        A forget deletes or rewrites a handful of memories, and the scope was paged whole
        again after each of them: a selection of thirty memories paged it more than sixty
        times. Every mutation of an Item names its row, a new one included, and the row
        cache journals the names (``Writer.changed_item_ids``), as it does for the Evidence
        headers of a scope (``quotemem.store.scope_evidence``). So the items ``previous``
        read, with each named row read again and placed, left out when it is gone or in
        another scope, are what a page started at this index's epoch returns. Without an
        earlier reading of this scope by a forget, after a full retirement or once the
        journal forgot ``previous``'s epoch, nothing proves that, and the caller pages.
        """
        txn = self._txn
        if (previous is None or previous.scope != self.scope or previous.token is None
                or previous._txn.writer is not txn.writer):
            return None
        changed = txn.writer.changed_item_ids(previous.epoch)
        if changed is None or len(changed) >= len(previous.items):
            return None
        if not changed:
            return tuple(dict(item) for item in previous.items)
        rows = {item["object_id"]: item for item in previous.items}
        for identity, row in zip(changed, txn.writer.get_rows("item", list(changed)),
                                 strict=True):
            if row is not None and (row["scope_kind"], row["scope_id"]) == self.scope:
                rows[identity] = row
            else:
                rows.pop(identity, None)
        return tuple(dict(rows[identity]) for identity in sorted(rows))

    def _heads(self, previous: _ScopeIndex | None) -> Iterator[Row | None]:
        """Rejoin freshly paged items to unchanged revisions across prepares and writes.

        A new item can appear anywhere and an old one can select a different revision.
        Only the revision id identifies the borrowed row, and only a positive Writer
        proof for that id since before the original read lets us reuse it. On a changed
        batch or a forgotten ledger, read that batch again, including missing rows.
        """
        txn = self._txn
        if (previous is None or previous.scope != self.scope or self.token is None
                or previous.token is None or previous._txn.writer is not txn.writer):
            for _, head in txn.heads(self.items):
                yield head
            return
        positions = {item["current_revision_id"]: i for i, item in enumerate(previous.items)}
        for offset in range(0, len(self.items), MAX_PAGE_SIZE):
            batch = self.items[offset:offset + MAX_PAGE_SIZE]
            ids = [item["current_revision_id"] for item in batch]
            if not txn.writer.is_borrow_unchanged(
                    (("revision", identity) for identity in ids), previous.epoch):
                for _, head in txn.heads(batch):
                    yield head
                continue
            missing = txn.heads(item for item in batch
                                if item["current_revision_id"] not in positions)
            for place, identity in enumerate(ids, offset):
                old = positions.get(identity)
                if old is None:
                    yield next(missing)[1]
                else:
                    if old in previous._snapshots:
                        self._snapshots[place] = previous._snapshots[old]
                    if old in previous._carried:
                        self._carried[place] = previous._carried[old]
                    yield previous.heads[old]

    def citing(self, evidence: Iterable[str]) -> list[int]:
        """The places of the heads citing any of ``evidence``, in page order."""
        return sorted({place for evidence_id in evidence
                       for place in self._citing.get(evidence_id, ())})

    def carrying(self, verdicts: Iterable[str]) -> list[int]:
        """The places of the heads whose snapshot carries any of ``verdicts``, in page order."""
        return sorted({place for verdict in verdicts for place in self._verdicts.get(verdict, ())})

    def everywhere(self) -> range:
        """Every place, in page order."""
        return range(len(self.items))

    def carried(self, place: int) -> frozenset[str] | None:
        """The words the keywords of the head at ``place``, which must exist, carry beyond
        its own statement (``carried_words``), read once per head; None for a head without a
        statement or keywords to read."""
        if place not in self._carried:
            head = self.heads[place]
            assert head is not None
            snapshot = head["snapshot"]
            statement, keywords = snapshot.get("statement"), snapshot.get("keywords")
            self._carried[place] = None if statement is None or keywords is None else (
                carried_words(statement, keywords))
        return self._carried[place]

    def dependable(self, evidence: Iterable[str], words: Set[str]) -> list[int]:
        """The places of the heads that can depend on a forget withholding ``evidence``
        whose statements can forbid ``words`` (``forbidden_words``), in page order: the heads
        citing that Evidence, those whose keywords carry one of the words beyond their own
        statement, and any head that could not be read. No other head cites what the forget
        withholds or drops a keyword for what it forgets."""
        if not self._carriers:
            by_word: dict[str, list[int]] = {}
            opaque: list[int] = []
            for place, head in enumerate(self.heads):
                if head is None:
                    continue
                carried = self.carried(place)
                if carried is None:
                    opaque.append(place)
                for word in carried or ():
                    by_word.setdefault(word, []).append(place)
            self._carriers.append((by_word, tuple(opaque)))
        carriers, unread = self._carriers[0]
        found = set(unread)
        for evidence_id in evidence:
            found.update(self._citing.get(evidence_id, ()))
        for word in words:
            found.update(carriers.get(word, ()))
        return sorted(found)

    def snapshot(self, place: int) -> MemorySnapshotV2:
        """The snapshot of the head at ``place``, which must exist."""
        found = self._snapshots.get(place)
        if found is None:
            head = self.heads[place]
            assert head is not None
            found = self._snapshots[place] = self._decoded(head)
        return found

    def _decoded(self, head: Row) -> MemorySnapshotV2:
        """A head's snapshot, decoded once per process.

        The read model proves every head's canonical text against its content hash when the
        store opens and at each commit, and every Search and Add view shares that one
        decoding (``snapshot_memo.decoded_snapshot``). A forget validated each head a second
        time from its row: the first forget of a process over 18,000 memories spent a sixth
        of its prepare there. The content hash is the integrity digest of the snapshot
        (``RevisionRowV2``), so when the published root carries this very revision with this
        very hash (`PublishedHead`), its text decodes to the snapshot the row holds and the
        shared decoding is returned. A head the transaction wrote, an erased or rewritten
        revision, a root that lags and a store without a published root all answer with
        another revision or hash, or with none: the row is validated as before.
        """
        kept = None if self._published is None else self._published(head["memory_id"])
        if kept is not None and kept[:2] == (head["object_id"], head["content_hash"]):
            return decoded_snapshot(kept[2])
        return MemorySnapshotV2.model_validate(head["snapshot"])

    def readable(self, place: int) -> bool:
        """Whether the head at ``place`` is readable as the transaction reads it
        (``Readability.p_ver`` of ``readability``), read once."""
        found = self._readable.get(place)
        if found is None:
            if self._reading is None:
                self._reading = readability(self._txn)
            found = self._readable[place] = self._reading.p_ver(self.snapshot(place))
        return found

    def revisions(self, memory_id: str, read: Callable[[], list[Row]]) -> list[Row]:
        """A memory's revisions, read by ``read`` the first time."""
        found = self._revisions.get(memory_id)
        if found is None:
            found = self._revisions[memory_id] = read()
        return list(found)

    def links_of(self, revision_id: str) -> list[Row]:
        """Every link a revision carries (``TxnRows.links_of``)."""
        found = self._links_of.get(revision_id)
        if found is None:
            found = self._links_of[revision_id] = self._txn.links_of(revision_id)
        return list(found)

    def links_to(self, link_type: LinkType, target_key: str) -> list[Row]:
        """Every link of one type targeting one key (``TxnRows.links_to``)."""
        found = self._links_to.get((link_type, target_key))
        if found is None:
            found = self._links_to[(link_type, target_key)] = self._txn.links_to(
                link_type, target_key)
        return list(found)


def _quoted_text(txn: TxnRows, span: QuoteSpanV1) -> str | None:
    """The text a span quotes, or None when its Evidence cannot show it."""
    row = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
    if row is None:
        return None
    data = str(row["text"]).encode("utf-8")
    start, end = span.byte_start - row["byte_start"], span.byte_end - row["byte_start"]
    if not 0 <= start < end <= len(data):
        return None
    try:
        return data[start:end].decode("utf-8")
    except UnicodeDecodeError:
        return None


def _reach(txn: TxnRows, read: Readability, span: QuoteSpanV1) -> tuple[QuoteSpanV1, ...]:
    """The readable bytes a rewording's quote reaches in its Evidence sentence under the
    plan's withholding (``read``, `reached`): none when the Evidence cannot show them."""
    row = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
    evidence = read.evidence(span.evidence_id)
    if row is None or evidence is None or not read.p_src(evidence):
        return ()
    return reached(span, str(row["text"]), int(row["byte_start"]), evidence.withheld_spans)


# The method groups that live in their own modules; they import this module's helpers
# back, so they are imported here, after those helpers and before the class.
from quotemem.store.forget_exact import OwnerExact  # noqa: E402
from quotemem.store.forget_wording import (  # noqa: E402
    OwnerWording,
    command_spans,
    independent_support,
    linked_support,
    projected_support,
)


class ForgetOwner(OwnerExact, OwnerWording):
    """The single Writer's forget producer for one workspace."""

    def __init__(
        self, writer: Writer, publisher: StoreReadModel, *, clock: Callable[[], int],
        policy_release_ref: str | None = None,
        checkpoint: Callable[[str], None] | None = None,
        groups_of: GroupsOf | None = None, complete: bool | None = None,
        embed_remainders: RemainderEmbedder | None = None, replay_at: int | None = None,
    ) -> None:
        self._writer, self._publisher, self._clock = writer, publisher, clock
        self._groups_of: GroupsOf = groups_of or proposal_groups(writer)
        self._policy_release_ref = policy_release_ref
        self._checkpoint: Callable[[str], None] = checkpoint or _no_checkpoint
        self._complete_rule = complete
        self._check_result = complete
        self._replay_at = replay_at
        self._embed_remainders = embed_remainders
        self._prefilled: dict[str, Mapping[str, tuple[str, list[float], str]]] = {}
        """The remainders each running forget embedded before its admission, by controller."""
        self._embed_values: RemainderEmbedder | None = None
        self._forms: FormLookup | None = None
        self._valued: dict[str, Mapping[str, PrefilledValues]] = {}
        """The values each running forget embedded before its admission (`_prevalue`), by
        controller."""
        self._seed_values: PrefilledValues | None = None
        """The value vectors a seed tombstone keeps instead of embedding its values
        (`carry_seed_values`)."""
        self._turns = threading.local()
        """How many erasure turns this thread holds (`_turn`)."""
        self._index_kept: tuple[TxnRows, int, _ScopeIndex] | None = None
        """The scope index `_scope_index` read last, with the transaction and storage epoch."""
        self._withheld_kept: tuple[int, tuple[str, str], tuple[str, ...], int] | None = None
        """The Evidence parts of one scope with withheld bytes, as `_withheld_parts` read them
        last: the storage epoch read before, the scope, their ids and the scope's part count."""
        self._dropping: tuple[tuple[str, ...], dict[_HeadWords, bool]] | None = None
        """Whether a head of this content carries a keyword the running forget drops
        (`_drops_keywords`), for that forget's statements; gone when its run ends."""

    def embed_remainders_with(self, embed: RemainderEmbedder | None) -> None:
        """Give the owner the workspace's embedder for the remainders a complete forget keeps
        (``_prefill``): a complete workspace's services give it; without one, none is kept."""
        self._embed_remainders = embed

    def embed_values_with(self, embed: RemainderEmbedder | None, *,
                          forms: FormLookup | None = None) -> None:
        """Give the owner the workspace's embedder for the values its tombstones keep
        (`_prevalue`); without one, a tombstone keeps none."""
        self._embed_values = embed
        self._forms = forms

    def carry_seed_values(self, values: tuple[str, Sequence[Sequence[float]]] | None,
                          forms: FormIndexV1 | None = None) -> None:
        """The value vectors, with their space, that the seed tombstone of this owner's forgets
        keeps (``store.forget_values``) in place of embedding its values: a rebuild's, carried
        from the tombstone of the store it replays, in the same space, so no forgotten value is
        sent to be embedded again. None embeds them as any forget does."""
        if values is None and forms is not None and forms.gate is not None:
            # Rebuild into another embedding space keeps the local gate.
            self._seed_values = ("", [], forms)
            return
        self._seed_values = None if values is None else (
            values[0], [list(vector) for vector in values[1]], forms)

    @property
    def writer(self) -> Writer:
        """The sole Writer for this owner and its read projections."""
        return self._writer

    def _complete(self) -> bool:
        """Whether the workspace forgets completely: its released extraction policy names an
        in-chat forget rule, as every Add mode's does. Read once; a workspace without a
        released policy does not."""
        if self._complete_rule is None:
            pointer = self._writer.get_control("policy:extraction")
            policy = None if pointer is None else read_released_extraction_config(
                self._writer, pointer["value"]["current_release_ref"])
            self._complete_rule = (policy is not None
                                   and forgets_completely(policy.parameters.chat_forget))
            self._check_result = policy is not None and policy.checks_forget_result
        return self._complete_rule

    def checks_result(self) -> bool:
        """Whether confirmation checks the remaining evidence, including in full mode."""
        self._complete()
        return bool(self._check_result)

    def forgets_completely(self) -> bool:
        """Whether this workspace's forgets are complete (``_complete``): only then does a
        forget take replacers and a prepare list them."""
        return self._complete()

    # Prepare -------------------------------------------------------------------------------
    def prepare(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, memory_id: str,
        expected_revision_id: str, restating: Sequence[QuoteSpanV1] = (),
        seed: ForgetSeedV1 | None = None, enforces: int | None = None,
        allowed: Sequence[str] | None = None, listed: Sequence[str] | None = None,
        support_only: bool = False, modifier_only: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (),
        asked: Sequence[ContentBindingDigest] = (), name_asked: bool = False,
        requests: Sequence[ContentBindingDigest] = (), deletes: Sequence[str] = (),
        naming: ForgetSeedV1 | None = None, local_only: bool = False,
        companions: Sequence[str] = (), consent: ConsentV1 | None = None,
    ) -> ForgetPrepared:
        """Issue one bounded intent bound to the memory's current head, in the
        scope's erasure turn (`quotemem.store.erasure_gate`): behind another erasure of the scope
        it waits up to ``FORGET_WAIT_SECONDS`` and then checks everything again
        (`_prepare` has the rest)."""
        return self._in_turn(scope, enforces is None, lambda: self._prepare(
            scope, grant, session_id=session_id, memory_id=memory_id,
            expected_revision_id=expected_revision_id, restating=restating, seed=seed,
            enforces=enforces, allowed=allowed, listed=listed, support_only=support_only,
            modifier_only=modifier_only, rewordings=rewordings, asked=asked,
            name_asked=name_asked, requests=requests, deletes=deletes, naming=naming,
            local_only=local_only, companions=companions, consent=consent))

    def _prepare(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, memory_id: str,
        expected_revision_id: str, restating: Sequence[QuoteSpanV1] = (),
        seed: ForgetSeedV1 | None = None, enforces: int | None = None,
        allowed: Sequence[str] | None = None, listed: Sequence[str] | None = None,
        support_only: bool = False, modifier_only: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (),
        asked: Sequence[ContentBindingDigest] = (), name_asked: bool = False,
        requests: Sequence[ContentBindingDigest] = (), deletes: Sequence[str] = (),
        naming: ForgetSeedV1 | None = None, local_only: bool = False,
        companions: Sequence[str] = (), consent: ConsentV1 | None = None,
    ) -> ForgetPrepared:
        """Issue one bounded intent bound to the memory's current head.

        ``seed`` is the user's words of the fact a complete forget takes a memory for, given
        when the memory bundles that fact with an unrelated one: its tombstone,
        under the head's primary entity, stands for the head's statement, so a later Add
        may teach the unrelated fact again while a restatement of the forgotten one is still
        checked against the user's words; the memory's earlier statements and its chain's keep
        their own tombstones. The intent binds it.

        ``restating`` names sentences of the scope's Evidence that restate what the memory
        states without being cited by its versions (a complete forget's judged sentences,
        ``service/forget_statement.py``): admission plans them as cited by the head's
        statement, so a survivor quoting one keeps what states only its own fact (the keeper
        paths of ``plan_stating_spans``), ``admit`` and ``delete`` withhold the rest, the dependents
        citing them are compensated and the scan proves them withheld, exactly as the memory's own
        quotes.

        ``enforces`` is the admission time of the forget this one enforces (the relearn
        check of a complete forget withholding a restatement of an already forgotten fact):
        the forget shadow keeps its stamps and stamps what it adds with that
        time (`_shadow_rows`).

        A complete forget takes beyond its base links only the memories a word rule
        nominated and the forget judge confirmed (``allowed``, ``nominations``); none when
        not given. With ``listed`` (the memories its prepare named) its admission refuses
        with ``operation_conflict`` to take any other. With ``support_only`` (a memory known
        only from what other forgets withheld) it takes no replacer at all. The intent binds
        all three. With ``modifier_only`` the user asked to forget only a modifier of a thing
        of theirs (``asks_modifier``): its plan and deletion step forbid only the modifier to a
        survivor about that thing (``ForgottenCitation.modifier``); the intent binds it too. A
        complete forget rewords the memories ``rewordings`` names instead of taking them
        (`_reword_planned`). ``asked`` (keyed digests of the asked values' shadow names)
        keeps the value the user kept out of the forget shadow (`_shadow`). ``requests``
        names the forget requests the intent is run for (``ForgetIntentV1.requests``).
        ``naming`` is the name a request for all of who or what a name names asked, which
        admission tombstones apart (``ForgetIntentV1.naming``); the intent binds it.

        Raises:
            QuoteMemError: ``scope_denied`` for an absent or other-scope memory,
                ``operation_conflict`` when the head moved, ``erasure_in_progress``
                while a fence holds the scope.
        """
        writer = self._writer
        session = self._session_token(scope, session_id)
        with writer.write_scope():
            now = self._clock()
            check_add_grant(grant, scope, now)
            self._refuse_fenced(scope)
            item, head = self._current(scope, memory_id)
            if item["current_revision_id"] != expected_revision_id:
                raise QuoteMemError("operation_conflict",
                                    "The memory changed since it was selected")
            self._check_consent(scope, consent, rewordings, memory_id=memory_id,
                                revision_id=expected_revision_id, deletes=deletes,
                                companions=companions)
            erase_epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            read_seq = writer.get_counter("commit_seq")
            read_stones = writer.get_counter(f"tombstone_seq:{scope.scope_id}")
            if seed is not None:
                seed = ForgetSeedV1.model_validate({
                    **seed.model_dump(mode="json"),
                    "entity_id": MemorySnapshotV2.model_validate(head["snapshot"]).entity_id})
            binding = self._bind_selection(scope, grant.principal_id, session, item, head,
                                           erase_epoch, seed=seed, naming=naming)
            key = intent_key(scope.scope_id, grant.principal_id, str(binding), new_ulid())
            _note_prepared(key)
            value = ForgetIntentV1(
                state="active", scope_id=scope.scope_id, principal_id=grant.principal_id,
                session_token=session, memory_id=memory_id,
                expected_revision_id=expected_revision_id, selection_digest=binding,
                erase_epoch=erase_epoch, read_seq=read_seq, read_tombstone_seq=read_stones,
                issued_at=now, expires_at=now + INTENT_TTL_MS,
                restating_spans=self._restating(scope, restating), seed=seed,
                enforces=enforces,
                # Only a complete forget takes beyond its base links (``_chain_parts``).
                allowed=None if allowed is None or not self._complete()
                else tuple(sorted(set(allowed))),
                listed=_listed(memory_id, listed),
                support_only=support_only and self._complete(),
                modifier_only=modifier_only,
                rewordings=tuple(rewordings)[:MAX_REWORDINGS] if self._complete() else (),
                asked=tuple(sorted(set(asked)))[:MAX_KEYWORDS] if self._complete() else (),
                name_asked=name_asked and self._complete(),
                requests=tuple(dict.fromkeys(requests)),
                deletes=tuple(sorted(set(deletes) - {memory_id})) or None,
                companions=tuple(companions),
                naming=naming, local_only=local_only, consent=consent,
            )
            control = writer.materialize_control(key, value.model_dump(mode="json"), 0, now)
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None,
            )
            writer.write_plan(plan)
        return ForgetPrepared(key, memory_id, expected_revision_id, head["content_hash"],
                              value.expires_at)

    def prepare_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str,
        spans: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None, enforces: int | None = None,
        conversation: ContentBindingDigest | None = None,
        rewordings: Sequence[ForgetRewordV1] = (),
        requests: Sequence[ContentBindingDigest] = (), naming: ForgetSeedV1 | None = None,
        consent: ConsentV1 | None = None,
    ) -> SpansPrepared:
        """`_prepare_spans` in the scope's erasure turn, as `prepare` runs `_prepare`."""
        return self._in_turn(scope, enforces is None, lambda: self._prepare_spans(
            scope, grant, session_id=session_id, spans=spans, seed=seed, enforces=enforces,
            rewordings=rewordings, requests=requests, naming=naming, conversation=conversation,
            consent=consent))

    def _prepare_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str,
        spans: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None, enforces: int | None = None,
        conversation: ContentBindingDigest | None = None,
        rewordings: Sequence[ForgetRewordV1] = (),
        requests: Sequence[ContentBindingDigest] = (), naming: ForgetSeedV1 | None = None,
        consent: ConsentV1 | None = None,
    ) -> SpansPrepared:
        """Issue one bounded intent that forgets sentences no memory states.

        ``spans`` are sentences of the scope's active Evidence that state a fact the user
        asked to forget; ``seed`` is that fact in the user's words with its vector, the
        forget's one tombstone. The intent binds the sentences, the seed and the scope's
        ``erase_epoch``; admission refuses it when the epoch moved (``operation_conflict``).
        ``enforces``, ``rewordings``, ``requests`` and ``naming`` are as `prepare`'s.

        Raises:
            QuoteMemError: ``reference_missing`` for a sentence outside the scope's active
                Evidence, ``budget_exceeded`` past ``MAX_RESTATING_SPANS`` sentences or
                ``MAX_TOMBSTONE_SOURCES`` Evidence rows, ``erasure_in_progress`` while a
                fence holds the scope.
        """
        writer = self._writer
        session = self._session_token(scope, session_id)
        with writer.write_scope():
            now = self._clock()
            check_add_grant(grant, scope, now)
            self._refuse_fenced(scope)
            self._check_consent(scope, consent, rewordings)
            selected = self._restating(scope, spans, conversation=conversation)
            if not selected or len(selected) > MAX_RESTATING_SPANS or len(
                    {span.evidence_id for span in selected}) > MAX_TOMBSTONE_SOURCES:
                raise QuoteMemError("budget_exceeded",
                                    "The sentences to forget exceed their bounds")
            erase_epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            read_seq = writer.get_counter("commit_seq")
            read_stones = writer.get_counter(f"tombstone_seq:{scope.scope_id}")
            binding = self._bind_span_selection(scope, grant.principal_id, session, selected, seed,
                                                erase_epoch, naming=naming,
                                                conversation=conversation)
            key = intent_key(scope.scope_id, grant.principal_id, str(binding), new_ulid())
            _note_prepared(key)
            value = ForgetIntentV1(
                state="active", scope_id=scope.scope_id, principal_id=grant.principal_id,
                session_token=session, memory_id=None, expected_revision_id=None,
                selection_digest=binding, erase_epoch=erase_epoch, read_seq=read_seq,
                read_tombstone_seq=read_stones, issued_at=now,
                expires_at=now + INTENT_TTL_MS, restating_spans=selected, seed=seed,
                conversation=conversation,
                enforces=enforces,
                rewordings=tuple(rewordings)[:MAX_REWORDINGS] if self._complete() else (),
                requests=tuple(dict.fromkeys(requests)),
                naming=naming, listed=_listed(None, None), consent=consent,
            )
            control = writer.materialize_control(key, value.model_dump(mode="json"), 0, now)
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None,
            )
            writer.write_plan(plan)
        return SpansPrepared(key, value.expires_at)

    def prepare_seed(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, seed: ForgetSeedV1,
        sources: Sequence[str], requests: Sequence[ContentBindingDigest] = (),
        consent: ConsentV1 | None = None,
    ) -> SpansPrepared:
        """`_prepare_seed` in the scope's erasure turn, as `prepare` runs `_prepare`."""
        return self._in_turn(scope, True, lambda: self._prepare_seed(
            scope, grant, session_id=session_id, seed=seed, sources=sources,
            requests=requests, consent=consent))

    def _prepare_seed(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, seed: ForgetSeedV1,
        sources: Sequence[str], requests: Sequence[ContentBindingDigest] = (),
        consent: ConsentV1 | None = None,
    ) -> SpansPrepared:
        """Issue one bounded intent that writes ``seed``'s tombstone alone
        (``ForgetIntentV1.seed_only``): no sentence and no memory, so nothing readable changes.
        A complete confirmation writes it for a fact its plan forgets whose target another
        forget took first under another tombstone. The tombstone cites ``sources``, Evidence
        rows of the scope where the fact's target was told. It binds the seed, the sources and
        the scope's ``erase_epoch``; `forget_spans` runs it, and its admission writes no
        tombstone a stored one of the seed's entity and statement already is. ``requests`` is
        as `prepare`'s.

        Raises:
            QuoteMemError: ``reference_missing`` for a source outside the scope's Evidence or
                none, ``erasure_in_progress`` while a fence holds the scope.
        """
        writer = self._writer
        session = self._session_token(scope, session_id)
        cited = tuple(sorted(set(sources)))[:MAX_TOMBSTONE_SOURCES]
        with writer.write_scope():
            now = self._clock()
            check_add_grant(grant, scope, now)
            self._refuse_fenced(scope)
            self._check_consent(scope, consent, ())
            rows = [writer.get_row("evidence", evidence_id) for evidence_id in cited]
            if not rows or any(row is None or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id) for row in rows):
                raise QuoteMemError("reference_missing",
                                    "A seed's source lies in no Evidence here")
            erase_epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            read_seq = writer.get_counter("commit_seq")
            read_stones = writer.get_counter(f"tombstone_seq:{scope.scope_id}")
            binding = self._bind_seed_selection(scope, grant.principal_id, session, seed,
                                                cited, erase_epoch)
            key = intent_key(scope.scope_id, grant.principal_id, str(binding), new_ulid())
            _note_prepared(key)
            value = ForgetIntentV1(
                state="active", scope_id=scope.scope_id, principal_id=grant.principal_id,
                session_token=session, memory_id=None, expected_revision_id=None,
                selection_digest=binding, erase_epoch=erase_epoch, read_seq=read_seq,
                read_tombstone_seq=read_stones, issued_at=now,
                expires_at=now + INTENT_TTL_MS, seed=seed, seed_only=True, sources=cited,
                requests=tuple(dict.fromkeys(requests)), consent=consent,
            )
            control = writer.materialize_control(key, value.model_dump(mode="json"), 0, now)
            _, plan = writer.plan_rows([RowWrite("control", control)], None)
            writer.write_plan(plan)
        return SpansPrepared(key, value.expires_at)

    # Consent ---------------------------------------------------------------------------------
    def _check_consent(
        self, scope: ScopeV1, consent: ConsentV1 | None, rewordings: Sequence[ForgetRewordV1],
        *, memory_id: str | None = None, revision_id: str | None = None,
        deletes: Sequence[str] = (), companions: Sequence[str] = (),
    ) -> None:
        """Refuse, before an intent is written, a forget its consent does not cover: a list
        the stored record it names does not yield (``store.forget_request.verify``), a
        selected memory that is no whole item at the selected head, a rewording of a memory
        that is no reworded item or to another wording than the consented one, and a named
        further memory that is no whole item.

        Raises:
            QuoteMemError: ``consent_refused`` for a list that is not its record's,
                ``consent_exceeded`` for a selection outside it.
        """
        if consent is None:
            return
        writer = self._writer
        verify(writer, scope, consent)
        whole, worded = consent.whole(), consent.reworded()
        if memory_id is not None and not any(
                item.part == PART_WHOLE and item.revision_id == revision_id
                for item in consent.item(memory_id)):
            raise PlanExceeds("consent_exceeded",
                              "The selected memory is not a whole item of the consent")
        if not set(deletes) <= whole:
            raise PlanExceeds("consent_exceeded", "A deleted memory is not in the consent")
        for revision in companions:
            row = writer.get_row("revision", revision)
            if row is None or row["memory_id"] not in whole:
                raise PlanExceeds("consent_exceeded",
                                  "A selected memory is not in the consent")
        for wording in rewordings:
            if worded.get(wording.memory_id) != statement_digest(wording.statement):
                raise PlanExceeds("consent_exceeded",
                                  "A rewording is not the consented wording")
            if not self._supported_edit(scope, wording, consent):
                raise PlanExceeds("consent_exceeded", "A rewording has no surviving support")

    def _supported_edit(
        self, scope: ScopeV1, edit: ForgetRewordV1, consent: ConsentV1,
    ) -> bool:
        """Reopen the bound head. An approved digest alone proves no source alignment."""
        row = self._writer.get_row("item", edit.memory_id)
        if row is None or (row["scope_kind"], row["scope_id"]) != (
                scope.scope_kind, scope.scope_id):
            return False
        head = self._writer.get_row("revision", row["current_revision_id"])
        if head is None:
            return False
        old = MemorySnapshotV2.model_validate(head["snapshot"])
        if old.statement == edit.statement:
            return True
        if old.statement_digest != edit.base_digest:
            return False
        if consent.admin_kind and self._version_saying(
                edit.memory_id, statement_digest(edit.statement)) is not None:
            return True
        if checked_edit(self._writer, scope.scope_id, consent, edit):
            return True
        named = bool(old.naming or edit.tie)
        return grounded(old.statement, edit.statement,
                        (tuple(old.quote_spans[i] for i in g) for g in old.support_groups),
                        lambda key: original_row(
                            self._writer, self._writer.get_row("evidence", key)),
                        named=named, tie=edit.tie) or projected_edit(
                            self._writer, scope.scope_id, consent, old, edit)

    def surviving_sources(
        self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], gone: Set[str], edits: Set[str],
        *, agreed: Sequence[QuoteSpanV1] | None = None, shared: Sequence[QuoteSpanV1] = (),
    ) -> tuple[QuoteSpanV1, ...]:
        """Preview the source intervals the admission can withhold at the present heads."""
        # Shared-clause proofs permit splitting a keeper. They never add
        # bytes to the selection. Admission intersects its own item, version
        # and explicit source grants separately in _within_consent.
        if agreed is not None and (outside := subtract_spans(spans, agreed)):
            spans = subtract_spans(spans, outside)
        with self._writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            return self._surviving_sources(
                txn, spans, gone, edits, set(), agreed=shared, shared_only=True)

    def _surviving_sources(
        self, txn: TxnRows, spans: Sequence[QuoteSpanV1], gone: Set[str],
        edits: Set[str], earlier: Set[str], *, agreed: Sequence[QuoteSpanV1] = (),
        shared_only: bool = False,
    ) -> tuple[QuoteSpanV1, ...]:
        """Subtract the support of other assertions, even when their citations differ.

        The scope index covers the current heads. For a memory with a history the prior
        revisions can cite parts its head no longer cites. Include those independently.
        """
        from quotemem.forget.guard import naming_assertion, same_statement
        from quotemem.store.forget_guard import attribute_support, independent_statement

        if not spans:
            return ()
        proposed: dict[str, list[QuoteSpanV1]] = {}
        originals: dict[str, Row] = {}
        for span in spans:
            row = originals.get(span.evidence_id) or original_row(
                self._writer, txn.get("evidence", span.evidence_id))
            if row is None or (row["scope_kind"], row["scope_id"]) != (
                    txn.scope_kind, txn.scope_id):
                raise PlanExceeds("consent_exceeded", "An unbound message interval")
            # Privacy erasure already cleared the row. It has no readable
            # interval to withhold, even if a surviving revision cites it.
            if row["state"] == "erased":
                continue
            if surface(row, span) is None:
                raise PlanExceeds("consent_exceeded", "An unbound message interval")
            originals[span.evidence_id] = row
            proposed.setdefault(span.evidence_id, []).append(span)
        # A keeper edge may coincide with the seam between two selections.
        # Compare and trim continuous runs, never joining across even one byte.
        runs: dict[str, list[QuoteSpanV1]] = {}
        for key, parts in proposed.items():
            joined = runs.setdefault(key, [])
            for part in sorted(parts, key=lambda s: s.byte_start):
                if joined and part.byte_start <= joined[-1].byte_end:
                    joined[-1] = joined[-1].model_copy(update={
                        "byte_end": max(joined[-1].byte_end, part.byte_end)})
                else:
                    joined.append(part)
        crossing: set[str] = set()
        protected: dict[str, set[tuple[int, int]]] = {}
        approved: dict[str, list[tuple[int, int]]] = {}
        for part in agreed:
            approved.setdefault(part.evidence_id, []).append((part.byte_start, part.byte_end))
        index = self._scope_index(txn)
        citing = index.citing(proposed)
        selected: dict[tuple[str, int, int], set[str]] = {}
        recorded: dict[tuple[str, int, int, str], list[str]] = {}
        for place in citing:
            mid = index.items[place]["object_id"]
            head = index.snapshot(place)
            for q in head.quote_spans:
                location = q.evidence_id, q.byte_start, q.byte_end
                if mid in gone:
                    selected.setdefault(location, set()).add(head.statement)
                elif mid not in edits:
                    for entry in head.naming:
                        recorded.setdefault((*location, entry.entity_id), []).append(entry.name)
        # A citation can include later sentences used to identify a
        # referent. When the selected assertion is exactly one sentence,
        # its citation alone grants no authority over its neighbours.
        from quotemem.core.recall_agent import request_sentences

        for (key, low, high), statements in selected.items():
            if key not in proposed or len(statements) != 1:
                continue
            span = proposed[key][0].model_copy(update={"byte_start": low, "byte_end": high})
            value = surface(originals[key], span)
            if not value:
                continue
            sentences = request_sentences(value)
            if len(sentences) < 2:
                continue
            statement, = statements
            matches = [(a, b) for a, b in sentences if same_statement(statement, value[a:b])]
            if len(matches) == 1:
                a, b = matches[0]
                start, end = low + len(value[:a].encode()), low + len(value[:b].encode())
                other = remaining([(low, high)], [(start, end)])
                separate = [(i, j) for k, i, j in selected if k == key and (i, j) != (low, high)]
                separate.extend(approved.get(key, ()))
                protected.setdefault(key, set()).update(remaining(other, separate))
        names = selected_names((index.snapshot(place) for place in citing
                                if index.items[place]["object_id"] in edits), proposed, originals)
        read = readability(txn)

        def protect(
            snapshot: MemorySnapshotV2, *, reviewed: MemorySnapshotV2 | None = None,
        ) -> None:
            for quote in snapshot.quote_spans:
                # Requoting a retained assertion can add independent
                # support without changing any word of its first quote.
                # The current citation has already protected that overlap.
                if (reviewed is not None and snapshot.statement == reviewed.statement
                        and snapshot.anchors == reviewed.anchors and quote in reviewed.quote_spans):
                    continue
                if not _overlaps_any(quote, proposed.get(quote.evidence_id, ())):
                    continue
                keep = protected.setdefault(quote.evidence_id, set())
                # A retained citation that crosses the edge of a selected
                # clause owns the shared words at that edge. Two citations
                # of a single clause, on the other hand, may cover the same
                # approved detail. Their common envelope cannot veto it.
                own = quote.byte_start, quote.byte_end
                # A by-id preview partitions only the identical current
                # citation the shared-clause planner actually compared.
                claims = selected.get((quote.evidence_id, *own), ())
                accepted = (approved.get(quote.evidence_id, ()) if not shared_only
                            or reviewed is None and claims else ())
                if any(crosses_quote(quote, s, originals[quote.evidence_id], accepted,
                                     snapshot.statement)
                       for s in runs[quote.evidence_id]):
                    crossing.add(quote.evidence_id)
                    keep.add(own)
                    continue
                if accepted:
                    inside = [(a, b) for a, b in accepted
                              if quote.byte_start <= a and b <= quote.byte_end]
                    if inside:
                        keep.update(remaining([own], inside))
                        continue
                text = surface(originals[quote.evidence_id], quote)
                parts = bound_spans(snapshot.statement, text, quote, protect=True) if text else ()
                exact = bool(text and any(same_statement(claim, text) for claim in claims))
                # A two-sentence group may include a complete, separately
                # selected assertion beside the complete surviving one.
                # An alternative source alone cannot establish this split.
                if (not parts and exact and text and len(snapshot.quote_spans) == 2
                        and len(snapshot.support_groups) == 1
                        and len(snapshot.support_groups[0]) == 2
                        and read.p_group(snapshot.quote_spans, snapshot.support_groups[0])
                        and snapshot.time_expr.kind == "none"
                        and support_words(text).isdisjoint(support_words(snapshot.statement))):
                    a, b = snapshot.quote_spans
                    other = b if a == quote else a
                    row = originals[quote.evidence_id]
                    if (other.evidence_id == quote.evidence_id
                            and not _overlaps_any(other, proposed[quote.evidence_id])
                            and not row.get("speaker_entity") and row.get("role") == "user"
                            and independent_statement(snapshot, surface(row, other) or "")):
                        continue
                if not parts and text:
                    parts = (identity_support(snapshot, text, quote)
                             or attribute_support(snapshot, text, quote, selected))
                if not parts and text and len(snapshot.quote_spans) > 1:
                    named = recorded.get((quote.evidence_id, *own, snapshot.entity_id), ())
                    parts = referent_support(
                        snapshot, text, quote, originals[quote.evidence_id],
                        proposed[quote.evidence_id], exact=exact, named=named if claims else ())
                if not parts and text and names:
                    parts = role_support(snapshot, text, quote, names, proposed[quote.evidence_id])
                if (not parts and text and claims and any(
                        read.p_group(snapshot.quote_spans, group)
                        and all(not _overlaps_any(q, proposed.get(q.evidence_id, ()))
                                for q in (snapshot.quote_spans[i] for i in group))
                        for group in snapshot.support_groups)):
                    if text in claims:
                        parts = shared_words(snapshot.statement, text, quote)
                    elif (originals[quote.evidence_id].get("role") == "user"
                          and not originals[quote.evidence_id].get("speaker_entity")
                          and naming_assertion(claims, text)):
                        # This whole quote is exactly the selected role and
                        # name. The surviving fact has a separate support.
                        continue
                if parts:
                    keep.update((part.byte_start, part.byte_end) for part in parts)
                else:
                    keep.add(own)

        for place in citing:
            mid = index.items[place]["object_id"]
            if mid not in gone and mid not in edits:
                protect(index.snapshot(place))
        for item, head in zip(index.items, index.heads, strict=True):
            mid = item["object_id"]
            if head is None or mid in gone or mid in edits or mid in earlier:
                continue
            version = head
            while version["previous_revision_id"] is not None:
                prior = txn.get("revision", version["previous_revision_id"])
                if prior is None or prior["version"] < (item.get("history_from") or 1):
                    break
                if not proposed.keys().isdisjoint(prior["evidence_ids"]):
                    protect(MemorySnapshotV2.model_validate(prior["snapshot"]),
                            reviewed=MemorySnapshotV2.model_validate(head["snapshot"]))
                version = prior

        def losses(span: QuoteSpanV1) -> Iterator[QuoteSpanV1]:
            # A newly exposed separator belongs with the retained text. Trim
            # only the edges made by subtraction, independently for each run.
            original = span.byte_start, span.byte_end
            for low, high in remaining([original], protected.get(span.evidence_id, ())):
                if (low, high) == original:
                    yield span
                    continue
                piece = span.model_copy(update={"byte_start": low, "byte_end": high})
                text = surface(originals[span.evidence_id], piece)
                # A clipped fragment containing only separators cannot stand
                # for the words that were just protected.
                if not text or not any(c.isalnum() for c in text):
                    continue
                start = high - len(text.lstrip().encode()) if low > span.byte_start else low
                end = low + len(text.rstrip().encode()) if high < span.byte_end else high
                if start < end:
                    yield span.model_copy(update={"byte_start": start, "byte_end": end})

        candidates = (span for key, parts in proposed.items()
                      for span in (runs[key] if key in crossing else parts))
        bounded = tuple(dict.fromkeys(part for span in candidates for part in losses(span)))
        # Use the writer's own representation at capacity. Never widen a mask to
        # fit, or promise the loss of an interval the row cannot actually hold.
        limits: dict[str, list[tuple[int, int]]] = {}
        for key, parts in proposed.items():
            row = originals[key]
            if len(parts) + len(row["withheld_spans"]) + len(
                    protected.get(key, ())) <= MAX_WITHHELD_SPANS:
                continue
            image = withheld_row(row, ((s.byte_start, s.byte_end) for s in bounded
                                       if s.evidence_id == key), reason="forgotten",
                                 run_id=txn.run_id, seal=self._writer.withheld_seal)
            limits[key] = merged_ranges(image or row)
        return tuple(s for s in bounded if s.evidence_id not in limits or _within(
            s, limits[s.evidence_id]))

    def _within_consent(
        self, scope: ScopeV1, consent: ConsentV1, intent: ForgetIntentV1,
        planned: _AdmissionPlan, now: int,
    ) -> _AdmissionPlan:
        """Refuse an admission whose plan is larger than its consent, before any write, and
        give it exactly the consented bytes.

        Every memory the fence takes, including a hidden one, must be a whole item.
        Bind each edit to the judged revision and project the proposed masks onto the
        approved source intervals, subtracting the support of retained memories.

        Raises:
            QuoteMemError: ``consent_exceeded``; ``operation_conflict`` for a moved head.
        """
        txn = self._open_txn(scope, None, now)
        whole, worded = consent.whole(), consent.reworded()
        taken = {*planned.chain, *planned.replacers}
        if taken - whole:
            raise PlanExceeds("consent_exceeded",
                              "The forget would take a memory its consent does not name")
        if not set(planned.reworded) <= worded.keys() | consent.versions():
            raise PlanExceeds("consent_exceeded",
                              "The forget would reword a memory its consent does not name")
        touched = {*taken, *planned.reworded,
                   *(edit.memory_id for edit in intent.rewordings
                     if self._reads(edit.memory_id) != worded.get(edit.memory_id)),
                   *(memory for memory in consent.versions() if not self._told_from_head(memory)),
                   *(() if intent.memory_id is None else (intent.memory_id,))}
        ranges: dict[str, list[tuple[int, int]]] = {}
        for span in consent.sources:
            ranges.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        refused: dict[str, list[QuoteSpanV1]] = {}
        exact: set[str] = set()
        told = self._unit_bytes(scope, consent, refused=refused, exact=exact) if whole else {}
        for item in consent.items:
            stored = txn.get("item", item.memory_id)
            if stored is None:
                continue
            if item.memory_id in touched and stored["current_revision_id"] != item.revision_id:
                raise QuoteMemError("operation_conflict",
                                    "A memory changed since its consent was given")
            # A byte limit on a whole item covers every revision. An older
            # citation is not permission to extend the accepted range.
            if (item.part != PART_WHOLE or item.memory_id in exact
                    or item.memory_id not in touched):
                continue
            # A sentence its unit names no byte of is somebody else's, who bears the same name.
            mine = told.get(item.memory_id, ())
            theirs = [quote for quote in self._head_quotes(txn, item.memory_id)
                      if mine and not _overlaps_any(quote, mine)]
            # A previous version can own a separate sentence that every vote left alone.
            # Other revisions still go with a whole memory, including a repeat of the head.
            earlier = refused.get(item.memory_id, [])
            for row in self._revisions(txn, item.memory_id):
                if intent.local_only and row["object_id"] != item.revision_id:
                    continue
                snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
                for quote in snapshot.quote_spans:
                    if quote in theirs or (_overlaps_any(quote, earlier)
                                           and not _overlaps_any(quote, mine)):
                        continue
                    ranges.setdefault(quote.evidence_id, []).append(
                        (quote.byte_start, quote.byte_end))
        spans = [span.model_copy(update={"byte_start": max(span.byte_start, start),
                                         "byte_end": min(span.byte_end, end)})
                 for span in planned.spans for start, end in ranges.get(span.evidence_id, ())
                 if max(span.byte_start, start) < min(span.byte_end, end)]
        # A direct confirmation may carry only the whole item's id. The
        # record already placed its detail, even when the dry plan of the
        # whole would cut the words on either side of that detail.
        for mid in exact & touched & whole:
            spans.extend(s for s in told[mid] if s in consent.sources)
        if not all(_within(span, ranges.get(span.evidence_id, ()))
                   for span in intent.restating_spans):
            raise PlanExceeds("consent_exceeded",
                              "The forget would withhold bytes its consent does not name")
        named = {(span.evidence_id, span.byte_start, span.byte_end): span
                 for span in (*spans, *intent.restating_spans)}
        # A sentence cut to its own words by the plan and named whole by the consent goes once.
        bounded = tuple(named[key] for key in sorted(named) if not any(
            other != key and other[0] == key[0] and other[1] <= key[1] and key[2] <= other[2]
            for other in named))
        # A journal restores the placeholders already substituted at export.
        # These exact markers contain no surviving source words.
        restoring = (consent.admin_kind == "replay" and not consent.items and all(
            self._span_text(span) == WITHHELD_MARKER for span in bounded))
        if consent.admin_kind not in ("user", "conversation") and not restoring:
            bounded = self._surviving_sources(
                txn, bounded, touched & whole, {edit.memory_id for edit in intent.rewordings},
                consent.versions(), agreed=consent.sources)
        if (intent.memory_id is None and not bounded and not intent.seed_only
                and not consent.versions()):
            raise PlanExceeds("consent_exceeded", "No selected source interval can be withheld")
        return replace(planned, spans=bounded)

    def footprint(
        self, scope: ScopeV1, target: ItemRef, *, rewording: ForgetRewordV1 | None = None,
        sources: Sequence[QuoteSpanV1] = (),
    ) -> Footprint:
        """What forgetting one target would change, from the admission's own plan
        (`_plan_of`) on the rows as they are. Writes nothing, reads no text of a request and
        takes no vote: the unit builder puts everything it names under the target's number,
        and a consent that names all of it is exactly what the admission then accepts.

        A ``whole`` target gives the memories its chain and its replacers take with it, the
        bytes it withholds (``sources``, sentences judged to restate it, planned with it), the
        past memories that lose the update proving their end and the ones that would show again
        (``appears``): the admission takes those along when the consent names them. A
        ``reword`` target gives the memory with the digest of ``rewording``'s statement, a
        ``versions`` target the memory with the quotes only its earlier versions cite. A plan
        that cannot run gives its reason code in ``refused``.
        """
        writer = self._writer
        with writer.write_scope():
            try:
                item, head = self._current(scope, target.memory_id)
                if item["current_revision_id"] != target.revision_id:
                    return Footprint(target, refused="operation_conflict")
                own = (target.memory_id, target.revision_id)
                if target.part != PART_WHOLE:
                    if rewording is None:
                        return Footprint(target, versions=(target.memory_id,),
                                         sources=self._earlier_quotes(target.memory_id, head))
                    return Footprint(target, reworded=(
                        (*own, statement_digest(rewording.statement)),))
                txn = self._open_txn(scope, None, self._clock())
                plan = self._plan_of(
                    scope, txn, head, restating=self._restating(scope, sources), seed=None,
                    words=(), allowed=frozenset(), takes_names=True, voted=True)
                planned = (target.memory_id, *plan.chain, *plan.replacers)
                along, back, against = self._reached(scope, planned, txn.now)
                taken = dict.fromkeys((*planned, *along))
                heads: list[tuple[str, str]] = []
                ended: dict[str, None] = {}
                for memory_id in taken:
                    row = txn.get("item", memory_id)
                    if row is None:
                        continue
                    heads.append((memory_id, row["current_revision_id"]))
                    for version in self._revisions(txn, memory_id):
                        for link in self._links_of(txn, version["object_id"]):
                            if (link["link_type"] == "supersedes" and link["relation"] == "update"
                                    and link["target_key"] not in {*taken, *back}):
                                ended[link["target_key"]] = None
                return Footprint(target, taken=tuple(heads), sources=tuple(plan.spans),
                                 ended=tuple(ended), appears=tuple(back.items()),
                                 contradicts=tuple(against.items()))
            except QuoteMemError as error:
                return Footprint(target, refused=error.code)

    def told_of(self, scope: ScopeV1, span: QuoteSpanV1,
                seed: ForgetSeedV1) -> tuple[QuoteSpanV1, ...]:
        """The bytes a forget of one sentence alone would withhold under ``seed``: less what a
        memory that stays quotes for a fact of its own (`plan_stating`). Writes nothing."""
        writer = self._writer
        with writer.write_scope():
            plan = self._plan_of(
                scope, self._open_txn(scope, None, self._clock()), None, restating=(span,),
                seed=seed, words=(), allowed=frozenset(), voted=True)
        return tuple(part for part in plan.spans if part.evidence_id == span.evidence_id)

    def carry_out(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, consent: ConsentV1,
        rewordings: Sequence[ForgetRewordV1] = (), seed: ForgetSeedV1 | None = None,
        enforces: int | None = None, naming: ForgetSeedV1 | None = None,
        requests: Sequence[ContentBindingDigest] = (),
        bundles: Mapping[str, ForgetSeedV1] | None = None,
    ) -> Carried:
        """Admit and run one consent: its whole items go in one forget, under one fence and
        to one end, so a death leaves all of them or none (`joined` says when there are more
        forgets than one). An item whose head this consent's own forgets wrote is taken at that
        head (`_renewed`); one anybody else changed is refused.

        The first forget that runs also withholds the consent's sources (as sentences
        restating it), writes ``rewordings`` and tombstones ``naming``. When no whole item ran
        and sources, rewordings or earlier versions are left, one forget of the sources runs
        under ``seed``; of earlier versions alone it needs none, the oldest wording stands
        for it. A whole item an earlier forget
        of the list already took counts as done. One of ``bundles``, which also tells another
        fact, is tombstoned by its seed there and not by its own statement. A forget the
        admission refuses changes nothing and is reported in ``refused`` with its reason code;
        the others still run.
        """
        writer = self._writer
        refused: list[tuple[ItemRef, str]] = []
        receipts: list[str] = []
        first = True
        rewordings = tuple(edit for edit in self._consented_wordings(scope, consent, rewordings)
                           if self._supported_edit(scope, edit, consent))
        blocked = consent.reworded().keys() - {edit.memory_id for edit in rewordings}
        linked: dict[int, set[str]] = {}
        by_item = self._unit_bytes(scope, consent, linked=linked)
        whole = {item.memory_id: item for item in consent.items if item.part == PART_WHOLE}

        def retry(reason: str) -> Carried:
            return self._retry_numbers(scope, consent, linked, blocked, reason, lambda sub:
                self.carry_out(scope, grant, session_id=session_id, consent=sub,
                               rewordings=rewordings, enforces=enforces, requests=requests,
                               bundles=bundles))

        if blocked and consent.admin_kind is None:
            return retry("consent_exceeded")

        def selected(group: Collection[str], *, include_common: bool) -> tuple[QuoteSpanV1, ...]:
            # On a retry no earlier refused or later independent item may lend its bytes.
            excluded = blocked | (whole.keys() - set(group))
            protect = [s for mid in excluded for s in by_item.get(mid, ())]
            own = [s for mid, parts in by_item.items() if mid not in excluded
                   and (first or mid in group) for s in parts]
            return tuple(s for s in consent.sources if (include_common or s in own)
                         and not _overlaps_any(s, protect))

        seeds, current = bundles or {}, consent
        groups = joined([memory for memory in whole if writer.get_row("item", memory)], seeds)
        while groups:
            group = groups.pop(0)
            try:
                current = self._renewed(scope, current)
                heads = {memory: item.revision_id for memory in group
                         if writer.get_row("item", memory) is not None
                         for item in current.item(memory) if item.part == PART_WHOLE}
                if not heads:
                    continue
                memory_id, *rest = heads
                prepared = self.prepare(
                    scope, grant, session_id=session_id, memory_id=memory_id,
                    expected_revision_id=heads[memory_id], enforces=enforces, consent=current,
                    companions=[heads[memory] for memory in rest],
                    seed=seeds.get(memory_id), restating=selected(
                        heads, include_common=first and not blocked),
                    rewordings=rewordings if first else (), requests=requests,
                    asked=self._asked_names(scope, consent, list(heads.values())),
                    naming=naming if first else None)
                outcome = self.forget(
                    scope, grant, session_id=session_id, memory_id=memory_id,
                    expected_revision_id=heads[memory_id],
                    expected_content_hash=prepared.expected_content_hash,
                    intent=prepared.intent_key)
            except QuoteMemError as error:
                if error.code not in _CONSENT_REFUSALS:
                    raise
                if first and consent.admin_kind is None:
                    return retry(error.code)
                if len(group) > 1:
                    # One of them is refused: each alone says which, and the others still go.
                    groups[:0] = [[memory] for memory in group]
                else:
                    refused.append((whole[group[0]], error.code))
                continue
            first = False
            receipts.append(outcome.receipt_ref)
        kept = {item.memory_id for item, _ in refused}
        done = [item for memory, item in whole.items() if memory not in kept]
        worded = [item for item in consent.items if item.part != PART_WHOLE]
        told = by_item
        sources = selected((), include_common=not blocked and not refused)
        if worded and all(self._stands(item, told) for item in worded) and not any(
                self._still_read(span) for span in sources):
            first = False  # carried out before: the same list again writes nothing
        if first and (sources or rewordings or consent.versions()):
            try:
                earlier = self._earlier_versions(consent)
                if seed is None:
                    # A wording that goes is tombstoned anyway: it stands for the rest.
                    seed = self._left_wording(
                        [version.snapshot for version in earlier], rewordings)
                if seed is None or not (sources or (earlier and not rewordings)):
                    raise PlanExceeds("consent_exceeded",
                                      "Sentences are forgotten under a seed")
                spans = self.prepare_spans(
                    scope, grant, session_id=session_id, spans=sources, seed=seed,
                    enforces=enforces, rewordings=rewordings, requests=requests,
                    naming=naming, consent=consent,
                ) if sources else self.prepare_seed(
                    scope, grant, session_id=session_id, seed=seed, requests=requests,
                    consent=consent, sources=sorted({
                        span.evidence_id for version in earlier
                        for span in version.snapshot.quote_spans}))
                outcome = self.forget_spans(scope, grant, session_id=session_id,
                                            intent=spans.intent_key)
            except QuoteMemError as error:
                if error.code not in _CONSENT_REFUSALS:
                    raise
                if not done and not receipts and consent.admin_kind is None and len(linked) > 1:
                    return retry(error.code)
                refused.extend((item, error.code) for item in worded)
                actual = self._changed(scope, consent)
                return Carried(tuple(done), tuple(refused), tuple(receipts), actual.withheld,
                               complete=bool(done) and not refused and not any(
                                   self._still_read(s) for s in consent.sources), changed=actual)
            receipts.append(outcome.receipt_ref)
        for item in worded:
            # The rows say whether it was done, not that a forget ran.
            if self._stands(item, told):
                done.append(item)
            else:
                refused.append((item, "not_written"))
        # A turn sent again after the process died finds its forgets done: their receipts are
        # this carry-out's, so whatever follows a forget still follows it.
        receipts = receipts or self._earlier_receipts(scope, consent)
        actual = self._changed(scope, consent)
        return Carried(tuple(done), tuple(refused), tuple(receipts), actual.withheld,
                       complete=not refused and not any(
                           self._still_read(span) for span in consent.sources),
                       changed=actual)

    def _retry_numbers(
        self, scope: ScopeV1, consent: ConsentV1, linked: Mapping[int, Set[str]],
        blocked: Set[str], reason: str, submit: Callable[[ConsentV1], Carried],
    ) -> Carried:
        """A smaller approved number can run independently after a failed dry run.

        Reopen each selection through its record. It receives no shared seed and can
        only narrow the original IDs, wordings and source bounds. A number is atomic.
        """
        try:
            verify(self._writer, scope, consent)
        except QuoteMemError as error:
            if error.code != "consent_refused":
                raise
            return Carried(refused=tuple((i, error.code) for i in consent.items), complete=False)
        records = ForgetRequests(self._writer, self._clock)
        completed: list[ItemRef] = []
        failures: list[tuple[ItemRef, str]] = []
        applied: list[str] = []
        all_ids = {item.memory_id for item in consent.items}
        remaining_ids = set(all_ids)
        for number, ids in linked.items():
            if ids == all_ids or ids & blocked or not ids <= remaining_ids:
                continue
            members = [item for item in consent.items if item.memory_id in ids]
            try:
                narrower = records.consent(scope, consent.request.rsplit(":", 1)[1], [number])
                current_items = self._renewed(scope, consent).items
                approved = [i for i in current_items if i.memory_id in ids]
                if len(approved) != len(narrower.items) or any(
                        item not in approved for item in narrower.items):
                    failures.extend((item, "operation_conflict") for item in members)
                    remaining_ids -= ids
                    continue
                if any(s not in consent.sources for s in narrower.sources):
                    continue
                one = submit(narrower)
            except QuoteMemError as error:
                if error.code not in _CONSENT_REFUSALS:
                    raise
                failures.extend((item, error.code) for item in members)
            else:
                completed.extend(one.done)
                failures.extend(one.refused)
                applied.extend(one.receipts)
            remaining_ids -= ids
        failures.extend((item, reason) for item in consent.items
                        if item.memory_id in remaining_ids)
        actual = self._changed(scope, consent)
        return Carried(tuple(completed), tuple(failures), tuple(dict.fromkeys(applied)),
                       actual.withheld,
                       complete=not failures and not any(
                           self._still_read(s) for s in consent.sources), changed=actual)

    def _earlier_receipts(self, scope: ScopeV1, consent: ConsentV1) -> list[str]:
        """The receipts of the forgets the consent's request already ran to their end."""
        record = ForgetRequests(self._writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1])
        if record is None or not record.runs:
            return []
        reader, prefix = self._writer.indexed_reader(), f"intent:{scope.scope_id}:"
        found: list[str] = []
        after = prefix
        while True:
            page = reader.forget_intents(after=after, limit=MAX_PAGE_SIZE)
            for row in page:
                after = str(row["key"])
                if not after.startswith(prefix):
                    return found
                given = row["value"].get("consent")
                if given and given["request"] == consent.request and self.finished(
                        scope, intent := ForgetIntentV1.model_validate(row["value"])):
                    found.append(self._outcome(str(intent.controller_run_id)).receipt_ref)
            if len(page) < MAX_PAGE_SIZE:
                return found

    def _left_wording(self, earlier: Sequence[MemorySnapshotV2],
                      rewordings: Sequence[ForgetRewordV1]) -> ForgetSeedV1 | None:
        """The seed of a forget of earlier versions or wordings alone: an earlier version's
        statement, else what a reworded memory said last before its consented wording."""
        for wording in rewordings if not earlier else ():
            said = [row for row in self._pages(RevisionRows(memory_id=wording.memory_id))
                    if row["snapshot"]["statement"] and row["snapshot"]["statement_digest"]
                    != statement_digest(wording.statement)]
            if said:
                earlier = [MemorySnapshotV2.model_validate(
                    max(said, key=lambda row: row["version"])["snapshot"])]
                break
        return None if not earlier else ForgetSeedV1(
            statement=earlier[0].statement, embedding=earlier[0].embedding,
            embedding_space=earlier[0].embedding_space, entity_id=earlier[0].entity_id)

    def _asked_names(self, scope: ScopeV1, consent: ConsentV1, revisions: Sequence[str],
                     ) -> list[ContentBindingDigest]:
        """A refused detail protects only the going name terms its own stored span contains."""
        going = ForgetShadowTerms()
        for row in self._writer.get_rows("revision", list(revisions)):
            if row is not None:
                going = going | shadow_terms(row["snapshot"]["statement"],
                                             row["snapshot"]["keywords"])
        kept = self._refused_names(scope, consent, going.names)
        return [self._writer.bind_content(SHADOW_PURPOSE, name)
                for name in sorted(going.names - kept)] if kept else []

    def _refused_names(
        self, scope: ScopeV1, consent: ConsentV1, names: frozenset[str],
    ) -> frozenset[str]:
        """Only names contained in a unanimously refused span stay outside the name shadow."""
        if not names:
            return frozenset()
        record = ForgetRequests(self._writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1])
        forms: set[str] = set()
        for unit in () if record is None else record.units:
            if unit.now is None or unit.change == PART_WHOLE or not unit.votes or any(
                    vote != VOTE_NOT_ASKED for vote in unit.votes):
                continue
            raw = unit.now.encode()
            forms.update([raw[low:high].decode() for low, high in unit.details]
                         or left_out(unit.now, unit.after or ""))
        return frozenset(name for name in names if any(token_contained(name, form)
                                                       for form in forms))

    def refuted(self, scope: ScopeV1, memory_ids: Sequence[str]) -> list[tuple[str, str, str]]:
        """The memories these corrected or retracted, with the head and statement of each: they
        go along, so a wrong fact never shows again when its correction is forgotten."""
        with self._writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            links = self._links(txn)

            def wrong(current: str) -> Iterator[CorrectionEdge]:
                return (edge for edge in links(current) if edge.relation != "update")

            found = dict.fromkeys(memory for chosen in memory_ids
                                  for memory in correction_chain(chosen, wrong))
            # A correction of what was links its fact another way: the dry run names that one.
            back = self._reached(scope, dict.fromkeys((*memory_ids, *found)), txn.now)[1]
            rows = [(memory, txn.get("item", memory)) for memory in found | dict.fromkeys(back)
                    if memory not in memory_ids and not self._listed_by_any(
                        scope, (memory,), txn.now)]
            heads = [(memory, txn.get("revision", item["current_revision_id"]))
                     for memory, item in rows if item is not None]
            return [(memory, head["object_id"], head["snapshot"]["statement"])
                    for memory, head in heads if head is not None]

    def _unit_bytes(self, scope: ScopeV1, consent: ConsentV1, *,
                    refused: dict[str, list[QuoteSpanV1]] | None = None,
                    exact: set[str] | None = None,
                    linked: dict[int, set[str]] | None = None,
                    ) -> dict[str, tuple[QuoteSpanV1, ...]]:
        """By memory, the consented bytes of the units of the request's record that change it."""
        record = ForgetRequests(self._writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1])
        found: dict[str, tuple[QuoteSpanV1, ...]] = {}
        for unit in () if record is None else record.units:
            if refused is not None and unit.change == PART_VERSIONS and unit.votes and all(
                    vote == VOTE_NOT_ASKED for vote in unit.votes):
                refused.setdefault(unit.row, []).extend(unit.sources)
            if unit.item is not None and any(
                    (item.part, item.after_digest) == (unit.item.part, unit.item.after_digest)
                    for item in consent.item(unit.item.memory_id)):
                found[unit.item.memory_id] = (*found.get(unit.item.memory_id, ()), *unit.sources)
                if exact is not None and unit.exact_sources:
                    exact.add(unit.item.memory_id)
                if linked is not None:
                    linked.setdefault(unit.n, set()).add(unit.item.memory_id)
        return found

    def _stands(self, item: ItemRef, told: Mapping[str, Sequence[QuoteSpanV1]]) -> bool:
        """Whether a reworded or ``versions`` item is done by the rows: its wording stands, or
        its history starts at its head, and no byte its units name is readable."""
        return (self._told_from_head(item.memory_id) if item.part == PART_VERSIONS
                else self._reads(item.memory_id) == item.after_digest) and not any(
                    self._still_read(span) for span in told.get(item.memory_id, ()))

    def _still_read(self, span: QuoteSpanV1) -> bool:
        """Whether any of these bytes is readable in its stored message."""
        row = self._writer.get_row("evidence", span.evidence_id)
        return row is not None and row["state"] == "active" and any(remaining(
            ((span.byte_start, span.byte_end),),
            tuple((held["byte_start"], held["byte_end"]) for held in row["withheld_spans"])))

    def _renewed(self, scope: ScopeV1, consent: ConsentV1) -> ConsentV1:
        """The consent with each item at the head its own forgets wrote.

        A forget that drops a forgotten keyword from a memory the same consent names writes
        that memory a new head. Such a head says what was judged, and every version between
        the judged one and it was written by a Run the consent's record names. A head with any
        other origin stays unnamed, so the admission refuses the item."""
        writer = self._writer
        record = ForgetRequests(writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1])
        runs = frozenset[str]() if record is None else frozenset(record.runs)
        moved: dict[str, str] = {}
        for item in consent.items if runs else ():
            stored = writer.get_row("item", item.memory_id)
            head = None if stored is None else writer.get_row(
                "revision", stored["current_revision_id"])
            judged = writer.get_row("revision", item.revision_id)
            if head is None or judged is None or head["object_id"] == item.revision_id or (
                    head["snapshot"]["statement_digest"]
                    != judged["snapshot"]["statement_digest"]):
                continue
            version: Row | None = head
            while version is not None and version["object_id"] != item.revision_id and (
                    version["origin_run_id"] in runs):
                before = version["previous_revision_id"]
                version = None if before is None else writer.get_row("revision", before)
            if version is not None and version["object_id"] == item.revision_id:
                moved[item.memory_id] = head["object_id"]
        return consent if not moved else renewed(writer, scope, consent, moved)

    def _changed(self, scope: ScopeV1, consent: ConsentV1) -> ForgetChangedV1:
        """What every finished forget of the consent's request changed for a reader."""
        record = ForgetRequests(self._writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1])
        return ForgetChangedV1() if record is None or record.changed is None else record.changed

    def _consented_wordings(
        self, scope: ScopeV1, consent: ConsentV1, given: Sequence[ForgetRewordV1],
    ) -> tuple[ForgetRewordV1, ...]:
        """The rewordings a consent names: the one ``given`` that says the consented text, else
        one made of the text the request's record keeps for that item, its vector from the
        remainders' embedder. An item without either has none here."""
        stated = {wording.memory_id: wording for wording in given
                  if consent.reworded().get(wording.memory_id)
                  == statement_digest(wording.statement)}
        wanted = consent.reworded().keys() - stated.keys()
        if consent.admin_kind is not None:
            # The store takes a later change of a memory back: it says again what one of its
            # own versions said, on that version's quotes.
            for memory_id in wanted:
                if (wording := self._version_saying(
                        memory_id, str(consent.reworded()[memory_id]))) is not None:
                    stated[memory_id] = wording
            wanted -= stated.keys()
        record = ForgetRequests(self._writer, self._clock).load(
            scope, consent.request.rsplit(":", 1)[1]) if wanted else None
        texts: dict[str, str] = {}
        for unit in () if record is None else record.units:
            if unit.item is not None and unit.item.memory_id in wanted and unit.after and (
                    statement_digest(text := canonical_statement(unit.after))
                    == consent.reworded()[unit.item.memory_id]):
                texts[unit.item.memory_id] = text
        if texts and self._embed_remainders is not None:
            space, vectors = self._embed_remainders(list(texts.values()))
            for (memory_id, text), vector in zip(texts.items(), vectors, strict=True):
                item = self._writer.get_row("item", memory_id)
                if item is not None:
                    stated[memory_id] = ForgetRewordV1(
                        memory_id=memory_id, base_digest=item["statement_digest"],
                        statement=text, embedding=list(vector), embedding_space=space)
        if len(stated) > 1 and not consent.admin_kind:
            self._bind_roles(scope, consent, stated)
        return tuple(stated[memory_id] for memory_id in sorted(stated))

    def _bind_roles(
        self, scope: ScopeV1, consent: ConsentV1, edits: dict[str, ForgetRewordV1],
    ) -> None:
        """An approved naming edit can establish the bearer of sibling substitutions.

        A name alone is insufficient. Require the same stored entity and name,
        and a unique relationship grounded in the selected naming revision.
        """
        roles: dict[tuple[str, str], set[str]] = {}
        names: dict[str, set[tuple[str, str]]] = {}
        for item in consent.items:
            edit = edits.get(item.memory_id)
            if edit is None:
                continue
            row = self._writer.get_row("revision", item.revision_id)
            if row is None or row["memory_id"] != item.memory_id:
                continue
            old = MemorySnapshotV2.model_validate(row["snapshot"])
            if not old.naming or old.statement_digest != edit.base_digest:
                continue
            keys = {(n.entity_id, name_norm(n.name)) for n in old.naming}
            names[item.memory_id] = keys
            pair = tie_of(old.statement)
            if pair is None or len(keys) != 1 or edit.statement == old.statement:
                continue
            key, = keys
            if key[1] == name_norm(pair[0]) and self._supported_edit(scope, edit, consent):
                roles.setdefault(key, set()).add(pair[1])
        for mid, keys in names.items():
            edit = edits[mid]
            if edit.tie is None and len(keys) == 1:
                options = roles.get(next(iter(keys)))
                if options and len(options) == 1:
                    role = next(iter(options))
                    if len(role) <= 256 and role.casefold() in edit.statement.casefold():
                        edits[mid] = edit.model_copy(update={"tie": role})

    def _version_saying(self, memory_id: str, digest: str) -> ForgetRewordV1 | None:
        """The wording an earlier version of a memory had, with its vector and its quotes."""
        item = self._writer.get_row("item", memory_id)
        found = [MemorySnapshotV2.model_validate(row["snapshot"])
                 for row in self._pages(RevisionRows(memory_id=memory_id))
                 if row["snapshot"]["statement_digest"] == digest]
        if item is None or not found:
            return None
        said = found[-1]
        return ForgetRewordV1(
            memory_id=memory_id, base_digest=item["statement_digest"], statement=said.statement,
            embedding=list(said.embedding), embedding_space=said.embedding_space,
            support=tuple(tuple(said.quote_spans[at] for at in group)
                          for group in said.support_groups), keywords=tuple(said.keywords))

    def _reads(self, memory_id: str) -> str | None:
        """The statement digest of a memory's head, None for a memory that is gone."""
        item = self._writer.get_row("item", memory_id)
        return None if item is None else str(item["statement_digest"])

    def _told_from_head(self, memory_id: str) -> bool:
        """Whether a memory's history tells no version before its current one."""
        item = self._writer.get_row("item", memory_id)
        head = None if item is None else self._writer.get_row(
            "revision", item["current_revision_id"])
        return item is None or head is None or (
            item.get("history_from") or 1) >= head["version"]

    def _earlier_quotes(self, memory_id: str, head: Row) -> tuple[QuoteSpanV1, ...]:
        """The quotes only a memory's earlier wordings cite: none shares a byte with a quote
        of its current version, which keeps its own."""
        kept = MemorySnapshotV2.model_validate(head["snapshot"]).quote_spans
        return tuple(dict.fromkeys(
            span for row in self._pages(RevisionRows(memory_id=memory_id))
            if row["snapshot"]["statement_digest"] != head["snapshot"]["statement_digest"]
            for span in MemorySnapshotV2.model_validate(row["snapshot"]).quote_spans
            if not _overlaps_any(span, kept)))

    def tombstone_stated(self, scope: ScopeV1, statement: str) -> bool:
        """Whether a tombstone of the scope states ``statement`` (a canonical statement),
        under any entity."""
        with self._writer.write_scope():
            return next(iter(self._pages(TombstoneRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                statement_digest=statement_digest(statement)))), None) is not None

    def forget_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, intent: str,
    ) -> ForgetOutcome:
        """Admit a forget of sentences (`prepare_spans`), or of a seed alone
        (`prepare_seed`), run its phases, return its receipt.

        Reads withhold the sentences from the moment the confirmation is received with a
        current intent until it ends (`quotemem.store.erasure_gate`), also while it waits."""
        with self._withheld(scope, grant, intent, None, session_id=session_id), \
                self._turn(scope, user_request()) as deadline:
            prefilled, values = self._prefill(scope, intent, None)
            controller = self._admit_in_turn(scope, deadline, lambda: self._admit(
                scope, grant, session_id=session_id, memory_id=None, expected_revision_id=None,
                expected_content_hash=None, intent=intent,
                gate_forms={key: item[2] for key, item in values.items()},
            ))
            note_admitted()
            return self._run(scope, controller, prefilled, values)

    def preview(
        self, scope: ScopeV1, memory_ids: Sequence[str], *,
        restating: Sequence[QuoteSpanV1] = (), seed: ForgetSeedV1 | None = None,
        bundled: Set[str] = frozenset(), words: Sequence[str] = (), cascade: bool = False,
        allowed: Set[str] | None = None, rewordings: Sequence[ForgetRewordV1] = (),
    ) -> list[tuple[str, bool]]:
        """The readable memories outside ``memory_ids``, current or past, a plan may leave
        unreadable: ``preview_plan``'s first part."""
        return self.preview_plan(scope, memory_ids, restating=restating, seed=seed,
                                 bundled=bundled, words=words, cascade=cascade,
                                 allowed=allowed, rewordings=rewordings)[0]

    def preview_plan(
        self, scope: ScopeV1, memory_ids: Sequence[str], *,
        restating: Sequence[QuoteSpanV1] = (), seed: ForgetSeedV1 | None = None,
        bundled: Set[str] = frozenset(), words: Sequence[str] = (), cascade: bool = False,
        allowed: Set[str] | None = None, requests: Sequence[str] = (), modifier: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (),
        direct: Mapping[str, ForgetIntentV1] | None = None, listed: Set[str] | None = None,
    ) -> tuple[list[tuple[str, bool]], tuple[QuoteSpanV1, ...]]:
        """The readable memories outside ``memory_ids``, current or past, a plan may leave
        unreadable, and the spans the plans withhold.

        With ``direct``, each memory contributes its own confirmed nominations and
        restatements. No member's nomination may authorize another member's chain.
        Writes nothing. Each memory's forget is planned as admission plans it
        (``plan_stating``, the keeper paths a-f), the first with ``restating``; with no
        memory, the sentences alone under ``seed``. A memory any of whose
        readable support groups survives every plan, by meeting no withheld byte or as a
        group the plan keeps (whole, or requoted on its kept parts), stays readable; every
        other readable memory citing a withheld byte is returned, in id order, with whether
        a complete forget then forgets it too (``StatementForget._cascade``): every quote of it
        lies in what the plans withhold, or, for a bare naming memory that is the forgotten
        facts' residue (``bare_name_stays``), in that or what the targets quote. Privacy
        compensation may still requote one
        of them on an earlier version, so the list is what may happen, not less: the
        confirmation reports what did (``StatementForget.confirm_report``). A ``bundled``
        memory is planned as forgotten for the user's ``words`` (``_chain_parts``). A group
        two plans withhold bytes of survives only when each of them keeps it. With
        ``cascade`` (a complete forget by statement's confirmation forgets what is left known
        only from the forget, ``StatementForget._cascade``), a readable bare naming memory
        every quote of which lies in what the plans withhold or the forgotten memories quote
        is returned as forgotten too, so the prepare names it, unless its name stays for the
        user's ``requests`` (``bare_name_stays``). With ``modifier`` the forget is of a
        modifier alone (``ForgetOwner.prepare``'s ``modifier_only``). A readable head a
        target's forget refutes (``_chain_parts``) is returned as forgotten too. A memory
        the plan rewords (``rewordings``) stays readable, and is no such memory. With
        ``listed`` the plan is the one a forget bound to that list runs (``listing``): a
        replacer or a bare name outside it is left, so neither is returned.
        """
        writer = self._writer
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            withheld: dict[str, list[tuple[int, int]]] = {}
            forgotten_all: set[str] = set()
            refuted_all: set[str] = set()
            planned = self._plans(scope, txn, memory_ids, restating=restating, seed=seed,
                                  bundled=bundled, words=words, allowed=allowed,
                                  rewordings=rewordings, modifier=modifier, direct=direct,
                                  listed=listed)
            for memory_id, plan in planned:
                if memory_id is not None:
                    forgotten_all.update((memory_id, *plan.chain))
                    refuted_all.update(set(plan.chain) - set(plan.replacers))
            # A memory the plan rewords stays readable under its new wording.
            reworded = {memory for _, plan in planned for memory in plan.rewords}
            wordings = {wording.memory_id: wording for wording in rewordings}
            # Every plan is read with all the targets gone, as the last of the confirmation's
            # forgets runs: a target keeps nothing for another (each one's forget, run while
            # the other is alive, keeps its words for it, and the other's forget then withholds
            # them), so what the plans withhold together is never less than what the forgets
            # one after another withhold. Nor does a memory the plans leave unreadable keep
            # anything: the forgets, and the cascade's after them, each run on what the ones
            # before it left, so the plans are read again without it until none is lost anew.
            facts: list[ForgottenFact] = []
            told: list[str] = []
            told_vectors: list[tuple[tuple[float, ...], str]] = []
            forgotten_names: set[str] = set()
            forgotten_quotes: list[QuoteSpanV1] = []
            forgotten_heads: list[MemorySnapshotV2] = []
            for memory_id in forgotten_all:
                item = writer.get_row("item", memory_id)
                head = None if item is None else writer.get_row(
                    "revision", item["current_revision_id"])
                if head is not None:
                    forgotten_head = MemorySnapshotV2.model_validate(head["snapshot"])
                    facts.append((forgotten_head.statement, forgotten_head.entity_id,
                                  forgotten_head.about_entity_ids))
                    told.append(forgotten_head.statement)
                    told_vectors.append((tuple(forgotten_head.embedding),
                                         forgotten_head.embedding_space))
                    forgotten_names |= {entry.name for entry in given_naming(forgotten_head.naming)}
                    forgotten_quotes += forgotten_head.quote_spans
                    forgotten_heads.append(forgotten_head)
            read = readability(txn)

            def meets(group: tuple[QuoteSpanV1, ...],
                      ranges: Mapping[str, Sequence[tuple[int, int]]]) -> bool:
                return any(start < span.byte_end and span.byte_start < end
                           for span in group for start, end in ranges.get(span.evidence_id, ()))

            excluded: set[str] = set()
            lost: list[tuple[str, MemorySnapshotV2]] = []
            for _ in range(_PLAN_ROUNDS):
                planned = self._plans(scope, txn, memory_ids, restating=restating, seed=seed,
                                      bundled=bundled, words=words, allowed=allowed,
                                      rewordings=rewordings, modifier=modifier,
                                      gone=forgotten_all, excluded=excluded, direct=direct,
                                      listed=listed)
                # Each plan's own withheld bytes and kept groups: a group survives only when
                # every plan withholding a byte of it keeps it (one memory's forget may keep it,
                # the cascade's forget of another, quoting the same words, not).
                withheld = {}
                results: list[tuple[dict[str, list[tuple[int, int]]],
                                    set[tuple[str, tuple[QuoteSpanV1, ...]]]]] = []
                for _, plan in planned:
                    mine: dict[str, list[tuple[int, int]]] = {}
                    for span in plan.spans:
                        withheld.setdefault(span.evidence_id, []).append(
                            (span.byte_start, span.byte_end))
                        mine.setdefault(span.evidence_id, []).append(
                            (span.byte_start, span.byte_end))
                    results.append((mine, set(plan.kept)))
                if not withheld:
                    return [], ()
                lost = []
                dependents: list[tuple[str, MemorySnapshotV2]] = []
                index = self._scope_index(txn, scope)
                for place in index.citing(withheld):
                    # A past memory the list shows is named too: the plan may leave it
                    # unreadable as well as a current one.
                    item, head = index.items[place], index.heads[place]
                    memory_id = item["object_id"]
                    if memory_id in forgotten_all or memory_id in reworded or (
                            item["lifecycle_state"] == "erased"):
                        continue
                    if head is None or not set(withheld).intersection(head["evidence_ids"]):
                        continue
                    snapshot = index.snapshot(place)
                    if not (read.p_mem(item["lifecycle_state"], snapshot)
                            if item["lifecycle_state"] == "active" else read.p_ver(snapshot)):
                        continue
                    groups = [tuple(snapshot.quote_spans[index] for index in group)
                              for group in snapshot.support_groups
                              if read.p_group(snapshot.quote_spans, group)]
                    if groups and not any(all(
                            (memory_id, group) in kept_here or not meets(group, mine)
                            for mine, kept_here in results) for group in groups):
                        lost.append((memory_id, snapshot))
                    elif groups and all(meets(group, withheld) for group in groups):
                        # Privacy compensation keeps it only if it can requote it
                        # on the planned parts.
                        dependents.append((memory_id, snapshot))
                if dependents:
                    trim = self._planned_trim(txn, read, scope, withheld, restating,
                                              [plan.cited for _, plan in planned],
                                              modifier=modifier)
                    lost += [(memory_id, snapshot) for memory_id, snapshot in dependents
                             if not trim(snapshot)]
                again = {memory_id for memory_id, _ in lost} - excluded
                if not again:
                    break
                excluded |= again
            if lost and seed is not None and detail_question(seed.statement) is not None:
                # When forgetting a detail, the deletion step requotes a dependent on the readable
                # rest of its quotes, as `_compensate` reads it, so the plan does not name it.
                spans = [span for _, plan in planned for span in plan.spans]
                texts = [_quoted_text(txn, span) for span in spans]
                withhold_spans(txn, spans, reason="forgotten", run_id=new_ulid())
                told_now = _Forgotten(
                    frozenset(word for text in texts if text for word in support_words(text)),
                    (*told, seed.statement), True,
                    frozenset(term for text in texts if text for term in fact_terms(text)),
                    (*told_vectors, (tuple(seed.embedding), seed.embedding_space)),
                    modifier=modifier)
                after = readability(txn)
                lost = [entry for entry in lost if None in texts or not _detail_requoted(
                    txn, after, entry[1], told_now)]
            covered = {evidence: list(ranges) for evidence, ranges in withheld.items()}
            # The sentences withheld as stating the fact cover a bare name quoted in them, as a
            # forgotten memory's quotes do (`StatementForget._leftovers`), and so do those.
            for span in (*self._restating(scope, restating), *forgotten_quotes):
                covered.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
            # Every memory the forget leaves readable, with the names and ties they give: what
            # a bare name's residue test reads (`bare_name_stays`). A memory the plans leave
            # unreadable tells no entity.
            unreadable = {memory_id for memory_id, _ in lost}
            left: list[tuple[str, MemorySnapshotV2]] = []
            index = self._scope_index(txn, scope)
            for place in index.everywhere():
                item, head = index.items[place], index.heads[place]
                memory_id = item["object_id"]
                if (memory_id in forgotten_all or memory_id in unreadable or head is None
                        or item["lifecycle_state"] != "active"):
                    continue
                snapshot = index.snapshot(place)
                if not read.p_ver(snapshot):
                    continue
                if memory_id in reworded and memory_id in wordings:
                    # It is read as its rewording leaves it, never as its old head told.
                    snapshot = reworded_view(snapshot, wordings[memory_id], lambda entity: [
                        str(row["name"]) for row in txn.names_of(entity)])
                left.append((memory_id, snapshot))
            about = {entity for _, snapshot in left if not naming_only(snapshot)
                     for entity in (snapshot.entity_id, *snapshot.about_entity_ids)}
            names = {entry.name for _, snapshot in [*left, *lost]
                     for entry in given_naming(snapshot.naming)}
            names |= forgotten_names
            tied = names_tied([*((snapshot.statement, snapshot.entity_id,
                                  snapshot.about_entity_ids) for _, snapshot in [*left, *lost]),
                               *facts])

            def residue(snapshot: MemorySnapshotV2, *, surviving: bool = False) -> bool:
                return naming_only(snapshot) and bool(snapshot.quote_spans) and all(
                    _within(span, covered.get(span.evidence_id, ()))
                    for span in snapshot.quote_spans) and not bare_name_stays(
                    snapshot, requests, names, facts, tied, told=snapshot.entity_id in about,
                    participant=surviving and any(event_participant(h, snapshot)
                                                  for h in forgotten_heads))

            # Forgotten as the cascade forgets it (`_leftovers`): a bare name that is the
            # forgotten facts' residue, any other memory only when every quote of it lies in
            # what is withheld. Else it stays unreadable.
            # A bare name the plan leaves without a readable byte, beside what a forgotten
            # memory quotes, goes whatever the forgotten statements show (`_leftovers` takes an
            # unreadable memory so): "A person is named Rowan." under "Rowan's nickname is
            # Ollie." when the name's bytes go too.
            found: list[tuple[str, bool]] = [
                (memory_id, (residue(snapshot) or all(
                    _within(span, withheld.get(span.evidence_id, ()))
                    for span in snapshot.quote_spans) and any(
                    span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
                    and other.byte_start < span.byte_end
                    for span in snapshot.quote_spans for other in forgotten_quotes))
                    if naming_only(snapshot) else all(
                    _within(span, withheld.get(span.evidence_id, ()))
                    for span in snapshot.quote_spans))
                for memory_id, snapshot in lost]
            if cascade:
                found += [(memory_id, True) for memory_id, snapshot in left
                          if memory_id not in reworded and residue(snapshot, surviving=True)
                          and (listed is None or memory_id in listed)]
            # The heads a target's forget refutes go with it, current or past: named so, as
            # the plans read them gone (a replacer keeps what it says of its own).
            along = refuted_all - set(memory_ids)
            index = self._scope_index(txn, scope)
            for place in index.everywhere() if along else ():
                row, head = index.items[place], index.heads[place]
                memory_id, state = row["object_id"], row["lifecycle_state"]
                if memory_id not in along or head is None or state == "erased":
                    continue
                snapshot = index.snapshot(place)
                if read.p_mem(state, snapshot) if state == "active" else read.p_ver(snapshot):
                    found.append((memory_id, True))
        return sorted(found), tuple(
            QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end)
            for evidence_id, ranges in sorted(withheld.items()) for start, end in sorted(ranges))

    def _plans(
        self, scope: ScopeV1, txn: TxnRows, memory_ids: Sequence[str], *,
        restating: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None, bundled: Set[str],
        words: Sequence[str], allowed: Set[str] | None,
        rewordings: Sequence[ForgetRewordV1] = (), modifier: bool = False,
        gone: Set[str] = frozenset(), excluded: Set[str] = frozenset(),
        direct: Mapping[str, ForgetIntentV1] | None = None, listed: Set[str] | None = None,
    ) -> list[tuple[str | None, _AdmissionPlan]]:
        """The plan of each memory's forget, as its admission plans it (`_plan_of`): the
        first withholding ``restating``, a ``bundled`` one for the user's ``words``, each
        rewording ``rewordings`` but its own memory, all of a ``modifier`` alone when the user
        asked that; with no memory, the sentences alone under ``seed``. A
        memory not in the scope has none. A preview reads each with the memories ``gone``
        forgotten too and no keeper of the ``excluded`` memories (``preview_plan``)."""
        writer = self._writer
        found: list[tuple[str | None, _AdmissionPlan]] = []
        for memory_id in memory_ids:
            item = writer.get_row("item", memory_id)
            if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                continue
            head = writer.get_row("revision", item["current_revision_id"])
            if head is None:
                continue
            cuts = () if found else restating
            nominees = allowed
            if direct is not None:
                intent = direct[memory_id]
                cuts = intent.restating_spans
                nominees = None if intent.allowed is None else frozenset(intent.allowed)
            found.append((memory_id, self._plan_of(
                scope, txn, head, restating=cuts, seed=None,
                words=words if memory_id in bundled else (), allowed=nominees,
                rewordings=tuple(row for row in rewordings if row.memory_id != memory_id),
                modifier=modifier, gone=gone, excluded=excluded, listed=listed)))
        if not found and restating and seed is not None:
            found.append((None, self._plan_of(
                scope, txn, None, restating=restating, seed=seed, words=(), allowed=allowed,
                rewordings=rewordings, excluded=excluded)))
        return found

    def keeps_readable(
        self, scope: ScopeV1, obligations: Sequence[KeepObligation], *,
        removed: Set[str], spans: Sequence[QuoteSpanV1], wordings: Sequence[ForgetRewordV1],
        retained: Sequence[tuple[str, str]] = (),
        claims: Sequence[MemorySnapshotV2] | None = None, seed: ForgetSeedV1 | None = None,
        restating: Sequence[QuoteSpanV1] = (), any_script: bool = True,
        modifier: bool = False, name_asked: bool = False, asked: Collection[str] = (),
        trim: bool = True,
    ) -> bool:
        """Apply the proposed byte edits and requotes to a disposable Writer transaction.

        Preview and admission use the same predicate. Nothing in this transaction is
        published. A second occurrence of the same word cannot pay for a lost quote.
        """
        if not (obligations or retained):
            return True
        versions = dict(retained)
        with self._writer.write_scope():
            txn = self._open_txn(scope, new_ulid(), self._clock())
            protected = {ob.memory_id for ob in obligations} | set(versions)
            if protected.intersection(removed):
                return False
            # A dependent can survive by requoting its unchanged assertion on
            # the supported remainder. Use the same operation as deletion, in
            # this disposable transaction, never for a selected or edited head.
            forgotten = None
            if retained and spans and trim and (removed or claims or seed):
                if claims is None:
                    claims = [MemorySnapshotV2.model_validate(head["snapshot"]) for mid in removed
                              if (item := txn.get("item", mid)) is not None
                              and (head := txn.get("revision", item["current_revision_id"]))]
                statements = [v.statement for v in claims]
                vectors = [(tuple(v.embedding), v.embedding_space) for v in claims]
                if seed is not None:
                    statements.append(seed.statement)
                    vectors.append((tuple(seed.embedding), seed.embedding_space))
                forgotten = self._trim_context(
                    txn, spans, restating, statements, vectors, any_script, modifier,
                    name_asked, asked, seed, wordings)
            if spans:
                withhold_spans(txn, spans, reason="forgotten", run_id=new_ulid())
            read = readability(txn)
            edits = {w.memory_id: w for w in wordings}
            for memory_id in protected:
                item = txn.get("item", memory_id)
                if item is None or (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    return False
                head = txn.get("revision", item["current_revision_id"])
                if head is None:
                    return False
                if memory_id in versions and head["object_id"] != versions[memory_id]:
                    return False
                group = [ob for ob in obligations if ob.memory_id == memory_id]
                edit = edits.get(memory_id)
                if edit is not None and edit.support:
                    if any(head["object_id"] != ob.revision_id for ob in group):
                        return False
                    head = requote_on(
                        txn, memory_id, version=head, support=edit.support,
                        keywords=edit.keywords, wording=edit,
                        policy_release_ref=self._policy_release_ref or head["policy_release_ref"])
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if not read.p_mem(item["lifecycle_state"], snapshot):
                    if (group or edit or forgotten is None
                            or snapshot.statement in forgotten.statements
                            or not any(s.evidence_id in head["evidence_ids"] for s in spans)
                            or not self._compensate(scope, txn, read, memory_id, forgotten,
                                                    forgotten.statements)):
                        return False
                    updated = txn.get("item", memory_id)
                    revised = updated and txn.get("revision", updated["current_revision_id"])
                    if not updated or not revised:
                        return False
                    kept = MemorySnapshotV2.model_validate(revised["snapshot"])
                    if (kept.statement != snapshot.statement or kept.entity_id != snapshot.entity_id
                            or not read.p_mem(updated["lifecycle_state"], kept)):
                        return False
                    continue
                surviving = [snapshot.quote_spans[i] for indices in snapshot.support_groups
                             if all(read.p_span(snapshot.quote_spans[j]) for j in indices)
                             for i in indices]
                for ob in group:
                    part, quote = ob.part, ob.part.quote
                    if (not quote or not ob.quoted_bytes or ob.bearer != snapshot.entity_id
                            or not token_contained(part.value, snapshot.statement)
                            or not read.p_span(quote)
                            or (_quoted_text(txn, quote) or "").encode() != ob.quoted_bytes
                            or not any(s.evidence_id == quote.evidence_id
                                       and s.byte_start <= quote.byte_start
                                       and s.byte_end >= quote.byte_end for s in surviving)):
                        return False
            return True

    def _guard_keeps(
        self, scope: ScopeV1, intent: ForgetIntentV1, plan: _AdmissionPlan,
        tombstoned: Sequence[ForgetVersionSelection], whole: Set[str],
    ) -> None:
        """Veto a changed or destructive plan before installing the erasure fence."""
        active = current_parts()
        if active is None:
            return
        obligations, retained = active[0].obligations, active[0].retained
        if not (obligations or retained):
            return
        protected = {ob.memory_id for ob in obligations} | {mid for mid, _ in retained}
        removed = set(plan.chain)
        if intent.memory_id is not None:
            removed.add(intent.memory_id)
        # The signed plan sends the same edit on every target. A previous
        # step may already have installed it. Only the exact bound revision
        # with that wording and support can discharge the edit. The surviving
        # head still has to pass the full post-state check below.
        pending = list(intent.rewordings)
        revisions = dict(retained)
        for wording in intent.rewordings:
            revision = revisions.get(wording.memory_id)
            if revision is None or wording.base_digest == statement_digest(wording.statement):
                continue
            head = self._writer.get_row("revision", revision)
            if not head or head["memory_id"] != wording.memory_id:
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            groups = tuple(tuple(snapshot.quote_spans[i] for i in g)
                           for g in snapshot.support_groups)
            if snapshot.statement == wording.statement and groups == wording.support:
                pending.remove(wording)
        if pending:
            # The prepare may be stale. Re-run wording admission against the
            # current transaction, including all support and tombstone checks.
            admitted = self.admit_rewordings(
                scope, [intent.memory_id] if intent.memory_id else [],
                restating=intent.restating_spans, seed=intent.seed,
                bundled=removed if intent.seed else frozenset(),
                words=[intent.seed.statement] if intent.seed else [],
                allowed=frozenset(intent.allowed or ()), modifier=intent.modifier_only,
                rewordings=pending, asked=frozenset(intent.asked))
            if any(w not in admitted for w in pending
                   if w.memory_id in protected):
                raise QuoteMemError("operation_conflict", "The kept quote changed")
        if not self.keeps_readable(
                scope, obligations, removed=removed, retained=retained,
                spans=plan.spans, wordings=pending,
                claims=[v.snapshot for v in tombstoned if v.revision_id not in whole],
                seed=intent.seed, restating=intent.restating_spans if intent.memory_id else (),
                any_script=plan.any_script, trim=not plan.sensitive,
                modifier=intent.modifier_only if intent.memory_id else False,
                name_asked=intent.name_asked, asked=intent.asked):
            raise QuoteMemError("operation_conflict", "The plan would lose a kept fact")

    def admit_rewordings(
        self, scope: ScopeV1, memory_ids: Sequence[str], *,
        restating: Sequence[QuoteSpanV1] = (), seed: ForgetSeedV1 | None = None,
        bundled: Set[str] = frozenset(), words: Sequence[str] = (),
        allowed: Set[str] | None = None, rewordings: Sequence[ForgetRewordV1] = (),
        modifier: bool = False, asked: Set[str] = frozenset(), name_asked: bool = False,
    ) -> list[ForgetRewordV1]:
        """The ``rewordings`` a confirmation of forgetting ``memory_ids`` (planned as
        `preview` plans them, the cascade's forgets among them, of a ``modifier`` alone when
        the user asked that) writes, each with the support and keywords it keeps;
        writes nothing.

        Every forget of the plan is read at once: its withholding is applied to a transaction
        never committed, and what the forgets withhold and their tombstones say is what no
        rewording may show. A rewording is admitted when its memory's head is not one the plan
        forgets, a sensitive plan has independent linked support for that wording and
        `_admit_wording` admits it on the support the withholding leaves: each group of the
        memory's quotes no forget touches whose text shows nothing forgotten, and each
        readable part ``trimmed_support`` keeps. The confirmation's first forget writes
        exactly these: what it withholds and says is contained in what this read does, and
        the support lies outside every forget's withholding, so no later one reaches it.
        """
        if not rewordings:
            return []
        writer = self._writer
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            planned = self._plans(scope, txn, memory_ids, restating=restating, seed=seed,
                                  bundled=bundled, words=words, allowed=allowed,
                                  rewordings=rewordings, modifier=modifier)
            sensitive = any(plan.sensitive for _, plan in planned)
            if not planned:
                return []
            digests = {row.base_digest for row in rewordings}
            taken = {memory for memory_id, plan in planned if memory_id is not None
                     for memory in (memory_id, *plan.chain)}
            spans = [span for _, plan in planned for span in plan.spans]
            withhold_spans(txn, spans, reason="forgotten", run_id=new_ulid())
            read = readability(txn)
            # As the confirmation's first forget reads them (`_forgotten_words`): a memory's
            # forget skips its restating spans, a forget of spans alone reads them all.
            held = self._restating(scope, restating) if restating and memory_ids else ()
            commands = command_spans(txn, spans) if seed is not None else set[QuoteSpanV1]()
            words_seen: set[str] = set()
            terms: set[str] = set()
            said: list[str] = []
            for span in spans:
                if span in commands or any(span.evidence_id == other.evidence_id
                                           and other.byte_start <= span.byte_start
                                           and span.byte_end <= other.byte_end for other in held):
                    continue  # as `_forgotten_words` reads the first forget's restating spans
                text = _quoted_text(txn, span)
                if text is None:
                    return []
                words_seen |= support_words(text)
                terms |= fact_terms(text)
                said.append(text)
            versions = [version for _, plan in planned for version in plan.versions
                        if version.snapshot.statement_digest not in digests]
            told = [version.snapshot.statement for version in versions]
            told += [*words] if bundled else []
            told += [seed.statement] if seed is not None else []
            forgotten = _Forgotten(frozenset(words_seen), tuple(told), True, frozenset(terms),
                                   tuple((tuple(version.snapshot.embedding),
                                          version.snapshot.embedding_space)
                                         for version in versions), modifier=modifier,
                                   name_asked=name_asked or any(asks_name(word) for word in words),
                                   kept=self._kept_names(told, asked), said=tuple(said),
                                   projections=self._quote_cuts(seed, rewordings))
            pairs = {(version.snapshot.entity_id, version.snapshot.statement_digest)
                     for version in versions}
            admitted: list[ForgetRewordV1] = []
            for wording in rewordings:
                item = txn.get("item", wording.memory_id)
                head = None if item is None else txn.get(
                    "revision", item["current_revision_id"])
                if item is None or head is None or wording.memory_id in taken or (
                        item["lifecycle_state"] != "active"):
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if sensitive and not linked_support(txn, snapshot, wording, told):
                    continue
                if (snapshot.entity_id, snapshot.statement_digest) in pairs:
                    continue  # its own wording is forgotten
                if wording.base_digest == statement_digest(wording.statement):
                    if wording.base_digest == snapshot.statement_digest:
                        if read.p_ver(snapshot):
                            admitted.append(wording.model_copy(update={"support": ()}))
                        elif wording.support and (keywords := self._admit_wording(
                                txn, read, wording, forgotten, told)) is not None:
                            admitted.append(wording.model_copy(update={"keywords": keywords}))
                    continue
                # A namesake keeps its original support. The same spelling belongs to
                # both bearers, so word subtraction would discard the independent quote.
                # Admission still checks each span and recomputes the exact deletion.
                aside = deletes_span(snapshot.statement, wording.statement,
                                     wording.substitution) and wording.support == tuple(
                    tuple(snapshot.quote_spans[i] for i in group)
                    for group in snapshot.support_groups)
                if wording.support and (aside or projected_support(
                        txn, snapshot, wording, forgotten) or independent_support(
                        txn, snapshot, wording, forgotten)
                        or _contrast_values(
                        snapshot.statement, wording, forgotten)):
                    support = wording.support
                else:
                    support = self._planned_support(txn, read, snapshot, wording, forgotten)
                if not support:
                    continue
                planned_wording = wording.model_copy(update={
                    "support": support, "keywords": tuple(
                        word for word in snapshot.keywords
                        if not any(value_pattern(value).search(word) for value in left_out(
                            snapshot.statement, wording.statement)))})
                keywords = self._admit_wording(txn, read, planned_wording, forgotten, told)
                if keywords is not None:
                    admitted.append(planned_wording.model_copy(update={"keywords": keywords}))
        return admitted

    def _planned_support(
        self, txn: TxnRows, read: Readability, snapshot: MemorySnapshotV2,
        wording: ForgetRewordV1, forgotten: _Forgotten,
    ) -> tuple[tuple[QuoteSpanV1, ...], ...]:
        """The support a rewording rests on under the plan's withholding (``read``): each
        group of the head no forget touches whose text shows nothing forgotten, and each
        group's readable parts ``trimmed_support`` keeps for what the new statement says
        besides its tie, in that order, ``MAX_SUPPORT_GROUPS`` at most."""
        words = self._wording_words(snapshot.statement, wording, forgotten)
        if words is None:
            return ()
        shared_role = shared_role_terms(snapshot, wording.statement, read,
                                        lambda span: _quoted_text(txn, span),
                                        any_script=forgotten.any_script)
        words -= shared_role
        attributed = attribute_reworded(snapshot.statement, wording.statement)
        if attributed is not None:
            # Having the thing rests on what says so ("我的" of "我的金毛叫旺财"), never on the
            # rest of its quote; without it there is no support (fail closed).
            leads = [(span, found) for span in snapshot.quote_spans
                     if (text := _quoted_text(txn, span)) is not None and (
                         found := existence_leads(text, wording.statement, attributed[1],
                                                  attributed[0])) is not None]
            if leads and len(leads) == len(snapshot.quote_spans):
                parts = [span.model_copy(update={
                    "byte_start": span.byte_start + len(text[:start].encode("utf-8")),
                    "byte_end": span.byte_start + len(text[:end].encode("utf-8"))})
                    for span, found in leads for start, end in found
                    if (text := _quoted_text(txn, span)) is not None]
                return tuple((part,) for part in dict.fromkeys(parts)
                             if read.p_span(part))[:MAX_SUPPORT_GROUPS]
            # An English quote whose breed is the thing's own noun ("Biscuit is my corgi")
            # keeps the rest of what it said around it ("Biscuit is my"): each group of the
            # head's own rests on its runs (`breed_remainder`), for a wording that only names
            # the thing or says the user has it (`names_only`).
            remainder = _breed_groups(txn, read, snapshot, attributed) if names_only(
                wording.statement, attributed[0]) else ()
            if remainder:
                return remainder
        shown = shown_terms if forgotten.any_script else support_words
        removed = left_out(snapshot.statement, wording.statement)
        forms = [value_pattern(form) for form in removed]
        groups: list[tuple[QuoteSpanV1, ...]] = []
        for group in snapshot.support_groups:
            spans = tuple(snapshot.quote_spans[index] for index in group)
            texts = [_quoted_text(txn, span) for span in spans]
            if read.p_group(snapshot.quote_spans, group) and all(
                    text is not None and not shown(text) & words
                    and not any(form.search(text) for form in forms) for text in texts):
                groups.append(spans)
        # A Latin name the old wording already showed over the same quotes is the head's own
        # reading of them ("Hangzhou" of "The user moved from Shanghai to Hangzhou." over
        # "我上个月从上海搬到了杭州"): the kept parts need not show it in Latin.
        said = _probe(wording, snapshot.statement)
        quoted = [text for span in snapshot.quote_spans
                  if (text := _quoted_text(txn, span)) is not None]
        # Only while every Han run the plan withholds in its quotes is matched by a name or
        # value the new wording leaves out ("上海" by "Shanghai", "我弟弟叫李伟" by "李伟"): a
        # Latin form of a forgotten value it still showed ("Li Wei" for a withheld "李伟")
        # would otherwise pass as the head's own reading. A kin word withheld beside it
        # ("儿子") is no name another script could show.
        if forgotten.any_script and english(wording.statement) and not all(
                text.isascii() for text in quoted) and len([
                    run for run in _withheld_runs(txn, read, snapshot.quote_spans)
                    if not kin_word(run)]) <= len(removed):
            said = " ".join(word for word in said.split() if not (
                word[:1].isupper() and word.strip(".,;").isascii()
                and token_contained(word.strip(".,;"), snapshot.statement)
                and word.strip(".,;").casefold() not in {"the", "a", "an"}))
        # The class of a memory losing one person of a list refuses no such trim
        # (`_admit_wording` lets no other rewording of it through).
        probe = snapshot.model_copy(update={"statement": said, **(
            {"sensitivity_classes": []} if member_removed(
                snapshot.statement, wording.statement) is not None else {})})
        # The word a kept name ends with that the forgotten one ends with too ("幼儿园" of a
        # kept 蓝湾幼儿园 beside a forgotten 启明幼儿园, "Kindergarten" of Lanwan and Qiming
        # Kindergarten) names neither: a rewording that only drops the phrases naming
        # forgotten values as replaced keeps it (`_contrast_values`).
        contrast = _contrast_values(snapshot.statement, wording, forgotten)
        shared = frozenset(term for suffix in name_kinds(wording.statement)
                           for term in (*shown(suffix), *fact_terms(suffix))) if (
            contrast) else frozenset[str]()
        # Nor is a word of the value that holds now which the left-out tail shares with it, as
        # `_wording_words` reads it: "BA" of "BA 1170 now" beside a withheld "not BA 2490".
        if contrast:
            shared |= shown(wording.statement) - words
        # So does the part a value that holds now shares with the forgotten one it replaced
        # ("苏" and "E" of a kept plate 苏E·83M52 beside a withheld 苏E·47K19): the new wording
        # shows it itself, and what the forgotten value has of its own stays forgotten.
        shared |= shared_role
        new_terms = {*shown(wording.statement), *fact_terms(wording.statement)}
        shared |= {term for value in contrast for term in (*shown(value), *fact_terms(value))
                   if term in new_terms}
        # A Han form is read by its terms, as the withheld spans are (``fact_terms``): "琴"
        # of a forgotten "陈雅琴" is no word of a kept "钢琴老师".
        trimmed = trimmed_support(probe, read, forgotten=words.union(*(
            fact_terms(form) if forgotten.any_script else shown(form) for form in removed))
                                  - shared,
                                  quoted=lambda span: _quoted_text(txn, span),
                                  speakers=lambda span: _speaker_words(txn, span),
                                  any_script=forgotten.any_script, shared=shared,
                                  reach=lambda span: _reach(txn, read, span))
        groups += [] if trimmed is None else list(trimmed.groups)
        return tuple(dict.fromkeys(groups))[:MAX_SUPPORT_GROUPS]

    # Admit -------------------------------------------------------------------------------
    def forget(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, memory_id: str,
        expected_revision_id: str, expected_content_hash: str, intent: str,
        local_only: bool = False,
    ) -> ForgetOutcome:
        """Admit, run the phases and return the verified receipt.

        A repeated confirm of a consumed intent resumes or returns its original
        controller's outcome. Reads withhold the memory from the moment the
        confirmation is received with a current intent until it ends, also while it waits
        for the scope's erasure turn (`quotemem.store.erasure_gate`).
        """
        with self._withheld(scope, grant, intent, memory_id, expected_revision_id,
                            expected_content_hash, session_id=session_id, local_only=local_only), \
                self._turn(scope, user_request()) as deadline:
            prefilled, values = ({}, {}) if local_only else self._prefill(scope, intent, memory_id)
            controller = self._admit_in_turn(scope, deadline, lambda: self._admit(
                scope, grant, session_id=session_id, memory_id=memory_id,
                expected_revision_id=expected_revision_id,
                expected_content_hash=expected_content_hash, intent=intent,
                gate_forms={key: item[2] for key, item in values.items()},
            ))
            note_admitted()
            return self._run(scope, controller, prefilled, values)

    def _run(self, scope: ScopeV1, controller: str,
             prefilled: Mapping[str, tuple[str, list[float], str]],
             values: Mapping[str, PrefilledValues]) -> ForgetOutcome:
        """Run an admitted forget to its receipt, its keeping the ``prefilled`` remainders
        and its tombstones the ``values`` (``_prefill``)."""
        if prefilled:
            self._prefilled[controller] = prefilled
        if values:
            self._valued[controller] = values
        try:
            # A repeated confirm goes on with the forget it admitted.
            _adopt(self._writer, scope, controller)
            return self.resume(scope, controller)
        except Exception as error:
            # A forget refused for good ends here: nothing stays barred for it.
            if _forget_alone(error) and not _transient(error):
                end_refused(self, scope, controller, "forget_run", error)
            raise
        finally:
            self._prefilled.pop(controller, None)
            self._valued.pop(controller, None)

    def _admission_plan(self, scope: ScopeV1, txn: TxnRows, value: ForgetIntentV1,
                        head: Row | None) -> _AdmissionPlan:
        """What admitting ``value`` forgets and withholds at the scope's current rows: the
        chain, D, the entities and S (``plan_stating_spans``), as admission part (a) installs them
        in the fence; with no ``head``, a forget of sentences under the intent's seed. Writes
        nothing: ``_prefill`` reads it ahead of the admission. A seed alone plans nothing but
        its tombstone (``ForgetIntentV1.seed_only``)."""
        if value.conversation is not None:
            return _AdmissionPlan((), (), (), (), (), False, value.restating_spans, True)
        earlier = self._earlier_versions(value.consent)
        if value.seed_only:
            return _AdmissionPlan((), (), (), tuple(earlier), (), False, (), True)
        selected: list[str] = []
        if value.companions:
            for revision in value.companions:
                version = txn.get("revision", revision)
                if version is None:
                    raise QuoteMemError("operation_conflict", "A selected revision was removed")
                memory = version["memory_id"]
                item, _ = self._current(scope, memory)
                if item["current_revision_id"] != revision:
                    raise QuoteMemError("operation_conflict", "A selected head changed")
                selected.append(memory)
            assert value.memory_id is not None
            unit = {value.memory_id, *selected}
            # The list of a consent bounds its own plan (`_within_consent`).
            if value.consent is None and (
                    unit != set(value.listed or ()) or len(unit) != len(selected) + 1
                    or set(self._unit(txn, sorted(unit))) != unit
                    or any(set(correction_chain(mid, self._links(txn))) - unit for mid in unit)):
                raise QuoteMemError("operation_conflict", "A statement page has new dependencies")
        plan = self._plan_of(
            scope, txn, head, restating=value.restating_spans, seed=value.seed,
            companions=selected, joint=value.consent is not None,
            takes_names=value.consent is not None, unread=value.seed is None and (
                value.consent is None or not self._unit_bytes(scope, value.consent).get(
                    value.memory_id or "", ())),
            words=() if value.seed is None else (value.seed.statement,),
            allowed=frozenset(value.allowed or ()), support_only=value.support_only,
            rewordings=value.rewordings, modifier=value.modifier_only, deletes=value.deletes,
            listed=value.consent.whole() if value.consent is not None else (
                None if value.listed is None else frozenset(value.listed)))
        return replace(plan, versions=tuple(_merged(plan.versions, earlier)))

    def _plan_of(
        self, scope: ScopeV1, txn: TxnRows, head: Row | None, *,
        restating: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None, words: Sequence[str],
        allowed: Set[str] | None, support_only: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (), modifier: bool = False,
        gone: Set[str] = frozenset(), excluded: Set[str] = frozenset(),
        deletes: Sequence[str] | None = None, companions: Sequence[str] = (),
        joint: bool = False, takes_names: bool = False, voted: bool = False,
        unread: bool = False,
        listed: Set[str] | None = None,
    ) -> _AdmissionPlan:
        """The plan of one forget (`_admission_plan`), which a prepare's preview reads too
        (``preview``, ``admit_rewordings``): of the memory at ``head`` withholding ``restating``,
        bundled for the user's ``words``, taking beyond its base links only ``allowed`` (every
        nomination when None), rewording ``rewordings``, of a ``modifier`` alone when the user
        asked that (``ForgetIntentV1.modifier_only``); with no ``head``, the sentences alone
        under ``seed``. A preview plans it with the memories ``gone`` forgotten too and no
        keeper of the ``excluded`` memories (``preview_plan``). A memory that replaced one
        taken and is not in ``listed`` is left, as any other memory is."""
        if head is None:
            assert seed is not None
            restated = _restated(
                USER, seed.statement, seed.embedding, seed.embedding_space,
                self._restating(scope, restating),
                sensitive=bool(classify([seed.statement])))
            keepers = [keeper for keeper in self._keeper_groups(scope, txn, set(), [restated])
                       if keeper.memory_id not in excluded]
            detail = detail_question(seed.statement)
            if detail is not None and not attribute(detail) and not _NAME_ASKED.search(
                    seed.statement):
                # A question for a place: a memory that only names something may be what it
                # asks, so its name is not cut out across languages or inside Han text.
                keepers = [replace(keeper, uncut=len(keeper.anchors) == 1 and {
                    entity for entity, _ in keeper.names} == set(keeper.anchors))
                           for keeper in keepers]
            asking = self._seed_asking(scope, txn, restated)
            spans, live = plan_stating(
                [replace(asking, voted=voted)], keepers, any_script=True,
                quoted=lambda span: _quoted_text(txn, span))
            versions = self._span_versions(seed, spans, rewordings)
            return _AdmissionPlan((), (), (), tuple(versions), (), False, tuple(spans),
                                  True, frozenset(
                (keepers[index].memory_id, keepers[index].spans)
                for index in live if keepers[index].memory_id), cited=(asking,))
        memory_id = cast(str, head["memory_id"])
        # A complete forget takes beyond the base links and its linked replacers only what its
        # judge confirmed (``ForgetIntentV1.allowed``), and nothing its prepare did not name.
        # A user deletion's page takes the memories it names as its chain (`delete_user`):
        # every memory of the user goes, so no link or replacer is read for them.
        # A page of individually confirmed heads is one retention unit. Unlike a user
        # deletion it still settles survivors, rewordings and every dependent.
        # The whole items of one consent are one unit too, each with its own chain.
        explicit = deletes or (companions if not joint else ())
        refuted, replacers = (tuple(explicit), ()) if explicit else self._chain_parts(
            txn, memory_id, self._restating(scope, restating), words, allowed=allowed,
            support_only=support_only, listed=listed)
        if joint and companions:
            more = [self._chain_parts(txn, memory, (), (), allowed=allowed,
                                      support_only=support_only, listed=listed)
                    for memory in companions]
            own = {memory_id, *companions}
            refuted = tuple(sorted({*companions, *refuted, *(
                memory for part, _ in more for memory in part)} - {memory_id}))
            replacers = tuple(sorted({*replacers, *(
                memory for _, part in more for memory in part)} - own - set(refuted)))
        if listed is not None and (others := listed - {memory_id, *refuted, *replacers}):
            # A listed memory that would show again without the rest goes in the same forget.
            refuted = (*refuted, *self._reached(
                scope, (memory_id, *refuted, *replacers), txn.now, others)[1])
        # A replacer the forget rewords stays (``ForgetRewordV1``): its quotes' parts naming the
        # forgotten value are withheld, and its first forget rewords it.
        staying = tuple(sorted(set(replacers) & {row.memory_id for row in rewordings}))
        replacers = tuple(memory for memory in replacers if memory not in staying)
        chain = tuple(sorted({*refuted, *replacers}))
        forgotten = (memory_id, *chain)
        # A user deletion rewords no survivor: none survives it, and the search for one
        # read every memory of the scope on each page.
        reworded = () if deletes else self._reworded(scope, txn, forgotten)
        # A bundle naming the user's words as a value it replaced goes for them: its own
        # quotes are cited as a replacer's are, so a memory sharing its clause keeps the
        # words that name no forgotten value (``_chain_parts``).
        named = self._bundle_values(txn, memory_id, {memory_id, *refuted}, words)
        # One kept under a new wording cites only the words that wording leaves out, in its
        # quotes' own script ("上海" of "我上个月从上海搬到了杭州" for "Shanghai"); one kept as
        # it is cites what a replacer's quotes name of the forgotten value.
        forgotten_quotes = self._quoted_texts(txn, (memory_id, *refuted))
        # The values a contrast tail it drops names are left out too ("4471" of "The user's
        # locker code is 8836 now, not 4471." beside a forgotten "My locker code is 4471."),
        # though no capitalized run shows them (`contrasted_values`).
        told = [*forgotten_quotes, *(said for memory in (memory_id, *refuted)
                                    if (said := self._head_statement(txn, memory)) is not None)]
        left = {memory: self._left_forms(txn, memory, list(dict.fromkeys([
                    *left_out(statement, row.statement),
                    *(value for value in contrasted_values(statement, told)
                      if not shows(row.statement, value))])), forgotten_quotes)
                for row in rewordings if (memory := row.memory_id) in staying
                and (statement := self._head_statement(txn, memory)) not in (None, row.statement)}
        # A correction can mention the previous value only in its generated
        # statement. Its old wording is tombstoned below. Never invent a
        # translated occurrence in the independently asserted new quote.
        independent: set[str] = set()
        for wording in rewordings:
            mid = wording.memory_id
            if mid not in left or not restating:
                continue
            item = txn.get("item", mid)
            current = txn.get("revision", item["current_revision_id"]) if item else None
            if current is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(current["snapshot"])
            if independent_support(txn, snapshot, wording, _Forgotten(
                    frozenset(), tuple(told)), restating):
                independent.add(mid)
                left[mid] = left_out(snapshot.statement, wording.statement)
        cited_as = (*replacers, *(memory for memory in staying if memory not in left))
        versions, entity_ids, cited = self._chain_plan(
            (*forgotten, *staying), reworded,
            replacers=self._replaced(txn, (memory_id, *refuted), cited_as)
            if named is None else dict.fromkeys((memory_id, *cited_as), named),
            narrowing=None if named is None else dict.fromkeys((memory_id, *cited_as), words),
            exact=left)
        if modifier:
            cited = [replace(version, modifier=True) for version in cited]
        if staying:
            # It keeps its versions and its entities: only its cited parts go.
            versions, entity_ids = self._without(txn, versions, entity_ids, forgotten, staying)
        versions = self._with_wordings(versions, rewordings)
        sensitive = any(version.sensitive for version in cited)
        if restating:
            # The sentences restating the fact are cited by the selected head's own
            # statement, so a survivor quoting one keeps its own clause as
            # it would in the head's quote (paths a-e).
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            cited = [*cited, _restated(
                snapshot.entity_id, snapshot.statement, snapshot.embedding,
                snapshot.embedding_space, self._restating(scope, restating),
                sensitive=sensitive, about=snapshot.about_entity_ids, modifier=modifier)]
        # A complete forget's clause keeper cuts quotes in any script (``clause_spans``); only
        # a complete forget restates sentences or seeds a bundled memory.
        any_script = bool(restating) or seed is not None or bool(words) or self._complete()
        keepers = [keeper for keeper in (
            *self._keeper_groups(scope, txn, {*forgotten, *staying, *gone}, cited),
            *self._reworded_keepers(txn, reworded)) if keeper.memory_id not in excluded]
        if takes_names or voted or unread:
            cited = [replace(version, takes_names=takes_names, voted=voted, unread=unread)
                     for version in cited]
        spans, live = plan_stating(
            cited, keepers, withdrawn=self._withdrawn(txn, {*forgotten, *staying, *gone}, cited),
            any_script=any_script, quoted=lambda span: _quoted_text(txn, span))
        exposed = {memory for memory in left.keys() - independent
                   if not left[memory] or not self._breaks(txn, memory, spans)}
        if exposed:
            # A replacer kept under a new wording that S leaves a group of whole, or whose left
            # out words its quotes do not show, would keep its old wording readable should its
            # rewording fail: it is taken as before.
            return self._plan_of(
                scope, txn, head, restating=restating, seed=seed, words=words, allowed=allowed,
                support_only=support_only,
                rewordings=tuple(row for row in rewordings if row.memory_id not in exposed),
                modifier=modifier, gone=gone, excluded=excluded, listed=listed,
                takes_names=takes_names, voted=voted, unread=unread)
        return _AdmissionPlan(chain, tuple(replacers), tuple(reworded), tuple(versions),
                              tuple(entity_ids), sensitive, tuple(spans), any_script, frozenset(
                                  (keepers[index].memory_id, keepers[index].spans)
                                  for index in live if keepers[index].memory_id),
                              tuple(row.memory_id for row in rewordings), tuple(cited))

    def _left_forms(self, txn: TxnRows, memory_id: str, values: Sequence[str],
                    forgotten: Sequence[str]) -> list[str]:
        """The forms in which a reworded replacer's quotes show the ``values`` its new wording
        leaves out: each value, and for a value no quote shows in its own script, the Han runs
        a Han quote shares with the ``forgotten`` memories' quotes (``han_forms``)."""
        texts = [text for text in (self._span_text(span) for span in self._head_quotes(
            txn, memory_id)) if text]
        forms = list(values)
        for value in values:
            if not any(value_pattern(value).search(text) for text in texts):
                # A code its quotes give by its core is shown so ("3K728" for "浙A3K728").
                coded = [form for text in texts for form in code_forms(value, text)]
                forms += coded or [form for text in texts if not text.isascii()
                                   for form in han_forms(text, forgotten)]
        return list(dict.fromkeys(forms))

    def _head_quotes(self, txn: TxnRows, memory_id: str) -> list[QuoteSpanV1]:
        item = txn.get("item", memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        return [] if head is None else MemorySnapshotV2.model_validate(
            head["snapshot"]).quote_spans

    @staticmethod
    def _head_statement(txn: TxnRows, memory_id: str) -> str | None:
        item = txn.get("item", memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        return None if head is None else head["snapshot"]["statement"]

    def _breaks(self, txn: TxnRows, memory_id: str, spans: Sequence[QuoteSpanV1]) -> bool:
        """Whether ``spans`` withhold a byte of every support group of the memory's head, so
        that its present wording is read no more."""
        item = txn.get("item", memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        if head is None:
            return False
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        return all(any(_overlaps_any(snapshot.quote_spans[index], spans) for index in group)
                   for group in snapshot.support_groups)

    def _without(
        self, txn: TxnRows, versions: Sequence[ForgetVersionSelection], entity_ids: Sequence[str],
        forgotten: Sequence[str], staying: Sequence[str],
    ) -> tuple[list[ForgetVersionSelection], list[str]]:
        """D and the anchored entities of a plan less what only the ``staying`` replacers
        give: their versions get no tombstone and their entities are no erasure candidates
        (``_admission_plan``)."""
        rows = [self._writer.get_row("revision", version.revision_id) for version in versions]
        kept = [version for version, row in zip(versions, rows, strict=True)
                if row is None or row["memory_id"] not in staying]
        anchored = {entity for memory_id in forgotten
                    for revision in self._revisions(txn, memory_id)
                    for entity in _entities(MemorySnapshotV2.model_validate(revision["snapshot"]))}
        return kept, [entity for entity in entity_ids if entity in anchored]

    def _quote_cuts(
        self, seed: ForgetSeedV1 | None, wordings: Sequence[ForgetRewordV1],
        versions: Sequence[ForgetVersionSelection] | None = None,
    ) -> dict[str, Projection]:
        """Resolve the same source links for the preview, write and fence replay."""
        if not wordings or seed is None or " — " not in seed.statement:
            return {}
        request = seed.statement.partition(" — ")[0]
        if versions is None:
            versions = self._wording_versions(wordings)
        # The same wording can occur under two different entities. A
        # digest alone could otherwise lend one the other's source span.
        snapshots = {v.snapshot.statement_digest: v.snapshot for v in versions}
        if len(snapshots) != len(versions):
            return {}
        return quoted_projections(request, {
            digest: (snap.statement, snap.quote_spans, [
                self._span_text(span) or "" for span in snap.quote_spans])
            for digest, snap in snapshots.items() if len(snap.support_groups) == 1
        }, colour=asks_colour(request))

    def _span_versions(
        self, seed: ForgetSeedV1, spans: Sequence[QuoteSpanV1],
        wordings: Sequence[ForgetRewordV1],
    ) -> list[ForgetVersionSelection]:
        """Let a scoped seed stand for just the value removed from a quoted fact.

        Recompute from the selected revisions both when admitting the fence
        and when recovering it. Every old support must lose the same value.
        Otherwise the original version still needs its own tombstone.
        """
        versions = self._with_wordings((), wordings)
        changed = [row for row in wordings if row.base_digest != statement_digest(row.statement)]
        if len(versions) != len(changed):
            return versions
        cuts = self._quote_cuts(seed, changed, versions)
        if len(cuts) != len(changed):
            return versions
        request = seed.statement.partition(" — ")[0]
        for wording in changed:
            cut = cuts.get(wording.base_digest)
            if (cut is None or cut.claim(request) != seed.statement
                    or cut.statement != wording.statement or wording.support != (cut.support,)
                    or not any(part.evidence_id == cut.removed.evidence_id
                               and part.byte_start <= cut.removed.byte_start
                               and part.byte_end >= cut.removed.byte_end for part in spans)):
                return versions
        return []

    def _wording_versions(self, rewordings: Sequence[ForgetRewordV1]
                          ) -> list[ForgetVersionSelection]:
        """The present wordings of the memories a forget rewords: each one's newest version
        stating what its rewording was planned from (``ForgetRewordV1.base_digest``). D
        tombstones them, so the old wording, which tells the forgotten detail, is never told
        again; they join no forget shadow and add no forgotten word (`_reword_planned`)."""
        found: list[ForgetVersionSelection] = []
        for wording in rewordings:
            if wording.base_digest == statement_digest(wording.statement):
                continue  # kept as it is: nothing of it is forgotten
            item = self._writer.get_row("item", wording.memory_id)
            if item is None or item["lifecycle_state"] != "active":
                continue
            revisions = sorted(self._pages(RevisionRows(memory_id=wording.memory_id)),
                               key=lambda row: row["version"])
            base = [row["object_id"] for row in revisions
                    if row["snapshot"]["statement_digest"] == wording.base_digest]
            if base:
                found += [version for version in _plan_selection(item, revisions).versions
                          if version.revision_id == base[-1]]
        return found

    def _with_wordings(self, versions: Sequence[ForgetVersionSelection],
                       rewordings: Sequence[ForgetRewordV1]) -> list[ForgetVersionSelection]:
        """D with the present wordings of the memories the forget rewords
        (`_wording_versions`), one per pair, in pair order as `_chain_plan` gives it."""
        if not rewordings:
            return list(versions)
        return _merged(versions, self._wording_versions(rewordings))

    def _earlier_versions(
        self, consent: ConsentV1 | None, only: Set[str] | None = None,
    ) -> list[ForgetVersionSelection]:
        """The wordings the memories whose earlier versions a consent takes said before
        (``ConsentV1.versions``): each one's newest version of every statement that is not its
        current one. D tombstones them, so no Add tells one again; the current version says
        something else and is none of them (`_start_histories`). With ``only``, of these
        memories alone."""
        found: list[ForgetVersionSelection] = []
        for memory_id in sorted(consent.versions()) if consent is not None else ():
            if only is not None and memory_id not in only:
                continue
            item = self._writer.get_row("item", memory_id)
            if item is None:
                continue
            revisions = sorted(self._pages(RevisionRows(memory_id=memory_id)),
                               key=lambda row: row["version"])
            told = {row["snapshot"]["statement_digest"]: row["object_id"] for row in revisions
                    if row["snapshot"]["statement"]}
            told.pop(item["statement_digest"], None)
            found += [version for version in _plan_selection(item, revisions).versions
                      if version.revision_id in told.values()]
        return found

    @staticmethod
    def _start_histories(txn: TxnRows, fence: ErasureFenceV1) -> bool:
        """Start the history of every memory whose earlier versions the consent takes at its
        current version (``MemoryRow.history_from``); whether one started later than before.
        The current version, and what it says and quotes, stays as it is."""
        moved = False
        for memory_id in sorted(fence.consent.versions()) if fence.consent is not None else ():
            item = txn.get("item", memory_id)
            head = None if item is None else txn.get("revision", item["current_revision_id"])
            if item is not None and head is not None and (
                    item.get("history_from") or 1) < head["version"]:
                txn.put("item", {**item, "history_from": head["version"]})
                moved = True
        return moved

    def _prefill(self, scope: ScopeV1, intent: str, memory_id: str | None,
                 ) -> tuple[dict[str, tuple[str, list[float], str]],
                            dict[str, PrefilledValues]]:
        """The remainders a complete forget of ``intent`` will keep (``ForgetRemainderV1``),
        and the values of the statements it will tombstone (`_prevalue`), embedded before its
        admission, outside every lock and before any fence holds the scope, so neither its
        Search nor its Adds wait for the call.

        The admission's plan is read ahead (``_admission_plan``): each Evidence part its S
        withholds bytes of, and each earlier one a forget withheld bytes of that still keeps
        no remainder, gets its readable text once S is withheld (``remainder_text``), embedded
        by one call. ``delete`` keeps a vector only on a part whose readable text is still exactly
        that one (``keep_prefilled``); a crash, a plan that moved or a failed call keeps
        none, and the part stays unfound (``p_evr``) until a later forget's prefill. No
        remainder without an embedder or a complete workspace, no value without a values
        embedder; neither for an intent no longer active, or when the call fails
        (``EMBED_FAILURES``)."""
        remainders = self._embed_remainders is not None and self._complete()
        if not remainders and self._embed_values is None and self._seed_values is None:
            return {}, {}
        writer = self._writer
        with writer.write_scope():
            stored = writer.get_control(intent)
            if stored is None or not intent.startswith(f"intent:{scope.scope_id}:"):
                return {}, {}
            value = ForgetIntentV1.model_validate(stored["value"])
            if value.state != "active" or value.memory_id != memory_id:
                return {}, {}
            txn = self._open_txn(scope, None, self._clock())
            try:
                head = None if memory_id is None else self._current(scope, memory_id)[1]
                planned = self._admission_plan(scope, txn, value, head)
                if value.consent is not None:
                    planned = self._within_consent(scope, value.consent, value, planned, txn.now)
            except QuoteMemError:
                return {}, {}  # the admission refuses it itself
            statements = {version.snapshot.statement_digest: version.snapshot.statement
                          for version in planned.versions}
            carried: dict[str, PrefilledValues] = {}
            if value.seed is not None:
                if self._seed_values is not None:
                    carried[statement_digest(value.seed.statement)] = self._seed_values
                elif self._seed_stored(scope, value.seed) is None:
                    # A stored tombstone keeps its values: they are not sent again.
                    statements[statement_digest(value.seed.statement)] = value.seed.statement
            added: dict[str, list[tuple[int, int]]] = {}
            for span in planned.spans if remainders else ():
                added.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
            texts: dict[str, str] = {}
            for row, text in self._remainder_parts(txn) if remainders else ():
                if row["object_id"] not in added:
                    texts[row["object_id"]] = text
            for evidence_id, ranges in added.items():
                row = txn.get("evidence", evidence_id)
                if row is None or row["state"] != "active" or any(
                        span["reason"] not in FORGET_REASONS for span in row["withheld_spans"]):
                    continue
                text = remainder_text(row["text"], row["byte_start"], [
                    *((span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]),
                    *ranges])
                if any(character.isalnum() for character in text):
                    texts[evidence_id] = text
            texts = dict(list(texts.items())[:MAX_REMAINDERS])
        # Outside the scope's lock, as the remainders; a carried seed's values are not embedded.
        values = {**self._prevalue(statements), **carried}
        if not texts or self._embed_remainders is None:
            return {}, values
        try:
            space, vectors = self._embed_remainders(list(texts.values()))
        except QuoteMemError as error:
            if error.code not in EMBED_FAILURES:
                raise
            return {}, values
        return {evidence_id: (text, list(vector), space)
                for (evidence_id, text), vector in zip(texts.items(), vectors, strict=True)
                }, values

    def _prevalue(self, statements: Mapping[str, str],
                  ) -> dict[str, PrefilledValues]:
        """The vectors of what each statement a forget will tombstone states as its values
        (`forget_admission.value_phrases`), by its digest, with their space, by one call of
        the values embedder: the forget still holds the statement, so nothing forgotten is
        sent after it answers. Empty without that embedder or when the call fails
        (``EMBED_FAILURES``). The same prefill keeps an optional keyed dictionary
        index for old imports, separate from the vectors."""
        embed = self._embed_values
        phrases = {digest: value_phrases(statement)[:MAX_VALUES]
                   for digest, statement in statements.items()}
        texts = [phrase for each in phrases.values() for phrase in each]
        if embed is None or not texts:
            return {}
        try:
            space, vectors = embed(texts)
        except QuoteMemError as error:
            if error.code not in EMBED_FAILURES:
                raise
            return {}
        # One optional dictionary call here. No lookup in an Add or a rebuild.
        forms = {} if self._forms is None else self._forms({
            digest: statements[digest] for digest, each in phrases.items() if len(each) == 1})
        found = iter(vectors)
        return {digest: (space, [list(next(found)) for _ in each], forms.get(digest))
                for digest, each in phrases.items() if each}

    def _values_rows(self, scope: ScopeV1, fence: ErasureFenceV1, now: int,
                     created: Sequence[tuple[str, str, str]]) -> list[RowWrite]:
        """Write the sealed gate and optional value vectors with their tombstone.

        A restart may have lost the optional prefill, but the admitting fence
        still holds the index. No need to embed the original again.
        """
        seal = self._writer.withheld_seal()
        stored = thaw_gates(seal, scope.scope_id, fence.worker_run_id, fence.sealed_gates)
        valued = self._valued.get(fence.controller_run_id, {})
        rows: list[RowWrite] = []
        for stone, digest, space in created:
            if stone not in stored and digest not in valued:
                continue
            name, vectors, forms = valued.get(digest, (space, [], None))
            saved = sealed_values(seal, scope.scope_id, stone, name or space, vectors,
                                  stored.get(stone, forms))
            rows.append(RowWrite("control", self._writer.materialize_control(
                values_key(scope.scope_id, stone), saved.model_dump(mode="json"),
                0, now, fence.worker_run_id)))
        return rows

    def admit(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, memory_id: str | None,
        expected_revision_id: str | None, expected_content_hash: str | None, intent: str,
    ) -> str:
        """`_admit` in the scope's erasure turn (`quotemem.store.erasure_gate`): the only place an
        erasure fence is installed, so no erasure starts outside a turn."""
        controller = self._in_turn(scope, user_request(), lambda: self._admit(
            scope, grant, session_id=session_id, memory_id=memory_id,
            expected_revision_id=expected_revision_id,
            expected_content_hash=expected_content_hash, intent=intent))
        note_admitted()
        return controller

    def _admit(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, memory_id: str | None,
        expected_revision_id: str | None, expected_content_hash: str | None, intent: str,
        gate_forms: Mapping[str, FormIndexV1 | None] | None = None,
    ) -> str:
        """Bind the intent, admit both Runs and install the fence with the plan.

        A live Add owner of the scope (a ``preparing`` or ``held`` finalize
        lease) is cancelled in the same transaction: its lease
        becomes ``cancelled``, its Run fails ``erase_fenced``, its pool
        invocation is told to stop, and the in-memory admission order stops
        holding it as running. ``delete`` settles its cohort; the next owner
        reprocesses its requests.

        Returns:
            The controller Run id (the original one on a repeated confirm).

        Raises:
            QuoteMemError: ``operation_conflict`` for an unknown, expired or differently
                bound intent or a moved head; ``erasure_in_progress`` behind another
                fence; ``budget_exceeded``, before any write, for a plan over its
                bounds (``_preflight``).
        """
        session = self._session_token(scope, session_id)
        writer = self._writer
        with writer.write_scope():
            now = self._clock()
            check_add_grant(grant, scope, now)
            stored = writer.get_control(intent)
            if stored is None or not intent.startswith(f"intent:{scope.scope_id}:"):
                raise QuoteMemError("operation_conflict", "The forget confirmation is not current")
            value = ForgetIntentV1.model_validate(stored["value"])
            if (value.principal_id, value.session_token, value.memory_id,
                    value.expected_revision_id) != (grant.principal_id, session, memory_id,
                                                    expected_revision_id):
                raise QuoteMemError("operation_conflict",
                                    "The confirmation repeats another selection")
            if value.state == "consumed":
                assert value.controller_run_id is not None
                return value.controller_run_id
            if value.state == "expired" or now >= value.expires_at:
                self._expire(stored, value, now)
                raise QuoteMemError("intent_expired", "The forget confirmation expired")
            if value.consent is not None:
                # The record may have ended, or its answer may have moved, since the prepare.
                verify(writer, scope, value.consent)
            self._refuse_fenced(scope)
            self._refuse_maintenance(scope)
            live = self._live_owner(scope)
            erase_epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            seed = value.seed
            shadowed = seed
            if memory_id is None:
                # A forget of sentences: S is the sentences less what a
                # survivor keeps of them (path e: its own clause), D only what it rewords.
                selected = self._restating(
                    scope, value.restating_spans, conversation=value.conversation)
                if seed is not None and all(is_request(self._span_text(span) or "", complete=True)
                                            for span in selected):
                    # Only the requests' own sentences, for a fact no memory or other
                    # sentence states: nothing forgotten names the request's words, so they
                    # hide nothing more (a memory the forget kept stays found).
                    shadowed = None
                # The selection is recomputed at the epoch the intent was issued at: the same
                # sentences (a seed alone: the same sources), the same seed, the same session,
                # or a conflict.
                if (self._bind_seed_selection(
                        scope, grant.principal_id, session, seed, value.sources,
                        value.erase_epoch) if value.seed_only and seed
                        else self._bind_span_selection(
                        scope, grant.principal_id, session, selected, seed,
                        value.erase_epoch, naming=value.naming,
                        conversation=value.conversation)) != value.selection_digest:
                    raise QuoteMemError("operation_conflict",
                                        "The scope changed since the selection")
                planned = self._admission_plan(scope, self._open_txn(scope, None, now), value, None)
                # A seed alone changes nothing readable: no later change makes it inexact.
                if erase_epoch != value.erase_epoch and not value.seed_only and not (
                        self._intent_exact(scope, value, planned)):
                    raise QuoteMemError("operation_conflict",
                                        "The scope changed since the selection")
            else:
                item, head = self._current(scope, memory_id)
                if (
                    item["current_revision_id"] != expected_revision_id
                    or head["content_hash"] != expected_content_hash
                    or self._bind_selection(scope, grant.principal_id, session, item, head,
                                            value.erase_epoch, seed=seed,
                                            naming=value.naming) != value.selection_digest
                ):
                    raise QuoteMemError("operation_conflict",
                                        "The memory changed since it was selected")
                planned = self._admission_plan(scope, self._open_txn(scope, None, now), value, head)
                if erase_epoch != value.erase_epoch and not self._intent_exact(
                        scope, value, planned):
                    raise QuoteMemError("operation_conflict",
                                        "The memory changed since it was selected")
                if value.listed is not None and self._listed_by_any(
                        scope, set(planned.chain) - set(value.listed), now):
                    raise PlanExceeds("consent_exceeded",
                                      "The forget would take a memory its prepare did not name")
            if value.consent is not None:
                planned = self._within_consent(scope, value.consent, value, planned, now)
            chain, replacers, reworded = planned.chain, planned.replacers, planned.reworded
            versions, entity_ids, spans = planned.versions, planned.entity_ids, planned.spans
            sensitive, any_script = planned.sensitive, planned.any_script
            evidence = frozenset(span.evidence_id for span in spans)
            if (len(versions) > MAX_FORGET_TOMBSTONES or len(spans) > MAX_FORGET_SPANS
                    or len(entity_ids) > MAX_FORGET_ENTITIES
                    or len(evidence) > MAX_FORGET_SOURCES):
                raise QuoteMemError("budget_exceeded", "The forget plan exceeds its bounds")
            self._preflight(scope, _items(memory_id, chain), evidence, len(entity_ids), now)
            # A bundled memory's seed stands for its head's statement alone: the
            # Memory's earlier statements, its chain's and the rewordings keep their tombstones.
            # A stored seed already stands for another memory, taken for the same words ("what
            # I collect"): this one keeps its own, or nothing recognizes its fact again.
            tombstoned = (versions if seed is None or memory_id is None
                          or self._seed_stored(scope, seed) is not None
                          else self._unseeded(versions, memory_id))
            # A replacer goes for the forgotten value it names: its own value gets no
            # tombstone and joins no forget shadow (``_chain_parts``).
            tombstoned = self._unreplaced(tombstoned, replacers)
            # A memory the forget rewords keeps its words found: its present wording is
            # tombstoned and joins no forget shadow (``ForgetRewordV1``).
            whole = {version.revision_id
                     for version in self._wording_versions(value.rewordings)}
            # So does one whose earlier versions alone go.
            whole |= {version.revision_id
                      for version in self._earlier_versions(value.consent)}
            self._guard_keeps(scope, value, planned, tombstoned, whole)
            omitted = [form for version in tombstoned if version.revision_id in whole
                       for wording in value.rewordings
                       if wording.base_digest == version.snapshot.statement_digest
                       for form in left_out(version.snapshot.statement, wording.statement)]
            for memory in sorted(value.consent.versions()) if value.consent is not None else ():
                told = self._head_statement(self._open_txn(scope, None, now), memory) or ""
                omitted += [form for version in self._earlier_versions(value.consent, {memory})
                            for form in left_out(version.snapshot.statement, told)]
            # The question can name a kept destination. Only if a scoped
            # cut would shadow a retained name, use the omitted name alone.
            if shadowed is not None and statement_digest(shadowed.statement) in {
                    wording.base_digest for wording in value.rewordings}:
                # A reworded memory's old wording: only what the new one leaves out is hidden.
                shadowed = None
            if memory_id is None and shadowed is not None and not versions and whole:
                question, _, answer = shadowed.statement.partition(" — ")
                if answer and any(shadow_terms(question).names & shadow_terms(w.statement).names
                                  for w in value.rewordings):
                    omitted.append(answer)
                    shadowed = None
            tombstones, created = self._tombstone_ids(scope, tombstoned)
            if seed is not None:
                tombstones, created = self._with_seed(scope, seed, tombstones, created)
            lease = writer.get_control("lease:writer")
            if lease is None:
                raise QuoteMemError("lease_lost", "Forget admission has no active Writer")
            epoch = lease["value"]["writer_epoch"]
            consent = writer.get_counter(f"consent_epoch:{scope.scope_id}")
            controller_id, worker_id = new_ulid(), new_ulid()
            worker = self._run_row(
                worker_id, "forget", "destructive_scan", grant, scope,
                {"target_kind": "memory", "target_id": memory_id} if memory_id is not None
                else {"target_kind": "scope", "target_id": scope.scope_id},
                epoch, now, intent, controller=controller_id, erase_epoch=erase_epoch,
                consent_epoch=consent,
            )
            fence = ErasureFenceV1(
                phase="admitting", scope_id=scope.scope_id, controller_run_id=controller_id,
                sealed_gates=freeze_gates(writer.withheld_seal(), scope.scope_id, worker_id,
                                          tombstones, created, gate_forms or {}),
                worker_run_id=worker_id, memory_id=memory_id, chain_ids=chain,
                reworded_ids=reworded, replacer_ids=replacers,
                intent_key=intent,
                late_reviews=late_reviews() if value.enforces is not None else (),
                spans=tuple(spans), tombstone_ids=tuple(sorted(tombstones.values())),
                created_tombstone_ids=tuple(sorted(created)), entity_ids=tuple(entity_ids),
                erase_epoch=erase_epoch,
                tombstone_seq=writer.get_counter(f"tombstone_seq:{scope.scope_id}"),
                scope_seq=writer.get_counter(f"scope_seq:{scope.scope_id}"),
                commit_seq=writer.get_counter("commit_seq"), counts=ForgetCountsV1(),
                cancelled_owner_run_id=None if live is None else live[1]["object_id"],
                trim_dependents=not sensitive, seed=seed, any_script=any_script,
                rewordings=value.rewordings, name_asked=value.name_asked, asked=value.asked,
                seed_only=value.seed_only, sources=value.sources, conversation=value.conversation,
                deleting=value.deletes is not None,
                naming=value.naming,
                replay_at=self._replay_at if self._replay_at is not None else value.enforces,
                consent=value.consent,
                # The forgotten statements' terms, for raw assistant and tool message parts in
                # Search alone: no read of a memory, the list, the map or a message consults
                # them (``service/forget_reach.py`` offers what they reach to the votes).
                shadow=self._shadow(scope, [version for version in tombstoned
                                            if version.revision_id not in whole], now,
                                    seed=shadowed, left=omitted, enforces=value.enforces,
                                    asked=value.asked, consent=value.consent),
                # Without a list a forget takes its selected memories and their own earlier
                # versions, never a memory that replaced one.
                listed=tuple(sorted({
                    *(() if memory_id is None else (memory_id,)),
                    *(set(chain) - set(replacers) if value.listed is None else value.listed),
                })),
            )
            effect = self._check_effect(scope, fence, now)
            if not fence.deleting:
                fence = fence.model_copy(update={"changed": effect})
            self._write_controller(controller_id, grant, epoch, now, intent)
            # The fence carries the seed now; the consumed intent keeps only its digest
            # (``selection_digest``), so no second copy of the forgotten words remains.
            consumed = value.model_copy(update={
                "state": "consumed", "controller_run_id": controller_id, "seed": None,
                "naming": None, "rewordings": (), "asked": (),
            })
            rows = [
                RowWrite("run", writer.parse_row("run", worker)),
                RowWrite("control", writer.materialize_control(
                    intent, ForgetIntentV1.model_validate(consumed.model_dump()).model_dump(
                        mode="json"), stored["version"] + 1, now, controller_id)),
                # The record learns its Run, and the tombstones name the Run: what is told
                # again is measured from when the person asked.
                *([] if value.consent is None else [
                    admitted(writer, scope, value.consent, worker_id, now=now)]),
                RowWrite("control", writer.materialize_control(
                    fence_key(scope.scope_id, controller_id), fence.model_dump(mode="json"), 0,
                    now, controller_id)),
                *([] if live is None else self._cancellation(*live, controller_id, now)),
            ]
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
            self._publisher.publish_erasure(writer, scope, None, writer.get_counter("commit_seq"),
                                            active=True)
            if live is not None:
                self._retire(scope, live[1]["object_id"])
                # As a release does: the in-memory admission order no longer holds
                # the cancelled owner as running, so a waiting Add meets the
                # erasure fence now and the next cycle admits once it is gone.
                writer.add_admission.owner_released(scope.scope_id)
        self._checkpoint("admitted_fence")
        return controller_id

    def _restating(
        self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], *,
        conversation: ContentBindingDigest | None = None,
    ) -> tuple[QuoteSpanV1, ...]:
        """The restating sentences an intent carries: unique, ordered, each inside an active
        Evidence row of the scope (``reference_missing`` otherwise)."""
        found: dict[tuple[str, int, int], QuoteSpanV1] = {}
        for span in spans:
            row = self._writer.get_row("evidence", span.evidence_id)
            if row is None or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id) or row["state"] != "active" or not (
                    row["byte_start"] <= span.byte_start < span.byte_end
                    <= row["byte_start"] + len(row["text"].encode("utf-8"))):
                raise QuoteMemError("reference_missing",
                                    "A restating span lies in no Evidence here")
            if conversation is not None and (
                    (span.byte_start, span.byte_end) != (row["byte_start"], row["byte_end"])
                    or self._writer.bind_content(
                        CONVERSATION_PURPOSE, [scope.scope_id, row["session_id"]]) != conversation):
                raise QuoteMemError("operation_conflict", "Conversation changed")
            found[span.evidence_id, span.byte_start, span.byte_end] = span
        return tuple(found[key] for key in sorted(found))

    def _shadow(
        self, scope: ScopeV1, versions: Sequence[ForgetVersionSelection], now: int,
        *, seed: ForgetSeedV1 | None = None, enforces: int | None = None,
        left: Sequence[str] = (), asked: Sequence[str] = (), consent: ConsentV1 | None = None,
    ) -> ForgetShadowV1 | None:
        """The scope's forget shadow grown by the tombstoned versions (``forget_shadow:{s}``),
        written with the forget's first effects; None when it stays as it is.

        Each version's statement and keywords give their name terms and topic keywords
        (``recall_agent.shadow_terms``), stored as keyed digests only. The interactive
        Search withholds what they name; nothing else reads them.

        A forget of sentences shadows no version (it tombstones only the
        wordings it rewords): its ``seed``, the user's words of the fact, joins instead, so the
        interactive Search still withholds a restatement a later Add stores; one withholding
        only forget requests' own sentences passes no ``seed`` here (`admit`). Only a complete
        forget (``explicit-request-v2``, the ``agent`` Add mode) forgets sentences alone, so
        no benchmark workspace gains a shadow this way.

        A forget of sentences that ``enforces`` an earlier one has that one's statement as its
        seed and adds none of it: what the earlier forget kept out of the shadow, a word its
        rewording keeps ("Huangshan" of a trip told without one of its members), stays found.

        A memory the forget rewords keeps its words found; only the names and values its new
        wording leaves out (``left``, "Henrik", "林晓雨") join the shadow, a place's by what
        names it (`named_part`: "Qiming" of "Qiming Kindergarten"): the word ending it names
        nothing, and a kept name may end with it ("Lanwan Kindergarten").

        A statement naming the value the user asked to forget beside another (``asked``, the
        keyed digests of the asked values' names) gives only the asked names: "The user moved
        from Hangzhou to Shanghai." forgotten for "forget that I lived in Shanghai" hides no
        memory of Hangzhou, the city the user kept.
        """
        terms = ForgetShadowTerms()
        wanted = set(asked)
        for version in versions:
            found = shadow_terms(version.snapshot.statement, version.snapshot.keywords)
            if wanted:
                found = found.requested(version.snapshot.statement, lambda name:
                                        self._writer.bind_content(SHADOW_PURPOSE, name) in wanted)
            terms = terms | found
        # An empty or disjoint request filter otherwise admits every name of a version.
        if consent is not None and (kept := self._refused_names(scope, consent, terms.names)):
            terms = ForgetShadowTerms(terms.names - kept, terms.topics)
        if seed is not None and enforces is None:
            terms = terms | shadow_terms(seed.statement)
        for form in left:
            terms = terms | shadow_terms(f"the name {named_part(form)}")
        return self._grown_shadow(scope, terms, now, enforces=enforces)

    def record_shadow(self, scope: ScopeV1, texts: Sequence[str]) -> None:
        """Grow the scope's forget shadow by what forgotten texts name (``forget_shadow:{s}``).

        A complete in-chat forget (``explicit-request-v2``) withholds the request sentences
        with the fact, so the interactive Search can no longer read what they asked to
        forget from Evidence; their statements are recorded here instead, as keyed digests.
        """
        terms = ForgetShadowTerms()
        for text in texts:
            terms = terms | shadow_terms(text)
        writer = self._writer
        with writer.write_scope():
            now = self._clock()
            rows = self._shadow_rows(scope, self._grown_shadow(scope, terms, now), now, None)
            if rows:
                _, plan = writer.plan_rows(rows, None)
                writer.write_plan(plan)

    def restamp_names(self, scope: ScopeV1, *, since: int, at: int) -> int:
        """Stamp with ``at`` every shadow name a complete forget stamped at ``since`` or later;
        how many were.

        A rebuild replays a forget the old store admitted at ``at`` (``quotemem.agent.rebuild``),
        so the new store stamps its names with the rebuild's clock, while the messages it
        replays keep their dates. A name is lifted only by a restatement dated after its
        stamp (``core/relearn.after``), so the user's restatement after the forget would stay
        hidden. Stamped back with the forget's own time, each name stands where the old store
        put it. Topic keywords keep their stamps: they also say which hits the forget read
        (``ForgetShadow.topic_seen``), on the new store's clock.
        """
        writer = self._writer
        key = f"forget_shadow:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(key)
            if stored is None:
                return 0
            current = ForgetShadowV1.model_validate(stored["value"])
            changed = [when >= since for when in current.name_times]
            if not any(changed):
                return 0
            value = current.model_copy(update={"name_times": [
                at if moved else when for when, moved in zip(
                    current.name_times, changed, strict=True)]})
            rows = [RowWrite("control", writer.materialize_control(
                key, value.model_dump(mode="json"), stored["version"] + 1, self._clock(),
                None))]
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
        return sum(changed)

    def _shadow_rows(self, scope: ScopeV1, value: ForgetShadowV1 | None, now: int,
                     run_id: str | None) -> list[RowWrite]:
        """The row that stores a grown shadow (`_grown_shadow`)."""
        if value is None:
            return []
        writer, key = self._writer, f"forget_shadow:{scope.scope_id}"
        stored = writer.get_control(key)
        return [RowWrite("control", writer.materialize_control(
            key, value.model_dump(mode="json"), 0 if stored is None else stored["version"] + 1,
            now, run_id))]

    def _grown_shadow(
        self, scope: ScopeV1, terms: ForgetShadowTerms, now: int, *,
        enforces: int | None = None,
    ) -> ForgetShadowV1 | None:
        """The shadow holding its terms and ``terms``, as digests; None when unchanged.

        A full shadow keeps what it holds and takes no more. A complete forget (the
        ``agent`` Add mode) also stamps each term it adds, or adds again, with ``now``
        (``name_times``, ``topic_times``), so the interactive Search can tell a later
        restatement by the user from what the forget left. A forget that
        ``enforces`` an earlier one (the relearn check withholding an assistant echo of a
        forgotten fact) forgets nothing new: a term already held keeps its stamp, and a term
        it adds takes the enforced forget's time, so the user's restatement after that
        forget is still found.
        """
        writer = self._writer

        def bind(term: str) -> str:
            return writer.bind_content(SHADOW_PURPOSE, term)

        key = f"forget_shadow:{scope.scope_id}"
        stored = writer.get_control(key)
        current = None if stored is None else ForgetShadowV1.model_validate(stored["value"])
        old_names: list[str] = [] if current is None else list(current.names)
        old_topics: list[tuple[str, ...]] = [] if current is None else [
            tuple(topic) for topic in current.topics]
        stamped = self._complete()
        name_at: dict[str, int] = {} if current is None or not current.name_times else dict(
            zip(old_names, current.name_times, strict=True))
        topic_at: dict[tuple[str, ...], int] = {} if current is None or not (
            current.topic_times) else dict(zip(old_topics, current.topic_times, strict=True))
        new_names = sorted(map(bind, terms.names))
        new_topics = [tuple(sorted(set(map(bind, topic)))) for topic in terms.topics
                      if len(topic) <= MAX_SHADOW_TOPIC_TERMS]
        names: list[str] = list(dict.fromkeys(
            [*old_names, *new_names]))[:MAX_FORGET_SHADOW_TERMS]
        topics: list[tuple[str, ...]] = list(dict.fromkeys([
            *old_topics, *new_topics]))[:MAX_FORGET_SHADOW_TERMS]
        # A new forget stamps what it adds now; one enforcing an earlier forget only stamps
        # the terms the shadow lacks, with that forget's time.
        at = now if enforces is None else enforces
        if stamped:
            for name in new_names:
                if enforces is None or name not in name_at:
                    name_at[name] = at
            for topic in new_topics:
                if enforces is None or topic not in topic_at:
                    topic_at[topic] = at
        if (not names and not topics) or (
                (set(names), set(topics)) == (set(old_names), set(old_topics))
                and (not stamped or enforces is not None or not (new_names or new_topics))):
            return None
        ordered_names = sorted(names)
        ordered_topics = sorted(list(topic) for topic in topics)
        body: dict[str, object] = {"names": ordered_names, "topics": ordered_topics}
        if stamped:
            body["name_times"] = [name_at.get(name, at) for name in ordered_names]
            body["topic_times"] = [topic_at.get(tuple(topic), at) for topic in ordered_topics]
        return ForgetShadowV1.model_validate(body)

    def _write_controller(
        self, controller_id: str, grant: PrincipalGrant, epoch: int, now: int, intent: str,
    ) -> None:
        """Write the intent's global erasure controller before anything names it.

        The admission transaction's Controls name the controller as their
        writer, and the Writer accepts only an existing Run there, so the
        controller is its own first write, under the same Writer mutex. It holds
        no fence and changes nothing a reader of the scope sees. Only a crash
        separates it from the admission transaction (a failure after a write
        fails the read model closed); one controller exists per intent (its
        admission family), so that intent is spent and the client prepares again.
        The next boot ends such a controller (`abandon_orphan_controllers`).

        Raises:
            QuoteMemError: ``operation_conflict`` when the intent already has a controller.
        """
        writer = self._writer
        row = self._run_row(controller_id, "erasure_controller", "orchestrator", grant, None,
                            {"target_kind": "none", "target_id": None}, epoch, now, intent)
        if writer.indexed_reader().latest_run(
            "erasure_controller", row["idempotency_key"],
        ) is not None:
            raise QuoteMemError("operation_conflict", "The forget confirmation is not current")
        _, plan = writer.plan_rows(
            [RowWrite("run", writer.parse_row("run", row))], None,
        )
        writer.write_plan(plan)

    # Resume ---------------------------------------------------------------------------
    def resume(self, scope: ScopeV1, controller_id: str) -> ForgetOutcome:
        """Continue a forget from its durable fence phase; committed writes never repeat.

        A forget whose fence is gone completed: its outcome is read back from the
        result index. It runs in the scope's erasure turn (`quotemem.store.erasure_gate`).
        """
        with self._turn(scope, user_request()):
            try:
                return self._resume(scope, controller_id)
            finally:
                self._dropping = None

    def _resume(self, scope: ScopeV1, controller_id: str) -> ForgetOutcome:
        stones: tuple[str, ...] = ()
        while True:
            control = self._writer.get_control(fence_key(scope.scope_id, controller_id))
            if control is None:
                return replace(self._outcome(controller_id), tombstone_ids=stones)
            fence = ErasureFenceV1.model_validate(control["value"])
            stones = tuple(fence.tombstone_ids)
            step: dict[ErasurePhase, Callable[[ScopeV1, ErasureFenceV1, Row], None]] = {
                "admitting": self._apply_effects,
                "admitted": self._delete,
                "deleted": self._purge,
                "purged": self._scan,
                "scanned": self._scrub,
                "scrubbed": self._write_receipts,
                "receipted": self._release,
            }
            step[fence.phase](scope, fence, control)
            self._checkpoint(fence.phase)

    # Admit, part (b) ---------------------------------------------------------------------------
    def _apply_effects(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        ticket = self._writer.issue_ticket(fence.worker_run_id)
        now = self._clock()
        txn = self._open_txn(scope, fence.worker_run_id, now)
        valued = self._put_tombstones(scope, txn, fence, now)
        first = fence.spans[:_span_batch_end(fence.spans, 0)]
        touched = withhold_spans(
            txn, first, reason="forgotten", run_id=fence.worker_run_id,
            whole_conversation=fence.conversation is not None,
            echoes=() if fence.seed is None else fence.seed.echoes)
        offer_late(txn, touched, fence.worker_run_id, fence.late_reviews)
        counts = fence.counts.model_copy(update={
            "tombstones_written": len(valued),
            "evidence_spans_withheld": _count_newly_withheld(first, touched),
            "evidence_rows_withheld": len(touched),
        })
        # Each tombstone's value vectors go in the same transaction (``store.forget_values``).
        self._commit(scope, ticket, txn, fence, control, "admitted", counts, tombstones=True,
                     values=[*self._values_rows(scope, fence, now, valued),
                             *self._shadow_rows(scope, fence.shadow, now, ticket.run_id)],
                     spans_done=len(first), sealed_gates=None, shadow=None)

    def _put_tombstones(
        self, scope: ScopeV1, txn: TxnRows, fence: ErasureFenceV1, now: int,
    ) -> list[tuple[str, str, str]]:
        """Write the forget's new tombstones in ``txn``: each one's id, statement digest and
        embedding space, without the name's own (no count or list names it)."""
        writer = self._writer
        versions = [row for row in self._versions(fence)
                    if row["memory_id"] not in fence.replacer_ids]
        created = list(fence.created_tombstone_ids)
        valued: list[tuple[str, str, str]] = []
        # Persist the original cutoff at creation. A tombstone cannot be
        # rewritten later without advancing the erasure epoch.
        at = now if fence.replay_at is None else fence.replay_at
        naming = None if fence.naming is None else self._naming_row(scope, fence, versions, at)
        if naming is not None:
            # The name the request asked, apart: no count or list names it.
            txn.put("tombstone", sealed_tombstone(writer.withheld_seal(), naming))
        if fence.seed is not None:
            # The seed stands for the head's statement (a forget of sentences
            # has no version); a new seed tombstone took the last created id (`_with_seed`).
            stands: set[str] = (set() if fence.memory_id is None
                                or self._seed_stored(scope, fence.seed) is not None
                                else _seed_stands_for(versions, fence.memory_id))
            versions = [row for row in versions if row["object_id"] not in stands]
            pairs = {(row["snapshot"]["entity_id"], row["snapshot"]["statement_digest"])
                     for row in versions}
            if (fence.seed.entity_id, statement_digest(fence.seed.statement)) not in pairs and (
                    self._seed_stored(scope, fence.seed) is None):
                txn.put("tombstone", sealed_tombstone(
                    writer.withheld_seal(), self._seed_row(scope, fence, at, created[-1])))
                valued.append((created.pop(), statement_digest(fence.seed.statement),
                               fence.seed.embedding_space))
        for version, tombstone_id in self._creations(scope, versions, created):
            snapshot = version["snapshot"]
            stone = TombstoneRowV1.model_validate({
                "object_id": tombstone_id, "scope_kind": scope.scope_kind,
                "scope_id": scope.scope_id, "entity_id": snapshot["entity_id"],
                "about_entity_ids": snapshot["about_entity_ids"],
                "statement": snapshot["statement"],
                "statement_digest": snapshot["statement_digest"],
                "kind": snapshot["kind"], "valid_from": snapshot.get("valid_from"),
                "valid_to": snapshot.get("valid_to"),
                "time_granularity": snapshot["time_granularity"],
                "embedding": snapshot["embedding"],
                "embedding_space": snapshot["embedding_space"],
                "source_evidence_ids": version["evidence_ids"],
                "tombstone_seq": writer.get_counter(f"tombstone_seq:{scope.scope_id}") + 1,
                "forget_run_id": fence.worker_run_id, "created_at": at,
            }).model_dump(mode="json")
            txn.put("tombstone", sealed_tombstone(writer.withheld_seal(), stone))
            valued.append((tombstone_id, snapshot["statement_digest"],
                           snapshot["embedding_space"]))
        return valued

    def _check_effect(
        self, scope: ScopeV1, fence: ErasureFenceV1, now: int,
    ) -> ForgetChangedV1:
        """What a forget changes for a reader, compared before anything of it is written; one
        is refused whose whole effect would change
        a readable entry its list does not name (``store/consent.py``): the same tombstones,
        withholding, rewordings and deletions its transactions write, on the rows as they are.

        Raises:
            PlanExceeds: ``consent_exceeded``; nothing was written.
        """
        txn = self._open_txn(scope, fence.worker_run_id, now)
        self._put_tombstones(scope, txn, fence, now)
        touched = withhold_spans(
            txn, fence.spans, reason="forgotten", run_id=fence.worker_run_id,
            whole_conversation=fence.conversation is not None,
            echoes=() if fence.seed is None else fence.seed.echoes)
        offer_late(txn, touched, fence.worker_run_id, fence.late_reviews)
        for span in fence.spans:
            row = original_row(self._writer, txn.get("evidence", span.evidence_id))
            if row is not None and row["state"] == "active" and not _within(
                    span, merged_ranges(row)):
                raise PlanExceeds("consent_exceeded", "The message cannot hold these intervals")
        statements = self._tombstone_statements(txn, fence)
        while fence.rewordings and self._reword_planned(txn, fence, statements):
            pass
        worded = {} if fence.consent is None else fence.consent.reworded()
        for wording in fence.rewordings:
            item = txn.get("item", wording.memory_id)
            if item is not None and worded.get(wording.memory_id, item["statement_digest"]) != (
                    item["statement_digest"]):
                raise PlanExceeds("consent_exceeded", "A consented wording cannot be written")
        self._start_histories(txn, fence)
        self._drop(txn, _items(fence.memory_id, fence.chain_ids))
        return changed(self._writer.readable_guard().planned(
            self._writer, (scope.scope_kind, scope.scope_id), txn.written, txn.deleted,
            fence, now=now))

    def _drop(self, txn: TxnRows, memory_ids: Sequence[str]) -> None:
        """Delete the unit of these memories with every link to it, in one step."""
        unit = self._unit(txn, memory_ids)
        for link in self._incoming(txn, unit, limit=None):
            txn.delete("link", link["object_id"])
        self._delete_memory(txn, unit, ())

    def _reached(self, scope: ScopeV1, memory_ids: Iterable[str], now: int,
                 within: Set[str] | None = None,
                 ) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """What deleting these memories would also do to others, by memory id with its current
        revision: the ones that go along, the ones that return, as a fact shows again once its
        correction is gone, and the standing ones that only lose what contradicted them, as
        "I visit her" does once "I no longer visit her" is gone. The ones that return are
        deleted too, as long as they stand ``within`` what was agreed to, until nothing more
        returns; one that stood all along is deleted only when it was agreed to."""
        chosen, back = dict.fromkeys(memory_ids), dict[str, str]()
        while True:
            txn = self._open_txn(scope, None, now)
            self._drop(txn, tuple(chosen))
            diffs, before = self._writer.readable_guard().footprint(
                self._writer, (scope.scope_kind, scope.scope_id), txn.written, txn.deleted,
                now=now)
            heads = {diff.key[0]: head.object_id for diff in diffs
                     if diff.kind in (EntryKind.MEMORY, EntryKind.VERSION)
                     and (head := before.head(diff.key[0])) is not None}
            shown = {diff.key[0] for diff in diffs if diff.key[0] in heads
                     and returns(diff) and diff.key[0] not in chosen
                     and (diff.before is None if within is None else diff.key[0] in within)}
            if not shown:
                against = {diff.key[0] for diff in diffs if diff.kind is EntryKind.MEMORY
                           and diff.before is not None and returns(diff)} - chosen.keys()
                return {memory: heads[memory] for memory in sorted(heads) if (
                    "item", memory) in txn.deleted and memory not in chosen}, back, {
                    memory: heads[memory] for memory in sorted(against & heads.keys())}
            back.update((memory, heads[memory]) for memory in sorted(shown))
            chosen.update(dict.fromkeys(sorted(shown)))

    def _listed_by_any(self, scope: ScopeV1, memory_ids: Iterable[str], now: int) -> bool:
        """Whether a list still shows any of these memories, current or past. One that none
        shows (what a later memory corrected or retracted) may leave with the forget of what
        replaced it: nobody loses anything, and the wrong fact blocks nothing."""
        shown = ReadableRows(StoredRows(self._writer, scope.scope_kind, scope.scope_id), now)
        return any(shown.entry((EntryKind.MEMORY, memory_id)) is not None
                   for memory_id in memory_ids)

    def _seed_row(
        self, scope: ScopeV1, fence: ErasureFenceV1, now: int, tombstone_id: str,
    ) -> dict[str, Any]:
        """The tombstone row of a forget's seed (``ForgetSeedV1``): a forget of sentences', or
        a bundled memory's, under the head's primary entity; a seed alone's cites its sources
        (``ErasureFenceV1.sources``)."""
        seed = fence.seed
        assert seed is not None
        sources = fence.evidence_ids | set(fence.sources)
        # A shared quotation can still establish a bundled seed even when a keeper
        # protects the entire proposed mask. Citing it licenses no additional loss.
        if not sources and fence.memory_id is not None:
            txn = self._open_txn(scope, None, now)
            for span in self._head_quotes(txn, fence.memory_id):
                row = original_row(self._writer, txn.get("evidence", span.evidence_id))
                text = None if row is None else surface(row, span)
                if text and bound_spans(seed.statement, text, span):
                    sources = sources | {span.evidence_id}
        if not sources:
            raise PlanExceeds("consent_exceeded", "A proposed seed has no approved support")
        return TombstoneRowV1.model_validate({
            "object_id": tombstone_id, "scope_kind": scope.scope_kind,
            "scope_id": scope.scope_id, "entity_id": seed.entity_id, "about_entity_ids": [],
            "statement": seed.statement, "statement_digest": statement_digest(seed.statement),
            "kind": "state", "valid_from": None, "valid_to": None,
            "time_granularity": "unanchored", "embedding": list(seed.embedding),
            "embedding_space": seed.embedding_space,
            "source_evidence_ids": sorted(sources),
            "tombstone_seq": self._writer.get_counter(f"tombstone_seq:{scope.scope_id}") + 1,
            "forget_run_id": fence.worker_run_id, "created_at": now,
        }).model_dump(mode="json")

    def _naming_row(
        self, scope: ScopeV1, fence: ErasureFenceV1, versions: Sequence[Row], now: int,
    ) -> dict[str, Any] | None:
        """The tombstone of the name the forget's request asked (``ErasureFenceV1.naming``,
        "A thing is named 瑞金医院."), so a later Add withholds the name
        (``core/forgotten_names``): it cites the Evidence of the forgotten versions whose
        statement shows the name. None when none shows it, when one of the forget's own
        tombstones or a stored one gives the name already (`gives`: an entity forget with a
        naming memory), or while an entity bears it (a naming memory left readable, or one a
        later forget of the same request takes)."""
        naming = fence.naming
        assert naming is not None
        tied = tie_of(naming.statement)
        if tied is None:
            return None
        name = tied[0]
        sources = sorted({evidence_id for row in versions
                          if occurrences(name, row["snapshot"]["statement"])
                          for evidence_id in row["evidence_ids"]})
        if not sources:
            return None
        own = [(row["snapshot"]["entity_id"], row["snapshot"]["about_entity_ids"],
                row["snapshot"]["statement"]) for row in versions]
        if fence.seed is not None:
            own.append((fence.seed.entity_id, [], fence.seed.statement))
        stored = [(row["entity_id"], row["about_entity_ids"], row["statement"])
                  for row in opened_tombstones(self._writer, self._pages(TombstoneRows(
                      scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                      after_tombstone_seq=0)))]
        norm = name_norm(name)
        if any(gives(name, *stone) for stone in [*own, *stored]) or not norm or any(
                row["name_norm"] == norm for row in self._pages(EntityNameRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    name_norms=(norm,)))):
            return None
        return TombstoneRowV1.model_validate({
            "object_id": new_ulid(), "scope_kind": scope.scope_kind,
            "scope_id": scope.scope_id, "entity_id": naming.entity_id, "about_entity_ids": [],
            "statement": naming.statement, "statement_digest": statement_digest(naming.statement),
            "kind": "state", "valid_from": None, "valid_to": None,
            "time_granularity": "unanchored", "embedding": list(naming.embedding),
            "embedding_space": naming.embedding_space,
            "source_evidence_ids": sources[:MAX_TOMBSTONE_SOURCES],
            "tombstone_seq": self._writer.get_counter(f"tombstone_seq:{scope.scope_id}") + 1,
            "forget_run_id": fence.worker_run_id, "created_at": now,
        }).model_dump(mode="json")

    # Delete -------------------------------------------------------------------------------
    def _delete(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        """One transaction: a bounded batch, or the retention unit's own rows.

        The spans of S are withheld first; then the cohort of an Add owner ``admit``
        cancelled is settled (``_settle_cohort``); then the dependents are compensated
        a batch at a time after the fence's cursor; then the ``supersedes`` and
        ``contradicts`` links other memories carry to the unit's memories leave a batch
        at a time, and the pending candidates S leaves without a usable group
        expire a batch at a time, in id order after their own cursor. Once none
        is left, one transaction deletes the unit's own rows, which ``admit`` proved fit
        one transaction (``_preflight``), and freezes the Artifacts, Controls and
        deliveries the following batches delete (``_purge``). A refused dependents batch
        never ends the forget half done (`_rekey_dependents`).
        """
        writer = self._writer
        ticket = writer.issue_ticket(fence.worker_run_id)
        txn = self._open_txn(scope, fence.worker_run_id, self._clock())
        done = fence.spans_done
        if done < len(fence.spans):
            batch = fence.spans[done:_span_batch_end(fence.spans, done)]
            touched = withhold_spans(
                txn, batch, reason="forgotten", run_id=fence.worker_run_id,
                whole_conversation=fence.conversation is not None,
                echoes=() if fence.seed is None else fence.seed.echoes)
            offer_late(txn, touched, fence.worker_run_id, fence.late_reviews)
            counts = fence.counts.model_copy(update={
                "evidence_spans_withheld": fence.counts.evidence_spans_withheld
                + _count_newly_withheld(batch, touched),
                "evidence_rows_withheld": fence.counts.evidence_rows_withheld + len(touched),
            })
            self._advance(scope, ticket, txn, fence, control, counts,
                          spans_done=done + len(batch))
            return
        prefilled = self._prefilled.pop(fence.controller_run_id, None)
        if prefilled and self.keep_prefilled(txn, prefilled):
            self._advance(scope, ticket, txn, fence, control, fence.counts)
            return
        if fence.cancelled_owner_run_id is not None and self._settle_cohort(
            scope, ticket, txn, fence, control,
        ):
            return
        unit = self._unit(txn, _items(fence.memory_id, fence.chain_ids))
        statements = self._tombstone_statements(txn, fence)
        dependents = self._dependents(scope, txn, fence, unit=set(unit), statements=statements,
                                      after=fence.dependents_after, limit=_DEPENDENT_BATCH)
        if dependents:
            self._rekey_dependents(scope, ticket, txn, fence, control, statements, dependents)
            return
        if fence.rewordings and self._reword_planned(txn, fence, statements):
            self._advance(scope, ticket, txn, fence, control, fence.counts.model_copy(update={
                "dependent_requoted": fence.counts.dependent_requoted + 1}))
            return
        if self._start_histories(txn, fence):
            self._advance(scope, ticket, txn, fence, control, fence.counts)
            return
        incoming = self._incoming(txn, unit, limit=_LINK_BATCH)
        if incoming:
            for link in incoming:
                txn.delete("link", link["object_id"])
            counts = fence.counts.model_copy(update={"link": fence.counts.link + len(incoming)})
            self._advance(scope, ticket, txn, fence, control, counts)
            return
        # A pending candidate whose own statement shows a word S withholds goes too: a later
        # Add would re-enter it and send that statement to the judge (``expire_unusable``).
        expired = expire_unusable(txn, set(fence.evidence_ids), groups_of=self._groups_of,
                                  after=fence.expired_after, limit=_EXPIRY_BATCH,
                                  forgotten=self._withheld_words(txn, fence),
                                  statement_of=self._proposal_statement)
        if expired:
            counts = fence.counts.model_copy(update={
                "candidate_expired": fence.counts.candidate_expired + len(expired),
            })
            self._advance(scope, ticket, txn, fence, control, counts, expired_after=expired[-1])
            return
        removed, artifacts, controls, recalls = self._delete_unit(
            scope, txn, unit, fence.evidence_ids,
            [text for span in fence.spans if (text := _quoted_text(txn, span))],
        )
        if fence.cancelled_owner_run_id is not None:
            artifacts = tuple(sorted(
                set(artifacts) | self._orphan_proposals(txn, fence.cancelled_owner_run_id),
            ))
            if len(artifacts) > MAX_FORGET_ARTIFACTS:
                raise QuoteMemError("budget_exceeded",
                                    "The forget's retention records exceed bounds")
        erased = erase_unanchored_entities(
            txn, fence.entity_ids, participant_has_source=participant_has_source(txn),
        )
        counts = fence.counts.model_copy(update={
            **removed, "link": fence.counts.link + removed["link"], "entity_erased": len(erased),
        })
        self._commit(scope, ticket, txn, fence, control, "deleted", counts,
                     artifacts=artifacts, controls=controls, recalls=recalls)

    def _rekey_dependents(
        self, scope: ScopeV1, ticket: WriteTicket, txn: TxnRows, fence: ErasureFenceV1,
        control: Row, statements: Sequence[str], batch: Sequence[str],
    ) -> None:
        """Commit one dependents batch: each memory drops its forgotten keywords (`_rekey`).

        A batch refused before any write for good (never `_transient`) would be refused at
        every resume, and ending the forget here would leave it half done: its first memory is
        tried alone, and one refused alone keeps its keywords, which none of its words shows
        (``ErasureFenceV1.kept_keywords``); the next batch starts after it."""
        for tried, rows in ((batch, txn), (batch[:1], None)):
            txn = rows or self._open_txn(scope, fence.worker_run_id, self._clock())
            try:
                read = readability(txn)
                rekeyed = sum(1 for memory_id in tried
                              if self._rekey(txn, read, memory_id, statements))
                self._advance(scope, ticket, txn, fence, control, fence.counts.model_copy(update={
                    "dependent_requoted": fence.counts.dependent_requoted + rekeyed,
                }), dependents_after=tried[-1])
                return
            except Exception as error:
                # The fence is written with the batch: unchanged, nothing of it was. A
                # transient refusal leaves the batch to a later resume.
                if not _forget_alone(error) or _transient(error) or (
                        self._writer.get_control(cast(str, control["key"])) != control):
                    raise
                logging.getLogger(__name__).warning(
                    "A forget's dependents batch was refused: %s",
                    canonical_json(failure_reason("forget_dependents", error).to_dict()))
        self._write_progress(scope, fence, control, "admitted", fence.counts,
                             kept_keywords=(*fence.kept_keywords, batch[0]),
                             dependents_after=batch[0])

    def _settle_cohort(
        self, scope: ScopeV1, ticket: WriteTicket, txn: TxnRows, fence: ErasureFenceV1,
        control: Row,
    ) -> bool:
        """One batch settling the cancelled owner's cohort; False once settled.

        First the cancelled owner's unended child Runs fail ``erase_fenced``, a
        batch at a time; then its candidate rows that are not formal (every
        status but ``published``) leave, a batch at a time, so the next owner
        that reprocesses its requests finds each position once.
        Formal rows stay: revisions reference them, and the next owner
        re-derives their positions as unchanged. Re-entered rows of earlier
        owners keep theirs. The cancelled owner's proposals no remaining row
        cites leave with the memory's own rows (``_orphan_proposals``); its judge
        outputs, with the result indexes and snapshots that hold them, stay
        reusable by digest.
        """
        owner = cast(str, fence.cancelled_owner_run_id)
        if self._end_children(fence, control, owner):
            return True
        stale = self._cohort_candidates(scope, owner)
        if not stale:
            return False
        for candidate in stale:
            txn.delete("candidate", candidate["object_id"])
        self._commit(scope, ticket, txn, fence, control, "admitted", fence.counts,
                     holds=self._outliving_holds(scope, txn, stale, ticket))
        return True

    def _outliving_holds(
        self, scope: ScopeV1, txn: TxnRows, stale: Sequence[Row], ticket: WriteTicket,
    ) -> RowWrite | None:
        """The ``evidence_hold:{s}`` post-image keeping the batch's deleted holds.

        A pending row with ``hold_evidence`` keeps its Evidence out of Evidence
        routes. Deleting the row must not release that Evidence before the owner
        that reprocesses its request settles it, so the hold moves to the scope's
        ``evidence_hold`` Control in the deleting transaction, under the request
        the row is attributed to: the newest among its sources. The
        reprocessing owner's release removes it (``owner_lease.release_finalize``).

        Raises:
            QuoteMemError: ``reference_missing`` for a held row without its Evidence;
                ``budget_exceeded`` past the Control's bounds.
        """
        held = [row for row in stale if row["hold_evidence"]]
        if not held:
            return None
        writer = self._writer
        key = f"evidence_hold:{scope.scope_id}"
        stored = writer.get_control(key)
        requests: dict[str, set[str]] = {}
        if stored is not None:
            current = ControlRowV1.model_validate(stored).value
            if not isinstance(current, EvidenceHoldV1):
                raise QuoteMemError("binding_mismatch",
                                    "A scope's Evidence hold has another variant")
            requests = {request.request_key: set(request.evidence_ids)
                        for request in current.requests}
        for row in held:
            sources = [writer.get_row("evidence", evidence_id)
                       for evidence_id in row["held_evidence_ids"] or row["evidence_ids"]]
            present = [source for source in sources if source is not None]
            if len(present) != len(sources) or not present:
                raise QuoteMemError("reference_missing", "A held row lost its Evidence")
            newest = max(present, key=lambda source: (
                source["ingested_commit_seq"], source["ordinal"], source["part_no"]))
            request = request_key(writer, scope, newest["session_id"], newest["request_id"])
            requests.setdefault(str(request), set()).update(
                source["object_id"] for source in present)
        try:
            value = EvidenceHoldV1.model_validate({"requests": [
                {"request_key": request, "evidence_ids": sorted(parts)}
                for request, parts in sorted(requests.items())
            ]})
        except ValidationError as error:
            raise QuoteMemError("budget_exceeded",
                                "A scope's Evidence holds exceed bounds") from error
        return RowWrite("control", writer.materialize_control(
            key, value.model_dump(mode="json"), 0 if stored is None else stored["version"] + 1,
            txn.now, ticket.run_id,
        ))

    def _end_children(self, fence: ErasureFenceV1, control: Row, owner: str) -> bool:
        """Fail up to ``_COHORT_BATCH`` unended children of the cancelled owner, read under
        the Writer, with the fence's progress; False when none is left."""
        writer = self._writer
        with writer.write_scope():
            if writer.get_control(cast(str, control["key"])) != control:
                raise QuoteMemError("binding_mismatch", "The erasure fence changed under its owner")
            reader = writer.indexed_reader()
            children: list[Row] = []
            after: str | None = None
            while len(children) < _COHORT_BATCH and (
                page := reader.run_children(owner, after=after, limit=MAX_PAGE_SIZE)
            ):
                children += [child for child in page if child["status"] not in _ENDED]
                after = page[-1]["object_id"]
            if not children:
                return False
            now = self._clock()
            rows = [RowWrite("run", writer.parse_row("run", _cancelled_post_image(child, now)))
                    for child in children[:_COHORT_BATCH]]
            rows.append(self._fence_row(fence, control, fence.phase, fence.counts, now))
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
        return True

    def _cohort_candidates(self, scope: ScopeV1, owner: str) -> list[Row]:
        """Up to ``_COHORT_BATCH`` of the cancelled owner's candidates that are not formal."""
        found: list[Row] = []
        for status in ("pending", "unchanged", "rejected", "expired"):
            for row in self._pages(CandidateRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id, status=status)):
                if row["owner_run_id"] == owner:
                    found.append(row)
                    if len(found) == _COHORT_BATCH:
                        return found
        return found

    def _orphan_proposals(self, txn: TxnRows, owner: str) -> set[str]:
        """The cancelled owner's proposals no candidate row cites once ``txn`` commits.

        Its uncommitted positions never had rows and its non-formal rows left
        in the cohort batches, so their ``ProposalV2`` records, which hold
        statement text, leave in the purge batches with the retention records.
        """
        cited = {
            row["proposal_ref"] for row in txn.merged(
                "candidate", self._pages(CandidateRows(
                    scope_kind=txn.scope_kind, scope_id=txn.scope_id, status="published")),
                lambda row: row["owner_run_id"] == owner,
            )
        }
        refs = self._writer.find_logical_candidate_refs(owner, "proposal_snapshot")
        return {str(reference) for reference in refs} - cited

    @staticmethod
    def keep_prefilled(txn: TxnRows,
                        prefilled: Mapping[str, tuple[str, list[float], str]]) -> bool:
        """The step once S is withheld: keep each ``prefilled`` vector (``_prefill``) on its
        part's withheld ranges (``ForgetRemainderV1``) where the part's readable text is still
        exactly the one embedded, no byte of it withheld since and no remainder kept yet; a
        write only, no call. The interactive Search then finds the part's readable bytes by
        that vector and their own terms, never by the stored vector, which encodes every byte
        (``p_evr``): "Where do I live now?" finds "... moved to Xiamen, and I live in Xiamen now."
        once "from Chengdu" is withheld. Whether any was put in ``txn``."""
        kept = False
        for evidence_id, (text, vector, space) in sorted(prefilled.items()):
            row = txn.get("evidence", evidence_id)
            if row is None or row["state"] != "active" or not row["withheld_spans"] or any(
                    span["reason"] not in FORGET_REASONS for span in row["withheld_spans"]) or (
                    stored_remainder(row) is not None) or (
                    space != row["embedding_space"] or len(vector) != len(row["embedding"])):
                continue
            spans = [{key: value for key, value in span.items() if key != "remainder"}
                     for span in row["withheld_spans"]]
            if remainder_text(row["text"], row["byte_start"], [
                    (span["byte_start"], span["byte_end"]) for span in spans]) != text:
                continue
            spans[-1] = {**spans[-1], "remainder": {
                "ranges": [[span["byte_start"], span["byte_end"]] for span in spans],
                "embedding": vector, "embedding_space": space}}
            txn.put("evidence", {**row, "withheld_spans": spans})
            kept = True
        return kept

    def _remainder_parts(self, txn: TxnRows) -> list[tuple[Row, str]]:
        """The scope's active Evidence parts withheld only by forgets that keep no current
        remainder and still have readable words, with their readable text
        (``forget_remainder.remainder_text``), ``MAX_REMAINDERS`` at most, in id order."""
        found: list[tuple[Row, str]] = []
        for identity in self._withheld_parts(txn):
            row = txn.writer.get_row("evidence", identity)
            if row is not None and (text := readable_remainder(row)) is not None:
                found.append((row, text))
                if len(found) >= MAX_REMAINDERS:
                    return found
        return found

    def _withheld_parts(self, txn: TxnRows) -> tuple[str, ...]:
        """The ids of the scope's Evidence parts with withheld bytes, in id order.

        Every forget paged the text of every part of the scope to find the few a forget
        withheld bytes of. The scope is paged once; afterwards the Evidence rows the Writer
        names as written or deleted since (``Writer.changed_evidence_ids``, a new part
        included) are read again one by one and placed, as the scope's memories are
        (`_ScopeIndex._advanced`). A full retirement, a forgotten journal, another scope or
        more named rows than the scope has parts page it again.
        """
        writer = txn.writer
        scope = (txn.scope_kind, txn.scope_id)
        epoch = writer.storage_epoch
        kept = self._withheld_kept
        changed = None if kept is None or kept[1] != scope else writer.changed_evidence_ids(
            kept[0])
        if kept is None or changed is None or len(changed) >= kept[3]:
            reader = writer.indexed_reader()
            query = ScopeV1(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
            paged: list[str] = []
            count = 0
            after: str | None = None
            while True:
                page = reader.evidence_texts(query, after=after)
                count += len(page)
                paged.extend(part["object_id"] for part in page if part["withheld_spans"])
                if len(page) < MAX_PAGE_SIZE:
                    break
                after = page[-1]["object_id"]
            self._withheld_kept = (epoch, scope, tuple(paged), count)
            return self._withheld_kept[2]
        known = set(kept[2])
        for identity, row in zip(changed, writer.get_rows("evidence", list(changed)),
                                 strict=True):
            if row is not None and (row["scope_kind"], row["scope_id"]) == scope and (
                    row["withheld_spans"]):
                known.add(identity)
            else:
                known.discard(identity)
        self._withheld_kept = (epoch, scope, tuple(sorted(known)), kept[3])
        return self._withheld_kept[2]

    def _advance(
        self, scope: ScopeV1, ticket: WriteTicket, txn: TxnRows, fence: ErasureFenceV1,
        control: Row, counts: ForgetCountsV1, **update: Any,
    ) -> None:
        """Commit one batch's rows with the fence's progress, or the progress alone."""
        if txn.written or txn.deleted:
            self._commit(scope, ticket, txn, fence, control, "admitted", counts, **update)
        else:
            self._write_progress(scope, fence, control, "admitted", counts, **update)

    def _dependents(
        self, scope: ScopeV1, txn: TxnRows, fence: ErasureFenceV1, *,
        statements: Sequence[str], unit: Set[str] = frozenset(), after: str | None = None,
        limit: int | None = None,
    ) -> list[str]:
        """Surviving memories ``delete`` settles, in id order after ``after``: those whose head
        carries a keyword the forget drops. One that cites what the forget withholds keeps its
        statement and its quotes as they are: reads show what is left of each (``p_quote``).

        ``delete`` settles them ``limit`` at a time and moves the fence's cursor
        past each committed batch, so every dependent is settled once,
        however many there are; the final scan visits them all. The
        retention unit's memories are deleted, not compensated: only surviving
        memories are dependents, and their own rows stay as ``admit`` counted. In a user
        deletion (``fence.deleting``) no memory of the scope survives: every one goes in one
        of its pages (``agent.admin``'s ``delete_user``), so there are none, and no page
        reads every survivor against its forgotten statements, which made deleting a scope
        quadratic in its memories.
        """
        if fence.deleting:
            return []
        evidence = fence.evidence_ids
        found: list[str] = []
        for item, head in self._dependable_heads(txn, scope, evidence, statements, after):
            identity = item["object_id"]
            if identity == fence.memory_id or identity in unit or (
                    identity in fence.kept_keywords):
                continue
            if self._drops_keywords(head, statements):
                found.append(identity)
                if len(found) == limit:
                    break
        return found

    def _dependable_heads(
        self, txn: TxnRows, scope: ScopeV1, evidence: Set[str], statements: Sequence[str],
        after: str | None,
    ) -> Iterator[tuple[Row, Row]]:
        """The stored heads `_dependents` has to decide, in id order after ``after``.

        A transaction that wrote nothing reads them from the scope's index, which names the
        heads citing ``evidence`` and those whose keywords carry, beyond their own statement,
        a word ``statements`` can forbid (`_ScopeIndex.dependable`). Every other head cites
        none of it and drops no keyword, so the scan leaves it unread instead of deciding
        each head of the scope again for every forget. A transaction with writes of its own,
        or one outside a forget's reading, pages every stored head as before.
        """
        if txn.writer.head_token() is None or txn.written or txn.deleted:
            yield from self.stored_heads(txn, scope=scope, after=after)
            return
        index = self._scope_index(txn, scope)
        for place in index.dependable(evidence, forbidden_words(statements)):
            item, head = index.items[place], index.heads[place]
            if head is not None and (after is None or item["object_id"] > after):
                yield item, head

    def _drops_keywords(self, head: Row, statements: Sequence[str]) -> bool:
        """Whether a head carries a keyword the forget drops (``forgotten_keywords``).

        ``delete`` reads every surviving head of the scope against the forget's statements
        for each batch, and the final scan reads them all again. The answer depends on the
        head's statement and keywords and on those statements alone, so one forget decides
        it once per such content and the later reads of the heads it did not change take it
        from here; a head the forget rewrote has another content and is decided anew.
        """
        snapshot = head["snapshot"]
        asked = tuple(statements)
        kept = self._dropping
        if kept is None or kept[0] != asked:
            kept = self._dropping = (asked, {})
        key = (str(snapshot["statement"]), tuple(snapshot["keywords"]))
        found = kept[1].get(key)
        if found is None:
            found = kept[1][key] = bool(forgotten_keywords(key[0], key[1], statements))
        return found

    def _rekey(
        self, txn: TxnRows, read: Readability, memory_id: str, statements: Sequence[str],
    ) -> bool:
        """A readable head drops every keyword carrying a forgotten word that its
        statement and readable quotes do not show.

        A head a ``corrects_history`` row targets keeps its keywords: the row targets that
        revision, so a new head would no longer be hidden by the correction.
        """
        item = txn.get("item", memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        if head is None:
            return False
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        if not read.p_ver(snapshot) or txn.links_to("corrects_history", head["object_id"]):
            return False
        quotes = [text for index in read.p_quote(snapshot).spans
                  if (text := _quoted_text(txn, snapshot.quote_spans[index])) is not None]
        dropped = forgotten_keywords(snapshot.statement, snapshot.keywords, statements, quotes)
        if not dropped:
            return False
        rekey(txn, memory_id, keywords=[word for word in snapshot.keywords if word not in dropped],
              policy_release_ref=self._policy_release_ref or head["policy_release_ref"])
        return True

    def _tombstone_statements(self, txn: TxnRows, fence: ErasureFenceV1) -> tuple[str, ...]:
        """The statements of the forget's tombstones: what the keywords may not
        carry, whatever the forgotten versions' sensitivity. The present wording of a memory
        the forget rewords is tombstoned only so no read shows it again: what it says is not
        forgotten (`_wording_versions`)."""
        found: list[str] = []
        kept = _wording_digests(fence)
        for tombstone_id in fence.tombstone_ids:
            tombstone = opened_tombstone(self._writer, txn.get("tombstone", tombstone_id))
            if tombstone is not None and tombstone["statement"] and (
                    tombstone["statement_digest"] not in kept):
                found.append(tombstone["statement"])
        return tuple(found)

    def _compensate(
        self, scope: ScopeV1, txn: TxnRows, read: Readability, memory_id: str,
        forgotten: _Forgotten | None, statements: Sequence[str],
        rewordings: Mapping[str, ForgetRewordV1] | None = None,
    ) -> bool:
        """The ``forget_dependent`` compensation for one dependent: keep, requote or leave
        unreadable.

        A dependent the compensation choice leaves unreadable is requoted on the readable parts of
        its head's groups when ``trimmed_support`` proves they carry it;
        ``forgotten`` is None when the fence allows no trim. A requote keeps the
        version's keywords less those the forget drops. One the forget rewords
        (``rewordings``, a complete forget's) still stating its planned wording is left as it
        is when its statement changes (`_reword_planned`). For an unchanged statement
        install its admitted support first. A generic requote can otherwise leave it
        readable on a different group and prevent the planned edit from ever running.

        A head a ``corrects_history`` row targets is never rewritten, nor is a version
        such a row targets requoted: the row targets that revision, so the new head would
        no longer be hidden by the correction. Nor is a head trimmed that may
        restate a forgotten possession (``possession_entailed``), nor one still showing the
        colour or breed a forget of that detail withholds (`_detail_dependent`).
        """
        item = txn.get("item", memory_id)
        if item is None or txn.links_to("corrects_history", item["current_revision_id"]):
            return False
        wording = (rewordings or {}).get(memory_id)
        head_row = txn.get("revision", item["current_revision_id"])
        if wording is not None and head_row is not None and (
                head_row["snapshot"]["statement_digest"] == wording.base_digest):
            if wording.base_digest != statement_digest(wording.statement):
                return False
            if (forgotten is not None and item["lifecycle_state"] == "active"
                    and self._apply_wording(txn, read, head_row, wording, forgotten, statements)):
                return True
        versions = [
            _Version(row) for row in txn.merged(
                "revision", self._pages(RevisionRows(memory_id=memory_id)),
                lambda row: row["memory_id"] == memory_id,
            )
        ]

        def tombstoned(entity_id: str, digest: str) -> bool:
            return any(
                row["entity_id"] == entity_id
                for row in txn.merged("tombstone", self._pages(TombstoneRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    statement_digest=digest)), lambda row: row["statement_digest"] == digest)
            )

        choice = choose_compensation(
            versions, read, tombstoned=tombstoned, mode="forget_dependent",
        )
        if choice.action == "leave_unreadable" and forgotten is not None:
            head = max(versions, key=lambda value: value.version)
            snapshot = head.snapshot
            forgotten = _detail_dependent(forgotten, snapshot.statement)
            if forgotten is None:
                return False
            if tombstoned(snapshot.entity_id, snapshot.statement_digest) or _trim_refused(
                    txn, snapshot, forgotten):
                return False
            trimmed = _trimmed_dependent(txn, read, snapshot, forgotten)
            if trimmed is None:
                groups = _bare_name_support(txn, read, snapshot, forgotten.words)
                if not groups:
                    return False
                trimmed = TrimmedSupport(groups, tuple(snapshot.keywords))
            # As `_rekey` reads them: a memory gets one revision a batch.
            quotes = [text for group in trimmed.groups for span in group
                      if (text := _quoted_text(txn, span)) is not None]
            dropped = forgotten_keywords(snapshot.statement, trimmed.keywords,
                                         statements, quotes)
            requote_on(txn, memory_id, version=head.row, support=trimmed.groups,
                       keywords=[word for word in trimmed.keywords if word not in dropped],
                       policy_release_ref=self._policy_release_ref
                       or head.row["policy_release_ref"])
            return True
        if choice.action != "requote" or choice.revision_id is None or txn.links_to(
                "corrects_history", choice.revision_id):
            return False
        version = next(v.row for v in versions if v.object_id == choice.revision_id)
        snapshot = MemorySnapshotV2.model_validate(version["snapshot"])
        support = [[snapshot.quote_spans[index] for index in snapshot.support_groups[group]]
                   for group in choice.groups]
        quotes = [text for group in support for span in group
                  if (text := _quoted_text(txn, span)) is not None]
        dropped = forgotten_keywords(snapshot.statement, snapshot.keywords, statements, quotes)
        # requote_on also re-derives the memory's names.
        requote_on(txn, memory_id, version=version, support=support,
                   keywords=[word for word in snapshot.keywords if word not in dropped],
                   policy_release_ref=self._policy_release_ref or version["policy_release_ref"])
        return True

    def _reword_planned(self, txn: TxnRows, fence: ErasureFenceV1,
                        statements: Sequence[str]) -> bool:
        """Reword one memory the forget planned to reword (``ErasureFenceV1.rewordings``) that
        still states its present wording; True when one was written (one per batch).

        Admission tombstoned that wording (`_wording_versions`), so it is never told again; the new
        statement becomes the memory's next head on the support the prepare planned, which
        none of the plan's forgets withholds, once `_admit_wording` admits it. Otherwise the
        memory stays as the forget's withholding leaves it."""
        forgotten = self._forgotten_words(txn, fence)
        read = readability(txn)
        worded = {} if fence.consent is None else fence.consent.reworded()
        for wording in fence.rewordings:
            item = txn.get("item", wording.memory_id)
            head = None if item is None else txn.get("revision", item["current_revision_id"])
            if item is None or head is None or (
                    head["snapshot"]["statement_digest"] != wording.base_digest):
                continue
            consented = worded.get(wording.memory_id) == statement_digest(wording.statement)
            if item["lifecycle_state"] != "active" and not consented:
                continue
            if consented:  # also of a memory that is past: it stays past, in those words
                if wording.base_digest == statement_digest(wording.statement):
                    continue  # it says that already: nothing to write, now or again
                if self._write_consented(txn, read, head, wording):
                    return True
                continue
            if forgotten is None:
                # A sensitive predecessor forbids generic dependent trimming. Only
                # its linked, independently quoted replacement can still be written.
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if not linked_support(txn, snapshot, wording, statements):
                    continue
            proof = forgotten or _Forgotten(frozenset(), tuple(statements))
            if self._apply_wording(txn, read, head, wording, proof, statements):
                return True
        return False

    def _write_consented(
        self, txn: TxnRows, read: Readability, head: Row, wording: ForgetRewordV1,
    ) -> bool:
        """Write exactly the wording the consent names, on quotes of the memory itself.

        The votes or the person saw this text, so no word of it is compared with what is
        forgotten: "now commutes by ferry" may share its verb with a forgotten "commutes by
        tram". A quote the forget withholds in full stays cited and shows nothing. A keyword,
        and the time the memory was told with, stay only while the new statement or a readable
        quote shows them."""
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        if snapshot.erased or snapshot.embedding_space != wording.embedding_space or (
                len(snapshot.embedding) != len(wording.embedding)):
            return False
        # Its own quotes, also those an earlier version had: a change taken back rests on them.
        own = list(snapshot.quote_spans) + [
            span for row in txn.pages(RevisionRows(memory_id=wording.memory_id))
            if row["snapshot"]["statement_digest"] == statement_digest(wording.statement)
            for span in MemorySnapshotV2.model_validate(row["snapshot"]).quote_spans]
        groups = [list(group) for group in wording.support if all(any(
            span.evidence_id == quote.evidence_id and quote.byte_start <= span.byte_start
            and span.byte_end <= quote.byte_end for quote in own)
            for span in group)] or [[snapshot.quote_spans[at] for at in group]
                                    for group in snapshot.support_groups]
        texts = [wording.statement, *(
            _quoted_text(txn, span) or "" for group in groups for span in group
            if read.p_span(span))]
        requote_on(txn, wording.memory_id, version=head, support=groups,
                   keywords=[word for word in snapshot.keywords
                             if any(shows(text, word) for text in texts)],
                   wording=wording, dated=snapshot.time_expr.kind == "none" or any(
                       shows(text, snapshot.time_expr.text) for text in texts),
                   policy_release_ref=self._policy_release_ref or head["policy_release_ref"])
        self._start_history(txn, wording.memory_id)
        return True

    @staticmethod
    def _start_history(txn: TxnRows, memory_id: str) -> None:
        """Start a reworded memory's history at its new head: the earlier wordings tell what
        was forgotten (``MemoryRow.history_from``, ``Readability.p_old``)."""
        item = txn.get("item", memory_id)
        written = None if item is None else txn.get("revision", item["current_revision_id"])
        if item is not None and written is not None:
            txn.put("item", {**item, "history_from": written["version"]})

    def _apply_wording(
        self, txn: TxnRows, read: Readability, head: Row, wording: ForgetRewordV1,
        forgotten: _Forgotten, statements: Sequence[str],
    ) -> bool:
        """Write the planned edit on its active base only if its support still passes."""
        unchanged = wording.base_digest == statement_digest(wording.statement)
        if unchanged and (not wording.support or read.p_ver(
                MemorySnapshotV2.model_validate(head["snapshot"]))):
            return False
        keywords = self._admit_wording(txn, read, wording, forgotten, statements)
        if keywords is None:
            return False
        requote_on(txn, wording.memory_id, version=head,
                   support=[list(group) for group in wording.support],
                   keywords=list(keywords), wording=None if unchanged else wording,
                   policy_release_ref=self._policy_release_ref or head["policy_release_ref"])
        if not unchanged:
            self._start_history(txn, wording.memory_id)
        return True

    @staticmethod
    def _wording_words(statement: str, wording: ForgetRewordV1,
                       forgotten: _Forgotten) -> frozenset[str] | None:
        """What a memory stating ``statement`` reworded as ``wording`` may not show
        (``_forgotten_terms`` of both statements) less its tie's words; None when a forgotten
        statement that ties no name, nor asks to forget one ("forget my wife's name"), states
        the tie ("Sofia is my wife" forgotten as a fact, not as a name), whose words the tie
        would bring back. A request to forget a name forgets the name, which the withheld
        spans and the left-out forms hold, not its own words: "猫" of "请忘掉我的猫的名字" is
        the tie a rewording keeps ("The user has a cat." on "我的猫"), "女儿" of "忘掉我女儿学校
        的名字" what one of the daughter keeps."""
        shown = shown_terms if forgotten.any_script else support_words
        kept = {term for name in forgotten.kept
                for term in (name, *support_words(name), *fact_terms(name))}
        if contrast := _contrast_values(statement, wording, forgotten):
            # A rewording that only drops the phrases naming forgotten values as replaced (a
            # contrast tail, a clause saying one no longer holds, a place left for another)
            # states what holds now: of the forget, only the words of its names, values and
            # numbers are forgotten for it, never a word it shares with the old fact ("live"
            # of "The user used to live at 14 Oak Street." for "The user lives at 27 Pine Lane
            # now."), nor one of the value that holds now ("jonah" of a new
            # "jonah@new.example.com" for an old "jonah@old.example.com", "浙" of a new plate
            # "浙A9M105", "幼儿园" of a new "蓝湾幼儿园"), which shows none of the forgotten
            # values whole (`reworded_statement`). The values are those of the forgotten
            # statements written in English, which give their values whole ("The user works
            # at 青禾科技."): the user's own words of the request ("我原来的车牌") are a kind,
            # never a value ("车牌" of "车牌现在是浙A9M105").
            # Forbid the same Han terms the withheld spans forbid. A shared character
            # of a longer value can belong to the field itself in the source quote.
            forbidden = fact_terms if forgotten.any_script else support_words
            return _value_terms([*(told for told in forgotten.statements if english(told)),
                                 *contrast], forbidden) - kept - shown(wording.statement)
        tie: frozenset[str] = frozenset() if wording.tie is None else (
            shown(wording.tie) - {"user"})
        # Only a request for a name lets a tie stand, and then a forgotten statement showing
        # the tie's noun beside the asked name ("adopted a rabbit named Clover") vetoes none.
        if tie and not forgotten.name_asked and any(
                tie & shown(other) for other in forgotten.statements
                if not tie_descriptions([other]) and not asks_name(other)):
            return None
        # The words a name request describes the bearer by are no forgotten words either,
        # though a withheld echo of the name shows them ("猫" of "你的猫叫 Bob").
        asked = {term for other in forgotten.statements if asks_name(other)
                 for term in shown(other) if term in TIES}
        # So are the words a request for a detail names the thing by ("猫" of "我的猫是什么颜色
        # 的", "son" of "which school my son goes to"): it forgets the value.
        asked |= {term for other in forgotten.statements
                  if attribute(detail := detail_question(other))
                  for term in shown(other) if term in detail_words(detail, other)}
        # Nor is a stated colour or breed told by a wording that leaves out exactly it ("The
        # user's cat is named Bob." for "Bob is orange").
        attributed = attribute_reworded(statement, wording.statement)
        dropped = {value.casefold() for value in attributed[1]} if attributed else set[str]()

        def detailed(other: str) -> bool:
            detail = detail_request(other)
            return detail is not None and (not detail.claimed or (
                bool(dropped) and dropped <= set(detail.claimed)))

        if forgotten.name_asked or any(asks_name(other) or detailed(other)
                                       for other in forgotten.statements):
            # A request for a name forgets the name: of what the forget withholds, only the
            # words the old wording shows and the new one leaves out are forgotten ("bob" of
            # the assistant's withheld "好的，记住了，你的猫叫 Bob。", never its "猫叫").
            named = shown(statement) - shown(wording.statement)
            forgotten = replace(forgotten, words=forgotten.words & named,
                                terms=forgotten.terms & named)
            # The tie stands in either script: "奶奶" of a withheld nickname "兰兰奶奶" is the
            # tie "paternal grandmother" its rewording keeps on "我奶奶今年在学太极拳".
            covered = {kind for word in tie for kind in TIES.get(word, ())}
            tie |= {term for word, kinds in TIES.items()
                    if not word.isascii() and kinds & covered for term in shown(word)}
            # So does the kind standing for the place or organisation whose name it asks
            # ("an elementary school" of "Maple Grove Elementary", whose forgotten naming
            # "A school is named Maple Grove Elementary." shows "school" too).
            tie |= {term for value in left_out(statement, wording.statement)
                    if (kind := kind_of(value)) is not None for term in shown(kind)}
            # And the Han names the new wording keeps: "小" of a kept "小王" beside a forgotten
            # "小李" ("小李" itself stays forbidden).
            tie |= {term for term in shown(wording.statement) if not term.isascii()}
        forgotten = replace(forgotten, statements=tuple(
            other for other in forgotten.statements
            if not asks_name(other) and not detailed(other)))
        return (_forgotten_terms(forgotten, statement)
                | _forgotten_terms(forgotten, wording.statement)) - tie - asked - kept

    @staticmethod
    def _withheld_words(txn: TxnRows, fence: ErasureFenceV1) -> frozenset[str]:
        """The ``support_words`` of every span of S the transaction can read, whatever the
        fence allows to trim (``_forgotten_words``' first part)."""
        return frozenset(word for span in fence.spans
                         if (text := _quoted_text(txn, span)) is not None
                         for word in support_words(text))

    def _proposal_statement(self, reference: str) -> str:
        """The statement of a stored ``ProposalV2``; empty for one no longer stored, which
        states nothing a later Add could send."""
        try:
            body = self._writer.read_logical(reference, "proposal_snapshot")
        except QuoteMemError as error:
            if error.code != "reference_missing":
                raise
            return ""
        return cast(ProposalV2, body).statement

    def _forgotten_words(self, txn: TxnRows, fence: ErasureFenceV1) -> _Forgotten | None:
        """What no trimmed dependent may show: ``support_words`` of every span
        of S, and the statements of the forget's tombstones (``predicate_words`` reads
        each against the dependent's own statement).

        Both are frozen by ``admit`` and retained, so ``delete`` and the scan read the same words.
        None when the fence allows no trim or a span or tombstone cannot be read: then no
        dependent is trimmed.
        """
        if not fence.trim_dependents:
            return None
        restating: Sequence[QuoteSpanV1] = ()
        modifier = False
        if fence.memory_id is not None:
            stored = self._writer.get_control(fence.intent_key)
            if stored is not None:
                intent = ForgetIntentV1.model_validate(stored["value"])
                restating, modifier = intent.restating_spans, intent.modifier_only
        statements: list[str] = []
        vectors: list[tuple[tuple[float, ...], str]] = []
        kept = _wording_digests(fence)
        for tombstone_id in fence.tombstone_ids:
            tombstone = opened_tombstone(self._writer, txn.get("tombstone", tombstone_id))
            if tombstone is None:
                return None
            if tombstone["statement_digest"] in kept:
                # A wording tombstoned only so no read shows it again (`_wording_versions`).
                continue
            statements.append(tombstone["statement"])
            vectors.append((tuple(tombstone["embedding"]), tombstone["embedding_space"]))
        return self._trim_context(
            txn, fence.spans, restating, statements, vectors, fence.any_script, modifier,
            fence.name_asked, fence.asked, fence.seed, fence.rewordings)

    def _trim_context(
        self, txn: TxnRows, spans: Sequence[QuoteSpanV1], restating: Sequence[QuoteSpanV1],
        statements: Sequence[str], vectors: Sequence[tuple[tuple[float, ...], str]],
        any_script: bool, modifier: bool, name_asked: bool, asked: Collection[str],
        seed: ForgetSeedV1 | None, wordings: Sequence[ForgetRewordV1],
    ) -> _Forgotten | None:
        """The forbidden terms used by admission and the committed compensation."""
        commands = command_spans(txn, spans) if seed and wordings else set[QuoteSpanV1]()
        words: set[str] = set()
        terms: set[str] = set()
        said: list[str] = []
        for span in spans:
            if span in commands:
                continue
            if any(span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
                   and span.byte_end <= other.byte_end for other in restating):
                # A sentence withheld as restating the memory (an assistant's "Got it — Pixel,
                # your four-year-old tabby cat.") also says what a survivor's own clause says
                # ("tabby cat"); what it says of the forgotten fact is what the tombstones'
                # statements say of the survivor (``predicate_words``), forbidden below.
                continue
            text = _quoted_text(txn, span)
            if text is None:
                return None
            words |= support_words(text)
            terms |= fact_terms(text)
            said.append(text)
        return _Forgotten(frozenset(words), tuple(statements), any_script,
                          frozenset(terms), tuple(vectors), modifier=modifier,
                          name_asked=name_asked,
                          kept=self._kept_names(statements, asked), said=tuple(said),
                          projections=self._quote_cuts(seed, wordings))

    def _kept_names(self, statements: Sequence[str],
                    asked: Collection[str]) -> frozenset[str]:
        """The names of the ``statements`` the user kept: of each naming a value the user
        asked to forget (``asked``, keyed digests) beside another, the other names ("hangzhou"
        of "The user lives in Hangzhou, not Shanghai." for "forget that I lived in
        Shanghai"). No rewording reads them as forgotten."""
        if not asked:
            return frozenset()
        wanted = set(asked)
        kept: set[str] = set()
        for statement in statements:
            names = shadow_terms(statement).names
            own = {name for name in names
                   if self._writer.bind_content(SHADOW_PURPOSE, name) in wanted}
            if own:
                kept |= names - own
        return frozenset(kept)

    def _chain(self, txn: TxnRows, memory_id: str,
               restating: Sequence[QuoteSpanV1] = (), words: Sequence[str] = (),
               *, allowed: Set[str] | None = None) -> tuple[str, ...]:
        """The memories the corrections of ``memory_id`` refuted, transitively.

        A correction or retraction that changes the primary anchor creates a new
        memory, so the memories it ended by ``correct`` or ``retract`` are the
        forgotten memory's earlier versions, as a same-anchor correction's revised
        versions are. A correction the judge finds only contradicts a head,
        because it makes that head's description of an entity untrue, leaves the
        head current with a ``contradicts`` link: that head
        carries the description the correction refuted, as an ended version does,
        so the chain takes it too. Which of the two relations the judge chose must
        not decide what a forget leaves readable. A head that correction reworded
        no longer carries that description; it stays outside the chain as a
        reworded memory (``_reworded``). A ``contradicts`` link that a
        version written by no correction carries is a disagreement, not a
        refutation, and an ``update`` ends a state that was true in its time:
        neither target is in the chain; an updated target keeps its lifecycle
        (Effects) and loses only the forgotten memory's link. An update
        whose link records an explicit correction (the lean judge relates
        "<new>, not <old>" as ``update``) ended the value it refuted, so the chain
        takes its target as it would a ``correct`` one. Links on
        every revision count, since revise, merge and requote carry them; the
        selected head is CAS-bound and only an active memory gains links, so the
        chain cannot change between prepare and admission.

        A complete forget (``explicit-request-v2``) also takes every readable memory, current
        or past, that replaced by ``update`` or ``correct`` a memory the forget takes or
        leaves unreadable and whose statement still names a value of what is forgotten
        (``_replacing``): "The user goes climbing at a gym near West Lake instead of playing
        badminton." tells the badminton a forget of it is about. It goes on through the
        memories it takes, so a past replacer is found behind a current one, but a replacer
        naming only such a memory ("swimming instead of climbing") names nothing forgotten
        and stays. Such a memory can gain a link after the prepare; admission reads the chain again
        in its admission transaction and freezes it in the fence. ``restating`` are the
        sentences the forget also withholds (``prepare``'s); ``words`` those a bundled memory is
        forgotten for (``_chain_parts``).

        Returns:
            The chain's memories other than ``memory_id``, in id order.

        Raises:
            QuoteMemError: ``budget_exceeded`` past ``MAX_FORGET_CHAIN`` memories.
        """
        refuted, replacers = self._chain_parts(txn, memory_id, restating, words,
                                               allowed=allowed)
        return tuple(sorted({*refuted, *replacers}))

    def _links(self, txn: TxnRows) -> Callable[[str], Iterator[CorrectionEdge]]:
        """The correction edges of a memory's revisions that a forget follows (``_chain``)."""
        def links(current: str) -> Iterator[CorrectionEdge]:
            revisions = self._revisions(txn, current)
            verdicts = _verdicts(revisions)
            for revision in revisions:
                for link in self._links_of(txn, revision["object_id"]):
                    target = link["target_key"]
                    if link["link_type"] == "contradicts":
                        if not link["correction_requested"] or self._reworded_by(
                                txn, target, verdicts):
                            continue
                    elif link["link_type"] != "supersedes" or (
                            link["relation"] not in ("correct", "retract")
                            and not link["correction_requested"]):
                        continue
                    item = txn.get("item", target)
                    if item is None or (item["scope_kind"], item["scope_id"]) != (
                            txn.scope_kind, txn.scope_id):
                        continue
                    # A contradiction reaches here only when its link records that a
                    # correction was requested (keeps that on the link itself).
                    yield CorrectionEdge(target, link["link_type"], link["relation"],
                                         bool(link["correction_requested"]))
        return links

    def _chain_parts(
        self, txn: TxnRows, memory_id: str, restating: Sequence[QuoteSpanV1] = (),
        words: Sequence[str] = (), *, allowed: Set[str] | None = None,
        nominated: set[str] | None = None, support_only: bool = False,
        listed: Set[str] | None = None,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """``_chain`` in two parts: the memories refuted and the replacers (complete
        forgets, ``_replacing``). A replacer is forgotten for the forgotten value it names,
        not for its own one, so its versions get no tombstone (``ErasureFenceV1.replacer_ids``)
        and no forget shadow: a later memory naming only it ("swimming instead of climbing")
        stays found by Search and the memory list, its new value may be told again, and a
        memory sharing its other words ("after moving") may still be trimmed.

        ``words`` are the user's words a bundled memory is forgotten for (its
        seed's). A memory whose head names them as a value it replaced ("climbing ... instead
        of playing badminton", ``names_replaced``) goes for that value, not for its own new
        one: its replacers are read against the words and its parts naming a replaced value
        (``_bundle_values``), so "swimming instead of climbing" stays behind it, as it does
        behind the forget of the badminton memory by its id.

        A replacer an ``update`` or ``correct`` link ties to what is taken goes by the rule; an
        unlinked one is a nomination (``_replacing``): with ``allowed`` (a forget's admission
        and its prepare's final plan) only those the forget judge confirmed are taken; without
        (a prepare reading what to ask the judge) every nomination is, and each is added to
        ``nominated``. With ``listed`` (what the person or the votes agreed to) no replacer
        outside it is taken, linked or not. Each predecessor needs its own authorization.
        An unselected past memory keeps its end when its update goes (`ended_by`)."""
        every = self._links(txn)

        def links(current: str) -> Iterator[CorrectionEdge]:
            return (edge for edge in every(current) if listed is None or edge.target in listed)

        if not self._complete() or support_only:
            return correction_chain(memory_id, links), ()
        forgotten = {memory_id, *correction_chain(memory_id, links)}
        taken, replacers = self._replacing(
            txn, forgotten, self._restated_by(txn, memory_id, restating), links,
            values=self._bundle_values(txn, memory_id, forgotten, words), allowed=allowed,
            nominated=nominated, listed=listed)
        return (tuple(sorted(taken - replacers - {memory_id})), tuple(sorted(replacers)))

    def _bundle_values(self, txn: TxnRows, memory_id: str, forgotten: Set[str],
                       words: Sequence[str]) -> list[str] | None:
        """The values a bundled memory's forget is about when its head names one of the user's
        ``words`` as replaced (``_chain_parts``): the words, the head's parts naming a replaced
        value (``forget_admission.replaced_parts``) and every other statement of what the
        forget takes (its earlier versions and correction chain keep their own values); None for
        any other memory, whose replacers are read against all its statements."""
        item = txn.get("item", memory_id) if words else None
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        if head is None:
            return None
        statement = head["snapshot"]["statement"]
        if not any(names_replaced(statement, word, unsure=False) for word in words):
            return None
        return [*(text for text in self._statements(txn, forgotten) if text != statement),
                *words, *replaced_parts(statement)]

    def _restated_by(self, txn: TxnRows, memory_id: str | None,
                     restating: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None = None,
                     ) -> list[ForgottenCitation]:
        """The citation of the sentences a forget withholds as restating what it forgets, as
        admission plans them: cited by the selected head's statement, or with no memory by the
        seed's (``_restated``); none without sentences."""
        if not restating:
            return []
        item = None if memory_id is None else txn.get("item", memory_id)
        head = None if item is None else txn.get("revision", item["current_revision_id"])
        if head is not None:
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            return [_restated(snapshot.entity_id, snapshot.statement, snapshot.embedding,
                              snapshot.embedding_space, restating,
                              sensitive=bool(snapshot.sensitivity_classes),
                              about=snapshot.about_entity_ids)]
        if seed is None:
            return []
        return [_restated(USER, seed.statement, seed.embedding, seed.embedding_space, restating,
                          sensitive=bool(classify([seed.statement])))]

    def _replacing(
        self, txn: TxnRows, forgotten: Set[str], restated: Sequence[ForgottenCitation],
        links: Callable[[str], Iterable[CorrectionEdge]], about: Sequence[str] = (),
        values: Sequence[str] | None = None, allowed: Set[str] | None = None,
        nominated: set[str] | None = None, listed: Set[str] | None = None,
    ) -> tuple[set[str], set[str]]:
        """``forgotten`` with every memory that replaced one it takes or leaves unreadable and
        names a value of ``forgotten`` or of those unreadable memories (complete forgets), and
        those replacers alone.

        A memory is left unreadable when the forget's own plan, its clause keepers included,
        leaves no readable support group of it (``_left_unreadable``). Its value counts as
        forgotten only when it states a value of what the forget takes or of the user's
        ``about`` words (``forget_admission.states_value``): "The user works at Tencent.",
        left unreadable by the withheld "I play badminton every Saturday morning, and I work
        at Tencent.", states nothing forgotten, so "The user works at Alibaba now instead of
        Tencent." stays. A replacer taken brings its chain and what it cites, so another
        round reads the plan again; the rounds stop when nothing more is taken. ``values``
        replace the statements of ``forgotten`` as what is forgotten (``_bundle_values``).
        A memory no link ties to what is taken counts as a replacer too when its head, about
        the same primary entity, names such a value as replaced (``_naming_unlinked``). A
        replacer an ``update`` or ``correct`` link ties to what is taken, naming its forgotten
        value, is taken by the rule alone (its own ended or replaced part names the value's
        predicate, ``forget_admission.names_replaced``); one tied only to a memory the plan
        leaves unreadable, and an unlinked one, are nominations: with ``allowed`` only those
        the forget judge confirmed are taken; every one found is added to ``nominated``.
        With ``listed`` neither kind is taken from outside it.

        Raises:
            QuoteMemError: ``budget_exceeded`` past ``MAX_FORGET_CHAIN`` memories.
        """
        taken = set(forgotten)
        replacers: set[str] = set()
        values = self._statements(txn, forgotten) if values is None else list(values)
        statements, quotes = [*values, *about], self._quoted_texts(txn, forgotten)
        read = readability(txn)
        entities = self._entities_of(txn, forgotten)
        while True:
            # A memory that replaced one taken and names its forgotten value goes by the rule,
            # for that value alone (its own change names the value's predicate), and so does
            # one that replaced it in turn naming that value too; left unreadable, its own value
            # ("climbing") is no forgotten one.
            ruled: set[str] = set()
            pending = list(taken)
            while pending:
                for replacer in self._replacers(txn, read, pending.pop(), values):
                    if replacer not in taken and replacer not in ruled:
                        ruled.add(replacer)
                        pending.append(replacer)
            unreadable = {memory_id for memory_id in self._left_unreadable(
                txn, taken, replacers, restated) if memory_id not in ruled and states_value(
                    self._statements(txn, [memory_id]), self._quoted_texts(txn, [memory_id]),
                    statements, quotes)}
            named = [*values, *self._statements(txn, unreadable)]
            # A memory that replaced one the plan only leaves unreadable (an unreadable memory
            # still holds the words it names), and one no link ties to what is taken, are only
            # nominations: the forget judge confirms them (``allowed``).
            asked: set[str] = set()
            pending = list(unreadable)
            while pending:
                for replacer in self._replacers(txn, read, pending.pop(), named):
                    if replacer not in taken and replacer not in ruled and replacer not in asked:
                        asked.add(replacer)
                        pending.append(replacer)
            asked |= set(self._naming_unlinked(txn, read, taken | ruled | asked, named,
                                               entities))
            if nominated is not None:
                nominated.update(asked)
            if allowed is not None:
                asked &= allowed
            found = ruled | asked if listed is None else (ruled | asked) & listed
            if not found:
                return taken, replacers
            replacers |= found
            for replacer in found:
                taken |= {replacer, *correction_chain(replacer, links)}
            if len(taken) > MAX_FORGET_CHAIN + 1:
                raise QuoteMemError("budget_exceeded", "The forget chain exceeds its bound")

    def _left_unreadable(self, txn: TxnRows, taken: Set[str], replacers: Set[str],
                         restated: Sequence[ForgottenCitation]) -> set[str]:
        """The readable memories outside ``taken``, current or past, that a forget of ``taken``
        (its ``replacers`` citing only what mentions a forgotten value) withholding
        ``restated`` leaves with no readable support group: S and the clause keepers as
        admission plans them (``plan_stating``)."""
        scope = ScopeV1(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
        ordered = sorted(taken)
        reworded = self._reworded(scope, txn, ordered)
        _, _, cited = self._chain_plan(ordered, reworded, replacers=self._replaced(
            txn, sorted(taken - replacers), sorted(replacers)))
        cited = [*cited, *restated]
        keepers = [*self._keeper_groups(scope, txn, set(taken), cited),
                   *self._reworded_keepers(txn, reworded)]
        spans, live = plan_stating(cited, keepers, withdrawn=self._withdrawn(
            txn, set(taken), cited), any_script=True,
            quoted=lambda span: _quoted_text(txn, span))
        kept = {(keepers[index].memory_id, keepers[index].spans) for index in live
                if keepers[index].memory_id}
        withheld: dict[str, list[tuple[int, int]]] = {}
        for span in spans:
            withheld.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        if not withheld:
            return set()
        read = readability(txn)
        found: set[str] = set()
        index = self._scope_index(txn)
        for place in index.citing(withheld):
            item, head = index.items[place], index.heads[place]
            memory_id = item["object_id"]
            if memory_id in taken or item["lifecycle_state"] == "erased":
                continue
            if head is None or not set(withheld).intersection(head["evidence_ids"]):
                continue
            snapshot = index.snapshot(place)
            if not read.p_ver(snapshot):
                continue
            groups = [tuple(snapshot.quote_spans[index] for index in group)
                      for group in snapshot.support_groups
                      if read.p_group(snapshot.quote_spans, group)]
            if groups and not any(
                    (memory_id, group) in kept or not any(
                        start < span.byte_end and span.byte_start < end
                        for span in group for start, end in withheld.get(span.evidence_id, ()))
                    for group in groups):
                found.add(memory_id)
        return found

    def _replacers(self, txn: TxnRows, read: Readability, memory_id: str,
                   values: Sequence[str]) -> list[str]:
        """The readable memories of the scope, current or past, that replaced ``memory_id`` (an
        ``update`` or ``correct`` link on any of their revisions) and whose head statement
        names one of ``values`` (``forget_admission.names_replaced``)."""
        found: list[str] = []
        for link in txn.links_to("supersedes", memory_id):
            if link["relation"] not in ("update", "correct"):
                continue
            source = txn.get("revision", link["source_revision_id"])
            item = None if source is None else txn.get("item", source["memory_id"])
            if item is None or item["lifecycle_state"] == "erased" or (
                    item["scope_kind"], item["scope_id"]) != (txn.scope_kind, txn.scope_id):
                continue
            head = txn.get("revision", item["current_revision_id"])
            if head is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            if read.p_ver(snapshot) and any(names_replaced(snapshot.statement, value)
                                            for value in values):
                found.append(item["object_id"])
        return found

    def _naming_unlinked(self, txn: TxnRows, read: Readability, taken: Set[str],
                         values: Sequence[str], entities: Set[str]) -> list[str]:
        """The readable memories outside ``taken``, current or past, that no link ties to what a
        complete forget takes but whose head, about one of the same primary ``entities``,
        names one of ``values`` as a value it replaced, ended or left
        (``forget_admission.names_replaced``, never failing closed on a guess): "The user
        moved from Shanghai to Hangzhou last month." stored beside "The user lives in
        Shanghai." with no update link. "The user's sister moved from Shanghai." is about
        another entity and stays."""
        found: list[str] = []
        index = self._scope_index(txn)
        # A kept index reads each head's readability once, as ``read`` (the transaction's) does.
        kept = self._kept_index(txn) is index
        for place in index.everywhere():
            item = index.items[place]
            if item["lifecycle_state"] == "erased" or index.heads[place] is None:
                continue
            memory_id, snapshot = item["object_id"], index.snapshot(place)
            if memory_id in taken:
                continue
            if snapshot.entity_id in entities and (
                    index.readable(place) if kept else read.p_ver(snapshot)) and any(
                    not other_subject(value, snapshot.statement)
                    and names_replaced(snapshot.statement, value, unsure=False)
                    for value in values):
                found.append(memory_id)
        return found

    def citing_heads(
        self, scope: ScopeV1, evidence: Set[str],
    ) -> dict[str, MemorySnapshotV2]:
        """Readable heads citing any of these parts, including past memories."""
        with self._writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            index = self._scope_index(txn)
            return {index.items[pos]["object_id"]: index.snapshot(pos)
                    for pos in index.citing(evidence) if index.readable(pos)}

    def stored_heads(
        self, txn: TxnRows, *, scope: ScopeV1 | None = None, after: str | None = None,
    ) -> Iterator[tuple[Row, Row]]:
        """Reuse an unmodified full scope. Keep cursor and overlay reads paged."""
        if after is not None or txn.writer.head_token() is None or txn.written or txn.deleted:
            reader = txn.writer.indexed_reader()
            query = MemoryTableRows(
                scope_kind=txn.scope_kind if scope is None else scope.scope_kind,
                scope_id=txn.scope_id if scope is None else scope.scope_id)
            while True:
                page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
                for item, head in txn.heads(page):
                    if head is not None:
                        yield item, head
                if len(page) < MAX_PAGE_SIZE:
                    return
                after = page[-1]["object_id"]
        index = self._scope_index(txn, scope)
        for item, head in zip(index.items, index.heads, strict=True):
            if head is not None:
                yield item, head

    def selected_heads(
        self, txn: TxnRows,
    ) -> Iterator[tuple[Row, Row, MemorySnapshotV2]]:
        """Read every stored head through the same index as a forget preview."""
        if txn.writer.head_token() is None or txn.written or txn.deleted:
            query = MemoryTableRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
            for item, head in txn.heads(txn.pages(query), sources=True):
                if head is not None:
                    yield item, head, MemorySnapshotV2.model_validate(head["snapshot"])
            return
        index = self._scope_index(txn)
        for place, head in enumerate(index.heads):
            if head is not None:
                yield index.items[place], head, index.snapshot(place)

    def head_readability(self, txn: TxnRows) -> Readability:
        """Read only the support headers for an uninterrupted walk of selected heads.

        The caller holds the Writer until the walk ends. Neither the headers nor
        eligibility survive that walk. A missing citation takes the usual point read.
        """
        if txn.writer.head_token() is None or txn.written or txn.deleted:
            return readability(txn)
        index = self._scope_index(txn)
        ids = list(dict.fromkeys(part for head in index.heads if head is not None
                                 for part in head["evidence_ids"]))
        return readability(txn, headers=txn.writer.indexed_reader().evidence_read_headers(ids))

    def _scope_index(self, txn: TxnRows, scope: ScopeV1 | None = None) -> _ScopeIndex:
        """The index of a scope (``txn``'s by default) as ``txn`` reads it (`_ScopeIndex`).

        A prepare's preview plans every target in every round over one transaction that writes
        nothing (``preview_plan``), and so does a confirmation's withhold (``withhold``): the
        index of such a transaction is kept while the store's rows stay as they were read
        (``Writer.storage_epoch``). A transaction that writes, and any other scope, read one
        afresh at each call."""
        where = ((txn.scope_kind, txn.scope_id) if scope is None
                 else (scope.scope_kind, scope.scope_id))
        kept = self._kept_index(txn)
        if kept is not None and kept.scope == where:
            return kept
        epoch = self._writer.storage_epoch
        previous = self._index_kept
        index = _ScopeIndex(txn, self._pages(MemoryTableRows(
            scope_kind=where[0], scope_id=where[1])), where,
            None if previous is None else previous[2], self._publisher.published_head)
        if (where == (txn.scope_kind, txn.scope_id) and not (txn.written or txn.deleted)
                and self._writer.storage_epoch == epoch):
            self._index_kept = (txn, epoch, index)
        return index

    def _kept_index(self, txn: TxnRows) -> _ScopeIndex | None:
        """The kept index of ``txn``, while it writes nothing and the stored rows stay."""
        kept = self._index_kept
        if kept is None or kept[0] is not txn or kept[1] != self._writer.storage_epoch or (
                txn.written or txn.deleted):
            return None
        return kept[2]

    def _entities_of(self, txn: TxnRows, memory_ids: Iterable[str]) -> set[str]:
        """The primary entities of the memories' heads."""
        found: set[str] = set()
        for memory_id in memory_ids:
            item = txn.get("item", memory_id)
            head = None if item is None else txn.get("revision", item["current_revision_id"])
            if head is not None:
                found.add(MemorySnapshotV2.model_validate(head["snapshot"]).entity_id)
        return found

    def _statements(self, txn: TxnRows, memory_ids: Iterable[str]) -> list[str]:
        """The statements of every version of the memories, in id order."""
        return [revision["snapshot"]["statement"] for memory_id in sorted(memory_ids)
                for revision in self._revisions(txn, memory_id)]

    def _quoted_texts(self, txn: TxnRows, memory_ids: Iterable[str]) -> list[str]:
        """The quoted words of every version of the memories, readable or not."""
        texts: list[str] = []
        for memory_id in sorted(memory_ids):
            for revision in self._revisions(txn, memory_id):
                for raw in revision["snapshot"].get("quote_spans", ()):
                    text = self._span_text(QuoteSpanV1.model_validate(raw))
                    if text is not None:
                        texts.append(text)
        return texts

    def _span_text(self, span: QuoteSpanV1) -> str | None:
        """The words of one span of an Evidence row, withheld or not; None when the row is
        gone."""
        row = original_row(self._writer, self._writer.get_row("evidence", span.evidence_id))
        if row is None:
            return None
        raw = row["text"].encode("utf-8")
        return raw[span.byte_start - row["byte_start"]:span.byte_end - row["byte_start"]
                   ].decode("utf-8", "replace")

    def promotions(self, scope: ScopeV1, memory_ids: Sequence[str], *,
                   restating: Sequence[QuoteSpanV1] = (), seed: ForgetSeedV1 | None = None,
                   about: Sequence[str] = (), bundled: Set[str] = frozenset(),
                   allowed: Set[str] | None = None) -> list[str]:
        """The memories a complete forget by statement also takes as targets (``replacing``).

        A plan of ``memory_ids`` withholding ``restating`` (with no memory, under ``seed``)
        leaves a memory it does not take unreadable, its clause keepers included
        (``_left_unreadable``: a past "The user plays badminton every Saturday morning at a
        club in Xuhui." whose sentence it withholds); when a readable memory replaced that memory
        and still names its value, the plan takes the memory itself, so that memory's forget
        takes its replacer as its chain does (``_chain``). Only a memory stating a value of
        the targets or of the user's ``about`` words is taken so
        (``forget_admission.states_value``): one the plan only leaves unreadable as part of a
        withheld sentence is not. A ``bundled`` memory is planned as forgotten for the ``about``
        words (``_chain_parts``). Writes nothing.

        Returns:
            Those memories in id order; empty for a forget that is not complete.
        """
        if not self._complete():
            return []
        writer = self._writer
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            selected = self._restating(scope, restating)
            taken: set[str] = set()
            replacers: set[str] = set()
            present = [memory_id for memory_id in memory_ids
                       if txn.get("item", memory_id) is not None]
            for position, memory_id in enumerate(present):
                refuted, replaced = self._chain_parts(
                    txn, memory_id, selected if position == 0 else (),
                    about if memory_id in bundled else (), allowed=allowed)
                taken |= {memory_id, *refuted, *replaced}
                replacers |= set(replaced)
            restated = self._restated_by(txn, present[0] if present else None, selected, seed)
            read = readability(txn)
            statements = [*self._statements(txn, taken - replacers), *about]
            quotes = self._quoted_texts(txn, taken - replacers)
            found = [memory_id for memory_id in sorted(
                self._left_unreadable(txn, taken, replacers, restated))
                     if states_value(self._statements(txn, [memory_id]),
                                     self._quoted_texts(txn, [memory_id]), statements, quotes)
                     and self._replacers(txn, read, memory_id,
                                         self._statements(txn, [memory_id]))]
            if len(found) > MAX_FORGET_CHAIN:
                raise QuoteMemError("budget_exceeded", "The forget chain exceeds its bound")
            return found

    def affected(
        self, scope: ScopeV1, memory_ids: Sequence[str], *,
        restating: Sequence[QuoteSpanV1] = (), seed: ForgetSeedV1 | None = None,
        allowed: Set[str] | None = None,
    ) -> list[tuple[str, Literal["unreadable", "forgotten"], str | None]]:
        """What a complete plan of ``memory_ids`` changes besides them, for its prepare to name
        before the user confirms: every memory their forgets take with them (``chains``:
        the memories its corrections refuted and the replacers naming a forgotten value),
        ``forgotten``, then every readable memory the plan may leave unreadable (``preview``),
        ``forgotten`` when all its quotes lie in what the plan withholds, each with its head
        statement. Empty for a forget that is not complete. Writes nothing."""
        if not self._complete():
            return []
        taken = self.chains(scope, memory_ids, restating=restating, allowed=allowed)
        found: dict[str, Literal["unreadable", "forgotten"]] = dict.fromkeys(taken, "forgotten")
        for memory_id, covered in self.preview(scope, memory_ids, restating=restating,
                                               seed=seed, allowed=allowed):
            found.setdefault(memory_id, "forgotten" if covered else "unreadable")
        writer = self._writer
        rows: list[tuple[str, Literal["unreadable", "forgotten"], str | None]] = []
        for memory_id, effect in found.items():
            item = writer.get_row("item", memory_id)
            head = None if item is None else writer.get_row("revision",
                                                            item["current_revision_id"])
            rows.append((memory_id, effect,
                         None if head is None else head["snapshot"]["statement"] or None))
        return rows

    def chains(self, scope: ScopeV1, memory_ids: Sequence[str], *,
               restating: Sequence[QuoteSpanV1] = (), bundled: Set[str] = frozenset(),
               words: Sequence[str] = (), allowed: Set[str] | None = None) -> list[str]:
        """The memories a plan of ``memory_ids`` forgets besides them (their ``_chain``, the first
        with ``restating``, a ``bundled`` one's for the user's ``words``), in id order, so a
        prepare can name each one. Writes nothing."""
        writer = self._writer
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            found: set[str] = set()
            for position, memory_id in enumerate(memory_ids):
                if txn.get("item", memory_id) is not None:
                    found.update(self._chain(txn, memory_id,
                                             restating if position == 0 else (),
                                             words if memory_id in bundled else (),
                                             allowed=allowed))
            return sorted(found - set(memory_ids))

    def tombstoned(self, scope: ScopeV1, memory_ids: Sequence[str], *,
                   restating: Sequence[QuoteSpanV1] = (), bundled: Set[str] = frozenset(),
                   words: Sequence[str] = (), allowed: Set[str] | None = None,
                   ) -> list[tuple[str, tuple[str, ...], tuple[float, ...], str]]:
        """The statements, keywords and vectors (with their embedding spaces) a plan of
        ``memory_ids`` tombstones, as ``chains``
        plans them: each memory's and the memories it refutes, every version of each, but no
        replacer's (``_chain_parts``) and, for a ``bundled`` memory, the user's ``words`` in its
        stead: what its forget shadow names (``_shadow``). The memories are
        forgotten in order, so one an earlier one's forget took is forgotten earlier and
        tombstones nothing of its own. Writes nothing."""
        writer = self._writer
        found: list[tuple[str, tuple[str, ...], tuple[float, ...], str]] = []
        taken: set[str] = set()
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            for position, memory_id in enumerate(memory_ids):
                if txn.get("item", memory_id) is None or memory_id in taken:
                    continue
                refuted, replacers = self._chain_parts(
                    txn, memory_id, restating if position == 0 else (),
                    words if memory_id in bundled else (), allowed=allowed)
                taken |= {memory_id, *refuted, *replacers}
                if memory_id in bundled:
                    found += [(text, (), (), "") for text in words]
                for stated in ((memory_id,) if memory_id not in bundled else ()) + refuted:
                    found += [(cast(str, revision["snapshot"]["statement"]),
                               tuple(cast(list[str], revision["snapshot"].get("keywords") or [])),
                               tuple(cast(list[float],
                                          revision["snapshot"].get("embedding") or [])),
                               cast(str, revision["snapshot"].get("embedding_space") or ""))
                              for revision in self._revisions(txn, stated)
                              if revision["snapshot"].get("statement")]
        return found

    def nominations(self, scope: ScopeV1, memory_ids: Sequence[str], *,
                    restating: Sequence[QuoteSpanV1] = (), bundled: Set[str] = frozenset(),
                    words: Sequence[str] = ()) -> list[str]:
        """The memories a complete plan of ``memory_ids`` would take beyond its base links
        and its linked replacers were every word rule's nomination confirmed: the
        unlinked memories naming a forgotten value as replaced (``_chain_parts``), in id order.
        The prepare asks the forget judge about each (``forget_pick.tells``); empty for a
        forget that is not complete. Writes nothing."""
        if not self._complete():
            return []
        writer = self._writer
        with writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            found: set[str] = set()
            for position, memory_id in enumerate(memory_ids):
                if txn.get("item", memory_id) is not None:
                    self._chain_parts(txn, memory_id, restating if position == 0 else (),
                                      words if memory_id in bundled else (), nominated=found)
            return sorted(found - set(memory_ids))

    def _replaced(self, txn: TxnRows, forgotten: Sequence[str],
                  replacers: Sequence[str]) -> dict[str, list[str]]:
        """Each replacer with the statements and quoted words of what the forget takes for its
        own sake, the values a replacer's quotes are read against (``_chain_plan``)."""
        values = ([*self._statements(txn, forgotten), *self._quoted_texts(txn, forgotten)]
                  if replacers else [])
        return {replacer: values for replacer in replacers}

    def _chain_plan(
        self, memory_ids: Sequence[str], reworded: Sequence[str] = (), *,
        replacers: Mapping[str, Sequence[str]] | None = None,
        narrowing: Mapping[str, Sequence[str]] | None = None,
        exact: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[list[ForgetVersionSelection], list[str], list[ForgottenCitation]]:
        """D, the anchored entities and what each version cites.

        A replacer (``replacers``, with the forgotten values it names, ``_chain_parts``)
        cites only the clauses of its quotes that mention one of them, or that no test can
        read against them (``forget_admission.mentions``, ``_mentioning``): of "搬家后我改去
        西湖附近的攀岩馆攀岩了，不再打羽毛球。" it cites "不再打羽毛球", so another memory quoting
        the first clause keeps it readable. Each such clause is cut to its parts naming a
        replaced value when its rest mentions none of them, or none of its ``narrowing``
        values (a named bundle's: the user's words alone, ``_bundle_values``).

        A replacer the forget rewords (``exact``, with the names and values its new wording
        leaves out) cites only their occurrences in its quotes ("上海" of "我上个月从上海搬到了
        杭州"), so the rest of its sentence stays readable for its new wording.

        Each memory contributes ``plan_forget_admission`` over its complete revision
        chain; a pair two memories share keeps the version of the first (the selected
        memory comes first), so admission and its part (b) pair the same versions with the
        planned tombstone ids. Each reworded memory adds to D the wordings it had
        before a forgotten correction reworded it (``plan_earlier_wordings``), never
        to the citations: it survives and its head keeps its quotes.
        Admission derives S from the citations with ``plan_stating_spans``.

        Raises:
            QuoteMemError: ``binding_mismatch`` for a memory already gone.
        """
        versions: dict[tuple[str, str], ForgetVersionSelection] = {}
        entities: set[str] = set()
        cited: list[ForgottenCitation] = []
        for memory_id in memory_ids:
            item = self._writer.get_row("item", memory_id)
            if item is None:
                raise QuoteMemError("binding_mismatch",
                                    "A forgotten Item went before its tombstones")
            revisions = sorted(self._pages(RevisionRows(memory_id=memory_id)),
                               key=lambda row: row["version"])
            selection = _plan_selection(item, revisions)
            for version in selection.versions:
                snapshot = version.snapshot
                versions.setdefault((snapshot.entity_id, snapshot.statement_digest), version)
            values = (replacers or {}).get(memory_id)
            narrow = (narrowing or {}).get(memory_id)
            left = (exact or {}).get(memory_id)
            if left is not None:
                cited.extend(replace(citation, groups=tuple(group for group in (
                    tuple(part for span in spans for part in self._occurrences(span, left))
                    for spans in citation.groups) if group)) for citation in selection.cited)
                continue
            cited.extend(selection.cited if values is None else [
                replace(citation, groups=tuple(group for group in (
                    tuple(part for span in spans
                          for part in self._mentioning(span, values, narrow))
                    for spans in citation.groups) if group))
                for citation in selection.cited])
            entities.update(
                entity for revision in revisions
                for entity in _entities(MemorySnapshotV2.model_validate(revision["snapshot"]))
                if entity != "user"
            )
        verdicts = frozenset(ref for memory_id in memory_ids for ref in _verdicts(
            self._pages(RevisionRows(memory_id=memory_id))))
        for memory_id in reworded:
            revisions = [RevisionRowV2.model_validate(row)
                         for row in self._pages(RevisionRows(memory_id=memory_id))]
            for version in plan_earlier_wordings(revisions, verdicts):
                snapshot = version.snapshot
                versions.setdefault((snapshot.entity_id, snapshot.statement_digest), version)
        return [versions[pair] for pair in sorted(versions)], sorted(entities), cited

    def _occurrences(self, span: QuoteSpanV1, values: Sequence[str]) -> list[QuoteSpanV1]:
        """Where a quote shows each of ``values`` (``forget_reword.value_pattern``); the whole
        quote when its words cannot be read."""
        text = self._span_text(span)
        if text is None:
            return [span]
        return [span.model_copy(update={
            "byte_start": span.byte_start + len(text[:match.start()].encode("utf-8")),
            "byte_end": span.byte_start + len(text[:match.end()].encode("utf-8"))})
            for value in values for match in value_pattern(value).finditer(text)]

    def _mentioning(self, span: QuoteSpanV1, values: Sequence[str],
                    narrow: Sequence[str] | None = None) -> list[QuoteSpanV1]:
        """The clauses of a quote, cut at clause marks in any script, that mention one of
        ``values`` or that no test reads against them (``forget_admission.mentions``), each
        cut to its parts naming a value as replaced when the rest mentions none of them, or
        of ``narrow`` when given (``forget_admission.naming_parts``: "instead of playing
        badminton"); the whole quote when its words cannot be read, so it is withheld."""
        text = self._span_text(span)
        if text is None:
            return [span]
        found: list[QuoteSpanV1] = []
        start = 0
        for end in [*(match.start() for match in _CLAUSE_MARKS.finditer(text)), len(text)]:
            clause = text[start:end]
            lead = start + len(clause) - len(clause.lstrip())
            body = clause.strip()
            if body and mentions(body, values):
                for low, high in naming_parts(body, values if narrow is None else narrow):
                    first = span.byte_start + len(text[:lead + low].encode("utf-8"))
                    found.append(span.model_copy(update={
                        "byte_start": first,
                        "byte_end": first + len(body[low:high].encode("utf-8"))}))
            start = end + 1
        return found

    def _reworded_by(self, txn: TxnRows, memory_id: str, verdicts: Set[str]) -> bool:
        """Whether one of a memory's versions is a rewording under one of ``verdicts``."""
        return bool(verdicts) and any(
            revision["reason_code"] == "rewording"
            and revision["snapshot"].get("verdict_ref") in verdicts
            for revision in self._revisions(txn, memory_id))

    def _reworded(self, scope: ScopeV1, txn: TxnRows, forgotten: Sequence[str]) -> tuple[str, ...]:
        """The surviving memories a forgotten correction reworded.

        A rewording carries the verdict of the correction that caused it. An active memory
        outside the forgotten set is reworded when its head is such a rewording, or when
        a forgotten version's ``contradicts`` link targets it and one of its versions is
        (a head revised again after its rewording is found only through that link).
        Read under the Writer mutex in the admission transaction and frozen in the fence.

        Raises:
            QuoteMemError: ``budget_exceeded`` past ``MAX_FORGET_CHAIN`` memories.
        """
        verdicts = frozenset(ref for memory_id in forgotten
                             for ref in _verdicts(self._revisions(txn, memory_id)))
        if not verdicts:
            return ()
        excluded = set(forgotten)
        found: set[str] = set()
        for memory_id in forgotten:
            for revision in self._revisions(txn, memory_id):
                for link in self._links_of(txn, revision["object_id"]):
                    target = link["target_key"]
                    if (link["link_type"] == "contradicts" and target not in excluded
                            and self._reworded_by(txn, target, verdicts)):
                        found.add(target)
        index = self._scope_index(txn, scope)
        for place in index.carrying(verdicts):
            item = index.items[place]
            if item["object_id"] in excluded:
                continue
            head = index.heads[place]
            if head is not None and head["reason_code"] == "rewording" and (
                    head["snapshot"].get("verdict_ref") in verdicts):
                found.add(item["object_id"])
        active = sorted(memory_id for memory_id in found
                        if (item := txn.get("item", memory_id)) is not None
                        and item["lifecycle_state"] == "active")
        if len(active) > MAX_FORGET_CHAIN:
            raise QuoteMemError("budget_exceeded", "The forget's reworded Items exceed their bound")
        return tuple(active)

    def _reworded_keepers(self, txn: TxnRows, reworded: Sequence[str]) -> list[KeeperGroup]:
        """The readable groups of each reworded head, kept as its own support (path f)."""
        read = readability(txn)
        keepers: list[KeeperGroup] = []
        for memory_id in reworded:
            item = txn.get("item", memory_id)
            head = None if item is None else txn.get("revision", item["current_revision_id"])
            if head is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            if snapshot.erased or not read.p_ver(snapshot):
                continue
            for group in snapshot.support_groups:
                if read.p_group(snapshot.quote_spans, group):
                    keepers.append(KeeperGroup(
                        frozenset(), tuple(snapshot.quote_spans[index] for index in group),
                        sensitive=bool(snapshot.sensitivity_classes), reworded=True,
                        memory_id=memory_id))
        return keepers

    def _withdrawn(self, txn: TxnRows, forgotten: Set[str],
                   cited: Sequence[ForgottenCitation]) -> frozenset[tuple[str, str]]:
        """The names a forgotten version gives that no surviving memory gives."""
        given = {pair for version in cited for pair in version.names}
        return frozenset(given - self.surviving_names(
            txn, forgotten, {entity for entity, _ in given}))

    @staticmethod
    def surviving_names(txn: TxnRows, forgotten: Set[str],
                        entities: Set[str]) -> set[tuple[str, str]]:
        """Names given by a memory outside the proposed targets, for both chat and admission."""
        return {(row["entity_id"], row["name_norm"]) for entity in entities
                for row in txn.names_of(entity) if row["naming_memory_id"] not in forgotten}

    def _planned_trim(
        self, txn: TxnRows, read: Readability, scope: ScopeV1,
        withheld: Mapping[str, Sequence[tuple[int, int]]], restating: Sequence[QuoteSpanV1],
        plans: Sequence[Sequence[ForgottenCitation]], *, modifier: bool = False,
    ) -> Callable[[MemorySnapshotV2], bool]:
        """Whether privacy compensation trims a dependent the ``plans`` (what each cites) keep only
        on their parts, read as it reads one after their forgets (``_compensate``): ``withheld``
        withheld too, the words of S less the sentences restating the fact (``restating``)
        and the plans' cited statements as the tombstones', so the preview never names one
        kept that ends unreadable ("The user has a daughter." quoting "我的三岁女儿叫小美"
        beside a forgotten "The user's daughter 小美 is three years old.": its only readable
        clause holds 小美). Every forget's S is read at once, which forbids no fewer words
        than any one of them."""
        held = self._restating(scope, restating)
        words: set[str] = set()
        terms: set[str] = set()
        for evidence_id, ranges in withheld.items():
            for start, end in ranges:
                span = QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end)
                if any(span.evidence_id == other.evidence_id
                       and other.byte_start <= span.byte_start
                       and span.byte_end <= other.byte_end for other in held):
                    continue
                text = _quoted_text(txn, span)
                if text is not None:
                    words |= support_words(text)
                    terms |= fact_terms(text)
        cited = [version for versions in plans for version in versions if version.statement]
        forgotten = _Forgotten(
            frozenset(words), tuple(version.statement for version in cited), True,
            frozenset(terms), tuple((version.vector, version.space) for version in cited),
            modifier=modifier)
        planned = _planned_read(read, withheld)

        def trims(snapshot: MemorySnapshotV2) -> bool:
            if _trim_refused(txn, snapshot, forgotten):
                return False
            return _trimmed_dependent(txn, planned, snapshot, forgotten) is not None or bool(
                _bare_name_support(txn, planned, snapshot, forgotten.words))

        return trims

    def _seed_asking(self, scope: ScopeV1, txn: TxnRows,
                     restated: ForgottenCitation) -> ForgottenCitation:
        """The citation of a forget of sentences under the user's words (``restated``), giving
        the names those words ask (``_NAME_ASKED``), so the plan keeps them nowhere and no
        clause showing one stays ("陈雅琴" of "我女儿的钢琴老师叫陈雅琴" for "忘掉我女儿钢琴老师的
        名字", whose judge picked the sentence alone). Every name a readable memory gives that
        the sentences show is asked, whether a bare keeper gives it or not, unless each memory
        giving it keeps it for those words (``bare_name_stays``, read on its own entity's ties,
        ``names_tied``): a name the words' tie chain does not resolve goes, failing closed.
        Unchanged for words asking no name."""
        statement = restated.statement
        if not _NAME_ASKED.search(statement):
            return restated
        texts = [text for group in restated.groups for span in group
                 if (text := _quoted_text(txn, span))]
        read = readability(txn)
        heads: list[tuple[str, MemorySnapshotV2]] = []
        index = self._scope_index(txn, scope)
        for place in index.everywhere():
            row, head = index.items[place], index.heads[place]
            if head is None or row["lifecycle_state"] != "active":
                continue
            snapshot = index.snapshot(place)
            if read.p_ver(snapshot):
                heads.append((row["object_id"], snapshot))
        names = {entry.name for _, snapshot in heads for entry in given_naming(snapshot.naming)}
        tied = names_tied((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
                          for _, snapshot in heads)
        shown: dict[tuple[str, str], list[MemorySnapshotV2]] = {}
        for _, snapshot in heads:
            for entry in given_naming(snapshot.naming):
                if entry.entity_id != USER and any(
                        token_contained(entry.name, text) for text in texts):
                    shown.setdefault((entry.entity_id, name_norm(entry.name)), []).append(
                        snapshot)
        asked = frozenset(pair for pair, givers in shown.items() if not all(
            bare_name_stays(snapshot, [statement], names, (), tied, told=False)
            for snapshot in givers))
        return replace(restated, names=restated.names | asked) if asked else restated

    def _keeper_groups(
        self, scope: ScopeV1, txn: TxnRows, forgotten: Set[str],
        cited: Sequence[ForgottenCitation],
    ) -> list[KeeperGroup]:
        """The readable groups of the surviving memories a forget may keep.

        A survivor is an ``active`` memory outside the forgotten set whose head
        passes ``p_ver`` now and cites an Evidence row a forgotten version cites. A
        survivor a recorded link joins to a forgotten memory, in either direction,
        is none: a memory the forgotten memory contradicts, corrects or supersedes
        carries the very description the forget is about (a corrected kind).
        Each group of a survivor that passes ``p_group`` is a keeper group, marked
        ``bare`` when the head anchors one entity alone, names it by type only
        (``named_by_type``); ``plan_stating_spans`` keeps only exact name subspans
        inside its quotes, using sensitivity from each snapshot. Sensitive heads keep
        nothing; bare names keep nothing after any sensitive forgotten version.
        The type must be exactly an allowlisted neutral kind, never a role or clause.
        Bare names need no anchor on the forgotten version: a split
        user-only fact can still quote the name. Each keeper also carries its
        head's statement, anchors and quoted text for the detail keeper
        (``detail_names``) and the referent keeper (``referent_spans``), which a
        survivor naming nothing may also be. A non-naming survivor also carries its
        primary entity's names that pass ``p_name`` from surviving naming memories, only for
        the exact descriptor-detail fallback. Read under the Writer mutex in the admission
        transaction, so the plan frozen in the fence cannot drift.
        """
        anchored = {anchor for version in cited
                    for anchor in (version.entity_id, *version.about)} - {"", "user"}
        evidence = {span.evidence_id for version in cited
                    for group in version.groups for span in group}
        if not evidence:
            return []
        runs = {entity: {tuple(row["name_norm"].split()) for row in txn.names_of(entity)}
                | {tuple(name.split()) for version in cited for owner, name in version.names
                   if owner == entity}
                for entity in anchored}
        runs["user"] = {("user",)}
        joined = set(forgotten)
        for memory_id in forgotten:
            for revision in self._revisions(txn, memory_id):
                joined.update(link["target_key"]
                              for link in self._links_of(txn, revision["object_id"]))
            for kind in ("supersedes", "contradicts"):
                for link in self._links_to(txn, kind, memory_id):
                    source = txn.get("revision", link["source_revision_id"])
                    if source is not None:
                        joined.add(source["memory_id"])
        read = readability(txn)
        reference_cache: dict[str, frozenset[tuple[str, str]]] = {}

        def reference_names(entity: str) -> frozenset[tuple[str, str]]:
            if entity in reference_cache:
                return reference_cache[entity]
            found: set[tuple[str, str]] = set()
            if entity not in ("", "user"):
                for raw in txn.names_of(entity):
                    row = EntityNameRowV1.model_validate(raw)
                    if row.naming_memory_id in joined:
                        continue
                    naming = txn.get("item", row.naming_memory_id)
                    if naming is None:
                        continue
                    naming_memory = MemoryRow.model_validate(naming)
                    head = txn.get("revision", naming_memory.current_revision_id)
                    if head is not None and read.p_name(
                            row, naming_memory, MemorySnapshotV2.model_validate(head["snapshot"])):
                        found.add((entity, row.name_norm))
            result = frozenset(found)
            reference_cache[entity] = result
            return result

        keepers: list[KeeperGroup] = []
        index = self._scope_index(txn, scope)
        for place in index.citing(evidence):
            item, head = index.items[place], index.heads[place]
            if item["object_id"] in joined or item["lifecycle_state"] != "active":
                continue
            if head is None or evidence.isdisjoint(head["evidence_ids"]):
                continue
            snapshot = index.snapshot(place)
            if not read.p_ver(snapshot):
                continue
            names = frozenset((entry.entity_id, name_norm(entry.name))
                              for entry in given_naming(snapshot.naming)
                              if entry.entity_id not in ("", "user"))
            references: frozenset[tuple[str, str]] = (
                reference_names(snapshot.entity_id) if not given_naming(snapshot.naming)
                else frozenset()
            )
            sole = snapshot.anchors[0] if len(snapshot.anchors) == 1 else None
            given = {name for entity, name in names if entity == sole}
            if given and not named_by_type(snapshot.statement, given, {
                    run for entity, found in runs.items() if entity != sole for run in found}):
                given = set[str]()
            persons = frozenset(entity for entity, _ in names | references
                                if _is_person(txn, entity))
            stated = support_words(snapshot.statement)
            if snapshot.time_expr.kind != "none":
                stated |= support_words(snapshot.time_expr.text)
            for group in snapshot.support_groups:
                if not read.p_group(snapshot.quote_spans, group):
                    continue
                spans = tuple(snapshot.quote_spans[index] for index in group)
                quoted = tuple(_quoted_text(txn, span) for span in spans)
                bare = bool(given)
                keepers.append(KeeperGroup(
                    names, spans, sole if bare else None, bool(snapshot.sensitivity_classes),
                    snapshot.statement, snapshot.anchors,
                    tuple(text for text in quoted if text is not None), persons, stated,
                    tuple(snapshot.embedding), snapshot.embedding_space,
                    speakers=tuple(_speaker_words(txn, span) for span in spans),
                    reference_names=references,
                    entity_type=(entity["entity_type"] if (
                        entity := txn.get("entity", snapshot.entity_id)) is not None else ""),
                    memory_id=item["object_id"],
                ))
        return keepers

    def _unit(self, txn: TxnRows, memory_ids: Sequence[str]) -> list[str]:
        """The retention unit's memories, in discovery order.

        The forgotten memory, its chain (``_chain``, frozen in the fence) and,
        transitively, every ``historical`` memory whose ``corrects_history`` link
        targets one of their revisions (``cascade_source_item``); a memory already
        gone is skipped.

        Raises:
            QuoteMemError: ``budget_exceeded`` past ``_CASCADE_LIMIT`` historical memories.
        """
        unit: list[str] = []
        pending, seen = list(reversed(memory_ids)), set[str]()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            if len(seen) >= len(memory_ids) + _CASCADE_LIMIT - 1:
                raise QuoteMemError("budget_exceeded", "The forget cascade exceeds its bound")
            seen.add(current)
            if txn.get("item", current) is None:
                continue
            unit.append(current)
            for revision in self._revisions(txn, current):
                for link in txn.links_to("corrects_history", revision["object_id"]):
                    source = txn.get("revision", link["source_revision_id"])
                    if source is not None:
                        pending.append(source["memory_id"])
        return unit

    def _incoming(self, txn: TxnRows, unit: Sequence[str], *, limit: int | None) -> list[Row]:
        """Up to ``limit`` ``supersedes``/``contradicts`` links targeting the unit's memories
        (every one when None).

        Other memories carry them, however many, so they are not the unit's own
        rows: ``delete`` deletes them in batches before the unit's transaction, and
        each batch takes the first ones still stored.
        """
        found: list[Row] = []
        for memory_id in unit:
            for link_type in ("supersedes", "contradicts"):
                for link in self._pages(LinkTargetRows(
                        scope_kind=txn.scope_kind, scope_id=txn.scope_id,
                        link_type=link_type, target_key=memory_id)):
                    found.append(link)
                    if len(found) == limit:
                        return found
        return found

    def _preflight(
        self, scope: ScopeV1, memory_ids: Sequence[str], evidence: Set[str], entities: int,
        now: int,
    ) -> None:
        """Refuse, before any write, a forget whose ``delete`` could never finish.

        ``delete`` batches S, the dependents, the incoming links and the expiries, but
        the unit's own rows leave in one transaction with at most ``entities``
        entity erasures, and their records and deliveries are frozen into the
        fence. That transaction is built here on rows never committed: past
        ``MAX_TX_ROWS`` or a fence bound, ``delete`` would refuse it on every resume.

        Raises:
            QuoteMemError: ``budget_exceeded`` past the cascade, transaction, record
                or delivery bound.
        """
        txn = self._open_txn(scope, None, now)
        self._delete_unit(scope, txn, self._unit(txn, memory_ids), evidence)
        if len(txn.deleted) + entities + _UNIT_OVERHEAD > MAX_TX_ROWS:
            raise QuoteMemError("budget_exceeded",
                                "The forgotten Item's own rows exceed a transaction")

    def _delete_unit(
        self, scope: ScopeV1, txn: TxnRows, unit: Sequence[str], evidence: Set[str],
        texts: Sequence[str] = (),
    ) -> tuple[dict[str, int], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Delete the unit's own rows in ``txn``; find the records that leave with them.

        Returns:
            The deletion counts, then the Artifacts, Controls and Search
            deliveries the purge batches delete.

        Raises:
            QuoteMemError: ``budget_exceeded`` past the record or delivery bounds.
        """
        candidates = list(self._pages(CandidateRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id)))
        removed, deleted = self._delete_memory(txn, unit, candidates)
        artifacts, controls = self._retention_records(scope, deleted, candidates)
        recalls = self._deliveries(scope, set(unit), evidence, texts)
        if len(recalls) > MAX_FORGET_RECALLS:
            raise QuoteMemError("budget_exceeded",
                                "The forget's Search deliveries exceed their bound")
        return removed, artifacts, controls, recalls

    def _delete_memory(
        self, txn: TxnRows, unit: Sequence[str], candidates: Sequence[Row],
    ) -> tuple[dict[str, int], list[Row]]:
        """Delete the unit's own rows: each memory with its revisions and their rows.

        The rows are the memory, its revisions, their outgoing links, the
        ``corrects_history`` links targeting them (the unit's own), its derived
        names and the candidates naming it or one of its revisions. The links
        other memories carry to it left in earlier batches (``_incoming``).

        Returns:
            The deletion counts and the deleted candidate rows.
        """
        counts = {"item": 0, "revision": 0, "link": 0, "entity_name": 0, "candidate": 0}
        deleted: list[Row] = []
        taken, read = set(unit), readability(txn)
        for memory_id in unit:
            revisions = self._revisions(txn, memory_id)
            revision_ids = {revision["object_id"] for revision in revisions}
            for revision in revisions:
                for link in txn.links_of(revision["object_id"]):
                    # A past memory the forgotten one ended keeps its end on its own row:
                    # forgetting the newer memory takes nothing from the older one.
                    if link["link_type"] == "supersedes" and link["target_key"] not in taken:
                        kept = ended_by(txn, read, link)
                        if kept is not None:
                            txn.put("item", kept)
                    txn.delete("link", link["object_id"])
                    counts["link"] += 1
                for link in txn.links_to("corrects_history", revision["object_id"]):
                    if txn.get("link", link["object_id"]) is not None:
                        txn.delete("link", link["object_id"])
                        counts["link"] += 1
            for revision in revisions:
                for entity_id in sorted({e["entity_id"] for e in revision["snapshot"]["naming"]}):
                    for row in txn.names_of(entity_id):
                        if row["naming_memory_id"] == memory_id:
                            txn.delete("entity_name", row["object_id"])
                            counts["entity_name"] += 1
            for candidate in candidates:
                if (candidate["memory_id"] == memory_id
                        or candidate["revision_id"] in revision_ids) and txn.get(
                            "candidate", candidate["object_id"]) is not None:
                    txn.delete("candidate", candidate["object_id"])
                    deleted.append(candidate)
                    counts["candidate"] += 1
            for revision in revisions:
                txn.delete("revision", revision["object_id"])
                counts["revision"] += 1
            txn.delete("item", memory_id)
            counts["item"] += 1
        return counts, deleted

    def _retention_records(
        self, scope: ScopeV1, deleted: Sequence[Row], candidates: Sequence[Row],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The Artifacts and Controls that leave with the deleted candidates.

        Each deleted position takes its ProposalV2 and the records of every
        review of it and of every confirmation vote, under any reviewing
        owner: the judge result indexes, their neighbour snapshots, the member
        outputs they own and their ``judge_output`` locators. A call manifest
        leaves once no member it lists keeps its snapshot; an owner's extraction
        reply, context record and embedding batches leave once no surviving
        candidate of that owner refers to them;
        a manifest takes its parts. A record a surviving row still refers to
        stays, internal and unreadable (``provider_records``); content-free
        Runs keep their inputs and result locators.

        Returns:
            The sorted Artifact ids and the sorted Control keys.

        Raises:
            QuoteMemError: ``binding_mismatch`` for a review record of another
                shape; ``budget_exceeded`` past the fence's record bounds.
        """
        writer = self._writer
        artifacts: set[str] = set()
        snapshots: set[str] = set()
        calls: set[str] = set()
        controls: set[str] = set()
        shared: dict[str, set[str]] = {}
        for candidate in deleted:
            owner = cast(str, candidate["owner_run_id"])
            artifacts.add(candidate["proposal_ref"])
            shared.setdefault(owner, set()).update(self._proposal_records(candidate))
            results = {candidate["judge_result_ref"]} - {None}
            for target in judgment_targets((owner, candidate["unit_no"], candidate["position"])):
                for child in self._pages(ScopedRunRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        run_kind="evaluate", target_id=target)):
                    results.add(child["result_ref"])
                    selected = self._record(child["input_ref"], "run_input", JudgmentRunInputV1)
                    if selected is not None:
                        snapshots.add(selected.snapshot_ref)
            for reference in results - {None}:
                result = self._record(reference, "result_index", JudgeResultIndexV8)
                if result is None:
                    continue
                artifacts.add(reference)
                snapshots.add(result.snapshot_ref)
                calls.add(result.call_ref)
                if result.output_ref is not None and result.borrowed_from is None:
                    artifacts.add(result.output_ref)
                key = "judge_output:{}:{}".format(scope.scope_id, writer.bind_content(
                    LOCATOR_PURPOSE, [result.binding_digest, result.member_input_digest],
                ))
                locator = writer.get_control(key)
                if locator is not None and locator["value"]["result_ref"] == reference:
                    controls.add(key)
        artifacts |= snapshots
        for reference in calls:
            call = self._record(reference, "decision_set", JudgeCallManifestV1)
            if call is not None and all(
                member in snapshots or writer.get_row("artifact", member) is None
                for member in call.member_snapshot_refs
            ):
                artifacts.add(reference)
        gone = {row["object_id"] for row in deleted}
        for owner, records in shared.items():
            kept: set[str] = set()
            for candidate in candidates:
                if candidate["owner_run_id"] == owner and candidate["object_id"] not in gone:
                    kept |= self._proposal_records(candidate)
            artifacts |= records - kept
        for reference in sorted(artifacts):
            row = writer.get_row("artifact", reference)
            if row is not None and row["artifact_kind"] == "manifest":
                artifacts.update(ManifestV1.model_validate_json(row["body"]).parts)
        if len(artifacts) > MAX_FORGET_ARTIFACTS or len(controls) > MAX_FORGET_CONTROLS:
            raise QuoteMemError("budget_exceeded",
                                "The forget retention records exceed their bounds")
        return tuple(sorted(artifacts)), tuple(sorted(controls))

    def _deliveries(
        self, scope: ScopeV1, items: Set[str], evidence: Set[str],
        texts: Sequence[str] = (),
    ) -> tuple[str, ...]:
        """The scope's Search deliveries that returned one of ``items`` or ``evidence``, or
        whose query bundle holds one of ``texts``.

        A delivery keeps its query, options and returned identities; one
        that returned a forgotten memory or an Evidence row whose spans the forget
        withholds belongs to the retention unit, and so does one whose query or options
        hold the words of a withheld span (``texts``): a Search the plugin ran with the
        user's message before anything was stored returned nothing, yet keeps the
        forgotten words. Its interactions cannot exist: the Writer admits no
        ``interaction`` record.

        Returns:
            The delivery ids, sorted.
        """
        return tuple(
            row["object_id"] for row in self._pages(RecallDeliveries(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            if any(hit["object_id"] in (items if hit["kind"] == "memory" else evidence)
                   for hit in row["returned"])
            or (texts and _holds_text(row["query_bundle"], texts))
        )

    def _proposal_records(self, candidate: Row) -> set[str]:
        """The owner records a candidate refers to: its reply, context and embedding batches."""
        records = {cast(str, candidate["extraction_ref"])}
        proposal = self._record(candidate["proposal_ref"], "proposal_snapshot", ProposalV2)
        if proposal is not None:
            records |= {proposal.extraction_ref, proposal.context_ref} | {
                use.ref for use in (proposal.statement_embedding, proposal.cue_embedding)
                if use is not None
            }
        return records

    def _record[T](self, reference: str | None, kind: str, model: type[T]) -> T | None:
        """One stored logical record of ``model``, or None when absent (already erased).

        Raises:
            QuoteMemError: ``binding_mismatch`` for a record of another variant.
        """
        if reference is None or self._writer.get_row("artifact", reference) is None:
            return None
        record = self._writer.read_logical(reference, kind)
        if not isinstance(record, model):
            raise QuoteMemError("binding_mismatch", "A retention record has another variant")
        return record

    def _purge(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        """Delete the frozen retention records, one bounded batch per transaction.

        The fence's progress is written in the transaction that deletes the
        batch; a record already gone is skipped, so a resumed batch deletes
        nothing twice.
        """
        del scope
        writer = self._writer
        records = [("artifact", reference) for reference in fence.artifacts] + [
            ("control", key) for key in fence.controls
        ] + [("recall", recall) for recall in fence.recalls]
        done = fence.purged + _PURGE_BATCH
        with writer.write_scope():
            if writer.get_control(cast(str, control["key"])) != control:
                raise QuoteMemError("binding_mismatch", "The erasure fence changed under its owner")
            removed: list[tuple[str, dict[str, Any]]] = []
            for kind, identity in records[fence.purged:done]:
                row = (writer.get_control(identity) if kind == "control"
                       else writer.get_row(kind, identity))
                if row is not None:
                    removed.append((kind, row))
            counts = fence.counts.model_copy(update={
                kind: getattr(fence.counts, kind) + sum(k == kind for k, _ in removed)
                for kind in ("artifact", "control", "recall")
            })
            done = min(done, len(records))
            progress = self._fence_row(
                fence, control, "purged" if done == len(records) else "deleted", counts,
                self._clock(), purged=done,
            )
            _, plan = writer.plan_rows([progress], None)
            if removed:
                writer.plan_deletes(plan, removed)
            writer.write_plan(plan)

    # Scan -------------------------------------------------------------------------------
    def final_scan(self, scope: ScopeV1, fence: ErasureFenceV1) -> FinalScan:
        """The six scan checks over durable storage and the published read view.

        The scan reruns the choices on a transaction that is never committed: no
        dependent may still need a requote, no readable survivor a keyword-only revision
        and no entity an erasure.
        """
        writer = self._writer
        txn = self._open_txn(scope, fence.worker_run_id, self._clock())
        targets = _items(fence.memory_id, fence.chain_ids)
        revisions = [revision for memory_id in targets
                     for revision in self._pages(RevisionRows(memory_id=memory_id))]
        links = sum(
            len(txn.links_of(revision["object_id"])) for revision in revisions
        ) + sum(len(txn.links_to(kind, memory_id))
                for memory_id in targets for kind in ("supersedes", "contradicts"))
        records = sum(1 for candidate in self._pages(CandidateRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            if candidate["memory_id"] in targets)
        records += sum(1 for reference in fence.artifacts
                       if writer.get_row("artifact", reference) is not None)
        records += sum(1 for key in fence.controls if writer.get_control(key) is not None)
        records += sum(1 for recall in fence.recalls
                       if writer.get_row("recall", recall) is not None)
        records += len(self._deliveries(scope, set(targets), fence.evidence_ids))
        unwithheld = 0
        for span in fence.spans:
            row = writer.get_row("evidence", span.evidence_id)
            # Covered unless its row is erased (a privacy erase clears the ranges).
            if row is not None and row["state"] != "erased" and not _within(
                    span, merged_ranges(row)):
                unwithheld += 1
        read = readability(txn)
        forgotten: dict[str, list[QuoteSpanV1]] = {}
        for span in fence.spans:
            forgotten.setdefault(span.evidence_id, []).append(span)
        pending_unusable = 0
        for candidate in self._pages(CandidateRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, status="pending")):
            if fence.evidence_ids.isdisjoint(candidate["evidence_ids"]):
                continue
            groups = self._groups_of(candidate["proposal_ref"])
            if _overlaps(groups, forgotten) and not _usable(groups, read):
                pending_unusable += 1
        missing = sum(1 for tombstone in fence.tombstone_ids
                      if writer.get_row("tombstone", tombstone) is None)
        statements = self._tombstone_statements(txn, fence)
        dependents = sum(
            1 for memory_id in self._dependents(scope, txn, fence, statements=statements)
            if self._rekey(txn, read, memory_id, statements))
        entities = len(erase_unanchored_entities(
            txn, fence.entity_ids, participant_has_source=participant_has_source(txn),
        ))
        residual = sum(1 for memory_id in targets
                       if self._publisher.retains_memory(scope, memory_id))
        return FinalScan(
            item=sum(1 for memory_id in targets if writer.get_row("item", memory_id) is not None),
            revision=len(revisions), link=links, records=records, unwithheld_spans=unwithheld,
            pending_unusable=pending_unusable, tombstones_missing=missing,
            dependents=dependents, entities=entities, read_view=residual,
        )

    def _scan(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        scan = self.final_scan(scope, fence)
        if not scan.verified():
            raise _Residual("service_unhealthy", "The forget final scan found residual content")
        # A valid batch cannot introduce an extra loss. Check the other direction too,
        # before sealing the receipts, including when this worker resumed after a crash.
        effect = fence.changed
        if effect is not None and fence.consent is not None:
            worded = fence.consent.reworded()
            if (any(self._reads(mid) is not None for mid in effect.taken)
                    or any(self._reads(mid) != worded.get(mid) for mid in effect.reworded)
                    or any(self._still_read(span) for span in effect.withheld)):
                raise _Residual("service_unhealthy", "The approved change was not applied")
        digest = self._writer.bind_content("forget-final-scan", {
            "memory": fence.memory_id, "chain": list(fence.chain_ids),
            "reworded": list(fence.reworded_ids),
            "tombstones": list(fence.tombstone_ids),
            "spans": [span.model_dump(mode="json") for span in fence.spans],
            "records": [*fence.artifacts, *fence.controls, *fence.recalls],
            "commit_seq": self._writer.get_counter("commit_seq"),
            "tombstone_seq": self._writer.get_counter(f"tombstone_seq:{scope.scope_id}"),
        })
        self._write_progress(scope, fence, control, "scanned", fence.counts, scan_digest=digest)

    def _scrub(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        """Fill and seal the withheld bytes of the Evidence parts this forget withheld (the
        parts of S, ``store.withheld_bytes.filled_row``), ``SCRUB_BATCH`` parts a batch in id
        order after the fence's cursor; then store sealed the earlier versions this forget
        changed (`_unsealed_versions`, ``store.sealed_rows``), ``SCRUB_BATCH`` versions a
        batch. The step that finds nothing left in storage moves the fence to ``scrubbed``. A
        part already filled and a version already sealed are skipped, so a resumed step redoes
        nothing. An earlier forget, and an Add that withheld a restated forgotten fact, filled
        their own parts when they withheld them."""
        writer = self._writer
        seal = writer.withheld_seal()
        parts = sorted(fence.evidence_ids)
        if fence.scrub_after is not None:
            parts = [part for part in parts if part > fence.scrub_after]
        batch, rest = parts[:SCRUB_BATCH], parts[SCRUB_BATCH:]
        txn = self._open_txn(scope, fence.worker_run_id, self._clock())
        for row in writer.get_rows("evidence", batch):
            filled = None if row is None else filled_row(seal, row)
            if filled is not None:
                txn.put("evidence", filled)
        if rest:
            self._commit(scope, writer.issue_ticket(fence.worker_run_id), txn, fence, control,
                         "scanned", fence.counts, scrub_after=batch[-1])
            return
        versions = self._unsealed_versions(fence)
        if txn.written:
            self._commit(scope, writer.issue_ticket(fence.worker_run_id), txn, fence, control,
                         "scanned" if versions else "scrubbed", fence.counts,
                         scrub_after=batch[-1] if versions else None)
            return
        if not versions:
            self._write_progress(scope, fence, control, "scrubbed", fence.counts,
                                 scrub_after=None)
            return
        with writer.write_scope():
            if writer.get_control(cast(str, control["key"])) != control:
                raise QuoteMemError("binding_mismatch", "The erasure fence changed under its owner")
            writer.commit_reseals(
                writer.issue_ticket(fence.worker_run_id),
                [("revision", revision) for revision in versions[:SCRUB_BATCH]],
                progress=[self._fence_row(fence, control, "scanned", fence.counts,
                                          self._clock())])

    def _unsealed_versions(self, fence: ErasureFenceV1) -> list[str]:
        """The earlier versions this forget changed that storage still keeps unsealed
        (``store.privacy_compensation.unsealed_earlier_versions`` of its worker and of the
        memories a forgotten correction reworded)."""
        return unsealed_earlier_versions(self._writer, fence.worker_run_id, fence.reworded_ids)

    # Release -------------------------------------------------------------------------------
    def _write_receipts(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        writer = self._writer
        prepare, final = self._receipt_pair(scope, fence)
        ticket = writer.issue_ticket(fence.controller_run_id)
        now = self._clock()
        with _holding(fence_key(scope.scope_id, fence.controller_run_id)):
            prepare_row = writer.put_forget_receipt(ticket, "receipt:forget_prepare", prepare,
                                                    created_at=now)
            final = final.model_copy(update={"prepare_ref": prepare_row})
            final = ForgetReceiptV3.model_validate(final.model_dump(mode="json"))
            verify_forget_receipt_pair(prepare, final, prepare_ref=prepare_row)
            final_row = writer.put_forget_receipt(ticket, "receipt:forget_final", final,
                                                  created_at=now)
            index_row = writer.put_forget_receipt(
                ticket, "result_index:erasure_receipt",
                ErasureReceiptResultIndexV1(erasure_receipt_ref=final_row), created_at=now,
            )
        self._write_progress(scope, fence, control, "receipted", fence.counts,
                             prepare_ref=prepare_row, final_ref=final_row, index_ref=index_row)

    def _release(self, scope: ScopeV1, fence: ErasureFenceV1, control: Row) -> None:
        writer, publisher = self._writer, self._publisher

        def barrier() -> None:
            writer.release_erased_caches()

        privacy_quiescence(writer, publisher, scope, barrier=barrier)
        with writer.write_scope():
            now = self._clock()
            current = writer.get_control(cast(str, control["key"]))
            if current != control:
                raise QuoteMemError("binding_mismatch", "The erasure fence changed before release")
            rows: list[RowWrite] = []
            for run_id in (fence.worker_run_id, fence.controller_run_id):
                run = dict(cast(Row, writer.get_row("run", run_id)))
                run.update(status="succeeded", stage="receipt", started_at=run["started_at"] or now,
                           updated_at=now, finished_at=now)
                if run_id == fence.controller_run_id:
                    run["result_ref"] = fence.index_ref
                rows.append(RowWrite("run", writer.parse_row("run", run)))
            # The records of ended Adds that showed what this forget took are deleted in the
            # background after the release (``store.records_scrub``).
            rows += pending_rows(writer, scope.scope_id, since_ms=self._scrub_since(fence),
                                 now=now)
            if fence.consent is not None and fence.changed is not None:
                rows += carried(writer, scope, fence.consent, fence.changed, now=now)
            _, plan = writer.plan_rows(rows, None)
            writer.plan_deletes(plan, [("control", dict(control))])
            writer.write_plan(plan)
            publisher.publish_erasure(writer, scope, None, writer.get_counter("commit_seq"),
                                      active=False)
        records_nudge(writer)

    def _scrub_since(self, fence: ErasureFenceV1) -> int:
        """The earliest time the content this forget took existed, less `SCRUB_SINCE_MARGIN_MS`:
        an Add owner created before it showed none of it."""
        received = [row["ingested_at"] for row in self._writer.get_rows(
            "evidence", sorted(fence.evidence_ids)) if row is not None]
        return max(0, min(received) - SCRUB_SINCE_MARGIN_MS) if received else 0

    # Shared ---------------------------------------------------------------------------
    def _receipt_pair(
        self, scope: ScopeV1, fence: ErasureFenceV1,
    ) -> tuple[ForgetPrepareReceiptV3, ForgetReceiptV3]:
        bind = self._writer.bind_content
        sources: dict[str, list[QuoteSpanV1]] = {}
        for span in fence.spans:
            sources.setdefault(span.evidence_id, []).append(span)
        withheld = sorted(
            (ForgetWithheldSourceV1(
                source_token=bind("forget-source", {"scope": scope.scope_id, "evidence": ev}),
                spans_digest=bind("forget-spans", [s.model_dump(mode="json") for s in spans]),
            ) for ev, spans in sources.items()),
            key=lambda source: str(source.source_token),
        )
        common: dict[str, Any] = {
            "target_digest": bind("forget-target", {"scope": scope.scope_id,
                                                   "memory": fence.memory_id}),
            "worker_token": bind("forget-worker", fence.worker_run_id),
            "maintenance_handoff_digest": bind("forget-handoff", {"maintenance": None}),
            "plan_digest": bind("forget-plan", {
                "chain": list(fence.chain_ids), "reworded": list(fence.reworded_ids),
                "tombstones": list(fence.tombstone_ids), "entities": list(fence.entity_ids),
                "spans": [span.model_dump(mode="json") for span in fence.spans],
            }),
            "erase_epoch": fence.erase_epoch + 1,
            "tombstone_seq": fence.tombstone_seq + 1,
            "intended_generation": fence.commit_seq + 1,
            "intended_scope_seq": fence.scope_seq + 1,
            "withheld_sources": withheld,
        }
        prepare = ForgetPrepareReceiptV3.model_validate(common)
        assert fence.scan_digest is not None
        final = ForgetReceiptV3.model_validate({
            **common, "prepare_ref": "art_" + "0" * 43, "counts": fence.counts,
            "final_scan_digest": fence.scan_digest,
            "internal_retention": ForgetInternalRetentionV1.model_validate({
                "tombstones": len(fence.tombstone_ids),
                "tombstones_created": len(fence.created_tombstone_ids),
                "tombstone_set_digest": bind("forget-tombstones", list(fence.tombstone_ids)),
            }),
        })
        return prepare, final

    def finished(self, scope: ScopeV1, intent: ForgetIntentV1) -> bool:
        """Whether the forget an intent admitted was carried out to its receipt."""
        controller = intent.controller_run_id
        run = None if controller is None else self._writer.get_row("run", controller)
        return run is not None and run["status"] == "succeeded" and self._writer.get_control(
            fence_key(scope.scope_id, str(controller))) is None

    def _outcome(self, controller_id: str) -> ForgetOutcome:
        writer = self._writer
        run = writer.get_row("run", controller_id)
        if run is not None and run["status"] == "failed":
            raise QuoteMemError("operation_conflict", "The forget ended without being carried out")
        if run is None or run["status"] != "succeeded" or run["result_ref"] is None:
            raise QuoteMemError("service_unhealthy",
                                "The forget controller has no verified receipt")
        index = writer.read_logical(run["result_ref"], "result_index")
        receipt_ref = ErasureReceiptResultIndexV1.model_validate(
            index.model_dump(mode="json"),
        ).erasure_receipt_ref
        body = writer.read_logical(receipt_ref, "receipt")
        final = ForgetReceiptV3.model_validate(body.model_dump(mode="json"))
        prepare = writer.read_logical(final.prepare_ref, "receipt")
        verify_forget_receipt_pair(
            ForgetPrepareReceiptV3.model_validate(prepare.model_dump(mode="json")), final,
            prepare_ref=final.prepare_ref,
        )
        return ForgetOutcome(controller_id, final.prepare_ref, receipt_ref, final)

    def _commit(
        self, scope: ScopeV1, ticket: WriteTicket, txn: TxnRows, fence: ErasureFenceV1,
        control: Row, phase: ErasurePhase, counts: ForgetCountsV1, *, tombstones: bool = False,
        holds: RowWrite | None = None, values: Sequence[RowWrite] = (), **update: Any,
    ) -> None:
        writer = self._writer
        # A hook may refuse the transaction (`Refusal`): nothing of it is committed. What the
        # hooks say remains goes to the forget's verdict once it commits (`applied`).
        remains = in_apply(_effects(scope, fence, phase, txn)) if HOOKS.on_apply_txn else ()
        progress = self._fence_row(
            fence, control, phase, counts, txn.now, by=ticket.run_id, **update,
        )
        with writer.mutex:
            # Built outside the mutex: another scope may have committed since (TxnRows.stamp).
            txn.stamp()
            active = current_parts()
            advances: list[tuple[str, str, str]] = []
            if active is not None:
                for mid, expected in active[0].retained:
                    item = txn.written.get(("item", mid))
                    if not item or ("revision", item["current_revision_id"]) not in txn.written:
                        continue
                    prior = writer.get_row("item", mid)
                    if prior and prior["current_revision_id"] == expected:
                        advances.append((mid, expected, item["current_revision_id"]))
            writer.commit_rows(
                ticket, txn.row_writes(), deletes=txn.row_deletes(),
                bumps=frozenset({"tombstone_seq", "erase_epoch"}) if tombstones else frozenset(),
                updated_at=txn.now,
                progress=[progress, *([] if holds is None else [holds]), *values],
                publish=lambda committed: self._publisher.publish_commit(writer, committed),
            )
            # No preview, failed commit or unrelated Writer can advance the binding.
            for mid, before, after in advances:
                advance_retained(mid, before, after)
        applied(remains)

    def _write_progress(
        self, scope: ScopeV1, fence: ErasureFenceV1, control: Row, phase: ErasurePhase,
        counts: ForgetCountsV1, **update: Any,
    ) -> None:
        writer = self._writer
        with writer.write_scope():
            if writer.get_control(cast(str, control["key"])) != control:
                raise QuoteMemError("binding_mismatch", "The erasure fence changed under its owner")
            row = self._fence_row(fence, control, phase, counts, self._clock(), **update)
            _, plan = writer.plan_rows([row], None)
            writer.write_plan(plan)

    def _fence_row(
        self, fence: ErasureFenceV1, control: Row, phase: ErasurePhase, counts: ForgetCountsV1,
        now: int, *, by: str | None = None, **update: Any,
    ) -> RowWrite:
        value = ErasureFenceV1.model_validate({
            **fence.model_dump(mode="json"), "phase": phase,
            "counts": counts.model_dump(mode="json"), **update,
        })
        return RowWrite("control", self._writer.materialize_control(
            cast(str, control["key"]), value.model_dump(mode="json"), control["version"] + 1,
            now, by or fence.controller_run_id,
        ))

    def _session_token(self, scope: ScopeV1, client_session_id: str) -> ContentBindingDigest:
        """The keyed session binding; no raw client session enters a Control."""
        return self._writer.bind_content(
            "forget-session", {"scope": scope.scope_id, "session": client_session_id},
        )

    def _withheld(
        self, scope: ScopeV1, grant: PrincipalGrant, intent: str, memory_id: str | None,
        expected_revision_id: str | None = None, expected_content_hash: str | None = None,
        *, session_id: str, local_only: bool = False,
    ) -> AbstractContextManager[None]:
        """Withhold from reads, while a confirmation of ``intent`` waits for its turn and
        runs, everything its erasure takes, planned without writing as its
        admission will plan it (`_admission_plan`).

        Nothing is withheld for a confirmation its admission refuses on what it carries: an
        intent of another scope or principal, one no longer active, expired or of another
        memory, or a memory whose head or content changed since the prepare (a stale
        confirmation never hides a live memory while it waits to be refused)."""
        writer = self._writer
        if not intent.startswith(f"intent:{scope.scope_id}:"):
            return nullcontext()
        with writer.write_scope():
            stored = writer.get_control(intent)
            value = None if stored is None else ForgetIntentV1.model_validate(stored["value"])
            if (value is not None and value.principal_id == grant.principal_id
                    and value.local_only != local_only):
                raise QuoteMemError("operation_conflict", "The prepared check changed")
            if (value is None or value.state != "active"
                    or value.principal_id != grant.principal_id
                    or value.session_token != self._session_token(scope, session_id)
                    or value.expected_revision_id != expected_revision_id
                    or self._clock() >= value.expires_at or value.memory_id != memory_id):
                return nullcontext()
            head: Row | None = None
            if memory_id is not None:
                item = writer.get_row("item", memory_id)
                if item is None or (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id) or (
                        item["current_revision_id"] != expected_revision_id):
                    return nullcontext()
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None or head["content_hash"] != expected_content_hash:
                    return nullcontext()
            consent = value.consent
            if consent is None:
                return nullcontext()
            txn = self._open_txn(scope, None, self._clock())

            try:
                check_add_grant(grant, scope, txn.now)
                verify(writer, scope, consent)
                planned = self._within_consent(
                    scope, consent, value, self._admission_plan(scope, txn, value, head), txn.now)
                ids, spans = self._held_by(txn, memory_id, head, lambda: planned, exact=True)
            except QuoteMemError:
                return nullcontext()
            memory_ids = set(ids) & consent.whole()
            worded = consent.reworded()
            pending = frozenset({
                *planned.reworded,
                *(edit.memory_id for edit in value.rewordings
                  if self._reads(edit.memory_id) != worded.get(edit.memory_id)),
                *(mid for mid in consent.versions() if not self._told_from_head(mid)),
            }) - memory_ids
        return gate_for(writer).withhold(
            scope.scope_id, sorted(memory_ids), spans, pending=pending)

    def _held_by(
        self, txn: TxnRows, memory_id: str | None, head: Row | None,
        plan: Callable[[], _AdmissionPlan], *, exact: bool = False,
    ) -> tuple[list[str], list[QuoteSpanV1]]:
        """Project a confirmed plan at its current revision, without widening citations.

        A speculative plan has no authority to hide anything. An invalidated
        confirmation withholds nothing while the admission checks it again.
        """
        if not exact:
            return [], []
        if memory_id is not None:
            item = txn.get("item", memory_id)
            if item is None or head is None or item["current_revision_id"] != head["object_id"]:
                raise QuoteMemError("operation_conflict", "The confirmation no longer applies")
        planned = plan()
        return list(_items(memory_id, planned.chain)), list(dict.fromkeys(planned.spans))

    def withhold_changes(
        self, scope: ScopeV1, record: ForgetRequestV1, numbers: Sequence[int],
    ) -> AbstractContextManager[None]:
        """Hold the chosen changes. An update outside the list
        stays readable, as does a memory the person was only asked about."""
        if not record.live or not numbers or record.scope_id != scope.scope_id:
            return nullcontext()
        with self._writer.write_scope():
            txn = self._open_txn(scope, None, self._clock())
            chosen = set(numbers)
            # A confirmation already names its shown rows before the answer is
            # persisted. Otherwise hold only a number eligible for admission.
            preview: set[int] = {n for line in record.question.shown for n in line} if (
                record.answer is None and record.question and record.question.preview) else set()
            for number in chosen - preview:
                try:
                    allowed_change(record, [number])
                except ConsentRefused:
                    chosen.discard(number)
            for unit in record.units:
                if unit.n not in chosen:
                    continue
                if unit.protected:
                    chosen.discard(unit.n)
                elif unit.item is not None:
                    item = txn.get("item", unit.row)
                    head = None if item is None else txn.get(
                        "revision", item["current_revision_id"])
                    if head is None or not still_shown(self._writer, unit, head):
                        chosen.discard(unit.n)
                    elif (unit.after and record.admin_kind is None
                          and not (unit.exact_sources and unit.basis is not None)):
                        old = MemorySnapshotV2.model_validate(head["snapshot"])
                        groups = (tuple(old.quote_spans[i] for i in group)
                                  for group in old.support_groups)
                        if (unit.item.after_digest != statement_digest(unit.after)
                                or not grounded(old.statement, unit.after, groups,
                                                lambda key: original_row(
                                                    self._writer, txn.get("evidence", key)),
                                                named=bool(old.naming or unit.basis), tie=None)):
                            chosen.discard(unit.n)
            if not chosen:
                return nullcontext()
            units = [unit for unit in record.units if unit.n in chosen]
            memories = {unit.row for unit in units if unit.item is not None}
            whole = {unit.row for unit in units if unit.change == PART_WHOLE}
            spans = agreed_spans(self._writer, record, units, memories)
            earlier = {unit.row for unit in units if unit.change == PART_VERSIONS}
            edits = {unit.row for unit in units if unit.item is not None
                     and unit.after is not None and unit.after != unit.now}
            spans = self._surviving_sources(
                txn, spans, whole, memories - whole - earlier, earlier, agreed=spans)
        return gate_for(self._writer).withhold(
            scope.scope_id, sorted(whole), spans, pending=frozenset((earlier | edits) - whole))

    def withhold(
        self, scope: ScopeV1, memory_ids: Sequence[str], spans: Sequence[QuoteSpanV1] = (),
    ) -> AbstractContextManager[None]:
        """Hold just the selected memories and messages of a confirmed conversation.

        A memory may cite a second conversation besides this one. Expanding its
        citations would hide messages outside the confirmed conversation.
        """
        return gate_for(self._writer).withhold(scope.scope_id, memory_ids, spans)

    def wait_unheld(self, scope: ScopeV1) -> int:
        """Let a prepare wait, up to ``QUEUE_WAIT_SECONDS`` within its request, until no
        accepted forget of the scope withholds anything (`ErasureGate.wait_unheld`), so its
        preview reads the scope as that forget leaves it; ``erasure_in_progress`` after.
        Returns the scope's hold generation at the instant nothing was withheld."""
        held = self._writer.mutex._is_owned()  # pyright: ignore[reportPrivateUsage]
        return gate_for(self._writer).wait_unheld(
            scope.scope_id, deadline=wait_deadline(QUEUE_WAIT_SECONDS), mutex_held=held)

    @contextmanager
    def erasure_turn(self, scope: ScopeV1, *, patient: bool = False) -> Iterator[None]:
        """Hold the scope's erasure turn for a whole operation of several forgets (a
        confirmation of a statement plan, an in-chat forget): nothing else erases the scope
        between its checks and its forgets, and a forget that arrives meanwhile waits.

        A ``patient`` caller (an in-chat forget, whose client is the Add) waits, keeping what
        it withholds and what it picked rather than failing and running again, up to
        `PATIENT_WAIT_SECONDS` and a margin before its request's end (`patient_deadline`), so
        the forget runs within the Add's budget."""
        with one_operation(), self._turn(scope, user_request(), patient=patient):
            yield

    @contextmanager
    def _turn(self, scope: ScopeV1, user: bool, *, patient: bool = False) -> Iterator[float]:
        """Hold the scope's erasure turn (`quotemem.store.erasure_gate`, rules 2 and 5); yield the
        end of this request's wait. The turn is never waited for under the Writer mutex.

        When the thread's outermost turn ends, the store's write-ahead log is emptied
        (`quotemem.store.log_checkpoint`): its older page images may still hold what the
        operation in the turn deleted. A coroutine leaves that to the background."""
        deadline = patient_deadline() if patient else wait_deadline(QUEUE_WAIT_SECONDS)
        held = self._writer.mutex._is_owned()  # pyright: ignore[reportPrivateUsage]
        with gate_for(self._writer).turn(scope.scope_id, user=user, deadline=deadline,
                                         mutex_held=held):
            depth: int = getattr(self._turns, "depth", 0)
            self._turns.depth = depth + 1
            try:
                yield deadline
            finally:
                self._turns.depth = depth
                log = self._writer.runtime.log
                if depth == 0 and log is not None:
                    log.request(wait=not on_event_loop())

    def _admit_in_turn[T](self, scope: ScopeV1, deadline: float, admit: Callable[[], T]) -> T:
        """Run ``admit`` in the turn; behind a fence no turn holds (one left by a failed run)
        try again until ``deadline``, every check repeated, the Writer mutex released. Past
        the request's own end an operation's first forget is not admitted
        (`check_request_end`): the operation fails as a whole and shows what it withheld
        again; once one was admitted, the operation's others are (`one_operation`)."""
        check_request_end()
        if self._writer.mutex._is_owned():  # pyright: ignore[reportPrivateUsage]
            return admit()
        # A fence no turn holds is one a failed run left, which only recovery ends: it is
        # waited for `FORGET_WAIT_SECONDS`, not for the whole queue wait of the turn.
        return gate_for(self._writer).retry_fenced(
            admit, deadline=min(deadline, wait_deadline(FORGET_WAIT_SECONDS)),
            fenced=lambda: self._fenced(scope))

    def _in_turn[T](self, scope: ScopeV1, user: bool, operation: Callable[[], T]) -> T:
        """Run ``operation`` in the scope's erasure turn (`_turn`, `_admit_in_turn`)."""
        with self._turn(scope, user and user_request()) as deadline:
            return self._admit_in_turn(scope, deadline, operation)

    def _fenced(self, scope: ScopeV1) -> bool:
        """Whether an erasure fence holds the scope now."""
        with self._writer.write_scope():
            return any(cast(str, row["key"]).startswith("erasure:") for row in
                       self._writer.indexed_reader().scope_fences(scope.scope_id))

    def _refuse_fenced(self, scope: ScopeV1) -> None:
        for row in self._writer.indexed_reader().scope_fences(scope.scope_id):
            if cast(str, row["key"]).startswith("erasure:"):
                raise QuoteMemError("erasure_in_progress", "Another erasure holds the scope")

    def _refuse_maintenance(self, scope: ScopeV1) -> None:
        """Refuse admission behind a maintenance owner.

        admission takes maintenance over; that handoff has no producer yet,
        so admission refuses instead of writing a state no reader validates.
        """
        for row in self._writer.indexed_reader().scope_fences(scope.scope_id):
            if cast(str, row["key"]).startswith(f"maintenance:{scope.scope_id}:"):
                raise QuoteMemError("index_rebuilding", "Maintenance holds the scope")

    def _live_owner(self, scope: ScopeV1) -> tuple[Row, Row] | None:
        """The scope's live finalize lease and its owner Run, or None.

        A ``released`` cycle has no owner left to cancel: its history stays
        provable after the forget (``released_history``), so only a
        ``preparing`` or ``held`` cycle is cancelled.
        """
        lease = self._writer.get_control(f"lease:finalize:{scope.scope_id}")
        if lease is None or lease["value"].get("state") not in {"preparing", "held"}:
            return None
        owner = self._writer.get_row("run", lease["value"]["owner_run_id"])
        if owner is None:
            raise QuoteMemError("reference_missing", "A live finalize lease lost its owner")
        return lease, owner

    def _cancellation(self, lease: Row, owner: Row, controller_id: str, now: int) -> list[RowWrite]:
        """The live cycle's cancellation rows in the admission transaction.

        The lease becomes ``cancelled`` under the controller, and the owner Run,
        unless already ended, fails ``erase_fenced``: neither can act again, so a
        late provider reply is neither stored nor settled.
        """
        writer = self._writer
        value = lease["value"]
        cancelled = CancelledFinalizeLeaseV1(
            state="cancelled", lease_generation=value["lease_generation"],
            owner_run_id=value["owner_run_id"], writer_epoch=value["writer_epoch"],
            heartbeat_at=value["heartbeat_at"], cancelled_from=value["state"],
            cancelled_at=now, cancel_reason="hard_erase",
        )
        rows = [RowWrite("control", writer.materialize_control(
            cast(str, lease["key"]), cancelled.model_dump(mode="json"), lease["version"] + 1,
            now, controller_id,
        ))]
        if owner["status"] not in _ENDED:
            rows.append(RowWrite("run", writer.parse_row("run", _cancelled_post_image(owner, now))))
        return rows

    def _retire(self, scope: ScopeV1, owner_run_id: str) -> None:
        """Tell the cancelled owner's pool invocation to stop at its next check."""
        from quotemem.service.bench_workers import BenchWork

        pool = self._writer._finalize_pool  # pyright: ignore[reportPrivateUsage]
        if pool is not None:
            pool.retire_owner(BenchWork(scope.scope_id, owner_run_id, "finalize"))

    def _current(self, scope: ScopeV1, memory_id: str) -> tuple[Row, Row]:
        item = self._writer.get_row("item", memory_id)
        if item is None or (item["scope_kind"], item["scope_id"]) != (
                scope.scope_kind, scope.scope_id):
            raise QuoteMemError("scope_denied", "The memory is not in this scope")
        head = self._writer.get_row("revision", item["current_revision_id"])
        if head is None:
            raise QuoteMemError("service_unhealthy", "The memory lost its current revision")
        return item, head

    def _bind_selection(
        self, scope: ScopeV1, principal_id: str, session: str, item: Row, head: Row,
        erase_epoch: int, *, seed: ForgetSeedV1 | None = None,
        naming: ForgetSeedV1 | None = None,
    ) -> ContentBindingDigest:
        """A memory forget's selection; a bundled memory's seed and the name a request asked
        (``ForgetIntentV1.naming``) join it."""
        selection: dict[str, object] = {
            "scope": scope.scope_id, "principal": principal_id, "session": session,
            "memory": item["object_id"], "revision": head["object_id"],
            "content_hash": head["content_hash"], "erase_epoch": erase_epoch,
        }
        if seed is not None:
            selection["seed"] = seed.model_dump(mode="json")
        if naming is not None:
            selection["naming"] = naming.model_dump(mode="json")
        return self._writer.bind_content("forget-selection", selection)

    def _bind_span_selection(
        self, scope: ScopeV1, principal_id: str, session: str, spans: Sequence[QuoteSpanV1],
        seed: ForgetSeedV1 | None, erase_epoch: int, *, naming: ForgetSeedV1 | None = None,
        conversation: ContentBindingDigest | None = None,
    ) -> ContentBindingDigest:
        """A forget of sentences' selection: its sentences, its seed and the scope's epoch; the
        name its request asked joins it (``ForgetIntentV1.naming``)."""
        selection: dict[str, object] = {
            "scope": scope.scope_id, "principal": principal_id, "session": session,
            "spans": [span.model_dump(mode="json") for span in spans],
            "seed": seed.model_dump(mode="json") if seed else None, "erase_epoch": erase_epoch,
        }
        if conversation is not None:
            selection["conversation"] = conversation
        if naming is not None:
            selection["naming"] = naming.model_dump(mode="json")
        return self._writer.bind_content("forget-span-selection", selection)

    def _bind_seed_selection(
        self, scope: ScopeV1, principal_id: str, session: str, seed: ForgetSeedV1,
        sources: Sequence[str], erase_epoch: int,
    ) -> ContentBindingDigest:
        """A forget of a seed alone's selection: its seed, its sources and the scope's epoch."""
        return self._writer.bind_content("forget-seed-selection", {
            "scope": scope.scope_id, "principal": principal_id, "session": session,
            "seed": seed.model_dump(mode="json"), "sources": sorted(sources),
            "erase_epoch": erase_epoch,
        })

    def _seed_tombstone(
        self, scope: ScopeV1, seed: ForgetSeedV1,
    ) -> tuple[dict[tuple[str, str], str], set[str]]:
        """A seed's one tombstone: a stored one of its entity and statement, else a new id
        (unique key, as `_tombstone_ids`)."""
        existing = self._seed_stored(scope, seed)
        pair = (seed.entity_id, statement_digest(seed.statement))
        if existing is not None:
            return {pair: existing}, set()
        created = new_ulid()
        return {pair: created}, {created}

    def _seed_stored(self, scope: ScopeV1, seed: ForgetSeedV1) -> str | None:
        """The stored tombstone of a seed's entity and statement, or None."""
        digest = statement_digest(seed.statement)
        return next((row["object_id"] for row in self._pages(TombstoneRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id, statement_digest=digest))
            if row["entity_id"] == seed.entity_id), None)

    def _unreplaced(
        self, versions: Sequence[ForgetVersionSelection], replacers: Sequence[str],
    ) -> list[ForgetVersionSelection]:
        """The versions of D that are no replacer's (``_chain_parts``): those get tombstones."""
        if not replacers:
            return list(versions)
        rows = [self._writer.get_row("revision", version.revision_id) for version in versions]
        return [version for version, row in zip(versions, rows, strict=True)
                if row is None or row["memory_id"] not in replacers]

    def _unseeded(
        self, versions: Sequence[ForgetVersionSelection], memory_id: str,
    ) -> list[ForgetVersionSelection]:
        """The versions of D a bundled memory's seed does not stand for (``_seed_stands_for``):
        all but the head's statement. An earlier statement of the memory ("The user lives in
        Beijing." before a correction), a chain memory's and a reworded head's may state another
        forgotten fact, so each keeps its own tombstone."""
        rows = [self._writer.get_row("revision", version.revision_id) for version in versions]
        stands = _seed_stands_for([row for row in rows if row is not None], memory_id)
        return [version for version, row in zip(versions, rows, strict=True)
                if row is None or row["object_id"] not in stands]

    def _with_seed(
        self, scope: ScopeV1, seed: ForgetSeedV1, tombstones: Mapping[tuple[str, str], str],
        created: set[str],
    ) -> tuple[dict[tuple[str, str], str], set[str]]:
        """The tombstones of D with a bundled memory's seed's. A new seed
        tombstone takes the last of the created ids, the versions the others in their order,
        so admission part (b) pairs them as admission did (`_apply_effects`). A seed of a version's
        own pair is that version's tombstone."""
        pair = (seed.entity_id, statement_digest(seed.statement))
        if pair in tombstones:
            return dict(tombstones), set(created)
        seeded, fresh = self._seed_tombstone(scope, seed)
        if not fresh:
            return {**tombstones, **seeded}, set(created)
        ordered = sorted(created | fresh)
        rename = dict(zip(sorted(created), ordered[:-1], strict=True))
        merged = {key: rename.get(value, value) for key, value in tombstones.items()}
        merged[pair] = ordered[-1]
        return merged, set(ordered)

    def _expire(self, stored: Row, value: ForgetIntentV1, now: int, *,
                refused: bool = False) -> None:
        """Keep only an expired active intent's binding: its seed, the user's words of the fact
        and their vector, is dropped (``expired``). A ``refused`` intent expires before its
        time. Under the Writer mutex."""
        if value.state != "active" or (not refused and now < value.expires_at):
            return
        expired = ForgetIntentV1.model_validate(
            {**value.model_dump(mode="json"), "state": "expired", "seed": None, "naming": None})
        writer = self._writer
        control = writer.materialize_control(
            stored["key"], expired.model_dump(mode="json"), stored["version"] + 1, now)
        _, plan = writer.plan_rows(
            [RowWrite("control", control)], None)
        writer.write_plan(plan)

    def expire_intent(self, intent: str, *, refused: bool = False) -> None:
        """Expire one prepared intent if it expired unconfirmed (``_expire``); a confirmation
        found expired before its admission calls it. A ``refused`` one (a hook refused its
        forget, `refusing`) expires now, so it does not hold its scope until its time."""
        writer = self._writer
        with writer.write_scope():
            stored = writer.get_control(intent)
            if stored is not None and intent.startswith("intent:"):
                self._expire(stored, ForgetIntentV1.model_validate(stored["value"]),
                             self._clock(), refused=refused)

    @staticmethod
    @contextmanager
    def listing(memory_ids: Iterable[str]) -> Iterator[None]:
        """Name, for the forgets prepared in the ``with`` body, the memories their whole plan
        was agreed to take or change: one request's forgets share one list, so one of them may
        withhold what another of them takes. Lists nest; each forget also lists its own
        selected memories."""
        token = _LISTED.set(_LISTED.get() | frozenset(memory_ids))
        try:
            yield
        finally:
            _LISTED.reset(token)

    @contextmanager
    def refusing(self, *intents: str | None) -> Iterator[None]:
        """Run a forget route. When a hook refuses it (`Refusal`), every intent prepared in the
        ``with`` body and each of ``intents`` expires now (``expire_intent``), so none holds its
        scope until its time; the refusal then reaches the route's answer."""
        prepared = [intent for intent in intents if intent is not None]
        token = _PREPARED.set(prepared)
        try:
            yield
        except Refusal:
            for intent in dict.fromkeys(prepared):
                self.expire_intent(intent, refused=True)
            raise
        finally:
            _PREPARED.reset(token)

    def fenced(self, scope: ScopeV1) -> list[str]:
        """The controllers whose fences hold the scope."""
        with self._writer.write_scope():
            prefix = f"erasure:{scope.scope_id}:"
            return [key.removeprefix(prefix) for row in
                    self._writer.indexed_reader().scope_fences(scope.scope_id)
                    if (key := cast(str, row["key"])).startswith(prefix)]

    def expire_intents(self, *, limit: int = MAX_PAGE_SIZE) -> int:
        """Sweep the workspace's prepared intents that expired unconfirmed (``_expire``), and
        finish or end the forgets nobody runs any more (`finish_left`).

        The agent runtime calls it periodically; an admission that meets one expires it as
        well. At most ``limit`` intents are expired per call, each under the Writer mutex.

        Returns:
            How many intents were expired.
        """
        finish_left(self)
        writer = self._writer
        now = self._clock()
        done = 0
        after: str | None = None
        while done < limit:
            page = writer.indexed_reader().forget_intents(after=after, limit=MAX_PAGE_SIZE)
            for row in page:
                value = ForgetIntentV1.model_validate(row["value"])
                if value.state != "active" or now < value.expires_at:
                    continue
                with writer.write_scope():
                    current = writer.get_control(row["key"])
                    if current is None:
                        continue
                    fresh = ForgetIntentV1.model_validate(current["value"])
                    if fresh.state == "active" and self._clock() >= fresh.expires_at:
                        self._expire(current, fresh, self._clock())
                        done += 1
                if done >= limit:
                    break
            if len(page) < MAX_PAGE_SIZE:
                break
            after = cast(str, page[-1]["key"])
        return done

    def _tombstone_ids(
        self, scope: ScopeV1, versions: Iterable[Any],
    ) -> tuple[dict[tuple[str, str], str], set[str]]:
        """One tombstone per distinct pair, reusing a stored one (unique key)."""
        ids: dict[tuple[str, str], str] = {}
        created: list[str] = []
        for version in versions:
            snapshot = version.snapshot
            pair = (snapshot.entity_id, snapshot.statement_digest)
            existing = next((
                row["object_id"] for row in self._pages(TombstoneRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    statement_digest=snapshot.statement_digest))
                if row["entity_id"] == snapshot.entity_id
            ), None)
            if existing is None:
                existing = new_ulid()
                created.append(existing)
            ids[pair] = existing
        # Created ids are handed out in selection order, sorted (``_creations``).
        ordered = sorted(created)
        rename = dict(zip(created, ordered, strict=True))
        return {pair: rename.get(value, value) for pair, value in ids.items()}, set(ordered)

    def _versions(self, fence: ErasureFenceV1) -> list[Row]:
        """The newest revision of each forgotten pair, from durable storage (for a forget of
        sentences, only the present wordings of the memories it rewords), and each earlier
        wording its consent takes."""
        versions: Sequence[ForgetVersionSelection] = ()
        if fence.memory_id is not None:
            versions, _, _ = self._chain_plan((fence.memory_id, *fence.chain_ids),
                                              fence.reworded_ids)
        if fence.memory_id is None and fence.seed is not None:
            versions = self._span_versions(fence.seed, fence.spans, fence.rewordings)
        else:
            versions = self._with_wordings(versions, fence.rewordings)
        versions = _merged(versions, self._earlier_versions(fence.consent))
        rows = [self._writer.get_row("revision", version.revision_id) for version in versions]
        if any(row is None for row in rows):
            raise QuoteMemError("binding_mismatch", "A forgotten version went before its tombstone")
        return cast(list[Row], rows)

    def _creations(
        self, scope: ScopeV1, versions: Sequence[Row], created: Sequence[str],
    ) -> list[tuple[Row, str]]:
        """Pair each version without a stored tombstone with its planned new id.

        Admission assigned the sorted created ids to those versions in selection
        order (a new seed tombstone took the last, ``_with_seed``); before admission part (b)
        commits none exists, so the pairing is reproducible.
        """
        missing = [
            version for version in versions
            if not any(row["entity_id"] == version["snapshot"]["entity_id"]
                       for row in self._pages(TombstoneRows(
                           scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                           statement_digest=version["snapshot"]["statement_digest"])))
        ]
        if len(missing) != len(created):
            raise QuoteMemError("binding_mismatch", "The forget plan lost a tombstone")
        return list(zip(missing, created, strict=True))

    def _open_txn(self, scope: ScopeV1, run_id: str | None, now: int) -> TxnRows:
        return TxnRows(self._writer, scope.scope_kind, scope.scope_id,
                       self._writer.get_counter("commit_seq") + 1, now, run_id or "")

    def _pages(self, query: Any) -> Iterable[Row]:
        return TxnRows(self._writer, "user", "", 0, 0, "").pages(query)

    def _revisions(self, txn: TxnRows, memory_id: str) -> list[Row]:
        """A memory's revisions as ``txn`` leaves them, in id order (kept with its index)."""
        def read() -> list[Row]:
            return txn.merged("revision", self._pages(RevisionRows(memory_id=memory_id)),
                              lambda row: row["memory_id"] == memory_id)

        index = self._kept_index(txn)
        return read() if index is None else index.revisions(memory_id, read)

    def _links_of(self, txn: TxnRows, revision_id: str) -> list[Row]:
        """``TxnRows.links_of``, kept with the transaction's index."""
        index = self._kept_index(txn)
        return txn.links_of(revision_id) if index is None else index.links_of(revision_id)

    def _links_to(self, txn: TxnRows, link_type: LinkType, target_key: str) -> list[Row]:
        """``TxnRows.links_to``, kept with the transaction's index."""
        index = self._kept_index(txn)
        return (txn.links_to(link_type, target_key) if index is None
                else index.links_to(link_type, target_key))

    def _run_row(
        self, run_id: str, kind: str, mode: str, grant: PrincipalGrant, scope: ScopeV1 | None,
        target: Mapping[str, Any], writer_epoch: int, now: int, intent: str, *,
        controller: str | None = None, erase_epoch: int | None = None,
        consent_epoch: int | None = None,
    ) -> dict[str, Any]:
        # There is no canonical forget payload (the admission is the intent's
        # atomic consumption, not a client request); the keyed admission binds
        # the intent, the Run's role, its scope and target, and the worker's
        # controller. Neither Run has a parent: a parent shares its child's exact
        # scope, and the controller is global.
        admission = _admission(kind, mode, grant.principal_id, scope, target, intent, controller)
        family = _family(self._writer, admission)
        digest = self._writer.bind_content("forget-run-admission", {**admission, "run": run_id})
        return {
            "object_id": run_id, "run_kind": kind, "commit_mode": mode, "status": "running",
            "stage": "delete" if kind == "forget" else "dispatch", "attempt": 0,
            "idempotency_key": family, "run_generation": 0, "admission_digest": digest,
            "parent_run_id": None, "principal_id": grant.principal_id,
            **(scope.model_dump(mode="json") if scope is not None else {}),
            **target, "writer_epoch": writer_epoch, "admitted_erase_epoch": erase_epoch,
            "admitted_consent_epoch": consent_epoch, "created_at": now, "started_at": now,
            "updated_at": now,
        }


def _within(span: QuoteSpanV1, ranges: Sequence[tuple[int, int]]) -> bool:
    """Whether ``ranges`` together cover every byte of ``span``."""
    position = span.byte_start
    for start, end in sorted(ranges):
        if start > position:
            break
        position = max(position, end)
        if position >= span.byte_end:
            return True
    return position >= span.byte_end


def _restated(
    entity_id: str, statement: str, vector: Sequence[float], space: str,
    spans: Sequence[QuoteSpanV1], *, sensitive: bool, about: Sequence[str] = (),
    modifier: bool = False,
) -> ForgottenCitation:
    """The citation of the sentences a forget withholds as restating what it forgets:
    each sentence a group of its own, stating ``statement``.

    ``plan_stating_spans`` plans it with the forgotten versions, so a survivor quoting a
    restating sentence keeps the part that states only its own fact ("my sister lives in
    Berlin" in "I drink green tea every morning and my sister lives in Berlin.") and the
    rest is withheld, exactly as for a sentence the forgotten head quotes.
    """
    return ForgottenCitation(
        entity_id=entity_id, names=frozenset(), groups=tuple((span,) for span in spans),
        about=frozenset(about) - {USER}, sensitive=sensitive, statement=statement,
        vector=tuple(vector), space=space, modifier=modifier)


def _seed_stands_for(rows: Sequence[Row], memory_id: str) -> set[str]:
    """The revisions of D a bundled memory's seed stands for: those of
    ``memory_id`` with its newest one's statement, the one the judge found bundled.

    Admission and its part (b) read the same rows (``_versions``), so both leave out the same
    versions and pair the created tombstone ids alike.
    """
    own = [row for row in rows if row["memory_id"] == memory_id]
    if not own:
        return set()
    head = max(own, key=lambda row: cast(int, row["version"]))["snapshot"]
    pair = (head["entity_id"], head["statement_digest"])
    return {cast(str, row["object_id"]) for row in own
            if (row["snapshot"]["entity_id"], row["snapshot"]["statement_digest"]) == pair}


def _merged(versions: Sequence[ForgetVersionSelection],
            more: Sequence[ForgetVersionSelection]) -> list[ForgetVersionSelection]:
    """D with further versions, one per pair, in pair order as `_chain_plan` gives it; a
    version of D itself stands before another of its pair."""
    if not more:
        return list(versions)
    pairs = {(version.snapshot.entity_id, version.snapshot.statement_digest): version
             for version in (*more, *versions)}
    return [pairs[pair] for pair in sorted(pairs)]


def joined(memories: Sequence[str], seeds: Mapping[str, ForgetSeedV1]) -> list[list[str]]:
    """The whole items of a consent by forget: all in one, up to what one forget can hold.

    A seed stands for one memory's statement, so one memory with a seed leads the first
    forget and each further one goes in a forget of its own."""
    seeded = [memory for memory in memories if memory in seeds]
    plain = [memory for memory in memories if memory not in seeds]
    size = MAX_FORGET_CHAIN // 2
    first = [*seeded[:1], *plain[:size]]
    return [group for group in (first, *(
        plain[at:at + size] for at in range(size, len(plain), size)),
        *([memory] for memory in seeded[1:])) if group]


def _items(memory_id: str | None, chain: Sequence[str]) -> tuple[str, ...]:
    """A forget's memories: the selected one and its chain (none for a forget of sentences)."""
    return () if memory_id is None else (memory_id, *chain)


def _admission(
    kind: str, mode: str, principal_id: str, scope: ScopeV1 | None, target: Mapping[str, Any],
    intent: str, controller: str | None,
) -> dict[str, Any]:
    """The keyed admission of a forget Run: the intent, the Run's role, scope and target."""
    return {
        "run_kind": kind, "commit_mode": mode, "principal_id": principal_id,
        "scope": scope.model_dump(mode="json") if scope is not None else None,
        "target": dict(target), "intent": intent, "controller": controller,
    }


def _family(writer: Writer, admission: Mapping[str, Any]) -> str:
    """The admission family (``idempotency_key``) of a forget Run."""
    return "idem_" + str(writer.bind_content("forget-run-key", dict(admission)))


def _wording_digests(fence: ErasureFenceV1) -> frozenset[str]:
    """The statement digests of the present wordings a forget tombstones only because it
    rewords their memories (``ForgetOwner._wording_versions``)."""
    return frozenset(wording.base_digest for wording in fence.rewordings
                     if wording.base_digest != statement_digest(wording.statement))


def _breed_groups(txn: TxnRows, read: Readability, snapshot: MemorySnapshotV2,
                  attributed: tuple[DetailRequest, list[str]],
                  ) -> tuple[tuple[QuoteSpanV1, ...], ...]:
    """The groups a rewording without a breed rests on over English quotes: each group of the
    head's own, every quote of it cut to the runs it keeps around the breed
    (`breed_remainder`), every run readable; none when a quote is in another script or
    shows no breed."""
    groups: list[tuple[QuoteSpanV1, ...]] = []
    for group in snapshot.support_groups:
        parts: list[QuoteSpanV1] = []
        for index in group:
            span = snapshot.quote_spans[index]
            text = _quoted_text(txn, span)
            runs = None if text is None else breed_remainder(text, attributed[1], attributed[0])
            if text is None or runs is None:
                return ()
            parts += [span.model_copy(update={
                "byte_start": span.byte_start + len(text[:start].encode("utf-8")),
                "byte_end": span.byte_start + len(text[:end].encode("utf-8"))})
                for start, end in runs]
        if parts and all(read.p_span(part) for part in parts):
            groups.append(tuple(dict.fromkeys(parts)))
    return tuple(dict.fromkeys(groups))[:MAX_SUPPORT_GROUPS]



def _overlaps_any(span: QuoteSpanV1, spans: Sequence[QuoteSpanV1]) -> bool:
    return any(other.evidence_id == span.evidence_id and other.byte_start < span.byte_end
               and span.byte_start < other.byte_end for other in spans)


def _detail_requoted(txn: TxnRows, read: Readability, snapshot: MemorySnapshotV2,
                     forgotten: _Forgotten) -> bool:
    """Whether forgetting a detail requotes a dependent during deletion on the readable rest of its
    quotes, as `ForgetOwner._compensate` trims it under ``read``."""
    found = _detail_dependent(forgotten, snapshot.statement)
    if found is None or _trim_refused(txn, snapshot, found):
        return False
    return _trimmed_dependent(txn, read, snapshot, found) is not None


def _restated_over_han(txn: TxnRows, snapshot: MemorySnapshotV2, forgotten: _Forgotten) -> bool:
    """Whether an English dependent over Han quotes, which rests on no shared word, has a
    vector restating a forgotten statement: it keeps nothing (as ``clause_spans``)."""
    return forgotten.any_script and english(snapshot.statement) and any(
        not (_quoted_text(txn, span) or "").isascii()
        for span in snapshot.quote_spans) and restated_by_vector(
        snapshot.embedding, snapshot.embedding_space, [
            vector for statement, vector in zip(
                forgotten.statements, forgotten.vectors, strict=False)
            if not names_another(statement, snapshot.statement)])


def _trimmed_dependent(txn: TxnRows, read: Readability, snapshot: MemorySnapshotV2,
                       forgotten: _Forgotten) -> TrimmedSupport | None:
    """The readable parts of a dependent's groups that carry it
    and show nothing forgotten (``trimmed_support``)."""
    own = own_name_terms(txn, forgotten.statements, snapshot)
    return trimmed_support(snapshot, read, forgotten=_forgotten_terms(
        forgotten, snapshot.statement) - own, quoted=lambda span: _quoted_text(txn, span),
                           speakers=lambda span: _speaker_words(txn, span),
                           any_script=forgotten.any_script, shared=own)


def own_name_terms(txn: TxnRows, forgotten: Sequence[str],
                   snapshot: MemorySnapshotV2) -> frozenset[str]:
    """The words of the names of those a memory is about, as it or another memory gives them,
    but of anyone a ``forgotten`` statement names: what they share with a forgotten name
    ("Xiao" of "Xiao Li is a designer." beside a forgotten Xiao Wang) is theirs."""
    names: dict[str, set[str]] = {
        entity: {str(row["name"]) for row in txn.names_of(entity)}
        for entity in {snapshot.entity_id, *snapshot.about_entity_ids} - {"", USER}}
    for entry in given_naming(snapshot.naming):
        names.setdefault(entry.entity_id, set()).add(entry.name)
    return frozenset(term for given in names.values()
                     if not any(shows(told, name) for told in forgotten
                                for name in given)
                     for name in given for term in (*shown_terms(name), *fact_terms(name)))


def _detail_dependent(forgotten: _Forgotten, statement: str) -> _Forgotten | None:
    """What a dependent stating ``statement`` is trimmed against when the forget is of a
    detail: the request asks a question, which states nothing a dependent
    could restate ("忘掉我的猫是什么颜色的" beside "The user's cat is named bob.", "忘掉我女儿在
    哪个学校上学" beside "The user has a daughter."), so it is no forgotten statement, and the
    withheld value's own bytes are what no readable part may show; None when the dependent's
    statement still shows an asked colour or breed ("The user's orange cat is named bob."): it
    is left unreadable. Any other forget is read as it is."""
    details = [detail for other in forgotten.statements
               if (detail := detail_question(other)) is not None]
    if not details:
        return forgotten
    if any(detail_values(statement, detail) for detail in details):
        return None
    kept = [index for index, other in enumerate(forgotten.statements)
            if detail_question(other) is None]
    return replace(forgotten, statements=tuple(forgotten.statements[index] for index in kept),
                   vectors=tuple(forgotten.vectors[index] for index in kept
                                 if index < len(forgotten.vectors)))


_VALUE_TOKEN: Final = re.compile(r"[^\s,;:()]*[\d@][^\s,;:()]*")
"""A token with a digit or an at sign: a number, a code or an address."""


def _value_terms(texts: Sequence[str], shown: Callable[[str], frozenset[str]],
                 ) -> frozenset[str]:
    """The words of the names, values and numbers ``texts`` show (`forgotten_values` of
    each, and each token with a digit or an at sign), never their other words."""
    return frozenset(term for text in texts
                     for value in (*forgotten_values(text, [text]), *_VALUE_TOKEN.findall(text))
                     for term in shown(value))


def _forgotten_terms(forgotten: _Forgotten, statement: str) -> frozenset[str]:
    """What a dependent stating ``statement`` may not show: the words of S, and
    what each tombstone's statement says of its subject (``predicate_words``); in any script a
    Han text is compared by its terms (``fact_terms``), not its characters, and a statement
    that only names someone forgets the name alone (``naming_value``, as the clause cut reads
    it): "dog" of "The user's dog is named 豆豆." is no forgotten word of "The user has a cat
    and a dog."."""
    if forgotten.any_script:
        return forgotten.terms.union(*(
            (_name_words(name) | fact_terms(name))
            if english(statement) and english(other)
            and (name := naming_value(other)) is not None
            else said_terms(other, statement, modifier=forgotten.modifier)
            for other in forgotten.statements))
    return forgotten.words.union(*(
        predicate_words(other, statement, modifier=forgotten.modifier)
        for other in forgotten.statements))


def _trim_refused(txn: TxnRows, snapshot: MemorySnapshotV2, forgotten: _Forgotten) -> bool:
    """Whether privacy compensation refuses to trim a dependent whatever its readable parts: it may
    restate a forgotten possession (``possession_entailed``), or, English over a quote in
    another script, which no shared word grounds, its vector restates a forgotten statement
    (`_restated_over_han`)."""
    return any(possession_entailed(statement, snapshot.statement, modifier=forgotten.modifier)
               for statement in forgotten.statements) or _restated_over_han(
        txn, snapshot, forgotten)


@dataclass(frozen=True)
class _PlannedPart:
    """An Evidence header as a plan leaves it, the plan's withheld ranges added
    (``_planned_read``)."""

    object_id: str
    scope_kind: str
    scope_id: str
    state: str
    route_state: str
    expires_at: int | None
    withheld_spans: tuple[ByteRange, ...]


def _planned_read(read: Readability,
                  held: Mapping[str, Sequence[tuple[int, int]]]) -> Readability:
    """The scope's readability once the ``held`` ranges are withheld too: what privacy compensation
    reads after a forget withholding them (a preview's plan)."""

    def evidence(evidence_id: str) -> EvidenceHeader | None:
        row = read.evidence(evidence_id)
        if row is None or not held.get(evidence_id):
            return row
        return _PlannedPart(row.object_id, row.scope_kind, row.scope_id, row.state,
                            row.route_state, row.expires_at, (*row.withheld_spans, *(
                                QuoteSpanV1(evidence_id=evidence_id, byte_start=start,
                                            byte_end=end)
                                for start, end in held[evidence_id])))

    return Readability(read.scope_kind, read.scope_id, read.now, evidence)


@dataclass(frozen=True)
class _Version:
    """A revision row as privacy compensation reads it."""

    row: Row

    @property
    def object_id(self) -> str:
        return cast(str, self.row["object_id"])

    @property
    def version(self) -> int:
        return cast(int, self.row["version"])

    @property
    def reason_code(self) -> RevisionReason:
        return cast(RevisionReason, self.row["reason_code"])

    @property
    def snapshot(self) -> MemorySnapshotV2:
        return MemorySnapshotV2.model_validate(self.row["snapshot"])


def _plan_selection(item: Row, revisions: Sequence[Row]) -> Any:
    """Forget admission selection over the complete chain (``plan_forget_admission``)."""
    return plan_forget_admission(
        MemoryRow.model_validate(item), [RevisionRowV2.model_validate(row) for row in revisions],
    )


def _is_person(txn: TxnRows, entity_id: str) -> bool:
    """Whether an entity's broad type is "person" (participants and people)."""
    row = txn.get("entity", entity_id)
    return row is not None and str(row["entity_type"]).strip().casefold() == "person"


def _speaker_words(txn: TxnRows, span: QuoteSpanV1) -> frozenset[str]:
    """``support_words`` of the speaker a span's Evidence names (``speaker_entity``, the
    caller's own name for whoever wrote the message), or none."""
    row = txn.get("evidence", span.evidence_id)
    speaker = None if row is None else row.get("speaker_entity")
    return support_words(speaker) if isinstance(speaker, str) else frozenset[str]()


def _bare_name_support(
    txn: TxnRows, read: Readability, snapshot: MemorySnapshotV2, forgotten: frozenset[str],
) -> tuple[tuple[QuoteSpanV1, ...], ...]:
    """Requote a neutral naming head only on its still-readable exact name bytes.

    The neutral kind and naming verb need not occur in the source. Every source of
    the original group must remain readable; a name carried by withheld bytes,
    sensitivity or a time-qualified naming head receives no exception. One readable
    name occurrence supports each group, so repeated names cannot exceed span bounds.
    """
    if (snapshot.erased or snapshot.sensitivity_classes or len(snapshot.anchors) != 1
            or snapshot.time_expr.kind != "none"):
        return ()
    names = frozenset((entry.entity_id, name_norm(entry.name))
                      for entry in given_naming(snapshot.naming))
    if any(support_words(name) & forgotten for _, name in names):
        return ()
    kept: set[tuple[QuoteSpanV1, ...]] = set()
    for group in snapshot.support_groups:
        spans = tuple(snapshot.quote_spans[index] for index in group)
        if all(read.p_span(span) for span in spans) or any(
                (evidence := read.evidence(span.evidence_id)) is None or not read.p_src(evidence)
                for span in spans):
            continue
        quoted = tuple(_quoted_text(txn, span) for span in spans)
        keeper = KeeperGroup(
            names, spans, bare=snapshot.anchors[0], statement=snapshot.statement,
            anchors=snapshot.anchors, quoted=tuple(text for text in quoted if text is not None),
        )
        found = next((span for span in bare_name_spans(keeper) if read.p_span(span)), None)
        if found is not None:
            kept.add((found,))
    return tuple(sorted(kept, key=lambda group: [
        (span.evidence_id, span.byte_start, span.byte_end) for span in group]))


def _withheld_runs(txn: TxnRows, read: Readability, spans: Sequence[QuoteSpanV1]) -> set[str]:
    """The Han runs of the bytes ``read`` withholds inside ``spans`` ("上海" of "我上个月从上海搬
    到了杭州" when the plan withholds it there)."""
    found: set[str] = set()
    for span in spans:
        header = read.evidence(span.evidence_id)
        row = original_row(lambda: txn.writer, txn.get("evidence", span.evidence_id))
        if header is None or row is None:
            continue
        data = str(row["text"]).encode("utf-8")
        for part in header.withheld_spans:
            start = max(part.byte_start, span.byte_start) - row["byte_start"]
            end = min(part.byte_end, span.byte_end) - row["byte_start"]
            if 0 <= start < end <= len(data):
                found.update(_HAN_RUNS.findall(data[start:end].decode("utf-8", "ignore")))
    # Overlapping withholdings ("我弟弟叫李伟" and its "李伟") are one run.
    return {run for run in found if not any(run in other and run != other for other in found)}


def _verdicts(revisions: Iterable[Row]) -> frozenset[str]:
    """The verdicts that admitted a memory's versions (a rewording carries its cause's)."""
    return frozenset(ref for revision in revisions
                     if (ref := revision["snapshot"].get("verdict_ref")) is not None)


def _name_words(name: str) -> frozenset[str]:
    """The words of a name in other scripts than Han, Kana or Hangul: a Han name is compared
    by its terms (``fact_terms``), so "小李" forbids "小李", not the "小" of "小王"."""
    return frozenset(word for word in support_words(name) if not own_token(word))


def naming_only(snapshot: MemorySnapshotV2) -> bool:
    """Whether a memory names its single non-user entity and anchors nothing else ("A person
    is named Alice.")."""
    return snapshot.entity_id != USER and not snapshot.about_entity_ids and bool(
        given_naming(snapshot.naming)) and all(
            name.entity_id == snapshot.entity_id for name in given_naming(snapshot.naming))


_NAME_ASKED: Final = re.compile(r"\bnames?\b|名字|姓名|叫什么", re.IGNORECASE)
"""Words by which a request asks for a name ("forget Ben's name", "忘掉小李的名字")."""

_WHOLE: Final = re.compile(
    r"\b(?:everything|all|anything)\s+(?:\w+\s+)?(?:about|regarding|concerning|to do with)\b"
    r"|一切|所有|全部", re.IGNORECASE)
"""A request for everything about someone or something ("forget everything about my ex",
"忘掉关于我前任的一切"): it takes the whole entity, its name with it."""


def asks_everything(text: str) -> bool:
    """Whether the user's words ask to forget everything about someone or something
    (``_WHOLE``): its name goes whole, as a name asked does."""
    return _WHOLE.search(text) is not None


_EN_LINKS = r"[a-z]+(?:\s+[a-z]+){0,2}(?:['\u2019]s\s+[a-z]+(?:\s+[a-z]+){0,2}){0,2}"
_EN_ASKED_CHAINS: Final = (
    re.compile(rf"\bmy\s+(?P<chain>{_EN_LINKS})['\u2019]s\s+(?:(?:first|last|full)\s+)?name\b",
               re.IGNORECASE),
    re.compile(rf"\bthe\s+(?:(?:first|last|full)\s+)?name\s+of\s+my\s+(?P<chain>{_EN_LINKS})",
               re.IGNORECASE),
)
"""A request asking the name of something of the user's by a possessive chain: "my son's
school's name", "the name of my son's school", "my sister's husband's name"."""
_ZH_ASKED_CHAIN: Final = re.compile(
    r"我的?(?P<chain>[\u4e00-\u9fff]{1,12}?)的?(?:名字|全名|叫什么|叫啥)")
_HAN_TIE_WORDS: Final = tuple(sorted((word for word in TIES if not word.isascii()),
                                     key=len, reverse=True))
_FILLER: Final = frozenset({"please", "too", "now", "thanks", "again"})


def asked_links(text: str) -> tuple[frozenset[str], ...] | None:
    """The ties of each link of the possessive chain whose last link's name ``text`` asks,
    outer first: "the name of my son's school" gives ({son}, {}), the school being named by
    no tie; "my sister's husband's name" ({sister ties}, {husband}); "忘掉我女儿钢琴老师的名字"
    ({daughter}, {}); "forget my brother's name" ({brother ties},). None when no chain is
    found, or a link the chain opens with names no tie."""
    for pattern in _EN_ASKED_CHAINS:
        match = pattern.search(text)
        if match is None:
            continue
        links: list[frozenset[str]] = []
        for link in re.split(r"['\u2019]s\s+", match["chain"].strip()):
            words = [word for word in link.casefold().split() if word not in _FILLER]
            links.append(TIES.get(words[-1], frozenset()) if words else frozenset())
        return tuple(links) if links and links[0] else None
    match = _ZH_ASKED_CHAIN.search(text)
    if match is None:
        return None
    links = []
    for piece in match["chain"].split("的"):
        while piece:
            word = next((tie for tie in _HAN_TIE_WORDS if piece.startswith(tie)), None)
            if word is None:
                links.append(frozenset())  # a role or a thing ("钢琴老师", "学校")
                break
            links.append(TIES[word])
            piece = piece[len(word):]
    return tuple(links) if links and links[0] else None


ForgottenFact = tuple[str, str, Sequence[str]]
"""A fact a forget takes: its statement, its primary entity and its other anchored entities."""


def names_tied(facts: Iterable[ForgottenFact]) -> dict[tuple[str, str], frozenset[str]]:
    """The ties each name is given to the user by a statement that only ties it
    (``naming_tie``: "Leo is the user's son." gives "leo" the son's), by the entity the
    statement is about and casefolded name: a cousin and a colleague both called 志强 have ties
    of their own. A statement about no entity but the user ties the name under ``""``."""
    found: dict[tuple[str, str], frozenset[str]] = {}
    for statement, entity, about in facts:
        tie = naming_tie(statement)
        if tie is None:
            continue
        for key in ({entity, *about} - {USER, ""}) or {""}:
            pair = (key, tie[1].casefold())
            found[pair] = found.get(pair, frozenset()) | tie[0]
    return found


_NAME_WORDS: Final = r"(?:(?:first|last|full|real|given|family)\s+)?names?\b"
_EN_POSSESSOR: Final = re.compile(rf"['\u2019]s\s+(?!{_NAME_WORDS})\w", re.IGNORECASE)
"""What makes a Latin name the possessor of a thing the request asks ("Ben's wife"), not the
one whose name it asks ("Ben's name")."""
_EN_BEARER_AFTER: Final = re.compile(rf"['\u2019]s\s+{_NAME_WORDS}", re.IGNORECASE)
_EN_BEARER_BEFORE: Final = re.compile(r"\bnames?\s+of\s+$", re.IGNORECASE)
_ZH_BEARER: Final = re.compile(r"的?(?:名字|全名|姓名|叫什么|叫啥)")
_ZH_POSSESSOR: Final = re.compile(
    r"的(?!名字|全名|姓名|事|一切|所有|全部|信息|资料)[\u3400-\u4dbf\u4e00-\u9fff]")
"""What makes a Han name the possessor of a thing the request asks ("小明的狗"), besides a
tie word right after it ("小明老婆")."""


def _occurrences(name: str, text: str, *, written: bool = False) -> list[tuple[str, str]]:
    """The text before and after each occurrence of ``name`` in ``text`` as whole tokens, in
    any case; with ``written``, a capitalized Latin name only as written ("Will", not the
    "will" of "I will move")."""
    if not name.strip():
        return []
    if own_token(name[0]):
        pattern = re.escape(name)
    else:
        pattern = (r"(?<![0-9A-Za-z])" + r"\s+".join(re.escape(word) for word in name.split())
                   + r"(?![0-9A-Za-z])")
    flags = 0 if written and name != name.casefold() else re.IGNORECASE
    return [(text[:match.start()], text[match.end():])
            for match in re.finditer(pattern, text, flags)]


def _possessor(after: str) -> bool:
    """Whether the text after a name in a request makes it the possessor of what the request
    asks ("Ben's wife", "小明老婆", "小明的狗"), not the one it asks or gives."""
    return (_EN_POSSESSOR.match(after) is not None or _ZH_POSSESSOR.match(after) is not None
            or after.startswith(_HAN_TIE_WORDS))


def _bearer(name: str, text: str) -> bool:
    """Whether a request asks the name of the one called ``name`` ("forget Ben's name", "the
    name of Ben", "忘掉小李的名字"), a capitalized Latin name as written."""
    return any(_EN_BEARER_AFTER.match(after) is not None or _ZH_BEARER.match(after) is not None
               or (_EN_BEARER_BEFORE.search(before) is not None and not _possessor(after))
               for before, after in _occurrences(name, text, written=True))


def _owner_in(name: str, statement: str) -> bool:
    """Whether a statement gives ``name`` as a possessor ("Leo" of "Willowbrook Primary is
    Leo's school.")."""
    return re.search(rf"(?<![\w'\u2019]){re.escape(name)}['\u2019]s\b", statement,
                     re.IGNORECASE) is not None


def bare_name_stays(snapshot: MemorySnapshotV2, requests: Sequence[str], names: Set[str],
                    forgotten: Sequence[ForgottenFact],
                    ties: Mapping[tuple[str, str], frozenset[str]], *,
                    told: bool, participant: bool = False) -> bool:
    """Whether a bare naming memory every quote of which lies in what a forget of the
    ``forgotten`` facts for ``requests``, the user's words, withholds or forgets keeps its
    name: it is no residue of the forgotten fact (``StatementForget._leftovers``' second
    kind). ``names``: the names the scope's memories give. ``told``: whether another memory
    the forget leaves readable is about its entity.

    * A request giving the name keeps it never; one giving it only as the possessor of what
      it asks ("forget the name of Ben's wife", "忘掉小明老婆的名字", "forget Leo's age")
      keeps it always: its entity is not what is asked.
    * A request for everything about something (``_WHOLE``: "forget everything about my
      ex") keeps it never: the whole entity may be asked.
    * A request asking a name (``_NAME_ASKED``) forgets that name: it keeps a name of the
      scope's other ``names`` when it asks that one ("forget Ben's name" keeps "A person is
      named Alice.", ``_bearer``), and one no forgotten fact shows or anchors, another's
      beside them (with no fact, a forget of sentences alone, the words decide alone);
      asked by a possessive chain (``asked_links``), it asks the
      name of the chain's last link, so the name of the user's person a thing of whom is
      asked ("the name of my son's school", "我女儿钢琴老师的名字") stays when a statement
      ties it to them (``ties``: "Leo is the user's son."), and a request for a person
      ("forget my son's name") keeps only a name tied to another tie, unless a forgotten
      fact is about its entity: then it is the asked one's, whoever else bears it. Any other
      name, or one asked by a chain not read, goes: which entity it means may be one the name
      rules do not find.
    * A request for no name forgets the facts. A name of the thing a forgotten fact gives as
      another entity's goes, whichever entity the fact is about ("Willowbrook Primary" of
      "Leo's school is Willowbrook Primary." and of "Willowbrook Primary is Leo's school.",
      ``_owner_in``), and so does a name of an entity a fact without a possessor anchors
      beside its subject. A name none of them shows is another's beside them and stays
      ("A person is named 小王." beside a forgotten "A person is named 小李.", or the name a
      forgotten nickname was given beside, ``kept_beside``); one they show stays only when
      the entity is ``told`` beyond them and no fact shows it as another entity's but as
      its possessor ("Leo", the subject or the possessor of the forgotten fact, stays).
    """
    # A surviving introduction in an event is a citation of the participant,
    # even when the request names the person to identify the event.
    whole = any(asks_everything(text) for text in requests)
    asking = [text for text in requests if _NAME_ASKED.search(text)]
    if participant and told and not whole and not asking:
        return True
    own = {entry.name for entry in given_naming(snapshot.naming)}
    mentioned = [_possessor(after) for name in own for text in requests
                 for _, after in _occurrences(name, text)]
    if mentioned:
        return all(mentioned)
    if whole:
        return False
    if asking:
        if any(_bearer(name, text) for name in names - own for text in asking) or (
                forgotten and not any(
                    snapshot.entity_id in (entity, *about) or any(
                        token_contained(name, statement) for name in own)
                    for statement, entity, about in forgotten)):
            return True
        if any(entity == snapshot.entity_id for _, entity, _ in forgotten) and all(
                (links := asked_links(text)) is not None and len(links) == 1
                for text in asking):
            # The asked person's own name: a forgotten fact is about its entity and the
            # request asks the name of the user's one ("忘掉我表哥的名字" beside "志强 is the
            # user's older male cousin."), however another of that name is tied ("志强 is the
            # user's colleague.").
            return False
        # The ties of this entity's name (``names_tied``), and those no entity holds.
        mine = frozenset[str]().union(*(
            ties.get((key, name.casefold()), frozenset())
            for name in own for key in (snapshot.entity_id, "")))
        for text in asking:
            links = asked_links(text)
            if not mine or links is None or len(links) > 2 or (
                    len(links) == 1 and not mine.isdisjoint(links[0])) or (
                    len(links) == 2 and mine.isdisjoint(links[0])):
                return False
        return True

    def owns(statement: str) -> bool:
        return any(_owner_in(name, statement) for name in own)

    if any(not owns(statement) and (
            (entity != snapshot.entity_id and snapshot.entity_id in about)
            or (entity == snapshot.entity_id
                and any(_owner_in(name, statement) for name in names - own)))
           for statement, entity, about in forgotten):
        return False

    def shows(statement: str) -> bool:
        # The name a forgotten nickname was given beside ("林可欣" of "林可欣 is also known
        # as 安安.") is no part of it (``kept_beside``).
        return any(token_contained(name, statement) and not kept_beside(name, statement)
                   for name in own)

    if not any(shows(statement) for statement, _, _ in forgotten):
        return True
    return told and not any(entity != snapshot.entity_id and shows(statement)
                            and not owns(statement) for statement, entity, _ in forgotten)


def _entities(snapshot: MemorySnapshotV2) -> set[str]:
    """The entities a version names; a content-free (erased) version names none."""
    if snapshot.erased:
        return set()
    return {snapshot.entity_id, *snapshot.about_entity_ids,
            *(entry.entity_id for entry in given_naming(snapshot.naming))}


def _span_batch_end(spans: Sequence[QuoteSpanV1], done: int) -> int:
    """Where the batch of S that starts at ``done`` ends: ``_SPAN_BATCH`` spans, and every
    following span of a row the batch holds. Each batch counts the rows it changed, so a row
    whose spans two batches reached was counted twice; the receipt then held more rows than
    sources and the forget failed at its very end, needing repair (bound_512)."""
    end = min(done + _SPAN_BATCH, len(spans))
    rows = {span.evidence_id for span in spans[done:end]}
    while end < len(spans) and spans[end].evidence_id in rows:
        end += 1
    return end


def _count_newly_withheld(spans: Sequence[QuoteSpanV1], touched: set[str]) -> int:
    """The spans of a batch whose Evidence row this transaction withheld anew.

    A span an earlier forget already withheld leaves its row unchanged, so the
    receipt counts only the rows and spans this forget changed.
    """
    return sum(1 for span in spans if span.evidence_id in touched)


def _overlaps(
    groups: Sequence[Sequence[QuoteSpanV1]], spans: Mapping[str, Sequence[QuoteSpanV1]],
) -> bool:
    """Whether a quote of ``groups`` intersects one of ``spans`` (by Evidence id; ``p_span``)."""
    return any(
        held.byte_start < span.byte_end and span.byte_start < held.byte_end
        for group in groups for span in group for held in spans.get(span.evidence_id, ())
    )


def _usable(groups: Sequence[Sequence[QuoteSpanV1]], read: Readability) -> bool:
    """Whether one group has every span passing ``p_span`` (``p_group``)."""
    return any(read.p_group(tuple(group), tuple(range(len(group)))) for group in groups)


def _adopt(writer: Writer, scope: ScopeV1, controller_id: str) -> None:
    """Adopt a surviving fence's controller and worker under this boot's Writer epoch.

    Boot step 13: a fence that survived a restart names Runs of an
    earlier Writer epoch, whose tickets the Writer refuses (``lease_lost``).
    Only ``writer_epoch`` changes, as in the other startup adoptions; the
    fence, its frozen plan and every timestamp stay as they are.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a Run the fence does not name or
            that already ended, ``lease_lost`` for a Run of a later epoch.
    """
    with writer.write_scope():
        control = writer.get_control(fence_key(scope.scope_id, controller_id))
        lease = writer.get_control("lease:writer")
        if control is None or lease is None:
            return
        epoch = lease["value"]["writer_epoch"]
        fence = ErasureFenceV1.model_validate(control["value"])
        rows: list[RowWrite] = []
        for run_id in (fence.worker_run_id, fence.controller_run_id):
            run = writer.get_row("run", run_id)
            if run is None or not owns_erasure_fence(run, control) or run["status"] not in {
                "queued", "running", "manual_attention",
            }:
                raise QuoteMemError("binding_mismatch", "A surviving fence lost its running Runs")
            if run["writer_epoch"] > epoch:
                raise QuoteMemError("lease_lost", "A surviving fence names a later Writer epoch")
            if run["status"] == "manual_attention":
                rows.append(RowWrite("run", writer.parse_row("run", dict(
                    run, writer_epoch=epoch, status="running", failure_code=None))))
            elif run["writer_epoch"] != epoch:
                rows.append(RowWrite("run", writer.parse_row(
                    "run", dict(run, writer_epoch=epoch))))
        if rows:
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)


def readable_remainder(row: Row) -> str | None:
    """Only the readable bytes needing a new vector, under exactly the forget rules."""
    spans = row["withheld_spans"]
    if row["state"] != "active" or not spans or any(
            span["reason"] not in FORGET_REASONS for span in spans) or (
            stored_remainder(row) is not None):
        return None
    text = remainder_text(row["text"], row["byte_start"],
                          [(span["byte_start"], span["byte_end"]) for span in spans])
    if any(character.isalnum() for character in text):
        return text
    return None


def workspace_embedding(
    writer: Writer, embedder: EmbeddingProvider, texts: Sequence[str],
) -> tuple[str, list[tuple[float, ...]]]:
    """The texts' vectors in the workspace's active embedding space, by one call: that space
    and one vector per text. A complete forget's statement vectors use it, and its run's
    remainders (``ForgetOwner.embed_remainders_with``).

    Raises:
        QuoteMemError: ``service_unhealthy`` without a space; ``embedding_space_mismatch`` when the
            space has no dimension or the provider answers in another; the provider's own.
    """
    stored = writer.get_control("policy:embedding_space")
    if stored is None:
        raise QuoteMemError("service_unhealthy", "Forget by statement has no embedding space")
    space = ActiveEmbeddingSpaceV1.model_validate(stored["value"]).embedding_space
    model, _, dimensions = space.rsplit("@", 2)
    if dimensions not in ("1024", "2048"):
        raise QuoteMemError("embedding_space_mismatch", "The embedding space has no dimension")
    result = embedder.embed(EmbeddingRequest(
        dimensions=cast(Literal[1024, 2048], int(dimensions)), texts=list(texts),
        timeout_ms=DEFAULT_PROVIDER_TIMEOUT_MS, retry_policy=default_retry_policy()))
    if result.resolved_model != model or len(result.vectors) != len(texts):
        raise QuoteMemError("embedding_space_mismatch",
                            "The statement's vector is of another space")
    return space, [tuple(vector) for vector in result.vectors]


_RECOVERY_ATTEMPTS: Final = 3
_RECOVERY_PAUSE_SECONDS: Final = 0.2


def recover_forgets(owner: ForgetOwner, scopes: Iterable[ScopeV1]) -> list[str]:
    """Finish every forget whose fence survived a restart, or end it (boot step 13).

    Each fence's Runs are first adopted under the current Writer epoch, and the forget goes on
    from its frozen plan. One that cannot finish, also after a few attempts past a passing
    refusal, is ended and its fence released (`end_refused`): no scope stays barred for a
    forget that nobody runs. Only a failure of the runtime itself (``is_runtime_failure``, a
    lost Writer lease) fails the boot.

    Returns:
        The controller ids finished, in scope order.
    """
    return [controller for scope in scopes for controller in owner.fenced(scope)
            if finish_or_end(owner, scope, controller, "forget_recovery")]


def finish_or_end(owner: ForgetOwner, scope: ScopeV1, controller_id: str, site: str) -> bool:
    """Run one fenced forget to its receipt, or end it and release its fence; whether it
    finished."""
    for attempt in range(1, _RECOVERY_ATTEMPTS + 1):
        try:
            _adopt_barred(owner, scope, controller_id)
            with background():
                owner.resume(scope, controller_id)
            return True
        except Exception as error:
            if not _forget_alone(error):
                raise
            if _transient(error) and attempt < _RECOVERY_ATTEMPTS:
                time.sleep(_RECOVERY_PAUSE_SECONDS * attempt)
                continue
            end_refused(owner, scope, controller_id, site, error)
            _drop_frames(error)
            return False
    raise AssertionError("unreachable")


def finish_left(owner: ForgetOwner) -> int:
    """Finish or end every fenced forget that no request runs any more: one that met a passing
    refusal and whose client never came back. It waits for the scope's erasure turn, so a
    running forget is never touched. How many it took care of."""
    writer = owner._writer  # pyright: ignore[reportPrivateUsage]
    found = 0
    after: str | None = None
    while True:
        page = writer.indexed_reader().erasure_fences(after=after, limit=MAX_PAGE_SIZE)
        for row in page:
            scope = ScopeV1(scope_kind="user", scope_id=str(row["value"]["scope_id"]))
            controller = str(row["key"]).rsplit(":", 1)[1]
            with background(), owner.erasure_turn(scope):
                if controller in owner.fenced(scope):
                    finish_or_end(owner, scope, controller, "forget_left")
                    found += 1
        if len(page) < MAX_PAGE_SIZE:
            return found
        after = cast(str, page[-1]["key"])


def end_refused(owner: ForgetOwner, scope: ScopeV1, controller_id: str, site: str,
                error: Exception) -> None:
    """End a forget that was refused for good and release its fence, in one step.

    Before its first effect nothing readable was written, so nothing of it stays. After it, what
    its committed batches took stays taken and everything else stays as it is; the scrub still
    deletes the records that showed what went. Its Runs end ``failed``, so a repeated
    confirmation says that it was not carried out, and the rows say what is gone and what
    stayed. The warning names the scope, the controller and the phase, never content.
    """
    writer, publisher = owner._writer, owner._publisher  # pyright: ignore[reportPrivateUsage]
    key = fence_key(scope.scope_id, controller_id)
    control = writer.get_control(key)
    if control is None:
        return
    fence = ErasureFenceV1.model_validate(control["value"])
    logging.getLogger(__name__).warning(
        "A forget was refused and ended: scope %s, controller %s, phase %s: %s",
        scope.scope_id, controller_id, fence.phase,
        canonical_json(failure_reason(site, error).to_dict()))
    with writer.write_scope():
        publisher.publish_scope_fence(scope)
    privacy_quiescence(writer, publisher, scope, barrier=writer.release_erased_caches)
    with writer.write_scope():
        now = owner._clock()  # pyright: ignore[reportPrivateUsage]
        control = writer.get_control(key)
        if control is None:
            return
        rows: list[RowWrite] = []
        for run_id in (fence.worker_run_id, fence.controller_run_id):
            run = writer.get_row("run", run_id)
            if run is not None and run["status"] in {"queued", "running", "manual_attention"}:
                rows.append(RowWrite("run", writer.parse_row("run", dict(
                    run, status="failed", failure_code="parity_mismatch", updated_at=now,
                    started_at=run["started_at"] or now, finished_at=now))))
        if fence.phase != "admitting":
            rows += pending_rows(
                writer, scope.scope_id, now=now,
                since_ms=owner._scrub_since(fence))  # pyright: ignore[reportPrivateUsage]
        _, plan = writer.plan_rows(rows, None)
        writer.plan_deletes(plan, [("control", dict(control))])
        writer.write_plan(plan)
        publisher.publish_erasure(writer, scope, None, writer.get_counter("commit_seq"),
                                  active=bool(owner.fenced(scope)))
    if fence.phase != "admitting":
        records_nudge(writer)


def _adopt_barred(owner: ForgetOwner, scope: ScopeV1, controller_id: str) -> None:
    """Adopt a fence's Runs (`_adopt`) and publish the scope's read barrier with them, before
    the forget resumes: its privacy drain and verification read a published barrier, and a
    process killed before the resume boots with the barrier up and resumes it."""
    writer = owner._writer  # pyright: ignore[reportPrivateUsage]
    with writer.write_scope():
        _adopt(writer, scope, controller_id)
        owner._publisher.publish_scope_fence(scope)  # pyright: ignore[reportPrivateUsage]


def _drop_frames(error: BaseException) -> None:
    """Drop the traceback of ``error`` and of every exception it chains to, by cause and by
    context: a refused recovery's frames hold the boot's own publisher, which must go
    before step 14."""
    pending: list[BaseException] = [error]
    seen: set[int] = set()
    while pending:
        held = pending.pop()
        if id(held) in seen:
            continue
        seen.add(id(held))
        held.__traceback__ = None
        pending.extend(link for link in (held.__cause__, held.__context__) if link is not None)


def abandon_orphan_controllers(writer: Writer, *, now: int) -> list[str]:
    """End every erasure controller a crash left before its admission (boot step 13).

    ``ForgetOwner._write_controller`` writes the controller in its own transaction, before
    the admission transaction that names it in the intent, the fence, the worker and
    the cancellation. A crash between the two leaves a running controller that holds
    nothing: its intent is spent, so the client prepares again. Its zero-effect proof:
    no fence, no Control it wrote and no child Run names it. Proved, it
    fails ``lease_lost``; not proved, it is left ``manual_attention``
    ``parity_mismatch`` and never retried. Fenced controllers resume through
    `recover_forgets`, which runs first.

    Returns:
        The controllers ended ``lease_lost``, in id order.

    Raises:
        QuoteMemError: ``lease_lost`` for a controller of a later Writer epoch.
    """
    abandoned: list[str] = []
    with writer.write_scope():
        lease = writer.get_control("lease:writer")
        if lease is None:
            return abandoned
        epoch = lease["value"]["writer_epoch"]
        controls = list(writer.iter_rows("control"))
        named = {row["updated_by_run_id"] for row in controls} | {
            str(row["key"]).rsplit(":", 1)[1] for row in controls
            if str(row["key"]).startswith("erasure:")
        }
        reader = writer.indexed_reader()
        # Only an intent the admission never consumed can have such a controller; its
        # family names it (one controller per intent).
        found = [
            reader.latest_run("erasure_controller", _family(writer, _admission(
                "erasure_controller", "orchestrator", value.principal_id, None,
                {"target_kind": "none", "target_id": None}, str(row["key"]), None,
            )))
            for row in controls if str(row["key"]).startswith("intent:")
            and ":forget:" in str(row["key"])
            and (value := ForgetIntentV1.model_validate(row["value"])).state != "consumed"
        ]
        rows: list[RowWrite] = []
        for run in sorted((run for run in found if run is not None),
                          key=lambda row: row["object_id"]):
            if run["status"] not in {"queued", "running"}:
                continue
            if run["writer_epoch"] > epoch:
                raise QuoteMemError("lease_lost",
                                    "An erasure controller names a later Writer epoch")
            if run["object_id"] in named:
                continue
            if reader.run_children(run["object_id"], after=None, limit=1):
                ended = dict(run, writer_epoch=epoch, status="manual_attention",
                             failure_code="parity_mismatch", updated_at=now)
            else:
                ended = dict(run, writer_epoch=epoch, status="failed", failure_code="lease_lost",
                             updated_at=now, finished_at=now)
                abandoned.append(run["object_id"])
            rows.append(RowWrite("run", writer.parse_row("run", ended)))
        if rows:
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
    return abandoned


__all__ = [
    "FORGET_RECEIPT_KINDS", "FinalScan", "ForgetOutcome", "ForgetOwner", "ForgetPrepared",
    "SpansPrepared", "PlanExceeds",
    "MAX_TX_ROWS", "abandon_orphan_controllers", "check_controller_artifact", "fence_key",
    "end_refused", "finish_left", "intent_key", "owns_erasure_fence", "recover_forgets",
]


def _effects(scope: ScopeV1, fence: ErasureFenceV1, phase: ErasurePhase,
             txn: TxnRows) -> ApplyEffects:
    """What one transaction of a forget is about to commit, by id (``on_apply_txn``)."""
    written = [(kind, row) for (kind, _), row in txn.written.items()]
    deleted = list(txn.deleted)
    facts = running()
    return ApplyEffects(
        facts=facts or facts_of(fence.intent_key), scope_id=scope.scope_id,
        intent_key=fence.intent_key,
        phase=phase,
        taken_memory_ids=tuple(sorted({identity for kind, identity in deleted
                                       if kind == "item"})),
        withheld=tuple(SpanRef(span.evidence_id, span.byte_start, span.byte_end)
                       for span in fence.spans),
        revisions_written=tuple(str(row["object_id"]) for kind, row in written
                                if kind == "revision"),
        name_rows_removed=tuple(identity for kind, identity in deleted
                                if kind == "entity_name"),
        entity_changes=tuple(sorted({*(str(row["object_id"]) for kind, row in written
                                       if kind == "entity"),
                                     *(identity for kind, identity in deleted
                                       if kind == "entity")})))
