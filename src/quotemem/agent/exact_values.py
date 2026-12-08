"""Kept values found by their own characters (``QUOTEMEM_KEEP_SECRETS``).

A registered value that is not short (``secrets.is_short``) is found wherever its own
characters stand, with no rule about what stands next to it: a plain substring search of
the value, composed (NFC), over the decoded views of a text (`views`). A view decodes one
kind of escape:

- percent escapes (``%40``, either hex case; a second view also reads ``+`` as a space);
- HTML and XML character references (named, decimal and hexadecimal);
- JSON string escapes (``\\u0041``, ``\\/``, ``\\"``);
- the credentials of an HTTP ``Basic`` header: the base64 token after the scheme word
  ``Basic`` (in any case; standard or URL-safe alphabet, padding or not).

Each decoder also reads what the others decoded, up to `MAX_VIEW_DEPTH` decoders deep, so
JSON that escaped an HTML-escaped value, a percent-escaped link inside JSON, or a
percent-escaped file name a Mac sent decomposed still holds the value; and every view is
also read composed (NFC). Each view maps its characters back to the characters of the text,
so a hit covers the characters as written, escapes included, and the whole of them is what a
forget withholds: a value inside a ``Basic`` token takes the whole token. A value inside a
link, a tag, a connection string or a file name is found the same way as a value standing
alone.

A value of twelve or more digits (a card or an ID number) is also found among the digits of
each view where one or two spaces (no-break and narrow ones too), dots, dashes or slashes
between groups of digits are left out (`digit_runs`).

A message stored in several parts is searched whole (`ExactValues.joined_hits`): a value
that one part ends and the next begins is found, and both halves are reported.

Short values (a PIN, a plain word) are never found this way, since ordinary text holds them
too: they are found only where they were said with their label.

A forget's values are closed under containment (`closure`): a registered value that holds
one of them in any decoded view (a ``Basic`` token whose credentials hold a password among
them), or lies inside one, goes with it, since removing one removes the other's characters
too.

Every function here is pure and logs nothing.
"""

from __future__ import annotations

import base64
import binascii
import bisect
import html.entities
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Final

MIN_DIGIT_VALUE: Final = 12
"""The fewest digits of a value found among a text's digits (`digit_runs`)."""
MAX_VIEW_DEPTH: Final = 3
"""How many decoders deep a view reads (`views`): a decoder reads what another decoded."""
MAX_VIEWS: Final = 48
"""The most views one text is read in (`views`); identical views count once."""
_PERCENT_RUN: Final = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_PERCENT_OR_PLUS: Final = re.compile(r"(?:%[0-9A-Fa-f]{2})+|\+")
_ENTITY: Final = re.compile(r"&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)")
"""A character reference as ``html.unescape`` reads one."""
_JSON_ESCAPE: Final = re.compile(
    r"\\u([dD][89aAbB][0-9A-Fa-f]{2})\\u([dD][c-fC-F][0-9A-Fa-f]{2})"
    r'|\\(u[0-9A-Fa-f]{4}|["\\/bfnrt])')
_BASIC: Final = re.compile(r"(?<![A-Za-z0-9])[Bb][Aa][Ss][Ii][Cc][ \t]+([A-Za-z0-9+/_\-]+=*)")
"""The token of an HTTP ``Basic`` header (the scheme word in any case)."""
_BASE64_TOKEN: Final = re.compile(r"[A-Za-z0-9+/_\-]{4,}={0,2}")
_DIGIT_RUN: Final = re.compile(
    "[0-9]+(?:[ \t\u00a0\u2007\u2009\u202f./\\-\u2010-\u2013]{1,2}[0-9]+)*")
_SIMPLE_ESCAPES: Final = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n",
                          "r": "\r", "t": "\t"}
_HANGUL_JAMO: Final = ((0x1100, 0x11FF), (0xA960, 0xA97F), (0xD7B0, 0xD7FF))


