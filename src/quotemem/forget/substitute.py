"""Rewording by span substitution, never by generation.

A kept memory that showed a forgotten name, tie or value is reworded by replacing exact
recorded spans of its statement with placeholders from the closed table
(`forget.placeholders`). Nothing else changes, so a reworded statement can only be the
original less an identity or a value: it cannot assert a new fact. The Writer recomputes
the substitution from the recorded spans and admits the rewording only when it is equal
(`check_equal`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from quotemem.core.statement import canonical_statement, token_seq
from quotemem.forget.placeholders import DROP, Language, PlaceholderKey, language_of, placeholder


@dataclass(frozen=True, slots=True)
class Replace:
    """One statement span (character offsets) and the placeholder that replaces it."""

    start: int
    end: int
    key: PlaceholderKey


@dataclass(frozen=True, slots=True)
class Substitution:
    """A reworded statement and how it was made.

    Attributes:
        memory_id: The memory reworded.
        revision_id: The revision whose statement was read.
        replaced: The replaced spans, in order.
        language: The placeholders' language.
        statement: The reworded statement.
    """

    memory_id: str
    revision_id: str
    replaced: tuple[Replace, ...]
    language: Language
    statement: str


def deletion(start: int, end: int) -> tuple[tuple[int, int, str], ...]:
    """A single span left out, in the form carried by a forget rewording."""
    return ((start, end, DROP),)


def deletes_span(original: str, kept: str, spans: Sequence[tuple[int, int, str]] | None) -> bool:
    """Whether the only change is deletion of exactly the recorded span."""
    if not spans or len(spans) != 1:
        return False
    start, end, key = spans[0]
    if (not 0 < start < end <= len(original)
            or substituted(original, [Replace(start, end, key)]) != kept
            or kept != original[:start] + original[end:] or token_seq(original[end:])):
        return False
    prefix = token_seq(original[:start])
    aside = token_seq(original[start:end])
    return bool(prefix and aside and prefix[-1] == aside[-1])


def substituted(statement: str, replaced: Sequence[Replace],
                language: Language | None = None) -> str | None:
    """``statement`` with each span replaced by its placeholder, in ``language`` (by default
    `language_of` the statement); None when a span is empty, out of range or overlaps
    another, a key is unknown, or nothing would change."""
    language = language or language_of(statement)
    ordered = sorted(replaced, key=lambda item: (item.start, item.end))
    parts: list[str] = []
    cursor = 0
    for item in ordered:
        if not cursor <= item.start < item.end <= len(statement):
            return None
        text = placeholder(item.key, language)
        if text is None:
            return None
        parts += [statement[cursor:item.start], text]
        cursor = item.end
    parts.append(statement[cursor:])
    try:
        # Whitespace a dropped span leaves is collapsed as every stored statement's is.
        result = canonical_statement("".join(parts))
    except ValueError:
        return None
    return None if not ordered or result == canonical_statement(statement) else result


def reword(memory_id: str, revision_id: str, statement: str, replaced: Sequence[Replace],
           language: Language | None = None) -> Substitution | None:
    """The substitution of a memory's statement; None when it cannot be made (`substituted`):
    the memory is then offered, never reworded."""
    result = substituted(statement, replaced, language)
    if result is None:
        return None
    return Substitution(memory_id, revision_id,
                        tuple(sorted(replaced, key=lambda item: (item.start, item.end))),
                        language or language_of(statement), result)


def check_equal(statement: str, substitution: Substitution) -> bool:
    """The Writer's admission of a rewording: recomputing the substitution from the
    statement it read gives exactly the reworded statement."""
    return substituted(statement, substitution.replaced,
                       substitution.language) == substitution.statement


def hybrid(statement: str, planned: str, mentions: Sequence[tuple[str, int, int, bool]],
           key_of: Callable[[str], PlaceholderKey]) -> tuple[str, tuple[Replace, ...]] | None:
    """The span substitution of a rewording another planner made of ``statement``.

    ``planned`` is that planner's new statement; ``mentions`` are the statement's recorded
    mentions (entity, start, end, confirmed). The mentions ``planned`` no longer shows are the
    ones it left out. The substitution replaces exactly those spans with their entity's
    placeholder (``key_of``), and is made only when every left-out mention is confirmed and
    every word ``planned`` left out lies inside those spans; otherwise None, and the other
    planner's rewording stands. The result never holds a word that is not in ``statement``
    or the placeholder table."""
    dropped = [(entity, start, end) for entity, start, end, _ in mentions
               if statement[start:end] not in planned]
    if not dropped or not all(ok for _, start, end, ok in mentions
                              if statement[start:end] not in planned):
        return None
    removed = Counter(token_seq(statement)) - Counter(token_seq(planned))
    covered = Counter(token_seq(" ".join(statement[start:end] for _, start, end in dropped)))
    if removed - covered:
        return None
    replaced = tuple(sorted({Replace(start, end, key_of(entity))
                             for entity, start, end in dropped},
                            key=lambda item: (item.start, item.end)))
    text = substituted(statement, replaced)
    return None if text is None else (text, replaced)
