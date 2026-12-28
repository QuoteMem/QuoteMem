"""The public facts of the local updater. Only the updater writes update.json."""

from __future__ import annotations

import json
import os
import platform
import re
import sys
from pathlib import Path
from typing import Any, Final, cast

from quotemem import __version__
from quotemem.core.platform_files import WorkspaceUnsafe, open_regular_file

ASSETS: Final[dict[str, str]] = json.loads(
    Path(__file__).with_name("desktop-assets.json").read_text("utf-8"))
_STATES: Final = ("current", "available", "ready", "switching", "failed")
_BLOCKS: Final = ("off", "permission", "no-uv", "by-hand", "remote", "disk", "clone")
_LIMIT: Final = 8 * 1024
_PART: Final = r"(?:0|[1-9][0-9]{0,8})"


def _version(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(rf"{_PART}\.{_PART}\.{_PART}", value):
        return value
    return None


def _newer(version: str, old: str) -> bool:
    return list(map(int, version.split("."))) > list(map(int, old.split(".")))


def _time(value: object) -> int | None:
    return value if type(value) is int and 0 < value < 253402300800000 else None


def _read(folder: Path) -> dict[str, Any]:
    try:
        with os.fdopen(open_regular_file(folder / "update.json", os.O_RDONLY), "rb") as stream:
            data = stream.read(_LIMIT + 1)
        if len(data) <= _LIMIT:
            raw = json.loads(data.decode("utf-8"))
            if isinstance(raw, dict):
                return cast(dict[str, Any], raw)
    except (OSError, ValueError, RecursionError, WorkspaceUnsafe):
        pass
    return {}


def _claim(folder: Path, version: str) -> bool:
    """A host or a console can take the notice, even across simultaneous starts."""
    try:
        with (folder / f"updated-{version}.seen").open("xb"):
            return True
    except OSError:
        return False


def status(*, notify: bool = False) -> dict[str, Any]:
    """Read the update report for the tray or a console that can show a notice."""
    folder = Path.home() / ".quotemem"
    raw = _read(folder)
    latest = _version(raw.get("latest"))
    state = raw.get("state")
    blocked = raw.get("blocked")
    report: dict[str, Any] = {
        "latest": latest, "checked_at": _time(raw.get("checked_at")),
        "state": state if state in _STATES else None,
        "blocked": blocked if blocked in _BLOCKS else None,
    }
    newer = latest is not None and _newer(latest, __version__)
    if ((blocked is not None and blocked not in _BLOCKS)
            or (state == "current" and (not latest or newer))
            or (state in ("available", "ready", "switching") and not newer)):
        report["state"] = None
    if (blocked == "permission" and latest and _newer(latest, __version__)
            and state in ("available", "ready")):
        arch = platform.machine().lower()
        asset = ASSETS.get(f"{sys.platform}-{'x64' if arch in ('amd64', 'x86_64') else arch}")
        if asset:
            report["download"] = asset.format(version=latest)
            report["platform"] = sys.platform
    updated = raw.get("updated")
    if isinstance(updated, dict):
        change = cast(dict[str, object], updated)
        old = _version(change.get("from"))
        if (change.get("to") == __version__ and old and _newer(__version__, old)
                and _time(change.get("at"))):
            report["updated"] = {"from": old, "to": __version__}
            report["notes"] = f"https://github.com/QuoteMem/QuoteMem/releases/tag/v{__version__}"
            if notify and _claim(folder, __version__):
                report["notice"] = True
    if blocked is None and report["state"] in ("available", "ready", "switching"):
        report["preparing"] = latest
    return report
