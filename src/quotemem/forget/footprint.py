"""What a forget hides of the stored messages, and what stays for a memory that is kept.

`settle` is the one place that decides it. A byte that was asked for goes unless a memory that
stays needs it. Where such a memory needs words that were asked for, they stay, and the result
names both: nothing that was asked for stays without a word. Words that only say whom or what
the forgotten statement is about ("My coach Mira" of "Mira is from Porto.") tell nothing of what
was asked, and neither does a "my" alone.

`needed_words` finds the words a memory that stays needs, `rests_apart` says whether another
citation holds it, `divided` parts a citation between two memories by what readers found in its
clauses, and `left_by` names the words the changes of a request leave before the store sees them.
Pure: byte ranges, and the words that stand in them. No store, no model, no vote.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_left import user_verb
from quotemem.core.forget_match import about_user, tied_name
from quotemem.core.forget_outcome import PartAt, bytes_between
from quotemem.core.forget_receipts import StayV1
from quotemem.core.forget_reword import assigns_only
from quotemem.core.judge_structure import without_time_phrases
from quotemem.core.placement import Says, place, said
from quotemem.core.privacy import clause_pieces, clause_words, naming_value
from quotemem.core.privacy_rule import (
    FORMS,
    Found,
    candidate_tokens,
    has_sign,
    is_distinct,
    is_label,
    normalize_value,
    secrets,
)
from quotemem.core.recall_agent import request_sentences
from quotemem.core.relearn import another_actor
from quotemem.core.statement import statement_digest, token_spans
from quotemem.forget.guard import bound_spans, names_bearer
from quotemem.forget.request_record import WHOLE, LeftOpen, SupportedV1, UnitV1, left_span
from quotemem.forget.units import CandidateRow, subtract_spans
from quotemem.store.readable_effect import remaining

if TYPE_CHECKING:
    from quotemem.forget.retold import Answer
    from quotemem.forget_kernel.surfaces import Row

type _Range = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Need:
    """What a memory that stays needs of one citation.

    Attributes:
        memory_id: The memory.
        quote: Its citation.
        words: The parts of the citation that tell it, or None where nothing shows which do: it
            is told in other words, or in another language.
        voted: The parts of the citation the request has a vote or an answer for. The other
            words of the citation stay with the memory.
        groups: Its support groups, where words of its statement are not found in the citation:
            what a cut leaves of them has to tell it still.
        statement: What the memory says.
        given: The passwords, keys and numbers in words that the votes gave away by themselves.
            No memory keeps those (``agent.value_sweeps``).
    """

    memory_id: str
    quote: QuoteSpanV1
    words: tuple[QuoteSpanV1, ...] | None = None
    voted: tuple[QuoteSpanV1, ...] = ()
    groups: tuple[tuple[QuoteSpanV1, ...], ...] = ()
    statement: str = ""
    given: tuple[QuoteSpanV1, ...] = ()


@dataclass(frozen=True, slots=True)
class Settled:
    """The bytes a forget hides, those it was asked for and leaves, and those nobody could say
    tell what was asked.

    ``pending`` is what only a reader can say: whether the memories that stay are still told.
    ``supported`` are the readings that said so.
    """

    withheld: tuple[QuoteSpanV1, ...] = ()
    stays: tuple[StayV1, ...] = ()
    unread: tuple[QuoteSpanV1, ...] = ()
    pending: tuple[Support, ...] = ()
    supported: tuple[SupportedV1, ...] = ()


def _shown_whole(_quote: QuoteSpanV1) -> Sequence[QuoteSpanV1]:
    return ()


def settle(
    asked: Sequence[QuoteSpanV1], needs: Sequence[Need],
    read: Callable[[QuoteSpanV1], str | None], *, told: Collection[str] = (),
    beside: Sequence[QuoteSpanV1] = (),
    hidden: Callable[[QuoteSpanV1], Sequence[QuoteSpanV1]] = _shown_whole,
    supported: Collection[SupportedV1] | None = (),
) -> Settled:
    """Divide the bytes ``asked`` for into those that go and those that stay.

    A memory whose words are found keeps those words. One whose words are not found keeps what
    the votes left of its citation, and all of it without a vote. Where a memory that goes rests
    on the citation too, a vote on all of it can be one on that memory, and nothing shows which
    words the other one needs. It then keeps them all, unless another citation holds it.

    No vote on what was asked says that a memory which stays is told elsewhere. Where words of
    its statement are not found in what the cut leaves of its citations, a reader has to find it
    there (``supported``). Without that it keeps every word of the citation but a secret that was
    asked for itself (``Need.given``).

    Args:
        asked: The byte ranges the request takes, in any order.
        needs: What the memories that stay need.
        read: The original text of a range.
        told: The statements the request takes, or takes a detail of.
        beside: Bytes the request has no say over, which stay without a word.
        hidden: The parts of a citation that the store shows no more, whatever goes now.
        supported: What readers found of the memories that stay, or None for a draft: it takes
            each of them for told and says what to ask (``Settled.pending``).
    """
    def tells(span: QuoteSpanV1) -> bool:
        return bool(clause_words(read(span) or ""))

    held: dict[str, list[_Range]] = {}
    for span in beside:
        held.setdefault(span.evidence_id, []).append(_ends(span))
    claimed: list[tuple[Need, QuoteSpanV1]] = []
    for need in needs:
        words = need.words
        if words and len(words) > 1 and need.statement and need.statement in told:
            # A vote on a repeated assertion does not single out its time.
            for gap in subtract_spans([need.quote], words):
                if gap.byte_start == need.quote.byte_start or gap.byte_end == need.quote.byte_end:
                    continue
                if any(span.evidence_id == gap.evidence_id
                       and gap.byte_start <= span.byte_start and span.byte_end <= gap.byte_end
                       for span in (*asked, *need.voted)):
                    continue
                body = read(gap)
                if body and body.strip() and not without_time_phrases(body).strip():
                    words = (*words, gap)
        rest = subtract_spans([need.quote], need.voted) if need.voted else ()
        if words is None and not need.voted:
            words = (need.quote,)
        parts = (*subtract_spans(rest, words or ()), *(words or ()))
        held.setdefault(need.quote.evidence_id, []).extend(map(_ends, parts))
        claimed.extend((need, part) for part in parts)

    def proposed_cut() -> tuple[QuoteSpanV1, ...]:
        return tuple(dict.fromkeys(part for span in asked for part in _trimmed(
            span, held.get(span.evidence_id, ()), read)))

    withheld = proposed_cut()
    pending: dict[tuple[str, str], Support] = {}
    blocked: dict[Need, Sequence[QuoteSpanV1]] = {}
    for need in needs:
        if not need.groups or not _inside(need.quote, withheld):
            continue
        check = support_after(need, withheld, read, hidden)
        if check is None:
            continue
        if supported is None and check.text:
            pending[need.memory_id, need.statement] = check
        elif not any(map(check.found_by, supported or ())):
            blocked[need] = subtract_spans([need.quote], need.given)
            held[need.quote.evidence_id].extend(map(_ends, blocked[need]))
    if blocked:
        claimed = [(need, part) for need, part in claimed if need not in blocked]
        claimed.extend((need, part) for need, parts in blocked.items() for part in parts)
        withheld = proposed_cut()
    ranges: dict[str, list[QuoteSpanV1]] = {}
    for span in asked:
        ranges.setdefault(span.evidence_id, []).append(span)
    runs: dict[str, list[QuoteSpanV1]] = {}
    for run in _joined(asked):
        runs.setdefault(run.evidence_id, []).append(run)
    cuts: dict[str, list[QuoteSpanV1]] = {}
    for cut in withheld:
        cuts.setdefault(cut.evidence_id, []).append(cut)
    stays: dict[StayV1, None] = {}
    for need, claim in claimed:
        message = claim.evidence_id
        for run in runs.get(message, ()):
            for part in _inside(run, [claim]):
                if not any(char.isalnum() for char in read(part) or ""):
                    continue
                # What is said together: the sentence, and the stretch asked for as one.
                near = [run, *(place for place in _sentences(need.quote, read)
                               if _inside(place, [part]))]
                gone = " ".join(read(cut) or "" for place in near
                                for cut in _inside(place, cuts.get(message, ())))
                about = not tells(part) or _subject(
                    read(part) or "", gone, told, "" if need.words is None else need.statement,
                    whole=any(not any(map(tells, _inside(span, cuts.get(message, ()))))
                              for span in ranges[message] if _inside(part, [span])))
                stays[StayV1(span=part, memory_id=need.memory_id, about=about)] = None
    return Settled(withheld, tuple(stays), pending=tuple(pending.values()))


def divided(
    told: Mapping[QuoteSpanV1, Answer], others: Mapping[str, Mapping[QuoteSpanV1, Answer]],
    apart: Collection[str] = (),
) -> Settled:
    """Part the clauses of one citation by what the readers found in them.

    A clause goes where they find what is forgotten and nothing of a memory that stays. One
    that stays and that they find in no clause needs them all, or none if it is ``apart``.

    Args:
        told: Whether each clause tells what is forgotten.
        others: The same of each memory that stays and whose words are not found there.
        apart: Those of them that another citation holds (`rests_apart`).
    """
    found = [clause for clause, answer in told.items() if answer == "yes"]
    stays = tuple(
        StayV1(span=clause, memory_id=memory_id) for memory_id, answers in others.items()
        for clause in found
        if answers[clause] != "no" or memory_id not in apart and "yes" not in answers.values())
    held = [stay.span for stay in stays]
    return Settled(tuple(clause for clause in found if clause not in held), stays, tuple(
        clause for clause, answer in told.items() if answer == "unavailable"))


def read_words(rows: Iterable[CandidateRow], cuts: Sequence[QuoteSpanV1]) -> Iterator[QuoteSpanV1]:
    """The words of a partly hidden message that a cited statement accounts for.

    An unplaced word of the statement can be a paraphrase within the clause that tells it.
    A separate clause needs its own reading. A translation without any anchor cannot be split.
    """
    if not cuts:
        return
    touched = {span.evidence_id for span in cuts}
    for row in rows:
        if not row.readable:
            continue
        for quote, text in zip(row.quotes, row.quote_texts, strict=False):
            if quote.evidence_id not in touched or not text:
                continue
            found = place(text, row.statement)
            ranges = found.told
            if found.missing:
                ranges = tuple((a, b) for a, b in clause_pieces(text) if not found.told or any(
                    start < b and a < end for start, end in found.told))
            for low, high in ranges:
                yield _at(quote, (quote.byte_start + low, quote.byte_start + high))


def intact_support(
    quotes: Sequence[QuoteSpanV1], groups: Sequence[Sequence[int]],
    hides: Sequence[QuoteSpanV1], *, visible: Collection[QuoteSpanV1] | None = None,
) -> Iterator[QuoteSpanV1]:
    """A group still tells the fact when every citation in it survives the cuts."""
    for group in groups or (range(len(quotes)),):
        spans = [quotes[at] for at in group]
        if visible is not None and not all(span in visible for span in spans):
            continue
        if not any(_inside(span, hides) for span in spans):
            yield from spans


def shared_citations(
    quotes: Iterable[QuoteSpanV1], visible: Mapping[QuoteSpanV1, str],
    keepers: Mapping[QuoteSpanV1, Sequence[str]],
) -> Iterator[StayV1]:
    """Name the keepers that cite every word of an intact passage."""
    for quote in quotes:
        raw = visible[quote].encode()
        for other, keys in keepers.items():
            for part in _inside(quote, [other]):
                before = raw[:part.byte_start - quote.byte_start]
                after = raw[part.byte_end - quote.byte_start:]
                if not any(c.isalnum() for c in (before + after).decode()):
                    yield from (StayV1(span=part, memory_id=key) for key in keys)


def left_by(
    going: Iterable[UnitV1], rows: Mapping[str, CandidateRow], hides: Sequence[QuoteSpanV1],
    refused: Sequence[QuoteSpanV1] = (),
    sentences: Mapping[QuoteSpanV1, tuple[QuoteSpanV1, str]] | None = None,
    messages: Sequence[Row] = (),
) -> LeftOpen:
    """What changes of a request ask for and leave: the words that a memory which stays needs
    (``stays``), and the citations of a whole memory that support it together and keep every
    byte (``left``). They still tell that memory, also where its words are not found in them.

    Args:
        going: The changes that go, each with the bytes it asked for before anything narrowed
            them. Of a whole memory it asks for the words that tell it, where they are found.
        rows: The memories of the request by ID, those that go included.
        hides: The bytes the changes hide in the end. What they leave of a citation whose words
            are not found was left for its memory.
        refused: The clauses the votes refused by themselves. Nobody asked for those.
        sentences: Of each hidden range the sentence it stands in, with its place.
        messages: Readable messages that can give a value apart from its label.
    """
    units = tuple(going)
    going = [unit for unit in units if unit.item is not None and unit.row in rows]
    changed = {unit.row for unit in going}
    leaving = [rows[unit.row].statement for unit in going if unit.change == WHOLE]
    texts = {span: text for row in rows.values()
             for span, text in zip(row.quotes, row.quote_texts, strict=False) if text}

    def read(span: QuoteSpanV1) -> str | None:
        for quote, text in texts.items():
            if (quote.evidence_id == span.evidence_id and quote.byte_start <= span.byte_start
                    and span.byte_end <= quote.byte_end):
                return text.encode()[span.byte_start - quote.byte_start:
                                     span.byte_end - quote.byte_start].decode(errors="ignore")
        return None

    asked: list[QuoteSpanV1] = []
    intact: list[QuoteSpanV1] = []
    for unit in going:
        if unit.change != WHOLE:
            asked.extend(unit.sources)
            continue
        row = rows[unit.row]
        found = {quote: place(texts[quote], row.statement) for quote in row.quotes
                 if quote in texts}
        missing = [one.missing for one in found.values()]
        if missing and not missing[0].intersection(*missing[1:]):
            told = [_at(quote, (quote.byte_start + low, quote.byte_start + high))
                    for quote, one in found.items() for low, high in one.told]
            asked.extend(part for span in unit.sources for part in _inside(span, told))
        intact.extend(intact_support(row.quotes, row.groups, hides))
    needs: list[Need] = []
    for row in (row for key, row in rows.items() if key not in changed and row.readable):
        own = {span: texts[span] for span in row.quotes if span in texts}
        for quote in own:
            if part := _inside(quote, asked):
                words = needed_words(
                    row.statement, quote, own, [[row.quotes[at] for at in group]
                                                for group in row.groups],
                    leaving, single=not row.about)
                needs.append(Need(row.memory_id, quote, (
                    subtract_spans(part, hides) if words is None else words),
                    statement="" if words is None else row.statement))
    values = {value: [key for key, row in rows.items()
                      if row.readable and key not in changed
                      and value in _inside(value, row.quotes)]
              for value in _values_left(units, hides, read, sentences or {}, messages)}
    return LeftOpen(
        (*(left_span(part) for part in subtract_spans(intact, refused)
           if clause_words(read(part) or "")),
         *(left_span(value) for value, keys in values.items() if not keys)),
        stays=(*(StayV1(memory_id=key, span=value) for value, keys in values.items()
                 for key in keys),
               *settle(asked, needs, read, told=[rows[u.row].statement for u in going]).stays))


def _values_left(
    units: Sequence[UnitV1], hides: Sequence[QuoteSpanV1],
    read: Callable[[QuoteSpanV1], str | None],
    sentences: Mapping[QuoteSpanV1, tuple[QuoteSpanV1, str]],
    messages: Sequence[Row],
) -> Iterator[QuoteSpanV1]:
    """The passwords, keys and numbers that were asked for and stay readable: those of a voted
    message range, and the one that hidden words lead up to. Behind "My GitHub token is" it is
    what was asked for, whatever a reader said of the value by itself."""
    found = {span: None for unit in units if unit.item is None and unit.now
             for source in unit.sources
             if source.byte_end - source.byte_start == len(unit.now.encode())
             for span, value in secrets_in(source, unit.now) if read(span) == value}
    # A value can precede its label or stand in another sentence of the same message.
    # This is a warning only. A label never grants authority to hide another value.
    labels: dict[str, list[tuple[QuoteSpanV1, str]]] = {}
    for gone, (sentence, text) in sentences.items():
        raw = text.encode()
        first = max(0, gone.byte_start - sentence.byte_start)
        last = gone.byte_end - sentence.byte_start
        hidden = raw[first:last].decode(errors="ignore")
        label = (gone, hidden)
        labels.setdefault(gone.evidence_id, []).append(label)
        places = ((0, sentence.evidence_id, sentence.byte_start),)
        for secret in _possible_values(text, (label,), places):
            low = len(text[:secret.start].encode())
            high = low + len(text[secret.start:secret.end].encode())
            if (low >= last and not clause_words(raw[last:low].decode(errors="ignore"))
                    or _names_field(hidden, secret.kind)):
                found[_at(sentence, (sentence.byte_start + low, sentence.byte_start + high))] = None
    for row in messages:
        words = [entry for _, ref in row.parts for entry in labels.get(ref, ())]
        if not words:
            continue
        for secret in _possible_values(row.text, words, row.places):
            if not any(_names_field(word, secret.kind) for _, word in words):
                continue
            for ref, low, high in bytes_between(row.text, row.places, secret.start, secret.end):
                found[QuoteSpanV1(evidence_id=ref, byte_start=low, byte_end=high)] = None
    for span in found:
        yield from span.without(hides)


_LABELLED = frozenset(form.kind for form in FORMS if form.labels)


def _possible_values(
    text: str, hidden: Iterable[tuple[QuoteSpanV1, str]], places: Sequence[PartAt],
) -> Iterator[Found]:
    """Look for a distinctive unplaced value only when a hidden label has no value yet."""
    known = secrets(text)
    yield from known
    if known:
        return
    labels = [span for span, part in hidden
              if any(is_label(normalize_value(w)) for w in part.split())]
    if not labels:
        return
    for low, high in candidate_tokens(text):
        value = normalize_value(text[low:high])
        if not is_distinct(value) or not has_sign(value):
            continue
        # A run spanning the hidden label can be a whole sentence. Its segments
        # remain candidates, as does a separate value that sounds like a label.
        if is_label(value) and any(
            span.evidence_id == ref and span.byte_start < end and begin < span.byte_end
            for ref, begin, end in bytes_between(text, places, low, high) for span in labels
        ):
            continue
        start = text.find(value, low, high)
        if start >= 0:
            yield Found("credential", "secret", start, start + len(value))


def _names_field(text: str, kind: str) -> bool:
    """A field name or a privacy label can link separated words to a value."""
    field = clause_words(kind.replace("_", " "))
    return bool(field and field <= clause_words(text)) or (
        kind in _LABELLED and any(is_label(normalize_value(w)) for w in text.split()))


def secrets_in(source: QuoteSpanV1, text: str) -> Iterator[tuple[QuoteSpanV1, str]]:
    """Each password, key and number of a passage, with its place in the message."""
    for secret in secrets(text):
        value = text[secret.start:secret.end]
        start = source.byte_start + len(text[:secret.start].encode())
        yield _at(source, (start, start + len(value.encode()))), value


def needed_words(
    statement: str, quote: QuoteSpanV1, texts: Mapping[QuoteSpanV1, str],
    groups: Iterable[Sequence[QuoteSpanV1]], leaving: Collection[str], *, apart: bool = False,
    worded: Collection[str] = (), single: bool = False,
) -> tuple[QuoteSpanV1, ...] | None:
    """What a memory that stays needs of one of its citations, or None for the whole of it.

    It needs the words that tell it there, and the whole where no support group shows every
    word of its statement: the rest can be told in other words. Not in a citation that a
    leaving memory says every word of ("I row for Kestrel Club" beside "The user's team is
    named Kestrel Club."): its other words are what the forget takes.

    Args:
        statement: What the memory says.
        quote: One of its citations.
        texts: The original text of each citation that can be read.
        groups: The citations that support it together, by group.
        leaving: The statements of the memories the forget takes. A word such a memory gives is
            no word the text hides: "sister" where it says "Mia".
        apart: Whether a support that loses nothing holds the memory. Its words are then all it
            needs here, however many they are.
        worded: The present statements of the memories the forget rewords. They give words as
            well. Only a detail of them goes, so the text is not all theirs.
        single: Whether the memory is about one bearer alone. One that only gives a name is
            then told by the name.
    """
    text = texts.get(quote)
    if not text:
        return None
    if aligned := bound_spans(statement, text, quote, protect=True):
        return aligned
    others = [(other, ()) for other in (*leaving, *worded)]
    placed = {span: place(words, statement, others) for span, words in texts.items()}
    name = naming_value(statement) if single else None
    optional = Says(statement).terms - Says(name).terms if name else frozenset[str]()
    shown = [[placed[span] for span in spans if span in placed]
             for spans in groups if quote in spans]
    whole = any(any(part.held for part in group) and group[0].missing.intersection(
        *(part.missing for part in group)) <= optional for group in shown)
    if apart and not whole:
        ranges = said(text, statement)
    elif whole or told_whole(text, leaving):
        ranges = placed[quote].held
    else:
        return _name_among_clauses(statement, quote, text, leaving)
    if not whole and not ranges:
        return None
    return tuple(_at(quote, (quote.byte_start + start, quote.byte_start + end))
                 for start, end in ranges)


def _name_among_clauses(
    statement: str, quote: QuoteSpanV1, text: str, leaving: Collection[str],
) -> tuple[QuoteSpanV1, ...] | None:
    """What a memory that only gives a name needs of a citation where a leaving memory says
    every word of the clause the name stands in: the name there, and every other clause. None for
    any other memory or citation: one of the words nobody asked for can tell whose name it is."""
    name = naming_value(statement)
    clauses = dict(passages(quote, text)) if name else {}
    names = [_at(quote, (quote.byte_start + start, quote.byte_start + end))
             for start, end in (place(text, name).held if name else ())]
    taken = [span for span, words in clauses.items() if told_whole(words, leaving)]
    held = [part for span in taken for part in _inside(span, names)]
    return (*held, *(span for span in clauses if span not in taken)) if held else None


@dataclass(frozen=True, slots=True)
class Support:
    """What a cut leaves of the citations of a memory that stays, for a reader to check against
    all that the memory says.

    Attributes:
        memory_id: The memory.
        claim: What it says.
        spans: The words of its citations that stay readable, all of them together: one can say
            who, and another what.
        text: Those words as a reader sees them.
    """

    memory_id: str
    claim: str = field(repr=False)
    spans: tuple[QuoteSpanV1, ...]
    text: str = field(repr=False)

    def found(self, spans: Sequence[QuoteSpanV1] = ()) -> SupportedV1:
        """The record of a reading that found the claim in the text, or in ``spans`` of it."""
        return SupportedV1(memory_id=self.memory_id, statement_digest=statement_digest(self.claim),
                           spans=tuple(spans or self.spans))

    def found_by(self, reading: SupportedV1) -> bool:
        """Whether a reading found the claim in words that all stay. It holds as well for a
        smaller cut, which leaves more of them."""
        return (reading.memory_id == self.memory_id
                and reading.statement_digest == statement_digest(self.claim)
                and not subtract_spans(reading.spans, self.spans))


def rests_apart(
    groups: Sequence[Sequence[QuoteSpanV1]], cuts: Sequence[QuoteSpanV1],
    read: Callable[[QuoteSpanV1], str | None],
) -> bool:
    """An uncut group supports the statement only when every citation still reads."""
    return any(group and all(not _inside(quote, cuts) and clause_words(read(quote) or "")
                             for quote in group) for group in groups)


def passages(quote: QuoteSpanV1, text: str) -> Iterator[tuple[QuoteSpanV1, str]]:
    """The clauses of a citation, each with its text."""
    raw = text.encode()
    for start, end in request_sentences(text):
        for low, high in clause_pieces(text, start, end):
            yield quote.model_copy(update={
                "byte_start": quote.byte_start + low, "byte_end": quote.byte_start + high,
            }), raw[low:high].decode()


def together(
    spans: Iterable[QuoteSpanV1], read: Callable[[QuoteSpanV1], str | None],
) -> str:
    """Passages as one text for a reader: a line for each message, a blank where words of it are
    missing."""
    lines: dict[str, list[str]] = {}
    for run in _joined(spans):
        lines.setdefault(run.evidence_id, []).append((read(run) or "").strip())
    return "\n".join(map(" ".join, lines.values()))


def _subjects(
    statement: str, parts: Iterable[tuple[QuoteSpanV1, str]],
) -> Iterator[tuple[str, bool | None]]:
    """A current tie proves the claim. A past tie or another actor needs a reader."""
    tie = tied_name(statement.replace("’s ", "'s "))
    action = None if tie else user_verb(statement)
    if tie or action:
        for part, text in parts:
            for _, clause in passages(part, text):
                if tie:
                    yield clause, names_bearer(tie, clause)
                else:
                    yield clause, False if action and another_actor(action, clause) else None


def support_after(
    need: Need, cuts: Sequence[QuoteSpanV1], read: Callable[[QuoteSpanV1], str | None],
    hidden: Callable[[QuoteSpanV1], Sequence[QuoteSpanV1]] = _shown_whole,
) -> Support | None:
    """None where a memory is certain to be told after the cut, otherwise all the words of its
    citations that stay readable.

    An unplaced word of its statement may be a paraphrase, and the citations of one group can
    each tell a part of it, so only a reading of what is left of them together can settle it.
    Not for a memory that only gives a name: it is told where the name is. The rest of its
    statement says whose name that is, and words of the citation that tell this as well ("I work
    at" for "The user's employer is named Acme Corp.") go where they were asked for.
    """
    gone = (*cuts, *(span for group in need.groups for quote in group for span in hidden(quote)))
    if rests_apart(need.groups, gone, read):
        return None
    left: dict[QuoteSpanV1, None] = {}
    name = naming_value(need.statement)
    for group in need.groups:
        parts = [(part, text) for quote in group for part in subtract_spans([quote], gone)
                 if clause_words(text := read(part) or "")]
        left.update(dict.fromkeys(part for part, _ in parts))
        subjects = list(_subjects(need.statement, parts))
        if any(current for _, current in subjects):
            return None
        texts = ([clause for clause, current in subjects if current is None]
                 if any(current is False for _, current in subjects)
                 else [text for _, text in parts])
        if any(assigns_only(need.statement, text) or name and not place(text, name).missing
               for text in texts):
            return None
        placed = [place(text, need.statement) for text in texts]
        if need.statement and any(one.held for one in placed) and not (
                placed[0].missing.intersection(*(one.missing for one in placed))):
            return None
    runs = tuple(_joined(left))
    return Support(need.memory_id, need.statement, runs, together(runs, read))


def needs_reading(
    statement: str, quote: QuoteSpanV1, text: str, leaving: Collection[str],
) -> bool:
    """An uncertain subject or a partial match needs a check of the surviving words."""
    if any(current is False for _, current in _subjects(statement, [(quote, text)])):
        return True
    return (not bound_spans(statement, text, quote, protect=True)
            and bool(place(text, statement, [(other, ()) for other in leaving]).missing))


def told_whole(text: str, statements: Iterable[str]) -> bool:
    """Whether one of ``statements`` says every word of ``text``."""
    return any(not place(text, statement).unknown for statement in statements)


def _subject(
    stays: str, gone: str, told: Collection[str], needed: str = "", *, whole: bool = False,
) -> bool:
    """Whether the words that stay name nothing but whom or what the forgotten statements are
    about: "Mira" of "Mira is from Porto.", and not "Hill Farm" of "The user is a gardener at
    Hill Farm.", which tells of the user.

    They count as telling the fact unless something shows that the rest of it went: a word of
    the statement that comes after them there. Where none of its words went, the fact being told
    in other words or in another language, only its first word is known to tell no more than
    whom it is about: "Lena" of "Lena is pregnant.", and not "Lena is expecting twins".

    Args:
        stays: The words that stay.
        gone: The words that went beside them.
        told: The forgotten statements.
        needed: The statement of the memory the words that stay tell. It is read for them where
            they are in a language of none of ``told``: the Han words for "my dog" in "The user
            has a dog."
        whole: Whether a range asked for stays whole in them. What went beside it is then no
            part of what it tells: "Lena is expecting twins" beside "a pregnant woman needs rest".
    """
    kept = clause_words(stays)
    if not any(kept & clause_words(statement) for statement in told):
        kept = clause_words(needed)
    went = clause_words(gone) - kept
    found = False
    for statement in told:
        order: dict[str, int] = {}
        for at, (word, _, _) in enumerate(token_spans(statement, original=True)):
            for stem in clause_words(word):
                order.setdefault(stem, at)
        named = [order[stem] for stem in kept & order.keys()]
        if not named:
            continue
        lost = went & order.keys() if not whole or kept <= order.keys() else frozenset[str]()
        first = next((words for word in statement.split() if (words := clause_words(word))),
                     frozenset[str]())
        if went and not lost and kept <= first:
            lost = order.keys() - first
        found = not about_user(statement) and max(named) < min(
            (order[stem] for stem in lost), default=-1)
        if not found:
            return False
    return found


def _ends(span: QuoteSpanV1) -> _Range:
    return span.byte_start, span.byte_end


def _at(span: QuoteSpanV1, ends: _Range) -> QuoteSpanV1:
    return span.model_copy(update={"byte_start": ends[0], "byte_end": ends[1]})


def _inside(run: QuoteSpanV1, spans: Iterable[QuoteSpanV1]) -> list[QuoteSpanV1]:
    """The parts of ``spans`` that lie in ``run``."""
    return [_at(run, (max(run.byte_start, span.byte_start), min(run.byte_end, span.byte_end)))
            for span in spans if span.evidence_id == run.evidence_id
            and span.byte_start < run.byte_end and run.byte_start < span.byte_end]


def _sentences(
    quote: QuoteSpanV1, read: Callable[[QuoteSpanV1], str | None],
) -> list[QuoteSpanV1]:
    text = read(quote) or ""
    return [_at(quote, (quote.byte_start + len(text[:start].encode()),
                        quote.byte_start + len(text[:end].encode())))
            for start, end in request_sentences(text)]


def _joined(spans: Iterable[QuoteSpanV1]) -> list[QuoteSpanV1]:
    """The continuous stretches of ``spans``."""
    runs: list[QuoteSpanV1] = []
    for span in sorted(spans, key=lambda s: (s.evidence_id, s.byte_start)):
        last = runs[-1] if runs else None
        if last and last.evidence_id == span.evidence_id and span.byte_start <= last.byte_end:
            runs[-1] = _at(last, (last.byte_start, max(last.byte_end, span.byte_end)))
        else:
            runs.append(span)
    return runs


def _trimmed(
    span: QuoteSpanV1, held: Sequence[_Range], read: Callable[[QuoteSpanV1], str | None],
) -> Iterator[QuoteSpanV1]:
    """What is left of ``span`` without ``held``. Spaces a cut exposes stay with the words that
    stay, and a remnant without a letter or a digit is nothing to hide."""
    original = _ends(span)
    for low, high in remaining([original], held):
        if (low, high) == original:
            yield span
            continue
        text = read(_at(span, (low, high)))
        if not text or not any(char.isalnum() for char in text):
            continue
        start = high - len(text.lstrip().encode()) if low > span.byte_start else low
        end = low + len(text.rstrip().encode()) if high < span.byte_end else high
        if start < end:
            yield _at(span, (start, end))
