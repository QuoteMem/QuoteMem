"""The account of one request: what changed, and what can still be read.

A request's record is its account (``ForgetRequestV1``): its limits, what its forgets changed
(``changed``), the places that stay open (``left``), those the votes or the person kept
(``kept``) and why it stopped (``stop``). `close` works them out once, after the write, from
the votes and from what the store still gives. Every reply reads `Account.of` the record, so
the first reply, a repeated one and one after a restart say the same.

A place is left when it can still be read and most votes asked for it, or they did not settle
it, or a hold of its own keeps it, or no completed vote read it. A place the votes refused, and
one the person was shown and did not pick, is kept: it is named, and the request is complete
without it. Where the request took words out of a memory or a message, and not a whole memory,
those words are left wherever a memory still gives them, a kept one too. Whatever searches the
store after a write only proposes places; it decides nothing.

A place in a message is kept with a memory only when that memory tells what the place shows
(`_told_by`): the other words of the sentence it quotes are nobody's to keep. A memory no vote
read, which gives the day of what went as the day of its own fact, is kept and named.

An account holds ids and byte ranges, never a text, and no model is asked here.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from functools import reduce
from itertools import pairwise
from typing import Final, Literal, Protocol

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget import AccountState, ForgetAccountV1, ForgetRemainV1, TopicSearchV1
from quotemem.core.forget_consent import VOTE_ASKED, VOTE_NOT_ASKED, EffectAnswer
from quotemem.core.forget_receipts import ForgetChangedV1, StayV1
from quotemem.core.placement import Says, Words
from quotemem.core.query import ScopeV1
from quotemem.core.statement import token_seq
from quotemem.decide.policy import unread, verdict
from quotemem.forget.request_record import (
    CUT,
    DECLINED,
    DONE,
    EXPIRED,
    FAILED,
    HELD,
    KEPT,
    MAX_UNITS,
    NOTHING_MATCHED,
    OPEN,
    REFUSED,
    REWORD,
    UNCLEAR,
    UNDECIDED,
    UNFINISHED,
    VERSIONS,
    WHOLE,
    ForgetRequestV1,
    LeftOpen,
    LeftV1,
    Stop,
    UnitV1,
    left_span,
)
from quotemem.forget.told_beside import loses_only_its_words
from quotemem.forget.units import subtract_spans

type StatusWord = Literal["forgotten", "incomplete", "nothing_matched", "which_one"]
type ReplyState = Literal["forgotten", "partly", "asked", "left", "nothing", "failed"]
type _Verdict = Literal["asked", "not_asked", "undecided", "unread"]

ASKS: Final = "asks"
FORGOTTEN: Final = "forgotten"
PARTLY: Final = "partly"
NOTHING: Final = "nothing"


def _unplaced(record: ForgetRequestV1, state: AccountState) -> bool:
    """A stored command with no removal, or words that could not be linked to a decision."""
    if state == NOTHING:
        return record.said.route == "chat" or record.said.evidence is not None
    return bool(record.topic and record.topic.unplaced)


def separate_ranges(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Count overlapping ranges as one place. Adjacent ranges stay separate."""
    found: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if found and start < found[-1][1]:
            found[-1] = found[-1][0], max(end, found[-1][1])
        else:
            found.append((start, end))
    return found


def _remains(places: Sequence[LeftV1]) -> list[ForgetRemainV1]:
    """Count continuous passages after each range has its verdict. An unlocated lead
    adds no place to the ones already located in the same message."""
    groups: dict[ForgetRemainV1, list[tuple[int, int]]] = {}
    checked: dict[str, list[QuoteSpanV1]] = {}
    for place in places:
        if not place.unread and (span := place.span):
            checked.setdefault(span.evidence_id, []).append(span)
    for place in places:
        if place.unread and (span := place.span) and _meet(span, checked.get(span.evidence_id, ())):
            continue
        ranges = groups.setdefault(place.remain, [])
        if place.byte_start is not None and place.byte_end is not None:
            ranges.append((place.byte_start, place.byte_end))
    rows: list[ForgetRemainV1] = []
    for row, ranges in groups.items():
        gaps = sum(a[1] < b[0] for a, b in pairwise(separate_ranges(ranges)))
        rows.append(row if not gaps else row.model_copy(update={"count": gaps + 1}))
    return rows


class Head(Protocol):
    """A memory as the store gives it."""

    @property
    def readable(self) -> bool: ...

    @property
    def statement(self) -> str: ...

    @property
    def statement_digest(self) -> str: ...

    @property
    def quotes(self) -> tuple[QuoteSpanV1, ...]: ...

    @property
    def around(self) -> tuple[tuple[QuoteSpanV1, str], ...]:
        """The sentence of each quote that is only a part of it."""
        ...

    @property
    def earlier(self) -> tuple[tuple[str, str], ...]: ...


class View(Protocol):
    """What can be read after the write (``service.forget_core.Rows``)."""

    def said(self, spans: Sequence[QuoteSpanV1]) -> Sequence[tuple[QuoteSpanV1, str]]: ...

    def counted(self, spans: Sequence[QuoteSpanV1]) -> tuple[int, int]:
        """How many sentences the words lie in, and how many messages."""
        ...

    def given(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, Head]: ...

    def pool(self, scope: ScopeV1) -> Sequence[Head]: ...


