"""Choose how the service's provider calls reach the network: direct or through a proxy.

httpx's default (``trust_env``) takes proxies from the environment and, on Windows when
the environment names none, from the current user's system (WinINet) proxy in the
registry. It ignores the registry's bypass list (``ProxyOverride``), even for 127.0.0.1,
and it never checks that the proxy runs. A system proxy left behind by a VPN client or
Clash that is not running is common; every provider call then fails with ``ConnectError``
and the service stays at 503 "probing" (measured on a Windows 11 host with a dead
``127.0.0.1:12001`` system proxy).

The provider clients (`routing.RoutedClient`, `routing.RoutedAsyncClient`) therefore
choose per request:

1. A server on this computer: direct, whatever is set. A proxy would read the request and
   look for the server on its own computer.
2. A proxy named in the environment (``HTTP_PROXY``, ``HTTPS_PROXY`` or ``ALL_PROXY``, any
   case): httpx's own handling, unchanged, ``NO_PROXY`` included.
3. Otherwise, on Windows, the registry proxy for the request's scheme, when the proxy is
   enabled, the host is not in ``ProxyOverride`` and not in ``NO_PROXY``, and the proxy
   accepts a TCP connection (checked at most every `RECHECK_SECONDS`).
4. Otherwise direct.

Each connection asks the other end now and then whether it is still there (`KEEPALIVE`). A
reply may take minutes to begin, and the network of a laptop that slept or changed its place
drops the connection without a word: the call then waited minutes for a reply that no longer
came. Behind a proxy on this computer the other end is that proxy, which is still there.

``NO_PROXY`` alone no longer turns the system proxy off: before, any ``*_proxy`` variable
made Python skip the registry. Other platforms keep httpx's default after rule 1. Proxy
auto-config (PAC, WPAD) is not read, as before.
"""

from __future__ import annotations

import asyncio
import fnmatch
import functools
import ipaddress
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal
from urllib.parse import urlsplit
from urllib.request import getproxies

import httpx

from quotemem.core import service_log

REGISTRY_KEY: Final = "Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings"
"""The current user's WinINet settings: ``ProxyEnable``, ``ProxyServer``, ``ProxyOverride``."""

ENVIRONMENT_PROXIES: Final = ("http_proxy", "https_proxy", "all_proxy")
"""The variables (any case) that name a proxy; httpx reads exactly these schemes."""

_PROXIED: Final = ("http", "https", "all")
"""The schemes httpx takes from the proxies macOS names."""

_LOOPBACK: Final = ("localhost", "*.localhost", "127.0.0.1", "[::1]")
"""This computer, as httpx names the hosts of a mount."""

