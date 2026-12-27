"""``quotemem cloud restore``: the exact store from a copy, on a new computer, offline.

No service runs and no provider client is built, so a restore makes no model call. In
order:

1. the target data folder must be a full path, missing or empty
   (``cloud_restore_target_not_empty``) or left by a restore that was cut off, and outside
   the copy's folder; it is used with every link resolved, as the service opens it;
2. the copy root's head is read and its signature checked (``cloud_copy_missing`` without
   one), then the manifest up to its signature; a copy made by another release is refused
   before any word is asked for (``cloud_release_mismatch``, naming the commands that run
   that release);
3. the 24 words are read and checked, the epoch key unwrapped and the body opened; the
   device that wrote the copy must hold a certificate of the words' recovery signing key;
4. every pack the copy names must be there with its member list (``cloud_copy_incomplete``:
   a cloud drive still downloading looks like this), the lists must name every page group
   of the files, and the target's disk must hold the files;
5. each file is written to ``<path>.restoring``: the member lists determine which packs
   can be streamed in file order. Interleaved packs from syncs are written first. A pack
   may be revisited for a repeated piece. Each piece is checked against its id and written
   where the files use it. Each file is flushed, checked for its size and SHA-256 and
   renamed into place;
6. the store is moved to its new path (``relocate``), it is told the main user of the
   service that made the copy, and each database passes SQLite's integrity check;
7. with continuation (the default) the new data folder gets cloud settings for the same
   folder and recovery key, a device key certified by the words, and a takeover: its first
   service start takes the copy over and the other computer stops copying.
   ``--no-continue`` writes none of them.

From the first change to the target until the restore has ended, the restore holds the store's
exclusive lock and its mark (``agent.settings.RESTORING``) stands in the folder (`_filling`).
Any failure removes what the restore wrote and leaves the target as it found it. A killed
restore leaves its mark: no service opens that folder, and the next restore into it starts
over.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import sqlite3
import time
from bisect import bisect_left
from collections.abc import Callable, Generator, Iterable, Iterator
from dataclasses import dataclass
from functools import partial
from itertools import islice, pairwise
from pathlib import Path
from typing import BinaryIO, Final

from quotemem.agent.settings import RESTORING, prepare_data_dir
from quotemem.agent.users import MAIN_USER_FILE
from quotemem.cloud import words
from quotemem.cloud.crypto import CHUNK_BYTES, DeviceKey, EpochKeys, RecoveryKey, recovery_key
from quotemem.cloud.folder import FolderTarget
from quotemem.cloud.formats import (
    COPIED_FILES,
    UNCERTIFIED,
    CloudError,
    Manifest,
    b64u,
    certificate,
    check_manifest,
    damaged,
    key_epoch,
    open_manifest,
    pack_key,
    read_head,
    recovery_epoch_key,
)
from quotemem.cloud.packs import PackIndex, copy_pieces, open_packs
from quotemem.cloud.relocate import registry_route, relocate
from quotemem.cloud.remote import RemoteTarget, Removed, Server
from quotemem.cloud.runner import EPOCH_SLACK
from quotemem.cloud.state import CloudFiles, Keys, Settings, State
from quotemem.cloud.target import (
    BlobMissing,
    StorageTarget,
    TargetDenied,
    TargetFull,
    TargetUnavailable,
)
from quotemem.core.platform_files import (
    OWNER_LOCK_NAME,
    ensure_private_directory,
    exclusive_owner,
    in_shell,
    local_uri,
    open_private_file,
    sqlite_uri,
    sync_directory,
)
from quotemem.store.location import mark_restore

SPACE_MARGIN: Final = 16 * 1_048_576
PROMPT: Final = "Type your 24 recovery words, then press Enter:"


def human_size(size: int) -> str:
    """Bytes in decimal ``KB``/``MB``/``GB`` with one decimal place."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} bytes"


def local_time(epoch_ms: int) -> str:
    """Epoch milliseconds as local ``YYYY-MM-DD HH:MM``."""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch_ms / 1000))


