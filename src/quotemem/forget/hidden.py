"""The record of a possible forget request whose memories stay out of recall until the user answers.

A Control of the family ``forget_hidden:{scope_id}:{request_id}`` holds one record
(``core/controls.py``). The parse (``forget/parse.py``) makes it; the read side hides what it
covers (``forget/recall_hide.py``). It imports only core types, so the Control registry can
name it without the parse.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import ConfigDict

from quotemem.store.metadata import OpaqueIdSpec, StrictModel

Source = Literal["message", "previous"]
_Id = Annotated[str, OpaqueIdSpec("local")]


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, frozen=True)


class Span(_Frozen):
    """Characters ``[start, end)`` of the user's message (NFC) or of the previous message."""

    source: Source
    start: int
    end: int


class ForgetRequestHiddenV1(_Frozen):
    """Memories an unsettled parse keeps out of recall until the user answers.

    ``hidden`` until an answer: ``forgotten`` after a yes (the forget runs on them), and
    ``released`` after a no or when the session ends without one (they are recalled again).
    Ids and coordinates only, never text.
    """

    version: Literal[1] = 1
    request_id: _Id
    scope_id: _Id
    session_id: _Id | None
    evidence_id: _Id
    sentence: Span
    memory_ids: list[_Id]
    decision_id: _Id | None
    state: Literal["hidden", "forgotten", "released"]
    created_ms: int
