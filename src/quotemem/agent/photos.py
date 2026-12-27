"""Subject photos: one encrypted picture per subject, kept beside the store, never in it.

A user may attach a photo to a subject of type ``user``, ``person`` or ``pet``
(`PHOTO_TYPES`). Photos and the 3D models made from them never enter memory.db or
``workspace/``: they live in ``<data dir>/console/photos.sqlite3`` (`PHOTOS_FILE`), out of
the Writer and the forget machinery, read and written only by the console's routes.

**At rest.** Every photo has its own random 256-bit data key. The data key is sealed
(AES-256-GCM) under a key derived with HKDF-SHA256 from the store's key file
(``workspace/tenant.key``, label ``quotemem subject photos v1``), the same method the
secret registry uses, and only the sealed form is written. Each part (the picture, its
thumbnail, a model) is AES-256-GCM under the data key, bound to the user, the
photo and the part. The parts are kept in the same file as their keys, so the cloud copy
carries them with it. The file is SQLite with ``secure_delete`` on, mode 600 in a private
directory. A durable transaction zeroes the removed keys and links, then syncs the
removal of the private rollback journal. Separate recoverable transactions reclaim
the encrypted parts after the keys are gone. If the file fails its checks the service sets
it aside, starts an empty album and warns the user. A busy file is retried in place.
Every shred counts one in ``meta.shred_seq``, which the cloud copy reads
with the store's own deletion count (`shred_seq`): a copy taken before a photo was removed
is replaced, as after a forget.

**What may be stored.** The service checks the picture's bytes and strips its metadata
(``agent.photo_media``): JPEG, PNG or WebP of at most 4 MiB, 256 to 4096 pixels a side, and a
JPEG or WebP thumbnail of at most 32 KiB and 256 pixels. At most `MAX_PHOTOS` photos per data
folder. A subject must be live (``AgentStore.live_subjects``: the user, or an entity that a
memory no forget took names) and of an allowed type, read at the upload.

**Consent.** A user's first photo needs the one-time notice acknowledged
(``notice_acknowledged``), recorded per user with its time and `NOTICE_VERSION`; a photo of
a person who is not the user needs ``permission_confirmed`` on every upload, and the
confirmation is recorded with the photo, with its time and the notice's version. A rebuild
never carries a notice or a person's permission: both are asked again in the new folder
(`confirm_permission`).

**Forgetting.** A photo belongs to a subject only while the subject is live. `settle`
compares the user's forget mark (``forget_mark``) and the store's change count
(``change_seq``) with those it last settled at; when either differs it reads the live
subjects and shreds the photo, model and jobs of every subject that is no longer live,
whatever made it so (a forget, or an Add that superseded the last memory naming it). When a
forget leaves a subject live but took a memory that named it or quoted a message about it,
the photo is kept and marked ``ask_remove``: the console asks once whether to remove it too.
The gateway settles a user right after every forget confirmation, repair and in-chat
forget; the service settles every user every 30 seconds (`sweep`), so a forget that
completed in the background or before a restart is covered. The serving reads (`listing`,
`picture`) read the live subjects and settle at them, so a photo they would not serve is
shredded in the same call, and they serve nothing until the settled mark is the current
one; while a forget is unfinished the store refuses the live read (``index_rebuilding``)
and they serve nothing. Deleting a user shreds all of the user's photos (`delete_user`)
inside the store's deletion.

**Rebuild and copies.** A photo is carried by its subject's stable key: the subject's type
and a digest of each original message its memories quote (``api.subject_reads``), which a
rebuild replays with the same ids. ``agent.photo_transfer`` writes them into an export and
`adopt` attaches them to the live subjects of the rebuilt store that match strongly and
mutually (`_assign`); one with no such match, or whose subject a forget took, is dropped.
An export carries only the photos of users settled at the forget marks and the change count
read with the store (`records`); the cloud copy, made while the store moves on, those settled
at these marks and at that count or a later one (`prune_copy`).

Nothing here logs or returns a name, a memory or a picture's bytes outside the serving
reads: receipts carry ids, revisions and sizes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import struct
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum, auto
from itertools import pairwise
from typing import TYPE_CHECKING, Final, Literal, Protocol, Self, cast

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, model_validator

from quotemem.agent.attachments import (
    PERSON_TYPE,
    AttachmentAction,
    AttachmentRecord,
    Attachments,
    Fate,
    MediaMove,
    PassageIndex,
    PhotoChange,
    TagKey,
    attachment_links,
    binding_prefix,
    changes,
    move_prefix,
    passage_index,
    refresh,
)
from quotemem.agent.media_vault import (
    ATTACHMENT_KIND,
    MAX_PHOTO_BYTES,
    MAX_PHOTO_SIDE,
    MAX_THUMB_BYTES,
    MAX_THUMB_SIDE,
    MIN_PHOTO_SIDE,
    NOTICE_VERSION,
    PHOTOS_FILE,
    PORTRAIT_KIND,
    SEAL_LABEL,
    SHOWN_STATE,
    USER_SUBJECT,
    PhotoError,
    PhotoKey,
    bump,
    count_shred,
    images,
    mark_text,
    noticed,
    prune_copy,
    shred,
    shred_seq,
)
from quotemem.agent.photo_debt import PhotoDebt
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError

if TYPE_CHECKING:
    from quotemem.api.moment_reads import LiveMoments
    from quotemem.api.subject_reads import LiveSubject

__all__ = [
    "AttachmentRecord", "FigureRecord", "MergeRequests", "VaultRecord",
    "MAX_MODEL_BYTES", "MAX_MODELS_BYTES", "MAX_PHOTOS", "MAX_PHOTO_BYTES", "MAX_PHOTO_SIDE",
    "MAX_THUMB_BYTES", "MAX_THUMB_SIDE", "MIN_PHOTO_SIDE", "NOTICE_VERSION", "PHOTOS_FILE",
    "PHOTO_TYPES", "RIG_KINDS", "SEAL_LABEL", "USER_SUBJECT", "ModelRecord", "PhotoError",
    "PhotoRecord", "PhotoStore", "SubjectPhotos", "check_glb", "mark_text", "prune_copy",
    "shred_seq",
]

PHOTO_TYPES: Final[Mapping[str, bool]] = {"user": False, "person": True, "pet": False}
"""The subject types that may have a photo, each with whether every upload of one needs the
confirmation that the person allowed it (a person who is not the user)."""
MAX_PHOTOS: Final = 500
MAX_MODEL_BYTES: Final = 40 * 1_048_576
MAX_MODELS_BYTES: Final = 2 * 1_073_741_824
RIG_KINDS: Final[Mapping[str, str]] = {
    "humanoid": "a two-legged skeleton", "quadruped": "a four-legged skeleton",
    "none": "no skeleton"}
"""The skeletons a generated model may have."""
_PICTURE: Final = "img"
_THUMB: Final = "thumb"
_MODEL: Final = "glb"


class FigureLook(StrEnum):
    """Console looks with selectable figures."""

    ISLES = auto()
    PIXEL = auto()
    REAL = auto()


# Separate numbers preserve the subject kind through a rename or a store rebuild.
_PET_FIRST: Final = 64
_PET_COUNTS: Final = {FigureLook.REAL: 2, FigureLook.ISLES: 5, FigureLook.PIXEL: 3}


def _figure_type(number: int) -> Literal["person", "pet"]:
    return "pet" if number >= _PET_FIRST else "person"


def _valid_figure(pet: bool, look: FigureLook, number: int) -> bool:
    if pet:
        return _PET_FIRST <= number < _PET_FIRST + _PET_COUNTS[look]
    return 0 <= number < _PET_FIRST


class FigureRecord(BaseModel):
    """One pick in the sealed sidecar. Line order preserves write order across a rebuild."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["figure"] = "figure"
    user_id: str = Field(min_length=1)
    subject_type: Literal["person", "user", "pet"]
    subject_keys: frozenset[str]
    look: FigureLook
    figure: int = Field(strict=True)
    moves: tuple[MediaMove, ...] = ()

    @model_validator(mode="after")
    def check_figure(self) -> Self:
        """A pick must belong to the recorded kind and look."""
        if not _valid_figure(self.subject_type == "pet", self.look, self.figure):
            raise ValueError("Invalid figure for subject and look")
        return self


