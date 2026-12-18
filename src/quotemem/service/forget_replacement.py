"""Pass a confirmed replacement to native Add using only surviving source quotes."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from quotemem.api.memory_forget import MemoryForgetStatementRequestV1
from quotemem.core.forget_reword import code_forms
from quotemem.core.recall_agent import content_terms
from quotemem.core.statement import token_spans
from quotemem.ingestion.boundary import AddMessageV1, AddRequestV1
from quotemem.ingestion.confirmed_code import Bind, capture_key, correction_id
from quotemem.service.forget_hooks import REQUEST_FOUND, USER_READ_SUBJECT, ReadRequest

# Only a synchronous native Add started by this confirmation can bind
# its new evidence to a plugin plan. An external request id is no proof.
_ORIGIN: ContextVar[tuple[str, AddRequestV1] | None] = ContextVar(
    "replacement_origin", default=None)


@contextmanager
def originating(plan_id: str, request: AddRequestV1) -> Iterator[None]:
    """Make the authorized projection visible during this Add's own sweep."""
    token = _ORIGIN.set((plan_id, request))
    try:
        yield
    finally:
        _ORIGIN.reset(token)


def origin(request_id: str) -> tuple[str, AddRequestV1] | None:
    """The plan and exact source of this Add, absent for ordinary Adds."""
    active = _ORIGIN.get()
    return active if active is not None and active[1].request_id == request_id else None


def replacement_quotes(
    read: ReadRequest, code: Callable[[str], str | None],
) -> tuple[str, ...] | None:
    """Separate the topic and its new value without inventing a quote or carrying the old code."""
    changed = read.replacement
    if (changed is None or read.refers_back or read.whole or read.about != USER_READ_SUBJECT
            or len(read.asked) != 1 or read.status != REQUEST_FOUND):
        return None
    asked, = read.asked
    sentence = read.sentence
    raw = sentence.text.encode()
    for part in (asked, changed):
        if (part.source != sentence.source or part.source_digest != sentence.source_digest
                or part.byte_start < sentence.byte_start or part.byte_end > sentence.byte_end
                or raw[part.byte_start - sentence.byte_start:
                       part.byte_end - sentence.byte_start] != part.text.encode()):
            return None
    if asked.byte_start < changed.byte_end and changed.byte_start < asked.byte_end:
        return None
    old, new = code(asked.text), code(changed.text)
    if (not old or not new or min(len(old), len(new)) < 4 or old in changed.text
            or code_forms(old, changed.text, ending=True, contrast=True)):
        return None
    before, _, after = asked.text.partition(old)
    if before.strip() and after.strip():
        return None
    topic = before.strip() or after.strip()
    if not content_terms(topic):
        return None
    # Preserve the user's punctuation when taking just the old value
    # out of a single assertion. Two separate messages lose the referent
    # of a following pronoun. Do not carry intervening words into Add.
    if asked.byte_end < changed.byte_start and before.strip():
        gap = raw[asked.byte_end - sentence.byte_start:
                  changed.byte_start - sentence.byte_start].decode()
        if gap and not token_spans(gap):
            return (topic + gap + changed.text,)
    return topic, changed.text


def replacement_add(
    request: MemoryForgetStatementRequestV1, quotes: tuple[str, ...], *,
    bind: Bind, scope: str, sequence: int | None, old: str, turn: str,
) -> AddRequestV1:
    """One stable Add identity for concurrent confirmations of the same correction."""
    key = capture_key(bind, scope, request.client_session_id, request.plan_binding, turn, quotes)
    return AddRequestV1(
        user_id=request.user_id, session_id=request.client_session_id,
        request_id=correction_id(bind, scope, request.client_session_id, key,
                                 sequence, old, quotes),
        messages=tuple(AddMessageV1(role="user", content=quote) for quote in quotes))
