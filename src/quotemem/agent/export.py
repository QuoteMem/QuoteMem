"""``quotemem export``: write an agent store's source journal (``quotemem.agent.journal``).

The export reads the store's SQLite file directly, read-only, under the store's
process lock (a running ``quotemem serve`` holds it, so the export refuses). It refuses
a folder in which a forget broke off as well: what that forget takes still stands in the
store, and only a start of the service finishes or ends it (`_settled`). It
reads only a few long-standing columns of six tables, by name, and ignores the
rest. The journal is for backup and rebuild within the same release:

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
  forget, the quoted ranges of each memory still shown, as current or as past, and its
  statement's digest, which the journal names as ``held`` so a rebuild's forgets keep what
  the store kept.

The privacy-data switch, as a start of the service would find it (``core.settings``), decides
what the export shows, as it decides what every answer of the service shows
(``agent.privacy``). With it off, each message is exported with its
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
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from quotemem.agent.exact_values import ExactValues
from quotemem.agent.journal import (
    FORGOTTEN_CONVERSATION,
    FORGOTTEN_MESSAGE,
    WITHHELD_MARKER,
    Forget,
    ForgottenVectors,
    JournalAddRefV1,
    JournalAddV1,
    JournalEndV1,
    JournalFinishedV1,
    JournalHeaderV1,
    JournalHeldV1,
    JournalMessageV1,
    JournalPersonFactV1,
    JournalPersonV1,
    JournalRemovedV1,
    JournalRetiredV1,
    JournalStoreV1,
    JournalWithheldV1,
    ReplayEntry,
    held_digest,
    journal_version,
    running_release,
    write_journal,
)
from quotemem.agent.journal_key import JournalKey, data_dir_key
from quotemem.agent.person_replay import person_request
from quotemem.agent.photo_copies import EXPORTED
from quotemem.agent.photo_transfer import change_seq, photo_marks, sidecar_path, write_sidecar
from quotemem.agent.photos import PHOTOS_FILE, MergeRequests, PhotoError, SubjectPhotos
from quotemem.agent.pii import mask_pii
from quotemem.agent.privacy import Privacy, Rules
from quotemem.agent.privacy_projection import Disclosure
from quotemem.agent.secret_registry import recorded_matchers, store_key, sweeps_unfinished
from quotemem.agent.secrets import REDACTION, SecretMatcher
from quotemem.agent.settings import no_store
from quotemem.api.subject_reads import message_key
from quotemem.core.clock import computer_ms, now_ms
from quotemem.core.controls import AddReviewV1, CounterV1, ForgetSeriesV1, OwedAddV1
from quotemem.core.entities import USER, EndedV1, SourceRole, is_sealed_statement
from quotemem.core.errors import QuoteMemError
from quotemem.core.forgotten_names import bearer_of
from quotemem.core.platform_files import (
    open_private_file,
    sqlite_uri,
    validate_private_path,
)
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL, PrivacyPosition
from quotemem.core.source_participants import SourceMetadataVersion
from quotemem.core.storage_faults import damage_in
from quotemem.identity.records import PersonDecisionV1
from quotemem.ingestion.late_message import carry_price
from quotemem.providers.keyring import LocalKeyring
from quotemem.store import forms
from quotemem.store.add_review import HeldReview, positions, review_key, review_of, tool_of
from quotemem.store.domain import PENDING_RUN_STATUSES
from quotemem.store.forget_values import opened_forms, opened_values, values_key
from quotemem.store.owed_adds import opened_request, retry_families
from quotemem.store.readable_effect import remaining
from quotemem.store.session_labels import session_labels
from quotemem.store.withheld_bytes import WithheldSeal, restore

if TYPE_CHECKING:
    from quotemem.store.finished import SampleMemory

EVIDENCE_TABLE: Final = "agent_memory_evidence"
CONTROL_TABLE: Final = "agent_memory_control"
TOMBSTONE_TABLE: Final = "agent_memory_tombstone"
MEMORY_TABLE: Final = "agent_memory_item"
REVISION_TABLE: Final = "agent_memory_revision"
LINK_TABLE: Final = "agent_memory_link"
RUN_TABLE: Final = "agent_memory_evolution_run"
ARTIFACT_TABLE: Final = "agent_memory_artifact"
"""HeavenBase's physical names of the eight entities an export reads."""

_EVIDENCE_COLUMNS: Final = (
    "scope_kind", "scope_id", "session_id", "request_id", "ordinal", "part_no", "kind",
    "state", "text", "byte_start", "source_observed_at", "ingested_at",
    "ingested_commit_seq", "withheld_spans",
)
_EVIDENCE_OPTIONAL: Final = ("object_id", "expires_at", "role",
                             "speaker_entity", "source_participant", "source_descriptor")
_TOMBSTONE_COLUMNS: Final = (
    "object_id", "scope_kind", "scope_id", "statement", "forget_run_id", "tombstone_seq",
    "created_at", "embedding", "embedding_space",
)
_TOMBSTONE_OPTIONAL: Final = (
    "statement_digest", "entity_id", "about_entity_ids", "source_evidence_ids",
)
_ENDED: Final[Mapping[str, Literal["update", "correct", "retract"]]] = {
    "superseded": "update", "corrected": "correct", "retracted": "retract",
}
"""An ended memory's lifecycle and the relation that ended it."""
_ROLES: Final[Mapping[str, SourceRole]] = {
    "user_message": "user", "assistant_message": "assistant", "system_message": "system",
    "tool_result": MESSAGE_ROLE_TOOL,
}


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
    after_write_ms: int | None = None
    attributed: bool = False
    undated_import: bool = False
    reviews: list[HeldReview] = field(default_factory=list[HeldReview])
    pieces: list[tuple[int, int, str | None, list[tuple[int, int]]]] = field(
        default_factory=lambda: [],
    )
    """(part_no, the part's first message byte, text or None when erased, withheld ranges
    relative to the part)."""


@dataclass(frozen=True)
class _Arrival:
    privacy: PrivacyPosition | None = None
    version: SourceMetadataVersion | None = None
    unattended: bool = False


@dataclass
class _Request:
    scope_id: str
    session_id: str
    request_id: str
    ingested_at: int
    ingested_commit_seq: int
    messages: dict[int, _Message] = field(default_factory=lambda: {})
    withheld: list[JournalWithheldV1] = field(default_factory=lambda: [])
    """By the stored message ordinal, until the export knows which messages it writes."""
    erased: int = 0
    arrived: _Arrival = _Arrival()
    finished: str | None = None


