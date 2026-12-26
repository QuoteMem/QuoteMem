"""Locate forgotten words in a late message before it is split for providers.

Only what shows a forgotten fact by itself is hidden here: the words a forget withheld, said
again as they were; a name or a code it took; what a request named in one word, with the clause
that tells of it; and a value the forget sealed, beside its own subject and relation. Whether
other words tell the fact again takes a reader. The review asks one before the Add is stored
(``ingestion.repeat_check``).
"""

from __future__ import annotations

import re
import time
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import partial
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Final

from anyascii import anyascii

from quotemem.core.early_check import letter_scripts
from quotemem.core.entities import USER
from quotemem.core.extraction_policy import learns_again
from quotemem.core.forget_detail import _FIRST_PERSON  # pyright: ignore[reportPrivateUsage]
from quotemem.core.forget_forms import form_digest
from quotemem.core.forget_left import sum_ranges, user_verb
from quotemem.core.forget_match import (
    clauses,
    name_request,
    negated,
    only_joins,
    probe,
    said_parts,
    ties,
)
from quotemem.core.forget_reword import code_ranges, code_spans, is_code, prior_assignment, year_at
from quotemem.core.forgotten_names import (
    bearer_of,
    naming_statement,
    occurrences,
    still_said,
    tie_of,
    user_tie,
)
from quotemem.core.privacy import clause_words, fact_terms, leads, naming_value
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.readmission import is_readmission
from quotemem.core.recall_agent import request_sentences, sentences
from quotemem.core.relearn import RESTATE_TERMS, by_user, later, other_person, pronoun
from quotemem.core.retained_policy import read_released_extraction_config
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import folded, own_token, statement_digest, token_seq, token_spans
from quotemem.core.written_names import name_words
from quotemem.forget_kernel.api import NeedleKind, Surface
from quotemem.forget_kernel.matcher import Matcher
from quotemem.forget_kernel.needles import NeedleBuilder, text_values
from quotemem.forget_kernel.surfaces import Row
from quotemem.ingestion.forget_requests import (
    after_tie,
    whole_object,
    whole_referent,
)
from quotemem.ingestion.part_gate import (
    different_action,
    gate_ranges,
    mapped_tokens,
    uncovered,
)
from quotemem.ingestion.relearn import asserts, only_names
from quotemem.ingestion.resend_lexicon import asserts_personal_fact
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import value_phrases
from quotemem.store.forget_values import memory_said, stored_forms, went_with_message
from quotemem.store.indexed import MemoryTableRows, TombstoneRows
from quotemem.store.said_names import name_bearers, said_about
from quotemem.store.withheld_bytes import opened_tombstone, original_text

if TYPE_CHECKING:
    from quotemem.core.forget_forms import FormIndexV1
    from quotemem.ingestion.boundary import AddRequestV1
    from quotemem.store.writer import Writer

type Ranges = dict[int, list[tuple[int, int]]]
type Words = tuple[str, ...]

_MARK: Final = re.compile(r"[,;，；](?!\d)\s*")
"""What ends a clause inside a sentence, never the comma of a number ("1,200")."""


def _translated_subject(names: tuple[str, ...], text: str) -> bool:
    """Compare a compound subject locally when the old sentence changes script.

    Transliteration can merge words, add vowels or attach a case ending.
    Compare the complete name at the start of the sentence, never an
    isolated syllable or the mention of a person later in another fact.
    """
    subject = folded("".join(names[:2]))
    if not 6 <= len(subject) <= 64 or not text:
        return False
    opening = text.lstrip()[:len(subject) * 2]
    if not letter_scripts(opening).keys().isdisjoint(letter_scripts(subject)):
        return False
    letters = "".join(token_seq(anyascii(opening)))
    return (letters.startswith(subject[0])
            and SequenceMatcher(None, subject, letters[:len(subject)]).ratio() >= 2 / 3)


