"""Explicit HeavenBase composition, isolated storage roots, and privacy gates.

This module owns the explicit-authority boundary. Upstream imports are lazy;
QuoteMem additionally rejects any process-default Context.
Every QuoteMem consumer imports HeavenBase through this module before using entities.
It contains no application Writer or business workflow.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self, cast

import heavenbase as hb
from heavenbase._initialization import configure_explicit_context
from sqlalchemy import event

from quotemem.core.platform_files import OWNER_LOCK_NAME as OWNER_LOCK_NAME
from quotemem.core.platform_files import (
    ensure_private_directory,
    local_uri,
    open_private_file,
    sqlite_uri,
    validate_private_path,
)
from quotemem.store.log_checkpoint import LogCheckpoint
from quotemem.store.store_witness import StoreWitness

configure_explicit_context()

import yaml  # noqa: E402
from heavenbase.context import BootstrapSpec, Context  # noqa: E402
from heavenbase.utils.config.manager import ConfigManager  # noqa: E402

PRIVACY_KEYS = (
    "heavenbase.llm.cache.enabled",
    "heavenbase.dashboard.assistant.session_log",
)

SECURE_DELETE = "PRAGMA secure_delete = ON"
"""Every connection of ``memory.db`` overwrites the content it deletes with zeros, in the free
space of a page and in a page it frees, so deleted words do not stay in the file's free space
(`zero_deleted`)."""

SQLITE_PROVIDER_PINS: dict[str, object] = {"vector_packed_type": "float64_blob"}
"""SQLite provider settings QuoteMem pins in every HeavenBase database configuration.