@dataclass(frozen=True, slots=True)
class Account:
    """What one request did, by ids and byte ranges.

    Attributes:
        state: ``forgotten`` when something changed and nothing is left; ``partly`` when
            something changed otherwise; ``nothing``, with ``stop`` as the reason; ``asks``
            while its question waits.
        stop: Why nothing, or not everything, happened.
        changed: What a reader finds otherwise; None where the store has not said it.
        sentences: The sentences whose words were withheld, without the request's own.
        messages: How many messages those sentences are in.
        left: The places that stay open, each with why.
        kept: The places the votes refused or the person did not pick.
        unread: Open places beyond those ``left`` has room for.
        search: What the topic reader checked and how much remains to check.
        unplaced: Some words in the request had no decision.
        checking: The check of the whole store gave no answer. A later sweep checks again
            (`again`); nothing answers a ``stop``, the words it needs end with the request.
    """

    state: AccountState
    stop: Stop | None = None
    changed: ForgetChangedV1 | None = None
    sentences: int = 0
    left: tuple[LeftV1, ...] = ()
    kept: tuple[LeftV1, ...] = ()
    unread: int = 0
    failed: bool = False
    """The store refused every change it was asked for."""
    checking: bool = False
    search: TopicSearchV1 | None = None
    messages: int = 0
    unplaced: bool = False

    def __post_init__(self) -> None:
        """A search that may still find something limits what a write or a sweep can certify."""
        if self.state == FORGOTTEN and self.search and self.search.near:
            object.__setattr__(self, "state", PARTLY)

    @classmethod
    def of(cls, record: ForgetRequestV1) -> Account:
        """What a stored record says. One that kept no reply says no more than it knows: what
        went is on it from the commit that took it (``store.forget_request.carried``), and a
        request that was stopped before its account was closed is unfinished."""
        question = None if record.answer and not record.answer.again else record.question
        waits = question if record.state == OPEN and record.reply is None else None
        if waits is not None and waits.waits_in_chat and not waits.preview:
            return asking(record)
        went = _changed(record, record.taken, record.reply_sentences)
        state: AccountState = record.reply or (
            ASKS if waits is not None and waits.preview else PARTLY if went else NOTHING)
        stop = record.stop
        if state != ASKS and not record.reply:
            if record.state == EXPIRED and question is not None:
                stop = EXPIRED
            elif stop is None and record.state not in (KEPT, DONE):
                stop = UNFINISHED
        return cls(
            state, stop, record.changed, record.reply_sentences,
            (*record.left, *(left_span(span, unread=True) for span in record.unseen)),
            record.kept, record.unread, record.state == FAILED,
            record.checking, record.topic.search if record.topic else None,
            record.reply_messages, _unplaced(record, state))

    @classmethod
    def found(cls, leads: LeftOpen, search: TopicSearchV1 | None = None) -> Account:
        """What the checks found where no record tells which votes were given, and how far the
        ``search`` of the request got."""
        left = tuple(place for place in leads.left if not place.own_day)
        return cls(PARTLY if left or leads.stop or leads.stays else FORGOTTEN, leads.stop,
                   left=left,
                   kept=tuple(LeftV1(memory_id=row) for row in sorted(_own_days(leads.left))),
                   search=search)

    @classmethod
    def joined(cls, accounts: Sequence[Account], view: View,
               own: Iterable[QuoteSpanV1] = ()) -> Account:
        """The account of one selection that was confirmed in several lists. A list whose
        every row had gone with an earlier one adds nothing, and a sentence two of them hid
        words of is one. ``own`` are the bytes of the request itself."""
        accounts = [account for account in accounts
                    if account.stop != NOTHING_MATCHED] or accounts
        states = {account.state for account in accounts}
        left = tuple(dict.fromkeys(place for account in accounts for place in account.left))
        kept = tuple(dict.fromkeys(place for account in accounts for place in account.kept))
        stop = LeftOpen().joined(*(LeftOpen(stop=account.stop) for account in accounts)).stop
        each = [account.changed for account in accounts if account.changed is not None]
        changed = reduce(ForgetChangedV1.joined, each) if each else None
        sentences, messages = (
            (sum(account.sentences for account in accounts),
             sum(account.messages for account in accounts)) if changed is None else
            view.counted(subtract_spans(changed.withheld, own)))
        return cls(accounts[0].state if len(states) == 1 else PARTLY, stop, changed,
                   sentences, left, kept,
                   max(account.unread for account in accounts),
                   checking=any(account.checking for account in accounts),
                   search=TopicSearchV1.told(account.search for account in accounts),
                   messages=messages, unplaced=any(account.unplaced for account in accounts))

    @property
    def words_only(self) -> bool:
        """It took words of messages and no memory, nor an earlier version of one."""
        return self.changed is not None and self.changed.words_only

    @property
    def no_memory(self) -> bool:
        """It is done and took no memory. Words of messages may have gone."""
        return self.status() == "nothing_matched" or self.complete and self.words_only

    @property
    def complete(self) -> bool:
        return self.state == FORGOTTEN

    @property
    def reason(self) -> Stop | None:
        """Why nothing, or not everything, happened, as a reply gives it."""
        return UNFINISHED if self.checking else self.stop

    @property
    def public(self) -> ForgetAccountV1:
        """The account as a reply carries it."""
        changed = self.changed
        return ForgetAccountV1(
            state=self.state, reason=self.reason, sentences=self.sentences,
            messages=self.messages, unread=self.unread, search=self.search,
            unplaced=self.unplaced,
            gone=[] if changed is None else list(changed.taken),
            reworded=[] if changed is None else list(changed.reworded),
            left=_remains(self.left), kept=_remains(self.kept))

    def again(self, leads: LeftOpen, view: View, scope: ScopeV1, *,
              checking: bool = False) -> Account:
        """The account after a later sweep: of its places, those that can still be read, and
        what new checks found beside those that were kept. What the sweep says of a place
        answers for one nobody had read."""
        days = _own_days(leads.left)
        kept = {(place.memory_id, place.evidence_id) for place in (*self.kept, *leads.ruled_out)}
        kept |= {(row, None) for row in days}
        rows = [head for head in view.given(
            scope, [row for row, _ in sorted(kept, key=str) if row]).values() if head.readable]
        stays = [*(span for place in self.kept if (span := place.span)),
                 *(span for head in rows for span in head.quotes)]
        shown = dict(view.said([span for place in leads.left if (span := place.span)]))
        found = [_open(place) for place in leads.left if not (
            _meet(span, stays) and _covered(span, shown.get(span, ""), stays, rows)
            if (span := place.span) else (place.memory_id, place.evidence_id) in kept)]
        by_place: dict[tuple[object, ...], LeftV1] = {}
        for place in (*(place for place in self.left if not place.unread or not any(
                _one_place(place, new) for new in found)), *found):
            by_place.setdefault(_where(place), place)
        places = tuple(by_place.values())
        heads = view.given(scope, [place.memory_id for place in places if place.memory_id])
        texts = dict(view.said([place.span for place in places if place.span]))
        left = tuple(place for place in places if place.lost or (
            (head := heads.get(place.memory_id)) is not None and head.readable
            if place.memory_id else place.span is None or token_seq(texts.get(place.span, ""))))
        stop = LeftOpen(stop=self.stop).joined(LeftOpen(stop=leads.stop)).stop
        clean = not left and not self.unread and stop is None and not checking
        named = {place.memory_id for place in (*left, *self.kept)}
        return replace(self, left=left, stop=stop, checking=checking, kept=(*self.kept, *(
            LeftV1(memory_id=row) for row in sorted(days - named))), state=self.state if (
                self.state == NOTHING) else FORGOTTEN if clean else PARTLY)

    def swept(self, leads: LeftOpen, view: View, scope: ScopeV1, *,
              checking: bool = False) -> Account:
        """`again` once the values the request asked for were taken wherever they stood
        (``agent.value_sweeps``). What shows nothing any more of the places it left or kept
        went for this request too, so it did something, and why it had done nothing is over."""
        places = (*self.left, *self.kept)
        heads = view.given(scope, sorted({place.memory_id for place in places if place.memory_id}))
        texts = dict(view.said([span for place in places if (span := place.span)]))

        def went(place: LeftV1) -> bool:
            if place.lost:
                return False
            if place.memory_id:
                return (head := heads.get(place.memory_id)) is None or not head.readable
            return place.span is not None and not token_seq(texts.get(place.span, ""))

        gone = [place for place in places if went(place)]
        if not gone:
            return self.again(leads, view, scope, checking=checking)
        before = self.changed or ForgetChangedV1()
        hidden = tuple(span for place in gone if (span := place.span))
        was, now = view.counted(before.withheld), view.counted((*before.withheld, *hidden))
        return replace(
            self, state=PARTLY if self.state == NOTHING else self.state,
            stop=None if self.state == NOTHING and self.stop != UNFINISHED else self.stop,
            changed=before.joined(ForgetChangedV1(
                taken=tuple(place.memory_id for place in gone if place.memory_id),
                withheld=hidden)),
            sentences=self.sentences + now[0] - was[0], messages=self.messages + now[1] - was[1],
            kept=tuple(place for place in self.kept if place not in gone)).again(
                leads, view, scope, checking=checking)

    def reply(self, units: bool) -> ReplyState:
        """The older word of an outcome (``forget.seams.Outcome.state``)."""
        if self.state != NOTHING:
            return "asked" if self.state == ASKS else self.state
        if self.failed and not self.left:
            return "failed"
        return PARTLY if self.reason == UNFINISHED else "left" if units else NOTHING

    def status(self) -> StatusWord:
        """The older word of a reply. Whether memories went or words of messages alone is in
        its counts."""
        if self.state == ASKS:
            return "which_one"
        if self.state == FORGOTTEN:
            return "forgotten"
        if self.search and self.search.near:
            return "incomplete"
        return "incomplete" if self.state == PARTLY or self.reason in (
            HELD, UNDECIDED, UNFINISHED) else "nothing_matched"


