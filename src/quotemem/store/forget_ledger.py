"""Forget plans, one Control row each: what a forget takes and the commits it reads at.

A plan is prepared at its read point (the ``commit_seq`` its prepare read before it read the
scope), armed at its arm point (the commit its confirmation's forget is admitted at, in the
scope's erasure turn), applied at its apply point and checked there (``forget_kernel.fence``). Its
rows:

- ``forget_plan:{scope}:{plan_id}``: the plan (`ForgetPlanV2`);
- ``forget_plan_item:{scope}:{plan_id}:{n}``: the rows it takes, ``ITEMS_PER_PAGE`` to a page
  (`ForgetPlanItemV1`);
- ``forget_check:{scope}:{plan_id}``: its confirmation's judgments and progress
  (`ForgetCheckV1`);
- ``reference_set:{scope}:{plan_id}``: what it forgets, sealed (`ReferenceSetV1`);
- ``forget_request_plan:{scope}:{request_key}``: its keyed lookup (`ForgetRequestPlanV1`);
- ``forget_turn_requests:{scope}:{binding}``: how one message that asks to forget was read, with
  its requests' keys (`ForgetTurnRequestsV1`), by its authenticated turn or its Add's own place.

A plan lives until ``expires_at`` unless it reaches a terminal state first; a terminal plan
is kept as its receipt (counts and ids only) for ``RECEIPT_MS``, then collected with its
other rows, in pages. There is no shared list of plans and no cap on how many a scope holds.
A plan row that does not decode expires the plan; it never stops the store from opening.
Every judgment that needs the text of a row is recorded before the apply (`ForgetLedger.judge`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final, Literal, Protocol, Self

from pydantic import Field, ValidationError, model_validator

from quotemem.api.memory_forget import MAX_READ_REQUESTS, ForgetStatementAffectedV1
from quotemem.core.clock import now_ms as _now
from quotemem.core.entities import MAX_SEALED_STATEMENT_CHARS, USER, EntityRef
from quotemem.core.forget import ForgetAccountV1
from quotemem.core.forget_state import INTENT_TTL_MS
from quotemem.core.identity import ULID, ArtifactId, ContentBindingDigest
from quotemem.core.semantic import EmbeddingVector, ScopeKind
from quotemem.core.statement import MAX_TOMBSTONE_SOURCES
from quotemem.core.technical_types import (
    ContentDigest,
    Integrity,
    LocalId,
    NonNegativeInt,
    PositiveInt,
    ReadAbout,
    ReadKind,
    Timestamp,
)
from quotemem.forget.parse_reply import AboutAnswer, KindAnswer, NoneAnswer, RequestAnswer
from quotemem.forget_kernel.fence import (
    EvidenceState,
    MemoryState,
    TombstoneState,
    WithheldRange,
)
from quotemem.service.request_key import ForgetRemainV1
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

if TYPE_CHECKING:
    from quotemem.core.controls import ForgetKeptPlanV1
    from quotemem.service.forget_hooks import (
        ApplyEffects,
        ForgetHooks,
        PrepareFacts,
        RemainRef,
    )
    from quotemem.service.forget_hooks import ArmEvent as ArmEventHook
    from quotemem.store.writer import Writer

REQUEST_FAMILY: Final = "forget_request_plan"
TURN_FAMILY: Final = "forget_turn_requests"
PLAN_FAMILY: Final = "forget_plan"
ITEM_FAMILY: Final = "forget_plan_item"
CHECK_FAMILY: Final = "forget_check"
REFERENCE_FAMILY: Final = "reference_set"
KEPT_FAMILY: Final = "forget_plan_kept"
"""``forget_plan_kept:{scope}:{plan_id}``: what a complete prepare judged and kept of its plan
(``core.controls.ForgetKeptPlanV1``, registered there), one row per plan."""
_VALUE: Final[ReadKind] = "value"
MAX_READING_QUOTES: Final = 16
"""Quotes one settled reading keeps of what a request asks."""
ITEMS_PER_PAGE: Final = 256
"""Rows one item page of a plan names."""
PLAN_TTL_MS: Final = INTENT_TTL_MS
"""How long a plan waits for its confirmation."""
RECEIPT_MS: Final = 86_400_000
"""How long a terminal plan is kept as its receipt after it ended: 24 hours."""
MAX_CHECK_JUDGMENTS: Final = 4_096
"""Judgments one check row keeps; a delta row past it is not judged, so it remains."""
MAX_REFERENCE_FACTS: Final = 512
"""Facts, and targets, one reference set holds."""
MAX_CHECK_CURSORS: Final = 64
"""Surfaces one check row keeps a cursor for."""

PlanRoute = Literal["statement", "memory_id", "chat", "name", "secret"]
_STATEMENT_ROUTE: Final[PlanRoute] = "statement"
PlanState = (
    Literal["prepared", "armed", "applying", "checking", "verified", "incomplete", "expired"]
    | Literal["nothing_matched", "which_one"]
)
NOTHING_MATCHED: Final = "nothing_matched"
WHICH_ONE: Final = "which_one"
IncompleteKind = Literal["unchecked", "restated", "changed", "refused", "expired"]
ItemKind = Literal["memory", "revision", "span", "entity_name", "secret", "run"]
TERMINAL: Final = frozenset({"verified", "incomplete", "expired", NOTHING_MATCHED, WHICH_ONE})
_AFTER_ARM: Final[frozenset[str]] = frozenset({"armed", "applying", "checking", "verified"})
_AFTER_FENCE: Final[frozenset[str]] = frozenset({"applying", "checking", "verified"})

_Id = LocalId
_ReceiptId = Annotated[ULID, OpaqueIdSpec("local")]


class StatementOutcomeReceiptV1(StrictModel):
    """The disposition of a target and the locator of its erasure receipt."""

    memory_id: _ReceiptId | None
    outcome: Literal["verified", "taken_whole", "forgotten_earlier", "changed", "left_readable"]
    withheld_spans: NonNegativeInt | None
    controller_run_id: _ReceiptId | None
    receipt_ref: Annotated[ArtifactId, OpaqueIdSpec("local")] | None


class StatementAffectedReceiptV1(ForgetStatementAffectedV1):
    """The disposition of a changed memory."""

    memory_id: _ReceiptId

    @model_validator(mode="after")
    def ids_only(self) -> Self:
        """Keep the disposition without the reworded statement."""
        if self.statement is not None:
            raise ValueError("A statement receipt must omit the wording of affected memories")
        return self


class StatementRemainReceiptV1(ForgetRemainV1):
    """A remain's row locator, retained as an opaque identity."""

    row_ref: Annotated[str, Field(min_length=1, max_length=256), OpaqueIdSpec("local")]


class StatementPlanReceiptV1(StrictModel):
    """The statement verdict's dispositions, counts and references."""

    outcomes: list[StatementOutcomeReceiptV1]
    affected: list[StatementAffectedReceiptV1]
    remains: list[StatementRemainReceiptV1]
    rejected_matches: Annotated[list[ContentDigest], Field(exclude_if=lambda value: not value)] = []
    reports_counts: bool
    request_digest: Annotated[Integrity | None, Field(
        exclude_if=lambda value: value is None)] = None
    recheck_verified: Annotated[bool | None, Field(exclude_if=lambda value: value is None)] = None
    account: Annotated[ForgetAccountV1 | None, Field(
        exclude_if=lambda value: value is None)] = None
    record: Annotated[ContentBindingDigest | None, OpaqueIdSpec("digest"), Field(
        exclude_if=lambda value: value is None)] = None
    """The record of the confirmed list. The kept plan that names it ends with the receipt."""


class PlanReceiptV1(StrictModel):
    """A terminal plan's answer in counts: no word of any fact."""

    taken: NonNegativeInt = 0
    withheld: NonNegativeInt = 0
    remains: NonNegativeInt = 0
    statement: Annotated[StatementPlanReceiptV1 | None,
                         Field(exclude_if=lambda value: value is None)] = None