KEEPALIVE: Final = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1), *(
    (socket.IPPROTO_TCP, getattr(socket, name), value) for name, value in (
        ("TCP_KEEPIDLE", 30), ("TCP_KEEPALIVE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3))
    if hasattr(socket, name))]
"""Socket options that end a connection whose other end is gone a minute after its last byte.
macOS names the idle time ``TCP_KEEPALIVE``, the others ``TCP_KEEPIDLE``."""

PROBE_SECONDS: Final = 1.0
"""How long a proxy has to accept a TCP connection."""

RECHECK_SECONDS: Final = 30.0
"""How long one reading of the registry and the proxies' answers is used."""


@dataclass(frozen=True)
class SystemProxy:
    """The system proxy settings: ``servers`` maps ``http``/``https`` to a proxy URL."""

    servers: Mapping[str, str]
    override: tuple[str, ...] = ()


def parse_servers(text: str) -> dict[str, str]:
    """``ProxyServer`` as proxy URLs by scheme, as WinINet reads it.

    ``host:port`` serves every scheme; ``http=host:port;https=host:port`` names each, and a
    scheme without an entry goes direct. An address without a scheme is an HTTP proxy.
    SOCKS entries are left out: httpx never used them (it reads only ``http``, ``https``
    and ``all``).
    """
    entries = [entry.strip() for entry in text.split(";") if entry.strip()]
    if len(entries) == 1 and "=" not in entries[0]:
        url = _proxy_url(entries[0])
        return {"http": url, "https": url} if url else {}
    servers: dict[str, str] = {}
    for entry in entries:
        scheme, equals, address = entry.partition("=")
        scheme = scheme.strip().lower()
        if equals and scheme in ("http", "https") and (url := _proxy_url(address)):
            servers[scheme] = url
    return servers


def _proxy_url(address: str) -> str | None:
    address = address.strip()
    if not address:
        return None
    url = address if "://" in address else f"http://{address}"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return url if port is not None else f"{url.rstrip('/')}:{80 if parts.scheme == 'http' else 443}"


def parse_override(text: str) -> tuple[str, ...]:
    """``ProxyOverride`` as lower-case entries (``;``-separated)."""
    return tuple(entry.strip().lower() for entry in text.split(";") if entry.strip())


def overridden(host: str, override: tuple[str, ...]) -> bool:
    """Whether ``ProxyOverride`` sends ``host`` direct.

    ``<local>`` matches a host name without a dot; any other entry is a pattern with ``*``
    and ``?`` (``*.corp.example``, ``10.*``), matched without case. A ``scheme://`` prefix
    on an entry is ignored.
    """
    host = host.lower().strip("[]")
    for entry in override:
        if entry == "<local>":
            if "." not in host and ":" not in host:
                return True
            continue
        pattern = entry.split("://", 1)[-1]
        if pattern and fnmatch.fnmatchcase(host, pattern):
            return True
    return False


def loopback(host: str) -> bool:
    """Whether ``host`` is this computer: ``localhost`` or a loopback address."""
    host = host.lower().strip("[]").rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def no_proxy(host: str, value: str) -> bool:
    """Whether a ``NO_PROXY`` value sends ``host`` direct.

    Comma-separated entries: ``*`` (everything), a domain (it and its subdomains, with or
    without a leading ``.`` or ``*.``), an IP address or a network in CIDR notation.
    """
    host = host.lower().strip("[]").rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    for raw in value.split(","):
        entry = raw.strip().lower()
        if not entry:
            continue
        if entry == "*":
            return True
        if "://" in entry:
            entry = urlsplit(entry).hostname or ""
        entry = entry.strip("[]")
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            network = None
        if network is not None:
            if address is not None and address.version == network.version and address in network:
                return True
            continue
        name = entry.lstrip("*").lstrip(".").rstrip(".")
        if name and (host == name or host.endswith(f".{name}")):
            return True
    return False


def environment_proxied(environ: Mapping[str, str]) -> bool:
    """Whether the environment names a proxy (httpx then handles it, as before)."""
    return any(value.strip() and name.lower() in ENVIRONMENT_PROXIES
               for name, value in environ.items())


def no_proxy_value(environ: Mapping[str, str]) -> str:
    """The ``NO_PROXY`` value, the lower-case name first (as Python reads it)."""
    return environ.get("no_proxy") or environ.get("NO_PROXY") or ""


def read_registry(key: str = REGISTRY_KEY) -> SystemProxy | None:
    """The current user's WinINet proxy, or None when it is off, empty or unreadable."""
    if sys.platform != "win32":
        return None
    import winreg

    values: dict[str, object] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as opened:
            for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
                try:
                    values[name], _kind = winreg.QueryValueEx(opened, name)
                except FileNotFoundError:
                    continue
    except OSError:
        return None
    enabled, server, override = (
        values.get("ProxyEnable"), values.get("ProxyServer"), values.get("ProxyOverride"))
    if enabled in (None, 0, "0", "") or not isinstance(server, str):
        return None
    servers = parse_servers(server)
    if not servers:
        return None
    return SystemProxy(servers, parse_override(override if isinstance(override, str) else ""))


def accepts_connection(proxy: str, timeout: float = PROBE_SECONDS) -> bool:
    """Whether ``proxy``'s host and port accept a TCP connection within ``timeout``."""
    parts = urlsplit(proxy)
    if not parts.hostname or parts.port is None:
        return False
    try:
        with socket.create_connection((parts.hostname, parts.port), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass(frozen=True)
class _Reading:
    """One reading: the settings, the proxies that answered, and when it was taken."""

    system: SystemProxy | None
    alive: frozenset[str]
    taken: float


class ProxyChoice:
    """Per request URL, the system proxy to use, or None for direct (rules 3 and 4 above).

    One reading of the settings and of the proxies' answers is reused for
    `RECHECK_SECONDS`, so a proxy started or stopped later is noticed. A proxy skipped
    because it did not answer is logged once, and again once it answers.
    """

    def __init__(
        self, *,
        system: Callable[[], SystemProxy | None] = read_registry,
        reachable: Callable[[str], bool] = accepts_connection,
        environ: Mapping[str, str] = os.environ,
        clock: Callable[[], float] = time.monotonic,
        report: Callable[[Literal["proxy_used", "proxy_skipped"]], None] = service_log.phase,
    ) -> None:
        self._system = system
        self._reachable = reachable
        self._environ = environ
        self._clock = clock
        self._report = report
        self._lock = threading.Lock()
        self._reading: _Reading | None = None
        self._skipped: frozenset[str] = frozenset()

    def direct(self, url: httpx.URL) -> bool:
        """Whether ``url`` goes direct whatever the settings: loopback or ``NO_PROXY``."""
        return loopback(url.host) or no_proxy(url.host, no_proxy_value(self._environ))

    def due(self, url: httpx.URL) -> bool:
        """Whether `proxy_for` would read the settings now (and may wait for a proxy)."""
        reading = self._reading
        return not self.direct(url) and (
            reading is None or self._clock() - reading.taken >= RECHECK_SECONDS)

    def proxy_for(self, url: httpx.URL) -> str | None:
        """The proxy URL for ``url``, or None to go direct."""
        if self.direct(url):
            return None
        reading = self._read()
        system = reading.system
        if system is None or overridden(url.host, system.override):
            return None
        proxy = system.servers.get(url.scheme)
        return proxy if proxy is not None and proxy in reading.alive else None

    def _read(self) -> _Reading:
        with self._lock:
            reading = self._reading
            if reading is not None and self._clock() - reading.taken < RECHECK_SECONDS:
                return reading
            system = self._system()
            proxies = set(system.servers.values()) if system is not None else set[str]()
            alive = frozenset(proxy for proxy in proxies if self._reachable(proxy))
            reading = self._reading = _Reading(system, alive, self._clock())
            skipped = frozenset(proxies - alive)
            for _ in skipped - self._skipped:
                self._report("proxy_skipped")
            for _ in (self._skipped - skipped) & alive:
                self._report("proxy_used")
            self._skipped = skipped
            return reading


class ProviderTransport(httpx.BaseTransport):
    """Sends each request direct or through the proxy its `ProxyChoice` picks."""

    def __init__(self, choice: ProxyChoice) -> None:
        self._choice = choice
        self._direct = httpx.HTTPTransport(socket_options=KEEPALIVE)
        self._proxied: dict[str, httpx.HTTPTransport] = {}
        self._lock = threading.Lock()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Send ``request`` on the transport for its proxy choice."""
        return self._transport(self._choice.proxy_for(request.url)).handle_request(request)

    def _transport(self, proxy: str | None) -> httpx.HTTPTransport:
        if proxy is None:
            return self._direct
        with self._lock:
            transport = self._proxied.get(proxy)
            if transport is None:
                transport = self._proxied[proxy] = httpx.HTTPTransport(
                    proxy=proxy, socket_options=KEEPALIVE)
            return transport

    def close(self) -> None:
        """Close the direct and every proxied transport."""
        with self._lock:
            proxied = list(self._proxied.values())
        for transport in (self._direct, *proxied):
            transport.close()


class AsyncProviderTransport(httpx.AsyncBaseTransport):
    """The asynchronous counterpart; a settings reading runs off the event loop."""

    def __init__(self, choice: ProxyChoice) -> None:
        self._choice = choice
        self._direct = httpx.AsyncHTTPTransport(socket_options=KEEPALIVE)
        self._proxied: dict[str, httpx.AsyncHTTPTransport] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Send ``request`` on the transport for its proxy choice."""
        choice = self._choice
        proxy = (await asyncio.to_thread(choice.proxy_for, request.url)
                 if choice.due(request.url) else choice.proxy_for(request.url))
        if proxy is None:
            transport = self._direct
        elif (transport := self._proxied.get(proxy)) is None:
            transport = self._proxied[proxy] = httpx.AsyncHTTPTransport(
                proxy=proxy, socket_options=KEEPALIVE)
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        """Close the direct and every proxied transport."""
        for transport in (self._direct, *self._proxied.values()):
            await transport.aclose()


@functools.cache
def _shared_choice() -> ProxyChoice:
    """The process's one `ProxyChoice`, so every provider client shares one reading."""
    return ProxyChoice()


def provider_options(
    options: dict[str, Any], *, asynchronous: bool = False,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """A provider client's ``httpx`` options with the rules above.

    Options that give a transport, mounts or a proxy are unchanged. Where the environment or
    macOS names a proxy, httpx's own handling stays. Otherwise the client gets a transport with
    `KEEPALIVE`: a direct one, and on Windows a `ProviderTransport` (an `AsyncProviderTransport`
    when ``asynchronous``) unless ``trust_env`` is False.
    """
    if any(options.get(name) is not None for name in ("transport", "mounts", "proxy")):
        return options
    trusted = options.get("trust_env", True) is not False
    if trusted and (environment_proxied(os.environ if environ is None else environ)
                    or sys.platform == "darwin" and any(map(getproxies().get, _PROXIED))):
        return {**options, "mounts": {f"all://{host}": None for host in _LOOPBACK}}
    if trusted and sys.platform == "win32":
        choice = _shared_choice()
        return {**options, "transport": AsyncProviderTransport(choice) if asynchronous
                else ProviderTransport(choice)}
    direct = httpx.AsyncHTTPTransport if asynchronous else httpx.HTTPTransport
    return {**options, "transport": direct(trust_env=trusted, socket_options=KEEPALIVE)}
