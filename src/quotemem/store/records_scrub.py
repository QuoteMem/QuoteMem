"""The background scrub of the model records that showed forgotten words.

A forget withholds and overwrites the words it takes in the saved message, and stores the
earlier versions and the tombstone sealed (``store.sealed_rows``). What an Add recorded of a
model call stays beside them: its extraction replies, proposals, embedding entries and the
review records of its judge calls. Once a forget releases its fence, once an Add that
withheld a restated forgotten fact commits, and once an Add settles a candidate of an earlier
Add that waited for review in a scope a forget touched, its scope is queued here
(`pending_rows`, in the same transaction), and a background runner (`RecordsScrubRunner`)
deletes, for each ended Add owner of the scope that could have shown the forgotten content,
the records that did show it (`ForgottenBytes`):

- each extraction reply whose request showed a forgotten range, and each proposal that quotes
  one, states a tombstoned fact or came from such a request (a proposal a pending candidate
  still needs stays, with its embedding entries, until an Add settles that candidate);
- each embedding entry of a deleted proposal;
- the words of every Search query of the scope still kept (`RecordsScrub._hide_queries`, and
  `queue_queries` for a row not yet written): a plugin searches with the message that asks to
  forget before the forget, and may write the forgotten value as no memory does ("47-21" of a
  saved "4721"), so no comparison finds each; the row stays, as a later Search's does
  (``api.bench_search.kept_bundle``);
- each review record group of a judge call that showed a forgotten range or a version that
  states forgotten content, whole (``privacy_compensation._close_judge_records``).

Before the records leave, in the same transaction, the owner's content-free accounting is
merged into ``scrub:records:{s}:{owner}`` (the replies' call coordinates and the proposals'
positions and spans, their statement digests keyed), and each settled candidate whose proposal
leaves stores its statement digest keyed (``WithheldSeal.forgotten_key``), the one change a
settled candidate allows (``row_proofs._check_candidate``). Recovery of an owner and a repeated
Add read that accounting as they read a privacy erase's (``extraction_erasure``). Every
transaction that deletes records also advances the store-wide ``scrub_seq`` counter: a cloud
copy taken before it may hold what it deleted, so the copy is replaced (``cloud.service``).

The scrub is no erasure: it holds no fence and no erasure turn, so no read and no forget
waits for it. It reads only ended owners' records, outside the Writer mutex, and writes one
owner's transaction under it; it skips the scope while a forget of it is accepted, waits or
runs (``erasure_gate``), and while a forget's fence, a privacy owner or a deletion holds the
scope, which it checks under the Writer mutex before each write. It writes nothing while a
privacy erase of any user waits or runs: that erase's discovery and fence refuse a store any
other write changed meanwhile. Its state is its Controls:
``scrub:pending:{s}`` with the next owner to read, and ``scrub:queue``. Every transaction is
recomputed from stored rows, so a stop between two leaves exactly what the next pass finds
again; a pass looks at its stop before each transaction, and the runner resumes the queue
after the next start's readiness. A failed pass keeps the pending Control and is tried again
later. A clean stop of the service drains the queue once its Add owners have ended
(`RecordsScrubRunner.finish`), for at most `FINISH_SECONDS` and the transaction under way then.

Seal status is never read: a version is shown forgotten content only by what it holds (a
quote inside a forgotten range, a tombstoned statement or a forgotten keyword).

While kept privacy data is removed for good (``store.value_removal``), the same pass also
deletes each record that says one of the user's values or holds the plain digest of words that
did, what a unit's model was shown included, and gives the result list of a Search the digests
its rows have now. It leaves the scope alone until its rows are done.

The first start of this version on a store an earlier version wrote (`upgrade_store`, boot step
``store_scrub``, before the cold builds) overwrites the words that store's forgets withheld,
stores sealed the earlier versions its forgets and privacy erases changed and the tombstones'
statements, and queues every scope with a forget or an erase here.
"""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core import service_log
from quotemem.core.controls import (
    MAX_SCRUB_OWNERS,
    SCRUB_DONE_KEY,
    SCRUB_QUEUE_KEY,
    SCRUB_SEQ_KEY,
    CounterV1,
    ScrubDoneV1,
    ScrubPendingV1,
    ScrubQueueV1,
    ScrubRecordsV1,
    ScrubUpgradeV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_remainder import FORGET_REASONS
from quotemem.core.platform_files import (
    open_private_file,
    retry_store_file,
    sqlite_uri,
    validate_private_path,
)
from quotemem.core.query import QUERY_NOT_KEPT, QueryBundleV1
from quotemem.core.semantic import ScopeKind
from quotemem.store.catalog_proof import DATABASES
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    IndexedQuery,
    RevisionRows,
    ScopedRunRows,
    TombstoneRows,
)
from quotemem.store.search_rows import queue_of
from quotemem.store.value_removal import Leaving, leaving_of

if TYPE_CHECKING:
    from quotemem.core.extraction_context import ExtractContextV2
    from quotemem.core.extraction_records import ErasedExtractionV1
    from quotemem.core.neighbor_snapshot import NeighborSnapshotV1
    from quotemem.core.proposal import ProposalV2
    from quotemem.store.domain import RunKind
    from quotemem.store.privacy_compensation import RecordGroup
    from quotemem.store.writer import RowWrite, Writer

Row = dict[str, Any]
ENDED: Final = frozenset({"succeeded", "failed"})
"""An Add owner whose records the scrub may read: it never reads or writes them again."""
RETRY_MS: Final = 30_000
"""The wait after a failed pass; it doubles with each failure in a row, up to `MAX_RETRY_MS`."""
MAX_RETRY_MS: Final = 3_600_000
YIELD_SECONDS: Final = 120.0
"""How long the background scrub waits, at most, while Adds are under way (`RecordsScrubRunner`):
its reads compete with theirs, and an Add after a forget waited for a whole pass; past this it
runs beside them until its queue is done, so Adds that never stop, or come and go, do not hold
forgotten words at rest."""
YIELD_CHECK_SECONDS: Final = 0.25
"""How often the scrub looks for Adds under way, and how soon the runner first looks again at
a scope that gave way (`RecordsScrubRunner._run`)."""
IDLE_SECONDS: Final = 30.0
"""How often the runner looks at the queue without being woken, when no scope in it gave way."""
FINISH_SECONDS: Final = 4.0
"""The most a clean stop spends on the queue (`RecordsScrubRunner.finish`), besides the one
transaction under way then; what is left waits for the next start. The plugins' stop sends
SIGTERM and kills the service 15 s later, and the service's withdrawal can spend up to 10 s
joining the runner's thread (`RecordsScrubRunner.stop`) before the drain begins: 4 s keeps the
scrub inside the 5 s left, with a second for the stages after it and the store's close."""
_QUERY_ROWS: Final = 64
"""The Search deliveries one scrub transaction rewrites at most (a bundle holds up to 64 KiB)."""
_RECORD_ROWS: Final = 384
"""The records one scrub transaction deletes at most, whole groups at a time."""
COMPACTED_NAME: Final = "compacted.json"
"""The record ``quotemem compact`` leaves in the workspace folder once it has rewritten both
database files (``agent.compact``): ``{"compacted_at": <epoch milliseconds>}``."""
COMPACTING_NAME: Final = "compacting.json"
"""The marker ``quotemem compact`` keeps in the workspace folder while it runs:
``{"pid": <its process id>, "started_at": <epoch milliseconds>}``."""
COMPACT_SUFFIX: Final = ".compact"
"""The suffix of a database file's new copy while ``quotemem compact`` writes it."""
COMPACTION_LEFTOVERS: Final = (
    *(name + COMPACT_SUFFIX + log for name in DATABASES for log in ("", "-wal", "-shm",
                                                                     "-journal")),
    COMPACTED_NAME + ".pending", COMPACTING_NAME)
"""Every file a stopped ``quotemem compact`` can leave in the workspace folder, the marker
last: a new copy of a database file may hold every live row of the store as it was."""


