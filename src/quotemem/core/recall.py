"""Pure recall v4 ranking, independent nomination and exact quote folding.

Scores use Decimal fusion and the shared float64 cosine. The bench profile
normalizes Memory and Evidence scores per channel, then applies a shared pool,
threshold and MMR before top_k. Selected memory quote lines alone can fold
Evidence; product current reads remain memory-only.

`recall_interactive` ranks the interactive (agent plugin) profile with the same routes
and fusion plus the rules of `quotemem.core.recall_agent`; `recall_pure` is unchanged by it.
`warm_recall` builds before a Search what its ranking reads from a scope that no query
changes.
"""

from __future__ import annotations

import bisect
import re
import threading
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from functools import partial
from typing import Final, cast

from quotemem.core import privacy_epoch
from quotemem.core.calibration import Curve, calibration
from quotemem.core.category_terms import category_terms
from quotemem.core.delivery import (
    MemoryMode,
    QuoteKey,
    QuoteSource,
    format_date,
    rendered_quotes,
    said_time,
)
from quotemem.core.entities import GIVEN_KINDS, USER, MemorySnapshotV2, Origin
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import named_ties, without_ties
from quotemem.core.forget_remainder import readable_text
from quotemem.core.own_name import own_quote, own_statement
from quotemem.core.pool_rerank import (
    RERANK_CANDIDATES,
    RERANK_MIN_PARTS,
    Rerank,
    RerankCandidate,
)
from quotemem.core.privacy import leads
from quotemem.core.query import (
    MAX_CARRIED_PARTS,
    FrozenScopeGrantSetV1,
    ReturnedEvidenceV1,
    ReturnedItemV1,
    ReturnedMemoryV1,
)
from quotemem.core.query_routes import CONTENT_ROUTES, EVIDENCE_ROUTES, MEMORY_ROUTES
from quotemem.core.readability import Readability
from quotemem.core.recall_agent import (
    CORRECTION_COSINE,
    PAST_FACTOR,
    QUOTE_COVER,
    QUOTE_SHARE,
    RELEVANCE_FLOOR,
    AgentContext,
    AgentHit,
    ForgetShadow,
    Standing,
    StandingReader,
    Status,
    adds_value,
    asked_terms,
    asks_back,
    asks_name,
    asks_own,
    collapse,
    coverage,
    delivery_floor,
    draw_quoting,
    ended,
    fact_free,
    forget_shadowed,
    freshness,
    kind_factor,
    name_question_rest,
    non_increasing,
    question_parts,
    quoted_share,
    recency_order,
    relevance,
    separate_hits,
    single_details,
    states_change,
    unstated_parts,
    word_forms,
    word_stem,
)
from quotemem.core.recall_corpora import (
    EvidenceDocument,
    MemoryDocument,
    SnapshotRecallCache,
    SparseDocument,
    SparseStatistics,
    keyword_forms,
    sparse_terms,
    warming_scope,
)
from quotemem.core.recall_policy import NormalizedRecallPolicyV4, RecallPolicySnapshotV4, Route
from quotemem.core.recall_preparation import (
    FIRST_PERSON,
    PreparedRecall,
    RankingQuery,
    listed_memories,
    prepare_recall,
)
from quotemem.core.recall_snapshot import MemoryRowV2, RecallSnapshot, SourceRowV2
from quotemem.core.recall_spread import (
    aggregate_query,
    one_per_event,
    order_query,
    said_by_user_first,
    spread_sessions,
)
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL, MESSAGE_ROLE_USER
from quotemem.core.semantic import TrustTier
from quotemem.core.session_rollup import (
    MAX_ROLLUPS_FIRST,
    ROLLUP_MIN_PARTS,
    by_session_start,
    newest_per_session,
)
from quotemem.core.statement import label_speaker_key, name_norm, token_contained, token_seq
from quotemem.core.time_order import RECALL_POLICY_VERSION, TimeOrderV1, read_time_order
from quotemem.core.time_zone import window_instant, window_label
from quotemem.core.vector_score import UnitRows, UnitVector, cosine, unit_array, unit_vector

EXPLICIT_DATE_WEIGHT = Decimal("0.6")
"""RRF weight of the explicit-date vote: a query that writes a calendar day
or month ranks the documents that date names by one more vote, so a question
about "9 November, 2022" reaches what was said or happened that day."""
TYPICALITY_WEIGHT = Decimal("1.0")
"""Share of a document's `centroid_typicality` that the dense routes subtract.

A dense cosine overrates what is typical of the whole store when the query names a
participant: greetings, thanks and statements that say little beyond the speaker's
name lie near every query that names that speaker. Subtracting it once moved more
supporting turns into the top hits than the weights 0.5, 1.5 and 2.0 did. It is gated
on queries that name a participant (`prepare_recall`): ungated, it hurt queries that
name none, such as contradiction-resolution and summary questions."""
OTHERS_FACTOR = Decimal("0.5")
"""Factor on the score of another person's content in a choice read about the user.

`prepare_recall` marks that content (`PreparedRecall.others_memories` and
``others_evidence``) only for a read that carries answer choices. It stays
retrievable, below the user's own facts. `_channel` applies the factor to the
fused score before the quality cut, and `_context_candidates` to a marked
neighbor that an unmarked direct match nominates, so every marked candidate
carries it once. A factor of 0.5 places most marked memories below the 100th
hit, which helped choice questions about the user's own preferences and
sensitive information more than 0.75 did. A read without choices ranks exactly
as before."""
OPTION_RESERVED_SLOTS = 2
"""Hits a plain read with answer choices reserves for each choice's own best matches.

The query vector and the lexical route read the question and all choices at once, so a
choice about a detail the question does not name (another speaker's action, a separate
event) can rank below the 100th hit. For each choice, its label removed, the read scores
every eligible memory and Evidence part by BM25 of the choice's own terms (each channel
normalized by its best score) and makes sure the top matches are delivered: one already
selected covers its slot, and the rest replace the lowest-ranked selections. Only a
multi-select read (`MULTI_ANSWER`) reserves. Two slots worked better than one or three
in internal replays. A read without choices or with a single answer ranks exactly as
before."""
_CHOICE_LABEL = re.compile(r"\A\s*\(?[A-Fa-f][).:]\s+")
MULTI_ANSWER = re.compile(
    r"\b(?:all (?:the )?correct (?:options|answers|choices)"
    r"|all (?:options|answers|choices) that apply|all that apply|select all|choose all"
    r"|every correct (?:option|answer|choice))\b",
    re.IGNORECASE,
)
"""A read whose question asks for every correct choice (multi-select): only it reserves
slots (`OPTION_RESERVED_SLOTS`), since each choice is judged on its own there. On single-
answer reads the reservation displaced the user's own memories."""
NEAR_SAME_JACCARD = 0.7
"""Alphabetic-token Jaccard from which two delivered memories of one anchor and kind
state nearly the same thing, so a plain read shows the newer one first.
"""
ECHO_MIN_CHARS = 200
"""Shortest whitespace-normalized source part that Search treats as already said by a
query containing it verbatim. Conversational questions are far shorter (at
most a few hundred characters in public conversational benchmarks), so only a query
that itself carries a document can contain such a part. When the question holds a
whole reference document, such hits would only repeat the question."""
MAX_SIBLING_PARTS = 16
"""Most other parts of one long assistant message that a read asking what the
assistant said nominates beside a direct match (`_context_candidates`)."""
MESSAGE_COMPLETION_PARTS = 12
"""Most undelivered parts of partly delivered long messages one read adds."""
MESSAGE_COMPLETION_SCOPE = 200
"""Largest readable scope, in Evidence parts, whose partly delivered messages are completed.

A long message is stored in parts of at most 1,000 bytes, and a table or list split that
way matches a question in only a few of its parts, so the relevance cut can drop rows
of a small table while delivering the rest of their message. Conversational scopes are
usually larger than this bound, so their reads are unchanged."""
RECALLS_ASSISTANT = re.compile(
    r"\byou (?:\w+ )?(?:provided|gave|recommended|suggested|mentioned|told|listed|shared|said"
    r"|wrote|described|explained|came up with|offered)\b"
    r"|\b(?:our|the|that) (?:previous|earlier|last) (?:conversation|chat|discussion)\b",
    re.IGNORECASE,
)
"""Wording that asks back what the assistant said earlier: what "you" provided or said,
or "our previous conversation". A bare "remind me" also asks for the user's own facts
(on BEAM-100K it delivered whole assistant answers to an instruction-following read)."""
SUMMARY_QUERY = re.compile(
    r"\b(?:summar(?:y|ies|ise[ds]?|ize[ds]?|ising|izing)|recap|overview)\b", re.IGNORECASE,
)
"""Wording that asks for a summary of the conversations: summarize, summary, recap or
overview, whole words, no topic vocabulary.

Only such a read may deliver memories of origin ``extraction_supplement`` (an overview or the
assistant's work, ``core/extraction_supplement.py``); every other read ranks as if they were not
stored. Each recounts a whole session, so it lies near every query about that session: delivered
to every read they took the top hits of instruction-following, knowledge-update and
multi-session reads. The supplement's implied health conditions (origin ``implied_health``) are
ordinary memories for every read."""
RERANK_LIFT = Decimal("0.1")
"""Margin by which a candidate the pool re-rank chose (`core/pool_rerank.py`) outscores
every other pool candidate. It exceeds the largest MMR similarity penalty,
``1 - mmr_lambda`` (0.05), so no unchosen candidate is selected before a chosen one."""
SUMMARY_ONLY_ORIGINS: frozenset[Origin] = frozenset({"extraction_supplement", "session_rollup"})
"""Origins whose memories only a summary read delivers (`summary_read`; a session rollup also
an ordering read, `_rollups_first`); an in-chat forget withdraws one that states a forgotten
fact (``forget_withdrawn:{s}``), and no read delivers it again."""
_ZERO = Decimal(0)
_ONE = Decimal(1)
_SIX = Decimal("0.000001")
type _Key = tuple[str, str]


def _number(value: int | float | str) -> Decimal:
    return Decimal(repr(value) if isinstance(value, float) else str(value))


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_SIX, rounding=ROUND_HALF_EVEN)


def _clip(value: Decimal, low: Decimal, high: Decimal) -> Decimal:
    return min(high, max(low, value))


@dataclass(frozen=True, slots=True)
class _Document:
    value: MemoryDocument | EvidenceDocument
    key: _Key = field(init=False, compare=False, repr=False)
    """The channel and object id, computed once: every ranking step reads it."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", (
            "memory" if isinstance(self.value, MemoryDocument) else "evidence",
            self.value.row.object_id,
        ))

    @property
    def space(self) -> str:
        """The source snapshot or evidence row's embedding space."""
        value = self.value
        return (value.snapshot.embedding_space if isinstance(value, MemoryDocument)
                else value.row.embedding_space)

    @property
    def importance(self) -> Decimal:
        return (
            _number(self.value.snapshot.importance)
            if isinstance(self.value, MemoryDocument)
            else Decimal("0.5")
        )

    @property
    def trust(self) -> TrustTier:
        return (
            self.value.snapshot.trust_tier
            if isinstance(self.value, MemoryDocument)
            else self.value.row.trust_tier
        )

    @property
    def vector(self) -> UnitVector:
        vector = self.value.vector
        if vector is None:
            raise QuoteMemError("binding_mismatch", "Eligible memory has no vector")
        return vector

    @property
    def tie(self) -> tuple[Decimal, int, int, str, str]:
        return -self.importance, 0, 0, *self.key


@dataclass(frozen=True, slots=True)
class _Scored:
    document: _Document
    final: Decimal


def _lexical_scorer(
    statistics: SparseStatistics, terms: frozenset[str],
) -> Callable[[SparseDocument], Decimal]:
    """BM25 of one query's terms over documents of one corpus.

    Each term's inverse document frequency depends only on the corpus, so it is
    computed once per query, at the first document that holds the term, by the
    same expression in the same decimal context: every score equals the
    per-document computation it replaces.
    """
    if not statistics.count or not statistics.length:
        return lambda _document: _ZERO
    count = Decimal(statistics.count)
    average = Decimal(statistics.length) / count
    ordered = sorted(terms)
    inverses: dict[str, Decimal] = {}

    def score(document: SparseDocument) -> Decimal:
        total = _ZERO
        for term in ordered:
            frequency = document.counts.get(term, 0)
            if not frequency:
                continue
            inverse = inverses.get(term)
            if inverse is None:
                df = Decimal(statistics.frequencies.get(term, 0))
                inverse = inverses[term] = (
                    _ONE + (count - df + Decimal("0.5")) / (df + Decimal("0.5"))
                ).ln()
            denominator = frequency + Decimal("1.2") * (
                Decimal("0.25") + Decimal("0.75") * document.length / average
            )
            total += inverse * frequency * Decimal("2.2") / denominator
        return _quantize(total)

    return score


def _route_scores(prepared: PreparedRecall) -> dict[Route, dict[_Key, Decimal]]:
    documents = {
        "memory": tuple(_Document(document) for document in prepared.memories),
        "evidence": tuple(_Document(document) for document in prepared.evidence),
    }
    scores: dict[Route, dict[_Key, Decimal]] = {}
    for route in prepared.routes:
        values: dict[_Key, Decimal] = {}
        channel = "evidence" if route in EVIDENCE_ROUTES else "memory"
        if route in {"dense", "evidence_dense", "entity"}:
            if prepared.vector is None:
                raise QuoteMemError("embedding_unavailable",
                                    "A vector route has no frozen query vector")
            scored = [document for document in documents[channel]
                      if route != "entity" or document.key[1] in prepared.entity_memories]
            vectors = prepared.memory_vectors if channel == "memory" else prepared.evidence_vectors
            cosines = None if vectors is None else vectors.cosines(
                [document.value for document in scored], prepared.vector,
            )
            if cosines is None:
                cosines = UnitRows([document.vector for document in scored]).cosines(
                    prepared.vector,
                )
            typical: Mapping[str, float] = (
                {} if route == "entity"
                else prepared.memory_typicality if channel == "memory"
                else prepared.evidence_typicality
            )
            values = {
                document.key: _quantize(
                    _number(value)
                    - TYPICALITY_WEIGHT * _number(typical.get(document.key[1], 0.0)),
                ) if typical else _number(value)
                for document, value in zip(scored, cosines, strict=True)
            }
        elif route in {"lexical", "evidence_lexical"}:
            statistics = (
                prepared.memory_statistics if channel == "memory" else prepared.evidence_statistics
            )
            lexical = _lexical_scorer(statistics, prepared.terms)
            values = {
                document.key: lexical(document.value.sparse) for document in documents[channel]
            }
        elif route == "trigger":
            population = prepared.statistics_memories
            frequencies: Counter[str] = Counter()
            for document in population:
                frequencies.update(document.keyword_forms & prepared.trigger_terms)
            inverses = {
                term: (
                    _ONE
                    + (len(population) - frequency + Decimal("0.5")) / (frequency + Decimal("0.5"))
                ).ln()
                for term, frequency in frequencies.items()
            }
            values = {
                ("memory", document.memory_id): _quantize(
                    sum(
                        (
                            inverses[term]
                            for term in sorted(document.keyword_forms & prepared.trigger_terms)
                            if term in inverses
                        ),
                        _ZERO,
                    )
                )
                for document in prepared.memories
                if document.keyword_forms & prepared.trigger_terms
            }
        scores[route] = values
    return scores


def _boost(document: _Document, policy: NormalizedRecallPolicyV4) -> Decimal:
    importance = _clip(
        _number(policy.importance.base)
        + _number(policy.importance.coefficient) * document.importance,
        _number(policy.importance.min),
        _number(policy.importance.max),
    )
    return min(
        _number(policy.boost_cap),
        importance
        * _number(
            getattr(policy.trust_weights, document.trust),
        ),
    )


