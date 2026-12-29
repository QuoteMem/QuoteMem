"""The agent profile's ASGI front: input normalization, readiness and status.

``AgentGateway`` wraps the bench application and serves the product's public memory
routes over it (`PUBLIC_ROUTES`): ``POST /memory/add``, ``/memory/search``,
``/memory/history``, ``/memory/provenance`` and ``/memory/add-results`` run the bench
routes ``/add``, ``/search``, ``/memory/history``, ``/memory/why`` and
``/memory/add-items`` with the same request and response bodies. Forget is one pair
(`forget_route`): ``POST /memory/forget/prepare`` names its target with exactly one of
``statement``, ``conversation``, ``delete_sources``, ``memory_id`` or ``memory_ids``.
``POST /memory/forget/confirm`` takes the prepare's ``confirmation`` exactly as returned.
A missing or ambiguous target is answered 422 ``invalid_request``. The bench routes' own names
(``/add``, ``/search``, ``/memory/why``, ``/memory/add-items``, ``/memory/forget``,
``/memory/forget/statement`` and ``/memory/forget/statement/prepare``) are not served
here (422 ``invalid_request``, as any unknown route); the bench server (``quotemem bench serve``)
keeps them.

Before the bench application exists (providers unreachable, store opening) it answers
the memory routes and ``/health`` with 503 and ``Retry-After``, so a plugin treats the
turn as having no memory and carries on. Once the service is stopping it answers every
request but a ``GET`` 503 ``service_stopping`` with ``Retry-After``: nothing new is
accepted (no Add is acknowledged 202) and the client keeps the request to send again.
The gateway's own records of an Add (its utterance rows, `agent.utterances`, and an
acknowledged Add's source stamp) are written before its answer leaves, so a stop that
cuts a request never leaves a client holding an answer those records lack. It always
answers:

- ``GET /agent/ready``: unauthenticated and content-free, 200 once serving;
- ``GET /agent/listener`` with ``x-quotemem-challenge: <32 to 128 hex digits>``:
  unauthenticated, and only from this computer (`_from_this_computer`, else 404);
  ``{"proof": "<hex>"}``: the hex HMAC-SHA256 under the service token of
  ``quotemem-listener-proof``, NUL, the address and port the service listens on, NUL
  and the challenge (`listener_proof`). A client on the same computer checks it before
  it sends the token: a program of another user that took the port cannot answer it;
- ``GET /agent/status``: authenticated with the service token; the phase, the
  store binding and details (users, quarantined users, active Add owners, Adds in
  flight and deferred, the embedding canary state, the log checkpoint), the day's
  spend, provider call records and request counters, and the default user
  (``default_user_id``), never content or keys; ``settings`` carries the switches and every
  other setting that is not at its default (``core.settings.Snapshot.report``);
- ``POST /agent/settings`` ``{"name": "privacy_data", "value": "keep", "confirm": "keep"}``:
  authenticated with the service token, and only from this computer (`_from_this_computer`,
  else 404); turns a switch, or with ``"value": null`` drops the choice
  (`AgentGateway.change_setting`). The change acts at once and is remembered in the data
  folder.

Once serving it also answers two operator routes, authenticated with the token:

- ``POST /agent/admin/delete-user`` ``{"user_id": X, "confirm": X}``: erase one
  user's memories and sources (``AgentStore.delete_user``) and, with subject photos
  (``photos``), shred the user's photos and models, reported as ``photos_removed`` and
  ``models_removed``; ``confirm`` must repeat the user id;
- ``POST /agent/admin/repair`` ``{"user_id": X, "action": "inspect"|"resume"}``:
  the existing explicit recovery of a stopped or quarantined Add owner.

and, authenticated with the same token as ``/memory/search``, ``POST /memory/list``
``{"user_id": X, "status": "current"|"past"|"possibly_outdated"|"all", "limit": 1..200,
"cursor": C}``: one page of the user's memories with their status and quotes, newest
change first (``quotemem.api.memory_list``); a user the store never saw gets an empty list.
``POST /memory/graph`` ``{"schema_version": 1, "user_id": X, "limit": 1..5000,
"before_ms": T}`` gives the console's universe views the graph of the user's memories, their
entities and status times, at one pin (``quotemem.api.memory_graph``), and
``POST /memory/graph/mark`` ``{"schema_version": 1, "user_id": X}`` a digest of the user's
view mark, which every forget of the user changes when it is accepted, released, expired or
committed, so an open view can reload. ``POST /memory/system/tables``,
``/memory/system/rows`` and ``/memory/system/stats`` give the console's system data view each
store of the user: rows of the stores a pinned read holds, through the same forget rules as the
list, and only counts of the others (``quotemem.api.memory_system``).
``POST /memory/sessions`` ``{"schema_version": 1, "user_id": X, "limit", "cursor", "query"}``
lists the user's conversations (``query``: only those whose shown text holds it), each with
its opaque handle (``conversation``), its first words (``preview``) and the tools that saved
the memories quoting it, and says ``pending_forget`` while a forget withholds every message;
``POST /memory/messages`` (one of ``conversation``, ``memory_id`` or ``evidence_id``; never the
session id a tool sent) gives one conversation's messages, for the console's original-text
view (``quotemem.api.memory_source``). Both are masked inside the read by the stored-text rule
of the answers' projection and carry the view mark they were read under (``view_mark``),
never the session id a tool sent. ``POST /memory/neighbourhood`` ``{"schema_version": 1,
"user_id": X, "memory_id": M}`` gives one memory's subjects and the memories quoting the same
message, sharing a subject or linked to it, read and masked as a conversation page
(``quotemem.api.memory_neighbourhood``): 400 ``invalid_request`` for a body it does not accept,
404 ``memory_not_found`` for an id naming no listed memory of the user.

With a cloud copy (``cloud``, ``quotemem.cloud.service.CloudService``) it also answers
``/agent/cloud/<action>`` (``quotemem.cloud.routes``): authenticated with the token and only
over the loopback interface (`_over_loopback`, else 404), with a body of at most 64 KiB;
protected cloud actions also need approval from the service's tray or terminal. The
request line names the route ``/agent/cloud`` and no body or answer of these routes is
logged. ``/agent/status`` then carries the cloud copy's summary as ``cloud``, and a forget
or a user's deletion wakes the cloud copy, which replaces the copy at once.

With a past-history import (``imports``, ``quotemem.agent.history_import``) it answers
``/agent/import/<action>`` (``quotemem.agent.import_routes``): authenticated with the token and
only over the loopback interface (`_over_loopback`, else 404), with a body of at most 1 MiB; the
request line names the route ``/agent/import`` and no body or answer is logged.

With a removal of kept privacy data (``removal``, ``quotemem.agent.privacy_removal``) it
answers ``POST /agent/remove-kept/<action>`` (``quotemem.agent.removal_routes``): authenticated
with the token and only from this computer (else 404); the request line names the route
``/agent/remove-kept`` and no body or answer is logged.

With a console (``console``, ``quotemem.agent.console.app``) the gateway hands it
``/console``, ``/console/*`` and ``/agent/console/code``, and tracks every authenticated
request to a memory, forget, list, history, provenance, status or operator route by the
tool it comes from (``console.clients.caller``, ``console.clients.ClientTracker``): the user,
the Add session, the status and a successful Add's ``agent.status``, never content.
Without one, those paths go on to the bench application as before and nothing is tracked.

With memory sources (``sources``, ``quotemem.agent.sources.MemorySources``) the gateway
records, for every successful Add, the memories its items wrote or found with the tool it
comes from (``unknown`` when nothing says which) and the Add's receipt
stamp, taken before the store sees the Add, and keeps an Add acknowledged 202 as pending
until its result is read. ``/memory/list`` then gives each memory a ``source``
(``{"client", "version", "at_ms", "action"}``, null without a record; `sources_of` serves
the console's detail reads). The rows of forgotten memories are dropped: a user is settled
once the answer to every forget confirmation, repair, list read and Add whose in-chat
forget did something is sent, and a detail read checks the memories it names first; a
deleted user's rows are dropped before the answer.

While the day's spend cap is reached a new Add, and any Add body too long to
normalize, is answered 429 ``spend_cap_reached`` (``status: deferred``, a short
``Retry-After`` because a cap can be raised at any time, and ``reset_after_seconds``,
the time to the next UTC midnight) and Search keeps serving stored memories. An
authenticated exact resend of an Add whose result is already stored
(``AgentStore.completed_adds``), such as the resend that reads back an Add sent
with ``Prefer: respond-async``, spends nothing and is still answered with that
result (200 and its ``agent`` object). So is a resend of an Add this gateway
acknowledged 202 and still counts in ``adds.background``: it answers 202 while the
Add completes and its result once stored, never 429. While a user is being deleted
their Adds are answered 409 ``user_deleting``.

A request that no model answered (429 ``provider_unavailable``) says ``status: deferred``
too when its end is known and more than a minute away: the day's spend cap is reached (its
code is then ``spend_cap_reached``), or the provider said for how long it refuses
(`AgentGateway._refused_until`). Whoever waits for an answer is told at once, and need not
send the request again and again.

``adds.in_flight`` in ``/agent/status`` counts every Add whose extraction has not
finished: the synchronous ones being answered and those acknowledged 202 with
``Prefer: respond-async`` (also reported alone as ``adds.background``), until a
resend reads their result or the status read finds it stored; a resend in progress
is not counted twice. An acknowledged Add
of a user later deleted stops counting; one acknowledged before a restart is
resumed by the store and shows in ``store.active_add_owners`` instead.

``adds.waiting`` counts the saves whose messages wait for memories, also those of an earlier
start: set aside because they could not be read, or held by a model provider that is out.
``store.waiting`` says of each case how many, since when, why, whether later saves wait too
and whether one was stored, with one sentence for a person (``line``; `quotemem.agent.waiting`).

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
- Every answer carries ``x-quotemem-request``, the id of its request in the log of the
  service (`quotemem.agent.request_line`, which writes the request's line).

Every Add body is normalized first (``quotemem.agent.ingest.normalize_add``).
All modes keep versioned speaker names and their participant ids. In agent
mode a user turn with only an unversioned label or a participant without a
name retains an attribution flag. Such a turn cannot issue a personal forget.
Only these omitted labels count towards ``dropped_user_speakers``.

Privacy data (``quotemem.agent.privacy``, which alone decides what the switch does). An Add,
a Search and a forget by statement are read under the position when they arrived, an answer
under the position when it leaves. A service that keeps privacy data marks every successful
answer of ``/memory/add``, ``/memory/search``, the forget routes and ``/agent/status`` with
``x-quotemem-secrets: kept``, which tells the plugins to stop redacting; a request whose
client did not redact declares it with the same header. With the switch off a request that
would have to be read for privacy data and is too large to read is refused
(``invalid_request``, 413). With it on keep, an Add whose values cannot be registered is
refused (``service_unhealthy``, 503) and nothing of it is stored.

Every answer passes one projection at its delivery (``quotemem.agent.privacy_projection``,
`_Delivery`), under one snapshot of the rules (``Rules.leaving``): with the setting off it
hides every email address and phone number and, in a folder that kept privacy data, every
kept secret value of the user it is about; whatever the setting, the values a forget has not
settled. The rule is looked at again when the answer is handed over, so nothing the change
hides begins to leave once a change of the setting is answered. With the
setting off every answer is read whole first, and an answer too large to hold is refused
(``response_too_large``) whenever the projection could change it. In a folder that kept
privacy data, a forget's answers never show a value. A confirmed forget, and an in-chat
forget an Add carries, also remove each kept value they took from everything the user said
before the forget (``agent.value_sweeps``): the confirmation's sweep is planned before it runs
and marked once it has run; the answer of the confirmation, or of the Add, waits for it
(``value_sweeps.SWEEP_WAIT_SECONDS``) and reports it in ``secrets`` and, for a client that sent
``x-quotemem-value-salt``, in ``forgotten_value_digests`` and ``forgotten_value_windows``. An
Add asking to forget something runs to its end when its client stops waiting. In a folder that
kept privacy data, or for a client that declares its content unredacted, an Add's
normalization runs off the event loop, and a user's Adds are still handed to the store in the
order they were received; in a folder that kept privacy data every projection runs off the
loop too.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import sqlite3
import threading
import urllib.parse
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn, cast

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, ValidationInfo, field_validator
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.adapters.http.errors import public_error
from quotemem.adapters.http.models import (
    AFTER_WRITE_SCOPE,
    ARRIVED_SCOPE,
    parse_add_body,
    sole_prompt,
)
from quotemem.agent import privacy_projection, secret_reads
from quotemem.agent.address import address_proof
from quotemem.agent.console.clients import (
    ACTIVE_MS,
    CONSOLE_SCOPE,
    IMPORT_SCOPE,
    TRACKED_ROUTES,
    UNKNOWN_CLIENT,
    ClientTracker,
    TrackedCall,
    caller,
)
from quotemem.agent.forget_mentions import UNREAD, UNREAD_DISK
from quotemem.agent.ingest import (
    DEFAULT_SESSION_ID,
    IngestNotes,
    normalize_add,
    normalize_search,
    normalize_statement,
)
from quotemem.agent.json_request import json_object
from quotemem.agent.photo_copies import copy_notice
from quotemem.agent.photo_forget import PhotoCheck, PhotoForgets
from quotemem.agent.privacy import (
    Privacy,
    Rules,
    fixed_form,
    has_mark,
    on_event_loop,
    position_headers,
)
from quotemem.agent.privacy_projection import Disclosure, Owner, PrivacySnapshot
from quotemem.agent.request_line import answered, entrance, stopping
from quotemem.agent.request_line import refused as _refused
from quotemem.agent.routing import ProviderHealth
from quotemem.agent.secrets import KEPT, SALT_HEADER, SECRETS_HEADER, SecretMatcher
from quotemem.agent.spend import ASK_AGAIN_SECONDS, REFUSAL_CODE
from quotemem.agent.tray.strings import opening_text
from quotemem.agent.users import MAX_USER_ID_CHARS, check_name, user_of
from quotemem.agent.utterances import Admission, Utterances, turns_header
from quotemem.agent.value_sweeps import SweepReport, client_digests, client_windows
from quotemem.core import service_log
from quotemem.core.add_outcome import AddOutcomeV1
from quotemem.core.clock import computer_ms, now_ms
from quotemem.core.errors import QuoteMemError, StoreClosed, in_words
from quotemem.core.extraction_policy import SelfIdentityRule
from quotemem.core.outcome_table import OUTCOME_TABLE
from quotemem.core.request_json import request_json
from quotemem.core.service_log import Place
from quotemem.core.settings import MODELS, Settings
from quotemem.core.storage_faults import is_passing, storage_fault
from quotemem.core.technical_types import ExternalId
from quotemem.core.tool_names import NameCheck, name_check, settled_tool, shown_tool
from quotemem.service.forget_hooks import HOOKS, VerdictInput, verdict

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.console.app import ConsoleApp
    from quotemem.agent.disk_state import DiskState
    from quotemem.agent.history_import import HistoryImports
    from quotemem.agent.photos import SubjectPhotos
    from quotemem.agent.place_models import PlaceModels
    from quotemem.agent.privacy_removal import PrivacyRemoval
    from quotemem.agent.probe import ProbeResult
    from quotemem.agent.provider_settings import ProviderSettings
    from quotemem.agent.sources import MemorySources, Pending
    from quotemem.agent.spend import SpendGuard
    from quotemem.agent.value_sweeps import ValueSweeps
    from quotemem.api.memory_neighbourhood import MemoryNeighbourhoodRequestV1
    from quotemem.api.memory_source import (
        HeldRequest,
        MemoryMessagesRequestV1,
        MemorySessionsRequestV1,
        SourceAnswer,
        ToolsOf,
    )
    from quotemem.cloud.service import CloudService

type Phase = Literal["probing", "upgrading", "opening", "serving", "stopping"]
UPGRADING: Phase = "upgrading"
OPENING: Phase = "opening"
STOPPING: Phase = "stopping"

MAX_NORMALIZED_BODY = 4 * 1_048_576
"""Bodies above this are forwarded untouched; the strict contract refuses them anyway."""
DELETION_RETRY_SECONDS = 30.0
"""How long a deletion of a user that broke off waits until it is gone on with again."""
MAX_ADMIN_BODY = 65_536
_ADD_IDS: Final = TypeAdapter(tuple[ExternalId, ExternalId, ExternalId])
_READ_ATTEMPTS = 3
"""How often what an answer shows is read because the privacy rule, the view mark or an
expiry changed before it could be delivered; then the answer is 429 ``delivery_busy``."""
MAX_ADAPTED_RESPONSE = 16 * 1_048_576
"""Responses above this are passed through unadapted."""
FORGETS_HEADER = b"x-quotemem-forgets"
"""The Search answer's header that says whether its user has a forget on record."""
GENERATION_HEADER = b"x-quotemem-history-generation"
"""A forget's answer header: its user's history generation after the forget
(`AgentStore.history_generation`), the same id ``/agent/history`` answers with."""
PUBLIC_ROUTES: Mapping[str, str] = {
    "/memory/add": "/add",
    "/memory/search": "/search",
    "/memory/history": "/memory/history",
    "/memory/provenance": "/memory/why",
    "/memory/add-results": "/memory/add-items",
    "/memory/forget/read": "/memory/forget/statement/read",
}
"""Each public memory route and the bench application route that serves it."""
FORGET_PREPARE = "/memory/forget/prepare"
FORGET_CONFIRM = "/memory/forget/confirm"
_FORGET_TARGETS: Mapping[str, tuple[tuple[str, str], ...]] = {
    # Field naming a forget and the route that accepts it.
    FORGET_PREPARE: (("statement", "/memory/forget/statement/prepare"),
                     ("conversation", "/memory/forget/statement/prepare"),
                     ("delete_sources", "/memory/forget/statement/prepare"),
                     ("memory_ids", "/memory/forget/prepare"),
                     ("memory_id", "/memory/forget/prepare")),
    FORGET_CONFIRM: (("plan_binding", "/memory/forget/statement"),
                     ("memory_ids", "/memory/forget"),
                     ("memory_id", "/memory/forget")),
}
_FORGET_BY_ID: Final = "/memory/forget"
_FORGET_CONFIRMS = frozenset({_FORGET_BY_ID, "/memory/forget/statement"})
"""The bench routes a forget confirmation runs; each may remove memories."""
_CHANGES = frozenset({"/memory/add", FORGET_CONFIRM})
"""The public routes that may have forgotten something when their answer is lost."""
BENCH_ROUTES = frozenset({
    "/add", "/search", "/memory/why", "/memory/add-items", "/memory/forget",
    "/memory/forget/statement/prepare", "/memory/forget/statement",
    "/memory/forget/statement/read",
})
"""Bench application routes the product server does not serve under their own names."""
GRAPH_ROUTE = "/memory/graph"
GRAPH_MARK_ROUTE = "/memory/graph/mark"
SYSTEM_ROUTES = frozenset({"/memory/system/tables", "/memory/system/rows", "/memory/system/stats"})
"""The system data view's reads (``quotemem.api.memory_system``)."""
SESSIONS_ROUTE = "/memory/sessions"
MESSAGES_ROUTE = "/memory/messages"
HELD_ROUTE = "/memory/add-held"
REVIEW_ROUTE = "/memory/add-review"
SOURCE_ROUTES = frozenset({SESSIONS_ROUTE, MESSAGES_ROUTE, HELD_ROUTE})
NEIGHBOURHOOD_ROUTE = "/memory/neighbourhood"
HISTORY_ROUTE = "/agent/history"
_STORE_READS = frozenset({HISTORY_ROUTE, "/memory/list", GRAPH_ROUTE, GRAPH_MARK_ROUTE,
                          *SYSTEM_ROUTES, *SOURCE_ROUTES, REVIEW_ROUTE,
                          NEIGHBOURHOOD_ROUTE})