# Views -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class View:
    """One decoded view of a text and the way back to the text's characters.

    The view's characters are the parent's, but for its decoded runs: run ``i`` holds the
    view's characters ``starts[i]..ends[i]``, which stand as a whole for the parent's
    characters ``lows[i]..highs[i]``; every other character maps one to one.

    Attributes:
        text: The decoded characters.
        parent: The view this one decoded (None: the text as written).
    """

    text: str
    parent: View | None = None
    starts: tuple[int, ...] = field(default=(), repr=False)
    ends: tuple[int, ...] = field(default=(), repr=False)
    lows: tuple[int, ...] = field(default=(), repr=False)
    highs: tuple[int, ...] = field(default=(), repr=False)

    def _at(self, position: int) -> tuple[int, int]:
        """The parent's characters behind the view's character ``position``."""
        index = bisect.bisect_right(self.starts, position) - 1
        if index < 0:
            return position, position + 1
        if position < self.ends[index]:
            return self.lows[index], self.highs[index]
        parent = position - self.ends[index] + self.highs[index]
        return parent, parent + 1

    def _span(self, start: int, end: int) -> tuple[int, int]:
        """The parent's characters behind ``text[start:end]``."""
        if not self.starts:
            return start, end
        return self._at(start)[0], self._at(end - 1)[1]

    def raw_span(self, start: int, end: int) -> tuple[int, int]:
        """The written characters behind ``text[start:end]``, through every parent."""
        low, high = self._span(start, end)
        parent = self.parent
        while parent is not None:
            low, high = parent._span(low, high)  # pyright: ignore[reportPrivateUsage]
            parent = parent.parent
        return low, high


class _Builder:
    """Builds a view of ``text``: its characters as written but for decoded runs."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.out: list[str] = []
        self.length = 0
        self.cursor = 0
        self.runs: tuple[list[int], list[int], list[int], list[int]] = ([], [], [], [])

    def decoded(self, start: int, end: int, characters: str) -> None:
        """The parent's ``start..end`` read as ``characters``."""
        if start > self.cursor:
            self.out.append(self.text[self.cursor:start])
            self.length += start - self.cursor
        self.out.append(characters)
        starts, ends, lows, highs = self.runs
        starts.append(self.length)
        self.length += len(characters)
        ends.append(self.length)
        lows.append(start)
        highs.append(end)
        self.cursor = end

    def view(self, parent: View | None) -> View | None:
        """The view; None when nothing was decoded."""
        if not self.runs[0]:
            return None
        self.out.append(self.text[self.cursor:])
        starts, ends, lows, highs = self.runs
        return View("".join(self.out), parent, tuple(starts), tuple(ends), tuple(lows),
                    tuple(highs))


def _decoded(text: str, pattern: re.Pattern[str],
             decode: Callable[[re.Match[str]], str | None],
             parent: View | None, group: int = 0) -> View | None:
    """``text`` with group ``group`` of each match of ``pattern`` that ``decode`` reads
    replaced by what it reads; None when nothing changed."""
    builder = _Builder(text)
    for match in pattern.finditer(text):
        decoded = decode(match)
        if decoded is not None:
            builder.decoded(match.start(group), match.end(group), decoded)
    return builder.view(parent)


def _percent_view(text: str, plus: bool, parent: View | None = None) -> View | None:
    """Percent escapes decoded as UTF-8 (a run of them read together), with ``plus`` each
    ``+`` read as a space; an escape that is no UTF-8 stays as written."""
    builder = _Builder(text)
    for match in (_PERCENT_OR_PLUS if plus else _PERCENT_RUN).finditer(text):
        if match.group(0) == "+":
            builder.decoded(match.start(), match.end(), " ")
            continue
        # A run of escapes: one UTF-8 character at a time.
        run = [(int(text[at + 1:at + 3], 16), at)
               for at in range(match.start(), match.end(), 3)]
        position = 0
        while position < len(run):
            lead, start = run[position]
            width = (1 if lead < 0x80 else 2 if 0xC2 <= lead <= 0xDF else
                     3 if 0xE0 <= lead <= 0xEF else 4 if 0xF0 <= lead <= 0xF4 else 0)
            chunk = bytes(byte for byte, _ in run[position:position + width])
            try:
                character = chunk.decode("utf-8") if width and len(chunk) == width else ""
            except UnicodeDecodeError:
                character = ""
            if character:
                builder.decoded(start, run[position + width - 1][1] + 3, character)
                position += width
            else:
                # No UTF-8: the escape stays as written.
                position += 1
    return builder.view(parent)


