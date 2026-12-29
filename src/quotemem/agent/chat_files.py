"""The records of chat files, one by one and in bounded memory.

A CSV file gives one record per row, by the names of its columns. JSON may be a document, JSON
Lines or consecutive documents. The filename does not determine the format. `ChatParts` opens
the files a person chose, from the disk or as the service keeps them (`agent.chat_folder`): each
file, and each member of a ZIP, that begins as a JSON list, object or table is a `Part`. A text
with a comma in its first line is no table. Names are only shown, never used as a path.

`Values` reads one part. A value of up to `WHOLE` characters is decoded at once
(`Values.whole`). A larger one is opened (`Values.opened`) and its members are read one by one.
A single text over that size, such as a picture written as letters, is left out and counted, and
what stands around it stays. In a file with one value a line, a line that is no JSON is passed
and counted (`Values.each`), wherever it stands; in any other file it refuses the file.

What cannot be read raises `Refused` with a reason and, for letters that are not UTF-8, one
text of the file as the likely encodings show it. Nothing here writes, logs or keeps a word of
what it reads.
"""

from __future__ import annotations

import codecs
import csv
import io
import json
import locale
import re
import stat
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Literal, Self, cast

MAX_TEXT_BYTES: Final = 1 << 30
"""More JSON than this in one set of files is refused."""
MAX_MEMBERS: Final = 10_000
"""A ZIP with more members is refused."""
WHOLE: Final = 16 * 1_048_576
"""The characters of a value that is decoded at once."""
MEMBERS: Final = 1_000_000
"""A value with more members than this is opened, however few characters it has."""
MAX_LEVELS: Final = 100
"""An opened value may hold opened values this deep. A value decoded at once is as deep as
Python's decoder reads."""
_CHUNK: Final = 1 << 20
_LINES_AHEAD: Final = 8
_ROWS_AHEAD: Final = 1_000
"""The rows of a table that tell at most whether the first one names its columns."""
_TEXT_SHOWN: Final = 16_384
"""The bytes of a text around a letter that is no UTF-8 that are shown at most."""
_SPACE: Final = re.compile(r"[ \t\n\r]*")
_IN_TEXT: Final = re.compile(r'(?:[^"\\]++|\\.)*+', re.S)
_DECODER: Final = json.JSONDecoder()
_ENCODINGS: Final = ("gb18030", "big5", "shift_jis", "euc_kr", "cp1251", "cp1252")
"""Encodings a text is shown in after the computer's own, in this order."""
csv.field_size_limit(WHOLE)

type Reason = Literal["csv", "long_row", "empty", "web_page", "not_json", "cut", "too_deep",
                      "too_large", "too_long", "too_many", "unreadable", "encoding", "no_chat",
                      "file_list"]

REASONS: Final[dict[Reason, str]] = {
    "csv": "Check the CSV quotes and columns. Each column needs its own name and each "
           "row must have the same number of fields.",
    "long_row": "A row of the CSV table has more than 16 million characters. Check its quotes.",
    "empty": "The file is empty.",
    "web_page": "This is a web page. Choose JSON when you export.",
    "not_json": "The file is not JSON or CSV, or it is damaged.",
    "cut": "The file ends in the middle. Export it again.",
    "too_deep": "The file is nested too deeply.",
    "too_large": "Choose at most 1 GiB of chat files at a time.",
    "too_long": "One conversation has too many messages to be read.",
    "too_many": "The ZIP holds more than 10,000 files.",
    "unreadable": "The file cannot be opened.",
    "encoding": "The letters of this file are not in UTF-8, or not in the encoding that was "
                "given.",
    "no_chat": "This file holds no chat that can be recognised. It needs a list of messages "
               "with a speaker and text. For a short chat with names, give the field that "
               "holds them with --speaker FIELD. For just one message, name both fields "
               "with --speaker FIELD --text FIELD.",
    "file_list": "This is only the list of your files. Choose the file named conversations.",
}


class Refused(Exception):
    """Files that are not read as a chat.

    Attributes:
        reason: Why (`REASONS` says it in words).
        shown: For ``encoding``, one text of the file by each encoding it may have.
    """

    def __init__(self, reason: Reason, shown: dict[str, str] | None = None) -> None:
        super().__init__(reason)
        self.reason: Reason = reason
        self.shown = shown or {}


@dataclass(slots=True)
class Left:
    """What was passed while files were read.

    Attributes:
        headers: First rows used as column names.
        lines: Lines that are no JSON, in files with one value a line.
        texts: Single texts over `WHOLE` characters.
        records: Records too large to hold without their long texts.
    """

    lines: int = 0
    texts: int = 0
    records: int = 0
    headers: int = 0