# Triggers --------------------------------------------------------------------------------
def pending_rows(
    writer: Writer, scope_id: str, *, now: int, since_ms: int | None = None,
    owners: Sequence[str] = (), upgrade: bool = False,
) -> list[RowWrite]:
    """The Control rows that queue a scrub of ``scope_id``: its merged ``scrub:pending:{s}``
    and, when the scope is new to it, ``scrub:queue``. The caller writes them in its own
    transaction.

    A forget or an upgrade gives ``since_ms``: every ended Add owner created from then until
    ``now`` is read; the earliest ``since_ms`` and the latest ``now`` of such triggers bound
    that range. An Add that restated forgotten content or settled an earlier owner's candidate
    names ``owners``, which are read besides the range and never widen it; past
    `MAX_SCRUB_OWNERS` names they join the range, from the earliest one's creation. Each
    trigger advances the generation, so the pass reads the scope again. A trigger that changes
    the range restarts the pass from the first owner; one that only names owners keeps its
    cursor (``after``), and a named owner the cursor passed is read from the named list.
    """
    from quotemem.store.writer import RowWrite

    key = f"scrub:pending:{scope_id}"
    stored = writer.get_control(key)
    value = None if stored is None else ScrubPendingV1.model_validate(stored["value"])
    since = None if value is None else value.since_ms
    until = None if value is None else value.until_ms
    if since_ms is not None:
        since = since_ms if since is None else min(since, since_ms)
        until = now if until is None else max(until, now)
    named = sorted({*(() if value is None else value.owners), *owners})
    if len(named) > MAX_SCRUB_OWNERS:
        created = [run["created_at"] for run in writer.get_rows("run", named) if run is not None]
        earliest = min(created, default=0)
        since = earliest if since is None else min(since, earliest)
        until = now if until is None else max(until, now)
        named = []
    kept = value is not None and (since, until) == (value.since_ms, value.until_ms)
    merged = ScrubPendingV1(
        generation=1 if value is None else value.generation + 1, since_ms=since,
        until_ms=until, owners=named, after=value.after if kept and value else None,
        upgrade=(None if value is None else value.upgrade) or (
            ScrubUpgradeV1() if upgrade else None),
    )
    rows = [RowWrite("control", writer.materialize_control(
        key, merged.model_dump(mode="json", exclude_none=True),
        0 if stored is None else stored["version"] + 1, now))]
    queue = writer.get_control(SCRUB_QUEUE_KEY)
    scopes = [] if queue is None else ScrubQueueV1.model_validate(queue["value"]).scopes
    if scope_id not in scopes:
        rows.append(RowWrite("control", writer.materialize_control(
            SCRUB_QUEUE_KEY, {"scopes": [*scopes, scope_id]},
            0 if queue is None else queue["version"] + 1, now)))
    return rows


def queue_queries(writer: Writer, scope_id: str, *, now: int) -> None:
    """Queue the scope for the words of its Search queries alone, when one is still kept, and
    wake the runner: a forget's answer calls it, also one that took nothing or not all it was
    asked for, whose fence queues nothing (`pending_rows`). A Search's row that still waits
    for its write (``store.search_rows``) loses its words there: no later pass looks for it."""
    from quotemem.store.indexed import RecallDeliveries

    if (waiting := queue_of(writer)) is not None:
        waiting.hide_words(scope_id)
    registration = writer.get_control(f"scope:{scope_id}")
    if registration is None or not any(
            row["query_bundle"] is not None and row["query_bundle"]["query"] != QUERY_NOT_KEPT
            for row in _pages(writer, RecallDeliveries(
                scope_kind=registration["value"]["scope_kind"], scope_id=scope_id))):
        return
    with writer.write_scope():
        _, plan = writer.plan_rows(pending_rows(writer, scope_id, since_ms=now, now=now), None)
        writer.write_plan(plan)
    nudge(writer)


def queued_scopes(writer: Writer) -> list[str]:
    """The scopes with a pending scrub, oldest first."""
    queue = writer.get_control(SCRUB_QUEUE_KEY)
    return [] if queue is None else list(ScrubQueueV1.model_validate(queue["value"]).scopes)


def scrub_seq(writer: Writer) -> int:
    """How many scrub transactions have deleted records (`SCRUB_SEQ_KEY`); 0 before the first."""
    row = writer.get_control(SCRUB_SEQ_KEY)
    return 0 if row is None else CounterV1.model_validate(row["value"]).seq


def advanced_seq(writer: Writer, now: int) -> RowWrite:
    """``scrub_seq`` advanced: a copy taken before this transaction may hold what it deletes or
    rewrites (``cloud.service``)."""
    from quotemem.store.writer import RowWrite

    counter = writer.get_control(SCRUB_SEQ_KEY)
    return RowWrite("control", writer.materialize_control(
        SCRUB_SEQ_KEY, {"seq": scrub_seq(writer) + 1},
        0 if counter is None else counter["version"] + 1, now))


def outdate_copies(writer: Writer, now: int) -> None:
    """Have the cloud copy made anew: the folder gave up what an earlier copy still holds."""
    with writer.write_scope():
        _, plan = writer.plan_rows([advanced_seq(writer, now)], None)
        writer.write_plan(plan)


def compacted_at(root: Path) -> int | None:
    """When ``quotemem compact`` last rewrote the store in the workspace folder ``root``
    (`COMPACTED_NAME`), in epoch milliseconds; None when it never did or its record is not a
    private file this user can read."""
    try:
        descriptor = open_private_file(root / COMPACTED_NAME, os.O_RDONLY)
    except (OSError, QuoteMemError):
        return None
    try:
        with os.fdopen(descriptor, "rb") as stream:
            value: object = json.loads(stream.read(4096))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    found = cast(dict[str, object], value).get("compacted_at")
    return found if type(found) is int else None


def checkpoint_before_replace(database: Path) -> None:
    """No WAL from a previous lifetime may be replayed on the replacement."""
    for suffix in ("", "-wal", "-shm"):
        path = database.with_name(database.name + suffix)
        if os.path.lexists(path):
            validate_private_path(path)
    with closing(sqlite3.connect(sqlite_uri(database, "mode=rw"), uri=True)) as db:
        busy, frames, _ = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy or frames > 0:
            raise QuoteMemError("workspace_locked", "The store's log could not be emptied")
    for suffix in ("-wal", "-shm"):
        path = database.with_name(database.name + suffix)
        with suppress(FileNotFoundError):
            retry_store_file(partial(_unlink_leftover, path, emptied_wal=suffix == "-wal"))


def _unlink_leftover(path: Path, *, emptied_wal: bool = False) -> None:
    info = path.lstat()
    # Windows also reports access denied for a directory in a file's place.
    if stat.S_ISDIR(info.st_mode):
        raise IsADirectoryError(path)
    if emptied_wal and info.st_size:
        raise QuoteMemError("workspace_locked", "The store's log filled again")
    path.unlink()


def remove_compaction_leftovers(root: Path, *, keep: tuple[str, ...] = ()) -> list[str]:
    """Remove staging files under the exclusive owner, with the marker last.

    A pending upgrade keeps only its verified snapshot and receipt.

    Returns:
        The names removed.

    Raises:
        QuoteMemError: ``store_file_busy`` if Windows keeps a file open or
            ``workspace_unsafe`` for another failure to remove a leftover.
    """
    removed: list[str] = []
    for name in COMPACTION_LEFTOVERS:
        if name in keep:
            continue
        try:
            retry_store_file(partial(_unlink_leftover, root / name))
        except FileNotFoundError:
            continue
        except OSError as error:
            raise QuoteMemError(
                "workspace_unsafe", f"A stopped compaction left {name} beside the store, and it "
                "cannot be removed") from error
        removed.append(name)
    return removed


def scrub_status(writer: Writer) -> dict[str, object]:
    """The ``records_scrub`` section of ``/agent/status``: how many scopes wait, how many of
    them hold an earlier version's forgets, the last failure's code, and whether the store
    should be compacted; never content.

    A compaction is advised for a store whose earlier version had forgets
    (``scrub:v1``), until ``quotemem compact`` rewrites it after that upgrade: pages freed
    since then hold zeros."""
    pending = upgrade = 0
    error: str | None = None
    for scope_id in queued_scopes(writer):
        stored = writer.get_control(f"scrub:pending:{scope_id}")
        if stored is None:
            continue
        value = ScrubPendingV1.model_validate(stored["value"])
        pending += 1
        upgrade += value.upgrade is not None
        error = value.error_code or error
    done = writer.get_control(SCRUB_DONE_KEY)
    advised = False
    if done is not None and done["value"].get("forgets"):
        compacted = compacted_at(writer.runtime.root)
        advised = compacted is None or compacted < cast(int, done["value"]["upgraded_at"])
    return {"pending_scopes": pending, "upgrade_scopes": upgrade, "last_error": error,
            "compact_advised": advised}