@dataclass(frozen=True)
class RestoreOptions:
    """The folder holding the copy, the new data folder and whether this computer takes
    the copy over."""

    folder: Path | None
    data_dir: Path
    continue_copy: bool = True
    server: str | None = None


def _release_commands(release: str, folder: Path | str) -> str:
    if isinstance(folder, str):
        return f"Install QuoteMem {release} and repeat the restore command."
    return (f"This copy was made by QuoteMem {release}. Restore it with that release: "
            f"uvx --from quotemem=={release} quotemem cloud restore --folder {in_shell(folder)} "
            f"or npx quotemem@{release} cloud restore --folder {in_shell(folder)}")


def _unread(error: TargetUnavailable, target: StorageTarget) -> CloudError:
    """What a place that cannot be read means to a restore. A server knows the words by their
    signature before it answers."""
    if isinstance(error, Removed):
        return CloudError("cloud_recovery_mismatch")
    if isinstance(target, RemoteTarget):
        return CloudError(error.code, str(error))
    # A folder's error holds only the name of the system's exception.
    return CloudError(TargetUnavailable.code, (
        "Your user may not read the copy in this folder. Allow it to read the folder and "
        "everything in it, then run the same command again.")
        if isinstance(error, TargetDenied) else None)


def _contents(new: Path) -> list[Path]:
    """What a data folder holds besides an unused store (its folder and its lock) and the mark
    of a restore."""
    workspace = new / "workspace"
    unused = (workspace, workspace / OWNER_LOCK_NAME, new / RESTORING)
    found: list[Path] = []
    for folder in (new, workspace):
        with contextlib.suppress(FileNotFoundError):
            found.extend(path for path in folder.iterdir() if path not in unused)
    return found


def _check_unused(new: Path) -> None:
    """Refuse a target that holds anything a restore that was cut off did not leave."""
    try:
        unused = not _contents(new) or (new / RESTORING).exists()
    except NotADirectoryError:
        unused = False
    if not unused or (new.is_symlink() and not new.exists()):
        raise CloudError("cloud_restore_target_not_empty", (
            f"{new} is not empty. Pass --data-dir with a new folder, or stop the service that "
            "uses it and move it away first."))


def _clear(new: Path) -> None:
    for path in _contents(new):
        with contextlib.suppress(OSError):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()


@contextlib.contextmanager
def _filling(new: Path) -> Iterator[Path]:
    """Hold the target from the first change to it until the restore has ended; its workspace.

    The store's lock is held throughout, so no second restore changes anything meanwhile. The
    mark comes before the first file and goes after the last, so no service opens a part of a
    store. A failure takes out what came in; a target found with a mark keeps it.

    Raises:
        QuoteMemError: ``workspace_locked`` while another restore or a service holds the lock.
        CloudError: ``cloud_restore_target_not_empty`` when something came in since the
            first look (the words take a while to type).
    """
    workspace, mark = new / "workspace", new / RESTORING
    made = [path for path in (new, *new.parents) if not path.exists()]
    first = done = False
    try:
        prepare_data_dir(new, restoring=True)
        with exclusive_owner(workspace):
            _check_unused(new)
            first = not mark.exists()
            os.close(open_private_file(mark, os.O_CREAT | os.O_WRONLY))
            sync_directory(new)
            try:
                _clear(new)
                yield workspace
            except BaseException:
                _clear(new)
                first = first and not _contents(new)
                if first:
                    mark.unlink()
                raise
            mark.unlink()
            done = True
    finally:
        if not done:
            if first:
                with contextlib.suppress(OSError):
                    (workspace / OWNER_LOCK_NAME).unlink()
            for path in (workspace, *made):
                with contextlib.suppress(OSError):
                    path.rmdir()