def _channel(
    documents: tuple[_Document, ...],
    routes: frozenset[Route],
    scores: dict[Route, dict[_Key, Decimal]],
    policy: NormalizedRecallPolicyV4,
    query: RankingQuery,
    mode: MemoryMode,
    excluded: set[_Key],
    dated: frozenset[_Key] = frozenset(),
    others: frozenset[_Key] = frozenset(),
) -> list[_Scored]:
    """Fuse one channel's route votes into thresholded, boosted candidates.

    ``others`` holds another person's content for a choice read the user asks
    about themself; its final scores take `OTHERS_FACTOR` before the quality cut.

    ``dated`` holds the documents the query's explicit calendar dates name. They
    cast one more RRF vote, weighted `EXPLICIT_DATE_WEIGHT`: each channel's
    dated documents are ranked by their own dense cosine (by the tie order when
    the policy has no dense route) and capped like any route quota. The vote is
    added on top of the content vote, so the channel's normalizing denominator
    is unchanged and an undated query ranks exactly as before.
    """
    by_key = {document.key: document for document in documents}
    ranks: dict[Route, dict[_Key, int]] = {}
    nominated: set[_Key] = set()
    raw: dict[_Key, Decimal] = {}
    denominators = {
        kind: sum((
            _number(getattr(policy.route_weights, route)) / (policy.rrf_k + 1)
            for route in scores
            if route in content
        ), _ZERO)
        for kind, content in (("memory", CONTENT_ROUTES), ("evidence", EVIDENCE_ROUTES))
    }
    for route in sorted(routes & scores.keys()):
        values = scores[route]
        weight = _number(getattr(policy.route_weights, route))
        if not weight:
            continue
        if route in {"trigger", "entity"}:
            admitted = list(values)
        else:
            floor = _number(getattr(policy, f"{route}_floor"))
            if route in {"dense", "evidence_dense"}:
                curve = calibration(query.embedding_space).query
                if curve.reference:
                    floor = _number(curve(float(floor)))
            admitted = [
                key
                for key, score in values.items()
                if (score >= floor if route in {"dense", "evidence_dense"} else score > floor)
            ]
        admitted.sort(key=lambda key: (-values[key], *by_key[key].tie))
        quota = admitted[: policy.route_quota_multiplier * query.top_k]
        if route in MEMORY_ROUTES:
            nominated.update(quota)
            if route in CONTENT_ROUTES:
                ranks[route] = {key: rank for rank, key in enumerate(admitted, 1)}
        else:
            for rank, key in enumerate(quota, 1):
                raw[key] = raw.get(key, _ZERO) + weight / (policy.rrf_k + rank)
    for key in sorted(nominated):
        raw[key] = sum(
            (
                _number(getattr(policy.route_weights, route)) / (policy.rrf_k + route_ranks[key])
                for route, route_ranks in ranks.items()
                if key in route_ranks
            ),
            _ZERO,
        )
    if EXPLICIT_DATE_WEIGHT and dated:
        dense: tuple[tuple[str, Route], ...] = (("memory", "dense"), ("evidence", "evidence_dense"))
        for kind, route in dense:
            cosines: dict[_Key, Decimal] = scores.get(route, {})
            members = sorted(
                (key for key in dated if key[0] == kind and key in by_key),
                key=lambda key: (-cosines.get(key, _ZERO), *by_key[key].tie),
            )
            for rank, key in enumerate(members[: policy.route_quota_multiplier * query.top_k], 1):
                raw[key] = raw.get(key, _ZERO) + EXPLICIT_DATE_WEIGHT / (policy.rrf_k + rank)
    fused = {
        key: _quantize(value / denominators[key[0]])
        for key, value in raw.items()
        if value > 0 and denominators[key[0]] > 0
    }
    pool = sorted(fused, key=lambda key: (-fused[key], *by_key[key].tie))[
        : policy.candidate_pool_limit
    ]
    if not pool or (
        mode in {"auto", "core_hook"} and (fused[pool[0]] < _number(policy.inject_threshold))
    ):
        return []
    boosts = {key: _boost(by_key[key], policy) for key in pool}
    if CONTENT_ROUTES <= ranks.keys():
        # Same-trust strict agreement caps importance. The pool is bounded at
        # 200; a dominating row's original boost yields the same lower envelope
        # as B's prefix-minimum sweep, including transitive domination.
        original = boosts.copy()
        for key in pool:
            if key in excluded or any(key not in ranks[route] for route in CONTENT_ROUTES):
                continue
            for other in pool:
                if (
                    other not in excluded
                    and by_key[key].trust == by_key[other].trust
                    and all(
                        other in ranks[route] and scores[route][other] > scores[route][key]
                        for route in CONTENT_ROUTES
                    )
                ):
                    boosts[key] = min(boosts[key], original[other])
    final = {
        key: _quantize(fused[key] * boosts[key] * (OTHERS_FACTOR if key in others else _ONE))
        for key in pool
    }
    threshold = max(
        _number(policy.absolute_threshold),
        _number(policy.relative_threshold) * max(final.values()),
    )
    return [
        _Scored(by_key[key], final[key])
        for key in pool
        if final[key] >= threshold and key not in excluded
    ]


def summary_read(query: str) -> bool:
    """Return whether a read asks for a summary, so it may deliver supplement memories.

    Args:
        query: The frozen query text.

    Returns:
        bool: True when the query carries summary wording (`SUMMARY_QUERY`).
    """
    return SUMMARY_QUERY.search(query) is not None


def _ordinary(member: _Scored) -> bool:
    """Whether a candidate is not a memory of a summary-only origin."""
    value = member.document.value
    return not (isinstance(value, MemoryDocument)
                and value.snapshot.origin in SUMMARY_ONLY_ORIGINS)


def _select(
    remaining: list[_Scored],
    count: int,
    weight: Decimal,
    previous: list[UnitVector],
    fold: Callable[[_Scored], frozenset[str]] | None = None,
) -> list[_Scored]:
    selected: list[_Scored] = []
    similarities: dict[_Key, Decimal] = {}
    initial = previous
    # Every candidate's cosine with one chosen vector comes from one product over
    # all candidates (``UnitRows``, equal to ``cosine`` value for value), kept
    # per vector: MMR compares each remaining candidate with each choice.
    candidates: UnitRows | None = None
    members = list(remaining)
    positions = {id(member): index for index, member in enumerate(members)}
    against: dict[int, tuple[UnitVector, list[float]]] = {}

    def similarity(member: _Scored, vector: UnitVector) -> float:
        nonlocal candidates
        if candidates is None:
            # Stacked from zero-copy views of the packed vectors (`unit_array`): the same
            # values, without converting each row's buffer element by element.
            vectors = [candidate.document.vector for candidate in members]
            candidates = UnitRows(vectors, [unit_array(vector) for vector in vectors])
        kept = against.get(id(vector))
        if kept is None or kept[0] is not vector:
            kept = against[id(vector)] = (vector, candidates.cosines(vector))
        return kept[1][positions[id(member)]]

    while remaining and len(selected) < count:
        if weight != _ONE:
            for member in remaining:
                if previous:
                    value = max(
                        _number(similarity(member, vector)) for vector in previous
                    )
                    key = member.document.key
                    similarities[key] = max(similarities.get(key, value), value)

        def order(member: _Scored) -> tuple[Decimal, Decimal, int, int, str, str]:
            score = (
                member.final
                if weight == _ONE
                else _quantize(
                    weight * member.final
                    - (_ONE - weight) * similarities.get(member.document.key, _ZERO),
                )
            )
            return -score, *member.document.tie

        chosen = min(remaining, key=order)
        remaining.remove(chosen)
        selected.append(chosen)
        previous = [chosen.document.vector]
        if fold is not None:
            folded = fold(chosen)
            if folded:
                remaining[:] = [member for member in remaining
                                if member.document.key[0] != "evidence"
                                or member.document.key[1] not in folded]
                kept = [member for member in selected if member.document.key[0] != "evidence"
                        or member.document.key[1] not in folded]
                if len(kept) != len(selected):
                    # A removed Evidence must no longer penalize later MMR choices.
                    similarities.clear()
                    previous = [*initial, *(member.document.vector for member in kept)]
                selected = kept
    return selected


def _context_candidates(
    ranked: list[_Scored],
    evidence: tuple[_Document, ...],
    policy: NormalizedRecallPolicyV4,
    excluded: set[_Key],
    whole_messages: bool = False,
    others: frozenset[_Key] = frozenset(),
) -> list[_Scored]:
    """Nominate neighboring turns of eight direct Evidence matches at the same pin.

    Only a readable first part at the exact preceding/following ordinal of the
    same request and session is eligible. This never bridges an unreadable gap,
    another Add or another session. Inherited context receives 0.95 of its
    anchor's score so an unmatched neighbor cannot win the direct match's tie.
    Its own trust boost can lower that score further before the content quality
    cut. Ordinary selected-memory quote folding and final delivery checks apply.

    With ``whole_messages`` (a read that asks what the assistant said,
    `recalls_assistant`) the other parts of a direct match's assistant message
    are nominated the same way, so a long answer is delivered whole: one item
    of a long list rarely matches the question that names it by position.

    A neighbor in ``others`` (`_channel`) nominated by a match outside it takes
    `OTHERS_FACTOR`; one nominated by a marked match inherits the factor already.
    """
    if not ranked:
        return ranked
    threshold = max(
        _number(policy.absolute_threshold),
        _number(policy.relative_threshold) * max(member.final for member in ranked),
    )
    first_parts = {
        (row.session_id, row.request_id, row.ordinal): document
        for document in evidence
        if isinstance(document.value, EvidenceDocument)
        if (row := document.value.row).part_no == 0
        and document.key not in excluded
    }
    parts: dict[tuple[str, str, int], list[_Document]] = {}
    if whole_messages:
        for document in evidence:
            if isinstance(document.value, EvidenceDocument) and document.key not in excluded:
                row = document.value.row
                parts.setdefault((row.session_id, row.request_id, row.ordinal), []).append(document)
        for members in parts.values():
            members.sort(key=_part_no)
    candidates = {member.document.key: member for member in ranked}
    seeds = sorted(
        (member for member in ranked if isinstance(member.document.value, EvidenceDocument)),
        key=lambda member: (-member.final, *member.document.tie),
    )[:8]
    for seed in seeds:
        assert isinstance(seed.document.value, EvidenceDocument)
        source = seed.document.value.row
        anchor_boost = _boost(seed.document, policy)
        if not anchor_boost:
            continue
        siblings = [
            document
            for document in parts.get((source.session_id, source.request_id, source.ordinal), ())
            if document.key != seed.document.key
        ] if source.role == "assistant" else []
        neighbors = [first_parts.get((source.session_id, source.request_id, ordinal))
                     for ordinal in (source.ordinal - 1, source.ordinal + 1)]
        for neighbor in (*neighbors, *siblings[:MAX_SIBLING_PARTS]):
            if neighbor is None:
                continue
            score = _quantize(seed.final * Decimal("0.95") * min(
                _ONE, _boost(neighbor, policy) / anchor_boost,
            ) * (OTHERS_FACTOR if neighbor.key in others
                 and seed.document.key not in others else _ONE))
            if score < threshold:
                continue
            current = candidates.get(neighbor.key)
            if current is None or score > current.final:
                candidates[neighbor.key] = _Scored(neighbor, score)
    return sorted(candidates.values(), key=lambda member: (-member.final, *member.document.tie))[
        :policy.candidate_pool_limit
    ]


def _complete_messages(
    selected: list[_Scored],
    evidence: tuple[_Document, ...],
    skipped: set[_Key],
    scored: Mapping[_Key, Decimal],
) -> list[_Scored]:
    """Deliver the other parts of partly delivered long messages in place of the last hits.

    Messages are taken in the order of their first delivered part. Their readable parts
    that are not delivered, not ``skipped`` (excluded, echoed or folded into a delivered
    memory) are added, at most `MESSAGE_COMPLETION_PARTS` in all, and each completed
    message reads as one run in part order at the place of its first delivered part. The
    same number of the lowest-ranked hits outside completed messages make room, so the
    number of hits never changes.
    """

    def message(document: _Document) -> tuple[str, str, int] | None:
        value = document.value
        if not isinstance(value, EvidenceDocument):
            return None
        return value.row.session_id, value.row.request_id, value.row.ordinal

    parts: dict[tuple[str, str, int], list[_Document]] = {}
    for document in evidence:
        if (key := message(document)) is not None:
            parts.setdefault(key, []).append(document)
    delivered = {member.document.key for member in selected}
    added: dict[tuple[str, str, int], list[_Document]] = {}
    count = 0
    for member in selected:
        key = message(member.document)
        if key is None or key in added or len(parts.get(key, ())) < 2:
            continue
        missing = [document for document in sorted(parts[key], key=_part_no)
                   if document.key not in delivered and document.key not in skipped]
        missing = missing[:MESSAGE_COMPLETION_PARTS - count]
        if missing:
            added[key] = missing
            count += len(missing)
        if count == MESSAGE_COMPLETION_PARTS:
            break
    removable = [index for index in reversed(range(len(selected)))
                 if message(selected[index].document) not in added]
    while count > len(removable):
        last = next(reversed(added))
        count -= 1
        added[last].pop()
        if not added[last]:
            del added[last]
            removable = [index for index in reversed(range(len(selected)))
                         if message(selected[index].document) not in added]
    if not count:
        return selected
    dropped = set(removable[:count])
    result: list[_Scored] = []
    emitted: set[tuple[str, str, int]] = set()
    for index, member in enumerate(selected):
        key = message(member.document)
        if index in dropped or key in emitted:
            continue
        if key is None or key not in added:
            result.append(member)
            continue
        emitted.add(key)
        run = [other for other in selected if message(other.document) == key] + [
            _Scored(document, scored.get(document.key, _ZERO)) for document in added[key]
        ]
        result.extend(sorted(run, key=lambda part: _part_no(part.document)))
    return result


def _rerank_candidate(document: _Document) -> RerankCandidate:
    value = document.value
    if isinstance(value, EvidenceDocument):
        row = value.row
        observed = row.source_observed_at
        return RerankCandidate(
            row.text, row.role or "user",
            None if observed is None else format_date(said_time(row), row.time_granularity),
        )
    snapshot = value.snapshot
    start = snapshot.valid_from
    return RerankCandidate(
        snapshot.statement, "memory",
        None if start is None else format_date(
            window_label(start, snapshot.time_granularity,
                         snapshot.anchored_from.utc_offset_minutes),
            snapshot.time_granularity,
        ),
    )


def _reranked(pool: list[_Scored], rerank: Rerank, query: str) -> list[_Scored]:
    """Move the pool candidates the re-rank chose ahead of the rest (`core/pool_rerank.py`).

    The model reads the leading `RERANK_CANDIDATES` in fused order. Each chosen
    candidate scores `RERANK_LIFT` above the pool's best, plus one millionth per
    place in the model's order; the rest keep their fused scores. No choice, or a
    failed re-rank, leaves the pool as fused.
    """
    head = pool[:RERANK_CANDIDATES]
    order = rerank(query, [_rerank_candidate(member.document) for member in head]) if head else None
    if not order:
        return pool
    lift = max(member.final for member in pool) + RERANK_LIFT
    count = len(order)
    chosen = {
        id(head[position]): _Scored(
            head[position].document, _quantize(lift + (count - rank) * _SIX),
        )
        for rank, position in enumerate(order)
    }
    return [chosen.get(id(member), member) for member in pool]


def _part_no(document: _Document) -> int:
    value = document.value
    return value.row.part_no if isinstance(value, EvidenceDocument) else 0


def folded_evidence(
    version: MemorySnapshotV2,
    *,
    sources: Mapping[str, QuoteSource],
    speakers: Mapping[QuoteKey, str | None],
    scope_kind: str,
    scope_id: str,
    now: int,
) -> frozenset[str]:
    """Return parts covered whole by one actually rendered quote.

    Call only for memories selected for this response. A citation, a union of
    spans, and a fifth or later quote never establish coverage. Offsets are
    original-message coordinates, with UTF-8 edge-whitespace trimming only.
    """
    # A visible statement can have no renderable group after a partial erasure.
    if not version.quote_spans:
        return frozenset()
    quotes = rendered_quotes(
        version,
        sources=sources,
        speakers=speakers,
        scope_kind=scope_kind,
        scope_id=scope_id,
        now=now,
    )
    folded: set[str] = set()
    for line in quotes.lines:
        source = sources[line.evidence_id]
        trimmed = source.text.strip()
        if not trimmed:
            continue
        start = source.byte_start + len(
            source.text[: len(source.text) - len(source.text.lstrip())].encode("utf-8")
        )
        end = start + len(trimmed.encode("utf-8"))
        if line.byte_start <= start and line.byte_end >= end:
            folded.add(line.evidence_id)
    return frozenset(folded)