# What showed forgotten content -----------------------------------------------------------
def _overlaps(start: int, end: int, ranges: Iterable[tuple[int, int]]) -> bool:
    return any(start < high and low < end for low, high in ranges)


class ForgottenBytes:
    """Which content of one scope is forgotten, read from stored content only.

    A part holds a forgotten range when one of its withheld ranges has a forget reason
    (`FORGET_REASONS`). A version or a proposal states forgotten content when it quotes
    inside such a range, its ``(entity, statement digest)`` has a tombstone, or one of its
    keywords carries a word only a forgotten statement says
    (``forget_admission.forgotten_keywords``). Whether a row is sealed is never read.
    """

    def __init__(self, writer: Writer, scope: tuple[str, str]) -> None:
        """Bind the scope; everything is read on first use and kept for this pass."""
        self.writer = writer
        self.scope = scope
        self._ranges: dict[str, tuple[tuple[int, int], ...]] = {}
        self._texts: dict[str, Row | None] = {}
        self._versions: dict[str, bool] = {}
        self._requests: dict[tuple[str, str], tuple[tuple[int, int], ...]] = {}
        self._tombstones: tuple[
            frozenset[tuple[str, str]], tuple[str, ...], frozenset[str]] | None = None

    def _evidence(self, evidence_id: str) -> Row | None:
        if evidence_id not in self._texts:
            self._texts[evidence_id] = self.writer.get_row("evidence", evidence_id)
        return self._texts[evidence_id]

    def ranges(self, evidence_id: str) -> tuple[tuple[int, int], ...]:
        """The forgotten byte ranges of one part, in message coordinates."""
        found = self._ranges.get(evidence_id)
        if found is None:
            row = self._evidence(evidence_id)
            found = self._ranges[evidence_id] = () if row is None else tuple(
                (span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]
                if span["reason"] in FORGET_REASONS)
        return found

    def holds(self, evidence_id: str) -> bool:
        """Whether this part has a forgotten range."""
        return bool(self.ranges(evidence_id))

    def _stones(self) -> tuple[frozenset[tuple[str, str]], tuple[str, ...], frozenset[str]]:
        if self._tombstones is None:
            from quotemem.store.withheld_bytes import opened_tombstones

            rows = list(opened_tombstones(self.writer, _pages(self.writer, TombstoneRows(
                scope_kind=cast(ScopeKind, self.scope[0]), scope_id=self.scope[1],
                after_tombstone_seq=0))))
            self._tombstones = (
                frozenset((row["entity_id"], row["statement_digest"]) for row in rows),
                tuple(row["statement"] for row in rows),
                frozenset(row["entity_id"] for row in rows),
            )
        return self._tombstones

    def tombstoned(self, entity_id: str | None, digest: str) -> bool:
        """Whether a forget's tombstone states this fact of this entity."""
        return (entity_id or "user", digest) in self._stones()[0]

    def tombstoned_entity(self, entity_id: str | None) -> bool:
        """Whether a tombstone of the scope is about this entity."""
        return entity_id is not None and entity_id in self._stones()[2]

    def _readable_quotes(self, spans: Sequence[Mapping[str, Any]]) -> list[str]:
        texts: list[str] = []
        for span in spans:
            row = self._evidence(span["evidence_id"])
            if row is None or row["state"] != "active" or _overlaps(
                    span["byte_start"], span["byte_end"], self.ranges(span["evidence_id"])):
                continue
            raw = cast(str, row["text"]).encode("utf-8")
            base = cast(int, row["byte_start"])
            texts.append(raw[span["byte_start"] - base:span["byte_end"] - base].decode(
                "utf-8", "replace"))
        return texts

    def states(self, statement: str, digest: str, entity_id: str | None,
               keywords: Sequence[str], spans: Sequence[Mapping[str, Any]]) -> bool:
        """Whether a version or a proposal with these fields states forgotten content."""
        from quotemem.store.forget_admission import forgotten_keywords

        if any(_overlaps(span["byte_start"], span["byte_end"], self.ranges(span["evidence_id"]))
               for span in spans):
            return True
        if self.tombstoned(entity_id, digest):
            return True
        forgotten = self._stones()[1]
        return bool(forgotten and keywords and forgotten_keywords(
            statement, keywords, forgotten, self._readable_quotes(spans)))

    def quoted(self, revision_id: str) -> bool:
        """Whether a version states forgotten content (opened by the codec). A version no
        longer stored does: only a forget deletes versions of a scope that still exists, with
        the memory it forgot."""
        found = self._versions.get(revision_id)
        if found is None:
            row = self.writer.get_row("revision", revision_id)
            if row is None:
                found = True
            else:
                snapshot = row["snapshot"]
                found = self.states(snapshot["statement"], snapshot["statement_digest"],
                                    snapshot.get("entity_id"), snapshot.get("keywords", ()),
                                    snapshot["quote_spans"])
            self._versions[revision_id] = found
        return found

    def proposal_states(self, body: ProposalV2) -> bool:
        """Whether a proposal states forgotten content."""
        primary = body.anchors[0]
        entity = "user" if primary.kind == "user" else getattr(primary, "entity_id", None)
        return self.states(body.statement, body.statement_digest, entity, body.keywords,
                           [span.model_dump(mode="json") for span in body.quote_spans])

    def _shown_range(self, evidence_id: str, start: int, end: int,
                     withheld: Mapping[str, tuple[tuple[int, int], ...]]) -> bool:
        covered = withheld.get(evidence_id, ())
        return any(start < high and low < end and not any(
            c_low <= low and high <= c_high for c_low, c_high in covered)
            for low, high in self.ranges(evidence_id))

    def in_request(self, session_id: str, request_id: str, first_ordinal: int, pin: int) -> bool:
        """Whether a message of one request, from ``first_ordinal`` on and received by ``pin``,
        holds a forgotten range: what a previous batch rendered from that request."""
        from quotemem.core.query import ScopeV1

        key = (session_id, request_id)
        found = self._requests.get(key)
        if found is None:
            reader = self.writer.indexed_reader()
            scope = ScopeV1(scope_kind=cast(ScopeKind, self.scope[0]), scope_id=self.scope[1])
            coordinates: list[tuple[int, int]] = []
            after: str | None = None
            while True:
                page = reader.session_source_coordinates(scope, session_id, request_id,
                                                         after=after)
                coordinates += [(row["ordinal"], row["ingested_commit_seq"]) for row in page
                                if self.holds(row["object_id"])]
                if len(page) < 128:
                    break
                after = page[-1]["object_id"]
            found = self._requests[key] = tuple(coordinates)
        return any(ordinal >= first_ordinal and ingested <= pin for ordinal, ingested in found)

    def shown_by(self, context: ExtractContextV2) -> bool:
        """Whether a unit's request showed forgotten content: a forgotten range of one of its
        fresh parts that its own selection did not withhold, or other context that did."""
        withheld = _withheld_of(context)
        return any(
            self._shown_range(binding.evidence_id, 0, 1 << 40, withheld)
            for binding in context.unit.member_bindings
        ) or self.context_shown_by(context)

    def context_shown_by(self, context: ExtractContextV2) -> bool:
        """Whether forgotten content outside the unit's fresh parts reached its request: a
        tail or bound range, a message of its previous batch, a catalog name of a version
        stating forgotten content (or a name since removed of an entity a tombstone is
        about), or a context memory version stating forgotten content."""
        withheld = _withheld_of(context)
        fresh = {binding.evidence_id for binding in context.unit.member_bindings}
        spans = [(span.evidence_id, span.byte_start, span.byte_end) for span in context.tail]
        spans += [(binding.evidence_id, binding.byte_start, binding.byte_end)
                  for binding in context.bindings]
        if any(evidence_id not in fresh and self._shown_range(evidence_id, start, end, withheld)
               for evidence_id, start, end in spans):
            return True
        for entry in context.catalog:
            for identity in entry.name_row_ids:
                name = self.writer.get_row("entity_name", identity)
                if name is None and self.tombstoned_entity(entry.entity_id) or (
                        name is not None and self.quoted(name["naming_revision_id"])):
                    return True
        previous = context.previous
        if previous is not None and self.in_request(
                previous.session_id, previous.request_id, previous.first_kept_ordinal,
                context.read_view_commit_seq):
            return True
        return any(self.quoted(memory.revision_id) for memory in context.memories)


