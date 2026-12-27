"""What a person typed in a request to forget, while the store keeps marks for values.

With the setting "Privacy data" off a message is stored with a mark in place of each value, so
the read of a chat message (``POST /memory/forget/read``), its keys and its places are those of
the marked message, and the Add of the turn finds them again. The values stored before are found
only by what was typed. A value that the user's stored text still holds therefore reaches the
read as typed (``agent.privacy.Rules.stated``); the read works on the marks (`TypedWords.shown`),
and the prepare that comes with the key of a request plans it as typed (`TypedWords.reading`).

Between the two the typed message waits in this process alone, sealed (`TypedReads`).
The turn ledger keeps a keyed comparison for the chat and for each turn quoting a marked
message. Its comparison can identify the words that survive from the original read.
"""

from __future__ import annotations

import json
import threading
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain
from typing import TYPE_CHECKING, Final

from quotemem.agent.value_port import Message, messages
from quotemem.core.forgotten_values import Mark, marked
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.privacy_rule import contacts
from quotemem.core.privacy_words import MARKS
from quotemem.service.forget_sequence import registered_user
from quotemem.store.forget_ledger import (
    ForgetTurnRequestsV1,
    MarkedPlaceV1,
    PreviousWordsV1,
    ledger_of,
)

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.service.forget_hooks import ReadQuote, ReadRequest
    from quotemem.store.read_model import StoreReadModel
    from quotemem.store.withheld_bytes import WithheldSeal
    from quotemem.store.writer import Writer

MAX_TYPED_READS: Final = 1024
"""How many of these wait in one process; the oldest goes first."""


type Bind = Callable[[str, object], ContentBindingDigest]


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

    @property
    def has_mark(self) -> bool:
        """A typed value, its replacement or a literal mark."""
        return bool(self.marks) or any(mark in self.shown for mark in MARKS.values())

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

    def comparison(self, bind: Bind, origin: ContentBindingDigest, seq: int) -> PreviousWordsV1:
        """Bind all the marks to the same wording without keeping any value."""
        whole = bind("forget-previous-words", [origin, seq, self.typed])
        return PreviousWordsV1(origin=origin, through_seq=seq, whole=whole, places=[
            MarkedPlaceV1(byte_start=at, binding=bind(
                "forget-previous-value", [whole, self.typed[start:end]]))
            for at, (start, end, _) in zip(self._starts, self.marks, strict=True)])

    def recover(self, texts: Iterable[str], read: Callable[[str], TypedWords],
                bind: Bind, prior: PreviousWordsV1) -> TypedWords:
        """The values may survive in separate messages. Require the complete original."""
        missing = {place.binding for place in prior.places}
        found: dict[ContentBindingDigest, tuple[bytes, bytes]] = {}
        contacts_only = MARKS["secret"] not in self.shown
        for text in texts:
            if contacts_only and not contacts(text):
                continue
            for start, end, mark in read(text).marks:
                value = text[start:end]
                binding = bind("forget-previous-value", [prior.whole, value])
                if binding in missing:
                    missing.remove(binding)
                    found[binding] = mark.encode(), value.encode()
            if not missing:
                break
        if missing:
            return self
        message = self.shown.encode()
        for place in reversed(prior.places):
            at = place.byte_start
            raw, replacement = found[place.binding]
            if not message.startswith(raw, at):
                return self
            message = message[:at] + replacement + message[at + len(raw):]
        typed = message.decode()
        if bind("forget-previous-words", [prior.origin, prior.through_seq, typed]) != prior.whole:
            return self
        words = read(typed)
        return words if words.shown == self.shown else self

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
        elif said.has_mark:
            with self._lock:
                self._reads.pop(key, None)
        return kept[0] if kept is not None and kept[0].shown == previous.shown else previous

    def previous(
        self, writer: Writer, scope: ScopeV1, session: str, said: TypedWords, before: TypedWords,
        turn_key: str, previous_key: str | None,
    ) -> PreviousWordsV1 | None:
        """Capture the previous comparison before another message can replace it."""
        save, look = said.has_mark, not before.marks and before.has_mark
        if writer.forgotten_values is None or not (save or look):
            return None
        owner = scope.scope_id
        slot = writer.bind_content("forget-previous-chat", [owner, session])
        ledger = ledger_of(writer, self._clock)

        def origin(key: str) -> ContentBindingDigest:
            return writer.bind_content("forget-previous-turn", [slot, key])

        with writer.write_scope():
            if registered_user(writer, owner) is None:
                return None
            stored = ledger.turn(owner, slot)
            if save and (said.marks or stored is not None):
                # An unknown value or a literal mark supersedes the preceding value.
                current = said.comparison(writer.bind_content, origin(turn_key),
                                          writer.get_counter("commit_seq")) if said.marks else None
                digest = current.whole if current else slot
                ledger.keep_turn(owner, slot, ForgetTurnRequestsV1(
                    context=digest, requests=[], previous=current))
                if current:
                    epoch = writer.get_counter(f"erase_epoch:{owner}")
                    self.before(owner, f"{epoch}:{digest}", said, TypedWords("", ()))
        if not look or stored is None or stored.previous is None:
            return None
        if previous_key is not None and (
                not previous_key or origin(previous_key) != stored.previous.origin):
            return None
        return stored.previous

    def restore(
        self, writer: Writer, publisher: StoreReadModel, scope: ScopeV1,
        prior: PreviousWordsV1 | None, before: TypedWords,
    ) -> TypedWords:
        """A quoted mark at prepare time needs the turn's original, still active source."""
        owner, port = scope.scope_id, writer.forgotten_values
        if prior is None or port is None or before.marks or not before.has_mark:
            return before
        with writer.write_scope():
            epoch = writer.get_counter(f"erase_epoch:{owner}")
            cached = self.before(owner, f"{epoch}:{prior.whole}", TypedWords("", ()), before)
            if cached.marks:
                return cached
            rows = writer.scope_messages().read(writer, scope.scope_kind, owner)
            parts = messages(row for row in rows if row["ingested_commit_seq"] <= prior.through_seq)
        texts = chain((Message(group).text for group in parts.values()),
                      publisher.active_statements(scope, lambda _: True,
                                                  through_seq=prior.through_seq))
        found = before.recover(texts, lambda text: TypedWords(text, port.left_marks(owner, text)),
                               writer.bind_content, prior)
        with writer.write_scope():
            return found if writer.get_counter(f"erase_epoch:{owner}") == epoch else before

    def of(self, scope_id: str, key: str) -> tuple[TypedWords, TypedWords] | None:
        """The message a key's request was read in and the one before it, while they wait."""
        with self._lock:
            kept = self._reads.get(key)
        if kept is None or self._clock() >= kept.expires_at:
            return None
        texts = json.loads(self._seal().open_words(scope_id, f"typed:{key}", kept.sealed))
        return TypedWords(texts[0], kept.marks[0]), TypedWords(texts[1], kept.marks[1])
