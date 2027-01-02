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
  copy that may still hold a memory forgotten meanwhile. Every other file is ``no-cache``
  with an ``ETag`` (its SHA-256), and a request whose ``If-None-Match`` names it is
  answered 304 without the body (`static_etags`): the browser revalidates and keeps its
  copy, so the page's sounds are not downloaded again on every visit. The same files are also
  served under a path that carries one digest of them all (`versioned`), which the pages name
  for their scripts, styles and images: an answer there is kept by the browser and never asked
  for again, a page is never served there, and an older version's path is 404.
- ``POST /console/api/session`` ``{"code"}``: trades the code for the cookie
  ``qm_console_<port>`` (`cookie_name`; ``HttpOnly; SameSite=Strict; Path=/console``, 12 hours)
  and the page key ``{"ok": true, "key"}``; 401 ``console_code_invalid`` for an unknown,
  used or expired code, whose ``reopen`` says whether the page may ask for a fresh sign-in.
  On Linux, where other users can read the code in the browser's command line, a connection
  another user opened is refused first (403 ``console_other_user``, the code left valid), as
  ``/proc/net/tcp`` names its owner (`peer`). ``POST /console/api/logout`` ends the session
  and clears the cookie.
- ``POST /console/api/reopen`` ``{"code"}`` (JSON; the same-user check of ``session``): the
  page of a code that expired or was traded asks once for a fresh sign-in
  (`ConsoleAuth.reopen`), and the tray icon, the service's own child process, opens a new
  console window with a new code (`TrayLike.open_console`), as a click on it does, on the
  section the old code was minted for. The answer
  is ``{"ok": true}`` and never holds a code; 409 ``console_reopen_unavailable`` when the code
  may not ask or no icon shows, 429 ``console_reopen_wait`` (``Retry-After``) within
  `REOPEN_GAP_MS` of the last fresh sign-in.
- Every other ``/console/api/<route>`` (`API_ROUTES`) requires the session cookie and its
  page key in the header ``x-quotemem-console`` (else 401 ``console_session_required``):
  a cookie reaches every program on this computer's loopback address that a browser
  visits, whatever its port, but the key stays in the page. A POST also needs
  ``Content-Type: application/json`` (else 403 ``console_csrf``).

Every ``/console`` request must name this service in ``Host`` (``127.0.0.1``,
``localhost`` or ``[::1]`` with its port; else 403 ``console_host_refused``), so a web page
whose name was rebound to this computer cannot read it, and an ``Origin``, when sent, must
be ``http://`` and that host (else 403 ``console_origin_refused``). Bodies are at most
64 KiB (an Add 256 KiB, a photo upload 6 MiB; else 413
``payload_too_large``). Every answer carries a strict
``Content-Security-Policy`` (`SECURITY_HEADERS`), ``nosniff``, ``no-referrer`` and
``DENY`` framing (the memory universe page may frame the assistant page and the console page
the memory universe, `FILE_HEADERS`; nothing else frames or is framed); API answers are
``no-store``, files ``no-cache`` (or, at their versioned address, kept).