def _withheld_of(context: ExtractContextV2) -> dict[str, tuple[tuple[int, int], ...]]:
    return {ranges.evidence_id: tuple((item.byte_start, item.byte_end) for item in ranges.ranges)
            for ranges in context.withheld}


def _pages(writer: Writer, query: IndexedQuery) -> Iterator[Row]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        yield from page
        if len(page) < MAX_PAGE_SIZE:
            return
        after = page[-1]["object_id"]


# Selection -----------------------------------------------------------------------------
def needed_proposals(writer: Writer, scope: tuple[str, str]) -> frozenset[str]:
    """The proposals of the scope's pending candidates: re-entry reads them."""
    return frozenset(row["proposal_ref"] for row in _pages(writer, CandidateRows(
        scope_kind=cast(ScopeKind, scope[0]), scope_id=scope[1], status="pending")))


def owner_records(
    writer: Writer, owner_run_id: str, forgotten: ForgottenBytes, needed: frozenset[str],
    leaving: Leaving | None = None,
) -> tuple[frozenset[str], frozenset[tuple[str, int, int]]]:
    """The extraction records of one ended Add owner that showed forgotten content, and the
    positions whose proposals leave.

    A reply leaves when its unit's request showed some; a proposal when it states some,
    when context outside its fresh parts showed some, or when its unit showed some and no
    pending candidate needs it; an embedding entry when a proposal it embeds leaves and no
    needed proposal uses it. With ``leaving`` a record that holds what it names counts as one
    that showed some, and what such a unit's model was shown leaves with the rest.
    """
    from quotemem.core.extraction_context import ExtractContextV2
    from quotemem.core.inference import StoredInferenceOutput
    from quotemem.core.proposal import ProposalV2
    from quotemem.core.semantic_embedding import StatementEmbeddingV1

    shown: dict[int, bool] = {}
    context_shown: dict[int, bool] = {}
    units: dict[str, int] = {}
    found: set[str] = set()
    for reference, body in writer.find_logical_candidates(owner_run_id, "decision_set"):
        if isinstance(body, ExtractContextV2):
            unit_no = body.unit.unit_no
            gone = leaving is not None and leaving.holds(body)
            if gone:
                found.add(reference)
            shown[unit_no] = gone or forgotten.shown_by(body)
            context_shown[unit_no] = gone or forgotten.context_shown_by(body)
            units[body.input_digest] = unit_no
    for reference, body in writer.find_logical_candidates(owner_run_id, "llm_output"):
        if not isinstance(body, StoredInferenceOutput):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another reply variant")
        unit = units.get(body.input_digest)
        if body.purpose == "extract" and unit is not None and shown.get(unit, False) or (
                leaving is not None and leaving.holds(body)):
            found.add(reference)
    leaves: dict[tuple[str, int, int], bool] = {}
    kept: set[str] = set()
    for reference, body in writer.find_logical_candidates(owner_run_id, "proposal_snapshot"):
        if not isinstance(body, ProposalV2):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another proposal variant")
        unit_no = body.position_key[1]
        if reference in needed:
            gone = False
        else:
            gone = context_shown.get(unit_no, False) or shown.get(unit_no, False) or (
                forgotten.proposal_states(body)) or leaving is not None and leaving.holds(body)
        leaves[body.position_key] = gone
        if gone:
            found.add(reference)
        elif reference in needed:
            kept |= {use.ref for use in (body.statement_embedding, body.cue_embedding)
                     if use is not None}
    for reference, body in writer.find_logical_candidates(owner_run_id, "semantic_embedding"):
        if not isinstance(body, StatementEmbeddingV1):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another embedding variant")
        if reference not in kept and (any(
                leaves.get(use, False) for entry in body.entries for use in entry.uses)
                or leaving is not None and leaving.holds(body)):
            found.add(reference)
    return frozenset(found), frozenset(
        cast(tuple[str, int, int], tuple(key)) for key, gone in leaves.items() if gone)


@dataclass
class _JudgeIndex:
    """The scope's judge records and which owner each one's call belongs to."""

    records: Any
    owner_of: dict[str, str]
    by_owner: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    """Each owner's records, in ``owner_of`` order: a pass reads one owner's alone, where
    reading every record of the scope for every owner grew with the square of its history."""

    def __post_init__(self) -> None:
        for reference, owner in self.owner_of.items():
            self.by_owner.setdefault(owner, []).append(reference)


@dataclass
class _JudgeCache:
    """A scope's judge records a scrub read, kept across its passes (``RecordsScrub``).

    An ended run's records change only by deletion, so a pass reads only the runs of each kind
    after ``after``, the last run up to which every run had ended when it was read; a run still
    under way is read again by the next pass. A record the scrub deletes leaves the cache with
    it, and one another deletion took reads as absent (``_close_judge_records`` keeps only the
    rows still stored).
    """

    records: Any
    owner_of: dict[str, str] = field(default_factory=dict[str, str])
    after: dict[str, str] = field(default_factory=dict[str, str])

    def drop(self, references: Iterable[str]) -> None:
        """Forget the records the scrub deleted."""
        for reference in references:
            for table in (self.records.snapshots, self.records.calls, self.records.results,
                          self.owner_of):
                table.pop(reference, None)


def _judge_index(writer: Writer, scope: tuple[str, str], cache: _JudgeCache | None = None,
                 stop: Callable[[], bool] | None = None,
                 ) -> tuple[_JudgeIndex | None, _JudgeCache]:
    """The scope's judge records and their owners: ``cache`` (a new one when None) extended by
    the runs after its cursor, each run's records read once. None when ``stop`` returned True
    between two runs: the cache keeps what was read, and the next pass goes on from there."""
    from quotemem.store.privacy_compensation import (
        _judge_run_records,  # pyright: ignore
        _JudgeRecords,  # pyright: ignore
        _owner_snapshot_records,  # pyright: ignore
    )

    if cache is None:
        cache = _JudgeCache(_JudgeRecords({}, {}, {}))
    # A judge child's records belong to the Add owner that ran it; an owner's own snapshots
    # to itself.
    if not (_extend_judges(writer, scope, cache, "evaluate", _judge_run_records, _parent, stop)
            and _extend_judges(writer, scope, cache, "finalize", _owner_snapshot_records, _itself,
                               stop)):
        return None, cache
    return _JudgeIndex(cache.records, dict(cache.owner_of)), cache


def _parent(run: Row) -> str | None:
    return run["parent_run_id"]


def _itself(run: Row) -> str | None:
    return run["object_id"]


def _extend_judges(
    writer: Writer, scope: tuple[str, str], cache: _JudgeCache, kind: RunKind,
    read: Callable[[Writer, Row, Any], list[str]], owner: Callable[[Row], str | None],
    stop: Callable[[], bool] | None,
) -> bool:
    """Read the scope's runs of ``kind`` after the cache's cursor into it (`_judge_index`);
    False when ``stop`` returned True between two runs."""
    reader = writer.indexed_reader()
    query = ScopedRunRows(scope_kind=cast(ScopeKind, scope[0]), scope_id=scope[1],
                          run_kind=kind)
    after, settled = cache.after.get(kind), True
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        for run in page:
            if stop is not None and stop():
                return False
            for reference in read(writer, run, cache.records):
                if (found := owner(run)) is not None:
                    cache.owner_of[reference] = found
            settled = settled and run["status"] in ENDED
            if settled:
                cache.after[kind] = run["object_id"]
        if len(page) < MAX_PAGE_SIZE:
            return True
        after = page[-1]["object_id"]