def _arrived(connection: sqlite3.Connection) -> dict[tuple[str, str, str], _Arrival]:
    """The privacy and chat settings recorded with each Add."""
    found: dict[tuple[str, str, str], _Arrival] = {}
    if not _columns(connection, RUN_TABLE):
        return found
    for scope_id, body in connection.execute(
            f'SELECT r."scope_id", a."body" FROM "{RUN_TABLE}" AS r '
            f'JOIN "{ARTIFACT_TABLE}" AS a ON a."object_id" = r."input_ref" '
            'WHERE r."run_kind" = ?', ("session_ingestion",)):
        fields = cast(dict[str, Any], _json(body))
        ids = fields["business_key"]
        found[scope_id, ids["session_id"], ids["request_id"]] = _Arrival(
            fields.get("privacy_data"), fields.get("source_metadata_version"),
            fields.get("replay_unattended", False))
    return found


def _waiting(connection: sqlite3.Connection, seal: Callable[[], WithheldSeal]) -> int:
    """Count unordered saves once, including during handoff to a retry."""
    if not _columns(connection, RUN_TABLE):
        return 0

    def owner(run_id: str) -> str | None:
        row = connection.execute(
            f'SELECT r.scope_id, r.admitted_consent_epoch, c.value FROM "{RUN_TABLE}" r '
            f'JOIN "{CONTROL_TABLE}" c ON c.key = ? || r.scope_id WHERE r.object_id = ?',
            ("consent_epoch:", run_id)).fetchone()
        if row is None or row[1] < CounterV1.model_validate(_json(row[2])).seq:
            return None
        return str(row[0])

    # The admission artifact belongs to the Run before it has an input_ref.
    pending = {family for run_id, family in connection.execute(
        f'SELECT r.object_id, r.idempotency_key FROM "{RUN_TABLE}" r '
        'WHERE r.run_kind = ? AND r.input_ref IS NULL AND r.status IN '
        f'({", ".join("?" * len(PENDING_RUN_STATUSES))}) '
        f'AND EXISTS (SELECT 1 FROM "{ARTIFACT_TABLE}" a WHERE a.created_by_run_id = r.object_id '
        'AND a.artifact_kind IN (?, ?))',
        ("session_ingestion", *PENDING_RUN_STATUSES, "run_input", "manifest"))
        if owner(run_id) is not None}
    sealed = 0
    for key, value in connection.execute(
            f'SELECT key, value FROM "{CONTROL_TABLE}" WHERE key >= ? AND key < ? '
            'AND updated_by_run_id IS NULL', ("add_owed:", "add_owed;")):
        owed = OwedAddV1.model_validate(_json(value))
        if (scope_id := owner(owed.run_id)) is None:
            continue
        if (request := opened_request(seal(), scope_id, key, owed)) is None:
            continue
        scope = ScopeV1(scope_kind="user", scope_id=scope_id)
        pending.difference_update(retry_families(scope, request))
        sealed += 1
    return len(pending) + sealed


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


def _render(message: _Message) -> tuple[str, _Located, list[int]]:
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
    inserted: set[int] = set()
    marker = False
    for run in runs:
        if run is None:
            if not marker:
                inserted.add(size)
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
    # Collapse adjacent cuts above, preserving a literal marker even beside a cut.
    marker_bytes = WITHHELD_MARKER.encode()
    markers: list[int] = []
    at = 0
    for number, before in enumerate(rendered.encode().split(marker_bytes)[:-1]):
        at += len(before)
        if at in inserted:
            markers.append(number)
        at += len(marker_bytes)

    def located(byte_start: int, byte_end: int) -> tuple[int, int] | None:
        for start, end, at in placed:
            if start <= byte_start and byte_end <= end:
                return at + byte_start - start, at + byte_end - start
        return None

    return rendered, located, markers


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
    waiting_adds: int = 0
    """Adds the store has saved and not read yet: a start of the service reads them."""


def _users(connection: sqlite3.Connection, *, erased: set[str] | None = None) -> dict[str, str]:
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
        if fields.get("scope_kind") == "user":
            scope = key.removeprefix("scope:")
            if isinstance(raw, str) and raw:
                users[scope] = raw
            elif erased is not None and fields.get("erased_binding"):
                erased.add(scope)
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
    end_at: EndedV1 | None
    """When an update ended it, from its own row; None in a store that recorded none."""
    history_from: int | None


_NO_END: Final = 2 ** 63
"""The ``retired_at`` of a memory that records no end time: no bound."""
type _Retired = Mapping[_MessageKey, list[_RetiredSpan]]
type _Held = dict[_MessageKey, list[JournalHeldV1]]
"""The original coordinates of intact quotes and the visible parts of cut quotes."""
type _Removed = dict[tuple[str, str, str], list[JournalRemovedV1]]
"""One citing Add per surviving memory with a cut in every support group."""
type _Quote = tuple[int, _MessageKey, int, int, list[tuple[int, int]]]
"""Support index, message, original range and cuts that overlap it."""


def _forgetting(connection: sqlite3.Connection) -> set[str]:
    """The user scopes that hold a tombstone: those a rebuild's safety pass reaches."""
    if not {"scope_kind", "scope_id"} <= _columns(connection, TOMBSTONE_TABLE):
        return set()
    return {str(scope) for (scope,) in connection.execute(
        f'SELECT DISTINCT "scope_id" FROM "{TOMBSTONE_TABLE}" WHERE "scope_kind" = ?',
        ("user",))}


