"""What a person typed in a request to forget, while the store keeps marks for values.

With the setting "Privacy data" off a message is stored with a mark in place of each value, so
the read of a chat message (``POST /memory/forget/read``), its keys and its places are those of
the marked message, and the Add of the turn finds them again. The values stored before are found
only by what was typed. A value that the user's stored text still holds therefore reaches the
read as typed (``agent.privacy.Rules.stated``); the read works on the marks (`TypedWords.shown`),
and the prepare that comes with the key of a request plans it as typed (`TypedWords.reading`).

Between the two the typed message waits in this process alone, sealed (`TypedReads`). So does the
last message of each conversation that holds a value: "forget that" asks for what it said, and a
plugin sends it with the next one as the plugin keeps it, in marks. After a restart the request
is planned by its marked words: by its meaning, as for a value the store does not hold.
"""

from __future__ import annotations

import json
import threading
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

from quotemem.core.forgotten_values import Mark, marked

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import ReadQuote, ReadRequest
    from quotemem.store.withheld_bytes import WithheldSeal

MAX_TYPED_READS: Final = 1024
"""How many of these wait in one process; the oldest goes first."""


class TypedWords:
    """A message as typed, and as the store keeps it.

    Attributes:
        typed: The message with the values its user's stored text still holds.
        marks: Where each stands in it.
        shown: The message with each mark in its place.
    """

    def __init__(self, typed: str, marks: Sequence[Mark]) -> None:
        self.typed, self.marks, self.shown = typed, tuple(marks), marked(typed, marks)
        self._starts, self._ends = list[int](), list[int]()
        """The bytes of ``shown`` at which its marks begin and end."""
        self._values: list[tuple[int, int]] = []
        gone = cursor = byte = 0
        for start, end, mark in marks:
            byte += len(typed[cursor:start].encode())
            value, cursor = len(typed[start:end].encode()), end
            self._values.append((byte, byte + value))
            self._starts.append(byte - gone)
            self._ends.append(byte - gone + len(mark.encode()))
            byte += value
            gone += value - len(mark.encode())

    def place(self, start: int, end: int) -> tuple[int, int]:
        """The bytes of ``typed`` that stand at these bytes of ``shown``. A mark stands for its
        whole value, also where only a part of it is asked for."""
        def moved(at: int, *, high: bool) -> int:
            passed = bisect_right(self._ends, at)
            if passed < len(self._starts) and self._starts[passed] < at:
                return self._values[passed][high]
            return at if not passed else at - self._ends[passed - 1] + self._values[passed - 1][1]

        return moved(start, high=False), moved(end, high=True)

    def quote(self, quote: ReadQuote) -> ReadQuote:
        """A quote of ``shown`` as a quote of ``typed``."""
        start, end = self.place(quote.byte_start, quote.byte_end)
        return replace(quote, byte_start=start, byte_end=end,
                       text=self.typed.encode()[start:end].decode())

    def names_value(self, reading: ReadRequest, previous: TypedWords) -> bool:
        """Whether a request read in ``shown`` asks for a value."""
        return self.reading(reading, previous).statement != " ".join(
            quote.text for quote in reading.asked)

    def reading(self, reading: ReadRequest, previous: TypedWords) -> ReadRequest:
        """A request read in ``shown`` as read in ``typed``, with the message before it."""
        def quoted(quote: ReadQuote) -> ReadQuote:
            return (self if quote.source == "message" else previous).quote(quote)

        sentence, asked = self.quote(reading.sentence), tuple(map(quoted, reading.asked))
        return replace(
            reading, end=len(sentence.text), sentence=sentence, asked=asked,
            statement=" ".join(quote.text for quote in asked),
            scope=tuple(map(quoted, reading.scope)),
            replacement=None if reading.replacement is None else quoted(reading.replacement),
            target=None if reading.target is None else self.place(
                reading.target, reading.target)[0],
            siblings=tuple(self.place(*place) for place in reading.siblings),
            again=tuple(self.place(*place) for place in reading.again))


@dataclass(frozen=True, slots=True)
class _Waiting:
    sealed: str = field(repr=False)
    marks: tuple[tuple[Mark, ...], tuple[Mark, ...]]
    expires_at: int


class TypedReads:
    """The typed messages of requests that were read and not prepared yet, by request key, and
    the last typed message of a conversation, by its session."""

    def __init__(self, seal: Callable[[], WithheldSeal], clock: Callable[[], int],
                 ttl_ms: int) -> None:
        self._seal, self._clock, self._ttl_ms = seal, clock, ttl_ms
        self._lock = threading.Lock()
        self._reads: OrderedDict[str, _Waiting] = OrderedDict()

    def keep(self, scope_id: str, key: str, words: TypedWords, previous: TypedWords) -> None:
        """Keep the message a request was read in, and the message before it."""
        kept = _Waiting(self._seal().seal_words(scope_id, f"typed:{key}", json.dumps(
            [words.typed, previous.typed])), (words.marks, previous.marks),
            self._clock() + self._ttl_ms)
        with self._lock:
            self._reads[key] = kept
            self._reads.move_to_end(key)
            while len(self._reads) > MAX_TYPED_READS or next(
                    iter(self._reads.values())).expires_at <= self._clock():
                self._reads.popitem(last=False)

    def before(self, scope_id: str, session: str, said: TypedWords,
               previous: TypedWords) -> TypedWords:
        """The message before ``said`` in a conversation, as typed also where ``previous`` has
        it in marks: as it was read last. ``said`` is what the next message follows."""
        key = f"session:{scope_id}:{session}"
        kept = None if previous.marks else self.of(scope_id, key)
        if said.marks:
            self.keep(scope_id, key, said, TypedWords("", ()))
        return kept[0] if kept is not None and kept[0].shown == previous.shown else previous

    def of(self, scope_id: str, key: str) -> tuple[TypedWords, TypedWords] | None:
        """The message a key's request was read in and the one before it, while they wait."""
        with self._lock:
            kept = self._reads.get(key)
        if kept is None or self._clock() >= kept.expires_at:
            return None
        texts = json.loads(self._seal().open_words(scope_id, f"typed:{key}", kept.sealed))
        return TypedWords(texts[0], kept.marks[0]), TypedWords(texts[1], kept.marks[1])
