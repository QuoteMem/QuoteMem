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
  and once; at most 16 are outstanding (minting a 17th drops the oldest). A code
  presented again within its 60 seconds ends the session it was traded for: whoever
  traded it first, when it was not the page, loses that session as soon as the page tries.
- A session is 64 more hex digits and a key of 64 more, valid for 12 hours; at most 32
  exist (a 33rd drops the oldest). Codes and sessions are lost when the service stops.
- Every lookup compares the presented value with each held one in constant time
  (`hmac.compare_digest`), and goes through all of them.
"""

from __future__ import annotations

import hmac
import re
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from typing import Final, TypeGuard

CODE_TTL_MS: Final = 60_000
MAX_CODES: Final = 16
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


class ConsoleAuth:
    """One service's console codes and sessions; thread-safe.

    Args:
        clock_ms: The wall clock in epoch milliseconds.
    """

    def __init__(self, *, clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                 ) -> None:
        self._clock_ms = clock_ms
        self._lock = threading.Lock()
        self._codes: list[tuple[str, int]] = []
        self._spent: list[tuple[str, int, str]] = []
        """Traded codes until they would have expired, with the session each gave."""
        self._sessions: list[tuple[str, str, int]] = []

    def mint_code(self) -> str:
        """A new one-time code, valid for 60 seconds."""
        code = secrets.token_hex(32)
        with self._lock:
            now = self._clock_ms()
            self._codes = [entry for entry in self._codes if entry[1] > now]
            self._codes.append((code, now + CODE_TTL_MS))
            del self._codes[:-MAX_CODES]
        return code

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
