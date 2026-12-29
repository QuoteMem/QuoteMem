"""The one way a route forgets: the record, numbered units, the votes, one consent.

A route (chat, plugin, MCP, console, an administrator's act) only proposes. `ForgetCore`
takes the proposal of any planner and makes it harmless:

1. `read` writes the record of a request when it is read, before any turn is stored.
2. `settle` turns the proposal into candidates (the memories it names, each read again
   from the store; what the old word shadow would have reached; every row a candidate's dry
   plan would take with it; every row whose only support cites bytes such a plan withholds),
   has the store's owner compute each candidate's dry footprint, lets
   code build numbered units from the stored rows, closes them in the record, and has every
   unit voted with the person's whole message. What every vote called asked is taken through
   one consent the record makes; a row in doubt becomes one line of a question; every other
   row is left and stops nothing.
3. `answer` takes the lines a person picked from the stored question. Later turns pick from
   the record. They do not search again. `dismiss` ends a question nobody answered.
4. `admin` runs an administrator's act on the list the store computes from its own rows.

Nothing here reads a request's words to decide, and nothing here writes a memory: the only
way to storage is ``Owner.carry_out`` with the consent ``Records.consent`` made. A proposal
that names rows nobody asked for, rewordings that differ from the voted text, sentences in
unrelated messages or stale revisions therefore changes nothing: such a row is voted and
left, such a wording is not the consented one, such a sentence is never picked, and such a
revision is refused by the admission.

The word "forgotten" (`Outcome.state`) needs all of: every taken unit is done, no row the
pick called the same fact is left, the store no longer gives a row the request reached (read
again by its id, `told_beside`), and the owner's final scan found nothing readable
(``Carried.complete``). Otherwise the outcome names what still mentions the fact.

Design: ``PLAN.md`` sections 2.4 to 2.6 and 7. Lane ``plans`` owns this module.
"""

from __future__ import annotations

import contextvars
import functools
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Protocol

from quotemem.core.ended_parts import replaced_part
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetRemainV1, RemainKind, TopicSearchV1
from quotemem.core.forget_choice import numbered_reply
from quotemem.core.forget_consent import (
    MAX_CONSENT_ITEMS,
    MAX_CONSENT_SOURCES,
    PART_VERSIONS,
    ItemRef,
)
from quotemem.core.forget_left import user_verb
from quotemem.core.forget_match import asks_name, command_body, given_request
from quotemem.core.forget_parts import MAX_ROWS, TIME
from quotemem.core.forget_parts import Parts as Reading
from quotemem.core.forget_pick import unsaid
from quotemem.core.forget_reword import left_out, reworded_statement, shows, thing_named
from quotemem.core.forget_state import MAX_FORGET_CHAIN, ForgetSeedV1
from quotemem.core.forgotten_names import (
    USER_TIE_PREFIX,
    asked_name,
    gives_name,
    naming_statement,
    tie_of,
    user_tie,
)
from quotemem.core.identity import new_ulid
from quotemem.core.naming_syntax import bare_naming
from quotemem.core.privacy import clause_pieces, naming_value, quote_pieces
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import statement_digest, token_contained, token_seq, token_spans
from quotemem.core.storage_faults import STORAGE_CODES
from quotemem.decide.book import KeptBook
from quotemem.decide.policy import (
    SMALLER,
    Compared,
    RuleName,
    as_votes,
    full,
    half_asked,
    is_refused,
    maybe_asked,
    one_mind,
    unread,
    verdict,
)
from quotemem.decide.policy import beside as marked
from quotemem.decide.typed_call import keeping
from quotemem.forget.account import (
    ASKS,
    FORGOTTEN,
    NOTHING,
    PARTLY,
    Account,
    asking,
    beside,
    close,
)
from quotemem.forget.coverage import (
    Readings,
    carry_details,
    cited_in_full,
    classified_carriers,
    elected_units,
    project,
    tie_carriers,
)
from quotemem.forget.coverage_detail import DetailReadings
from quotemem.forget.decide import still_open
from quotemem.forget.effect import Effect
from quotemem.forget.footprint import Support, left_by
from quotemem.forget.last_offer import (
    leaves_statement,
    one_meant,
    resting,
    unrecorded_words,
    words_units,
)
from quotemem.forget.limits import (
    Limits,
    asked_elsewhere,
    identifying_terms,
    limit_matches,
    limit_texts,
)
from quotemem.forget.lost_in_quotes import settle_lost
from quotemem.forget.request_record import (
    DROP_ASIDE,
    MAX_LINES,
    MAX_RANGES,
    MAX_UNITS,
    NOTHING_OPEN,
    QUESTION_TTL_MS,
    SENTENCE_ONLY,
    UNCHECKED,
    UNFINISHED,
    WHOLE,
    LeftOpen,
    LeftV1,
    QuestionV1,
    TopicProgressV1,
    UnitV1,
    asked_about,
    displayed,
    going,
    left_span,
    searched,
)
from quotemem.forget.retold import supported
from quotemem.forget.rules import (
    TOLD_BESIDE,
    Facts,
    Stored,
    Verdict,
    Votes,
    bound_votes,
    by_a_rule,
    eligible_changes,
    judge,
    may_mean_many,
    rows_refused,
    shows_asked,
    told_words,
)
from quotemem.forget.seams import Carried, Line, Outcome, OutcomeRow, Proposal
from quotemem.forget.source_clauses import source_clauses
from quotemem.forget.told_beside import told_beside
from quotemem.forget.units import (
    Offer,
    asked_entirely,
    asked_in_rest,
    asked_remainders,
    cited_inside,
    cites_cut,
    denied_values,
    effect_key,
    effects,
    lost_words,
    name_group,
    name_taken,
    named_along,
    nameless_beside,
    numbered_alone,
    only_ends,
    only_named_by,
    plan_names,
    plan_without,
    remainder_key,
    rests_on,
    said_exactly,
    said_in_order,
    says_more_often,
    says_no_more,
    selected_rows,
    subtract_spans,
    support_left,
    taken_ranges,
    tells_only,
    things_kept,
    to_confirm,
    votes_of,
    with_old_values,
    without_asking,
    without_names,
    without_old_halves,
)
from quotemem.ingestion.forget_requests import asked_part, bare_tie, whole_referent
from quotemem.service.forget_after import (
    NOTHING_AFTER,
    OWN_DAY,
    STILL_MENTIONS,
    CarriedOut,
    Followed,
    Found,
)
from quotemem.service.forget_complete import (
    MOST_TAKEN,
    Answers,
    Nearby,
    ScopeReader,
    Supplement,
    answered,
    complete,
    preview_names,
    quote_matches,
    unplaced,
    voted_citations,
)
from quotemem.service.forget_lines import (
    answered_beside,
    line_of,
    outcome_row,
    question_lines,
)
from quotemem.service.forget_parts import (
    all_of,
    beside_corrections,
    clauses_apart,
    combined,
    lending_lists,
    list_exceptions,
    list_places,
    may_tell,
    meets,
    name_alone,
    nameless,
    one_end,
    only_names,
    placed,
    quoted_alone,
    selected_by,
    separate_ends,
    sole_value,
    takes_only_a_name,
    told_once,
    told_with,
    undivided,
    word_cuts,
)
from quotemem.service.forget_sentences import (
    AnswerParts,
    Clauses,
    PickedSentences,
    Sentences,
    no_sentences,
    sentence_units,
    whole_answer,
)
from quotemem.service.forget_wordings import (
    Embed,
    named_words,
    part_text,
    unit_wordings,
    wide,
)

if TYPE_CHECKING:
    from quotemem.core.forget_consent import AdminKind, EffectAnswer
    from quotemem.core.forget_state import ForgetRewordV1
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.core.query import ScopeV1
    from quotemem.core.technical_types import ReadKind
    from quotemem.decide.typed_call import Bind, Send, SendReply, SendRequest
    from quotemem.forget.decide import Decision
    from quotemem.forget.request_record import (
        AdminFacts,
        ForgetRequestV1,
        ParsedRequest,
        RecordState,
        SaidV1,
    )
    from quotemem.forget.seams import Judge, Owner, Reach, Records, ReplyState
    from quotemem.forget.units import CandidateRow, Footprint
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_told import Reach as ToldBefore
    from quotemem.store.forget_run import ForgetOwner
    from quotemem.store.writer import Writer

# The record's moves, an item's parts and the answers of a vote, as the seam types spell them.
_READ: Final = "read"
_OPEN: Final = "open"
_DONE: Final = "done"
_KEPT: Final = "kept"
_EXPIRED: Final = "expired"
_FAILED: Final = "failed"
_END_STATES: Final = frozenset({_DONE, _KEPT, _EXPIRED, _FAILED})
_WHOLE_ITEM: Final = "whole"
_REWORD: Final = "reword"
_CUT: Final = "cut"
_NAMES: Final = "names"
_PERSON: Final = "person"
_USER: Final = "user"
_DIRECT: Final = "direct"
_SURFACES: Final = MappingProxyType({"message": "evidence"})
"""The surface of a row left that is a piece of a message (``forget_messages.MESSAGE``)."""
_ACTIVE: Final = "active"
_VOTE_UNSURE: Final = "unsure"
_VOTE_ASKED: Final = "asked"
_PART: Final = "part"
_NOT_ASKED: Final = "not_asked"
_ATTRIBUTE: Final = "attribute"
_VALUE: Final = "value"
_QUOTE_PIECES: Final = 6
"""Pieces of quotes offered in the second round of votes (``ForgetCore._in_messages``)."""
# Reasons a consent for several numbers is tried again one number at a time: a number
# whose plan no longer fits must not hold back the numbers that still do.
_RETRY_REASONS: Final = frozenset({
    "consent_exceeded", "consent_refused", "operation_conflict", "reference_missing",
})
_PASSING: Final = frozenset({
    "provider_unavailable", "authorization_unavailable", "authorization_expired",
    "index_rebuilding", "delivery_busy", "erasure_in_progress", "finalize_pending",
    "extraction_busy", "intent_expired", *STORAGE_CODES,
})
"""Obstacles that pass: another forget runs, the request is out of time, the provider is down,
the disk is full or fails.
The request keeps its record, its votes and its answer, and the same turn sent again goes on
from them. Any other refusal ends it."""
_PIECE_READINGS: Final = 6
"""How often at most a piece and what is left without it are read (``_detail_meant``)."""
_WITH_VALUE: Final = "left:"
"""Names in a vote what a memory says without its pieces but with the selecting value."""
_PARTS_AT_ONCE: Final = 4
"""How many pages of the parts reading are asked at a time."""
QUESTION_PURPOSE: Final = "forget-question"
"""The ``bind`` purpose of a question's reference (the wire's ``choose_ref``)."""
PASSED_OVER: Final = "passed_over"
"""The reason of a row a question showed and the person's answer left as it is."""

type Build = Callable[
    [Sequence[CandidateRow], Mapping[str, Footprint], Sequence[Offer]], tuple[UnitV1, ...]]


type About = Callable[[ScopeV1, Sequence[str], Sequence[str]], Mapping[str, tuple[str, ...]]]
"""Which memories are told of one person alone whom the asked words name: the names they say."""


class Table(Protocol):
    """The decision table (``forget.decide.decide``)."""

    def __call__(self, units: Sequence[UnitV1], *, answerable: bool = True) -> Decision: ...


