"""The console's sign-in: one-time codes and sessions, in memory only.

The console page holds no token. ``quotemem open`` and the tray icon ask the service, with
its bearer token, for a code (``POST /agent/console/code``) and open the console with the
code in the URL fragment; the page trades it once (``POST /console/api/session``) for a
session: a cookie and a page key. Every later API request carries both, the key in the header
``x-quotemem-console``. Cookies are shared by every port of a host, so another program on
this computer that a browser visits may receive the cookie; the key lives only in the
page (its origin includes the port), so the cookie alone is not a session. The code is in
the browser's command line, which other users can read on Linux; there the session route
refuses a connection another user opened before it trades the code (``peer``).

- A code is 64 hex digits from the system's secure random source, valid for 60 seconds
  from minting and once; at most 16 are outstanding (minting a 17th drops the oldest). A
  code presented again within its 60 seconds ends the session it was traded for: whoever
  traded it first, when it was not the page, loses that session as soon as the page tries.
  The minute is counted from minting, not from the browser's arrival: the code rides in the
  URL fragment, so the first time the service sees it is the trade itself, and a longer
  unused life would give a link left in a command line, a history or a clipboard longer too.
- A page that came with a code the service minted in the last 10 minutes, once that code
  has expired or been traded, may ask once for a fresh sign-in (`reopen`): the service's own
  tray icon then opens a new window with a new code, on the section the old one was minted
  for. The page never receives a code, and fresh sign-ins are at least 5 seconds apart.
  Both spans are elapsed time (the monotonic clock), so changing the wall clock moves
  neither.
- A session is 64 more hex digits and a key of 64 more, valid for 12 hours; at most 32
  exist (a 33rd drops the oldest). Codes and sessions are lost when the service stops.
- Every lookup compares the presented value with each held one in constant time
  (`hmac.compare_digest`), and goes through all of them.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import math
import re
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, TypeGuard

CODE_TTL_MS: Final = 60_000
MAX_CODES: Final = 16
REOPEN_TTL_MS: Final = 600_000
"""How long after its minting a code that expired or was traded may still ask, once, for a
fresh sign-in (`ConsoleAuth.reopen`)."""
REOPEN_GAP_MS: Final = 5_000
"""The least time between two fresh sign-ins, so a stale link cannot flood the desktop."""
SESSION_TTL_MS: Final = 43_200_000
MAX_SESSIONS: Final = 32
_SECRET = re.compile(r"[0-9a-f]{64}")


def _valid_secret(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _SECRET.fullmatch(value) is not None


def _same(held: str, presented: str) -> bool:
    return hmac.compare_digest(held.encode("ascii"), presented.encode("ascii"))


def _find(held: Sequence[str], presented: str) -> int | None:
    """The index of ``presented`` among the held values, comparing each in constant time."""
    found: int | None = None
    for index, value in enumerate(held):
        if _same(value, presented):
            found = index
    return found


@dataclass(frozen=True)
class Reopen:
    """A stale code's ask for a fresh sign-in (`ConsoleAuth.reopen`)."""

    wait_ms: int
    """0 when the fresh sign-in is granted now, which spends the code's ask; else the
    milliseconds until one may be granted."""
    section: str | None
    """The console section the code was minted to open; None for the first page."""


