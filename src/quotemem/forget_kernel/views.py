"""The kernel's fixed views: language-neutral functions from a text to a derived text.

Each view keeps an offset map: character ``i`` of a view's text came from the raw characters
``[starts[i], ends[i])``. A view can only add matches; its own mistake is a false hit, never a
missed one that the raw text would have shown. U+0000 is a barrier: readers put it where bytes
are withheld, every view keeps it, and no needle holds it, so no match spans it.

The views, in order (at most eight):

- ``raw``: the text.
- ``fold``: NFKC per character cluster, default lowercase, format characters removed,
  White_Space runs as one space.
- ``skeleton``: ``fold``, then the Unicode confusables skeleton (Unicode Technical Standard 39),
  then letters and numbers only.
- ``decoded``: percent escapes (``+`` as a space), character references and JSON escapes
  (twice), then ``fold``.
- ``b64``: runs of the base64 or base64url alphabet of at least 8 characters, decoded from each
  of the four start offsets; every valid UTF-8 stretch of at least 6 characters, then ``fold``.
- ``digits``: runs of decimal digits joined across one space, dash, dot or slash.
- ``hanfold``: ``fold`` with Han characters mapped to their simplified variants.
- ``numeric``: amounts and dates as canonical values (Han positional numerals, CLDR month
  names and date marks).

The tables come from Unicode, CLDR and WHATWG files (``data/``; their generator records the
versions). A golden corpus records the views' text and offsets.
"""

from __future__ import annotations

import binascii
import json
import threading
import unicodedata
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum, auto
from functools import cache
from importlib import resources
from typing import Any, Final, cast

from quotemem.core import privacy_epoch


class View(StrEnum):
    """The views, in order."""

    RAW = auto()
    FOLD = auto()
    SKELETON = auto()
    DECODED = auto()
    B64 = auto()
    DIGITS = auto()
    HANFOLD = auto()
    NUMERIC = auto()


ViewName = View
VIEWS: Final[tuple[View, ...]] = (
    View.RAW, View.FOLD, View.SKELETON, View.DECODED, View.B64, View.DIGITS, View.HANFOLD,
    View.NUMERIC,
)
"""The view registry: at most eight."""
VIEW_NAMES: Final = VIEWS
BARRIER: Final = "\x00"
"""Kept by every view; readers put it where bytes are withheld."""
SEPARATOR: Final = "\x00"
"""Between the pieces of a view that yields separate pieces (``b64``, ``digits``,
``numeric``)."""
MIN_B64_RUN: Final = 8
MIN_B64_TEXT: Final = 6
JSON_ROUNDS: Final = 2
DIGIT_JOINERS: Final = frozenset(" -./")
"""Characters that join two digit runs into one value, one at a time."""
_B64_ALPHABET: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_B64_VALUE: Final = {char: value for value, char in enumerate(_B64_ALPHABET)} | {"-": 62, "_": 63}
_B64: Final = frozenset(_B64_VALUE) | {"="}
_HEX: Final = frozenset("0123456789abcdefABCDEF")
_ASCII_DIGITS: Final = "0123456789"
_COMMA: Final = ","
_JSON_SIMPLE: Final = dict(zip("ntrbf/\"\\", "\n\t\r\b\f/\"\\", strict=True))
_JSON_UNICODE: Final = "u"
_UTF8: Final = "utf-8"
_REPLACE: Final = "replace"
_CODEC_ASCII: Final = "ascii"
_NFKC: Final = "NFKC"
_NFD: Final = "NFD"
_REPLACEMENT: Final = chr(0xFFFD)
_UCD: Final = "ucd"
_UNIHAN: Final = "unihan"
_CONFUSABLES: Final = "confusables"
_CLDR: Final = "cldr"
_ENTITIES: Final = "entities"
_CF: Final = "cf"
_MARK_KEY: Final = "mark"
_WHITE: Final = "white_space"
_LETTER_NUMBER: Final = "letter_number"
_DECIMAL: Final = "decimal"
_NUMERIC: Final = "numeric"
_SIMPLIFIED: Final = "simplified"
_PROTOTYPE: Final = "prototype"
_NAMED_KEY: Final = "named"
_MONTHS_KEY: Final = "months"
_MARKS_KEY: Final = "marks"
_ORDINALS_KEY: Final = "ordinals"
_COMPACT_KEY: Final = "compact"
_POINT: Final = "."
_MAX_REFERENCE: Final = 40


@dataclass(frozen=True, slots=True)
class ViewText:
    """One view of a text with its offset map back to the raw characters."""

    name: ViewName
    text: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def raw_span(self, start: int, end: int) -> tuple[int, int]:
        """The raw characters view characters ``[start, end)`` came from."""
        return self.starts[start], self.ends[end - 1]


