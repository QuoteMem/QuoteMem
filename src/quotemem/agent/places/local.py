"""Build and discover local Parallel City packs without touching a memory store."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
import math
import os
import secrets
import shutil
import string
import sys
import threading
import time
import warnings
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, aclosing, closing, contextmanager, suppress
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Any, BinaryIO, TypeGuard, cast
from urllib.parse import scheme_chars, urlsplit
from zoneinfo import ZoneInfo

import httpx

from quotemem.agent.proxy import provider_options
from quotemem.core import platform_files as fs
from quotemem.core import service_log
from quotemem.core.arguments import path_word
from quotemem.core.errors import QuoteMemError

from . import (
    PACKS,
    Action,
    Failure,
    Place,
    State,
    failure_code,
    postpass,
    private_file,
    try_lock,
)
from .archive import MAX_BYTES, Pack, PlaceRefusal, asset, places_directory

VERSION = "2-local.1"
AUTO_BEARING = "auto"
AUTO_OPERATOR = "auto"
PREFERENCE = ".operator"
PROBE_SECONDS = 18
CREDIT = "© OpenStreetMap contributors · ODbL 1.0"
GEOFABRIK = "https://postpass.geofabrik.de/api/interpreter"
VK_MAPS = "https://maps.vk.com/osm/tools/overpass/api/interpreter"
COFFEE = "https://overpass.private.coffee/api/interpreter"
MAX_RESPONSE = 8_000_000
BUILD = "build"
CONFIRMATION = "yes"
GZIP = "gzip"
PREFIX = "local-"
HEX = string.digits + "abcdef"
BUILD_SECONDS = 120
MAX_ATTEMPTS = 5
RETRY_SECONDS = 2
REQUEST_INTERVAL = 10
BUSY_SERVICE = "busy_service"
UNREACHABLE = "unreachable"
TIMEOUT = "timeout"
RUNNING = "running"
STAGING = ".building"
CACHE = ".postpass"
CACHE_TEMP = ".postpass.tmp"


type Operator = tuple[str, str]
type Fetch = Callable[[str | None, str, float], bytes]


class BuildPhase(StrEnum):
    """Only public milestones, never coordinates, labels or map content."""

    MAP = "map"
    LAYOUT = "layout"
    GROUND = "ground"
    BUILDINGS = "buildings"
    LIGHTING = "lighting"
    PACKING = "packing"
    VERIFY = "verify"
    READY = "ready"


class Provider(StrEnum):
    GEOFABRIK = "geofabrik"
    VK = "vk"
    COFFEE = "coffee"


OPERATOR_ENDPOINTS = {
    Provider.GEOFABRIK: ("Geofabrik", GEOFABRIK),
    Provider.VK: ("VK Maps", VK_MAPS),
    Provider.COFFEE: ("Private.coffee", COFFEE),
}


def _operator(value: str, overpass: str | None = None) -> tuple[str, str]:
    """Only the command can specify an HTTPS Overpass interpreter."""
    if overpass is None:
        if value not in Provider:
            raise PlaceRefusal("unknown_operator")
        return OPERATOR_ENDPOINTS[Provider(value)]
    value = overpass
    if value in (COFFEE, VK_MAPS):
        return OPERATOR_ENDPOINTS[Provider.COFFEE if value == COFFEE else Provider.VK]
    url = urlsplit(value)
    if not (
        value != GEOFABRIK
        and url.hostname
        and value.isascii()
        and value.isprintable()
        and all(
            label
            and len(label) <= 63
            and not label.startswith("-")
            and not label.endswith("-")
            and set(label) <= set(string.ascii_lowercase + string.digits + "-")
            for label in url.hostname.split(".")
        )
        and value == f"https://{url.hostname}/api/interpreter"
    ):
        raise PlaceRefusal("invalid_overpass")
    return url.hostname, value


def add_build(parser: argparse.ArgumentParser) -> None:
    """Register the local build command and its privacy-preserving input mode."""
    parser.set_defaults(place_action=build)
    parser.description = (
        "Approve automatic map selection or pin one operator. Keep the name and anchor local. "
        "Use - for hidden name and center entry to avoid shell history."
    )
    parser.add_argument("--name", required=True, help="Local label, up to 64 characters")
    parser.add_argument("--center", required=True, metavar="LAT,LON", help="WGS84 degrees")
    parser.add_argument("--radius", required=True, metavar="M", help="40 to 350 metres")
    servers = parser.add_mutually_exclusive_group()
    servers.add_argument(
        "--operator", metavar="auto|geofabrik|vk|coffee",
        help="Automatic selection that asks before each further operator (interactive "
             "default), or only Geofabrik (Germany), VK Maps (Russia) or Private.coffee (Austria)",
    )
    servers.add_argument("--overpass", metavar="URL", help="Custom https://HOST/api/interpreter")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip confirmation. Use Geofabrik alone unless you specify an operator. "
             "--operator auto permits all three to see the rounded area and your IP address",
    )
    parser.add_argument("--zone", default="UTC", help="IANA time zone for the clock (default UTC)")
    parser.add_argument(
        "--bearing", help="Degrees clockwise from north (default: landmark or north)"
    )
    parser.add_argument("--data-dir", type=path_word)


def build_args(args: list[str]) -> list[str]:
    """Bind negative latitudes and keep unexpected personal values out of argparse errors."""
    if args[1:2] != [BUILD]:
        return args
    clean = args[:2]
    values = iter(args[2:])
    for arg in values:
        if arg == "--yes":
            clean.append(arg)
            continue
        key, sep, value = arg.partition("=")
        if key in {"--help", "-h"}:
            return [*clean, "--help"]
        if key not in {
            "--name",
            "--center",
            "--radius",
            "--zone",
            "--bearing",
            "--operator",
            "--overpass",
            "--data-dir",
        }:
            raise SystemExit("Invalid place build arguments. See quotemem place build --help.")
        clean.append(key + "=" + (value if sep else next(values, "")))
    return clean


def _hex(value: str, size: int = 64) -> bool:
    return len(value) == size and all(c in HEX for c in value)


def write_pin(stage: Path, pack: Pack) -> None:
    """Retain only local verification facts inside the generation being published."""
    with private_file(stage / ".pin") as pin:
        pin.write(f"{pack.manifest} {pack.size} {pack.installed}".encode("ascii"))


def lookup(root: Path, name: str) -> Pack | None:
    """Resolve a pinned release or a locally generated identifier, never a user-supplied URL."""
    if name in PACKS:
        return PACKS[name]
    if not name.startswith(PREFIX) or not _hex(name[len(PREFIX) :], 32):
        return None
    folder = places_directory(root) / name
    try:
        for base in (root, folder.parent, folder):
            fs.validate_private_path(base, directory=True)
        for ready in folder.iterdir():
            if not _hex(ready.name):
                continue
            fs.validate_private_path(ready, directory=True)
            fd = fs.open_private_file(ready / ".pin", os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, "rb") as pin:
                manifest, size, total = pin.read(128).decode("ascii").split()
            if _hex(manifest) and 0 < int(size) <= MAX_BYTES and 0 < int(total) <= MAX_BYTES:
                return Pack(name, VERSION, "", int(size), int(total), ready.name, manifest, CREDIT)
    except (OSError, ValueError, QuoteMemError):
        return None
    return None


def local_packs(root: Path) -> Iterator[Pack]:
    """Discover only private local generations, including ones built since startup."""
    try:
        fs.validate_private_path(root, directory=True)
        folder = places_directory(root)
        fs.validate_private_path(folder, directory=True)
        for path in sorted(folder.iterdir()):
            if path.name.startswith(PREFIX) and (pack := lookup(root, path.name)):
                yield pack
    except (OSError, ValueError, QuoteMemError):
        return


def _overpass(box: str) -> str:
    return (
        f"[out:json][timeout:30][bbox:{box}];(way[building];rel[building];way[highway];way[surface];"
        'way["building:part"];way[amenity=fountain];node[amenity=fountain];'
        'nw[amenity=bicycle_parking];'
        'nw[man_made~"^(tower|obelisk|city_gate|paifang)$"];nw["tower:type"];'
        'nw[historic~"^(monument|memorial|city_gate|paifang)$"];nwr[amenity=place_of_worship];'
        "way[landuse=grass];way[leisure=park];way[natural=water];way[waterway];"
        "node[natural=tree];node[amenity=bench];node[highway=street_lamp];);out geom;"
    )


def _query(box: str | None, endpoint: str) -> httpx.Request:
    """Use a bare request with no cookies, authorization or console headers."""
    headers = {
        "User-Agent": "QuoteMem-Place/1 (+https://github.com/QuoteMem/QuoteMem)",
        "Accept-Encoding": GZIP,
    }
    if box is None:
        # No spatial predicate or selection. Overpass can report a busy backend with HTTP 200.
        if endpoint in (GEOFABRIK, VK_MAPS):
            # A status or empty query at VK can queue as long as the map itself.
            return httpx.Request("HEAD", endpoint.removesuffix("api/interpreter"), headers=headers)
        query = "[out:json][timeout:5];out;"
    else:
        query = postpass.query(box) if endpoint == GEOFABRIK else _overpass(box)
    return httpx.Request("POST", endpoint, data={"data": query}, headers=headers)


class _Retry(PlaceRefusal):
    """The chosen operator returned an unusable map or a temporary gateway error."""

    def __init__(self) -> None:
        super().__init__(BUSY_SERVICE)


class _Map:
    """Bound both the wire bytes and the decompressed map on either transport."""

    def __init__(self, response: httpx.Response, end: float) -> None:
        if response.status_code in (502, 503, 504):
            raise _Retry()
        if response.status_code != 200:
            raise PlaceRefusal("rate_limited" if response.status_code == 429 else Failure.NETWORK)
        self.data = bytearray()
        self.end = end
        self.gzip = (
            zlib.decompressobj(31)
            if response.request.method != "HEAD"
            and response.headers.get("Content-Encoding", "").lower() == GZIP
            else None
        )
        self.received = 0

    def add(self, chunk: bytes) -> None:
        self.received += len(chunk)
        if self.received > MAX_RESPONSE:
            raise PlaceRefusal(Failure.NETWORK)
        if self.gzip:
            chunk = self.gzip.decompress(chunk, MAX_RESPONSE + 1 - len(self.data))
        if time.monotonic() >= self.end:
            raise PlaceRefusal("timeout")
        if len(self.data) + len(chunk) > MAX_RESPONSE:
            raise PlaceRefusal(Failure.NETWORK)
        self.data.extend(chunk)

    def finish(self) -> bytes:
        if self.gzip and (not self.gzip.eof or self.gzip.unused_data):
            raise PlaceRefusal(Failure.NETWORK)
        return bytes(self.data)


def _options(end: float, *, asynchronous: bool = False) -> dict[str, Any]:
    timeout = min(45, end - time.monotonic())
    if timeout <= 0:
        raise PlaceRefusal("timeout")
    return provider_options(
        dict(timeout=httpx.Timeout(timeout, connect=min(6, timeout)), follow_redirects=False),
        asynchronous=asynchronous,
    )


def _fetch(box: str | None, endpoint: str, end: float) -> bytes:
    with httpx.Client(**_options(end)) as client:
        with closing(client.send(_query(box, endpoint), stream=True, auth=None)) as response:
            data = _Map(response, end)
            for chunk in response.iter_raw(chunk_size=65536):
                data.add(chunk)
            return data.finish()


def _input(value: str, prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return (getpass.getpass(prompt) if value == "-" else value).strip()


class _Invalid(PlaceRefusal):
    def __init__(self, field: str) -> None:
        super().__init__(Failure.REFUSED)
        self.field = field


def _number(value: object) -> TypeGuard[int | float]:
    return type(value) in (int, float)


def _site(
    label: object, lat: object, lon: object, radius: object, bearing: object, zone: object
) -> tuple[dict[str, Any], str]:
    if not (
        isinstance(label, str) and label.strip() and len(label) <= 64 and label.isprintable()
    ):
        raise _Invalid("name")
    label = label.strip()
    if not _number(lat) or not -85 <= lat <= 85:
        raise _Invalid("latitude")
    if not _number(lon) or not -179.95 <= lon <= 179.95:
        raise _Invalid("longitude")
    if type(radius) is not int or not 40 <= radius <= 350:
        raise _Invalid("radius")
    auto = bearing == AUTO_BEARING
    if not auto and not (_number(bearing) and 0 <= bearing < 360):
        raise _Invalid("bearing")
    if not isinstance(zone, str) or not 1 <= len(zone) <= 64:
        raise _Invalid("zone")
    if zone != "UTC":
        try:
            ZoneInfo(zone)
        except (ValueError, KeyError, OSError):
            raise _Invalid("zone") from None
    # Outward rounding avoids sending the exact requested centre, even on a small street.
    dy = radius / 111000
    dx = dy / math.cos(math.radians(lat))
    bounds = (
        math.floor((lat - dy) * 1000),
        math.floor((lon - dx) * 1000),
        math.ceil((lat + dy) * 1000),
        math.ceil((lon + dx) * 1000),
    )
    site = dict(
        style=2,
        names=dict(en=label, zh=label),
        lat=lat,
        lon=lon,
        radius=radius,
        **(dict(autoBearing=True) if auto else dict(bearing=bearing)),
        zone=zone,
        source=dict(en=CREDIT, zh=CREDIT),
    )
    return site, ",".join(f"{value / 1000:.3f}" for value in bounds)


def clear_replies(folder: Path) -> None:
    """Removing a square also removes the saved map replies, which show the area around it."""
    with suppress(FileNotFoundError):
        for reply in (folder / CACHE).iterdir():
            fs.retry_sharing(partial(reply.unlink, missing_ok=True))


def _confirm(operators: tuple[Operator, ...], yes: bool) -> None:
    countries = {GEOFABRIK: "Germany", VK_MAPS: "Russia", COFFEE: "Austria"}
    if len(operators) > 1 and yes:
        print(
            "Automatic selection checks one server at a time without coordinates. "
            "If one fails, the next may receive the area.\n"
            "Each listed operator may see the rounded map area and your IP address:",
            file=sys.stderr,
        )
        notice = ""
    elif len(operators) > 1:
        # Consent names one recipient. Each later operator gets its own question.
        print(
            "Automatic selection checks one server at a time without coordinates. "
            "If one fails, you'll be asked before another receives the area.",
            file=sys.stderr,
        )
        operators, notice = operators[:1], " will see the rounded map area and your IP address."
    else:
        notice = " will see the rounded map area and your IP address."
    for provider, endpoint in operators:
        country = countries.get(endpoint, "country unknown")
        print(f"{provider} ({country}){notice}\n{endpoint}", file=sys.stderr, flush=True)
    if yes:
        return
    print(
        f"Type {CONFIRMATION} to send this request. Anything else cancels. ",
        file=sys.stderr,
        end="",
        flush=True,
    )
    try:
        if input().strip() == CONFIRMATION:
            return
    except (EOFError, KeyboardInterrupt, OSError):
        pass
    raise PlaceRefusal(Failure.CANCELLED)


def _existing(root: Path, site: dict[str, Any]) -> Pack | None:
    for existing in local_packs(root):
        try:
            current = json.loads(asset(root, existing, "pack.json")[0])["site"]
        except (PlaceRefusal, FileNotFoundError):
            continue
        if all(current.get(k) == v for k, v in site.items()):
            return existing
    return None


def _mark(request: BinaryIO) -> None:
    request.seek(0)
    request.write(str(time.time()).encode("ascii"))
    request.truncate()


def _reserve(folder: Path, operators: tuple[Operator, ...], yes: bool | None) -> int:
    """Under the build lock, return the wait in ms or record one authorised request."""
    with private_file(folder / ".request") as request:
        remaining = REQUEST_INTERVAL - (time.time() - float(request.read(32) or 0))
        if remaining > 0:
            return math.ceil(remaining * 1000)
        if yes is not None:
            _confirm(operators, yes)
        _mark(request)
    return 0


def _parse(raw: bytes, *, geojson: bool = False) -> tuple[dict[str, Any], str]:
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        raise _Retry() from None
    if type(parsed) is not dict:
        raise _Retry()
    source = cast(dict[str, Any], parsed)
    if source.get("remark") is not None:
        raise _Retry()
    if geojson:
        try:
            source = postpass.convert(source)
        except PlaceRefusal:
            raise _Retry() from None
    if type(source.get("elements")) is not list:
        raise _Retry()
    if source["elements"]:
        try:
            if not isinstance(source["osm3s"]["timestamp_osm_base"], str):
                raise _Retry()
        except (KeyError, TypeError):
            raise _Retry() from None
    return source, hashlib.sha256(raw).hexdigest()


def _probe(fetch: Fetch, endpoint: str, end: float) -> None:
    """Check reachability without a location. Never log or store status replies."""
    deadline = min(end, time.monotonic() + PROBE_SECONDS)
    raw = fetch(None, endpoint, deadline)
    if time.monotonic() >= deadline:
        raise PlaceRefusal(TIMEOUT)
    if endpoint == COFFEE:
        _parse(raw)


def _route(folder: Path, first: Operator) -> tuple[Operator, ...]:
    """Read only an allowlisted ID. A damaged preference can never supply a URL."""
    preferred = first
    with suppress(OSError, ValueError, QuoteMemError):
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(fs.open_private_file(folder / PREFERENCE, flags), "rb") as saved:
            preferred = OPERATOR_ENDPOINTS[Provider(saved.read(32).decode("ascii"))]
    return tuple(dict.fromkeys((preferred, first, *OPERATOR_ENDPOINTS.values())))


class _Request:
    """One consent, one rounded area and one deadline shared across all attempts."""

    def __init__(self, folder: Path, box: str, operator: Operator, fallback: bool) -> None:
        self.folder = folder
        self.box = box
        self.operators = _route(folder, operator) if fallback else (operator,)
        self.operator = self.operators[0]
        self.cache: Path | None = None
        if any(url == GEOFABRIK for _, url in self.operators):
            key = hashlib.sha256(postpass.query(box).encode()).hexdigest()
            self.cache = folder / CACHE / key
        self.cached = False
        self.failures: list[dict[str, str]] = []

    @property
    def provider(self) -> Provider | None:
        return next((k for k, v in OPERATOR_ENDPOINTS.items() if v == self.operator), None)

    def reserve(self, yes: bool | None) -> int:
        if self.cache:
            fs.ensure_private_directory(self.cache.parent)
            if self.cache.exists():
                self.cached = True
                self.operator = OPERATOR_ENDPOINTS[Provider.GEOFABRIK]
                return 0
        return _reserve(self.folder, self.operators, yes)

    def _save(self, path: Path, raw: bytes) -> None:
        pending = self.folder / CACHE_TEMP
        try:
            with private_file(pending) as output:
                output.write(raw)
                output.truncate()
            fs.retry_sharing(lambda: pending.replace(path))
        finally:
            pending.unlink(missing_ok=True)

    def load(
        self, end: float, fetch: Fetch,
        pause: Callable[[float], None], *, automatic_yes: bool | None = None,
    ) -> tuple[dict[str, Any], str]:
        if self.cached and self.cache:
            flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(fs.open_private_file(self.cache, flags), "rb") as saved:
                raw = saved.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise PlaceRefusal("invalid_map")
            return _parse(raw, geojson=True)
        automatic = len(self.operators) > 1
        if automatic and automatic_yes is None:
            raise PlaceRefusal("consent_required")
        attempts, delay = (2, REQUEST_INTERVAL) if self.cache else (MAX_ATTEMPTS, RETRY_SECONDS)
        route = self.operators if automatic else self.operators * attempts
        for index, operator in enumerate(route):
            self.operator = operator
            endpoint = operator[1]
            geojson = endpoint == GEOFABRIK
            if time.monotonic() >= end:
                raise PlaceRefusal(TIMEOUT)
            limit = end
            try:
                if automatic:
                    if index and not automatic_yes:
                        # Time spent reading the question does not count against the map.
                        asked = time.monotonic()
                        _confirm((operator,), False)
                        end += time.monotonic() - asked
                    _report(self)
                    # Share time left, so a slow first server cannot consume the entire build.
                    now = time.monotonic()
                    limit = now + (end - now) / (len(route) - index)
                    _probe(fetch, endpoint, limit)
                if automatic or index:
                    with private_file(self.folder / ".request") as request:
                        _mark(request)
                raw = fetch(self.box, endpoint, limit)
                result = _parse(raw, geojson=geojson)
                if time.monotonic() >= limit:
                    raise PlaceRefusal(TIMEOUT)
            except (PlaceRefusal, httpx.HTTPError, zlib.error) as error:
                if automatic:
                    code = _error(error)
                    if code not in (UNREACHABLE, BUSY_SERVICE, TIMEOUT):
                        raise
                    self.failures.append(dict(operator=str(self.provider), error=code))
                    _report(self)
                    if index + 1 == len(route):
                        raise
                else:
                    if not isinstance(error, _Retry) or index + 1 == len(route):
                        raise
                    if time.monotonic() + delay >= end:
                        raise PlaceRefusal(TIMEOUT) from None
                    pause(delay)
                continue
            if geojson and self.cache:
                self._save(self.cache, raw)
            if self.provider is not None:
                # Preference is optional. Never persist a custom endpoint or a location.
                with suppress(OSError, QuoteMemError):
                    with private_file(self.folder / PREFERENCE) as output:
                        output.write(self.provider.encode("ascii"))
                        output.truncate()
            return result
        raise PlaceRefusal(BUSY_SERVICE)


def _problem(name: str, code: str) -> str:
    if code == UNREACHABLE:
        return f"Can't reach {name} from this network."
    if code == TIMEOUT:
        return f"{name} took too long."
    return f"{name} is busy."


def _report(request: _Request) -> None:
    name = request.operator[0]
    if request.failures and request.failures[-1]["operator"] == request.provider:
        message = _problem(name, request.failures[-1]["error"])
    else:
        message = f"Trying {name}."
    print(message, file=sys.stderr, flush=True)


def _suggest(request: _Request, code: str) -> None:
    if request.cached:
        print("The saved map is unreadable. Remove the square and retry.", file=sys.stderr)
        return
    if len(request.operators) > 1:
        print("None of the map services answered. Nothing was saved. Try again later or "
              "choose one with --operator. If your network blocks services abroad, "
              "use a proxy or VPN.", file=sys.stderr)
        return
    current = request.provider
    choices = list(OPERATOR_ENDPOINTS)
    other = choices[(choices.index(current) + 1) % len(choices)] if current else choices[0]
    message = _problem(request.operator[0], code)
    print(f"{message} Try {OPERATOR_ENDPOINTS[other][0]} with --operator {other}.", file=sys.stderr)


def _install(
    root: Path, site: dict[str, Any], source: dict[str, Any], source_digest: str, path: Path,
    operator: tuple[str, str],
    progress: Callable[[BuildPhase], None] | None = None,
) -> dict[str, object]:
    from .scene import Square, render

    site["name"] = name = PREFIX + secrets.token_hex(16)
    square = Square(site)
    square.collect(source["elements"])
    if not progress and square.sparse:
        print(
            "The map has few buildings here; the square will look bare.",
            file=sys.stderr,
            flush=True,
        )
    files = render(square, source, source_digest, operator, progress)
    if progress:
        progress(BuildPhase.PACKING)
    total = sum(map(len, files.values()))
    if total > MAX_BYTES:
        raise PlaceRefusal(Failure.REFUSED)
    with private_file(path) as output:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for leaf, data in files.items():
                archive.writestr(name + "/" + leaf, data)
        size = output.tell()
        output.seek(0)
        hasher = hashlib.sha256()
        while chunk := output.read(65536):
            hasher.update(chunk)
        digest = hasher.hexdigest()
    pack = Pack(
        name,
        VERSION,
        "",
        size,
        total,
        digest,
        hashlib.sha256(files["pack.json"]).hexdigest(),
        CREDIT,
    )
    if progress:
        progress(BuildPhase.VERIFY)
    row = Place(root, pack).change(Action.INSTALL, local=path)
    if progress:
        row["sparse"] = square.sparse
    return row


@contextmanager
def _exclusive(root: Path) -> Iterator[Path]:
    root.parent.mkdir(parents=True, exist_ok=True)
    folder = places_directory(root)
    fs.ensure_private_directory(root)
    fs.ensure_private_directory(folder)
    with private_file(folder / ".build") as lock:
        if not try_lock(lock):
            raise PlaceRefusal("busy")
        yield folder


def install(place: Place) -> tuple[int, dict[str, object]]:
    """Serialize console install admission with the build's check for active downloads."""
    try:
        with _exclusive(place.root):
            return 202, place.change(Action.INSTALL, background=True)
    except PlaceRefusal:
        return 409, dict(code="busy")
    except (OSError, ValueError, QuoteMemError) as error:
        return 500, dict(code=failure_code(error))


