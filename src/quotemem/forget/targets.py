"""Resolve explicitly requested short values to taken source spans."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from quotemem.forget_kernel.views import (
    SEPARATOR,
    View,
    ViewText,
    apply,
    is_cased_letter,
    is_mark,
)

__all__ = ["TargetSource", "TargetValue", "resolve_targets", "short_value_spans"]


@dataclass(frozen=True, slots=True)
class TargetSource:
    """A taken source slice with its starting UTF-8 byte offset in the source."""

    source_ref: str
    byte_start: int
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TargetValue:
    """Three normalized digits bound to a half-open UTF-8 source byte range."""

    source_ref: str
    byte_start: int
    byte_end: int
    digits: str = field(repr=False)


def _mapped_runs(view: ViewText) -> Iterator[tuple[str, int, int]]:
    offset = 0
    for value in view.text.split(SEPARATOR):
        if value:
            end = offset + len(value)
            start_char, end_char = view.raw_span(offset, end)
            yield value, start_char, end_char
            offset = end + len(SEPARATOR)


def _touches_cased_letter(folded: ViewText, start: int, end: int) -> bool:
    left = bisect_left(folded.starts, start) - 1
    while left >= 0 and is_mark(folded.text[left]):
        left -= 1
    right = bisect_left(folded.starts, end)
    # Include the mapped span because one raw character can fold into several characters.
    return any(is_cased_letter(char) for char in folded.text[max(left, 0):right + 1])


def short_value_spans(
    text: str, wanted: set[str] | None = None, *, width: int = 3,
) -> Iterator[tuple[str, int, int]]:
    """Read whole fixed-width values and their source character bounds."""
    folded, digits = apply(text, (View.FOLD, View.DIGITS))
    candidates = [
        (value, start, end)
        for value, start, end in _mapped_runs(digits)
        if len(value) == width and (wanted is None or value in wanted)
        and not _touches_cased_letter(folded, start, end)
    ]
    if not candidates:
        return
    (numeric,) = apply(text, (View.NUMERIC,))
    contexts = list(_mapped_runs(numeric))
    for value, start, end in candidates:
        # Numeric dates contain a hyphen. An amount can also contain a digit run as a
        # proper part, such as the final group of a comma-separated number.
        if not any(
            left < end and start < right and ("-" in reading or left < start or end < right)
            for reading, left, right in contexts
        ):
            yield value, start, end


def resolve_targets(
    requests: Sequence[str], sources: Iterable[TargetSource],
) -> tuple[TargetValue, ...]:
    """Ground explicitly written three-digit values in the given taken sources.

    Args:
        requests (Sequence[str]): Settled asked text.
        sources (Iterable[TargetSource]): Taken source slices with their byte origins.

    Returns:
        tuple[TargetValue, ...]: Distinct matching occurrences in source input order,
            then reading order within each source.
    """
    asked = {value for request in requests for value, _, _ in short_value_spans(request)}
    if not asked:
        return ()

    targets: dict[TargetValue, None] = {}
    for source in sources:
        matches = list(short_value_spans(source.text, asked))
        if not matches:
            continue
        offsets = [source.byte_start]
        for char in source.text:
            offsets.append(offsets[-1] + len(char.encode("utf-8")))
        for value, start, end in matches:
            targets[TargetValue(source.source_ref, offsets[start], offsets[end], value)] = None
    return tuple(targets)
