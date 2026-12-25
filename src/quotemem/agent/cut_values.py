"""Where a text may be cut, and what it holds of a kept value that was (``QUOTEMEM_PRIVACY_DATA``).

A value is recognized in its whole message (``agent.secrets``), but a text shown or sent may
hold only a piece of it. Two kinds of cut are read:

- The store keeps a long message in parts, each of which is read, sent and shown by itself.
  `cut_pieces` projects the values found in the message read whole onto its parts, and the
  registry keeps each piece (``agent.secret_registry``), found again as `CutPiece`.
- A clause, an excerpt, a word on its own or what the egress guard left of a text is cut
  anywhere. `CutValues` finds what such a text holds of a registered value from where the
  text begins and ends, also where words were masked or taken out of it.

Both are ``agent.secrets.Pieces`` of a ``SecretMatcher``. An email address or a phone number is
registered nowhere, so outside a stored part half of one is recognized by nothing: whatever
shortens a text a model reads cuts it with `clip`, never inside a value nor between a value
and the words that tell it. Nothing here logs.
"""

from __future__ import annotations

import bisect
import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from quotemem.agent.pii import pii_spans
from quotemem.agent.secrets import (
    MIN_VALUE_CHARS,
    is_plain,
    merge,
    normalize_value,
    secret_spans,
    span_values,
)
from quotemem.core.early_check import marked_terms
from quotemem.core.privacy import clause_pieces
from quotemem.core.privacy_words import MASK, TAKEN_OUT
from quotemem.core.statement import token_seq, token_spans
from quotemem.ingestion.boundary import part_ends

SHOWN_RUN: Final = 8
"""How many characters of a value, in a row, are as telling as the value: a derived word may
share no longer run with a hidden one (``privacy_projection``)."""
BESIDE: Final = 8
"""How many characters beside a plain piece tell its place (`CutPiece`)."""
REACH: Final = 8_192
"""How many characters around a cut are read for a value that stands across it (`clips`): more
than a private key block takes, the longest value there is."""
TELLS: Final = 512
"""How far from a value the words that tell it can stand (`clips`): a label, the words between
them, a closing quote."""


def clip(text: str, start: int = 0, end: int | None = None) -> str:
    """``text[start:end]``, never with a part of a value at an edge (`clips`)."""
    return clips(text, [(max(start, 0), len(text) if end is None else end)])[0]


def clips(text: str, pieces: Sequence[tuple[int, int]]) -> list[str]:
    """The pieces ``(start, end)`` of a text, each edge moved inward past the secret, email
    address or phone number that would be recognized in the text and not in the piece: one the
    edge stands inside, and one whose label or closing mark it cuts away. An edge anywhere
    else stays, and a piece that lies inside one value is empty."""
    cuts = [at for piece in pieces for at in piece if 0 < at < len(text)]
    values = _values(text, min(cuts) - REACH, max(cuts) + REACH) if cuts else []
    return [text[slice(*_edges(text, values, start, end))] for start, end in pieces]


def _values(text: str, low: int, high: int) -> list[tuple[int, int]]:
    """Where the values stand that ``text[low:high]`` tells by itself."""
    low = max(low, 0)
    read = text[low:high]
    return [(low + start, low + end) for _, start, end in merge([
        *secret_spans(read), *(("contact", start, end) for start, end in pii_spans(read))])]


def _edges(
    text: str, values: Sequence[tuple[int, int]], start: int, end: int,
) -> tuple[int, int]:
    """The edges of one piece of a text that holds ``values`` (`clips`)."""
    start = next((high for low, high in values if low < start < high), start)
    end = next((low for low, high in values if low < end < high), end)
    whole = [(low, high) for low, high in values if start <= low and high <= end]

    def told(low: int, high: int) -> bool:
        return any(first <= low and high <= last for first, last in _values(
            text, max(start, low - TELLS), min(end, high + TELLS)))

    while start > 0 and whole and whole[0][0] - start < TELLS and not told(*whole[0]):
        start = whole.pop(0)[1]
    while end < len(text) and whole and end - whole[-1][1] < TELLS and not told(*whole[-1]):
        end = whole.pop()[0]
    return start, end


