"""Find a plan's needles in rows, in every view, with one automaton per view.

A needle with digits and no letter (a phone, a card, a date) is read by the ``digits`` view and
not the ``skeleton`` view; in any view its hit is general when a digit touches it.

Which needles a view reads:
- ``raw``: every needle as written. ``fold``, ``decoded``, ``b64``: every needle folded.
- ``skeleton``: strict needles of at least 8 skeleton characters, and name rows.
- ``digits``: needles with at least 4 digits and no other letter.
- ``hanfold``: needles whose folded text changes under ``hanfold``.
- ``numeric``: needles of type amount or date, as canonical values.

A ``digits`` hit counts as the needle's class only when it equals a whole joined run; a partial
run is general. A ``numeric`` hit must equal a whole value; the month-day of a dated needle is
general.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from quotemem.forget_kernel.api import Hit, Needle, NeedleClass, NeedleKind, Surface, ValueType
from quotemem.forget_kernel.automaton import Automaton, build
from quotemem.forget_kernel.surfaces import Row
from quotemem.forget_kernel.views import (
    SEPARATOR,
    VIEW_NAMES,
    View,
    ViewText,
    apply,
    digit_value,
    fold,
    hanfold_text,
    is_letter_number,
    numeric_values,
    skeleton_text,
    view_text,
)

MIN_SKELETON: Final = 8
MIN_DIGITS: Final = 4
FIND_LIMIT: Final = 64
"""Up to this many needle texts in a view a scan finds each with ``str.find``; above it, with
the view's automaton."""
ALIGNED: Final[frozenset[View]] = frozenset({View.DIGITS, View.NUMERIC})
_S, _G = NeedleClass.S, NeedleClass.G
_DASH: Final = "-"


@dataclass(frozen=True, slots=True)
class _Entry:
    needle_id: str
    needle_class: NeedleClass
    numeric_only: bool
    span: bool


def _digits_needle(text: str) -> str | None:
    if any(is_letter_number(char) and digit_value(char) is None for char in text):
        return None
    joined = "".join(str(digit_value(char)) for char in text if digit_value(char) is not None)
    return joined if len(joined) >= MIN_DIGITS else None


def view_needles(needle: Needle) -> dict[View, list[tuple[str, NeedleClass]]]:
    """The texts one needle is looked for under in each view, with the class of a hit."""
    folded = fold(needle.text).strip(" ")
    own = needle.needle_class
    found: dict[View, list[tuple[str, NeedleClass]]] = {
        View.RAW: [(needle.text, own)],
        View.FOLD: [(folded, own)],
        View.DECODED: [(folded, own)],
        View.B64: [(folded, own)],
    }
    digits = _digits_needle(folded)
    if digits is not None:
        found[View.DIGITS] = [(digits, own)]
    skeleton = skeleton_text(needle.text)
    if digits is None and ((own is _S and len(skeleton) >= MIN_SKELETON) or (
            needle.kind is NeedleKind.NAME and skeleton)):
        found[View.SKELETON] = [(skeleton, own)]
    hanfolded = hanfold_text(needle.text).strip(" ")
    if hanfolded != folded:
        found[View.HANFOLD] = [(hanfolded, own)]
    if needle.value_type is not ValueType.TEXT:
        values = numeric_values(needle.text)
        if needle.value_type is ValueType.DATE:
            found[View.NUMERIC] = [(value, own if value.count(_DASH) == 2 else _G)
                                for value in values]
        else:
            found[View.NUMERIC] = [(value, own if len(values) == 1 else _G) for value in values]
    return found


