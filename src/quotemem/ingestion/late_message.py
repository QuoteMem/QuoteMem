"""Locate forgotten bytes in a late message before splitting it for providers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from quotemem.core.entities import USER
from quotemem.core.forget_left import value_candidates
from quotemem.core.forget_match import clauses, ties
from quotemem.core.forgotten_names import gives_name, kind_of, occurrences, tie_of
from quotemem.core.judge_structure import distinctive_words
from quotemem.core.privacy import fact_terms
from quotemem.core.readmission import is_readmission
from quotemem.core.recall_agent import sentences
from quotemem.core.statement import folded, own_token, token_seq
from quotemem.core.written_names import unaccented
from quotemem.forget_kernel.api import Surface
from quotemem.forget_kernel.matcher import Matcher
from quotemem.forget_kernel.needles import NeedleBuilder, text_values
from quotemem.forget_kernel.surfaces import Row
from quotemem.forget_kernel.views import SEPARATOR, View, apply, numeric_written
from quotemem.ingestion.resend_lexicon import asserts_personal_fact
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import after_action, value_phrases
from quotemem.store.indexed import TombstoneRows
from quotemem.store.withheld_bytes import opened_tombstones, original_text

if TYPE_CHECKING:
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


def _matches(source: str, text: str) -> Iterator[tuple[int, int]]:
    """Character ranges of known forms in one sentence, with its own subject."""
    # A relation later in the sentence may be the listener or the object.
    # Only a different leading subject in a single clause can clear the match.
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


def forgotten_ranges(writer: Writer, scope: str, request: AddRequestV1, received: int) -> Ranges:
    """Find byte ranges on whole messages, before the first embedding.

    Args:
        writer: The store receiving the Add.
        scope: The authenticated user's scope.
        request: Original request, unchanged for replay.
        received: Receipt time in milliseconds.

    Returns:
        Ranges: Message byte coordinates by ordinal.
    """
    if not writer.get_counter(f"tombstone_seq:{scope}"):
        return {}
    query = TombstoneRows(scope_kind="user", scope_id=scope)
    txn = TxnRows(writer, query.scope_kind, scope, 0, 0, "")
    found: Ranges = {}
    # Re-admission replaces the run and its receipt time after a forget
    # overtakes an acknowledged Add. The derived id survives a restart.
    queued = is_readmission(request.request_id)
    ahead = max(0, max((msg.timestamp or 0) - received for msg in request.messages))
    for stone in opened_tombstones(writer, txn.pages(query)):
        at = stone["created_at"]
        old = [(i, msg.content) for i, msg in enumerate(request.messages)
               if received <= at or msg.undated_import or (queued and msg.timestamp is None)
               or (msg.timestamp is not None and msg.timestamp - ahead <= at)]
        if not old:
            continue
        statement = stone["statement"]
        named = tie_of(statement)
        sources = {statement}
        for row in writer.get_rows("evidence", stone["source_evidence_ids"]):
            if row is None or row["scope_id"] != scope:
                continue
            for span in row["withheld_spans"]:
                if span["run_id"] == stone["forget_run_id"]:
                    raw = original_text(writer, row).encode()
                    base = row["byte_start"]
                    quote = raw[span["byte_start"] - base:span["byte_end"] - base].decode()
                    for piece in related_quote(statement, quote):
                        if named and occurrences(named[0], piece):
                            for i, text in old:
                                found.setdefault(i, []).extend(occurrences(folded(piece), text))
                        else:
                            sources.add(piece)
        for i, text in old:
            for source in sources:
                found.setdefault(i, []).extend(sentence_ranges(source, text))
    result: Ranges = {}
    for i, ranges in found.items():
        if not ranges:
            continue
        text = request.messages[i].content
        offsets = [0]
        for char in text:
            offsets.append(offsets[-1] + len(char.encode()))
        merged: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1]:
                start, end = merged[-1][0], max(end, merged.pop()[1])
            merged.append((start, end))
        result[i] = [(offsets[start], offsets[end]) for start, end in merged]
    return result
