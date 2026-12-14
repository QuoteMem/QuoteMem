"""``quotemem export``: write an agent store's source journal (``quotemem.agent.journal``).

The export reads the store's SQLite file directly, read-only, under the store's
process lock (a running ``quotemem serve`` holds it, so the export refuses). It
reads only a few long-standing columns of six tables, by name, and ignores the
rest, so a later release can still read a store an earlier release wrote, which is
what a rebuild across releases needs:

- Evidence: one row per stored message part, with its user scope, session,
  request, message position, text, withheld ranges, timestamps and UTC offsets;
- Control ``scope:<id>`` rows: the user id each scope was created for;
- Tombstones: the statement of every memory a forget retired, with its time; a statement a
  forget stored sealed is opened with the store's key file (``workspace/tenant.key``); and
  its vector, the vector's embedding space and the value vectors the forget kept in Control
  ``forget_values:{scope}:{tombstone}`` (``store.forget_values``), opened with the same key,
  which the journal seals with the statement so a rebuild in the same space never embeds
  the statement or its values again;
- Memories, their head revisions and ``supersedes`` links: the quoted ranges of each
  memory that ended without a surviving successor (its successor was forgotten or
  erased), and when it ended, which the journal names as ``retired`` so a rebuild
  ends it again at the same point of the replay. A range a memory still active
  also quotes is left out and counted (``ambiguous_retired``). For a user who has a
  forget, the quoted ranges of each memory still active and its statement's digest,
  which the journal names as ``held`` so a rebuild's safety pass keeps what the store
  kept.

The privacy-data setting (``QUOTEMEM_PRIVACY_DATA`` in the export's environment, else the
folder's saved one) decides what the export shows, as it decides what every answer of the
service shows (``agent.privacy_projection``). With it off, each message is exported with its
email addresses and phone numbers and, in a folder that kept privacy data, its kept secret
values replaced by their redactions, as the projection shows stored text; the quoted ranges the
journal names keep their place before the first redaction of a message and after its last, and
one between them is left out (`_redacted`). With it keep, a folder that kept secrets is exported
with them as stored. The header of a folder that kept secrets says ``kept_secrets``. Its
forgotten statements are exported with every value either detector finds and every value
its registry holds, forgotten ones too, replaced by ``[redacted credential]``, and with the
setting off with their email addresses and phone numbers redacted (`hidden_forgets`): a
forget's tombstone keeps the words of what it forgot, which a rebuild would send to the
providers and store again.

The forgotten statements are sealed in the journal (``quotemem.agent.journal_key``):
under ``<data dir>/journal.key``, made by the first export, or under a key derived
from a passphrase. An export containing pictures leaves an empty marker beside the
album for future forget notices. Neither write touches the store.

Nothing is opened through the HeavenBase runtime, no provider is called and no
byte of the store changes: a cleanly closed store is opened ``immutable``; one with
a write-ahead log left by a crash is read through that log without recovering it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import struct
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Final, Literal, cast
from urllib.request import pathname2url

from quotemem.agent.exact_values import ExactValues
from quotemem.agent.journal import (
    WITHHELD_MARKER,
    Forget,
    ForgottenVectors,
    JournalAddRefV1,
    JournalAddV1,
    JournalEndV1,
    JournalHeaderV1,
    JournalHeldV1,
    JournalMessageV1,
    JournalRetiredV1,
    JournalStoreV1,
    JournalWithheldV1,
    ReplayEntry,
    held_digest,
    journal_version,
    write_journal,
)
from quotemem.agent.journal_key import JournalKey, data_dir_key
from quotemem.agent.photo_copies import EXPORTED
from quotemem.agent.photo_transfer import change_seq, photo_marks, sidecar_path, write_sidecar
from quotemem.agent.photos import PHOTOS_FILE, PhotoError, SubjectPhotos
from quotemem.agent.pii import mask_pii
from quotemem.agent.privacy_projection import Disclosure, PrivacySnapshot
from quotemem.agent.secret_registry import marked_values, recorded_matchers, store_key
from quotemem.agent.secrets import KEEP_SECRETS_FILE, resolve_setting
from quotemem.core.entities import SourceRole, is_sealed_statement
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import OWNER_LOCK_NAME, exclusive_owner, open_private_file
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL
from quotemem.forget.hidden import ForgetRequestHiddenV2
from quotemem.forget.recall_hide import HiddenIndex
from quotemem.providers.keyring import LocalKeyring
from quotemem.store.forget_values import opened_values, values_key
from quotemem.store.withheld_bytes import WithheldSeal

EVIDENCE_TABLE: Final = "agent_memory_evidence"
CONTROL_TABLE: Final = "agent_memory_control"
TOMBSTONE_TABLE: Final = "agent_memory_tombstone"
MEMORY_TABLE: Final = "agent_memory_item"
REVISION_TABLE: Final = "agent_memory_revision"
LINK_TABLE: Final = "agent_memory_link"
"""HeavenBase's physical names of the six entities an export reads."""

