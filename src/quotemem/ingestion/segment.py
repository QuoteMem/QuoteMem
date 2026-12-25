"""Receipt ordering and source coordinates for the owner and source readers."""

from __future__ import annotations

import re
from typing import Literal

from quotemem.core.technical_types import (
    MessageRangeKey,
    MessageRangeKeyV1,
    MessageRangeKeyV2,
)
from quotemem.core.work import FinalizeSourceHeaderV1
from quotemem.ingestion.request_order import RequestCoordinate, request_partitions
from quotemem.store.domain import EvidenceRowV1

_CHUNK = re.compile(r"(?:^|:)chunk-([0-9]+)$")


def natural_key(value: str) -> tuple[tuple[int, int | str], ...]:
    """Order ASCII digit runs numerically, with an exact-string final tie-break."""
    return tuple(
        (0, int(part)) if part.isascii() and part.isdecimal() else (1, part)
        for part in re.split(r"([0-9]+)", value)
    ) + ((2, value),)


def message_chunk_index(request_id: str) -> int | None:
    """Read only the exact trailing ASCII ``chunk-N`` checkpoint coordinate.

    This shared parser needs no Evidence body or eligibility decision. Missing
    suffixes retain the existing frozen timestamp/request-ID fallback ordering.
    """
    parsed = _CHUNK.search(request_id)
    return int(parsed[1]) if parsed else None


def _time_key(value: int | None) -> tuple[bool, int]:
    return value is None, value if value is not None else 0


def message_order(key: MessageRangeKey) -> tuple[object, ...]:
    """Order the exact frozen variant without interpreting receipt order as time."""
    chunk: tuple[object, ...] = (
        (0, key.chunk_index, key.request_id)
        if key.chunk_index is not None
        else (1, _time_key(key.chunk_event_time), key.request_id)
    )
    if isinstance(key, MessageRangeKeyV2):
        chunk = (
            (key.receipt_partition_seq, 0, key.received_commit_seq, key.request_id)
            if key.chunk_index is None and not key.source_time_present
            else (key.receipt_partition_seq, 1, chunk)
        )
    return (
        _time_key(key.session_event_time),
        natural_key(key.session_id),
        chunk,
        key.ordinal,
        key.part_no,
        key.evidence_id,
    )


def message_key(
    row: EvidenceRowV1 | FinalizeSourceHeaderV1, *, session_event_time: int | None,
    chunk_event_time: int | None, coordinate_version: Literal[1, 2],
    received_commit_seq: int, source_time_present: bool,
    receipt_partition_seq: int = 0,
) -> MessageRangeKey:
    """Derive a coordinate from a validated source and its complete request anchors."""
    values = dict(
        session_event_time=session_event_time, session_id=row.session_id,
        request_id=row.request_id, chunk_index=message_chunk_index(row.request_id),
        chunk_event_time=chunk_event_time, ordinal=row.ordinal, part_no=row.part_no,
        evidence_id=row.object_id,
    )
    if coordinate_version == 2:
        return MessageRangeKeyV2.model_validate({
            **values, "key_kind": "message_v2", "received_commit_seq": received_commit_seq,
            "source_time_present": source_time_present,
            "receipt_partition_seq": receipt_partition_seq,
        })
    return MessageRangeKeyV1.model_validate({**values, "key_kind": "message"})


def checkpoint_partitions(
    sessions: dict[str, int | None],
    chunks: dict[tuple[str, str], tuple[int, int, str, int | None]],
    receipts: dict[tuple[str, str], tuple[int, bool]],
) -> dict[tuple[str, str], int]:
    """Use the same complete-request block order for every checkpoint consumer."""
    result: dict[tuple[str, str], int] = {}
    for session_id, event_time in sessions.items():
        coordinates: list[RequestCoordinate] = []
        for (session, request_id), anchor in chunks.items():
            if session != session_id:
                continue
            chunk_index = message_chunk_index(request_id)
            key = MessageRangeKeyV1(
                key_kind="message", session_event_time=event_time, session_id=session,
                request_id=request_id, chunk_index=chunk_index, chunk_event_time=anchor[3],
                ordinal=anchor[0], part_no=anchor[1], evidence_id=anchor[2],
            )
            receipt, timed = receipts[session, request_id]
            coordinates.append(RequestCoordinate(
                (session, request_id), message_order(key), receipt,
                chunk_index is not None or timed,
            ))
        result.update(request_partitions(coordinates))
    return result
