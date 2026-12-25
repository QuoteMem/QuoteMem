"""Project a keyed terminal forget checkpoint into one Add report row."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from quotemem.api.memory_forget import (
    ForgetStatementOutcomeV1,
    MemoryForgetStatementResponseV1,
)
from quotemem.core.controls import HandledInChat
from quotemem.core.forget_outcome import INCOMPLETE, VERIFIED, stored_status
from quotemem.core.identity import ContentBindingDigest
from quotemem.store.forget_ledger import (
    NOTHING_MATCHED,
    TERMINAL,
    WHICH_ONE,
    ForgetPlanV2,
    IncompleteKind,
    PlanReceiptV1,
    StatementRemainReceiptV1,
)

_EXPIRED: Final = "expired"


@dataclass(frozen=True, slots=True)
class AddForgetReceipt:
    """An Add outcome for one request, with its original checkpoint identity.

    The counts describe that request's effects. A statement receipt that omits
    effect counts leaves them unset. Remain counts and recorded locators can
    differ when the checkpoint has only a count. The receipt is for replay.
    """

    request_key: ContentBindingDigest
    plan_id: ContentBindingDigest
    status: HandledInChat | Literal["incomplete", "which_one"]
    forgotten: int | None
    withheld: int | None
    earlier: bool
    incomplete: IncompleteKind | None
    remains_count: int
    remains: tuple[StatementRemainReceiptV1, ...]
    receipt: PlanReceiptV1


def _after_sweep(receipt: PlanReceiptV1) -> PlanReceiptV1:
    """The confirmed write still owns its original counts and disposition ids."""
    statement = receipt.statement
    if statement is None or statement.recheck_verified is not True:
        return receipt
    checked = statement.model_copy(update={
        "outcomes": [row for row in statement.outcomes if row.outcome != "left_readable"],
        "remains": [],
    })
    return receipt.model_copy(update={"statement": checked, "remains": 0})


def project_add_forget_receipt(
    checkpoint: ForgetPlanV2, *, request_key: ContentBindingDigest, plugin_handled: bool,
) -> AddForgetReceipt | None:
    """Project the retained ledger result of one authorized Add forget request.

    Args:
        checkpoint: The ledger checkpoint for this request in the authorized scope.
            Its receipt counts must be attributable to this one request.
        request_key: The service-issued key already authorized for the Add.
        plugin_handled: Whether the plugin handled this request before the Add joined.
            The caller supplies the execution provenance because the checkpoint's
            route records which caller prepared the plan.

    Returns:
        One row for a terminal checkpoint, or None while the request is still active.

    Raises:
        ValueError: The checkpoint has a different or absent request key, or the terminal
            checkpoint lacks its receipt.
    """
    if checkpoint.request_key != request_key:
        raise ValueError("The checkpoint must match the authorized request key")
    if checkpoint.state not in TERMINAL:
        return None
    receipt = checkpoint.receipt
    if receipt is None:
        raise ValueError("A terminal Add checkpoint must carry its receipt")

    receipt = _after_sweep(receipt)
    statement = receipt.statement
    reports_counts = statement is None or statement.reports_counts
    incomplete = "expired" if checkpoint.state == _EXPIRED else checkpoint.incomplete
    if statement is not None and statement.recheck_verified is not None:
        decision = stored_status(checkpoint.state, statement.recheck_verified)
        incomplete = None if decision == VERIFIED else incomplete or "unchecked"
    status: HandledInChat | Literal["incomplete", "which_one"]
    if checkpoint.state == WHICH_ONE:
        status = WHICH_ONE
    elif incomplete is not None:
        status = INCOMPLETE
    elif receipt.taken or receipt.withheld or (
        statement is not None and not statement.reports_counts
        and any(row.outcome in (VERIFIED, "taken_whole") for row in statement.outcomes)
    ):
        status = "forgotten"
    else:
        status = "nothing_matched"
    return AddForgetReceipt(
        request_key=request_key, plan_id=checkpoint.plan_id, status=status,
        forgotten=receipt.taken if reports_counts else None,
        withheld=receipt.withheld if reports_counts else None,
        earlier=plugin_handled and checkpoint.state not in (NOTHING_MATCHED, WHICH_ONE),
        incomplete=incomplete, remains_count=receipt.remains,
        remains=() if statement is None else tuple(statement.remains), receipt=receipt,
    )



def project_statement_replay(
    checkpoint: ForgetPlanV2, *, scope_state: Literal["ready", "maintenance_pending"],
) -> MemoryForgetStatementResponseV1 | None:
    """Build the terminal answer of an already authenticated keyed statement."""
    receipt = checkpoint.receipt
    if (checkpoint.request_key is None or receipt is None or receipt.statement is None
            or checkpoint.state not in (VERIFIED, INCOMPLETE)):
        return None
    receipt = _after_sweep(receipt)
    statement = receipt.statement
    if statement is None or statement.request_digest is None:
        return None
    return MemoryForgetStatementResponseV1(
        status=stored_status(checkpoint.state, statement.recheck_verified),
        request_digest=statement.request_digest,
        request_key=checkpoint.request_key, scope_state=scope_state,
        outcomes=[ForgetStatementOutcomeV1.model_validate(row.model_dump())
                  for row in statement.outcomes],
        forgotten=receipt.taken if statement.reports_counts else None,
        withheld_spans=receipt.withheld if statement.reports_counts else None,
        affected=list(statement.affected), remains=list(statement.remains),
        account=statement.account,
    )
