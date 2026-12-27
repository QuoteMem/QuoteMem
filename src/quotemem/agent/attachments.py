"""Photos on selected memories. Resolve links only from the published Search view.

A quote identifies the original passage across a rebuild. It is not permission to
show a photo on another memory that happens to quote the same passage. Only an
explicit update link moves an existing selection.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import ClassVar, Final, NamedTuple, cast

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field

from quotemem.agent.media_vault import (
    ASKING_STATE,
    ATTACHMENT_KIND,
    HELD_STATE,
    NOTICE_VERSION,
    SHOWN_STATE,
    MediaVault,
    PhotoError,
    PhotoKey,
    bump,
    images,
    noticed,
    shred,
)
from quotemem.api.memory_graph import USER
from quotemem.api.moment_reads import LiveMoments, Locator, Moment
from quotemem.api.subject_reads import LiveSubject

PERSON_TYPE: Final = "person"
MAX_ATTACHMENTS: Final = 2000
PER_MEMORY: Final = 20
INDEX_SIZE: Final = 200
THUMB_BATCH: Final = 24


class AttachmentAction(StrEnum):
    """Operations on the attachment collection or one of its photos."""

    INDEX = auto()
    THUMBS = auto()
    GET = auto()
    PUT = auto()
    REMOVE = auto()
    KEEP = auto()
    TAG = auto()
    UNTAG = auto()


@dataclass(frozen=True, slots=True)
class TagKey:
    """The same matching inputs a portrait carries across a rebuild."""

    subject_type: str
    subject_keys: frozenset[str]
    is_user: bool


def _ids(value: object, limit: int | None, field: str) -> list[str]:
    if not isinstance(value, list):
        raise PhotoError("invalid_request", f"{field} must be a list")
    ids: list[str] = []
    for entry in cast(list[object], value):
        if not isinstance(entry, str) or not entry or len(entry) > 256:
            raise PhotoError("invalid_request", f"Invalid id in {field}")
        ids.append(entry)
    if len(set(ids)) != len(ids):
        raise PhotoError("invalid_request", f"Use distinct ids in {field}")
    if limit is not None and len(ids) > limit:
        raise PhotoError("invalid_request", f"Use at most {limit} distinct ids in {field}")
    return ids


class Passages(BaseModel):
    """A selected memory's full support and whether it identifies just that memory."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    locators: tuple[Locator, ...] = Field(min_length=1)
    unique: bool
    tie: str | None