def _memory_ranges(
    connection: sqlite3.Connection, users: Mapping[str, str], skips: ExportSkips,
) -> tuple[_Retired, _Held, _Removed]:
    """The quoted ranges of every memory that ended without a surviving successor, and
    those of every memory held, of the users who have a forget.

    A memory ``superseded``, ``corrected`` or ``retracted`` that no ``supersedes``
    link of a remaining, unerased memory names lost its successor to a forget or an
    erasure. Its head's quotes are returned in original message coordinates, with
    the relation its lifecycle names and when it ended. An update's end is the one
    the memory's row keeps (``MemoryRow.ended``). A range that overlaps a
    quote of a memory still active is left out (``skips.ambiguous_retired``): the
    words cannot tell the ended memory from the current one. A store without these
    tables has none.

    A memory of a user with a tombstone (`_forgetting`), active or ended, is held: its head's
    quotes are returned with its statement's digest (``journal.held_digest``). A forget in a
    rebuild reads the past ones too, and one that ended was current before.
    """
    tables = {name: _columns(connection, name) for name in (MEMORY_TABLE, REVISION_TABLE,
                                                             LINK_TABLE, EVIDENCE_TABLE)}
    needed = {
        MEMORY_TABLE: {"object_id", "scope_kind", "scope_id", "current_revision_id",
                       "lifecycle_state", "commit_seq", "retired_at", "ended", "history_from"},
        REVISION_TABLE: {"object_id", "memory_id", "snapshot"},
        LINK_TABLE: {"source_revision_id", "link_type", "target_key"},
        EVIDENCE_TABLE: {"object_id", "scope_id", "session_id", "request_id", "ordinal",
                         "state", "withheld_spans"},
    }
    if any(not tables[name] for name in (MEMORY_TABLE, REVISION_TABLE, LINK_TABLE)):
        return {}, {}, {}
    for name, columns in needed.items():
        if missing := sorted(columns - tables[name]):
            raise QuoteMemError(
                "schema_mismatch", f"The store's {name} table lacks {', '.join(missing)}",
            )
    located: dict[str, tuple[str, str, str, int, str] | None] = {}
    cuts: dict[str, list[tuple[int, int]]] = {}
    removed: _Removed = {}

    def quotes(scope: str, raw: object) -> Iterator[_Quote]:
        """The head's live quotes with their original indices into the support groups."""
        snapshot = _json(raw)
        spans = cast(dict[str, Any], snapshot).get("quote_spans") if isinstance(
            snapshot, dict) else None
        if not isinstance(spans, list):
            raise QuoteMemError("schema_mismatch", "A stored memory head has no readable quotes")
        for index, span in enumerate(cast(list[object], spans)):
            fields = cast(dict[str, Any], span) if isinstance(span, dict) else {}
            evidence, start, end = (fields.get("evidence_id"), fields.get("byte_start"),
                                    fields.get("byte_end"))
            if not (isinstance(evidence, str) and type(start) is int and type(end) is int):
                raise QuoteMemError("schema_mismatch", "A stored quote is malformed")
            if evidence not in located:
                row = connection.execute(
                    'SELECT "scope_id", "session_id", "request_id", "ordinal", "state", '
                    '"withheld_spans" '
                    f'FROM "{EVIDENCE_TABLE}" WHERE "object_id" = ?', (evidence,),
                ).fetchone()
                located[evidence] = None if row is None else (
                    str(row[0]), str(row[1]), str(row[2]), int(row[3]), str(row[4]))
                if row is not None:
                    cuts[evidence] = [
                        (part["byte_start"], part["byte_end"]) for part in _withheld(row[5])
                        if not part.get("review")
                    ]
            row = located[evidence]
            if row is None or row[0] != scope or row[4] in {"expired", "invalidated", "erased"}:
                continue
            yield index, row[:4], start, end, [
                (low, high) for low, high in cuts[evidence] if low < end and start < high]

    current: dict[_MessageKey, list[tuple[int, int]]] = {}
    held: _Held = {}
    forgetting = _forgetting(connection)
    cursor = connection.execute(
        'SELECT i."scope_id", i."object_id", i."lifecycle_state" = ?, r."snapshot", '
        'i."ended", i."history_from" '
        f'FROM "{MEMORY_TABLE}" AS i '
        f'JOIN "{REVISION_TABLE}" AS r ON r."object_id" = i."current_revision_id" '
        'WHERE i."scope_kind" = ? AND i."lifecycle_state" IN (?, ?, ?, ?) ORDER BY i."object_id"',
        ("active", "user", "active", *_ENDED),
    )
    for scope, memory, active, raw, end, floor in cast(
            Iterator[tuple[str, str, bool, object, object, int | None]], cursor):
        if scope not in users:
            continue
        snapshot = _json(raw)
        head = cast(dict[str, Any], snapshot) if isinstance(snapshot, dict) else {}
        statement = head.get("statement")
        remember = scope in forgetting or floor is not None
        digest = held_digest(statement) if (
            remember and isinstance(statement, str) and statement) else None
        spans = list(quotes(scope, raw))
        # A group can need several quotes. A single cut loses that group's support.
        live = {index for index, *_ in spans}
        cut = {index for index, _, _, _, overlaps in spans if overlaps}
        groups = [group for group in cast(list[list[int]], head.get("support_groups", []))
                  if group and live.issuperset(group)]
        if statement and groups and all(cut.intersection(group) for group in groups):
            source = next(key for index, key, *_ in spans if index in cut)
            removed.setdefault(source[:3], []).append(JournalRemovedV1(
                memory_id=memory, history_from=floor,
                end_at=None if end is None else EndedV1.model_validate(_json(end))))
        for _, key, start, stop, overlaps in spans:
            if active:
                current.setdefault(key, []).append((start, stop))
            if digest is None or overlaps and not active:
                continue
            for low, high in remaining([(start, stop)], overlaps):
                held.setdefault(key, []).append(JournalHeldV1(
                    message=key[3], byte_start=low, byte_end=high, statement=digest,
                    history_from=floor, fragment=bool(overlaps)))
    states = tuple(_ENDED)
    cursor = connection.execute(
        f'SELECT i."scope_id", i."lifecycle_state", i."commit_seq", i."retired_at", '
        f'r."snapshot", i."ended", i."history_from" FROM "{MEMORY_TABLE}" AS i '
        f'JOIN "{REVISION_TABLE}" AS r ON r."object_id" = i."current_revision_id" '
        f'WHERE i."scope_kind" = ? AND i."lifecycle_state" IN (?, ?, ?) '
        f'AND NOT EXISTS (SELECT 1 FROM "{LINK_TABLE}" AS l JOIN "{REVISION_TABLE}" AS s '
        f'ON s."object_id" = l."source_revision_id" JOIN "{MEMORY_TABLE}" AS o '
        f'ON o."object_id" = s."memory_id" WHERE l."link_type" = ? '
        f'AND l."target_key" = i."object_id" AND o."lifecycle_state" != ?) '
        f'ORDER BY i."object_id"',
        ("user", *states, "supersedes", "erased"),
    )
    found: dict[_MessageKey, list[_RetiredSpan]] = {}
    for scope, state, sequence, retired_at, raw, stored_end, floor in cast(
            Iterator[tuple[str, str, int, int | None, object, object, int | None]], cursor):
        if scope not in users:
            continue
        end_at = None if stored_end is None else EndedV1.model_validate(_json(stored_end))
        for _, key, start, end, _ in quotes(scope, raw):
            if any(start < other_end and other_start < end
                   for other_start, other_end in current.get(key, ())):
                skips.ambiguous_retired += 1
                continue
            found.setdefault(key, []).append(_RetiredSpan(
                start, end, _ENDED[state], int(sequence),
                _NO_END if retired_at is None else int(retired_at), end_at, floor))
    return found, held, removed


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


