"""The marks of forgotten kept values, as the store's commits and sweeps read them.

`MarkedValues` is the agent service's ``core.forgotten_values.ForgottenValues`` port: the
values a forget marked (``agent.secret_registry``), by user scope, with the time of each
mark, which the Writer reads inside the critical section of every commit that stores user
text. A sweep (``agent.value_sweeps``) publishes a new mark here under the Writer mutex
before it reads what to remove (`MarkedValues.publish`), and the marks of every user load
from the registry before the store serves its first request (`MarkedValues.load`).

An occurrence of a marked value counts as said before the mark when its Add was received
before it, or its message's own time is before it (`before`). Once stored, a part ordered
after a mark was checked when it was ordered, so a stored part counts as said before a mark
when it was ordered (``ingested_at``) at or before the mark's millisecond, or timed before it
(`said_before`): a part ordered in the mark's own millisecond may have been ordered before
the mark was published, so it counts as said before (the safe side).

A long value is found by its own characters (``agent.exact_values``), a short value only
where it was said with its label (the registry's ``occurrence`` rows), and a value the
registry holds by digest alone as a whole token whose digest it is (`located`). The same
functions serve the commits, the sweep's removal and its check, so they cannot disagree.

Every one of them reads a message as one text (`Message`): all its active parts, collected
before any is read, in byte order, each part's text after the previous one's. A part ends
wherever the store cut the message (before a full part's size when the cut fell inside a
character), so no reader infers from a part's size or from the order parts are listed in
that it has the whole message (`messages`). A part missing between two others (an erased
one) leaves a gap no value is read across.

What a forget takes is read with them too (`KeptValues`): every value of the user that stands
where the forget took a sentence or a memory, in the sentence's message read whole, and every
value a detector recognizes there.
"""

from __future__ import annotations

import bisect
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from typing import Any, Final

from quotemem.agent.exact_values import ExactValues, merge_spans
from quotemem.agent.secrets import (
    ValueKey,
    match_tokens,
    secret_spans,
    span_entries,
    span_values,
    value_if,
)
from quotemem.core import identity
from quotemem.core.forgotten_values import Mark

Part = Mapping[str, Any]
type MessageKey = tuple[str, str, int]
"""A message: its Add's session and request ids and its ordinal."""
type Place = tuple[str, str, int, int, int]
"""A short value's labeled place: session id, request id, ordinal, character start, end."""
GAP: Final = "\x00"
"""What a message's text holds where a part of it is missing (`Message`): no value, label or
token holds it, so nothing is read across it."""


@dataclass(frozen=True)
class ScopeMarks:
    """One user's marked values.

    Attributes:
        user_id: The user.
        long: Each marked long value and its mark.
        short: Each marked short value, its mark and its labeled places.
        digests: Each marked digest the registry cannot open, and its mark.
    """

    user_id: str
    long: Mapping[str, int] = field(default_factory=dict[str, int])
    short: Mapping[str, tuple[int, tuple[Place, ...]]] = field(
        default_factory=dict[str, tuple[int, tuple[Place, ...]]])
    digests: Mapping[str, int] = field(default_factory=dict[str, int])
    exact: ExactValues = field(default_factory=lambda: ExactValues.of(()))

    @classmethod
    def build(cls, user_id: str, long: Mapping[str, int],
              short: Mapping[str, tuple[int, tuple[Place, ...]]],
              digests: Mapping[str, int]) -> ScopeMarks:
        return cls(user_id, dict(long), dict(short), dict(digests), ExactValues.of(long))

    def __bool__(self) -> bool:
        return bool(self.long or self.short or self.digests)

    def mark_of(self, value: str) -> int:
        """The mark of a value (a digest-only one named by its digest)."""
        if value in self.long:
            return self.long[value]
        if value in self.short:
            return self.short[value][0]
        return self.digests.get(value, 0)


def _active(part: Part) -> bool:
    return part.get("state", "active") == "active"


def messages(parts: Iterable[Part]) -> dict[MessageKey, list[Part]]:
    """The active parts by message, each message's parts in byte order. Give it every part
    of a message (all of a scope's, or all of an Add's): a message is read from what it is
    given, never from where its parts end."""
    found: dict[MessageKey, list[Part]] = {}
    for part in parts:
        if _active(part):
            found.setdefault((str(part["session_id"]), str(part["request_id"]),
                              int(part["ordinal"])), []).append(part)
    for message in found.values():
        message.sort(key=lambda part: int(part["byte_start"]))
    return found