type VaultRecord = PhotoRecord | AttachmentRecord | FigureRecord
type MergeRequests = dict[tuple[str, str, str, str], str]
"""Journal request by user, action, source and target in decision order."""
type ReplayedMerges = Mapping[tuple[str, str], tuple[str, str]]
"""Rebuilt source and target by user and journal request."""


class PhotoStore(Protocol):
    """What the photos read from the memory store (``agent.admin.AgentStore``)."""

    @property
    def open(self) -> bool:
        """Whether the store can be read."""
        ...

    def forget_mark(self, user_id: str) -> tuple[int, int, int] | None:
        """Counters every committed forget of the user advances; None without a scope."""
        ...

    def live_subjects(self, user_id: str) -> dict[str, LiveSubject]:
        """The user's live subjects by id."""
        ...

    def live_moments(self, user_id: str) -> LiveMoments:
        """Both live views from one pin."""
        ...

    def change_seq(self) -> int:
        """A count every commit of the store advances (its ``commit_seq``)."""
        ...

    def withholding(self, user_id: str) -> bool:
        """Whether a forget of the user is accepted but not committed: its hold keeps
        memories out of the reads, so the live subjects may lack one it may still keep."""
        ...


@dataclass(frozen=True, slots=True)
class PhotoRecord:
    """One photo in clear, as an export carries it: the subject by its stable key only, and no
    consent (a rebuilt folder asks again)."""

    user_id: str
    subject_type: str
    subject_keys: frozenset[str]
    is_user: bool
    media_type: str
    thumb_type: str
    width: int
    height: int
    added_ms: int
    picture: bytes = field(repr=False)
    thumb: bytes = field(repr=False)
    model: ModelRecord | None = None
    moves: tuple[MediaMove, ...] = ()


@dataclass(frozen=True, slots=True)
class ModelRecord:
    """One generated model in clear."""

    provider: str
    provider_model: str | None
    rig: str
    glb: bytes = field(repr=False)


def check_glb(data: bytes) -> None:
    """Refuse a model that is not one self-contained glTF 2.0 binary within the caps.

    Raises:
        PhotoError: ``model_refused``.
    """
    if len(data) > MAX_MODEL_BYTES or len(data) < 20 or data[:4] != b"glTF":
        raise PhotoError("model_refused", "A model is one glTF binary file of at most 40 MiB")
    version, length = struct.unpack("<II", data[4:12])
    chunk_length, chunk_type = struct.unpack("<II", data[12:20])
    if version != 2 or length != len(data) or chunk_type != 0x4E4F534A \
            or 20 + chunk_length > len(data):
        raise PhotoError("model_refused", "The model is not a glTF 2.0 binary")
    try:
        document = cast(object, json.loads(data[20:20 + chunk_length]))
    except ValueError as error:
        raise PhotoError("model_refused", "The model's description is unreadable") from error
    if not isinstance(document, dict):
        raise PhotoError("model_refused", "The model's description is unreadable")
    described = cast(dict[str, object], document)
    for value in described.values():
        # Buffers and images name outside data with a ``uri``; a model keeps all of it inside.
        for entry in cast(list[object], value) if isinstance(value, list) else []:
            if isinstance(entry, dict) and cast(dict[str, object], entry).get("uri") is not None:
                raise PhotoError("model_refused", "A model keeps its data inside the file")