def _newer_first(selected: list[_Scored], sources: Mapping[str, SourceRowV2]) -> list[_Scored]:
    """Move each delivered memory directly above an older one that states nearly the same.

    Two memories state nearly the same thing when they share their anchor and
    kind and their statements' alphabetic tokens reach `NEAR_SAME_JACCARD`. The
    newer is the one with the later (source date, ingest order) of its quoted
    parts. Nothing is removed, and every other item keeps its relative order,
    so an update says what it changed before the stale value is read.
    """

    def fact(document: MemoryDocument) -> tuple[str, str, frozenset[str], tuple[int, int]]:
        quoted = [row for span in document.snapshot.quote_spans
                  if (row := sources.get(span.evidence_id)) is not None]
        recency = (
            max((row.source_observed_at for row in quoted
                 if row.source_observed_at is not None), default=-1),
            max((row.ingested_commit_seq for row in quoted), default=document.row.commit_seq),
        )
        words = frozenset(
            token for token in token_seq(document.snapshot.statement)
            if any(character.isalpha() for character in token)
        )
        return document.snapshot.entity_id, document.snapshot.kind, words, recency

    facts = {
        index: fact(member.document.value) for index, member in enumerate(selected)
        if isinstance(member.document.value, MemoryDocument)
        and member.document.value.snapshot.entity_id
    }

    def near(left: int, right: int) -> bool:
        first, second = facts[left], facts[right]
        union = first[2] | second[2]
        return first[:2] == second[:2] and bool(union) and (
            len(first[2] & second[2]) / len(union) >= NEAR_SAME_JACCARD
        )

    order = list(range(len(selected)))
    for index in sorted(facts):
        position = order.index(index)
        older = next((
            place for place, other in enumerate(order[:position])
            if other in facts and facts[other][3] < facts[index][3] and near(other, index)
        ), None)
        if older is not None:
            order.insert(older, order.pop(position))
    return [selected[index] for index in order]


def _per_event(
    selected: list[_Scored], count: int, sources: Mapping[str, SourceRowV2], *, spread: bool,
    refill: bool,
) -> list[_Scored]:
    """Deliver each event of a read once; spread an aggregating read's first slots over sessions.

    See `quotemem.core.recall_spread`. A choice read or a participant read (``spread``
    False) keeps its relevance order; a participant read (``refill``) gives the slots no
    other candidate takes to the memories it passed over.
    """

    def part_of(member: _Scored) -> str | None:
        return member.document.key[1] if member.document.key[0] == "evidence" else None

    def quoted_by(member: _Scored) -> frozenset[str]:
        value = member.document.value
        return frozenset(span.evidence_id for span in value.snapshot.quote_spans) if (
            isinstance(value, MemoryDocument)
        ) else frozenset()

    def sessions_of(member: _Scored) -> frozenset[str]:
        value = member.document.value
        if isinstance(value, EvidenceDocument):
            return frozenset({value.row.session_id})
        return frozenset(row.session_id for span in value.snapshot.quote_spans
                         if (row := sources.get(span.evidence_id)) is not None)

    kept = one_per_event(selected, count, part_of=part_of, quoted_by=quoted_by, refill=refill)
    return spread_sessions(kept, sessions_of=sessions_of) if spread else kept


def _user_said_first(
    selected: list[_Scored], sources: Mapping[str, SourceRowV2],
) -> list[_Scored]:
    """Defer an order read's candidates said only by the assistant.

    Evidence is assistant-only when its part has the assistant role, a memory
    when every part it quotes has. See `quotemem.core.recall_spread.said_by_user_first`.
    """

    def assistant_only(member: _Scored) -> bool:
        value = member.document.value
        rows = [value.row] if isinstance(value, EvidenceDocument) else [
            row for span in value.snapshot.quote_spans
            if (row := sources.get(span.evidence_id)) is not None
        ]
        return bool(rows) and all(row.role == "assistant" for row in rows)

    return said_by_user_first(selected, assistant_only=assistant_only)


Hidden = Callable[[MemoryDocument | EvidenceDocument], bool]
"""Whether an accepted forget withholds a document from reads until its erasure ends: a
memory it takes or one quoting a sentence it withholds, an Evidence part holding such a
sentence (``quotemem.store.erasure_gate``). Such a document is ranked out; the ranking's other
inputs (corpus statistics, links, contradiction and outdated signals) still count it until
the erasure ends, so the order of the other hits follows the scores before the forget."""


def _shown(documents: Iterable[MemoryDocument | EvidenceDocument],
           hidden: Hidden | None) -> tuple[_Document, ...]:
    """The ranking documents of ``documents`` that ``hidden`` does not withhold."""
    return tuple(_Document(document) for document in documents
                 if hidden is None or not hidden(document))


def _rollups_first(
    selected: list[_Scored], rollups: Iterable[MemoryDocument], count: int,
    sources: Mapping[str, SourceRowV2], excluded: Collection[_Key], withdrawn: Collection[str],
    vector: UnitVector | None,
) -> list[_Scored]:
    """Open a summary or ordering read with the sessions' rollups, in date order.

    A session's rollup is its newest (`quotemem.core.session_rollup.newest_per_session`):
    the one whose quoted parts were ingested last, then the one committed last. A session
    whose newest rollup an in-chat forget withdrew has none: an older one may state the
    forgotten fact too. With more than `MAX_ROLLUPS_FIRST` sessions, those whose rollups
    lie nearest the query vector are kept (the latest without one). Sessions follow their
    first source time, then their first ingest order. The ranked hits follow, cut to
    ``count`` in all.
    """

    def rows(document: MemoryDocument) -> list[SourceRowV2]:
        return [row for span in document.snapshot.quote_spans
                if (row := sources.get(span.evidence_id)) is not None]

    newest = newest_per_session(
        (document for document in rollups
         if ("memory", document.memory_id) not in excluded),
        session_of=lambda document: next((row.session_id for row in rows(document)), None),
        recency=lambda document: (
            max((row.ingested_commit_seq for row in rows(document)), default=-1),
            document.row.commit_seq,
        ),
    )
    newest = {session: document for session, document in newest.items()
              if document.memory_id not in withdrawn}
    if not newest:
        return selected
    starts: dict[str, tuple[int, int]] = {}
    for row in sources.values():
        if row.session_id in newest:
            key = (2**63 if row.source_observed_at is None else row.source_observed_at,
                   row.ingested_commit_seq)
            starts[row.session_id] = min(starts.get(row.session_id, key), key)
    ordered = by_session_start(newest, starts)
    if len(ordered) > MAX_ROLLUPS_FIRST:
        def nearness(session: str) -> tuple[float, int]:
            document = newest[session]
            near = (cosine(vector, document.vector)
                    if vector is not None and document.vector is not None else 0.0)
            return near, ordered.index(session)

        kept = set(sorted(ordered, key=nearness, reverse=True)[:MAX_ROLLUPS_FIRST])
        ordered = [session for session in ordered if session in kept]
    score = selected[0].final if selected else _ONE
    first = [_Scored(_Document(newest[session]), score) for session in ordered]
    return [*first, *selected][:count]


def recalls_assistant(query: str) -> bool:
    """Return whether a read asks back what the assistant said (`RECALLS_ASSISTANT`).

    Args:
        query: The frozen query text.

    Returns:
        bool: True when the query carries such wording.
    """
    return RECALLS_ASSISTANT.search(query) is not None


def carried_parts(query: str, bounded: str, sources: Iterable[SourceRowV2]) -> list[str]:
    """Return the parts a bounded query's whole text carries that its bounded text lacks.

    A Search query too long for its bundle keeps a head and tail around
    `QUERY_OMISSION`; a document pasted into it then echoes (`_echoes`) only in
    those ends. A part counts as carried when its whitespace-normalized text has
    at least `ECHO_MIN_CHARS` characters and occurs verbatim in the whole
    normalized query but not in the bounded one. At most `MAX_CARRIED_PARTS`
    ids are returned, in id order; a query that kept its exact text has none.
    """
    if bounded == query:
        return []
    whole, kept = " ".join(query.split()), " ".join(bounded.split())
    return sorted(
        row.object_id for row in sources
        if len(text := " ".join(row.text.split())) >= ECHO_MIN_CHARS
        and text in whole and text not in kept
    )[:MAX_CARRIED_PARTS]


def _echoes(
    query: str,
    documents: tuple[_Document, ...],
    sources: Mapping[str, SourceRowV2],
    carried: Collection[str] = (),
) -> frozenset[_Key]:
    """Return the candidates whose stored text the query itself already carries.

    A source part echoes when its whitespace-normalized text has at least
    `ECHO_MIN_CHARS` characters and occurs verbatim in the whitespace-normalized
    query. An Evidence candidate echoes when its part does; a memory echoes when
    it quotes at least one part and every part it quotes echoes, since it then
    restates only what the reader already has. A shorter query echoes nothing.
    The ``carried`` parts of a bounded query (`carried_parts`) echo as well.
    """
    said = " ".join(query.split())
    if len(said) < ECHO_MIN_CHARS:
        return frozenset()
    echoed = {
        object_id for object_id, row in sources.items()
        if len(text := " ".join(row.text.split())) >= ECHO_MIN_CHARS and text in said
    } | set(carried)
    if not echoed:
        return frozenset()
    keys: set[_Key] = set()
    for document in documents:
        value = document.value
        if isinstance(value, EvidenceDocument):
            if value.row.object_id in echoed:
                keys.add(document.key)
        elif (spans := value.snapshot.quote_spans) and all(
            span.evidence_id in echoed for span in spans
        ):
            keys.add(document.key)
    return frozenset(keys)


def _snapshot_instant(snapshot: MemorySnapshotV2, value: int) -> int:
    """The instant a bound of a memory's window stands for, to compare with a query time."""
    return window_instant(
        value, snapshot.time_granularity, snapshot.anchored_from.utc_offset_minutes,
    )


def _time_key(document: _Document, order: TimeOrderV1) -> int | None:
    value = document.value
    if isinstance(value, MemoryDocument):
        snapshot = value.snapshot
        occurred = None if snapshot.valid_from is None else _snapshot_instant(
            snapshot, snapshot.valid_from)
    else:
        occurred = value.row.source_observed_at
    if occurred is None:
        return None
    return -occurred if order.kind == "latest" else abs(occurred - order.at)


def _time_order(selected: list[_Scored], order: TimeOrderV1 | None) -> list[_Scored]:
    if order is None:
        return selected
    dated = iter(
        sorted(
            (member for member in selected if _time_key(member.document, order) is not None),
            key=lambda member: _time_key(member.document, order) or 0,
        )
    )
    return [
        next(dated) if _time_key(member.document, order) is not None else member
        for member in selected
    ]


def _option_reserved(
    selected: list[_Scored],
    choices: Iterable[str],
    documents: Iterable[_Document],
    prepared: PreparedRecall,
    eligible: Callable[[_Document], bool],
    count: int,
) -> list[_Scored]:
    """Make sure each answer choice's own best matches are delivered (`OPTION_RESERVED_SLOTS`).

    Args:
        selected: The read's selection, best first.
        choices: The answer choices the query carries.
        documents: Every readable memory and Evidence document of the read.
        prepared: The prepared read (per-channel sparse statistics).
        eligible: Whether a document may be delivered by this read.
        count: The read's hit budget.

    Returns:
        The kept selections, then the reserved documents, then the selections they
        displaced (refill order for the caller's per-event pass); unchanged when every
        choice's top matches are already selected.
    """
    pool = [document for document in documents if eligible(document)]
    statistics = {"memory": prepared.memory_statistics, "evidence": prepared.evidence_statistics}
    taken = {member.document.key for member in selected}
    floor = min((member.final for member in selected), default=_ZERO)
    reserved: list[_Scored] = []
    for choice in choices:
        terms = frozenset(sparse_terms(_CHOICE_LABEL.sub("", choice, count=1)))
        if not terms:
            continue
        scorers = {kind: _lexical_scorer(stats, terms) for kind, stats in statistics.items()}
        scored = [(scorers[document.key[0]](document.value.sparse), document) for document in pool]
        best = {kind: max((value for value, document in scored if document.key[0] == kind),
                          default=_ZERO) for kind in statistics}
        ranked = sorted(
            ((_quantize(value / best[document.key[0]]), document)
             for value, document in scored if value > 0),
            key=lambda pair: (-pair[0], *pair[1].tie),
        )
        for _, document in ranked[:OPTION_RESERVED_SLOTS]:
            if document.key not in taken:
                taken.add(document.key)
                reserved.append(_Scored(document, floor))
    if not reserved:
        return selected
    reserved = reserved[:count]
    keep = max(0, min(len(selected), count - len(reserved)))
    return selected[:keep] + reserved + selected[keep:]


