"""The messages read again after a forget: which of them still tell what it took.

A forget withholds the sentences its finders named. This reads every readable message of the
person once more, after the write, and names each one that still shows a forgotten statement,
a code of it, or the person's own asked words. It only reports: nothing is withheld, hidden or
written for it, and no model is asked. What counts as showing a statement or a code is
`core.forget_outcome.judge_outcome`'s word, the same as for a forget by ID.

Words a standing memory quotes are its own where its statement says the same: the votes saw it
and left it, so it is named by the rules for memories, if at all. A quote that shows more than
its memory says is read like any other words.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Final, cast

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_left import part_shown, taken_codes, value_candidates, value_shown
from quotemem.core.forget_outcome import EVIDENCE, Observed, Reading, judge_outcome
from quotemem.core.forget_parts import Parts, Target, Wish
from quotemem.core.forget_reword import left_out, named_part
from quotemem.core.statement import token_contained, token_seq
from quotemem.forget.request_record import ForgetRequestV1, UnitV1
from quotemem.forget.seams import OutcomeRow
from quotemem.service.forget_after import STILL_MENTIONS
from quotemem.service.forget_core import asked_words
from quotemem.service.forget_evidence import readable_pieces
from quotemem.service.forget_outcome import whole

MESSAGE: Final = "message"
"""The ``change`` of a message named in an outcome."""


def _codes(statement: str) -> list[str]:
    return taken_codes([(statement, (), "statement")])


def taken_facts(
    units: Iterable[UnitV1], taken: Collection[int],
) -> tuple[Wish, tuple[Parts, ...]]:
    """What the carried out numbers took, as the outcome judge reads it: each statement, and
    the codes of it the memory no longer says."""
    targets: list[Target] = []
    rows: dict[str, Parts] = {}
    for unit in units:
        if unit.n not in taken or unit.item is None or unit.now is None:
            continue
        # A spelling-only answer retains the complete statement. Its original
        # intervals are checked independently of the statements that went.
        if unit.after == unit.now:
            continue
        key = f"{unit.item.memory_id}:{unit.item.part}"
        if key in rows:
            continue
        kept = set(_codes(unit.after)) if unit.after else set[str]()
        rows[key] = whole(key, unit.item.revision_id, key, unit.now)
        targets.append(Target(bearer=key, part_ids=(key,), whole=True, values=tuple(
            code for code in _codes(unit.now) if code not in kept)))
    return Wish(tuple(targets), ()), tuple(rows.values())


def asked_phrases(record: ForgetRequestV1, taken: Collection[int]) -> tuple[str, ...]:
    """The person's own asking words, to look for in their messages.

    A request that is a message of a conversation gives the ranges its reading marked. One
    brought by a page or a tool belongs to no conversation and is looked for in all of them,
    so it counts only when it names a value of what was taken: "my locker code" is also how
    one asks where it is.
    """
    if record.said.evidence is not None:
        return asked_words(record) if record.asked else ()
    values = taken_values(record, taken)
    return tuple(words for words in asked_words(record)
                 if any(value_shown(value, words) for value in values))


def _values(statement: str) -> list[str]:
    """Exclude the opening bearer, who may also have other facts."""
    values = value_candidates(statement)
    if not statement.isascii():
        # Beside other letters every Latin word is offered: those are the sentence's own.
        values = [value for value in values if not value.isascii() or any(
            char.isdigit() for char in value)]
    return [value for value in values if not statement.startswith(value)]


def taken_values(record: ForgetRequestV1, taken: Collection[int]) -> tuple[str, ...]:
    """The names, places, numbers and dates of what was taken."""
    return tuple(dict.fromkeys(value for unit in record.units if unit.n in taken and unit.now
                               for value in _values(unit.now)))


def source_values(units: Sequence[UnitV1], taken: Collection[int]) -> dict[str, set[str]]:
    """Where a removed value may still show in a different quote of the same message."""
    found: dict[str, set[str]] = {}
    for unit in units:
        if unit.n not in taken or unit.item is None or not unit.now:
            continue
        gone = {value for value in _values(unit.now)
                if not unit.after or not value_shown(value, unit.after)}
        for span in unit.sources:
            found.setdefault(span.evidence_id, set()).update(gone)
    return found


def short_mentions(units: Sequence[UnitV1], taken: Collection[int]) -> dict[str, set[str]]:
    """Short names of a removed place or organisation, only in its own source message."""
    forms: dict[str, set[str]] = {}
    for unit in units:
        if unit.n not in taken or not unit.now or not unit.after:
            continue
        for name in left_out(unit.now, unit.after):
            short = named_part(name)
            if short != name and not value_shown(short, unit.after):
                for span in unit.sources:
                    forms.setdefault(span.evidence_id, set()).add(short)
    return forms


def messages_still_telling(
    parts: Iterable[Mapping[str, object]], wish: Wish, rows: tuple[Parts, ...], *,
    phrases: Sequence[str], session_id: str | None, own_request: str | None,
    quoted: Mapping[str, Sequence[tuple[QuoteSpanV1, str]]],
    values: Sequence[str] = (),
    short: Mapping[str, set[str]] | None = None,
    removed: Mapping[str, set[str]] | None = None,
    requests: Callable[[Mapping[str, object]], Sequence[tuple[int, int]]] = lambda part: (),
) -> tuple[OutcomeRow, ...]:
    """Each readable message that still shows a fact of ``rows``, or, said by the person in
    the same conversation, one of the asked ``phrases`` whole.

    Args:
        parts: The stored message parts, with the ranges withheld from them.
        session_id: The conversation the phrases were said in; None reads every one.
        own_request: The Add that asked. Its request is withheld by its own positions.
        quoted: The quotes of the memories that stand, by message, each with the statement.
        values: What was taken says these. A forget request of the person that shows one and
            can still be read was never carried out: it tells the fact in other words.
        short: Short forms of names removed from this message.
        removed: Values removed from this message that a surviving quote might still give.
        requests: The bytes of a message part that ask for a forget, relative to the part.
    """
    asked = [phrase for phrase in phrases if token_seq(phrase)]
    found: list[OutcomeRow] = []

    def tells(ref: str, low: int, text: str) -> bool:
        return bool(rows) and any(row.surface == EVIDENCE for row in judge_outcome(
            wish, rows, Observed(True, (Reading(EVIDENCE, ref, text, byte_start=low),))).remains)

    for part in parts:
        if part["state"] != "active" or part["request_id"] == own_request:
            continue
        ref = str(part["object_id"])
        mine = asked if part["role"] == "user" and session_id in (
            None, part["session_id"]) else []

        def asks(text: str, mine: Sequence[str] = mine) -> bool:
            return any(token_contained(phrase, text) for phrase in mine)

        base = cast(int, part["byte_start"])
        # A bearer of a forgotten attribute may be named by another memory of the
        # same message. Only what none of those memories says can be left in a quote.
        candidates = removed.get(ref, ()) if removed else ()
        check = [value for value in candidates if not any(
            value_shown(value, statement) for _, statement in quoted.get(ref, ()))]
        asking = [(base + start, base + stop) for start, stop in requests(part)] if (
            values and part["role"] == "user") else []
        for low, text in readable_pieces(part):
            raw = text.encode()
            waiting = (raw[max(0, start - low):max(0, stop - low)].decode(errors="ignore")
                       for start, stop in asking)
            if any(value_shown(value, words) for words in waiting for value in values) or (
                    short and any(part_shown(name, text) for name in short.get(ref, ()))):
                found.append(OutcomeRow(
                    0, "", "", MESSAGE, statement=text.strip(), reason=STILL_MENTIONS,
                    message=ref))
                break
            matched = asks(text) or tells(ref, low, text)
            if not check and not matched:
                continue
            held = [(raw[max(0, span.byte_start - low):max(0, span.byte_end - low)].decode(
                errors="ignore"), statement) for span, statement in quoted.get(ref, ())]
            exposed = any(value_shown(value, words) for words, _ in held for value in check)
            if not exposed and (not matched or any(
                    words and (asks(words) or tells(ref, low, words) and tells(ref, low, statement))
                    for words, statement in held)):
                continue
            found.append(OutcomeRow(
                0, "", "", MESSAGE, statement=text.strip(), reason=STILL_MENTIONS, message=ref))
            break
    return tuple(found)
