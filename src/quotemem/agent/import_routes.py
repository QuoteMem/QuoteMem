"""The past-history import's routes and its view of the running service.

``/agent/import/<action>`` (authenticated with the service token, and only on a loopback
address to a loopback client, else 404) and the console's ``import/<action>`` answer
`answer`:

- ``GET status``: every host, whether its folder exists, its last import per user and its
  latest jobs (``HistoryImports.status``);
- ``POST preview`` ``{"host", "user_id"?, "range"?: "30d"|"90d"|"all"|"new", "since"?,
  "until"?, "projects"?, "exclude_projects"?, "exclude_sessions"?}``: the preview, which
  nothing is sent for (``HistoryImports.preview``);
- ``POST start`` ``{"preview_id"}``: confirm that preview; its job starts;
- ``POST control`` ``{"job_id", "action": "pause"|"resume"|"cancel"}``.

`GatewayPort` is what the job sees of the service: whether it serves, the live Adds in
flight, the provider counters, the spend guard, the secrets switch, when the host's live
plugin was first seen (``ClientTracker``) and one in-process request through the gateway,
as the console's own requests run (``console.app.ConsoleApp._proxy``).
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final, Literal, cast
from urllib.parse import urlsplit

from starlette.types import Message, Scope

from quotemem.agent.history_import import HistoryImports, ImportRefused, Prices
from quotemem.agent.spend import SpendLimits
from quotemem.core.errors import QuoteMemError

if TYPE_CHECKING:
    from quotemem.agent.gateway import AgentGateway
    from quotemem.agent.routing import ProviderHealth

ACTIONS: Final[Mapping[str, str]] = {"status": "GET", "preview": "POST", "start": "POST",
                                     "control": "POST"}
MAX_BODY: Final = 1_048_576
_STATUS: Final[Mapping[str, int]] = {
    "invalid_request": 400, "import_not_found": 404, "import_busy": 409, "import_state": 409,
    "import_expired": 409,
}


def plugin_user(environment: Mapping[str, str]) -> str:
    """The user the plugins store under: ``QUOTEMEM_USER_ID``, else the OS user name (at most
    128 characters), else ``default``."""
    named = environment.get("QUOTEMEM_USER_ID")
    if named:
        return named
    try:
        return getpass.getuser()[:128] or "default"
    except (OSError, KeyError):
        return "default"


def answer(imports: HistoryImports, action: str, request: Mapping[str, object], *,
           default_user: str | None = None) -> tuple[int, dict[str, object]]:
    """One import action: its status and answer document. A preview naming no user
    imports for `plugin_user` unless ``default_user`` is given."""
    user = default_user if default_user is not None else plugin_user(os.environ)
    try:
        if action == "status":
            return 200, imports.status(request.get("host"))
        if action == "preview":
            return 200, imports.preview(request, default_user=user)
        if action == "start":
            return 200, imports.start(request.get("preview_id"))
        if action == "control":
            return 200, imports.control(request.get("job_id"), request.get("action"))
    except ImportRefused as error:
        return _STATUS.get(error.code, 409), {"code": error.code, "message": error.message}
    except QuoteMemError as error:
        return _STATUS.get(error.code, 400), {"code": error.code, "message": str(error)}
    return 404, {"code": "not_found", "message": "Not found"}


class GatewayPort:
    """The running service as the import job sees it.

    Args:
        gateway: The service's gateway.
        health: The providers' shared health record (call and token counters).
        limits: The configured prices and caps.
        address: Where the service listens; a request names it as its server.
    """

    def __init__(self, gateway: AgentGateway, health: ProviderHealth, limits: SpendLimits,
                 address: Callable[[], tuple[str, int]] = lambda: ("127.0.0.1", 0)) -> None:
        self.gateway = gateway
        self.health = health
        self.limits = limits
        self.address = address

    def serving(self) -> bool:
        gateway = self.gateway
        return gateway.inner is not None and gateway.state.phase == "serving"

    def live_adds(self) -> int:
        state = self.gateway.state
        return state.adds_in_flight + state.followups_running()

    def usage(self) -> dict[str, int]:
        roles = self.health.snapshot()
        chat, embedding = roles["chat"], roles["embedding"]

        def number(record: Mapping[str, object], name: str) -> int:
            value = record.get(name)
            return value if isinstance(value, int) else 0

        return {"chat_calls": number(chat, "calls"),
                "embedding_calls": number(embedding, "calls"),
                "chat_input": number(chat, "prompt_tokens"),
                "chat_output": number(chat, "completion_tokens"),
                "embedding_tokens": number(embedding, "prompt_tokens")}

    def spend(self) -> dict[str, object] | None:
        guard = self.gateway.spend
        return None if guard is None else guard.snapshot()

    def keep_secrets(self) -> bool:
        return self.gateway.keep_secrets

    def live_since(self, host: str) -> int | None:
        tracker = self.gateway.tracker
        if tracker is None:
            return None
        seen = [cast(int, client["first_seen_ms"]) for client in tracker.clients()
                if client.get("id") == host and isinstance(client.get("first_seen_ms"), int)]
        return min(seen) if seen else None

    def session_labels(self, user_id: str) -> Callable[[str], str | None]:
        """Project tool-supplied titles for the preview only."""
        return self.gateway.session_labels(user_id)

    def live_session_start(self, user_id: str, session_id: str,
                           ) -> int | Literal["forgotten_conversation"] | None:
        store = self.gateway.store
        if store is None or self.gateway.inner is None or not store.open:
            return None
        prefix = f"{session_id}:h"
        try:
            return store.session_start(user_id, session_id, lambda rid: rid.startswith(prefix))
        except QuoteMemError:
            return None

    def prices(self) -> Prices:
        chat = self.gateway.state.endpoints.get("chat", {})
        model, base = chat.get("model"), chat.get("base_url")
        return Prices(self.limits.chat_input_per_mtok, self.limits.chat_output_per_mtok,
                      self.limits.embed_per_mtok,
                      model if isinstance(model, str) else None,
                      urlsplit(base).hostname if isinstance(base, str) else None)

    async def post(self, path: str, body: Mapping[str, object], headers: Mapping[str, str],
                   ) -> tuple[int, dict[str, str], bytes]:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        token = self.gateway.credentials.secret
        scope: Scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
            "raw_path": path.encode("ascii"), "query_string": b"", "root_path": "",
            "server": self.address(), "client": ("127.0.0.1", 0), "state": {},
            "extensions": {}, "headers": [
                (b"authorization", f"Bearer {token}".encode("ascii")),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode("ascii")),
                *((name.lower().encode("latin-1"), value.encode("latin-1"))
                  for name, value in headers.items()),
            ]}
        pending: list[Message] = [{"type": "http.request", "body": payload,
                                   "more_body": False}]
        answer_messages: list[Message] = []
        done = asyncio.Event()

        async def receive() -> Message:
            if pending:
                return pending.pop(0)
            await done.wait()
            return {"type": "http.disconnect"}

        async def collect(message: Message) -> None:
            answer_messages.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                done.set()

        try:
            await self.gateway(scope, receive, collect)
        finally:
            done.set()
        starts = [message for message in answer_messages
                  if message["type"] == "http.response.start"]
        if not starts:
            return 500, {}, b""
        found = {name.decode("latin-1").lower(): value.decode("latin-1")
                 for name, value in cast(list[tuple[bytes, bytes]],
                                         starts[0].get("headers", []))}
        data = b"".join(cast(bytes, message.get("body", b"")) for message in answer_messages
                        if message["type"] == "http.response.body")
        return cast(int, starts[0]["status"]), found, data