def _byte_offsets(text: str) -> list[int]:
    """The UTF-8 offset of each character of ``text`` and of its end."""
    offsets = [0]
    total = 0
    for character in text:
        total += len(character.encode("utf-8", errors="surrogatepass"))
        offsets.append(total)
    return offsets


@dataclass
class Message:
    """One message read as one text: its active parts in byte order, each part's text right
    after the previous one's, and `GAP` before a part that does not start where the
    previous one ends (a part missing between them), so no value is read across bytes the
    message no longer holds. Character and byte positions are mapped part by part.

    Attributes:
        parts: The parts given that are active, in byte order.
        text: The message's text.
        known: How many characters from the text's start stand at their own positions in
            the message: all of them, but where a part is missing before its last part
            (or before its first). A labeled place counts only within them.
    """

    parts: Sequence[Part]
    text: str = field(init=False, default="")
    known: int = field(init=False, default=0)
    _starts: list[int] = field(init=False, default_factory=list[int])
    _offsets: list[list[int]] | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.parts = sorted((part for part in self.parts if _active(part)),
                            key=lambda part: int(part["byte_start"]))
        pieces: list[str] = []
        known: int | None = None
        cursor = end = 0
        for index, part in enumerate(self.parts):
            if int(part["byte_start"]) != end:
                known = cursor if known is None else known
                if index:
                    pieces.append(GAP)
                    cursor += len(GAP)
            self._starts.append(cursor)
            pieces.append(str(part["text"]))
            cursor += len(pieces[-1])
            end = int(part["byte_end"])
        self.text = "".join(pieces)
        self.known = cursor if known is None else known

    @property
    def starts(self) -> list[int]:
        """The characters of `text` at which its second and later parts begin."""
        return self._starts[1:]

    def _part_offsets(self) -> list[list[int]]:
        if self._offsets is None:
            self._offsets = [_byte_offsets(str(part["text"])) for part in self.parts]
        return self._offsets

    def _char(self, byte: int, *, end: bool) -> int:
        """The character at message byte ``byte``: the next one when it falls inside a
        character; in a gap, the next part's first (``end``: the previous part's end)."""
        offsets = self._part_offsets()
        for index, part in enumerate(self.parts):
            low, high = int(part["byte_start"]), int(part["byte_end"])
            if byte < low:
                if end and index:
                    return self._starts[index - 1] + len(offsets[index - 1]) - 1
                return self._starts[index]
            if byte <= high:
                return self._starts[index] + bisect.bisect_left(offsets[index], byte - low)
        return len(self.text)

    def chars_of(self, byte_start: int, byte_end: int) -> tuple[int, int]:
        """The characters of the message bytes ``byte_start..byte_end``."""
        return self._char(byte_start, end=False), self._char(byte_end, end=True)

    def _bytes_of(self, start: int, end: int) -> list[tuple[str, int, int]]:
        """The byte ranges (an Evidence part, message bytes) of the characters
        ``start..end``, part by part (a gap holds none)."""
        offsets = self._part_offsets()
        found: list[tuple[str, int, int]] = []
        for index, part in enumerate(self.parts):
            first = self._starts[index]
            low, high = max(start, first), min(end, first + len(offsets[index]) - 1)
            if low < high:
                base = int(part["byte_start"])
                found.append((str(part["object_id"]), base + offsets[index][low - first],
                              base + offsets[index][high - first]))
        return found

    def withheld(self, start: int, end: int) -> bool:
        """Whether the characters ``start..end`` are all withheld already (no longer
        readable, and filled once their forget's scan passed)."""
        ranges = sorted((int(span["byte_start"]), int(span["byte_end"]))
                        for part in self.parts for span in part.get("withheld_spans") or ())
        for _, low, high in self._bytes_of(start, end):
            for range_start, range_end in ranges:
                if range_start > low:
                    break
                low = max(low, range_end)
            if low < high:
                return False
        return True

    def ranges(self, spans: Iterable[tuple[int, int]]) -> dict[str, list[tuple[int, int]]]:
        """Byte ranges (message coordinates) of character ``spans``, cut to the parts that
        hold them."""
        found: dict[str, list[tuple[int, int]]] = {}
        for start, end in spans:
            for evidence_id, low, high in self._bytes_of(start, end):
                found.setdefault(evidence_id, []).append((low, high))
        return found


def said_before(part: Part) -> Callable[[int], bool]:
    """Whether a stored part's message was said before a mark: ordered at or before the
    mark's millisecond, or timed before it (see the module docstring)."""
    ingested, observed = part.get("ingested_at"), part.get("source_observed_at")

    def before_mark(mark: int) -> bool:
        return type(ingested) is not int or ingested <= mark or (
            type(observed) is int and observed < mark)

    return before_mark


