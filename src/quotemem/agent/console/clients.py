"""Which tools use the memory service, and what they did lately; never content.

Every request a plugin, an MCP server or a command sends names its tool in the header
``x-quotemem-client: <tool>[/<version>]`` (`parse_client`): ``<tool>`` is 1 to 48 of
``a-z 0-9 . _ : -`` starting with a letter or digit, ``<version>`` 1 to 32 of
``0-9 A-Z a-z . _ + -``. The MCP server adds its client's name after a colon
(``mcp:cursor``). A missing or malformed header counts as ``unknown``, and so does
``console`` from outside: only the console's own requests, which the service makes
itself (`CONSOLE_SCOPE`), are ``console``.

``ClientTracker`` keeps one record per client id as it is shown
(`quotemem.core.tool_names.shown_tool`: a label that is no known agent's is kept as
``other``, without its version, since a label may hold words a forget takes): its latest
version, when it was first and last seen, the requests in flight, the users it named, counts
by kind (in all and today, reset at local midnight) and its latest route and status. Its
state is:

- ``active`` while a request of it is in flight or ended in the last minute;
- ``connected`` when it was seen in the last 15 minutes;
- ``idle`` otherwise.

``sessions_recent`` counts the distinct Add ``session_id`` values of the last 15 minutes.
Each finished request also becomes one event of a ring buffer of 1,000 (`events`), in
memory only: client, kind, route, user id, status, duration and the Add's outcome.
A partial Add includes counts by reason code when the items are known.

The records persist, without ``in_flight`` and ``sessions_recent``, in
``<data-dir>/console/clients.json`` (`CLIENTS_FILE`): mode 600, replaced atomically,
written at most every 10 seconds (`flush_due`) and at shutdown. A damaged file starts
the records again. The file holds tool ids, versions, counts, times and user ids;
no memory, quote or query.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, cast

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file
from quotemem.core.tool_names import DIARY_CLIENT, OTHER_TOOL, shown_tool

type Kind = Literal["add", "search", "forget", "history", "provenance", "list", "graph", "source",
                     "admin", "assist", "other"]
type State = Literal["active", "connected", "idle"]

CLIENT_HEADER: Final = b"x-quotemem-client"
CONSOLE_SCOPE: Final = "quotemem.console"
"""The ASGI scope key the console sets on the requests it makes itself; no client sets it."""
CONSOLE_CLIENT: Final = "console"
UNKNOWN_CLIENT: Final = "unknown"
CLIENTS_FILE: Final = Path("console") / "clients.json"
"""The records' file, relative to the data directory."""
ACTIVE_MS: Final = 60_000
ACTIVE_WINDOW_MS: Final = 900_000
"""How long after its last request a client counts as connected, and its sessions recent."""
EVENT_CAPACITY: Final = 1_000
FLUSH_INTERVAL_MS: Final = 10_000
MAX_CLIENTS: Final = 64
"""Records kept; the client seen longest ago goes first."""
MAX_USERS: Final = 16
"""User ids kept per client, the latest first."""
MAX_SESSIONS: Final = 256
"""Recent Add sessions kept per client."""
COUNTS: Final = ("add", "search", "forget", "read", "error")
_CLIENT = re.compile(r"([a-z0-9][a-z0-9._:-]{0,47})(?:/([0-9A-Za-z._+-]{1,32}))?")
ROUTE_KINDS: Final[dict[str, Kind]] = {
    "/memory/add": "add", "/memory/search": "search",
    "/memory/forget/prepare": "forget", "/memory/forget/confirm": "forget",
    "/memory/history": "history", "/memory/provenance": "provenance", "/memory/list": "list",
    "/memory/graph": "graph", "/memory/sessions": "source", "/memory/messages": "source",
    "/memory/neighbourhood": "source",
    "/agent/admin/delete-user": "admin", "/agent/admin/repair": "admin",
    "/console/assist": "assist",
}
"""The kind of each tracked route; any other is ``other``. ``/memory/graph/mark``, which an
open memory universe page asks every 30 seconds, is left out, so it never fills `events`."""
TRACKED_ROUTES: Final = frozenset({*ROUTE_KINDS, "/agent/status", "/memory/add-results"})
"""The routes whose authenticated requests are tracked."""
_COUNTED: Final[dict[Kind, str]] = {
    "add": "add", "search": "search", "forget": "forget",
    "history": "read", "provenance": "read", "list": "read", "graph": "read", "source": "read",
}


