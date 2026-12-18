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
    answer = text.strip().casefold().removesuffix(".").removesuffix("。").rstrip()
    if answer in ("none", "都不要", "算了"):
        return ()
    if answer in ("all", "全部"):
        return tuple(range(1, count + 1))
    # Keep empty fields so an unfinished or malformed list cannot select a subset.
    fields = answer.replace("，", ",").replace("、", ",").replace("和", ",")
    fields = fields.replace("&", ",").replace(", and ", ",").replace(" and ", ",")
    numbers: dict[int, None] = {}
    for field in fields.split(","):
        if not field.strip():
            return None
        for token in field.split():
            index = choice_number(token)
            if index is None or not 1 <= index <= count:
                return None
            numbers[index] = None
    return tuple(numbers)
