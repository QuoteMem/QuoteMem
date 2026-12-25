"""The order in which a memory's subjects are shown, computed when it is read.

The main one is whom the statement is about: the first one it names, where one named only as
the owner of another does not count ("The user's cousin Ines keeps bees." is about Ines). The
others follow in the order in which the statement names them, and one it does not name comes last.
Nothing stored changes: the main subject that a forget, a search and a review read is the one the
memory was stored with, and here it decides only what the statement leaves open.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from quotemem.core.descriptor_repair import exact_name_spans

_USER: Final = re.compile(r"(?<![a-z])the user(?![a-z])|用户", re.IGNORECASE)
"""How a statement writes the user."""
OWNER: Final = re.compile(r"['’]s?(?![^\W\d_])|\s?[的の의]| के | का | की ", re.IGNORECASE)
"""What makes the name before it an owner's: "Robin's", "James'", "小雅的"."""
_OF: Final = re.compile(r"(?<![a-z])of $", re.IGNORECASE)
_AND: Final = re.compile(r",? (?:and|&) |、")
"""What adds another one after "of"."""


def owners(text: str, named: Iterable[tuple[int, int]]) -> set[tuple[int, int]]:
    """Of the places where a text names somebody, those that only say whose something is:
    "Robin's", "of Robin", and both in "the parents of Robin and Ada"."""
    found: set[tuple[int, int]] = set()
    after_of: int | None = None
    for start, end in sorted(named):
        of = _OF.search(text[:start]) is not None or (
            after_of is not None and _AND.fullmatch(text[after_of:start]) is not None)
        after_of = end if of else None
        if of or OWNER.match(text, end):
            found.add((start, end))
    return found


def name_places(names: Iterable[str], text: str) -> list[tuple[int, int]]:
    """Where a text writes one of a subject's names: as it is spelt, or with a capital as the
    first word of a sentence is; else in any case. So "mark" of "To mark the day, the user called
    Mark." is a verb."""
    spellings = {form for name in names for form in (name, name[:1].upper() + name[1:])}
    if spelt := {span for form in spellings for span in exact_name_spans(form, text)}:
        return sorted(spelt)
    lower = _lower(text)
    return sorted({span for form in {_lower(form) for form in spellings}
                   for span in exact_name_spans(form, lower)})


def _lower(text: str) -> str:
    """The text in lower case, as long as it was."""
    low = text.lower()
    return low if len(low) == len(text) else "".join(
        low if len(low := one.lower()) == 1 else one for one in text)


def shown_order(
    statement: str, subjects: Sequence[tuple[str, Iterable[str]]],
) -> tuple[str, ...]:
    """Put a memory's subjects in the order they are shown.

    Args:
        statement: The statement as it is shown.
        subjects: Each subject's id (``user`` for the user's own) and every name known of it, in
            the stored order, the stored main one first.

    Returns:
        The ids. A statement that names none of them, or opens with what one of them owns while
        the stored main one is not named, does not settle whom it is about: the stored main one
        stays first.
    """
    if len(subjects) < 2:
        return tuple(subject for subject, _ in subjects)
    found: list[tuple[int, int, int]] = []
    for at, (subject, names) in enumerate(subjects):
        spans = name_places(names, statement)
        if subject == "user":
            spans += [match.span() for match in _USER.finditer(statement)]
        found += [(start, end, at) for start, end in spans]
    # "Anna" of "Anna Karenina" names nobody else.
    named = sorted((start, end, at) for start, end, at in found if not any(
        low <= start and end <= high and high - low > end - start for low, high, _ in found))
    owned = owners(statement, [(start, end) for start, end, _ in named])
    main = next((at for start, end, at in named if (start, end) not in owned), 0)
    if named and named[0][:2] in owned and all(at for _, _, at in named):
        main = 0
    order = dict.fromkeys([main, *(at for _, _, at in named), *range(len(subjects))])
    return tuple(subjects[at][0] for at in order)
