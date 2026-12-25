"""Open the memory console in a window of its own, and the data folder in a file browser.

`open_app_window` gives the program and arguments that open a console link in a chromeless
window: the first of Microsoft Edge, Google Chrome, Chromium and Brave found on this
computer, with ``--app=<url> --window-size=1240,820``. Where none is found, it gives the
system's own opener, so the link opens in the default browser.

- Windows: each browser's ``App Paths`` registry entry (the current user's, then the
  computer's), then its usual folders under Program Files and the local application data;
  else ``explorer.exe <url>``.
- macOS: the browser's application bundle in ``/Applications`` or ``~/Applications``,
  opened as a new instance with ``open -na <bundle> --args ...``; else ``open <url>``.
- Linux and others: the browser's command on ``PATH``; else ``xdg-open <url>``.

A console link carries a one-time sign-in code, and on Linux every user can read a
program's command line (``/proc/<pid>/cmdline``). The service therefore trades a code only
over a connection of its own user (``quotemem.agent.console.peer``), so a code read there
signs no one else in. `can_show_window` tells whether a window can open at all (Linux needs
``DISPLAY`` or ``WAYLAND_DISPLAY``).
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from quotemem.core.settings_table import child_environment

WINDOW_SIZE: Final = "--window-size=1240,820"

WINDOWS_BROWSERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("msedge.exe", ("Microsoft\\Edge\\Application\\msedge.exe",)),
    ("chrome.exe", ("Google\\Chrome\\Application\\chrome.exe",)),
    ("chromium.exe", ("Chromium\\Application\\chrome.exe",)),
    ("brave.exe", ("BraveSoftware\\Brave-Browser\\Application\\brave.exe",)),
)
"""Each browser's ``App Paths`` name and its folders under the bases below, in order."""

WINDOWS_BASES: Final = ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA")

MACOS_BROWSERS: Final = ("Microsoft Edge", "Google Chrome", "Chromium", "Brave Browser")

LINUX_BROWSERS: Final = (
    "microsoft-edge", "microsoft-edge-stable", "google-chrome", "google-chrome-stable",
    "chromium", "chromium-browser", "brave-browser", "brave",
)

MACOS_OPEN: Final = "/usr/bin/open"


def _app_path(name: str) -> str | None:
    """The program an ``App Paths`` registry entry names (current user, then computer)."""
    if sys.platform != "win32":
        return None
    import winreg

    key = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + name
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, key) as opened:
                value, _kind = winreg.QueryValueEx(opened, "")
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            return os.path.expandvars(value.strip().strip('"'))
    return None


@dataclass(frozen=True)
class BrowserFacts:
    """What `open_app_window` looks up on this computer (tests replace it)."""

    is_file: Callable[[str], bool] = os.path.isfile
    is_dir: Callable[[str], bool] = os.path.isdir
    which: Callable[[str, str | None], str | None] = field(
        default=lambda name, path: shutil.which(name, path=path))
    app_path: Callable[[str], str | None] = _app_path


def _windows_browser(environ: Mapping[str, str], facts: BrowserFacts) -> str | None:
    for name, folders in WINDOWS_BROWSERS:
        registered = facts.app_path(name)
        if registered and facts.is_file(registered):
            return registered
        for base in WINDOWS_BASES:
            root = environ.get(base, "").strip()
            for folder in folders if root else ():
                candidate = ntpath.join(root, folder)
                if facts.is_file(candidate):
                    return candidate
    return None


def _macos_browser(environ: Mapping[str, str], facts: BrowserFacts) -> str | None:
    home = environ.get("HOME", "").strip()
    bases = ["/Applications", *([posixpath.join(home, "Applications")] if home else [])]
    for name in MACOS_BROWSERS:
        for base in bases:
            bundle = posixpath.join(base, name + ".app")
            if facts.is_dir(bundle):
                return bundle
    return None


def open_app_window(
    url: str, environ: Mapping[str, str], *, platform: str | None = None,
    facts: BrowserFacts | None = None,
) -> list[str] | None:
    """The program and arguments that open ``url`` in a window of its own, else in the
    default browser; None when this computer has no way to open it."""
    platform = platform or sys.platform
    facts = facts or BrowserFacts()
    app = [f"--app={url}", WINDOW_SIZE]
    if platform == "win32":
        found = _windows_browser(environ, facts)
        if found is not None:
            return [found, *app]
        root = environ.get("SystemRoot", "").strip() or "C:\\Windows"
        return [ntpath.join(root, "explorer.exe"), url]
    if platform == "darwin":
        bundle = _macos_browser(environ, facts)
        if bundle is not None:
            return [MACOS_OPEN, "-na", bundle, "--args", *app]
        return [MACOS_OPEN, url]
    search = environ.get("PATH")
    for name in LINUX_BROWSERS:
        found = facts.which(name, search)
        if found:
            return [found, *app]
    opener = facts.which("xdg-open", search)
    return [opener, url] if opener else None


def file_browser_argv(
    folder: Path, environ: Mapping[str, str], *, platform: str | None = None,
    facts: BrowserFacts | None = None,
) -> list[str] | None:
    """The program and arguments that show ``folder`` in the system's file browser."""
    platform = platform or sys.platform
    facts = facts or BrowserFacts()
    if platform == "win32":
        root = environ.get("SystemRoot", "").strip() or "C:\\Windows"
        return [ntpath.join(root, "explorer.exe"), str(folder)]
    if platform == "darwin":
        return [MACOS_OPEN, str(folder)]
    opener = facts.which("xdg-open", environ.get("PATH"))
    return [opener, str(folder)] if opener else None


def launch_detached(argv: Sequence[str]) -> None:
    """Start ``argv`` on its own, with no standard streams, none of the service's keys and
    nothing waiting for it.

    Raises:
        OSError: When the program cannot be started.
    """
    if sys.platform == "win32":
        subprocess.Popen(
            list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, env=child_environment(),
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        subprocess.Popen(
            list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, env=child_environment(),
            start_new_session=True)


def can_show_window(environ: Mapping[str, str], *, platform: str | None = None) -> bool:
    """Whether a window can open here: Windows and macOS, or a display elsewhere."""
    platform = platform or sys.platform
    if platform in ("win32", "darwin"):
        return True
    return bool(environ.get("DISPLAY", "").strip() or environ.get("WAYLAND_DISPLAY", "").strip())