_EVIDENCE_COLUMNS: Final = (
    "scope_kind", "scope_id", "session_id", "request_id", "ordinal", "part_no", "kind",
    "state", "text", "byte_start", "source_observed_at", "ingested_at",
    "ingested_commit_seq", "withheld_spans",
)
_EVIDENCE_OPTIONAL: Final = ("role", "speaker_entity", "source_participant", "source_descriptor")
_TOMBSTONE_COLUMNS: Final = (
    "object_id", "scope_kind", "scope_id", "statement", "forget_run_id", "tombstone_seq",
    "created_at", "embedding", "embedding_space",
)
_TOMBSTONE_OPTIONAL: Final = ("statement_digest",)
_ENDED: Final[Mapping[str, Literal["update", "correct", "retract"]]] = {
    "superseded": "update", "corrected": "correct", "retracted": "retract",
}
"""An ended memory's lifecycle and the relation that ended it."""
_ROLES: Final[Mapping[str, SourceRole]] = {
    "user_message": "user", "assistant_message": "assistant", "system_message": "system",
    "tool_result": MESSAGE_ROLE_TOOL,
}


def _aml_version() -> str:
    try:
        return version("quotemem")
    except PackageNotFoundError:
        return "unknown"


def _json(value: object) -> object:
    """Decode a stored JSON column, which HeavenBase may encode as a JSON string."""
    for _ in range(3):
        if not isinstance(value, str):
            return value
        try:
            value = json.loads(value)
        except ValueError:
            return value
    return value


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    rows = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
    return {cast(str, row[1]) for row in rows}


def _rows(
    connection: sqlite3.Connection, table: str, required: tuple[str, ...],
    optional: tuple[str, ...], order: str,
) -> Iterator[dict[str, Any]]:
    present = _columns(connection, table)
    if not present:
        return
    if missing := [name for name in required if name not in present]:
        raise QuoteMemError(
            "schema_mismatch", f"The store's {table} table lacks {', '.join(missing)}",
        )
    names = [*required, *(name for name in optional if name in present)]
    selected = ", ".join(f'"{name}"' for name in names)
    cursor = connection.execute(f'SELECT {selected} FROM "{table}" ORDER BY {order}')
    for row in cursor:
        yield dict(zip(names, cast(tuple[Any, ...], row), strict=True))


@dataclass
class _Message:
    role: SourceRole
    timestamp: int | None
    utc_offset_minutes: int | None
    speaker: str | None
    participant: dict[str, Any] | None
    pieces: list[tuple[int, int, str | None, list[tuple[int, int]]]] = field(
        default_factory=lambda: [],
    )
    """(part_no, the part's first message byte, text or None when erased, withheld ranges
    relative to the part)."""


@dataclass
class _Request:
    scope_id: str
    session_id: str
    request_id: str
    ingested_at: int
    ingested_commit_seq: int
    messages: dict[int, _Message] = field(default_factory=lambda: {})
    withheld: list[JournalWithheldV1] = field(default_factory=lambda: [])
    erased: int = 0


def _withheld(raw: object) -> list[dict[str, Any]]:
    value = _json(raw)
    if value is None:
        return []
    if not isinstance(value, list):
        raise QuoteMemError("schema_mismatch", "A stored withheld range list is malformed")
    spans: list[dict[str, Any]] = []
    for item in cast(list[object], value):
        if not isinstance(item, dict):
            raise QuoteMemError("schema_mismatch", "A stored withheld range is malformed")
        span = cast(dict[str, Any], item)
        if not (type(span.get("byte_start")) is int and type(span.get("byte_end")) is int):
            raise QuoteMemError("schema_mismatch", "A stored withheld range is malformed")
        spans.append(span)
    return spans


type _Located = Callable[[int, int], tuple[int, int] | None]
"""Maps an original message byte range to the rendered content's, or None."""


def _render(message: _Message) -> tuple[str, _Located]:
    """The message text with withheld ranges and erased parts replaced by the marker.

    Adjacent markers collapse into one. Also returns where a range of the original
    message's bytes lies in the rendered text: only a range inside one kept run of
    bytes, decoded unchanged, has a place there.
    """
    runs: list[tuple[int, int, str] | None] = []
    """Kept runs as (original start, original end, text), and markers as None."""
    for _, origin, text, ranges in sorted(message.pieces, key=lambda piece: piece[0]):
        if text is None:
            runs.append(None)
            continue
        data = text.encode("utf-8")
        cursor = 0
        for start, end in sorted(ranges):
            start, end = max(start, cursor), min(end, len(data))
            if end <= start:
                continue
            runs.extend(((origin + cursor, origin + start,
                          data[cursor:start].decode("utf-8", errors="replace")), None))
            cursor = end
        runs.append((origin + cursor, origin + len(data),
                     data[cursor:].decode("utf-8", errors="replace")))
    out: list[str] = []
    placed: list[tuple[int, int, int]] = []
    """(original start, original end, rendered start) of each kept run decoded unchanged."""
    size = 0
    marker = False
    for run in runs:
        if run is None:
            if not marker:
                out.append(WITHHELD_MARKER)
                size += len(WITHHELD_MARKER.encode("utf-8"))
            marker = True
            continue
        start, end, text = run
        if not text:
            continue
        encoded = len(text.encode("utf-8"))
        if encoded == end - start:
            placed.append((start, end, size))
        out.append(text)
        size += encoded
        marker = False
    rendered = "".join(out)
    doubled = WITHHELD_MARKER * 2
    if doubled in rendered:
        # The message's own text continues a marker: no range has a reliable place.
        while doubled in rendered:
            rendered = rendered.replace(doubled, WITHHELD_MARKER)
        placed = []

    def located(byte_start: int, byte_end: int) -> tuple[int, int] | None:
        for start, end, at in placed:
            if start <= byte_start and byte_end <= end:
                return at + byte_start - start, at + byte_end - start
        return None

    return rendered, located


