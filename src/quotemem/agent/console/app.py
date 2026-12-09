"""The console routes: the page's files, its sign-in and its JSON API.

``ConsoleApp`` answers ``/console``, ``/console/*`` and ``POST /agent/console/code`` for
the gateway (``AgentGateway.console``). Every one of them answers only when both the
service's listening address and the client's address are loopback ones, as
``/agent/listener`` does; otherwise 404 ``not_found``.

- ``POST /agent/console/code`` (bearer token): ``{}`` or ``{"show_tray": true}`` →
  ``{"code", "url", "expires_in_s": 60}``, a one-time code (``auth.ConsoleAuth``) and the
  console URL carrying it in its fragment (`console_link`). ``show_tray`` asks the tray
  icon, when there is one, to show itself again.
- ``GET /console/`` and ``GET /console/<file>``: the files of ``static/``, listed once at
  start (`static_files`): plain names of known types only, no links, no directory listing;
  ``GET /console`` redirects to ``/console/``. A folder with an ``index.html`` is a page of
  its own: ``GET /console/<folder>/`` answers that file and ``GET /console/<folder>``
  redirects there. The memory universe page (``universe/index.html``) is answered
  ``no-store`` (`NO_STORE_FILES`), so going back to it loads it again instead of showing a
  copy that may still hold a memory forgotten meanwhile.
- ``POST /console/api/session`` ``{"code"}``: trades the code for the cookie
  ``qm_console`` (``HttpOnly; SameSite=Strict; Path=/console``, 12 hours) and the page key
  ``{"ok": true, "key"}``; 401 ``console_code_invalid`` for an unknown, used or expired
  code. On Linux, where other users can read the code in the browser's command line, a
  connection another user opened is refused first (403 ``console_other_user``, the code
  left valid), as ``/proc/net/tcp`` names its owner (`peer`). ``POST
  /console/api/logout`` ends the session and clears the cookie.
- Every other ``/console/api/<route>`` (`API_ROUTES`) requires the session cookie and its
  page key in the header ``x-quotemem-console`` (else 401 ``console_session_required``):
  a cookie reaches every program on this computer's loopback address that a browser
  visits, whatever its port, but the key stays in the page. A POST also needs
  ``Content-Type: application/json`` (else 403 ``console_csrf``).

Every ``/console`` request must name this service in ``Host`` (``127.0.0.1``,
``localhost`` or ``[::1]`` with its port; else 403 ``console_host_refused``), so a web page
whose name was rebound to this computer cannot read it, and an ``Origin``, when sent, must
be ``http://`` and that host (else 403 ``console_origin_refused``). Bodies are at most
64 KiB (an Add 256 KiB; else 413 ``payload_too_large``). Every answer carries a strict
``Content-Security-Policy`` (`SECURITY_HEADERS`), ``nosniff``, ``no-referrer`` and
``DENY`` framing; API answers are ``no-store``, files ``no-cache``.

The memory routes are not served again here: ``memories``, ``graph``, ``graph_mark``,
``history``, ``provenance``, ``search``, ``add``, ``forget/prepare``, ``forget/confirm``
and ``delete-user`` build the body of ``/memory/list``, ``/memory/graph``,
``/memory/graph/mark``, ``/memory/history``, ``/memory/provenance``, ``/memory/search``,
``/memory/add``, the forget pair and ``/agent/admin/delete-user`` and run it through the
gateway itself with the service token and ``x-quotemem-client: console`` (`_proxy`), so
normalization, the request log, the client tracking and every check apply unchanged, and
the answer comes back with its status. A History or Provenance answer also carries the
``source`` of each memory it names (`_with_sources`, ``AgentGateway.sources_of``), as
the memory list does. ``overview``, ``clients``, ``activity``, ``users``
and ``tray`` are the console's own reads. ``imports`` and ``import/preview``, ``import/start`` and
``import/control`` are the past-history import's actions (``quotemem.agent.import_routes``), as
``/agent/import/<action>`` serves them. ``cloud/<action>`` runs the cloud copy's actions
(``quotemem.cloud.routes``), as ``/agent/cloud/<action>`` does. Nothing here logs a code, a
session, a token or a cloud copy's request.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.parse import parse_qs

from starlette.types import Message, Receive, Scope, Send

from quotemem.agent.console import peer
from quotemem.agent.console.auth import CODE_TTL_MS, SESSION_TTL_MS, ConsoleAuth
from quotemem.agent.console.clients import (
    ACTIVE_WINDOW_MS,
    CLIENT_HEADER,
    CONSOLE_CLIENT,
    CONSOLE_SCOPE,
    ClientTracker,
    local_day,
)
from quotemem.agent.gateway import is_loopback, plain_address, write_line
from quotemem.cloud.routes import ACTIONS as CLOUD_ACTIONS
from quotemem.core.errors import QuoteMemError

if TYPE_CHECKING:
    from quotemem.agent.gateway import AgentGateway
    from quotemem.agent.provider_settings import ProviderSettings

STATIC_DIR: Final = Path(__file__).with_name("static")
"""The console page's files in the package."""
CODE_ROUTE: Final = "/agent/console/code"
CONSOLE_ROOT: Final = "/console"
API_PREFIX: Final = "/console/api/"
COOKIE: Final = "qm_console"
KEY_HEADER: Final = b"x-quotemem-console"
"""The header that carries the page key of the session (`ConsoleAuth.redeem`)."""
MAX_BODY: Final = 65_536
MAX_ADD_BODY: Final = 262_144
MAX_STATIC_BYTES: Final = 16 * 1_048_576
"""The most the page's files may hold together; a file beyond it is not served, and
`static_files` writes a ``console_file_skipped`` line for it."""
NO_STORE_FILES: Final = frozenset({"universe/index.html"})
"""Pages answered ``no-store`` instead of ``no-cache``: the browser keeps no copy of them,
not even for going back, as they show memories that a forget may have removed since."""
MAX_ACTIVITY: Final = 500
CSP: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; manifest-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS: Final[tuple[tuple[bytes, bytes], ...]] = (
    (b"content-security-policy", CSP.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
)
MIME_TYPES: Final[Mapping[str, str]] = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
API_ROUTES: Final[Mapping[str, str]] = {
    "session": "POST", "logout": "POST", "overview": "GET", "clients": "GET",
    "activity": "GET", "users": "GET", "memories": "POST", "history": "POST",
    "provenance": "POST", "search": "POST", "add": "POST", "forget/prepare": "POST",
    "forget/confirm": "POST", "delete-user": "POST", "tray": "POST", "providers": "GET",
    "providers/change": "POST", "graph": "POST",
    "graph_mark": "POST", "imports": "GET", "import/preview": "POST", "import/start": "POST",
    "import/control": "POST",
    **{f"cloud/{action}": method for action, method in CLOUD_ACTIONS.items()},
}
"""Each console API route and its method."""
GRAPH_ROUTES: Final[Mapping[str, str]] = {
    "graph": "/memory/graph", "graph_mark": "/memory/graph/mark"}
"""The memory universe page's reads and the service routes whose body they pass on unchanged:
a user's memories and their entities, and the short mark that changes with each forget."""
INFO_FIELDS: Final = ("url", "data_dir", "pid", "default_user_id", "add_mode", "review",
                      "chat_model", "embedding_model", "chat_host", "embedding_host",
                      "judge_model")
"""The ``console`` section of ``overview``: nonsecret facts of the running service."""


class TrayLike(Protocol):
    """The tray icon as the console sees it (``quotemem.agent.tray.TrayController``)."""

    def state(self) -> dict[str, object]:
        """``{"available": bool, "visible": bool, "reason": str | None}``."""
        ...

    def show(self) -> None:
        """Show the icon again."""
        ...

    def hide(self) -> None:
        """Hide the icon; the service keeps running."""
        ...


def console_link(port: int, code: str, *, host: str = "127.0.0.1",
                 section: str | None = None) -> str:
    """The console URL that signs in with ``code`` (in the fragment, never sent to a server);
    with ``section`` (lower-case letters only) it opens that section of the console."""
    address = plain_address(host)
    netloc = f"[{address}]" if ":" in address else address
    if section is None:
        return f"http://{netloc}:{port}/console/#code={code}"
    if not re.fullmatch(r"[a-z]+", section):
        raise ValueError("A console section is lower-case letters")
    return f"http://{netloc}:{port}/console/#{section}&code={code}"


def static_files(directory: Path) -> dict[str, tuple[bytes, str]]:
    """The console's files: relative path → (bytes, content type).

    Only regular files (no links) of the types in `MIME_TYPES`, named by `_NAME`, in the
    directory and its subdirectories one level down, are listed; up to `MAX_STATIC_BYTES`
    together, and each file that would pass it is left out with a ``console_file_skipped``
    line naming it, so a page that lost a file says why. A missing directory lists nothing.
    """
    found: dict[str, tuple[bytes, str]] = {}
    total = 0

    def scan(folder: Path, prefix: str, depth: int) -> None:
        nonlocal total
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            return
        for entry in entries:
            if not _NAME.fullmatch(entry.name) or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth > 0:
                    scan(Path(entry.path), f"{prefix}{entry.name}/", depth - 1)
                continue
            kind = MIME_TYPES.get(os.path.splitext(entry.name)[1].lower())
            if kind is None or not entry.is_file(follow_symlinks=False):
                continue
            try:
                data = Path(entry.path).read_bytes()
            except OSError:
                continue
            if total + len(data) > MAX_STATIC_BYTES:
                write_line({"event": "console_file_skipped", "file": prefix + entry.name,
                            "bytes": len(data), "limit": MAX_STATIC_BYTES})
                continue
            total += len(data)
            found[prefix + entry.name] = (data, kind)

    scan(directory, "", 1)
    return found


def _header(scope: Scope, name: bytes) -> list[bytes]:
    return [value for key, value in cast(list[tuple[bytes, bytes]], scope["headers"])
            if key.lower() == name]


async def _read(receive: Receive, limit: int) -> bytes | None:
    """The whole body, or None when it is longer than ``limit`` or the client left."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        chunk = cast(bytes, message.get("body", b""))
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _cookie_sessions(scope: Scope) -> list[str]:
    """Every ``qm_console`` value the request's cookies carry."""
    found: list[str] = []
    for header in _header(scope, b"cookie"):
        for part in header.decode("latin-1").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and value:
                found.append(value)
    return found


class ConsoleApp:
    """The ASGI handler of ``/console*`` and ``/agent/console/code``.

    Args:
        gateway: The service's gateway; memory requests run through it.
        auth: The codes and sessions.
        tracker: The clients' records (also the gateway's, through ``gateway.console``).
        static_dir: The page's files (`STATIC_DIR` in the service).
        info: The nonsecret facts of the service for ``overview`` (`INFO_FIELDS`).
        tray: The tray icon, None without one; the service may set ``tray`` later.
        peer_uid: The uid owning the client's end of a connection, given the client's and
            the server's address and port; None when it cannot be told (`peer.peer_uid`).
        providers: The provider settings the Settings view shows and changes; None without
            them (`quotemem.agent.provider_settings`).
    """

    def __init__(
        self, gateway: AgentGateway, auth: ConsoleAuth, tracker: ClientTracker,
        static_dir: Path, *, info: Callable[[], Mapping[str, object]],
        tray: TrayLike | None = None,
        peer_uid: Callable[[tuple[str, int], tuple[str, int]], int | None] = peer.peer_uid,
        providers: ProviderSettings | None = None,
    ) -> None:
        self.gateway = gateway
        self.providers = providers
        self.auth = auth
        self.tracker = tracker
        self.info = info
        self.tray = tray
        self.peer_uid = peer_uid
        self.files = static_files(static_dir)

    # Answers ----------------------------------------------------------------------
    async def _answer(self, send: Send, status: int, document: object, *,
                      headers: list[tuple[bytes, bytes]] | None = None,
                      body: bytes | None = None) -> None:
        payload = body if body is not None else json.dumps(
            document, ensure_ascii=False, sort_keys=True).encode("utf-8")
        await send({"type": "http.response.start", "status": status, "headers": [
            *(headers or [(b"content-type", b"application/json")]),
            (b"content-length", str(len(payload)).encode()),
            (b"cache-control", b"no-store"), *SECURITY_HEADERS,
        ]})
        await send({"type": "http.response.body", "body": payload})

    async def _error(self, send: Send, status: int, code: str, message: str,
                     headers: list[tuple[bytes, bytes]] | None = None) -> None:
        await self._answer(send, status, {"code": code, "message": message},
                           headers=[(b"content-type", b"application/json"), *(headers or [])])

    # Entry ------------------------------------------------------------------------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        server = cast(tuple[str, int] | None, scope.get("server"))
        client = cast(tuple[str, int] | None, scope.get("client"))
        if server is None or client is None or not is_loopback(server[0]) \
                or not is_loopback(client[0]):
            await self._error(send, 404, "not_found", "Not found")
            return
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if path == CODE_ROUTE:
            await self._code(scope, receive, send, server)
            return
        host = self._host(scope, server[1])
        if host is None:
            await self._error(send, 403, "console_host_refused",
                              "Open the console at 127.0.0.1 or localhost with its port")
            return
        origins = _header(scope, b"origin")
        if origins and (len(origins) != 1
                        or origins[0].decode("latin-1") != f"http://{host}"):
            await self._error(send, 403, "console_origin_refused",
                              "The request comes from another site")
            return
        if path.startswith(API_PREFIX):
            await self._api(scope, receive, send, path[len(API_PREFIX):], method, host)
        else:
            await self._static(send, path, method)

    def _host(self, scope: Scope, port: int) -> str | None:
        """The request's ``Host`` when it names this service on a loopback name, else None."""
        hosts = _header(scope, b"host")
        if len(hosts) != 1:
            return None
        host = hosts[0].decode("latin-1").lower()
        allowed = {f"{name}:{port}" for name in ("127.0.0.1", "localhost", "[::1]")}
        return host if host in allowed else None

    async def _code(self, scope: Scope, receive: Receive, send: Send,
                    server: tuple[str, int]) -> None:
        """``POST /agent/console/code``: a one-time code for a holder of the token."""
        if scope["method"] != "POST":
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        if not self.gateway.authenticated(scope):
            await self._error(send, 401, "authentication_failed", "Authentication failed")
            return
        body = await _read(receive, MAX_BODY)
        request = _json_object(body) if body else ({} if body == b"" else None)
        show = None if request is None else request.get("show_tray", False)
        if request is None or not isinstance(show, bool):
            await self._error(send, 400, "invalid_request",
                              'The body is {} or {"show_tray": true}')
            return
        if show and self.tray is not None:
            await self._tray_call("show")
        code = self.auth.mint_code()
        await self._answer(send, 200, {
            "code": code, "url": console_link(server[1], code, host=server[0]),
            "expires_in_s": CODE_TTL_MS // 1000})

    async def _static(self, send: Send, path: str, method: str) -> None:
        if method not in ("GET", "HEAD"):
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        if path == CONSOLE_ROOT:
            await self._answer(send, 302, None, body=b"", headers=[(b"location", b"/console/")])
            return
        name = path[len(CONSOLE_ROOT) + 1:]
        if f"{name}/index.html" in self.files:
            # A page folder named without its slash: its relative links need the slash.
            await self._answer(send, 302, None, body=b"", headers=[
                (b"location", f"{CONSOLE_ROOT}/{name}/".encode("ascii"))])
            return
        if name == "" or name.endswith("/"):
            name += "index.html"
        found = self.files.get(name)
        if found is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        data, kind = found
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", kind.encode("ascii")),
            (b"content-length", str(len(data)).encode()),
            (b"cache-control", b"no-store" if name in NO_STORE_FILES else b"no-cache"),
            *SECURITY_HEADERS,
        ]})
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else data})

    # API --------------------------------------------------------------------------
    async def _api(self, scope: Scope, receive: Receive, send: Send, route: str,
                   method: str, host: str) -> None:
        wanted = API_ROUTES.get(route)
        if wanted is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        if method != wanted:
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        sessions = _cookie_sessions(scope)
        if route == "session":
            await self._session(scope, receive, send)
            return
        if route == "logout":
            for session in sessions:
                self.auth.drop(session)
            await self._answer(send, 200, {"ok": True}, headers=[
                (b"content-type", b"application/json"),
                (b"set-cookie", f"{COOKIE}=; Path={CONSOLE_ROOT}; HttpOnly; SameSite=Strict; "
                                "Max-Age=0".encode("ascii"))])
            return
        keys = _header(scope, KEY_HEADER)
        key = keys[0].decode("latin-1") if len(keys) == 1 else None
        if not any(self.auth.session_ok(session, key) for session in sessions):
            await self._error(send, 401, "console_session_required",
                              "Open QuoteMem from the tray icon, or run `quotemem open`")
            return
        if method == "GET":
            if route.startswith("cloud/"):
                await self._cloud(send, route, {})
                return
            await self._read_route(scope, send, route)
            return
        types = _header(scope, b"content-type")
        if len(types) != 1 or types[0].decode(
                "latin-1").split(";", 1)[0].strip().lower() != "application/json":
            await self._error(send, 403, "console_csrf", "Send Content-Type: application/json")
            return
        body = await _read(receive, MAX_ADD_BODY if route == "add" else MAX_BODY)
        if body is None:
            await self._error(send, 413, "payload_too_large", "The request body is too large")
            return
        request = _json_object(body)
        if request is None:
            await self._error(send, 400, "invalid_request", "The body is one JSON object")
            return
        await self._write_route(scope, send, route, request, host, key)

    async def _session(self, scope: Scope, receive: Receive, send: Send) -> None:
        client = cast(tuple[str, int], scope["client"])
        server = cast(tuple[str, int], scope["server"])
        owner = await asyncio.to_thread(self.peer_uid, (client[0], client[1]),
                                        (server[0], server[1]))
        if owner is not None and owner != os.geteuid():
            # The code stays valid: the page of this service's own user can still trade it.
            self.gateway.log({"event": "console_session", "ok": False,
                              "code": "console_other_user"})
            await self._error(send, 403, "console_other_user",
                              "This connection belongs to another user of this computer")
            return
        body = await _read(receive, MAX_BODY)
        request = _json_object(body) if body is not None else None
        signed = self.auth.redeem(None if request is None else request.get("code"))
        self.gateway.log({"event": "console_session", "ok": signed is not None})
        if signed is None:
            await self._error(send, 401, "console_code_invalid",
                              "This sign-in link was used or has expired; open QuoteMem again")
            return
        session, key = signed
        await self._answer(send, 200, {"ok": True, "key": key}, headers=[
            (b"content-type", b"application/json"),
            (b"set-cookie", f"{COOKIE}={session}; Path={CONSOLE_ROOT}; HttpOnly; "
                            f"SameSite=Strict; Max-Age={SESSION_TTL_MS // 1000}"
                            .encode("ascii"))])

    async def _read_route(self, scope: Scope, send: Send, route: str) -> None:
        now = self.tracker.now_ms()
        if route == "overview":
            document = await self.gateway.status_document()
            facts = dict(self.info())
            host = _header(scope, b"host")[0].decode("latin-1").lower()
            facts["url"] = f"http://{host}/console/"
            document["console"] = {name: facts.get(name) for name in INFO_FIELDS}
            document["clients"] = self.tracker.summary()
            document["tray"] = await self._tray_call(None)
            await self._answer(send, 200, document)
        elif route == "clients":
            await self._answer(send, 200, {"now_ms": now, "active_window_ms": ACTIVE_WINDOW_MS,
                                           "clients": self.tracker.clients()})
        elif route == "providers":
            if self.providers is None:
                await self._error(send, 404, "not_found", "Not found")
                return
            await self._answer(send, 200, await asyncio.to_thread(self.providers.view))
        elif route == "imports":
            await self._import(send, "status", {})
        elif route == "activity":
            query = parse_qs(cast(bytes, scope.get("query_string", b"")).decode("latin-1"))
            after, limit = _integer(query, "after", 0), _integer(query, "limit", 100)
            if after is None or limit is None or after < 0 or not 1 <= limit <= MAX_ACTIVITY:
                await self._error(send, 400, "invalid_request",
                                  f"after is a sequence number, limit 1 to {MAX_ACTIVITY}")
                return
            await self._answer(send, 200, self.tracker.events(after, limit))
        else:
            await self._users(send)

    async def _users(self, send: Send) -> None:
        store, default = self.gateway.store, self.gateway.default_user_id
        if store is None or self.gateway.inner is None or not store.open:
            await self._error(send, 503, "service_unhealthy", "The store is not open",
                              [(b"retry-after", b"5")])
            return
        try:
            known = await asyncio.to_thread(store.user_ids)
        except QuoteMemError as error:
            await self._error(send, 503, error.code, "The store cannot list its users",
                              [(b"retry-after", b"5")])
            return
        # Only the store's users: the page adds the default user when the store has none of it,
        # so it can open on a user who has memories instead.
        first = [default] if default in known else []
        await self._answer(send, 200, {"default_user_id": default,
                                       "multi_user": self.gateway.main_user is None, "users": [
            {"user_id": user, "default": user == default}
            for user in [*first, *(user for user in known if user != default)]]})

    async def _cloud(self, send: Send, route: str, request: dict[str, object], *,
                     session_key: str | None = None) -> None:
        """``cloud/<action>``: one cloud copy action (``quotemem.cloud.routes``); 404 without
        a cloud copy."""
        from quotemem.cloud.routes import answer

        cloud = self.gateway.cloud
        if cloud is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        store = self.gateway.store
        opened = store is not None and self.gateway.inner is not None and store.open
        status, document, headers = await asyncio.to_thread(
            answer, cloud, route[len("cloud/"):], request, store_open=opened,
            session_key=session_key)
        await self._answer(send, status, document,
                           headers=[(b"content-type", b"application/json"), *headers])

    async def _import(self, send: Send, action: str, request: dict[str, object]) -> None:
        """``imports`` and ``import/<action>``: the past-history import
        (``quotemem.agent.import_routes``); 404 without one."""
        from quotemem.agent.import_routes import answer
        imports = self.gateway.imports
        if imports is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        status, document = await asyncio.to_thread(answer, imports, action, request)
        await self._answer(send, status, document)

    async def _tray_call(self, action: str | None) -> dict[str, object]:
        """Show or hide the tray icon (None: neither); its state afterwards."""
        tray = self.tray
        if tray is None:
            return {"available": False, "visible": False, "reason": "unavailable"}
        try:
            if action == "show":
                await asyncio.to_thread(tray.show)
            elif action == "hide":
                await asyncio.to_thread(tray.hide)
            state = tray.state()
        except Exception as error:  # noqa: BLE001 - the tray never fails the console
            return {"available": False, "visible": False, "reason": type(error).__name__}
        reason = state.get("reason")
        return {"available": state.get("available") is True,
                "visible": state.get("visible") is True,
                "reason": reason if isinstance(reason, str) else None}

    async def _write_route(self, scope: Scope, send: Send, route: str,
                           request: dict[str, object], host: str, key: str | None) -> None:
        if route.startswith("cloud/"):
            assert key is not None
            await self._cloud(send, route, request, session_key=key)
            return
        if route.startswith("import/"):
            await self._import(send, route[len("import/"):], request)
            return
        if route == "tray":
            visible = request.get("visible")
            if not isinstance(visible, bool):
                await self._error(send, 400, "invalid_request", 'The body is {"visible": bool}')
                return
            await self._answer(send, 200, {"tray": await self._tray_call(
                "show" if visible else "hide")})
            return
        if route in GRAPH_ROUTES:
            # The memory universe's reads: the gateway checks the body and scopes it to its
            # user_id, as for the memory list.
            await self._relay(scope, send, GRAPH_ROUTES[route], request)
            return
        if route == "memories":
            await self._relay(scope, send, "/memory/list", request)
            return
        if route == "providers/change":
            await self._providers(send, request)
            return
        user = request.get("user_id")
        memory = request.get("memory_id")
        if not isinstance(user, str) or not user:
            await self._error(send, 400, "invalid_request", "user_id is required")
            return
        if route == "history" or route == "provenance":
            if not isinstance(memory, str):
                await self._error(send, 400, "invalid_request", "memory_id is required")
                return
            if route == "history":
                answer = await self._proxy(scope, "/memory/history", {
                    "schema_version": 3, "user_id": user, "memory_id": memory})
            else:
                answer = await self._proxy(scope, "/memory/provenance", {
                    "schema_version": 2, "user_id": user,
                    "target": {"kind": "memory", "memory_id": memory}})
            status, headers, body = answer
            if status == 200:
                body = await self._with_sources(scope, user, body)
            await self._answer(send, status, None, headers=headers, body=body)
        elif route == "search":
            await self._relay(scope, send, "/memory/search", {
                key: value for key, value in request.items()
                if key in ("user_id", "query", "top_k")})
        elif route == "add":
            await self._add(scope, send, user, request)
        elif route == "forget/prepare":
            await self._prepare(scope, send, user, request)
        elif route == "forget/confirm":
            confirmation = request.get("confirmation")
            if not isinstance(confirmation, dict) or cast(
                    dict[str, object], confirmation).get("user_id") != user:
                await self._error(send, 400, "invalid_request",
                                  "Send the prepare's confirmation of this user unchanged")
                return
            await self._relay(scope, send, "/memory/forget/confirm",
                              cast(dict[str, object], confirmation))
        else:
            await self._relay(scope, send, "/agent/admin/delete-user", {
                "user_id": user, "confirm": request.get("confirm")})

    async def _providers(self, send: Send, request: dict[str, object]) -> None:
        """Change the provider settings; a refusal names its code and the setting, never a
        value (`ProviderSettings.change`)."""
        if self.providers is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        try:
            answer = await asyncio.to_thread(self.providers.change, request)
        except QuoteMemError as error:
            await self._error(send, 400, error.code, str(error))
            return
        except OSError as error:
            await self._error(send, 500, "settings_not_saved",
                              f"The settings file could not be written ({type(error).__name__})")
            return
        self.gateway.log({"event": "provider_settings", "ok": True,
                          "saved": answer.get("saved")})
        await self._answer(send, 200, answer)

    async def _add(self, scope: Scope, send: Send, user: str,
                   request: dict[str, object]) -> None:
        text, session = request.get("text"), request.get("session_id")
        if not isinstance(text, str) or not text.strip() or not (
                session is None or isinstance(session, str) and session):
            await self._error(send, 400, "invalid_request",
                              "text is required; session_id is optional")
            return
        now = datetime.now(UTC)
        await self._relay(scope, send, "/memory/add", {
            "user_id": user,
            "session_id": session or f"console-{local_day(int(now.timestamp() * 1000))}",
            "messages": [{"role": "user", "content": text,
                          "timestamp": now.isoformat(timespec="milliseconds")
                          .replace("+00:00", "Z")}],
        })

    async def _prepare(self, scope: Scope, send: Send, user: str,
                       request: dict[str, object]) -> None:
        statement, memory = request.get("statement"), request.get("memory_id")
        body: dict[str, object] = {
            "schema_version": 1, "user_id": user, "client_session_id": CONSOLE_CLIENT,
            "request_id": f"console-{secrets.token_hex(12)}"}
        if isinstance(statement, str) == isinstance(memory, str):
            await self._error(send, 400, "invalid_request",
                              "Name exactly one of statement or memory_id")
            return
        if isinstance(statement, str):
            body["statement"] = statement
        else:
            revision = request.get("expected_revision_id")
            if not isinstance(revision, str):
                status, headers, answer = await self._proxy(scope, "/memory/history", {
                    "schema_version": 3, "user_id": user, "memory_id": memory})
                if status != 200:
                    await self._answer(send, status, None, headers=headers, body=answer)
                    return
                revision = _head_revision(answer, cast(str, memory))
                if revision is None:
                    await self._error(send, 404, "memory_not_found",
                                      "This memory has no readable current version")
                    return
            body.update(memory_id=memory, expected_revision_id=revision)
        await self._relay(scope, send, "/memory/forget/prepare", body)

    async def _with_sources(self, scope: Scope, user: str, body: bytes) -> bytes:
        """A History or Provenance answer with the ``source`` of each memory it names: on
        ``data`` (for its ``memory_id``; null when it names none) and on each of ``data``'s
        ``entries``. The body is returned as it was when it is not such an answer."""
        document = _json_object(body)
        data = None if document is None else document.get("data")
        if document is None or not isinstance(data, dict):
            return body
        fields = cast(dict[str, object], data)
        entries = [cast(dict[str, object], entry)
                   for entry in cast(list[object], fields.get("entries") or [])
                   if isinstance(entry, dict)] if isinstance(fields.get("entries"), list) else []
        named = [value for value in (fields.get("memory_id"),
                                     *(entry.get("memory_id") for entry in entries))
                 if isinstance(value, str)]
        found = await self.gateway.sources_of(scope, user, dict.fromkeys(named))
        memory = fields.get("memory_id")
        fields["source"] = found.get(memory) if isinstance(memory, str) else None
        for entry in entries:
            identity = entry.get("memory_id")
            entry["source"] = found.get(identity) if isinstance(identity, str) else None
        return json.dumps(document, ensure_ascii=False).encode("utf-8")

    async def _relay(self, scope: Scope, send: Send, route: str,
                     body: Mapping[str, object]) -> None:
        """Run ``body`` through the gateway at ``route``; send its answer as it is."""
        status, headers, answer = await self._proxy(scope, route, body)
        await self._answer(send, status, None, headers=headers, body=answer)

    async def _proxy(self, scope: Scope, route: str, body: Mapping[str, object],
                     ) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
        """Run one request through the gateway as the console; its status, headers and body.

        The request carries the service token and ``x-quotemem-client: console`` and is
        marked as the console's own (`CONSOLE_SCOPE`); its ``receive`` hands over the body,
        then waits until the answer is complete before it reports a disconnect.
        """
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hosts = _header(scope, b"host")
        sub: Scope = {
            **scope, "method": "POST", "path": route, "raw_path": route.encode("ascii"),
            "query_string": b"", CONSOLE_SCOPE: True, "headers": [
                (b"authorization", f"Bearer {self.gateway.credentials.secret}".encode("ascii")),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
                (CLIENT_HEADER, CONSOLE_CLIENT.encode("ascii")),
                *((b"host", host) for host in hosts[:1]),
            ]}
        pending: list[Message] = [{"type": "http.request", "body": payload, "more_body": False}]
        answer: list[Message] = []
        done = asyncio.Event()

        async def receive() -> Message:
            if pending:
                return pending.pop(0)
            await done.wait()
            return {"type": "http.disconnect"}

        async def collect(message: Message) -> None:
            answer.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                done.set()

        try:
            await self.gateway(sub, receive, collect)
        except Exception as error:  # noqa: BLE001 - the console reports it as a failure
            write_line({"event": "console_request_failed", "error": type(error).__name__})
        finally:
            done.set()
        starts = [message for message in answer if message["type"] == "http.response.start"]
        if not starts:
            return 500, [(b"content-type", b"application/json")], json.dumps({
                "code": "internal_error", "message": "The service did not answer"}).encode()
        kept = [(name, value) for name, value in cast(
            list[tuple[bytes, bytes]], starts[0].get("headers", []))
            if name.lower() in (b"content-type", b"retry-after", b"x-quotemem-forgets")]
        if not any(name.lower() == b"content-type" for name, _ in kept):
            kept.insert(0, (b"content-type", b"application/json"))
        data = b"".join(cast(bytes, message.get("body", b"")) for message in answer
                        if message["type"] == "http.response.body")
        return cast(int, starts[0]["status"]), kept, data


def _json_object(body: bytes | None) -> dict[str, object] | None:
    if body is None:
        return None
    try:
        value: object = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _integer(query: dict[str, list[str]], name: str, default: int) -> int | None:
    values = query.get(name)
    if not values:
        return default
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,12}", values[0]):
        return None
    return int(values[0])


def _head_revision(answer: bytes, memory_id: str) -> str | None:
    """The newest readable version's revision id of ``memory_id`` in a History answer."""
    document = _json_object(answer)
    data = None if document is None else document.get("data")
    entries = cast(dict[str, Any], data).get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return None
    for entry in cast(list[object], entries):
        if not isinstance(entry, dict):
            continue
        fields = cast(dict[str, object], entry)
        revision = fields.get("revision_id")
        if fields.get("memory_id") == memory_id and fields.get("redacted") is not True \
                and isinstance(revision, str):
            return revision
    return None
