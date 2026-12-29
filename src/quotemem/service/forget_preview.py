"""The list of a forget a person confirms exactly as it was shown.

A selection by ID, a group and a long statement series show whole rows before anything is
written, so no vote is taken: the confirmation is the person's answer. One stored request
record holds the rows as they were shown and the source bytes the preview named, and every
forget of the confirmation is admitted under a list that record makes (``core.forget_consent``).
A route names a subset of its rows; it can never add one.

Rows are numbered one by one, so a row an earlier member took does not hold back the others,
and a restart after some members reads the same record.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched, chain
from typing import TYPE_CHECKING, Final

from quotemem.core.early_check import letter_scripts
from quotemem.core.ended_parts import (
    _HAN_OLD_VALUE,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.entities import USER
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import TopicSearchV1
from quotemem.core.forget_consent import (
    MAX_CONSENT_ITEMS,
    PART_REWORD,
    PART_WHOLE,
    ConsentV1,
    ItemRef,
)
from quotemem.core.forget_detail import (
    _FIRST_PERSON,  # pyright: ignore[reportPrivateUsage]
    _MEMORY,  # pyright: ignore[reportPrivateUsage]
    _ZH_CLAIMS,  # pyright: ignore[reportPrivateUsage]
    thing_noun,
)
from quotemem.core.forget_left import (
    _BARE_FACT,  # pyright: ignore[reportPrivateUsage]
    _MODIFIERS,  # pyright: ignore[reportPrivateUsage]
    _PLACE_BEFORE,  # pyright: ignore[reportPrivateUsage]
    _WHEN,  # pyright: ignore[reportPrivateUsage]
    user_verb,
    verb_stem,
)
from quotemem.core.forget_match import (
    TIES,
    direct_user_tie,
    negated,
    subject_description,
    tied_name,
    ties,
)
from quotemem.core.forget_reword import (
    _HAN_LIGHT,  # pyright: ignore[reportPrivateUsage]
    LIST_JOINS,
    _field_prefixes,  # pyright: ignore[reportPrivateUsage]
    field_assignment,
)
from quotemem.core.judge_structure import (
    _ATTRIBUTE_NAME,  # pyright: ignore[reportPrivateUsage]
    _CALENDAR,  # pyright: ignore[reportPrivateUsage]
    _COPULAS,  # pyright: ignore[reportPrivateUsage]
    _PLACE_PREPOSITIONS,  # pyright: ignore[reportPrivateUsage]
    _PREPOSITIONS,  # pyright: ignore[reportPrivateUsage]
    _SINGLE_ATTRIBUTE,  # pyright: ignore[reportPrivateUsage]
    ended_parts,
)
from quotemem.core.placement import place
from quotemem.core.privacy import clause_pieces, clause_separator, clause_words
from quotemem.core.recall import SUMMARY_ONLY_ORIGINS
from quotemem.core.recall_agent import request_sentences, states_change
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_USER
from quotemem.core.statement import own_token, statement_digest, token_seq, token_spans
from quotemem.forget.account import NOTHING, Account, View, carried, close
from quotemem.forget.footprint import (
    Settled,
    Support,
    intact_support,
    passages,
    shared_citations,
)
from quotemem.forget.guard import bound_spans, same_statement
from quotemem.forget.request_record import (
    DONE,
    FAILED,
    KEPT,
    NOTHING_OPEN,
    READ,
    SENTENCE_ONLY,
    ForgetRequestV1,
    LeftOpen,
    ParsedRequest,
    QuestionV1,
    SaidV1,
    SupportedV1,
    UnitV1,
    Unread,
    searched,
)
from quotemem.forget.units import subtract_spans
from quotemem.ingestion.forget_requests import points_back
from quotemem.service.forget_evidence import original_evidence, quote_texts
from quotemem.store.candidate_rows import corrected_words
from quotemem.store.forget_admission import (
    _HAN_GENERIC,  # pyright: ignore[reportPrivateUsage]
    _HAN_PLACE,  # pyright: ignore[reportPrivateUsage]
    _HAN_TIME,  # pyright: ignore[reportPrivateUsage]
    after_action,
    value_terms,
)
from quotemem.store.forget_guard import accepted_group
from quotemem.store.forget_request import (
    ForgetRequests,
    drawn,
    own_words,
    request_id,
    still_shown,
)

if TYPE_CHECKING:
    from quotemem.core.controls import ForgetSeriesV1
    from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
    from quotemem.core.forget_receipts import StayV1
    from quotemem.core.query import ScopeV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.store.forget_run import ForgetOwner
    from quotemem.store.writer import Writer

_REF_PURPOSE: Final = "forget-preview"
PAGE_ROWS: Final = MAX_CONSENT_ITEMS // 2
"""The most rows one record shows; a longer selection has several records."""


ACCEPTED_MS: Final = 30 * 24 * 60 * 60 * 1000
"""How long a confirmed list holds while its forgets have not ended."""


def within_sources(
    spans: Sequence[QuoteSpanV1], bounds: Iterable[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """Intersect proposals with their proven ranges, preserving gaps at absolute offsets."""
    return subtract_spans(spans, subtract_spans(spans, bounds))


def row_sources(
    writer: Writer, statement: str, quotes: Sequence[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """The assertion's positive intervals, at the coordinates of the stored messages."""
    return tuple(span for quote, text in zip(quotes, quote_texts(writer, quotes), strict=True)
                 for span in bound_spans(statement, text, quote))


