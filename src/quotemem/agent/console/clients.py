"""Which tools use the memory service, and what they did lately; never content.

**Who a request comes from** (`caller`) is read from what the request itself carries, the best
evidence first:

1. the header ``x-quotemem-client: <tool>[/<version>]`` (`CLIENT_HEADER`), which the plugins,
   the MCP server and the commands send. The MCP server puts its client's name after a colon
   (``mcp:cursor``). ``<tool>`` is any name, percent-encoded where a header cannot hold it
   (`_said`), and is read in its plain form (`quotemem.core.tool_names.plain_name`).
   ``<version>`` is 1 to 32 of ``0-9 A-Z a-z . _ + -``, else it is left out;
2. the first product of the ``User-Agent`` (``python-httpx/0.27``), which names the program or
   the library it calls with. A browser's ``Mozilla/5.0`` names nobody.

A name is never read from an Add's ``session_id``: before its colon stands a tool, but as well
a person, a chat or a date. A name holding a credential, an email address or a phone number is
no name. Without evidence the tool is ``unknown``. No evidence makes a request count as the
console or the diary (`CONSOLE_SCOPE`) or as an import (`IMPORT_SCOPE`): the service marks the
requests it makes itself. The commands run in a process of their own, so ``quotemem-cli`` counts
from the header, and only from there.

``ClientTracker`` keeps one record per tool: its latest version, when it was first and last
seen, the requests in flight, the users it named, counts by kind (in all and today, reset at
local midnight) and its latest route and status. Its state is:

- ``active`` while a request of it is in flight or ended in the last minute;
- ``connected`` when it was seen in the last 15 minutes;
- ``idle`` otherwise.

``sessions_recent`` counts the distinct Add ``session_id`` values of the last 15 minutes.
Each finished request also becomes one event of a ring buffer of 1,000 (`events`), in
memory only: client, kind, route, user id, status, duration and the Add's outcome.
An Add sent again to read its result is not another Add: it is not counted, and only its
final answer is an event.
A partial Add includes counts by reason code when the items are known.

A tool is shown by `quotemem.core.tool_names.shown_tool`, checked at every read against the
forgets of every user, since the records are of all users: a name that may not be shown, or
cannot be checked now, reads ``other``. The record of a name found to hold what is hidden joins
``other`` for good, in memory and in the file (`ClientTracker.settle`). An erased user leaves
the records, the events and the file with their memories (`ClientTracker.drop_user`).

The records persist, without ``in_flight`` and ``sessions_recent``, in
``<data-dir>/console/clients.json`` (`CLIENTS_FILE`): mode 600, replaced atomically,
written at most every 10 seconds (`flush_due`) and at shutdown. A damaged file starts
the records again. The file holds tool ids that passed their last check, versions, counts,
times and user ids; no memory, quote or query.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Final, Literal, cast
from urllib.parse import unquote_to_bytes

from quotemem.agent.pii import name_has_pii
from quotemem.agent.secrets import secret_spans
from quotemem.core.clock import computer_ms, now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file
from quotemem.core.tool_names import (
    DIARY_CLIENT,
    OTHER_TOOL,
    SERVICE_CLIENTS,
    NameCheck,
    is_plain_name,
    own_name,
    plain_name,
    settled_tool,
    shown_tool,
    unchecked,
)

type Kind = Literal["add", "search", "forget", "history", "provenance", "list", "graph", "source",
                     "admin", "assist", "other"]
type State = Literal["active", "connected", "idle"]

CLIENT_HEADER: Final = b"x-quotemem-client"
CONSOLE_SCOPE: Final = "quotemem.console"
"""The ASGI scope key the console sets on the requests it makes itself; no client sets it."""
IMPORT_SCOPE: Final = "quotemem.import"
"""The ASGI scope key a past-history import sets on its own requests; no client sets it."""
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
"""Records kept of tools with a name of their own (`ClientTracker._trim` says which go first).
The service's own words and the known agents (`own_name`) are a closed set and have no limit."""
MAX_USERS: Final = 16
"""User ids kept per client, the latest first."""
MAX_SESSIONS: Final = 256
"""Recent Add sessions kept per client."""
COUNTS: Final = ("add", "search", "forget", "read", "error")
_MAX_SAID: Final = 1_024
"""The bytes of the longest header read for a name. A longer one is not read, since a part of it
could end inside a word."""
_VERSION: Final = re.compile(r"[0-9A-Za-z._+-]{1,32}")
_PRODUCT: Final = re.compile(rb"([^\s/()]+)(?:/([^\s/()]+))?")
_NO_NAME: Final = frozenset({UNKNOWN_CLIENT, OTHER_TOOL})
_NO_PRODUCT: Final = frozenset({*SERVICE_CLIENTS, OTHER_TOOL, "mozilla"})
"""What the first product of a ``User-Agent`` never names: a client of the service, or the
word every browser begins with."""
ROUTE_KINDS: Final[dict[str, Kind]] = {
    "/memory/add": "add", "/memory/search": "search",
    "/memory/forget/prepare": "forget", "/memory/forget/confirm": "forget",
    "/memory/history": "history", "/memory/provenance": "provenance", "/memory/list": "list",
    "/memory/graph": "graph", "/memory/sessions": "source", "/memory/messages": "source",
    "/memory/neighbourhood": "source",
    "/agent/admin/delete-user": "admin", "/agent/admin/repair": "admin",
    "/console/assist": "assist",
}
"""The kind of each tracked route; any other is ``other``. ``/memory/graph/mark``, which every
visible page asks again and again, is left out, so it never fills `events`."""
_UNFINISHED: Final = frozenset({202, 429})
"""The answers of an acknowledged Add that is still processing."""
TRACKED_ROUTES: Final = frozenset({*ROUTE_KINDS, "/agent/status", "/memory/add-results"})
"""The routes whose authenticated requests are tracked."""
_COUNTED: Final[dict[Kind, str]] = {
    "add": "add", "search": "search", "forget": "forget",
    "history": "read", "provenance": "read", "list": "read", "graph": "read", "source": "read",
}


