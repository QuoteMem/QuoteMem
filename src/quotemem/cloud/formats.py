"""The byte formats of the cloud copy and its error.

A copy root holds ``folder.json`` (the marker: the store id, no key), ``head.json`` (the
signed pointer to the current manifest) and blobs under three kinds of key:

- ``e/<epoch:010d>/m/<counter:012d>``: a manifest, signed by the device that wrote it. Its
  outer fields (store, epoch, generation, counter, device, release) are readable before
  any key; ``certificates`` hold the device's certificates, each signed by a recovery
  signing key; ``recovery`` seals the epoch key to the recovery key; ``body`` is sealed with
  the epoch's body key and lists every file of the copy by its chunk ids, the packs that
  hold their page groups, the identity files' bytes, the privacy marks and the binding of
  the store.
- ``e/<epoch:010d>/c/<xx>/<chunk id>``: one small sealed chunk (``crypto``): a list of a
  large file's chunk ids, or the member list of a pack (``packs``).
- ``e/<epoch:010d>/p/<xx>/<pack id>``: a pack, many page groups compressed together and
  sealed as one blob (``packs``); its id is the id of its member list.

Every signed or sealed document is canonical JSON (`crypto.cj`). Readers check, in order:
the manifest's SHA-256 against the head, its format, its outer fields against the head,
its signature, then (for a restore) its release, then the seals.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, TypedDict, cast

from quotemem.cloud.crypto import (
    CHUNK_BYTES as CHUNK_BYTES,
)
from quotemem.cloud.crypto import (
    MAX_BLOB_BYTES as MAX_BLOB_BYTES,
)
from quotemem.cloud.crypto import (
    MAX_PACK_BYTES as MAX_PACK_BYTES,
)
from quotemem.cloud.crypto import (
    PAD_BYTES as PAD_BYTES,
)
from quotemem.cloud.crypto import (
    DeviceKey,
    EpochKeys,
    RecoveryKey,
    SealBroken,
    cj,
    seal,
    unseal,
    unwrap_epoch_key,
    verify_signature,
    wrap_epoch_key,
)

ROOT_NAME: Final = "quotemem-cloud"
MARKER_NAME: Final = "folder.json"
HEAD_NAME: Final = "head.json"
MANIFEST_FORMAT: Final = "quotemem-cloud-manifest/3"
BODY_FORMAT: Final = "quotemem-cloud-body/3"
HEAD_FORMAT: Final = "quotemem-cloud-head/3"
MARKER_FORMAT: Final = "quotemem-cloud-folder/1"
MAX_CERTIFICATES: Final = 4
MAX_MANIFEST_BYTES: Final = 64 * 1_048_576
INDEX_CHUNKS: Final = 255
"""The maximum number of data chunk ids that fit in the smallest padded blob."""
CHUNK_ID_BYTES: Final = 32
MAX_SMALL_BYTES: Final = 4096
"""The largest ``head.json`` and ``folder.json`` a reader accepts."""
UNCERTIFIED: Final = "it was not written by a computer this recovery key set up"
MANIFEST_LABEL: Final = b"quotemem-cloud manifest v3"
HEAD_LABEL: Final = b"quotemem-cloud head v3"
CERTIFICATE_LABEL: Final = b"quotemem-cloud device certificate v1"
MANIFEST_KEY: Final = re.compile(r"e/([0-9]{10})/m/([0-9]{12})")
CHUNK_KEY: Final = re.compile(r"e/([0-9]{10})/c/([0-9a-f]{2})/([0-9a-f]{64})")
PACK_KEY: Final = re.compile(r"e/([0-9]{10})/p/([0-9a-f]{2})/([0-9a-f]{64})")
_HEX32: Final = re.compile(r"[0-9a-f]{32}")
_HEX64: Final = re.compile(r"[0-9a-f]{64}")
MAX_EPOCH: Final = 9_999_999_999
"""The highest epoch a blob key can name (ten digits)."""

COPIED_FILES: Final = ("workspace/memory.db", "workspace/hb-system.db",
                       "secret-values.sqlite", "console/sources.sqlite3",
                       "console/photos.sqlite3")
"""The databases a copy holds, copied page by page; the last three only when present."""
REQUIRED_FILES: Final = frozenset({"workspace/memory.db", "workspace/hb-system.db"})
IDENTITY_FILES: Final = ("workspace/workspace.json", "workspace/tenant.key", "agent.json",
                         "journal.key", "kept-secrets.json", "workspace/compacted.json",
                         "calibration.json")
"""The small files a copy holds as bytes in its body; the last four only when present."""
REQUIRED_IDENTITY: Final = frozenset({"workspace/workspace.json", "workspace/tenant.key",
                                      "agent.json"})

ERRORS: Final[Mapping[str, tuple[int, str]]] = {
    "invalid_request": (400, "The request is invalid"),
    "cloud_off": (409, "The cloud copy is off"),
    "cloud_already_on": (409, "The cloud copy is already on"),
    "cloud_paused": (409, "The cloud copy is paused. Resume it first"),
    "cloud_replaced": (409, "Another computer keeps this copy now"),
    "cloud_setup_expired": (409, "This setup expired. Start again"),
    "cloud_words_mismatch": (422, "That word does not match. Check your paper"),
    "cloud_folder_invalid": (422, "Choose an existing folder by its full path"),
    "cloud_folder_not_writable": (422, "The folder or the server does not let QuoteMem write"),
    "cloud_folder_inside_store": (422, "Choose a folder outside QuoteMem's own data folder"),
    "cloud_folder_in_use": (409, "This folder holds the encrypted copy of a store. Restore "
                                 "from it with `quotemem cloud restore`, or choose another "
                                 "folder"),
    "cloud_folder_unavailable": (409, "The folder or the server is not available. Connect the disk "
                                      "or drive, or check the network"),
    "cloud_folder_busy": (409, "The folder is busy. Try again in a moment"),
    "cloud_folder_full": (507, "There is no room left for the copy. Free some space there, or "
                               "choose another place"),
    "storage_full": (507, "This computer's disk is too full to make the copy"),
    "cloud_recovery_invalid": (422, "These are not 24 words of a recovery key. Check each word"),
    "cloud_recovery_mismatch": (422, "This recovery key belongs to another copy"),
    "cloud_copy_damaged": (502, "Part of the copy is damaged. Make a new copy"),
    "cloud_copy_missing": (409, "The copy is no longer there"),
    "cloud_copy_incomplete": (502, "Part of the copy is missing. If a cloud drive syncs its "
                                   "folder, wait until the drive finishes downloading, then "
                                   "try again"),
    "cloud_not_needed": (409, "Nothing needs to be done"),
    "cloud_folder_foreign": (409, "This computer does not keep the copy that is there"),
    "cloud_takeover_conflict": (409, "The other computer still makes this copy. Turn its cloud "
                                     "copy off; then make a new copy here"),
    "cloud_run_failed": (500, "The last copy failed. It is tried again soon"),
    "cloud_store_needs_repair": (409, "A database in the store needs repair"),
    "cloud_waiting_long": (409, "A forget or its cleanup has not finished for over an hour, so "
                                "the copy is waiting. Any older copy that held what was "
                                "forgotten has been deleted"),
    "cloud_release_mismatch": (409, "This copy was made by another release of QuoteMem"),
    "cloud_restore_target_not_empty": (409, "The target data folder is not empty"),
    "service_unhealthy": (503, "The store is not open"),
    "settings_locked": (409, "The settings are locked"),
    "cloud_confirm_required": (403, "Approve this action with the code from the service's "
                                    "tray notification or foreground terminal"),
    "cloud_confirm_invalid": (403, "The approval is invalid, expired or already used. "
                                   "Request a new code"),
    "cloud_approval_unavailable": (409, "Show the QuoteMem tray or run quotemem serve "
                                        "in a foreground terminal to approve this action"),
    "cloud_approval_busy": (429, "Too many cloud approval requests. Try again in two minutes"),
}
"""Each error code's HTTP status and default message."""
RETRY_AFTER: Final[Mapping[str, int]] = {"cloud_folder_unavailable": 30,
                                         "cloud_folder_busy": 5, "service_unhealthy": 5}


