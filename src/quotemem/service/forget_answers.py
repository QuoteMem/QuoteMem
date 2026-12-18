"""One chat message against the open question of its conversation.

A question is stored with its request (``forget.request_record``): the numbered lines, what
each would change, when it was shown and how long it waits. The next message a person says in
that conversation can answer it. It can only pick from the stored lines: this module searches
nothing, judges no memory of its own and writes nothing. `ForgetCore.answer` makes the pick
and carries it out through the record's consent.

Only a turn that can be an answer is one: a live message of the person, the only one of its
Add, with no client tag, speaker or participant of its own. A question that did not wait in
this conversation's chat, was answered, or ran out takes nothing.

Every other live message of the person ends the question and is ordinary talk, so a question
never waits past the next message for a bare number. A message of an import, a tagged turn
(its client answers through its own read) and the assistant's text are no next message of this
chat: they neither answer nor end anything.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from quotemem.core.forget_choice import parse_choice
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.service.forget_core import At

if TYPE_CHECKING:
    from quotemem.api.memory_forget import MemoryForgetStatementPrepareRequestV1
    from quotemem.core.query import ScopeV1
    from quotemem.decide.typed_call import Bind, Send
    from quotemem.forget.request_record import ForgetRequestV1, UnitV1
    from quotemem.forget.seams import Outcome, Records
    from quotemem.ingestion.boundary import AddMessageV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_core import ForgetCore


UNATTENDED_ENV: Final = "QUOTEMEM_UNATTENDED"
"""``1`` says for a whole server that nobody reads its answers; ``0`` or nothing, that each
request tells."""


@contextmanager
def nobody_answers() -> Iterator[None]:
    """Run a server whose answers nobody reads: the benchmark service. ``QUOTEMEM_UNATTENDED``
    set by whoever starts it wins, ``0`` too."""
    if UNATTENDED_ENV in os.environ:
        yield
        return
    os.environ[UNATTENDED_ENV] = "1"
    try:
        yield
    finally:
        os.environ.pop(UNATTENDED_ENV, None)


LATE_MS: Final = 30 * 86_400_000
"""How far from its receipt a message's own date may lie for its sender still to be there. A
plugin that was offline keeps an undelivered message 7 days and can be set to at most 30, so
none that catches up is taken for an old conversation."""


@dataclass(frozen=True, slots=True)
class Answered:
    """What a message did to the open question of its conversation."""

    outcome: Outcome
    """``consumed`` False: the message was no answer. The question ended and the message is
    read like any other."""
    ordinal: int
    """The message's place in its Add."""
    whole: bool
    """The message says nothing beside the pick (a number, several, all or none): its Add has
    no request left to read. An answer in other words may hold a further request."""


def chat_turn(request_id: str, ordinal: int) -> str:
    """How an untagged chat message names its turn, as asker and as answerer: its Add and its
    place in it. Every resend of the Add names the same turn."""
    return f"{request_id}:{ordinal}"


def _live(message: AddMessageV1, received: int | None) -> bool:
    """A message the person says in this chat now."""
    return (message.role == MESSAGE_ROLE_USER and not message.undated_import
            and message.forget_turn_key is None and message.speaker is None
            and message.source_participant is None
            and (message.timestamp is None or received is not None
                 and not dated_away(message, received)))


def _unattended(
    request: AddRequestV1 | MemoryForgetStatementPrepareRequestV1,
) -> bool:
    """Whether the request, or the whole server, says that nobody reads its answer."""
    return request.unattended or os.environ.get(UNATTENDED_ENV, "0").strip() not in {"", "0"}


def dated_away(message: AddMessageV1, received: int) -> bool:
    """Whether a message's own date says it was not written for this moment."""
    return message.timestamp is not None and abs(received - message.timestamp) > LATE_MS