def _marked(rules: Rules) -> Callable[[str], ExactValues | None]:
    """The values of a user a forget marked and may not have removed yet."""
    def exact(user_id: str) -> ExactValues | None:
        matcher = rules.withheld(user_id)
        return None if matcher is None else matcher.exact

    return exact if rules.held else _unmarked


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


def _people(
    connection: sqlite3.Connection, entries: list[JournalAddV1], meta: list[tuple[str, int, int]],
    locators: Mapping[_MessageKey, str],
) -> MergeRequests:
    """Put each decision after its last Add, naming only surviving facts and spellings."""
    merges: MergeRequests = {}
    if "identity" not in _columns(connection, "agent_memory_entity"):
        return merges
    choices: list[tuple[str, str, PersonDecisionV1]] = []
    for scope, owner, raw in connection.execute(
        "SELECT scope_id, object_id, identity FROM agent_memory_entity WHERE state = 'active' "
        "AND identity IS NOT NULL"
    ):
        identity = cast(dict[str, Any], _json(raw))
        if identity:
            choices.extend((scope, owner, PersonDecisionV1.model_validate(d))
                           for d in identity.get("decisions", ()))
    for scope, owner, choice in sorted(choices, key=lambda row: row[2].sequence):
        place = next((i for i in reversed(range(len(meta))) if meta[i][0] == scope
                      and meta[i][1] <= choice.sequence), None)
        if place is None:
            continue
        facts: list[JournalPersonFactV1] = []
        for head in choice.heads:
            row = connection.execute(
                "SELECT r.snapshot FROM agent_memory_item i JOIN agent_memory_revision r "
                "ON r.object_id=i.current_revision_id WHERE i.object_id=? AND i.scope_id=? "
                "AND i.lifecycle_state != 'erased'", (head.memory_id, scope)).fetchone()
            if row is None:
                continue
            snapshot = cast(dict[str, Any], _json(row[0]))
            statement = snapshot["statement"]
            if not statement or is_sealed_statement(statement, snapshot["statement_digest"]):
                continue
            messages: set[str] = set()
            for span in snapshot["quote_spans"]:
                part = connection.execute(
                    "SELECT session_id, request_id, ordinal, withheld_spans FROM "
                    "agent_memory_evidence WHERE object_id=? AND scope_id=? AND state='active'",
                    (span["evidence_id"], scope)).fetchone()
                if part is None or any(
                    cut["byte_start"] < span["byte_end"] and span["byte_start"] < cut["byte_end"]
                    for cut in _withheld(part[3])
                ):
                    continue
                if key := locators.get((scope, part[0], part[1], part[2])):
                    messages.add(key)
            name = ""
            if choice.named == head.memory_id:
                name = statement[choice.start:choice.end]
            facts.append(JournalPersonFactV1(
                messages=sorted(messages), statement=held_digest(statement),
                kept=head.kept, moved=head.moved, spelling=held_digest(name) if name else None,
                length=len(name)))
        if any(f.kept for f in facts) and any(f.moved for f in facts):
            entry = entries[place]
            source, target = ((choice.other, owner) if choice.action == "merge"
                              else (owner, choice.other))
            key = entry.user_id, choice.action, source, target
            merges[key] = person_request(entry, len(entry.people))
            entry.people.append(JournalPersonV1(action=choice.action, facts=facts))
    return merges


def _finished(
    connection: sqlite3.Connection, request: _Request, entry: JournalAddV1,
    records: dict[str, SampleMemory], mask: Callable[[str], str] | None,
) -> JournalFinishedV1 | Literal["withdrawn"] | None:
    """Only original, still readable words may identify a packaged sample fact."""
    from quotemem.store.finished import bound_id, load_sample

    scope = request.scope_id
    if not records:
        records.update((bound_id(scope, 0, m.evidence.object_id), m)
                       for m in load_sample().memories)
    memory = records.get(request.finished or "")
    if not memory or not entry.came_from(memory):
        return None
    expected = memory.revision.snapshot
    if not entry.supports(memory) or mask and mask(expected.statement) != expected.statement:
        return "withdrawn"
    row = connection.execute(
        f'SELECT r.snapshot FROM "{MEMORY_TABLE}" AS i '
        f'JOIN "{REVISION_TABLE}" AS r ON r.object_id = i.current_revision_id '
        f'JOIN "{EVIDENCE_TABLE}" AS e ON e.scope_id = i.scope_id '
        'WHERE i.scope_id = ? AND i.object_id = ? AND e.object_id = ? '
        "AND i.lifecycle_state != 'erased' AND e.state = 'active'",
        (scope, bound_id(scope, 0, memory.item.object_id), request.finished)).fetchone()
    if not row:
        return "withdrawn"
    snapshot = forms.stored_object(row[0])
    if (snapshot.get("statement") != expected.statement
            or snapshot.get("pipeline_version") != expected.pipeline_version
            or snapshot.get("quote_spans") != [{
                "evidence_id": request.finished, "byte_start": 0,
                "byte_end": len(memory.quote.encode())}]):
        return None
    return JournalFinishedV1.capture(memory)


