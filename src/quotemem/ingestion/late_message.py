"""Locate forgotten bytes in a late message before splitting it for providers."""

from __future__ import annotations

import time
from bisect import bisect_left
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from anyascii import anyascii

from quotemem.core.early_check import letter_scripts
from quotemem.core.entities import USER
from quotemem.core.extraction_policy import learns_again
from quotemem.core.forget_forms import form_digest
from quotemem.core.forget_left import user_verb, value_candidates
from quotemem.core.forget_match import clauses, negated, ties
from quotemem.core.forget_reword import is_code, year_at
from quotemem.core.forgotten_names import (
    gives_name,
    kind_of,
    names_of,
    occurrences,
    tie_of,
    written_form,
)
from quotemem.core.judge_structure import distinctive_words
from quotemem.core.privacy import clause_words, fact_terms, shown_terms
from quotemem.core.readmission import is_readmission
from quotemem.core.recall_agent import content_terms, request_sentences, sentences
from quotemem.core.relearn import RESTATE_TERMS, other_person
from quotemem.core.retained_policy import read_released_extraction_config
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.session_rollup import RESTATED_SHARE
from quotemem.core.statement import folded, own_token, statement_digest, token_seq, token_spans
from quotemem.core.written_names import name_words, near_spelling, unaccented
from quotemem.forget_kernel.api import Surface
from quotemem.forget_kernel.matcher import Matcher
from quotemem.forget_kernel.needles import NeedleBuilder, text_values
from quotemem.forget_kernel.surfaces import Row
from quotemem.forget_kernel.views import SEPARATOR, View, apply, numeric_written
from quotemem.ingestion.forget_requests import points_back
from quotemem.ingestion.part_gate import different_action, gate_ranges, mapped_tokens, uncovered
from quotemem.ingestion.relearn import asserts
from quotemem.ingestion.resend_lexicon import asserts_personal_fact
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import after_action, value_phrases
from quotemem.store.forget_values import stored_forms
from quotemem.store.indexed import TombstoneRows
from quotemem.store.withheld_bytes import opened_tombstone, original_text

if TYPE_CHECKING:
    from quotemem.core.forget_forms import FormIndexV1
    from quotemem.ingestion.boundary import AddRequestV1
    from quotemem.store.writer import Writer

type Ranges = dict[int, list[tuple[int, int]]]


def _value_ranges(source: str, value: str, text: str) -> Iterator[tuple[int, int]]:
    """A pet's Han name can also be the object of an unrelated action.

    Require an overt subject and predicate before the object. A bare
    mention, a naming or a reference to the animal remains protected.
    """
    named = tie_of(source)
    bearer = kind_of(named[1] if named else source)
    for start, end in occurrences(value, text):
        if (bearer.animal and own_token(value[0]) and not bearer.shown(text)
                and gives_name(source, value) and not gives_name(text, value)
                and after_action(text[:start]) and len(token_seq(text[:start])) >= 2
                and (asserts_personal_fact(text) or (
                    end < len(text) and own_token(text[end]) and len(token_seq(text[end:])) == 1))):
            continue
        yield start, end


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


def _translated_place(names: tuple[str, ...], text: str) -> bool:
    """Require the name at the end of the fact as well as its subject.

    In a different script compare the transliteration at word boundaries.
    Particles may follow a place. A change of the first consonant is
    common between scripts. Never use a shared person's name on its own.
    """
    if text.isascii() or not _translated_subject(names, text):
        return False
    place = folded(names[-1])
    if not 5 <= len(place) <= 64:
        return False
    # A likely rendering must be separate from the subject itself.
    for word in token_seq(anyascii(text))[1:]:
        form = word[:len(place)]
        if len(form) == len(place) and sum(a != b for a, b in zip(
                form, place, strict=True)) <= 1:
            return True
    return False


