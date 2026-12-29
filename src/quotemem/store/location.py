"""The service's last accepted opening, independent of copies of the data folder."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Annotated, Final, cast
from urllib.parse import unquote_to_bytes

from pydantic import Field, ValidationError

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import (
    ensure_private_directory,
    exclusive_owner,
    local_path,
    local_uri,
    open_regular_file,
    replace_private,
    storage_path,
)
from quotemem.core.storage_faults import damaged
from quotemem.store.metadata import StrictModel

MARK: Final = "service-place"
_UNKNOWN: Final = "The previous location of this store could not be verified."
_COPY: Final = "The original folder still holds this store. Start there to keep using it."
type _Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _Mark(StrictModel):
    owner: _Digest
    generation: Annotated[int, Field(ge=0)]
    writer_epoch: Annotated[int, Field(ge=0)]
    restore: _Digest | None = None


class _Pending(StrictModel):
    before: _Mark | None = None
    moved: bool
    foreign: bool
    older: bool


class _Receipt(StrictModel):
    mark: _Mark
    folder: str
    queue: _Digest
    pending: _Pending | None = None


def mark_restore(workspace: Path) -> None:
    """An explicit cloud restore has its own lifetime, including a test restore."""
    mark = _Mark(owner=os.urandom(32).hex(), generation=0, writer_epoch=0,
                 restore=os.urandom(32).hex())
    replace_private(workspace / MARK, mark.model_dump_json().encode())


def original_folder(route: str) -> PurePath:
    """Decode either canonical local database URI without consulting that computer."""
    raw = os.fsdecode(unquote_to_bytes(route.removeprefix("file://")))
    path: PurePath = PureWindowsPath(raw[1:]) if raw[2:4] == ":/" else PurePosixPath(raw)
    if (not path.is_absolute() or raw.startswith("//") or ".." in path.parts
            or "\x00" in raw or path.parts[-2:] != ("workspace", "memory.db")
            or path.as_uri() != route):
        raise QuoteMemError("workspace_moved", _UNKNOWN)
    return path.parent


def _read(path: Path, size: int = 65536) -> bytes | None:
    try:
        with os.fdopen(open_regular_file(path, os.O_RDONLY), "rb") as stream:
            return stream.read(size + 1)
    except FileNotFoundError:
        return None


def _read_mark(root: Path) -> _Mark | None:
    raw = _read(root / MARK, 2048)
    return None if raw is None else _Mark.model_validate_json(raw)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _first_queue(account: Path, folder: str) -> str:
    """Reusing a vacated folder does not give a new store the moved store's jobs."""
    places = account.parent
    claims = places / "queues"
    owner = json.dumps(account.name).encode()
    reserved: set[str] = set()
    try:
        for item in places.iterdir():
            if len(item.name) != 64 or item.is_symlink() or item.is_junction():
                continue
            raw = _read(item / "route")
            if raw is not None:
                reserved.add(_Receipt.model_validate_json(raw).queue)
        # A plugin can already hold messages for a store that never opened here.
        while folder in reserved or _read(claims / folder, len(owner)) not in (None, owner):
            folder = _digest(folder)
    except (OSError, ValidationError):
        return os.urandom(32).hex()
    return folder