class SubjectPhotos(Attachments):
    """One portrait per live subject in the shared media vault."""

    # Settling -------------------------------------------------------------------------
    def users(self) -> list[str]:
        """The users with pictures or figure choices."""
        return self._read(lambda connection: [row[0] for row in connection.execute(
            "SELECT user_id FROM item UNION SELECT user_id FROM figure ORDER BY 1")], [])

    def begin_forget(self, user: str, store: PhotoStore, request: str, count: int,
                     *, plan: str | None = None, target: str | None = None) -> None:
        """Sync the work record before allowing the memory operation to begin."""
        mark = store.forget_mark(user)
        hidden = store.live_moments(user).hidden
        with self.debts.lock:
            if self.debts.get(user) is not None or mark != store.forget_mark(user):
                raise PhotoError("photos_settling", "Prepare the forget again")
            self.debts.save(PhotoDebt(user=user, request=request, before=count,
                                      mark=mark_text(mark), hidden=hidden,
                                      plan=plan, target=target))
            self.debts.active.add(user)

    def publish_forget(self, user: str, store: PhotoStore, verified: bool) -> int:
        """Acknowledge the memory verdict before attempting any large vault write."""
        with self.debts.lock:
            debt = self.debts.get(user)
            if debt is None:
                raise PhotoError("photos_settling", "Missing photo check")
            self.debts.save(debt.model_copy(update={"memory_verified": verified}))
            self.debts.active.discard(user)
            return self.settle(user, store, verified=verified, prior_hidden=debt.hidden)

    def release_forget(self, user: str) -> None:
        """Hand an interrupted operation over to startup or the next sweep."""
        with self.debts.lock:
            self.debts.active.discard(user)

    def recover(self, user: str, store: PhotoStore) -> int:
        """Finish a committed forget even if its client never reconnects."""
        with self.debts.lock:
            debt = self.debts.get(user)
            if debt is None:
                return 0
            if user in self.debts.active or store.withholding(user):
                raise PhotoError("photos_settling", "A forget is still running")
            self.reclaim()
            count = self.removal_count(user, debt.request)
            if count is None:
                verified = debt.memory_verified
                if verified is None:
                    if mark_text(store.forget_mark(user)) == debt.mark:
                        # No published memory change. A retry still needs a valid warning.
                        self.debts.clear(user)
                        return 0
                    if debt.plan is not None:
                        from quotemem.agent.admin import AgentStore
                        from quotemem.core.forget_outcome import VERIFIED

                        verified = isinstance(store, AgentStore) and (
                            store.statement_outcome(user, debt.plan) == VERIFIED)
                    else:
                        view = store.live_moments(user)
                        verified = (debt.target is not None and debt.target not in view.memories
                                    and debt.target not in view.hidden)
                result = self._settle(user, store, force=False,
                                      resolved=debt.hidden if verified else None)
                if not result.complete:
                    raise PhotoError("photos_settling", "A forget is still running")
                count = max(0, debt.before - len(self.item_ids(user)))
                self.removal_count(user, debt.request, count)
            self.debts.clear(user)
            return count

    def settle(self, user_id: str, store: PhotoStore, *, verified: bool = False,
               prior_hidden: frozenset[str] = frozenset()) -> int:
        """Shred the photo, model and jobs of each of the user's subjects that is no longer
        live; after a forget, mark ``ask_remove`` the photo of a live subject that lost a
        memory (`_refresh`). Nothing is read from the store when the user has no photo, or
        when the user's forget mark and the store's change count are those last settled at.
        The photos shredded.

        Raises:
            PhotoError: ``photos_settling`` when a photo changed while the subjects were
                read; nothing is shredded then.
            QuoteMemError: When the store cannot be read (``index_rebuilding`` while a forget
                is unfinished); nothing is shredded then.
        """
        with self.debts.lock:
            if self.debts.get(user_id) is not None:
                return self.recover(user_id, store)
            return self._settle(user_id, store, force=False,
                                resolved=prior_hidden if verified else None).shredded

    def change_person(self, user: str, store: PhotoStore, body: Mapping[str, object],
                      apply: Callable[[], str]) -> str:
        """Serialize portrait uniqueness, the Writer turn and projection onto the vault."""
        with self.debts.lock:
            served = self._served(user, store)
            if not served.complete:
                raise PhotoError("photos_settling", "A forget is pending")
            key, other = body.get("entity_id"), body.get("other_id")
            if body.get("op") == "undo" and isinstance(key, str) and served.view:
                part = served.view.undo_part.get(key)
                other = part.other if part else None
            if isinstance(key, str) and isinstance(other, str) and self._read(
                lambda db: db.execute(
                    "SELECT COUNT(*) FROM portrait WHERE user_id=? AND subject_id IN (?,?)",
                    (user, key, other)).fetchone()[0] > 1, False
            ):
                raise PhotoError("photo_changed", "Choose one portrait to keep first")
            result = apply()
            self._settle(user, store, force=True)
            return result

    def _settle(self, user_id: str, store: PhotoStore, *, force: bool,
                resolved: frozenset[str] | None = None) -> _Settled:
        """`settle`; with ``force`` the live subjects are read (and settled at) even when
        nothing moved, and returned.

        While a request awaits a decision or a forget awaits commit (`PhotoStore.withholding`),
        the subjects it holds back are missing from the live read: nothing is shredded or
        recorded then, and the serving reads only hide those photos. If the forget commits,
        its mark moves and the next settle shreds them; if it fails, they are shown again."""
        state = self._read(lambda connection: (
            connection.execute("SELECT EXISTS(SELECT 1 FROM item WHERE user_id=?) OR "
                               "EXISTS(SELECT 1 FROM figure WHERE user_id=?)",
                               (user_id, user_id)).fetchone()[0],
            connection.execute("SELECT settled, gen, live_seq FROM user_state WHERE "
                               "user_id = ?", (user_id,)).fetchone()), None)
        has_items = state is not None and state[0] > 0
        if not has_items and not force:
            return _Settled(0, None, None, None, complete=True)
        held = None if state is None else cast(tuple[str | None, int, int | None] | None,
                                               state[1])
        settled, generation, settled_seq = (None, 0, None) if held is None else held
        # The mark and the count first: a forget or an Add committed after them makes them
        # stale, never the subjects read after them. A stale count only settles again.
        mark = mark_text(store.forget_mark(user_id))
        seq = store.change_seq()
        if not force and resolved is None and mark is not None and (
                mark == settled and seq == settled_seq):
            return _Settled(0, None, mark, seq, complete=True)
        withholding = store.withholding(user_id)
        view = store.live_moments(user_id)
        # A verified receipt resolves newly withheld side memories even when
        # their heads remain active. Preserve unrelated earlier incomplete holds.
        if resolved is not None:
            view = replace(view, hidden=view.hidden & resolved)
        live = view.subjects
        if withholding or store.withholding(user_id):
            return _Settled(0, live, mark, seq, complete=False)
        if mark_text(store.forget_mark(user_id)) != mark:
            raise PhotoError("photos_settling", "Memories changed. Try again")
        if not has_items:
            return _Settled(0, live, mark, seq, complete=True, view=view)

        def write(connection: sqlite3.Connection) -> int:
            now = connection.execute("SELECT gen FROM user_state WHERE user_id = ?",
                                     (user_id,)).fetchone()
            if (0 if now is None else now[0]) != generation:
                return -1  # A photo changed while the subjects were read: settle again.
            _move_media(connection, user_id, view)
            _refresh_figures(connection, user_id, live, forgot=mark != settled)
            stale = self._refresh(connection, user_id, view, ask=mark != settled)
            stale.extend(refresh(connection, user_id, view, forgot=mark != settled,
                                 assign=_assign))
            shred(connection, stale)
            if (mark, seq) != (settled, settled_seq):
                connection.execute(
                    "INSERT INTO user_state (user_id, settled, gen, live_seq) VALUES "
                    "(?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET settled = "
                    "excluded.settled, live_seq = excluded.live_seq",
                    (user_id, mark, generation, seq))
            return len(stale)

        shredded = self._write(write)
        if shredded == -1:
            raise PhotoError("photos_settling", "The photos are being checked; try again")
        return _Settled(shredded or 0, live, mark, seq, complete=True, view=view)

    def preview(self, user: str, store: PhotoStore, expected: Callable[[], LiveMoments],
                covered: dict[str, Fate] | None = None, *,
                recheck: bool = False,
                blocked: Callable[[], bool] | None = None) -> list[dict[str, object]]:
        """Project one prepared forget onto settled photos without applying its changes."""
        if not self._read(lambda db: db.execute(
                "SELECT 1 FROM item WHERE user_id=? LIMIT 1", (user,)).fetchone(), None):
            return []
        if recheck:
            # The prepare already settled the album. Compare the current links
            # without acquiring a write lock or changing any of the pictures.
            mark, seq = mark_text(store.forget_mark(user)), store.change_seq()
        else:
            served = self._served(user, store)
            if not served.complete and (blocked is None or blocked()):
                raise PhotoError("photos_settling", "A forget is pending")
            mark, seq = served.mark, served.seq
        view = expected()

        def read(db: sqlite3.Connection) -> list[dict[str, object]]:
            result = [change.public() for change in changes(
                db, user, view, passage_index(view), forgot=True, assign=_assign)
                if change.fate is not None]
            result.extend(change.public() for _, change, _, _ in self._portraits(
                db, user, view, ask=True) if change.fate is not None)
            details = {item: (photo, width, height, added)
                       for item, photo, width, height, added in db.execute(
                "SELECT COALESCE(p.subject_id, i.photo_id), i.photo_id, width, height, added_ms "
                "FROM item i LEFT JOIN portrait p USING (photo_id, user_id) WHERE i.user_id=?",
                (user,))}
            for row in result:
                photo, width, height, added = details[str(row["item_id"])]
                if covered is not None:
                    # The public id of a portrait survives replacing the picture.
                    covered[photo] = cast(Fate, row["fate"])
                row.update(w=width, h=height, added_ms=added)
            return result

        result = self._read(read, [])
        withheld = blocked() if blocked is not None else store.withholding(user)
        if withheld or mark_text(store.forget_mark(user)) != mark or (
                store.change_seq() != seq):
            raise PhotoError("photos_settling", "Memories changed. Prepare again")
        return result

    @staticmethod
    def _receipt_prefix(user: str) -> str:
        return "forget:" + hashlib.sha256(user.encode()).hexdigest() + ":"

    def removal_count(self, user: str, request: str, count: int | None = None) -> int | None:
        """Keep the first count for replay, without keeping a photo or a plan."""
        name = self._receipt_prefix(user) + request
        if count is not None:
            self._write(lambda db: db.execute(
                "INSERT OR IGNORE INTO meta (name, value) VALUES (?, ?)", (name, count)))
        row = self._read(lambda db: db.execute(
            "SELECT value FROM meta WHERE name=?", (name,)).fetchone(), None)
        return None if row is None else int(row[0])

    def item_ids(self, user: str) -> set[str]:
        """Private vault identities, including portraits and held attachments."""
        return self._read(lambda db: {item for item, in db.execute(
            "SELECT photo_id FROM item WHERE user_id=?", (user,))}, set())

    @staticmethod
    def _portraits(connection: sqlite3.Connection, user_id: str, view: LiveMoments, *,
                   ask: bool) -> Iterator[tuple[str, PhotoChange, str, str]]:
        """The same portrait decisions for a prepared plan and a committed forget."""
        live = view.subjects
        for photo_id, subject, kind, namers, keys, asked in list(connection.execute(
                "SELECT photo_id, subject_id, subject_type, namers, subject_keys, ask_remove "
                "FROM photo WHERE user_id = ?", (user_id,))):
            found = live.get(subject)
            if found is None or found.type not in PHOTO_TYPES or found.type != kind:
                fate = Fate.REVIEW if subject in view.uncertain else Fate.DELETED
                yield photo_id, PhotoChange(subject, fate), namers, keys
                continue
            # Every memory is about the user too, so only a naming memory counts for the
            # user's own photo: any forget would otherwise ask about it.
            lost = bool(set(cast(list[str], json.loads(namers))) - found.namers) or (
                subject != USER_SUBJECT
                and bool(set(cast(list[str], json.loads(keys))) - found.keys))
            now_namers, now_keys = json.dumps(sorted(found.namers)), json.dumps(
                sorted(found.keys))
            if (now_namers, now_keys) != (namers, keys) or (ask and lost):
                change = PhotoChange(subject, Fate.REVIEW if ask and lost and not asked else None)
                yield photo_id, change, now_keys, now_namers

    @staticmethod
    def _refresh(connection: sqlite3.Connection, user_id: str, view: LiveMoments, *,
                 ask: bool) -> list[str]:
        """Update portraits, returning the photos of subjects that are no longer live."""
        stale: list[str] = []
        for photo_id, change, keys, namers in SubjectPhotos._portraits(
                connection, user_id, view, ask=ask):
            if change.fate == Fate.DELETED:
                stale.append(photo_id)
            else:
                connection.execute(
                    "UPDATE portrait SET subject_keys = ?, namers = ?, ask_remove = "
                    "MAX(ask_remove, ?) WHERE photo_id = ?",
                    (keys, namers, int(change.fate == Fate.REVIEW), photo_id))
        return stale

    def sweep(self, store: PhotoStore,
              stopped: threading.Event | None = None) -> int:
        """Settle every user with photos and say how many photos were shredded; a user who
        could not be read is told to the log and comes again with the next sweep. Nothing is
        read while the store is not open, and no other user once ``stopped``."""
        shredded = 0
        if not store.open or (stopped is not None and stopped.is_set()):
            return shredded
        self.reclaim()
        for user_id in self.debts.users().union(self.users()):
            if stopped is not None and stopped.is_set():
                break
            try:
                shredded += self.settle(user_id, store)
            except (OSError, QuoteMemError, sqlite3.Error, ValueError, RuntimeError) as error:
                service_log.not_done(service_log.Place.SUBJECT_PHOTOS_SWEEP, error)
        return shredded

    def _served(self, user_id: str, store: PhotoStore) -> _Settled:
        """Read the live subjects and settle the user at them, so a photo whose subject is
        not live is shredded now, never only hidden; refuse while that cannot finish."""
        if not store.open:
            raise QuoteMemError("service_unhealthy", "The store is not open")
        with self.debts.lock:
            self.recover(user_id, store)
            return self._settle(user_id, store, force=True)

    # Serving --------------------------------------------------------------------------
    def figures(self, user: str, store: PhotoStore,
                choice: Mapping[str, object] | None = None) -> dict[str, object]:
        """Read this user's choices, or set one look and return that subject's choices."""
        served = self._served(user, store)
        if not served.complete or served.subjects is None:
            raise PhotoError("photos_settling", "A forget is pending")
        if choice is None:
            answer: dict[str, object] = {"figures": self._read(
                lambda db: _choices(db, user), {})}
        else:
            subject = choice.get("entity_id")
            look, number = choice.get("look"), choice.get("figure", -1)
            if not isinstance(subject, str) or not subject or not isinstance(look, str) or (
                    look not in FigureLook or (number is not None and type(number) is not int)):
                raise PhotoError("invalid_request", "Choose a subject, look and figure")
            found = served.subjects.get(subject)
            if subject == USER_SUBJECT:
                # The user's own choice never depends on a memory or its quoted messages.
                keys = "[]"
                pet = False
            elif found is not None and found.type in (PERSON_TYPE, "pet"):
                keys = json.dumps(sorted(found.keys))
                pet = found.type == "pet"
            else:
                raise PhotoError("subject_not_found", "This subject is not in your memories")
            if number is not None and not _valid_figure(pet, FigureLook(look), number):
                raise PhotoError("invalid_request", "Choose a figure for this subject and look")

            def write(db: sqlite3.Connection) -> dict[str, object]:
                if db.execute("DELETE FROM figure WHERE user_id=? AND subject_id=? AND look=?",
                              (user, subject, look)).rowcount:
                    count_shred(db)
                if number is not None:
                    _pick(db, user, subject, look, number, keys)
                bump(db, user)
                db.execute("UPDATE user_state SET settled=?, live_seq=? WHERE user_id=?",
                           (served.mark, served.seq, user))
                return _choices(db, user, subject).get(subject, {})

            answer = self._write(write, create=number is not None) or {}
        if store.withholding(user) or mark_text(store.forget_mark(user)) != served.mark or (
                store.change_seq() != served.seq):
            raise PhotoError("photos_settling", "Memories changed. Check the figures again")
        return answer

    def attachment(self, user_id: str, store: PhotoStore, action: str,
                   request: Mapping[str, object]) -> dict[str, object]:
        """Run a memory photo operation at a checked forget mark and change count."""
        served = self._served(user_id, store)
        if not served.complete or served.view is None:
            raise PhotoError("photos_settling", "The photos are being checked. Try again")
        result = self._attachment(user_id, served.view, action, request, served.mark, served.seq)
        # An unrelated Add cannot invalidate a committed upload receipt.
        if action == AttachmentAction.PUT and not store.withholding(user_id) and (
                mark_text(store.forget_mark(user_id)) == served.mark):
            return result
        if store.withholding(user_id) or mark_text(store.forget_mark(user_id)) != served.mark \
                or store.change_seq() != served.seq:
            raise PhotoError("photos_settling", "Memories changed. Check the photos again")
        return result

    def attachment_states(self, user_id: str,
                          store: PhotoStore) -> dict[str, tuple[str, int, int]]:
        """Every memory photo of the user with its state (``shown``, ``asking`` or ``held``),
        width and height, read at a settled forget mark (place models are served only while
        all their memory photos are shown, and removed when one is gone).

        Raises:
            PhotoError: ``photos_settling``.
            QuoteMemError: ``index_rebuilding`` or ``service_unhealthy``.
        """
        served = self._served(user_id, store)
        if not served.complete:
            raise PhotoError("photos_settling", "The photos are being checked. Try again")
        return self._read(lambda connection: {
            row[0]: (row[1], row[2], row[3]) for row in connection.execute(
                "SELECT photo_id, state, width, height FROM item WHERE user_id = ? AND "
                "kind = 'attachment'", (user_id,))}, {})

    def listing(self, user_id: str, store: PhotoStore) -> dict[str, object]:
        """The photos of the user's live subjects, each with its thumbnail as a ``data:``
        URL, whether the user still has to read the notice, and the folder's limit.

        Raises:
            PhotoError: ``photos_settling``.
            QuoteMemError: ``index_rebuilding`` or ``service_unhealthy``: nothing may be
                served now.
        """
        live = self._served(user_id, store).subjects
        assert live is not None
        seal = self._seal()

        def read(connection: sqlite3.Connection) -> dict[str, object]:
            listed: list[dict[str, object]] = []
            for row in connection.execute(
                    "SELECT p.photo_id, p.subject_id, p.subject_type, p.media_type, "
                    "p.thumb_type, p.width, p.height, p.bytes, p.rev, p.wrapped_key, "
                    "p.added_ms, p.permission_confirmed, p.ask_remove, t.data, m.rig, m.bytes, "
                    "m.rev FROM photo p JOIN part t ON t.photo_id = p.photo_id AND "
                    "t.part = 'thumb' LEFT JOIN model m ON m.photo_id = p.photo_id "
                    "WHERE p.user_id = ? ORDER BY p.added_ms, p.photo_id", (user_id,)):
                found = live.get(row[1])
                if found is None or found.type not in PHOTO_TYPES:
                    continue
                key = seal.unwrap(row[9], user_id, row[0])
                thumb = seal.open_part(key, row[13], user_id, row[0], _THUMB)
                listed.append({
                    "subject_id": row[1], "type": found.type, "rev": row[8],
                    "media_type": row[3], "width": row[5], "height": row[6], "bytes": row[7],
                    "thumb": f"data:{row[4]};base64,{base64.b64encode(thumb).decode('ascii')}",
                    "added_at_ms": row[10], "permission_confirmed": bool(row[11]),
                    "ask_remove": bool(row[12]),
                    "model": None if row[14] is None else {
                        "rig": row[14], "bytes": row[15], "rev": row[16], "state": "ready"}})
            # The folder quota includes other users. Do not count this user's
            # temporarily invisible photos as part of the displayed total.
            count = len(listed) + connection.execute(
                "SELECT COUNT(*) FROM photo WHERE user_id != ?", (user_id,)).fetchone()[0]
            return {"photos": listed, "count": count,
                    "notice_needed": not noticed(connection, user_id)}

        empty: dict[str, object] = {"photos": [], "count": 0, "notice_needed": True}
        found = self._read(read, empty)
        return {**found, "types": sorted(PHOTO_TYPES), "limit": MAX_PHOTOS}

    def picture(self, user_id: str, subject_id: str, store: PhotoStore) -> tuple[str, bytes]:
        """``(media type, bytes)`` of a live subject's photo.

        Raises:
            PhotoError: ``photo_not_found``; as `listing`.
        """
        live = self._served(user_id, store).subjects
        assert live is not None
        found = live.get(subject_id)
        row = self._read(lambda connection: connection.execute(
            "SELECT p.photo_id, p.media_type, p.wrapped_key, t.data FROM photo p JOIN part t "
            "ON t.photo_id = p.photo_id AND t.part = 'img' WHERE p.user_id = ? AND "
            "p.subject_id = ?", (user_id, subject_id)).fetchone(), None)
        if row is None or found is None or found.type not in PHOTO_TYPES:
            raise PhotoError("photo_not_found", "This subject has no photo")
        seal = self._seal()
        key = seal.unwrap(row[2], user_id, row[0])
        return row[1], seal.open_part(key, row[3], user_id, row[0], _PICTURE)

    # Changes --------------------------------------------------------------------------
    def put(self, user_id: str, subject_id: str, store: PhotoStore,
            request: Mapping[str, object]) -> dict[str, object]:
        """Upload or replace a subject's photo; ``{"subject_id", "rev", "bytes", "width",
        "height", "media_type", "replaced"}``.

        ``request`` holds ``replaces`` (the current revision, or null for a first photo),
        ``image_b64``, ``thumb_b64``, ``permission_confirmed`` and
        ``notice_acknowledged``. Replacing a photo shreds the old one and its model.

        Raises:
            PhotoError: ``invalid_request``, ``subject_not_found`` (not live),
                ``subject_type_refused``, ``photo_permission_required``,
                ``photo_notice_required``, ``photo_changed``, ``photo_limit_reached``, the
                media refusals (``agent.photo_media``); as `listing`.
        """
        replaces = request.get("replaces")
        permission = request.get("permission_confirmed", False)
        acknowledged = request.get("notice_acknowledged", False)
        if not (replaces is None or type(replaces) is int) or not isinstance(permission, bool) \
                or not isinstance(acknowledged, bool):
            raise PhotoError("invalid_request", "replaces is a revision or null; "
                                "permission_confirmed and notice_acknowledged are true or false")
        picture, thumb = images(request)
        served = self._served(user_id, store)
        live = None if served.subjects is None else served.subjects.get(subject_id)
        if live is None:
            raise PhotoError("subject_not_found", "This subject is not in your memories")
        if live.type not in PHOTO_TYPES:
            raise PhotoError("subject_type_refused",
                                "Only you, a person or a pet can have a photo")
        if PHOTO_TYPES[live.type] and not permission:
            raise PhotoError("photo_permission_required",
                                "Confirm that you have this person's permission")
        seal = self._seal()
        photo_id = secrets.token_hex(16)
        data_key = AESGCM.generate_key(bit_length=256)

        def write(connection: sqlite3.Connection) -> dict[str, object]:
            acknowledged_before = noticed(connection, user_id)
            if not acknowledged_before and not acknowledged:
                raise PhotoError("photo_notice_required",
                                    "Read the notice about stored photos first")
            held = connection.execute(
                "SELECT photo_id, rev FROM photo WHERE user_id = ? AND subject_id = ?",
                (user_id, subject_id)).fetchone()
            if (None if held is None else held[1]) != replaces:
                raise PhotoError("photo_changed", "This photo changed; open it again")
            if held is None and connection.execute(
                    "SELECT COUNT(*) FROM photo").fetchone()[0] >= MAX_PHOTOS:
                raise PhotoError("photo_limit_reached",
                                    f"This data folder keeps at most {MAX_PHOTOS} photos")
            if held is not None:
                shred(connection, [held[0]])
            rev = 1 if held is None else held[1] + 1
            self._insert(connection, user_id, subject_id, photo_id, data_key, seal,
                         subject_type=live.type, keys=live.keys, namers=live.namers,
                         picture=picture, thumb=thumb, rev=rev,
                         permission=permission and PHOTO_TYPES[live.type])
            if not acknowledged_before:
                connection.execute(
                    "UPDATE user_state SET notice_ms = ?, notice_version = ? WHERE user_id = ?",
                    (self._clock_ms(), NOTICE_VERSION, user_id))
            if served.complete:
                # Every other photo of the user is settled at ``mark`` and ``seq`` (`_served`
                # settled them), and the new one's subject was read live after them.
                connection.execute("UPDATE user_state SET settled = ?, live_seq = ? WHERE "
                                   "user_id = ?", (served.mark, served.seq, user_id))
            return {"subject_id": subject_id, "rev": rev, "bytes": len(picture[3]),
                    "width": picture[1], "height": picture[2],
                    "media_type": picture[0], "replaced": held is not None}

        result = self._write(write, create=True)
        assert result is not None
        return result

    def _insert(self, connection: sqlite3.Connection, user_id: str, subject_id: str,
                photo_id: str, data_key: bytes, seal: PhotoKey, *, subject_type: str,
                keys: Iterable[str], namers: Iterable[str],
                picture: tuple[str, int, int, bytes], thumb: tuple[str, bytes], rev: int,
                permission: bool, added_ms: int | None = None) -> None:
        self._insert_item(connection, user_id, PORTRAIT_KIND, photo_id, data_key, seal,
                          picture=picture, thumb=thumb, rev=rev, permission=permission,
                          added_ms=added_ms)
        connection.execute(
            "INSERT INTO portrait (photo_id, user_id, subject_id, subject_type, "
            "subject_keys, namers) VALUES (?, ?, ?, ?, ?, ?)",
            (photo_id, user_id, subject_id, subject_type, json.dumps(sorted(keys)),
             json.dumps(sorted(namers))))

    def remove(self, user_id: str, subject_id: str, rev: object) -> dict[str, object]:
        """Shred a subject's photo, its model and its jobs; ``{"removed": bool}``.

        Raises:
            PhotoError: ``invalid_request``; ``photo_changed`` when ``rev`` is not the
                current revision.
        """
        self.debts.require_clear(user_id)
        if type(rev) is not int:
            raise PhotoError("invalid_request", "rev is the photo's revision")

        def write(connection: sqlite3.Connection) -> dict[str, object]:
            held = connection.execute(
                "SELECT photo_id, rev FROM photo WHERE user_id = ? AND subject_id = ?",
                (user_id, subject_id)).fetchone()
            if held is None:
                return {"removed": False}
            if held[1] != rev:
                raise PhotoError("photo_changed", "This photo changed; open it again")
            shred(connection, [held[0]])
            bump(connection, user_id)
            return {"removed": True}

        return self._write(write) or {"removed": False}

    def keep(self, user_id: str, subject_id: str) -> dict[str, object]:
        """Keep a photo the console asked about after a forget; ``{"kept"}``."""
        self.debts.require_clear(user_id)
        def write(connection: sqlite3.Connection) -> dict[str, object]:
            return {"kept": connection.execute(
                "UPDATE portrait SET ask_remove = 0 WHERE user_id = ? AND subject_id = ?",
                (user_id, subject_id)).rowcount > 0}

        return self._write(write) or {"kept": False}

    def confirm_permission(self, user_id: str, subject_id: str,
                           request: Mapping[str, object]) -> dict[str, object]:
        """Record that the person in a photo allowed it, for a photo that has no such
        record (one a rebuild brought); ``{"confirmed": bool}``.

        ``request`` holds ``rev`` (the photo's revision), ``permission_confirmed`` (true)
        and ``notice_acknowledged`` (needed while the user has not read the notice).

        Raises:
            PhotoError: ``invalid_request``, ``photo_permission_required``,
                ``photo_notice_required``, ``photo_changed``.
        """
        self.debts.require_clear(user_id)
        rev = request.get("rev")
        acknowledged = request.get("notice_acknowledged", False)
        if type(rev) is not int or not isinstance(acknowledged, bool):
            raise PhotoError("invalid_request", "rev is the photo's revision; "
                                "notice_acknowledged is true or false")
        if request.get("permission_confirmed") is not True:
            raise PhotoError("photo_permission_required",
                                "Confirm that you have this person's permission")

        def write(connection: sqlite3.Connection) -> dict[str, object]:
            held = connection.execute(
                "SELECT photo_id, rev, subject_type FROM photo WHERE user_id = ? AND "
                "subject_id = ?", (user_id, subject_id)).fetchone()
            if held is None or not PHOTO_TYPES.get(held[2], False):
                return {"confirmed": False}
            if held[1] != rev:
                raise PhotoError("photo_changed", "This photo changed; open it again")
            now = self._clock_ms()
            if not noticed(connection, user_id):
                if not acknowledged:
                    raise PhotoError("photo_notice_required",
                                        "Read the notice about stored photos first")
                connection.execute(
                    "UPDATE user_state SET notice_ms = ?, notice_version = ? WHERE user_id = ?",
                    (now, NOTICE_VERSION, user_id))
            connection.execute(
                "UPDATE item SET permission_confirmed = 1, permission_at_ms = ?, "
                "permission_notice = ? WHERE photo_id = ?", (now, NOTICE_VERSION, held[0]))
            return {"confirmed": True}

        return self._write(write) or {"confirmed": False}

    def _check_model(self, user_id: str, model: ModelRecord) -> None:
        """Check the user's pending work and the model before taking the vault lock."""
        self.debts.require_clear(user_id)
        check_glb(model.glb)
        if model.rig not in RIG_KINDS:
            raise PhotoError("model_refused", "Unknown rig")

    def _store_model(self, db: sqlite3.Connection, user: str, photo: str, key: bytes,
                     seal: PhotoKey, model: ModelRecord) -> int:
        """Store a model and its revision in the transaction that owns its portrait."""
        total = db.execute("SELECT COALESCE(SUM(bytes), 0) FROM model WHERE photo_id != ?",
                           (photo,)).fetchone()[0]
        if total + len(model.glb) > MAX_MODELS_BYTES:
            raise PhotoError("model_limit_reached", "The models' space is full")
        old = db.execute("SELECT rev FROM model WHERE photo_id = ?", (photo,)).fetchone()
        rev = 1 if old is None else old[0] + 1
        db.execute("INSERT OR REPLACE INTO part VALUES (?, ?, ?)", (
            photo, _MODEL, seal.seal_part(key, model.glb, user, photo, _MODEL)))
        db.execute("INSERT OR REPLACE INTO model VALUES (?, ?, ?, ?, ?, ?, ?)", (
            photo, model.provider, model.provider_model, model.rig, len(model.glb), rev,
            self._clock_ms()))
        return rev

    def attach_model(self, user_id: str, subject_id: str, model: ModelRecord) -> int:
        """Store a validated model for a subject's photo; its revision.

        Raises:
            PhotoError: ``model_refused``; ``photo_not_found``; ``model_limit_reached``.
        """
        self._check_model(user_id, model)
        seal = self._seal()

        def write(connection: sqlite3.Connection) -> int:
            held = connection.execute(
                "SELECT photo_id, wrapped_key FROM photo WHERE user_id = ? AND subject_id = ?",
                (user_id, subject_id)).fetchone()
            if held is None:
                raise PhotoError("photo_not_found", "This subject has no photo")
            key = seal.unwrap(held[1], user_id, held[0])
            return self._store_model(connection, user_id, held[0], key, seal, model)

        result = self._write(write)
        if result is None:
            raise PhotoError("photo_not_found", "This subject has no photo")
        return result

    def delete_user(self, user_id: str) -> dict[str, int]:
        """Shred every photo, model and job of one user; ``{"photos_removed",
        "models_removed"}``."""
        def write(connection: sqlite3.Connection) -> dict[str, int]:
            photos = [row[0] for row in connection.execute(
                "SELECT photo_id FROM item WHERE user_id = ?", (user_id,))]
            models = sum(1 for photo in photos if connection.execute(
                "SELECT 1 FROM model WHERE photo_id = ?", (photo,)).fetchone() is not None)
            shred(connection, photos)
            if connection.execute("DELETE FROM figure WHERE user_id=?", (user_id,)).rowcount:
                count_shred(connection)
            connection.execute("DELETE FROM user_state WHERE user_id = ?", (user_id,))
            connection.execute("DELETE FROM meta WHERE name GLOB ?",
                               (self._receipt_prefix(user_id) + "*",))
            connection.execute("DELETE FROM meta WHERE name GLOB ?",
                               (binding_prefix(user_id) + "*",))
            return {"photos_removed": len(photos), "models_removed": models}

        return self._write(write) or {"photos_removed": 0, "models_removed": 0}

    def counts(self) -> tuple[int, int]:
        """``(photos, models)`` of the data folder."""
        return self._read(lambda connection: (
            connection.execute("SELECT COUNT(*) FROM item").fetchone()[0],
            connection.execute("SELECT COUNT(*) FROM model").fetchone()[0]), (0, 0))

    # Rebuild --------------------------------------------------------------------------
    def _carried(self, settled: Mapping[str, str | None], seq: int | None,
                 ) -> list[sqlite3.Row | None]:
        """One entry per photo, with hidden and unsettled rows left blank."""
        pending = {user for user in self.users() if self.debts.pending(user)}

        def read(db: sqlite3.Connection) -> list[sqlite3.Row | None]:
            cursor = db.execute(
                "SELECT i.*, r.subject_id, r.subject_type, r.subject_keys, s.settled, s.live_seq "
                "FROM item i LEFT JOIN portrait r USING (photo_id, user_id) "
                "LEFT JOIN user_state s USING (user_id) ORDER BY i.user_id, i.added_ms, i.photo_id")
            rows = (sqlite3.Row(cursor, values) for values in cursor)
            return [row if row["user_id"] not in pending and row["state"] == SHOWN_STATE
                    and seq is not None
                    and row["live_seq"] == seq and row["settled"] is not None
                    and row["settled"] == settled.get(row["user_id"]) else None for row in rows]

        return self._read(read, [])

    def left_out(self, settled: Mapping[str, str | None], seq: int | None) -> int:
        """The photos `records` leaves out: hidden or not settled at the
        store's current marks when it was read (a settle runs within 30 seconds while the
        service serves)."""
        return self._carried(settled, seq).count(None)

    def records(self, settled: Mapping[str, str | None], seq: int | None, *,
                merges: MergeRequests | None = None,
                ) -> Iterator[VaultRecord]:
        """Only the user's own figure can travel without a matching memory scope."""
        moves = self._read(lambda db: _carried_moves(db, merges or {}), {})
        picks = self._read(lambda db: db.execute(
            "SELECT user_id, subject_id, subject_keys, look, figure, settled, picked FROM figure "
            "JOIN user_state USING (user_id) WHERE subject_id=? OR "
            "(live_seq=? AND settled IS NOT NULL) ORDER BY user_id, picked",
            (USER_SUBJECT, seq)).fetchall(), [])
        for user, subject, keys, look, number, mark, picked in picks:
            own = subject == USER_SUBJECT
            if (own or mark == settled.get(user)) and not self.debts.pending(user):
                yield FigureRecord(
                    user_id=user, subject_type=USER_SUBJECT if own else _figure_type(number),
                    subject_keys=frozenset(cast(list[str], json.loads(keys))),
                    look=FigureLook(look), figure=number,
                    moves=tuple(moves.get((user, "figure", str(picked)), ())))
        seal = self._seal()
        for row in self._carried(settled, seq):
            if row is None:
                continue
            try:
                kind = "tag" if row["kind"] == ATTACHMENT_KIND else "portrait"
                key = row["user_id"], kind, row["photo_id"]
                yield from self._record(row, seal, tuple(moves.get(key, ())))
            except (PhotoError, KeyError, ValueError, TypeError):
                # Isolate a damaged key, part or set of links to this one row.
                continue

    def _record(self, row: sqlite3.Row, seal: PhotoKey, moves: tuple[MediaMove, ...],
                ) -> Iterator[PhotoRecord | AttachmentRecord]:
        photo_id, user_id = row["photo_id"], row["user_id"]
        parts, model = self._read(_parts_reader(photo_id), ({}, None))
        key = seal.unwrap(row["wrapped_key"], user_id, photo_id)

        def opened(part: str, *, key: bytes = key, user: str = user_id,
                   photo: str = photo_id,
                   sealed: Mapping[str, bytes] = parts) -> bytes:
            return seal.open_part(key, sealed[part], user, photo, part)

        if row["kind"] == ATTACHMENT_KIND:
            links = self._read(lambda db, item=photo_id: attachment_links(db, item), None)
            if links is not None:
                yield AttachmentRecord(
                    user_id, links, row["media_type"], row["thumb_type"], row["width"],
                    row["height"], row["added_ms"], opened(_PICTURE), opened(_THUMB), moves)
            return
        yield PhotoRecord(
            user_id=user_id, subject_type=row["subject_type"],
            subject_keys=frozenset(cast(list[str], json.loads(row["subject_keys"]))),
            is_user=row["subject_id"] == USER_SUBJECT, media_type=row["media_type"],
            thumb_type=row["thumb_type"], width=row["width"], height=row["height"],
            added_ms=row["added_ms"], picture=opened(_PICTURE), thumb=opened(_THUMB),
            moves=moves,
            model=None if model is None or _MODEL not in parts else ModelRecord(
                model[0], model[1], model[2], opened(_MODEL)))

    def adopt(self, records: Iterable[VaultRecord], store: PhotoStore, *,
              merges: ReplayedMerges | None = None) -> dict[str, int]:
        """Restore exact memory selections and mutually matched portrait owners.

        Stream attachments into one transaction so a damaged later line rolls back earlier
        images without buffering a whole album. Portraits need a joint assignment per user.
        Neither kind inherits the notice or a person's permission.
        """
        by_user: dict[str, list[PhotoRecord]] = {}
        figures: set[str] = set()
        seal = self._seal()

        def restore(db: sqlite3.Connection) -> tuple[int, int]:
            kept = lost = 0
            current: str | None = None
            view: LiveMoments | None = None
            index: PassageIndex = {}
            for record in records:
                if isinstance(record, PhotoRecord):
                    by_user.setdefault(record.user_id, []).append(record)
                    continue
                if view is None or current != record.user_id:
                    current = record.user_id
                    view = store.live_moments(current)
                    index = passage_index(view)
                if isinstance(record, FigureRecord):
                    owner = USER_SUBJECT if record.subject_type == USER_SUBJECT else (
                        _figure_owner(record.subject_keys, view.subjects, record.figure))
                    if owner is not None:
                        keys = "[]" if owner == USER_SUBJECT else json.dumps(
                            sorted(view.subjects[owner].keys))
                        picked = _pick(db, record.user_id, owner, record.look, record.figure, keys)
                        _restore_moves(db, record, "figure", picked, (owner,), view, merges)
                        bump(db, record.user_id)
                        figures.add(record.user_id)
                    continue
                matched = _assign(record.links.tags, view.subjects)
                if self._adopt_attachment(db, record, view, index, matched, seal):
                    _restore_moves(db, record, "tag", record.links.item_id, matched.values(),
                                   view, merges)
                    kept += 1
                else:
                    lost += 1
            return kept, lost

        attachments = self._write(restore, create=True, retry=False)
        assert attachments is not None
        attached = unmatched = 0
        for user_id, mine in by_user.items():
            view = store.live_moments(user_id)
            subjects = view.subjects
            chosen = _assign(mine, subjects)
            for index, record in enumerate(mine):
                subject = chosen.get(index)
                found = None if subject is None else subjects.get(subject)
                if subject is None or found is None or found.type != record.subject_type \
                        or found.type not in PHOTO_TYPES:
                    unmatched += 1
                    continue
                if record.model is not None:
                    self._check_model(record.user_id, record.model)
                photo_id = secrets.token_hex(16)
                data_key = AESGCM.generate_key(bit_length=256)

                def write(connection: sqlite3.Connection, *, record: PhotoRecord = record,
                          subject: str = subject, found: LiveSubject = found,
                          view: LiveMoments = view,
                          photo_id: str = photo_id, data_key: bytes = data_key) -> bool:
                    if connection.execute("SELECT 1 FROM photo WHERE user_id = ? AND "
                                          "subject_id = ?", (record.user_id, subject)
                                          ).fetchone() or connection.execute(
                                              "SELECT COUNT(*) FROM photo").fetchone()[0] \
                            >= MAX_PHOTOS:
                        return False
                    self._insert(connection, record.user_id, subject, photo_id, data_key, seal,
                                 subject_type=found.type, keys=found.keys, namers=found.namers,
                                 picture=(record.media_type, record.width, record.height,
                                          record.picture),
                                 thumb=(record.thumb_type, record.thumb), rev=1,
                                 permission=False, added_ms=record.added_ms)
                    _restore_moves(connection, record, "portrait", photo_id, (subject,),
                                   view, merges)
                    if record.model is not None:
                        self._store_model(connection, record.user_id, photo_id, data_key, seal,
                                          record.model)
                    return True

                if self._write(write, create=True):
                    attached += 1
                else:
                    unmatched += 1
        for user in figures:
            self.settle(user, store)
        counts = {"attached": attached, "unmatched": unmatched}
        if any(attachments):
            counts.update(attachments_attached=attachments[0], attachments_unmatched=attachments[1])
        return counts


