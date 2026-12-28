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

A request that ends while an earlier message of the user still waits to be read
(``store.set_aside``) leaves a copy in ``read`` (`AwaitedV1`), which is carried out on what that
message tells once it is read. Its words stay sealed until then.

`allowed` says which units a list may hold. It is the only rule for that, and
``store/forget_request.py`` is the only module that turns its answer into a ``ConsentV1`` and
the only one that writes a record. Texts are stored sealed (`SealedText`). This module is pure.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Self, cast

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetRemainV1, TopicSearchV1
from quotemem.core.forget import Stop as Stop
from quotemem.core.forget_choice import parse_choice
from quotemem.core.forget_consent import (
    PART_REWORD,
    PART_VERSIONS,
    PART_WHOLE,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    AdminKind,
    ConsentOrigin,
    ConsentV1,
    EffectAnswer,
    ItemPart,
    ItemRef,
)
from quotemem.core.forget_receipts import ForgetChangedV1, StayV1
from quotemem.core.identity import ULID
from quotemem.core.statement import HexDigest
from quotemem.core.technical_types import ContentDigest, ExternalId, NonNegativeInt, Timestamp
from quotemem.decide.policy import contested, even, full, one_mind, unread, verdict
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
NOTHING_MATCHED: Final = "nothing_matched"
REFUSED: Final = "refused"
HELD: Final = "held"
UNDECIDED: Final = "undecided"
UNFINISHED: Final = "unfinished"
UNCHECKED: Final = "unchecked"
UNCLEAR: Final = "unclear"
DECLINED: Final = "declined"
_STOPS: Final[tuple[Stop, ...]] = (
    UNFINISHED, HELD, UNDECIDED, NOTHING_MATCHED, REFUSED, UNCLEAR, DECLINED, EXPIRED)
"""Of several reasons the first one here is told."""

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
_Number = Annotated[int, Field(ge=1)]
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
    ruled: bool = Field(default=False, exclude_if=lambda value: not value)
    """A rule keeps what the readers did not refuse: the votes of the unit are the rule's."""
    apart: bool = Field(default=False, exclude_if=lambda value: not value)
    """The memory tells nothing of the one fact asked for (``Proposal.apart``)."""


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

    n: _Number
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
    """A whole memory that only a refused detail holds, or no clause of whose quotes the votes
    called asked: a line the person picks. No vote carries it out (`allowed`)."""
    goes_with: Annotated[ULID, OpaqueIdSpec("local")] | None = Field(
        default=None, exclude_if=_absent)
    """The memory of the same number that alone tells of what this one only names
    (`units.named_along`). The votes on that one decide about both."""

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
                    or not contested(proof.context)
                    or self.votes != proof.effect):
                return False
            if proof.resolution == WHOLE:
                return self.change == WHOLE and proof.context == self.votes
            return (self.change == CUT and len(self.details) == 1 and bool(self.sources)
                    and (proof.tied and ASKED in self.votes or verdict(self.votes) == ASKED))
        if (self.basis is not None and self.basis.majority and not self.choosable
                and not self.protected
                and full(self.votes) and self.votes == self.basis.effect):
            return verdict(self.votes) == ASKED
        return one_mind(self.votes, ASKED)

    @property
    def refused(self) -> bool:
        """Whether its readers refused it. What a rule keeps in their place, they did not."""
        return verdict(self.votes) == VOTE_NOT_ASKED and not (self.basis and self.basis.ruled)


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
    # Where the message asks for the same once more: the command may mask these too.
    again: Annotated[tuple[_Range, ...], BeforeValidator(_array),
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
                         Field(exclude_if=_absent)] = ()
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
    empty for "nothing". ``other``: the turn says something in words, so it is read as any
    other message as well. ``again``: it does not say for sure which lines it picks, so the
    same lines still wait, with the same end. ``evidence`` is where it is stored (session, Add,
    message position) and ``asked`` the byte ranges of it that tell what was taken: they belong
    to the request and go with it. Both outlive the end, as the request's own place does.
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

    @property
    def unread(self) -> bool:
        """Whether words still wait for their readers."""
        return self.other and not (self.numbers or self.again)


