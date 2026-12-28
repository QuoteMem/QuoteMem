"""Retire a Windows release only after its replacement serves or rollback is complete."""

from __future__ import annotations

import stat
import tempfile
from pathlib import Path

from .bundle import BundleError, bytecode, read_inventory, redirected


def _directory(path: Path, *, create: bool = False) -> None:
    if create:
        try:
            path.mkdir()
        except FileExistsError:
            pass
    info = path.lstat()
    if redirected(info) or not stat.S_ISDIR(info.st_mode) or path.is_mount():
        raise FileExistsError("unsafe destination")


def _move(source: Path, root: Path, relative: Path) -> None:
    """Windows rename is same-volume and fails if another writer wins the name."""
    parent = root
    for component in relative.parts[:-1]:
        parent /= component
        _directory(parent, create=True)
    target = parent / relative.name
    try:
        target.lstat()
    except FileNotFoundError:
        source.rename(target)
        return
    raise FileExistsError("occupied destination")


def _keep(source: Path, relative: Path, kept: Path | None) -> None:
    if kept is None:
        raise PermissionError("no safe location for extra files")
    _directory(kept, create=True)
    try:
        _move(source, kept, relative)
    except FileExistsError:
        # An earlier update may already have saved a different file under this name.
        unique = Path(tempfile.mkdtemp(dir=kept, prefix="Copy-"))
        _move(source, unique, relative)


def _names(root: Path) -> set[str] | None:
    try:
        return set(read_inventory(root)[1])
    except (OSError, BundleError, ValueError, RecursionError):
        return None


def retire_windows(
    retired: Path, live: Path, home: Path, data: Path, *, committed: bool,
) -> None:
    """Move personal entries first. Keep the inventory across interruptions and failed moves."""
    _directory(retired)
    _directory(live)
    destination = live.with_name("QuoteMem kept files")
    kept = None if any(destination.is_relative_to(path) or path.is_relative_to(destination)
                       for path in (live, home, data)) else destination
    inventory = retired / "files.json"
    original = _names(retired)
    if not original:
        # No reliable list of owned names remains. Save the unclassified tree as a unit.
        if any(retired.iterdir()):
            _keep(retired, Path(live.name), kept)
        else:
            retired.rmdir()
        return

    # Reserve even missing release files, for example one removed by a scanner after launch.
    names = _names(live) if committed else None
    reserved = {name.casefold() for name in names or ()}
    reserved.add("files.json")
    folders = {parent.as_posix() for name in reserved for parent in Path(name).parents}

    def preserve(path: Path, relative: Path) -> None:
        name = relative.as_posix().casefold()
        if (names and name not in reserved and name not in folders
                and not any(p.as_posix() in reserved for p in Path(name).parents)):
            try:
                _move(path, live, relative)
                return
            except OSError:
                pass
        _keep(path, relative, kept)

    def visit(folder: Path, *, removing: bool) -> None:
        _directory(folder)
        for path in list(folder.iterdir()):
            if path == inventory:
                continue
            relative = path.relative_to(retired)
            entry = path.lstat()
            if not redirected(entry):
                if stat.S_ISDIR(entry.st_mode):
                    visit(path, removing=removing)
                    if removing:
                        path.rmdir()
                    continue
                if stat.S_ISREG(entry.st_mode) and (
                    relative.as_posix() in original or bytecode(relative)
                ):
                    if removing:
                        path.unlink()
                    continue
            if removing:
                # A late writer added a file since the preservation pass.
                raise BlockingIOError("retired directory changed")
            preserve(path, relative)

    visit(retired, removing=False)
    visit(retired, removing=True)
    inventory.unlink()
    retired.rmdir()
