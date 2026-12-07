"""A message's UTC offset and the sender's clock it gives.

A source time is an instant in Unix milliseconds. A message may also state its
sender's UTC offset in minutes (480 eight hours east of UTC, -300 five hours
west). The sender's clock is the source time plus that offset, read as if it
were UTC: its calendar day, month and year are the sender's own. Calendar
windows and the dates shown for a message are read on that clock. A message
without an offset, or with offset 0, is read in UTC.

A stored window bound has one of two meanings. An HOUR bound is an instant. A
DAY, MONTH or YEAR bound is a calendar date written on the calendar coded as
UTC, and the window's anchor records the offset it was read in: the instant it
stands for is the sender's midnight, the offset earlier (`window_instant`).
"""

from __future__ import annotations

from typing import Final

MINUTE_MS: Final = 60_000
MAX_UTC_OFFSET_MINUTES: Final = 1080
"""The widest offset admitted: 18 hours either side of UTC."""


def valid_utc_offset(value: object) -> bool:
    """Whether ``value`` is an integer offset within 18 hours of UTC."""
    return type(value) is int and -MAX_UTC_OFFSET_MINUTES <= value <= MAX_UTC_OFFSET_MINUTES


def wall_clock(source_time: int, utc_offset_minutes: int | None) -> int:
    """The sender's clock at ``source_time``, coded as UTC as calendar windows are.

    Args:
        source_time: The instant, in Unix milliseconds.
        utc_offset_minutes: The sender's offset, or None when the message states none.

    Returns:
        ``source_time`` moved by the offset; unchanged without one.
    """
    return source_time + (utc_offset_minutes or 0) * MINUTE_MS


def window_instant(value: int, granularity: str, utc_offset_minutes: int | None) -> int:
    """The instant a stored window bound stands for, to compare with other instants.

    Args:
        value: The stored bound, in Unix milliseconds.
        granularity: The window's granularity.
        utc_offset_minutes: The offset the window was read in (its anchor's), or None.

    Returns:
        An HOUR bound unchanged; a DAY, MONTH or YEAR bound moved back by the offset,
        to the sender's midnight it stands for.
    """
    return value if granularity == "HOUR" else value - (utc_offset_minutes or 0) * MINUTE_MS


def window_label(value: int, granularity: str, utc_offset_minutes: int | None) -> int:
    """A stored window bound on the sender's calendar, to show its date.

    Args:
        value: The stored bound, in Unix milliseconds.
        granularity: The window's granularity.
        utc_offset_minutes: The offset the window was read in (its anchor's), or None.

    Returns:
        An HOUR bound, an instant, moved to the sender's clock; a DAY, MONTH or YEAR
        bound unchanged, as it is written on that calendar already.
    """
    return wall_clock(value, utc_offset_minutes) if granularity == "HOUR" else value
