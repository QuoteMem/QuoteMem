"""A chat file as the past-history import takes it: what the preview shows of it, what the
person says of it, and its turns.

`look` reads the files with the person's answers and, where he gave none, by the reading he
agreed to for the same user before. Every speaker needs an answer (`Look.open`): an unknown one
decides whether his words may become memories. Chats between people require a dataset.

`Look.sessions` reads the files a second time and gives the conversations as sessions of turns.
A turn is one human message with any reply from an AI. Its key names it in every
later file, whatever program wrote it, wherever it stands and whoever is named as its speaker:

- a message with an id: its conversation, its id and its words;
- one with a time: its conversation, the time as the file writes it and its words;
- else: its conversation, its words and the two messages before it.

The last two also count the equal ones before it in the file. The conversation is its own id;
without one it is left out, a number is no message's id, and the session is named after the
person's first message and when that was said, or else when the conversation was. An id that is
an email address or a phone number counts as none, for a hash of such a one is no protection.
Numbers and digits are the same in a key, for a table has only texts.
The words are in the key as the privacy rule hides them (`privacy_rule.hide`), whatever the
setting is, and the key is a hash.

The program that wrote the files is known only by its stored description
(`chat_shape.programs`). Every word of a file that is shown is masked (`masked`).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from itertools import groupby
from pathlib import Path, PurePath
from typing import Any, Final, cast, get_args

from quotemem.agent.chat_files import REASONS, ChatParts, Refused, known_encoding
from quotemem.agent.chat_shape import (
    ANSWERED,
    MAX_BRANCHED,
    NOTES,
    OPTIONAL,
    Answer,
    Choices,
    Chosen,
    First,
    Message,
    NoField,
    Question,
    Reading,
    Speaker,
    Understood,
    Who,
    again,
    decide,
    path_of,
    path_text,
    program_of,
    understand,
)
from quotemem.agent.chat_shape import (
    Path as FieldPath,
)
from quotemem.agent.cut_values import TELLS, clip
from quotemem.agent.pii import mask_pii, name_has_pii
from quotemem.agent.secrets import SecretMatcher, mask_across
from quotemem.agent.transcripts import CHAT_FILE, ImportRefused, Said, Session, Turn, sha16
from quotemem.core.errors import QuoteMemError
from quotemem.core.privacy_rule import hide

MAX_DATASET_CHARS: Final = 80
KEPT_CHARS: Final = 24_000
"""The characters of a message that are kept. An Add takes fewer, and what stands beyond does
not reach the place where it is cut (`cut_values.REACH`)."""
KEY_CHARS: Final = 12_512
"""The words of a message that its key is made from."""
_PIECE_TURNS: Final = 1_500
_PIECE_CHARS: Final = 4_000_000
"""A longer conversation comes in several sessions of one name."""
_IN_A_KEY: Final = ("text", "answer", "time", "clock", "id", "conversation", "conversation_id")
"""The fields that decide a message's key."""
_LOOKED_AT: Final = 20_000
"""The characters of a text that are looked at to show its beginning."""
_HYPHENS: Final = str.maketrans("\u2010\u2011\u2012\u2212", "----")