@dataclass(frozen=True, slots=True)
class _Settled:
    """What a settle read: the photos it shredded and, when it read them, the live
    subjects, with the forget mark and the change count read before them; ``complete`` when
    every photo of the user was checked at them (not while a forget is withholding)."""

    shredded: int
    subjects: Mapping[str, LiveSubject] | None
    mark: str | None
    seq: int | None
    complete: bool
    view: LiveMoments | None = None


def _choices(db: sqlite3.Connection, user: str,
             subject: str | None = None) -> dict[str, dict[str, object]]:
    """The last surviving pick sets the fallback for any look without its own choice."""
    sql = "SELECT subject_id, look, figure FROM figure WHERE user_id=?"
    if subject is not None:
        sql += " AND subject_id=?"
    result: dict[str, dict[str, object]] = {}
    for person, look, figure in db.execute(
            sql + " ORDER BY picked", (user,) if subject is None else (user, subject)):
        choices = result.setdefault(person, {})
        choices[look] = figure
        choices["last"] = look
    return result


def _figure_owner(keys: frozenset[str], live: Mapping[str, LiveSubject], number: int,
                  ) -> str | None:
    """Only a unique subject of the same kind with all supporting messages inherits a pick."""
    matches = [subject for subject, found in live.items()
               if subject != USER_SUBJECT and found.type == _figure_type(number)
               and keys and keys <= found.keys]
    return matches[0] if len(matches) == 1 else None