# The files ------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Part:
    """One file, or one member of a ZIP."""

    name: str
    size: int
    begin: Callable[[], IO[bytes]] = field(repr=False)
    no_header: bool = False

    def open(self) -> IO[bytes]:
        """The bytes from the beginning. A file may be gone since it was chosen."""
        with _reading():
            return self.begin()


class ChatParts:
    """The files a person chose, opened together.

    Attributes:
        parts: Those that begin as a JSON list, a JSON object or a table. A lone text that
            begins like a table and is none is here too: who reads it learns what is wrong.
        others: How many begin as something else.
    """

    def __init__(self, files: Sequence[Path | Part], *, no_header: bool = False) -> None:
        self.no_header = no_header
        self.csv = False
        self.wrapped = False
        self.parts: list[Part] = []
        self.others = 0
        self._broken: list[Part] = []
        self._opened: list[IO[bytes] | zipfile.ZipFile] = []
        beginnings: list[str] = []
        try:
            for file in files:
                self._add(_from_disk(file) if isinstance(file, Path) else file, beginnings)
        except BaseException:
            self.close()
            raise
        if not self.parts and self._broken:
            self.csv = True
            self.parts = self._broken[:1]
            self.others -= 1
        if not self.parts:
            self.close()
            raise Refused("web_page" if "<" in beginnings else
                          "not_json" if any(beginnings) else "empty")
        if sum(part.size for part in self.parts) > MAX_TEXT_BYTES:
            self.close()
            raise Refused("too_large")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 trace: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        for opened in self._opened:
            opened.close()

    def unwrap_table(self, values: Sequence[object]) -> bool:
        """Use a lone CSV table inside a flat JSON object when the object has no chat."""
        if self.csv or len(self.parts) != 1 or len(values) != 1 or self.parts[0].size > WHOLE:
            return False
        record = values[0]
        if not isinstance(record, dict):
            return False
        table: str | None = None
        for value in cast(dict[str, object], record).values():
            if isinstance(value, dict | list):
                return False
            if isinstance(value, str) and "\n" in value and _delimiter(value) and _is_table(
                    value, ended=True, no_header=self.no_header):
                if table is not None:
                    return False
                table = value
        if table is None:
            return False
        try:
            data = table.encode("utf-8-sig")
        except UnicodeEncodeError:
            return False
        self.parts[0] = replace(self.parts[0], size=len(data), begin=lambda: io.BytesIO(data),
                                no_header=self.no_header)
        self.csv = self.wrapped = True
        return True

    def _add(self, file: Part, beginnings: list[str]) -> None:
        with _reading():
            raw = file.open()
            if not zipfile.is_zipfile(raw):
                raw.close()
                self._begin(file, beginnings)
                return
            self._opened.append(raw)
            _check_directory(raw)
            opened = zipfile.ZipFile(raw)
            self._opened.append(opened)
            members = opened.infolist()
            if len(members) > MAX_MEMBERS:
                raise Refused("too_many")
            for member in members:
                if member.is_dir() or stat.S_ISLNK(member.external_attr >> 16):
                    continue
                self._begin(Part(member.filename, member.file_size,
                                 _member(opened, member)), beginnings)

    def _begin(self, part: Part, beginnings: list[str]) -> None:
        with part.open() as raw:
            head = raw.read(4096)
            text = _as_text(head)
            separated = text[:1] not in ("", "[", "{", "<") and "\x00" not in text \
                and _delimiter(text) is not None
            rest = raw.read(_CHUNK) if separated else b""
        beginnings.append(text[:1])
        if separated:
            part = replace(part, no_header=self.no_header)
        if text[:1] in ("[", "{") or separated and _is_table(
                _as_text(head + rest), ended=len(rest) < _CHUNK, no_header=self.no_header):
            self.csv |= separated
            self.parts.append(part)
            return
        self.others += 1
        if separated:
            self._broken.append(part)


def _from_disk(path: Path) -> Part:
    with _reading():
        if not path.is_file():
            raise Refused("unreadable")
        return Part(path.name, path.stat().st_size, lambda: path.open("rb"))


def _member(opened: zipfile.ZipFile, member: zipfile.ZipInfo) -> Callable[[], IO[bytes]]:
    return lambda: opened.open(member)


