"""One record per forget request: its typed value, and the moves it can make.

A later turn, a later step and the Writer use a request only through its record: who asked and
where, the person's own words, the ranges the parse read in them, the numbered units a forget
may take (each with the memory and the revision it was read at), the votes of each, the question
with the numbers shown, the answer and the end. No old message is read again.

The states::

    read -> judged -> open -> done | kept | expired | failed

``judged``: the units are closed; votes are added to them. ``open``: a question was shown and
waits. An answer keeps the record ``open`` until the forget it allows was committed. ``done``:
something was taken. ``kept``: the person declined, or said something else. ``expired``: nobody
answered in time. ``failed``: it could not be carried out. Every end drops the words, the texts,
the units and the votes; ids, the state, counts, the receipt and the request's place stay.

`allowed` says which units a list may hold. It is the only rule for that, and
``store/forget_request.py`` is the only module that turns its answer into a ``ConsentV1`` and
the only one that writes a record. Texts are stored sealed (`SealedText`). This module is pure.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence, Set
from typing import Annotated, Final, Literal, Self, cast

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_choice import parse_choice
from quotemem.core.forget_consent import (
    PART_REWORD,
    PART_VERSIONS,
    PART_WHOLE,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    AdminKind,
    ConsentOrigin,
    ItemPart,
    ItemRef,
)
from quotemem.core.forget_receipts import ForgetChangedV1
from quotemem.core.identity import ULID
from quotemem.core.statement import HexDigest
from quotemem.core.technical_types import ContentDigest, ExternalId, NonNegativeInt, Timestamp
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

RECORD_FAMILY: Final = "forget_request"
"""``forget_request:{scope}:{id}``: one request."""
OPEN_FAMILY: Final = "forget_open"
"""``forget_open:{scope}:{session}``: the one open question of a conversation and route."""
QUESTION_TTL_MS: Final = 600_000
"""How long a question can be answered."""
READ_TTL_MS: Final = 3_600_000
"""How long a request that was read, and neither asked about nor carried out, stays open."""
RECEIPT_TTL_MS: Final = 86_400_000
"""How long an ended record still answers a resend of its turns."""
MAX_LINES: Final = 5
MAX_UNITS: Final = 512
MAX_RANGES: Final = 64
MAX_SEALED_TEXT: Final = 512 * 1024

type Change = Literal["whole", "drop_aside", "cut", "reword", "versions", "sentence"]
"""``sentence``: words of a message no memory stands for; the unit has no item, only sources."""
type EffectAnswer = Literal["asked", "part", "not_asked", "unsure"]
type Route = Literal["chat", "plugin", "mcp", "console", "admin"]
type SaidRole = Literal["user", "direct", "admin"]
type Origin = Literal["person", "admin"]
type RecordState = Literal["read", "judged", "open", "done", "kept", "expired", "failed"]

# The closed values above by name: code compares and passes these, never a spelled word.
WHOLE: Final = PART_WHOLE
DROP_ASIDE: Final = "drop_aside"
CUT: Final = "cut"
REWORD: Final = PART_REWORD
VERSIONS: Final = PART_VERSIONS
SENTENCE_ONLY: Final = "sentence"
ASKED: Final = VOTE_ASKED
ADMIN: Final = "admin"
PERSON: Final = "person"
READ: Final = "read"
JUDGED: Final = "judged"
OPEN: Final = "open"
DONE: Final = "done"
KEPT: Final = "kept"
EXPIRED: Final = "expired"
FAILED: Final = "failed"
BY_VOTES: Final = "votes"
BY_ANSWER: Final = "answer"

LIVE: Final[frozenset[RecordState]] = frozenset({READ, JUDGED, OPEN})
ENDS: Final[frozenset[RecordState]] = frozenset({DONE, KEPT, EXPIRED, FAILED})
_MOVES: Final[Mapping[RecordState, frozenset[RecordState]]] = {
    # A preview, or a list no vote is needed for, is shown as soon as its units are closed.
    READ: frozenset[RecordState]({JUDGED, OPEN}) | ENDS,
    # Votes are added to the closed units; a run tried again judges again, as nothing was shown.
    JUDGED: frozenset[RecordState]({JUDGED, OPEN}) | ENDS,
    OPEN: frozenset[RecordState]({OPEN}) | ENDS,
}
_PART_OF: Final[Mapping[Change, ItemPart | None]] = {
    WHOLE: WHOLE, DROP_ASIDE: REWORD, CUT: REWORD, REWORD: REWORD, VERSIONS: VERSIONS,
    SENTENCE_ONLY: None}


def _array(value: object) -> object:
    """Accept a JSON array for a tuple; the elements stay strict."""
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


def _absent(value: object) -> bool:
    return value is None or value == ()


SealedText = Annotated[str, Field(max_length=MAX_SEALED_TEXT)]
"""A text sealed with the store's own seal for its record and field. A unit builder gives plain
text; ``store.forget_request`` seals it before it is written and refuses to write it plain.
A field of this type says ``repr=False`` itself: inside ``SealedText | None`` the type cannot."""
_Number = Annotated[int, Field(ge=1, le=MAX_UNITS)]
_Range = Annotated[tuple[NonNegativeInt, NonNegativeInt], BeforeValidator(_array)]


_Local = Annotated[ULID, OpaqueIdSpec("local")]
_Handle = Annotated[str, Field(min_length=1, max_length=1024), OpaqueIdSpec("local")]


class _Frozen(StrictModel):
    model_config = ConfigDict(frozen=True)


_Ballots = Annotated[tuple[EffectAnswer, ...], BeforeValidator(_array), Field(max_length=8)]


class PartBindingV1(_Frozen):
    """Coordinates of one phrase in a translated head and in its sole citation."""

    bounds: _Range
    quote: QuoteSpanV1


class BasisV1(_Frozen):
    """Original judgments for this revision and effect, discarded with the live request."""

    context: _Ballots
    effect: _Ballots
    remainder: _Ballots
    # Primary same-fact, part, identity, unrelated and total slots. A side nomination
    # can locate a detail but contributes no vote.
    roles: Annotated[tuple[int, int, int, int, int], BeforeValidator(_array)]
    nominated: bool
    split: bool
    blocked: bool
    tied: bool
    majority: bool = Field(default=False, exclude_if=lambda value: not value)
    resolution: Literal["smaller", "whole"] | None = Field(
        default=None, exclude_if=lambda value: value is None)


class UnitV1(_Frozen):
    """One numbered change of one memory, closed once judged.

    Attributes:
        n: Its number. Rows that go together share it, each memory once.
        item: The memory and what happens to it; None for a ``sentence`` no memory stands for.
        now / after: The statement now (None for a row that is not readable now) and exactly
            what the person will still have (None when nothing of it stays).
        statement_digest: The statement the unit was built from. A revision that changes
            only keywords keeps it, so it does not make the unit stale.
        sources: The only bytes this unit may withhold.
        votes: What each vote called it.
        details: For a ``cut``, the byte ranges of ``now`` that tell the details it takes.
    """

    # Proposals can be larger than a record. Only the groups that fit are stored.
    n: Annotated[int, Field(ge=1)]
    item: ItemRef | None
    change: Change = WHOLE
    now: SealedText | None = Field(default=None, repr=False)
    after: SealedText | None = Field(default=None, repr=False)
    statement_digest: Annotated[HexDigest, OpaqueIdSpec("digest")]
    sources: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                       Field(exclude_if=_absent)] = ()
    votes: Annotated[tuple[EffectAnswer, ...], BeforeValidator(_array),
                     Field(max_length=8, exclude_if=_absent)] = ()
    followed_by: Annotated[ULID, OpaqueIdSpec("local")] | None = Field(
        default=None, exclude_if=_absent)
    details: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                       Field(max_length=16, exclude_if=_absent)] = ()
    bindings: Annotated[tuple[PartBindingV1, ...], BeforeValidator(_array),
                        Field(max_length=16, exclude_if=_absent)] = ()
    spelling: Annotated[HexDigest, OpaqueIdSpec("digest")] | None = Field(
        default=None, exclude_if=_absent)
    """The exact unrecorded spelling offered by itself, never a whole-memory grant."""
    basis: BasisV1 | None = Field(default=None, exclude_if=_absent)
    protected: bool = Field(default=False, exclude_if=lambda value: not value)
    """This change would take something that must stay, even after an answer."""
    remainder_unchecked: bool = Field(default=False, exclude_if=lambda value: not value)
    """The smaller change was agreed but its remainder could not be checked."""
    exact_sources: bool = Field(default=False, exclude_if=lambda value: not value)
    """Even for a whole memory, only the listed bytes may leave its current quote."""
    choosable: bool = Field(default=False, exclude_if=lambda value: not value)
    """A whole memory a refused detail alone would hold, freed only as a line the person picks:
    no vote alone carries it out (`allowed`)."""

    @model_validator(mode="after")
    def says_what_stays(self) -> Self:
        """The change, the item's part and the text left agree."""
        part = None if self.item is None else self.item.part
        if _PART_OF[self.change] != part:
            raise ValueError("A unit's change and its item's part agree")
        if (part == REWORD) != (self.after is not None):
            raise ValueError("Exactly a unit that leaves a text shows it")
        if self.item is None and not self.sources:
            raise ValueError("A sentence names its bytes")
        return self

    @property
    def row(self) -> str:
        """What its votes are keyed by beside its number: the memory, or the first place of a
        sentence."""
        if self.item is not None:
            return self.item.memory_id
        return f"{self.sources[0].evidence_id}:{self.sources[0].byte_start}"

    @property
    def asked(self) -> bool:
        """Use the settled majority only on a covered, independently judged effect."""
        if self.basis and self.basis.resolution:
            proof = self.basis
            if (self.protected or self.choosable or proof.blocked or not self.item
                    or len(proof.context) != 4 or proof.context.count(ASKED) != 2
                    or self.votes != proof.effect):
                return False
            if proof.resolution == WHOLE:
                return self.change == WHOLE and proof.context == self.votes
            return (self.change == CUT and proof.tied and len(self.details) == 1
                    and bool(self.sources) and ASKED in self.votes)
        if (self.basis is not None and self.basis.majority and not self.choosable
                and not self.protected
                and len(self.votes) == 4 and self.votes == self.basis.effect):
            return self.votes.count(ASKED) >= 3
        return bool(self.votes) and all(vote == ASKED for vote in self.votes)