class AttachmentLinks(BaseModel):
    """Only durable links travel. The opaque item id makes a resumed adoption idempotent."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    item_id: str = Field(min_length=32, max_length=32)
    anchors: tuple[Passages, ...] = Field(min_length=1, max_length=INDEX_SIZE)
    tags: tuple[TagKey, ...]


class MediaMove(NamedTuple):
    """A merge and the later parts that moved its tag to another card."""

    request: str
    shared: bool
    parts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AttachmentRecord:
    """A memory photo in clear, with no subject owner, model or consent."""

    subject_type: ClassVar[None] = None
    user_id: str
    links: AttachmentLinks
    media_type: str
    thumb_type: str
    width: int
    height: int
    added_ms: int
    picture: bytes = field(repr=False)
    thumb: bytes = field(repr=False)
    moves: tuple[MediaMove, ...] = ()


type PassageIndex = dict[tuple[Locator, ...], str | None]


def passage_index(view: LiveMoments) -> PassageIndex:
    """Index exact groups, retaining ties even when only one sibling was selected."""
    index: PassageIndex = {}
    for memory, moment in view.memories.items():
        key = moment.locators
        index[key] = memory if key not in index else None
    return index


def _tie(memory: str, moment: Moment) -> str:
    # When there is no statement discriminator only the same opaque id can match.
    return moment.fact_key or hashlib.sha256(memory.encode()).hexdigest()


def _kept_share(old: Passages, found: Moment) -> bool:
    """A tied passage still identifies its selected fact after a sibling loses words."""
    if old.unique or not old.tie or old.tie != found.fact_key:
        return False
    covered: set[Locator] = set()
    for part in found.locators:
        owners = [span for span in old.locators if span.message_key == part.message_key
                  and span.byte_start <= part.byte_start and part.byte_end <= span.byte_end]
        if not owners:
            return False
        covered.update(owners)
    return covered == set(old.locators)


def _passages(memory: str, moment: Moment, index: PassageIndex) -> str:
    unique = index[moment.locators] is not None
    return Passages(locators=moment.locators, unique=unique,
                    tie=None if unique else _tie(memory, moment)).model_dump_json()


def document(db: sqlite3.Connection, item: str, memory: str, moment: Moment,
             index: PassageIndex) -> None:
    """Save the chosen memory and its exact anchor passages, without source text."""
    db.execute("INSERT INTO document VALUES (?, ?, ?, ?)",
               (item, memory, moment.revision_id, _passages(memory, moment, index)))


def attachment_links(db: sqlite3.Connection, item: str) -> AttachmentLinks:
    """Read each selected memory separately, and each tag by stable key alone."""
    return AttachmentLinks(
        item_id=item,
        anchors=tuple(Passages.model_validate_json(row[0], strict=True) for row in db.execute(
            "SELECT passages FROM document WHERE photo_id=? ORDER BY memory_id", (item,))),
        tags=tuple(TagKey(kind, frozenset(cast(list[str], json.loads(keys))), subject == USER)
                   for subject, kind, keys in db.execute(
                       "SELECT subject_id, subject_type, subject_keys FROM tag "
                       "WHERE photo_id=? ORDER BY subject_id", (item,))))


def _full(db: sqlite3.Connection, user: str, memories: Sequence[str]) -> bool:
    count = db.execute("SELECT COUNT(*) FROM item WHERE kind='attachment'").fetchone()
    return count[0] >= MAX_ATTACHMENTS or any(db.execute(
        "SELECT COUNT(*) FROM document JOIN item USING (photo_id) WHERE "
        "user_id=? AND memory_id=?", (user, mid)).fetchone()[0] >= PER_MEMORY
        for mid in memories)


def tag(db: sqlite3.Connection, item: str, subject: str, live: LiveSubject) -> None:
    """Keep the subject's stable key so a later identity change can be resolved."""
    db.execute("INSERT INTO tag VALUES (?, ?, ?, ?)",
               (item, subject, live.type, json.dumps(sorted(live.keys))))


def binding_prefix(user: str) -> str:
    """The user's reversible media bindings in the vault."""
    return "binding:" + hashlib.sha256(user.encode()).hexdigest() + ":"


def move_prefix(user: str, source: str, target: str) -> str:
    """The bindings moved by one merge."""
    return f"{binding_prefix(user)}{source}:{target}:"


def _tag_receipts(db: sqlite3.Connection, user: str) -> Iterator[tuple[str, str, str, str]]:
    """The item, merge source, current receiving card and key of each tag receipt."""
    prefix = binding_prefix(user)
    rows = db.execute("SELECT name FROM meta WHERE name GLOB ?", (prefix + "*:*:tag*:*",))
    for name, in rows.fetchall():
        source, target, kind, item = name[len(prefix):].split(":", 3)
        yield item, source, kind.rpartition(".")[2] if "." in kind else target, name


def _untag(db: sqlite3.Connection, user: str, item: str, subject: str) -> None:
    """Remove the chosen tag and the receipts that brought it to this card."""
    if not db.execute("DELETE FROM tag WHERE photo_id=? AND subject_id=?",
                      (item, subject)).rowcount:
        return
    children: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for photo, source, owner, name in _tag_receipts(db, user):
        if photo == item:
            children[owner].append((source, name))
    pending = [subject]
    while pending:
        target = pending.pop()
        for source, name in children.pop(target, ()):
            db.execute("DELETE FROM meta WHERE name=?", (name,))
            pending.append(source)


