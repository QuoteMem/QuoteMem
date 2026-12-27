"""Explicit memory-level forget through the single Writer's application owner.

Preparation records the selected versions and their source ranges. Confirmation
must repeat that exact selection before the owner issues a write intent.
Only the verified final receipt establishes
completion; transport acknowledgement or an admitted worker does not.

Forget by statement prepares a plan instead: the memories that state one
statement, picked by the product's judge, each with its exact head. Its
confirmation repeats that plan and forgets every target through the same
forget, one after another; each target's forget is atomic and the statement as
a whole is resumable by repeating the confirmation.

In the ``agent`` Add mode (``explicit-request-v2``) a plan also names sentences of the
user's Evidence that state the statement (``spans``): the confirmation withholds them with
the first forgotten memory, or, when no memory states the fact, through a forget of the
sentences alone (``span_intent``), whose outcome names no memory. A target
bundling the fact with an unrelated one is named in ``bundled``, with the user's
``statement``: its forget tombstones the user's words, not the bundle.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum, auto
from typing import Annotated, Final, Literal, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from quotemem.api.memory_many import (
    ForgetIdentityV1,
    MemoryManyConfirmV1,
    MemoryManyEntryV1,
    MemoryManyOperations,
    MemoryManyPreparedV1,
    MemoryManyPrepareV1,
    MemoryManyResponseV1,
    OfferedEditV1,
    SelectedMemoryV1,
)
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetAccountV1, ForgetReceiptV3
from quotemem.core.forget_consent import MAX_CONSENT_SOURCES
from quotemem.core.forget_match import Exclusion
from quotemem.core.forget_pick import (
    FORGET_PICK_PROMPT_VERSION,
    MAX_FORGET_CANDIDATES,
    MAX_FORGET_PICK_VOTES,
    MAX_FORGET_STATEMENT_CHARS,
    Method,
    Role,
    Stage,
)
from quotemem.core.identity import ULID, ArtifactId, IntegrityDigest
from quotemem.core.technical_types import (
    ContentDigest,
    ExternalId,
    LocalId,
    NonNegativeInt,
    Timestamp,
)
from quotemem.forget.parse_reply import RequestAnswer
from quotemem.service.lifecycle import ServiceLifetime, ServiceUnavailable
from quotemem.service.request_key import (
    MAX_REMAINS,
    ForgetRemainV1,
    MemoryForgetResponseV3,
)
from quotemem.store.metadata import StrictModel


class MemoryForgetPrepareRequestV1(ForgetIdentityV1):
    """Select one memory for an explicit operation in the authenticated user scope."""

    memory_id: ULID
    expected_revision_id: ULID
    local_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """Local uses stored vectors and text only. Full may also ask the judge."""


class MemoryForgetRequestV1(MemoryForgetPrepareRequestV1):
    """Confirm the exact prepared current head; never infer consent from free text."""

    expected_content_hash: IntegrityDigest
    intent_key: Annotated[LocalId, Field(repr=False)]
    """Opaque reference to the preview, bound to the entire confirmation and its principal."""


class ForgetStatementAffectedV1(StrictModel):
    """A memory outside what the user picked that a forget changes anyway (``agent`` mode).

    Clause-level withholding keeps another memory's own clause readable where it can; a
    memory whose only support still lies in what the forget withholds cannot keep it, and a
    memory the forget takes with its target (a correction's refuted value, or a later memory
    that replaced it and still names it: "... instead of playing badminton") goes with it. A
    prepare lists each such memory beforehand with its ``statement`` (``unreadable``: it may
    stop being readable; ``forgotten``: it is forgotten too), and the statement confirmation
    lists what happened to each memory outside the plan's targets that was readable before
    it and is no longer: ``unreadable`` (it stays, unreadable until told again) or
    ``forgotten``. Nothing of a forgotten memory's words is returned by the confirmation.

    A memory that tells the forgotten detail beside other facts ("Lin Xiaoyu is an architect." after
    "forget my wife's name") is ``reworded`` instead: the prepare lists it with the statement
    it will have ("The user's wife is an architect.", which shows nothing forgotten), and the
    confirmation lists exactly those memories once they state only the rest, still readable
    and found. A memory the forget cannot reword safely is listed ``unreadable`` or
    ``forgotten`` by both. A conversation forget lists a memory supported independently
    elsewhere as ``requoted`` when it keeps its statement and loses only the selected quotes."""

    model_config = ConfigDict(frozen=True)
    memory_id: ULID
    effect: Literal["unreadable", "forgotten", "reworded", "requoted"]
    statement: Annotated[str | None, Field(repr=False,
                                           exclude_if=lambda value: value is None)] = None


class MemoryForgetPreparedV2(StrictModel):
    """The complete confirmation body, its expiry and the retention notice.

    The notice discloses before confirmation that forget keeps an unreadable
    tombstone to block relearning; nothing here claims any deletion.
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[2] = 2
    status: Literal["confirmation_required"] = "confirmation_required"
    confirmation: MemoryForgetRequestV1
    expires_at: Timestamp
    retention_notice: Literal["forget_keeps_unreadable_tombstone_v1"] = (
        "forget_keeps_unreadable_tombstone_v1"
    )
    affected: Annotated[list[ForgetStatementAffectedV1],
                        Field(exclude_if=lambda value: not value)] = []
    """Additional effects selected before confirmation."""
    edits: Annotated[list[OfferedEditV1], Field(exclude_if=lambda v: not v)] = []
    still_mentions: Annotated[list[SelectedMemoryV1], Field(exclude_if=lambda v: not v)] = []


