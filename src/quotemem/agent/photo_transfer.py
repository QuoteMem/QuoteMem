"""Figure choices and photos in ``<journal>.photos``, sealed under the journal key.

``quotemem export`` writes the data folder's photos and models (``agent.photos``) into a
file next to the journal, named after it with ``.photos`` added (`sidecar_path`), mode 600:
a header line, then one line per choice or photo, each sealed (AES-256-GCM) under the journal's key
and bound to its position and to the journal's digest (its ``end`` record's ``sha256``),
which the header names too. A photos file therefore opens only beside the journal it was
written with: one left from an earlier export of the same folder, under the same key, is
refused. A photo carries its subject only by the subject's stable key (the type and a
digest of each original message its memories quote, ``api.subject_reads``), never by the
store's subject id, which a rebuild changes, never by a name, and never with the consent
recorded with it (a rebuilt folder asks again). Memory photos keep the exact set of
passages per selected memory and stable keys for all confirmed tags. A missing or
ambiguous match drops the whole attachment. Moves carry the opaque request id of
the corresponding journal merge. Only a replayed merge can restore its receipt.

Only shown photos settled at the store's current forget mark and change count travel
(`photo_marks`, `change_seq`, `SubjectPhotos.records`). Rebuild matches the links to the
new store's live subjects and readable memories (`SubjectPhotos.adopt`).
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Final, cast

from pydantic import TypeAdapter

from quotemem.agent.attachments import AttachmentLinks, AttachmentRecord, MediaMove
from quotemem.agent.journal_key import JournalKey, JournalSealedV1
from quotemem.agent.media_vault import ATTACHMENT_KIND, PORTRAIT_KIND, images
from quotemem.agent.photos import (
    PHOTO_TYPES,
    USER_SUBJECT,
    FigureRecord,
    ModelRecord,
    PhotoRecord,
    VaultRecord,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file

_FIGURE_KIND: Final = "figure"
_MOVES: Final = TypeAdapter(tuple[MediaMove, ...])
SIDECAR_FORMAT: Final = "quotemem-export-photos/2"
SIDECAR_LABEL: Final = b"quotemem export photos v2"
_COUNTERS: Final = ("erase_epoch", "tombstone_seq", "consent_epoch")


def sidecar_path(journal: Path) -> Path:
    """The photos file of ``journal``."""
    return journal.with_name(journal.name + ".photos")


def photo_marks(connection: sqlite3.Connection, control_table: str,
                users: Mapping[str, str]) -> dict[str, str | None]:
    """Each user's forget mark as ``agent.photos`` keeps it, read from a store's Control
    counters (``AgentStore.forget_mark``); None when a counter cannot be read.

    Args:
        connection: The store file, read only.
        control_table: The Control table's name.
        users: Scope id to user id.
    """
    marks: dict[str, str | None] = {}
    for scope, user in users.items():
        values: list[int] = []
        for name in _COUNTERS:
            row = connection.execute(
                f'SELECT "value" FROM "{control_table}" WHERE "key" = ?',
                (f"{name}:{scope}",)).fetchone()
            decoded = None if row is None else _decoded(row[0])
            seq = cast(dict[str, object], decoded).get("seq") if isinstance(
                decoded, dict) else None
            if type(seq) is not int:
                break
            values.append(seq)
        marks[user] = ".".join(str(value) for value in values) if len(values) == 3 else None
    return marks


def change_seq(connection: sqlite3.Connection, control_table: str) -> int | None:
    """The store's ``commit_seq`` as ``AgentStore.change_seq`` reads it, from a store's
    Control counter; None when it cannot be read."""
    row = connection.execute(f'SELECT "value" FROM "{control_table}" WHERE "key" = ?',
                             ("commit_seq",)).fetchone()
    decoded = None if row is None else _decoded(row[0])
    seq = cast(dict[str, object], decoded).get("seq") if isinstance(decoded, dict) else None
    return seq if type(seq) is int else None


def _decoded(value: object) -> object:
    """A stored JSON column, which HeavenBase may encode as a JSON string, decoded."""
    for _ in range(3):
        if not isinstance(value, str):
            return value
        try:
            value = cast(object, json.loads(value))
        except ValueError:
            return None
    return value


def _encoded(record: VaultRecord) -> bytes:
    if isinstance(record, FigureRecord):
        return record.model_dump_json().encode("utf-8")
    fields: dict[str, object] = {
        "user_id": record.user_id, "added_ms": record.added_ms,
        "moves": record.moves,
        "picture": base64.b64encode(record.picture).decode("ascii"),
        "thumb": base64.b64encode(record.thumb).decode("ascii"),
    }
    if isinstance(record, AttachmentRecord):
        fields.update(kind=ATTACHMENT_KIND, links=record.links.model_dump(mode="json"))
    else:
        model = record.model
        fields.update(
            kind=PORTRAIT_KIND, type=record.subject_type, keys=sorted(record.subject_keys),
            is_user=record.is_user,
            model=None if model is None else {
                "provider": model.provider, "provider_model": model.provider_model,
                "rig": model.rig, "glb": base64.b64encode(model.glb).decode("ascii")})
    return json.dumps(fields, ensure_ascii=False).encode("utf-8")


def _bound(journal: str, position: int) -> bytes:
    return SIDECAR_LABEL + b"\0" + journal.encode("ascii") + b"\0" + str(position).encode(
        "ascii")


def write_sidecar(path: Path, records: Iterable[VaultRecord],
                  key: JournalKey, journal: str) -> tuple[int, int]:
    """Write ``records`` sealed under ``key`` and bound to ``journal`` (the journal's
    ``sha256``); ``(photos, models)``. The file is staged beside ``path`` and linked into
    place once complete, never replacing a file; nothing is written when there is no record.

    Raises:
        QuoteMemError: ``operation_conflict`` when ``path`` exists.
    """
    if path.exists() or path.is_symlink():
        raise QuoteMemError("operation_conflict", "The photos file already exists")
    staged = path.with_name(f".{path.name}.{os.getpid()}.partial")
    staged.unlink(missing_ok=True)
    photos = models = 0
    stream = None
    try:
        for position, record in enumerate(records):
            if stream is None:
                stream = os.fdopen(open_private_file(staged, os.O_CREAT | os.O_EXCL
                                                     | os.O_WRONLY), "wb")
                stream.write(json.dumps({"format": SIDECAR_FORMAT, "key_id": key.key_id,
                                         "journal": journal}).encode("ascii") + b"\n")
            sealed = key.seal(_encoded(record), _bound(journal, position))
            stream.write(sealed.model_dump_json().encode("ascii") + b"\n")
            photos += not isinstance(record, FigureRecord)
            models += isinstance(record, PhotoRecord) and record.model is not None
        if stream is not None:
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            stream = None
            # A hard link fails when ``path`` appeared meanwhile, so nothing is replaced.
            try:
                os.link(staged, path)
            except FileExistsError as error:
                raise QuoteMemError("operation_conflict",
                                    "The photos file already exists") from error
    finally:
        if stream is not None:
            stream.close()
        staged.unlink(missing_ok=True)  # Never a part of the photos left behind.
    return photos, models


def read_sidecar(path: Path, key: JournalKey, journal: str,
                 ) -> Iterator[VaultRecord]:
    """The photos of a sidecar written by `write_sidecar` for ``journal`` (the journal's
    ``sha256``), opened with ``key``; none when there is no file.

    Raises:
        QuoteMemError: ``schema_invalid`` for a file of another format, another key or
            another journal; ``parity_mismatch`` for a line that was changed or moved.
    """
    if not path.is_file() or path.is_symlink():
        return
    with path.open("rb") as stream:
        header = _object(stream.readline())
        if header is None or header.get("format") != SIDECAR_FORMAT:
            raise QuoteMemError("schema_invalid", "The photos file is not of this format")
        if header.get("key_id") != key.key_id:
            raise QuoteMemError("schema_invalid", "The photos file was sealed under another key")
        if header.get("journal") != journal:
            raise QuoteMemError("schema_invalid",
                                "The photos file was written with another journal")
        for position, line in enumerate(stream):
            sealed = JournalSealedV1.model_validate_json(line)
            fields = _object(key.open(sealed, _bound(journal, position)))
            if fields is None:
                raise QuoteMemError("schema_invalid", "A photo of the photos file is unreadable")
            yield _record(fields)


def _object(raw: bytes) -> dict[str, object] | None:
    try:
        value = cast(object, json.loads(raw))
    except ValueError:
        return None
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _record(fields: dict[str, object]) -> VaultRecord:
    try:
        if fields["kind"] == _FIGURE_KIND:
            return FigureRecord.model_validate_json(json.dumps(fields), strict=True)
        (media_type, width, height, picture), (thumb_type, thumb) = images({
            "image_b64": fields["picture"], "thumb_b64": fields["thumb"]})
        user, added = fields["user_id"], fields["added_ms"]
        if not isinstance(user, str) or not user or type(added) is not int:
            raise ValueError
        moves = _MOVES.validate_json(json.dumps(fields["moves"]), strict=True)
        if fields["kind"] == ATTACHMENT_KIND:
            links = AttachmentLinks.model_validate_json(json.dumps(fields["links"]), strict=True)
            if any(tag.is_user != (tag.subject_type == USER_SUBJECT) for tag in links.tags):
                raise ValueError
            return AttachmentRecord(user, links, media_type, thumb_type, width, height,
                                    added, picture, thumb, moves)
        if fields["kind"] != PORTRAIT_KIND:
            raise ValueError
        model = fields.get("model")
        carried = None
        if isinstance(model, dict):
            described = cast(dict[str, object], model)
            carried = ModelRecord(
                cast(str, described["provider"]), cast(str | None, described["provider_model"]),
                cast(str, described["rig"]),
                base64.b64decode(cast(str, described["glb"]), validate=True))
        subject_type = fields["type"]
        if subject_type not in PHOTO_TYPES:
            raise QuoteMemError("schema_invalid", "A photo of the photos file is unreadable")
        return PhotoRecord(
            user_id=user, subject_type=cast(str, subject_type),
            subject_keys=frozenset(cast(list[str], fields["keys"])),
            is_user=fields["is_user"] is True, media_type=media_type, thumb_type=thumb_type,
            width=width, height=height, added_ms=added, picture=picture, thumb=thumb,
            model=carried, moves=moves)
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, QuoteMemError):
            raise
        raise QuoteMemError("schema_invalid",
                            "A photo of the photos file is unreadable") from error
