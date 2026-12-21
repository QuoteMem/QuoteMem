"""The guard of a forget's commits: they change what its list names, and nothing else.

Before a transaction is written, the Writer computes the readable entries it would change
(`quotemem.store.readable_effect.footprint`). `check` holds a forget's against its list
(`quotemem.core.forget_consent.ConsentV1`):

- a memory disappears only as a whole item; every other memory stays, current,
  contradicted or past as it was, and keeps its end when it had one. One that a memory on the
  list contradicted stays too and stands alone: a memory that speaks against another one can
  always be deleted. A request in words is asked about both before it comes here;
- a statement changes only for a reworded item, and only to the wording the list fixes;
- an earlier version leaves the history only for an item of its memory;
- a name disappears only when an item gave it;
- a message loses only the projected bytes of this admission's fence;
- nothing appears that a person could not read before, but a reworded item's new wording.

A forget whose whole plan would change anything else is refused before its fence is installed
and before anything is written (`ReadableGuard.planned`). The same check runs at each of its
commits (`ReadableGuard.prepared`): a commit that leaves the list is refused whole, and the
forget ends there. A forget that brings no consent changes nothing a person can read; one that an
older version began is finished within the memories its fence names (`unlisted`).

An Add withholds only the projected bytes of messages delivered since the scope's last settled Add
(`add_breaches`). No message or statement content enters a refusal report.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_receipts import ForgetChangedV1
from quotemem.core.forget_state import ErasureFenceV1
from quotemem.core.statement import statement_digest
from quotemem.store.forget_guard import active_bounds, within_image
from quotemem.store.guard_add import within_mask
from quotemem.store.readable_effect import (
    EVIDENCE,
    READABLE_KINDS,
    EntryDiff,
    EntryKind,
    ReadableRows,
    Row,
    RowKey,
    RowsAfter,
    StoredRows,
    footprint,
    remaining,
    returns,
)
from quotemem.store.row_cache import suspended_reads

if TYPE_CHECKING:
    from quotemem.core.semantic import ScopeKind
    from quotemem.store.writer import Writer, WriteTicket

type Ranges = tuple[tuple[int, int], ...]

REFUSALS: Final = frozenset({"consent_exceeded", "consent_refused"})
"""The codes of a forget its own list refuses. Before its fence nothing of it was written, so a
caller with several memories reports this one as changed and goes on with the others."""

COMMITS_REFUSED: Final = True
"""Whether a commit of a running forget that leaves its list is refused, or only reported.
A refused forget ends and releases its scope in the same step (``ForgetOwner``)."""

_INGESTION: Final = "session_ingestion"
_FINALIZE: Final = "finalize"
_PUBLISH: Final = "publish"
_ADD_RUNS: Final = frozenset({_INGESTION, _FINALIZE, _PUBLISH})
"""The Runs an Add writes under."""
_FORGET_RUN: Final = "forget"
_log = logging.getLogger("quotemem.consent")


def breaches(
    diffs: Sequence[EntryDiff], consent: ConsentV1, cited: Iterable[QuoteSpanV1] = (), *,
    underway: bool = False, before: ReadableRows | None = None,
) -> tuple[EntryDiff, ...]:
    """The entries a forget would change that its list does not name.

    Args:
        diffs: The entries it would change.
        consent: Its list.
        cited: The spans the versions of its whole items quote.
        underway: One commit of a running forget, not its whole plan: the links to a whole item
            leave before the item does, so until then it may read differently. Its fence lets
            nobody read that state.
        before: The rows before it. The versions of a memory no list shows (a correction
            replaced it) go with what replaced it.
    """
    sources: dict[str, list[tuple[int, int]]] = {}
    for span in (*consent.sources, *cited):
        sources.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    whole, reworded, versions = consent.whole(), consent.reworded(), consent.versions()

    def allowed(diff: EntryDiff) -> bool:
        owner = diff.key[0]
        if diff.kind is EntryKind.EVIDENCE:
            return _withheld_only(diff, sources.get(owner, ()))
        if diff.kind is EntryKind.NAME:
            return diff.after is None and all(
                memory in whole or memory in reworded for memory in diff.memories)
        if owner in whole:
            return underway or diff.after is None
        earlier = diff.kind is EntryKind.VERSION
        if diff.after is None:
            return earlier and (owner in reworded or owner in versions or (
                before is not None and before.entry((EntryKind.MEMORY, owner)) is None))
        worded = reworded.get(owner)
        if earlier:
            return diff.before is None and diff.after == (worded,)
        if diff.before is None:
            return False
        bucket, wording, end = diff.before
        # A past memory's end that nobody could tell may become known, and a memory stands alone
        # once what contradicted it is gone: that loses nothing.
        return (bucket == diff.after[0] or returns(diff)) and diff.after[1] == (
            worded or wording) and end in (None, diff.after[2])

    return tuple(diff for diff in diffs if not allowed(diff))


def _withheld_only(diff: EntryDiff, sources: Iterable[tuple[int, int]]) -> bool:
    """Whether a message part only lost bytes, all of them inside ``sources``."""
    if diff.before is None:
        return False
    before = cast(Ranges, diff.before[0])
    after = () if diff.after is None else cast(Ranges, diff.after[0])
    lost = tuple(remaining(before, after))
    return bool(lost) and not any(remaining(after, before)) and not any(remaining(lost, sources))


class PlanExceeds(QuoteMemError):
    """A forget refused because it would change what its list does not name.

    Before its fence nothing of it was written; after it, the forget ends and its scope opens
    in the same step. The same plan is refused again, so a selection that already started ends
    this member as incomplete instead of waiting for it."""


def check(
    diffs: Sequence[EntryDiff], consent: ConsentV1, cited: Iterable[QuoteSpanV1] = (),
) -> None:
    """Refuse a forget that would change a readable entry its list does not name.

    Raises:
        PlanExceeds: ``consent_exceeded``, with the entries' ids and no text.
    """
    _refuse(breaches(diffs, consent, cited))


def _refuse(found: Sequence[EntryDiff]) -> None:
    if found:
        raise PlanExceeds("consent_exceeded", "The forget would change what its list does "
                          f"not name: {json.dumps(_ids(found))}")


def unlisted(
    diffs: Sequence[EntryDiff], fence: ErasureFenceV1, before: ReadableRows,
) -> tuple[EntryDiff, ...]:
    """The entries a forget an older version admitted without a consent would take or change
    beyond its fence: a memory, a version or a name of a memory it neither takes nor rewords,
    or bytes it neither plans to withhold nor finds quoted by what it takes. A conversation
    it deletes goes with what rests on it. A past memory that shows again once its correction
    is gone is no loss, nor is one that stands alone once what contradicted it is gone, and neither
    are the versions of a correction no list shows, which goes with what it corrected."""
    if fence.deleting:
        return ()
    worded = {item.memory_id: statement_digest(item.statement) for item in fence.rewordings}
    gone = set(fence.listed) - worded.keys()
    parts = fence.evidence_ids if fence.conversation is not None else frozenset[str]()
    sources: dict[str, list[tuple[int, int]]] = {}
    for span in (*fence.spans, *(span for memory_id in gone for version in before.chain(memory_id)
                                 for span in version.quote_spans)):
        sources.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))

    def rests(memory_id: str) -> bool:
        return bool(parts) and any(span.evidence_id in parts for version in before.chain(memory_id)
                                   for span in version.quote_spans)

    def allowed(diff: EntryDiff) -> bool:
        owner = diff.key[0]
        if diff.kind is EntryKind.EVIDENCE:
            return owner in parts or _withheld_only(diff, sources.get(owner, ()))
        if diff.before is None or returns(diff) or owner in gone:
            return True
        if diff.kind is EntryKind.NAME:
            return all(memory in gone or memory in worded or rests(memory)
                       for memory in diff.memories)
        if rests(owner):
            return True
        if diff.kind is EntryKind.VERSION:
            return owner in worded or before.entry((EntryKind.MEMORY, owner)) is None
        return diff.after is not None and diff.after[0] == diff.before[0] and (
            diff.after[1] in {diff.before[1], worded.get(owner)})

    return tuple(diff for diff in diffs if not allowed(diff))


def changed(diffs: Sequence[EntryDiff]) -> ForgetChangedV1:
    """What a forget changes for a reader, as its receipt keeps it."""
    memories = {diff.key[0]: diff.after for diff in diffs if diff.kind is EntryKind.MEMORY
                and (diff.after is None or diff.before is None or diff.before[1] != diff.after[1])}
    return ForgetChangedV1(
        taken=tuple(sorted(key for key, after in memories.items() if after is None)),
        reworded=tuple(sorted(key for key, after in memories.items() if after is not None)),
        earlier=tuple(sorted({
            diff.key[0] for diff in diffs if diff.kind is EntryKind.VERSION and (
                diff.after is None and diff.key[0] not in memories)})),
        withheld=tuple(
            QuoteSpanV1(evidence_id=diff.key[0], byte_start=start, byte_end=end)
            for diff in diffs if diff.kind is EntryKind.EVIDENCE and diff.before is not None
            for start, end in remaining(
                cast(Ranges, diff.before[0]),
                () if diff.after is None else cast(Ranges, diff.after[0]))))


def add_breaches(diffs: Sequence[EntryDiff], fresh: Mapping[str, bool]) -> tuple[EntryDiff, ...]:
    """The message parts an Add withholds bytes of that it did not deliver.

    Args:
        diffs: The entries it would change.
        fresh: Whether each part was delivered since the scope's last settled Add.
    """
    return tuple(diff for diff in diffs if diff.kind is EntryKind.EVIDENCE and (
        diff.before is not None and not fresh.get(diff.key[0], False)))


def _ids(found: Iterable[EntryDiff]) -> list[list[str]]:
    return [[diff.kind, *diff.key] for diff in found]


class ReadableGuard:
    """One Writer's comparison of what its transactions change."""

    def __init__(self, refuses_commits: bool = COMMITS_REFUSED) -> None:
        self.refuses_commits = refuses_commits
        self.reported: Counter[EntryKind] = Counter()
        """How many entries outside a list, or withheld by an Add that did not deliver them,
        this Writer has reported, by kind."""

    def footprint(
        self, writer: Writer, scope: tuple[ScopeKind, str], written: Mapping[RowKey, Row],
        deleted: Iterable[RowKey], *, now: int,
    ) -> tuple[tuple[EntryDiff, ...], ReadableRows]:
        """The readable entries a transaction would change, and the state before it.

        Args:
            writer: The sole owner, inside its write scope.
            scope: The transaction's scope.
            written: The post-images it writes.
            deleted: The stored rows it deletes.
            now: Its time, which both states are read at.
        """
        with suspended_reads():
            stored, gone = StoredRows(writer, *scope), [
                key for key in deleted if key[0] in READABLE_KINDS]
            keys = [*(key for key in written if key[0] in READABLE_KINDS), *gone]
            for kind in sorted({kind for kind, _ in keys}):
                stored.load(kind, (identity for found, identity in keys if found == kind))
            before = ReadableRows(stored, now)
            after = ReadableRows(RowsAfter(stored, written, gone), now, before)
            return footprint(before, after, [
                (kind, stored.get(kind, identity), written.get((kind, identity)))
                for kind, identity in keys]), before

    def planned(
        self, writer: Writer, scope: tuple[ScopeKind, str], written: Mapping[RowKey, Row],
        deleted: Iterable[RowKey], fence: ErasureFenceV1, *, now: int,
    ) -> tuple[EntryDiff, ...]:
        """Hold a forget's whole plan, before any of it is written, against its list.

        Returns:
            Every readable entry the forget changes.

        Raises:
            PlanExceeds: ``consent_exceeded``; nothing was written.
        """
        gone = frozenset(deleted)
        diffs, before = self.footprint(writer, scope, written, gone, now=now)
        self._hold(fence.worker_run_id, diffs, fence, before, planned=True)
        if fence.consent is None and any(
                key[0] in READABLE_KINDS for key in (*written, *gone)):
            raise PlanExceeds("consent_exceeded", "A physical change needs a selection")
        if not within_image(writer, before, written, gone, fence):
            raise PlanExceeds("consent_exceeded", "The proposed rows exceed this selection")
        return diffs

    def _hold(
        self, run_id: str, diffs: Sequence[EntryDiff], fence: ErasureFenceV1 | None,
        before: ReadableRows, *, planned: bool,
    ) -> None:
        if fence is None:
            self._report("forget", run_id, diffs)
            return
        if fence.consent is None:
            # Nothing a person reads changes without a list. One admitted by an older version
            # is past its plan: it finishes within what its fence names.
            found = diffs if planned else unlisted(diffs, fence, before)
        else:
            bounds = active_bounds(fence, fence.consent)
            # Even a history whose head is no longer listed needs an active item.
            found = breaches(diffs, bounds, underway=not planned)
        self._report("forget", run_id, found)
        if planned or self.refuses_commits:
            _refuse(found)

    def prepared(
        self, writer: Writer, ticket: WriteTicket, written: Mapping[RowKey, Row],
        deleted: Iterable[RowKey], *, now: int,
        add_masks: Mapping[str, Ranges] | None = None,
    ) -> None:
        """Compare one prepared transaction of a scoped owner with what it may change.

        Raises:
            PlanExceeds: ``consent_exceeded`` for a forget outside its list, when commits
                are refused; nothing was written.
        """
        run = writer.get_row("run", cast(str, ticket.run_id))
        if run is None or run["run_kind"] not in {*_ADD_RUNS, _FORGET_RUN}:
            return
        adds = run["run_kind"] in _ADD_RUNS
        if adds:
            # Only the bytes an Add withholds are in question, so only those are compared.
            written, deleted = {
                key: row for key, row in written.items() if key[0] == EVIDENCE}, ()
        gone = frozenset(deleted)
        diffs, before = self.footprint(
            writer, (cast("ScopeKind", ticket.scope_kind), cast(str, ticket.scope_id)),
            written, gone, now=now)
        if not diffs and not gone and not any(k in READABLE_KINDS for k, _ in written):
            return
        if adds:
            found = add_breaches(diffs, {
                diff.key[0]: _fresh(writer, before, diff.key[0], cast(str, ticket.scope_id))
                for diff in diffs if diff.kind is EntryKind.EVIDENCE})
            self._report("add", run["object_id"], found)
            for (_, part), after in written.items():
                prior = before.rows.get(EVIDENCE, part)
                if prior is None or (prior["withheld_spans"] == after["withheld_spans"]
                                     and prior["text"] == after["text"]):
                    continue
                bounds = () if add_masks is None else add_masks.get(part, ())
                if (not _fresh(writer, before, part, cast(str, ticket.scope_id))
                        or not within_mask(prior, after, bounds)):
                    raise PlanExceeds("consent_exceeded", "Add withholding exceeds its bounds")
            return
        fence = _fence(writer, cast(str, ticket.scope_id), run["object_id"])
        self._hold(run["object_id"], diffs, fence, before, planned=False)
        if fence is None and any(key[0] in READABLE_KINDS for key in (*written, *gone)):
            raise PlanExceeds("consent_exceeded", "The forget has no admitted selection")
        if fence is not None and not within_image(writer, before, written, gone, fence):
            raise PlanExceeds("consent_exceeded", "The staged rows exceed this selection")

    def check_plain(self, writer: Writer, rows: Iterable[tuple[str, Row]]) -> None:
        """Refuse a plain batch (``Writer.plan_rows``) that changes what a person reads: it
        writes no memory, version, link or name, and rewrites a message part only with the
        same readable bytes. What changes them passes a checked transaction, or reception,
        which only creates message parts.

        Raises:
            QuoteMemError: ``invalid_write_mode``; nothing was written.
        """
        for kind, row in rows:
            if kind not in READABLE_KINDS:
                continue
            key = (kind, cast(str, row["object_id"]))
            if kind == EVIDENCE:
                diffs, before = self.footprint(
                    writer, (row["scope_kind"], row["scope_id"]), {key: row}, (), now=0)
                prior = before.rows.get(*key)
                if not diffs and (prior is None or within_mask(prior, row, ())):
                    continue
            raise QuoteMemError("invalid_write_mode",
                                "A readable row changes only in a checked transaction")

    def _report(self, producer: str, run_id: str, found: Sequence[EntryDiff]) -> None:
        if found:
            self.reported.update(diff.kind for diff in found)
            _log.warning("%s", json.dumps({
                "event": "readable_effect", "producer": producer, "run_id": run_id,
                "entries": _ids(found)}))


def _fresh(writer: Writer, before: ReadableRows, part: str, scope_id: str) -> bool:
    """Whether a message part arrived after the last one the scope's last settled Add read."""
    row = before.rows.get("evidence", part)
    control = writer.get_control(f"finalized:{scope_id}")
    last = None if control is None else writer.get_row("run", control["value"]["run_id"])
    return row is None or last is None or last["input_ref"] is None or (
        row["ingested_commit_seq"] > cast(int, writer.read_bound_input(last)[
            "receipt_high_watermark"]))


def _fence(writer: Writer, scope_id: str, run_id: str) -> ErasureFenceV1 | None:
    """The fence a forget's worker Run writes under; None without one."""
    for row in writer.indexed_reader().scope_fences(scope_id):
        value = cast(Mapping[str, Any], row["value"])
        if cast(str, row["key"]).startswith("erasure:") and value.get("worker_run_id") == run_id:
            return ErasureFenceV1.model_validate(value)
    return None
