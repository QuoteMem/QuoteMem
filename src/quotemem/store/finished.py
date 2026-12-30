"""Finished sample records and their binding to a single Writer transaction.

The file carries store rows in a local namespace. Vectors, their space and the revision
hash that covers them are the only fields absent. Validate the same row types before any
provider work, then replace the validation vector with the store's own embedding.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Set
from datetime import date
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import model_validator

from quotemem.core.entities import USER, MemorySnapshotV2
from quotemem.core.identity import ArtifactId, integrity_digest
from quotemem.store.domain import (
    FINISHED_DOCUMENT,
    EntityRowV1,
    EvidenceRowV1,
    MemoryRow,
    RevisionRowV2,
    SupersedesLinkRowV2,
)
from quotemem.store.entity_ops import TxnRows, link_row, name_rows
from quotemem.store.metadata import StrictModel
from quotemem.structure.read import binding_of

DOCUMENT_ID: Final = FINISHED_DOCUMENT
SAMPLE_USER: Final = "Alex"
SAMPLE_PATH: Final = Path(__file__).with_name("sample.json")
_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _base32(value: int, size: int) -> str:
    return "".join(_ALPHABET[(value >> n) & 31] for n in range(5 * (size - 1), -1, -5))


def record_id(at: int, key: str) -> str:
    """A stable ULID with the sample date in its timestamp field."""
    suffix = int(integrity_digest([DOCUMENT_ID, key])[:20], 16)
    return _base32(at, 10) + _base32(suffix, 16)


def bound_id(scope_id: str, generation: int, local_id: str) -> str:
    """Keep the date but give each installation in each scope its own identities."""
    if local_id == USER:
        return USER
    suffix = int(integrity_digest([DOCUMENT_ID, scope_id, generation, local_id])[:20], 16)
    return local_id[:10] + _base32(suffix, 16)


class SampleMemory(StrictModel):
    """One message, its quoted fact and the optional predecessor it replaces."""

    evidence: EvidenceRowV1
    item: MemoryRow
    revision: RevisionRowV2
    update: SupersedesLinkRowV2 | None = None

    @property
    def quote(self) -> str:
        """Only the readable range goes to an embedding provider."""
        span, = self.revision.snapshot.quote_spans
        return self.evidence.text.encode()[span.byte_start:span.byte_end].decode()

    @model_validator(mode="after")
    def check_support(self) -> Self:
        source, item, head = self.evidence, self.item, self.revision
        fact = head.snapshot
        if (item.object_id, item.current_revision_id, item.entity_id, item.statement_digest) != (
                head.memory_id, head.object_id, fact.entity_id, fact.statement_digest):
            raise ValueError("A sample memory must agree with its head")
        if (fact.pipeline_version != DOCUMENT_ID or head.source_candidate_id is not None
                or source.source_descriptor is None
                or source.source_descriptor.document_id != DOCUMENT_ID
                or source.role != "user" or source.state != "active"
                or source.route_state != "indexed" or source.byte_start
                or head.version != 1 or source.source_observed_at != item.created_at
                or head.evidence_ids != [source.object_id] or fact.support_groups != [[0]]):
            raise ValueError("Invalid sample source or revision")
        span, = fact.quote_spans
        if span.byte_start or not self.quote.strip() or (
                span.byte_end != len(self.quote.encode())):
            raise ValueError("Invalid sample quote range")
        if source.withheld_spans:
            cut, = source.withheld_spans
            if (cut.byte_start, cut.byte_end, source.text) != (
                    span.byte_end, source.byte_end, self.quote + " xxxx"):
                raise ValueError("Only a filled suffix may follow a sample quote")
        elif span.byte_end != source.byte_end:
            raise ValueError("The sample quote does not cover its source")
        if fact.structure and fact.structure.binding != binding_of(fact):
            raise ValueError("Stale sample name locations")
        return self


class SampleData(StrictModel):
    """A self-contained ordered set of finished rows with local references."""

    schema_version: Literal[1]
    record_schema: str
    today: str
    species: dict[str, str]
    entities: list[EntityRowV1]
    memories: list[SampleMemory]

    @model_validator(mode="after")
    def check_links(self) -> Self:
        date.fromisoformat(self.today)
        ids = {row.object_id for row in self.entities}
        if len(ids) != len(self.entities) or not self.species.keys() <= ids:
            raise ValueError("Invalid sample entity catalogue")
        ids.add(USER)
        seen: dict[str, MemoryRow] = {}
        retired: set[str] = set()
        claimed: set[str] = set(ids)
        last = -1
        for memory in self.memories:
            source, item, head = memory.evidence, memory.item, memory.revision
            for row in (source, item, head, memory.update):
                if row is not None:
                    if row.object_id in claimed:
                        raise ValueError("Repeated sample record id")
                    claimed.add(row.object_id)
            if not set(head.snapshot.anchors) <= ids or item.created_at <= last:
                raise ValueError("Invalid sample subjects or order")
            last = item.created_at
            if link := memory.update:
                prior = seen.get(link.target_key)
                if (not prior or prior.object_id in retired or link.relation != "update"
                        or link.source_revision_id != head.object_id
                        or prior.entity_id != item.entity_id
                        or prior.retired_at != link.effective_at
                        or link.effective_at != item.created_at
                        or head.reason_code != "update"):
                    raise ValueError("Invalid sample version link")
                retired.add(prior.object_id)
            elif head.reason_code != "independent":
                raise ValueError("Missing sample version link")
            seen[item.object_id] = item
        for key, item in seen.items():
            if item.lifecycle_state != ("superseded" if key in retired else "active"):
                raise ValueError("Inconsistent sample lifecycle")
        if not seen:
            raise ValueError("The sample is empty")
        return self

    def texts(self, selected: Set[str] | None = None) -> list[str]:
        """Statements and readable source text in the order of the bundled vectors."""
        return list(dict.fromkeys(
            text for m in self.memories if selected is None or m.item.object_id in selected
            for text in (m.revision.snapshot.statement, m.quote)
        ))


def parse_sample(raw: bytes) -> SampleData:
    """Validate the portable records, including the usual snapshot and source checks."""
    body: dict[str, Any] = json.loads(raw)
    vector = {"embedding": [1.0] + [0.0] * 1023, "embedding_space": "unbound@sample@1024"}
    for memory in body["memories"]:
        revision = memory["revision"]
        snapshot = revision["snapshot"]
        source = memory["evidence"]
        if vector.keys() & (source.keys() | snapshot.keys()) or "content_hash" in revision:
            raise ValueError("A portable sample cannot specify its embedding space")
        source.update(vector)
        snapshot.update(vector)
        revision["content_hash"] = integrity_digest(snapshot)
    return SampleData.model_validate(body)


def load_sample() -> SampleData:
    """Read the packaged records for the Writer and journal replay."""
    return parse_sample(SAMPLE_PATH.read_bytes())


def _bound_fact(
    snapshot: MemorySnapshotV2, ids: Mapping[str, str], vector: list[float],
    space: str, verdict: str,
) -> MemorySnapshotV2:
    fact = snapshot.model_copy(update={
        "entity_id": ids[snapshot.entity_id],
        "about_entity_ids": sorted(ids[key] for key in snapshot.about_entity_ids),
        "naming": [n.model_copy(update={"entity_id": ids[n.entity_id]})
                   for n in snapshot.naming],
        "quote_spans": [s.model_copy(update={"evidence_id": ids[s.evidence_id]})
                        for s in snapshot.quote_spans],
        "embedding": vector, "embedding_space": space, "verdict_ref": ArtifactId(verdict),
    })
    if structure := fact.structure:
        mentions = [m.model_copy(update={"entity_id": ids[m.entity_id]})
                    for m in structure.mentions]
        ties = [t.model_copy(update={"entity_id": ids[t.entity_id]}) for t in structure.ties]
        rebound = structure.model_copy(update={
            "binding": binding_of(fact),
            "mentions": sorted(mentions, key=lambda m: m.order_key),
            "ties": sorted(ties, key=lambda t: t.entity_id),
        })
        fact = fact.model_copy(update={"structure": rebound})
    return fact


def bind(
    txn: TxnRows, data: SampleData, *, generation: int, tenant_id: str,
    policy_release_ref: str, verdict_ref: str, embedding_space: str,
    vectors: Mapping[str, list[float]], selected: Set[str] | None = None,
) -> None:
    """Stage the selected local memory IDs and their dependencies in the caller's batch."""
    def local(key: str) -> str:
        return bound_id(txn.scope_id, generation, key)

    rows = [m for m in data.memories if selected is None or m.item.object_id in selected]
    kept = {m.item.object_id for m in rows}
    if selected is not None and kept != selected:
        raise ValueError("Unknown sample memory")
    ended = {m.update.target_key for m in rows if m.update}
    subjects = {key for m in rows for key in m.revision.snapshot.anchors}
    ids = {key: local(key) for key in subjects}
    scope = {"scope_kind": txn.scope_kind, "scope_id": txn.scope_id}
    for entity in data.entities:
        if entity.object_id in subjects:
            key = ids[entity.object_id]
            txn.put("entity", {
                **entity.model_dump(mode="json"), **scope, "object_id": key,
                "mint_key": str(integrity_digest([DOCUMENT_ID, key])),
                "created_by_run_id": txn.run_id, "commit_seq": txn.commit_seq,
            })
    for m in rows:
        source, item, revision = m.evidence, m.item, m.revision
        part_id = ids[source.object_id] = local(source.object_id)
        vector = vectors[m.quote]
        evidence = source.model_dump(mode="json")
        if cuts := evidence["withheld_spans"]:
            cut, = cuts
            cut["run_id"] = txn.run_id
            cut["remainder"] = {
                "ranges": [[cut["byte_start"], cut["byte_end"]]],
                "embedding": vector, "embedding_space": embedding_space,
            }
        txn.put("evidence", {
            **evidence, **scope, "object_id": part_id, "tenant_id": tenant_id,
            "request_id": local(source.request_id), "session_id": local(source.session_id),
            "ingested_commit_seq": txn.commit_seq, "origin_run_id": txn.run_id,
            "embedding": vector, "embedding_space": embedding_space,
        })
        fact = _bound_fact(revision.snapshot, ids, vectors[revision.snapshot.statement],
                           embedding_space, verdict_ref)
        head = txn.put("revision", {
            **revision.model_dump(mode="json", exclude={"snapshot"}),
            "object_id": local(revision.object_id), "memory_id": local(item.object_id),
            "snapshot": fact.model_dump(mode="json"), "evidence_ids": [part_id],
            "origin_run_id": txn.run_id, "policy_release_ref": policy_release_ref,
            "commit_seq": txn.commit_seq, "content_hash": str(integrity_digest(fact)),
        })
        image = item.model_dump(mode="json")
        if item.lifecycle_state == "superseded" and item.object_id not in ended:
            # The journal replays this retirement separately when the successor is gone.
            image.update(lifecycle_state="active", retired_at=None, updated_at=item.created_at)
        stored = txn.put("item", {
            **image, **scope, "object_id": head["memory_id"], "entity_id": fact.entity_id,
            "current_revision_id": head["object_id"], "commit_seq": txn.commit_seq,
        })
        for name in name_rows(txn, stored, head):
            key = f"name:{name['annotation_index']}:{head['object_id']}"
            txn.put("entity_name", {**name, "created_at": item.created_at,
                                    "object_id": record_id(item.created_at, key)})
        for key in fact.about_entity_ids:
            link = link_row(txn, head, "about_entity", key)
            link_id = record_id(item.created_at, f"about:{head['object_id']}:{key}")
            txn.put("link", {**link, "created_at": item.created_at, "object_id": link_id})
        if m.update and m.update.target_key in kept:
            txn.put("link", {
                **m.update.model_dump(mode="json"), **scope,
                "object_id": local(m.update.object_id), "source_revision_id": head["object_id"],
                "target_key": local(m.update.target_key), "verdict_ref": verdict_ref,
            })
