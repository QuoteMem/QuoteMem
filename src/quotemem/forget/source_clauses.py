"""Read a message's clauses separately before a numbered change can take them."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence, Set

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_consent import PART_WHOLE
from quotemem.core.forget_detail import detail_question, detail_values, quote_ranges
from quotemem.core.forget_match import direct_user_tie
from quotemem.core.forget_reword import (
    assignment_link,
    assigns_only,
    leaves_assignment,
    listed_values,
    shows,
    thing_named,
)
from quotemem.core.placement import place
from quotemem.core.privacy import (
    clause_pieces,
    clause_separator,
    clause_words,
    fact_terms,
    naming_value,
    shown_terms,
    word_start,
)
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import token_contained, token_seq, token_spans
from quotemem.forget.effect import Effect
from quotemem.forget.last_offer import leaves_statement
from quotemem.forget.request_record import CUT, UnitV1
from quotemem.forget.units import CandidateRow, cites_cut, standing, subtract_spans

type _Choice = tuple[int, QuoteSpanV1]


def _repeated(text: str, reference: str) -> list[tuple[int, int]]:
    """Where the message repeats the full wording of another citation."""
    target = token_seq(reference)
    if not target:
        return []
    tokens = token_spans(text, original=True)
    words = [word for word, _, _ in tokens]
    return [(len(text[:a].encode()), len(text[:tokens[i + len(target) - 1][2]].encode()))
            for i, (word, a, _) in enumerate(tokens)
            if word == target[0] and words[i:i + len(target)] == target]


def _unspoken(text: str, owners: Sequence[CandidateRow]) -> list[tuple[int, int]]:
    """A match on words cannot vouch for a symbol absent from their statements."""
    if not owners:
        return []
    tokens = token_spans(text, original=True)
    left = [0, *(end for _, _, end in tokens)]
    right = [*(start for _, start, _ in tokens), len(text)]
    gaps: list[tuple[int, int]] = []
    for a, b in zip(left, right, strict=True):
        gap = text[a:b]
        if not gap or clause_separator(gap.strip().strip(".")):
            continue
        if a == 0:
            present = any(row.statement.startswith(gap) for row in owners)
        elif b == len(text):
            present = any(row.statement.rstrip(".").endswith(gap.rstrip(".")) for row in owners)
        else:
            if not any(unicodedata.category(c).startswith("S") for c in gap):
                continue
            present = any(gap.strip() in row.statement for row in owners)
        if not present:
            gaps.append((len(text[:a].encode()), len(text[:b].encode())))
    return gaps


def _clauses(
    source: QuoteSpanV1, text: str, bounds: Sequence[QuoteSpanV1],
    stretches: Sequence[tuple[int, int]],
) -> list[tuple[QuoteSpanV1, str]]:
    """One partition for all changes touching the same words, in evidence bytes."""
    raw = text.encode()
    base = source.byte_start
    cuts = {edge - base for span in bounds if span.evidence_id == source.evidence_id
            for edge in (span.byte_start, span.byte_end) if base < edge < source.byte_end}
    cuts.update(edge for pair in stretches for edge in pair)
    pieces = [piece for a, b in request_sentences(text) for piece in clause_pieces(text, a, b)]
    result: list[tuple[QuoteSpanV1, str]] = []
    for low, high in pieces:
        edges = [low, *sorted(c for c in cuts if low < c < high), high]
        for left, right in zip(edges[:-1], edges[1:], strict=True):
            body = raw[left:right]
            words = body.decode().strip()
            if token_seq(words):
                start = base + left + len(body) - len(body.decode().lstrip().encode())
                result.append((source.model_copy(update={
                    "byte_start": start, "byte_end": start + len(words.encode())}), words))
    return result


def _bearing(part: QuoteSpanV1, body: str) -> tuple[QuoteSpanV1, str]:
    """Read the words that carry the extra fact, leaving unattached edges alone."""
    terms = [(low, high) for word, low, high in token_spans(body, original=True)
             if clause_words(word)]
    if not terms:
        return part, body
    low, high = word_start(body, terms[0][0]), terms[-1][1]
    return part.model_copy(update={
        "byte_start": part.byte_start + len(body[:low].encode()),
        "byte_end": part.byte_start + len(body[:high].encode())}), body[low:high]


def _heading(
    text: str, request: str, owners: Sequence[CandidateRow], clauses: Sequence[tuple[int, int]],
    phrases: Sequence[str],
) -> int:
    """Leave a heading outside a claim when only the body carries the requested words."""
    if len(clauses) < 2:
        return 0
    raw = text.encode()
    low, high = clauses[0]
    join = raw[high:clauses[1][0]].decode().strip()
    if unicodedata.normalize("NFKC", join) != ":":
        return 0
    # A phrase can state another fact even if the memory records only
    # the second one. Only a single uninterrupted label can stand apart.
    label = raw[low:high].decode()
    if not label.isalnum() or not all(clause_words(word) for word in token_seq(label)):
        return 0
    # An unplaced part of the statement may be a paraphrase of the
    # leading clause. Read it too unless the body accounts for it all.
    stated = frozenset[str]().union(*(fact_terms(row.statement) for row in owners))
    # Even a one-word heading may express a separate request in other
    # words. The body must account for all objects of the request too.
    # A named list asks for its field and every value, not the words
    # introducing the enumeration.
    listing = listed_values(request)
    if listing and listing.inclusive:
        phrases = (listing.label, *listing.values)
    body = shown_terms(raw[clauses[1][0]:].decode())
    if not stated or not stated <= body or not phrases or any(
            not (terms := fact_terms(phrase)) or not terms <= body for phrase in phrases):
        return 0
    subject = fact_terms(request) | stated
    if shown_terms(label) & subject:
        return 0
    if all(shown_terms(raw[a:b].decode()) & subject for a, b in clauses[1:]):
        return high
    return 0


def _telling(
    spoken: Set[QuoteSpanV1], pieces: Sequence[tuple[QuoteSpanV1, str]],
    clauses: Sequence[tuple[int, int]], asked: Set[str], others: Set[str],
    owners: Sequence[CandidateRow],
) -> list[QuoteSpanV1]:
    """Which of a memory's own words go with it unasked: those of a clause that says all of it,
    or of what the request names as much as its quotes tell, and a clause of its words alone
    that says a word of the request. A quote may say only a part of its memory, or a word of it
    in another matter, and nobody was asked about that part.

    Args:
        spoken: The pieces that say nothing but the memory's words.
        pieces: All pieces, in order.
        clauses: The clauses they lie in. Clauses of the memory's words alone that follow each
            other are one telling.
        asked: The terms of the request.
        others: Terms that are not the memory's alone to say here.
        owners: The memory that goes.
    """
    named: list[Set[str]] = []
    for row in owners:
        # A memory that only gives a name is told by the name.
        if terms := fact_terms(naming_value(row.statement) or row.statement) - others:
            named.append(terms)
            if told := terms & asked & shown_terms("\n".join(row.quote_texts)):
                named.append(told)
    tellings: list[list[tuple[QuoteSpanV1, str]]] = []
    last: tuple[QuoteSpanV1, int] | None = None
    places = _places(pieces, clauses)
    mixed = {place for (part, _), place in zip(pieces, places, strict=True) if part not in spoken}
    within: list[QuoteSpanV1] = []
    for (part, body), clause in zip(pieces, places, strict=True):
        if part in spoken and clause in mixed:
            within.append(part)
        if last is None or (clause != last[1] and not (part in spoken and last[0] in spoken)):
            tellings.append([])
        if part in spoken:
            tellings[-1].append((part, body))
        last = part, clause
    found: list[QuoteSpanV1] = []
    for telling in tellings:
        says = shown_terms("\n".join(body for _, body in telling))
        if any(terms <= says for terms in named) or (
                says & asked and not any(part in within for part, _ in telling)):
            found.extend(part for part, _ in telling)
    return found


def _turned(
    parts: Sequence[tuple[QuoteSpanV1, str]], owners: Sequence[CandidateRow],
) -> list[QuoteSpanV1]:
    """The clauses that say words of a memory in another order, beside one that says them in its
    own: "Ann hired Bo in May, Bo hired Ann" are two claims, and the memory is one of them."""
    found: list[QuoteSpanV1] = []
    for row in owners:
        told = [_order(body, row.statement) for _, body in parts]
        order = _order(row.statement, " ".join(body for _, body in parts))
        if order in told:
            found.extend(part for (part, _), words in zip(parts, told, strict=True)
                         if not _follows(words, order))
    return found


def _follows(words: Sequence[str], order: Sequence[str]) -> bool:
    """Whether ``words`` stand in ``order`` one after the other."""
    rest = iter(order)
    return all(word in rest for word in words)


def _order(text: str, other: str) -> list[str]:
    """The words of ``text`` that ``other`` says too, in the order of ``text``."""
    shared = clause_words(other)
    return [stem for word, _, _ in token_spans(text, original=True)
            for stem in sorted(clause_words(word) & shared)]


def _places(
    pieces: Sequence[tuple[QuoteSpanV1, str]], clauses: Sequence[tuple[int, int]],
) -> list[int]:
    """The clause each piece lies in."""
    return [next((i for i, (_, high) in enumerate(clauses) if part.byte_start < high), -1)
            for part, _ in pieces]


def _continued(
    pieces: Sequence[tuple[QuoteSpanV1, str]], clauses: Sequence[tuple[int, int]],
    partial: Set[QuoteSpanV1],
) -> list[tuple[QuoteSpanV1, QuoteSpanV1]]:
    """Each clause of the memory's words alone that names nothing asked ("Berg" and "Sons" of
    a firm), with the clause it continues: the one before it, or else the one after. It has
    no question of its own, only in that clause does it say anything."""
    places = _places(pieces, clauses)
    alone = [part in partial and places.count(place) == 1
             for (part, _), place in zip(pieces, places, strict=True)]
    found: list[tuple[QuoteSpanV1, QuoteSpanV1]] = []
    for at, (part, _) in enumerate(pieces):
        lead = next((i for i in (*range(at - 1, -1, -1), *range(at + 1, len(pieces)))
                     if not alone[i]), None)
        if alone[at] and lead is not None:
            found.append((part, pieces[lead][0]))
    return found


def _shared_ranges(
    span: QuoteSpanV1, text: str, row: CandidateRow,
) -> list[tuple[int, int]]:
    """Locate the refused assertion only inside the bytes both citations use."""
    raw = text.encode()
    shared: list[tuple[int, int]] = []
    for quote in row.quotes:
        if quote.evidence_id != span.evidence_id:
            continue
        low = max(span.byte_start, quote.byte_start) - span.byte_start
        high = min(span.byte_end, quote.byte_end) - span.byte_start
        if low >= high:
            continue
        common = raw[low:high].decode()
        if common in row.statement and token_contained(common, row.statement):
            shared.append((low, high))
        else:
            shared.extend((low + a, low + b) for a, b in place(common, row.statement).told)
    return shared


def _clause_ranges(
    text: str, span: QuoteSpanV1, owners: Sequence[UnitV1], own: Sequence[CandidateRow],
    rows: Mapping[str, CandidateRow], refused_rows: Set[str], additional: bool,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]]:
    """Return the clauses, the memory's own words and the words a refused memory shares."""
    # A citation that says the agreed memory's own words has already
    # been read with that memory. A second telling still needs a vote.
    aligned = [run for u in owners if u.after is None and u.row in rows
               and rows[u.row].readable
               for run in ([(0, len(text.encode()))] if text == rows[u.row].statement
                           else place(text, rows[u.row].statement).told)]
    # A phrase shared by two clauses cannot decide which was meant.
    # Read each neighbouring clause intact unless it is itself agreed.
    clauses = [piece for a, b in request_sentences(text)
               for piece in clause_pieces(text, a, b)]
    if additional:
        echoes = [run for r in own for t in r.quote_texts for run in _repeated(text, t)]
        # Another telling can change inflection. Split it where a
        # stretch carries the entire claim, never at a shared word.
        raw = text.encode()
        claims = [terms for r in own if (terms := fact_terms(r.statement))]
        aligned = echoes or [(a, b) for a, b in aligned
                             if any(c <= shown_terms(raw[a:b].decode()) for c in claims)]
    elif len(clauses) > 1:
        aligned = [(lo, hi) for lo, hi in clauses
                   if any(a <= lo and hi <= b for a, b in aligned)]
    # A word also said by a refused memory on these same bytes is
    # not the going memory's alone. Read that part independently.
    shared = [(a, b) for key in refused_rows
              if rows[key].readable and all(r.memory_id != key for r in own)
              for a, b in _shared_ranges(span, text, rows[key])
              if any(a < hi and lo < b for lo, hi in aligned)]
    return clauses, aligned, shared


