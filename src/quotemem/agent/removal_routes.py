"""The routes of the removal of kept privacy data (``agent.privacy_removal``).

``POST /agent/remove-kept/<action>``, with the service token, and the console's
``remove-kept/<action>`` answer `answer`, only on the computer the service runs on (else 404):

- ``status``, and with it every action but ``list``: ``PrivacyRemoval.status``;
- ``look``: count what is stored that Off hides; nothing changes;
- ``list`` ``{"look", "start"}``: the memories of that look, each as it will read afterwards;
- ``confirm`` ``{"look"}``: remove for good what that look counted;
- ``stop``, ``resume`` and ``end``: stop it, let it go on, or end it where it is.

While the settings are locked only ``status``, ``look`` and ``list`` are answered.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from quotemem.agent.privacy_removal import PrivacyRemoval
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError

ACTIONS: Final = ("status", "look", "list", "confirm", "stop", "resume", "end")
_READS: Final = frozenset({"status", "look", "list"})
_STATUS: Final[Mapping[str, int]] = {
    "invalid_request": 400, "look_expired": 409, "removal_blocked": 409, "removal_state": 409,
    "settings_locked": 409, "service_unhealthy": 503}


def answer(removal: PrivacyRemoval, action: str, request: Mapping[str, object] | None,
           locked: str | None) -> tuple[int, dict[str, object]]:
    """One action: its status and its answer.

    Args:
        removal: The service's removal.
        action: One of `ACTIONS`.
        request: The body; None for one that is no JSON object.
        locked: Why the settings cannot be changed now, or None.
    """
    if request is None:
        return 400, {"code": "invalid_request", "message": "The body is one JSON object"}
    if locked is not None and action not in _READS:
        return 409, {"code": "settings_locked", "message": locked}
    try:
        match action:
            case "status":
                return 200, removal.status()
            case "look":
                return 200, removal.look()
            case "list":
                return 200, removal.listed(request.get("look"), request.get("start", 0))
            case "confirm":
                return 200, removal.confirm(request.get("look"))
            case "stop":
                return 200, removal.stop()
            case "resume":
                return 200, removal.resume()
            case "end":
                return 200, removal.end()
            case _:
                return 404, {"code": "not_found", "message": "Not found"}
    except QuoteMemError as error:
        service_log.hidden(error)
        return _STATUS.get(error.code, 500), {"code": error.code, "message": str(error)}
    except OSError as error:
        service_log.hidden(error)
        return 507, {"code": "storage_failed",
                     "message": "The job could not be written in the data directory"}