class IssuedV1(_Frozen):
    """The digests that bind a plugin prepare to one settled reading. No client words."""

    request_key: ContentDigest
    turn_binding: ContentDigest
    prepare_binding: ContentDigest


class SaidV1(_Frozen):
    """Who said it, where and when. A message that is not the person's own makes no record.

    Attributes:
        speaker: A participant the client named, as it names them; None for the person.
        imported: The message came with an import, or was dated before the store's present.
        received_seq: The store's ``commit_seq`` at the read, set by the store: the request
            reaches what was received before it.
        told_at: The message's own date, when it has one.
        evidence: The session, Add and message position that store it; None until they do.
    """

    route: Route
    role: SaidRole
    speaker: ExternalId | None = Field(default=None, exclude_if=_absent)
    imported: bool = False
    received_seq: NonNegativeInt = 0
    told_at: int | None = None
    issued: IssuedV1 | None = Field(default=None, exclude_if=_absent)
    evidence: Annotated[tuple[ExternalId, ExternalId, NonNegativeInt], BeforeValidator(_array),
                        ] | None = None


class ParsedRequest(_Frozen):
    """Where the request parse read one request in the message: UTF-8 byte ranges, no text.
    ``limits`` is the parse's ``scope`` outside the asked words, ``selects`` the one inside
    them ("from December" of "all events from December"), ``told`` its ``replacement``.
    ``named`` is where the
    words that name the thing stand, without the command; empty when another message says
    them. ``whole``: it asks for a name, or for all of who or what the words name."""

    asked: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                     Field(max_length=MAX_RANGES)] = ()
    limits: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                      Field(max_length=MAX_RANGES)] = ()
    selects: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                       Field(max_length=MAX_RANGES)] = ()
    told: _Range | None = None
    named: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                     Field(max_length=MAX_RANGES)] = ()
    whole: bool = False
    # Other objects of the same reading, only needed when inferring a
    # missing limit before opening this request.
    siblings: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                        Field(max_length=MAX_RANGES, exclude=True)] = ()