@dataclass(frozen=True, slots=True)
class Caller:
    """Who one request comes from (`caller`)."""

    tool: str
    version: str | None = None
    named: bool = False
    """Whether the request names its tool in `CLIENT_HEADER`."""


def caller(scope: Mapping[str, Any]) -> Caller:
    """Who the ASGI request ``scope`` comes from, by the best evidence it carries (see the
    module docstring)."""
    inside = next((key for key in (CONSOLE_SCOPE, IMPORT_SCOPE) if scope.get(key) is True), None)
    headers = cast(Sequence[tuple[bytes, bytes]], scope["headers"])
    # A header sent twice, or joined on the way, names a tool only when it says one name.
    said = {entry.strip() for value in _values(headers, CLIENT_HEADER)
            for entry in value.split(b",")} - {b""}
    if len(said) == 1:
        name, slash, version = said.pop().rpartition(b"/")
        tool = _plain_tool(_said(name if slash else version))
        if tool is not None and tool not in _NO_NAME and _origin(tool) == inside:
            return Caller(tool, _plain_version(_said(version)) if slash else None, named=True)
    if inside is None and (product := next(
            (_PRODUCT.match(value.strip()) for value in _values(headers, b"user-agent")), None)):
        tool = _plain_tool(_said(product.group(1)).replace(":", "-"))
        if tool is not None and tool not in _NO_PRODUCT and _origin(tool) is None:
            return Caller(tool, _plain_version(_said(product.group(2) or b"")))
    return Caller(UNKNOWN_CLIENT)


def _origin(tool: str) -> str | None:
    """The scope key a request must carry to be this tool; None for a tool outside."""
    if tool in (CONSOLE_CLIENT, DIARY_CLIENT):
        return CONSOLE_SCOPE
    return IMPORT_SCOPE if tool.partition(":")[0] == "import" else None


def _values(headers: Sequence[tuple[bytes, bytes]], wanted: bytes) -> list[bytes]:
    return [value for name, value in headers
            if name.lower() == wanted and len(value) <= _MAX_SAID]


def _said(word: bytes) -> str:
    """One word of a header as its program meant it: percent-encoded or not, in UTF-8, else in
    Latin-1, the bytes in which ``fetch`` writes a header. Each byte is some letter, so none of
    a name is lost."""
    raw = unquote_to_bytes(word)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return unicodedata.normalize("NFKC", text)