class _Built:
    """A view under construction: text pieces with their raw spans."""

    __slots__ = ("chars", "starts", "ends")

    def __init__(self) -> None:
        self.chars: list[str] = []
        self.starts: list[int] = []
        self.ends: list[int] = []

    def add(self, text: str, start: int, end: int) -> None:
        for char in text:
            self.chars.append(char)
            self.starts.append(start)
            self.ends.append(end)

    def view(self, name: ViewName) -> ViewText:
        return ViewText(name, "".join(self.chars), tuple(self.starts), tuple(self.ends))


# --- tables ------------------------------------------------------------------------------


@cache
def _table(stem: str) -> dict[str, Any]:
    text = resources.files("quotemem.forget_kernel").joinpath("data", f"{stem}.json")
    return cast("dict[str, Any]", json.loads(text.read_text(encoding="utf-8")))


@cache
def _ranges(stem: str, key: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    spans = cast("list[list[int]]", _table(stem)[key])
    return tuple(span[0] for span in spans), tuple(span[1] for span in spans)


@privacy_epoch.memo(maxsize=65_536)
def _in(char: str, key: str) -> bool:
    lows, highs = _ranges(_UCD, key)
    code = ord(char)
    index = bisect_right(lows, code) - 1
    return index >= 0 and code <= highs[index]


def is_mark(char: str) -> bool:
    """Whether the character is a Unicode combining mark."""
    return _in(char, _MARK_KEY)


def is_cased_letter(char: str) -> bool:
    """Whether a character belongs to a script that distinguishes case."""
    return char.lower() != char.upper()


def is_letter_number(char: str) -> bool:
    """Whether ``char`` is a letter or a number (a Unicode letter or number category)."""
    return _in(char, _LETTER_NUMBER)


@cache
def _digit_values() -> dict[str, int]:
    values = {char: int(value) for char, value in _table(_UCD)[_DECIMAL].items()}
    for char, value in _table(_UNIHAN)[_NUMERIC].items():
        if 0 <= value <= 9:
            values.setdefault(char, value)
    return values


def digit_value(char: str) -> int | None:
    """The digit ``char`` writes, from the decimal digits and the Han numerals 0-9."""
    return _digit_values().get(char)


# --- raw and fold --------------------------------------------------------------------------


def raw(text: str) -> ViewText:
    """The text itself."""
    count = len(text)
    return ViewText(View.RAW, text, tuple(range(count)), tuple(range(1, count + 1)))


def _clusters(text: str) -> Iterator[tuple[int, int]]:
    """A character with the marks that follow it."""
    index = 0
    count = len(text)
    while index < count:
        end = index + 1
        while end < count and text[end] != BARRIER and is_mark(text[end]):
            end += 1
        yield index, end
        index = end


@privacy_epoch.memo(maxsize=16_384)
def _fold_piece(piece: str) -> tuple[str, ...]:
    """The folded characters of one cluster; ``" "`` stands for a White_Space character."""
    folded: list[str] = []
    for char in unicodedata.normalize(_NFKC, piece):
        if _in(char, _CF):
            continue
        folded.append(" " if _in(char, _WHITE) else char.lower())
    return tuple(folded)


def _fold_into(built: _Built, text: str, starts: Sequence[int], ends: Sequence[int]) -> None:
    spaced = False
    for low, high in _clusters(text):
        start, end = starts[low], ends[high - 1]
        for item in _fold_piece(text[low:high]):
            if item == " ":
                if spaced:
                    built.ends[-1] = end
                else:
                    built.add(" ", start, end)
                    spaced = True
                continue
            spaced = False
            built.add(item, start, end)


_ASCII_SPACE: Final = str.maketrans("\t\n\v\f\r", "     ")
"""The ASCII White_Space characters, as a space."""


def _fold_ascii(text: str) -> ViewText:
    """`fold_mapped` of an ASCII text: the same output, without the per-character loop."""
    lowered = text.lower().translate(_ASCII_SPACE)
    count = len(lowered)
    if "  " not in lowered:
        return ViewText(View.FOLD, lowered, tuple(range(count)), tuple(range(1, count + 1)))
    pieces: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    index = 0
    while index < count:
        run = lowered.find("  ", index)
        stop = count if run < 0 else run
        pieces.append(lowered[index:stop])
        starts.extend(range(index, stop))
        ends.extend(range(index + 1, stop + 1))
        if stop == count:
            break
        end = stop
        while end < count and lowered[end] == " ":
            end += 1
        pieces.append(" ")
        starts.append(stop)
        ends.append(end)
        index = end
    return ViewText(View.FOLD, "".join(pieces), tuple(starts), tuple(ends))


def fold_mapped(text: str) -> ViewText:
    """The ``fold`` view of ``text``."""
    if text.isascii():
        return _fold_ascii(text)
    built = _Built()
    _fold_into(built, text, range(len(text)), range(1, len(text) + 1))
    return built.view(View.FOLD)


def fold(text: str) -> str:
    """NFKC, default lowercase, format characters removed, White_Space runs as one space."""
    return fold_mapped(text).text


def _refold(name: ViewName, source: ViewText) -> ViewText:
    if source.text.isascii():
        fast = _fold_ascii(source.text)
        return ViewText(name, fast.text, tuple(source.starts[start] for start in fast.starts),
                        tuple(source.ends[end - 1] for end in fast.ends))
    built = _Built()
    _fold_into(built, source.text, source.starts, source.ends)
    return built.view(name)


# --- skeleton and hanfold -----------------------------------------------------------------


@privacy_epoch.memo(maxsize=16_384)
def _prototype(char: str) -> str:
    mapping = cast("dict[str, str]", _table(_CONFUSABLES)[_PROTOTYPE])
    mapped = "".join(mapping.get(part, part) for part in unicodedata.normalize(_NFD, char))
    return "".join(part for part in unicodedata.normalize(_NFD, mapped)
                   if is_letter_number(part))


def _skeleton_of(folded: ViewText) -> ViewText:
    built = _Built()
    for index, char in enumerate(folded.text):
        start, end = folded.starts[index], folded.ends[index]
        built.add(BARRIER if char == BARRIER else _prototype(char), start, end)
    return built.view(View.SKELETON)


def skeleton_text(text: str) -> str:
    """The ``skeleton`` view's text of ``text``."""
    return _skeleton_of(fold_mapped(text)).text


def _hanfold_of(folded: ViewText) -> ViewText:
    simplified = cast("dict[str, str]", _table(_UNIHAN)[_SIMPLIFIED])
    text = "".join(simplified.get(char, char) for char in folded.text)
    return ViewText(View.HANFOLD, text, folded.starts, folded.ends)


def hanfold_text(text: str) -> str:
    """The ``hanfold`` view's text of ``text``."""
    return _hanfold_of(fold_mapped(text)).text


# --- decoded -----------------------------------------------------------------------------


def _compose(step: _Built, source: ViewText) -> ViewText:
    """Map a step's spans (over ``source``'s characters) back to raw characters."""
    starts = tuple(source.starts[start] for start in step.starts)
    ends = tuple(source.ends[end - 1] for end in step.ends)
    return ViewText(source.name, "".join(step.chars), starts, ends)


def _percent(source: ViewText) -> ViewText:
    text = source.text
    step = _Built()
    index = 0
    count = len(text)
    while index < count:
        char = text[index]
        if char == "+":
            step.add(" ", index, index + 1)
            index += 1
            continue
        end = index
        data = bytearray()
        while (end + 2 < count and text[end] == "%" and text[end + 1] in _HEX
               and text[end + 2] in _HEX):
            data.append(int(text[end + 1:end + 3], 16))
            end += 3
        if not data:
            step.add(char, index, index + 1)
            index += 1
            continue
        try:
            step.add(data.decode(_UTF8), index, end)
        except UnicodeDecodeError:
            for position in range(index, end):
                step.add(text[position], position, position + 1)
        index = end
    return _compose(step, source)


def _scalar(code: int) -> str | None:
    if code <= 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return None
    return chr(code)


def _reference(text: str, index: int) -> tuple[str, int] | None:
    """The character reference at ``text[index] == '&'``: its text and its end."""
    close = text.find(";", index + 1, index + _MAX_REFERENCE)
    if close < 0:
        return None
    body = text[index + 1:close]
    if body.startswith(("#x", "#X")):
        digits = body[2:]
        if not 1 <= len(digits) <= 6 or any(char not in _HEX for char in digits):
            return None
        value = _scalar(int(digits, 16))
    elif body.startswith("#"):
        digits = body[1:]
        if not 1 <= len(digits) <= 7 or any(char not in _ASCII_DIGITS for char in digits):
            return None
        value = _scalar(int(digits))
    else:
        value = cast("dict[str, str]", _table(_ENTITIES)[_NAMED_KEY]).get(body)
    return None if value is None else (value, close + 1)


def _entities(source: ViewText) -> ViewText:
    text = source.text
    step = _Built()
    index = 0
    while index < len(text):
        found = _reference(text, index) if text[index] == "&" else None
        if found is None:
            step.add(text[index], index, index + 1)
            index += 1
        else:
            step.add(found[0], index, found[1])
            index = found[1]
    return _compose(step, source)


def _hex4(text: str, index: int) -> int | None:
    digits = text[index:index + 4]
    if len(digits) == 4 and all(char in _HEX for char in digits):
        return int(digits, 16)
    return None


def _json_escape(text: str, index: int) -> tuple[str, int] | None:
    """The JSON escape at ``text[index] == '\\'``: its text and its end."""
    if index + 1 >= len(text):
        return None
    letter = text[index + 1]
    if letter in _JSON_SIMPLE:
        return _JSON_SIMPLE[letter], index + 2
    if letter != _JSON_UNICODE:
        return None
    high = _hex4(text, index + 2)
    if high is None:
        return None
    if 0xD800 <= high <= 0xDBFF and text[index + 6:index + 8] == "\\u":
        low = _hex4(text, index + 8)
        if low is not None and 0xDC00 <= low <= 0xDFFF:
            return chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00)), index + 12
    value = _scalar(high) if high else None
    return None if value is None else (value, index + 6)


