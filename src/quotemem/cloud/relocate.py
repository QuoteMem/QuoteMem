"""Move a restored store to its new path.

A store is bound to the absolute path of its ``memory.db``: HeavenBase's workspace registry
(``hb-system.db``, table ``sys_registry_state``, row ``system-workspaces``) records the
database route, and the store refuses to open at any other path. A restore into another
folder rewrites exactly that route: the row is decoded and verified with HeavenBase's own
registry codec, the one workspace's ``sqlite`` route that ends in
``/workspace/memory.db`` is replaced, and the row is written back with the next revision
and its digest, in one transaction. Nothing else in either database changes; HeavenBase
republishes its own mirror of the route when the store opens.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Any, Final, cast

from heavenbase.utils.registry.codec import _RegistryCodec  # pyright: ignore[reportPrivateUsage]

from quotemem.cloud.formats import CloudError
from quotemem.core.platform_files import local_uri, sqlite_uri

REGISTRY_ID: Final = "system-workspaces"
MAX_REGISTRY_BYTES: Final = 4_194_304


def _codec() -> Any:
    return _RegistryCodec[Any, Any](
        REGISTRY_ID, encode_key=None, decode_key=None, encode_value=None, decode_value=None,
        hash_fn="sha256", max_bytes=MAX_REGISTRY_BYTES)


def registry_route(workspace: Path) -> str:
    """The database route the registry of ``workspace`` records."""
    uri = sqlite_uri(workspace / "hb-system.db", "mode=ro&immutable=1")
    connection = sqlite3.connect(uri, uri=True)
    try:
        _, state, _ = _read(connection)
    finally:
        connection.close()
    (item,) = cast(dict[str, Any], state.items).values()
    return cast(str, item["construction"]["config"]["main"]["database"])


def _read(connection: sqlite3.Connection) -> tuple[dict[str, Any], Any, Any]:
    cursor = connection.execute(
        "SELECT * FROM sys_registry_state WHERE object_id = ?", (REGISTRY_ID,))
    found = cursor.fetchone()
    if found is None:
        raise CloudError("cloud_copy_damaged", "The restored store has no workspace registry")
    row = dict(zip([column[0] for column in cursor.description], found, strict=True))
    codec = _codec()
    payload = row["payload"]
    raw = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    try:
        codec.verify(row["revision"], raw, row["digest"])
        state = codec.decode(raw)
    except Exception as error:  # noqa: BLE001 - any codec failure is a damaged registry
        raise CloudError("cloud_copy_damaged",
                         "The restored store's workspace registry does not verify") from error
    return row, state, codec


def relocate(workspace: Path, workspace_id: object) -> bool:
    """Point the registry of the restored store in ``workspace`` at its own ``memory.db``.

    Returns:
        False when the registry already names this path (nothing is written), else True.

    Raises:
        CloudError: ``cloud_copy_damaged`` when the registry does not hold exactly one
            workspace, the copy's, with a ``sqlite`` route to a ``workspace/memory.db``,
            or when a log file is left beside the database.
    """
    database = workspace / "hb-system.db"
    target = local_uri(workspace / "memory.db")
    connection = sqlite3.connect(sqlite_uri(database), uri=True, isolation_level=None)
    try:
        row, state, codec = _read(connection)
        items = cast(dict[str, Any], state.items)
        if list(items) != [workspace_id]:
            raise CloudError("cloud_copy_damaged",
                             "The restored store's registry names another workspace")
        item = cast(dict[str, Any], items[cast(str, workspace_id)])
        main = cast(dict[str, Any], item["construction"]["config"]["main"])
        route = main.get("database")
        if main.get("type") != "sqlite" or not isinstance(route, str) \
                or not route.endswith("/workspace/memory.db"):
            raise CloudError("cloud_copy_damaged",
                             "The restored store's registry route is not a local database")
        if route == target:
            return False
        main["database"] = target
        encoded = codec.encode(state.items, state.aliases, state.alias_names, state.groups,
                               state.group_names)
        revision = cast(int, row["revision"]) + 1
        stored: object = encoded.decode("utf-8") if isinstance(row["payload"], str) else encoded
        connection.execute("BEGIN IMMEDIATE")
        try:
            changed = connection.execute(
                "UPDATE sys_registry_state SET payload = ?, digest = ?, revision = ? "
                "WHERE object_id = ? AND revision = ?",
                (stored, codec.digest(revision, encoded), revision, REGISTRY_ID,
                 row["revision"])).rowcount
            if changed != 1:
                raise CloudError("cloud_copy_damaged", "The registry changed while it moved")
            connection.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                connection.execute("ROLLBACK")
            raise
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    finally:
        connection.close()
    for suffix in ("-wal", "-shm"):
        log = database.with_name(database.name + suffix)
        if log.exists() and log.stat().st_size:
            raise CloudError("cloud_copy_damaged", "A log file was left beside the registry")
        with contextlib.suppress(FileNotFoundError):
            log.unlink()
    return True