def _matches(source: str, text: str) -> Iterator[tuple[int, int]]:
    """Character ranges of known forms in one sentence, with its own subject."""
    # A relation later in the sentence may be the listener or the object.
    # Only a different leading subject in a single clause can clear the match.
    names = name_words(source)
    if len(names) >= 3 and source.startswith(" ".join(names[:2])) and source.rstrip(
            ".!?").endswith(names[-1]):
        if _translated_place(names, text):
            yield 0, len(text)
            return
        if text.startswith(" ".join(names[:2])):
            for word in name_words(text)[2:]:
                if near_spelling(word, names[-1]):
                    yield from occurrences(word, text)
    words = token_seq(text)
    lead = "".join(words[:3]) if words and own_token(words[0]) else " ".join(words[:2])
    subjects = ties(lead)
    if subjects and subjects.isdisjoint(ties(source)) and len(clauses(text)) <= 1:
        return
    named = tie_of(source)
    if named:
        yield from _value_ranges(source, named[0], text)
        return
    # Use the forget kernel's mapped views for whole identifiers, including
    # numbers with separators different from those in the original quote.
    builder = NeedleBuilder(USER, USER, 0)
    for kind, value in text_values(source):
        builder.add(value, kind, USER)
    if builder.needles:
        for hit in Matcher(builder.needles).scan(Row(Surface.EVIDENCE, USER, 0, text)):
            if hit.whole_run:
                yield hit.start, hit.end
    # A short number followed by a different unit is a count in its own right.
    figures = dict(numeric_written(source))
    if figures:
        # Short codes are below the kernel's long identifier threshold.
        # Match the whole run, retaining offsets across digit separators.
        digits, = apply(text, only=(View.DIGITS,))
        offset = 0
        for run in digits.text.split(SEPARATOR):
            if len(run) >= 4 and run in figures:
                yield digits.raw_span(offset, offset + len(run))
            offset += len(run) + 1
    for number, form in numeric_written(text):
        if number in figures:
            for start, end in occurrences(form, text):
                suffix = token_seq(text[end:])
                if len(number) < 4 and suffix and suffix[0] not in token_seq(source) and not (
                        fact_terms(source) & fact_terms(text) - {number}):
                    continue
                yield start, end
    values = set(value_candidates(source))
    # In a reported "My dog Rex likes the park", both My and Rex can
    # look like names. They identify the subject of the preference.
    # Direct namings are handled above, even in a bare mention.
    for value in tuple(values):
        if not value or own_token(value[0]):
            continue
        before, _, after = source.partition(value)
        prefix, suffix = token_seq(before), token_seq(after)
        if (suffix and ties(suffix[0]) and not distinctive_words(value)) or (
                prefix and ties(prefix[-1]) and len(suffix) >= 2
                and not gives_name(source, value)):
            values.remove(value)
    # An identified value does not make its label a second value.
    for phrase in (() if figures or builder.needles else value_phrases(source)):
        terms = token_seq(phrase)
        # A phrase can include the subject and predicate ("Rex likes the
        # park"). Keep the final group of content words together, unless
        # the reply names only part of the fact ("the oolong one").
        start = len(terms)
        while start and distinctive_words(terms[start - 1]):
            start -= 1
        obj = terms[start:]
        if (len(obj) == 1 or distinctive_words(" ".join(obj)) <= distinctive_words(text)
                or distinctive_words(text) <= distinctive_words(source)):
            values.update(obj)
        # An old one-object assertion may spell its object another way.
        # Require the whole subject and predicate, including a multiword
        # relation, and never extend the match into another clause.
        original = token_seq(source)
        if (len(terms) >= 3 and len(original) > len(terms) and words
                and words[:-1] == original[:-1] and original[-len(terms):] == terms
                and not own_token(words[-1][0]) and not words[-1].isdecimal()):
            values.add(words[-1])
    # In an unsegmented script match overlapping pairs, so a changed verb
    # does not make the object invisible. Never use an isolated shared character.
    if not figures:
        values.update(term for term in fact_terms(source)
                      if len(term) > 1 and own_token(term[0]))
    # Singular and plural spellings of the same noun keep the same
    # subject test. Restrict this to whole words, never a substring.
    values.update(word for word in words if len(word) >= 4 and word + "s" in values)
    # Compare accents on whole tokens, then locate the spelling actually
    # present so combining marks never shift the original byte coordinates.
    if not text.isascii() or not source.isascii():
        plain = {unaccented(value) for value in values if not value.isdecimal()}
        values.update(word for word in words if unaccented(word) in plain)
    for value in values:
        if value and not value.isdecimal():
            yield from _value_ranges(source, folded(value), text)


