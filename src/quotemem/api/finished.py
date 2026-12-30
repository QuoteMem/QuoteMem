"""Load one validated edition with its original sources in a single publication."""

from __future__ import annotations

import base64
import struct
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from quotemem.core.admission import admission_identity, canonicalize_admission
from quotemem.core.artifacts import EmbeddingCanaryConfigV1, FinishedSetResultV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import integrity_digest, new_ulid
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import EntityUpdateKeyV1, FinishedSetRunInputV1, FinishedSetV1
from quotemem.ingestion.authorization import check_add_grant
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.providers.canary import CANARY_TEXTS, compare_canaries
from quotemem.store.domain import DOMAIN_ADAPTERS
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.finished import DOCUMENT_ID, SampleData, bind
from quotemem.store.sample_vectors import DIMENSIONS, sample_vectors
from quotemem.store.writer import RowWrite

if TYPE_CHECKING:
    from quotemem.store.read_model import StoreReadModel
    from quotemem.store.writer import Writer


def load_records(
    writer: Writer, publisher: StoreReadModel, auth: AuthProvider, clock: Callable[[], int],
    scope: ScopeV1, user_id: str, data: SampleData, *,
    selected: frozenset[str] | None = None,
) -> bool:
    """Only an uncommitted load needs vectors. A retry leaves subsequent edits alone."""
    grant = auth.resolve(AuthRequest(requested_scope=scope, now_ms=clock()))
    check_add_grant(grant, scope, clock())
    request = FinishedSetV1(op="load_records", request_id=DOCUMENT_ID,
                            edition=integrity_digest(data))
    key = EntityUpdateKeyV1(request_id=request.request_id)
    admission = canonicalize_admission({
        "v": 1, "run_kind": "entity_update", "commit_mode": "single_compensatable",
        "principal_id": grant.principal_id, **scope.model_dump(mode="json"),
        "target_kind": "scope", "target_locator": scope.scope_id,
        "raw_business_key": key.model_dump(), "request_payload": request.model_dump(),
        "options": {},
    })
    family, digest, payload = admission_identity(admission, writer.bind_content)
    gate = gate_for(writer)
    with gate.turn(scope.scope_id, user=True), gate.shut(scope.scope_id):
        with writer.mutex:
            previous = writer.indexed_reader().latest_run("entity_update", family)
            if previous and previous["status"] == "succeeded":
                return False
            space = writer.get_control("policy:embedding_space")
            if not space:
                raise QuoteMemError("service_unhealthy", "The embedding space is unavailable")
            binding = space["value"]["embedding_space"]
            baseline = writer.read_logical(space["value"]["canary_baseline_ref"], "policy_config")
            if not isinstance(baseline, EmbeddingCanaryConfigV1) or writer.dimension != DIMENSIONS:
                raise QuoteMemError("binding_mismatch", "Wrong embedding model for demo mode")
        texts = data.texts(selected)
        vectors = sample_vectors()
        original = [list(struct.unpack(f"<{DIMENSIONS}f", base64.b64decode(v)))
                    for v in baseline.parameters.vectors]
        _, deviation = compare_canaries(original, [vectors[text] for text in CANARY_TEXTS])
        if deviation > 1e-8 or any(text not in vectors for text in texts):
            raise QuoteMemError("embedding_space_mismatch",
                                "The demo vectors do not match this store")
        with writer.write_scope():
            check_add_grant(grant, scope, clock())
            now = clock()
            lease = writer.get_control("lease:writer")
            policy = writer.get_control("policy:extraction")
            if lease is None or policy is None:
                raise QuoteMemError("service_unhealthy", "The Writer is unavailable")
            writer.register_scope(scope.scope_kind, scope.scope_id, user_id, now)
            publisher.publish_scope_registration(writer, scope, user_id)
            if previous is None:
                ticket = writer.admit_run(DOMAIN_ADAPTERS["run"].validate_python({
                    "object_id": new_ulid(), "run_kind": "entity_update",
                    "commit_mode": "single_compensatable", "status": "queued",
                    "stage": "await_input", "attempt": 0, "idempotency_key": family,
                    "run_generation": 0, "admission_digest": digest,
                    "principal_id": grant.principal_id, "scope_kind": scope.scope_kind,
                    "scope_id": scope.scope_id, "target_kind": "scope",
                    "target_id": scope.scope_id, "writer_epoch": lease["value"]["writer_epoch"],
                    "admitted_erase_epoch": writer.get_counter(f"erase_epoch:{scope.scope_id}"),
                    "admitted_consent_epoch": writer.get_counter(f"consent_epoch:{scope.scope_id}"),
                    "created_at": now,
                }))
            else:
                writer.resume_entity_update(previous["object_id"], digest)
                ticket = writer.issue_ticket(previous["object_id"])
            run_id = cast(str, ticket.run_id)
            run = writer.get_row("run", run_id)
            assert run is not None
            if not run["input_ref"]:
                source = FinishedSetRunInputV1(
                    admission_digest=digest, payload_digest=payload, run_kind="entity_update",
                    source="finished", business_key=key, request=request)
                ref = writer.put_logical_artifact(ticket, "run_input", source, created_at=now)
                writer.write_bookkeeping(ticket, [RowWrite("run", DOMAIN_ADAPTERS[
                    "run"].validate_python({**run, "input_ref": ref, "status": "running",
                                            "stage": "commit", "started_at": now,
                                            "updated_at": now}))])
            receipt = writer.put_logical_artifact(
                ticket, "result_index", FinishedSetResultV1(finished_set=request.edition),
                created_at=now)
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id,
                          writer.get_counter("commit_seq") + 1, now, run_id)
            bind(txn, data, generation=0, tenant_id=writer.tenant_id,
                 policy_release_ref=policy["value"]["current_release_ref"],
                 embedding_space=binding, vectors=vectors, verdict_ref=receipt, selected=selected)
            writer.commit_finished(
                ticket, txn.row_writes(), receipt=receipt, updated_at=clock(),
                publish=lambda committed: publisher.publish_commit(writer, committed))
            return True