class ForgetPlanV2(StrictModel):
    """One forget plan (``forget_plan:{scope}:{plan_id}``).

    Attributes:
        plan_id: The plan's keyed binding.
        route: The request route that prepared it.
        request_key: The service-assigned key of the request (``service.request_key``).
        request_binding: The keyed authorization for the issued statement and session.
        from_add: Whether the Add route reserved the plan for automatic application.
        read_seq: The read point, the commit the prepare read before it read the scope.
        read_epoch: The scope's ``erase_epoch`` at the read point, when the prepare read it.
        read_tombstone_seq: The scope's ``tombstone_seq`` at the read point, when the prepare read
            it: a tombstone written later has a higher one.
        arm_seq: The arm point, the commit the confirmation's forget was admitted at.
        arm_epoch: The scope's ``erase_epoch`` at the arm point.
        fence_seq: The apply point, the commit the forget applied at.
        state: Where the plan is (`PlanState`).
        incomplete: Why an ``incomplete`` plan did not verify.
        created_at: When it was prepared.
        expires_at: When it expires unless it ended first.
        ended_at: When it reached a terminal state.
        items: How many rows its item pages name.
        receipt: Its terminal answer in counts.
    """

    plan_id: ContentDigest
    route: PlanRoute
    request_key: Annotated[ContentDigest | None,
                           Field(exclude_if=lambda value: value is None)] = None
    request_binding: Annotated[ContentDigest | None,
                               Field(exclude_if=lambda value: value is None)] = None
    from_add: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    read_seq: NonNegativeInt
    read_epoch: Annotated[NonNegativeInt | None,
                          Field(exclude_if=lambda value: value is None)] = None
    read_tombstone_seq: Annotated[NonNegativeInt | None,
                                  Field(exclude_if=lambda value: value is None)] = None
    arm_seq: Annotated[NonNegativeInt | None, Field(exclude_if=lambda value: value is None)] = None
    arm_epoch: Annotated[NonNegativeInt | None,
                         Field(exclude_if=lambda value: value is None)] = None
    fence_seq: Annotated[NonNegativeInt | None,
                         Field(exclude_if=lambda value: value is None)] = None
    state: PlanState
    incomplete: Annotated[IncompleteKind | None,
                          Field(exclude_if=lambda value: value is None)] = None
    created_at: Timestamp
    expires_at: Timestamp
    ended_at: Annotated[Timestamp | None, Field(exclude_if=lambda value: value is None)] = None
    items: NonNegativeInt = 0
    receipt: Annotated[PlanReceiptV1 | None, Field(exclude_if=lambda value: value is None)] = None

    @model_validator(mode="after")
    def validate_plan(self) -> Self:
        """Require read point <= arm point <= apply point, the seqs each state implies, and a
        terminal plan's end."""
        if self.expires_at <= self.created_at:
            raise ValueError("A plan expires after it is prepared")
        if (self.arm_seq is None) != (self.arm_epoch is None):
            raise ValueError("A plan is armed at a commit and an epoch together")
        if self.arm_seq is not None and self.arm_seq < self.read_seq:
            raise ValueError("A plan is armed at or after its read point")
        if None not in (self.arm_epoch, self.read_epoch) and (
                (self.arm_epoch or 0) < (self.read_epoch or 0)):
            raise ValueError("A plan is armed at or after its read epoch")
        if self.fence_seq is not None and (self.arm_seq is None or self.fence_seq < self.arm_seq):
            raise ValueError("A plan applies at or after it is armed")
        if self.state in _AFTER_ARM and self.arm_seq is None:
            raise ValueError("An armed plan names its arm commit")
        statement_checked = self.route == _STATEMENT_ROUTE and self.receipt is not None and (
            self.receipt.statement is not None
        )
        if self.state in _AFTER_FENCE and self.fence_seq is None and not statement_checked:
            raise ValueError("An applied plan names its fence commit")
        if (self.state == "incomplete") != (self.incomplete is not None):
            raise ValueError("An incomplete plan, and only one, says why")
        if (self.state in TERMINAL) != (self.ended_at is not None):
            raise ValueError("A terminal plan, and only one, names when it ended")
        if self.receipt is not None and self.state not in TERMINAL:
            raise ValueError("Only a terminal plan keeps a receipt")
        if self.state in (NOTHING_MATCHED, WHICH_ONE) and (
                not self.request_key or not self.request_binding or self.route != _STATEMENT_ROUTE
                or self.items or self.arm_seq is not None or self.fence_seq is not None
                or self.receipt != PlanReceiptV1()):
            raise ValueError("An unmatched request has only its bound empty receipt")
        return self


class ForgetTurnCoordinate(StrictModel):
    """A sentence of an authenticated turn, proven by the caller from an issued reading.

    Attributes:
        binding: The workspace-keyed digest from ``core.identity.forget_turn_binding``.
        context: The workspace-keyed context coordinate proven for the turn on both paths.
        sentence_start: The sentence's original UTF-8 byte start in the received turn.
    """

    binding: ContentDigest
    context: ContentDigest
    sentence_start: NonNegativeInt
    target: Annotated[NonNegativeInt | None, Field(exclude_if=lambda value: value is None)] = None
    """`TurnRequestV1.target`."""


class ForgetRequestPlanV1(StrictModel):
    """The plan bound to a request key in this workspace and scope."""

    plan_id: ContentDigest
    turn: Annotated[ForgetTurnCoordinate | None,
                    Field(exclude_if=lambda value: value is None)] = None


class RequestQuoteV1(StrictModel):
    """Where a settled reading quotes a request: UTF-8 bytes of the message or the previous one."""

    previous: bool = False
    byte_start: NonNegativeInt
    byte_end: PositiveInt


class RequestReadingV1(StrictModel):
    """What the request parse settled of one sentence: offsets and closed codes, no word of it.

    Attributes:
        end: Where the request ends in its message: at the replacement told with it, if any.
        stop: Where its sentence ends.
        prefix_start: First byte of the quoted replacement within a leading clause.
        prefix_end: End of a replacement that comes before the request, in bytes.
        prior_replacement: A correction the same read bound before this sentence.
        keeps_rest: The read reported a replacement, even outside the planner's sentence.
        asked: The quotes of what it asks; empty when the votes split on them.
        scope: Qualifiers quoted within this same sentence.
        kind: The settled kind.
        split: Whether the store chose it, as the votes did not agree (``rules.chosen_kind``).
        mostly_whole: Whether more votes read it as asking for all of a thing than for a detail.
        about: Whose it is.
        whole: Whether it asks for all of who or what its words name.
        ready: Whether a keyed forget may be prepared from it as it is.
        part_only: Whether only a grounded edit with retained parts is authorized.
    """

    end: NonNegativeInt
    stop: PositiveInt
    prefix_start: Annotated[NonNegativeInt | None,
                            Field(exclude_if=lambda value: value is None)] = None
    prefix_end: Annotated[PositiveInt | None,
                          Field(exclude_if=lambda value: value is None)] = None
    prior_replacement: Annotated[RequestQuoteV1 | None,
                                 Field(exclude_if=lambda value: value is None)] = None
    keeps_rest: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    asked: Annotated[list[RequestQuoteV1], Field(max_length=MAX_READING_QUOTES)] = []
    scope: Annotated[list[RequestQuoteV1], Field(
        max_length=MAX_READING_QUOTES, exclude_if=lambda value: not value)] = []
    kind: Annotated[ReadKind | None,
                    Field(exclude_if=lambda value: value is None)] = None
    about: Annotated[ReadAbout | None,
                     Field(exclude_if=lambda value: value is None)] = None
    whole: bool = False
    ready: bool = False
    part_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    split: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    mostly_whole: Annotated[bool, Field(exclude_if=lambda value: not value)] = False


class UnsettledRangeV1(StrictModel):
    """A sentence the request parse could not settle, in UTF-8 bytes of its message."""

    byte_start: NonNegativeInt
    byte_end: PositiveInt
    unheard: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """The provider failed before any reader called the sentence a request: it is read again
    when its Add comes again, and until then nobody is told of a request."""


class TurnRequestV1(StrictModel):
    """One request's key, its position in the original message and how it was read."""

    sentence_start: NonNegativeInt
    target: Annotated[NonNegativeInt | None, Field(exclude_if=lambda value: value is None)] = None
    """The first byte of what a later request of its sentence asks for; None for the first."""
    request_key: ContentDigest
    repeats: Annotated[ContentDigest | None, Field(exclude_if=lambda value: value is None)] = None
    """The key of the request of its message that already asks for the same: it is that
    request's, and only its words are its own."""
    reading: Annotated[RequestReadingV1 | None,
                       Field(exclude_if=lambda value: value is None)] = None

    @property
    def place(self) -> tuple[int, int]:
        """Its order in the message: by its sentence, then by what it asks for."""
        return self.sentence_start, -1 if self.target is None else self.target

    @property
    def request_start(self) -> int:
        """First requested byte, keeping the whole sentence's identity for a keyed retry."""
        if self.reading is not None and self.reading.prefix_end is not None:
            return self.reading.prefix_end
        return self.sentence_start


class ScreenWindowV1(StrictModel):
    """One answered screen window. A picked window has no pass decision."""

    sentence: NonNegativeInt
    window: NonNegativeInt
    passed: ContentDigest | None


class PendingPositionV1(StrictModel):
    """A quote in a numbered sentence (one-based) or the preceding message (zero)."""

    sentence: NonNegativeInt
    start: NonNegativeInt
    end: PositiveInt


class PendingParseV1(StrictModel):
    """A parse vote with its quotes in character coordinates."""

    request: RequestAnswer
    kind: KindAnswer
    about: AboutAnswer
    none_reason: Literal[NoneAnswer, "unsure"]
    asked: list[PendingPositionV1]
    scope: list[PendingPositionV1]
    replacement: list[PendingPositionV1] | None


class PendingIntentV1(StrictModel):
    """The sentence numbers a whole-message vote picked or left open."""

    asks: list[PositiveInt]
    unsure: list[PositiveInt]


class PendingVoteV1(StrictModel):
    """A completed vote. Neither the provider's model name nor its reply text belongs here."""

    vote: PositiveInt
    reply_digest: ContentDigest
    retried: bool
    reading: PendingParseV1 | PendingIntentV1