def _carried_moves(
    db: sqlite3.Connection, merges: MergeRequests,
) -> dict[tuple[str, str, str], list[MediaMove]]:
    """Only receipts of surviving decisions travel, in the order they were made."""
    carried: dict[tuple[str, str, str], list[MediaMove]] = {}
    for (user, action, source, target), request in merges.items():
        if action != "merge":
            continue
        prefix = move_prefix(user, source, target)
        rows = db.execute("SELECT name, value FROM meta WHERE name GLOB ?", (prefix + "*",))
        for name, shared in rows:
            route, item = str(name)[len(prefix):].split(":", 1)
            kind, *parts = route.split(".")
            path = tuple((user, "part", a, b) for a, b in pairwise([target, *parts]))
            if all(edge in merges for edge in path):
                move = MediaMove(request, bool(shared), tuple(merges[edge] for edge in path))
                carried.setdefault((user, kind, item), []).append(move)
    return carried


def _remember_move(
    db: sqlite3.Connection, prefix: str, kind: str, item: str, shared: bool = False,
) -> None:
    db.execute("INSERT OR IGNORE INTO meta VALUES (?, ?)", (f"{prefix}{kind}:{item}", int(shared)))


def _restore_moves(
    db: sqlite3.Connection, record: VaultRecord, kind: str, item: str, owners: Iterable[str],
    view: LiveMoments, merges: ReplayedMerges | None,
) -> None:
    """Trace only replayed merges back from the matched owners on this pin."""
    if not record.moves or not merges:
        return
    user = record.user_id
    linked = set(owners)
    for move in reversed(record.moves):
        pair = merges.get((user, move.request))
        if pair is None or (move.parts and kind != "tag"):
            continue
        source, target = pair
        if view.merged.get(source) != target:
            continue
        parts: list[str] = []
        owner = target
        for request in move.parts:
            part = merges.get((user, request))
            if part is None or part[0] != owner or view.parted.get(part[1]) != owner:
                break
            owner = part[1]
            parts.append(owner)
        if len(parts) != len(move.parts) or owner not in linked:
            continue
        route = ".".join([kind, *parts])
        _remember_move(db, move_prefix(user, source, target), route, item, move.shared)
        linked.add(source)
        if not move.shared:
            linked.remove(owner)


