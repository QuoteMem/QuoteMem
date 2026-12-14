"""Read a whole currency amount from its source form."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

from quotemem.core.forget_left import currency_anchors
from quotemem.forget_kernel.views import SEPARATOR, View, apply, is_cased_letter, numeric_written


def written_amount(form: str, *, canonical_grouping: bool = False) -> tuple[str, Decimal] | None:
    """Return the known currency and exact value of a whole written amount.

    Args:
        form: The exact source span containing the number and its currency anchor.
        canonical_grouping: Use the numeric matcher's grouping when it covers the entire number.

    Returns:
        A key that compares by currency and full decimal value. Return None when the
        currency is missing or unknown, the number is unparsed, or the punctuation
        supports multiple readings without a complete canonical grouping.
    """
    form = form.strip()
    for currency, start, end in currency_anchors(form):
        if start == 0:
            number = form[end:]
        elif end == len(form):
            number = form[:start]
        else:
            continue
        value = _amount_value(number.strip(), canonical_grouping=canonical_grouping)
        if value is not None:
            return currency, value
    return None


def _canonical_amount(number: str) -> Decimal | None:
    try:
        values = numeric_written(number)
    except ValueError:
        return None  # The canonical view limits conversion of long digit runs.
    if len(values) == 1:
        value, source = values[0]
        if source == number and value.isdecimal():
            return Decimal(value)
    return None


def _amount_value(number: str, *, canonical_grouping: bool) -> Decimal | None:
    if number.isdecimal():
        return Decimal(number)
    if "." not in number and "," not in number:
        return _canonical_amount(number)

    readings: list[Decimal] = []
    for decimal, grouping in ((".", ","), (",", ".")):
        whole, mark, fraction = number.rpartition(decimal)
        if mark and fraction.isdecimal():
            digits = _grouped_digits(whole, grouping)
            if digits is not None:
                readings.append(Decimal(f"{digits}.{fraction}"))
        grouped = _grouped_digits(number, grouping)
        if grouped is not None:
            readings.append(Decimal(grouped))
    if len(readings) == 1:
        return readings[0]
    if canonical_grouping and len(readings) > 1:
        canonical = _canonical_amount(number)
        if canonical in readings:
            return canonical
    return None


def _grouped_digits(number: str, grouping: str) -> str | None:
    """Keep every digit of a plain or regularly grouped integer."""
    first, *rest = number.split(grouping)
    if rest and (not 1 <= len(first) <= 3 or any(len(group) != 3 for group in rest)):
        return None
    digits = first + "".join(rest)
    return digits if digits.isdecimal() else None



def written_amount_spans(text: str) -> Iterator[tuple[int, int]]:
    """Locate complete currency forms, including forms with ambiguous punctuation."""
    anchors = {(start, end) for _, start, end in currency_anchors(text)}
    if not anchors:
        return
    prefixes = {end: start for start, end in anchors}
    suffixes = dict(anchors)
    prior: tuple[int, int] | None = None
    for start, end in _number_spans(text):
        if start and text[start - 1] in "+-−":
            start -= 1
        if ((start and is_cased_letter(text[start - 1]))
                or (end < len(text) and is_cased_letter(text[end]))):
            continue
        left, right = start, end
        while left and text[left - 1].isspace():
            left -= 1
        while right < len(text) and text[right].isspace():
            right += 1
        low, high = prefixes.get(left, start), suffixes.get(right, end)
        if low != start or high != end:
            if low and text[low - 1] in "+-−":
                low -= 1
            if prior is not None and low < prior[1]:
                prior = prior[0], max(prior[1], high)
            else:
                if prior is not None:
                    yield prior
                prior = low, high
    if prior is not None:
        yield prior


def _number_spans(text: str) -> Iterator[tuple[int, int]]:
    """Join numeric-view fragments across punctuation inside the same written number."""
    try:
        (view,) = apply(text, (View.NUMERIC,))
    except ValueError:
        return
    offset = 0
    start = end = 0
    for value in view.text.split(SEPARATOR):
        if not value:
            break
        low, high = view.raw_span(offset, offset + len(value))
        offset += len(value) + len(SEPARATOR)
        gap = text[end:low]
        joined = gap and (all(char in ".," for char in gap)
                          or gap.isspace() and "\n" not in gap and "\r" not in gap)
        if end and (low <= end or (
            joined and text[end - 1].isdecimal() and text[low].isdecimal()
        )):
            end = max(end, high)
        else:
            if end:
                yield start, end
            start, end = low, high
    if end:
        yield start, end