def _redacted(content: str, located: _Located, mask: Callable[[str], str]) -> tuple[str, _Located]:
    """``content`` as ``mask`` shows it, and where a range of the original message's bytes lies
    in the new text: a range in the unchanged bytes before the first change keeps its place,
    one in the unchanged bytes after the last change moves with the change in length, and one
    that reaches a changed byte has none."""
    shown = mask(content)
    if shown == content:
        return content, located
    old, new = content.encode("utf-8"), shown.encode("utf-8")
    limit = min(len(old), len(new))
    head = 0
    while head < limit and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < limit - head and old[len(old) - 1 - tail] == new[len(new) - 1 - tail]:
        tail += 1
    shift = len(new) - len(old)

    def placed(byte_start: int, byte_end: int) -> tuple[int, int] | None:
        place = located(byte_start, byte_end)
        if place is None or place[1] <= head:
            return place
        if place[0] >= len(old) - tail:
            return place[0] + shift, place[1] + shift
        return None

    return shown, placed


@dataclass
class ExportSkips:
    """Rows an export leaves out, by reason; counts only."""

    expired_parts: int = 0
    non_message_parts: int = 0
    unknown_scope_parts: int = 0
    erased_messages: int = 0
    unplaced_retired: int = 0
    """Retired quotes a withheld range or an erased part left without a place."""
    ambiguous_retired: int = 0
    """Retired quotes a memory still active also quotes: left for the replay to judge."""


def _users(connection: sqlite3.Connection) -> dict[str, str]:
    users: dict[str, str] = {}
    present = _columns(connection, CONTROL_TABLE)
    if not {"key", "value"} <= present:
        raise QuoteMemError("schema_mismatch", "The store's control table is unreadable")
    cursor = connection.execute(
        f'SELECT "key", "value" FROM "{CONTROL_TABLE}" WHERE "key" >= ? AND "key" < ?',
        ("scope:", "scope;"),
    )
    for key, value in cast(Iterator[tuple[str, object]], cursor):
        decoded = _json(value)
        if not isinstance(decoded, dict):
            continue
        fields = cast(dict[str, Any], decoded)
        raw = fields.get("raw_external_id")
        if fields.get("scope_kind") == "user" and isinstance(raw, str) and raw:
            users[key.removeprefix("scope:")] = raw
    return users


type _Ended = Literal["update", "correct", "retract"]
type _MessageKey = tuple[str, str, str, int]
"""(scope, session, request, message ordinal)."""


@dataclass(frozen=True)
class _RetiredSpan:
    """A retired memory's quoted range of one message, and when the memory ended."""

    byte_start: int
    byte_end: int
    ended: _Ended
    commit_seq: int
    """The ending commit's sequence, or a later one that touched the memory."""
    retired_at: int


_NO_END: Final = 2 ** 63
"""The ``retired_at`` of a memory that records no end time: no bound."""
type _Retired = Mapping[_MessageKey, list[_RetiredSpan]]
type _Held = Mapping[_MessageKey, list[tuple[int, int, str]]]
"""Per message, (byte start, byte end, statement digest) of each quote of a held memory."""


def _forgetting(connection: sqlite3.Connection) -> set[str]:
    """The user scopes that hold a tombstone: those a rebuild's safety pass reaches."""
    if not {"scope_kind", "scope_id"} <= _columns(connection, TOMBSTONE_TABLE):
        return set()
    return {str(scope) for (scope,) in connection.execute(
        f'SELECT DISTINCT "scope_id" FROM "{TOMBSTONE_TABLE}" WHERE "scope_kind" = ?',
        ("user",))}


