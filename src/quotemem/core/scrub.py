"""The stored form of the bytes a forget withholds in an Evidence part.

Two rules change withheld bytes, and they do different jobs:

- ``scrub_text`` writes the stored bytes. Once a forget's final scan passes, the part's text
  keeps each withheld character only as a fixed one of the same kind and the same UTF-8
  length (``filler``): whitespace and punctuation stay, a letter or digit becomes ``x`` (or a
  letter of the same length), an ideograph becomes an ideograph, and so on. The part keeps
  its length, its byte offsets, its character boundaries, its word starts
  (``ingestion.sources.word_starts``) and its sentence ends, so word counts and cut points
  read from it stay as they were. The original bytes are kept sealed under the store's key
  (``store.withheld_bytes``), for the forget code that reads them.
- ``core.forget_remainder.readable_text`` renders. It replaces every withheld byte by a space
  for what is shown, searched and embedded, and keeps nothing of them.

``readable_text`` overwrites exactly the bytes ``scrub_text`` changes, so the two compose:
``readable_text(scrub_text(text, ...), ...) == readable_text(text, ...)``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from functools import cache
from typing import Final

_FILLERS: Final = {
    "mark": ("\u0300", "\u20d0", "\U0001d165"),
    "ideograph": ("\u3400", "\U00020000"),
    "unspaced": ("\u0e01", "\U00011700"),
    "ordinary": ("x", "\u00e6", "\u1e00", "\U00010400"),
    "other": ("^", "\u00ac", "\u25a0", "\U0001f000"),
}
"""The fill characters of each kind, one for each UTF-8 length the kind has."""


def kind_of(char: str) -> str:
    """The kind of a character, as word starts and sentence cuts tell them apart: ``space``,
    ``punctuation`` (Unicode category P), ``mark`` (category M), ``ideograph``, ``unspaced``
    (a letter of a script written without spaces), ``ordinary`` (any other letter or digit)
    or ``other`` (a symbol, an emoji, a format character)."""
    if char.isspace():
        return "space"
    category = unicodedata.category(char)[0]
    if category == "P":
        return "punctuation"
    if category == "M":
        return "mark"
    if char.isalnum():
        unspaced, ideograph = _word_rules()
        if ideograph(char):
            return "ideograph"
        if unspaced.match(char) is not None:
            return "unspaced"
        return "ordinary"
    return "other"


@cache
def _word_rules() -> tuple[re.Pattern[str], Callable[[str], bool]]:
    """The word rules of ``ingestion.sources.word_starts``, read once."""
    from quotemem.ingestion import sources

    return sources._UNSPACED, sources._ideograph  # pyright: ignore[reportPrivateUsage]


@cache
def _table() -> dict[tuple[str, int], str]:
    return {(kind, len(char.encode("utf-8"))): char
            for kind, chars in _FILLERS.items() for char in chars}


def filler(char: str) -> str:
    """The character a withheld ``char`` is stored as: itself for whitespace and
    punctuation, else the fixed character of its kind and UTF-8 length."""
    kind = kind_of(char)
    if kind in {"space", "punctuation"}:
        return char
    return _table()[(kind, len(char.encode("utf-8")))]


def scrub_text(text: str, byte_start: int, ranges: Iterable[tuple[int, int]]) -> str:
    """A part's text with every character of the withheld ``ranges`` (message coordinates, on
    character boundaries) replaced by its ``filler``; every other byte stays. Filling a
    filled text again changes nothing."""
    raw = text.encode("utf-8")
    out = bytearray(raw)
    for start, end in ranges:
        low, high = start - byte_start, end - byte_start
        out[low:high] = "".join(filler(char) for char in raw[low:high].decode("utf-8")).encode()
    return out.decode("utf-8")
