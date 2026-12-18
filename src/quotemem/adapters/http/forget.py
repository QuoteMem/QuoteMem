"""Authenticated explicit prepare/confirm routes for selective memory erasure.

``/memory/forget/prepare`` and ``/memory/forget`` select one or more memories.
``/memory/forget/statement/prepare`` and ``/memory/forget/statement`` forget a
statement, and ``/memory/forget/statement/read`` reads what one user message asks to
forget: they are mounted only for operations that implement them.
"""

from __future__ import annotations

import json
import logging
from typing import Literal

from pydantic import ValidationError
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from quotemem.adapters.http._ownership import admit, discard_exception, submit
from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.adapters.http.errors import forget_public_error
from quotemem.adapters.http.models import _object_body  # pyright: ignore[reportPrivateUsage]
from quotemem.api.memory_forget import (
    ChoiceOperations,
    ForgetReadOperations,
    ForgetRequest,
    MemoryForgetOperations,
    MemoryForgetPreparedV2,
    MemoryForgetPrepareRequestV1,
    MemoryForgetReadRequestV1,
    MemoryForgetReadResponseV1,
    MemoryForgetRequestV1,
    MemoryForgetResponseV2,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    MemoryForgetStatementResponseV1,
    StatementForgetOperations,
    parse_memory_forget_request,
)
from quotemem.api.memory_many import (
    MemoryManyConfirmV1,
    MemoryManyOperations,
    MemoryManyPreparedV1,
    MemoryManyPrepareV1,
    MemoryManyResponseV1,
    RevisionChanged,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import MAX_REMAINS
from quotemem.service.request_key import MemoryForgetResponseV3

type _Kind = Literal["prepare", "confirm", "statement_prepare", "statement", "statement_read"]
_MODELS: dict[_Kind, type[ForgetRequest]] = {
    "prepare": MemoryForgetPrepareRequestV1,
    "confirm": MemoryForgetRequestV1,
    "statement_prepare": MemoryForgetStatementPrepareRequestV1,
    "statement": MemoryForgetStatementRequestV1,
    "statement_read": MemoryForgetReadRequestV1,
}


class _Response(Response):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.body = b""


class _Disconnected(Response):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.body = b""


_log = logging.getLogger(__name__)


def _unhealthy(kind: str, error: BaseException) -> None:
    """Log why a forget route answers 503 ``service_unhealthy``: the internal code a route
    has no public meaning for, or the type of an unexpected exception. The answer names no
    reason (``PublicErrorV1``); without this line a 503 left nothing to look for. Never the
    error's message, which may hold what the user asked to forget."""
    reason = error.code if isinstance(error, QuoteMemError) else type(error).__name__
    if isinstance(error, ValidationError):
        # The model and each failing field and kind, never the input that failed.
        reason += f" {error.title} " + ", ".join(
            f"{'.'.join(str(part) for part in entry['loc'])}:{entry['type']}"
            for entry in error.errors()[:3])
    _log.warning("forget route %s answered service_unhealthy: %s", kind, reason)


class MemoryForgetHTTP:
    """Share existing authentication and joined request ownership without retrying writes.

    Args:
        operations: The memory forget operations.
        statements: Forget by statement; None mounts no statement route.
    """

    def __init__(
        self, operations: MemoryForgetOperations,
        statements: StatementForgetOperations | None = None,
    ) -> None:
        self._operations = operations
        self._statements = statements

    def _answer(self, selected: ForgetRequest, *, receipt: bool = False) -> bytes:
        # The forget wire: prepare answers MemoryForgetPreparedV2 and confirm
        # MemoryForgetResponseV2 (with ForgetReceiptV3), or MemoryForgetResponseV3 when a forget
        # hook left it incomplete or gave it a local state; forget by statement answers its own
        # plan and outcomes. Any other value fails closed rather than reaching
        # the caller.
        result: (MemoryForgetPreparedV2 | MemoryForgetResponseV2 | MemoryForgetResponseV3
                 | MemoryForgetStatementPreparedV1 | MemoryForgetStatementResponseV1
                 | MemoryForgetReadResponseV1 | MemoryManyPreparedV1 | MemoryManyResponseV1)
        expected: type
        if isinstance(selected, MemoryManyPrepareV1):
            if not isinstance(self._operations, MemoryManyOperations):
                raise QuoteMemError("invalid_request", "Grouped forget is unavailable")
            if isinstance(selected, MemoryManyConfirmV1):
                result = self._operations.forget_many(selected)
                expected = MemoryManyResponseV1
                if receipt and type(result) is expected:
                    # Confirmed on the statement route: the answer also carries what a
                    # statement receipt has at the top, every member's remains once.
                    remains: dict[str, dict[str, object]] = {}
                    for outcome in result.outcomes:
                        for left in outcome.remains:
                            remains.setdefault(left.model_dump_json(),
                                               left.model_dump(mode="json"))
                    return json.dumps({**result.model_dump(mode="json"), "remains": list(
                        remains.values())[:MAX_REMAINS]}).encode("utf-8")
            else:
                result = self._operations.prepare_many(selected)
                expected = MemoryManyPreparedV1
        elif isinstance(selected, MemoryForgetRequestV1):
            result = self._operations.forget_memory(selected)
            expected = type(result) if isinstance(result, MemoryForgetResponseV3) \
                else MemoryForgetResponseV2
        elif isinstance(selected, MemoryForgetPrepareRequestV1):
            result = self._operations.prepare_memory_forget(selected)
            expected = MemoryForgetPreparedV2
        elif self._statements is None:
            raise QuoteMemError("invalid_request", "Forget by statement is not served")
        elif isinstance(selected, MemoryForgetReadRequestV1):
            if not isinstance(self._statements, ForgetReadOperations):
                raise QuoteMemError("invalid_request", "Forget requests are not read here")
            result = self._statements.read_forget_requests(selected)
            expected = MemoryForgetReadResponseV1
        elif isinstance(selected, MemoryForgetStatementPrepareRequestV1):
            if selected.choose_ref is not None:
                if not isinstance(self._statements, ChoiceOperations):
                    raise QuoteMemError("invalid_request", "Forget choices are unavailable")
                result = self._statements.prepare_choice_forget(selected)
                expected = (MemoryManyPreparedV1 if isinstance(result, MemoryManyPreparedV1)
                            else MemoryForgetStatementPreparedV1)
            else:
                result = self._statements.prepare_statement_forget(selected)
                expected = (MemoryManyPreparedV1 if isinstance(result, MemoryManyPreparedV1)
                            else MemoryForgetStatementPreparedV1)
        else:
            result = self._statements.forget_statement(selected)
            expected = MemoryForgetStatementResponseV1
        if type(result) is not expected:
            raise QuoteMemError("service_unhealthy", "Memory forget returned another wire")
        return result.model_dump_json().encode("utf-8")

    def routes(self, credentials: HTTPCredentials) -> list[Route]:
        async def handle(request: Request, *, kind: _Kind) -> Response:
            raw: bytes | None = None
            selected: ForgetRequest | None = None
            body: bytes | None = None
            statement = kind in ("statement_prepare", "statement", "statement_read")
            try:
                credentials.verify(request.headers.raw)
                admit(request.scope)
                content_type = request.headers.get("content-type", "").partition(";")[0]
                if content_type.strip().lower() != "application/json":
                    raise QuoteMemError("invalid_request", "Memory forget requires JSON content")
                raw = await request.body()
                payload = _object_body(raw)
                model = _MODELS[kind]
                # A statement prepare may hand out the by-id confirmation (a request that is
                # a memory's own statement): its confirm route takes that one too.
                if "memory_ids" in payload and kind not in ("statement_prepare",
                                                            "statement_read"):
                    model = (MemoryManyPrepareV1 if model is MemoryForgetPrepareRequestV1
                             else MemoryManyConfirmV1)
                selected = parse_memory_forget_request(payload, model)
                del payload
                status = 200

                def execute() -> None:
                    nonlocal body, status
                    try:
                        if selected is None:
                            raise RuntimeError("Forget request was released before execution")
                        body = self._answer(selected, receipt=kind == "statement")
                    except RevisionChanged as conflict:
                        # Do not expose any locator that did not come from this request.
                        try:
                            mapped = forget_public_error(conflict)
                            status = mapped.status_code
                            entries = (selected.memory_ids if isinstance(
                                selected, MemoryManyPrepareV1) else [])
                            changed = [e.memory_id for e in entries
                                       if e.memory_id in conflict.memory_ids]
                            body = json.dumps({**mapped.body.model_dump(mode="json"),
                                               "memory_ids": changed}).encode()
                        finally:
                            discard_exception(conflict)
                    except Exception as error:
                        # The worker returns only a public code; take the forget
                        # routes' code here, where the internal one is still known
                        # (intent_expired, reception_stale, budget_exceeded).
                        try:
                            code = forget_public_error(error, statement=statement).body.code
                            if code == "service_unhealthy":
                                _unhealthy(kind, error)
                        finally:
                            discard_exception(error)
                        raise QuoteMemError(code, code) from None

                # A lost response never cancels or repeats a possibly committed
                # erasure. Existing ownership joins the actual worker on shutdown.
                await submit(execute)
                if body is None:
                    raise QuoteMemError("service_unhealthy", "Memory forget returned no response")
                return _Response(body, status_code=status, media_type="application/json")
            except ClientDisconnect as error:
                discard_exception(error)
                return _Disconnected()
            except Exception as error:
                try:
                    # The forget routes' own code set and their
                    # resend-cannot-succeed mappings (the errors table).
                    mapped = forget_public_error(error, statement=statement)
                    if mapped.body.code == "service_unhealthy" and not (
                            isinstance(error, QuoteMemError) and error.code == "service_unhealthy"
                            and error.__cause__ is None and error.__context__ is None):
                        _unhealthy(kind, error)
                finally:
                    discard_exception(error)
                return _Response(
                    mapped.body.model_dump_json().encode("utf-8"),
                    status_code=mapped.status_code, headers=mapped.headers,
                    media_type="application/json",
                )
            finally:
                raw = selected = body = None
                request.__dict__.pop("_body", None)
                request.__dict__.pop("_json", None)

        async def prepare(request: Request) -> Response:
            return await handle(request, kind="prepare")

        async def confirm(request: Request) -> Response:
            return await handle(request, kind="confirm")

        async def statement_prepare(request: Request) -> Response:
            return await handle(request, kind="statement_prepare")

        async def statement_confirm(request: Request) -> Response:
            return await handle(request, kind="statement")

        async def statement_read(request: Request) -> Response:
            return await handle(request, kind="statement_read")

        routes = [
            Route("/memory/forget/prepare", prepare, methods=["POST"]),
            Route("/memory/forget", confirm, methods=["POST"]),
        ]
        if self._statements is not None:
            routes += [
                Route("/memory/forget/statement/prepare", statement_prepare, methods=["POST"]),
                Route("/memory/forget/statement", statement_confirm, methods=["POST"]),
                Route("/memory/forget/statement/read", statement_read, methods=["POST"]),
            ]
        return routes
