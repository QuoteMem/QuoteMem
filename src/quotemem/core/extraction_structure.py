"""Where a text stands in a statement or a quote, by plain substring search on word boundaries."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Final

_UNSPACED: Final = ((0x0E00, 0x0EFF), (0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFF66, 0xFF9F),
                    (0x20000, 0x3FFFF))
"""Scripts written without spaces between words (Thai and Lao, CJK, kana): no word boundary."""


def _wordish(character: str) -> bool:
    """A letter or digit of a script that separates words with spaces."""
    if not character.isalnum():
        return False
    code = ord(character)
    return not any(low <= code <= high for low, high in _UNSPACED)


def _bounded(haystack: str, start: int, end: int) -> bool:
    text = haystack[start:end]
    before = start == 0 or not (_wordish(text[0]) and _wordish(haystack[start - 1]))
    after = end == len(haystack) or not (_wordish(text[-1]) and _wordish(haystack[end]))
    return before and after


@dataclass(frozen=True, slots=True)
class Located:
    """Where one text occurs in one haystack.

    Attributes:
        spans: Every occurrence on word boundaries, as half-open character offsets.
        reason: None when ``spans`` is not empty; otherwise ``not_found``, ``word_boundary``
            (every occurrence splits a word), ``case_only`` (found only ignoring case) or
            ``normalization`` (found only after NFC normalization).
    """

    spans: tuple[tuple[int, int], ...]
    reason: str | None


def locate(text: str, haystack: str) -> Located:
    """Find every occurrence of ``text`` in ``haystack`` by plain substring search.

    Args:
        text: The named text, as the reply gave it.
        haystack: A statement or a quote.

    Returns:
        Located: The occurrences on word boundaries, or the reason there is none.
    """
    if not text:
        return Located((), "not_found")
    spans: list[tuple[int, int]] = []
    raw = 0
    start = haystack.find(text)
    while start != -1:
        raw += 1
        end = start + len(text)
        if _bounded(haystack, start, end):
            spans.append((start, end))
        start = haystack.find(text, start + 1)
    if spans:
        return Located(tuple(spans), None)
    if raw:
        return Located((), "word_boundary")
    if text.casefold() in haystack.casefold():
        return Located((), "case_only")
    if unicodedata.normalize("NFC", text) in unicodedata.normalize("NFC", haystack):
        return Located((), "normalization")
    return Located((), "not_found")
