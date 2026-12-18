"""Find a plan's needles in rows, in every view, with one automaton per view.

A needle with digits and no letter (a phone, a card, a date) is read by the ``digits`` view and
not the ``skeleton`` view; in any view its hit is general when a digit touches it.

Which needles a view reads:
- ``raw``: every needle as written. ``fold``, ``decoded``, ``b64``: every needle folded.
- ``skeleton``: strict needles of at least 8 skeleton characters, and name rows.
- ``digits``: needles with at least 4 digits and no other letter.
- ``hanfold``: needles whose folded text changes under ``hanfold``.
- ``numeric``: needles of type amount or date, as canonical values.

A ``digits`` hit counts as the needle's class on a whole joined run. A partial run gives
a general hit. Short codes use only ``digits`` and skip partial runs and hits touching
cased letters. A value that is only a group of a longer
number ("0471" of "020 7946 0471", `in_longer_number`) is a general hit. A ``numeric`` hit
must equal a whole value; the month-day of a dated needle is general.
"""

from __future__ import annotations

import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from quotemem.core.forget_reword import in_longer_number, is_code
from quotemem.forget.targets import short_value_spans
from quotemem.forget.written_amount import written_amount, written_amount_spans
from quotemem.forget_kernel.api import Hit, Needle, NeedleClass, NeedleKind, ValueType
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
    fold_mapped,
    hanfold_text,
    is_cased_letter,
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
    name: bool = False
    short_code: bool = False
    currency_span: bool = False
    code: bool = False
    number: bool = False
    """A numeric value or withheld span subject to whole-number comparison."""


def _digits_needle(text: str) -> str | None:
    if any(is_letter_number(char) and digit_value(char) is None for char in text):
        return None
    joined = "".join(str(digit_value(char)) for char in text if digit_value(char) is not None)
    return joined if len(joined) >= MIN_DIGITS else None


def view_needles(needle: Needle) -> dict[View, list[tuple[str, NeedleClass]]]:
    """The texts one needle is looked for under in each view, with the class of a hit."""
    own = needle.needle_class
    if needle.value_type is ValueType.CURRENCY_AMOUNT:
        return {}  # The numeric matcher compares full, currency-anchored keys.
    if needle.value_type is ValueType.SHORT_CODE:
        return {View.DIGITS: [(needle.text, own)]}
    folded = fold(needle.text).strip(" ")
    found: dict[View, list[tuple[str, NeedleClass]]] = {
        View.RAW: [(needle.text, own)],
        View.FOLD: [(folded, own)],
        View.DECODED: [(folded, own)],
        View.B64: [(folded, own)],
    }
    if needle.kind is NeedleKind.SPAN and any(written_amount_spans(needle.text)):
        return found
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


class PossibleValue(Hit):
    """A strict value readable on one unresolved interpretation of the same run."""


def _number_view(text: str) -> ViewText:
    """One set of group boundaries for all views, retaining original offsets."""
    mapped = fold_mapped(text)
    grouped = "".join(str(value) if (value := digit_value(char)) is not None else
                      _DASH if unicodedata.category(char) == "Pd" else char
                      for char in mapped.text)
    return ViewText(mapped.name, grouped, mapped.starts, mapped.ends)