def _json(source: ViewText) -> ViewText:
    text = source.text
    step = _Built()
    index = 0
    while index < len(text):
        found = _json_escape(text, index) if text[index] == "\\" else None
        if found is None:
            step.add(text[index], index, index + 1)
            index += 1
        else:
            step.add(found[0], index, found[1])
            index = found[1]
    return _compose(step, source)


def decoded(text: str) -> ViewText:
    """The ``decoded`` view of ``text``. A step whose escape character is absent changes
    nothing, so it is skipped."""
    current = raw(text)
    if "%" in text or "+" in text:
        current = _percent(current)
    if "&" in current.text:
        current = _entities(current)
    for _ in range(JSON_ROUNDS):
        if "\\" not in current.text:
            break
        current = _json(current)
    return _refold(View.DECODED, current)


# --- b64 ---------------------------------------------------------------------------------


_B64_MASK: Final = bytes(byte if chr(byte) in _B64 else 0x20 for byte in range(256))
"""Each byte of the alphabet kept, every other byte a space."""
_URL_ALPHABET: Final = str.maketrans("-_", "+/")


def _b64_runs(text: str) -> Iterator[tuple[int, int]]:
    """The runs of the alphabet of at least `MIN_B64_RUN` characters (one ASCII byte per
    character, so byte offsets are character offsets)."""
    mask = text.encode(_CODEC_ASCII, errors=_REPLACE).translate(_B64_MASK)
    position = 0
    for piece in mask.split():
        start = mask.find(piece, position)
        position = start + len(piece)
        if len(piece) >= MIN_B64_RUN:
            yield start, position


