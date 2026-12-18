"""Resolve references to when the user spoke, independently of dates in the facts."""

from __future__ import annotations

from dataclasses import dataclass

from quotemem.core.forget_left import without_ask
from quotemem.core.forget_match import object_first, probe
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.semantic import PRODUCT_PIPELINE_V50, SourceTimeExpressionV1
from quotemem.core.statement import folded, token_contained, token_spans
from quotemem.core.time_zone import valid_utc_offset, window_instant
from quotemem.ingestion.forget_requests import PAST_PERIODS, speech_object, speech_reference
from quotemem.ingestion.temporal import resolve_time
from quotemem.ingestion.temporal_lexicon import fold_time


@dataclass(frozen=True, slots=True)
class SpeechTime:
    """The period of speech and any narrower topic that must match the same quote."""

    period: str | None
    """None keeps an unresolved time constraint out of unrestricted discovery."""
    topic: str = ""


def source_reference(text: str) -> SpeechTime | None:
    """Recognize a date qualifying a reference to speech, preserving its object.

    A date attached to a trip does not date the telling. Match the full reference
    first, then its longest prefix, so a topic never becomes a day-wide request.
    """
    if folded(text.rstrip()).endswith("?"):
        return None
    sentence = fold_time(text)
    periods = _mentions(sentence)
    if not periods:
        return None
    # A recognized reference stays constrained even when no single day or
    # week can be assigned to the speech. Never offer all the user's facts.
    spoken: set[SpeechTime] = set()
    recognized = False
    for index, (start, period) in enumerate(periods):
        before, after = sentence[:start], sentence[start + len(period):]
        match = _speech_parts(before, after)
        if match is None:
            continue
        recognized = True
        topic, detail, marked = match
        # Removing a date from inside the topic can also leave a
        # grammatical reference. A trailing date is unambiguous only
        # for a separately introduced topic with no competing period.
        if detail and not token_contained(detail, after):
            if len(periods) != 1 or not marked or after.strip():
                continue
        if len(periods) > 1:
            others = [word for pos, (_, word) in enumerate(periods) if pos != index]
            if [word for _, word in _mentions(topic)] != others:
                continue
        spoken.add(SpeechTime(period, topic))
    if len(spoken) == 1:
        return next(iter(spoken))
    return SpeechTime(None) if recognized else None


def _mentions(text: str) -> list[tuple[int, str]]:
    """Calendar expressions in source order, keeping the longest at a shared boundary."""
    names = sorted((name for name in PAST_PERIODS if name in text), key=len, reverse=True)
    if not names:
        return []
    spans = token_spans(text, original=True)
    ends = {end for _, _, end in spans}
    found: list[tuple[int, str]] = []
    stop = 0
    for _, start, _ in spans:
        if start < stop:
            continue
        for name in names:
            if text.startswith(name, start) and start + len(name) in ends:
                found.append((start, name))
                stop = start + len(name)
                break
    return found


def _speech_parts(before: str, after: str) -> tuple[str, str, bool] | None:
    """Return the topic, its trailing portion and whether that portion has an introducer."""
    clause = " ".join((before + after).split())
    target = speech_object(clause) or without_ask(clause)
    topic = ""
    if target == clause and "," in before:
        lead, _, rest = clause.partition(",")
        if lead.isascii():
            return None
        # A fronted topic carries its own constraint, even before the verb.
        if probe(lead) != lead:
            topic = probe(lead)
        target = without_ask(rest.strip())
    target = object_first(target)
    if speech_reference(target):
        return topic, "", False
    for _, _, end in reversed(token_spans(target[:MAX_FORGET_STATEMENT_CHARS])):
        if speech_reference(target[:end]):
            tail = target[end:].strip()
            detail = probe(tail.removeprefix("about "))
            return " ".join(filter(None, (topic, detail))), detail, detail != tail
    return None


def source_period(text: str) -> str | None:
    """The folded time expression for the request reader, without inferred dates."""
    reference = source_reference(text)
    return reference.period if reference else None


def source_window(period: str, *, now: int, offset_minutes: int) -> tuple[int, int] | None:
    """Return half-open UTC bounds for a period on the requester's calendar."""
    if not valid_utc_offset(offset_minutes):
        return None
    resolved = resolve_time(
        SourceTimeExpressionV1(kind="relative", text=period), source_observed_at=now,
        pipeline_version=PRODUCT_PIPELINE_V50, utc_offset_minutes=offset_minutes,
    )
    if resolved.start is None or resolved.end is None:
        return None
    return (window_instant(resolved.start, resolved.granularity, offset_minutes),
            window_instant(resolved.end, resolved.granularity, offset_minutes))