def _memory_ranges(
    connection: sqlite3.Connection, users: Mapping[str, str], skips: ExportSkips,
) -> tuple[_Retired, _Held]:
    """The quoted ranges of every memory that ended without a surviving successor, and
    those of every memory held, of the users who have a forget.

    A memory ``superseded``, ``corrected`` or ``retracted`` that no ``supersedes``
    link of a remaining, unerased memory names lost its successor to a forget or an
    erasure. Its head's quotes are returned in original message coordinates, with
    the relation its lifecycle names and when it ended. A range that overlaps a
    quote of a memory still active is left out (``skips.ambiguous_retired``): the
    words cannot tell the ended memory from the current one. A store without these
    tables has none.

    A memory still active of a user with a tombstone (`_forgetting`) is held: its head's
    quotes are returned with its statement's digest (``journal.held_digest``).
    """
    tables = {name: _columns(connection, name) for name in (MEMORY_TABLE, REVISION_TABLE,
                                                             LINK_TABLE, EVIDENCE_TABLE)}
    needed = {
        MEMORY_TABLE: {"object_id", "scope_kind", "scope_id", "current_revision_id",
                       "lifecycle_state", "commit_seq", "retired_at"},
        REVISION_TABLE: {"object_id", "memory_id", "snapshot"},
        LINK_TABLE: {"source_revision_id", "link_type", "target_key"},
        EVIDENCE_TABLE: {"object_id", "scope_id", "session_id", "request_id", "ordinal",
                         "state"},
    }
    if any(not tables[name] for name in (MEMORY_TABLE, REVISION_TABLE, LINK_TABLE)):
        return {}, {}
    for name, columns in needed.items():
        if missing := sorted(columns - tables[name]):
            raise QuoteMemError(
                "schema_mismatch", f"The store's {name} table lacks {', '.join(missing)}",
            )
    located: dict[str, tuple[str, str, str, int, str] | None] = {}

    def quotes(scope: str, raw: object) -> Iterator[tuple[_MessageKey, int, int]]:
        """The head's quotes of live Evidence of ``scope``, by message."""
        snapshot = _json(raw)
        spans = cast(dict[str, Any], snapshot).get("quote_spans") if isinstance(
            snapshot, dict) else None
        if not isinstance(spans, list):
            raise QuoteMemError("schema_mismatch", "A stored memory head has no readable quotes")
        for span in cast(list[object], spans):
            fields = cast(dict[str, Any], span) if isinstance(span, dict) else {}
            evidence, start, end = (fields.get("evidence_id"), fields.get("byte_start"),
                                    fields.get("byte_end"))
            if not (isinstance(evidence, str) and type(start) is int and type(end) is int):
                raise QuoteMemError("schema_mismatch", "A stored quote is malformed")
            if evidence not in located:
                row = connection.execute(
                    f'SELECT "scope_id", "session_id", "request_id", "ordinal", "state" '
                    f'FROM "{EVIDENCE_TABLE}" WHERE "object_id" = ?', (evidence,),
                ).fetchone()
                located[evidence] = None if row is None else (
                    str(row[0]), str(row[1]), str(row[2]), int(row[3]), str(row[4]))
            row = located[evidence]
            if row is None or row[0] != scope or row[4] in {"expired", "invalidated",
                                                            "erased"}:
                continue
            yield row[:4], start, end

    current: dict[_MessageKey, list[tuple[int, int]]] = {}
    held: dict[_MessageKey, list[tuple[int, int, str]]] = {}
    forgetting = _forgetting(connection)
    for scope, raw in cast(Iterator[tuple[str, object]], connection.execute(
        f'SELECT i."scope_id", r."snapshot" FROM "{MEMORY_TABLE}" AS i '
        f'JOIN "{REVISION_TABLE}" AS r ON r."object_id" = i."current_revision_id" '
        f'WHERE i."scope_kind" = ? AND i."lifecycle_state" = ? ORDER BY i."object_id"',
        ("user", "active"),
    )):
        if scope not in users:
            continue
        snapshot = _json(raw)
        statement = cast(dict[str, Any], snapshot).get("statement") if isinstance(
            snapshot, dict) else None
        digest = held_digest(statement) if scope in forgetting and isinstance(
            statement, str) and statement else None
        for key, start, end in quotes(scope, raw):
            current.setdefault(key, []).append((start, end))
            if digest is not None:
                held.setdefault(key, []).append((start, end, digest))
    states = tuple(_ENDED)
    cursor = connection.execute(
        f'SELECT i."scope_id", i."lifecycle_state", i."commit_seq", i."retired_at", '
        f'r."snapshot" FROM "{MEMORY_TABLE}" AS i JOIN "{REVISION_TABLE}" AS r '
        f'ON r."object_id" = i."current_revision_id" '
        f'WHERE i."scope_kind" = ? AND i."lifecycle_state" IN (?, ?, ?) AND NOT EXISTS ('
        f'SELECT 1 FROM "{LINK_TABLE}" AS l JOIN "{REVISION_TABLE}" AS s '
        f'ON s."object_id" = l."source_revision_id" JOIN "{MEMORY_TABLE}" AS o '
        f'ON o."object_id" = s."memory_id" WHERE l."link_type" = ? '
        f'AND l."target_key" = i."object_id" AND o."lifecycle_state" != ?) '
        f'ORDER BY i."object_id"',
        ("user", *states, "supersedes", "erased"),
    )
    found: dict[_MessageKey, list[_RetiredSpan]] = {}
    for scope, state, sequence, retired_at, raw in cast(
            Iterator[tuple[str, str, int, int | None, object]], cursor):
        if scope not in users:
            continue
        for key, start, end in quotes(scope, raw):
            if any(start < other_end and other_start < end
                   for other_start, other_end in current.get(key, ())):
                skips.ambiguous_retired += 1
                continue
            found.setdefault(key, []).append(_RetiredSpan(
                start, end, _ENDED[state], int(sequence),
                _NO_END if retired_at is None else int(retired_at)))
    return found, held