def parse_client(headers: Sequence[tuple[bytes, bytes]], *, internal: bool = False,
                 ) -> tuple[str, str | None]:
    """The client id and version a request names in ``x-quotemem-client``.

    Args:
        headers: The request's ASGI headers.
        internal: Whether the console made the request itself (`CONSOLE_SCOPE`); only then
            do ``console`` and ``quotemem-diary`` count as such.

    Returns:
        ``(id, version)``; ``("unknown", None)`` for no header, more than one, a
        malformed one, or a console client from outside.
    """
    values = [value for name, value in headers if name.lower() == CLIENT_HEADER]
    if len(values) != 1:
        return UNKNOWN_CLIENT, None
    match = _CLIENT.fullmatch(values[0].decode("latin-1").strip())
    if match is None:
        return UNKNOWN_CLIENT, None
    tool = match.group(1)
    if (tool in (CONSOLE_CLIENT, DIARY_CLIENT)) != internal:
        return UNKNOWN_CLIENT, None
    return tool, match.group(2)


def valid_client(client: object, version: object) -> bool:
    """Whether ``(client, version)`` is a pair `parse_client` can give."""
    if not isinstance(client, str) or (version is not None and not isinstance(version, str)):
        return False
    return _known_id(client) and (
        version is None or _CLIENT.fullmatch(f"x/{version}") is not None)


def local_day(at_ms: int) -> str:
    """The local calendar day of an epoch-millisecond time, as ``YYYY-MM-DD``."""
    return time.strftime("%Y-%m-%d", time.localtime(at_ms / 1000))


def _zero() -> dict[str, int]:
    return dict.fromkeys(COUNTS, 0)


@dataclass
class _Client:
    id: str
    version: str | None
    first_seen_ms: int
    last_seen_ms: int
    last_end_ms: int | None = None
    in_flight: int = 0
    users: list[str] = field(default_factory=lambda: [])
    counts: dict[str, int] = field(default_factory=_zero)
    today: dict[str, int] = field(default_factory=_zero)
    last_route: str | None = None
    last_status: int | None = None
    sessions: dict[str, int] = field(default_factory=lambda: {})


@dataclass
class TrackedCall:
    """One request being tracked (`ClientTracker.begin`); `ClientTracker.identify` may name
    its user and Add session once the request body is read."""

    client_id: str
    route: str
    kind: Kind
    started_ms: int
    started: float
    user_id: str | None = None
    session_id: str | None = None


