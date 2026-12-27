"""Build the numbered units of a request from stored rows, never from the request's words.

A unit states one change to one row with its exact result. Code builds it from what the store
holds: the row, the owner's dry footprint, the row's own replaced value, a part reading, a
stored tie. A row that nothing would change is not a unit, so it can stop nothing.

Rows that belong together share a number. The replaced half of a statement ("..., not the
erhu") goes with the older memory it replaced, found by the stored link. Every memory that
shows one name goes with the others. A correction goes with what it corrected.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence, Set
from contextlib import suppress
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Final, get_args

from quotemem.core.descriptor_repair import takes_a_pronoun
from quotemem.core.ended_parts import replaced_part, replaced_text
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import (
    PART_REWORD,
    PART_VERSIONS,
    PART_WHOLE,
    VOTE_NOT_ASKED,
    VOTE_PART,
    VOTE_UNSURE,
    EffectAnswer,
    ItemPart,
    ItemRef,
)
from quotemem.core.forget_detail import EN_PLAIN, choice_number
from quotemem.core.forget_left import in_longer_name, value_candidates, verb_stem
from quotemem.core.forget_match import (
    HONORIFIC,
    asserted_user_tie,
    chain_ties,
    command_body,
    name_request,
    negated,
    probe,
    stated_role,
    subject_description,
    tied_name,
    told_tie,
)
from quotemem.core.forget_match import ties as tie_words
from quotemem.core.forget_parts import Parts
from quotemem.core.forget_reword import (
    asked_values,
    existence_of,
    field_assignment,
    keeps_language,
    kind_of,
    left_out,
    member_removed,
    names_bearer,
    owned_by,
    owner_has,
    reworded_statement,
    shows,
    telling_clauses,
    thing_named,
    tie_named,
    value_pattern,
)
from quotemem.core.forgotten_names import (
    NEUTRAL,
    USER_TIE_PREFIX,
    ForgottenName,
    denial_start,
    gives_name,
    occurrences,
    reword,
    user_tie,
)
from quotemem.core.judge_structure import ended_parts
from quotemem.core.privacy import clause_pieces, clause_words, naming_value, support_words
from quotemem.core.recall_agent import GENERIC, STOP, content_terms, word_stem
from quotemem.core.statement import (
    canonical_statement,
    statement_digest,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.core.written_names import fold, is_initials, latin_words, misspelt_in, near_spelling
from quotemem.decide.policy import (
    as_votes,
    at_most,
    even,
    is_refused,
    one_mind,
    together,
    verdict,
)
from quotemem.forget.effect import Effect
from quotemem.forget.guard import same_statement
from quotemem.forget.limits import marks
from quotemem.forget.request_record import (
    ASKED,
    CUT,
    DROP_ASIDE,
    MAX_UNITS,
    REWORD,
    SENTENCE_ONLY,
    Change,
    PartBindingV1,
    UnitV1,
)

_CHANGES: Final[tuple[Change, ...]] = get_args(Change.__value__)
_LOSS_ORDER: Final[Mapping[Change, int]] = {
    change: at for at, change in enumerate(sorted(_CHANGES, key=lambda c: c == PART_WHOLE))}
"""The changes of one memory, the one that loses least first."""
_ACTIVE: Final = "active"
type _Quote = tuple[QuoteSpanV1, str]


@dataclass(frozen=True, slots=True)
class CandidateRow:
    """One stored memory a request may be about, as the unit builder reads it.

    Any finder may supply it (Search, vectors, a planner's proposal, the old shadow's reach,
    a head whose only support is to be withheld) and any finder may be wrong: a candidate
    can become a unit, never a write.
    """

    memory_id: str
    revision_id: str
    statement: str = field(repr=False)
    statement_digest: str
    lifecycle: str
    """The Item's ``lifecycle_state``: a past row is a candidate too."""
    readable: bool
    quotes: tuple[QuoteSpanV1, ...] = ()
    quote_texts: tuple[str, ...] = field(default=(), repr=False)
    """The readable text of each quote, in order; "" for one that is withheld."""
    groups: tuple[tuple[int, ...], ...] = ()
    entity_id: str = ""
    about: tuple[str, ...] = ()
    names: tuple[str, ...] = field(default=(), repr=False)
    """The names the memory gives its entities."""
    labels: tuple[str, ...] = field(default=(), repr=False)
    """What the memory calls an entity nobody named in a fact: "Omar" of "My teammate Omar
    sails.". No name a forget takes, but it says who bears one."""
    people: tuple[tuple[str, ...], ...] = field(default=(), repr=False)
    """The people the memory is about beside the user, each by what it calls them."""
    keywords: tuple[str, ...] = field(default=(), repr=False)
    earlier: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    """(revision id, statement) of each earlier version that still reads and that a
    correction or an update replaced: never one that a supplement or a merge only extended."""
    earlier_quotes: tuple[QuoteSpanV1, ...] = ()
    """What those earlier versions quote."""
    wrong: tuple[QuoteSpanV1, ...] = ()
    """Where the messages tell a mistake that the statement itself calls wrong
    (``candidate_rows.corrected_words``): the words that go with the memory. An earlier version
    that it does not name is voted by itself."""
    replaces: tuple[str, ...] = ()
    """The memories this row's versions ended or revised, by link."""
    around: tuple[tuple[QuoteSpanV1, str], ...] = field(default=(), repr=False)
    """The sentence of each quote that is only a part of it."""
    corrects: tuple[tuple[str, str], ...] = ()
    """(memory id, revision id) of each version a ``corrects_history`` link of this row
    targets: they share the row's number."""
    received_seq: int | None = None
    """The newest ``ingested_commit_seq`` among the user's own quotes: the reach bound."""
    maybe: tuple[str, ...] = ()
    """The bearers an Add held this row's one bearer apart from because it could not settle
    whether they are the same: "Maxx" beside "Max". Recorded by that Add, never read from
    how alike two names are."""
    confirmed_person: bool = False
    """The memory has a single bearer whose spellings the owner joined by hand."""
    called: tuple[str, str] | None = field(default=None, repr=False)
    """The name and the tie to the user the memory gives its one bearer ("Omar", "the user's
    cousin"), where the Add that stored it never settled who bears a name."""
    why: str = ""
    """Which finder offered it; shown nowhere, kept for the outcome's counts."""
    sensitive: bool = False
    """Whether the memory is marked sensitive: a reply counts it and does not quote it."""
    prior_sources: tuple[tuple[str, str, tuple[QuoteSpanV1, ...]], ...] = field(
        default=(), repr=False, compare=False)
    """Citations by revision for readback. A pooled citation cannot identify its version."""


@dataclass(frozen=True, slots=True)
class Offer:
    """One change a proposer suggests for a row; the builder turns it into a unit or drops it."""

    memory_id: str
    change: Change
    after: str | None = field(default=None, repr=False)
    """The proposed statement after a ``cut`` or ``reword``; ``drop_aside`` computes its own."""
    group: str | None = None
    """Offers sharing a group key share one number (every row of one name)."""
    sources: tuple[QuoteSpanV1, ...] = ()
    """The quoted bytes that tell what the proposed statement leaves out."""
    details: tuple[tuple[int, int], ...] = ()
    """For a ``cut``: the byte ranges of the statement that tell the details it leaves out."""
    thing: bool = field(default=False, compare=False)
    """The memory only gives a name, and the ``after`` says that its bearer is there."""
    empty: bool = False
    """The ``after`` says nothing: one word is left beside the subject ("The user lived.")."""
    assignment: Parts | None = field(default=None, repr=False, compare=False)
    """The reading behind the offer, including the values of its individual parts."""
    rendered: tuple[tuple[str, str], ...] = field(default=(), repr=False, compare=False)
    """Single named values and their exact remainders already computed for this memory."""


@dataclass(frozen=True, slots=True)
class Footprint:
    """What the owner's dry plan for one target would change (``ForgetOwner.footprint``).

    Row facts only. ``taken`` and ``reworded`` are every memory the plan would delete or
    rewrite, the target included: the builder puts them under the target's number.
    """

    target: ItemRef
    taken: tuple[tuple[str, str], ...] = ()
    """(memory id, head revision id) of each memory the plan deletes with every version."""
    reworded: tuple[tuple[str, str, str], ...] = ()
    """(memory id, head revision id, statement digest after) of each memory it rewrites."""
    versions: tuple[str, ...] = ()
    """The memories whose earlier versions go while their head stays."""
    sources: tuple[QuoteSpanV1, ...] = ()
    """The bytes the plan withholds."""
    ended: tuple[str, ...] = ()
    """The past memories that keep their end on their own row once an update link goes."""
    appears: tuple[tuple[str, str], ...] = ()
    """(memory id, revision id) of versions the plan would make readable again; a plan with any
    is refused, so the builder adds what brings them back to the same number."""
    contradicts: tuple[tuple[str, str], ...] = ()
    """(memory id, revision id) of each standing memory the plan leaves without the one that
    contradicts it. It stays as it is and is a change of its own, with its own votes."""
    refused: str | None = None
    """The reason code when the plan cannot run at all (bounds, a missing row)."""


def _part(change: Change) -> ItemPart:
    """What a change covers of its memory: all of it, its earlier versions or its wording."""
    return change if change in (PART_WHOLE, PART_VERSIONS) else PART_REWORD


@dataclass(slots=True)
class _Number:
    """The members of one number while it is put together."""

    row: int
    change: Change
    units: dict[str, tuple[ItemRef, Change, str | None, str | None, str,
                           tuple[QuoteSpanV1, ...]]]
    details: tuple[tuple[int, int], ...] = ()
    bindings: dict[str, tuple[PartBindingV1, ...]] = field(
        default_factory=dict[str, tuple[PartBindingV1, ...]])


def _within(span: QuoteSpanV1, text: str, low: int, high: int) -> QuoteSpanV1 | None:
    """A character range of a quote's text as a span of its Evidence, from its first word."""
    words = token_seq(text[low:high])
    if not words:
        return None
    while not token_seq(text[low:low + 1]):
        low += 1
    start = span.byte_start + len(text[:low].encode())
    return span.model_copy(update={
        "byte_start": start, "byte_end": start + len(text[low:high].encode())})


def _merged(spans: Iterable[QuoteSpanV1]) -> tuple[QuoteSpanV1, ...]:
    """The spans in order, overlapping ones joined."""
    found: list[QuoteSpanV1] = []
    for span in sorted(spans, key=lambda s: (s.evidence_id, s.byte_start, s.byte_end)):
        last = found[-1] if found else None
        if (last is not None and last.evidence_id == span.evidence_id
                and span.byte_start <= last.byte_end):
            found[-1] = last.model_copy(update={"byte_end": max(last.byte_end, span.byte_end)})
        else:
            found.append(span)
    return tuple(found)


