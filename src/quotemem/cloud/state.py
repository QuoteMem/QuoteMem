"""The cloud copy's private files in ``<data-dir>/cloud/``.

- ``keys.json`` (mode 600): the store id, this data folder's device key and its
  certificates, the recovery key's public half and id and the recovery signing key's
  public half, the epoch keys of the epochs in the folder, and a takeover pending after a
  restore.
- ``settings.json``: the user's choices (folder, frequency, paused), and whether the folder
  was a mount point when it was chosen.
- ``state.json``: the service's progress: the head it wrote last, the highest counter and
  epoch it knows, the copy, the privacy marks and compaction time read at the copy's
  snapshot, pending purges and rotations, the attention, the receipts.
- ``staging/``: the snapshot of the current run; removed when the run ends and at start.

None of them is ever part of a copy. Every file is written whole: a private temporary
file, flushed, renamed into place and the folder flushed; a leftover ``*.tmp`` is removed
at start.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Final, Literal, cast

from quotemem.cloud.formats import b64u, unb64u
from quotemem.core.platform_files import (
    ensure_private_directory,
    open_private_file,
    sync_directory,
)

type Mode = Literal["manual", "15min", "hourly", "daily"]
MODES: Final = ("manual", "15min", "hourly", "daily")
INTERVALS: Final[dict[str, int | None]] = {"manual": None, "15min": 900_000,
                                           "hourly": 3_600_000, "daily": 86_400_000}
"""Each frequency's interval in milliseconds."""
CLOUD_DIR: Final = "cloud"
KEYS_NAME: Final = "keys.json"
SETTINGS_NAME: Final = "settings.json"
STATE_NAME: Final = "state.json"
STAGING_NAME: Final = "staging"
MAX_RECEIPTS: Final = 100
KEYS_FORMAT: Final = "quotemem-cloud-keys/1"
SETTINGS_FORMAT: Final = "quotemem-cloud-settings/1"
STATE_FORMAT: Final = "quotemem-cloud-state/1"


@dataclass
class Keys:
    """``keys.json``."""

    store_id: str
    device_seed: bytes
    recovery_public: bytes
    recovery_key_id: str
    recovery_set_at_ms: int
    epochs: dict[int, bytes] = field(default_factory=lambda: {})
    takeover: dict[str, Any] | None = None
    recovery_signing_public: bytes = b""
    certificates: list[dict[str, Any]] = field(default_factory=lambda: [])
    """This device's certificates, newest first (``formats.certificate``)."""

    def document(self) -> dict[str, object]:
        return {"format": KEYS_FORMAT, "store_id": self.store_id,
                "device_seed": b64u(self.device_seed),
                "recovery": {"key_id": self.recovery_key_id,
                             "public": b64u(self.recovery_public),
                             "signing_public": b64u(self.recovery_signing_public),
                             "set_at_ms": self.recovery_set_at_ms},
                "epochs": {str(epoch): b64u(key) for epoch, key in sorted(self.epochs.items())},
                "takeover": self.takeover, "certificates": self.certificates}

    @classmethod
    def parse(cls, value: dict[str, Any]) -> Keys:
        if value.get("format") != KEYS_FORMAT:
            raise ValueError("keys format")
        recovery = cast(dict[str, Any], value["recovery"])
        return cls(
            store_id=cast(str, value["store_id"]), device_seed=unb64u(value["device_seed"], 32),
            recovery_public=unb64u(recovery["public"], 32),
            recovery_key_id=cast(str, recovery["key_id"]),
            recovery_set_at_ms=int(recovery["set_at_ms"]),
            epochs={int(epoch): unb64u(key, 32)
                    for epoch, key in cast(dict[str, object], value["epochs"]).items()},
            takeover=cast(dict[str, Any] | None, value.get("takeover")),
            recovery_signing_public=unb64u(recovery.get("signing_public", "")),
            certificates=list(cast(list[dict[str, Any]], value.get("certificates") or [])))


@dataclass
class Settings:
    """``settings.json``."""

    folder: str
    mode: Mode = "hourly"
    paused: bool = False
    enabled_at_ms: int = 0
    mount_point: bool = False
    """Whether the folder was a mount point when chosen: while it is no longer one (the disk
    is unmounted), the copy root is never created in it."""

    def document(self) -> dict[str, object]:
        return {"format": SETTINGS_FORMAT, "folder": self.folder, "mode": self.mode,
                "paused": self.paused, "enabled_at_ms": self.enabled_at_ms,
                "mount_point": self.mount_point}

    @classmethod
    def parse(cls, value: dict[str, Any]) -> Settings:
        if value.get("format") != SETTINGS_FORMAT or value.get("mode") not in MODES:
            raise ValueError("settings format")
        return cls(folder=cast(str, value["folder"]), mode=cast(Mode, value["mode"]),
                   paused=value.get("paused") is True,
                   enabled_at_ms=int(value.get("enabled_at_ms", 0)),
                   mount_point=value.get("mount_point") is True)


@dataclass
class HeadRef:
    """The head this device wrote last."""

    epoch: int
    generation: int
    counter: int
    sha256: str
    manifest: str
    recovery_key_id: str | None = None