def _requests(
    connection: sqlite3.Connection, users: Mapping[str, str], erased: set[str], skips: ExportSkips,
    retired: _Retired, held: _Held, removed: _Removed,
    marked: Callable[[str], ExactValues | None] = _unmarked,
    private: Callable[[str], Callable[[str], str] | None] = _public,
    seal: Callable[[], WithheldSeal] | None = None,
    forgets: Sequence[Forget] = (), *, demo: bool = False,
) -> tuple[list[JournalAddV1], MergeRequests]:
    wordings: dict[str, set[str]] = {}
    statements: dict[str, list[dict[str, str]]] = {}
    for forget in forgets:
        statements.setdefault(forget.user_id, []).extend(
            {"statement": text} for text in forget.statements)
    requests: dict[tuple[str, str, str], _Request] = {}
    last_erased: _MessageKey | None = None
    arrived = _arrived(connection)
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
        if state == "erased" and row["scope_kind"] == "user" and row["scope_id"] in erased:
            # The parts of a message are consecutive, including after its user is gone.
            identity = (str(row["scope_id"]), str(row["session_id"]), str(row["request_id"]),
                        int(row["ordinal"]))
            if last_erased != identity:
                skips.erased_messages += 1
                last_erased = identity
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
                ingested_commit_seq=int(row["ingested_commit_seq"]),
                arrived=arrived.get(key, _Arrival()))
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
        details = cast(dict[str, Any], _json(row.get("source_descriptor")) or {})
        if demo and details.get("document_id"):
            from quotemem.store.finished import DOCUMENT_ID

            if details["document_id"] == DOCUMENT_ID:
                request.finished = row.get("object_id")
        if message.utc_offset_minutes is None:
            offset = details.get("utc_offset_minutes")
            message.utc_offset_minutes = offset if type(offset) is int else None
        message.after_write_ms = details.get("after_write_ms")
        message.attributed = details.get("attributed", False)
        message.undated_import = details.get("undated_import", False)
        if message.speaker is None:
            message.speaker = cast(str | None, row.get("speaker_entity"))
        if message.participant is None:
            participant = _json(row.get("source_participant"))
            message.participant = (
                cast(dict[str, Any], participant) if isinstance(participant, dict) else None
            )
        relative: list[tuple[int, int]] = []
        spans = _withheld(row["withheld_spans"])
        if (seal is not None and row.get("object_id") and (details.get("reviews")
                or any(span.get("review") for span in spans))
                and (row.get("expires_at") is None
                     or row["expires_at"] > now_ms())):
            stored = connection.execute(
                f'SELECT "value" FROM "{CONTROL_TABLE}" WHERE "key" = ?',
                (review_key(row["scope_id"], row["object_id"]),)).fetchone()
            decided = (AddReviewV1() if stored is None else
                       AddReviewV1.model_validate(_json(stored[0])))
            source = {**row, "source_descriptor": details, "role": role,
                      "withheld_spans": spans}
            for index in positions(source, decided):
                message.reviews.append(review_of(
                    seal(), source, index, tool_of(seal(), source, decided)))
        if seal is not None and spans and users[request.scope_id] in statements:
            text = (restore(seal(), {**row, "withheld_spans": spans})
                    if any(span.get("sealed") for span in spans) else str(row["text"]))
            raw = text.encode()
            for span in spans:
                if not span.get("review"):
                    phrase = raw[span["byte_start"] - start:span["byte_end"] - start].decode()
                    wordings.setdefault(request.scope_id, set()).add(phrase.strip())
        for span in spans:
            request.withheld.append(JournalWithheldV1(
                ordinal=ordinal, byte_start=span["byte_start"], byte_end=span["byte_end"],
                reason=FORGOTTEN_CONVERSATION if span.get("whole_conversation")
                else FORGOTTEN_MESSAGE if span.get("whole_message")
                else str(span.get("reason", "forgotten")),
            ))
            relative.append((span["byte_start"] - start, span["byte_end"] - start))
        message.pieces.append((int(row["part_no"]), start, cast(str, row["text"]), relative))
    entries: list[JournalAddV1] = []
    records: dict[str, SampleMemory] = {}
    meta: list[tuple[str, int, int]] = []
    locators: dict[_MessageKey, str] = {}
    pending: list[tuple[int, int, int, int, _RetiredSpan]] = []
    """(entry, message, rendered start, rendered end, span) of each placed retired quote."""
    labels = {scope: session_labels(scope, statements.get(user, []), wordings.get(scope, set()))
              for scope, user in users.items()}
    protected: set[tuple[str, str, str]] = set()
    for request in requests.values():
        exact = marked(users[request.scope_id])
        if exact is not None:
            _hide_marked(request, exact)
        shown = private(users[request.scope_id])
        if any(labels[request.scope_id](value) is None or exact and exact.hits(value)
               or shown and shown(value) != value
               for value in (request.session_id, request.request_id)):
            protected.add((users[request.scope_id], request.session_id, request.request_id))
        messages: list[JournalMessageV1] = []
        holding: set[JournalHeldV1] = set()
        places: dict[int, int] = {}
        """Each exported message's position in ``messages``, by its stored ordinal."""
        for ordinal, message in sorted(request.messages.items()):
            if all(text is None for _, _, text, _ in message.pieces):
                skips.erased_messages += 1
                continue
            content, located, markers = _render(message)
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
            for held_span in held.get(
                    (request.scope_id, request.session_id, request.request_id, ordinal), ()):
                place = located(held_span.byte_start, held_span.byte_end)
                if place is not None and place[1] > place[0]:
                    holding.add(held_span.model_copy(update={
                        "message": len(messages), "byte_start": place[0], "byte_end": place[1]}))
            places[ordinal] = len(messages)
            locators[request.scope_id, request.session_id, request.request_id, ordinal] = (
                message_key(request.session_id, request.request_id, len(messages)))
            messages.append(JournalMessageV1(
                role=message.role, content=content, markers=markers, timestamp=message.timestamp,
                after_write_ms=message.after_write_ms,
                undated_import=message.undated_import, attributed=message.attributed,
                utc_offset_minutes=message.utc_offset_minutes,
                speaker=message.speaker if message.role != "system" else None,
                source_participant=message.participant if message.role != "system" else None,
            ))
            messages[-1].reviews.extend(message.reviews)
        if messages:
            entries.append(JournalAddV1(
                user_id=users[request.scope_id], session_id=request.session_id,
                request_id=request.request_id, ingested_at_ms=request.ingested_at,
                privacy_data=request.arrived.privacy, messages=messages,
                source_metadata_version=request.arrived.version,
                unattended=request.arrived.unattended,
                # A message left out holds no marker, so it has no withheld range either.
                withheld=sorted((span.model_copy(update={"ordinal": places[span.ordinal]})
                                 for span in request.withheld if span.ordinal in places),
                                key=lambda span: (
                                    span.ordinal, span.byte_start, span.byte_end)),
                erased_parts=request.erased,
                source_removed=removed.get(
                    (request.scope_id, request.session_id, request.request_id), []),
                held=sorted(holding, key=lambda span: (
                    span.message, span.byte_start, span.byte_end, span.statement,
                    span.fragment, span.history_from or 0)),
            ))
            if request.finished:
                prepared = _finished(connection, request, entries[-1], records, shown)
                entries[-1] = entries[-1].model_copy(update={"finished": prepared})
            meta.append((request.scope_id, request.ingested_commit_seq, request.ingested_at))
    ended: dict[int, set[JournalRetiredV1]] = {}
    for index, message_at, byte_start, byte_end, span in pending:
        ended.setdefault(index, set()).add(JournalRetiredV1(
            message=message_at, byte_start=byte_start, byte_end=byte_end, ended=span.ended,
            after=_after(entries, meta, index, span), end_at=span.end_at,
            history_from=span.history_from,
        ))
    for index, spans in ended.items():
        entries[index] = entries[index].model_copy(update={"retired": sorted(
            spans, key=lambda span: (span.message, span.byte_start, span.byte_end,
                                     span.ended, span.after.session_id,
                                     span.after.request_id))})
    merges = _people(connection, entries, meta, locators)
    for entry in entries:
        if (entry.user_id, entry.session_id, entry.request_id) in protected or any(
                (entry.user_id, span.after.session_id, span.after.request_id) in protected
                for span in entry.retired):
            entry.protect_ids()
    return entries, merges