PendingPrompt = Literal["parse", "beside", "question", "intent"]


class PendingAnswerV1(StrictModel):
    """Votes for one exact input and prompt, in a particular round of reading."""

    occurrence: NonNegativeInt
    prompt: PendingPrompt
    input_digest: ContentDigest
    decision_id: ContentDigest
    created_ms: NonNegativeInt
    votes: list[PendingVoteV1]


class PendingReadingV1(StrictModel):
    """Decisions of an unfinished reading, bound to its exact inputs. No message text."""

    binding: ContentDigest
    screened: list[ScreenWindowV1]
    answers: list[PendingAnswerV1]


class MarkedPlaceV1(StrictModel):
    """A mark in a previous message and the keyed comparison for its value."""

    byte_start: NonNegativeInt
    binding: ContentDigest


class PreviousWordsV1(StrictModel):
    """Only words that survive from this read can supply the marked previous message."""

    origin: ContentDigest
    through_seq: NonNegativeInt
    whole: ContentDigest
    places: list[MarkedPlaceV1]


class ForgetTurnRequestsV1(StrictModel):
    """How one message was read: its proven context and its requests, in sentence order, with
    the sentences left unsettled. Everything a later step needs of the reading is here, so no
    erasure, restart or expiry of a cached reading changes what the message asked."""

    context: ContentDigest
    requests: list[TurnRequestV1]
    """At most MAX_READ_REQUESTS distinct requests, including their repeated occurrences."""
    unsettled: Annotated[list[UnsettledRangeV1], Field(
        max_length=MAX_READ_REQUESTS, exclude_if=lambda value: not value)] = []
    unmet: Annotated[list[UnsettledRangeV1], Field(
        max_length=MAX_READ_REQUESTS, exclude_if=lambda value: not value)] = []
    """The sentences a reader called a request and the count did not: nothing is forgotten or
    held for them, and the Add's report says so."""
    length: Annotated[PositiveInt | None, Field(exclude_if=lambda value: value is None)] = None
    """The message's UTF-8 bytes, which its offsets count."""
    read_at: Annotated[Timestamp | None, Field(exclude_if=lambda value: value is None)] = None
    unanswered: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A sentence is unsettled because the provider gave no answer about it: the message is
    read again, and ``read_at`` stays the time of the first try."""
    pending: Annotated[PendingReadingV1 | None, Field(
        exclude_if=lambda value: value is None)] = None
    refused: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """What was unanswered the provider refused for good: the Add does not wait for it."""
    add_failed: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """The Add committed, but its separate forget could not be completed."""
    add_taken: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0
    """An Add's separate settlement slot holds only its keyed context and how many
    of its own additions it took. No message length, ranges or reading time."""
    previous: Annotated[PreviousWordsV1 | None, Field(exclude_if=lambda v: v is None)] = None
    """The previous message this turn cited, or the latest one in the chat's own slot."""

    def owned(self, key: str) -> list[tuple[int, int]]:
        """The bytes with which the message makes one request, and asks for the same again: the
        command, or the words that name its thing in a sentence with several requests."""
        beside = Counter(entry.sentence_start for entry in self.requests)
        return [place for entry in self.requests if key in (entry.request_key, entry.repeats)
                and (reading := entry.reading) is not None
                for place in ([(entry.request_start, reading.end)] if beside[
                    entry.sentence_start] == 1 else [(quote.byte_start, quote.byte_end)
                                                     for quote in reading.asked
                                                     if not quote.previous])]

    @model_validator(mode="after")
    def validate_requests(self) -> Self:
        """Require distinct request keys and strictly increasing places, and that a repeated
        request names one that stands."""
        first = {row.request_key for row in self.requests if row.repeats is None}
        if len(first) > MAX_READ_REQUESTS:
            raise ValueError("The turn request index is full")
        if any(row.repeats is not None and row.repeats not in first for row in self.requests):
            raise ValueError("A repeated request names the request it repeats")
        for row in self.requests:
            reading = row.reading
            if reading is not None and any(
                    q.previous or not (row.sentence_start <= q.byte_start
                                       < q.byte_end <= reading.stop)
                    for q in reading.scope):
                raise ValueError("A request qualifier must lie within its sentence")
            if reading is not None and reading.prefix_start is not None and (
                    reading.prefix_end is None
                    or not row.sentence_start <= reading.prefix_start < reading.prefix_end):
                raise ValueError("A leading replacement must lie within its sentence")
            if reading is not None and reading.prefix_end is not None and (
                    not row.sentence_start < reading.prefix_end < reading.end == reading.stop
                    or not reading.asked or any(q.previous or not (
                        reading.prefix_end <= q.byte_start < q.byte_end <= reading.end)
                        for q in (*reading.asked, *reading.scope))):
                raise ValueError("A leading replacement must precede every requested quote")
            if reading is not None and (prior := reading.prior_replacement) is not None:
                if (prior.previous or not prior.byte_start < prior.byte_end <= row.sentence_start
                        or not reading.ready or reading.kind != _VALUE or reading.about != USER
                        or reading.whole or reading.part_only or reading.prefix_end is not None
                        or reading.end != reading.stop or len(reading.asked) != 1
                        or any(q.previous or not row.sentence_start <= q.byte_start
                               < q.byte_end <= reading.stop for q in reading.asked)):
                    raise ValueError("An earlier correction must precede a local value request")
        places = [row.place for row in self.requests]
        if places != sorted(set(places)) or len({row.request_key for row in self.requests}) != len(
            self.requests
        ):
            raise ValueError("A turn indexes each request and request key once, in order")
        return self


class PlanItemV1(StrictModel):
    """One row a plan takes or names: a memory, revision, sentence, name row, secret value
    or one of its own forgets' Runs, at the commit the plan read it at."""

    kind: ItemKind
    ref: _Id
    at_seq: NonNegativeInt
    byte_start: Annotated[NonNegativeInt | None,
                          Field(exclude_if=lambda value: value is None)] = None
    byte_end: Annotated[NonNegativeInt | None,
                        Field(exclude_if=lambda value: value is None)] = None

    @model_validator(mode="after")
    def validate_item(self) -> Self:
        """Require a byte range exactly for a sentence, and a nonempty one."""
        ranged = self.byte_start is not None and self.byte_end is not None
        if (self.kind == "span") != ranged or (
                self.byte_start is None) != (self.byte_end is None):
            raise ValueError("A sentence item, and only one, names its byte range")
        if ranged and self.byte_start is not None and self.byte_end is not None and (
                self.byte_end <= self.byte_start):
            raise ValueError("A sentence item's range is nonempty")
        return self


class ForgetPlanItemV1(StrictModel):
    """One page of a plan's items (``forget_plan_item:{scope}:{plan_id}:{n}``)."""

    plan_id: ContentDigest
    page: NonNegativeInt
    items: Annotated[list[PlanItemV1], Field(min_length=1, max_length=ITEMS_PER_PAGE)]


class DeltaJudgmentV1(StrictModel):
    """One delta row judged before the apply: the row at its commit and the verdict."""

    kind: Literal["memory", "part"]
    object_id: _Id
    seq: NonNegativeInt
    verdict: Literal["clear", "states", "unchecked"]

    @property
    def ref(self) -> str:
        """The row's fence ref."""
        return f"{self.kind}:{self.object_id}@{self.seq}"


class CheckCursorV1(StrictModel):
    """How far a check read one surface: the last row it finished."""

    surface: Annotated[str, Field(min_length=1, max_length=64)]
    last: _Id


class ForgetCheckV1(StrictModel):
    """A confirmation's judgments and progress (``forget_check:{scope}:{plan_id}``)."""

    plan_id: ContentDigest
    judgments: Annotated[list[DeltaJudgmentV1], Field(max_length=MAX_CHECK_JUDGMENTS)] = []
    cursors: Annotated[list[CheckCursorV1], Field(max_length=MAX_CHECK_CURSORS)] = []
    attempts: NonNegativeInt = 0
    spent_ms: NonNegativeInt = 0
    model_calls: NonNegativeInt = 0

    @model_validator(mode="after")
    def validate_check(self) -> Self:
        """Require each row at each commit judged once and each surface's cursor once."""
        refs = [row.ref for row in self.judgments]
        if len(set(refs)) != len(refs):
            raise ValueError("A check judges each row at each commit once")
        surfaces = [row.surface for row in self.cursors]
        if len(set(surfaces)) != len(surfaces):
            raise ValueError("A check keeps one cursor per surface")
        return self


