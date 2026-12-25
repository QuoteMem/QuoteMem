"""The Adds whose forget work is not done, which the next start of the service finishes.

An Add is ordered first. Then its owner reads it, its requests to forget are carried out and
what it says is checked against what its user forgot (``service/chat_forget.py``). Ordering
replaces the saved input by Evidence and a witness without words, and neither gives the request
back as it was sent. The transaction that orders an Add therefore keeps the request, sealed
(``store.withheld_bytes``), as ``add_owed:{scope}:{request_key}`` (`OwedAddV1`). The record goes
in the write that ends that work, whatever came of it (``ForgetLedger.keep_turn``; without
one `settle_owed` removes it), and with a deleted user (``Writer.drop_forget_state``). An Add
that still has one at a start is completed again (``service/add_followup.py``), and so is one
that nobody works on when a removal of kept privacy data waits for it (``api.remove_kept``). A
record that nobody can finish leaves when it is read (`owed_adds`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from quotemem.core.controls import ControlRowV1, OwedAddV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import SessionAdmissionRunInputV1
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.store.add_outcome import request_key
from quotemem.store.consent_withdrawal import withdrawn_since

if TYPE_CHECKING:
    from quotemem.store.writer import Writer


def owed_control(
    writer: Writer, scope_id: str, key: str, request: AddRequestV1,
    received: SessionAdmissionRunInputV1, run_id: str, now: int,
) -> ControlRowV1:
    """The record of an Add that is being ordered, for its ordering transaction."""
    said = canonical_json({**request.model_dump(mode="json"),
                           "privacy_data": received.privacy_data})
    name = f"add_owed:{scope_id}:{key}"
    return writer.materialize_control(name, {
        "run_id": run_id, "reception_sequence": received.reception_sequence or 0,
        "sealed": writer.withheld_seal().seal_words(scope_id, name, said),
    }, 0, now, run_id)


def owed_adds(
    writer: Writer, scope_id: str | None = None,
) -> list[tuple[OwedAddV1, AddRequestV1]]:
    """Every Add that still has a record, of one scope or of all, as it was sent. A record whose
    work nobody can do any more leaves: its user withdrew consent since, or it cannot be
    opened."""
    reader, after = writer.indexed_reader(), None
    found: list[tuple[OwedAddV1, AddRequestV1]] = []
    lost: list[str] = []
    while rows := (reader.owed_adds(after=after) if scope_id is None
                   else reader.scope_family_controls("add_owed", scope_id, after=after)):
        after = str(rows[-1]["key"])
        for row in rows:
            if (each := _as_sent(writer, row)) is None:
                lost.append(str(row["key"]))
            else:
                found.append(each)
    if lost:
        writer.delete_controls(lost)
    return found


def _as_sent(writer: Writer, row: Mapping[str, Any]) -> tuple[OwedAddV1, AddRequestV1] | None:
    control, seal = ControlRowV1.model_validate(row), writer.withheld_seal()
    owed = control.value
    assert isinstance(owed, OwedAddV1)
    run = writer.get_row("run", owed.run_id)
    if run is None or withdrawn_since(writer, run):
        return None
    try:
        return owed, AddRequestV1.model_validate_json(
            seal.open_words(run["scope_id"], control.key, owed.sealed))
    except (QuoteMemError, ValueError):
        return None


def owed_key(writer: Writer, scope: ScopeV1, session_id: str, request_id: str) -> str:
    """The key of an Add's record."""
    return f"add_owed:{scope.scope_id}:{request_key(writer, scope, session_id, request_id)}"


def settle_owed(writer: Writer, scope: ScopeV1, session_id: str, request_id: str) -> None:
    """The forget work of an Add ended: nothing of it is owed any more, also where no write
    of its own ended it."""
    key = owed_key(writer, scope, session_id, request_id)
    if writer.get_control(key) is not None:
        writer.delete_controls([key])
