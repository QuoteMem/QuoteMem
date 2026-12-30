"""Own the demo directory, optional chat and the lifetime of the second service."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import httpx

from quotemem.agent.model_cache import PROGRESS_FILE, model_download, server_download
from quotemem.agent.probe import probe_chat, response_code
from quotemem.agent.routing import ProviderRoutes, RoutedClient
from quotemem.agent.settings import ChatEndpoint, resolve_endpoints
from quotemem.api.memory_list import MemoryListRequestV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.model_identity import DEFAULT_PROVIDER_BASE_URL, resolve_role
from quotemem.core.platform_files import (
    OF_THE_SYSTEM,
    ensure_private_directory,
    local_path,
    lock_exclusive,
    open_private_file,
    read_private,
    rebuild_file_name,
    replace_private,
    validate_private_path,
)
from quotemem.core.settings_table import FILE_VARIABLE
from quotemem.core.terminal import say

if TYPE_CHECKING:
    from quotemem.agent.console.app import ConsoleApp
    from quotemem.agent.local_embedding import LocalModel

DEMO_BACKUP: Final = (
    "Cloud copy is unavailable in demo mode. Close the demo and use quotemem export "
    "with --data-dir, --out and --passphrase-env to keep a restorable copy.")
_MARK: Final = "quotemem-demo"
_LINK: Final = re.compile(r"http://127\.0\.0\.1:\d{1,5}/console/#city&code=[0-9a-f]{64}")
_BAD: Final = "Choose an empty folder or a QuoteMem demo folder"


def default_folder() -> Path:
    """Independent of the personal store's path and settings."""
    return Path.home() / ".quotemem-demo"


def _resolved(path: Path) -> Path:
    path = local_path(path.expanduser().resolve())
    return Path(str(path).casefold()) if sys.platform in ("win32", "darwin") else path


def separate(personal: Path, folder: Path) -> None:
    """A backup of either directory must never include the other."""
    own, demo = _resolved(personal), _resolved(folder)
    if demo.is_relative_to(own) or own.is_relative_to(demo):
        raise QuoteMemError("workspace_unsafe", _BAD)


def installation(folder: Path) -> str | None:
    """The marker is a public installation id, never a credential."""
    try:
        if folder.is_symlink() or folder.is_junction():
            return None
        raw = read_private(folder / _MARK)
        if re.fullmatch(b"QuoteMem demo 1 [0-9a-f]{32}", raw):
            return raw.split()[-1].decode("ascii")
    except (OSError, QuoteMemError):
        pass
    return None


class ForeignItem(QuoteMemError):
    def __init__(self, item: Path) -> None:
        self.item = str(item)
        super().__init__("workspace_unsafe", f"Move {item} out of the demo before clearing it")


def _store_in(folder: Path) -> Path | None:
    """Identify a data directory or its workspace by the database and its layout."""
    for workspace in (folder / "workspace", folder):
        if workspace == folder and not (folder / "workspace.json").is_file():
            continue
        for name in ("memory.db", "hb-system.db"):
            database = workspace / name
            if database.is_file():
                return database
    return None


def check_folder(folder: Path, *, demo: bool, environment: Mapping[str, str] | None = None,
                 personal: Path | None = None) -> None:
    """Check both directions before creating a store or writing its first file."""
    from quotemem.agent.settings import default_data_dir

    folder = folder.expanduser()
    root = folder.resolve()
    for parent in (root, *root.parents):
        if (not demo or parent != root) and os.path.isfile(parent / _MARK):
            raise QuoteMemError("workspace_unsafe", "Open a demo folder with quotemem sample")
        if demo and parent != root and _store_in(parent):
            raise QuoteMemError("workspace_unsafe", _BAD)
    if not demo:
        return
    if folder.is_symlink() or folder.is_junction() or root.parent == root or re.fullmatch(
            r"[.]qm-demo-[0-9a-f]{64}[.]clearing-[0-9a-f]{32}", root.name):
        raise QuoteMemError("workspace_unsafe", _BAD)
    env = os.environ if environment is None else environment
    separate(personal or default_data_dir(env), root)
    separate(Path.home() / ".quotemem", root)
    with suppress(json.JSONDecodeError):
        record: object = json.loads(env.get(FILE_VARIABLE, "null"))
        if isinstance(record, dict):
            path = cast(dict[str, object], record).get("path")
            if isinstance(path, str) and path:
                separate(Path(path).expanduser().parent, root)


