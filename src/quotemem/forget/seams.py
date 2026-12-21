"""The typed seams between the lanes of the forget core (design: ``PLAN.md`` section 7).

Each protocol is what one lane gives the others. A lane builds against the in-memory fakes
of the test support (``forget_seams``) until the real side lands. A lane may add to a seam; a
change to one is posted by the owner lane before it is made.

- `Judge`: lane ``votes`` (``forget.effect.judge``).
- `Reach`: lane ``reads`` (``service.forget_reach.shadow_candidates``).
- `Owner`: lane ``owner`` (``store.forget_run.ForgetOwner``).
- `Records`: lane ``record`` (``store.forget_request``).
- `Guard`: lane ``guard`` (``store.consent.check`` over ``store.readable_effect``'s
  `EntryDiff`, re-exported here).
- `Core`: lane ``plans`` (``service.forget_core.ForgetCore``), which routes call.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping, Sequence, Set
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_consent import AdminKind, ConsentV1, ItemRef
from quotemem.core.forget_receipts import ForgetChangedV1, sentence_count
from quotemem.core.technical_types import ReadKind
from quotemem.forget.request_record import (
    AdminFacts,
    EffectAnswer,
    ForgetRequestV1,
    LeftV1,
    ParsedRequest,
    QuestionV1,
    RecordState,
    SaidV1,
    UnitV1,
)
from quotemem.forget.units import CandidateRow, Footprint, Offer
from quotemem.store.readable_effect import EntryDiff, EntryKind

if TYPE_CHECKING:
    from quotemem.core.forget_state import ForgetRewordV1, ForgetSeedV1
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.core.query import ScopeV1
    from quotemem.decide.typed_call import Bind, Send
    from quotemem.forget.effect import Effect
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_after import Followed

type ReplyState = Literal["forgotten", "partly", "asked", "left", "nothing", "failed"]


class Judge(Protocol):
    """Every vote's answer for every offered row, in pages; ``()`` for a row whose page
    failed. The prompt and its bytes are ``forget-effect-v1``'s."""

    def __call__(
        self, message: str, effects: Sequence[Effect], *, send: Send, bind: Bind,
        question: str | None = None, original: str | None = None,
    ) -> Mapping[str, tuple[EffectAnswer, ...]]: ...


class Reach(Protocol):
    """The memories the old word shadow would have hidden, as data: memory id to why."""

    def __call__(
        self, rows: Sequence[CandidateRow], statements: Sequence[str], gone: Set[str],
        reworded: Mapping[str, str],
    ) -> dict[str, str]: ...


class Owner(Protocol):
    """The store's forget owner, as the core uses it."""

    def footprint(
        self, scope: ScopeV1, target: ItemRef, *, rewording: ForgetRewordV1 | None = None,
        sources: Sequence[QuoteSpanV1] = (),
    ) -> Footprint:
        """The dry plan for one target: what it would delete, rewrite and withhold. Writes
        nothing and takes no vote."""
        ...

    def carry_out(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, consent: ConsentV1,
        rewordings: Sequence[ForgetRewordV1] = (), seed: ForgetSeedV1 | None = None,
        enforces: int | None = None, naming: ForgetSeedV1 | None = None,
        requests: Sequence[ContentBindingDigest] = (),
        bundles: Mapping[str, ForgetSeedV1] | None = None,
    ) -> Carried:
        """Admit and run the forgets of one consent, each bound to it: one forget per whole
        item, then one forget of the sources under ``seed`` when bytes are left to withhold or
        a rewording is left to write. A forget whose plan is larger than the list is refused
        before any write and reported in ``refused``; the others still run. ``enforces`` is
        the admission time of the forget an administrator's act enforces."""
        ...

    def withhold_changes(self, scope: ScopeV1, record: ForgetRequestV1,
                         numbers: Sequence[int]) -> AbstractContextManager[None]: ...

    def erasure_turn(self, scope: ScopeV1, *,
                     patient: bool = False) -> AbstractContextManager[None]:
        """Hold the scope's erasure turn for a whole operation: nothing else erases the scope
        meanwhile. A ``patient`` caller waits for it within its request's time."""
        ...


