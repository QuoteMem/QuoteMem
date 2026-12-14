"""Project exact place readings before deciding whether the spellings refer to one place."""

from __future__ import annotations

from dataclasses import dataclass

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.extraction_structure import locate
from quotemem.core.forget_reword import reworded_statement
from quotemem.forget.past import PastSupport, PastValue, project_past_support


@dataclass(frozen=True, slots=True)
class PlaceAliasProposal:
    """The original clauses whose roles still need to be confirmed."""

    support: PastSupport
    old_clause: str
    current_clause: str
    wording: str


def project_place_alias(
    text: str, quote: QuoteSpanV1, old_quote: QuoteSpanV1, *,
    old: str, alternate: str, current: str, statement: str,
) -> PlaceAliasProposal | None:
    """Propose a cut only when both old spellings occur inside the old support clause."""
    placed = project_past_support(
        text, quote, predecessor=PastValue("place", old), successor=PastValue("place", current))
    if placed is None or not (
            old_quote.evidence_id == quote.evidence_id
            and placed.predecessor.byte_start <= old_quote.byte_start
            and old_quote.byte_end <= placed.predecessor.byte_end):
        return None
    found = locate(alternate, text).spans
    if len(found) != 1:
        return None
    (start, end), = found
    if not (
        old_quote.byte_end <= quote.byte_start + len(text[:start].encode("utf-8"))
        < quote.byte_start + len(text[:end].encode("utf-8")) <= placed.predecessor.byte_end
    ):
        return None
    wording = reworded_statement(statement, names={}, values=[alternate])
    if wording is None or wording[1] is not None:
        return None
    encoded = text.encode("utf-8")
    old_clause = encoded[placed.predecessor.byte_start - quote.byte_start:
                         placed.predecessor.byte_end - quote.byte_start].decode("utf-8")
    current_clause = encoded[placed.successor.byte_start - quote.byte_start:
                             placed.successor.byte_end - quote.byte_start].decode("utf-8")
    return PlaceAliasProposal(placed, old_clause, current_clause, wording[0])
