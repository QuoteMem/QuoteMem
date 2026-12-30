"""Parallel City places in the installation and the private data directory."""

from __future__ import annotations

import errno
import os
import shutil
import sys
import threading
import time
from contextlib import ExitStack, suppress
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import BinaryIO

import httpx

from quotemem.agent import downloads
from quotemem.core import platform_files as fs
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError

from .archive import (
    BLOCK,
    Pack,
    PlaceRefusal,
    bundled_files,
    installed_size,
    managed_download,
    places_directory,
    unpack,
)
from .archive import PACKS as PACKS
from .archive import asset as asset

RELEASES = "https://github.com/QuoteMem/QuoteMem/releases/download/"


class Action(StrEnum):
    INSTALL = "install"
    REMOVE = "remove"
    CANCEL = "cancel"


class State(StrEnum):
    READY = "ready"
    ABSENT = "absent"
    DOWNLOADING = "downloading"
    CHECKING = "checking"
    FAILED = "failed"


class Failure(StrEnum):
    NETWORK = "network"
    CHECKSUM = "checksum"
    DISK_FULL = "disk_full"
    CANCELLED = "cancelled"
    REFUSED = "refused"


WATERFRONT: dict[str, object] = {
    "id": "waterfront", "built_in": True, "state": State.READY, "installed_bytes": 0,
}


def private_file(path: Path) -> BinaryIO:
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NONBLOCK", 0)
    return os.fdopen(fs.open_private_file(path, flags), "r+b")


def try_lock(file: BinaryIO) -> bool:
    try:
        fs.lock_exclusive(file.fileno())
    except BlockingIOError:
        # On Windows a terminated worker can signal exit just before its locks clear.
        if sys.platform != "win32":
            return False
        time.sleep(0.025)
        try:
            fs.lock_exclusive(file.fileno())
        except BlockingIOError:
            return False
    return True


def _wait_lock(file: BinaryIO) -> None:
    end = time.monotonic() + 15
    while not try_lock(file):
        if time.monotonic() > end:
            raise PlaceRefusal(Failure.REFUSED)
        time.sleep(0.025)


def failure_code(error: Exception) -> str:
    if isinstance(error, PlaceRefusal) and str(error) in Failure:
        return str(error)
    if isinstance(error, httpx.HTTPError):
        return Failure.NETWORK
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
        return Failure.DISK_FULL
    return Failure.REFUSED


def _is_digest(name: str) -> bool:
    return len(name) == 64 and all(c in "0123456789abcdef" for c in name)


