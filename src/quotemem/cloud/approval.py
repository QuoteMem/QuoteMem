"""One-time cloud approvals displayed by the local service."""

from __future__ import annotations

import hmac
import secrets
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from quotemem.cloud.formats import CloudError

APPROVAL_SECONDS: Final = 120
MAX_APPROVALS: Final = 8

type Arguments = dict[str, str | bool]
type CopyIdentity = tuple[str, str, str] | None
type Presenter = Callable[[str], bool]


@dataclass
class PendingApproval:
    """One request and the code that authorizes it."""

    action: str
    arguments: Arguments
    copy: CopyIdentity
    session_key: str | None
    code: str
    expires: float
    spent: bool = False


def terminal_approval(message: str) -> bool:
    """Display on the service's own live terminal, without writing to redirected logs."""
    if sys.stderr is None or not sys.stderr.isatty():
        return False
    try:
        print(message, file=sys.stderr, flush=True)
    except OSError:
        return False
    return True


class CloudApprovals:
    """Hold pending approvals in memory and keep approval codes out of responses."""

    def __init__(self) -> None:
        self.present: Presenter = terminal_approval
        self._lock = threading.Lock()
        self._pending: dict[str, PendingApproval] = {}

    def issue(self, action: str, arguments: Arguments, copy: CopyIdentity,
              session_key: str | None, description: str) -> dict[str, object]:
        """Show a request locally and return its opaque handle and public reference."""
        approval_id = secrets.token_hex(32)
        reference = approval_id[:8]
        digits = f"{secrets.randbelow(10**12):012d}"
        code = f"{digits[:4]}-{digits[4:8]}-{digits[8:]}"
        with self._lock:
            now = time.monotonic()
            self._pending = {key: value for key, value in self._pending.items()
                             if value.expires > now}
            if len(self._pending) >= MAX_APPROVALS:
                raise CloudError("cloud_approval_busy")
            self._pending[approval_id] = PendingApproval(
                action, arguments, copy, session_key, code, now + APPROVAL_SECONDS)
        message = f"QuoteMem cloud approval {reference}\n{code}\n{description}"
        if not self.present(message):
            with self._lock:
                self._pending.pop(approval_id, None)
            raise CloudError("cloud_approval_unavailable")
        return {"approval_id": approval_id, "reference": reference,
                "expires_in_s": APPROVAL_SECONDS}

    def redeem(self, action: str, approval_id: object, code: object, copy: CopyIdentity,
               session_key: str | None) -> Arguments:
        """Consume a code for the requesting channel, exact operation and current copy."""
        if approval_id is None or code is None:
            raise CloudError("cloud_confirm_required")
        if not isinstance(approval_id, str) or not isinstance(code, str):
            raise CloudError("cloud_confirm_invalid")
        with self._lock:
            pending = self._pending.get(approval_id)
            if pending is None or pending.spent or pending.expires <= time.monotonic() \
                    or pending.session_key != session_key or pending.action != action:
                raise CloudError("cloud_confirm_invalid")
            pending.spent = True
            expected, pending.code = pending.code, ""
            # The code is shown in groups of four; a person may type it with or without them.
            typed = "".join(code.split()).replace("-", "")
            if pending.copy != copy or not hmac.compare_digest(
                    expected.replace("-", "").encode("ascii"),
                    typed.encode("utf-8", "surrogatepass")):
                raise CloudError("cloud_confirm_invalid")
            return pending.arguments
