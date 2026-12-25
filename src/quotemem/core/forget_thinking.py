"""Optional reasoning for forget decisions, scoped to the request that made them.

The initial Add screen stays inexpensive. The intent check uses the same reply schema
but runs only after the parser finds a proposal. Both share the ordinary transport.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Final

from quotemem.core.settings_table import start_value

if TYPE_CHECKING:
    from quotemem.core.inference import ReasoningEffort
    from quotemem.providers.contracts import InferenceRequest

CALL_MS: Final = 300_000
ROOM: Final = 32_768
_MAX_OUTPUT: Final = 131_072
_TIMED: Final = frozenset({"forget-parts-v1", "forget-wish-v1"})
_SCREEN: Final = "forget-screen-reply-v1"
_INTENT_VERSION: Final = "forget-intent-v1"
_CHAT_EFFORT: Final = "low"
_STATEMENT_EFFORT: Final = "medium"
_EFFORT: ContextVar[ReasoningEffort | None] = ContextVar("quotemem_forget_effort", default=None)


def paper() -> bool:
    """Enable the opt-in policy only for the named setting."""
    return start_value("forget_thinking", os.environ) == "paper"


def budget_ms(released: int) -> int:
    """Allow a split and a wish to share two call windows in milliseconds."""
    return 2 * CALL_MS if paper() else released


def hedge_seconds(released: float | None) -> float | None:
    """Delay existing hedges only. A single-send check remains single-send."""
    if released is None or not paper():
        return released
    return max(released, 200.0 if _EFFORT.get() == _STATEMENT_EFFORT else 150.0)


def call_ms(schema: str, remaining: int) -> int:
    """Clamp the split/wish allowance before validating a single provider request."""
    return min(CALL_MS, remaining) if schema in _TIMED and paper() else remaining


def apply(request: InferenceRequest) -> InferenceRequest:
    """Set effort and room once, preserving any shorter split/wish deadline.

    A provider attempt retains its retry limits, owner budget and original prompt.
    The Add parser can run before a service entry, so the unmarked origin is chat.
    """
    if (request.provider != "openai" or request.purpose != "judge"
            or not request.schema_id.startswith("forget-") or not paper()
            or request.schema_id == _SCREEN and request.prompt_version != _INTENT_VERSION):
        return request
    return request.model_copy(update={
        "reasoning_effort": _EFFORT.get() or _CHAT_EFFORT,
        "thinking": None,
        "timeout_ms": request.timeout_ms if request.schema_id in _TIMED else CALL_MS,
        "max_output_tokens": min(_MAX_OUTPUT, (request.max_output_tokens or 0) + ROOM),
    })


@contextmanager
def explicit() -> Iterator[None]:
    """An Add that delegates to a statement operation retains its chat origin."""
    token = _EFFORT.set(_EFFORT.get() or _STATEMENT_EFFORT)
    try:
        yield
    finally:
        _EFFORT.reset(token)


@contextmanager
def in_chat() -> Iterator[None]:
    """Bind an Add and its nested operations to the conversation."""
    token = _EFFORT.set(_CHAT_EFFORT)
    try:
        yield
    finally:
        _EFFORT.reset(token)


def explicit_call[**P, R](method: Callable[P, R]) -> Callable[P, R]:
    """Mark a standalone service entry, including its parallel votes."""
    return explicit()(method)


def in_chat_call[**P, R](method: Callable[P, R]) -> Callable[P, R]:
    """Mark a conversation entry through completion or failure."""
    return in_chat()(method)
