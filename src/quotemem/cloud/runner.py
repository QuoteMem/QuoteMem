"""One run of the cloud copy against its target, on the scheduler thread.

Every run begins by reading the head and classifying it:

- this device's current head, or none (no copy yet, or after this device's own purge);
- this device's head with a counter above the one it recorded (its own commit whose state
  write was lost): adopted when the epoch key is still held, else a rotation is due;
- this device's head with a lower counter (an older disk put back, or tampering): never
  current; it is purged first, since it may hold what was forgotten since, then copied
  again under a new epoch;
- another device's head of this store with a higher counter whose manifest carries a
  certificate of the recovery signing key: another computer restored the copy with the
  words and keeps it (`replaced`); this device stops and touches nothing;
- the head a restore with continuation expects (a takeover), or another head then
  (``cloud_takeover_conflict``);
- anything else: ``cloud_folder_foreign`` or ``cloud_copy_damaged``, and nothing is written,
  except that a privacy purge and a turn-off still delete the epochs this device can prove
  are its own (`Runner.owned_epochs`), leaving the head as it is.

Then recovery, only over this device's own head or none: every epoch waiting in
``pending_delete`` other than the head's is purged; a rotation whose epoch is not the
head's was abandoned (its epoch is purged and a fresh rotation is due); an epoch key with
no record goes too. A purge lists the epoch's prefix, deletes every file under it, removes
its directories, then deletes its key.

The work itself:

- a sync copies the store into the head's epoch: only page groups no pack of the epoch
  holds go up, in new packs (``packs``), then a new manifest is written, the head swapped
  and the epoch's unreferenced blobs deleted. Packs keep the superseded groups they hold
  until no group of theirs is needed or `fold_choice` rewrites them;
- a new-epoch copy (the first copy, a rotation, a takeover, a new copy after a purge)
  uploads everything under a new epoch key, in full packs, records every older epoch in
  ``pending_delete`` before the head swap, swaps the head and purges them;
- a purge-only rotation (paused, no room for both copies, a privacy wait over an hour, an
  older copy) records ``pending_delete``, swaps the head to nothing, then purges.

A change of the privacy marks while chunks upload cancels the run at the next piece; so
do a pause, a turn-off and the end of the shutdown budget.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from dataclasses import dataclass
from itertools import batched
from typing import TYPE_CHECKING, Any, Final

from quotemem.cloud.crypto import (
    CHUNK_BYTES,
    MAX_BLOB_BYTES,
    PACK_BYTES,
    DeviceKey,
    EpochKeys,
    SealBroken,
)
from quotemem.cloud.formats import (
    CHUNK_KEY,
    INDEX_CHUNKS,
    MAX_EPOCH,
    PACK_KEY,
    CloudError,
    CopyFile,
    Head,
    Manifest,
    check_manifest,
    chunk_key,
    epoch_prefix,
    key_epoch,
    manifest_body,
    manifest_key,
    marker,
    marker_store,
    open_manifest,
    opens_with,
    pack_key,
    read_head,
    write_head,
    write_manifest,
)
from quotemem.cloud.packs import MAX_MEMBERS, BuiltPack, Packer, PackIndex, open_index
from quotemem.cloud.snapshot import Snapshot, Waiting
from quotemem.cloud.state import CopyInfo, HeadRef, Rotation
from quotemem.cloud.target import BlobMissing, StorageTarget, TargetFull, TargetUnavailable

if TYPE_CHECKING:
    from quotemem.cloud.service import CloudService

SPACE_MARGIN: Final = 16 * 1_048_576
MARKS_EVERY_MS: Final = 5_000
PRIVACY_WAIT_MS: Final = 3_600_000
"""How long a copy waits for a forget or its cleanup before the attention, and before a
rotation purges the older copy first."""
MAX_RECEIPT_USERS: Final = 20
EPOCH_SLACK: Final = 1_000
"""How far above the epochs this device knows a listed epoch may be and still raise the next
epoch's number (an epoch whose record a lost state write took). A higher one was written by
someone else: it is purged with the older epochs and never numbers a new one."""
MAX_SMALL_PACKS: Final = 16
"""How many packs under half a full pack an epoch may hold before a sync folds them."""


@dataclass(frozen=True)
class Stored:
    """What an epoch already holds: its listed keys, the ids of its loose chunks (large
    files' chunk lists and packs' member lists) and the member lists of its packs."""

    listed: frozenset[str]
    loose: frozenset[str]
    packs: dict[str, PackIndex]


EMPTY: Final = Stored(frozenset(), frozenset(), {})


def fold_choice(packs: dict[str, PackIndex], needed: set[str]) -> set[str]:
    """The packs a sync rewrites: none until the packs' dead space (pieces no file needs any
    more, counted at their share of each pack's size) passes a quarter of the copy (at least
    one full pack), or until more than `MAX_SMALL_PACKS` small packs are kept. Then every
    small or mostly dead pack is folded, and the packs with the most dead space after them,
    until the dead space left is under half that limit.

    Args:
        packs: The epoch's packs that still hold a needed piece.
        needed: The ids of every piece of the new snapshot.
    """
    dead: dict[str, int] = {}
    sparse: set[str] = set()
    for pack, index in packs.items():
        raw = index.raw_bytes
        alive = sum(length for chunk, length in index.members if chunk in needed)
        dead[pack] = index.size * (raw - alive) // raw
        if 2 * alive < raw:
            sparse.add(pack)
    small = {pack for pack, index in packs.items() if index.size < PACK_BYTES // 2}
    limit = max(PACK_BYTES, sum(index.size for index in packs.values()) // 4)
    if sum(dead.values()) <= limit and len(small) <= MAX_SMALL_PACKS:
        return set()
    fold = small | sparse
    remaining = sum(size for pack, size in dead.items() if pack not in fold)
    for pack in sorted(set(packs) - fold, key=lambda name: (-dead[name], name)):
        if remaining <= limit // 2:
            break
        fold.add(pack)
        remaining -= dead[pack]
    return fold


def generation_keys(epoch: int, manifest: str, files: list[CopyFile],
                    packs: list[str]) -> set[str]:
    """Every blob a generation needs (as `formats.Manifest.blob_keys`)."""
    keys = {manifest, *(chunk_key(epoch, index) for item in files for index in item.indexes)}
    for pack in packs:
        keys.update((chunk_key(epoch, pack), pack_key(epoch, pack)))
    return keys


class Cancelled(Exception):
    """The run stops at a piece boundary: a pause, a turn-off or the shutdown budget."""


class PrivacyChanged(Exception):
    """The privacy marks moved while the run copied."""


class EpochsExhausted(Exception):
    """No epoch number is left below `formats.MAX_EPOCH`."""


class Waited(Exception):
    """The store is not quiet; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Seen:
    """The head read at a run's start and what it is to this device."""

    raw: bytes | None
    head: Head | None
    kind: str


