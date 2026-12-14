"""Locate name occurrences from the evidence that admitted a revision's anchors."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Sequence

from quotemem.core.entities import MemorySnapshotV2, NamingAnnotationV1, QuoteSpanV1
from quotemem.core.extraction_structure import locate
from quotemem.core.statement import name_norm
from quotemem.identity.admitted_tie import project_admitted_tie
from quotemem.structure.read import binding_of
from quotemem.structure.records import (
    ADMISSION_SOURCE,
    MAX_ITEM_SPANS,
    MemoryStructureV1,
    StructureMentionV1,
    StructureTieV1,
    TieKind,
)

type _Range = tuple[int, int]
type _Claim = tuple[int, int, str]


def _contested(span: _Range, bearer: str, claims: Collection[_Claim]) -> bool:
    start, end = span
    return any(owner != bearer and start < right and left < end for left, right, owner in claims)


def resolve_ownership(
    snapshot: MemorySnapshotV2,
    *,
    names: Sequence[tuple[str, str, Sequence[QuoteSpanV1]]],
    quote: Callable[[QuoteSpanV1], str | None],
    authenticated_quotes: Sequence[QuoteSpanV1] = (),
    carried_ties: Sequence[tuple[str, TieKind, QuoteSpanV1]] = (),
) -> MemoryStructureV1 | None:
    """Locate occurrences with a unique source range and an admitted bearer.

    Args:
        snapshot: The memory revision whose statement, anchors and quotes bind the record.
        names: Bearer ID, exact spelling and accepted source spans for each independent proof.
            The caller supplies explicit naming or proved held/as-written evidence.
        quote: Read the original text of a proof span or snapshot quote, or return None
            when unavailable.
        authenticated_quotes: Current evidence authored by the authenticated user.
        carried_ties: Previously admitted ties whose full source stayed readable.

    Returns:
        A structure with confirmed occurrences, or None when no source occurrence can be proved.
        Statement spans also require a single occurrence and a unique bearer in the revision.
    """
    if snapshot.erased:
        return None

    cached: dict[tuple[str, str, int, int], tuple[_Range, ...] | None] = {}

    def ranges(spelling: str, span: QuoteSpanV1) -> tuple[_Range, ...] | None:
        key = spelling, span.evidence_id, span.byte_start, span.byte_end
        if key in cached:
            return cached[key]
        text = quote(span)
        if text is None or len(text.encode("utf-8")) != span.byte_end - span.byte_start:
            cached[key] = None
            return None
        width = len(spelling.encode("utf-8"))
        offset, previous = span.byte_start, 0
        found: list[_Range] = []
        for start, _ in locate(spelling, text).spans:
            offset += len(text[previous:start].encode("utf-8"))
            found.append((offset, offset + width))
            previous = start
        cached[key] = tuple(found)
        return cached[key]

    source_claims: dict[str, set[_Claim]] = defaultdict(set)
    statement_claims: set[_Claim] = set()
    bearers: dict[str, set[str]] = defaultdict(set)
    proofs: list[tuple[str, str, str, int, int]] = []
    for bearer, spelling, scopes in names:
        if bearer not in snapshot.anchors or not spelling.strip():
            continue
        bearers[name_norm(spelling)].add(bearer)
        statement_claims.update((start, end, bearer)
                                for start, end in locate(spelling, snapshot.statement).spans)
        occurrences: set[tuple[str, int, int]] = set()
        readable = True
        for scope in scopes:
            found = ranges(spelling, scope)
            if found is None:
                readable = False
                continue
            for start, end in found:
                source_claims[scope.evidence_id].add((start, end, bearer))
                occurrences.add((scope.evidence_id, start, end))
        if readable and len(occurrences) == 1:
            evidence, start, end = next(iter(occurrences))
            proofs.append((bearer, spelling, evidence, start, end))

    hits: dict[str, set[tuple[int, int, int]]] = defaultdict(set)
    statements: dict[str, set[_Range]] = defaultdict(set)
    dropped = len(names)
    for bearer, spelling, evidence, start, end in proofs:
        if _contested((start, end), bearer, source_claims[evidence]):
            continue
        for index, span in enumerate(snapshot.quote_spans):
            if span.evidence_id != evidence or not span.byte_start <= start < end <= span.byte_end:
                continue
            # A proof can be narrower than a quote. Check the word bounds in the quote too.
            if (start, end) in (ranges(spelling, span) or ()):
                hits[bearer].add((index, start, end))
                break
        else:
            continue

        dropped -= 1
        if bearers[name_norm(spelling)] == {bearer}:
            spans = locate(spelling, snapshot.statement).spans
            if len(spans) == 1 and not _contested(spans[0], bearer, statement_claims):
                statements[bearer].add(spans[0])

    if not hits:
        return None
    names_of: dict[str, list[NamingAnnotationV1]] = defaultdict(list)
    for annotation in snapshot.naming:
        names_of[annotation.entity_id].append(annotation)
    supported_by: dict[str, dict[TieKind, set[tuple[int, int, int]]]] = defaultdict(
        lambda: defaultdict(set))
    quote_indices = {span: index for index, span in enumerate(snapshot.quote_spans)}
    for bearer, code, span in carried_ties:
        if bearer in snapshot.anchors and span in quote_indices:
            supported_by[bearer][code].add((quote_indices[span], span.byte_start, span.byte_end))
    for bearer, quote_hits in sorted(hits.items()):
        for index, start, end in sorted(quote_hits):
            span = snapshot.quote_spans[index]
            if span not in authenticated_quotes:
                continue
            whole = quote(span)
            for annotation in names_of.get(bearer, ()):
                tie = project_admitted_tie(
                    whole, (start - span.byte_start, end - span.byte_start), bearer, annotation,
                    user_authored=True)
                if tie is not None:
                    supported_by[bearer][tie.tie].add((index, span.byte_start, span.byte_end))
    ties: list[StructureTieV1] = []
    for bearer, supported in sorted(supported_by.items()):
        if len(supported) == 1:
            (code, refs), = supported.items()
            quotes = [list(hit) for hit in sorted(refs)[:MAX_ITEM_SPANS]]
            ties.append(StructureTieV1(entity_id=bearer, tie=code, quotes=quotes))
    mentions: list[StructureMentionV1] = []
    for bearer in sorted(hits):
        quote_hits = sorted(hits[bearer])
        statement_spans = sorted(statements[bearer])
        dropped += max(0, len(quote_hits) - MAX_ITEM_SPANS)
        dropped += max(0, len(statement_spans) - MAX_ITEM_SPANS)
        mentions.append(StructureMentionV1(
            entity_id=bearer,
            statement=[list(span) for span in statement_spans[:MAX_ITEM_SPANS]],
            quotes=[list(hit) for hit in quote_hits[:MAX_ITEM_SPANS]],
            agreement="confirmed",
            basis="admitted",
        ))
    return MemoryStructureV1(
        schema_version=1, source=ADMISSION_SOURCE, binding=binding_of(snapshot),
        mentions=mentions, ties=ties, values=[], dropped=dropped,
    )