def _pick(
    db: sqlite3.Connection, user: str, subject: str, look: str, number: int, keys: str,
) -> str:
    """A new choice owns no merge receipts, even if SQLite reused a deleted pick's id."""
    picked = db.execute(
        "INSERT OR REPLACE INTO figure (user_id, subject_id, look, figure, subject_keys) "
        "VALUES (?, ?, ?, ?, ?)", (user, subject, look, number, keys)).lastrowid
    receipt = binding_prefix(user) + f"*:figure:{picked}"
    db.execute("DELETE FROM meta WHERE name GLOB ?", (receipt,))
    return str(picked)


def _return_tag(db: sqlite3.Connection, view: LiveMoments, name: str, kind: str,
                target: str, item: str, shared: bool) -> None:
    """Reunite a parted tag with its earlier card before the two tags coalesce."""
    prior, _, person = kind.rpartition(".")
    parent = target if prior == "tag" else prior.rpartition(".")[2]
    if person in view.parted or view.merged.get(person) != parent:
        return
    both = db.execute(
        "SELECT COUNT(*) FROM tag WHERE photo_id=? AND subject_id IN (?, ?)",
        (item, person, parent)).fetchone()[0] == 2
    prefix = name.removesuffix(f".{person}:{item}")
    db.execute("UPDATE meta SET name=?, value=? WHERE name=?",
               (f"{prefix}:{item}", int(shared or both), name))