def history_gate_ranges(indexes: Sequence[tuple[FormIndexV1, str]], text: str,
                        deadline: float) -> Iterator[tuple[int, int]]:
    """Read the same sealed roles on resume after exact and dictionary masks.

    A denial and a statement about another person are independent. Use
    the matched assertion for this check even for a detail-sized cut.
    """
    if len(text) > 8192:
        return
    for forms, statement in indexes:
        if time.monotonic() >= deadline:
            return
        if forms.gate is None:
            continue
        for hit in gate_ranges(forms.gate, forms, text):
            if time.monotonic() >= deadline:
                return
            if hit.independent:
                continue
            start, end = hit.assertion
            part = text[start:end]
            if negated(part) != negated(statement):
                continue
            subjects = ties(part)
            if subjects and subjects.isdisjoint(ties(statement)):
                continue
            if user_verb(statement) and not ties(statement):
                if other_person(part, iter(token_seq(part))):
                    continue
            yield hit.start, hit.end


def translated_ranges(
    indexes: Sequence[tuple[FormIndexV1, str]], text: str, *, history_deadline: float | None = None,
) -> Iterator[tuple[int, int]]:
    """Check each sentence against the sealed forms of forgotten facts.

    Tokenize once and check the subject only on a hit. A name can carry
    over from the preceding sentence, but a relation attributed to a
    different family member cannot supply a match.
    """
    # A single large tool result can exceed the entire in-chat deadline
    # during tokenization alone. Imports have no such limit.
    if not indexes or (history_deadline is not None and len(text) > 8192):
        return
    previous = ""
    for low, high in sentences(text):
        sentence = text[low:high]
        tokens = token_spans(sentence, original=True)
        mapped = mapped_tokens(tokens) if not sentence.isascii() else tokens
        for index, statement in indexes:
            if history_deadline is not None and time.monotonic() >= history_deadline:
                return
            matches = list(index.match_tokens(tokens))
            if not matches and mapped != tokens:
                matches = list(index.match_tokens(mapped))
            if not matches and (index.values or index.bound_values):
                # Even without a grounded split a complete leading name
                # can bind a short spelling to its own relation.
                named = name_words(statement)
                head = " ".join(named[:2])
                if (len(named) >= 2 and statement.startswith(head + " ")
                        and sentence.startswith(head + " ")):
                    if index.bound_values:
                        matches = list(index.match_tokens(tokens, bound=True))
                        if not matches and mapped != tokens:
                            matches = list(index.match_tokens(mapped, bound=True))
                    # Only the object was translated. The full original
                    # subject and relation must still precede that object.
                    original = token_seq(statement)
                    if (not matches and len(original) >= 4 and len(clauses(sentence)) <= 1
                            and [word for word, _, _ in tokens[:len(original) - 1]]
                            == original[:-1]):
                        matches = [(tokens[a][1], tokens[b - 1][2])
                                   for a, b in index.objects(mapped)
                                   if a == len(original) - 1 and b == len(tokens)]
            if not matches:
                continue
            names = name_words(statement)
            subject = " ".join(names[:2]) if len(names) >= 2 else ""
            if subject and statement.startswith(subject) and not any(
                    occurrences(folded(subject), part) or _translated_subject(names, part)
                    for part in (sentence, previous)):
                continue
            subjects = ties(sentence)
            if subjects and subjects.isdisjoint(ties(statement)):
                continue
            # A chat can describe a different person or deny the old fact.
            # Keep those details. Late imports retain their stricter screen.
            if history_deadline is not None:
                if negated(sentence) != negated(statement):
                    continue
                if user_verb(statement) and not ties(statement):
                    head = sentence[:min(matches)[0]]
                    words = (word for word, _, end in tokens if end <= len(head))
                    if other_person(head, words):
                        continue
                    # In a language with implicit subjects the initial
                    # verb can look like a name. Require that precise
                    # token in the sealed relation, with no other name.
                    leaders = name_words(head)
                    if leaders and (leaders != (sentence[tokens[0][1]:tokens[0][2]],)
                                    or form_digest(bytes.fromhex(index.key), [tokens[0][0]])
                                    not in index.relations.get("1", ())):
                        continue
            for start, end in matches:
                yield low + start, low + end
        previous = sentence


@dataclass(frozen=True)
class LateProjection:
    """Message byte ranges to hide, and the complete assertions eligible for review."""

    ranges: Ranges
    reviews: dict[tuple[int, int, int], str]