class Matcher:
    """The automata of one needle set, one per view."""

    def __init__(self, needles: Sequence[Needle], *, map_g: bool = True) -> None:
        self.map_g = map_g
        self.needles = {needle.id: needle for needle in needles}
        pairs: dict[View, list[tuple[str, str]]] = {name: [] for name in VIEW_NAMES}
        self._entries: dict[str, _Entry] = {}
        for needle in needles:
            numeric_only = _digits_needle(fold(needle.text)) is not None
            for view, texts in view_needles(needle).items():
                for index, (text, needle_class) in enumerate(texts):
                    if not text:
                        continue
                    key = f"{needle.id}#{view}#{index}"
                    self._entries[key] = _Entry(needle.id, needle_class, numeric_only,
                                                needle.kind is NeedleKind.SPAN)
                    pairs[view].append((key, text))
        self.pairs: dict[View, list[tuple[str, str]]] = {
            view: items for view, items in pairs.items() if items}
        self.automata: dict[View, Automaton] = {
            view: build(items) for view, items in self.pairs.items()
            if len(items) > FIND_LIMIT}

    def _find(self, view: View, text: str) -> list[tuple[int, int, str]]:
        """Every occurrence of the view's needle texts in ``text``."""
        automaton = self.automata.get(view)
        if automaton is not None:
            return list(automaton.find(text))
        found: list[tuple[int, int, str]] = []
        for key, needle in self.pairs[view]:
            start = text.find(needle)
            while start >= 0:
                found.append((start, start + len(needle), key))
                start = text.find(needle, start + 1)
        return found

    def scan(self, row: Row) -> list[Hit]:
        """Every hit on ``row``, one per needle and raw span (the strongest class kept). A
        general hit of a needle that is not a span is located only when ``map_g``; otherwise
        it is one hit per needle and row, at offset 0."""
        if not self.pairs or not row.text:
            return []
        best: dict[tuple[str, int, int], Hit] = {}
        for name in self.pairs:
            text = view_text(name, row.text)
            found = self._find(name, text)
            if not found:
                continue
            mapped: ViewText | None = None
            for start, end, key in found:
                entry = self._entries[key]
                needle_class = entry.needle_class
                whole = True
                if name in ALIGNED:
                    whole = _aligned(text, start, end)
                    if not whole and name is View.NUMERIC:
                        continue
                elif entry.numeric_only:
                    whole = not _digit_beside(text, start, end)
                if not whole:
                    needle_class = _G
                if needle_class is _G and not entry.span and not self.map_g:
                    raw_start = raw_end = 0
                else:
                    if mapped is None:
                        (mapped,) = apply(row.text, {name})
                    raw_start, raw_end = mapped.raw_span(start, end)
                hit = Hit.model_construct(
                    needle_id=entry.needle_id, needle_class=needle_class, surface=row.surface,
                    row_ref=row.ref_at(raw_start), row_seq=row.row_seq, view=name.value,
                    start=raw_start, end=raw_end, whole_run=whole)
                key_span = (entry.needle_id, raw_start, raw_end)
                known = best.get(key_span)
                if known is None or (known.needle_class is _G and needle_class is _S):
                    best[key_span] = hit
        return sorted(best.values(), key=lambda hit: (hit.start, hit.end, hit.needle_id))

    def scan_all(self, rows: Iterable[Row]) -> list[Hit]:
        """Every hit on every row."""
        return [hit for row in rows for hit in self.scan(row)]


def _digit_beside(text: str, start: int, end: int) -> bool:
    """Whether a digit touches the hit: it is then part of a longer number."""
    return (start > 0 and digit_value(text[start - 1]) is not None) or (
        end < len(text) and digit_value(text[end]) is not None)


def _aligned(text: str, start: int, end: int) -> bool:
    return (start == 0 or text[start - 1] == SEPARATOR) and (
        end == len(text) or text[end] == SEPARATOR)


Scanner = Callable[[Row], list[Hit]]
"""What a surface reader hands each row to."""


class Masker:
    """Replace every written form of chosen needles in a text. The needles' bytes stay
    inside; a caller names needles by id only."""

    def __init__(self, needles: Sequence[Needle]) -> None:
        self._matcher = Matcher(needles)

    def _spans(self, text: str, needle_ids: Iterable[str]) -> list[tuple[int, int]]:
        wanted = set(needle_ids)
        found = sorted((hit.start, hit.end) for hit in self._matcher.scan(
            Row(Surface.LOCAL, _MASK_REF, 0, text)) if hit.needle_id in wanted)
        merged: list[tuple[int, int]] = []
        for start, end in found:
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return merged

    def shows(self, text: str, needle_ids: Iterable[str]) -> bool:
        """Whether any view of ``text`` still holds one of the needles."""
        return bool(self._spans(text, needle_ids))

    def mask_labeled(self, text: str, asked: Iterable[str], asked_placeholder: str,
                     others: Iterable[str], other_placeholder: str) -> str:
        """``text`` with the ``asked`` needles as one placeholder and the ``others`` as
        another; a stretch holding both is written as the asked one."""
        asked_spans = self._spans(text, asked)
        spans = [(start, end, True) for start, end in asked_spans] + [
            (start, end, False) for start, end in self._spans(text, others)]
        merged: list[tuple[int, int, bool]] = []
        for start, end, is_asked in sorted(spans):
            if merged and start <= merged[-1][1]:
                low, high, was = merged[-1]
                merged[-1] = (low, max(high, end), was or is_asked)
            else:
                merged.append((start, end, is_asked))
        pieces: list[str] = []
        last = 0
        for start, end, is_asked in merged:
            pieces.extend((text[last:start], asked_placeholder if is_asked else other_placeholder))
            last = end
        pieces.append(text[last:])
        return "".join(pieces)

    def mask(self, text: str, needle_ids: Iterable[str], placeholder: str) -> str:
        """``text`` with each raw stretch holding one of the needles replaced."""
        pieces: list[str] = []
        last = 0
        for start, end in self._spans(text, needle_ids):
            pieces.extend((text[last:start], placeholder))
            last = end
        pieces.append(text[last:])
        return "".join(pieces)


_MASK_REF: Final = "masked-text"