class ConsoleAuth:
    """One service's console codes and sessions; thread-safe.

    Args:
        clock_ms: The wall clock in epoch milliseconds.
        monotonic_ms: A monotonic clock in milliseconds, for the spans of fresh sign-ins.
    """

    def __init__(self, *, clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                 monotonic_ms: Callable[[], int] = lambda: time.monotonic_ns() // 1_000_000,
                 ) -> None:
        self._clock_ms = clock_ms
        self._monotonic_ms = monotonic_ms
        self._lock = threading.Lock()
        self._codes: list[tuple[str, int]] = []
        self._spent: list[tuple[str, int, str]] = []
        """Traded codes until they would have expired, with the session each gave."""
        self._sessions: list[tuple[str, str, int]] = []
        self._minted: list[tuple[str, int, str | None]] = []
        """Codes minted in the last `REOPEN_TTL_MS` that have not asked for a fresh sign-in,
        with their minting time (monotonic) and section; at most `MAX_CODES`."""
        self._reopened: int | None = None
        """When the last fresh sign-in was granted (monotonic); None before the first."""

    def mint_code(self, section: str | None = None) -> str:
        """A new one-time code, valid for 60 seconds, for a link that opens ``section`` of
        the console (None: its first page); a fresh sign-in it asks for opens there too."""
        code = secrets.token_hex(32)
        with self._lock:
            now, since = self._clock_ms(), self._monotonic_ms()
            self._codes = [entry for entry in self._codes if entry[1] > now]
            self._codes.append((code, now + CODE_TTL_MS))
            del self._codes[:-MAX_CODES]
            self._minted = [entry for entry in self._minted
                            if entry[1] + REOPEN_TTL_MS > since]
            self._minted.append((code, since, section))
            del self._minted[:-MAX_CODES]
        return code

    def _stale(self, code: str) -> int | None:
        """The index in ``_minted`` of a code that may ask for a fresh sign-in (minted here
        within `REOPEN_TTL_MS`, not yet asked, and no longer live), else None. Under the lock."""
        index = _find([entry[0] for entry in self._minted], code)
        if index is None or self._minted[index][1] + REOPEN_TTL_MS <= self._monotonic_ms():
            return None
        now = self._clock_ms()
        live = _find([entry[0] for entry in self._codes], code)
        if live is not None and self._codes[live][1] > now:
            return None
        return index

    def stale(self, code: object) -> bool:
        """Whether ``code`` may ask for a fresh sign-in now (`reopen`); asks nothing."""
        if not _valid_secret(code):
            return False
        with self._lock:
            return self._stale(code) is not None

    def reopen(self, code: object) -> Reopen | None:
        """Let an expired or traded code ask once for a fresh sign-in.

        Returns:
            None when ``code`` may not ask (unknown, still live, minted more than
            `REOPEN_TTL_MS` ago, or it asked already); else its `Reopen`.
        """
        if not _valid_secret(code):
            return None
        with self._lock:
            index = self._stale(code)
            if index is None:
                return None
            since, section = self._monotonic_ms(), self._minted[index][2]
            wait = 0 if self._reopened is None else self._reopened + REOPEN_GAP_MS - since
            if wait > 0:
                return Reopen(wait, section)
            del self._minted[index]
            self._reopened = since
            return Reopen(0, section)

    def redeem(self, code: object) -> tuple[str, str] | None:
        """Trade a code for a new session id and its page key; None for an unknown, used or
        expired code. A code used within its 60 seconds also ends the session it gave."""
        if not isinstance(code, str) or not _SECRET.fullmatch(code):
            return None
        with self._lock:
            now = self._clock_ms()
            self._spent = [entry for entry in self._spent if entry[1] > now]
            spent = _find([entry[0] for entry in self._spent], code)
            if spent is not None:
                session = self._spent[spent][2]
                index = _find([entry[0] for entry in self._sessions], session)
                if index is not None:
                    del self._sessions[index]
                return None
            index = _find([entry[0] for entry in self._codes], code)
            if index is None:
                return None
            _, expires = self._codes.pop(index)
            if expires <= now:
                return None
            session, key = secrets.token_hex(32), secrets.token_hex(32)
            self._spent.append((code, expires, session))
            del self._spent[:-MAX_CODES]
            self._sessions = [entry for entry in self._sessions if entry[2] > now]
            self._sessions.append((session, key, now + SESSION_TTL_MS))
            del self._sessions[:-MAX_SESSIONS]
            return session, key

    def signed_in(self, session: object) -> bool:
        """Check a cookie for a same-origin, read-only place file request."""
        if not _valid_secret(session):
            return False
        with self._lock:
            index = _find([entry[0] for entry in self._sessions], session)
            return index is not None and self._sessions[index][2] > self._clock_ms()

    def session_ok(self, session: object, key: object) -> bool:
        """Whether ``session`` is a live session id and ``key`` its page key."""
        if not _valid_secret(session) or not _valid_secret(key):
            return False
        with self._lock:
            index = _find([entry[0] for entry in self._sessions], session)
            if index is None:
                return False
            _, held, expires = self._sessions[index]
            return _same(held, key) and expires > self._clock_ms()

    def drop(self, session: object) -> None:
        """End a session (sign out); an unknown one is ignored."""
        if not _valid_secret(session):
            return
        with self._lock:
            index = _find([entry[0] for entry in self._sessions], session)
            if index is not None:
                del self._sessions[index]


PHONE_TTL = 30 * 86400
PHONE_QUESTIONS = 15
"""Questions one phone may ask the assistant in a rolling minute; each costs model calls."""
PAIR_FAILURES = 10
"""Wrong pairing codes one source (`_source`) may send in a rolling minute."""
PAIR_FAILURES_ALL = 1000
"""Wrong pairing codes all sources together may send in a rolling minute.

The code is 128 random bits and at most one is live, for 120 seconds. At this ceiling a
year of guessing is 1000 x 525,960 = 5.3e8 tries, each with a chance of 2**-128 = 2.9e-39:
1.5e-30 in all, so no rate a LAN can reach makes guessing work. The ceiling only bounds
the failures kept (memory and work per try). A lockout of the owner at it takes 100
sources each at their own limit, not one noisy neighbour.
"""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass
class Device:
    """A paired browser. Only the two independent credential digests reach disk."""

    id: str
    browser: str
    first: int
    last: int
    cookie: str = field(repr=False)
    key: str = field(repr=False)
    questions: list[float] = field(default_factory=list[float])

    def wait(self, now: float) -> int:
        """Charge one question or return the remaining seconds of the rolling minute."""
        self.questions = [at for at in self.questions if at > now - 60]
        if len(self.questions) >= PHONE_QUESTIONS:
            return math.ceil(self.questions[0] + 60 - now)
        self.questions.append(now)
        return 0


