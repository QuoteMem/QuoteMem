"""The line a command or a start of the service ends on when it failed."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import httpx
from pydantic import ValidationError

from quotemem.agent.rebuild import describe_upgrade
from quotemem.core.errors import OtherRelease, QuoteMemError, in_words
from quotemem.core.platform_files import WorkspaceUnsafe, in_shell
from quotemem.core.storage_faults import STORAGE_CODES, own_error, say_fault, storage_fault
from quotemem.providers.adapters import ProviderError

_AGAIN: Final = "Try again in a minute"
_REFUSED: Final[Mapping[str, str]] = {
    **{fault: say_fault(fault, "run the command again") for fault in STORAGE_CODES},
    "invalid_request": "The service takes no such id, handle or text. `quotemem memories` shows "
                       "the id of each memory; /memory/sessions answers the handle of each "
                       "conversation",
    "authentication_failed": "The service does not accept the token. `npx quotemem doctor` checks "
                             "the setup",
    "scope_denied": "Nothing of this user has this id",
    "operation_conflict": "What this names has changed or was decided before. Look at it again, "
                          "then run the command again",
    "revision_changed": "A memory this names has changed. Look at it again, then run the command "
                        "again",
    "secret_rejected": "The text holds something that looks like a password or a key, so nothing "
                       "of it was stored",
    "extraction_refused": "The model would not read this text, so nothing of it was stored",
    "repair_required": "An earlier Add of this user stopped. `quotemem repair --user-id <user>` "
                       "goes on with it",
    "provider_unavailable": "A model does not answer. `quotemem check` says which one and why",
    "authorization_unavailable": f"The service cannot write now. {_AGAIN}",
    "index_rebuilding": f"A forget is still being finished. {_AGAIN}",
    "delivery_busy": f"The service is busy. {_AGAIN}",
    "erasure_in_progress": f"Another forget of this user is running. {_AGAIN}",
    "service_unhealthy": f"The memory store is not ready. {_AGAIN}",
}
"""What a refusal of the service means whose answer carries only its code (``PublicErrorV1``).
An id that never was and one of another user have the same code, and so the same words."""

_PLACE_SAYS: Final[Mapping[str, str]] = {
    "network": "The download broke off. Run the command again; it goes on where it stopped",
    "checksum": "What arrived is not the file that was asked for, so nothing was installed. Run "
                "the command again",
    "disk_full": "The disk is full. Free some space, then run the command again",
    "cancelled": "It was stopped before its end. Run the command again",
    "built_in": "This place comes with QuoteMem, so there is nothing to install or remove",
    "refused": "A value of the command or a file of the place cannot be used. "
               "`quotemem place --help` tells what it takes",
    "timeout": "The map took too long to arrive. Run the command again later",
    "rate_limited": "The map service was asked only seconds ago. Wait a minute, then run the "
                    "command again",
    "unreachable": "The map service cannot be reached from this network",
    "busy_service": "The map service is busy or sent no whole map. Run the command again later",
    "busy": "Another place is being built. Wait for its end, then run the command again",
    "unknown_operator": "--operator names no map service. `quotemem place build --help` names them",
    "invalid_overpass": "--overpass is the address of an Overpass service: "
                        "https://<host>/api/interpreter",
    "too_dense": "This square holds more than can be drawn. Give a smaller --radius",
    "nothing_there": "The map has no buildings here. Give another --center or a larger --radius",
    "no_buildings": "The map has no buildings here. Give another --center or a larger --radius",
    "no_clear_view": "No spot of this square is free to stand on. Give another --center",
    "invalid_map": "The map that arrived cannot be read. Run the command again later",
}
"""What the failure of a place means, by its code (`agent.places`)."""

_REPORT: Final = "`quotemem report` writes a file about it to attach to an issue"


def refusal_in_words(answer: Mapping[str, object], status: int) -> dict[str, object]:
    """The service's answer other than 200, with a message also when it carries only a code."""
    if isinstance(answer.get("message"), str):
        return dict(answer)
    return {**answer, "message": _REFUSED.get(
        str(answer.get("code")), f"The service refused the request ({status})")}


