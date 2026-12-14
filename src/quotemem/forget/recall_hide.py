"""Project durable unsettled forget Controls before a workspace serves recall."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import TYPE_CHECKING

from quotemem.core.controls import ControlRowV1
from quotemem.core.entities import USER
from quotemem.core.errors import QuoteMemError
from quotemem.forget.hidden import (
    HIDDEN_STATE,
    HIDDEN_TTL_MS,
    CoveredRevisionV2,
    ForgetRequestHiddenV2,
    HiddenSource,
)
from quotemem.store.domain import RevisionRowV2
from quotemem.store.indexed import MAX_PAGE_SIZE

if TYPE_CHECKING:
    from quotemem.store.writer import RowWrite, Writer, WriteTicket

_ACTIVE_EVIDENCE = "active"
_USER_MESSAGE = "user"


def _controls(
    writer: Writer, scope_id: str,
) -> Iterator[tuple[ControlRowV1, ForgetRequestHiddenV2]]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.scope_family_controls("forget_hidden", scope_id, after=after,
                                            limit=MAX_PAGE_SIZE)
        for raw in page:
            control = ControlRowV1.model_validate(raw)
            if not isinstance(control.value, ForgetRequestHiddenV2):
                raise QuoteMemError("binding_mismatch", "Hidden visibility Control changed type")
            yield control, control.value
        if len(page) < MAX_PAGE_SIZE:
            return
        after = str(page[-1]["key"])


class HiddenIndex:
    """Workspace projection of active holds at one read clock."""

    def __init__(self, records: Iterable[ForgetRequestHiddenV2], *, now: int) -> None:
        self._hidden = frozenset(
            (record.scope_id, ref.memory_id)
            for record in records if record.active_at(now) for ref in record.covered
        )

    def hidden(self, scope_id: str) -> frozenset[str]:
        """Return the union of every active hold of the exact scope."""
        return frozenset(memory for scope, memory in self._hidden if scope == scope_id)


def hidden_in(writer: Writer, scope_id: str, *, now: int) -> frozenset[str]:
    """Read the committed coverage without taking the Writer mutex.

    Coverage and its revision commit together before the read model publishes the revision.
    """
    return HiddenIndex(
        (record for _, record in _controls(writer, scope_id)), now=now,
    ).hidden(scope_id)


def stage_hidden(
    writer: Writer, ticket: WriteTicket, sources: Sequence[HiddenSource], *, now: int,
) -> None:
    """Bind read source coordinates before accepting the extraction reply for replay.

    Empty coverage is inert. The Writer adds coverage in the same transaction
    that writes its revisions. Repeating extraction preserves the first expiry
    and any explicit disposition.
    """
    from quotemem.store.writer import RowWrite

    if not sources:
        return
    with writer.write_scope():
        writer.check_ticket(ticket)
        if ticket.scope_id is None:
            raise QuoteMemError("scope_denied", "Hidden source requires a scoped Add owner")
        rows: dict[str, RowWrite] = {}
        for source in sources:
            parts = writer.get_rows("evidence", [span.evidence_id for span in source.spans])
            origin: tuple[str, str, int] | None = None
            for span, part in zip(source.spans, parts, strict=True):
                if part is None or (part["scope_kind"], part["scope_id"]) != (
                    ticket.scope_kind, ticket.scope_id,
                ) or part["state"] != _ACTIVE_EVIDENCE or part["role"] != _USER_MESSAGE or not (
                    part["byte_start"] <= span.byte_start < span.byte_end <= part["byte_end"]
                ):
                    raise QuoteMemError("binding_mismatch", "Hidden byte range lost its source")
                message = (str(part["session_id"]), str(part["request_id"]), int(part["ordinal"]))
                if origin is not None and message != origin:
                    raise QuoteMemError("binding_mismatch", "Hidden source crosses messages")
                origin = message
            if origin is None:
                continue
            request_id = writer.bind_content("forget-hidden-source", [
                ticket.scope_id, [span.model_dump(mode="json") for span in source.spans],
            ])
            session = writer.bind_content("forget-hidden-session", [ticket.scope_id, origin[0]])
            record = ForgetRequestHiddenV2(
                request_id=request_id, scope_id=ticket.scope_id,
                session_id=session,
                spans=list(source.spans), covered=[], decision_id=source.decision_id,
                state=HIDDEN_STATE, created_ms=now, expires_ms=now + HIDDEN_TTL_MS,
            )
            if record.key not in rows and writer.get_control(record.key) is None:
                rows[record.key] = RowWrite("control", writer.materialize_control(
                    record.key, record.model_dump(mode="json"), 0, now, ticket.run_id,
                ))
        if rows:
            _, plan = writer.plan_rows(tuple(rows.values()), ticket)
            writer.write_plan(plan)


def cover_revisions(
    writer: Writer, ticket: WriteTicket, rows: Sequence[RowWrite], *, now: int,
) -> list[RowWrite]:
    """Prepare visibility Control post-images for the revision transaction."""
    from quotemem.store.writer import RowWrite

    revisions = [
        item.row for item in rows if isinstance(item.row, RevisionRowV2)
        and item.row.version == 1
        and not any(name.entity_id == USER for name in item.row.snapshot.naming or ())
    ]
    if not revisions or ticket.scope_id is None:
        return []
    covered: list[RowWrite] = []
    for control, record in _controls(writer, ticket.scope_id):
        if not record.active_at(now):
            continue
        known = {ref.revision_id for ref in record.covered}
        added = [
            CoveredRevisionV2(memory_id=revision.memory_id, revision_id=revision.object_id)
            for revision in revisions if revision.object_id not in known and any(
                quote.evidence_id == span.evidence_id
                and quote.byte_start < span.byte_end and span.byte_start < quote.byte_end
                for quote in revision.snapshot.quote_spans for span in record.spans
            )
        ]
        if added:
            value = record.model_copy(update={"covered": [*record.covered, *added]})
            covered.append(RowWrite("control", writer.materialize_control(
                control.key, value.model_dump(mode="json"), control.version + 1, now, ticket.run_id,
            )))
    return covered


def dispose(
    writer: Writer, scope_id: str, session_id: str, *,
    request_id: str | None, forget: bool | None, now: int,
) -> int:
    """Record a disposition from the authorized session or forget owner.

    A request-specific no releases its hold. Session end releases every active
    hold of that session. The forget owner supplies yes only after authorized
    apply completes; a yes requires an explicit request id.
    """
    from quotemem.store.writer import RowWrite

    if (request_id is None) != (forget is None):
        raise QuoteMemError("invalid_request", "Hidden disposition lost its request or session end")
    with writer.write_scope():
        session = writer.bind_content("forget-hidden-session", [scope_id, session_id])
        rows: list[RowWrite] = []
        for control, record in _controls(writer, scope_id):
            if not record.active_at(now) or record.session_id != session or (
                request_id is not None and record.request_id != request_id
            ):
                continue
            value = record.model_copy(update={"state": "forgotten" if forget else "released"})
            rows.append(RowWrite("control", writer.materialize_control(
                control.key, value.model_dump(mode="json"), control.version + 1, now,
            )))
        if rows:
            _, plan = writer.plan_rows(rows, None)
            writer.write_plan(plan)
        return len(rows)