def asking(record: ForgetRequestV1, leads: Iterable[LeftV1] = ()) -> Account:
    """What a reply says beside the lines of the record's question: the places that may be meant
    too and that no line takes, each with why, and that an answer picked lines against each
    other (``unclear``). Nothing is over, so nothing is named as kept.

    Args:
        leads: Places a search found that may still tell what was asked.
    """
    units, question = record.units, record.question
    lines = () if question is None else question.shown
    offered = [unit for unit in units if any(unit.n in line for line in lines)]
    rows = {unit.row for unit in offered}
    words = [span for unit in offered for span in unit.sources]
    touched = {unit.row for unit in units if unit.n in record.taken}
    _, refused = _staying(record, touched | {
        unit.row for unit in offered if verdict(unit.votes) == VOTE_ASKED})
    held = {unit.row for unit in units if _whole(unit) and unit.protected}
    judged = {unit.row for unit in units}
    left: dict[tuple[object, ...], LeftV1] = {}
    for place in (*_by_votes(record, record.taken, touched), *leads, *record.left,
                  *(left_span(span, unread=True) for span in record.unseen), *(
            LeftV1(memory_id=item.memory_id) for item in record.mentions
            if item.memory_id not in judged)):
        if (place.memory_id in rows or place.memory_id in refused
                or place.span is not None and _meet(place.span, words)):
            continue
        if place.memory_id in held and not place.tied:
            place = place.model_copy(update={"protected": True})
        left.setdefault(_where(place), place)
    again = record.answer is not None and record.answer.again
    return Account(ASKS, UNCLEAR if again else _unanswered(record), record.changed,
                   left=tuple(left.values())[:MAX_UNITS],
                   unread=record.unread + max(0, len(left) - MAX_UNITS),
                   search=record.topic.search if record.topic else None)