Vectors are stored as packed little-endian float64 BLOBs (bit-exact), whatever the
installed HeavenBase's own default is: the vendored wheel packs by default, while
``heavenbase==0.1.2.3`` keeps JSON text unless this is set. Both read the setting from
the provider section of a database configuration. HeavenBase accepts the switch for
an already registered workspace only at provider level (a workspace's backend
definitions are its construction contract), so QuoteMem never puts it in a backend
definition: it pins the provider in the workspace Context configuration, in the
bootstrap backend's database configuration, in the offline verifier's read-only
engine, and in the bench audit database's configuration.
"""


def pin_sqlite_provider(database_config: dict[str, Any]) -> dict[str, Any]:
    """Apply ``SQLITE_PROVIDER_PINS`` to one HeavenBase database configuration.

    Args:
        database_config: A mutable HeavenBase database configuration mapping
            (``heavenbase.db`` or a bootstrap backend's ``_override``).

    Returns:
        The same mapping, with its ``providers.sqlite`` entry pinned.
    """
    providers = cast(dict[str, Any], database_config.setdefault("providers", {}))
    cast(dict[str, Any], providers.setdefault("sqlite", {})).update(SQLITE_PROVIDER_PINS)
    return database_config


def zero_deleted(engine: Any) -> None:
    """Run ``SECURE_DELETE`` on each connection of ``engine`` before its first use.

    A workspace's registry keeps the connection settings it was created with, so a store
    created by an earlier release would not take a new HeavenBase pragma: the setting is made
    when the pool hands a connection out, once per connection.
    """
    def checkout(dbapi_connection: Any, record: Any, _proxy: Any) -> None:
        info = cast(dict[str, object], record.info)
        if SECURE_DELETE not in info:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute(SECURE_DELETE)
            finally:
                cursor.close()
            info[SECURE_DELETE] = True

    event.listen(engine, "checkout", checkout)


DECLARATIONS = frozenset({"sys_metaschema", "hb_gram_meta"})
"""The tables in which HeavenBase describes the workspace schema."""


def shipped_module_files(workspace: Path, paths: set[Path]) -> set[Path]:
    """Which files in captured modules still match the packaged source byte for byte."""
    from heavenbase.modules.artifacts import ModuleArtifactStore, SourceUnavailable
    from heavenbase.modules.discovery import discover_package_modules

    folder = workspace / "artifacts" / "modules"
    objects = folder / "objects" / "sha256"
    candidates = [path for path in paths if path.is_relative_to(objects)]
    if not candidates:
        return set()
    store = ModuleArtifactStore(folder)
    packages = {module.root.joinpath("meta.yaml").read_bytes(): module.root
                for module in discover_package_modules()}
    confirmed: set[Path] = set()
    for path in candidates:
        parts = path.relative_to(objects).parts
        if len(parts) < 4 or ".." in parts:
            continue
        try:
            root = store.get(parts[1]).root
            if root.joinpath(*parts[3:]).resolve() != path.resolve():
                continue
            source = packages.get((root / "meta.yaml").read_bytes())
            if source is not None and source.joinpath(*parts[3:]).read_bytes() == path.read_bytes():
                confirmed.add(path)
        except (OSError, ValueError, SourceUnavailable):
            continue
    return confirmed


def packaged_bootstrap() -> dict[str, Any]:
    """Return HeavenBase's packaged bootstrap with QuoteMem's SQLite provider pins applied.

    The runtime's bootstrap backend and the offline verifier's read-only engine
    both start from this one configuration, so their expected column types agree
    with the databases QuoteMem writes.
    """
    packaged = resources.files("heavenbase").joinpath("resources/configs/bootstrap.yaml")
    bootstrap = cast(dict[str, Any], yaml.safe_load(packaged.read_text()))
    pin_sqlite_provider(cast(dict[str, Any], bootstrap["backend"]["_override"]))
    return bootstrap


class StorageOwner(Protocol):
    """Supply process ownership without coupling storage to a service adapter.

    Entry holds the root and exclusive lock until exit. Database preparation is
    separate so bootstrap can first validate the persisted configuration. The
    runtime borrows this owner; its caller releases it after runtime shutdown.
    """

    @property
    def root(self) -> Path:
        """Return the canonical owned workspace path."""
        ...

    def __enter__(self) -> Self:
        """Acquire process ownership and return this same owner."""
        ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Release ownership after all borrowed runtime resources close."""
        ...

    def probe_storage(self) -> object:
        """Verify the owned filesystem and SQLite capabilities."""
        ...

    def prepare_databases(self) -> None:
        """Prepare and pin both database identities before HeavenBase opens."""
        ...

    def validate(self) -> None:
        """Reject changed ownership, paths, identities, or permissions."""
        ...


def verify_privacy(config: ConfigManager) -> None:
    """Reject any effective privacy flag other than the Boolean false.

    Args:
        config: The owning Context configuration in its effective scope.

    Raises:
        RuntimeError: If either persistent plaintext feature is enabled or
            has a non-Boolean configuration value.
    """
    for key in PRIVACY_KEYS:
        if config.get(key, default=None) is not False:
            raise RuntimeError(f"Unsafe HeavenBase configuration: {key} must be Boolean false")


def default_privacy(config: ConfigManager) -> None:
    """Turn the plaintext features and the extensions off in the defaults, in memory only."""
    defaults = config.default["heavenbase"]
    defaults["llm"]["cache"]["enabled"] = False
    defaults["dashboard"]["assistant"]["session_log"] = False
    defaults["extensions"]["default"] = []


def reader_privacy(config: ConfigManager) -> None:
    """Default and read back a configuration that only reads a store.

    Its registry lives in the process and holds no saved setting, so the defaults decide
    in every scope.
    """
    default_privacy(config)
    verify_privacy(config)


def force_privacy(config: ConfigManager, workspace_id: str) -> None:
    """Set and read back both actual scopes before any application workspace use."""
    for scope in (config.base_scope, f"{config.base_scope}.{workspace_id}"):
        for key in PRIVACY_KEYS:
            config.set(key, False, scope=scope)
        config.set("heavenbase.extensions.default", [], scope=scope)
        with config.scoped(scope):
            verify_privacy(config)


def _close_runtime_resources(
    close_context: Callable[[], None], keepers: list[sqlite3.Connection],
) -> None:
    def close_keeper(keeper: sqlite3.Connection) -> None:
        keeper.close()
        keepers.remove(keeper)

    with ExitStack() as stack:
        for keeper in reversed(keepers):
            stack.callback(close_keeper, keeper)
        close_context()


@dataclass
class _RuntimeCleanup:
    """Keep one partial or complete Context acquisition until disposal acknowledges."""

    context: Context
    keepers: list[sqlite3.Connection]
    context_closed: bool = False
    terminal_failure: bool = False
    log: LogCheckpoint | None = None
    witness: StoreWitness | None = None

    def close(self) -> None:
        if self.log is not None:
            self.log.close()
        if self.witness is not None:
            self.witness.close()

        def close_context() -> None:
            if self.terminal_failure:
                raise RuntimeError("HeavenBase Context disposal remains incomplete")
            if self.context_closed:
                return
            try:
                self.context.close()
            except BaseException:
                # The pinned Context terminalizes even when disposal raises.
                # Its later no-op close cannot acknowledge those lost resources.
                self.terminal_failure = self.context._closed  # pyright: ignore[reportPrivateUsage]
                raise
            self.context_closed = True

        _close_runtime_resources(close_context, self.keepers)


# HeavenBase runs each read on its own pooled connection (SQLite WAL readers
# never block each other or the sole Writer). The bench pool declares 64
# workers plus reserved and request threads, so the pool must admit that many
# readers at once: the provider default (5 + 10 overflow) would queue them on
# the pool with a 30 s timeout. Overflow connections close when returned; the
# resident set stays at pool_size.
MAIN_POOL: dict[str, object] = {
    "pool_class": "queue", "pool_size": 64, "max_overflow": 64, "pool_timeout": 30,
    # HeavenBase's SQLite default pings every checkout ("SELECT 1"); a local file
    # never drops a connection, and under the normal-load registration the ping
    # was 6.5 percent of the process's running samples.
    "pool_pre_ping": False,
}


@dataclass
class HBRuntime:
    """Own one Context, its workspace, and non-recycling SQLite keepers.

    Attributes:
        root: Explicit QuoteMem-owned directory containing both database files.
        context: Unique machine composition authority for this root.
        workspace: Registered HeavenBase workspace using only memory.db.
        owner: Optional borrowed process owner, held beyond runtime shutdown.
        log: The checkpoints that empty ``memory.db``'s write-ahead log after a forget.
        witness: Reads from ``memory.db`` itself whether it still is this owner's store.
    """

    root: Path
    context: Context
    workspace: hb.HeavenBase
    _keepers: list[sqlite3.Connection] = field(repr=False)
    owner: StorageOwner | None = field(default=None, repr=False)
    log: LogCheckpoint | None = field(default=None, repr=False)
    witness: StoreWitness | None = field(default=None, repr=False)
    _cleanup: _RuntimeCleanup = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._cleanup = _RuntimeCleanup(
            self.context, self._keepers, log=self.log, witness=self.witness)

    def close(self) -> None:
        """Attempt Context and every keeper; retain each failed resource for retry."""
        self._cleanup.close()

    def register_move(self) -> None:
        """Publish the checked local backend through this Context's registry."""
        from heavenbase.workspace.registry import WorkspaceSpec

        workspace: Any = self.workspace
        WorkspaceSpec.register(workspace.id, context=self.context,
                               construction=workspace._construction)
        assert self.log is not None
        self.log.flush_registry(self.root / "hb-system.db", required=True)

    def __enter__(self) -> HBRuntime:
        """Return the owned runtime for an explicit resource scope."""
        return self

    def __exit__(self, *_: object) -> None:
        """Release resources when the owning scope exits."""
        self.close()


def open_runtime(
    root: Path, workspace_id: str = "aml", *, owner: StorageOwner | None = None,
    retain_cleanup: Callable[[Callable[[], None]], None] | None = None,
    moving: bool = False,
) -> HBRuntime:
    """Open isolated SQLite storage with explicit bootstrap and privacy gates.

    Args:
        root: QuoteMem-owned directory; no sibling checkout or personal HB
            configuration is consulted.
        workspace_id: Stable workspace identity below this root.
        owner: Already entered owner with configuration-validated, prepared
            databases. The caller must retain it until this runtime closes.
        retain_cleanup: Optional bootstrap handoff of this same Context's close
            operation, before opening its backends. The caller retains it across
            failed initialization and must not release ownership until it succeeds.
        moving: Use the local database but defer registration until recovery succeeds.

    Returns:
        The runtime whose lifetime the caller must close.

    Raises:
        QuoteMemError: ``workspace_unsafe`` when the folder or a database cannot be private.
        RuntimeError: If privacy, SQLite mode, or database path checks fail.
        ValueError: If HeavenBase rejects the bootstrap or workspace identity.
    """
    if workspace_id.strip().lower() in {"llm-cache", "assistant-log"}:
        raise ValueError("QuoteMem forbids HeavenBase plaintext cache and assistant-log workspaces")
    if owner is None:
        root = root.resolve()
        root.parent.mkdir(parents=True, exist_ok=True)
        ensure_private_directory(root)
        for filename in ("hb-system.db", "memory.db"):
            path = root / filename
            if path.exists():
                validate_private_path(path)
            else:
                os.close(open_private_file(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    else:
        root = root.parent.resolve() / root.name
        if owner.root != root:
            raise ValueError("Storage owner does not match the runtime root")
        owner.validate()
    bootstrap = packaged_bootstrap()
    backend = cast(dict[str, Any], bootstrap["backend"])
    backend["database"] = local_uri(root / "hb-system.db")
    config = ConfigManager(root=str(root), setup=True)
    # Apply before binding the deferred Registry, so even initial defaults are safe.
    # QuoteMem never relies on HeavenBase's own defaults for these settings.
    default_privacy(config)
    pin_sqlite_provider(cast(dict[str, Any], config.default["heavenbase"]["db"]))
    context = Context(
        BootstrapSpec(str(root), workspace_id, backend, bootstrap["registry"]), config=config
    )
    keepers: list[sqlite3.Connection] = []
    cleanup = _RuntimeCleanup(context, keepers)
    try:
        if retain_cleanup is not None:
            retain_cleanup(cleanup.close)
        force_privacy(config, workspace_id)
        backends = {"main": {
            "type": "sqlite", "database": local_uri(root / "memory.db"),
            "pool": dict(MAIN_POOL),
        }}
        if moving:
            # The ordinary constructor insists on the registered path before it opens.
            workspace: Any = hb.HeavenBase._construct(  # pyright: ignore[reportPrivateUsage]
                workspace_id, context=context, backends=backends, register_workspace=False,
                extension_roots=(),
            )
        else:
            workspace = hb.HeavenBase(workspace_id, context=context, backends=backends)
        with config.scoped(f"{config.base_scope}.{workspace_id}"):
            verify_privacy(config)
        zero_deleted(workspace.backends.get("main").db.engine)
        for storage in (context.backend(), workspace.backends.get("main")):
            packed = storage.db.dialect_spec.vector_packed_type
            if packed != SQLITE_PROVIDER_PINS["vector_packed_type"]:
                raise RuntimeError("HeavenBase SQLite database does not pack vectors")
            if storage.db.execute("PRAGMA journal_mode", readonly=True).scalar() != "wal":
                raise RuntimeError("HeavenBase SQLite connection is not in WAL mode")
            if storage.db.execute("PRAGMA synchronous", readonly=True).scalar() != 1:
                raise RuntimeError("HeavenBase SQLite connection is not synchronous NORMAL")
        if workspace.backends.get("main").db.execute(
                "PRAGMA secure_delete", readonly=True).scalar() != 1:
            raise RuntimeError("HeavenBase SQLite connection does not zero deleted content")
        for filename in ("hb-system.db", "memory.db"):
            path = root / filename
            if not path.is_file():
                raise RuntimeError(f"HeavenBase did not use the explicit database path: {filename}")
            # Startup owns all keeper SQL; the service may hand its serialized
            # final disposal to the already-owned close executor.
            keeper = sqlite3.connect(sqlite_uri(path), uri=True, check_same_thread=False)
            keepers.append(keeper)
            mode = keeper.execute("PRAGMA journal_mode").fetchone()[0]
            keeper.execute("PRAGMA synchronous=NORMAL")
            synchronous = keeper.execute("PRAGMA synchronous").fetchone()[0]
            if mode != "wal" or synchronous != 1:
                raise RuntimeError(f"SQLite runtime gate failed for {filename}")
        log = cleanup.log = LogCheckpoint(root / "memory.db")
        # Persist the registry without waiting for a reader of an older snapshot.
        log.flush_registry(root / "hb-system.db")
        # The start empties a log that a crash left, with pages from before a forget.
        log.request()
        if owner is not None:
            owner.validate()
        witness = cleanup.witness = StoreWitness(root / "memory.db")
        runtime = HBRuntime(root, context, workspace, keepers, owner, log, witness)
        runtime._cleanup = cleanup  # pyright: ignore[reportPrivateUsage]
        return runtime
    except BaseException:
        cleanup.close()
        raise
