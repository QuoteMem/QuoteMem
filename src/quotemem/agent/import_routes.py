"""The past-history import's routes and its view of the running service.

``/agent/import/<action>`` (authenticated with the service token, and only on a loopback
address to a loopback client, else 404) and the console's ``import/<action>`` answer
`answer`:

- ``GET status``: every source, whether its folder exists, its last import per user and its
  latest jobs (``HistoryImports.status``);
- ``POST preview`` ``{"host", "user_id"?, "range"?: "30d"|"90d"|"all"|"new", "since"?,
  "until"?, "projects"?, "exclude_projects"?, "sessions"?, "exclude_sessions"?,
  "capture_assistant"?: "final"|"none"}``: the preview, which nothing is sent for
  (``HistoryImports.preview``); its ``user_id`` is the user the service means by the name, or
  by none (``AgentGateway.user_of``), whom the import reaches;
- ``POST file`` ``{"upload_id"?, "file", "name", "offset", "total_bytes", "data"}``: a part of
  a chat file that a person hands over (``ChatFolder.take``), answered with the ``upload_id``.
  ``POST preview`` ``{"host": "chat-file", "upload_id", ...}`` then says what is understood of
  the files, with the person's answers (``chat_import.Answers``) and for ``user_id``, else for
  a dataset named after them; it has no ``preview_id`` while a question is open. Each of its
  ``questions`` names what answers it (``chat_import``), for the command and the page alike;
- ``POST start`` ``{"preview_id"}``: confirm that preview; its job starts;
- ``POST control`` ``{"job_id", "action": "pause"|"resume"|"cancel"}``.

`GatewayPort` is what the job sees of the service: whether it serves, the live Adds in
flight, the provider counters, the spend guard, the secrets switch, the Adds the store holds
and one in-process request through the gateway, as the console's own requests run
(``console.app.ConsoleApp._proxy``).
"""

from __future__ import annotations

import asyncio
import errno
import json
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final, Literal, cast
from urllib.parse import urlsplit

from starlette.types import Message, Scope

from quotemem.agent.chat_folder import NO_ROOM, PART_BODY
from quotemem.agent.console.clients import IMPORT_SCOPE
from quotemem.agent.history_import import (
    CHAT_PREFIXES,
    HeldAdds,
    HistoryImports,
    Prices,
    imports_own,
)
from quotemem.agent.spend import Price
from quotemem.agent.transcripts import CHAT_FILE, SOURCES, ImportRefused
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError, in_words

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.gateway import AgentGateway
    from quotemem.agent.routing import ProviderRoutes

ACTIONS: Final[Mapping[str, str]] = {"status": "GET", "preview": "POST", "start": "POST",
                                     "control": "POST", "file": "POST"}
MAX_BODY: Final = 1_048_576
BODY_LIMITS: Final[Mapping[str, int]] = {"file": PART_BODY}
"""The actions whose body may be longer than `MAX_BODY`."""
_STATUS: Final[Mapping[str, int]] = {
    "invalid_request": 400, "import_not_found": 404, "import_busy": 409, "import_state": 409,
    "import_expired": 409, "user_deleting": 409, "service_unhealthy": 503,
    "chat_unreadable": 422, "chat_field": 422, "chat_speaker": 422, "chat_people": 422,
    "chat_undated": 422, "chat_nobody": 422, "chat_too_large": 413, "disk_full": 507,
}


def answer(imports: HistoryImports, action: str, request: Mapping[str, object],
           ) -> tuple[int, dict[str, object]]:
    """One import action: its status and answer document."""
    try:
        if action == "status":
            return 200, imports.status(request.get("host"))
        if action == "file":
            return 200, imports.hand_over(request)
        if action == "preview":
            return 200, imports.preview(request)
        if action == "start":
            return 200, imports.start(request.get("preview_id"))
        if action == "control":
            return 200, imports.control(request.get("job_id"), request.get("action"))
    except ImportRefused as error:
        return _STATUS.get(error.code, 409), {
            "code": error.code, "message": error.message, **error.details}
    except QuoteMemError as error:
        return _STATUS.get(error.code, 400), {"code": error.code, "message": in_words(error)}
    except OSError as error:
        if error.errno != errno.ENOSPC:
            raise
        service_log.hidden(error)
        return _STATUS["disk_full"], {"code": "disk_full", "message": NO_ROOM}
    return 404, {"code": "not_found", "message": "Not found"}