class Place:
    """Serialize commands across services while the worker holds a separate native lock.

    Lock files stay in place. Only a live worker can make progress or publish a
    generation. Its descriptor closes on process death, leaving a resumable partial.
    """

    def __init__(self, data_dir: Path, pack: Pack) -> None:
        self.root = data_dir
        self.pack = pack
        self.folder = places_directory(data_dir) / pack.name
        self.ready = self.folder / pack.sha256
        self.partial = self.folder / (pack.sha256 + ".part")
        self.stage = self.folder / ".stage"
        self.status = self.folder / ".status"

    def _row(
        self, state: State, error: str | None = None, *, verify: bool = False
    ) -> dict[str, object]:
        row: dict[str, object] = {
            "id": self.pack.name,
            "built_in": self.pack.bundled,
            "version": self.pack.version,
            "credit": self.pack.credit,
            "bytes": self.pack.size,
            "state": state,
            "installed_bytes": self.pack.installed,
            "error": error,
        }
        if row["built_in"]:
            row["installed_bytes"] = self.pack.size
        elif state == State.READY:
            row["installed_bytes"] = installed_size(self.root, self.pack, verify=verify)
        elif state in (State.ABSENT, State.FAILED) and self.pack.url and self._has_previous():
            row["update"] = f"New version, {(self.pack.size + 500_000) // 1_000_000} MB"
        if state == State.DOWNLOADING:
            row["bytes_done"] = self._done()
        if error == Failure.DISK_FULL:
            with suppress(OSError):
                missing = self._required() - shutil.disk_usage(self.folder).free
                if missing > 0:
                    row["bytes_needed"] = missing
        return row

    def _done(self) -> int:
        try:
            return min(self.partial.lstat().st_size, self.pack.size)
        except FileNotFoundError:
            return 0

    def _required(self) -> int:
        return self.pack.size - self._done() + self.pack.installed

    def _has_previous(self) -> bool:
        """Look for a completed install without trusting its contents for rendering."""
        with suppress(OSError, ValueError):
            for folder in (self.root, self.folder.parent, self.folder):
                fs.validate_private_path(folder, directory=True)
            for path in self.folder.iterdir():
                if path == self.ready or not _is_digest(path.name):
                    continue
                with suppress(OSError, ValueError):
                    fs.validate_private_path(path, directory=True)
                    fs.validate_private_path(path / ".verified")
                    fs.validate_private_path(path / "pack.json")
                    return True
        return False

    def _ready(self) -> bool:
        try:
            fs.validate_private_path(self.ready, directory=True)
        except FileNotFoundError:
            return False
        return True

    def _busy(self) -> dict[str, object]:
        return self._row(State.CHECKING if self._done() == self.pack.size else State.DOWNLOADING)

    def _retire_downloads(self) -> None:
        """Leave active transfers, changed directories and other places alone."""
        for folder in (self.root, self.folder.parent, self.folder):
            fs.validate_private_path(folder, directory=True)
        with private_file(self.folder / ".control") as control:
            if not try_lock(control):
                return
            with private_file(self.folder / ".job") as job:
                if not try_lock(job):
                    return
                retired = self.folder / ".retired"
                if retired.exists():
                    fs.validate_private_path(retired, directory=True)
                    fs.retry_sharing(partial(shutil.rmtree, retired))
                for path in self.folder.iterdir():
                    if not _is_digest(path.name):
                        continue
                    with suppress(OSError, ValueError, KeyError, TypeError, RecursionError):
                        if managed_download(self.root, self.pack, path):
                            fs.retry_sharing(partial(path.rename, retired))
                            fs.retry_sharing(partial(shutil.rmtree, retired))

    def view(self) -> dict[str, object]:
        """Finish abandoned cleanup and report status without starting a download."""
        if self.pack.bundled:
            try:
                bundled_files(self.pack)
            except (OSError, ValueError):
                return self._row(State.FAILED, Failure.CHECKSUM)
            with suppress(OSError, ValueError):
                self._retire_downloads()
            return self._row(State.READY)
        try:
            for folder in (self.root, self.folder.parent, self.folder):
                fs.validate_private_path(folder, directory=True)
            # A status probe must never look like an install to a competing
            # command. Take the short command lock before probing the job.
            with ExitStack() as stack:

                def existing(path: Path) -> BinaryIO:
                    fd = fs.open_private_file(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
                    return stack.enter_context(os.fdopen(fd, "rb"))

                _wait_lock(existing(self.folder / ".control"))
                if not try_lock(existing(self.folder / ".job")):
                    return self._busy()
                if self._recover():
                    return self._row(State.READY)
                code = existing(self.status).read(32).strip().decode("ascii")
                return self._row(State.FAILED, code if code in Failure else Failure.CANCELLED)
        except FileNotFoundError:
            return self._row(State.ABSENT)
        except (OSError, ValueError) as error:
            return self._row(State.FAILED, failure_code(error))

    def _check(self) -> None:
        if self._stopped():
            raise PlaceRefusal(Failure.CANCELLED)

    def _stopped(self) -> bool:
        return not self.status.exists()

    def _fetch(self, file: BinaryIO) -> None:
        """Fill ``file`` with the pack. Only a listed pack of a QuoteMem release is asked for."""
        pack = self.pack
        if pack != PACKS.get(pack.name) or not pack.url.startswith(RELEASES):
            raise PlaceRefusal(Failure.REFUSED)
        item = downloads.Download(pack.name, pack.size, pack.sha256, (downloads.github(pack.url),))
        try:
            downloads.fill(item, file, cancelled=self._stopped)
        except downloads.DownloadError as error:
            raise PlaceRefusal(Failure(error.problem)) from None

    def _recover(self, *, resume: bool = False) -> bool:
        """With both locks held, finish cleanup without discarding a resumable job."""
        published = self._ready()
        self._discard_staging()
        if published or (not resume and not self.status.exists()):
            self.partial.unlink(missing_ok=True)
            self.status.unlink(missing_ok=True)
        return published

    def _discard_staging(self) -> None:
        retired = self.folder / ".retired"
        for path in (retired, self.stage):
            if path.exists():
                fs.validate_private_path(path, directory=True)
                fs.retry_sharing(partial(shutil.rmtree, path))

    def _clean(self, *, keep: Path | None = None) -> None:
        """Unpublish by rename before deleting the first file."""
        self._discard_staging()
        retired = self.folder / ".retired"
        for path in self.folder.iterdir():
            if path == keep or path.name.startswith("."):
                continue
            if not _is_digest(path.name.removesuffix(".part")):
                continue
            if path.suffix == ".part":
                path.unlink()
            else:
                fs.validate_private_path(path, directory=True)
                fs.retry_sharing(partial(path.rename, retired))
                fs.retry_sharing(partial(shutil.rmtree, retired))

    def _transfer(self, local: Path | None) -> None:
        self._discard_staging()
        with private_file(self.partial) as file:
            if local is not None:
                file.truncate(0)
            if self._required() > shutil.disk_usage(self.folder).free:
                raise PlaceRefusal(Failure.DISK_FULL)
            if local is None:
                self._fetch(file)
            else:
                with os.fdopen(fs.open_regular_file(local, os.O_RDONLY), "rb") as source:
                    if os.fstat(source.fileno()).st_size != self.pack.size:
                        raise PlaceRefusal(Failure.CHECKSUM)
                    while piece := source.read(BLOCK):
                        self._check()
                        if file.tell() + len(piece) > self.pack.size:
                            raise PlaceRefusal(Failure.CHECKSUM)
                        file.write(piece)
            file.flush()
            fs.ensure_private_directory(self.stage)
            unpack(self.pack, file, self.stage, self._check)
        self._check()
        if not self.pack.url:
            from .local import write_pin

            write_pin(self.stage, self.pack)
        fs.retry_sharing(partial(self.stage.rename, self.ready))
        self._clean(keep=self.ready)
        self.status.unlink(missing_ok=True)

    def _write(self, code: str) -> None:
        with private_file(self.status) as status:
            status.write(code.ljust(32).encode("ascii"))
            status.truncate()

    def _worker(
        self, job: BinaryIO, local: Path | None, asked: service_log.LogId | None
    ) -> dict[str, object]:
        with job, service_log.working(asked):
            try:
                self._transfer(local)
                service_log.work(service_log.Place.PLACES, done=1)
                return self._row(State.READY)
            except Exception as error:  # One content-free failure at the thread boundary.
                code = failure_code(error)
                if code != Failure.CANCELLED:
                    service_log.fault(service_log.Place.PLACES, error, told=True)
                with suppress(OSError, QuoteMemError):
                    if self.stage.exists():
                        fs.validate_private_path(self.stage, directory=True)
                        shutil.rmtree(self.stage)
                    if code in (Failure.CHECKSUM, Failure.REFUSED) or local is not None:
                        self.partial.unlink(missing_ok=True)
                with suppress(OSError, QuoteMemError):
                    if self.status.exists():
                        self._write(code)
                return self._row(State.FAILED, code)

    def change(
        self, action: str, *, local: Path | None = None, background: bool = False
    ) -> dict[str, object]:
        """Install, cancel or remove under the command lock; workers can outlive pages."""
        if self.pack.bundled:
            raise PlaceRefusal("built_in")
        try:
            self.root.parent.mkdir(parents=True, exist_ok=True)
            for folder in (self.root, self.folder.parent, self.folder):
                fs.ensure_private_directory(folder)
            with private_file(self.folder / ".control") as control, ExitStack() as owned:
                _wait_lock(control)
                job = owned.enter_context(private_file(self.folder / ".job"))
                if action in (Action.CANCEL, Action.REMOVE):
                    active = not try_lock(job)
                    self.status.unlink(missing_ok=True)
                    if active:
                        _wait_lock(job)
                    self.status.unlink(missing_ok=True)
                    if action == Action.REMOVE:
                        self._clean()
                        if not self.pack.url:
                            from .local import clear_replies

                            clear_replies(self.folder.parent)
                    elif active and self._ready():
                        # Cancellation raced the final publication rename.
                        fs.retry_sharing(partial(self.ready.rename, self.folder / ".retired"))
                        fs.retry_sharing(partial(shutil.rmtree, self.folder / ".retired"))
                    return self._row(State.READY if self._recover() else State.ABSENT)
                if action != Action.INSTALL or (not self.pack.url and local is None):
                    raise PlaceRefusal(Failure.REFUSED)
                if not try_lock(job):
                    return self._busy()
                if self._recover(resume=True):
                    try:
                        current = self._row(State.READY, verify=True)
                    except (FileNotFoundError, PlaceRefusal):
                        # The current generation is incomplete. Keep old generations
                        # until the replacement has passed all of its checks.
                        fs.retry_sharing(partial(self.ready.rename, self.folder / ".retired"))
                    else:
                        self._clean(keep=self.ready)
                        return current
                self._write(Failure.CANCELLED)
                if background:
                    row = self._busy()
                    threading.Thread(
                        target=self._worker, args=(job, local, service_log.asking()),
                        name="place-install", daemon=True,
                    ).start()
                    owned.pop_all()
                    return row
                owned.pop_all()
            return self._worker(job, local, service_log.asking())
        except (OSError, ValueError, RuntimeError) as error:
            return self._row(State.FAILED, failure_code(error))


def stop_installs(root: Path) -> None:
    """Cancel active downloads and wait until workers release their last file handle."""
    for pack in PACKS.values():
        place = Place(root, pack)
        if not (place.folder / ".job").is_file():
            continue
        try:
            with private_file(place.folder / ".control") as control:
                _wait_lock(control)
                with private_file(place.folder / ".job") as job:
                    if not try_lock(job):
                        place.status.unlink(missing_ok=True)
                        _wait_lock(job)
        except PlaceRefusal:
            raise QuoteMemError("workspace_locked", "A map download is still stopping") from None


def listing(data_dir: Path) -> dict[str, object]:
    """List built-in and optional places for the console and CLI."""
    from .local import local_packs

    rows = [Place(data_dir, pack).view() for pack in PACKS.values()]
    if WATERFRONT["id"] not in PACKS:
        rows.insert(1 if rows and rows[0]["built_in"] else 0, WATERFRONT)
    for pack in local_packs(data_dir):
        row = Place(data_dir, pack).view()
        if row["state"] != State.ABSENT:
            rows.append(dict(row, local=True))
    return {"places": rows}