def _unanswered(record: ForgetRequestV1) -> Stop | None:
    """Which check gave no answer. ``undecided`` was said while a question had none, and is no
    failure of a check."""
    return None if record.stop == UNDECIDED else record.stop


def close(
    record: ForgetRequestV1, leads: Iterable[LeftV1], view: View, scope: ScopeV1, *,
    taken: Collection[int], stop: Stop | None = None, own: Sequence[QuoteSpanV1] = (),
    asks: bool = False, failed: bool = False, offered: Set[int] = frozenset(),
    given: Collection[LeftV1] = (), ruled_out: Collection[LeftV1] = (), checking: bool = False,
) -> Account:
    """The account of a live ``record`` once its write is done.

    It depends on the record and on what can be read alone, so closing twice says the same.

    Args:
        leads: Places a search found that may still tell what was asked.
        taken: The numbers carried out, or those a preview would carry out.
        stop: Why a search after the write gave no answer.
        own: The bytes of the request itself: hiding them is no sentence of the forget.
        asks: A preview goes out; nothing is over yet.
        failed: The store refused every change.
        offered: The numbers a question that nobody waits for would offer.
        given: The places that give the very words asked for, or taken elsewhere, whatever was
            said of the memory or the sentence around them (``LeftOpen.given``).
        ruled_out: The places whose every word the votes refused, and the memories that only
            say what somebody the request is about is called. No reply names those.
        checking: The check of the whole store gave no answer yet.
    """
    units = record.units
    touched = {unit.row for unit in units if unit.n in taken}
    of_row: dict[str, list[UnitV1]] = {}
    for unit in units:
        if unit.item is not None:
            of_row.setdefault(unit.row, []).append(unit)
    picked, passed = _answered(record)
    declined, refused = _staying(record, touched)
    # What the votes left open of a memory is settled by the change of it a person chose.
    settled = {unit.row for unit in units if unit.n in picked and unit.n in taken}
    open_rows = {*(place.memory_id for place in given),
                 *(unit.row for unit in units if unit.n in offered)}
    beside = {place.memory_id for place in ruled_out if place.memory_id}
    asked = [span for unit in units if unit.n in taken for span in unit.sources]
    places = tuple(dict.fromkeys((
        *_by_votes(record, taken, touched), *leads, *(
            place for place in record.left if place.lost or place.memory_id not in settled),
        *map(left_span, _not_hidden(record, asked)),
        *(left_span(span, unread=True) for span in record.unseen))))
    refused = refused | (_own_days(places) - of_row.keys())
    stays = _stays(record, view)
    heads = view.given(scope, list(dict.fromkeys(
        (*(place.memory_id for place in places if place.memory_id), *declined, *refused,
         *beside, *(stay.memory_id for stay in stays)))))
    texts = dict(view.said(list(dict.fromkeys(place.span for place in places if place.span))))
    left: dict[tuple[object, ...], LeftV1] = {}
    kept: dict[tuple[object, ...], LeftV1] = {}

    def readable(memory_id: str) -> bool:
        return (head := heads.get(memory_id)) is not None and head.readable

    def put(into: dict[tuple[object, ...], LeftV1], place: LeftV1) -> None:
        into.setdefault(_where(place), _open(place))

    for place in places:
        if place.lost:
            put(left, place)
            continue
        if place.memory_id is None or place.memory_id in beside or not readable(place.memory_id):
            continue
        by_choice = place.memory_id in declined
        by_votes = place.memory_id in refused and not (place.tied or place.protected)
        if (by_choice or by_votes) and place.memory_id not in open_rows:
            put(kept, LeftV1(memory_id=place.memory_id))
        else:
            put(left, place)
    voted = {row: [span for unit in of_row.get(row, ()) for span in unit.sources]
             for row in sorted((declined | refused | beside) - open_rows) if readable(row)}
    quoted = {row: (*spans, *heads[row].quotes) for row, spans in voted.items()}
    telling = {*declined, *(place.memory_id for place in places if place.memory_id)}
    went = [(Says(unit.now), Says(unit.after or "")) for unit in units
            if unit.n in taken and unit.now and (
                unit.item is None or unit.item.part != VERSIONS)]
    not_asked = [span for unit in units if unit.item is None
                 and _said_of([unit]) == VOTE_NOT_ASKED for span in unit.sources]
    # A memory that lost words says nothing of the other sentences that tell it. One that stays
    # answers for its own where it is named as left.
    standing = {place.memory_id for place in left.values()} - touched
    judged = [span for unit in units if unit.n in taken or (
        not unread(unit.votes) if unit.item is None else unit.row in standing)
        for span in unit.sources]
    counted: list[QuoteSpanV1] = []
    for place in places:
        if place.evidence_id is None:
            continue
        span = place.span
        if span is None:
            put(left, place)
            continue
        if not token_seq(texts.get(span, "")):
            continue
        said = [unit for unit in units if unit.item is None and _meet(span, unit.sources)]
        refusals = [source for unit in said for source in unit.sources] if said and (
            all(unit.n in passed for unit in said) or not place.tied and place not in given
            and _said_of(said) == VOTE_NOT_ASKED) else []
        if place in ruled_out or refusals and (
                place.unread or _covered(span, texts[span], refusals)):
            put(kept, left_span(span))
            continue
        # Where the votes kept the memory that tells it, the place is told with it. Words the
        # request took, and those the votes were asked about, stay a place of their own, also
        # where that memory needs them. A sentence no reading reached stays with the memory the
        # votes read with it and refused, and nothing nobody read is open beside a memory the
        # person passed over.
        if _meet(span, asked):
            by: list[str] = []
        elif place.unread:
            unreached = not said and span in record.unseen
            by = [row for row in voted if _meet(span, quoted[row] if row in declined else
                                                voted[row] if unreached else ())]
        else:
            by = [] if said and not refusals else [
                row for row in voted if row in telling and _meet(span, quoted[row])]
            if by and not _told_by(
                    [heads[row] for row in by], span, texts[span],
                    [*refusals, *(quote for row in by for quote in quoted[row])], went, not_asked,
                    lambda: view.pool(scope), view):
                by = []
        for row in by:
            if row not in beside:
                put(kept, LeftV1(memory_id=row))
        if by and refusals:
            put(kept, left_span(span))
        # A sentence and a piece of it are one place, and one a judged memory tells is open with
        # that memory.
        if by or place.unread and _meet(span, [*judged, *counted]):
            continue
        if place.unread:
            counted.append(span)
        put(left, place)
    # A refused memory can still tell what went from an independently chosen sentence.
    hidden = _hidden(record, taken, own)
    if record.changed and refused and hidden:
        chosen = [unit for unit in units if unit.n in taken]
        gone = hidden
        if any(unit.item is not None for unit in chosen):
            covered = [span for unit in chosen if unit.item is not None for span in unit.sources]
            separate = [span for unit in chosen if unit.item is None for span in unit.sources
                        if not _meet(span, covered)]
            gone = subtract_spans(separate, subtract_spans(separate, hidden))
        for row in sorted(refused - open_rows - beside):
            if readable(row) and _where(needs := LeftV1(memory_id=row)) not in left and any(
                    _meet(span, heads[row].quotes) for span in gone):
                put(kept, needs)
    for stay in stays:
        if not _meet(stay.span, [place.span for place in left.values() if place.span]):
            put(left, left_span(stay.span))
        needs = LeftV1(memory_id=stay.memory_id)
        if readable(stay.memory_id) and _where(needs) not in left:
            put(kept, needs)
    open_places = tuple(left.values())
    beyond = record.unread + max(0, len(open_places) - MAX_UNITS)
    why = LeftOpen(stop=_unanswered(record)).joined(LeftOpen(stop=stop)).stop
    sentences, messages = view.counted(() if asks else hidden)
    did = not asks and _changed(record, taken, sentences)
    clean = not open_places and not beyond and why is None and not checking
    state: AccountState = ASKS if asks else (FORGOTTEN if clean else PARTLY) if did else NOTHING
    account = Account(
        state, why, record.changed,
        sentences, open_places[:MAX_UNITS],
        tuple(kept.values())[:MAX_UNITS], beyond, failed, checking,
        record.topic.search if record.topic else None, messages,
        _unplaced(record, state))
    if account.state == NOTHING and record.answer is not None and not record.answer.numbers:
        # The person has just read what they leave.
        return replace(account, stop=DECLINED, kept=())
    if account.state != NOTHING or why is not None:
        return account
    # Words that only a refused memory needs are open because the votes refused it.
    needed = [stay.span for stay in stays if stay.memory_id in refused]
    return replace(account, stop=_reason(
        record, [place for place in open_places if place.unread or place.span is None
                 or not _meet(place.span, needed)], tuple(kept.values()), failed, offered))


