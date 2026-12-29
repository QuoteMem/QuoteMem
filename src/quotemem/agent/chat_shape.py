"""Where the messages of a chat stand in JSON of any shape, found by structure alone.

`find` reads the beginning of the files and gives a `Reading`: the paths to the messages and to
their text, speaker, time and id. No model is asked, no product name and no list of field names
decides. Two things go by words, as the published model interfaces define them: inside a list of
typed parts, ``type`` and ``text`` say which part is writing; and a field made only of role words
(`ROLES`) is the speaker, and says who is "me" and who is an AI.

What the structure leaves open is a `Question`, never a guess in silence: a wrong speaker would
become a wrong memory of the person. The person's `Choices` answer it: the finder takes them as
they are and finds the rest beside them, and a field that is not in the file is `NoField`.
`apply` is the one function that turns files into messages by a reading, whoever made it.
`understand` does both and counts what is there.

For a few programs the reading is stored (`programs`, ``chat_shapes.json``), and so may be the one
that a person agreed to before. Such a reading counts only while the file has every field it names
(`fits`), but for a tree that the file does not have; else the structure is looked at.

- **Text**: the field with the most running prose that at least two speakers fill. A label
  repeats; a text may too, where the messages that role words give to the person differ.
- **Speaker**: a field with few values that repeat and change from message to message. Of
  several that divide the messages the same way, the finest.
- **Time**: a field whose values are times that run with the messages, nine steps of ten in one
  direction (in a tree, from question to answer). An id or the day an account was made does not.
- **Tree**: a field that names another message in every message but the first; or messages that
  hold their answers. The shown line is read, the other versions are counted.
"""

from __future__ import annotations

import json
import math
import re
import time as clock
import unicodedata
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from functools import cache
from importlib.resources import files as resources
from itertools import islice
from typing import Any, Final, Literal, NamedTuple, cast

from quotemem.agent.chat_files import (
    MEMBERS,
    WHOLE,
    ChatParts,
    Left,
    Part,
    Refused,
    Values,
    mended,
)
from quotemem.agent.transcripts import sha16

SAMPLE: Final = 32 * 1_048_576
"""The characters of the beginning of the files that the finder reads."""
_ROWS: Final = 4_000
_PLACES: Final = 500
_FIELDS: Final = 300
_DEPTH: Final = 12
MAX_BRANCHED: Final = 1_000_000
"""More messages in a tree than this, in one conversation that is too large to hold, are
refused: which of them are shown is known only when all their ids are."""
_MS_2000: Final = 946_684_800_000
_DAY_MS: Final = 86_400_000

type Who = Literal["me", "ai", "person", "leave_out"]

ROLES: Final[Mapping[str, Who]] = {
    "user": "me", "human": "me",
    "assistant": "ai", "ai": "ai", "model": "ai", "bot": "ai", "gpt": "ai",
    "system": "leave_out", "developer": "leave_out", "tool": "leave_out",
    "function": "leave_out", "function_call": "leave_out", "observation": "leave_out"}
"""The roles of the published model interfaces."""


# Places ---------------------------------------------------------------------------------------
class Step(Enum):
    """A step that no field names."""

    EACH = "[]"
    """Each member of a list."""
    MEMBER = "{}"
    """Each value of a map, whose keys are ids or names and not fields."""
    LAST = "[-1]"
    """The shown one of a list of versions."""
    KEY = "{key}"
    """A message's key in its map, or its number among messages that hold their answers."""
    OR = "{or}"
    """Use the next field when the previous one contains no words."""
    ABOVE = "{above}"
    """The number of the message that holds this one."""


type Path = tuple[str | int | Step, ...]

_NAME: Final = re.compile(r'[^\s.\[\]{}"]+')
_WRITTEN: Final = re.compile(
    r'"(?:[^"\\]|\\.)*"|\[(?P<at>\d+)\]|\[(?:-1)?\]|\{(?:key|above|or)?\}|[^\s.\[\]{}"]+')


def path_text(path: Path) -> str:
    """A path as a person reads it: ``message.content[-1].text``."""
    out = ""
    for step in path:
        if isinstance(step, Step):
            out += step.value
        elif isinstance(step, int):
            out += f"[{step}]"
        else:
            out += ("." if out and not out.endswith(Step.OR.value) else "") + (
                step if _NAME.fullmatch(step) else json.dumps(step, ensure_ascii=False))
    return out


def path_of(text: str) -> Path:
    """The path that `path_text` writes as ``text``."""
    steps = {step.value: step for step in Step}
    return tuple(
        int(found["at"]) if found["at"] else json.loads(said) if (said := found[0])[0] == '"'
        else steps.get(said, said) for found in _WRITTEN.finditer(text))


class Row(NamedTuple):
    """A record that may be a message, with its key and the key of the one that holds it."""

    record: object
    key: str | int | None = None
    above: int | None = None


def _branches(path: Path) -> tuple[Path, ...]:
    """Text fields in the order in which they supply words."""
    if Step.OR not in path:
        return (path,)
    fields: list[Path] = []
    start = 0
    for index, step in enumerate(path):
        if step is Step.OR:
            fields.append(path[start:index])
            start = index + 1
    return (*fields, path[start:])


def value_at(row: Row, path: Path | None, version: int = -1) -> object:
    """What stands at ``path`` in a record; None when nothing does."""
    if path is None:
        return None
    if Step.OR in path:
        for branch in _branches(path):
            value = value_at(row, branch, version)
            if text_of(value)[0].strip():
                return value
        return None
    value = row.record
    for step in path:
        if isinstance(step, str):
            value = cast(dict[str, object], value).get(step) if isinstance(value, dict) else None
        elif step is Step.KEY:
            return row.key
        elif step is Step.ABOVE:
            return row.above
        elif isinstance(value, list):
            items = cast(list[object], value)
            if step is Step.EACH:
                return items
            at = step if isinstance(step, int) else version
            value = items[at] if -len(items) <= at < len(items) else None
        else:
            return None
        if value is None:
            return None
    return value


def _id(value: object) -> str | int | None:
    """A value as an id. A blank one, as in a table, is none."""
    return value if isinstance(value, int) or isinstance(value, str) and value.strip() else None


def _key(row: Row, path: Path | None) -> str | int | None:
    """The id at ``path`` in a record."""
    return _id(value_at(row, path))


# Texts and times ------------------------------------------------------------------------------
_WORDS: Final = re.compile(
    r"[^\W\d_]{2,}[,.!?;:]*\s+[^\W\d_]"
    r"|[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]{2,}")
_ADDRESS: Final = re.compile(r"(?:https?|file|data):", re.I)
_TEXT_PARTS: Final = frozenset({"text", "input_text", "output_text", "plain"})


def _parts(value: list[object]) -> bool:
    """Whether a list is the parts of one text and not a list of records of its own. Records with
    a time of their own are none: they are messages, or versions of one."""
    if any(isinstance(item, str) for item in value[:8]):
        return all(isinstance(item, str | dict) for item in value[:8])
    return any(_writing(record.get("type")) if "type" in record else len(record) <= 2 and not any(
                   _long_number(held) or _like_dates([held])
                   for name, held in record.items() if name != "text")
               for item in value[:8] if isinstance(item, dict)
               and "text" in (record := cast(dict[str, object], item)))


def _writing(kind: object) -> bool:
    """Whether the ``type`` of a part says that it is writing."""
    return isinstance(kind, str) and kind.lower() in _TEXT_PARTS


def _lines(value: object) -> list[str] | None:
    """Each line stands alone when it has its own words and spacing."""
    if not isinstance(value, list) or not all(
            isinstance(item, str) and item and item == item.strip()
            for item in cast(list[object], value)):
        return None
    return cast(list[str], value)


def text_of(value: object, *, inline: bool = False) -> tuple[str, int]:
    """The writing in a content and how many of its parts are none (pictures, tool calls)."""
    if isinstance(value, str):
        return value, 0
    if not isinstance(value, list):
        return "", 0
    pieces: list[str] = []
    others = 0
    items = cast(list[object], value)
    plain = sum(isinstance(item, str) for item in items)
    for item in items:
        if isinstance(item, str):
            pieces.append(item)
            continue
        part = cast(dict[str, object], item) if isinstance(item, dict) else {}
        text = part.get("text")
        if isinstance(text, dict):
            text = cast(dict[str, object], text).get("value")
        kind = part.get("type")
        if isinstance(text, str) and (inline or plain or kind is None or _writing(kind)):
            pieces.append(text)
        else:
            others += 1
    # Strings among records are one sentence with marks in it. Else each piece is a line, unless
    # it brings its own space.
    inline = inline or 0 < plain < len(items)
    said = pieces[:1]
    for before, piece in zip(pieces, pieces[1:], strict=False):
        said += [piece] if inline or before[-1:].isspace() or piece[:1].isspace() \
            else ["\n", piece]
    return "".join(said), others


_ISO: Final = re.compile(
    r"(?P<year>\d{4})(?:-\d{2}-\d{2}|(?P<joined>\d{4})(?=\D))"
    # Only T joins a clock without colons to its day: 20250304 0012 may be the 12th of that day.
    r"(?:(?:T| (?=\d{2}:))\d{2}(?P<colon>:?)(?P<minute>\d{2})(?:(?P=colon)\d{2}(?:[.,]\d+)?)?\s?"
    # From -12 to +14 hours. In 14:00-14:30 no zone stands behind the clock.
    r"(?P<zone>Z|UTC|(?:\+(?:0\d|1[0-4])|-(?:0\d|1[0-2]))(?::?[0-5]\d)?)?)?", re.ASCII | re.I)
_NUMBER: Final = re.compile(r"\d{9,16}(?:\.\d+)?", re.ASCII)
_MAIL: Final = re.compile(
    r"(?:[A-Za-z]{3}, ?)?\d{1,2} [A-Za-z]{3} \d{4} \d{2}:\d{2}(?::\d{2})?"
    r"(?: (?:[+-]\d{4}|[A-Z]{1,4}))?", re.ASCII)
_DIGITS: Final = re.compile(
    r"(\d{1,4})([./-])(\d{1,2})\2(\d{4}|\d{1,2}),?"
    r"(?:[T\s]+(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,]\d+)?)?(?:\s?([AP])\.?M\.?)?)?",
    re.ASCII | re.I)
_ORDERS: Final[tuple[First, ...]] = ("day", "month", "year")
_CLOCK: Final = re.compile(
    r"\d{1,2}:(?P<minute>\d{2})(?::\d{2}(?:[.,]\d+)?)?(?:\s?[AP]\.?M\.?)?", re.ASCII | re.I)
_LIKE_A_DATE: Final = re.compile(
    r"\b\d{1,2}:(?P<minute>\d{2})\b|\b(?P<year>(?:19|20)\d{2})\b", re.ASCII)
_HOUR: Final = r"(?P<join>\D{1,14})(?:[01]?\d|2[0-3])"
_MINUTE: Final = (
    r"(?P<sign>\D{0,5})(?P<minute>[0-5]\d)(?:\D{0,3}[0-5]\d)?(?:[.,]\d{1,9})?"
    r"(?:\D{0,6}[+-]\d{1,2}(?:\D?\d{2})?)?")
_DAY_AND_MONTH: Final = r"(?P<a>\d{1,2})(?P<one>\D{1,14})(?P<b>\d{4}|\d{1,2})"
_DAYS: Final = (
    r"(?P<a>\d{4}|\d{2})(?P<b>\d{2})(?P<c>\d{2})", r"(?P<a>\d{4})\D?(?P<nth>\d{3})",
    r"(?P<a>\d{1,4})(?P<one>\D{1,14})(?P<b>\d{1,2})(?P<two>\D{1,14})(?P<c>\d{4}|\d{1,2})")
_SPELLED: Final = tuple(
    re.compile(r"\W*(?:[^\W\d_]+[.,]?\s*)?" + written + r"(?P<tail>\D{0,20})") for written in (
        *(day + _HOUR + _MINUTE for day in (*_DAYS, _DAY_AND_MONTH)),
        *(day + _HOUR for day in _DAYS)))
"""A day and a time of day in numbers, whatever signs and words stand between them."""
_HOUR_ALONE: Final = r"(?P<hour>[01]?\d|2[0-3])"
_AND_MINUTE: Final = r"\D{1,5}(?P<minute>[0-5]\d)(?:\D{1,3}(?P<second>[0-5]\d))?"
_BEHIND_A_DAY: Final = r"(?P<a>\d{1,2})\D{1,14}(?:(?P<b>\d{1,2})\D{1,14})?"
_NO_YEAR: Final = tuple(
    re.compile(r"\W*(?:[^\W\d_]{2,}[.,]?\s*)?" + written
               + r"(?P<tail>(?:\s?(?P<half>[AP])\.?M\b)?\D{0,20})", re.I) for written in (
        _HOUR_ALONE + _AND_MINUTE, _BEHIND_A_DAY + _HOUR_ALONE + _AND_MINUTE,
        _BEHIND_A_DAY + _HOUR_ALONE))
"""A time of day in numbers, alone or behind a day without a year."""
_MANY_MINUTES: Final = 8
"""So many different minutes, and none above 59, are no chance: of other numbers with two decimals
four in ten go higher."""
_SHORT_NUMBER: Final = re.compile(r"(?<!\d)\d{1,2}(?!\d)", re.ASCII)
_LONG_NUMBER: Final = re.compile(r"[^\d]*(\d{9,24})(?:[^\d].*)?", re.ASCII)

type First = Literal["day", "month", "year"]
"""What stands first in a date of digits. Behind the year come the month and the day."""


class Moment(NamedTuple):
    """A time in epoch ms, and whether it was written with its zone."""

    ms: int
    absolute: bool