class Rows(Protocol):
    """The store's rows as candidates. A reader only: it can name a row, never change one."""

    def heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        """Each named memory of the scope that still has a head, current or past."""
        ...

    def said(self, spans: Sequence[QuoteSpanV1]) -> Sequence[tuple[QuoteSpanV1, str]]:
        """Each span of a message that can still be read, with its words."""
        ...

    def sentences(
        self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, tuple[QuoteSpanV1, str]]:
        """The sentence of a message each span stands in, with its place."""
        ...

    def counted(self, spans: Sequence[QuoteSpanV1]) -> tuple[int, int]:
        """How many sentences the spans lie in, and how many messages."""
        ...

    def days(self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, str]:
        """Each known local date, with the time and offset after a space when available."""
        ...

    def pool(self, scope: ScopeV1) -> Sequence[CandidateRow]:
        """Every memory of the scope a read could show: what the reach is computed over."""
        ...

    def given(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        """What the store still gives of these memories, also outside the request's reach."""
        ...


class Parts(Protocol):
    """The parts reading as a proposer of smaller changes (``forget-parts``, bytes frozen).

    For rows a request may be about that nobody offered a smaller change for, it may offer
    a ``cut``: the statement without the part the request names. An offer is voted like any
    other and can stop nothing. A whole offer can identify the sole value by its quote.
    """

    def __call__(
        self, statements: Sequence[str], rows: Sequence[CandidateRow], *, send: Send,
        bind: Bind,
    ) -> Sequence[Offer]: ...


def no_parts(
    statements: Sequence[str], rows: Sequence[CandidateRow], *, send: Send, bind: Bind,
) -> Sequence[Offer]:
    """A core without a parts reading offers no cut of its own."""
    del statements, rows, send, bind
    return ()


class _Heard:
    """A sender that remembers what got no answer, also not when it was asked again."""

    def __init__(self, send: Send) -> None:
        self._send = send
        self._answered: dict[str, bool] = {}

    def __call__(self, request: SendRequest) -> SendReply | None:
        reply = self._send(request)
        self._answered[request.user] = reply is not None or self._answered.get(
            request.user, False)
        return reply

    @property
    def silent(self) -> bool:
        """Whether one of the pages asked for never got an answer."""
        return not all(self._answered.values())


def _all_heard(record: ForgetRequestV1, heard: _Heard) -> None:
    """Let a request that waited for a message go on only once every reader has answered. Nobody
    is shown what it leaves for want of an answer, so it stays as it is, with the votes that
    came."""
    if record.awaited is not None and heard.silent:
        raise QuoteMemError("provider_unavailable", "A reader gave no answer")


class StoredReader(Protocol):
    """What the store's own readers say of a request (``forget.rules.Stored``)."""

    def __call__(self, scope: ScopeV1, statements: Sequence[str], message: str,
                 taken: Sequence[str], told: str) -> Stored:
        """Read for one request.

        Args:
            scope: The request's scope.
            statements: Its asking words where the parse marked them, else nothing.
            message: The whole message it was said in.
            taken: The memories the votes alone would take.
            told: What the message tells as true beside the request, as the parse marked it.
        """
        ...


def no_stored(scope: ScopeV1, statements: Sequence[str], message: str,
              taken: Sequence[str], told: str) -> Stored:
    """No reader: an administration brings its own list, and a test may need none."""
    del scope, statements, message, taken, told
    return Stored()


type SaidWords = Callable[
    [ScopeV1, Sequence[str], str], Mapping[str, tuple[QuoteSpanV1, ...]]]
"""Where words stand in the scope's readable messages, but for one Add
(``StoreRows.standing``)."""


def no_messages(scope: ScopeV1, words: Sequence[str],
                own: str) -> Mapping[str, tuple[QuoteSpanV1, ...]]:
    """A core without the messages offers no words of theirs."""
    del scope, words, own
    return {}


@dataclass(frozen=True, slots=True)
class At:
    """Where a route calls the core. Facts of the call, never read from a message's text."""

    session_id: str
    turn: str
    """The turn that settles or answers: a question it opens is bound to it, and an answer
    in the same turn is no answer."""
    person: bool = False
    """A person reads the reply here and can answer in the same conversation
    (``forget_answers.somebody_there``). A batch, an import or an experiment says no: nothing is
    asked there, what is in doubt is decided and named."""
    evidence: tuple[str, str, int] | None = None
    """Where the turn's message is stored: session, Add, message position. None before the turn
    is stored, and for a direct call."""
    protected: frozenset[str] = frozenset()
    """Memories whose detail the previous question asked the person to identify."""
    refers: str = field(default="", repr=False)
    """A previous assertion resolved by the planner, for the audit in the same turn."""


@dataclass(frozen=True, slots=True)
class Carry:
    """How the owner writes what a record consented to. It can widen nothing.

    A planner's wording object (its vector, support and keywords) is used only for an item
    the consent lets be reworded, and only when its statement is exactly the consented
    after-text. The seeds are the tombstones' words, ``bundles`` by memory for one that also
    tells another fact: what was asked is never told again, the rest of it may be.
    ``enforces`` is the admission time of the forget an act stands for; ``requests`` are the
    names of the requests it serves.
    """

    wordings: tuple[ForgetRewordV1, ...] = ()
    seed: ForgetSeedV1 | None = None
    bundles: Mapping[str, ForgetSeedV1] = field(default_factory=dict[str, "ForgetSeedV1"])
    naming: ForgetSeedV1 | None = None
    enforces: int | None = None
    requests: tuple[ContentBindingDigest, ...] = ()


_NO_HINTS: Final = Carry()


@dataclass(frozen=True, slots=True)
class _Ran:
    """What the consents of one call carried out, by unit number."""

    done: frozenset[int] = frozenset()
    refused: Mapping[int, str] = field(default_factory=dict[int, str])
    """Numbers not carried out, each with its reason code; storage is unchanged for them."""
    receipts: tuple[str, ...] = ()
    complete: bool = True
    withheld: tuple[QuoteSpanV1, ...] = ()
    followed: Followed = field(default_factory=Followed)
    """What the steps after it found (``service.forget_after``)."""
    before_cut: Mapping[str, CandidateRow] = field(
        default_factory=dict[str, "CandidateRow"], repr=False)
    """Names and supports before a cut removes them, used only for this receipt."""


def _whole(unit: UnitV1) -> bool:
    """Whether the unit takes all of its row: a memory with every version, or a sentence."""
    return unit.item is None or unit.item.part == _WHOLE_ITEM


def _inside(piece: QuoteSpanV1, quote: QuoteSpanV1) -> bool:
    return (piece.evidence_id == quote.evidence_id and quote.byte_start <= piece.byte_start
            and piece.byte_end <= quote.byte_end)


def _shared_piece(
    request: str, quote: QuoteSpanV1, text: str, support: QuoteSpanV1,
) -> QuoteSpanV1 | None:
    """A peer owns one end. The request repeats the rest except for one interior gap."""
    if support == quote or not _inside(support, quote):
        return None
    if support.byte_end == quote.byte_end:
        start, end = quote.byte_start, support.byte_start
    elif support.byte_start == quote.byte_start:
        start, end = support.byte_end, quote.byte_end
    else:
        return None
    raw = text.encode()
    if len(raw) != quote.byte_end - quote.byte_start:
        return None
    try:
        fragment = raw[start - quote.byte_start:end - quote.byte_start].decode()
    except UnicodeDecodeError:
        return None
    gap = _interior_gap(fragment, request)
    if gap is None:
        return None
    left, right = gap
    return QuoteSpanV1(evidence_id=quote.evidence_id,
                       byte_start=start + len(fragment[:left].encode()),
                       byte_end=start + len(fragment[:right].encode()))


def _interior_gap(fragment: str, request: str) -> tuple[int, int] | None:
    """Which characters interrupt an exact repetition in this clause?"""
    spans = token_spans(fragment, original=True)
    tokens = [word for word, _, _ in spans]
    asked = token_seq(request)
    if len(tokens) < 3 or token_contained(fragment, request):
        return None
    # The repeated words must agree on both sides of the gap. Reject
    # repeated boundaries that would give it two possible placements.
    ends = [i for i, word in enumerate(asked) if word == tokens[-1]]
    if len(ends) != 1 or tokens[0] not in asked[:ends[0]]:
        return None
    end_at = ends[0]
    first = max(i for i in range(end_at) if asked[i] == tokens[0])
    repeated = asked[first:end_at + 1]
    gap = len(tokens) - len(repeated)
    if gap <= 0:
        return None
    pos = next((i for i, word in enumerate(repeated) if tokens[i] != word), len(repeated))
    if (pos == len(repeated) or tokens[pos + gap:] != repeated[pos:]
            or tokens[pos - 1] == tokens[pos + gap - 1]):
        return None
    return spans[pos][1], spans[pos + gap - 1][2]


def _source_pieces(
    request: str, units: Sequence[UnitV1], rows: Mapping[str, CandidateRow], taken: Set[int],
    words: Sequence[QuoteSpanV1] = (), votes: Votes = MappingProxyType({}),
    named: Sequence[str] = (),
) -> tuple[UnitV1, ...]:
    """A vote for a detail cannot take the rest of its quote by another number."""
    details = [(unit, rows[unit.row]) for unit in units if unit.n in taken
               and not unit.protected and unit.change == _CUT and unit.after and unit.sources
               and unit.row in rows]
    placements = [(u, part) for u in units if u.change == _CUT and not u.protected
                  and _VOTE_ASKED in votes.get((u.n, u.row), u.votes)
                  for part in u.sources if part in words]
    asides = [(u, rows[u.row]) for u in units if u.change == DROP_ASIDE and u.sources
              and u.row in rows and u.after]
    kept = [(u.row, q) for u in units if u.n not in taken and _whole(u) and u.row in rows
            for q in rows[u.row].quotes] if asides else []

    def aside_bytes(change: UnitV1, source: CandidateRow,
                    part: QuoteSpanV1) -> tuple[QuoteSpanV1, ...]:
        """Subtract the other quotations together, including any inside the old clause."""
        for q, text in zip(source.quotes, source.quote_texts, strict=False):
            if not _inside(part, q) or len(text.encode()) != q.byte_end - q.byte_start:
                continue
            raw = text.encode()
            held = [peer for key, peer in kept if key != source.memory_id and peer != q
                    and meets(peer, (part,))]
            # When a correction quotes both versions, the old sentence
            # with an additional detail belongs to the new wording.
            old = [t for u in units if u.n == change.n and _whole(u) and u.row in rows
                   and u.row != change.row for t in rows[u.row].quote_texts if t]
            try:
                fragment = raw[part.byte_start - q.byte_start:part.byte_end - q.byte_start].decode()
            except UnicodeDecodeError:
                return (part,)
            for low, high in clause_pieces(fragment):
                clause = fragment.encode()[low:high].decode()
                if (not token_contained(clause, request)
                        and any(_interior_gap(clause, prior) for prior in old)):
                    held.append(part.model_copy(update={"byte_start": part.byte_start + low,
                                                        "byte_end": part.byte_start + high}))
            left, _ = quote_pieces(part, held)
            return tuple(s for s in left if token_seq(
                raw[s.byte_start - q.byte_start:s.byte_end - q.byte_start].decode(errors="ignore")))
        return (part,)

    def repeated(original: CandidateRow, source: CandidateRow,
                 span: QuoteSpanV1) -> list[QuoteSpanV1]:
        """Keep the placement of each literal repetition, including one without its own row."""
        targets = [terms for t in original.quote_texts if (terms := token_seq(t))]
        result: list[QuoteSpanV1] = []
        for q, text in zip(source.quotes, source.quote_texts, strict=False):
            raw = text.encode()
            if not _inside(span, q) or len(raw) != q.byte_end - q.byte_start:
                continue
            # A statement may be introduced or followed by unrelated words.
            # Only its own tokens recur, not necessarily the clause boundaries.
            tokens = token_spans(text, original=True)
            sequence = [word for word, _, _ in tokens]
            sentences = request_sentences(text)
            for target in targets:
                for i, word in enumerate(sequence):
                    if word != target[0] or sequence[i:i + len(target)] != target:
                        continue
                    left, right = tokens[i][1], tokens[i + len(target) - 1][2]
                    if not any(low <= left and right <= high for low, high in sentences):
                        continue
                    result.append(q.model_copy(update={
                        "byte_start": q.byte_start + len(text[:left].encode()),
                        "byte_end": q.byte_start + len(text[:right].encode())}))
            for start, end in clause_pieces(text):
                if any(token_seq(raw[start:end].decode()) == token_seq(t) for t in named):
                    result.append(q.model_copy(update={"byte_start": q.byte_start + start,
                                                       "byte_end": q.byte_start + end}))
        return result

    def correction(original: CandidateRow, span: QuoteSpanV1) -> tuple[QuoteSpanV1, ...]:
        # The old memory can also cite its correction. Its footprint there
        # cannot consume the sentence which tells the new fact.
        if meets(span, original.quotes):
            return (span,)
        for change, source in asides:
            if not any(_inside(span, q) for q in source.quotes):
                continue
            if any(_inside(part, span) for part in change.sources):
                parts = (*change.sources, *words, *repeated(original, source, span))
                return tuple(s for part in parts
                             if _inside(part, span) for s in aside_bytes(change, source, part))
        return (span,)

    def pieces(unit: UnitV1) -> tuple[QuoteSpanV1, ...]:
        if unit.n not in taken or unit.protected or not unit.sources:
            return unit.sources
        if unit.change == DROP_ASIDE and unit.row in rows:
            return tuple(s for part in unit.sources
                         for s in aside_bytes(unit, rows[unit.row], part))
        if not _whole(unit):
            return unit.sources
        if unit.item is None:
            # The same detail can have a second vote as part of a longer sentence.
            # Keep independent occurrences and all the selected details in each.
            found: list[QuoteSpanV1] = []
            for span in unit.sources:
                cuts = [part for change, source in details
                        for part in change.sources if _inside(part, span)
                        and any(_inside(part, q) for q in source.quotes)]
                found.extend(cuts or [span])
            return tuple(dict.fromkeys(found))
        row = rows.get(unit.row)
        if asides and row is not None and row.quotes:
            limited = tuple(dict.fromkeys(p for s in unit.sources for p in correction(row, s)))
            if limited != unit.sources:
                return limited
        if row is None or len(row.quotes) != 1 or not row.quote_texts:
            return unit.sources
        quote = row.quotes[0]
        if not all(_inside(s, quote) for s in unit.sources):
            return unit.sources
        # A separate identity quoted inside the kept part of a rewording
        # may leave List. Its words still introduce the retained fact.
        for change, source in details:
            if (any(_inside(quote, q) for q in source.quotes)
                    and not meets(quote, change.sources)
                    and any(token_contained(name, change.after or "")
                            and token_contained(name, row.quote_texts[0])
                            for name in row.names)):
                return ()
        peers = [u for u in units if u.n not in taken and u.row != unit.row and _whole(u)
                 and u.row in rows and quote in rows[u.row].quotes]
        # Subtracting another memory's support before locating a detail can
        # leave just that detail visible. Require both placements to agree.
        placed = [part for u, part in placements if u.row == unit.row and _inside(part, quote)
                  and (any(_inside(part, s) for s in unit.sources)
                       or peers and not meets(part, unit.sources))]
        # A second number can name the same value on the same quote.
        if not placed and row.names:
            raw = row.quote_texts[0].encode()
            placed = [part for u, part in placements if u.row in rows
                      and one_mind(votes.get((u.n, u.row), u.votes), _VOTE_ASKED, _PART)
                      and quote in rows[u.row].quotes and _inside(part, quote)
                      and any(_inside(part, s) for s in unit.sources)
                      and raw[part.byte_start - quote.byte_start:part.byte_end - quote.byte_start]
                      in (name.encode() for name in row.names)]
        if (not placed and peers and unit.sources == (quote,)
                and not any(u.change == _CUT and u.row == unit.row for u in units)):
            placed = [part for peer in peers for span in peer.sources
                      if (part := _shared_piece(request, quote, row.quote_texts[0], span))]
        if placed and all(span == placed[0] for span in placed):
            return (placed[0],)
        return unit.sources

    return tuple(unit.model_copy(update={"sources": cut, "exact_sources": True})
                 if (cut := pieces(unit)) != unit.sources else unit for unit in units)


def as_lines(numbers: Sequence[int], units: Sequence[UnitV1]) -> list[tuple[int, ...]]:
    """``numbers`` as the lines a question offers. The memories that lose one name together
    are of one bearer: the line that takes them whole takes all of them, too."""
    named = {unit.row: unit.n for unit in units if unit.change == _REWORD}
    lines: dict[tuple[str, int], list[int]] = {}
    for n in numbers:
        of = {named.get(unit.row) for unit in units if unit.n == n and _whole(unit)}
        one = next(iter(of)) if len(of) == 1 else None
        lines.setdefault(("line", n) if one is None else ("bearer", one), []).append(n)
    return [tuple(line) for line in lines.values()]


def _covering(lines: Sequence[tuple[int, ...]], units: Sequence[UnitV1],
              room: int) -> Sequence[tuple[int, ...]]:
    """As many of ``lines`` as there is ``room`` for: each memory gets a line before any of
    them gets another."""
    if len(lines) <= room:
        return lines
    turn = Counter[str]()
    ranked: list[tuple[int, tuple[int, ...]]] = []
    for line in lines:
        rows = {unit.row for unit in units if unit.n in line}
        ranked.append((min(turn[row] for row in rows), line))
        turn.update(rows)
    return [line for _, line in sorted(ranked, key=lambda pair: pair[0])[:room]]


def _reason(unit: UnitV1) -> str:
    """Why a unit was left, preserving the decision before a narrower rereading."""
    if unit.basis and unit.basis.tied:
        return "tied"
    if (unit.basis and unit.basis.blocked) or (unit.protected and unit.asked):
        return "protected"
    if not unit.votes:
        return "no_vote"
    if verdict(unit.votes) == _NOT_ASKED:
        return _NOT_ASKED
    for answer in (_VOTE_UNSURE, _PART):
        if answer in unit.votes:
            return answer
    return _VOTE_UNSURE if _NOT_ASKED in unit.votes else "not_taken"


def _bearers(row: CandidateRow) -> frozenset[str]:
    """Whom a row is about beside the user."""
    return frozenset({row.entity_id, *row.about} - {_USER, ""})


def says_given(pool: Iterable[CandidateRow], asked: Iterable[str]) -> frozenset[str]:
    """The memories of one person each that say the name the words ``asked`` give ("the name
    Omar", "Omar"). A reader may call them mere identity, yet they are what the request means."""
    given = [found.given if (found := given_request(text)) and found.given else text
             for text in asked]
    return frozenset(
        row.memory_id for row in pool if len(_bearers(row)) == 1
        and any(shows(row.statement, name) and any(shows(name, one) for one in given)
                for name in (*row.names, *row.labels)))


def same_name(rows: Iterable[CandidateRow], pool: Iterable[CandidateRow]) -> dict[str, str]:
    """The memories of ``pool`` that say the name of somebody whom one of ``rows`` names so,
    each with that name. A request for the name is about each of them, also where its search
    passed one over."""
    borne = {(who, name) for row in rows if len(_bearers(row)) == 1 for who in _bearers(row)
             for name in (*row.names, *row.labels) if shows(row.statement, name)}
    return {row.memory_id: name for row in pool for who, name in sorted(borne)
            if who in _bearers(row) and shows(row.statement, name)}


def _shares_name(name: str, text: str, span: QuoteSpanV1, support: Set[QuoteSpanV1]) -> bool:
    """Does this citation share bytes of the name itself with the changed fact?"""
    wanted = token_seq(name)
    spans = token_spans(text, original=True)
    tokens = [word for word, _, _ in spans]
    for i in range(len(tokens) - len(wanted) + 1):
        if tokens[i:i + len(wanted)] != wanted:
            continue
        for _, lo, hi in spans[i:i + len(wanted)]:
            start = span.byte_start + len(text[:lo].encode())
            end = span.byte_start + len(text[:hi].encode())
            if any(q.evidence_id == span.evidence_id and q.byte_start < end
                   and start < q.byte_end for q in support):
                return True
    return False


def _before_edit(span: QuoteSpanV1, original: CandidateRow) -> str:
    """Read a blanked citation only where the original evidence covers every byte."""
    data = bytearray()
    quotes = zip(original.quotes, original.quote_texts, strict=False)
    for source, text in sorted(quotes, key=lambda pair: pair[0].byte_start):
        if source.evidence_id != span.evidence_id or not text:
            continue
        start = max(span.byte_start, source.byte_start)
        end = min(span.byte_end, source.byte_end)
        if start >= end:
            continue
        raw = text.encode()
        if len(raw) != source.byte_end - source.byte_start:
            return ""
        part = raw[start - source.byte_start : end - source.byte_start]
        offset = start - span.byte_start
        if offset > len(data) or not part.startswith(data[offset : offset + len(part)]):
            return ""
        data[offset : offset + len(part)] = part
    if len(data) != span.byte_end - span.byte_start:
        return ""
    try:
        return data.decode()
    except UnicodeDecodeError:
        return ""


def _cut_name(unit: UnitV1, row: CandidateRow, original: CandidateRow,
              support: Set[QuoteSpanV1]) -> bool:
    """Does the surviving memory still give a name from the very bytes being cut?"""
    for name in row.names:
        if (not token_contained(name, row.statement) or not token_contained(name, unit.now or "")
                or token_contained(name, unit.after or "")):
            continue
        known = any(token_seq(other) == token_seq(name) for other in original.names)
        for span, quote in zip(row.quotes, row.quote_texts, strict=False):
            text = quote or _before_edit(span, original)
            for cut in unit.sources:
                if cut.evidence_id != span.evidence_id:
                    continue
                start = max(cut.byte_start, span.byte_start)
                end = min(cut.byte_end, span.byte_end)
                if start < end:
                    piece = text.encode()[start - span.byte_start:end - span.byte_start]
                    covered = piece.decode(errors="ignore")
                    # A separately supported fact can give the name in its own right.
                    # The whole row's support omits the parts assigned to other facts.
                    if span not in original.quotes and span not in support:
                        if token_seq(covered) != token_seq(text):
                            continue
                        if (support and token_seq(text) != token_seq(name)
                                and not _shares_name(name, text, span, support)):
                            continue
                    if token_seq(covered) == token_seq(name) or (
                            known and token_contained(name, covered)):
                        return True
    return False


@dataclass(frozen=True, slots=True)
class _Meant:
    """What a request that selects memories by a value wants of one that shows it."""

    pieces: frozenset[tuple[int, int]]
    """The details most votes asked for by themselves."""
    settled: bool
    """More votes asked for a piece than for what is left without it, and none is missing."""


def _standing(
    units: Sequence[UnitV1], closed: Sequence[UnitV1], going: Set[int],
    votes: Mapping[str, Sequence[EffectAnswer]], settled: Set[str], open_: Set[str],
) -> set[tuple[int, str]]:
    """The units of ``closed`` beside which something stays that most votes asked for.

    "Forgotten" is said over what stays, not over what went. Of a memory that lost a detail
    these are its other details and what it says without any; of one that nothing changed, the
    memory. A detail that most votes refused is none of it, nor is the rest of a memory of
    which a piece was meant (``settled``). Where that is undecided (``open_``) the rest is.
    """
    def most(key: str) -> bool:
        return verdict(votes.get(key, ())) == _VOTE_ASKED

    changed = {unit.row for unit in closed if unit.n in going}
    found = {(unit.n, unit.row) for unit in closed if _whole(unit) and unit.item is not None
             and unit.row not in changed and most(effect_key(unit))}
    for unit in closed:
        if unit.n not in going or not unit.details:
            continue
        apart = (piece for piece in units if piece.row == unit.row and len(piece.details) == 1
                 and all(piece.details[0][1] <= low or high <= piece.details[0][0]
                         for low, high in unit.details))
        if unit.row in open_ or unit.row not in settled and (
                most(remainder_key(unit.row)) or any(most(effect_key(piece)) for piece in apart)):
            found.add((unit.n, unit.row))
    return found


def _first_asked(
    pairs: Iterable[tuple[UnitV1, UnitV1]], pieces: Sequence[UnitV1],
    goes: Collection[tuple[int, str]], along: Collection[str],
) -> Iterator[UnitV1]:
    """The changes that go, each with the bytes it asked for before anything narrowed them. The
    name of a sentence is its first place, which a narrower one does not keep. The memories that
    go ``along`` with another one had a number of their own (``units.named_along``)."""
    sentences = [unit for unit in pieces if unit.item is None and (unit.n, unit.row) in goes]
    for asked, _ in pairs:
        if (asked.n, asked.row) in goes or asked.row in along or asked.item is None and any(
                unit.n == asked.n and subtract_spans(unit.sources, asked.sources)
                != subtract_spans(unit.sources, ()) for unit in sentences):
            yield asked


def _namesakes(rows: Iterable[CandidateRow]) -> set[str]:
    """The rows about people who share a name. Which of them is meant is never settled by a
    majority."""
    about = [(row, {row.entity_id, *row.about} - {USER, ""}) for row in rows]
    shared = {entity for row, mine in about for other, others in about
              if mine and others and not mine & others
              and {name.casefold() for name in row.names} & {
                  name.casefold() for name in other.names}
              for entity in mine | others}
    return {row.memory_id for row, mine in about if mine & shared}


def _of_several(rows: Iterable[CandidateRow]) -> set[str]:
    """The rows in doubt of a request for a name that tell of different people or things. The
    name of each fits the request ("the name of my colleague", with two of them), and which one
    is meant is never settled by a majority either."""
    about = {row.memory_id: _bearers(row) for row in rows}
    return {row for row, mine in about.items() if mine and any(
        other and not mine & other for other in about.values())}


def _reach_bound(record: ForgetRequestV1) -> int | None:
    """The store's receive order when a person's request was read; None when it is not
    known, and for an administrator's act, which brings its own list."""
    received = record.said.received_seq
    return received if record.origin == _PERSON and received > 0 else None


def _unread(places: Sequence[QuoteSpanV1], extra: Supplement) -> tuple[QuoteSpanV1, ...]:
    """The ``places`` that no pick was shown and no vote on what stands near the request settled."""
    settled = set(
        span for unit in extra.reviewed if unit.item is None and verdict(
            extra.answers.get(effect_key(unit), ())) in (_VOTE_ASKED, _NOT_ASKED)
        for span in unit.sources)
    return tuple(place for place in places if place not in settled)


def _rounds(units: Sequence[UnitV1], numbers: Sequence[int]) -> Iterator[tuple[int, ...]]:
    """Keep whole numbers together. Each consent has room for the request's own words."""
    wanted = tuple(dict.fromkeys(numbers))
    groups: dict[int, list[UnitV1]] = {n: [] for n in wanted}
    for unit in units:
        if unit.n in groups:
            groups[unit.n].append(unit)
    # Each store write can include the first chain of memories and their citations.
    quoted = sorted((len(u.sources) for g in groups.values() for u in g if u.item),
                    reverse=True)
    room = max(0, MOST_TAKEN - sum(quoted[:MAX_FORGET_CHAIN // 2]))
    page: list[int] = []
    items = spans = sentences = 0
    for number, group in groups.items():
        add = sum(unit.item is not None for unit in group)
        size = sum(len(unit.sources) for unit in group)
        alone = sum(len(unit.sources) for unit in group if unit.item is None)
        limit = room if items or add else MOST_TAKEN
        if page and (items + add > MAX_CONSENT_ITEMS or
                     spans + size > MAX_CONSENT_SOURCES - MAX_RANGES or
                     sentences + alone > limit):
            yield tuple(page)
            page = []
            items = spans = sentences = 0
        page.append(number)
        items += add
        spans += size
        sentences += alone
    if page:
        yield tuple(page)


def _progress(topic: TopicProgressV1 | None, pool: Mapping[str, CandidateRow],
              named: Iterable[str], beside: TopicSearchV1 | None = None, *,
              unmatched: bool = False) -> TopicProgressV1 | None:
    """How far a request was searched: its ``topic`` without the memories it ``named``, and what
    the search for its other words (``beside``) left.

    A vote or an answer can leave a named memory where it is. The next request in the same words
    reads it again.
    """
    if topic is not None:
        again = {pool[key].revision_id for key in named if key in pool}
        topic = topic.model_copy(update={
            "revisions": tuple(key for key in topic.revisions if key not in again)})
    if unmatched:
        topic = (topic or TopicProgressV1()).model_copy(update={"unplaced": True})
    return searched(topic, beside)


def _told_before(row: CandidateRow, told_by: int | None) -> bool:
    """Whether the person's own newest telling of a row was received by ``told_by``. A row
    with no telling of the person's own, and any row when the bound is unknown, passes."""
    return told_by is None or row.received_seq is None or row.received_seq <= told_by


def under_words(embed: Embed, record: ForgetRequestV1, units: Sequence[UnitV1],
                carry: Carry) -> Carry:
    """``carry`` with the tombstones no route brought, under the person's own words.

    It is the one place for every route and for an answer too: a forget of a part or of a
    sentence goes under the words and what they took; a memory that also tells another fact,
    under the words alone; and a request for a name, or for all of who it names, also
    remembers that name. The words a route brought say which name a new wording lost, too.
    """
    words = named_words(record)
    if carry.seed is not None and (lost := part_text(carry.seed.statement, [
            unit for unit in units if unit.change == _REWORD])):
        carry = replace(carry, seed=carry.seed.model_copy(update={"statement": lost}))
    part = None if carry.seed is not None else part_text(words, units)
    bundles = wide(units) - carry.bundles.keys() if words else frozenset[str]()
    name = None if carry.naming is not None or not record.whole else asked_name(
        words, [unit.now for unit in units if unit.now])
    naming = None if name is None else naming_statement(name)
    texts = [text for text in (words if bundles or naming else None, part) if text]
    if not texts:
        return carry
    space, vectors = embed(texts)
    of = dict(zip(texts, vectors, strict=True))

    def seed(text: str, under: str, entity_id: str = USER) -> ForgetSeedV1:
        return ForgetSeedV1(statement=text, embedding=list(of[under]), embedding_space=space,
                            entity_id=entity_id)

    return replace(
        carry, seed=seed(part, part) if part else carry.seed,
        bundles={**carry.bundles, **{memory: seed(words, words) for memory in bundles}},
        naming=seed(naming, words, new_ulid()) if naming else carry.naming)


def _own_commands(record: ForgetRequestV1, phrases: Sequence[str]) -> set[tuple[str, ...]]:
    """The request's command as token sequences: its asking words that say more than what they
    name. Words that are the thing itself ("Mira") are no command."""
    named = {tuple(token_seq(phrase)) for phrase in phrases}
    return {tokens for words in asked_words(record) if (tokens := tuple(token_seq(words)))
            not in named and any(token_contained(phrase, words) for phrase in phrases)}


def _told_beside(record: ForgetRequestV1, units: Sequence[UnitV1]) -> tuple[UnitV1, ...]:
    """What the parse says the person tells beside the request, as one more thing to vote on.

    "Forget my old lunch break, half past twelve.": read as telling the new time, those words
    would stay in the message after "forgotten". The unit is no part of the record: its votes
    only say whether the words were asked for with the rest. None without a unit to take.
    """
    told = told_words(record).strip()
    if not told or not units:
        return ()
    place = QuoteSpanV1(evidence_id="0" * 26, byte_start=0, byte_end=1)
    last = max(unit.n for unit in units)
    return sentence_units(((place, told),), last + 1) if last < MAX_UNITS else ()


def asked_words(record: ForgetRequestV1) -> tuple[str, ...]:
    """The asking words of a record, cut from its stored message by the parse's byte ranges.

    The whole message when the parse marked no range. Nothing for an ended record: its
    words are gone.
    """
    if record.words is None:
        return ()
    raw = record.words.encode("utf-8")
    cut = [raw[start:end].decode("utf-8", errors="ignore").strip()
           for start, end in record.asked if 0 <= start < end <= len(raw)]
    return tuple(text for text in cut if text) or (record.words,)


def _selecting(record: ForgetRequestV1) -> tuple[str, ...]:
    """The words that select memories or limit what may go."""
    raw = (record.words or "").encode("utf-8")
    return tuple(raw[start:end].decode("utf-8", errors="ignore")
                 for start, end in (*record.selects, *record.limits)
                 if 0 <= start < end <= len(raw))


def _shows_all(row: CandidateRow, values: Sequence[str]) -> bool:
    """Does the memory contain every term of each value?"""
    told = content_terms(" ".join((row.statement, *row.quote_texts)))
    return all(content_terms(value) <= told for value in values)


def _beside_target(
    words: str, named: tuple[int, int], siblings: Sequence[tuple[int, int]],
) -> tuple[tuple[int, int], ...]:
    """Other clauses of the same sentence repeating the target's subject."""
    raw = words.encode()
    low, high = named
    terms = content_terms(raw[low:high].decode(errors="ignore"))
    # Other objects of this same reading may repeat the subject. Splitting
    # their searches must not turn either into a limit on the other.
    outside = bytearray(raw)
    for a, b in siblings:
        if 0 <= a < b <= len(raw):
            outside[a:b] = b" " * (b - a)
    first = len(raw[:low].decode(errors="ignore"))
    last = len(raw[:high].decode(errors="ignore"))
    for start, end in request_sentences(words):
        if start <= first < last <= end:
            pieces = clause_pieces(words, start, end)
            if any(a <= low < high <= b for a, b in pieces):
                return tuple((a, b) for a, b in pieces if (b <= low or high <= a)
                             and terms & content_terms(outside[a:b].decode()))
    return ()


def _retained_alternative(unit: UnitV1, target: str, limit: str, cited: str,
                          *earlier: str) -> bool:
    """An old value and its replacement can have the same qualifying words.

    Only the stored correction can establish that distinction. Require the
    entire replacement to remain and the removal to be the qualified target
    in both the assertion and its original words.
    """
    if unit.change != DROP_ASIDE or not target or not unit.after:
        return False
    now, left = token_seq(unit.now or ""), token_seq(unit.after)
    words, named = token_seq(limit), token_seq(target)
    if not named or token_contained(target, unit.after):
        return False
    for i in range(1, len(words)):
        kept = " ".join(words[i:])
        gone = words[:i] + named
        # A correction can also retire the earlier assertion of the old
        # value. Only the exact aside may share words with the limit.
        quotes = [token_seq(q) for q in (cited, *earlier)]
        # The old assertion may be identical except at the value,
        # including when the two values share part of their spelling.
        previous = [left[:j] + named + left[j + len(words[i:]):]
                    for j in range(len(left)) if left[j:j + len(words[i:])] == words[i:]]
        if (not token_contained(kept, unit.after)
                or quotes.count(gone) != 1
                or any(q != gone and q not in previous and (
                    not token_contained(target, " ".join(q)) or set(q) & set(words))
                       for q in quotes)):
            continue
        if any(now == left[:at] + gone + left[at:] for at in range(len(left) + 1)):
            return True
    return False


def _checked_build(build: Build, still_tells: Set[str]) -> Build:
    """Exclude rejected wordings before grouping offers and from automatic corrections."""
    def checked(rows: Sequence[CandidateRow], footprints: Mapping[str, Footprint],
                offers: Sequence[Offer]) -> tuple[UnitV1, ...]:
        units = build(rows, footprints, [o for o in offers if o.after not in still_tells])
        rejected = {u.n for u in units if u.after in still_tells}
        return tuple(u for u in units if u.n not in rejected)

    return checked


def _whole_only(units: Sequence[UnitV1], selected: Set[str]) -> tuple[UnitV1, ...]:
    """The units, with each selected memory as one whole: no smaller change of it is offered, and
    the older value it replaced goes by its own votes, not as the smaller choice beside it."""
    if not selected:
        return tuple(units)
    return tuple(unit if unit.followed_by not in selected else unit.model_copy(
        update={"followed_by": None}) for unit in units
        if unit.row not in selected or _whole(unit))


def _only_mentioned(row: CandidateRow, candidates: Iterable[CandidateRow]) -> bool:
    """Whether a memory is about somebody or something that a candidate only mentions.

    "Anna is my new neighbour" quotes a piece of "I met my new neighbour Anna yesterday" and
    is about Anna; the meeting is the user's. No finder reaches it by the words or the bytes
    they share: only a proposal that names it makes it a candidate.
    """
    if len(row.quotes) != 1:
        return False
    piece, = row.quotes
    return any(
        row.entity_id in other.about and row.entity_id not in (_USER, other.entity_id) and any(
            whole.evidence_id == piece.evidence_id and whole != piece
            and whole.byte_start <= piece.byte_start and piece.byte_end <= whole.byte_end
            for whole in other.quotes)
        for other in candidates)


def _nothing_before(act: CarriedOut) -> None:
    del act


_KINDS: Final[Mapping[str, RemainKind]] = {
    "tied": "tied", "protected": "protected", UNCHECKED: "unchecked", "bundled": "bundled"}


def remain_of(row: OutcomeRow) -> ForgetRemainV1:
    """What an outcome names as left, as the reply and the record spell it. A row that is no
    memory has its surface in ``change`` and its id in ``revision_id``."""
    surface = ("evidence" if row.message else "memory" if row.memory_id
               else _SURFACES.get(row.change, row.change))
    return ForgetRemainV1(
        surface=surface, row_ref=row.message or row.memory_id or row.revision_id,
        kind=_KINDS.get(row.reason or "", "readable"))


def offered_rows(record: ForgetRequestV1) -> frozenset[str]:
    """The memories a request offers a change of: its votes say whether they tell what it asks."""
    return frozenset(unit.row for unit in record.units if unit.item is not None)


def places_of(row: OutcomeRow) -> tuple[LeftV1, ...]:
    """Where a named row stands: a memory, or the sentence or the message that tells it."""
    if row.memory_id:
        return (LeftV1(memory_id=row.memory_id, own_day=row.reason == OWN_DAY),)
    if row.span is not None:
        return (left_span(row.span, unread=row.reason == UNCHECKED),)
    return () if row.message is None else (LeftV1(evidence_id=row.message),)


def _by_the_search(record: ForgetRequestV1, taken: Collection[int], found: Found) -> LeftOpen:
    """What the search for the asked words found, with how far a refusal reaches there. Where
    nothing went, a refused sentence that says more than the asked words settles nothing about
    them: the search tells the two apart (`Completion.remaining`)."""
    left = [(row, place) for row in found.left for place in places_of(row)]
    return LeftOpen(
        tuple(place for _, place in left), found.stop,
        () if taken or record.answer else tuple(
            place for row, place in left if not row.memory_id and row.reason != _NOT_ASKED),
        tuple(place for row, place in left if row.reason == _NOT_ASKED))


def _still_shown(record: ForgetRequestV1, goes: Collection[int]) -> tuple[OutcomeRow, ...]:
    """The memories the numbers ``goes`` leave whole that show the asked name or value itself.
    They still give it to a reader: the votes on each decide what the account says of it."""
    if record.admin_kind is not None:
        return ()
    words = asked_words(record)
    changed = {unit.row for unit in record.units if unit.n in goes}
    first: dict[str, UnitV1] = {}
    for unit in record.units:
        if unit.item is not None and unit.row not in changed and shows_asked(
                unit.now or "", words):
            first.setdefault(unit.row, unit)
    return tuple(outcome_row(unit, STILL_MENTIONS) for unit in first.values())


def _told(record: ForgetRequestV1, account: Account, outcome: Outcome,
          rows: Mapping[tuple[str | None, object], OutcomeRow],
          taken: Collection[int]) -> Outcome:
    """``outcome`` with what the account says, each place left under the row that names it. A
    memory that lost words is shown as it reads now."""
    units = record.units
    first: dict[str, UnitV1] = {}
    for unit in units:
        first.setdefault(unit.row, unit)
    retained = {unit.row: unit.after for unit in units
                if unit.n in taken and unit.after}

    def mention(place: LeftV1) -> OutcomeRow:
        reason = STILL_MENTIONS if place.kind == "readable" else place.kind
        unit = first.get(place.memory_id) if place.memory_id else next((
            unit for unit in units if unit.item is None and place.span in unit.sources), None)
        found = rows.get((place.memory_id, place.span or place.evidence_id))
        row = found if unit is None else outcome_row(unit)
        if unit is not None and found is not None and found.revision_id:
            # The version that tells it.
            row = replace(outcome_row(unit), revision_id=found.revision_id)
        if row is None:
            row = OutcomeRow(0, place.memory_id or "", "", _WHOLE_ITEM if place.memory_id
                             else SENTENCE_ONLY)
        if row.memory_id in retained:
            row = replace(row, statement=retained[row.memory_id])
        return replace(row, reason=reason, message=place.evidence_id, span=place.span)

    return replace(
        outcome, state=account.reply(bool(record.units or record.question)), account=account,
        mentions=tuple(map(mention, account.left)))


class ForgetCore:
    """Settle, answer and administer forget requests for one workspace.

    Args:
        records: The request records and the one maker of a consent (lane ``record``).
        owner: The store's forget owner: dry footprints and the carry-out (lane ``owner``).
        judge: The effect vote over offered rows (lane ``votes``).
        reach: The rows the old word shadow would have hidden, as candidates (lane ``reads``).
        rows: The store's rows as candidates.
        build: The unit builder (``forget.units.build_units``).
        table: The decision table (``forget.decide.decide``).
        clock: The trusted millisecond clock.
        sentences: The pick over nominated sentences; without one none is withheld.
        answer_parts: Which bytes of an answer in other words tell what it picked.
        parts: The parts reading that offers cuts for rows nobody offered a smaller change
            for; without one such a row can only go whole or stay.
        clauses: The bytes of a sentence that tell what was asked, where a memory quotes the
            same sentence for a fact of its own; without it a sentence goes whole.
        about: The memories told of one person alone whom the asked words name
            (``StatementForget.who_about``): where the whole memory does not say the name, it
            stands beside it for every vote.
        after: What follows every carry-out (``service.forget_after``): the one place.
        before: What those steps need read before the write; it is handed to them as it is.
        embed: Embeds the texts the units leave (``service.forget_wordings``); without one only
            a wording a planner already embedded can be written.
        votes_kept: Where the votes of a request, by its id, are kept while it runs.
        support: What the chosen changes of a request leave of the citations of memories that
            stay, where only a reader can say that it still tells them.
    """

    def __init__(
        self, *, records: Records, owner: Owner, judge: Judge, reach: Reach, rows: Rows,
        build: Build, table: Table, clock: Callable[[], int],
        sentences: Sentences = no_sentences, parts: Parts = no_parts,
        embed: Embed | None = None,
        answer_parts: AnswerParts = whole_answer, stored: StoredReader = no_stored,
        after: Callable[[CarriedOut], Followed] = NOTHING_AFTER,
        clauses: Clauses | None = None, about: About | None = None,
        review: Callable[[ScopeV1, str], Sequence[QuoteSpanV1]] | None = None,
        before: Callable[[CarriedOut], object] = _nothing_before,
        messages: SaidWords = no_messages,
        reader: ScopeReader | None = None, nearby: Nearby | None = None,
        handled: Callable[[ScopeV1, str, ForgetRequestV1, Outcome], None] | None = None,
        votes_kept: Callable[[ScopeV1, str], KeptBook] | None = None,
        support: Callable[[ScopeV1, ForgetRequestV1, Sequence[int]],
                          Sequence[Support]] | None = None,
    ) -> None:
        self._reader, self._nearby, self._handled = reader, nearby, handled
        self._votes_kept = votes_kept
        self._support = support
        self._embed = embed
        self._messages = messages
        self._about = about
        self._review = review
        self._clauses = clauses
        self._after, self._before = after, before
        self._stored = stored
        self._records, self._owner, self._judge = records, owner, judge
        self._parts = parts
        self._reach, self._rows, self._build, self._table = reach, rows, build, table
        self._clock, self._sentences = clock, sentences
        self._answer_parts = answer_parts

    # The four moves ---------------------------------------------------------------------
    def reaching(self, reach: ToldBefore) -> ForgetCore:
        """This core for a request that reaches only what was told before it."""
        from quotemem.service.forget_rows import ReachedRows

        core = copy(self)
        core._rows = ReachedRows(self._rows, reach)
        if core._reader:
            core._reader = replace(core._reader, reach=reach)
        return core

    def continuing(self, after: int | None, nearby: Nearby) -> ForgetCore:
        """Bind retrieval and any prior receipt to this turn only."""
        core = copy(self)
        if core._reader:
            core._reader = replace(core._reader, after=after)
            core._nearby = nearby
        return core

    def read(self, scope: ScopeV1, said: SaidV1, words: str, parse: ParsedRequest, *,
             principal: str, session: str, turn: str) -> str:
        """Record a request that was just read; its record id.

        A resend, a second prepare and the tagged Add of the same turn find the same record.
        """
        if (parse and not parse.limits and not parse.whole and not parse.told
                and len(parse.named) == 1
                and not asked_elsewhere(words, parse.named[0], parse.asked)
                and (apart := _beside_target(words, parse.named[0], parse.siblings))):
            parse = parse.model_copy(update={"limits": apart[:MAX_RANGES]})
        if (parse and said.route == "chat" and not parse.named and not parse.told
                and not parse.siblings and len(parse.asked) == 1):
            # An unsplit chat object can include a new assertion after the
            # requested words. Exclude that sibling only from the source mask.
            # The full request still binds the record and goes to the voters.
            start, stop = parse.asked[0]
            raw = words.encode()[start:stop]
            text = raw.decode(errors="ignore")
            target = asked_part(text)
            if (target and target != text.strip() and raw.startswith(target.encode())
                    and len(raw) == stop - start and text.encode() == raw):
                parse = parse.model_copy(update={
                    "siblings": ((start + len(target.encode()), stop),)})
        return self._records.open_request(scope, said, words, parse, principal=principal,
                                          session=session, turn=turn)

    def settle(self, scope: ScopeV1, grant: PrincipalGrant, record_id: str,
               proposal: Proposal, *, send: Send, bind: Bind, at: At,
               carry: Carry = _NO_HINTS, preview: bool = False) -> Outcome:
        """Build units, vote, take what every vote asked for, ask or report the rest.

        With ``preview`` nothing is taken: what every vote asked for is shown as one line the
        person confirms (``QuestionV1.preview``), and the rows in doubt are listed as left.
        When the votes allow nothing, the rows in doubt are asked about as ever.

        A record that ended answers again with what it kept and does nothing. One whose
        question stands shows the same question. One already judged (a resend, a crash
        after the votes) is not searched or voted again: it goes on from its stored votes. One
        that stopped in between asks no reader again who has answered (`_keeping`).
        """
        record = self._record(scope, record_id)
        if record.state in _END_STATES:
            going(record)
            return self._ended(record)
        if record.state == _OPEN:
            return self._standing(scope, record)
        if record.state == _READ:
            answerable = self._answerable(record, at)
            core = self
            if proposal.still_tells:
                core = copy(self)
                core._build = _checked_build(self._build, proposal.still_tells)
            with self._keeping(scope, record):
                record = core._close(scope, record, proposal, send=send, bind=bind,
                                     alone=not answerable, protected=at.protected,
                                     choosing=answerable)
        if proposal.refers:
            at = replace(at, refers=proposal.refers)
        selects = not proposal.naming and bool(proposal.selects or record.selects)
        several = not proposal.naming and proposal.all_of
        if preview:
            return self._preview(scope, record, at, send=send, bind=bind, selects=selects,
                                 several=several, itself=frozenset(proposal.itself))
        return self._decide(scope, grant, record, at, carry, send=send, bind=bind,
                            selects=selects, several=several)

    def offer(self, scope: ScopeV1, record_id: str, *, offered: tuple[str, ...],
              bind: Bind, at: At) -> Outcome:
        """Ask about the reader's choices, falling back to a single grounded match.

        An unsettled sentence never takes anything without the person's answer.
        """
        record = self._record(scope, record_id)
        if record.state in _END_STATES:
            going(record)
            return self._ended(record)
        if record.state == _OPEN:
            return self._standing(scope, record)
        if record.state == _READ:
            told_by = _reach_bound(record)
            pool = {row.memory_id: row for row in self._rows.pool(scope)
                    if _told_before(row, told_by)}
            units = self._last_offer(
                scope, record, self._phrases(record), list(pool.values()), (),
                nominated=tuple(pool[mid] for mid in offered if mid in pool))
            prior = {key: pool[key].quotes if key in pool else () for key in at.protected}
            choices = self._bounded_by(record, units, prior=prior, rows=pool,
                                       choosing=self._answerable(record, at))
            projected, ballots = self._choices(
                record, pool, choices, {(unit.n, unit.row): unit.votes for unit in units})
            self._records.close_units(scope, record.id, projected, ())
            self._records.record_votes(scope, record.id, ballots)
            record = self._record(scope, record.id)
        decision = self._settled_for(record, at)
        question = self._question(scope, record, decision, at, bind) if (
            decision.ask and self._answerable(record, at)) else None
        return self._close_out(scope, record, _Ran(), at, question=question)

    def answer(self, scope: ScopeV1, grant: PrincipalGrant, record_id: str, turn: str,
               text: str, *, send: Send, bind: Bind, at: At,
               carry: Carry = _NO_HINTS) -> Outcome:
        """Carry out the lines an answer picked from the stored question (`read_answer`).

        A turn about something else ends the question and is ordinary talk (``consumed``
        False).
        """
        picked = self.read_answer(scope, record_id, turn, text, send=send, bind=bind, at=at)
        record = self._record(scope, record_id)
        if not picked or record.state != _OPEN:
            return replace(self._standing(scope, record) if record.state == _OPEN
                           else self._ended(record), consumed=picked is not None)
        with self._accepted(scope, record, picked):
            ran = self._run(scope, grant, record, picked, at.session_id, carry)
            # A memory that somebody else took is gone, as the answer asked.
            gone = self._gone(scope, record, ran.refused)
            return self._close_out(scope, record, replace(ran, refused={
                n: why for n, why in ran.refused.items() if n not in gone}), at, question=None)

    def read_answer(self, scope: ScopeV1, record_id: str, turn: str, text: str, *,
                    send: Send, bind: Bind, at: At) -> tuple[int, ...] | None:
        """The numbers a turn takes from the stored question: the one reading of an answer, on
        every route.

        A number needs no model call to be read. The readers find the lines that other words
        name (`_named`), and those take what their numbers take. Where they agree on none, the
        same lines wait again, as long as they can be shown. What the picked lines leave of the
        citations of other memories is read here too (`_supported`).

        Returns:
            The numbers of the picked lines. () when it picked nothing: the lines wait again,
            or the request has ended. None for a turn about something else, and where no
            question waited for one. The request has ended then, too, unless a later message
            took the question while this one was read.

        Raises:
            QuoteMemError: ``provider_unavailable`` when no model answers what the words name.
        """
        picked = self._records.answer(scope, record_id, turn, text)
        record = self._record(scope, record_id)
        if picked or record.state != _OPEN:
            if picked and record.state == _OPEN:
                self._supported(scope, record, picked, send=send, bind=bind)
            return picked
        if picked is None:
            if self._records.held(scope, record_id, turn) is None:
                return None
            lines = self._named(scope, record, text, send=send, bind=bind)
            held = self._records.held(scope, record_id, turn)
            if held is None:
                return None
            if not held.unread:
                picked = held.numbers  # The turn was read twice at once: its first reading stands.
            elif lines is not None:
                picked = self._records.name(scope, record_id, turn, lines)
            if picked:
                # An answer belongs to its request: the words of it that tell what was taken are
                # on the record before any list is made from it, and go with the request's own.
                self._records.place_answer(scope, record_id, at.evidence, self._answer_parts((
                    *asked_words(record), *(unit.now for unit in record.units if (
                        unit.n in picked and unit.now is not None))), text))
                self._supported(scope, self._record(scope, record_id), picked,
                                send=send, bind=bind)
                return picked
            record = self._record(scope, record_id)
        if record.answer is None or not record.answer.again:
            self._close_out(scope, record, _Ran(), at, question=None)
        elif not self._shows(scope, record):
            self._end(scope, record, _EXPIRED, record.taken, record.receipt)
        return picked

    def _shows(self, scope: ScopeV1, record: ForgetRequestV1) -> bool:
        """Whether the question of a record can be shown again: it waits, and each of its lines
        still does what it said."""
        return record.waits(self._clock()) and all(
            line.stands for line in self._lines(scope, record, record.question))

    def _gone(self, scope: ScopeV1, record: ForgetRequestV1,
              numbers: Collection[int]) -> frozenset[int]:
        """Of these numbers, those of which nothing can be read any more."""
        units = [unit for unit in record.units if unit.n in numbers]
        heads = self._rows.given(scope, [unit.row for unit in units if unit.item is not None])
        return frozenset(numbers) - {unit.n for unit in units if (
            (head := heads.get(unit.row)) is not None and head.readable
            if unit.item is not None else self._rows.said(unit.sources))}

    def link(self, scope: ScopeV1, turns: Mapping[str, tuple[str, str, int]],
             ) -> tuple[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]], ...]:
        """An Add's turns are stored: turn to its session, Add and message position. The
        records they asked or answered, each with its own words as stored now."""
        return self._records.link_turns(scope, turns)

    def dismiss(self, scope: ScopeV1, record_id: str) -> Outcome:
        """The person went on without answering: the question ends and takes nothing more.

        What was carried out before the question stays done. A record without a standing
        question is left as it is.
        """
        record = self._record(scope, record_id)
        if record.state == _OPEN:
            self._end(scope, record, _DONE if record.taken else _KEPT, record.taken,
                      record.receipt)
            record = self._record(scope, record_id)
        return replace(self._ended(record), consumed=False)

    def admin(self, scope: ScopeV1, grant: PrincipalGrant, kind: AdminKind,
              facts: AdminFacts, *, session_id: str, carry: Carry = _NO_HINTS) -> Outcome:
        """An administrator's act: the store computes the list from rows.

        The caller names candidates; the store keeps only what its rows prove for the kind.
        No vote is taken and no question is asked. ``seed`` is the tombstone sentences go
        under when no memory goes with them, and ``enforces`` the time of the forget the act
        enforces again.
        """
        with self._records.administering(scope) as listed:
            consent = listed(kind, facts)
            if not consent.items and not consent.sources:
                return Outcome(record_id=consent.request, state="nothing")
            record_id = consent.request.rpartition(":")[2]
            carried = self._owner.carry_out(
                scope, grant, session_id=session_id, consent=consent, seed=carry.seed,
                enforces=carry.enforces, naming=carry.naming, requests=carry.requests)
            done = tuple(OutcomeRow(n=0, memory_id=item.memory_id, revision_id=item.revision_id,
                                    change=item.part) for item in carried.done)
            left = tuple(OutcomeRow(n=0, memory_id=item.memory_id, revision_id=item.revision_id,
                                    change=item.part, reason=why)
                         for item, why in carried.refused)
            followed = self._followed(scope, grant, record_id, session_id, (1,) if done else (),
                                      carried.receipts)
            state: ReplyState = "failed" if left and not done and not carried.withheld else (
                FORGOTTEN if carried.complete and not left and followed.clean else PARTLY)
            # The act is over: its record keeps the receipt and no list.
            self._records.end(
                scope, record_id, _FAILED if state == _FAILED else _DONE,
                (1,) if done else (), carried.receipts[-1] if carried.receipts else None)
        sentences, messages = self._rows.counted(carried.withheld)
        return Outcome(record_id=consent.request, state=state, done=done, left=left,
                       mentions=followed.left, receipts=carried.receipts, followed=followed,
                       account=Account(FORGOTTEN if state == FORGOTTEN else PARTLY if done
                                       or carried.withheld else NOTHING,
                                       followed.stop, carried.changed, sentences,
                                       messages=messages))

    # Units and votes --------------------------------------------------------------------
    @contextmanager
    def _keeping(self, scope: ScopeV1, record: ForgetRequestV1) -> Iterator[None]:
        """Keep each reader's votes until the request has stored what they came to."""
        if self._votes_kept is None:
            yield
            return
        book = self._votes_kept(scope, record.id)
        with keeping(book, scope.scope_id):
            yield
        book.finish(scope.scope_id)

    def _supported(self, scope: ScopeV1, record: ForgetRequestV1, numbers: Sequence[int], *,
                   send: Send, bind: Bind) -> ForgetRequestV1:
        """The record once readers have said which memories that stay are still told by the
        words that ``numbers`` leave of their citations. None is asked where the words show it,
        and a memory they do not find there keeps its citation (``footprint.settle``)."""
        checks = self._support(scope, record, numbers) if self._support and numbers else ()
        if not checks:
            return record
        heard = _Heard(send)
        with self._keeping(scope, record):
            if found := supported(checks, send=heard, bind=bind):
                self._records.keep_supported(scope, record.id, found)
            _all_heard(record, heard)
        return self._record(scope, record.id)

    def _record(self, scope: ScopeV1, record_id: str) -> ForgetRequestV1:
        record = self._records.load(scope, record_id)
        if record is None or record.scope_id != scope.scope_id:
            raise QuoteMemError("reference_missing", "No such forget request in this scope")
        return record

    def _close(self, scope: ScopeV1, record: ForgetRequestV1, proposal: Proposal, *,
               send: Send, bind: Bind, alone: bool = False,
               protected: frozenset[str] = frozenset(),
               choosing: bool = False) -> ForgetRequestV1:
        """Close the record's units from a proposal and store every unit's votes.

        ``alone``: nobody is there to answer a question. Most votes then decide about a row still
        in doubt (``units.without_asking``). ``choosing``: the person can pick a line of a
        question (`_bounded_by`).
        """
        statements = (proposal.refers,) if proposal.refers else asked_words(record)
        send = heard = _Heard(send)
        # A reading can recognise a limit without locating it. The rest
        # of the message might be only a salutation. Do not guess.
        unresolved = proposal.keeps and not record.limits
        pool = {row.memory_id: row for row in self._rows.pool(scope)}
        prior = {key: pool[key].quotes if key in pool else () for key in protected}
        if (not proposal.offered and len(proposal.people) < 2 and not proposal.naming
                and not (record.limits or record.selects or proposal.selects or proposal.refers)):
            proposal = self._referents(proposal, self._phrases(record), pool)
        if self._reader and not (proposal.people or proposal.offered or proposal.naming
                                 or record.limits or record.selects or proposal.keeps):
            people = self._matching_people(record, pool.values())
            if len(people) > 1:
                proposal = replace(proposal, people=people)

        def ask_which(apart: tuple[UnitV1, ...]) -> ForgetRequestV1:
            """Only the person can decide who or which was meant."""
            alternatives = self._bounded(apart)
            choices = self._bounded_by(record, alternatives, prior=prior, unresolved=unresolved,
                                       rows=pool, choosing=choosing)
            projected, _ = self._choices(record, pool, choices, {})
            if alone:
                projected = tuple(u.model_copy(update={
                    "basis": u.basis.model_copy(update={"blocked": True})})
                    if u.basis else u for u in projected)
            within = {(unit.n, unit.row) for unit in alternatives}
            self._records.close_units(
                scope, record.id, projected, (), LeftOpen.of(
                    (unit for unit in apart if (unit.n, unit.row) not in within), unread=True),
                unseen=proposal.unseen, topic=_progress(
                    proposal.topic, pool, (row.memory_id for row in proposal.rows),
                    TopicSearchV1.quiet(len(proposal.judged), len(proposal.past))))
            self._records.record_votes(scope, record.id, {})
            return self._record(scope, record.id)

        if apart := self._apart(scope, proposal, pool):
            return ask_which(apart)
        told_by = _reach_bound(record)
        rows = self._candidates(scope, proposal, statements, pool, told_by)
        # A limit the memories place holds what says its words (`_protected`) and nothing else.
        # Any other holds the request to the smaller changes the votes agree on.
        keeps = proposal.keeps or bool(record.limits)
        matches = limit_matches(record, {key: row.statement for key, row in pool.items()
                                         if row.readable}) if record.limits else []
        witnesses: Mapping[str, CandidateRow] = self._rows.heads(scope, matches) if matches else {}
        limits = Limits.of(record, (
            row.statement for key in matches if (row := witnesses.get(key)) is not None
            and row.readable and _told_before(row, told_by)))
        only_asked = keeps and not limits.placed
        whole_person = proposal.all_of and not only_asked and not proposal.naming and (
            proposal.kind in ("entity", "tie") or proposal.kind is None and record.whole)
        # The store can tie a memory to this person alone even when the pick missed it.
        whose = (self._about(scope, list(pool if whole_person else rows), statements)
                 if proposal.all_of and self._about else dict[str, tuple[str, ...]]())
        if whole_person and (missing := [mid for mid in whose if mid in pool and mid not in rows]):
            for mid, row in self._rows.heads(scope, missing).items():
                if mid in whose and _told_before(row, told_by):
                    rows.setdefault(mid, row)
        # A sentence goes with the rows it tells, among those the planner itself named; the
        # rows only the old shadow reached are no reason to ask a second pick.
        named = {*(row.memory_id for row in proposal.rows), *proposal.same_fact,
                 *(offer.memory_id for offer in proposal.offers)}
        passed_over, nameless = frozenset[str](), list[Offer]()
        if proposal.naming:
            # The pick found nothing by the name alone. Where two people bear it, no reader
            # can say who was meant.
            phrases = self._phrases(record)
            if not named and len(phrases) == 1 and not (
                    keeps or record.selects or proposal.selects or record.told
                    or proposal.refers) and (
                    shared := self._shared_name(scope, proposal, phrases[0], pool, told_by)):
                return ask_which(shared)
            given = says_given(pool.values(), statements)
            same = same_name([*(rows[mid] for mid in named if mid in rows),
                              *(pool[mid] for mid in given)], pool.values())
            for mid, row in self._rows.heads(scope, sorted(same.keys() - rows.keys())).items():
                if _told_before(row, told_by):
                    rows[mid] = row
            found = same.keys() & rows.keys() - named
            passed_over = frozenset(found - given)
            nameless = [
                Offer(mid, _REWORD, told[0], name_group(rows[mid])) for mid in rows if mid in found
                if (told := reworded_statement(rows[mid].statement, names={}, values=[same[mid]],
                                               apposed=True)) is not None]
            named |= found
        reached = frozenset(memory_id for memory_id, row in rows.items()
                            if memory_id not in named and row.lifecycle == _ACTIVE)
        picked = self._sentences(statements, proposal.sentences, tuple(
            row for row in rows.values() if row.memory_id in named),
            picked=proposal.picked).within(
            proposal.sentences) if proposal.sentences else PickedSentences()
        words = self._rows.said(proposal.words) if proposal.words else ()
        retold = {row: self._rows.said(spans) for row, spans in picked.of_row.items()}
        footprints = self._footprints(scope, rows, picked.of_row)
        self._cited(scope, rows, footprints, pool, picked, told_by)
        planned = {name for memory_id, footprint in footprints.items()
                   for name in plan_names(footprint) if name != memory_id}
        tellers = {} if keeps or proposal.naming or proposal.kind == _NAMES else {
            memory_id: teller for memory_id, teller in only_named_by(rows, pool).items()
            if memory_id not in planned | protected}
        # A planner's cut is one detail among others: "in Ventnor" found by its words must not
        # leave "with Rufina" without a line. Any other change of a row stands by itself.
        offers = [placed(offer, rows[offer.memory_id].statement) for offer in (
            *proposal.offers, *nameless) if offer.memory_id in rows]
        offered = {offer.memory_id for offer in offers if not offer.details}
        # A row only the reach, a chain or withheld bytes brought needs no reading of its own.
        bare = [row for row in rows.values() if row.memory_id in named
                and row.memory_id not in offered and row.readable]
        silent, sole = set[str](), set[str]()
        once: Mapping[str, Reading] = {}
        if bare and statements:
            # A cut the parts reading offers is one more line to vote on. It names a row
            # that is already a candidate, or it is dropped.
            parts, silent = self._read_parts(statements, bare, send=send, bind=bind)
            if (not only_asked and not proposal.naming and proposal.kind == "entity"
                    and proposal.all_of and len(rows) == len(parts) == 1 and not silent
                    and sole_value(bare[0], parts[0])):
                # The only value is the entire requested object. With no other detail,
                # the original whole votes decide whether this assignment goes.
                quoted = tuple(text for _, text in self._rows.said(parts[0].sources))
                if len(quoted) == 1 and quoted == self._phrases(record):
                    sole.add(parts[0].memory_id)
            once = told_once(parts)
            parts = [offer for offer in parts if offer.change != WHOLE]
            said = {(offer.memory_id, offer.after) for offer in parts}
            offers = [*(offer for offer in offers
                        if (offer.memory_id, offer.after) not in said), *parts]
        # Words a planner found inside a memory's quote are a change of that memory.
        told = word_cuts(tuple(rows.values()), offers, words, set(proposal.same_fact))
        offers += told.offers
        # The parts reading found no smaller change in a row it read: the row is about them.
        read = {row.memory_id for row in bare} - silent if statements else set[str]()
        unclear = set(told.doubt) - read
        only_named, kept_things = frozenset[str](), frozenset[str]()
        bare_names = frozenset[str]()
        gives_name = frozenset[str]()
        if proposal.naming:
            offers = without_names(tuple(rows.values()), offers)
            names_only = proposal.kind == _NAMES or not proposal.same_fact
            # A rewrite can remove a stored name even when its row carries no label.
            # Check the name against the original statement before trusting the rewrite.
            rewrites = {offer.memory_id: rows[offer.memory_id].statement for offer in offers
                        if offer.change == _REWORD and rows[offer.memory_id].readable}
            forms = (self._about(scope, list(rewrites), list(rewrites.values()))
                     if names_only and rewrites and self._about else dict[str, tuple[str, ...]]())
            things, bare_names, only_named = things_kept(
                [replace(row, names=(*row.names, *forms[mid])) if mid in forms else row
                 for mid, row in rows.items() if mid in named], offers, tuple(pool.values()),
                names_only=names_only, asked=statements)
            mine = {offer.memory_id for offer in things}
            offers = [*(offer for offer in offers if not (
                (offer.memory_id in mine and offer.change in (_REWORD, _CUT))
                or (offer.memory_id in bare_names and offer.change == _REWORD))), *things]
            if any(asks_name(text) for text in statements):
                # Replacing the bearer by a tie still gives the very name asked for.
                offers = [offer for offer in offers if not (
                    offer.change == _REWORD and offer.after
                    and (name := naming_value(offer.after)) is not None
                    and name == naming_value(rows[offer.memory_id].statement)
                    and name in rows[offer.memory_id].names
                    and len(_bearers(rows[offer.memory_id])) == 1)]
            offers = name_alone([rows[mid] for mid in rows if mid in named], offers)
            kept_things = frozenset(offer.memory_id for offer in things if offer.thing)
            # A planner may have worded such a memory itself.
            gives_name = kept_things | {
                offer.memory_id for offer in offers if offer.change == _REWORD
                and offer.after == thing_named(rows[offer.memory_id].statement)}
            unclear |= bare_names
        if proposal.selects and not proposal.naming:
            # The words say which memories are meant: the page decides, read or not.
            silent.clear()
            unclear.clear()
        if not proposal.naming and (record.whole or proposal.kind != _NAMES):
            # Asked for somebody, a memory without the name alone still tells of them: it goes
            # whole, or the person is asked.
            offers = [offer for offer in offers
                      if not takes_only_a_name(offer, rows[offer.memory_id], statements)]
        if not keeps:
            # "Forget that my children attend Oakfield Primary." says all the person ever said of
            # it: no smaller change of that memory was meant.
            wanted = " ".join(statements)
            offers = [offer for offer in offers if offer.change != _CUT or not (
                texts := rows[offer.memory_id].quote_texts) or not says_no_more(
                " ".join(texts), wanted) or any(says_more_often(text, wanted) for text in texts)]
        parted = {offer.memory_id for offer in offers if offer.details}
        exceptions = list_exceptions(
            offers, " ".join(self._phrases(record)), limit_texts(record)[0]
        ) if len(record.limits) == len(record.named) == 1 else {}
        # Members named together to stay need their own refusals.
        survivors = {key: plan.kept for key, plan in exceptions.items() if len(plan.kept) > 1}
        targets = self._phrases(record) if survivors else ()
        offers = [piece for offer in offers for piece in undivided(
            offer, rows[offer.memory_id], targets if offer.memory_id in survivors
            and set(offer.details) <= survivors[offer.memory_id] else statements)]
        # The request holds together all that these memories list: "apples and pears".
        all_named = parted - {offer.memory_id for offer in offers}
        listed = set[str]() if keeps or proposal.naming else proposal.listed_in(rows)
        # A memory of that person alone still tells of them without their name.
        selected = listed | whose.keys() if whole_person and not keeps else listed
        # A request stating the entire quoted ending selects that memory whole.
        # The earlier fact then stands on its own votes, including any omitted details.
        if not keeps:
            selected = selected | {
                row.memory_id for row in rows.values()
                if row.readable and row.replaces and len(row.quote_texts) == 1
                and all(token_seq(context) == token_seq(row.quote_texts[0])
                        for _, context in row.around)
                and may_tell(row.quote_texts[0], row.statement, guess=True)
                and row.quote_texts[0] and any(token_contained(row.quote_texts[0], text)
                                               for text in statements)
                and all(old in rows and rows[old].readable and only_ends(
                    row.statement, rows[old].statement, quote=row.quote_texts[0])
                        for old in row.replaces)}
        silent -= selected
        unclear -= selected
        built = _whole_only(
            self._build(tuple(rows.values()), footprints, tuple(offers)), selected)
        # A sentence that is all a named memory quotes, and that it says too, is that memory's:
        # by itself it would leave the memory stating what its quote no longer shows. A piece of
        # a longer quote goes by itself, also when the memory quoting it stays.
        stated = [row for row in rows.values() if row.readable and row.memory_id in named]
        built = denied_values(built, rows, pool, lambda ids: {
            mid: row for mid, row in self._rows.heads(scope, ids).items()
            if _told_before(row, told_by)})
        phrases = (proposal.refers,) if proposal.refers else self._phrases(record)
        alone_told = self._own_clauses(scope, statements, phrases, pool, [
            piece for span, text in picked.alone for piece in (
                clauses_apart(span, text, stated) if any(
                    all_of(span, text, row) and may_tell(row.statement, text, guess=True)
                    for row in stated) else ((span, text),))])
        sentences = beside_corrections((*alone_told, *told.alone), built, rows)
        every = (*built, *with_old_values(sentence_units(
            sentences, 1 + max((unit.n for unit in built), default=0)),
            built, rows, lambda spans: " ".join(text for _, text in self._rows.said(spans))))
        every = numbered_alone(every, said_exactly(
            rows.values(), (*statements, record.words or "")))
        # Only the store can confirm an exact match for sealed review bytes.
        target = named_words(record) if proposal.review else ""
        matched = self._review(scope, target) if self._review and target else ()
        # No number without a match: it would be another unit's, which then went without votes.
        review = 1 + max((unit.n for unit in every), default=0) if matched else 0
        reviewed = None
        if review:
            reviewed = UnitV1(
                n=review, item=None, change=SENTENCE_ONLY, now=None,
                statement_digest=statement_digest(record.words or ""),
                sources=tuple(dict.fromkeys(matched)))
            every = (*every, reviewed)
        # A limit or a selector ("the old one") can mean the old half.
        every = without_old_halves(every, rows, "" if keeps or record.selects else (
            proposal.refers or " ".join(self._phrases(record))))
        # All named rows share the same votes and protection checks. Only the writes page.
        units = every
        selecting = _selecting(record)
        by = selected_by(offers, rows, selecting)
        # The votes still see every detail, but only possible changes get a place in the record.
        eligible = eligible_changes(units, by, selecting)
        if not only_asked and not may_mean_many(proposal.kind):
            # "The year of my August concert" asks for a detail: no vote on one selects a row.
            by = dict[str, frozenset[tuple[int, int]]]()
        numbered = {unit.row for unit in units}
        mentions = tuple(
            ItemRef(memory_id=memory_id, revision_id=rows[memory_id].revision_id, part=_WHOLE_ITEM)
            for memory_id in dict.fromkeys((
                *proposal.same_fact, *sorted(silent | unclear)))
            if memory_id in rows and memory_id in numbered)
        if proposal.kind == _ATTRIBUTE and proposal.same_fact:
            # A separate name sourced solely from the asked relationship still reads.
            # Report it without granting a vote or permission to take it.
            asked_rows = [rows[mid] for mid in proposal.same_fact if mid in rows]
            left = (ItemRef(memory_id=mid, revision_id=row.revision_id, part=_WHOLE_ITEM)
                    for mid, row in pool.items() if mid not in rows and row.readable
                    and row.names and _told_before(row, told_by)
                    and (name := naming_value(row.statement)) in row.names
                    and row.quote_texts == (name,)
                    and _only_mentioned(row, (other for other in asked_rows
                                               if name in other.names)))
            mentions = (*mentions, *left)
        asking = record.words or ""
        if proposal.refers:
            asking = f"{asking.strip().rstrip('.。!！')}: {proposal.refers}"
        beside = _told_beside(record, units)
        own = frozenset[str]() if only_asked else frozenset(proposal.itself)
        empty = frozenset(offer.memory_id for offer in offers if offer.empty)
        # Such a request asks for memories, by a value it says or by a topic, not for a piece.
        many = may_mean_many(proposal.kind) and not only_asked and not proposal.naming
        limited = many and bool(record.selects)
        topic: bool = many and (record.whole or proposal.all_of)
        # Only the words that name the thing: what the request says to keep is no part of them.
        # One sentence without a command, as a page or a tool sends it, names the thing itself.
        single = sum(len(request_sentences(text)) for text in statements) == 1
        named_whole = self._phrases(record) or (statements if single else ())
        asked = " ".join((_USER, *named_whole))
        # A name with "and" in it can be taken for two. The asking words have it in one piece.
        as_said = named_whole + (asked_words(record) if record.asked else ())
        # A row whose pieces no reading offered has shown nothing of what else it tells.
        read_apart = {unit.row for unit in units if unit.details}
        own_or_apart = set[str]() if only_asked or proposal.naming else (
            read_apart | own) & rows.keys()
        told_whole = frozenset(memory_id for memory_id in own_or_apart
                               if says_no_more(rows[memory_id].statement, asked)
                               and not says_more_often(rows[memory_id].statement, asked))
        if not proposal.naming and not proposal.selects and (record.named or not keeps):
            told_whole |= {row.memory_id for row in rows.values()
                           if row.readable and tells_only(row.statement, named_whole)}
        # Said in another form of its verb. That may be another fact, so what a cut leaves is
        # still asked about, and one refusal of it is enough.
        in_forms = frozenset(memory_id for memory_id in own_or_apart - told_whole
                             if said_in_order(rows[memory_id].statement, as_said))
        # The whole memory alone, never a piece: measured live, a name beside a piece turned
        # votes that refused it, and every rule that keeps a memory rests on a refusal.
        names = {effect_key(unit): whose[unit.row] for unit in (*units, *beside)
                 if unit.row in whose and _whole(unit)}
        bare_names_here = {mid for mid in kept_things if not only_asked and all(
            any(token_seq(command_body(text) or text) == token_seq(name)
                for name in rows[mid].names) for text in statements)}
        shown = effects((*units, *beside), names=bare_names_here)
        separate_parts = {(o.memory_id, place) for o in offers for place in o.separate} if (
            proposal.kind == _ATTRIBUTE and not proposal.all_of and len(named_whole) == 1
        ) else set[tuple[str, tuple[int, int]]]()
        # The memory that places a limit need not be the only one that says it: another can tell
        # what must stay in words of its own. So no whole memory goes on two votes.
        whole_ids = {effect_key(u) for u in units if _whole(u)} if keeps else set[str]()
        answers: Mapping[str, tuple[EffectAnswer, ...]] = self._answers(
            asking, shown, send=send, bind=bind, needed=alone, names=names, limited=whole_ids)
        in_forms -= {row for row in in_forms if _NOT_ASKED in answers.get(remainder_key(row), ())}
        told_whole |= in_forms
        target = " ".join(self._phrases(record)) if record.named and not (
            only_asked or proposal.selects or record.selects or proposal.naming) else ""
        members: dict[tuple[int, str], str] = {}
        if target and proposal.all_of:
            planned = {(o.memory_id, o.after, o.sources) for o in proposal.offers if o.sources}
            singles = [u for u in units if len(u.details) == 1 and len(u.sources) == 1
                       and u.row in rows and len(rows[u.row].people) > 1]
            quotes = dict(self._rows.said(tuple(u.sources[0] for u in singles))) if singles else {}
            for unit in singles:
                name = quotes.get(unit.sources[0], "")
                if (any(name in person for person in rows[unit.row].people)
                        and (not token_contained(name, target)
                             or (unit.row, unit.after, unit.sources) in planned)):
                    members[unit.n, unit.row] = name
        rendered = {(o.memory_id, value, left) for o in offers for value, left in o.rendered}
        lists = list_places(offers)
        counted = functools.partial(
            votes_of, answers=answers, own=own, members=members, rendered=rendered,
            selects=proposal.selects and not only_asked, limited=limited, empty=empty,
            told=told_whole, bound=lending_lists(offers), by=by, target=target, topic=topic,
            lists=lists)
        votes = counted((*units, *beside))
        if joint := self._asked_together(units, beside, offers, votes, rows):
            offers += [offer for offer, _ in joint]
            units = (*units, *(unit for _, unit in joint))
            eligible = (*eligible, *(unit for _, unit in joint))
            votes = counted((*units, *beside))
        news = [votes.pop((unit.n, unit.row), ()) for unit in beside]
        if quoted := self._in_messages(
                scope, record, statements, proposal, picked, rows, named, pool, units, votes):
            eligible = (*eligible, *quoted)
            units = (*units, *quoted)
            answers = {**answers, **self._answers(asking, effects(quoted), send=send, bind=bind)}
            shown = (*shown, *effects(quoted))
            votes.update(votes_of(quoted, answers))
        votes.update(nameless_beside(units, votes, rows) if proposal.naming else {})
        # The store can take two people for one. A memory that the search passed over and the
        # votes refuse tells of the other, and is no part of the change of the name.
        others = {unit.row for unit in units if unit.row in passed_over and _whole(unit)
                  and is_refused(votes.get((unit.n, unit.row)) or ())}
        units, eligible = (tuple(unit for unit in found if (
            unit.row not in others or unit.change != _REWORD)) for found in (units, eligible))
        made = any(one_mind(mine, _VOTE_ASKED) for mine in votes.values())
        # They tell one thing: there is no piece of them that a reading could have shown. One that
        # tells what bears the name as well ("The cat is also named Bo.") would take that along.
        single = (told_whole | {
            memory_id for memory_id, row in rows.items()
            if naming_value(row.statement) is not None}) - {
                memory_id for memory_id in bare_names
                if bare_naming(rows[memory_id].statement) is None}
        for unit in units:
            mine = votes.get((unit.n, unit.row)) or ()
            if unit.n == review:
                votes[unit.n, unit.row] = as_votes(_VOTE_ASKED)
            elif unit.row in (silent | unclear) & only_named and _whole(unit) and one_mind(
                    mine, _VOTE_ASKED, _PART):
                # Every vote asks for the name, and somebody stays known by another memory.
                votes[unit.n, unit.row] = as_votes(_VOTE_ASKED)
            elif unit.row in silent | unclear and _whole(unit) and not is_refused(mine) and not (
                    made and _NOT_ASKED in mine and _VOTE_ASKED not in mine) and not (
                    unit.row in single and one_mind(mine, _VOTE_ASKED)):
                # Without the page that shows its pieces nobody has read this row. One that was
                # read and has no smaller change on offer is in doubt when the votes would take it.
                if unit.row in silent or not mine:
                    votes[unit.n, unit.row] = ()
                elif verdict(mine) == _VOTE_ASKED:
                    votes[unit.n, unit.row] = marked(mine, _VOTE_UNSURE)
            elif _whole(unit) and (unit.row in only_named or (
                    unit.row in listed and _VOTE_ASKED in mine)):
                # Every value was named: a part narrows nothing. Refusals and missing votes stand.
                votes[unit.n, unit.row] = tuple(_VOTE_ASKED if v == _PART else v for v in mine)
        # A name or a cut is a smaller change only when this very
        # remainder was shown. An answer about a different wording cannot
        # authorize taking more. A selector is evidence, never a change.
        asked_whole = {unit.row for unit in units if _whole(unit) and one_mind(
            votes.get((unit.n, unit.row)) or (), _VOTE_ASKED)}
        # A stated limit can identify a memory without asking for any
        # one detail of it. Confirm its whole before allowing that reading.
        # So can votes for all it tells: then what is left is confirmed by itself as well.
        # A request that selects memories by a value it says asks for every memory that shows
        # the value, whole. Votes on the rest or on another piece hold it only when they show
        # that the piece was meant: "where I went in December" wants the place.
        # Where no other piece was offered nobody could ask for one: the rules below decide.
        apart = {unit.row for unit in units if len(unit.details) == 1
                 and unit.row in by and unit.details[0] not in by[unit.row]}
        showing = {unit.row for unit in eligible if limited and _whole(unit)
                   and unit.row in apart - silent - unclear
                   and _VOTE_ASKED in (answers.get(effect_key(unit)) or ())}
        picks = selected_rows(units, answers, by) | showing
        # Asked for piece by piece and without them, all of it is read by itself below.
        entire = set[str]() if only_asked else (
            asked_entirely(units, answers) & asked_whole & by.keys()) - showing
        detail_readings = DetailReadings()
        weighed = self._weighed(
            asking, units, eligible, shown, answers, by, (picks & apart) - entire,
            showing, votes, topics=apart if proposal.mostly_whole else frozenset(),
            send=send, bind=bind, detail_readings=detail_readings)
        pieced: dict[str, _Meant] = weighed[0]
        if many and not limited:
            # Somebody the request names may be all of a memory's point, whatever else it says.
            named_in = selected_by(offers, rows, named_whole)
            pieced.update(self._unasked_rest(asking, units, answers, {
                row: places for row, places in named_in.items()
                if not whole_person or row not in whose}, votes, send=send, bind=bind))
        carried: set[str] = weighed[1]
        picks, showing = picks - pieced.keys(), showing - pieced.keys()
        asked_whole -= pieced.keys()
        candidates = (picks - showing) | entire
        wholes = {effect_key(u): u.row for u in eligible if _whole(u) and u.row in candidates}
        confirmed = self._asked_alone(
            asking, [e for e in shown if e.memory_id in wholes
                     or e.memory_id in set(map(remainder_key, entire))],
            first=answers, send=send, bind=bind)
        denied = {row for key, row in wholes.items() if key not in confirmed}
        chosen = frozenset(row for row in wholes.values() if row not in denied and (
            row not in entire or remainder_key(row) in confirmed)) | carried
        denied |= showing - carried
        unconfirmed = (candidates | showing) - chosen
        for unit in units:
            if unit.row in chosen & showing and _whole(unit):
                votes[unit.n, unit.row] = as_votes(_VOTE_ASKED)
        smaller = {(remainder_key(u.row), u.after) for u in eligible
                   if u.row in asked_whole and u.row not in told_whole - in_forms and u.after
                   and u.row not in chosen
                   and (u.details or u.change == _REWORD)
                   and one_mind(votes.get((u.n, u.row)) or (), _VOTE_ASKED)}
        separate = [e for e in shown if (e.memory_id, e.now) in smaller]
        missing = set[str]()
        tallies: dict[str, tuple[EffectAnswer, ...]] = {}
        agreed_rest = self._asked_alone(
            asking, separate, send=send, bind=bind, first=answers, missing=missing, read=tallies)
        settled = {row for row in in_forms if (key := remainder_key(row)) not in missing
                   and _NOT_ASKED not in tallies.get(key, ())}
        agreed_rest |= {remainder_key(row) for row in settled}
        told_whole -= in_forms - settled
        refused_rest = {e.memory_id for e in separate} - agreed_rest
        # A cut that takes words from several places shows no remainder on any page. Where
        # the whole would go all the same, what that cut leaves is asked about by itself too.
        going = set(self._table([unit.model_copy(update={
            "votes": votes.get((unit.n, unit.row), ())}) for unit in eligible],
            answerable=not alone).take)
        scattered = {unit.row: unit.after for unit in eligible
                     if unit.change == _CUT and not unit.details and unit.after
                     and unit.row not in told_whole | chosen | listed
                     and any(_whole(big) and big.row == unit.row and big.n in going
                             for big in eligible)
                     and one_mind(votes.get((unit.n, unit.row)) or (), _VOTE_ASKED)}
        if scattered:
            left = [Effect(remainder_key(row), after) for row, after in scattered.items()]
            smaller |= {(effect.memory_id, effect.now) for effect in left}
            refused_rest |= {effect.memory_id for effect in left} - self._asked_alone(
                asking, left, send=send, bind=bind, missing=missing, read=tallies)
        bearers = asked_whole & kept_things
        person = bool(bearers) and bearers <= bare_names_here and all(
            remainder_key(row) in agreed_rest for row in bearers)
        if person:
            for unit in units:
                if unit.change == _REWORD and unit.row in asked_whole:
                    votes[unit.n, unit.row] = as_votes(_NOT_ASKED)
        elif proposal.naming:
            # A vote that asks for the memory that only gives a name asks for the name, however
            # it reads the name that stands alone on its page.
            for number in {unit.n for unit in units
                           if unit.change == _REWORD and unit.row in asked_whole & gives_name}:
                given = [unit for unit in units if unit.n == number and unit.change == _REWORD]
                if not any(_NOT_ASKED in votes.get((unit.n, unit.row), ()) for unit in given):
                    for unit in given:
                        if votes.get((unit.n, unit.row)):
                            votes[unit.n, unit.row] = as_votes(_VOTE_ASKED)
            # Two may bear the asked name. A memory no pick and no vote meant keeps it, and one
            # that only names somebody, whom most votes refused, whatever the pick called it.
            meant = set(proposal.same_fact) - kept_things | {
                unit.row for unit in units if _whole(unit) and (
                    (unit.n, unit.row) not in votes or votes[unit.n, unit.row]
                    and not is_refused(votes[unit.n, unit.row]))}
            # What else is told of somebody meant loses the name with the rest: "Ada repairs
            # clocks." is not asked for, her name in it is.
            whom = {who for row in meant if row in rows for who in _bearers(rows[row])}
            for unit in units:
                told_of = _bearers(rows[unit.row]) if unit.row in rows else frozenset[str]()
                if unit.change == _REWORD and unit.row not in meant and (
                        unit.row in kept_things or not (told_of and told_of <= whom)):
                    votes[unit.n, unit.row] = as_votes(_NOT_ASKED)
        kind: ReadKind | None = "entity" if person else proposal.kind
        back = {memory_id: tuple(other for other, _ in footprint.appears)
                for memory_id, footprint in footprints.items() if footprint.appears}
        contradicts = {memory_id: tuple(other for other, _ in footprint.contradicts)
                       for memory_id, footprint in footprints.items() if footprint.contradicts}

        for unit in eligible if refused_rest or unconfirmed else ():
            key = unit.n, unit.row
            extra = remainder_key(unit.row)
            if not _whole(unit) or not votes.get(key):
                continue
            if extra in refused_rest:
                remainder = answers.get(extra) or ()
                unsure = _VOTE_UNSURE in remainder and _NOT_ASKED not in remainder
                votes[key] = as_votes(_VOTE_UNSURE if unsure else _PART)
            elif unit.row in unconfirmed and _VOTE_ASKED in votes[key]:
                votes[key] = as_votes(_VOTE_UNSURE)

        # A memory that only gives a name has no other part, whatever the pick calls it.
        names_alone = {row.memory_id for row in rows.values()
                       if naming_value(row.statement) is not None}

        def ruled(given: Votes, sure: Set[str] = frozenset(),
                  ) -> tuple[Votes, tuple[Verdict, ...]]:
            """What the rows alone decide is written into the votes before the table sees them.
            What a rule only infers about a row holds it no longer where four readers asked for
            all of it (``sure``) and meant it so: in a request about a topic, where they ask for
            the rest of a memory as well, for an old value, which the memory calls so, or for
            all that the memory lists (``all_named``)."""
            voted = tuple(unit.model_copy(update={"votes": given.get((unit.n, unit.row), ())})
                          for unit in eligible)
            # What most readers asked for goes as well, so the rules read it as asked.
            take = frozenset(self._table(tuple(
                unit.model_copy(update={"votes": as_votes(_VOTE_ASKED)})
                if verdict(unit.votes) == _VOTE_ASKED else unit for unit in voted),
                answerable=not alone).take)
            stored = self._stored(
                scope, statements if record.asked else (), record.words or "",
                tuple(dict.fromkeys(unit.row for unit in voted
                                    if unit.n in take and unit.item is not None)),
                told_words(record))
            part = frozenset(proposal.part) - only_named - sole
            if kind == "attribute":
                # Votes for several rows can all be asking for the same detail. One for what
                # holds now, where the old one was asked for, says nothing of the others.
                matching = {unit.row for unit in voted if unit.change == WHOLE and unit.asked
                            }.difference(stored.standing, stored.followers)
                if matching & part:
                    part |= matching
            four = {unit.row for unit in units if _whole(unit) and effect_key(unit) in sure}
            separate = frozenset(
                u.row for u in units if separate_parts and len(u.details) == 1
                and (u.row, u.details[0]) in separate_parts
                and is_refused(ballots.get(effect_key(u), ())))
            found = judge(Facts(
                record=record, units=voted, statements=statements, rows=rows, take=take,
                stored=stored,
                back=back, contradicts=contradicts, listed=frozenset(listed),
                part=part - names_alone, assigned=(
                    own & names_alone if proposal.naming else frozenset()),
                reached=reached - only_named,
                theirs=frozenset(whose), unrelated=proposal.unrelated_in(rows),
                kind=kind, selects=proposal.selects, limited=limited, only_asked=only_asked,
                alone=alone, selected=chosen, told=told_whole, all_of=proposal.all_of,
                protected=protected | separate, once=once,
                confirmed=frozenset(four.intersection(proposal.itself))))
            if not (stored.old or any(remainder_key(row) in sure for row in four)):
                four &= all_named
            found = tuple(v for v in found if not (v.inferred and v.row in four))
            return bound_votes(voted, given, found, keeps=keeps), found

        original_units = tuple(units)
        reread: Mapping[str, tuple[EffectAnswer, ...]] = {}
        ballots: Mapping[str, tuple[EffectAnswer, ...]] = answers
        bound, verdicts = ruled(votes)
        first_bound = bound
        undecided = self._in_doubt(eligible, bound, verdicts) - silent - _namesakes(
            rows.values()) if alone else frozenset[str]()
        if proposal.naming:
            undecided -= _of_several(rows[row] for row in undecided if row in rows)
        if undecided:
            # Nobody can be asked: most votes decide. What the rows themselves hold back stays:
            # no reading can tell two people apart. A whole memory is the most there is to lose,
            # and nobody is shown it before it goes, so it needs two more readers.
            keys = to_confirm(units, answers, undecided, lists)
            four: dict[str, tuple[EffectAnswer, ...]] = {}
            sure = self._asked_alone(
                asking, [effect for effect in shown if effect.memory_id in keys], first=answers,
                send=send, bind=bind, names=names, read=four)
            ballots = {**answers, **four}
            reread = {key: later for key, given in four.items()
                      if (later := given[len(answers.get(key, ())):])}
            told_whole -= {row for row in in_forms
                           if _NOT_ASKED in ballots.get(remainder_key(row), ())}
            settle = functools.partial(
                without_asking, eligible, votes, ballots, undecided, sure=sure, empty=empty,
                # The parse reads some topics as a detail ("all the work-related information").
                topic=topic or kind == _ATTRIBUTE and not (only_asked or proposal.naming))
            _, verdicts = ruled({**votes, **settle(held=pieced.keys())}, sure)
            bound, verdicts = ruled({**votes, **settle(held=pieced.keys() | {
                verdict.row for verdict in verdicts if verdict.whole})}, sure)
            # What four readers decided about a whole memory stands with their own votes: the
            # table then sees no doubt in the older one that they asked for beside it.
            entirely = {(u.n, u.row): ballots[effect_key(u)] for u in eligible
                        if _whole(u) and u.row in undecided and effect_key(u) in sure
                        and one_mind(bound.get((u.n, u.row), ()), _VOTE_ASKED)}
            bound = {**bound, **entirely}
            # The old half of such a memory goes with it. The number it shares with the older
            # memory is then a number of that one alone, which goes by its own votes.
            eligible = tuple(u for u in eligible if not (
                u.change == DROP_ASIDE and any(row == u.row for _, row in entirely)
                and any(other.n == u.n and other.row != u.row for other in eligible)))
        rest = {row for row in asked_remainders(units, ballots)
                if remainder_key(row) not in refused_rest} - told_whole if (
                    only_asked) else set[str]()
        agreed = {(u.row, u.details[0]) for u in units if len(u.details) == 1
                  and one_mind(ballots.get(effect_key(u), ()), _VOTE_ASKED)}
        refused = {(u.row, u.details[0]) for u in units if u.row in exceptions
                   and len(u.details) == 1 and is_refused(ballots.get(effect_key(u), ()))}
        # Eligible changes omit the protected members. Their votes still bind the list.
        rest.update(key for key, places in survivors.items()
                    if any((key, place) in agreed for place in places))
        complements = {key: plan.change for key, plan in exceptions.items()
                       if all((key, place) in refused for place in plan.kept)
                       and set(plan.change.details) == {p for row, p in agreed if row == key}}
        if not only_asked:
            # When the only offered detail is disputed, every vote for
            # the remainder and only part of the whole places the target
            # outside that offer. Its number cannot settle the request.
            partial = {u.row for u in units if _whole(u)
                       and one_mind(ballots.get(effect_key(u), ()), _PART)}
            disputed = {u.row for u in units if len(u.details) == 1
                        and _VOTE_ASKED in ballots.get(effect_key(u), ())
                        and _NOT_ASKED in ballots.get(effect_key(u), ())}
            for row in partial & disputed & asked_remainders(units, ballots):
                if len({d for u in units if u.row == row for d in u.details}) == 1:
                    rest.add(row)
        in_rest = {remainder_key(row) for row in asked_in_rest(units, ballots)}
        units = eligible
        votes = {(u.n, u.row): bound[u.n, u.row] for u in units if (u.n, u.row) in bound}
        if any(one_mind(answers, _VOTE_ASKED) for answers in news) and not any(
                verdict.rule == TOLD_BESIDE for verdict in verdicts):
            # The parse took a part of what was asked for something new the person tells.
            self._records.ask_told(scope, record.id)

        def finish(
            votes: dict[tuple[int, str], tuple[EffectAnswer, ...]], mentions: tuple[ItemRef, ...],
            left_open: LeftOpen, missing: set[str],
        ) -> ForgetRequestV1:
            """Freeze the final actions and source bounds against the original readings."""
            bound = tuple(unit.model_copy(update={"votes": votes.get((unit.n, unit.row), ())})
                          for unit in units)
            primary = None
            held: set[str] = set()
            fixed = {v.row for v in verdicts}
            resolved_rows: set[str] = set()
            if ((proposal.all_of or proposal.split) and not keeps and not record.told
                    and not record.selects and not proposal.selects and not unresolved):
                # A role links a row to a subject. It cannot overrule a
                # stored limit or settle which detail of the row was meant.
                held = set(protected) | silent | unclear | _namesakes(rows.values()) | set(
                    pieced)
                primary = Readings.capture(
                    proposal, original_units, shown, answers, reread, lists=lists)
                bound = classified_carriers(record, bound, primary, held | fixed, rows)
                votes.update({(u.n, u.row): u.votes for u in bound if u.basis and u.basis.majority})
            decision = self._table(bound, answerable=True)
            # A sentence that only says the command again tells nothing that could be forgotten.
            phrases = (proposal.refers,) if proposal.refers else self._phrases(record)
            said = _own_commands(record, phrases)
            again_said = {unit.n for unit in bound if unit.item is None
                          and tuple(token_seq(unit.now or "")) in said}
            doubt = {number for line in decision.ask for number in line} - again_said
            # A sentence in doubt is no answer to which words of it were meant.
            final = bound
            if not set(decision.take) - again_said and not any(
                    unit.item is not None for unit in bound if unit.n in doubt):
                told_rest = tuple(unit for unit in bound if unit.n not in again_said)
                last = self._last_offer(
                    scope, record, phrases,
                    [row for row in pool.values() if _told_before(row, told_by)], told_rest,
                    words_only=bool(doubt), completing=True) or told_rest
                if last != bound:
                    # Nothing matched. Close over what is left to ask about.
                    numbered = {unit.row for unit in last}
                    # The last offer can reach a citation the pick did not return.
                    # Bind it to the very same stored head as any other choice.
                    extra = [u.row for u in last if u.item and u.row not in rows]
                    if extra:
                        rows.update(self._rows.heads(scope, extra))
                    final = last
                    mentions = () if last is not told_rest else tuple(
                        item for item in mentions if item.memory_id in numbered)
                    votes = {(unit.n, unit.row): unit.votes for unit in last}
            # A part can include two different values. When an end alone answers the
            # request, its neighbour needs votes of its own, or that end goes alone.
            if final is bound:
                bound = final = self._one_end_each(
                    asking, offers, final, decision.take, rows, statements, rest,
                    send=send, bind=bind, detail_readings=detail_readings)
            # The votes and the rules weighed a memory and its pieces against each other. Where the
            # whole goes, a piece that was refused by itself is no reason to keep the memory it is
            # a piece of. A request that only selects memories has to say every value they show.
            going = set(self._table(bound, answerable=not alone).take)
            picked = {unit.row for unit in bound if _whole(unit) and unit.asked and (
                topic or unit.row in chosen
                or not (only_asked or proposal.selects or limited) and unit.n in going
                or (proposal.selects and not only_asked or limited) and unit.row in rows
                and _shows_all(rows[unit.row], selecting))}
            choices = (preview_names(final, doubt, phrases, shown, answers)
                       if choosing and proposal.naming and record.whole and not (
                           decision.take or keeps or record.selects or record.told
                           or proposal.selects or proposal.refers) else final)
            checked = [unit.model_copy(update={"votes": ()})
                       if unit.details and unit.row in picked else unit for unit in choices]
            bounded = functools.partial(
                self._bounded_by, record, rest=rest, agreed=agreed, prior=prior, rows=rows,
                choosing=choosing, limits=limits, complements=complements, unresolved=unresolved)
            closed = bounded(checked)
            # What stays although most votes asked for it is named too.
            if unsettled := missing | {key for key, given in tallies.items() if full(given)
                                       and verdict(given) == _VOTE_ASKED}:
                closed = tuple(u.model_copy(update={"remainder_unchecked": True})
                               if (remainder_key(u.row), u.after) in smaller
                               and remainder_key(u.row) in unsettled else u for u in closed)
            # A vote for a text that kept an asked detail says nothing of what stays.
            speaking = {key: given for key, given in ballots.items() if key not in in_rest}
            standing = _standing(units, final, going, {**speaking, **tallies}, {
                row for row, found in pieced.items() if found.settled}, {
                row for row, found in pieced.items() if not found.settled})
            closed = tuple(u.model_copy(update={"remainder_unchecked": True})
                           if (u.n, u.row) in standing else u for u in closed)
            pieces = _source_pieces(
                asking, closed, rows, set(decision.take), proposal.words, votes,
                self._phrases(record) if record.named else (),
            ) if final is bound else closed
            numbers = set(decision.take) | {n for line in decision.ask for n in line}
            unchecked: set[str] = set()
            refused_rows = frozenset(
                u.row for u in pieces if _whole(u) and u.row in rows
                and is_refused(votes.get((u.n, u.row), ())))
            positive = {(u.n, u.row): [s for s, _ in retold[u.row] if s in u.sources]
                        for u in pieces if _whole(u) and u.row in retold}
            questions: dict[QuoteSpanV1, Effect] = {}
            clauses: dict[str, tuple[EffectAnswer, ...]] = {}
            # The row's source filter may require unanimity. Keep the original
            # bounds for a separate vote on a single citation of a retained row.
            before_clauses = pieces
            pieces = source_clauses(
                pieces, numbers if final is bound else {u.n for u in pieces}, rows,
                request=asking, phrases=phrases, selected=chosen, read=self._rows.said,
                positive=positive, questions=questions,
                choosing=choosing and not (unresolved or record.limits),
                refused_rows=refused_rows, unchecked=unchecked, agreed_rows=frozenset(
                    u.row for u in pieces if _whole(u)
                    and one_mind(votes.get((u.n, u.row), ()), _VOTE_ASKED)),
                names_asked=proposal.naming, asked=lambda shown: self._asked_alone(
                    asking, shown, send=send, bind=bind, missing=unchecked, disputed=unchecked,
                    read=clauses))
            pieces = self._read_apart(checked, pieces, bounded)
            # What a cut takes out of a statement goes out of the quotes it rests on as well.
            pieces, in_doubt = settle_lost(pieces, numbers, rows, lambda shown: self._answers(
                asking, shown, send=send, bind=bind), retold, decision.take)
            left_open = left_open.joined(in_doubt)
            # A sentence attached to a memory has no independent number. Its
            # refusal keeps its words and drops its vote, not the memory's vote.
            grouped = {u.n for u in pieces if u.item is not None and not u.protected}
            pairs = [(old, new) for old, new in zip(closed, pieces, strict=True)
                     if not (new.n in grouped and new.item is None and new.protected)]
            # If no source of one change survived its separate reading, leave
            # that number out. It cannot veto other agreed numbers. An earlier
            # protection on the request itself continues to bind the whole plan.
            refused_numbers = {new.n for old, new in pairs if new.protected and not old.protected
                               and new.n in decision.take}
            if refused_numbers and set(decision.take) - refused_numbers:
                left_open = left_open.joined(LeftOpen.of(
                    (new for _, new in pairs if new.n in refused_numbers), unread=False))
                pairs = [(old, new) for old, new in pairs if new.n not in refused_numbers]
            withheld = tuple(s for s, effect in questions.items()
                             if not one_mind(clauses.get(effect.memory_id, ()), _VOTE_ASKED))
            extra = self._supplement(
                scope, record, () if unresolved else self._targets(record, proposal.refers),
                pool, rows, offers, pieces, decision.take, answers, asking, protected,
                proposal, primary, withheld, send=send, bind=bind)
            proposed = set(decision.take)
            if primary and final is bound:
                # Resolve inferred extents and ties after the normal readings.
                # A fallback must not generate another round of fragment votes
                # or alter which clauses the other candidates were judged on.
                # A proposed edit is still subject to projection. It cannot
                # settle a separately voted whole on the same revision.
                counts = Counter(old.n for old, _ in pairs)
                shared = {old.row for old, _ in pairs if counts[old.n] > 1}
                alternatives = {old.row for old, _ in pairs if old.after} - shared
                settled = {old.row for old, _ in pairs if old.n in proposed
                           and (not old.after or old.row not in alternatives)}
                independent = {v.row for v in verdicts if not v.inferred}
                negative = rows_refused(checked, set()) if undecided else frozenset[str]()
                review = (fixed | negative | alternatives) - held - settled - independent
                actions = {row: primary.decision(row, rows, reopen=True) for row in review
                           if row in primary.linked and row in rows
                           and (row, rows[row].revision_id) in primary.presented}
                elected = {row for row, action in actions.items() if action == WHOLE}
                restore = {row for row in negative if actions.get(row) in (WHOLE, SMALLER)}
                if restore:
                    # With nobody there a split can become two negatives. Recheck source
                    # overlap using the first bounds, keeping every other limit.
                    initial = [u.model_copy(update={"votes": first_bound.get((u.n, u.row), ())})
                               if u.row in restore else u for u in checked]
                    available = {(u.n, u.row) for u in bounded(initial)
                                 if u.row in restore and not u.protected and not u.choosable}
                    for index, (old, new) in enumerate(pairs):
                        if old.protected and (old.n, old.row) in available and old == new:
                            free = old.model_copy(update={"protected": False})
                            pairs[index] = free, free
                candidates = tuple(old for old, _ in pairs)
                if elected:
                    candidates = classified_carriers(
                        record, candidates, primary, {u.row for u in candidates} - elected, rows,
                        final=True)
                # A whole-only verdict still permits a grounded smaller edit.
                limited_rows = {v.row for v in verdicts if not v.whole or v.keep}
                resolved = tie_carriers(
                    record, candidates, primary, held | settled | limited_rows, rows)
                for index, unit in enumerate(resolved):
                    if unit.basis and (unit.basis.resolution or (
                            unit.basis.majority and unit.row in elected)):
                        if (unit.basis.resolution != SMALLER and unit.row in fixed
                                and unit.row not in elected):
                            continue
                        resolved_rows.add(unit.row)
                        _, reviewed_unit = pairs[index]
                        pairs[index] = unit, reviewed_unit.model_copy(update={"basis": unit.basis})
                        votes[unit.n, unit.row] = unit.votes
                        proposed.add(unit.n)
                superseded = resolved_rows & elected & alternatives
                proposed.difference_update(old.n for old, _ in pairs
                                           if old.row in superseded and old.after)
                extra = voted_citations(extra, record, before_clauses, rows, primary, proposed,
                                        held | fixed, questions, clauses)
            left_open = left_open.joined(extra.left_open)
            unseen = _unread(proposal.unseen, extra)
            additions = self._bounded_by(
                record, extra.units, rest, agreed, prior=prior, rows=rows, choosing=choosing,
                limits=limits)
            additions = (*additions, *(unit.model_copy(update={"protected": True})
                                       for unit in extra.disputed))
            # With an empty draft the only evidence of a completed negative
            # decision can be the source ballots from the scope search.
            chat = record.said.route == "chat"
            if (chat and len(record.named) == 1 and not proposal.refers and not pairs
                    and not additions and not (left_open or unchecked or unseen)):
                additions = tuple(u.model_copy(update={"protected": True})
                                  for u in extra.reviewed if u.item is None
                                  and one_mind(extra.answers.get(effect_key(u), ()), _NOT_ASKED))
            pairs.extend((u, u) for u in additions)
            votes.update({(u.n, u.row): extra.answers[effect_key(u)] for u in additions})
            readings = Readings.capture(
                proposal, (*original_units, *extra.reviewed), (*shown, *extra.shown),
                {**answers, **extra.answers}, reread, positive=positive, lists=lists)
            pairs = carry_details(record, pairs, readings, votes, rows, proposed,
                                  questions, clauses)
            proposed |= {unit.n for unit in extra.units}
            pieces, votes = project(
                record, pairs, readings, votes, detail_readings=detail_readings,
                reviewed=reviewed,
                phrases=self._anchors(phrases, proposal.all_of, record),
                rows=rows, offers=offers, contexts=extra.context, read=self._rows.said,
                proposed=proposed,
                withheld=withheld,
                constrained=(fixed - resolved_rows) | _namesakes(rows.values()),
                identified=set(whose) - _namesakes(rows.values()))
            pieces, votes = elected_units(pieces, votes)
            pieces = by_a_rule(pieces, votes, verdicts)
            if beside := answered(record, phrases, (
                    unit for unit in pieces if unit.n in proposed and not unit.protected),
                    rows, extra.led):
                self._records.ask_beside(scope, record.id, beside)
            # A memory that only names what the asked fact tells of goes with that fact where most
            # readers asked for it too. What stays open is counted after that.
            meant = {unit.row for unit in original_units if _whole(unit)
                     and verdict(ballots.get(effect_key(unit), ())) == _VOTE_ASKED}
            pieces, votes = named_along(
                pieces, votes, {row: teller for row, teller in tellers.items() if row in meant},
                rows)
            goes = {(u.n, u.row): u.sources for u in pieces if u.n in proposed
                    and not (u.protected or u.choosable)}
            along = {u.row for u in pieces if u.goes_with is not None and (u.n, u.row) in goes}
            gone = [span for sources in goes.values() for span in sources]
            left_open = left_open.joined(
                self._clauses_left(questions, clauses, unchecked, gone),
                left_by(_first_asked(pairs, pieces, goes, along), rows, gone,
                        self._clauses_refused(questions, clauses, unchecked),
                        self._rows.sentences(gone), extra.messages))
            _all_heard(record, heard)
            self._records.close_units(
                scope, record.id, pieces, mentions, left_open,
                unseen=unseen, topic=_progress(proposal.topic, pool, (
                    *rows, *(unit.row for unit in pieces if unit.item is not None),
                    *(place.memory_id for place in left_open.left if place.memory_id)),
                    extra.search, unmatched=any(
                        not any(a < high and low < b for a, b in beside)
                        for low, high in unplaced(record, decided=True))))
            # An unanswered check cannot show whether the other words in the same
            # message are new information. Keep them, and say that it is not finished.
            unanswered = (chat and bool(news) and not any(news)
                          and not any(v.rule == TOLD_BESIDE for v in verdicts))
            self._records.record_votes(
                scope, record.id, votes, stop=UNFINISHED if unanswered else None)
            return self._record(scope, record.id)

        return finish(votes, mentions, NOTHING_OPEN, missing)

    @staticmethod
    def _read_apart(
        voted: Sequence[UnitV1], pieces: Sequence[UnitV1],
        bounded: Callable[[Sequence[UnitV1]], Sequence[UnitV1]],
    ) -> tuple[UnitV1, ...]:
        """The units without a hold that only words they no longer take gave them.

        A detail of another memory that every vote refused holds a memory resting on the same
        sentence, and the person picks its line. Where the clauses of that sentence were read
        apart since and the detail stays, the votes for the memory decide. A detail of its own
        still holds it: its statement would go with it.
        """
        if not any(piece.choosable for piece in pieces):
            return tuple(pieces)
        own = {unit.row for unit in voted if len(unit.details) == 1 and not unit.asked}
        again = bounded([unit.model_copy(update={"sources": piece.sources})
                         for unit, piece in zip(voted, pieces, strict=True)])
        return tuple(
            piece.model_copy(update={"choosable": False}) if piece.choosable and unit.asked
            and piece.sources and unit.row not in own and not (now.choosable or now.protected)
            else piece for unit, piece, now in zip(voted, pieces, again, strict=True))

    @staticmethod
    def _clauses_refused(
        questions: Mapping[QuoteSpanV1, Effect],
        votes: Mapping[str, tuple[EffectAnswer, ...]], doubted: Set[str],
    ) -> list[QuoteSpanV1]:
        """The clauses the votes refused by themselves."""
        return [span for span, effect in questions.items() if effect.memory_id not in doubted
                and _NOT_ASKED in votes.get(effect.memory_id, ())]

    def _clauses_left(
        self, questions: Mapping[QuoteSpanV1, Effect],
        votes: Mapping[str, tuple[EffectAnswer, ...]], doubted: Set[str],
        gone: Sequence[QuoteSpanV1],
    ) -> LeftOpen:
        """The clauses in doubt of which something stays that was not refused by itself.

        A sentence the readers want only a part of is read piece by piece as well. Once each
        piece went or was refused, nothing of it is open.
        """
        refused = self._clauses_refused(questions, votes, doubted)
        rests = {span: subtract_spans((span,), (*gone, *refused))
                 for span, effect in questions.items() if effect.memory_id in doubted}
        read = dict(self._rows.said(tuple(dict.fromkeys(
            part for parts in rests.values() for part in parts))))
        return NOTHING_OPEN.joined(*(
            LeftOpen.voted(votes.get(questions[span].memory_id, ()), None, (span,))
            for span, parts in rests.items()
            if any(token_seq(read.get(part, "")) for part in parts)))

    @staticmethod
    def _anchors(phrases: Sequence[str], broad: bool,
                 record: ForgetRequestV1) -> tuple[str, ...]:
        from quotemem.service.forget_person import spelling_target

        if not phrases and record.whole and not (record.limits or record.told):
            # An older parse can carry the target itself as a proper subrange.
            # The entire command is never its own subject.
            raw = (record.words or "").encode()
            try:
                phrases = tuple(raw[a:b].decode().strip() for a, b in record.asked
                                if 0 <= a < b <= len(raw) and b - a < len(raw))
            except UnicodeDecodeError:
                return ()
        if not phrases and record.said.role == _DIRECT and not record.told:
            # A direct statement can be its own target, never a fallback chat message.
            phrases = tuple(text for text in asked_words(record)
                            if len(request_sentences(text)) == 1)
        names = [ref[1] for phrase in phrases if broad and (ref := whole_referent(phrase))]
        forms = [form for phrase in phrases if (form := spelling_target(phrase))]
        return (*phrases, *names, *forms)

    def _choices(
        self, record: ForgetRequestV1, rows: Mapping[str, CandidateRow],
        units: Sequence[UnitV1], votes: Mapping[tuple[int, str], tuple[EffectAnswer, ...]],
    ) -> tuple[tuple[UnitV1, ...], dict[tuple[int, str], tuple[EffectAnswer, ...]]]:
        """Apply the same source and edit tests to lines only an answer can select.

        The person picks what a memory says. Where its citations tell that in other words, no
        test finds the words, and the line takes the citations whole. The store keeps what a
        memory that stays needs of them (``footprint.settle``).
        """
        projected, ballots = project(
            record, [(u, u) for u in units], Readings.capture(Proposal(), units, (), {}, {}),
            votes, phrases=self._anchors(self._phrases(record), record.whole, record),
            rows=rows, offers=(), read=self._rows.said, proposed=set(), constrained=set(),
            identified=set())
        return tuple(
            line.model_copy(update={"sources": unit.sources})
            if _whole(unit) and (row := rows.get(unit.row)) is not None
            and not cited_in_full(row, rows) else line
            for unit, line in zip(units, projected, strict=True)), ballots

    def _supplement(
        self, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
        pool: Mapping[str, CandidateRow], rows: dict[str, CandidateRow], offers: list[Offer],
        pieces: Sequence[UnitV1], going: Collection[int], ballots: Answers, asking: str,
        protected: frozenset[str], proposal: Proposal, primary: Readings | None,
        withheld: Sequence[QuoteSpanV1], *, send: Send, bind: Bind,
    ) -> Supplement:
        """Use the store's regular builder on newly discovered carriers only."""
        if not self._reader or not phrases:
            return Supplement(search=TopicSearchV1.quiet(len(proposal.judged), len(proposal.past)))

        def build(ids: Sequence[str], values: Sequence[str]) -> Sequence[UnitV1]:
            heads = {key: row for key, row in self._rows.heads(scope, ids).items()
                     if _told_before(row, _reach_bound(record))
                     and key not in protected and not row.sensitive}
            plans = self._footprints(scope, heads, {})
            rows.update(heads)
            current = tuple(heads.values())
            cuts = word_cuts(current, (), quote_matches(current, values))
            offers.extend(cuts.offers)
            return self._build(current, plans, cuts.offers)

        return complete(
            self._reader, scope, record, phrases, pool, pieces, going, ballots,
            primary=primary, withheld=withheld,
            judge=lambda page: self._answers(asking, page, send=send, bind=bind),
            nearby=None if proposal.naming else self._nearby, build=build,
            apart=proposal.apart if going else frozenset(),
            judged=proposal.judged, past=proposal.past, unread=proposal.unseen)

    def _bounded_by(
        self, record: ForgetRequestV1, units: Sequence[UnitV1],
        rest: Set[str] = frozenset(), agreed: Set[tuple[str, tuple[int, int]]] = frozenset(),
        *, prior: Mapping[str, tuple[QuoteSpanV1, ...]] = MappingProxyType({}),
        unresolved: bool = False,
        rows: Mapping[str, CandidateRow] = MappingProxyType({}),
        choosing: bool = False, limits: Limits | None = None,
        complements: Mapping[str, Offer] = MappingProxyType({}),
    ) -> tuple[UnitV1, ...]:
        """Close each choice with its limit, independent of later votes or answers.

        ``choosing``: the person is there to pick a line of a question. A whole memory that only
        a detail most votes refused holds, and that some vote called the one asked about or
        could not tell, is then such a line (`UnitV1.choosable`). No vote carries it out, and
        the refused detail stays held.
        """
        limits = limits or Limits.of(record, [unit.now or "" for unit in units])
        held = {u.n for u in units} if unresolved else self._protected(
            record, units, limits, rest, agreed, prior, complements=complements)
        free = held - self._protected(
            record, units, limits, rest, agreed, prior, complements=complements, choosing=True) if (
            choosing and not unresolved) else set[int]()
        # A previous edit can leave the old citation unreadable while
        # another fact still quotes its surviving words. Approval of the
        # old statement cannot take those words from a refused fact.
        kept = tuple(span for u in units if _whole(u) and is_refused(u.votes)
                     if (row := rows.get(u.row)) is not None
                     for span, text in zip(row.quotes, row.quote_texts, strict=False) if text)
        if kept:
            for u in units:
                row = rows.get(u.row)
                if row is None or not u.sources:
                    continue
                if any(meets(span, (source,)) and meets(source, (part,))
                       for span, text in zip(row.quotes, row.quote_texts, strict=False) if not text
                       for part in kept if meets(span, (part,)) for source in u.sources):
                    held.add(u.n)
                    free.discard(u.n)
        return tuple(unit.model_copy(update={
            "protected": unit.n in held - free, "choosable": unit.n in free, "votes": ()})
            for unit in units)

    def _protected(
        self, record: ForgetRequestV1, units: Sequence[UnitV1], limits: Limits,
        rest: Set[str], agreed: Set[tuple[str, tuple[int, int]]],
        prior: Mapping[str, tuple[QuoteSpanV1, ...]] = MappingProxyType({}),
        *, choosing: bool = False, complements: Mapping[str, Offer] = MappingProxyType({}),
    ) -> set[int]:
        """Choices that would also take what stays, in a statement or its source.

        A cut cannot separate the request from the rest if every vote still asks
        for the remainder. A refused detail on a surviving memory also bounds a
        different memory's use of the very same bytes. It says nothing of an agreed cut of its
        own memory that takes more than it. With ``choosing`` such a detail
        does not hold a whole memory some vote called the one asked about, or could not
        tell: what that frees is only ever a line the person picks (`_bounded_by`).
        """
        words = record.words or ""
        raw = words.encode()
        # Inferred limits were closed with the reading, before the split
        # discarded the coordinates of the other requested facts.
        phrases = limit_texts(record)
        # A marked exception can be only one of several. Everything
        # outside the named target can still identify what must stay.
        unmarked = frozenset[str]()
        if phrases:
            outside = bytearray(raw)
            for a, b in record.named:
                if 0 <= a < b <= len(raw):
                    outside[a:b] = b" " * (b - a)
            unmarked = identifying_terms(outside.decode(errors="ignore")) - limits.said
        # A different memory can tell the same detail with the same
        # bytes. No partial write resolves an unseparated remainder.
        shared = tuple(s for u in units if u.row in rest and _whole(u) for s in u.sources)
        held = {u.n for u in units if u.row in rest or any(meets(s, shared) for s in u.sources)}
        # An unattended choice of one of two overlapping cuts can mark the
        # other as refused even though both were unanimously requested.
        kept = [u for u in units if len(u.details) == 1 and (u.row, u.details[0]) not in agreed
                and is_refused(u.votes) and u.sources]
        target = " ".join(self._phrases(record))
        if record.limits and len(record.named) <= 1:
            # One target can have nested boundaries. Distinct values must be
            # named, or form the voted complement of the named list members.
            cut_words: dict[str, list[Counter[str]]] = {}
            for unit in units:
                if len(unit.details) == 1 and (unit.row, unit.details[0]) in agreed:
                    cut_words.setdefault(unit.row, []).append(
                        Counter(token_seq(unit.now or "")) - Counter(token_seq(unit.after or "")))
            statements = {unit.row: (unit.now or "").encode() for unit in units if unit.details}
            separate = {row for row, taken in cut_words.items()
                        if any(a - b and b - a for a in taken for b in taken)
                        and any(not token_contained(statements[row][a:b].decode(), target)
                                for mine, (a, b) in agreed if mine == row)}
            for unit in units:
                if unit.row not in separate:
                    continue
                offer = complements.get(unit.row)
                if not (unit.asked and unit.bindings and offer and unit.details == offer.details
                        and unit.after == offer.after and unit.sources == offer.sources):
                    held.add(unit.n)
        if not phrases and not kept and not prior:
            return held
        asked = content_terms(target)
        # The word that joins two members of a list is of neither of them.
        refused = [(u, (content_terms(u.now or "") - content_terms(u.after or "") - asked)
                    & content_terms(" ".join((u.now or "").encode()[a:b].decode()
                                             for a, b in u.details)))
                   for u in kept]
        sources = dict(self._rows.said(
            tuple(dict.fromkeys(span for u in units for span in u.sources))))
        earlier = tuple(span for spans in prior.values() for span in spans)
        for unit in units:
            if prior and (unit.row in prior or any(meets(s, earlier) for s in unit.sources)):
                # A clarification names the missing detail. It grants no
                # other part of this memory or of the words it was told in.
                before = (unit.now or "").encode()
                if (not unit.details or not unit.sources
                        or any(not token_contained(sources.get(s, ""), target)
                               for s in unit.sources)
                        or any(not token_contained(before[a:b].decode(), target)
                               for a, b in unit.details)):
                    held.add(unit.n)
            lost = identifying_terms(unit.now or "") - identifying_terms(unit.after or "")
            quotes = tuple(sources.get(span, "") for span in unit.sources)
            text = " ".join(quotes)
            removed_words = lost | identifying_terms(text)
            if removed_words & unmarked:
                held.add(unit.n)
            if (limits.hold(removed_words) and not (
                    len(phrases) == 1 and quotes and _retained_alternative(
                        unit, target, phrases[0], *quotes))) or any(
                    token_contained(phrase, text) or (token_contained(phrase, unit.now or "")
                    and not token_contained(phrase, unit.after or "")) for phrase in phrases):
                held.add(unit.n)
            # A vote for part of a memory invites a choice about the whole, and so does a vote
            # that calls the whole the one asked about, or cannot tell, when the person picks.
            # Only the person can set a limit on that explicit choice.
            if not record.limits and _whole(unit) and (
                    _PART in unit.votes
                    or choosing and maybe_asked(unit.votes)):
                continue
            withheld = content_terms(text)
            removed = content_terms(unit.now or "") - content_terms(unit.after or "")
            for other, detail in refused:
                if not any(meets(span, other.sources) for span in unit.sources):
                    continue
                # Disjoint details can cite the same original words even
                # when the statement and the source share no vocabulary.
                start, end = other.details[0]
                if (not record.limits and unit.asked and unit.row == other.row
                        and detail <= removed and any(
                            a <= start and end <= b for a, b in taken_ranges(unit))):
                    continue
                covered = (record.limits and unit.row == other.row and unit.details
                           and all(b <= start or end <= a for a, b in unit.details)
                           and cites_cut(other.sources, unit.sources))
                if covered or detail & withheld or other.row != unit.row and detail & removed:
                    held.add(unit.n)
                    break
        return held

    @staticmethod
    def _phrases(record: ForgetRequestV1) -> tuple[str, ...]:
        """What a request names, without its command: as the parse marked it, or for a message
        nobody could read for sure the object of a direct command."""
        from quotemem.forget.parse import command_objects

        raw = (record.words or "").encode("utf-8")
        named = [raw[start:end].decode("utf-8", errors="ignore").strip()
                 for start, end in record.named]
        return tuple(text for text in named if text) or tuple(
            phrase for words in asked_words(record) for phrase in command_objects(words))

    def _asked_for(self, record: ForgetRequestV1) -> str:
        """What a request names, or all it says when nothing in it is marked."""
        return " ".join(self._phrases(record) or asked_words(record))

    def _targets(self, record: ForgetRequestV1, refers: str = "") -> tuple[str, ...]:
        """Use attested quotes, an earlier referent or a directly supplied statement."""
        if refers:
            return (refers,)
        if record.named:
            return self._phrases(record)
        if record.said.role == _DIRECT and record.words and not record.told and (
                not record.asked and not self._phrases(record)
                and len(request_sentences(record.words)) == 1):
            return (record.words,)
        return ()

    def _last_offer(self, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
                    pool: Sequence[CandidateRow], refused: Sequence[UnitV1], *,
                    words_only: bool = False, completing: bool = False,
                    nominated: Sequence[CandidateRow] = ()) -> tuple[UnitV1, ...]:
        """Offer the reader's candidates, or look for one match (``forget.last_offer``).

        Every change of a nominated row is in doubt, including any smaller change.
        What the votes ``refused`` stays a unit, so it stays refused, unless it rests on the very
        words that are offered. Words the votes refused by themselves are not offered. With
        ``words_only`` a sentence is asked about already: only words of it are a better
        question. Only the person's number takes any of it."""
        rows = nominated
        words = None
        if not rows:
            words = self._unrecorded(scope, record, phrases, pool)
            if words is not None:
                if any(unit.item is None and token_seq(unit.now or "") == token_seq(words[0])
                       and verdict(unit.votes) == _NOT_ASKED for unit in refused):
                    return ()
                rows = resting(words[1], pool)
            else:
                meant = None if words_only else one_meant(phrases, pool)
                if meant is None or any(unit.row == meant.memory_id for unit in refused):
                    return ()
                # An exact assertion or a cut grounded in its quote still needs a
                # contextual vote. A provisional question has no ballot to reuse.
                if completing and self._reader and record.named and not refused:
                    exact = any(token_seq(meant.statement) == token_seq(phrase)
                                for phrase in phrases)
                    quotes = quote_matches((meant,), phrases)
                    if exact or word_cuts((meant,), (), quotes).offers:
                        return ()
                rows = (meant,)
        first = () if words is None else words_units(*words, pool)
        heads = dict(self._rows.heads(scope, [row.memory_id for row in rows]))
        footprints = self._footprints(scope, heads, {})
        built = self._build(tuple(heads.values()), footprints, ())
        offered = {row.memory_id for row in rows}
        # A last choice cannot take a refused memory along. Only the rows that rest
        # on the very words being offered are themselves in question again.
        held = rows_refused(refused, {unit.row for unit in first})
        blocked = {unit.n for unit in built if unit.row in held}
        units = [*first, *(unit.model_copy(update={"n": unit.n + len(first[:1])})
                           for unit in built if unit.n not in blocked
                           and (words is None or unit.change == WHOLE))]
        if not units:
            return ()
        doubt = {unit.n for unit in (*first, *(u for u in units if u.row in offered))}
        made = {unit.row for unit in units}
        last = max(unit.n for unit in units)
        listed = [*(unit.model_copy(update={"votes": as_votes(
            _VOTE_UNSURE if unit.n in doubt else _NOT_ASKED)}) for unit in units),
                  *(unit.model_copy(update={"n": unit.n + last}) for unit in refused
                    if unit.row not in made and not (unit.item is None and words and any(
                        meets(span, unit.sources) for span in words[1])))]
        numbers = {number: at for at, number in enumerate(
            sorted({unit.n for unit in listed}), 1)}
        return self._bounded([unit.model_copy(update={"n": numbers[unit.n]}) for unit in listed])

    def _unrecorded(
        self, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
        pool: Iterable[CandidateRow],
    ) -> tuple[str, tuple[QuoteSpanV1, ...]] | None:
        """The asked word that only messages show (`unrecorded_words`). A statement given
        directly and without a command is its own phrase."""
        own = record.said.evidence[1] if record.said.evidence else ""
        return unrecorded_words(phrases or self._targets(record), tuple(pool), lambda forms: (
            self._messages(scope, forms, own)))

    def _asked_together(
        self, units: Sequence[UnitV1], beside: Sequence[UnitV1], offers: Sequence[Offer],
        votes: Mapping[tuple[int, str], Sequence[EffectAnswer]], rows: Mapping[str, CandidateRow],
    ) -> list[tuple[Offer, UnitV1]]:
        """The details of one memory that most votes asked for, each by itself, as one change
        where no unit takes exactly them: a long list has too many combinations to number them
        all before the votes (`cut_offers`)."""
        number = max((unit.n for unit in (*units, *beside)), default=0)
        found: list[tuple[Offer, UnitV1]] = []
        for row in dict.fromkeys(unit.row for unit in units if unit.details):
            cuts = [unit for unit in units if unit.row == row and unit.details]
            asked = {unit.details for unit in cuts if len(unit.details) == 1
                     and verdict(votes.get((unit.n, row), ())) == _VOTE_ASKED}
            if len(asked) < 2 or any({(place,) for place in unit.details} == asked
                                     for unit in cuts):
                continue
            offer = combined([offer for offer in offers if offer.memory_id == row
                              and offer.details in asked], rows[row])
            made = next((unit for unit in self._build((rows[row],), {}, (offer,))
                         if unit.details == offer.details), None) if offer else None
            if offer and made and len(units) + len(found) < MAX_UNITS:
                number += 1
                found.append((offer, made.model_copy(update={"n": number})))
        return found

    def _in_messages(
        self, scope: ScopeV1, record: ForgetRequestV1, statements: Sequence[str],
        proposal: Proposal, picked: PickedSentences, rows: Mapping[str, CandidateRow],
        named: Set[str], pool: Mapping[str, CandidateRow], units: Sequence[UnitV1],
        votes: Mapping[tuple[int, str], Sequence[EffectAnswer]],
    ) -> tuple[UnitV1, ...]:
        """What stands only in messages, as units of their own, once the votes refused all that
        the memories say, so nothing goes. Taking one changes no memory. Any other answer, also a
        missing one, leaves the request as it was read: then something a memory says was meant,
        or nobody knows. What was asked can be

        - words of a memory's quote that it does not say: the place of "Forget where I play
          chess." where the memory tells the chess alone;
        - a sentence that tells it and that no memory holds. It had gone with a memory that shares
          a detail with it ("The user's plan includes a spending target." with "I budget for
          transit"), so nobody was asked about the sentence itself;
        - the asked word itself, which every memory writes otherwise: "the spelling Mjke" where
          they say Mike;
        - what a sentence tells of the thing that words of these kinds only name: "My GitHub token
          is T now" beside "GitHub token" (`_told_there`).
        """
        if any(verdict(votes.get((unit.n, unit.row), ())) != _NOT_ASKED for unit in units):
            return ()
        phrases = (proposal.refers,) if proposal.refers else self._phrases(record)
        words: list[tuple[QuoteSpanV1, str]] = []
        if not proposal.selects and proposal.kind in (_ATTRIBUTE, _VALUE):
            words += [piece for memory_id in sorted(named & rows.keys())
                      if rows[memory_id].readable and rows[memory_id].lifecycle == _ACTIVE
                      for piece in quoted_alone(rows[memory_id], pool.values())][:_QUOTE_PIECES]
        told: list[tuple[QuoteSpanV1, str]] = []
        if not proposal.naming:
            quotes = [quote for row in pool.values() for quote in row.quotes]
            held = [span for span in dict.fromkeys(
                span for spans in picked.of_row.values() for span in spans)
                if not meets(span, quotes)]
            told += self._own_clauses(scope, statements, phrases, pool, [
                (span, text) for span, text in self._rows.said(held) if text.strip()])
        told_by = _reach_bound(record)
        word = self._unrecorded(scope, record, phrases, (
            row for row in pool.values() if _told_before(row, told_by)))
        if word is not None:
            words += [(span, word[0]) for span in word[1]]
        if not (proposal.naming or proposal.selects):
            told += self._told_there(words, phrases, pool)
        found = sentence_units((*words, *told), 1 + max((unit.n for unit in units), default=0))
        return found if len(units) + len(found) <= MAX_UNITS else ()

    def _told_there(
        self, pieces: Sequence[tuple[QuoteSpanV1, str]], phrases: Sequence[str],
        pool: Mapping[str, CandidateRow],
    ) -> list[tuple[QuoteSpanV1, str]]:
        """What the sentences of ``pieces`` tell of the thing that a piece only names. Hiding the
        name alone would leave what was asked for readable, and nobody would say so. The votes
        are asked about these words too, and what a memory needs of them stays and is named."""
        sentences = self._rows.sentences([span for span, _ in pieces])
        found: list[tuple[QuoteSpanV1, str]] = []
        for span, text in pieces:
            if (whole := sentences.get(span)) is None:
                continue
            rows = [row for row in pool.values() if meets(whole[0], row.quotes)]
            if only_names(text, phrases, rows) and (
                    told := told_with(span, text, whole, rows)) is not None:
                found.append(told)
        return found

    def _read_parts(
        self, statements: Sequence[str], rows: Sequence[CandidateRow], *, send: Send, bind: Bind,
    ) -> tuple[list[Offer], set[str]]:
        """The smaller changes the parts reading offers of ``rows``, and the rows of a page
        that got no answer: nothing says whether these tell more than was asked. None of them
        goes whole by votes, and none is passed over."""
        def page(some: Sequence[CandidateRow]) -> tuple[list[Offer], set[str]]:
            heard, mine = _Heard(send), {row.memory_id for row in some}
            offers = [offer for offer in self._parts(statements, some, send=heard, bind=bind)
                      if offer.memory_id in mine]
            return offers, mine if heard.silent else set[str]()

        pages = [rows[at:at + MAX_ROWS] for at in range(0, len(rows), MAX_ROWS)]
        if len(pages) == 1:
            return page(rows)
        with ThreadPoolExecutor(max_workers=min(len(pages), _PARTS_AT_ONCE)) as pool:
            done = [pool.submit(contextvars.copy_context().run, page, some) for some in pages]
            found = [one.result() for one in done]
        return ([offer for offers, _ in found for offer in offers],
                set[str]().union(*(silent for _, silent in found)))

    def _in_doubt(self, units: Sequence[UnitV1], votes: Votes,
                  verdicts: Sequence[Verdict]) -> frozenset[str]:
        """The rows the table would ask about, but for those a rule holds by what is stored."""
        ask = {number for line in self._table([unit.model_copy(update={
            "votes": votes.get((unit.n, unit.row), ())}) for unit in units], answerable=False).ask
            for number in line}
        return frozenset(unit.row for unit in units if unit.n in ask) - {
            verdict.row for verdict in verdicts if not verdict.whole}

    @staticmethod
    def _referents(
        proposal: Proposal, phrases: Sequence[str], pool: Mapping[str, CandidateRow],
    ) -> Proposal:
        """A singular description can fit several people or qualified objects."""
        from quotemem.core.judge_structure import (
            _singular_noun,  # pyright: ignore[reportPrivateUsage]
        )

        if len(phrases) != 1:
            return proposal
        possessive = bare_tie(phrases[0])
        article, _, rest = phrases[0].casefold().partition(" ")
        noun = possessive or (rest if article == "the" else "")
        words = token_seq(noun)
        if not words or _singular_noun(words[-1]) != words[-1]:
            return proposal
        people: set[str] = set()
        qualifiers: dict[str, dict[tuple[str, ...], list[str]]] = {}
        for mid, row in pool.items():
            if not row.readable or row.lifecycle != _ACTIVE:
                continue
            role = user_tie(row.called or tie_of(row.statement))
            ids = {row.entity_id, *row.about} - {_USER, ""}
            _, owned, description = row.statement.casefold().partition(USER_TIE_PREFIX)
            if possessive and len(ids) == 1 and (
                    role and token_contained(noun, role)
                    or owned and token_contained(noun, description)):
                people.update(ids)
            # Two different modifiers of the very same noun are not evidence
            # that the user's single description named both objects.
            verb = user_verb(row.statement)
            if not verb or not token_contained(noun, row.statement):
                continue
            for text in row.quote_texts:
                if user_verb(text) != verb:
                    continue
                tokens = token_seq(text)
                ends = [i for i in range(3, len(tokens)) if tokens[i:i + len(words)] == words]
                if len(ends) == 1:
                    key = tuple(tokens[2:ends[0]])
                    qualifiers.setdefault(verb, {}).setdefault(key, []).append(mid)
        if len(people) > 1:
            return replace(proposal, people=tuple(sorted(people)))
        ids_found = tuple(dict.fromkeys(mid for groups in qualifiers.values() if len(groups) > 1
                                        for group in groups.values() for mid in group))
        if len(ids_found) > 1:
            return replace(proposal, offered=ids_found)
        return proposal

    def _matching_people(
        self, record: ForgetRequestV1, rows: Iterable[CandidateRow],
    ) -> tuple[str, ...]:
        """A planner's single pick cannot resolve a name shared by two people."""
        targets = self._targets(record)
        if len(targets) != 1:
            return ()
        words = token_seq(targets[0])
        return tuple(sorted({person for row in rows
                             if words and row.readable and not row.sensitive
                             and len(_bearers(row)) == 1
                             and any(token_seq(name) == words for name in row.names)
                             for person in _bearers(row)}))

    def _shared_name(
        self, scope: ScopeV1, proposal: Proposal, phrase: str,
        pool: Mapping[str, CandidateRow], told_by: int | None,
    ) -> tuple[UnitV1, ...]:
        """Offer only the facts that give the one name written in an unanswered name request."""
        shared: dict[tuple[str, ...], dict[str, CandidateRow]] = {}
        for mid, row in pool.items():
            if (not row.readable or row.sensitive or row.lifecycle != _ACTIVE
                    or not _told_before(row, told_by) or len(_bearers(row)) != 1):
                continue
            for name in row.names:
                if shows(phrase, name) and shows(row.statement, name):
                    shared.setdefault(tuple(token_seq(name)), {})[mid] = row
        if len(shared) != 1:
            return ()
        matches, = shared.values()
        people = {person for row in matches.values() for person in _bearers(row)}
        if len(people) < 2:
            return ()
        return self._apart(scope, replace(proposal, people=tuple(sorted(people))), matches)

    def _apart(self, scope: ScopeV1, proposal: Proposal,
               pool: Mapping[str, CandidateRow]) -> tuple[UnitV1, ...]:
        """The numbers of a request only a question can settle; nothing for any other.

        One per person an asked name may mean, with every memory told of that person alone and
        all it takes along: what tells of two of them is in no number, so an answer gives one
        person away, never the other. A request for the name itself has one more per person,
        which takes the name alone. Or one per memory told in the period it names.
        """
        told = {memory_id: {row.entity_id, *row.about} - {_USER, ""}
                for memory_id, row in pool.items()}
        for memory_id, person in proposal.named_people.items():
            if memory_id in told and not told[memory_id] and person in proposal.people:
                told[memory_id] = {person}
        own = {person: [memory_id for memory_id in sorted(told) if told[memory_id] == {person}]
               for person in proposal.people}
        own = {person: ids for person, ids in own.items() if ids}
        if len(own) < 2:
            own = {memory_id: [memory_id] for memory_id in proposal.offered if memory_id in pool}
            told = {}
        if not own:
            return ()
        rows = dict(self._rows.heads(scope, [mid for ids in own.values() for mid in ids]))
        footprints = self._footprints(scope, rows, {})
        if told:
            # A linked row outside the pool still belongs to the people it names.
            for memory_id, row in rows.items():
                told.setdefault(memory_id, set()).update({row.entity_id, *row.about} - {_USER, ""})
            own = dict(sorted(own.items(), key=lambda item: item[1][0]))
        units: list[UnitV1] = []
        for change in (_REWORD, WHOLE) if told and proposal.naming else (WHOLE,):
            built = self._build(tuple(rows.values()), footprints, () if change == WHOLE else [
                offer for person, ids in own.items()
                for offer in nameless([rows[mid] for mid in ids if mid in rows], person)])
            for person, ids in own.items():
                theirs = {unit.n for unit in built if unit.row in ids and unit.change == change}
                found: dict[str, UnitV1] = {}
                for unit in built:
                    if unit.n in theirs and not (told.get(unit.row, set()) - {person}) and (
                            unit.row not in found or unit.change == WHOLE):
                        found[unit.row] = unit
                number = 1 + max((unit.n for unit in units), default=0)
                units += (unit.model_copy(update={"n": number}) for unit in found.values())
        return tuple(units)

    def _own_clauses(self, scope: ScopeV1, statements: Sequence[str],
                     phrases: Sequence[str], pool: Mapping[str, CandidateRow],
                     said: Sequence[tuple[QuoteSpanV1, str]]) -> list[tuple[QuoteSpanV1, str]]:
        """Each sentence without the clauses a memory quotes for a fact of its own. A consented
        source is withheld exactly as named, so the cut is made before anybody votes on it.
        Where it leaves no more than a name of what ``phrases`` ask for, the votes are asked
        about the words around it too (`_told_there`)."""
        quoted = {quote.evidence_id for row in pool.values() for quote in row.quotes}
        shared = [entry for entry in said if entry[0].evidence_id in quoted]
        if self._clauses is None or not shared or not statements:
            return list(said)
        cut = self._clauses(scope, statements, shared)
        return [*(piece for entry in said for piece in cut.get(entry[0], (entry,))),
                *self._told_there([piece for pieces in cut.values() for piece in pieces],
                                  phrases, pool)]

    def _candidates(self, scope: ScopeV1, proposal: Proposal, statements: Sequence[str],
                    pool: Mapping[str, CandidateRow],
                    told_by: int | None = None) -> dict[str, CandidateRow]:
        """Every row the request may be about, each read from the store.

        What the core finds by itself reaches only what the person told before the request
        was read (``told_by``, the record's receive order): a fact told again after it is
        new and is no candidate, whatever words it shares with the request.

        A proposal only names memories. Its rows' texts, revisions and quotes are not
        believed: the row is read again by its id, so a vote is always about what the
        store holds under that id. Any finder may be wrong or miss a row; a candidate can
        become a unit, never a write.
        """
        why = {row.memory_id: row.why for row in proposal.rows}
        named = dict.fromkeys((
            *why, *(offer.memory_id for offer in proposal.offers), *proposal.same_fact,
            *proposal.listed))
        rows = {memory_id: replace(row, why=why.get(memory_id) or row.why)
                for memory_id, row in self._rows.heads(scope, list(named)).items()}
        # What the old shadow would have hidden is offered, not hidden: the reach of a
        # forget stays, only the silence goes.
        after = {offer.memory_id: offer.after for offer in proposal.offers
                 if offer.after is not None and offer.memory_id in rows}
        others = [row for memory_id, row in pool.items() if memory_id not in rows]
        reached = self._reach([*rows.values(), *others], statements,
                              set(rows) - set(after), after) if statements else {}
        found = [memory_id for memory_id in reached if memory_id in pool and memory_id not in rows
                 and not _only_mentioned(pool[memory_id], rows.values())]
        # One attribute can occur in rows the pick treated differently. Its negative
        # picks also include unrelated rows, so widen only by this request's words.
        if proposal.kind == "attribute":
            terms = content_terms(" ".join(statements))
            found.extend(mid for mid in proposal.part
                         if mid in pool and mid not in rows and mid not in reached
                         and any(terms & content_terms(text) for text in (
                             pool[mid].statement, *pool[mid].quote_texts)))
        # Read with their links too: what a candidate replaced, and what replaced it. "The
        # old parking space" is a past memory and half of the statement that followed it.
        for memory_id, row in (self._rows.heads(scope, found).items() if found else ()):
            if _told_before(row, told_by):
                rows.setdefault(memory_id, replace(row, why=reached.get(memory_id, row.why)))
        return rows

    def _cited(self, scope: ScopeV1, rows: dict[str, CandidateRow],
               footprints: dict[str, Footprint], pool: Mapping[str, CandidateRow],
               picked: PickedSentences, told_by: int | None = None) -> None:
        """Offer every row whose only support cites bytes a candidate's plan, or a sentence
        that is a unit of its own, withholds.

        Withheld bytes hide a quote, never a statement, so such a row no longer leaves by
        itself when the sentence goes. It may tell the same fact: it becomes a candidate
        with its own dry plan, is voted like any other, and stays unless it was asked for.
        One about somebody a candidate only mentions tells another (`_only_mentioned`).
        """
        held: dict[str, list[tuple[int, int]]] = {}
        taken = {memory_id for footprint in footprints.values()
                 for memory_id, _ in footprint.taken}
        sources = picked.of_row
        spans = [*(span for footprint in footprints.values() for span in footprint.sources),
                 *(span for span, _ in picked.alone),
                 *(span for memory_id in taken if memory_id in rows
                   for span in rows[memory_id].quotes)]
        for span in spans:
            held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))

        def gone(span: QuoteSpanV1) -> bool:
            return any(span.byte_start < end and start < span.byte_end
                       for start, end in held.get(span.evidence_id, ()))

        bare = [memory_id for memory_id, row in pool.items()
                if memory_id not in rows and not _only_mentioned(row, rows.values())
                and row.quotes and all(
                    any(gone(row.quotes[index]) for index in group if index < len(row.quotes))
                    for group in row.groups or (tuple(range(len(row.quotes))),))]
        for memory_id, row in (self._rows.heads(scope, bare).items() if bare else ()):
            if memory_id not in rows and _told_before(row, told_by):
                rows[memory_id] = replace(row, why="bytes" if memory_id in bare else row.why)
                footprints[memory_id] = self._owner.footprint(
                    scope, ItemRef(memory_id=memory_id, revision_id=row.revision_id,
                                   part=_WHOLE_ITEM), sources=sources.get(memory_id, ()))
        if bare:
            self._plan_rows(scope, rows, footprints)

    def _footprints(self, scope: ScopeV1, rows: dict[str, CandidateRow],
                    sources: Mapping[str, tuple[QuoteSpanV1, ...]]) -> dict[str, Footprint]:
        """The owner's dry plan of taking each candidate whole, and the rows of its chain.

        ``sources`` are the sentences beside its quotes that tell the same fact as a row.

        A row the plan would take with its target becomes a candidate too, so the builder
        can show it under the target's number and the votes see it.
        """
        footprints: dict[str, Footprint] = {}
        for memory_id, row in list(rows.items()):
            footprints[memory_id] = self._owner.footprint(
                scope, ItemRef(memory_id=memory_id, revision_id=row.revision_id, part=_WHOLE_ITEM),
                sources=sources.get(memory_id, ()))
        self._plan_rows(scope, rows, footprints)
        return footprints

    def _plan_rows(self, scope: ScopeV1, rows: dict[str, CandidateRow],
                   footprints: dict[str, Footprint]) -> None:
        """Read into ``rows`` every memory a dry plan names beside its target.

        What the person told only after the request is no part of it, also when it replaces
        what the request takes: it stays and leaves the plans, so nobody votes on it.
        """
        chain = [memory_id for memory_id in dict.fromkeys(
            memory_id for footprint in footprints.values() for memory_id in plan_names(footprint))
            if memory_id not in rows]
        if not chain:
            return
        for memory_id, row in self._rows.heads(scope, chain).items():
            rows.setdefault(memory_id, replace(row, why=row.why or "chain"))
        beyond = [memory_id for memory_id in chain if memory_id not in rows]
        stay = {memory_id: row for memory_id, row in self._rows.given(scope, beyond).items()
                if memory_id in beyond} if beyond else {}
        if stay:
            footprints.update((memory_id, plan_without(footprint, rows[memory_id], stay))
                              for memory_id, footprint in footprints.items())

    @staticmethod
    def _bounded(units: Sequence[UnitV1]) -> tuple[UnitV1, ...]:
        """At most ``MAX_UNITS`` units, whole numbers only: a number is never cut in two."""
        kept: list[UnitV1] = []
        for number in sorted({unit.n for unit in units}):
            if number > MAX_UNITS:
                break
            group = [unit for unit in units if unit.n == number]
            if len(kept) + len(group) > MAX_UNITS:
                break
            kept += group
        return tuple(kept)

    def _asked_alone(
        self, message: str, shown: Sequence[Effect], *, send: Send, bind: Bind,
        first: Mapping[str, tuple[EffectAnswer, ...]] | None = None,
        names: Mapping[str, tuple[str, ...]] | None = None,
        missing: set[str] | None = None,
        disputed: set[str] | None = None,
        read: dict[str, tuple[EffectAnswer, ...]] | None = None,
    ) -> frozenset[str]:
        """Which additional losses, read separately, every one of four readers asked for.

        Reuse any first reading of the same items. Only one that asked for the item without
        exception needs a second one, by two more readers of one mind (``forget_beyond``). Any
        gap is reported so that the receipt names what remains unchecked. One the readers
        neither all asked for nor refused, a clause only partly requested among them, still
        needs to be named if it stays: it is ``disputed``. ``read`` takes every vote on each
        item. ``names`` are those shown beside an item, as in its first reading (`_answers`).
        """
        if first is None:
            first = self._answers(message, shown, send=send, bind=bind)
        votes = {e.memory_id: first.get(e.memory_id, ()) for e in shown}
        gaps = {key for key, given in votes.items() if unread(given)}
        pairs = [e for e in shown if e.after is None and not full(votes[e.memory_id])
                 and one_mind(votes[e.memory_id], _VOTE_ASKED)]
        again = self._answers(message, pairs, send=send, bind=bind, names=names,
                              rule="forget_beyond")
        gaps.update(e.memory_id for e in pairs if unread(again.get(e.memory_id, ())))
        votes.update({e.memory_id: (*votes[e.memory_id], *again.get(e.memory_id, ()))
                      for e in pairs})
        if missing is not None:
            missing.update(gaps)
        if disputed is not None:
            disputed.update(key for key, given in votes.items() if not (
                one_mind(given, _VOTE_ASKED) or is_refused(given)))
        if read is not None:
            read.update(votes)
        return frozenset(e.memory_id for e in shown if e.after is None
                         and full(votes[e.memory_id]) and one_mind(votes[e.memory_id], _VOTE_ASKED))

    def _one_end_each(
        self, message: str, offers: Sequence[Offer], final: tuple[UnitV1, ...],
        numbers: Iterable[int], rows: Mapping[str, CandidateRow], statements: Sequence[str],
        held: set[str], *, send: Send, bind: Bind, detail_readings: DetailReadings,
    ) -> tuple[UnitV1, ...]:
        """The units, where a cut takes two values in one detail ("on Monday afternoons") and
        only one of them is asked, with that one alone in it. A memory that can't lose it alone,
        and one whose votes are missing, goes into ``held``."""
        going = {(u.row, u.details[0]): u for u in final
                 if u.n in set(numbers) and u.change == _CUT and len(u.details) == 1}
        several = {(u.row, detail) for u in final if u.n in set(numbers) and u.change == _CUT
                   and len(u.details) > 1 for detail in u.details}
        cuts = {(o.memory_id, o.details[0]): o for o in offers if len(o.details) == 1
                and (o.memory_id, o.details[0]) in {*going, *several}}
        ends = [(key, a, b) for key, offer in cuts.items()
                for a, b in separate_ends(offer, rows[offer.memory_id], statements)]
        if not ends:
            return final
        ids = {text: f"end-{i}" for i, text in enumerate(dict.fromkeys(
            text for _, a, b in ends for text in (a, b)))}
        shown = [Effect(key, text) for text, key in ids.items()]
        first = self._answers(message, shown, send=send, bind=bind)
        held.update(key[0] for key, a, b in ends if not first.get(ids[a]) or not first.get(ids[b]))
        pairs = [(key, x, y) for key, a, b in ends for x, y in ((a, b), (b, a))
                 if one_mind(first.get(ids[x], ()), _VOTE_ASKED)]
        beside = {ids[y] for _, _, y in pairs}
        tallies: dict[str, tuple[EffectAnswer, ...]] = {}
        missing: set[str] = set()
        self._asked_alone(message, [e for e in shown if e.memory_id in beside],
                          first=first, send=send, bind=bind, read=tallies, missing=missing)

        def most(text: str) -> bool:
            given = tallies.get(ids[text], ())
            return full(given) and verdict(given) == _VOTE_ASKED

        alone: dict[tuple[str, tuple[int, int]], list[str]] = {}
        for key, x, y in pairs:
            if ids[y] in missing:
                held.add(key[0])
            elif not most(y):
                alone.setdefault(key, []).append(x)
        # A time of two words ("Monday afternoons") doesn't go whole when most votes refused one
        # of them and half of them asked for the other. A number beside a word is one date.
        for key, offer in cuts.items():
            halves = [(a, b) for at, a, b in ends if at == key
                      and content_terms(a) and content_terms(b)]
            if key in alone or len(halves) != 1 or any(
                    all(map(str.isdigit, content_terms(text))) for text in halves[0]) or not any(
                    part.kind == TIME and (part.start, part.end) == key[1]
                    for part in (offer.assignment.parts if offer.assignment else ())):
                continue
            given = [first.get(ids[text], ()) for text in halves[0]]
            asked = [text for text, votes in zip(halves[0], given, strict=True)
                     if half_asked(votes)]
            if all(given) and len(asked) == 1:
                alone[key] = asked
        changed: dict[int, UnitV1] = {}
        for key, texts in alone.items():
            cut = one_end(rows[key[0]], cuts[key], [x for x in texts if ids[x] not in tallies
                                                    or most(x)]) if key not in several else None
            if cut is None or key not in going:
                held.add(key[0])
                continue
            unit = going[key]
            changed[id(unit)] = unit.model_copy(update={
                "after": cut.after, "details": cut.details, "sources": cut.sources,
                "item": unit.item and unit.item.model_copy(update={
                    "after_digest": statement_digest(cut.after or "")})})
            detail_readings.narrow(
                unit, changed[id(unit)], rows[key[0]],
                [(a, b) for at, a, b in ends if at == key],
                {text: tallies.get(i, first.get(i, ())) for text, i in ids.items()})
        return tuple(changed.get(id(unit), unit) for unit in final)

    def _weighed(
        self, message: str, units: Sequence[UnitV1], eligible: Sequence[UnitV1],
        shown: Sequence[Effect], answers: Mapping[str, tuple[EffectAnswer, ...]],
        by: Mapping[str, Set[tuple[int, int]]], rows: Set[str], showing: Set[str],
        votes: dict[tuple[int, str], tuple[EffectAnswer, ...]], *, topics: Set[str],
        send: Send, bind: Bind, detail_readings: DetailReadings,
    ) -> tuple[dict[str, _Meant], set[str]]:
        """Of ``rows`` those of which a piece was meant, with the votes for that piece written
        into ``votes``, and of ``showing`` the others that go whole. Four readers are asked
        there, and for one of ``topics`` their majority is enough: the comparison has shown that
        no piece was meant. Otherwise every vote is needed."""
        pieced = self._detail_meant(
            message, units, answers, by, rows, topics=topics, send=send, bind=bind,
            detail_readings=detail_readings)
        for unit in units:
            found = pieced.get(unit.row)
            if found is None:
                continue
            key = unit.n, unit.row
            if _whole(unit):
                if _VOTE_ASKED in votes.get(key, ()):
                    votes[key] = as_votes(_PART)
            elif found.pieces and unit.details:
                votes[key] = as_votes(_VOTE_ASKED if frozenset(unit.details) == found.pieces
                                      else _NOT_ASKED)
        wholes = {effect_key(unit): unit.row for unit in eligible
                  if _whole(unit) and unit.row in showing - pieced.keys()}
        more = self._answers(message, [effect for effect in shown if effect.memory_id in wholes
                                       and not full(answers[effect.memory_id])],
                             send=send, bind=bind, rule="forget_beyond")
        votes_on = {row: (*answers[name], *more.get(name, ())) for name, row in wholes.items()}
        return pieced, {row for row, given in votes_on.items() if full(given) and (
            verdict(given) == _VOTE_ASKED if row in topics else one_mind(given, _VOTE_ASKED))}

    def _unasked_rest(
        self, message: str, units: Sequence[UnitV1],
        answers: Mapping[str, tuple[EffectAnswer, ...]],
        said: Mapping[str, Set[tuple[int, int]]],
        votes: dict[tuple[int, str], tuple[EffectAnswer, ...]], *, send: Send, bind: Bind,
    ) -> dict[str, _Meant]:
        """The memories most votes ask for whole though what is left of them is refused, held
        here from going whole.

        "The place I travelled to in December" says the month of "The user spent a holiday in
        Penang in December." Half of the votes or more refused "The user spent a holiday.",
        which doesn't say the month. So it is read once more with the details the request
        ``said``, and four votes without exception let the memory go whole. Where every vote
        asks for a detail, that detail goes and not the memory.
        """
        smaller = {unit.row for unit in units if unit.details
                   and one_mind(votes.get((unit.n, unit.row), ()), _VOTE_ASKED)}
        left: dict[str, str] = {}
        for unit in units:
            others = {piece.details[0] for piece in units if piece.row == unit.row
                      and len(piece.details) == 1} - set(said.get(unit.row, ()))
            rest = answers.get(remainder_key(unit.row), ())
            whole = next((answers.get(effect_key(one), ()) for one in units
                          if one.row == unit.row and _whole(one)), ())
            if (unit.after and others and unit.row in said.keys() - smaller
                    and set(unit.details) == others
                    and rest and verdict(rest) != _VOTE_ASKED
                    and verdict(whole) == _VOTE_ASKED):
                left[unit.row] = unit.after
        agreed = self._asked_alone(message, [
            Effect(_WITH_VALUE + row, text) for row, text in left.items()], send=send, bind=bind)
        held = {row: _Meant(frozenset(), settled=False) for row in left
                if _WITH_VALUE + row not in agreed}
        for unit in units:
            if unit.row in held and _whole(unit):
                votes[unit.n, unit.row] = as_votes(_PART)
        return held

    def _detail_meant(
        self, message: str, units: Sequence[UnitV1],
        answers: Mapping[str, tuple[EffectAnswer, ...]],
        by: Mapping[str, Set[tuple[int, int]]], rows: Set[str], *, topics: Set[str],
        send: Send, bind: Bind, detail_readings: DetailReadings,
    ) -> dict[str, _Meant]:
        """Of ``rows`` those of which a piece was meant, other than the value the request selects
        by (``by``): votes ask for the piece, and no fewer than for what the memory says
        without it.

        That is shown with the selecting value in it. Asked for "all events from December", no
        vote can tell whether "The user spent a holiday." is one of them; of "The user spent a
        holiday in December." each can. "Where I went in December" asks for the place more
        often. Both stand on one page and are read together, at most `_PIECE_READINGS` times,
        until enough votes part them (`Compared`). A tie is no consent to the whole and keeps the
        memory, unless a lasting majority without exception asks for what is left. A missing
        reading keeps it too. Only for ``topics``, the memories of a request most readers took for
        one about all of a thing, votes for what is left outweigh a piece that half of them ask
        for, and not even there when no vote asked for the rest without the value. Where no vote
        asks for either, the first ``answers`` tell whether the piece was asked for at all.
        """
        pieces: dict[str, list[UnitV1]] = {}
        for unit in units:
            if unit.row in rows and len(unit.details) == 1 and (
                    unit.details[0] not in by.get(unit.row, ())):
                pieces.setdefault(unit.row, []).append(unit)
        left = {unit.row: unit.after for unit in units if unit.after and unit.details
                and unit.row in pieces and set(unit.details) == {
                    piece.details[0] for piece in pieces[unit.row]}}
        unread: set[str] = set(pieces) - set(left)
        open_: set[str] = set(left)
        given: dict[str, tuple[EffectAnswer, ...]] = {}
        votes = {row: Compared() for row in pieces}
        sure: set[str] = set()
        for reading in range(1, _PIECE_READINGS + 1):
            if not open_:
                break
            keys = {effect_key(unit) for row in open_ for unit in pieces[row]}
            now = self._answers(message, [
                *(replace(effect, page=reading) for effect in effects([
                    unit for row in sorted(open_) for unit in pieces[row]])
                  if effect.memory_id in keys),
                *(Effect(_WITH_VALUE + row, left[row], page=reading) for row in sorted(open_))],
                send=send, bind=bind, rule="forget_compare")
            for row in sorted(open_):
                mine, rest = [effect_key(unit) for unit in pieces[row]], _WITH_VALUE + row
                if not all(now.get(key) for key in (*mine, rest)):
                    unread.add(row)
                    continue
                detail_readings.weigh(pieces[row], left[row], now, now[rest])
                given.update({key: (*given.get(key, ()), *now[key]) for key in (*mine, rest)})
                votes[row] = Compared.of((given[key] for key in mine), given[rest])
            # What every vote asks for with the value in it would still answer to the request
            # after a cut, so no cut can be the end of it.
            sure |= {row for row in open_ - unread
                     if votes[row].rest_asked and (row in topics or not votes[row].half)}
            open_ = {row for row in open_ - unread - sure if not votes[row].parted
                     or row not in topics and not votes[row].lasting}
        found: dict[str, _Meant] = {}
        for row, mine in pieces.items():
            total = votes[row]
            before = any(_VOTE_ASKED in answers.get(effect_key(unit), ()) for unit in mine)
            # Readers who took the request for one about a detail ("where I went in December")
            # want that detail: where half of the votes ask for a piece, the memory stays.
            half = total.most and _VOTE_ASKED not in answers.get(
                remainder_key(row), ()) if row in topics else total.half
            if row in unread or (total.piece or before) and (
                    half or row not in sure and total.piece >= total.rest):
                # Two readings have to agree on what most votes ask for; with fewer the first
                # votes are all there is.
                wanted = frozenset(unit.details[0] for unit in mine if (
                    Compared.of([given[effect_key(unit)]], given[_WITH_VALUE + row]).most
                    if total.readers else verdict(
                        answers.get(effect_key(unit), ())) == _VOTE_ASKED))
                found[row] = _Meant(wanted, settled=row not in unread
                                    and total.piece > total.rest)
        return found

    def _answers(
        self, message: str, shown: Sequence[Effect], *, send: Send, bind: Bind,
        question: str | None = None, original: str | None = None, needed: bool = False,
        names: Mapping[str, tuple[str, ...]] | None = None,
        rule: RuleName = "forget_ask", limited: Set[str] = frozenset(),
    ) -> Mapping[str, tuple[EffectAnswer, ...]]:
        """Every vote's answer for what is shown (``units.effects``). A row that cannot be
        shown, and a row whose page failed, has no answer: it is never taken by votes.

        With ``needed`` no question can make up for the votes: when none came at all, the
        provider is down, the record stays as it is and the same turn sent again asks anew.
        ``names`` are those shown beside an effect, by its id (``Proposal.all_of``).
        ``rule`` is the vote rule of these rows. ``limited`` are the ids that two votes asking
        for them do not settle (``forget_limited``).
        """
        if not shown or not message.strip():
            return {}
        if names:
            shown = tuple(replace(effect, about=unsaid(
                names.get(effect.memory_id, ()), effect.now)) for effect in shown)
        rules: dict[str, RuleName] = {
            effect.memory_id: "forget_limited" if effect.memory_id in limited else rule
            for effect in shown}
        answers = self._judge(message, shown, send=send, bind=bind, question=question,
                              original=original, rules=rules)
        if needed and not any(answers.values()):
            raise QuoteMemError("provider_unavailable", "The forget votes gave no answer")
        return answers

    # Consent and carry-out --------------------------------------------------------------
    def _decide(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
                at: At, carry: Carry, *, send: Send, bind: Bind, selects: bool,
                several: bool) -> Outcome:
        decision = self._settled_for(record, at)
        if not decision.take:
            return self._take(scope, grant, record, decision, at, carry, bind=bind)
        decision, waits = still_open(record.units, decision, self._asked_for(record),
                                     several=several)
        if waits and not selects and self._answerable(record, at):
            question = self._question(scope, record, decision, at, bind, waits=decision.take)
            if question is not None:
                return self._close_out(scope, record, _Ran(), at, question=question)
        record = self._supported(scope, record, decision.take, send=send, bind=bind)
        with self._accepted(scope, record, decision.take):
            return self._take(scope, grant, record, decision, at, carry, bind=bind)

    @contextmanager
    def _accepted(self, scope: ScopeV1, record: ForgetRequestV1,
                  numbers: Sequence[int]) -> Iterator[None]:
        """Hide the agreed changes before waiting. The store checks the heads in our turn."""
        with (self._owner.withhold_changes(scope, record, numbers),
              self._owner.erasure_turn(scope, patient=True)):
            yield

    def _take(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
              decision: Decision, at: At, carry: Carry, *, bind: Bind) -> Outcome:
        ran = self._run(scope, grant, record, decision.take, at.session_id, carry)
        # With nobody there nothing is asked: what is left was decided, and it is named.
        question = self._question(scope, record, decision, at, bind) if (
            decision.ask and self._answerable(record, at)) else None
        vetoed = {unit.n for unit in record.units if unit.protected and unit.asked}
        limited = record.limits or any(unit.protected for unit in record.units)
        if (limited and (decision.ask or vetoed) and not decision.take and question is None
                and self._answerable(record, at)):
            # The next chat turn can clarify a detail but cannot authorize the entire memory.
            pending = {u.n for u in record.units if u.protected}
            if record.limits:
                pending.update(n for line in decision.ask for n in line)
            protected = tuple(dict.fromkeys(unit.row for unit in record.units
                                             if unit.n in pending and unit.item is not None))
            if record.said.route != "chat" or record.said.role != _USER or not protected:
                return replace(self._close_out(
                    scope, record, ran, at, question=None), state="asked")
            now = self._clock()
            question = QuestionV1(
                ref=bind(QUESTION_PURPOSE, [record.id, list[list[int]](), at.turn]), shown=(),
                protected=protected, asked_at=now, expires_at=now + QUESTION_TTL_MS,
                waits_in_chat=True, turn=at.turn)
        return self._close_out(scope, record, ran, at, question=question)

    def _settled_for(self, record: ForgetRequestV1, at: At) -> Decision:
        """The table's decision over the stored votes, which hold the rules' verdicts
        (``forget.rules``) since the units were closed."""
        answerable = self._answerable(record, at)
        decision = self._table(record.units, answerable=answerable)
        # A choosable whole goes only by the person's pick: each is a line of its own.
        picks = [n for n in decision.take if any(
            unit.choosable for unit in record.units if unit.n == n)]
        if picks:
            decision = replace(decision, take=tuple(n for n in decision.take if n not in picks),
                               ask=(*decision.ask, *((n,) for n in picks)) if answerable
                               else decision.ask)
        # An unsafe edit is never a choice. The row can still be offered on its own,
        # with the scope of the whole memory made explicit.
        blocked = {u.row for u in record.units if u.basis and u.basis.blocked}
        if blocked and answerable:
            shown = {n for line in decision.ask for n in line}
            extra = tuple((u.n,) for u in record.units if u.row in blocked and _whole(u)
                          and not u.protected and u.n not in shown and u.n not in decision.take
                          and len(asked_about(record.of(u.n))) == 1)
            decision = replace(decision, ask=(*decision.ask, *extra))
        held = {unit.n for unit in record.units if unit.protected}
        if not held:
            return decision
        # What a change holds is about its own memory: it leaves by itself, named, and the
        # others stand.
        return replace(decision, take=tuple(n for n in decision.take if n not in held))

    @staticmethod
    def _answerable(record: ForgetRequestV1, at: At) -> bool:
        """Whether the person who asked can answer a question now: never in an import. Who is
        there is decided once, in ``forget_answers.somebody_there``."""
        return at.person and record.origin == _PERSON and not record.said.imported

    def _preview(self, scope: ScopeV1, record: ForgetRequestV1, at: At, *,
                 send: Send, bind: Bind, selects: bool = False, several: bool = False,
                 itself: Set[str] = frozenset()) -> Outcome:
        """Show what the votes allow and take none of it.

        A preview never stands in for the memory the request is about: while a whole memory
        most readings called the asked fact ``itself`` is in doubt, the person may take it,
        some vote asked for it or could not tell, and the agreed change touches no such
        memory, the person is asked first, as `_decide` asks (`still_open`), with that change as
        one more line: a preview takes nothing anyway. Agreed sentences alone take no memory at
        all, so they always wait then, and go with whichever memory the person picks. Any other
        row in doubt is named as left.
        """
        decision = self._settled_for(record, at)
        if not decision.take:
            question = self._question(scope, record, decision, at, bind, itself=itself) if (
                decision.ask and self._answerable(record, at)) else None
            return self._close_out(scope, record, _Ran(), at, question=question)
        open_decision, waits = still_open(record.units, decision, self._asked_for(record),
                                          several=several)
        doubted = {n for line in open_decision.ask for n in line}
        subject = {unit.n for unit in record.units if unit.row in itself and _whole(unit)
                   and not unit.protected and maybe_asked(unit.votes)}
        taken = [unit for unit in record.units if unit.n in decision.take]
        touched = {unit.row for unit in taken}
        sentences = all(unit.item is None for unit in taken)
        if ((waits or sentences) and not selects and subject & doubted and not touched & itself
                and self._answerable(record, at)):
            # Nothing is taken before the confirmation: the agreed change is one more choice.
            agreed = tuple(open_decision.take)
            asking = replace(open_decision, take=(),
                             ask=open_decision.ask if sentences else (*open_decision.ask, agreed))
            question = self._question(scope, record, asking, at, bind, itself=itself,
                                      waits=agreed if sentences else ())
            if question is not None:
                return self._close_out(scope, record, _Ran(), at, question=question)
        record = self._supported(scope, record, decision.take, send=send, bind=bind)
        now = self._clock()
        shown = (tuple(decision.take),)
        question = QuestionV1(
            ref=bind(QUESTION_PURPOSE, [record.id, [list(line) for line in shown], at.turn]),
            shown=shown, asked_at=now, expires_at=now + QUESTION_TTL_MS, waits_in_chat=False,
            preview=True, turn=at.turn)
        return self._close_out(scope, record, _Ran(), at, question=question)

    def shown_sources(self, scope: ScopeV1, record_id: str, *,
                      beside: Sequence[QuoteSpanV1] = ()) -> tuple[QuoteSpanV1, ...]:
        """The displayed sources not already covered by a displayed memory change.

        A citation is an upper bound. A separate source unit inside that citation
        still needs its own consent when the memory's permitted loss is smaller.
        """
        units = self._shown_units(scope, record_id)
        covered = tuple(span for unit in units if unit.item is not None for span in unit.sources
                        if any(place.evidence_id == span.evidence_id
                               and place.byte_start <= span.byte_start
                               and span.byte_end <= place.byte_end for place in beside))
        return tuple(dict.fromkeys(
            span for unit in units for span in unit.sources
            if not any(place.evidence_id == span.evidence_id
                       and place.byte_start <= span.byte_start
                       and span.byte_end <= place.byte_end for place in covered)))

    def _shown_units(self, scope: ScopeV1, record_id: str) -> tuple[UnitV1, ...]:
        record = self._record(scope, record_id)
        if record.question is None:
            return ()
        numbers = {number for line in record.question.shown for number in line}
        if record.answer is not None:
            numbers = set(record.answer.numbers)
        return tuple(unit for unit in record.units if unit.n in numbers)

    def _wordings(self, scope: ScopeV1, units: Sequence[UnitV1],
                  planned: Sequence[ForgetRewordV1]) -> tuple[ForgetRewordV1, ...]:
        """What the units leave, ready to write: a planner's object where it says exactly a
        unit's text, one computed from the stored row for every other."""
        worded = {unit.row: unit for unit in units if unit.after is not None}
        rows: Mapping[str, CandidateRow] = self._rows.heads(
            scope, list(worded)) if worded else {}
        # The store writes a wording on the memory's own quotes: one a planner rests on more of
        # the sentence is promised on what the unit leaves of them, as it will be written.
        ready = tuple(
            wording if wording.memory_id not in worded or wording.memory_id not in rows
            or rests_on(row := rows[wording.memory_id], wording.support)
            else wording.model_copy(update={
                "support": support_left(row, worded[wording.memory_id])}) for wording in planned)
        bare = [unit for unit in worded.values()
                if unit.row not in {wording.memory_id for wording in ready}]
        if not bare or self._embed is None:
            return ready
        return (*ready, *unit_wordings(self._embed, rows, bare))

    def shown_wordings(
        self, scope: ScopeV1, record_id: str, planned: Sequence[ForgetRewordV1] = (),
    ) -> tuple[ForgetRewordV1, ...]:
        """The wordings the shown lines of a record's standing question leave (`_wordings`)."""
        units = self._shown_units(scope, record_id)
        after = {unit.row: unit.after for unit in units}
        return self._wordings(scope, units, [
            wording for wording in planned if after.get(wording.memory_id) == wording.statement])

    def shown_wide(self, scope: ScopeV1, record_id: str) -> frozenset[str]:
        """The memories of the standing question that also tell another fact (`wide`)."""
        return wide(self._shown_units(scope, record_id))

    def asked_seed(self, scope: ScopeV1, record_id: str) -> ForgetSeedV1 | None:
        """The tombstone of a confirmed list's sentences when no memory goes with them: the
        person's words and what they take. None when the record holds neither."""
        record = self._record(scope, record_id)
        words = named_words(record)
        text = part_text(words, [unit for unit in self._shown_units(scope, record_id)
                                 if not (unit.item is not None and _whole(unit))]) or words
        if not text or self._embed is None:
            return None
        space, (vector,) = self._embed([text])
        return ForgetSeedV1(statement=text, embedding=list(vector), embedding_space=space)

    def stands(self, scope: ScopeV1, record_id: str) -> bool:
        """Whether a request prepared again goes on with this record: it has not ended, no
        answer was taken, and every memory its question shows is still as it was read."""
        record = self._record(scope, record_id)
        if record.state in _END_STATES or record.answer is not None:
            return False
        if record.question is None:
            return True
        numbers = {number for line in record.question.shown for number in line}
        shown = {unit.item.memory_id: unit for unit in record.units
                 if unit.n in numbers and unit.item is not None}
        heads = self._rows.heads(scope, list(shown))
        return self._clock() < record.question.expires_at and all(
            memory_id in heads and heads[memory_id].statement_digest == unit.statement_digest
            and unit.item is not None and heads[memory_id].revision_id == unit.item.revision_id
            for memory_id, unit in shown.items())

    def asked(self, scope: ScopeV1, record_id: str) -> tuple[str, ...]:
        """The asking words of a live record (`asked_words`)."""
        return asked_words(self._record(scope, record_id))

    def offered(self, scope: ScopeV1, record_id: str) -> frozenset[str]:
        """The memories a live record offers a change of."""
        return offered_rows(self._record(scope, record_id))

    def pick(self, scope: ScopeV1, record_id: str, at: At) -> Outcome:
        """What the answer on a record picked (`read_answer`), for a route that shows it once
        more before it is carried out. No search, no vote and no write to a memory. What
        somebody else took meanwhile is gone, as the answer asked: it is not shown."""
        record = self._record(scope, record_id)
        question, answer = record.question, record.answer
        if record.state != _OPEN or question is None or answer is None or not answer.numbers:
            return replace(self._ended(record), consumed=False)
        gone = self._gone(scope, record, answer.numbers)
        picked = tuple(n for n in answer.numbers if n not in gone)
        if not picked:
            return self._close_out(scope, record, _Ran(), at, question=None)
        shown = {number for line in question.shown for number in line}
        chosen = set(picked)
        going = {unit.row for unit in record.units if unit.n in chosen}
        return Outcome(
            record_id=record.id, state="asked", question=question,
            lines=self._lines(scope, record, question.model_copy(
                update={"shown": (picked,), "preview": True})),
            left=tuple(outcome_row(unit, PASSED_OVER) for unit in record.units
                       if unit.n in shown and unit.row not in going),
            mentions=self._of_the_picked(scope, record, going))

    def _of_the_picked(self, scope: ScopeV1, record: ForgetRequestV1,
                       going: Set[str]) -> tuple[OutcomeRow, ...]:
        """What else the store tells of the one person a number of "which of them" took: a
        line holds a bounded number of memories, and the answer names the rest.

        Nobody voted on such a question (`_apart`), and each of its numbers is one person.
        """
        if any(unit.votes for unit in record.units):
            return ()
        told = {row.memory_id: ({row.entity_id, *row.about} - {_USER, ""}, row)
                for row in self._rows.pool(scope)}
        people = {frozenset(told[row][0]) if row in told else frozenset[str]() for row in going}
        if not people or any(len(person) != 1 for person in people):
            return ()
        return tuple(
            OutcomeRow(n=0, memory_id=row.memory_id, revision_id=row.revision_id, change=WHOLE,
                       statement=row.statement, reason=STILL_MENTIONS)
            for about, row in told.values()
            if row.readable and frozenset(about) in people and row.memory_id not in going)

    def _run(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
             numbers: Sequence[int], session_id: str, carry: Carry) -> _Ran:
        """Carry out the numbers, then everything that follows a carry-out."""
        seen = self._before(CarriedOut(
            scope, grant, session_id, record, frozenset(numbers))) if numbers else None
        original = self.cut_rows(scope, record, numbers)
        ran = self._carried(scope, grant, record, numbers, session_id, carry)
        return replace(ran, before_cut=original, followed=self._followed(
            scope, grant, record.id, session_id, ran.done, ran.receipts, before=seen))

    def _followed(self, scope: ScopeV1, grant: PrincipalGrant, record_id: str, session_id: str,
                  taken: Collection[int], receipts: tuple[str, ...], *,
                  before: object = None) -> Followed:
        """The one place that follows a carry-out, on every route. The record is read again:
        it names the Runs that just wrote."""
        record = self._records.load(scope, record_id) if receipts else None
        if record is None:
            return Followed()
        return self._after(CarriedOut(
            scope, grant, session_id, record, frozenset(taken), receipts, before))

    def _carried(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
                 numbers: Sequence[int], session_id: str, carry: Carry) -> _Ran:
        """Carry out the numbers through the record's consent.

        A page refused as a whole is tried by number. The votes and the account belong
        to the original record across all pages.
        """
        done: set[int] = set()
        refused: dict[int, str] = {}
        receipts: list[str] = []
        withheld: list[QuoteSpanV1] = []
        complete = True
        pages = list(_rounds(record.units, numbers))
        while pages:
            page = pages.pop(0)
            try:
                one = self._carry(scope, grant, record, page, session_id, carry)
            except QuoteMemError as error:
                if error.code not in _RETRY_REASONS:
                    self._refused(scope, record, error, (*record.taken, *sorted(done)),
                                  receipts[-1] if receipts else record.receipt)
                    raise
                if len(page) == 1:
                    refused[page[0]] = error.code
                else:
                    pages[:0] = [(number,) for number in page]
                continue
            done |= one.done
            refused.update(one.refused)
            receipts += one.receipts
            withheld += one.withheld
            complete = complete and one.complete
        return _Ran(frozenset(done), refused, tuple(receipts), complete, tuple(withheld))

    def _refused(self, scope: ScopeV1, record: ForgetRequestV1, error: QuoteMemError,
                 taken: Sequence[int], receipt: str | None) -> None:
        """End a request the store refused for good. One that met a passing obstacle stays."""
        if error.code not in _PASSING:
            self._end(scope, record, _FAILED, taken, receipt)

    def _carry(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
               numbers: Sequence[int], session_id: str, carry: Carry) -> _Ran:
        """One consent, one carry-out. The wording a reworded item becomes is the unit's
        own after-text: a planner's wording object is passed on only when it says exactly
        that."""
        consent = self._records.consent(scope, record.id, numbers)
        # The list may hold a memory drawn from an agreed sentence since the votes.
        record = self._record(scope, record.id)
        wanted = set(numbers)
        chosen = [unit for unit in record.units if unit.n in wanted]
        after = consent.reworded()
        rewordings = self._wordings(scope, chosen, [
            wording for wording in carry.wordings
            if after.get(wording.memory_id) == statement_digest(wording.statement)])
        if self._embed is not None:
            carry = under_words(self._embed, record, chosen, carry)
        carried: Carried = self._owner.carry_out(
            scope, grant, session_id=session_id, consent=consent, rewordings=rewordings,
            seed=carry.seed, enforces=carry.enforces, naming=carry.naming,
            requests=carry.requests, bundles=carry.bundles)
        finished = {(item.memory_id, item.part) for item in carried.done}
        why = {(item.memory_id, item.part): reason for item, reason in carried.refused}
        done: set[int] = set()
        refused: dict[int, str] = {}
        for number in numbers:
            keys = [(unit.item.memory_id, unit.item.part) for unit in chosen
                    if unit.n == number and unit.item is not None]
            # A sentence is done when its own words are withheld, but for those a memory that
            # stays needs. One that stays for such a memory altogether is neither done nor
            # refused: the account names the memory.
            said = [span for unit in chosen if unit.n == number and unit.item is None
                    for span in unit.sources]
            shown = subtract_spans(said, carried.withheld)
            if (keys or said) and all(key in finished for key in keys) and not any(
                    token_seq(text) for _, text in self._rows.said(subtract_spans(
                        shown, [stay.span for stay in carried.changed.stays]))):
                if keys or shown != subtract_spans(said, ()):
                    done.add(number)
                continue
            refused[number] = next((why[key] for key in keys if key in why), "not_done")
        return _Ran(frozenset(done), refused, carried.receipts, carried.complete,
                    carried.withheld)

    # Questions --------------------------------------------------------------------------
    def _question(self, scope: ScopeV1, record: ForgetRequestV1, decision: Decision, at: At,
                  bind: Bind, *, waits: Sequence[int] = (),
                  itself: Set[str] = frozenset()) -> QuestionV1 | None:
        """The numbered question for the rows in doubt, ordered by how little goes: every
        smaller change, then "nothing", then each whole row. The first line never takes a
        whole memory, and "nothing" is always there. An administrator's record asks nobody.

        ``waits`` are the numbers every vote asked for that wait for the answer. The request may
        mean another memory instead, so one line takes them together and no other line does. A
        sentence alone is no other memory: when it says words of theirs, its line takes them too,
        and when they are sentences alone, every line takes them.

        ``itself``: the memories most readings called the asked fact. While every choice of
        one of them that a vote asked for, or could not tell, is held, no list stands in for it.
        """
        if record.origin != _PERSON:
            return None
        # An old value's number may also hold the older memory whole: the current one stays.
        smaller = {unit.n for unit in record.units if not _whole(unit)}
        whole = {unit.n for unit in record.units} - smaller
        numbers = list(dict.fromkeys(number for line in decision.ask for number in line))
        # A detail all readings leave open is a question for the person. A refusal
        # without a yes, or any refusal under a stated limit, keeps it off the list.
        blocked = {unit.n for unit in record.units if unit.details and (
            (_VOTE_ASKED not in unit.votes and not one_mind(unit.votes, _VOTE_UNSURE))
            or (record.limits and _NOT_ASKED in unit.votes))}
        protected = {unit.n for unit in record.units if unit.protected}
        blocked.update(protected)
        near = beside(record, {unit.row for unit in record.units if unit.n in decision.take})
        blocked.update(unit.n for unit in record.units if unit.row in near)
        if record.limits:
            blocked.update(whole)
        if at.protected:
            blocked.update(unit.n for unit in record.units if unit.row in at.protected
                           and (_whole(unit) or unit.details and _NOT_ASKED in unit.votes))
        # Removing a choice that exceeds the request does not answer the
        # question. Still offer the agreed changes alone or nothing.
        waiting = waits and protected.intersection(numbers)
        numbers = [n for n in numbers if n not in blocked]
        if not numbers and not waiting:
            return None
        # A list never offers only what stands beside the memory the request is about while
        # every choice of that memory is held: nobody could pick it. Nothing is asked then, and
        # the outcome names what stays.
        subjects = {unit.row for unit in record.units if unit.row in itself and _whole(unit)
                    and maybe_asked(unit.votes)}
        if not record.limits and any(all(unit.n in protected for unit in record.units
                                          if unit.row == row) for row in subjects):
            return None
        shown = as_lines([*(n for n in numbers if n not in whole),
                           *(n for n in numbers if n in whole)], record.units)
        room = set(_covering(shown, record.units, MAX_LINES - (2 if waits else 1)))
        shown = [line for line in shown if line in room]
        told = [span for unit in record.units if unit.n in waits for span in unit.sources]
        with_them = set(numbers) if all(
            unit.item is None for unit in record.units if unit.n in waits) else {
                unit.n for unit in record.units if unit.item is None
                and subtract_spans(told, unit.sources) != subtract_spans(told, ())}
        taking = [*([tuple(waits)] if waits else []),
                  *((*line, *waits) if with_them.intersection(line) else line for line in shown)]
        # A line stands where what it shows belongs, not what it takes along.
        rests = [whole.issuperset(line) for line in displayed(taking)]
        lines = (*(line for line, rest in zip(taking, rests, strict=True) if not rest), (),
                 *(line for line, rest in zip(taking, rests, strict=True) if rest))
        now = self._clock()
        in_chat = (at.person and record.said.role == _USER and not record.said.imported)
        return QuestionV1(
            ref=bind(QUESTION_PURPOSE, [record.id, [list(line) for line in lines], at.turn]),
            shown=lines, asked_at=now, expires_at=now + QUESTION_TTL_MS, waits_in_chat=in_chat,
            turn=at.turn)

    def _lines(self, scope: ScopeV1, record: ForgetRequestV1,
               question: QuestionV1 | None) -> tuple[Line, ...]:
        return question_lines(record.units, question, self._rows, scope)

    def _named(self, scope: ScopeV1, record: ForgetRequestV1, text: str, *,
               send: Send, bind: Bind) -> tuple[int, ...] | None:
        """Words must identify one line. Only explicit numbers can select several."""
        question = self._lines(scope, record, record.question)
        lines = [line for line in question if line.rows]
        if not lines or not text.strip():
            return None
        if numbered_reply(text) is not None:
            # The numbered choice already failed against this question.
            return ()
        numbers = {row.n for line in lines for row in line.rows}
        units = [unit for unit in asked_about(record.units) if unit.n in numbers]
        keys = {effect_key(unit) for unit in units}
        shown = [effect for effect in effects(units, lines=line_of(lines))
                 if effect.memory_id in keys and effect.line is not None]
        # A change that no vote has a form for, or that several lines take, is shown as they read.
        told = {effect.line for effect in shown}
        shown += [Effect(f"line:{line.n}", line.text, line=line.n) for line in lines
                  if line.n not in told]
        with self._keeping(scope, record):
            answers = self._answers(
                text, shown, send=send, bind=bind, original=record.words, needed=True,
                question=answered_beside(question))
        said = {line.n: {verdict(answers.get(effect.memory_id, ())) for effect in shown
                         if effect.line == line.n} for line in lines}
        if {one for each in said.values() for one in each} == {_NOT_ASKED}:
            return None
        named = [line for line in lines if said[line.n] == {_VOTE_ASKED}]
        if len(named) != 1:
            return ()
        chosen, = named
        # A split vote cannot choose between bearers of the same name.
        if any(effect.line == chosen.n and not one_mind(
                answers.get(effect.memory_id, ()), _VOTE_ASKED) for effect in shown):
            memories = list(dict.fromkeys(row.memory_id for line in lines
                                          for row in line.rows if row.memory_id))
            shared = _namesakes(self._rows.heads(scope, memories).values())
            if any(row.memory_id in shared for row in chosen.rows):
                return ()
        return (chosen.n,)

    # Ends and outcomes ------------------------------------------------------------------
    def _end(self, scope: ScopeV1, record: ForgetRequestV1, state: RecordState,
             taken: Sequence[int], receipt: str | None) -> None:
        self._records.end(scope, record.id, state, tuple(dict.fromkeys(taken)), receipt)

    def left_open(self, scope: ScopeV1, record: ForgetRequestV1, taken: Collection[int],
                  before: Mapping[str, CandidateRow]) -> LeftOpen:
        """Where the asked words can still be read once the numbers ``taken`` of a confirmed
        ``record`` went: the searches an answer in a chat makes (`_close_out`)."""
        numbers = sorted(taken)
        found = self.remaining(scope, record, numbers, before)
        given = self._still_given(scope, record, numbers, numbers, before)
        places = tuple(place for row in given for place in places_of(row))
        shown = tuple(place for row in _still_shown(record, numbers) for place in places_of(row))
        return LeftOpen((*places, *shown), None, places).joined(
            _by_the_search(record, taken, found))

    def remaining(self, scope: ScopeV1, record: ForgetRequestV1, taken: Collection[int],
                  before: Mapping[str, CandidateRow], refers: str = "") -> Found:
        """Check all readable carriers of the original targets, even if nothing went."""
        if not self._reader or record.admin_kind is not None or not (
                targets := self._targets(record, refers)):
            return Found()
        try:
            with self._reader.writer.write_scope():
                return self._reader.remaining(
                    scope, record, targets, taken, self._rows.pool(scope), before)
        except QuoteMemError:
            return Found(stop=UNFINISHED)

    def _close_out(self, scope: ScopeV1, record: ForgetRequestV1, ran: _Ran, at: At, *,
                   question: QuestionV1 | None) -> Outcome:
        """Write the record's move and its account, and say what the request did."""
        # What the forgets of this request wrote is on the stored record, also where one of them
        # ended on its way.
        current = self._records.load(scope, record.id)
        if current is not None:
            record = record.model_copy(update={
                "changed": current.changed, "replies_only": current.replies_only})
        went = record.changed is not None and record.changed.anything
        taken = tuple(dict.fromkeys((*record.taken, *sorted(ran.done))))
        receipt = ran.receipts[-1] if ran.receipts else record.receipt
        if question is not None:
            self._records.ask(scope, record.id, question)
            state: RecordState = "open"
        elif taken or went:
            state = _DONE
        else:
            state = _FAILED if ran.refused else _KEPT
        preview = question is not None and question.preview
        offered = set[int]() if question is None else {
            number for line in question.shown for number in line}
        # A preview names what would still tell the fact after its confirmation.
        goes = taken or (question.shown[0] if question is not None and preview else ())
        # Nor is anything searched for a person who picked no line, when nothing went before.
        passed = record.answer is not None and not record.answer.numbers and not taken
        found = Found() if question is not None or passed else self.remaining(
            scope, record, taken, ran.before_cut, at.refers)
        settled = _by_the_search(record, taken, found)
        leads: dict[tuple[str | None, object], tuple[LeftV1, OutcomeRow]] = {}
        given = self._still_given(scope, record, goes, taken, ran.before_cut)
        near = (*given, *self._leads(scope, record, ran, goes, taken))
        # What another finder says of a memory comes before the day it shares.
        for row in sorted((*near, *found.left), key=lambda row: row.reason == OWN_DAY):
            for place in places_of(row):
                leads.setdefault((place.memory_id, place.span or place.evidence_id), (place, row))
        # A check that says no and names neither a memory nor a message gave no answer.
        nowhere = tuple(row for row in near if not places_of(row))
        account = kept = close(
            record, [place for place, _ in leads.values()], self._rows, scope,
            taken=goes, stop=found.stop or ran.followed.stop or (
                None if ran.complete and not ran.refused and not nowhere else UNFINISHED),
            own=self._records.own_words(scope, record) if went else (),
            asks=preview, failed=bool(ran.refused) and not taken and not went,
            offered=frozenset() if preview else frozenset(offered),
            given=(*(place for row in given for place in places_of(row)), *settled.given),
            ruled_out=settled.ruled_out)
        if question is not None and not preview:
            account = asking(record.model_copy(update={"question": question, "taken": taken}), [
                place for place, _ in leads.values()])
        units = record.units
        touched = {unit.row for unit in units if unit.n in taken}
        done = tuple(outcome_row(unit) for unit in units if unit.n in ran.done)
        # A row one of whose numbers went is not listed again under its other numbers.
        left = tuple(
            outcome_row(unit, ran.refused.get(unit.n) or _reason(unit)) for unit in units
            if unit.n not in taken and unit.n not in offered
            and (unit.n in ran.refused or unit.row not in touched))
        outcome = _told(record, account, Outcome(
            record_id=record.id, state="nothing", done=done, left=left,
            question=None if question and question.protected else question,
            lines=self._lines(scope, record, question), receipts=ran.receipts,
            followed=ran.followed), {key: row for key, (_, row) in leads.items()}, taken)
        outcome = replace(outcome, mentions=(*outcome.mentions, *nowhere))
        if account.complete and self._handled:
            self._handled(scope, at.session_id, record, outcome)
        if question is None or not (preview or question.waits_in_chat):
            # The receipt of an answer is read from the record alone, also after a restart.
            self._records.keep_account(scope, record.id, kept)
        self._end(scope, record, state, taken, receipt)
        return outcome

    def _leads(self, scope: ScopeV1, record: ForgetRequestV1, ran: _Ran,
               goes: Sequence[int], taken: Sequence[int]) -> tuple[OutcomeRow, ...]:
        """What a search of the store finds that may still tell what was asked. The votes on
        each place decide what the account says of it (``forget.account``)."""
        units = record.units
        first: dict[str, UnitV1] = {}
        for unit in units:
            first.setdefault(unit.row, unit)
        shown = set[int]() if record.answer is None or record.question is None else {
            number for line in record.question.shown for number in line}
        return (
            *_still_shown(record, goes),
            *(outcome_row(unit, STILL_MENTIONS) for unit in (
                self._still_told(scope, record, taken, shown) if ran.done else ())),
            *(OutcomeRow(0, item.memory_id, item.revision_id, item.part, reason=STILL_MENTIONS)
              for item in record.mentions if item.memory_id not in first),
            *ran.followed.left)

    def _still_given(self, scope: ScopeV1, record: ForgetRequestV1, goes: Sequence[int],
                     taken: Sequence[int], before: Mapping[str, CandidateRow],
                     ) -> tuple[OutcomeRow, ...]:
        """The memories that still give the very words the request took out of another memory or
        a message, on every route. Whoever kept them, those words were asked for and can be
        read. ``before`` holds the changed memories as they were."""
        units = record.units
        shown = frozenset[int]() if record.answer is None or record.question is None else {
            number for line in record.question.shown for number in line}
        declined = {unit.row for unit in units if unit.n in shown} - {
            unit.row for unit in units if unit.n in goes}
        found = (
            *(unit for unit in (*self._words_left(scope, record, goes, before),
                                *self._resting_rows(scope, record, taken))
              if unit.row not in declined),
            *self._named_after(scope, record, goes, declined).values(),
            *self._picked_again(scope, record, goes, before).values())
        return (*(outcome_row(unit, STILL_MENTIONS) for unit in found),
                *self._said_in_memories(scope, record, taken, before))

    def cut_rows(self, scope: ScopeV1, record: ForgetRequestV1,
                 numbers: Collection[int]) -> Mapping[str, CandidateRow]:
        """The memories that the numbers cut or reword or a person picked, as they read now."""
        cut = [unit.row for unit in record.units if unit.n in numbers and unit.sources
               and (unit.change in (_CUT, _REWORD) or record.answer)]
        return self._rows.heads(scope, cut) if cut else {}

    def _picked_again(self, scope: ScopeV1, record: ForgetRequestV1, taken: Sequence[int],
                      before_cut: Mapping[str, CandidateRow]) -> dict[str, UnitV1]:
        """A choice authorizes a change, not a claim that a repeated value is gone.
        Require the very same source bytes or a correction of the same bearer."""
        if not record.answer:
            return {}
        cuts = [u for u in record.units if u.n in taken and u.now and u.after]
        if not cuts:
            return {}
        touched = {u.row for u in record.units if u.n in taken}
        peers = {u.row: u for u in record.units if u.item is not None and u.row not in touched
                 and (u.followed_by or not one_mind(u.votes, _NOT_ASKED))}
        if not peers:
            return {}
        heads = self._rows.given(scope, [*peers, *(u.row for u in cuts)])
        found: dict[str, UnitV1] = {}
        for cut in cuts:
            now, after = cut.now or "", cut.after or ""
            values = [*left_out(now, after), lost_words(now, after)]
            old = replaced_part(now) if cut.change == DROP_ASIDE else None
            head = heads.get(cut.row)
            if head is None:
                continue
            for key, unit in peers.items():
                row = heads.get(key)
                if not row or not row.readable:
                    continue
                # A choice can blank every citation of a predecessor but leave
                # the same person's full old name readable in its statement.
                if one_mind(unit.votes, _NOT_ASKED):
                    if (unit.followed_by == cut.row and unit.sources
                            and all(cites_cut((span,), cut.sources) for span in unit.sources)
                            and head.entity_id == row.entity_id and row.entity_id not in (_USER, "")
                            and old and (naming_value(after) or any(
                                gives_name(after, name) for name in head.names))
                            and token_contained(old[1], row.statement)
                            and not token_contained(old[1], after)):
                        found[key] = unit
                    continue
                # An old name can have a different bearer from its successor.
                # Require its own naming claim inside the predecessor's citation.
                name = naming_value(row.statement)
                if name and any(token_seq(name) == token_seq(value) for value in values) and any(
                        prior.n == cut.n and prior.followed_by == cut.row and _whole(prior)
                        and token_contained(name, prior.now or "")
                        and source.evidence_id == span.evidence_id
                        and source.byte_start <= span.byte_start
                        and source.byte_end >= span.byte_end
                        for prior in record.units for source in prior.sources
                        for span in row.quotes):
                    found[key] = unit
                    continue
                if _bearers(head) and _bearers(row) and not _bearers(head) & _bearers(row):
                    continue
                shared = cites_cut(cut.sources, row.quotes)
                if not shared:
                    original = before_cut.get(cut.row, head)
                    shared = any(
                        token_seq(_before_edit(span, row) or _before_edit(span, original))
                        == token_seq(value) and token_contained(value, row.statement)
                        for span in cited_inside(cut.sources, row.quotes)
                        for value in values if token_seq(value))
                correction = replaced_part(row.statement)
                if shared:
                    check = row.statement
                elif correction and head.entity_id == row.entity_id and (
                        _bearers(head) == _bearers(row)):
                    check = correction[1]
                else:
                    continue
                if any(token_seq(value) and not token_contained(value, after)
                       and token_contained(value, check) for value in values):
                    found[key] = unit
        return found

    def _named_after(self, scope: ScopeV1, record: ForgetRequestV1,
                     taken: Sequence[int], declined: Set[str]) -> dict[str, UnitV1]:
        """An answer narrows the write. It cannot certify absence of the exact requested
        name on that bearer or of the whole field whose old value alone was taken."""
        if not taken or len(record.named) != 1 or record.limits or record.selects:
            return {}
        phrases = self._phrases(record)
        if len(phrases) != 1:
            return {}
        phrase, = phrases
        changed = {u.row: u for u in record.units if u.n in taken and u.item is not None
                   and u.change in (_REWORD, DROP_ASIDE)}
        if not changed:
            return {}
        others = {u.row: u for u in record.units if u.row in declined and u.item is not None}
        rows = self._rows.heads(scope, [*changed, *others])
        left: dict[str, UnitV1] = {}
        for mid, unit in changed.items():
            row = rows.get(mid)
            if not row or not row.readable:
                continue
            if unit.change == DROP_ASIDE:
                if row.statement == unit.after and any(
                        token_contained(phrase, text) for text in row.quote_texts):
                    left[mid] = unit
                continue
            if (not record.whole or row.entity_id in (_USER, "")
                    or not token_contained(phrase, unit.now or "")
                    or token_contained(phrase, unit.after or "")):
                continue
            for key, other in others.items():
                peer = rows.get(key)
                if (peer and peer.readable and row.entity_id in _bearers(peer)
                        and token_contained(phrase, peer.statement)
                        and any(token_seq(name) == token_seq(phrase) for name in peer.names)):
                    left[key] = other
        return left

    def _words_left(self, scope: ScopeV1, record: ForgetRequestV1,
                    taken: Sequence[int],
                    before_cut: Mapping[str, CandidateRow]) -> tuple[UnitV1, ...]:
        """One unit of each voted memory that still says what the request took out of the
        messages, when no memory was taken: a name or a place gone there and kept in the list is
        not forgotten. Beside a taken memory the same word may stay: another fact says it.

        A name taken out of one memory is looked for in every other one about its bearer.

        A memory about somebody else says the word of another bearer."""
        gone = [unit for unit in record.units if unit.n in taken]
        names = [(unit, name) for unit in gone if (name := name_taken(unit)) is not None]
        cuts = [unit for unit in gone if unit.change == _CUT and unit.sources]
        if not names and not cuts and any(unit.item is not None for unit in gone):
            return ()
        changed = {unit.row for unit in gone}
        stay = {unit.row: unit for unit in record.units
                if unit.item is not None and unit.row not in changed}
        if not stay:
            return ()
        meant = [unit.row for unit, _ in names] + [unit.row for unit in cuts]
        if not meant:
            meant = [item.memory_id for item in record.mentions]
        rows = self._rows.heads(scope, list(dict.fromkeys((*stay, *meant))))
        # A memory that lost a name is about its bearer as it was before.
        original = {**rows, **before_cut}
        about = {memory_id: _bearers(row) for memory_id, row in original.items()}
        whose = frozenset[str]().union(
            *(about.get(memory_id, frozenset()) for memory_id in meant))

        support: dict[str, set[QuoteSpanV1]] = {}
        for whole in record.units:
            if _whole(whole):
                support.setdefault(whole.row, set()).update(whole.sources)

        def remains(row: CandidateRow) -> bool:
            people = about[row.memory_id]
            if any(unit.row in original and people & _bearers(original[unit.row])
                   and _cut_name(unit, row, original[unit.row], support.get(unit.row, set()))
                   for unit in cuts):
                return True
            if not names and not cuts:
                return (not whose or not people or bool(people & whose)) and any(
                    unit.now is not None and token_contained(unit.now, row.statement)
                    for unit in gone)
            for unit, name in names:
                if not people & about.get(unit.row, frozenset()):
                    continue
                # Match the removed words, even where the name and its verb
                # were written together. Keep each spelling with its bearer.
                now, after = unit.now or "", unit.after or ""
                forms = (name, lost_words(now, after), *row.names, *row.labels)
                if any(token_contained(form, now) and not token_contained(form, after)
                       and token_contained(form, row.statement) for form in forms):
                    return True
            return False

        return tuple(unit for key, unit in stay.items()
                     if (row := rows.get(key)) and row.readable and remains(row))

    def _naming_citations(
        self, scope: ScopeV1, record: ForgetRequestV1, gone: Sequence[UnitV1],
        before: Mapping[str, CandidateRow],
    ) -> tuple[OutcomeRow, ...]:
        """A choice cannot certify a spelling gone while a readable naming statement
        still gives it on the very citation taken, even in an earlier version."""
        if not record.answer or record.limits or record.selects:
            return ()
        edits = [u for u in gone if u.change == DROP_ASIDE and u.row in before and u.sources]
        phrases = self._phrases(record)
        named = [p for p in phrases if any(u.item is None and u.now
                 and token_seq(u.now) == token_seq(p) for u in gone)]
        removed = [u for u in gone if u.item and _whole(u) and u.sources] if named else []
        if not edits and not removed:
            return ()

        def shares(unit: UnitV1, quotes: Sequence[QuoteSpanV1]) -> bool:
            return cites_cut(unit.sources, quotes) or cites_cut(quotes, unit.sources)

        found: dict[str, OutcomeRow] = {}
        if edits:
            # Numbered predecessors are already checked with their own
            # votes and correction links. Only an unoffered identity is new.
            numbered = {u.row for u in record.units}
            asked = asked_words(record)
            for row in self._rows.pool(scope):
                if (row.memory_id in numbered or not row.readable
                        or row.entity_id in (_USER, "") or not row.names):
                    continue
                if any(before[u.row].entity_id == row.entity_id and shares(u, row.quotes)
                       and token_contained(name, row.statement)
                       and token_contained(name, u.now or "")
                       and not token_contained(name, u.after or "")
                       and any(token_contained(name, word) for word in asked)
                       for u in edits for name in row.names):
                    found[row.memory_id] = OutcomeRow(
                        0, row.memory_id, row.revision_id, WHOLE, reason=STILL_MENTIONS)
        if removed:
            # A name taken as its own number may be the prior spelling of
            # a kept identity. Only the name may differ between the two texts.
            rows = self._rows.given(scope, [item.memory_id for item in record.mentions])
            for row in rows.values():
                if not row.readable or not row.earlier or not row.names:
                    continue
                # Equal statements in two revisions may have different sources.
                prior = row.prior_sources
                if not prior and len(row.earlier) == 1:
                    (key, earlier), = row.earlier
                    prior = ((key, earlier, row.earlier_quotes),)
                for revision, text, quotes in prior:
                    if any(shares(u, quotes) and token_contained(old, u.now or "")
                           and token_contained(old, text)
                           and text.replace(old, new) == row.statement
                           for u in removed for old in named for new in row.names if old != new):
                        found[row.memory_id] = OutcomeRow(
                            0, row.memory_id, revision, WHOLE, reason=STILL_MENTIONS)
                        break
        return tuple(found.values())[:MAX_UNITS]

    def _said_in_memories(
        self, scope: ScopeV1, record: ForgetRequestV1, taken: Sequence[int],
        before: Mapping[str, CandidateRow],
    ) -> tuple[OutcomeRow, ...]:
        """When only words of messages went and no memory changed: every readable memory nobody
        voted on that still says them, itself or in its quotes. A request that took the
        person's own "nine o'clock" and left "The shift starts at nine" forgot nothing."""
        gone = [unit for unit in record.units if unit.n in taken]
        words = [unit.now for unit in gone if unit.now]
        if any(unit.item is not None for unit in gone):
            return self._naming_citations(scope, record, gone, before)
        if not words:
            return ()
        voted = {unit.row for unit in record.units}
        pool = {row.memory_id: row for row in self._rows.pool(scope)}
        about = {memory_id: {row.entity_id, *row.about} - {_USER, ""}
                 for memory_id, row in pool.items()}
        whose = set[str]().union(*(about.get(item.memory_id, set()) for item in record.mentions))
        # A memory about somebody else says the word of another bearer.
        return tuple(
            OutcomeRow(0, row.memory_id, row.revision_id, WHOLE, row.statement,
                       reason=STILL_MENTIONS)
            for memory_id, row in pool.items() if row.readable and memory_id not in voted
            and (not about[memory_id] or about[memory_id] & whose)
            and any(token_contained(word, text) for word in words
                    for text in (row.statement, *row.quote_texts)))[:MAX_UNITS]

    def _resting_rows(self, scope: ScopeV1, record: ForgetRequestV1,
                      taken: Sequence[int]) -> tuple[UnitV1, ...]:
        """One unit of each memory that stays although the sentence it rests on went.

        The votes called the sentence asked and the memory not: one of the two is wrong. When
        no memory resting on that sentence went with it, the one that stays was all the store
        had of it, so it is named and the reply does not say "forgotten". Where another memory
        of the sentence went, that one told the asked fact and this one tells its own. A memory
        whose quote only lost some of its words still rests on the others."""
        changed = {unit.row for unit in record.units if unit.n in taken and unit.item is not None}
        sentences = [span for unit in record.units if unit.n in taken and unit.item is None
                     for span in unit.sources]
        if not sentences:
            return ()

        def rests(spans: Iterable[QuoteSpanV1]) -> set[int]:
            return {at for at, held in enumerate(sentences) for span in spans
                    if span.evidence_id == held.evidence_id
                    and span.byte_start < held.byte_end and held.byte_start < span.byte_end}

        told = rests(span for unit in record.units if unit.row in changed for span in unit.sources)
        stay = {unit.row: unit for unit in record.units if unit.item is not None
                and unit.row not in changed and unit.now is not None}
        if not stay:
            return ()
        rows = self._rows.heads(scope, tuple(stay))
        return tuple(unit for row, unit in stay.items() if (head := rows.get(row)) is not None
                     and head.readable and not self._rows.said(head.quotes)
                     and rests(head.quotes) - told)

    def _still_told(self, scope: ScopeV1, record: ForgetRequestV1, taken: Sequence[int],
                    shown: Set[int]) -> tuple[UnitV1, ...]:
        """One unit of each row a read still gives as it was: the rows whose number was carried
        out and those left beside them (`told_beside`). The store is read again by the stored
        ids: what the owner reports is not believed.
        """
        units = {unit.row: unit for unit in (
            *(unit for unit in record.units if unit.n in taken and unit.item is not None
              and unit.item.part != PART_VERSIONS),
            *told_beside(record.units, set(taken), shown=set(shown) - set(taken)))}
        if not units:
            return ()
        heads = self._rows.given(scope, [
            row for row, unit in units.items() if unit.item is not None])
        return tuple(unit for row, unit in units.items() if (
            bool(self._rows.said(unit.sources)) if unit.item is None
            else (head := heads.get(row)) is not None and head.readable
            and head.statement_digest == unit.statement_digest
            and not (unit.n in taken and leaves_statement(unit))))

    def _standing(self, scope: ScopeV1, record: ForgetRequestV1) -> Outcome:
        """A record whose question stands: the same question, nothing new."""
        question = record.question
        return Outcome(
            record_id=record.id, state="asked",
            account=asking(record) if question is not None and not question.preview
            else Account.of(record),
            done=tuple(outcome_row(unit) for unit in record.units if unit.n in record.taken),
            question=None if question and question.protected else question,
            lines=self._lines(scope, record, question),
            receipts=() if record.receipt is None else (record.receipt,))

    def told(self, scope: ScopeV1, record_id: str, *, swept: bool = False) -> Outcome | None:
        """What the record of a request says where its reply was never kept: the question that
        waits, or what went. None for a request that was stopped before it did anything. With
        ``swept`` the values it asked for were taken since (`Account.swept`)."""
        record = self._records.load(scope, record_id)
        if record is None:
            return None
        account = Account.of(record)
        if account.state == ASKS:
            return self._standing(scope, record)
        if swept:
            account = account.swept(
                LeftOpen(), self._rows, scope, checking=account.checking)
        return self._ended(record, account) if account.state != NOTHING or record.state in (
            _DONE, _KEPT, _FAILED) else None

    @staticmethod
    def _ended(record: ForgetRequestV1, account: Account | None = None) -> Outcome:
        """What an ended record still says: its account, its numbers and its receipt. An end
        drops the units and the texts, so the rows are named by ids alone."""
        account = account or Account.of(record)
        went = () if account.state == NOTHING or account.changed is None else tuple(
            OutcomeRow(0, memory_id, "", _WHOLE_ITEM) for memory_id in account.changed.taken)
        return _told(record, account, Outcome(
            record_id=record.id, state="nothing", done=went, replayed=True,
            receipts=() if record.receipt is None else (record.receipt,)), {}, record.taken)