def _successor(memory: str, updates: Mapping[str, list[str]]) -> str:
    seen: set[str] = set()
    while memory not in seen and len(updates.get(memory, ())) == 1:
        seen.add(memory)
        memory = updates[memory][0]
    return memory


class Fate(StrEnum):
    """What the console can announce about one affected photo."""

    DELETED = auto()
    REVIEW = auto()
    UNTAGGED = auto()


@dataclass(frozen=True, slots=True)
class PhotoChange:
    """One vault operation. Only its public id, fate and lost tag ids leave the service."""

    item: str
    fate: Fate | None
    removed_tags: tuple[str, ...] = ()
    hold: bool = False
    documents: dict[str, Moment] = field(default_factory=dict[str, Moment])
    tags: dict[str, LiveSubject] = field(default_factory=dict[str, LiveSubject])
    moved: dict[str, str] = field(default_factory=dict[str, str])

    def public(self) -> dict[str, object]:
        """The console already addresses a portrait by subject and an attachment by id."""
        return {"item_id": self.item, "fate": self.fate, "removed_tags": list(self.removed_tags)}


type MatchTags = Callable[[Sequence[TagKey], Mapping[str, LiveSubject]], dict[int, str]]


def changes(db: sqlite3.Connection, user: str, view: LiveMoments, index: PassageIndex, *,
            forgot: bool, assign: MatchTags) -> Iterator[PhotoChange]:
    """Decide once against either expected or published links. Never open image parts."""
    updates: dict[str, list[str]] = defaultdict(list)
    for memory, moment in view.memories.items():
        for previous in moment.supersedes:
            updates[previous].append(memory)
    items = db.execute("SELECT photo_id, state FROM item WHERE user_id=? AND kind='attachment'",
                       (user,)).fetchall()
    for item, state in items:
        documents = db.execute(
            "SELECT memory_id, revision_id, passages FROM document WHERE photo_id=?",
            (item,)).fetchall()
        held = state == HELD_STATE
        ask = changed = held
        missing: dict[str, TagKey] = {}
        current: dict[str, LiveSubject] = {}
        moved: dict[str, str] = {}
        for subject, kind, keys in db.execute(
                "SELECT subject_id, subject_type, subject_keys FROM tag WHERE photo_id=?",
                (item,)):
            # Move a tag with the selected memories. Keep both on a shared attachment.
            part = view.undo_part.get(subject)
            if not forgot and part and part.other in view.subjects and any(
                rev in part.before and (doc := view.memories.get(mid))
                and part.other in doc.subjects for mid, rev, _ in documents
            ):
                current[part.other] = view.subjects[part.other]
                changed = True
                if not any((doc := view.memories.get(mid)) and subject in doc.subjects
                           for mid, _, _ in documents):
                    moved[subject] = part.other
                    continue
            live = view.subjects.get(subject)
            if live is None or live.type != kind:
                missing[subject] = TagKey(kind, frozenset(cast(list[str], json.loads(keys))),
                                          subject == USER)
            else:
                current[subject] = live
                changed |= json.dumps(sorted(live.keys)) != keys
        # A forgotten face remains in the pixels. One lost tag takes the
        # whole photo, regardless of other tags or links to retained memories.
        if forgot and missing.keys() - view.uncertain:
            yield PhotoChange(item, Fate.DELETED)
            continue
        if any(memory in view.hidden for memory, _, _ in documents):
            if not held:
                yield PhotoChange(item, Fate.REVIEW, hold=True)
            continue
        if not view.uncertain.isdisjoint(missing):
            yield PhotoChange(item, Fate.REVIEW, hold=True)
            continue
        if missing:
            matches = assign(list(missing.values()), view.subjects)
            ask = len(matches) != len(missing)
            changed = True
            for subject in matches.values():
                current[subject] = view.subjects[subject]

        surviving: dict[str, Moment] = {}
        for memory, revision, passages in documents:
            target = _successor(memory, updates)
            found = view.memories.get(target)
            if found is None:
                ask = changed = True
                continue
            surviving[target] = found
            old = Passages.model_validate_json(passages, strict=True)
            # Another memory may stop quoting these exact bytes. Refresh the rebuild
            # hint without treating a change in uniqueness as a change of support.
            changed |= old.unique != (index[found.locators] is not None)
            # The hint holds a digest of the memory's words. It follows them where they changed
            # with no new version (``api.remove_kept``).
            changed |= not old.unique and old.tie != _tie(target, found)
            if target != memory or revision != found.revision_id:
                changed = True
                if forgot:
                    ask = True
            elif old.locators != found.locators:
                changed = True
                if forgot and not _kept_share(old, found):
                    ask = True
        if not surviving:
            yield PhotoChange(item, Fate.DELETED)
        elif changed:
            fate = Fate.REVIEW if ask else Fate.UNTAGGED if missing else None
            lost = tuple(sorted(missing)) if fate == Fate.UNTAGGED else ()
            yield PhotoChange(item, fate, lost, documents=surviving, tags=current, moved=moved)


