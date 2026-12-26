"""The entrance of every request: its id, the header of its answer and its line in the log.

`answered` stands at both entrances of the service: first thing in the gateway, before the path
is looked at, and before a paired phone's request, which never passes the gateway. It makes the
request's id (`quotemem.core.service_log.Request`), names it in `REQUEST_HEADER` on the answer,
reads the ``code`` of an error answer from the answer itself, and writes the one line. What
fails before any of its answer left is answered here too (`refused`), in the shape of every
other error, and so is what a stop cuts before it (`stopping`): nothing is left to the web
server, whose own answer is a bare text without the id.

A console call can run a request through the gateway inside (``ConsoleApp._proxy``). The inner
one takes the id from the scope and writes its own line, and the outer one names it on the answer;
the console then writes a line only for what it answered, counted or failed at itself.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from quotemem.adapters.http.errors import public_error
from quotemem.agent.console.clients import CONSOLE_CLIENT, caller
from quotemem.core import service_log

REQUEST_HEADER: Final = b"x-quotemem-request"
"""The header of every answer that names the request in the log."""
_SCOPE: Final = "quotemem.request"
_MAX_ERROR_BODY: Final = 65_536
"""How much of an error answer is read for its code."""


@dataclass(slots=True)
class Entrance:
    """One request on its way through an entrance."""

    kept: service_log.Request
    named: bool
    """Whether the answer names the request (`REQUEST_HEADER`)."""
    status: int | None = None
    passed_on: int | None = None
    """The status of a request it ran inside, which has its own line."""
    body: bytes = b""
    error: bool = False


def entrance(scope: Scope) -> Entrance:
    """The entrance the request came through."""
    return cast(Entrance, scope[_SCOPE])


async def refused(send: Send, error: Exception) -> None:
    """Answer the public error (`public_error`) of a request that failed."""
    mapped = public_error(error)
    await _respond(send, mapped.status_code, mapped.body.model_dump_json(), mapped.headers)


async def stopping(send: Send) -> None:
    """Answer a request that a stop did not take, or cut before its answer began."""
    await _respond(send, 503, json.dumps({
        "code": "service_stopping", "phase": "stopping", "retryable": True,
        "message": "Memory is stopping; send this again once it has started",
    }), {"Retry-After": "5"})


async def _respond(send: Send, status: int, document: str, headers: Mapping[str, str]) -> None:
    body = document.encode("utf-8")
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        *((name.lower().encode("ascii"), value.encode("ascii"))
          for name, value in headers.items())]})
    await send({"type": "http.response.body", "body": body})


async def answered(app: ASGIApp, scope: Scope, receive: Receive, send: Send, *,
                   settling: Callable[[], bool], named: bool = True) -> str | None:
    """Run one request: give it an id, name it on the answer and write its line.

    Args:
        app: What answers the request.
        scope: The request. One made from another request's scope keeps that one's id.
        receive: The request's messages.
        send: Takes the answer.
        settling: Whether the service is still opening or already stopping.
        named: Whether the answer names the request from the start; ``app`` can decide it
            later (`Entrance.named`).

    Returns:
        The code of an error answer; None for every other.
    """
    outer = cast(Entrance | None, scope.get(_SCOPE))
    kept = service_log.Request() if outer is None else service_log.Request(id=outer.kept.id)
    entry = Entrance(kept, named)
    scope = {**scope, _SCOPE: entry}
    started = time.monotonic()

    async def sending(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = cast(list[tuple[bytes, bytes]], message.get("headers", []))
            entry.status = cast(int, message["status"])
            entry.error = entry.status >= 400
            if entry.named and outer is None:
                message = {**message, "headers": [
                    *headers, (REQUEST_HEADER, str(kept.id).encode("ascii"))]}
        elif entry.error and message["type"] == "http.response.body" \
                and len(entry.body) < _MAX_ERROR_BODY:
            entry.body += cast(bytes, message.get("body", b""))[:_MAX_ERROR_BODY]
        await send(message)

    with service_log.serving(kept):
        try:
            await app(scope, receive, sending)
        except Exception as error:
            kept.failed(error)
            if entry.status is not None:
                raise
            await refused(sending, error)
        except asyncio.CancelledError:  # The server cancels what still runs when it stops.
            if entry.status is not None or outer is not None:
                raise
            await stopping(sending)
        finally:
            code = _code(entry.body) if entry.error else None
            if outer is not None:
                outer.passed_on = entry.status
            if entry.passed_on is None or entry.passed_on != entry.status \
                    or kept.failure is not None or kept.counts:
                path = cast(str, scope["path"])
                client = None if path.startswith("/console") else caller(scope)
                service_log.request(
                    kept, method=cast(str, scope["method"]), route=path,
                    tool=CONSOLE_CLIENT if client is None else client.tool,
                    tool_version=client.version if client and client.named else None,
                    status=entry.status, code=code,
                    ms=round((time.monotonic() - started) * 1000), settling=settling())
    return code


def _code(body: bytes) -> str | None:
    """The code an error answer names."""
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return None
    code = cast(Mapping[str, Any], document).get("code") if isinstance(document, dict) else None
    return code if isinstance(code, str) else None