def recall_pure(
    root: RecallSnapshot,
    query: RankingQuery,
    policy: RecallPolicySnapshotV4,
    *,
    allowed_scopes: FrozenScopeGrantSetV1,
    mode: MemoryMode,
    cache: SnapshotRecallCache | None = None,
    speakers: Mapping[QuoteKey, str | None] | None = None,
    knowledge: Mapping[str, MemoryRowV2] | None = None,
    rerank: Rerank | None = None,
    withdrawn: Collection[str] = (),
    lexical_only: bool = False,
    hidden: Hidden | None = None,
    remainders: bool = False,
) -> tuple[ReturnedItemV1, ...]:
    """Rank a frozen query on a read-only snapshot with an explicit v4 policy.

    Fixed snapshot rows, query fields (including clock and vector), policy and
    auxiliary inputs (including rerank outcomes) produce the same ordered hits,
    independent of row iteration,
    hash seed or corpus-cache warmth. Ranking ties use importance, kind and stored
    object id. Independently rebuilt stores can mint different ids; query text
    alone also leaves the embedding, readability clock and optional rerank unfrozen.

    Candidates the query already carries verbatim (`_echoes`) are never selected,
    so a query that holds a whole document is not answered with copies of it, and
    memories of a summary-only origin reach only a summary read (`summary_read`), never
    one an in-chat forget withdrew (``withdrawn``). Session rollups rank in no channel; a
    plain or current summary or ordering read (`order_query`) of a scope above
    `ROLLUP_MIN_PARTS` readable parts opens with at most `MAX_ROLLUPS_FIRST` sessions'
    rollups, in date order, leaving out a withdrawn one (`_rollups_first`); every read of a
    smaller scope ranks as if no rollup were stored.
    A plain summary read (`summary_read`) of a scope with more than `RERANK_MIN_PARTS`
    readable Evidence parts moves the pool candidates ``rerank`` chooses ahead of the
    rest (`_reranked`); every other read ranks exactly as fused.

    Args:
        root: The read pin's snapshot. No storage fallback is performed.
        query: Frozen QueryBundleV1 retrieval fields.
        policy: Complete v4 snapshot; Search supplies its released policy and
            measurement tooling supplies a registered configuration.
        allowed_scopes: Frozen exact singleton authorization.
        mode: Search's explicit read mode, never inferred from query text.
        cache: Optional same-root bounded corpus cache.
        speakers: Per-span frozen label resolutions used by the renderer.
        knowledge: Selected newest-at-t projections supplied by the knowledge reader.
        rerank: The Search's pool re-rank (``quotemem.api.bench_rerank``), or None.
        withdrawn: The scope's summary-only memories an in-chat forget withdrew
            (``forget_withdrawn:{s}``); empty for a scope that never asked.
        lexical_only: The query freezes the policy's routes without the vector routes,
            the interactive Search's keyword fallback (``api/interactive_search.py``);
            every other read freezes them all.
        hidden: What an accepted forget of the scope withholds until its erasure ends
            (`Hidden`); None when nothing is withheld, the read then ranking exactly as
            without it.
        remainders: Include current masked parts for a plain read whose delivery
            rechecks the same masks and whose agent filter approves those parts.

    Returns:
        Bound locators in authoritative delivery order, with six-decimal scores.
        Re-rendering and delivery rechecks, recall.latency_ms and the single
        stale recompute belong to the Search use case.

    Raises:
        QuoteMemError: A failed authorization, corpus, embedding or quote read;
            failures propagate and never masquerade as successful empty Search.
    """
    prepared = prepare_recall(
        root,
        query,
        policy,
        allowed_scopes=allowed_scopes,
        mode=mode,
        cache=cache,
        knowledge=knowledge,
        lexical_only=lexical_only,
    )
    # A partial source's original terms and vector cover withheld bytes. Use only
    # the masked documents prepared at this pin, including for BM25 and echoes.
    extra = tuple(doc for doc in prepared.remainders if not hidden(doc)) if (
        remainders and mode == "plain" and hidden is not None
    ) else ()
    if extra:
        prepared = replace(
            prepared, evidence=(*prepared.evidence, *extra),
            evidence_statistics=prepared.evidence_statistics.changed(
                (), (doc.sparse for doc in extra)),
        )
    parameters = policy.parameters
    excluded = {(entry.kind, entry.object_id) for entry in (*query.exclude, *query.session_lru)}
    # What an accepted forget withholds never enters a channel, the re-rank pool or a
    # rollup: the top k are filled as if it were already erased.
    memories = _shown(prepared.memories, hidden)
    evidence = _shown(prepared.evidence, hidden)
    rollups = prepared.rollups if hidden is None else tuple(
        document for document in prepared.rollups if not hidden(document))
    with localcontext() as context:
        context.prec = 40
        scores = _route_scores(prepared)
        if hidden is not None:
            # A withheld document casts no route vote and takes no route quota.
            shown = {document.key for document in (*memories, *evidence)}
            for route, values in scores.items():
                scores[route] = {key: value for key, value in values.items() if key in shown}
        dated: frozenset[_Key] = frozenset(
            {("memory", memory_id) for memory_id in prepared.dated_memories}
            | {("evidence", evidence_id) for evidence_id in prepared.dated_evidence},
        )
        others = frozenset(
            {("memory", memory_id) for memory_id in prepared.others_memories}
            | {("evidence", evidence_id) for evidence_id in prepared.others_evidence},
        )
        sources = {row.object_id: row for row in root.source_corpus(prepared.scope_id)}
        sources.update((doc.row.object_id, doc.row) for doc in extra)

        def fold(member: _Scored) -> frozenset[str]:
            document = member.document.value
            return folded_evidence(
                document.snapshot, sources=sources,
                speakers={} if speakers is None else speakers,
                scope_kind=prepared.scope_kind, scope_id=prepared.scope_id, now=query.query_time,
            ) if (parameters.evidence_folding == "exact_whole_part"
                  and isinstance(document, MemoryDocument)) else frozenset()

        order = read_time_order(query.options, RECALL_POLICY_VERSION)
        echo = _echoes(query.query, (*memories, *evidence), sources, query.carried)
        summary = summary_read(query.query)

        def kept(member: _Scored) -> bool:
            # Never an echo of the query; a supplement memory only for a summary read,
            # and never one a forget withdrew.
            return member.document.key not in echo and (_ordinary(member) or (
                summary and member.document.key[1] not in withdrawn))
        if parameters.evidence_placement in {"fused_interleave", "context_interleave"}:
            candidates = _channel(
                (*memories, *evidence), MEMORY_ROUTES | EVIDENCE_ROUTES,
                scores, parameters, query, mode, excluded, dated, others,
            )
            if parameters.evidence_placement == "context_interleave" and mode == "plain":
                candidates = _context_candidates(
                    candidates, evidence, parameters, excluded, recalls_assistant(query.query),
                    others,
                )
            spread = mode == "plain" and aggregate_query(query.query)
            # A read that carries answer choices or names a participant shows each event
            # once, in relevance order (no session spread): a memory whose quoted parts are
            # all delivered as Evidence is passed over and the next candidates get its slot.
            # This helps choice questions about forget requests and sensitive information.
            # Other plain reads stay as ranked: delivering every read once hurt
            # contradiction-resolution and abstention questions.
            once = mode == "plain" and not spread and (
                prepared.choice_read or prepared.participant_read)
            ordered = spread and order_query(query.query) and not recalls_assistant(query.query)
            pool = [member for member in candidates if kept(member)]
            if (rerank is not None and mode == "plain" and summary
                    and len(evidence) > RERANK_MIN_PARTS):
                pool = _reranked(pool, rerank, query.query)
            selected = _select(
                pool,
                2 * query.top_k if spread or once else query.top_k,
                _number(parameters.mmr_lambda),
                [document.vector for document in (*memories, *evidence)
                 if document.key in excluded], fold,
            )
            if ordered:
                selected = _user_said_first(selected, sources)
            if spread or once:
                selected = _per_event(
                    selected, query.top_k, sources, spread=spread,
                    refill=not spread and prepared.participant_read,
                )
            if (mode == "plain" and prepared.choice_read and OPTION_RESERVED_SLOTS
                    and MULTI_ANSWER.search(query.query)):
                choices = (query.options if isinstance(query.options, list)
                           else query.options.get("choices", []))
                covered = _option_reserved(
                    selected, [choice for choice in choices if isinstance(choice, str)]
                    if isinstance(choices, list) else [],
                    (*memories, *evidence), prepared,
                    lambda document: (document.key not in excluded
                                      and document.key not in echo
                                      and document.key not in others
                                      and (_ordinary(_Scored(document, _ZERO))
                                           or (summary and document.key[1] not in withdrawn))),
                    query.top_k,
                )
                if covered is not selected:
                    # A reserved memory whose parts are already delivered is passed over
                    # and the displaced selections refill its slot.
                    selected = _per_event(covered, query.top_k, sources, spread=False,
                                          refill=False)
            if mode == "plain":
                selected = _newer_first(selected, sources)
            selected = _time_order(selected, order)
            if mode == "plain" and len(evidence) <= MESSAGE_COMPLETION_SCOPE:
                selected = _complete_messages(
                    selected, evidence,
                    excluded | echo | {("evidence", source) for member in selected
                                       for source in fold(member)},
                    {member.document.key: member.final for member in candidates},
                )
        else:
            selected = _select(
                [member for member in _channel(
                    memories, MEMORY_ROUTES, scores, parameters, query, mode, excluded, dated,
                    others,
                ) if kept(member)],
                query.top_k, _number(parameters.mmr_lambda),
                [document.vector for document in memories if document.key in excluded],
            )
            folded = {source for member in selected for source in fold(member)}
            evidence_pool = _channel(
                evidence, EVIDENCE_ROUTES, scores, parameters, query, mode, excluded, dated,
                others,
            )
            secondary = _select(
                [member for member in evidence_pool
                 if member.document.key[1] not in folded and member.document.key not in echo],
                query.top_k - len(selected), _number(parameters.mmr_lambda),
                [document.vector for document in evidence if document.key in excluded],
            )
            selected = [*_time_order(selected, order), *_time_order(secondary, order)]
        if (mode in {"plain", "current"} and len(evidence) > ROLLUP_MIN_PARTS
                and (summary or order_query(query.query))):
            selected = _rollups_first(selected, rollups, query.top_k, sources, excluded,
                                      withdrawn, prepared.vector)
        returned: list[ReturnedItemV1] = []
        for rank, member in enumerate(selected, 1):
            value = member.document.value
            if isinstance(value, MemoryDocument):
                returned.append(
                    ReturnedMemoryV1(
                        kind="memory",
                        object_id=value.row.object_id,
                        revision_id=value.row.current_revision_id,
                        content_hash=value.row.content_hash,
                        rank=rank,
                        score=float(member.final),
                    )
                )
            else:
                returned.append(
                    ReturnedEvidenceV1(
                        kind="evidence",
                        object_id=value.row.object_id,
                        content_hash=value.row.content_hash,
                        rank=rank,
                        score=float(member.final),
                    )
                )
        return tuple(returned)


@dataclass(frozen=True, slots=True)
class EarlyHit:
    """A delivered part not stored yet (``ingestion/early_parts.py``).

    Attributes:
        row: The part as a Search shows it.
        rank: Its place among all delivered hits, from 1.
        score: Its score.
    """

    row: SourceRowV2
    rank: int
    score: float


@dataclass(frozen=True, slots=True)
class InteractiveRanking:
    """The interactive profile's ranking: locators and each delivered memory's status.

    ``returned`` holds the stored hits in delivery order, ranked from 1 among themselves;
    ``early`` the delivered parts not stored yet, each with its place among all hits.
    ``riding`` holds the parts shown whole with a delivered memory quoting them, each
    with that memory's id, ranked on from the last of ``returned``: they take no place.
    """

    returned: tuple[ReturnedItemV1, ...]
    statuses: Mapping[str, Status]
    early: tuple[EarlyHit, ...] = ()
    possible: frozenset[str] = frozenset()
    riding: tuple[tuple[ReturnedEvidenceV1, str], ...] = ()


def _quoted(span: tuple[str, int, int], sources: Mapping[str, SourceRowV2]) -> str:
    """A span's text, or empty when its part is missing or partly withheld."""
    evidence_id, low, high = span
    row = sources.get(evidence_id)
    if row is None or row.withheld_spans:
        return ""
    raw = row.text.encode("utf-8")
    start = max(low, row.byte_start) - row.byte_start
    end = min(high, row.byte_end) - row.byte_start
    return raw[start:end].decode("utf-8", "replace") if start < end else ""


@privacy_epoch.memo(maxsize=1 << 16)
def _quote_document(text: str) -> SparseDocument:
    """The sparse document of a memory's quote text, memoized across Searches."""
    return SparseDocument.of(sparse_terms(text))


def _spans(value: MemoryDocument) -> tuple[tuple[str, int, int], ...]:
    return tuple((span.evidence_id, span.byte_start, span.byte_end)
                 for span in value.snapshot.quote_spans)


@dataclass(frozen=True, slots=True)
class _AgentScope:
    """What an agent read of one scope may show, and the scope's standing inputs.

    Attributes:
        allowed: The candidates an agent read may show (`_agent_scope`), in corpus order.
        quotes: Each memory's readable quote texts.
        stated: The allowed candidates that are not summary-only memories.
        facts: The stated candidates less the user parts that state no fact (`fact_free`).
        said: The user parts of ``facts``.
        readings: Each allowed memory's and user part's query-independent reading.
        store: Each stated memory's `AgentHit` at the read's time: what `StandingReader` reads.
        participants: Readable turns of imported people in the assistant slot, for quotes only.
    """

    allowed: list[_Document]
    quotes: dict[_Key, list[str]]
    stated: list[_Document]
    facts: list[_Document]
    said: list[_Document]
    readings: dict[_Key, _HitEntry]
    store: dict[str, AgentHit]
    participants: set[_Key]


def _supported(
    document: _Document, sources: Mapping[str, SourceRowV2], now: int,
) -> _Document | None:
    """Project complete quote groups independently of statement visibility."""
    value = document.value
    if not isinstance(value, MemoryDocument) or not value.snapshot.quote_spans:
        return document
    head = value.snapshot
    read = Readability(value.row.scope_kind, value.row.scope_id, now, sources.get)
    if not read.p_ver(head):
        return None
    groups = [head.support_groups[index] for index in read.p_quote(head).groups]
    if len(groups) == len(head.support_groups):
        return document
    indices = sorted({index for group in groups for index in group})
    positions = {index: at for at, index in enumerate(indices)}
    supported = head.model_copy(update={
        "quote_spans": [head.quote_spans[index] for index in indices],
        "support_groups": [[positions[index] for index in group] for group in groups],
    })
    return _Document(replace(value, snapshot=supported))


def _read_by_its_forget(shadow: ForgetShadow, stored: int, name: str) -> bool:
    """Whether the forget that left ``name`` had a reply stored at ``stored`` before it: it
    withheld what the reply tells of the fact, so the name hides only a later echo."""
    at = shadow.name_times.get(name)
    return at is not None and stored < at


def _agent_scope(
    memories: Sequence[_Document], evidence: Sequence[_Document],
    sources: Mapping[str, SourceRowV2], context: AgentContext, asks_assistant: bool,
    kept: dict[object, object], now: int, *,
    held: bool = False, early: frozenset[str] = frozenset(),
    received: Mapping[str, SourceRowV2] | None = None,
) -> _AgentScope:
    """The candidates an agent read may show and the scope it reads statuses from.

    Only readable groups supply quotes. A committed forget can suppress a raw
    assistant or tool echo. Neither a request nor its state suppresses a memory.
    """
    original = sources if received is None else received
    open_documents = [shown for document in memories if (
        shown := _supported(document, original, now)) is not None]
    participants: set[_Key] = set()
    for document in evidence:
        if isinstance(document.value, EvidenceDocument):
            part = document.value.row
            reply = part.role == MESSAGE_ROLE_ASSISTANT and not asks_assistant
            if reply and part.source_participant is None:
                continue
            if (part.role in (MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL)
                    and part.object_id not in context.retaught and context.replies
                    and forget_shadowed(
                        frozenset(document.value.sparse.counts), None, False, context.replies,
                        stored=part.ingested_at,
                        kept=partial(_read_by_its_forget, context.replies, part.ingested_at))):
                continue
            if reply:
                participants.add(document.key)
            else:
                open_documents.append(document)
    quotes = {document.key: [_quoted(span, sources) for span in _spans(document.value)]
              for document in open_documents if isinstance(document.value, MemoryDocument)}
    allowed = ([document for document in open_documents if document.key[1] in early]
               if early else open_documents)
    stated = [document for document in allowed if _ordinary(_Scored(document, _ZERO))]
    facts = [document for document in stated
             if not isinstance(value := document.value, EvidenceDocument)
             or value.row.role != "user" or not fact_free(value.row.text)]
    said = [document for document in facts
            if isinstance(value := document.value, EvidenceDocument) and value.row.role == "user"]
    readings = {document.key: _member(document, sources, quotes, kept)
                for document in allowed
                if document.key[0] == "memory" or (
                    isinstance(value := document.value, EvidenceDocument)
                    and value.row.role == "user")}
    store = {document.key[1]: _at(readings[document.key], now, held=held)
             for document in stated if document.key[0] == "memory"}
    return _AgentScope(allowed, quotes, stated, facts, said, readings, store, participants)


def _terms(document: _Document, quotes: Mapping[_Key, list[str]]) -> frozenset[str]:
    """A candidate's sparse terms: its own, and a memory's quotes' (`_quote_document`)."""
    found = set(document.value.sparse.counts)
    for text in quotes.get(document.key, ()):
        found.update(_quote_document(text).counts)
    return frozenset(found)


def _own_name_proved(value: MemoryDocument, name: str,
                     sources: Mapping[str, SourceRowV2]) -> bool:
    """Whether a memory is the user's own statement of their name ``name``, read now: its
    statement gives the user that name and nothing else, and every support group holds a
    quote of a message the user wrote whose readable bytes write it (``core/own_name``). A
    withheld quote, another speaker's words or a name of a group or a pet of the user's
    prove nothing."""
    snapshot = value.snapshot
    if snapshot.anchors != (USER,) or not own_statement(snapshot.statement, name):
        return False

    def proves(index: int) -> bool:
        span = snapshot.quote_spans[index]
        row = sources.get(span.evidence_id)
        if row is None or row.role != MESSAGE_ROLE_USER or row.speaker_entity is not None:
            return False
        text = readable_text(row.text, row.byte_start, ((held.byte_start, held.byte_end)
                                                        for held in row.withheld_spans))
        raw = text.encode("utf-8")
        low, high = span.byte_start - row.byte_start, span.byte_end - row.byte_start
        if not 0 <= low < high <= len(raw):
            return False
        try:
            start = len(raw[:low].decode("utf-8"))
            end = start + len(raw[low:high].decode("utf-8"))
        except UnicodeDecodeError:
            return False
        return own_quote(text, start, end, name)

    groups = snapshot.support_groups
    return bool(groups) and all(any(proves(index) for index in group) for group in groups)


def _possible_terms(
    root: RecallSnapshot, scope_id: str, candidates: Sequence[_Document],
    sources: Mapping[str, SourceRowV2], query: str, standings: _Standings,
) -> tuple[dict[_Key, set[str]], set[_Key], frozenset[str], dict[_Key, set[str]]]:
    """Lend only a visible, explicitly asked spelling to its direct neighbours.

    Return the terms by memory and the keys eligible for an exact, name-only
    lookup, and the terms of the user's own name when the query writes it. A
    direct lookup depends on the name itself, independently of links.
    Nothing inferred enters the query, embeddings or cached document terms.

    The user's own name is the one a current memory of this read proves the user
    stated for themself (`_own_name_proved`), that no one else of the scope bears:
    no participant, and no name any candidate gives another entity. It is read on
    every call from readable bytes, so a forget of that memory ends it.
    """
    memories = {d.key: d.value for d in candidates if isinstance(d.value, MemoryDocument)
                and d.value.row.retired_at is None}
    links = root.possible_matches(scope_id, {
        anchor for value in memories.values() for anchor in value.snapshot.anchors})
    asked: dict[str, set[str]] = {}
    bare: set[str] = set()
    tokens = token_seq(query)

    def offer(entity: str, text: str) -> None:
        if text and token_contained(text, query):
            if token_seq(text) == tokens:
                bare.add(entity)
            if entity in links:
                asked.setdefault(entity, set()).update(sparse_terms(text))

    owners: dict[str, str] = {}
    confirmed: dict[str, set[str]] = {}
    for value in memories.values():
        for entry in value.snapshot.naming:
            offer(entry.entity_id, entry.name)
            if (entry.name_kind in GIVEN_KINDS and token_contained(entry.name, query)
                    and (person := root.get_entity(entry.entity_id)) and person.decision):
                confirmed.setdefault(entry.entity_id, set()).update(sparse_terms(entry.name))
            if (entry.entity_id == USER and entry.name_kind in GIVEN_KINDS
                    and token_contained(entry.name, query)
                    and (hit := standings.store.get(value.row.object_id)) is not None
                    and _current_detail(hit, standings.read([hit]))
                    and _own_name_proved(value, entry.name, sources)):
                owners[name_norm(entry.name)] = entry.name
        # A spelling without a naming annotation must still lie inside a
        # visible quote of that bearer. An old locator alone says nothing.
        for entity in links.keys() & set(value.snapshot.anchors):
            row = root.get_entity(entity)
            if row:
                for span in row.written_spans:
                    if any(span[0] == part and low <= span[1] and span[2] <= high
                           for part, low, high in _spans(value)):
                        offer(entity, _quoted(span, sources))
    others: dict[str, set[str]] = {}
    for entity, terms in asked.items():
        for other in links[entity]:
            if other not in asked:
                others.setdefault(other, set()).update(terms)
    result: dict[_Key, set[str]] = {}
    lookup: set[_Key] = set()
    for key, value in memories.items():
        anchors = set(value.snapshot.anchors)
        if anchors.isdisjoint(asked):
            for other in anchors & others.keys():
                result.setdefault(key, set()).update(others[other])
        if bare and (key in result or not anchors.isdisjoint(bare)):
            lookup.add(key)
    own: set[str] = set()
    for name in owners.values():
        if (root.participant_entity(scope_id, label_speaker_key(scope_id, name)) is None
                and not any(row.entity_id != USER and (
                    token_contained(name, row.name) or token_contained(row.name, name))
                    for value in memories.values() for row in value.snapshot.naming)):
            own.update(sparse_terms(name))
    decided = {key: {term for anchor in value.snapshot.anchors
                     for term in confirmed.get(anchor, ())}
               for key, value in memories.items() if confirmed.keys() & set(value.snapshot.anchors)}
    return result, lookup, frozenset(own), decided


