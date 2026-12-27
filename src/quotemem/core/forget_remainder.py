"""The readable rest of an Evidence part a complete forget withheld part of (``agent`` mode).

A forget withholds byte ranges of a part ("from Chengdu" of "Correction: last month I moved
from Chengdu to Xiamen, and I live in Xiamen now."). The part's stored vector and terms encode
every byte, so the readability check ``p_evr`` keeps it from being ranked or rendered again, and the
rest of the sentence, the current city, could no longer be found. A complete forget embeds the
part's readable bytes once, before its fence holds the scope, and keeps the vector on the part's
withheld ranges (``ForgetRemainderV1``, ``ForgetOwner._prefill``); until then the part stays
unfound. The interactive Search of an ``agent`` workspace ranks the part by that vector and by the
terms of its readable bytes only, and delivers those bytes alone (``masked``). Nothing here reads a
withheld byte: the readable text replaces each withheld byte by a space.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from quotemem.core.entities import ForgetRemainderV1
from quotemem.core.readability import Readability
from quotemem.core.recall_snapshot import MemoryRowV2, RecallSnapshot, SourceRowV2
from quotemem.core.snapshot_memo import decoded_snapshot

FORGET_REASONS: Final = frozenset({"forgotten", "restated_forgotten", "forgotten_value"})
"""Why a forget withholds a range: a part withheld for any other reason keeps no remainder."""


def readable_text(text: str, byte_start: int, ranges: Iterable[tuple[int, int]]) -> str:
    """A part's text with every byte of the withheld ``ranges`` (message coordinates, on
    character boundaries) replaced by a space, so it keeps the part's byte offsets."""
    raw = bytearray(text.encode("utf-8"))
    for start, end in ranges:
        raw[start - byte_start:end - byte_start] = b" " * (end - start)
    return raw.decode("utf-8")


def says(text: str) -> bool:
    """Whether what a forget leaves of a text still says something: its punctuation says
    nothing, so nothing reads it or asks a model about it."""
    return any(map(str.isalnum, text))


def remainder_text(text: str, byte_start: int, ranges: Iterable[tuple[int, int]]) -> str:
    """What a part's remainder is embedded and found by: its readable text, its runs of
    blanks made one ("Correction: last month I moved to Xiamen, and I live in Xiamen now.")."""
    return " ".join(readable_text(text, byte_start, ranges).split())


def stored_remainder(row: Mapping[str, Any]) -> Sequence[float] | None:
    """``current_remainder`` of a stored Evidence row (its mapping): the remainder's vector
    while it holds; None otherwise, and for a part no forget withheld."""
    spans: list[Mapping[str, Any]] = row["withheld_spans"]
    if row["state"] != "active" or not spans or any(
            span["reason"] not in FORGET_REASONS for span in spans):
        return None
    ranges = [[span["byte_start"], span["byte_end"]] for span in spans]
    for span in spans:
        found = span.get("remainder")
        if found is not None and [list(pair) for pair in found["ranges"]] == ranges and (
                found["embedding_space"] == row["embedding_space"]
                and len(found["embedding"]) == len(row["embedding"])):
            return found["embedding"]
    return None


def current_remainder(row: SourceRowV2) -> ForgetRemainderV1 | None:
    """A part's remainder while it holds: the part is active, every withheld range is a
    forget's (``FORGET_REASONS``), and one range carries a remainder embedded under exactly
    the part's current withheld ranges, in the part's own space and dimension; else None."""
    spans = row.withheld_spans
    if row.state != "active" or not spans or any(
            span.reason not in FORGET_REASONS for span in spans):
        return None
    ranges = [(span.byte_start, span.byte_end) for span in spans]
    for span in spans:
        found = span.remainder
        if found is not None and [tuple(pair) for pair in found.ranges] == ranges and (
                found.embedding_space == row.embedding_space
                and len(found.embedding) == len(row.embedding)):
            return found
    return None


def masked(row: SourceRowV2) -> SourceRowV2:
    """A part as the interactive Search ranks and shows its remainder: its text with every
    withheld byte a space (``readable_text``) and, while its remainder holds
    (``current_remainder``), that remainder's vector in place of the stored one, which
    encodes every byte; every other field, its withheld ranges included, as stored."""
    remainder = current_remainder(row)
    text = readable_text(row.text, row.byte_start, ((span.byte_start, span.byte_end)
                                                    for span in row.withheld_spans))
    if remainder is None:
        return replace(row, text=text)
    return replace(row, text=text, embedding=tuple(remainder.embedding))


def pending_first_version(row: MemoryRowV2, reviewing: frozenset[str]) -> bool:
    """Only the first version learned in a reread waits for its saved request."""
    return row.version == 1 and row.object_id in reviewing


def after_reteach(
    root: RecallSnapshot, scope_id: str, now: int, *,
    reviewing: frozenset[str],
) -> tuple[RecallSnapshot, frozenset[str]]:
    """Project replies the user has since taught again, without altering stored withholdings.

    Only a current reviewed memory with a readable group of later user quotes can lift a
    sentence. Admission blanks stay in force even after the review is lifted.
    A separate forget, a merged range or a withdrawn teaching keeps the part closed.
    The same pending first versions are excluded at ranking and delivery.
    """
    from quotemem.core.run_inputs import (
        MESSAGE_ROLE_ASSISTANT,
        MESSAGE_ROLE_TOOL,
        MESSAGE_ROLE_USER,
    )

    replies = [row for row in root.reviewed_replies(scope_id)
               if row.role in {MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL}]
    if not replies:
        return root, frozenset()
    read = Readability(replies[0].scope_kind, scope_id, now, root.get_source)
    taught: dict[str, int] = {}
    for memory in root.memory_rows(scope_id):
        if pending_first_version(memory, reviewing):
            continue
        head = decoded_snapshot(memory.snapshot_json)
        if not head.told_again or not read.p_mem(memory.lifecycle_state, head):
            continue
        for group in head.support_groups:
            spans = [head.quote_spans[index] for index in group]
            dates = [row.ingested_commit_seq for span in spans if read.p_span(span)
                     and (row := root.get_source(span.evidence_id)) is not None
                     and row.role == MESSAGE_ROLE_USER]
            if dates and len(dates) == len(spans):
                for stone in head.told_again:
                    taught[stone] = max(taught.get(stone, 0), min(dates))
    released: list[SourceRowV2] = []
    for row in replies:
        if not all(taught.get(stone, 0) > row.ingested_commit_seq
                   for span in row.withheld_spans for stone in span.echoes):
            continue
        # Recreate only the read view the masked Add had at admission.
        # Its stored vector was embedded over exactly these remaining ranges.
        blanks = [span.model_copy(update={"echoes": [], "remainder": None})
                  for span in row.withheld_spans if span.reason == "forgotten_value"]
        if blanks:
            remainder = ForgetRemainderV1(
                ranges=[[span.byte_start, span.byte_end] for span in blanks],
                embedding=list(row.embedding), embedding_space=row.embedding_space)
            blanks[-1] = blanks[-1].model_copy(update={"remainder": remainder})
        released.append(replace(row, withheld_spans=tuple(blanks)))
    if not released:
        return root, frozenset()
    return (root.apply(generation=root.generation + 1, source_changes=released),
            frozenset(row.object_id for row in released))
