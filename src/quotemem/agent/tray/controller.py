"""The tray icon of a running service.

`TrayController` starts one small host program that shows the icon, and talks with it in
JSON lines (UTF-8) over the host's standard input and output:

- Windows: Windows PowerShell 5.1 with a ``NotifyIcon`` (``hosts/windows.ps1``);
- macOS: ``osascript`` with an ``NSStatusItem`` (``hosts/macos.js``);
- Linux and others: Python (``hosts/linux_host.py``, the ``quotemem[tray]`` extra): a
  StatusNotifierItem on the session D-Bus, else pystray's X11 icon.

The host is a thin view. The controller decides the state, the words, the menu and the
program each menu item starts; it sends the program to the host, which received the click,
so the new window may come to the front.

Service to host: ``{"op": "set", "state", "tooltip", "icon", "menu"}``, ``{"op":
"notify", "title", "text"}``, ``{"op": "launch", "argv"}``, ``{"op": "quit"}``. Host to
service: ``{"event": "ready"}`` (the icon shows; ``"notify": false`` when its host cannot show
notifications), ``{"event": "waiting"}`` (the Linux
StatusNotifierItem: the host runs, and shows the icon once it has its picture and a tray
takes it; the controller sends the picture, and ``ready`` follows when the icon shows),
``{"event": "activate"}`` (a click on the icon, or the "open" item of its menu, which
opens on the right button or a Control-click on macOS), ``{"event": "menu", "id"}``,
``{"event": "closed"}``, ``{"event": "error", "message"}``, ``{"event": "unavailable",
"reason"}`` (no tray can show the icon now; a later ``ready`` means it shows again, and a
host that exits after it is not started again). The host exits when its input closes.

Every few seconds the controller reads the service's status and its clients and updates
the icon: ``starting`` while the service probes its providers or opens its store,
``running``, ``syncing`` while the cloud copy is being made, ``attention`` while a provider
fails, the day's spend cap is reached, a user is quarantined or has a forget that needs
repair, or the cloud copy needs attention or is kept by another computer, and
``stopping``. The menu also shows the cloud copy: its state, "Sync now" and its page in the
console, or "Set up cloud copy" while it is off. "Hide this icon" ends only the host; the
service keeps running, and `show` (``quotemem open``) or the next start of the service
brings the icon back. The icon shows one notification the first time it shows for a data
folder, and one each time the cloud copy starts to need attention or is taken over by
another computer. The controller never raises into the service: a failure leaves one line in
the log of the service (``core.service_log``, place ``tray``) and the icon unavailable with a
reason. What a host says of itself is free text, so only the terminal shows it.
"""

from __future__ import annotations

import importlib.util
import json
import ntpath
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Final, Literal, cast

from quotemem.agent import update_view
from quotemem.agent.tray.browser import file_browser_argv, open_app_window
from quotemem.agent.tray.session import gui_session
from quotemem.agent.tray.strings import SEPARATOR, STRINGS, Language, text, ui_language
from quotemem.core import service_log
from quotemem.core.settings_table import OFF, child_environment, start_value
from quotemem.core.terminal import notice

type TrayState = Literal["starting", "running", "syncing", "attention", "stopping"]

PACKAGE: Final = Path(__file__).resolve().parent
HOSTS: Final = PACKAGE / "hosts"
ICONS: Final = PACKAGE / "icons"
WELCOME_MARKER: Final = "tray-welcome"
"""The file in ``<data_dir>/console/`` that records that the first-start notice was shown."""
REFRESH_SECONDS: Final = 5.0
MAX_RESTARTS: Final = 3
"""How often a host that exits by itself is started again before the icon is given up."""
QUIT_WAIT_SECONDS: Final = 3.0
MAX_EVENT_BYTES: Final = 65_536
CREATE_NO_WINDOW: Final = 0x08000000
COMMANDS: Final = "quotemem-cli"
"""The owner's own commands, `quotemem open` for one, are no agent either."""
LINUX_EXTRA: Final = "install quotemem[tray]"

_ATTENTION_ORDER: Final = ("chat_failing", "embedding_failing", "spend_cap", "quarantined",
                           "forget_attention", "store_unavailable", "disk", "cloud")
