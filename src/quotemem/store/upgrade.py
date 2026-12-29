"""Upgrade a committed snapshot under the startup owner and the real location claim."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from quotemem.core.errors import OtherRelease, QuoteMemError
from quotemem.core.identity import canonical_json, control_id
from quotemem.core.platform_files import (
    OWNER_LOCK_NAME,
    exclusive_owner,
    open_private_file,
    open_regular_file,
    read_private,
    retry_store_file,
    sqlite_uri,
    storage_path,
    sync_descriptor,
    sync_directory,
    validate_private_path,
)
from quotemem.core.storage_faults import damage_in, damaged
from quotemem.providers.config import AGENT_JOB_ID
from quotemem.store.entities import physical_schema_description
from quotemem.store.forms import (
    FORMS,
    NEWEST,
    STORE_BINDING,
    check_space,
    identify,
    report,
    require_form,
    snapshot,
    stored_object,
)
from quotemem.store.judge_upgrade import upgrade_judge
from quotemem.store.location import StoreLocation
from quotemem.store.offline import probe_workspace_layout
from quotemem.store.opening import RowProgress
from quotemem.store.records_scrub import (
    COMPACT_SUFFIX,
    COMPACTED_NAME,
    checkpoint_before_replace,
    remove_compaction_leftovers,
)

if TYPE_CHECKING:
    from quotemem.core.bootstrap import WorkspaceConfiguration


def _change_control(
    db: sqlite3.Connection, key: str,
    transform: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    """Retain the exact control identity, provenance, version and HB encoding."""
    records = db.execute(
        'SELECT object_id, value, updated_by_run_id, control_refs FROM agent_memory_control '
        'WHERE "key" = ? LIMIT 2', (key,),
    ).fetchall()
    if not records and key != STORE_BINDING:
        # A first opening can stop before the job is bound.
        return
    if len(records) != 1:
        raise OtherRelease()
    identity, raw, run, refs = records[0]
    if identity != control_id(key) or run is not None or json.loads(refs) not in ([], "[]"):
        raise QuoteMemError("binding_mismatch", "A stored binding has another owner")
    changed = canonical_json(transform(stored_object(raw)))
    if isinstance(json.loads(raw), str):
        changed = json.dumps(changed)
    if db.execute("UPDATE agent_memory_control SET value = ? WHERE object_id = ? AND value = ?",
                  (changed, identity, raw)).rowcount != 1:
        raise QuoteMemError("binding_mismatch", "A stored binding changed during the upgrade")


def expand_revision(db: sqlite3.Connection, dimension: int) -> None:
    """Widen the registered revision reason and advance only the job's judge."""
    declaration = physical_schema_description(dimension)["revision"]
    rows = db.execute(
        "SELECT object_id, meta FROM sys_metaschema WHERE kind='entity' AND subject_id=?",
        (declaration["identifier"],),
    ).fetchall()
    if len(rows) != 1:
        raise OtherRelease()
    identity, raw = rows[0]
    meta = stored_object(raw)
    if not isinstance(meta.get("fields"), dict):
        raise OtherRelease()
    column: Any = meta["fields"].get("reason_code")
    # HB stores each field twice, alone and inside its owning entity.
    fields = db.execute(
        "SELECT object_id, meta FROM sys_metaschema WHERE kind='field' AND subject_id=? "
        "AND field='reason_code'", (declaration["identifier"],),
    ).fetchall()
    if len(fields) != 1:
        raise OtherRelease()
    field_id, field_raw = fields[0]
    field = stored_object(field_raw)
    dtype = declaration["fields"]["reason_code"]["dtype"]
    before = {**dtype, "values": [v for v in dtype["values"] if v != "person"]}
    if field != column or field.get("dtype") != before or db.execute(
        "SELECT 1 FROM agent_memory_revision WHERE reason_code NOT IN "
        "(SELECT value FROM json_each(?)) LIMIT 1", (json.dumps(before["values"]),),
    ).fetchone():
        raise OtherRelease()
    field["dtype"] = dtype
    meta["fields"]["reason_code"] = field
    db.executemany("UPDATE sys_metaschema SET meta = ? WHERE object_id = ?",
                   [(canonical_json(meta), identity), (canonical_json(field), field_id)])
    old, new = FORMS[:2]
    _change_control(db, f"job:{AGENT_JOB_ID}", lambda value: upgrade_judge(
        value, source=old.judge, target=new.judge))
    _change_control(db, STORE_BINDING, lambda value: {
        **value, "schema_fingerprint": new.fingerprint(dimension),
    })


def number_binding(db: sqlite3.Connection, dimension: int) -> None:
    """Persist the first numbered form in the workspace binding."""
    _change_control(db, STORE_BINDING, lambda value: {**value, "store_form": FORMS[2].number})