class ClientTracker:
    """The clients of one service and their recent requests; thread-safe.

    Args:
        path: The records' file, or None to keep them in memory only.
        clock_ms: The wall clock in epoch milliseconds.
        day: The local day of a time (`local_day`; tests replace it).
    """

    def __init__(
        self, path: Path | None, *,
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        day: Callable[[int], str] = local_day,
    ) -> None:
        self._path = path
        self._clock_ms = clock_ms
        self._day_of = day
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._clients: dict[str, _Client] = {}
        self._events: deque[dict[str, object]] = deque(maxlen=EVENT_CAPACITY)
        self._seq = 0
        self._dirty = False
        self._flushed_ms = clock_ms()
        self._day = day(self._flushed_ms)
        self._load()

    # Requests ---------------------------------------------------------------------
    def begin(self, client_id: str, version: str | None, route: str,
              user_id: str | None = None, session_id: str | None = None) -> TrackedCall:
        """Start tracking one request of ``client_id`` to the public ``route``. A client is
        kept and shown by `shown_tool`: any label but a known agent's is ``other``, without
        its version (a label may hold words a forget takes)."""
        client_id = shown_tool(client_id)
        if client_id == OTHER_TOOL:
            version = None
        now = self._clock_ms()
        with self._lock:
            self._roll(now)
            client = self._clients.get(client_id)
            if client is None:
                client = self._clients[client_id] = _Client(client_id, version, now, now)
                self._trim()
            if version is not None:
                client.version = version
            client.last_seen_ms = now
            client.in_flight += 1
            self._dirty = True
        return TrackedCall(client_id, route, ROUTE_KINDS.get(route, "other"), now,
                           time.monotonic(), user_id, session_id)

    def identify(self, call: TrackedCall, *, user_id: str | None = None,
                 session_id: str | None = None) -> None:
        """Name the user and Add session of a tracked request, once its body is read."""
        if user_id is not None:
            call.user_id = user_id
        if session_id is not None:
            call.session_id = session_id

    def end(self, call: TrackedCall, status: int, outcome: str | None = None,
            reasons: dict[str, int] | None = None) -> None:
        """Finish one tracked request: count it and record its event.

        A 401 answer is not counted (the gateway tracks authenticated requests only).
        """
        now = self._clock_ms()
        duration = round((time.monotonic() - call.started) * 1000, 1)
        with self._lock:
            self._roll(now)
            client = self._clients.get(call.client_id)
            if client is None:  # trimmed meanwhile
                client = self._clients[call.client_id] = _Client(call.client_id, None, now, now)
                client.in_flight = 1
                self._trim()
            client.in_flight = max(0, client.in_flight - 1)
            client.last_seen_ms = now
            self._dirty = True
            if status == 401:
                return
            client.last_end_ms = now
            client.last_route, client.last_status = call.route, status
            counted = "error" if status >= 400 else _COUNTED.get(call.kind)
            if counted is not None:
                client.counts[counted] += 1
                client.today[counted] += 1
            if call.user_id is not None:
                if call.user_id in client.users:
                    client.users.remove(call.user_id)
                client.users.insert(0, call.user_id)
                del client.users[MAX_USERS:]
            if call.kind == "add" and call.session_id is not None and status < 400:
                client.sessions[call.session_id] = now
                if len(client.sessions) > MAX_SESSIONS:
                    oldest = min(client.sessions, key=lambda key: client.sessions[key])
                    del client.sessions[oldest]
            if call.kind != "add":
                outcome, reasons = None, None
            self._seq += 1
            self._events.append({
                "seq": self._seq, "at_ms": call.started_ms, "client": call.client_id,
                "kind": call.kind, "route": call.route, "user_id": call.user_id,
                "status": status, "duration_ms": duration,
                "outcome": outcome, **({"reasons": reasons} if reasons else {}),
            })

    # Reads ------------------------------------------------------------------------
    def now_ms(self) -> int:
        """The tracker's clock, in epoch milliseconds."""
        return self._clock_ms()

    def _state(self, client: _Client, now: int) -> State:
        if client.in_flight > 0 or (
                client.last_end_ms is not None and now - client.last_end_ms <= ACTIVE_MS):
            return "active"
        return "connected" if now - client.last_seen_ms <= ACTIVE_WINDOW_MS else "idle"

    def clients(self) -> list[dict[str, object]]:
        """Every client, the active first, then by the time last seen, latest first."""
        now = self._clock_ms()
        rank = {"active": 0, "connected": 1, "idle": 2}
        with self._lock:
            self._roll(now)
            listed: list[dict[str, object]] = []
            for client in self._clients.values():
                state = self._state(client, now)
                listed.append({
                    "id": client.id, "tool": client.id.split(":", 1)[0],
                    "version": client.version, "state": state,
                    "first_seen_ms": client.first_seen_ms, "last_seen_ms": client.last_seen_ms,
                    "in_flight": client.in_flight,
                    "sessions_recent": sum(1 for at in client.sessions.values()
                                           if now - at <= ACTIVE_WINDOW_MS),
                    "users": list(client.users), "counts": dict(client.counts),
                    "today": dict(client.today), "last_route": client.last_route,
                    "last_status": client.last_status,
                })
        listed.sort(key=lambda entry: (rank[cast(str, entry["state"])],
                                       -cast(int, entry["last_seen_ms"])))
        return listed

    def summary(self) -> dict[str, int]:
        """How many clients are active, connected (active ones included) and known.

        The console itself is left out: it is how the owner looks, not a tool using memory.
        """
        states = [entry["state"] for entry in self.clients()
                  if entry["id"] not in (CONSOLE_CLIENT, DIARY_CLIENT)]
        return {"active": states.count("active"),
                "connected": sum(1 for state in states if state != "idle"),
                "known": len(states)}

    def events(self, after: int = 0, limit: int = 100) -> dict[str, object]:
        """The oldest ``limit`` events after sequence number ``after``, oldest first, so a
        reader that asks again after ``last_seq`` while a page comes back full misses none.

        Returns:
            ``{"now_ms", "last_seq", "events"}``; ``last_seq`` is the last returned event's
            number, or the newest event's when none is returned.
        """
        now = self._clock_ms()
        with self._lock:
            newer = [event for event in self._events if cast(int, event["seq"]) > after]
            page = [dict(event) for event in newer[:limit]] if limit > 0 else []
            return {"now_ms": now, "last_seq": cast(int, page[-1]["seq"]) if page else self._seq,
                    "events": page}

    # Persistence ------------------------------------------------------------------
    def _roll(self, now: int) -> None:
        """Start a new day's counts after local midnight (the lock is held)."""
        today = self._day_of(now)
        if today != self._day:
            self._day = today
            for client in self._clients.values():
                client.today = _zero()
            self._dirty = True

    def _trim(self) -> None:
        while len(self._clients) > MAX_CLIENTS:
            idle = [client for client in self._clients.values() if client.in_flight == 0]
            oldest = min(idle or self._clients.values(), key=lambda client: client.last_seen_ms)
            del self._clients[oldest.id]

    def flush_due(self) -> bool:
        """Whether records changed and the last write is at least 10 seconds old."""
        with self._lock:
            return (self._dirty and self._path is not None
                    and self._clock_ms() - self._flushed_ms >= FLUSH_INTERVAL_MS)

    def flush(self) -> None:
        """Write the records now when they changed; a failed write is retried later."""
        path = self._path
        if path is None:
            return
        with self._write_lock:
            with self._lock:
                if not self._dirty:
                    return
                self._dirty = False
                self._flushed_ms = self._clock_ms()
                document = {"format_version": 1, "day": self._day, "clients": {
                    client.id: {
                        "version": client.version, "first_seen_ms": client.first_seen_ms,
                        "last_seen_ms": client.last_seen_ms, "users": list(client.users),
                        "counts": dict(client.counts), "today": dict(client.today),
                        "last_route": client.last_route, "last_status": client.last_status,
                    } for client in self._clients.values()}}
            try:
                ensure_private_directory(path.parent)
                staged = path.with_name(path.name + ".tmp")
                if staged.exists() or staged.is_symlink():
                    staged.unlink()
                descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    stream.write(json.dumps(document, sort_keys=True) + "\n")
                os.replace(staged, path)
            except (OSError, QuoteMemError):
                with self._lock:
                    self._dirty = True

    def _load(self) -> None:
        path = self._path
        if path is None or not (path.exists() or path.is_symlink()):
            return
        try:
            descriptor = open_private_file(path, os.O_RDONLY)
            with os.fdopen(descriptor, "rb") as stream:
                raw: object = json.loads(stream.read(4 * 1_048_576))
        except (OSError, ValueError, RecursionError, QuoteMemError):
            return  # a damaged file starts the records again
        if not isinstance(raw, dict):
            return
        document = cast(dict[str, object], raw)
        stored = document.get("clients")
        if not isinstance(stored, dict):
            return
        same_day = document.get("day") == self._day
        for key, value in cast(dict[object, object], stored).items():
            if not isinstance(key, str) or not isinstance(value, dict) or not _known_id(key):
                continue
            if shown_tool(key) != key:
                continue  # kept under a label it is no longer shown by (`begin`)
            record = _restored(key, cast(dict[str, object], value), same_day=same_day)
            if record is not None:
                self._clients[key] = record
        self._trim()