class CloudError(Exception):
    """A refusal or failure with a public code (`ERRORS`) and extra answer fields."""

    def __init__(self, code: str, message: str | None = None, **extra: object) -> None:
        super().__init__(message or ERRORS.get(code, (500, code))[1])
        self.code = code
        self.extra = extra

    @property
    def status(self) -> int:
        return ERRORS.get(self.code, (500, ""))[0]

    def document(self) -> dict[str, object]:
        """The JSON answer: ``code``, ``message`` and the extra fields."""
        return {"code": self.code, "message": str(self), **self.extra}


class RepairCommands(TypedDict):
    """The two CLI alternatives for compaction and one command per side database."""

    compact: tuple[str, str] | None
    vacuum: list[str]


def repair_commands(files: list[str]) -> RepairCommands:
    """Return the commands that rebuild the affected copied databases."""
    return {
        "compact": ("quotemem doctor --compact", "quotemem compact")
        if REQUIRED_FILES.intersection(files) else None,
        "vacuum": [f'sqlite3 {name} "VACUUM;"' for name in files
                   if name in COPIED_FILES and name not in REQUIRED_FILES],
    }


def repair_instructions(files: list[str]) -> str:
    """How to rebuild the affected databases before making a fresh copy."""
    commands = repair_commands(files)
    steps: list[str] = []
    if commands["compact"] is not None:
        doctor, compact = commands["compact"]
        steps.append(f"run `{doctor}` (or `{compact}` with the Python CLI)")
    steps.extend(f"run `{command}` from the data folder" for command in commands["vacuum"])
    return f"Stop QuoteMem, then {' and '.join(steps)}. Start QuoteMem and make a new copy"