def _b64_decode(run: str) -> bytes:
    """The bytes of a run up to its first ``=``, either alphabet; leftover bits dropped."""
    body = run.split("=", 1)[0].translate(_URL_ALPHABET)
    if len(body) % 4 == 1:
        body = body[:-1]
    return binascii.a2b_base64(body + "=" * (-len(body) % 4))


def b64(text: str) -> ViewText:
    """The ``b64`` view of ``text``."""
    built = _Built()
    for start, end in _b64_runs(text):
        for offset in range(4):
            if end - start - offset < MIN_B64_RUN:
                break
            data = _b64_decode(text[start + offset:end])
            for piece in data.decode(_UTF8, errors=_REPLACE).split(_REPLACEMENT):
                if len(piece) < MIN_B64_TEXT:
                    continue
                folded = fold(piece)
                if built.chars:
                    built.add(SEPARATOR, start + offset, end)
                built.add(folded, start + offset, end)
    return built.view(View.B64)


# --- digits ------------------------------------------------------------------------------


def _digits_of(folded: ViewText) -> ViewText:
    text = folded.text
    built = _Built()
    index = 0
    count = len(text)
    while index < count:
        if digit_value(text[index]) is None:
            index += 1
            continue
        if built.chars:
            built.add(SEPARATOR, folded.starts[index], folded.starts[index])
        while index < count:
            value = digit_value(text[index])
            if value is not None:
                built.add(str(value), folded.starts[index], folded.ends[index])
                index += 1
                continue
            if (text[index] in DIGIT_JOINERS and index + 1 < count
                    and digit_value(text[index + 1]) is not None):
                index += 1
                continue
            break
    return built.view(View.DIGITS)


def digits_text(text: str) -> str:
    """The ``digits`` view's text of ``text``: joined runs separated by U+0000."""
    return _digits_of(fold_mapped(text)).text


# --- numeric -----------------------------------------------------------------------------

class _Tok(Enum):
    NUM = auto()
    HAN = auto()
    MONTH = auto()
    ORDINAL = auto()
    MARK_YEAR = auto()
    MARK_MONTH = auto()
    MARK_DAY = auto()
    GLUE = auto()
    SEP = auto()
    BREAK = auto()
    END = auto()


_NUMBERS: Final = frozenset({_Tok.NUM, _Tok.HAN})


class _Part(Enum):
    YEAR = auto()
    MONTH = auto()
    DAY = auto()

_MARK_TOKENS: Final = (_Tok.MARK_YEAR, _Tok.MARK_MONTH, _Tok.MARK_DAY)
_ISO_SHAPE: Final = [_Tok.NUM, _Tok.SEP, _Tok.NUM, _Tok.SEP, _Tok.NUM]
_Token = tuple[_Tok, int, int, int]
"""(kind, value, first view index, end view index); kinds: num, han, month, ordinal (a day's
ordinal word), mark-<field>, glue (a letter right after a number), sep (one joiner), break."""
_ORDINAL_GAP: Final = 5
"""How far a month may follow a day's ordinal word, in tokens: one short word between ("the
fourth of March")."""