def moment_of(value: object, first: First = "day", *, now_ms: int) -> Moment | None:
    """The time a value says, between 2000 and tomorrow. Read are Unix times in seconds, milli-
    and microseconds, whose ranges do not touch, ISO 8601, mail dates, lists of year, month, day
    and so on, and dates of digits, in the order that ``first`` begins. A time without a zone is
    one of this computer's."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        for scale in (1000, 1, 0.001):
            if _MS_2000 / scale <= value <= (now_ms + _DAY_MS) / scale:
                return Moment(int(value * scale), True)
        return None
    absolute = False
    try:
        if _date_list(value):
            year, month, day, *clock = cast(list[int], value)
            hour, minute, second = (*clock, 0, 0, 0)[:3]
            said = datetime(year, month, day, hour, minute, second)
        elif not isinstance(value, str) or not 6 <= len(value) <= 64:
            return None
        elif _NUMBER.fullmatch(text := value.strip()):
            return moment_of(float(text), now_ms=now_ms)
        elif found := _ISO.fullmatch(text):
            zone = found["zone"] or ""
            local = text.removesuffix(zone).rstrip()
            said = datetime.fromisoformat(local + zone.upper().replace("UTC", "Z"))
            absolute = bool(zone)
        elif found := _DIGITS.fullmatch(text):
            said = _of_digits(found, first)
        elif _MAIL.fullmatch(text):
            said = parsedate_to_datetime(text)
            absolute = said.tzinfo is not None
        else:
            return None
        if not 1999 <= said.year <= 2200:
            return None
        ms = int(said.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None
    return Moment(ms, absolute) if _MS_2000 <= ms <= now_ms + _DAY_MS else None


def _date_list(value: object) -> bool:
    """Whether a value is a date as a list of numbers: ``[2026, 5, 2, 19, 4, 11]``."""
    return isinstance(value, list) and 3 <= len(items := cast(list[object], value)) <= 7 \
        and all(type(item) is int for item in items) and 1999 <= cast(int, items[0]) <= 2200


def _of_digits(found: re.Match[str], first: First) -> datetime:
    one, _, two, three, hour, minute, seconds, half = found.groups()
    year, month, day = (one, two, three) if len(one) == 4 or first == "year" else (
        (three, two, one) if first == "day" else (three, one, two))
    if len(year) not in (2, 4):
        raise ValueError
    hours = int(hour or 0)
    if half:
        if not 1 <= hours <= 12:
            raise ValueError
        hours = hours % 12 + (12 if half in "Pp" else 0)
    return datetime(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day), hours,
                    int(minute or 0), int(seconds or 0))


def _written(value: object) -> bool:
    """Whether a time is written as a date and not as a number."""
    return isinstance(value, str) and not _NUMBER.fullmatch(value.strip())


def _long_number(value: object) -> float | None:
    """A number that may count time since some day: one with a fraction, or the first in a value
    that is as long as a time in seconds or longer."""
    if isinstance(value, float) and value % 1:
        return value
    if isinstance(value, bool) or not isinstance(value, str | int | float) \
            or len(str(value)) > 64:
        return None
    found = _LONG_NUMBER.fullmatch(str(value))
    return int(found[1]) if found else None


def _is_a_day(said: Mapping[str, str | None]) -> bool:
    """Whether the numbers of a day (`_DAYS`) are one of this century, in any order."""
    a, b, c, nth = (said.get(name) or "" for name in ("a", "b", "c", "nth"))
    signs = [(said.get(name) or "").strip() for name in ("one", "two")]
    words = [any(map(str.isalpha, sign)) for sign in signs]
    if nth:  # of the year, or a week and its day
        return int(a) // 100 == 20 and 0 < int(nth) <= 537
    if not c:  # Without a year, or a month in words before it.
        orders = [("2000", a, b), ("2000", b, a), *([(b, "1", a)] if words[0] else [])]
    elif signs[0] != signs[1] and not all(words):
        return False
    else:
        orders = [(a, b, c), (c, b, a), (c, a, b)]
    for year, month, day in orders:
        try:
            if len(year) in (2, 4) and 2000 <= datetime(
                    int(year) + (2000 if len(year) == 2 else 0), int(month), int(day)).year < 2100:
                return True
        except ValueError:
            continue
    return False


def _spelled(text: str) -> tuple[dict[str, int], bool] | None:
    """The year and minute of a day and a time of day whose signs `moment_of` does not read, as
    in 04/03/25 21.13, and whether these signs tell the two apart. In 20250304-0012 they do not:
    the second number may count something."""
    text = unicodedata.normalize("NFKC", text)
    for form in _SPELLED:
        found = form.fullmatch(text)
        if found is None or _WORDS.search(found["tail"]) or not _is_a_day(
                said := found.groupdict()):
            continue
        join, minute = found["join"], said.get("minute")
        joined = join.strip(" ,") in ("T", "t")
        if minute is None and not joined and not any(map(str.isalpha, found["tail"])):
            continue
        apart = joined or any(sign.isspace() or sign.isalpha() for sign in join) and join not in (
            said.get("one"), said.get("two"), said.get("sign"))
        whole = "c" in said or "nth" in said or any(map(str.isalpha, said["one"]))
        if apart or whole:
            marks = {"year": said["a"] if len(said["a"]) == 4 else None, "minute": minute}
            return ({name: int(number) for name, number in marks.items() if number},
                    joined or apart and whole and said.get("sign") != "")
    return None


def _in_a_row(text: str) -> bool:
    """Whether digits alone are a day and a time of day: 20250304211005."""
    try:
        return len(text) in (12, 14) and text.isdecimal() and 2000 <= datetime.fromisoformat(
            f"{text[:8]}T{text[8:]}").year < 2100
    except ValueError:
        return False


class _Hour(NamedTuple):
    """A possible clock, including the written widths and separator of an hour and minute."""

    numbers: tuple[int, ...]
    half: bool
    marked: bool
    pattern: str | None

    def section(self) -> str | None:
        """The same unpadded numbering can grow from one digit to two."""
        if self.pattern and self.numbers[0] >= 10:
            return self.pattern[1:]
        return self.pattern


def _no_year(value: object, form: re.Pattern[str]) -> _Hour | None:
    """The numbers of a time of day, alone or behind a day, which comes again: 21h13, 9.13 PM,
    Mar 04, 09 PM. Other things have such numbers too, but without AM or PM."""
    found = form.fullmatch(unicodedata.normalize("NFKC", value)) if isinstance(
        value, str) and len(value) <= 64 else None
    if found is None or _WORDS.search(found["tail"]):
        return None
    said = found.groupdict()
    if said.get("minute") is None and not any(map(str.isalpha, found["tail"])):
        return None
    hour, half = int(found["hour"]), found["half"]
    if half:
        hour = hour % 12 + (12 if half in "Pp" else 0)
    before, after = (tuple(int(number) for name in names if (number := said.get(name)))
                     for names in (("a", "b"), ("minute", "second")))
    pattern = None
    if not before and len(after) == 1:
        pattern = re.sub(r"\d", "0", found[0][found.start("hour"):found.end("minute")])
    # Letters after the minutes alone can be a unit of measure.
    marked = any(map(str.isalpha, found[0][:found.start("tail")]))
    return _Hour((*before, hour, *after), half is not None, marked, pattern)


def _sixties(numbers: Iterable[int]) -> int:
    """Hours, minutes and seconds as one number, in the smallest of them."""
    whole = 0
    for number in numbers:
        whole = 60 * whole + number
    return whole


def _numbered(moved: Sequence[tuple[tuple[int, ...], tuple[int, ...]]],
              unpadded: bool) -> bool:
    """Whether things are counted, 3.08, 3.09, 4.01: from the first one, or with a turn where no
    clock has one. ``moved``: each number and the one after it."""
    follow, counted = 0, False
    for number, (one, other) in enumerate(moved):
        place = next(k for k, (a, b) in enumerate(zip(one, other, strict=True)) if a != b)
        if other[place] == one[place] + 1 and all(
                b in (0, 1, a) for a, b in zip(one[place + 1:], other[place + 1:], strict=True)):
            follow += 1
            counted |= number == 0 and one[place] < 2 or any(
                b < a < 20 for a, b in zip(one[place + 1:], other[place + 1:], strict=True))
    if counted and follow >= 0.9 * len(moved):
        return True
    if not unpadded:
        return False
    if all(a > b for a, b in moved):
        moved = [(b, a) for a, b in reversed(moved)]
    if not all(a < b for a, b in moved):
        return False
    # A position out of a fixed total, or sections whose second number starts over.
    first, total = moved[0][0]
    return first <= 1 and all(a[1] == b[1] == total >= b[0] for a, b in moved) or (
        all(max(a[1], b[1]) < 10 for a, b in moved) and any(a[1] > b[1] for a, b in moved))


def _date_marks(text: str) -> dict[str, int] | None:
    """The year and minute that a date or a clock shows, readable or not; None for a text that
    does not look like one."""
    text = text.strip()
    if found := _ISO.fullmatch(text) or _CLOCK.fullmatch(text):
        return {name: int(part) for name, part in found.groupdict().items()
                if part and name in ("year", "minute")}
    if marks := {name: int(part) for mark in _LIKE_A_DATE.finditer(text)
                 for name, part in mark.groupdict().items() if part}:
        return marks
    spelled = _spelled(text)
    return spelled[0] if spelled and spelled[1] else None


def _like_dates(values: Iterable[object]) -> bool:
    """Whether every value looks like a date or a clock, readable or not."""
    return all(isinstance(value, str) and len(value) <= 64 and _date_marks(value) is not None
               for value in values)


def _is_a_name(value: object) -> bool:
    """Whether a time is written as things are named too, in one word and without all the signs
    of a date: 20250304T211005Z."""
    found = _ISO.fullmatch(value.strip()) if isinstance(value, str) and " " not in value else None
    return found is not None and (found["joined"] is not None or found["colon"] == "")


# A reading ------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Reading:
    """Where things are in the files of a chat.

    Attributes:
        messages: The path from a value of the file to the messages. Empty: the values are.
        text: The text of a message.
        speaker: Who says it; None in a record of a question and its answer.
        answer: The second text of such a record. Its two speakers are the names of the fields.
        time: When it was said.
        clock: The field with the time of day, where the date stands alone.
        first: What stands first in a date of digits.
        id: A value no other message of the conversation has.
        parent: The id of the message before it, in a tree (`Reading.node`).
        inside: The field in which a message holds its answers.
        version: The field that numbers the shown one of several versions of a message.
        conversation: The field of a message that names its conversation, when one list holds
            the messages of several.
        conversation_id: These four are fields of the record around the messages.
        title: The conversation's title.
        conversation_time: The conversation's own time.
        shown_end: The id of the last message of the shown line of a tree.
        newest_first: The file begins with the newest message.
        declined: Fingerprints of other text fields left out by an explicit choice.
        mend: The letters were saved wrongly (`chat_files.mended`).
        who: Who each speaker is, where that is known. A kept reading has the `speaker_mark` of
            each name.
    """

    messages: Path
    text: Path
    speaker: Path | None = None
    answer: Path | None = None
    time: Path | None = None
    clock: Path | None = None
    first: First = "day"
    id: Path | None = None
    parent: Path | None = None
    inside: str | None = None
    version: Path | None = None
    conversation: Path | None = None
    conversation_id: Path | None = None
    title: Path | None = None
    conversation_time: Path | None = None
    shown_end: Path | None = None
    label: Path | None = None
    fallback_id: Path | None = None
    fallback_time: Path | None = None
    signature: Path | None = None
    inline: bool = False
    newest_first: bool = False
    mend: bool = False
    declined: Sequence[str] | None = None
    who: Mapping[str, Who] = field(default_factory=dict[str, Who])

    @property
    def node(self) -> Path | None:
        """What ``parent`` names: the id, or the number of a message that holds its answers."""
        return (Step.KEY,) if self.parent == (Step.ABOVE,) else self.id

    def time_said(self, row: Row, version: int = -1) -> object:
        """The time of a message as the file writes it."""
        said = _with_clock(value_at(row, self.time, version), value_at(row, self.clock, version))
        if self.fallback_time and not said:
            return value_at(row, self.fallback_time, version)
        return said

    def moment(self, row: Row, version: int = -1, *, now_ms: int) -> tuple[object, Moment | None]:
        """The time of a message, as the file writes it and as it is read."""
        said = self.time_said(row, version)
        return said, moment_of(said, self.first, now_ms=now_ms)


_PLAIN: Final = frozenset({
    "first", "inside", "newest_first", "mend", "who", "inline", "declined"})
"""The fields of a `Reading` that are no path."""
_OF_ONE_FILE: Final = frozenset({"first", "newest_first", "mend"})
"""What each file says of itself (`_told`, `ConversationCount`), and nothing of the next one."""


def reading_of(fields: Mapping[str, object]) -> Reading:
    """The reading that `Reading` fields describe, with paths as `path_text` writes them."""
    return Reading(**cast(dict[str, Any], {
        name: path_of(value) if isinstance(value, str) and name not in _PLAIN else value
        for name, value in fields.items()}))


def speaker_mark(name: str) -> str:
    """What a kept reading has in the place of a speaker's name, which may be a phone number."""
    return sha16(["speaker", name])


def fields_of(reading: Reading) -> dict[str, object]:
    """What `reading_of` reads as ``reading`` for the files to come: where things are and who
    speaks, without the order of the dates and of the messages in the files it was found in."""
    found = {name: getattr(reading, name) for name in Reading.__dataclass_fields__
             if name not in _OF_ONE_FILE}
    found["who"] = {speaker_mark(name): who for name, who in reading.who.items()}
    return {name: value if name in _PLAIN else path_text(value)
            for name, value in found.items() if value is not None}


def _rows_at(messages: Path, values: Iterable[object]) -> tuple[list[Row], list[Row]]:
    """The conversations and the messages of the values of files, at most `_ROWS` of each. A
    record without messages, as a contact in a list beside, is no conversation."""
    home, inner = _split_path(messages)
    homes = list(islice((
        Row(held, key) for value in values for key, held in _within(value, home)
        if any(True for _ in _within(held, inner))), _ROWS))
    return homes, list(islice((
        Row(held, key) for row in homes for key, held in _within(row.record, inner)), _ROWS))


def fits(reading: Reading, values: Sequence[object]) -> bool:
    """Whether the values of a file have every field that the reading names. Two may be missing:
    a field beside the messages of a conversation of which the end was not read (`_Opened`);
    and the message before, when no other field names one, for not every version of a program
    writes a tree."""
    homes, held = _rows_at(reading.messages, values)
    rows = list(islice(laid_out(held, reading.inside), _ROWS))
    if reading.signature:
        return any(all(_has(row, path) for path in (
            reading.signature, reading.id, reading.speaker, reading.text) if path)
            for row in rows)
    whole = [row for row in homes if not (isinstance(row.record, _Opened) and row.record.cut)]
    own = reading.conversation_id
    if reading.fallback_id and any(_has(row, reading.fallback_id) for row in whole):
        own = reading.fallback_id
    around = (own, reading.title, reading.conversation_time, reading.shown_end)
    within = (reading.text, reading.speaker, reading.answer, reading.time, reading.clock,
              reading.id, reading.conversation)
    return bool(rows) and all(any(_has(row, path) for row in found)
                              for found, paths in ((whole, around if whole else ()),
                                                   (rows, within))
                              for path in paths if path) and (
        reading.parent is None or any(_has(row, reading.parent) for row in rows)
        or reading.inside is None and not _linked(rows, reading.id))


def _has(row: Row, path: Path) -> bool:
    """Whether a record has a field, be it empty."""
    if Step.OR in path:
        return any(_has(row, field) for field in _branches(path) if field)
    around = value_at(row, path[:-1])
    return isinstance(around, dict) and path[-1] in cast(dict[object, object], around) \
        or value_at(row, path) is not None


def _linked(rows: Sequence[Row], own: Path | None) -> bool:
    """Whether a field of a message holds the id of another one."""
    ids = {name for row in rows if (name := _key(row, own)) is not None}
    for row in rows:
        stack: list[object] = [row.record]
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                stack.extend(cast(dict[str, object], value).values())
            elif isinstance(value, list):
                stack.extend(cast(list[object], value))
            elif isinstance(value, str | int) and value in ids and value != _key(row, own):
                return True
    return False


type Chosen = Literal["messages", "text", "answer", "speaker", "time", "conversation"]


@dataclass(frozen=True, slots=True)
class Choices:
    """What a person says of the files.

    Attributes:
        fields: Where the messages and the fields of a message are; None for a field that no
            message has. The finder finds those that are not named.
        first: What stands first in a date of digits.
        newest_first: Whether the files begin with the newest message.
        interactive: A preview can ask the person to supply missing fields.
    """

    fields: Mapping[Chosen, Path | None] = field(default_factory=dict[Chosen, Path | None])
    first: First | None = None
    newest_first: bool | None = None
    interactive: bool = False

    def answered(self) -> set[About]:
        """What nobody has to ask about any more."""
        given: set[Answer | None] = {*self.fields}
        if self.first:
            given.add("date_order")
        if self.newest_first is not None:
            given.add("newest_first")
        return {about for about, answer in ANSWERED.items() if answer in given}


CHOICES_LEFT_OPEN: Final = Choices()


class NoField(Exception):
    """A field that the person chose is not in the files, or cannot be what it is chosen for."""

    def __init__(self, name: Chosen) -> None:
        super().__init__(name)
        self.name: Chosen = name


@dataclass(frozen=True, slots=True)
class Unsaid:
    """A sign that a message is no part of the talk, or not in the words of the one who sent
    it, though it stands among the others.

    Attributes:
        field: A field of the message. One that is not there says nothing.
        test: Whether ``value`` stands in it, anything else does, or it is there at all.
        value: What stands in it.
        kind: What it is counted as (`Passed`).
    """

    field: Path
    test: Literal["is", "is_not", "given"]
    value: object
    kind: Literal["unsaid", "forwarded"] = "unsaid"

    def of(self, row: Row) -> bool:
        if self.test == "given":
            return _has(row, self.field)
        said = value_at(row, self.field)
        return said is not None and (said == self.value) is (self.test == "is")


@dataclass(frozen=True, slots=True)
class Program:
    """What is stored about the files of a program.

    Attributes:
        software: Its name in the names of its Adds.
        title: Its name for people.
        reading: Where things are in them.
        file_list: The file with which it lists the files of an export. It holds no chat.
        unsaid: How they say that a message is hidden, a call to a tool, or forwarded.
        attached_text: Where the text of each attachment stands.
        fallback_text: The typed blocks of a message whose plain text may be empty.
        marks: What the program writes among the words of a text, and what it shows in its
            place: nothing for the mark of a citation, the name for the mark of a thing.
    """

    software: str
    title: str
    reading: Reading
    file_list: str | None
    owner: Path | None = None
    owner_prefix: str = ""
    people: bool = False
    unsaid: tuple[Unsaid, ...] = ()
    marks: tuple[tuple[re.Pattern[str], str], ...] = ()
    attached_text: Path | None = None
    fallback_text: str | None = None

    def matches(self, values: Sequence[object]) -> bool:
        """An export can supply all its text in the alternate typed blocks."""
        if fits(self.reading, values):
            return True
        if not self.fallback_text:
            return False
        path = (self.fallback_text,)
        if not fits(replace(self.reading, text=path), values):
            return False
        _, rows = _rows_at(self.reading.messages, values)
        return any(text_of(value_at(self.display(row), path))[0].strip() for row in rows)

    def display(self, row: Row) -> Row:
        """Apply the export's block rules before reading text or showing field examples."""
        if self.reading.inline:
            return row
        path = (self.fallback_text,) if self.fallback_text else self.reading.text
        blocks = value_at(row, path)
        if blocks is None or not self.fallback_text and not isinstance(blocks, list):
            return row
        shown: list[object] | None = None
        if isinstance(blocks, list):
            shown = []
            for part in cast(list[object], blocks):
                block = cast(dict[str, object], part) if isinstance(part, dict) else {}
                plain = not self.fallback_text and (isinstance(part, str) or "type" not in block)
                shown.append(cast(object, part) if plain or _writing(block.get("type")) else None)
        body: object = shown
        for index in reversed(range(len(path))):
            container = value_at(row, path[:index])
            key = path[index]
            if not isinstance(container, dict) or not isinstance(key, str):
                return row
            body = {**cast(dict[str, object], container), key: body}
        return row._replace(record=body)

    def omissions_for(self, reading: Reading) -> tuple[tuple[Unsaid, ...], Path | None] | None:
        """The visibility rules and the text field that identifies their message envelope."""
        known = self.reading
        if not self.unsaid or known.signature or not known.speaker or not reading.speaker:
            return None
        # A moved record must still belong to the same kind of reply tree.
        if reading.messages != known.messages and not (reading.parent and reading.node):
            return None
        base = known.speaker[:min(len(known.text), len(known.speaker)) - 1]
        while base and known.text[:len(base)] != base:
            base = base[:-1]
        if not base or any(sign.field[:len(base)] != base for sign in self.unsaid):
            return None
        speaker = known.speaker[len(base):]
        here = reading.speaker[:-len(speaker)]
        if not here or reading.speaker != here + speaker:
            return None
        body = here + known.text[len(base):]
        signs = tuple(replace(sign, field=here + sign.field[len(base):]) for sign in self.unsaid)
        return signs, None if body in _branches(reading.text) else body

    def shown(self, text: str) -> str:
        """The words of a text as the program shows them."""
        for mark, words in self.marks:
            text = mark.sub(words, text)
        return text


def _sign(entry: Mapping[str, Any]) -> Unsaid:
    test: Any = next(name for name in ("is", "is_not", "given") if name in entry)
    return Unsaid(path_of(entry["field"]), test, entry[test], entry.get("as", "unsaid"))


@cache
def programs() -> tuple[Program, ...]:
    """The stored descriptions, after what people published about these exports."""
    stored = json.loads(resources(__package__ or "").joinpath("chat_shapes.json").read_bytes())
    return tuple(Program(
        entry["software"], entry["title"], reading_of(entry["reading"]), entry.get("file_list"),
        path_of(entry["owner"]) if "owner" in entry else None,
        entry.get("owner_prefix", ""), entry.get("people", False),
        tuple(map(_sign, entry.get("unsaid", ()))),
        tuple((re.compile(mark["mark"]), mark["shown"]) for mark in entry.get("marks", ())),
        path_of(entry["attached_text"]) if "attached_text" in entry else None,
        entry.get("fallback_text"))
        for entry in stored)


def _day_only(value: object) -> bool:
    """A possible day without a clock, including eight digits written as a JSON number."""
    return (isinstance(value, str) and ":" not in value
            or isinstance(value, int) and 10_000_000 <= value < 100_000_000)


def _with_clock(date: object, clock: object) -> object:
    return f"{date} {clock}" if isinstance(clock, str) and _day_only(date) else date


type About = Literal["list", "text", "speaker", "exchange", "conversation", "time", "date",
                     "day_month", "order", "versions", "edits", "anew", "again", "me", "who"]