def _words(text: str) -> list[tuple[int, int]]:
    return [(start, end) for _, start, end in token_spans(text, original=True)]


def _inside(words: Sequence[tuple[int, int]], at: int) -> bool:
    """Whether a word goes on over the position ``at``."""
    return any(start < at < end for start, end in words)


def _unbroken(text: str) -> bool:
    return "".join(text.split()) == text


_BLANKS: Final = "    "
"""A forget's withheld bytes may read as blanks (``core.scrub``): a run of them ends a text
too, and as blanks keep nothing beside them (`CutValues`)."""


@dataclass(frozen=True)
class CutValues:
    """Finds what a text cut somewhere inside a value still holds of it. A value's last
    characters count where the text begins with them, its first where the text ends with
    them, marks around them aside, and its inner ones where they are the whole text. A plain
    word or a short number counts for nothing: a name or a year in a password is also what
    ordinary text begins with; but a number that is the whole text counts.

    What was masked or taken out of a text ends it too (`TAKEN_OUT`), and right beside it
    any word counts: the mask covers the rest of the value.

    Attributes:
        values: The values.
        least: The fewest characters that count.

    A contact that stands whole is replaced as one (``agent.pii``), never piece by piece.
    """

    values: tuple[str, ...] = field(default=(), repr=False)
    least: int = MIN_VALUE_CHARS
    _heads: dict[str, list[str]] = field(init=False, repr=False, compare=False,
                                         default_factory=dict[str, list[str]])
    _tails: dict[str, list[str]] = field(init=False, repr=False, compare=False,
                                         default_factory=dict[str, list[str]])
    _all: str = field(init=False, repr=False, compare=False, default="")
    _longest: int = field(init=False, repr=False, compare=False, default=0)

    def __post_init__(self) -> None:
        long = [value for value in self.values if len(value) > self.least]
        for value in long:
            self._heads.setdefault(value[:self.least], []).append(value)
            self._tails.setdefault(value[-self.least:], []).append(value)
        object.__setattr__(self, "_all", MASK.join(long))
        object.__setattr__(self, "_longest", max(map(len, long), default=0))

    def spans(self, text: str) -> list[tuple[int, int]]:
        """The spans of ``text`` that are pieces of a value."""
        if not self._heads or len(text) < self.least:
            return []
        marked = text
        for mark in TAKEN_OUT:
            marked = marked.replace(mark, MASK * len(mark))
        marked = marked.replace(_BLANKS, f" {MASK}{MASK} ")
        found: list[tuple[int, int]] = []
        low = 0
        for own in marked.split(MASK):
            high = low + len(own)
            if len(own) >= self.least:
                found.extend((low + start, low + end) for start, end in self._cut(
                    own, after=low > 0, before=high < len(text)))
            low = high + len(MASK)
        whole = pii_spans(text) if found else []
        return [(start, end) for start, end in found
                if not any(left <= start and end <= right for left, right in whole)]

    def _cut(self, text: str, *, after: bool, before: bool) -> list[tuple[int, int]]:
        """The pieces in a stretch of a text: ``after`` and ``before`` what was taken out."""
        words = _words(text)
        if not words or words[-1][1] - words[0][0] < self.least:
            return []
        start, end = words[0][0], words[-1][1]
        # Marks may stand between a piece and what was taken out, no blank.
        after = after and _unbroken(text[:start])
        before = before and _unbroken(text[end:])
        own = text[start:end]
        if self._within(own) and (after or before or not is_plain(own)
                                  or own.upper() == own.lower()):
            return [(start, end)]
        found: list[tuple[int, int]] = []
        for high in range(start + self.least, min(end, start + self._longest) + 1):
            for value in self._tails.get(text[high - self.least:high], ()):
                if high - start < len(value) and value.endswith(text[start:high]) and not (
                        _inside(words, high) or is_plain(text[start:high]) and not after):
                    found.append((start, high))
        for low in range(max(start, end - self._longest), end - self.least + 1):
            for value in self._heads.get(text[low:low + self.least], ()):
                if end - low < len(value) and value.startswith(text[low:end]) and not (
                        _inside(words, low) or is_plain(text[low:end]) and not before):
                    found.append((low, end))
        return found

    def _within(self, piece: str) -> bool:
        """Whether ``piece`` lies inside a value: in its words, or eight characters of it."""
        at = self._all.find(piece)
        while at >= 0:
            end = at + len(piece)
            first = self._all.rfind(MASK, 0, at) + 1
            last = self._all.find(MASK, end)
            value = self._all[first:last if last >= 0 else len(self._all)]
            if len(piece) < len(value):
                words = _words(value)
                if len(piece) >= SHOWN_RUN or not (_inside(words, at - first)
                                                   or _inside(words, end - first)):
                    return True
            at = self._all.find(piece, at + 1)
        return False