@cache
def _months() -> tuple[tuple[str, int], ...]:
    months = cast("list[list[str]]", _table(_CLDR)[_MONTHS_KEY])
    named = {(fold(name), number + 1) for number, names in enumerate(months) for name in names}
    return tuple(sorted(named, key=lambda pair: (-len(pair[0]), pair[0])))


@cache
def _month_index() -> dict[str, tuple[tuple[str, int], ...]]:
    """`_months` by first character, in the same order."""
    index: dict[str, list[tuple[str, int]]] = {}
    for name, number in _months():
        index.setdefault(name[0], []).append((name, number))
    return {char: tuple(names) for char, names in index.items()}


@cache
def _ordinal_index() -> dict[str, tuple[tuple[str, int], ...]]:
    """The CLDR ordinal words of the days 1 to 31, folded, by first character, longest first."""
    days = cast("list[list[str]]", _table(_CLDR)[_ORDINALS_KEY])
    named = sorted({(fold(word), day + 1) for day, words in enumerate(days) for word in words},
                   key=lambda pair: (-len(pair[0]), pair[0]))
    index: dict[str, list[tuple[str, int]]] = {}
    for word, day in named:
        index.setdefault(word[0], []).append((word, day))
    return {char: tuple(words) for char, words in index.items()}


@cache
def _compact() -> dict[str, int]:
    """The CLDR short compact decimal suffixes, folded, with the multiplier each stands for."""
    return {fold(suffix): int(multiplier) for suffix, multiplier in cast(
        "list[list[Any]]", _table(_CLDR)[_COMPACT_KEY])}


def _word_at(text: str, index: int, words: tuple[tuple[str, int], ...]) -> tuple[str, int] | None:
    """The first of ``words`` written at ``index`` as a whole word: no letter touches an ASCII
    end of it."""
    return next(((word, value) for word, value in words
                 if text.startswith(word, index)
                 and not (word[0].isascii() and _letter_at(text, index - 1))
                 and not (word[-1].isascii() and _letter_at(text, index + len(word)))), None)


@cache
def _marks() -> dict[str, _Tok]:
    marks = cast("list[list[str]]", _table(_CLDR)[_MARKS_KEY])
    return {fold(literal): token for token, literals in zip(_MARK_TOKENS, marks, strict=True)
            for literal in literals}


def _numeral_value(char: str) -> int | None:
    """The value of a numeral other than an ASCII digit: Han numerals and other digits."""
    if char in _ASCII_DIGITS:
        return None
    value = cast("dict[str, int]", _table(_UNIHAN)[_NUMERIC]).get(char)
    return digit_value(char) if value is None else value


def _han_value(text: str) -> int:
    """A run of numerals read positionally (3500 written in Han numerals)."""
    total = section = number = 0
    for char in text:
        value = _numeral_value(char) or 0
        if value < 10:
            number = number * 10 + value
        elif value < 10_000:
            section += (number or 1) * value
            number = 0
        else:
            # A large unit alone counts one of it (the Han ten-thousand after "2.5" is
            # ten thousand).
            total = ((total + section + number) or 1) * value
            section = number = 0
    return total + section + number


def _letter_at(text: str, index: int) -> bool:
    return 0 <= index < len(text) and is_letter_number(text[index]) and (
        digit_value(text[index]) is None)


def _tokens(text: str) -> list[_Token]:
    marks = _marks()
    tokens: list[_Token] = []
    index = 0
    count = len(text)
    while index < count:
        char = text[index]
        month = _word_at(text, index, _month_index().get(char, ()))
        if month is not None:
            tokens.append((_Tok.MONTH, month[1], index, index + len(month[0])))
            index += len(month[0])
            continue
        ordinal = _word_at(text, index, _ordinal_index().get(char, ()))
        if ordinal is not None:
            tokens.append((_Tok.ORDINAL, ordinal[1], index, index + len(ordinal[0])))
            index += len(ordinal[0])
            continue
        if char in _ASCII_DIGITS:
            end = index
            while end < count and text[end] in _ASCII_DIGITS:
                end += 1
            tokens.append((_Tok.NUM, int(text[index:end]), index, end))
            index = end
            continue
        if _numeral_value(char) is not None:
            end = index
            while end < count and _numeral_value(text[end]) is not None:
                end += 1
            tokens.append((_Tok.HAN, _han_value(text[index:end]), index, end))
            index = end
            continue
        if char in marks:
            tokens.append((marks[char], 0, index, index + 1))
            index += 1
            continue
        if tokens and tokens[-1][3] == index and tokens[-1][0] in _NUMBERS and (
                _letter_at(text, index)):
            end = index
            while _letter_at(text, end):
                end += 1
            tokens.append((_Tok.GLUE, 0, index, end))
            index = end
            continue
        kind = _Tok.SEP if char in DIGIT_JOINERS or char == _COMMA else _Tok.BREAK
        tokens.append((kind, 0, index, index + 1))
        index += 1
    return tokens