class Matcher:
    """The automata of one needle set, one per view."""

    def __init__(self, needles: Sequence[Needle], *, map_g: bool = True) -> None:
        self.map_g = map_g
        self.needles = {needle.id: needle for needle in needles}
        pairs: dict[View, list[tuple[str, str]]] = {name: [] for name in VIEW_NAMES}
        self._entries: dict[str, _Entry] = {}
        self._currency: dict[tuple[str, Decimal], list[Needle]] = {}
        for needle in needles:
            if needle.value_type is ValueType.CURRENCY_AMOUNT:
                amount = written_amount(needle.text, canonical_grouping=True)
                if amount is not None:
                    self._currency.setdefault(amount, []).append(needle)
                continue
            folded = fold(needle.text)
            digits = _digits_needle(folded)
            numeric_only = digits is not None
            valued = needle.kind in (NeedleKind.SPAN, NeedleKind.VALUE)
            code = not numeric_only and valued and is_code(folded)
            currency_span = needle.kind is NeedleKind.SPAN and any(
                written_amount_spans(needle.text))
            for view, texts in view_needles(needle).items():
                for index, (text, needle_class) in enumerate(texts):
                    if not text:
                        continue
                    key = f"{needle.id}#{view}#{index}"
                    self._entries[key] = _Entry(needle.id, needle_class, numeric_only,
                                                needle.kind is NeedleKind.SPAN,
                                                needle.kind is NeedleKind.NAME,
                                                needle.value_type is ValueType.SHORT_CODE,
                                                currency_span, code, valued and numeric_only)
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
        if not row.text:
            return []
        best: dict[tuple[str, int, int], Hit] = {}
        numbers: ViewText | None = None
        amount_spans = list(written_amount_spans(row.text)) if self._currency else None
        for start, end in amount_spans or ():
            amount = written_amount(row.text[start:end], canonical_grouping=True)
            matches = self._currency.get(amount) if amount is not None else None
            for needle in matches or ():
                best[needle.id, start, end] = Hit.model_construct(
                    needle_id=needle.id, needle_class=needle.needle_class, surface=row.surface,
                    row_ref=row.ref_at(start), row_seq=row.row_seq, view=View.NUMERIC.value,
                    start=start, end=end, whole_run=True)
        for name in self.pairs:
            text = view_text(name, row.text)
            found = self._find(name, text)
            if not found:
                continue
            mapped: ViewText | None = None
            short_spans: set[tuple[int, int]] | None = None
            for start, end, key in found:
                entry = self._entries[key]
                needle_class = entry.needle_class
                hit_type = Hit
                whole = True
                if name in ALIGNED:
                    whole = _aligned(text, start, end)
                    if not whole and (name is View.NUMERIC or entry.short_code):
                        continue
                elif entry.numeric_only:
                    whole = not _digit_beside(text, start, end)
                elif entry.code:
                    whole = not any(digit_value(char) is not None or is_cased_letter(char)
                                    for char in text[max(0, start - 1):start] + text[end:end + 1])
                elif entry.name:
                    whole = not _cased_beside(text, start, end)
                if not whole:
                    needle_class = _G
                if needle_class is _G and not (entry.span or entry.short_code or self.map_g):
                    raw_start = raw_end = 0
                else:
                    if mapped is None:
                        (mapped,) = apply(row.text, {name})
                    raw_start, raw_end = mapped.raw_span(start, end)
                    if whole and entry.number:
                        if numbers is None:
                            numbers = _number_view(row.text)
                        low = bisect_right(numbers.ends, raw_start)
                        high = bisect_left(numbers.starts, raw_end)
                        embedded = in_longer_number(numbers.text, low, high)
                        if embedded:
                            whole, needle_class = False, _G
                        elif embedded is None and needle_class is _S:
                            hit_type, needle_class = PossibleValue, _G
                    if entry.currency_span:
                        if amount_spans is None:
                            amount_spans = list(written_amount_spans(row.text))
                        if any(low < raw_start < high or low < raw_end < high
                               for low, high in amount_spans):
                            continue
                    if entry.short_code:
                        if short_spans is None:
                            if amount_spans is None:
                                amount_spans = list(written_amount_spans(row.text))
                            short_spans = {
                                (low, high) for _, low, high in short_value_spans(row.text)
                                if not any(a <= low and high <= b for a, b in amount_spans)
                            }
                        if (raw_start, raw_end) not in short_spans:
                            continue
                hit = hit_type.model_construct(
                    needle_id=entry.needle_id, needle_class=needle_class, surface=row.surface,
                    row_ref=row.ref_at(raw_start), row_seq=row.row_seq, view=name.value,
                    start=raw_start, end=raw_end, whole_run=whole)
                key_span = (entry.needle_id, raw_start, raw_end)
                known = best.get(key_span)
                if known is None or (known.needle_class is _G and (
                        needle_class is _S or isinstance(hit, PossibleValue))):
                    best[key_span] = hit
        return sorted(best.values(), key=lambda hit: (hit.start, hit.end, hit.needle_id))

    def scan_all(self, rows: Iterable[Row]) -> list[Hit]:
        """Every hit on every row."""
        return [hit for row in rows for hit in self.scan(row)]


def _digit_beside(text: str, start: int, end: int) -> bool:
    """Whether a digit touches the hit: it is then part of a longer number."""
    return (start > 0 and digit_value(text[start - 1]) is not None) or (
        end < len(text) and digit_value(text[end]) is not None)


def _cased_beside(text: str, start: int, end: int) -> bool:
    """Whether a cased letter (a script written with spaces between words) touches a name hit
    on a cased letter of its own: the name is then part of a longer word ("Iris" in "Irish").
    A name beside an uncased script (Han, Kana) is whole, as such text runs without spaces."""
    return (start > 0 and is_cased_letter(text[start]) and is_cased_letter(text[start - 1])) or (
        end < len(text) and is_cased_letter(text[end - 1]) and is_cased_letter(text[end]))


def _aligned(text: str, start: int, end: int) -> bool:
    return (start == 0 or text[start - 1] == SEPARATOR) and (
        end == len(text) or text[end] == SEPARATOR)


Scanner = Callable[[Row], list[Hit]]
"""What a surface reader hands each row to."""