def _current_detail(hit: AgentHit, found: Standing) -> bool:
    """A memory must still hold and have no replacement or competing account."""
    return hit.key in found.status and hit.current and hit.key not in found.replacers


def _matching_statements(
    documents: Mapping[str, _Document], holders: Collection[_Key],
    possible: Mapping[_Key, set[str]], before: Collection[str],
) -> Iterable[MemoryDocument]:
    """Read only direct matches in the authorized candidates, without borrowed names."""
    for kind, key in holders:
        if kind != "memory" or key in before or (kind, key) in possible:
            continue
        doc = documents.get(key)
        if doc is not None and isinstance(doc.value, MemoryDocument):
            yield doc.value


def _several_speakers(rows: Sequence[SourceRowV2], question: str) -> bool:
    """Within one exchange, a known label alone adds no voice to its participant."""
    conversations: set[tuple[str, str]] = set()
    people: set[str] = set()
    labels: set[str] = set()
    identified: set[str] = set()
    for row in rows:
        label = name_norm(row.speaker_entity or "")
        labels.add(label)
        if person := row.source_participant:
            conversations.add((person.namespace, person.conversation_id))
            people.add(person.participant_id)
            identified.add(label)
    return (len(conversations) <= 1 and len(people) + len(labels - identified) > 1
            and not any(token_contained(label, question) for label in labels))


def _conversation_matches(
    question: str, documents: Iterable[MemoryDocument], sources: Mapping[str, SourceRowV2],
    allowed: Callable[[SourceRowV2], bool],
) -> list[set[str]]:
    """Find exchanges whose speakers answer separate questions together.

    Each statement must answer a whole part by itself. A quote from another
    turn cannot lend it a match. Keep an exchange within one source request.
    """
    parts = {frozenset(stem for stem in part if not leads(stem))
             for part in question_parts(question)}
    parts.discard(frozenset())
    if (len(parts) < 2 or single_details(question)
            or not FIRST_PERSON.isdisjoint(token_seq(question))):
        return []
    groups: dict[tuple[str, str], dict[str, set[frozenset[str]]]] = {}
    speakers: dict[tuple[str, str], list[SourceRowV2]] = {}
    for value in documents:
        snapshot = value.snapshot
        rows = [sources[span.evidence_id] for span in snapshot.quote_spans]
        if not rows or any(not row.speaker_entity or not allowed(row) for row in rows):
            continue
        origins = {(row.session_id, row.request_id) for row in rows}
        if len(origins) != 1:
            continue
        words = frozenset(sparse_terms(snapshot.statement))
        match = {part for part in parts if all(
            not words.isdisjoint(word_forms(stem)) for stem in part)}
        if match and match != parts:
            origin = origins.pop()
            groups.setdefault(origin, {})[value.memory_id] = match
            speakers.setdefault(origin, []).extend(rows)
    return [set(group) for origin, group in groups.items()
            if set[frozenset[str]]().union(*group.values()) == parts
            and _several_speakers(speakers[origin], question)]


def _missing_details(
    page: Sequence[AgentHit], members: Mapping[str, _Scored], found: Standing,
    terms: Mapping[_Key, frozenset[str]], weights: Mapping[str, Decimal], depth: int,
) -> tuple[int, frozenset[str]]:
    """Find room for another clue and the query words the page missed.

    Only consecutive memories matching the same words about the same
    anchor can give way. On a short page keep them all and require that
    every hit has the same match. Never split a correction.
    """
    protected = {key for keys in found.replacers.values() for key in keys}
    previous: tuple[str, frozenset[str]] | None = None
    missing = set(weights)
    slots = 0
    for hit in page:
        words = terms[members[hit.key].document.key]
        match = frozenset(stem for stem in weights if not words.isdisjoint(word_forms(stem)))
        missing.difference_update(match)
        pair = (hit.anchor, match) if (
            match and _current_detail(hit, found) and hit.key not in protected
        ) else None
        slots = slots + 1 if pair is not None and pair == previous else 0
        previous = pair
    if len(page) < depth:
        same = previous is not None and len(previous[1]) >= 2 and slots == len(page) - 1
        slots = depth - len(page) if same else 0
    return slots, frozenset(form for stem in missing for form in word_forms(stem))


def _detail_links(
    documents: Mapping[str, _Document], missing: frozenset[str],
    possible: Mapping[_Key, set[str]], before: Collection[str], anchor: str,
) -> dict[str, set[str]]:
    """Follow a missing term to the same subject's keywords or named category members.

    A topic keyword alone cannot bring another person's facts into a page
    about this subject. A category can also be indexed on the member itself.
    """
    linked: dict[str, set[str]] = {}
    for key, document in documents.items():
        value = document.value
        if (not isinstance(value, MemoryDocument) or missing.isdisjoint(value.keyword_forms)
                or key in before or document.key in possible):
            continue
        names: set[str] = set()
        for word in value.snapshot.keywords:
            forms = keyword_forms(word)
            direct = value.snapshot.entity_id == anchor and not missing.isdisjoint(forms)
            if direct or not missing.isdisjoint(category_terms((word,))):
                names.add(min(forms, key=len))
        if names:
            linked[key] = names
    return linked


def _other_details(
    first: MemoryDocument, documents: Iterable[MemoryDocument], missing: frozenset[str],
    weights: Mapping[str, Decimal], relevances: Mapping[_Key, Decimal],
) -> dict[str, set[str]]:
    """Find two answers sharing a subject, each with its own requested detail."""
    head = first.snapshot
    clues = {stem: word_forms(stem) for word in sparse_terms(head.statement)
             if (stem := word_stem(word)) in weights}
    if len(clues) < 2:
        return {}
    # A sole named subject can have different spellings. A user anchor alone
    # can describe several people and needs the same leading clue in both.
    subject, *topics = clues.values()
    sole = head.entity_id != USER and not head.about_entity_ids
    linked: dict[str, set[str]] = {}
    for value in documents:
        if (value.snapshot.entity_id != head.entity_id or missing.isdisjoint(value.sparse.counts)
                or relevances[("memory", value.memory_id)] < RELEVANCE_FLOOR):
            continue
        # A keyword or a quote can name somebody else.
        words = frozenset(sparse_terms(value.snapshot.statement))
        extra = missing.intersection(words)
        same = not words.isdisjoint(subject) or (sole and not value.snapshot.about_entity_ids)
        if extra and same and any(words.isdisjoint(forms) for forms in topics):
            linked[value.memory_id] = set(extra)
    return linked


def _complete_page(
    page: list[AgentHit], depth: int, slots: int, choices: list[_Scored],
    linked: Mapping[str, set[str]], members: dict[str, _Scored], hit_of: Callable[[str], AgentHit],
) -> list[AgentHit]:
    """Keep the first of each match and the best witness to each missing keyword."""
    represented = {word for hit in page for word in linked.get(hit.key, ())}
    details: list[AgentHit] = []
    for choice in sorted(choices, key=lambda member: (-member.final, *member.document.tie)):
        if len(details) == slots:
            break
        key = choice.document.key[1]
        if linked[key] <= represented:
            continue
        details.append(replace(hit_of(key), final=choice.final))
        represented.update(linked[key])
        members[key] = choice
    if not details:
        return page
    # Check for repeats without letting a newer detail take a stronger hit's place.
    combined = [*page[:depth - len(details)], *details]
    return combined if len(collapse(combined, depth)) == len(combined) else page


def _joint_matches(
    ranked: Sequence[AgentHit], depth: int, members: Mapping[str, _Scored], found: Standing,
    terms: Mapping[_Key, frozenset[str]], weights: Mapping[str, Decimal],
    possible: Mapping[_Key, set[str]],
) -> list[AgentHit]:
    """Keep hits tying together query words the page only shows separately.

    A memory must connect matches about its own subject. A source without
    a subject may connect matches about one subject but may displace only
    a hit with no match. The first witness to every match, both sides of a
    correction and possible name matches keep their places in the ranking.
    """
    page = list(ranked[:depth])
    if len(ranked) <= depth or len(weights) < 2:
        return page
    forms = {stem: word_forms(stem) for stem in weights}
    protected = {key for keys in found.replacers.values() for key in keys}

    def matched(hit: AgentHit) -> frozenset[str]:
        held = terms[members[hit.key].document.key]
        return frozenset(stem for stem, words in forms.items() if not held.isdisjoint(words))

    seen: dict[str, list[frozenset[str]]] = {}
    spare: dict[str, frozenset[str]] = {}
    for hit in page:
        if (hit.key in protected or members[hit.key].document.key in possible
                or not _current_detail(hit, found)):
            continue
        words = matched(hit)
        earlier = seen.setdefault(hit.anchor, [])
        if any(words <= match for match in earlier):
            spare[hit.key] = words
        else:
            earlier.append(words)

    # Prefer giving up no match, then the shortest repeated match, lowest rank first.
    slots = sorted((hit for hit in reversed(page) if hit.key in spare),
                   key=lambda hit: len(spare[hit.key]))
    for hit in ranked[depth:]:
        if not slots:
            break
        memory = isinstance(members[hit.key].document.value, MemoryDocument)
        if (hit.key in protected or members[hit.key].document.key in possible
                or (memory and not _current_detail(hit, found))):
            continue
        words = matched(hit)
        if len(words) < 2:
            continue
        for donor in slots:
            if memory and hit.anchor != donor.anchor:
                continue
            if (not memory and spare[donor.key]) or not spare[donor.key] < words:
                continue
            earlier = seen[donor.anchor]
            joint = words & frozenset[str]().union(*earlier)
            if any(joint <= match for match in earlier):
                continue
            earlier.append(joint)
            slots.remove(donor)
            page.remove(donor)
            page.append(hit)
            break
    return page