def place_row(row: dict[str, object]) -> dict[str, object]:
    """The row of a place, with words beside the code of its failure."""
    code = row.get("error")
    return row if not isinstance(code, str) else {
        **row, "message": _PLACE_SAYS.get(code, _PLACE_SAYS["refused"])}


def _unsafe_folder(error: BaseException) -> WorkspaceUnsafe | None:
    """The refusal of the memory folder behind a failure that does not say what happened: the
    owner of the store ends with an error of its own (``OwnershipError``)."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if isinstance(current, WorkspaceUnsafe):
            return current
        if isinstance(current, QuoteMemError) and current.code != "service_unhealthy":
            return None
        seen.add(id(current))
        current = current.__cause__
    return None


def _denied(error: BaseException, again: str) -> str | None:
    """What the system did not let this user open, and what to do, when that is behind the
    failure or behind the error a reader made of it (``OwnershipError``)."""
    cause = own_error(error)
    if not isinstance(cause, PermissionError) or not isinstance(cause.filename, str):
        return None
    named = Path(cause.filename)
    # A folder on the way that may not be entered denies everything in it.
    path = next((folder for folder in reversed(named.parents)
                 if not os.access(folder, os.X_OK)), named)
    try:
        ours = os.name != "nt" and path.is_absolute() and path.lstat().st_uid == os.geteuid()
    except OSError:
        ours = False
    repair = f"Allow it with `chmod u+rwX {in_shell(path)}`" if ours else "Repair that"
    return f"{path}: {cause.strerror}. {repair}, or name another place, then {again}"


def failure_line(
    error: BaseException, again: str = "run the command again",
) -> dict[str, object]:
    """The failure's code and, in words, what happened and what to do; ``again`` is the last step.

    The words name settings, files and repairs, never a stored value. The database's own
    error names stored content, so only its code speaks; a program's defect gives its type.
    A refused memory folder also gives its ``reason`` and ``path``, for a program that shows
    the failure in its own words.
    """
    fault = storage_fault(error)
    if fault is not None:
        return {"status": "failed", "code": fault, "message": say_fault(fault, again)}
    if (unsafe := _unsafe_folder(error)) is not None:
        return {"status": "failed", "code": unsafe.code, "message": in_words(unsafe),
                "reason": unsafe.reason,
                **({} if unsafe.path is None else {"path": str(unsafe.path)})}
    if (denied := _denied(error, again)) is not None:
        return {"status": "failed", "code": error.code if isinstance(error, QuoteMemError)
                else "configuration_failed", "message": denied}
    if isinstance(error, OtherRelease):
        return {"status": "failed", "code": error.code, "message": in_words(error)}
    if isinstance(error, QuoteMemError):
        model = (". A model did not answer as it should. `quotemem check` says which one and why"
                 if isinstance(error, ProviderError) else "")
        return {"status": "failed", "code": error.code, "message": f"{in_words(error)}{model}",
                **(describe_upgrade(error.code) or {})}
    if isinstance(error, OSError):
        file = f"{error.filename}: " if isinstance(error.filename, str) else ""
        return {"status": "failed", "code": "configuration_failed",
                "message": f"{file}{error.strerror or type(error).__name__}. Repair that, or "
                           f"name another place, then {again}"}
    if isinstance(error, httpx.HTTPError):
        return {"status": "failed", "code": "configuration_failed",
                "message": f"No full answer came back ({type(error).__name__}). `quotemem status` "
                           "says whether the memory service runs"}
    if isinstance(error, ValidationError):
        return {"status": "failed", "code": "configuration_failed",
                "message": "A file or an answer does not have the form this release of QuoteMem "
                           f"reads ({error.title}). {_REPORT}"}
    return {"status": "failed", "code": "internal_error",
            "message": f"A fault of the program ended it ({type(error).__name__}). {_REPORT}"}