def refresh(db: sqlite3.Connection, user: str, view: LiveMoments, *, forgot: bool,
            assign: MatchTags) -> list[str]:
    """Apply the decisions made on the published pin. Return items to shred."""
    stale: list[str] = []
    moved: dict[tuple[str, str], str] = {}
    index = passage_index(view)
    for change in changes(db, user, view, index, forgot=forgot, assign=assign):
        item = change.item
        if change.fate == Fate.DELETED:
            stale.append(item)
            continue
        if change.hold:
            db.execute("UPDATE item SET state='held', rev=rev+1 WHERE photo_id=?", (item,))
            bump(db, user)
            continue
        db.execute("DELETE FROM document WHERE photo_id=?", (item,))
        db.execute("DELETE FROM tag WHERE photo_id=?", (item,))
        for memory, moment in change.documents.items():
            document(db, item, memory, moment, index)
        for subject, live in change.tags.items():
            tag(db, item, subject, live)
        for prior, owner in change.moved.items():
            moved[item, prior] = owner
        db.execute("UPDATE item SET state=CASE WHEN ? THEN 'asking' ELSE state END, "
                   "rev=rev+1 WHERE photo_id=?", (change.fate == Fate.REVIEW, item))
        bump(db, user)
    if moved:
        # Only a tag that left its card takes the incoming receipts with it.
        for item, _, owner, name in _tag_receipts(db, user):
            if person := moved.get((item, owner)):
                prefix = name.removesuffix(":" + item)
                db.execute("UPDATE meta SET name=? WHERE name=?", (f"{prefix}.{person}:{item}",
                                                                   name))
    return stale


def _index(db: sqlite3.Connection | None, user: str, view: LiveMoments, ids: list[str],
           subject: str | None) -> dict[str, object]:
    selected: dict[str, list[dict[str, object]]] = {mid: [] for mid in ids
                                                   if mid in view.memories}
    suggestions = {mid: sorted(view.memories[mid].subjects.intersection(view.subjects))
                   for mid in selected}
    counts: Counter[str] = Counter()
    tagged: list[dict[str, object]] = []
    has_attachments = False
    asking = 0
    if db is not None:
        for item, rev, width, height, state, permission in db.execute(
                "SELECT photo_id, rev, width, height, state, permission_confirmed FROM item "
                "WHERE user_id=? AND kind='attachment' AND state!='held' "
                "ORDER BY added_ms, photo_id", (user,)):
            tags = [row[0] for row in db.execute(
                "SELECT subject_id FROM tag WHERE photo_id=? ORDER BY subject_id", (item,))]
            counts.update(tags)
            asking += state == ASKING_STATE
            row: dict[str, object] = {
                "item_id": item, "rev": rev, "w": width, "h": height, "tags": tags,
                "state": state, "permission_confirmed": bool(permission)}
            if subject in tags:
                tagged.append(row)
            for mid, in db.execute("SELECT memory_id FROM document WHERE photo_id=?", (item,)):
                if mid in view.memories:
                    has_attachments = True
                if mid in selected:
                    selected[mid].append(row)
    return {"memories": selected, "subjects": dict(counts), "tagged": tagged,
            "has_attachments": has_attachments,
            "suggestions": suggestions, "asking": asking,
            "notice_needed": db is None or not noticed(db, user)}