def _own_days(places: Iterable[LeftV1]) -> set[str]:
    """The memories of which every finder says no more than that they give the day of what went
    as the day of another fact."""
    alone: dict[str, bool] = {}
    for place in places:
        if place.memory_id is not None:
            alone[place.memory_id] = alone.get(place.memory_id, True) and place.own_day
    return {row for row, day in alone.items() if day}


def _open(place: LeftV1) -> LeftV1:
    """The place as an account names it."""
    return place.model_copy(update={"own_day": False}) if place.own_day else place


def _covered(place: QuoteSpanV1, text: str, stays: Iterable[QuoteSpanV1],
             rows: Sequence[Head] = ()) -> bool:
    """Whether every word a place shows (``text``) stands in words that stay, or a statement of
    ``rows`` says it."""
    words, says = Words(text), [Says(row.statement) for row in rows]
    inside = _inside(words, place, stays)
    return all(at in inside or any(words.says(claim, at) for claim in says)
               for at in range(len(words.tokens)) if words.stems[at])


def _inside(words: Words, text: QuoteSpanV1, spans: Iterable[QuoteSpanV1]) -> set[int]:
    """The ``words`` of the ``text`` that stand in one of ``spans``."""
    return set(words.within([
        (span.byte_start - text.byte_start, span.byte_end - text.byte_start)
        for span in spans if span.evidence_id == text.evidence_id]))


