"""The date of a fact whose own time words only point back at one.

A sentence told as two events keeps its date in the first: "In June 2018 I opened a bakery,
and at that time I met Priya." The second fact's expression names no date, so
`quotemem.ingestion.temporal.resolve_time` leaves it unanchored. `referred_time` gives it
the first one's. Admission and the memory graph, which reads facts stored without it, both
decide by this one function. The date is the first fact's: once a forget takes that fact, or
words of the sentence, no read shows it (`shown_version`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.readability import EvidencePart, quote_pieces
from quotemem.core.recall_agent import request_sentences
from quotemem.core.semantic import AnchorV1, SourceTimeExpressionV1, TimeExpressionV1
from quotemem.core.statement import token_seq, token_spans
from quotemem.core.time_zone import wall_clock
from quotemem.ingestion.temporal import TemporalResolution, resolve_time
from quotemem.ingestion.temporal_lexicon import (
    BACK_REFERENCES,
    POSSESSIVES,
    SEQUELS,
    SHIFTS_AFTER,
    SHIFTS_BEFORE,
    fold_time,
)

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_ENDS: Final = "\u0964\u0965\u06d4\u061f\u061b"
_SENTENCE: Final = re.compile(rf"[^\s{_ENDS}](?:[^{_ENDS}]*[^\s{_ENDS}])?")
"""A trimmed run without a Hindi, Urdu or Arabic sentence end, which `request_sentences`,
the forget's splitter, reads as any other character."""

type _Range = tuple[int, int]


@dataclass(frozen=True, slots=True)
class QuotedTime:
    """A fact's time expression and the character ranges its quotes take in one text.

    ``shown`` is False for a time read from the text that no recorded or delivered fact
    shows there: it can raise a doubt about a reference, never give its date. It has no
    ``quotes`` when they could not be located.
    """

    expression: SourceTimeExpressionV1
    quotes: tuple[_Range, ...]
    shown: bool = True


def refers_back(expression: TimeExpressionV1) -> bool:
    """Whether a time expression as a whole only points back at a date (`BACK_REFERENCES`)."""
    return expression.kind != "none" and fold_time(expression.text) in BACK_REFERENCES


def readable_ranges(part: EvidencePart) -> list[_Range]:
    """The character ranges of a part's text that no withheld range meets."""
    data = part.text.encode("utf-8")
    return [(start, start + len(text)) for start, text in (
        (len(data[:low - part.byte_start].decode("utf-8")), text)
        for low, _high, text in quote_pieces(part, part))]


def _sentences(text: str) -> list[_Range]:
    return [(low + piece.start(), low + piece.end()) for low, high in request_sentences(text)
            for piece in _SENTENCE.finditer(text[low:high])]


def _meets(ranges: Iterable[_Range], within: _Range) -> bool:
    return any(start < within[1] and within[0] < end for start, end in ranges)


def _places(
    time: QuotedTime, text: str, sentences: Sequence[_Range],
) -> tuple[list[_Range], list[_Range]]:
    """Where a fact's quotes say its time expression, by the tokens that locate it at
    admission, else where the sentences it quotes from do; and where the text says it."""
    needle = token_seq(time.expression.text)
    found: list[_Range] = []
    near: list[_Range] = []
    for low, high in sentences if needle else ():
        tokens = token_spans(text[low:high], original=True)
        here = [(low + tokens[at][1], low + tokens[at + len(needle) - 1][2])
                for at in range(len(tokens) - len(needle) + 1)
                if [token for token, _, _ in tokens[at:at + len(needle)]] == needle]
        found += here
        near += here if _meets(time.quotes, (low, high)) else ()
    quoted = [place for place in near
              if any(start <= place[0] and place[1] <= end for start, end in time.quotes)]
    return quoted or near, found


def _shifted(place: _Range, text: str, sentence: _Range, *, reference: bool) -> bool:
    """Whether the words directly beside an expression make it part of another time: "three
    years after that time", of which a fact's expression may copy only "that time"."""
    before, after = text[sentence[0]:place[0]], text[place[1]:sentence[1]]
    if reference and after.startswith(POSSESSIVES):
        return True
    left, right = (token_spans(side, original=True) for side in (before, after))
    leading = [token for token, _, _ in left] if left and not before[left[-1][2]:].strip() else []
    trailing = [token for token, _, _ in right] if right and not after[:right[0][1]].strip() else []
    return any(tuple(leading[-len(words):]) == words for words in SHIFTS_BEFORE) or (
        tuple(trailing[:2]) not in SEQUELS
        and any(tuple(trailing[:len(words)]) == words for words in SHIFTS_AFTER))


