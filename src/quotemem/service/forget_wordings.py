"""The vector, support and keywords of the wordings a request's units leave, and the words its
tombstones go under.

A unit says exactly which text stays. To write it, the owner also needs that text's vector, the
quotes it rests on and its keywords. All of it is computed here from the stored row and the
unit, so a unit no planner thought of ("not in York" read off the stored statement) is carried out
like any other. Nothing here chooses a text.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Final

from quotemem.agent.cut_values import clip
from quotemem.core.forget_consent import PART_WHOLE
from quotemem.core.forget_reword import shows
from quotemem.core.forget_state import ForgetRewordV1
from quotemem.core.statement import MAX_STATEMENT_CHARS, canonical_statement
from quotemem.forget.units import support_left, tombstone_text

if TYPE_CHECKING:
    from quotemem.forget.request_record import ForgetRequestV1, UnitV1
    from quotemem.forget.units import CandidateRow

VOTE_PART: Final = "part"
"""A vote that a row also tells something not asked."""

type Embed = Callable[[Sequence[str]], tuple[str, Sequence[Sequence[float]]]]
"""The workspace's embedding space and one vector per text."""


def named_words(record: ForgetRequestV1) -> str:
    """The person's words for the thing asked, as one statement: without the command, and
    empty when they stand in another message."""
    if record.words is None:
        return ""
    raw = record.words.encode("utf-8")
    places = record.named or (() if record.asked else ((0, len(raw)),))
    return _statement(" ".join(raw[low:high].decode("utf-8", errors="ignore").strip()
                               for low, high in places))


def _statement(text: str) -> str:
    try:
        return canonical_statement(clip(text, end=MAX_STATEMENT_CHARS))
    except ValueError:
        return ""


def part_text(words: str, units: Sequence[UnitV1]) -> str | None:
    """What a forget of no whole memory remembers: the words and what they took, or without
    words the sentence that goes. None when a whole memory goes: its own tombstone stands."""
    if any(unit.change == PART_WHOLE for unit in units) or not units:
        return None
    return _statement(tombstone_text(words, units) if words or any(
        unit.item is not None for unit in units) else next(
            (unit.now for unit in units if unit.now), "")) or None


def wide(units: Iterable[UnitV1]) -> frozenset[str]:
    """The memories that go whole although a vote said they also tell something not asked."""
    return frozenset(unit.row for unit in units
                     if unit.change == PART_WHOLE and VOTE_PART in unit.votes)


def unit_wordings(
    embed: Embed, rows: Mapping[str, CandidateRow], units: Sequence[UnitV1],
) -> tuple[ForgetRewordV1, ...]:
    """The wording of each unit that leaves a text, in one embedding call.

    Args:
        embed: Embeds texts in the workspace's active space.
        rows: The units' memories as the store holds them now. A unit whose memory is gone, or
            reads otherwise than when it was judged, gets none: the owner then refuses it.
        units: Units of one request; those that leave no text are passed over.
    """
    worded = [(rows[unit.row], unit, unit.after) for unit in units
              if unit.after is not None and unit.row in rows
              and rows[unit.row].statement_digest == unit.statement_digest]
    if not worded:
        return ()
    space, vectors = embed([after for _, _, after in worded])
    return tuple(
        ForgetRewordV1(
            memory_id=row.memory_id, base_digest=unit.statement_digest, statement=after,
            embedding=list(vector), embedding_space=space, support=support_left(row, unit),
            keywords=tuple(word for word in row.keywords if shows(after, word)))
        for (row, unit, after), vector in zip(worded, vectors, strict=True))