class LeftV1(_Frozen):
    """One place a reply names, by id alone: a memory, or the message part a sentence stands
    in, with the sentence's bytes where they are known."""

    memory_id: _Local | None = Field(default=None, exclude_if=_absent)
    evidence_id: _Local | None = Field(default=None, exclude_if=_absent)
    byte_start: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)
    byte_end: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)
    tied: bool = Field(default=False, exclude_if=lambda value: not value)
    protected: bool = Field(default=False, exclude_if=lambda value: not value)
    unread: bool = Field(default=False, exclude_if=lambda value: not value)
    """No completed vote said whether it tells what was asked."""
    lost: bool = Field(default=False, exclude_if=lambda value: not value)
    """It went although nobody asked: no open place, and no complete request either."""
    own_day: bool = Field(default=False, exclude_if=lambda value: not value)
    """It only gives the day of what went as the day of another fact, and no vote read it: for
    the account that decides it, never stored."""

    @property
    def kind(self) -> Literal["bundled", "tied", "protected", "unchecked", "readable"]:
        """Keep the reason available after the ballots and text have expired."""
        if self.lost:
            return "bundled"
        return "tied" if self.tied else "protected" if self.protected else (
            UNCHECKED if self.unread else "readable")

    @property
    def remain(self) -> ForgetRemainV1:
        """The place as a receipt names it."""
        return ForgetRemainV1(surface="evidence" if self.memory_id is None else "memory_head",
                              row_ref=self.memory_id or self.evidence_id or "", kind=self.kind)

    @property
    def span(self) -> QuoteSpanV1 | None:
        """The bytes of the sentence, for a place in a message that knows them."""
        if self.evidence_id is None or self.byte_start is None or self.byte_end is None:
            return None
        return QuoteSpanV1(evidence_id=self.evidence_id, byte_start=self.byte_start,
                           byte_end=self.byte_end)

    @model_validator(mode="after")
    def names_one(self) -> Self:
        if (self.memory_id is None) == (self.evidence_id is None):
            raise ValueError("What is left is a memory or a message")
        if (self.byte_start is None) != (self.byte_end is None) or (
                self.byte_start is not None and self.evidence_id is None):
            raise ValueError("Only a message has a range, with both of its ends")
        return self


class SupportedV1(_Frozen):
    """Words of the citations of a memory that stays in which most readers found all it says.
    A cut that leaves these words leaves the memory told."""

    memory_id: _Local
    statement_digest: Annotated[HexDigest, OpaqueIdSpec("digest")]
    """What it said then."""
    spans: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array), Field(min_length=1)]


def left_span(span: QuoteSpanV1, *, tied: bool = False, unread: bool = False) -> LeftV1:
    """One sentence of a message as a place."""
    return LeftV1(evidence_id=span.evidence_id, byte_start=span.byte_start,
                  byte_end=span.byte_end, tied=tied, unread=unread)


