"""What a forget request can reach: what was told before the sentence that asks."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.relearn import witnessed
from quotemem.core.run_inputs import MESSAGE_ROLE_USER


@dataclass(frozen=True, slots=True)
class Spot:
    """Where an Add asks: a message of it and the command's own bytes there."""

    ordinal: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _Part:
    """One stored part of the Add that asks."""

    evidence_id: str
    ordinal: int
    start: int
    end: int
    by_user: bool


@dataclass(frozen=True, slots=True)
class Reach:
    """The sources told before a request, each with the first byte told after it.

    Sources are in the order (date, receipt, message ordinal, position in the message). The
    messages of a session often share one date, so equal dates are in the order the store
    received them, and an Add's own messages are in their order in it. A source without a
    date, or with a later one than its receipt, was told when it was received.
    """

    told: Mapping[str, int]
    replies: frozenset[str] = frozenset()
    """Later parts no user wrote: only a user can tell a fact again."""
    commands: frozenset[tuple[str, int, int]] = frozenset()
    """The bytes of the Add's own commands, which tell nothing."""
    about: frozenset[str] | None = None
    """The sources one of which a memory must rest on, when the request asks about them alone."""
    _own: tuple[_Part, ...] = ()
    _spots: Sequence[Spot] = ()

    @classmethod
    def of_late_add(cls, rows: Iterable[Mapping[str, Any]], before: int) -> Reach:
        """A replayed request reaches only the older sources of the one Add in ``rows``."""
        return cls({row["object_id"]: row["byte_end"] for row in rows
                    if row["ingested_at"] >= before and (witnessed(row) or before) <= before and (
                        row["source_observed_at"] is None or row["source_observed_at"] < before)})

    @classmethod
    def of_request(cls, rows: Iterable[Mapping[str, Any]], before: int,
                   add: tuple[str, str] | None, spots: Sequence[Spot],
                   about: tuple[str, str] | None = None) -> Reach:
        """What the Add ``add`` (session, request), dated ``before``, reaches.

        Args:
            rows: The scope's Evidence.
            before: The date of the message that asks.
            add: The Add that asks; None for one without stored messages.
            spots: Where it asks.
            about: The one Add it is carried out on; None for all of them.
        """
        own: list[_Part] = []
        only: set[str] = set()
        others: list[Mapping[str, Any]] = []
        received: int | None = None
        arrived: int | None = None
        seen: int | None = None
        for row in rows:
            if (row["session_id"], row["request_id"]) == about:
                only.add(row["object_id"])
            if add is None or (row["session_id"], row["request_id"]) != add:
                others.append(row)
                continue
            own.append(_Part(row["object_id"], row["ordinal"], row["byte_start"],
                             row["byte_end"], row["role"] == MESSAGE_ROLE_USER))
            received = min(row["ingested_commit_seq"], received or row["ingested_commit_seq"])
            arrived = row["ingested_at"]
            if row["role"] == MESSAGE_ROLE_USER:
                seen = witnessed(row)
        told: dict[str, int] = {}
        replies: set[str] = set()
        for row in others:
            date, stored = row["source_observed_at"], row["ingested_at"]
            date = stored if date is None else min(date, stored)
            first = received is None or row["ingested_commit_seq"] < received
            earlier = date < before or date == before and first
            # A lower bound orders only what had already arrived by that write.
            if first and seen is not None and stored < seen:
                earlier = True
            if arrived is not None and (witnessed(row) or arrived) > arrived:
                earlier = False
            if earlier:
                told[row["object_id"]] = row["byte_end"]
            elif row["role"] != MESSAGE_ROLE_USER:
                replies.add(row["object_id"])
        commands = frozenset(
            (part.evidence_id, max(part.start, spot.start), min(part.end, spot.end))
            for spot in spots for part in own
            if part.ordinal == spot.ordinal and part.start < spot.end and spot.start < part.end)
        return cls(told, frozenset(replies), commands, None if about is None else frozenset(only),
                   tuple(own), spots).asking(lambda _: False)

    def asking(self, mine: Callable[[Spot], bool]) -> Reach:
        """The reach of the Add's requests made at these spots, or of its first request.

        A joint plan reaches only the common past of its requests.
        """
        if not self._own:
            return self
        spots = [spot for spot in self._spots if mine(spot)] or self._spots
        # A request nobody located is its Add's first user message as a whole.
        ordinal, end = min(((spot.ordinal, spot.end) for spot in spots), default=min(
            ((part.ordinal, part.end) for part in self._own if part.by_user), default=(0, 0)))
        told, replies = dict(self.told), set(self.replies)
        for part in self._own:
            told.pop(part.evidence_id, None)
            replies.discard(part.evidence_id)
            stop = (part.end if part.ordinal < ordinal else
                    min(part.end, end) if part.ordinal == ordinal else part.start)
            if stop > part.start:
                told[part.evidence_id] = stop
            elif not part.by_user:
                replies.add(part.evidence_id)
        return replace(self, told=told, replies=frozenset(replies))

    def before(self, span: QuoteSpanV1) -> bool:
        """Whether the request came after these bytes were told."""
        return span.byte_start < self.told.get(span.evidence_id, 0)

    def allows(self, span: QuoteSpanV1) -> bool:
        """Whether withholding these bytes takes nothing the user told after the request."""
        return (self.before(span) or span.evidence_id in self.replies or any(
            span.evidence_id == source and start <= span.byte_start < end
            for source, start, end in self.commands))

    def eligible(self, quotes: Sequence[QuoteSpanV1]) -> bool:
        """Whether a memory can be meant: told before the request, and not again after it."""
        return all(map(self.allows, quotes)) and any(
            self.before(span) for span in quotes
            if self.about is None or span.evidence_id in self.about)

    def with_commands(self, spans: Iterable[QuoteSpanV1]) -> Reach:
        return replace(self, commands=self.commands | {
            (span.evidence_id, span.byte_start, span.byte_end) for span in spans})

    def part(self, row: dict[str, Any]) -> dict[str, Any] | None:
        """An Evidence row as far as the request reaches it; None for one told after it."""
        stop = self.told.get(row["object_id"], 0)
        if stop <= row["byte_start"]:
            return None
        if stop >= row["byte_end"]:
            return row
        kept = row["text"].encode("utf-8")[:stop - row["byte_start"]].decode("utf-8", "ignore")
        return {**row, "text": kept, "byte_end": row["byte_start"] + len(kept.encode("utf-8")),
                "withheld_spans": [{**span, "byte_end": min(span["byte_end"], stop)}
                                   for span in row["withheld_spans"] if span["byte_start"] < stop]}