@dataclass
class StoreLocation:
    """A single service opening under both the workspace and account locks."""

    root: Path
    db_uuid: str
    mark: _Mark | None
    record: Path
    saved: _Receipt | None
    previous: PurePath | None = None
    full_check: bool = False
    moved: bool = False
    foreign: bool = False
    older: bool = False

    @classmethod
    @contextmanager
    def claim(cls, root: Path, db_uuid: str) -> Iterator[StoreLocation]:
        """Serialize copies even when neither stands at the previous path."""
        places = storage_path(Path.home() / ".local" / "state" / "quotemem")
        places.parent.mkdir(parents=True, exist_ok=True)
        ensure_private_directory(places)
        here = storage_path(places / _digest(db_uuid))
        with ExitStack() as stack:
            try:
                stack.enter_context(exclusive_owner(here))
            except QuoteMemError as error:
                if error.code == "workspace_locked":
                    raise QuoteMemError("workspace_moved", _COPY) from None
                raise
            try:
                mark = _read_mark(root)
                record = here / (mark.restore if mark and mark.restore else "route")
                raw = _read(record)
                saved = None if raw is None else _Receipt.model_validate_json(raw)
            except (ValidationError, OSError):
                raise QuoteMemError("workspace_moved", _UNKNOWN) from None
            if mark or saved:
                for name in ("memory.db", "hb-system.db"):
                    try:
                        if (root / name).lstat().st_size >= 100:
                            continue
                    except FileNotFoundError:
                        pass
                    raise damaged(root / name, "it is missing or cut short",
                                  "rebuild" if name == "hb-system.db" else None)
            yield cls(root, db_uuid, mark, record, saved)

    def verify(self, route: str) -> None:
        """Check both known locations before opening any writable database."""
        old = original_folder(route)
        here = local_path(self.root)
        if route != local_uri(self.root / "memory.db"):
            self.previous = old
        self._require_move()
        saved, mark = self.saved, self.mark
        self.moved = self.full_check = self.previous is not None
        if saved is None:
            self.foreign = (not isinstance(here, type(old))
                            or (mark is not None and mark.generation > 0))
            self.full_check |= mark is not None
        elif saved.pending and mark in (saved.pending.before, saved.mark):
            self.moved |= saved.pending.moved
            self.foreign = saved.pending.foreign
            self.older = saved.pending.older
            self.full_check = True
        else:
            self.foreign = mark is not None and mark.owner != saved.mark.owner
            self.older = mark is None or mark.generation < saved.mark.generation
            self.full_check |= mark != saved.mark or saved.folder != str(here.parent)

    def _require_move(self) -> None:
        if self.saved is not None:
            folder = Path(self.saved.folder)
            if not folder.is_absolute() or ".." in folder.parts or "\x00" in self.saved.folder:
                raise QuoteMemError("workspace_moved", _UNKNOWN)
            if self.saved.folder != str(local_path(self.root).parent):
                self._check_original(folder / "workspace")
        if self.previous is not None and isinstance(local_path(self.root), type(self.previous)):
            self._check_original(Path(self.previous))

    def _check_original(self, old: Path) -> None:
        """Inspect the old identity without opening its databases or changing its rights."""
        path = storage_path(old)
        try:
            before = path.lstat()
            if not stat.S_ISDIR(before.st_mode) or path.is_junction():
                raise QuoteMemError("workspace_moved", _UNKNOWN)
            if before.st_ino and os.path.samestat(before, self.root.stat()):
                return
            raw = _read(path / "workspace.json")
            if raw is None:
                (path / "memory.db").lstat()
                raise QuoteMemError("workspace_moved", _UNKNOWN)
            identity: object = json.loads(raw)
            if not isinstance(identity, dict):
                raise QuoteMemError("workspace_moved", _UNKNOWN)
            previous = cast(dict[str, object], identity).get("db_uuid")
            if not isinstance(previous, str):
                raise QuoteMemError("workspace_moved", _UNKNOWN)
            if previous == self.db_uuid:
                other = _read_mark(path)
                if self.mark is None or other is None or other.restore == self.mark.restore:
                    raise QuoteMemError("workspace_moved", _COPY)
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValidationError):
            raise QuoteMemError("workspace_moved", _UNKNOWN) from None

    def check_epoch(self, epoch: int) -> None:
        """A database alone can also have been replaced with an older copy."""
        if self.mark and epoch < self.mark.writer_epoch:
            self.older = self.full_check = True
            # Advancing the lease can consume the only evidence of a database rollback.
            if self.saved is not None:
                self._stage(self.saved)

    def _stage(self, receipt: _Receipt) -> None:
        opening = _Pending(before=self.mark, moved=self.moved, foreign=self.foreign,
                           older=self.older)
        pending = receipt.model_copy(update={"pending": opening})
        replace_private(self.record, pending.model_dump_json().encode())

    def commit(
        self, register: Callable[[], None], epoch: int, on_move: Callable[[bool, bool], None],
    ) -> None:
        """Keep the opening pending until the route, mark and notice are published."""
        self._require_move()
        here = str(local_path(self.root).parent)
        saved = self.saved
        # A restored database can repeat a Writer epoch. Each opening advances both marks.
        generation = max(saved.mark.generation if saved else 0,
                         self.mark.generation if self.mark else 0) + 1
        mark = _Mark(owner=saved.mark.owner if saved else os.urandom(32).hex(),
                     generation=generation, writer_epoch=epoch,
                     restore=self.mark.restore if self.mark else None)
        if saved:
            queue = saved.queue
        elif mark.restore or self.foreign:
            queue = os.urandom(32).hex()
        else:
            queue = _first_queue(self.record.parent, _digest(here))
        receipt = _Receipt(mark=mark, folder=here, queue=queue)
        self._stage(receipt)
        if self.previous is not None:
            register()
        replace_private(self.root / MARK, receipt.mark.model_dump_json().encode())
        if self.moved or self.foreign or self.older:
            on_move(self.foreign, self.older)
        replace_private(self.record, receipt.model_dump_json().encode())
