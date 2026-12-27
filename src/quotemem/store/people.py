"""One Writer transaction changes the people anchored by a set of memories."""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Any, Never

from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.errors import QuoteMemError
from quotemem.core.run_inputs import PersonChangeV1, PersonNameV1
from quotemem.core.statement import is_name, name_norm, token_contained
from quotemem.identity.rebind import rebound
from quotemem.identity.records import IdentityFieldsV1, PersonDecisionV1, PersonHeadV1, undo_heads
from quotemem.store.entity_ops import (
    TxnRows,
    get_or_mint,
    rebind_head,
    rederive_entity_names,
)
from quotemem.store.erasure_gate import gate_for, withheld_in
from quotemem.store.memory_commit import readability
from quotemem.store.withheld_bytes import original_row

type Row = dict[str, Any]
type Heads = dict[str, tuple[Row, Row]]


def _changed() -> Never:
    raise QuoteMemError("operation_conflict", "The people changed. Open their cards again")


def _person(txn: TxnRows, key: str) -> Row:
    row = txn.get("entity", key)
    if not row or (row["scope_kind"], row["scope_id"]) != (txn.scope_kind, txn.scope_id) or (
        row["state"] != "active"
        or unicodedata.normalize("NFKC", row["entity_type"]).casefold().strip() != "person"
    ):
        raise QuoteMemError("scope_denied", "Person unavailable")
    return row


def _identity(row: Row) -> IdentityFieldsV1:
    return IdentityFieldsV1.model_validate(row.get("identity") or {"state": "complete"})


def _write(txn: TxnRows, row: Row, record: IdentityFieldsV1, **changes: Any) -> None:
    txn.put("entity", {**row, "updated_at": max(txn.now, row["created_at"]),
                       "commit_seq": txn.commit_seq,
                       "identity": record.model_copy(update=changes).model_dump(mode="json")})


def _heads(txn: TxnRows, key: str) -> Heads:
    return {item["object_id"]: (item, head)
            for item, head in txn.current_about(key, past=True)}


def _spelling(txn: TxnRows, span: PersonNameV1, heads: Heads, source: str) -> str:
    item, version = heads[span.memory_id]
    snapshot = MemorySnapshotV2.model_validate(version["snapshot"])
    name = snapshot.statement[span.start:span.end]
    read = readability(txn)
    if (item["lifecycle_state"] == "active" and span.end <= len(snapshot.statement)
            and is_name(name) and token_contained(name, snapshot.statement)
            and not any(n.entity_id != source and name_norm(n.name) == name_norm(name)
                        for n in snapshot.naming)):
        for group in snapshot.support_groups:
            if not read.p_group(snapshot.quote_spans, group):
                continue
            for index in group:
                quote = snapshot.quote_spans[index]
                row = original_row(txn.writer, txn.get("evidence", quote.evidence_id))
                if row is None:
                    continue
                start = quote.byte_start - row["byte_start"]
                end = quote.byte_end - row["byte_start"]
                if token_contained(name, row["text"].encode()[start:end].decode()):
                    return name
    raise QuoteMemError("invalid_request", "Choose a name in a current memory and its quote")


def _move(txn: TxnRows, item: Row, head: Row, snapshot: MemorySnapshotV2,
          source: str, target: str) -> str:
    """Keep the name checks and former names of surviving annotations."""
    mid = item["object_id"]
    rebind_head(txn, item, head, snapshot, policy_release_ref=head["policy_release_ref"],
                manual=True)
    rederive_entity_names(txn, mid, before=item, rebind=(source, target))
    return str(txn.written["item", mid]["current_revision_id"])