class QuestionV1(_Frozen):
    """The question of a request.

    Attributes:
        ref: The handle a client answers with. It names no record and no state.
        turn: The turn that asked: its own resend never answers it.
        shown: Per displayed line, the numbers it stands for; an empty line takes nothing.
        protected: For a clarification with no numbered offer, the memories whose whole
            cannot go on the next turn alone. This grants no permission.
        waits_in_chat: Whether the next plain chat message may be read as its answer. False
            for a question a batch or an import came to: it is listed, never answered by a
            bare number.
        preview: It is a whole preview the person confirms or leaves (a direct statement, by ID,
            grouped): its confirmation takes all it shows, and no text answers it.
    """

    ref: _Handle
    turn: _Handle
    shown: Annotated[tuple[Annotated[tuple[_Number, ...], BeforeValidator(_array)], ...],
                     BeforeValidator(_array), Field(max_length=MAX_LINES)]
    protected: Annotated[tuple[_Local, ...], BeforeValidator(_array),
                         Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    asked_at: Timestamp
    expires_at: Timestamp
    waits_in_chat: bool
    preview: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def ends(self) -> Self:
        """A clarification offers no changes. All other questions offer at least one."""
        if self.protected and (self.shown or not self.waits_in_chat):
            raise ValueError("A clarification is an unnumbered question in chat")
        if self.expires_at <= self.asked_at or not (self.protected or any(self.shown)):
            raise ValueError("A question offers a change and ends")
        if self.preview and self.waits_in_chat:
            raise ValueError("A preview is confirmed, never answered in a chat")
        return self


class AnswerV1(_Frozen):
    """The one turn that answered.

    ``lines`` are the displayed lines it picked and ``numbers`` what they stand for; both are
    empty for "nothing". ``other``: the turn was no answer at all, so it is read as any other
    message. ``again``: it picked lines that exclude each other, so the same lines still wait,
    with the same end. ``evidence`` is where it is stored (session, Add, message position) and
    ``asked`` the byte ranges of it that tell what was taken: they belong to the request and
    go with it. Both outlive the end, as the request's own place does.
    """

    turn: _Handle
    words: SealedText | None = Field(default=None, repr=False)
    lines: Annotated[tuple[Annotated[int, Field(ge=1, le=MAX_LINES)], ...],
                     BeforeValidator(_array)] = ()
    numbers: Annotated[tuple[_Number, ...], BeforeValidator(_array)] = ()
    other: bool = Field(default=False, exclude_if=lambda value: not value)
    again: bool = Field(default=False, exclude_if=lambda value: not value)
    evidence: Annotated[tuple[ExternalId, ExternalId, NonNegativeInt], BeforeValidator(_array),
                        ] | None = Field(default=None, exclude_if=_absent)
    asked: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                     Field(max_length=MAX_RANGES, exclude_if=_absent)] = ()


