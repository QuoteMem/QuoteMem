"""Seal a statement confirmation with its kept plan for a later Writer lifetime."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from pydantic import ValidationError

from quotemem.api.memory_forget import MemoryForgetStatementRequestV1
from quotemem.core.controls import MAX_STATEMENT_RESUME_CHARS, ForgetKeptPlanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.query import ScopeV1
from quotemem.store.forget_ledger import TERMINAL, WriterControls, kept_key, ledger_of
from quotemem.store.writer import Writer

_STATEMENT_ROUTE: Final = "statement"


def seal_statement_resume(
    writer: Writer, scope: ScopeV1, kept: ForgetKeptPlanV1,
    request: MemoryForgetStatementRequestV1,
) -> ForgetKeptPlanV1:
    """Attach the exact authorized confirmation to the kept row before it is committed.

    Args:
        writer: The Writer that will commit the kept row.
        scope: The exact scope authorized for the prepared confirmation.
        kept: The plan's kept row in the draft.
        request: The confirmation produced by that draft.

    Returns:
        The kept row with its sealed confirmation, to include in the draft's existing write.

    Raises:
        QuoteMemError: The draft and confirmation disagree, or the payload exceeds its bound.
    """
    if kept.plan != request.plan_binding or kept.expires_at != request.expires_at:
        raise QuoteMemError("operation_conflict", "The confirmation does not match its kept plan")
    coordinate = _coordinate(writer, scope, kept.plan, request.user_id, request.client_session_id)
    sealed = writer.withheld_seal().seal_words(
        scope.scope_id, coordinate, request.model_dump_json())
    if len(sealed) > MAX_STATEMENT_RESUME_CHARS:
        raise QuoteMemError("budget_exceeded", "The sealed confirmation exceeds its size limit")
    return kept.model_copy(update={"resume": sealed})


def restore_statement_resume(
    writer: Writer, scope: ScopeV1, plan_id: ContentBindingDigest, *,
    user_id: str, client_session_id: str, clock: Callable[[], int],
) -> MemoryForgetStatementRequestV1 | None:
    """Open a live confirmation for the caller of the original prepared plan.

    Args:
        writer: The current workspace Writer.
        scope: The caller's authorized scope.
        plan_id: The statement plan's binding, resolved by the authorized ledger lookup.
        user_id: The original external user identity supplied by the caller.
        client_session_id: The original client session supplied by the caller.
        clock: The trusted clock in milliseconds.

    Returns:
        The original confirmation, or None for unavailable, applied, expired, or
        unauthenticated payloads. The ledger provides a terminal plan's receipt. An apply
        marker can precede the transaction it records, so the committed apply clears
        the payload through the kept row's existing cleanup or discard_statement_resume.
    """
    controls = WriterControls(writer)
    key = kept_key(scope.scope_id, plan_id)
    with writer.write_scope():
        now = clock()
        plan = ledger_of(writer, lambda: now).plan(scope.scope_id, plan_id)
        if plan is None or plan.plan_id != plan_id or plan.route != _STATEMENT_ROUTE:
            return None
        found = _read_kept(controls, key, plan_id)
        if found is None:
            return None
        version, kept = found
        if kept.expires_at <= now or plan.state in TERMINAL:
            _discard(controls, key, version, kept)
            return None
        if kept.resume is None:
            return None
        coordinate = _coordinate(writer, scope, plan_id, user_id, client_session_id)
        try:
            raw = writer.withheld_seal().open_words(scope.scope_id, coordinate, kept.resume)
            request = MemoryForgetStatementRequestV1.model_validate_json(raw)
        except (QuoteMemError, ValidationError):
            return None
        if (request.plan_binding != plan_id or request.expires_at != kept.expires_at
                or request.user_id != user_id or request.client_session_id != client_session_id):
            return None
        return request


def discard_statement_resume(
    writer: Writer, scope: ScopeV1, plan_id: ContentBindingDigest,
) -> None:
    """Clear the sealed confirmation after apply or expiry without opening it.

    Args:
        writer: The current workspace Writer.
        scope: The applied or expired plan's scope.
        plan_id: The applied or expired plan's binding.
    """
    controls = WriterControls(writer)
    key = kept_key(scope.scope_id, plan_id)
    with writer.write_scope():
        found = _read_kept(controls, key, plan_id)
        if found is not None:
            _discard(controls, key, *found)


def _read_kept(
    controls: WriterControls, key: str, plan_id: ContentBindingDigest,
) -> tuple[int, ForgetKeptPlanV1] | None:
    stored = controls.read(key)
    if stored is None:
        return None
    version, value = stored
    try:
        kept = ForgetKeptPlanV1.model_validate(value)
    except ValidationError:
        return None
    return (version, kept) if kept.plan == plan_id else None


def _discard(controls: WriterControls, key: str, version: int, kept: ForgetKeptPlanV1) -> None:
    if kept.resume is not None or kept.sealed_parts is not None:
        updated = kept.model_copy(update={"resume": None, "sealed_parts": None})
        controls.write([(key, updated, version + 1)])


def _coordinate(
    writer: Writer, scope: ScopeV1, plan_id: ContentBindingDigest, user_id: str, session_id: str,
) -> ContentBindingDigest:
    return writer.bind_content("forget-statement-resume", {
        "scope_kind": scope.scope_kind, "plan": plan_id, "user": user_id, "session": session_id,
    })