@dataclass
class CopyInfo:
    """The committed copy, with what its snapshot read."""

    bytes: int
    taken_at_ms: int
    quiet: bool
    commit_seq: int
    fingerprint: str
    compacted_at_ms: int | None
    scrubbed: int
    repair_files: list[str] = field(default_factory=lambda: [])


@dataclass
class Rotation:
    """A rotation that is due (``to`` None) or running into epoch ``to``."""

    reason: str
    users: list[str]
    requested_ms: int
    to: int | None = None
    purged: bool = False
    """Whether the older copies already went (a purge first; its receipt is written)."""


@dataclass
class State:
    """``state.json``."""

    enabled: bool = False
    store_id: str | None = None
    head: HeadRef | None = None
    highest_counter: int = 0
    highest_epoch: int = 0
    epoch_since_ms: int | None = None
    first_copy: bool = False
    copy: CopyInfo | None = None
    marks: dict[str, list[int]] = field(default_factory=lambda: {})
    last_success_ms: int | None = None
    last_run: dict[str, Any] | None = None
    failures: int = 0
    retry_at_ms: int | None = None
    pending_delete: list[int] = field(default_factory=lambda: [])
    rotation: Rotation | None = None
    privacy_wait_since_ms: int | None = None
    turning_off: dict[str, Any] | None = None
    replaced: dict[str, Any] | None = None
    attention: dict[str, Any] | None = None
    receipts: list[dict[str, Any]] = field(default_factory=lambda: [])
    root_missing_since_ms: int | None = None
    root_at_ms: int | None = None
    """When this device first found or wrote its marker in the folder; from then on a missing
    copy root is an unplugged disk, never a root to create again unasked."""

    def document(self) -> dict[str, object]:
        return {"format": STATE_FORMAT, **asdict(self)}

    @classmethod
    def parse(cls, value: dict[str, Any]) -> State:
        if value.get("format") != STATE_FORMAT:
            raise ValueError("state format")
        known = {item.name for item in fields(cls)}
        found: dict[str, Any] = {name: item for name, item in value.items() if name in known}
        nested: dict[str, type[Any]] = {"head": HeadRef, "copy": CopyInfo, "rotation": Rotation}
        for name, kind in nested.items():
            if found.get(name) is not None:
                found[name] = kind(**cast(dict[str, Any], found[name]))
        return cls(**found)

    def receipt(self, receipt: dict[str, Any]) -> None:
        """Add a receipt, newest first, keeping `MAX_RECEIPTS`."""
        if self.rotation is not None and receipt.get("users"):
            # A deletion may have removed a name while this copy was running.
            receipt["users"] = list(self.rotation.users)
        self.receipts = [receipt, *self.receipts][:MAX_RECEIPTS]


class CloudFiles:
    """The ``cloud/`` folder of one data folder."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.folder = data_dir / CLOUD_DIR

    @property
    def staging(self) -> Path:
        return self.folder / STAGING_NAME

    def prepare(self) -> None:
        """Create the private folder; remove leftover temporary files and staging."""
        ensure_private_directory(self.folder)
        for path in self.folder.glob("*.tmp"):
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        self.clear_staging()

    def clear_staging(self) -> None:
        """Remove the staging folder's files (unlinked, never overwritten)."""
        if self.staging.is_dir() and not self.staging.is_symlink():
            shutil.rmtree(self.staging, ignore_errors=True)

    def _read(self, name: str) -> dict[str, Any] | None:
        path = self.folder / name
        if not (path.exists() or path.is_symlink()):
            return None
        descriptor = open_private_file(path, os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as stream:
            value: object = json.loads(stream.read())
        if not isinstance(value, dict):
            raise ValueError(f"{name} is not an object")
        return cast(dict[str, Any], value)

    def _write(self, name: str, document: dict[str, object]) -> None:
        ensure_private_directory(self.folder)
        path = self.folder / name
        staged = self.folder / (name + ".tmp")
        with contextlib.suppress(FileNotFoundError):
            staged.unlink()
        descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(json.dumps(document, sort_keys=True, indent=1).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
        if os.name != "nt":
            sync_directory(self.folder)

    def _delete(self, name: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            (self.folder / name).unlink()

    def read_keys(self) -> Keys | None:
        value = self._read(KEYS_NAME)
        return None if value is None else Keys.parse(value)

    def write_keys(self, keys: Keys) -> None:
        self._write(KEYS_NAME, keys.document())

    def delete_keys(self) -> None:
        self._delete(KEYS_NAME)

    def read_settings(self) -> Settings | None:
        value = self._read(SETTINGS_NAME)
        return None if value is None else Settings.parse(value)

    def write_settings(self, settings: Settings) -> None:
        self._write(SETTINGS_NAME, settings.document())

    def delete_settings(self) -> None:
        self._delete(SETTINGS_NAME)

    def read_state(self) -> State | None:
        value = self._read(STATE_NAME)
        return None if value is None else State.parse(value)

    def write_state(self, state: State) -> None:
        self._write(STATE_NAME, state.document())