type Answer = Chosen | Literal["date_order", "newest_first", "who"]
"""What a person says of the files: a field, the order of dates or of the messages, or who
somebody is."""
ANSWERED: Final[Mapping[About, Answer | None]] = {
    "list": "messages", "text": "text", "speaker": "speaker", "exchange": "answer",
    "conversation": "conversation", "time": "time", "date": "time", "day_month": "date_order",
    "order": "newest_first", "me": "who", "who": "who",
    "versions": None, "edits": None, "anew": None, "again": None}
"""What answers each question. The command and the console's page ask by it."""
NOTES: Final[frozenset[About]] = frozenset(
    about for about, answer in ANSWERED.items() if answer is None)
"""The questions that nothing answers: the person who agrees to the preview has seen them."""
OPTIONAL: Final[frozenset[Answer]] = frozenset({"answer", "time", "conversation"})
"""The fields that a chat can be without."""


@dataclass(frozen=True, slots=True)
class Question:
    """Something the structure does not decide, and the fields or speakers it is about."""

    about: About
    names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Found:
    """A reading of a list of records as a chat.

    Attributes:
        reading: Where things are.
        questions: What is not certain about it.
        weight: How much it looks like a chat.
        said: The texts of its messages, to tell another list with the same ones.
        when: The times at which each text was said.
        program: The program that wrote the files, where that is known.
        stored: It was not found but stored before.
        possible_pair: The second text is constant and might be a label.
        replaced: The reading that a person agreed to before and that fits the files too, when
            he chose other fields now.
    """

    reading: Reading
    questions: tuple[Question, ...]
    weight: float
    said: frozenset[str] = field(repr=False)
    when: Mapping[str, Sequence[Moment]] = field(
        repr=False, default_factory=dict[str, list[Moment]])
    program: Program | None = None
    stored: bool = False
    replaced: Reading | None = None
    possible_pair: bool = False
    copies: tuple[tuple[About, Path, Path], ...] = ()

    def says(self, text: str, at: Moment | None) -> bool:
        """Whether one of its messages says a text, at the same time where that is known. Of two
        times without a zone or a clock one may be the other, written in another way, when they
        are less than two days apart."""
        known = self.when.get(text)
        return text in self.said if at is None or not known else any(
            abs(at.ms - one.ms) < (60_000 if at.absolute and one.absolute else 2 * _DAY_MS)
            for one in known)


# The lists of records in a sample -------------------------------------------------------------
@dataclass(slots=True)
class _Group:
    """The records of one list, and the value and key of the conversation they stand in."""

    rows: list[Row]
    home: Row


class _Survey:
    """Every list or map of records in a sample, by its path."""

    def __init__(self, files: Iterable[list[object]]) -> None:
        self.files = list(files)
        self.places: dict[Path, list[_Group]] = {}
        self.maps: set[Path] = set()
        self._members((), [(Row(None), list(map(Row, values))) for values in self.files], 0)

    def references(self, path: Path, values: Sequence[object]) -> bool:
        """Do these numbers identify records in another list?"""
        wanted = set(map(str, values))
        for other, groups in self.places.items():
            if not other or path == other:
                continue
            for group in groups:
                if len(group.rows) < len(wanted):
                    continue
                for name, first in islice(_leaves(group.rows[0], None), _FIELDS):
                    if not isinstance(first, str | int) or not str(first).isdecimal():
                        continue
                    ids = {str(key) for row in group.rows if (key := _key(row, name)) is not None}
                    if len(ids) == len(group.rows) and wanted <= ids:
                        return True
        return False

    def _members(self, path: Path, groups: list[tuple[Row, list[Row]]], depth: int) -> None:
        """The members of lists or maps that stand at one path."""
        kept: list[_Group] = []
        count = 0
        for home, rows in groups:
            if count >= _ROWS:
                break
            kept.append(_Group(rows[:_ROWS - count], home))
            count += len(kept[-1].rows)
        rows = [row for group in kept for row in group.rows]
        records = [row for row in rows if isinstance(row.record, dict)]
        if not rows or depth > _DEPTH or len(self.places) >= _PLACES:
            return
        if records and _is_map([cast(dict[str, object], row.record) for row in records]):
            self._inner(path, [(row, row.record) for row in records], depth)
        elif len(records) >= 0.8 * len(rows):
            for group in kept:
                group.rows = [row for row in group.rows if isinstance(row.record, dict)]
            self.places[path] = kept
            self._fields(path, [(row, cast(dict[str, object], row.record)) for row in records],
                         depth)
        elif _table(rows):
            self.places[path] = kept
        else:
            self._inner(path, [(row, row.record) for row in rows], depth)

    def _fields(self, path: Path, records: Sequence[tuple[Row, dict[str, object]]],
                depth: int) -> None:
        inner: dict[str, list[tuple[Row, object]]] = defaultdict(list)
        for home, record in records:
            for name, value in record.items():
                if isinstance(value, dict | list) and value:
                    inner[name].append((home, cast(object, value)))
        for name, nodes in inner.items():
            self._inner((*path, name), nodes, depth + 1)

    def _inner(self, path: Path, nodes: Sequence[tuple[Row, object]], depth: int) -> None:
        """The lists and objects that stand at one path, each in the conversation it is of."""
        lists = [(home, list(map(Row, cast(list[object], value))))
                 for home, value in nodes if isinstance(value, list) and value]
        if lists:
            self._members((*path, Step.EACH), lists, depth + 1)
        objects = [(home, cast(dict[str, object], value))
                   for home, value in nodes if isinstance(value, dict)]
        if not objects or depth > _DEPTH:
            return
        if _is_map([value for _, value in objects]):
            self.maps.add(path)
            self._members((*path, Step.MEMBER), [
                (home, [Row(member, key) for key, member in value.items()])
                for home, value in objects], depth + 1)
        else:
            self._fields(path, objects, depth)


def _table(rows: Sequence[Row]) -> bool:
    """Whether records are lists of cells: all as long, with a text among them."""
    cells = [cast(list[object], record) for row in rows if isinstance(record := row.record, list)]
    return len(cells) == len(rows) >= 2 and 2 <= len(cells[0]) <= 40 and all(
        len(row) == len(cells[0]) and not any(isinstance(cell, dict | list) for cell in row)
        for row in cells) and any(isinstance(cell, str) for cell in cells[0])


def _alike(records: Sequence[Mapping[str, object]]) -> bool:
    """Whether records share most of their fields."""
    names = Counter(name for record in records for name in record)
    mean = sum(map(len, records)) / len(records)
    return mean > 0 and sum(2 * n >= len(records) for n in names.values()) >= 0.5 * mean


def _is_map(objects: Sequence[dict[str, object]]) -> bool:
    """Whether the keys of objects at one path are ids or names of like members, and not the
    fields of a record: other keys in each, or, in a single one, three or more, or members that
    say their key themselves."""
    members = [member for value in objects[:64] for member in list(value.values())[:64]]
    if all(isinstance(member, list) for member in members):
        members = [cast(list[object], member)[0] if member else None for member in members]
    if len(members) < 2 or not all(isinstance(member, dict) for member in members):
        return False
    records = cast(list[dict[str, object]], members)
    if not _alike(records):
        return False
    if len(objects) > 1:
        names = {name for value in objects[:64] for name in list(value)[:64]}
        return 2 * len(names) > 3 * len(members) / len(objects[:64])
    return len(members) >= 3 or all(
        key in record.values() for key, record in zip(objects[0], records, strict=False))


def _inside(rows: Sequence[Row]) -> str | None:
    """The field in which records hold records of their own form."""
    for row in rows[:16]:
        record = cast(dict[str, object], row.record)
        for name, value in record.items():
            if isinstance(value, list) and value and len(record) > 2 and all(
                    isinstance(item, dict) and _shared(record, cast(dict[str, object], item), name)
                    for item in cast(list[object], value)[:4]):
                return name
    return None


def _shared(one: dict[str, object], other: dict[str, object], beside: str) -> bool:
    """Whether two records have most of their fields in common, not counting ``beside``."""
    both = len((one.keys() & other.keys()) - {beside})
    return both > 0 and 10 * both >= 6 * max(len(one.keys() - {beside}),
                                             len(other.keys() - {beside}))


def laid_out(rows: Iterable[Row], inside: str | None) -> Iterator[Row]:
    """Records that hold their answers, one after another, each with its number and the number
    of the one that holds it."""
    if inside is None:
        yield from rows
        return
    number = 0
    for row in rows:
        stack: list[tuple[object, int | None]] = [(row.record, None)]
        while stack:
            record, above = stack.pop()
            if not isinstance(record, dict):
                continue
            number += 1
            yield Row(cast(object, record), number, above)
            held = cast(dict[str, object], record).get(inside)
            if isinstance(held, list):
                stack.extend((item, number) for item in reversed(cast(list[object], held)))


# One list, read as a chat ---------------------------------------------------------------------
@dataclass(slots=True)
class _Text:
    """A field that holds writing: its texts by record, "" where it has none."""

    said: list[str]
    share: float
    distinct: float
    chars: int


@dataclass(slots=True)
class _Time:
    at: list[int | None]
    absolute: bool
    written: bool
    share: float
    first: First
    open: bool
    mean: float
    forward: bool
    clock: Path | None


def _leaves(row: Row, inside: str | None, messages: Path = (),
            maps: set[Path] | None = None, versions: set[str] | None = None,
            ) -> Iterator[tuple[Path, object]]:
    """The values of a record that may be a field of a message, by their paths."""
    if row.key is not None:
        yield (Step.KEY,), row.key
    if inside is not None:
        yield (Step.ABOVE,), row.above
    if isinstance(record := row.record, list):
        yield from (((place,), cell) for place, cell in enumerate(cast(list[object], record)))
        return
    stack: list[tuple[Path, object]] = [((), record)]
    while stack:
        path, value = stack.pop()
        if isinstance(value, dict):
            if len(path) <= 5 and (not path or not maps or (*messages, *path) not in maps):
                stack.extend(((*path, name), member) for name, member in reversed(
                    cast(dict[str, object], value).items()))
        elif isinstance(value, list):
            items = cast(list[object], value)
            if versions and len(path) == 1 and path[0] in versions and not _parts(items):
                stack.append(((*path, Step.LAST), items[-1]))
            elif _date_list(items) or _parts(items) and path != (inside,):
                yield path, items
        elif value is not None and value != "":
            yield path, value


class _Listing:
    """The records at one path as columns."""

    def __init__(self, path: Path, groups: list[_Group], maps: set[Path], now_ms: int,
                 choices: Choices, program: Program | None = None) -> None:
        self.path = path
        self.maps = maps
        self.now_ms = now_ms
        self.choices = choices
        everything = [row for group in groups for row in group.rows]
        self.inside = _inside(everything) if isinstance(everything[0].record, dict) else None
        self.groups = [replace(group, rows=list(laid_out(group.rows, self.inside)))
                       for group in groups]
        self.rows = [row for group in self.groups for row in group.rows][:2 * _ROWS]
        self.group = [number for number, group in enumerate(self.groups)
                      for _ in group.rows][:len(self.rows)]
        self.visible: set[int] | None = None
        if program and program.reading.messages == path:
            applied = _Applied(program.reading, program, now_ms)
            self.visible = {
                id(row) for group in self.groups for row, _, _ in applied.visible(
                    group.rows, applied.outline(group.home, group.rows))}
        lengths: dict[str, list[int]] = defaultdict(list)
        for row in self.rows:
            if isinstance(record := row.record, dict):
                for name, value in cast(dict[str, object], record).items():
                    if isinstance(value, list) and name != self.inside:
                        lengths[name].append(len(cast(list[object], value)))
        self.versions = {name for name, sizes in lengths.items()
                         if len(sizes) >= 0.9 * len(self.rows) and min(sizes) >= 1
                         and sum(size == 1 for size in sizes) >= 0.5 * len(sizes)}
        self.versions -= {name for name in self.versions if self._talks(name)}
        columns: dict[Path, list[object]] = {}
        counts: Counter[Path] = Counter()
        leaves = [dict(self.leaves(row)) for row in self.rows]
        for leaf in leaves:
            counts.update(leaf.keys())
        least = 0.2 * len(leaves)
        for name in dict.fromkeys(name for leaf in leaves for name in leaf):
            if counts[name] >= least and len(columns) < _FIELDS:
                columns[name] = [leaf.get(name) for leaf in leaves]
        chosen = choices.fields.get("text")
        if (chosen and chosen[-1] is Step.EACH and chosen[:-1] in columns and not program
                and any(_lines(value) for value in columns[chosen[:-1]])):
            columns[chosen] = columns.pop(chosen[:-1])
        elif chosen and Step.OR in chosen:
            branches = _branches(chosen)
            if any(path in columns for path in branches):
                for path in branches:
                    columns.pop(path, None)
                columns[chosen] = [value_at(row, chosen) for row in self.rows]
        self.columns = columns
        self.order = {name: place for place, name in enumerate(columns)}
        self.repeated: list[Path] = []
        self.roles, self.mine = self._sides()
        self.texts = self._texts()

    def leaves(self, row: Row) -> Iterator[tuple[Path, object]]:
        return _leaves(row, self.inside, self.path, self.maps, self.versions)

    def _talks(self, name: str) -> bool:
        """Whether role words name both sides of a talk in one of the lists at ``name``. These are
        conversations: the versions of a message are all of one speaker."""
        for row in self.rows:
            sides: dict[Path, set[Who | None]] = defaultdict(set)
            held = value_at(row, (name,))
            for member in cast(list[object], held)[:64] if isinstance(held, list) else ():
                for path, value in self.leaves(Row(member)):
                    sides[path].add(ROLES.get(value.lower()) if isinstance(value, str) else None)
            if any(None not in who and {"me", "ai"} <= who for who in sides.values()):
                return True
        return False

    def _texts(self, *, brief: bool = False) -> dict[Path, _Text]:
        """The fields with running prose, by how much of it is different, and those the person
        chose for a text."""
        found: dict[Path, _Text] = {}
        repeated: dict[Path, _Text] = {}
        size = len(self.rows)
        chosen = [self.choices.fields.get(name) for name in ("text", "answer")]
        for name, values in self.columns.items():
            if not any(isinstance(value, str | list) for value in values):
                continue
            said = [text_of(value)[0].strip() for value in values]
            filled = [text for text in said if text]
            if not filled or name not in chosen and len(filled) < 0.3 * size:
                continue
            distinct = len(set(filled))
            # A repeated reply may be one word. A role, address or date is no reply.
            if len(filled) == size and distinct == 1:
                value = filled[0]
                if (value.lower() not in ROLES and any(
                        c.isalpha() or unicodedata.category(c) == "So" for c in value)
                        and not _ADDRESS.match(value) and not _like_dates([value])
                        and moment_of(value, now_ms=self.now_ms) is None):
                    self.repeated.append(name)
            prose = sum(_WORDS.search(text) is not None and _ADDRESS.match(text) is None
                        and moment_of(text, now_ms=self.now_ms) is None for text in filled)
            if name not in chosen:
                if _like_dates(filled):
                    continue
                if brief:
                    if not any(word.lower() not in ROLES and not _ADDRESS.match(word)
                               and not any(map(str.isdecimal, word)) for word in filled):
                        continue
                elif prose < 0.3 * len(filled):
                    continue
            text = _Text(said, len(filled) / size, distinct / len(filled), sum(map(len, filled)))
            (found if brief or text.distinct >= 0.3 or name in chosen else repeated)[name] = text
        if not found and (mine := self.mine):
            # Answers that repeat take nothing from a chat in which the person's own words differ.
            # Successive snapshots repeat the same conversation.
            longest = Counter(self.group).most_common(1)[0][0]
            for name, text in repeated.items():
                own = [text.said[i] for i in mine if text.said[i]]
                local = [text.said[i] for i in mine if self.group[i] == longest and text.said[i]]
                if own and (len(set(own)) >= 0.3 * len(own)
                            or len(set(local)) >= max(2, 0.3 * len(local))):
                    found[name] = text
        return dict(sorted(found.items(), key=lambda item: -item[1].chars * item[1].distinct))

    def _sides(self) -> tuple[Path | None, list[int]]:
        """The field naming both sides of the talk and the records of the person."""
        for name, values in self.columns.items():
            who = [ROLES.get(value.lower()) if isinstance(value, str) else None
                   for value in values]
            if None not in who and {"me", "ai"} <= {*who}:
                return name, [i for i, one in enumerate(who) if one == "me"]
        return None, []

    def same(self, one: Path, other: Path) -> bool:
        """Whether two fields hold the same writing, one perhaps cut or with marks around it."""
        pairs = [(a, b) for a, b in zip(self.texts[one].said, self.texts[other].said, strict=True)
                 if a and b]
        return bool(pairs) and sum(a in b or b in a for a, b in pairs) >= 0.95 * len(pairs)

    def _short(self) -> dict[Path, _Text]:
        """Short texts beside a date can be offered with their speakers."""
        dates = {path for path, column in self.columns.items() if sum(
            moment_of(value, now_ms=self.now_ms) is not None for value in column) > len(column) / 2}
        if not dates:
            return {}
        return {path: text for path, text in self._texts(brief=True).items()
                if path not in dates and len(set(text.said)) > 1}

    def offer(self, survey: _Survey) -> Found | None:
        """Ask for a field when the messages are too short or the names too rare."""
        chosen = self.choices.fields
        if "answer" in chosen or "speaker" in chosen and "text" in chosen:
            return None
        if not self.path and len(self.rows) == 1 and not chosen:
            return None
        if not self.texts and self.roles:
            self.texts = self._texts(brief=True)
            found = self.found()
            if not found or not found.reading.speaker:
                return None
            if any(q.about == "text" for q in found.questions):
                return found
            question = Question("text", tuple(map(path_text, self.texts)))
            return replace(found, questions=(*found.questions, question))
        if self.texts:
            return self._offer(survey, chosen.get("text") or next(iter(self.texts)))

        self.texts = self._short()
        options: list[tuple[int, Found]] = []
        for text in list(self.texts)[:4]:
            if text == chosen.get("speaker"):
                continue
            found = self._offer(survey, text)
            if found and found.reading.time:
                # Prefer speech in the text and names in the speaker column.
                speech = sum(not word.isalpha() for word in self.texts[text].said if word)
                options.append((speech, found))
        return max(options, key=lambda pair: (pair[0], pair[1].weight))[1] if options else None

    def _offer(self, survey: _Survey, text: Path) -> Found | None:
        chosen = self.choices.fields
        if text not in self.texts:
            return None
        said = self.texts[text].said
        speakers: dict[Path, list[object]] = {}
        for path, column in self.columns.items():
            if path in (text, chosen.get("conversation")) or chosen.get("speaker") not in (
                    None, path):
                continue
            values = [value for body, value in zip(said, column, strict=True) if body]
            if not all(isinstance(x, str | int) and str(x).strip() for x in values):
                continue
            distinct = len(set(values))
            if distinct == 1 and len(values) > 1 and "text" in chosen:
                # The chosen text may include only one of the speakers in the file.
                distinct = len({x for x in column if isinstance(x, str | int) and str(x).strip()})
            if len(values) > 1 and not (2 <= distinct <= MAX_SPEAKERS):
                continue
            if (distinct == len(values) and all(str(x).isdecimal() for x in values)
                    and not survey.references(self.path, values)):
                continue
            if not any(_like_dates([x]) or moment_of(x, now_ms=self.now_ms) for x in values):
                speakers[path] = values
        # The two sides can write in different fields.
        separate = not speakers and self.roles and not all(said) and "text" not in chosen
        if separate and self.roles:
            speakers[self.roles] = self.columns[self.roles]
        if not speakers:
            return None
        paths = sorted(speakers, key=lambda name: len(set(speakers[name])))
        attempt = _Attempt(self, text)
        proposed: dict[Chosen, Path | None] = {**chosen, "text": text, "speaker": paths[0]}
        attempt.chosen = proposed
        found = attempt.found()
        if not found:
            return None
        questions = list(found.questions)
        if not separate and "speaker" not in chosen:
            questions.append(Question("speaker", tuple(map(path_text, paths))))
        if not found.reading.conversation and "conversation" not in chosen and not any(
                question.about == "conversation" for question in questions):
            groups = [name for name in paths if len(set(speakers[name])) < attempt.size]
            if groups and len(paths) > 1:
                first = speakers[groups[0]]
                if any(not _finer(first, other) or not _finer(other, first)
                       or other != first and all(type(x) is type(y) for x, y in zip(
                           first, other, strict=True))
                       for other in (speakers[name] for name in paths[1:])):
                    questions.append(Question("conversation", tuple(map(path_text, groups))))
        if "text" not in chosen and (separate or len(self.rows) == 1
                                     or len(self.texts) > 1) and not any(
                question.about == "text" for question in questions):
            questions.append(Question("text", tuple(map(path_text, self.texts))))
        return replace(found, questions=tuple(questions)) if questions else None

    def found(self) -> Found | None:
        """The reading with the first text that more than one speaker fills.

        Raises:
            NoField: A chosen field is not among these records.
        """
        chosen = self.choices.fields
        for name, path in chosen.items():
            if name != "messages" and path is not None and path not in (
                    self.texts if name in ("text", "answer") else self.columns):
                raise NoField(name)
        if len(self.rows) < (1 if "text" in chosen else 2):
            return None
        texts = [text] if (text := chosen.get("text")) else [
            name for name in self.texts if name != chosen.get("answer")][:4]
        for name in texts:
            if found := _Attempt(self, name).found():
                return found
        return None


