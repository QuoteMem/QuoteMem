"""Rewording by span substitution, never by generation.

A kept memory's exact recorded spans are left out or replaced with placeholders from the
closed table (`forget.placeholders`). Nothing else changes, so a reworded statement can only
be the original less an identity or a value: it cannot assert a new fact. The Writer recomputes
the substitution from the recorded spans (`substituted`) and admits the rewording only when it
is equal.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from quotemem.core.statement import canonical_statement, token_seq
from quotemem.forget.placeholders import DROP, PlaceholderKey, language_of, placeholder


@dataclass(frozen=True, slots=True)
class Replace:
    """One statement span (character offsets) and the placeholder that replaces it."""

    start: int
    end: int
    key: PlaceholderKey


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


def substituted(statement: str, replaced: Sequence[Replace]) -> str | None:
    """``statement`` with each span replaced by its placeholder, in the statement's language
    (`language_of`); None when a span is empty, out of range or overlaps another, a key is
    unknown, or nothing would change."""
    language = language_of(statement)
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
