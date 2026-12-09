"""The agent profile's ASGI front: input normalization, readiness and status.

``AgentGateway`` wraps the bench application and serves the product's public memory
routes over it (`PUBLIC_ROUTES`): ``POST /memory/add``, ``/memory/search``,
``/memory/history``, ``/memory/provenance`` and ``/memory/add-results`` run the bench
routes ``/add``, ``/search``, ``/memory/history``, ``/memory/why`` and
``/memory/add-items`` with the same request and response bodies. Forget is one pair
(`forget_route`): ``POST /memory/forget/prepare`` names its target with exactly one of
``statement`` (the user's words: forget by statement) or ``memory_id`` (one memory by
id), and ``POST /memory/forget/confirm`` takes the prepare's ``confirmation`` exactly as
returned (a by-id one carries ``memory_id``, a statement plan ``plan_binding``). A body
naming both or neither is answered 422 ``invalid_request``. The bench routes' own names
(``/add``, ``/search``, ``/memory/why``, ``/memory/add-items``, ``/memory/forget``,
``/memory/forget/statement`` and ``/memory/forget/statement/prepare``) are not served
here (422 ``invalid_request``, as any unknown route); the bench server (``quotemem bench serve``)
keeps them.

Before the bench application exists (providers unreachable, store opening) it answers
the memory routes and ``/health`` with 503 and ``Retry-After``, so a plugin treats the
turn as having no memory and carries on. It always answers:

- ``GET /agent/ready``: unauthenticated and content-free, 200 once serving;
- ``GET /agent/listener`` with ``x-quotemem-challenge: <32 to 128 hex digits>``:
  unauthenticated, and only on a loopback address to a loopback client (else 404);
  ``{"proof": "<hex>"}``: the hex HMAC-SHA256 under the service token of
  ``quotemem-listener-proof``, NUL, the address and port the service listens on, NUL
  and the challenge (`listener_proof`). A client on the same computer checks it before
  it sends the token: a program of another user that took the port cannot answer it;
- ``GET /agent/status``: authenticated with the service token; the phase, the
  store binding and details (users, quarantined users, active Add owners, Adds in
  flight and deferred, the embedding canary state, the log checkpoint), the day's
  spend, provider call records and request counters, and the default user
  (``default_user_id``), never content or keys.

Once serving it also answers two operator routes, authenticated with the token:

- ``POST /agent/admin/delete-user`` ``{"user_id": X, "confirm": X}``: erase one
  user's memories and sources (``AgentStore.delete_user``); ``confirm`` must
  repeat the user id;
- ``POST /agent/admin/repair`` ``{"user_id": X, "action": "inspect"|"resume"|"skip"}``:
  the existing explicit recovery of a stopped or quarantined Add owner.

and, authenticated with the same token as ``/memory/search``, ``POST /memory/list``
``{"user_id": X, "status": "current"|"past"|"possibly_outdated"|"all", "limit": 1..200,
"cursor": C}``: one page of the user's memories with their status and quotes, newest
change first (``quotemem.api.memory_list``); a user the store never saw gets an empty list.
``POST /memory/graph`` ``{"schema_version": 1, "user_id": X, "limit": 1..5000,
"before_ms": T}`` gives the console's universe views the graph of the user's memories, their
entities and status times, at one pin (``quotemem.api.memory_graph``), and
``POST /memory/graph/mark`` ``{"schema_version": 1, "user_id": X}`` a digest that every
committed forget of the user changes, so an open view can reload.

With a cloud copy (``cloud``, ``quotemem.cloud.service.CloudService``) it also answers
``/agent/cloud/<action>`` (``quotemem.cloud.routes``): authenticated with the token and only
on a loopback address to a loopback client (else 404), with a body of at most 64 KiB;
protected cloud actions also need approval from the service's tray or terminal. The
request line names the route ``/agent/cloud`` and no body or answer of these routes is
logged. ``/agent/status`` then carries the cloud copy's summary as ``cloud``, and a forget
or a user's deletion wakes the cloud copy, which replaces the copy at once.

With a past-history import (``imports``, ``quotemem.agent.history_import``) it answers
``/agent/import/<action>`` (``quotemem.agent.import_routes``): authenticated with the token and
only on a loopback address to a loopback client (else 404), with a body of at most 1 MiB; the
request line names the route ``/agent/import`` and no body or answer is logged.

With a console (``console``, ``quotemem.agent.console.app``) the gateway hands it
``/console``, ``/console/*`` and ``/agent/console/code``, and tracks every authenticated
request to a memory, forget, list, history, provenance, status or operator route by the
tool its ``x-quotemem-client`` header names (``console.clients.ClientTracker``): the user,
the Add session, the status and a successful Add's ``agent.status``, never content.
Without one, those paths go on to the bench application as before and nothing is tracked.

With memory sources (``sources``, ``quotemem.agent.sources.MemorySources``) the gateway
records, for every successful Add, the memories its items wrote or found with the tool its
``x-quotemem-client`` header names (``unknown`` without a valid one) and the Add's receipt
stamp, taken before the store sees the Add, and keeps an Add acknowledged 202 as pending
until its result is read. ``/memory/list`` then gives each memory a ``source``
(``{"client", "version", "at_ms", "action"}``, null without a record; `sources_of` serves
the console's detail reads). The rows of forgotten memories are dropped: a user is settled
once the answer to every forget confirmation, repair, list read and Add whose in-chat
forget did something is sent, and a detail read checks the memories it names first; a
deleted user's rows are dropped before the answer.

While the day's spend cap is reached a new Add, and any Add body too long to
normalize, is answered 429 ``spend_cap_reached`` (``status: deferred``,
``Retry-After`` at the next UTC midnight) and Search keeps serving stored
memories. An authenticated exact resend of an Add whose result is already
stored (``AgentStore.completed_adds``), such as the resend that reads back an Add
sent with ``Prefer: respond-async``, spends nothing and is still answered with
that result (200 and its ``agent`` object). So is a resend of an Add this gateway
acknowledged 202 and still counts in ``adds.background``: it answers 202 while the
Add completes and its result once stored, never 429. While a user is
being deleted their Adds are answered 409 ``user_deleting``.

``adds.in_flight`` in ``/agent/status`` counts every Add whose extraction has not
finished: the synchronous ones being answered and those acknowledged 202 with
``Prefer: respond-async`` (also reported alone as ``adds.background``), until a
resend reads their result or the status read finds it stored; a resend in progress
is not counted twice. An acknowledged Add
of a user later deleted stops counting; one acknowledged before a restart is
resumed by the store and shows in ``store.active_add_owners`` instead.

A successful Add says ``success: true`` even when some of its facts were not
stored: the bench receipt counts them as ``rejected`` or ``unresolved`` and stops there.
The gateway adds an ``agent`` object to every successful Add (`add_report`): a
``status`` of ``stored`` or ``partial``, the two counts, the reason code of each fact
that did not become a memory and of every item with the ids of the memories it wrote or
matched, read from the request's add-results record, so a plugin can log why a capture
was only partly stored and the console can show each stored fact, the memories it
created that a read still shows, and what each in-chat forget request of the Add did
(``forgets``): an in-chat forget is never silent. The bench fields are returned unchanged.

It also adapts these responses of the bench application for agent clients (the
bench profile itself is unchanged):

- Search hit content comes back as the original text. The bench renderer escapes
  ``&``, ``<`` and ``>`` inside each ``<memory untrusted="true">`` block, so a
  quoted ``>`` reached the plugin as ``&gt;``; the gateway reverses exactly that
  escaping and keeps only a ``<`` that would open or close a ``memory`` tag
  escaped, so stored text cannot end the untrusted block early.
- A successful Search answer also carries ``x-quotemem-forgets``: ``none`` when its user
  has no forget on record, ``some`` when they have one, of any age and from any route
  (``AgentStore.forgets_on_record``). It is left out when the store cannot say. The
  plugins give the user's recent messages that the service cannot search yet only on
  ``none``.
- ``/memory/history`` and ``/memory/provenance`` for an id that names no memory of the user
  (an Evidence hit's id, a forgotten memory, an unknown id) answer 404
  ``memory_not_found`` with a message saying so, instead of a bare 403
  ``scope_denied``.
- Every request except ``/agent/ready`` writes one JSON line to stdout (`RequestLog`):
  method, route, a keyed hash of the user, status, duration and counts. Never content,
  ids or credentials.

Every Add body is normalized first (``quotemem.agent.ingest.normalize_add``). In a store
whose Add mode is ``agent`` (the default; self-identity rule ``user-role-v1``) a user
message there is the authenticated user's own words: its ``speaker`` and
``source_participant`` are dropped and counted (``dropped_user_speakers`` in the request
line's counts and in ``/agent/status`` ``ingest``), so "I" in it is the user. A ``full``
or ``lean-local`` store receives the speaker metadata of every message as sent.

Secrets (``quotemem.agent.secrets``). A service that keeps secrets
(``QUOTEMEM_KEEP_SECRETS``) stores them as sent, registers their values, and marks every
successful answer of ``/memory/add``, ``/memory/search``, the forget routes and
``/agent/status`` with ``x-quotemem-secrets: kept``, which tells the plugins to stop
redacting. A request whose client did not redact declares it with the same header; a
service that does not keep secrets hides every secret either detector finds in it, and
refuses such a request too large to read (``invalid_request``, 413). A service that does
not keep secrets hides the values in a Search's query and answer choices and in a forget's
statement, from every client, before the Search ranks them or anything is sent to a model
provider, as the Search's ``recall`` row keeps them (``ingest.SearchQueries``), and refuses
a Search body too large to read the same way. In a folder that kept secrets with the switch
now off, every stored text an answer carries has the kept values hidden
(``quotemem.agent.secret_reads``; an answer too large to read is refused,
``response_too_large``). In a folder that kept secrets, a forget's answers never show a
value. A confirmed forget, and an in-chat forget an Add carries, also remove each kept
value they took from everything the user said before the forget (``agent.value_sweeps``):
the confirmation's sweep is planned before it runs and marked once it has run; the answer
of the confirmation, or of the Add, waits for it (``value_sweeps.SWEEP_WAIT_SECONDS``) and
reports it in ``secrets`` and, for a client that sent ``x-quotemem-value-salt``, in
``forgotten_value_digests`` and ``forgotten_value_windows``. With the switch on, every
answer that carries stored text hides the values a forget marked in the last days. An Add
asking to forget something runs to its end when its client stops waiting. In a folder that
kept secrets, an Add's normalization and the hiding of an answer run off the event loop, and
a user's Adds are still handed to the store in the order they were received.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any, Literal, cast

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.adapters.http.errors import public_error
from quotemem.agent import secret_reads
from quotemem.agent.address import address_proof
from quotemem.agent.console.clients import (
    CONSOLE_SCOPE,
    TRACKED_ROUTES,
    ClientTracker,
    TrackedCall,
    parse_client,
)
from quotemem.agent.ingest import (
    AddSecrets,
    IngestNotes,
    SearchQueries,
    normalize_add,
    normalize_search,
    normalize_statement,
)
from quotemem.agent.routing import ProviderHealth
from quotemem.agent.secrets import KEPT, SALT_HEADER, SECRETS_HEADER, Registered, SecretMatcher
from quotemem.agent.value_sweeps import SweepReport, client_digests, client_windows
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import SelfIdentityRule
from quotemem.service.forget_hooks import HOOKS, VerdictInput, verdict

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.console.app import ConsoleApp
    from quotemem.agent.history_import import HistoryImports
    from quotemem.agent.secret_registry import KeptSecrets
    from quotemem.agent.sources import MemorySources, Pending
    from quotemem.agent.spend import SpendGuard
    from quotemem.agent.value_sweeps import ValueSweeps
    from quotemem.cloud.service import CloudService

type Phase = Literal["probing", "opening", "serving", "stopping"]

MAX_NORMALIZED_BODY = 4 * 1_048_576
"""Bodies above this are forwarded untouched; the strict contract refuses them anyway."""
MAX_ADMIN_BODY = 65_536
_REPAIR_ACTIONS = frozenset({"inspect", "resume", "skip"})
MAX_ADAPTED_RESPONSE = 16 * 1_048_576
"""Responses above this are passed through unadapted."""
FORGETS_HEADER = b"x-quotemem-forgets"
"""The Search answer's header that says whether its user has a forget on record."""
PUBLIC_ROUTES: Mapping[str, str] = {
    "/memory/add": "/add",
    "/memory/search": "/search",
    "/memory/history": "/memory/history",
    "/memory/provenance": "/memory/why",
    "/memory/add-results": "/memory/add-items",
}
"""Each public memory route and the bench application route that serves it."""
FORGET_PREPARE = "/memory/forget/prepare"
FORGET_CONFIRM = "/memory/forget/confirm"
_FORGET_TARGETS: Mapping[str, tuple[tuple[str, str], tuple[str, str]]] = {
    # (the field naming a statement forget, its route), (the by-id field, its route)
    FORGET_PREPARE: (("statement", "/memory/forget/statement/prepare"),
                     ("memory_id", "/memory/forget/prepare")),
    FORGET_CONFIRM: (("plan_binding", "/memory/forget/statement"),
                     ("memory_id", "/memory/forget")),
}
_FORGET_CONFIRMS = frozenset({"/memory/forget", "/memory/forget/statement"})
"""The bench routes a forget confirmation runs; each may remove memories."""
BENCH_ROUTES = frozenset({
    "/add", "/search", "/memory/why", "/memory/add-items", "/memory/forget",
    "/memory/forget/statement/prepare", "/memory/forget/statement",
})
"""Bench application routes the product server does not serve under their own names."""
GRAPH_ROUTE = "/memory/graph"
GRAPH_MARK_ROUTE = "/memory/graph/mark"
_STORE_READS = frozenset({"/memory/list", GRAPH_ROUTE, GRAPH_MARK_ROUTE})
"""Routes the gateway answers from the store itself, authenticated by the service token."""
LOGGED_ROUTES = frozenset({
    *PUBLIC_ROUTES, FORGET_PREPARE, FORGET_CONFIRM, "/health", "/agent/status", *_STORE_READS,
})
"""Routes logged by name; any other path is logged as ``other``."""
_USER_ROUTES = LOGGED_ROUTES - {"/health", "/agent/status", *_STORE_READS}
_MARKED_ROUTES = frozenset({"/memory/add", "/memory/search", FORGET_PREPARE, FORGET_CONFIRM})
"""Public routes whose successful answers say that the service keeps secrets."""
_ADMIN_ROUTES = frozenset({"/agent/admin/delete-user", "/agent/admin/repair"})
"""The operator routes: they name the user they act on, in every mode."""
_FORGET_ROUTES = frozenset({"/memory/forget/prepare", "/memory/forget",
                            "/memory/forget/statement/prepare", "/memory/forget/statement"})