class Records(Protocol):
    """``store.forget_request``, as the core uses it (the module's functions, bound to one
    Writer)."""

    def open_request(self, scope: ScopeV1, said: SaidV1, words: str, parse: ParsedRequest, *,
                     principal: str, session: str, turn: str) -> str: ...
    def load(self, scope: ScopeV1, record_id: str) -> ForgetRequestV1 | None: ...
    def open_question(self, scope: ScopeV1, session: str, *, chat: bool,
                      turn: str | None = None) -> ForgetRequestV1 | None: ...
    def link(self, scope: ScopeV1, turn: str, evidence: tuple[str, str, int]) -> None: ...
    def link_turns(self, scope: ScopeV1, turns: Mapping[str, tuple[str, str, int]],
                   ) -> tuple[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]], ...]: ...
    def close_units(self, scope: ScopeV1, record_id: str, units: Sequence[UnitV1],
                    mentions: Sequence[ItemRef], unread: int = 0,
                    unseen: Sequence[QuoteSpanV1] = ()) -> None: ...
    def record_votes(self, scope: ScopeV1, record_id: str,
                     votes: Mapping[tuple[int, str], Sequence[EffectAnswer]], *,
                     unread_told: bool = False) -> None: ...
    def ask_told(self, scope: ScopeV1, record_id: str) -> None: ...
    def ask(self, scope: ScopeV1, record_id: str, question: QuestionV1) -> None: ...
    def answer(self, scope: ScopeV1, record_id: str, turn: str,
               text: str) -> tuple[int, ...] | None: ...
    def place_answer(self, scope: ScopeV1, record_id: str,
                     evidence: tuple[str, str, int] | None,
                     ranges: Sequence[tuple[int, int]]) -> None: ...
    def keep_reply(self, scope: ScopeV1, record_id: str, reply: Literal["forgotten", "partly"],
                   left: Sequence[LeftV1], *, sentences: int) -> None: ...
    def consent(self, scope: ScopeV1, record_id: str, numbers: Sequence[int]) -> ConsentV1: ...
    def admin_consent(self, scope: ScopeV1, kind: AdminKind,
                      facts: AdminFacts) -> ConsentV1: ...
    def end(self, scope: ScopeV1, record_id: str, state: RecordState,
            taken: Sequence[int], receipt: str | None) -> None: ...


class Guard(Protocol):
    """Refuse a forget commit that changes a readable entry its consent does not name."""

    def __call__(
        self, diffs: Sequence[EntryDiff], consent: ConsentV1,
        cited: Iterable[QuoteSpanV1] = (),
    ) -> None:
        """``store.consent.check``. Raises ``consent_exceeded`` (ids only) on a change
        outside the list, on a reworded item whose new digest is not the consented one, and
        on any entry that newly appears other than a reworded item's new head. ``cited`` is
        the quotes of the whole items' versions: bytes the forget may
        withhold besides the consent's sources."""
        ...


@dataclass(frozen=True, slots=True)
class Carried:
    """What one consent's forgets did, by committed rows."""

    done: tuple[ItemRef, ...] = ()
    refused: tuple[tuple[ItemRef, str], ...] = ()
    """Items not carried out, each with its reason code; storage is unchanged for them."""
    receipts: tuple[str, ...] = ()
    withheld: tuple[QuoteSpanV1, ...] = ()
    complete: bool = True
    """False when a forget ended ``incomplete``: its final scan found something left."""
    changed: ForgetChangedV1 = field(default_factory=ForgetChangedV1)
    """What the finished forgets of the consent's request changed for a reader, from their
    receipts; also when this call found everything done already."""


@dataclass(frozen=True, slots=True)
class Classification:
    """An original candidate slot before the picker combines roles."""

    memory_id: str
    revision_id: str
    roles: tuple[tuple[str, int], ...]
    calls: int
    nominated: bool


@dataclass(frozen=True, slots=True)
class Proposal:
    """What any planner suggests for one request. It may be wrong in every field: the core
    turns it into units, votes on them and admits only what the record consents to."""

    rows: tuple[CandidateRow, ...] = ()
    offers: tuple[Offer, ...] = ()
    sentences: tuple[QuoteSpanV1, ...] = ()
    """Sentences the planner found restating the fact: withheld only with a taken unit."""
    picked: tuple[QuoteSpanV1, ...] = ()
    """Those of ``sentences`` the planner's own pick already called the asked fact or a part of
    it: they are placed and voted, and not picked a second time."""
    people: tuple[str, ...] = ()
    """The people the asked name may mean when the request does not say which: with more than
    one the request is a question, one number each, before any vote."""
    named_people: Mapping[str, str] = field(default_factory=dict[str, str])
    """The unique full names in statements the store linked to no other person."""
    listed: tuple[str, ...] = ()
    """The memories of one thing whose every value the request itself lists ("my favorite color,
    including turquoise and lavender"): nothing smaller than the whole of them was meant."""
    offered: tuple[str, ...] = ()
    """The memories the request can only mean by its time ("what I told you yesterday"): each is
    one number of a question, before any vote."""
    refers: str = field(default="", repr=False)
    """What a request that points back ("Forget that.") stands for, as it was read."""
    words: tuple[QuoteSpanV1, ...] = ()
    """Words of messages the planner found by place: a name or a value wherever it is said. The
    same words are one unit of their own, voted like any other."""
    review: bool = False
    """A sealed item may match. Only the store can supply its ranges."""
    same_fact: tuple[str, ...] = ()
    """Memory ids the pick called the same fact or a part of it: what the reply's
    "these still mention it" is checked against."""
    part: tuple[str, ...] = ()
    """Every memory id the pick read and did not call the asked fact itself: a part of it or
    unrelated, also one the planner does not propose. None of them goes whole by votes unless
    several are asked (``forget.rules.scope_boundaries``)."""
    itself: tuple[str, ...] = ()
    """The memory ids most readings called the asked fact itself and none a part of it. Only
    there does what is left without a refused detail take the whole (``units.votes_of``)."""
    kind: ReadKind | None = None
    """What the readers agreed the request asks for; None when they did not agree."""
    selects: bool = False
    """The asked words say themselves which memories are meant, by a time, place or person
    ("all memories about events from December")."""
    mostly_whole: bool = False
    """More readers took the request for one about all of a thing than for one about a detail.
    Only then is a piece of a selected memory weighed against the rest (``_detail_meant``)."""
    keeps: bool = False
    """The message says to keep something beside what is asked, in this sentence or another."""
    unread: int = 0
    """Places that may tell it and that no reading reached, because a bound cut them off."""
    unseen: tuple[QuoteSpanV1, ...] = ()
    """The sentences among such places: one that went with its memory is no rest."""
    naming: bool = False
    """The request asks for a name: what bears it stays known (``forget.units.things_kept``)."""
    all_of: bool = False
    """The request asks for all of somebody or something. Only then a memory told of the one it
    names says so to the votes: measured live, a name beside a row made both votes call the
    whole memory asked for where only the name, or an event with that person, was."""

    classifications: tuple[Classification, ...] = ()
    split: bool = False

    def listed_in(self, rows: Container[str]) -> set[str]:
        """The listed memories that are candidates."""
        return {memory_id for memory_id in self.listed if memory_id in rows}