def _advance(db: sqlite3.Connection, dimension: int, number: int) -> None:
    for form in FORMS[number - 1:-1]:
        step = form.step
        if step is None or identify(db) != (step.source, "older"):
            raise OtherRelease()
        step.apply(db, dimension)
        if identify(db)[0] != step.target:
            raise OtherRelease()
    if identify(db) != (NEWEST, "current"):
        raise OtherRelease()


def _flush(path: Path) -> None:
    descriptor = open_private_file(path, os.O_RDWR)
    try:
        sync_descriptor(descriptor)
    finally:
        os.close(descriptor)


_RECEIPT: Final = COMPACTED_NAME + ".pending"
_SAVED: Final = "memory.db" + COMPACT_SUFFIX


def _publish(source: Path, database: Path, checked: os.stat_result) -> None:
    """A delayed rename may only publish the file that passed verification."""
    def replace() -> None:
        info = source.lstat()
        if (not os.path.samestat(checked, info) or info.st_nlink != 1
                or (checked.st_size, checked.st_mtime_ns) != (info.st_size, info.st_mtime_ns)):
            raise QuoteMemError("binding_mismatch", "The checked store file changed")
        os.replace(source, database)

    retry_store_file(replace)


def _digest(path: Path, rows: RowProgress | None = None) -> bytes:
    """Cover the whole closed image, including pages outside the SQLite checks."""
    digest = hashlib.sha256()
    with os.fdopen(open_regular_file(path, os.O_RDONLY), "rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if rows is not None:
                rows(1)
    return b"quotemem-upgrade-v1 " + digest.hexdigest().encode("ascii")


def _seal(previous: Path, rows: RowProgress | None) -> None:
    """Publish the digest before the rename, using a name old starts already discard."""
    proof = _digest(previous, rows)
    path = previous.parent / _RECEIPT
    with os.fdopen(open_private_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb") as out:
        out.write(proof)
        out.flush()
        sync_descriptor(out.fileno())


def _identity(db: sqlite3.Connection) -> dict[str, Any]:
    """The immutable binding is identical across the upgrade except for the form pins."""
    raw, = db.execute(
        'SELECT value FROM agent_memory_control NOT INDEXED WHERE "key" = ?',
        (STORE_BINDING,),
    ).fetchone()
    value = stored_object(raw)
    return {key: field for key, field in value.items()
            if key not in ("store_form", "schema_fingerprint")}


def pending_upgrade(root: Path, rows: RowProgress | None = None) -> Upgrade | None:
    """Recognize only the intact snapshot paired with this published workspace.

    Also used without the lock by format. Never create companions or change permissions.
    """
    previous = root / _SAVED
    database = root / "memory.db"
    try:
        with os.fdopen(open_regular_file(root / _RECEIPT, os.O_RDONLY), "rb") as stream:
            proof = stream.read(128)
        if not proof.startswith(b"quotemem-upgrade-v1 "):
            return None
        if any(os.path.lexists(root / (_SAVED + suffix))
               for suffix in ("-wal", "-shm", "-journal")):
            return None
        if _digest(previous, rows) != proof:
            return None
        for path in (database, root / "memory.db-wal"):
            if os.path.lexists(path):
                os.close(open_regular_file(path, os.O_RDONLY))
        with snapshot(database) as current:
            if identify(current)[1] != "current":
                return None
            identity = _identity(current)
        with snapshot(previous) as saved:
            if identify(saved)[1] != "older" or _identity(saved) != identity:
                return None
        with os.fdopen(open_regular_file(root / "workspace.json", os.O_RDONLY), "rb") as stream:
            workspace = stored_object(stream.read(1024 * 1024).decode("utf-8"))
        if not identity.get("db_uuid") or workspace.get("db_uuid") != identity["db_uuid"]:
            return None
        return Upgrade(database, previous)
    except FileNotFoundError:
        return None


def prepare_opening(
    root: Path, *, service: bool = False, rows: RowProgress | None = None,
) -> Upgrade | None:
    """Keep a pending opening for the service. No offline writer may supersede it."""
    change = pending_upgrade(root, rows)
    if change is not None and not service:
        raise QuoteMemError(
            "operation_conflict", "Start QuoteMem to finish the upgrade or run quotemem format "
            "--undo to restore the earlier store.")
    remove_compaction_leftovers(root, keep=(_SAVED, _RECEIPT) if change else ())
    return change


def undo(data_dir: Path) -> dict[str, int | str]:
    """Restore a pending opening under both locks. A repeated request only reports the form."""
    from quotemem.core.bootstrap import WorkspaceConfiguration

    folder = storage_path(data_dir.expanduser().absolute())
    root = folder / "workspace"
    if not any(os.path.lexists(root / name) for name in (OWNER_LOCK_NAME, "memory.db")):
        return report(folder)
    validate_private_path(folder, directory=True)
    with exclusive_owner(root):
        change = pending_upgrade(root)
        if change is not None:
            raw = read_private(root / "workspace.json")
            stored = WorkspaceConfiguration.model_validate_json(raw)
            with StoreLocation.claim(root, stored.db_uuid) as location:
                probe_workspace_layout(
                    root, workspace_id=stored.workspace_id, db_uuid=stored.db_uuid,
                    tenant_id=stored.tenant_id, dimension=stored.providers.embedding_dimensions,
                    validate_owner=lambda: validate_private_path(root, directory=True),
                    check_location=location.verify,
                )
                change.rollback()
        return report(folder)


@dataclass
class Upgrade:
    """The owner can restore the snapshot until acceptance, even across a restart."""

    database: Path
    previous: Path
    pending: bool = True

    def accept(self) -> None:
        """Retire the snapshot before admission of any new work."""
        if self.pending:
            retry_store_file(self.previous.unlink)
            self._retire()

    def _retire(self) -> None:
        self.pending = False
        root = self.database.parent
        sync_directory(root)
        retry_store_file(lambda: (root / _RECEIPT).unlink(missing_ok=True))
        sync_directory(root)

    def rollback(self, release: Callable[[], None] | None = None) -> None:
        """Restore the closed snapshot after failed startup, still under the same lock."""
        if not self.pending:
            return
        if release is not None:
            release()
        checkpoint_before_replace(self.database)
        validate_private_path(self.previous)
        checked = self.previous.lstat()
        if pending_upgrade(self.database.parent) is None:
            raise QuoteMemError("binding_mismatch", "The saved store no longer matches")
        sync_directory(self.database.parent)
        _publish(self.previous, self.database, checked)
        self._retire()


def _copy(
    source: sqlite3.Connection, previous: Path, candidate: Path, rows: RowProgress | None,
    progress: Callable[[str], None],
) -> None:
    # Both names are removed by every supported release before it processes a forget.
    for path in (previous, candidate):
        os.close(open_private_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL))

    def copied(status: int, remaining: int, total: int) -> None:
        if status not in (sqlite3.SQLITE_OK, sqlite3.SQLITE_DONE):
            raise QuoteMemError("workspace_locked", "The snapshot is busy")
        if rows:
            rows(1)

    def advanced() -> int:
        if rows:
            rows(1)
        return 0

    with closing(sqlite3.connect(sqlite_uri(previous), uri=True)) as saved:
        source.backup(saved, pages=256, progress=copied)
        saved.set_progress_handler(advanced, 100_000)
        progress("upgrade_check")
        if (found := damage_in(saved)) is not None:
            raise damaged(previous.parent / "memory.db", found, "compact")
        if saved.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger'").fetchone():
            raise OtherRelease()
        progress("upgrade_rewrite")
        # Leave no freed pages or deleted cells from an earlier Writer in the new store.
        saved.execute("PRAGMA secure_delete = ON")
        saved.execute("VACUUM INTO ?", (str(candidate),))
    _flush(previous)


def upgrade(
    root: Path, stored: WorkspaceConfiguration, location: StoreLocation,
    validate: Callable[[], None], progress: Callable[[str], None], rows: RowProgress | None,
) -> Upgrade | None:
    """Check and replace only memory.db, before the owner pins either database."""
    database = root / "memory.db"
    if not database.exists() or not database.stat().st_size:
        return None
    validate()
    for name in ("memory.db", "hb-system.db"):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = root / (name + suffix)
            if os.path.lexists(path):
                validate_private_path(path)
    previous = root / _SAVED
    candidate = root / ("hb-system.db" + COMPACT_SUFFIX)
    dimension = stored.providers.embedding_dimensions
    replacing = False
    try:
        with snapshot(database) as source:
            require_form(source, starting=True)
            number, state = identify(source)
            if state != "older":
                return None
            check_space(root, source)
            progress("upgrade_copy")
            _copy(source, previous, candidate, rows, progress)
        progress("upgrade_form")
        with closing(sqlite3.connect(sqlite_uri(candidate), uri=True)) as db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("PRAGMA journal_mode = OFF")
            with db:
                _advance(db, dimension, number)
            db.execute("PRAGMA journal_mode = WAL")
        _flush(candidate)
        checked = candidate.lstat()
        progress("upgrade_verify")
        probe_workspace_layout(
            root, workspace_id=stored.workspace_id, db_uuid=stored.db_uuid,
            tenant_id=stored.tenant_id, dimension=dimension, validate_owner=validate,
            check_location=location.verify, candidate=candidate, progress=rows,
        )
        _seal(previous, rows)
        progress("upgrade_replace")
        validate()
        checkpoint_before_replace(database)
        sync_directory(root)
        validate_private_path(candidate)
        replacing = True
        _publish(candidate, database, checked)
    except BaseException:
        # An interruption can arrive after the system has already completed the rename.
        if not replacing or os.path.lexists(candidate):
            remove_compaction_leftovers(root)
        raise
    change = Upgrade(database, previous)
    try:
        sync_directory(root)
    except BaseException:
        change.rollback()
        raise
    return change
