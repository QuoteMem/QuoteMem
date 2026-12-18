"""Offer readable rows for judgment without changing anything a user can read."""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Set

from quotemem.core.recall_agent import (
    ForgetShadow,
    ForgetShadowTerms,
    forget_shadowed,
    shadow_terms,
)
from quotemem.core.recall_corpora import sparse_terms
from quotemem.forget.units import CandidateRow


def shadow_candidates(
    rows: Sequence[CandidateRow], statements: Sequence[str], gone: Set[str],
    reworded: Mapping[str, str],
) -> dict[str, str]:
    """Return a reason to vote for each additional memory touched by the request.

    The request and the *original* statements of every planned loss supply terms.
    A surviving head may match in the statement or only in a quote. Even many
    owners of a name cannot exempt one another from review. No match is consent.
    """
    terms = ForgetShadowTerms()
    for statement in statements:
        terms |= shadow_terms(statement)
    remaining: list[CandidateRow] = []
    for row in rows:
        if not row.readable:
            continue
        if row.memory_id in gone or row.memory_id in reworded:
            terms |= shadow_terms(row.statement, row.keywords)
            for _, earlier in row.earlier:
                terms |= shadow_terms(earlier)
        else:
            remaining.append(row)
    shadow = ForgetShadow.of(terms)
    if not shadow:
        return {}
    names = shadow.names_only()
    matches: dict[str, str] = {}
    for row in remaining:
        # Two keywords in unrelated versions do not make one version a match.
        texts = (row.statement, *row.keywords, *row.quote_texts)
        head = frozenset(term for text in texts for term in sparse_terms(text))
        versions = (head, *(frozenset(sparse_terms(text)) for _, text in row.earlier))
        for words in versions:
            if forget_shadowed(words, None, True, shadow):
                matches[row.memory_id] = "shared_name" if forget_shadowed(
                    words, None, True, names) else "shared_topic"
                break
    return matches