def _after(entries: list[JournalAddV1], meta: list[tuple[str, int, int]], quoting: int,
           span: _RetiredSpan) -> JournalAddRefV1:
    """The last Add of the quoting Add's user taken in before the memory ended.

    ``meta`` holds each entry's (scope, first commit sequence, ingested time) in
    journal order. An Add ingested by an earlier commit, and no later than the
    memory's end, came before it; the quoting Add itself always did.
    """
    scope = meta[quoting][0]
    chosen = quoting
    for index in range(quoting + 1, len(entries)):
        owner, sequence, ingested = meta[index]
        if owner != scope:
            continue
        if sequence >= span.commit_seq or ingested > span.retired_at:
            break
        chosen = index
    return JournalAddRefV1(session_id=entries[chosen].session_id,
                           request_id=entries[chosen].request_id)


def _unmarked(_: str) -> ExactValues | None:
    return None


def _public(_: str) -> Callable[[str], str] | None:
    return None


def _hide_marked(request: _Request, exact: ExactValues) -> None:
    """Withhold, in what an export writes of one request, each occurrence of a value a
    forget marked whose sweep may not have removed it yet (``secret_registry.marked_values``):
    the marker replaces it, as a withheld range of the store, reason ``forgotten_value``."""
    for ordinal, message in request.messages.items():
        pieces = [piece for piece in sorted(message.pieces, key=lambda piece: piece[1])
                  if piece[2] is not None]
        texts = [cast(str, piece[2]) for piece in pieces]
        for piece, text, hits in zip(pieces, texts, exact.joined_hits(texts), strict=True):
            for start, end, _ in hits:
                low = len(text[:start].encode("utf-8"))
                high = low + len(text[start:end].encode("utf-8"))
                piece[3].append((low, high))
                request.withheld.append(JournalWithheldV1(
                    ordinal=ordinal, byte_start=piece[1] + low, byte_end=piece[1] + high,
                    reason="forgotten_value"))


def _requests(
    connection: sqlite3.Connection, users: Mapping[str, str], skips: ExportSkips,
    retired: _Retired, held: _Held,
    marked: Callable[[str], ExactValues | None] = _unmarked,
    private: Callable[[str], Callable[[str], str] | None] = _public,
) -> list[JournalAddV1]:
    requests: dict[tuple[str, str, str], _Request] = {}
    for row in _rows(
        connection, EVIDENCE_TABLE, _EVIDENCE_COLUMNS, _EVIDENCE_OPTIONAL,
        '"ingested_commit_seq", "ingested_at", "scope_id", "session_id", "request_id", '
        '"ordinal", "part_no"',
    ):
        state = row["state"]
        if state in {"expired", "invalidated"}:
            skips.expired_parts += 1
            continue
        role = _ROLES.get(cast(str, row["kind"]))
        if role is None:
            skips.non_message_parts += 1
            continue
        if row["scope_kind"] != "user" or row["scope_id"] not in users:
            skips.unknown_scope_parts += 1
            continue
        key = (cast(str, row["scope_id"]), cast(str, row["session_id"]),
               cast(str, row["request_id"]))
        request = requests.get(key)
        if request is None:
            request = requests[key] = _Request(
                *key, ingested_at=int(row["ingested_at"]),
                ingested_commit_seq=int(row["ingested_commit_seq"]))
        ordinal = int(row["ordinal"])
        message = request.messages.get(ordinal)
        if message is None:
            message = request.messages[ordinal] = _Message(
                role=role,
                timestamp=None if row["source_observed_at"] is None
                else int(row["source_observed_at"]),
                utc_offset_minutes=None, speaker=None, participant=None,
            )
        start = int(row["byte_start"])
        if state == "erased":
            request.erased += 1
            message.pieces.append((int(row["part_no"]), start, None, []))
            continue
        # An erased part keeps none of these, so they come from the first part that has them.
        if message.utc_offset_minutes is None:
            descriptor = _json(row.get("source_descriptor"))
            offset = (cast(dict[str, Any], descriptor).get("utc_offset_minutes")
                      if isinstance(descriptor, dict) else None)
            message.utc_offset_minutes = offset if type(offset) is int else None
        if message.speaker is None:
            message.speaker = cast(str | None, row.get("speaker_entity"))
        if message.participant is None:
            participant = _json(row.get("source_participant"))
            message.participant = (
                cast(dict[str, Any], participant) if isinstance(participant, dict) else None
            )
        relative: list[tuple[int, int]] = []
        for span in _withheld(row["withheld_spans"]):
            request.withheld.append(JournalWithheldV1(
                ordinal=ordinal, byte_start=span["byte_start"], byte_end=span["byte_end"],
                reason=str(span.get("reason", "forgotten")),
            ))
            relative.append((span["byte_start"] - start, span["byte_end"] - start))
        message.pieces.append((int(row["part_no"]), start, cast(str, row["text"]), relative))
    entries: list[JournalAddV1] = []
    meta: list[tuple[str, int, int]] = []
    pending: list[tuple[int, int, int, int, _RetiredSpan]] = []
    """(entry, message, rendered start, rendered end, span) of each placed retired quote."""
    for request in requests.values():
        exact = marked(users[request.scope_id])
        if exact is not None:
            _hide_marked(request, exact)
        shown = private(users[request.scope_id])
        messages: list[JournalMessageV1] = []
        holding: set[JournalHeldV1] = set()
        for ordinal, message in sorted(request.messages.items()):
            if all(text is None for _, _, text, _ in message.pieces):
                skips.erased_messages += 1
                continue
            content, located = _render(message)
            if shown is not None:
                content, located = _redacted(content, located, shown)
            if not content.strip():
                continue
            for span in retired.get(
                    (request.scope_id, request.session_id, request.request_id, ordinal), ()):
                place = located(span.byte_start, span.byte_end)
                if place is None:
                    skips.unplaced_retired += 1
                    continue
                pending.append((len(entries), len(messages), place[0], place[1], span))
            # A held quote a withheld range or an erased part cuts has no place: the
            # memory quoting it is not named, and the safety pass reaches it as before.
            for byte_start, byte_end, digest in held.get(
                    (request.scope_id, request.session_id, request.request_id, ordinal), ()):
                if (place := located(byte_start, byte_end)) is not None and place[1] > place[0]:
                    holding.add(JournalHeldV1(message=len(messages), byte_start=place[0],
                                              byte_end=place[1], statement=digest))
            messages.append(JournalMessageV1(
                role=message.role, content=content, timestamp=message.timestamp,
                utc_offset_minutes=message.utc_offset_minutes,
                speaker=message.speaker if message.role != "system" else None,
                source_participant=message.participant if message.role != "system" else None,
            ))
        if messages:
            entries.append(JournalAddV1(
                user_id=users[request.scope_id], session_id=request.session_id,
                request_id=request.request_id, ingested_at_ms=request.ingested_at,
                messages=messages,
                withheld=sorted(request.withheld, key=lambda span: (
                    span.ordinal, span.byte_start, span.byte_end)),
                erased_parts=request.erased,
                held=sorted(holding, key=lambda span: (
                    span.message, span.byte_start, span.byte_end, span.statement)),
            ))
            meta.append((request.scope_id, request.ingested_commit_seq, request.ingested_at))
    ended: dict[int, set[JournalRetiredV1]] = {}
    for index, message_at, byte_start, byte_end, span in pending:
        ended.setdefault(index, set()).add(JournalRetiredV1(
            message=message_at, byte_start=byte_start, byte_end=byte_end, ended=span.ended,
            after=_after(entries, meta, index, span),
        ))
    for index, spans in ended.items():
        entries[index] = entries[index].model_copy(update={"retired": sorted(
            spans, key=lambda span: (span.message, span.byte_start, span.byte_end,
                                     span.ended, span.after.session_id,
                                     span.after.request_id))})
    return entries