class LeftV1(_Frozen):
    """One thing that still tells the fact after the forget, by id alone: a memory, or the
    message part a sentence stands in."""

    memory_id: _Local | None = Field(default=None, exclude_if=_absent)
    evidence_id: _Local | None = Field(default=None, exclude_if=_absent)
    tied: bool = Field(default=False, exclude_if=lambda value: not value)
    protected: bool = Field(default=False, exclude_if=lambda value: not value)

    @property
    def kind(self) -> Literal["tied", "protected", "readable"]:
        """Keep the reason available after the ballots and text have expired."""
        return "tied" if self.tied else "protected" if self.protected else "readable"

    @model_validator(mode="after")
    def names_one(self) -> Self:
        if (self.memory_id is None) == (self.evidence_id is None):
            raise ValueError("What is left is a memory or a message")
        return self


class ForgetRequestV1(_Frozen):
    """One request, from its reading to its end (the module's docstring has the states).

    Attributes:
        id: The keyed digest of the scope, the conversation, the turn and the request's place
            in it, so every resend and every second prepare finds the same record.
        principal_id: The authenticated person; the store's own name for an administration.
        session: The keyed digest of the conversation its question is shown in.
        turn: The keyed digest of the turn it was said in, also before the turn is stored.
        named / whole: As `ParsedRequest` has them: the words its tombstones go under.
        asked / limits / selects / told: Where the request stands in the message.
        command_ranges: The part of ``asked`` this request may mask. Absent on an older
            request, or when the two are equal. An empty tuple permits no command mask.
            These positions outlive the request for a tagged turn stored after its forget.
        command_offset: Where the complete read starts in its stored message, in bytes.
            Zero for a whole message, None if the read could not be placed uniquely.
        mentions: Rows that still tell the thing and are not taken: ids without any text, so an
            ended record keeps them and a resend names the same rows.
        taken: The numbers carried out.
        about: Once it ended, the memories its question offered or it took, by id (`about`): a
            later request of the conversation that takes one of them withholds these words too.
        reply: What the person was told when it was carried out. The same request sent again
            says the same.
        reply_sentences: The count of sentences in that reply, kept when the units go.
        left: What the steps after its forgets found still telling the fact, by ids
            (``service.forget_after``). Both outlive the end, so an answer and a resend never
            say more than the forget did, nor less.
        refused: Once it ended, the memories every vote called not asked for: no later step of
            this request takes one of them.
        runs: The Runs of its forgets. A tombstone names its Run, so a fact told again is
            measured from this request's reading, not from the moment the forget was written.
        changed: What its finished forgets changed for a reader, by ids; it outlives the end.
        unread: Places that may tell it and that no reading reached.
        unseen: Sentences no reading reached, by place: what of them can still be read after the
            write is counted with ``unread``.
        reshown: The list moved on since it was shown, and was shown once more.
    """

    schema_version: Literal[1] = 1
    id: Annotated[str, Field(min_length=1, max_length=128), OpaqueIdSpec("digest")]
    scope_id: Annotated[str, Field(min_length=1, max_length=256), OpaqueIdSpec("local")]
    principal_id: Annotated[str, Field(min_length=1, max_length=256), OpaqueIdSpec("local")]
    session: Annotated[str, Field(min_length=1, max_length=256), OpaqueIdSpec("digest")]
    turn: Annotated[str | None, Field(max_length=256, exclude_if=_absent),
                    OpaqueIdSpec("digest")] = None
    said: SaidV1
    origin: Origin
    admin_kind: AdminKind | None = Field(default=None, exclude_if=_absent)
    words: SealedText | None = Field(default=None, repr=False)
    asked: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                     Field(max_length=MAX_RANGES, exclude_if=_absent)] = ()
    command_ranges: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                              Field(max_length=MAX_RANGES)] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    command_offset: NonNegativeInt | None = Field(default=0, exclude_if=lambda value: value == 0)
    limits: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                      Field(max_length=MAX_RANGES, exclude_if=_absent)] = ()
    selects: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                       Field(max_length=MAX_RANGES, exclude_if=_absent)] = ()
    told: _Range | None = Field(default=None, exclude_if=_absent)
    named: Annotated[tuple[_Range, ...], BeforeValidator(_array),
                     Field(max_length=MAX_RANGES, exclude_if=_absent)] = ()
    whole: bool = Field(default=False, exclude_if=lambda value: not value)
    units: Annotated[tuple[UnitV1, ...], BeforeValidator(_array),
                     Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    sources: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                       Field(exclude_if=_absent)] = ()
    """Bytes an administration's list may withhold beside its units' (`admin_consent`)."""
    mentions: Annotated[tuple[ItemRef, ...], BeforeValidator(_array),
                        Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    question: QuestionV1 | None = Field(default=None, exclude_if=_absent)
    answer: AnswerV1 | None = Field(default=None, exclude_if=_absent)
    reshown: bool = Field(default=False, exclude_if=lambda value: not value)
    state: RecordState = READ
    taken: Annotated[tuple[_Number, ...], BeforeValidator(_array),
                     Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    forgotten: NonNegativeInt = 0
    about: Annotated[tuple[_Local, ...], BeforeValidator(_array),
                     Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    refused: Annotated[tuple[_Local, ...], BeforeValidator(_array),
                       Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    reply: Literal["forgotten", "partly"] | None = Field(default=None, exclude_if=_absent)
    reply_sentences: NonNegativeInt = Field(default=0, exclude_if=lambda value: not value)
    left: Annotated[tuple[LeftV1, ...], BeforeValidator(_array),
                    Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    runs: Annotated[tuple[Annotated[ULID, OpaqueIdSpec("local")], ...], BeforeValidator(_array),
                    Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    changed: ForgetChangedV1 | None = Field(default=None, exclude_if=_absent)
    receipt: Annotated[str, Field(max_length=256), OpaqueIdSpec("local")] | None = Field(
        default=None, exclude_if=_absent)
    unread: NonNegativeInt = Field(default=0, exclude_if=lambda value: not value)
    unseen: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                      Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    created_at: Timestamp
    updated_at: Timestamp
    expires_at: Timestamp | None = Field(default=None, exclude_if=_absent)
    """When it ends by itself; once ended, when it is deleted."""

    @model_validator(mode="after")
    def holds_together(self) -> Self:
        """Who asked is known, texts live exactly as long as the request, numbers exist."""
        person = self.origin == PERSON
        if person == (self.admin_kind is not None):
            raise ValueError("A person asks, or the store administers itself")
        if person != (self.said.role != ADMIN) or (
                self.said.role == ADMIN) != (self.said.route == ADMIN):
            raise ValueError("The role and the route say the same of who asked")
        if self.command_ranges is not None and (not person or any(
                not any(a <= start < end <= b for a, b in self.asked)
                for start, end in self.command_ranges)):
            raise ValueError("A command mask must lie inside the person's request")
        live = self.state in LIVE
        if live and person and self.words is None:
            raise ValueError("A person's request keeps the person's words")
        if not live and (self.words is not None or self.limits or self.selects
                         or self.named or self.whole
                         or self.told is not None or self.sources
                         or any(unit.now is not None or unit.after is not None or unit.votes
                                for unit in self.units)
                         or (self.answer is not None and self.answer.words is not None)):
            raise ValueError("An ended request keeps no text, vote or list")
        keys = [(unit.n, unit.row) for unit in self.units]
        if any(n > MAX_UNITS for n, _ in keys):
            raise ValueError("A stored number must fit in the request")
        if len(set(keys)) != len(keys):
            raise ValueError("A number changes one memory once")
        if self.state == OPEN and self.question is None:
            raise ValueError("An open request shows a question")
        if live and self.question is not None and self.question.protected:
            # When the reader could not locate the limit, only rows
            # explicitly held at the choice can carry it to the reply.
            held = {u.row for u in self.units if u.item and (self.limits or u.protected)}
            if self.said.route != "chat" or not set(self.question.protected) <= held:
                raise ValueError("A clarification preserves only memories in the limited request")
        if live and self.question is not None and not {
                n for line in self.question.shown for n in line} <= {n for n, _ in keys}:
            raise ValueError("A line stands for numbers of its record")
        return self

    def in_message(self, ranges: Sequence[_Range]) -> tuple[_Range, ...]:
        """Place request-relative ranges on the stored turn. Answers have their own turn."""
        base = self.command_offset
        return () if base is None else tuple((a + base, b + base) for a, b in ranges)

    @property
    def live(self) -> bool:
        return self.state in LIVE

    def waits(self, now: int) -> bool:
        """Whether the question can still be answered at ``now``."""
        return self.state == OPEN and self.question is not None and (
            now < self.question.expires_at) and (self.answer is None or self.answer.again)

    def of(self, number: int) -> tuple[UnitV1, ...]:
        """Every row of one number."""
        return tuple(unit for unit in self.units if unit.n == number)


class OpenQuestionV1(_Frozen):
    """Which request the open question of a conversation belongs to."""

    request: ContentDigest


_Add = Annotated[tuple[ExternalId, ExternalId], BeforeValidator(_array)]


class AdminFacts(_Frozen):
    """What an administration names. It proposes; the store keeps only what its rows prove for
    the kind (``store.forget_request.admin_consent``):

    - ``user``: the scope's consent is withdrawn, and the memory was learned before that;
    - ``conversation``: a memory with no readable group outside that conversation;
    - ``enforce``: a memory whose first version and every cited part are younger than the
      tombstone it restates, and bytes of the named Adds alone;
    - ``replay``: a memory that says a replayed tombstone's statement, or one from the
      named older Adds that says the exact statement the journal supplies (``seeded``);
    - ``value``: the active value mark belongs to the current assertion or its aligned quotes.
    """

    memory_ids: Annotated[tuple[_Local, ...], BeforeValidator(_array)] = ()
    spans: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array)] = ()
    conversation: Annotated[str | None, Field(max_length=256), OpaqueIdSpec("digest")] = None
    tombstone_ids: Annotated[tuple[_Local, ...], BeforeValidator(_array)] = ()
    adds: Annotated[tuple[_Add, ...], BeforeValidator(_array)] = ()
    """(session id, request id) of the Adds the act is bound to."""
    request: Annotated[str | None, Field(max_length=256), OpaqueIdSpec("local")] = None
    """The person's request an ``enforce`` carries on, where its words kept no tombstone because
    another request took what they asked for: what is younger than it counts as told since."""
    seeded: bool = False
    """A replay whose tombstone the journal supplies and this store does not hold yet."""
    seeded_digest: HexDigest | None = None
    """The replayed assertion's digest. An Add identity alone cannot name an assertion."""


class ConsentRefused(QuoteMemError):
    """No list can be made: the numbers are neither voted asked by every vote nor picked from a
    question that was shown. Nothing was written."""

    def __init__(self, message: str) -> None:
        super().__init__("consent_refused", message)


# Moves ---------------------------------------------------------------------------------------


def move(record: ForgetRequestV1, state: RecordState,
         **changes: object) -> ForgetRequestV1:
    """``record`` in ``state`` with ``changes``, all its rules checked again.

    Raises:
        QuoteMemError: ``operation_conflict`` for a move its state does not have.
    """
    if state not in _MOVES.get(record.state, ()):
        raise QuoteMemError("operation_conflict",
                            f"A forget request cannot go from {record.state} to {state}")
    return ForgetRequestV1.model_validate({
        **{name: getattr(record, name) for name in ForgetRequestV1.model_fields},
        **changes, "state": state})


def ended(record: ForgetRequestV1, state: RecordState, *, now: int,
          taken: Sequence[int] = (), receipt: str | None = None) -> ForgetRequestV1:
    """``record`` at its end: nothing it held of any text stays."""
    if state not in ENDS:
        raise QuoteMemError("operation_conflict", "A forget request does not end so")
    numbers = tuple(dict.fromkeys((*record.taken, *taken)))
    answer = record.answer
    return move(
        record, state, words=None, limits=(), selects=(), told=None, named=(), whole=False,
        units=(),
        sources=(), answer=None if answer is None else answer.model_copy(update={"words": None}),
        updated_at=now, taken=numbers, about=about(record, taken), refused=refused(record, numbers),
        forgotten=record.forgotten + counted(record, taken),
        receipt=receipt or record.receipt, expires_at=now + RECEIPT_TTL_MS)


def about(record: ForgetRequestV1, taken: Sequence[int] = ()) -> tuple[str, ...]:
    """The memories the request was about: those its question offered and those it took. A row
    the votes called not asked for is none."""
    offered = () if record.question is None else record.question.shown
    numbers = {*taken, *record.taken, *(n for line in offered for n in line)}
    return tuple(dict.fromkeys((*record.about, *(
        unit.item.memory_id for unit in record.units
        if unit.item is not None and unit.n in numbers))))


def rows_in_doubt(units: Iterable[UnitV1], gone: Set[str]) -> frozenset[str]:
    """The rows that may have been asked for and stay: every one some vote did not call
    "not asked", or that has no vote at all.

    The answer names them and does not say "forgotten". A row in ``gone`` had one of its
    changes carried out, so its other numbers are settled with it.
    """
    return frozenset(unit.row for unit in units if unit.row not in gone and (
        not unit.votes or any(vote != VOTE_NOT_ASKED for vote in unit.votes)))


def rows_refused(units: Iterable[UnitV1], gone: Set[str]) -> frozenset[str]:
    """The rows every vote called "not asked", whole and in every smaller change. They stay on
    purpose: no answer names them as something left, whatever words they share with what went.
    """
    voted = tuple(units)
    return frozenset(unit.row for unit in voted) - gone - rows_in_doubt(voted, gone)


def refused(record: ForgetRequestV1, taken: Collection[int]) -> tuple[str, ...]:
    """A memory stays refused only when no part was taken and every offered change was refused."""
    gone = {unit.row for unit in record.units if unit.n in taken}
    held = rows_refused(record.units, gone)
    return tuple(dict.fromkeys((*record.refused, *(
        unit.row for unit in record.units if unit.item is not None and unit.row in held))))


def counted(record: ForgetRequestV1, numbers: Collection[int]) -> int:
    """How many memories ``numbers`` take whole, beyond those already taken."""
    new = set(numbers) - set(record.taken)
    return len({unit.item.memory_id for unit in record.units
                if unit.n in new and unit.item is not None and unit.item.part == WHOLE})


def with_votes(record: ForgetRequestV1,
               votes: Mapping[tuple[int, str], Sequence[EffectAnswer]]) -> ForgetRequestV1:
    """The closed units with the answers each row got, by (number, `UnitV1.row`). A row whose
    vote failed gets none, so its number is never called asked."""
    known = {(unit.n, unit.row) for unit in record.units}
    if not votes.keys() <= known:
        raise QuoteMemError("operation_conflict", "A vote names a unit the request does not have")
    return move(record, JUDGED if record.state == READ else record.state, units=tuple(
        unit.model_copy(update={"votes": tuple(votes[unit.n, unit.row])})
        if (unit.n, unit.row) in votes else unit for unit in record.units))


def agreed(shown: Sequence[tuple[int, ...]]) -> frozenset[int]:
    """The numbers that go with every line that takes something: every vote asked for them, and
    they wait for the answer."""
    taking = [frozenset(line) for line in shown if line]
    return frozenset[int]().union(*taking[:1]).intersection(*taking)


def displayed(shown: Sequence[tuple[int, ...]]) -> tuple[tuple[int, ...], ...]:
    """What each line is about. What is agreed stands in the line that takes it alone, and the
    other lines show what they take besides."""
    clear = agreed(shown)
    return tuple(tuple(n for n in line if n not in clear) or line for line in shown)


def exclusive(record: ForgetRequestV1) -> bool:
    """Whether two shown lines change one memory: one answer then picks exactly one line."""
    lines = () if record.question is None else displayed(record.question.shown)
    memories = [{unit.row for n in line for unit in record.of(n)} for line in lines]
    return any(memories[i] & memories[j]
               for i in range(len(memories)) for j in range(i + 1, len(memories))) or (
        # One change or nothing: "all" of those says neither.
        sum(bool(line) for line in lines) == 1 and len(lines) > 1)


def confirmed(record: ForgetRequestV1, *, turn: str, now: int,
              until: int | None = None) -> ForgetRequestV1:
    """The person confirmed the preview: every number it showed, and nothing else. ``until``:
    when the request ends by itself, for a long series that runs in many forgets."""
    question = record.question
    if question is None or not question.preview or not record.waits(now):
        raise QuoteMemError("operation_conflict", "No preview waits for a confirmation")
    end = max(now + READ_TTL_MS, until or 0)
    return move(record, OPEN, updated_at=now, expires_at=end, answer=AnswerV1(
        turn=turn, lines=tuple(range(1, len(question.shown) + 1)),
        numbers=tuple(dict.fromkeys(n for line in question.shown for n in line))))


def answered(record: ForgetRequestV1, text: str, *, turn: str,
             words: str, now: int) -> ForgetRequestV1:
    """Read one turn against the shown lines. It can only pick from them.

    Picking lines that exclude each other keeps them waiting, with the same end. Picking
    nothing ends the request as ``kept``. Other words take the one chance to answer too: no
    line waits any more, and the core may still ask the votes about them before it ends the
    request. ``words`` is ``text`` sealed.
    """
    question = record.question
    if question is None or question.preview or not record.waits(now):
        raise QuoteMemError("operation_conflict", "No question waits for an answer")
    picked = parse_choice(text, len(question.shown))
    lines = picked or ()
    if lines and len(lines) == len(question.shown) and not exclusive(record):
        # "All" of a list that also offers to change nothing means all that is offered.
        lines = tuple(n for n in lines if question.shown[n - 1]) if len(lines) > 1 else lines
    if lines and (exclusive(record) and (
            len(lines) != 1 or sum(c.isdecimal() for c in text) != 1)
            or len(lines) > 1 and not all(question.shown[n - 1] for n in lines)):
        return move(record, OPEN, updated_at=now,
                    answer=AnswerV1(turn=turn, words=words, again=True))
    numbers = tuple(dict.fromkeys(n for line in lines for n in question.shown[line - 1]))
    answer = AnswerV1(turn=turn, words=words, lines=lines, numbers=numbers, other=picked is None)
    if picked is not None and not numbers:
        return ended(record.model_copy(update={"answer": answer}), KEPT, now=now)
    # The question was answered in time; what it allows may wait for the store's turn.
    return move(record, OPEN, answer=answer, updated_at=now, expires_at=now + READ_TTL_MS)


# What a list may hold ------------------------------------------------------------------------


def allowed(record: ForgetRequestV1,
            numbers: Sequence[int]) -> tuple[ConsentOrigin, tuple[UnitV1, ...]]:
    """The units of ``numbers`` a forget may carry out, and what allows them.

    An administration's record allows the units the store computed. Else the person picked
    every one of the numbers from the shown question, or every vote called every row of every
    one of them asked. A choosable unit needs an answer selecting that number.
    Nothing else allows anything, and no number is allowed in part.

    Raises:
        ConsentRefused: One of the numbers is not allowed, or there is none.
    """
    wanted = tuple(dict.fromkeys(numbers))
    units = tuple(unit for n in wanted for unit in record.of(n))
    if not record.live or not wanted or {unit.n for unit in units} != set(wanted):
        raise ConsentRefused("The request has ended or has no such number")
    if any(unit.protected for unit in units):
        raise ConsentRefused("The change would take words the request keeps")
    if record.origin == ADMIN:
        return ADMIN, units
    if record.answer is not None and set(wanted) <= set(record.answer.numbers):
        return BY_ANSWER, units
    if all(unit.asked and not unit.choosable for unit in units):
        return BY_VOTES, units
    raise ConsentRefused("Not every vote called this asked, and nobody picked it")