def _name_places(
    span: QuoteSpanV1, text: str, own: Sequence[CandidateRow], known: Set[str],
) -> tuple[QuoteSpanV1, ...]:
    """Where a quote shows the name, for memories that say nothing else: "Marta" in "My boss
    Marta" for "A person is named Marta.". The memory doesn't tell the words beside it, and by
    themselves, without the name, they read like what was asked for. One that ties a second name
    to the first says more than a name.
    """
    names = [naming_value(row.statement) for row in own if thing_named(row.statement) is None]
    if len(names) != len(own) or any(
            shows(row.statement, other) and not shows(name, other) and not shows(other, name)
            for row, name in zip(own, names, strict=True) if name for other in known):
        return ()
    found = [standing([(span, text)], (name,)) for name in dict.fromkeys(names) if name]
    if not all(names) or not all(found):
        return ()
    places = dict.fromkeys(part for parts in found for part in parts)
    return tuple(sorted(places, key=lambda part: part.byte_start))


def _spoken_pieces(
    span: QuoteSpanV1, text: str, pieces: Sequence[tuple[QuoteSpanV1, str]],
    aligned: Sequence[tuple[int, int]], shared: Sequence[tuple[int, int]],
    ranges: Sequence[tuple[int, int]], own: Sequence[CandidateRow],
    spellings: Sequence[QuoteSpanV1], asked: frozenset[str],
) -> tuple[set[QuoteSpanV1], set[QuoteSpanV1], list[tuple[QuoteSpanV1, str]]]:
    """Set aside disputed bytes intact for their own ballot."""
    disputed = set(part for part, _ in pieces if any(
        span.byte_start + a < part.byte_end and part.byte_start < span.byte_start + b
        for a, b in shared))
    spoken = set(part for part, _ in pieces if part not in disputed and any(
        span.byte_start + a <= part.byte_start and part.byte_end <= span.byte_start + b
        for a, b in aligned))
    others = shown_terms("\n".join(text.encode()[a:b].decode() for a, b in shared))
    # A pair of characters on both sides of a cut is said by neither side.
    apart = shown_terms(text) - shown_terms("\n".join(body for _, body in pieces))
    spoken.difference_update(_turned(
        [(part, body) for part, body in pieces if part in spoken], own))
    partial = set(spoken)
    spoken.intersection_update(_telling(
        spoken, pieces, ranges, asked, others | apart, own))
    partial.difference_update(spoken)
    spoken.update(part for part, _ in pieces if part in spellings and part not in disputed)
    # A boundary inside a clause can leave a connective on the
    # unaligned side. Keep it outside the new vote.
    edges = {span.byte_start + edge for pair in aligned for edge in pair}

    # An intact phrase placed inside a clause carries its own leading words into the vote.
    def intact(part: QuoteSpanV1) -> bool:
        return (part in partial and any(a < part.byte_start < b for a, b in ranges)
                and (part.byte_start - span.byte_start, part.byte_end - span.byte_start) in aligned)

    # An unspaced name may start with a token carrying no independent fact.
    # A separate connective outside a shared name can still be trimmed.
    bearing = [
        _bearing(part, body) if part not in spoken and not intact(part)
        and (part not in disputed or len(body.split()) > 1)
        and (part.byte_start in edges or part.byte_end in edges) else (part, body)
        for part, body in pieces]
    partial.update(new for (old, _), (new, _) in zip(pieces, bearing, strict=True)
                   if old in partial)
    return spoken, partial, bearing