def _vector(raw: object) -> tuple[float, ...]:
    """A stored tombstone vector: HeavenBase keeps it as little-endian 64-bit floats."""
    if isinstance(raw, bytes) and raw and not len(raw) % 8:
        return struct.unpack(f"<{len(raw) // 8}d", raw)
    decoded = _json(raw)
    if isinstance(decoded, list) and decoded and all(
            isinstance(value, int | float) for value in cast(list[object], decoded)):
        return tuple(float(value) for value in cast(list[float], decoded))
    raise QuoteMemError("schema_mismatch", "A stored tombstone vector is malformed")


def _tombstone_vectors(
    connection: sqlite3.Connection, row: Mapping[str, Any], seal: Callable[[], WithheldSeal],
) -> ForgottenVectors:
    """What a tombstone row kept besides its statement: its vector and space, and the value
    vectors of its Control (``store.forget_values``), opened with the store's key."""
    scope, tombstone = cast(str, row["scope_id"]), cast(str, row["object_id"])
    stored = connection.execute(
        f'SELECT "value" FROM "{CONTROL_TABLE}" WHERE "key" = ?',
        (values_key(scope, tombstone),)).fetchone()
    space, values = "", ()
    if stored is not None:
        decoded = _json(stored[0])
        if not isinstance(decoded, dict):
            raise QuoteMemError("schema_mismatch", "A tombstone's stored values are malformed")
        space, opened = opened_values(seal(), scope, tombstone, cast(dict[str, Any], decoded))
        values = tuple(tuple(value) for value in opened)
    return ForgottenVectors(_vector(row["embedding"]), cast(str, row["embedding_space"]),
                            values, space)


def _forgets(
    connection: sqlite3.Connection, users: Mapping[str, str], seal: Callable[[], WithheldSeal],
) -> list[Forget]:
    operations: dict[tuple[str, str], tuple[int, dict[str, ForgottenVectors]]] = {}
    for row in _rows(
        connection, TOMBSTONE_TABLE, _TOMBSTONE_COLUMNS, _TOMBSTONE_OPTIONAL,
        '"created_at", "tombstone_seq", "object_id"',
    ):
        if row["scope_kind"] != "user" or row["scope_id"] not in users:
            continue
        key = (cast(str, row["scope_id"]), cast(str, row["forget_run_id"]))
        at, statements = operations.setdefault(key, (int(row["created_at"]), {}))
        statement = cast(str, row["statement"])
        if is_sealed_statement(statement, cast(str, row.get("statement_digest", ""))):
            statement = seal().open_statement(key[0], cast(str, row["object_id"]), statement)
        if statement and statement not in statements:
            statements[statement] = _tombstone_vectors(connection, row, seal)
        operations[key] = (min(at, int(row["created_at"])), statements)
    return [
        Forget(users[scope], at, tuple(statements), tuple(statements.values()))
        for (scope, _), (at, statements) in sorted(
            operations.items(), key=lambda item: item[1][0],
        )
        if statements
    ]