def _entity(match: re.Match[str]) -> str | None:
    """A character reference read as ``html.unescape`` reads it; None when it stays."""
    name = match.group(1)
    if name[0] == "#":
        digits = (name[2:] if name[1:2] in {"x", "X"} else name[1:]).rstrip(";")
        code = int(digits, 16 if name[1:2] in {"x", "X"} else 10) if len(digits) <= 8 else -1
        if code <= 0 or 0xD800 <= code <= 0xDFFF or code > 0x10FFFF:
            return "\ufffd"
        return chr(code)
    table = html.entities.html5
    if name in table:
        return table[name]
    # The longest name the standard knows, the rest as written.
    for cut in range(len(name) - 1, 1, -1):
        if name[:cut] in table:
            return table[name[:cut]] + name[cut:]
    return None


def _json_escape(match: re.Match[str]) -> str | None:
    if match.group(1) is not None:
        high, low = int(match.group(1), 16), int(match.group(2), 16)
        return chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00))
    body = match.group(3)
    if body[0] != "u":
        return _SIMPLE_ESCAPES[body]
    code = int(body[1:], 16)
    # A lone surrogate stays as written.
    return None if 0xD800 <= code <= 0xDFFF else chr(code)


def _json_view(text: str, parent: View | None = None) -> View | None:
    """JSON string escapes undone; a ``\\u`` pair of surrogates is one character."""
    if "\\" not in text:
        return None
    return _decoded(text, _JSON_ESCAPE, _json_escape, parent)