def _vector(raw: object) -> tuple[float, ...]:
    """A stored tombstone vector: HeavenBase keeps it as little-endian 64-bit floats."""
    if isinstance(raw, bytes) and raw and not len(raw) % 8:
        return struct.unpack(f"<{len(raw) // 8}d", raw)
    decoded = _json(raw)
    if isinstance(decoded, list) and decoded and all(
            isinstance(value, int | float) for value in cast(list[object], decoded)):
        return tuple(float(value) for value in cast(list[float], decoded))
    raise QuoteMemError("schema_mismatch", "A stored tombstone vector is malformed")


def _tombstone_sources(
    connection: sqlite3.Connection, stone: Mapping[str, Any],
) -> Iterator[dict[str, Any]]:
    """Read cited parts only when a statement needs a source check."""
    for source in cast(list[str], _json(stone.get("source_evidence_ids")) or []):
        row = connection.execute(
            f'SELECT kind, text, byte_start, withheld_spans FROM "{EVIDENCE_TABLE}" '
            "WHERE object_id=? AND scope_id=? AND state='active'",
            (source, stone["scope_id"])).fetchone()
        if row is not None:
            yield {"object_id": source, "scope_id": stone["scope_id"], "role": _ROLES.get(row[0]),
                   "text": row[1], "byte_start": row[2], "withheld_spans": _withheld(row[3])}


def _tombstone_vectors(
    connection: sqlite3.Connection, row: Mapping[str, Any], seal: Callable[[], WithheldSeal], *,
    stated: bool, statement: str,
) -> ForgottenVectors:
    """What a tombstone row kept besides its statement: its vector and space, the value
    vectors of its Control (``store.forget_values``), opened with the store's key, and whether
    its words are what a memory said: its Control says so, or its forget took a memory
    (``stated``)."""
    scope, tombstone = cast(str, row["scope_id"]), cast(str, row["object_id"])
    stored = connection.execute(
        f'SELECT "value" FROM "{CONTROL_TABLE}" WHERE "key" = ?',
        (values_key(scope, tombstone),)).fetchone()
    space, values, forms = "", (), None
    with_message = False
    if stored is not None:
        decoded = _json(stored[0])
        if not isinstance(decoded, dict):
            raise QuoteMemError("schema_mismatch", "A tombstone's stored values are malformed")
        data = cast(dict[str, Any], decoded)
        space, opened = opened_values(seal(), scope, tombstone, data)
        forms = opened_forms(seal(), scope, tombstone, data)
        values = tuple(tuple(value) for value in opened)
        stated = stated or bool(data.get("stated"))
        with_message = bool(data.get("with_message"))
    forms = carry_price(statement, forms, row, _tombstone_sources(connection, row),
                        lambda source: restore(seal(), source))
    about = cast(list[str], _json(row.get("about_entity_ids")) or [])
    bearer = bearer_of(row.get("entity_id", USER), about, statement)
    return ForgottenVectors(_vector(row["embedding"]), cast(str, row["embedding_space"]),
                            values, space, forms, stated, with_message, bearer)


def _memory_forgets(connection: sqlite3.Connection) -> frozenset[str]:
    """The Runs of the forgets that took a memory by its id."""
    if not _columns(connection, RUN_TABLE):
        return frozenset()
    return frozenset(run for run, in connection.execute(
        f'SELECT "object_id" FROM "{RUN_TABLE}" WHERE "run_kind" = ? AND "target_kind" = ?',
        ("forget", "memory")))


def _forgets(
    connection: sqlite3.Connection, users: Mapping[str, str], seal: Callable[[], WithheldSeal],
) -> list[Forget]:
    took = _memory_forgets(connection)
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
            statements[statement] = _tombstone_vectors(
                connection, row, seal, stated=key[1] in took, statement=statement)
        operations[key] = (min(at, int(row["created_at"])), statements)
    return [
        Forget(users[scope], at, tuple(statements), tuple(statements.values()))
        for (scope, _), (at, statements) in sorted(
            operations.items(), key=lambda item: item[1][0],
        )
        if statements
    ]


def hidden_forgets(entries: Sequence[ReplayEntry],
                   secrets: Callable[[str], SecretMatcher] | None, *,
                   pii: bool = False) -> list[ReplayEntry]:
    """``entries`` with the privacy data of each forgotten statement hidden: every value the
    user's matcher in ``secrets`` finds and, with ``pii``, each email address and phone
    number. Two statements that are the same then are one."""
    hidden: list[ReplayEntry] = []
    for entry in entries:
        if isinstance(entry, Forget):
            matcher = None if secrets is None else secrets(entry.user_id)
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
    from quotemem.agent.demo_control import installation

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
        demo=installation(data_dir) is not None,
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
    change_seq: int | None = None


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
    kept: bool = False
    """Whether the folder holds something from a Keep (``Rules.held``)."""
    merges: MergeRequests = field(default_factory=dict[tuple[str, str, str, str], str], repr=False)