def damaged(why: str) -> CloudError:
    message = f"Part of the copy is damaged: {why}"
    # Restore checks SQLite after authenticating the file. If SQLite rejects it, the
    # store that made the copy needs repair before making a replacement.
    if why.endswith(" fails its integrity check"):
        name = why.removesuffix(" fails its integrity check")
        files = [path for path in COPIED_FILES if path.rsplit("/", 1)[-1] == name]
        if files:
            message += ". On the computer that made the copy, repair the original store. "
            message += repair_instructions(files)
    return CloudError("cloud_copy_damaged", message)


def b64u(data: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text: object, length: int | None = None) -> bytes:
    """The bytes of `b64u` text, of ``length`` when given.

    Raises:
        ValueError: For anything else.
    """
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if length is not None and len(data) != length:
        raise ValueError("wrong length")
    return data


def manifest_key(epoch: int, counter: int) -> str:
    return f"e/{epoch:010d}/m/{counter:012d}"


def chunk_key(epoch: int, chunk_id: str) -> str:
    return f"e/{epoch:010d}/c/{chunk_id[:2]}/{chunk_id}"


def pack_key(epoch: int, pack_id: str) -> str:
    return f"e/{epoch:010d}/p/{pack_id[:2]}/{pack_id}"


def epoch_prefix(epoch: int) -> str:
    return f"e/{epoch:010d}/"


def valid_key(key: str) -> bool:
    """Whether ``key`` is a blob key of the grammar (a chunk's or pack's two hex are its
    id's first)."""
    if MANIFEST_KEY.fullmatch(key):
        return True
    found = CHUNK_KEY.fullmatch(key) or PACK_KEY.fullmatch(key)
    return found is not None and found.group(3).startswith(found.group(2))


def key_epoch(key: str) -> int | None:
    """The epoch a blob key or an ``e/<n>/`` prefix names; None for anything else."""
    found = re.match(r"e/([0-9]{10})(/|$)", key)
    return None if found is None else int(found.group(1))


