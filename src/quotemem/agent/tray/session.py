"""Whether the tray icon is wanted, and whether this process runs in a desktop session.

``QUOTEMEM_TRAY``: ``auto`` (the default: show the icon in a desktop session), ``off``
(also ``0``, ``false``, ``no``) or ``on`` (also ``1``, ``true``, ``yes``: try even where no
desktop session is detected). Any other value counts as ``auto``.

A desktop session is: on Windows, a process outside session 0 whose window station is
visible; on macOS, a process under the ``Aqua`` launchd manager (``launchctl
managername``); on Linux and other systems, ``DISPLAY`` or ``WAYLAND_DISPLAY`` set. Never
in a container, under a CI system, or in an SSH session whose display is forwarded.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from typing import Literal

type TrayMode = Literal["auto", "on", "off"]

_OFF = frozenset({"off", "0", "false", "no"})
_ON = frozenset({"on", "1", "true", "yes"})
_CI_VARIABLES = ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "BUILDKITE", "TF_BUILD", "JENKINS_URL",
                 "TEAMCITY_VERSION", "CIRCLECI")


def tray_mode(environ: Mapping[str, str]) -> TrayMode:
    """``QUOTEMEM_TRAY`` read as ``auto``, ``on`` or ``off``."""
    value = environ.get("QUOTEMEM_TRAY", "").strip().lower()
    if value in _OFF:
        return "off"
    if value in _ON:
        return "on"
    return "auto"


def tray_wanted(environ: Mapping[str, str]) -> bool:
    """Whether ``QUOTEMEM_TRAY`` allows the icon at all (anything but ``off``)."""
    return tray_mode(environ) != "off"


def _windows_session() -> tuple[int, bool] | None:
    """This process's session id and whether its window station is visible, else None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        session = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(),
                                             ctypes.byref(session)):
            return None

        class _Flags(ctypes.Structure):
            _fields_ = [("fInherit", wintypes.BOOL), ("fReserved", wintypes.BOOL),
                        ("dwFlags", wintypes.DWORD)]

        flags = _Flags()
        needed = wintypes.DWORD()
        station = user32.GetProcessWindowStation()
        if not station or not user32.GetUserObjectInformationW(
                station, 1, ctypes.byref(flags), ctypes.sizeof(flags), ctypes.byref(needed)):
            return int(session.value), False
        return int(session.value), bool(flags.dwFlags & 0x0001)  # WSF_VISIBLE
    except (OSError, AttributeError):
        return None


def _launchctl_manager() -> str | None:
    """``launchctl managername`` (``Aqua`` in a logged-in desktop session), else None."""
    try:
        done = subprocess.run(["/bin/launchctl", "managername"], capture_output=True,
                              timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace").strip() or None


def _in_container(environ: Mapping[str, str]) -> bool:
    """Whether this process seems to run in a container."""
    if environ.get("container") or environ.get("KUBERNETES_SERVICE_HOST"):
        return True
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def _under_ci(environ: Mapping[str, str]) -> bool:
    return any(environ.get(name, "").strip().lower() not in ("", "0", "false")
               for name in _CI_VARIABLES)


def gui_session(environ: Mapping[str, str], *, platform: str | None = None) -> bool:
    """Whether this process runs in a desktop session that can show a tray icon."""
    platform = platform or sys.platform
    if _under_ci(environ):
        return False
    if platform == "win32":
        facts = _windows_session()
        return facts is not None and facts[0] != 0 and facts[1]
    if platform == "darwin":
        return _launchctl_manager() == "Aqua"
    if _in_container(environ):
        return False
    display = environ.get("DISPLAY", "").strip()
    wayland = environ.get("WAYLAND_DISPLAY", "").strip()
    if environ.get("SSH_CONNECTION") or environ.get("SSH_TTY"):
        # A display forwarded over SSH (host:10.0) is not this computer's desktop.
        return bool(wayland) or (display.startswith(":") and bool(display[1:]))
    return bool(display or wayland)