def referred_time(
    reference: QuotedTime, read: Iterable[QuotedTime], text: str, readable: Iterable[_Range], *,
    source_observed_at: int | None, pipeline_version: str, utc_offset_minutes: int | None = None,
) -> TemporalResolution | None:
    """The time of a fact whose own time words only point back at a date.

    It is the one date read before those words in the same sentence. The date comes from
    the facts read from the text, never from the text itself: another fact's expression
    that `resolve_time` anchors as an absolute, closed window. "At that time" takes the
    window as it is, "that year" its calendar year; so does "at that time" said after
    "that year", which may mean either.

    Args:
        reference (QuotedTime): The fact's expression and quotes.
        read (Iterable[QuotedTime]): The times read from the text, in any order, also those
            no fact shows (`QuotedTime.shown`); the referring fact may be among them.
        text (str): One speaker's message part, as the quotes' ranges count it.
        readable (Iterable[tuple[int, int]]): The uninterrupted readable ranges of ``text``.
        source_observed_at (int | None): As for `resolve_time`.
        pipeline_version (str): As for `resolve_time`.
        utc_offset_minutes (int | None): As for `resolve_time`.

    Returns:
        TemporalResolution | None: The date's window and anchor, or None when the
            expression is no back reference or its sentence leaves any doubt: it is not
            wholly readable, the words beside the reference or the date make it another
            time (`SHIFTS_BEFORE`), or another time was read from it, before or after the
            reference, that is not the same date (a second date, a range, an open "since",
            a relative or an unread expression).
    """
    if not refers_back(reference.expression):
        return None
    whole_year = BACK_REFERENCES[fold_time(reference.expression.text)] == "year"
    sentences = _sentences(text)
    places, _ = _places(reference, text, sentences)
    sentence = next((
        (low, high) for low, high in sentences
        if places and all(low <= start and end <= high for start, end in places)
    ), None)
    if sentence is None or not any(
        low <= sentence[0] and sentence[1] <= high for low, high in readable
    ) or any(_shifted(place, text, sentence, reference=True) for place in places):
        return None
    said = places[0][0]
    dates: list[TemporalResolution] = []
    before = False
    for other in read:
        near, found = _places(other, text, sentences)
        here = [place for place in near or found if sentence[0] <= place[0] < sentence[1]]
        if not here and (other.shown or near or found or not _meets(other.quotes, sentence)):
            continue
        said_before = bool(here) and min(end for _, end in here) <= said
        if refers_back(other.expression):
            whole_year |= said_before and BACK_REFERENCES[
                fold_time(other.expression.text)] == "year"
            continue
        date = resolve_time(
            other.expression, source_observed_at=source_observed_at,
            pipeline_version=pipeline_version, utc_offset_minutes=utc_offset_minutes,
        )
        if date.anchored_from.kind != "absolute_source_text" or (
            date.end is None and date.granularity != "HOUR"
        ) or any(_shifted(place, text, sentence, reference=False) for place in here):
            return None
        dates.append(date)
        before |= other.shown and bool(near) and said_before
    if not before or any(date != dates[0] for date in dates):
        return None
    date = dates[0]
    if not whole_year or date.start is None:
        return date
    start = wall_clock(date.start, utc_offset_minutes if date.granularity == "HOUR" else None)
    year = (_EPOCH + timedelta(milliseconds=start)).year
    return resolve_time(
        SourceTimeExpressionV1(kind="absolute", text=f"{year:04}"),
        source_observed_at=source_observed_at, pipeline_version=pipeline_version,
        utc_offset_minutes=utc_offset_minutes,
    )


def shown_version(
    version: MemorySnapshotV2, source: Callable[[str], EvidencePart | None],
    told_with: Callable[[str], Iterable[MemorySnapshotV2]],
) -> MemorySnapshotV2:
    """A memory version with the time a read shows.

    A date taken from the words beside a back reference belongs to another memory. It is
    shown only while the sentence can be read whole, as `referred_time` required, and a
    memory that can be read says that date in it, now or in a version its history still
    tells: a forget of the other memory takes the date with it, also when the message itself
    stays, and more told about it later does not. Any other version is returned as it is.

    Args:
        version (MemorySnapshotV2): The stored version.
        source (Callable[[str], EvidencePart | None]): The Evidence part of an id.
        told_with (Callable[[str], Iterable[MemorySnapshotV2]]): The readable versions
            quoting an Evidence id; ``version`` may be among them.

    Returns:
        MemorySnapshotV2: ``version``, or a copy without the date, never to be stored.
    """
    if version.time_granularity == "unanchored" or not refers_back(version.time_expr):
        return version
    for evidence_id in {span.evidence_id for span in version.quote_spans}:
        part = source(evidence_id)
        if part is None:
            continue
        readable = readable_ranges(part)
        sentences = [
            sentence for sentence in _sentences(part.text)
            if _meets(_quoted(version, evidence_id, part), sentence)
            and any(low <= sentence[0] and sentence[1] <= high for low, high in readable)]
        if any(_same_date(version, other) and _meets(_quoted(other, evidence_id, part), sentence)
               for other in (told_with(evidence_id) if sentences else ())
               for sentence in sentences):
            return version
    return version.model_copy(update={
        "valid_from": None, "valid_to": None, "time_granularity": "unanchored",
        "anchored_from": AnchorV1(kind="unanchored")})


def _quoted(version: MemorySnapshotV2, evidence_id: str, part: EvidencePart) -> list[_Range]:
    """The character ranges a version quotes in a part's text."""
    data = part.text.encode("utf-8")
    return [(len(data[:span.byte_start - part.byte_start].decode("utf-8")),
             len(data[:span.byte_end - part.byte_start].decode("utf-8")))
            for span in version.quote_spans if span.evidence_id == evidence_id]


def _same_date(version: MemorySnapshotV2, other: MemorySnapshotV2) -> bool:
    """Whether another version says, in its own words, the date a referring version took:
    the same window, or one in the year it took."""
    if (other.anchored_from.kind != "absolute_source_text" or refers_back(other.time_expr)
            or other.valid_from is None or version.valid_from is None):
        return False
    if (other.valid_from, other.time_granularity) == (
            version.valid_from, version.time_granularity):
        return True
    start = wall_clock(other.valid_from, other.anchored_from.utc_offset_minutes
                       if other.time_granularity == "HOUR" else None)
    return version.time_granularity == "YEAR" and (
        _EPOCH + timedelta(milliseconds=start)).year == (
        _EPOCH + timedelta(milliseconds=version.valid_from)).year
