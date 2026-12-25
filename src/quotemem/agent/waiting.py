"""What the service tells a person about saved messages whose memories are not made yet.

There are two cases, and a reader must be able to tell them apart:

- the messages of one save could not be read, for a reason of their own. They were set aside
  (``store.set_aside``) and are read again by themselves; the saves behind them go on. That
  later ones are stored is said only once one was;
- the model provider is out, or the day's spending cap holds the calls back. Every save of the
  user waits in its order and goes on by itself when that is over.

What a deletion or a forget took waits no more, though its record stays until its next turn.

`waiting_adds` finds both for ``/agent/status`` (``waiting``, and the count
``adds.waiting``), and `told` is the same entry for the answer of one Add
(``agent.waiting``). Nothing here holds a word a user said.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final

from quotemem.core.errors import QuoteMemError
from quotemem.core.log_words import model_failure
from quotemem.core.query import ScopeV1
from quotemem.store.add_outcome import (
    later_add_read,
    waiting_value,
    words_left,
    words_taken_since,
)
from quotemem.store.indexed import MAX_PAGE_SIZE
from quotemem.store.owner_pause import current_pause

if TYPE_CHECKING:
    from quotemem.core.add_outcome import AddWaitingV1
    from quotemem.store.writer import Writer

WHY: Final = {
    "rate_limited": "The model provider refuses: too many requests, or its quota is used up.",
    "server_error": "The model provider has an error of its own.",
    "timeout": "The model provider does not answer in time.",
    "client_error": "The model provider refuses the request. Check its key and model in Settings.",
    "unavailable": "The model provider cannot be reached. Check the internet connection and its "
                   "address in Settings.",
    "reply_unusable": "The model's reply could not be used. Another model may help.",
    "spend_cap_reached": "Today's spending cap is reached. Adds resume after the daily reset, or "
                         "when you raise the cap.",
    "unknown": "Something failed inside QuoteMem while it read them.",
}
"""One sentence for each reason; the console has the same words (``fault.why.*``)."""


@dataclass(frozen=True, slots=True)
class Waiting:
    """Saves that wait for one reason.

    Attributes:
        saves: How many.
        since_ms: When the first of them began to wait.
        why: The reason, a key of `WHY`.
        held: Whether every later save of the user waits too.
        later_stored: Whether a save sent after all of them was stored.
    """

    saves: int
    since_ms: int
    why: str
    held: bool = False
    later_stored: bool = False

    def report(self) -> dict[str, object]:
        """The entry with its English sentence (``line``)."""
        since = datetime.fromtimestamp(self.since_ms / 1000).strftime("%Y-%m-%d %H:%M")
        who = "1 save waits" if self.saves == 1 else f"{self.saves} saves wait"
        then = ("The messages are kept, and so are those of later saves. They go on by "
                "themselves when that is over." if self.held else
                "The messages are kept and are read again by themselves."
                f"{' Later saves are stored.' if self.later_stored else ''}")
        return {"saves": self.saves, "since_ms": self.since_ms, "why": self.why,
                "held": self.held, "later_stored": self.later_stored,
                "line": f"{who} for memories since {since}. {WHY[self.why]} {then}"}


def why(error_class: str | None, status: int | None) -> str:
    """The key of `WHY` for a provider's failure; ``unknown`` when none stopped the save."""
    if error_class is None:
        return "unknown"
    word = model_failure(error_class, status)
    return "reply_unusable" if word == "schema_invalid" else word


def told(writer: Writer, scope: ScopeV1, record: AddWaitingV1) -> dict[str, object] | None:
    """What the answer of a save says while its messages wait to be read again; None once
    nothing of them is left to read."""
    if _taken(writer, scope, record):
        return None
    return Waiting(1, record.since, why(record.error_class, record.status)).report()