def _check_directory(raw: IO[bytes]) -> None:
    """Refuse a ZIP whose list of members is too long before it is read."""
    raw.seek(max(0, raw.seek(0, 2) - 65_557))
    end = raw.read()
    found = end.rfind(b"PK\x05\x06")
    if found >= 0 and int.from_bytes(end[found + 10:found + 12], "little") > MAX_MEMBERS:
        raise Refused("too_many")


class _reading:
    """A file that the computer or its ZIP does not give is `Refused` as unreadable."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 trace: TracebackType | None) -> None:
        # A member with a password is a RuntimeError, an unknown compression its subclass.
        if isinstance(error, OSError | zipfile.BadZipFile | zlib.error | EOFError
                      | RuntimeError) and not isinstance(error, RecursionError):
            raise Refused("unreadable") from None


def _as_text(head: bytes) -> str:
    """The beginning of a file. The marks of a table stand in it whatever the encoding of its
    letters is."""
    return head.decode(json.detect_encoding(head), errors="replace").lstrip()


def _delimiter(text: str) -> str | None:
    """The separator that gives the most fields in the first line, respecting quoted names."""
    header = text.partition("\n")[0].rstrip("\r")
    best, width = None, 1
    for separator in (",", ";", "\t"):
        try:
            names = next(csv.reader([header], delimiter=separator, strict=True))
        except (csv.Error, StopIteration):
            continue
        if len(names) > width:
            best, width = separator, len(names)
    return best


def _is_table(text: str, *, ended: bool, no_header: bool) -> bool:
    """Whether the beginning of a file, or all of it (``ended``), is a table: there is a row
    below the first one, and all have the same number of fields."""
    separator = _delimiter(text)
    lines = io.StringIO(text if ended else text[:text.rfind("\n") + 1], newline="\n")
    rows: list[list[str]] = []
    try:
        for row in csv.reader(lines, delimiter=separator or ",", strict=True):
            if row:
                rows.append(row)
            if len(rows) > _ROWS_AHEAD:
                break
    except csv.Error:
        if ended or lines.readline():  # else a quoted text ends behind the beginning
            return False
    if len(rows) < 2 or any(len(row) != len(rows[0]) for row in rows):
        return False
    try:
        _columns(rows, no_header)
    except Refused:
        return False
    return True


def _columns(rows: Sequence[Sequence[str]], no_header: bool) -> tuple[list[str], bool]:
    """The names of a table's columns, and whether its first row gives them.

    Where a column has only numbers or times below its first field, that field is one too when
    the first row is a message. In a table without such a column, the first row is a message
    when one of its fields, like the name of a speaker, stands again below in its column. The
    columns are then named by their place. A first row that comes again as a whole tells
    nothing: tables that were put together repeat their names."""
    first = [field.strip() for field in rows[0]]
    below = [row for row in ([field.strip() for field in row] for row in rows[1:])
             if row != first and len(row) == len(first)]
    columns = [[row[place] for row in below if row[place]] for place in range(len(first))]
    counted = [place for place, column in enumerate(columns)
               if column and all(field[0].isdigit() for field in column)]
    message = any(first[place][:1].isdigit() for place in counted) if counted else any(
        field and field in column for field, column in zip(first, columns, strict=True))
    if no_header or message:
        return [f"column{place}" for place in range(1, len(first) + 1)], False
    if not all(first) or len(set(first)) != len(first):
        raise Refused("csv")
    return first, True


# The values -----------------------------------------------------------------------------------
class Values:
    """The JSON values of one part. The place is always at the beginning of a value; the one
    who reads takes it (`whole`, `opened`, `held`) or passes it (`passed`) before the next."""

    def __init__(self, raw: IO[bytes], encoding: str | None = None,
                 left: Left | None = None, *, no_header: bool = False) -> None:
        self._no_header = no_header
        with _reading():
            head = raw.read(4)
        found = json.detect_encoding(head)
        self._raw = raw
        self._row: dict[str, str] | None = None
        self._row_size = 0
        self._decode = codecs.getincrementaldecoder(
            encoding if encoding and found == "utf-8" else found)("strict")
        self._buffer = ""
        self._at = 0
        self._ended = False
        self._lined = False
        self._level = 0
        self._values = 0
        self.left = left or Left()
        self._taken = 0
        self._take(head)

    def _take(self, data: bytes) -> None:
        try:
            text = self._decode.decode(data)
        except UnicodeError as error:  # some encodings say no more than that they do not fit
            raise Refused("encoding", _as_shown(error) if isinstance(
                error, UnicodeDecodeError) else None) from None
        self._buffer = self._buffer[self._at:] + text
        self._at = 0
        self._taken += len(text)

    def _more(self, size: int = _CHUNK) -> bool:
        if self._ended:
            return False
        with _reading():
            data = self._raw.read(size)
        # The bytes of half a character at the end of the file are dropped: it was cut there.
        self._ended = not data
        self._take(data)
        return bool(data)

    @property
    def place(self) -> int:
        """How many characters of the file come before the place."""
        return self._taken - len(self._buffer) + self._at

    def mark(self) -> str:
        """The first character of what comes next, "" at the end of the file."""
        while True:
            space = _SPACE.match(self._buffer, self._at)
            assert space is not None
            self._at = space.end()
            if self._at < len(self._buffer):
                return self._buffer[self._at]
            if not self._more():
                return ""

    def _broken(self) -> Refused:
        return Refused("cut" if self._ended and self._at >= len(self._buffer) else "not_json")

    def whole(self) -> tuple[object] | None:
        """The value at the place, or None when it is too large to be held at once."""
        if self._row is not None:
            return (self._row,)
        self.mark()
        while True:
            text, at = self._buffer, self._at
            # An error counts the lines of all the text that it is given.
            line = text.find("\n", at) if self._lined and not self._level else -1
            if line >= 0:
                text, at = text[at:line], 0
            size = len(text) - at
            if size:
                try:
                    value, end = _DECODER.raw_decode(text, at)
                except RecursionError:
                    raise Refused("too_deep") from None
                except json.JSONDecodeError as error:
                    # Only at the end of what was read can more of the file cure the value.
                    if line >= 0 or not error.msg.startswith("Unterminated string") \
                            and error.pos < len(text) - 16:
                        raise Refused("not_json") from None
                except ValueError:  # a number of thousands of digits
                    raise Refused("not_json") from None
                else:
                    if line >= 0 or end < len(text) or self._ended:
                        self._at += end - at
                        return (value,)
            if self._ended:
                raise Refused("cut")
            if size >= WHOLE or size > MEMBERS and sum(
                    self._buffer.count(mark, self._at) for mark in "[{,") > MEMBERS:
                return None
            self._more(max(_CHUNK, min(size, WHOLE)))

    def opened(self) -> Iterator[str | int]:
        """The names or numbers of the members of the object or list at the place, each while
        the place is at its value."""
        mark = self.mark()
        if mark not in ("[", "{"):
            raise self._broken()
        self._level += 1
        if self._level > MAX_LEVELS:
            raise Refused("too_deep")
        self._at += 1
        number = 0
        while (seen := self.mark()) != ("]" if mark == "[" else "}"):
            if number:
                if seen != ",":
                    raise self._broken()
                self._at += 1
                self.mark()
            name: str | int = number
            if mark == "{":
                key = self.whole()
                if key is None or not isinstance(key[0], str) or self.mark() != ":":
                    raise self._broken()
                name = key[0]
                self._at += 1
                self.mark()
            yield name
            number += 1
        self._at += 1
        self._level -= 1

    def passed(self) -> None:
        """Go past the value at the place."""
        if self.whole() is not None:
            return
        if self.mark() == '"':
            self._pass_text()
            return
        for _ in self.opened():
            self.passed()

    def held(self) -> tuple[object] | None:
        """The value at the place without its texts over `WHOLE`; None when it is still too
        large. Both are counted."""
        room = [WHOLE]
        value = self._held(room)
        if room[0] >= 0:
            return (value,)
        self.left.records += 1
        return None

    def _held(self, room: list[int]) -> object:
        if room[0] < 0:
            self.passed()
            return None
        self.mark()
        before = self.place
        found = self.whole()
        if found is not None:
            room[0] -= self.place - before
            return found[0]
        if self.mark() == '"':
            self.left.texts += 1
            self._pass_text()
            return None
        if self.mark() == "[":
            return [self._held(room) for _ in self.opened()]
        return {name: self._held(room) for name in self.opened()}

    def _pass_text(self) -> None:
        self._at += 1
        while True:
            inside = _IN_TEXT.match(self._buffer, self._at)
            assert inside is not None
            self._at = inside.end()
            if self._buffer[self._at:self._at + 1] == '"':
                self._at += 1
                return
            if not self._more():
                raise Refused("cut")

    def _csv_lines(self) -> Iterator[str]:
        """Physical lines, including line ends within a quoted field."""
        while True:
            end = self._buffer.find("\n", self._at)
            if end < 0:
                if len(self._buffer) - self._at <= WHOLE and self._more():
                    continue
                if self._at == len(self._buffer):
                    return
                end = len(self._buffer) - 1
            line = self._buffer[self._at:end + 1]
            self._row_size += len(line)
            if self._row_size > WHOLE:
                raise Refused("long_row")
            self._at = end + 1
            yield line

    def _rows_of_table(self, separator: str) -> Iterator[list[str]]:
        try:
            for row in csv.reader(self._csv_lines(), delimiter=separator, strict=True):
                self._row_size = 0
                if row:
                    yield row
        except csv.Error:
            raise Refused("csv") from None

    def _table[T](self, read: Callable[[Values], Iterable[T]], separator: str) -> Iterator[T]:
        rows = self._rows_of_table(separator)
        ahead: list[list[str]] = []
        size = 0
        for row in rows:
            ahead.append(row)
            size += sum(map(len, row))
            if len(ahead) > _ROWS_AHEAD or size > _CHUNK:
                break
        fields, named = _columns(ahead, self._no_header)
        self.left.headers += named
        for row in chain(ahead[int(named):], rows):
            if len(row) != len(fields):
                raise Refused("csv")
            self._row = dict(zip(fields, row, strict=True))
            yield from read(self)
            self._row = None

    def each[T](self, read: Callable[[Values], Iterable[T]]) -> Iterator[T]:
        """What ``read`` gives for each value of the file; it takes the value at the place."""
        if self.mark() == "":
            raise Refused("empty")
        if self.mark() not in ("[", "{"):
            separator = _delimiter(self._lines(1)[0])
            if separator is None:
                raise Refused("not_json")
            yield from self._table(read, separator)
            return
        first = self._lines(2)
        self._lined = len(first) == 2 and all(map(_is_value, first))
        while self.mark():
            try:
                yield from read(self)
            except Refused as refusal:
                if refusal.reason not in ("not_json", "cut") or not self._next_line():
                    raise
                self.left.lines += 1
                self._level = 0
            else:
                self._values += 1

    def _next_line(self) -> bool:
        """After a value that is no JSON: go to the next line when the file has one value a
        line. It has when its first two lines are a value each, or most of the next ones are;
        and after the last line, when values came before it."""
        while (end := self._buffer.find("\n", self._at)) < 0 and self._more():
            self._at = max(self._at, len(self._buffer) - _CHUNK)
        self._at = len(self._buffer) if end < 0 else end + 1
        if not self._lined:
            lines = self._lines(_LINES_AHEAD)
            self._lined = 2 * sum(map(_is_value, lines)) > len(lines) if lines \
                else self._values > 0
        return self._lined

    def _lines(self, count: int) -> list[str]:
        """The next lines with something in them, as far as `WHOLE` characters show them."""
        while len(self._buffer) - self._at < WHOLE and self._buffer.count(
                "\n", self._at) < 2 * count and self._more(max(_CHUNK, len(self._buffer))):
            pass
        return [line for line in self._buffer[self._at:].split("\n", 2 * count)
                if line.strip()][:count]


def _is_value(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict | list)
    except (ValueError, RecursionError):
        return False


# Letters --------------------------------------------------------------------------------------
def _as_shown(error: UnicodeDecodeError) -> dict[str, str]:
    """The text around the byte that is no UTF-8, as each encoding that can read it shows it:
    the computer's own first, at most three that differ. It is whole, so that a label stays
    before what it names."""
    data = error.object
    start = data.rfind(b'"', max(0, error.start - _TEXT_SHOWN), error.start) + 1
    end = data.find(b'"', error.start, error.start + _TEXT_SHOWN)
    if end < 0:
        end = data.find(b"\n", error.start, error.start + _TEXT_SHOWN)
    if end < 0:
        end = min(len(data), error.start + _TEXT_SHOWN)
    said = data[start or error.start:end]
    shown: dict[str, str] = {}
    for name in (locale.getencoding(), *_ENCODINGS):
        try:
            text = said.decode(name)
        except (UnicodeDecodeError, LookupError):
            continue
        if name.lower().replace("_", "-") not in ("utf-8", "utf8") \
                and text not in shown.values() and len(shown) < 3:
            shown[name] = text
    return shown


def known_encoding(name: str) -> bool:
    """Whether ``name`` is an encoding of texts."""
    try:
        return bool("a".encode(name))
    except (LookupError, UnicodeError):
        return False


def mended(text: str) -> str | None:
    """The text whose UTF-8 was written as if it were Latin-1 (``JosÃ©``); None when this one
    was not. One text proves little: all texts of a file with such letters must be so."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return None