def _told_by(
    rows: Sequence[Head], place: QuoteSpanV1, text: str, stays: Sequence[QuoteSpanV1],
    went: Sequence[tuple[Says, Says]], not_asked: Sequence[QuoteSpanV1],
    pool: Callable[[], Sequence[Head]], view: View,
) -> bool:
    """Whether memories that stay tell what a place shows.

    Each of its words stands in what they quote, or they say it. And nothing else in the
    sentences they quote there tells of a fact that went: "The alarm is 609142, like my gym
    locker" tells of the locker, and "The user's alarm is 609142." doesn't. A word of such a
    fact that another memory quotes and says, or in a clause whose words the votes refused, is
    of something else.

    Args:
        rows: The memories, as the store gives them.
        place: The bytes that were found.
        text: What of them can be read.
        stays: The words that stay with ``rows``, and those the votes refused.
        went: What each fact that went says, and what of it stayed.
        not_asked: The words of messages the votes refused.
        pool: Every memory that can be read.
        view: Reads the sentences.
    """
    if not _covered(place, text, stays, rows):
        return False
    says = [Says(row.statement) for row in rows]
    around = [span for row in rows for span in (*(whole for whole, _ in row.around), *row.quotes)
              if _meet(span, [place])]
    for whole, sentence in view.said(list(dict.fromkeys(around))):
        words = Words(sentence)
        here, refused = (_inside(words, whole, spans) for spans in ([place], not_asked))
        apart = {at for clause in words.clauses if here.isdisjoint(clause)
                 and not refused.isdisjoint(clause) for at in clause}
        open_words = {
            at for at in range(len(words.tokens)) if at not in apart
            and any(words.says(gone, at) and not words.says(rest, at) for gone, rest in went)
            and not any(words.says(claim, at) for claim in says)}
        if open_words and not open_words <= {
                at for row in pool() if row.readable and not _meet(place, row.quotes)
                for at in _inside(words, whole, row.quotes)
                if words.says(Says(row.statement), at)}:
            return False
    return True


def _where(place: LeftV1) -> tuple[object, ...]:
    """What makes a place one place, whatever is said of it. Of one message, a sentence that
    tells what was asked and those nobody read are two."""
    unread = place.unread and place.memory_id is None and place.span is None
    return (place.memory_id, place.evidence_id, place.byte_start, place.byte_end, unread)


def _one_place(place: LeftV1, other: LeftV1) -> bool:
    """Whether two findings are about the same memory, or the same words of a message as far as
    their bytes are known."""
    return (place.memory_id, place.evidence_id) == (other.memory_id, other.evidence_id) and (
        place.span is None or other.span is None or _meet(place.span, [other.span]))


def _not_hidden(record: ForgetRequestV1, asked: Iterable[QuoteSpanV1]) -> list[QuoteSpanV1]:
    """The words the request took of which the store neither hid anything nor said that a memory
    needs them (`_stays`)."""
    return [] if record.changed is None else [
        span for span in asked if not _meet(span, [
            *record.changed.withheld, *(stay.span for stay in record.changed.stays)])]