def recall_interactive(
    root: RecallSnapshot,
    query: RankingQuery,
    policy: RecallPolicySnapshotV4,
    *,
    allowed_scopes: FrozenScopeGrantSetV1,
    mode: MemoryMode,
    context: AgentContext,
    depth: int,
    cache: SnapshotRecallCache | None = None,
    withdrawn: Collection[str] = (),
    lexical_only: bool = False,
    hidden: Hidden | None = None,
    knowledge: Mapping[str, MemoryRowV2] | None = None,
    early: Sequence[SourceRowV2] = (),
) -> InteractiveRanking:
    """Rank a frozen query for an agent plugin (the interactive profile, ``agent-v2``).

    The eligible population is `recall_pure`'s; the rules are those of
    `quotemem.core.recall_agent`:

    - Candidates require a readable support group outside any active hold.
      Assistant parts are dropped unless the query asks
      what the assistant said (`recalls_assistant`, `asks_back`); such a read is ordered
      by score, not statements first. A user part that only asks or instructs
      (`fact_free`) is dropped unless the query asks what the user asked (`asks_own`).
    - Each candidate is scored by `relevance`: its raw cosine with the query vector (a
      memory's own, or `QUOTE_SHARE` of that of a user part it quotes at least
      `QUOTE_COVER` of, when higher) and the inverse-document-frequency share of the
      query's terms it holds (`coverage`, over at least the weight of a word the scope never
      holds, so one common word counts little; a memory holds its statement's, keywords'
      and quotes' terms). Candidates below `delivery_floor` (`RELEVANCE_FLOOR`, or
      `RELATIVE_SHARE` of the best candidate's relevance) are dropped. The score is the
      relevance times `EVIDENCE_FACTOR` for a user part (`ASSISTANT_FACTOR` for an
      assistant part), `PAST_FACTOR` for a ``past`` memory, and `freshness`. The bench
      routes, their rank fusion and the policy's boosts and thresholds play no part.
    - ``2 * depth`` candidates are selected by MMR (with exact quote folding). The
      memories quoting a selected user part join it (`draw_quoting`): at the part's score
      when none of them is ``current``, else each from `RELEVANCE_FLOOR` with its own; a part
      all of whose memories are ``past`` is dropped. What `StandingReader` reads as
      replacing or possibly replacing a selected memory joins it with its score, and
      `recency_order` puts it directly above. A hit whose score is below `RELEVANCE_FLOOR`
      is dropped, whether the query chose it or it joined another (the factors above can
      take a relevance that passed `delivery_floor` below it). The result is cut to
      ``depth`` by `collapse` and the first ``top_k`` are delivered. Scores never increase
      down the list.

    Nothing in the ranking depends on ``top_k`` but the cut, so the hits of a smaller
    ``top_k`` are the first hits of a larger one, and a memory's status is the store's.
    Summary rollups never open an interactive read.

    On a full page missing an asked term, a repeated match can give its slot to
    a current memory holding a matching keyword or category member. This
    lookup has its own relative floor and shares Search's absolute floor.
    Spare places can take another detail the same subject's statement
    matches directly. The leading clue or a sole non-user entity connects the answers.
    When words occur separately, a redundant match can instead give way
    to a hit that connects them in the same ranking (`_joint_matches`).

    On a short page, a complete lexical match across speakers in one
    exchange can fill spare places without changing the other hits.

    A part the query chose in its own right can hold what no memory states, in the
    words around a quote. It never takes a memory's place: when the scope's memories do
    not carry it (`unstated_parts`) and a delivered memory quotes it, it is returned as
    ``riding`` with that memory, which then shows the part instead of its quote. It
    passed every filter a delivered part passes.

    ``early`` parts (what the user's saved Adds say before they are stored,
    ``ingestion/early_parts.py``; the user's own parts only) are filtered as stored parts
    are (`_agent_scope`), and scored by the
    same `relevance`, `kind_factor` and floors, as the newest support. The best of them
    counts toward `delivery_floor`. They take no part in MMR, standing or `collapse`: they
    join the stored hits by score (a stored hit first on a tie) before the ``top_k`` cut,
    and one whose id a stored hit has is dropped.

    An ``as_of`` read ranks the same way over what it may show at its instant t, with
    statuses read at t. A ``world`` read shows the memories that held at t (each held
    then, so it is ``past`` only when a memory that also held then replaced it) and the
    parts said by t (`said_by`); a ``knowledge`` read shows the versions the store had
    recorded by t, and no part.

    Args:
        root: The read pin's snapshot.
        query: Frozen QueryBundleV1 retrieval fields.
        policy: The released v4 policy.
        allowed_scopes: Frozen exact singleton authorization.
        mode: ``plain``, ``current``, or an ``as_of`` read's ``world`` or ``knowledge``.
        context: The scope's active source holds.
        depth: Hits the ranking is computed to: the server's largest ``top_k``. A larger
            ``top_k`` deepens it.
        cache: Optional same-root corpus cache.
        withdrawn: The scope's withdrawn summary-only memories.
        lexical_only: The keyword fallback of a late query embedding.
        hidden: What an accepted forget of the scope withholds (`Hidden`), as `recall_pure`
            reads it.
        knowledge: A ``knowledge`` read's selected versions, as `recall_pure` reads them.
        early: Parts not stored yet, for a ``plain`` or ``current`` read.

    Returns:
        The locators in delivery order, each delivered memory's status and the delivered
        parts not stored yet.

    Raises:
        QuoteMemError: As `recall_pure`.
    """
    prepared = prepare_recall(root, query, policy, allowed_scopes=allowed_scopes, mode=mode,
                              cache=cache, knowledge=knowledge, lexical_only=lexical_only)
    parameters = policy.parameters
    depth = max(depth, query.top_k)
    # An as-of read reads statuses at its instant; a world read shows only what held then.
    now = query.query_time if query.as_of is None else query.as_of.at
    held_then = mode == "world"
    excluded = {(entry.kind, entry.object_id) for entry in (*query.exclude, *query.session_lru)}
    asks_assistant = recalls_assistant(query.query) or asks_back(query.query)
    asks_user = asks_own(query.query)
    reading = _scope_reading(root, prepared, context, cache, hidden=hidden,
                             asks_assistant=asks_assistant, now=now, held=held_then,
                             own=knowledge is None, kept=(
                                 knowledge is None and hidden is None and query.as_of is None))
    memories, evidence, sources = reading.memories, reading.evidence, reading.sources
    scope = reading.scope
    allowed, quotes, stated = scope.allowed, scope.quotes, scope.stated
    said, readings = scope.said, scope.readings
    standings = reading.at(now)
    store, before = standings.store, standings.before
    factual = reading.factual
    echo = _echoes(query.query, (*memories, *evidence), sources, query.carried)
    summary = summary_read(query.query)
    candidates = [document for document in (allowed if summary else stated)
                  if document.key not in excluded and document.key not in echo
                  and (document.key in reading.ordinary or document.key[1] not in withdrawn)
                  and (asks_user or document.key[0] == "memory" or document.key in factual)]
    possible: dict[_Key, set[str]] = {}
    lookup: set[_Key] = set()
    decided: dict[_Key, set[str]] = {}
    own_name: frozenset[str] = frozenset()
    # A present-day link has no authority over a historical read. Early
    # evidence also has no stored name binding and keeps its own terms.
    if query.as_of is None:
        possible, lookup, own_name, decided = _possible_terms(
            root, prepared.scope_id, candidates, sources, query.query, standings)
    pending: list[_Document] = []
    if early:
        shown = tuple(_Document(EvidenceDocument(
            row, unit_vector(row.embedding), SparseDocument.of(sparse_terms(row.text))))
            for row in early)
        with_early = {**sources, **{row.object_id: row for row in early}}
        found_early = _agent_scope(memories, shown, with_early, context, asks_assistant, {}, now,
                                   held=held_then, early=frozenset(row.object_id for row in early))
        stating = {document.key for document in found_early.facts}
        echoed = _echoes(query.query, shown, with_early, query.carried)
        # Only the user's own words: an assistant's reply is never shown before it is stored.
        pending = [document for document in (found_early.allowed if summary
                                             else found_early.stated)
                   if document.key not in excluded and document.key not in echoed
                   and (asks_user or document.key in stating)
                   and isinstance(document.value, EvidenceDocument)
                   and document.value.row.role == "user"]
    with localcontext() as decimal_context:
        decimal_context.prec = 40
        scored = {document.key: document for document in (*candidates, *said)}
        query_curve = calibration(root.embedding_space).query
        cosines = _query_cosines(prepared, list(scored.values()), query_curve)
        part_cosines = {document.key[1]: cosines[document.key] for document in said
                        if document.key in cosines}
        weights, unseen = _term_weights(prepared, asked_terms(query.query))
        least = unseen if prepared.vector is not None else _ZERO
        supports, rank, scale = reading.supports, reading.rank, reading.scale
        needed = _name_asked(query.query, weights)
        named = asks_name(query.query) and bool(needed)

        def meaning_of(document: _Document) -> Decimal | None:
            meaning = cosines.get(document.key)
            value = document.value
            if meaning is None or not isinstance(value, MemoryDocument):
                return meaning
            entry = readings.get(document.key)
            for evidence_id in () if entry is None else entry.covered:
                part = part_cosines.get(evidence_id)
                if part is not None:
                    meaning = max(meaning, _quantize(QUOTE_SHARE * part))
            return meaning

        def scored_as(document: _Document, score: Decimal) -> Decimal | None:
            """The final score of a candidate of the given relevance; None when dropped."""
            value = document.value
            if isinstance(value, EvidenceDocument):
                factor = kind_factor(value.row.role, asks_assistant)
                if factor is None:
                    return None
                score *= factor
            elif document.key[1] in before:
                score *= PAST_FACTOR
            return _quantize(score * freshness(Decimal(rank[supports[document.key]]) / scale))

        # A text holding no form of an asked term covers what a text holding nothing covers;
        # equal inputs give equal relevances, so each pair is computed once.
        holders = reading.holding(weights)
        uncovered = coverage(weights, frozenset(), least)
        computed: dict[tuple[Decimal | None, Decimal], Decimal] = {}

        def covered(document: _Document) -> Decimal:
            """The query's `coverage`; full for a memory giving a name that holds every
            other word of a question asking for one (`asks_name`)."""
            value = document.value
            borrowed = decided.get(document.key) or possible.get(document.key)
            # The question calls the user by the name the user gave themself: the user's
            # own memories answer to it, as if they wrote it.
            own = bool(own_name) and isinstance(value, MemoryDocument) and (
                value.snapshot.entity_id == USER)
            if not borrowed and document.key not in holders and not named and not own:
                return uncovered
            terms = reading.terms[document.key]
            if borrowed:
                terms = terms.union(borrowed)
            if own:
                terms = terms.union(own_name)
            if (named and isinstance(value, MemoryDocument)
                    and any(entry.name_kind in GIVEN_KINDS for entry in value.snapshot.naming)
                    and all(any(form in terms for form in word_forms(term)) for term in needed)):
                return _ONE
            # A spelling alone is a lexical lookup. Count that specific name
            # at its actual weight even when many of the user's facts name it.
            return coverage(weights, terms, _ZERO if document.key in lookup else least)

        def relevance_of(document: _Document) -> Decimal:
            share = covered(document)
            # Only a complete lexical match can answer a name lookup on its
            # own. A fact omitting the name keeps its usual semantic score.
            exact = document.key in lookup and share == _ONE
            pair = (None if exact else meaning_of(document), share)
            found = computed.get(pair)
            if found is None:
                found = computed[pair] = relevance(*pair)
            return found

        relevances = {document.key: relevance_of(document) for document in candidates}
        meanings = [None] * len(pending) if prepared.vector is None or not pending else [
            _number(query_curve.inverse(value)) for value in UnitRows(
                [document.vector for document in pending]).cosines(prepared.vector)]
        pending_relevances = {
            document.key: relevance(meaning, coverage(
                weights, frozenset(document.value.sparse.counts), least))
            for document, meaning in zip(pending, meanings, strict=True)}
        floor = delivery_floor(max((*relevances.values(), *pending_relevances.values()),
                                   default=_ZERO))
        pool: list[_Scored] = []
        for document in candidates:
            score = relevances[document.key]
            final = None if score < floor else scored_as(document, score)
            if final is not None:
                pool.append(_Scored(document, final))
        pool.sort(key=lambda member: (-member.final, *member.document.tie))
        pool = pool[:parameters.candidate_pool_limit]

        def fold(member: _Scored) -> frozenset[str]:
            document = member.document.value
            return folded_evidence(
                document.snapshot, sources=sources, speakers={},
                scope_kind=prepared.scope_kind, scope_id=prepared.scope_id, now=query.query_time,
            ) if (parameters.evidence_folding == "exact_whole_part"
                  and isinstance(document, MemoryDocument)) else frozenset()

        selected = _select(
            pool, 2 * depth, _number(parameters.mmr_lambda),
            [document.vector for document in (*memories, *evidence) if document.key in excluded],
            fold,
        )

        def hit_of(key: str) -> AgentHit:
            """A memory's hit: a stated one's from ``store``, a summary-only one's from its
            reading (a summary read's candidates include those, `store` does not)."""
            return store.get(key) or _at(readings[("memory", key)], now, held=held_then)

        def statuses(keys: Iterable[str], known: Standing | None = None) -> Standing:
            """Each memory's status and replacers from `StandingReader.read`."""
            asked_keys = [key for key in dict.fromkeys(keys)
                          if known is None or key not in known.status]
            read = standings.read([hit_of(key) for key in asked_keys])
            if known is None:
                return read
            return Standing({**known.status, **read.status},
                            {**known.replacers, **read.replacers})

        # The memories quoting a delivered user part come with it (`draw_quoting`).
        chosen = {member.document.key[1] for member in selected}
        open_memories = {document.key[1]: document for document in candidates
                         if document.key[0] == "memory"}
        delivered_parts = [(member.document.key[1], member.final) for member in selected
                           if isinstance(value := member.document.value, EvidenceDocument)
                           and value.row.role == "user"]
        quoting: dict[str, list[str]] = {}
        for part, _score in delivered_parts:
            keys = [key for key in reading.quoting.get(part, ()) if key in open_memories]
            if keys:
                quoting[part] = keys
        found = statuses([*(member.document.key[1] for member in selected
                            if member.document.key[0] == "memory"),
                          *(key for part, _score in delivered_parts
                            for key in quoting.get(part, ()))])
        drawn = draw_quoting(delivered_parts, quoting, found.status, {
            key: relevances[document.key] for key, document in open_memories.items()}, chosen)
        added: list[_Scored] = []
        for key, given in drawn.memories:
            document = open_memories[key]
            final = scored_as(document, relevances[document.key]) if given is None else given
            if final is not None:
                chosen.add(key)
                added.append(_Scored(document, final))
        selected = [*(member for member in selected
                      if member.document.key[1] not in drawn.dropped), *added]
        # A selected memory's replacement (a memory, or a user part when no memory
        # replaces it) is delivered with it, directly above it (`recency_order`), with its
        # score, though the query alone would not have ranked it so high.
        joinable = reading.joinable
        joined: list[_Scored] = []
        for member in selected:
            for key in found.replacers.get(member.document.key[1], ()):
                document = joinable.get(key)
                if document is not None and key not in chosen and document.key not in excluded:
                    chosen.add(key)
                    joined.append(_Scored(document, member.final))
        if joined:
            selected = [*selected, *joined]
            found = statuses((member.document.key[1] for member in joined
                              if member.document.key[0] == "memory"), found)
        members = {member.document.value.row.object_id: member for member in selected}
        hits = [replace(hit_of(member.document.key[1]), final=member.final)
                if member.document.key[0] == "memory"
                else _agent_hit(member.document, member.final, sources, query.query_time, quotes)
                for member in selected]
        order = recency_order(hits, found.replacers, statements_first=not asks_assistant)
        # No hit is delivered below the floor: not one the query chose whose factors took it
        # there (a past memory, a part), nor one that joined such a hit at its score.
        order = [hit for hit in order if hit.final >= RELEVANCE_FLOOR]
        ranked, versions = separate_hits(
            order, len(order) if not (asks_assistant or summary) else depth)
        page = ranked[:depth]
        full = len(page) == depth
        spare = not (pending or full or asks_assistant or summary)
        direct = partial(_matching_statements, open_memories, holders, possible, before)
        if not (asks_assistant or summary) and (full or (
                spare and page and len(weights) >= 3
                and not any(("memory", hit.key) in possible for hit in page))):
            # Score missing details independently of the best match within
            # the same authorized and forget-filtered candidate set.
            slots, missing = _missing_details(page, members, found, reading.terms, weights, depth)
            if slots and missing:
                if full:
                    linked = _detail_links(
                        open_memories, missing, possible, before, page[-1].anchor)
                else:
                    first = members[page[0].key].document.value
                    assert isinstance(first, MemoryDocument)
                    linked = _other_details(first, direct(), missing, weights, relevances)
                if linked:
                    found = statuses(linked, found)
                    current = [open_memories[key] for key in linked
                               if _current_detail(hit_of(key), found)]
                    minimum = delivery_floor(max((relevances[doc.key] for doc in current),
                                                 default=_ZERO))
                    choices: list[_Scored] = []
                    for doc in current:
                        score = relevances[doc.key]
                        final = None if score < minimum else scored_as(doc, score)
                        if final is not None and final >= RELEVANCE_FLOOR:
                            choices.append(_Scored(doc, final))
                    page = _complete_page(page, depth, slots, choices, linked, members, hit_of)
            if full and page == ranked[:depth]:
                page = _joint_matches(ranked, depth, members, found, reading.terms, weights,
                                      possible)
        if spare and len(weights) >= 2 and not prepared.participant_read:
            def can_quote(row: SourceRowV2) -> bool:
                key = ("evidence", row.object_id)
                if row.role == MESSAGE_ROLE_USER:
                    return key in relevances
                return key in scope.participants and key not in excluded and key not in echo

            groups = _conversation_matches(query.query, direct(), sources, can_quote)
            placed_keys = {hit.key for hit in page}
            for group in sorted(groups, key=lambda keys: (-max(
                    relevances[("memory", key)] for key in keys), min(keys))):
                if not placed_keys < group or len(group) > depth:
                    continue
                found = statuses(group, found)
                answers = [hit_of(key) for key in group]
                if len({hit.anchor for hit in answers}) < 2 or not all(
                        _current_detail(hit, found) for hit in answers):
                    continue
                # The full lexical match belongs to the exchange as a whole.
                additions: list[AgentHit] = []
                for key in sorted(group - placed_keys, key=lambda k: (
                        -relevances[("memory", k)], *open_memories[k].tie)):
                    doc = open_memories[key]
                    score = scored_as(doc, relevance(_ZERO, _ONE))
                    if score is not None and score >= RELEVANCE_FLOOR:
                        additions.append(replace(hit_of(key), final=score))
                        members[key] = _Scored(doc, score)
                combined = collapse([*page, *additions], depth)
                if combined[:len(page)] == page:
                    page = combined
                    break
        listed = non_increasing(
            page, lambda hit: hit.final,
            lambda hit, value: replace(hit, final=value))
        early_hits: list[tuple[Decimal, EvidenceDocument]] = []
        stored_keys = {hit.key for hit in listed}
        for document in pending:
            value = document.value
            assert isinstance(value, EvidenceDocument)
            score = pending_relevances[document.key]
            factor = kind_factor(value.row.role, asks_assistant)
            if score < floor or factor is None or value.row.object_id in stored_keys:
                continue
            final = _quantize(score * factor * freshness(_ONE))
            if final >= RELEVANCE_FLOOR:
                early_hits.append((final, value))
        early_hits.sort(key=lambda item: (-item[0], item[1].row.object_id))
    delivered: list[AgentHit] = []
    shown_early: list[EarlyHit] = []
    position, cursor = 0, 0
    while position < query.top_k and (listed or cursor < len(early_hits)):
        position += 1
        if cursor < len(early_hits) and (not listed or early_hits[cursor][0] > listed[0].final):
            final, value = early_hits[cursor]
            cursor += 1
            shown_early.append(EarlyHit(value.row, position, float(final)))
        else:
            delivered.append(listed.pop(0))
    # Distinct versions fill the places left after all main and early hits.
    if position < query.top_k and versions:
        ceiling = min(delivered[-1].final if delivered else _ONE,
                      early_hits[-1][0] if early_hits else _ONE)
        extra = [hit for hit in versions if hit.key not in stored_keys]
        for hit in extra[:query.top_k - position]:
            ceiling = min(ceiling, hit.final)
            delivered.append(replace(hit, final=ceiling))
    returned: list[ReturnedItemV1] = []
    for position, hit in enumerate(delivered, 1):
        value = members[hit.key].document.value
        if isinstance(value, MemoryDocument):
            returned.append(ReturnedMemoryV1(
                kind="memory", object_id=value.row.object_id,
                revision_id=value.row.current_revision_id, content_hash=value.row.content_hash,
                rank=position, score=float(hit.final)))
        else:
            returned.append(ReturnedEvidenceV1(
                kind="evidence", object_id=value.row.object_id,
                content_hash=value.row.content_hash, rank=position, score=float(hit.final)))
    riding: list[tuple[ReturnedEvidenceV1, str]] = []
    if delivered and not (asks_assistant or summary):
        # Read from the whole ranking, never from the cut: a part with a place of its own
        # at the largest ``top_k`` rides with no memory at a smaller one.
        placed = {hit.key for hit in page}
        waiting = {hit.key: hit for hit in ranked if hit.key not in placed}
        open_parts = unstated_parts(waiting.values(), lambda part: (
            quote for key in reading.quoting.get(part, ()) if key in store
            for quote in store[key].quotes))
        for hit in delivered:
            for evidence_id in dict.fromkeys(quote[0] for quote in hit.quotes):
                value = members[evidence_id].document.value if evidence_id in open_parts else None
                if isinstance(value, EvidenceDocument) and all(
                        evidence_id != item.object_id for item, _ in riding):
                    riding.append((ReturnedEvidenceV1(
                        kind="evidence", object_id=evidence_id,
                        content_hash=value.row.content_hash,
                        rank=len(returned) + len(riding) + 1,
                        score=min(float(waiting[evidence_id].final), returned[-1].score),
                    ), hit.key))
    return InteractiveRanking(tuple(returned), {
        hit.key: found.status[hit.key] for hit in delivered if hit.key in found.status},
        tuple(shown_early), frozenset(key[1] for key in possible), tuple(riding))