_DATE_HELP: Final = "Use YYYY-MM-DD for each date and keep the time and zone if present."
QUESTIONS: Final[Mapping[str, str]] = {
    "list": "Which list holds the messages: {0}? The first is read here.",
    "text": "Which field is the text: {0}? The first is read here.",
    "speaker": "Which field says who is speaking: {0}? The first is read here.",
    "exchange": "Is each record a question and its answer? Fields with a text: {0}.",
    "conversation": "Does one of these fields name the conversation: {0}?",
    "time": "Is one of these the time of the message: {0}? The line \"read from\" shows which one "
            "is read here, if any.",
    "date": "{0} looks like a date or a clock time, but it is not understood, and no time is read "
            f"from it. {_DATE_HELP}",
    "day_month": "In which order do the day, the month and the year stand in {1}, as in {2}? The "
                 "{3} is read first here.",
    "order": "The file has no times, and its conversations seem to begin with an answer. Does it "
             "begin with the newest message?",
    "versions": "{1} of {2} messages are left out as earlier versions of others. Is that right?",
    "edits": "Messages that have the id of an earlier one of the same speaker, or name it: {1}. "
             "Are they edits of it? All of them are read here.",
    "anew": "Places where a conversation begins anew, or answers a message that is not in the "
            "file: {1}. All of it is read here. Is a part of it an earlier version of another?",
    "again": "{1} of {2} conversations are the beginning of another one, or the same. Does the "
             "file say the same things more than once? All of them are read here.",
    "me": "Which speaker are you?",
    "who": "Who is {0}: an AI, another person, or you?",
}
"""What the file does not decide (`chat_shape.Question`), in words."""
LEFT_OUT: Final = (
    ("earlier", "earlier versions of messages"),
    ("unsaid", "service messages, hidden messages and calls to a tool"),
    ("forwarded", "forwarded messages, which somebody else wrote"),
    ("attached", "attached texts"),
    ("wordless", "messages without words in the field of the text (pictures, calls)"),
    ("parts", "parts of messages that are no text"),
    ("nobody", "messages that do not say who is speaking"),
    ("undated", "times that are not understood"),
    ("lines", "lines that are no JSON"),
    ("texts", "single texts over 16 million characters"),
    ("records", "records that are too large"),
)


# What is shown ----------------------------------------------------------------------------------
def _on_a_line(text: str) -> str:
    return " ".join("".join(
        c if c.isprintable() else "" if unicodedata.category(c) == "Cf" else " "
        for c in text.translate(_HYPHENS)).split())


def masked(text: object, size: int = 100, *, before: str = "", at_letter: bool = False) -> str:
    """Words of a file as they may be shown: on one line, without characters that steer a
    terminal or stand unseen between others, and without secrets, addresses and phone numbers.
    ``before``: what was said right before them, which may be the label of a secret.
    ``at_letter`` shows them around the first letter that is not of ASCII."""
    # They are brought into one form before they are masked, for an unseen character hides a
    # number; and they are masked before they are cut, so that no half of a secret stays.
    said = str(text)
    line = _on_a_line(said[:_LOOKED_AT])
    if len(said) > _LOOKED_AT:
        line = line.rpartition(" ")[0] or line
    label = [_on_a_line(before[-TELLS:])] if before else []
    shown = mask_pii(mask_across((*label, line), SecretMatcher())[-1])
    if name_has_pii(shown):  # joined to a word by a sign, as in "whatsapp:+1..."
        shown = "[redacted]"
    if at_letter:
        shown = shown[max(0, next((n for n, c in enumerate(shown) if not c.isascii()), 0) - 40):]
    return shown if len(shown) <= size else shown[:size - 1] + "…"


def asked(question: Question, shown: Mapping[str, str] | None = None) -> dict[str, Any]:
    """A question as the command and the page ask it: ``about`` what, in words (``text``, of the
    ``names`` in it), what of a request answers it (``answer``: a field of ``fields``,
    ``date_order``, ``newest_first`` or ``who``; null for a note), and the values that the file
    itself suggests (``choices``, null for no such field)."""
    answer = ANSWERED[question.about]
    # A choice can join several fields. Check each step and the entire path before display.
    names = [shown[name] if shown and answer == "who" else
             _shown_path(path_of(name)) if answer == "text" and masked(name, _LOOKED_AT) == name
             else masked(name) for name in question.names]
    # Two speakers may look the same when they are masked.
    distinct = list(dict.fromkeys(names))
    listed = ", ".join(distinct[:20]) + (", ..." if len(distinct) > 20 else "")
    choices: list[object] = list(_VALUES.get(answer, ()))
    if question.about != "date" and answer in get_args(Chosen.__value__):
        # What is masked cannot be named in a request.
        choices += [name for name, shown in zip(question.names, names, strict=True)
                    if name == shown]
    if answer in OPTIONAL:
        choices.append(None)
    return {"about": question.about, "names": names, "answer": answer, "choices": choices,
            "text": QUESTIONS[question.about].format(listed, *names, "", "", "")}