def _number(token: _Token) -> bool:
    return token[0] in _NUMBERS


class _Values:
    """Canonical values found in a token list, each with its view span."""

    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.found: list[tuple[str, int, int]] = []
        self.used: set[int] = set()

    def kind(self, index: int) -> _Tok:
        return self.tokens[index][0] if index < len(self.tokens) else _Tok.END

    def number(self, index: int) -> bool:
        return self.kind(index) in _NUMBERS

    def skip(self, index: int, *kinds: _Tok) -> int:
        while self.kind(index) in kinds:
            index += 1
        return index

    def emit(self, value: str, first: int, last: int) -> None:
        self.found.append((value, self.tokens[first][2], self.tokens[last][3]))
        self.used.update(range(first, last + 1))


def _date_marked(values: _Values, index: int) -> int | None:
    """``y<mark>M<mark>d<mark>`` and its right-hand parts, as in a Chinese long date."""
    tokens = values.tokens
    parts: dict[_Part, int] = {}
    cursor = index
    if values.number(cursor) and values.kind(cursor + 1) == _Tok.MARK_YEAR:
        parts[_Part.YEAR] = tokens[cursor][1]
        cursor += 2
    if values.kind(cursor) == _Tok.MONTH:
        parts[_Part.MONTH] = tokens[cursor][1]
        last = cursor
        cursor += 1
        if values.kind(cursor) == _Tok.MARK_MONTH:
            last = cursor
            cursor += 1
    elif values.number(cursor) and values.kind(cursor + 1) == _Tok.MARK_MONTH:
        parts[_Part.MONTH] = tokens[cursor][1]
        last = cursor + 1
        cursor += 2
    else:
        return None
    if values.number(cursor) and values.kind(cursor + 1) == _Tok.MARK_DAY:
        parts[_Part.DAY] = tokens[cursor][1]
        last = cursor + 1
    if len(parts) < 2:
        return None
    _emit_date(values, parts, index, last)
    return last + 1


def _emit_date(values: _Values, parts: dict[_Part, int], first: int, last: int) -> None:
    month, day, year = parts.get(_Part.MONTH), parts.get(_Part.DAY), parts.get(_Part.YEAR)
    if month is None or not 1 <= month <= 12 or (day is not None and not 1 <= day <= 31):
        return
    if year is not None and day is not None:
        values.emit(f"{year:04d}-{month:02d}-{day:02d}", first, last)
    elif year is not None:
        values.emit(f"{year:04d}-{month:02d}", first, last)
    if day is not None:
        values.emit(f"{month:02d}-{day:02d}", first, last)


def _date_named(values: _Values, index: int) -> int | None:
    """``d MMMM [y]`` and ``MMMM d[, y]`` with a CLDR month name; the day in digits or as a
    CLDR ordinal word ("the fourth of March 2016")."""
    tokens = values.tokens
    ordinal = values.kind(index) == _Tok.ORDINAL
    if (values.kind(index) == _Tok.NUM or ordinal) and tokens[index][1] <= 31:
        month_at = values.skip(values.skip(index + 1, _Tok.GLUE), _Tok.SEP, _Tok.BREAK)
        if values.kind(month_at) != _Tok.MONTH or month_at - index > (
                _ORDINAL_GAP if ordinal else 3):
            return None
        parts = {_Part.DAY: tokens[index][1], _Part.MONTH: tokens[month_at][1]}
        last = month_at
        year_at = values.skip(month_at + 1, _Tok.SEP, _Tok.BREAK)
        if values.kind(year_at) == _Tok.NUM and year_at - month_at <= 2 and (
                1000 <= tokens[year_at][1] <= 9999):
            parts[_Part.YEAR] = tokens[year_at][1]
            last = year_at
        _emit_date(values, parts, index, last)
        return last + 1
    if values.kind(index) == _Tok.MONTH:
        day_at = values.skip(index + 1, _Tok.SEP, _Tok.BREAK)
        if values.kind(day_at) not in (_Tok.NUM, _Tok.ORDINAL) or day_at - index > 2 or (
                tokens[day_at][1] > 31):
            return None
        parts = {_Part.MONTH: tokens[index][1], _Part.DAY: tokens[day_at][1]}
        last = values.skip(day_at + 1, _Tok.GLUE) - 1
        year_at = values.skip(last + 1, _Tok.SEP, _Tok.BREAK)
        if values.kind(year_at) == _Tok.NUM and year_at - last <= 3 and (
                1000 <= tokens[year_at][1] <= 9999):
            parts[_Part.YEAR] = tokens[year_at][1]
            last = year_at
        _emit_date(values, parts, index, last)
        return last + 1
    return None