class GatewayPort:
    """The running service as the import job sees it.

    Args:
        gateway: The service's gateway.
        routes: The provider routes: the models in use, their prices and the shared health
            record (call and token counters).
        address: Where the service listens; a request names it as its server.
    """

    def __init__(self, gateway: AgentGateway, routes: ProviderRoutes,
                 address: Callable[[], tuple[str, int]] = lambda: ("127.0.0.1", 0)) -> None:
        self.gateway = gateway
        self.routes = routes
        self.address = address

    def _store(self) -> AgentStore:
        store = self.gateway.store
        if store is None or self.gateway.inner is None or not store.open:
            raise QuoteMemError("service_unhealthy", "The store is not open")
        return store

    def user_of(self, name: str | None) -> str:
        return self.gateway.user_of(name)

    def erasures(self, user_id: str) -> int:
        store = self._store()
        erased = store.erasures(user_id)
        # Asked last: an erasure is counted at its start, while the store still holds the rest.
        if store.deleting(user_id):
            raise ImportRefused("user_deleting", "This user's memory is being erased")
        return erased

    def serving(self) -> bool:
        gateway = self.gateway
        return gateway.inner is not None and gateway.state.phase == "serving"

    def live_adds(self) -> int:
        state = self.gateway.state
        return state.adds_in_flight + state.followups_running()

    def usage(self) -> dict[str, int]:
        roles = self.routes.health.snapshot()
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

    def verbatim(self) -> bool:
        return self.gateway.privacy.now().verbatim

    def session_labels(self, user_id: str) -> Callable[[str], str | None]:
        """Project tool-supplied titles for the preview only."""
        return self.gateway.session_labels(user_id)

    def live_session_start(self, user_id: str, session_id: str,
                           ) -> int | Literal["forgotten_conversation"] | None:
        return self._store().session_start(
            user_id, session_id, lambda request: imports_own(session_id, request))

    def held_adds(self, user_id: str, host: str) -> HeldAdds:
        prefix = SOURCES[host].session_prefix
        prefixes = CHAT_PREFIXES if host == CHAT_FILE.key else (prefix,)
        return self._store().held_adds(user_id, lambda session: session.startswith(prefixes))

    def holds_add(self, user_id: str, session_id: str, request_id: str) -> bool:
        return self._store().arrived(user_id, session_id, request_id) is not None

    async def add_result(self, user_id: str, session_id: str, request_id: str,
                         ) -> tuple[dict[str, object] | None, dict[str, str]]:
        """Read only visible items of the stored request, even when its words changed."""
        from quotemem.agent.gateway import add_items, add_report

        status, headers, raw = await self.post("/memory/add-results", {
            "schema_version": 1, "user_id": user_id, "session_id": session_id,
            "request_id": request_id}, {})
        if status in (202, 429, 503):
            return None, headers
        if status != 200:
            return {}, headers
        try:
            items = add_items(json.loads(raw))
        except ValueError:
            return {}, headers
        return (None if items is None else add_report({}, items)), headers

    def prices(self) -> Prices:
        prices, chat = self.routes.prices, self.routes.chat
        asked, embedding = prices.chat or Price(0.0), prices.embedding or Price(0.0)
        return Prices(asked.sent, asked.answered, embedding.sent, chat.model,
                      urlsplit(chat.base_url).hostname)

    async def post(self, path: str, body: Mapping[str, object], headers: Mapping[str, str],
                   ) -> tuple[int, dict[str, str], bytes]:
        # In ASCII, for half of a character pair, as a file may hold one, is no UTF-8.
        payload = json.dumps(body).encode("ascii")
        token = self.gateway.credentials.secret
        scope: Scope = {
            IMPORT_SCOPE: True,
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
