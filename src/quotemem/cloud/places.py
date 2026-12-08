"""The folders the setup offers and the check of a chosen folder.

`places` lists, best effort and without creating anything: removable disks (macOS
``/Volumes/*`` except the system volume, Linux ``/media/$USER/*`` and the same folders
under ``/run``, Windows removable drives), network folders (Linux ``/mnt/*`` on a
network filesystem, Windows network drives), cloud drives' synced folders (iCloud Drive,
``~/Library/CloudStorage/*``, ``~/Dropbox``, ``%OneDrive%``) and the home folder.

`check_folder` refuses a folder that cannot hold the copy, and warns about one that holds it
poorly: on the same disk as the data folder, or synced by a cloud drive (whose trash and
version history may keep deleted copy files, and which must keep the folder downloaded).
"""

from __future__ import annotations

import os
import secrets
import shutil
import string
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from quotemem.cloud.folder import copy_root
from quotemem.cloud.formats import MARKER_NAME, CloudError, marker_store

NETWORK_FILESYSTEMS: Final = frozenset({"nfs", "nfs4", "cifs", "smb3", "smbfs", "afpfs",
                                        "fuse.sshfs", "davfs", "9p"})


@dataclass(frozen=True)
class Place:
    path: str
    label: str
    kind: str
    free_bytes: int | None

    def document(self) -> dict[str, object]:
        return {"path": self.path, "label": self.label, "kind": self.kind,
                "free_bytes": self.free_bytes}


def _free(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _children(folder: Path) -> list[Path]:
    try:
        return sorted(child for child in folder.iterdir()
                      if child.is_dir() and not child.name.startswith("."))
    except OSError:
        return []


def _network_mounts(mounts: Path) -> set[str]:
    try:
        lines = mounts.read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    return {fields[1] for line in lines if len(fields := line.split()) >= 3
            and fields[2] in NETWORK_FILESYSTEMS}


def cloud_drives(home: Path, environ: Mapping[str, str]) -> list[Path]:
    """The cloud drives' synced folders that exist."""
    found = [home / "Library" / "Mobile Documents" / "com~apple~CloudDocs",
             *_children(home / "Library" / "CloudStorage"), home / "Dropbox"]
    onedrive = environ.get("OneDrive", "").strip()
    if onedrive:
        found.append(Path(onedrive))
    return [path for path in found if path.is_dir()]


def _windows_drives() -> list[tuple[Path, str]]:
    import ctypes

    kernel: Any = vars(ctypes)["windll"].kernel32
    drives: list[tuple[Path, str]] = []
    mask = int(kernel.GetLogicalDrives())
    for number, letter in enumerate(string.ascii_uppercase):
        if mask >> number & 1:
            root = f"{letter}:\\"
            kind = int(kernel.GetDriveTypeW(root))
            if kind == 2:
                drives.append((Path(root), "removable"))
            elif kind == 4:
                drives.append((Path(root), "network"))
    return drives


def places(*, home: Path | None = None, environ: Mapping[str, str] | None = None,
           platform: str = sys.platform, volumes: Path = Path("/Volumes"),
           media: Sequence[Path] | None = None, mnt: Path = Path("/mnt"),
           mounts: Path = Path("/proc/mounts")) -> list[Place]:
    """The folders offered for the copy (the arguments replace the system's in tests)."""
    home = Path.home() if home is None else home
    environ = os.environ if environ is None else environ
    found: list[tuple[Path, str]] = []
    if platform == "darwin":
        system = _device(Path("/"))
        found += [(path, "removable") for path in _children(volumes)
                  if _device(path) not in (None, system)]
    elif platform.startswith("linux"):
        user = environ.get("USER", "")
        roots = media if media is not None else [Path("/media") / user,
                                                 Path("/run/media") / user]
        for root in roots:
            found += [(path, "removable") for path in _children(root)]
        network = _network_mounts(mounts)
        found += [(path, "network") for path in _children(mnt) if str(path) in network]
    elif platform == "win32":
        try:
            found += _windows_drives()
        except (OSError, AttributeError):
            pass
    found += [(path, "cloud_drive") for path in cloud_drives(home, environ)]
    found.append((home, "home"))
    return [Place(str(path), path.name or str(path), kind, _free(path)) for path, kind in found]


def _device(path: Path) -> int | None:
    try:
        return path.stat().st_dev
    except OSError:
        return None


def _within(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def check_folder(path: str, data_dir: Path, *, store_id: str | None = None,
                 home: Path | None = None,
                 environ: Mapping[str, str] | None = None) -> dict[str, object]:
    """The answer of ``check-folder``: ``ok``, the folder, its copy root, the refusal code
    and message, which copy it holds (``none``, ``this_store`` (``store_id``'s) or
    ``other``), its free bytes, whether it is on the data folder's disk, and the warnings."""
    answer: dict[str, object] = {"ok": False, "path": path, "root": None, "code": None,
                                 "message": None, "copy": "none", "free_bytes": None,
                                 "same_disk": None, "warnings": []}

    def refuse(code: str) -> dict[str, object]:
        error = CloudError(code)
        answer.update(code=code, message=str(error))
        return answer

    chosen = Path(path) if path else Path()
    if not path or not chosen.is_absolute() or "\0" in path:
        return refuse("cloud_folder_invalid")
    try:
        chosen = chosen.resolve(strict=True)
    except (OSError, RuntimeError):
        return refuse("cloud_folder_invalid")
    if not chosen.is_dir():
        return refuse("cloud_folder_invalid")
    root = copy_root(chosen)
    data = data_dir.expanduser().resolve()
    answer.update(path=str(chosen), root=str(root), free_bytes=_free(chosen))
    if _within(root, data) or _within(chosen, data) or _within(data, root):
        return refuse("cloud_folder_inside_store")
    held = None
    try:
        held = (root / MARKER_NAME).read_bytes() if (root / MARKER_NAME).is_file() else None
    except OSError:
        pass
    if held is not None:
        owner = marker_store(held)
        answer["copy"] = "this_store" if owner is not None and owner == store_id else "other"
    if not _writable(chosen):
        return refuse("cloud_folder_not_writable")
    same = _device(chosen) == _device(data)
    answer["same_disk"] = same
    warnings: list[str] = []
    if same:
        warnings.append("same_disk")
    if any(_within(chosen, drive.resolve())
           for drive in cloud_drives(Path.home() if home is None else home,
                                     os.environ if environ is None else environ)):
        warnings.append("cloud_drive")
    answer["warnings"] = warnings
    if answer["copy"] == "other":
        return refuse("cloud_folder_in_use")
    answer.update(ok=True)
    return answer


def _writable(folder: Path) -> bool:
    probe = folder / f".quotemem-check-{secrets.token_hex(8)}"
    try:
        descriptor = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError:
        return False
    os.close(descriptor)
    try:
        probe.unlink()
    except OSError:
        return False
    return True
