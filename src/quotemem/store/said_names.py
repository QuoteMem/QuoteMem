"""Who bears a name, and what the readable memories about an entity say, as a transaction
leaves them.

A forget that took the memory giving a name took the name only when nothing goes on saying it
(``forgotten_names.still_said``). The commit asks that of the names in a new fact, and the late
gate of the names in a message older than the forget.
"""

from __future__ import annotations

from collections.abc import Iterator

from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.forgotten_names import occurrences
from quotemem.core.statement import name_norm
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EntityNameRows, MemoryTableRows
from quotemem.store.memory_commit import readability


def _named_by(txn: TxnRows, revision_id: str, at: int) -> bool:
    """A rebuild writes the name row anew. Its sources keep their original receipt times."""
    head = txn.get("revision", revision_id)
    if head is None:
        return False
    snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
    ids = head["evidence_ids"]
    rows = txn.writer.scope_messages().rows(txn.writer, ids)
    earlier = {key for key, row in zip(ids, rows, strict=True)
               if row is not None and row["ingested_at"] <= at}
    return any(all(snapshot.quote_spans[i].evidence_id in earlier
                   for i in snapshot.support_groups[group])
               for group in readability(txn).sources(snapshot))


def name_bearers(txn: TxnRows, name: str, *, by: int | None = None) -> set[str]:
    """Who bears a name. For an old message, only a name held by its forget can count."""
    norm = name_norm(name)
    return {str(row["entity_id"]) for row in txn.merged("entity_name", txn.pages(
        EntityNameRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id, name_norms=(norm,))),
        lambda row: row["name_norm"] == norm)
        if by is None or row["created_at"] <= by or _named_by(txn, row["naming_revision_id"], by)
    } if norm else set()


def memories_about(txn: TxnRows, entity_id: str) -> list[str]:
    """The memories whose head anchors or is about an entity, in id order."""
    found = {str(row["object_id"]) for row in txn.memories_of(entity_id)}
    for link in txn.links_to("about_entity", entity_id):
        revision = txn.get("revision", str(link["source_revision_id"]))
        if revision is not None:
            found.add(str(revision["memory_id"]))
    return sorted(found)


def said_about(txn: TxnRows, entity_id: str | None, *,
               name: str = "") -> Iterator[tuple[str, str]]:
    """What readable memories say, limited to the bearer when the store still knows them."""
    read = readability(txn)
    if entity_id is None or txn.get("entity", entity_id) is None:
        query = MemoryTableRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
        items = txn.pages(query)
    else:
        items = (txn.get("item", memory_id) for memory_id in memories_about(txn, entity_id))
    for _item, head in txn.heads(
            item for item in items if item is not None and item["lifecycle_state"] == "active"):
        if head is not None and head["snapshot"]["statement"] and (
                not name or occurrences(name, head["snapshot"]["statement"])):
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            if read.p_ver(snapshot):
                yield snapshot.entity_id, snapshot.statement