@dataclass(frozen=True, slots=True)
class LeftOpen:
    """What the checks of one request left open.

    Attributes:
        left: Places that may tell what was asked, each with why it is open.
        stop: Why a check gave no answer about a place: it did not run, or an asked thing is
            nowhere.
        given: The places among ``left`` that give the very words asked for, or taken elsewhere:
            a refusal of the memory or the sentence they stand in does not settle them.
        ruled_out: The places among ``left`` whose every word the votes refused, and the
            memories that only say what somebody the request is about is called.
        stays: Words that were asked for and stay, each with a memory that needs them.
    """

    left: tuple[LeftV1, ...] = ()
    stop: Stop | None = None
    given: tuple[LeftV1, ...] = ()
    ruled_out: tuple[LeftV1, ...] = ()
    stays: tuple[StayV1, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.left or self.stop or self.stays)

    @classmethod
    def unread(cls, memories: Iterable[str] = (), spans: Iterable[QuoteSpanV1] = ()) -> LeftOpen:
        """Places no completed vote read."""
        return cls((*(LeftV1(memory_id=key, unread=True) for key in dict.fromkeys(memories)),
                    *(left_span(span, unread=True) for span in dict.fromkeys(spans))))

    @classmethod
    def voted(cls, votes: Sequence[EffectAnswer], memory_id: str | None,
              spans: Iterable[QuoteSpanV1] = ()) -> LeftOpen:
        """A place that stays readable although its readings did not clear it. Without enough of
        them its check gave no answer."""
        stop = UNFINISHED if unread(votes) else None
        if memory_id is not None:
            return cls((LeftV1(memory_id=memory_id, tied=even(votes), unread=unread(votes)),), stop)
        return cls(tuple(left_span(span, tied=even(votes), unread=unread(votes))
                         for span in spans), stop)

    @classmethod
    def of(cls, units: Iterable[UnitV1], *, unread: bool) -> LeftOpen:
        """The places of ``units``: a memory, or the sentences no memory stands for."""
        found = [place for unit in units for place in (
            (LeftV1(memory_id=unit.item.memory_id, unread=unread),) if unit.item is not None
            else (left_span(span, unread=unread) for span in unit.sources))]
        return cls(tuple(dict.fromkeys(found)))

    def joined(self, *others: LeftOpen) -> LeftOpen:
        """These and what ``others`` left open."""
        every = (self, *others)
        stops = {part.stop for part in every}
        return LeftOpen(
            tuple(dict.fromkeys(place for part in every for place in part.left)),
            next((stop for stop in _STOPS if stop in stops), None),
            tuple(dict.fromkeys(place for part in every for place in part.given)),
            tuple(dict.fromkeys(place for part in every for place in part.ruled_out)),
            tuple(dict.fromkeys(stay for part in every for stay in part.stays)))


NOTHING_OPEN: Final = LeftOpen()


class TopicProgressV1(_Frozen):
    """How far the search of a request got, and what the same request need not read again."""

    key: ContentDigest | None = None
    """The words of the request: the same ones go on where the last search stopped."""
    revisions: Annotated[tuple[_Local, ...], BeforeValidator(_array)] = ()
    """What readers were shown and no vote or question was about."""
    sentences: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                         Field(exclude_if=_absent)] = ()
    """The sentences they were shown and did not name, where a search left some."""
    search: TopicSearchV1 | None = None
    unplaced: bool = Field(default=False, exclude_if=lambda value: not value)
    """Some words of the request could not be linked to a decision."""


def searched(topic: TopicProgressV1 | None,
             *beside: TopicSearchV1 | None) -> TopicProgressV1 | None:
    """``topic`` with what the reply gives of its search and of those ``beside`` it."""
    told = TopicSearchV1.told((topic.search if topic else None, *beside))
    return topic if told is None else (topic or TopicProgressV1()).model_copy(
        update={"search": told})


@dataclass(frozen=True, slots=True)
class Unread:
    """What the readers of a request left: the sentences that may tell it, and how far they got
    among the others."""

    places: tuple[QuoteSpanV1, ...] = ()
    search: TopicSearchV1 | None = None

    def after(self, read: Set[QuoteSpanV1], left: Set[QuoteSpanV1]) -> Unread:
        """The same once a later check got an answer about ``read`` and none about ``left``,
        which the reply names. It counts every sentence once."""
        search = self.search
        if search is not None:
            rest = search.remaining - len((read | left) - set(self.places))
            search = search.model_copy(update={
                "checked": search.checked + len(read), "remaining": rest}) if rest > 0 else None
        return Unread(tuple(span for span in self.places if span not in read), search)