"""Routes the gateway answers from the store itself, authenticated by the service token."""
SETTINGS_ROUTE = "/agent/settings"
"""Turns a switch (`AgentGateway.change_setting`)."""
SETTING_REFUSALS: Mapping[str, int] = {
    "invalid_request": 400, "invalid_value": 400, "confirm_needed": 400, "price_needed": 400,
    "key_required": 400, "schema_invalid": 400, "provider_unavailable": 400,
    "settings_locked": 409, "not_a_switch": 409, "settings_changed": 409,
    "removal_unfinished": 409, "workspace_binding_mismatch": 409}
"""The status of each refusal of a change; any other failure is 500 ``settings_not_saved``."""
LOGGED_ROUTES = frozenset({
    *PUBLIC_ROUTES, FORGET_PREPARE, FORGET_CONFIRM, "/health", "/agent/status", *_STORE_READS,
    SETTINGS_ROUTE,
})
"""The routes of `PUBLIC_ROUTES`, of the forget pair and of the gateway itself."""
_USER_ROUTES = LOGGED_ROUTES - {"/health", "/agent/status", SETTINGS_ROUTE, *_STORE_READS}
_MARKED_ROUTES = frozenset({
    "/memory/add", "/memory/search", FORGET_PREPARE, FORGET_CONFIRM, "/agent/status"})
"""The routes whose successful answers say that the service keeps secrets."""
_UPDATE = "/agent/update"
_ADMIN_ROUTES = frozenset({"/agent/admin/delete-user", "/agent/admin/repair", _UPDATE})
"""Operator routes are independent of the caller's default user."""
_FORGET_ROUTES = frozenset({"/memory/forget/prepare", "/memory/forget",
                            "/memory/forget/statement/prepare", "/memory/forget/statement"})
_FORGET_PREPARES = frozenset({"/memory/forget/prepare", "/memory/forget/statement/prepare"})
_TOLD_ROUTES = frozenset({"/add", "/memory/forget/statement/read", *_FORGET_ROUTES})
"""The routes whose answers carry accounts of requests (``agent.forget_mentions``)."""
_HIDDEN_QUERIES = frozenset({"/search", "/memory/forget/statement/prepare",
                             "/memory/forget/statement/read"})
"""Bench routes whose query or statement the service hides before it runs them."""
type _Planned = tuple[str | None, Mapping[str, str]]
"""A forget confirmation's planned sweep and the ids its rows are found by
(`AgentGateway._planned`)."""
_NOT_PLANNED: _Planned = (None, {})
UNPLANNED = ("Nothing was forgotten: the service could not record which kept values this "
             "forget hides. Try again in a moment.")
"""The message of a forget confirmation refused because its sweep could not be planned."""
CHAT_UNPLANNED = ("Not forgotten yet: the service could not record which kept values this "
                  "forget hides. Ask again to forget it.")
"""The message of an in-chat forget request that did not run for the same reason."""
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
REMOVAL_PREFIX = "/agent/remove-kept/"
"""The token routes of the removal of kept privacy data (``agent.removal_routes``), logged as
``/agent/remove-kept``."""
IMPORT_PREFIX = "/agent/import/"
PLACE_MODEL_PATH = "/agent/place-models/"
"""``quotemem place model``'s token routes: ``/agent/place-models/<console route>`` runs the
console's place-model route of the same name (``agent.place_models.routes``), logged as
``/agent/place-models`` with no body or answer."""
"""The past-history import's token routes (``quotemem.agent.import_routes``), logged as
``/agent/import``."""
_CHALLENGE = re.compile(r"[0-9a-f]{32,128}")
MAX_LIST_BODY = 65_536
_GRAPH_ATTEMPTS = 3
"""Builds of one graph answer while forgets keep changing what it may show
(`AgentGateway._graph`); then the request is answered 429 ``delivery_busy``."""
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


@dataclass
class RequestLog:
    """What the gateway notes of one request for its client tracking and for what follows its
    answer. Its ``counts`` are those of the request's line in the log."""

    status: int | None = None
    counts: dict[str, int] = field(default_factory=lambda: {})
    owner: Owner = field(default_factory=Owner)
    """The user the answer is about (``user_id``), for its projection too."""
    session_id: str | None = None
    outcome: str | None = None
    reasons: dict[str, int] | None = None
    received: int | None = None
    """An Add's receipt stamp (``MemorySources.stamp``), with memory sources."""
    forgot: str | None = None
    """The user whose sources to settle once the answer is sent (a forget ran)."""
    conversation_source: str | None = None
    """One source to check for a whole conversation cut after confirmation."""
    photo_check: PhotoCheck | None = None
    derived_request_id: bool = False
    already_saved: int = 0
    """The messages of an Add left out as delivered before (``agent.utterances``)."""
    resent: bool = False
    """An Add acknowledged 202 before and not known stored, sent again to read its result."""

    @property
    def user_id(self) -> str | None:
        return self.owner.user_id

    @user_id.setter
    def user_id(self, user_id: str | None) -> None:
        self.owner.user_id = user_id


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
    part: str | None = None
    code: str | None = None
    hint: str | None = None
    told: str | None = None
    pattern: str | None = None
    settings: tuple[str, ...] = ()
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


def provider_report(
    endpoints: Mapping[str, dict[str, object]],
    health: Mapping[str, dict[str, object]],
    thinking_unavailable: Callable[[str], bool],
    shown: Callable[[Mapping[str, object]], dict[str, object]],
) -> dict[str, dict[str, object]]:
    """The same model settings, call counts and probe findings for check and status."""
    return {role: shown({**endpoints.get(role, {}), **health.get(role, {}),
                         **({"thinking_unavailable": True} if thinking_unavailable(role) else {})})
            for role in {**health, **endpoints}}