def judge_groups(
    writer: Writer, scope: tuple[str, str], owner_run_id: str, forgotten: ForgottenBytes,
    index: _JudgeIndex, ended: Callable[[str], bool],
    positions: frozenset[tuple[str, int, int]] = frozenset(), leaving: Leaving | None = None,
) -> list[RecordGroup]:
    """The review record groups of one owner's judge calls that showed forgotten content.

    A neighbour snapshot did when it is the member input of a position whose proposal leaves
    (``positions``), or showed a version stating forgotten content or a tombstone; a call did
    when one of its input ranges lies on a forgotten range, one of its versions states
    forgotten content, or a member snapshot did. With ``leaving`` so did a snapshot, a call
    and a reply that holds what it names. Each group is whole
    (``privacy_compensation._close_judge_records``); a group holding a record of an owner
    that has not ended stays for a later pass.
    """
    from quotemem.store.privacy_compensation import _close_judge_records  # pyright: ignore

    records = index.records

    def snapshot_shows(body: NeighborSnapshotV1) -> bool:
        found = body.dependencies
        member = body.position
        return (member.owner_run_id, member.unit_no, member.position) in positions or bool(
            found.tombstone_ids) or any(
            forgotten.quoted(revision_id)
            for revision_id in (*found.revision_ids, *found.naming_revision_ids))

    owned = index.by_owner.get(owner_run_id, ())
    gone_snapshots = {reference for reference in owned
                      if (body := records.snapshots.get(reference)) is not None
                      and (snapshot_shows(body) or leaving is not None and leaving.holds(body))}
    gone_calls = {
        reference for reference in owned
        if (call := records.calls.get(reference)) is not None and (
            any(_overlaps(span.byte_start, span.byte_end, forgotten.ranges(span.evidence_id))
                for span in call.evidence_spans)
            or any(forgotten.quoted(revision_id) for revision_id in call.revision_ids)
            or leaving is not None and leaving.holds(call))
    }
    gone_outputs: set[str] = set()
    if leaving is not None:
        mine = set(owned)
        gone_outputs = {
            result.output_ref for result in records.results.values()
            if result.call_ref in mine and result.output_ref is not None
            and writer.get_row("artifact", result.output_ref) is not None
            and leaving.holds(writer.read_logical(result.output_ref, "llm_output"))}
    if not gone_snapshots and not gone_calls and not gone_outputs:
        return []
    groups = _close_judge_records(writer, scope, records, gone_snapshots, gone_calls,
                                  gone_outputs)
    kept: list[RecordGroup] = []
    for group in groups:
        creators = {row.get("created_by_run_id") or row.get("updated_by_run_id")
                    for _kind, row in group}
        if all(creator is None or ended(cast(str, creator)) for creator in creators):
            kept.append(group)
    return kept


# The pass -----------------------------------------------------------------------------
@dataclass
class _Pass:
    """What one pass over a scope reads once: the judge index, the pending candidates'
    proposals and the settled candidates by proposal."""

    forgotten: ForgottenBytes
    needed: frozenset[str]
    index: _JudgeIndex
    by_proposal: dict[str, list[str]]
    leaving: Leaving | None = None


@dataclass(frozen=True)
class _Selected:
    """One owner's selection: the owner (None once none is left, False while the next one
    has not ended), its record groups and their content-free accounting."""

    owner: str | None | bool
    groups: tuple[RecordGroup, ...]
    record: ErasedExtractionV1 | None = None

    def still_stored(self, writer: Writer) -> bool:
        """Whether every selected record is still stored: records of an ended owner change
        only by deletion."""
        return all(
            (writer.get_control(row["key"]) if kind == "control"
             else writer.get_row(kind, row["object_id"])) is not None
            for group in self.groups for kind, row in group)


