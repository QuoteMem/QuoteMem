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
  used or expired code. On Linux, where other users can read the code in the browser's
  command line, a connection another user opened is refused first (403
  ``console_other_user``, the code left valid), as ``/proc/net/tcp`` names its owner
  (`peer`). ``POST /console/api/logout`` ends the session and clears the cookie.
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
``DENY`` framing (the memory universe page may frame the assistant page, `FILE_HEADERS`,
and nothing else frames or is framed); API answers are ``no-store``, files ``no-cache``
(or, at their versioned address, kept).

The memory routes are not served again here: ``memories``, ``graph``, ``graph_mark``,
``system/tables``, ``system/rows``, ``system/stats``, ``sessions``, ``messages``,
``history``, ``provenance``, ``search``, ``add``, ``forget/prepare``, ``forget/confirm``
and ``delete-user`` build the body of ``/memory/list``, ``/memory/graph``,
``/memory/graph/mark``, ``/memory/system/*``, ``/memory/sessions``, ``/memory/messages``,
``/memory/history``, ``/memory/provenance``, ``/memory/search``, ``/memory/add``, the forget
pair and ``/agent/admin/delete-user`` and run it through the gateway itself with the service
token and the console or diary client header (`_proxy`), so normalization, the request log, the
client tracking and every check apply unchanged, and the answer comes back with its status. A
History or Provenance answer also carries the ``source`` of each memory it names
(`_with_sources`, ``AgentGateway.sources_of``), as the memory list does. ``provenance`` also
takes ``{"user_id", "item": {"session_id", "request_id", "item_ref"}}`` for an Add item that
wrote no memory (the Add report's ``item_ref``): the Why of the item, whose quotes are only
the words a read still shows; an item a forget or an erasure took answers 404 as one that
does not exist. ``overview``, ``clients``, ``activity``, ``users`` and ``tray`` are the
console's own reads (their delivery's projection hides, with the privacy-data setting off,
the email addresses and phone numbers in ``users`` labels and in the user ids ``clients``
and ``activity`` name). ``privacy`` ``{"privacy_data": "off"}``
or ``{"privacy_data": "keep", "confirm": "keep"}`` changes the privacy-data setting
(``AgentGateway.change_privacy``, as ``/agent/privacy`` does); 409 ``operation_conflict``
while ``--privacy-data`` or ``QUOTEMEM_PRIVACY_DATA`` pins it. ``imports`` and
``import/preview``, ``import/start`` and ``import/control`` are the past-history import's
actions (``quotemem.agent.import_routes``), as ``/agent/import/<action>`` serves them.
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
service's one projection as a provider request (``privacy_projection.ASSIST_PROVIDER``)
before the model or the panel sees it; each question is one Activity event
(``/console/assist``, kind ``assist``) with no question or answer text.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import os
import re
import secrets
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.parse import parse_qs
from uuid import uuid4

from pydantic import ValidationError
from starlette.types import Message, Receive, Scope, Send

from quotemem.agent.console import peer, versioned
from quotemem.agent.console.assist import (
    KEEPALIVE_SECONDS,
    Assistant,
    AssistFailure,
    Question,
    Reads,
    parse_question,
)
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
from quotemem.agent.photos import PhotoError, SubjectPhotos
from quotemem.agent.places import PACKS, WATERFRONT, Action, Place, asset, listing
from quotemem.agent.privacy_projection import ASSIST_PROVIDER, EGRESS, project_document
from quotemem.cloud.routes import ACTIONS as CLOUD_ACTIONS
from quotemem.core.errors import QuoteMemError
from quotemem.core.ingestion_limits import MAX_ADD_MESSAGES
from quotemem.core.time_zone import valid_utc_offset
from quotemem.core.tool_names import DIARY_CLIENT, DIARY_SESSION_NAMESPACE
from quotemem.publication.why import WhyItemTargetV2

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.gateway import AgentGateway
    from quotemem.agent.provider_settings import ProviderSettings

STATIC_DIR: Final = Path(__file__).with_name("static")
"""The console page's files in the package."""
CODE_ROUTE: Final = "/agent/console/code"
CONSOLE_ROOT: Final = "/console"
FIGURES_API: Final = "figures"
API_PREFIX: Final = "/console/api/"
COOKIE: Final = "qm_console"
"""The session cookie's name before its port (`cookie_name`)."""
KEY_HEADER: Final = b"x-quotemem-console"
"""The header that carries the page key of the session (`ConsoleAuth.redeem`)."""
MAX_BODY: Final = 65_536
MAX_ADD_BODY: Final = 262_144
MAX_PHOTO_BODY: Final = 6 * 1_048_576
"""A photo upload: a picture of at most 4 MiB and its thumbnail, in base64 (``agent.photos``)."""
MAX_STATIC_BYTES: Final = 32 * 1_048_576
"""The most the page's files may hold together; a file beyond it is not served, and
`static_files` writes a ``console_file_skipped`` line for it. The Parallel City look's files
(its sky, clips, pets, props and surfaces, beside its modules) are most of it."""
NESTED_DIRS: Final = frozenset({"universe/audio"})
"""The folders two levels down whose files are listed too (not their subfolders): the
universe page's sounds."""
GZIP_SCENE_TYPES: Final = frozenset({".glb", ".fbx", ".hdr", ".json", ".js"})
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
FRAMED_FILES: Final = frozenset({"assist.html"})
"""Pages this origin, and only it, may frame: the memory universe frames the assistant beside
its 3D view. Every other answer refuses framing."""
FRAMING_FILES: Final = frozenset({"universe/index.html"})
"""Pages that may frame pages of this origin (`FRAMED_FILES`), and nothing else."""


def _with(headers: tuple[tuple[bytes, bytes], ...], **changes: str,
          ) -> tuple[tuple[bytes, bytes], ...]:
    names = {key.replace("_", "-").encode("ascii"): value.encode("ascii")
             for key, value in changes.items()}
    return tuple((key, names.get(key, value)) for key, value in headers)


FILE_HEADERS: Final[Mapping[str, tuple[tuple[bytes, bytes], ...]]] = {
    **{name: _with(SECURITY_HEADERS, content_security_policy=CSP.replace(
        "frame-ancestors 'none'", "frame-ancestors 'self'"), x_frame_options="SAMEORIGIN")
       for name in FRAMED_FILES},
    **{name: _with(SECURITY_HEADERS, content_security_policy=f"{CSP}; frame-src 'self'")
       for name in FRAMING_FILES},
}
"""A file's security headers where they differ from `SECURITY_HEADERS`: framing by this
origin only."""
MIME_TYPES: Final[Mapping[str, str]] = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json", ".ogg": "audio/ogg", ".m4a": "audio/mp4",
    # the Parallel City look's scene files: the people (FBX), binary glTF models and the HDR sky
    ".fbx": "application/octet-stream", ".glb": "model/gltf-binary", ".hdr": "image/vnd.radiance",
}
PLACES_API: Final = "places"
PRIVACY_API: Final = "privacy"
"""The console route that changes the privacy-data setting (`ConsoleApp._privacy`)."""
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ATTACHMENTS: Final = (
    "attachments/index", "attachments/thumbs", "attachment/get", "attachment/put",
    "attachment/tag", "attachment/untag", "attachment/remove", "attachment/keep")
API_ROUTES: Final[Mapping[str, str]] = {
    **{route: "POST" for route in _ATTACHMENTS},
    "session": "POST", "logout": "POST", "overview": "GET", "clients": "GET",
    PLACES_API: "GET", FIGURES_API: "POST", "figures/index": "POST",
    "activity": "GET", "users": "GET", "memories": "POST", "history": "POST",
    "provenance": "POST", "search": "POST", "add": "POST", "forget/prepare": "POST",
    "forget/confirm": "POST", "delete-user": "POST", "tray": "POST", "providers": "GET",
    "providers/change": "POST", PRIVACY_API: "POST", "graph": "POST",
    "sessions": "POST", "messages": "POST",
    "graph_mark": "POST", "imports": "GET", "import/preview": "POST", "import/start": "POST",
    "import/control": "POST",
    **{route: "POST" for route in ("system/tables", "system/rows", "system/stats")},
    "assist": "POST", "assist/stream": "POST", "assist/status": "GET",
    "subject-photos": "POST", "subject-photo/put": "POST", "subject-photo/remove": "POST",
    "subject-photo/get": "POST", "subject-photo/keep": "POST", "subject-photo/permit": "POST",
    **{f"cloud/{action}": method for action, method in CLOUD_ACTIONS.items()},
}
"""The method for each route. Places also accepts JSON POST actions."""
BODY_LIMITS: Final[Mapping[str, int]] = {
    "add": MAX_ADD_BODY, "subject-photo/put": MAX_PHOTO_BODY, "attachment/put": MAX_PHOTO_BODY}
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
"""The store reads whose body the console passes on unchanged, and their service routes: the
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
                write_line({"event": "console_file_skipped", "file": prefix + entry.name,
                            "bytes": len(data), "limit": MAX_STATIC_BYTES})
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
        photos: The subject photos (``quotemem.agent.photos``); None answers their routes
            404.
    """

    def __init__(
        self, gateway: AgentGateway, auth: ConsoleAuth, tracker: ClientTracker,
        static_dir: Path, *, info: Callable[[], Mapping[str, object]],
        tray: TrayLike | None = None,
        peer_uid: Callable[[tuple[str, int], tuple[str, int]], int | None] = peer.peer_uid,
        providers: ProviderSettings | None = None, photos: SubjectPhotos | None = None,
    ) -> None:
        self.gateway = gateway
        self.providers = providers
        self.photos = photos
        self.auth = auth
        self.tracker = tracker
        self.info = info
        # Recover a stopped install or removal even if the city is never opened.
        data_dir = info().get("data_dir")
        if isinstance(data_dir, str):
            listing(Path(data_dir).expanduser())
        self.tray = tray
        self.peer_uid = peer_uid
        files = static_files(static_dir)
        self.version = versioned.files_digest({name: data for name, (data, _) in files.items()})
        self.files = {
            name: (versioned.versioned_page(name, data, files, self.version), kind)
            if name.endswith(".html") else (data, kind)
            for name, (data, kind) in files.items()}
        self.etags = static_etags(self.files)
        self.gzipped: dict[str, tuple[bytes, bytes]] = {}
        for name, (data, _) in self.files.items():
            if (name.startswith(("universe/real", "universe/three-"))
                    and os.path.splitext(name)[1].lower() in GZIP_SCENE_TYPES):
                packed = gzip.compress(data, compresslevel=6, mtime=0)
                if len(packed) < len(data):
                    tag = hashlib.sha256(packed).hexdigest()
                    self.gzipped[name] = packed, f'"{tag}"'.encode("ascii")
        self.assistant: Assistant | None = None
        """The memory assistant (`quotemem.agent.console.assist`); None without one."""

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
            await self._static(scope, send, path, method)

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

    def _data_dir(self) -> Path:
        return Path(str(self.info()["data_dir"])).expanduser()

    async def _twin(self, scope: Scope, send: Send, name: str, method: str) -> None:
        port = cast(tuple[str, int], scope["server"])[1]
        place, _, path = name.partition("/")
        pack = PACKS.get(place)
        if pack is None or not any(self.auth.signed_in(cookie)
                                   for cookie in _cookie_sessions(scope, port)):
            await self._error(send, 404, "not_found", "Not found")
            return
        try:
            data, digest = await asyncio.to_thread(asset, self._data_dir(), pack, path)
        except (OSError, ValueError):
            await self._error(send, 404, "not_found", "Not found")
            return
        etag = f'"{pack.sha256}-{digest}"'.encode("ascii")
        headers = [(b"etag", etag), (b"cache-control", b"private, no-cache"),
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

    async def _static(self, scope: Scope, send: Send, path: str, method: str) -> None:
        if method not in ("GET", "HEAD"):
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        if path == CONSOLE_ROOT:
            await self._answer(send, 302, None, body=b"", headers=[(b"location", b"/console/")])
            return
        name = path[len(CONSOLE_ROOT) + 1:]
        if name.startswith("__twin/"):
            await self._twin(scope, send, name[len("__twin/"):], method)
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
                   method: str, host: str) -> None:
        wanted = API_ROUTES.get(route)
        if wanted is None:
            await self._error(send, 404, "not_found", "Not found")
            return
        if method != wanted and not (route == PLACES_API and method == "POST"):
            await self._error(send, 405, "method_not_allowed", "Method not allowed")
            return
        port = cast(tuple[str, int], scope["server"])[1]
        sessions = _cookie_sessions(scope, port)
        if route == "session":
            await self._session(scope, receive, send)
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
        body = await _read(receive, BODY_LIMITS.get(route, MAX_BODY))
        if body is None:
            await self._error(send, 413, "payload_too_large", "The request body is too large")
            return
        request = _json_object(body)
        if request is None:
            await self._error(send, 400, "invalid_request", "The body is one JSON object")
            return
        if route in ("assist", "assist/stream"):
            await self._assist(scope, receive, send, request, stream=route == "assist/stream")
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
            (b"set-cookie", f"{cookie_name(server[1])}={session}; Path={CONSOLE_ROOT}; HttpOnly; "
                            f"SameSite=Strict; Max-Age={SESSION_TTL_MS // 1000}"
                            .encode("ascii"))])

    async def _read_route(self, scope: Scope, send: Send, route: str) -> None:
        now = self.tracker.now_ms()
        if route == PLACES_API:
            await self._answer(send, 200, await asyncio.to_thread(listing, self._data_dir()))
        elif route == "overview":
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
            # A label to show, which the delivery's projection masks as text (with the
            # privacy-data setting off, its email addresses and phone numbers hidden); the id
            # itself addresses the user's memories.
            {"user_id": user, "label": user, "default": user == default}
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
        if route == PLACES_API:
            action, name = request.get("action"), request.get("place")
            if (len(request) != 2 or not isinstance(name, str)
                    or not isinstance(action, str) or action not in Action
                    or name != WATERFRONT["id"] and name not in PACKS):
                await self._error(send, 400, "invalid_request", "Unknown place or action")
            elif name == WATERFRONT["id"]:
                await self._error(send, 409, "built_in", "The waterfront is built in")
            else:
                place = Place(self._data_dir(), PACKS[name])
                row = await asyncio.to_thread(place.change, action, background=True)
                await self._answer(send, 202 if action == Action.INSTALL else 200, row)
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
        if route == PRIVACY_API:
            await self._privacy(send, request)
            return
        if route in PHOTO_ROUTES:
            await self._photos(send, route, request)
            return
        user = request.get("user_id")
        memory = request.get("memory_id")
        if not isinstance(user, str) or not user:
            await self._error(send, 400, "invalid_request", "user_id is required")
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

    async def _assist(self, scope: Scope, receive: Receive, send: Send,
                      request: dict[str, object], *, stream: bool) -> None:
        """``assist`` and ``assist/stream``: one question to the memory assistant
        (`quotemem.agent.console.assist`); its reads run through the gateway as the console.
        The stream sends ``data: <json>`` events and a keepalive comment every
        `KEEPALIVE_SECONDS`; a client that leaves cancels the question. The Activity event
        (``/console/assist``) and the ``assist`` log line hold no question or answer text."""
        assistant = self.assistant
        try:
            question = parse_question(request)
        except AssistFailure as failure:
            await self._error(send, failure.status, failure.code, failure.message)
            return
        if assistant is None or not assistant.status()["available"]:
            await self._error(send, 409, "assistant_unavailable",
                              "Configure a chat provider in Settings first")
            return

        async def reads(route: str, body: Mapping[str, object]) -> tuple[int, object]:
            # The console's own reads come back unprojected (`CONSOLE_SCOPE`); what the
            # assistant reads goes to the model provider and the panel, so it passes the
            # one projection here, under a snapshot taken once the read is complete.
            status, _headers, raw = await self._proxy(scope, route, body)
            try:
                document = cast(object, json.loads(raw))
            except (ValueError, RecursionError):
                return status, None
            return status, await asyncio.to_thread(
                project_document, document, EGRESS[ASSIST_PROVIDER],
                self.gateway.privacy_view(), question.user_id)

        call = self.tracker.begin(CONSOLE_CLIENT, None, ASSIST_ROUTE, user_id=question.user_id)
        status = 200
        try:
            if stream:
                status = await self._assist_stream(receive, send, assistant, question, reads)
                return
            try:
                answer = await assistant.answer(question, reads)
            except AssistFailure as failure:
                status = failure.status
                await self._error(send, failure.status, failure.code, failure.message)
                return
            await self._answer(send, 200, answer)
        finally:
            self.tracker.end(call, status)

    async def _assist_stream(self, receive: Receive, send: Send, assistant: Assistant,
                             question: Question, reads: Reads) -> int:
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
                    answer = await assistant.answer(question, reads, emit)
                except AssistFailure as failure:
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

    async def _privacy(self, send: Send, request: dict[str, object]) -> None:
        """Change the privacy-data setting (``AgentGateway.change_privacy``); 409 while the flag
        or the variable pins it."""
        try:
            answer = await self.gateway.change_privacy(request)
        except QuoteMemError as error:
            await self._error(send, 409 if error.code == "operation_conflict" else 400,
                              error.code, str(error))
            return
        except OSError as error:
            await self._error(send, 500, "settings_not_saved",
                              f"The setting could not be saved ({type(error).__name__})")
            return
        await self._answer(send, 200, answer)

    async def _photos(self, send: Send, route: str, request: dict[str, object]) -> None:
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
        if self.gateway.main_user is not None:
            user = self.gateway.main_user  # One-user mode: every name is the one user.
        if store is None or self.gateway.inner is None or not store.open:
            await self._error(send, 503, "service_unhealthy", "The store is not open",
                              [(b"retry-after", b"5")])
            return
        action = route.rpartition("/")[2]
        event = "attachment" if route in _ATTACHMENTS else "subject_photo"

        async def operate() -> dict[str, object]:
            return await asyncio.to_thread(cast(PhotoCall, run), photos, store, user,
                                           cast(str, subject), request)

        try:
            if changes:
                answer = await self.gateway.photo_forgets.fenced(user, operate, photo_write=True)
            else:
                answer = await operate()
        except sqlite3.Error:
            await self._error(send, 503, "photos_settling", "Try the photos again",
                              [(b"retry-after", b"1")])
            return
        except (QuoteMemError, PhotoError) as error:
            status = PHOTO_ERRORS.get(error.code, 503)
            self.gateway.log({"event": event, "action": action, "ok": False,
                              "code": error.code})
            await self._error(send, status, error.code, str(error),
                              [(b"retry-after", b"1")] if status == 503 else None)
            return
        if changes and route != FIGURES_API:
            # Revisions, sizes and outcomes only: never a name, a subject id or a picture.
            self.gateway.log({"event": event, "action": action, "ok": True, **{
                name: value for name, value in answer.items() if isinstance(value, int)}})
        await self._answer(send, 200, answer)

    async def _add(self, scope: Scope, send: Send, user: str,
                   request: dict[str, object]) -> None:
        text, session = request.get("text"), request.get("session_id")
        offset = request.get("utc_offset_minutes")
        if not isinstance(text, str) or not text.strip() or not (
                session is None or isinstance(session, str) and session) or not (
                offset is None or valid_utc_offset(offset)):
            await self._error(send, 400, "invalid_request",
                              "text is required; session_id and utc_offset_minutes are optional")
            return
        if "diary_date" in request:
            day = request["diary_date"]
            try:
                entry = date.fromisoformat(day) if isinstance(day, str) else None
            except ValueError:
                entry = None
            if (entry is None or entry.isoformat() != day or session is not None
                    or not isinstance(offset, int)):
                await self._error(send, 400, "invalid_request",
                                  "Use diary_date YYYY-MM-DD and utc_offset_minutes without "
                                  "a session_id")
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
                "user_id": user, "session_id": f"{DIARY_SESSION_NAMESPACE}{uuid4()}",
                "messages": [{"role": "user", "content": paragraph,
                              "timestamp": noon.isoformat(), "utc_offset_minutes": offset}
                             for paragraph in paragraphs],
            }, client=DIARY_CLIENT)
            await self._answer(send, status, None, headers=headers, body=answer)
            return
        now = datetime.now(UTC)
        message: dict[str, object] = {
            "role": "user", "content": text,
            "timestamp": now.isoformat(timespec="milliseconds").replace("+00:00", "Z")}
        if offset:
            # The browser's offset: "yesterday" is read on the user's day, not the UTC one.
            message["utc_offset_minutes"] = offset
        await self._relay(scope, send, "/memory/add", {
            "user_id": user,
            "session_id": session or f"console-{local_day(int(now.timestamp() * 1000))}",
            "messages": [message],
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
        status, headers, answer = await self._proxy(scope, "/memory/forget/prepare", body)
        prepared = _json_object(answer) if status == 200 else None
        if prepared is None or not prepared.get("confirmation"):
            await self._answer(send, status, None, headers=headers, body=answer)
            return
        photos, store = self.photos, self.gateway.store
        owner = self.gateway.main_user or user
        prepared["photo_fates"] = []
        if photos is not None and store is not None:
            try:
                prepared["photo_fates"] = await self.gateway.photo_forgets.prepare(
                    photos, store, owner, prepared, console=True)
            except (PhotoError, QuoteMemError, ValidationError, sqlite3.Error):
                await self._error(send, 503, "photos_settling", "Prepare the forget again",
                                  [(b"retry-after", b"1")])
                return
        prepared.update(await self.gateway.photo_notice())
        await self._answer(send, status, prepared, headers=headers)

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
                     body: Mapping[str, object]) -> None:
        """Run ``body`` through the gateway at ``route``; send its answer as it is."""
        status, headers, answer = await self._proxy(scope, route, body)
        await self._answer(send, status, None, headers=headers, body=answer)

    async def _proxy(self, scope: Scope, route: str, body: Mapping[str, object],
                     *, client: str = CONSOLE_CLIENT,
                     ) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
        """Run one request through the gateway as the console; its status, headers and body.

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