@dataclass
class AgentState:
    """Everything ``/agent/status`` reports; updated by the service and the gateway."""

    store: dict[str, object]
    health: ProviderHealth
    endpoints: dict[str, dict[str, object]]
    shown: Callable[[Mapping[str, object]], dict[str, object]] = dict
    """How a provider's entry is shown: a key can stand where its model or address should."""
    clock_ms: Callable[[], int] = field(default=now_ms)
    thinking_unavailable: Callable[[str], bool] = field(default=lambda _role: False)
    phase: Phase = "probing"
    phase_since_ms: int = 0
    opening_refusal: dict[str, object] | None = None
    _opening_step: str | None = None
    _opening_count: int = 0
    _step_since_ms: int = 0
    started_at_ms: int = 0
    probe: ProbeRecord = field(default_factory=ProbeRecord)
    requests: dict[str, RequestCounters] = field(default_factory=lambda: {
        "add": RequestCounters(), "search": RequestCounters(),
    })
    ingest: dict[str, int] = field(default_factory=lambda: {
        "redacted_spans": 0, "redacted_pii": 0, "dropped_messages": 0,
        "dropped_user_speakers": 0, "scaled_timestamps": 0, "parsed_timestamps": 0,
        "derived_request_ids": 0, "defaulted_fields": 0,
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
    swept_forgets: Callable[[bytes], list[dict[str, object]]] = field(default=lambda _body: [])
    """The same report once the kept values its requests asked for were taken as well."""
    followups_running: Callable[[], int] = field(default=lambda: 0)
    """Background completions of acknowledged Adds still running, their forget work
    included (``service/add_followup.py``, set by ``serve``)."""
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
            self._opening_step = None

    @property
    def starting(self) -> bool:
        """Whether the providers are still checked or the store is still being opened."""
        return self.phase in ("probing", UPGRADING, OPENING)

    def opening_step(self, step: str) -> None:
        """Record a fixed bootstrap step name without any store details."""
        with self._lock:
            if self.phase in (OPENING, UPGRADING):
                phase = UPGRADING if step.startswith("upgrade_") else OPENING
                if self.phase != phase:
                    self.phase, self.phase_since_ms = phase, self.clock_ms()
            self._opening_step, self._step_since_ms = step, self.clock_ms()
            self._opening_count = 0

    def opening_rows(self, rows: int) -> None:
        """Count a completed batch in the current step."""
        with self._lock:
            self._opening_count += rows

    def _progress(self, *, private: bool = False) -> dict[str, object]:
        if self.phase not in (OPENING, UPGRADING):
            return {}
        now = self.clock_ms()
        elapsed = max(0, now - self.phase_since_ms)
        result: dict[str, object] = {"opening_elapsed_ms": elapsed}
        if self._opening_step is not None:
            result.update(opening_step=self._opening_step,
                          opening_step_elapsed_ms=max(0, now - self._step_since_ms))
            if private:
                result.update(
                    opening_count=self._opening_count,
                    opening_text=opening_text(self._opening_step, elapsed, self._opening_count),
                )
        return result

    def startup(self) -> dict[str, object]:
        """Return the public opening fields under the phase lock."""
        with self._lock:
            return {"phase": self.phase, **self._progress()}

    def probed(self, result: ProbeResult) -> None:
        """Record one provider probe."""
        with self._lock:
            self.probe = ProbeRecord(
                attempts=self.probe.attempts + 1, ok=result.ok, role=result.role,
                part=result.part, code=result.code, hint=result.hint, told=result.told,
                pattern=result.pattern, settings=result.settings, at_ms=self.clock_ms())

    def normalized(self, notes: IngestNotes) -> None:
        """Count what normalization changed."""
        with self._lock:
            self.ingest["redacted_spans"] += notes.redacted_spans
            self.ingest["redacted_pii"] += notes.redacted_pii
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
        health = cast(Mapping[str, dict[str, object]], self.health.snapshot())
        with self._lock:
            return {
                "adds": {"in_flight": self.adds_in_flight + len(self.adds_background),
                         "background": len(self.adds_background),
                         "deferred": self.adds_deferred,
                         "refused_deleting": self.adds_refused_deleting},
                "service": "quotemem", "profile": "agent", "version": _version(),
                "phase": self.phase, "phase_since_ms": self.phase_since_ms,
                **self._progress(private=True),
                "started_at_ms": self.started_at_ms, "now_ms": self.clock_ms(),
                "computer_ms": computer_ms(), "store": dict(self.store),
                "providers": provider_report(self.endpoints, health, self.thinking_unavailable,
                                             self.shown),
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
        fields = _object(request_json(body))
    except (ValueError, RecursionError):
        return default
    user = None if fields is None else fields.get("user_id")
    return user if isinstance(user, str) and user else default


_VERIFIED: Final = "verified"
_INCOMPLETE: Final = "incomplete"


def _sweeps(path: str, document: Mapping[str, object]) -> bool:
    """Whether a forget confirmation's answer lets a kept secret's sweep run: a verified
    one, or a statement forget whose every target was forgotten and whose own check left
    something readable (the value said elsewhere)."""
    if document.get("status") == _VERIFIED:
        return True
    if path != "/memory/forget/statement" or document.get("status") != _INCOMPLETE:
        return False
    outcomes = [_object(outcome) for outcome in cast(list[object],
                                                    document.get("outcomes") or [])]
    left = False
    for outcome in outcomes:
        if outcome is None:
            return False
        if outcome.get("possible_matches"):
            return False
        if outcome.get("outcome") == "left_readable" and outcome.get("memory_id") is None:
            left = True
        elif outcome.get("outcome") not in {"verified", "taken_whole", "forgotten_earlier"}:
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
    """The ids a forget confirmation's sweep is found by: its route, client session, request
    and what it confirms, the same when the confirmation is sent again."""
    plan = fields.get("plan_binding") or fields.get("selection") or fields.get("intent_key")
    return {"route": path, "session_id": str(fields.get("client_session_id") or ""),
            "request_id": str(fields.get("request_id") or ""), "plan": str(plan or "")}


def asks_to_forget(body: bytes) -> bool:
    """Whether a normalized ``/add`` body's messages ask to forget something, as the
    ``agent`` Add mode reads them (``ingestion.forget_requests``)."""
    from quotemem.ingestion.boundary import parse_add_request
    from quotemem.ingestion.forget_requests import forget_requests

    try:
        request = parse_add_request(request_json(body))
    except (QuoteMemError, ValueError, RecursionError):
        return False
    return bool(forget_requests(request.messages, complete=True))


def add_request(body: bytes) -> tuple[str, str, str] | None:
    """The ``(user_id, session_id, request_id)`` of a normalized ``/add`` body, else None:
    also for ids no Add is stored under."""
    try:
        fields = _object(request_json(body))
        return None if fields is None else _ADD_IDS.validate_python(
            tuple(fields.get(name) for name in ("user_id", "session_id", "request_id")))
    except (ValueError, RecursionError):
        return None


def forget_route(path: str, body: bytes) -> str | None:
    """The bench route that serves one public forget request, else None.

    Args:
        path: ``/memory/forget/prepare`` or ``/memory/forget/confirm``.
        body: The complete request body.

    Returns:
        Statements and whole source selections use the statement route. Individual and grouped
        ids use the by-id route. Reject missing or ambiguous forms, and a body that its route
        cannot read (`json_object`): the photos of a forget are checked before that route.
    """
    fields = json_object(body)
    if fields is None:
        return None
    named = [route for name, route in _FORGET_TARGETS[path] if name in fields]
    return named[0] if len(named) == 1 else None


async def _refuse(send: Send, code: Literal[
        "invalid_request", "authentication_failed", "operation_conflict", "service_unhealthy",
]) -> None:
    """Answer the bench application's error body for ``code`` (``PublicErrorV1``)."""
    mapped = public_error(QuoteMemError(code, code))
    body = mapped.body.model_dump_json().encode("utf-8")
    await send({"type": "http.response.start", "status": mapped.status_code, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
    ]})
    await send({"type": "http.response.body", "body": body})


def _count(value: object) -> int:
    return value if type(value) is int else 0


_UNSETTLED = ("rejected", "unresolved")
"""The categories of an add-item that wrote no memory."""

_UNSETTLED_CODES = {code for code, rule in OUTCOME_TABLE.items() if rule.category in _UNSETTLED}
"""Closed Add dispositions. HeldItem also reports a hold before extraction."""


def _reasons(items: Sequence[Mapping[str, object]]) -> dict[str, int]:
    """The reason codes of the rejected and unresolved items, with their counts."""
    reasons: dict[str, int] = {}
    for item in items:
        code = item.get("reason_code")
        if (item.get("category") in _UNSETTLED and isinstance(code, str)
                and (code in _UNSETTLED_CODES or code == "possible_restatement")):
            reasons[code] = reasons.get(code, 0) + 1
    return dict(sorted(reasons.items()))


def _reported_item(item: Mapping[str, object]) -> dict[str, object]:
    """One add-item as the Add report names it: ids only, and a rejected or unresolved item's
    public reference (`_unsettled_ref`; an unresolved identity's included), null for every
    other item."""
    return {
        "category": item.get("category"),
        "reason_code": item.get("reason_code"),
        "memory_ids": _ids(item.get("memory_ids")),
        "target_memory_ids": _ids(item.get("target_memory_ids")),
        "item_ref": _unsettled_ref(item),
    }


def add_report(
    receipt: Mapping[str, object], items: Sequence[Mapping[str, object]] | None,
    forgets: Sequence[Mapping[str, object]] | None = (),
) -> dict[str, object]:
    """The ``agent`` object of one successful Add receipt.

    Args:
        receipt: The bench ``/add`` response document.
        items: The request's add-items (`add_items`); None when they could not be read.
        forgets: The Add's in-chat forget requests and what each did (``forgets``); None when
            they could not be read.

    Returns:
        - ``status``: ``stored`` when no fact was rejected or left unresolved, else ``partial``
          (``deleted`` for a resend its user's deletion erased: `deleted_report`);
        - ``waiting``, when present: messages of the request could not be read. They are kept
          and are read again by themselves, and its next answer says what came of them. It
          holds the entry of `quotemem.agent.waiting.told` (``since_ms``, ``why``, ``line``).
          Such a receipt is always ``partial``.
        - ``unresolved`` and ``rejected``: the receipt's counts;
        - ``reasons``: the reason code of each fact counted ``rejected`` or ``unresolved``, with
          its count (an empty object for a stored Add, null when the items are unknown);
        - ``items``: every item in item order, so a stored Add says what it did too (null when
          unknown): its ``category`` and ``reason_code``, ``memory_ids`` (the memories it wrote,
          or the one already stating its fact) and ``target_memory_ids`` (the memories it ended
          or contradicted, or an unresolved item's judged targets). Ids only, of memories a
          read still shows: a reader fetches the statements, and a memory this Add's in-chat
          forget took is not named. ``item_ref`` is a ``rejected`` or ``unresolved`` item's
          public reference, as ``/memory/add-results`` lists it, and null for every other item:
          such an item wrote no memory, so a reader names its fact by asking
          ``/memory/provenance`` for the item (its target ``{"kind": "item", "session_id",
          "request_id", "item_ref"}`` with the receipt's two ids), which shows its cited
          words; once a forget withholds any of them or denied the item, it answers 404 as
          for an item that does not exist;
        - ``added``: the memories this Add created that a read still shows (`_created`),
          a new memory an update or correction wrote included. The bench ``added`` also
          counts a memory the same Add's complete forget removed, such as the record of a
          forget request; null when the items are unknown;
        - ``forgets``: one entry per in-chat forget request the Add carried out: ``request`` (the
          user's words as extracted), ``status`` (``forgotten``, of memories or of words
          in messages alone, as its counts say, ``nothing_matched``,
          ``pending``, or ``not_done`` with a ``message`` when it did not run because its
          values could not be hidden first: say it again), ``forgotten`` (memories),
          ``withheld_spans`` (the sentences in which words are hidden, those the forgotten
          memories quote included and the request's own not, nor the fact's in the request's
          own message, `forget_chat.add_spans`),
          ``bundled``, ``earlier``, and ``part_only`` on a ``which_one`` that asked for only
          a part of what a memory says; empty when none, null when they could not be read. No
          forgotten memory's text is ever included.
        - For several requests, ``forget_status`` is ``verified`` only when each request
          finished as ``forgotten``. The Add's own status describes storage separately.
    """
    completed = all(entry.get("status") == "forgotten" for entry in forgets or ())
    counts = _object(receipt.get("outcome")) or {}
    unresolved, rejected = _count(counts.get("unresolved")), _count(counts.get("rejected"))
    partial = unresolved > 0 or rejected > 0
    reasons = None if items is None else _reasons(items)
    added = None if items is None else len({
        memory for item in items for memory in _created(item)})
    return {
        "status": "partial" if partial else "stored", "unresolved": unresolved,
        "rejected": rejected, "reasons": reasons if partial else {},
        "items": None if items is None else [_reported_item(item) for item in items],
        "added": added,
        "forgets": None if forgets is None else [dict(entry) for entry in forgets],
        **({"forget_status": _VERIFIED if completed else _INCOMPLETE}
           if forgets and len(forgets) > 1 else {}),
    }


def _unsettled_ref(item: Mapping[str, object]) -> str | None:
    """The public reference of a rejected or unresolved add-item, else None (`add_report`)."""
    return _ref(item.get("item_ref")) if item.get("category") in _UNSETTLED else None


def deleted_report(receipt: Mapping[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    """The receipt and ``agent`` object of a resend of an Add its user's deletion erased
    (`AgentStore.add_disposition`): its first result is not replayed, as nothing it stored is
    left and nothing is stored again. Every count of ``outcome`` is 0, ``status`` is
    ``deleted`` and ``items`` is empty."""
    counts = _object(receipt.get("outcome")) or {}
    return {**receipt, "outcome": dict.fromkeys(counts, 0)}, {
        "status": "deleted", "unresolved": 0, "rejected": 0, "reasons": {}, "items": [],
        "added": 0, "forgets": []}


def erased_receipt(user_id: str, session_id: str, request_id: str) -> dict[str, object]:
    """The receipt of an Add no result was ever stored for, as its user was erased."""
    return {"success": True, "status": "completed", "user_id": user_id,
            "session_id": session_id, "request_id": request_id, "outcome": {}}


def _with_body(headers: list[tuple[bytes, bytes]], document: Mapping[str, object],
               ) -> tuple[list[tuple[bytes, bytes]], bytes]:
    """``headers`` and ``document`` as the JSON body, with its content length."""
    body = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return [(name, value) for name, value in headers if name.lower() != b"content-length"] + [
        (b"content-length", str(len(body)).encode())], body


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


def _ref(value: object) -> str | None:
    """One add-item's public reference (``AddItemV1.item_ref``, checked by the bench's own
    contract); None for anything that is not a string."""
    return value if isinstance(value, str) and value else None


def add_items(document: object) -> list[dict[str, object]] | None:
    """The items of one completed add-items page.

    Args:
        document: The decoded ``/memory/add-items`` response.

    Returns:
        Each item's ``category``, ``reason_code``, ``memory_ids``, ``target_memory_ids`` and
        a rejected or unresolved item's ``item_ref`` (null for every other item,
        `_reported_item`); None when the document is not a completed page.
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
        found.append(_reported_item(item))
    return found


LOCALHOST_NAME: Final = re.compile(r"(?:[a-z0-9_-]+\.)*localhost\.?")
"""``localhost``, ``localhost.`` and any name under it (``app.localhost``): names that always
mean this computer (``integrations/core/listener.mjs`` LOCALHOST_NAME)."""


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


async def _finished[T](operation: Awaitable[T]) -> T:
    """Await ``operation`` to its end even when this task is cancelled meanwhile.

    A stop's graceful timeout cancels the requests still running. A write of the answer's
    records the gateway started is never cut, and the cancellation is absorbed: the
    answer those records settled is then sent, so the request ends as an answered one
    rather than a 500 for a decided Add. A cancel scope still in force cancels again at
    the next await.
    """
    task = asyncio.ensure_future(operation)
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None:
                current.uncancel()
    return task.result()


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


_DEFERRED: Final[Mapping[str, str]] = {
    REFUSAL_CODE: "The daily provider cap is reached. Check today's totals in Settings. "
                  "This can be done after the reset or when the cap allows it",
    "provider_unavailable": "The model provider refuses every request for now",
}
"""The message of an answer that says when what refused the request ends, by its code."""


def _deferred(code: str, seconds: int) -> dict[str, object]:
    """The answer to a request that nothing can be done for in the next ``seconds``. It may be
    sent again sooner: a cap can be raised at any time, and another model chosen."""
    return {"code": code, "status": "deferred", "message": _DEFERRED[code],
            "retry_after_seconds": min(ASK_AGAIN_SECONDS, seconds),
            "reset_after_seconds": seconds}


def _retry_after(document: Mapping[str, object]) -> tuple[bytes, bytes]:
    return b"retry-after", str(document["retry_after_seconds"]).encode()


def _without_model(raw: bytes) -> dict[str, object] | None:
    """The body of a refusal that says no model answered; None for any other."""
    try:
        document = _object(json.loads(raw))
    except (ValueError, RecursionError):
        return None
    return document if document and document.get("code") == "provider_unavailable" else None


async def _unread(send: Send, raw: bytes = b"", status: int = 503,
                  retry_after: bytes = b"5", *, error: Exception | None = None) -> None:
    """Answer an Add or a forget that ended in ``error``, or that waits, of which ``raw`` is
    the body: what it did is on record, not in here. ``maybe_done`` tells a client so, and
    ``message`` words it."""
    try:
        failed = _object(json.loads(raw)) or {}
    except ValueError:
        failed = {}
    code = str(failed.get("code") or error and storage_fault(error) or "service_unhealthy")
    await _respond(send, status, {"retryable": True, **failed, "code": code, "maybe_done": True,
                                  "message": UNREAD_DISK.get(code, UNREAD)},
                   [(b"retry-after", retry_after)])


_WITH_PORT: Final = re.compile(r"(\[[^\]]*\]|[^:]*):\d+")
"""An address as a proxy writes it when it adds the port (``[::1]:5021``)."""


def _handed_on(scope: Scope) -> bool:
    """Whether a proxy says that the request comes from another computer: ``X-Forwarded-For``
    holds an address that is neither a loopback one nor the one the connection arrived at.

    The listener takes ``client`` from that header only for a proxy that asks from 127.0.0.1.
    """
    server = cast(tuple[str, int] | None, scope.get("server"))
    for name, value in cast(list[tuple[bytes, bytes]], scope["headers"]):
        if name.lower() != b"x-forwarded-for":
            continue
        for entry in filter(None, map(str.strip, value.decode("latin-1").split(","))):
            ported = _WITH_PORT.fullmatch(entry)
            address = plain_address(ported[1] if ported else entry)
            if not is_loopback(address) and (
                    server is None or address != plain_address(server[0])):
                return True
    return False


def loopback_call(scope: Scope) -> bool:
    """Whether both ends of the request's connection are on the loopback interface, and no
    proxy says that another computer asks (`_handed_on`)."""
    server = cast(tuple[str, int] | None, scope.get("server"))
    client = cast(tuple[str, int] | None, scope.get("client"))
    return server is not None and client is not None and is_loopback(server[0]) \
        and is_loopback(client[0]) and not _handed_on(scope)


def asked_directly(scope: Scope) -> bool:
    """Whether the request's ``Host`` is the address and port its connection arrived at; for a
    connection on the loopback interface any loopback address, or ``localhost``.

    A program that proves the service asks so. A web page whose own name was pointed at this
    computer sends that name, and a proxy that keeps ``Host`` sends the name or address, and the
    port, that other computers ask it by. The caller writes ``Host``: one who names a loopback
    address through a proxy is told apart only by what the proxy adds (`_handed_on`).
    """
    server = cast(tuple[str, int] | None, scope.get("server"))
    hosts = [value for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
             if name.lower() == b"host"]
    if server is None or len(hosts) != 1:
        return False
    try:
        asked = urllib.parse.urlsplit("//" + hosts[0].decode("latin-1"))
        host, port = plain_address(asked.hostname or ""), asked.port or 80
    except ValueError:
        return False
    own = plain_address(server[0])
    return port == server[1] and (host == own or is_loopback(own) and (
        is_loopback(host) or LOCALHOST_NAME.fullmatch(host) is not None))


def _over_loopback(scope: Scope) -> bool:
    """Whether a program of this computer asks over its loopback interface: not a web page of
    another name, nor another computer through a proxy on this one."""
    return loopback_call(scope) and asked_directly(scope)


def _from_this_computer(scope: Scope) -> bool:
    """Whether the request comes from the computer the service runs on: over its loopback
    interface, or, for a service on a network address, from that very address, which no other
    computer has; and neither from a web page of another name nor through a proxy that serves
    other computers (`asked_directly`, `_handed_on`)."""
    server = cast(tuple[str, int] | None, scope.get("server"))
    client = cast(tuple[str, int] | None, scope.get("client"))
    return asked_directly(scope) and (loopback_call(scope) or (
        server is not None and client is not None
        and plain_address(server[0]) == plain_address(client[0]) and not _handed_on(scope)))


async def _json_body(receive: Receive, limit: int) -> dict[str, object] | None:
    """The JSON object of a request ({} for no body); None for a longer or any other body."""
    body, _, complete = await _read_body(receive, limit)
    return json_object(body or b"{}") if complete and len(body) <= limit else None


async def _asked(receive: Receive, send: Send, limit: int) -> dict[str, object] | None:
    """The JSON object of a request ({} for no body), or None once its refusal is answered:
    413 for a body over ``limit``, 400 for one that is no JSON object."""
    body, _, complete = await _read_body(receive, limit)
    if not complete or len(body) > limit:
        await _respond(send, 413, {"code": "payload_too_large",
                                   "message": "The request body is too large"})
        return None
    request = json_object(body or b"{}")
    if request is None:
        await _respond(send, 400, {"code": "invalid_request",
                                   "message": "The body is one JSON object"})
    return request


def _unanswered(error: Exception) -> str | None:
    """The code of a read that the store refused or the disk stopped; None for a defect."""
    return error.code if isinstance(error, QuoteMemError) else storage_fault(error)


async def _unopened(send: Send) -> None:
    """Answer 503 ``service_unhealthy`` while the store is not open."""
    await _respond(send, 503, {"code": "service_unhealthy", "message": "The store is not open"},
                   [(b"retry-after", b"5")])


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


@dataclass(frozen=True)
class _Read[T]:
    """What was read under one privacy rule: the value, the rule, and where the setting and
    the registry stood (``Privacy.version``)."""

    value: T
    view: PrivacySnapshot
    revision: tuple[int, int | None]


_KEPT_CHANGING = "Privacy data or forgets kept changing the answer"


class AnswerCut(Exception):
    """An answer whose headers are out may not leave as it was read."""


class _Delivery:
    """One answer on its way out: held whole, then projected (`privacy_projection`) under the
    privacy rule of the moment it is handed over (`AgentGateway.read_now`), so once a change
    of the setting or a forget is answered, no answer begins to leave with a value it hides,
    also not one that was built or projected before.

    A server-sent event stream is projected event by event as it goes. An answer too large to
    hold (`MAX_ADAPTED_RESPONSE`) is refused (500 ``response_too_large``) when the projection
    could change it, else streamed as it comes while that stays so. A binary route's file
    (``Disclosure.BINARY``) is sent as written. A rule that keeps changing refuses the answer
    (429 ``delivery_busy``); after the headers, a change that would alter the rest cuts it
    (`AnswerCut`).

    Args:
        gateway: Whose rule the answer is read under.
        path: The request's path.
        route: How the path may show values.
        owner: Whose values the answer may hold; its route names the user.
        send: The server's ``send``.
    """

    def __init__(self, gateway: AgentGateway, path: str, route: privacy_projection.Egress,
                 owner: Owner, send: Send) -> None:
        self.gateway, self.path, self.route = gateway, path, route
        self.owner, self.send = owner, send
        self.state: Literal[
            "holding", "events", "file", "streaming", "refused", "cut"] = "holding"
        self.start: Message = {}
        self.held: list[bytes] = []
        self.size = 0
        self.revision: tuple[int, int | None] = (0, None)

    async def message(self, message: Message) -> None:
        """The ``send`` the route answers with."""
        if self.state == "cut":
            raise AnswerCut
        if self.state == "refused":
            return
        if message["type"] == "http.response.start":
            await self._begin(message)
            return
        if message["type"] != "http.response.body" or self.state == "file":
            await self.send(message)
            return
        body = cast(bytes, message.get("body", b""))
        if self.state == "events":
            if body:
                body = (await self._after_headers(self._projected(body))).value
            await self.send({**message, "body": body})
        elif self.state == "streaming":
            await self._may_go_on()
            await self.send(message)
        else:
            self.held.append(body)
            self.size += len(body)
            if not message.get("more_body", False):
                await self._whole(message)
            elif self.size > MAX_ADAPTED_RESPONSE:
                await self._too_large()

    @property
    def user_id(self) -> str | None:
        """Whose values the answer may hold; None for every user's."""
        return privacy_projection.about(self.route, self.owner.user_id)

    def _hides(self, view: PrivacySnapshot) -> bool:
        return privacy_projection.hides_anything(self.route, view, self.owner.user_id)

    def _projected(self, raw: bytes) -> Callable[[PrivacySnapshot], bytes]:
        route = replace(self.route, events=self.state == "events")
        return lambda view: privacy_projection.project_body(
            raw, route, view, self.owner.user_id) if self._hides(view) else raw

    async def _begin(self, message: Message) -> None:
        self.start = message
        kind = dict(cast(list[tuple[bytes, bytes]], message.get("headers", []))).get(
            b"content-type", b"")
        if self.route.events or kind.startswith(b"text/event-stream"):
            self.state = "events"
        elif (self.route.disclosure is Disclosure.BINARY
              and not kind.startswith(b"application/json")):
            self.state = "file"  # As written (`privacy_projection.file_body`).
        else:
            return
        await self.send(message)

    async def _whole(self, message: Message) -> None:
        raw = b"".join(self.held)
        read = self._projected(raw)
        try:
            shown = await self.gateway.read_now(self.user_id, read, size=len(raw))
        except QuoteMemError as error:
            self.state = "refused"
            if self.path in _CHANGES:
                service_log.hidden(error)
                await _unread(self.send, error=error)
            else:
                await _refused(self.send, error)
            return
        headers = self._headers(shown.view)
        if shown.value is not raw:
            headers = [(name, value) for name, value in headers
                       if name.lower() != b"content-length"] + [
                (b"content-length", str(len(shown.value)).encode())]
        if self.path == FORGET_CONFIRM:
            note = _forget_note(self.start["status"], shown.value)
            if note is not None:
                headers.append((b"x-quotemem-forget-note", note))
                if (request := service_log.served()) is not None:
                    request.counts["incomplete"] = 1
        await self.send({**self.start, "headers": headers})
        if self.gateway.privacy.version() != shown.revision and (
                await self._after_headers(read)).value != shown.value:
            self._cut()
        await self.send({**message, "body": shown.value, "more_body": False})

    async def _too_large(self) -> None:
        """Stored text that may have to be hidden is never streamed unread."""
        try:
            hides = await self.gateway.read_now(self.user_id, self._hides)
        except QuoteMemError as error:
            self.state = "refused"
            await _refused(self.send, error)
            return
        if hides.value:
            self.state = "refused"
            await _respond(self.send, 500, {"code": "response_too_large",
                                            "message": "The answer is too large"})
            return
        self.state, self.revision = "streaming", hides.revision
        body = b"".join(self.held)
        self.held.clear()
        await self.send({**self.start, "headers": self._headers(hides.view)})
        await self._may_go_on()
        await self.send({"type": "http.response.body", "body": body, "more_body": True})

    async def _may_go_on(self) -> None:
        """Cut a streamed answer once the projection could change it."""
        if self.gateway.privacy.version() == self.revision:
            return
        hides = await self._after_headers(self._hides)
        if hides.value:
            self._cut()
        self.revision = hides.revision

    async def _after_headers[T](self, read: Callable[[PrivacySnapshot], T]) -> _Read[T]:
        try:
            return await self.gateway.read_now(self.user_id, read)
        except QuoteMemError:
            self._cut()

    def _cut(self) -> NoReturn:
        self.state = "cut"
        raise AnswerCut

    def _headers(self, view: PrivacySnapshot) -> list[tuple[bytes, bytes]]:
        """The answer's headers, which say whether the service keeps privacy data under the
        rule its body leaves under."""
        own = cast(list[tuple[bytes, bytes]], self.start.get("headers", []))
        told = self.path in _MARKED_ROUTES and cast(int, self.start["status"]) < 400
        return [*own, *(position_headers(view) if told else ())]


class _HistoryBody(BaseModel, strict=True):
    """Texts whose offsets the history check reads."""

    user_id: str = Field(min_length=1, max_length=1024)
    texts: list[str] = Field(max_length=16384)


class _ReviewBody(BaseModel, strict=True, extra="forbid"):
    """Only one held message may be confirmed."""

    user_id: str = Field(min_length=1)
    action: Literal["confirm", "drop"]
    item_ref: str


class _DropBody(BaseModel, strict=True, extra="forbid"):
    """Several held messages may be dropped together."""

    user_id: str = Field(min_length=1)
    action: Literal["drop"]
    item_refs: list[object]


class _SettingBody(BaseModel, strict=True, extra="forbid", loc_by_alias=False):
    """A setting request. The models owner reads its own value and revision."""

    name: str
    value: object
    confirm: str | None = None
    revision: object = None
    when: Literal["next_start"] | None = Field(default=None, alias="from")

    @field_validator("value")
    @classmethod
    def _value(cls, value: object, info: ValidationInfo) -> object:
        if not isinstance(value, str | None) and not (
                info.data.get("name") == MODELS and info.context):
            raise ValueError("Expected a setting value")
        return value

    @field_validator("when")
    @classmethod
    def _later(cls, when: str | None, info: ValidationInfo) -> str:
        if when is None or info.data.get("value") is not None:
            raise ValueError("Only a reset can be deferred")
        return when


class _AdminBody(BaseModel, strict=True):
    """The user named by an administrative request."""

    user_id: str = Field(min_length=1, max_length=MAX_USER_ID_CHARS)


class _RepairBody(_AdminBody):
    action: Literal["inspect", "resume"] = "inspect"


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
        settings: The owner of the settings' values; None serves none (a composition in code).
        privacy: What the privacy-data switch does (``agent.privacy.Privacy``); None is the
            switch off in a folder that holds nothing.
    """

    def __init__(
        self, credentials: HTTPCredentials, state: AgentState, *, default_user_id: str,
        default_top_k: int, store: AgentStore | None = None, spend: SpendGuard | None = None,
        self_identity: SelfIdentityRule | None = None,
        console: ConsoleApp | None = None, sources: MemorySources | None = None,
        settings: Settings | None = None, privacy: Privacy | None = None,
    ) -> None:
        self.settings = settings
        self.models: ProviderSettings | None = None
        """Shows and changes the models of ``settings``; None without providers to ask."""
        self.privacy = privacy or Privacy()
        self.sweeps: ValueSweeps | None = None
        """The sweeps of forgotten kept values (``agent.value_sweeps``); set by the service.
        Without a kept store they find nothing to sweep or hide."""
        self.console = console
        self.sources = sources
        self.utterances: Utterances | None = None
        """The messages each user's tools delivered (``agent.utterances``): an Add forwards
        only the ones not delivered before; set by the service."""
        self.photo_forgets = PhotoForgets()
        self.photos: SubjectPhotos | None = None
        """The subject photos (``agent.photos.SubjectPhotos``): settled with the memory sources
        after every forget, shredded with a deleted user; set by the service."""
        self.place_models: PlaceModels | None = None
        """The place models (``agent.place_models``): their photos, models and builds, removed
        with a deleted user; set by the service."""
        self.credentials = credentials
        self.state = state
        self.default_user_id = default_user_id
        self.main_user: str | None = None
        """The user every ``user_id`` that names no dataset means (one-user mode, ``user_of``);
        None keeps each ``user_id`` its own user (``--multi-user``)."""
        self.default_top_k = default_top_k
        self.self_identity: SelfIdentityRule | None = self_identity
        self.store = store
        self.replayed_note: tuple[tuple[str, str, str], int] | None = None
        self.spend = spend
        self.inner: ASGIApp | None = None
        self.address_nonce: str | None = None
        self.launch_nonce: str | None = None
        self.stop_for_update: Callable[[], None] | None = None
        self._requests = 0
        self._received = 0
        self._console_active_until = 0.0
        self._updating = False
        self.cloud: CloudService | None = None
        self.disk: DiskState | None = None
        """Whether the disk refuses what is new (``agent.disk_state``); set by the service."""
        self.imports: HistoryImports | None = None
        """The past-history import (``agent.history_import``); set by the service."""
        self.removal: PrivacyRemoval | None = None
        """The removal of kept privacy data (``agent.privacy_removal``); set by the service."""
        self._arrivals = _Arrivals()

    def _read_once[T](self, user_id: str | None, read: Callable[[PrivacySnapshot], T],
                      ) -> _Read[T] | None:
        """``read`` under the privacy rule as it stands now; None when, looked at again after
        it, the setting, the registry or the values withheld for ``user_id`` (None: for any
        user) are no longer the ones it read under."""
        def rule() -> tuple[SecretMatcher | None, tuple[int, int | None]]:
            return self.privacy.withheld(user_id), self.privacy.version()

        before, view = rule(), self.privacy.now().leaving()
        value = read(view)
        return _Read(value, view, before[1]) if rule() == before else None

    def read_settled[T](self, user_id: str, read: Callable[[PrivacySnapshot], T],
                        current: Callable[[T], bool] = lambda _: True) -> T:
        """``read`` of a user's stored text, masked inside the store's read, under one privacy
        rule: made again while the rule changes or what was read is not ``current``.

        Raises:
            QuoteMemError: ``delivery_busy`` after `_READ_ATTEMPTS` reads.
        """
        for _ in range(_READ_ATTEMPTS):
            found = self._read_once(user_id, read)
            if found is not None and current(found.value):
                return found.value
        raise QuoteMemError("delivery_busy", _KEPT_CHANGING)

    async def read_now[T](self, user_id: str | None, read: Callable[[PrivacySnapshot], T], *,
                          size: int | None = None) -> _Read[T]:
        """``read`` for an answer that leaves now, under the privacy rule of this moment: once
        this returns, a caller that hands the value over before it waits for anything sends
        nothing a finished change of the rule hides. It runs off the event loop, except for an
        answer of a ``size`` that may be read there (``privacy.on_event_loop``).

        Raises:
            QuoteMemError: ``delivery_busy`` after `_READ_ATTEMPTS` reads.
        """
        for _ in range(_READ_ATTEMPTS):
            here = size is not None and on_event_loop(self.privacy.now().leaving(), size)
            found = self._read_once(user_id, read) if here else (
                await asyncio.to_thread(self._read_once, user_id, read))
            if found is not None and found.revision == self.privacy.version():
                return found
        raise QuoteMemError("delivery_busy", _KEPT_CHANGING)

    async def deliver(self, scope: Scope, send: Send, answer: Callable[[Send], Awaitable[None]],
                      ) -> None:
        """Run ``answer`` with a ``send`` that projects what it answers (`_Delivery`). An
        answer cut after its headers (`AnswerCut`) ends here: the server closes the connection
        of an unfinished answer, and the client asks again. The console's own reads through
        the gateway (``CONSOLE_SCOPE``) are projected once, as the console's answer, and the
        console's files are sent as they come."""
        path = cast(str, scope["path"])
        route, owner = privacy_projection.egress(path), privacy_projection.owner(scope)
        if scope.get(CONSOLE_SCOPE) or route.disclosure is Disclosure.STATIC:
            await answer(send)
            return
        try:
            await answer(_Delivery(self, path, route, owner, send).message)
        except AnswerCut as error:
            service_log.hidden(error, unnamed=False)

    def locked(self) -> str | None:
        """Why no switch can be changed now, in words; None while they can."""
        try:
            if self.settings is not None:
                self.settings.refuse_locked()
        except QuoteMemError as error:
            return in_words(error)
        return None

    async def change_setting(self, request: object) -> tuple[int, dict[str, object]]:
        """Turn a switch: ``{"name", "value", "confirm"}``, where ``value`` null drops the
        choice, so that what the start said counts again, and ``confirm`` repeats a value that
        needs a question first (``core.settings.Settings.change``). The value of ``models`` is an
        object of the parts that change, with the ``revision`` it was read at
        (``agent.provider_settings.ProviderSettings.change``). ``"from": "next_start"`` with a
        null value leaves this run as it is (``core.settings.Settings.forget``).

        Returns:
            200 with the setting as the status reports it and the new ``revision``, and
            ``"follow_up": "failed"`` when the change holds but something after it failed
            (``core.settings.Changed.answer``); else the refusal's status and its ``code``
            (`SETTING_REFUSALS`), 503 on a disk fault or 500 ``settings_not_saved`` on another
            write failure. A change of the models and ``settings_changed`` say
            what the ``models`` are now, and another refusal of them which part it is ``about``.
        """
        settings = self.settings
        try:
            body = _SettingBody.model_validate(request, context=self.models is not None)
        except ValidationError as error:
            service_log.hidden(error, status=400, unnamed=False)
            body = None
        if settings is None or body is None:
            return 400, {"code": "invalid_request", "message":
                         'The body is {"name": "...", "value": "..." or null, "confirm": "..."}'}
        name, value = body.name, body.value
        models = self.models if name == MODELS else None
        try:
            if body.when:
                changed = await asyncio.to_thread(settings.forget, name)
            elif models is not None:
                changed = await asyncio.to_thread(models.change, value, body.revision)
            else:
                changed = await asyncio.to_thread(settings.change, name, cast(str | None, value),
                                                  body.confirm)
        except QuoteMemError as error:
            service_log.hidden(error)
            if fault := storage_fault(error):
                return 503, {"code": fault, "message": in_words(error)}
            answer: dict[str, object] = {"code": error.code, "message": in_words(error)}
            if models is not None and (about := getattr(error, "about", None)):
                answer["about"] = about
            if models is not None and error.code == "settings_changed":
                answer["models"] = models.view()
            return SETTING_REFUSALS.get(error.code, 500), answer
        now = changed.now[name]
        service_log.setting_changed(name, now.value, now.source)
        return 200, {**changed.answer(), **({"models": models.view()} if models else {})}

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
        except Exception as error:
            if _unanswered(error) is None:
                raise
            return frozenset()

    def store_details(self) -> dict[str, object]:
        """What the status adds to its ``store`` once that is open: what the store says of
        itself, or in ``unavailable`` the code why it cannot, and in ``disk`` the fault for
        which nothing new is saved. It reads and is called off the event loop."""
        store = self.store
        if store is None or self.inner is None or not store.open:
            return {}
        try:
            details = store.details()
        except Exception as error:
            if (code := _unanswered(error)) is None:
                raise
            return {"unavailable": code}
        fault = None if self.disk is None else self.disk.fault()
        return details if fault is None else {**details, "disk": fault}

    async def _settle_adds(self) -> None:
        self.state.adds_settled(await self._completed(self.state.background_adds()))
        self.state.adds_settled(self.state.followups_refused())

    async def status_document(self) -> dict[str, object]:
        """The ``/agent/status`` document (the console's ``overview`` starts from it)."""
        await self._settle_adds()
        document = self.state.snapshot()
        document["managed"] = self.launch_nonce is not None
        # The main user (one-user mode), else the user of requests that name none.
        if self.settings is not None:
            document["settings"] = self.settings.now().report()
        document["default_user_id"] = self.default_user_id
        document["multi_user"] = self.main_user is None
        # Background completions running, on their own and never within in_flight.
        cast(dict[str, object], document["adds"])["completing"] = self.state.followups_running()
        cast(dict[str, object], document["adds"])["overtaken"] = self.state.followups_overtaken()
        if (early_check := self.state.early_check()) is not None:
            document["early_check"] = early_check
        if self.spend is not None:
            document["spend"] = self.spend.snapshot()
        details = await asyncio.to_thread(self.store_details)
        document["store"] = {**cast(dict[str, object], document["store"]), **details}
        cast(dict[str, object], document["adds"])["waiting"] = sum(
            cast(int, entry["saves"])
            for entry in cast(list[dict[str, object]], details.get("waiting", [])))
        if self.cloud is not None:
            document["cloud"] = await asyncio.to_thread(self.cloud.summary)
        return document

    async def _change_setting(self, scope: Scope, receive: Receive, send: Send,
                              method: str) -> None:
        """``POST /agent/settings`` (service token, this computer only): `change_setting`."""
        if not _from_this_computer(scope):
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
            return
        if method != "POST":
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
            return
        if not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
            return
        await _respond(send, *await self.change_setting(
            await _json_body(receive, MAX_ADMIN_BODY)))

    def erase_user(self, user_id: str, port: int | None, *,
                   left: bool = False) -> dict[str, object]:
        """Erase one user from the store and from the service's own files.

        Args:
            user_id: The user.
            port: The port that programs on this computer reach the service at, whose saved
                forgets of the user go too; None when they do not.
            left: As for ``AgentStore.delete_user``, whose answer is empty then.

        Raises:
            QuoteMemError: As ``AgentStore.delete_user``.
        """
        from quotemem.agent.users import remove_plugin_forgets

        store, kept = self.store, self.privacy.kept
        assert store is not None
        registry = None if kept is None else kept.registry()
        removed: dict[str, int] = {}

        def side_files() -> None:
            # Inside the store's deletion: a cloud copy waits until these are gone.
            if port is not None:
                remove_plugin_forgets(user_id, port)
            if registry is not None:
                registry.delete_user(user_id)
            if self.sweeps is not None:
                self.sweeps.forget_user(user_id)
            if self.photos is not None:
                # Never best effort: a photo of a deleted user must not stay.
                removed.update(self.photos.delete_user(user_id))
            if self.place_models is not None:
                # Never best effort either: the user's place photos and models.
                models = self.place_models.delete_user(user_id)["models"]
                if self.photos is not None:
                    removed["place_models_removed"] = models
            if self.imports is not None:
                # Never best effort: a job left would send the user's history again.
                self.imports.drop_user(user_id)
            if self.tracker is not None:
                self.tracker.drop_user(user_id)
            if self.cloud is not None:
                self.cloud.drop_user(user_id)
            if self.utterances is not None:
                try:
                    self.utterances.drop_user(user_id)
                except Exception as error:  # noqa: BLE001 - a convenience file
                    service_log.fault(Place.DELIVERED_MESSAGES, error)
            if self.sources is not None:
                try:
                    self.sources.drop_user(user_id)
                except Exception as error:  # noqa: BLE001 - sources are best effort
                    service_log.fault(Place.MEMORY_SOURCES, error)

        result = store.delete_user(user_id, then=side_files, left=left)
        if not result:
            return result
        self.state.adds_dropped(user_id)
        return {**result, **removed}

    def finish_deletions(self, port: int | None, stopped: threading.Event) -> None:
        """Go on with every deletion of a user that a crash, a stop or a failing disk broke off,
        once the store takes work and then every `DELETION_RETRY_SECONDS`, until ``stopped`` is
        set."""
        store = self.store
        while store is not None and not stopped.is_set():
            wait = DELETION_RETRY_SECONDS
            for user_id in store.left_deletions():
                try:
                    if self.erase_user(user_id, port, left=True):
                        service_log.work(Place.USER_DELETION, done=1)
                except StoreClosed:
                    wait = 1.0  # The runtime is not active yet, or it stops.
                except Exception as error:  # noqa: BLE001 - the next round tries again
                    service_log.not_done(Place.USER_DELETION, error)
            stopped.wait(wait)

    async def _admin(self, scope: Scope, path: str, receive: Receive, send: Send,
                     record: RequestLog,
                     ) -> None:
        store = self.store
        if store is None or self.inner is None or not store.open:
            await _respond(send, 503, {"code": "service_unhealthy",
                                       "message": "The store is not open"},
                           [(b"retry-after", b"5")])
            return
        fields = await _json_body(receive, MAX_ADMIN_BODY) or {}
        try:
            admin = (_AdminBody if path == "/agent/admin/delete-user" else
                     _RepairBody).model_validate(fields)
        except ValidationError as error:
            service_log.hidden(error, status=400, unnamed=False)
            message = ("action is inspect or resume" if error.errors()[0]["loc"] == ("action",)
                       else f"A JSON body with user_id is required: 1 to {MAX_USER_ID_CHARS} "
                            "characters")
            await _respond(send, 400, {"code": "invalid_request", "message": message})
            return
        user_id = record.user_id = admin.user_id
        try:
            if isinstance(admin, _RepairBody):
                result = await asyncio.to_thread(store.repair, user_id, admin.action)
            else:
                if fields.get("confirm") != user_id:
                    await _respond(send, 400, {
                        "code": "confirmation_required",
                        "message": "Repeat the user id in confirm to erase that user",
                    })
                    return
                server = cast(tuple[str, int] | None, scope.get("server"))
                result = await asyncio.to_thread(
                    self.erase_user, user_id,
                    server[1] if server is not None and is_loopback(server[0]) else None)
                if self.photos is not None:
                    result = {**result, **await self.photo_notice()}
        except Exception as error:
            if is_passing(error):
                await _refused(send, error)
            elif not isinstance(error, QuoteMemError):
                raise
            else:
                service_log.hidden(error)
                status = 409 if error.code == "operation_conflict" else (
                    503 if error.code == "service_unhealthy" else 400 if error.code in {
                        "invalid_request", "scope_denied"} else 500)
                await _respond(send, status, {"code": error.code, "message": in_words(error)})
            self._forget_graphs()
            await self._settle(user_id)
            return
        await _respond(send, 200, result)
        # After the answer: a repair may have finished a forget that took recorded memories.
        self._forget_graphs()
        await self._settle(user_id)

    async def _history(self, scope: Scope, receive: Receive, send: Send,
                       record: RequestLog) -> None:
        """Answer a local plugin with offsets only. No Add, search, provider or transcript."""
        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_NORMALIZED_BODY)
        try:
            request = _HistoryBody.model_validate(request_json(body) if complete else None)
            request.user_id.encode()
            for text in request.texts:
                text.encode()
        except (ValueError, RecursionError) as error:
            service_log.hidden(error, status=422, unnamed=False)
            await _refuse(send, "invalid_request")
            return
        record.user_id = request.user_id
        try:
            answer = await asyncio.to_thread(store.history_ranges, request.user_id, request.texts)
        except Exception as error:
            await _refused(send, error)
            return
        await _respond(send, 200, {"ranges": answer.ranges, "generation": answer.generation,
                                   "complete": answer.complete})

    async def _review(self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
                      ) -> None:
        """Confirm a held Add through normal reception, or drop it without publishing it."""
        from quotemem.store.add_review import confirmation

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            fields = (_object(request_json(body))
                      if complete and len(body) <= MAX_LIST_BODY else None)
            request = (_DropBody if fields and "item_refs" in fields else
                       _ReviewBody).model_validate(fields)
        except (ValueError, RecursionError) as error:
            service_log.hidden(error, status=422, unnamed=False)
            await _refuse(send, "invalid_request")
            return
        user = record.user_id = request.user_id
        try:
            if isinstance(request, _DropBody):
                dropped = await asyncio.to_thread(store.drop_held, user, request.item_refs)
                await _respond(send, 200, {"status": "dropped", "dropped": dropped,
                                           "unavailable": len(request.item_refs) - dropped})
                return
            ref = request.item_ref
            kept = await asyncio.to_thread(
                store.held_add, user, ref, drop=request.action == "drop")
        except Exception as error:
            await _refused(send, error)
            return
        if kept is None:
            await _respond(send, 200, {"status": "dropped"})
            return
        quote, offered = kept
        session_id, request_id = confirmation(ref)
        # Only the original source is reasserted. Never submit the extracted statement,
        # the surrounding message or any words from the tombstone.
        data = json.dumps({"user_id": user, "session_id": session_id,
                           "request_id": request_id, "messages": [
            {"role": "user", "content": quote, "timestamp": offered}]}).encode()
        headers = [(key, value) for key, value in scope["headers"]
                   if key.lower() != b"content-length"]
        headers.append((b"content-length", str(len(data)).encode()))
        pending: list[Message] = [{"type": "http.request", "body": data, "more_body": False}]

        async def replay() -> Message:
            return pending.pop() if pending else await receive()

        await self._dispatch({**scope, "path": "/memory/add", "raw_path": b"/memory/add",
                              "headers": headers}, replay, send, record)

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
            record.user_id = request.user_id
            await self._resolve_pending(scope, request.user_id)
            encoded = await asyncio.to_thread(store.list_memories, request)
            encoded = await self._listed_sources(request.user_id, encoded)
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

        The user's view mark (forget counters and hold epoch, ``AgentStore.view_mark``) and
        the settings' revision are read first, then the graph is built on a worker thread: the body
        may be megabytes. It is delivered only when, read again after the build, they are the
        ones it was built under: a forget committed, accepted, released or expired, or a change
        of the privacy-data setting, while it was built makes it build again (`_GRAPH_ATTEMPTS`
        builds at most, then 429 ``delivery_busy``). Its mark names the setting it was built
        under (``mark_digest``, as `_view_mark`), so a graph a browser kept is dropped when the
        setting changes. The values it shows are hidden at its delivery (`privacy_projection`).
        The graph carries no ``source``, so it neither resolves pending Adds nor settles source
        rows (those serve the source tool; forgotten memories leave the graph through the
        store's read).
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
            record.user_id = request.user_id

            def build() -> bytes:
                user_id = request.user_id
                for _ in range(_GRAPH_ATTEMPTS):
                    rules, state = self.privacy.now(), store.view_mark(user_id)
                    mark = mark_digest(state, hidden=rules.leaving().pii)
                    encoded = store.memory_graph(request, mark)
                    if (self.privacy.now().revision, store.view_mark(user_id)) == (
                            rules.revision, state):
                        return encoded
                raise QuoteMemError("delivery_busy", "Forgets kept changing the graph")

            encoded = await asyncio.to_thread(build)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, encoded)

    def _view_mark(self, store: AgentStore, user_id: str) -> str | None:
        """The digest of the user's view mark (``AgentStore.view_mark``, as
        ``api.memory_graph.mark_digest`` writes it) under the privacy-data setting now: a read
        under the setting off has a mark of its own, so a graph, page or transcript a browser
        kept under the other setting is dropped when the setting changes, as after a forget."""
        from quotemem.api.memory_graph import mark_digest

        hidden = self.privacy.now().leaving().pii
        return mark_digest(store.view_mark(user_id), hidden=hidden)

    async def _graph_mark(self, scope: Scope, receive: Receive, send: Send,
                          record: RequestLog) -> None:
        """``POST /memory/graph/mark``: the digest of a user's view mark, which every forget
        of the user accepted, released, expired or committed, every erasure and every change
        of the privacy-data setting changes (``api.memory_graph``, `_view_mark`), and whether
        an accepted forget or the user's deletion is still running: a view that read
        meanwhile reads again when it has ended."""
        from quotemem.api.memory_graph import MemoryGraphMarkV1, parse_graph_mark_request

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Memory graph mark request is invalid")
            request = parse_graph_mark_request(body)
            record.user_id = request.user_id

            def read() -> MemoryGraphMarkV1:
                # Read first: the mark read after it already names the forget it found running.
                pending = store.withholding(request.user_id) or store.deleting(request.user_id)
                return MemoryGraphMarkV1(mark=self._view_mark(store, request.user_id),
                                         pending_forget=pending)

            answer = await asyncio.to_thread(read)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, answer.model_dump_json().encode("utf-8"))

    async def _system(self, scope: Scope, receive: Receive, send: Send,
                      record: RequestLog) -> None:
        """``POST /memory/system/tables``, ``/rows`` and ``/stats``: a user's system data
        (``api.memory_system``), read from the store at one pin like the graph.

        The answer is built on a worker thread. Rows are masked inside the read, before any
        is selected, by the stored-text rule of the answers' projection
        (``privacy_projection``: with the privacy-data setting off, email addresses and phone
        numbers too; a word a store derives, a subject's name or a speaker's label, that shows
        a hidden value in any case is masked whole, `PrivacySnapshot.word_mask`), under one
        privacy rule (`read_settled`). The answer carries no ``source``.
        """
        from quotemem.api.memory_system import (
            SystemRowsRequestV1,
            SystemStatsRequestV1,
            SystemTablesRequestV1,
            parse_request,
        )

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        path = cast(str, scope["path"])
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "System data request is invalid")
            model = (SystemTablesRequestV1 if path.endswith("/tables") else SystemRowsRequestV1
                     if path.endswith("/rows") else SystemStatsRequestV1)
            request = parse_request(model, body)
            record.user_id = request.user_id

            def read(view: PrivacySnapshot) -> bytes:
                # Rows and statistics are masked before any row is selected
                # (``memory_system.masked``), so a search, filter, total or statistic never
                # answers for a hidden value; the delivery's projection then changes nothing
                # more (a marker is never read as a value). The tables answer holds no text.
                if not isinstance(request, SystemRowsRequestV1 | SystemStatsRequestV1):
                    return store.system_tables(request, self._view_mark(store, request.user_id))
                masks = view.masks(Disclosure.STORED, request.user_id)
                mask = None if masks is None else masks[0]
                words = view.word_mask(Disclosure.STORED, request.user_id)
                mark = self._view_mark(store, request.user_id)
                if isinstance(request, SystemRowsRequestV1):
                    return store.system_rows(request, mark, mask, words)
                return store.system_stats(request, mask, words)

            encoded = await asyncio.to_thread(self.read_settled, request.user_id, read)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, encoded)

    async def _source(self, scope: Scope, receive: Receive, send: Send,
                      record: RequestLog) -> None:
        """``POST /memory/sessions`` and ``POST /memory/messages``: a user's conversations
        and one conversation's messages (``api.memory_source``).

        The whole answer is made inside the store's pinned read (``memory_source.project``),
        masked there by the stored-text rule of the answers' projection
        (``privacy_projection``, as System data: what a forget not settled withholds, and
        with the privacy-data setting off every kept value, email address and phone number;
        a speaker's label by `PrivacySnapshot.word_mask`), before a filter reads it or a
        preview is cut, with the tool that saved each listed memory and the one each
        conversation was imported from (`_tools_of`). It is delivered only when, read again
        after it was made, the privacy rule (`read_settled`), the user's view mark and the
        reviews of their messages are the ones it was made under and no part it read has
        expired (``AgentStore.source_current``); otherwise it is read again, and refused
        ``delivery_busy`` after `_READ_ATTEMPTS` reads. Its mark names the setting, as
        `_view_mark`'s does. The delivery's projection then changes nothing more (a marker is
        never read as a value).
        """
        from quotemem.api.memory_source import (
            HeldRequest,
            parse_held_request,
            parse_messages_request,
            parse_sessions_request,
        )

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        sessions = cast(str, scope["path"]) == SESSIONS_ROUTE
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Conversation request is invalid")
            request = (parse_sessions_request(body) if sessions else
                       parse_held_request(body) if scope["path"] == HELD_ROUTE else
                       parse_messages_request(body))
            user_id = record.user_id = request.user_id
            if sessions or isinstance(request, HeldRequest):
                await self._resolve_pending(scope, user_id)
            answer = await asyncio.to_thread(self._source_answer, store, request)
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, answer.body)
        if sessions:
            # After the answer, as for the memory list: the rows of forgotten memories go.
            await self._settle(record.user_id)

    async def _neighbourhood(self, scope: Scope, receive: Receive, send: Send,
                             record: RequestLog) -> None:
        """``POST /memory/neighbourhood``: one memory's subjects, the memories quoting the same
        message, sharing a subject or linked to it, and its conversation
        (``api.memory_neighbourhood``). It is read, masked and delivered as a conversation page
        (`_source`, `_source_answer`), so it shows only what the original-text view and the
        memory list show. A body it does not accept is answered 400 ``invalid_request``, and
        an id naming no listed memory of the user 404 ``memory_not_found``."""
        from quotemem.api.memory_neighbourhood import NOT_FOUND, parse_neighbourhood_request

        store = self._open_store()
        if store is None:
            await _unopened(send)
            return
        body, _, complete = await _read_body(receive, MAX_LIST_BODY)
        try:
            if not complete:
                raise QuoteMemError("invalid_request", "Memory neighbourhood request is invalid")
            request = parse_neighbourhood_request(body)
        except QuoteMemError as error:
            await _respond(send, 400, {"code": error.code, "retryable": False,
                                       "message": "Memory neighbourhood request is invalid"})
            return
        record.user_id = request.user_id
        try:
            answer = await asyncio.to_thread(self._source_answer, store, request)
        except QuoteMemError as error:
            if error.code != NOT_FOUND:
                await _refused(send, error)
                return
            await _respond(send, 404, {"code": NOT_FOUND, "retryable": False,
                                       "detail": NOT_FOUND, "message": NOT_A_MEMORY})
            return
        except Exception as error:
            await _refused(send, error)
            return
        await _answer(send, answer.body)

    def _source_answer(
        self, store: AgentStore, request: HeldRequest | MemorySessionsRequestV1 |
        MemoryMessagesRequestV1 | MemoryNeighbourhoodRequestV1,
        origin: tuple[str, str] | None = None,
    ) -> SourceAnswer:
        """Use the same pinned origin and delivery checks for Add, the held list and a
        memory's neighbourhood."""
        from quotemem.api.memory_neighbourhood import MemoryNeighbourhoodRequestV1
        from quotemem.api.memory_source import HeldRequest, MemorySessionsRequestV1

        user_id = request.user_id

        def read(view: PrivacySnapshot) -> SourceAnswer:
            names = self.tool_names(user_id)
            masks = view.masks(Disclosure.STORED, user_id)
            mask = None if masks is None else masks[0]
            if isinstance(request, HeldRequest):
                answer = store.held_items(request, mask, origin, names=names)
            elif isinstance(request, MemorySessionsRequestV1):
                answer = store.source_sessions(request, mask, self._tools_of(user_id, names),
                                               hidden=view.pii)
            elif isinstance(request, MemoryNeighbourhoodRequestV1):
                # A subject's name also goes when it shows a value its statements' mask found
                # (as the memory list drops it), so both masks share what they find.
                pair = view.read_masks(Disclosure.STORED, user_id)
                answer = store.source_neighbourhood(
                    request, None if pair is None else pair[0],
                    words=None if pair is None else pair[1], hidden=view.pii)
            else:
                answer = store.source_messages(
                    request, mask, words=view.word_mask(Disclosure.STORED, user_id),
                    hidden=view.pii)
            return answer

        return self.read_settled(user_id, read,
                                 lambda answer: store.source_current(user_id, answer))

    def _tools_of(self, user_id: str, names: NameCheck) -> ToolsOf:
        """The tool that saved each of some of the user's memories, by the memory sources, and
        the one that each of some Adds was imported from, by the import's notes, as it is shown
        (`shown_tool` under ``names``), read inside the store's read. A failure is logged and
        names no tool (both are best effort)."""
        sources, imports = self.sources, self.imports

        def read(memory_ids: Sequence[str], adds: Sequence[tuple[str, str]],
                 ) -> Mapping[str | tuple[str, str], str]:
            tools: dict[str | tuple[str, str], str] = {}
            try:
                if sources is not None and memory_ids:
                    tools.update({memory: source.shown(names).client for memory, source in
                                  sources.lookup(user_id, memory_ids).items()})
            except Exception as error:  # noqa: BLE001 - the sources are best effort
                service_log.fault(Place.MEMORY_SOURCES, error)
            try:
                if imports is not None:
                    tools.update({add: shown_tool(client, None, names)[0] for add, client in
                                  imports.tools_for(user_id, adds).items()})
            except Exception as error:  # noqa: BLE001 - and so are the notes
                service_log.fault(Place.IMPORT, error)
            return tools

        return read

    async def _defer(self, spend: SpendGuard, request: tuple[str, str, str] | None,
                     send: Send) -> None:
        """Answer an Add 429 ``spend_cap_reached`` while the day's cap is reached."""
        if spend.deferred(request):
            self.state.add_refused("deferred")
        document = _deferred(REFUSAL_CODE, spend.retry_after_seconds())
        await _respond(send, 429, document, [_retry_after(document)])

    def _refused_until(self) -> dict[str, object] | None:
        """What a request that no model answered says of the end of that, when it is known and
        too far off to wait for; None while another try may soon pass."""
        if self.spend is not None and self.spend.exhausted():
            return _deferred(REFUSAL_CODE, self.spend.retry_after_seconds())
        seconds = self.state.health.refused_seconds()
        return _deferred("provider_unavailable", seconds) if (
            seconds > ASK_AGAIN_SECONDS) else None

    async def _refuse_add(self, body: bytes, send: Send) -> bool:
        """Answer an Add the gateway defers or refuses; False forwards it.

        While the spend cap is reached, an Add whose result is already
        stored, or that this gateway acknowledged 202 and still counts in the background,
        is forwarded: the application answers its exact resend from the stored result,
        or 202 while it completes, without starting a new extraction (and refuses a
        changed body as before). Only a new Add is deferred.
        """
        if self.spend is not None and self.spend.exhausted():
            request = add_request(body)
            if request is None or not (self.state.in_background(request)
                                       or request in await self._completed([request])):
                await self._defer(self.spend, request, send)
                return True
        if self.store is not None and self.store.deleting_any():
            try:
                user_id = cast(dict[str, object], request_json(body)).get("user_id")
            except (ValueError, AttributeError):
                user_id = None
            if isinstance(user_id, str) and self.store.deleting(user_id):
                self.state.add_refused("deleting")
                await _respond(send, 409, {
                    "code": "user_deleting", "message": "This user's memory is being erased",
                })
                return True
        return False

    async def _first_rules(self, body: bytes, rules: Rules) -> Rules:
        """``rules``, or for an Add the store holds those it first arrived under
        (`Rules.again`). An Add of a user the store cannot read now it refuses itself."""
        store = self.store
        try:
            fields = _object(request_json(body))
        except (ValueError, RecursionError):
            return rules
        request = None if fields is None else fields.get("request_id")
        if store is None or fields is None or not isinstance(request, str) or not request:
            return rules
        session = fields.get("session_id") or DEFAULT_SESSION_ID
        if not isinstance(session, str):
            return rules
        try:
            return await asyncio.to_thread(
                rules.again, store, _user_of(body, self.default_user_id), session, request)
        except QuoteMemError as error:
            service_log.hidden(error)
            return rules

    def _in_held_words(self, body: bytes, received: Sequence[tuple[str, str]],
                       as_sent: Callable[[], bytes], after_write: int | None) -> bytes:
        """A normalized Add in the words the store knows it by, when they differ from its own
        only in the values taken out. The store then answers the Add it knows and stores
        nothing. Any other Add as it is; the store is asked only about one that a value was
        taken out of, here or by its sender (`has_mark`).

        It took the Add ``as_sent``, word for word, while the folder kept: the values are
        removed since, and only the digest of the Add still tells (``agent.privacy_removal``).
        Or it holds the Add with values that are missing now: an earlier release recognized
        fewer of them, or its sender takes them out since the switch was turned off."""
        fields = _object(request_json(body))
        ids = add_request(body)
        if self.store is None or fields is None or ids is None:
            return body
        messages = cast(list[dict[str, Any]], fields["messages"])
        texts = [text for _, text in received]
        if not any(isinstance(said, str) and has_mark(said) for message in messages
                   for said in (message.get("speaker"), message.get("content"))):
            return body
        try:
            sent = as_sent()
            if self.store.holds(parse_add_body(sent, after_write=after_write)):
                return sent
            known = self.store.arrived(*ids)
        except QuoteMemError as error:
            service_log.hidden(error)
            return body
        if known is None or [*map(fixed_form, known.texts)] != [*map(fixed_form, texts)]:
            return body
        for message, text in zip(messages, known.texts, strict=True):
            message["content"] = text
        return json.dumps(fields).encode("ascii")

    async def _admitted(self, utterances: Utterances, scope: Scope, body: bytes,
                        received: Sequence[tuple[str, str]], rules: Rules,
                        as_sent: Callable[[], bytes]) -> tuple[bytes, Admission | None]:
        """One authenticated, normalized Add as the store knows it (`_in_held_words`) and its
        messages not delivered before (`Utterances.admit`), told by the words and the names it
        was ``received`` with; None forwards it unchanged, also when the file fails."""
        # Whether two deliveries are one tool's is told by the name its header gives.
        said = caller(scope)
        client = said.tool if said.named else UNKNOWN_CLIENT
        headers = cast(list[tuple[bytes, bytes]], scope["headers"])

        def admit() -> tuple[bytes, Admission | None]:
            if not received:
                return body, None  # No Add: the store answers it.
            said = self._in_held_words(body, received, as_sent, scope.get(AFTER_WRITE_SCOPE))
            return said, utterances.admit(
                said, client=client, turns=turns_header(headers, len(received)),
                forms=[(fixed_form(name), fixed_form(text)) for name, text in received],
                by_form=rules.one_form)

        pending = asyncio.create_task(asyncio.to_thread(admit))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            # The thread can reserve rows after the request stops. Nothing was forwarded.
            try:
                _, abandoned = await _finished(pending)
                if abandoned is not None:
                    await _finished(asyncio.to_thread(utterances.settle, abandoned, None))
            except Exception as error:  # noqa: BLE001 - preserve the cancellation
                service_log.fault(Place.DELIVERED_MESSAGES, error)
            raise
        except Exception as error:  # noqa: BLE001 - a broken ledger forwards the Add whole
            if isinstance(error, QuoteMemError) and error.code == "delivery_busy":
                raise
            service_log.fault(Place.DELIVERED_MESSAGES, error)
            return body, None

    async def _already_saved(self, send: Send, body: bytes, admission: Admission,
                             record: RequestLog) -> None:
        """Answer an Add whose every message was delivered before, without the store: 200,
        the request's ids, zero counts, and ``agent.already_saved``."""
        ids = add_request(body)
        user_id, session_id, request_id = ids if ids is not None else ("", "", "")
        record.already_saved = admission.left_out
        record.outcome = "stored"
        await _respond(send, 200, {
            "success": True, "request_id": request_id, "user_id": user_id,
            "session_id": session_id, "outcome": AddOutcomeV1().model_dump(),
            "agent": {"status": "stored", "unresolved": 0, "rejected": 0, "reasons": {},
                      "items": [], "added": 0, "forgets": [],
                      "already_saved": admission.left_out},
        })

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
        # Only a client on this computer checks a listener. No one elsewhere gets a proof to
        # test guesses of the token against.
        if server is None or not _from_this_computer(scope):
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

    def _busy(self) -> bool:
        """Read work that a request can leave behind after its answer."""
        if self.removal is not None:
            removal = self.removal.status()
            # A failed removal retries on the service thread.
            if removal["blocked"] or removal["state"] in ("looking", "removing", "failed"):
                return True
        if self.console is not None:
            build = self.console.builds.status()
            if build and build["state"] == "running":
                return True
        return (self.imports is not None and self.imports.busy()
                or self.sweeps is not None and self.sweeps.busy()
                or self.place_models is not None and self.place_models.busy()
                or self.store is None or not self.store.open or self.store.pending_work())

    async def _reserve_update(self, receive: Receive) -> bool | None:
        """Close admission only for the sole request. None means the updater left."""
        store = self.store
        if self._requests != 1 or self.state.phase != "serving" or store is None:
            return False
        if monotonic() <= self._console_active_until:
            return False
        received = self._received
        # After the complete request body the next ASGI event is a disconnect.
        closed = asyncio.ensure_future(receive())
        try:
            await self._settle_adds()
            busy = await asyncio.to_thread(self._busy)
        finally:
            closed.cancel()
            await asyncio.gather(closed, return_exceptions=True)
        if not closed.cancelled():
            return None
        if busy:
            return False
        # No yield between checking arrivals and closing admission on this event loop.
        if (received != self._received or self.state.phase != "serving"
                or self.state.adds_in_flight or self.state.background_adds()
                or self.state.followups_running()):
            return False
        if self.cloud is not None:
            if not self.cloud.halt_if_idle(store.pause_if_idle):
                return False
        elif not store.pause_if_idle():
            return False
        self._updating = True
        self.state.enter(STOPPING)
        return True

    async def _update(self, scope: Scope, receive: Receive, send: Send) -> None:
        """The launcher may stop its own service between jobs."""
        stop = self.stop_for_update
        if not _over_loopback(scope):
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
        elif scope["method"] != "POST":
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
        elif not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
        elif (request := await _asked(receive, send, MAX_ADMIN_BODY)) is not None:
            if not self.launch_nonce or stop is None or request != {"nonce": self.launch_nonce}:
                await _respond(send, 409, {"code": "operation_conflict",
                                           "message": "This is a different service"})
                return
            idle = await self._reserve_update(receive)
            if idle is None:
                return
            try:
                await _respond(send, 200, {"idle": idle})
            finally:
                if idle:
                    stop()

    async def _cloud(self, scope: Scope, receive: Receive, send: Send, action: str,
                     method: str) -> None:
        """``/agent/cloud/<action>``: one cloud copy action (``quotemem.cloud.routes``)."""
        from quotemem.cloud.routes import ACTIONS, MAX_BODY, answer
        cloud = self.cloud
        if cloud is None or not _over_loopback(scope) or action not in ACTIONS:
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
        request = await _asked(receive, send, MAX_BODY) if method == "POST" else {}
        if request is None:
            return
        store = self.store
        opened = store is not None and self.inner is not None and store.open
        status, document, headers = await asyncio.to_thread(
            answer, cloud, action, request, store_open=opened, locked=self.locked())
        await _respond(send, status, document, [(b"cache-control", b"no-store"), *headers])

    async def _imports(self, scope: Scope, receive: Receive, send: Send, action: str,
                       method: str) -> None:
        """``/agent/import/<action>``: one past-history import action
        (``quotemem.agent.import_routes``)."""
        from quotemem.agent.import_routes import ACTIONS, BODY_LIMITS, MAX_BODY, answer
        imports = self.imports
        if imports is None or not _over_loopback(scope) or action not in ACTIONS:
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
        request = await _asked(receive, send, BODY_LIMITS.get(action, MAX_BODY)) \
            if method == "POST" else {}
        if request is None:
            return
        status, document = await asyncio.to_thread(answer, imports, action, request)
        await _respond(send, status, document, [(b"cache-control", b"no-store")])

    async def _remove_kept(self, scope: Scope, receive: Receive, send: Send, action: str,
                           method: str) -> None:
        """``/agent/remove-kept/<action>``: one step of the removal of kept privacy data."""
        from quotemem.agent.removal_routes import ACTIONS, answer

        removal = self.removal
        if removal is None or action not in ACTIONS or not _from_this_computer(scope):
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
        elif method != "POST":
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
        elif not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
        else:
            status, document = await asyncio.to_thread(
                answer, removal, action, await _json_body(receive, MAX_ADMIN_BODY),
                self.locked())
            await _respond(send, status, document, [(b"cache-control", b"no-store")])

    async def _place_models(self, scope: Scope, receive: Receive, send: Send, route: str,
                            method: str) -> None:
        """``/agent/place-models/<route>``: the command line's place-model calls, from this
        computer only, with the token."""
        from quotemem.agent.place_models import routes

        models = self.place_models
        known = route in routes.ROUTES or route == routes.GLB_ROUTE
        if models is None or not known or not _over_loopback(scope):
            await _respond(send, 404, {"code": "not_found", "message": "Not found"})
        elif method != "POST":
            await _respond(send, 405, {"code": "method_not_allowed",
                                       "message": "Method not allowed"})
        elif not self.authenticated(scope):
            await _respond(send, 401, {"code": "authentication_failed",
                                       "message": "Authentication failed"})
        else:
            request = await _asked(receive, send, routes.BODY_LIMIT)
            if request is None:
                return
            named = request.get(USER_FIELD)
            if not isinstance(named, str | None):
                await _respond(send, 400, {"code": "invalid_request",
                                           "message": "user_id is text"})
                return
            user = self.user_of(named)
            privacy_projection.owner(scope).user_id = user
            await self._place_model_answer(send, models, user, route, request)

    async def _place_model_answer(self, send: Send, models: PlaceModels, user: str,
                                  route: str, request: dict[str, object]) -> None:
        from quotemem.agent.place_models import routes
        from quotemem.agent.place_models.vault import VaultError

        if route == routes.GLB_ROUTE:
            model = request.get("model_id")
            try:
                data, _rev = await asyncio.to_thread(models.glb, user, str(model))
            except VaultError as error:
                await _respond(send, routes.ERROR_STATUS.get(error.code, 503),
                               routes.error_body(error))
                return
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"model/gltf-binary"),
                (b"content-length", str(len(data)).encode()), (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": data})
            return
        status, document = await asyncio.to_thread(routes.answer, models, user, route, request)
        await _respond(send, status, document, [(b"cache-control", b"no-store")])

    def user_of(self, name: str | None = None) -> str:
        """The user a name means on this service (``quotemem.agent.users.user_of``)."""
        return user_of(name, self.main_user, self.default_user_id)

    def check_user(self, name: object) -> None:
        """Reject an ambiguous request name before mapping aliases to one user."""
        if self.main_user is not None and isinstance(name, str) and name != self.main_user:
            check_name(name)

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
        who = caller(scope)
        return tracker.begin(who.tool, who.version, path)

    async def _end(self, call: TrackedCall, record: RequestLog, kept: service_log.Request,
                   ) -> None:
        """Finish tracking one request; write the records when they are due. An Add is one
        sent again while its result is not known stored, and when it read the work of an
        earlier request (``kept.first``), as its line in the log says."""
        tracker = self.tracker
        if tracker is None:
            return
        try:
            tracker.identify(call, user_id=record.user_id, session_id=record.session_id)
            tracker.end(call, record.status if record.status is not None else 500,
                        record.outcome, record.reasons,
                        resent=record.resent or kept.first is not None)
            if tracker.flush_due():
                await asyncio.to_thread(tracker.flush)
        except Exception as error:  # noqa: BLE001 - tracking never fails a request
            service_log.fault(Place.CLIENT_TRACKING, error)

    # Memory sources ----------------------------------------------------------------------
    def tool_names(self, user_id: str | None = None) -> NameCheck:
        """The check of a tool's name (`quotemem.core.tool_names`) under one user's forgets and
        the privacy setting; under every user's without ``user_id``, for what shows or keeps
        the tools of all users. The store is read at the first name checked."""
        found: list[NameCheck] = []

        def check(name: str) -> bool | None:
            if not found:
                found.append(name_check(self.session_labels(user_id)))
            return found[0](name)

        return check

    def _saved_by(self, scope: Scope, user_id: str) -> tuple[str, str | None]:
        """The tool of an Add and its version as the memory sources may keep them."""
        who = caller(scope)
        return settled_tool(who.tool, who.version, self.tool_names(user_id))

    async def _answered(self, admission: Admission | None, utterances: Utterances | None,
                        sources: MemorySources | None,
                        request: tuple[str, str, str] | None,
                        record: RequestLog, scope: Scope, status: int) -> None:
        """Write what an answer of ``status`` settles, before the answer leaves: the
        utterance rows of the forwarded Add (`Utterances.settle`) and, for an Add
        acknowledged 202, its tool and receipt stamp until its result is read."""
        if admission is not None and utterances is not None:
            # Nothing is stored of an Add its user's deletion erased: its messages, told again
            # by any tool, are new.
            settled = 422 if record.outcome == "deleted" else status
            await self._guarded(lambda: utterances.settle(admission, settled))
        if sources is not None and request is not None and status == 202:
            received = record.received
            await self._guarded(lambda: sources.accepted(
                request, *self._saved_by(scope, request[0]), received=received))

    async def _guarded[T](self, operation: Callable[[], T]) -> T | None:
        """Run one sources operation in a thread; a failure is logged and never fails a
        request (None)."""
        try:
            return await asyncio.to_thread(operation)
        except Exception as error:  # noqa: BLE001 - the sources are best effort
            service_log.not_done(Place.MEMORY_SOURCES, error)
            return None

    def _open_store(self) -> AgentStore | None:
        store = self.store
        return store if store is not None and self.inner is not None and store.open else None

    async def _watch(self, scope: Scope) -> dict[str, object]:
        """A local hook can record an earlier write for its next prompt."""
        store = self._open_store()
        if (store is not None and secret_reads.header(scope, b"x-quotemem-watch") == b"1"
                and _from_this_computer(scope) and now_ms() > (shown := computer_ms())):
            try:
                proof = await asyncio.to_thread(store.note_order, shown)
            except QuoteMemError:
                return {}
            if proof is not None and proof[0] > shown:
                return {"after_write": proof}
        return {}

    def _after_write(self, body: bytes, header: bytes) -> int | None:
        """Check the original Add before another tool's deliveries are removed."""
        store = self._open_store()
        if store is None or len(header) > 256:
            return None
        try:
            proof = json.loads(header)
            prompt = sole_prompt(parse_add_body(body))
        except (ValueError, QuoteMemError):
            return None
        if prompt is None or prompt.timestamp is None:
            return None
        return store.witnessed_write(proof, prompt.timestamp)

    async def _mark(self, user_id: str) -> tuple[int, int, int] | None:
        """The user's forget mark (``AgentStore.forget_mark``); None when unknown."""
        store = self._open_store()
        if store is None:
            return None
        return await self._guarded(lambda: store.forget_mark(user_id))

    def _forget_graphs(self) -> None:
        """Drop the store's kept memory graph and conversation list after a forget or a
        deletion, so forgotten text does not stay in the process (``AgentStore.forget_graphs``)."""
        store = self._open_store()
        if store is not None:
            store.forget_graphs()

    async def photo_notice(self) -> dict[str, str]:
        """Report copies beyond this forget, including any newly set-aside album."""
        return await asyncio.to_thread(copy_notice, self.state.store.get("data_dir"), self.cloud)

    async def _settle(self, user_id: str | None, *, album: bool = True) -> None:
        """Drop the user's source rows of memories a forget took (``sources.settle``), take
        the names of tools it hides out of what is kept of them (``tracker.settle``) and
        shred the photos of subjects a forget took (``photos.settle``)."""
        store, sources, photos = self._open_store(), self.sources, self.photos
        if store is None or user_id is None:
            return
        if sources is not None:
            await self._guarded(lambda: sources.settle(user_id, store))
        if (tracker := self.tracker) is not None:
            await self._guarded(tracker.settle)
        if photos is not None and album:
            await self._guarded(lambda: photos.settle(user_id, store))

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

        def shown() -> dict[str, dict[str, object]]:
            found, names = sources.lookup(user_id, wanted), self.tool_names(user_id)
            return {memory: source.shown(names).document() for memory, source in found.items()}

        return await self._guarded(shown) or {}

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
        code = await self.answer(self._entered, scope, receive, send)
        if self.disk is not None:
            self.disk.answered(code)

    async def answer(self, app: ASGIApp, scope: Scope, receive: Receive, send: Send, *,
                     named: bool = True) -> str | None:
        """Count every request through its last byte, including the phone's console."""
        if self._updating:
            await stopping(send)
            return "service_stopping"
        self._requests += 1
        self._received += 1
        try:
            code = await answered(app, scope, receive, send, settling=self.settling, named=named)
            path = cast(str, scope["path"])
            if code is None and (path in CONSOLE_PATHS or path.startswith("/console/")):
                self._console_active_until = monotonic() + ACTIVE_MS / 1000
            return code
        finally:
            self._requests -= 1

    def settling(self) -> bool:
        """Whether the service is still opening or already stopping: its 503 is expected."""
        return self.state.phase != "serving"

    async def _entered(self, scope: Scope, receive: Receive, send: Send) -> None:
        begun = False

        async def leaving(message: Message) -> None:
            nonlocal begun
            begun = True
            await send(message)

        async def failed(error: Exception) -> bool:
            if begun:
                return False
            await (_unread(leaving, error=error) if scope["path"] in _CHANGES
                   else _refused(leaving, error))
            return True

        await self.deliver(scope, leaving,
                           lambda shown: self._serve(scope, receive, shown, failed))

    async def _serve(self, scope: Scope, receive: Receive, send: Send,
                     failed: Callable[[Exception], Awaitable[bool]]) -> None:
        """Answer one request. ``failed`` answers one that failed; false where a part of the
        answer left already."""
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if path == "/agent/ready" and method == "GET":
            ready = self.inner is not None and self.state.phase == "serving"
            await _respond(send, 200 if ready else 503, {
                "ready": ready, "phase": self.state.phase, **(self.state.opening_refusal or {}),
            })
            return
        if path == LISTENER_ROUTE and method == "GET":
            await self._listener(scope, send)
            return
        if path == _UPDATE:
            await self._update(scope, receive, send)
            return
        console = self.console
        if console is not None and (path in CONSOLE_PATHS or path.startswith("/console/")):
            try:
                await console(scope, receive, send)
            except Exception as error:
                if not await failed(error):
                    raise
                service_log.hidden(error)
            return
        if (self.main_user is not None and not scope.get(CONSOLE_SCOPE)
                and path not in _ADMIN_ROUTES):
            routed = await self._one_user(scope, receive, send)
            if routed is None:
                return
            scope, receive, send = routed
        kept = entrance(scope).kept
        record = RequestLog(counts=kept.counts, owner=privacy_projection.owner(scope))

        async def observed(message: Message) -> None:
            if message["type"] == "http.response.start" and record.status is None:
                record.status = cast(int, message["status"])
            await send(message)

        call = self._begin(scope, path)
        try:
            await self._dispatch(scope, receive, observed, record)
        except Exception as error:
            if not await failed(error):
                raise
            service_log.hidden(error)
            record.status = 503
        finally:
            if self.cloud is not None and (record.forgot is not None or (
                    path == "/agent/admin/delete-user" and record.status == 200)):
                self.cloud.wake()
            if record.user_id is not None and record.status != 401:
                kept.about(record.user_id)
            if call is not None:
                await self._end(call, record, kept)

    async def _one_user(self, scope: Scope, receive: Receive, send: Send,
                        ) -> tuple[Scope, Receive, Send] | None:
        """One-user mode: the user a request names (its body's top-level ``user_id``, or a
        ``user_id`` query parameter; any method) becomes the user that name means (`user_of`),
        and the answer names in ``x-quotemem-user`` the user it is about: the body's, the only
        one a route reads; None once the request is answered here.

        Apps give one person different names (``default``, an OS account name, a test
        name); each is this service's one user, and only a dataset is another. A name that only
        looks like a dataset's is refused with 400 (`check_name`). A client that
        keeps its users apart (``x-quotemem-user-scope: separate``, OpenClaw's per-sender mode)
        is refused with 403 ``multi_user_required`` instead, so other people's chats never
        merge into it. A body too large to read is forwarded as it came (the strict contract
        refuses it), and its answer names nobody. A caller without the token is forwarded as
        it came too: a route refuses it, and it is told no name (one is an OS account's).
        """
        if not self.authenticated(scope):
            return scope, receive, send
        if secret_reads.header(scope, USER_SCOPE_HEADER) == SEPARATE_USERS:
            await _respond(send, 403, {"code": "multi_user_required",
                                       "message": MULTI_USER_MESSAGE})
            return None
        used = self.user_of()
        query = cast(bytes, scope.get("query_string", b""))
        if query:
            # A user named in the query is the user it means too, though no route reads one.
            pairs = urllib.parse.parse_qsl(query.decode("latin-1"), keep_blank_values=True)
            routed = [(name, self.user_of(value) if name == USER_FIELD else value)
                      for name, value in pairs]
            if routed != pairs:
                scope = {**scope, "query_string": urllib.parse.urlencode(routed).encode("ascii")}
        body, messages, complete = await _read_body(receive, MAX_NORMALIZED_BODY)
        if complete:
            try:
                fields = _object(request_json(body))
            except (ValueError, RecursionError):
                fields = None
            named = None if fields is None else fields.get(USER_FIELD)
            if fields is not None and isinstance(named, str):
                try:
                    self.check_user(named)
                except QuoteMemError as error:
                    await _respond(send, 400, {"code": error.code, "message": str(error)})
                    return None
                used = self.user_of(named)
                if named != used:
                    fields[USER_FIELD] = used
                    body = json.dumps(fields).encode("ascii")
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

        if not complete:
            return scope, replayed, send
        # A dataset's name is the request's own text, which the strict contract has yet to check.
        header = urllib.parse.quote(used[:MAX_USER_ID_CHARS], safe="", errors="replace").encode(
            "ascii")

        async def named_answer(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [
                    *cast(list[tuple[bytes, bytes]], message.get("headers", [])),
                    (USER_HEADER, header)]}
            await send(message)

        return scope, replayed, named_answer

    async def _dispatch(
        self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
    ) -> None:
        inner = self.inner
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if self.state.opening_refusal and (path == "/health" or self.authenticated(scope)):
            await _respond(send, 503, self.state.opening_refusal)
            return
        if method != "GET" and self.state.phase == STOPPING:
            # No new work once the stop began: an Add is never acknowledged 202 that the
            # stopping store could not complete, and the client keeps it to send again.
            await stopping(send)
            return
        rules = self.privacy.now()  # What the request is read under, whatever changes meanwhile.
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
                # A host starting its tool server needs only the privacy header.
                # Avoid queuing the history check behind a full store inventory.
                if secret_reads.header(scope, b"x-quotemem-status") == b"headers":
                    await _respond(send, 200, await self._watch(scope))
                else:
                    await _respond(send, 200, await self.status_document())
            else:
                await self._admin(scope, path, receive, send, record)
            return
        if path == SETTINGS_ROUTE:
            await self._change_setting(scope, receive, send, method)
            return
        if path.startswith(CLOUD_PREFIX):
            await self._cloud(scope, receive, send, path[len(CLOUD_PREFIX):], method)
            return
        if path.startswith(IMPORT_PREFIX):
            await self._imports(scope, receive, send, path[len(IMPORT_PREFIX):], method)
            return
        if path.startswith(REMOVAL_PREFIX):
            await self._remove_kept(scope, receive, send, path[len(REMOVAL_PREFIX):], method)
            return
        if path.startswith(PLACE_MODEL_PATH):
            await self._place_models(scope, receive, send, path[len(PLACE_MODEL_PATH):],
                                     method)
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
            reader = (self._review if path == REVIEW_ROUTE else
                      self._history if path == HISTORY_ROUTE else
                      self._list if path == "/memory/list" else self._graph
                      if path == GRAPH_ROUTE else self._system if path in SYSTEM_ROUTES
                      else self._source if path in SOURCE_ROUTES
                      else self._neighbourhood if path == NEIGHBOURHOOD_ROUTE
                      else self._graph_mark)
            await reader(scope, receive, send, record)
            return
        if path in BENCH_ROUTES:
            await _refuse(send, "invalid_request")
            return
        if inner is None:
            startup = self.state.startup()
            # A busy delivery keeps its place and its request id in the sender's queue.
            busy = startup["phase"] in (OPENING, UPGRADING) and path in {
                "/memory/add", "/memory/forget/read", FORGET_PREPARE, FORGET_CONFIRM,
            }
            await _respond(send, 503, {
                "code": "delivery_busy" if busy else "service_unhealthy", **startup,
                "message": "Memory is starting or its providers are unavailable",
            }, [(b"retry-after", b"5")])
            return
        if method != "POST" or path not in _USER_ROUTES:
            await inner(scope, receive, send)
            return
        if not self.authenticated(scope):
            # Of a caller without the token no body is read, noted or kept.
            await _refuse(send, "authentication_failed")
            return
        body, messages, complete = await _read_body(receive, MAX_NORMALIZED_BODY)
        declared = secret_reads.header(scope, SECRETS_HEADER) == KEPT
        if not complete and not rules.verbatim and (declared or path == "/memory/search"):
            # Content this service would have to hide (an unredacted request's, or a Search
            # query), too large to read.
            await _respond(send, 413, {"code": "invalid_request",
                                       "message": "The request is too large"})
            return
        if path in _FORGET_TARGETS:
            routed = forget_route(path, body) if complete else None
            if routed is None:
                await _refuse(send, "invalid_request")
                return
        else:
            routed = PUBLIC_ROUTES[path]
        send = self._stamped(send, record, routed)
        photos, store = self.photos, self._open_store()
        if routed in _FORGET_CONFIRMS and photos and store:
            owner = _user_of(body, self.default_user_id)

            async def confirm() -> None:
                try:
                    record.photo_check = await self.photo_forgets.check(
                        photos, store, owner, body, console=bool(scope.get(CONSOLE_SCOPE)))
                except (OSError, RuntimeError, QuoteMemError, ValueError,
                        sqlite3.Error) as error:
                    if storage_fault(error) is not None:
                        await _refused(send, error)
                        return
                    service_log.hidden(error)
                    await _refuse(send, "operation_conflict" if isinstance(error, QuoteMemError)
                                  and error.code == "operation_conflict" else "service_unhealthy")
                    return
                try:
                    await self._forward(scope, receive, send, record, inner, routed,
                                        body, messages, complete, rules)
                finally:
                    if record.photo_check.before:
                        await asyncio.to_thread(photos.release_forget, owner)

            await self.photo_forgets.fenced(owner, confirm)
            return
        await self._forward(scope, receive, send, record, inner, routed, body, messages,
                            complete, rules)

    def _stamped(self, send: Send, record: RequestLog, path: str) -> Send:
        """``send`` with the user's history generation on a forget's answer.

        A 200 of a forget confirmation, or of an Add whose answer reports an in-chat forget,
        carries `GENERATION_HEADER`: the generation read once the forget is done, before
        the answer leaves. A plugin that keeps history ranges learns from it that ranges
        it took earlier may miss what this forget withholds. Other answers pass unchanged,
        and so does one whose generation cannot be read.
        """
        async def stamped(message: Message) -> None:
            store = self._open_store()
            user = record.forgot or record.user_id
            if (message["type"] == "http.response.start" and message["status"] == 200
                    and (path in _FORGET_CONFIRMS or path == "/add" and record.forgot)
                    and user is not None and store is not None):
                try:
                    generation = await asyncio.to_thread(store.history_generation, user)
                except Exception as error:  # noqa: BLE001 - the answer is sent without it
                    service_log.not_done(Place.HISTORY_GENERATION, error)
                else:
                    message = {**message, "headers": [
                        *cast(list[tuple[bytes, bytes]], message.get("headers", [])),
                        (GENERATION_HEADER, generation.encode("ascii"))]}
            await send(message)

        return stamped

    async def _forward(self, scope: Scope, receive: Receive, send: Send, record: RequestLog,
                       inner: ASGIApp, path: str, body: bytes, messages: list[Message],
                       complete: bool, rules: Rules) -> None:
        """Forward one routed request, read under the privacy ``rules`` it arrived under. A
        photo check stays fenced through settlement."""
        declared = secret_reads.header(scope, SECRETS_HEADER) == KEPT
        scope = {**scope, "path": path, "raw_path": path.encode("ascii")}
        # Normalized off the event loop, a user's Adds still reach the store in the order
        # they were received (`_Arrivals`).
        watch = (secret_reads.header(scope, b"x-quotemem-after-write")
                 if complete and path == "/add" and AFTER_WRITE_SCOPE not in scope else None)
        arrival = (self._arrivals.arrive(_user_of(body, self.default_user_id))
                   if complete and path == "/add" and (
                       rules.by_value or declared or watch or self._arrivals.last) else None)
        shielded = False
        admission: Admission | None = None
        received: Sequence[tuple[str, str]] = ()
        utterances = self.utterances
        sent = body
        try:
            if complete:
                imported = path == "/add" and scope.get(IMPORT_SCOPE) is True
                if path == "/add" and rules.by_value:
                    rules = await self._first_rules(body, rules)
                try:
                    if watch and not imported and _from_this_computer(scope):
                        bound = await asyncio.to_thread(self._after_write, body, watch)
                        if bound is not None:
                            scope[AFTER_WRITE_SCOPE] = bound
                    if rules.by_value or declared or path in _HIDDEN_QUERIES:
                        body, received = await asyncio.to_thread(
                            self._normalized, path, body, record, rules, imported=imported)
                    else:
                        # Read with the detectors alone, on the loop, so it keeps its place.
                        body, received = self._normalized(path, body, record, rules,
                                                          imported=imported)
                except QuoteMemError as error:
                    # What it keeps could not be registered (`Rules.register`).
                    service_log.hidden(error)
                    await _respond(send, 503, {"code": error.code, "retryable": True,
                                               "message": in_words(error)},
                                   [(b"retry-after", b"5")])
                    return
                if path == "/add" and await self._refuse_add(body, send):
                    return
                if path == "/add" and utterances is not None:
                    try:
                        body, admission = await self._admitted(
                            utterances, scope, body, received, rules,
                            partial(self._as_sent, sent, rules, imported=imported))
                    except QuoteMemError as error:
                        await _refused(send, error)
                        return
                    if admission is not None and admission.nothing_new:
                        await self._already_saved(send, body, admission, record)
                        return
                    if admission is not None:
                        body = admission.body
                        record.already_saved = admission.left_out
                replay: list[Message] = [
                    {"type": "http.request", "body": body, "more_body": False}]
                scope = {**scope, ARRIVED_SCOPE: rules.position, "headers": [
                    (name, value)
                    for name, value in cast(list[tuple[bytes, bytes]], scope["headers"])
                    if name.lower() != b"content-length"
                ] + [(b"content-length", str(len(body)).encode())]}
            else:
                scope = {**scope, ARRIVED_SCOPE: rules.position}
                if (path == "/add" and messages[-1]["type"] == "http.request"
                        and self.spend is not None and self.spend.exhausted()):
                    # Too long to normalize and read: it can only be a new Add.
                    await self._defer(self.spend, None, send)
                    return
                if path == "/add" and not rules.verbatim:
                    # An Add whose messages this service would have to hide, too large to
                    # read: never stored unread.
                    await _respond(send, 413, {"code": "invalid_request",
                                               "message": "The request is too large"})
                    return
                replay = messages

            async def replayed() -> Message:
                if replay:
                    return replay.pop(0)
                return await receive()

            counted = {"/add": "add", "/search": "search"}.get(path)
            status: list[int] = []

            replying = ExitStack()

            adapted = (path in {"/search", "/memory/history", "/memory/why", "/memory/add-items"}
                       or path in _TOLD_ROUTES or record.photo_check is not None)
            planned: _Planned = _NOT_PLANNED
            if rules.sweeps and complete and path in _FORGET_CONFIRMS:
                try:
                    planned = await self._planned(path, body)
                except QuoteMemError as error:
                    service_log.hidden(error)
                    await _respond(send, 503, {"code": error.code, "retryable": True,
                                               "message": in_words(error)},
                                   [(b"retry-after", b"5")])
                    return
            request = add_request(body) if counted == "add" and complete else None
            if self.replayed_note is not None and self.replayed_note[0] == request:
                scope = {**scope, AFTER_WRITE_SCOPE: self.replayed_note[1]}
            if arrival is not None:
                await arrival.turn()
            # In a folder that keeps or kept secrets, an Add asking to forget something runs
            # to its end when its client stops waiting, as a forget confirmation does: its
            # forget runs, and so does the sweep of what it took.
            shielded = (rules.sweeps and self.sweeps is not None and request is not None
                        and await asyncio.to_thread(asks_to_forget, body))
            sources = self.sources
            if sources is not None and request is not None:
                # Stamped before the store sees it: a user's Adds run in the order received.
                record.received = sources.stamp()
        except BaseException:
            if admission is not None and utterances is not None:
                # Never forwarded: nothing of it is stored.
                utterances.settle(admission, 500)
            raise
        finally:
            # Handed on, or answered without the store: the user's next Add may follow.
            if arrival is not None:
                arrival.leave()
        settled = False

        async def observed(message: Message) -> None:
            nonlocal settled
            if message["type"] == "http.response.start":
                replying.close()
                answered = cast(int, message["status"])
                # A plugin may discard its only copy on receipt. Include replays:
                # the previous reply may have failed at the flush itself.
                # The Writer can confirm all turns while completion still needs a retry.
                saved = path == "/add" and answered == 429 and _accepted_retry(
                    message, admission, received)
                if (self.store is not None and (saved or answered in (200, 202))
                        and (path == "/add" or path in _FORGET_CONFIRMS)):
                    await _finished(asyncio.to_thread(self.store.flush_log))
                status.append(answered)
                # The answer is the commit point of the gateway's own records: the
                # utterance ledger and an acknowledged Add's source stamp are written
                # before it leaves, so a client never holds an answer they lack.
                settled = True
                await _finished(self._answered(admission, utterances, sources, request,
                                               record, scope, 202 if saved else answered))
            await send(message)

        # A resend of an Add acknowledged 202 is already counted in flight.
        record.resent = self.state.in_background(request)
        started = counted == "add" and not record.resent
        if started:
            self.state.add_started()
        try:
            # The agent still needs the Writer to project a completed Add.
            # Release the handoff before network backpressure can stall it.
            if (request is not None
                    and (opened := self._open_store()) is not None):
                try:
                    replying.enter_context(opened.replying_to_add(request[0]))
                except QuoteMemError as error:
                    # A removal shut the door for this user's Adds: none of it was read.
                    await _refused(observed, error)
                    return
            if adapted:
                await self._adapted(scope, replayed, observed, path, record,
                                    body if complete else None, planned=planned,
                                    shielded=shielded, swept=rules.sweeps)
            else:
                await inner(scope, replayed, observed)
        finally:
            replying.close()
            sweep_id, sweeps = planned[0], self.sweeps
            if sweep_id is not None and sweeps is not None:
                # Whatever was answered, and also when nothing was.
                await _finished(asyncio.to_thread(sweeps.settle, sweep_id))
            if started:
                self.state.add_finished()
            if request is not None and status and status[0] == 202:
                self.state.add_accepted(request)
            elif request is not None and status and status[0] == 200:
                self.state.adds_settled((request,))
            if status and counted is not None:
                self.state.responded(counted, status[0])
            if not settled and admission is not None and utterances is not None:
                unanswered = admission
                await _finished(self._guarded(
                    lambda: self._unanswered(scope, utterances, unanswered)))
        if path in _FORGET_CONFIRMS:
            record.forgot = record.user_id
        if record.forgot is not None:
            # After the answer: drop the kept graph, record what the user's finished Adds
            # saved, then drop the rows of the memories the forget took.
            self._forget_graphs()
            source, user = record.conversation_source, record.forgot
            imports = self.imports
            if (source and imports is not None and status and status[0] == 200
                    and (store := self._open_store()) is not None):
                await self._guarded(lambda: imports.forget_conversation(
                    user, lambda: store.forgotten_session(user, source)))
            await self._resolve_pending(scope, record.forgot)
            await self._settle(record.forgot, album=record.photo_check is None)

    def _unanswered(self, scope: Scope, utterances: Utterances, admission: Admission) -> None:
        """A lost answer counts as saved only if the store confirms the exact Add."""
        status: int | None = None
        try:
            if self.store is not None:
                request = parse_add_body(admission.body, scope.get(ARRIVED_SCOPE),
                                         after_write=scope.get(AFTER_WRITE_SCOPE))
                if self.store.holds(request, prepared=True):
                    self.store.flush_log()
                    status = 202
        finally:
            utterances.settle(admission, status)

    def _as_sent(self, body: bytes, rules: Rules, *, imported: bool) -> bytes:
        """An Add's body normalized with its words as they came. Nothing is registered: it only
        names an Add the store took earlier (`_in_held_words`)."""
        return normalize_add(body, default_user_id=self.default_user_id,
                             rules=rules.as_sent, self_identity=self.self_identity,
                             imported=imported)[0]

    def _normalized(self, path: str, body: bytes, record: RequestLog, rules: Rules, *,
                    imported: bool = False) -> tuple[bytes, tuple[tuple[str, str], ...]]:
        """Normalize an Add, Search or forget body under ``rules`` and note its user and counts;
        with it the name and the words each message of an Add was received with. What an Add
        keeps is registered here, before the store gets it.

        Raises:
            QuoteMemError: ``service_unhealthy`` when it cannot be registered.
        """
        received: tuple[tuple[str, str], ...] = ()
        if path == "/add":
            body, notes = normalize_add(body, default_user_id=self.default_user_id, rules=rules,
                                        self_identity=self.self_identity, imported=imported)
            received = notes.received
            record.derived_request_id = notes.derived_request_id
            if notes.arrived is not None:
                ids = add_request(body)
                # An import registers many values: the stored messages are read for them at
                # the next start.
                rules.register(_user_of(body, self.default_user_id), notes.arrived,
                               session_id=None if ids is None else ids[1],
                               request_id=None if ids is None else ids[2],
                               store=None if imported else self.store)
            self.state.normalized(notes)
            record.counts.update({
                "dropped_messages": notes.dropped_messages,
                "dropped_user_speakers": notes.dropped_user_speakers,
                "redacted_spans": notes.redacted_spans,
                "redacted_pii": notes.redacted_pii,
            })
        elif path == "/search":
            body = normalize_search(body, default_user_id=self.default_user_id,
                                    default_top_k=self.default_top_k,
                                    rules=rules)
        elif path == "/memory/forget/statement/prepare":
            body = normalize_statement(body, rules=rules, store=self.store)
        elif path == "/memory/forget/statement/read":
            body = normalize_statement(body, rules=rules, store=self.store,
                                       fields=("text", "previous"))
        try:
            raw = request_json(body)
        except (ValueError, RecursionError):
            return body, received
        if isinstance(raw, dict):
            request = cast(dict[str, Any], raw)
            user = request.get("user_id")
            if isinstance(user, str):
                record.user_id = user
            session = request.get("session_id")
            if path == "/add" and isinstance(session, str):
                record.session_id = session
            if path == "/memory/forget/statement" and request.get("conversation"):
                spans = request.get("spans")
                if isinstance(spans, list) and spans:
                    first = _object(cast(list[object], spans)[0])
                    if first and isinstance(source := first.get("evidence_id"), str):
                        record.conversation_source = source
            if path == "/add" and isinstance(request.get("messages"), list):
                record.counts["messages"] = len(cast(list[Any], request["messages"]))
            top_k = request.get("top_k")
            if path == "/search" and type(top_k) is int:
                record.counts["top_k"] = top_k
        return body, received

    async def _targets(self, body: bytes, *, listing: bool = False,
                       ) -> tuple[str, set[str], dict[str, list[object]]] | None:
        """A forget confirmation's user, the kept values its targets say or quote and those
        that stand in its sentences (each read in its whole message), read before it runs, and
        each target memory with the revision it expects and the digests of the values it says;
        None for a body that names no user. A ``listing`` leaves out what stays in the quotes
        for a memory that says it itself (`AgentStore.secret_values`).

        Raises:
            QuoteMemError: ``service_unhealthy`` when the values cannot be read.
        """
        store, sweeps = self.store, self.sweeps
        try:
            fields = _object(request_json(body))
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
        entries = fields.get("memory_ids", fields.get("targets"))
        for target in cast(list[object], entries) if isinstance(entries, list) else []:
            row = _object(target)
            if row is not None and isinstance(row.get("memory_id"), str) and isinstance(
                    row.get("expected_revision_id"), str):
                targets.append((cast(str, row["memory_id"]),
                                cast(str, row["expected_revision_id"])))
        from quotemem.core.entities import QuoteSpanV1
        try:
            kept = await asyncio.to_thread(sweeps.finder, user)
            if kept is None:
                raise QuoteMemError("service_unhealthy", "The kept values cannot be read")
            spans = [QuoteSpanV1.model_validate(span)
                     for span in cast(list[object], fields.get("spans") or [])]
            # A stale or mismatched revision is not a loss caused by this
            # confirmation, even when settlement follows an unsuccessful call.
            if targets:
                heads = await asyncio.to_thread(store.memory_heads, user,
                                                [memory for memory, _ in targets])
                targets = [(memory, revision) for memory, revision in targets
                           if heads.get(memory) == revision]
            staying: list[str] = []
            if listing:
                named = {memory for memory, _ in targets}
                held_by = await asyncio.to_thread(store.held_values, user, kept)
                staying = [revision for memory, (revision, says) in held_by.items()
                           if says and memory not in named]
            values = await asyncio.to_thread(partial(
                store.secret_values, user, [revision for _, revision in targets], spans, kept,
                staying=staying))
            preread: dict[str, list[object]] = {}
            registry = (await asyncio.to_thread(self.privacy.kept.registry)
                        if self.privacy.kept is not None else None)
            for memory, revision in targets:
                held = await asyncio.to_thread(store.memory_values, user, revision, kept)
                preread[memory] = [revision, sorted(
                    {registry.key.digest(value) for value in held}) if registry else []]
        except Exception as error:  # noqa: BLE001 - answered as one refusal
            service_log.not_done(Place.PRIVATE_VALUES_READ, error)
            raise QuoteMemError("service_unhealthy", UNPLANNED) from error
        return user, values, preread

    async def _planned(self, path: str, body: bytes) -> _Planned:
        """Before a forget confirmation runs: its sweep, ``planned`` with what its targets
        hold (``agent.value_sweeps``); none when they hold no kept value, as when an earlier try
        of the same confirmation took them. The planned row is what hides those values from
        every answer (``privacy_projection``), so a forget whose plan cannot be read or written
        does not run: no answer may see it commit unhidden.

        Raises:
            QuoteMemError: ``service_unhealthy`` (retryable) when the plan cannot be made.
        """
        sweeps = self.sweeps
        found = await self._targets(body)
        if sweeps is None or found is None:
            return _NOT_PLANNED
        user, values, preread = found
        ids = _confirm_ids(path, cast(dict[str, object], json.loads(body)))
        if not values:
            return None, ids
        try:
            sweep_id = await asyncio.to_thread(sweeps.plan, user, "route", ids, values, preread)
        except Exception as error:  # noqa: BLE001 - answered as one refusal
            service_log.fault(Place.SWEEP_PLAN, error)
            raise QuoteMemError("service_unhealthy", UNPLANNED) from error
        return sweep_id, ids

    async def _also_forgotten(self, user: str | None,
                              document: dict[str, Any]) -> dict[str, Any]:
        """List the other memories holding a removed value or an explicit alias."""
        store, sweeps = self.store, self.sweeps
        confirmation = _object(document.get("confirmation"))
        if store is None or sweeps is None or user is None or confirmation is None:
            return document
        try:
            found = await self._targets(json.dumps(confirmation).encode("utf-8"), listing=True)
        except QuoteMemError:
            return document  # Answered without the list; its confirmation refuses to run.
        if found is None or not found[1]:
            return document
        _, values, preread = found
        try:
            marks = await asyncio.to_thread(sweeps.listing, user, values)
            registry = (await asyncio.to_thread(self.privacy.kept.registry)
                        if self.privacy.kept is not None else None)
            holders = await asyncio.to_thread(
                store.value_holders, user, marks, None if registry is None else registry.key)
        except Exception as error:  # noqa: BLE001 - the prepare is answered without the list
            service_log.not_done(Place.PRIVATE_VALUES_READ, error)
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
                     document: dict[str, Any], *, complete: bool) -> dict[str, Any]:
        """A forget confirmation's answer with the sweeps of what it took, by this try or an
        earlier one of the same confirmation (`secrets`): its planned sweep is marked, or settled
        where the answer is not ``complete``, and waited for (``agent.value_sweeps``). As it was
        when nothing it took is swept, or while its forget goes on."""
        sweeps, user = self.sweeps, record.user_id
        sweep_id, ids = planned
        if sweeps is None or user is None or not ids:
            return document
        try:
            if sweep_id is not None:
                await asyncio.to_thread(
                    sweeps.mark_committed if complete else sweeps.settle, sweep_id)
            states = {row.state for row in await asyncio.to_thread(sweeps.rows_for, user, ids)}
        except Exception as error:  # noqa: BLE001 - marked again at the next start
            service_log.fault(Place.VALUE_SWEEP, error)
            return {**document, "secrets": {"swept": False, "pending": True}}
        if not states - {"abandoned"} or not complete and "planned" in states:
            return document
        record.forgot = user
        report = await sweeps.report(user, ids)
        if report is None:
            return document
        if report.swept and (HOOKS.verdict_veto or HOOKS.verdict_authority):
            def sweep_clear() -> bool:
                return verdict(VerdictInput("agent_swept", "statement", None, None, ()), True).clear

            if not await asyncio.to_thread(sweep_clear):
                report = replace(report, swept=False)
        return self._with_report(scope, document, report)

    async def _adapted(
        self, scope: Scope, receive: Receive, send: Send, path: str, record: RequestLog,
        request: bytes | None, *, planned: _Planned = _NOT_PLANNED, shielded: bool = False,
        swept: bool = False,
    ) -> None:
        """Run the inner application, then adapt and count its complete response.

        A successful ``/add`` (200) whose request was read whole also gets its ``agent``
        report (`add_report`); its response is held until the report is ready. A
        successful ``/search`` whose request was read whole also gets the
        ``x-quotemem-forgets`` header (`_with_forgets`). With ``shielded``, the inner
        application hears of the client's disconnect only once its answer is complete, so
        the request runs to its end. With ``swept``, a forget's answer waits for the sweep of
        the values it took (`_kept_answer`).
        """
        inner = self.inner
        assert inner is not None
        start: Message | None = None
        chunks: list[bytes] = []
        size = 0
        passing = False

        answered = asyncio.Event()

        async def heard() -> Message:
            message = await receive()
            if shielded and message["type"] == "http.disconnect":
                await answered.wait()
            return message

        held: tuple[Message, bytes] | None = None

        async def captured(message: Message) -> None:
            nonlocal start, size, passing, held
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
                    # Too large to adapt: send what is held and stream the rest.
                    assert start is not None
                    await send(start)
                    await send({"type": "http.response.body", "body": b"".join(chunks),
                                "more_body": True})
                elif not message.get("more_body", False):
                    assert start is not None
                    # Adapted once the inner application ended: its send returns at once.
                    # Adapting here (an Add's report reads the store) ran inside the inner
                    # request's bounded send, so a slow report expired that request's
                    # budget after its response had started, which ended as an HTTP 500.
                    held = (start, b"".join(chunks))
            else:
                await send(message)

        async def deliver(start: Message, raw: bytes) -> None:
            status = cast(int, start["status"])
            if status == 429 and (document := _without_model(raw)) is not None and (
                    until := self._refused_until()) is not None:
                headers, raw = _with_body([_retry_after(until)] + [
                    (name, value) for name, value in cast(
                        list[tuple[bytes, bytes]], start.get("headers", []))
                    if name.lower() != b"retry-after"], {**document, **until})
                start = {**start, "headers": headers}
            confirms = path in _FORGET_CONFIRMS
            if status >= 500 and (path == "/add" or confirms):
                await _unread(send, raw)
                return
            if status == 429 and confirms:
                await _unread(send, raw, status, next((
                    value for name, value in cast(
                        list[tuple[bytes, bytes]], start.get("headers", []))
                    if name.lower() == b"retry-after"), b"5"))
                return
            if path == "/add" and status == 422 and request is not None:
                erased = await self._erased_receipt(request)
                if erased is not None:
                    status, raw = 200, erased
            status, headers, body = _adapt(
                path, status, cast(list[tuple[bytes, bytes]], start.get("headers", [])), raw,
                record,
            )
            taken: SweepReport | None = None
            if path == "/add" and status == 200 and request is not None:
                # The report of its forgets says what is left after their sweeps.
                taken = await self._chat_sweeps(request) if swept else None
                headers, body = await self._reported(scope, request, headers, body, record,
                                                     swept=taken)
            if path in {"/add", "/memory/add-items"} and status in (200, 202) and record.user_id:
                body = await asyncio.to_thread(self._receipt_labels, body, record.user_id,
                                               record.derived_request_id)
                headers = [(k, v) for k, v in headers if k.lower() != b"content-length"] + [
                    (b"content-length", str(len(body)).encode())]
            if path == "/search" and status == 200 and request is not None:
                headers = await self._with_forgets(request, headers)
            if swept:
                body = await self._kept_answer(scope, path, status, record, body,
                                               planned, request, taken)
                headers = [(name, value) for name, value in headers
                           if name.lower() != b"content-length"] + [
                    (b"content-length", str(len(body)).encode())]
            photos, store, user = self.photos, self._open_store(), record.user_id
            preparing = path in _FORGET_PREPARES
            if status == 200 and photos and store and user and (record.photo_check or preparing):
                try:
                    document = _object(json.loads(body))
                    check = record.photo_check
                    if document and check is not None:
                        verified = document.get("status") == _VERIFIED
                        removed = await self.photo_forgets.finish(
                            photos, store, user, check, verified=verified)
                        if removed:
                            document["photos_removed"] = removed
                    elif document and document.get("receipt"):
                        # A keyed prepare can replay a committed statement without
                        # a second confirm. Its receipt has the same settlement rule.
                        await asyncio.to_thread(photos.recover, user, store)
                    elif document and document.get("confirmation") and not scope.get(CONSOLE_SCOPE):
                        document.update(await self.photo_forgets.prepare(
                            photos, store, user, document, console=False))
                    if document:
                        document.update(await self.photo_notice())
                        headers, body = _with_body(headers, document)
                except (OSError, QuoteMemError, sqlite3.Error, ValueError) as error:
                    service_log.hidden(error)
                    if record.photo_check is not None:
                        # The memory commit succeeded. Do not expose a verified
                        # receipt until the durable photo work has finished.
                        await _respond(send, 200, {"status": "incomplete",
                                                    "photos_pending": True, "retryable": True})
                    else:
                        await _refuse(send, "service_unhealthy")
                    return
            if (status == 200 and user and store and path in _TOLD_ROUTES
                    and (b'"account"' in body or b'"remains"' in body)):
                from quotemem.agent.forget_mentions import with_mentions

                enriched = await self._guarded(lambda: with_mentions(
                    store, user, body, request if confirms else None))
                if enriched:
                    headers, body = _with_body(headers, enriched)
            await send({**start, "status": status, "headers": headers})
            await send({"type": "http.response.body", "body": body, "more_body": False})

        failure: Exception | None = None
        try:
            await inner(scope, heard, captured)
        except Exception as error:
            # A failure after the complete response was held still delivers that response,
            # as it did when the response was sent from inside the inner send.
            if held is None:
                raise
            failure = error
        finally:
            answered.set()
        if held is not None:
            await deliver(*held)
        if failure is not None:
            raise failure

    async def _kept_answer(self, scope: Scope, path: str, status: int, record: RequestLog,
                           body: bytes, planned: _Planned, request: bytes | None,
                           swept: SweepReport | None) -> bytes:
        """One answer of a folder that keeps or kept secrets: a forget's sweep (`_swept`,
        `_sweeps`) or what an Add's in-chat forgets ``swept`` (`_chat_sweeps`); what it may
        show is decided at its delivery (`privacy_projection`).

        A forget's own check answers ``incomplete`` when a value it forgot is still said
        elsewhere, which is what the sweep then takes. So once its targets are forgotten, it
        sweeps, and the confirmation is run again (``AgentStore.confirmed_again``): when that
        check finds nothing left and no memory or Evidence holds a value any more, the answer
        is ``verified``, without a statement's ``left_readable`` outcome."""
        if path in _FORGET_CONFIRMS and status == 200:
            try:
                document = _object(json.loads(body))
            except (ValueError, RecursionError):
                document = None
            if document is not None:
                # A hook may answer the forget incomplete after it took a target (a veto by id,
                # a statement target left readable with its memory id): that is swept too.
                complete = _sweeps(path, document)
                told = await self._swept(scope, record, planned, document, complete=complete)
                if (complete or path == _FORGET_BY_ID) and request is not None and (
                        told.get("status") != _VERIFIED):
                    told = await self._rechecked(request, told)
                if told is not document:
                    body = json.dumps(told, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")
        elif swept is not None:
            try:
                document = _object(json.loads(body))
            except (ValueError, RecursionError):
                document = None
            if document is not None:
                body = json.dumps(self._with_report(scope, document, swept), ensure_ascii=False,
                                  separators=(",", ":")).encode("utf-8")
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
        return body

    async def _chat_sweeps(self, request: bytes) -> SweepReport | None:
        """The sweeps of what an Add's in-chat forgets took, once they ran (at most
        ``value_sweeps.SWEEP_WAIT_SECONDS``, else reported pending); None when it has none."""
        sweeps, ids = self.sweeps, add_request(request)
        if sweeps is None or ids is None:
            return None
        user, session_id, request_id = ids
        adds = {"session_id": session_id, "request_id": request_id}
        if not await asyncio.to_thread(sweeps.rows_for, user, adds):
            return None
        return await sweeps.report(user, adds)

    async def _rechecked(self, request: bytes, document: dict[str, Any]) -> dict[str, Any]:
        """A swept forget's answer after its confirmation ran again. Its account and its remains
        are those of the new check. It is ``verified`` when the sweep left no value and the
        check nothing readable."""
        store = self.store
        report = _object(document.get("secrets"))
        if store is None or report is None or report.get("swept") is not True:
            return document
        try:
            fields = _object(json.loads(request))
            if fields is None:
                return document
            again = await asyncio.to_thread(store.confirmed_again, fields)
        except Exception as error:  # noqa: BLE001 - the first answer stands
            service_log.not_done(Place.FORGET_RECHECK, error)
            return document
        answer = {name: value for name, value in document.items()
                  if name not in ("account", "remains")}
        if "plan_binding" not in fields:
            return answer | again
        answer |= {name: again[name] for name in ("account", "remains") if again.get(name)}
        if again.get("status") != _VERIFIED:
            return answer
        outcomes: list[object] = [
            outcome for outcome in cast(list[object], document.get("outcomes") or [])
            if (row := _object(outcome)) is None or row.get("outcome") != "left_readable"]
        # Keep the original write ids and the sweep fields. Retire the
        # superseded witnesses exactly as the stored replay does.
        return {**answer, "status": again["status"], "outcomes": outcomes,
                "scope_state": again.get("scope_state", document.get("scope_state"))}

    def session_labels(self, user: str | None) -> Callable[[str], str | None]:
        """Project a label of a receipt, a preview or a tool under this user's forgets, or
        every user's without one, and the privacy setting."""
        if self.store is None:
            # A standalone adapter has no stored history. A closed store is different.
            return lambda label: label
        store = self._open_store()
        if store is None:
            return lambda _: None
        try:
            labels = store.session_labels(user)
            shown = self.privacy.now().leaving().shows_label(user)
        except QuoteMemError:
            return lambda _: None
        return lambda text: labels(text) if shown(text) else None

    def _receipt_labels(self, body: bytes, user: str, derived: bool) -> bytes:
        """A plugin or import can copy the session title into its request ID too."""
        try:
            document = _object(json.loads(body))
        except (ValueError, RecursionError):
            return body
        if not document:
            return body
        receipt = _object(document.get("data")) or document
        session = receipt.get("session_id")
        if not isinstance(session, str):
            return body
        labels = self.session_labels(user)
        report = _object(receipt.get("agent")) or {}
        items = report.get("items")
        held = isinstance(items, list) and any(
            (_object(item) or {}).get("reason_code") == "possible_restatement"
            for item in cast(list[object], items))
        if held or labels(session) is None:
            receipt.pop("session_id")
        request = receipt.get("request_id")
        # An ID generated by normalize_add is an opaque digest. Keep it for retries.
        if not derived and isinstance(request, str) and (
                labels(request) is None or held and session in request):
            receipt.pop("request_id")
        return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()

    async def _erased_receipt(self, request: bytes) -> bytes | None:
        """A receipt for `_reported` to answer ``deleted`` with, of a refused Add its user's
        deletion met before it had a result; None for any other refusal."""
        store, ids = self.store, add_request(request)
        if store is None or ids is None:
            return None
        try:
            deleted, _ = await asyncio.to_thread(store.add_disposition, *ids)
        except QuoteMemError:
            return None
        return json.dumps(erased_receipt(*ids)).encode() if deleted else None

    async def _reported(
        self, scope: Scope, request: bytes, headers: list[tuple[bytes, bytes]], body: bytes,
        record: RequestLog, *, swept: SweepReport | None = None,
    ) -> tuple[list[tuple[bytes, bytes]], bytes]:
        """Add the ``agent`` report to one successful ``/add`` response body. ``swept``: the
        sweeps of the kept values its in-chat forgets took.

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
        store = self.store
        deleted, waiting = (False, None) if store is None or ids is None else (
            await asyncio.to_thread(store.add_disposition, *ids))
        if deleted:
            # A resend of an Add its user's deletion erased: nothing is stored again.
            receipt, report = deleted_report(receipt)
            record.outcome = cast(str, report["status"])
            return _with_body(headers, {**receipt, "agent": report})
        sources = self.sources
        # Read before the items: a forget committed after it makes the next settle check again.
        mark = await self._mark(ids[0]) if sources is not None and ids is not None else None
        items = await self._items(scope, request)
        forgets = await self._forgets(request, swept=swept is not None and not swept.pending)
        if forgets and ids is not None and self.sweeps is not None and self.sweeps.unplanned(
                *ids):
            # Its in-chat forget did not run (its values could not be hidden first), so no
            # request of it has an outcome on record.
            forgets = [{**entry, "status": "not_done", "message": CHAT_UNPLANNED}
                       for entry in forgets]
        photos = self.photos
        if forgets and ids and photos and store:
            # An in-chat Add has no confirmation round trip. Report the batch once.
            removed = await self._guarded(lambda: photos.settle(ids[0], store))
            notice = await self.photo_notice()
            if removed or notice:
                count = {"photos_removed": removed} if removed else {}
                forgets = [{**forgets[0], **count, **notice}, *forgets[1:]]
        report = add_report(receipt, items, forgets)
        # A sentence held before extraction has no rejected Add item.
        # Only a scope with tombstones can have such a decision.
        if ids and store and (report["rejected"] or (mark and mark[1])):
            await asyncio.to_thread(self._add_origins, store, ids, report, caller(scope).tool)
        if waiting is not None:
            report.update(status="partial", waiting=waiting)
        if record.already_saved:
            report["already_saved"] = record.already_saved
        record.outcome = cast(str, report["status"])
        if report["status"] == "partial":
            record.reasons = cast(dict[str, int] | None, report["reasons"])
            self.state.partial_add()
        if sources is not None and ids is not None and items is not None:
            found, completed = items, ids
            received = record.received

            def save() -> int:
                client, version = self._saved_by(scope, completed[0])
                return sources.recorded(completed, found, client=client, version=version,
                                        mark=mark, received=received)

            await self._guarded(save)
        if forgets and ids is not None:
            # The Add's in-chat forget may have taken memories that have a row: settled once
            # the answer is sent.
            record.forgot = ids[0]
        return _with_body(headers, {**receipt, "agent": report})

    def _add_origins(self, store: AgentStore, ids: tuple[str, str, str],
                     report: dict[str, object], client: str) -> None:
        """Give only the refused spans of this Add the same origin as in the owner's list."""
        from quotemem.api.memory_source import HeldPage, HeldRequest

        try:
            user, session, request = ids
            if not report["rejected"] and not store.projected_review(*ids):
                return
            answer = self._source_answer(store, HeldRequest(user_id=user), (session, request))
            holds = HeldPage.model_validate_json(answer.body).items
            if not holds:
                return
            items = cast(list[dict[str, object]], report["items"] or [])
            names = self.tool_names(user)
            for item in holds:
                tool, _ = shown_tool(store.review_tool(user, item.item_ref, client), None, names)
                items.append({**item.model_dump(), "tool": tool, "category": "unresolved",
                              "memory_ids": [], "target_memory_ids": []})
            report.update(status="partial", items=items, reasons=_reasons(items),
                          rejected=max(0, _count(report["rejected"]) - len(holds)),
                          unresolved=_count(report["unresolved"]) + len(holds))
        except Exception as error:  # noqa: BLE001 - the Add receipt still stands
            service_log.not_done(Place.HELD_ITEMS, error)

    async def _forgets(self, request: bytes, *,
                       swept: bool = False) -> list[dict[str, object]] | None:
        """The Add's in-chat forget report (``AgentState.add_forgets``, or ``swept_forgets``
        after its sweeps), read once more when it fails: a commit beside it may have passed.
        None when it cannot be read; an Add that plainly asks to forget then says that its
        forget may be done."""
        read = self.state.swept_forgets if swept else self.state.add_forgets
        for _ in range(2):
            try:
                return await asyncio.to_thread(read, request)
            except Exception as error:  # noqa: BLE001 - the Add succeeded
                service_log.not_done(Place.ADD_FORGETS, error)
        return [{"request": "", "status": "incomplete", "forgotten": 0, "withheld_spans": 0,
                 "bundled": 0, "earlier": False, "message": UNREAD}
                ] if await asyncio.to_thread(asks_to_forget, request) else None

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
            service_log.not_done(Place.SEARCH_FORGETS, error)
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
        except Exception as error:  # the report is best effort; the Add already succeeded
            service_log.hidden(error)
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


def _forget_note(status: int, body: bytes) -> bytes | None:
    """Guidance alongside the final receipt, including after a kept-value sweep: the number of
    reported surfaces does not count all the remaining matches."""
    if status != 200:
        return None
    try:
        answer = _object(json.loads(body))
    except (ValueError, RecursionError):
        return None
    if answer is None or answer.get("status") != _INCOMPLETE:
        return None
    removed = answer.get("forgotten")
    if type(removed) is int and removed > 0:
        progress = b"Some memories were forgotten. The request is incomplete."
    else:
        progress = b"The request is incomplete. Some matches may remain."
    return progress + b" Prepare the same request again to see what remains before confirming."


def _accepted_retry(message: Message, admission: Admission | None,
                    received: Sequence[tuple[str, str]]) -> bool:
    """Count nonblank messages from every tool once the Writer confirms this Add."""
    headers = cast(list[tuple[bytes, bytes]], message.get("headers", []))
    name = b"x-quotemem-accepted-messages"
    for index, (key, value) in enumerate(headers):
        if key.lower() != name:
            continue
        nonblank = {i for i, (_, text) in enumerate(received) if text.strip()}
        forwarded = nonblank if admission is None else nonblank.intersection(admission.kept)
        if not forwarded or value != str(len(forwarded)).encode():
            return False
        headers[index] = key, str(len(nonblank)).encode()
        return True
    return False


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