class RecordsScrub:
    """Deletes, one ended Add owner a transaction, the records that showed forgotten content.

    Args:
        writer: The store's sole Writer.
        clock: Trusted epoch milliseconds.
    """

    def __init__(self, writer: Writer, *, clock: Callable[[], int]) -> None:
        self._writer = writer
        self._clock = clock
        self._judges: dict[str, _JudgeCache] = {}
        """Each scope's judge records read so far (`_JudgeCache`)."""
        self.ran = False
        """Whether a pass ran over a queued scope since this object was made."""

    def scope_once(self, scope_id: str, stop: Callable[[], bool] | None = None) -> bool:
        """Run one scope's pass, one owner a transaction, until it ends, waits, fails or
        ``stop`` returns True before a transaction.

        Args:
            scope_id: The queued scope.
            stop: Asked before each transaction; True ends the pass there, and the next pass
                finds what is left.

        Returns:
            Whether the scope is done (no pending Control left).
        """
        from quotemem.store.erasure_gate import gate_for

        writer = self._writer
        gate = gate_for(writer)
        state: _Pass | None = None
        generation = 0
        while True:
            if stop is not None and stop():
                return False
            stored = writer.get_control(f"scrub:pending:{scope_id}")
            if stored is None:
                self._dequeue(scope_id)
                return True
            value = ScrubPendingV1.model_validate(stored["value"])
            if value.generation != generation:
                # A forget or a restating Add since: what is forgotten is read again.
                state, generation = None, value.generation
            if value.retry_at > self._clock():
                return False
            if gate.withheld(scope_id) or gate.busy(scope_id):
                # A forget of the scope is accepted, waits or runs: it goes first.
                return False
            leaving = leaving_of(writer, scope_id)
            if leaving is not None and not leaving.ready:
                return False
            try:
                scope = self._scope(scope_id)
                selected: _Selected | None = None
                if scope is not None:
                    # Read outside the Writer mutex: an ended owner's records change only by
                    # deletion, which the commit below checks.
                    if state is None:
                        if not self._hide_queries(scope, stop, leaving):
                            return False
                        state = self._read_pass(scope, stop, leaving)
                        if state is None:
                            return False
                    selected = self._select(scope, value, state)
                with writer.write_scope():
                    if writer.get_control(f"scrub:pending:{scope_id}") != stored:
                        continue
                    if self._erasing():
                        return False
                    if scope is None or selected is None or state is None:
                        self._finish(scope_id, stored)
                        return True
                    if self._fenced(scope_id):
                        return False
                    if not selected.still_stored(writer):
                        state = None
                        continue
                    more = self._commit(scope, stored, value, state, selected)
                    writer.release_erased_caches()
            except QuoteMemError as error:
                self._failed(scope_id, error.code)
                service_log.fault(service_log.Place.VALUE_SWEEP, error, file=RecordsScrub)
                return False
            if not more:
                return writer.get_control(f"scrub:pending:{scope_id}") is None

    def _hide_queries(self, scope: tuple[str, str], stop: Callable[[], bool] | None,
                      leaving: Leaving | None = None) -> bool:
        """Take the words out of the scope's Search deliveries that still keep them, a bounded
        batch a transaction, and give a result the digest its row has now where ``leaving``
        names the one it had; False when it has to stop or wait first."""
        from quotemem.store.indexed import RecallDeliveries
        from quotemem.store.writer import RowWrite

        writer = self._writer

        def worded(row: Row) -> bool:
            return row["query_bundle"] is not None and (
                row["query_bundle"]["query"] != QUERY_NOT_KEPT)

        def stale(item: Row) -> bool:
            return leaving is not None and item["content_hash"] in leaving.prints

        def now(item: Row) -> Row:
            found = writer.get_row("revision", item["revision_id"]) \
                if item["kind"] == "memory" else writer.get_row("evidence", item["object_id"])
            return item if found is None or not stale(item) else {
                **item, "content_hash": found["content_hash"]}

        kept = (row for row in _pages(writer, RecallDeliveries(
            scope_kind=cast(ScopeKind, scope[0]), scope_id=scope[1]))
            if worded(row) or any(stale(item) for item in row["returned"]))
        while batch := list(itertools.islice(kept, _QUERY_ROWS)):
            if stop is not None and stop():
                return False
            with writer.write_scope():
                if self._erasing() or self._fenced(scope[1]):
                    return False
                rows = [RowWrite("recall", writer.parse_row("recall", {
                    **row, "returned": [now(item) for item in row["returned"]],
                    "query_bundle": None if row["query_bundle"] is None
                    else QueryBundleV1.model_validate(
                        row["query_bundle"]).without_words().model_dump(mode="json")}))
                    for row in batch if writer.get_row("recall", row["object_id"]) is not None]
                if rows:
                    self._plan([*rows, advanced_seq(self._writer, self._clock())], [])
        return True

    def _erasing(self) -> bool:
        """Whether a privacy erase of any user waits or runs now (under the Writer mutex). Its
        discovery and its fence refuse a store that any other write changed meanwhile
        (``reception_stale``), so the scrub writes nothing until it has ended."""
        return bool(self._writer.indexed_reader().pending_privacy(limit=1))

    def _fenced(self, scope_id: str) -> bool:
        """Whether an erasure or a privacy owner holds the scope now (under the Writer mutex):
        a forget's fence, a pending privacy erase or a maintenance fence, or a deletion of the
        user. The scrub then waits for the next pass."""
        pending, fences = self._writer.admission_reads_hint(scope_id)
        return bool(pending or fences) or self._writer.get_control(f"tomb:{scope_id}") is not None

    def _scope(self, scope_id: str) -> tuple[str, str] | None:
        registration = self._writer.get_control(f"scope:{scope_id}")
        return None if registration is None else (registration["value"]["scope_kind"], scope_id)

    def _read_pass(self, scope: tuple[str, str], stop: Callable[[], bool] | None = None,
                   leaving: Leaving | None = None) -> _Pass | None:
        writer = self._writer
        by_proposal: dict[str, list[str]] = {}
        for row in _pages(writer, CandidateRows(scope_kind=cast(ScopeKind, scope[0]),
                                                scope_id=scope[1])):
            if row["status"] != "pending":
                by_proposal.setdefault(row["proposal_ref"], []).append(row["object_id"])
        index, self._judges[scope[1]] = _judge_index(writer, scope, self._judges.get(scope[1]),
                                                     stop)
        if index is None:
            return None
        return _Pass(ForgottenBytes(writer, scope), needed_proposals(writer, scope), index,
                     by_proposal, leaving)

    def _ended(self, run_id: str) -> bool:
        """Whether a record's creator has ended, and its owner too for a judge child."""
        run = self._writer.get_row("run", run_id)
        if run is None:
            return True
        if run["status"] not in ENDED:
            return False
        parent = run.get("parent_run_id")
        return run["run_kind"] != "evaluate" or parent is None or self._ended(parent)

    def _next_owner(self, scope: tuple[str, str], value: ScrubPendingV1) -> str | None | bool:
        """The next owner to read, in id order over the named owners not read yet (a named
        owner leaves the list once read, wherever the cursor is) and the range's owners after
        ``value.after``: its id, None when none is left, or False when it has not ended yet."""
        writer = self._writer
        named: Row | None = None
        for owner in value.owners:
            named = writer.get_row("run", owner)
            if named is not None:
                break
        ranged = self._next_in_range(scope, value, None if named is None else named["object_id"])
        found = named if ranged is None else ranged
        if found is None:
            return None
        return found["object_id"] if found["status"] in ENDED else False

    def _next_in_range(self, scope: tuple[str, str], value: ScrubPendingV1,
                       before: str | None) -> Row | None:
        """The first Add owner after ``value.after`` created in the range, if it comes before
        the owner ``before``; None without a range."""
        if value.since_ms is None or value.until_ms is None:
            return None
        reader = self._writer.indexed_reader()
        after = value.after
        query = ScopedRunRows(scope_kind=cast(ScopeKind, scope[0]), scope_id=scope[1],
                              run_kind="finalize")
        while True:
            page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
            for run in page:
                if before is not None and run["object_id"] >= before:
                    return None
                if value.since_ms <= run["created_at"] <= value.until_ms:
                    return run
            if len(page) < MAX_PAGE_SIZE:
                return None
            after = page[-1]["object_id"]

    def _select(self, scope: tuple[str, str], value: ScrubPendingV1,
                state: _Pass) -> _Selected:
        """The next owner and what of its records leaves, read without the Writer mutex."""
        from quotemem.store.extraction_erasure import erased_extraction_record

        writer = self._writer
        owner = self._next_owner(scope, value)
        if not isinstance(owner, str):
            return _Selected(owner, ())
        records, positions = owner_records(writer, owner, state.forgotten, state.needed,
                                           state.leaving)
        groups = [*_record_groups(writer, records),
                  *judge_groups(writer, scope, owner, state.forgotten, state.index, self._ended,
                                positions, state.leaving)]
        merged: dict[str, RecordGroup] = {}
        for group in groups:
            merged.setdefault(_identity(group[0]), group)
        ordered = tuple(sorted(merged.values(), key=lambda group: _identity(group[0])))
        extraction = {row["object_id"] for group in ordered for kind, row in group
                      if kind == "artifact" and row["created_by_run_id"] == owner}
        return _Selected(owner, ordered, erased_extraction_record(writer, owner, extraction))

    def _commit(self, scope: tuple[str, str], stored: Row, value: ScrubPendingV1,
                state: _Pass, selected: _Selected) -> bool:
        """Write what ``selected`` holds, under the Writer mutex, in one or more transactions;
        False once the pass ended or waits for an owner that has not ended."""
        writer = self._writer
        owner = selected.owner
        now = self._clock()
        if owner is False:
            # An owner named or created after the forgotten content is still running: its
            # records are read once it ends; the runner looks again later.
            self._write([], stored, value.model_copy(update={
                "retry_at": now + RETRY_MS}), scope, [], now)
            return False
        if owner is None:
            self._finish(scope[1], stored)
            return False
        assert isinstance(owner, str)
        batch: list[RecordGroup] = []
        size = 0
        first = True
        for group in selected.groups:
            if batch and size + len(group) > _RECORD_ROWS:
                self._delete(scope, owner, batch, state, now,
                             selected.record if first else None)
                batch, size, first = [], 0, False
            batch.append(group)
            size += len(group)
        # A named owner leaves the list once read. The cursor moves to the owner read when it
        # is ahead (no range owner lies between: `_next_owner` reads in id order) and stays
        # where it is for a named owner it already passed.
        owners = [named for named in value.owners if named != owner]
        current = writer.get_control(f"scrub:pending:{scope[1]}") or stored
        if value.since_ms is None and not owners:
            self._delete(scope, owner, batch, state, now, selected.record if first else None)
            self._finish(scope[1], current)
            return False
        advanced = ScrubPendingV1.model_validate({
            **value.model_dump(), "owners": owners, "failures": 0, "error_code": None,
            "retry_at": 0, "after": owner if value.after is None or owner > value.after
            else value.after})
        self._delete(scope, owner, batch, state, now, selected.record if first else None,
                     pending=(current, advanced))
        return True

    def _delete(
        self, scope: tuple[str, str], owner: str, groups: Sequence[RecordGroup], state: _Pass,
        now: int, record: ErasedExtractionV1 | None,
        *, pending: tuple[Row, ScrubPendingV1] | None = None,
    ) -> None:
        """One transaction: with ``record``, the owner's accounting and the keyed candidates
        (the first transaction of an owner), then the deletes with ``scrub_seq`` advanced
        and, with ``pending``, the pass's progress."""
        from quotemem.store.writer import RowWrite

        writer = self._writer
        seal = writer.withheld_seal()
        rows: list[RowWrite] = []
        keyed: list[str] = []
        proposals_left = () if record is None else record.proposals
        for proposal in proposals_left:
            for candidate_id in state.by_proposal.get(proposal.proposal_ref, ()):
                row = writer.get_row("candidate", candidate_id)
                if row is None or row["status"] == "pending":
                    continue
                if seal.forgotten_key(row["statement_digest"]) == proposal.statement_digest:
                    rows.append(RowWrite("candidate", writer.parse_row("candidate", {
                        **row, "statement_digest": proposal.statement_digest})))
                    keyed.append(candidate_id)
        if record is not None and (record.erased_extraction or record.proposals or keyed):
            key = f"scrub:records:{scope[1]}:{owner}"
            stored = writer.get_control(key)
            before = ScrubRecordsV1(owner_run_id=owner) if stored is None else (
                ScrubRecordsV1.model_validate(stored["value"]))
            replies = {(reply.input_digest, reply.call_no): reply
                       for reply in before.erased_extraction}
            for reply in record.erased_extraction:
                replies.setdefault((reply.input_digest, reply.call_no), reply)
            proposals = {proposal.position_key: proposal for proposal in before.proposals}
            for proposal in record.proposals:
                proposals.setdefault(proposal.position_key, proposal)
            value = ScrubRecordsV1(
                owner_run_id=owner,
                erased_extraction=sorted(replies.values(),
                                         key=lambda reply: (reply.input_digest, reply.call_no)),
                proposals=sorted(proposals.values(), key=lambda proposal: proposal.position_key),
                keyed=sorted({*before.keyed, *keyed}),
            )
            rows.insert(0, RowWrite("control", writer.materialize_control(
                key, value.model_dump(mode="json"), 0 if stored is None else stored["version"] + 1,
                now)))
        removed = [pair for group in groups for pair in group]
        if removed:
            rows.append(advanced_seq(self._writer, now))
        if pending is not None:
            self._write(rows, pending[0], pending[1], scope, removed, now)
        elif rows or removed:
            self._plan(rows, removed)
        if scope[1] in self._judges:
            # Only once written: a record a failed transaction kept stays in the cache.
            self._judges[scope[1]].drop(_identity(pair) for pair in removed)

    def _plan(self, rows: Sequence[RowWrite], removed: Sequence[tuple[str, Row]]) -> None:
        from quotemem.store.writer import MAX_TX_ROWS

        writer = self._writer
        if rows:
            _, plan = writer.plan_rows(rows, None)
        else:
            plan = writer._ws._writer.prepare_upsert_rows(  # pyright: ignore[reportPrivateUsage]
                [], overwrite=True, catalog_mode="merge")
            plan.entity_ops.setdefault("main", [])
        if removed:
            writer.plan_deletes(plan, removed)
        if len(plan.entity_ops["main"]) > MAX_TX_ROWS:
            raise QuoteMemError("budget_exceeded", "A scrub transaction exceeds its budget")
        writer.write_plan(plan)

    def _write(self, rows: list[RowWrite], stored: Row, value: ScrubPendingV1,
               scope: tuple[str, str], removed: Sequence[tuple[str, Row]], now: int) -> None:
        from quotemem.store.writer import RowWrite

        writer = self._writer
        rows = [*rows, RowWrite("control", writer.materialize_control(
            cast(str, stored["key"]), value.model_dump(mode="json", exclude_none=True),
            stored["version"] + 1, now))]
        self._plan(rows, removed)

    def _finish(self, scope_id: str, stored: Row) -> None:
        """Delete the pending Control and take the scope off the queue: the pass ended."""
        from quotemem.store.writer import RowWrite

        writer = self._writer
        rows: list[RowWrite] = []
        queue = writer.get_control(SCRUB_QUEUE_KEY)
        if queue is not None:
            scopes = ScrubQueueV1.model_validate(queue["value"]).scopes
            if scope_id in scopes:
                rows.append(RowWrite("control", writer.materialize_control(
                    SCRUB_QUEUE_KEY, {"scopes": [s for s in scopes if s != scope_id]},
                    queue["version"] + 1, self._clock())))
        self._plan(rows, [("control", stored)])

    def _dequeue(self, scope_id: str) -> None:
        from quotemem.store.writer import RowWrite

        writer = self._writer
        with writer.write_scope():
            queue = writer.get_control(SCRUB_QUEUE_KEY)
            if queue is None or writer.get_control(f"scrub:pending:{scope_id}") is not None:
                return
            if self._erasing():
                return  # The next pass takes the scope off the queue.
            scopes = ScrubQueueV1.model_validate(queue["value"]).scopes
            if scope_id in scopes:
                self._plan([RowWrite("control", writer.materialize_control(
                    SCRUB_QUEUE_KEY, {"scopes": [s for s in scopes if s != scope_id]},
                    queue["version"] + 1, self._clock()))], [])

    def _failed(self, scope_id: str, code: str) -> None:
        """Keep the pending Control with the failure, to be tried again later."""
        writer = self._writer
        try:
            with writer.write_scope():
                stored = writer.get_control(f"scrub:pending:{scope_id}")
                if stored is None or self._erasing():
                    return
                value = ScrubPendingV1.model_validate(stored["value"])
                wait = min(MAX_RETRY_MS, RETRY_MS << min(value.failures, 16))
                code = code if code.replace("_", "").isalnum() else "service_unhealthy"
                self._write([], stored, value.model_copy(update={
                    "failures": value.failures + 1, "error_code": code,
                    "retry_at": self._clock() + wait}), ("", scope_id), [], self._clock())
        except QuoteMemError as error:
            service_log.fault(service_log.Place.VALUE_SWEEP, error, file=RecordsScrub)

    def drain(self, stop: Callable[[], bool] | None = None) -> int:
        """Run every queued scope once, oldest first, until ``stop`` returns True before a
        transaction; return how many of the scopes it ran are still pending.

        A drain that deleted records then empties ``memory.db``'s write-ahead log
        (``store.log_checkpoint``): the older page images of the log and the database file
        may still hold what it deleted. Readers holding the log leave it to the background,
        at the latest when the store closes."""
        from quotemem.store.erasure_gate import on_event_loop

        deleted = scrub_seq(self._writer)
        left = 0
        for scope_id in queued_scopes(self._writer):
            if stop is not None and stop():
                break
            self.ran = True
            if not self.scope_once(scope_id, stop):
                left += 1
        log = self._writer.runtime.log
        if log is not None and scrub_seq(self._writer) != deleted:
            log.request(wait=not on_event_loop())
        return left