_FORGET_PREPARES = frozenset({"/memory/forget/prepare", "/memory/forget/statement/prepare"})
_HIDDEN_QUERIES = frozenset({"/search", "/memory/forget/statement/prepare"})
"""Bench routes whose query or statement the service hides before it runs them."""
_KEPT_ADAPTED = _FORGET_ROUTES | {"/memory/add-items"}
"""Bench routes whose answers a folder that keeps or kept secrets also adapts."""
type _Planned = tuple[str | None, Mapping[str, str]]
"""A forget confirmation's planned sweep and the ids its rows are found by
(`AgentGateway._planned`)."""
_NOT_PLANNED: _Planned = (None, {})
CONSOLE_PATHS = frozenset({"/console", "/agent/console/code"})
"""With ``/console/*``, the paths the console answers (``console.app``)."""
USER_HEADER = b"x-quotemem-user"
"""The answer's header naming, percent-encoded, the user a one-user service used."""
USER_SCOPE_HEADER = b"x-quotemem-user-scope"
"""A request header: ``separate`` from a client that keeps its users apart (OpenClaw's
per-sender mode), which a one-user service refuses instead of merging them."""
USER_FIELD = "user_id"
"""Where a request names its user: the body's top-level field, or a query parameter."""
SEPARATE_USERS = b"separate"
"""The ``USER_SCOPE_HEADER`` value of a client that keeps its users apart."""
MULTI_USER_MESSAGE = (
    "This memory service keeps one user, so it does not keep each sender of a chat apart. "
    "To keep them apart, set QUOTEMEM_MULTI_USER=1 in ~/.quotemem/service.env (or start "
    "quotemem serve --multi-user) and restart the service. Until then their messages are kept "
    "on the computer that sent them.")
LISTENER_ROUTE = "/agent/listener"
CLOUD_PREFIX = "/agent/cloud/"
"""The cloud copy's token routes (``quotemem.cloud.routes``), logged as ``/agent/cloud``."""
IMPORT_PREFIX = "/agent/import/"
"""The past-history import's token routes (``quotemem.agent.import_routes``), logged as
``/agent/import``."""
_CHALLENGE = re.compile(r"[0-9a-f]{32,128}")
MAX_LIST_BODY = 65_536
_BLOCK_OPEN = '<memory untrusted="true">\n'
_BLOCK_CLOSE = "\n</memory>"
_ESCAPED = re.compile(r"&(amp|lt|gt);")
_UNESCAPED = {"amp": "&", "lt": "<", "gt": ">"}
_TAG = re.compile(r"<(?=/?memory\b)", re.IGNORECASE)
NOT_A_MEMORY = (
    "No memory with this id belongs to this user. History and Provenance take the id of a "
    "memory: a Search hit that states something about the user, with its quoted lines. "
    "An Evidence hit (one source message, shown as its role, date and text) has no "
    "versions, and a forgotten memory has no history either."
)
"""The message of a ``memory_not_found`` answer."""


def original_text(content: str) -> str:
    """Undo the bench renderer's escaping inside one untrusted memory block.

    The renderer wraps each hit as ``<memory untrusted="true">``, a fixed notice and
    the hit's text with ``&``, ``<`` and ``>`` escaped (``html.escape``, no quotes).
    This reverses exactly those three entities in one pass, so any other entity text
    a user wrote stays as written, then escapes again only a ``<`` that starts a
    ``memory`` tag. Content not in that shape is returned unchanged.
    """
    if not (content.startswith(_BLOCK_OPEN) and content.endswith(_BLOCK_CLOSE)):
        return content
    inner = content[len(_BLOCK_OPEN):-len(_BLOCK_CLOSE)]
    restored = _ESCAPED.sub(lambda match: _UNESCAPED[match.group(1)], inner)
    return _BLOCK_OPEN + _TAG.sub("&lt;", restored) + _BLOCK_CLOSE


def write_line(document: dict[str, object]) -> None:
    """Write one JSON line to stdout; a broken stream never fails a request."""
    try:
        print(json.dumps(document, sort_keys=True), file=sys.stdout, flush=True)
    except (OSError, ValueError):
        pass


@dataclass
class RequestLog:
    """What one request's log line reports (counts only), and what its client tracking
    needs (``user_id``, ``session_id``, ``outcome``: never logged)."""

    method: str
    route: str
    user: str | None = None
    status: int | None = None
    counts: dict[str, int] = field(default_factory=lambda: {})
    user_id: str | None = None
    session_id: str | None = None
    outcome: str | None = None
    received: int | None = None
    """An Add's receipt stamp (``MemorySources.stamp``), with memory sources."""
    forgot: str | None = None
    """The user whose sources to settle once the answer is sent (a forget ran)."""


def _version() -> str:
    try:
        return version("quotemem")
    except PackageNotFoundError:
        return "unknown"


@dataclass
class ProbeRecord:
    """The latest startup probe of the providers."""

    attempts: int = 0
    ok: bool | None = None
    role: str | None = None
    code: str | None = None
    hint: str | None = None
    at_ms: int | None = None


@dataclass
class RequestCounters:
    """Responses of one route by class, and the latest success.

    ``partial`` counts successful Adds whose ``agent.status`` was ``partial``.
    """

    ok: int = 0
    client_error: int = 0
    server_error: int = 0
    partial: int = 0
    last_ok_ms: int | None = None
    last_error_status: int | None = None


@dataclass
class AgentState:
    """Everything ``/agent/status`` reports; updated by the service and the gateway."""

    store: dict[str, object]
    health: ProviderHealth
    endpoints: dict[str, dict[str, object]]
    clock_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    phase: Phase = "probing"
    phase_since_ms: int = 0
    started_at_ms: int = 0
    probe: ProbeRecord = field(default_factory=ProbeRecord)
    requests: dict[str, RequestCounters] = field(default_factory=lambda: {
        "add": RequestCounters(), "search": RequestCounters(),
    })
    ingest: dict[str, int] = field(default_factory=lambda: {
        "redacted_spans": 0, "dropped_messages": 0, "dropped_user_speakers": 0,
        "scaled_timestamps": 0, "parsed_timestamps": 0, "derived_request_ids": 0,
        "defaulted_fields": 0,
    })
    adds_in_flight: int = 0
    adds_background: dict[tuple[str, str, str], None] = field(
        default_factory=dict[tuple[str, str, str], None])
    """Adds acknowledged 202 whose result is not yet known stored, by request."""
    adds_deferred: int = 0
    adds_refused_deleting: int = 0
    add_forgets: Callable[[bytes], list[dict[str, object]]] = field(default=lambda _body: [])
    """The in-chat forget report of one completed Add, from its normalized body (the
    ``forgets`` report; ``service/runtime.BenchRuntime.add_forgets``, set by ``serve``)."""
    followups_running: Callable[[], int] = field(default=lambda: 0)
    """Background completions of acknowledged Adds still running, their forget work
    included (``service/add_followup.py``, set by ``serve``)."""
    controls: dict[str, object] = field(default_factory=dict[str, object])
    """Nonsecret data-control settings: PII scrubbing, the auto-repair policy."""
    followups_overtaken: Callable[[], dict[str, int]] = field(
        default=lambda: {"readmitted": 0, "unstored": 0})
    """Acknowledged Adds a forget of their user overtook: admitted again, or told refused
    once re-admissions ran out (``AddFollowups.readmissions``, set by ``serve``)."""
    followups_refused: Callable[[], list[tuple[str, str, str]]] = field(
        default=lambda: [])
    """Acknowledged Adds refused for good, no longer in flight (``AddFollowups.refused``,
    set by ``serve``)."""
    early_check: Callable[[], dict[str, object] | None] = field(default=lambda: None)
    """The early check's counts, pauses, own provider record and spend share (content-free;
    ``ingestion/early_parts.EarlyParts.check_status``, set by ``serve``)."""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        now = self.clock_ms()
        self.started_at_ms = self.phase_since_ms = now

    def enter(self, phase: Phase) -> None:
        """Move to ``phase``."""
        with self._lock:
            self.phase, self.phase_since_ms = phase, self.clock_ms()

    def probed(self, *, ok: bool, role: str | None, code: str | None, hint: str | None) -> None:
        """Record one provider probe."""
        with self._lock:
            self.probe.attempts += 1
            self.probe.ok, self.probe.role, self.probe.code, self.probe.hint = ok, role, code, hint
            self.probe.at_ms = self.clock_ms()

    def normalized(self, notes: IngestNotes) -> None:
        """Count what normalization changed."""
        with self._lock:
            self.ingest["redacted_spans"] += notes.redacted_spans
            self.ingest["dropped_messages"] += notes.dropped_messages
            self.ingest["dropped_user_speakers"] += notes.dropped_user_speakers
            self.ingest["scaled_timestamps"] += notes.scaled_timestamps
            self.ingest["parsed_timestamps"] += notes.parsed_timestamps
            self.ingest["derived_request_ids"] += int(notes.derived_request_id)
            self.ingest["defaulted_fields"] += len(notes.defaults)

    def responded(self, route: str, status: int) -> None:
        """Count one response of ``route``."""
        with self._lock:
            counters = self.requests[route]
            if status < 400:
                counters.ok += 1
                counters.last_ok_ms = self.clock_ms()
            else:
                if status < 500:
                    counters.client_error += 1
                else:
                    counters.server_error += 1
                counters.last_error_status = status

    def add_started(self) -> None:
        """Count one Add handed to the store."""
        with self._lock:
            self.adds_in_flight += 1

    def add_finished(self) -> None:
        """Count one Add the store answered."""
        with self._lock:
            self.adds_in_flight -= 1

    def add_accepted(self, request: tuple[str, str, str]) -> None:
        """Count one Add acknowledged before its extraction finished (``respond-async``)."""
        with self._lock:
            self.adds_background[request] = None

    def adds_settled(self, requests: Iterable[tuple[str, str, str]]) -> None:
        """Stop counting acknowledged Adds whose result is stored."""
        with self._lock:
            for request in requests:
                self.adds_background.pop(request, None)

    def adds_dropped(self, user_id: str) -> None:
        """Stop counting the acknowledged Adds of a deleted user."""
        with self._lock:
            for request in [key for key in self.adds_background if key[0] == user_id]:
                del self.adds_background[request]

    def in_background(self, request: tuple[str, str, str] | None) -> bool:
        """Whether ``request`` is an Add acknowledged 202 and still counted in flight."""
        with self._lock:
            return request is not None and request in self.adds_background

    def background_adds(self) -> list[tuple[str, str, str]]:
        """The acknowledged Adds still counted in flight."""
        with self._lock:
            return list(self.adds_background)

    def add_refused(self, reason: Literal["deferred", "deleting"]) -> None:
        """Count one Add the gateway refused before the store."""
        with self._lock:
            if reason == "deferred":
                self.adds_deferred += 1
            else:
                self.adds_refused_deleting += 1

    def partial_add(self) -> None:
        """Count one successful Add that stored only part of its facts."""
        with self._lock:
            self.requests["add"].partial += 1

    def snapshot(self) -> dict[str, object]:
        """The status document."""
        providers = self.health.snapshot()
        with self._lock:
            return {
                "adds": {"in_flight": self.adds_in_flight + len(self.adds_background),
                         "background": len(self.adds_background),
                         "deferred": self.adds_deferred,
                         "refused_deleting": self.adds_refused_deleting},
                "controls": dict(self.controls),
                "service": "quotemem", "profile": "agent", "version": _version(),
                "phase": self.phase, "phase_since_ms": self.phase_since_ms,
                "started_at_ms": self.started_at_ms, "now_ms": self.clock_ms(),
                "store": dict(self.store),
                "providers": {
                    role: {**self.endpoints.get(role, {}), **providers[role]}
                    for role in ("chat", "embedding")
                },
                "probe": asdict(self.probe),
                "requests": {route: asdict(counters) for route, counters in self.requests.items()},
                "ingest": dict(self.ingest),
            }


