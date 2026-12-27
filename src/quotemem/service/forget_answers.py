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

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from quotemem.core.forget_choice import parse_choice
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.settings import active
from quotemem.core.settings_table import ON, UNATTENDED
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.service.forget_core import At

if TYPE_CHECKING:
    from quotemem.api.memory_forget import MemoryForgetStatementPrepareRequestV1
    from quotemem.core.query import ScopeV1
    from quotemem.decide.typed_call import Bind, Send
    from quotemem.forget.seams import Outcome, Records
    from quotemem.ingestion.boundary import AddMessageV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_core import ForgetCore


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
    return (message.may_ask and message.forget_turn_key is None
            and (message.timestamp is None or received is not None
                 and not dated_away(message, received)))


def has_forget_turn(request: AddRequestV1) -> bool:
    """A tagged request has its own reader and cannot answer a chat question."""
    return any(message.may_ask and message.forget_turn_key is not None
               for message in request.messages)


def declared_unattended(
    request: AddRequestV1 | MemoryForgetStatementPrepareRequestV1,
) -> bool:
    """Whether the request, or the whole server, says that nobody reads its answer."""
    return request.unattended or active()[UNATTENDED].value == ON


def dated_away(message: AddMessageV1, received: int) -> bool:
    """Whether a message's own date says it was not written for this moment."""
    return message.timestamp is not None and abs(received - message.timestamp) > LATE_MS


def somebody_there(
    request: AddRequestV1 | MemoryForgetStatementPrepareRequestV1, received: int,
) -> bool:
    """Whether a person reads the answer of this request now and can answer a question.

    The one place that decides it, for every route. Where it says no, a forget request never
    ends in a question: the core reads what is in doubt once more and most votes decide.

    1. What is declared wins: ``unattended`` on the request, or ``QUOTEMEM_UNATTENDED=on`` for
       the server. An experiment and a batch set one of them, and the benchmark service is
       unattended unless told otherwise.
    2. A forget sent by itself (``/memory/forget/prepare``, MCP, the console) has a person.
    3. An Add has one when it holds exactly one user message, said here and now: untagged, not
       imported, without a speaker, a participant or a source metadata version, and not dated
       more than ``LATE_MS`` from when the store received it. An Add of a whole conversation
       therefore has nobody.

    Args:
        received: When the store received the request, in milliseconds.
    """
    if not isinstance(request, AddRequestV1):
        return not declared_unattended(request)
    return next_turn(request, received) is not None


def _turn(
    request: AddRequestV1, received: int | None,
) -> tuple[bool, tuple[int, AddMessageV1] | None]:
    """Only a live chat can close a question. Only a single user turn can answer it."""
    if request.source_metadata_version is not None or declared_unattended(request):
        return False, None
    said = [(ordinal, message) for ordinal, message in enumerate(request.messages)
            if message.role == MESSAGE_ROLE_USER]
    live = any(_live(message, received) for _, message in said)
    return live, said[0] if live and len(said) == 1 else None


def next_turn(request: AddRequestV1, received: int | None) -> tuple[int, AddMessageV1] | None:
    """The one message of an Add that can answer: the person's only one, said here and now."""
    return _turn(request, received)[1]


def answer_turn(
    core: ForgetCore, records: Records, scope: ScopeV1,
    authorize: Callable[[], PrincipalGrant], request: AddRequestV1, *, send: Send, bind: Bind,
    received: int | None = None,
) -> Answered | None:
    """Give an Add's message to the question its conversation waits on.

    Args:
        request: The stored Add. Its Evidence is committed; nothing of it was forgotten yet.
        received: Original receipt time in milliseconds, required for a dated message.

    Returns:
        None when no question waits in this chat for this Add: nothing was read or written.

    Raises:
        QuoteMemError: what the carry-out raises. The answer is recorded before it runs, so
            the same Add sent again goes on from it and asks nobody twice.
    """
    live, said = _turn(request, received)
    if not live:
        return None
    turn = None if said is None else chat_turn(request.request_id, said[0])
    record = records.open_question(scope, request.session_id, chat=True, turn=turn)
    if record is None or record.question is None:
        return None  # Or the Add that asked, sent again: its own message answers nothing.
    if said is None or turn is None:
        core.dismiss(scope, record.id)
        return None
    ordinal, message = said
    count = len(record.question.shown)
    outcome = core.answer(
        scope, authorize(), record.id, turn, message.content, send=send, bind=bind,
        at=At(request.session_id, turn, person=True,
              evidence=(request.session_id, request.request_id, ordinal)))
    return Answered(outcome, ordinal, whole=outcome.consumed
                    and parse_choice(message.content, count) is not None)