def _move_media(db: sqlite3.Connection, user: str, view: LiveMoments) -> None:
    """Reassign live media. A vault receipt reverses only a binding still in place."""
    prefix = binding_prefix(user)
    rows = db.execute("SELECT name, value FROM meta WHERE name GLOB ?", (prefix + "*",))
    for name, shared in rows.fetchall():
        source, target, kind, item = name[len(prefix):].split(":", 3)
        if view.merged.get(source) == target and (
            target in view.subjects or target in view.merged
        ):
            if kind.startswith("tag."):
                _return_tag(db, view, name, kind, target, item, shared)
            continue
        if source in view.subjects and target in view.subjects:
            if kind == "tag" and shared:
                db.execute("INSERT OR IGNORE INTO tag SELECT photo_id, ?, subject_type, "
                           "subject_keys FROM tag WHERE photo_id=? AND subject_id=?",
                           (source, item, target))
            elif kind == "tag":
                db.execute("UPDATE OR IGNORE tag SET subject_id=? WHERE photo_id=? "
                           "AND subject_id=?", (source, item, target))
            elif kind == "portrait":
                db.execute("UPDATE OR IGNORE portrait SET subject_id=? WHERE photo_id=? "
                           "AND user_id=? AND subject_id=?", (source, item, user, target))
            elif kind == "figure":
                db.execute("UPDATE OR IGNORE figure SET subject_id=? WHERE picked=? "
                           "AND user_id=? AND subject_id=?", (source, item, user, target))
        db.execute("DELETE FROM meta WHERE name=?", (name,))

    for source, target in view.merged.items():
        if target not in view.subjects:
            continue
        receipt = move_prefix(user, source, target)
        for item, in db.execute("SELECT photo_id FROM portrait WHERE user_id=? AND subject_id=?",
                                (user, source)).fetchall():
            db.execute("UPDATE portrait SET subject_id=? WHERE photo_id=?", (target, item))
            _remember_move(db, receipt, "portrait", item)
        for picked, in db.execute("SELECT picked FROM figure WHERE user_id=? AND subject_id=?",
                                  (user, source)).fetchall():
            db.execute("UPDATE OR IGNORE figure SET subject_id=? WHERE picked=?", (target, picked))
            _remember_move(db, receipt, "figure", str(picked))
        for item, in db.execute("SELECT photo_id FROM tag JOIN item USING (photo_id) "
                                "WHERE user_id=? AND subject_id=?", (user, source)).fetchall():
            shared = not db.execute("UPDATE OR IGNORE tag SET subject_id=? WHERE subject_id=? "
                                    "AND photo_id=?", (target, source, item)).rowcount
            if shared:
                db.execute("DELETE FROM tag WHERE subject_id=? AND photo_id=?", (source, item))
            _remember_move(db, receipt, "tag", item, shared)