def store_core(
    writer: Writer, owner: ForgetOwner, records: Records, *, judge: Judge, reach: Reach,
    clock: Callable[[], int], sentences: Sentences = no_sentences,
    after: Callable[[CarriedOut], Followed] = NOTHING_AFTER,
    before: Callable[[CarriedOut], object] = _nothing_before, clauses: Clauses | None = None,
    about: About | None = None, parts: Parts = no_parts,
    embed: Embed | None = None,
    answer_parts: AnswerParts = whole_answer, stored: StoredReader = no_stored,
    nearby: Nearby | None = None,
    handled: Callable[[ScopeV1, str, ForgetRequestV1, Outcome], None] | None = None,
) -> ForgetCore:
    """The core of one workspace over its store: the real unit builder, the real decision
    table and the store's rows as candidates (``service.forget_rows.StoreRows``).

    ``records`` is the store's request records bound to the same Writer
    (``store.forget_request``); ``owner`` the workspace's ``ForgetOwner``.
    """
    from quotemem.forget.decide import decide
    from quotemem.forget.units import build_units
    from quotemem.service.forget_rows import StoreRows
    from quotemem.service.forget_sequence import RequestVotes

    rows = StoreRows(writer, clock)
    return ForgetCore(records=records, owner=owner, judge=judge, reach=reach,
                      rows=rows, messages=rows.standing, review=rows.review,
                      reader=ScopeReader(writer, clock), nearby=nearby, handled=handled,
                      build=build_units, table=decide,
                      clock=clock, sentences=sentences, answer_parts=answer_parts,
                      after=after, before=before, clauses=clauses, about=about,
                      parts=parts, embed=embed, stored=stored,
                      support=owner.pending_support,
                      votes_kept=lambda scope, record_id: KeptBook(
                          RequestVotes(writer, clock, scope, record_id)))