class MemoryForgetResponseV2(StrictModel):
    """Verified forget with its retained receipt v3 and exact client-operation binding."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[2] = 2
    status: Literal["verified"] = "verified"
    request_digest: IntegrityDigest
    controller_run_id: ULID
    receipt_ref: ArtifactId
    receipt: ForgetReceiptV3
    scope_state: Literal["ready", "maintenance_pending"]
    account: Annotated[ForgetAccountV1 | None, Field(exclude_if=lambda value: value is None)] = None


class MatchReplyV1(StrictModel):
    """An explicit answer to one possible match on an incomplete forget."""

    model_config = ConfigDict(frozen=True)
    plan_binding: ContentDigest
    memory_id: ULID
    match_key: ContentDigest
    same: bool


class _SourceSelection(StrictModel):
    """Pin the current versions whose whole source messages the user wants to delete."""

    delete_sources: list[MemoryManyEntryV1] | None = Field(
        default=None, min_length=1, max_length=100, exclude_if=lambda v: v is None)

    @field_validator("delete_sources")
    @classmethod
    def unique_sources(cls, rows: list[MemoryManyEntryV1] | None) -> list[MemoryManyEntryV1] | None:
        if rows and len({row.memory_id for row in rows}) != len(rows):
            raise ValueError("Select each memory once")
        return rows


class MemoryForgetStatementPrepareRequestV1(_SourceSelection):
    """Name a statement, conversation or set of memories whose messages go."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    client_session_id: Annotated[ExternalId, Field(repr=False)]
    request_id: Annotated[ExternalId, Field(repr=False)]
    statement: Annotated[str, Field(min_length=1, max_length=MAX_FORGET_STATEMENT_CHARS,
                                    repr=False, validate_default=False,
                                    exclude_if=lambda v: not v)] = ""
    conversation: ContentDigest | None = Field(default=None, exclude_if=lambda v: v is None)
    request_key: ContentDigest | None = Field(default=None, exclude_if=lambda value: value is None)
    shows_preview: bool = Field(default=False, exclude_if=lambda value: not value)
    unattended: bool = Field(default=False, exclude_if=lambda value: not value)
    """The sender says nobody reads the answer: it is decided, never asked."""
    replay_session_id: ExternalId | None = Field(default=None, exclude_if=lambda v: v is None)
    replay_add_id: ExternalId | None = Field(default=None, exclude_if=lambda v: v is None)
    choose_ref: ContentDigest | None = Field(default=None, repr=False,
                                            exclude_if=lambda v: v is None)
    match_reply: Annotated[MatchReplyV1 | None,
                           Field(exclude_if=lambda value: value is None)] = None
    """The key of the request this statement serves, as ``POST /memory/forget/read`` minted
    it; None for a statement sent without a read."""

    @model_validator(mode="after")
    def one_form(self) -> Self:
        if self.replay_session_id is not None or self.replay_add_id is not None:
            if (not self.replay_session_id or not self.replay_add_id or not self.request_key
                    or self.choose_ref or self.match_reply or self.shows_preview):
                raise ValueError("Replay requires the original read and one late Add")
        if self.choose_ref is not None and self.match_reply is not None:
            raise ValueError("A numbered reply cannot change its target")
        if self.delete_sources and self.conversation is not None:
            raise ValueError("Select messages or a conversation")
        if self.conversation is None and not self.delete_sources:
            if not self.statement:
                raise ValueError("Missing forget target")
        elif self.model_fields_set & {"statement", "request_key", "match_reply", "choose_ref"}:
            raise ValueError("Name the conversation alone")
        return self

    @field_validator("user_id", "client_session_id", "request_id", "statement")
    @classmethod
    def valid_text(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Operation text must contain valid Unicode") from None
        if not value.strip():
            raise ValueError("Operation text must not be blank")
        return value


class ForgetStatementTargetV1(StrictModel):
    """One picked memory with the exact head its forget binds."""

    model_config = ConfigDict(frozen=True)
    memory_id: ULID
    expected_revision_id: ULID
    expected_content_hash: IntegrityDigest


class ForgetStatementCandidateRefV1(StrictModel):
    """One candidate the pick read, at the head it read."""

    model_config = ConfigDict(frozen=True)
    memory_id: ULID
    revision_id: ULID


MAX_FORGET_TARGETS = 64
"""Memories one statement plan forgets: the judge's picks and, in the ``agent`` mode, the
other memories it finds stating the statement."""


class MemoryForgetStatementRequestV1(_SourceSelection):
    """Confirm a prepared statement plan exactly as prepared; never inferred from text.

    ``plan_binding`` is the workspace's keyed binding of the whole plan (principal,
    session, request, statement, targets, candidates, sentences, ``erase_epoch``, expiry),
    so a confirmation names only a plan this workspace prepared. ``spans`` are the
    sentences that state the statement (``agent`` mode); ``span_intent`` is the prepared
    forget of those sentences when no memory is a target.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    client_session_id: Annotated[ExternalId, Field(repr=False)]
    request_id: Annotated[ExternalId, Field(repr=False)]
    conversation: ContentDigest | None = Field(default=None, exclude_if=lambda v: v is None)
    targets: list[ForgetStatementTargetV1]
    candidates: Annotated[list[ForgetStatementCandidateRefV1],
                          Field(max_length=MAX_FORGET_CANDIDATES)]
    erase_epoch: NonNegativeInt
    expires_at: Timestamp
    plan_binding: ContentDigest
    source_before: Timestamp | None = Field(default=None, exclude_if=lambda v: v is None)
    admission: ContentDigest | None = Field(default=None, repr=False,
                                             exclude_if=lambda v: v is None)
    spans: Annotated[list[QuoteSpanV1], Field(exclude_if=lambda value: not value)] = []
    span_intent: Annotated[str | None, Field(max_length=512, repr=False,
                                             exclude_if=lambda value: value is None)] = None
    bundled: Annotated[list[ULID], Field(max_length=MAX_FORGET_TARGETS,
                                         exclude_if=lambda value: not value)] = []
    """Targets that bundle the fact with an unrelated one (``agent`` mode): each
    is forgotten whole, and its tombstone states ``statement`` instead of the bundle, so the
    unrelated fact may be told again."""
    statement: Annotated[str | None, Field(min_length=1, max_length=MAX_FORGET_STATEMENT_CHARS,
                                           repr=False,
                                           exclude_if=lambda value: value is None)] = None
    """The user's words of the fact, given exactly when ``bundled`` names a target."""

    @field_validator("user_id", "client_session_id", "request_id")
    @classmethod
    def valid_identity(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Operation identity must contain valid Unicode") from None
        return value

    @model_validator(mode="after")
    def forgets_something(self) -> Self:
        if self.delete_sources and self.conversation is not None:
            raise ValueError("Select messages or a conversation")
        if self.conversation is not None or self.delete_sources:
            if not self.spans or self.span_intent or self.bundled or self.statement:
                raise ValueError("A conversation plan selects whole messages")
            return self
        if len(self.targets) > MAX_FORGET_TARGETS or len(self.spans) > MAX_CONSENT_SOURCES:
            raise ValueError("Statement selection exceeds its bounds")
        if not self.targets and not self.spans:
            raise ValueError("A statement plan forgets a memory or a sentence")
        if self.span_intent is not None and (self.targets or not self.spans):
            raise ValueError("Only a plan of sentences alone carries their prepared forget")
        if self.targets and not self.candidates:
            raise ValueError("A plan of memories names the candidates it read")
        if (self.statement is None) != (not self.bundled) or not set(self.bundled) <= {
                target.memory_id for target in self.targets}:
            raise ValueError("Bundled targets are targets, given with the user's statement")
        return self


class ForgetStatementCandidateV1(StrictModel):
    """One candidate the pick read: its head, statement, decided role and whether picked."""

    model_config = ConfigDict(frozen=True)
    memory_id: ULID
    revision_id: ULID
    statement: Annotated[str, Field(repr=False)]
    role: Role
    target: bool
    excluded: Annotated[Exclusion | None, Field(exclude_if=lambda value: value is None)] = None
    """Why a candidate the judge picked is no target (``agent`` mode)."""
    bundled: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A target that also states a fact the judge finds unrelated to the statement (``agent``
    mode): it is forgotten whole, as its words state the fact; a client may tell the user
    what else it said."""


class ForgetStatementSpanV1(StrictModel):
    """One sentence of the user's Evidence the ``agent`` mode's prepare judged:
    its position, text, decided role, whether the plan withholds it, and why not."""

    model_config = ConfigDict(frozen=True)
    evidence_id: ULID
    byte_start: NonNegativeInt
    byte_end: NonNegativeInt
    text: Annotated[str, Field(repr=False)]
    role: Role | None
    """None for a forget request asking this statement, taken without a vote."""
    target: bool
    excluded: Annotated[Exclusion | None, Field(exclude_if=lambda value: value is None)] = None


class ForgetStatementCallsV1(StrictModel):
    """The provider calls one ``agent``-mode prepare made: judge votes and embedding calls."""

    model_config = ConfigDict(frozen=True)
    judge: NonNegativeInt
    embedding: NonNegativeInt


type PickPromptVersion = Literal["memory-forget-pick-v1", "memory-forget-pick-detail-v1"]
"""The prompt a pick's classify votes sent: the pick's, or a detail request's."""


class ForgetStatementVoteV1(StrictModel):
    """One decision's answered votes (content-free)."""

    model_config = ConfigDict(frozen=True)
    stage: Stage
    key: Annotated[str, Field(min_length=1, max_length=256)]
    votes: dict[str, Annotated[int, Field(ge=0, le=MAX_FORGET_PICK_VOTES)]]
    decided: Annotated[str, Field(min_length=1, max_length=32)]
    fallback: bool


class ForgetStatementDecisionV1(StrictModel):
    """How the judge reached the targets: method, calls, fallbacks and every decision's votes."""

    model_config = ConfigDict(frozen=True)
    prompt_version: PickPromptVersion = FORGET_PICK_PROMPT_VERSION
    prompt_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    method: Method | None
    calls: NonNegativeInt
    answered: NonNegativeInt
    fallbacks: NonNegativeInt
    votes: list[ForgetStatementVoteV1]


class ForgetStatementEarlierV1(StrictModel):
    """What the two forget paths had done for the same request of the session (``agent`` mode):
    the forget by statement (its prepare's result or its confirmation) and the
    in-chat forget an Add holding the same "please forget ..." ran, with the memories and
    sentences both forgot for it. A plugin reads it to tell the user the final outcome."""

    model_config = ConfigDict(frozen=True)
    statement: Literal["nothing_matched", "prepared", "forgotten"] | None
    in_chat: Literal["nothing_matched", "forgotten"] | None
    forgotten: NonNegativeInt
    withheld: NonNegativeInt
    at: Timestamp


_COMPLETED_PREPARE: Final = "completed"


type StatementStatus = Literal["verified", "incomplete", "pending"]


class ForgetProgressV1(StrictModel):
    """Durable page receipts, independent of whole-request verification."""

    plan_binding: ContentDigest
    status: StatementStatus
    total: NonNegativeInt
    forgotten: NonNegativeInt
    rounds: NonNegativeInt


class ConversationCountsV1(StrictModel):
    """Message and memory counts for a conversation or a set of whole messages."""

    messages: NonNegativeInt
    memories_forgotten: NonNegativeInt
    memories_kept: NonNegativeInt
    shared: bool = Field(default=False, exclude_if=lambda value: not value)
    said_elsewhere: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0


CHOOSE: Final = "choose"


class ChoiceTake(StrEnum):
    """The action the numbered line previews on its displayed memory."""

    PART = auto()
    WHOLE = auto()
    NOTHING = auto()


class ForgetChoiceV1(StrictModel):
    """Display the retained statement for a partial cut, otherwise the current statement."""

    model_config = ConfigDict(frozen=True)
    n: Annotated[int, Field(ge=1, le=5)]
    memory_id: ULID | None
    """None for an action on the words of a sentence that no memory represents."""
    statement: Annotated[str, Field(min_length=1, repr=False)]
    subject_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    takes: ChoiceTake | None = Field(default=None, exclude_if=lambda value: value is None)


def _validate_choices(status: str, choices: list[ForgetChoiceV1], ref: str | None) -> None:
    if status == CHOOSE:
        # The wire preserves every displayed number. Alternatives to a whole memory
        # precede it, including the one line that leaves everything as it was.
        actions = [row.takes for row in choices]
        whole = [row.memory_id for row in choices if row.takes == ChoiceTake.WHOLE
                 and row.memory_id is not None]
        whole_count = actions.count(ChoiceTake.WHOLE)
        valid = (len(choices) >= 2 and actions.count(ChoiceTake.NOTHING) == 1
                 and None not in actions and len(set(whole)) == len(whole)
                 and actions == [ChoiceTake.PART] * actions.count(ChoiceTake.PART)
                 + [ChoiceTake.NOTHING] + [ChoiceTake.WHOLE] * whole_count)
        if not valid or ref is None or any(row.n != n for n, row in enumerate(choices, 1)):
            raise ValueError("A choice needs distinct, numbered actions and a reference")
    elif choices or ref is not None:
        raise ValueError("Only a question offers choices")


class MemoryForgetStatementPreparedV1(StrictModel):
    """The prepared plan, a keyed operation's terminal receipt, or no match.

    For ``which_one``, ask the user to identify one match before making a new request.
    With ``part_only``, the request asked for only a part of what a memory says: ask which
    words to forget.
    Send an available confirmation back unchanged. A terminal operation answers with
    its receipt instead. A caller may verify the echoed key before consuming either.
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    conversation: ConversationCountsV1 | None = Field(default=None, exclude_if=lambda v: v is None)
    continuing: Annotated[NonNegativeInt | None,
                          Field(exclude_if=lambda value: value is None)] = None
    status: Literal["confirmation_required", "nothing_matched", "which_one", "choose", "completed"]
    part_only: bool = Field(default=False, exclude_if=lambda value: not value)
    choices: Annotated[list[ForgetChoiceV1], Field(max_length=5, repr=False,
                                                   exclude_if=lambda v: not v)] = []
    choose_ref: ContentDigest | None = Field(default=None, repr=False,
                                            exclude_if=lambda v: v is None)
    confirmation: MemoryForgetStatementRequestV1 | None
    expires_at: Timestamp | None
    retention_notice: Literal["forget_keeps_unreadable_tombstone_v1"] = (
        "forget_keeps_unreadable_tombstone_v1"
    )
    candidates: list[ForgetStatementCandidateV1]
    possible_matches: Annotated[list[str], Field(exclude_if=lambda value: not value)] = []
    message: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None
    decision: ForgetStatementDecisionV1 | None
    request_key: Annotated[ContentDigest | None,
                           Field(exclude_if=lambda value: value is None)] = None
    receipt: Annotated[MemoryForgetStatementResponseV1 | None,
                       Field(exclude_if=lambda value: value is None)] = None
    spans: Annotated[list[ForgetStatementSpanV1], Field(exclude_if=lambda value: not value)] = []
    """The sentences judged (``agent`` mode); those with ``target`` are the plan's."""
    calls: Annotated[ForgetStatementCallsV1 | None,
                     Field(exclude_if=lambda value: value is None)] = None
    """Every provider call of the prepare (``agent`` mode)."""
    earlier: Annotated[ForgetStatementEarlierV1 | None,
                       Field(exclude_if=lambda value: value is None)] = None
    """What either forget path did for the same request of the session before this prepare
    (``agent`` mode): an Add's in-chat forget may have forgotten it already."""
    affected: Annotated[list[ForgetStatementAffectedV1],
                        Field(exclude_if=lambda value: not value)] = []
    """The memories outside the targets the confirmation may leave unreadable (``agent``
    mode): a kept memory whose only support the forget withholds."""
    account: Annotated[ForgetAccountV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """For ``nothing_matched``: why nothing goes, and what looked close and stays. For a
    question: what may be meant too and no line takes."""

    @model_validator(mode="after")
    def plan_fields(self) -> Self:
        _validate_choices(self.status, self.choices, self.choose_ref)
        ready = self.status == "confirmation_required"
        if ready != (self.confirmation is not None) or ready != (self.expires_at is not None):
            raise ValueError("Only a plan to confirm carries a confirmation and expiry")
        if (self.status == _COMPLETED_PREPARE) != (self.receipt is not None) or (
            self.receipt is not None and (
                self.request_key is None or self.receipt.request_key != self.request_key
            )
        ):
            raise ValueError("A completed prepare carries the receipt of its request key")
        return self


def choice_question(matches: list[str]) -> str:
    """Ask for a distinguishing subject without disclosing its value."""
    return f"Which should I forget, {matches[0]} or {matches[1]}?"


def unasked_notice(request: str, statements: Sequence[str]) -> str:
    """Tell the person that nothing changed and what else would have gone."""
    chinese = any("\u4e00" <= c <= "\u9fff" for c in request)
    shown = [text for text in statements if text][:3]
    if chinese:
        head = "没有改动。这样做还会改掉下面这些你没有提到的记忆" if shown else "没有改动。"
        tail = "如果确实要这样做，请在记忆页面操作。"
    else:
        head = ("Nothing changed. This would also change memories you did not mention"
                if shown else "Nothing changed.")
        tail = "If that is what you want, do it on the Memories page."
    lines = [head + ("：" if chinese and shown else ":" if shown else ""), *shown, tail]
    return "\n".join(lines)


PART_IS_DONE = "What was clear is already forgotten. The lines are what is left to decide."
"""What a report says beside a question when the request has changed something already."""
SPELLING_HELP: Final = (
    "If this is the same person, ask to forget their name using the spelling shown here."
)


SPELLING_READ: Final = "Your request was read as about the name shown here, as it was stored."


class ForgetStatementOutcomeV1(StrictModel):
    """One target's result: forgotten now with its receipt, gone before, or changed.

    ``taken_whole`` names a removed target whose other content went with it.
    Its receipt still counts the removal. A separate ``left_readable`` may
    follow if the check could not clear everything the person asked to forget.
    ``forgotten_earlier``: the memory no longer exists (an earlier confirmation of this
    plan, or another forget or erase, removed it). ``changed``: its head moved after the
    plan was prepared, so it was not forgotten. The forget of a plan's sentences alone
    names no memory: its ``withheld_spans`` counts them, and
    ``forgotten_earlier`` says a forget already withheld them all. A last ``left_readable``,
    which names no memory, says the confirmation's own check found something it forgot still
    readable: a sentence the plan listed, the sentence of a memory it removed or hid, a memory
    the plan listed as going, a memory or saved sentence that names a forgotten value as no
    longer the case, the value a rewording left out with the words naming it as replaced, or a
    memory or sentence stored while the plan waited that states a forgotten fact again and
    that the confirmation did not take.
    """

    model_config = ConfigDict(frozen=True)
    memory_id: ULID | None
    withheld_spans: Annotated[NonNegativeInt | None,
                              Field(exclude_if=lambda value: value is None)] = None
    match_key: Annotated[ContentDigest | None,
                         Field(exclude_if=lambda value: value is None)] = None
    possible_matches: Annotated[list[str], Field(exclude_if=lambda value: not value)] = []
    """Readable spellings to decide separately, never copied into the receipt."""
    message: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None
    outcome: Literal["verified", "taken_whole", "forgotten_earlier", "changed", "left_readable"]
    controller_run_id: ULID | None = None
    receipt_ref: ArtifactId | None = None
    receipt: ForgetReceiptV3 | None = None


class MemoryForgetStatementResponseV1(StrictModel):
    """Every target's outcome; ``verified`` only when no target is left current and the
    confirmation's own check finds nothing it forgot left readable."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    status: StatementStatus
    progress: Annotated[ForgetProgressV1 | None,
                        Field(exclude_if=lambda value: value is None)] = None
    request_digest: IntegrityDigest
    request_key: Annotated[ContentDigest | None,
                           Field(exclude_if=lambda value: value is None)] = None
    outcomes: list[ForgetStatementOutcomeV1]
    scope_state: Literal["ready", "maintenance_pending"]
    earlier: Annotated[ForgetStatementEarlierV1 | None,
                       Field(exclude_if=lambda value: value is None)] = None
    """Both forget paths' record of this request after the confirmation (``agent`` mode),
    the in-chat forget's included; a repeated confirmation reads it again."""
    forgotten: Annotated[NonNegativeInt | None, Field(exclude_if=lambda value: value is None)
                         ] = None
    """Memories this confirmation removed (``agent`` mode): its targets, the memories left
    without readable support that it forgot too, and every other memory that stated the fact
    and is no longer readable, those stored after the plan was prepared included; never one
    of ``affected``."""
    withheld_spans: Annotated[NonNegativeInt | None,
                              Field(exclude_if=lambda value: value is None)] = None
    """Sentences this confirmation withheld (``agent`` mode), each counted once: the targets'
    quotes and the plan's sentences restating the fact that no forget had withheld before it
    and that it withheld, and those saved after the plan was prepared that restate it. Spans of
    one message that overlap are one sentence. Each outcome's count is its own target's
    (``receipt.counts.evidence_spans_withheld``, a forget of the sentences alone's
    ``withheld_spans``), so outcomes may count one sentence twice (two targets quoting it);
    this count does not."""
    affected: Annotated[list[ForgetStatementAffectedV1],
                        Field(exclude_if=lambda value: not value)] = []
    """Memories the plan kept that this confirmation changed all the same (``agent`` mode)."""
    remains: Annotated[list[ForgetRemainV1], Field(max_length=MAX_REMAINS,
                                                   exclude_if=lambda value: not value)] = []
    """What a hook that stopped the forget said remains (``incomplete``): surfaces, rows, kinds
    and counts, never text."""
    account: Annotated[ForgetAccountV1 | None, Field(exclude_if=lambda value: value is None)] = None
    said_elsewhere: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0
    """The other conversations that still say words of a deleted one. They stay, as nobody
    asked for those."""


MAX_READ_TEXT_CHARS = 4000
"""The longest user message a forget read takes (a plugin sends at most this)."""
MAX_READ_REQUESTS = 16


class MemoryForgetReadRequestV1(StrictModel):
    """One user message of a turn whose forget requests the service reads (a plugin's route).

    ``turn_key`` is the client's id of the turn, which names each request's key
    (``service/request_key.mint``); ``previous`` is the user's message before it, which a
    request may refer back to. ``previous_turn_key`` identifies its read. An empty key
    prevents recovery from an earlier read. An empty ``text`` asks nothing.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    client_session_id: Annotated[ExternalId, Field(repr=False)]
    turn_key: Annotated[ExternalId, Field(repr=False)]
    choose_ref: ContentDigest | None = Field(default=None, repr=False,
                                            exclude_if=lambda v: v is None)
    progress: Annotated[ContentDigest | None, Field(exclude_if=lambda v: v is None)] = None
    text: Annotated[str, Field(max_length=MAX_READ_TEXT_CHARS, repr=False)]
    previous: Annotated[str, Field(max_length=MAX_READ_TEXT_CHARS, repr=False)] = ""
    previous_turn_key: ExternalId | Literal[""] | None = Field(
        default=None, repr=False, exclude_if=lambda v: v is None)


class ForgetReadSentenceV1(StrictModel):
    """A sentence's UTF-8 byte range in the text the service received."""

    model_config = ConfigDict(frozen=True)
    start: NonNegativeInt
    end: NonNegativeInt


class ForgetReadRequestV1(StrictModel):
    """One forget request of a read message.

    ``statement`` is what it asks to forget, as the request parse settled it (the sentence
    itself when it did not settle), which a forget by statement takes with ``request_key``.
    ``kind`` is the parse's kind of request (``forget/parse.Kind``), None when it did not
    settle it; ``refers_back`` says it asks to forget
    earlier words, ``keeps_rest`` that its sentence also tells a new value.
    """

    model_config = ConfigDict(frozen=True)
    statement: Annotated[str, Field(min_length=1, max_length=MAX_FORGET_STATEMENT_CHARS)]
    request_key: ContentDigest
    choose_ref: ContentDigest | None = Field(default=None, repr=False,
                                            exclude_if=lambda v: v is None)
    kind: Annotated[str, Field(min_length=1, max_length=16)] | None
    sentence: ForgetReadSentenceV1
    refers_back: bool
    keeps_rest: bool


class MemoryForgetReadResponseV1(StrictModel):
    """What a user message asks to forget.

    ``status`` is the request parse's own answer for the message: ``yes`` when it settled at
    least one request, ``unsure`` when a sentence may be one and it did not settle it
    (nothing is forgotten, and nothing is hidden), and ``no`` when it asks nothing. A message
    no model answers about has no status: the read is ``provider_unavailable``, unless a
    sentence begins as a request does, which is ``unsure``. A message the provider refuses
    to read is ``unsure`` without ``requests``: whether it asks is not known, and no later
    read tells it.
    ``unsettled`` says whether any sentence stayed unsettled, also beside settled requests.
    ``pick`` says how the shown list ended that the message came after and took nothing of. A
    message that is wholly a pick took no line (``none``) or came when the list was over
    (``expired``). One about something else ended the list (``other``) and is read as well:
    the other fields are of that reading. ``unread`` stands for that reading while no model
    answers about the message: the list is over, and what the message asks is not known yet.
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    progress: Annotated[ForgetProgressV1 | None,
                        Field(exclude_if=lambda v: v is None)] = None
    status: RequestAnswer | Literal["choose", "unread"]
    choices: Annotated[list[ForgetChoiceV1], Field(max_length=5, repr=False,
                                                   exclude_if=lambda v: not v)] = []
    choose_ref: ContentDigest | None = Field(default=None, repr=False,
                                            exclude_if=lambda v: v is None)
    requests: Annotated[list[ForgetReadRequestV1], Field(max_length=MAX_READ_REQUESTS)]
    unsettled: bool = False
    pick: Annotated[Literal["none", "other", "expired"] | None,
                    Field(exclude_if=lambda v: v is None)] = None
    account: Annotated[ForgetAccountV1 | None, Field(exclude_if=lambda v: v is None)] = None
    """For ``choose``: what may be meant too and no line takes."""

    @model_validator(mode="after")
    def consistent_choices(self) -> Self:
        _validate_choices(self.status, self.choices, self.choose_ref)
        if self.status == CHOOSE and self.requests:
            raise ValueError("A question grants no deletion authority")
        return self


@runtime_checkable
class ChoiceOperations(Protocol):
    """Resolve one answer to an already shown list under the same user and session."""

    def prepare_choice_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryManyPreparedV1 | MemoryForgetStatementPreparedV1: ...


class MemoryForgetOperations(Protocol):
    """The initialized single-Writer owner authorizes and executes both operations."""

    def prepare_memory_forget(
        self, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2: ...

    def forget_memory(
        self, request: MemoryForgetRequestV1,
    ) -> MemoryForgetResponseV2 | MemoryForgetResponseV3: ...


@runtime_checkable
class StatementForgetOperations(Protocol):
    """The owner's forget by statement: prepare a plan, then confirm it."""

    def prepare_statement_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1 | MemoryManyPreparedV1: ...

    def forget_statement(
        self, request: MemoryForgetStatementRequestV1,
    ) -> MemoryForgetStatementResponseV1: ...


@runtime_checkable
class ForgetReadOperations(Protocol):
    """The owner's read of one user message's forget requests."""

    def read_forget_requests(
        self, request: MemoryForgetReadRequestV1,
    ) -> MemoryForgetReadResponseV1: ...


type ForgetRequest = (MemoryManyPrepareV1 | MemoryForgetPrepareRequestV1
                      | MemoryForgetStatementPrepareRequestV1
                      | MemoryForgetStatementRequestV1 | MemoryForgetReadRequestV1)


def parse_memory_forget_request[RequestT: ForgetRequest](
    raw: object, model: type[RequestT],
) -> RequestT:
    """Validate wire or SDK input while dropping payload-bearing validation errors."""
    if isinstance(raw, StrictModel):
        payload = dict(raw.__dict__)
        if isinstance(raw, MemoryForgetStatementPrepareRequestV1) and (
                raw.conversation or raw.delete_sources):
            # Omitted defaults are not a second form when revalidating the SDK model.
            for key in ("statement", "match_reply", "request_key", "choose_ref"):
                if key not in raw.model_fields_set and not payload.get(key):
                    payload.pop(key, None)
        payload.update(raw.__pydantic_extra__ or {})
        raw = payload
    try:
        return model.model_validate(raw)
    except ValidationError:
        raise QuoteMemError("invalid_request", "Memory forget selection is invalid") from None


class MemoryForgetService:
    """Share the running application's admission and shutdown drain without new workers."""

    def __init__(self, operations: MemoryForgetOperations, lifetime: ServiceLifetime) -> None:
        self._operations, self._lifetime = operations, lifetime

    def prepare_memory_forget(
        self, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2:
        try:
            with self._lifetime.admission():
                return self._operations.prepare_memory_forget(
                    parse_memory_forget_request(request, MemoryForgetPrepareRequestV1),
                )
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def forget_memory(
        self, request: MemoryForgetRequestV1,
    ) -> MemoryForgetResponseV2 | MemoryForgetResponseV3:
        try:
            with self._lifetime.admission():
                return self._operations.forget_memory(
                    parse_memory_forget_request(request, MemoryForgetRequestV1),
                )
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def prepare_many(self, request: MemoryManyPrepareV1) -> MemoryManyPreparedV1:
        try:
            with self._lifetime.admission():
                if not isinstance(self._operations, MemoryManyOperations):
                    raise QuoteMemError("invalid_request", "Grouped forget is unavailable")
                return self._operations.prepare_many(
                    parse_memory_forget_request(request, MemoryManyPrepareV1))
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def forget_many(self, request: MemoryManyConfirmV1) -> MemoryManyResponseV1:
        try:
            with self._lifetime.admission():
                if not isinstance(self._operations, MemoryManyOperations):
                    raise QuoteMemError("invalid_request", "Grouped forget is unavailable")
                return self._operations.forget_many(
                    parse_memory_forget_request(request, MemoryManyConfirmV1))
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None


class StatementForgetService:
    """Admit forget by statement under the running application's lifetime, like forget."""

    def __init__(self, operations: StatementForgetOperations, lifetime: ServiceLifetime) -> None:
        self._operations, self._lifetime = operations, lifetime

    def prepare_choice_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryManyPreparedV1 | MemoryForgetStatementPreparedV1:
        """Route a numbered answer to its own bounded confirmation."""
        try:
            with self._lifetime.admission():
                if not isinstance(self._operations, ChoiceOperations):
                    raise QuoteMemError("invalid_request", "Forget choices are unavailable")
                return self._operations.prepare_choice_forget(
                    parse_memory_forget_request(request, MemoryForgetStatementPrepareRequestV1))
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def prepare_statement_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1 | MemoryManyPreparedV1:
        try:
            with self._lifetime.admission():
                return self._operations.prepare_statement_forget(
                    parse_memory_forget_request(request, MemoryForgetStatementPrepareRequestV1),
                )
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def forget_statement(
        self, request: MemoryForgetStatementRequestV1,
    ) -> MemoryForgetStatementResponseV1:
        try:
            with self._lifetime.admission():
                return self._operations.forget_statement(
                    parse_memory_forget_request(request, MemoryForgetStatementRequestV1),
                )
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None

    def read_forget_requests(
        self, request: MemoryForgetReadRequestV1,
    ) -> MemoryForgetReadResponseV1:
        operations = self._operations
        if not isinstance(operations, ForgetReadOperations):
            raise QuoteMemError("invalid_request", "Forget requests are not read here")
        try:
            with self._lifetime.admission():
                return operations.read_forget_requests(
                    parse_memory_forget_request(request, MemoryForgetReadRequestV1),
                )
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "Memory forget is unavailable") from None