def _int(value: object, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError("not an integer")
    return value


def _hex(value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("not hex")
    return value


def _object(raw: bytes) -> dict[str, Any]:
    try:
        value: object = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("not JSON") from None
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return cast(dict[str, Any], value)


# Folder marker --------------------------------------------------------------------------
def marker(store_id: str, created_at_ms: int) -> bytes:
    return cj({"format": MARKER_FORMAT, "store_id": store_id, "created_at_ms": created_at_ms})


def marker_store(raw: bytes | None) -> str | None:
    """The store id a ``folder.json`` names; None when absent or not a marker."""
    if raw is None:
        return None
    try:
        value = _object(raw)
        if value.get("format") != MARKER_FORMAT:
            return None
        return _hex(value.get("store_id"), _HEX32)
    except ValueError:
        return None


# Head -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Head:
    """A verified ``head.json`` and the SHA-256 of its exact bytes."""

    store_id: str
    epoch: int
    generation: int
    counter: int
    manifest: str
    manifest_sha256: str
    device: bytes
    written_at_ms: int
    sha256: str


def write_head(device: DeviceKey, *, store_id: str, epoch: int, generation: int, counter: int,
               manifest: bytes, written_at_ms: int) -> bytes:
    """The signed head bytes pointing at ``manifest`` (its exact bytes)."""
    head: dict[str, object] = {
        "format": HEAD_FORMAT, "store_id": store_id, "epoch": epoch, "generation": generation,
        "counter": counter, "manifest": manifest_key(epoch, counter),
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(), "device": b64u(device.public),
        "written_at_ms": written_at_ms}
    return cj({**head, "signature": b64u(device.sign(HEAD_LABEL, head))})


def read_head(raw: bytes) -> Head:
    """Parse and verify a head by the device it names.

    Raises:
        CloudError: ``cloud_copy_damaged`` for anything malformed, of another format or
            not signed by its device.
    """
    try:
        value = _object(raw)
        if value.get("format") != HEAD_FORMAT:
            raise damaged("the head is of an unknown format (made by a newer release?)")
        if raw != cj(value):
            # The signature covers the fields, so only the exact bytes it was written as
            # name the head; any other spelling of it is not this device's head.
            raise damaged("the head is not in its canonical form")
        signature = unb64u(value.pop("signature", None), 64)
        device = unb64u(value.get("device"), 32)
        head = Head(
            store_id=_hex(value.get("store_id"), _HEX32), epoch=_int(value.get("epoch"), 1),
            generation=_int(value.get("generation"), 1), counter=_int(value.get("counter"), 1),
            manifest=cast(str, value.get("manifest")),
            manifest_sha256=_hex(value.get("manifest_sha256"), _HEX64), device=device,
            written_at_ms=_int(value.get("written_at_ms")),
            sha256=hashlib.sha256(raw).hexdigest())
    except ValueError:
        raise damaged("the head is malformed") from None
    if set(value) != {"format", "store_id", "epoch", "generation", "counter", "manifest",
                      "manifest_sha256", "device", "written_at_ms"} \
            or head.manifest != manifest_key(head.epoch, head.counter):
        raise damaged("the head is malformed")
    if not verify_signature(device, HEAD_LABEL, value, signature):
        raise damaged("the head's signature does not verify")
    return head


# Device certificate ----------------------------------------------------------------------
def certificate(recovery: RecoveryKey, *, store_id: str, device: bytes) -> dict[str, object]:
    """A certificate that ``device`` may write the copy of ``store_id``, signed by the
    recovery signing key (its private half must be held: the words were just checked)."""
    assert recovery.signing is not None
    document: dict[str, object] = {"store_id": store_id, "device": b64u(device),
                                   "recovery_key_id": recovery.key_id}
    signature = recovery.signing.sign(CERTIFICATE_LABEL + b"\0" + cj(document))
    return {**document, "signature": b64u(signature)}


def certified(certificates: object, *, store_id: str, device: bytes,
              signing_public: bytes) -> bool:
    """Whether one of ``certificates`` names ``device`` for ``store_id`` and verifies with
    the recovery signing key ``signing_public``."""
    if not isinstance(certificates, list) or len(signing_public) != 32:
        return False
    for item in cast(list[object], certificates):
        if not isinstance(item, dict):
            continue
        document = dict(cast(dict[str, object], item))
        try:
            signature = unb64u(document.pop("signature", None), 64)
        except ValueError:
            continue
        if set(document) == {"store_id", "device", "recovery_key_id"} \
                and document["store_id"] == store_id and document["device"] == b64u(device) \
                and verify_signature(signing_public, CERTIFICATE_LABEL, document, signature):
            return True
    return False


# Manifest -------------------------------------------------------------------------------
@dataclass(frozen=True)
class CopyFile:
    """One file of a copy: its relative path, size, SHA-256 and chunk ids in order."""

    path: str
    size: int
    sha256: str
    chunks: tuple[str, ...]
    indexes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Manifest:
    """A verified, opened manifest."""

    store_id: str
    epoch: int
    generation: int
    counter: int
    device: bytes
    release: str
    recovery_key_id: str
    created_at_ms: int
    commit_seq: int
    compacted_at_ms: int | None
    quiet: bool
    binding: dict[str, object]
    marks: dict[str, tuple[int, int, int]]
    files: tuple[CopyFile, ...]
    identity: dict[str, bytes]
    epoch_key: bytes
    packs: tuple[str, ...] = ()

    def blob_keys(self) -> set[str]:
        """Every blob this generation needs: the manifest, the chunk lists of large files,
        and each pack with its member list."""
        keys = {manifest_key(self.epoch, self.counter)}
        keys.update(chunk_key(self.epoch, index) for item in self.files for index in item.indexes)
        for pack in self.packs:
            keys.update((chunk_key(self.epoch, pack), pack_key(self.epoch, pack)))
        return keys

    def data_chunks(self) -> set[str]:
        """The ids of every page group the files are made of."""
        return {chunk for item in self.files for chunk in item.chunks}


def write_manifest(device: DeviceKey, *, epoch_key: bytes, store_id: str, epoch: int,
                   generation: int, counter: int, release: str, recovery_public: bytes,
                   body: Mapping[str, object],
                   certificates: Sequence[Mapping[str, object]] = ()) -> bytes:
    """The signed manifest bytes; ``body`` holds the fields after the repeated outer ones and
    ``certificates`` the writing device's (`certificate`)."""
    outer: dict[str, object] = {"store_id": store_id, "epoch": epoch, "generation": generation,
                                "counter": counter, "device": b64u(device.public)}
    wrapped = wrap_epoch_key(epoch_key, recovery_public, store_id=store_id, epoch=epoch)
    plain = {"format": BODY_FORMAT, **outer, "release": release, **body}
    keys = EpochKeys.derive(epoch_key, store_id=store_id, epoch=epoch)
    nonce, sealed = seal(keys.body_key, cj(plain), keys.body_aad(outer))
    manifest: dict[str, object] = {
        "format": MANIFEST_FORMAT, **outer, "release": release,
        "certificates": [dict(item) for item in certificates][:MAX_CERTIFICATES],
        "recovery": {"key_id": wrapped["key_id"],
                     "ephemeral": b64u(cast(bytes, wrapped["ephemeral"])),
                     "nonce": b64u(cast(bytes, wrapped["nonce"])),
                     "sealed": b64u(cast(bytes, wrapped["sealed"]))},
        "body": {"nonce": b64u(nonce), "sealed": b64u(sealed)}}
    return cj({**manifest, "signature": b64u(device.sign(MANIFEST_LABEL, manifest))})


@dataclass(frozen=True)
class SignedManifest:
    """A manifest whose bytes, outer fields and signature were checked; still sealed."""

    head: Head
    release: str
    recovery_key_id: str
    document: dict[str, Any]

    def certifies(self, signing_public: bytes) -> bool:
        """Whether the writing device holds a certificate of ``signing_public``'s key."""
        return certified(self.document.get("certificates"), store_id=self.head.store_id,
                         device=self.head.device, signing_public=signing_public)


def opens_with(raw: bytes, epoch_key: bytes, *, store_id: str, epoch: int) -> bool:
    """Whether a manifest blob of ``epoch`` was sealed with ``epoch_key`` (its body opens);
    no head and no signature are needed, so this proves the blobs of an epoch are this
    device's even when the head cannot be trusted."""
    try:
        value = _object(raw)
        outer: dict[str, object] = {name: value[name] for name in (
            "store_id", "epoch", "generation", "counter", "device")}
        if outer["store_id"] != store_id or outer["epoch"] != epoch:
            return False
        body = cast(dict[str, object], value["body"])
        keys = EpochKeys.derive(epoch_key, store_id=store_id, epoch=epoch)
        unseal(keys.body_key, unb64u(body.get("nonce"), 12), unb64u(body.get("sealed")),
               keys.body_aad(outer))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    return True


def check_manifest(raw: bytes, head: Head) -> SignedManifest:
    """Check a manifest up to its signature: no key is needed.

    Raises:
        CloudError: ``cloud_copy_damaged`` for any failure (an unknown format says it may
            have been made by a newer release).
    """
    if hashlib.sha256(raw).hexdigest() != head.manifest_sha256:
        raise damaged("the manifest does not match the head")
    try:
        value = _object(raw)
    except ValueError:
        raise damaged("the manifest is malformed") from None
    if value.get("format") != MANIFEST_FORMAT:
        raise damaged("the manifest is of an unknown format (made by a newer release?)")
    try:
        signature = unb64u(value.pop("signature", None), 64)
        outer = (value.get("store_id"), value.get("epoch"), value.get("generation"),
                 value.get("counter"), value.get("device"))
        if outer != (head.store_id, head.epoch, head.generation, head.counter,
                     b64u(head.device)):
            raise damaged("the manifest's fields differ from the head's")
        release = value.get("release")
        recovery = value.get("recovery")
        if not isinstance(release, str) or not isinstance(recovery, dict):
            raise ValueError("fields")
        key_id = _hex(cast(dict[str, object], recovery).get("key_id"), _HEX32)
    except ValueError:
        raise damaged("the manifest is malformed") from None
    if not verify_signature(head.device, MANIFEST_LABEL, value, signature):
        raise damaged("the manifest's signature does not verify")
    return SignedManifest(head, release, key_id, value)


def recovery_epoch_key(signed: SignedManifest, recovery: RecoveryKey) -> bytes:
    """The epoch key the manifest seals to ``recovery``.

    Raises:
        CloudError: ``cloud_recovery_mismatch`` for another copy's key;
            ``cloud_copy_damaged`` when the seal does not open.
    """
    if signed.recovery_key_id != recovery.key_id:
        raise CloudError("cloud_recovery_mismatch")
    wrap = cast(dict[str, object], signed.document["recovery"])
    try:
        return unwrap_epoch_key(
            recovery, ephemeral=unb64u(wrap.get("ephemeral"), 32),
            nonce=unb64u(wrap.get("nonce"), 12), sealed=unb64u(wrap.get("sealed"), 48),
            store_id=signed.head.store_id, epoch=signed.head.epoch)
    except (ValueError, SealBroken):
        raise damaged("the recovery seal does not open") from None


def open_manifest(signed: SignedManifest, epoch_key: bytes,
                  get_blob: Callable[[str], bytes] | None = None) -> Manifest:
    """Open a checked manifest and expand its authenticated chunk indexes.

    Args:
        signed: The checked manifest.
        epoch_key: The key used to seal the body and the indexes.
        get_blob: Reads one blob by key. Required for indexed files.

    Returns:
        The verified manifest with the ordered data chunk ids for each file.

    Raises:
        CloudError: The body or an index does not open or is malformed.
        BlobMissing: A referenced index chunk is missing.
    """
    head = signed.head
    outer: dict[str, object] = {"store_id": head.store_id, "epoch": head.epoch,
                                "generation": head.generation, "counter": head.counter,
                                "device": b64u(head.device)}
    keys = EpochKeys.derive(epoch_key, store_id=head.store_id, epoch=head.epoch)
    body = cast(dict[str, object], signed.document.get("body"))
    try:
        plain = unseal(keys.body_key, unb64u(body.get("nonce"), 12),
                       unb64u(body.get("sealed")), keys.body_aad(outer))
        value = _object(plain)
    except (ValueError, SealBroken, AttributeError):
        raise damaged("the manifest's body does not open") from None
    if value.get("format") != BODY_FORMAT:
        raise damaged("the body is of an unknown format (made by a newer release?)")
    if any(value.get(name) != outer[name] for name in outer) \
            or value.get("release") != signed.release:
        raise damaged("the body's fields differ from the manifest's")
    try:
        files: list[CopyFile] = []
        for item in cast(list[dict[str, Any]], value["files"]):
            path = item["path"]
            if path not in COPIED_FILES:
                raise ValueError("path")
            if not isinstance(item["chunks"], list):
                raise ValueError("chunks")
            refs = tuple(_hex(chunk, _HEX64) for chunk in cast(list[object], item["chunks"]))
            size = _int(item["size"])
            count = -(-size // CHUNK_BYTES)
            if count <= INDEX_CHUNKS:
                if len(refs) != count:
                    raise ValueError("chunks")
                chunks, indexes = refs, ()
            else:
                if len(refs) != -(-count // INDEX_CHUNKS) or get_blob is None:
                    raise ValueError("chunk indexes")
                chunks, indexes = _open_indexes(refs, count, keys, get_blob), refs
            files.append(CopyFile(path, size, _hex(item["sha256"], _HEX64), chunks, indexes))
        identity = {path: unb64u(data) for path, data in
                    cast(dict[str, object], value["identity"]).items()}
        if not set(identity) <= set(IDENTITY_FILES) or not REQUIRED_IDENTITY <= set(identity) \
                or not REQUIRED_FILES <= {item.path for item in files} \
                or len({item.path for item in files}) != len(files):
            raise ValueError("files")
        packs = tuple(_hex(pack, _HEX64) for pack in cast(list[object], value["packs"]))
        if list(packs) != sorted(set(packs)):
            raise ValueError("packs")
        marks = {scope: (_int(mark[0]), _int(mark[1]), _int(mark[2]))
                 for scope, mark in cast(dict[str, list[object]], value["marks"]).items()}
        compacted = value.get("compacted_at_ms")
        manifest = Manifest(
            store_id=head.store_id, epoch=head.epoch, generation=head.generation,
            counter=head.counter, device=head.device, release=signed.release,
            recovery_key_id=signed.recovery_key_id,
            created_at_ms=_int(value["created_at_ms"]), commit_seq=_int(value["commit_seq"]),
            compacted_at_ms=None if compacted is None else _int(compacted),
            quiet=value["quiet"] is True, binding=cast(dict[str, object], value["binding"]),
            marks=marks, files=tuple(files), identity=identity, epoch_key=epoch_key,
            packs=packs)
    except (KeyError, TypeError, ValueError, IndexError):
        raise damaged("the manifest's body is malformed") from None
    return manifest


def _open_indexes(refs: tuple[str, ...], count: int, keys: EpochKeys,
                  get_blob: Callable[[str], bytes]) -> tuple[str, ...]:
    chunks: list[str] = []
    for ref in refs:
        data = keys.open_chunk(ref, get_blob(chunk_key(keys.epoch, ref)))
        expected = min(count - len(chunks), INDEX_CHUNKS) * CHUNK_ID_BYTES
        if len(data) != expected:
            raise ValueError("chunk index length")
        chunks.extend(data[offset:offset + CHUNK_ID_BYTES].hex()
                      for offset in range(0, len(data), CHUNK_ID_BYTES))
    return tuple(chunks)


def manifest_body(*, created_at_ms: int, commit_seq: int, compacted_at_ms: int | None,
                  quiet: bool, binding: Mapping[str, object],
                  marks: Mapping[str, tuple[int, int, int]], files: list[CopyFile],
                  identity: Mapping[str, bytes], packs: Sequence[str]) -> dict[str, object]:
    """The body fields after the repeated outer ones (`write_manifest`); ``packs`` are the
    ids of the packs that hold the files' page groups."""
    return {
        "created_at_ms": created_at_ms, "commit_seq": commit_seq,
        "compacted_at_ms": compacted_at_ms, "quiet": quiet, "binding": dict(binding),
        "marks": {scope: list(mark) for scope, mark in sorted(marks.items())},
        "files": [{"path": item.path, "size": item.size, "sha256": item.sha256,
                   "chunks": list(item.indexes or item.chunks)}
                  for item in sorted(files, key=lambda f: f.path)],
        "identity": {path: b64u(data) for path, data in sorted(identity.items())},
        "packs": sorted(set(packs)),
    }