CLOUD_ALERTS: Final = frozenset({"attention", "replaced"})
"""Cloud copy states that turn the icon to ``attention`` and show a notification."""


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def cloud_summary(snapshot: Mapping[str, object] | None) -> Mapping[str, object] | None:
    """The cloud copy summary of a ``/agent/status`` document while the copy is on, else None
    (off, or a service without a cloud copy)."""
    cloud = _mapping(_mapping(snapshot).get("cloud"))
    if cloud.get("enabled") is not True or cloud.get("state") in (None, "off"):
        return None
    return cloud


def _progress(cloud: Mapping[str, object] | None) -> float | None:
    value = _mapping(cloud).get("progress")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return min(1.0, max(0.0, float(value)))


def tray_state(snapshot: Mapping[str, object] | None) -> tuple[TrayState, str | None]:
    """The icon's state for a ``/agent/status`` document, and why it needs attention.

    The reason is one of ``chat_failing``, ``embedding_failing``, ``spend_cap``,
    ``quarantined``, ``forget_attention``, ``store_unavailable``, ``disk`` and ``cloud`` (the
    first that holds), else None. The service's own reasons come before the cloud copy's; a
    document without a cloud summary counts as the copy being off.
    """
    status = _mapping(snapshot)
    phase = status.get("phase")
    if phase == "stopping":
        return "stopping", None
    if phase != "serving":
        return "starting", None
    reasons: set[str] = set()
    providers = _mapping(status.get("providers"))
    for role in ("chat", "embedding"):
        failures = _mapping(providers.get(role)).get("consecutive_failures")
        if isinstance(failures, int) and failures > 0:
            reasons.add(f"{role}_failing")
    if _mapping(status.get("spend")).get("exhausted") is True:
        reasons.add("spend_cap")
    store = _mapping(status.get("store"))
    if store.get("quarantined_users"):
        reasons.add("quarantined")
    if store.get("forget_attention_users"):
        reasons.add("forget_attention")
    if store.get("unavailable"):
        reasons.add("store_unavailable")
    if store.get("disk"):
        reasons.add("disk")
    cloud = cloud_summary(status)
    cloud_state = _mapping(cloud).get("state")
    if cloud_state in CLOUD_ALERTS:
        reasons.add("cloud")
    for reason in _ATTENTION_ORDER:
        if reason in reasons:
            return "attention", reason
    if cloud_state == "syncing":
        return "syncing", None
    return "running", None


def active_agents(clients: Mapping[str, object] | None) -> int:
    """How many agents use the memory now, from the console's clients document
    (``{"clients": [Client...]}``, the service's own and the command line not counted) or its
    summary (``{"active": n}``)."""
    document = _mapping(clients)
    listed = document.get("clients")
    if isinstance(listed, list):
        return sum(1 for client in cast(list[object], listed)
                   if _mapping(client).get("state") == "active"
                   and not _mapping(client).get("own") and _mapping(client).get("id") != COMMANDS)
    summary = _mapping(cast(object, listed)) if isinstance(listed, Mapping) else document
    active = summary.get("active")
    return active if isinstance(active, int) and active >= 0 else 0


def _percent(progress: float) -> int:
    return round(min(1.0, max(0.0, progress)) * 100)


def status_line(language: Language, state: TrayState, reason: str | None, agents: int,
                progress: float | None = None) -> str:
    """The tooltip and status item, such as "QuoteMem · running · 2 agents active" or
    "QuoteMem · copying 42%"."""
    words = text(language, f"state.{state}")
    if state == "syncing" and progress is not None:
        words = f"{words} {_percent(progress)}%"
    parts = ["QuoteMem", words]
    if state == "attention" and reason is not None:
        parts.append(text(language, f"reason.{reason}"))
    elif state == "running" and agents > 0:
        parts.append(text(language, "agents.one") if agents == 1
                     else text(language, "agents.many", n=agents))
    return SEPARATOR.join(parts)