def _finer(one: Sequence[object], other: Sequence[object]) -> bool:
    """Whether each value of one field stands beside one value of the other only."""
    seen: dict[object, object] = {}
    return all(seen.setdefault(a, b) == b for a, b in zip(one, other, strict=True))


class _Attempt:
    """One text field of a listing, and everything else beside it."""

    def __init__(self, listing: _Listing, text: Path) -> None:
        self.listing = listing
        self.text = text
        self.at = [i for i, said in enumerate(listing.texts[text].said) if said and (
            listing.visible is None or id(listing.rows[i]) in listing.visible)]
        self.size = len(self.at)
        self.home: list[object] = [listing.group[i] for i in range(len(listing.rows))]
        self.questions: list[Question] = []
        self.chosen = listing.choices.fields

    def _beside(self, name: Path) -> list[object]:
        """A field's values in the messages that have the text."""
        values = self.listing.columns[name]
        return [values[i] for i in self.at]

    def _ask(self, about: About, *names: Path) -> None:
        self.questions.append(Question(about, tuple(map(path_text, names))))

    def found(self) -> Found | None:
        if not self.at:
            return None
        listing, chosen = self.listing, self.chosen
        roles = [name for name in listing.columns if name != self.text and all(
            isinstance(value, str) and value.lower() in ROLES for value in self._beside(name))]
        unique = self._unique({self.text, *roles, *filter(None, [chosen.get("speaker")])})
        dates = self._dates({self.text, *roles})
        tree = self._tree(unique, dates)
        dated = {name for name in dates if dates[name].share >= 0.5}
        # The clock of a quick chat stays the same over some messages, as the name of one does.
        neighbours = self._steps(None)
        hours = set[Path]() if dated else {
            name for name in listing.columns if name not in (self.text, *roles)
            and self._like_an_hour(name, neighbours)}
        hours.update(when.clock for when in dates.values() if when.clock)
        split = chosen["conversation"] if "conversation" in chosen else self._split(
            {self.text, *roles, *unique, *(tree or ()), *hours, *filter(None, [
                chosen.get("speaker")]), *(
                name for name in dated if not self._names_a_talk(name, dates))})
        if split:
            values = listing.columns[split]
            self.home = [(group, values[i]) for i, group in enumerate(listing.group)]
        steps = self._steps(tree) if split or tree else neighbours
        # A hidden parent can leave no two shown messages joined by a direct reply.
        time = self._time(dates, steps or self._steps(None), unique)
        taken = {self.text, *unique, *hours, *(tree or ()), *([split] if split else [])}
        text, answer = self.text, chosen.get("answer")
        possible_pair = False
        if answer or "speaker" in chosen:
            speaker, rate = None if answer else chosen.get("speaker"), 0.5
        else:
            speaker, rate = self._speaker(roles, {*taken, *(
                name for name in listing.columns if name == time or _like_dates(
                    filter(None, self._beside(name))))}, split)
        pair = [] if "answer" in chosen or chosen.get("speaker") else [
            name for name, text in listing.texts.items()
            if text.share >= 0.8 and text.distinct >= 0.5 and name != speaker]
        pair = [name for place, name in enumerate(pair) if not any(
            listing.same(name, before) for before in pair[:place])]
        if len(pair) >= 2 and speaker not in roles:
            self.questions = [question for question in self.questions
                              if question.about != "speaker"]
            self._ask("exchange", *sorted(pair, key=listing.order.__getitem__))
            text, answer = sorted(pair[:2], key=listing.order.__getitem__)
            speaker, rate = None, 0.5
        elif speaker is None and answer is None:
            # A constant reply can also be a label. Offer the pair only as a question.
            if pair != [text] or not listing.repeated or (
                    listing.texts.keys() - set(listing.repeated) != {text}):
                return None
            answer = listing.repeated[0]
            possible_pair = True
            self._ask("exchange", text, *listing.repeated)
            rate = 0.5
        elif speaker is not None:
            rivals = [name for name, other in listing.texts.items()
                      if name not in (text, speaker)
                      and other.share >= 0.6 * listing.texts[text].share
                      and not listing.same(text, name)]
            if rivals:
                self._ask("text", text, *rivals)
                # Words that stand with one role each may be the names of those who have it. In a
                # longer chat a name comes again with another text.
                named = [name for name in rivals if speaker in roles and name in listing.columns
                         and all(isinstance(value, str) and len(value) <= 64
                                 for value in self._beside(name))
                         and _finer(self._beside(name), self._beside(speaker))
                         and (self.size < 8 or not _finer(self._beside(name), self._beside(text)))]
                if named and "speaker" not in {question.about for question in self.questions}:
                    self._ask("speaker", speaker, *named)
        asked = {question.about: question.names for question in self.questions}
        # Nobody says three things in one second: such a time may be when the conversation began,
        # unless it is after its messages, as when they were read.
        begun = {name for name, when in dates.items() if 3 * len(set(when.at)) <= self.size
                 and len({ms % 60_000 for ms in when.at if ms}) > 1 and not any(
                     a and b and a > b for a, b in zip(
                         when.at, dates[time].at if time else (), strict=False))}
        if split is None and "conversation" not in asked and (groups := self._grouped(
                {*taken, *(dates.keys() - begun), *(name for name in (speaker, answer) if name)})):
            self._ask("conversation", *groups)
            asked["conversation"] = self.questions[-1].names
        # Two values may be the two sides of every conversation, and no names; and where a field
        # that is read as the conversation may be the speaker, the speaker may be another.
        if speaker and speaker not in roles and "speaker" not in asked \
                and (split or len({*self._beside(speaker)} - {None}) == 2):
            others = [name for name in asked.get("conversation", ())
                      if name not in map(path_text, (speaker, *dates, *hours))]
            if not others and split and len(set(self._beside(speaker))) == 2:
                # A pair of sides shared by several chats can hide different people.
                chats = self._beside(split)
                others = [path_text(name) for name in listing.columns if name not in taken
                          and name not in (speaker, *dates)
                          and (values := self._beside(name))
                          and all(isinstance(x, str) for x in values)
                          and values != chats and _finer(chats, values) and _finer(values, chats)]
            if others:
                self.questions.append(Question("speaker", (path_text(speaker), *others)))
        if speaker and not tree and (edits := self._edits(speaker, dates)):
            self.questions.append(Question("edits", (str(edits),)))
        if tree and speaker not in roles and self._answers_of_people(tree, speaker):
            tree = None
        own = next((name for name in unique if not _like_dates(self._beside(name))
                    and (name not in dates or name in self.numbers and name != time)
                    and not (listing.inside and name == (Step.KEY,))
                    and (time or not self._like_an_hour(name, steps))), None)
        newest_first = listing.choices.newest_first
        if newest_first is None:
            newest_first = not dates[time].forward if time else _counted_down(
                self._beside(own) if own else (), steps)
        reading = self._around(Reading(
            listing.path, text, speaker, answer, time,
            dates[time].clock if time else None,
            dates[time].first if time else "day",
            own if tree is None or tree[0] == (Step.KEY,) and listing.inside else tree[0],
            tree[1] if tree else None, listing.inside, self._version(), split,
            newest_first=newest_first))
        said = listing.texts[text].said
        when: dict[str, list[Moment]] = defaultdict(list)
        for i, ms in zip(self.at, dates[time].at if time else (), strict=False):
            if time and ms is not None:
                when[said[i]].append(Moment(ms, dates[time].absolute))
        talks = self.size / len({self.home[i] for i in self.at})
        weight = math.log1p(listing.texts[text].chars) * (1 if talks >= 2 else 0.3) * (
            0.4 + rate) * (1.15 if time else 1) * (1.5 if speaker in roles else 1)
        answered = listing.choices.answered()
        # Identical columns are interchangeable only until a later record distinguishes them.
        fields: dict[About, Path | None] = {
            "text": text, "speaker": speaker, "time": time, "conversation": split}
        copies: tuple[tuple[About, Path, Path], ...] = tuple(
            (role, path, other) for role, path in fields.items()
            if path and role not in answered and role not in asked
            for other, column in listing.columns.items()
            if other != path and listing.columns[path] == column)
        return Found(reading, tuple(question for question in self.questions
                                    if question.about not in answered),
                     weight, frozenset(filter(None, said)), when, possible_pair=possible_pair,
                     copies=copies)

    # ids and trees ----------------------------------------------------------------------------
    def _unique(self, other: set[Path]) -> list[Path]:
        """The fields with another value in each message; a number, in each of a conversation."""
        found: list[Path] = []
        for name in self.listing.columns:
            values = self._beside(name)
            if name in other or name in self.listing.texts and self.size >= 8 or not all(
                    isinstance(value, str | int) and not isinstance(value, bool)
                    for value in values):
                continue
            own = {(self.home[i] if isinstance(value, int) else None, value)
                   for i, value in zip(self.at, values, strict=True)}
            if len(own) == self.size:
                found.append(name)
        return sorted(found, key=lambda name: name == (Step.KEY,))

    def _tree(self, unique: Sequence[Path],
              dates: Mapping[Path, _Time]) -> tuple[Path, Path] | None:
        """The id and the field that names the message before, in all but the first message of
        each conversation. A "reply to" that only some messages have is no tree, nor is a field
        with few values. In a chain each of the two names the other: the one whose message is the
        earlier one is named."""
        columns = self.listing.columns
        trees: list[tuple[Path, Path]] = []
        some = {name: [value for value in values if isinstance(value, str | int)]
                for name, values in columns.items() if name != self.text}
        some = {name: values[::len(values) // 32 + 1] for name, values in some.items()}
        for own in unique:
            place = {(self.home[i], value): i for i, value in enumerate(columns[own])
                     if value is not None}
            ids = {value for _, value in place}
            for name, first in some.items():
                if name == own or 2 * sum(value in ids for value in first) < len(first):
                    continue
                values = columns[name]
                linked = [(self.home[i], value) for i, value in enumerate(values)
                          if isinstance(value, str | int)
                          and place.get((self.home[i], value), i) != i]
                if len(linked) < max(1, 0.97 * len(place) - 1.05 * len(self.listing.groups)) \
                        or 2 * len(set(linked)) < len(linked):
                    continue
                # Short numbers are equal by chance; then each answers one that stands before it.
                steps = self._steps((own, name))
                ahead = sum(a < b for a, b in steps)
                if all(len(str(value)) >= 8 for _, value in linked) \
                        or not 0.05 * len(steps) < ahead < 0.95 * len(steps):
                    trees.append((own, name))
        return max(trees, key=lambda tree: self._onward(tree, dates), default=None)

    def _onward(self, tree: tuple[Path, Path], dates: Mapping[Path, _Time]) -> float:
        """How many answers are later than what they answer, by the times, or by the file."""
        steps = self._steps(tree)
        ways = [_straight(time.at, steps) for time in dates.values() if time.share >= 0.5]
        ahead = sum(a < b for a, b in steps) / len(steps) if steps else 0.0
        return ways.count(True) - ways.count(False) + ahead

    def _steps(self, tree: tuple[Path, Path] | None) -> list[tuple[int, int]]:
        """The pairs of messages (by their number among those with the text) of which the second
        answers the first or comes next."""
        homes = [self.home[i] for i in self.at]
        return _neighbours(homes) if tree is None else _answered(
            homes, *(self._beside(name) for name in tree))

    def _answers_of_people(self, tree: tuple[Path, Path], speaker: Path | None) -> bool:
        """Whether messages that answer the same one are mostly of different speakers. These are
        a talk of several people, where one speaker says a thing again in another version."""
        answers: dict[int, list[int]] = defaultdict(list)
        for above, own in self._steps(tree):
            answers[above].append(own)
        who = self._beside(speaker) if speaker else [None] * self.size
        forks = [len({who[own] for own in below}) > 1
                 for below in answers.values() if len(below) > 1]
        return 2 * sum(forks) > len(forks)

    def _edits(self, speaker: Path, dates: Mapping[Path, _Time]) -> int:
        """How many messages have the id of an earlier one or name it, when each of them is of
        the speaker of that one: they may be edits of it. Answers name those of others too."""
        rows = self.listing.rows
        place: dict[object, int] = {}
        for name in self.listing.columns:
            values = self._beside(name)
            if name not in self.listing.texts and name not in dates and all(
                    isinstance(value, str) and len(value) >= 8 and " " not in value
                    for value in values) and 10 * len(set(values)) >= 7 * self.size:
                for k, value in enumerate(values):
                    place.setdefault((self.listing.group[self.at[k]], value), k)
        pairs = {(first, k) for k, i in enumerate(self.at) for _, value in (
            self.listing.leaves(rows[i]) if place else ()) if isinstance(value, str)
            and (first := place.get((self.listing.group[i], value), k)) != k}
        if not pairs:
            return 0
        # An event label can change when the author stays the same.
        candidates = {speaker}
        for question in self.questions:
            if question.about == "speaker":
                candidates.update(map(path_of, question.names))
        for candidate in candidates:
            if candidate in self.listing.columns:
                who = self._beside(candidate)
                if all(who[first] is not None and who[first] == who[k] for first, k in pairs):
                    return len(pairs)
        return 0

    def _version(self) -> Path | None:
        """The field that numbers the shown version, when the text stands in versions."""
        if len(self.text) < 2 or self.text[1] is not Step.LAST:
            return None
        lists = [cast(list[object], held) if isinstance(held := value_at(row, self.text[:1]), list)
                 else [] for row in self.listing.rows]
        fits = [name for name, values in self.listing.columns.items() if all(
            isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(held)
            for value, held in zip(values, lists, strict=True))]
        return fits[0] if len(fits) == 1 and any(len(held) > 1 for held in lists) else None

    # conversations ----------------------------------------------------------------------------
    def _names_a_talk(self, name: Path, dates: Mapping[Path, _Time]) -> bool:
        """Whether times name the conversations that began then (`_is_a_name`): another field
        tells more times, and not the same ones only more exactly."""
        begun = dates[name].at
        exact = 1_000 if any(ms and ms % 60_000 for ms in begun) else 60_000
        return all(value is None or _is_a_name(value) for value in self._beside(name)) and any(
            time.share >= 0.5 and len(set(time.at)) > len(set(begun)) and any(
                a is not None and b is not None and abs(a - b) >= exact
                for a, b in zip(begun, time.at, strict=True)) for time in dates.values())

    def _split(self, other: set[Path]) -> Path | None:
        """The field that names a message's conversation in one list of several: it stays the
        same over a run of messages."""
        runs: dict[Path, tuple[int, int]] = {}
        for name in self.listing.columns:
            values = self._beside(name)
            if name in other or name in self.listing.texts and self.size >= 8 or not all(
                    isinstance(value, str | int) and not isinstance(value, bool)
                    for value in values):
                continue
            pairs = [(self.home[a], x) != (self.home[b], y) for a, b, x, y in zip(
                self.at, self.at[1:], values, values[1:], strict=False)]
            distinct = len({(self.home[i], value) for i, value in zip(
                self.at, values, strict=True)})
            groups = len({self.home[i] for i in self.at})
            if distinct > groups and 2 * distinct <= self.size \
                    and 1 + sum(pairs) <= 1.5 * distinct:
                runs[name] = distinct, 1 + sum(pairs)
        if not runs:
            return None
        finest = max(runs, key=lambda name: runs[name][0])
        rest = [name for name in runs if name != finest]
        if not all(_finer(self._beside(finest), self._beside(name)) for name in rest) \
                or runs[finest][0] < 3 or runs[finest][0] != runs[finest][1]:
            self._ask("conversation", finest, *rest)
        return finest

    def _grouped(self, other: set[Path]) -> list[Path]:
        """The fields that stay the same for longer than chance would have it. Such a field may
        name the conversation of a message in a list that mixes several."""
        steps = self._steps(None)
        found: list[Path] = []
        for name in self.listing.columns:
            values = self._beside(name)
            if name in other or not all(
                    isinstance(value, str | int) and not isinstance(value, bool)
                    for value in values) or 2 * len(set(values)) > self.size:
                continue
            homes: dict[object, Counter[object]] = defaultdict(Counter)
            for i, value in zip(self.at, values, strict=True):
                homes[self.home[i]][value] += 1
            sizes = {home: counts.total() for home, counts in homes.items()}
            chance = sum((sizes[home] - 1) * (1 - sum(
                count * count for count in counts.values()) / sizes[home] ** 2)
                for home, counts in homes.items())
            if chance >= 1 and sum(values[a] != values[b] for a, b in steps) <= 0.6 * chance:
                found.append(name)
        return found

    # times ------------------------------------------------------------------------------------
    def _dates(self, other: set[Path]) -> dict[Path, _Time]:
        """The fields whose values are times, whether or not they run with the messages. A date
        without a time of day is read with the clock that stands beside it. One that is digits
        alone (``numbers``) may be a number of another kind."""
        clocks = [name for name in self.listing.columns if name not in other and all(
            isinstance(value, str) and _CLOCK.fullmatch(value.strip())
            for value in self._beside(name))]
        clock = clocks[0] if len(clocks) == 1 else None
        self.numbers: set[Path] = set()
        steps, first = self._steps(None), self.listing.choices.first
        found: dict[Path, _Time] = {}
        for name in self.listing.columns:
            values = self._beside(name)
            present = [value for value in values if value is not None]
            if name in other or not present or any(isinstance(value, bool) for value in present):
                continue
            fits: dict[First, list[Moment | None]] = {}
            paired = None
            if clock and all(map(_day_only, present)):
                fits = _orders(list(map(_with_clock, values, self._beside(clock))), steps,
                               first, self.listing.now_ms)
                if fits:
                    paired = clock
                    if all(str(value).strip().isdecimal() for value in present):
                        self.numbers.add(name)
            if not (fits := fits or _orders(values, steps, first, self.listing.now_ms)):
                continue
            likely, at = next(iter(fits.items()))
            known = [moment for moment in at if moment is not None]
            found[name] = _Time(
                [moment and moment.ms for moment in at],
                all(moment.absolute for moment in known),
                paired is not None or any(_written(value) for value in present),
                len(known) / self.size, likely, len(fits) > 1,
                sum(moment.ms for moment in known) / len(known), True, paired)
        return found

    def _time(self, dates: dict[Path, _Time], steps: Sequence[tuple[int, int]],
              unique: Sequence[Path]) -> Path | None:
        """The time of a message: the field the person chose; else, of the fields that run with
        the messages, a written date before a number, and of several within a day one with its
        zone, else the earliest."""
        running: list[Path] = []
        tied: list[Path] = []
        for name, time in dates.items():
            forward = _straight(time.at, steps)
            if time.share < 0.5 or name in self.numbers:
                continue
            if forward is not None:
                time.forward = forward
                running.append(name)
            elif not _moves(time.at, steps) and any(
                    time.at[a] is not None and time.at[a] == time.at[b] for a, b in steps):
                tied.append(name)
        # A constant date beside a running clock may belong to an account.
        running = running or tied
        if "time" in self.chosen:
            best = self.chosen["time"]
            if best is not None and best not in dates:
                raise NoField("time")
            return self._in_order(best, dates)
        if not running:
            still = [name for name, time in dates.items()
                     if time.share >= 0.5 and (time.written or name in unique)]
            if still:
                self._ask("time", *still)
            elif odd := self._not_understood(steps, dates):
                self._ask("date", odd)
            return None
        most = max(dates[name].share for name in running)
        full = [name for name in running if dates[name].share >= most - 0.02]
        near = min(dates[name].mean for name in [
            name for name in full if dates[name].written] or full)
        close = [name for name in full if abs(dates[name].mean - near) <= _DAY_MS]
        best = min(close, key=lambda name: (
            not dates[name].absolute, not dates[name].written, dates[name].mean))
        odd = self._not_understood(steps, dates, best)
        if odd and not dates[best].written:  # a number that runs may be an id
            self._ask("date", odd)
            return None
        rivals = [name for name in full if name not in close] + ([odd] if odd else [])
        if rivals:
            self._ask("time", best, *rivals)
        return self._in_order(best, dates)

    def _in_order(self, best: Path | None, dates: Mapping[Path, _Time]) -> Path | None:
        """The time, with the question what its digits mean where that is open."""
        if best is not None and dates[best].open:
            self.questions.append(_which_order(best, self._beside(best), dates[best].first))
        return best

    def _not_understood(self, steps: Sequence[tuple[int, int]], dates: Mapping[Path, _Time],
                        best: Path | None = None) -> Path | None:
        """A field that looks like a date or a clock in every message and cannot be read. Beside
        the time that is read, only one that says another; without one, also numbers that run
        with the messages as a clock does."""
        read = {self.text, *dates}
        if best and (clock := dates[best].clock):
            read.add(clock)
        fields = {name: self._beside(name) for name in self.listing.columns if name not in read}
        for name, values in fields.items():
            if _like_dates(values) and (
                    best is None or self._another_time(values, dates[best].at, steps)):
                return name
        return next((name for name, values in fields.items() if best is None and (
            self._like_a_clock(values, steps) or self._like_a_day(values, steps)
            or self._like_an_hour(name, steps))), None)

    def _another_time(self, said: Sequence[object], at: Sequence[int | None],
                      steps: Sequence[tuple[int, int]]) -> bool:
        """Whether dates that cannot be read change with the messages and say other times than
        ``at``: another year, or another minute, or without a clock another day."""
        values = list(map(str, said))
        changes = sum(values[a] != values[b] for a, b in steps)
        same = 0
        for value, ms in zip(values, at, strict=True):
            marks = _date_marks(value) or {}
            near = [datetime.fromtimestamp(((ms or 0) + shift * _DAY_MS) / 1000, UTC)
                    for shift in (-1, 0, 1)]
            same += marks.get("year", near[1].year) in {day.year for day in near} and (
                (marks["minute"] - near[1].minute) % 15 == 0 if "minute" in marks else
                bool({day.day for day in near} & set(map(int, _SHORT_NUMBER.findall(value)))))
        return changes > 0 and same < 0.8 * self.size

    def _like_a_clock(self, values: Sequence[object], steps: Sequence[tuple[int, int]]) -> bool:
        numbers = [number for value in values if (number := _long_number(value)) is not None]
        if len(numbers) != self.size or _straight(numbers, steps) is None:
            return False
        first, last = min(numbers), max(numbers)
        changes = _moves(numbers, steps)
        if len(changes) >= 3:
            # In a short extract a counter spanning much of its epoch is weak evidence.
            return last - first < first * min(1, len(changes) / 30)
        # With only two ticks require a plausible span in days, seconds or milliseconds.
        return (len(set(changes)) == 2 and 0 < first <= last <= self.listing.now_ms
                and last - first < math.sqrt(first))

    def _like_a_day(self, values: Sequence[object], steps: Sequence[tuple[int, int]]) -> bool:
        """Whether numbers that may be a day and a time of day run with the messages."""
        if not all(isinstance(value, str | int) and len(said := str(value).strip()) <= 64 and (
                _in_a_row(said) or not isinstance(value, int) and _spelled(said))
                for value in values):
            return False
        numbers = [int("".join(filter(str.isdecimal, str(value)))) for value in values]
        return bool(_moves(numbers, steps)) and _straight(numbers, steps) is not None

    def _like_an_hour(self, name: Path, steps: Sequence[tuple[int, int]]) -> bool:
        """Whether numbers that may be a time of day are one: with AM or PM; or they run with the
        messages, a clock alone also past midnight, and do not count things; or they are many
        clocks of a day, whatever time lies between them."""
        for form in _NO_YEAR:
            read: list[_Hour] = []
            for value in self._beside(name):
                if (one := _no_year(value, form)) is None:
                    break
                read.append(one)
            if len(read) < self.size or len({len(item.numbers) for item in read}) != 1:
                continue
            if all(item.half for item in read):
                return True
            said = [item.numbers for item in read]
            moved = [(said[a], said[b]) for a, b in steps if said[a] != said[b]]
            pattern = read[0].pattern if all(
                item.pattern == read[0].pattern for item in read) else None
            fixed = bool(pattern and pattern.startswith("00"))
            marked = all(item.marked for item in read)
            if len(moved) < 2:
                if moved and len(read) >= 3 and fixed and marked:
                    return True
                continue
            section = next((item.pattern for item in read
                            if item.pattern and not item.pattern.startswith("00")), None)
            if _numbered(moved, bool(section and all(item.section() == section for item in read))):
                continue
            day = math.inf if "a" in form.groupindex else 24 * 60 ** (len(said[0]) - 1)
            gaps = [(_sixties(other) - _sixties(one)) % day for one, other in moved]
            # Across an hour boundary the minutes can wrap while the pace stays under an hour.
            if section and not marked and len(moved) < _MANY_MINUTES:
                if (all(a[0] == b[0] for a, b in moved)
                        or any(min(gap, day - gap) >= 60 for gap in gaps)):
                    continue
            ahead = sum(2 * gap < day for gap in gaps)
            if len(moved) >= 3 and not 0.1 * len(moved) < ahead < 0.9 * len(moved):
                return True
            # In short files, check the written precision and the span in either direction.
            if fixed and len(set(said)) >= 3:
                span = sum(gaps)
                if marked or min(said)[0] < 10 or min(span, len(gaps) * day - span) <= day / 4:
                    return True
            # Lengths of time seldom reach a dozen minutes or hours.
            if day < math.inf and max(said)[0] > 12 \
                    and len({numbers[1] for numbers in said}) >= _MANY_MINUTES:
                return True
        return False

    # speakers ---------------------------------------------------------------------------------
    def _speaker(self, roles: Sequence[Path], other: set[Path],
                 split: Path | None) -> tuple[Path | None, float]:
        """The field that says who is speaking, and how often it changes."""
        rates: dict[Path, float] = {}
        parts: dict[Path, list[object]] = {}
        many: list[Path] = []
        steps = self._steps(None)
        for name in self.listing.columns:
            values: list[object] = [None if value is None or isinstance(value, float | list) else
                                    (isinstance(value, bool), value)
                                    for value in self._beside(name)]
            distinct = len(set(values) - {None})
            changes = sum(values[a] != values[b] for a, b in steps)
            if name in other or distinct < 2 or not changes or 3 * values.count(None) > self.size:
                continue
            rates[name], parts[name] = changes / len(steps), values
            if self.size < 2 * distinct <= 1.5 * self.size and isinstance(
                    self._beside(name)[0], str):
                many.append(name)
        if named := [name for name in roles if name in rates]:
            role = min(named, key=lambda name: (len(name), self.listing.order[name]))
            best = self._of_one_role(role, other)
            return best, rates.get(best, rates[role])
        # A chosen text field may hold just one side of an otherwise complete exchange.
        if "text" in self.chosen and self.listing.roles and self.listing.roles in roles:
            return self.listing.roles, 0.0

        def near(names: Sequence[Path]) -> list[Path]:
            most = max((rates[name] for name in names), default=0)
            return [name for name in names if rates[name] >= 0.5 * most]

        # A field that some messages do not have says who speaks when it divides the messages
        # more finely than those that all have.
        few = [name for name in rates if 2 * len({*parts[name]} - {None}) <= self.size >= 4]
        full = near([name for name in few if 20 * parts[name].count(None) <= self.size])
        fields = near([name for name in few if name in full or all(
            _finer(parts[name], parts[rival]) for rival in full)])
        if not fields:
            return None, 0.0
        # The same names in two fields of a message are who speaks and who is spoken to.
        names = {name: {value for value in self._beside(name) if value not in (
            None, 0, 1, "0", "1")} for name in fields}
        people = [name for name in fields if any(
            parts[name] != parts[rival] and len(names[name] & names[rival]) > 1
            for rival in fields)]
        fields = people or fields
        whole = [name for name in fields
                 if all(_finer(parts[name], parts[rival]) for rival in fields)]
        best = min(whole or fields, key=lambda name: (
            20 * parts[name].count(None) > self.size, self._look(name, rates)))
        others = [name for name in fields if name != best and (
            not whole or parts[name] != parts[best] and (
                name in people or not self._tells_a_side(name, best)))]
        if not people:
            others += [name for name in near([best, *many]) if name in many]
        if others:
            self._ask("speaker", best, *others)
            # Two independent labels that divide the messages alike may identify the chat.
            if split is None and (not whole or any(
                    _finer(parts[others[0]], parts[name]) and _finer(parts[name], parts[others[0]])
                    for name in others[1:])):
                self._ask("conversation", best, *others)
        return best, rates[best]

    def _tells_a_side(self, name: Path, best: Path) -> bool:
        """Whether a field that divides the messages no finer than the speaker says no other
        thing: the same people in other words; a number of another kind; a yes or no, with yes
        of one speaker; or a side, when most speakers are in one of several conversations only,
        as people are."""
        beside, speakers = self._beside(name), self._beside(best)
        if _finer(beside, speakers):
            return True
        sides = set(beside)
        if sides <= {None, 0, 1}:
            return len({who for who, side in zip(speakers, beside, strict=True) if side}) == 1
        if isinstance(speakers[0], str) and not isinstance(beside[0], str) and len(sides) > 2:
            return True
        homes = {(self.home[i], who) for i, who in zip(self.at, speakers, strict=True)}
        seen = Counter(who for _, who in homes)
        return len({home for home, _ in homes}) > 1 \
            and 2 * list(seen.values()).count(1) > len(seen)

    def _look(self, name: Path, rates: Mapping[Path, float]) -> tuple[object, ...]:
        """The order in which fields that may be the speaker are offered: words before numbers
        before flags."""
        values = [value for value in self._beside(name) if value is not None]
        return (isinstance(values[0], bool), not isinstance(values[0], str),
                -round(rates[name], 1), len(name), self.listing.order[name])

    def _of_one_role(self, role: Path, other: set[Path]) -> Path:
        """The speaker beside a field of role words. One role may only say the kind of a record:
        another field then divides its messages among several people of one conversation, whose
        names come again and stand in no other role. This is asked, and that field is read when
        nearly all the messages have a name."""
        said = [str(value).lower() for value in self._beside(role)]
        for name in self.listing.columns:
            values = self._beside(name)
            if name in other or name == role or not all(
                    value is None or isinstance(value, str) for value in values):
                continue
            mine = [k for k, value in enumerate(values) if value and ROLES[said[k]] == "me"]
            people: dict[object, set[object]] = defaultdict(set)
            for k in mine:
                people[self.home[self.at[k]]].add(values[k])
            named = [k for k, value in enumerate(values) if value]
            if any(len(names) > 1 for names in people.values()) \
                    and sum(map(len, people.values())) < 0.8 * len(mine) \
                    and _finer([values[k] for k in named], [said[k] for k in named]):
                heard = [value for value, kind in zip(values, said, strict=True)
                         if ROLES[kind] != "leave_out"]
                best = (name, role) if heard.count(None) <= 0.05 * len(heard) else (role, name)
                self._ask("speaker", *best)
                return best[0]
        return role

    # the conversation's own fields ------------------------------------------------------------
    def _around(self, reading: Reading) -> Reading:
        """The id, title, time and shown end that the records around the messages have."""
        groups = self.listing.groups
        inner = _split_path(self.listing.path)[1]
        homes = [group.home for group in groups if isinstance(group.home.record, dict)
                 and len(inner) > 1]
        keyed = [group.home.key for group in groups if group.home.key is not None]
        named = (Step.KEY,) if len(keyed) == len(groups) else None
        if not homes:
            return replace(reading, conversation_id=named)
        fields: dict[Path, list[object]] = defaultdict(lambda: [None] * len(homes))
        for number, home in enumerate(homes):
            stack: list[tuple[Path, object]] = [((), home.record)]
            while stack:
                path, value = stack.pop()
                if isinstance(value, dict) and len(path) <= 5 and (
                        not path or path != inner[:len(path)] or len(path) < len(inner) - 1):
                    members = cast(dict[str, object], value)
                    if len(members) <= 200:
                        stack.extend(((*path, name), member) for name, member in reversed(
                            members.items()))
                elif isinstance(value, str | int | float) and value != "" \
                        and not isinstance(value, bool):
                    fields[path][number] = value
        ids = set[tuple[int, object]]()
        for number, group in enumerate(groups):
            ids.update((number, _key(row, reading.node)) for row in group.rows)
        ends = {name: sum((number, value) in ids for number, value in enumerate(values)
                          if value is not None)
                for name, values in fields.items()} if reading.node else {}
        end = None
        if reading.parent and len(homes) == len(groups):
            above = {(number, _key(row, reading.parent))
                     for number, group in enumerate(groups) for row in group.rows}
            leaves = {name: sum((number, value) in ids and (number, value) not in above
                                for number, value in enumerate(fields[name]))
                      for name, count in ends.items() if count >= 0.9 * len(homes)}
            end = max(leaves, key=leaves.__getitem__, default=None)
            if end is not None and 2 * leaves[end] < len(homes):
                end = None
        own = None
        times: dict[Path, tuple[int, list[First]]] = {}
        titles: dict[Path, int] = {}
        for name in sorted(fields, key=len):
            values = [value for value in fields[name] if value is not None]
            if ends.get(name) or len(values) < 0.9 * len(homes):
                continue
            fits = _orders(values, (), self.listing.choices.first if reading.time is None
                           else reading.first, self.listing.now_ms)
            orders: dict[First, list[int]] = {
                first: [moment.ms for moment in at if moment]
                for first, at in fits.items() if all(at)}
            dated = bool(orders) and (_written(values[0]) or isinstance(values[0], int | float))
            if dated:
                times[name] = sum(next(iter(orders.values()))), list(orders)
            if dated and not all(map(_is_a_name, values)):
                continue
            if all(isinstance(value, str) for value in values) and sum(
                    " " in str(value) or not any(c.isdigit() for c in str(value))
                    for value in values) > len(values) / 2:
                titles[name] = len(set(values))
            elif own is None and len(homes) >= 2 and len(set(values)) == len(homes) == len(
                    values) and all(isinstance(value, str) and " " not in value
                                    for value in values):
                own = name
        time = min(times, key=lambda name: times[name][0], default=None)
        if time and reading.time is None:
            _, likely = times[time]
            reading = replace(reading, first=likely[0])
            if len(likely) > 1:
                self.questions.append(_which_order(time, fields[time], likely[0]))
        if own is None and len(homes) >= 3:
            sizes = [len(group.rows) for group in groups]
            own = next((name for name in sorted(fields, key=len) if all(
                isinstance(value, int) for value in fields[name]) and len(set(fields[name]))
                == len(homes) and name != time and fields[name] != sizes), None)
        # Of one conversation nothing tells its title from its kind.
        title = max(titles, key=titles.__getitem__) if titles and (
            len(titles) == 1 or max(titles.values()) > 1) else None
        return replace(reading, conversation_id=named or own, title=title,
                       conversation_time=time, shown_end=end)


# The order of messages and of dates -----------------------------------------------------------
def _neighbours(homes: Sequence[object]) -> list[tuple[int, int]]:
    """The pairs of messages of which one comes next in the conversation (``homes``) of the
    other."""
    return [(k, k + 1) for k in range(len(homes) - 1) if homes[k] == homes[k + 1]]


def _answered(homes: Sequence[object], own: Sequence[object],
              above: Sequence[object]) -> list[tuple[int, int]]:
    """The pairs of messages of which the second names the id (``own``) of the first."""
    number = {key: k for k, key in enumerate(zip(homes, own, strict=True))
              if key[1] is not None}
    return [(number[key], k) for k, key in enumerate(zip(homes, above, strict=True))
            if key in number]


def _counted_down(ids: Iterable[object], steps: Sequence[tuple[int, int]]) -> bool:
    """Whether the messages have numbers that go down, the newest first."""
    numbers = [value if isinstance(value, int) else None for value in ids]
    moves = _moves(numbers, steps) if numbers else []
    return moves == [-1, -1] or len(moves) >= 3 and _straight(numbers, steps) is False


def _in_digits(values: Iterable[object]) -> bool:
    """Whether a date is written in digits that may stand in more than one order."""
    return any(isinstance(value, str) and _DIGITS.fullmatch(value.strip())
               for value in islice(values, 64))


def _orders(values: Sequence[object], steps: Sequence[tuple[int, int]], chosen: First | None,
            now_ms: int) -> dict[First, list[Moment | None]]:
    """The orders of day, month and year in which values are times, with these, the likeliest
    first. Only those in which the messages follow each other count, if there is one; and
    none in which they are years apart when they are days apart in another. ``chosen``: the
    order that the person said, the only one then."""
    present = [value for value in values if value is not None]
    fits: dict[First, list[Moment | None]] = {}
    for first in ((chosen,) if chosen else _ORDERS) if _in_digits(present) else _ORDERS[:1]:
        if not any(moment_of(value, first, now_ms=now_ms) for value in present[:2]):
            continue
        at = [moment_of(value, first, now_ms=now_ms) for value in values]
        unread = len(present) - sum(moment is not None for moment in at)
        # The first record of a table may be the names of its columns.
        if (unread <= 0.02 * len(present) or unread == 1 and len(present) >= 4) \
                and at not in fits.values():
            fits[first] = at
    if len(fits) > 1:
        times = {first: [moment and moment.ms for moment in at] for first, at in fits.items()}
        running = [first for first in fits if _straight(times[first], steps) is not None]
        last = {first: max(filter(None, times[first])) for first in running or fits}
        spans = {first: last[first] - min(filter(None, times[first])) for first in last}
        near = max(20 * min(spans.values()), 300 * _DAY_MS)
        kept: list[First] = [first for first in fits
                             if first in last and spans[first] <= near]
        kept.sort(key=lambda first: -last[first] // (300 * _DAY_MS))
        fits = {first: fits[first] for first in kept}
    return fits


def _which_order(field: Path, values: Iterable[object], first: First) -> Question:
    """The question what the digits of a date mean."""
    example = next(value for value in values if value is not None)
    return Question("day_month", (path_text(field), str(example), first))


def _straight(at: Sequence[float | None], steps: Sequence[tuple[int, int]]) -> bool | None:
    """Whether times go forward from message to message (True), back (False), or neither."""
    moves = _moves(at, steps)
    ahead = sum(move > 0 for move in moves)
    if not moves or 0.1 * len(moves) < ahead < 0.9 * len(moves):
        return None
    return ahead >= 0.9 * len(moves)


def _moves(at: Sequence[float | None], steps: Sequence[tuple[int, int]]) -> list[float]:
    return [later - earlier for a, b in steps
            if (earlier := at[a]) is not None and (later := at[b]) is not None
            and later != earlier]


# Finding --------------------------------------------------------------------------------------
def find(files: Iterable[list[object]], *, now_ms: int | None = None,
         choices: Choices = CHOICES_LEFT_OPEN, program: Program | None = None) -> Found | None:
    """The chat in the values of the files, or None.

    Args:
        files: The values each file begins with.
        now_ms: The present (tests).
        choices: What the person says of the files.
        program: The export description, for hidden and superseded rows.

    Raises:
        NoField: A field that the person chose is not there.
    """
    for name, field_path in choices.fields.items():
        if field_path and Step.OR in field_path:
            fields = _branches(field_path)
            if (name != "text" or not all(fields) or len(fields) > _FIELDS
                    or len(set(fields)) != len(fields)):
                raise NoField(name)
    survey = _Survey(files)
    now = clock.time_ns() // 1_000_000 if now_ms is None else now_ms
    readings: list[Found] = []
    possible_pairs: list[Found] = []
    offers: list[Found] = []
    labels: list[Found] = []
    nested: list[Path] = []
    absent: NoField | None = None
    chosen = choices.fields.get("messages")
    if chosen is not None and chosen not in survey.places:
        raise NoField("messages")
    for path, groups in list(survey.places.items()):
        if any(path[:len(answers)] == answers for answers in nested):
            del survey.places[path]  # read with the messages these answer
            continue
        if chosen not in (None, path):
            continue
        listing = _Listing(path, groups, survey.maps, now, choices, program)
        if listing.inside is not None:
            nested.append((*path, listing.inside, Step.EACH))
        try:
            found = listing.found()
            if found and not found.possible_pair:
                readings.append(found)
            elif found and len(listing.repeated) == 1:
                if (choices.interactive and not program and len(found.reading.text) > 1
                        and found.reading.answer and found.reading.answer[:-1] ==
                        found.reading.text[:-1] and (alternative := listing.offer(survey))):
                    offers.append(alternative)
                else:
                    possible_pairs.append(found)
            elif choices.interactive and not program and not readings and not possible_pairs:
                if offer := listing.offer(survey):
                    offers.append(offer)
                elif found:
                    # Several labels alone cannot select the file or displace a speaker.
                    labels.append(found)
        except NoField as missing:
            absent = missing
    readings = readings or possible_pairs or offers or labels
    if not readings:
        if absent is not None:
            raise absent
        return None

    def around(one: Found, other: Found) -> bool:
        path = one.reading.messages
        return one is not other and path == other.reading.messages[:len(path)]

    # A list of conversations is no conversation.
    readings = [found for found in readings if found.reading.speaker or not any(
        around(found, inner) and inner.reading.speaker for inner in readings)]
    best = max(readings, key=lambda found: found.weight)
    if chosen is not None:
        return best
    reading, size = best.reading, sum(map(len, best.said))
    names = [found.reading.messages for found in readings
             if found.reading.speaker and found.reading.messages != reading.messages[:len(
                 found.reading.messages)] and sum(map(len, found.said - best.said)) >= 0.1 * size
             and 2 * len(found.said & best.said) < len(found.said)]
    names += [path for path in _elsewhere(survey, best, now) if path not in names]
    if names:
        best = replace(best, questions=(*best.questions, Question(
            "list", tuple(map(path_text, (reading.messages, *names))))))
    return best


def _elsewhere(survey: _Survey, best: Found, now_ms: int) -> list[Path]:
    """Where else a record has a speaker and a text like the messages of a reading, and says
    what none of them says, or says it at another time: an answer beside the list, or a short
    list of its own."""
    reading, found = best.reading, Counter[Path]()
    stack: list[tuple[Path, object]] = [
        ((), value) for values in survey.files for value in values]
    while stack:
        path, value = stack.pop()
        if isinstance(value, dict):
            row = Row(cast(object, value))
            if value_at(row, reading.speaker or reading.answer) is not None and (
                    said := text_of(value_at(row, reading.text))[0].strip()) and not best.says(
                        said, reading.moment(row, now_ms=now_ms)[1]):
                found[path] += 1
            mapped = path in survey.maps
            stack.extend(((*path, Step.MEMBER if mapped else name), member)
                         for name, member in cast(dict[str, object], value).items())
        elif isinstance(value, list):
            stack.extend(((*path, Step.EACH), member) for member in cast(list[object], value))
    # What a message holds may be one that it quotes; answers in it are read.
    size, answers = len(reading.messages), {reading.inside, Step.EACH}
    return [path for path, count in found.items() if path[:size] != reading.messages
            or 100 * count >= len(best.said) and not answers.issuperset(path[size:])]


def _split_path(path: Path) -> tuple[Path, Path]:
    """The path to the conversation of a message, and from there to the message."""
    for place in range(len(path) - 1, 0, -1):
        if path[place - 1] in (Step.EACH, Step.MEMBER):
            return path[:place], path[place:]
    return (), path


# Applying a reading ---------------------------------------------------------------------------
@dataclass(slots=True)
class Conversation:
    """A conversation of the files: its number, and what the file says of it. Its time is as
    `Message`'s."""

    number: int
    id: str | int | None = None
    title: str | None = None
    time: str | int | float | None = None
    time_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Message:
    """One message as the file has it.

    Attributes:
        conversation: Where it stands.
        speaker: Who said it, as the file writes it.
        text: What was said.
        time: When, as the file writes it; None when it does not say.
        time_ms: The same in epoch ms.
        id: The message's own id.
    """

    conversation: Conversation
    speaker: str
    text: str
    time: str | int | float | None
    time_ms: int | None
    id: str | int | None
    label: str | None = None


@dataclass(slots=True)
class Passed(Left):
    """What `apply` passed besides what cannot be read.

    Attributes:
        earlier: Versions of messages that are not the shown ones.
        unsaid: Messages that are no part of the talk (`Unsaid`).
        forwarded: Messages that somebody else wrote, forwarded by the one who sent them.
        wordless: Messages without a text (pictures, tool calls).
        parts: Parts of messages that are no text, beside others that are.
        nobody: Messages that do not say who speaks.
        undated: Times that are not understood.
        anew: The times a conversation begins anew, or answers a message that is not there.
    """

    earlier: int = 0
    unsaid: int = 0
    forwarded: int = 0
    attached: int = 0
    wordless: int = 0
    parts: int = 0
    nobody: int = 0
    undated: int = 0
    anew: int = 0

    def add(self, other: Passed) -> None:
        for name in ("lines", "texts", "records", "earlier", "unsaid", "forwarded", "wordless",
                     "parts", "attached", "nobody", "undated", "anew", "headers"):
            setattr(self, name, getattr(self, name) + getattr(other, name))


@dataclass(slots=True)
class _Outline:
    """What is known of a conversation that is read one message at a time only after its end."""

    fields: dict[Path, object] = field(default_factory=dict[Path, object])
    shown: dict[int, int] | None = None
    """The messages of the shown lines of a tree, each with the first of its line."""
    envelope: bool = False
    """The tree holds both speaker and text in an export's message envelope."""


def apply(reading: Reading, parts: Iterable[Part], *, program: Program | None = None,
          encoding: str | None = None, passed: Passed | None = None,
          now_ms: int | None = None) -> Iterator[Message]:
    """The messages of the files, in the order of the files; `Reading.newest_first` says when
    that order is the other way round.

    One conversation of up to `chat_files.WHOLE` characters is held at a time. A larger one is
    read one message at a time, and a second time before that when its fields or its tree are
    needed. The messages of a conversation come one after another, but for conversations that a
    field of the message names.

    Args:
        reading: Where things are.
        parts: The files.
        program: The program that wrote them, where that is known.
        encoding: The encoding of files that do not show one, UTF-8 without it.
        passed: Counts what is left out.
        now_ms: The present (tests).

    Raises:
        Refused: A file cannot be read.
    """
    applied = _Applied(reading, program,
                       clock.time_ns() // 1_000_000 if now_ms is None else now_ms)
    for part in parts:
        yield from applied.part(part, encoding, passed or Passed())


class _Coverage:
    """Which other fields fill the gaps in a proposed text across all visible messages."""

    def __init__(self, found: Found, now_ms: int) -> None:
        self.reading = reading = found.reading
        self.now_ms = now_ms
        self.changes = dict.fromkeys(found.copies, 0)
        self.beside: Counter[Path] = Counter()
        self.alone: Counter[Path] = Counter()
        self.prose: set[Path] = set()
        self.writers: set[Who | None] = set()
        self.missing: set[Who | None] = set()
        self.empty = 0
        self.constant: str | None = ""
        self.competing: list[Path] = []
        self.branches = _branches(reading.text)
        self.used: set[Path] = set()
        self.exclusive = True
        self.lines = len(self.branches) == 1 and Step.EACH not in reading.text

    def observe(self, row: Row, text: str) -> None:
        filled = bool(text)
        if filled and self.constant is not None:
            self.constant = text if not self.constant or self.constant == text else None
        primary = self.reading.text
        for pair, changes in self.changes.items():
            if changes < 0:
                continue
            role, path, other = pair
            value = value_at(row, other)
            if value == value_at(row, path):
                continue
            if role == "text":
                viable = bool(text_of(value)[0].strip())
            elif role == "time":
                viable = moment_of(value, self.reading.first, now_ms=self.now_ms) is not None
            else:
                viable = _id(value) is not None
            self.changes[pair] = changes + 1 if viable else -1
        if self.lines:
            self.lines = len(_lines(value_at(row, primary)) or ()) > 1
        speaker = _key(row, self.reading.speaker)
        role = ROLES.get(speaker.lower()) if isinstance(speaker, str) else None
        if filled:
            self.writers.add(role)
        else:
            self.empty += 1
            self.missing.add(role)
        matched = False
        for path, value in _leaves(row, self.reading.inside):
            if (not isinstance(value, str | list) or path == self.reading.speaker
                    or path in self.branches):
                continue
            if (len(self.beside) + len(self.alone) >= _FIELDS
                    and path not in self.beside and path not in self.alone):
                continue
            if filled:
                self.beside[path] += 1
                continue
            words = text_of(cast(object, value))[0].strip()
            if not words or _ADDRESS.match(words):
                continue
            if _WORDS.search(words):
                self.prose.add(path)
            # Short replies can have no spaces or letters. Their container is evidence too.
            elif any(map(str.isdecimal, words)) or not (
                    len(primary) > 1 and path[:1] == primary[:1]
                    or role in ("me", "ai")):
                continue
            self.exclusive &= not matched
            matched = True
            self.alone[path] += 1

    def ask(self, result: Understood, *, explicit: bool) -> None:
        """Offer complementary paths in one question, with a choice to take both."""
        active = [path_text(path) for path in self.branches if path in self.used]
        main = (Step.OR.value.join(active) if self.empty and active
                else path_text(self.reading.text))
        rivals: dict[About, list[str]] = {}
        for (role, path, other), count in self.changes.items():
            if count > 0:
                rivals.setdefault(role, [path_text(path)]).append(path_text(other))
        names = rivals.pop("text", [main])
        result.questions.extend(Question(role, tuple(paths)) for role, paths in rivals.items())
        if self.lines and result.messages > 1 and not result.stored and not explicit:
            names.append(main + Step.EACH.value)
        extra: list[Path] = []
        declined = set(self.reading.declined or ())
        available = {one.path for one in result.fields if one.text}
        # The only remaining text of a saved reading can be the same on every row.
        if self.constant and (result.stored or explicit):
            for path in self.competing:
                if self.beside[path] != result.messages:
                    continue
                mark = sha16(["text", path_text(path)])
                if explicit:
                    declined.add(mark)
                elif mark not in declined:
                    names.append(path_text(path))
        for path, count in self.alone.items():
            if 2 * self.beside[path] >= result.messages or len(active) >= _FIELDS:
                continue
            if path not in self.prose and not (
                    len(self.reading.text) > 1 and path[:1] == self.reading.text[:1]
                    or self.writers.isdisjoint(self.missing)):
                continue
            if path in self.prose and count * 20 >= result.messages + self.empty or (
                    count == self.empty and not self.beside[path]):
                mark = sha16(["text", path_text(path)])
                if explicit:
                    declined.add(mark)
                elif mark not in declined:
                    if path in available:
                        names.append(path_text(path))
                    extra.append(path)
                    names.append(Step.OR.value.join((main, path_text(path))))
        if (self.exclusive and 1 < len(extra) <= _FIELDS - len(active)
                and sum(self.alone[path] for path in extra) == self.empty):
            names.append(Step.OR.value.join((main, *map(path_text, extra))))
        if explicit and declined:
            result.reading = replace(result.reading, declined=sorted(declined)[:_FIELDS])
        if len(names) == 1:
            return
        for index, question in enumerate(result.questions):
            if question.about == "text":
                result.questions[index] = Question("text", tuple(dict.fromkeys((
                    *question.names, *names))))
                return
        result.questions.insert(0, Question("text", tuple(names)))


class _Applied:
    def __init__(self, reading: Reading, program: Program | None, now_ms: int) -> None:
        self.reading = reading
        self.program = program
        self.unsaid, self.body = (program.unsaid, None) if program else next((
            signs for one in programs() if (signs := one.omissions_for(reading))), ((), None))
        self.passed = Passed()
        self.now_ms = now_ms
        self.home, self.inner = _split_path(reading.messages)
        self.count = 0
        self.named: dict[str | int | None, Conversation] = {}
        self._sample: tuple[list[Row], Values, int] | None = None
        self.coverage: _Coverage | None = None
        self.verify: set[Path] = set()
        self.wanted = [path for path in (
            reading.conversation_id, reading.fallback_id, reading.title,
            reading.conversation_time, reading.shown_end)
                       if path is not None and path != (Step.KEY,)]

    def part(self, part: Part, encoding: str | None, passed: Passed, *,
             examples: list[Row] | None = None, most: int = 0) -> Iterator[Message]:
        self.passed = passed
        outlines: deque[_Outline] | None = None
        with part.open() as raw:
            values = Values(raw, encoding, passed, no_header=part.no_header)
            self._sample = (examples, values, max(WHOLE, most)) if examples is not None else None
            if not self.reading.messages:
                # The values of the file are the messages, and the file is the conversation.
                outline = self._outlines(part, encoding)[0] \
                    if self.reading.parent else _Outline()
                yield from self._messages(self._stream(values), None, outline)
                return

            def read(values: Values) -> Iterator[Message]:
                nonlocal outlines
                for key, found in _reached(values, self.home):
                    if found is not None:
                        yield from self._held(key, found[0])
                        continue
                    if outlines is None:
                        outlines = self._outlines(part, encoding) \
                            if self.wanted or self.reading.parent else deque()
                    outline = outlines.popleft() if outlines else _Outline()
                    yield from self._messages(self._rows(values, None), key, outline)

            yield from values.each(read)

    def _stream(self, values: Values) -> Iterator[Row]:
        def read(values: Values) -> Iterator[Row]:
            if (found := values.held()) is not None:
                yield Row(found[0])
        return laid_out(values.each(read), self.reading.inside)

    def _rows(self, values: Values, outline: _Outline | None) -> Iterator[Row]:
        """The messages of the conversation at the place, which is too large to be held."""
        def rows() -> Iterator[Row]:
            beside = None if outline is None else self._note(outline)
            for key, found in _reached(values, self.inner, beside):
                if found is None:
                    found = values.held()
                if found is not None:
                    yield Row(found[0], key)
        return laid_out(rows(), self.reading.inside)

    def _note(self, outline: _Outline) -> Callable[[Path, tuple[object]], None]:
        def note(path: Path, found: tuple[object]) -> None:
            for wanted in self.wanted:
                if wanted[:len(path)] == path:
                    outline.fields[wanted] = value_at(Row(found[0]), wanted[len(path):])
        return note

    def _outlines(self, part: Part, encoding: str | None) -> deque[_Outline]:
        """The outline of each conversation of a part that is too large to be held."""
        outlines: deque[_Outline] = deque()

        def fill(rows: Iterable[Row]) -> None:
            if self.reading.parent is None:
                deque(rows, maxlen=0)
            else:
                outlines[-1].shown = self._shown(rows, outlines[-1], MAX_BRANCHED)

        def read(values: Values) -> Iterator[None]:
            for _, found in _reached(values, self.home):
                if found is None:
                    outlines.append(_Outline())
                    fill(self._rows(values, outlines[-1]))
                    yield

        with part.open() as raw:
            values = Values(raw, encoding, no_header=part.no_header)
            if self.reading.messages:
                deque(values.each(read), maxlen=0)
            else:
                outlines.append(_Outline())
                fill(self._stream(values))
        return outlines

    def _held(self, key: str | int | None, value: object) -> Iterator[Message]:
        """The messages of a conversation that is held."""
        rows = list(laid_out((Row(row, own) for own, row in _within(value, self.inner)),
                             self.reading.inside))
        if not rows:
            return
        home = Row(value)
        yield from self._messages(rows, key, self.outline(home, rows))

    def outline(self, home: Row, rows: Sequence[Row]) -> _Outline:
        outline = _Outline({path: value_at(home, path) for path in self.wanted})
        if self.reading.parent is not None:
            outline.shown = self._shown(rows, outline, None)
        return outline

    # Trees
    def _shown(self, rows: Iterable[Row], outline: _Outline,
               most: int | None) -> dict[int, int] | None:
        """The shown line of each tree, up to its first message: from the end that the
        conversation names, else from the newest message of each. Messages that answer the same
        one, though it is not there, are of one tree. None when no message answers another:
        then they follow one another."""
        above: dict[int, int | None] = {}
        times: dict[int, int] = {}
        homes: set[str | int | None] = set()
        for row in rows:
            home, name = _key(row, self.reading.conversation), _key(row, self.reading.node)
            if name is None:
                continue
            # Hidden messages can lack the text field that identifies the other messages.
            if self.body and not outline.envelope and _has(row, self.body):
                outline.envelope = True
            homes.add(home)
            own, before = hash((home, name)), _key(row, self.reading.parent)
            above[own] = None if before is None else hash((home, before))
            if most is not None and len(above) > most:
                raise Refused("too_long")
            if moment := self.reading.moment(row, now_ms=self.now_ms)[1]:
                times[own] = moment.ms
        answered = set(above.values())
        if not answered - {None}:
            return None
        # A conversation that is read one message at a time says its end behind them.
        named = outline.fields.get(self.reading.shown_end or ())
        ends = [own for home in homes if (own := hash((home, named))) in above] \
            if isinstance(named, str | int) else []
        if not ends:
            ends = sorted((own for own in above if own not in answered),
                          key=lambda own: times.get(own, 0))
        shown: dict[int, int] = {}
        begun: dict[int, int] = {}  # what the line of a message begins with
        firsts: set[int] = set()
        while ends:
            line: list[int] = []
            at = ends.pop()
            while at in above and at not in begun:
                line.append(at)
                begun[at] = at
                if (before := above[at]) is None:
                    break
                at = before
            first = begun.get(at, at)
            if first not in firsts:
                firsts.add(first)
                shown.update(dict.fromkeys(line, first))
            begun.update(dict.fromkeys(line, first))
        return shown

    # Messages
    def _conversation(self, key: str | int | None, outline: _Outline) -> Conversation:
        self.count += 1
        own = _id(key if self.reading.conversation_id == (Step.KEY,) else outline.fields.get(
            self.reading.conversation_id or ()))
        if own is None and self.reading.fallback_id:
            own = _id(outline.fields.get(self.reading.fallback_id))
        title = outline.fields.get(self.reading.title or ())
        time = outline.fields.get(self.reading.conversation_time or ())
        moment = moment_of(time, self.reading.first, now_ms=self.now_ms)
        return Conversation(self.count - 1, own,
                            self._letters(title) if isinstance(title, str) else None,
                            _time_said(time) if moment else None, moment.ms if moment else None)

    def _letters(self, text: str) -> str:
        return (mended(text) or text) if self.reading.mend and not text.isascii() else text

    def omission(self, row: Row, outline: _Outline) -> Unsaid | None:
        """The sign that excludes this message from the chat and field examples."""
        if self.body and not outline.envelope and not _has(row, self.body):
            return None
        return next((sign for sign in self.unsaid if sign.of(row)), None)

    def text(self, row: Row, path: Path, version: int = -1) -> tuple[str, int]:
        """Read the displayed text once, including messages written only in typed blocks."""
        fields = _branches(path)
        program = self.program
        if program and program.fallback_text and path == program.reading.text:
            fields = (*fields, (program.fallback_text,))
        text, others = "", 0
        for branch in fields:
            text, others = text_of(value_at(row, branch, version), inline=self.reading.inline)
            if program:
                text = program.shown(text)
            if text.strip():
                if self.coverage and path == self.reading.text:
                    self.coverage.used.add(branch)
                break
        return text, others

    def visible(self, rows: Iterable[Row], outline: _Outline,
                ) -> Iterator[tuple[Row, str | int | None, int | None]]:
        """Rows on the shown branches, without notices, hidden messages and forwarded ones."""
        reading, passed = self.reading, self.passed
        for number, row in enumerate(rows):
            if number == 0 and isinstance(row.record, list):
                said, moment = reading.moment(row, now_ms=self.now_ms)
                if said is not None and moment is None:
                    continue  # the names of the columns
            home, name = _key(row, reading.conversation), _key(row, reading.node)
            if sign := self.omission(row, outline):
                setattr(passed, sign.kind, getattr(passed, sign.kind) + 1)
                continue
            begun = None
            if outline.shown is not None and name is not None \
                    and (begun := outline.shown.get(hash((home, name)))) is None:
                shown = self.program.display(row) if self.program else row
                passed.earlier += bool(self.text(shown, reading.text)[0].strip())
                continue
            yield row, home, begun

    def _messages(self, rows: Iterable[Row], key: str | int | None,
                  outline: _Outline) -> Iterator[Message]:
        reading, passed = self.reading, self.passed
        conversation: Conversation | None = None
        beginnings: dict[object, set[int]] = defaultdict(set)
        for row, home, begun in self.visible(rows, outline):
            if self.program:
                row = self.program.display(row)
            if self.verify:
                self.verify = {path for path in self.verify if not self.text(row, path)[0].strip()}
            if self._sample is not None:
                examples, values, limit = self._sample
                if len(examples) >= _ROWS or values.place > limit:
                    self._sample = None
                elif reading.inside and isinstance(data := row.record, dict):
                    # Nested replies have their own visibility.
                    record = dict(cast(dict[str, object], data))
                    record.pop(reading.inside, None)
                    examples.append(row._replace(record=record))
                else:
                    examples.append(row)
            if reading.conversation is not None:
                conversation = self.named.get(home)
                if conversation is None:
                    conversation = self.named[home] = self._conversation(None, outline)
                    conversation.id = home
            elif conversation is None:
                conversation = self._conversation(key, outline)
            for message in self._said(row, conversation):
                if begun is not None:
                    beginnings[home].add(begun)
                yield message
        passed.anew += sum(len(found) - 1 for found in beginnings.values())

    def _said(self, row: Row, conversation: Conversation) -> Iterator[Message]:
        reading, passed = self.reading, self.passed
        if self.program and self.program.attached_text:
            passed.attached += sum(
                1 for _, text in _within(row.record, self.program.attached_text)
                if isinstance(text, str) and text.strip())
        label = value_at(row, reading.label)
        version = -1
        if len(reading.text) > 1 and reading.text[1] is Step.LAST:
            versions = value_at(row, reading.text[:1])
            passed.earlier += max(0, len(cast(list[object], versions)) - 1) \
                if isinstance(versions, list) else 0
            number = value_at(row, reading.version)
            version = number if isinstance(number, int) else -1
        time, moment = reading.moment(row, version, now_ms=self.now_ms)
        passed.undated += time not in (None, "") and moment is None
        if reading.speaker is None:
            speakers = [(path_text(path), path) for path in (reading.text, reading.answer) if path]
        else:
            who = value_at(row, reading.speaker, version)
            said = str(who).lower() if isinstance(who, bool) else str(who) \
                if isinstance(who, str | int) and who != "" else None
            speakers = [(said, reading.text)]
        for speaker, path in speakers:
            text, others = self.text(row, path, version)
            if self.coverage and speaker is not None:
                self.coverage.observe(row, text.strip())
            if not text.strip():  # with nobody who speaks either, the record is no message
                passed.wordless += speaker is not None
            elif speaker is None:
                passed.nobody += 1
            else:
                passed.parts += others
                lines = _lines(value_at(row, path)) if path[-1:] == (Step.EACH,) else None
                # A row id identifies the group, not an individual line.
                own = None if lines else _id(value_at(row, reading.id, version))
                for words in lines or [text]:
                    yield Message(
                        conversation, self._letters(speaker), self._letters(words),
                        _time_said(time) if moment else None, moment.ms if moment else None,
                        own, self._letters(label) if isinstance(label, str) else None)


def _time_said(time: object) -> str | int | float:
    """A time as the file writes it, a list of numbers as text."""
    return time if isinstance(time, str | int | float) else str(time)


def _within(value: object, steps: Path) -> Iterator[tuple[str | int | None, object]]:
    """The values ``steps`` lead to in a value that is held, each with its key in its map."""
    if not steps:
        yield None, value
        return
    step, rest = steps[0], steps[1:]
    members: Iterable[tuple[str | int | None, object]] = ()
    if step is Step.EACH and isinstance(value, list):
        members = ((None, member) for member in cast(list[object], value))
    elif isinstance(value, dict):
        record = cast(dict[str, object], value)
        if step is Step.MEMBER:
            members = record.items()
        elif isinstance(step, str) and step in record:
            members = ((None, record[step]),)
    for key, member in members:
        if rest:
            yield from _within(member, rest)
        else:
            yield key, member


def _reached(values: Values, steps: Path,
             beside: Callable[[Path, tuple[object]], None] | None = None, at: Path = (),
             ) -> Iterator[tuple[str | int | None, tuple[object] | None]]:
    """Go to each value ``steps`` lead to from the place. A value too large to be held comes as
    None, and the one who asked takes it before going on. ``beside`` gets what stands next to
    the way."""
    if (found := values.whole()) is not None:
        if beside:
            beside(at, found)
        for key, value in _within(found[0], steps):
            yield key, (value,)
        return
    if not steps:
        yield None, None
        return
    step, rest = steps[0], steps[1:]
    if values.mark() != ("[" if step is Step.EACH else "{"):
        values.passed()
        return
    for name in values.opened():
        if step in (Step.EACH, Step.MEMBER) or step == name:
            for key, value in _reached(values, rest, beside, (*at, name)):
                yield key if rest or step is not Step.MEMBER else name, value
        elif beside and isinstance(name, str):
            if (found := values.whole()) is not None:
                beside((*at, name), found)
            else:
                values.passed()
        else:
            values.passed()


# Understanding a set of files -----------------------------------------------------------------
class Begun(NamedTuple):
    """What somebody said first."""

    time_ms: int | None
    time: str | int | float | None
    text: str
    """As far as `_EXAMPLE` characters."""
    place: int
    """Its place among all messages, in the order they were said."""

    def earlier(self, other: Begun) -> bool:
        """Whether it was said before ``other``. What has a time counts as the earlier one."""
        if self.time_ms is None or other.time_ms is None or self.time_ms == other.time_ms:
            return (self.time_ms is None, self.place) < (other.time_ms is None, other.place)
        return self.time_ms < other.time_ms


@dataclass(slots=True)
class Speaker:
    """One speaker of the files.

    Attributes:
        name: As the file writes it.
        messages: How many are his.
        example: His first text with words that is not very long.
        before: The end of what was said right before it.
        who: Who he is, or None when nothing says it.
        label: How the file names him where ``name`` is an id.
        begun: What he said first.
    """

    name: str
    messages: int = 0
    example: str = ""
    before: str = ""
    who: Who | None = None
    label: str | None = None
    begun: Begun | None = None


class Talk(NamedTuple):
    """What is known of a conversation when it is read a second time."""

    messages: int
    speakers: frozenset[str]
    first_ms: int | None
    """The first time that a message of it has, in the order of the files."""
    others: bool = False


@dataclass(frozen=True, slots=True)
class Field:
    """A field of the messages, which a person can choose.

    Attributes:
        path: Where it is.
        example: What first stands in it, or is first said in it.
        text: Whether a message's text can stand in it.
        before: What the fields before it say there.
    """

    path: Path
    example: str
    text: bool
    before: str = ""


def _fields(applied: _Applied, rows: list[Row]) -> list[Field]:
    """The fields of the messages on the visible branches."""
    messages = applied.reading.messages
    kind = next((held for held in (dict, list) for row in rows[:1]
                 if isinstance(row.record, held)), None)
    if kind is None:
        return []
    listing = _Listing(messages, [_Group([row for row in rows if isinstance(row.record, kind)],
                                         Row(None))], set(), applied.now_ms, CHOICES_LEFT_OPEN)
    if applied.coverage and applied.coverage.constant:
        other = (applied.reading.speaker, applied.reading.label, applied.reading.conversation,
                 *_branches(applied.reading.text))
        applied.coverage.competing = [
            name for name, text in listing.texts.items()
            if name not in other and text.share == 1 and len(set(text.said)) > 1]
    found: list[Field] = []
    columns = list(listing.columns.items())
    for place, (path, column) in enumerate(columns):
        row, words = next(((row, words) for row, value in enumerate(column)
                           if (words := text_of(value)[0].strip())), (0, ""))
        before = next((said for _, earlier in reversed(columns[:place])
                       if (said := text_of(earlier[row])[0].strip())), "")
        example = words or next((value for value in column if value is not None), None)
        if example is not None:
            found.append(Field(path, str(example), bool(words), before))
    return found


@dataclass(slots=True)
class Understood:
    """What is in the files, as `understand` found it.

    Attributes:
        reading: Where things are.
        questions: What is not certain.
        program: The program that wrote the files, where that is known.
        stored: The reading was not found but stored before.
        replaced: As `Found.replaced`.
        conversations: How many there are.
        messages: How many are read.
        speakers: Who speaks, the one with the most messages first (at most `MAX_SPEAKERS`).
        others: The messages of further speakers.
        suggested: The one speaker in all of three or more conversations, when none is "me".
        first: The first messages of the first conversation, in the order they were said.
        since_ms: The first time.
        until_ms: The last time.
        before: Messages without a time in a conversation that has times.
        conversation_only: Messages of conversations of which only the own time is known.
        undated: Messages of conversations without any time.
        zoneless: A time is written without its zone.
        mine: In how many conversations the speakers who are "me" speak.
        together: How many conversations have just these speakers.
        talks: The conversations by their numbers.
        passed: What was left out.
        files: How many files were read as this chat.
        other_chats: The files that hold a chat of another shape.
        no_chat: The files that hold none.
        fields: The fields of the messages, of which a person can choose others.
    """

    reading: Reading
    questions: list[Question]
    program: Program | None = None
    stored: bool = False
    replaced: Reading | None = None
    conversations: int = 0
    messages: int = 0
    speakers: list[Speaker] = field(default_factory=list[Speaker])
    others: int = 0
    suggested: str | None = None
    first: list[Message] = field(default_factory=list[Message])
    since_ms: int | None = None
    until_ms: int | None = None
    before: int = 0
    conversation_only: int = 0
    undated: int = 0
    zoneless: bool = False
    mine: int = 0
    together: Counter[frozenset[str]] = field(default_factory=Counter[frozenset[str]])
    talks: dict[int, Talk] = field(default_factory=dict[int, Talk])
    passed: Passed = field(default_factory=Passed)
    files: int = 0
    other_chats: list[str] = field(default_factory=list[str])
    no_chat: list[str] = field(default_factory=list[str])
    fields: list[Field] = field(default_factory=list[Field])

    def between_people(self, talk: Talk | None = None) -> bool:
        """Whether a conversation, or any in the file, needs attribution."""
        if self.program and self.program.people:
            return True
        who = self.reading.who
        if talk is None:
            return bool(self.others or "person" in who.values())
        return talk.others or any(who.get(name, "person") == "person" for name in talk.speakers)


MAX_SPEAKERS: Final = 200
_COUNTED_SPEAKERS: Final = 10_000
_COMPARED: Final = 200_000
"""The messages by which conversations are compared with each other."""
_EXAMPLE: Final = 4_000
"""The characters of the longest text that is an example of a speaker, and what is kept of the
end of the one before."""


class _Opened(dict[str, object]):
    """An object that was read one member after another."""

    cut = True
    """Its end was not reached."""


def _beginning(part: Part, encoding: str | None, most: int) -> list[object]:
    """The values a part begins with, cut after ``most`` characters or `MEMBERS` values inside
    whatever they are in."""
    count = 0

    def taken(values: Values) -> Iterator[object]:
        nonlocal count
        if values.place > most or count > MEMBERS:
            raise _Enough
        count += 1
        if (found := values.whole()) is not None:
            yield found[0]
            return
        if values.mark() == '"':
            values.passed()
            yield ""
            return
        members: list[object] = []
        fields = _Opened()
        yield fields if values.mark() == "{" else members
        for name in values.opened():
            for value in taken(values):
                # A value that is opened is put in its place before its members are read.
                if isinstance(name, str):
                    fields[name] = value
                else:
                    members.append(value)
        fields.cut = False

    found: list[object] = []
    with part.open() as raw:
        values = Values(raw, encoding, no_header=part.no_header)
        try:
            for value in values.each(taken):
                found.append(value)
        except _Enough:
            pass
    return found


class _Enough(Exception):
    """The beginning of a file is read."""


def understand(files: ChatParts, *, encoding: str | None = None, now_ms: int | None = None,
               choices: Choices = CHOICES_LEFT_OPEN,
               stored: Sequence[Reading] = ()) -> Understood:
    """What the files hold as a chat.

    Files of one shape are read together. Of several shapes the one with the most text is read,
    and the files of the others are named.

    Args:
        files: The files.
        encoding: The encoding of files that do not show one, UTF-8 without it.
        now_ms: The present (tests).
        choices: What the person says of the files.
        stored: Readings that the person agreed to before, the latest first.

    Raises:
        Refused: A file cannot be read, or nothing in the files can be a chat.
        NoField: A field that the person chose is not in the files.
    """
    now = clock.time_ns() // 1_000_000 if now_ms is None else now_ms
    parts = _in_size(files)
    most = SAMPLE if len(parts) == 1 else SAMPLE // 8
    samples: dict[int, list[object]] = {}  # the files with the most text come first
    shapes: dict[tuple[Path, ...], list[int]] = defaultdict(list)
    pairs: dict[tuple[Path, ...], list[int]] = defaultdict(list)
    room = SAMPLE
    absent: NoField | None = None

    def look(files: Sequence[list[object]], plan: Choices) -> Found | None:
        nonlocal absent
        try:
            return _look(files, now, plan, stored)
        except NoField as missing:
            absent = missing
            return None

    automatic = replace(choices, interactive=False)
    for number, part in enumerate(parts):
        if room <= 0:
            break
        samples[number] = _beginning(part, encoding, most)
        room -= min(part.size, max(most, WHOLE))
        if len(parts) > 1 and (found := look([samples[number]], automatic)):
            reading = found.reading
            group = pairs if found.possible_pair else shapes
            group[reading.messages, reading.text, reading.speaker or (),
                  reading.answer or ()].append(number)
    chosen = max((shapes or pairs).values(), key=lambda numbers: sum(
        parts[number].size for number in numbers), default=list(samples))
    found = look([samples[number] for number in chosen], choices)
    if not found and choices.interactive and len(chosen) > 1:
        # A long unrelated table can drown out the fields of a short chat.
        options = ((number, option) for number in chosen
                   if (option := look([samples[number]], choices)))
        best = max(options, key=lambda item: (not item[1].possible_pair, item[1].weight),
                   default=None)
        if best:
            chosen, found = [best[0]], best[1]
    if (not found and len(parts) == 1 and not any(
            isinstance(item, _Opened) and item.cut for item in samples[0])
            and files.unwrap_table(samples[0])):
        parts = files.parts
        samples[0] = _beginning(parts[0], encoding, most)
        found = look([samples[0]], choices)
    if found is None:
        if absent:
            raise absent
        if (text := choices.fields.get("text")) and Step.OR in text:
            raise NoField("text")
        raise _no_chat(parts)
    applied = _Applied(found.reading, found.program, now)
    if found.reading.speaker and not found.program and Step.LAST not in found.reading.text:
        applied.coverage = _Coverage(found, now)
    if not found.stored and Step.OR in found.reading.text:
        applied.verify.update(_branches(found.reading.text))
    examples: list[Row] = []
    result = Understood(found.reading, list(found.questions), found.program, found.stored,
                        found.replaced)
    count = ConversationCount(result)
    selected = set(chosen)
    for number, part in enumerate(parts):
        before, passed = result.messages, Passed()
        collect = examples if number in selected and len(examples) < _ROWS else None
        for message in applied.part(part, encoding, passed, examples=collect, most=most):
            count.add(message)
        if result.messages > before or found.program and (
                passed.wordless or passed.unsaid or passed.forwarded):
            result.files += 1
            result.passed.add(passed)
            continue
        sample = samples.get(number) or _beginning(part, encoding, most)
        (result.other_chats if _look([sample], now, CHOICES_LEFT_OPEN, ())
         else result.no_chat).append(part.name)
    if applied.verify:
        raise NoField("text")
    result.fields = _fields(applied, examples)
    if applied.coverage:
        applied.coverage.ask(result, explicit="text" in choices.fields)
    if (files.wrapped and "text" not in choices.fields and not found.stored
            and not any(q.about in ("text", "exchange") for q in result.questions)):
        result.questions.insert(0, Question("text", (path_text(found.reading.text),)))
    count.finish(choices)
    if not result.files:
        raise _no_chat(parts)
    return result


def _in_size(files: ChatParts) -> list[Part]:
    return sorted(files.parts, key=lambda part: -part.size)


def again(found: Understood, files: ChatParts, *, encoding: str | None = None,
          now_ms: int) -> Iterator[Iterator[Message]]:
    """The messages of each file once more, as `understand` counted them with the same
    arguments: a conversation has the same number (`Understood.talks`). Each file is taken to
    its end before the next."""
    applied = _Applied(found.reading, found.program, now_ms)
    for part in _in_size(files):
        yield applied.part(part, encoding, Passed())


def program_of(files: ChatParts, encoding: str | None = None) -> Program | None:
    """The program that wrote the files, by the beginning of each of the larger ones."""
    return next(filter(None, (
        _wrote(_beginning(part, encoding, SAMPLE // 8)) for part in _in_size(files)[:8])), None)


def _wrote(values: Sequence[object]) -> Program | None:
    """The program whose stored description fits the first value of a file."""
    return next((one for one in programs() if one.matches(values[:1])), None)


def _no_chat(parts: Sequence[Part]) -> Refused:
    lists = {program.file_list for program in programs()}
    return Refused("file_list" if all(part.name.rpartition("/")[2] in lists for part in parts)
                   else "no_chat")


def _look(files: Sequence[list[object]], now_ms: int, choices: Choices,
          stored: Sequence[Reading]) -> Found | None:
    """The chat in the values of the files, by the fields the person chose, by a stored reading
    or by the structure."""
    program = next(filter(None, (_wrote(values) for values in files)), None)
    before = next((reading for reading in stored
                   if any(fits(reading, values) for values in files)), None)
    if program and program.owner:
        reading = program.reading
        owners = {program.owner_prefix + str(owner) for values in files for value in values
                  if (owner := _key(Row(value, None), program.owner)) is not None}
        who = dict(before.who) if before and before.messages == reading.messages else {}
        if owners:
            who = {name: role for name, role in who.items() if role != "me"}
            if len(owners) == 1:
                who[next(iter(owners))] = "me"
        reading = replace(reading, who=who)
    else:
        reading = before or program and program.reading
    if reading and all(getattr(reading, name) == path
                       for name, path in choices.fields.items()):
        if told := _told(reading, files, now_ms, choices, program):
            return replace(told, program=program)
    found = find(files, now_ms=now_ms, choices=choices, program=program)
    return found and replace(found, program=program, replaced=before)


def _told(reading: Reading, files: Sequence[list[object]], now_ms: int,
          choices: Choices, program: Program | None) -> Found | None:
    """A stored reading, with the order of the dates and of the messages in these files. None
    when their times cannot be read: then its fields hold something else than they did."""
    home, inner = _split_path(reading.messages)
    talks = [talk for values in files for value in values for _, talk in _within(value, home)]
    if not reading.messages:  # The values of a file are the messages of one conversation.
        inner, talks = (Step.EACH,), list[object](files)
    rows: list[Row] = []
    homes: list[object] = []
    applied = _Applied(reading, program, now_ms)
    for number, talk in enumerate(talks):
        group = list(laid_out((Row(held, key) for key, held in _within(talk, inner)),
                              reading.inside))
        for row, _, _ in applied.visible(group, applied.outline(Row(talk), group)):
            if program:
                row = program.display(row)
            if len(rows) < _ROWS and applied.text(row, reading.text)[0].strip():
                rows.append(row)
                homes.append((number, _key(row, reading.conversation)))
    path, steps = reading.time, _neighbours(homes)
    said = [reading.time_said(row) for row in rows]
    if path is None:  # Then only the times of the conversations count.
        path, said = reading.conversation_time, [
            value_at(Row(talk), reading.conversation_time) for talk in talks]
    fits: dict[First, list[Moment | None]] = _orders(
        said, steps if reading.time else (), choices.first, now_ms)
    if not fits:
        fits = {"day": [moment_of(value, now_ms=now_ms) for value in said]}
        present = [value for value in said if value is not None]
        if _in_digits(present) or present and not any(fits["day"]):
            return None
    first, at = next(iter(fits.items()))
    newest_first = choices.newest_first
    if newest_first is None:
        ids = [_key(row, reading.node) for row in rows]
        if reading.parent:
            steps = _answered(homes, ids, [_key(row, reading.parent) for row in rows]) or steps
        newest_first = _straight([moment and moment.ms for moment in at], steps) is False \
            if reading.time else _counted_down(ids, steps)
    open_order = (_which_order(path, said, first),) if path and len(fits) > 1 else ()
    return Found(replace(reading, first=first, newest_first=newest_first), open_order, 0.0,
                 frozenset(), stored=True)


@dataclass(slots=True)
class _Open:
    """One conversation while its messages come."""

    own_ms: int | None
    first: str
    last: str = ""
    said_last: str = ""
    shown: Speaker | None = None
    """The speaker of whom the last message is the example."""
    messages: int = 0
    dated: int = 0
    first_ms: int | None = None
    said: int = 0
    """A number that stands for all that was said so far."""
    speakers: set[str] = field(default_factory=set[str])
    others: bool = False


class ConversationCount:
    """Counts messages as they come. Of a conversation that is over only its counts stay."""

    def __init__(self, result: Understood) -> None:
        self.result = result
        self.speakers: dict[str, Speaker] = {}
        self.open: dict[int, _Open] = {}
        self.begun: Counter[int] = Counter()
        self.ended: list[int] = []
        self.answer_first = 0
        self.start: int | None = None
        self.first: list[Message] = []
        self.last: deque[Message] = deque(maxlen=3)
        self.broken = self.sound = 0

    def add(self, message: Message) -> None:
        result, number = self.result, message.conversation.number
        result.messages += 1
        for text in (message.text, message.speaker):
            if not text.isascii():
                if mended(text) is None:
                    self.sound += 1
                else:
                    self.broken += 1
        talk = self.open.get(number)
        if talk is None:
            if result.reading.conversation is None:
                self._close()
            talk = self.open[number] = _Open(message.conversation.time_ms, message.speaker)
        speaker = self.speakers.get(message.speaker)
        if speaker is None and len(self.speakers) < _COUNTED_SPEAKERS:
            speaker = self.speakers[message.speaker] = Speaker(message.speaker)
        if speaker is None:
            talk.others = True
            result.others += 1
        else:
            speaker.label = speaker.label or message.label
            speaker.messages += 1
            talk.speakers.add(speaker.name)
            begun = Begun(message.time_ms, message.time, message.text[:_EXAMPLE],
                          -result.messages if result.reading.newest_first else result.messages)
            if speaker.begun is None or begun.earlier(speaker.begun):
                speaker.begun = begun
        shown = speaker if speaker and not speaker.example and len(message.text) <= _EXAMPLE \
            and _WORDS.search(message.text) else None
        if shown:
            shown.example = message.text
        # What was said before a message stands behind it where the newest comes first.
        end = message.text[-_EXAMPLE:]
        earlier, later = (end, talk.shown) if result.reading.newest_first else (
            talk.said_last, shown)
        if later:
            later.before = earlier
        talk.said_last, talk.shown = end, shown
        talk.last = message.speaker
        talk.messages += 1
        if (ms := message.time_ms) is not None:
            talk.first_ms = talk.first_ms or ms
            talk.dated += 1
            self._span(ms)
            result.zoneless = result.zoneless or not _zoned(message.time)
        talk.said = hash((talk.said, message.speaker, message.text))
        if len(self.begun) < _COMPARED:
            self.begun[talk.said] += 1
        self.start = number if self.start is None else self.start
        if number == self.start:
            if len(self.first) < 3:
                self.first.append(message)
            self.last.append(message)

    def _span(self, ms: int) -> None:
        self.result.since_ms = min(ms, self.result.since_ms or ms)
        self.result.until_ms = max(ms, self.result.until_ms or ms)

    def _close(self) -> None:
        """Count the conversations that are over."""
        result = self.result
        for number, talk in self.open.items():
            result.conversations += 1
            speakers = frozenset(talk.speakers)
            result.talks[number] = Talk(talk.messages, speakers, talk.first_ms, talk.others)
            if talk.dated:
                result.before += talk.messages - talk.dated
            elif talk.own_ms:
                result.conversation_only += talk.messages
                self._span(talk.own_ms)
            else:
                result.undated += talk.messages
            result.together[speakers] += 1
            self.answer_first += ROLES.get(talk.first.lower()) == "ai" \
                and ROLES.get(talk.last.lower()) == "me"
            if len(self.begun) < _COMPARED:
                self.ended.append(talk.said)
        self.open.clear()

    def finish(self, choices: Choices = CHOICES_LEFT_OPEN) -> None:
        result = self.result
        self._close()
        self._letters()
        self._ranked()
        result.first = list(reversed(self.last)) if result.reading.newest_first else self.first
        asked = {question.about for question in result.questions}
        passed = result.passed
        kept = result.messages + passed.earlier
        roles = all(name.lower() in ROLES for name in self.speakers)
        if "text" in choices.fields and passed.wordless and not result.program:
            # One side alone cannot establish that every line was written by an AI.
            roles = roles and any(ROLES.get(name.lower()) == "me" for name in self.speakers)
        if result.reading.parent and not result.stored and (
                3 * passed.earlier > kept >= 4 or passed.earlier and not roles):
            result.questions.append(Question("versions", (str(passed.earlier), str(kept))))
        if passed.anew:
            result.questions.append(Question("anew", (str(passed.anew),)))
        again = sum(self.begun[said] > 1 for said in self.ended)
        if 10 * again > len(self.ended):
            result.questions.append(Question("again", (str(again), str(result.conversations))))
        if result.reading.time is None and not result.reading.newest_first and roles \
                and choices.newest_first is None and "exchange" not in asked \
                and 2 * self.answer_first > result.conversations:
            result.questions.append(Question("order"))
        # Among names an "Ai" may be a person.
        said: dict[str, Who] = {name: who for name in self.speakers
                                if (who := ROLES.get(name.lower())) and (roles or who != "ai")}
        # A sender id names an account even when it looks like a role.
        if result.program and result.program.people:
            said.clear()
        known = result.reading.who
        decide(result, {**said, **{
            name: who for name in self.speakers
            if (who := known.get(name) or known.get(speaker_mark(name)))}})

    def _letters(self) -> None:
        """Letters that were saved wrongly are mended only when all of the files were."""
        if not self.broken or self.sound:
            return
        self.result.reading = replace(self.result.reading, mend=True)

        def whole(text: str) -> str:
            return mended(text) or text

        renamed: dict[str, Speaker] = {}
        for name, speaker in self.speakers.items():
            name, speaker.example, speaker.before = map(whole, (
                name, speaker.example, speaker.before))
            speaker.name = name
            renamed[name] = speaker
        self.result.together = Counter({
            frozenset(map(whole, names)): count
            for names, count in self.result.together.items()})
        self.result.talks = {number: talk._replace(speakers=frozenset(map(whole, talk.speakers)))
                             for number, talk in self.result.talks.items()}
        self.speakers = renamed
        self.first, last = ([replace(message, text=whole(message.text), speaker=whole(
            message.speaker)) for message in messages] for messages in (self.first, self.last))
        self.last = deque(last)

    def _ranked(self) -> None:
        result = self.result
        ranked = sorted(self.speakers.values(), key=lambda speaker: -speaker.messages)
        result.speakers = ranked[:MAX_SPEAKERS]
        result.others += sum(speaker.messages for speaker in ranked[MAX_SPEAKERS:])


def decide(found: Understood, who: Mapping[str, Who]) -> None:
    """Say who the speakers in ``who`` are. The questions about speakers are asked anew: every
    one needs an answer, even when the person importing the file is absent."""
    for speaker in found.speakers:
        if speaker.name in who:
            speaker.who = who[speaker.name]
    known = {speaker.name: speaker.who for speaker in found.speakers if speaker.who}
    found.reading = replace(found.reading, who=known)
    mine = {name for name, one in known.items() if one == "me"}
    found.mine = sum(count for names, count in found.together.items() if names & mine)
    found.questions = [question for question in found.questions
                       if question.about not in ("me", "who")]
    found.suggested = None
    unknown = tuple(speaker.name for speaker in found.speakers if speaker.who is None)
    if not mine and unknown:
        found.questions.append(Question("me", unknown))
        found.suggested = _always(found)
    elif unknown:
        found.questions.append(Question("who", unknown))


def _always(found: Understood) -> str | None:
    """The one speaker who is in all of three or more conversations."""
    if found.conversations < 3:
        return None
    names = frozenset[str].intersection(*found.together)
    return next(iter(names)) if len(names) == 1 else None


def _zoned(value: object) -> bool:
    if not isinstance(value, str) or _NUMBER.fullmatch(value.strip()):
        return True
    found = _ISO.fullmatch(value.strip())
    return found["zone"] is not None if found else bool(re.search(
        r"(?:[+-]\d{4}|GMT|UTC|Z)$", value.strip()))


def local_zone(now: datetime | None = None) -> str:
    """The computer's zone as the preview names it."""
    here = (now or datetime.now()).astimezone()
    offset = here.utcoffset() or timedelta()
    return f"{here.tzname()}, {timezone(offset).tzname(None)}"