# Top-level products of compose, the demo model cache and a folder rebuild.
_DIRECTORIES = {"workspace", "console", "models", "places", "log", "rebuild", "engines"}
_FILES = {_MARK, "agent.json", "token", "main-user", "settings.json", "spend.json",
          "kept-secrets.json", "calibration.json", "early-fuse.json", "secret-values.sqlite",
          "secret-values.sqlite-wal", "secret-values.sqlite-shm", "secret-values.sqlite-journal"}


def inspect_demo(folder: Path, expected: str | None = None) -> str:
    """Refuse the whole operation before removing the first item."""
    marker = installation(folder)
    if expected is not None and marker != expected:
        raise QuoteMemError("operation_conflict", "This demo has changed")
    if not marker:
        raise QuoteMemError("workspace_unsafe", _BAD)

    def walk(directory: Path) -> None:
        for entry in directory.iterdir():
            item = entry.relative_to(folder)
            if entry.is_junction() or entry.name.casefold() == "service.env":
                raise ForeignItem(item)
            if entry.is_symlink():
                # The model worker extracts tar libraries into a temporary cache directory.
                with suppress(OSError, RuntimeError):
                    if (len(item.parts) > 1 and item.parts[0] == "models"
                            and not entry.readlink().is_absolute()
                            and entry.resolve().is_relative_to((folder / "models").resolve())):
                        continue
                raise ForeignItem(item)
            if entry.is_dir():
                if directory == folder and entry.name not in _DIRECTORIES:
                    raise ForeignItem(item)
                database = _store_in(entry)
                if database and database.parent != folder / "workspace":
                    raise ForeignItem(database.relative_to(folder))
                walk(entry)
            elif directory == folder:
                if not entry.is_file() or (
                    entry.name not in OF_THE_SYSTEM and rebuild_file_name(entry.name) not in _FILES
                ):
                    raise ForeignItem(item)
            elif entry.name.casefold() == _MARK:
                raise ForeignItem(item)

    walk(folder)
    validate_private_path(folder, directory=True)
    return marker


def _prefix(folder: Path) -> str:
    digest = hashlib.sha256(os.fsencode(_resolved(folder).name)).hexdigest()
    return ".qm-demo-" + digest


@contextmanager
def lifecycle(folder: Path, environment: Mapping[str, str] | None = None,
              personal: Path | None = None) -> Iterator[None]:
    """Keep the same native lock across claim, server shutdown and retirement."""
    folder = folder.expanduser().absolute()
    check_folder(folder, demo=True, environment=environment, personal=personal)
    folder.parent.mkdir(parents=True, exist_ok=True)
    prefix = _prefix(folder)
    lock = folder.with_name(prefix + ".lock")
    while True:
        with os.fdopen(open_private_file(lock, os.O_RDWR | os.O_CREAT), "r+b") as file:
            try:
                lock_exclusive(file.fileno())
            except BlockingIOError:
                raise QuoteMemError(
                    "workspace_locked", "The demo is open or being cleared") from None
            held = os.fstat(file.fileno())
            try:
                if not os.path.samestat(held, lock.lstat()):
                    continue
            except FileNotFoundError:
                continue
            for retired in folder.parent.glob(prefix + ".clearing-*"):
                marker = installation(retired)
                if marker and retired.name == prefix + ".clearing-" + marker:
                    inspect_demo(retired, marker)
                    _finish(retired)
            yield
            if not os.path.lexists(folder):
                # Windows denies deletion while any opener holds a non-delete-sharing handle.
                if os.name == "nt":
                    file.close()
                with suppress(FileNotFoundError, PermissionError):
                    if os.path.samestat(held, lock.lstat()):
                        lock.unlink()
            return


def claim(folder: Path, *, restoring: bool = False) -> Path:
    with lifecycle(folder):
        return claim_owned(folder, restoring=restoring)


def claim_owned(folder: Path, *, restoring: bool = False) -> Path:
    folder = folder.expanduser().absolute()
    if installation(folder):
        inspect_demo(folder)
    else:
        if folder.exists() and any(
                entry.name not in OF_THE_SYSTEM or entry.is_symlink() or not entry.is_file()
                for entry in folder.iterdir()):
            from quotemem.agent.rebuild import can_restore_demo

            if not restoring or not can_restore_demo(folder):
                raise QuoteMemError("workspace_unsafe", _BAD)
        folder.parent.mkdir(parents=True, exist_ok=True)
        ensure_private_directory(folder)
        replace_private(folder / _MARK, b"QuoteMem demo 1 " + secrets.token_hex(16).encode())
    return folder