class ReferenceFactV1(StrictModel):
    """One fact a plan forgets: its statement sealed for the plan, the user's whole sentence
    when that says more (sealed the same way), the keyed digest of the statement's words, the
    entity its tombstone stands under and its vector when one was read."""

    statement: Annotated[str, Field(min_length=1, max_length=MAX_SEALED_STATEMENT_CHARS)]
    said: Annotated[str | None, Field(min_length=1, max_length=MAX_SEALED_STATEMENT_CHARS,
                                      exclude_if=lambda value: value is None)] = None
    digest: ContentDigest
    entity_id: Annotated[EntityRef, OpaqueIdSpec("local"),
                         Field(exclude_if=lambda value: value == "user")] = "user"
    embedding: Annotated[EmbeddingVector | None,
                         Field(exclude_if=lambda value: value is None)] = None
    embedding_space: Annotated[str | None, Field(min_length=1, max_length=1024,
                                                 exclude_if=lambda value: value is None)] = None

    @model_validator(mode="after")
    def validate_vector(self) -> Self:
        """Require the vector and its space together."""
        if (self.embedding is None) != (self.embedding_space is None):
            raise ValueError("A reference fact keeps a vector with its space")
        return self


class ReferenceTargetV1(StrictModel):
    """One target as the prepare read it: its statement (sealed) and the Evidence it quoted."""

    memory_id: _Id
    fact: ReferenceFactV1
    sources: Annotated[list[_Id], Field(min_length=1, max_length=MAX_TOMBSTONE_SOURCES)]


class ReferenceSetV1(StrictModel):
    """What a plan forgets (``reference_set:{scope}:{plan_id}``): the user's words of the asked
    fact, each target's statement as read, the keyed digests of the residue names and of
    what is never a fact of the plan (a bundled target's whole statement, a reworded memory's
    old wording)."""

    plan_id: ContentDigest
    facts: Annotated[list[ReferenceFactV1], Field(max_length=MAX_REFERENCE_FACTS)] = []
    targets: Annotated[list[ReferenceTargetV1], Field(max_length=MAX_REFERENCE_FACTS)] = []
    residue: Annotated[list[ContentDigest], Field(max_length=MAX_REFERENCE_FACTS)] = []
    excluded: Annotated[list[ContentDigest], Field(max_length=MAX_REFERENCE_FACTS)] = []


CONTROL_FAMILIES: Final[dict[str, tuple[type[StrictModel], int]]] = {
    REQUEST_FAMILY: (ForgetRequestPlanV1, 2),
    TURN_FAMILY: (ForgetTurnRequestsV1, 2),
    PLAN_FAMILY: (ForgetPlanV2, 2),
    ITEM_FAMILY: (ForgetPlanItemV1, 3),
    CHECK_FAMILY: (ForgetCheckV1, 2),
    REFERENCE_FAMILY: (ReferenceSetV1, 2),
}
"""Each Control family this module writes: its value model and how many colon-separated
coordinates follow the family (scope, request key or plan id, and a page number for items)."""


@dataclass(frozen=True, slots=True)
class LedgerKey:
    """A parsed ledger Control key."""

    family: str
    scope_id: str
    plan_id: str
    page: int | None = None


def request_plan_key(scope_id: str, request_key: ContentBindingDigest) -> str:
    """Return the Control key for the scoped request-to-plan lookup."""
    return f"{REQUEST_FAMILY}:{scope_id}:{request_key}"


def turn_requests_key(scope_id: str, binding: ContentBindingDigest) -> str:
    """Return the Control key for an authenticated turn in the scope."""
    return f"{TURN_FAMILY}:{scope_id}:{binding}"


def plan_key(scope_id: str, plan_id: str) -> str:
    """``forget_plan:{scope}:{plan_id}``."""
    return f"{PLAN_FAMILY}:{scope_id}:{plan_id}"


def item_key(scope_id: str, plan_id: str, page: int) -> str:
    """``forget_plan_item:{scope}:{plan_id}:{n}``."""
    if page < 0:
        raise ValueError("An item page number is nonnegative")
    return f"{ITEM_FAMILY}:{scope_id}:{plan_id}:{page}"


def check_key(scope_id: str, plan_id: str) -> str:
    """``forget_check:{scope}:{plan_id}``."""
    return f"{CHECK_FAMILY}:{scope_id}:{plan_id}"


def reference_key(scope_id: str, plan_id: str) -> str:
    """``reference_set:{scope}:{plan_id}``."""
    return f"{REFERENCE_FAMILY}:{scope_id}:{plan_id}"


def kept_key(scope_id: str, plan_id: str) -> str:
    """``forget_plan_kept:{scope}:{plan_id}``."""
    return f"{KEPT_FAMILY}:{scope_id}:{plan_id}"


def parse_key(key: str) -> LedgerKey | None:
    """The coordinates of a plan row key, or None for another family or a noncanonical key
    (an empty coordinate, a page number that is not canonical decimal)."""
    family, _, rest = key.partition(":")
    spec = CONTROL_FAMILIES.get(family)
    if spec is None or family in (REQUEST_FAMILY, TURN_FAMILY):
        return None
    parts = rest.split(":")
    if len(parts) != spec[1] or not all(parts):
        return None
    page: int | None = None
    if family == ITEM_FAMILY:
        digits = parts[2]
        if not digits.isascii() or not digits.isdigit() or str(int(digits)) != digits:
            return None
        page = int(digits)
    return LedgerKey(family, parts[0], parts[1], page)


class ControlStore(Protocol):
    """The Control rows the ledger reads and writes, under the Writer mutex.

    ``write`` stores every row in one transaction; each row names the version it writes
    (0 for a new row, the stored version + 1 otherwise) and the call fails without writing
    when any stored version differs. ``delete`` removes rows in one transaction.
    """

    def locked(self) -> AbstractContextManager[None]:
        """Serialize a ledger operation across its reads and writes."""
        ...

    def read(self, key: str) -> tuple[int, object] | None:
        """The stored version and raw value of ``key``, or None."""
        ...

    def write(self, rows: Sequence[tuple[str, StrictModel, int]],
              gone: Sequence[str] = ()) -> None:
        """Store ``(key, value, version)`` rows, and remove the rows of ``gone``, in one
        transaction."""
        ...

    def delete(self, keys: Sequence[str]) -> None:
        """Remove the rows of ``keys`` in one transaction; an absent key is skipped."""
        ...

    def keys(self, family: str, scope_id: str, *, after: str | None, limit: int) -> list[str]:
        """The keys of ``family`` in ``scope_id`` in key order after ``after``, at most
        ``limit``."""
        ...


@dataclass(frozen=True, slots=True)
class ArmEvent:
    """A plan armed at its arm point: what the armed-needle port and its other listeners receive."""

    scope_id: str
    plan_id: str
    arm_seq: int
    arm_epoch: int


class LedgerError(Exception):
    """A ledger call out of order: the caller answers ``incomplete``, never retries."""


