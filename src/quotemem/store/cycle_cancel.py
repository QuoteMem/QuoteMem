"""End a scope's live Add cycle from outside its owner.

A forget and a user's deletion take away what the cycle was reading. Each ends it in the
transaction of its own admission, whether the owner runs, waits for its provider or was not
held yet: the lease becomes ``cancelled`` and the owner Run fails, so neither can act again
and a late provider reply is neither stored nor settled. ``owner_lease.cancelled_settled``
proves the end before the scope's next cycle, which reprocesses the requests left.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from quotemem.core.controls import CancelledFinalizeLeaseV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1

if TYPE_CHECKING:
    from quotemem.store.writer import RowWrite, Writer

type Row = dict[str, Any]
type FenceCode = Literal["erase_fenced", "consent_fenced"]

ENDED_RUN: Final = frozenset({"succeeded", "failed"})


def live_cycle(writer: Writer, scope: ScopeV1) -> tuple[Row, Row] | None:
    """The scope's live finalize lease and its owner Run, or None.

    A ``released`` cycle has no owner left to cancel: its history stays provable
    (``released_history``), so only a ``preparing`` or ``held`` cycle is live.
    """
    lease = writer.get_control(f"lease:finalize:{scope.scope_id}")
    if lease is None or lease["value"].get("state") not in {"preparing", "held"}:
        return None
    owner = writer.get_row("run", lease["value"]["owner_run_id"])
    if owner is None:
        raise QuoteMemError("reference_missing", "A live finalize lease lost its owner")
    return lease, owner


def cancelled_run(run: Mapping[str, Any], now: int, code: FenceCode = "erase_fenced") -> Row:
    """A cancelled Run's post-image."""
    return dict(run, status="failed", failure_code=code, updated_at=now, finished_at=now)


def cancellation_rows(
    writer: Writer, lease: Row, owner: Row, *, by: str, now: int,
    code: FenceCode = "erase_fenced",
) -> list[RowWrite]:
    """The rows that end a live cycle: its lease, and its owner Run unless that ended.

    Args:
        writer: The sole Writer, inside the caller's write scope.
        lease: The live lease (`live_cycle`).
        owner: Its owner Run.
        by: The Run that writes the cancelled lease, which proves its end.
        now: The caller's action time.
        code: What the owner Run fails with.
    """
    from quotemem.store.writer import RowWrite

    value = lease["value"]
    cancelled = CancelledFinalizeLeaseV1(
        state="cancelled", lease_generation=value["lease_generation"],
        owner_run_id=value["owner_run_id"], writer_epoch=value["writer_epoch"],
        heartbeat_at=value["heartbeat_at"], cancelled_from=value["state"],
        cancelled_at=now, cancel_reason="hard_erase",
    )
    rows = [RowWrite("control", writer.materialize_control(
        cast(str, lease["key"]), cancelled.model_dump(mode="json"), lease["version"] + 1, now, by,
    ))]
    if owner["status"] not in ENDED_RUN:
        rows.append(RowWrite("run", writer.parse_row("run", cancelled_run(owner, now, code))))
    return rows


def stop_cancelled(writer: Writer, scope: ScopeV1, owner_run_id: str) -> None:
    """Tell a cancelled owner's invocation to stop at its next check, and let the in-memory
    admission order go on as after a release."""
    from quotemem.service.bench_workers import BenchWork

    pool = writer._finalize_pool  # pyright: ignore[reportPrivateUsage]
    if pool is not None:
        pool.retire_owner(BenchWork(scope.scope_id, owner_run_id, "finalize"))
    writer.add_admission.owner_released(scope.scope_id)