def _plain_tool(said: str) -> str | None:
    """The tool id of a name as it was said; None when no word of it is left or it holds what
    no name holds."""
    return None if _private(said) else plain_name(said)


def _plain_version(said: str) -> str | None:
    version = said.strip()
    return version if _VERSION.fullmatch(version) and not _private(version) else None


def _private(said: str) -> bool:
    """Whether a word a tool names itself by holds a credential, an email address or a phone
    number. It is read as it was said: a plain name no longer shows the form of one."""
    return name_has_pii(said) or bool(secret_spans(said))


def valid_client(client: object, version: object) -> bool:
    """Whether ``(client, version)`` is a pair `caller` can give."""
    return isinstance(client, str) and is_plain_name(client) and (
        version is None or isinstance(version, str) and _VERSION.fullmatch(version) is not None)


def local_day() -> str:
    """The local calendar day by the computer's clock, as ``YYYY-MM-DD``."""
    return time.strftime("%Y-%m-%d", time.localtime(computer_ms() / 1000))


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
    kept: tuple[str, str | None] | None = None
    """The name and version that passed the last check that could tell; None before one."""


type _Names = dict[tuple[str, str | None], tuple[str, str | None]]
"""How each tool, by its name and version, is shown (`shown_tool`)."""


def _shown(names: _Names, client_id: str, version: str | None) -> tuple[str, str | None]:
    """How one tool is shown; one seen since ``names`` were checked was not checked."""
    return names.get((client_id, version)) or shown_tool(client_id, version, unchecked)