@dataclass(frozen=True)
class CutPiece:
    """What one part of a message holds of a value the parts' boundary cuts, or one word of
    it, which a vote may read by itself.

    A piece that is a plain word or a short number, or a piece of an email address or a phone
    number, is also what ordinary text says: it counts only in the words of its own part,
    told by the characters beside it, or as a whole text when it is no common word.

    Attributes:
        text: The piece as written.
        before: The characters before it in its part; empty where no word stands there.
        after: The characters after it in its part; empty where no word stands there.
        placed: Whether it counts only in its own words.
        contact: Whether it is a piece of an email address or a phone number.
        begins: Whether the value goes on before it up to a clause's mark: it counts only
            where no word stands before it in the text.
        ends: The same after it.
        values: The normalized values it is a piece of; none for a contact or a pass phrase
            of ordinary words.
    """

    text: str = field(repr=False)
    before: str = field(default="", repr=False)
    after: str = field(default="", repr=False)
    placed: bool = False
    contact: bool = False
    begins: bool = False
    ends: bool = False
    values: tuple[str, ...] = field(default=(), repr=False, compare=False)

    def spans(self, text: str) -> list[tuple[int, int]]:
        """Where the piece stands in ``text``, no word going on beside it and not inside a
        whole contact, which is replaced as one (``agent.pii``)."""
        start = text.find(self.text)
        if start < 0:
            return []
        words = _words(text)
        whole = pii_spans(text)
        found: list[tuple[int, int]] = []
        while start >= 0:
            end = start + len(self.text)
            if not (_inside(words, start) or _inside(words, end)
                    or any(low <= start and end <= high for low, high in whole)
                    or self.begins and token_seq(text[:start])
                    or self.ends and token_seq(text[end:])
                    or self.placed and not self._in_place(text[:start], text[end:])):
                found.append((start, end))
            start = text.find(self.text, start + 1)
        return found

    def _in_place(self, left: str, right: str) -> bool:
        if not token_seq(left + " " + right):
            # The whole text; a number (it has no case) is no common word.
            return (not (self.before or self.after) or bool(marked_terms(self.text))
                    or self.text.upper() == self.text.lower())
        before = left[-len(self.before):] if self.before else ""
        after = right[:len(self.after)]
        if not self.before.endswith(before) or not self.after.startswith(after):
            return False
        if not self.after and token_seq(right.split("\n", 1)[0].split('"', 1)[0]):
            return False
        return bool(token_seq(before + " " + after))


def cut_pieces(text: str, starts: Sequence[int],
               spans: Iterable[tuple[str, int, int]]) -> list[CutPiece]:
    """The pieces of the values at ``spans`` of one message, read whole, and of its email
    addresses and phone numbers, that its parts hold: a part begins at each of ``starts``. A
    value is also cut where the core cuts a clause (``core.privacy.clause_pieces``), in a
    message of any length: "Ab!cd" at its mark. Any other value that stands whole in one part
    has none, and neither has a piece of fewer than `MIN_VALUE_CHARS` characters."""
    found: list[CutPiece] = []
    bounds = [0, *starts, len(text)]
    for start, end, contact in (*((start, end, False) for _, start, end in merge(spans)),
                                *((start, end, True) for start, end in pii_spans(text))):
        whole = [("", start, end)]
        if not contact:
            # An ID number whose digits alone read as a card number keeps its last letter.
            end = next((stop for begin, stop in _words(text) if begin < end < stop), end)
        cuts = [cut for cut in starts if start < cut < end]
        if not contact:
            found.extend(_clause_words(text, start, end, cuts))
        if not cuts:
            continue
        values = () if contact else tuple(dict.fromkeys(value for value in (
            normalize_value(text[start:end]),
            *(value for _, value in span_values(text, whole))) if value))
        for low, high in itertools.pairwise((start, *cuts, end)):
            first = bounds[bisect.bisect_right(bounds, low) - 1]
            last = bounds[bisect.bisect_left(bounds, high)]
            for begin, stop in _places(text[low:high], values):
                begin, stop = low + begin, low + stop
                if stop - begin < MIN_VALUE_CHARS:
                    continue
                before, after = text[first:begin], text[stop:last]
                core = text[begin:stop]
                if words := _words(core):
                    core = core[words[0][0]:words[-1][1]]
                placed = contact or is_plain(core)
                found.append(CutPiece(
                    text[begin:stop], before[-BESIDE:] if placed and token_seq(before) else "",
                    after[:BESIDE] if placed and token_seq(after) else "", placed, contact,
                    values=values))
    return found