The memory routes are not served again here: ``memories``, ``graph``, ``graph_mark``,
``system/tables``, ``system/rows``, ``system/stats``, ``sessions``, ``messages``,
``neighbourhood``, ``history``, ``provenance``, ``search``, ``add``, ``forget/prepare``,
``forget/confirm`` and ``delete-user`` build the body of ``/memory/list``, ``/memory/graph``,
``/memory/graph/mark``, ``/memory/system/*``, ``/memory/sessions``, ``/memory/messages``,
``/memory/neighbourhood``, ``/memory/history``, ``/memory/provenance``, ``/memory/search``,
``/memory/add``, the forget pair and ``/agent/admin/delete-user`` and run it through the gateway
itself with the service token and the console or diary client header (`_proxy`), so
normalization, the request log, the client tracking and every check apply unchanged, and the
answer comes back with its status. A
History or Provenance answer also carries the ``source`` of each memory it names
(`_with_sources`, ``AgentGateway.sources_of``), as the memory list does. ``provenance`` also
takes ``{"user_id", "item": {"session_id", "request_id", "item_ref"}}`` for an Add item that
wrote no memory (the Add report's ``item_ref``): the Why of the item, whose quotes are only
the words a read still shows; an item a forget or an erasure took answers 404 as one that
does not exist. ``add-review`` and ``add-held`` relay only the review fields of the named
user, under the usual body limit.
``shop`` answers the pieces of Parallel City's shop and which of them the user's memories speak
for (``console.shop``): ids and numbers, no word of a memory, and no Activity event.
``overview``, ``clients``, ``activity``, ``users`` and ``tray`` are the
console's own reads (their delivery's projection hides, with the privacy-data setting off,
the email addresses and phone numbers in ``users`` labels and in the user ids ``clients``
and ``activity`` name); ``users`` also carries the settings' revision and dataset count marks.
``settings``
``{"name": "privacy_data", "value": "keep", "confirm": "keep"}`` turns a switch
(``AgentGateway.change_setting``, as ``/agent/settings`` does); ``providers`` is what the form
of the models is filled from (``ProviderSettings.view``). While the settings are locked
``settings``, ``tray``, a ``phone`` action other than ``status`` and the cloud
actions that change the copy (``cloud.routes.LOCKED``) answer 409 ``settings_locked``.
``imports`` and
``import/file``, ``import/preview``, ``import/start`` and ``import/control`` are the
past-history import's actions (``quotemem.agent.import_routes``), as
``/agent/import/<action>`` serves them.
``cloud/<action>`` runs the cloud copy's actions (``quotemem.cloud.routes``), as
``/agent/cloud/<action>`` does. ``subject-photos`` and
``subject-photo/<action>`` (``put``, ``remove``, ``get``, ``keep``, ``permit``) serve the
subjects' photos (``quotemem.agent.photos``): never from the memory read path, and nothing
until the photos are settled at the user's current forget mark. Nothing here logs a code, a
session, a token or a cloud copy's request.

The memory assistant (``quotemem.agent.console.assist``) answers ``assist`` (one JSON answer),
``assist/stream`` (server-sent events: ``data: <json>`` events and a keepalive comment every
15 s) and ``assist/status`` (whether a chat provider is configured). Its tools read through
the gateway exactly as the memory routes above do, and each read's answer passes the
service's one projection as a provider request (``privacy_projection.provider_read``)
before the model or the panel sees it; each question is one Activity event
(``/console/assist``, kind ``assist``) with no question or answer text.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, cast
from urllib.parse import parse_qs
from uuid import uuid4

from pydantic import ValidationError
from starlette.types import Message, Receive, Scope, Send

from quotemem.adapters.http.models import AFTER_WRITE_SCOPE
from quotemem.agent import update_view
from quotemem.agent.chat_folder import PART_BODY
from quotemem.agent.client import head_revision
from quotemem.agent.console import list_pages, peer, shop, shop_catalogue, versioned
from quotemem.agent.console.assist import (
    KEEPALIVE_SECONDS,
    Assistant,
    AssistFailure,
    Question,
    Reads,
    parse_question,
)
from quotemem.agent.console.auth import (
    CODE_TTL_MS,
    PHONE_TTL,
    SESSION_TTL_MS,
    ConsoleAuth,
    Device,
    PhoneAuth,
    Reopen,
)
from quotemem.agent.console.clients import (
    ACTIVE_WINDOW_MS,
    CLIENT_HEADER,
    CONSOLE_CLIENT,
    CONSOLE_SCOPE,
    ClientTracker,
)
from quotemem.agent.console.phone import PHONE_PAGES, PHONE_ROUTES, Phone, PhoneAction
from quotemem.agent.console.shop_check import ShopChecker
from quotemem.agent.gateway import (
    asked_directly,
    deleted_report,
    loopback_call,
    plain_address,
)
from quotemem.agent.import_routes import MAX_BODY as MAX_IMPORT_BODY
from quotemem.agent.import_routes import answer as import_answer
from quotemem.agent.json_request import json_object
from quotemem.agent.photos import PhotoError, SubjectPhotos
from quotemem.agent.place_models import routes as place_model_routes
from quotemem.agent.place_models.vault import VaultError
from quotemem.agent.places import WATERFRONT, Action, Place, asset, listing
from quotemem.agent.places.local import BUILD, Builds, install, lookup, recover_build
from quotemem.agent.privacy_projection import owner, provider_read
from quotemem.agent.removal_routes import ACTIONS as REMOVAL_ACTIONS
from quotemem.agent.removal_routes import answer as removal_answer
from quotemem.agent.request_line import entrance
from quotemem.agent.users import dataset_name
from quotemem.cloud.routes import ACTIONS as CLOUD_ACTIONS
from quotemem.core import service_log, terminal
from quotemem.core.errors import QuoteMemError, in_words
from quotemem.core.ingestion_limits import MAX_ADD_MESSAGES
from quotemem.core.time_zone import valid_utc_offset
from quotemem.core.tool_names import DIARY_CLIENT, DIARY_SESSION_NAMESPACE
from quotemem.publication.why import WhyItemTargetV2
from quotemem.service.listener import PEER_SCOPE

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.demo_control import DemoControl
    from quotemem.agent.gateway import AgentGateway
    from quotemem.agent.place_models import PlaceModels
    from quotemem.agent.routing import Conversation
    from quotemem.api.memory_match import MemoryMatch

STATIC_DIR: Final = Path(__file__).with_name("static")
"""The console page's files in the package."""
CODE_ROUTE: Final = "/agent/console/code"
CONSOLE_ROOT: Final = "/console"
FIGURES_API: Final = "figures"
FORGET_CONFIRM_API: Final = "forget/confirm"
API_ROOT: Final = "/console/api/"
PHONE_API: Final = "phone"
PAIR_API: Final = "pair"
REOPEN_API: Final = "reopen"
"""The route by which a stale link's page asks for a fresh sign-in (`ConsoleApp._reopen`)."""
TLS_SCHEME: Final = "https"
ASSIST_ROUTES: Final = {"assist": False, "assist/stream": True}
COOKIE: Final = "qm_console"
"""The session cookie's name before its port (`cookie_name`)."""
KEY_HEADER: Final = b"x-quotemem-console"
"""The header that carries the page key of the session (`ConsoleAuth.redeem`)."""
MAX_BODY: Final = 65_536
MAX_ADD_BODY: Final = 262_144
MAX_PHOTO_BODY: Final = 6 * 1_048_576
"""A photo upload: a picture of at most 4 MiB and its thumbnail, in base64 (``agent.photos``)."""
MAX_STATIC_BYTES: Final = 48 * 1_048_576
"""The page files include all the Parallel City figures, their textures and the lighter
models for traffic, even when the browser needs only a few. Beyond this total,
`static_files` skips the file and writes a ``console_file_skipped`` line."""
NESTED_DIRS: Final = frozenset({"universe/audio"})
"""The folders two levels down whose files are listed too (not their subfolders): the
universe page's sounds."""
GZIP_SCENE_TYPES: Final = frozenset({".glb", ".hdr", ".json", ".js"})
NO_STORE_FILES: Final = frozenset({"universe/index.html"})
"""Pages answered ``no-store`` instead of ``no-cache``: the browser keeps no copy of them,
not even for going back, as they show memories that a forget may have removed since."""
MAX_ACTIVITY: Final = 500
ASSIST_ROUTE: Final = "/console/assist"
"""The Activity route of an assistant question (kind ``assist``); it carries no text."""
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
FRAMED_FILES: Final = frozenset({"assist.html", "universe/index.html"})
"""Pages this origin, and only it, may frame: the memory universe frames the assistant beside
its 3D view, and the console frames the memory universe over its memory drawer. Every other
answer refuses framing."""
FRAMING_FILES: Final = frozenset({"index.html", "universe/index.html"})
"""Pages that may frame pages of this origin (`FRAMED_FILES`), and nothing else."""


def _with(headers: tuple[tuple[bytes, bytes], ...], **changes: str,
          ) -> tuple[tuple[bytes, bytes], ...]:
    names = {key.replace("_", "-").encode("ascii"): value.encode("ascii")
             for key, value in changes.items()}
    return tuple((key, names.get(key, value)) for key, value in headers)


FILE_HEADERS: Final[Mapping[str, tuple[tuple[bytes, bytes], ...]]] = {
    name: _with(
        SECURITY_HEADERS,
        content_security_policy=(
            CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
            if name in FRAMED_FILES else CSP)
        + ("; frame-src 'self'" if name in FRAMING_FILES else ""),
        x_frame_options="SAMEORIGIN" if name in FRAMED_FILES else "DENY")
    for name in FRAMED_FILES | FRAMING_FILES
}
"""A file's security headers where they differ from `SECURITY_HEADERS`: framing by this
origin only."""
MIME_TYPES: Final[Mapping[str, str]] = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json", ".ogg": "audio/ogg", ".m4a": "audio/mp4",
    # Parallel City's binary glTF models and HDR sky
    ".glb": "model/gltf-binary", ".hdr": "image/vnd.radiance",
}
PLACES_API: Final = "places"
UNIVERSE_PAGE: Final = "/console/universe/"
_LOOK = re.compile(rb"look=[a-z]{1,16}")
TWIN_ROOT: Final = "__twin/"
"""The installed places' files, under `CONSOLE_ROOT`, for a signed-in browser."""
STOPPING: Final = "stopping"
SETTINGS_API: Final = "settings"
"""The console route that turns a switch (``AgentGateway.change_setting``)."""
REMOVAL_API: Final = "remove-kept/"
"""The console's steps of the removal of kept privacy data (``agent.removal_routes``)."""
CHANGING: Final = frozenset({"tray"})
"""The routes that change how the service runs and nothing else: refused while the settings are
locked."""
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ATTACHMENTS: Final = (
    "attachments/index", "attachments/thumbs", "attachment/get", "attachment/put",
    "attachment/tag", "attachment/untag", "attachment/remove", "attachment/keep")
NEIGHBOURHOOD_API: Final = "neighbourhood"
HELD_API: Final = "add-held"
REVIEW_ROUTES: Final = {HELD_API: "/memory/add-held", "add-review": "/memory/add-review"}
PAGE_DEFAULTS: Final = {"limit": 50, "offset": 0}
ITEM_FIELDS: Final = {"user_id", "action", "item_ref"}
BATCH_FIELDS: Final = {"user_id", "action", "item_refs"}
DROP_ACTION: Final = "drop"
CONFIRM_ACTION: Final = "confirm"
API_ROUTES: Final[Mapping[str, str]] = {
    **{route: "POST" for route in _ATTACHMENTS},
    **PHONE_ROUTES, PHONE_API: "POST", PAIR_API: "POST",
    "session": "POST", REOPEN_API: "POST", "logout": "POST", "overview": "GET", "clients": "GET",
    "demo": "GET",
    PLACES_API: "GET", FIGURES_API: "POST", "figures/index": "POST", "people": "POST",
    "shop": "POST", "activity": "GET", "delete-user": "POST", "tray": "POST", "providers": "GET",
    SETTINGS_API: "POST",
    "report": "GET", "faults": "GET",
    "imports": "GET", "import/preview": "POST", "import/start": "POST", "import/control": "POST",
    "import/file": "POST",
    **{route: "POST" for route in ("system/tables", "system/rows", "system/stats")},
    "subject-photos": "POST", "subject-photo/put": "POST", "subject-photo/remove": "POST",
    "subject-photo/get": "POST", "subject-photo/keep": "POST", "subject-photo/permit": "POST",
    **{f"cloud/{action}": method for action, method in CLOUD_ACTIONS.items()},
    **{f"{REMOVAL_API}{action}": "POST" for action in REMOVAL_ACTIONS},
    **{route: "POST" for route in (*place_model_routes.ROUTES, place_model_routes.GLB_ROUTE)},
}
"""The method for each route. Places also accepts JSON POST actions."""
BODY_LIMITS: Final[Mapping[str, int]] = {
    "add": MAX_ADD_BODY, "subject-photo/put": MAX_PHOTO_BODY, "attachment/put": MAX_PHOTO_BODY,
    "import/file": PART_BODY, "import/preview": MAX_IMPORT_BODY,
    place_model_routes.PUT_ROUTE: place_model_routes.BODY_LIMIT,
    place_model_routes.FILE_ROUTE: place_model_routes.BODY_LIMIT}
"""The routes whose body may be longer than `MAX_BODY`."""
PHOTO_ERRORS: Final[Mapping[str, int]] = {
    "invalid_request": 400, "subject_not_found": 404, "photo_not_found": 404,
    "photo_gone": 410, "photo_changed": 409, "photo_limit_reached": 409,
    "photo_too_large": 413,
    "subject_type_refused": 422, "photo_permission_required": 422,
    "photo_notice_required": 422, "photo_type_refused": 422, "photo_unreadable": 422,
    "photo_size_refused": 422}
"""The status of each refusal of the photo routes; any other is 503 (the store is not
readable now, or the photos are being settled after a forget)."""
GRAPH_ROUTES: Final[Mapping[str, str]] = {
    "graph": "/memory/graph", "graph_mark": "/memory/graph/mark",
    "system/tables": "/memory/system/tables", "system/rows": "/memory/system/rows",
    "system/stats": "/memory/system/stats",
    "sessions": "/memory/sessions", "messages": "/memory/messages"}
"""The store reads the console relays and their service routes: the
memory universe page's (a user's memories and their entities, and the short mark that changes
with each forget), the system data view's (``quotemem.api.memory_system``) and the
original-text view's (a user's conversations and one conversation's masked messages,
``quotemem.api.memory_source``)."""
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

    def open_console(self, section: str | None = None) -> bool:
        """Open a console window on ``section`` (None: the first page) with a fresh code
        through the icon's own process, as a click on the icon does; False when no icon
        shows or nothing could be opened."""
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
    directory and its subdirectories one level down, and in `NESTED_DIRS`, are listed; up to
    `MAX_STATIC_BYTES` together, and each file that would pass it is left out with a
    ``console_file_skipped`` line naming it, so a page that lost a file says why. A missing
    directory lists nothing.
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
                if depth > 0 or f"{prefix}{entry.name}" in NESTED_DIRS:
                    scan(Path(entry.path), f"{prefix}{entry.name}/", max(0, depth - 1))
                continue
            kind = MIME_TYPES.get(os.path.splitext(entry.name)[1].lower())
            if kind is None or not entry.is_file(follow_symlinks=False):
                continue
            try:
                data = Path(entry.path).read_bytes()
            except OSError:
                continue
            if total + len(data) > MAX_STATIC_BYTES:
                terminal.notice({"event": "console_file_skipped", "file": prefix + entry.name,
                                 "bytes": len(data), "limit": MAX_STATIC_BYTES})
                service_log.work(service_log.Place.CONSOLE_FILES, unread=1)
                continue
            total += len(data)
            found[prefix + entry.name] = (data, kind)

    scan(directory, "", 1)
    return found


def static_etags(files: Mapping[str, tuple[bytes, str]]) -> dict[str, bytes]:
    """Each file's strong ``ETag`` (a quoted SHA-256 of its bytes), the `NO_STORE_FILES` left
    out: the browser keeps no copy of those to revalidate."""
    return {name: f'"{hashlib.sha256(data).hexdigest()}"'.encode("ascii")
            for name, (data, _) in files.items() if name not in NO_STORE_FILES}


def _not_modified(scope: Scope, etag: bytes) -> bool:
    """Whether the request's ``If-None-Match`` names `etag` (or ``*``)."""
    for header in _header(scope, b"if-none-match"):
        for tag in header.split(b","):
            tag = tag.strip()
            if tag == b"*" or tag.removeprefix(b"W/") == etag:
                return True
    return False


def _accepts_gzip(scope: Scope) -> bool:
    """An explicit gzip preference takes precedence over the wildcard."""
    weights: dict[bytes, bool] = {}
    for header in _header(scope, b"accept-encoding"):
        for entry in header.lower().split(b","):
            coding, separator, weight = entry.partition(b";")
            coding = coding.strip()
            if coding not in (b"gzip", b"*"):
                continue
            if not separator:
                weights[coding] = True
                continue
            key, _, value = weight.partition(b"=")
            whole, _, fraction = value.strip().partition(b".")
            nonzero = fraction.strip(b"0")
            valid = (key.strip() == b"q" and whole in (b"0", b"1")
                     and len(fraction) <= 3 and (not fraction or fraction.isdigit())
                     and (whole == b"0" or not nonzero))
            weights[coding] = valid and (whole == b"1" or bool(nonzero))
    return weights.get(b"gzip", weights.get(b"*", False))


def _look_switch(scope: Scope) -> bool:
    """Whether the request is the memory universe page loading itself again for another look
    (``universe/skin.js``): the one page a phone asks for with a query, which the page reads."""
    return (scope["method"] == "GET" and scope["path"] == UNIVERSE_PAGE
            and _LOOK.fullmatch(cast(bytes, scope["query_string"])) is not None)


def _header(scope: Scope, name: bytes) -> list[bytes]:
    return [value for key, value in cast(list[tuple[bytes, bytes]], scope["headers"])
            if key.lower() == name]


def _json_body(scope: Scope) -> bool:
    """Whether the request says its body is JSON, which a form on another site cannot send."""
    types = _header(scope, b"content-type")
    return len(types) == 1 and types[0].decode(
        "latin-1").split(";", 1)[0].strip().lower() == "application/json"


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


type PhotoCall = Callable[[SubjectPhotos, AgentStore, str, str, dict[str, object]],
                          dict[str, object]]


def _figure_index(photos: SubjectPhotos, store: AgentStore, user: str, _subject: str,
                  _request: dict[str, object]) -> dict[str, object]:
    return photos.figures(user, store)


def _figures(photos: SubjectPhotos, store: AgentStore, user: str, _subject: str,
             request: dict[str, object]) -> dict[str, object]:
    return photos.figures(user, store, request)


def _photo_list(photos: SubjectPhotos, store: AgentStore, user: str, _subject: str,
                _request: dict[str, object]) -> dict[str, object]:
    return photos.listing(user, store)


def _photo_get(photos: SubjectPhotos, store: AgentStore, user: str, subject: str,
               _request: dict[str, object]) -> dict[str, object]:
    media_type, data = photos.picture(user, subject, store)
    return {"subject_id": subject, "media_type": media_type,
            "image": f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"}


def _photo_put(photos: SubjectPhotos, store: AgentStore, user: str, subject: str,
               request: dict[str, object]) -> dict[str, object]:
    return photos.put(user, subject, store, request)


def _photo_remove(photos: SubjectPhotos, _store: AgentStore, user: str, subject: str,
                  request: dict[str, object]) -> dict[str, object]:
    return photos.remove(user, subject, request.get("rev"))


def _photo_keep(photos: SubjectPhotos, _store: AgentStore, user: str, subject: str,
                _request: dict[str, object]) -> dict[str, object]:
    return photos.keep(user, subject)


def _photo_permit(photos: SubjectPhotos, _store: AgentStore, user: str, subject: str,
                  request: dict[str, object]) -> dict[str, object]:
    return photos.confirm_permission(user, subject, request)


def _attachment(action: str) -> PhotoCall:
    def run(photos: SubjectPhotos, store: AgentStore, user: str, _subject: str,
            request: dict[str, object]) -> dict[str, object]:
        return photos.attachment(user, store, action, request)

    return run


PHOTO_ROUTES: Final[Mapping[str, tuple[PhotoCall, bool, bool]]] = {
    **{route: (_attachment(route.split("/")[1]), False,
               route not in {"attachments/index", "attachments/thumbs", "attachment/get"})
       for route in _ATTACHMENTS},
    "figures/index": (_figure_index, False, False),
    FIGURES_API: (_figures, False, True),
    "subject-photos": (_photo_list, False, False),
    "subject-photo/get": (_photo_get, True, False),
    "subject-photo/put": (_photo_put, True, True),
    "subject-photo/remove": (_photo_remove, True, True),
    "subject-photo/keep": (_photo_keep, True, True),
    "subject-photo/permit": (_photo_permit, True, True),
}
"""Each photo route: what it runs, whether it names one subject, and whether it
changes a photo (and is logged)."""


def _item_target(item: object) -> WhyItemTargetV2 | None:
    """The Why item target an ``item`` names (`WhyItemTargetV2`, every field checked, nothing
    else allowed); None for anything else."""
    if not isinstance(item, dict):
        return None
    try:
        return WhyItemTargetV2.model_validate({**cast(dict[str, object], item), "kind": "item"})
    except ValidationError:
        return None


def cookie_name(port: int) -> str:
    """The session cookie of the console served on ``port``: ``qm_console_<port>``.

    A browser keeps cookies per host, not per port, so two services on one computer (two
    data folders, or a preview beside the running service) share its cookie jar. With one
    name for both, signing in to one replaced the other's cookie, and the other's next
    request (a reload, or a page reopened later) found its session gone. Each port names
    its own cookie, so each console keeps its own session.
    """
    return f"{COOKIE}_{port}"


def _cookie_sessions(scope: Scope, port: int) -> list[str]:
    """Every value of this port's session cookie (`cookie_name`) the request carries."""
    wanted = cookie_name(port)
    found: list[str] = []
    for header in _header(scope, b"cookie"):
        for part in header.decode("latin-1").split(";"):
            name, _, value = part.strip().partition("=")
            if name == wanted and value:
                found.append(value)
    return found


def _connection(receive: Receive) -> asyncio.Transport | None:
    """The connection a phone request came on: the Uvicorn request cycle whose method
    ``receive`` is holds it as ``transport``. None under another server."""
    transport: object = getattr(getattr(receive, "__self__", None), "transport", None)
    return transport if isinstance(transport, asyncio.Transport) else None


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

        photos: The subject photos (``quotemem.agent.photos``); None answers their routes
            404.
    """

    def __init__(
        self, gateway: AgentGateway, auth: ConsoleAuth, tracker: ClientTracker,
        static_dir: Path, *, info: Callable[[], Mapping[str, object]],
        tray: TrayLike | None = None,
        peer_uid: Callable[[tuple[str, int], tuple[str, int]], int | None] = peer.peer_uid,
        photos: SubjectPhotos | None = None,
        demo: bool = False,
    ) -> None:
        self.gateway = gateway
        self.demo: DemoControl | None = None
        self.in_demo = demo

        self.photos = photos
        self.auth = auth
        self.tracker = tracker
        self.info = info
        self.builds = Builds(lambda: self.gateway.state.phase == STOPPING)
        # Recover a stopped install or removal even if the city is never opened.
        data_dir = info().get("data_dir")
        self.phone = (Phone(Path(data_dir).expanduser(), self.phone_request)
                      if isinstance(data_dir, str) and not demo else None)
        if isinstance(data_dir, str):
            recover_build(Path(data_dir).expanduser())
            listing(Path(data_dir).expanduser())
        self.tray = tray
        self.peer_uid = peer_uid
        files = static_files(static_dir)
        if demo:
            files = {name: (data.replace(b"<html ", b"<html data-demo ", 1)
                            if name.endswith(".html") else data, kind)
                     for name, (data, kind) in files.items()}
        self.version = versioned.files_digest({name: data for name, (data, _) in files.items()})
        self.files = {
            name: (versioned.versioned_page(name, data, files, self.version), kind)
            if name.endswith(".html") else (data, kind)
            for name, (data, kind) in files.items()}
        self.etags = static_etags(self.files)
        self.gzipped: dict[str, tuple[bytes, bytes] | None] = {}
        self._packing = {
            name: threading.Lock() for name in self.files
            if name.startswith(("universe/real", "universe/three-"))
            and os.path.splitext(name)[1].lower() in GZIP_SCENE_TYPES}
        self.assistant: Assistant | None = None
        """The memory assistant (`quotemem.agent.console.assist`); None without one."""
        self._shop_in_flight: asyncio.Task[MemoryMatch | None] | None = None
        """The shop's one read at a time; it goes on when its visitor stopped waiting."""
        self._shop_checker = ShopChecker()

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
        if not loopback_call(scope):
            await self._error(send, 404, "not_found", "Not found")
            return
        server = cast(tuple[str, int], scope["server"])
        path, method = cast(str, scope["path"]), cast(str, scope["method"])
        if self.in_demo and not path.startswith(f"{CONSOLE_ROOT}/"):
            await self._error(send, 404, "not_found", "Not found")
            return
        if path == CODE_ROUTE and asked_directly(scope):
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
        if path.startswith(API_ROOT):
            await self._api(scope, receive, send, path[len(API_ROOT):], method, host)
        else:
            await self._static(scope, send, path, method)

    async def phone_request(self, scope: Scope, receive: Receive, send: Send,
                            auth: PhoneAuth) -> None:
        """The TLS socket calls only this entry. Never dispatch a LAN path to the gateway.
        Only a paired phone is told the id of its request."""
        async def entered(scope: Scope, receive: Receive, send: Send) -> None:
            await self._phone_request(scope, receive, send, auth)

        await self.gateway.answer(entered, scope, receive, send, named=False)

    async def _phone_request(self, scope: Scope, receive: Receive, send: Send,
                             auth: PhoneAuth) -> None:
        phone = self.phone
        path, method = str(scope["path"]), str(scope["method"])
        origins = _header(scope, b"origin")
        client = cast(tuple[str, int] | None, scope.get("client"))
        if (phone is None or phone.auth is not auth or scope.get("scheme") != TLS_SCHEME
                or not client or not phone.admits(client[0])
                or _header(scope, b"host") != [phone.host.encode()]
                or not path.startswith("/console/")
                or scope.get("query_string") and not _look_switch(scope)
                or (origins or method == "POST") and origins != [f"https://{phone.host}".encode()]):
            await self._answer(send, 403, None, body=b"")
            return
        api = path.startswith(API_ROOT)
        route = path[len(API_ROOT):]
        if api and route == PAIR_API and method == "POST":
            if _header(scope, b"content-type") != [b"application/json"]:
                await self._answer(send, 403, None, body=b"")
                return
            body = json_object(await _read(receive, 512))
            agent = b"".join(_header(scope, b"user-agent")).decode("latin-1")
            signed = auth.redeem(body.get("code") if body else None, agent, client[0]) if (
                phone.auth is auth) else None
            if signed is None:
                await self._answer(send, 401, {"code": "pair_refused"})
                return
            phone.save()
            entrance(scope).named = True
            cookie, key = signed
            await self._answer(send, 200, {"key": key}, headers=[
                (b"content-type", b"application/json"),
                (b"set-cookie", f"{cookie_name(phone.settings.port)}={cookie}; Path=/console; "
                 f"Secure; HttpOnly; SameSite=Strict; Max-Age={PHONE_TTL}".encode())])
            return
        cookies = _cookie_sessions(scope, phone.settings.port)
        cookie = cookies[0] if len(cookies) == 1 else ""
        if api:
            keys = _header(scope, KEY_HEADER)
            key = keys[0].decode("latin-1") if len(keys) == 1 else ""
            device = auth.lookup(cookie, key)
            if device is None:
                await self._answer(send, 401, None, body=b"")
                return
            entrance(scope).named = True
            if PHONE_ROUTES.get(route) != method:
                await self._answer(send, 403, None, body=b"")
                return
            phone.seen(device)
            await self._as_device(auth, device, receive, send, lambda sent: self.gateway.deliver(
                scope, sent, lambda shown: self._api(
                    scope, receive, shown, route, method, phone.host, device=device)))
            return
        if method == "GET" and path == "/console/":
            await self._pair_page(send)
            return
        device = auth.lookup(cookie)
        if device is None:
            if method == "GET" and path == "/console/index.html":
                await self._pair_page(send)
            elif method == "GET" and path == UNIVERSE_PAGE:
                # A bookmark, or a page that reloads after its phone was removed.
                await self._answer(send, 302, None, body=b"",
                                   headers=[(b"location", b"/console/")])
            else:
                await self._answer(send, 401, None, body=b"")
            return
        entrance(scope).named = True
        auth.hold(device, _connection(receive))
        name = path.removeprefix("/console/")
        if not name.startswith(TWIN_ROOT):
            named = versioned.split(f"{name}index.html" if name.endswith("/") else name,
                                    self.version)
            if named is None or named[0] not in self.files or (
                    named[0].endswith(".html") and named[0] not in PHONE_PAGES):
                await self._answer(send, 403, None, body=b"")
                return
        await self._static(scope, send, path, method, device=device)

    async def _as_device(self, auth: PhoneAuth, device: Device, receive: Receive, send: Send,
                         serve: Callable[[Send], Coroutine[object, object, None]]) -> None:
        """Serve one paired request so that removing its device ends it at once
        (`PhoneAuth.remove`): its connection is aborted and the request cancelled, an
        assistant answer and its tool reads included. Without a connection to abort, the
        request ends with the empty 401, or with the end of a body already begun."""
        started = complete = False

        async def sending(message: Message) -> None:
            nonlocal started, complete
            if message["type"] == "http.response.start":
                started = True
            elif message["type"] == "http.response.body" and not message.get("more_body"):
                complete = True
            await send(message)

        task = asyncio.create_task(serve(sending))
        connection = _connection(receive)
        auth.hold(device, task, connection)
        try:
            await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if not task.cancelled() or current is not None and current.cancelling():
                raise
        if not task.cancelled():
            return
        if connection is not None and connection.is_closing():
            # Return once the server has seen the abort, so it reports no unfinished answer.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(1):
                    while (await receive())["type"] != "http.disconnect":
                        pass
        elif not started:
            await self._answer(send, 401, None, body=b"")
        elif not complete:
            await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _pair_page(self, send: Send) -> None:
        nonce = secrets.token_hex(16)
        data = (STATIC_DIR.parent / "pair.html").read_bytes().replace(
            b"__NONCE__", nonce.encode())
        policy = CSP.replace("script-src 'self'", f"script-src 'nonce-{nonce}'").replace(
            "style-src 'self'", f"style-src 'nonce-{nonce}'")
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store"),
            *_with(SECURITY_HEADERS, content_security_policy=policy)]})
        await send({"type": "http.response.body", "body": data})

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
        request = json_object(body) if body else ({} if body == b"" else None)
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

    def _data_dir(self) -> Path:
        return Path(str(self.info()["data_dir"])).expanduser()

    async def _twin(self, scope: Scope, send: Send, name: str, method: str,
                    device: Device | None) -> None:
        port = cast(tuple[str, int], scope["server"])[1]
        place, _, path = name.partition("/")
        if device is None and not any(
                self.auth.signed_in(cookie) for cookie in _cookie_sessions(scope, port)):
            await self._error(send, 404, "not_found", "Not found")
            return
        pack = await asyncio.to_thread(lookup, self._data_dir(), place)
        if pack is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        try:
            data, digest = await asyncio.to_thread(asset, self._data_dir(), pack, path)
        except (OSError, ValueError):
            await self._error(send, 404, "not_found", "Not found")
            return
        etag = f'"{pack.sha256}-{digest}"'.encode("ascii")
        cache = b"private, no-cache" if pack.url else b"private, no-store"
        headers = [(b"etag", etag), (b"cache-control", cache),
                   (b"vary", b"Cookie"), *SECURITY_HEADERS]
        unchanged = _not_modified(scope, etag)
        if not unchanged:
            mime = ("text/plain; charset=utf-8" if path == "ATTRIBUTION.md"
                    else MIME_TYPES[Path(path).suffix])
            headers.extend([(b"content-type", mime.encode("ascii")),
                            (b"content-length", str(len(data)).encode())])
        await send({"type": "http.response.start", "status": 304 if unchanged else 200,
                    "headers": headers})
        await send({"type": "http.response.body",
                    "body": b"" if unchanged or method == "HEAD" else data})

    def _gzip(self, name: str) -> tuple[bytes, bytes] | None:
        """A scene file's gzip bytes and their ETag, or None when they are not smaller. Only the
        3D view asks for these files, so each is packed at its first request, not at the start,
        and kept; a request for the same file meanwhile waits for it."""
        with self._packing[name]:
            if name not in self.gzipped:
                data = self.files[name][0]
                packed = gzip.compress(data, compresslevel=6, mtime=0)
                tag = hashlib.sha256(packed).hexdigest()
                self.gzipped[name] = (packed, f'"{tag}"'.encode("ascii")) if (
                    len(packed) < len(data)) else None
            return self.gzipped[name]

    async def _static(self, scope: Scope, send: Send, path: str, method: str, *,
                      device: Device | None = None) -> None:
        if method not in ("GET", "HEAD"):
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        if path == CONSOLE_ROOT:
            await self._answer(send, 302, None, body=b"", headers=[(b"location", b"/console/")])
            return
        name = path[len(CONSOLE_ROOT) + 1:]
        if name.startswith(TWIN_ROOT):
            await self._twin(scope, send, name[len(TWIN_ROOT):], method, device)
            return
        if f"{name}/index.html" in self.files:
            # A page folder named without its slash: its relative links need the slash.
            await self._answer(send, 302, None, body=b"", headers=[
                (b"location", f"{CONSOLE_ROOT}/{name}/".encode("ascii"))])
            return
        if name == "" or name.endswith("/"):
            name += "index.html"
        named = versioned.split(name, self.version)
        found = None if named is None else self.files.get(named[0])
        if named is None or found is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        name, kept = named
        cache = (versioned.IMMUTABLE if kept else "no-store" if name in NO_STORE_FILES
                 else "no-cache").encode("ascii")
        data, kind = found
        etag = self.etags.get(name)
        encoding: list[tuple[bytes, bytes]] = []
        packed = self.gzipped.get(name)
        if name in self._packing and name not in self.gzipped:
            packed = await asyncio.to_thread(self._gzip, name)
        if packed is not None:
            encoding.append((b"vary", b"Accept-Encoding"))
            if _accepts_gzip(scope):
                data, etag = packed
                encoding.append((b"content-encoding", b"gzip"))
        if etag is not None and _not_modified(scope, etag):
            await send({"type": "http.response.start", "status": 304, "headers": [
                (b"etag", etag), (b"cache-control", cache),
                *encoding, *FILE_HEADERS.get(name, SECURITY_HEADERS)]})
            await send({"type": "http.response.body", "body": b""})
            return
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", kind.encode("ascii")),
            (b"content-length", str(len(data)).encode()),
            (b"cache-control", cache),
            *([(b"etag", etag)] if etag is not None else []),
            *encoding,
            *FILE_HEADERS.get(name, SECURITY_HEADERS),
        ]})
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else data})

    # API --------------------------------------------------------------------------
    async def _api(self, scope: Scope, receive: Receive, send: Send, route: str,
                   method: str, host: str, *, device: Device | None = None) -> None:
        wanted = API_ROUTES.get(route)
        if wanted is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        if method != wanted and not (route in (PLACES_API, "demo") and method == "POST"):
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        port = cast(tuple[str, int], scope["server"])[1]
        sessions = _cookie_sessions(scope, port)
        if route == "session":
            await self._session(scope, receive, send)
            return
        if route == REOPEN_API:
            await self._reopen(scope, receive, send)
            return
        if route == "logout":
            for session in sessions:
                self.auth.drop(session)
            await self._answer(send, 200, {"ok": True}, headers=[
                (b"content-type", b"application/json"),
                (b"set-cookie", f"{cookie_name(port)}=; Path={CONSOLE_ROOT}; HttpOnly; "
                                "SameSite=Strict; Max-Age=0".encode("ascii"))])
            return
        keys = _header(scope, KEY_HEADER)
        key = keys[0].decode("latin-1") if len(keys) == 1 else None
        if route == PAIR_API:
            await self._answer(send, 404, None, body=b"")
            return
        if device is None and not any(self.auth.session_ok(session, key) for session in sessions):
            await self._error(send, 401, "console_session_required",
                              "Open QuoteMem from the tray icon, or run `quotemem open`")
            return
        if self.in_demo and route.startswith("cloud/"):
            from quotemem.agent.demo_control import DEMO_BACKUP

            await self._error(send, 404, "demo_backup", DEMO_BACKUP)
            return
        if self.in_demo and (route.startswith(("import/", REMOVAL_API))
                             or route in {PHONE_API, SETTINGS_API, "imports", "providers",
                                          "delete-user", "tray"}):
            await self._error(send, 404, "not_found", "Not found")
            return
        if route == "demo" and (self.demo is None or device is not None):
            await self._error(send, 404, "not_found", "Not found")
            return
        if self.gateway.state.opening_refusal:
            await self._answer(send, 503, self.gateway.state.opening_refusal)
            return
        if method == "GET":
            if route == "demo" and self.demo is not None:
                await self._answer(send, 200, await asyncio.to_thread(self.demo.status))
                return
            if device is not None and route == "assist/status":
                await self._answer(send, 200, {"available": bool(
                    self.assistant and self.assistant.status()["available"])})
                return
            if route.startswith("cloud/"):
                await self._cloud(send, route, {})
                return
            await self._read_route(scope, send, route)
            return
        if not _json_body(scope):
            await self._error(send, 403, "console_csrf", "Send Content-Type: application/json")
            return
        body = await _read(receive, BODY_LIMITS.get(route, MAX_BODY))
        if body is None:
            await self._error(send, 413, "payload_too_large", "The request body is too large")
            return
        review = route in REVIEW_ROUTES
        request = _review_body(body, route) if review else json_object(body)
        if request is None:
            message = "Invalid review request" if review else "The body is one JSON object"
            await self._error(send, 400, "invalid_request", message)
            return
        if route == "demo" and self.demo is not None:
            await self._answer(send, *await asyncio.to_thread(self.demo.act, request))
            return
        if self.in_demo and self.demo and self.demo.needs_chat(route, request):
            await self._error(send, 409, "chat_required", "Set up a chat model in demo mode")
            return
        if route == PHONE_API:
            if self.phone is None:
                await self._answer(send, 404, None)
                return
            locked = self.gateway.locked()
            if locked is not None and request.get("action") != PhoneAction.STATUS:
                await self._error(send, 409, "settings_locked", locked)
                return
            try:
                result = await self.phone.manage(request)
            except (OSError, QuoteMemError, ValueError) as error:
                service_log.hidden(error)
                await self._error(send, 409, "phone_unavailable", "Phone access unavailable")
                return
            await self._answer(send, 200, result)
            return
        if device is not None:
            phone = self.phone
            if (not phone or not phone.auth
                    or not any(d is device for d in phone.auth.devices)):
                await self._answer(send, 401, None, body=b"")
                return
            if route == "add-review" and request.get("action") != DROP_ACTION:
                await self._answer(send, 403, None, body=b"")
                return
            if route in ASSIST_ROUTES:
                wait = device.wait(phone.auth.clock())
                if wait:
                    await self._answer(send, 429, {"code": "phone_wait", "seconds": wait},
                                       headers=[(b"content-type", b"application/json"),
                                                (b"retry-after", str(wait).encode())])
                    return
                phone.save()
        if route in ASSIST_ROUTES:
            await self._assist(scope, receive, send, request, stream=ASSIST_ROUTES[route])
            return
        await self._write_route(scope, send, route, request, host, key)

    async def _other_user(self, scope: Scope, send: Send) -> bool:
        """Refuse (403 ``console_other_user``) a connection another user of this computer
        opened, where the system names its owner (`peer`); True when refused.

        The connection is the socket's: no header of the request can name another one."""
        client = cast(tuple[str, int], scope.get(PEER_SCOPE) or scope["client"])
        server = cast(tuple[str, int], scope["server"])
        owner = await asyncio.to_thread(self.peer_uid, (client[0], client[1]),
                                        (server[0], server[1]))
        if owner is None or owner == os.geteuid():
            return False
        await self._error(send, 403, "console_other_user",
                          "This connection belongs to another user of this computer")
        return True

    async def _session(self, scope: Scope, receive: Receive, send: Send) -> None:
        server = cast(tuple[str, int], scope["server"])
        # A refused connection leaves the code valid: this service's own user can still trade it.
        if await self._other_user(scope, send):
            return
        body = await _read(receive, MAX_BODY)
        request = json_object(body) if body is not None else None
        code = None if request is None else request.get("code")
        signed = self.auth.redeem(code)
        if signed is None:
            tray = await self._tray_call(None)
            await self._answer(send, 401, {
                "code": "console_code_invalid",
                "message": "This sign-in link was used or has expired; open QuoteMem again",
                "reopen": tray["visible"] is True and self.auth.stale(code)})
            return
        session, key = signed
        await self._answer(send, 200, {"ok": True, "key": key}, headers=[
            (b"content-type", b"application/json"),
            (b"set-cookie", f"{cookie_name(server[1])}={session}; Path={CONSOLE_ROOT}; HttpOnly; "
                            f"SameSite=Strict; Max-Age={SESSION_TTL_MS // 1000}"
                            .encode("ascii"))])

    async def _reopen(self, scope: Scope, receive: Receive, send: Send) -> None:
        """``POST /console/api/reopen``: a stale link's page asks for a fresh sign-in.

        Only the tray icon opens it: the service's child process, of the service's own user,
        told over its standard input, never over a network. The new code goes into the new
        window's address only; this answer holds none."""
        if await self._other_user(scope, send):
            return
        if not _json_body(scope):
            await self._error(send, 403, "console_csrf", "Send Content-Type: application/json")
            return
        body = await _read(receive, MAX_BODY)
        request = json_object(body) if body is not None else None
        code = None if request is None else request.get("code")
        tray = self.tray
        shown = (await self._tray_call(None))["visible"] is True
        granted: Reopen | None = (self.auth.reopen(code) if shown and tray is not None
                                  else None)
        if granted is not None and granted.wait_ms:
            seconds = str(-(-granted.wait_ms // 1000))
            await self._answer(send, 429, {
                "code": "console_reopen_wait", "message": "Wait a moment and try again"},
                headers=[(b"content-type", b"application/json"),
                         (b"retry-after", seconds.encode("ascii"))])
            return
        opened = False
        if granted is not None and tray is not None:
            try:
                opened = await asyncio.to_thread(tray.open_console, granted.section)
            except Exception as error:  # noqa: BLE001 - the tray never fails the console
                service_log.hidden(error)
                opened = False
        if not opened:
            await self._error(send, 409, "console_reopen_unavailable",
                              "Open QuoteMem from the tray icon, or run `quotemem open`")
            return
        await self._answer(send, 200, {"ok": True})

    async def _read_route(self, scope: Scope, send: Send, route: str) -> None:
        now = self.tracker.now_ms()
        if route == PLACES_API:
            build = self.builds.status()
            rows = await asyncio.to_thread(listing, self._data_dir())
            await self._answer(send, 200, dict(rows, build=build))
        elif route == "overview":
            document = await self.gateway.status_document()
            store = self.gateway.store
            computer = cast(int, document["computer_ms"])
            if store is not None and store.open and cast(int, document["now_ms"]) > computer:
                with contextlib.suppress(QuoteMemError):
                    document["after_write"] = await asyncio.to_thread(store.note_order, computer)
            facts = dict(self.info())
            host = _header(scope, b"host")[0].decode("latin-1").lower()
            facts["url"] = f"http://{host}/console/"
            document["console"] = {name: facts.get(name) for name in INFO_FIELDS}
            document["clients"] = await asyncio.to_thread(self.tracker.summary)
            document["tray"] = await self._tray_call(None)
            document["update"] = await asyncio.to_thread(
                update_view.status, notify=_header(scope, b"x-quotemem-notices") == [b"1"])
            await self._answer(send, 200, document)
        elif route == "clients":
            clients = await asyncio.to_thread(self.tracker.clients)
            await self._answer(send, 200, {"now_ms": now, "active_window_ms": ACTIVE_WINDOW_MS,
                                           "clients": clients})
        elif route == "providers":
            if (models := self.gateway.models) is None:
                await self._error(send, 404, "not_found", "Not found")
                return
            await self._answer(send, 200, await asyncio.to_thread(models.view))
        elif route == "report":
            text = await asyncio.to_thread(service_log.report, self._data_dir())
            await self._answer(send, 200, {"name": service_log.report_name(), "text": text})
        elif route == "faults":
            try:
                faults = await asyncio.to_thread(service_log.faults, self._data_dir())
            except OSError as error:
                service_log.hidden(error)
                faults = None
            await self._answer(send, 200, {"faults": faults})
        elif route == "imports":
            await self._import(send, "status", {})
        elif route == "assist/status":
            await self._answer(send, 200, self.assistant.status() if self.assistant is not None
                               else {"available": False, "model": None, "host": None,
                                     "reason": "no_provider"})
        elif route == "activity":
            query = parse_qs(cast(bytes, scope.get("query_string", b"")).decode("latin-1"))
            after, limit = _integer(query, "after", 0), _integer(query, "limit", 100)
            if after is None or limit is None or after < 0 or not 1 <= limit <= MAX_ACTIVITY:
                await self._error(send, 400, "invalid_request",
                                  f"after is a sequence number, limit 1 to {MAX_ACTIVITY}")
                return
            await self._answer(send, 200, await asyncio.to_thread(
                self.tracker.events, after, limit))
        else:
            await self._users(scope, send)

    async def _users(self, scope: Scope, send: Send) -> None:
        store, default = self.gateway.store, self.gateway.default_user_id
        owner(scope).user_id = default  # The user the page opens on; each row names its own.
        if store is None or self.gateway.inner is None or not store.open:
            await self._error(send, 503, "service_unhealthy", "The store is not open",
                              [(b"retry-after", b"5")])
            return

        def listing() -> list[dict[str, object]]:
            known = store.users()
            # Pending notes for the configured default still need its erase count.
            if default not in known and (count := store.erasures(default)):
                known[default] = count
            first = [default] if default in known else []
            # The label is masked for display. The id still addresses the user's memories.
            # A write from before an erasure is refused by `_add`.
            return [
                {"user_id": user, "label": user if (name := dataset_name(user)) is None else name,
                 "default": user == default, "erased": known[user],
                 **({} if name is None else
                    {"dataset": name, "count_mark": store.count_mark(user)})}
                for user in [*first, *(user for user in known if user != default)]]

        try:
            users = await asyncio.to_thread(listing)
            demo = (await asyncio.to_thread(self.demo.status)
                    if self.demo and scope.get("scheme") != "https" else None)
        except QuoteMemError as error:
            await self._error(send, 503, error.code, "The store cannot list its users",
                              [(b"retry-after", b"5")])
            return
        settings = self.gateway.settings
        await self._answer(send, 200, {"default_user_id": default,
                                       **({"demo": demo} if demo else {}),
                                       # All that a phone gets of the settings: when to read again.
                                       "revision": settings.now().revision if settings else 0,
                                       "multi_user": self.gateway.main_user is None,
                                       "users": users})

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
            session_key=session_key, locked=self.gateway.locked())
        await self._answer(send, status, document,
                           headers=[(b"content-type", b"application/json"), *headers])

    async def _import(self, send: Send, action: str, request: dict[str, object]) -> None:
        """``imports`` and ``import/<action>``: the past-history import
        (``quotemem.agent.import_routes``); 404 without one."""
        imports = self.gateway.imports
        if imports is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        if action == "preview":
            try:
                self.gateway.check_user(request.get("user_id"))
            except QuoteMemError as error:
                await self._error(send, 400, error.code, in_words(error))
                return
        status, document = await asyncio.to_thread(import_answer, imports, action, request)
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
        if route.startswith(REMOVAL_API):
            removal = self.gateway.removal
            if removal is None:
                await self._error(send, 404, "not_found", "Not found")
                return
            await self._answer(send, *await asyncio.to_thread(
                removal_answer, removal, route[len(REMOVAL_API):], request,
                self.gateway.locked()))
            return
        if route.startswith(place_model_routes.LIST_ROUTE[:-1]):
            await self._place_models(scope, send, route, request)
            return
        if route == PLACES_API:
            action, name = request.get("action"), request.get("place")
            if BUILD in request and action != BUILD:
                await self._answer(send, 400, dict(code="invalid_request", field="action"))
                return
            if action == BUILD:
                status, result = await asyncio.to_thread(self.builds.start, self._data_dir(),
                                                         request)
                await self._answer(send, status, result)
                return
            if action == Action.CANCEL and name == BUILD and len(request) == 2:
                await self._answer(send, *self.builds.cancel())
                return
            pack = (await asyncio.to_thread(lookup, self._data_dir(), name)
                    if isinstance(name, str) else None)
            if (len(request) != 2 or not isinstance(action, str) or action not in Action
                    or name != WATERFRONT["id"] and
                    (pack is None or not pack.url and action != Action.REMOVE)):
                await self._error(send, 400, "invalid_request", "Unknown place or action")
            elif pack is None or pack.bundled:
                await self._error(send, 409, "built_in", "This place comes with QuoteMem")
            else:
                place = Place(self._data_dir(), pack)
                if action == Action.INSTALL:
                    await self._answer(send, *await asyncio.to_thread(install, place))
                else:
                    if (action == Action.REMOVE and isinstance(name, str)
                            and name != WATERFRONT["id"]):
                        # The models first: a removal cut short leaves no model of a place
                        # that is gone (the service's sweep finishes either half).
                        await self._remove_place_models(name)
                    await self._answer(send, 200, await asyncio.to_thread(place.change, action))
            return
        locked = self.gateway.locked()
        if route in CHANGING and locked is not None:
            await self._error(send, 409, "settings_locked", locked)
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
        if route == NEIGHBOURHOOD_API:
            # One memory's neighbourhood: the gateway checks the body and answers 400 or 404.
            await self._relay(scope, send, "/memory/neighbourhood",
                              {**request, "schema_version": 1})
            return

        if route == SETTINGS_API:
            await self._answer(send, *await self.gateway.change_setting(request))
            return
        if route in PHOTO_ROUTES:
            await self._photos(scope, send, route, request)
            return
        user = request.get("user_id")
        memory = request.get("memory_id")
        if not isinstance(user, str) or not user:
            await self._error(send, 400, "invalid_request", "user_id is required")
            return
        try:
            self.gateway.check_user(user)
        except QuoteMemError as error:
            await self._error(send, 400, error.code, in_words(error))
            return
        if route == "people":
            await self._person(scope, send, user, request)
            return
        if route == "shop":
            await self._shop(scope, send, user, request)
            return
        if route == "history" or route == "provenance":
            item = request.get("item")
            answer = None
            if route == "history":
                if isinstance(memory, str):
                    answer = await self._proxy(scope, "/memory/history", {
                        "schema_version": 3, "user_id": user, "memory_id": memory})
            elif memory is None and item is not None:
                # An Add item that wrote no memory (`_item_provenance`).
                await self._item_provenance(scope, send, user, item)
                return
            elif isinstance(memory, str):
                answer = await self._proxy(scope, "/memory/provenance", {
                    "schema_version": 2, "user_id": user,
                    "target": {"kind": "memory", "memory_id": memory}})
            if answer is None:
                await self._error(send, 400, "invalid_request", "memory_id is required")
                return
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
        elif route in REVIEW_ROUTES:
            await self._relay(scope, send, REVIEW_ROUTES[route], request)
        elif route == "forget/prepare":
            await self._prepare(scope, send, user, request)
        elif (route == FORGET_CONFIRM_API and request.get("progress") is not None
              and request.get("confirmation") is None):
            await self._relay(scope, send, "/memory/forget/read", {
                "schema_version": 1, "user_id": user, "client_session_id": CONSOLE_CLIENT,
                "turn_key": "progress", "text": "", "progress": request["progress"]})
        elif route == FORGET_CONFIRM_API:
            confirmation = request.get("confirmation")
            if not isinstance(confirmation, dict) or cast(
                    dict[str, object], confirmation).get("user_id") != user:
                await self._error(send, 400, "invalid_request",
                                  "Send the prepare's confirmation of this user unchanged")
                return
            await self._relay(scope, send, "/memory/forget/confirm",
                              cast(dict[str, object], confirmation))
        elif route == "delete-user":
            await self._relay(scope, send, "/agent/admin/delete-user", {
                "user_id": user, "confirm": request.get("confirm")})

    async def _assist(self, scope: Scope, receive: Receive, send: Send,
                      request: dict[str, object], *, stream: bool) -> None:
        """``assist`` and ``assist/stream``: one question to the memory assistant
        (`quotemem.agent.console.assist`); its reads run through the gateway as the console.
        The stream sends ``data: <json>`` events and a keepalive comment every
        `KEEPALIVE_SECONDS`; a client that leaves cancels the question. The Activity event
        (``/console/assist``) holds no question or answer text."""
        assistant = self.assistant
        try:
            question = await asyncio.to_thread(parse_question, request)
        except AssistFailure as failure:
            await self._error(send, failure.status, failure.code, failure.message)
            return
        if assistant is None or not assistant.status()["available"]:
            await self._error(send, 409, "assistant_unavailable",
                              "Configure a chat provider in Settings first")
            return
        owner(scope).user_id = question.user_id
        talk = assistant.conversation()
        reads = self._provider_reads(scope, question.user_id, talk)

        call = self.tracker.begin(CONSOLE_CLIENT, None, ASSIST_ROUTE, user_id=question.user_id)
        status = 200
        try:
            if stream:
                status = await self._assist_stream(receive, send, assistant, question, reads,
                                                   talk)
                return
            try:
                answer = await assistant.answer(question, reads, talk=talk)
            except AssistFailure as failure:
                service_log.hidden(failure)
                status = failure.status
                await self._error(send, failure.status, failure.code, failure.message)
                return
            await self._answer(send, 200, answer)
        finally:
            self.tracker.end(call, status)

    async def _assist_stream(self, receive: Receive, send: Send, assistant: Assistant,
                             question: Question, reads: Reads, talk: Conversation) -> int:
        """Stream one question's events; the status its Activity event records."""
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        outcome = [200]

        async def emit(event: dict[str, object]) -> None:
            await queue.put(b"data: " + json.dumps(event, ensure_ascii=False).encode(
                "utf-8") + b"\n\n")

        async def work() -> None:
            try:
                await emit({"type": "start", "model": assistant.status()["model"]})
                try:
                    answer = await assistant.answer(question, reads, emit, talk)
                except AssistFailure as failure:
                    service_log.hidden(failure)
                    outcome[0] = failure.status
                    await emit({"type": "error", "code": failure.code,
                                "message": failure.message})
                    return
                await emit({"type": "answer", "text": answer["answer"]})
                await emit({"type": "done", **{key: value for key, value in answer.items()
                                               if key != "answer"}})
            finally:
                await queue.put(None)

        async def gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"text/event-stream; charset=utf-8"),
            (b"cache-control", b"no-store"), (b"x-accel-buffering", b"no"),
            *SECURITY_HEADERS]})
        worker = asyncio.create_task(work())
        leaving = asyncio.create_task(gone())
        try:
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, leaving}, timeout=KEEPALIVE_SECONDS,
                                             return_when=asyncio.FIRST_COMPLETED)
                if leaving in done:
                    getter.cancel()
                    worker.cancel()
                    return 499
                if getter not in done:
                    getter.cancel()
                    await send({"type": "http.response.body", "body": b": keepalive\n\n",
                                "more_body": True})
                    continue
                item = getter.result()
                if item is None:
                    break
                await send({"type": "http.response.body", "body": item, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return outcome[0]
        finally:
            leaving.cancel()
            if not worker.done():
                worker.cancel()

    async def _person(self, scope: Scope, send: Send, user: str,
                      request: dict[str, object]) -> None:
        """Keep the selected dataset, its media and its forgets in the same turn."""
        user = self.gateway.user_of(user)
        owner(scope).user_id = user
        store, photos = self.gateway.store, self.photos
        if store is None or self.gateway.inner is None or not store.open:
            await self._error(send, 503, "service_unhealthy", "The store is not open")
            return
        body = {k: v for k, v in request.items() if k != "user_id"}

        def apply() -> str:
            if photos is None:
                return store.change_person(user, body)
            return photos.change_person(user, store, body, lambda: store.change_person(user, body))

        async def operate() -> dict[str, object]:
            return {"entity_id": await asyncio.to_thread(apply)}

        try:
            answer = await self.gateway.photo_forgets.fenced(user, operate, photo_write=True)
        except (QuoteMemError, PhotoError) as error:
            status = {"invalid_request": 400, "scope_denied": 409, "operation_conflict": 409,
                      "photo_changed": 409}.get(error.code, 503)
            message = ("This person is no longer available. The change cannot be undone."
                       if body.get("op") == "undo" and error.code == "scope_denied"
                       else in_words(error))
            await self._error(send, status, error.code, message,
                              [(b"retry-after", b"1")] if status == 503 else None)
            return
        except sqlite3.Error as error:
            service_log.hidden(error)
            await self._error(send, 503, "photos_settling", "Check the photos and try again")
            return
        await self._answer(send, 200, answer)

    def _provider_reads(self, scope: Scope, user_id: str, talk: Conversation) -> Reads:
        """Gateway reads projected for the configured model provider (`provider_read`)."""
        async def reads(route: str, body: Mapping[str, object]) -> tuple[int, object]:
            status, _headers, raw = await self._proxy(
                scope, route, cast(dict[str, object], talk.restored(dict(body))))
            try:
                document = cast(object, json.loads(raw))
            except (ValueError, RecursionError):
                return status, None
            return status, await asyncio.to_thread(
                provider_read, document, route, self.gateway.privacy.now().leaving(),
                user_id, talk)

        return reads

    def _shop_model(self) -> str | None:
        """The label of the chat model that can look over the picks; None without one."""
        assistant = self.assistant
        if assistant is None or assistant.routes is None or not assistant.status()["available"]:
            return None
        if self.in_demo and self.demo and not self.demo.routes.chat.api_key:
            return None
        return assistant.routes.model_label(assistant.routes.chat.model)

    async def _shop(self, scope: Scope, send: Send, user: str,
                    request: dict[str, object]) -> None:
        """The shop's pieces, those the user's memories speak for (``shop.picks``, or checked
        by the configured chat model when ``check`` is true), for everybody or the one person
        ``for``, and whom the memories know (``shop.people``).

        Always 200: with nothing to read or ask now, or ``picks`` false, it is an ordinary
        shop (``ready`` off). A slow provider goes on after the answer, and the next visit
        finds its vectors. Any failure of the chat check leaves the strict answer, read again
        when the memories changed meanwhile."""
        whom = request.get("for")
        wanted = request.get("picks", True)
        check = request.get("check", False)
        if (not set(request) <= {"user_id", "for", "picks", "check"}
                or not (whom is None or isinstance(whom, str) and whom)
                or not isinstance(wanted, bool) or not isinstance(check, bool)):
            await self._error(send, 400, "invalid_request",
                              "for is an id from the memories, and picks and check true or false")
            return
        user = self.gateway.user_of(user)
        owner(scope).user_id = user
        store = self.gateway.store
        model = self._shop_model()

        def read_match() -> MemoryMatch | None:
            if store is None:
                raise QuoteMemError("service_unhealthy", "The store is not open")
            return store.match(user, shop_catalogue.texts())

        def strict(match: MemoryMatch | None) -> dict[str, object]:
            return {"picks": [], "people": []} if match is None else {
                "picks": shop.picks(match, whom), "people": shop.people(match)}

        answer: dict[str, object] = {
            "pieces": shop_catalogue.pieces(), "picks": [], "people": [], "ready": "off",
            **({"model": model} if model is not None else {}),
        }
        async def matched() -> MemoryMatch | None:
            while (running := self._shop_in_flight) is not None:
                await asyncio.gather(asyncio.shield(running), return_exceptions=True)

            def clear(done: asyncio.Task[MemoryMatch | None]) -> None:
                self._shop_in_flight = None
                if not done.cancelled():
                    done.exception()

            task = self._shop_in_flight = asyncio.create_task(asyncio.to_thread(read_match))
            task.add_done_callback(clear)
            return await asyncio.shield(task)

        if wanted:
            deadline = asyncio.get_running_loop().time() + shop.WAIT_SECONDS
            assistant = self.assistant
            try:
                async with asyncio.timeout_at(deadline):
                    match = await matched()
                    answer |= {**strict(match), "ready": "meaning"}
                    if check and model is not None and assistant is not None:
                        outcome, picks = ("checked", []) if match is None else (
                            await self._shop_checker.check(
                                assistant, user, match, whom,
                                lambda talk: self._provider_reads(scope, user, talk),
                                timeout_s=deadline - asyncio.get_running_loop().time()))
                        if outcome == "changed":
                            answer |= strict(await matched())
                        elif outcome == "checked":
                            answer |= {"picks": picks, "ready": "checked"}
            except (QuoteMemError, TimeoutError) as error:
                service_log.hidden(error)
        await self._answer(send, 200, answer)

    async def _photos(self, scope: Scope, send: Send, route: str, request: dict[str, object],
                      ) -> None:
        """Memory attachments and subject photos (``agent.photos``): the photos of
        the user's live subjects, one photo's picture, an upload, a removal, keeping a
        photo after a forget, or confirming a person's permission again. Every read settles
        the user at the live subjects it reads and serves nothing until the photos are
        settled at the user's current forget mark."""
        photos, store = self.photos, self.gateway.store
        if photos is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        run, one, changes = PHOTO_ROUTES[route]
        user, subject = request.get("user_id"), request.get("subject_id")
        if not isinstance(user, str) or not user or one and (
                not isinstance(subject, str) or not subject):
            await self._error(send, 400, "invalid_request",
                              "user_id is required, and subject_id for one photo")
            return
        try:
            self.gateway.check_user(user)
        except QuoteMemError as error:
            await self._error(send, 400, error.code, in_words(error))
            return
        user = self.gateway.user_of(user)
        owner(scope).user_id = user
        if store is None or self.gateway.inner is None or not store.open:
            await self._error(send, 503, "service_unhealthy", "The store is not open",
                              [(b"retry-after", b"5")])
            return

        async def operate() -> dict[str, object]:
            return await asyncio.to_thread(cast(PhotoCall, run), photos, store, user,
                                           cast(str, subject), request)

        try:
            if changes:
                answer = await self.gateway.photo_forgets.fenced(user, operate, photo_write=True)
            else:
                answer = await operate()
        except sqlite3.Error as error:
            service_log.hidden(error)
            await self._error(send, 503, "photos_settling", "Try the photos again",
                              [(b"retry-after", b"1")])
            return
        except (QuoteMemError, PhotoError) as error:
            service_log.hidden(error)
            status = PHOTO_ERRORS.get(error.code, 503)
            await self._error(send, status, error.code, in_words(error),
                              [(b"retry-after", b"1")] if status == 503 else None)
            return
        await self._answer(send, 200, answer)

    async def _remove_place_models(self, place: str) -> None:
        """A removed place takes its models, their photos and jobs with it."""
        models = self.gateway.place_models
        if models is not None:
            removed = await asyncio.to_thread(models.remove_place, place)
            service_log.work(service_log.Place.PLACE_MODELS_SWEEP, done=removed["models"])

    async def _place_models(self, scope: Scope, send: Send, route: str,
                            request: dict[str, object]) -> None:
        """Place models from photos (``agent.place_models.routes``)."""
        models = self.gateway.place_models
        if models is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        named = request.get("user_id")
        if route.startswith(place_model_routes.ENGINE_ROUTE):
            named = None  # the engine is the computer's, not a user's
        elif not isinstance(named, str) or not named:
            await self._error(send, 400, "invalid_request", "user_id is required")
            return
        if named is not None:
            try:
                self.gateway.check_user(named)
            except QuoteMemError as error:
                await self._error(send, 400, error.code, in_words(error))
                return
        user = self.gateway.user_of(named)
        owner(scope).user_id = user
        try:
            if route == place_model_routes.GLB_ROUTE:
                await self._place_model_glb(scope, send, models, user, request)
                return
            answer = await asyncio.to_thread(place_model_routes.ROUTES[route], models, user,
                                             request)
        except VaultError as error:
            await self._place_model_error(send, error)
            return
        except (OSError, sqlite3.Error) as error:
            service_log.hidden(error)
            await self._place_model_error(send, VaultError(
                "store_unavailable", "The place models cannot be read now"))
            return
        await self._answer(send, 202 if route in place_model_routes.ACCEPTED else 200, answer)

    async def _place_model_error(self, send: Send, error: VaultError) -> None:
        service_log.hidden(error)
        status = place_model_routes.ERROR_STATUS.get(error.code, 503)
        headers = [(b"retry-after", b"1")] if status == 503 else []
        await self._answer(send, status, place_model_routes.error_body(error),
                           headers=[(b"content-type", b"application/json"), *headers])

    async def _place_model_glb(self, scope: Scope, send: Send, models: PlaceModels,
                               user: str, request: dict[str, object]) -> None:
        model = request.get("model_id")
        if not isinstance(model, str) or not model:
            raise VaultError("invalid_request", "model_id is required")
        data, rev = await asyncio.to_thread(models.glb, user, model)
        etag = f'"{model}-{rev}"'.encode("ascii")
        if _not_modified(scope, etag):
            await self._answer(send, 304, None, body=b"", headers=[(b"etag", etag)])
            return
        await self._answer(send, 200, None, body=data, headers=[
            (b"content-type", b"model/gltf-binary"), (b"etag", etag)])

    async def _add(self, scope: Scope, send: Send, user: str,
                   request: dict[str, object]) -> None:
        """Send one note or diary entry as an Add.

        A page names the ``request_id`` and, for a note, its ``timestamp``: the same call
        again is then the same Add. It is answered 202 as soon as its words are saved, and
        the call that finds it finished reads its result. A call without a ``request_id``
        is an Add of its own and waits for the result.

        ``erased`` is how often the page last read that the user was erased (`_users`). Words
        written before an erasure this page did not see are answered ``deleted`` and not taken,
        as an Add the erasure met is.
        """
        text, session = request.get("text"), request.get("session_id")
        offset, identity = request.get("utc_offset_minutes"), request.get("request_id")
        said_at, erased = request.get("timestamp"), request.get("erased")
        if not isinstance(text, str) or not text.strip() or not all(
                value is None or isinstance(value, str) and value
                for value in (session, identity)) or not (
                offset is None or valid_utc_offset(offset)) or not (
                erased is None or type(erased) is int):
            await self._error(send, 400, "invalid_request",
                              "text is required; session_id, request_id, timestamp, "
                              "utc_offset_minutes and erased are optional")
            return
        store = self.gateway.store
        if erased is not None and store is not None:
            try:
                now = await asyncio.to_thread(store.erasures, user)
            except QuoteMemError as error:
                await self._error(send, 503, error.code, "The store is not open",
                                  [(b"retry-after", b"5")])
                return
            if erased != now:
                receipt, report = deleted_report({
                    "success": True, "status": "completed", "user_id": user,
                    "request_id": identity, "outcome": {}})
                await self._answer(send, 200, {**receipt, "agent": report})
                return
        named = {} if identity is None else {"request_id": identity}
        note = identity or f"console-{uuid4().hex}"
        if "diary_date" in request:
            day = request["diary_date"]
            try:
                entry = date.fromisoformat(day) if isinstance(day, str) else None
            except ValueError:
                entry = None
            if (entry is None or entry.isoformat() != day or session is not None
                    or said_at is not None or not isinstance(offset, int)):
                await self._error(send, 400, "invalid_request",
                                  "Use diary_date YYYY-MM-DD and utc_offset_minutes without "
                                  "a session_id or timestamp")
                return
            # The title stays in the first paragraph so it shares the text's forget rules.
            paragraphs = ["\n".join(lines) for blank, lines in groupby(
                text.splitlines(), key=lambda line: not line.strip()) if not blank]
            if len(paragraphs) > MAX_ADD_MESSAGES:
                await self._error(send, 400, "invalid_request",
                                  f"Use at most {MAX_ADD_MESSAGES} diary paragraphs")
                return
            # Add takes instants. Use noon on the entry's own day, including its UTC offset.
            noon = datetime(entry.year, entry.month, entry.day, 12,
                            tzinfo=timezone(timedelta(minutes=offset)))
            status, headers, answer = await self._proxy(scope, "/memory/add", {
                "user_id": user, "session_id": f"{DIARY_SESSION_NAMESPACE}{note}", **named,
                "messages": [{"role": "user", "content": paragraph,
                              "timestamp": noon.isoformat(), "utc_offset_minutes": offset}
                             for paragraph in paragraphs],
            }, client=DIARY_CLIENT, respond_async=bool(named))
            await self._answer(send, status, None, headers=headers, body=answer)
            return
        dated = _instant(said_at)
        if (said_at is None) is not (identity is None) or said_at is not None and dated is None:
            await self._error(send, 400, "invalid_request",
                              "Send request_id and timestamp, an ISO 8601 instant, together")
            return
        if dated is not None and store is not None and "after_write" in request:
            try:
                bound = await asyncio.to_thread(
                    store.witnessed_write, request["after_write"], dated)
            except QuoteMemError as error:
                await self._error(send, 503, error.code, "The store is not open",
                                  [(b"retry-after", b"5")])
                return
            if bound is not None:
                scope = {**scope, AFTER_WRITE_SCOPE: bound}
        message: dict[str, object] = {
            "role": "user", "content": text,
            "timestamp": said_at or datetime.now(UTC).isoformat(timespec="milliseconds")}
        if offset:
            # The browser's offset: "yesterday" is read on the user's day, not the UTC one.
            message["utc_offset_minutes"] = offset
        # The console page sends its sitting's session (api.js). An Add without one is a
        # conversation of its own, as a diary entry is: forgetting it takes this note only.
        await self._relay(scope, send, "/memory/add", {
            "user_id": user, "session_id": session or note, **named, "messages": [message],
        }, respond_async=bool(named))

    async def _prepare(self, scope: Scope, send: Send, user: str,
                       request: dict[str, object]) -> None:
        statement_form = "statement"
        targets = (statement_form, "memory_id", "memory_ids", "conversation", "delete_sources")
        forms = [key for key in targets if key in request]
        if len(forms) != 1 or ("expected_revision_id" in request and "memory_id" not in request):
            await self._error(send, 400, "invalid_request", "Name exactly one forget target")
            return
        form = forms[0]
        body: dict[str, object] = {
            "schema_version": 1, "user_id": user, "client_session_id": CONSOLE_CLIENT,
            "request_id": f"console-{secrets.token_hex(12)}", form: request[form]}
        if "choose_ref" in request:
            if form != statement_form:
                await self._error(send, 400, "invalid_request", "Answer the choice separately")
                return
            body["choose_ref"] = request["choose_ref"]
        if form == "memory_id" and "reword" in request:
            body["reword"] = request["reword"]
        if form == "memory_ids":
            # Accept the public wire as-is and fill only omitted console defaults.
            body.update(request)
            body["user_id"] = user
        if form == statement_form:
            body["shows_preview"] = True
        if form == statement_form and "request_key" in request:
            body["request_key"] = request["request_key"]
        if form == "memory_id":
            memory = request[form]
            if not isinstance(memory, str):
                await self._error(send, 400, "invalid_request", "Name a memory")
                return
            revision = request.get("expected_revision_id")
            if not isinstance(revision, str):
                status, headers, answer = await self._proxy(scope, "/memory/history", {
                    "schema_version": 3, "user_id": user, "memory_id": memory})
                if status != 200:
                    await self._answer(send, status, None, headers=headers, body=answer)
                    return
                revision = head_revision(json_object(answer), memory)
                if revision is None:
                    await self._error(send, 404, "memory_not_found",
                                      "This memory has no readable current version")
                    return
            body["expected_revision_id"] = revision
            if self.in_demo and self.demo and not self.demo.routes.chat.api_key:
                body["local_only"] = True
        status, headers, answer = await self._proxy(scope, "/memory/forget/prepare", body)
        prepared = json_object(answer) if status == 200 else None
        if prepared is None or not prepared.get("confirmation"):
            await self._answer(send, status, None, headers=headers, body=answer)
            return
        photos, store = self.photos, self.gateway.store
        owner = self.gateway.user_of(user)
        prepared["photo_fates"] = []
        if photos is not None and store is not None:
            try:
                prepared.update(await self.gateway.photo_forgets.prepare(
                    photos, store, owner, prepared, console=True))
            except (PhotoError, QuoteMemError, ValidationError, sqlite3.Error) as error:
                service_log.hidden(error)
                await self._error(send, 503, "photos_settling", "Prepare the forget again",
                                  [(b"retry-after", b"1")])
                return
        prepared.update(await self.gateway.photo_notice())
        await self._answer(send, status, prepared, headers=headers)

    async def _with_sources(self, scope: Scope, user: str, body: bytes) -> bytes:
        """A History or Provenance answer with the ``source`` of each memory it names: on
        ``data`` (for its ``memory_id``; null when it names none) and on each of ``data``'s
        ``entries``. The body is returned as it was when it is not such an answer."""
        document = json_object(body)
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

    async def _item_provenance(self, scope: Scope, send: Send, user: str,
                               item: object) -> None:
        """``provenance`` for one item of an Add that wrote no memory (`add_report`'s
        ``item_ref`` with the receipt's ``session_id`` and ``request_id``): the gateway's
        ``/memory/provenance`` item target. It shows the item's cited words. An item one of
        whose cited words a forget withholds (pending or finished) or that a forget denied
        answers 404 exactly as one whose request is not completed in this user's scope, with
        no reference, id or time of it (`quotemem.publication.why._item_withheld`); none
        while a forget runs."""
        target = _item_target(item)
        if target is None:
            await self._error(send, 400, "invalid_request",
                              "item names session_id, request_id and item_ref")
            return
        await self._relay(scope, send, "/memory/provenance", {
            "schema_version": 2, "user_id": user, "target": target.model_dump(mode="json")})

    async def _relay(self, scope: Scope, send: Send, route: str,
                     body: Mapping[str, object], *, respond_async: bool = False) -> None:
        """Narrow list replies only after the gateway checks and projects them."""
        anchors = route == GRAPH_ROUTES["graph"] and body.get("anchors_only") is True
        if anchors:
            body = {key: value for key, value in body.items() if key != "anchors_only"}
        status, headers, answer = await self._proxy(scope, route, body,
                                                    respond_async=respond_async)
        if route == REVIEW_ROUTES[HELD_API] and status == 200:
            answer = _held_page(answer)
        elif status == 200 and anchors:
            answer = await asyncio.to_thread(_list_page, answer, list_pages.hue_anchors)
        elif status == 200 and route == GRAPH_ROUTES["sessions"]:
            answer = await asyncio.to_thread(_list_page, answer, list_pages.conversation_page)
        await self._answer(send, status, None, headers=headers, body=answer)

    async def _proxy(self, scope: Scope, route: str, body: Mapping[str, object],
                     *, client: str = CONSOLE_CLIENT, respond_async: bool = False,
                     ) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
        """Run one request through the gateway as the console; its status, headers and body.

        With ``respond_async`` an Add is answered once it is saved (202).

        The request carries the service token and the console or diary client header and is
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
                (CLIENT_HEADER, client.encode("ascii")),
                *([(b"prefer", b"respond-async")] if respond_async else []),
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
            service_log.hidden(error)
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


def _instant(value: object) -> int | None:
    """The milliseconds of an ISO 8601 time with its offset."""
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
        return None if at is None or at.tzinfo is None else round(at.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def _list_page(body: bytes, fields: Callable[[dict[str, object]], dict[str, object]]) -> bytes:
    """Encode the fields of one successful, projected gateway reply."""
    return json.dumps(fields(json.loads(body)), ensure_ascii=False,
                      separators=(",", ":")).encode()


def _held_page(body: bytes) -> bytes:
    """A tool may have used forgotten words as its session id. As in Original text,
    identify a conversation only by the service's opaque handle, even on the wire.
    """
    page = json_object(body)
    items = page.get("items") if page else None
    if not isinstance(items, list):
        return body
    for item in cast(list[object], items):
        if isinstance(item, dict):
            row = cast(dict[str, object], item)
            session = row.get("session_id")
            if isinstance(session, str) and session.strip():
                row["session_id"] = row.get("conversation")
    return json.dumps(page).encode()


def _review_body(body: bytes, route: str) -> dict[str, object] | None:
    """Accept only the fields for this decision or listing."""
    request = json_object(body)
    if request is None:
        return None

    def identifier(field: object) -> bool:
        return isinstance(field, str) and bool(field.strip()) and field.isprintable()

    user = request.get("user_id")
    if not isinstance(user, str) or not user.strip() or len(user) > 1024:
        return None
    try:
        user.encode("utf-8")
    except UnicodeEncodeError:
        return None
    if route == HELD_API:
        page = {**PAGE_DEFAULTS, **request}
        limit, offset = page["limit"], page["offset"]
        if (request.keys() - PAGE_DEFAULTS.keys() == {"user_id"}
                and type(limit) is int and 1 <= limit <= 100
                and type(offset) is int and offset >= 0):
            return request
    elif request.keys() == ITEM_FIELDS:
        if request["action"] in (DROP_ACTION, CONFIRM_ACTION) and identifier(request["item_ref"]):
            return request
    elif request.keys() == BATCH_FIELDS and request["action"] == DROP_ACTION:
        refs = request["item_refs"]
        if isinstance(refs, list):
            items = cast(list[object], refs)
            if (1 <= len(items) <= 100 and all(identifier(item) for item in items)
                    and len(set(items)) == len(items)):
                return request
    return None


def _integer(query: dict[str, list[str]], name: str, default: int) -> int | None:
    values = query.get(name)
    if not values:
        return default
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,12}", values[0]):
        return None
    return int(values[0])