MAX_ADD_RESPONSE = 1_048_576
"""Larger ``/add`` bodies than this are passed on untouched; a receipt is a few hundred bytes."""


def _object(value: object) -> dict[str, object] | None:
    """A decoded JSON object with string keys, else None."""
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _user_of(body: bytes, default: str) -> str:
    """The user an Add or Search body names, else ``default``."""
    try:
        fields = _object(json.loads(body))
    except (ValueError, RecursionError):
        return default
    user = None if fields is None else fields.get("user_id")
    return user if isinstance(user, str) and user else default


def _sweeps(path: str, document: Mapping[str, object]) -> bool:
    """Whether a forget confirmation's answer lets a kept secret's sweep run: a verified
    one, or a statement forget whose every target was forgotten and whose own check left
    something readable (the value said elsewhere)."""
    if document.get("status") == "verified":
        return True
    if path != "/memory/forget/statement" or document.get("status") != "incomplete":
        return False
    outcomes = [_object(outcome) for outcome in cast(list[object],
                                                    document.get("outcomes") or [])]
    left = False
    for outcome in outcomes:
        if outcome is None:
            return False
        if outcome.get("outcome") == "left_readable" and outcome.get("memory_id") is None:
            left = True
        elif outcome.get("outcome") not in {"verified", "forgotten_earlier"}:
            return False
    return left


@dataclass
class _Arrival:
    """One Add in its user's receipt order (`_Arrivals`)."""

    before: asyncio.Future[None] | None
    mine: asyncio.Future[None]
    arrivals: _Arrivals
    user: str

    async def turn(self) -> None:
        """Wait until the user's Add received just before this one was handed on."""
        if self.before is not None:
            await asyncio.shield(self.before)

    def leave(self) -> None:
        """This Add is handed to the store, or answered without it."""
        if not self.mine.done():
            self.mine.set_result(None)
        if self.arrivals.last.get(self.user) is self.mine:
            del self.arrivals.last[self.user]


@dataclass
class _Arrivals:
    """The receipt order of each user's Adds whose normalization runs off the event loop:
    each is stamped and handed to the store only after the one received before it."""

    last: dict[str, asyncio.Future[None]] = field(
        default_factory=dict[str, asyncio.Future[None]])

    def arrive(self, user: str) -> _Arrival:
        """An Add of ``user`` received now."""
        mine = asyncio.get_running_loop().create_future()
        before = self.last.get(user)
        self.last[user] = mine
        return _Arrival(before, mine, self, user)


def _confirm_ids(path: str, fields: Mapping[str, object]) -> dict[str, str]:
    """The ids a forget confirmation's sweep is found by: its route, client session and
    request (or plan binding), the same when the confirmation is sent again."""
    request = fields.get("request_id") or fields.get("plan_binding") or ""
    return {"route": path, "session_id": str(fields.get("client_session_id") or ""),
            "request_id": str(request)}


def asks_to_forget(body: bytes) -> bool:
    """Whether a normalized ``/add`` body's messages ask to forget something, as the
    ``agent`` Add mode reads them (``ingestion.forget_requests``)."""
    from quotemem.ingestion.boundary import parse_add_request
    from quotemem.ingestion.forget_requests import forget_requests

    try:
        request = parse_add_request(json.loads(body))
    except (QuoteMemError, ValueError, RecursionError):
        return False
    return bool(forget_requests(request.messages, complete=True))


def add_request(body: bytes) -> tuple[str, str, str] | None:
    """The ``(user_id, session_id, request_id)`` of a normalized ``/add`` body, else None."""
    try:
        fields = _object(json.loads(body))
    except (ValueError, RecursionError):
        return None
    if fields is None:
        return None
    ids = tuple(fields.get(name) for name in ("user_id", "session_id", "request_id"))
    if not all(isinstance(value, str) and value for value in ids):
        return None
    return cast(tuple[str, str, str], ids)


def forget_route(path: str, body: bytes) -> str | None:
    """The bench route that serves one public forget request, else None.

    Args:
        path: ``/memory/forget/prepare`` or ``/memory/forget/confirm``.
        body: The complete request body.

    Returns:
        For a prepare, the statement forget route when the body names ``statement``
        and the by-id route when it names ``memory_id``; for a confirm, the statement
        route when the echoed confirmation carries ``plan_binding`` and the by-id route
        when it carries ``memory_id``. None for a body that is not a JSON object or
        names both fields or neither.
    """
    try:
        fields = _object(json.loads(body))
    except (ValueError, RecursionError):
        return None
    if fields is None:
        return None
    named = [route for name, route in _FORGET_TARGETS[path] if name in fields]
    return named[0] if len(named) == 1 else None


async def _refuse(send: Send, code: Literal["invalid_request", "authentication_failed"]) -> None:
    """Answer the bench application's error body for ``code`` (``PublicErrorV1``)."""
    mapped = public_error(QuoteMemError(code, code))
    body = mapped.body.model_dump_json().encode("utf-8")
    await send({"type": "http.response.start", "status": mapped.status_code, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
    ]})
    await send({"type": "http.response.body", "body": body})


def _count(value: object) -> int:
    return value if type(value) is int else 0


def _reasons(items: Sequence[Mapping[str, object]]) -> dict[str, int]:
    """The reason codes of the rejected and unresolved items, with their counts."""
    reasons: dict[str, int] = {}
    for item in items:
        code = item.get("reason_code")
        if item.get("category") in ("rejected", "unresolved") and isinstance(code, str):
            reasons[code] = reasons.get(code, 0) + 1
    return dict(sorted(reasons.items()))


def add_report(
    receipt: Mapping[str, object], items: Sequence[Mapping[str, object]] | None,
    forgets: Sequence[Mapping[str, object]] = (),
) -> dict[str, object]:
    """The ``agent`` object of one successful Add receipt.

    Args:
        receipt: The bench ``/add`` response document.
        items: The request's add-items (`add_items`); None when they could not be read.
        forgets: The Add's in-chat forget requests and what each did (``forgets``).

    Returns:
        - ``status``: ``stored`` when no fact was rejected or left unresolved, else ``partial``;
        - ``unresolved`` and ``rejected``: the receipt's counts;
        - ``reasons``: the reason code of each fact counted ``rejected`` or ``unresolved``, with
          its count (an empty object for a stored Add, null when the items are unknown);
        - ``items``: every item in item order, so a stored Add says what it did too (null when
          unknown): its ``category`` and ``reason_code``, ``memory_ids`` (the memories it wrote,
          or the one already stating its fact) and ``target_memory_ids`` (the memories it ended
          or contradicted, or an unresolved item's judged targets). Ids only, of memories a
          read still shows: a reader fetches the statements, and a memory this Add's in-chat
          forget took is not named;
        - ``added``: the memories this Add created that a read still shows (`_created`),
          a new memory an update or correction wrote included. The bench ``added`` also
          counts a memory the same Add's complete forget removed, such as the record of a
          forget request; null when the items are unknown;
        - ``forgets``: one entry per in-chat forget request the Add carried out: ``request`` (the
          user's words as extracted), ``status`` (``forgotten``, ``nothing_matched`` or
          ``pending``), ``forgotten`` (memories), ``withheld_spans`` (the sentences restating the
          fact that it withheld besides the forgotten memories' own quotes, which are withheld
          with them and not counted here), ``bundled``, and ``earlier``; empty when none. No
          forgotten memory's text is ever included.
    """
    counts = _object(receipt.get("outcome")) or {}
    unresolved, rejected = _count(counts.get("unresolved")), _count(counts.get("rejected"))
    partial = unresolved > 0 or rejected > 0
    reasons = None if items is None else _reasons(items)
    added = None if items is None else len({
        memory for item in items for memory in _created(item)})
    return {
        "status": "partial" if partial else "stored", "unresolved": unresolved,
        "rejected": rejected, "reasons": reasons if partial else {},
        "items": None if items is None else [
            {"category": item.get("category"), "reason_code": item.get("reason_code"),
             "memory_ids": item.get("memory_ids", []),
             "target_memory_ids": item.get("target_memory_ids", [])}
            for item in items],
        "added": added, "forgets": [dict(entry) for entry in forgets],
    }


def _created(item: Mapping[str, object]) -> list[object]:
    """The memories one add-item created, of those a read still shows.

    - An ``added`` item and a ``history_corrected`` one (a new historical memory beside the
      corrected version) created every memory they name.
    - Any other ``corrected`` item (``updated``, ``corrected``, ``retracted``) that ends a
      memory created each memory it names other than the ones it ends: a new current
      memory beside the old one. One naming no ended memory revised its own
      memory in place (a correction of a memory with the same primary) and created none.

    A ``corrected`` item that merged into or supplemented another memory while ending one,
    or that revised its memory in place while ending or contradicting another, reads as
    created too: add-items does not tell those writes apart from a new memory.
    """
    memories = cast(list[object], item.get("memory_ids") or [])
    if item.get("category") == "added" or item.get("reason_code") == "history_corrected":
        return memories
    targets = cast(list[object], item.get("target_memory_ids") or [])
    if item.get("category") != "corrected" or not targets:
        return []
    return [memory for memory in memories if memory not in targets]


def _ids(value: object) -> list[str]:
    """The string ids of one add-item id list; empty for anything else."""
    if not isinstance(value, list):
        return []
    return [entry for entry in cast(list[object], value) if isinstance(entry, str)]


def add_items(document: object) -> list[dict[str, object]] | None:
    """The items of one completed add-items page.

    Args:
        document: The decoded ``/memory/add-items`` response.

    Returns:
        Each item's ``category``, ``reason_code``, ``memory_ids`` and ``target_memory_ids``;
        None when the document is not a completed page.
    """
    data = _object((_object(document) or {}).get("data"))
    if data is None or data.get("state") != "completed":
        return None
    raw = data.get("items")
    if not isinstance(raw, list):
        return None
    found: list[dict[str, object]] = []
    for entry in cast(list[object], raw):
        item = _object(entry)
        if item is None:
            return None
        found.append({"category": item.get("category"), "reason_code": item.get("reason_code"),
                      "memory_ids": _ids(item.get("memory_ids")),
                      "target_memory_ids": _ids(item.get("target_memory_ids"))})
    return found