def build(root: Path, options: argparse.Namespace) -> dict[str, object]:
    """Validate one region, build a private ZIP and publish through the ordinary installer."""
    try:
        # An unattended --yes alone never expands permission to additional recipients.
        choice = options.operator or (Provider.GEOFABRIK if options.yes else AUTO_OPERATOR)
        fallback = choice == AUTO_OPERATOR and not options.overpass
        operator = _operator(Provider.GEOFABRIK if fallback else choice, options.overpass)
        label = _input(options.name, "Local name: ")
        lat, lon = map(float, _input(options.center, "Center LAT,LON: ").split(","))
        bearing = AUTO_BEARING if options.bearing is None else float(options.bearing)
        site, box = _site(label, lat, lon, int(options.radius), bearing, str(options.zone))
        with _exclusive(root) as folder:
            path = folder / ".local.zip"
            path.unlink(missing_ok=True)
            try:
                if existing := _existing(root, site):
                    return Place(root, existing).view()
                request = _Request(folder, box, operator, fallback)
                if request.reserve(options.yes):
                    raise PlaceRefusal("rate_limited")
                end = time.monotonic() + BUILD_SECONDS
                try:
                    source, digest = request.load(
                        end, _fetch, time.sleep, automatic_yes=options.yes
                    )
                except (PlaceRefusal, httpx.HTTPError, zlib.error) as error:
                    code = _error(error)
                    if code in (UNREACHABLE, BUSY_SERVICE, TIMEOUT):
                        _suggest(request, code)
                    return dict(state=State.FAILED, error=code)
                if fallback and not request.cached:
                    print(f"Map supplied by {request.operator[0]}.", file=sys.stderr)
                return _install(root, site, source, digest, path, request.operator)
            finally:
                path.unlink(missing_ok=True)
    except PlaceRefusal as error:
        return dict(state=State.FAILED, error=str(error))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        OverflowError,
        getpass.GetPassWarning,
        AttributeError,
        QuoteMemError,
        httpx.HTTPError,
        EOFError,
        zlib.error,
    ) as error:
        return dict(state=State.FAILED, error=failure_code(error))


