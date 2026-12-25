"""Read a one-turn answer to a numbered memory preview."""

from __future__ import annotations

from quotemem.core.forget_detail import choice_number


def parse_choice(text: str, count: int) -> tuple[int, ...] | None:
    """Read the entire reply against the size of an already displayed list.

    Positions are one-based, in reply order. Repeating a position selects
    it once. An explicit cancellation returns the empty tuple. Any other
    text, even a valid number followed by another instruction, returns None
    so the caller can lapse the choice and handle a new message normally.
    """
    if not 1 <= count <= 5:
        return None
    answer = _reply(text)
    if answer in ("none", "都不要", "算了"):
        return ()
    if answer in ("all", "全部"):
        return tuple(range(1, count + 1))
    positions = numbered_reply(text)
    if positions and all(1 <= n <= count for n in positions):
        return positions
    return None


def _reply(text: str) -> str:
    return text.strip().casefold().removesuffix(".").removesuffix("。").rstrip()


def numbered_reply(text: str) -> tuple[int, ...] | None:
    """Read positions without a list bound. A malformed number list has no positions."""
    answer = _reply(text)
    # Keep empty fields so an unfinished or malformed list cannot select a subset.
    fields = answer.replace("，", ",").replace("、", ",").replace("和", ",")
    fields = fields.replace("&", ",").replace(", and ", ",").replace(" and ", ",")
    numbers: dict[int, None] = {}
    invalid = False
    for field in fields.split(","):
        if not field.strip():
            invalid = True
        for token in field.split():
            index = choice_number(token)
            if index is None:
                if not token.isdecimal():
                    return None
                invalid = True
                continue
            numbers[index] = None
    return () if invalid else tuple(numbers)