def before(mark: int, received_at: int | None, observed: object) -> bool:
    """Whether a message received at ``received_at`` (None: unknown, read as before) and
    timed ``observed`` was said before a mark."""
    return received_at is None or received_at < mark or (
        type(observed) is int and observed < mark)


def readable(marks: ScopeMarks, key: ValueKey | None, message_key: MessageKey,
             message: Message) -> list[tuple[int, int, str]]:
    """`located` in a stored message, less what it withholds already."""
    return [(start, end, value) for start, end, value
            in located(marks, key, message_key, message.text, message.known)
            if not message.withheld(start, end)]


def located(marks: ScopeMarks, key: ValueKey | None, message: MessageKey | None,
            text: str, known: int | None = None) -> list[tuple[int, int, str]]:
    """Each occurrence of a marked value in ``text``: (character start, end, value; a
    digest-only value is named by its digest). A short value counts only at its labeled
    places in ``message`` (none when None) that lie within its first ``known`` characters
    (`Message.known`; all of ``text`` when None)."""
    found = list(marks.exact.hits(text))
    if message is not None:
        limit = len(text) if known is None else min(known, len(text))
        for value, (_, places) in marks.short.items():
            for session_id, request_id, ordinal, start, end in places:
                if (session_id, request_id, ordinal) == message and end <= limit:
                    found.append((start, end, value))
    if key is not None and marks.digests:
        for start, end in match_tokens(text):
            digest = _digest_of(key, marks.digests, text[start:end])
            if digest is not None:
                found.append((start, end, digest))
    return found


def _digest_of(key: ValueKey, digests: Mapping[str, int], token: str) -> str | None:
    """The digest of the value a token stands for when ``digests`` holds it."""
    hit: list[str] = []

    def known(value: str) -> bool:
        digest = key.digest(value)
        if digest in digests:
            hit.append(digest)
            return True
        return False

    return hit[0] if value_if(token, known) is not None and hit else None


def written(marks: ScopeMarks, key: ValueKey | None, text: str) -> set[str]:
    """The marked values a text a model wrote holds (a statement, a keyword, a name): long
    values by their own characters, short values and digest-only values as whole tokens."""
    found = set(marks.exact.found(text))
    tokens = [text[start:end] for start, end in match_tokens(text)] if (
        marks.short or marks.digests) else []
    for value in marks.short:
        if any(value_if(token, value.__eq__) is not None for token in tokens):
            found.add(value)
    if key is not None and marks.digests:
        for token in tokens:
            digest = _digest_of(key, marks.digests, token)
            if digest is not None:
                found.add(digest)
    return found