@dataclass(frozen=True, slots=True)
class OutcomeRow:
    """One row of an outcome: ids and closed words, with its statement only for display."""

    n: int
    memory_id: str
    revision_id: str
    change: str
    statement: str | None = field(default=None, repr=False)
    after: str | None = field(default=None, repr=False)
    reason: str | None = None
    """For a row left: ``not_asked``, ``unsure``, ``part``, ``no_vote``, ``changed`` or the
    refusal's reason code."""
    message: str | None = None
    """The message part a sentence stands in, when no memory stands for it."""


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one request did, the same for every route."""

    record_id: str
    state: ReplyState
    """``forgotten`` only when every taken unit is done, no row the pick called the same
    fact is left, no readable version has a forgotten statement digest and no readable span
    lies in what was withheld."""
    done: tuple[OutcomeRow, ...] = ()
    left: tuple[OutcomeRow, ...] = ()
    mentions: tuple[OutcomeRow, ...] = ()
    """Rows that still tell it: the reply names them."""
    question: QuestionV1 | None = None
    lines: tuple[tuple[OutcomeRow, ...], ...] = ()
    """The question's lines as rows to show, least loss first; ``()`` is "nothing"."""
    receipts: tuple[str, ...] = ()
    unread: int = 0
    """Places nobody read to the end: "forgotten" is not said over them."""
    followed: Followed | None = None
    """What the steps after the carry-out found, by name (``service.forget_after``)."""
    words_only: bool = False
    """It took words of messages and no memory, nor an earlier version of one."""
    consumed: bool = True
    """False when an answer turn was no answer: the message is read as ordinary talk."""
    changed: ForgetChangedV1 | None = None
    """Net reader-visible changes of this request, including its earlier controllers."""
    replayed_sentences: int = 0
    """The sentence count from an ended reply. Its units are gone and no work is repeated."""

    @property
    def removed(self) -> int:
        """Previously visible memories actually removed, counted once per request."""
        if self.changed is not None:
            return len(self.changed.taken)
        return len({row.memory_id for row in self.done if row.memory_id and row.after is None})

    @property
    def withheld(self) -> int:
        """A message-only chat counts its sentences separately from its command.
        The stored change includes every newly hidden range, including the command."""
        if self.changed is not None and not self.changed.words_only:
            return sentence_count(self.changed.withheld)
        return self.replayed_sentences + sum(not row.memory_id for row in self.done)


class Core(Protocol):
    """The one way a route forgets (``service.forget_core.ForgetCore``)."""

    def read(self, scope: ScopeV1, said: SaidV1, words: str, parse: ParsedRequest, *,
             principal: str, session: str, turn: str) -> str:
        """Record a request that was just read; its record id."""
        ...

    def settle(self, scope: ScopeV1, grant: PrincipalGrant, record_id: str,
               proposal: Proposal, *, send: Send, bind: Bind) -> Outcome:
        """Build units, vote, take what every vote asked for, ask or report the rest."""
        ...

    def answer(self, scope: ScopeV1, grant: PrincipalGrant, record_id: str, turn: str,
               text: str, *, send: Send, bind: Bind) -> Outcome:
        """Take the lines an answer picked from the stored question."""
        ...

    def admin(self, scope: ScopeV1, grant: PrincipalGrant, kind: AdminKind,
              facts: AdminFacts, *, session_id: str) -> Outcome:
        """An administrator's act: the store computes the list from rows."""
        ...


__all__ = [
    "Carried", "Core", "EntryDiff", "EntryKind", "Guard", "Judge", "Outcome", "OutcomeRow",
    "Owner", "Proposal", "Reach", "Records", "ReplyState",
]