def _taken(writer: Writer, scope: ScopeV1, record: AddWaitingV1) -> bool:
    """Whether nothing waits: all of it was read and its memories show (what they tell is
    still to be checked), or a deletion or a forget took every word of it."""
    if not record.evidence_ids:
        # What the owner learned shows once it ended.
        owner = writer.get_row("run", record.owner_run_id or "")
        return owner is None or owner["status"] == "succeeded"
    return words_taken_since(
        writer, scope.scope_id, record.since) and not words_left(writer, record)


def _aside(writer: Writer) -> dict[str, list[AddWaitingV1]]:
    """The messages set aside, by scope."""
    reader = writer.indexed_reader()
    found: dict[str, list[AddWaitingV1]] = {}
    after: str | None = None
    while rows := reader.waiting_adds(after=after):
        for row in rows:
            scope, record = row["key"].split(":")[1], waiting_value(row)
            if not _taken(writer, ScopeV1(scope_kind="user", scope_id=scope), record):
                found.setdefault(scope, []).append(record)
        after = rows[-1]["key"]
    return found


def _later_read(writer: Writer, scope: str, since: int) -> bool:
    """`later_add_read`; no when a deletion takes its records meanwhile."""
    try:
        return later_add_read(writer, ScopeV1(scope_kind="user", scope_id=scope), since)
    except QuoteMemError:
        return False


def waiting_adds(
    writer: Writer, owners: Iterable[tuple[str, str]], *, capped: bool = False,
) -> list[Waiting]:
    """The saves that wait, at most one entry for each of the two cases; the reason of an
    entry is that of its newest failure.

    Args:
        writer: The sole Writer, read outside its mutex.
        owners: The scope and the owner Run of every active Add owner.
        capped: The day's spending cap is reached, so the service itself refuses the calls.
    """
    aside = _aside(writer)
    # Of each case, when each of its saves began to wait and why.
    passed = [(item.since, why(item.error_class, item.status))
              for records in aside.values() for item in records]
    held: list[tuple[int, str]] = []
    # When the last save of each user that others went past began to wait.
    newest = {scope: max(item.since for item in records) for scope, records in aside.items()}
    # An outage stops a save once it is ordered (its owner is paused) or before, while its
    # words are prepared for search (the queue then says why).
    stopped: dict[str, str] = {}

    def stop(error_class: str | None, status: int | None) -> str:
        reason = why(error_class, status)
        # A call the cap holds back fails as one that a provider limits.
        return "spend_cap_reached" if capped and reason == "rate_limited" else reason

    for refusal in writer.add_admission.refusals():
        if refusal.passed:
            passed.append((refusal.received_at, why(refusal.error_class, refusal.status)))
            newest[refusal.scope_id] = max(
                refusal.received_at, newest.get(refusal.scope_id, 0))
        else:
            stopped[refusal.scope_id] = stop(refusal.error_class, refusal.status)
    # A message set aside that is being read again is counted once, as set aside.
    again = {item.owner_run_id for records in aside.values() for item in records}
    for scope, owner_run_id in owners:
        pause, owner = current_pause(writer, owner_run_id), writer.get_row("run", owner_run_id)
        if pause is not None and owner is not None and owner_run_id not in again:
            stopped[scope] = stop(pause.error_class, pause.status)
            held.append((owner["created_at"], stopped[scope]))
    for scope, reason in stopped.items():
        held.extend((received, reason) for received in saved_adds(writer, scope))
    later = all(scope not in stopped and _later_read(writer, scope, since)
                for scope, since in newest.items())
    return [
        Waiting(len(saves), min(since for since, _ in saves), max(saves)[1], waits,
                later and not waits)
        for saves, waits in ((passed, False), (held, True)) if saves]


def saved_adds(writer: Writer, scope: str) -> list[int]:
    """When each save of the scope was received that has no place in the order yet."""
    ids = writer.indexed_reader().inputless_adds_of("user", scope, limit=MAX_PAGE_SIZE)
    return [row["created_at"] for run_id in ids
            if (row := writer.get_row("run", run_id)) is not None]