def _discard(folder: Path) -> None:
    """Only the holder of .build may remove an unpublished generation."""
    stage = folder / STAGING
    if stage.exists():
        fs.validate_private_path(stage, directory=True)
        fs.retry_sharing(lambda: shutil.rmtree(stage))
    (folder / ".local.zip").unlink(missing_ok=True)
    (folder / CACHE_TEMP).unlink(missing_ok=True)


def recover_build(root: Path) -> None:
    """Reap a crashed worker on startup without disturbing a live command or service."""
    folder = places_directory(root)
    with suppress(OSError, ValueError, QuoteMemError):
        fs.validate_private_path(root, directory=True)
        fs.validate_private_path(folder, directory=True)
        if any((folder / leaf).exists() for leaf in (STAGING, ".local.zip", CACHE_TEMP)):
            with private_file(folder / ".build") as lock:
                if try_lock(lock):
                    _discard(folder)


async def _download(box: str | None, endpoint: str, end: float) -> bytes:
    async with httpx.AsyncClient(**_options(end, asynchronous=True)) as client:
        reply = await client.send(_query(box, endpoint), stream=True, auth=None)
        async with aclosing(reply) as response:
            data = _Map(response, end)
            async for chunk in response.aiter_raw(chunk_size=65536):
                data.add(chunk)
            return data.finish()