def _beside_role(
    statement: str, quote: QuoteSpanV1, text: str, kept: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """Bind a speaker's own clause beside another role, even across scripts.

    A denial on the retained name belongs to its own clause. For a translated
    predicate only a literal object with a matching place marker may leave.
    """
    subject = _MEMORY.match(statement)
    speaker = _FIRST_PERSON.match(text)
    if (not subject or not speaker or len(kept) != 1 or not (pair := tied_name(kept[0]))
            or not user_verb(statement) or ties(statement) or negated(statement)
            or len(request_sentences(text)) != 1):
        return ()
    role, name = pair
    if (not name or text.count(name) != 1 or name in statement or len(ties(role)) != 1
            or ties(text) != ties(role)):
        return ()
    value = "".join(t for t in token_seq(statement) if own_token(t))
    words = token_seq(statement[subject.end():].rstrip(".").removesuffix(value))
    raw = text.encode()
    matches: list[tuple[int, int]] = []
    for start, stop in clause_pieces(text):
        claim = raw[start:stop].decode()
        if _FIRST_PERSON.match(claim) and not negated(claim) and not ties(claim) and (
                not clause_words(kept[0]) & clause_words(claim)
                and same_statement(statement, claim)):
            matches.append((start, stop))
            continue
        if (len(value) < 2 or len(words) != 2 or words[1] not in _PLACE_PREPOSITIONS
                or not statement.rstrip(".").endswith(value)
                or statement.count(value) != 1 or text.count(value) != 1
                or not claim.endswith(value) or negated(claim) or value in kept[0]):
            continue
        # The subject is either the speaker alone, or the speaker joined
        # directly to the independently retained, named relation.
        prefix = text[speaker.end():text.index(value)]
        if name in prefix:
            owner, _, prefix = prefix.partition(name)
            if (not owner or owner[0] not in LIST_JOINS
                    or direct_user_tie(owner[1:]) != ties(role)):
                continue
        if re.fullmatch(_PLACE_BEFORE, prefix) and _HAN_GENERIC.match(prefix):
            matches.append((stop - len(value.encode()), stop))
    if len(matches) != 1:
        return ()
    low, high = matches[0]
    return (quote.model_copy(update={"byte_start": quote.byte_start + low,
                                     "byte_end": quote.byte_start + high}),)


def _beside_naming(
    statement: str, quote: QuoteSpanV1, text: str, kept: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """A separate, explicit naming clause protects its own words in a shared quote."""
    pieces = clause_pieces(text)
    if len(pieces) != 2 or len(kept) != 1 or not user_verb(statement) or negated(text):
        return ()
    (start, stop), (low, high) = pieces
    raw = text.encode()
    claim, other = raw[start:stop].decode(), raw[low:high].decode()
    keeper, = kept
    role = ties(keeper)
    if (not _FIRST_PERSON.match(claim) or negated(statement) or negated(keeper)
            or len(role) != 1 or ties(other) != role or ties(claim)
            or clause_words(keeper) & clause_words(claim)):
        return ()
    if not any(direct_user_tie(other[:i]) == role and keeper.rstrip(".").endswith(
            other[i:].rstrip(".")) for _, i, _ in token_spans(other, original=True)):
        return ()
    if not same_statement(statement, claim):
        # A translated address can retain its original spelling. Only that
        # value is attested, never the verb or the rest of the citation.
        value = "".join(token for token in token_seq(statement) if own_token(token))
        if (len(value) < 2 or statement.count(value) != 1 or text.count(value) != 1
                or not claim.endswith(value)):
            return ()
        start = stop - len(value.encode())
    return (quote.model_copy(update={"byte_start": quote.byte_start + start,
                                     "byte_end": quote.byte_start + stop}),)


def _shared_selection(
    statement: str, quote: QuoteSpanV1, text: str, kept: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """Disentangle a single clause cited verbatim by the selected and retained heads.

    Every survivor must have words of its own there. Require all selected terms and
    use only its exclusive runs, keeping gaps that neither statement accounts for.
    """
    size = quote.byte_end - quote.byte_start
    if size != len(text.encode()):
        return ()
    if own := _beside_role(statement, quote, text, kept):
        return own
    if len(clause_pieces(text)) != 1:
        return _beside_naming(statement, quote, text, kept)
    placed = place(text, statement, [(other, [(0, size)]) for other in kept])
    if placed.missing or not all(
            place(text, other, [(statement, [(0, size)])]).own for other in kept):
        return ()
    return tuple(quote.model_copy(update={
        "byte_start": quote.byte_start + start, "byte_end": quote.byte_start + end,
    }) for start, end in placed.own)


def _pair(text: str) -> tuple[str, str, str] | None:
    """Two full clauses with their original connective, and no uncounted prefix or suffix."""
    pieces = clause_pieces(text)
    raw = text.encode()
    if len(pieces) != 2 or pieces[0][0] or pieces[1][1] != len(raw):
        return None
    end, start = pieces[0][1], pieces[1][0]
    join = raw[end:start].decode()
    if not clause_separator(join):
        return None
    return raw[:end].decode(), join, raw[start:].decode()


def voted_clause(
    statement: str, text: str, span: QuoteSpanV1,
) -> tuple[QuoteSpanV1, ...]:
    """Isolate the sole first-person echo in a voted compound sentence."""
    parts = clause_pieces(text)
    if (len(parts) != 2 or len(request_sentences(text)) != 1 or not _MEMORY.match(statement)
            or not _FIRST_PERSON.match(text) or negated(text) or negated(statement)):
        return ()
    (start, stop), (low, high) = parts
    first = text.encode()[start:stop].decode()
    rest = text.encode()[low:high].decode()
    asked, spoken = clause_words(statement), clause_words(first)
    common = asked & spoken
    # A paraphrase vote cannot account for an extra place, time, amount
    # or bearer. Only one predicate with the same subject and verb can fit.
    added = set(token_seq(first)).difference(token_seq(statement))
    if (start or not user_verb(statement) or user_verb(statement) != user_verb(first)
            or ties(statement) != ties(first) or len(common) < 2
            or len(asked - common) > 1 or len(spoken - common) > 2
            or added & (_WHEN | _PLACE_PREPOSITIONS | _MODIFIERS)
            or any(not w.isalpha() for w in added)
            or not clause_words(rest) or clause_words(rest) & asked):
        return ()
    return (span.model_copy(update={"byte_end": span.byte_start + stop}),)


def _parallel_predicate(first: str, second: str) -> str | None:
    """One repeated predicate, affirmative then negated, with two distinct complements."""
    left, right = token_seq(first), token_seq(second)
    common = set(left).intersection(right)
    if len(common) != 1 or negated(first):
        return None
    word, = common
    if (left.count(word) != 1 or right.count(word) != 1 or not word.isalpha()
            or word in (left[-1], right[-1]) or not negated(second.partition(word)[0])):
        return None
    return word


def _paired_source(writer: Writer, head: MemorySnapshotV2, text: str) -> bool:
    """Keep the subject of a coordinated assertion through both predicates."""
    claim, said = _pair(head.statement), _pair(text)
    if not claim or not said or not (speaker := _MEMORY.match(claim[0])):
        return False
    if not (person := _FIRST_PERSON.match(said[0])) or not (verb := user_verb(claim[0])):
        return False
    other = speaker[0] + " " + claim[2]
    if same_statement(claim[0], said[0]) and claim[1] == said[1]:
        latter = said[2] if _FIRST_PERSON.match(said[2]) else person[0] + " " + said[2]
        return same_statement(other, latter)
    # An attested translation of a pair must exhibit the same opposition on
    # the same single predicate, with no unmatched extra clause on either side.
    left = _parallel_predicate(claim[0], claim[2])
    right = _parallel_predicate(said[0], said[2])
    return bool(left and right and after_action(right)
                and user_verb(other) == verb == verb_stem(left)
                and not ties(text) and not ties(head.statement)
                and said[0].isalpha() and said[2].isalpha()
                and all(own_token(w) for w in token_seq(text))
                and letter_scripts(text).keys().isdisjoint(letter_scripts(head.statement))
                and len(_FIRST_PERSON.findall(text)) == 1 and accepted_group(writer, head))


def translated_echo(
    writer: Writer, head: MemorySnapshotV2, span: QuoteSpanV1, text: str, *,
    voted: bool, replaced: Callable[[str], bool],
) -> tuple[QuoteSpanV1, ...]:
    """Bind a translated selection via a repeated predicate in the original script.

    The same-turn reply needs its own positive vote. A later retirement must
    name the selected value explicitly. Neither yields any neighbouring words.
    """
    if (head.anchors != (USER,) or len(head.quote_spans) != 1
            or not letter_scripts(text).keys().isdisjoint(letter_scripts(head.statement))
            or len(text.encode()) != span.byte_end - span.byte_start):
        return ()
    quote, = head.quote_spans
    if quote.evidence_id == span.evidence_id:
        return ()
    with writer.write_scope():
        source = original_evidence(writer, quote.evidence_id)
        echo = original_evidence(writer, span.evidence_id)
    if source is None or echo is None:
        return ()
    reply = (voted and echo["role"] == MESSAGE_ROLE_ASSISTANT
             and echo["session_id"] == source["session_id"]
             and echo["request_id"] == source["request_id"])
    if not reply and echo["role"] != MESSAGE_ROLE_USER:
        return ()
    said, = quote_texts(writer, [quote])
    parts = clause_pieces(said)
    if (not parts or parts[0][0] or len(request_sentences(said)) != 1
            or len(said.encode()) != quote.byte_end - quote.byte_start
            or not _FIRST_PERSON.match(said) or negated(said) or negated(head.statement)
            or ties(said) or ties(head.statement) or not _MEMORY.match(head.statement)):
        return ()
    first = said.encode()[:parts[0][1]].decode()
    if not first.isalpha() or not all(own_token(c) for c in first):
        return ()
    # Require a single action with an object repeated verbatim. A common
    # location or time alone cannot identify a translated statement.
    starts = [i for i, c in enumerate(first) if after_action(c)]
    if len(starts) != 1:
        return ()
    value = first[starts[0]:]
    if (len(value) < 3 or text.count(value) != 1 or said.count(value) != 1
            or not value_terms(value) or not value_terms(value) <= value_terms(first)):
        return ()
    if reply:
        clauses = [text.encode()[a:b].decode() for a, b in clause_pieces(text)]
        if not any(c.endswith(value) and not negated(c) and not ties(c)
                   and value_terms(c) == value_terms(value) for c in clauses):
            return ()
    elif len(parts) != 1 or not replaced(first):
        return ()
    if not accepted_group(writer, head):
        return ()
    found: list[QuoteSpanV1] = []
    for original, words in ((quote, said), (span, text)):
        begin = original.byte_start + len(words[:words.index(value)].encode())
        found.append(original.model_copy(update={
            "byte_start": begin, "byte_end": begin + len(value.encode())}))
    return tuple(found)


def _fronted_correction(writer: Writer, head: MemorySnapshotV2, text: str) -> bool:
    """Bind a corrected value when the original puts its calendar phrase first."""
    if not _MEMORY.match(head.statement) or not user_verb(head.statement):
        return False
    claim, words = token_seq(head.statement), token_seq(text)
    if (len(claim) != 7 or len(words) < 5 or claim[-1] not in _CALENDAR
            or claim[-2] not in _PREPOSITIONS or claim[3] not in _PLACE_PREPOSITIONS
            or words[:2] != claim[-2:] or not points_back(words[2])
            or words[3] not in _COPULAS or not set(words[4:-1]) <= _MODIFIERS
            or words[-1] != claim[4] or words.count(words[-1]) != 1
            or len(clause_pieces(text)) != 1 or not all(w.isalpha() for w in words)):
        return False
    return accepted_group(writer, head, update=True)


def _speaker_prefix(
    statement: str, quote: QuoteSpanV1, text: str,
) -> tuple[QuoteSpanV1, ...]:
    """Bind a first-person predicate exactly, stopping before a trailing adjunct."""
    subject, speaker = _MEMORY.match(statement), _FIRST_PERSON.match(text)
    if not subject or not speaker or len(text.encode()) != quote.byte_end - quote.byte_start:
        return ()
    prefix = speaker[0] + statement[subject.end():].rstrip(".")
    if (not text.startswith(prefix + " ") or not _BARE_FACT.fullmatch(prefix)
            or negated(text) or len(clause_pieces(text)) != 1):
        return ()
    rest = token_seq(text[len(prefix):])
    if len(rest) < 2 or rest[0] not in _PREPOSITIONS:
        return ()
    return (quote.model_copy(update={"byte_end": quote.byte_start + len(prefix.encode())}),)


def _short_complement(value: str) -> bool:
    """A short Han name or object. Longer runs can carry another unmarked clause."""
    return (2 <= len(value) <= 3 and not _HAN_LIGHT.search(value)
            and not _HAN_GENERIC.search(value) and not _HAN_TIME.search(value)
            and not states_change(value) and not any(map(after_action, value)))


def _translated_place(head: MemorySnapshotV2, text: str) -> bool:
    """A single translated location claim with matching time and action structure."""
    claim = head.statement
    speaker = _FIRST_PERSON.match(text)
    subject = _MEMORY.match(claim)
    if (not speaker or not subject or len(_FIRST_PERSON.findall(text)) != 1
            or negated(text) or ties(text) or ties(claim) or not text.isalpha()
            or not all(own_token(c) for c in text) or not user_verb(claim)):
        return False
    phrase = claim[subject.end():].strip().rstrip(".")
    predicate = text[speaker.end():]
    # A past assertion can put its place before the action in the citation
    # and after the object in the stored statement. Both must say it ended.
    if ended_parts(claim):
        places = list(_HAN_PLACE.finditer(predicate))
        if len(places) != 1:
            return False
        prior = predicate[:places[0].start()]
        mark = _HAN_OLD_VALUE.fullmatch(prior)
        action = predicate[places[0].end():]
        words = phrase.split()
        city = places[0].group()[1:]
        return (mark is not None and mark["mark"] == prior and _short_complement(city)
                and _short_complement(action[1:]) and after_action(action[0])
                and len(clause_pieces(claim)) == 1
                and len(words) > 2 and words[-2] in _PLACE_PREPOSITIONS
                and words[-1].casefold() in head.keywords)
    # A city and its subdivision may appear in reverse order. Require the
    # same reviewed source label at the beginning of its only complement.
    if when := _HAN_TIME.match(predicate):
        if not states_change(when[0]):
            return False
        predicate = predicate[when.end():]
    lead = re.match(_PLACE_BEFORE, predicate)
    if not lead or not _HAN_GENERIC.match(lead[0]):
        return False
    place = predicate[lead.end():]
    first, _, last = phrase.partition(", ")
    return bool(_SINGLE_ATTRIBUTE.fullmatch(first) and re.fullmatch(_ATTRIBUTE_NAME, last)
                and first.split()[1] in _PLACE_PREPOSITIONS
                and any(_short_complement(key) and place.startswith(key) and place.count(key) == 1
                        and _short_complement(place[len(key):]) for key in head.keywords))


def _selected_assertion(
    writer: Writer, head: MemorySnapshotV2, quote: QuoteSpanV1, text: str,
) -> bool:
    """Check a whole selected assertion when its surface words alone did not align."""
    statement = head.statement
    if (head.anchors != (USER,) or head.support_groups != [[0]] or len(head.quote_spans) != 1
            or len(text.encode()) != quote.byte_end - quote.byte_start):
        return False
    # A speaker label preceding a verbatim report adds no unselected bytes.
    label, separator, report = statement.partition(": ")
    speaker = _MEMORY.match(label)
    if (speaker and separator and label[speaker.end():].strip().isalpha()
            and report == text and _FIRST_PERSON.match(text)):
        with writer.write_scope():
            row = original_evidence(writer, quote.evidence_id)
        return bool(row and row["role"] == MESSAGE_ROLE_USER and not row["withheld_spans"]
                    and row["byte_start"] == quote.byte_start and row["text"] == text)
    if len(request_sentences(text)) != 1 or negated(text) != negated(statement):
        return False
    if _paired_source(writer, head, text) or _fronted_correction(writer, head, text):
        return True
    if (not letter_scripts(text).keys().isdisjoint(letter_scripts(statement))
            or len(clause_pieces(text)) != 1):
        return False
    if _translated_place(head, text):
        if accepted_group(writer, head):
            return True
        # An earlier forget can erase a review that also saw the other fact.
        # Only a directly named place in a complete, still readable user
        # assertion can then stand alone. Never override a surviving review.
        if (not head.verdict_ref or ended_parts(statement)
                or head.statement_digest != statement_digest(statement)):
            return False
        with writer.write_scope():
            if writer.get_row("artifact", head.verdict_ref) is not None:
                return False
            row = original_evidence(writer, quote.evidence_id)
        return bool(row and row["role"] == MESSAGE_ROLE_USER and not row["withheld_spans"]
                    and row["byte_start"] == quote.byte_start
                    and re.fullmatch(re.escape(text) + r"[.。]?", row["text"]))
    if not states_change(text) or not states_change(statement):
        return False
    for side in (statement, text):
        if not any(len(key) > 1 and side.casefold().count(key.casefold()) == 1
                   for key in head.keywords):
            return False
    return accepted_group(writer, head, update=True)


def _separate_predicate(
    writer: Writer, head: MemorySnapshotV2, quote: QuoteSpanV1, text: str,
    kept: dict[QuoteSpanV1, list[str]],
) -> bool:
    """Bind a translated predicate to a separately quoted, independently kept name.

    Both quotes must specify exactly the role in the selected head. The first
    citation supplies only its name and is never part of this approval.
    """
    if (len(head.quote_spans) != 2 or USER not in head.anchors
            or len(text.encode()) != quote.byte_end - quote.byte_start
            or len(clause_pieces(text)) != 1 or len(request_sentences(text)) != 1
            or negated(head.statement) or negated(text) or states_change(text)):
        return False
    first, second = head.quote_spans
    other = first if second == quote else second
    if other.evidence_id == quote.evidence_id:
        return False
    names = [tied_name(s) for span, group in kept.items()
             if span.evidence_id == other.evidence_id and span.byte_start == other.byte_start
             and span.byte_end <= other.byte_end for s in group]
    if len(names) != 1 or not names[0]:
        return False
    role, name = names[0]
    identity, = quote_texts(writer, [other])
    link = ties(role)
    if (len(link) != 1 or subject_description(head.statement, name) != role
            or head.statement.count(name) != 1 or identity.count(name) != 1 or name in text
            or token_seq(identity.partition(name)[2]) or len(_FIRST_PERSON.findall(text)) != 1
            or direct_user_tie(identity.partition(name)[0]) != link
            or not letter_scripts(head.statement.replace(name, "")).keys().isdisjoint(
                letter_scripts(text)) or ties(text) != link):
        return False
    return (any(direct_user_tie(text[:i]) == link for i in range(1, min(len(identity), len(text))))
            and accepted_group(writer, head))


def _named_predicate(
    writer: Writer, head: MemorySnapshotV2, quote: QuoteSpanV1, text: str,
    kept: dict[QuoteSpanV1, list[str]],
) -> tuple[QuoteSpanV1, ...]:
    """Keep the independent subject of a translated selection at its exact byte boundary."""
    if (len(head.quote_spans) != 1 or len(head.naming) != 1 or USER not in head.anchors
            or len(text.encode()) != quote.byte_end - quote.byte_start
            or negated(head.statement) or negated(text) or states_change(text)
            or len(clause_pieces(text)) != 1 or len(request_sentences(text)) != 1):
        return ()
    name = head.naming[0].name
    prefix, found, predicate = text.partition(name)
    role = subject_description(head.statement, name)
    if (not found or not role or not ties(role) or direct_user_tie(prefix) != ties(role)
            or head.statement.count(name) != 1 or name in predicate or not token_seq(predicate)
            or not letter_scripts(head.statement.replace(name, "")).keys().isdisjoint(
                letter_scripts(predicate))):
        return ()
    end = quote.byte_start + len((prefix + name).encode())
    subject = quote.model_copy(update={"byte_end": end})
    if (not any(tied_name(s) == (role, name) for s in kept.get(subject, ()))
            or not accepted_group(writer, head)):
        return ()
    return (quote.model_copy(update={"byte_start": end}),)


def _continued_selection(
    statement: str, quote: QuoteSpanV1, text: str, kept: dict[QuoteSpanV1, list[str]],
) -> tuple[QuoteSpanV1, ...]:
    """Resolve one omitted word only when the retained sentence supplies it exactly."""
    pair = request_sentences(text)
    if len(pair) != 2 or len(text.encode()) != quote.byte_end - quote.byte_start:
        return ()
    (first, end), (start, last) = pair
    prior = quote.model_copy(update={"byte_start": quote.byte_start + len(text[:first].encode()),
                                     "byte_end": quote.byte_start + len(text[:end].encode())})
    if len(keepers := kept.get(prior, [])) != 1 or negated(statement) != negated(text[start:last]):
        return ()
    source = text[first:end]
    for token, left, right in token_spans(source, original=True):
        if not points_back(token):
            continue
        for word, i, j in token_spans(statement, original=True)[2:-2]:
            if (word.isalpha() and not negated(word)
                    and source[:left] + statement[i:j] + source[right:] == keepers[0]
                    and statement[:i].rstrip() + statement[j:] == text[start:last]):
                return (quote.model_copy(update={
                    "byte_start": quote.byte_start + len(text[:start].encode()),
                    "byte_end": quote.byte_start + len(text[:last].encode())}),)
    return ()


def _named_relation(
    statement: str, quote: QuoteSpanV1, text: str,
) -> tuple[QuoteSpanV1, ...]:
    """A literal role immediately before a name belongs to the chosen naming."""
    naming = tied_name(statement)
    if not naming or negated(text) or len(text.encode()) != quote.byte_end - quote.byte_start:
        return ()
    role, name = naming
    phrase = role + " " + name
    if text.count(name) != 1 or phrase not in text:
        return ()
    prefix = text[:text.index(name)]
    if not any(direct_user_tie(prefix[i:]) == ties(role) and ties(role)
               for _, i, _ in token_spans(prefix, original=True)):
        return ()
    start = len(text[:text.index(phrase)].encode())
    stop = start + len(phrase.encode())
    if (start, stop) not in place(text, statement).told:
        return ()
    return (quote.model_copy(update={
        "byte_start": quote.byte_start + start, "byte_end": quote.byte_start + stop}),)


def _remaining_attribute(
    writer: Writer, head: MemorySnapshotV2, quote: QuoteSpanV1, text: str,
    support: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """Identify a role after an earlier forget took its predicate's other complement."""
    subject = _MEMORY.match(head.statement)
    if (not subject or head.anchors != (USER,) or len(head.quote_spans) < 2
            or len(text.encode()) != quote.byte_end - quote.byte_start
            or not any(same_statement(head.statement, other) for other in support
                       if other != text)):
        return ()
    claim = head.statement[subject.end():].strip().rstrip(".")
    copula, _, role = claim.partition(" ")
    if copula not in _COPULAS or not _SINGLE_ATTRIBUTE.fullmatch(claim):
        return ()
    with writer.write_scope():
        row = original_evidence(writer, quote.evidence_id)
    if not row or row["role"] != MESSAGE_ROLE_USER or len(row["withheld_spans"]) != 1:
        return ()
    held, = row["withheld_spans"]
    start, stop = held["byte_start"], held["byte_end"]
    if not quote.byte_start < start < stop < quote.byte_end:
        return ()
    # Check the original grammar on each side of the old mask. Only the
    # unmasked complement may enter this selection, at its original offset.
    raw, base = row["text"].encode(), row["byte_start"]
    prefix = raw[quote.byte_start - base:start - base].decode().strip()
    prior = raw[start - base:stop - base].decode()
    tail = raw[stop - base:quote.byte_end - base].decode()
    link, _, value = tail.strip().rstrip(".").partition(" ")
    if (not _FIRST_PERSON.fullmatch(prefix) or not _SINGLE_ATTRIBUTE.fullmatch(prior)
            or link not in _PREPOSITIONS or value != role or not _SINGLE_ATTRIBUTE.fullmatch(
                prior.partition(" ")[0] + " " + tail.strip().rstrip("."))):
        return ()
    return (quote.model_copy(update={"byte_start": stop + len(tail[:tail.index(link)].encode())}),)


def _sole_words(
    head: MemorySnapshotV2, quote: QuoteSpanV1, text: str, kept: Iterable[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """A sole citation can also tell a fact no memory holds. Bind only the selected words."""
    raw = text.encode()
    if (len(head.quote_spans) != 1 or len(raw) != quote.byte_end - quote.byte_start
            or within_sources([quote], kept) or negated(head.statement) != negated(text)
            or sum(bool(clause_words(words)) for _, words in passages(quote, text)) != 1):
        return ()
    # One personal field with the same subject and one short translated value.
    said = _ZH_CLAIMS[0].fullmatch(text)
    field = field_assignment(head.statement)
    if (said and field and not field[2] and head.anchors == (USER,)
            and thing_noun(field[0]) == thing_noun(said["thing"])
            and _short_complement(said["value"])):
        return (quote,)
    return tuple(quote.model_copy(update={
        "byte_start": quote.byte_start + start, "byte_end": quote.byte_start + end})
        for start, end in place(text, head.statement).own if raw.count(raw[start:end]) == 1)


def _translated_role(
    head: MemorySnapshotV2, quote: QuoteSpanV1, text: str, kept: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """Align only the literal role of the same named subject across scripts."""
    if (len(head.naming) != 1 or len(head.quote_spans) != 1 or negated(text)
            or negated(head.statement) or len(text.encode()) != quote.byte_end - quote.byte_start):
        return ()
    name = head.naming[0].name
    relation = subject_description(head.statement, name)
    if not relation or text.count(name) != 1:
        return ()
    subject, _, _ = text.partition(name)
    link = direct_user_tie(subject)
    if not link or not link <= ties(relation):
        return ()
    prefix = _field_prefixes(subject + name)[1]
    predicate = head.statement.partition(f" {name} ")[2].removesuffix(".")
    verb, _, value = predicate.partition(" ")
    if (verb not in _COPULAS or not _SINGLE_ATTRIBUTE.fullmatch(predicate)
            or not text.startswith(prefix)):
        return ()
    pieces = clause_pieces(text)
    if not pieces or pieces[0][0] or head.statement.count(name) != 1:
        return ()
    end = pieces[0][1]
    role = text.encode()[len(prefix.encode()):end].decode()
    meaning = TIES.get(role)
    if (not meaning or meaning != TIES.get(value.split()[-1])
            or any(meaning & ties(other) for other in kept)):
        return ()
    return (quote.model_copy(update={
        "byte_start": quote.byte_start + len((subject + name).encode()),
        "byte_end": quote.byte_start + end}),)


def selected_sources(
    writer: Writer, owner: ForgetOwner, scope: ScopeV1, selected: Collection[str],
    spans: Sequence[QuoteSpanV1], *, repeats: Sequence[QuoteSpanV1] = (),
    edits: Collection[str] = (), by_item: dict[str, tuple[QuoteSpanV1, ...]] | None = None,
    review: Callable[[Sequence[Support]], tuple[SupportedV1, ...]] | None = None,
) -> Settled:
    """A selection names assertions, so trim the proposed union to their source words.

    Repeats and the exact cuts of checked edits were established separately. A surviving
    citation protects its assertion, or its entire overlap when alignment is uncertain.
    A grouped selection records each head's own contribution in ``by_item``. ``review`` gives
    what readers find of the memories that stay in the words the cut leaves of their citations.
    """
    if not spans:
        return Settled()
    unread: list[QuoteSpanV1] = []
    wrong = {key: corrected_words(writer, scope, key, unread=unread) for key in sorted(selected)}
    # Of what they put right, the plan holds only what their versions quote.
    spans = [*spans, *subtract_spans(chain.from_iterable(wrong.values()), spans)]
    heads = owner.citing_heads(scope, {span.evidence_id for span in spans})
    positive = list(repeats)
    protected: list[QuoteSpanV1] = []
    kept: dict[QuoteSpanV1, list[str]] = {}
    keepers: dict[QuoteSpanV1, list[str]] = {}
    visible: dict[QuoteSpanV1, str] = {}
    shared: list[QuoteSpanV1] = []
    for key, head in heads.items():
        if key in edits:
            protected.extend(subtract_spans(head.quote_spans, repeats))
        elif key not in selected:
            for quote in head.quote_spans:
                kept.setdefault(quote, []).append(head.statement)
                if head.origin not in SUMMARY_ONLY_ORIGINS:
                    keepers.setdefault(quote, []).append(key)
    for key, head in heads.items():
        if key not in selected:
            continue
        quotes = head.quote_spans
        # What the votes found inside its own quotes divides them from a memory that stays.
        shared.extend(within_sources(repeats, quotes))
        own = list(wrong[key])
        support = quote_texts(writer, quotes, intact=visible if keepers else None)
        for quote, text in zip(quotes, support, strict=True):
            aligned = bound_spans(head.statement, text, quote)
            own.extend(aligned)
            if not aligned and kept:
                role = _translated_role(head, quote, text, kept.get(quote, ()))
                if role:
                    shared.extend(role)
                    own.extend(role)
                    continue
            if quote in kept:
                split = _shared_selection(head.statement, quote, text, kept[quote])
                shared.extend(split)
                own.extend(split)
            elif aligned and len(quotes) == 1 and len(aligned) == 1:
                own.extend(_named_relation(head.statement, quote, text))
            elif not aligned and _selected_assertion(writer, head, quote, text):
                own.append(quote)
            elif not aligned and _separate_predicate(writer, head, quote, text, kept):
                own.append(quote)
            elif not aligned:
                if kept:
                    said = (_named_predicate(writer, head, quote, text, kept)
                            or _continued_selection(head.statement, quote, text, kept))
                elif len(quotes) == 1 and head.anchors == (USER,):
                    said = _speaker_prefix(head.statement, quote, text)
                else:
                    said = _remaining_attribute(writer, head, quote, text, support)
                if not said:
                    said = _sole_words(head, quote, text, kept)
                    if said and said != (quote,):
                        unread.append(quote)
                own.extend(said)
        positive.extend(own)
        if by_item is not None:
            by_item[key] = tuple(own)
    selected_spans = subtract_spans(within_sources(spans, positive), protected)
    agreed = within_sources(shared, selected_spans)
    cuts = owner.surviving_sources(scope, selected_spans, set(selected), set(edits),
                                   shared=agreed, supported=None)
    if review is not None and cuts.pending:
        found = review(cuts.pending)
        cuts = replace(owner.surviving_sources(
            scope, selected_spans, set(selected), set(edits), shared=agreed,
            supported=found), supported=found)
    if by_item is not None:
        for key in selected:
            by_item[key] = within_sources(by_item.get(key, ()), cuts.withheld)
    if keepers:
        intact = (quote for key, head in heads.items() if key in selected
                  for quote in intact_support(head.quote_spans, head.support_groups,
                                              cuts.withheld, visible=visible))
        stays = dict.fromkeys((*cuts.stays, *shared_citations(intact, visible, keepers)))
        cuts = replace(cuts, stays=tuple(stays))
    return replace(cuts, unread=(*cuts.unread, *unread)) if unread else cuts


@dataclass(frozen=True, slots=True)
class ShownRow:
    """One memory of a preview at the revision it showed: it goes, or it reads ``after``."""

    memory_id: str
    revision_id: str
    statement: str = field(repr=False)
    after: str | None = field(default=None, repr=False)
    sources: tuple[QuoteSpanV1, ...] = ()

    def unit(self, n: int, *, exact: bool = False) -> UnitV1:
        return UnitV1(
            n=n, change=PART_WHOLE if self.after is None else PART_REWORD,
            exact_sources=exact, sources=self.sources,
            item=ItemRef(
                memory_id=self.memory_id, revision_id=self.revision_id,
                part=PART_WHOLE if self.after is None else PART_REWORD,
                after_digest=None if self.after is None else statement_digest(self.after)),
            now=self.statement, after=self.after, statement_digest=statement_digest(self.statement))


def _all_needed(record: ForgetRequestV1, view: View) -> bool:
    """Whether a confirmed list took nothing because memories that stay need all its words."""
    numbers = () if record.answer is None else record.answer.numbers
    chosen = [unit for unit in record.units if unit.n in numbers]
    stays = [] if record.changed is None else [stay.span for stay in record.changed.stays]
    return bool(chosen) and all(unit.item is None and not any(
        token_seq(text) for _, text in view.said(subtract_spans(unit.sources, stays)))
        for unit in chosen)


class Previews:
    """The records of the previews of one workspace."""

    def __init__(self, writer: Writer, clock: Callable[[], int]) -> None:
        self._writer, self._clock = writer, clock
        self._records = ForgetRequests(writer, clock)

    def show(
        self, scope: ScopeV1, grant: PrincipalGrant, *, key: str, rows: Sequence[ShownRow],
        sources: Sequence[QuoteSpanV1], expires: int, tells: Iterable[ItemRef] = (),
        exact: bool = False, unseen: Sequence[QuoteSpanV1] = (),
        stays: Sequence[StayV1] = (), supported: Sequence[SupportedV1] = (),
        search: TopicSearchV1 | None = None,
    ) -> str:
        """Record what one preview shows; the record's id.

        ``key`` names the selection: it stands for both the conversation and the turn of the
        record, so a preview never ends a question that waits in a chat, and preparing the
        same selection again finds the same record. ``tells`` are the memories that stay and
        still tell what goes; the answer names them. ``unseen`` are places nobody could read,
        ``stays`` the words the selection tells and a memory that stays needs, ``supported``
        what readers found of the memories that stay, and ``search`` how far its readers got.

        Raises:
            QuoteMemError: ``budget_exceeded`` for more rows than one list can name.
        """
        if len(rows) >= MAX_CONSENT_ITEMS:
            raise QuoteMemError("budget_exceeded", "Select fewer memories at once")
        units = [row.unit(n, exact=exact) for n, row in enumerate(rows, 1)]
        if sources:
            # The bytes belong to the selection and to no single row: they stay on the list
            # when the row that quoted them has gone.
            units.append(UnitV1(
                n=len(units) + 1, item=None, change=SENTENCE_ONLY,
                statement_digest=statement_digest(key), exact_sources=True,
                sources=tuple(dict.fromkeys(sources))))
        record = self._records.open_request(
            scope, SaidV1(route="console", role="direct"), "", ParsedRequest(),
            principal=grant.principal_id, session=key, turn=key)
        found = self._records.load(scope, record)
        if found is not None and found.state != READ:
            return record
        self._records.close_units(scope, record, units, tuple(tells), LeftOpen(
            stays=tuple(stays)), unseen=unseen, topic=searched(None, search))
        if supported:
            self._records.keep_supported(scope, record, supported)
        self._records.ask(scope, record, QuestionV1(
            ref=self._writer.bind_content(_REF_PURPOSE, [scope.scope_id, key]), turn=key,
            shown=(tuple(unit.n for unit in units),), asked_at=self._clock(),
            expires_at=expires, waits_in_chat=False, preview=True))
        return record

    def pages(
        self, scope: ScopeV1, grant: PrincipalGrant, *, key: str, rows: Sequence[ShownRow],
        expires: int,
    ) -> list[str]:
        """`show` for a selection of any length: one record per ``PAGE_ROWS`` rows, in order."""
        return [self.show(scope, grant, key=f"{key}:{n}", rows=page, sources=(),
                          expires=expires, exact=True)
                for n, page in enumerate(batched(rows, PAGE_ROWS))]

    def accept(self, scope: ScopeV1, record: str, turn: str, *,
               series: tuple[str, ForgetSeriesV1] | None = None) -> None:
        """The person confirmed what the record showed; the same again for a resend.

        A long selection runs for hours and goes on after a restart: its list holds until the
        route ends the record.
        """
        found = self._records.load(scope, record)
        if found is not None and found.live and found.question is not None and (
                not found.question.preview and found.answer is not None
                and found.answer.numbers):
            return  # The person picked the line itself: that answer is the confirmation.
        self._records.confirm(scope, record, turn, until=self._clock() + ACCEPTED_MS,
                              series=series)

    def confirmed(self, scope: ScopeV1, record: str | None, *, key: str) -> str:
        """The list a person confirmed earlier: ``record``, else the one `show` made for the
        selection ``key``; "" where none was confirmed."""
        record = record or str(request_id(self._writer, scope, key, key, ParsedRequest()))
        found = self._records.load(scope, record)
        return "" if found is None or found.answer is None else record

    def consent(self, scope: ScopeV1, record: str,
                memory_ids: Collection[str] | None = None) -> ConsentV1:
        """The list of the confirmed rows (``memory_ids``, else all of them) that the store
        still holds as they were shown, with the bytes the preview named.

        A row that went or changed since is left out: it holds back no other row, and a
        forget that needs it is refused by the admission.

        Raises:
            QuoteMemError: ``operation_conflict`` when the preview was not confirmed or has
                ended; ``consent_exceeded`` for a memory it did not show.
        """
        found = self._records.load(scope, record)
        if found is None:
            raise QuoteMemError("operation_conflict", "Prepare the selection again")
        # A record of votes holds more rows than the line the person confirmed.
        chosen = {unit.n for unit in found.units} if found.answer is None else set(
            found.answer.numbers)
        rows = {unit.item.memory_id: unit for unit in found.units
                if unit.item is not None and unit.n in chosen}
        if memory_ids is not None and not set(memory_ids) <= rows.keys():
            raise QuoteMemError("consent_exceeded", "The preview did not show this memory")
        keys = sorted(rows)
        items = {key: item for key, item in zip(
            keys, self._writer.get_rows("item", keys), strict=True) if item is not None}
        heads = self._writer.get_rows(
            "revision", [str(item["current_revision_id"]) for item in items.values()])
        shown = {key for key, head in zip(items, heads, strict=True) if head is not None
                 and still_shown(self._writer, rows[key], head)}
        # Rows shown as one line go together: when one of them went or changed, the number
        # is spent, and what is left of it stays.
        spent = {unit.n for key, unit in rows.items() if key not in shown}
        wanted = rows if memory_ids is None else set(memory_ids)
        return self._records.consent(scope, record, list(dict.fromkeys([
            *(rows[key].n for key in keys if key in wanted and rows[key].n not in spent),
            *(unit.n for unit in found.units if unit.item is None
              and unit.n in chosen and unit.n not in spent)])))

    def drawn(self, scope: ScopeV1, record: str) -> tuple[ItemRef, ...]:
        """The memories the confirmed list took along with a sentence (`forget_request.drawn`)."""
        found = self._records.load(scope, record)
        return () if found is None else drawn(found)

    def own_words(self, scope: ScopeV1, record: str) -> tuple[QuoteSpanV1, ...]:
        """Where a stored message asks for what the preview takes: these bytes go with it."""
        found = self._records.load(scope, record)
        return () if found is None else own_words(self._writer, found)

    def changes_by(self, scope: ScopeV1, record: str,
                   ) -> tuple[tuple[str, ...], tuple[str, ...], list[QuoteSpanV1]]:
        """The memories the request took and reworded, and the sentences it withheld apart from
        its own words."""
        found = self._records.load(scope, record)
        if found is None or found.changed is None:
            return (), (), []
        own = own_words(self._writer, found)
        return found.changed.taken, found.changed.reworded, [
            span for span in found.changed.withheld if not any(
                span.evidence_id == words.evidence_id and words.byte_start <= span.byte_start
                and span.byte_end <= words.byte_end for words in own)]

    def voted(self, scope: ScopeV1, record: str) -> ForgetRequestV1 | None:
        """The record of a list, while it still holds its units and their votes."""
        found = self._records.load(scope, record)
        return found if found is not None and found.live else None


    def settle(self, scope: ScopeV1, record: str, view: View, *,
               leads: LeftOpen = NOTHING_OPEN, failed: bool = False,
               receipt: str | None = None, swept: bool = False, values: bool = False,
               checking: bool = False, unread: Unread | None = None) -> Account | None:
        """Close the account of a confirmed list with what the checks found (``leads``) and end
        its record. A list that ended says what its record keeps, or, when a later sweep was
        checked (``swept``), what is left after it; None without a list. ``values``: that sweep
        took the values the list asked for (`Account.swept`). ``checking``: the check of the
        whole store gave no answer. ``unread``: what a check after the preview left of the
        places that its readers did not read."""
        found = self._records.load(scope, record)
        if found is None:
            return None
        if not found.live:
            account = Account.of(found)
            return account.swept(leads, view, scope, checking=checking) if values else (
                account.again(leads, view, scope, checking=checking) if swept else account)
        if unread is not None:
            found = found.model_copy(update={
                "unseen": unread.places, "topic": searched(None, unread.search)})
        taken = carried(found, view, scope)
        failed = failed and not taken and not _all_needed(found, view)
        account = close(found, leads.left, view, scope, taken=taken, stop=leads.stop,
                        own=self._records.own_words(scope, found), failed=failed,
                        given=leads.given, ruled_out=leads.ruled_out, checking=checking)
        self._records.keep_account(scope, record, account)
        self._records.end(scope, record, KEPT if account.state == NOTHING and not failed
                          else FAILED if account.state == NOTHING else DONE,
                          sorted(taken), receipt)
        return account

    def settle_all(self, scope: ScopeV1, records: Iterable[str], view: View, *,
                   leads: LeftOpen) -> Account:
        """`settle` for a selection confirmed in several lists, as one account. One that ended
        before its account was closed gives what it changed: the lists made after it, and the
        checks, answer for the rest."""
        settled: list[Account] = []
        own: list[QuoteSpanV1] = []
        for record in records:
            found = self._records.load(scope, record)
            if found is None:
                continue
            own.extend(own_words(self._writer, found))
            if not (found.live or found.reply or found.stop):
                if found.changed is not None:
                    settled.append(replace(Account.found(leads), changed=found.changed))
            elif (account := self.settle(scope, record, view, leads=leads)) is not None:
                settled.append(account)
        return Account.joined(settled or [Account.found(leads)], view, own)

    def close(self, scope: ScopeV1, records: Iterable[str], *, done: bool) -> None:
        """End the records: what they held of any text goes. Each keeps how many of its rows
        the store no longer holds."""
        for record in records:
            found = self._records.load(scope, record)
            if found is None or not found.live:
                continue
            units = [unit for unit in found.units if unit.item is not None]
            stored = self._writer.get_rows(
                "item", [unit.item.memory_id for unit in units if unit.item is not None])
            gone = [unit.n for unit, item in zip(units, stored, strict=True) if item is None]
            self._records.end(scope, record, DONE if done else FAILED, gone, None)