def _write(target: Path, pieces: Iterable[bytes], size: int, sha256: str | None) -> None:
    staged = target.with_name(target.name + ".restoring")
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    digest = hashlib.sha256()
    total = 0
    with os.fdopen(descriptor, "wb") as stream:
        for piece in pieces:
            stream.write(piece)
            digest.update(piece)
            total += len(piece)
        stream.flush()
        os.fsync(stream.fileno())
    if total != size or (sha256 is not None and digest.hexdigest() != sha256):
        raise damaged(f"{target.name} does not match the copy")
    os.replace(staged, target)


def _integrity(path: Path) -> None:
    connection = sqlite3.connect(sqlite_uri(path, "mode=ro&immutable=1"), uri=True)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
    finally:
        connection.close()
    if result is None or result[0] != "ok":
        raise damaged(f"{path.name} fails its integrity check")


def restore(options: RestoreOptions, *, release: str, read_words: Callable[[], str],
            say: Callable[[str], object], prompt: Callable[[str], object],
            clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000) -> Manifest:
    """Restore the copy in ``options.folder`` into ``options.data_dir`` (the module's steps).

    Args:
        options: What to restore where.
        release: This release; the copy must have been made by it.
        read_words: Reads the typed words (after `PROMPT`).
        say: Writes one line of the summary.
        prompt: Writes the prompt for the words.
        clock_ms: The wall clock.

    Returns:
        The opened manifest.

    Raises:
        CloudError: The refusals and failures of the module's steps.
    """
    new = options.data_dir.expanduser()
    if not new.is_absolute():
        raise CloudError("invalid_request", "The new data folder must be a full path")
    _check_unused(new)
    # The store is bound to the path the service opens it at: every link resolved.
    new = new.resolve()
    def read_recovery() -> RecoveryKey:
        prompt(PROMPT)
        try:
            return recovery_key(words.decode(read_words()))
        except words.RecoveryWordsError as error:
            raise CloudError("cloud_recovery_invalid", str(error),
                             position=error.position) from None

    recovery = None
    target: StorageTarget
    chosen: Path | str
    if options.server is not None:
        server = Server.parse(options.server)
        chosen = server.location
        recovery = read_recovery()
        target = RemoteTarget(server, recovery)
    else:
        if options.folder is None:
            raise CloudError("cloud_folder_invalid")
        chosen = options.folder.expanduser()
        if not chosen.is_absolute() or not chosen.is_dir():
            raise CloudError("cloud_folder_invalid")
        chosen = chosen.resolve()
        if new == chosen or chosen in new.parents or new in chosen.parents:
            raise CloudError("invalid_request", "The new data folder must be outside the folder "
                                                "that holds the copy")
        target = FolderTarget(chosen)
    try:
        # A marker that this user may not read is not a missing one.
        raw = target.read_head() if target.available() or target.read_marker() else None
        if raw is None:
            raise CloudError("cloud_copy_missing")
        head = read_head(raw)
        signed = check_manifest(target.get(head.manifest), head)
    except BlobMissing:
        raise CloudError("cloud_copy_missing") from None
    except TargetUnavailable as error:
        raise _unread(error, target) from None
    if signed.release != release:
        raise CloudError("cloud_release_mismatch", _release_commands(signed.release, chosen),
                         release=signed.release)
    say(f"Copy found in {chosen}: made {local_time(head.written_at_ms)} by QuoteMem "
        f"{signed.release}, key version {head.epoch}, copy {head.counter}.")
    if recovery is None:
        recovery = read_recovery()
    epoch_key = recovery_epoch_key(signed, recovery)
    if not signed.certifies(recovery.signing_public):
        # Anyone who knows the public recovery key can seal a copy to it; only the words
        # certify the computer that wrote it.
        raise damaged(UNCERTIFIED)
    keys = EpochKeys.derive(epoch_key, store_id=head.store_id, epoch=head.epoch)
    try:
        manifest = open_manifest(signed, epoch_key, target.get)
        indexes = open_packs(keys, manifest, target.get)
        if not all(target.exists(pack_key(head.epoch, index.pack_id)) for index in indexes):
            raise CloudError("cloud_copy_incomplete")
    except TargetUnavailable as error:
        raise _unread(error, target) from None
    except BlobMissing:
        raise CloudError("cloud_copy_incomplete") from None
    total = sum(item.size for item in manifest.files) + sum(map(len, manifest.identity.values()))
    count = len(manifest.files) + len(manifest.identity)
    main_user = manifest.binding.get("main_user")
    with _filling(new) as workspace:
        needed, free = total + SPACE_MARGIN, shutil.disk_usage(new).free
        if free < needed:
            raise CloudError("storage_full", (
                f"This computer's disk is too full to restore the copy: it needs "
                f"{human_size(needed)}, and {human_size(free)} is free"),
                             needed_bytes=needed, free_bytes=free)
        say(f"Restoring {count} files ({human_size(total)}) into {new} ...")
        _write_files(new, workspace, manifest, (target, keys, indexes))
        for name, data in manifest.identity.items():
            _write(new / name, [data], len(data), None)
        if isinstance(main_user, str):
            name = main_user.encode()
            _write(new / MAIN_USER_FILE, [name], len(name), None)
        relocate(workspace, manifest.binding.get("workspace_id"))
        if registry_route(workspace) != local_uri(new / "workspace" / "memory.db"):
            raise damaged("the restored store does not name its new path")
        for item in manifest.files:
            _integrity(new / item.path)
        mark_restore(workspace)
        if options.continue_copy:
            _continuation(new, chosen, head.counter, raw, manifest, recovery, clock_ms(),
                          target)
    say("Restored. Every file matches the copy.")
    model = manifest.binding.get("embedding_model")
    dimensions = manifest.binding.get("embedding_dimensions")
    say(f"This store uses the embedding model {model} ({dimensions} dimensions); the service "
        "on this computer must use the same one.")
    say("The models with their keys, the daily caps and the icon are not in a copy: they follow "
        "what the service is started with on this computer.")
    say("The access token, the places with their 3D models, and the lists of connected tools, "
        "phones and past imports are not in a copy either.")
    say("This copy's age cannot be proved: if you expected a newer copy, check that this is "
        "the right one. What you forgot after it was made comes back with it: forget it again.")
    if not manifest.quiet:
        say("An Add was being saved when this copy was made; the service finishes it when it "
            "starts, which may call your models.")
    say(f"Next: start the service for {new} (quotemem serve --data-dir {in_shell(new)}, or "
        "quotemem setup).")
    if isinstance(main_user, str):
        say(f"The memories belong to the memory name {main_user}. Give that name when setup asks "
            "for one.")
    else:
        say("The service that made this copy kept several users apart. Do the same here, or their "
            "memories do not show: add --multi-user to quotemem serve, or put "
            "QUOTEMEM_MULTI_USER=1 in ~/.quotemem/service.env before quotemem setup.")
    if options.continue_copy:
        say("The cloud copy continues from this computer when the service starts; the other "
            "computer stops copying.")
    else:
        say(f"This computer does not take the copy over; the other computer keeps copying to "
            f"{chosen}.")
    return manifest