def _clause_words(text: str, start: int, end: int, cuts: Sequence[int]) -> list[CutPiece]:
    """The plain words the core's clause cut leaves of the value at ``start..end``, each only
    at the edge of a text where the value went on; `CutValues` finds every other rest."""
    value = text[start:end]
    said = value.encode("utf-8", errors="surrogatepass")
    marks = {start + len(said[:at].decode("utf-8", errors="surrogatepass"))
             for at, _ in clause_pieces(value)[1:]}
    if not marks:
        return []
    owners = tuple(dict.fromkeys((normalize_value(value), *(
        own for _, own in span_values(text, [("", start, end)])))))
    found: list[CutPiece] = []
    for low, high in itertools.pairwise((start, *sorted({*marks, *cuts}), end)):
        words = _words(text[low:high])
        if not words:
            continue
        begin, stop = low + words[0][0], low + words[-1][1]
        if stop - begin >= MIN_VALUE_CHARS and is_plain(text[begin:stop]):
            before = text[max(0, start - BESIDE):begin] if low == start else ""
            after = text[stop:end + BESIDE] if high == end else ""
            found.append(CutPiece(
                text[begin:stop], before if token_seq(before) else "",
                after if token_seq(after) else "", True, begins=low > start, ends=high < end,
                values=owners))
    return found


def _places(piece: str, known: Sequence[str]) -> list[tuple[int, int]]:
    """The spans of ``piece`` a text may show of it: without the blanks at its edges, without
    the marks there, which a clause's own edges leave out, and each run between blanks and
    each word by itself, as a vote may read it or a shortened text may keep it; a run that is
    a ``known`` value is found as that."""
    blank = len(piece) - len(piece.lstrip())
    found = {(blank, max(blank, len(piece.rstrip())))}
    if words := _words(piece):
        found.add((words[0][0], words[-1][1]))
        at = 0
        for run in piece.split():
            low = piece.index(run, at)
            at = low + len(run)
            if normalize_value(run) not in known:
                found.update({(low, at), *(word for word in words
                                           if low <= word[0] and word[1] <= at)})
    return sorted(found)


def phrases(text: str, spans: Iterable[tuple[str, int, int]]) -> list[CutPiece]:
    """The values at ``spans`` written in several words, as they stand: a quoted pass phrase
    or a card number in groups, whose words alone are no value (``secrets.span_entries``)."""
    found: list[CutPiece] = []
    for kind, start, end in spans:
        written = text[start:end].strip()
        # A key block is kept line by line.
        if len(written.split()) > 1 and len(written.splitlines()) == 1:
            found.append(CutPiece(written, values=tuple(
                value for _, value in span_values(text, [(kind, start, end)]))))
    return found


def part_starts(text: str) -> list[int]:
    """The characters of a message's ``text`` at which its second and later parts begin
    (``ingestion.boundary.part_ends``)."""
    data = text.encode("utf-8", errors="surrogatepass")
    starts: list[int] = []
    low = total = 0
    for end in part_ends(data)[:-1]:
        total += len(data[low:end].decode("utf-8", errors="surrogatepass"))
        starts.append(total)
        low = end
    return starts
