"""Keep an Add's withheld and filled bytes inside its independently located ranges."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, cast

from quotemem.store.readable_effect import remaining
from quotemem.store.withheld_bytes import merged_ranges

type Row = Mapping[str, Any]
type Range = tuple[int, int]


def valid_ranges(row: Row, ranges: Iterable[Range]) -> set[Range]:
    """Keep complete characters at absolute offsets in this part only."""
    raw = cast(str, row["text"]).encode()
    base = cast(int, row["byte_start"])
    return {(start, end) for start, end in ranges
            if 0 <= start - base < end - base <= len(raw)
            and raw[start - base] & 0xC0 != 0x80
            and (end - base == len(raw) or raw[end - base] & 0xC0 != 0x80)}


def within_mask(before: Row, after: Row, approved: Iterable[Range]) -> bool:
    """Check both the mask and every surviving byte, including a pending part."""
    # Validate the individual edges before merging. Adjacent intervals
    # could otherwise disguise a cut through one multibyte character.
    spans: set[Range] = {(span["byte_start"], span["byte_end"])
                         for span in after["withheld_spans"]}
    old, new = merged_ranges(before), merged_ranges(after)
    if (valid_ranges(before, spans) != spans or any(remaining(old, new))
            or any(remaining(new, [*old, *approved]))):
        return False
    raw = cast(str, before["text"]).encode()
    written = cast(str, after["text"]).encode()
    base = cast(int, before["byte_start"])
    return (base == after["byte_start"] and len(written) == len(raw)
            and after["byte_end"] == base + len(raw)
            and all(raw[lo - base:hi - base] == written[lo - base:hi - base]
                    for lo, hi in remaining([(base, base + len(raw))], new)))
