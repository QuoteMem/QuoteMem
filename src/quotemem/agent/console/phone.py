"""One console's optional TLS endpoint. Only the desktop can change its state."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from starlette.types import Receive, Scope, Send

from quotemem.agent.console.auth import Device, PhoneAuth
from quotemem.agent.console.phone_network import (
    Link,
    addresses,
    certificate,
    private,
)
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import (
    ensure_private_directory,
    read_private,
    replace_private,
    validate_private_path,
)
from quotemem.service.listener import ConnectionLimits, UvicornListener

# A longer pause between two checks means the computer slept: an unknown network may differ.
_SLEEP_SECONDS = 60.0

# These are the only signed-in API routes. The desktop session route never handles a phone.
PHONE_ROUTES = {
    "users": "GET", "memories": "POST", "history": "POST", "provenance": "POST",
    "search": "POST", "sessions": "POST", "messages": "POST", "graph": "POST",
    "graph_mark": "POST", "add": "POST", "add-held": "POST", "add-review": "POST",
    "forget/prepare": "POST", "forget/confirm": "POST", "assist": "POST",
    "assist/stream": "POST", "assist/status": "GET", "neighbourhood": "POST",
    # A phone may look at place models, never build, change or delete one.
    "place-models": "POST", "place-model/job": "POST", "place-model/glb": "POST",
    # The memory web: the places this computer holds (the list only: getting, building or
    # removing one is a POST), the figure chosen for each subject, and the ideas of Lyon's shop.
    "places": "GET", "figures/index": "POST", "figures": "POST", "shop": "POST",
}
"""Each route with its one method. Any other route or method of a phone is refused."""
PHONE_PAGES = frozenset({"index.html", "assist.html", "universe/index.html"})
"""The pages a paired phone may open: the memories, the 3D views, and the assistant they frame."""


class PhoneAction(StrEnum):
    ON = "on"
    OFF = "off"
    STATUS = "status"
    PAIR = "pair"
    REMOVE = "remove"


@dataclass
class Settings:
    """An empty address means off. Never persist a QR or a bearer credential."""

    address: str = ""
    network: str = ""
    port: int = 0
    devices: list[Device] = field(default_factory=list[Device])


class Phone:
    """Own the second socket on the service loop. Never bind the agent gateway."""

    def __init__(self, data: Path,
                 serve: Callable[[Scope, Receive, Send, PhoneAuth], Awaitable[None]]) -> None:
        self.folder = data / "phone"
        self._path = self.folder / "settings.json"
        self._serve = serve
        self.settings = Settings()
        self.listener: UvicornListener | None = None
        self.auth: PhoneAuth | None = None
        self.fingerprint = ""
        self._lock = asyncio.Lock()
        self._watch: asyncio.Task[None] | None = None
        self._closed = False
        self._started = False
        self._saved = 0.0
        self._choices: dict[str, Link] = {}
        self._checked = 0.0
        # The open listener's own subnet. Only its clients may connect.
        self.subnet: ipaddress.IPv4Network | ipaddress.IPv6Network | None = None

    @property
    def host(self) -> str:
        ip = self.settings.address
        return f"[{ip}]:{self.settings.port}" if ":" in ip else f"{ip}:{self.settings.port}"

    def admits(self, client: str) -> bool:
        """Only a peer on the bound interface's own subnet, never a container or VPN peer."""
        return (private(client) and self.subnet is not None
                and ipaddress.ip_address(client) in self.subnet)

    def save(self) -> None:
        """Persist only private, installation-local phone state."""
        ensure_private_directory(self.folder)
        replace_private(self._path, json.dumps(asdict(self.settings)).encode())
        self._saved = time.time()

    def seen(self, device: Device) -> None:
        device.last = int(time.time())
        if device.last - self._saved >= 30:
            self.save()

    def start(self) -> None:
        """Restore only after the service has acquired the data folder."""
        try:
            validate_private_path(self.folder, directory=True)
            raw = json.loads(read_private(self._path))
            self.settings = Settings(raw["address"], raw["network"], raw["port"],
                                     [Device(**d) for d in raw["devices"]])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, QuoteMemError):
            self.settings = Settings()
        self._started = True
        self._watch = asyncio.create_task(self._monitor())

    async def _monitor(self) -> None:
        told = False
        while not self._closed:
            if self.settings.address:
                setting = self.settings
                choices = await asyncio.to_thread(addresses)
                async with self._lock:
                    if self.settings is setting and not self._closed:
                        try:
                            await self._refresh(choices)
                            told = False
                        except (OSError, ValueError) as error:
                            if not told:  # It is tried again every five seconds.
                                service_log.fault(service_log.Place.PHONE, error)
                            told = True
                            await self._stop()
            await asyncio.sleep(5)

    async def _stop(self, *, disable: bool = False) -> None:
        listener, self.listener = self.listener, None
        if self.auth is not None:
            self.auth.cancel_pairing()
        self.auth = None
        self.fingerprint = ""
        self.subnet = None
        if listener is not None:
            listener.withdraw()
        try:
            if disable:
                self.settings = Settings()
                self.save()
        finally:
            if listener is not None:
                while not await listener.drain(time.monotonic() + 1):
                    await asyncio.sleep(0.05)

    async def close(self) -> None:
        """Stop for service shutdown without changing the owner's choice."""
        if self._closed:
            return
        self._closed = True
        async with self._lock:
            if self._watch is not None:
                self._watch.cancel()
                await asyncio.gather(self._watch, return_exceptions=True)
                self._watch = None
            await self._stop()
            if self.settings.address:
                self.save()

    async def _open(self) -> None:
        setting = self.settings
        ensure_private_directory(self.folder)
        tls, fingerprint = certificate(self.folder, setting.address)
        auth = PhoneAuth(setting.devices)

        async def entry(scope: Scope, receive: Receive, send: Send) -> None:
            if self.auth is not auth:
                await send({"type": "http.response.start", "status": 403, "headers": []})
                await send({"type": "http.response.body", "body": b""})
                return
            await self._serve(scope, receive, send, auth)

        listener = UvicornListener(entry, host=setting.address, port=setting.port, tls=tls,
                                   limits=ConnectionLimits())
        try:
            await listener.start(time.monotonic() + 5)
            setting.port = listener.port
            self.save()
        except BaseException:
            listener.withdraw()
            await listener.drain(time.monotonic() + 5)
            raise
        self.auth, self.listener, self.fingerprint = auth, listener, fingerprint

    async def _bind(self, link: Link) -> None:
        self.subnet = ipaddress.ip_interface(f"{self.settings.address}/{link.prefix}").network
        self._checked = time.time()
        try:
            await self._open()
        except BaseException:
            self.subnet = None
            raise

    async def _refresh(self, choices: dict[str, Link]) -> None:
        """Reopen on its own only on the same known network. An unknown network stays open
        only while the address never left and the computer did not sleep."""
        self._choices = choices
        setting = self.settings
        link = choices.get(setting.address)
        now, last = time.time(), self._checked
        self._checked = now
        if (self._closed or not private(setting.address) or link is None
                or link.network != setting.network
                or not setting.network and (self.listener is None or now - last > _SLEEP_SECONDS)):
            await self._stop()
        elif self.listener is None:
            await self._bind(link)
        else:
            self.listener.require_ready()

    async def manage(self, request: dict[str, object]) -> dict[str, Any]:
        """Keep OS discovery outside the lock so Off and Remove never queue behind it."""
        action = PhoneAction(request.get("action"))
        setting = self.settings
        choices = None
        if action not in (PhoneAction.OFF, PhoneAction.REMOVE):
            choices = await asyncio.to_thread(addresses)
        async with self._lock:
            if self._closed or not self._started:
                raise ValueError("Service stopping")
            if action == PhoneAction.OFF:
                await self._stop(disable=True)
            elif action == PhoneAction.REMOVE:
                devices = self.settings.devices
                devices[:] = [d for d in devices if d.id != request.get("id")]
                if self.auth is not None:
                    # It also ends the device's open requests and connections at once.
                    self.auth.remove(request.get("id"))
                self.save()
            elif setting is self.settings and choices is not None:
                await self._refresh(choices)
            choices = self._choices
            address = request.get("address")
            if action == PhoneAction.ON and setting is self.settings and not setting.address:
                if address is None and len(choices) == 1:
                    address = next(iter(choices))
                if isinstance(address, str) and address in choices and private(address):
                    previous = self.settings
                    self.settings = Settings(address, choices[address].network)
                    try:
                        await self._bind(choices[address])
                    except BaseException:
                        self.settings = previous
                        raise
            elif (action == PhoneAction.ON and setting is self.settings and self.listener is None
                  and address in (None, setting.address) and setting.address in choices):
                # The owner resumes a paused phone on this network by hand; pairings stay.
                network, setting.network = setting.network, choices[setting.address].network
                try:
                    await self._bind(choices[setting.address])
                except BaseException:
                    setting.network = network
                    raise
            auth = self.auth
            if auth is not None:
                auth.expire()
            result: dict[str, Any] = {
                "active": auth is not None, "enabled": bool(self.settings.address),
                "addresses": list(choices), "address": self.settings.address,
                "host": self.host if auth else "", "fingerprint": self.fingerprint,
                "devices": [{"id": d.id, "browser": d.browser, "first": d.first, "last": d.last}
                            for d in self.settings.devices],
            }
            if action in (PhoneAction.ON, PhoneAction.PAIR) and auth:
                import segno

                link = f"https://{self.host}/console/#pair={auth.issue()}"
                result.update(link=link, qr=segno.make_qr(link).png_data_uri(scale=6))
            return result