def shared_bearer(removed: CandidateRow, kept: CandidateRow, request: str) -> bool:
    """Whether the attribute's only citation is the subject of a longer retained fact.

    Compare original rows before the write. Callers must establish the whole-memory
    agreement and the separate refusal of the other fact from the request's votes.
    """
    if (removed.memory_id == kept.memory_id or not removed.entity_id
            or removed.entity_id != kept.entity_id or any(
                not r.readable or r.maybe or len(r.quotes) != 1 or len(r.quote_texts) != 1
                for r in (removed, kept))):
        return False
    span, text = removed.quotes[0], removed.quote_texts[0]
    quote, body = kept.quotes[0], kept.quote_texts[0]
    if (span.evidence_id != quote.evidence_id or span.byte_start != quote.byte_start
            or span.byte_end >= quote.byte_end
            or len(text.encode()) != span.byte_end - span.byte_start
            or len(body.encode()) != quote.byte_end - quote.byte_start
            or not body.startswith(text) or not token_contained(text, body)
            or _unspoken(text, [removed])):
        return False
    detail = detail_question(request)
    if (not detail or not detail.thing
            or direct_user_tie(text + " ") != frozenset({detail.thing})
            or not clause_words(token_seq(text)[-1])):
        return False
    values = detail_values(removed.statement, detail)
    if (len(values) != 1
            or fact_terms(removed.statement) != fact_terms(text) | fact_terms(values[0])):
        return False
    # A shared subject cannot vouch for another telling of the requested value.
    return (fact_terms(text) < fact_terms(kept.statement)
            and all(not detail_values(words, detail) and not quote_ranges(words, values, detail)
                    for words in (kept.statement, body)))