def _query_cosines(
    prepared: PreparedRecall, documents: Sequence[_Document], curve: Curve,
) -> dict[_Key, Decimal]:
    """Query cosines in reference units, before weighting quotes."""
    if prepared.vector is None or not documents:
        return {}
    found: dict[_Key, Decimal] = {}
    for channel, vectors in (("memory", prepared.memory_vectors),
                             ("evidence", prepared.evidence_vectors)):
        scored = [document for document in documents
                  if document.key[0] == channel and document.value.vector is not None]
        if not scored:
            continue
        values = None if vectors is None else vectors.cosines(
            [document.value for document in scored], prepared.vector)
        if values is None:
            values = UnitRows([document.vector for document in scored]).cosines(prepared.vector)
        found.update((document.key, _number(curve.inverse(value)))
                     for document, value in zip(scored, values, strict=True))
    return found


_HAN_CHAR = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


_NAME_ASKING = frozenset({"name", "names", "named", "called"})
"""The words a question asks for a name with (`asks_name`), no word a memory giving the name
must hold."""


def _name_asked(query: str, weights: Mapping[str, Decimal]) -> frozenset[str]:
    """The words a memory giving a name holds to answer a question asking for one in full
    (`asks_name`): every asked word (``weights``), or, for a Chinese question, its Latin
    words and the ties of its person and animal words ("cat" of a question for the name of
    the user's cat), when nothing else is left of it once its asking, user and possessive
    words go (`name_question_rest`); empty when something else is. The words asking for the
    name (`_NAME_ASKING`) are no asked word here."""
    if not _HAN_CHAR.search(query):
        # "What is the user's parrot called?" asks "called" for the name it wants: a
        # memory giving the name "is named Mango" need not hold it.
        return frozenset(term for term in weights if term not in _NAME_ASKING)
    if _HAN_CHAR.search(without_ties(name_question_rest(query))):
        return frozenset()
    return frozenset(term for term in weights if term.isascii()) | named_ties(query)


def _term_weights(
    prepared: PreparedRecall, asked: frozenset[str],
) -> tuple[dict[str, Decimal], Decimal]:
    """Each asked term stem with its inverse document frequency over the scope's memories
    and Evidence parts (`coverage`), its `word_forms` counted together, and the frequency of
    a term the scope never holds, which weighs most: a text holding only the query's common
    words covers little."""
    memory, evidence = prepared.memory_statistics, prepared.evidence_statistics
    count = Decimal(memory.count + evidence.count)
    weights: dict[str, Decimal] = {}

    def idf(df: int) -> Decimal:
        return _quantize((_ONE + (count - df + Decimal("0.5")) / (df + Decimal("0.5"))).ln())

    for term in sorted(asked):
        weights[term] = idf(min(memory.count + evidence.count, sum(
            memory.frequencies.get(form, 0) + evidence.frequencies.get(form, 0)
            for form in word_forms(term))))
    return weights, idf(0)


def _support(document: _Document, sources: Mapping[str, SourceRowV2]) -> int:
    """The newest commit supporting a candidate: a memory's newest quoted part's ingest
    commit (its own commit without one), a part's own."""
    value = document.value
    if isinstance(value, EvidenceDocument):
        return value.row.ingested_commit_seq
    return max((row.ingested_commit_seq for span in value.snapshot.quote_spans
                if (row := sources.get(span.evidence_id)) is not None),
               default=value.row.commit_seq)


@dataclass(frozen=True, slots=True)
class _HitEntry:
    """A scope member's query-independent reading, kept for the root's later Searches.

    Attributes:
        value: The document read (identity-checked, so a reused id never aliases).
        hit: Its `AgentHit` at score 0, ``current`` from its lifecycle alone.
        valid_to: A state memory's validity end, applied at each query time.
        terms: Its words and those in its quotes.
        covered: The parts a memory quotes `QUOTE_COVER` of or more (`relevance`).
    """

    value: MemoryDocument | EvidenceDocument
    hit: AgentHit
    valid_to: int | None
    covered: tuple[str, ...]
    terms: frozenset[str]


def _scope_hits(
    cache: SnapshotRecallCache | None, scope_id: str,
) -> dict[object, object]:
    """The kept readings of one root's scope (`SnapshotRecallCache.readings`); a fresh dict
    without a recall cache."""
    return {} if cache is None else cache.readings(scope_id)


def _member(
    document: _Document, sources: Mapping[str, SourceRowV2], quotes: Mapping[_Key, list[str]],
    kept: dict[object, object],
) -> _HitEntry:
    """A scope member's reading, built once per root (`_HitEntry`)."""
    value = document.value
    shared = kept.get(type(value))
    if isinstance(shared, dict):
        kept = cast(dict[object, object], shared)
    entry = kept.get(id(value))
    if isinstance(entry, _HitEntry) and entry.value is value:
        return entry
    hit = _agent_hit(document, _ZERO, sources, None, quotes)
    valid_to: int | None = None
    covered: tuple[str, ...] = ()
    if isinstance(value, MemoryDocument):
        if hit.state:
            valid_to = value.snapshot.valid_to
        spans = _spans(value)
        covered = tuple(evidence_id for evidence_id in dict.fromkeys(span[0] for span in spans)
                        if (row := sources.get(evidence_id)) is not None and quoted_share(
                            (evidence_id, row.byte_start, row.byte_end), spans) >= QUOTE_COVER)
    made = _HitEntry(value, hit, valid_to, covered, _terms(document, quotes))
    kept[id(value)] = made
    return made


def _at(entry: _HitEntry, query_time: int, *, held: bool = False) -> AgentHit:
    """A kept reading at a query time: a state whose validity ended is no longer current.

    With ``held`` the memory held at that time (a ``world`` read shows only such memories),
    so it is current whatever its lifecycle is now.
    """
    if held:
        return entry.hit if entry.hit.current else replace(entry.hit, current=True)
    if entry.valid_to is not None and entry.valid_to <= query_time and entry.hit.current:
        return replace(entry.hit, current=False)
    return entry.hit


_SCOPE_READINGS: Final = "agent-scope-readings"
"""The key of a scope's `_ScopeReading` table among its kept readings
(`SnapshotRecallCache.readings`): each reading, or the build of it in flight."""
MAX_SCOPE_READINGS: Final = 4
"""Scope readings kept per root and scope: one per forget context and assistant read."""
MAX_STANDINGS: Final = 4
"""Standings kept per scope reading: one per set of ended validities."""
PREFETCH_BATCH: Final = 32
"""Memories scored together against one tail of a scope reading's rows."""
_READINGS_LOCK: Final = threading.Lock()


class _Standings:
    """The scope's memories at one set of ended validities, and every status read there.

    A memory's status depends on the scope alone (`StandingReader`), so each one read is kept for
    the later Searches of the root. The reader compares a state memory only with the rows
    within its reach (`_ScopeReading.reach`): a ``past`` one (`ended`) with every newer
    state memory, a live one with every newer user part stating a change (`AgentHit.cue`),
    whose cosine with it reaches `CORRECTION_COSINE`, with that cosine. `StandingReader` compares
    a past memory only with newer state memories and a live one only with newer such parts
    no memory quotes, and every other such row is below the threshold, so each status and
    replacer is the one a reader comparing every row reads.

    Attributes:
        store: Each stated memory's `AgentHit` at these validities.
        before: The memories of ``store`` that are ``past`` (`ended`).
    """

    __slots__ = ("_known", "_reader", "_reading", "before", "store")

    def __init__(self, reading: _ScopeReading, store: dict[str, AgentHit]) -> None:
        self.store = store
        self.before = ended(store.values())
        self._reading = reading
        self._reader = StandingReader(list(store.values()), reading.parts, self._similar,
                                      self._reach, correction_cosine=reading.correction_cosine)
        self._known: dict[str, tuple[Status, tuple[str, ...] | None]] = {}

    def _past(self, hit: AgentHit) -> bool:
        """Whether a memory is ``past`` at these validities: compared with state memories."""
        return not hit.current or hit.key in self.before

    def _reach(self, hit: AgentHit) -> Collection[str]:
        return self._reading.reach(hit, past=self._past(hit))

    def _similar(self, first: AgentHit, others: Sequence[AgentHit]) -> Sequence[float]:
        return self._reading.similar(first, others, past=self._past(first))

    def read(self, asked: Sequence[AgentHit]) -> Standing:
        """The status and replacers of each asked memory (`StandingReader`), each read once.

        Every hit asked about must be this scope's own at these validities.
        """
        with self._reading.lock:
            fresh = list({hit.key: hit for hit in asked
                          if hit.kind == "memory" and hit.key not in self._known}.values())
            if fresh:
                for past in (True, False):
                    self._reading.prefetch([hit for hit in fresh if hit.state
                                            and self._past(hit) is past], past=past)
                read = self._reader.read(fresh)
                for hit in fresh:
                    self._known[hit.key] = (read.status[hit.key], read.replacers.get(hit.key))
            status: dict[str, Status] = {}
            replacers: dict[str, tuple[str, ...]] = {}
            for hit in asked:
                if hit.kind != "memory" or hit.key in status:
                    continue
                status[hit.key], found = self._known[hit.key]
                if found is not None:
                    replacers[hit.key] = found
        return Standing(status, replacers)


class _ScopeReading:
    """What the interactive ranking reads from one scope that no query changes.

    It is a function of the scope's documents (held, so their ids stay theirs), its forget
    context and whether assistant parts are read (`_agent_scope`); `_scope_reading` keeps it
    with the root's recall cache under exactly those inputs; a listing reads its statuses
    through one of its own scope (`_read_listing`). The store's statuses depend
    besides only on which validities ended by the read's time (`at`). The next root, and
    `SnapshotRecallCache.drop` and ``clear``, discard every reading of a scope, so an Add, a
    forget or an erasure is read afresh and nothing derived from an erased text outlives it.

    Attributes:
        memories: The scope's memory documents the read may rank.
        evidence: Its Evidence documents and forget remainders.
        sources: Each part's source row, a remainder's as it shows.
        scope: The agent scope (`_agent_scope`).
        ordinary: The allowed documents that are not summary-only memories.
        factual: Those less the user parts that state no fact.
        held: The stated memories by id.
        joinable: What may join a selected memory as its replacement, by id.
        supports: Each allowed document's support (`_support`).
        rank: Each support's place among the allowed supports.
        scale: The largest such place, at least 1.
        parts: The stated user parts' hits, as `StandingReader` reads them.
        quoting: The stated memories quoting each part, in the store's order.
        lock: Held while statuses are read: a reading serves concurrent Searches.
    """

    __slots__ = (
        "_ends", "_held", "_lines", "_reached", "_rows", "_standings", "_terms", "_vectors",
        "evidence", "factual", "held", "joinable", "lock", "memories", "ordinary", "parts",
        "correction_cosine", "quoting", "rank", "scale", "scope", "sources", "supports",
    )

    def __init__(
        self, scope: _AgentScope, memories: tuple[_Document, ...],
        evidence: tuple[_Document, ...], sources: dict[str, SourceRowV2], *, now: int,
        held: bool,
    ) -> None:
        """Index an agent scope read once (`_search_reading`, `_read_listing`)."""
        self.memories = memories
        self.evidence = evidence
        self.correction_cosine = calibration(
            memories[0].space if memories else "").topic(CORRECTION_COSINE)
        self.sources = sources
        self.scope = scope
        self.lock = threading.Lock()
        self._held = held
        self.ordinary = frozenset(document.key for document in scope.stated)
        self.factual = frozenset(document.key for document in scope.facts)
        self.held = {document.key[1]: document for document in scope.stated
                     if document.key[0] == "memory"}
        self.joinable = {**{document.key[1]: document for document in scope.said},
                         **self.held}
        self.supports = {
            doc.key: entry.hit.support if (entry := scope.readings.get(doc.key)) is not None
            else _support(doc, sources) for doc in scope.allowed
        }
        commits = sorted(set(self.supports.values()))
        self.rank = {commit: index for index, commit in enumerate(commits)}
        self.scale = Decimal(max(1, len(commits) - 1))
        readings = scope.readings
        self.parts = [readings[document.key].hit for document in scope.said]
        self._vectors = {document.key[1]: document.value.vector for document in scope.facts
                         if document.value.vector is not None}
        store = scope.store
        # By ascending support, `StandingReader` compares a past memory with newer
        # state memories and a live one with newer user parts stating a change.
        members = sorted((hit for hit in (*store.values(), *self.parts)
                          if hit.key in self._vectors), key=lambda hit: hit.support)
        self._lines = {past: ([hit.key for hit in line], [hit.support for hit in line])
                       for past, line in ((True, [hit for hit in members if hit.state]),
                                          (False, [hit for hit in members if hit.cue]))}
        self._rows: dict[bool, UnitRows] = {}
        self._reached: dict[bool, dict[str, dict[str, float]]] = {True: {}, False: {}}
        quoting: dict[str, list[str]] = {}
        for hit in store.values():
            for evidence_id in dict.fromkeys(quote[0] for quote in hit.quotes):
                quoting.setdefault(evidence_id, []).append(hit.key)
        self.quoting = quoting
        self._terms: dict[_Key, frozenset[str]] | None = None
        self._ends = sorted(entry.valid_to for entry in readings.values()
                            if entry.valid_to is not None and entry.hit.current)
        self._standings = {self._bucket(now): _Standings(self, store)}

    @property
    def terms(self) -> Mapping[_Key, frozenset[str]]:
        """Each allowed document's terms (`_terms`), read at the first Search asking them."""
        found = self._terms
        if found is None:
            quotes = self.scope.quotes
            readings = self.scope.readings
            found = self._terms = {
                doc.key: entry.terms if (entry := readings.get(doc.key)) is not None
                else _terms(doc, quotes) for doc in self.scope.allowed
            }
        return found

    def holding(self, weights: Mapping[str, Decimal]) -> frozenset[_Key]:
        """The allowed documents holding a form (`word_forms`) of an asked term stem."""
        forms = {form for stem in weights for form in word_forms(stem)}
        if not forms:
            return frozenset()
        return frozenset(key for key, terms in self.terms.items() if not forms.isdisjoint(terms))

    def _bucket(self, now: int) -> int:
        """How many validities ended by ``now``: equal counts end the same memories."""
        return -1 if self._held else bisect.bisect_right(self._ends, now)

    def at(self, now: int) -> _Standings:
        """The scope's memories at a read's time (`_at`) and their statuses."""
        bucket = self._bucket(now)
        with self.lock:
            found = self._standings.get(bucket)
            if found is None:
                readings = self.scope.readings
                store = {document.key[1]: _at(readings[document.key], now, held=self._held)
                         for document in self.scope.stated if document.key[0] == "memory"}
                found = _Standings(self, store)
                while len(self._standings) >= MAX_STANDINGS:
                    del self._standings[next(iter(self._standings))]
                self._standings[bucket] = found
        return found

    def _stacked(self, past: bool) -> UnitRows:
        """The rows `prefetch` scores a past (or live) memory against, stacked once (under
        ``lock``)."""
        rows = self._rows.get(past)
        if rows is None:
            rows = self._rows[past] = UnitRows([self._vectors[key]
                                                for key in self._lines[past][0]])
        return rows

    def warm(self, now: int) -> None:
        """Read now what the first Search of the root reads from the whole scope: the
        terms, the standings at ``now`` and the stacked rows (`warm_recall`)."""
        _ = self.terms
        self.at(now)
        with self.lock:
            self._stacked(True)
            self._stacked(False)

    def prefetch(self, asked: Sequence[AgentHit], *, past: bool) -> None:
        """Read the reach of each asked past (or live) memory not read yet (under ``lock``).

        The memories are scored by ascending support in batches of `PREFETCH_BATCH`, each
        against the rows newer than its oldest member only (`UnitRows.tail`).
        """
        reached = self._reached[past]
        wanted = sorted({hit.key: hit for hit in asked if hit.key not in reached
                         and hit.key in self._vectors}.values(), key=lambda hit: hit.support)
        if not wanted:
            return
        keys, supports = self._lines[past]
        rows = self._stacked(past)
        for low in range(0, len(wanted), PREFETCH_BATCH):
            batch = wanted[low:low + PREFETCH_BATCH]
            start = bisect.bisect_right(supports, batch[0].support)
            if start == len(keys):
                reached.update((hit.key, {}) for hit in batch)
                continue
            found = rows.tail(start).reaching(
                [self._vectors[hit.key] for hit in batch], self.correction_cosine)
            for hit, scores in zip(batch, found, strict=True):
                reached[hit.key] = {keys[start + place]: score
                                    for place, score in scores.items()}

    def reach(self, hit: AgentHit, *, past: bool) -> Collection[str]:
        """The rows newer than a prefetched past (or live) memory whose cosine with it
        reaches `CORRECTION_COSINE`, with perhaps some older ones (`StandingReader` reads
        only the newer)."""
        return self._reached[past].get(hit.key, {}).keys()

    def similar(self, first: AgentHit, others: Sequence[AgentHit], *,
                past: bool) -> Sequence[float]:
        """Each row's cosine with ``first`` within its reach, 0 for every other (`Cosines`)."""
        known = self._reached[past].get(first.key, {})
        return [known.get(other.key, 0.0) for other in others]