def _undo(txn: TxnRows, owner: Row, record: IdentityFieldsV1) -> None:
    if not record.decisions:
        _changed()
    last = record.decisions[-1]
    other = _person(txn, last.other)
    identity = _identity(other)
    key = owner["object_id"]
    heads = _heads(txn, key) | _heads(txn, last.other)

    def erased(mid: str) -> bool:
        item = txn.get("item", mid)
        return item is None or item["lifecycle_state"] == "erased"

    decided = ((h.memory_id, h.revision_id, h.kept, h.moved) for h in last.heads)
    current = {mid: head["object_id"] for mid, (_, head) in heads.items()}
    if (last.action == "merge" and identity.same_as != key
            or last.action == "part" and identity.parted_from != key
            or not undo_heads(decided, current, erased)):
        _changed()
    read = readability(txn)
    restored: dict[str, str] = {}
    source, target = (key, last.other) if last.action == "merge" else (last.other, key)
    for ref in last.heads:
        if not ref.moved or ref.memory_id not in heads:
            continue
        item, head = heads[ref.memory_id]
        prior = txn.get("revision", ref.before)
        if prior is None or prior["memory_id"] != ref.memory_id or not read.p_old(
            prior["version"], item.get("history_from")
        ):
            _changed()
        old = MemorySnapshotV2.model_validate(prior["snapshot"])
        if not read.p_ver(old) or old.statement != head["snapshot"]["statement"]:
            _changed()
        restored[ref.before] = _move(txn, item, head, old, source, target)

    def resume(stack: list[PersonDecisionV1]) -> list[PersonDecisionV1]:
        """An inverse restores the same content under a fresh revision id."""
        if not stack:
            return []
        heads = [h.model_copy(update={"revision_id": restored[h.revision_id]})
                 if h.revision_id in restored else h for h in stack[-1].heads]
        return [*stack[:-1], stack[-1].model_copy(update={"heads": heads})]

    if last.action == "merge":
        _write(txn, other, identity, same_as=None, manual_link=False, held_apart_from=last.held,
               held_reason=last.reason, decisions=resume(identity.decisions))
    else:
        _write(txn, other, identity, state="complete", same_as=key, manual_link=True,
               parted_from=None,
               held_apart_from=[], held_reason=None)
    _write(txn, owner, record, decisions=resume(record.decisions[:-1]))


def decide(txn: TxnRows, request: PersonChangeV1) -> None:
    """Bind the displayed action to this scope and its unchanged heads under the Writer."""
    writer = txn.writer
    scope = txn.scope_id
    lease = writer.get_control(f"lease:finalize:{scope}")
    if gate_for(writer).adds(scope) or withheld_in(writer, scope) or (
        lease and lease["value"]["state"] in {"preparing", "held"}
    ) or writer.indexed_reader().scope_fences(scope):
        raise QuoteMemError("erasure_in_progress", "Wait for the current change to finish")
    key = request.entity_id
    owner = _person(txn, key)
    if writer.get_counter(f"scope_seq:{scope}") != request.scope_seq:
        _changed()
    record = _identity(owner)
    if record.same_as:
        _changed()
    if request.op == "undo":
        _undo(txn, owner, record)
        return
    left = _heads(txn, key)
    read = readability(txn)

    def live(heads: Heads) -> bool:
        return any(item["lifecycle_state"] == "active" and read.p_ver(
            MemorySnapshotV2.model_validate(head["snapshot"])) for item, head in heads.values())

    span = request.name_span
    name = None
    if request.op == "merge":
        assert request.other_id
        other = _person(txn, request.other_id)
        identity = _identity(other)
        if identity.same_as:
            _changed()
        moved = _heads(txn, request.other_id)
        source, target = request.other_id, key
        _write(txn, other, identity, state="complete", same_as=key, manual_link=True,
               held_apart_from=[],
               held_reason=None)
    else:
        assert span
        if not set(request.memory_ids) < left.keys():
            _changed()
        moved = {mid: left.pop(mid) for mid in request.memory_ids}
        name = _spelling(txn, span, moved, key)
        mint = hashlib.sha256(f"person:{txn.run_id}".encode()).hexdigest()
        source, target = key, get_or_mint(txn, mint_key=mint, entity_type=owner["entity_type"],
                                         existing=None)
        other = txn.written["entity", target]
        identity = _identity(other)
        _write(txn, other, identity, parted_from=key)
    if not live(left) or not live(moved):
        _changed()
    changed: list[PersonHeadV1] = []
    for mid, (item, head) in sorted((left | moved).items()):
        before = after = head["object_id"]
        if mid in moved:
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            renamed = rebound(snapshot, source, target,
                              name=name if span and span.memory_id == mid else None)
            after = _move(txn, item, head, renamed, source, target)
        changed.append(PersonHeadV1(memory_id=mid, revision_id=after, before=before,
                                    kept=mid in left, moved=mid in moved))
    choice = PersonDecisionV1(
        action=request.op, other=other["object_id"], heads=changed, sequence=txn.commit_seq,
        held=identity.held_apart_from, reason=identity.held_reason,
        named=span.memory_id if span else None, start=span.start if span else 0,
        end=span.end if span else 0)
    _write(txn, owner, record, state="complete", decisions=[*record.decisions, choice])