def _record_groups(writer: Writer, references: frozenset[str]) -> list[RecordGroup]:
    from quotemem.store.privacy_compensation import record_groups

    return record_groups(writer, references) if references else []


def _identity(pair: tuple[str, Row]) -> str:
    kind, row = pair
    return cast(str, row["key"] if kind == "control" else row["object_id"])


# The runner ------------------------------------------------------------------------------
class RecordsScrubRunner:
    """The service's background thread for `RecordsScrub`; started after readiness and
    stopped before the store closes. `nudge` wakes it after a trigger."""

    def __init__(self, writer: Writer, *, clock: Callable[[], int]) -> None:
        self._scrub = RecordsScrub(writer, clock=clock)
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self._writer = writer
        self._clock = clock
        self._finish_by: float | None = None
        self._yielding_since: float | None = None
        self._checked: tuple[float, bool] = (0.0, False)
        _RUNNERS[id(writer)] = self

    def start(self) -> None:
        """Start the thread; it drains the queue at once."""
        if self._thread is None:
            self._wake.set()
            self._thread = threading.Thread(target=self._run, name="quotemem-records-scrub",
                                            daemon=True)
            self._thread.start()

    def nudge(self) -> None:
        """Wake the thread now."""
        self._wake.set()

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the thread after its current owner's transaction."""
        self._stopped.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
        for key, runner in list(_RUNNERS.items()):
            if runner is self:
                _RUNNERS.pop(key, None)

    def finish(self, deadline: float) -> bool:
        """Drain the queue before the store closes, once the service's Add owners have ended.

        The service's drain calls it after its controller and traffic stages, so a clean stop
        leaves no scope waiting with records that showed forgotten words. It stops the thread,
        then runs passes until no scope waits, a pass changes nothing (a scope that waits for
        a forget, a privacy erase or its retry time) or `FINISH_SECONDS` have passed since its
        first call; what is left waits for the next start. A failed pass ends it as well.
        Each pass that deleted records, here or in the thread, empties ``memory.db``'s
        write-ahead log (`RecordsScrub.drain`): a stop that goes no further leaves the deleted
        words in neither file.

        Args:
            deadline: This call's absolute monotonic deadline.

        Returns:
            False when ``deadline`` came first, to be called again; True otherwise.
        """
        now = time.monotonic()
        if self._finish_by is None:
            self._finish_by = now + FINISH_SECONDS
        until = self._finish_by
        self.stop(max(0.0, min(deadline, until) - now))
        thread = self._thread
        if thread is not None and thread.is_alive():
            # Its pass ends after its current owner's transaction; past ``until`` the stop
            # goes on without it, as `stop` does.
            return time.monotonic() >= until
        return self._passes(deadline, until)

    def _passes(self, deadline: float, until: float) -> bool:
        """`finish`'s passes, the thread stopped."""
        while True:
            try:
                before = self._waiting()
                if not before:
                    return True
                self._scrub.drain(lambda: time.monotonic() >= min(deadline, until))
                after = self._waiting()
            except Exception as error:  # noqa: BLE001 - the next start resumes
                service_log.fault(service_log.Place.VALUE_SWEEP, error, file=RecordsScrubRunner)
                return True
            now = time.monotonic()
            if not after or now >= until:
                return True
            if now >= deadline:
                return False
            if after == before:
                return True

    def _waiting(self) -> tuple[tuple[str, int | None], ...]:
        """The queued scopes with their pending Control's version: a pass that changed none
        made no progress."""
        found: list[tuple[str, int | None]] = []
        for scope_id in queued_scopes(self._writer):
            stored = self._writer.get_control(f"scrub:pending:{scope_id}")
            found.append((scope_id, None if stored is None else cast(int, stored["version"])))
        return tuple(found)

    def _run(self) -> None:
        """Drain the queue whenever something wakes the thread, and every `IDLE_SECONDS`.

        A trigger wakes it while the forget or the Add that queued the scope still holds it, so
        the pass gives way. Nothing wakes it when they end: it looks again after
        `YIELD_CHECK_SECONDS`, then each time after twice as long, up to `IDLE_SECONDS`."""
        pause, gave_way = IDLE_SECONDS, False
        while not self._stopped.is_set():
            woken = self._wake.wait(pause)
            self._wake.clear()
            if self._stopped.is_set():
                return
            again = gave_way and not woken
            try:
                self._scrub.drain(lambda: self._stopped.is_set() or self._yields())
                gave_way = self._gave_way()
            except Exception as error:  # noqa: BLE001 - the thread outlives one failed pass
                service_log.fault(service_log.Place.VALUE_SWEEP, error, file=RecordsScrubRunner)
                gave_way = False
            if not gave_way:
                self._yielding_since = None
            pause = (IDLE_SECONDS if not gave_way
                     else min(2 * pause, IDLE_SECONDS) if again else YIELD_CHECK_SECONDS)

    def _gave_way(self) -> bool:
        """Whether a scope is still queued that waits for something other than its retry time."""
        now = self._clock()
        return any(stored is None or ScrubPendingV1.model_validate(stored["value"]).retry_at <= now
                   for stored in (self._writer.get_control(f"scrub:pending:{scope_id}")
                                  for scope_id in queued_scopes(self._writer)))

    def _yields(self) -> bool:
        """Whether the background pass stops for Adds under way (finalize roots that have
        not ended). It competes with them for the store and the interpreter. It
        yields for `YIELD_SECONDS` at most since it first found them, so a run left for
        attention holds it no longer; the runner looks again soon (`_run`). The time ends with
        the queue, not with a moment without an Add: beside Adds that come and go the reading
        would else begin anew without end. Checked at most every `YIELD_CHECK_SECONDS`."""
        now = time.monotonic()
        checked_at, busy = self._checked
        if now - checked_at >= YIELD_CHECK_SECONDS:
            busy = bool(self._writer.indexed_reader().pending_finalizes(limit=1))
            self._checked = (now, busy)
        if not busy:
            return False
        if self._yielding_since is None:
            self._yielding_since = now
        return now - self._yielding_since < YIELD_SECONDS


