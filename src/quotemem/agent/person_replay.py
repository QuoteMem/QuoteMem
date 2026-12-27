"""Match the original messages of a card decision to the fresh extraction."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, NamedTuple

from quotemem.agent.journal import JournalAddV1, JournalPersonV1, held_digest
from quotemem.api.memory_graph import graph_type
from quotemem.api.memory_list import MemoryListV1
from quotemem.api.subject_reads import message_key
from quotemem.core.admission import entity_update_family
from quotemem.core.entities import USER, MemorySnapshotV2
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import MemoryTableRows
from quotemem.store.memory_commit import readability
from quotemem.store.metadata import StrictModel
from quotemem.store.writer import Writer

type Reason = Literal[
    "A message no longer has one matching memory.",
    "The memories no longer identify the same people.",
    "The chosen spelling is no longer in the memory.",
    "The decision conflicts with the rebuilt memories.",
]


class MissedPersonV1(StrictModel):
    """The rebuild result stores only locators. Doctor looks up the names afresh."""

    scope_id: str
    action: Literal["merge", "part"]
    left: list[str]
    right: list[str]
    reason: Reason

    def describe(self, listed: MemoryListV1 | None) -> dict[str, str]:
        """Name each side from current, visible memories only."""
        def names(ids: list[str]) -> str:
            wanted = set(ids)
            current = dict.fromkeys(
                n.name for memory in (listed.memories if listed else ())
                if memory.memory_id in wanted for subject in memory.subjects
                if subject.entity_type == "person" for n in subject.names if n.kind != "former")
            return ", ".join(current) or "Name unavailable"

        return {"action": self.action, "first": names(self.left), "second": names(self.right),
                "reason": self.reason}


def person_request(entry: JournalAddV1, index: int) -> str:
    """A card decision and its sealed media receipts share this replay id."""
    return "person-" + message_key(entry.session_id, entry.request_id, index)


class ReplayedDecision(NamedTuple):
    """The run that applied a decision and the exact input it admitted."""

    succeeded: bool
    request: dict[str, Any]
    run_id: str


def replayed_decision(
    writer: Writer, scope: ScopeV1, principal: str, request: str, decision: JournalPersonV1,
) -> ReplayedDecision | None:
    """Return the outcome and bound request, including the rebuilt card ids."""
    family = entity_update_family(scope, principal, request)
    run = writer.indexed_reader().latest_run("entity_update", family)
    if not run or not run["input_ref"]:
        return None
    body = writer.read_bound_input(run)
    if (body.get("source") != "sdk" or body["request"]["op"] != decision.action
            or body["request"]["request_id"] != request):
        raise QuoteMemError("binding_mismatch", "A replayed decision changed its request")
    return ReplayedDecision(run["status"] == "succeeded", body["request"], run["object_id"])


def replay_person(
    txn: TxnRows, entry: JournalAddV1, index: int, principal: str,
    apply: Callable[[dict[str, Any]], str],
) -> MissedPersonV1 | None:
    """Replay under the Writer's ordinary scoped request and forget rules."""
    decision = entry.people[index]
    request = person_request(entry, index)
    scope = ScopeV1(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
    replayed = replayed_decision(txn.writer, scope, principal, request, decision)
    if replayed is not None:
        # A published decision has already changed the graph and its sequence number.
        if not replayed.succeeded:
            apply(replayed.request)
        return None
    by_message: dict[tuple[str, ...], list[str]] = {}
    snapshots: dict[str, MemorySnapshotV2] = {}
    read = readability(txn)
    for item in txn.pages(MemoryTableRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id)):
        head = txn.get("revision", item["current_revision_id"])
        if not head or not head["snapshot"]["statement"]:
            continue
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        if not read.p_ver(snapshot):
            continue
        keys = {message_key(e["session_id"], e["request_id"], e["ordinal"])
                for q in snapshot.quote_spans if (e := txn.get("evidence", q.evidence_id))}
        mid = item["object_id"]
        by_message.setdefault(tuple(sorted(keys)), []).append(mid)
        snapshots[mid] = snapshot

    left: list[str] = []
    right: list[str] = []

    def missed(reason: Reason) -> MissedPersonV1:
        return MissedPersonV1(scope_id=txn.scope_id, action=decision.action, reason=reason,
                              left=left, right=right)

    matched: list[str] = []
    for fact in decision.facts:
        possible = by_message.get(tuple(fact.messages), []) if fact.messages else []
        found = possible
        if len(found) > 1:
            found = [mid for mid in found if held_digest(snapshots[mid].statement)
                     == fact.statement]
        if fact.kept:
            left.extend(found or possible)
        if fact.moved:
            right.extend(found or possible)
        if len(found) == 1:
            matched.extend(found)
    known = set(matched)
    if len(known) != len(decision.facts):
        return missed("A message no longer has one matching memory.")

    def people(ids: list[str]) -> set[str]:
        if not ids:
            return set()
        common = set(snapshots[ids[0]].anchors)
        for mid in ids[1:]:
            common.intersection_update(snapshots[mid].anchors)
        return {key for key in common if key != USER and (row := txn.get("entity", key))
                and graph_type(row["entity_type"]) == "person"}

    pairs = [(a, b) for a in people(left) for b in people(right)
             if (a == b) == (decision.action == "part")]
    if len(pairs) != 1:
        return missed("The memories no longer identify the same people.")
    (first, second), = pairs
    if any({first, second}.intersection(snapshot.anchors) and mid not in known
           for mid, snapshot in snapshots.items()):
        return missed("The memories no longer identify the same people.")
    change: dict[str, Any] = {"op": decision.action, "request_id": request, "entity_id": first,
                              "scope_seq": txn.writer.get_counter(f"scope_seq:{txn.scope_id}")}
    if decision.action == "merge":
        change["other_id"] = second
    else:
        span = _name(decision, matched, snapshots)
        if not span:
            return missed("The chosen spelling is no longer in the memory.")
        change.update(memory_ids=right, name_span=span)
    try:
        apply(change)
    except QuoteMemError as error:
        if error.code not in {"invalid_request", "scope_denied", "operation_conflict"}:
            raise
        return missed("The decision conflicts with the rebuilt memories.")
    return None


def _name(decision: JournalPersonV1, matched: list[str],
          snapshots: dict[str, MemorySnapshotV2]) -> dict[str, str | int] | None:
    """Locate the chosen spelling again even if the new statement moved it."""
    for fact, mid in zip(decision.facts, matched, strict=True):
        if fact.spelling and fact.moved and fact.length > 0:
            text = snapshots[mid].statement
            for i in range(len(text) - fact.length + 1):
                if held_digest(text[i:i + fact.length]) == fact.spelling:
                    return {"memory_id": mid, "start": i, "end": i + fact.length}
    return None