class _Restoring:
    """One database being restored and hashed in file order."""

    def __init__(self, stream: BinaryIO, size: int) -> None:
        self.stream = stream
        self.size = size
        self.digest = hashlib.sha256()
        self.hashed = 0
        self.early: set[int] = set()

    def write(self, offset: int, piece: bytes) -> None:
        self.stream.seek(offset)
        self.stream.write(piece)
        if offset != self.hashed:
            self.early.add(offset)
            return
        self.digest.update(piece)
        self.hashed += len(piece)

    def catch_up(self, replay: Callable[[int], bytes | None] | None = None) -> None:
        """Hash pieces that landed early, replaying repeated pieces from their source."""
        while self.hashed in self.early:
            self.early.discard(self.hashed)
            back = replay(self.hashed) if replay is not None else None
            if back is None:
                self.stream.seek(self.hashed)
                back = self.stream.read(CHUNK_BYTES)
            self.digest.update(back)
            self.hashed += len(back)


class _PackReader:
    """Keep one pack open, reopening at the requested member when a piece recurs."""

    def __init__(self, target: StorageTarget, keys: EpochKeys) -> None:
        self.target = target
        self.keys = keys
        self.index: PackIndex | None = None
        self.stream: Generator[tuple[str, bytes], None, None] | None = None
        self.position = 0

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def piece(self, index: PackIndex, position: int) -> bytes:
        if self.stream is None or index is not self.index or position < self.position:
            self.close()
            self.stream = copy_pieces(self.keys, (index,), self.target.get)
            self.index = index
            self.position = 0
        stream = islice(self.stream, position - self.position, None)
        _, piece = next(stream)
        self.position = position + 1
        if self.position == len(index.members):
            # Exhaust the decoder to check the stream end and padding.
            if next(stream, None) is not None:
                raise damaged("a pack holds more than its members")
            self.close()
        return piece