def _stays(record: ForgetRequestV1, view: View) -> list[StayV1]:
    """The words that tell what was asked, that a memory still needs and that can be read.
    Until its forget ran there are none: nothing was hidden, and nothing was left."""
    if record.changed is None:
        return []
    found = [stay for stay in record.changed.joined(ForgetChangedV1(stays=record.stays)).stays
             if not stay.about]
    texts = dict(view.said(list(dict.fromkeys(stay.span for stay in found))))
    return [stay for stay in found if token_seq(texts.get(stay.span, ""))]


def _reason(record: ForgetRequestV1, left: Sequence[LeftV1], kept: Sequence[LeftV1],
            failed: bool, offered: Set[int]) -> Stop | None:
    """Why nothing changed, by what happened: a step that failed, what somebody else took
    first, or what the readers themselves said (`_ballots`), never the votes a rule bound in
    their place. ``left`` holds the places no vote answers for. A place that nobody read for
    want of room is no failure: the reply counts it."""
    if failed:
        return UNFINISHED
    if record.answer is not None or record.replies_only and not left:
        return NOTHING_MATCHED
    if offered:
        return UNDECIDED
    ballots = [_ballots(unit) for unit in record.units]
    said = {verdict(given) for given in ballots if not unread(given)}
    if left and said - {VOTE_NOT_ASKED}:
        return HELD if VOTE_ASKED in said else UNDECIDED
    if ballots and (not said or left and any(map(unread, ballots))):
        return UNFINISHED
    return REFUSED if said or kept else NOTHING_MATCHED


def _ballots(unit: UnitV1) -> tuple[EffectAnswer, ...]:
    """What the readers said of a change. A rule may bind other votes to it, or none."""
    basis = unit.basis
    return basis.effect if basis and (basis.ruled or basis.effect) else unit.votes


def _changed(record: ForgetRequestV1, taken: Collection[int], sentences: int) -> bool:
    """Only a memory change or words beyond the request and its replies count."""
    if record.changed is None:
        return bool(taken or sentences)
    return not record.changed.words_only or bool(sentences and not record.replies_only)


def _hidden(record: ForgetRequestV1, taken: Collection[int],
            own: Sequence[QuoteSpanV1]) -> Sequence[QuoteSpanV1]:
    """The words of messages that went, without the request's own."""
    if record.changed is not None:
        return subtract_spans(record.changed.withheld, own)
    return [span for unit in record.units if unit.item is None and unit.n in taken
            for span in unit.sources]


def _answered(record: ForgetRequestV1) -> tuple[Set[int], Set[int]]:
    """The numbers the person picked or confirmed, and those they were shown and passed over.
    An administration confirms all it lists."""
    if record.admin_kind is not None:
        return frozenset(unit.n for unit in record.units), frozenset()
    if record.answer is None or record.question is None:
        return frozenset(), frozenset()
    picked = frozenset(record.answer.numbers)
    return picked, frozenset(
        number for line in record.question.shown for number in line) - picked


def _staying(record: ForgetRequestV1, touched: Set[str]) -> tuple[Set[str], Set[str]]:
    """The memories the person passed over, and those the votes refused, of the untouched."""
    picked, passed = _answered(record)
    rows: dict[str, list[UnitV1]] = {}
    for unit in record.units:
        if unit.item is not None and unit.row not in touched:
            rows.setdefault(unit.row, []).append(unit)
    chosen = {unit.row for unit in record.units if unit.n in picked}
    near = beside(record, touched)
    return ({row for row, mine in rows.items() if row not in chosen
             and any(unit.n in passed for unit in mine)},
            {row for row, mine in rows.items() if row not in chosen
             and (row in near or _said_of(mine) == VOTE_NOT_ASKED)})


def beside(record: ForgetRequestV1, going: Collection[str]) -> frozenset[str]:
    """The memories that only stand beside the one fact a request asks for: a memory among
    ``going`` tells it, and these tell nothing of it (`BasisV1.apart`). What a vote asks for of
    one is then only somebody or something that the fact names. It stays, and is no choice of a
    question."""
    rows = {unit.row for unit in record.units if unit.item is not None}
    if not rows.intersection(going):
        return frozenset()
    return frozenset(rows.difference(going) - {
        unit.row for unit in record.units if not (unit.basis and unit.basis.apart)})


def staying(record: ForgetRequestV1, taken: Collection[int] | None = None) -> frozenset[str]:
    """The memories a request leaves on purpose, by the votes or by the answer. ``taken``: the
    numbers carried out, those a person confirmed unless given."""
    numbers = _answered(record)[0] if taken is None else taken
    declined, refused = _staying(record, {unit.row for unit in record.units if unit.n in numbers})
    return frozenset(declined | refused)


def carried(record: ForgetRequestV1, view: View, scope: ScopeV1) -> frozenset[int]:
    """The confirmed numbers whose change the store shows, whoever made it."""
    picked, _ = _answered(record)
    units = [unit for unit in record.units if unit.n in picked]
    heads = view.given(scope, [unit.row for unit in units if unit.item is not None])
    texts = dict(view.said([
        span for unit in units if unit.item is None for span in unit.sources]))
    masked = () if record.changed is None else record.changed.withheld

    def stands(unit: UnitV1) -> bool:
        if unit.item is None:
            return not any(_meet(span, masked) or not token_seq(texts.get(span, ""))
                           for span in unit.sources)
        head = heads.get(unit.row)
        if head is None or not head.readable:
            return False
        if unit.item.part == VERSIONS:  # Its current version stays as it is.
            return bool(head.earlier)
        return unit.after != unit.now and (
            _whole(unit) or head.statement_digest == unit.statement_digest)

    return frozenset(picked - {unit.n for unit in units if stands(unit)})