_RUNNERS: dict[int, RecordsScrubRunner] = {}


def nudge(writer: object) -> None:
    """Wake the store's scrub runner, if one runs."""
    runner = _RUNNERS.get(id(writer))
    if runner is not None:
        runner.nudge()


# The first start of this version on an earlier store ------------------------------------
def upgrade_store(writer: Writer, *, now: int, batch: int = 64) -> int:
    """Bring the forgets of a store an earlier version wrote up to this version's form, once.

    Before any reader opens (boot step ``store_scrub``): every active part with a forgotten
    range is filled and sealed (``withheld_bytes.filled_row``), every earlier version of a
    memory a forget or a privacy erase changed is stored sealed, and every tombstone keeps its
    statement sealed and its digest keyed. Every scope with a tombstone, a forget or a privacy
    erase is queued for the records scrub. Each transaction is recomputed from stored rows, so
    a stop redoes only what it left. ``scrub:v1`` marks the store done; a store with it is not
    read again.

    Returns:
        How many rows it rewrote.
    """
    from quotemem.store.writer import RowWrite

    if writer.get_control(SCRUB_DONE_KEY) is not None:
        return 0
    scopes: dict[str, str] = {}
    forget_runs: set[str] = set()
    triggers: dict[str, int] = {}
    for run in writer.iter_rows("run"):
        if run["scope_id"] is None:
            continue
        if run["run_kind"] == "forget" or (
                run["run_kind"] == "retention" and run["target_kind"] == "affected_set"):
            scopes[run["scope_id"]] = run["scope_kind"]
            forget_runs.add(run["object_id"])
    stones = list(writer.iter_rows("tombstone"))
    for row in stones:
        scopes[row["scope_id"]] = row["scope_kind"]
    rewritten = 0
    seal = writer.withheld_seal()
    # Evidence: fill and seal the forgotten words.
    from quotemem.store.indexed import EvidenceRows
    from quotemem.store.withheld_bytes import filled_row

    for scope_id, scope_kind in sorted(scopes.items()):
        pending: list[RowWrite] = []
        for row in _pages(writer, EvidenceRows(scope_kind=cast(ScopeKind, scope_kind),
                                               scope_id=scope_id)):
            if not any(span["reason"] in FORGET_REASONS for span in row["withheld_spans"]):
                continue
            filled = filled_row(seal, row)
            if filled is not None:
                pending.append(RowWrite("evidence", writer.parse_row("evidence", filled)))
            if len(pending) >= batch:
                rewritten += _write_rows(writer, pending)
                pending = []
        rewritten += _write_rows(writer, pending)
    # Earlier versions of what forgets and privacy erases changed.
    bounds: dict[str, int] = {}
    for row in writer.iter_rows("revision"):
        if row["origin_run_id"] in forget_runs or row["op"] in {"requote", "erase"}:
            bounds[row["memory_id"]] = max(bounds.get(row["memory_id"], 0), row["version"])
            triggers[row["memory_id"]] = 1
    versions: list[str] = []
    for memory_id, bound in sorted(bounds.items()):
        item = writer.get_row("item", memory_id)
        if item is None:
            continue
        versions.extend(row["object_id"] for row in _pages(writer, RevisionRows(
            memory_id=memory_id)) if row["object_id"] != item["current_revision_id"]
            and row["version"] < bound)
    for start in range(0, len(versions), batch):
        rewritten += writer.upgrade_reseals(
            [("revision", identity) for identity in versions[start:start + batch]])
    # Tombstones: the statement sealed, the digest keyed (each one already so is skipped).
    plain = sorted(row["object_id"] for row in stones)
    for start in range(0, len(plain), batch):
        rewritten += writer.upgrade_reseals(
            [("tombstone", identity) for identity in plain[start:start + batch]])
    # Queue the records of every scope with a forget or an erase, then mark the store done.
    with writer.write_scope():
        rows: list[RowWrite] = []
        for scope_id in sorted(scopes):
            if writer.get_control(f"scope:{scope_id}") is None:
                continue
            rows += pending_rows(writer, scope_id, since_ms=0, now=now, upgrade=True)
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
            rows = []
        _, plan = writer.plan_rows([RowWrite("control", writer.materialize_control(
            SCRUB_DONE_KEY, ScrubDoneV1(forgets=bool(scopes), upgraded_at=now).model_dump(
                mode="json"), 0, now))], None)
        writer.write_plan(plan)
    del triggers
    return rewritten


def _write_rows(writer: Writer, rows: Sequence[RowWrite]) -> int:
    if not rows:
        return 0
    with writer.write_scope():
        _, plan = writer.plan_rows(rows, None)
        writer.write_plan(plan)
    return len(rows)