class Attachments(MediaVault):
    """Memory links and their settled reads and writes in the shared vault."""

    def _attachment(self, user: str, view: LiveMoments, action: str,
                    request: Mapping[str, object], mark: str | None, seq: int | None,
                    ) -> dict[str, object]:
        if action == AttachmentAction.INDEX:
            ids = _ids(request.get("memory_ids", []), INDEX_SIZE, "memory_ids")
            subject = request.get("subject_id")
            if subject is not None and not isinstance(subject, str):
                raise PhotoError("invalid_request", "Expected a subject id")
            result = self._read(lambda db: _index(db, user, view, ids, subject),
                                _index(None, user, view, ids, subject))
            if self.set_aside():
                result["vault_set_aside"] = True
            return result
        if action == AttachmentAction.PUT:
            return self._upload(user, view, request, mark, seq)
        if action == AttachmentAction.THUMBS:
            items = _ids(request.get("item_ids"), THUMB_BATCH, "item_ids")
            return {"items": [row for item in items
                              if (row := self._image(user, item, thumbnail=True)) is not None]}
        item = request.get("item_id")
        if not isinstance(item, str) or not item:
            raise PhotoError("invalid_request", "Expected an item id")
        if action == AttachmentAction.GET:
            result = self._image(user, item, thumbnail=False)
        else:
            result = self._write(
                lambda db: self._edit(db, user, view, action, request, item))
        if result is None:
            raise PhotoError("photo_not_found", "No such photo")
        return result

    def _image(self, user: str, item: str, *, thumbnail: bool) -> dict[str, object] | None:
        part = "thumb" if thumbnail else "img"
        row = self._read(lambda db: db.execute(
            "SELECT i.wrapped_key, i.media_type, i.thumb_type, i.rev, p.data "
            "FROM item i JOIN part p USING (photo_id) WHERE i.user_id=? AND i.photo_id=? "
            "AND i.kind='attachment' AND i.state='shown' AND p.part=?",
            (user, item, part)).fetchone(), None)
        if row is None:
            return None
        seal = self._seal()
        key = seal.unwrap(row[0], user, item)
        raw = seal.open_part(key, row[4], user, item, part)
        content = base64.b64encode(raw).decode("ascii")
        kind = row[2] if thumbnail else row[1]
        return {"item_id": item, "rev": row[3], "media_type": kind,
                "thumb" if thumbnail else "image": f"data:{kind};base64,{content}"}

    def _upload(self, user: str, view: LiveMoments, request: Mapping[str, object],
                mark: str | None, seq: int | None) -> dict[str, object]:
        token = request.get("request_id")
        if token is not None and (not isinstance(token, str) or not 0 < len(token) <= 256):
            raise PhotoError("invalid_request", "Expected an upload request id")
        ids = _ids(request.get("memory_ids"), INDEX_SIZE, "memory_ids")
        tags = _ids(request.get("tags"), None, "tags")
        prefix = receipt = ""
        if token:
            key = self._store_key()
            identity = json.dumps(["upload", user, token]).encode()
            prefix = "upload:" + hmac.digest(key, identity, "sha256").hex() + ":"
            # Only the opaque, user-scoped spent id survives shredding. The
            # payload binding belongs to the upload row and goes with the picture.
            fields = json.dumps([prefix, request.get("image_b64"), request.get("thumb_b64"),
                                 sorted(ids), sorted(tags),
                                 request.get("permission_confirmed") is True]).encode()
            receipt = prefix + hmac.digest(key, fields, "sha256").hex()

        def retry(db: sqlite3.Connection) -> dict[str, object] | None:
            if not prefix or not db.execute(
                    "SELECT 1 FROM meta WHERE name=?", (prefix,)).fetchone():
                return None
            saved = db.execute(
                "SELECT photo_id, rev, bytes, state, request_key FROM upload JOIN item "
                "USING (user_id, photo_id) WHERE user_id=? AND request_key GLOB ?",
                (user, prefix + "*")).fetchone()
            if not saved:
                raise PhotoError("photo_gone", "This upload was removed and cannot be replayed")
            if saved[3] != SHOWN_STATE or saved[4] != receipt:
                raise PhotoError("photo_changed", "Check the photos again")
            return {"item_id": saved[0], "rev": saved[1], "bytes": saved[2]}

        # A forget may have removed the selected memory or a tag as well.
        if prefix and (prior := self._read(retry, None)):
            return prior
        if not ids or not view.memories.keys() >= set(ids):
            raise PhotoError("invalid_request", "Choose a readable memory")
        if not view.subjects.keys() >= set(tags):
            raise PhotoError("subject_not_found", "Choose a live subject")
        person = any(view.subjects[s].type == PERSON_TYPE for s in tags)
        if person and request.get("permission_confirmed") is not True:
            raise PhotoError("photo_permission_required", "Confirm each person's permission")
        picture, thumb = images(request)
        seal = self._seal()
        item = secrets.token_hex(16)

        def write(db: sqlite3.Connection) -> dict[str, object]:
            if prior := retry(db):
                return prior
            acknowledged = noticed(db, user)
            if not acknowledged and request.get("notice_acknowledged") is not True:
                raise PhotoError("photo_notice_required", "Read the photo notice first")
            if _full(db, user, ids):
                raise PhotoError("photo_limit_reached", "The photo limit has been reached")
            self._insert_item(db, user, ATTACHMENT_KIND, item, AESGCM.generate_key(
                bit_length=256), seal, picture=picture, thumb=thumb, rev=1, permission=person)
            if prefix:
                db.execute("INSERT INTO meta VALUES (?, 1)", (prefix,))
                db.execute("INSERT INTO upload VALUES (?, ?, ?)", (item, user, receipt))
            if not acknowledged:
                db.execute("UPDATE user_state SET notice_ms=?, notice_version=? "
                           "WHERE user_id=?", (self._clock_ms(), NOTICE_VERSION, user))
            index = passage_index(view)
            for mid in ids:
                document(db, item, mid, view.memories[mid], index)
            for subject in tags:
                tag(db, item, subject, view.subjects[subject])
            db.execute("UPDATE user_state SET settled=?, live_seq=? WHERE user_id=?",
                       (mark, seq, user))
            return {"item_id": item, "rev": 1, "bytes": len(picture[3])}

        result = self._write(write, create=True)
        assert result is not None
        return result

    def _adopt_attachment(self, db: sqlite3.Connection, record: AttachmentRecord,
                          view: LiveMoments, index: PassageIndex, matched: Mapping[int, str],
                          seal: PhotoKey) -> bool:
        links, user = record.links, record.user_id
        if len(matched) != len(links.tags) or db.execute(
                "SELECT 1 FROM item WHERE photo_id=?", (links.item_id,)).fetchone():
            return False
        memories: list[str] = []
        for anchor in links.anchors:
            memory = index.get(anchor.locators)
            if not anchor.unique and memory is None:
                matches = [key for key, moment in view.memories.items()
                           if moment.locators == anchor.locators
                           and _tie(key, moment) == anchor.tie]
                if len(matches) == 1 and anchor.locators in index:
                    memory = matches[0]
            elif not anchor.unique:
                return False
            if memory is None or memory in memories:
                return False
            memories.append(memory)
        if _full(db, user, memories):
            return False
        self._insert_item(
            db, user, ATTACHMENT_KIND, links.item_id, AESGCM.generate_key(bit_length=256), seal,
            picture=(record.media_type, record.width, record.height, record.picture),
            thumb=(record.thumb_type, record.thumb), rev=1, permission=False,
            added_ms=record.added_ms)
        for memory in memories:
            document(db, links.item_id, memory, view.memories[memory], index)
        for subject in matched.values():
            tag(db, links.item_id, subject, view.subjects[subject])
        if any(key.subject_type == PERSON_TYPE for key in links.tags):
            db.execute("UPDATE item SET state='asking' WHERE photo_id=?", (links.item_id,))
        return True

    def _edit(self, db: sqlite3.Connection, user: str, view: LiveMoments, action: str,
              request: Mapping[str, object], item: str) -> dict[str, object] | None:
        row = db.execute("SELECT rev, state, permission_confirmed FROM item WHERE user_id=? "
                         "AND photo_id=? AND kind='attachment' AND state!='held'",
                         (user, item)).fetchone()
        if row is None:
            return None
        rev = request.get("rev")
        if type(rev) is not int or rev != row[0]:
            raise PhotoError("photo_changed", "This photo changed. Open it again")
        if action == AttachmentAction.REMOVE:
            shred(db, [item])
            bump(db, user)
            return {"removed": True}
        # An imported person's photo must be confirmed before edits can change its tags.
        if row[1] == ASKING_STATE and not row[2] and db.execute(
                "SELECT 1 FROM tag WHERE photo_id=? AND subject_type='person'",
                (item,)).fetchone():
            if action != AttachmentAction.KEEP or request.get("permission_confirmed") is not True:
                raise PhotoError("photo_permission_required", "Confirm each person's permission")
            if not noticed(db, user):
                if request.get("notice_acknowledged") is not True:
                    raise PhotoError("photo_notice_required", "Read the photo notice first")
                db.execute("UPDATE user_state SET notice_ms=?, notice_version=? "
                           "WHERE user_id=?", (self._clock_ms(), NOTICE_VERSION, user))
            db.execute("UPDATE item SET permission_confirmed=1, permission_at_ms=?, "
                       "permission_notice=? WHERE photo_id=?",
                       (self._clock_ms(), NOTICE_VERSION, item))
        if action == AttachmentAction.KEEP and row[1] == ASKING_STATE:
            db.execute("UPDATE item SET state='shown' WHERE photo_id=?", (item,))
        elif action in {AttachmentAction.TAG, AttachmentAction.UNTAG}:
            subject = request.get("subject_id")
            if not isinstance(subject, str) or subject not in view.subjects:
                raise PhotoError("subject_not_found", "Choose a live subject")
            if action == AttachmentAction.TAG:
                if view.subjects[subject].type == PERSON_TYPE:
                    if request.get("permission_confirmed") is not True:
                        raise PhotoError("photo_permission_required", "Confirm their permission")
                    db.execute("UPDATE item SET permission_confirmed=1, permission_at_ms=?, "
                               "permission_notice=? WHERE photo_id=?",
                               (self._clock_ms(), NOTICE_VERSION, item))
                if db.execute("SELECT 1 FROM tag WHERE photo_id=? AND subject_id=?",
                              (item, subject)).fetchone():
                    raise PhotoError("invalid_request", "This subject is already tagged")
                tag(db, item, subject, view.subjects[subject])
            else:
                _untag(db, user, item, subject)
        else:
            raise PhotoError("invalid_request", "Unknown action for this photo")
        db.execute("UPDATE item SET rev=rev+1 WHERE photo_id=?", (item,))
        bump(db, user)
        return {"item_id": item, "rev": rev + 1}