def _shown_path(path: FieldPath) -> str:
    return path_text(tuple(masked(step) if isinstance(step, str) else step for step in path))


def _plain_name(found: Understood, speaker: Speaker) -> str:
    return masked((speaker.label if found.reading.label else speaker.name) or "") or "Person"


_MARKS: Final = str.maketrans("0123456789abcdef", "bcdfghjkmnpqrstv")
"""The letters of a mark. One with digits is a code to a forget, and every other memory with the
name a place where that code can still be read."""


def _marked_name(found: Understood, speaker: Speaker) -> str:
    """A speaker's name with a mark that is the same in every file that he is in: it is made
    from his id, or else from what he said first."""
    begun = speaker.begun
    known: list[object] = [own] if found.reading.label and (own := _own(speaker.name)) else [
        "", str(begun.time), _words(begun.text)] if begun else []
    return f"{_plain_name(found, speaker)} ({sha16(['speaker', *known])[:6].translate(_MARKS)})"


def shown_names(found: Understood) -> dict[str, str]:
    """How each speaker is shown. Those of one name are told apart by a mark (`_marked_name`),
    and not by their number in this file: it can be another one's in the next file."""
    alike = Counter(_plain_name(found, speaker) for speaker in found.speakers)
    shown: dict[str, str] = {}
    taken: set[str] = set()
    for speaker in sorted(found.speakers, key=lambda one: one.begun.place if one.begun else 0):
        name = _plain_name(found, speaker)
        if alike[name] > 1:
            name = _marked_name(found, speaker)
        number = next(n for n in range(1, len(taken) + 2)
                      if (name if n == 1 else f"{name} ({n})") not in taken)
        shown[speaker.name] = name if number == 1 else f"{name} ({number})"
        taken.add(shown[speaker.name])
    return shown


def chat_document(found: Understood, others: int) -> dict[str, Any]:
    """What was understood, with every word of the file masked."""
    reading, passed = found.reading, found.passed
    fields = {name: path for name in (
        "messages", "text", "answer", "speaker", "time", "clock", "id", "parent",
        "conversation", "conversation_id", "title", "conversation_time")
        if (path := getattr(reading, name)) is not None}
    shown = shown_names(found)
    return {
        "program": None if found.program is None else found.program.title,
        "conversations": found.conversations, "messages": found.messages,
        "since_ms": found.since_ms, "until_ms": found.until_ms,
        "fields": {name: _shown_path(path) for name, path in fields.items()},
        "fields_seen": [{"field": path, "example": masked(one.example, 60, before=one.before),
                         "text": one.text}
                        for one in found.fields
                        if (path := path_text(one.path)) == _shown_path(one.path)],
        "speakers": [{
            "name": shown[speaker.name], "messages": speaker.messages, "who": speaker.who,
            "example": masked(speaker.example, before=speaker.before)}
            for speaker in found.speakers],
        "messages_of_further_speakers": found.others,
        "suggested": None if found.suggested is None else shown.get(found.suggested),
        "conversations_with_me": found.mine,
        "first": [{"speaker": shown.get(message.speaker, masked(message.speaker)),
                   "time_ms": message.time_ms, "text": masked(message.text, 300, before=before)}
                  for before, message in zip(("", *(message.text for message in found.first)),
                                             found.first, strict=False)],
        "questions": [asked(question, shown) for question in found.questions],
        "times": {"of_the_message_before": found.before, "of_the_conversation":
                  found.conversation_only, "none": found.undated, "without_a_zone":
                  found.zoneless},
        "newest_first": reading.newest_first, "letters_mended": reading.mend,
        "left_out": {name: count for name, _ in LEFT_OUT if (count := getattr(passed, name))},
        "files": {"read": found.files, "another_kind_of_chat": len(found.other_chats),
                  "no_chat": len(found.no_chat) + others},
    }


# What the person says ---------------------------------------------------------------------------
_WHO: Final[tuple[Who, ...]] = get_args(Who.__value__)
_VALUES: Final[Mapping[Answer | None, tuple[object, ...]]] = {
    "date_order": get_args(First.__value__), "newest_first": (True, False), "who": _WHO}