class ForgetLedger:
    """The plans of every scope, read and written through a `ControlStore`."""

    def __init__(self, store: ControlStore, clock: Callable[[], int],
                 listeners: Sequence[Callable[[ArmEvent], None]] = ()) -> None:
        self._store = store
        self._clock = clock
        self._listeners = tuple(listeners)

    def open(self, scope_id: str, plan: ForgetPlanV2, items: Sequence[PlanItemV1] = (),
             references: ReferenceSetV1 | None = None) -> ForgetPlanV2:
        """Store a prepared plan with its items and references, or join the plan of the same id
        as it stands (a plan id names one prepare: one that ended or expired stays so)."""
        self._check_draft(plan, references)
        with self._store.locked():
            stored = self.plan(scope_id, plan.plan_id)
            if stored is not None:
                return stored
            return self._insert(scope_id, plan, items, references)

    def lookup_request(
        self, scope_id: str, request_key: ContentBindingDigest,
        *, turn: ForgetTurnCoordinate | None = None,
    ) -> ForgetPlanV2 | None:
        """Read the plan for an authenticated request before sending provider inputs.

        Args:
            scope_id: The authenticated scope in this ledger's workspace.
            request_key: The service-issued key already verified for this caller and request.
            turn: The proof to recheck when resolving a request in the turn.

        Returns:
            The original plan with its current state and retained receipt, or None when
            unbound, outside the receipt window or bound to a different supplied coordinate.
            An expired prepare answers as expired
            through that same window.

        Raises:
            LedgerError: The lookup row cannot be read or its binding disagrees with the plan.
        """
        with self._store.locked():
            binding = self._request_binding(scope_id, request_key)
            if binding is None or (turn is not None and binding.turn != turn):
                return None
            plan = self._bound_plan(scope_id, request_key, binding)
            return None if self._past_receipt(plan, self._clock()) else plan

    def plugin_turn(
        self, scope_id: str, plan_id: ContentBindingDigest,
    ) -> tuple[ContentBindingDigest, ForgetTurnCoordinate, ForgetTurnRequestsV1] | None:
        """Return the live reading for a value supplied after the request.

        A preceding assertion belongs to the tagged Add. Its subject is
        already present, so joining it to the target would invent a second
        assertion and hold the receipt for a capture the plugin never asked for.
        """
        with self._store.locked():
            plan = self.plan(scope_id, plan_id)
            if (plan is None or plan.from_add or plan.request_key is None
                    or plan.state in TERMINAL or plan.route != _STATEMENT_ROUTE):
                return None
            key = ContentBindingDigest(plan.request_key)
            bound = self._request_binding(scope_id, key)
            if bound is None or bound.plan_id != plan_id or bound.turn is None:
                return None
            turn = bound.turn
            read = self.turn(scope_id, turn.binding)
            if read is None or read.context != turn.context or len(read.requests) != 1:
                return None
            entry, = read.requests
            reading = entry.reading
            if (entry.sentence_start != turn.sentence_start or entry.request_key != key
                    or reading is None or not reading.ready or read.unsettled
                    or reading.prefix_end is not None or reading.end == reading.stop):
                return None
            return key, turn, read

    def turn(
        self, scope_id: str, binding: ContentBindingDigest,
    ) -> ForgetTurnRequestsV1 | None:
        """Return the message reading or Add settlement at this binding, if kept.

        Raises:
            LedgerError: The turn index row cannot be read.
        """
        with self._store.locked():
            indexed = self._turn_requests(turn_requests_key(scope_id, binding))
        return None if indexed is None else indexed[0]

    def keep_turn(
        self, scope_id: str, binding: ContentBindingDigest, reading: ForgetTurnRequestsV1,
        *, gone: Sequence[str] = (),
    ) -> ForgetTurnRequestsV1:
        """Keep how a message was read before anything acts on it, and return the reading in
        force: the first one, once a plan was reserved for any of its requests. The write
        that keeps it also removes the rows of ``gone``, which end with it.

        Raises:
            LedgerError: The turn index row cannot be read.
        """
        key = turn_requests_key(scope_id, binding)
        with self._store.locked():
            stored = self._turn_requests(key)
            if stored is not None and not stored[0].unanswered and (
                    stored[0].context == reading.context or self._reserved(scope_id, stored[0])):
                return stored[0]
            if stored is not None and reading.unanswered:
                reading = reading.model_copy(update={"read_at": stored[0].read_at})
            self._store.write([(key, reading, 0 if stored is None else stored[1] + 1)], gone)
        return reading

    def _reserved(self, scope_id: str, reading: ForgetTurnRequestsV1) -> bool:
        return any(self._store.read(request_plan_key(
            scope_id, ContentBindingDigest(entry.request_key))) is not None
            for entry in reading.requests)

    def reserve_request(
        self, scope_id: str, plan: ForgetPlanV2, items: Sequence[PlanItemV1] = (),
        references: ReferenceSetV1 | None = None,
        *, kept: ForgetKeptPlanV1 | None = None, turn: ForgetTurnCoordinate | None = None,
    ) -> tuple[ForgetPlanV2, bool]:
        """Bind a prepared draft or an empty result, or join the first committed plan.

        Args:
            scope_id: The authenticated scope in this ledger's workspace.
            plan: A prepared draft carrying the authorized request key and original read point.
            items: The draft's prepared effects, including its target and span locators.
            references: The draft's reference set, when present.
            kept: The draft's already sealed continuation and kept effects. It is
                committed together with the request binding.
            turn: The issued reading's turn and sentence coordinate, when independently
                authenticated for this reservation.

        Returns:
            The authoritative plan and whether this call created it. Only a creator uses
            the draft's effects. A join uses the winning plan and its stored receipt or
            continues under the existing scope gate as authorized by the caller.

        Raises:
            LedgerError: The draft is invalid or expired, its plan id was opened separately,
                its binding or turn coordinate conflicts, or its receipt awaits collection.
        """
        if plan.state not in (NOTHING_MATCHED, WHICH_ONE):
            self._check_draft(plan, references)
        elif items or references is not None or kept is not None:
            raise LedgerError("An unmatched request has no plan effects")
        if (request_key := plan.request_key) is None:
            raise LedgerError("A keyed reservation requires a request key")
        if kept is not None and (plan.route != _STATEMENT_ROUTE or kept.plan != plan.plan_id
                                 or kept.expires_at != plan.expires_at):
            raise LedgerError("The kept record does not match the statement draft")
        with self._store.locked():
            binding = self._request_binding(scope_id, request_key)
            now = self._clock()
            if binding is not None:
                if binding.turn != turn:
                    raise LedgerError("The request's turn coordinate does not match")
                winner = self._bound_plan(scope_id, request_key, binding)
                if self._past_receipt(winner, now):
                    raise LedgerError("The request's plan is awaiting collection")
                return winner, False
            if plan.expires_at <= now:
                raise LedgerError("A keyed reservation requires a live draft")
            if self._store.read(plan_key(scope_id, plan.plan_id)) is not None:
                raise LedgerError("The draft's plan id was opened separately")
            return self._insert(scope_id, plan, items, references,
                                request_key=request_key, kept=kept, turn=turn), True

    def _request_binding(
        self, scope_id: str, request_key: ContentBindingDigest,
    ) -> ForgetRequestPlanV1 | None:
        stored = self._store.read(request_plan_key(scope_id, request_key))
        if stored is None:
            return None
        try:
            return ForgetRequestPlanV1.model_validate(stored[1])
        except ValidationError:
            raise LedgerError("The request's plan binding is invalid") from None

    def _bound_plan(
        self, scope_id: str, request_key: ContentBindingDigest, binding: ForgetRequestPlanV1,
    ) -> ForgetPlanV2:
        plan = self.plan(scope_id, binding.plan_id)
        if plan is None or plan.plan_id != binding.plan_id or plan.request_key != request_key:
            raise LedgerError("The request's plan binding does not match")
        return plan

    def _turn_requests(self, key: str) -> tuple[ForgetTurnRequestsV1, int] | None:
        stored = self._store.read(key)
        if stored is None:
            return None
        try:
            return ForgetTurnRequestsV1.model_validate(stored[1]), stored[0]
        except ValidationError:
            raise LedgerError("The turn request index is invalid") from None

    def check_turn(
        self, scope_id: str, turn: ForgetTurnCoordinate, request_key: ContentBindingDigest,
    ) -> None:
        """Check the turn before publishing any effects of a keyed draft.

        The caller holds the Writer through publication and reservation.

        Raises:
            LedgerError: The sentence or its context conflicts with the stored reading.
        """
        with self._store.locked():
            self._index_turn(scope_id, turn, request_key)

    def _index_turn(
        self, scope_id: str, turn: ForgetTurnCoordinate, request_key: ContentBindingDigest,
    ) -> tuple[str, ForgetTurnRequestsV1, int] | None:
        """The turn's row with this reservation; None when its reading already lists it."""
        key = turn_requests_key(scope_id, turn.binding)
        stored = self._turn_requests(key)
        entry = TurnRequestV1(sentence_start=turn.sentence_start, target=turn.target,
                              request_key=request_key)
        if stored is None:
            return key, ForgetTurnRequestsV1(context=turn.context, requests=[entry]), 0
        index, version = stored
        if index.context != turn.context:
            raise LedgerError("The reserved turn context does not match")
        if any((saved.place, saved.request_key) == (entry.place, request_key)
               for saved in index.requests):
            return None
        if any(saved.place == entry.place or saved.request_key == request_key
               for saved in index.requests):
            raise LedgerError("The request of the turn already has a reservation")
        if sum(row.repeats is None for row in index.requests) >= MAX_READ_REQUESTS:
            raise LedgerError("The turn request index is full")
        requests = sorted([*index.requests, entry], key=lambda row: row.place)
        return key, index.model_copy(update={"requests": requests}), version + 1

    @staticmethod
    def _past_receipt(plan: ForgetPlanV2, now: int) -> bool:
        return plan.ended_at is not None and now >= plan.ended_at + RECEIPT_MS

    @staticmethod
    def _check_draft(plan: ForgetPlanV2, references: ReferenceSetV1 | None) -> None:
        if plan.state != "prepared" or plan.items:
            raise LedgerError("A plan opens prepared, its items counted by the ledger")
        if references is not None and references.plan_id != plan.plan_id:
            raise LedgerError("A plan's references name the plan")

    def _insert(
        self, scope_id: str, plan: ForgetPlanV2, items: Sequence[PlanItemV1],
        references: ReferenceSetV1 | None, *, request_key: ContentBindingDigest | None = None,
        kept: ForgetKeptPlanV1 | None = None, turn: ForgetTurnCoordinate | None = None,
    ) -> ForgetPlanV2:
        pages = [list(items[at:at + ITEMS_PER_PAGE])
                 for at in range(0, len(items), ITEMS_PER_PAGE)]
        value = plan.model_copy(update={"items": len(items)})
        value = ForgetPlanV2.model_validate(value.model_dump())
        rows: list[tuple[str, StrictModel, int]] = [
            (plan_key(scope_id, str(plan.plan_id)), value, 0)]
        for number, page in enumerate(pages):
            rows.append((item_key(scope_id, str(plan.plan_id), number), ForgetPlanItemV1(
                plan_id=plan.plan_id, page=number, items=page), 0))
        if references is not None:
            rows.append((reference_key(scope_id, str(plan.plan_id)), references, 0))
        if request_key is not None:
            rows.append((request_plan_key(scope_id, request_key),
                         ForgetRequestPlanV1(plan_id=plan.plan_id, turn=turn), 0))
            if turn is not None and (
                    indexed := self._index_turn(scope_id, turn, request_key)) is not None:
                rows.append(indexed)
        if kept is not None:
            rows.append((kept_key(scope_id, plan.plan_id), kept, 0))
        self._store.write(rows)
        return value

    def plan(self, scope_id: str, plan_id: str) -> ForgetPlanV2 | None:
        """The plan as it stands now: one past its expiry that had not ended is expired, and
        so is one whose row does not decode (stored so, never raised)."""
        key = plan_key(scope_id, plan_id)
        stored = self._store.read(key)
        if stored is None:
            return None
        version, raw = stored
        now = self._clock()
        try:
            value = ForgetPlanV2.model_validate(raw)
        except ValidationError:
            value = None
        if value is not None and (value.state in TERMINAL or now < value.expires_at):
            return value
        expired = _expired(plan_id, value, now)
        self._store.write([(key, expired, version + 1)])
        return expired

    def statement_receipt(self, scope_id: str, plan_id: str) -> PlanReceiptV1 | None:
        """Return a statement plan's verdict within its receipt window."""
        plan = self._statement_receipted_plan(scope_id, plan_id)
        return None if plan is None else plan.receipt

    def _statement_receipted_plan(self, scope_id: str, plan_id: str) -> ForgetPlanV2 | None:
        plan = self.plan(scope_id, plan_id)
        if (
            plan is None or plan.route != _STATEMENT_ROUTE
            or plan.ended_at is None or self._clock() >= plan.ended_at + RECEIPT_MS
            or plan.receipt is None or plan.receipt.statement is None
        ):
            return None
        return plan

    def match_answer(self, scope_id: str, plan_id: str, memory_id: str,
                     key: ContentDigest, *, reject: bool) -> bool:
        """Accept an answer only for an outstanding question on this receipt."""
        with self._store.locked():
            plan = self._statement_receipted_plan(scope_id, plan_id)
            if (plan is None or plan.incomplete is None or (receipt := plan.receipt) is None
                    or (statement := receipt.statement) is None
                    or key in statement.rejected_matches or not any(
                        row.memory_id == memory_id and row.outcome == "left_readable"
                        for row in statement.outcomes)):
                return False
            if reject:
                updated = statement.model_copy(update={
                    "rejected_matches": [*statement.rejected_matches, key]})
                self._put(scope_id, plan.model_copy(update={
                    "receipt": receipt.model_copy(update={"statement": updated})}))
            return True

    def record_statement_recheck(self, scope_id: str, plan_id: str, *, verified: bool,
                                 account: ForgetAccountV1 | None = None) -> None:
        """Keep the post-sweep verdict, and the ``account`` it was read from, without extending
        the receipt window."""
        plan = self._statement_receipted_plan(scope_id, plan_id)
        if (plan is None or (receipt := plan.receipt) is None
                or (statement := receipt.statement) is None
                or statement.recheck_verified is not None):
            return
        checked = statement.model_copy(update={
            "recheck_verified": verified, "account": account or statement.account})
        self._put(scope_id, plan.model_copy(update={
            "receipt": receipt.model_copy(update={"statement": checked}),
        }))

    def items(self, scope_id: str, plan_id: str) -> list[PlanItemV1]:
        """The plan's items, page by page; a page that does not decode is skipped and the
        plan expires (`plan` then answers it expired)."""
        plan = self.plan(scope_id, plan_id)
        if plan is None:
            return []
        found: list[PlanItemV1] = []
        for number in range(-(-plan.items // ITEMS_PER_PAGE)):
            stored = self._store.read(item_key(scope_id, plan_id, number))
            try:
                if stored is None:
                    raise ValueError("missing page")
                found += ForgetPlanItemV1.model_validate(stored[1]).items
            except (ValidationError, ValueError):
                self._expire(scope_id, plan_id)
                return []
        return found

    def references(self, scope_id: str, plan_id: str) -> ReferenceSetV1 | None:
        """The plan's references, or None (absent or undecodable)."""
        stored = self._store.read(reference_key(scope_id, plan_id))
        if stored is None:
            return None
        try:
            return ReferenceSetV1.model_validate(stored[1])
        except ValidationError:
            return None

    def arm(self, scope_id: str, plan_id: str, *, seq: int, epoch: int) -> int:
        """Arm a prepared plan at the arm point ``seq`` (the caller holds the scope's erasure turn)
        and tell the listeners; an armed plan answers its arm point again and tells no one twice.

        Raises:
            LedgerError: For an absent, expired, ended or applied plan, or ``seq`` before the read
                point.
        """
        plan = self._live(scope_id, plan_id)
        if plan.arm_seq is not None:
            if plan.state != "armed":
                raise LedgerError("The plan was applied already")
            return plan.arm_seq
        if seq < plan.read_seq or (plan.read_epoch is not None and epoch < plan.read_epoch):
            raise LedgerError("A plan is armed at or after its read point and epoch")
        armed = plan.model_copy(update={"state": "armed", "arm_seq": seq, "arm_epoch": epoch})
        self._put(scope_id, ForgetPlanV2.model_validate(armed.model_dump()))
        event = ArmEvent(scope_id, plan_id, seq, epoch)
        for listener in self._listeners:
            listener(event)
        return seq

    def judge(self, scope_id: str, plan_id: str, judgments: Sequence[DeltaJudgmentV1], *,
              spent_ms: int = 0, model_calls: int = 0) -> ForgetCheckV1:
        """Record judgments of delta rows, before the apply only (a later judgment would read the
        apply's text after the forget took effect). A row judged again keeps its first verdict.

        Raises:
            LedgerError: For a plan that is not armed, or one already applied.
        """
        plan = self._live(scope_id, plan_id)
        if plan.state != "armed":
            raise LedgerError("Delta rows are judged after the arm and before the apply")
        check, version = self._check(scope_id, plan_id)
        known = {row.ref for row in check.judgments}
        added = [row for row in judgments if row.ref not in known]
        kept = [*check.judgments, *added][:MAX_CHECK_JUDGMENTS]
        value = ForgetCheckV1(
            plan_id=check.plan_id, judgments=kept, cursors=check.cursors,
            attempts=check.attempts + 1, spent_ms=check.spent_ms + spent_ms,
            model_calls=check.model_calls + model_calls)
        self._store.write([(check_key(scope_id, plan_id), value, version)])
        return value

    def verdicts(self, scope_id: str, plan_id: str) -> dict[str, Literal[
            "clear", "states", "unchecked"]]:
        """The recorded verdicts by delta row ref."""
        check, _ = self._check(scope_id, plan_id)
        return {row.ref: row.verdict for row in check.judgments}

    def fence(self, scope_id: str, plan_id: str, seq: int) -> ForgetPlanV2:
        """Record the apply point ``seq``: the plan is applying. Repeated with the same apply point,
        it answers the plan as stored.

        Raises:
            LedgerError: For a plan not armed, an apply point before the arm point, or another apply
                point.
        """
        plan = self._live(scope_id, plan_id)
        if plan.fence_seq is not None:
            if plan.fence_seq != seq:
                raise LedgerError("The plan applied at another commit")
            return plan
        if plan.arm_seq is None or seq < plan.arm_seq:
            raise LedgerError("A plan applies after it is armed")
        applied = ForgetPlanV2.model_validate(
            plan.model_copy(update={"state": "applying", "fence_seq": seq}).model_dump())
        self._put(scope_id, applied)
        return applied

    def finish(self, scope_id: str, plan_id: str, *, verified: bool,
               incomplete: IncompleteKind | None = None,
               receipt: PlanReceiptV1 | None = None) -> ForgetPlanV2:
        """End the plan ``verified`` or ``incomplete`` (with its kind) and keep its receipt.
        An ended plan answers as stored.

        Raises:
            LedgerError: A verdict without an apply point or a checked statement receipt,
                or an incomplete verdict without a kind.
        """
        plan = self.plan(scope_id, plan_id)
        if plan is None:
            raise LedgerError("The plan is gone")
        if plan.state in TERMINAL:
            return plan
        statement_checked = plan.route == _STATEMENT_ROUTE and receipt is not None and (
            receipt.statement is not None
        )
        if verified and (incomplete is not None or (
            plan.fence_seq is None and not statement_checked
        )):
            raise LedgerError("Only an applied plan verifies, and with no incomplete kind")
        if not verified and incomplete is None:
            raise LedgerError("An incomplete plan says why")
        ended = ForgetPlanV2.model_validate(plan.model_copy(update={
            "state": "verified" if verified else "incomplete", "incomplete": incomplete,
            "ended_at": self._clock(), "receipt": receipt or PlanReceiptV1()}).model_dump())
        self._put(scope_id, ended)
        return ended

    def collect(self, scope_id: str, *, limit: int = 128) -> int:
        """Delete up to ``limit`` plans of ``scope_id`` whose receipt time has passed, each
        with its items, check and references, in pages; expire a waiting plan past its
        expiry on the way. How many plans were deleted."""
        now = self._clock()
        deleted = 0
        after: str | None = None
        while deleted < limit:
            keys = self._store.keys(PLAN_FAMILY, scope_id, after=after, limit=limit)
            for key in keys:
                parsed = parse_key(key)
                if parsed is None:
                    continue
                with self._store.locked():
                    plan = self.plan(scope_id, parsed.plan_id)
                    if plan is None or not self._past_receipt(plan, now):
                        continue
                    self._drop_plan(scope_id, parsed.plan_id, plan.request_key)
                    deleted += 1
                if deleted >= limit:
                    break
            if len(keys) < limit:
                break
            after = keys[-1]
        self._collect_turns(scope_id, now, limit=limit)
        return deleted

    def _collect_turns(self, scope_id: str, now: int, *, limit: int) -> None:
        """Delete the readings no plan was reserved for, once their receipt time has passed."""
        after: str | None = None
        while True:
            keys = self._store.keys(TURN_FAMILY, scope_id, after=after, limit=limit)
            for key in keys:
                with self._store.locked():
                    try:
                        stored = self._turn_requests(key)
                    except LedgerError:
                        continue
                    if (stored is not None and stored[0].read_at is not None
                            and now >= stored[0].read_at + RECEIPT_MS
                            and not self._reserved(scope_id, stored[0])):
                        self._store.delete([key])
            if len(keys) < limit:
                return
            after = keys[-1]

    def drop_scope(self, scope_id: str, *, limit: int = 128) -> int:
        """Delete every plan of ``scope_id``, waiting or ended, with its items, check,
        references and kept record, in pages: the user is being deleted, so a plan's
        confirmation that comes later finds no plan, and none of the words a plan keeps
        sealed stays. How many plans were deleted."""
        deleted = 0
        with self._store.locked():
            while keys := self._store.keys(PLAN_FAMILY, scope_id, after=None, limit=limit):
                for key in keys:
                    parsed = parse_key(key)
                    if parsed is None:
                        self._store.delete([key])
                        continue
                    plan = self.plan(scope_id, parsed.plan_id)
                    self._drop_plan(scope_id, parsed.plan_id,
                                    None if plan is None else plan.request_key)
                deleted += len(keys)
            for family in (REQUEST_FAMILY, TURN_FAMILY):
                while keys := self._store.keys(family, scope_id, after=None, limit=limit):
                    self._store.delete(keys)
        return deleted

    def _live(self, scope_id: str, plan_id: str) -> ForgetPlanV2:
        plan = self.plan(scope_id, plan_id)
        if plan is None or plan.state in TERMINAL:
            raise LedgerError("The plan is gone, expired or ended")
        return plan

    def _put(self, scope_id: str, plan: ForgetPlanV2) -> None:
        key = plan_key(scope_id, str(plan.plan_id))
        stored = self._store.read(key)
        self._store.write([(key, plan, 0 if stored is None else stored[0] + 1)])

    def _expire(self, scope_id: str, plan_id: str) -> None:
        key = plan_key(scope_id, plan_id)
        stored = self._store.read(key)
        if stored is None:
            return
        try:
            value = ForgetPlanV2.model_validate(stored[1])
        except ValidationError:
            value = None
        if value is not None and value.state in TERMINAL:
            return
        self._store.write([(key, _expired(plan_id, value, self._clock()), stored[0] + 1)])

    def _check(self, scope_id: str, plan_id: str) -> tuple[ForgetCheckV1, int]:
        stored = self._store.read(check_key(scope_id, plan_id))
        if stored is None:
            return ForgetCheckV1(plan_id=ContentBindingDigest(plan_id)), 0
        try:
            return ForgetCheckV1.model_validate(stored[1]), stored[0] + 1
        except ValidationError:
            # Judgments that do not decode are judgments not made: their rows remain.
            return ForgetCheckV1(plan_id=ContentBindingDigest(plan_id)), stored[0] + 1

    def _drop_plan(
        self, scope_id: str, plan_id: str, request_key: ContentBindingDigest | None,
    ) -> None:
        self._drop_children(scope_id, plan_id)
        keys = [plan_key(scope_id, plan_id)]
        if request_key is not None:
            key = request_plan_key(scope_id, request_key)
            stored = self._store.read(key)
            if stored is not None:
                try:
                    binding = ForgetRequestPlanV1.model_validate(stored[1])
                except ValidationError:
                    binding = None
                if binding is not None and binding.plan_id == plan_id:
                    keys.append(key)
                    if binding.turn is not None:
                        self._drop_turn_request(scope_id, binding.turn, request_key, keys)
        self._store.delete(keys)

    def _drop_turn_request(
        self, scope_id: str, turn: ForgetTurnCoordinate, request_key: ContentBindingDigest,
        delete: list[str],
    ) -> None:
        key = turn_requests_key(scope_id, turn.binding)
        try:
            stored = self._turn_requests(key)
        except LedgerError:
            # A malformed row answers no lookup and is discarded with the scope.
            return
        if stored is None or stored[0].context != turn.context:
            return
        index, version = stored
        if not any(entry.sentence_start == turn.sentence_start and entry.request_key == request_key
                   for entry in index.requests):
            return
        requests = [entry for entry in index.requests
                    if request_key not in (entry.request_key, entry.repeats)]
        if requests:
            self._store.write([(key, index.model_copy(update={"requests": requests}),
                                version + 1)])
        else:
            delete.append(key)

    def _drop_children(self, scope_id: str, plan_id: str) -> None:
        prefix = f"{ITEM_FAMILY}:{scope_id}:{plan_id}:"
        after: str | None = prefix
        while True:
            keys = self._store.keys(ITEM_FAMILY, scope_id, after=after, limit=ITEMS_PER_PAGE)
            mine = [key for key in keys if key.startswith(prefix)]
            if mine:
                self._store.delete(mine)
            if len(mine) < len(keys) or len(keys) < ITEMS_PER_PAGE:
                break
            after = keys[-1]
        self._store.delete([check_key(scope_id, plan_id), reference_key(scope_id, plan_id),
                            kept_key(scope_id, plan_id)])


def _expired(plan_id: str, value: ForgetPlanV2 | None, now: int) -> ForgetPlanV2:
    """``value`` expired at ``now``; a row that did not decode becomes an expired plan with
    no read point (0) and no items."""
    if value is None:
        return ForgetPlanV2(
            plan_id=ContentBindingDigest(plan_id), route="statement", read_seq=0, state="expired",
            created_at=max(now - 1, 0), expires_at=max(now, 1), ended_at=now,
            receipt=PlanReceiptV1())
    return ForgetPlanV2.model_validate(value.model_copy(update={
        "state": "expired", "incomplete": None, "ended_at": now,
        "receipt": value.receipt or PlanReceiptV1()}).model_dump())



# The ledger over the Writer and its forget hooks ---------------------------------------------
# The Writer, the index pages and the hooks are imported where they are used: the Control
# registry (``core.controls``) imports this module's records.

_ROUTES: Final[dict[str, PlanRoute]] = {"statement": _STATEMENT_ROUTE, "by_id": "memory_id",
                                        "in_chat": "chat"}
_PLAN_PURPOSES: Final[dict[str, str]] = {"by_id": "forget-memory-plan",
                                         "in_chat": "forget-chat-plan"}
_ACTIVE: Final = "active"


def plan_id_of(route: str, plan_ref: str,
               bind: Callable[[str, object], ContentBindingDigest]) -> str:
    """The ledger id of a plan: a forget by statement's plan binding as it is; a forget by
    memory id's and an in-chat forget's reference, keyed (a forget by memory id's is the key
    its judgments are kept under, ``StatementForget._memory_plan``)."""
    purpose = _PLAN_PURPOSES.get(route)
    return plan_ref if purpose is None else str(bind(purpose, plan_ref))


class WriterControls:
    """`ControlStore` over the Writer, every call under its mutex."""

    def __init__(self, writer: Writer) -> None:
        self._writer = writer

    def locked(self) -> AbstractContextManager[None]:
        """Hold the Writer across a lookup, reservation or retirement."""
        return self._writer.write_scope()

    def read(self, key: str) -> tuple[int, object] | None:
        """The stored version and raw value of ``key``."""
        with self._writer.write_scope():
            stored = self._writer.get_control(key)
        return None if stored is None else (int(stored["version"]), stored["value"])

    def write(self, rows: Sequence[tuple[str, StrictModel, int]],
              gone: Sequence[str] = ()) -> None:
        """Store the rows and remove those of ``gone`` in one write, or do nothing when a
        stored version moved."""
        from quotemem.store.writer import RowWrite

        writer = self._writer
        with writer.write_scope():
            now = _now()
            for key, _, version in rows:
                stored = writer.get_control(key)
                if version != (0 if stored is None else int(stored["version"]) + 1):
                    raise LedgerError("A ledger row changed meanwhile")
            controls = [RowWrite("control", writer.materialize_control(
                key, value.model_dump(mode="json"), version, now))
                for key, value, version in rows]
            _, plan = writer.plan_rows(controls, None)
            writer.plan_control_deletes(plan, gone)
            writer.write_plan(plan)

    def delete(self, keys: Sequence[str]) -> None:
        """Remove the rows of ``keys`` (`Writer.delete_controls`), then empty ``memory.db``'s
        write-ahead log (``store.log_checkpoint``), whose older page images may still hold
        them; readers holding the log leave it to the background."""
        from quotemem.store.erasure_gate import on_event_loop

        self._writer.delete_controls(keys)
        log = self._writer.runtime.log
        if log is not None:
            log.request(wait=not on_event_loop())

    def keys(self, family: str, scope_id: str, *, after: str | None, limit: int) -> list[str]:
        """The keys of ``family`` in ``scope_id`` after ``after``, in key order."""
        prefix = f"{family}:{scope_id}:"
        found = sorted(key for row in self._writer.iter_rows("control")
                       if (key := str(row["key"])).startswith(prefix)
                       and (after is None or key > after))
        return found[:limit]


class WriterChanges:
    """`forget_kernel.fence.ChangeReader` over the Writer (the caller holds its mutex)."""

    def __init__(self, writer: Writer, scope_kind: ScopeKind) -> None:
        self._writer = writer
        self._scope_kind: ScopeKind = scope_kind
        self._epochs: dict[str, int | None] = {}

    def _epoch(self, run_id: object) -> int | None:
        if not isinstance(run_id, str):
            return None
        if run_id not in self._epochs:
            run = self._writer.get_row("run", run_id)
            epoch = None if run is None else run.get("admitted_erase_epoch")
            self._epochs[run_id] = epoch if isinstance(epoch, int) else None
        return self._epochs[run_id]

    def memory(self, memory_id: str) -> MemoryState | None:
        """The memory's scope, item and head commits and its head's quotes."""
        item = self._writer.get_row("item", memory_id)
        if item is None:
            return None
        head = self._writer.get_row("revision", item["current_revision_id"])
        quotes = () if head is None else tuple(
            (str(quote["evidence_id"]), int(quote["byte_start"]), int(quote["byte_end"]))
            for quote in head["snapshot"]["quote_spans"])
        return MemoryState(str(item["scope_id"]), int(item["commit_seq"]),
                           None if head is None else int(head["commit_seq"]), quotes)

    def evidence(self, evidence_id: str) -> EvidenceState | None:
        """The Evidence row's scope, whether it is active, and its withheld ranges."""
        row = self._writer.get_row("evidence", evidence_id)
        if row is None:
            return None
        return EvidenceState(str(row["scope_id"]), row["state"] == _ACTIVE, tuple(
            WithheldRange(int(held["byte_start"]), int(held["byte_end"]),
                          self._epoch(held.get("run_id")))
            for held in row["withheld_spans"]))

    def tombstones_after(self, scope_id: str, tombstone_seq: int) -> list[TombstoneState]:
        """The scope's tombstones above ``tombstone_seq``."""
        from quotemem.store.entity_ops import TxnRows
        from quotemem.store.indexed import TombstoneRows

        txn = TxnRows(self._writer, self._scope_kind, scope_id, 0, _now(), "")
        return [TombstoneState(str(row["statement_digest"]),
                               tuple(str(source) for source in row["source_evidence_ids"]),
                               self._epoch(row["forget_run_id"]))
                for row in txn.pages(TombstoneRows(scope_kind=self._scope_kind,
                                                   scope_id=scope_id,
                                                   after_tombstone_seq=tombstone_seq))]

    def entity_seq(self, entity_id: str) -> int | None:
        """The entity row's commit, or None for an entity with no row (the user)."""
        row = self._writer.get_row("entity", entity_id)
        return None if row is None else int(row["commit_seq"])

    def stating(self, scope_id: str, digest: str) -> list[tuple[str, int | None]]:
        """The memories of ``digest`` with their head's commit."""
        from quotemem.store.entity_ops import TxnRows
        from quotemem.store.indexed import MemoryTableRows

        txn = TxnRows(self._writer, self._scope_kind, scope_id, 0, _now(), "")
        found: list[tuple[str, int | None]] = []
        for row in txn.pages(MemoryTableRows(scope_kind=self._scope_kind, scope_id=scope_id,
                                             statement_digest=digest)):
            head = self._writer.get_row("revision", row["current_revision_id"])
            found.append((str(row["object_id"]), None if head is None else int(head["commit_seq"])))
        return found


def counter(writer: Writer, key: str) -> int:
    """A Control counter's value (0 before its first write)."""
    stored = writer.get_control(key)
    return 0 if stored is None else int(stored["value"]["seq"])


def ledger_of(writer: Writer, clock: Callable[[], int] | None = None) -> ForgetLedger:
    """The ledger over ``writer``, on ``clock`` (the wall clock when none is given)."""
    return ForgetLedger(WriterControls(writer), clock or _now)


def open_statement_plan(writer: Writer, scope_id: str, plan_id: str, read_seq: int,
                        clock: Callable[[], int], *,
                        request_key: ContentDigest | None = None) -> ForgetPlanV2:
    """Open a forget by statement's plan at its read point, with the epoch and tombstone
    point read now (a plan already open is joined)."""
    with writer.write_scope():
        epoch = counter(writer, f"erase_epoch:{scope_id}")
        stones = counter(writer, f"tombstone_seq:{scope_id}")
    now = clock()
    return ledger_of(writer, clock).open(scope_id, ForgetPlanV2(
        plan_id=ContentBindingDigest(plan_id), route=_STATEMENT_ROUTE, read_seq=read_seq,
        request_key=request_key,
        read_epoch=epoch, read_tombstone_seq=stones, state="prepared", created_at=now,
        expires_at=now + PLAN_TTL_MS))


def ledger_behind(store: object) -> ForgetLedger | None:
    """The ledger of the Writer behind a hook store; None for a store without one."""
    writer = _writer_of(store)
    return None if writer is None else ledger_of(writer)


def _writer_of(store: object) -> Writer | None:
    """The Writer behind a hook store (``service.forget_sequence.WriterStore``)."""
    from quotemem.store.writer import Writer

    writer = getattr(store, "writer", None)
    return writer if isinstance(writer, Writer) else None


def _prepared(facts: PrepareFacts) -> None:
    """``on_prepare``: open the plan at its read point with the epoch and tombstone point
    read now (`plan_stands` uses the tombstone point only when the epoch did not move between
    the read point and now)."""
    writer = _writer_of(facts.store)
    if writer is None:
        return
    plan_id = plan_id_of(facts.route, facts.plan_ref, writer.bind_content)
    with writer.write_scope():
        epoch = counter(writer, f"erase_epoch:{facts.scope_id}")
        stones = counter(writer, f"tombstone_seq:{facts.scope_id}")
    now = _now()
    items = [*(PlanItemV1(kind="memory", ref=take.memory_id, at_seq=facts.read_seq)
               for take in facts.take),
             *(PlanItemV1(kind="span", ref=span.evidence_id, at_seq=facts.read_seq,
                          byte_start=span.byte_start, byte_end=span.byte_end)
               for span in facts.withheld)]
    ledger_of(writer).open(facts.scope_id, ForgetPlanV2(
        plan_id=ContentBindingDigest(plan_id), route=_ROUTES[facts.route],
        request_key=None if facts.request_key is None else ContentBindingDigest(
            facts.request_key),
        read_seq=facts.read_seq, read_epoch=epoch, read_tombstone_seq=stones, state="prepared",
        created_at=now, expires_at=now + PLAN_TTL_MS), items)


def _armed(event: ArmEventHook) -> None:
    """``on_arm``: arm the plan at the arm point with the scope's erase epoch. A plan the ledger
    does not hold is left to the old checks."""
    writer = _writer_of(event.store)
    if writer is None:
        return None
    plan_id = plan_id_of(event.route, event.plan_ref, writer.bind_content)
    ledger = ledger_of(writer, lambda: event.clock_ms)
    plan = ledger.plan(event.scope_id, plan_id)
    if plan is None or plan.state in TERMINAL:
        return None
    if plan.arm_seq is None:
        with writer.write_scope():
            epoch = counter(writer, f"erase_epoch:{event.scope_id}")
        ledger.arm(event.scope_id, plan_id, seq=max(event.arm_seq, plan.read_seq), epoch=epoch)
    return None


def _applying(effects: ApplyEffects) -> Sequence[RemainRef]:
    """``on_apply_txn``: record the apply point, the commit of the plan's first apply
    transaction."""
    from quotemem.service.forget_hooks import running

    writer = _writer_of(effects.store)
    facts = effects.facts or running()
    if writer is None or facts is None:
        return ()
    plan_id = plan_id_of(facts.route, facts.plan_ref, writer.bind_content)
    ledger = ledger_of(writer)
    plan = ledger.plan(effects.scope_id, plan_id)
    if plan is not None and plan.state not in TERMINAL and plan.arm_seq is not None and (
            plan.fence_seq is None):
        with writer.write_scope():
            seq = counter(writer, "commit_seq") + 1
        ledger.fence(effects.scope_id, plan_id, seq)
    return ()


def install(hooks: ForgetHooks) -> None:
    """Register the ledger's hooks: the plan at its prepare, the arm point at its arm, and the
    apply point at its first apply transaction. The ledger adds no verdict veto: a
    confirmation's answer is judged on the delta since the read point by the confirmation's
    own check of what was stored after it, and a replayed confirmation answers as it did."""
    hooks.on_prepare.append(_prepared)
    hooks.on_arm.append(_armed)
    hooks.on_apply_txn.append(_applying)