def item_reasons(document: object) -> dict[str, int] | None:
    """Count the reason codes of the rejected and unresolved items of one add-items page.

    Args:
        document: The decoded ``/memory/add-items`` response.

    Returns:
        The counts by reason code; None when the document is not a completed page.
    """
    items = add_items(document)
    return None if items is None else _reasons(items)


def plain_address(address: str) -> str:
    """An address as the proof names it: lower case, no brackets, IPv4-mapped as IPv4.

    Both forms of an IPv4-mapped address count: ``::ffff:127.0.0.1`` and ``::ffff:7f00:1``
    (as a URL parser writes it) are ``127.0.0.1``.
    """
    text = address.strip("[]").lower()
    if ":" in text:
        try:
            mapped = ipaddress.IPv6Address(text).ipv4_mapped
        except ValueError:
            mapped = None
        if mapped is not None:
            return str(mapped)
    return text


def is_loopback(address: str) -> bool:
    """Whether ``address`` is an IP address of this computer's loopback interface."""
    try:
        return ipaddress.ip_address(plain_address(address)).is_loopback
    except ValueError:
        return False


def listener_proof(secret: str, address: str, port: int, challenge: str) -> str:
    """The answer of ``GET /agent/listener``: what only a holder of the token can give.

    Args:
        secret: The service token.
        address: The address the service listens on (`plain_address`), as the client
            connected to it.
        port: The port the service listens on, as the client connected to it.
        challenge: The client's challenge (hex digits).

    Returns:
        The hex HMAC-SHA256 of ``quotemem-listener-proof``, NUL, the address, NUL, the
        port, NUL and the challenge, keyed by the token.
    """
    message = f"quotemem-listener-proof\0{address}\0{port}\0{challenge}".encode("ascii")
    return hmac.new(secret.encode("ascii"), message, hashlib.sha256).hexdigest()


async def _respond(
    send: Send, status: int, document: dict[str, Any],
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps(document, sort_keys=True).encode("utf-8")
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        *(headers or []),
    ]})
    await send({"type": "http.response.body", "body": body})


async def _unopened(send: Send) -> None:
    """Answer 503 ``service_unhealthy`` while the store is not open."""
    await _respond(send, 503, {"code": "service_unhealthy", "message": "The store is not open"},
                   [(b"retry-after", b"5")])


async def _refused(send: Send, error: Exception) -> None:
    """Answer the public error of a failed store read."""
    mapped = public_error(error)
    await _respond(send, mapped.status_code, mapped.body.model_dump(mode="json"), [
        (name.lower().encode("ascii"), value.encode("ascii"))
        for name, value in mapped.headers.items()])


async def _answer(send: Send, encoded: bytes) -> None:
    """Answer 200 with an encoded JSON body."""
    await send({"type": "http.response.start", "status": 200, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(encoded)).encode())]})
    await send({"type": "http.response.body", "body": encoded})


async def _read_body(receive: Receive, limit: int) -> tuple[bytes, list[Message], bool]:
    """Read up to ``limit`` bytes; returns the body, the messages read and completeness."""
    chunks: list[bytes] = []
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            return b"".join(chunks), messages, False
        chunk = cast(bytes, message.get("body", b""))
        chunks.append(chunk)
        size += len(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks), messages, True
        if size > limit:
            return b"".join(chunks), messages, False