def check_store_release(data_dir: Path, *, resuming: bool = False) -> None:
    """Check an existing store and upgrade space before setup, logging or provider calls."""
    from quotemem.agent.rebuild import require_complete, require_prepared

    folder = data_dir.expanduser()
    if os.path.lexists(folder):
        validate_private_path(folder, directory=True)
    database = folder / "workspace" / "memory.db"
    if not os.path.isfile(database) or not database.stat().st_size:
        if not resuming:
            require_complete(folder)
        return
    require_prepared(folder)
    workspace = database.parent
    with forms.reading(workspace, starting=True) as connection:
        forms.require_form(connection, starting=True)
        if resuming and forms.identify(connection)[1] == "older":
            raise QuoteMemError(
                "operation_conflict", "Finish this rebuild with the version that started it.")
        if not resuming:
            forms.check_space(workspace, connection)
            require_complete(folder)


def require_store_release(data_dir: Path) -> None:
    """Require a stopped store in the current form before an offline command.

    Raises:
        QuoteMemError: ``reference_missing`` when it holds no store, ``workspace_locked``
            while a service owns it, ``schema_mismatch`` for another form.
    """
    with _reading(data_dir):
        pass


def check_stopped_store(data_dir: Path) -> None:
    """Check a local command's store unless a running service owns it."""
    if (data_dir / "workspace" / "memory.db").is_file():
        try:
            require_store_release(data_dir)
        except QuoteMemError as error:
            if error.code != "workspace_locked":
                raise


def require_exportable(data_dir: Path) -> None:
    """Refuse a data directory an export refuses, before a rebuild writes anything.

    Raises:
        QuoteMemError: As `require_store_release`, and ``erasure_in_progress`` (`_settled`).
    """
    with _settled(data_dir):
        pass


def store_change_seq(data_dir: Path) -> int | None:
    """The change count of the store in ``data_dir`` (``agent.photo_transfer.change_seq``):
    the same as at an export (`ExportResult`) while nothing was told or forgotten since.

    Raises:
        QuoteMemError: As `require_exportable`.
    """
    with _settled(data_dir) as connection:
        return change_seq(connection, CONTROL_TABLE)


@contextmanager
def _reading(data_dir: Path) -> Iterator[sqlite3.Connection]:
    """A read-only connection to a stopped store in the current form.

    Raises:
        QuoteMemError: As `require_store_release`, ``workspace_unsafe`` for a database file that
            this user may not open, and ``parity_mismatch`` when a read finds it damaged.
    """
    from quotemem.agent.rebuild import require_complete

    workspace = data_dir.expanduser() / "workspace"
    if not (workspace / "memory.db").is_file():
        raise no_store(data_dir)
    with forms.reading(workspace) as connection:
        forms.require_form(connection)
        require_complete(workspace.parent)
        yield connection


@contextmanager
def _settled(data_dir: Path) -> Iterator[sqlite3.Connection]:
    """`_reading` of a folder in which every forget has ended. One that broke off left what it
    takes in the store, with no record an export could carry, and only a start of the service
    finishes it, or ends it where it took nothing: until then the folder is refused, as the
    listing of a stopped store refuses it (``agent.memories``). No start opens a store whose
    file is damaged, so the refusal of one names what helps there.

    Raises:
        QuoteMemError: ``erasure_in_progress`` for a folder with such a forget, or with a
            deletion of a user that broke off.
    """
    with _reading(data_dir) as connection:
        if forget_unfinished(connection) or sweeps_unfinished(data_dir.expanduser()):
            found = damage_in(connection)
            raise QuoteMemError("erasure_in_progress", (
                "A forget or a deletion of a user in this data directory has not ended, so what "
                "it takes still stands there. " + (
                    "Start QuoteMem on it and leave it running for a minute, or longer for a "
                    "user with many memories, which ends it. Then stop it and run this again"
                    if found is None else
                    f"No start can end it, for memory.db is damaged ({found}). `quotemem compact` "
                    "makes damaged indexes anew. Where that does not help, put a sound copy of "
                    "the data folder in its place")))
        yield connection


def forget_unfinished(connection: sqlite3.Connection) -> bool:
    """Whether an erasure or its maintenance holds a user of the store, a user is being deleted
    (``UserDeletionV1``), or an accepted selection has work left (``ForgetSeriesV1.unfinished``)."""
    held = connection.execute(
        f'SELECT 1 FROM "{CONTROL_TABLE}" WHERE "key" >= ? AND "key" < ? '
        'OR "key" >= ? AND "key" < ? OR "key" >= ? AND "key" < ? LIMIT 1',
        ("erasure:", "erasure;", "maintenance:", "maintenance;",
         "user_deletion:", "user_deletion;")).fetchone()
    return held is not None or any(
        ForgetSeriesV1.model_validate(_json(value)).unfinished(key)
        for key, value in connection.execute(
            f'SELECT "key", "value" FROM "{CONTROL_TABLE}" WHERE "key" >= ? AND "key" < ?',
            ("forget_series:", "forget_series;")))


def _masked(rules: Rules) -> Callable[[str], Callable[[str], str] | None]:
    """How an answer of the service shows a user's stored text (``privacy_projection``)."""
    view = rules.leaving()

    def private(user_id: str) -> Callable[[str], str] | None:
        masks = view.masks(Disclosure.STORED, user_id)
        return None if masks is None else masks[0]

    return private


def _written(entry: JournalAddV1, rules: Rules) -> JournalAddV1:
    """``entry`` with the position its words were written under (`Rules.written`). The marker of
    withheld words is read as one of a hidden value: neither is a value that was kept."""
    return entry.model_copy(update={"privacy_data": rules.written(
        entry.user_id, entry.privacy_data,
        [message.content.replace(WITHHELD_MARKER, REDACTION) for message in entry.messages],
        [message.speaker for message in entry.messages if message.speaker])})


def rebuilt_users(data_dir: Path) -> dict[str, str]:
    """Resolve scope ids for doctor even when the local service holds the store."""
    database = data_dir.expanduser() / "workspace" / "memory.db"
    validate_private_path(database)
    logged = database.with_name("memory.db-wal").exists()
    uri = sqlite_uri(database, "mode=ro" if logged else "immutable=1")
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        forms.require_form(connection)
        return _users(connection)


