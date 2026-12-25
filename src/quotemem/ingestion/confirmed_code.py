"""Bind a single new code to the specific deletion that authorized its Add."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from quotemem.core.add_read_view import EvidenceRecord, TombstoneRecord
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_reword import code_forms, code_ranges
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import token_seq

_BINDING_PURPOSE: Final = "forget-replacement-v1:"
type Bind = Callable[[str, object], str]


def capture_key(
    bind: Bind, scope: str, session: str, plan: str, turn: str, quotes: tuple[str, ...],
) -> str:
    """Allow the same authenticated capture to recognize the projected assertion."""
    return plan + "." + bind(_BINDING_PURPOSE, [scope, session, plan, turn, list(quotes)])


def correction_id(
    bind: Bind, scope: str, session: str, plan: str, sequence: int | None,
    old: str, quotes: tuple[str, ...],
) -> str:
    """Issue a stable Add identity. Only the Writer can bind an exact projection."""
    tag = bind(_BINDING_PURPOSE, [scope, session, plan, sequence, old, list(quotes)])
    identity = _BINDING_PURPOSE + plan + "." + tag
    # The capture can validate the entire identity without seeing the
    # earlier value or looking up the deleted statement.
    return identity + "." + bind(_BINDING_PURPOSE, [identity])


def is_correction(request_id: str) -> bool:
    """Whether an Add stores the new value of a correction its user confirmed."""
    return request_id.startswith(_BINDING_PURPOSE)


def _value(text: str) -> str | None:
    ranges = code_ranges(text)
    if len(ranges) != 1:
        return None
    start, end = ranges[0]
    return text[start:end]


def same_capture(
    bind: Bind, prior: EvidenceRecord, current: EvidenceRecord, span: QuoteSpanV1,
    statement: str,
) -> bool:
    """Only one later copy of the very same tagged user quote can share its head."""
    if (not prior.request_id.startswith(_BINDING_PURPOSE) or not current.forget_turn_binding
            or prior.role != MESSAGE_ROLE_USER or current.role != MESSAGE_ROLE_USER
            or prior.scope_id != current.scope_id or prior.scope_kind != current.scope_kind
            or prior.session_id != current.session_id or prior.withheld_spans
            or span.evidence_id != current.object_id
            or not current.byte_start <= span.byte_start < span.byte_end <= current.byte_end):
        return False
    identity, _, seal = prior.request_id.rpartition(".")
    if seal != bind(_BINDING_PURPOSE, [identity]):
        return False
    key, _, _ = identity.removeprefix(_BINDING_PURPOSE).rpartition(".")
    plan, _, _ = key.partition(".")
    if key != capture_key(bind, prior.scope_id, prior.session_id, plan,
                          current.forget_turn_binding, (prior.text,)):
        return False
    raw = current.text.encode()
    cited = raw[span.byte_start - current.byte_start:span.byte_end - current.byte_start]
    try:
        value = _value(statement)
        return bool(value and cited in prior.text.encode()
                    and _value(prior.text) == value == _value(cited.decode()))
    except UnicodeDecodeError:
        return False


def confirmed_change(
    bind: Bind, stone: TombstoneRecord, statement: str, part: EvidenceRecord, span: QuoteSpanV1,
) -> bool:
    """A different number in the same assertion is not a restatement of the old one.

    The bound user quote must itself carry the new value. A prior tombstone,
    a second source, lost support or a different statement gets no exception.
    """
    identity, _, _ = part.request_id.rpartition(".")
    plan, sep, _ = identity.removeprefix(_BINDING_PURPOSE).rpartition(".")
    if (not sep or not plan or part.role != MESSAGE_ROLE_USER or part.withheld_spans
            or part.scope_id != stone.scope_id or part.scope_kind != stone.scope_kind
            or part.object_id != span.evidence_id or part.ordinal != 0
            or not part.byte_start <= span.byte_start < span.byte_end <= part.byte_end):
        return False
    old = _value(stone.statement)
    new = _value(statement)
    if (not old or not new or code_forms(old, statement, ending=True)
            or code_forms(old, part.text, ending=True)
            or token_seq(stone.statement.replace(old, "")) != token_seq(statement.replace(new, ""))
            or part.request_id != correction_id(
                bind, stone.scope_id, part.session_id, plan, stone.tombstone_seq,
                old, (part.text,))):
        return False
    cited = part.text.encode()[span.byte_start - part.byte_start:span.byte_end - part.byte_start]
    try:
        return _value(cited.decode()) == new == _value(part.text)
    except UnicodeDecodeError:
        return False