def base64_text(token: str) -> str | None:
    """What a base64 token holds, read as UTF-8 (a byte that is none reads as U+FFFD): the
    standard or the URL-safe alphabet, padding or not; None when it is no base64."""
    body = token.rstrip("=")
    if not body or len(body) % 4 == 1:
        return None
    body = body.replace("-", "+").replace("_", "/")
    try:
        data = base64.b64decode(body + "=" * (-len(body) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    return data.decode("utf-8", errors="replace")


def _basic_view(text: str, parent: View | None = None) -> View | None:
    """Each ``Basic`` header token replaced by the credentials it holds (`base64_text`)."""
    return _decoded(text, _BASIC, lambda match: base64_text(match.group(1)), parent, group=1)


@cache
def _second_starters() -> frozenset[str]:
    """The characters of combining class 0 that compose with the character before them."""
    found: set[str] = set()
    for code in range(0x110000):
        decomposition = unicodedata.decomposition(chr(code))
        if not decomposition or decomposition.startswith("<"):
            continue
        parts = decomposition.split()
        if len(parts) == 2:
            second = chr(int(parts[1], 16))
            if unicodedata.combining(second) == 0:
                found.add(second)
    return frozenset(found)


def _starts_cluster(character: str) -> bool:
    code = ord(character)
    if any(low <= code <= high for low, high in _HANGUL_JAMO):
        return False
    return unicodedata.combining(character) == 0 and character not in _second_starters()


def _nfc_view(text: str, parent: View | None = None) -> View | None:
    """``text`` composed (NFC), by clusters: a cluster that composes maps as a whole."""
    if text.isascii() or unicodedata.is_normalized("NFC", text):
        return None
    builder = _Builder(text)
    start = 0
    bounds = [index for index in range(1, len(text)) if _starts_cluster(text[index])]
    for end in [*bounds, len(text)]:
        cluster = text[start:end]
        composed = unicodedata.normalize("NFC", cluster)
        if composed != cluster:
            builder.decoded(start, end, composed)
        start = end
    return builder.view(parent)


type _Decoder = Callable[[str, View | None], View | None]


def _decoders(spaces: bool) -> tuple[_Decoder, ...]:
    """The decoders a view reads with; ``spaces``: a ``+`` may stand for a space."""
    found: list[_Decoder] = [
        lambda text, parent: _percent_view(text, False, parent) if "%" in text else None,
        lambda text, parent: (_decoded(text, _ENTITY, _entity, parent) if "&" in text
                              else None),
        _json_view,
        _basic_view,
    ]
    if spaces:
        found.append(lambda text, parent: _percent_view(text, True, parent)
                     if "+" in text else None)
    return tuple(found)


def views(text: str, *, spaces: bool = True) -> list[View]:
    """The decoded views of ``text`` a value is searched in, the text as written first:
    each decoder over the text and over what other decoders decoded, up to `MAX_VIEW_DEPTH`
    deep, and each view composed (NFC) too; at most `MAX_VIEWS`, none twice.

    Args:
        text: The text.
        spaces: Whether a value may hold a space, so ``+`` is read as one.
    """
    found = [View(text)]
    seen = {text}

    def add(view: View | None) -> bool:
        if view is None or view.text in seen or len(found) >= MAX_VIEWS:
            return False
        seen.add(view.text)
        found.append(view)
        return True

    add(_nfc_view(text))
    decoders = _decoders(spaces)
    frontier: list[View | None] = [None]
    for _ in range(MAX_VIEW_DEPTH):
        following: list[View | None] = []
        for parent in frontier:
            source = text if parent is None else parent.text
            for decode in decoders:
                view = decode(source, parent)
                if view is None or not add(view):
                    continue
                following.append(view)
                add(_nfc_view(view.text, view))
        if not following:
            break
        frontier = following
    return found


def digit_runs(text: str) -> list[tuple[str, list[int]]]:
    """Each run of digit groups joined by one or two spaces (no-break and narrow ones too),
    dots, dashes or slashes: its digits and the position of each in ``text``."""
    runs: list[tuple[str, list[int]]] = []
    for match in _DIGIT_RUN.finditer(text):
        positions = [match.start() + offset for offset, character in enumerate(match.group(0))
                     if "0" <= character <= "9"]
        if len(positions) >= MIN_DIGIT_VALUE:
            runs.append(("".join(text[position] for position in positions), positions))
    return runs


def is_digit_value(value: str) -> bool:
    """A value of `MIN_DIGIT_VALUE` or more ASCII digits and nothing else."""
    return len(value) >= MIN_DIGIT_VALUE and value.isascii() and value.isdigit()


def digits_of(value: str) -> str | None:
    """The digits of a value written as digit groups (`digit_runs`) when they make a digit
    value (`is_digit_value`); None otherwise."""
    if not value or _DIGIT_RUN.fullmatch(value) is None:
        return None
    digits = "".join(character for character in value if "0" <= character <= "9")
    return digits if is_digit_value(digits) else None


# Finding ----------------------------------------------------------------------------------
def merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Overlapping or touching spans merged, in order."""
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


@dataclass(frozen=True)
class ExactValues:
    """Finds the given values by their own characters (see the module docstring).

    Attributes:
        values: The values, each composed (NFC); short values are ignored by the caller.
    """

    values: frozenset[str]
    _digits: frozenset[str] = field(default=frozenset(), repr=False)
    _texts: tuple[str, ...] = field(default=(), repr=False)
    _spaces: bool = field(default=False, repr=False)

    @classmethod
    def of(cls, values: Iterable[str]) -> ExactValues:
        composed = frozenset(unicodedata.normalize("NFC", value) for value in values if value)
        digits = frozenset(value for value in composed if is_digit_value(value))
        texts = tuple(sorted(composed, key=len, reverse=True))
        return cls(composed, digits, texts, any(" " in value for value in texts))

    def __bool__(self) -> bool:
        return bool(self.values)

    def hits(self, text: str) -> list[tuple[int, int, str]]:
        """Each occurrence of a value in ``text``: its span of written characters and the
        value, in order (one span may hold several values)."""
        if not self.values or not text:
            return []
        found: set[tuple[int, int, str]] = set()
        for view in views(text, spaces=self._spaces):
            haystack = view.text
            for value in self._texts:
                at = haystack.find(value)
                while at >= 0:
                    low, high = view.raw_span(at, at + len(value))
                    found.add((low, high, value))
                    at = haystack.find(value, at + 1)
            if self._digits:
                for digits, positions in digit_runs(haystack):
                    for value in self._digits:
                        at = digits.find(value)
                        while at >= 0:
                            low, high = view.raw_span(positions[at],
                                                      positions[at + len(value) - 1] + 1)
                            found.add((low, high, value))
                            at = digits.find(value, at + 1)
        return sorted(found)

    def spans(self, text: str) -> list[tuple[int, int]]:
        """The merged spans of ``text`` that hold a value."""
        return merge_spans((start, end) for start, end, _ in self.hits(text))

    def found(self, text: str) -> set[str]:
        """The values ``text`` holds."""
        return {value for _, _, value in self.hits(text)}

    def joined_hits(self, parts: Sequence[str]) -> list[list[tuple[int, int, str]]]:
        """`hits` of consecutive parts of one text read together, each cut to the parts
        that hold it (a value two parts split is reported in both)."""
        joined = "".join(parts)
        result: list[list[tuple[int, int, str]]] = [[] for _ in parts]
        if not joined:
            return result
        bounds: list[int] = []
        total = 0
        for part in parts:
            bounds.append(total)
            total += len(part)
        for start, end, value in self.hits(joined):
            first = bisect.bisect_right(bounds, start) - 1
            for index in range(max(first, 0), len(parts)):
                low = bounds[index]
                high = low + len(parts[index])
                if low >= end:
                    break
                cut_start, cut_end = max(start, low), min(end, high)
                if cut_start < cut_end:
                    result[index].append((cut_start - low, cut_end - low, value))
        return result


# Identity -----------------------------------------------------------------------------------
_TRIM: Final = ("\"'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]{}<>"
                "\u300c\u300d\u300e\u300f\uff08\uff09\u3010\u3011`*_~")
_TRAILING: Final = ".,;:!?\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u3001\u2026"
_USERINFO: Final = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.\-]*://)?[^\s/:@]+:([^\s/@]+)@")


def _trimmed(value: str) -> str:
    previous = None
    while value != previous:
        previous = value
        value = value.strip().strip(_TRIM).rstrip(_TRAILING)
    return value


def alias_cuts(value: str, short: Callable[[str], bool]) -> list[str]:
    """The long cuts of one registered value (``short`` tells a short one): the value, the
    part after its last ``:`` or ``=``, a link's password (between ``:`` and ``@``), the part
    before its first ``@``, each with its edges trimmed; never the part after an ``@`` (a
    host). The value itself comes first; short cuts are left out."""
    candidates = [value]
    cut = max(value.rfind(":"), value.rfind("="))
    if cut >= 0:
        candidates.append(value[cut + 1:])
    if (userinfo := _USERINFO.match(value)) is not None:
        candidates.append(userinfo.group(1))
    if "@" in value:
        candidates.append(value[:value.index("@")])
    found: list[str] = []
    for candidate in candidates:
        trimmed = unicodedata.normalize("NFC", _trimmed(candidate))
        digits = digits_of(trimmed)
        for item in (trimmed, digits):
            if item and item not in found and (item == value or not short(item)):
                found.append(item)
    return found


def decoded_forms(value: str) -> list[str]:
    """What a registered value reads as: each of its decoded views (`views`), and, when it is
    a base64 token, the views of it read as the token of a ``Basic`` header; and the digits
    of each (`digit_runs`)."""
    forms = [view.text for view in views(value)]
    if _BASE64_TOKEN.fullmatch(value) is not None:
        forms.extend(view.text for view in views("Basic " + value))
    forms.extend([digits for form in forms for digits, _ in digit_runs(form)])
    return forms


def closure(start: Iterable[str], registered: Iterable[str],
            groups: Mapping[str, Iterable[str]] | None = None,
            short: Callable[[str], bool] = lambda _: False) -> set[str]:
    """``start`` closed: every alias in a group of a member (``groups``: a value's fellow
    aliases), and every registered value that is not short and holds a member or lies
    inside one in any of their decoded forms (`decoded_forms`), until nothing changes.
    Short members take nobody by containment."""
    closed = set(start)
    longs = {value for value in registered if not short(value)}
    forms: dict[str, list[str]] = {}

    def of(value: str) -> list[str]:
        if value not in forms:
            forms[value] = decoded_forms(value)
        return forms[value]

    changed = True
    while changed:
        changed = False
        if groups is not None:
            for value in list(closed):
                for alias in groups.get(value, ()):
                    if alias not in closed:
                        closed.add(alias)
                        changed = True
        members = [value for value in closed if not short(value)]
        for value in longs - closed:
            if any(member in form for member in members for form in of(value)) or any(
                    value in form for member in members for form in of(member)):
                closed.add(value)
                changed = True
    return closed