@dataclass(frozen=True, slots=True)
class _Cut:
    """What a forget withheld of one message: character offsets in its original text."""

    source: str
    start: int
    end: int
    user: bool

    @property
    def words(self) -> str:
        return self.source[self.start:self.end]

    @property
    def asserted(self) -> bool:
        return _asserted(self.source, request_sentences(self.source), self.start, self.end)


@dataclass(frozen=True, slots=True)
class _Taken:
    """The words that show one forgotten fact by themselves."""

    facts: frozenset[Words]
    """Words that say all of it. They tell it wherever they stand."""
    clauses: frozenset[Words]
    """Words that were withheld with it. They tell it where they are whole clauses again."""
    things: frozenset[str]
    """What a request names in one word or by a name. It goes with the clause that tells of it
    (`_told_of`)."""
    names: frozenset[str]
    """Other names, and a detail of one word that the forget cut out. They go wherever they
    stand, and nothing else with them."""
    given: frozenset[str]
    """Names a memory gave. They stay where the list goes on saying them (`still_said`)."""
    codes: tuple[str, ...]
    values: tuple[tuple[NeedleKind, str], ...]


def _tokens(text: str) -> list[tuple[str, int, int]]:
    """The words of a text and their places, one Chinese script for both."""
    tokens = token_spans(text, original=True)
    return tokens if text.isascii() else mapped_tokens(tokens)


def _words(text: str) -> Words:
    return tuple(word for word, _, _ in _tokens(text))