@dataclass(frozen=True)
class _PackSpan:
    index: PackIndex
    start: tuple[int, int]
    end: tuple[int, int]
    size: int


def _pack_order(indexes: list[PackIndex],
                places: dict[str, list[tuple[int, int]]]) -> list[PackIndex]:
    """Fit as many bytes as possible into nonoverlapping runs in file order.

    Write packs outside those runs first. A small pack from a sync can then fill gaps
    in a larger run, with read-back confined to pieces written ahead of that run.
    """
    spans: list[_PackSpan] = []
    for index in indexes:
        needed = [(places[chunk][0], size) for chunk, size in index.members if chunk in places]
        if needed and all(left[0] < right[0] for left, right in pairwise(needed)):
            spans.append(_PackSpan(index, needed[0][0], needed[-1][0],
                                   sum(size for _, size in needed)))
    spans.sort(key=lambda span: span.end)
    ends = [span.end for span in spans]
    # For each prefix, record the best byte count and where it came from.
    best = [0]
    previous: dict[int, int] = {}
    for count, span in enumerate(spans, 1):
        before = bisect_left(ends, span.start, hi=count - 1)
        size = best[before] + span.size
        if size > best[-1]:
            previous[count] = before
        best.append(max(best[-1], size))
    runs: list[PackIndex] = []
    count = len(spans)
    while count:
        if count in previous:
            runs.append(spans[count - 1].index)
            count = previous[count]
        else:
            count -= 1
    streamed = {index.pack_id for index in runs}
    return [index for index in indexes if index.pack_id not in streamed] + runs[::-1]