_BROWSERS = {"Edg": "Edge", "Firefox": "Firefox", "FxiOS": "Firefox",
             "Chrome": "Chrome", "CriOS": "Chrome", "Safari": "Safari"}
_SYSTEM_NAMES = {"Android": "Android", "iPhone": "iOS", "iPad": "iPadOS",
                 "Windows": "Windows", "Mac": "macOS", "Linux": "Linux"}


def _source(client: str) -> str:
    """What failures are counted under: the IPv4 address, or the /64 of an IPv6 one, since
    one host on an IPv6 network can take any number of addresses in its prefix."""
    try:
        ip = ipaddress.ip_address(client.partition("%")[0])
    except ValueError:
        return client
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


Held = asyncio.Task[object] | asyncio.Transport
"""A paired device's request in progress or a connection it used (`PhoneAuth.hold`)."""


def _ended(held: Held) -> bool:
    return held.done() if isinstance(held, asyncio.Task) else held.is_closing()


def _browser(agent: str) -> str:
    system = next((v for k, v in _SYSTEM_NAMES.items() if k in agent), "Other")
    browser = next((v for k, v in _BROWSERS.items() if k in agent), "Browser")
    return f"{browser} · {system}"


class PhoneAuth:
    """One TLS listener's credentials. Calls run synchronously on the service event loop."""

    def __init__(self, devices: list[Device], clock: Callable[[], float] = time.time) -> None:
        self.devices = devices
        self.clock = clock
        self._code = ""
        self._until = 0.0
        self._failed: dict[str, list[float]] = {}
        """Per source (`_source`), the times of its wrong codes in the last minute."""
        self._open: dict[str, set[Held]] = {}
        """Per device id, its requests in progress and the connections it used."""

    def issue(self) -> str:
        """Replace any pending QR. Reissuing does not reset the failure limit."""
        code = secrets.token_hex(16)
        self._code = _digest(code)
        self._until = self.clock() + 120
        return code

    def cancel_pairing(self) -> None:
        """Retire any displayed link without resetting the failed-attempt window."""
        self._code = ""
        self._until = 0.0

    def expire(self) -> None:
        """Discard expired devices even when no new phone pairs."""
        now = self.clock()
        self.devices[:] = [d for d in self.devices if d.first + PHONE_TTL > now]
        self._end_unlisted()

    def redeem(self, code: object, agent: str, client: str) -> tuple[str, str] | None:
        """Consume a valid code once. Throttle failures per source (``client``'s address,
        `PAIR_FAILURES`) and of all sources together (`PAIR_FAILURES_ALL`); a throttled try
        gets the same refusal as a wrong, used or expired code."""
        now = self.clock()
        self._failed = {source: kept for source, times in self._failed.items()
                        if (kept := [at for at in times if at > now - 60])}
        source = _source(client)
        if (len(self._failed.get(source, ())) >= PAIR_FAILURES
                or sum(map(len, self._failed.values())) >= PAIR_FAILURES_ALL):
            return None
        if (not isinstance(code, str) or not code.isascii() or len(code) != 32
                or not _same(self._code, _digest(code)) or now >= self._until):
            self._failed.setdefault(source, []).append(now)
            return None
        self.cancel_pairing()
        self.expire()
        cookie, key = secrets.token_hex(32), secrets.token_hex(32)
        self.devices.append(Device(secrets.token_hex(12), _browser(agent), int(now), int(now),
                                   _digest(cookie), _digest(key)))
        del self.devices[:-MAX_SESSIONS]
        self._end_unlisted()
        return cookie, key

    def lookup(self, cookie: str, key: str | None = None) -> Device | None:
        """Check the static page cookie and, for API requests, its origin-bound key."""
        self.expire()
        index = _find([d.cookie for d in self.devices], _digest(cookie))
        if index is None:
            return None
        device = self.devices[index]
        if key is not None and not _same(device.key, _digest(key)):
            return None
        return device

    def hold(self, device: Device, *held: Held | None) -> None:
        """Keep a request or connection of ``device`` until it ends, so that taking the
        device out (`remove`, expiry, the oldest dropped) ends it at once."""
        kept = {entry for entry in self._open.get(device.id, ()) if not _ended(entry)}
        kept.update(entry for entry in held if entry is not None)
        self._open[device.id] = kept

    def remove(self, device_id: object) -> None:
        """Take a device out: retire any displayed link, cancel the device's requests in
        progress (an assistant answer and its tool reads) and abort its connections."""
        self.cancel_pairing()
        self.devices[:] = [d for d in self.devices if d.id != device_id]
        self._end_unlisted()

    def _end_unlisted(self) -> None:
        listed = {d.id for d in self.devices}
        for device_id in [held for held in self._open if held not in listed]:
            for entry in self._open.pop(device_id):
                if isinstance(entry, asyncio.Task):
                    entry.cancel()
                else:
                    entry.abort()