def _remove(root: Path, path: Path) -> None:
    """The local runtime seals its module files read-only, also on Windows."""
    if path.is_symlink():
        path.unlink()
    elif path.is_junction():
        path.rmdir()
    elif not path.resolve(strict=True).is_relative_to(root):
        raise QuoteMemError("workspace_unsafe", _BAD)
    elif path.is_dir():
        if not path.stat().st_mode & stat.S_IWUSR:
            path.chmod(0o700)
        for child in path.iterdir():
            _remove(root, child)
        path.rmdir()
    else:
        try:
            path.unlink()
        except PermissionError:
            if os.name != "nt" or not path.is_file() or path.stat().st_nlink != 1:
                raise
            path.chmod(stat.S_IWRITE)
            path.unlink()


def erase(folder: Path, expected: str | None = None, *,
          environment: Mapping[str, str] | None = None, personal: Path | None = None) -> None:
    folder = folder.expanduser().absolute()
    if not folder.parent.is_dir() and not expected:
        return
    with lifecycle(folder, environment, personal):
        if expected or os.path.lexists(folder):
            erase_owned(folder, expected)


def erase_owned(folder: Path, expected: str | None) -> None:
    from quotemem.agent.places import stop_installs

    marker = inspect_demo(folder, expected)
    stop_installs(folder)
    inspect_demo(folder, marker)
    retired = folder.with_name(_prefix(folder) + ".clearing-" + marker)
    if os.path.lexists(retired):
        raise QuoteMemError("workspace_unsafe", _BAD)
    folder.rename(retired)
    if installation(retired) != marker:
        raise QuoteMemError("operation_conflict", "This demo has changed")
    _finish(retired)


def _finish(folder: Path) -> None:
    root = folder.resolve(strict=True)
    for path in folder.iterdir():
        if path.name != _MARK:
            _remove(root, path)
    (folder / _MARK).unlink()
    folder.rmdir()