@dataclass(frozen=True)
class KeptValues:
    """Every kept value of one user, as a forget's reading finds what it takes
    (``agent.value_sweeps``): each registered value (``every``, its marks unused) and every
    value a detector recognizes (``agent.secrets.secret_spans``).

    A long value is found by its own characters. A short value counts only where it stands
    with its label: at its labeled places (the registry's ``occurrence`` rows) or beside a
    label a detector reads; in what a model wrote for a fact (a statement, a keyword, a
    name) also as a whole word, when the fact quotes a message that said it with its label,
    as `check_fact` counts it. A plain word that a short value spells counts nowhere else.
    """

    every: ScopeMarks
    chat: tuple[str, str] | None = None
    """The command Add of an in-chat sweep, None on the other routes, where the request is no
    message. Its own words cannot authorize a split value."""

    def __call__(self, texts: Sequence[str]) -> set[str]:
        """The values ``texts`` read alone hold: registered long values by their own
        characters, and every value a detector finds (a short one only beside its label)."""
        found: set[str] = set()
        for text in texts:
            found |= self.every.exact.found(text)
            found.update(value for _, value in span_values(text, secret_spans(text)))
        return found

    def written(self, texts: Sequence[str], quoted: Set[MessageKey]) -> set[str]:
        """The values the texts a model wrote for a fact hold (`__call__`), and each
        registered short value they hold as a whole word that one of ``quoted`` (the
        messages the fact quotes) said with its label."""
        found = self(texts)
        shorts = [value for value, (_, places) in self.every.short.items()
                  if value not in found and any(place[:3] in quoted for place in places)]
        if shorts:
            tokens = [text[start:end] for text in texts for start, end in match_tokens(text)]
            found.update(value for value in shorts
                         if any(value_if(token, value.__eq__) is not None for token in tokens))
        return found

    def hits(self, message_key: MessageKey, message: Message) -> list[tuple[int, int, str]]:
        """Each occurrence of a value in one message read as one text (`Message`):
        (character start, end, value) of each registered value (`located`) and of each
        value a detector finds in the whole message."""
        text = message.text
        return [*located(self.every, None, message_key, text, message.known),
                *((start, end, value)
                  for _, value, start, end in span_entries(text, secret_spans(text)))]

    def located(self, message_key: MessageKey, message: Message,
                spans: Iterable[tuple[int, int]], *, withheld: bool = False,
                hits: Sequence[tuple[int, int, str]] | None = None,
                require_coverage: bool = False) -> set[tuple[int, int, str]]:
        """Each occurrence (`hits`) of a whole value that crosses a span, for discovery. For a
        final sweep require full coverage by the union of the character ``spans`` in one
        message. Without ``withheld``, an occurrence all of whose characters the message
        withholds already counts no more."""
        wanted = merge_spans(spans)
        if not wanted:
            return set()
        return {(start, end, value) for start, end, value in (
                    self.hits(message_key, message) if hits is None else hits)
                if any((low <= start and end <= high if require_coverage
                        else start < high and low < end) for low, high in wanted)
                and (withheld or not message.withheld(start, end))}

    def split_values(self, key: MessageKey, message: Message,
                     spans: Sequence[tuple[int, int]]) -> set[str]:
        """A withheld sentence may end at a storage boundary inside a labeled value, or at the
        last word before one ("Quokka" of "Quokka-", whose mark stays).
        Recover only the registered occurrence that the detector identifies in both the
        intact message and that sentence's own context. Never infer a value by prefix."""
        if key[:2] == self.chat:
            return set()
        text = message.text
        cuts = [(lo, hi) for lo, hi in spans if hi < message.known and any(
            hi <= start and not any(c.isalnum() for c in text[hi:start])
            for start in message.starts)]
        if not cuts:
            return set()
        registered = located(self.every, None, key, text, message.known)
        found: set[str] = set()
        for start, end, value in registered:
            for low, high in cuts:
                if not (low < start < high < end <= message.known
                        and any(c.isalnum() for c in text[low:start])
                        and message.withheld(low, high)):
                    continue
                context = text[low:end]
                if (any((start, end, value) == (a, b, v)
                        for _, v, a, b in span_entries(text, secret_spans(text)))
                        and any((start - low, end - low, value) == (a, b, v)
                                for _, v, a, b in span_entries(context, secret_spans(context)))):
                    found.add(value)
        return found


@dataclass(frozen=True)
class FactCheck:
    """What one written fact holds of the marked values (`check_fact`).

    Attributes:
        holds: It holds a value said before its mark.
        withheld: The byte ranges of its quoted Evidence that hold such a value.
        said_after: The values its quotes hold, said after their marks.
    """

    holds: bool
    withheld: Mapping[str, list[tuple[int, int]]]
    said_after: frozenset[str]


def check_fact(marks: ScopeMarks, key: ValueKey | None, texts: Sequence[str],
               quotes: Sequence[tuple[Part, int, int]], parts: Sequence[Part]) -> FactCheck:
    """Whether a fact (or a memory) holds a marked value said before its mark: a quote of
    it holds one on a part said before the mark, or a text it wrote holds one that no quote
    of it holds on a part said after the mark (it came from what was said before: a quote,
    or what the model read). ``parts`` are every part of the messages its quotes cite, each
    message read as one text (`Message`)."""
    by_message = {message: Message(found) for message, found in messages(parts).items()}
    holds = False
    withheld: dict[str, list[tuple[int, int]]] = {}
    after: set[str] = set()
    befores: dict[MessageKey, Callable[[int], bool]] = {}
    for part, byte_start, byte_end in quotes:
        message_key = (str(part["session_id"]), str(part["request_id"]), int(part["ordinal"]))
        message = by_message.get(message_key)
        if message is None:
            message = by_message[message_key] = Message([part])
        low, high = message.chars_of(byte_start, byte_end)
        earlier = befores.setdefault(message_key, said_before(part))
        for start, end, value in readable(marks, key, message_key, message):
            if start >= high or end <= low:
                continue
            if earlier(marks.mark_of(value)):
                holds = True
                for evidence_id, ranges in message.ranges([(start, end)]).items():
                    withheld.setdefault(evidence_id, []).extend(ranges)
            else:
                after.add(value)
    for text in texts:
        for value in written(marks, key, text) - after:
            if value in marks.short:
                # A short value counts where its quotes said it with its label before.
                mark, places = marks.short[value]
                if any(place[:3] in befores and befores[place[:3]](mark) for place in places):
                    holds = True
            else:
                holds = True
    return FactCheck(holds, withheld, frozenset(after))


