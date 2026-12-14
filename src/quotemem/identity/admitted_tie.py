"""Project a structure tie from a resolved, admitted naming occurrence."""

from __future__ import annotations

from quotemem.core.entities import NAME, USER, NamingAnnotationV1
from quotemem.core.extraction_structure import locate
from quotemem.core.forget_match import chain_ties, quoted_user_naming_description, tied_name
from quotemem.core.forget_reword import title_before
from quotemem.core.written_names import written_name
from quotemem.structure.records import TIE_KINDS, StructureTieV1


def project_admitted_tie(
    quote: str | None,
    name_range: tuple[int, int],
    bearer: str | None,
    annotation: NamingAnnotationV1,
    *,
    user_authored: bool = False,
) -> StructureTieV1 | None:
    """Project the closed tie code proved by the same quote as the accepted name.

    Args:
        quote: The entire readable admitted quote, or None when unreadable.
        name_range: Half-open UTF-8 byte offsets relative to the start of the quote.
        bearer: The resolved entity ID for this occurrence, or None if its ownership is
            uncertain, including a contested homonym.
        annotation: The accepted, entity-bound naming annotation.
        user_authored: Whether source attribution confirms the authenticated user authored
            the quote. Required to interpret a leading first-person possessive.

    Returns:
        The tie for a complete, unqualified naming clause with one exact written name
        word and a direct structural tie term, or None if the proof is incomplete.
    """
    if (quote is None or bearer is None or bearer == USER
            or bearer != annotation.entity_id or annotation.name_kind != NAME):
        return None
    name = annotation.name
    # Apply the title matcher at the boundary just after the proposed name.
    title_prefix = f"{name.capitalize()} "
    if written_name(name) != name or title_before(title_prefix, len(title_prefix)) is not None:
        return None
    spans = locate(name, quote).spans
    if len(spans) != 1:
        return None
    start, end = spans[0]
    if name_range != (len(quote[:start].encode()), len(quote[:end].encode())):
        return None

    before, after = quote[:start].lstrip(), quote[end:].rstrip()
    context = before + after
    # English clause syntax around the name is ASCII and carries no gloss.
    if not context.isascii() or "(" in context:
        return None
    description = None
    if user_authored and after == ".":
        description = quoted_user_naming_description(before)
    if description is None:
        named = tied_name(quote)
        if named is None or named[1] != name:
            return None
        description = named[0]
    for tie in TIE_KINDS:
        # The head alone can hide a qualifier or a different role with the same tie.
        if description == tie and chain_ties(description) == frozenset((tie,)):
            return StructureTieV1(entity_id=bearer, tie=tie)
    return None
