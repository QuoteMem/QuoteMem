"""A user's consent withdrawal: the durable premise of erasing all their sources.

Consent withdrawal is a privacy-erase trigger: advancing the scope's
``consent_epoch:{s}`` fences every operation admitted under the old epoch, and
the erase of the withdrawn sources (``ConsentWithdrawalInputV1``) is admitted at
the advanced epoch. The agent profile's ``delete-user`` is its producer.

In one Writer transaction the withdrawal advances ``commit_seq`` and
``consent_epoch:{s}`` together and ends the scope's live Add cycle
(``store.cycle_cancel``): everything the cycle reads and makes is about to be
erased, so nobody waits for its provider. The scope's new fence is published
through the read model's privacy path. The erase that follows is the ordinary
``PrivacyCleanup`` owner and takes the ended cycle's records with the sources.

The withdrawal is refused while the scope is quarantined or a forget, an erase, its
admission alone included, or maintenance holds it; the caller waits for those to end first.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from quotemem.core.controls import UserDeletionV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.store.cycle_cancel import (
    ENDED_RUN,
    Row,
    cancellation_rows,
    cancelled_run,
    live_cycle,
    stop_cancelled,
)

if TYPE_CHECKING:
    from quotemem.store.writer import RowWrite, Writer


def is_held(writer: Writer, scope: ScopeV1) -> bool:
    """Whether a forget, an erase (admitted or running) or maintenance holds the scope."""
    reader = writer.indexed_reader()
    return bool(reader.scope_fences(scope.scope_id)
                or reader.pending_privacy(scope.scope_id, limit=1))


def withdraw_consent(
    writer: Writer, scope: ScopeV1, *, now: int, deleting: bool = False,
) -> int:
    """Advance the scope's consent epoch, end its live Add cycle and publish both (the
    module's transaction).

    Args:
        writer: The sole Writer; its mutex must not be held by the caller.
        scope: The registered scope whose consent is withdrawn.
        now: Trusted time in epoch milliseconds for the written rows.
        deleting: Also record the user deletion so a retry keeps the same epoch.

    Returns:
        The advanced consent epoch.

    Raises:
        QuoteMemError: ``scope_denied`` for an unregistered scope; ``operation_conflict``
            while it is quarantined or held; storage and publication failures,
            after which the read model is failed closed for recovery.
    """
    from quotemem.store.read_model import StoreReadModel
    from quotemem.store.writer import RowWrite

    key = f"consent_epoch:{scope.scope_id}"
    with writer.write_scope():
        registration = writer.get_control(f"scope:{scope.scope_id}")
        if registration is None or registration["value"]["scope_kind"] != scope.scope_kind:
            raise QuoteMemError("scope_denied", "Consent withdrawal requires a registered scope")
        if writer.is_scope_quarantined(scope.scope_id):
            raise QuoteMemError("operation_conflict", "A quarantined scope must be repaired first")
        if is_held(writer, scope):
            raise QuoteMemError("operation_conflict", "A forget or an erase holds the scope")
        rows: list[RowWrite] = []
        if deleting and registration["value"]["raw_external_id"] is not None:
            # A name is needed to resume the remaining steps. A previously erased
            # user's registration only needs to fence Adds sent since that erasure.
            marker = f"user_deletion:{scope.scope_id}"
            if writer.get_control(marker) is not None:
                return writer.get_counter(key)
            rows.append(RowWrite("control", writer.materialize_control(
                marker, UserDeletionV1(begun_ms=now).model_dump(mode="json"), 0, now)))
        for name in ("commit_seq", key):
            previous = writer.get_control(name)
            if previous is None:
                raise QuoteMemError("service_unhealthy", "Required Control counter is absent")
            rows.append(RowWrite("control", writer.materialize_control(
                name, {"seq": previous["value"]["seq"] + 1}, previous["version"] + 1, now,
                previous["updated_by_run_id"],
            )))
        live = live_cycle(writer, scope)
        if live is not None:
            rows += _ended_cycle(writer, *live, now)
        _, plan = writer.plan_rows(rows, None)
        writer.write_plan(plan)
        publisher = StoreReadModel.get(writer)
        if publisher is not None:
            publisher.publish_privacy(
                writer, scope, None, writer.get_counter("commit_seq"), maintenance=False,
            )
            if live is not None:
                cycle = live[0]["value"]
                publisher.publish_finalize_cancelled(
                    writer, scope, cycle["owner_run_id"], cycle["lease_generation"],
                    cycle["writer_epoch"],
                )
        if live is not None:
            stop_cancelled(writer, scope, live[1]["object_id"])
        return writer.get_counter(key)


def _ended_cycle(writer: Writer, lease: Row, owner: Row, now: int) -> list[RowWrite]:
    """The rows that end the live cycle and every child of it that has not ended."""
    from quotemem.store.writer import RowWrite

    owner_run_id = owner["object_id"]
    rows = cancellation_rows(
        writer, lease, owner, by=owner_run_id, now=now, code="consent_fenced")
    reader = writer.indexed_reader()
    after: str | None = None
    while page := reader.run_children(owner_run_id, after=after, limit=512):
        rows += [RowWrite("run", writer.parse_row("run", cancelled_run(child, now)))
                 for child in page if child["status"] not in ENDED_RUN]
        after = page[-1]["object_id"]
    return rows


def withdrawn_since(writer: Writer, run: Mapping[str, Any]) -> bool:
    """Whether the user withdrew consent after ``run`` was admitted: what an Add's Run
    received then is erased, whatever cycle completes its request."""
    return run["admitted_consent_epoch"] < writer.get_counter(f"consent_epoch:{run['scope_id']}")