class DemoControl:
    """Only the personal console can open a child. Only that child can download or use chat."""

    def __init__(self, console: ConsoleApp, routes: ProviderRoutes, folder: Path,
                 local: LocalModel | None, environment: Mapping[str, str]) -> None:
        self.console = console
        self.routes = routes
        self.local = local
        self.folder = folder if local else default_folder()
        self.personal = folder if local is None else None
        self._paths = {FILE_VARIABLE: environment.get(FILE_VARIABLE, "")}
        self.environment = {k: v for k, v in environment.items() if k.upper() in {
            "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "LOCALAPPDATA",
            "APPDATA", "WINDIR", "LANG", "PYTHONPATH", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE",
            "NO_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
        }}
        self.child: subprocess.Popen[bytes] | None = None
        self._links: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._touched = time.monotonic()
        self._share = False
        self._offered = ""
        self._answer: queue.Queue[str] = queue.Queue()
        self._counts: queue.Queue[int | None] = queue.Queue()
        self._connected = False
        self.finished = threading.Event()
        self.removed = False
        self.clearing = False
        self.confirmed: str | None = None
        self.state = "waiting"
        self.chat_error: str | None = None
        if local and console.gateway.settings and not console.gateway.settings.stopped:
            routes.health.chat_refused = self._refused

    def _refused(self, chat: ChatEndpoint, response: httpx.Response) -> None:
        """A late refusal must not remove a replacement key."""
        gateway = self.console.gateway
        assert gateway.models and gateway.settings
        revision = gateway.settings.now().revision
        if not chat.api_key or chat is not self.routes.chat:
            return
        status = response.status_code
        code = response_code(response, chat.api_key)
        if status == 402 or code in ("Arrearage", "insufficient_quota"):
            reason = "arrears"
        elif status in (401, 403):
            reason = f"http_{status}"
        else:
            return
        with suppress(QuoteMemError):
            gateway.models.change(None, revision)
            self.chat_error = reason

    def _personal_count(self) -> int | None:
        if self.local:
            if self._connected and say("count"):
                try:
                    return self._counts.get(timeout=5)
                except queue.Empty:
                    return None
            return None
        gateway = self.console.gateway
        if gateway.store and gateway.store.open:
            try:
                page = gateway.store.list_memories(MemoryListRequestV1(
                    user_id=gateway.default_user_id, limit=1))
                return sum(int(n) for n in json.loads(page)["counts"].values())
            except QuoteMemError:
                pass
        return None

    def _progress(self) -> tuple[int, int]:
        if not self.local:
            return 0, 0
        cache = self.local.files.cache
        assert cache is not None
        files = [model_download(self.local.files.source)]
        with suppress(QuoteMemError):
            files.append(server_download())
        done = 0
        total = sum(f.size for f in files)
        for file in files:
            with suppress(OSError):
                if (cache / file.name).stat().st_size == file.size:
                    done += file.size
                    continue
            with suppress(OSError, ValueError, KeyError, TypeError):
                progress = json.loads((cache / PROGRESS_FILE).read_bytes())
                if file.name == progress["name"]:
                    done += int(progress["received"])
        return max(0, total - done), min(99, done * 100 // total)

    def status(self) -> dict[str, object]:
        self._touched = time.monotonic()
        marker = installation(self.folder)
        size, progress = self._progress()
        return {"installed": bool(marker), "installation": marker,
                "personal_count": self._personal_count() if marker and not self.local else None,
                "active": self.local is not None, "can_share": self._share,
                "model": "Qwen3 Embedding 0.6B", "bytes": size,
                "state": self.state, "progress": 100 if self.state == "ready" else progress,
                "chat": bool(self.local and self.routes.chat.api_key),
                "chat_error": self.chat_error,
                "provider": "Alibaba Cloud Model Studio", "chat_model": self.routes.chat.model}

    def needs_chat(self, route: str, body: dict[str, object]) -> bool:
        return not self.routes.chat.api_key and (
            route in {"assist", "assist/stream", "add"} or
            (route == "forget/prepare" and "statement" in body))

    def _download(self) -> None:
        assert self.local
        try:
            self.local.prepare()
        except (OSError, QuoteMemError):
            self.state = "failed"
        else:
            self.state = "ready"

    def connect(self, key: object) -> bool:
        """Keep a checked key in the demo. A rebuild borrows one for replay only."""
        gateway = self.console.gateway
        assert self.local and gateway.models and gateway.settings
        if not isinstance(key, str) or not key.strip() or len(key) > 4096:
            return False
        try:
            if not gateway.settings.stopped:
                gateway.models.change({"chat_api_key": key.strip()},
                                      gateway.settings.now().revision)
                self.chat_error = None
                return True
            chat, _ = resolve_endpoints({"QUOTEMEM_CHAT_API_KEY": key.strip(),
                                         "QUOTEMEM_EMBED_PROVIDER": "local",
                                         "QUOTEMEM_CHAT_REASONING": "off"})
            check = ProviderRoutes(chat, self.routes.embedding, self.routes.dimensions)
            with RoutedClient(check) as client:
                if not probe_chat(client, check).ok:
                    return False
            self.routes.use(replace(self.routes.models, chat=chat), share=check)
        except (QuoteMemError, httpx.HTTPError, ValueError):
            return False
        return True

    def act(self, request: dict[str, object]) -> tuple[int, dict[str, object]]:
        action = request.get("action")
        with self._lock:
            try:
                if action == "confirm":
                    marker = installation(self.folder)
                    return 200, {"installed": bool(marker), "installation": marker,
                                 "personal_count": self._personal_count()}
                expected = request.get("installation")
                if action == "clear":
                    if not isinstance(expected, str) or expected != installation(self.folder):
                        return 409, {"code": "demo_changed"}
                    inspect_demo(self.folder, expected)
                    self.confirmed = expected
                if self.local is None:
                    assert self.personal is not None
                    check_folder(self.folder, demo=True, environment=self._paths,
                                 personal=self.personal)
                    if action == "open":
                        return 200, {"url": self._open()}
                    if action == "clear":
                        before = self._personal_count()
                        self.close()
                        erase(self.folder, self.confirmed, environment=self._paths,
                              personal=self.personal)
                        return 200, {"before": before, "after": self._personal_count()}
                elif self._stop.is_set():
                    return 409, {"code": "demo_closing"}
                elif action in ("clear", "exit"):
                    self.clearing = action == "clear"
                    before = self._personal_count() if self.clearing else None
                    self._stop.set()
                    if not self.clearing:
                        return 200, {}
                    if not self.finished.wait(90) or not self.removed:
                        return 503, {"code": "demo_unavailable"}
                    return 200, {"before": before, "after": self._personal_count()}
                elif action in ("download", "chat", "share"):
                    if action != "download":
                        key = request.get("key") if action == "chat" else self._shared_key()
                        if not self.connect(key):
                            return 422, {"code": "chat_check_failed"}
                    if self.state in ("waiting", "failed"):
                        self.state = "loading"
                        self._worker = threading.Thread(target=self._download, daemon=True)
                        self._worker.start()
                    return 200, self.status()
            except ForeignItem as error:
                return 409, {"code": "demo_other", "item": error.item}
            except QuoteMemError as error:
                if error.code == "operation_conflict":
                    return 409, {"code": "demo_changed"}
                return 503, {"code": "demo_unavailable"}
            except (OSError, subprocess.TimeoutExpired, queue.Empty):
                return 503, {"code": "demo_unavailable"}
        return 400, {"code": "invalid_request"}

    def _key(self) -> str:
        chat = self.routes.chat
        return chat.api_key if chat.base_url == DEFAULT_PROVIDER_BASE_URL else ""

    def _open(self) -> str:
        if self.child and self.child.poll() is None:
            assert self.child.stdin
            try:
                self.child.stdin.write(b"open\n")
                self.child.stdin.flush()
                if link := self._links.get(timeout=90):
                    if _LINK.fullmatch(link):
                        return link
                    raise QuoteMemError("service_unhealthy", "Invalid demo address")
            except BrokenPipeError:
                pass
            self.close()
        if self.child is None or self.child.poll() is not None:
            self._links = queue.Queue()
            self.child = subprocess.Popen(
                [sys.executable, "-m", "quotemem", "sample", "--from-setup",
                 "--data-dir", str(self.folder)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=self.environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._monitor, args=(self.child, self._links),
                             daemon=True).start()
        link = self._links.get(timeout=90)
        if not _LINK.fullmatch(link):
            raise QuoteMemError("service_unhealthy", "Demo mode could not start")
        return link

    def _monitor(self, child: subprocess.Popen[bytes], links: queue.Queue[str]) -> None:
        """Use only private pipes. Credentials cross only after a request from the demo."""
        assert child.stdout and child.stdin
        try:
            with child.stdout:
                for line in child.stdout:
                    answer: dict[str, object]
                    if line.strip() == b"share":
                        answer = {"key": self._key()}
                    elif line.strip() == b"count":
                        answer = {"count": self._personal_count()}
                    elif line.startswith(b"http://127.0.0.1:"):
                        answer = {"can_share": bool(self._key())}
                        links.put(line.decode("ascii").strip())
                    else:
                        continue
                    child.stdin.write(json.dumps(answer).encode() + b"\n")
                    child.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            links.put("")

    def _shared_key(self) -> str:
        if self._offered:
            return self._offered
        if not self._share or not say("share"):
            return ""
        return self._answer.get(timeout=10)

    def offer(self, environment: Mapping[str, str]) -> None:
        """The stand-alone command can offer a configured key without opening a store."""
        with suppress(QuoteMemError):
            chat = resolve_role(environment, "chat")
            if chat.base_url == DEFAULT_PROVIDER_BASE_URL and chat.api_key:
                self._offered = chat.api_key
                self._share = True

    def serve(self, port: int, setup: bool, show: Callable[[str], None]) -> None:
        def invite() -> None:
            code = self.console.auth.mint_code()
            show(f"http://127.0.0.1:{port}/console/#city&code={code}")

        if self.routes.chat.api_key:
            self.act({"action": "download"})
        invite()
        self._touched = time.monotonic()
        if setup:
            threading.Thread(target=self._parent, args=(invite,), daemon=True).start()

    def _parent(self, invite: Callable[[], None]) -> None:
        try:
            with open(sys.stdin.fileno(), "rb", closefd=False) as stream:
                for line in stream:
                    if line == b"open\n":
                        if not self._stop.is_set():
                            invite()
                    else:
                        data = json.loads(line)
                        if "key" in data:
                            self._answer.put(data["key"])
                        elif "can_share" in data:
                            self._share = data["can_share"]
                            self._connected = True
                        else:
                            self._counts.put(data["count"])
        finally:
            self._stop.set()

    async def wait(self) -> None:
        while not self._stop.is_set() and time.monotonic() - self._touched < 180:
            await asyncio.sleep(0.25)

    def close(self) -> None:
        if self.local:
            self.local.close()
            if self._worker:
                self._worker.join()
        if self.child:
            if self.child.stdin:
                self.child.stdin.close()
            self.child.wait(timeout=90)
            self.child = None