def ago(language: Language, then_ms: int, now_ms: int) -> str:
    """How long ago, such as "just now", "5 min ago", "3 h ago" or "2 d ago"."""
    minutes = max(0, now_ms - then_ms) // 60_000
    if minutes < 1:
        return text(language, "time.just_now")
    if minutes < 60:
        return text(language, "time.minutes", n=minutes)
    if minutes < 24 * 60:
        return text(language, "time.hours", n=minutes // 60)
    return text(language, "time.days", n=minutes // (24 * 60))


def cloud_line(language: Language, cloud: Mapping[str, object], now_ms: int) -> str:
    """The cloud copy's menu line, such as "Cloud copy: 5 min ago" or "Cloud copy: copying
    42%", for a summary of a copy that is on."""
    state = cloud.get("state")
    if state == "syncing":
        progress = _progress(cloud)
        return text(language, "cloud.copying") if progress is None else text(
            language, "cloud.syncing", percent=_percent(progress))
    if state in ("waiting", "paused", "attention", "replaced"):
        return text(language, f"cloud.{state}")
    last = cloud.get("last_success_ms")
    if isinstance(last, bool) or not isinstance(last, int):
        return text(language, "cloud.none")
    return text(language, "cloud.ok", ago=ago(language, last, now_ms))


def cloud_notice(language: Language, cloud: Mapping[str, object], now_ms: int) -> str:
    """The text of the notification when the cloud copy starts to need attention: its line
    and, when known, the reason."""
    line = cloud_line(language, cloud, now_ms)
    code = cloud.get("attention")
    key = f"cloud.why.{code}"
    if not isinstance(code, str) or key not in STRINGS[language]:
        return line
    return f"{line}{SEPARATOR}{text(language, key)}"


def cloud_menu(language: Language, cloud: Mapping[str, object] | None, now_ms: int, *,
               can_sync: bool) -> list[dict[str, object]]:
    """The cloud copy's menu items: its line, "Sync now" (only when a sync can start here) and
    its settings while it is on; "Set up cloud copy" while it is off."""
    if cloud is None:
        return [{"id": "cloud_open", "label": text(language, "cloud.setup")}]
    syncable = can_sync and cloud.get("state") not in ("paused", "replaced", "syncing")
    return [
        {"id": "cloud_status", "label": cloud_line(language, cloud, now_ms), "enabled": False},
        {"id": "cloud_sync", "label": text(language, "cloud.sync"), "enabled": syncable},
        {"id": "cloud_open", "label": text(language, "cloud.open")},
    ]


def menu(language: Language, status: str,
         cloud: Sequence[Mapping[str, object]] = ()) -> list[dict[str, object]]:
    """The host's menu: open (the default), the status line, the cloud copy's items
    (`cloud_menu`), the folder, stop and hide."""
    return [
        {"id": "open", "label": text(language, "open"), "default": True},
        {"id": "status", "label": status, "enabled": False},
        {"sep": True},
        *(dict(item) for item in cloud),
        *([{"sep": True}] if cloud else []),
        {"id": "folder", "label": text(language, "folder")},
        {"id": "stop", "label": text(language, "stop")},
        {"id": "hide", "label": text(language, "hide")},
    ]


def icon_file(state: TrayState, *, platform: str, icons: Path = ICONS) -> Path:
    """The icon of a state: an ``.ico`` on Windows, a template PNG (with an ``@2x``
    sibling) on macOS, a 64-pixel PNG elsewhere."""
    name = state if state in ("running", "syncing", "attention") else "starting"
    if platform == "win32":
        return icons / f"tray-{name}.ico"
    if platform == "darwin":
        return icons / f"tray-{name}-template.png"
    return icons / f"tray-{name}.png"


def host_command(platform: str, environ: Mapping[str, str]) -> tuple[list[str] | None, str]:
    """The host program of a platform, or None and why there is none."""
    if platform == "win32":
        root = environ.get("SystemRoot", "").strip() or "C:\\Windows"
        shell = ntpath.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        return [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-WindowStyle",
                "Hidden", "-ExecutionPolicy", "Bypass", "-File",
                str(HOSTS / "windows.ps1")], ""
    if platform == "darwin":
        return ["/usr/bin/osascript", "-l", "JavaScript", str(HOSTS / "macos.js")], ""
    if platform.startswith(("linux", "freebsd", "openbsd", "netbsd")):
        try:
            found = all(importlib.util.find_spec(name) is not None
                        for name in ("PIL", "jeepney", "pystray"))
        except (ImportError, ValueError):
            found = False
        if not found:
            return None, LINUX_EXTRA
        return [sys.executable, str(HOSTS / "linux_host.py")], ""
    return None, f"no tray icon on {platform}"


class TrayController:
    """The tray icon of one running service (module docstring); a ``TrayLike``.

    Args:
        snapshot: The ``/agent/status`` document.
        clients: The console's clients document (``{"clients": [...]}``) or summary.
        link: A fresh one-time console link.
        stop: Stops the service gracefully.
        data_dir: The service's data folder.
        environ: ``QUOTEMEM_TRAY``, ``QUOTEMEM_LANG``, the display variables, ``PATH``.
        platform: ``sys.platform`` (tests).
        gui: Whether this is a desktop session; None detects it at `start`.
        command: The host program instead of the platform's (tests).
        refresh_seconds: How often the icon is brought up to date.
        sync_now: Starts a cloud copy now ("Sync now"); None leaves that item disabled.
        section_link: A fresh one-time console link that opens a section of the console,
            such as ``cloud``; None opens the console's first page with `link`.
    """

    def __init__(
        self, *, snapshot: Callable[[], Mapping[str, object]],
        clients: Callable[[], Mapping[str, object]], link: Callable[[], str],
        stop: Callable[[], None], data_dir: Path, environ: Mapping[str, str],
        platform: str | None = None, gui: bool | None = None,
        command: Sequence[str] | None = None, refresh_seconds: float = REFRESH_SECONDS,
        sync_now: Callable[[], object] | None = None,
        section_link: Callable[[str], str] | None = None,
    ) -> None:
        self._snapshot = snapshot
        self._clients = clients
        self._link = link
        self._stop_service = stop
        self._data_dir = data_dir
        self._environ = dict(environ)
        self._platform = platform or sys.platform
        self._gui = gui
        self._command = list(command) if command is not None else None
        self._refresh_seconds = refresh_seconds
        self._sync_now = sync_now
        self._section_link = section_link
        self._language: Language = "en"
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._closed = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._started = False
        self._available = False
        self._visible = False
        self._notifies = True
        """Whether the running host can show notifications (its `ready` event)."""
        self._hidden = False
        self._disabled: str | None = "not started"
        """Why the icon cannot be shown at all (off, no desktop, no host), else None."""
        self._reason: str | None = None
        self._unavailable: str | None = None
        """Why the running host cannot show the icon now (its ``unavailable`` event)."""
        self._restarts = 0
        self._welcomed = False
        self._sent: dict[str, object] | None = None
        self._cloud_state: object = None
        """The cloud copy state the last notification decision saw."""
        self._logged: set[tuple[str, int | None]] = set()
        self._refresher: threading.Thread | None = None
        self._stderr_tail: deque[str] = deque(maxlen=8)

    # TrayLike ----------------------------------------------------------------------
    def start(self) -> None:
        """Start the host when the icon is wanted, this is a desktop session and the
        platform has a host; else record why not. Never raises."""
        try:
            with self._lock:
                if self._started or self._closed.is_set():
                    return
                self._started = True
                self._language = ui_language(self._environ, platform=self._platform)
                mode = start_value("tray", self._environ)
                if mode == OFF:
                    self._disable("turned off by QUOTEMEM_TRAY")
                    return
                if mode == "auto":
                    gui = self._gui if self._gui is not None else gui_session(
                        self._environ, platform=self._platform)
                    if not gui:
                        self._disable("no desktop session")
                        return
                if self._command is None:
                    command, why = host_command(self._platform, self._environ)
                    if command is None:
                        self._disable(why)
                        return
                    self._command = command
                self._disabled = None
                self._available = True
                self._spawn()
                self._refresher = threading.Thread(target=self._refresh_loop,
                                                   name="quotemem-tray", daemon=True)
                self._refresher.start()
        except Exception as error:  # noqa: BLE001 - the tray never stops the service
            self._fail_once("start", error)
            self._disable("the tray icon could not start")

    def state(self) -> dict[str, object]:
        """``{"available", "visible", "reason"}``."""
        with self._lock:
            if self._visible:
                reason = None
            elif self._hidden and self._available:
                reason = "hidden"
            else:
                reason = self._disabled or self._unavailable or self._reason
            return {"available": self._available and self._unavailable is None,
                    "visible": self._visible, "reason": reason}

    def show_cloud_approval(self, message: str) -> bool:
        """Send an approval to the running native tray's notification surface; False when
        the icon is not shown or its host cannot show notifications."""
        with self._lock:
            process = self._process if self._visible and self._notifies else None
        return process is not None and self._write(process, {
            "op": "notify", "title": text(self._language, "cloud.notify_title"), "text": message})

    def show(self) -> None:
        """Show the icon again after "Hide this icon" or after its host stopped.

        A host that still runs keeps its last word: when it said no tray can show the icon,
        it says so only once, and says ``ready`` when one can."""
        try:
            with self._lock:
                if self._disabled is not None or self._closed.is_set():
                    return
                self._hidden = False
                self._restarts = 0
                self._available = True
                self._reason = None
                if not self._running():
                    self._unavailable = None
                    self._spawn()
        except Exception as error:  # noqa: BLE001
            self._fail_once("show", error)

    def hide(self) -> None:
        """End the host (the icon goes away); the service keeps running."""
        try:
            with self._lock:
                self._hidden = True
                process = self._process
                self._process = None
                self._visible = False
            self._end(process)
        except Exception as error:  # noqa: BLE001
            self._fail_once("hide", error)

    def open_console(self, section: str | None = None) -> bool:
        """Open a console window on ``section`` (None: the first page) with a fresh code, as
        a click on the icon does: the host that shows the icon starts the browser. False
        when no icon shows now or nothing could be opened."""
        with self._lock:
            shown = self._visible and self._running()
        return shown and self._open(section)

    def close(self) -> None:
        """End the host and stop refreshing, for good (the service is stopping)."""
        try:
            self._closed.set()
            with self._lock:
                process = self._process
                self._process = None
                self._visible = False
            self._end(process)
            refresher = self._refresher
            if refresher is not None and refresher is not threading.current_thread():
                refresher.join(timeout=QUIT_WAIT_SECONDS)
        except Exception as error:  # noqa: BLE001
            self._fail_once("close", error)

    # The host ---------------------------------------------------------------------
    def _disable(self, why: str) -> None:
        with self._lock:
            self._disabled = why
            self._available = False
            self._visible = False

    def _running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _spawn(self) -> None:
        """Start a host (under the lock); a failure gives the icon up with its reason."""
        command = self._command
        if command is None or self._closed.is_set():
            return
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                close_fds=True, cwd=str(PACKAGE), env=child_environment(),
                creationflags=CREATE_NO_WINDOW if self._platform == "win32" else 0)
        except OSError as error:
            self._fail_once("spawn", error)
            self._available = False
            self._reason = f"the tray host cannot start ({error.strerror or error})"
            return
        self._process = process
        self._sent = None
        self._visible = False
        self._unavailable = None
        threading.Thread(target=self._read, args=(process,), name="quotemem-tray-read",
                         daemon=True).start()
        threading.Thread(target=self._read_errors, args=(process,),
                         name="quotemem-tray-stderr", daemon=True).start()

    def _end(self, process: subprocess.Popen[bytes] | None) -> None:
        """Ask a host to quit, close its input, and stop it if it does not end."""
        if process is None:
            return
        self._write(process, {"op": "quit"})
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=QUIT_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=QUIT_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass

    def _write(self, process: subprocess.Popen[bytes], op: Mapping[str, object]) -> bool:
        line = (json.dumps(op, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self._write_lock:
            stream = process.stdin
            if stream is None or stream.closed:
                return False
            try:
                stream.write(line)
                stream.flush()
            except (OSError, ValueError):
                return False
        return True

    def _send(self, op: Mapping[str, object]) -> bool:
        with self._lock:
            process = self._process
        return process is not None and self._write(process, op)

    def _read(self, process: subprocess.Popen[bytes]) -> None:
        stream = cast(IO[bytes], process.stdout)
        try:
            while True:
                raw = stream.readline(MAX_EVENT_BYTES + 1)
                if not raw:
                    break
                if len(raw) > MAX_EVENT_BYTES:
                    continue
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    event: object = json.loads(line)
                except ValueError:
                    self._fail_once("unreadable_event")
                    continue
                if isinstance(event, dict):
                    self._on_event(process, cast(dict[str, object], event))
        except (OSError, ValueError):
            pass
        finally:
            self._on_exit(process)

    def _read_errors(self, process: subprocess.Popen[bytes]) -> None:
        stream = cast(IO[bytes], process.stderr)
        try:
            for raw in stream:
                self._stderr_tail.append(raw.decode("utf-8", "replace").strip()[:300])
        except (OSError, ValueError):
            pass

    def _on_exit(self, process: subprocess.Popen[bytes]) -> None:
        try:
            code = process.wait(timeout=QUIT_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            code = None
        with self._lock:
            if process is not self._process:
                return  # hidden, closed or replaced: an expected end
            self._process = None
            self._visible = False
            if self._closed.is_set() or self._hidden:
                return
            if self._unavailable is not None:
                # The host said why no tray can show the icon, then ended: not a crash.
                self._available = False
                self._reason = self._unavailable
                self._unavailable = None
                return
            self._restarts += 1
            self._fail_once("host_exited", exit_code=code, restarts=self._restarts,
                            said=list(self._stderr_tail)[-3:])
            if self._restarts > MAX_RESTARTS:
                self._available = False
                self._reason = "the tray host stopped"

    def _on_event(self, process: subprocess.Popen[bytes], event: Mapping[str, object]) -> None:
        with self._lock:
            if process is not self._process:
                return
        kind = event.get("event")
        try:
            if kind == "ready":
                with self._lock:
                    self._visible = True
                    self._notifies = event.get("notify") is not False
                    self._reason = None
                    self._unavailable = None
                self._refresh(force=True)
                self._welcome()
            elif kind == "waiting":
                self._send(self._view()[0])
            elif kind == "activate":
                self._open()
            elif kind == "menu":
                self._menu(event.get("id"))
            elif kind == "closed":
                with self._lock:
                    self._visible = False
            elif kind == "unavailable":
                reason = event.get("reason")
                with self._lock:
                    self._visible = False
                    self._unavailable = (reason[:300] if isinstance(reason, str) and reason
                                         else "unavailable")
            elif kind == "error":
                message = event.get("message")
                self._fail_once("host_error",
                                said=[message[:300]] if isinstance(message, str) else [])
        except Exception as error:  # noqa: BLE001
            self._fail_once("event", error)

    # Menu ---------------------------------------------------------------------------
    def _menu(self, item: object) -> None:
        if item == "open":
            self._open()
        elif item == "update":
            self._open("settings")
        elif item == "cloud_open":
            self._open("cloud")
        elif item == "cloud_sync":
            if self._sync_now is not None:
                threading.Thread(target=self._sync, name="quotemem-tray-sync",
                                 daemon=True).start()
        elif item == "folder":
            argv = file_browser_argv(self._data_dir, self._environ, platform=self._platform)
            if argv is not None:
                self._send({"op": "launch", "argv": argv})
        elif item == "stop":
            self._send(self._set_op("stopping", None, 0, cloud_items=False))
            threading.Thread(target=self._stop, name="quotemem-tray-stop", daemon=True).start()
        elif item == "hide":
            threading.Thread(target=self.hide, name="quotemem-tray-hide", daemon=True).start()

    def _open(self, section: str | None = None) -> bool:
        try:
            if section is not None and self._section_link is not None:
                url = self._section_link(section)
            else:
                url = self._link()
        except Exception as error:  # noqa: BLE001
            self._fail_once("link", error)
            return False
        argv = open_app_window(url, self._environ, platform=self._platform)
        return argv is not None and self._send({"op": "launch", "argv": argv})

    def _sync(self) -> None:
        sync_now = self._sync_now
        if sync_now is None:
            return
        try:
            sync_now()
        except Exception as error:  # noqa: BLE001
            self._fail_once("sync", error)
        self._refresh()

    def _stop(self) -> None:
        try:
            self._stop_service()
        except Exception as error:  # noqa: BLE001
            self._fail_once("stop", error)

    def _welcome(self) -> None:
        """Show the first-start notice once per data folder."""
        with self._lock:
            if self._welcomed:
                return
            self._welcomed = True
            starting = _mapping(self._sent).get("state") == "starting"
        folder = self._data_dir / "console"
        marker = folder / WELCOME_MARKER
        try:
            if marker.exists():
                return
            from quotemem.core.platform_files import ensure_private_directory, open_private_file

            ensure_private_directory(folder)
            os.close(open_private_file(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            return
        except Exception as error:  # noqa: BLE001
            self._fail_once("welcome", error)
        key = "welcome.windows" if self._platform == "win32" else "welcome.click"
        if starting:
            key += "_starting"
        self._send({"op": "notify", "title": text(self._language, "welcome.title"),
                    "text": text(self._language, key)})

    # Refresh ------------------------------------------------------------------------
    def _set_op(self, state: TrayState, reason: str | None, agents: int,
                cloud: Mapping[str, object] | None = None, *,
                cloud_items: bool = True, opening: object = None) -> dict[str, object]:
        line = status_line(self._language, state, reason, agents, _progress(cloud))
        if state == "starting" and isinstance(opening, str):
            line = SEPARATOR.join(("QuoteMem", opening))
        items = cloud_menu(self._language, cloud, int(time.time() * 1000),
                           can_sync=self._sync_now is not None) if cloud_items else []
        if state != "stopping":
            report = update_view.status()
            if report.get("download"):
                offer = text(self._language, "update", version=report["latest"])
            elif report.get("preparing"):
                offer = text(self._language, "preparing", version=report["preparing"])
            elif report.get("updated"):
                offer = text(self._language, "updated", **report["updated"])
            else:
                offer = None
            if offer:
                items.append({"id": "update", "label": offer})
        return {"op": "set", "state": state, "tooltip": line,
                "icon": str(icon_file(state, platform=self._platform)),
                "menu": menu(self._language, line, items)}

    def _view(self) -> tuple[dict[str, object], Mapping[str, object] | None]:
        """The host's ``set`` operation and the cloud copy summary it shows."""
        snapshot: Mapping[str, object] | None = None
        try:
            snapshot = self._snapshot()
            state, reason = tray_state(snapshot)
        except Exception as error:  # noqa: BLE001
            self._fail_once("snapshot", error)
            state, reason = "starting", None
        cloud = cloud_summary(snapshot)
        agents = 0
        if state == "running":
            try:
                agents = active_agents(self._clients())
            except Exception as error:  # noqa: BLE001
                self._fail_once("clients", error)
        opening = _mapping(_mapping(snapshot).get("opening_text")).get(self._language)
        return self._set_op(state, reason, agents, cloud, opening=opening), cloud

    def _refresh(self, *, force: bool = False) -> None:
        op, cloud = self._view()
        with self._lock:
            if not self._visible:
                return
            state = _mapping(cloud).get("state")
            alert = state in CLOUD_ALERTS and state != self._cloud_state
            self._cloud_state = state
            changed = force or op != self._sent
            if changed:
                self._sent = op
        if changed:
            self._send(op)
        if alert and cloud is not None:
            self._send({"op": "notify", "title": text(self._language, "cloud.notify_title"),
                        "text": cloud_notice(self._language, cloud, int(time.time() * 1000))})

    def _refresh_loop(self) -> None:
        while not self._closed.wait(self._refresh_seconds):
            try:
                with self._lock:
                    wanted = (self._available and not self._hidden
                              and self._disabled is None and not self._running())
                    if wanted and self._process is None:
                        self._spawn()
                self._refresh()
            except Exception as error:  # noqa: BLE001
                self._fail_once("refresh", error)

    # Logging ------------------------------------------------------------------------
    def _fail_once(self, stage: str, error: BaseException | None = None, *,
                   exit_code: int | None = None, restarts: int | None = None,
                   said: Sequence[str] = ()) -> None:
        """Write a failure at ``stage`` (``core.log_words.TRAY_STAGES``) to the log, once, or
        once for each restart. ``said``: the host's own words, for the terminal only."""
        with self._lock:
            if (stage, restarts) in self._logged:
                return
            self._logged.add((stage, restarts))
        service_log.fault(service_log.Place.TRAY, error, stage=stage, exit_code=exit_code,
                          restarts=restarts)
        if said:
            notice({"event": "tray", "stage": stage, "host": list(said)}, error=True)