class AgentGateway:
    """The ASGI front of one agent service.

    Args:
        credentials: The service token; ``/agent/status`` requires it.
        state: The shared status record.
        default_user_id: The user of requests that name none.
        default_top_k: The Search result count when a request names none.
        self_identity: The store's self-identity rule (``ProviderConfig.self_identity``),
            which every Add's normalization applies; None keeps a user message's speaker.
        log: Where request lines go (stdout by default).
        sources: Which tool saved each memory (``agent.sources.MemorySources``): recorded on
            every successful Add, settled after every forget, and served as each memory's
            ``source`` by ``/memory/list`` and the console's detail reads; None keeps none.
        console: The console routes and client tracking (``console.app.ConsoleApp``);
            None serves neither. The service sets it after construction, since the console
            runs its memory requests through this gateway.
        secrets: The secrets setting and registry (``secret_registry.KeptSecrets``); None
            for a folder that never kept secrets with the switch off.
    """

    def __init__(
        self, credentials: HTTPCredentials, state: AgentState, *, default_user_id: str,
        default_top_k: int, store: AgentStore | None = None, spend: SpendGuard | None = None,
        self_identity: SelfIdentityRule | None = None,
        log: Callable[[dict[str, object]], None] = write_line,
        console: ConsoleApp | None = None, sources: MemorySources | None = None,
        secrets: KeptSecrets | None = None,
    ) -> None:
        self.secrets = secrets
        self.sweeps: ValueSweeps | None = None
        """The sweeps of forgotten kept values (``agent.value_sweeps``); set by the service of
        a folder that keeps or kept secrets."""
        self.console = console
        self.sources = sources
        self.credentials = credentials
        self.state = state
        self.default_user_id = default_user_id
        self.main_user: str | None = None
        """The one user every request uses, whatever ``user_id`` it names (one-user mode,
        ``_one_user``); None keeps each ``user_id`` its own user (``--multi-user``)."""
        self.default_top_k = default_top_k
        self.self_identity: SelfIdentityRule | None = self_identity
        self.store = store
        self.spend = spend
        self.log = log
        self.inner: ASGIApp | None = None
        self.address_nonce: str | None = None
        self.cloud: CloudService | None = None
        self.imports: HistoryImports | None = None
        """The past-history import (``agent.history_import``); set by the service."""
        # Keyed by the service token: stable across restarts, not reversible by
        # hashing guessed user ids without the token.
        self._user_key = hashlib.sha256(
            b"quotemem-user-log\0" + credentials.secret.encode("ascii"),
        ).digest()
        self._arrivals = _Arrivals()

    @property
    def keep_secrets(self) -> bool:
        """Whether secrets are kept and shown."""
        return self.secrets is not None and self.secrets.keep

    @property
    def kept_store(self) -> bool:
        """Whether the folder keeps or kept secrets."""
        return self.secrets is not None and self.secrets.kept_store

    @property
    def secrets_hidden(self) -> bool:
        """Whether kept secrets are hidden at read (switch off in a kept folder)."""
        return self.secrets is not None and self.secrets.hidden

    def _matcher(self, user_id: str | None) -> SecretMatcher:
        secrets = self.secrets
        return SecretMatcher() if secrets is None else secrets.matcher(user_id)

    @property
    def search_queries(self) -> SearchQueries:
        """How a Search hides its query and a forget its statement (`ingest.SearchQueries`),
        read for each request."""
        secrets = self.secrets
        if secrets is None or not secrets.kept_store:
            return SearchQueries()
        return SearchQueries(keep=secrets.keep,
                             matcher=lambda user: secrets.matcher(user, forgotten=True))

    def _marked(self, send: Send) -> Send:
        """``send`` adding ``x-quotemem-secrets: kept`` to a successful answer."""
        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start" and cast(int, message["status"]) < 400:
                message = {**message, "headers": [
                    *cast(list[tuple[bytes, bytes]], message.get("headers", [])),
                    (SECRETS_HEADER, KEPT)]}
            await send(message)

        return marked

    def authenticated(self, scope: Scope) -> bool:
        """Whether the request carries the service token."""
        try:
            self.credentials.verify(cast(list[tuple[bytes, bytes]], scope["headers"]))
        except QuoteMemError:
            return False
        return True

    async def _completed(self, requests: list[tuple[str, str, str]]) -> frozenset[
            tuple[str, str, str]]:
        """Which of ``requests`` have a stored result; none while the store is closed."""
        store = self.store
        if not requests or store is None or self.inner is None or not store.open:
            return frozenset()
        try:
            return await asyncio.to_thread(store.completed_adds, requests)
        except QuoteMemError:
            return frozenset()

    async def status_document(self) -> dict[str, object]:
        """The ``/agent/status`` document (the console's ``overview`` starts from it)."""
        self.state.adds_settled(await self._completed(self.state.background_adds()))
        self.state.adds_settled(self.state.followups_refused())
        document = self.state.snapshot()
        # The main user (one-user mode), else the user of requests that name none.
        document["default_user_id"] = self.default_user_id
        document["multi_user"] = self.main_user is None
        # Background completions running, on their own and never within in_flight.
        cast(dict[str, object], document["adds"])["completing"] = self.state.followups_running()
        cast(dict[str, object], document["adds"])["overtaken"] = self.state.followups_overtaken()
        if (early_check := self.state.early_check()) is not None:
            document["early_check"] = early_check
        if self.spend is not None:
            document["spend"] = self.spend.snapshot()
        store = self.store
        if store is not None and self.inner is not None and store.open:
            try:
                details = await asyncio.to_thread(store.details)
            except QuoteMemError as error:
                details = {"unavailable": error.code}
            document["store"] = {**cast(dict[str, object], document["store"]), **details}
        if self.cloud is not None:
            document["cloud"] = await asyncio.to_thread(self.cloud.summary)
        return document

    async def _admin(self, path: str, receive: Receive, send: Send, record: RequestLog,
                     ) -> None:
        store = self.store
        if store is None or self.inner is None or not store.open:
            await _respond(send, 503, {"code": "service_unhealthy",
                                       "message": "The store is not open"},
                           [(b"retry-after", b"5")])
            return
        body, _, complete = await _read_body(receive, MAX_ADMIN_BODY)
        try:
            request = cast(object, json.loads(body)) if complete else None
        except ValueError:
            request = None
        user_id = cast(dict[str, object], request).get("user_id") if isinstance(
            request, dict) else None
        if not isinstance(request, dict) or not isinstance(user_id, str) or not user_id:
            await _respond(send, 400, {"code": "invalid_request",
                                       "message": "A JSON body with user_id is required"})
            return
        record.user_id = user_id
        fields = cast(dict[str, object], request)
        try:
            if path == "/agent/admin/delete-user":
                if fields.get("confirm") != user_id:
                    await _respond(send, 400, {
                        "code": "confirmation_required",
                        "message": "Repeat the user id in confirm to erase that user",
                    })
                    return
                registry = None if self.secrets is None else self.secrets.registry()
                sources = self.sources
                sweeps = self.sweeps

                def side_files() -> None:
                    # Inside the store's deletion: a cloud copy waits until these are gone.
                    if registry is not None:
                        registry.delete_user(user_id)
                    if sweeps is not None:
                        sweeps.forget_user(user_id)
                    if sources is not None:
                        try:
                            sources.drop_user(user_id)
                        except Exception as error:  # noqa: BLE001 - sources are best effort
                            write_line({"event": "memory_sources_failed",
                                        "error": type(error).__name__})

                result = await asyncio.to_thread(store.delete_user, user_id, then=side_files)
                self.state.adds_dropped(user_id)
            else:
                action = fields.get("action", "inspect")
                if action not in _REPAIR_ACTIONS:
                    await _respond(send, 400, {"code": "invalid_request",
                                               "message": "action is inspect, resume or skip"})
                    return
                result = await asyncio.to_thread(store.repair, user_id, cast(Any, action))
        except QuoteMemError as error:
            status = 409 if error.code == "operation_conflict" else (
                503 if error.code == "service_unhealthy" else 400 if error.code in {
                    "invalid_request", "scope_denied"} else 500)
            await _respond(send, status, {"code": error.code, "message": str(error)})
            self._forget_graphs()
            await self._settle(user_id)
            return
        await _respond(send, 200, result)
        # After the answer: a repair may have finished a forget that took recorded memories.
        self._forget_graphs()
        await self._settle(user_id)

    async def _list(self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
                    ) -> None:
        """``POST /memory/list``: one page of a user's memories (authenticated by the caller),
        each with its ``source`` (`sources_of`)."""
        from quotemem.api.memory_list import parse_list_request

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Memory list request is invalid")
            request = parse_list_request(body)
            record.user = self.user_hash(request.user_id)
            record.user_id = request.user_id
            await self._resolve_pending(scope, request.user_id)
            encoded = await asyncio.to_thread(store.list_memories, request)
            encoded = await self._listed_sources(request.user_id, encoded)
            if self.secrets_hidden:
                encoded = await asyncio.to_thread(
                    secret_reads.mask_body, encoded,
                    secret_reads.hidden(self._matcher(request.user_id)))
            elif self.sweeps is not None and (
                    marked := self.sweeps.hidden_values(request.user_id)) is not None:
                encoded = await asyncio.to_thread(
                    secret_reads.mask_body, encoded, secret_reads.hidden(marked))
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, encoded)
        # After the answer: the page lists only memories the store holds, so no row of a
        # forgotten one was served; the rows of the user's forgotten memories go now.
        await self._settle(record.user_id)

    async def _graph(self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
                     ) -> None:
        """``POST /memory/graph``: the graph of a user's memories (``api.memory_graph``).

        The forget mark is read first, then the graph is built and, while kept secrets are
        hidden, masked, all on a worker thread: the body may be megabytes. The graph carries
        no ``source``, so it neither resolves pending Adds nor settles source rows (those
        serve the source tool; forgotten memories leave the graph through the store's read).
        """
        from quotemem.api.memory_graph import mark_digest, parse_graph_request

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Memory graph request is invalid")
            request = parse_graph_request(body)
            record.user = self.user_hash(request.user_id)
            record.user_id = request.user_id
            hidden = self.secrets_hidden

            def build() -> bytes:
                mark = mark_digest(store.forget_mark(request.user_id))
                encoded = store.memory_graph(request, mark)
                if hidden:
                    encoded = secret_reads.mask_body(
                        encoded, secret_reads.hidden(self._matcher(request.user_id)))
                return encoded

            encoded = await asyncio.to_thread(build)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, encoded)

    async def _graph_mark(self, scope: Scope, receive: Receive, send: Send,
                          record: RequestLog) -> None:
        """``POST /memory/graph/mark``: the digest of a user's forget mark, which every
        committed forget or erasure of the user changes (``api.memory_graph``)."""
        from quotemem.api.memory_graph import (
            MemoryGraphMarkV1,
            mark_digest,
            parse_graph_mark_request,
        )

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Memory graph mark request is invalid")
            request = parse_graph_mark_request(body)
            record.user = self.user_hash(request.user_id)
            record.user_id = request.user_id
            mark = await asyncio.to_thread(store.forget_mark, request.user_id)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, MemoryGraphMarkV1(mark=mark_digest(mark)).model_dump_json().encode(
            "utf-8"))

    async def _defer(self, spend: SpendGuard, send: Send) -> None:
        """Answer an Add 429 ``spend_cap_reached`` while the day's cap is reached."""
        spend.deferred()
        self.state.add_refused("deferred")
        retry = spend.retry_after_seconds()
        await _respond(send, 429, {
            "code": "spend_cap_reached", "status": "deferred", "retry_after_seconds": retry,
            "message": "The daily provider spend cap is reached; retry after the reset",
        }, [(b"retry-after", str(retry).encode())])

    async def _refuse_add(self, scope: Scope, body: bytes, send: Send) -> bool:
        """Answer an Add the gateway defers or refuses; False forwards it.

        While the spend cap is reached, an authenticated Add whose result is already
        stored, or that this gateway acknowledged 202 and still counts in the background,
        is forwarded: the application answers its exact resend from the stored result,
        or 202 while it completes, without starting a new extraction (and refuses a
        changed body as before). Only a new Add is deferred.
        """
        if self.spend is not None and self.spend.exhausted() and not (
            self.authenticated(scope)
            and (request := add_request(body)) is not None
            and (self.state.in_background(request)
                 or request in await self._completed([request]))
        ):
            await self._defer(self.spend, send)
            return True
        if self.store is not None and self.store.deleting_any():
            try:
                user_id = cast(dict[str, object], json.loads(body)).get("user_id")
            except (ValueError, AttributeError):
                user_id = None
            if isinstance(user_id, str) and self.store.deleting(user_id):
                self.state.add_refused("deleting")
                await _respond(send, 409, {
                    "code": "user_deleting", "message": "This user's memory is being erased",
                })
                return True
        return False

    def serving(self, app: ASGIApp) -> ASGIApp:
        """Put ``app`` behind this gateway and report the serving phase."""
        self.inner = app
        self.state.enter("serving")
        return self

    async def _listener(self, scope: Scope, send: Send) -> None:
        """Answer a client's challenge with ``listener_proof`` for this service's port."""
        challenges = [value for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
                      if name.lower() == b"x-quotemem-challenge"]
        challenge = challenges[0].decode("latin-1") if len(challenges) == 1 else ""
        server = cast(tuple[str, int] | None, scope.get("server"))
        client = cast(tuple[str, int] | None, scope.get("client"))
        # Only a client on this computer checks a listener; a service others can reach
        # gives no proof, so no one elsewhere can test guesses of its token against one.
        if server is None or client is None or not is_loopback(server[0]) \
                or not is_loopback(client[0]):
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
            return
        if not _CHALLENGE.fullmatch(challenge):
            await _respond(send, 400, {"code": "invalid_request",
                                       "message": "x-quotemem-challenge must be 32 to 128 "
                                                  "lowercase hex digits"})
            return
        headers: list[tuple[bytes, bytes]] = []
        if self.address_nonce is not None:
            proof = address_proof(self.address_nonce, challenge)
            headers.append((b"x-quotemem-address-proof", proof.encode("ascii")))
        await _respond(send, 200, {"proof": listener_proof(
            self.credentials.secret, plain_address(server[0]), server[1], challenge)}, headers)

    async def _cloud(self, scope: Scope, receive: Receive, send: Send, action: str,
                     method: str) -> None:
        """``/agent/cloud/<action>``: one cloud copy action (``quotemem.cloud.routes``)."""
        from quotemem.cloud.routes import ACTIONS, MAX_BODY, answer
        server = cast(tuple[str, int] | None, scope.get("server"))
        client = cast(tuple[str, int] | None, scope.get("client"))
        cloud = self.cloud
        if cloud is None or server is None or client is None or not is_loopback(server[0]) \
                or not is_loopback(client[0]) or action not in ACTIONS:
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
            return
        if method != ACTIONS[action]:
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
            return
        if not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
            return
        request: object = {}
        if method == "POST":
            body, _, complete = await _read_body(receive, MAX_BODY)
            if not complete or len(body) > MAX_BODY:
                await _respond(send, 413, {"code": "payload_too_large",
                                           "message": "The request body is too large"})
                return
            try:
                request = json.loads(body) if body else {}
            except ValueError:
                request = None
            if not isinstance(request, dict):
                await _respond(send, 400, {"code": "invalid_request",
                                           "message": "The body is one JSON object"})
                return
        store = self.store
        opened = store is not None and self.inner is not None and store.open
        status, document, headers = await asyncio.to_thread(
            answer, cloud, action, cast(dict[str, Any], request), store_open=opened)
        await _respond(send, status, document, [(b"cache-control", b"no-store"), *headers])

    async def _imports(self, scope: Scope, receive: Receive, send: Send, action: str,
                       method: str) -> None:
        """``/agent/import/<action>``: one past-history import action
        (``quotemem.agent.import_routes``)."""
        from quotemem.agent.import_routes import ACTIONS, MAX_BODY, answer
        server = cast(tuple[str, int] | None, scope.get("server"))
        client = cast(tuple[str, int] | None, scope.get("client"))
        imports = self.imports
        if imports is None or server is None or client is None or not is_loopback(server[0]) \
                or not is_loopback(client[0]) or action not in ACTIONS:
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
            return
        if method != ACTIONS[action]:
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
            return
        if not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
            return
        request: object = {}
        if method == "POST":
            body, _, complete = await _read_body(receive, MAX_BODY)
            if not complete or len(body) > MAX_BODY:
                await _respond(send, 413, {"code": "payload_too_large",
                                           "message": "The request body is too large"})
                return
            try:
                request = json.loads(body) if body else {}
            except ValueError:
                request = None
            if not isinstance(request, dict):
                await _respond(send, 400, {"code": "invalid_request",
                                           "message": "The body is one JSON object"})
                return
        status, document = await asyncio.to_thread(
            answer, imports, action, cast(dict[str, Any], request))
        await _respond(send, status, document, [(b"cache-control", b"no-store")])

    @property
    def tracker(self) -> ClientTracker | None:
        """The console's client tracker; None without a console."""
        console = self.console
        return None if console is None else console.tracker

    def _begin(self, scope: Scope, path: str) -> TrackedCall | None:
        """Start tracking an authenticated request to a tracked route; else None."""
        tracker = self.tracker
        if tracker is None or path not in TRACKED_ROUTES or not self.authenticated(scope):
            return None
        client, version = parse_client(cast(list[tuple[bytes, bytes]], scope["headers"]),
                                       internal=scope.get(CONSOLE_SCOPE) is True)
        return tracker.begin(client, version, path)

    async def _end(self, call: TrackedCall, record: RequestLog) -> None:
        """Finish tracking one request; write the records when they are due."""
        tracker = self.tracker
        if tracker is None:
            return
        try:
            tracker.identify(call, user_id=record.user_id, session_id=record.session_id)
            tracker.end(call, record.status if record.status is not None else 500,
                        record.outcome)
            if tracker.flush_due():
                await asyncio.to_thread(tracker.flush)
        except Exception as error:  # noqa: BLE001 - tracking never fails a request
            write_line({"event": "client_tracking_failed", "error": type(error).__name__})

    def user_hash(self, user_id: str) -> str:
        """The log identity of one user: 16 hex digits of a keyed hash."""
        return hmac.new(self._user_key, user_id.encode("utf-8", errors="surrogatepass"),
                        hashlib.sha256).hexdigest()[:16]

    # Memory sources ----------------------------------------------------------------------
    @staticmethod
    def _client(scope: Scope) -> tuple[str, str | None]:
        """The tool and version a request names (``console`` only for the console's own)."""
        return parse_client(cast(list[tuple[bytes, bytes]], scope["headers"]),
                            internal=scope.get(CONSOLE_SCOPE) is True)

    @staticmethod
    async def _guarded[T](operation: Callable[[], T]) -> T | None:
        """Run one sources operation in a thread; a failure is logged and never fails a
        request (None)."""
        try:
            return await asyncio.to_thread(operation)
        except Exception as error:  # noqa: BLE001 - the sources are best effort
            write_line({"event": "memory_sources_failed", "error": type(error).__name__})
            return None

    def _open_store(self) -> AgentStore | None:
        store = self.store
        return store if store is not None and self.inner is not None and store.open else None

    async def _mark(self, user_id: str) -> tuple[int, int, int] | None:
        """The user's forget mark (``AgentStore.forget_mark``); None when unknown."""
        store = self._open_store()
        if store is None:
            return None
        return await self._guarded(lambda: store.forget_mark(user_id))

    def _forget_graphs(self) -> None:
        """Drop the store's kept memory graph after a forget or a deletion, so the text of
        a forgotten memory does not stay in the process (``AgentStore.forget_graphs``)."""
        store = self._open_store()
        if store is not None:
            store.forget_graphs()

    async def _settle(self, user_id: str | None) -> None:
        """Drop the user's source rows of memories a forget took (``sources.settle``)."""
        store, sources = self._open_store(), self.sources
        if store is None or sources is None or user_id is None:
            return
        await self._guarded(lambda: sources.settle(user_id, store))

    async def _resolve_pending(self, scope: Scope, user_id: str) -> None:
        """Record the user's acknowledged Adds whose result is now stored (`_read_items`,
        from a request made from ``scope``); the least tried first, a few per call."""
        sources = self.sources
        if sources is None or self._open_store() is None:
            return
        for pending in await self._guarded(lambda: sources.pending(user_id)) or []:
            await self._record_pending(scope, sources, pending)

    async def _record_pending(self, scope: Scope, sources: MemorySources,
                              pending: Pending) -> None:
        """Record one acknowledged Add whose result is stored; a pending one stays."""
        mark = await self._mark(pending.request[0])
        items = await self._read_items(scope, pending.request)
        if items is not None:
            await self._guarded(lambda: sources.recorded(
                pending.request, items, client=pending.client, version=pending.version,
                mark=mark, received=pending.received))

    async def _lookup(self, user_id: str, memory_ids: Iterable[str],
                      ) -> dict[str, dict[str, object]]:
        sources = self.sources
        if sources is None:
            return {}
        wanted = list(memory_ids)
        found = await self._guarded(lambda: sources.lookup(user_id, wanted)) or {}
        return {memory: source.document() for memory, source in found.items()}

    async def sources_of(self, scope: Scope, user_id: str, memory_ids: Iterable[str],
                         ) -> dict[str, dict[str, object] | None]:
        """Each memory's ``source`` (``{"client", "version", "at_ms", "action"}``), null for a
        memory without a record; the console's detail reads add it to their answers. The
        rows of the named memories that a forget took are dropped first; only those are
        checked.

        Args:
            scope: The request whose credentials read an acknowledged Add's items.
            user_id: The user.
            memory_ids: The memories.
        """
        wanted = list(memory_ids)
        await self._resolve_pending(scope, user_id)
        store, sources = self._open_store(), self.sources
        if store is not None and sources is not None:
            await self._guarded(lambda: sources.settle_memories(user_id, store, wanted))
        found = await self._lookup(user_id, wanted)
        return {memory: found.get(memory) for memory in wanted}

    async def _listed_sources(self, user_id: str, encoded: bytes) -> bytes:
        """One ``/memory/list`` page with each memory's ``source``; unchanged without sources
        or when the page cannot be read."""
        if self.sources is None:
            return encoded
        try:
            page = _object(json.loads(encoded))
        except ValueError:
            return encoded
        memories = None if page is None else page.get("memories")
        if page is None or not isinstance(memories, list):
            return encoded
        listed = [entry for entry in (_object(memory) for memory in cast(list[object], memories))
                  if entry is not None and isinstance(entry.get("memory_id"), str)]
        found = await self._lookup(user_id, (cast(str, entry["memory_id"]) for entry in listed))
        for entry in listed:
            entry["source"] = found.get(cast(str, entry["memory_id"]))
        return json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            inner = self.inner
            if inner is not None:
                await inner(scope, receive, send)
            return
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if path == "/agent/ready" and method == "GET":
            ready = self.inner is not None and self.state.phase == "serving"
            await _respond(send, 200 if ready else 503, {"ready": ready,
                                                       "phase": self.state.phase})
            return
        if path == LISTENER_ROUTE and method == "GET":
            await self._listener(scope, send)
            return
        console = self.console
        if console is not None and (path in CONSOLE_PATHS or path.startswith("/console/")):
            await console(scope, receive, send)
            return
        if (self.main_user is not None and not scope.get(CONSOLE_SCOPE)
                and path not in _ADMIN_ROUTES):
            routed = await self._one_user(scope, receive, send)
            if routed is None:
                return
            scope, receive, send = routed
        record = RequestLog(method, path if path in LOGGED_ROUTES else
                            "/agent/cloud" if path.startswith(CLOUD_PREFIX) else
                            "/agent/import" if path.startswith(IMPORT_PREFIX) else "other")
        started = time.monotonic()

        async def observed(message: Message) -> None:
            if message["type"] == "http.response.start" and record.status is None:
                record.status = cast(int, message["status"])
            await send(message)

        call = self._begin(scope, path)
        try:
            await self._dispatch(scope, receive, observed, record)
        finally:
            if self.cloud is not None and (record.forgot is not None or (
                    path == "/agent/admin/delete-user" and record.status == 200)):
                self.cloud.wake()
            if call is not None:
                await self._end(call, record)
            try:
                self.log({
                    "event": "request", "method": record.method, "route": record.route,
                    "user": record.user, "status": record.status,
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    "phase": self.state.phase, "counts": record.counts,
                })
            except Exception:
                pass

    async def _one_user(self, scope: Scope, receive: Receive, send: Send,
                        ) -> tuple[Scope, Receive, Send] | None:
        """One-user mode: the user a request names (its body's top-level ``user_id``, or a
        ``user_id`` query parameter; any method) becomes the main user, and the answer names
        that user in ``x-quotemem-user``; None once the request is answered here.

        Apps give one person different names (``default``, an OS account name, a test
        name); each is this service's one user. A client that keeps its users apart
        (``x-quotemem-user-scope: separate``, OpenClaw's per-sender mode) is refused with 403
        ``multi_user_required`` instead, so other people's chats never merge into it. A body
        too large to read is forwarded as it came (the strict contract refuses it).
        """
        main = cast(str, self.main_user)
        if (secret_reads.header(scope, USER_SCOPE_HEADER) == SEPARATE_USERS
                and self.authenticated(scope)):
            await _respond(send, 403, {"code": "multi_user_required",
                                       "message": MULTI_USER_MESSAGE})
            return None
        query = cast(bytes, scope.get("query_string", b""))
        if query:
            # A user named in the query (no route reads one today) is the main user too.
            pairs = urllib.parse.parse_qsl(query.decode("latin-1"), keep_blank_values=True)
            routed = [(name, main if name == USER_FIELD else value) for name, value in pairs]
            if routed != pairs:
                scope = {**scope, "query_string": urllib.parse.urlencode(routed).encode("ascii")}
        body, messages, complete = await _read_body(receive, MAX_NORMALIZED_BODY)
        if complete:
            try:
                fields = _object(json.loads(body))
            except (ValueError, RecursionError):
                fields = None
            named = None if fields is None else fields.get(USER_FIELD)
            if fields is not None and isinstance(named, str) and named != main:
                fields[USER_FIELD] = main
                body = json.dumps(fields, ensure_ascii=False).encode("utf-8")
                scope = {**scope, "headers": [
                    (name, value)
                    for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
                    if name.lower() != b"content-length"
                ] + [(b"content-length", str(len(body)).encode())]}
            messages = [{"type": "http.request", "body": body, "more_body": False}]
        replay = list(messages)

        async def replayed() -> Message:
            if replay:
                return replay.pop(0)
            return await receive()

        used = urllib.parse.quote(main, safe="").encode("ascii")

        async def named_answer(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [
                    *cast(list[tuple[bytes, bytes]], message.get("headers", [])),
                    (USER_HEADER, used)]}
            await send(message)

        return scope, replayed, named_answer

    async def _dispatch(
        self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
    ) -> None:
        inner = self.inner
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if self.keep_secrets and (path == "/agent/status" or path in _MARKED_ROUTES):
            send = self._marked(send)
        if path in {"/agent/status", "/agent/admin/delete-user", "/agent/admin/repair"}:
            if (method != "GET") if path == "/agent/status" else (method != "POST"):
                await _respond(send, 405, {"code": "method_not_allowed",
                                           "message": "Method not allowed"})
                return
            if not self.authenticated(scope):
                await _respond(send, 401, {"code": "authentication_failed",
                                           "message": "Authentication failed"})
                return
            if path == "/agent/status":
                await _respond(send, 200, await self.status_document())
            else:
                await self._admin(path, receive, send, record)
            return
        if path.startswith(CLOUD_PREFIX):
            await self._cloud(scope, receive, send, path[len(CLOUD_PREFIX):], method)
            return
        if path.startswith(IMPORT_PREFIX):
            await self._imports(scope, receive, send, path[len(IMPORT_PREFIX):], method)
            return
        if path in _STORE_READS:
            if method != "POST":
                await _respond(send, 405, {"code": "method_not_allowed",
                                           "message": "Method not allowed"})
                return
            if not self.authenticated(scope):
                mapped = public_error(QuoteMemError("authentication_failed",
                                                    "authentication_failed"))
                await _respond(send, mapped.status_code, mapped.body.model_dump(mode="json"))
                return
            reader = (self._list if path == "/memory/list" else self._graph
                      if path == GRAPH_ROUTE else self._graph_mark)
            await reader(scope, receive, send, record)
            return
        if path in BENCH_ROUTES:
            await _refuse(send, "invalid_request")
            return
        if inner is None:
            await _respond(send, 503, {
                "code": "service_unhealthy", "phase": self.state.phase,
                "message": "Memory is starting or its providers are unavailable",
            }, [(b"retry-after", b"5")])
            return
        if method != "POST" or path not in _USER_ROUTES:
            await inner(scope, receive, send)
            return
        body, messages, complete = await _read_body(receive, MAX_NORMALIZED_BODY)
        declared = secret_reads.header(scope, SECRETS_HEADER) == KEPT
        if not complete and not self.keep_secrets and (declared or path == "/memory/search"):
            # Content this service would have to hide (an unredacted request's, or a Search
            # query), too large to read.
            await _respond(send, 413, {"code": "invalid_request",
                                       "message": "The request is too large"})
            return
        if path in _FORGET_TARGETS:
            routed = forget_route(path, body) if complete else None
            if routed is None:
                await _refuse(send, "invalid_request" if self.authenticated(scope)
                              else "authentication_failed")
                return
        else:
            routed = PUBLIC_ROUTES[path]
        # From here on the request is the bench route's: the public name is only logged.
        path = routed
        scope = {**scope, "path": path, "raw_path": path.encode("ascii")}
        # Normalized off the event loop, a user's Adds still reach the store in the order
        # they were received (`_Arrivals`).
        arrival = (self._arrivals.arrive(_user_of(body, self.default_user_id))
                   if complete and path == "/add" and (
                       self.kept_store or declared or self._arrivals.last) else None)
        shielded = False
        try:
            if complete:
                if self.kept_store or declared or path in _HIDDEN_QUERIES:
                    # Matching values reads every token: never on the event loop.
                    body = await asyncio.to_thread(self._normalized, path, body, record,
                                                   declared=declared)
                else:
                    body = self._normalized(path, body, record, declared=declared)
                if path == "/add" and await self._refuse_add(scope, body, send):
                    return
                replay: list[Message] = [
                    {"type": "http.request", "body": body, "more_body": False}]
                scope = {**scope, "headers": [
                    (name, value)
                    for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
                    if name.lower() != b"content-length"
                ] + [(b"content-length", str(len(body)).encode())]}
            else:
                if (path == "/add" and messages[-1]["type"] == "http.request"
                        and self.spend is not None and self.spend.exhausted()):
                    # Too long to normalize and read: it can only be a new Add.
                    await self._defer(self.spend, send)
                    return
                replay = messages

            async def replayed() -> Message:
                if replay:
                    return replay.pop(0)
                return await receive()

            counted = {"/add": "add", "/search": "search"}.get(path)
            status: list[int] = []

            async def observed(message: Message) -> None:
                if message["type"] == "http.response.start":
                    status.append(cast(int, message["status"]))
                await send(message)

            adapted = path in {"/search", "/add", "/memory/history", "/memory/why"} or (
                self.kept_store and path in _KEPT_ADAPTED)
            planned: _Planned = _NOT_PLANNED
            if self.kept_store and complete and path in _FORGET_CONFIRMS:
                planned = await self._planned(path, body)
            request = add_request(body) if counted == "add" and complete else None
            if arrival is not None:
                await arrival.turn()
            # In a folder that keeps or kept secrets, an Add asking to forget something runs
            # to its end when its client stops waiting, as a forget confirmation does: its
            # forget runs, and so does the sweep of what it took.
            shielded = (self.sweeps is not None and request is not None
                        and await asyncio.to_thread(asks_to_forget, body))
            sources = self.sources
            if sources is not None and request is not None:
                # Stamped before the store sees it: a user's Adds run in the order received.
                record.received = sources.stamp()
        finally:
            # Handed on, or answered without the store: the user's next Add may follow.
            if arrival is not None:
                arrival.leave()
        # A resend of an Add acknowledged 202 is already counted in flight.
        started = counted == "add" and not self.state.in_background(request)
        if started:
            self.state.add_started()
        try:
            if adapted:
                await self._adapted(scope, replayed, observed, path, record,
                                    body if complete else None, planned=planned,
                                    shielded=shielded)
            else:
                await inner(scope, replayed, observed)
        finally:
            if started:
                self.state.add_finished()
            if request is not None and status and status[0] == 202:
                self.state.add_accepted(request)
            elif request is not None and status and status[0] == 200:
                self.state.adds_settled((request,))
            if status and counted is not None:
                self.state.responded(counted, status[0])
        if sources is not None and request is not None and status and status[0] == 202:
            # The tool and receipt stamp of an Add acknowledged early, until its result is read.
            client, client_version = self._client(scope)
            accepted, received = request, record.received
            await self._guarded(lambda: sources.accepted(accepted, client, client_version,
                                                         received=received))
        if path in _FORGET_CONFIRMS:
            record.forgot = record.user_id
        if record.forgot is not None:
            # After the answer: drop the kept graph, record what the user's finished Adds
            # saved, then drop the rows of the memories the forget took.
            self._forget_graphs()
            await self._resolve_pending(scope, record.forgot)
            await self._settle(record.forgot)

    def _add_secrets(self, body: bytes, declared: bool) -> AddSecrets | None:
        """How one Add treats secrets (`ingest.AddSecrets`); None as never kept."""
        secrets = self.secrets
        if secrets is None or not secrets.kept_store:
            return AddSecrets(mask=SecretMatcher()) if declared else None
        if secrets.keep:
            return AddSecrets(keep=True)
        return AddSecrets(
            mask=secrets.matcher(_user_of(body, self.default_user_id)) if declared else None)

    def _normalized(self, path: str, body: bytes, record: RequestLog, *,
                    declared: bool = False) -> bytes:
        """Normalize an Add or Search body and note its user and counts."""
        if path == "/add":
            add_secrets = self._add_secrets(body, declared)
            registered: list[Registered] = []
            body, notes = normalize_add(body, default_user_id=self.default_user_id,
                                        self_identity=self.self_identity,
                                        secrets=add_secrets, registered=registered)
            if registered:
                ids = add_request(body)
                self._register(_user_of(body, self.default_user_id), registered,
                               None if ids is None else ids[1], None if ids is None else ids[2])
            self.state.normalized(notes)
            record.counts.update({
                "dropped_messages": notes.dropped_messages,
                "dropped_user_speakers": notes.dropped_user_speakers,
                "redacted_spans": notes.redacted_spans,
            })
        elif path == "/search":
            body = normalize_search(body, default_user_id=self.default_user_id,
                                    default_top_k=self.default_top_k,
                                    queries=self.search_queries)
        elif path == "/memory/forget/statement/prepare":
            body = normalize_statement(body, queries=self.search_queries)
        try:
            raw: object = json.loads(body)
        except (ValueError, RecursionError):
            return body
        if isinstance(raw, dict):
            request = cast(dict[str, Any], raw)
            user = request.get("user_id")
            if isinstance(user, str):
                record.user = self.user_hash(user)
                record.user_id = user
            session = request.get("session_id")
            if path == "/add" and isinstance(session, str):
                record.session_id = session
            if path == "/add" and isinstance(request.get("messages"), list):
                record.counts["messages"] = len(cast(list[Any], request["messages"]))
            top_k = request.get("top_k")
            if path == "/search" and type(top_k) is int:
                record.counts["top_k"] = top_k
        return body

    def _register(self, user_id: str, values: list[Registered], session_id: str | None,
                  request_id: str | None) -> None:
        """Record the values an Add keeps, and where its short values were said (never
        logged); a failure costs only masking."""
        secrets = self.secrets
        registry = None if secrets is None else secrets.registry()
        if registry is None:
            return
        try:
            registry.register(user_id, values, session_id=session_id, request_id=request_id)
        except Exception as error:  # noqa: BLE001 - the Add goes on; the detector still masks
            write_line({"event": "secret_registry_unwritten", "error": type(error).__name__})

    async def _targets(self, body: bytes) -> tuple[str, set[str], dict[str, list[object]]] | None:
        """A forget confirmation's user, the kept values its targets hold and those that
        stand in its sentences (each read in its whole message), read before it runs, and
        each target memory with the revision it expects and the digests of its values; None
        when there are none or on failure."""
        store, sweeps = self.store, self.sweeps
        try:
            fields = _object(json.loads(body))
        except (ValueError, RecursionError):
            return None
        if store is None or sweeps is None or fields is None or not isinstance(
                fields.get("user_id"), str):
            return None
        user = cast(str, fields["user_id"])
        targets: list[tuple[str, str]] = []
        if isinstance(fields.get("memory_id"), str) and isinstance(
                fields.get("expected_revision_id"), str):
            targets.append((cast(str, fields["memory_id"]),
                            cast(str, fields["expected_revision_id"])))
        for target in cast(list[object], fields.get("targets") or []):
            row = _object(target)
            if row is not None and isinstance(row.get("memory_id"), str) and isinstance(
                    row.get("expected_revision_id"), str):
                targets.append((cast(str, row["memory_id"]),
                                cast(str, row["expected_revision_id"])))
        from quotemem.core.entities import QuoteSpanV1
        try:
            kept = await asyncio.to_thread(sweeps.finder, user)
            if kept is None:
                return None
            spans = [QuoteSpanV1.model_validate(span)
                     for span in cast(list[object], fields.get("spans") or [])]
            values = await asyncio.to_thread(store.secret_values, user,
                                             [revision for _, revision in targets], spans, kept)
            preread: dict[str, list[object]] = {}
            registry = self.secrets.registry() if self.secrets is not None else None
            for memory, revision in targets:
                held = await asyncio.to_thread(store.memory_values, user, revision, kept)
                preread[memory] = [revision, sorted(
                    {registry.key.digest(value) for value in held}) if registry else []]
        except Exception as error:  # noqa: BLE001 - the forget goes on without the sweep
            write_line({"event": "secret_values_unread", "error": type(error).__name__})
            return None
        return user, values, preread

    async def _planned(self, path: str, body: bytes) -> _Planned:
        """Before a forget confirmation runs: its sweep, ``planned`` with what its targets
        hold (``agent.value_sweeps``); none when they hold no kept value."""
        sweeps = self.sweeps
        found = await self._targets(body)
        if sweeps is None or found is None or not found[1]:
            return _NOT_PLANNED
        user, values, preread = found
        try:
            fields = cast(dict[str, object], json.loads(body))
            ids = _confirm_ids(path, fields)
            sweep_id = await asyncio.to_thread(sweeps.plan, user, "route", ids, values, preread)
        except Exception as error:  # noqa: BLE001 - the forget goes on without the sweep
            write_line({"event": "secret_sweep_unplanned", "error": type(error).__name__})
            return _NOT_PLANNED
        return sweep_id, ids

    async def _also_forgotten(self, user: str | None,
                              document: dict[str, Any]) -> dict[str, Any]:
        """A forget prepare's answer with the other memories its confirmation would forget
        because they hold a kept value it removes, or one that holds or lies inside one,
        each ``via: value``."""
        store, sweeps = self.store, self.sweeps
        confirmation = _object(document.get("confirmation"))
        if store is None or sweeps is None or user is None or confirmation is None:
            return document
        found = await self._targets(json.dumps(confirmation).encode("utf-8"))
        if found is None or not found[1]:
            return document
        _, values, preread = found
        try:
            marks = await asyncio.to_thread(sweeps.listing, user, values)
            registry = self.secrets.registry() if self.secrets is not None else None
            holders = await asyncio.to_thread(
                store.value_holders, user, marks, None if registry is None else registry.key)
        except Exception as error:  # noqa: BLE001 - the prepare is answered without the list
            write_line({"event": "secret_values_unread", "error": type(error).__name__})
            return document
        listed = [(memory, statement) for memory, statement in holders if memory not in preread]
        if not listed:
            return document
        return {**document, "secrets": {"also_forgotten": [
            {"memory_id": memory, "statement": statement, "via": "value"}
            for memory, statement in listed]}}

    def _with_report(self, scope: Scope, document: dict[str, Any],
                     report: SweepReport) -> dict[str, Any]:
        """An answer with its sweeps' report (`secrets`) and, for a client that sent its
        salt, the digests of the values swept (``forgotten_value_digests``, and
        ``forgotten_value_windows`` for the plugins that read a value's own characters)."""
        answer: dict[str, Any] = {**document, "secrets": report.document()}
        salt = secret_reads.header(scope, SALT_HEADER)
        if salt is not None and report.values:
            try:
                key = bytes.fromhex(salt.decode("ascii"))
            except ValueError:
                key = b""
            if len(key) == 32:
                answer["forgotten_value_digests"] = client_digests(key, report.values)
                answer["forgotten_value_windows"] = client_windows(key, report.values)
        return answer

    async def _swept(self, scope: Scope, record: RequestLog, planned: _Planned,
                     document: dict[str, Any]) -> dict[str, Any]:
        """After a forget confirmation that took its targets: mark its planned sweep, wait
        for it (``agent.value_sweeps``) and report it in the answer."""
        sweeps, user = self.sweeps, record.user_id
        sweep_id, ids = planned
        if sweeps is None or user is None or sweep_id is None:
            return document
        try:
            marked = await asyncio.to_thread(sweeps.mark, sweep_id)
        except Exception as error:  # noqa: BLE001 - marked again at the next start
            write_line({"event": "secret_sweep_failed", "error": type(error).__name__})
            return {**document, "secrets": {"swept": False, "pending": True}}
        if not marked:
            return document
        record.forgot = user
        report = await sweeps.report(user, ids)
        if report is None:
            return document
        if report.swept and (HOOKS.verdict_veto or HOOKS.verdict_authority) and not verdict(
                VerdictInput("agent_swept", "statement", None, None, ()), True).clear:
            report = replace(report, swept=False)
        return self._with_report(scope, document, report)

    def _shown(self, path: str, user_id: str | None, body: bytes) -> bytes:
        """An answer body as a folder that kept secrets shows it (`secret_reads`): with the
        switch on, the values whose forget is not a week old are hidden too, so a sweep
        still running never shows one."""
        matcher = self._matcher(user_id)
        if path in _FORGET_ROUTES:
            mask = (secret_reads.described(matcher)
                    if self.keep_secrets and path == "/memory/forget/statement/prepare"
                    or self.keep_secrets and path == "/memory/forget/prepare"
                    else secret_reads.hidden(matcher))
            return secret_reads.mask_body(body, mask)
        if self.secrets_hidden:
            return secret_reads.mask_body(body, secret_reads.hidden(matcher))
        marked = None if self.sweeps is None else self.sweeps.hidden_values(user_id)
        if marked is not None:
            body = secret_reads.mask_body(body, secret_reads.hidden(marked))
        if path == "/add":
            # In-chat forget outcomes never show a value.
            try:
                document = _object(json.loads(body))
            except (ValueError, RecursionError):
                return body
            report = None if document is None else _object(document.get("agent"))
            if document is None or report is None or not report.get("forgets"):
                return body
            forgets, changed = secret_reads.mask_leaves(report["forgets"],
                                                        secret_reads.hidden(matcher))
            if not changed:
                return body
            return json.dumps({**document, "agent": {**report, "forgets": forgets}},
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return body

    async def _adapted(
        self, scope: Scope, receive: Receive, send: Send, path: str, record: RequestLog,
        request: bytes | None, *, planned: _Planned = _NOT_PLANNED, shielded: bool = False,
    ) -> None:
        """Run the inner application, then adapt and count its complete response.

        A successful ``/add`` (200) whose request was read whole also gets its ``agent``
        report (`add_report`); its response is held until the report is ready. A
        successful ``/search`` whose request was read whole also gets the
        ``x-quotemem-forgets`` header (`_with_forgets`). With ``shielded``, the inner
        application hears of the client's disconnect only once its answer is complete, so
        the request runs to its end.
        """
        inner = self.inner
        assert inner is not None
        start: Message | None = None
        chunks: list[bytes] = []
        size = 0
        passing = False

        kept = self.kept_store
        hiding = kept and (self.secrets_hidden or path in _FORGET_ROUTES or (
            self.sweeps is not None and self.sweeps.hidden_values(None) is not None))
        refused = False
        answered = asyncio.Event()

        async def heard() -> Message:
            message = await receive()
            if shielded and message["type"] == "http.disconnect":
                await answered.wait()
            return message

        async def captured(message: Message) -> None:
            nonlocal start, size, passing, refused
            if refused:
                return
            if passing:
                await send(message)
            elif message["type"] == "http.response.start":
                start = message
            elif message["type"] == "http.response.body":
                chunk = cast(bytes, message.get("body", b""))
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_ADAPTED_RESPONSE and message.get("more_body", False):
                    passing = True
                    if hiding:
                        # Stored text that must be hidden is never streamed unread.
                        await _respond(send, 500, {"code": "response_too_large",
                                                   "message": "The answer is too large"})
                        refused = True
                        return
                    # Too large to adapt: send what is held and stream the rest.
                    assert start is not None
                    await send(start)
                    await send({"type": "http.response.body", "body": b"".join(chunks),
                                "more_body": True})
                elif not message.get("more_body", False):
                    assert start is not None
                    status, headers, body = _adapt(
                        path, cast(int, start["status"]),
                        cast(list[tuple[bytes, bytes]], start.get("headers", [])),
                        b"".join(chunks), record,
                    )
                    if path == "/add" and status == 200 and request is not None:
                        headers, body = await self._reported(scope, request, headers, body,
                                                             record)
                    if path == "/search" and status == 200 and request is not None:
                        headers = await self._with_forgets(request, headers)
                    if kept:
                        body = await self._kept_answer(scope, path, status, record, body,
                                                       planned, request)
                        headers = [(name, value) for name, value in headers
                                   if name.lower() != b"content-length"] + [
                            (b"content-length", str(len(body)).encode())]
                    await send({**start, "status": status, "headers": headers})
                    await send({"type": "http.response.body", "body": body,
                                "more_body": False})
            else:
                await send(message)

        try:
            await inner(scope, heard, captured)
        finally:
            answered.set()

    async def _kept_answer(self, scope: Scope, path: str, status: int, record: RequestLog,
                           body: bytes, planned: _Planned, request: bytes | None) -> bytes:
        """One answer of a folder that keeps or kept secrets: a forget's sweep (`_swept`,
        `_sweeps`), an Add's in-chat forget's sweeps (`_chat_swept`), then what may be shown
        (`_shown`, off the event loop).

        A statement forget's own check answers ``incomplete`` (a ``left_readable`` outcome)
        when a value it forgot is still said elsewhere, which is what the sweep then takes.
        So once every target is forgotten, it sweeps, and the confirmation is run again
        (``AgentStore.statement_confirmed``): when that check finds nothing left and no
        memory or Evidence holds a value any more, the answer is ``verified``, without the
        ``left_readable`` outcome."""
        if path in _FORGET_CONFIRMS and planned[0] is not None:
            try:
                document = _object(json.loads(body)) if status == 200 else None
            except (ValueError, RecursionError):
                document = None
            if document is not None and _sweeps(path, document):
                document = await self._swept(scope, record, planned, document)
                if document.get("status") != "verified" and request is not None:
                    document = await self._rechecked(request, document)
                body = json.dumps(document, ensure_ascii=False,
                                  separators=(",", ":")).encode("utf-8")
            elif self.sweeps is not None and await asyncio.to_thread(
                    self.sweeps.settle, planned[0]) and document is not None:
                # A hook answered the forget incomplete after it took a target (a veto by id,
                # a statement target left readable with its memory id): its sweep runs, as at
                # a start (`ValueSweeps.settle`). A forget that took nothing has its plan
                # abandoned there.
                document = await self._swept(scope, record, planned, document)
                body = json.dumps(document, ensure_ascii=False,
                                  separators=(",", ":")).encode("utf-8")
        elif path == "/add" and status == 200 and request is not None:
            body = await self._chat_swept(scope, request, body)
        elif path in _FORGET_PREPARES and status == 200:
            try:
                document = _object(json.loads(body))
            except (ValueError, RecursionError):
                document = None
            if document is not None:
                listed = await self._also_forgotten(record.user_id, document)
                if listed is not document:
                    body = json.dumps(listed, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")
        return await asyncio.to_thread(self._shown, path, record.user_id, body)

    async def _chat_swept(self, scope: Scope, request: bytes, body: bytes) -> bytes:
        """An Add's answer with the sweeps of what its in-chat forgets took, once they ran
        (at most ``value_sweeps.SWEEP_WAIT_SECONDS``, else reported pending); the answer
        as it was when it has none."""
        sweeps, ids = self.sweeps, add_request(request)
        if sweeps is None or ids is None:
            return body
        user, session_id, request_id = ids
        if not await asyncio.to_thread(
                sweeps.rows_for, user, {"session_id": session_id, "request_id": request_id}):
            return body
        try:
            document = _object(json.loads(body))
        except (ValueError, RecursionError):
            return body
        if document is None:
            return body
        report = await sweeps.report(user, {"session_id": session_id,
                                            "request_id": request_id})
        if report is None:
            return body
        return json.dumps(self._with_report(scope, document, report), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")

    async def _rechecked(self, request: bytes, document: dict[str, Any]) -> dict[str, Any]:
        """A swept statement forget's answer after its confirmation ran again: ``verified``
        when the sweep left no value and the new check left nothing readable; else as it
        was."""
        store = self.store
        report = _object(document.get("secrets"))
        if store is None or report is None or report.get("swept") is not True:
            return document
        try:
            fields = _object(json.loads(request))
            if fields is None:
                return document
            again = await asyncio.to_thread(store.statement_confirmed, fields)
        except Exception as error:  # noqa: BLE001 - the first answer stands
            write_line({"event": "secret_recheck_failed", "error": type(error).__name__})
            return document
        if again.get("status") != "verified":
            return document
        if (HOOKS.verdict_veto or HOOKS.verdict_authority) and not verdict(VerdictInput(
                "agent_rechecked", "statement", None, None, ()), True).clear:
            return document
        outcomes: list[object] = [
            outcome for outcome in cast(list[object], document.get("outcomes") or [])
            if (row := _object(outcome)) is None or row.get("outcome") != "left_readable"]
        return {**document, "status": "verified", "outcomes": outcomes,
                "scope_state": again.get("scope_state", document.get("scope_state"))}

    async def _reported(
        self, scope: Scope, request: bytes, headers: list[tuple[bytes, bytes]], body: bytes,
        record: RequestLog,
    ) -> tuple[list[tuple[bytes, bytes]], bytes]:
        """Add the ``agent`` report to one successful ``/add`` response body.

        A body that is not one successful JSON receipt is returned as it was.
        """
        receipt: dict[str, object] | None = None
        if len(body) <= MAX_ADD_RESPONSE:
            try:
                receipt = _object(json.loads(body))
            except ValueError:
                receipt = None
        if receipt is None or receipt.get("success") is not True:
            return headers, body
        ids = add_request(request)
        sources = self.sources
        # Read before the items: a forget committed after it makes the next settle check again.
        mark = await self._mark(ids[0]) if sources is not None and ids is not None else None
        items = await self._items(scope, request)
        forgets = await self._forgets(request)
        report = add_report(receipt, items, forgets)
        record.outcome = cast(str, report["status"])
        if report["status"] == "partial":
            self.state.partial_add()
        if sources is not None and ids is not None and items is not None:
            client, client_version = self._client(scope)
            found, completed = items, ids
            received = record.received
            await self._guarded(lambda: sources.recorded(
                completed, found, client=client, version=client_version, mark=mark,
                received=received))
        if forgets and ids is not None:
            # The Add's in-chat forget may have taken memories that have a row: settled once
            # the answer is sent.
            record.forgot = ids[0]
        reported = json.dumps({**receipt, "agent": report}, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
        return [
            (name, value) for name, value in headers if name.lower() != b"content-length"
        ] + [(b"content-length", str(len(reported)).encode())], reported

    async def _forgets(self, request: bytes) -> list[dict[str, object]]:
        """The Add's in-chat forget report (``AgentState.add_forgets``); empty on failure."""
        try:
            return await asyncio.to_thread(self.state.add_forgets, request)
        except Exception as error:  # noqa: BLE001 - the report is best effort; the Add succeeded
            write_line({"event": "add_forgets_unread", "error": type(error).__name__})
            return []

    async def _with_forgets(
        self, request: bytes, headers: list[tuple[bytes, bytes]],
    ) -> list[tuple[bytes, bytes]]:
        """One successful Search answer's headers with ``x-quotemem-forgets``: ``none`` when
        the request's user has no forget on record, ``some`` when they have one
        (`AgentStore.forgets_on_record`), read once the answer is complete. Without a store
        that can say, the headers are returned as they were."""
        store = self.store
        if store is None or not store.open:
            return headers
        try:
            fields = _object(json.loads(request))
        except ValueError:
            return headers
        user = None if fields is None else fields.get("user_id")
        if not isinstance(user, str) or not user:
            return headers
        try:
            recorded = await asyncio.to_thread(store.forgets_on_record, user)
        except Exception as error:  # noqa: BLE001 - the answer is sent without the header
            write_line({"event": "search_forgets_unread", "error": type(error).__name__})
            return headers
        if recorded is None:
            return headers
        return [*headers, (FORGETS_HEADER, b"some" if recorded else b"none")]

    async def _items(self, scope: Scope, request: bytes) -> list[dict[str, object]] | None:
        """Read one completed Add's items from ``/memory/add-items``; None on failure.

        The read is a request to the inner application of its own. Its ``receive`` hands
        over the query, then waits until the response is complete before it reports a
        disconnect: the memory reads watch for a disconnect while they run and drop the
        response on one, so a disconnect sent right after the query left every partial
        Add's ``reasons`` null.
        """
        try:
            fields = _object(json.loads(request))
        except ValueError:
            return None
        if fields is None:
            return None
        ids = tuple(fields.get(key) for key in ("user_id", "session_id", "request_id"))
        if not all(isinstance(value, str) for value in ids):
            return None
        return await self._read_items(scope, cast(tuple[str, str, str], ids))

    async def _read_items(self, scope: Scope, ids: tuple[str, str, str],
                          ) -> list[dict[str, object]] | None:
        """The items of the completed Add ``ids`` (`_items`), read with the service token
        by a request made from ``scope``; None when it is not completed or cannot be read."""
        inner = self.inner
        if inner is None:
            return None
        user_id, session_id, request_id = ids
        query = json.dumps({"schema_version": 1, "user_id": user_id, "session_id": session_id,
                            "request_id": request_id}).encode("utf-8")
        headers = [
            (name, value) for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
            if name.lower() == b"host"
        ] + [(b"authorization", f"Bearer {self.credentials.secret}".encode("ascii")),
             (b"content-type", b"application/json"),
             (b"content-length", str(len(query)).encode())]
        sub: Scope = {**scope, "path": "/memory/add-items", "raw_path": b"/memory/add-items",
                      "query_string": b"", "headers": headers}
        pending: list[Message] = [{"type": "http.request", "body": query, "more_body": False}]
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
            await inner(sub, receive, collect)
        except Exception:  # noqa: BLE001 - the report is best effort; the Add already succeeded
            return None
        finally:
            done.set()
        starts = [message for message in answer if message["type"] == "http.response.start"]
        if not starts or starts[0]["status"] != 200:
            return None
        data = b"".join(cast(bytes, message.get("body", b"")) for message in answer
                        if message["type"] == "http.response.body")
        try:
            return add_items(json.loads(data))
        except ValueError:
            return None


def _adapt(
    path: str, status: int, headers: list[tuple[bytes, bytes]], body: bytes,
    record: RequestLog,
) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
    """Adapt one complete response for agent clients and count it."""
    try:
        raw: object = json.loads(body)
    except (ValueError, RecursionError):
        return status, headers, body
    if not isinstance(raw, dict):
        return status, headers, body
    document = cast(dict[str, Any], raw)
    changed = False
    if path == "/search" and status == 200 and isinstance(document.get("data"), list):
        hits = cast(list[Any], document["data"])
        record.counts["hits"] = len(hits)
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            fields = cast(dict[str, Any], hit)
            content = fields.get("content")
            if isinstance(content, str) and (restored := original_text(content)) != content:
                fields["content"] = restored
                changed = True
    elif path == "/add" and status < 300 and isinstance(document.get("outcome"), dict):
        for name, value in cast(dict[str, Any], document["outcome"]).items():
            if type(value) is int:
                record.counts[name] = value
    elif path in {"/memory/history", "/memory/why"} and status == 403 \
            and document.get("code") == "scope_denied":
        status, changed = 404, True
        document = {"code": "memory_not_found", "retryable": False,
                    "detail": "memory_not_found", "message": NOT_A_MEMORY}
    if not changed:
        return status, headers, body
    adapted = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return status, [
        (name, value) for name, value in headers if name.lower() != b"content-length"
    ] + [(b"content-length", str(len(adapted)).encode())], adapted