def _joined(one: _Client, other: _Client) -> _Client:
    """The record of two tools shown by one name; it shares nothing with either."""
    first, last = sorted((one, other), key=lambda client: client.last_seen_ms)
    ends = [client.last_end_ms for client in (one, other) if client.last_end_ms is not None]
    return _Client(
        one.id, None, min(one.first_seen_ms, other.first_seen_ms), last.last_seen_ms,
        last_end_ms=max(ends, default=None), in_flight=one.in_flight + other.in_flight,
        users=list(dict.fromkeys([*last.users, *first.users]))[:MAX_USERS],
        counts={name: one.counts[name] + other.counts[name] for name in COUNTS},
        today={name: one.today[name] + other.today[name] for name in COUNTS},
        last_route=last.last_route or first.last_route,
        last_status=last.last_status if last.last_route else first.last_status,
        sessions={**first.sessions, **last.sessions})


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
        names: Gives the check of a tool's name against what every user forgot and the privacy
            setting hides (``AgentGateway.tool_names``). It may read the store, so a method that
            shows or writes names must not run on the event loop.
        clock_ms: The service's clock in epoch milliseconds.
        day: The local day now (`local_day`; tests replace it).
    """

    def __init__(
        self, path: Path | None, *, names: Callable[[], NameCheck] = lambda: unchecked,
        clock_ms: Callable[[], int] = now_ms,
        day: Callable[[], str] = local_day,
    ) -> None:
        self._path = path
        self._names = names
        self._clock_ms = clock_ms
        self._day_of = day
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._clients: dict[str, _Client] = {}
        self._events: deque[dict[str, object]] = deque(maxlen=EVENT_CAPACITY)
        self._seq = 0
        self._dirty = False
        self._hidden = False
        """Whether the file may hold a name found to hold what is hidden."""
        self._erased: dict[str, float] = {}
        """When each user was erased; a request begun before that ends without the user."""
        self._flushed_ms = clock_ms()
        self._day = day()
        self._load()

    # Requests ---------------------------------------------------------------------
    def begin(self, client_id: str, version: str | None, route: str,
              user_id: str | None = None, session_id: str | None = None) -> TrackedCall:
        """Start tracking one request of ``client_id`` to the public ``route``."""
        now = self._clock_ms()
        with self._lock:
            self._roll()
            client = self._clients.get(client_id)
            if client is None:
                client = self._clients[client_id] = _Client(client_id, version, now, now)
                self._trim(client)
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
            reasons: dict[str, int] | None = None, *, resent: bool = False) -> None:
        """Finish one tracked request: count it and record its event.

        A 401 answer is not counted (the gateway tracks authenticated requests only).
        ``resent`` is an Add acknowledged before whose result the request asks for.
        """
        now = self._clock_ms()
        duration = round((time.monotonic() - call.started) * 1000, 1)
        with self._lock:
            self._roll()
            client = self._clients.get(call.client_id)
            if client is None:  # trimmed or hidden meanwhile
                client = self._clients[call.client_id] = _Client(call.client_id, None, now, now)
                client.in_flight = 1
                self._trim(client)
            client.in_flight = max(0, client.in_flight - 1)
            client.last_seen_ms = now
            self._dirty = True
            if status == 401:
                return
            if call.user_id is not None and call.started < self._erased.get(call.user_id, 0.0):
                call.user_id = None
            client.last_end_ms = now
            client.last_route, client.last_status = call.route, status
            counted = "error" if status >= 400 else _COUNTED.get(call.kind)
            if counted is not None and not resent:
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
            if resent and status in _UNFINISHED:
                return
            if call.kind != "add":
                outcome, reasons = None, None
            self._seq += 1
            self._events.append({
                "seq": self._seq, "at_ms": call.started_ms, "client": call.client_id,
                "kind": call.kind, "route": call.route, "user_id": call.user_id,
                "status": status, "duration_ms": duration,
                "outcome": outcome, **({"reasons": reasons} if reasons else {}),
            })

    # Names ------------------------------------------------------------------------
    def _checked(self) -> _Names:
        """How each tool in memory is shown now. The record of a name found to hold what is
        hidden joins `OTHER_TOOL`'s here, and its events change with it. The check reads the
        store, so it runs without the lock."""
        with self._lock:
            seen = {(client.id, client.version) for client in self._clients.values()}
            seen |= {(cast(str, event["client"]), None) for event in self._events}
        check = cache(self._names())
        shown = {pair: shown_tool(*pair, check) for pair in seen}
        settled = {pair: settled_tool(*pair, check) for pair in seen}
        hidden = {pair[0] for pair, kept in settled.items() if kept[0] != pair[0]}
        with self._lock:
            for client in list(self._clients.values()):
                pair = (client.id, client.version)
                if pair not in settled:
                    continue  # seen since
                if client.kept is not None and settled[pair] != pair:
                    self._hidden = True
                if client.id in hidden:
                    del self._clients[client.id]
                    gone = replace(client, id=OTHER_TOOL, version=None, in_flight=0, kept=None)
                    other = self._clients.get(OTHER_TOOL)
                    self._clients[OTHER_TOOL] = gone if other is None else replace(
                        _joined(other, gone), kept=other.kept)
                    self._dirty = True
                    continue
                if settled[pair] != pair:
                    client.version, client.kept, self._dirty = None, None, True
                    shown[(client.id, None)] = shown[pair]
                if shown[pair] == settled[pair]:
                    client.kept = shown[pair]
            for event in self._events:
                if event["client"] in hidden:
                    event["client"] = OTHER_TOOL
        return shown

    def settle(self) -> None:
        """Take every name a forget hid out of the records, and out of the file at once."""
        self._checked()
        with self._lock:
            hidden = self._hidden
        if hidden:
            self.flush()

    def drop_user(self, user_id: str) -> None:
        """Take an erased user out of the records and the events, and out of the file at once.
        What a tool did stays counted. The requests under way, the erasure itself among them,
        name the user no more when they end."""
        with self._lock:
            self._erased[user_id] = time.monotonic()
            for client in self._clients.values():
                if user_id in client.users:
                    client.users.remove(user_id)
                    self._dirty = True
            for event in self._events:
                if event["user_id"] == user_id:
                    event["user_id"] = None
        self.flush()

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
        """Every client, the active first, then by the time last seen, latest first.

        ``own`` marks what the service asks itself: the console, the diary and the import of
        past chats are how the owner works with it, not tools using memory.
        """
        names = self._checked()
        now = self._clock_ms()
        rank = {"active": 0, "connected": 1, "idle": 2}
        with self._lock:
            self._roll()
            views: dict[str, _Client] = {}
            for client in self._clients.values():
                name, version = _shown(names, client.id, client.version)
                view = replace(client, id=name, version=version)
                views[name] = _joined(views[name], view) if name in views else view
            listed: list[dict[str, object]] = []
            for client in views.values():
                state = self._state(client, now)
                listed.append({
                    "id": client.id, "tool": client.id.split(":", 1)[0],
                    "own": _origin(client.id) is not None,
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
        """How many tools are active, connected (active ones included) and known."""
        states = [entry["state"] for entry in self.clients() if not entry["own"]]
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
        names = self._checked()
        now = self._clock_ms()
        with self._lock:
            newer = [event for event in self._events if cast(int, event["seq"]) > after]
            page = [{**event, "client": _shown(names, cast(str, event["client"]), None)[0]}
                    for event in newer[:limit]] if limit > 0 else []
            return {"now_ms": now, "last_seq": cast(int, page[-1]["seq"]) if page else self._seq,
                    "events": page}

    # Persistence ------------------------------------------------------------------
    def _roll(self) -> None:
        """Start a new day's counts after local midnight (the lock is held)."""
        today = self._day_of()
        if today != self._day:
            self._day = today
            for client in self._clients.values():
                client.today = _zero()
            self._dirty = True

    def _trim(self, new: _Client | None = None) -> None:
        """Keep `MAX_CLIENTS` records of tools with a name of their own, ``new`` among them (the
        lock is held). A tool is remembered for as long after its last use as it was in use, so
        the names a program makes up for one run each go before a tool used for days. A tool
        with a request in flight goes last."""
        named = [client for client in self._clients.values() if not own_name(client.id)]
        extra = max(0, len(named) - MAX_CLIENTS)
        order = sorted(named, key=lambda client: (
            client is new, client.in_flight > 0, 2 * client.last_seen_ms - client.first_seen_ms))
        for client in order[:extra]:
            del self._clients[client.id]

    def flush_due(self) -> bool:
        """Whether records changed and the last write is at least 10 seconds old."""
        with self._lock:
            return (self._dirty and self._path is not None
                    and self._clock_ms() - self._flushed_ms >= FLUSH_INTERVAL_MS)

    def flush(self) -> None:
        """Write the records now when they changed; a failed write is retried later. A name is
        written once a check let it be shown, and the record of one that waits for a check
        stays in memory."""
        with self._write_lock:
            path = self._path
            if path is None:
                return
            with self._lock:
                if not self._dirty:
                    return
            names = self._checked()
            with self._lock:
                written: dict[str, dict[str, object]] = {}
                for client in self._clients.values():
                    name, version = client.kept or _shown(names, client.id, client.version)
                    if name == client.id:
                        written[name] = {
                            "version": version, "first_seen_ms": client.first_seen_ms,
                            "last_seen_ms": client.last_seen_ms, "users": list(client.users),
                            "counts": dict(client.counts), "today": dict(client.today),
                            "last_route": client.last_route, "last_status": client.last_status,
                        }
                self._dirty, self._hidden = len(written) < len(self._clients), False
                self._flushed_ms = self._clock_ms()
                document = {"format_version": 1, "day": self._day, "clients": written}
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
                    self._dirty = self._hidden = True

    def close(self) -> None:
        """Write once more, then leave the file to the next service of the folder."""
        self.flush()
        with self._write_lock:
            self._path = None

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
            if not isinstance(key, str) or not isinstance(value, dict) \
                    or not valid_client(key, None):
                continue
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
    named = version if isinstance(version, str) and valid_client(client_id, version) else None
    return _Client(
        client_id, named, first, last, kept=(client_id, named),
        users=[user for user in cast(list[object], users) if isinstance(user, str)][:MAX_USERS]
        if isinstance(users, list) else [],
        counts={name: _count(cast(dict[str, object], counts).get(name)) for name in COUNTS}
        if isinstance(counts, dict) else _zero(),
        today={name: _count(cast(dict[str, object], today).get(name)) for name in COUNTS}
        if same_day and isinstance(today, dict) else _zero(),
        last_route=route if isinstance(route, str) and route in TRACKED_ROUTES else None,
        last_status=status if type(status) is int else None,
    )