def moved(current: dict[str, tuple[int, int, int]], recorded: dict[str, list[int]]) -> list[str]:
    """The scopes whose marks differ from the recorded ones (a new scope counts once any of
    its marks is above zero, and a recorded scope that is gone counts too)."""
    found: list[str] = []
    for scope, mark in sorted(current.items()):
        known = recorded.get(scope)
        if (known is None and any(mark)) or (known is not None and tuple(known) != mark):
            found.append(scope)
    found.extend(sorted(scope for scope, known in recorded.items()
                        if scope not in current and any(known)))
    return found


def receipt_kind(current: dict[str, tuple[int, int, int]], recorded: dict[str, list[int]],
                 scopes: list[str]) -> str:
    """``delete_user`` when a consent epoch moved, ``forget`` for any other mark, else
    ``compact`` (only the compaction time moved)."""
    if not scopes:
        return "compact"
    for scope in scopes:
        known = recorded.get(scope) or [0, 0, 0]
        if current.get(scope, (0, 0, 0))[2] != known[2]:
            return "delete_user"
    return "forget"


class Runner:
    """One run; the service's lock guards its state, never across target input or output."""

    def __init__(self, service: CloudService, target: StorageTarget, kind: str) -> None:
        self.service = service
        self.target = target
        self.kind = kind
        self.uploaded_bytes = 0
        self.uploaded_chunks = 0
        self._marks_read_ms = 0

    # Shared helpers --------------------------------------------------------------------
    @property
    def device(self) -> DeviceKey:
        keys = self.service.keys
        assert keys is not None
        return DeviceKey(keys.device_seed)

    def _now(self) -> int:
        return self.service.clock_ms()

    def _save(self) -> None:
        self.service.save_state()

    def _check(self, snapshot_marks: dict[str, tuple[int, int, int]] | None = None,
               compacted: int | None = None, scrubbed: int = 0, *,
               force: bool = False) -> None:
        """Stop at a piece boundary for a cancel, or for privacy marks that moved."""
        self.service.check_cancel()
        if snapshot_marks is None:
            return
        now = self._now()
        if not force and now - self._marks_read_ms < MARKS_EVERY_MS:
            return
        self._marks_read_ms = now
        current = self.service.read_marks()
        if current is None:
            return
        scopes, at, count = current
        if moved(scopes, {scope: list(mark) for scope, mark in snapshot_marks.items()}) \
                or at != compacted or count != scrubbed:
            raise PrivacyChanged()

    def _epoch_keys(self, epoch: int) -> EpochKeys:
        keys = self.service.keys
        assert keys is not None
        return EpochKeys.derive(keys.epochs[epoch], store_id=keys.store_id, epoch=epoch)

    def listed_epochs(self) -> set[int]:
        return {epoch for key in self.target.list("e/") if (epoch := key_epoch(key)) is not None}

    # Head ------------------------------------------------------------------------------
    def see(self) -> Seen:
        """Read and classify the head."""
        service = self.service
        keys, state = service.keys, service.state
        assert keys is not None and state is not None
        raw = self.target.read_head()
        if raw is None:
            if keys.takeover is not None:
                return Seen(None, None, "missing")
            return Seen(None, None, "none" if state.head is None else "missing")
        try:
            head = read_head(raw)
        except CloudError:
            return Seen(raw, None, "damaged")
        if head.store_id != keys.store_id:
            return Seen(raw, head, "foreign")
        if keys.takeover is not None:
            if head.sha256 == keys.takeover.get("head_sha256"):
                return Seen(raw, head, "takeover")
            if head.device != self.device.public:
                return Seen(raw, head, "conflict")
        if head.device != self.device.public:
            return Seen(raw, head, "replaced" if head.counter > state.highest_counter
                        and self._certified(head) else "foreign")
        if head.counter > state.highest_counter:
            return Seen(raw, head, "adopt" if head.epoch in keys.epochs else "unkeyed")
        if head.counter < state.highest_counter or (
                state.head is not None and head.sha256 != state.head.sha256):
            return Seen(raw, head, "older")
        return Seen(raw, head, "current")

    def _certified(self, head: Head) -> bool:
        """Whether another device's head is backed by a manifest that carries a certificate
        of this copy's recovery signing key: only a restore with the words takes over."""
        keys = self.service.keys
        assert keys is not None
        try:
            signed = check_manifest(self.target.get(head.manifest), head)
        except (CloudError, BlobMissing):
            return False
        return signed.certifies(keys.recovery_signing_public)

    def owned_epochs(self) -> list[int]:
        """The listed epochs this device holds a key for and that provably are its own (a
        manifest's body or a chunk opens with that key): what it may purge when the head
        cannot be trusted."""
        keys = self.service.keys
        assert keys is not None
        owned: list[int] = []
        for epoch in sorted(self.listed_epochs() & set(keys.epochs)):
            listed = list(self.target.list(epoch_prefix(epoch)))
            manifest = next((key for key in listed if "/m/" in key), None)
            chunk = next((key for key in listed if "/c/" in key), None)
            pack = next((key for key in listed if "/p/" in key), None)
            try:
                if manifest is not None:
                    mine = opens_with(self.target.get(manifest), keys.epochs[epoch],
                                      store_id=keys.store_id, epoch=epoch)
                elif chunk is not None:
                    self._epoch_keys(epoch).open_chunk(chunk.rsplit("/", 1)[1],
                                                       self.target.get(chunk))
                    mine = True
                elif pack is not None:
                    self._epoch_keys(epoch).open_pack(pack.rsplit("/", 1)[1],
                                                      self.target.get(pack))
                    mine = True
                else:
                    mine = False
            except (CloudError, BlobMissing, SealBroken):
                mine = False
            if mine:
                owned.append(epoch)
        return owned

    def purge_owned(self, *, receipt: dict[str, Any] | None) -> list[int]:
        """Purge this device's own epochs (`owned_epochs`) without touching the head; the
        copy it pointed at is gone from this device's records."""
        service = self.service
        epochs = self.owned_epochs()
        with service.lock:
            state = service.state
            assert state is not None
            state.pending_delete = sorted(set(state.pending_delete) | set(epochs))
            if receipt is not None and epochs:
                receipt["from_epochs"] = epochs
                state.receipt(receipt)
            self._save()
        for epoch in epochs:
            self.purge_epoch(epoch)
        with service.lock:
            keys = service.keys
            assert keys is not None
            if state.head is not None and state.head.epoch not in keys.epochs:
                state.head = None
                state.copy = None
            self._save()
        return epochs

    def adopt(self, seen: Seen) -> None:
        """Take this device's own newer head into the state (its state write was lost)."""
        head = seen.head
        assert head is not None
        signed = check_manifest(self.target.get(head.manifest), head)
        with self.service.lock:
            state = self.service.state
            assert state is not None
            state.head = HeadRef(head.epoch, head.generation, head.counter, head.sha256,
                                 head.manifest, signed.recovery_key_id)
            state.highest_counter = max(state.highest_counter, head.counter)
            state.highest_epoch = max(state.highest_epoch, head.epoch)
            self._save()

    # Recovery and purge ----------------------------------------------------------------
    def recover(self, head: Head | None) -> None:
        """Purge what an earlier run left: pending deletions, an abandoned rotation's epoch
        and keys without a record. Only over this device's own head or none."""
        service = self.service
        with service.lock:
            state, keys = service.state, service.keys
            assert state is not None and keys is not None
            current = None if head is None else head.epoch
            rotation = state.rotation
            if rotation is not None and rotation.to is not None and rotation.to == current:
                # Its head swap committed; only its purge was left.
                state.rotation = rotation = None
            elif rotation is not None and rotation.to is not None:
                if rotation.to not in state.pending_delete:
                    state.pending_delete.append(rotation.to)
                rotation.to = None
            recorded = {current, None if rotation is None else rotation.to,
                        *state.pending_delete}
            for epoch in keys.epochs:
                if epoch not in recorded:
                    state.pending_delete.append(epoch)
            self._save()
        self.purge_pending(current)

    def purge_pending(self, head_epoch: int | None) -> None:
        """Purge every epoch of ``pending_delete`` that is not the head's."""
        state = self.service.state
        assert state is not None
        for epoch in sorted(set(state.pending_delete)):
            if epoch == head_epoch:
                with self.service.lock:
                    state.pending_delete = [item for item in state.pending_delete
                                            if item != epoch]
                    self._save()
                continue
            self.purge_epoch(epoch)

    def purge_epoch(self, epoch: int) -> None:
        """Delete every blob of one epoch, its directories and its key; stamp receipts."""
        self.service.set_phase("purge")
        prefix = epoch_prefix(epoch)
        for key in list(self.target.list(prefix)):
            self.service.check_cancel(privacy=True)
            self.target.delete(key)
        self.target.remove_prefix_dirs(prefix)
        service = self.service
        with service.lock:
            state, keys = service.state, service.keys
            assert state is not None and keys is not None
            if keys.epochs.pop(epoch, None) is not None:
                service.save_keys()
            state.pending_delete = [item for item in state.pending_delete if item != epoch]
            now = self._now()
            for receipt in state.receipts:
                if receipt.get("purged_at_ms") is None and epoch in receipt.get(
                        "from_epochs", []) and not set(receipt["from_epochs"]) & set(
                        state.pending_delete):
                    receipt["purged_at_ms"] = now
            self._save()

    def purge_all(self, expected: bytes | None, *, receipt: dict[str, Any] | None) -> None:
        """A purge-only rotation: every epoch listed goes to ``pending_delete`` first, the head
        is swapped to nothing, then each epoch is purged."""
        service = self.service
        epochs = self.listed_epochs()
        with service.lock:
            state = service.state
            assert state is not None
            if state.head is not None:
                epochs.add(state.head.epoch)
            state.pending_delete = sorted(set(state.pending_delete) | epochs)
            if receipt is not None and epochs:
                receipt["from_epochs"] = sorted(epochs)
                state.receipt(receipt)
            self._save()
        if expected is not None and not self.target.cas_head(expected, None):
            raise CloudError("cloud_folder_foreign")
        with service.lock:
            state = service.state
            assert state is not None
            state.head = None
            state.copy = None
            self._save()
        self.purge_pending(None)

    # Copy ------------------------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        """A snapshot at a quiet point, or `Waited` (the service handles a long privacy
        wait)."""
        service = self.service
        service.set_phase("snapshot")
        taken = service.take_snapshot()
        if isinstance(taken, Waiting):
            raise Waited(taken.reason)
        return taken

    def stored(self, epoch: int, listed: set[str]) -> Stored:
        """What the epoch holds: its loose chunks, and every pack whose member list is
        listed beside it and opens (a pack without one is garbage of an interrupted run)."""
        keys = self._epoch_keys(epoch)
        loose = frozenset(found.group(3) for key in listed
                          if (found := CHUNK_KEY.fullmatch(key)) is not None)
        packs: dict[str, PackIndex] = {}
        for key in sorted(listed):
            found = PACK_KEY.fullmatch(key)
            if found is None or found.group(3) not in loose:
                continue
            try:
                packs[found.group(3)] = open_index(keys, found.group(3), self.target.get)
            except (SealBroken, BlobMissing, CloudError):
                continue
        return Stored(frozenset(listed), loose, packs)

    def upload(self, snapshot: Snapshot, epoch: int,
               stored: Stored) -> tuple[list[CopyFile], list[str]]:
        """Upload what the epoch lacks and map each staged file; the generation's packs.

        Large files' chunk lists go up as loose chunks. Every page group no kept pack holds
        goes into new packs, in file order, together with the live groups of the packs
        `fold_choice` rewrites; packs that no longer hold a needed group are dropped.
        """
        service = self.service
        keys = self._epoch_keys(epoch)
        files: list[CopyFile] = []
        first: dict[str, tuple[int, int, int]] = {}
        lists: dict[str, bytes] = {}
        for number, item in enumerate(snapshot.files):
            chunks: list[str] = []
            offset = 0
            with item.staged.open("rb") as stream:
                while piece := stream.read(CHUNK_BYTES):
                    service.check_cancel()
                    chunk = keys.chunk_id(piece)
                    chunks.append(chunk)
                    first.setdefault(chunk, (number, offset, len(piece)))
                    offset += len(piece)
            indexes: list[str] = []
            if len(chunks) > INDEX_CHUNKS:
                for group in batched(chunks, INDEX_CHUNKS):
                    packed = bytes.fromhex("".join(group))
                    index = keys.chunk_id(packed)
                    indexes.append(index)
                    if index not in stored.loose:
                        lists[index] = packed
            files.append(CopyFile(item.path, item.size, item.sha256, tuple(chunks),
                                  tuple(indexes)))
        kept = {pack: index for pack, index in stored.packs.items()
                if any(chunk in first for chunk, _ in index.members)}
        fold = fold_choice(kept, set(first))
        held = {chunk for pack, index in kept.items() if pack not in fold
                for chunk, _ in index.members}
        missing = [chunk for chunk in first if chunk not in held]
        total = sum(first[chunk][2] for chunk in missing) + sum(map(len, lists.values()))
        packs_at_most = total // (PACK_BYTES // 2) + len(missing) // MAX_MEMBERS + 1
        needed = total + total // 64 + PACK_BYTES + SPACE_MARGIN \
            + (len(lists) + packs_at_most) * MAX_BLOB_BYTES
        free = self.target.info().free_bytes
        if free is not None and free < needed:
            raise TargetFull(f"needed {needed}, free {free}")
        service.set_phase("upload", 0, total)
        done = 0

        def uploaded(length: int) -> None:
            nonlocal done
            done += length
            self.uploaded_bytes += length
            self.uploaded_chunks += 1
            service.set_phase("upload", done, total)

        for chunk, packed in lists.items():
            self._check(snapshot.marks, snapshot.compacted_at_ms, snapshot.scrubbed)
            self.target.put(chunk_key(epoch, chunk), keys.seal_chunk(chunk, packed))
            uploaded(len(packed))
        new: list[str] = []

        def put_pack(built: BuiltPack | None) -> None:
            if built is None:
                return
            self._check(snapshot.marks, snapshot.compacted_at_ms, snapshot.scrubbed)
            pack = built.index.pack_id
            # The pack first: a member list is listed only beside a whole pack.
            self.target.put(pack_key(epoch, pack), keys.seal_pack(pack, built.plaintext))
            self.target.put(chunk_key(epoch, pack), keys.seal_chunk(pack, built.members_plain))
            new.append(pack)

        packer = Packer(keys)
        with contextlib.ExitStack() as stack:
            streams = [stack.enter_context(item.staged.open("rb")) for item in snapshot.files]
            for chunk in missing:
                self._check(snapshot.marks, snapshot.compacted_at_ms, snapshot.scrubbed)
                number, offset, length = first[chunk]
                streams[number].seek(offset)
                put_pack(packer.add(chunk, streams[number].read(length)))
                uploaded(length)
        put_pack(packer.finish())
        return files, sorted({*(set(kept) - fold), *new})

    def commit(self, snapshot: Snapshot, files: list[CopyFile], packs: list[str], *, epoch: int,
               generation: int, expected: bytes | None) -> Head:
        """Write the manifest and swap the head; record the copy."""
        service = self.service
        self._check(snapshot.marks, snapshot.compacted_at_ms, snapshot.scrubbed, force=True)
        service.set_phase("commit")
        keys, state = service.keys, service.state
        assert keys is not None and state is not None
        head_counter = 0 if state.head is None else state.head.counter
        counter = max(head_counter, state.highest_counter) + 1
        body = manifest_body(
            created_at_ms=snapshot.taken_at_ms, commit_seq=snapshot.commit_seq,
            compacted_at_ms=snapshot.compacted_at_ms, quiet=snapshot.quiet,
            binding=snapshot.binding, marks=snapshot.marks, files=files,
            identity=snapshot.identity, packs=packs)
        manifest = write_manifest(
            self.device, epoch_key=keys.epochs[epoch], store_id=keys.store_id, epoch=epoch,
            generation=generation, counter=counter, release=service.release,
            recovery_public=keys.recovery_public, body=body, certificates=keys.certificates)
        self.target.put(manifest_key(epoch, counter), manifest)
        now = self._now()
        new = write_head(self.device, store_id=keys.store_id, epoch=epoch,
                         generation=generation, counter=counter, manifest=manifest,
                         written_at_ms=now)
        if not self.target.cas_head(expected, new):
            raise CloudError("cloud_folder_foreign",
                             "The folder's copy changed while this computer copied")
        head = read_head(new)
        with service.lock:
            if state.head is None or state.head.epoch != epoch:
                state.epoch_since_ms = now
            state.head = HeadRef(epoch, generation, counter, head.sha256, head.manifest,
                                 keys.recovery_key_id)
            state.highest_counter = max(state.highest_counter, counter)
            state.highest_epoch = max(state.highest_epoch, epoch)
            state.copy = CopyInfo(snapshot.bytes, snapshot.taken_at_ms, snapshot.quiet,
                                  snapshot.commit_seq, snapshot.fingerprint,
                                  snapshot.compacted_at_ms, snapshot.scrubbed,
                                  list(snapshot.repair_files))
            state.marks = {scope: list(mark) for scope, mark in snapshot.marks.items()}
            state.last_success_ms = now
            state.first_copy = False
            state.failures = 0
            state.retry_at_ms = None
            state.privacy_wait_since_ms = None
            if keys.takeover is not None:
                keys.takeover = None
                service.save_keys()
            self._save()
        return head

    def sync(self, seen: Seen) -> None:
        """Copy into the head's epoch (only what changed)."""
        service = self.service
        head = seen.head
        state, keys = service.state, service.keys
        assert head is not None and state is not None and keys is not None
        if head.epoch not in keys.epochs:
            service.rotation_due("forget", [])
            return
        listed = set(self.target.list(epoch_prefix(head.epoch)))
        stored = self.stored(head.epoch, listed)
        if state.copy is not None \
                and service.current_fingerprint() == state.copy.fingerprint \
                and self._intact(head, stored):
            return
        snapshot = self.snapshot()
        try:
            if service.privacy_moved(snapshot.marks, snapshot.compacted_at_ms,
                                     snapshot.scrubbed):
                # A forget finished between the tick's look at the marks and the snapshot.
                rotation = state.rotation
                assert rotation is not None
                self.new_epoch(snapshot, seen.raw, receipt=new_receipt(
                    rotation.reason, rotation.users, self._now()))
                return
            files, packs = self.upload(snapshot, head.epoch, stored)
            new = self.commit(snapshot, files, packs, epoch=head.epoch,
                              generation=head.generation + 1, expected=seen.raw)
        finally:
            service.files.clear_staging()
        # Superseded manifests, chunk lists and packs that no longer hold a needed group (or
        # that this sync folded into new ones) go.
        for key in sorted(listed - generation_keys(head.epoch, new.manifest, files, packs)):
            self.target.delete(key)

    def _intact(self, head: Head, stored: Stored) -> bool:
        """Whether the head's generation is whole in the folder (an unchanged store then
        uploads nothing): what it does not need goes, and True. False sends the sync on to a
        snapshot, which uploads whatever is missing."""
        keys = self.service.keys
        assert keys is not None
        signed = check_manifest(self.target.get(head.manifest), head)
        try:
            copied: Manifest = open_manifest(signed, keys.epochs[head.epoch], self.target.get)
        except BlobMissing:
            return False  # The snapshot rebuilds a missing chunk list like a missing pack.
        referenced = copied.blob_keys()
        if not referenced <= stored.listed or not set(copied.packs) <= set(stored.packs):
            return False
        held = {chunk for pack in copied.packs for chunk, _ in stored.packs[pack].members}
        if not copied.data_chunks() <= held:
            return False
        for key in sorted(stored.listed - referenced):
            self.target.delete(key)
        return True

    def next_epoch(self) -> int:
        """A new epoch number: above every epoch this device knows and every listed epoch
        within `EPOCH_SLACK` of them, and not listed itself.

        Raises:
            EpochsExhausted: When that number would not fit a blob key.
        """
        service = self.service
        state, keys = service.state, service.keys
        assert state is not None and keys is not None
        listed = self.listed_epochs()
        head = 0 if state.head is None else state.head.epoch
        known = max([head, state.highest_epoch, *keys.epochs, 0])
        epoch = max([known, *(item for item in listed if item <= known + EPOCH_SLACK)]) + 1
        while epoch in listed:
            epoch += 1
        if epoch > MAX_EPOCH:
            raise EpochsExhausted()
        return epoch

    def new_epoch(self, snapshot: Snapshot, expected: bytes | None, *,
                  receipt: dict[str, Any] | None) -> None:
        """Copy everything under a new epoch, swap the head, purge every older epoch."""
        service = self.service
        state, keys = service.state, service.keys
        assert state is not None and keys is not None
        epoch = self.next_epoch()
        with service.lock:
            if state.rotation is None:
                state.rotation = Rotation(self.kind, [], self._now())
            state.rotation.to = epoch
            state.highest_epoch = max(state.highest_epoch, epoch)
            self._save()
            keys.epochs[epoch] = os.urandom(32)
            service.save_keys()
        files, packs = self.upload(snapshot, epoch, EMPTY)
        older = self.listed_epochs() - {epoch}
        if state.head is not None:
            older.add(state.head.epoch)
        with service.lock:
            state.pending_delete = sorted(set(state.pending_delete) | older)
            self._save()
        self.commit(snapshot, files, packs, epoch=epoch, generation=1, expected=expected)
        if receipt is not None:
            with service.lock:
                receipt.update(from_epochs=sorted(set(receipt.get("from_epochs", [])) | older),
                               to_epoch=epoch,
                               purged_at_ms=None if older else self._now())
                state.receipt(receipt)
                self._save()
        self.purge_pending(epoch)
        with service.lock:
            state.rotation = None
            self._save()

    def ensure_root(self) -> None:
        """Create the copy root and its marker (the first copy and a new copy only)."""
        service = self.service
        keys, state = service.keys, service.state
        assert keys is not None and state is not None
        found = self.target.read_marker() if self.target.available() else None
        if found is None:
            if service.unmounted():
                raise TargetUnavailable("The chosen folder is an empty mount point")
            self.target.write_marker(marker(keys.store_id, self._now()))
        elif marker_store(found) != keys.store_id:
            raise CloudError("cloud_folder_foreign")
        if state.root_at_ms is None:
            with service.lock:
                state.root_at_ms = self._now()
                self._save()


def new_receipt(kind: str, users: list[str], at_ms: int, *, no_room: bool = False,
                ) -> dict[str, Any]:
    """A receipt; its epochs are filled in as the rotation proceeds."""
    return {"id": secrets.token_hex(8), "kind": kind, "at_ms": at_ms,
            "users": users[:MAX_RECEIPT_USERS], "from_epochs": [], "to_epoch": None,
            "purged_at_ms": None, "no_room": no_room}