def _retained_assertion(
    span: QuoteSpanV1, text: str, removed: CandidateRow, rows: Mapping[str, CandidateRow],
    refused_rows: Set[str], request: str,
) -> bool:
    """A clipped source can identify a kept fact or just its bearer."""
    terms = fact_terms(text)
    going = fact_terms(removed.statement)
    if not (terms & going and going - terms):
        return False
    clauses = clause_pieces(text)
    if len(clauses) != 1 or _unspoken(text, [removed]):
        return False
    for key in refused_rows:
        row = rows[key]
        if key == removed.memory_id or not row.readable or not cites_cut((span,), row.quotes):
            continue
        if terms <= going:
            if (removed.quotes == (span,) and removed.quote_texts == (text,)
                    and shared_bearer(removed, row, request)):
                return True
        elif (terms == fact_terms(row.statement)
                and _order(text, text) == _order(row.statement, row.statement)
                and clauses[0] in _shared_ranges(span, text, row)):
            return True
    return False


def _nameless(row: CandidateRow, quotes: Sequence[str], known: Iterable[str]) -> bool:
    """Whether a memory says one of the known names and its quotes do not."""
    said = [name for name in known if shows(row.statement, name)]
    return bool(said) and not any(shows(text, name) for text in quotes for name in said)


def source_clauses(
    units: Sequence[UnitV1], numbers: Set[int], rows: Mapping[str, CandidateRow],
    *, request: str, selected: Set[str], refused_rows: Set[str], unchecked: set[str],
    read: Callable[[Sequence[QuoteSpanV1]], Sequence[tuple[QuoteSpanV1, str]]],
    asked: Callable[[Sequence[Effect]], frozenset[str]], phrases: Sequence[str] = (),
    agreed_rows: Set[str] = frozenset(), names_asked: bool = False,
    positive: dict[tuple[int, str], list[QuoteSpanV1]] | None = None,
    questions: dict[QuoteSpanV1, Effect] | None = None, choosing: bool = False,
) -> tuple[UnitV1, ...]:
    """A memory vote does not authorize taking a second clause in its source.

    Nor does a split clause keep a memory: one of ``agreed_rows``, which every vote asks for
    whole, goes though no clause of its quotes does. Their words stay readable and are named.
    ``choosing``: the person is there to pick a memory in doubt the same way, by its number.

    With ``names_asked`` the request is for a name, and who bears it stays known: a memory that
    says nothing but the name takes only that out of its quote (`_name_places`).
    """
    active = [u for u in units if u.n in numbers and u.sources and not u.protected and u.now]
    touched = tuple(dict.fromkeys(span for u in active for span in u.sources))
    if not touched:
        return tuple(units)
    # Two proposed changes of a memory may be mutually exclusive choices.
    # Only the actual citations are evidence of separate facts.
    refused = frozenset(q for key in refused_rows for q in rows[key].quotes)
    bounds = [span for row in rows.values() for span in row.quotes]
    texts = dict(read(touched))
    known = {name for row in rows.values() for name in row.names}
    grouped = {u.n for u in active if u.item is not None}
    shown: dict[QuoteSpanV1, Effect] = {} if questions is None else questions
    # The vote on extra words is shared, but a possible change may
    # authorize its own words only under its own number.
    plans: dict[_Choice, list[QuoteSpanV1]] = {}
    own_parts: dict[_Choice, set[QuoteSpanV1]] = {}
    leads: dict[_Choice, dict[QuoteSpanV1, QuoteSpanV1]] = {}
    fields: dict[_Choice, dict[QuoteSpanV1, QuoteSpanV1]] = {}
    for n, span in dict.fromkeys((u.n, s) for u in active for s in u.sources):
        text = texts.get(span, "")
        if not text or len(text.encode()) != span.byte_end - span.byte_start:
            continue
        owners = [u for u in active if u.n == n and span in u.sources]
        if all(u.change == CUT and u.details for u in owners):
            continue
        own = [rows[u.row] for u in owners if u.row in rows]
        # What a memory that goes put right goes along, whatever the voters say of it alone.
        wrong = subtract_spans([span], subtract_spans([span], [
            q for u in owners if u.change == PART_WHOLE and u.row in rows
            for q in rows[u.row].wrong]))
        quoted = any(cites_cut((span,), row.quotes) for row in own)
        joined = any(u.item is None and u.n in grouped for u in owners)
        # The person may choose the very sentence already read and
        # repeated whole in this request. There is no extra wording.
        if not joined and request.count(text) > 1 and all(
            u.item is None and u.now == text for u in owners
        ):
            continue
        if names_asked and quoted and not joined and (
                places := _name_places(span, text, own, known)):
            own_parts[n, span], plans[n, span], leads[n, span] = set(places), [*places], {}
            continue
        additional = joined or bool(own and not quoted and any(u.after is None for u in owners))
        clauses, aligned, shared = _clause_ranges(
            text, span, owners, own, rows, refused_rows, additional)
        aligned = [*aligned, *((q.byte_start - span.byte_start, q.byte_end - span.byte_start)
                               for q in wrong)]
        ranges = [(span.byte_start + a, span.byte_start + b) for a, b in clauses]
        gaps = _unspoken(text, own)
        # Choosing a memory rather than just its spelling includes that
        # spelling. Only the person's number can take either option.
        spellings = [part for u in active if leaves_statement(u)
                     and any(o.row == u.row and o.after is None for o in owners)
                     for part in u.sources]
        pieces = _clauses(span, text, [*bounds, *spellings], [*aligned, *shared, *gaps])
        # A refused citation inside the same wording contests its division.
        # Read the pieces themselves before deciding either side.
        spoken: set[QuoteSpanV1] = set()
        partial: set[QuoteSpanV1] = set()
        if not additional and not any(part in refused for part, _ in pieces):
            spoken, partial, pieces = _spoken_pieces(
                span, text, pieces, aligned, shared, ranges, own, spellings, fact_terms(request))
        spoken.update(part for part, _ in pieces if not subtract_spans([part], wrong))
        if not additional and not gaps and not shared and len(pieces) <= 1:
            continue
        if quoted and not joined and not shared and all(
            row.memory_id in selected and text == row.statement
            for row in own
        ):
            continue
        heading = _heading(text, request, own, clauses, phrases)
        if heading:
            pieces = [(p, t) for p, t in pieces if p.byte_end > span.byte_start + heading]
        if not pieces:
            continue
        # The value of a whole field is intelligible beside its label. A citation of
        # either part by a retained memory still needs a separate vote.
        raw = text.encode()
        for i in reversed(range(1, len(pieces))):
            (label, name), (value, body) = pieces[i - 1:i + 1]
            gap = raw[label.byte_end - span.byte_start:value.byte_start - span.byte_start].decode()
            link = assignment_link(name, gap)
            if not (link or leaves_assignment(gap)) or not any(
                    u.item and u.after is None and u.now and assigns_only(u.now, body)
                    for u in owners):
                continue
            if (link and label not in spoken and value not in spoken
                    and not any(q.evidence_id == span.evidence_id and q.byte_start < value.byte_end
                                and label.byte_start < q.byte_end for q in refused)):
                pair = label.model_copy(update={"byte_end": value.byte_end})
                pieces[i - 1:i + 1] = [(pair, name + gap + body)]
            else:
                fields.setdefault((n, span), {})[label] = value
        own_parts[n, span] = spoken
        plans[n, span] = [p for p, _ in pieces]
        leads[n, span] = dict(_continued(pieces, ranges, partial))
        for part, body in pieces:
            if part not in shown and part not in spoken and part not in leads[n, span]:
                shown[part] = Effect(f"source-{len(shown)}", body)
    if not plans:
        return tuple(units)
    agreed = asked(tuple(shown.values())) if shown else frozenset[str]()

    # When the proposed extra clause is itself a refused memory's
    # complete citation, its two readings disagree on those very bytes.
    contested = tuple(p for (_, span), parts in plans.items() for p in parts if p != span
                      and p in refused and p in shown and shown[p].memory_id in agreed)
    unchecked.update(shown[p].memory_id for p in contested)

    def approved(key: _Choice) -> list[QuoteSpanV1]:
        _, span = key
        parts = plans[key]
        spoken = own_parts[key]
        kept = [p for p in parts if p in spoken or (lead := leads[key].get(p, p)) in spoken
                or lead not in contested and shown[lead].memory_id in agreed]
        # A vote on the label alone cannot settle the assignment it introduces.
        for label, value in fields.get(key, {}).items():
            if label in kept and value not in kept:
                kept.remove(label)
                unchecked.add(shown[leads[key].get(value, value)].memory_id)
        if len(kept) != len(parts):
            return kept
        # Preserve one authorization when it was wholly approved. Splitting
        # it at a comma would change what the writer records for a rebuild.
        raw = texts[span].encode()
        base = span.byte_start
        gaps = [(0, parts[0].byte_start - base), (parts[-1].byte_end - base, len(raw))]
        gaps.extend((left.byte_end - base, right.byte_start - base)
                    for left, right in zip(parts, parts[1:], strict=False))
        return [span] if all(clause_separator(raw[a:b].decode()) for a, b in gaps) else kept

    allowed = {key: approved(key) for key in plans}

    def closed(unit: UnitV1) -> UnitV1:
        if unit not in active or not any((unit.n, s) in plans for s in unit.sources):
            return unit
        if positive is not None:
            # Only reviewed clauses carry proof. The fallback below for an
            # untouched footprint must never certify its leftover gaps.
            positive.setdefault((unit.n, unit.row), []).extend(
                p for s in unit.sources for p in allowed.get((unit.n, s), ()))
        parts = tuple(dict.fromkeys(
            p for s in unit.sources for p in allowed.get((unit.n, s), [s])))
        if parts == unit.sources:
            return unit
        whole = unit.item is not None and unit.after is None
        disputed = whole and any(
            p in contested for s in unit.sources for p in plans.get((unit.n, s), ()))
        agreed_on = unit.row in agreed_rows
        if not parts and whole and (agreed_on or choosing and not disputed):
            clauses = [shown[p].memory_id for s in unit.sources
                       for p in plans.get((unit.n, s), ()) if p in shown]
            # A unanimous refusal of every piece of a distinct, retained
            # assertion leaves nothing to mask, and neither does one of words that
            # do not say the name asked for. Keep actual ballot gaps.
            if unchecked.isdisjoint(clauses) and not (unit.row in rows and (
                    names_asked and _nameless(
                        rows[unit.row], [texts[s] for s in unit.sources], known)
                    or all(all(p in shown for p in plans[unit.n, s])
                           and _retained_assertion(
                               s, texts[s], rows[unit.row], rows, refused_rows, request)
                           for s in unit.sources))):
                unchecked.update(clauses)
            return unit.model_copy(update={
                "sources": (), "exact_sources": True,
                "choosable": unit.choosable or not agreed_on})
        if not parts and not disputed:
            return unit.model_copy(update={"protected": True})
        return unit.model_copy(update={"sources": parts, "exact_sources": True})

    return tuple(closed(u) for u in units)
