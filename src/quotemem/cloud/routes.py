"""The cloud copy's JSON actions for the loopback token and console routes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, cast

from quotemem.cloud.approval import Arguments
from quotemem.cloud.formats import RETRY_AFTER, CloudError
from quotemem.cloud.service import CloudService
from quotemem.cloud.state import MODES

ACTIONS: Final[Mapping[str, str]] = {
    "status": "GET", "places": "GET", "check-folder": "POST", "approval": "POST",
    "setup": "POST", "setup/confirm": "POST", "setup/cancel": "POST", "frequency": "POST",
    "pause": "POST", "resume": "POST", "sync": "POST", "recovery": "POST",
    "recovery/confirm": "POST", "recovery/verify": "POST", "disable": "POST", "reupload": "POST",
}
"""Each action and its method."""
MAX_BODY: Final = 65_536
_BEFORE_OPEN: Final = frozenset({"status", "places"})
_PROTECTED: Final = {
    "setup": "Set up the cloud copy",
    "recovery": "Replace the recovery key",
    "disable": "Turn off and delete the cloud copy",
    "pause": "Pause copying. A forget can delete the copy while paused",
    "resume": "Resume copying",
    "reupload": "Make a new copy here. This can remove damaged copy files",
}
_FOLLOWUPS: Final = frozenset({"setup/confirm", "setup/cancel", "recovery/confirm"})

type Answer = tuple[int, dict[str, object], list[tuple[bytes, bytes]]]


def _approval(cloud: CloudService, request: Mapping[str, Any],
              session_key: str | None) -> dict[str, object]:
    action, payload = request.get("action"), request.get("request")
    if not isinstance(action, str) or action not in _PROTECTED or not isinstance(payload, dict):
        raise CloudError("invalid_request", "Send a protected action and its request object")
    data = cast(dict[str, object], payload)
    copy = cloud.approval_identity()
    description = _PROTECTED[action]
    arguments: Arguments = {}
    if action == "setup":
        if copy is not None:
            raise CloudError("cloud_already_on")
        mode = data.get("mode", "hourly")
        if set(data) - {"path", "mode"} or not isinstance(mode, str) or mode not in MODES:
            raise CloudError("invalid_request", "Send a folder path and a valid frequency")
        checked = cloud.check_folder(data.get("path"))
        if not checked["ok"]:
            raise CloudError(cast(str, checked["code"]))
        folder = cast(str, checked["path"])
        arguments = {"path": folder, "mode": mode}
        description += f" ({mode})"
    else:
        if copy is None:
            raise CloudError("cloud_off")
        _, folder, _ = copy
        if action == "disable":
            keep = data.get("keep_copy", False)
            if set(data) - {"keep_copy", "confirm"} or data.get("confirm") != "turn off" \
                    or not isinstance(keep, bool):
                raise CloudError("invalid_request", 'confirm is "turn off" and keep_copy a boolean')
            arguments = {"confirm": "turn off", "keep_copy": keep}
            if keep:
                description = "Turn off and keep the cloud copy"
        elif data:
            raise CloudError("invalid_request", "This action takes an empty request object")
    # Keep control characters off the terminal and markup out of the notification body.
    display_path = "".join(character if character.isprintable()
                           else character.encode("unicode_escape").decode("ascii")
                           for character in folder)
    display_path = display_path.replace("&", "\\x26").replace("<", "\\x3c").replace(">", "\\x3e")
    return cloud.approvals.issue(action, arguments, copy, session_key,
                                 f"{description}\nFolder {display_path}")


def _dispatch(cloud: CloudService, action: str, request: Mapping[str, Any],
              session_key: str | None) -> dict[str, object]:
    if action == "status":
        return cloud.status()
    if action == "places":
        return cloud.places()
    if action == "check-folder":
        return cloud.check_folder(request.get("path"))
    if action == "setup":
        return cloud.setup(request.get("path"), request.get("mode"), session_key=session_key,
                           canonical_path=True)
    if action == "setup/confirm":
        return cloud.setup_confirm(request.get("setup_id"), request.get("answers"),
                                   session_key=session_key)
    if action == "setup/cancel":
        return cloud.setup_cancel(request.get("setup_id"), session_key=session_key)
    if action == "frequency":
        return cloud.frequency(request.get("mode"))
    if action == "pause":
        return cloud.pause()
    if action == "resume":
        return cloud.resume()
    if action == "sync":
        return cloud.request_sync()
    if action == "recovery":
        return cloud.recovery_new(session_key=session_key)
    if action == "recovery/confirm":
        return cloud.recovery_confirm(request.get("setup_id"), request.get("answers"),
                                      session_key=session_key)
    if action == "recovery/verify":
        return cloud.verify(request.get("words"))
    if action == "disable":
        return cloud.disable(request.get("confirm"), request.get("keep_copy", False))
    assert action == "reupload"
    return cloud.reupload()


def answer(cloud: CloudService, action: str, request: Mapping[str, Any], *,
           store_open: bool, session_key: str | None = None) -> Answer:
    """Answer an authenticated action on a worker thread without logging its body."""
    headers: list[tuple[bytes, bytes]] = []
    try:
        if not store_open and action not in _BEFORE_OPEN:
            raise CloudError("service_unhealthy")
        if action == "approval":
            return 200, _approval(cloud, request, session_key), headers
        if action in _PROTECTED or action in _FOLLOWUPS:
            with cloud.approval_action_lock:
                if action in _PROTECTED:
                    if set(request) - {"approval_id", "approval_code"}:
                        raise CloudError("cloud_confirm_required")
                    request = cloud.approvals.redeem(
                        action, request.get("approval_id"), request.get("approval_code"),
                        cloud.approval_identity(), session_key)
                return 200, _dispatch(cloud, action, request, session_key), headers
        return 200, _dispatch(cloud, action, request, session_key), headers
    except CloudError as error:
        retry = RETRY_AFTER.get(error.code)
        if retry is not None:
            headers.append((b"retry-after", str(retry).encode("ascii")))
        return error.status, error.document(), headers
