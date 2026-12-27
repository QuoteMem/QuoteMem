"""Sealed requests for Adds the service still has to finish.

The write that retires the received input keeps its request, whether it orders
the Add or a forget forces a new admission. Ordering a retry replaces the
original record. Settlement or deletion of the user takes the last one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from quotemem.core.admission import session_request_family
from quotemem.core.controls import ControlRowV1, OwedAddV1, ScopeRegistrationV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json, scope_id
from quotemem.core.query import ScopeV1
from quotemem.core.readmission import admitted_request_ids, is_readmission
from quotemem.core.run_inputs import (
    InputMessageV1,
    MessagesRequestPayloadV1,
    PrivacyPosition,
    SessionAdmissionRunInputV1,
)
from quotemem.ingestion.boundary import SAVED_ADD, AddRequestV1, received_request
from quotemem.store.add_outcome import request_key
from quotemem.store.consent_withdrawal import withdrawn_since

if TYPE_CHECKING:
    from quotemem.store.withheld_bytes import WithheldSeal
    from quotemem.store.writer import Writer


def owed_control(
    writer: Writer, scope_id: str, key: str, request: AddRequestV1,
    received: SessionAdmissionRunInputV1, run_id: str, now: int, *, ordered: bool,
) -> ControlRowV1:
    """Seal the request with its original privacy setting and place in the queue."""
    said = canonical_json({**request.model_dump(mode="json"),
                           "privacy_data": received.privacy_data})
    name = f"add_owed:{scope_id}:{key}"
    return writer.materialize_control(name, {
        "run_id": run_id, "reception_sequence": received.reception_sequence or 0,
        "sealed": writer.withheld_seal().seal_words(scope_id, name, said),
    }, 0, now, run_id if ordered else None)


def saved_request(
    writer: Writer, owner: str, saved: SessionAdmissionRunInputV1,
) -> AddRequestV1:
    """Open a reception only under its registered user."""
    raw = writer.get_control(f"scope:{owner}")
    registration = None if raw is None else ControlRowV1.model_validate(raw).value
    if not isinstance(registration, ScopeRegistrationV1) or (
        registration.scope_kind != "user" or registration.raw_external_id is None
        or scope_id("user", registration.raw_external_id) != owner
    ):
        raise QuoteMemError("binding_mismatch", "Saved Add lost its external scope binding")
    return received_request(registration.raw_external_id, saved)


def _handoff(
    writer: Writer, row: Mapping[str, Any] | None,
) -> tuple[OwedAddV1, AddRequestV1] | None:
    """Only the service owns an unordered request after a forget retires its input."""
    return None if row is None or row["updated_by_run_id"] is not None else _as_sent(writer, row)


def prepared_add(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str, run_id: str,
) -> tuple[PrivacyPosition | None, Sequence[InputMessageV1]] | None:
    """Read an unordered Add under the Writer mutex, including while it awaits a retry."""
    for _, saved in writer.find_logical_candidates(run_id, "run_input"):
        if isinstance(saved, SessionAdmissionRunInputV1):
            payload = saved.request_payload
            return saved.privacy_data, (
                payload.messages if isinstance(payload, MessagesRequestPayloadV1) else ())
    key = owed_key(writer, scope, session_id, request_id)
    entry = _handoff(writer, writer.get_control(key))
    if entry is None or entry[0].run_id != run_id:
        return None
    sent = entry[1]
    return sent.privacy_data, sent.messages


class Retry(NamedTuple):
    """The sealed original that a new admission will settle."""

    key: str
    last: bool
    privacy_data: PrivacyPosition | None


def overtaken(
    writer: Writer, run: Mapping[str, Any], saved: SessionAdmissionRunInputV1,
) -> tuple[ControlRowV1 | None, str | None]:
    """Seal a first refusal, keep its original for retries and retire it on the last."""
    owner = run["scope_id"]
    if (withdrawn_since(writer, run)
            or writer.get_counter(f"erase_epoch:{owner}") == run["admitted_erase_epoch"]):
        return None, None
    scope = ScopeV1(scope_kind="user", scope_id=owner)
    request = saved_request(writer, owner, saved)
    if (original := retry_of(writer, scope, request)) is not None:
        return None, original.key if original.last else None
    key = request_key(writer, scope, request.session_id, request.request_id)
    # The service retires the input. The rejected Run has no writes of its own.
    return owed_control(writer, owner, key, request, saved, run["object_id"], run["created_at"],
                        ordered=False), None


def retry_families(scope: ScopeV1, original: AddRequestV1) -> tuple[str, ...]:
    """The Run keys for all re-admissions of this sealed request, in order."""
    return tuple(session_request_family(scope, original.session_id, identity)
                 for identity in admitted_request_ids(original.request_id)[1:])


def _retries(writer: Writer, scope: ScopeV1) -> Iterator[tuple[str, AddRequestV1]]:
    """The user's sealed requests awaiting re-admission."""
    reader, after = writer.indexed_reader(), None
    while rows := reader.scope_family_controls("add_owed", scope.scope_id, after=after):
        after = str(rows[-1]["key"])
        for row in rows:
            if (entry := _handoff(writer, row)) is None:
                continue
            _, original = entry
            yield str(row["key"]), original


def empty_retry(writer: Writer, run: Mapping[str, Any]) -> tuple[bool, str | None]:
    """Whether to retain an empty retry and which sealed original a final refusal retires."""
    if withdrawn_since(writer, run):
        return False, None
    scope = ScopeV1(scope_kind="user", scope_id=run["scope_id"])
    for key, original in _retries(writer, scope):
        families = retry_families(scope, original)
        if run["idempotency_key"] not in families:
            continue
        if writer.get_counter(f"erase_epoch:{scope.scope_id}") == run["admitted_erase_epoch"]:
            return True, None
        return False, key if run["idempotency_key"] == families[-1] else None
    return False, None


def retry_of(writer: Writer, scope: ScopeV1, request: AddRequestV1) -> Retry | None:
    """Find the still sealed original of this exact retry. Ordinary saves do no reads."""
    if not is_readmission(request.request_id):
        return None
    for key, original in _retries(writer, scope):
        ids = admitted_request_ids(original.request_id)[1:]
        if request.session_id != original.session_id or request.request_id not in ids:
            continue
        retry = original.model_copy(update={"request_id": request.request_id})
        if retry.model_dump() != request.model_dump():
            raise QuoteMemError("operation_conflict", "A re-admission changed its messages")
        return Retry(key, request.request_id == ids[-1], original.privacy_data)
    return None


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
    control = ControlRowV1.model_validate(row)
    owed = control.value
    assert isinstance(owed, OwedAddV1)
    run = writer.get_row("run", owed.run_id)
    if run is None or withdrawn_since(writer, run):
        return None
    request = opened_request(writer.withheld_seal(), run["scope_id"], control.key, owed)
    return None if request is None else (owed, request)


def opened_request(
    seal: WithheldSeal, owner: str, key: str, owed: OwedAddV1,
) -> AddRequestV1 | None:
    """Read one consent-checked request without retiring it or exposing invalid input."""
    try:
        return AddRequestV1.model_validate_json(
            seal.open_words(owner, key, owed.sealed), context=SAVED_ADD)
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