def listed_texts(data_dir: Path, memory_ids: Iterable[str],
                 position: str) -> dict[str, str]:
    """What the store's listing shows, with the privacy-data switch in ``position``, of the
    memories it still holds, by their ids.

    Raises:
        QuoteMemError: As `read_store`.
    """
    texts: dict[str, str] = {}
    with _reading(data_dir) as connection:
        rules = Privacy.of_folder(data_dir, position=position)
        users, private = _users(connection), _masked(rules)
        for memory_id in memory_ids:
            row = connection.execute(
                'SELECT i."scope_id", r."snapshot" '
                f'FROM "{MEMORY_TABLE}" AS i '
                f'JOIN "{REVISION_TABLE}" AS r ON r."object_id" = i."current_revision_id" '
                'WHERE i."object_id" = ? AND i."scope_kind" = ? '
                'AND i."lifecycle_state" IN (?, ?)',
                (memory_id, "user", "active", "superseded")).fetchone()
            user = None if row is None else users.get(str(row[0]))
            if row is None or user is None:
                continue
            snapshot = _json(row[1])
            head = cast(dict[str, Any], snapshot) if isinstance(snapshot, dict) else {}
            statement = head.get("statement")
            if isinstance(statement, str) and statement and not is_sealed_statement(
                    statement, str(head.get("statement_digest"))):
                mask = private(user)
                texts[memory_id] = statement if mask is None else mask(statement)
    return texts


def read_store(data_dir: Path, environment: Mapping[str, str] | None = None, *,
               position: str | None = None) -> StoreContent:
    """Read an agent store's journal entries without changing the store.

    Args:
        data_dir: The agent data directory (``workspace/`` inside it).
        environment: What a start of the service there would read; None asks the folder
            alone. With the privacy-data switch off, each message is exported as an answer
            shows it (``privacy_projection``).
        position: The position of that switch whatever the folder says (a rebuild's).

    Raises:
        QuoteMemError: ``reference_missing`` when it holds no store,
            ``workspace_locked`` while a service owns it, ``schema_mismatch`` for
            a store of another release (`require_store_release`) or tables an export
            cannot read, ``erasure_in_progress`` for one with an unfinished forget
            (`_settled`); the settings' refusals (``Privacy.of_folder``).
    """
    workspace = data_dir.expanduser() / "workspace"
    with _settled(data_dir) as connection:
        binding = _store_binding(data_dir.expanduser())
        rules = Privacy.of_folder(data_dir, environment, position=position)
        seal = cache(lambda: WithheldSeal(LocalKeyring.load(workspace / "tenant.key").digest))
        skips = ExportSkips(waiting_adds=_waiting(connection, seal))
        erased: set[str] = set()
        users = _users(connection, erased=erased)
        marks = photo_marks(connection, CONTROL_TABLE, users)
        seq = change_seq(connection, CONTROL_TABLE)
        forgets = _forgets(connection, users, seal)
        adds, merges = _requests(
            connection, users, erased, skips, *_memory_ranges(connection, users, skips),
            _marked(rules), _masked(rules), seal, forgets, demo=binding.demo)
        entries: list[ReplayEntry] = [
            *(_written(entry, rules) for entry in adds),
            *forgets,
        ]
    return StoreContent(binding, entries, skips, marks, seq,
                        redacted=rules.leaving().pii, kept=rules.held, merges=merges)


def export_store(
    data_dir: Path, out: Path, *, passphrase: str | None = None, key: JournalKey | None = None,
    environment: Mapping[str, str] | None = None, position: str | None = None,
    temporary: bool = False,
) -> ExportResult:
    """Export ``data_dir``'s store to a new journal file ``out`` (mode 0600), and its subject
    photos to ``<out>.photos`` (`export_photos`), with the privacy-data switch where
    ``environment`` and the folder, or ``position``, put it (`read_store`).

    The forgotten statements are sealed under ``key`` when given, else under a key
    derived from ``passphrase`` (a new salt), else under ``<data_dir>/journal.key``,
    which is created once the store has been read.

    Raises:
        QuoteMemError: As ``read_store``; ``operation_conflict`` when ``out`` or its photos
            file exists; ``schema_invalid`` for a short passphrase or an unreadable key file.
    """
    from quotemem.agent.demo_control import installation, lifecycle, separate

    folder = data_dir.expanduser()
    if installation(folder):
        separate(folder, out)
        with lifecycle(folder, environment):
            return _write_export(folder, out, passphrase, key, environment, position, temporary)
    return _write_export(folder, out, passphrase, key, environment, position, temporary)


def _write_export(data_dir: Path, out: Path, passphrase: str | None, key: JournalKey | None,
                  environment: Mapping[str, str] | None, position: str | None,
                  temporary: bool) -> ExportResult:
    for beside in (Path, sidecar_path):  # a folder, which has no file beside it, ends the first
        path = beside(out)
        if path.exists() or path.is_symlink():
            raise QuoteMemError("operation_conflict",
                                f"{path.name or path} already exists; name a new journal file")
    content = read_store(data_dir, environment, position=position)
    if content.store.demo and key is None and passphrase is None:
        raise QuoteMemError("input_required", "Use --passphrase-env VAR for a demo export. "
                            "Keep the passphrase to restore after clearing the demo.")
    key_file: Path | None = None
    if key is None:
        if passphrase is not None:
            key = JournalKey.from_passphrase(passphrase)
        else:
            key, key_file = data_dir_key(data_dir.expanduser())
    kept, folder = content.kept, data_dir.expanduser()
    # A forget's words hold what it forgot: every value the registry holds, forgotten ones too.
    entries = hidden_forgets(
        content.entries, recorded_matchers(folder, folder / "workspace") if kept else None,
        pii=content.redacted)
    header = JournalHeaderV1(
        exported_at_ms=computer_ms(), aml_version=running_release(),
        store=content.store, encryption=key.encryption, kept_secrets=True if kept else None,
        version=journal_version(entries),
    )
    end = write_journal(out, header, entries, key)
    photos, models, left_out = export_photos(data_dir.expanduser(), out, end.sha256, content,
                                             key, temporary=temporary)
    return ExportResult(end, content.skips, key.key_id, key_file, photos, models, left_out,
                        content.change_seq)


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
            content.marks, content.change_seq, merges=content.merges), key, journal_sha256)
        if written and not temporary:
            os.close(open_private_file(data_dir / EXPORTED, os.O_CREAT | os.O_WRONLY))
        return written, models, total - written
    except (sqlite3.DatabaseError, PhotoError):
        return 0, 0, 0  # A damaged photos file, or one under another key, is no part of it.
    finally:
        photos.close()