class AwaitedV1(_Frozen):
    """The messages a request waits for: it came after them, and nobody has read them yet
    (``store.set_aside``)."""

    add: ContentDigest
    """The receipt key of their Add (``store.add_outcome.request_key``)."""
    read_by: Annotated[ULID, OpaqueIdSpec("local")] | None = None
    """The last owner that read some of them, if the request was carried out on what it learned."""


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
        reply_messages: The count of the messages they are in.
        replies_only: Only the request or replies to it changed.
        left: Places that may still tell the fact, by ids: what the votes left open, then what
            can still be read of it after the write. Both outlive the end, so an answer and a
            resend never say more than the forget did, nor less.
        kept: Places that show what was asked and that the votes refused or the person did not
            pick, by ids: they are named, and the request is complete without them.
        refused: Once it ended, the memories every vote called not asked for: no later step of
            this request takes one of them.
        runs: The Runs of its forgets. A tombstone names its Run, so a fact told again is
            measured from this request's reading, not from the moment the forget was written.
        changed: What its finished forgets changed for a reader, by ids; it outlives the end.
        stop: Why a check gave no answer, or why nothing went.
        checking: The check of the whole store gave no answer; a later sweep checks again.
        unread: How many places are open beyond the ones ``left`` and ``unseen`` have room for.
        unseen: Sentences no reading reached, by place.
        stays: Words the list asks for and leaves, each with a memory that needs them. What the
            store itself left when it carried the list out is in ``changed``.
        reshown: The question replaced a previous offer. Only its own lines can be picked.
        awaited: A request that ended and is carried out once more when these messages are read.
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
                     Field(exclude_if=_absent)] = ()
    sources: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                       Field(exclude_if=_absent)] = ()
    """Bytes an administration's list may withhold beside its units' (`admin_consent`)."""
    mentions: Annotated[tuple[ItemRef, ...], BeforeValidator(_array),
                        Field(exclude_if=_absent)] = ()
    question: QuestionV1 | None = Field(default=None, exclude_if=_absent)
    answer: AnswerV1 | None = Field(default=None, exclude_if=_absent)
    reshown: bool = Field(default=False, exclude_if=lambda value: not value)
    awaited: AwaitedV1 | None = Field(default=None, exclude_if=_absent)
    state: RecordState = READ
    taken: Annotated[tuple[_Number, ...], BeforeValidator(_array),
                     Field(exclude_if=_absent)] = ()
    forgotten: NonNegativeInt = 0
    about: Annotated[tuple[_Local, ...], BeforeValidator(_array),
                     Field(exclude_if=_absent)] = ()
    refused: Annotated[tuple[_Local, ...], BeforeValidator(_array),
                       Field(exclude_if=_absent)] = ()
    reply: Literal["forgotten", "partly"] | None = Field(default=None, exclude_if=_absent)
    topic: TopicProgressV1 | None = Field(default=None, exclude_if=_absent)
    reply_sentences: NonNegativeInt = Field(default=0, exclude_if=lambda value: not value)
    reply_messages: NonNegativeInt = Field(default=0, exclude_if=lambda value: not value)
    replies_only: bool = Field(default=False, exclude_if=lambda value: not value)
    left: Annotated[tuple[LeftV1, ...], BeforeValidator(_array),
                    Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    kept: Annotated[tuple[LeftV1, ...], BeforeValidator(_array),
                    Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    runs: Annotated[tuple[Annotated[ULID, OpaqueIdSpec("local")], ...], BeforeValidator(_array),
                    Field(exclude_if=_absent)] = ()
    changed: ForgetChangedV1 | None = Field(default=None, exclude_if=_absent)
    receipt: Annotated[str, Field(max_length=256), OpaqueIdSpec("local")] | None = Field(
        default=None, exclude_if=_absent)
    stop: Stop | None = Field(default=None, exclude_if=_absent)
    checking: bool = Field(default=False, exclude_if=lambda value: not value)
    unread: NonNegativeInt = Field(default=0, exclude_if=lambda value: not value)
    unseen: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array),
                      Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    supported: Annotated[tuple[SupportedV1, ...], BeforeValidator(_array),
                         Field(exclude_if=_absent)] = ()
    stays: Annotated[tuple[StayV1, ...], BeforeValidator(_array),
                     Field(max_length=MAX_UNITS, exclude_if=_absent)] = ()
    created_at: Timestamp
    updated_at: Timestamp
    expires_at: Timestamp | None = Field(default=None, exclude_if=_absent)
    """When it ends by itself; once ended, when it is deleted."""
    timed_out: bool = Field(default=False, exclude_if=lambda value: not value)
    """The sweep ended the reading. An explicit end can come just as late."""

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

    @property
    def standing(self) -> bool:
        """Whether it only waits for messages to be read (`awaited`) and nobody carries it out
        now."""
        return self.state == READ and self.awaited is not None

    @property
    def lapsed(self) -> bool:
        """Only an interrupted reading can start again. Release precedes the reply."""
        return (self.timed_out and self.state == EXPIRED and self.origin == PERSON
                and self.question is None and self.answer is None and self.awaited is None
                and self.changed is None and not self.taken and self.receipt is None
                and self.reply is None)

    def waits(self, now: int) -> bool:
        """Whether the question can still be answered at ``now``.

        Words that no reader told yet hold it in a chat alone, where their stored Add is read
        until a model answers. Nothing else is read again by itself: there the next message counts.
        """
        answer = self.answer
        return self.state == OPEN and self.question is not None and (
            now < self.question.expires_at) and (
                answer is None or answer.again or answer.unread and self.said.route != "chat")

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
    - ``conversation``: a memory with no readable group outside that conversation, or outside
      the named message parts;
    - ``enforce``: a memory whose first version and every cited part are younger than the
      tombstone it restates, and bytes of the named Adds alone;
    - ``replay``: a memory that says a replayed tombstone's statement, or one from the
      named older Adds that says the exact statement the journal supplies (``seeded``);
    - ``value``: the active value mark belongs to the current assertion or its aligned quotes.
    """

    memory_ids: Annotated[tuple[_Local, ...], BeforeValidator(_array)] = ()
    spans: Annotated[tuple[QuoteSpanV1, ...], BeforeValidator(_array)] = ()
    conversation: Annotated[str | None, Field(max_length=256), OpaqueIdSpec("digest")] = None
    message_parts: tuple[tuple[_Local, str], ...] = ()
    """Evidence ids and their conversation handles in a confirmed message selection."""
    principal_id: Annotated[
        str, Field(min_length=1, max_length=256), OpaqueIdSpec("local")] | None = None
    """The person confirming a deletion that can also resolve their held requests."""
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


type Lists = Callable[[AdminKind, AdminFacts], ConsentV1]
"""Makes the lists of one act of an administration (``store.forget_request.administering``)."""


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


def going(record: ForgetRequestV1) -> None:
    """Raises:
        QuoteMemError: ``intent_expired`` for a request whose time ended while a run still read
            it. The run is tried again, and it is read anew.
    """
    if record.lapsed:
        raise QuoteMemError("intent_expired", "The forget request is read again")


def ended(record: ForgetRequestV1, state: RecordState, *, now: int,
          taken: Sequence[int] = (), receipt: str | None = None,
          timed_out: bool = False) -> ForgetRequestV1:
    """``record`` at its end: nothing it held of any text stays."""
    if state not in ENDS:
        raise QuoteMemError("operation_conflict", "A forget request does not end so")
    numbers = tuple(dict.fromkeys((*record.taken, *taken)))
    answer = record.answer
    return move(
        record, state, words=None, limits=(), selects=(), told=None, named=(), whole=False,
        units=(), supported=(), sources=(), timed_out=timed_out,
        answer=None if answer is None else answer.model_copy(update={"words": None}),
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


def rows_refused(units: Iterable[UnitV1], gone: Set[str]) -> frozenset[str]:
    """The rows a majority called "not asked", whole and in every smaller change. They stay on
    purpose: no answer names them as something left, whatever words they share with what went.
    """
    voted = tuple(units)
    open_ = {unit.row for unit in voted if verdict(unit.votes) != VOTE_NOT_ASKED}
    return frozenset(unit.row for unit in voted) - gone - open_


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


def asked_about(units: Iterable[UnitV1]) -> tuple[UnitV1, ...]:
    """The units the votes and the answers are about. Each other one goes with one of them."""
    return tuple(unit for unit in units if unit.goes_with is None)


def displayed(shown: Sequence[tuple[int, ...]]) -> tuple[tuple[int, ...], ...]:
    """What each line is about: what a line takes that another one takes alone stands there."""
    return tuple(tuple(n for n in line if not any(
        n in other and set(other) < set(line) for other in shown)) or line for line in shown)


def exclusive(record: ForgetRequestV1, picked: Collection[int] = ()) -> bool:
    """Whether two of the shown lines change one memory; with ``picked``, two of those."""
    shown = () if record.question is None else displayed(record.question.shown)
    lines = [line for n, line in enumerate(shown, 1) if not picked or n in picked]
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

    Lines about different memories go together. Picking lines that exclude each other keeps
    them waiting, with the same end. After an answer that picks nothing no line waits, and the
    core ends the request. Other words are the core's to read (`named`). ``words`` is ``text``
    sealed.
    """
    question = record.question
    if question is None or question.preview or not record.waits(now):
        raise QuoteMemError("operation_conflict", "No question waits for an answer")
    picked = parse_choice(text, len(question.shown))
    lines, alternatives = picked or (), exclusive(record)
    if lines and len(lines) == len(question.shown) and not alternatives:
        # "All" of a list that also offers to change nothing means all that is offered.
        lines = tuple(n for n in lines if question.shown[n - 1]) if len(lines) > 1 else lines
    answer = AnswerV1(turn=turn, words=words, other=picked is None)
    # Where lines exclude each other, "all" and "two" do not say which: each needs its digit.
    if lines and (alternatives and (
            exclusive(record, lines) or sum(c.isdecimal() for c in text) != len(lines))
            or len(lines) > 1 and not all(question.shown[n - 1] for n in lines)):
        return _again(record, question, answer, now)
    # The question was answered in time; what it allows may wait for the store's turn.
    return _picks(record, question, answer, lines, now)


def named(record: ForgetRequestV1, lines: Sequence[int], *, now: int) -> ForgetRequestV1:
    """The lines an answer in words names, as its readers found them: it takes what their
    numbers take. Where it names none for sure, or lines that exclude each other, the lines
    wait again."""
    question, answer = record.question, record.answer
    if question is None or answer is None or not answer.other or record.state != OPEN:
        raise QuoteMemError("operation_conflict", "No answer in words waits to be read")
    if not lines or exclusive(record, lines):
        return _again(record, question, answer, now)
    return _picks(record, question, answer, tuple(lines), now)


def _again(record: ForgetRequestV1, question: QuestionV1, answer: AnswerV1,
           now: int) -> ForgetRequestV1:
    return move(record, OPEN, updated_at=now, expires_at=question.expires_at,
                answer=answer.model_copy(update={"again": True}))


def _picks(record: ForgetRequestV1, question: QuestionV1, answer: AnswerV1,
           lines: tuple[int, ...], now: int) -> ForgetRequestV1:
    return move(record, OPEN, updated_at=now, expires_at=now + READ_TTL_MS,
                answer=answer.model_copy(update={"lines": lines, "numbers": tuple(dict.fromkeys(
                    n for line in lines for n in question.shown[line - 1]))}))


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
    if all(unit.asked and not unit.choosable for unit in asked_about(units)):
        return BY_VOTES, units
    raise ConsentRefused("Not every vote called this asked, and nobody picked it")