def _refresh_figures(db: sqlite3.Connection, user: str, live: Mapping[str, LiveSubject], *,
                     forgot: bool) -> None:
    """Keep stable ids. Across an Add, let a unique successor inherit the newest pick per look."""
    rows = db.execute("SELECT picked, subject_id, look, subject_keys, figure FROM figure "
                      "WHERE user_id=? ORDER BY picked DESC", (user,)).fetchall()
    winners: set[tuple[str, str]] = set()
    removed = False
    for picked, subject, look, raw, number in rows:
        if subject == USER_SUBJECT:
            continue
        target = subject
        if subject not in live or live[subject].type != _figure_type(number):
            target = None if forgot else _figure_owner(
                frozenset(cast(list[str], json.loads(raw))), live, number)
        if target is None or (target, look) in winners:
            db.execute("DELETE FROM figure WHERE picked=?", (picked,))
            removed = True
            continue
        winners.add((target, look))
        keys = json.dumps(sorted(live[target].keys))
        if target != subject or raw != keys:
            db.execute("UPDATE OR REPLACE figure SET subject_id=?, subject_keys=? WHERE picked=?",
                       (target, keys, picked))
    if removed:
        count_shred(db)


def _strong(record: PhotoRecord | TagKey, subject: LiveSubject) -> int:
    """How many quoted messages ``record`` and ``subject`` share when that is enough to
    match them, else 0: at least two and at least half of the record's, covering at least
    half of the subject's (a photo never follows a single message that also told of another
    subject, as in "Lin and Mei came over"). A person's photo needs every message the
    record quotes to be about the subject in the new store too: a message the new store
    gives the subject no more says the record is someone else."""
    # A single-message tag can move only by an exact, mutually unique
    # match of type and support. Portraits retain their stronger threshold.
    if isinstance(record, TagKey) and record.subject_keys == subject.keys:
        return len(subject.keys)
    shared = len(record.subject_keys & subject.keys)
    if shared < max(2, -(-len(record.subject_keys) // 2)) or 2 * shared < len(subject.keys):
        return 0
    # A photo whose upload needs permission is of a person who is not the user (`PHOTO_TYPES`).
    if PHOTO_TYPES.get(record.subject_type, False) and not record.subject_keys <= subject.keys:
        return 0
    return shared


def _unique_best[T](scored: Iterable[tuple[int, T]]) -> T | None:
    """The item with the highest score; None without one or on a tie."""
    ranked = sorted(scored, key=lambda item: item[0], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[1][0] == ranked[0][0]):
        return None
    return ranked[0][1]


def _assign(records: Sequence[PhotoRecord | TagKey], subjects: Mapping[str, LiveSubject],
            ) -> dict[int, str]:
    """Which live subject each of one user's records (by position) goes to: the user's
    own photo (the first) to ``user``; any other to the subject of its type it matches
    strongly (`_strong`) when each is the other's single best among all of them, so one
    shared message or a subject split in two never carries a photo to another subject."""
    chosen: dict[int, str] = {}
    own = [index for index, record in enumerate(records) if record.is_user]
    if own and USER_SUBJECT in subjects:
        chosen[own[0]] = USER_SUBJECT
    pairs = [(shared, index, subject_id)
             for index, record in enumerate(records) if not record.is_user
             for subject_id, subject in subjects.items()
             if subject_id != USER_SUBJECT and subject.type == record.subject_type
             and (shared := _strong(record, subject))]
    for index in range(len(records)):
        best = _unique_best((shared, subject_id) for shared, at, subject_id in pairs
                            if at == index)
        if best is not None and _unique_best(
                (shared, at) for shared, at, subject_id in pairs if subject_id == best) == index:
            chosen[index] = best
    return chosen


type _Parts = tuple[dict[str, bytes], tuple[str, str | None, str] | None]


def _parts_reader(photo_id: str) -> Callable[[sqlite3.Connection], _Parts]:
    """Read one photo's sealed parts and its model's row."""
    def read(connection: sqlite3.Connection) -> _Parts:
        parts = {cast(str, part): cast(bytes, data) for part, data in connection.execute(
            "SELECT part, data FROM part WHERE photo_id = ?", (photo_id,))}
        model = cast(tuple[str, str | None, str] | None, connection.execute(
            "SELECT provider, provider_model, rig FROM model WHERE photo_id = ?",
            (photo_id,)).fetchone())
        return parts, model

    return read