def _date_iso(values: _Values, index: int) -> int | None:
    """``yyyy-mm-dd`` with one dash, dot or slash between the parts."""
    tokens = values.tokens
    if not (values.kind(index) == _Tok.NUM and tokens[index][3] - tokens[index][2] == 4):
        return None
    shape = [values.kind(index + offset) for offset in range(5)]
    if shape != _ISO_SHAPE:
        return None
    parts = {_Part.YEAR: tokens[index][1], _Part.MONTH: tokens[index + 2][1],
             _Part.DAY: tokens[index + 4][1]}
    _emit_date(values, parts, index, index + 4)
    return index + 5


def _multiplier(values: _Values, text: str, at: int) -> int | None:
    """What the token at ``at`` multiplies the number right before it by: a Han numeral of
    at least ten (45 and the Han ten-thousand), or a CLDR compact suffix written right after it
    ("450k")."""
    tokens = values.tokens
    if at >= len(tokens) or tokens[at][2] != tokens[at - 1][3]:
        return None
    if tokens[at][0] == _Tok.HAN and tokens[at][1] >= 10:
        return tokens[at][1]
    if tokens[at][0] == _Tok.GLUE:
        return _compact().get(text[tokens[at][2]:tokens[at][3]])
    return None


def _scaled(values: _Values, text: str, value: int, index: int) -> tuple[int, int]:
    """The amount a number at ``index`` writes with its multiplier ("450k", "2.5M", 2.5 and
    the Han ten-thousand), and its last token; the number itself when none follows or a
    fraction is left over."""
    tokens = values.tokens
    point = index + 1
    if (values.kind(point) == _Tok.SEP and text[tokens[point][2]] == _POINT
            and values.kind(point + 1) == _Tok.NUM and tokens[point + 1][2] == tokens[point][3]
            and tokens[point][2] == tokens[index][3]):
        multiplier = _multiplier(values, text, point + 2)
        if multiplier is None:
            return value, index
        digits = text[tokens[point + 1][2]:tokens[point + 1][3]]
        whole, left = divmod((value * 10 ** len(digits) + int(digits)) * multiplier,
                             10 ** len(digits))
        return (value, index) if left else (whole, point + 2)
    multiplier = _multiplier(values, text, index + 1)
    return (value, index) if multiplier is None else (value * multiplier, index + 1)


def _amounts(values: _Values, text: str) -> None:
    tokens = values.tokens
    index = 0
    while index < len(tokens):
        if index in values.used or not _number(tokens[index]):
            index += 1
            continue
        first = index
        value = tokens[index][1]
        if tokens[index][0] == _Tok.NUM:
            while (values.kind(index + 1) == _Tok.SEP and text[tokens[index + 1][2]] == _COMMA
                   and values.kind(index + 2) == _Tok.NUM
                   and tokens[index + 2][3] - tokens[index + 2][2] == 3):
                value = value * 1000 + tokens[index + 2][1]
                index += 2
            value, index = _scaled(values, text, value, index)
        values.emit(str(value), first, index)
        index += 1


def _numeric_values(text: str) -> list[tuple[str, int, int]]:
    """Canonical amounts and dates in a folded text, with their spans in it."""
    values = _Values(_tokens(text))
    index = 0
    while index < len(values.tokens):
        following = None
        if index not in values.used:
            following = (_date_marked(values, index) or _date_named(values, index)
                         or _date_iso(values, index))
        index = following if following is not None else index + 1
    _amounts(values, text)
    return sorted(values.found, key=lambda item: (item[1], item[2], item[0]))


def _numeric_of(folded: ViewText) -> ViewText:
    built = _Built()
    for value, start, end in _numeric_values(folded.text):
        if built.chars:
            built.add(SEPARATOR, folded.starts[start], folded.ends[end - 1])
        built.add(value, folded.starts[start], folded.ends[end - 1])
    return built.view(View.NUMERIC)


def numeric_values(text: str) -> list[str]:
    """The canonical amounts and dates ``text`` writes, in order."""
    return [value for value, _, _ in _numeric_values(fold(text))]


def numeric_written(text: str) -> list[tuple[str, str]]:
    """Each canonical amount and date ``text`` writes, with the raw text that writes it:
    ``("450000", "450,000")``, ``("2016-03-04", "4 March 2016")``."""
    folded = fold_mapped(text)
    return [(value, text[folded.starts[start]:folded.ends[end - 1]])
            for value, start, end in _numeric_values(folded.text)]


def numeric_cover(text: str) -> tuple[list[str], bool]:
    """The canonical values of ``text`` and whether they cover every letter and number."""
    folded = fold(text)
    found = _numeric_values(folded)
    covered = [False] * len(folded)
    for _, start, end in found:
        covered[start:end] = [True] * (end - start)
    whole = all(covered[index] or not is_letter_number(char)
                for index, char in enumerate(folded))
    return [value for value, _, _ in found], whole


# --- all views -----------------------------------------------------------------------------