def rested_no_more(
    row: CandidateRow, support: Iterable[Iterable[QuoteSpanV1]], told: Sequence[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """The bytes a planner's rewording gives up: what the plan withholds (``told``) of the parts
    of the row's quotes it rests on no more.

    Nothing else goes with it. What stands beside the asked words in the same sentence is what
    another memory rests on ("My brother John is a chef": one keeps the brother and one the
    chef), so two rewordings of one sentence never take each other's support. All of those
    parts go only when the plan names no bytes there.
    """
    left = subtract_spans(row.quotes, (span for group in support for span in group))
    return subtract_spans(left, subtract_spans(left, told)) or left


def subtract_spans(
    spans: Iterable[QuoteSpanV1], kept: Iterable[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """The parts of ``spans`` that lie outside every kept span."""
    left = list(_merged(spans))
    for hold in kept:
        after: list[QuoteSpanV1] = []
        for span in left:
            if (span.evidence_id != hold.evidence_id or span.byte_end <= hold.byte_start
                    or hold.byte_end <= span.byte_start):
                after.append(span)
                continue
            if span.byte_start < hold.byte_start:
                after.append(span.model_copy(update={"byte_end": hold.byte_start}))
            if hold.byte_end < span.byte_end:
                after.append(span.model_copy(update={"byte_start": hold.byte_end}))
        left = after
    return tuple(left)


def plan_names(footprint: Footprint) -> dict[str, None]:
    """Every memory a dry plan names."""
    return dict.fromkeys((
        *(memory_id for memory_id, _ in (
            *footprint.taken, *footprint.appears, *footprint.contradicts)),
        *(memory_id for memory_id, _, _ in footprint.reworded),
        *footprint.versions, *footprint.ended))


def plan_without(
    footprint: Footprint, row: CandidateRow, stay: Mapping[str, CandidateRow],
) -> Footprint:
    """A row's dry plan without the memories that stay, whose own quotes it leaves alone.

    Only the proposal gets smaller. The admission still refuses a forget that cannot leave
    such a memory as it is.
    """
    if not stay.keys() & plan_names(footprint).keys():
        return footprint
    kept = subtract_spans((quote for other in stay.values() for quote in other.quotes), row.quotes)
    return replace(
        footprint, sources=subtract_spans(footprint.sources, kept),
        taken=tuple(item for item in footprint.taken if item[0] not in stay),
        appears=tuple(item for item in footprint.appears if item[0] not in stay),
        contradicts=tuple(item for item in footprint.contradicts if item[0] not in stay),
        reworded=tuple(item for item in footprint.reworded if item[0] not in stay),
        versions=tuple(item for item in footprint.versions if item not in stay),
        ended=tuple(item for item in footprint.ended if item not in stay))


def cites_cut(sources: Sequence[QuoteSpanV1], quotes: Sequence[QuoteSpanV1]) -> bool:
    """Does the union of these quotes cover a complete span taken by the edit?"""
    return any(not subtract_spans((span,), quotes) for span in sources)


def cited_inside(sources: Sequence[QuoteSpanV1], quotes: Sequence[QuoteSpanV1],
                 ) -> tuple[QuoteSpanV1, ...]:
    """Read contiguous citations as one only within the removed evidence."""
    return _merged(span for span in quotes if not subtract_spans((span,), sources))


def _meets(span: QuoteSpanV1, others: Iterable[QuoteSpanV1]) -> bool:
    return any(span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
               and other.byte_start < span.byte_end for other in others)


def _quoted(row: CandidateRow) -> list[_Quote]:
    """The quotes a person can still read."""
    return [(span, text) for span, text in zip(row.quotes, row.quote_texts, strict=False) if text]


def standing(quotes: Iterable[_Quote], forms: Sequence[str]) -> tuple[QuoteSpanV1, ...]:
    """Where any of the written ``forms`` stands in the quotes."""
    return _merged(
        part for span, text in quotes for form in forms
        for match in value_pattern(form).finditer(text)
        if (part := _within(span, text, *match.span())) is not None)


def _quoted_spelling(
    row: CandidateRow, name: str, quotes: Sequence[_Quote], known: Set[str],
) -> tuple[QuoteSpanV1, ...]:
    """A quote identical to the statement except for the spelling of one bound name."""
    matches = list(value_pattern(name).finditer(row.statement))
    if len(matches) != 1:
        return ()
    low, high = matches[0].span()
    before, after = row.statement[:low], row.statement[high:]
    found: list[QuoteSpanV1] = []
    for span, text in quotes:
        if not text.startswith(before) or not text.endswith(after):
            continue
        end = len(text) - len(after)
        word = text[low:end]
        if (fold(word) not in known and near_spelling(word, name)
                and (part := _within(span, text, low, end)) is not None):
            found.append(part)
    return _merged(found)


def old_words(quotes: Iterable[_Quote], value: str | None,
              said: Sequence[str] = (), *, kept: str = "") -> tuple[QuoteSpanV1, ...]:
    """The bytes of a memory's quotes that tell the value it replaced.

    What a quote itself sets apart as no longer the case, and the replaced value wherever
    it stands written the same way. ``said`` are the sentences that told the replaced value:
    every clause repeating it goes, wherever it stands (`telling_clauses`).
    """
    found: list[QuoteSpanV1] = []
    for span, text in quotes:
        ranges = list(replaced_text(text))
        ranges += [part for source in said
                   if (told := telling_clauses(source, text, kept=kept)) is not None
                   for part in told[1]]
        if value:
            found.extend(standing(((span, text),), (value,)))
        found += [part for low, high in ranges
                  if (part := _within(span, text, low, high)) is not None]
    return _merged(found)


def _names_value(row: CandidateRow, value: str) -> bool:
    """Whether an older memory can tell the value a newer one sets apart. One link can join two
    facts of one message, and the half of another fact is asked about by itself. An older memory
    in another script can tell the value in words that cannot be compared."""
    terms = content_terms(value)
    return not row.readable or not terms or value.isascii() != row.statement.isascii() or bool(
        terms & content_terms(row.statement))


def says_no_more(older: str, newer: str) -> bool:
    """Whether a memory says nothing that the one after it, with its old value, does not say.
    "likes" and "like" are one word."""
    return {word_stem(term) for term in content_terms(older)} <= {
        word_stem(term) for term in content_terms(newer)}


def said_in_order(statement: str, asked: Iterable[str]) -> bool:
    """Whether the request says the memory itself: the memory's words one after the other, with
    none left out and only a verb's form different. "I plan to continue my studies" says "The
    user is planning to continue their studies.", and "I funded Ada" doesn't say "Ada funded
    the user, the user funded Ada." """
    told = _told_words(statement)
    return bool(told) and any(
        said[at:at + len(told)] == told for said in map(_told_words, asked)
        for at in range(len(said) - len(told) + 1))


def tells_only(statement: str, asked: Iterable[str]) -> bool:
    """Whether a memory tells nothing but what a request names, so that nothing else can go with
    it: the request says the memory word for word and nothing more, or it names the very field
    that the memory gives one value ("my locker code" and "The user's locker code is 4472."). An
    old value beside the new one is the same field's. "The user's desk is an oak desk by the
    window." may tell more than that. "The user has a dog." tells something else than "my dog's
    birthday", which only rests on it."""
    phrases = tuple(map(probe, asked))
    if identifying(statement) and any(same_statement(statement, text) for text in phrases):
        return True
    field, *values = field_assignment(statement) or ("",)
    return bool(field) and naming_value(statement) is None and all(
        not value or _one_value(value) for value in values) and identifying(field) in map(
        identifying, phrases)


def _one_value(text: str) -> bool:
    """Whether a text gives one value: a single word, or a name, code, date or amount."""
    def words(part: str) -> list[str]:
        return [word for word in _told_words(part) if word not in EN_PLAIN]

    told = words(re.sub(rf"^{HONORIFIC}", "", text))
    return len(told) == 1 or any(words(value) == told for value in value_candidates(text))


def identifying(text: str) -> frozenset[str]:
    """The words of a text that say what it is about, singular and plural alike."""
    return marks(text) | {word_stem(term) for term in content_terms(text) - GENERIC}


def fit(asked: str, statement: str) -> int:
    """How many of the words that say what a request is about a memory has."""
    return len(identifying(asked) & identifying(statement))


def _said(text: str) -> frozenset[str]:
    """What a text says word by word, in every script."""
    return support_words(text) | marks(text)


def says_all(row: CandidateRow, asked: Iterable[str]) -> bool:
    """Whether a memory shows every word that one of the ``asked`` phrases names its thing by,
    itself, in its quotes or in its names. "The user joined Birch Hall gym." does for "my gym",
    and not for "my old gym" or "my first gym": nothing there tells that it is that one."""
    said = _said(" ".join((row.statement, *row.quote_texts, *row.names)))
    return any((words := (clause_words(phrase) | marks(phrase)) - STOP - GENERIC)
               and words <= said for phrase in asked)


def without_old_halves(
    units: Sequence[UnitV1], rows: Mapping[str, CandidateRow], asked: str,
) -> tuple[UnitV1, ...]:
    """The units without each old value beside a new one that cannot be what was meant: the
    memory, or its quote, still says every word of the request when it is gone. "Forget my
    favorite color" does not ask to drop only "not turquoise"."""
    wanted = _said(asked)

    def meant(unit: UnitV1) -> bool:
        row = rows.get(unit.row)
        if unit.change != DROP_ASIDE or not unit.after or row is None or not wanted or (
                wanted & _said(lost_words(unit.now or "", unit.after))):
            return True
        left = [unit.after, *(kept for span, text in zip(
            row.quotes, row.quote_texts, strict=False)
            if (kept := _without(span, text, unit.sources)) != text)]
        return not any(wanted <= _said(text) for text in left)

    return tuple(unit for unit in units if meant(unit))


def said_exactly(rows: Iterable[CandidateRow], texts: Iterable[str]) -> list[str]:
    """The memories whose statement one of the texts is, word for word."""
    said: set[str] = set()
    for text in texts:
        with suppress(ValueError):
            said.add(canonical_statement(text))
    return [row.memory_id for row in rows if row.statement in said]


def numbered_alone(units: Sequence[UnitV1], alone: Collection[str]) -> tuple[UnitV1, ...]:
    """The units, each whole memory of ``alone`` under a number no other memory shares.

    A number goes only when all of its rows do. A request that states one memory word for word
    takes that memory alone (``rules.the_statement_itself``), so what a newer memory still says
    of it can neither go with it nor hold it.
    """
    def key(unit: UnitV1) -> tuple[int, str]:
        return unit.n, unit.row if unit.change == PART_WHOLE and unit.row in alone else ""

    if len({key(unit) for unit in units}) == len({unit.n for unit in units}):
        return tuple(units)
    numbers = {pair: n for n, pair in enumerate(sorted({key(unit) for unit in units}), 1)}
    return tuple(unit.model_copy(update={"n": numbers[key(unit)]}) for unit in units)


def _without(span: QuoteSpanV1, text: str, taken: Iterable[QuoteSpanV1]) -> str:
    """A quote with the bytes a change takes left blank."""
    raw = bytearray(text.encode())
    for part in taken:
        if part.evidence_id == span.evidence_id:
            low = max(0, part.byte_start - span.byte_start)
            high = min(len(raw), part.byte_end - span.byte_start)
            raw[low:high] = b" " * max(0, high - low)
    return raw.decode(errors="ignore")


def says_more_often(statement: str, asked: str) -> bool:
    """Whether a memory has a word of the request more often than the request has it: "Ada
    funded the user, the user funded Ada." has only words of "I funded Ada" and tells another
    thing too."""
    told, said = Counter(_told_words(statement)), Counter(_told_words(asked))
    return any(told[word] > count for word, count in said.items())


def _told_words(text: str) -> list[str]:
    """Every word of a text that may carry a fact, in any script and in its order, each verb by
    its stem."""
    return [verb_stem(word) for word in token_seq(text) if support_words(word)]


def _support_order(text: str) -> list[frozenset[str]]:
    """Keep the order and multiplicity of a statement's support words."""
    return [words for token in token_seq(text) if (words := support_words(token))]


def _denies_same_value(statement: str, prior: str, *, quoted: bool = False) -> bool:
    """A denial may omit trailing details only when the request quotes the entire denial."""
    spans = token_spans(statement, original=True)
    if not spans:
        return False
    # An ending can also close the clause.
    last = spans[-1][1]
    if replaced_text(statement[last:]):
        statement = statement[:last]
        spans.pop()
    for _, _, end in reversed(spans):
        start = denial_start(statement[:end])
        if start is None:
            continue
        plain = statement[:start] + statement[end:]
        values = left_out(plain, "")
        if not values or not all(token_contained(value, prior) for value in values):
            return False
        # A repeated predicate starts at the same place. If only the named value
        # remains after the denial, it must end the same bearer's earlier statement.
        earlier = _support_order(prior)
        head = _support_order(statement[:start])
        tail = _support_order(statement[end:])
        if not tail or earlier[:len(head)] != head:
            return False
        if quoted and earlier[len(head):len(head) + len(tail)] == tail:
            return True
        return (earlier[len(head):] == tail or (
            bool(head) and len(values) == 1 and tail == _support_order(values[0])
            and earlier[-len(tail):] == tail))
    return False


def only_ends(statement: str, prior: str | None = None, *, shared: Iterable[str] = (),
              quote: str = "") -> bool:
    """An ending must match the linked fact after accounting for separately quoted context."""
    if replaced_part(statement) is not None:
        return False
    clauses = list(clause_pieces(statement))
    covered = False
    if len(clauses) > 1:
        raw = statement.encode()
        at = clauses[-1][0]
        context = token_seq(raw[:at].decode())
        covered = bool(context) and any(
            token_seq(other)[:len(context)] == context for other in shared)
        if covered:
            statement = raw[at:].decode()
    parts = replaced_text(statement)
    if not parts or any(token_seq(statement[end:]) for _, end in parts):
        return False
    prefix = statement[:max(low for low, _ in parts)]
    if prior is None:
        return not left_out(prefix, "")
    # A cited fragment can be a name alone. The cited words themselves must
    # state a denial and carry its predicate through the end of the quote.
    quoted = bool(quote) and any(
        not token_seq(quote[end:]) for _, end in replaced_text(quote)) and any(
            denial_start(quote[:end]) is not None and token_seq(quote[end:])
            for _, _, end in token_spans(quote, original=True))
    if quote:
        # If the two readings have common support, account for all of it in order.
        if not quoted or (support_words(quote) & support_words(statement)
                          and _support_order(quote) != _support_order(statement)):
            return False
    if len(clauses) == 1 and _denies_same_value(statement, prior, quoted=quoted):
        return True
    subject = token_seq(prefix)
    old = token_seq(prior)
    if old[:len(subject)] != subject:
        # Without a clause break the same quoted opening can run through the subject.
        if covered or not any(token_seq(other)[:len(subject)] == subject for other in shared):
            return False
        matched = next((subject[i:] for i in range(1, len(subject))
                        if subject[i:] == old[:len(subject) - i]), None)
        if matched is None:
            return False
        subject = matched
        covered = True
    # The linked predicate is repeated intact, or the ending reader identifies its object
    # and the earlier statement names that same object.
    predicate = old[len(subject):]
    if predicate:
        # A denial must lead straight into the old predicate. A separate quote of
        # the opening allows the ending to leave its old trailing details implicit.
        words = token_seq(statement)
        for at, (word, start, _) in enumerate(token_spans(statement, original=True)):
            if start > len(prefix) and word == predicate[0]:
                if denial_start(statement[len(prefix):start]) == 0:
                    return words[at:] == predicate or (
                        covered and bool(subject) and words[at:] == predicate[:len(words) - at])
                break
        if covered:
            return False
    values = left_out(statement, "")
    if not values or not all(token_contained(value, prior) for value in values):
        return False
    # A shared value inside an unrelated predicate is not its object.
    name = token_seq(values[0])
    return any(token_seq(part)[:len(name)] == name and token_seq(part) != token_seq(statement)
               for part in ended_parts(statement))


def denied_values(
    units: Sequence[UnitV1], rows: Mapping[str, CandidateRow], pool: Mapping[str, CandidateRow],
    read: Callable[[Sequence[str]], Mapping[str, CandidateRow]],
) -> tuple[UnitV1, ...]:
    """A sentence can correct a value even when the memories have no link. Both statements
    must say the same thing of the same bearer except for one word, and the sentence must
    set that very word apart from the current quote. Only the word goes with the old row."""
    whole = {unit.row: rows[unit.row] for unit in units if unit.change == PART_WHOLE
             and unit.now and unit.row in rows}
    if not whole:
        return tuple(units)
    pairs: dict[str, list[tuple[str, str, str]]] = {}
    by_length: dict[int, list[tuple[CandidateRow, list[str]]]] = {}
    for old in whole.values():
        words = token_seq(old.statement)
        if len(words) > 1:
            by_length.setdefault(len(words), []).append((old, words))
    for other in pool.values():
        if not other.readable or not other.quotes:
            continue
        now = token_seq(other.statement)
        for old, before in by_length.get(len(now), ()):
            if old.entity_id != other.entity_id or set(old.about) != set(other.about):
                continue
            diff = [(a, b) for a, b in zip(before, now, strict=True) if a != b]
            if len(diff) == 1 and diff[0][0] not in now and diff[0][1] not in before:
                pairs.setdefault(other.memory_id, []).append((old.memory_id, *diff[0]))
    if not pairs:
        return tuple(units)
    held = [span for row in pool.values() for span in row.quotes]
    more: dict[str, list[QuoteSpanV1]] = {}
    for mid, row in read(list(pairs)).items():
        for span, text in row.around:
            part = replaced_part(text)
            if not part or not any(token_seq(quote) == token_seq(part[0])
                                   for quote in row.quote_texts):
                continue
            for memory, gone, kept in pairs.get(mid, ()):
                if kept in token_seq(part[0]) and gone in token_seq(part[1]):
                    matches = standing([(span, text)], [gone])
                    more.setdefault(memory, []).extend(subtract_spans(matches, held))
    return tuple(unit.model_copy(update={"sources": tuple(dict.fromkeys(
        (*unit.sources, *more[unit.row])))}) if unit.change == PART_WHOLE and unit.row in more
        else unit for unit in units)


def with_old_values(
    sentences: Sequence[UnitV1], units: Sequence[UnitV1], rows: Mapping[str, CandidateRow],
    text: Callable[[Sequence[QuoteSpanV1]], str],
) -> tuple[UnitV1, ...]:
    """The sentences no memory stands for, each beside the old value it tells again.

    "地下室不让停了，我的自行车现在停在院子里，不停在地下室了": the memory quotes the second half,
    and the first tells the old place too. With a number of its own it would stay readable
    after the old value went from every memory. It joins that number when it stands in the
    message the memory quotes and shares a word with what both memories tell of the value.
    """
    asides = [unit for unit in units if unit.change == DROP_ASIDE]
    olds = {unit.n: unit for unit in units
            if unit.change == PART_WHOLE and unit.followed_by is not None}
    found: list[UnitV1] = []
    first = min((sentence.n for sentence in sentences), default=0)
    for sentence in sentences:
        terms, number = content_terms(sentence.now or ""), first
        for aside in asides:
            old = olds.get(aside.n)
            if old is None or old.followed_by != aside.row:
                continue
            shared = content_terms(text(aside.sources)) & content_terms(
                " ".join(rows[old.row].quote_texts))
            if terms & shared and {span.evidence_id for span in sentence.sources} <= {
                    quote.evidence_id for quote in rows[aside.row].quotes}:
                number = aside.n
                break
        first += number == first
        found.append(sentence.model_copy(update={"n": number}))
    return tuple(found)


class _Builder:
    def __init__(self, rows: Sequence[CandidateRow], footprints: Mapping[str, Footprint]) -> None:
        self._rows = {row.memory_id: row for row in rows}
        self._order = {memory_id: at for at, memory_id in enumerate(self._rows)}
        self._footprints = footprints
        self._numbers: list[_Number] = []
        self._whole: dict[str, _Number] = {}
        """The number in which each row would go whole."""
        self._joined: set[str] = set()
        """Older memories that say nothing their successor does not: a smaller change of one
        would be a second line for the same old value, and leave it in the other."""
        self._kept: dict[str, str] = {}
        """What each two-value statement says without its replaced half."""
        self._aside: dict[str, _Number] = {}
        """The number in which that half goes."""
        self._after = {older: row.memory_id for row in reversed(rows) for older in row.replaces
                       if older != row.memory_id}
        # An ending holds no current value, so it and its fact are no alternatives: what was
        # asked of each goes.
        self._ended = {old for old, new in self._after.items()
                       if old in self._rows and self._rows[old].readable
                       and self._rows[new].readable
                       and only_ends(self._rows[new].statement, self._rows[old].statement,
                                     shared=self._shared_context(self._rows[new]))}

    def _shared_context(self, row: CandidateRow) -> Iterable[str]:
        """Only a separate reading of the same source prefix can account for opening context."""
        return (other.statement for other in self._rows.values()
                if other.readable and other.lifecycle == _ACTIVE and other is not row
                and other.entity_id == row.entity_id and other.about == row.about
                and any(part.evidence_id == whole.evidence_id
                        and part.byte_start == whole.byte_start and part.byte_end <= whole.byte_end
                        for part in other.quotes for whole in row.quotes))

    def _number(self, row: CandidateRow, change: Change) -> _Number:
        made = _Number(self._order[row.memory_id], change, {})
        self._numbers.append(made)
        return made

    @staticmethod
    def _add(number: _Number, row: CandidateRow, change: Change, after: str | None,
             sources: Iterable[QuoteSpanV1], now: str | None = None) -> None:
        shown = now if now is not None else row.statement if row.readable else None
        number.units[row.memory_id] = (
            ItemRef(memory_id=row.memory_id, revision_id=row.revision_id, part=_part(change),
                    after_digest=None if after is None else statement_digest(after)),
            change, shown, after, row.statement_digest, _merged(sources))

    def _take_whole(self, number: _Number, row: CandidateRow,
                    more: Iterable[QuoteSpanV1] = ()) -> None:
        if row.memory_id in self._whole or row.memory_id in number.units:
            return
        self._whole[row.memory_id] = number
        footprint = self._footprints.get(row.memory_id)
        theirs = self._theirs(row)
        own = subtract_spans((*row.quotes, *row.earlier_quotes), theirs)
        if footprint is not None:
            # What the plan takes with this row is voted by itself and brings its own bytes: a
            # sentence only such a row quotes is none of this one's, whatever the votes say.
            beside = self._beside(row, footprint)
            plan = subtract_spans(footprint.sources, (*theirs, *subtract_spans((
                span for memory_id in beside if (other := self._rows.get(memory_id)) is not None
                for span in (*other.quotes, *other.earlier_quotes)), own)))
            if {memory_id for memory_id, _ in footprint.taken} <= {row.memory_id, *beside} and (
                    subtract_spans(own, plan) != own):
                # The owner's plan of this change leaves a memory that stays its own clause of a
                # sentence both quote. A consented source is withheld as named, so the unit
                # names those bytes and never the whole quote.
                own = plan
            else:
                # The plan also takes a memory this unit leaves: what it withholds for that one
                # is none of this unit's bytes.
                own = (*own, *subtract_spans(plan, (
                    span for other in self._rows.values()
                    if other.memory_id not in {row.memory_id, *beside} for span in other.quotes)))
        # A previous version that has its own vote owns its separate sentences. Taking
        # the head cannot also take them when the votes leave that version alone.
        if row.earlier and replaced_part(row.statement) is None:
            own = subtract_spans(own, subtract_spans(row.earlier_quotes, row.quotes))
        repeated = subtract_spans(row.wrong, (*row.quotes, *row.earlier_quotes))
        self._add(number, row, PART_WHOLE, None, (*own, *repeated, *more))
        # Without a correction the statement it corrected would come back as if it had
        # never been wrong, so both go.
        for memory_id, revision_id in row.corrects:
            corrected = self._rows.get(memory_id)
            if corrected is None or memory_id in self._whole or memory_id in number.units:
                continue
            if revision_id == corrected.revision_id:
                self._take_whole(number, corrected)
            else:
                self._versions(number, corrected, ())

    def _theirs(self, row: CandidateRow) -> tuple[QuoteSpanV1, ...]:
        """What a row quotes that only tells of somebody else of the same name.

        "A person is named 婷婷." rests on "my classmate 婷婷 ..." and on "my niece 婷婷 ...". The
        niece's own memories quote the second, and nothing else about the classmate does: it
        is the niece's, so it stays when the classmate goes.
        """
        mine = {row.entity_id, *row.about} - {USER, ""}
        names = {*row.names, *row.labels}
        others: list[QuoteSpanV1] = []
        own: list[QuoteSpanV1] = []
        for other in self._rows.values():
            who = {other.entity_id, *other.about} - {USER, ""}
            if other.memory_id == row.memory_id or not who:
                continue
            if who & mine:
                own += other.quotes
            elif names & {*other.names, *other.labels} or any(
                    shows(other.statement, name) for name in names):
                others += other.quotes
        theirs = tuple(span for span in row.quotes
                       if _meets(span, others) and not _meets(span, own))
        return theirs if len(theirs) < len(row.quotes) else ()

    def _beside(self, row: CandidateRow, footprint: Footprint) -> list[str]:
        """What goes with a row or comes back without it, never what followed it: forgetting
        the old one does not touch the memory that replaced it, whatever the plan reaches."""
        later: set[str] = set()
        step = self._after.get(row.memory_id)
        while step is not None and step not in later:
            later.add(step)
            step = self._after.get(step)
        return [memory_id for memory_id, _ in (*footprint.taken, *footprint.appears)
                if memory_id not in later and memory_id != row.memory_id]

    def _versions(self, number: _Number, row: CandidateRow,
                  words: Iterable[QuoteSpanV1]) -> None:
        self._add(number, row, PART_VERSIONS, None, subtract_spans(
            (*words, *row.earlier_quotes), subtract_spans(row.quotes, words)),
            now="\n".join(statement for _, statement in row.earlier) or None)

    def _older(self, row: CandidateRow, value: str | None) -> tuple[CandidateRow, ...]:
        """The older memories a row replaced. With several, its replaced half speaks of the
        one that states its value, and of none when that is not clear."""
        linked = [self._rows[memory_id] for memory_id in row.replaces
                  if memory_id in self._rows and memory_id != row.memory_id]
        if value is None or len(linked) < 2:
            return tuple(linked)
        stating = [other for other in linked if token_contained(value, other.statement)]
        return tuple(stating) if len(stating) == 1 else ()

    def old_values(self, row: CandidateRow) -> None:
        """The value a memory replaced: its own half, the older memory, the older version."""
        told = replaced_part(row.statement) if row.readable else None
        value = told[1] if told is not None else None
        older = self._older(row, value)
        if value and not older:
            # The store may hold no link between them: an older memory that tells the value and
            # says nothing more, of nobody else, is the same fact, told before.
            mine = {row.entity_id, *row.about, USER, ""}
            older = tuple(
                other for other in self._rows.values()
                if other.memory_id not in {row.memory_id, *self._after, *self._joined}
                and {other.entity_id, *other.about} <= mine
                and other.readable and not other.replaces and replaced_part(
                    other.statement) is None and token_contained(value, other.statement)
                and says_no_more(other.statement, row.statement))
            self._after |= {other.memory_id: row.memory_id for other in older}
        if told is None and not older and not row.earlier:
            return
        kept = told[0] if told and not any(
            _meets(span, row.quotes) for other in self._rows.values()
            if other.memory_id != row.memory_id and other.readable
            for span in other.quotes) else ""
        words = old_words(_quoted(row), value, [
            text for other in self._rows.values()
            if value and other.memory_id != row.memory_id
            and token_contained(value, other.statement) for _, text in _quoted(other)],
            kept=kept)
        # "车位号5530换成了15530": the memory quotes the second half, and the first tells the
        # old value with no memory of its own to stand for it.
        gone = {term for other in older for text in (other.statement, *other.quote_texts)
                for term in content_terms(text)} - content_terms(row.statement)
        held = [quote for other in self._rows.values() for quote in other.quotes]
        beside = [part for span, text in row.around
                  for part in _clauses_telling(span, text, gone, held)]
        number: _Number | None = None
        if told is not None:
            # Rewording a memory also closes its earlier versions, so their words go too.
            number = self._number(row, DROP_ASIDE)
            self._kept[row.memory_id], self._aside[row.memory_id] = told[0], number
            self._add(number, row, DROP_ASIDE, told[0], subtract_spans(
                (*words, *row.earlier_quotes), subtract_spans(row.quotes, words)))
        elif row.earlier:
            number = self._number(row, PART_VERSIONS)
            self._versions(number, row, words)
        retold = self._retold(row, value, told[0]) if value and told is not None else []
        for prior in older:
            # A statement that is past itself keeps its older one apart: both may go with
            # a newer statement's old value, and then each needs its own number.
            joined = number if row.lifecycle == _ACTIVE and (
                value is None or _names_value(prior, value)) else None
            if joined is not None and told is not None and prior.readable:
                if says_no_more(prior.statement, row.statement):
                    self._joined.add(prior.memory_id)
                elif naming_value(told[0]) is not None and prior not in retold:
                    # A corrected spelling does not repeat everything said under the old one.
                    joined = None
            self._take_whole(joined or self._number(prior, PART_WHOLE), prior,
                             beside if told is not None else (*words, *beside))
        if number is not None:
            for other in retold:
                self._take_whole(number, other)

    def _retold(self, row: CandidateRow, value: str, kept: str) -> list[CandidateRow]:
        """The memories that tell under a corrected name what another one tells under the right
        one. "陈小雨 is the user's dentist." beside "陈晓雨 is the user's dentist.": with a number
        of its own it would keep the wrong name after the naming memory lost it."""
        right = naming_value(kept)
        said = {kept, *(other.statement for other in self._rows.values() if other.readable)}
        return [] if right is None else [
            other for other in self._rows.values()
            if other.memory_id != row.memory_id and other.readable
            and shows(other.statement, value) and not shows(other.statement, right)
            and value_pattern(value).sub(right, other.statement) in said]

    def offered(self, offers: Sequence[Offer]) -> None:
        """What a part reading or a stored tie suggests, rows of one group together."""
        groups: dict[str, _Number] = {}
        for offer in offers:
            row = self._rows.get(offer.memory_id)
            if row is None or not row.readable or offer.change == DROP_ASIDE or (
                    row.memory_id in self._joined and offer.change in (CUT, REWORD)):
                continue
            number = groups.get(offer.group) if offer.group is not None else None
            if number is None:
                number = self._number(row, offer.change)
                if offer.group is not None:
                    groups[offer.group] = number
            if offer.change == PART_WHOLE:
                self._take_whole(number, row)
            elif offer.change == PART_VERSIONS:
                if row.earlier:
                    self._versions(number, row, ())
            elif offer.after is not None and offer.sources and (
                    offer.after == self._kept.get(row.memory_id)):
                # A planner found the same change, and where the quote tells the old value in
                # its own way ("the 900 913 one" of 07700 900 913): those bytes go with it.
                ref, change, now, after, digest, told = self._aside[row.memory_id].units[
                    row.memory_id]
                self._aside[row.memory_id].units[row.memory_id] = (
                    ref, change, now, after, digest, _merged((*told, *offer.sources)))
            elif (offer.after is not None and row.memory_id not in number.units
                    and offer.after not in (row.statement, self._kept.get(row.memory_id))):
                told = offer.sources or self._told(row, offer)
                if told is None:
                    # Where the quotes tell the detail is unknown: no cut is offered, so the
                    # whole memory is voted on or asked about.
                    continue
                # A rewording closes the earlier versions, so their words go with a detail too.
                self._add(number, row, offer.change, offer.after, told if (
                    offer.change != CUT) else subtract_spans(
                    (*told, *row.earlier_quotes), subtract_spans(row.quotes, told)))
                number.details = offer.details
                split = offer.assignment
                if (offer.change == CUT and split and split.memory_id == row.memory_id
                        and split.revision_id == row.revision_id
                        and split.statement == row.statement
                        and len(row.quotes) == 1 and split.sources == tuple(_quoted(row))
                        and len(split.parts) <= 16 and all(p.quote for p in split.parts)
                        and all(p.id not in split.required for p in split.parts
                                if (p.start, p.end) in offer.details)):
                    number.bindings[row.memory_id] = tuple(
                        PartBindingV1(bounds=(p.start, p.end), quote=p.quote)
                        for p in split.parts if p.quote is not None)

    def _told(self, row: CandidateRow, offer: Offer) -> tuple[QuoteSpanV1, ...] | None:
        """The quoted bytes that tell what a proposed text leaves out, as the row and its
        sentences write it, for a proposer that names none. A quote may omit the name it
        tells a fact about. That cannot account for losing another value with the name."""
        assert offer.after is not None
        quotes = _quoted(row)
        forms = self._left_out(row, offer.after)
        told = standing(quotes, forms)
        if offer.change == CUT:
            # Every detail has to be found as a whole, or but for the word that joins it on
            # ("in Malmo" told as "at Malmo").
            shown = {token for form in forms if standing(quotes, (form,))
                     for token in token_seq(form)}
            raw = row.statement.encode("utf-8")  # the details are ranges of its bytes
            parts = [raw[start:end].decode("utf-8") for start, end in offer.details] or [
                lost_words(row.statement, offer.after)]
            for part in parts:
                words = [(start, end) for _, start, end in token_spans(part, original=True)]
                found = standing(quotes, (part[words[0][0]:words[-1][1]],)) if words else ()
                if quotes and not found and len(set(token_seq(part)) - shown) > 1:
                    return None
                told = (*told, *found)
            return _merged(told) if told or not quotes else None
        if quotes and not told:
            borne = _names_borne(self._rows.values())
            bearers = {row.entity_id, *row.about} - {USER, ""}
            names = set(row.names).union(*(borne.get(who, set()) for who in bearers))
            if names.intersection(forms) and not names.issuperset(forms):
                return None
            if len(bearers) == 1 and not row.maybe and len(forms) == 1 and forms[0] in names:
                known = {fold(word) for other in self._rows.values()
                         for name in (*other.names, *other.labels) for word in latin_words(name)}
                return _quoted_spelling(row, forms[0], quotes, known)
        return told

    def _left_out(self, row: CandidateRow, after: str) -> list[str]:
        """The names and values a proposed text no longer shows, with every other name the
        rows give the one whose name it leaves out ("Amy" and "艾米")."""
        gone = left_out(row.statement, after)
        gone += [name for other in self._rows.values() for name in other.names
                 if shows(row.statement, name) and not shows(after, name)]
        for other in self._rows.values():
            if set(gone) & set(other.names) and (
                    len({other.entity_id, *other.about} - {None, USER}) == 1):
                gone += [name for name in other.names if not shows(after, name)]
        return list(dict.fromkeys(gone))

    def wholes(self) -> None:
        """Each remaining row by itself, with what the owner would change beside it."""
        for row in self._rows.values():
            footprint = self._footprints.get(row.memory_id)
            if footprint is not None and footprint.refused is not None:
                continue
            number = self._whole.get(row.memory_id)
            if number is None:
                number = self._number(row, PART_WHOLE)
                self._take_whole(number, row)
            if footprint is None:
                continue
            beside = self._beside(row, footprint)
            if not plan_names(footprint).keys() - set(footprint.ended) <= self._rows.keys():
                # Never offer a change that takes something it cannot show.
                raise QuoteMemError("reference_missing",
                                    "A dry run reaches a memory no row was read for")
            for memory_id in beside:
                self._take_whole(number, self._rows[memory_id])

    def build(self) -> tuple[UnitV1, ...]:
        ordered = sorted((number for number in self._numbers if number.units), key=lambda number: (
            number.row, _LOSS_ORDER[number.change], len(number.details)))
        return tuple(
            UnitV1(n=n, item=item, change=change, now=now, after=after,
                   statement_digest=digest, sources=sources,
                   followed_by=(None if item.memory_id in self._ended
                                else self._after.get(item.memory_id)),
                   details=number.details, bindings=number.bindings.get(item.memory_id, ()))
            for n, number in enumerate(ordered, 1)
            for item, change, now, after, digest, sources in number.units.values())


def build_units(
    rows: Sequence[CandidateRow], footprints: Mapping[str, Footprint],
    offers: Sequence[Offer] = (),
) -> tuple[UnitV1, ...]:
    """The numbered units of one request, texts unsealed (the record seals them).

    For each row: its least loss first (``drop_aside`` from the row's own replaced value,
    then offered ``cut`` and ``reword``, then ``versions``), then ``whole`` from its
    footprint. Rows that belong together share a number. Each row goes whole in exactly
    one number.

    Args:
        rows: The candidates, the best match first, with every memory their links and
            footprints name.
        footprints: The owner's dry run of each row's whole forget, by memory id.
        offers: Cuts from the parts reading, and rewordings of a name (`name_offers`).

    Raises:
        QuoteMemError: ``reference_missing`` when a footprint reaches a memory that is not
            among ``rows``.
    """
    builder = _Builder(rows, footprints)
    for row in rows:
        builder.old_values(row)
    builder.offered(offers)
    builder.wholes()
    return builder.build()


def name_offers(
    rows: Sequence[CandidateRow], entity_id: str, tie: str | None, forms: Sequence[str],
) -> tuple[Offer, ...]:
    """Forget a name and keep what is known: one number over every row that shows it.

    For a request that asks for the name, not for the one who bears it. ``tie`` is the
    stored tie of that entity as it reads after "the user's" ("coworker"), ``forms`` every
    spelling its naming rows give. A row that only gives the name keeps what else it says
    ("The user has a coworker.") when no other row says it, and goes otherwise. A row that
    has no safe wording without the name gets no offer: it stays a whole unit of its own.
    """
    shown = [row for row in rows if row.readable and entity_id in (row.entity_id, *row.about)
             and any(value_pattern(form).search(row.statement) for form in forms)]
    said = {row.statement_digest for row in rows if row.readable}
    found: list[Offer] = []
    for row in shown:
        named = [form for form in forms if value_pattern(form).search(row.statement)]
        reworded = None if tie is None else reworded_statement(
            row.statement, names=dict.fromkeys(named, tie), values=())
        after = reworded[0] if reworded is not None else None
        if after is None:
            after = existence_of(row.statement, named)
        digest = None if after is None else statement_digest(after)
        if digest is not None and digest not in said:
            said.add(digest)
            found.append(Offer(row.memory_id, REWORD, after, entity_id,
                               standing(_quoted(row), forms)))
        elif digest is not None or naming_value(row.statement) is not None:
            found.append(Offer(row.memory_id, PART_WHOLE, None, entity_id))
    return tuple(found)


def name_group(row: CandidateRow) -> str:
    """The number that takes a name out of this row: one for every row about the same bearer,
    and another one for somebody else of that name, whose rows the votes may refuse."""
    return "name " + " ".join(sorted({row.entity_id, *row.about} - {USER, ""}))


def _names_borne(rows: Iterable[CandidateRow]) -> dict[str, set[str]]:
    """By bearer: the names the memories about that one alone give or use."""
    borne: dict[str, set[str]] = {}
    for row in rows:
        bearers = {row.entity_id, *row.about} - {USER, ""}
        if len(bearers) == 1:
            names = {name for name in (*row.names, *row.labels) if token_seq(name)}
            if names:
                # The memory that says who he is may write in full the name kept short:
                # "Tilda Voskin is the user's boss." of a stored "Tilda".
                given = tied_name(row.statement)
                if given and any(shows(given[1], name) for name in names):
                    names.add(given[1])
                borne.setdefault(next(iter(bearers)), set()).update(names)
    return borne


def _only_name(now: str, after: str, names: Iterable[str], ties: Set[str] = frozenset()) -> bool:
    """The name may be left out or replaced in place by the one tie the store gives."""
    target = statement_digest(after)
    for name in names:
        pattern = value_pattern(name)
        if len(tuple(pattern.finditer(now))) != 1 or shows(after, name):
            continue
        if statement_digest(pattern.sub("", now)) == target:
            return True
        if len(ties) == 1:
            if statement_digest(pattern.sub(lambda _: next(iter(ties)), now)) == target:
                return True
    return False


def _name_wording(
    now: str, after: str, forms: Set[str], ties: Set[str], roles: Mapping[str, Set[str]],
) -> bool:
    """A wording the store can reproduce from a name, its tie or a named member."""
    if _only_name(now, after, forms, ties):
        return True
    if member_removed(now, after) in forms or after == existence_of(now, forms):
        return True
    # A namesake may keep the name and lose only the denial about the other bearer.
    for name in forms:
        matches = list(value_pattern(name).finditer(now))
        if len(matches) == 2 and statement_digest(
                now[:matches[0].end()]) == statement_digest(after):
            aside = now[matches[0].end():]
            if negated(aside) and not token_seq(now[matches[1].end():]) and any(
                    shows(aside, f"{tie} {name}") for tie in roles.get(name, ())):
                return True
    return False


def _by_kind(now: str, value: str) -> str | None:
    """``now`` with a named place said by its kind ("at a school")."""
    if not kind_of(value):
        return None
    kept = reworded_statement(now, names={}, values=(value,), kinded=(value,))
    return None if kept is None or shows(kept[0], value) else kept[0]


def _as_kind(now: str, after: str, wanted: Set[str]) -> bool:
    """A place need not have an entity of its own if the request singles it out."""
    return len(wanted) == 1 and _by_kind(now, next(iter(wanted))) == after


def place_by_kind(statement: str, asked: Iterable[str]) -> str | None:
    """What a memory still says once the place that a request names, and nothing else, is only
    known by its kind: "The user works at a hospital." for "Forget Ruijin Hospital."."""
    return next((kept for text in asked if (kept := _by_kind(
        statement, (command_body(text) or text).strip(" .。!！"))) is not None), None)


def without_names(rows: Sequence[CandidateRow], offers: Iterable[Offer]) -> list[Offer]:
    """The offers of a request for a name. One that leaves out nothing but a name of those its
    memory is about is the wording without the name, whichever reader found it."""
    borne, held = _names_borne(rows), {row.memory_id: row for row in rows}

    def only_name(offer: Offer) -> bool:
        row = held.get(offer.memory_id)
        if row is None or offer.after is None or offer.change == REWORD:
            return False
        return _only_name(row.statement, offer.after, (
            name for who in (row.entity_id, *row.about) for name in borne.get(who, ())))

    return [replace(offer, change=REWORD, group=name_group(held[offer.memory_id]), details=())
            if only_name(offer) else offer for offer in offers]


def _same_mention(row: CandidateRow, name: str, named: Sequence[QuoteSpanV1]) -> bool:
    """The fact quotes the very name that gives the tie, or starts just after it."""
    mentions = standing(_quoted(row), (name,))
    if mentions:
        return all(span in named for span in mentions)
    # Without a literal match _told withholds a quote in another script in full.
    if len(row.quotes) != 1 or not row.around or not row.quote_texts or (
            name.isascii() != row.quote_texts[0].isascii()):
        return False
    quote, = row.quotes
    for sentence, text in row.around:
        for span in standing([(sentence, text)], (name,)):
            if span in named and span.byte_end <= quote.byte_start:
                gap = text.encode()[span.byte_end - sentence.byte_start:
                                    quote.byte_start - sentence.byte_start]
                if not token_seq(gap.decode()):
                    return True
    return False


def _of_the_tie(
    row: CandidateRow, names: Set[str], ties: Set[str], cut: bool,
    named: Sequence[QuoteSpanV1],
) -> str | None:
    """Say the fact without its bearer's name. A reader's cut needs the name in the quotes.
    The same mention that establishes the tie also identifies the subject of a fact, even
    when that fact quotes only the words following the name."""
    if len(ties) != 1:
        return None
    full = {name for name in names if not any(
        name != other and shows(other, name) for other in names)}
    # A tie in place of half a name would leave the other half: "The user's boss Voskin".
    if any(in_longer_name(row.statement, *found.span()) for name in full
           for found in value_pattern(name).finditer(row.statement)):
        return None
    (tie,), (name, *others) = ties, sorted(full, key=len, reverse=True)
    left = row.statement.removeprefix(name)
    if (named and not others and left != row.statement and _same_mention(row, name, named)
            and not any(shows(tie + left, form) for form in names)):
        # A matching apposition already supplies the subject of the predicate.
        if user_tie((name, tie)):
            left = left.removeprefix(f", {tie},")
        if left.startswith(" "):
            return tie[:1].upper() + tie[1:] + left
    if not cut or not all(any(
            token_contained(form, text) or misspelt_in(text, form) for text in row.quote_texts)
            for form in names):
        return None
    relation = user_tie((name, tie))
    if relation is None:
        return None if others or left == row.statement or any(
            shows(left, form) for form in names) else tie + left
    titled = {match.group() for name in names for match in re.finditer(
        HONORIFIC + re.escape(name), row.statement)} or names
    told = reworded_statement(
        row.statement, values=(), names=dict.fromkeys(
            sorted(titled, key=len, reverse=True), relation))
    return told[0] if told is not None else None


def _of_someone(row: CandidateRow, who: str, names: Set[str]) -> str | None:
    """Say the fact of "someone", as an Add says it once the name is forgotten (`reword`), for a
    person no memory ties to anybody: "Someone lent the user his drill." of "Mjke lent ...".
    Only where the name stands alone, as "my dentist Mjke" does not, and beside no other one."""
    if (not row.people or naming_value(row.statement) is not None
            or NEUTRAL in token_seq(row.statement)):
        return None
    left = row.statement
    for name in sorted(names, key=len, reverse=True):
        told = reword(left, ForgottenName(who, name, NEUTRAL, ""), NEUTRAL)
        if told is None or NEUTRAL in token_seq(told) and not all(
                takes_a_pronoun(left, *at) for at in occurrences(name, left)):
            return None
        left = told
    return left if keeps_language(row.statement, left) else None


def initials_intro(
    row: CandidateRow, rows: Iterable[CandidateRow],
) -> tuple[str, str] | None:
    """The introduction and role for a person named again in the same user message."""
    if len(row.names) != 1 or len(row.quotes) != 1 or len(row.quote_texts) != 1:
        return None
    # A clipped subject can omit a different relationship or a condition.
    activity = row.quote_texts[0].strip().rstrip(".。!！")
    if activity.endswith(("?", "？")) or any(
            text.strip().rstrip(".。!！") != activity for _, text in row.around):
        return None
    name, = row.names
    mine = {row.entity_id, *row.about} - {USER, ""}
    if (len(mine) != 1 or not name.islower() or not is_initials(name)
            or not row.statement.startswith(name + " ") or not row.quote_texts[0].startswith(
                name + " ") or naming_value(row.statement) or gives_name(row.statement, name)):
        return None
    others = [r for r in rows if r.readable and r.memory_id != row.memory_id
              and mine.intersection((r.entity_id, *r.about))]
    if len(others) != 1:
        return None
    other, = others
    if (other.names != row.names or len(other.quotes) != 1 or len(other.quote_texts) != 1
            or {other.entity_id, *other.about} - {USER, ""} != mine or any(
                r.received_seq is None or r.maybe or r.lifecycle != _ACTIVE or len(r.people) != 1
                for r in (other, row))):
        return None
    before, here = other.quotes[0], row.quotes[0]
    if here.evidence_id != before.evidence_id or here.byte_start < before.byte_end:
        return None
    pair = told_tie(other.statement, stored_initials=name)
    if (pair and pair[1] == name and all(
            asserted_user_tie(text, name) == chain_ties(pair[0])
            for text in (*other.quote_texts, *(s for _, s in other.around)))):
        return other.memory_id, pair[0]
    return None


def _untied(
    row: CandidateRow, who: str, forms: Set[str], facts: Sequence[str], asked: Sequence[str],
) -> str | None:
    """Say the fact of a person whom no memory only ties to somebody: by the tie that his
    ``facts`` state ("The user's colleague Elio paints."), else of "someone". Never where the
    request means another one, or where the fact is about the name."""
    names = {name for name in forms if shows(row.statement, name)}
    roles = {role for fact in facts for name in forms if (role := subject_description(fact, name))}
    if any(gives_name(row.statement, name) for name in names) or not _asks_for(
            asked, names, roles):
        return None
    tie = stated_role(facts, forms)
    return tie and _of_the_tie(row, names, {USER_TIE_PREFIX + tie}, True, ()) or _of_someone(
        row, who, names)


def _asks_for(asked: Iterable[str], names: Set[str], roles: Iterable[str]) -> bool:
    """Whether a request for a name means this bearer: it says the name and no tie, or one of
    his ``roles`` with no other name beside it. "My cat Max's name" is not the coworker's."""
    own = frozenset(tie for role in roles for tie in chain_ties(role))
    for text in asked:
        said = any(shows(text, name) for name in names)
        tied = name_request(text)
        if any(item.ties & own and (said or not item.given) for item in tied) or (
                said and not tied and not tie_words(text)):
            return True
    return False


def _unheld(rows: Iterable[CandidateRow]) -> dict[str, tuple[str, str]]:
    """The name and the tie of each thing of the user's that the store holds nobody for, by a key
    of its own: ("Bob", "the user's cat") of "The user's cat is named Bob." told of the user
    alone. What such a memory says itself is all that tells whose the name is."""
    found: dict[str, tuple[str, str]] = {}
    for row in rows:
        if {row.entity_id, *row.about} - {USER, ""}:
            continue
        given = tied_name(row.statement)
        if given is not None and given[0] == tie_named(row.statement):
            tie = USER_TIE_PREFIX + given[0]
            found[f"{given[1]}, {tie}"] = given[1], tie
    return found


def _thing(
    row: CandidateRow, bearers: Set[str], borne: Mapping[str, Set[str]],
) -> tuple[str, str] | None:
    """What a memory that only gives a name says besides it, and the number of that name: "The
    user has a band.", or "Ben has a wife." of "Sarah is Ben's wife." where the store holds
    "Sarah" for one it is about. The name is hers, so it goes with all that is told of her."""
    names = {name for who in bearers for name in borne.get(who, ())}
    if (named := thing_named(row.statement, names)) is not None:
        return named, f"name {' '.join(sorted(bearers))}"
    return next(((had, f"name {who}") for who in sorted(bearers)
                 for name in sorted(borne.get(who, ()))
                 if (had := owner_has(row.statement, name)) is not None), None)


def _local_ties(
    row: CandidateRow, who: str, given_at: Mapping[str, Sequence[tuple[QuoteSpanV1, str]]],
    ties: Mapping[str, set[str]],
) -> set[str]:
    """Where a name belongs to two people, read the last tie given before this fact
    in its own evidence. Conflicting quotes give no single replacement."""
    found: set[str] = set()
    for quote in row.quotes:
        before = [(span.byte_start, tie) for span, tie in given_at.get(who, ())
                  if span.evidence_id == quote.evidence_id
                  and span.byte_start <= quote.byte_start]
        if before:
            last = max(offset for offset, _ in before)
            found.update(tie for offset, tie in before if offset == last)
    return found or ties.get(who, set())


def _wanted_names(
    row: CandidateRow, whose: Mapping[str, Set[str]], asked: Sequence[str],
    proposed: Sequence[str],
) -> set[str]:
    """Find the names the request identifies among those on this row."""
    # A plan is not evidence of which of several names the request means.
    present = {name for forms in whose.values() for name in forms}
    objects = {tuple(token_seq(command_body(text) or text)) for text in asked}
    wanted = {name for name in present if tuple(token_seq(name)) in objects or any(
        names_bearer(text, name) for text in asked)}
    if not wanted and proposed:
        wanted = {name for text in asked
                  for name in asked_values(row.statement, text, naming=True)}
        if not wanted and len(present) == 1 and not kind_of(next(iter(present))):
            wanted = present
        if not wanted:
            # A name and a nickname can share one bearer. The requested tie
            # identifies the name immediately following it in the statement.
            requested = {tie for text in asked for item in name_request(text)
                         if not item.given for tie in item.ties}
            wanted = {name for name in present
                      if (role := subject_description(row.statement, name))
                      and requested & chain_ties(role)}
    return wanted


def _only_member_or_kind(row: CandidateRow, planned: str, asked: Sequence[str]) -> bool:
    """Does the wording remove just the requested member or a single kind?"""
    # A joint row need not map its names to entities separately. Removing
    # exactly the named member still leaves the other members in place.
    member = member_removed(row.statement, planned)
    if member and member in row.names and any(
            token_seq(command_body(text) or text) == token_seq(member)
            for text in asked):
        return True
    missing = left_out(row.statement, planned)
    if len(missing) == 1 and kind_of(missing[0]):
        remainder = reworded_statement(row.statement, names={}, values=missing)
        if remainder and remainder[0] == planned:
            return True
    return False


def nameless_beside(
    units: Sequence[UnitV1], votes: Mapping[tuple[int, str], tuple[EffectAnswer, ...]],
    rows: Mapping[str, CandidateRow],
) -> dict[tuple[int, str], tuple[EffectAnswer, ...]]:
    """The votes on the memories a request for a name leaves alone.

    Beside a change every vote asks for in another memory, one that shows no name of any
    candidate, and that no vote asks for, has no name to lose ("The user has a dog."). Readers
    who call it a part of what was asked mean the dog.
    """
    sure = {row for (_, row), found in votes.items() if one_mind(found, ASKED)}
    names = {name for row in rows.values()
             for name in (*row.names, naming_value(row.statement)) if name}
    if not sure or not names:
        return {}
    return {(unit.n, unit.row): as_votes(VOTE_NOT_ASKED) for unit in units
            if unit.change == PART_WHOLE and unit.row in rows.keys() - sure
            and (found := votes.get((unit.n, unit.row), ())) and ASKED not in found
            and not any(shows(rows[unit.row].statement, name) for name in names)}


def only_named_by(
    rows: Mapping[str, CandidateRow], pool: Mapping[str, CandidateRow],
) -> dict[str, str]:
    """By id, each candidate that only gives the name of something one other candidate alone
    tells of, with that other one.

    "A school is named Ashleigh Primary." says nothing beside "The user's daughter attends
    Ashleigh Primary.": it quotes no other words, and no third memory that can be read is about
    the school. The name of the one a candidate is about ("Omar" of "Omar's number is
    555 0101.") is no detail of it, and a name another memory is about stays for that one.

    Args:
        rows: The candidates of the request.
        pool: Every memory of the scope that can be read.
    """
    every = {memory_id: row for memory_id, row in {**pool, **rows}.items() if row.readable}
    named = {memory_id: row.entity_id for memory_id, row in every.items()
             if row.quotes and row.entity_id not in ("", USER) and not row.about
             and naming_value(row.statement) in row.names}
    told: dict[str, list[CandidateRow]] = {}
    for memory_id, row in every.items():
        for bearer in {row.entity_id, *row.about} if memory_id not in named else ():
            told.setdefault(bearer, []).append(row)
    return {memory_id: row.memory_id for memory_id, bearer in named.items()
            if memory_id in rows and len(tellers := told.get(bearer, ())) == 1
            and (row := tellers[0]).memory_id in rows and row.entity_id != bearer
            and not subtract_spans(every[memory_id].quotes, row.quotes)}


def named_along(
    units: Sequence[UnitV1], votes: Mapping[tuple[int, str], tuple[EffectAnswer, ...]],
    names: Mapping[str, str], rows: Mapping[str, CandidateRow],
) -> tuple[tuple[UnitV1, ...], dict[tuple[int, str], tuple[EffectAnswer, ...]]]:
    """The units and their votes with each memory of ``names`` (`only_named_by`) under the numbers
    of the one that tells of what it names, instead of a number of its own.

    Whoever takes the school from "The user's daughter attends Ashleigh Primary." means its name
    too. The words that go with the name are those of its own number. Where a change that most
    votes did not refuse leaves the name there, as one that takes only a town does, the memory
    that gives the name is asked for by itself. So is one whose words may not go.
    """
    if not names:
        return tuple(units), dict(votes)
    # Earlier versions have their own votes. A correction shares its number with what it fixes.
    choices = Counter(unit.row for unit in units)
    members = Counter(unit.n for unit in units)
    own = {unit.row: unit for unit in units if unit.change == PART_WHOLE and not unit.protected
           and choices[unit.row] == members[unit.n] == 1}
    along: list[UnitV1] = []
    for memory_id, teller in names.items():
        if memory_id not in own:
            continue
        changes = [unit for unit in units if unit.row == teller and (
            given := votes.get((unit.n, teller))) and not is_refused(given)]
        if all(unit.change == PART_WHOLE if unit.after is None else not any(
                shows(unit.after, name) for name in rows[memory_id].names) for unit in changes):
            along += [own[memory_id].model_copy(update={
                "n": unit.n, "goes_with": teller, "basis": None, "choosable": False})
                for unit in changes]
    joined = {unit.row for unit in along}
    kept = tuple(unit for unit in units if unit.row not in joined)
    if len(kept) + len(along) > MAX_UNITS:
        return tuple(units), dict(votes)
    return (*kept, *along), {key: given for key, given in votes.items() if key[1] not in joined}


def things_kept(
    rows: Sequence[CandidateRow], offers: Sequence[Offer], told_of: Iterable[CandidateRow],
    *, names_only: bool = False, asked: Sequence[str] = (),
) -> tuple[tuple[Offer, ...], frozenset[str], frozenset[str]]:
    """Forgetting a name never forgets the thing that bears it.

    For a request that asks for a name. A memory that only gives the name ("The user's band is
    named 铁皮青蛙.") keeps what it says besides ("The user has a band."), and one that tells
    more says it of the band, unless another memory about it is that very sentence. Where no
    memory gives the tie of the one asked for, his facts may (`_untied`). ``told_of`` are
    the scope's rows, ``offers`` what a planner found already: one that takes more than the
    name is replaced ("The user grows leeks." by "... at the user's allotment."). Where the
    store holds nobody for a name, the memory that gives it says whose it is (`_unheld`).

    Returns:
        The rewordings, and the rows no vote takes: one that only names somebody of whom nothing
        else tells ("A person is named 婷婷."), and one that says more beside the name and has no
        wording without it ("Clover sleeps in the barn.", if nothing tells what Clover is). Last,
        the rows of which only the name would be lost, because a memory that stays tells the
        rest: a vote that calls such a row more than was asked means nothing that goes. A row in
        both goes when every vote asks for it and is left and named otherwise.
    """
    worded = {offer.memory_id: offer.after for offer in offers
              if offer.change == REWORD and offer.after}
    store = {row.memory_id: row for row in (*told_of, *rows) if row.readable}
    unheld = _unheld(store.values())

    def bearers(row: CandidateRow) -> frozenset[str]:
        held = frozenset({row.entity_id, *row.about} - {USER, ""})
        return held or frozenset(
            who for who, (name, tie) in unheld.items()
            if shows(row.statement, name) and shows(row.statement, tie))

    # Whom each statement that stays is about: the same words of another one tell another fact.
    stay: dict[str, set[frozenset[str]]] = {}
    for text, row in (*((row.statement, row) for row in store.values()), *(
            (offer.after, store[offer.memory_id]) for offer in offers
            if offer.change == REWORD and offer.after and offer.memory_id in store)):
        stay.setdefault(statement_digest(text), set()).add(bearers(row))
    known = {who for row in rows if row.memory_id in worded for who in bearers(row)}
    # Of whom the store tells anything but a name, also where the request reached only the name.
    beside = {who for row in store.values() if naming_value(row.statement) is None
              for who in bearers(row)}
    cut: dict[str, list[str]] = {}
    proposals: dict[str, list[str]] = {}
    for offer in offers:
        if offer.after:
            cut.setdefault(offer.memory_id, []).append(offer.after)
            if offer.change == REWORD:
                proposals.setdefault(offer.memory_id, []).append(offer.after)
    borne = _names_borne(store.values()) | {who: {name} for who, (name, _) in unheld.items()}
    ties = {who: {tie} for who, (_, tie) in unheld.items()}
    facts: dict[str, list[str]] = {}
    given_at: dict[str, list[tuple[QuoteSpanV1, str]]] = {}
    subjects: dict[tuple[str, str], list[QuoteSpanV1]] = {}
    for row in store.values():
        mine = bearers(row)
        for bearer in mine:
            facts.setdefault(bearer, []).append(row.statement)
        told_as = told_tie(row.statement)
        tie = tie_named(row.statement) or (told_as and told_as[0])
        if tie and len(mine) != 1:
            continue
        if tie:
            who = next(iter(mine))
            ties.setdefault(who, set()).add(USER_TIE_PREFIX + tie)
            given = tied_name(row.statement)
            plain = given[0] if given else tie
            given_at.setdefault(who, []).extend(
                (span, USER_TIE_PREFIX + plain) for span in row.quotes)
        # A memory of two ("Sarah is Ben's wife.") ties the one whose name it begins with.
        for bearer in mine:
            for name in borne.get(bearer, ()):
                if not tie:
                    owned = owned_by(row.statement, name)
                    if owned is None:
                        continue
                    ties.setdefault(bearer, set()).add("'s ".join(owned))
                    if (given := tied_name(row.statement)) and given[1] == name:
                        given_at.setdefault(bearer, []).extend(
                            (span, USER_TIE_PREFIX + given[0]) for span in row.quotes)
                if shows(row.statement, name):
                    subjects.setdefault((bearer, name), []).extend(standing(_quoted(row), (name,)))

    roles: dict[str, set[str]] = {}
    for who, descriptions in ties.items():
        for name in borne.get(who, ()):
            roles.setdefault(name, set()).update(descriptions)
    found: list[Offer] = []
    bare: list[CandidateRow] = []
    told: set[str] = set()
    nameless: set[str] = set()
    identified: set[str] = set()
    for row in rows:
        mine = bearers(row)
        whose = {who: names for who in mine if (names := {
            name for name in borne.get(who, ()) if shows(row.statement, name)})}
        if not row.readable:
            continue
        if not whose:
            # A label learned elsewhere does not put the name in this fact. Where the
            # readers agree on names alone, a planner's wording cannot supply it either.
            planned = worded.get(row.memory_id)
            if planned and _only_member_or_kind(row, planned, asked):
                continue
            if names_only or (planned is None and mine and not mine & borne.keys()):
                nameless.add(row.memory_id)
            continue
        thing = _thing(row, mine, borne)
        kept, group = thing or (None, f"name {' '.join(sorted(mine))}")
        if kept is None and len(whose) == 1 and len(mine) == 1:
            (who, names), = whose.items()
            taken = who in unheld or any(not shows(after, name)
                                        for after in cut.get(row.memory_id, ()) for name in names)
            kept = _of_the_tie(row, names, ties.get(who, set()), taken, [
                span for name in names for span in subjects.get((who, name), ())])
            if (kept is None and names_only and not ties.get(who)
                    and (intro := initials_intro(row, store.values()))
                    and _asks_for(asked, names, [intro[1]])):
                kept = _of_the_tie(row, names, {USER_TIE_PREFIX + intro[1]}, False,
                                   standing(_quoted(row), row.names))
                if kept:
                    identified.add(intro[0])
            if kept is None and not ties.get(who):
                kept = _untied(row, who, borne[who], facts[who], asked)
        proposed = proposals.get(row.memory_id, ())
        if any(len(tuple(value_pattern(name).finditer(row.statement))) > 1 and any(
                not shows(after, name) for after in (*proposed, kept) if after)
                for forms in whose.values() for name in forms):
            nameless.add(row.memory_id)
            continue
        wanted = _wanted_names(row, whose, asked, proposed)
        # A replacement inferred from a tie must remove a requested name too.
        if kept and wanted and all(shows(kept, name) for name in wanted):
            kept = None
        if any(after != kept and not _as_kind(row.statement, after, wanted) and not any(
                _name_wording(row.statement, after, names,
                              _local_ties(row, who, given_at, ties), roles)
                for who, forms in whose.items() if (names := forms & wanted))
               for after in proposed):
            # A planner cannot take a second detail along with a name. Use the stored
            # tie if it supplies a wording of its own, otherwise hold the row.
            if kept is None:
                nameless.add(row.memory_id)
                continue
        elif (planned := worded.get(row.memory_id)) is not None and (
                kept is None or len(token_seq(kept)) <= len(token_seq(planned))):
            continue
        if kept is None:
            bare.append(row)
            continue
        known |= mine
        same = stay.setdefault(statement_digest(kept), set())
        if not any(others <= mine for others in same):
            same.add(mine)
            found.append(Offer(row.memory_id, REWORD, kept, group,
                               thing=thing is not None))
        else:
            told.add(row.memory_id)
    naming = {row.memory_id: bearers(row) for row in bare
              if naming_value(row.statement) is not None or row.memory_id in identified}
    only = {memory_id for memory_id, who in naming.items() if who & known}
    return (tuple(found), (
        frozenset(row.memory_id for row in bare) - only | nameless), frozenset(
        told | only | {memory_id for memory_id, who in naming.items() if who & beside}))


def tombstone_text(words: str, units: Sequence[UnitV1]) -> str:
    """What a forget of words alone remembers as forgotten: the request and what it took.

    Never the statement that held the old value: a later message that tells the current one
    would be refused as the same fact told again.
    """
    lost = dict.fromkeys(
        text for unit in units if unit.change != SENTENCE_ONLY
        for text in (_detail_words(unit) if unit.details else
                     [effect.now for effect in effects((unit,)) if effect.after is None]))
    if not (words.strip() or lost):
        # The request points at what stands elsewhere, and a new wording names no piece.
        lost = dict.fromkeys(_lost_name(unit.now, unit.after)
                             for unit in units if unit.now and unit.after)
    return canonical_statement(" — ".join(filter(None, (words.strip(), *lost))))


def _clauses_telling(span: QuoteSpanV1, text: str, gone: Set[str],
                     held: Sequence[QuoteSpanV1]) -> Iterable[QuoteSpanV1]:
    """The clauses of a sentence that say one of the words ``gone`` is no longer the case,
    without what a memory quotes of them (``held``)."""
    raw = text.encode()
    ended = [(len(text[:low].encode()), len(text[:high].encode()))
             for low, high in replaced_text(text) if content_terms(text[low:high]) & gone]
    for low, high in clause_pieces(text):
        if not any(start < high and low < end for start, end in ended):
            continue
        for part in subtract_spans([span.model_copy(update={
                "byte_start": span.byte_start + low, "byte_end": span.byte_start + high})], held):
            if content_terms(raw[part.byte_start - span.byte_start:
                                 part.byte_end - span.byte_start].decode()) & gone:
                yield part


def rests_on(row: CandidateRow, support: Iterable[Iterable[QuoteSpanV1]]) -> bool:
    """Whether a planner's support lies in what the memory itself quotes, now or before."""
    return not subtract_spans((span for group in support for span in group),
                     (*row.quotes, *row.earlier_quotes))


def support_left(row: CandidateRow, unit: UnitV1) -> tuple[tuple[QuoteSpanV1, ...], ...]:
    """What a reworded memory still rests on: its support groups without the unit's bytes."""
    groups = row.groups or (tuple(range(len(row.quotes))),)
    texts = {span.evidence_id: (span, text) for span, text in _quoted(row)}
    found: list[tuple[QuoteSpanV1, ...]] = []
    for group in groups:
        left = tuple(span for span in subtract_spans((row.quotes[at] for at in group), unit.sources)
                     if _tells(span, texts))
        if left and left not in found:
            found.append(left)
    return tuple(found)


def _tells(span: QuoteSpanV1, texts: Mapping[str, _Quote]) -> bool:
    """Whether a piece of a quote still holds a word."""
    whole, text = texts.get(span.evidence_id, (span, ""))
    data = text.encode("utf-8")[span.byte_start - whole.byte_start:
                                span.byte_end - whole.byte_start]
    return bool(token_seq(data.decode("utf-8", errors="ignore")))


def lost_words(now: str, after: str) -> str:
    """The words of a statement that its shorter form no longer has, as they stand in it."""
    low, high = _lost_range(now, after)
    spans = [(start, end) for _, start, end in token_spans(now, original=True)
             if start < high and low < end]
    return now[spans[0][0]:spans[-1][1]] if spans else now[low:high]


def _lost_range(now: str, after: str) -> tuple[int, int]:
    """Where a statement and its shorter form differ, in characters of the statement."""
    size = min(len(now), len(after))
    low = next((at for at in range(size) if now[at] != after[at]), size)
    high = next((at for at in range(size - low) if now[-1 - at] != after[-1 - at]), size - low)
    return low, len(now) - high


def taken_ranges(unit: UnitV1) -> tuple[tuple[int, int], ...]:
    """The bytes of its statement a smaller change takes, where it takes one piece or marks each:
    the details of a cut, or the old half beside a new value."""
    if unit.change != DROP_ASIDE or not unit.now or not unit.after:
        return unit.details
    low, high = _lost_range(unit.now, unit.after)
    return ((len(unit.now[:low].encode()), len(unit.now[:high].encode())),)


def _detail_words(unit: UnitV1) -> list[str]:
    """The words of each detail a cut takes, as they stand in the statement."""
    raw = (unit.now or "").encode()
    return [raw[low:high].decode().strip(" ,;，；、") for low, high in unit.details]


def _lost_name(now: str, after: str) -> str:
    """The name a statement shows and its reworded form does not."""
    return next(iter(left_out(now, after)), "") or lost_words(now, after)


def effect_key(unit: UnitV1) -> str:
    """The name of one unit in a vote: its number and its memory."""
    return f"{unit.n}:{unit.row}"


def name_taken(unit: UnitV1) -> str | None:
    """The name a rewording takes out of its memory; None for any other unit."""
    if unit.change != REWORD or unit.now is None or unit.after is None:
        return None
    return _lost_name(unit.now, unit.after)


def remainder_key(row: str) -> str:
    """The name of what a memory says without its details: no unit has the number 0."""
    return f"0:{row}"


def _left(units: Sequence[UnitV1]) -> dict[str, str]:
    """By memory with details, what it says without them: its shortest offered text."""
    left: dict[str, str] = {}
    for unit in units:
        if unit.change == CUT and unit.details and unit.after is not None:
            left[unit.row] = min(left.get(unit.row, unit.after), unit.after, key=len)
    return left


def asked_remainders(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
) -> set[str]:
    """Rows still unanimously asked for after removing every offered detail. One whose
    shortest text keeps a detail that every vote asked for is asked for by that detail."""
    return _asked_left(_left(units), answers) - asked_in_rest(units, answers)


def asked_in_rest(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
) -> set[str]:
    """The rows of which the shortest offered text keeps a detail that most votes asked for, so
    that a vote for that text says nothing of what stays beside the detail."""
    return _tells_asked(units, _left(units), _given(units, answers))


def _given(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
) -> dict[tuple[int, str], Sequence[EffectAnswer]]:
    return {(unit.n, unit.row): answers.get(effect_key(unit), ()) for unit in units}


def _asked_left(
    left: Mapping[str, str], answers: Mapping[str, Sequence[EffectAnswer]],
) -> set[str]:
    return {row for row in left if one_mind(answers.get(remainder_key(row), ()), ASKED)}


def refused_beside(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
    lists: Mapping[str, Set[tuple[int, int]]],
) -> set[str]:
    """The rows with a list of which most votes asked for one item and not for another: the
    votes on the items say what goes, and one for the whole memory, or for what is left of it,
    does not take the refused one. A place or a time beside the list is no item of it."""
    return _divided_lists(units, _given(units, answers), lists)


def _divided_lists(
    units: Sequence[UnitV1], votes: Mapping[tuple[int, str], Sequence[EffectAnswer]],
    lists: Mapping[str, Set[tuple[int, int]]],
) -> set[str]:
    said: dict[tuple[str, tuple[int, int]], set[bool]] = {}
    for unit in units:
        given = votes[unit.n, unit.row]
        if len(unit.details) != 1 or not given:
            continue
        (low, high), = unit.details
        for start, end in lists.get(unit.row, ()):
            if start <= low and high <= end:
                said.setdefault((unit.row, (start, end)), set()).add(_refused(given))
    return {row for (row, _), refused in said.items() if len(refused) > 1}


def asked_entirely(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
) -> set[str]:
    """Rows of which every vote asked for each detail by itself and for what is left."""
    spoken = _spoken_for(units)
    short = {unit.row for unit in units if len(unit.details) == 1
             and not one_mind(answers.get(spoken[effect_key(unit)], ()), ASKED)}
    return _asked_left(_left(units), answers) - short


def _spoken_for(units: Sequence[UnitV1]) -> dict[str, str]:
    """By each unit's key, the key of the one a vote is shown for it.

    The replaced half of a statement says what the older memory of its number says, and all
    rows reworded under one number lose the same name. Each such thing is asked about once.
    """
    shown: dict[str, str] = {}
    whole: dict[int, str] = {}
    named: dict[int, str] = {}
    for unit in units:
        if unit.change == PART_WHOLE and unit.followed_by is not None:
            whole.setdefault(unit.n, effect_key(unit))
    for unit in units:
        key = effect_key(unit)
        shown[key] = key
        if unit.change in (DROP_ASIDE, SENTENCE_ONLY):
            shown[key] = whole.get(unit.n, key)
        elif unit.change == REWORD:
            shown[key] = named.setdefault(unit.n, key)
    return shown


def effects(units: Sequence[UnitV1], *, names: Set[str] = frozenset(),
            lines: Mapping[int, int] = MappingProxyType({})) -> tuple[Effect, ...]:
    """What a vote is shown of the units: those of one memory together, least loss first.

    A replaced value or a name is shown as the words that would go, never as the sentence
    before and after: measured live, that form was mostly called partly asked for, whatever
    the person meant. A vote that met the whole row first called it asked for more often than
    one that met the smaller change first. A row that cannot be shown is left out: without an
    answer no vote takes it.

    The details of a memory have a page of their own (``Effect.page``): each as its words, and
    what the memory says without any of them. "Forget where I dry the herbs" asks for a detail
    and not for what is left, "forget that I dry herbs" for what is left, whatever the details
    are called. Several details together are not shown: their answers follow from each one's.

    ``lines`` gives the line of a shown question that takes each number. What a memory says
    without its details goes with the line that takes it whole.
    """
    rest = {unit.row: lines[unit.n] for unit in units
            if unit.change == PART_WHOLE and unit.n in lines}
    order = {memory_id: at for at, memory_id in enumerate(dict.fromkeys(
        unit.row for unit in units))}
    spoken = _spoken_for(units)
    shown = sorted((unit for unit in units if unit.now is not None
                    and spoken[effect_key(unit)] == effect_key(unit)), key=lambda unit: (
        order[unit.row], _LOSS_ORDER[unit.change], unit.n))
    found: list[Effect] = []
    details: list[Effect] = []
    for unit in shown:
        now, after = unit.now or "", unit.after
        if unit.change == CUT and unit.details and after is not None:
            if len(unit.details) == 1:
                word, = _detail_words(unit)
                details.append(Effect(effect_key(unit), word, line=lines.get(unit.n), page=1))
            continue
        if after == now:
            # It takes bytes of messages and leaves the statement: no vote can read that off
            # the statement, so only a person's number takes it (``forget.last_offer``).
            continue
        if after is not None and unit.change == DROP_ASIDE:
            now, after = lost_words(now, after), None
        elif after is not None and unit.change == REWORD:
            now, after = _lost_name(now, after), None
        found.append(Effect(effect_key(unit), now, after, line=lines.get(unit.n)))
    details += [Effect(remainder_key(row), text, line=rest.get(row), page=1)
                for row, text in _left(units).items()]
    found.extend(Effect(remainder_key(u.row), u.after) for u in units
                 if u.row in names and u.change == REWORD and u.after)
    return (*found, *details)


def to_confirm(units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
               rows: Set[str], lists: Mapping[str, Set[tuple[int, int]]]) -> frozenset[str]:
    """The names of the whole memories among ``rows`` that every reader asked for, and of what
    each is without its details (`effects`): when nobody is there to be asked, two more readers
    are, before any of them goes whole (`without_asking`). Of ``lists`` with a refused item
    there is no such rest (`refused_beside`)."""
    whole = {effect_key(unit): unit.row for unit in units
             if unit.change == PART_WHOLE and unit.row in rows
             and one_mind(answers.get(effect_key(unit), ()), ASKED)}
    rest = set(whole.values()) - refused_beside(units, answers, lists)
    return frozenset((*whole, *map(remainder_key, rest)))


def _agreed_cuts(
    units: Sequence[UnitV1], left: Mapping[str, str],
    votes: Mapping[tuple[int, str], Sequence[EffectAnswer]],
    answers: Mapping[str, Sequence[EffectAnswer]],
) -> dict[str, tuple[UnitV1, EffectAnswer]]:
    """A vote for a cut extends to the whole only by agreement on what it leaves.

    The second page shows the shortest remainder. It speaks for a particular
    cut only if that cut leaves exactly those words. An unresolved vote
    without a refusal leaves the choice open.
    """
    found: dict[str, tuple[UnitV1, EffectAnswer]] = {}
    for unit in units:
        if (len(unit.details) != 1 or unit.after != left.get(unit.row)
                or not one_mind(votes[unit.n, unit.row], ASKED)):
            continue
        rest = answers.get(remainder_key(unit.row), ())
        if rest and not one_mind(rest, ASKED):
            unsure = VOTE_UNSURE in rest and VOTE_NOT_ASKED not in rest
            found[unit.row] = unit, VOTE_UNSURE if unsure else VOTE_PART
    return found


def _tells_asked(
    units: Sequence[UnitV1], left: Mapping[str, str],
    votes: Mapping[tuple[int, str], Sequence[EffectAnswer]],
) -> set[str]:
    """The rows whose shortest offered text still has a detail in it that most votes asked for.

    No list goes whole by a cut, so of three members it is the memory with one of them. A vote
    for that text speaks of the member in it and asks for nothing more.
    """
    asked: dict[str, set[tuple[int, int]]] = {}
    taken: dict[str, tuple[tuple[int, int], ...]] = {}
    for unit in units:
        if len(unit.details) == 1 and verdict(votes[unit.n, unit.row]) == ASKED:
            asked.setdefault(unit.row, set()).update(unit.details)
        if unit.change == CUT and unit.details and unit.after == left.get(unit.row):
            taken.setdefault(unit.row, unit.details)
    return {row for row, details in asked.items() if any(
        all(high <= start or end <= low for start, end in taken.get(row, ()))
        for low, high in details)}


def without_asking(
    units: Sequence[UnitV1], votes: Mapping[tuple[int, str], Sequence[EffectAnswer]],
    answers: Mapping[str, Sequence[EffectAnswer]], rows: Set[str], *,
    sure: Set[str] = frozenset(), held: Set[str] = frozenset(), empty: Set[str] = frozenset(),
    topic: bool = False,
) -> dict[tuple[int, str], tuple[EffectAnswer, ...]]:
    """What the readers decide about ``rows`` a person would be asked about, with nobody there.

    The ``votes`` are the ones that would raise the question (`votes_of`), made of the
    ``answers``. Of each row one change goes, or none, and three alike decide:

    - a change shown with the text it leaves, the smallest one first: a vote for it says that
      this was all that was asked. A later reader who called the whole memory not asked for
      counts against it, as he asked for no piece either;
    - the whole memory. It is the most there is to lose, and nobody is shown it before it goes,
      so four readers have to ask for it and none may not (``sure``, `to_confirm`), and no piece
      of it may be refused. Where a piece was asked for, what is left without it has to be asked
      for too, unless that says nothing (``empty``): else the piece was meant. In a request
      that may be about a ``topic`` a refused piece is no limit when the four ask for what is
      left as well: the month somebody joined a team, in "all about my work". A memory that a
      rule holds (``held``) stays;
    - an aside or the pieces, shown by what they lose.

    A row of which nothing goes is named.
    """
    spoken = _spoken_for(units)
    found: dict[tuple[int, str], tuple[EffectAnswer, ...]] = {}
    for row in rows:
        mine = [unit for unit in units if unit.row == row]
        whole = next((unit for unit in mine if unit.change in (PART_WHOLE, SENTENCE_ONLY)), None)
        told = answers.get(effect_key(whole), ()) if whole else ()
        said: dict[int, EffectAnswer | None] = {}
        for unit in mine:
            heard = answers.get(spoken[effect_key(unit)], ())
            later = told[len(heard):] if heard and unit is not whole else ()
            said[unit.n] = verdict((*votes.get((unit.n, row), ()), *(
                vote for vote in later if vote == VOTE_NOT_ASKED)))
        pieces = {verdict(answers.get(spoken[effect_key(unit)], ())) for unit in mine
                  if len(unit.details) == 1}
        entire = whole is not None and row not in held and (
            said[whole.n] == ASKED if whole.change == SENTENCE_ONLY else
            said[whole.n] != VOTE_PART and effect_key(whole) in sure and (
                topic and remainder_key(row) in sure or VOTE_NOT_ASKED not in pieces and (
                    ASKED not in pieces or row in empty
                    or verdict(answers.get(remainder_key(row), ())) == ASKED)))
        smaller = sorted((unit for unit in mine if unit is not whole and said[unit.n] == ASKED),
                         key=lambda unit: (_LOSS_ORDER[unit.change], -len(unit.details)))
        goes = next((unit for unit in smaller if unit.after is not None and not unit.details
                     and unit.change != DROP_ASIDE), whole if entire else None) or next(
                         iter(smaller), None)
        refused = whole is not None and said[whole.n] == VOTE_NOT_ASKED
        for unit in mine:
            found[unit.n, row] = as_votes(ASKED if unit is goes else VOTE_NOT_ASKED
                                        if goes is not None or refused else VOTE_UNSURE)
    return found


def _still_named(unit: UnitV1, target: str, shortest: str, member: str,
                 alternatives: Iterable[tuple[tuple[int, int], str]]) -> bool:
    """The shortest alternative includes the named detail this cut alone removes.

    Check the actual text on both sides of the span too. A cut taking another
    word with it does not get permission from a vote on this detail.
    """
    low, high = unit.details[0]
    raw = (unit.now or "").encode()
    if token_seq((raw[:low] + b" " + raw[high:]).decode()) != token_seq(unit.after or ""):
        return False
    detail = raw[low:high].decode()
    # A shared span by itself proves nothing. Only an independent edit
    # grounded in one named person's exact quote can resolve a join.
    for (start, end), peer in alternatives:
        if start < low < end < high:
            shared = raw[low:end].decode()
            value = raw[end:high].decode()
            retained = raw[start:low].decode()
        elif low < start < high < end:
            shared = raw[start:high].decode()
            value = raw[low:start].decode()
            retained = raw[high:end].decode()
        else:
            continue
        if token_seq(shared):
            # Both sides must have their own exact quote, and the other
            # person must still be there. Overlap alone proves no join.
            if (not member or not peer or token_seq(value) != token_seq(member)
                    or token_seq(retained) != token_seq(peer)
                    or not token_contained(peer, unit.after or "")):
                return False
            detail = member
    return (token_contained(detail, target) and token_contained(detail, shortest)
            and not token_contained(detail, unit.after or ""))


def votes_of(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]], *,
    own: Set[str] = frozenset(), selects: bool = False, limited: bool = False,
    empty: Set[str] = frozenset(), told: Set[str] = frozenset(),
    bound: Set[str] = frozenset(), target: str = "",
    members: Mapping[tuple[int, str], str] = MappingProxyType({}),
    rendered: Set[tuple[str, str, str]] = frozenset(),
    by: Mapping[str, Set[tuple[int, int]]] = MappingProxyType({}), topic: bool = False,
    lists: Mapping[str, Set[tuple[int, int]]] = MappingProxyType({}),
) -> dict[tuple[int, str], tuple[EffectAnswer, ...]]:
    """The answers of one vote round for every unit, as the record stores them.

    ``answers`` is the judge's reply by `effect_key`. A unit a vote was not shown takes the
    answers of the one shown for it. A whole row shown with smaller pieces of it, its details
    and what is left without them, is asked for when every vote asked for it as it stands and
    half of the votes or more refused none of the pieces. For an agreed cut with its own
    remainder, the votes must also agree on that remainder. Otherwise the request named one of
    them: the whole row is ``part``, and `decide` takes the details every vote asked for.

    "Forget that I bake rye bread" doesn't name the clay oven, so the votes refuse it. The row
    goes all the same when every vote asked for what is left, the pick called the memory the
    asked fact itself (``own``; one it called a part holds another fact), and no unmentioned name
    or value is left in it. Such a name may be a detail no reading separated. Nor does
    it go when every vote asked for one detail beside a refused one: that one was meant. A request
    that ``selects`` memories ("all events from December") names no piece of any of them.

    Where nothing is said without the details (``empty``: "The user lived."), they are the
    memory. Asked for, they take the row of the asked fact with them, and are never cut alone:
    the cut that leaves nothing has no answer, so no question offers it.

    Of a memory that tells nothing the asking words do not say (``told``: "that I liked Thai
    and Mexican restaurants"), no piece is a limit: a request for a detail never says the
    detail. Every vote for the whole of it is enough. In the recorded votes 223 such rows with
    pieces were meant whole and none for a detail.

    A vote for the shortest alternative cannot contradict the one agreed cut
    when that alternative still contains the very detail named by ``target``. Nor does it, or
    a vote for the whole, ask for an item of a list that most votes did not ask for beside
    one they did (``lists``, `refused_beside`).

    In a memory with a list of which one member cannot be cut out (``bound``), a vote for the
    whole may mean that member alone. A refusal of another one stands against it.

    Not every reading calls such a request one for a whole thing. Where its own words hold a
    limit all the same (``limited``), two different memories every vote asked for as they
    stand are selected by it, unless another piece of them may be what was meant
    (`selected_rows`). Without a limit two memories show nothing here: "forget Cedar Pool"
    has the same votes for each memory that only names the pool. A request for a ``topic``
    asks for a memory whole when every vote asks for what is left without its pieces too: the
    clinic of a screening is no limit to "all my health information". A refused item of a list
    is one.
    """
    spoken = _spoken_for(units)
    found = {(unit.n, unit.row): tuple(answers.get(spoken[effect_key(unit)], ()))
             for unit in units}
    emptied = set[str]()
    single = {(unit.row, unit.details[0]): found[unit.n, unit.row] for unit in units
              if len(unit.details) == 1}
    left = _left(units)
    pair = {unit.row for unit in units if limited and unit.change == PART_WHOLE
              and one_mind(found[unit.n, unit.row], ASKED)}
    pair = pair - _open_pieces(units, answers, by) if two_memories(units, pair) else set[str]()
    chosen = selected_rows(units, answers, by)
    for unit in units:
        # What a request only selects by is no part of what it asks for.
        if len(unit.details) == 1 and unit.row not in chosen and (
                unit.details[0] in by.get(unit.row, ())):
            found[unit.n, unit.row] = single[unit.row, unit.details[0]] = (
                as_votes(VOTE_NOT_ASKED) if found[unit.n, unit.row] else ())
    proven = {(u.n, u.row): name for u in units if (name := members.get((u.n, u.row)))
              and (u.row, name, u.after or "") in rendered}
    peers = {(u.row, u.details[0]): proven.get((u.n, u.row), "") for u in units
             if len(u.details) == 1 and VOTE_NOT_ASKED in found[u.n, u.row]
             and one_mind(found[u.n, u.row], VOTE_NOT_ASKED, VOTE_PART)}
    retained = {u.row for u in units if target and len(u.details) == 1 and u.row in left
                and one_mind(found[u.n, u.row], ASKED)
                and _still_named(u, target, left[u.row], proven.get((u.n, u.row), ""), (
                    (span, peers.get((row, span), "")) for (row, span), votes in single.items()
                    if row == u.row and votes and _refused(votes)))}
    one_cut = _agreed_cuts(units, left, found, answers)
    entire = asked_entirely(units, answers)
    # Where the votes refuse the very words of the request they say nothing so sure.
    again = _divided_lists(units, found, lists) - {
        unit.row for unit in units if len(unit.details) == 1
        and _refused(found[unit.n, unit.row]) and token_contained(
            (unit.now or "").encode()[slice(*unit.details[0])].decode(), target)}
    for unit in units:
        if len(unit.details) > 1:
            found[unit.n, unit.row] = together(
                [single.get((unit.row, detail), ()) for detail in unit.details])
        elif unit.change == PART_WHOLE and unit.row in left:
            given, rest = found[unit.n, unit.row], answers.get(remainder_key(unit.row), ())
            details = [votes for (row, _), votes in single.items() if row == unit.row]
            if unit.row in chosen:
                if given and not one_mind(given, ASKED):
                    found[unit.n, unit.row] = as_votes(VOTE_UNSURE)
                continue
            if unit.row in told and one_mind(given, ASKED):
                continue
            if unit.row in bound and ASKED in given and any(map(_refused, details)):
                found[unit.n, unit.row] = as_votes(VOTE_UNSURE)
                continue
            if unit.row in empty and all(one_mind(votes, ASKED) for votes in details):
                if given and not (one_mind(given, ASKED) and unit.row in own):
                    found[unit.n, unit.row] = as_votes(VOTE_UNSURE)
                emptied.add(unit.row)
                continue
            if selects and one_mind(given, ASKED) and _refused(rest) and any(
                    one_mind(votes, ASKED) for votes in details):
                # It selects memories and asks for a detail of them all the same.
                found[unit.n, unit.row] = as_votes(VOTE_UNSURE)
                continue
            if unit.row in pair or one_mind(given, ASKED) and (
                    selects or unit.row in entire or topic and unit.row not in again and (
                    one_mind(rest, ASKED)) or (
                    unit.row in own and one_mind(rest, ASKED) and _bare(left[unit.row], target)
                    and not any(one_mind(votes, ASKED) for votes in details))):
                continue
            if not (given and rest and all(details)):
                found[unit.n, unit.row] = ()
            elif unit.row in again and one_mind(given, ASKED, VOTE_PART):
                found[unit.n, unit.row] = as_votes(VOTE_PART)
            elif unit.row in one_cut and one_mind(given, ASKED):
                found[unit.n, unit.row] = as_votes(one_cut[unit.row][1])
            elif (unit.row in retained and one_mind(rest, ASKED) and ASKED in given
                  and one_mind(given, ASKED, VOTE_PART) and any(map(_refused, details))
                  and sum(one_mind(votes, ASKED) for votes in details) == 1):
                found[unit.n, unit.row] = as_votes(VOTE_PART)
            elif (one_mind(given, ASKED) and VOTE_PART in rest
                  and any(one_mind(votes, ASKED) for votes in details)
                  and any(VOTE_NOT_ASKED in votes for votes in details)):
                # A vote for only part of the remainder and a refusal on another detail
                # contradict the whole. Let the table take only the agreed detail.
                found[unit.n, unit.row] = as_votes(VOTE_PART)
            elif (less := not one_mind(given, ASKED)) and not one_mind(rest, ASKED):
                pass
            elif less or _refused(rest) or any(map(_refused, details)):
                # Without its details alone the row would still tell what was asked for: more than
                # half of the votes asked for what is left, or half did and no detail is refused,
                # or each of several details was asked for and what is left was not refused
                # outright.
                every = len(details) > 1 and all(one_mind(votes, ASKED) for votes in details)
                found[unit.n, unit.row] = as_votes(VOTE_UNSURE if verdict(rest) == ASKED or (
                    not any(map(_refused, details)) and even(rest)
                ) or not less and every and (ASKED in rest or VOTE_NOT_ASKED not in rest)
                    else VOTE_PART)
    # A majority settles the one smaller change of a memory its readers differ on, and a
    # sentence no memory holds. A cut that takes the details of every other one is still that
    # one. Any second change goes beyond it, and all a memory tells takes every vote. So does
    # what leaves out more than one clause: one of them may be what the others refused, but
    # for several details, of which each was voted on by itself.
    small = [unit for unit in units if unit.change != PART_WHOLE
             and (len(unit.details) > 1 or len(clause_pieces(unit.now or "")) - len(
                 clause_pieces(unit.after or "")) < 2)
             and verdict(found[unit.n, unit.row]) == ASKED]
    for unit in small:
        if all(other is unit or other.row != unit.row
               or other.details and set(other.details) < set(unit.details) for other in small):
            found[unit.n, unit.row] = as_votes(ASKED)
    return {(unit.n, unit.row): () if unit.row in emptied and unit.after == left[unit.row]
            else found[unit.n, unit.row] for unit in units}


def two_memories(units: Sequence[UnitV1], asked: Set[str]) -> bool:
    """Whether ``asked`` holds two different memories asked whole.

    One with a smaller change counts for nothing, because that change may be all that was
    meant; its details do not matter, as the votes read them apart. An old value and the
    memory that replaced it are one fact.
    """
    divided = {unit.row for unit in units if unit.change != PART_WHOLE and not unit.details}
    whole = {unit.row: unit.followed_by for unit in units
             if unit.change == PART_WHOLE and unit.row in asked and unit.row not in divided}
    return sum(later not in whole for later in whole.values()) > 1


def selected_rows(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
    by: Mapping[str, Set[tuple[int, int]]],
) -> frozenset[str]:
    """The rows of which the votes asked for a detail the request only selects by, and refused
    every other: "everything about events from August" over a concert at the park in August.
    Without its month alone the concert is still told, so the row goes whole or is in doubt.
    Where another detail may be meant ("where I went in August"), nothing is selected.

    Args:
        units: The units of one request.
        answers: The judge's replies by `effect_key`.
        by: By memory, the places of its details that say what the request selects by.
    """
    spoken = _spoken_for(units)
    asked: set[str] = set()
    for unit in units:
        votes = answers.get(spoken[effect_key(unit)], ()) if len(unit.details) == 1 and (
            unit.details[0] in by.get(unit.row, ())) else ()
        if one_mind(votes, ASKED):
            asked.add(unit.row)
    return frozenset(asked - _open_pieces(units, answers, by))


def _open_pieces(
    units: Sequence[UnitV1], answers: Mapping[str, Sequence[EffectAnswer]],
    by: Mapping[str, Set[tuple[int, int]]],
) -> set[str]:
    """The rows with a detail, other than what the request selects by, that most votes did not
    refuse: it may be what was asked for, whatever the votes say of the rest."""
    spoken = _spoken_for(units)
    pieces = [(unit.row, answers.get(spoken[effect_key(unit)], ())) for unit in units
              if len(unit.details) == 1 and unit.details[0] not in by.get(unit.row, ())]
    return {row for row, votes in pieces
            if not at_most(votes, VOTE_PART)}


def _bare(text: str, target: str) -> bool:
    """No unmentioned name or value and no number in words. Other scripts are uncertain."""
    return text.isascii() and not left_out(text, target) and not any(
        choice_number(word) is not None for word in token_seq(text))


def _refused(votes: Sequence[EffectAnswer]) -> bool:
    """Whether no majority asked for a piece of a row."""
    return verdict(votes) != ASKED