def _error(error: Exception) -> str:
    """Only fixed codes cross the worker boundary, even for unexpected map content."""
    if isinstance(
        error,
        httpx.ConnectTimeout | httpx.NetworkError | httpx.ProxyError | httpx.RemoteProtocolError,
    ):
        return UNREACHABLE
    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, zlib.error):
        return BUSY_SERVICE
    if isinstance(error, PlaceRefusal):
        return {
            BUSY_SERVICE: BUSY_SERVICE,
            "timeout": "timeout",
            "rate_limited": BUSY_SERVICE,
            "invalid_map": BUSY_SERVICE,
            Failure.CANCELLED: Failure.CANCELLED,
            Failure.NETWORK: BUSY_SERVICE,
            "too_dense": "too_dense",
            "no_clear_view": "no_clear_view",
            "no_buildings": "nothing_there",
            Failure.DISK_FULL: Failure.DISK_FULL,
        }.get(str(error), Failure.REFUSED)
    return failure_code(error)


class Builds:
    """One service's last build. Only the worker retains private inputs.

    The service itself keeps a keyed digest of the last area, never the area or a consent.
    """

    def __init__(self, stopping: Callable[[], bool]) -> None:
        self._thread: threading.Thread | None = None
        self._stopping = stopping
        self.admission = threading.Lock()
        self._gate = threading.Lock()
        self._cancel = threading.Event()
        self._state: dict[str, object] | None = None
        self._end = 0.0
        self._area = b""
        # A per-service key, so the remembered area cannot be guessed from its digest.
        self._key = secrets.token_bytes(32)
        self._failed: dict[str, str] = {}
        self._pending: Provider | None = None

    def _fail(self, code: str) -> None:
        """Under the gate, count the distinct operators that failed for one area."""
        assert self._state
        provider = self._pending
        if provider and code in (UNREACHABLE, BUSY_SERVICE, TIMEOUT, Failure.NETWORK):
            self._state["operator"] = provider
            self._failed[provider] = code
            self._state["failures"] = [
                dict(operator=key, error=value) for key, value in self._failed.items()
            ]
            if len(self._failed) == len(Provider):
                code = "all_failed"
        else:
            self._failed.clear()
        self._state.update(state=State.FAILED, error=code)

    def _running(self) -> bool:
        if not self._state or self._state["state"] != RUNNING:
            return False
        if self._stopping() or not threading.main_thread().is_alive():
            self._state.update(state=Failure.CANCELLED)
            self._cancel.set()
        elif time.monotonic() >= self._end:
            self._fail(TIMEOUT)
        else:
            return True
        return False

    def status(self) -> dict[str, object] | None:
        with self._gate:
            self._running()
            return self._state.copy() if self._state else None

    def close(self) -> None:
        self.cancel()
        if self._thread:
            self._thread.join()

    def cancel(self) -> tuple[int, dict[str, object]]:
        with self._gate:
            if not self._running() or not self._state:
                return 409, dict(code="nothing_running")
            self._state.update(state=Failure.CANCELLED)
            self._cancel.set()
            return 200, dict(build=self._state.copy())

    def _check(self, phase: BuildPhase | None = None) -> None:
        with self._gate:
            if not self._running() or not self._state:
                raise PlaceRefusal(Failure.CANCELLED)
            if phase:
                self._state["phase"] = phase

    def _pause(self, delay: float) -> None:
        self._cancel.wait(delay)
        self._check()

    async def _fetch(self, box: str | None, endpoint: str, end: float) -> bytes:
        # Cancel even during connect or a wait for the first response byte.
        self._check()
        task = asyncio.create_task(_download(box, endpoint, end))
        try:
            while not task.done():
                await asyncio.wait([task], timeout=0.1)
                self._check()
                if time.monotonic() >= end:
                    raise PlaceRefusal(TIMEOUT)
            return task.result()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _worker(
        self, request: _Request, site: dict[str, Any],
        existing: Pack | None, owned: ExitStack, asked: service_log.LogId | None,
    ) -> None:
        folder = request.folder
        stage = folder / STAGING
        with owned, service_log.working(asked):
            try:
                if existing:
                    self._check(BuildPhase.VERIFY)
                    source = json.loads(asset(folder.parent, existing, "SOURCES.json")[0])
                    sparse = "Sparse building coverage." in source["estimates"]
                    name = existing.name
                else:
                    source, digest = request.load(
                        self._end,
                        lambda box, url, end: asyncio.run(self._fetch(box, url, end)),
                        self._pause,
                    )
                    with self._gate:
                        self._pending = None
                        self._failed.clear()
                    self._check(BuildPhase.LAYOUT)
                    fs.ensure_private_directory(stage)
                    row = _install(
                        stage, site, source, digest, stage / ".local.zip", request.operator,
                        self._check,
                    )
                    if row["state"] != State.READY:
                        raise PlaceRefusal(str(row["error"]))
                    name, sparse = str(row["id"]), row["sparse"]

                def publish() -> None:
                    # Serialize each rename with cancel, releasing the gate between attempts.
                    with self._gate:
                        if self._running() and self._state:
                            if not existing:
                                (stage / "places" / name).rename(folder / name)
                            self._state.update(
                                state=State.READY, phase=BuildPhase.READY, place=name, sparse=sparse
                            )

                fs.retry_sharing(publish)
            except Exception as error:
                with self._gate:
                    if self._running() and self._state:
                        self._fail(_error(error))
                        service_log.fault(service_log.Place.PLACES, error, told=True)
            finally:
                with suppress(OSError, ValueError, QuoteMemError):
                    _discard(folder)

    def start(self, root: Path, request: dict[str, object]) -> tuple[int, dict[str, object]]:
        """Custom endpoints and hidden prompts require the command line."""
        if self._stopping():
            return 409, dict(code="stopping")
        form = request.get(BUILD)
        if len(request) != 2 or not isinstance(form, dict):
            return 400, dict(code="invalid_request", field=BUILD)
        fields = cast(dict[str, object], form)
        if fields.get("consent") is not True:
            return 400, dict(code="consent_required")
        provider = fields.get("operator")
        if not isinstance(provider, str) or provider not in Provider:
            return 400, dict(code="unknown_operator")
        label = fields.get("name")
        if not isinstance(label, str) or "//" in label:
            return 400, dict(code="invalid_request", field="name")
        # Do not retain a private label in urllib's parsed URL cache.
        prefix, colon, rest = label.strip().partition(":")
        if (colon and prefix and prefix[0] in string.ascii_letters and rest
                and not rest[0].isspace() and all(c in scheme_chars for c in prefix)):
            return 400, dict(code="invalid_request", field="name")
        try:
            site, box = _site(
                label, fields.get("latitude"), fields.get("longitude"),
                fields.get("radius"), fields.get("bearing"), fields.get("zone"),
            )
        except _Invalid as error:
            return 400, dict(code="invalid_request", field=error.field)
        # The page authorises exactly one named recipient per submission.
        if len(fields) != 8:
            return 400, dict(code="invalid_request", field=BUILD)
        operator = _operator(provider)
        try:
            with ExitStack() as owned:
                folder = owned.enter_context(_exclusive(root))
                for pack in PACKS.values():
                    if Place(root, pack).view()["state"] in (State.DOWNLOADING, State.CHECKING):
                        return 409, dict(code="busy")
                _discard(folder)
                existing = _existing(root, site)
                plan = _Request(folder, box, operator, fallback=False)
                with self.admission, self._gate:
                    if self._stopping():
                        return 409, dict(code="stopping")
                    if not existing and (wait := plan.reserve(None)):
                        return 429, dict(code="rate_limited", retry_after_ms=wait)
                    area = hashlib.blake2b(box.encode(), key=self._key).digest()
                    if (area != self._area or not self._state
                            or self._state.get("state") != State.FAILED
                            or self._state.get("error") == "all_failed"):
                        self._failed.clear()
                    self._area = area
                    self._pending = None if existing or plan.cached else Provider(provider)
                    self._cancel.clear()
                    self._end = time.monotonic() + BUILD_SECONDS
                    self._state = dict(
                        state=RUNNING, started_at_ms=int(time.time() * 1000),
                        error=None, place=None, sparse=False, phase=BuildPhase.MAP,
                    )
                    locks = owned.pop_all()
                    try:
                        worker = threading.Thread(
                            target=self._worker, name="place-build", daemon=False,
                            args=(plan, site, existing, locks, service_log.asking()),
                        )
                        worker.start()
                        self._thread = worker
                    except RuntimeError:
                        locks.close()
                        self._state.update(state=State.FAILED, error=Failure.REFUSED)
                        raise
                    return 202, dict(build=self._state.copy())
        except PlaceRefusal:
            return 409, dict(code="busy")
        except Exception as error:
            return 500, dict(code=_error(error))