def apply(text: str, only: Collection[ViewName] | None = None) -> list[ViewText]:
    """Every view of ``text`` (or those ``only`` names), in `VIEW_NAMES` order."""
    wanted = set(VIEW_NAMES if only is None else only)
    needs_fold = bool(wanted - {View.RAW, View.DECODED, View.B64})
    folded = fold_mapped(text) if needs_fold else None
    built: list[ViewText] = []
    for name in VIEW_NAMES:
        if name not in wanted:
            continue
        if name == View.RAW:
            built.append(raw(text))
        elif name == View.DECODED:
            built.append(decoded(text))
        elif name == View.B64:
            built.append(b64(text))
        else:
            assert folded is not None
            built.append(_FROM_FOLD[name](folded))
    return built


_FROM_FOLD: Final[dict[View, Callable[[ViewText], ViewText]]] = {
    View.FOLD: lambda folded: folded,
    View.SKELETON: _skeleton_of,
    View.DIGITS: _digits_of,
    View.HANFOLD: _hanfold_of,
    View.NUMERIC: _numeric_of,
}


VIEW_TEXT: Final[dict[View, Callable[[str], str]]] = {
    View.RAW: lambda text: text,
    View.FOLD: fold,
    View.SKELETON: skeleton_text,
    View.DECODED: lambda text: decoded(text).text,
    View.B64: lambda text: b64(text).text,
    View.DIGITS: digits_text,
    View.HANFOLD: hanfold_text,
    View.NUMERIC: lambda text: SEPARATOR.join(numeric_values(text)),
}
"""Each view's text alone, by name."""


# --- view texts without offset maps --------------------------------------------------------
# A scan reads each view's text first and builds the offset map only for a text a needle hits.
# Each function here gives exactly the text of the mapped view above.

_SIGMA: Final = chr(0x3A3)
"""Its lowercase depends on the next character, so a text holding it folds by the cluster."""
_ESCAPES: Final = frozenset("%+&\\")
_TEXT_CACHE_CHARS: Final = 32_000_000
_text_cache: OrderedDict[tuple[View, str], str] = OrderedDict()
_text_cache_size = [0]
_cache_lock = threading.Lock()


@cache
def _fold_table() -> dict[int, str | None]:
    table: dict[int, str | None] = {}
    for low, high in zip(*_ranges(_UCD, _CF), strict=True):
        table.update(dict.fromkeys(range(low, high + 1)))
    for low, high in zip(*_ranges(_UCD, _WHITE), strict=True):
        table.update(dict.fromkeys(range(low, high + 1), " "))
    return table


def _collapsed(text: str) -> str:
    while "  " in text:
        text = text.replace("  ", " ")
    return text


def fold_text(text: str) -> str:
    """The ``fold`` view's text of ``text``."""
    if text.isascii():
        return _collapsed(text.lower().translate(_ASCII_SPACE))
    if _SIGMA in text or not unicodedata.is_normalized(_NFKC, text):
        return fold(text)
    return _collapsed(text.translate(_fold_table()).lower())


class _Prototypes(dict[int, str]):
    """The skeleton piece of each character, filled on first use."""

    def __missing__(self, code: int) -> str:
        epoch = privacy_epoch.current()
        value = BARRIER if code == 0 else _prototype(chr(code))
        with _cache_lock:
            if epoch == privacy_epoch.current():
                self[code] = value
        return value


_PROTOTYPES: Final = _Prototypes()


def _clear_view_cache() -> None:
    with _cache_lock:
        _text_cache.clear()
        _text_cache_size[0] = 0
        _PROTOTYPES.clear()


privacy_epoch.owned(_clear_view_cache)


@cache
def _simplified_table() -> dict[int, str]:
    simplified = cast("dict[str, str]", _table(_UNIHAN)[_SIMPLIFIED])
    return {ord(char): target for char, target in simplified.items()}


def _text_of(view: View, text: str) -> str:
    if view is View.RAW:
        return text
    if view is View.DECODED:
        return decoded(text).text if any(char in text for char in _ESCAPES) else fold_text(text)
    if view is View.B64:
        return b64(text).text
    folded = fold_text(text)
    if view is View.FOLD:
        return folded
    if view is View.SKELETON:
        return folded.translate(_PROTOTYPES)
    if view is View.HANFOLD:
        return folded.translate(_simplified_table())
    return VIEW_TEXT[view](text)


def view_text(view: View, text: str) -> str:
    """One view's text of ``text``, kept in a bounded cache across scans."""
    key = (view, text)
    with _cache_lock:
        epoch = privacy_epoch.current()
        known = _text_cache.get(key)
        if known is not None:
            _text_cache.move_to_end(key)
            return known
    found = _text_of(view, text)
    with _cache_lock:
        if epoch != privacy_epoch.current():
            return found
        _text_cache[key] = found
        _text_cache_size[0] += len(text) + len(found)
        while _text_cache_size[0] > _TEXT_CACHE_CHARS and _text_cache:
            (_, old_text), old = _text_cache.popitem(last=False)
            _text_cache_size[0] -= len(old_text) + len(old)
    return found