def _said_of(units: Sequence[UnitV1]) -> _Verdict:
    """What the votes said of a memory or a sentence that nothing changed: they asked for some
    change of it, refused every one, left one open, or none was read to the end. A change that
    no rule could offer keeps its votes in its basis: what they called a part of the memory is
    still in it. The refusal a rule gave in place of the readers is none of theirs: they did not
    refuse that change, whatever they said of another one (``rules.by_a_rule``)."""
    ruled = [unit.basis.effect for unit in units if unit.basis and unit.basis.ruled]
    votes = [given for unit in units if not (unit.basis and unit.basis.ruled) and not unread(
        given := unit.votes or (unit.basis.effect if unit.basis else ()))]
    if any(verdict(given) == VOTE_ASKED for given in votes):
        return VOTE_ASKED
    if not all(map(unread, ruled)):
        return UNDECIDED
    if not votes:
        return "unread"
    return VOTE_NOT_ASKED if all(verdict(given) == VOTE_NOT_ASKED for given in votes) else (
        UNDECIDED)


def _by_votes(record: ForgetRequestV1, taken: Collection[int],
              touched: Set[str]) -> Iterator[LeftV1]:
    """What the votes themselves leave open: what most of them asked for and nothing took, what
    they did not settle, and what is left of a memory that went only in part."""
    units = record.units
    picked, _ = _answered(record)
    rows: dict[str, list[UnitV1]] = {}
    for unit in units:
        if unit.item is not None:
            rows.setdefault(unit.row, []).append(unit)
        elif unit.n in picked and unit.n not in taken:
            yield from map(left_span, unit.sources)
        elif (unit.n not in taken and verdict(unit.votes) != VOTE_NOT_ASKED
              and not loses_only_its_words(unit, units, set(taken))):
            yield from LeftOpen.voted(unit.votes, None, unit.sources).left
    near = beside(record, touched)
    for row, mine in rows.items():
        # A person who chose an offered change settled what the votes could not.
        gone = any(unit.n in taken and (_whole(unit) or unit.n in picked) for unit in mine)
        held = row not in near and (
            any(unit.basis and unit.basis.blocked for unit in mine)
            or any(unit.protected and unit.asked for unit in mine))
        tied = row not in near and any(unit.basis and unit.basis.tied for unit in mine)
        if row in touched:
            if not gone and (tied or held):
                yield LeftV1(memory_id=row, tied=tied, protected=not tied)
            elif not gone and _in_part(record, mine, taken):
                yield LeftV1(memory_id=row)
            continue
        said = _said_of(mine)
        if any(unit.n in picked for unit in mine):
            yield LeftV1(memory_id=row)
        elif tied or held:
            yield LeftV1(memory_id=row, tied=tied, protected=not tied)
        elif said != VOTE_NOT_ASKED or any(
                _whole(unit) and unit.remainder_unchecked for unit in mine):
            yield LeftV1(memory_id=row, unread=said == "unread")


def _in_part(record: ForgetRequestV1, units: Sequence[UnitV1], taken: Collection[int]) -> bool:
    """Whether the remaining wording may still tell what was asked."""
    # Removing history leaves today's statement untouched, with its own votes.
    if any(unit.n in taken and unit.change == VERSIONS for unit in units):
        current = [unit for unit in units if unit.change != VERSIONS]
        if current and _said_of(current) != VOTE_NOT_ASKED:
            return True
        # The classifiers read the target alone. A limit or replacement in the full
        # request can explain why the readers declined to remove a match.
        return not (record.limits or record.selects or record.told) and any(
            _whole(unit) and unit.item in record.mentions and (basis := unit.basis)
            and not basis.apart and basis.roles[0] == basis.roles[-1] >= 2
            for unit in current)
    if any(unit.n in taken and unit.basis and not unread(unit.basis.remainder)
           and verdict(unit.basis.remainder) != VOTE_NOT_ASKED for unit in units):
        return True
    # A name or a cut with no details takes all that was asked (forget.decide).
    cut = any(unit.n in taken and not _whole(unit) and unit.change != REWORD
              and not (unit.change == CUT and not unit.details) for unit in units)
    unchecked = any(unit.n in taken and unit.remainder_unchecked for unit in units)
    return any(_whole(unit) and unit.n not in taken and (
        unchecked or cut and verdict(unit.votes) == VOTE_ASKED)
        for unit in units)


def _whole(unit: UnitV1) -> bool:
    return unit.item is not None and unit.item.part == WHOLE


def _meet(span: QuoteSpanV1, others: Iterable[QuoteSpanV1]) -> bool:
    return any(span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
               and other.byte_start < span.byte_end for other in others)
