"""Stage and retire desktop programs without starting a service or reading its settings."""

from __future__ import annotations

import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path

from quotemem.core.platform_files import (
    WorkspaceUnsafe,
    ensure_private_directory,
    lock_exclusive,
    open_private_file,
)

from .bundle import BundleError, detach, unpack, windows_inventory
from .download import NetworkError, fetch
from .retire import retire_windows


def _sealed(app: Path) -> None:
    try:
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
        )
    except subprocess.CalledProcessError:
        raise PermissionError from None


def _discard_incomplete(work: Path, windows: bool) -> None:
    stage = work / "next"
    if stage.is_symlink() or stage.is_junction() or stage.is_mount():
        raise PermissionError
    if stage.exists():
        if not windows:
            detach(stage)
        shutil.rmtree(stage)


def _prepare(work: Path, local: Path, package: Path, version: str, windows: bool) -> None:
    stage = work / "next"
    _discard_incomplete(work, windows)
    cache = local / "cache"
    ensure_private_directory(cache)
    platform = "windows-x64" if windows else "macos-arm64"
    archive = fetch(package, cache, platform, version)
    # On Windows 0700 creates a protected DACL instead of inheriting the installation rights.
    stage.mkdir(mode=0o777 if windows else 0o700)
    seal = unpack(archive, stage, platform, version)
    archive.unlink()
    if seal:
        print(seal)


def main(args: list[str]) -> int:
    """Report only a fixed error category or the digest of the checked inventory."""
    try:
        action, directory, private, *params = args
        windows = sys.platform == "win32"
        if sys.platform not in ("darwin", "win32"):
            return 2
        work, local = Path(directory), Path(private)
        ensure_private_directory(local)
        lock = open_private_file(local / "stage.lock", os.O_RDWR | os.O_CREAT)
        with os.fdopen(lock, "r+b") as f:
            # An interrupted Node worker may still have a child completing a download.
            lock_exclusive(f.fileno())
            if action == "discard":
                _discard_incomplete(work, windows)
                return 0
            stage = work / "next"
            if action == "prepare":
                package, version = params
                _prepare(work, local, Path(package), version, windows)
            elif action == "verify":
                if windows:
                    print(windows_inventory(stage / "QuoteMem"))
                else:
                    settings, = params
                    _sealed(stage / "QuoteMem.app")
                    _sealed(Path(settings))
            elif action == "retire" and windows:
                live, data, side = params
                if side not in ("old", "new"):
                    return 1
                retire_windows(stage / "QuoteMem", Path(live), local.parent, Path(data),
                               committed=side == "old")
            else:
                return 1
    except NetworkError:
        return 4
    except (BlockingIOError, subprocess.TimeoutExpired):
        return 5
    except (WorkspaceUnsafe, PermissionError):
        return 2
    except OSError as error:
        if (error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
                or getattr(error, "winerror", 0) == 112):
            return 3
        if error.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            return 2
        return 1
    except (BundleError, ValueError, subprocess.SubprocessError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