def _write_files(new: Path, workspace: Path, manifest: Manifest,
                 source: tuple[StorageTarget, EpochKeys, list[PackIndex]]) -> None:
    """Write and hash the database files, visiting the packs in order of first use."""
    target, keys, indexes = source
    # The manifest sorts paths for signing. Upload finds page groups in snapshot order.
    items = sorted(manifest.files, key=lambda item: COPIED_FILES.index(item.path))
    places: dict[str, list[tuple[int, int]]] = {}
    for number, item in enumerate(items):
        for position, chunk in enumerate(item.chunks):
            places.setdefault(chunk, []).append((number, position * CHUNK_BYTES))

    ordered = _pack_order(indexes, places)
    reader = _PackReader(target, keys)
    repeats: dict[tuple[int, int], tuple[PackIndex, int]] = {}
    zero_chunk = keys.chunk_id(bytes(CHUNK_BYTES))

    def replay(number: int, offset: int) -> bytes | None:
        source = repeats.pop((number, offset), None)
        if source is None:
            return None
        index, position = source
        # The original piece is verified with every other pack member. Free pages make
        # this full group common enough to reconstruct it without reopening its pack.
        if index.members[position][0] == zero_chunk:
            return bytes(CHUNK_BYTES)
        return reader.piece(index, position)

    staged: list[Path] = []
    with contextlib.ExitStack() as stack:
        stack.callback(reader.close)
        files: list[_Restoring] = []
        for item in items:
            path = new / item.path
            if path.parent != new and path.parent != workspace:
                ensure_private_directory(path.parent)
            staged.append(path.with_name(path.name + ".restoring"))
            descriptor = open_private_file(staged[-1], os.O_CREAT | os.O_EXCL | os.O_RDWR)
            stream = stack.enter_context(os.fdopen(descriptor, "w+b"))
            stream.truncate(item.size)
            files.append(_Restoring(stream, item.size))
        replay_for_file = [partial(replay, number) for number in range(len(items))]
        try:
            for index in ordered:
                for position, (chunk, _) in enumerate(index.members):
                    piece = reader.piece(index, position)
                    locations = places.pop(chunk, None)
                    if locations is not None:
                        for use, (number, offset) in enumerate(locations):
                            file = files[number]
                            file.write(offset, piece)
                            if use and offset in file.early:
                                repeats[number, offset] = (index, position)
                    del piece
                    if locations is not None:
                        for number in {number for number, _ in locations}:
                            files[number].catch_up(replay_for_file[number])
        except TargetUnavailable as error:
            raise _unread(error, target) from None
        except BlobMissing:
            raise CloudError("cloud_copy_incomplete") from None
        if places:
            raise damaged("a page group is in no pack")
        for item, file in zip(items, files, strict=True):
            file.stream.flush()
            if file.hashed != item.size or os.fstat(file.stream.fileno()).st_size != item.size \
                    or file.digest.hexdigest() != item.sha256:
                raise damaged(f"{Path(item.path).name} does not match the copy")
            os.fsync(file.stream.fileno())
    for item, path in zip(items, staged, strict=True):
        os.replace(path, new / item.path)


def _continuation(new: Path, chosen: Path | str, counter: int, raw: bytes, manifest: Manifest,
                  recovery: RecoveryKey, now: int, target: StorageTarget) -> None:
    """The cloud files of a restore that takes the copy over at the first start; the words
    certify the new device key, so the other computer accepts the takeover."""
    files = CloudFiles(new)
    files.prepare()
    try:
        epochs = [n for key in target.list("e/") if (n := key_epoch(key)) is not None]
    except TargetUnavailable as error:
        raise _unread(error, target) from None
    seed = os.urandom(32)
    device = DeviceKey(seed).public
    expected = hashlib.sha256(raw).hexdigest()
    keys = Keys(
        store_id=manifest.store_id, device_seed=seed, recovery_public=recovery.public,
        recovery_key_id=recovery.key_id, recovery_set_at_ms=now, epochs={},
        takeover={"head_sha256": expected, "counter": counter},
        recovery_signing_public=recovery.signing_public,
        certificates=[certificate(recovery, store_id=manifest.store_id, device=device)])
    files.write_keys(keys)
    files.write_settings(Settings(folder=str(chosen), mode="hourly", paused=False,
                                  enabled_at_ms=now, mount_point=os.path.ismount(chosen)))
    files.write_state(State(
        enabled=True, store_id=manifest.store_id, highest_counter=counter,
        highest_epoch=max([manifest.epoch, *(epoch for epoch in epochs
                                              if epoch <= manifest.epoch + EPOCH_SLACK)]),
        marks={scope: list(mark) for scope, mark in manifest.marks.items()}))
    if isinstance(target, RemoteTarget):
        try:
            target.call("claim", expected=expected, device=b64u(device))
        except TargetDenied:
            raise CloudError("cloud_takeover_conflict") from None
        except TargetUnavailable:
            # The recovery key can read the copy even if the claim failed.
            try:
                current = RemoteTarget(target.server, keys).read_head()
            except (TargetUnavailable, BlobMissing, TargetFull):
                raise CloudError("cloud_folder_unavailable", (
                    "Could not confirm the takeover. The previous computer may have lost "
                    "access. Check the connection and run the restore again.")) from None
            if current != raw:
                raise CloudError("cloud_takeover_conflict", (
                    "The copy changed during the restore. Check which computer should keep "
                    "the copy before restoring again.")) from None