def somebody_there(
    request: AddRequestV1 | MemoryForgetStatementPrepareRequestV1, received: int,
) -> bool:
    """Whether a person reads the answer of this request now and can answer a question.

    The one place that decides it, for every route. Where it says no, a forget request never
    ends in a question: the core reads what is in doubt once more and most votes decide.

    1. What is declared wins: ``unattended`` on the request, or ``QUOTEMEM_UNATTENDED=1`` for
       the server. An experiment, a benchmark and a batch set one of them.
    2. A forget sent by itself (``/memory/forget/prepare``, MCP, the console) has a person.
    3. An Add has one when it holds exactly one user message, said here and now: untagged, not
       imported, without a speaker, a participant or a source metadata version, and not dated
       more than ``LATE_MS`` from when the store received it. An Add of a whole conversation
       therefore has nobody.

    Args:
        received: When the store received the request, in milliseconds.
    """
    if _unattended(request):
        return False
    if not isinstance(request, AddRequestV1):
        return True
    return next_turn(request, received) is not None


def next_turn(request: AddRequestV1, received: int | None) -> tuple[int, AddMessageV1] | None:
    """The one message of an Add that can answer: the person's only one, said here and now."""
    if request.source_metadata_version is not None or _unattended(request):
        return None
    said = [(ordinal, message) for ordinal, message in enumerate(request.messages)
            if message.role == MESSAGE_ROLE_USER]
    if len(said) != 1 or not _live(said[0][1], received):
        return None
    return said[0]


def shown_lines(record: ForgetRequestV1,
                quoted: Callable[[UnitV1], Sequence[str]] = lambda unit: ()) -> str | None:
    """The record's question as its lines, which an answer in other words is read beside.

    Each number stands with the statements it changes as they are now and, after an arrow,
    what would stay. ``quoted`` gives the person's own words a statement was drawn from: a
    person often answers in those ("my father's lathe" for "the user's father's lathe").
    """
    if record.question is None:
        return None

    def text(unit: UnitV1) -> str:
        if unit.now is None:
            return ""
        own = [words for words in dict.fromkeys(quoted(unit)) if words.strip()]
        stated = " / ".join((unit.now, *(f"“{words}”" for words in own)))
        return stated if unit.after is None else f"{stated} → {unit.after}"

    return "\n".join(
        f"{number}. " + ("; ".join(filter(None, (
            text(unit) for unit in record.units if unit.n in line))) or "—")
        for number, line in enumerate(record.question.shown, 1))


def answer_turn(
    core: ForgetCore, records: Records, scope: ScopeV1,
    authorize: Callable[[], PrincipalGrant], request: AddRequestV1, *, send: Send, bind: Bind,
    received: int | None = None,
    question: Callable[[ForgetRequestV1], str | None] = shown_lines,
) -> Answered | None:
    """Give an Add's message to the question its conversation waits on.

    Args:
        request: The stored Add. Its Evidence is committed; nothing of it was forgotten yet.
        received: Original receipt time in milliseconds, required for a dated message.
        question: The question as the route showed it (`shown_lines` without one).

    Returns:
        None when no question waits in this chat for this Add: nothing was read or written.

    Raises:
        QuoteMemError: what the carry-out raises. The answer is recorded before it runs, so
            the same Add sent again goes on from it and asks nobody twice.
    """
    live = (request.source_metadata_version is None and not _unattended(request)
            and any(_live(message, received) for message in request.messages))
    if not live:
        return None
    said = next_turn(request, received)
    turn = None if said is None else chat_turn(request.request_id, said[0])
    record = records.open_question(scope, request.session_id, chat=True, turn=turn)
    if record is None or record.question is None:
        return None  # Or the Add that asked, sent again: its own message answers nothing.
    if said is None or turn is None:
        core.dismiss(scope, record.id)
        return None
    ordinal, message = said
    count = len(record.question.shown)
    # The waiting question is found sealed; its lines are read from the opened record.
    record = records.load(scope, record.id) or record
    outcome = core.answer(
        scope, authorize(), record.id, turn, message.content, send=send, bind=bind,
        question=question(record), at=At(
            request.session_id, turn, person=True,
            evidence=(request.session_id, request.request_id, ordinal)))
    return Answered(outcome, ordinal, whole=outcome.consumed
                    and parse_choice(message.content, count) is not None)
