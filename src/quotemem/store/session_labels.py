"""Local forgotten-value checks for chat history and free-form session labels."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from quotemem.core.statement import own_token, token_seq
from quotemem.store.withheld_bytes import opened_tombstones, original_rows

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.store.writer import Writer


def history_wordings(writer: Writer, scope_id: str,
                       stones: Sequence[Mapping[str, Any]]) -> set[str]:
    """The phrases actually withheld in this scope by each source's own forget.

    A stored statement can use different words from its quote. Keep the link
    from source to run so a second fact in the same message stays separate.
    """
    runs: dict[str, set[str]] = {}
    for stone in stones:
        for source in stone["source_evidence_ids"]:
            runs.setdefault(source, set()).add(stone["forget_run_id"])
    if not runs:
        return set()
    active = (scope_id, "active")
    rows = (row for row in writer.get_rows("evidence", list(runs))
            if row is not None and (row["scope_id"], row["state"]) == active)
    phrases: set[str] = set()
    for row in original_rows(writer, rows):
        raw = row["text"].encode("utf-8")
        base = row["byte_start"]
        for span in row.get("withheld_spans") or ():
            if span["run_id"] in runs[row["object_id"]]:
                phrase = raw[span["byte_start"] - base:span["byte_end"] - base].decode()
                # Splitting a shared citation can leave a separator in a
                # range of its own. It is not a value to remove on other turns.
                if token_seq(phrase):
                    phrases.add(phrase.strip())
    return phrases


def _quoted_values(phrase: str) -> set[str]:
    """Distinct values a source may spell differently from its saved fact.

    Read names in the value position, never an arbitrary capital at the
    start of a sentence. For scripts the store indexes in adjacent pairs,
    require the whole value in one run. A shared pair is too little.
    """
    from quotemem.core.forget_reword import codes_of, forgotten_values
    from quotemem.core.forgotten_names import names_of
    from quotemem.store.forget_admission import value_phrases, value_terms

    values = set(names_of(phrase))
    values.update(codes_of(phrase))
    for part in value_phrases(phrase):
        values.update(forgotten_values(part, [phrase]))
    if not phrase.isascii():
        terms = value_terms(phrase)
        if terms and all(len(term) == 2 and own_token(term) for term in terms):
            positions = [i for i in range(len(phrase)) if phrase[i:i + 2] in terms]
            if positions and positions[-1] - positions[0] + 1 == len(positions):
                run = phrase[positions[0]:positions[-1] + 2]
                if frozenset(run[i:i + 2] for i in range(len(run) - 1)) == terms:
                    values.add(run)
    return values


def _values(stones: Iterable[Mapping[str, Any]]) -> set[str]:
    """Values of saved statements shared by the history and title projections."""
    from quotemem.core.forget_reword import codes_of, forgotten_values
    from quotemem.core.forgotten_names import names_of
    from quotemem.forget_kernel.needles import short_values, text_values
    from quotemem.store.forget_admission import value_phrases

    values: set[str] = set()
    for stone in stones:
        statement = str(stone["statement"])
        values.update(forgotten_values(statement, [statement]))
        values.update(names_of(statement))
        values.update(value_phrases(statement))
        values.update(codes_of(statement))
        values.update(short_values(stone))
        values.update(value for _, value in text_values(statement))
    return values


def history_forms(stones: Iterable[Mapping[str, Any]],
                  wordings: Iterable[str]) -> list[re.Pattern[str]]:
    """Patterns for values in saved statements and their actual source wordings."""
    from quotemem.core.forget_reword import value_pattern

    values = _values(stones)
    forms = [value_pattern(value) for value in values if token_seq(value)]
    # Do not enlarge an existing mask to cover the rest of a sentence.
    extra: set[str] = set()
    for phrase in wordings:
        if phrase and not any(form.search(phrase) for form in forms):
            extra.add(phrase)
        extra.update(_quoted_values(phrase))
    forms.extend(value_pattern(value) for value in extra - values if token_seq(value))
    return forms


def _fold(text: str) -> str:
    return "".join(token_seq(text)).replace("_", "")


def _label_values(stones: Sequence[Mapping[str, Any]], wordings: set[str]) -> set[str]:
    """Use the terminal run of value terms for scripts without word boundaries.

    A spoken name can follow a naming verb within that run. A prefix immediately
    before a number names its field, so match the number instead of the prefix.
    """
    from quotemem.core.forgotten_names import gives_name
    from quotemem.forget_kernel.views import digit_value
    from quotemem.store.forget_admission import value_terms

    phrases = wordings | {str(stone["statement"]) for stone in stones}
    found = {_fold(part) for part in _values(stones)}
    for phrase in phrases:
        text = _fold(phrase)
        found.add(text)
        if not any(own_token(token) for token in token_seq(phrase)):
            if phrase in wordings:
                found.update(_fold(value) for value in _quoted_values(phrase))
            continue
        if text and digit_value(text[-1]) is not None:
            start = len(text) - 1
            while start and digit_value(text[start - 1]) is not None:
                start -= 1
            found.discard(text[:start])
            found.add(text[start:])
            continue
        terms = value_terms(phrase)
        start = len(text) - 1
        while start and text[start - 1:start + 1] in terms:
            start -= 1
        if start < len(text) - 1:
            run = text[start:]
            found.add(next((run[i:] for i in range(1, len(run) - 1)
                            if gives_name(phrase, run[i:])), run))
    return found - {""}


def session_labels(scope_id: str, stones: Sequence[Mapping[str, Any]],
                   wordings: set[str]) -> Callable[[str], str | None]:
    """Keep or suppress a whole label, including a request ID derived from a title.

    A tool can join the words of a title or replace spaces with punctuation. Include
    whole source phrases, even when the saved statement paraphrases them.
    """
    from quotemem.store.forgotten_needles import AddMode, TextRole, TextUnit, port

    whole = _label_values(stones, wordings)

    def shown(label: str) -> str | None:
        if port().char_ranges(scope_id, TextUnit("", label, TextRole.TOOL), AddMode.AGENT):
            return None
        joined = _fold(label)
        return None if any(value in joined for value in whole) else label

    return shown


def stored_labels(writer: Writer, scope: ScopeV1, *, pending: bool) -> Callable[[str], str | None]:
    """Withhold every label until an accepted forget has located its sources."""
    if pending:
        return lambda _: None
    rows = writer.indexed_reader().history_tombstones(scope)
    return session_labels(scope.scope_id, list(opened_tombstones(writer, rows)),
                          history_wordings(writer, scope.scope_id, rows))