def sentence_ranges(source: str, text: str) -> Iterator[tuple[int, int]]:
    """Locate a forgotten quote and its values in original character coordinates."""
    yield from occurrences(folded(source), text)
    for low, high in sentences(text):
        for start, end in _matches(source, text[low:high]):
            yield low + start, low + end


def related_quote(statement: str, quote: str) -> tuple[str, ...]:
    """Keep only clauses with evidence of the requested fact, when separable.

    A dropped memory can quote two facts. If the quote is a translation
    without shared terms, keep it as a source of known forms.
    """
    terms = fact_terms(statement)
    return tuple(piece for piece in clauses(quote) if terms & fact_terms(piece)) or (quote,)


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


def _claims(statement: str) -> tuple[str, ...]:
    """Keep coordinated objects with their predicate and its date.

    The clause splitter also splits a list of places at a conjunction.
    An object starting with a name and no separate subject can carry
    the date of the entire list.
    """
    parts = tuple(p for p in clauses(statement, min_terms=0) if p)
    if len(parts) < 2:
        return (statement,)
    result = [parts[0]]
    offset = statement.index(parts[0]) + len(parts[0])
    for number, part in enumerate(parts[1:], 1):
        start = statement.index(part, offset)
        # A denied alternative after a comma shares the preceding
        # subject. Both values of that correction are forgotten.
        separator = statement[offset:start].strip()
        offset = start + len(part)
        tokens = token_seq(part)
        if separator in (",", "，") and tokens and negated(tokens[0]):
            result[-1] += separator + part
            continue
        terms = fact_terms(part)
        # A name followed by another action introduces a new subject.
        labels = " ".join(word for word in part.split() if word[0].isupper() or word[0].isdigit())
        # An unfinished subject can precede the conjunction.
        # Two numbers on either side may also delimit a single interval.
        linked = separator.isalpha() and not ties(part) and not user_verb(part) and (
            (number == 1 and not fact_terms(parts[0]))
            or (parts[number - 1][-1].isdecimal() and part[0].isdecimal()))
        if linked or len(terms) < RESTATE_TERMS or (
                terms <= fact_terms(labels) and not ties(part) and not user_verb(part)):
            result[-1] += " " + part
        else:
            result.append(part)
    return tuple(result)


def _same_claims(claims: tuple[str, ...], sentence: str) -> bool:
    """Compare bindings after the caller has verified equal content."""
    if len(claims) == 1:
        return True
    later = _claims(sentence)
    # Two actions can share an object which moves next to the first
    # action in the repeat. Do not pool them for a partial match.
    if (len(claims) == 2 and len(later) == 1 and len(fact_terms(claims[0])) < RESTATE_TERMS
            and not ties(claims[1]) and not user_verb(claims[1])):
        return True
    return {fact_terms(p) for p in claims} == {fact_terms(p) for p in later}


def _aligned_claims(claims: tuple[str, ...], parts: tuple[str, ...],
                    terms: frozenset[str], years: set[str]) -> bool:
    """Require independent support for each clause of a paraphrase.

    Added words need not appear in the original. A clause that borrows
    another claim's terms must still carry all its own, so exchanging
    two objects cannot make either match.
    """
    if len(claims) < 2 or len(parts) != len(claims):
        return False
    for claim, part in zip(claims, parts, strict=True):
        wanted = fact_terms(claim)
        shown = terms & shown_terms(part)
        shared = wanted & shown
        if (len(shared) < max(RESTATE_TERMS, RESTATED_SHARE * len(wanted))
                or not years & wanted <= shared or ties(part) != ties(claim)
                or not (shown <= wanted or wanted <= shown)):
            return False
    return True