def _clause_spans(text: str, sentence: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """The ranges of a text's sentences, and of the parts between the marks of one that has
    several. A conjunction is no mark: "and" joins two places as well as two clauses."""
    spans: list[tuple[int, int]] = []
    for low, high in sentence:
        spans.append((low, high))
        marks = [mark.span() for mark in _MARK.finditer(text, low, high)]
        if marks:
            starts, ends = [low, *(end for _, end in marks)], [*(at for at, _ in marks), high]
            spans += zip(starts, ends, strict=True)
    return spans


def _told_of(thing: str, text: str, sentence: Sequence[tuple[int, int]], start: int, end: int,
             *, user: bool) -> tuple[int, int, bool]:
    """What goes where a text names a ``thing`` at this place, and whether it tells of it there.

    What is the person's own ("my job", never "my sister") is told by every clause that names it,
    whoever is its subject. Anything else ("Dana", "sertraline", "my dog") exists without the
    person. The clause that opens on it tells of it. Of any other clause only the name goes
    ("I live in Leeds with Dana."), as in a question or a request, which tell nothing. A reply
    loses no more than the name either: nobody could take the rest of it back."""
    span = next((span for span in sentence if span[0] <= start < span[1]), None)
    if span is None:
        return start, end, False
    parts = _clause_parts(text, *span)
    at = next((i for i, (_, high) in enumerate(parts) if start < high), None)
    if at is None:
        return start, end, False
    low, high = parts[at]
    before = text[low:start]
    opens = user and not pronoun(before, words := token_seq(before)) and all(
        leads(word) or only_joins(word) for word in words)
    own = _FIRST_PERSON.search(thing) is not None and not ties(thing)
    if not (own or opens) or not asserts(text[low:high]) or (
            clause_words(text[low:high]) <= clause_words(thing)):
        return start, end, False
    last = at
    while opens and last + 1 < len(parts) and _goes_on(
            text, parts[last][1], *parts[last + 1], thing):
        last += 1
    if at == 0 and last == len(parts) - 1:
        return *span, True
    return low, max(parts[last][1], end), True


def _clause_parts(text: str, low: int, high: int) -> list[tuple[int, int]]:
    """The clauses of a sentence, cut at its marks and conjunctions (`forget_match.clauses`) but
    never inside a number ("1,200")."""
    parts: list[tuple[int, int]] = []
    for clause in filter(None, clauses(text[low:high], min_terms=0)):
        start = text.index(clause, low)
        low = start + len(clause)
        if parts and start - parts[-1][1] == 1 and (
                text[start - 2].isdigit() and text[start].isdigit()):
            start = parts.pop()[0]
        parts.append((start, low))
    return parts


def _goes_on(text: str, stop: int, start: int, end: int, thing: str) -> bool:
    """Whether a clause goes on with what the one before it, up to ``stop``, says of the ``thing``
    it opens on: no mark stands between them ("My dog is nine and nearly blind."), and it has no
    subject of its own ("and we moved", "and Tomas starts school")."""
    if any(mark in text[stop:start] for mark in ",，、;；。"):
        return False
    clause = text[start:end]
    first = next(iter(token_spans(clause, original=True)), None)
    if first is None:
        return True
    if own_token(first[0]):
        return by_user(clause, len(clause), thing) is None
    return not leads(first[0]) and by_user(clause, first[2], thing) is None


def _asserted(text: str, sentence: Iterable[tuple[int, int]], start: int, end: int) -> bool:
    """Whether every sentence these places lie in states something. A request to forget it
    and a question state nothing."""
    return all(asserts(text[low:high]) for low, high in sentence if low < end and start < high)


def _tells(text: str) -> bool:
    """Whether a clause says enough to tell a fact by itself."""
    terms = fact_terms(text)
    return len(terms) >= RESTATE_TERMS or bool(terms) and (
        user_verb(text) is not None or asserts_personal_fact(text))


def _cuts(writer: Writer, scope: str, stone: Mapping[str, Any]) -> list[_Cut]:
    """What the forget of a tombstone withheld. A rebuild keeps none of these words."""
    found: list[_Cut] = []
    for row in writer.get_rows("evidence", stone["source_evidence_ids"]):
        if row is None or row["scope_id"] != scope:
            continue
        spans = [span for span in row["withheld_spans"] if span["run_id"] == stone["forget_run_id"]]
        if not spans:
            continue
        source = original_text(writer, row)
        raw, base = source.encode(), row["byte_start"]
        for span in spans:
            start = len(raw[:span["byte_start"] - base].decode())
            words = raw[span["byte_start"] - base:span["byte_end"] - base].decode()
            if words != WITHHELD_MARKER:
                found.append(_Cut(source, start, start + len(words),
                                  row.get("role") == MESSAGE_ROLE_USER))
    return found


def withheld_words(writer: Writer, scope: str, stone: Mapping[str, Any], *, topic: bool,
                   ) -> tuple[str, ...]:
    """What the forget of a tombstone took of what the person had stated, as they said it, where
    the statement does not say it: it only names the ``topic`` of a request ("the old
    address"), or has other words for it, those of another language for example."""
    statement = stone["statement"]
    terms = fact_terms(statement)
    # An answer cut out of a longer claim belongs to its question. Only a
    # separately stated clause can also be judged without that context.
    answer = _words(statement.partition(" — ")[2]) if topic else ()
    return tuple(dict.fromkeys(
        cut.words for cut in _cuts(writer, scope, stone)
        if cut.user and _tells(cut.words) and cut.asserted
        and (not answer or _words(cut.words) != answer or any(_withheld_clauses(cut, statement)))
        and (topic or len(terms & (said := fact_terms(cut.words))) < min(
            RESTATE_TERMS, len(said)))))


def _withheld_clauses(cut: _Cut, statement: str) -> Iterator[str]:
    """The whole clauses of a cut that tell of the fact.

    A cut can hold other facts too. Where no clause shares a word with the statement, it was
    told in another language, and each may be the one.
    """
    if not cut.asserted:
        return
    whole = [text for low, high in _clause_spans(cut.source, request_sentences(cut.source))
             if low < cut.end and cut.start < high
             and _words(text := cut.source[low:high])
             == _words(cut.source[max(low, cut.start):min(high, cut.end)])]
    terms = fact_terms(statement)
    yield from filter(_tells, [text for text in whole if terms & fact_terms(text)] or whole)


def _thing(text: str) -> str | None:
    """The one word in which a text names its thing, with what leads up to it ("the abortion",
    "sertraline" of "the thing about sertraline"), or None. Someone of the person's ("the thing
    about my sister") only tells whose thing it is."""
    named = text
    if len(fact_terms(text)) >= RESTATE_TERMS:
        named = whole_object(probe(text))
        if named == text or ties(text) or not value_phrases(text):
            return None
    return folded(named) if len(fact_terms(named)) == 1 else None


def _codes(text: str) -> Iterator[str]:
    """The codes and long numbers a text gives. A year, a date and a price name no thing."""
    for start, end in code_ranges(text):
        if is_code(text[start:end]) and _names_a_thing(text, start, end):
            yield text[start:end]


def _names_a_thing(text: str, start: int, end: int) -> bool:
    """Whether a number of a text is neither a year nor an amount of money there."""
    return not year_at(text, start, end) and not any(
        low < end and start < high for low, high in sum_ranges(text))


def _taken(statement: str, cuts: Sequence[_Cut], *, topic: bool,
           with_message: bool = False) -> _Taken:
    """What a forgotten statement, and what its forget withheld (``cuts``), show by themselves.

    A statement can only name what to forget (``topic``: "the old address"). A sentence with
    these words tells nothing yet, and only what the person themself told counts. Where the
    forget took the answer and none of the question's words, the question tells nothing but the
    names in it.
    """
    asked, _, answered = statement.partition(" — ")
    question, stated, answer = asked, clause_words(asked), _words(answered)
    others = [cut.words for cut in cuts if _words(cut.words) != answer]
    if answer and len(others) < len(cuts) and not any(
            stated & clause_words(words) for words in others):
        asked, stated = "", frozenset[str]()
    named = [thing for source in (asked, *(cut.words for cut in cuts if cut.user))
             if topic and (thing := _thing(source))]
    # The request's own words for its thing. Another word that was cut out is a detail of it.
    things = {thing for thing in named if topic and fact_terms(thing) == fact_terms(
        whole_object(probe(asked)))}
    facts, told = set[Words](), set[Words]()
    if stated and not topic:
        facts.add(_words(asked))
    elif stated and folded(asked) not in named:
        told.add(_words(asked))
    if answered:
        told.add(_words(answered))
    for cut in cuts:
        if _tells(cut.words):
            told.add(_words(cut.words))
        if topic and not cut.user:
            continue
        if not topic and stated and stated <= clause_words(cut.words):
            facts.add(_words(cut.words))
        for clause in _withheld_clauses(cut, statement):
            whole = topic and len(fact_terms(clause)) >= RESTATE_TERMS
            (facts if whole else told).add(_words(clause))
    tied = tie_of(question)
    names = {tied[0] if tied is not None else naming_value(question.strip()),
             *(request.given for request in name_request(question))}
    sources = [asked, answered, *(cut.words for cut in cuts if topic and cut.user)]
    # One Han character is part of too many words to be anybody's name by itself.
    names = {name for name in names if name and (
        len(tokens := token_seq(name)) > 1 or tokens and not own_token(tokens[0]))}
    # A naming memory can itself serve as the tombstone of the requested name.
    # A relationship or a deleted message alone gives no such scope.
    given = frozenset(name for name in names
                      if not topic and naming_statement(name) != statement)
    if (not with_message and tied and tied[0] in names and not user_tie(tied)
            and tied[1] != "the user"):
        things.add(tied[0])
    if topic:
        # A request lists names ("Tamsin and Theo") or says whose they are ("my friend Tamsin").
        listed = whole_object(probe(asked))
        things.update(part for part in said_parts(listed)
                      if part and part == " ".join(name_words(part)))
        if (who := after_tie(listed)) and whole_referent(who):
            things.add(who)
    return _Taken(
        frozenset(facts), frozenset(told), frozenset(things),
        frozenset(names.union(named) - things), given,
        tuple(dict.fromkeys(code for source in sources for code in _codes(source))),
        tuple(dict.fromkeys(
            (kind, value) for source in sources for kind, value in text_values(source)
            if kind is NeedleKind.SECRET or "@" in value)))


def _said_still(txn: TxnRows, stone: Mapping[str, Any], name: str) -> bool:
    """Whether a name that a forgotten statement gave is told all the same (`still_said`)."""
    bearer = bearer_of(stone["entity_id"], stone["about_entity_ids"], stone["statement"])
    return still_said(name, bearer, partial(name_bearers, txn, by=stone["created_at"]),
                      partial(said_about, txn, name=name),
                      with_message=went_with_message(txn.writer, txn.scope_id, stone["object_id"]))


def _said_again(taken: _Taken, text: str, *, user: bool, stands: Callable[[str], bool],
                ) -> Iterator[tuple[int, int, bool]]:
    """Where a text of the ``user`` or of a reply shows a forgotten fact by itself, and whether
    it tells the fact there. ``stands``: whether a name given in the fact is told all the same."""
    tokens = _tokens(text)
    words = [word for word, _, _ in tokens]
    sentence = request_sentences(text)
    whole: dict[tuple[int, int], tuple[int, int]] = {}
    for low, high in _clause_spans(text, sentence):
        first = bisect_left(tokens, low, key=itemgetter(1))
        last = bisect_right(tokens, high, key=itemgetter(2)) - 1
        if first <= last:
            whole[first, last] = low, high
    opens, closes = {first for first, _ in whole}, {last for _, last in whole}
    for said in taken.facts | taken.clauses:
        for at in range(len(words) - len(said) + 1 if said else 0):
            last = at + len(said) - 1
            if words[at] != said[0] or tuple(words[at:last + 1]) != said or (
                    said not in taken.facts and not (at in opens and last in closes)):
                continue
            # A clause that says nothing else goes with its closing mark.
            start, end = whole.get((at, last), (tokens[at][1], tokens[last][2]))
            yield start, end, _asserted(text, sentence, start, end)
    for name in taken.things | taken.names:
        places = occurrences(name, text)
        if places and name in taken.given and stands(name):
            continue
        for start, end in places:
            if name in taken.things:
                yield _told_of(name, text, sentence, start, end, user=user)
            else:
                yield start, end, False
    for code in taken.codes:
        for start, end in code_spans(code, text):
            if _names_a_thing(text, start, end):
                yield start, end, False
    if taken.values:
        builder = NeedleBuilder(USER, USER, 0)
        for kind, value in taken.values:
            builder.add(value, kind, USER)
        for hit in Matcher(builder.needles).scan(Row(Surface.EVIDENCE, USER, 0, text)):
            if hit.whole_run:
                yield hit.start, hit.end, False


def _corrections(text: str) -> Iterator[tuple[str, int, int]]:
    """The digest of each denied assignment and where the correction mentions it."""
    for low, high in request_sentences(text):
        sentence = text[low:high]
        if prior := prior_assignment(sentence):
            statement, head = prior
            # Leave the separator on the assertion's side of the mask.
            tail = sentence[len(head):].lstrip(" ,\t\r\n")
            end = low + len(sentence.rstrip(" .!?。"))
            yield statement_digest(statement), high - len(tail), end


def forgotten_ranges(writer: Writer, scope: str, request: AddRequestV1,
                     received: int) -> LateProjection:
    """Find byte ranges on whole messages, before the first embedding.

    Args:
        writer: The store receiving the Add.
        scope: The authenticated user's scope.
        request: Original request, unchanged for replay.
        received: Receipt time in milliseconds, on this server's clock.

    Returns:
        LateProjection: Byte coordinates by ordinal and review digests by exact span.
    """
    result = LateProjection({}, {})
    if not writer.get_counter(f"tombstone_seq:{scope}"):
        return result
    received = writer.received_at(scope, request, received)
    query = TombstoneRows(scope_kind="user", scope_id=scope)
    txn = TxnRows(writer, query.scope_kind, scope, 0, 0, "")
    found: Ranges = {}
    reviews: dict[tuple[int, int, int], str] = {}
    # Re-admission replaces the run and its receipt time after a forget
    # overtakes an acknowledged Add. The derived id survives a restart.
    queued = is_readmission(request.request_id)
    ahead = max(0, max((msg.timestamp or 0) - received for msg in request.messages))
    teaching: bool | None = None
    pending = {i: msg.content for i, msg in enumerate(request.messages)
               if msg.role == MESSAGE_ROLE_USER and not msg.entity_bindings}
    corrections: dict[str, list[tuple[int, int, int]]] = {}
    for stone in txn.pages(query):
        at = stone["created_at"]
        # A dated request counts from its message, and only the user tells a fact
        # again from then on. A reply about it can come until the forget ran, and an
        # Add it overtook was received before it, whatever date its messages carry.
        run = writer.get_row("run", stone["forget_run_id"])
        ran = None if run is None else run["created_at"]
        old = {i: msg.content for i, msg in enumerate(request.messages)
               if received <= at or msg.undated_import or queued
               or (msg.timestamp is not None and (
                   not later(received, msg.timestamp - ahead, at, ran)
                   if msg.role == MESSAGE_ROLE_USER
                   else msg.timestamp - ahead <= max(at, ran or at)))}
        # A new assertion can teach the value again. Its contrast only mentions it.
        for i in pending.keys() - old.keys():
            for claim, start, end in _corrections(pending.pop(i)):
                corrections.setdefault(claim, []).append((i, start, end))
        if corrections and (prior := corrections.get(stone["statement_digest"])):
            heads = MemoryTableRows(scope_kind=query.scope_kind, scope_id=scope,
                                    statement_digest=stone["statement_digest"])
            if not any(row["lifecycle_state"] == "active" for row in txn.pages(heads)):
                for i, start, end in prior:
                    if i not in old:
                        found.setdefault(i, []).append((start, end))
        cuts = _cuts(writer, scope, stone) if old else []
        # On the identical source the recorded cut is exact. Matching the statement
        # again can hide values the person explicitly kept.
        copies = [(i, cut) for i, text in old.items() for cut in cuts if cut.source == text]
        for i, cut in copies:
            old.pop(i, None)
            found.setdefault(i, []).append((cut.start, cut.end))
        forms = stored_forms(writer, scope, stone["object_id"])
        if forms is not None and forms.gate is not None:
            if teaching is None:
                pointer = writer.get_control("policy:extraction")
                policy = None if pointer is None else read_released_extraction_config(
                    writer, pointer["value"]["current_release_ref"])
                teaching = bool(policy and learns_again(policy.parameters.chat_forget))
            for i, message in enumerate(request.messages):
                text = message.content
                if any(i == copy for copy, _ in copies):
                    continue
                fresh = i not in old and message.role == MESSAGE_ROLE_USER
                decisions = list(gate_ranges(
                    forms.gate, forms, text, entity=stone["entity_id"],
                    bindings=message.entity_bindings or ()))
                for hit in decisions:
                    tells = not hit.independent and asserts(text[slice(*hit.assertion)])
                    if hit.independent or (fresh and teaching and tells):
                        continue
                    found.setdefault(i, []).append((hit.start, hit.end))
                    if hit.review and tells:
                        reviews[i, hit.start, hit.end] = stone["statement_digest"]
                if i in old:
                    # No role reading can clear an uncertain spelling. Run
                    # the import guard on the still unread portions only.
                    old[i] = uncovered(text, decisions)
        if not copies and not any(text.strip() for text in old.values()):
            continue
        opened = opened_tombstone(writer, stone)
        assert opened is not None
        statement = opened["statement"]
        taken = _taken(
            statement, cuts, topic=run is not None and only_names(
                run, statement, partial(memory_said, writer, scope, stone["object_id"])),
            with_message=bool(tie_of(statement)) and went_with_message(
                writer, scope, stone["object_id"]))
        for i, cut in copies:
            # A detail cut out of what the person still tells is nothing to decide on.
            if cut.asserted and _words(cut.words) in taken.facts or any(
                    _withheld_clauses(cut, statement)):
                reviews[i, cut.start, cut.end] = statement_digest(statement)
        for i, text in old.items():
            again = list(_said_again(
                taken, text, user=request.messages[i].role == MESSAGE_ROLE_USER,
                stands=partial(_said_still, txn, opened)))
            if forms is not None and not different_action(forms, statement, text):
                again += ((start, end, False)
                          for start, end in translated_ranges([(forms, statement)], text))
            for start, end, tells in again:
                found.setdefault(i, []).append((start, end))
                if tells:
                    reviews[i, start, end] = statement_digest(statement)
    for i, ranges in found.items():
        text = request.messages[i].content
        offsets = [0]
        for char in text:
            offsets.append(offsets[-1] + len(char.encode()))
        merged: list[tuple[int, int, str | None]] = []
        for start, end in sorted(ranges):
            digest = reviews.get((i, start, end))
            if merged:
                low, high, before = merged[-1]
                # Keep adjacent decisions separate in unspaced scripts.
                if start < high or (start == high and before is None and digest is None):
                    merged.pop()
                    start, end, digest = low, max(end, high), before or digest
            merged.append((start, end, digest))
        result.ranges[i] = [(offsets[start], offsets[end]) for start, end, _ in merged]
        for start, end, digest in merged:
            if digest is not None:
                result.reviews[i, offsets[start], offsets[end]] = digest
    return result