@dataclass(frozen=True)
class Places:
    """Where a user's stored messages hold the marked values (`value_places`).

    Attributes:
        before: The byte ranges (an Evidence part, message bytes) of each readable
            occurrence said before its value's mark.
        after: How many readable occurrences were said after their marks.
        unlabeled: How many places of the messages said before a mark hold a marked short
            value's characters outside its labeled places and outside ``before``: a plain
            substring search of the value over every decoded view
            (``exact_values.views``), inside other words too, less what is withheld.
    """

    before: tuple[tuple[str, int, int], ...] = ()
    after: int = 0
    unlabeled: int = 0


def value_places(marks: ScopeMarks, key: ValueKey | None,
                 found: Mapping[MessageKey, Message]) -> Places:
    """Where the messages ``found`` (every message of the user's active Evidence, each read
    as one text) hold a marked value (`readable`): what a sweep withholds, and what its look
    again counts (the same rules, so the two cannot disagree)."""
    before: list[tuple[str, int, int]] = []
    after = unlabeled = 0
    shorts = ExactValues.of(marks.short)
    for message_key, message in found.items():
        if not message.parts:
            continue
        earlier = said_before(message.parts[0])
        spans: list[tuple[int, int]] = []
        for start, end, value in readable(marks, key, message_key, message):
            if earlier(marks.mark_of(value)):
                spans.append((start, end))
            else:
                after += 1
        for evidence_id, ranges in message.ranges(spans).items():
            before.extend((evidence_id, start, end) for start, end in ranges)
        if shorts:
            taken = merge_spans(spans)
            for start, end, value in shorts.hits(message.text):
                if not earlier(marks.short[value][0]) or message.withheld(start, end) or any(
                        low <= start and end <= high for low, high in taken):
                    continue
                unlabeled += 1
    return Places(tuple(before), after, unlabeled)


@dataclass
class MarkedValues:
    """The port (see the module docstring).

    Args:
        key: The registry's digest key (for values held by digest alone).
        words: Where a value stands in a text of a scope that a forget may not leave
            (``Privacy.left_marks``); nowhere without it.
    """

    key: ValueKey | None = None
    words: Callable[[str, str], Sequence[Mark]] | None = None
    _scopes: dict[str, ScopeMarks] = field(default_factory=dict[str, ScopeMarks])
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # Publication ------------------------------------------------------------------------
    def publish(self, marks: ScopeMarks) -> None:
        """Replace one user's marks (the caller holds the Writer mutex)."""
        scope = identity.scope_id("user", marks.user_id)
        with self._lock:
            scopes = dict(self._scopes)
            if marks:
                scopes[scope] = marks
            else:
                scopes.pop(scope, None)
            self._scopes = scopes

    def load(self, every: Iterable[ScopeMarks]) -> None:
        """Every user's marks at once (before the store serves)."""
        with self._lock:
            self._scopes = {identity.scope_id("user", marks.user_id): marks
                            for marks in every if marks}

    def of(self, user_id: str) -> ScopeMarks | None:
        return self._scopes.get(identity.scope_id("user", user_id))

    # The port ---------------------------------------------------------------------------
    def active(self, scope_id: str) -> bool:
        return scope_id in self._scopes

    def evidence(self, scope_id: str, received_at: int | None,
                 rows: Sequence[Part]) -> dict[str, list[tuple[int, int]]]:
        marks = self._scopes.get(scope_id)
        if marks is None:
            return {}
        found: dict[str, list[tuple[int, int]]] = {}
        for message_key, parts in messages(rows).items():
            message = Message(parts)
            observed = parts[0].get("source_observed_at")
            spans = [(start, end) for start, end, value
                     in located(marks, self.key, message_key, message.text, message.known)
                     if before(marks.mark_of(value), received_at, observed)]
            for evidence_id, ranges in message.ranges(spans).items():
                found.setdefault(evidence_id, []).extend(ranges)
        return found

    def fact(self, scope_id: str, texts: Sequence[str],
             quotes: Sequence[tuple[Part, int, int]], parts: Sequence[Part],
             ) -> tuple[bool, dict[str, list[tuple[int, int]]]]:
        marks = self._scopes.get(scope_id)
        if marks is None:
            return False, {}
        checked = check_fact(marks, self.key, texts, quotes, parts)
        return checked.holds, dict(checked.withheld)

    def left_marks(self, scope_id: str, text: str) -> Sequence[Mark]:
        return () if self.words is None else self.words(scope_id, text)