def hidden_forgets(entries: Sequence[ReplayEntry], data_dir: Path, *, secrets: bool = True,
                   pii: bool = False) -> list[ReplayEntry]:
    """``entries`` with each forgotten statement's privacy data hidden: with ``secrets``, its
    kept values, every value either detector finds and every value the folder's registry
    holds for its user, forgotten ones too (`recorded_matchers`); with ``pii``, each email
    address and phone number."""
    matchers = recorded_matchers(data_dir, data_dir / "workspace") if secrets else None
    hidden: list[ReplayEntry] = []
    for entry in entries:
        if isinstance(entry, Forget):
            matcher = None if matchers is None else matchers(entry.user_id)
            masked: dict[str, ForgottenVectors | None] = {}
            for statement, vectors in zip(entry.statements, entry.carried(), strict=True):
                shown = statement if matcher is None else matcher.mask(statement)
                masked.setdefault(mask_pii(shown) if pii else shown, vectors)
            entry = Forget(entry.user_id, entry.at_ms, tuple(masked), tuple(masked.values())
                           if any(vectors is not None for vectors in masked.values()) else ())
        hidden.append(entry)
    return hidden


def _store_binding(data_dir: Path) -> JournalStoreV1:
    """The exported store's binding, read leniently from its own files."""
    def read(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        descriptor = open_private_file(path, os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as stream:
            try:
                value: object = json.loads(stream.read())
            except ValueError:
                return {}
        return cast(dict[str, Any], value) if isinstance(value, dict) else {}

    agent = read(data_dir / "agent.json")
    providers = read(data_dir / "workspace" / "workspace.json").get("providers")
    stored = cast(dict[str, Any], providers) if isinstance(providers, dict) else {}
    dimensions = agent.get("embedding_dimensions", stored.get("embedding_dimensions"))
    model = agent.get("embedding_model")
    mode = stored.get("add_mode")
    return JournalStoreV1(
        embedding_model=model if isinstance(model, str) else None,
        embedding_dimensions=dimensions if dimensions in (1024, 2048) else None,
        add_mode=mode if isinstance(mode, str) else None,
    )


@dataclass(frozen=True)
class ExportResult:
    """What an export wrote: its end record, what it left out and its key.

    Attributes:
        end: The journal's end record.
        skips: Rows left out, by reason.
        key_id: The sealing key's fingerprint.
        key_file: The data directory key's file; None for a passphrase or given key.
        photos: The portraits and attachments written beside the journal (``agent.photo_transfer``).
        models: The 3D models among them.
        photos_left_out: Hidden photos and photos not checked
            against the store's latest change before it stopped (`SubjectPhotos.left_out`).
    """

    end: JournalEndV1
    skips: ExportSkips
    key_id: str
    key_file: Path | None
    photos: int = 0
    models: int = 0
    photos_left_out: int = 0


@dataclass(frozen=True)
class StoreContent:
    """A store's journal records, in clear, the rows left out, each user's forget mark and the
    store's change count
    (``agent.photo_transfer.photo_marks``, ``change_seq``)."""

    store: JournalStoreV1
    entries: list[ReplayEntry]
    skips: ExportSkips
    marks: dict[str, str | None] = field(default_factory=dict[str, str | None])
    change_seq: int | None = None
    redacted: bool = False
    """Whether the messages were exported as a read shows them: the privacy-data setting off."""


def read_store(data_dir: Path, environment: Mapping[str, str] | None = None) -> StoreContent:
    """Read an agent store's journal entries without changing the store.

    Args:
        data_dir: The agent data directory (``workspace/`` inside it).
        environment: Where ``QUOTEMEM_PRIVACY_DATA`` is read, as a start of the service
            reads it; None reads only the folder's saved setting. With the setting off, each
            message is exported as an answer shows it (``privacy_projection``).

    Raises:
        QuoteMemError: ``reference_missing`` when it holds no store,
            ``workspace_locked`` while a service owns it, ``schema_mismatch`` for
            tables an export cannot read; the setting file's refusals (``resolve_setting``).
    """
    workspace = data_dir.expanduser() / "workspace"
    database = workspace / "memory.db"
    if not database.is_file():
        raise QuoteMemError("reference_missing", "No QuoteMem store is in this data directory")
    setting = resolve_setting(None, environment or {}, data_dir.expanduser(), write=False)
    with exclusive_owner(workspace):
        if not (workspace / OWNER_LOCK_NAME).is_file():
            raise QuoteMemError("reference_missing", "The store has no owner lock")
        logged = any(
            (workspace / f"memory.db{suffix}").exists() for suffix in ("-wal", "-shm")
        )
        uri = f"file:{pathname2url(str(database))}?" + ("mode=ro" if logged else "immutable=1")
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only = ON")
            skips = ExportSkips()
            users = _users(connection)
            # A replay journal carries whole messages and their coordinates. Wait for
            # the decision rather than emit a partial journal that cannot rebuild them.
            rows = connection.execute(
                f'SELECT "value" FROM "{CONTROL_TABLE}" WHERE "key" >= ? AND "key" < ?',
                ("forget_hidden:", "forget_hidden;"))
            pending = HiddenIndex((ForgetRequestHiddenV2.model_validate(_json(row[0]))
                                   for row in rows), now=time.time_ns() // 1_000_000)
            if any(pending.hidden(scope) for scope in users):
                raise QuoteMemError("index_rebuilding", "A forget request is pending")
            marks = photo_marks(connection, CONTROL_TABLE, users)
            seq = change_seq(connection, CONTROL_TABLE)
            kept = (data_dir.expanduser() / KEEP_SECRETS_FILE).exists()
            marked: Callable[[str], ExactValues | None] = (
                marked_values(data_dir.expanduser(), workspace) if kept else _unmarked)
            private: Callable[[str], Callable[[str], str] | None] = _public
            if not setting.keep:
                # As every answer of the service shows it (``privacy_projection``, stored
                # text): email addresses and phone numbers and, in a folder that kept privacy
                # data, its kept secret values hidden.
                matchers = (recorded_matchers(data_dir.expanduser(), workspace)
                            if setting.hidden else None)
                view = PrivacySnapshot(
                    keep=False, hidden=setting.hidden, withheld=lambda _user: None, pii=True,
                    stored=lambda user: None if matchers is None or user is None
                    else matchers(user))

                def private_of(user_id: str) -> Callable[[str], str] | None:
                    masks = view.masks(Disclosure.STORED, user_id)
                    return None if masks is None else masks[0]

                private = private_of
            entries: list[ReplayEntry] = [
                *_requests(connection, users, skips, *_memory_ranges(connection, users, skips),
                           marked, private),
                *_forgets(connection, users, cache(lambda: WithheldSeal(
                    LocalKeyring.load(workspace / "tenant.key").digest))),
            ]
    return StoreContent(_store_binding(data_dir.expanduser()), entries, skips, marks, seq,
                        redacted=not setting.keep)


def export_store(
    data_dir: Path, out: Path, *, passphrase: str | None = None, key: JournalKey | None = None,
    environment: Mapping[str, str] | None = None, temporary: bool = False,
) -> ExportResult:
    """Export ``data_dir``'s store to a new journal file ``out`` (mode 0600), and its subject
    photos to ``<out>.photos`` (`export_photos`), with the privacy-data setting
    ``environment`` and the folder decide (`read_store`).

    The forgotten statements are sealed under ``key`` when given, else under a key
    derived from ``passphrase`` (a new salt), else under ``<data_dir>/journal.key``,
    which is created once the store has been read.

    Raises:
        QuoteMemError: As ``read_store``; ``operation_conflict`` when ``out`` or its photos
            file exists; ``schema_invalid`` for a short passphrase or an unreadable key file.
    """
    photos_file = sidecar_path(out)
    for path in (out, photos_file):
        if path.exists() or path.is_symlink():
            raise QuoteMemError("operation_conflict",
                                f"{path.name} already exists; name a new journal file")
    content = read_store(data_dir, environment)
    key_file: Path | None = None
    if key is None:
        if passphrase is not None:
            key = JournalKey.from_passphrase(passphrase)
        else:
            key, key_file = data_dir_key(data_dir.expanduser())
    kept = (data_dir.expanduser() / KEEP_SECRETS_FILE).exists()
    entries = list(hidden_forgets(content.entries, data_dir.expanduser(), secrets=kept,
                                  pii=content.redacted) if kept or content.redacted
                   else content.entries)
    header = JournalHeaderV1(
        exported_at_ms=time.time_ns() // 1_000_000, aml_version=_aml_version(),
        store=content.store, encryption=key.encryption, kept_secrets=True if kept else None,
        version=journal_version(entries),
    )
    end = write_journal(out, header, entries, key)
    photos, models, left_out = export_photos(data_dir.expanduser(), out, end.sha256, content,
                                             key, temporary=temporary)
    return ExportResult(end, content.skips, key.key_id, key_file, photos, models, left_out)


def export_photos(data_dir: Path, journal: Path, journal_sha256: str, content: StoreContent,
                  key: JournalKey, *, temporary: bool = False) -> tuple[int, int, int]:
    """Write the data folder's photos beside ``journal`` (``agent.photo_transfer``),
    bound to the journal's digest, only of users settled at the store's current forget mark
    and change count; ``(photos, models, photos left out)``."""
    path = data_dir / PHOTOS_FILE
    if not path.is_file():
        return 0, 0, 0
    workspace = data_dir / "workspace"
    photos = SubjectPhotos(path, lambda: store_key(workspace), read_only=True)
    try:
        total, _ = photos.counts()
        written, models = write_sidecar(sidecar_path(journal), photos.records(
            content.marks, content.change_seq), key, journal_sha256)
        if written and not temporary:
            os.close(open_private_file(data_dir / EXPORTED, os.O_CREAT | os.O_WRONLY))
        return written, models, total - written
    except (sqlite3.DatabaseError, PhotoError):
        return 0, 0, 0  # A damaged photos file, or one under another key, is no part of it.
    finally:
        photos.close()