def _assertions(statement: str, text: str, hits: list[tuple[int, int]],
                translated: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Widen a value hit only where its own sentence also states the fact.

    The words of a date or place can move to the front. Compare stems before
    blanking, while the value is still present. In an unsegmented script the
    move breaks pairs at the join, so require the characters and shared pairs.
    A dictionary hit already requires both the value and a separate relation.
    """
    terms = fact_terms(statement)
    words = clause_words(statement)
    subjects = ties(statement)
    claims = _claims(statement)
    separate = {fact_terms(claim) for claim in claims if len(claims) > 1}
    ordered = sorted(hits)
    translations = sorted(translated)

    def matches(piece: str, start: int) -> bool:
        # A long import can contain many hits. Look only at the first one
        # starting in this piece, never rescan the whole message per clause.
        end = start + len(piece)
        index = bisect_left(translations, (start, 0))
        if index < len(translations) and translations[index][1] <= end:
            return True
        index = bisect_left(ordered, (start, 0))
        if len(terms) < 2 or index == len(ordered) or ordered[index][1] > end:
            return False
        named = ties(piece)
        if named and named.isdisjoint(subjects):
            return False
        shown = shown_terms(piece)
        if separate:
            return shown in separate or (terms == shown and _same_claims(claims, piece))
        return terms <= shown or (len(terms & shown) >= 2 and words <= shown)

    for low, high in request_sentences(text):
        sentence = text[low:high]
        pieces = clauses(sentence)
        if len(pieces) < 2 or (words == clause_words(sentence) and _same_claims(claims, sentence)):
            if matches(sentence, low):
                yield low, high
            continue
        # A second independent clause must not come back on confirmation.
        offset = 0
        for piece in pieces:
            start = sentence.index(piece, offset)
            offset = start + len(piece)
            if matches(piece, low + start):
                yield low + start, low + offset


def _ordinary(text: str) -> bool:
    """Whether Latin words have no content term and write no number."""
    return (letter_scripts(text).keys() <= {"LATIN"} and not content_terms(text)
            and not any(character.isdigit() for character in text))


def _inside_sentence(prefix: str) -> bool:
    """Whether a capital after the prefix is internal to a sentence."""
    before = prefix.rstrip()
    return bool(before) and (before[-1].isalnum() or before[-1] in ",，、")


def _opens(piece: str, hit: str, statement: str) -> bool:
    """Whether ``hit`` is written in capitals in ``piece`` only because a sentence opens with
    it: it names nothing, and the forgotten statement says none of its words ("Since I" of
    "Since I like tea", "Would" of "Would you forget my rent"). Such words tell nothing of the
    fact wherever they recur."""
    places = [(piece[:start], piece[start:end])
              for start, end in occurrences(folded(hit), piece) if piece[start].isupper()]
    return bool(places) and not any(
        name_words(run) or any(map(str.isdigit, run)) or _inside_sentence(before)
        for before, run in places) and not clause_words(hit) & clause_words(statement)


def _scope_hit(source: str, text: str, start: int, end: int, *, complete: bool) -> bool:
    """Match a request without a supporting assertion, or its precise name or number."""
    hit = text[start:end]
    # The kernel can already have matched an identifier across a
    # change of separators, without a literal occurrence in the source.
    if next(text_values(hit), None) is not None:
        return True
    words = clause_words(source)
    if complete and (token_seq(hit) == token_seq(source) or words and words <= clause_words(hit)):
        return True
    for left, right in occurrences(folded(hit), source):
        before, after = source[:left], source[right:]
        if any(map(str.isdigit, hit)):
            # A fractional part of a price or time is not a separate number.
            if not (before.endswith((".", ",", ":")) and before[-2:-1].isdigit()
                    or after.startswith((".", ",", ":")) and after[1:2].isdigit()):
                return True
        elif name_words(source[left:right]) and (
                _inside_sentence(before) or name_words(hit) and _inside_sentence(text[:start])):
            return True
    return False


def _quoted_repeats(statement: str, quote: str, text: str,
                    hits: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Check the original words when extraction used another language.

    A withheld quote can supply the terms of a claim that the normalized
    statement cannot. Keep only that quote's own candidate spans, and only
    in a clause that also carries the rest of the claim. An insertion in
    an unsegmented script may split an adjacent pair without losing either
    character.
    """
    terms = fact_terms(quote)
    if len(terms) < RESTATE_TERMS:
        return
    other_scripts = letter_scripts(quote).keys() - letter_scripts(statement).keys()
    if not other_scripts and (terms & fact_terms(statement) or not asserts_personal_fact(quote)):
        return
    words = clause_words(quote)
    ordered = sorted(set(hits))
    # A translated cut can span several clauses. Only the complete
    # quotation establishes their original bindings across the break.
    if sum(bool(part) for part in clauses(quote, min_terms=0)) > 1:
        for start, end in written_form(quote, text, folded=True):
            index = bisect_left(ordered, (start, 0))
            while index < len(ordered) and ordered[index][0] < end:
                if ordered[index][1] <= end:
                    yield ordered[index]
                index += 1
        return
    for low, high in request_sentences(text):
        offset = low
        for part in clauses(text[low:high], min_terms=0):
            start = text.index(part, offset)
            offset = start + len(part)
            index = bisect_left(ordered, (start, 0))
            if index == len(ordered) or ordered[index][0] >= offset:
                continue
            shown = shown_terms(part)
            if (not words <= shown or len(terms & shown) < RESTATE_TERMS
                    or ties(part) != ties(quote)):
                continue
            while index < len(ordered) and ordered[index][0] < offset:
                if ordered[index][1] <= offset:
                    yield ordered[index]
                index += 1


def _bound_hits(statement: str, text: str, hits: list[tuple[int, int]],
                *, loose: bool, sources: set[str], told: set[str]) -> Iterator[tuple[int, int]]:
    """Require evidence from the hit's own clause for a detail of a larger fact.

    The old quote can provide a spelling, but a fragment of that quote
    cannot define a new fact. Count the forgotten statement's terms, even
    when the candidate came from a much shorter piece of evidence.
    """
    terms = fact_terms(statement)
    # A clipped answer replaces its question in sources. The whole
    # answer can recur verbatim without any words of that question.
    exact = {tuple(token_seq(source)) for source in sources}
    values = value_phrases(statement)
    names = names_of(statement)
    years = {word for word, a, b in token_spans(statement) if word.isdecimal()
             and year_at(statement, a, b)}
    threshold = max(RESTATE_TERMS, RESTATED_SHARE * len(terms))
    single = fact_terms(values[0]) if len(values) == 1 else frozenset[str]()
    listed = clauses(statement, min_terms=0) if loose else ()
    spelling = name_words(statement)
    # Only a quote that states the fact can supply an alternative name
    # for its value. A category may link many unrelated quote fragments.
    alternatives = {folded(word) for piece in told for word in name_words(piece)}
    claims = _claims(statement)
    pending: list[tuple[int, int]] = []
    for start, end in sorted(set(hits)):
        hit = text[start:end]
        shown = shown_terms(hit)
        # An explicit name (including a nickname), an identifier and the
        # sole value of a simple assertion are targets in their own right.
        if (tuple(token_seq(hit)) in exact or folded(hit) in names
                or next(text_values(hit), None) is not None
                or (is_code(hit) and not years & shown)):
            yield start, end
        elif len(spelling) >= 3 and _translated_place(spelling, hit):
            # The subject and object have already matched across scripts.
            # Their transliterations need not share any literal stems.
            yield start, end
        elif not years and (
                (len(single) == 1 and (single <= shown or not terms & shown
                 and any(folded(word) in alternatives for word in name_words(hit))))
                or (len(terms) <= 2 and (not terms & shown or loose or terms <= shown))
                or (hit in listed and name_words(hit))
                or any(near_spelling(hit, word) for word in spelling)):
            yield start, end
        elif len(claims) == 1 and len(terms & shown) >= threshold and years <= shown:
            yield start, end
        else:
            pending.append((start, end))
    if not pending:
        return
    bindings = [(fact_terms(claim), ties(claim)) for claim in claims]
    for low, high in request_sentences(text):
        offset = low
        sentence = text[low:high]
        # A pointing answer can identify one word of a multiword value.
        # Require the matcher to have found it as the sole topic of the
        # reply, with no new action or other named subject.
        index = bisect_left(pending, (low, 0))
        if index == len(pending) or pending[index][0] >= high:
            continue
        if not user_verb(sentence) and not name_words(sentence) and any(
                points_back(word) for word in token_seq(sentence)):
            topic = distinctive_words(sentence)
            if topic and any(topic <= distinctive_words(value) and not years & fact_terms(value)
                             for value in values):
                while index < len(pending) and pending[index][0] < high:
                    left, right = pending[index]
                    if right <= high and topic == distinctive_words(text[left:right]):
                        yield left, right
                    index += 1
        sentence_terms = shown_terms(sentence)
        complete = terms == sentence_terms and _same_claims(claims, sentence)
        parts = (sentence,) if complete else clauses(sentence, min_terms=0)
        aligned = _aligned_claims(claims, parts, terms, years)
        for part in parts:
            start = text.index(part, offset)
            offset = start + len(part)
            index = bisect_left(pending, (start, 0))
            if index == len(pending) or pending[index][0] >= offset:
                # A modifier can move past a conjunction, leaving the
                # matcher with a hit only in the other clause. Withhold
                # the repeated assertion, not the independent addition.
                if len(claims) == 1 and terms <= sentence_terms and not loose:
                    local = shown_terms(part)
                    if (years <= local <= terms and len(local) > threshold
                            and ties(part) == ties(statement)):
                        yield start, offset
                continue
            shown = shown_terms(part)
            shared = terms & shown
            if len(shared) < RESTATE_TERMS:
                continue
            # A terse reply can repeat just one of several claims, with
            # its verb left implicit. All its terms must occur together
            # in that claim, never gathered across separate clauses.
            if len(claims) == 1:
                if len(shared) < threshold or not years <= shared:
                    continue
            elif not (complete or aligned) and not any(
                    shown <= claim and years & claim <= shown and ties(part) == subjects
                    and len(shared) >= RESTATED_SHARE * len(claim)
                    for claim, subjects in bindings):
                continue
            while index < len(pending) and pending[index][0] < offset:
                if pending[index][1] <= offset:
                    yield pending[index]
                index += 1


def forgotten_ranges(writer: Writer, scope: str, request: AddRequestV1,
                     received: int) -> LateProjection:
    """Find byte ranges on whole messages, before the first embedding.

    Args:
        writer: The store receiving the Add.
        scope: The authenticated user's scope.
        request: Original request, unchanged for replay.
        received: Receipt time in milliseconds.

    Returns:
        LateProjection: Byte coordinates by ordinal and review digests by exact span.
    """
    result = LateProjection({}, {})
    if not writer.get_counter(f"tombstone_seq:{scope}"):
        return result
    query = TombstoneRows(scope_kind="user", scope_id=scope)
    txn = TxnRows(writer, query.scope_kind, scope, 0, 0, "")
    found: Ranges = {}
    reviews: dict[tuple[int, int, int], str] = {}
    # Re-admission replaces the run and its receipt time after a forget
    # overtakes an acknowledged Add. The derived id survives a restart.
    queued = is_readmission(request.request_id)
    ahead = max(0, max((msg.timestamp or 0) - received for msg in request.messages))
    teaching: bool | None = None
    for stone in txn.pages(query):
        at = stone["created_at"]
        # A dated request counts from its message, and only the user tells a fact
        # again from then on. A reply about it can come until the forget ran, and an
        # Add it overtook was received before it, whatever date its messages carry.
        run = writer.get_row("run", stone["forget_run_id"])
        ran = at if run is None else max(at, run["created_at"])
        old = [(i, msg.content) for i, msg in enumerate(request.messages)
               if received <= at or msg.undated_import or queued
               or (msg.timestamp is not None and msg.timestamp - ahead <= (
                   at if msg.role == MESSAGE_ROLE_USER else ran))]
        forms = stored_forms(writer, scope, stone["object_id"])
        if forms is not None and forms.gate is not None:
            if teaching is None:
                pointer = writer.get_control("policy:extraction")
                policy = None if pointer is None else read_released_extraction_config(
                    writer, pointer["value"]["current_release_ref"])
                teaching = bool(policy and learns_again(policy.parameters.chat_forget))
            earlier = {ordinal for ordinal, _ in old}
            unresolved: list[tuple[int, str]] = []
            for i, message in enumerate(request.messages):
                text = message.content
                fresh = i not in earlier and message.role == MESSAGE_ROLE_USER
                decisions = list(gate_ranges(
                    forms.gate, forms, text, entity=stone["entity_id"],
                    bindings=message.entity_bindings or ()))
                for hit in decisions:
                    if hit.independent or (fresh and teaching and asserts(text[hit.start:hit.end])):
                        continue
                    found.setdefault(i, []).append((hit.start, hit.end))
                    if hit.review and asserts(text[hit.start:hit.end]):
                        reviews[i, hit.start, hit.end] = stone["statement_digest"]
                if i in earlier:
                    # No role reading can clear an uncertain spelling. Run
                    # the import guard on the still unread portions only.
                    rest = uncovered(text, decisions)
                    if rest.strip():
                        unresolved.append((i, rest))
            old = unresolved
        if not old:
            continue
        opened = opened_tombstone(writer, stone)
        assert opened is not None
        statement = opened["statement"]
        sources = {statement}
        # A scope-only seed can consist solely of the request and
        # acknowledgements. A user's own withheld assertion is stronger
        # evidence even when extraction made no memory of it.
        loose = run is not None and run.get("target_kind") == "scope"
        asked = statement.partition(" — ")[0]
        own: set[tuple[int, int]] = set()
        named = tie_of(statement)
        pieces: set[str] = set()
        # Pieces of a quote that says every word of the statement, or of what was asked where the
        # statement is the request with its answer. They hold no other spelling of the value.
        told: set[str] = set()
        # A scoped forget may have cut only the requested detail out of
        # a longer assertion. Only an actual cut covering the statement
        # warrants withholding the rest of that assertion on a later Add.
        words = clause_words(statement)
        answer = token_seq(statement.partition(" — ")[2])
        stated = clause_words(statement.partition(" — ")[0]) if answer else words
        whole = False
        copies: dict[str, list[tuple[int, int]]] = {}
        for row in writer.get_rows("evidence", stone["source_evidence_ids"]):
            if row is None or row["scope_id"] != scope:
                continue
            for span in row["withheld_spans"]:
                if span["run_id"] == stone["forget_run_id"]:
                    raw = original_text(writer, row).encode()
                    base = row["byte_start"]
                    quote = raw[span["byte_start"] - base:span["byte_end"] - base].decode()
                    if loose and row.get("role") == MESSAGE_ROLE_USER and asserts(quote):
                        # The parser can leave an indirect instruction in
                        # the cut. Only one message containing the request
                        # as a complement can be the instruction itself.
                        own.add((row["ingested_commit_seq"], row["ordinal"]))
                        loose = len(own) == 1 and not (
                            user_verb(quote) or asserts_personal_fact(quote)) and any(
                            token_seq(quote[:start])
                            for start, _ in occurrences(folded(asked), quote))
                    if len(quote.encode()) < len(raw):
                        start = len(raw[:span["byte_start"] - base].decode())
                        copies.setdefault(raw.decode(), []).append((start, start + len(quote)))
                    if answer and token_seq(quote) == answer:
                        # Projection.claim includes the question for matching
                        # at forget time. Its topic is still a readable fact.
                        sources.discard(statement)
                        sources.add(quote)
                        continue
                    quoted = clause_words(quote)
                    whole |= bool(words) and words <= quoted
                    complete = bool(stated) and stated <= quoted
                    if complete and words <= quoted and len(clauses(quote, min_terms=0)) > 1:
                        # A conjunction may join two objects of one verb.
                        # Keep the original cut on a literal repeat, but
                        # never carry a separate assertion along with it.
                        for i, text in old:
                            for a, b in occurrences(folded(quote), text):
                                if words == quoted:
                                    found.setdefault(i, []).append((a, b))
                                else:
                                    found.setdefault(i, []).extend(
                                        (a + left, a + right)
                                        for left, right in sentence_ranges(statement, text[a:b]))
                    for piece in related_quote(statement, quote):
                        if named and occurrences(named[0], piece):
                            for i, text in old:
                                found.setdefault(i, []).extend(occurrences(folded(piece), text))
                        else:
                            pieces.add(piece)
                            if complete:
                                told.add(piece)
        for i, text in old:
            # On the identical source the recorded cut is exact. Matching the whole
            # former statement again can hide values the person explicitly kept.
            if not whole and text in copies:
                found.setdefault(i, []).extend(copies[text])
                continue
            if forms and different_action(forms, statement, text):
                continue
            translated = list(translated_ranges([(forms, statement)], text)) if forms else []
            hits = [(start, end) for source in sources
                    for start, end in sentence_ranges(source, text)
                    if not loose or _scope_hit(source, text, start, end, complete=True)]
            # A cut can also hold an ordinary word of its sentence ("Please"), which
            # tells nothing of the fact wherever it recurs.
            repeated: list[tuple[int, int]] = []
            for piece in pieces:
                candidates = [(start, end) for start, end in sentence_ranges(piece, text)
                              if not _ordinary(text[start:end]) and not (
                                  piece in told and _opens(piece, text[start:end], statement))
                              and (not loose or _scope_hit(piece, text, start, end, complete=(
                                  piece in told or not clause_words(piece) <= words)))]
                hits.extend(candidates)
                if candidates and not loose:
                    repeated.extend(_quoted_repeats(statement, piece, text, candidates))
            if hits:
                hits = list(_bound_hits(statement, text, hits, loose=loose, sources=sources,
                                        told=told))
                hits.extend(repeated)
            if not hits and not translated:
                continue
            ranges = found.setdefault(i, [])
            ranges.extend(hits)
            ranges.extend(translated)
            if whole:
                for start, end in _assertions(statement, text, hits, translated):
                    ranges.append((start, end))
                    if asserts(text[start:end]):
                        reviews[i, start, end] = statement_digest(statement)
    for i, ranges in found.items():
        if not ranges:
            continue
        text = request.messages[i].content
        offsets = [0]
        for char in text:
            offsets.append(offsets[-1] + len(char.encode()))
        merged: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if merged:
                low, high = merged[-1]
                # Keep adjacent decisions separate in unspaced scripts.
                if start < high or (start == high and (i, low, high) not in reviews
                                    and (i, start, end) not in reviews):
                    merged.pop()
                    start, end = low, max(end, high)
            merged.append((start, end))
        result.ranges[i] = [(offsets[start], offsets[end]) for start, end in merged]
        for start, end in merged:
            if (digest := reviews.get((i, start, end))) is not None:
                result.reviews[i, offsets[start], offsets[end]] = digest
    return result