def _search_reading(
    root: RecallSnapshot, prepared: PreparedRecall, context: AgentContext,
    members: dict[object, object], hidden: Hidden | None, *, asks_assistant: bool,
    now: int, held: bool,
) -> _ScopeReading:
    """A Search's `_ScopeReading`: the scope read once by the population and forget rules
    of `recall_interactive`."""
    memories = _shown(prepared.memories, hidden)
    # A part a complete forget withheld bytes of ranks by its remainder alone, and shows
    # its readable bytes alone (``core.forget_remainder``).
    evidence = _shown((*prepared.evidence, *prepared.remainders), hidden)
    received = {row.object_id: row for row in root.source_corpus(prepared.scope_id)}
    sources = dict(received)
    sources.update((document.row.object_id, document.row) for document in prepared.remainders)
    scope = _agent_scope(memories, evidence, sources, context, asks_assistant, members, now,
                         held=held, received=received)
    return _ScopeReading(scope, memories, evidence, sources, now=now, held=held)


def context_identity(context: AgentContext) -> tuple[object, ...]:
    """Cache only within one privacy epoch and one projection of raw replies."""
    return privacy_epoch.current(), context.replies, context.retaught


def _reading_identity(
    prepared: PreparedRecall, context: AgentContext, asks_assistant: bool,
    hidden: Hidden | None = None,
) -> tuple[object, ...] | None:
    """The inputs a `_ScopeReading` is a function of, compared by value (the forget context's:
    `context_identity`); None when one of them cannot be. ``hidden`` is compared by what it
    leaves out of these documents now, so one that comes to hide or show any of them is never
    answered by a reading made before."""
    forgets = context_identity(context)
    return (
        asks_assistant, forgets, tuple(map(id, prepared.memories)),
        tuple(map(id, prepared.evidence)), tuple(map(id, prepared.remainders)),
        frozenset[str]() if hidden is None else frozenset(
            document.row.object_id for document in (
                *prepared.memories, *prepared.evidence, *prepared.remainders)
            if hidden(document)))


def _scope_reading(
    root: RecallSnapshot, prepared: PreparedRecall, context: AgentContext,
    cache: SnapshotRecallCache | None, *, hidden: Hidden | None, asks_assistant: bool,
    now: int, held: bool, own: bool, kept: bool,
) -> _ScopeReading:
    """The scope's `_ScopeReading`: with ``kept``, the one the root's recall cache keeps
    under its inputs (`_reading_identity`), else a reading of this Search alone.

    ``own`` says the documents are the root's own (not a knowledge read's), so the members'
    readings kept with the cache are theirs. One Search builds a kept reading (single
    flight): the others asking for it meanwhile wait for it, so concurrent Searches of a new
    root pay for it once. A failed build keeps nothing, and each waiter then asks again.
    """
    members = _scope_hits(cache, prepared.scope_id) if own else {}
    identity = None if cache is None or not kept else _reading_identity(
        prepared, context, asks_assistant, hidden)
    if identity is None:
        return _search_reading(root, prepared, context, members, hidden,
                               asks_assistant=asks_assistant, now=now, held=held)
    while True:
        pending: Future[_ScopeReading] | None = None
        with _READINGS_LOCK:
            table = members.setdefault(_SCOPE_READINGS, {})
            assert isinstance(table, dict)
            readings = cast(dict[tuple[object, ...], _ScopeReading | Future[_ScopeReading]],
                            table)
            found = readings.get(identity)
            if found is None:
                while len(readings) >= MAX_SCOPE_READINGS:
                    del readings[next(iter(readings))]
                found = pending = readings[identity] = Future[_ScopeReading]()
        if not isinstance(found, Future):
            return found
        if pending is None:
            try:
                return found.result()
            except Exception:  # noqa: BLE001 - the builder failed and kept nothing: ask again
                continue
        try:
            made = _search_reading(root, prepared, context, members, hidden,
                                   asks_assistant=asks_assistant, now=now, held=held)
        except BaseException as error:
            with _READINGS_LOCK:
                if readings.get(identity) is pending:
                    del readings[identity]
            pending.set_exception(error)
            raise
        with _READINGS_LOCK:
            if readings.get(identity) is pending:
                readings[identity] = made
        pending.set_result(made)
        return made


def warm_recall(
    root: RecallSnapshot,
    query: RankingQuery,
    policy: RecallPolicySnapshotV4,
    *,
    allowed_scopes: FrozenScopeGrantSetV1,
    mode: MemoryMode,
    cache: SnapshotRecallCache,
    context: AgentContext | None = None,
) -> None:
    """Build what a ranking of the root reads from a scope that no query changes.

    The scope's corpora (`prepare_recall`) and, with ``context``, the kept `_ScopeReading`
    of `recall_interactive` with its terms, its standings at the query's time and its
    stacked rows, exactly as the first Search of the root builds them, in ``cache``: a
    Search of the same root, mode and forget context then finds them there. It ranks
    nothing and calls no provider. ``query`` is a keyword query (``lexical_only``): what is
    built depends only on its root, time and mode, on the forget context and on whether
    the query asks what the assistant said (a warmed reading is for queries that do not).
    An ``as_of`` read keeps no reading, so only its corpora are built.

    Args:
        root: The read pin's snapshot.
        query: A frozen keyword query of the read.
        policy: The released v4 policy.
        allowed_scopes: Frozen exact singleton authorization.
        mode: The read's mode.
        cache: The root's corpus cache, which keeps what is built.
        context: The scope's active source holds, for an
            interactive read with nothing withheld; None builds the corpora alone.

    Raises:
        QuoteMemError: As `prepare_recall`.
    """
    with warming_scope(allowed_scopes.requested_scope.scope_id):
        prepared = prepare_recall(root, query, policy, allowed_scopes=allowed_scopes, mode=mode,
                                  cache=cache, lexical_only=True)
    if context is None or query.as_of is not None:
        return
    now = query.query_time
    _scope_reading(root, prepared, context, cache, hidden=None, asks_assistant=False, now=now,
                   held=False, own=True, kept=True).warm(now)


def _agent_hit(
    document: _Document, final: Decimal, sources: Mapping[str, SourceRowV2],
    query_time: int | None, quotes: Mapping[_Key, list[str]],
) -> AgentHit:
    """One candidate or scope member as `quotemem.core.recall_agent` reads it (``current`` from
    the lifecycle alone without a query time)."""
    value = document.value
    if isinstance(value, EvidenceDocument):
        row = value.row
        return AgentHit(row.object_id, "evidence", final, row.text, role=row.role,
                        support=row.ingested_commit_seq,
                        span=(row.object_id, row.byte_start, row.byte_end),
                        cue=states_change(row.text))
    snapshot = value.snapshot
    state = snapshot.kind == "state"
    ended = (state and query_time is not None and snapshot.valid_to is not None
             and snapshot.valid_to <= query_time)
    said = [text for text, span in zip(quotes.get(document.key, []), snapshot.quote_spans,
                                       strict=True)
            if (row := sources.get(span.evidence_id)) is not None and row.role != "assistant"]
    return AgentHit(
        value.row.object_id, "memory", final, snapshot.statement,
        anchor=snapshot.entity_id, state=state,
        current=value.row.lifecycle_state == "active" and not ended,
        support=_support(document, sources),
        quotes=_spans(value),
        adds=bool(said) and all(adds_value(text) for text in said),
        supersedes=frozenset(link.target_key for link in value.row.links
                             if link.link_type == "supersedes"),
        contradicts=frozenset(link.target_key for link in value.row.links
                              if link.link_type == "contradicts"),
    )


@dataclass(frozen=True, slots=True)
class _Listed:
    """A listing's scope (`_listing_scope`).

    Attributes:
        scope: The agent scope.
        found: A plain read's memories (`listed_memories`).
        memories: Their ranking documents.
        evidence: The readable parts' and the forget remainders' ranking documents.
        sources: Each part's source row, a remainder's as it shows.
    """

    scope: _AgentScope
    found: tuple[MemoryDocument, ...]
    memories: tuple[_Document, ...]
    evidence: tuple[_Document, ...]
    sources: dict[str, SourceRowV2]


def _listing_scope(
    root: RecallSnapshot, cache: SnapshotRecallCache, scope_kind: str, scope_id: str, now: int,
    context: AgentContext, hidden: Hidden | None,
) -> _Listed:
    """The agent scope of a listing (`agent_listing`, `agent_hidden`) and its memories.

    The same row predicates and source remainders apply here and in Search.
    """
    found, readable, _ = listed_memories(root, cache, scope_kind=scope_kind,
                                         scope_id=scope_id, now=now)
    memories = _shown(found, hidden)
    remainders = cache.evidence(scope_id).remainders
    evidence = _shown((*readable, *remainders), hidden)
    received = {row.object_id: row for row in root.source_corpus(scope_id)}
    sources = {**received, **{document.row.object_id: document.row for document in remainders}}
    scope = _agent_scope(memories, evidence, sources, context, False,
                         _scope_hits(cache, scope_id), now, received=received)
    return _Listed(scope, found, memories, evidence, sources)


def agent_hidden(
    root: RecallSnapshot, *, scope_kind: str, scope_id: str, now: int, context: AgentContext,
    cache: SnapshotRecallCache | None = None, hidden: Hidden | None = None,
) -> frozenset[str]:
    """The memories of one scope an agent read never shows: those of a plain read's
    (`listed_memories`) that the forget rules of `agent_listing` and Search drop
    (`_agent_scope`: readable support groups). History and
    Why read each of them as one a forget takes, so no read shows what Search and the
    listing withhold.

    Args:
        root: The read pin's snapshot; the caller authorized the scope.
        scope_kind: The exact scope's kind.
        scope_id: The exact scope's id.
        now: The read's trusted clock.
        context: The scope's active source holds.
        cache: Optional same-root corpus cache.

    Returns:
        The hidden memory ids.
    """
    cache = SnapshotRecallCache(root) if cache is None else cache
    listed = _listing_scope(root, cache, scope_kind, scope_id, now, context, hidden)
    shown = {document.key[1] for document in listed.scope.allowed
             if isinstance(document.value, MemoryDocument)}
    return frozenset(document.memory_id for document in listed.found
                     if document.memory_id not in shown)


@dataclass(frozen=True, slots=True)
class ListedMemory:
    """One memory an agent listing shows, with the status Search's ``Status:`` line gives it."""

    document: MemoryDocument
    status: Status


def agent_listing(
    root: RecallSnapshot,
    *,
    scope_kind: str,
    scope_id: str,
    now: int,
    context: AgentContext,
    cache: SnapshotRecallCache | None = None,
    withdrawn: Collection[str] = (),
    replacers: dict[str, tuple[str, ...]] | None = None,
    hidden: Hidden | None = None,
    hiding_key: tuple[object, ...] | None = None,
) -> tuple[ListedMemory, ...]:
    """Every memory of one scope an agent may see, each with its status (no ranking).

    Plain reads use the same support and timed hold rules as `recall_interactive`
    (`_agent_scope`). Each memory's status is read from the same scope as Search reads
    it (`StandingReader` over the stated memories and the user parts that state a fact),
    so it is the ``Status:`` line a Search delivering the memory shows.

    `StandingReader` compares a memory's vector only with newer state memories (when it is
    ``past``) or with newer user parts that state a change (when it is live), and decides
    by `CORRECTION_COSINE` alone. So the statuses are read as Search reads them
    (`_ScopeReading`): each batch of memories takes, in one matrix product, only its
    cosines with the newer such rows that reach the threshold (`UnitRows.reaching`, equal
    to `cosine` value for value), and the reader compares each memory only with those.

    Args:
        root: The read pin's snapshot; the caller authorized the scope.
        scope_kind: The exact scope's kind.
        scope_id: The exact scope's id.
        now: The read's trusted clock.
        context: The scope's active source holds.
        cache: Optional same-root corpus cache.
        withdrawn: The scope's withdrawn summary-only memories.
        replacers: When given, filled with what replaces or may replace each listed
            memory (`Standing.replacers`); None reads the statuses alone.
        hidden: Search's exclusions, applied before reading statuses and links.
        hiding_key: Comparable identity of those exclusions. Without it a filtered read
            cannot be kept.

    Returns:
        The memories, in corpus order.

    A listing read with the root's recall ``cache`` is kept there (`_KeptListing`), under
    its forget context and withdrawn memories, for every later read of the root whose time
    ends the same validities and expires the same parts: each page of the console's memory
    list and its graph share one reading of the whole scope's statuses. The
    next root, and `SnapshotRecallCache.drop` and ``clear``, discard it with the scope's
    other readings.
    """
    identity = None if cache is None else _listing_identity(scope_kind, context, withdrawn)
    if hidden is not None:
        identity = None if hiding_key is None else (scope_kind, hiding_key)
    if cache is None or identity is None:
        listed, found, _ = _read_listing(root, SnapshotRecallCache(root) if cache is None
                                         else cache, scope_kind, scope_id, now, context,
                                         withdrawn, hidden)
    else:
        members = _scope_hits(cache, scope_id)
        with _READINGS_LOCK:
            table = cast(dict[tuple[object, ...], _KeptListing],
                         members.setdefault(_LISTINGS, {}))
            kept = table.get(identity)
            read = None if kept is None else kept.results.get(kept.bucket(now))
        if read is not None:
            listed, found = read
        else:
            listed, found, edges = _read_listing(root, cache, scope_kind, scope_id, now,
                                                 context, withdrawn, hidden)
            with _READINGS_LOCK:
                kept = table.get(identity)
                if kept is None:
                    while len(table) >= MAX_SCOPE_READINGS:
                        del table[next(iter(table))]
                    kept = table[identity] = _KeptListing(edges, {})
                while len(kept.results) >= MAX_STANDINGS:
                    del kept.results[next(iter(kept.results))]
                kept.results[kept.bucket(now)] = (listed, found)
    if replacers is not None:
        replacers.update(found)
    return listed


_LISTINGS: Final = "agent-listings"
"""The key of a scope's kept `agent_listing` reads among its kept readings
(`SnapshotRecallCache.readings`)."""


@dataclass(slots=True)
class _KeptListing:
    """One scope's `agent_listing` at a root under one forget context and withdrawn set,
    per set of ended validities and expired parts.

    Attributes:
        edges: The instants after which a later read could list otherwise, ascending: each
            current state memory's validity end (`_at`) and each part's expiry
            (`listed_memories` reads a part only while it has not expired).
        results: Each read listing and its replacers, by how many edges its time passed.
    """

    edges: list[int]
    results: dict[int, tuple[tuple[ListedMemory, ...], dict[str, tuple[str, ...]]]]

    def bucket(self, now: int) -> int:
        """How many edges ended by ``now``: equal counts list the same memories."""
        return bisect.bisect_right(self.edges, now)


def _listing_identity(scope_kind: str, context: AgentContext, withdrawn: Collection[str],
                      ) -> tuple[object, ...] | None:
    """The inputs of a listing besides its root and time, compared by value (the forget
    context's: `context_identity`); None when one of them cannot be."""
    forgets = context_identity(context)
    return scope_kind, forgets, frozenset(withdrawn)


def _read_listing(
    root: RecallSnapshot, cache: SnapshotRecallCache, scope_kind: str, scope_id: str,
    now: int, context: AgentContext, withdrawn: Collection[str], hidden: Hidden | None,
) -> tuple[tuple[ListedMemory, ...], dict[str, tuple[str, ...]], list[int]]:
    """`agent_listing` read in full: the memories, their replacers and the listing's edges
    (`_KeptListing.edges`).

    The statuses are read as Search reads them (`_ScopeReading`, `_Standings.read`): each
    state memory is compared by vector only with the newer comparable rows, in batches of
    `PREFETCH_BATCH` (`UnitRows.tail`).
    """
    found = _listing_scope(root, cache, scope_kind, scope_id, now, context, hidden)
    scope = found.scope
    edges = sorted({entry.valid_to for entry in scope.readings.values()
                    if entry.valid_to is not None and entry.hit.current} | {
                       row.expires_at for row in root.source_corpus(scope_id)
                       if row.expires_at is not None})
    listed = [(document, value) for document in scope.allowed
              if isinstance(value := document.value, MemoryDocument)
              and (_ordinary(_Scored(document, _ZERO)) or document.key[1] not in withdrawn)]
    asked = [scope.store.get(document.key[1]) or _at(scope.readings[document.key], now)
             for document, _ in listed]
    reading = _ScopeReading(scope, found.memories, found.evidence, found.sources, now=now,
                            held=False)
    read = reading.at(now).read(asked)
    return tuple(ListedMemory(value, read.status[document.key[1]])
                 for document, value in listed), dict(read.replacers), edges