"""What can be said that is no field."""


@dataclass(frozen=True, slots=True)
class Answers:
    """The person's answers in a request: ``{"fields"?: {name: path or null}, "date_order"?:
    "day"|"month"|"year", "newest_first"?: bool, "who"?: {speaker: "me"|"ai"|"person"|
    "leave_out"}, "encoding"?, "no_header"?: bool, "day"?: "YYYY-MM-DD"}``.
    Name speakers as in the file or the preview."""

    choices: Choices
    who: Mapping[str, Who]
    encoding: str | None
    day: date | None = None
    no_header: bool = False

    @classmethod
    def of(cls, request: Mapping[str, object], *, interactive: bool = False) -> Answers:
        fields, who = (_object(request, name) for name in ("fields", "who"))
        order, newest = request.get("date_order"), request.get("newest_first")
        encoding = request.get("encoding")
        no_header = request.get("no_header", False)
        if not isinstance(no_header, bool):
            raise QuoteMemError("invalid_request", "no_header is true or false")
        if order not in (None, *_VALUES["date_order"]) or newest not in (None, True, False):
            raise QuoteMemError("invalid_request", "date_order is day, month or year, and "
                                                   "newest_first is true or false")
        if any(value not in _WHO for value in who.values()):
            raise QuoteMemError("invalid_request", f"A speaker is one of {', '.join(_WHO)}")
        if encoding is not None and not (
                isinstance(encoding, str) and known_encoding(encoding)):
            raise QuoteMemError("invalid_request", "There is no such encoding")
        day = request.get("day")
        try:
            if day is not None:
                if not isinstance(day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                    raise ValueError
                day = date.fromisoformat(day)
        except ValueError:
            raise QuoteMemError("invalid_request", "Give a calendar day as YYYY-MM-DD") from None
        chosen: dict[Chosen, Any] = {}
        for name, path in fields.items():
            if name not in get_args(Chosen.__value__) or not isinstance(path, str | None):
                raise QuoteMemError("invalid_request", "fields names " + ", ".join(
                    get_args(Chosen.__value__)) + ", each a field of the file or null")
            chosen[cast(Chosen, name)] = None if path is None else path_of(path)
        return cls(Choices(chosen, cast(Any, order), cast(Any, newest), interactive),
                   cast(Mapping[str, Who], who), encoding, day, no_header)


def _object(request: Mapping[str, object], name: str) -> dict[str, object]:
    value = request.get(name)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise QuoteMemError("invalid_request", f"{name} is an object")
    return cast(dict[str, object], value)


def _say_who(found: Understood, who: Mapping[str, Who]) -> None:
    """Take the answers about speakers, by the names that are shown, also with the mark that
    another file needs, or as the file writes them. A name that is nobody's or that of several
    is refused, unless it is still open which fields are read: then the speakers can be
    others."""
    shown = shown_names(found)
    known = {name: real for real, name in shown.items()}
    for speaker in found.speakers:
        for name in (_marked_name(found, speaker), speaker.name):
            known.setdefault(name, speaker.name)
    said: dict[str, Who] = {}
    for name, one in who.items():
        if name in known:
            said[known[name]] = one
        elif all(question.about in {*NOTES, "me", "who"} for question in found.questions):
            alike = [shown[speaker.name] for speaker in found.speakers
                     if _plain_name(found, speaker) == name]
            raise ImportRefused("chat_speaker", f"Several people are named {name}: "
                                f"{', '.join(alike[:20])}" if alike else
                                f"Nobody in the file is named {masked(name)}")
    decide(found, said)


def look(parts: ChatParts, answers: Answers, stored: Sequence[Reading], *,
         now_ms: int) -> Look:
    """What the files hold, with the person's answers.

    Raises:
        Refused: The files cannot be read, or hold no chat.
        ImportRefused: ``chat_field`` for a field that is not in the files, ``chat_speaker`` for
            a speaker who is not.
    """
    try:
        found = understand(parts, encoding=answers.encoding, now_ms=now_ms,
                           choices=answers.choices, stored=stored)
    except NoField as missing:
        message = ("Check the time field name and format. " + _DATE_HELP if missing.name == "time"
                   else f"The files have no such field to read as {missing.name}")
        raise ImportRefused("chat_field", message, field=missing.name) from None
    _say_who(found, answers.who)
    day_ms = None
    if answers.day is not None:
        if not date(2000, 1, 1) <= answers.day <= datetime.fromtimestamp(now_ms / 1000).date():
            raise QuoteMemError("invalid_request", "Choose a day from 2000-01-01 through today")
        day_ms = int(datetime.combine(answers.day, datetime.min.time()).timestamp() * 1000)
    return Look(found, parts, answers.encoding, now_ms, day_ms)


@contextmanager
def refused() -> Iterator[None]:
    """A file that cannot be read as an import action answers it: ``chat_unreadable`` with its
    ``reason``, and for an unknown encoding a line in each possible one (``shown``)."""
    try:
        yield
    except Refused as refusal:
        shown = {encoding: masked(line, at_letter=True)
                 for encoding, line in refusal.shown.items()}
        raise ImportRefused("chat_unreadable", REASONS[refusal.reason], reason=refusal.reason,
                            **({"shown": shown} if shown else {})) from None


def dataset_for(parts: ChatParts, encoding: str | None, name: str) -> str:
    """What a dataset for the chats is called when the person says nothing: as the program that
    wrote them, else as the file ``name``."""
    program = program_of(parts, encoding)
    if program is not None:
        return program.title
    stem = masked(PurePath(name).stem, MAX_DATASET_CHARS)
    left = re.sub(r"\[[^\]]*\]", "", stem)  # what no mask took away
    return stem if any(c.isalnum() for c in left) else CHAT_FILE.title


# The turns --------------------------------------------------------------------------------------
@dataclass(slots=True)
class Skipped:
    """What of the files is in no turn: messages of speakers the person leaves out
    (``left_out``) and of an AI before the person's first of a conversation (``before_me``),
    turns outside the time that is asked for, and turns that stand in the files twice."""

    left_out: int = 0
    before_me: int = 0
    ai: int = 0
    outside_chats: int = 0
    out_of_range: int = 0
    duplicate: int = 0
    word_matches: int = 0


@dataclass(slots=True)
class Look:
    """Files that were understood (`look`)."""

    found: Understood
    parts: ChatParts
    encoding: str | None
    now_ms: int
    day_ms: int | None = None
    skipped: Skipped = field(default_factory=Skipped)

    @property
    def software(self) -> str | None:
        """The program that wrote the files, as a word of the service's own."""
        return None if self.found.program is None else self.found.program.software

    @property
    def open(self) -> bool:
        """Whether a question is left without whose answer nothing is imported."""
        return any(question.about not in NOTES for question in self.found.questions)

    @property
    def changed(self) -> bool:
        """Whether the messages were read from other fields the last time, so that the ones
        that were imported have other keys now."""
        then = self.found.replaced
        return then is not None and any(
            getattr(self.found.reading, name) != getattr(then, name) for name in _IN_A_KEY)

    @property
    def people(self) -> bool:
        return self.found.between_people()

    def check_destination(self, *, dataset: bool) -> None:
        if self.found.undated and not dataset:
            raise ImportRefused("chat_undated", "This file has conversations without dates. "
                                "They can only go into a dataset, even when you give a day.")
        if self.people and not dataset:
            raise ImportRefused("chat_people", "Chats between people can only go into a dataset.")
        if self.found.messages and not self.open and not self.found.others and not any(
                speaker.who in ("me", "person") for speaker in self.found.speakers):
            raise ImportRefused("chat_nobody", "No human messages were selected. "
                                "An AI's words alone make no memory.")

    def document(self) -> dict[str, Any]:
        """What the preview shows of the files."""
        return {**chat_document(self.found, self.parts.others), "changed": self.changed,
                **({"csv_headers": self.found.passed.headers} if self.parts.csv else {}),
                "people": self.people, "day": None if self.day_ms is None else
                datetime.fromtimestamp(self.day_ms / 1000).date().isoformat()}

    def sessions(self, since_ms: int | None, until_ms: int, *, include_undated: bool = True,
                 leaves_out: Callable[[str], bool] = lambda _name: False,
                 session_ids: Mapping[int, str] | None = None) -> Iterator[Session]:
        """The conversations with the turns that were said in a time, in the order of the
        files. A turn's place counts all of the person's messages before it.
        Chats left out of the selection still appear in the list but add no word matches."""
        reading = self.found.reading
        keys = _Keys()
        rows = ((message, part) for part, messages in enumerate(again(
            self.found, self.parts, encoding=self.encoding, now_ms=self.now_ms))
            for message in messages)
        talks = self._gathered(rows) if (reading.newest_first or reading.parent
                                         or reading.inside or reading.conversation) \
            else self._streamed(rows)
        names = shown_names(self.found)
        # A later file may contain only one of two people with the same display name.
        visible = set(names.values())
        marks = {s.name: mark for s in self.found.speakers
                 if reading.label and _own(s.name) and names[s.name] == _plain_name(self.found, s)
                 and (mark := _marked_name(self.found, s)) not in visible}
        for talk in talks:
            reader = _Talk(self.found, keys, self.skipped, since_ms, until_ms, names, marks,
                           leaves_out)
            yield from reader.pieces(talk, include_undated, session_ids, self.day_ms)

    def _streamed(self, rows: Iterator[_Read]) -> Iterator[Iterator[_Row]]:
        for number, talk in groupby(rows, lambda row: row[0].conversation.number):
            yield self._timed(talk, self.found.talks[number].first_ms)

    def _gathered(self, rows: Iterator[_Read]) -> Iterator[Iterator[_Row]]:
        """Each conversation once all of it is read, in the order in which it was said."""
        waiting: dict[int, list[_Read]] = {}
        held = 0
        for message, part in rows:
            number = message.conversation.number
            talk = waiting.setdefault(number, [])
            talk.append((replace(message, text=message.text[:KEPT_CHARS])
                         if len(message.text) > KEPT_CHARS else message, part))
            held += 1
            if held > MAX_BRANCHED:
                raise Refused("too_long")
            if len(talk) == self.found.talks[number].messages:
                held -= len(talk)
                yield self._sorted(waiting.pop(number))

    def _sorted(self, rows: list[_Read]) -> Iterator[_Row]:
        if self.found.reading.newest_first:
            rows.reverse()
        first = next((row.time_ms for row, _ in rows if row.time_ms is not None), None)
        timed = list(self._timed(rows, first))
        if first is not None:
            timed.sort(key=lambda row: cast(int, row[2]))
        return iter(timed)

    @staticmethod
    def _timed(rows: Iterable[_Read], first_ms: int | None) -> Iterator[_Row]:
        """Each message with its time: its own, else that of the one before it, at the beginning
        the first one that is known, else the conversation's own."""
        at = first_ms
        for message, part in rows:
            if message.time_ms is not None:
                at = message.time_ms
            yield message, part, message.conversation.time_ms if at is None else at


type _Read = tuple[Message, int]
"""A message and the number of its file."""
type _Row = tuple[Message, int, int | None]
"""The same with the time known from the file."""


def _own(value: str | int | None) -> str | None:
    """An id of the file as it goes into a key."""
    return None if value is None or name_has_pii(name := str(value)) else name


def _words(text: str) -> str:
    return hide(clip(text, end=KEY_CHARS))[0]


class _Keys:
    """The keys of messages. Equal ones without an id are counted in each file anew, so that
    the same message in two files has one key."""

    def __init__(self) -> None:
        self._equal: Counter[tuple[int, str]] = Counter()

    @staticmethod
    def own(conversation: str | None, message: Message) -> str | None:
        """The message's own id. A number is one only in a conversation that has an id."""
        own = _own(message.id)
        return None if own is None or conversation is None and own.isdecimal() else own

    def of(self, conversation: str | None, message: Message, part: int, before: Iterable[str],
           kind: str = "") -> tuple[str, bool]:
        """The key and whether only words and their count identify the turn."""
        words = _words(message.text)
        if (own := self.own(conversation, message)) is not None:
            return sha16([kind, "id", conversation, own, words]), False
        like = sha16([kind, "time", conversation, str(message.time), words]
                     if message.time is not None else
                     [kind, "after", conversation, words, *map(_words, before)])
        self._equal[part, like] += 1
        key = sha16([like, self._equal[part, like]])
        return key, conversation is None and message.time is None


PEOPLE_PREFIX: Final = "qm-chat:"
PEOPLE_PER_ADD: Final = 30
PEOPLE_CHARS: Final = 12_000
DIGEST_CHARS: Final = 16


@dataclass(slots=True, kw_only=True)
class FileTurn(Turn):
    """The source file, conversation number and whether only words identify the turn."""

    part: int
    talk: int
    words_only: bool = False
    opening: str = ""


def opening_of(turns: Sequence[Turn]) -> str:
    """The longest source prefix through a turn in this group."""
    return max((turn.opening for turn in turns[:PEOPLE_PER_ADD] if isinstance(turn, FileTurn)),
               key=len, default="")


@dataclass(slots=True)
class PersonTurn(FileTurn):
    """One human message with its participant and its batch in the whole conversation."""

    participant: str = ""
    speaker: str | None = None
    marked: str | None = None
    batch: int = 0

    def words_key(self) -> str:
        """Fingerprint just the words counted in this message's import key."""
        return sha16([_words(self.users[0].text)])


class _Talk:
    """The turns of one conversation, in pieces."""

    def __init__(self, found: Understood, keys: _Keys, skipped: Skipped, since_ms: int | None,
                 until_ms: int, names: Mapping[str, str], marks: Mapping[str, str],
                 leaves_out: Callable[[str], bool],
                 ) -> None:
        self.found = found
        self.names = names
        self.marks = marks
        self.leaves_out = leaves_out
        self.who = found.reading.who
        self.participants: dict[str, str] = {}
        self.people = False
        self.batch = self.count = self.length = 0
        self.keys = keys
        self.skipped = skipped
        self.since_ms = since_ms
        self.until_ms = until_ms
        self.title: str | None = None
        self.turns: list[Turn] = []
        self.chars = 0
        self.said_last = ""
        self.known: set[str] = set()

    def pieces(self, rows: Iterable[_Row], include_undated: bool,
               session_ids: Mapping[int, str] | None, day_ms: int | None) -> Iterator[Session]:
        before: deque[str] = deque(maxlen=2)
        conversation = name = beginning = None
        opening: str | None = None
        places = -1
        inside = False
        turn: Turn | None = None
        for index, (message, part, known) in enumerate(rows):
            # An assigned day dates the import. Only source times identify the chat.
            at = day_ms if known is None else known
            if index == 0:
                talk = self.found.talks[message.conversation.number]
                self.people = self.found.between_people(talk)
            who = self.who.get(message.speaker, "person")
            if opening is not None and who in ("me", "person", "ai"):
                opening += sha16(["opening", beginning, opening, _words(message.text)])
                # Even a first turn sent alone needs two messages to establish the order.
                if isinstance(turn, FileTurn) and not turn.opening:
                    turn.opening = opening
            if who in ("me", "person"):
                places += 1
                inside |= self._in_range(at) and (at is not None or include_undated)
                if name is None:
                    conversation = _own(message.conversation.id)
                    self.title = message.conversation.title
                    beginning = sha16(["chat", conversation]) if conversation is not None else \
                        self._name(message, part, known)
                    name = (session_ids.get(message.conversation.number, beginning)
                            if session_ids else beginning)
                if self.people:
                    if self.count >= PEOPLE_PER_ADD or (
                            self.count and self.length + len(message.text) > PEOPLE_CHARS):
                        self.batch += 1
                        self.count = self.length = 0
                    self.count += 1
                    self.length += len(message.text)
                boundary = self.count == 1 if self.people else places % 3 == 0
                if boundary and (len(self.turns) >= _PIECE_TURNS
                                        or self.chars > _PIECE_CHARS):
                    yield self._piece(name)
                turn = self._turn(name, conversation, message, part, at, before, places)
                if isinstance(turn, FileTurn) and not places and turn.words_only:
                    opening = ""
            elif who != "ai":
                self.skipped.left_out += 1
            elif self.people:
                self.skipped.ai += 1
            elif places < 0:
                self.skipped.before_me += 1
            elif turn is not None:
                self._answered(turn, message, at)
            if opening:
                # Any turn may be the only new one in this part of the chat.
                if isinstance(turn, FileTurn):
                    turn.opening = opening
                if len(opening) >= (PEOPLE_PER_ADD - 1) * DIGEST_CHARS:
                    opening = None
            before.append(message.text[:KEPT_CHARS])
            self.said_last = message.text[-TELLS:]
        if places >= 0 and not inside:
            self.skipped.outside_chats += 1
        if self.turns and name is not None:
            yield self._piece(name)

    def _name(self, first: Message, part: int, at: int | None) -> str:
        """The name of a session without an id, after the person's first message in it: two may
        begin with the same words, but at another time."""
        times = (first.time, first.conversation.time, at)
        time = next((time for time in times if time is not None), None)
        return self.keys.of(None, replace(first, time=time), part, (), "first")[0]

    def _piece(self, name: str) -> Session:
        first = self.turns[0]
        session = Session(CHAT_FILE.key, name, Path(), None, 0, self.turns,
                          self.title or masked(first.users[0].text, before=first.before))
        self.turns, self.chars = [], 0
        return session

    @staticmethod
    def _person(name: str, first: Message, key: str) -> str:
        """The participant that a speaker of the session ``name`` is: his id in the file with
        his name, or his name alone. One that must not be kept, not even as a hash, gives the
        key of his first message."""
        own = _own(first.speaker)
        return key if own is None else sha16(["person", name, own, _own(first.label)])

    def _in_range(self, at: int | None) -> bool:
        return at is None or at < self.until_ms and (
            self.since_ms is None or at >= self.since_ms)

    def _turn(self, name: str, conversation: str | None, message: Message, part: int,
              at: int | None, before: Iterable[str], place: int) -> Turn | None:
        """The turn that a message of the person begins; None for one that is not wanted."""
        wanted = self._in_range(at)
        self.skipped.out_of_range += not wanted
        if not self.people and not wanted and (
                message.time is not None or self.keys.own(conversation, message) is not None):
            return None  # the key of no other turn depends on it
        key, words_only = self.keys.of(conversation, message, part, before)
        if self.people and message.speaker not in self.participants:
            self.participants[message.speaker] = self._person(name, message, key)
        if not wanted:
            return None
        if key in self.known:
            self.skipped.duplicate += 1
            if words_only and not self.leaves_out(name):
                self.skipped.word_matches += 1
            return None
        self.known.add(key)
        self.chars += min(len(message.text), KEPT_CHARS)
        words = [Said(message.text[:KEPT_CHARS], at)]
        if self.people:
            label = None if self.who.get(message.speaker) == "me" else self.names.get(
                message.speaker, "Person")
            turn = PersonTurn(key, place, words, ended=True, before=self.said_last, part=part,
                              talk=message.conversation.number, words_only=words_only,
                              batch=self.batch, speaker=label,
                              marked=self.marks.get(message.speaker),
                              participant=self.participants[message.speaker])
        else:
            turn = FileTurn(key, place, words, ended=True, before=self.said_last, part=part,
                            talk=message.conversation.number, words_only=words_only)
        self.turns.append(turn)
        return turn

    def _answered(self, turn: Turn, message: Message, at: int | None) -> None:
        said = turn.assistant
        if said is None:
            turn.assistant = said = Said(message.text[:KEPT_CHARS], at)
        elif len(said.text) < KEPT_CHARS:
            turn.assistant = Said(f"{said.text}\n\n{message.text}"[:KEPT_CHARS], said.time_ms)
        else:
            return
        self.chars += min(len(message.text), KEPT_CHARS)