def _count(value: object) -> int:
    return value if type(value) is int and value >= 0 else 0


def _restored(client_id: str, value: dict[str, object], *, same_day: bool) -> _Client | None:
    """One stored record, or None when its times are missing."""
    first, last = value.get("first_seen_ms"), value.get("last_seen_ms")
    if type(first) is not int or type(last) is not int:
        return None
    version = value.get("version")
    users = value.get("users")
    counts = value.get("counts")
    today = value.get("today")
    route = value.get("last_route")
    status = value.get("last_status")
    return _Client(
        client_id,
        version if isinstance(version, str) and valid_client(client_id, version) else None,
        first, last,
        users=[user for user in cast(list[object], users) if isinstance(user, str)][:MAX_USERS]
        if isinstance(users, list) else [],
        counts={name: _count(cast(dict[str, object], counts).get(name)) for name in COUNTS}
        if isinstance(counts, dict) else _zero(),
        today={name: _count(cast(dict[str, object], today).get(name)) for name in COUNTS}
        if same_day and isinstance(today, dict) else _zero(),
        last_route=route if isinstance(route, str) and route in TRACKED_ROUTES else None,
        last_status=status if type(status) is int else None,
    )


def _known_id(key: str) -> bool:
    """Whether a stored key is a client id `parse_client` can give."""
    match = _CLIENT.fullmatch(key)
    return match is not None and match.group(2) is None
