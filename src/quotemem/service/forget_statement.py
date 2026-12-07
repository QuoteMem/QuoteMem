"""Forget by statement on the single Writer: Search, the judge's pick, one forget per target.

Extraction can store one statement as several memories, so forgetting one memory id
can leave the rest of the statement current. ``StatementForget`` forgets a statement:

``prepare``
    1. Searches the statement in the user's scope with the runtime's own Search, at
       ``top_k`` = ``MAX_FORGET_CANDIDATES``, exactly as a client Search runs.
    2. Its candidates are the memory hits whose memory is current (``p_mem``) in the scope,
       in rank order, each read by its current statement under the Writer mutex.
    3. The product's judge picks the targets (`quotemem.core.forget_pick`, prompt
       ``memory-forget-pick-v2``); every vote is a call outside every lock.
    4. The plan names each target's exact head, each candidate's head, the scope's
       ``erase_epoch`` and an expiry ``INTENT_TTL_MS`` away, under the workspace's keyed
       ``forget-statement-plan`` binding. Preparing writes nothing; the Search records
       its own delivery row, as every Search does.

``confirm``
    Checks the binding, then forgets the targets in plan order, each through the
    forget (``ForgetOwner``: prepare, then admit, delete, scan and release) bound to the plan's
    head. The first confirmation also requires the scope unchanged since the plan: the same
    ``erase_epoch`` and every candidate at its planned head, else ``operation_conflict``
    (prepare again). Each target's forget is atomic; the statement is not. A repeated
    confirmation resumes: a target already gone is ``forgotten_earlier``, one whose
    head moved is ``changed`` and is left alone, the rest are forgotten. A head moved
    only by privacy requotes stating the same thing (an earlier target's privacy
    compensation: readable support, keywords) still states what the plan bound: that
    target is forgotten at its new head. Expiry refuses
    a confirmation that still has a target to forget (``intent_expired``); one with
    every target gone answers again. Forget itself calls no provider.

A workspace whose released extraction policy freezes ``explicit-request-v2`` (the ``agent``
Add mode) forgets completely: after a confirmation, and after an in-chat
forget, every memory a forget left without readable support is forgotten too
(`StatementForget._cascade`), and the in-chat forget also takes the memories recording its
requests, the other memories stating the fact, and withholds the sentences restating it
(`StatementForget.chat_forget`).

Such a workspace also prepares completely (`StatementForget._prepare_complete`):

- the candidates are Search's memory hits and, by one embedding call of the statement, the
  current memories nearest it (``DENSE_MEMORIES`` of them at cosine ``DENSE_FLOOR`` or more),
  so a Chinese request finds an English statement; every memory the judge decides states
  the statement or part of it is a target, and so is the record of an earlier request;
- a target the judge picked whose clause carrying the claim names another person or animal,
  or states the opposite claim, is no target (`quotemem.core.forget_match`); one that bundles a
  clause the judge finds unrelated with one that states the statement is a target all the
  same (its words state the fact) and is reported as ``bundled``;
- every readable sentence of the user's Evidence sharing terms with the statement or with
  what a target says or quotes, and the sentences of the Evidence parts near the
  statement's vector, is judged, and those stating it are the plan's ``spans``, with the
  sentences of this user's forget requests asking it; the confirmation withholds them with
  the first forgotten memory, through the same keeper paths as the memory's own quotes
  (`ForgetOwner.admit`): another memory quoting a clause of such a sentence that states
  only its own fact keeps that clause readable, and one that keeps nothing is left
  unreadable but never forgotten (`_leftovers`);
- a fact only the user's sentences state (no memory states it) is forgotten by them alone:
  the prepare issues that forget's intent (`ForgetOwner.prepare_spans`) with the statement
  and its vector as the forget's tombstone, so a later restatement is checked against it;
- a memory an ``update`` or ``correct`` link ties to what the forget takes goes with it when
  its own change names the forgotten value as one it replaced, ended or left
  (``names_replaced``, by the words of the value's own predicate, never a shared place or
  time); beyond the judge's picks, the base links and those linked replacers, a word
  rule only nominates: a memory no link ties to them that names the asked value so is taken
  only once the forget judge confirms it states or presupposes the fact (`_confirmed`,
  ``forget_pick.tells``). Without that answer, or with a contested one, every complete
  forget refuses, retryably, and forgets nothing: by statement, by memory id (where a
  judge-less forget goes on only when no sentence its judge would read still names the
  value, ``_unsettled``) and in chat. What a word rule withholds alone is only the words
  naming the value (``naming_parts``'s ``strict``) and the assistant's clauses stating it
  (``forget_admission.echoes``), never a sentence whole because one clause matched; a
  confirmation takes nothing its prepare did not name (``ForgetIntentV1.listed``);
- a memory, or a judged sentence no memory quotes whole, that the plan leaves and that names
  a value of a forgotten target or withheld sentence as what is not the case
  (a contrast, `_contrast_parts`) is read by the forget judge against that target's statement
  or that sentence (`_residuals`): one that still states or presupposes it ("The user lives
  at 27 Pine Lane now, not 14 Oak Street." beside a forgotten "The user used to live at 14
  Oak Street.") is a target too, reworded without the value when it can be and taken whole
  as a bundle, with all its quotes, when not; a memory whose quote alone holds the contrast
  loses only that contrast (`_contrast_spans`); such a sentence is withheld but for what the
  memories the plan leaves quote of it that shows no forgotten value (`_held_parts`);
- a request for an old value takes no memory that says its value holds now, unless it names
  a value as what is not the case; the clauses of the sentences such current values quote,
  outside their quotes, that the judge takes as stating the request are withheld
  (`_old_clauses`), and such a sentence the judge took whole goes by those clauses alone
  (`_by_old_clauses`).

A target that bundles the statement's fact with a clause the judge finds unrelated is
forgotten whole, but its tombstone is the user's words of the fact and their vector, not the
bundle: the plan names it in ``bundled`` with the user's ``statement``, and the
confirmation tombstones it by the words and the vector the plan's record keeps. The in-chat
forget does the same for its requests, which it embeds once, so a memory or an Evidence part
near a request's vector (cosine ``DENSE_FLOOR`` or more) is a candidate in another language.

Every Add of such a workspace is checked for memories and sentences restating a tombstone by
words shared with it or by their vectors' cosine to the tombstone's (``RELEARN_PICKS``
tombstones at most), so a restatement in another language, or one the extraction stored
nowhere (a question, an acknowledgement), is judged too; what states another fact is never
taken (`forget_match.exclusion`).

What the user states again, in their own words, after a forget, showing no name a forget
took (the Add's name rule settles one that does), is judged as a new fact
(``core/relearn.py``): a dated user sentence received and dated after the
tombstone's forget, that is no forget request, names no forgetting or memory and is no
question, and whose own words restate that tombstone, is never taken by the relearn check
for it, review is not issued that tombstone (nomination, settlement and the commit
fence's guard), and the interactive Search does not shadow it by the terms it states. The
assistant's text, the request and the words it quotes, a question, a message without a date
or dated before the forget, and a later sentence about something else are restatements as
before; the forgotten old Evidence stays withheld. Competition workspaces never relearn.

One request, two paths: an ``agent`` plugin sends the user's "please forget
..." both as a forget by statement and inside its Add. Both paths pick with the same
candidates (`_matched`: Search's memory hits and the memories nearest the request's vector
from ``CANDIDATE_FLOOR``, the request read without its pointing words, `forget_match.probe`)
and the same sender (`_pick_sender`), and record what they did in ``forget_handled:{s}``,
keyed by the session and the request's words: the later path reads only what changed since
the earlier one read the scope, so it never contradicts it, and a prepare or confirmation
reports both (``earlier``), so the plugin can tell the user the final outcome.

A complete forget changes only what it says it changes:

- a memory the judge kept that only says the user has the thing the forgotten fact is about
  ("The user has a tabby cat." beside "The user's tabby cat is named Pixel.") keeps its own
  clause, and a sentence withheld as restating the fact forbids it no word of that clause
  (``forget_admission.predicate_words``'s ``existence``); a kept memory the forget must still
  change (its only quote lies in what it withholds) is listed by the prepare beforehand
  (``affected``, `ForgetOwner.preview`) and reported by the confirmation;
- the confirmation counts every memory it removed (``forgotten``), a memory whose only
  sentence was withheld as stating the fact included, not only its targets;
- an Add's in-chat forget records, per request, what it came to (``forget_add:{s}``, by keyed
  digests only), so the Add's answer reports it (``add_forgets``), and a memory the Add itself
  made that its own forget took is no memory it added (``ChatForgetOutcome.taken``);
- a forget that takes a naming memory takes, by rule and whatever its judge decided, every
  readable memory still showing that name as copied (`_name_holders`: "李伟
  attends a university in Beijing." after "The user's younger brother is named 李伟."), and
  the prepare lists each in ``affected``; a bundle's names are not forgotten and take nothing;
- a request to forget the name of a person or an animal of the user's ("forget my brother's
  name", "忘掉我弟弟的名字") takes, by rule, every memory tying a name to them and their naming
  memories (`_referent_namers`), listed as targets or in ``affected``.

A complete forget is fast: the prepare's Search and its one embedding run
together; its memory pick, the clause pick of its splittable candidates and the sentence
picks of the user's words run together, then only the picks needing the targets; every vote
goes without model reasoning (``thinking`` disabled), under ``AGENT_PICK_TIMEOUT_MS``,
hedged after ``AGENT_PICK_HEDGE_SECONDS``; no pick asks a ``remainders`` stage
(`forget_pick.pick_targets`'s ``minimal``); and the confirmation reuses the prepared
statement's vector. A memory taken as ``part`` of the fact whose quote is a fragment of the
quote of another candidate, judged unrelated, stays (`_spared`): withholding those words
would forget the other fact.
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import json
import re
import time
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Final, Literal, cast, overload

from quotemem.api.bench import SearchRequest, SearchResult
from quotemem.api.bench_service import SearchOperation
from quotemem.api.memory_forget import (
    MAX_FORGET_TARGETS,
    ForgetStatementAffectedV1,
    ForgetStatementCallsV1,
    ForgetStatementCandidateRefV1,
    ForgetStatementCandidateV1,
    ForgetStatementDecisionV1,
    ForgetStatementEarlierV1,
    ForgetStatementOutcomeV1,
    ForgetStatementSpanV1,
    ForgetStatementTargetV1,
    ForgetStatementVoteV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    PickPromptVersion,
)
from quotemem.core.controls import (
    HANDLED_PURPOSE,
    MAX_FORGET_ADD_REQUESTS,
    MAX_FORGET_ADDS,
    MAX_FORGET_HANDLED,
    MAX_FORGET_KEPT,
    MAX_FORGET_KEPT_HITS,
    MAX_FORGET_KEPT_PLANS,
    MAX_FORGET_MARKS,
    MAX_FORGET_WITHDRAWN,
    MAX_HANDLED_ASKED,
    STONE_PURPOSE,
    ForgetAddEntryV1,
    ForgetAddRequestV1,
    ForgetAddV1,
    ForgetHandledEntryV1,
    ForgetHandledV1,
    ForgetKeptEntryV1,
    ForgetKeptPlanV1,
    ForgetKeptV1,
    ForgetMarksV1,
    ForgetPlanWordsV1,
    ForgetRewordPlanV1,
    ForgetShadowV1,
    ForgetWithdrawnV1,
    HandledInChat,
    HandledStatement,
)
from quotemem.core.entities import (
    USER,
    ExistingChoiceV1,
    MemorySnapshotV2,
    QuoteSpanV1,
    UnresolvedChoiceV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import CHAT_FORGET_COMPLETE, extraction_pipeline
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute,
    detail_request,
    detail_reworded,
    names_only,
    owned,
    quote_forms,
    quote_ranges,
    rest_told,
    shows_age,
    with_thing,
    workplace_values,
)
from quotemem.core.forget_detail import detail_values as detail_request_values
from quotemem.core.forget_left import (
    ASKED_VALUE_PURPOSE,
    FACT_NAME_PURPOSE,
    FACT_VERB_PURPOSE,
    bare_fact,
    date_or_amount,
    fact_names,
    fact_verbs,
    part_shown,
    reads_kept,
    request_values,
    restates_fact,
    taken_codes,
    user_verb,
    value_candidates,
    value_key,
    value_shown,
)
from quotemem.core.forget_match import (
    LINKED,
    PARENTHESIZED_FORM,
    TIES,
    Exclusion,
    NameRequest,
    asked_by,
    asks_name,
    chain_ties,
    clauses,
    exclusion,
    given_request,
    name_forms,
    name_only,
    name_request,
    naming_tie,
    nickname_request,
    other_script,
    other_subject,
    probe,
    quote_tie_conflict,
    tied_name,
    told_tie,
    words_exclusion,
)
from quotemem.core.forget_pick import (
    FORGET_PICK_CLASSIFY_SCHEMA_ID,
    FORGET_PICK_MAX_READ_TIMEOUTS,
    FORGET_PICK_REMAINDERS_SCHEMA_ID,
    FORGET_PICK_TELLS_SCHEMA_ID,
    FORGET_PICK_TIMEOUT_MS,
    MAX_FORGET_CANDIDATES,
    ForgetPickClassifyV1,
    ForgetPickOutput,
    ForgetPickRemaindersV1,
    ForgetPickTellsV1,
    ForgetPickV1,
    Role,
    Send,
    Stage,
    forget_prompt,
    pick_targets,
    tells,
)
from quotemem.core.forget_receipts import ErasureReceiptResultIndexV1
from quotemem.core.forget_remainder import readable_text, stored_remainder
from quotemem.core.forget_reword import (
    MAX_REWORDINGS,
    aligned_values,
    asked_kinds,
    asked_sources,
    asked_values,
    code_forms,
    code_spans,
    contrasted_values,
    detail_values,
    existence_of,
    forgotten_values,
    han_forms,
    is_code,
    kind_of,
    kind_word,
    left_out,
    named_part,
    replaced_values,
    reworded_statement,
    shows,
    tie_descriptions,
    title_before,
    value_pattern,
)
from quotemem.core.forget_state import (
    INTENT_TTL_MS,
    MAX_FORGET_KEPT_LISTED,
    MAX_INTENT_REQUESTS,
    MAX_RESTATING_SPANS,
    ForgetIntentV1,
    ForgetRewordV1,
    ForgetSeedV1,
)
from quotemem.core.identity import ArtifactId, ContentBindingDigest, IntegrityDigest
from quotemem.core.inference import (
    MAX_JUDGE_CONCURRENCY,
    InferenceBindingV1,
    ReasoningEffort,
)
from quotemem.core.judge_structure import distinctive_words
from quotemem.core.privacy import (
    english,
    fact_terms,
    naming_value,
    shown_terms,
    support_words,
)
from quotemem.core.proposal import ProposalV2
from quotemem.core.query import ScopeV1
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall import SUMMARY_ONLY_ORIGINS
from quotemem.core.recall_agent import (
    NAME_KEEP_MEMORIES,
    SHADOW_PURPOSE,
    ForgetShadow,
    ForgetShadowTerms,
    content_terms,
    content_words,
    forget_shadowed,
    may_request,
    replacement_ranges,
    request_ranges,
    request_sentences,
    shadow_terms,
    surviving_names,
)
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.relearn import Forgotten, Told, group_told, restates
from quotemem.core.relearn import relearned as relearns
from quotemem.core.relearn import told as told_quote
from quotemem.core.retained_policy import read_released_extraction_config
from quotemem.core.session_rollup import RESTATED_SHARE
from quotemem.core.statement import (
    MAX_KEYWORDS,
    canonical_statement,
    declaration_keys,
    name_norm,
    own_token,
    statement_digest,
    token_contained,
    token_seq,
)
from quotemem.core.vector_score import UnitVector, cosine, unit_vector
from quotemem.core.written_names import (
    COMMON_WORDS,
    fold,
    kept_as_written,
    latin_words,
    near_either,
    spelled_apart,
    written_keys,
    written_name,
)
from quotemem.ingestion.forget_requests import (
    asked_part,
    bears_title,
    is_request,
    lived_value,
    old_value,
    person_only,
    request_reach,
    requested,
    tells_new,
    titled_as_asked,
    titles_agree,
    whole_referent,
    without_title,
)
from quotemem.ingestion.relearn import asserts
from quotemem.providers.auth import PrincipalGrant
from quotemem.providers.bindings import inference_binding_for_policy, memory_judge_binding
from quotemem.providers.contracts import (
    EmbeddingProvider,
    InferenceRequest,
    Message,
    StructuredInferenceProvider,
)
from quotemem.store.entity_ops import TxnRows, requoted_from
from quotemem.store.erasure_gate import background, gate_for, hold_generation
from quotemem.store.forget_admission import (
    asks_modifier,
    echoes,
    forgotten_keywords,
    names_another,
    names_replaced,
    names_value,
    naming_parts,
    predicate_words,
    value_terms,
)
from quotemem.store.forget_run import (
    ForgetOutcome,
    ForgetOwner,
    ForgottenFact,
    admitted_worker,
    asks_everything,
    bare_name_stays,
    names_tied,
    naming_only,
    workspace_embedding,
)
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    EntityNameRows,
    EvidenceRows,
    ForgetTombstoneRows,
    LinkTargetRows,
    MemoryTableRows,
    RevisionRows,
    ScopedRunRows,
    TombstoneRows,
)
from quotemem.store.memory_commit import readability
from quotemem.store.withheld_bytes import opened_tombstones, original_row, original_rows
from quotemem.store.writer import RowWrite, Writer

type TargetState = Literal["pending", "gone", "changed"]

SEARCH_SECONDS = 120.0
"""The statement's own Search budget, queue time included."""
CHAT_SEARCH_TOP_K = 30
"""An in-chat request's Search depth: its memory and sentence candidates both come from it."""
_PARTS: frozenset[Role] = frozenset({"same_fact", "part"})
_TELLING: frozenset[Role] = frozenset({"same_fact", "part", "identity"})
"""The roles of a candidate that names or states what the request is about: the memories a
rewording uses to identify the forgotten values."""
_SHARED_LIGHT: Final = frozenset({"user", "last", "week", "month", "year", "now", "also"})
"""Words a later memory kept as it is may share with what is forgotten."""
"""The roles an in-chat request targets (`StatementForget.chat_forget`): the request names
the fact in the user's own words, so every stored piece of it goes, not only the minimal set
an exact statement forget takes; a candidate that only identifies an entity stays."""
CHAT_FORGET_REASONING_EFFORT: ReasoningEffort = "low"
"""The in-chat forget pick's judge effort.

At the pipeline's effort, the picks' reasoning length dominated the time of an Add that
holds a forget request. In replays of recorded Adds, ``low`` about halved the forget's
time, and its picks agreed with the pipeline effort's about as often as the pipeline
effort agreed with itself. Batching the lists into one call cut calls but made each
vote's reasoning longer. The prepare path keeps the pipeline's effort."""
CHAT_SCAN_CHUNKS = 4
"""A complete in-chat forget's sentence picks per request: each judges up
to ``MAX_FORGET_CANDIDATES`` sentences of the user's Evidence, those sharing the largest share
of a probe's terms first."""
CHAT_SCAN_SHARED = 2
"""The terms (`content_terms`) a sentence or memory shares with a probe to be judged, or all
of a probe's terms when it has fewer."""
NAMED_SHARE = 1e-6
"""The rank of a sentence judged only because it names a name of a probe (its shadow name):
after every sentence sharing terms, before the cap of ``CHAT_SCAN_CHUNKS`` picks."""
CASCADE_ROUNDS = 3
"""Passes that forget the memories a forget left without readable support
(`StatementForget._cascade`); one usually leaves none."""
_FORGET_REASONS = frozenset({"forgotten", "restated_forgotten"})
"""Withheld-span reasons a forget writes: a forget's own spans and a denied restatement's."""
_VOTE_ERRORS = frozenset({"provider_unavailable", "schema_invalid"})
"""Call failures that leave one vote unanswered; any other error propagates."""
_SEED_FALLBACK = frozenset({"provider_unavailable", "schema_invalid", "embedding_space_mismatch"})
"""Embedding failures after which a confirmed plan's bundled targets are tombstoned by their
own statements instead of the user's words (``confirm``)."""
DENSE_FLOOR = 0.6
"""The cosine to the statement's vector (or to a tombstone's) at which a memory or an
Evidence part is a candidate in another language than the request (complete forgets): the
judge still decides; the floor only bounds what it reads."""
DENSE_MEMORIES = 4
"""Candidate places a complete prepare keeps for the memories nearest the statement's vector
that Search did not return."""
RELEARN_PICKS = 8
"""Tombstones a complete forget judges one Add's memories against (`_relearned`), those
restated by shared words first, then by the highest cosine."""
_LEXICAL = 2.0
"""The rank of a lexical restatement among cosines (`_relearned`)."""
CANDIDATE_FLOOR = 0.5
"""The cosine to a request's vector from which a current memory is a complete forget's
candidate (`StatementForget._matched`): lower than ``DENSE_FLOOR``, which bounds the
sentences, as only ``DENSE_MEMORIES`` memories are taken this way."""
AGENT_PICK_TIMEOUT_MS = 20_000
"""A complete forget's vote timeout: a vote is a short classification."""
AGENT_PICK_HEDGE_SECONDS = 4.0
"""When a complete forget sends a still unanswered vote again."""
PREPARE_ATTEMPTS: Final = 3
"""How often a prepare builds its plan again because a forget of its scope was accepted or
finished while it was built."""
PHRASE_CACHE = 64
"""Prepared plans whose rewordings' vectors a complete prepare keeps for the confirmation, in
this process only."""
_LEFT: Final = ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")
"""The last outcome of a confirmation that left readable something it forgot (`_checked`)."""


def _evidence(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """An Evidence part as a forget reads it: its sealed bytes put back
    (``store.withheld_bytes.original_row``), for reading only."""
    return original_row(writer, writer.get_row("evidence", evidence_id))


def _evidence_pages(txn: TxnRows, query: EvidenceRows) -> Iterator[dict[str, Any]]:
    """The Evidence parts of ``query`` as a forget reads them (`_evidence`)."""
    return original_rows(txn.writer, txn.pages(query))


type _Ran = list[tuple[ForgetOutcome, int | None]]
"""The forgets one operation ran, each with the earlier forget it enforces (``enforces``)."""
_RAN: Final = contextvars.ContextVar[_Ran | None]("quotemem_forgets_ran", default=None)
"""The forgets one operation ran (`_ran_here`)."""


@contextmanager
def _ran_here() -> Iterator[_Ran]:
    """Collect the forgets run in this context (`StatementForget._forget`, `_forget_spans`):
    an operation reads from them the tombstones it enforces."""
    found: _Ran = []
    token = _RAN.set(found)
    try:
        yield found
    finally:
        _RAN.reset(token)


_REQUESTS: Final = contextvars.ContextVar[tuple[ContentBindingDigest, ...]](
    "quotemem_forget_requests", default=())
"""The forget requests whose forgets run in this context (`_requesting`)."""


@contextmanager
def _requesting(requests: Iterable[ContentBindingDigest]) -> Iterator[None]:
    """Prepare every forget run in this context for ``requests``
    (``ForgetIntentV1.requests``, at most ``MAX_INTENT_REQUESTS``): its targets', its
    sentences' and its cascade's."""
    token = _REQUESTS.set(tuple(dict.fromkeys(requests))[:MAX_INTENT_REQUESTS])
    try:
        yield
    finally:
        _REQUESTS.reset(token)


def _serving(tags: Sequence[tuple[ContentBindingDigest, ...]],
             positions: Iterable[int]) -> AbstractContextManager[None]:
    """`_requesting` for the requests at ``positions`` of an in-chat Add, ``tags`` holding
    each request's names (`StatementForget.chat_forget`); the context's own without
    ``tags``."""
    if not tags:
        return nullcontext()
    return _requesting(tag for position in sorted(set(positions)) for tag in tags[position])


def _note_ran(done: ForgetOutcome, enforces: int | None) -> None:
    """Note a forget run for the operation collecting them (`_ran_here`)."""
    found = _RAN.get()
    if found is not None:
        found.append((done, enforces))


_Link = tuple[frozenset[str], str | None]
"""What an ``agent`` Add recorded when it minted an entity to hold a fact apart: the stored
entities it held the fact apart from, and the name the fact was stored under: the name its
mention wrote, or for a fact held apart from the entity the extraction named the spelling of
that entity's name its words write; None without one (`StatementForget._held_apart`)."""
_LATIN_RUN: Final = re.compile(r"[A-Za-zß-ɏ]+")
"""A run of Latin letters, also inside Han text ("把Jhon忘掉")."""
_KEPT_APART: Final = " because the store could not tell if the user meant them.]"
"""How a pick request ends the note on a memory an Add held apart (`_pick_statement`)."""


class _Delivery:
    """The statement's own Search delivery, answered inside the prepare call."""

    def __init__(self, seconds: float) -> None:
        self._received = time.monotonic()
        self._deadline = self._received + seconds
        self.result: SearchResult | None = None

    @property
    def received_at(self) -> float:
        return self._received

    @property
    def deadline(self) -> float:
        return self._deadline

    @property
    def cancelled(self) -> bool:
        return False

    def on_cancel(self, wake: Callable[[], None]) -> AbstractContextManager[None]:
        del wake

        @contextmanager
        def registered() -> Iterator[None]:
            yield

        return registered()

    def deliver(self, result: SearchResult) -> None:
        if self.result is not None:
            raise QuoteMemError("service_unhealthy", "Search delivered more than one response")
        self.result = result


@dataclass(frozen=True)
class _Candidate:
    memory_id: str
    revision_id: str
    content_hash: str
    statement: str
    quotes: tuple[QuoteSpanV1, ...]
    vector: tuple[float, ...] = ()
    space: str = ""
    keywords: tuple[str, ...] = ()
    groups: tuple[tuple[int, ...], ...] = ()


@dataclass(frozen=True)
class _Part:
    """An Evidence row as `core.relearn` reads it."""

    role: str | None
    source_observed_at: int | None
    ingested_at: int
    byte_start: int
    text: str
    embedding: tuple[float, ...] = ()
    embedding_space: str = ""

    @classmethod
    def of(cls, row: Mapping[str, object]) -> _Part:
        return cls(cast(str | None, row["role"]), cast(int | None, row["source_observed_at"]),
                   cast(int, row["ingested_at"]), cast(int, row["byte_start"]),
                   cast(str, row["text"]), tuple(cast(Sequence[float], row["embedding"])),
                   cast(str, row["embedding_space"]))


@dataclass(frozen=True)
class _Judged:
    """One sentence a complete forget judged, or a forget request it took without a vote."""

    span: QuoteSpanV1
    text: str
    role: Role | None
    target: bool
    excluded: Exclusion | None = None
    asked: frozenset[int] = frozenset()
    """The requests (positions in the statements judged against) that took it."""


@dataclass(frozen=True)
class _Phrase:
    """A complete prepare's statement vector in the workspace's space (one embedding call)."""

    vector: UnitVector
    raw: tuple[float, ...]
    space: str


@dataclass(frozen=True)
class _Stone:
    """One of the scope's tombstones as a relearn check reads it; for the user's words of
    several facts (`StatementForget._earlier_words`), the terms of each fact too
    (``facts``), so a text stating one of them again is judged against the words."""

    statement: str
    raw: tuple[float, ...]
    space: str
    created_at: int = 0
    entity_id: str = USER
    facts: tuple[frozenset[str], ...] = ()

    @property
    def unit(self) -> UnitVector | None:
        return unit_vector(self.raw) if any(self.raw) else None

    def forgotten(self) -> Forgotten:
        """This tombstone as a later statement is compared with it."""
        return Forgotten(self.statement, self.created_at, self.raw, self.space)

    def seed(self) -> ForgetSeedV1:
        """This tombstone as the seed of a forget of sentences restating it: the same
        tombstone (``ForgetOwner._seed_tombstone`` finds it by its entity and statement), so
        enforcing it writes no new one."""
        return ForgetSeedV1(statement=canonical_statement(self.statement),
                            embedding=list(self.raw), embedding_space=self.space,
                            entity_id=self.entity_id)


type _Entry = tuple[_Candidate | tuple[QuoteSpanV1, str], str, UnitVector | None, str,
                    list[Told | None]]
"""What a relearn check judges (`StatementForget._entries`): a memory or a sentence (its span
and text), its text, unit vector and space, and what it says as the user's own statement."""


@dataclass(frozen=True)
class _Since:
    """When a forget read the scope: the commit it read (``seq``), or, without one, its
    clock (``at``) and ``erase_epoch``, read as `ForgetOwner.plan_still_exact` reads them."""

    seq: int | None
    at: int = 0
    epoch: int = 0


@dataclass(frozen=True)
class _Restated:
    """What a check of what was stored while a forget ran found restating its tombstones
    (`StatementForget._swept`), handed to the forget that takes it (`_chat_forget`): as a
    relearn check's result (`_relearned`)."""

    memories: tuple[_Candidate, ...]
    spans: tuple[QuoteSpanV1, ...]
    stone: _Stone | None
    calls: int
    enforced: Mapping[str, int]


def _asking(parts: Iterable[Mapping[str, object]]) -> Callable[[Sequence[str], _Stone], bool]:
    """Whether every one of some Evidence parts is a user message asking to forget a
    tombstone's fact (a request sharing a term with its statement), of ``parts``.

    A user message making a forget request restates nothing anew of the fact it asks to
    forget: "Please forget my locker code. It was 4521 anyway." tells the code, never a
    relearn. What it teaches of anything else is told anew as ever ("Forget my gym
    schedule. Also, my locker code is 4521 again.")."""
    asking = {cast(str, part["object_id"]): frozenset(
        term for statement in requested(cast(str, part["text"]), complete=True)
        for term in content_terms(statement))
        for part in parts if part["role"] == "user"}
    asking = {evidence_id: terms for evidence_id, terms in asking.items() if terms}

    def asked(evidence_ids: Sequence[str], stone: _Stone) -> bool:
        stated = content_terms(stone.statement)
        return bool(evidence_ids) and all(
            evidence_id in asking and asking[evidence_id] & stated
            for evidence_id in evidence_ids)
    return asked


@dataclass(frozen=True)
class StatementConfirmed:
    """What one confirmation of a forget by statement did (`StatementForget.confirm_report`).

    Attributes:
        outcomes: Each target's outcome, then the plan's sentences' when no memory forget
            withheld them.
        forgotten: The memories it removed (``agent`` mode; None otherwise): every memory
            readable before it and not after it that the plan did not keep.
        withheld: The plan's sentences restating the fact that it withheld, with the first
            forgotten memory or alone (``agent`` mode; the answer's ``withheld_spans``). Never
            the targets' own quotes, which each receipt's ``evidence_spans_withheld`` counts
            with the rest of what that memory's forget withheld.
        affected: The memories the plan kept that it changed all the same.
    """

    outcomes: tuple[ForgetStatementOutcomeV1, ...]
    forgotten: int | None = None
    withheld: int | None = None
    affected: tuple[ForgetStatementAffectedV1, ...] = ()


@dataclass(frozen=True)
class ChatForgetOutcome:
    """What one Add's in-chat forget requests did.

    Attributes:
        forgotten: The memories forgotten now (paraphrases included).
        changed: Picked memories whose head moved or that were gone before their forget.
        marked: Sentences newly marked as stating a fact the user asked to forget.
        withdrawn: Summary-only memories newly withdrawn from every read.
        calls: The judge calls the picks made.
        withheld: Restating sentences a complete forget withheld with a forgotten memory.
        cascaded: Memories a complete forget left without readable support, forgotten too
            (counted in ``forgotten`` as well).
    """

    forgotten: int
    changed: int
    marked: int
    withdrawn: int
    calls: int
    withheld: int = 0
    cascaded: int = 0
    affected: int = 0
    requests: tuple[ChatForgetRequest, ...] = ()
    taken: int = 0


type ChatForgetStatus = Literal["forgotten", "nothing_matched", "pending"]


@dataclass(frozen=True)
class ChatForgetRequest:
    """What one in-chat forget request of an Add came to (``agent`` mode).

    Attributes:
        statement: The request's words as extracted (``forget_requests``); held in memory
            only, never stored.
        status: ``forgotten`` when either path forgot something for it, ``pending`` while
            the plugin's forget by statement has a plan not yet confirmed, else
            ``nothing_matched``.
        forgotten: The memories removed for it (both paths' when ``earlier``).
        withheld: The sentences restating the fact withheld for it besides its forgotten
            memories' own quotes (both paths' when ``earlier``).
        bundled: Its forgotten memories that bundled an unrelated fact.
        earlier: Whether the plugin's prepare and confirmation of the same request had
            forgotten it before this Add's in-chat forget read it.
    """

    statement: str
    status: ChatForgetStatus
    forgotten: int
    withheld: int
    bundled: int
    earlier: bool


def _sharing(statement: str, rows: Sequence[_Candidate]) -> list[_Candidate]:
    """The rows whose statement shares a content word with the statement, the
    ``MAX_FORGET_CANDIDATES`` sharing the largest share of its content words."""
    wanted = content_words(statement)
    shares = [(len(wanted & content_words(row.statement)) / max(1, len(wanted)), row)
              for row in rows]
    ranked = sorted((entry for entry in shares if entry[0] > 0), key=lambda entry: -entry[0])
    return [row for _, row in ranked[:MAX_FORGET_CANDIDATES]]


def _shared_terms(statement: str, rows: Sequence[_Candidate]) -> list[_Candidate]:
    """The rows sharing at least ``CHAT_SCAN_SHARED`` `content_terms` with the statement (all of
    them when it has fewer), the ``MAX_FORGET_CANDIDATES`` sharing the largest share first."""
    wanted = content_terms(statement)
    need = min(CHAT_SCAN_SHARED, len(wanted))
    if not need:
        return []
    shares = [(len(wanted & content_terms(row.statement)), row) for row in rows]
    ranked = sorted((entry for entry in shares if entry[0] >= need), key=lambda entry: -entry[0])
    return [row for _, row in ranked[:MAX_FORGET_CANDIDATES]]


def _restates(statement: str, forgotten: Sequence[frozenset[str]]) -> bool:
    """Whether a statement holds ``CHAT_SCAN_SHARED`` or more of a forgotten statement's
    `content_terms` and at least ``RESTATED_SHARE`` of them (``session_rollup``'s test, with CJK
    bigrams)."""
    terms = content_terms(statement)
    return any(len(terms & fact) >= CHAT_SCAN_SHARED
               and len(terms & fact) >= RESTATED_SHARE * len(fact) for fact in forgotten)


def _spared(rows: Sequence[_Candidate], roles: Sequence[Role]) -> set[int]:
    """The candidates a complete forget leaves although the judge took them as ``part`` of the
    fact: a memory one of whose quotes is a fragment of a quote of a candidate judged
    ``unrelated`` (inside it and shorter). Its words belong to that other fact's sentence
    ("The user has a cat." quoting "我的猫" of "我的猫叫 Mochi"), and forgetting the memory
    would withhold them and so forget the other fact. A memory quoting the very span an
    unrelated candidate quotes is still taken: the two then tell one sentence, and the judge's
    sentence pick decides that sentence; when it is withheld, the cascade takes what is left
    without support."""
    unrelated = [span for row, role in zip(rows, roles, strict=True) if role == "unrelated"
                 for span in row.quotes]
    return {index for index, (row, role) in enumerate(zip(rows, roles, strict=True))
            if role == "part" and any(
                span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
                and span.byte_end <= other.byte_end
                and (span.byte_start, span.byte_end) != (other.byte_start, other.byte_end)
                for span in row.quotes for other in unrelated)}


def _words(statement: str) -> str:
    """A statement's tokens (`token_seq`), joined: its wording without case or punctuation."""
    return " ".join(token_seq(statement))


_SENTENCE_MARKS: Final = frozenset(
    ".,!?;:'\"()[]{}-"
    "\u2013\u2014\u2026\u3001\u3002\uff0c\uff01\uff1f\uff1b\uff1a\uff08\uff09"
    "\u201c\u201d\u2018\u2019\u300a\u300b\u300c\u300d")
"""Punctuation that only marks a sentence, which a request's key does not read."""


def _symbol(char: str) -> bool:
    """Whether a character is a symbol of a request's key: no letter, digit, combining mark,
    underscore or space, and no mark that only ends a sentence (`_SENTENCE_MARKS`)."""
    return not (char.isspace() or char == "_" or char in _SENTENCE_MARKS
                or unicodedata.category(char)[0] in "LNM")


def _symbol_runs(statement: str) -> list[tuple[int, str]]:
    """Each run of symbols in a statement (`_symbol`) with its place: how many of its tokens
    (`token_seq`) come before it, so the "+" after "a" and the "+" after "b" are told apart,
    as are "C++" and "C#"; `_words` leaves them all out."""
    runs: list[tuple[int, str]] = []
    index = 0
    while index < len(statement):
        if not _symbol(statement[index]):
            index += 1
            continue
        end = index
        while end < len(statement) and _symbol(statement[end]):
            end += 1
        runs.append((len(token_seq(statement[:index])), statement[index:end]))
        index = end
    return runs


_PLUGIN_TRAILING: Final = re.compile(r"[^\w]+$")
"""What the released plugins (0.3.0, 0.3.1) strip from the end of a request: every mark that
is no letter, digit or underscore, the "++" of "C++" with the full stop."""


def _plugin_reading(statement: str) -> str | None:
    """A request as the released plugins send it when it ends in a symbol ("I write code in
    C" for "I write code in C++"); None when they send it as it is."""
    stripped = _PLUGIN_TRAILING.sub("", statement.strip())
    return stripped if stripped and stripped != statement.strip() else None


def _about(snapshot: MemorySnapshotV2) -> set[str]:
    """The non-user entities a naming tie of ``snapshot`` may name: its primary entity, else
    the entities its naming annotations name."""
    if snapshot.entity_id != USER:
        return {snapshot.entity_id}
    return {entry.entity_id for entry in snapshot.naming if entry.entity_id != USER}


_EX_TIE = r"ex(?:-?(?:boyfriend|girlfriend|husband|wife|partner|fianc[eé]e?))?"
_EX = re.compile(
    rf"\b(?:(?P<name>[A-Z][a-z]+) is the user's {_EX_TIE}\b|[Tt]he user's {_EX_TIE},? "
    rf"(?:is named |is called )?(?P<after>[A-Z][a-z]+))")
_OLD_KINDS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType({
    "车": ("car", "车"), "汽车": ("car", "车"), "车子": ("car", "车"),
    "自行车": ("bike", "bicycle"),
    "手机": ("phone",), "电脑": ("computer", "laptop"), "笔记本": ("laptop",),
    "房子": ("house", "home", "apartment"), "公寓": ("apartment",), "学校": ("school",),
    "公司": ("company", "employer"), "工作": ("job",), "宠物": ("pet",),
    "car": ("car",), "cars": ("car",), "bike": ("bike", "bicycle"), "phone": ("phone",),
    "address": ("address", "lives at", "lives in", "lived at", "lived in"),
    "地址": ("address", "lives at", "lives in", "lived at", "lived in"),
    "旧地址": ("address", "lives at", "lives in"),
    "laptop": ("laptop",), "house": ("house", "home"), "apartment": ("apartment",),
    "school": ("school",), "job": ("job",), "company": ("company", "employer"),
    "number": ("number",), "phone number": ("number",), "email": ("email",),
    "email address": ("email",),
})
"""The words a past value's statement shows for the kind an old-value request names, when
the judge takes no past value (`StatementForget._old_values`): "我以前那辆车" finds "The user's
car is a white 思域.", a value a newer one superseded."""
_USERS_OWN = re.compile(
    r"The user(?!'s)\b|The user's (?:(?:old|former|previous|current|new|first|home|phone|"
    r"email|mailing|work) )?(?:car|cars|vehicle|bike|bicycle|address|home|house|apartment|flat|"
    r"job|company|employer|school|phone|number|email|e-mail|laptop|computer|pet)\b")
"""A statement of the user's own value ("The user lives at 14 Elm Street.", "The user's car
is a white 思域."), never of someone of the user's ("The user's sister lives in Boston."): the
only past values an old-value request of the user's finds by its kind's words."""
_OLD_JUDGED: Final[Mapping[str, str]] = MappingProxyType({
    "地址": "address", "住址": "address", "家庭住址": "address", "车": "car", "汽车": "car",
    "车子": "car", "工作": "job", "公司": "company", "学校": "school", "电话": "phone number",
    "电话号码": "phone number", "手机号": "phone number", "手机号码": "phone number",
    "邮箱": "email address", "房子": "house", "公寓": "apartment", "手机": "phone"})
"""The English words a Chinese old-value kind is judged by (`StatementForget._old_values`)."""
_OLD_KIND_WORDS: Final[Mapping[str, re.Pattern[str]]] = MappingProxyType({
    "car": re.compile(
        r"(?<!\bhard )(?<!\bflash )(?<!\bdisk )(?<!\bdisc )(?<!\btest )"
        r"\b(?:car|cars|drives?|drove|vehicle|SUV)\b(?!\s+(?:insurance|park|parking|seat|wash|"
        r"loan|rental|keys?|payment|dealer|charger)\b)", re.IGNORECASE),
    "job": re.compile(r"\b(?:job|works? (?:as|at|for)|working (?:as|at|for)|employed|position|"
                      r"profession|career)\b", re.IGNORECASE),
    "company": re.compile(r"\b(?:company|works? (?:at|for)|employer)\b", re.IGNORECASE),
    "school": re.compile(r"\b(?:school|studies at|attends)\b", re.IGNORECASE),
    "phone": re.compile(r"\bphone\b", re.IGNORECASE),
    "phone number": re.compile(r"\b(?:phone|number)\b", re.IGNORECASE),
    "number": re.compile(r"\b(?:phone|number)\b", re.IGNORECASE),
    "email address": re.compile(r"\be-?mail\b", re.IGNORECASE),
    "house": re.compile(r"\b(?:house|home)\b", re.IGNORECASE),
    "address": re.compile(r"\b(?:address|lives? (?:at|in)|living (?:at|in)|moved to|resides)\b",
                          re.IGNORECASE),
    "apartment": re.compile(r"\b(?:apartment|flat)\b", re.IGNORECASE)})
"""What a current memory of an old-value kind says, read only when the request told the new
value and the judge took none (`StatementForget._old_values`)."""
_EX_WORD = re.compile(r"\bex\b|\bex-|前男友|前女友|前夫|前妻|前任")
"""An ex of the user's, by the words of a memory ("Jordan is the user's ex-boyfriend.", "The
user's ex-boyfriend Jordan moved to Seattle.") and of a request ("my ex", "我前男友")."""


def _asked_words(statements: Sequence[str]) -> frozenset[str]:
    """The Latin words a request writes, in any case and also inside Han text, folded, but the
    common words (``written_names.COMMON_WORDS``): "jhon" of "Forget Jhon from your memory."
    and of "把Jhon忘掉"."""
    return frozenset(fold(word) for statement in statements
                     for word in _LATIN_RUN.findall(statement)) - COMMON_WORDS


def _readable_names(heads: Mapping[str, MemorySnapshotV2]) -> dict[str, list[str]]:
    """Each entity's readable names (``name`` and ``alias``) as the current memories give
    them, each once, in memory order."""
    found: dict[str, list[str]] = {}
    for snapshot in heads.values():
        for entry in snapshot.naming:
            if entry.name_kind in ("name", "alias") and entry.name not in found.setdefault(
                    entry.entity_id, []):
                found[entry.entity_id].append(entry.name)
    return found


def _pick_statement(statement: str, snapshot: MemorySnapshotV2 | None,
                    held: Mapping[str, _Link], names_of: Mapping[str, Sequence[str]],
                    kind: Callable[[str], str | None]) -> str:
    """A candidate's statement as a pick request shows it (``agent`` mode).

    A memory about an entity an Add held apart (``held``, `StatementForget._held_apart`) is
    marked with the name it was stored under and whom it was held apart from: "<statement>
    [The user wrote this about "Jhon"; it is kept apart from "John" because the store could not
    tell if the user meant them.]", the names JSON-quoted and cut at 64 characters, a nameless
    one as "the user's <type>"; without a stored name, "<statement> [It is kept apart from ...
    ]". The mention the extraction wrote is never shown. Only the pick request reads this;
    every response keeps the stored statement."""
    if snapshot is None:
        return statement
    linked = sorted({snapshot.entity_id, *snapshot.about_entity_ids} & set(held))
    if not linked:
        return statement
    sources, written = held[linked[0]]
    parts: list[str] = []
    for other in sorted(sources):
        names = names_of.get(other, ())
        parts += [json.dumps(name[:64], ensure_ascii=False) for name in names] if names else [
            f"the user's {kind(other) or 'entity'}"]
    apart = " or ".join(dict.fromkeys(parts)) or "someone"
    if written is None:
        return f"{statement} [It is kept apart from {apart}{_KEPT_APART}"
    return (f"{statement} [The user wrote this about {json.dumps(written, ensure_ascii=False)};"
            f" it is kept apart from {apart}{_KEPT_APART}")


def _shows_own(statement: str, name: str, longer: Set[str]) -> bool:
    """Whether a statement shows a name as whole words outside every longer name the store
    knows for another person (``longer``: "Michael Jordan" and "Jordan Lee" beside an ex called
    Jordan): never the "Jordan" of "The user is a huge fan of Michael Jordan.", always the one
    of "Yesterday Jordan texted the user." (`StatementForget._whole_people`)."""
    for other in sorted(longer, key=len, reverse=True):
        statement = re.sub(rf"(?<![\w-]){re.escape(other)}(?![\w-])",
                           lambda found: " " * len(found.group()), statement)
    return _shows_name(statement, name)


def _shows_name(statement: str, name: str) -> bool:
    """Whether a statement shows a name as whole words (any run of Han characters holding
    it, for a Han name)."""
    if not name.isascii():
        return name in statement
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", statement) is not None


def _given_titles(heads: Iterable[MemorySnapshotV2], names: Iterable[tuple[str, str]],
                  ) -> dict[tuple[str, str], set[str]]:
    """The titles an entity's own memories give a Latin name of ``names`` before it ("prof" of
    "The user's thesis advisor is Prof. Lee.", `title_before`), by (entity, name): the name
    after another title is another person's ("Dr. Lee")."""
    wanted = [(entity, name) for entity, name in names if name.isascii()]
    found: dict[tuple[str, str], set[str]] = {}
    for snapshot in heads:
        own = {snapshot.entity_id, *snapshot.about_entity_ids,
               *(entry.entity_id for entry in snapshot.naming)}
        for entity, name in wanted:
            if entity in own:
                found.setdefault((entity, name), set()).update(
                    title for match in re.finditer(
                        rf"(?<![0-9A-Za-z]){re.escape(name)}(?![0-9A-Za-z])",
                        snapshot.statement)
                    if (title := title_before(snapshot.statement, match.start())))
    return found


def _titled_otherwise(name: str, texts: Iterable[str], titles: Set[str]) -> bool:
    """Whether every showing of a Latin name in ``texts`` stands after a title, and none after
    one of ``titles`` (the forgotten one's, `_given_titles`): "Dr. Lee" beside "Prof. Lee" is
    another person; a bare "Lee" may be the same one."""
    shown = [title_before(text, match.start()) for text in texts for match in re.finditer(
        rf"(?<![0-9A-Za-z]){re.escape(name)}(?![0-9A-Za-z])", text)]
    return bool(titles) and bool(shown) and all(
        title is not None and title not in titles for title in shown)


def _told(snapshots: Iterable[MemorySnapshotV2]) -> set[str]:
    """The entities the memories are about: their primary and other anchored entities."""
    return {entity for snapshot in snapshots
            for entity in (snapshot.entity_id, *snapshot.about_entity_ids)}


Within = Mapping[str, frozenset[tuple[str, int, int]]]
"""For an entity two people share, the sentences its forgotten name is forgotten in
(`StatementForget._referent_namers`)."""


def _inside(span: QuoteSpanV1, sentences_: Set[tuple[str, int, int]]) -> bool:
    """Whether ``span`` lies inside one of ``sentences_``."""
    return any(span.evidence_id == evidence_id and start <= span.byte_start
               and span.byte_end <= end for evidence_id, start, end in sentences_)


def _said(forgotten: str, survivor: str, *, modifier: bool = False) -> frozenset[str]:
    """What a forgotten statement says of a survivor's subject (``predicate_words``): of one
    only naming someone, the name alone, as the dependent trim reads it
    (``ForgetOwner._compensate``): "Ollie" of "The user's son Rowan is nicknamed Ollie.", so
    "Rowan is the user's son." restates none of it."""
    name = naming_value(forgotten) if english(forgotten) and english(survivor) else None
    if name is not None:
        return support_words(name) | fact_terms(name)
    return predicate_words(forgotten, survivor, existence=True, modifier=modifier)


def _scoped(given: Set[tuple[str, str]], found: Set[tuple[str, str]],
            ) -> frozenset[tuple[str, str]]:
    """The ``(entity_id, name)`` pairs a forget takes: once a name request resolved to an
    entity (``given``, `StatementForget._referent_namers`), only that entity's; else every
    pair its targets give."""
    entities = {entity for entity, _ in given}
    return frozenset(given) | frozenset(pair for pair in found
                                        if not entities or pair[0] in entities)


_HAN_RUN: Final = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
"""A run of Han characters, as an English statement copies a Han word ("芝麻汤圆")."""


_BEARERS: Final = frozenset({
    "person", "people", "pet", "animal", "man", "woman", "boy", "girl", "child", "baby",
})
"""Entity types whose names the name rules withhold, from their own entity's sentences."""


def _han(name: str) -> bool:
    """Whether a name is written in Han characters alone ("芝麻", "李伟")."""
    return _HAN_RUN.fullmatch(name) is not None


def _vocabulary(statements: Iterable[str]) -> frozenset[str]:
    """The Han words the extraction wrote into English statements, each a Han run of one
    ("芝麻汤圆" of "The user likes eating 芝麻汤圆 for breakfast."): how a Han text no space
    cuts is cut into words."""
    return frozenset(match.group() for statement in statements if not _mostly_own(statement)
                     for match in _HAN_RUN.finditer(statement))


def _whole(name: str, text: str, start: int, end: int, words: Set[str]) -> bool:
    """Whether the occurrence ``text[start:end]`` of a Han name is the name itself, not a
    piece of a longer Han word: in a mostly Latin text, its Han run is the name alone (the
    芝麻 of "The user's cat 芝麻", not of "The user likes eating 芝麻汤圆"); in a Han text, no
    longer word of ``words`` (`_vocabulary`) covers it there ("我早餐喜欢吃芝麻汤圆")."""
    if not _mostly_own(text):
        return any(match.start() <= start and end <= match.end() and match.group() == name
                   for match in _HAN_RUN.finditer(text))
    return not any(
        found.start() <= start and end <= found.end()
        for word in words if len(word) > len(name) and name in word
        for found in re.finditer(re.escape(word), text))


def _shows(name: str, text: str, words: Set[str] | None = None) -> bool:
    """Whether ``text`` shows ``name`` as whole tokens: a capitalized Latin name in a Latin
    text as written only ("Pepper", not the "pepper" on eggs), any other in any case
    (`token_contained`). Given ``words`` (`_vocabulary`), a Han name counts only where it is
    no piece of a longer Han word (`_whole`): the 芝麻 of "芝麻汤圆" is no cat called 芝麻."""
    if not token_contained(name, text):
        return False
    if _han(name):
        return words is None or any(_whole(name, text, match.start(), match.end(), words)
                                    for match in re.finditer(re.escape(name), text))
    if name == name.casefold() or _mostly_own(text) or any(own_token(token)
                                                           for token in token_seq(name)):
        return True
    body = r"\s+".join(re.escape(word) for word in name.split())
    return re.search(rf"(?<![0-9A-Za-z]){body}(?![0-9A-Za-z])", text) is not None


_OWNS: Final = re.compile(r"The user has (?:a|an) [a-z]+(?: [a-z]+){0,2}\.")
"""A statement saying only that the user has someone or something ("The user has a dog.")."""
_ALIAS: Final = re.compile(
    r"\b(?:named|called|nicknamed|known as|goes by|go by|nickname|alias)\b|叫|名字|小名|昵称|外号",
    re.IGNORECASE)
"""A word that gives someone a name ("is also called", "nicknamed", 小名)."""
_ALIAS_FORM: Final = re.compile(
    r"\b(?:also (?:known as|called|named)|nicknamed|known as|goes by|go by|nick ?names?|"
    r"pet names?)\b|小名|昵称|外号|乳名|绰号|爱称", re.IGNORECASE)
"""A statement giving someone another name besides the name ("林可欣 is also known as 安安.")."""


def _aliases(snapshot: MemorySnapshotV2) -> set[tuple[str, str]]:
    """The ``(entity_id, name)`` pairs of another name than the name ``snapshot`` gives
    someone: its alias naming annotations, and the name a statement giving one states ("安安"
    of "林可欣 is also known as 安安."), for each entity it is about."""
    found = {(entry.entity_id, entry.name) for entry in snapshot.naming
             if entry.entity_id != USER and entry.name_kind == "alias"}
    alias = naming_value(snapshot.statement) if _ALIAS_FORM.search(snapshot.statement) else None
    if alias is not None:
        found |= {(entity, alias) for entity in {
            snapshot.entity_id, *snapshot.about_entity_ids, *_about(snapshot)} - {USER, ""}}
    return found


def _head_tie(snapshot: MemorySnapshotV2) -> tuple[str, str] | None:
    """The description and the name a head ties to someone or something of the user's
    (`tied_name`), or that it tells after "is" alone ("The user's wife is Sofia.",
    `told_tie`) when its own naming annotation gives that name: a word told after "is" may
    be no name ("The user's dog is Labrador.")."""
    tie = tied_name(snapshot.statement)
    if tie is not None:
        return tie
    told = told_tie(snapshot.statement)
    return told if told is not None and any(
        name_norm(entry.name) == name_norm(told[1]) for entry in snapshot.naming) else None


def _head_naming(snapshot: MemorySnapshotV2) -> tuple[frozenset[str], str] | None:
    """`naming_tie` of a head, read as `_head_tie` reads it."""
    tie = naming_tie(snapshot.statement)
    if tie is not None:
        return tie
    told = _head_tie(snapshot)
    ties_ = chain_ties(told[0]) if told is not None else frozenset[str]()
    return (ties_, told[1]) if told is not None and ties_ else None


_CALENDAR: Final = frozenset({
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday"})
"""Names that are also a month or a weekday: their only non-name reading the text alone shows."""
_TEMPORAL: Final = re.compile(
    r"\b(?:in|on|since|until|during|next|last|early|late|mid|this|every)\s+$", re.IGNORECASE)
"""A word before a month or a weekday that makes it a date ("in May", "next June")."""


def _dated(name: str, text: str, start: int, end: int) -> bool:
    """Whether the ``name`` at ``text[start:end]`` is a month or a weekday there, no one's name:
    after a temporal word or before a number ("in May", "May 5"), never a possessive ("in
    May's car"). Any other name stands as a name wherever it shows: a place or a thing reading
    is told by another entity bearing the name (`StatementForget._name_readers`)."""
    return (name.casefold() in _CALENDAR and re.match(r"['\u2019]s\b", text[end:]) is None
            and (_TEMPORAL.search(text[:start]) is not None
                 or re.match(r"\s*\d", text[end:]) is not None))


def _named_at(name: str, text: str, words: Set[str] | None = None) -> bool:
    """Whether ``text`` shows ``name`` where a person's or an animal's name stands (`_shows`):
    a Latin name anywhere but as a date (`_dated`: "The user's birthday is in May."); a Han
    name as `_shows` reads it."""
    if not _shows(name, text, words):
        return False
    if not name.isascii():
        return True
    body = r"\s+".join(re.escape(word) for word in name.split())
    return any(not _dated(name, text, match.start(), match.end())
               for match in re.finditer(rf"(?<![0-9A-Za-z]){body}(?![0-9A-Za-z])", text,
                                        re.IGNORECASE))


def _longer_name(name: str, full: str) -> bool:
    """Whether ``full`` is a longer name with ``name`` as one part ("Michael Jordan" for
    "Jordan", "陈小明" for "小明")."""
    return name.casefold() != full.casefold() and token_contained(name, full)


def _masked(text: str, longer: Sequence[str]) -> str:
    """``text`` with every occurrence of the ``longer`` names of other people
    (`StatementForget._longer_names`) blanked at its own length, so a part of one is no
    showing of the forgotten name."""
    for full in longer:
        body = r"\s+".join(re.escape(word) for word in full.split())
        first, last = full[0], full[-1]
        text = re.sub(
            rf"{'(?<![0-9A-Za-z])' if first.isascii() else ''}{body}"
            rf"{'(?![0-9A-Za-z])' if last.isascii() else ''}",
            lambda match: " " * len(match.group()), text, flags=re.IGNORECASE)
    return text


def _owned_tie(words: Set[str], statement: str) -> bool:
    """Whether ``statement`` names the user's own tie of one of ``words`` ("The user's cat",
    "their cat", 我的猫)."""
    return any(re.search(rf"{_OWNERS_EN}\s+(?:[A-Za-z-]+\s+){{0,2}}?{re.escape(word)}"
                         rf"(?![A-Za-z])", statement, re.IGNORECASE) if word.isascii()
               else re.search(rf"(?:{_OWNERS_ZH}|{_OWNERS_EN}\s+){re.escape(word)}",
                              statement)
               for word in words)


_CALLED: Final = re.compile(
    r"(?:叫|喊|称呼|管)(?:她|他|它)(?:做|为|作)?"
    r"(?P<han>(?:(?![的了是在和与跟也都很因为所以但而她他它们我你])"
    r"[\u3400-\u4dbf\u4e00-\u9fff]){2,6})"
    r"|\b(?:call|calls|called)\s+(?:her|him|it)\s+"
    r"(?P<latin>[A-Z][\w'\u2019-]*(?:\s+[A-Z][\w'\u2019-]*)?)")
"""Another name given to someone by a pronoun ("我们都叫她兰兰奶奶", "we call her Granny Lan")."""
_OWNERS_EN: Final = r"(?:\b(?:the\s+)?user['\u2019]s|\b(?:my|our|their))"
"""The user's possessive before a Latin tie word ("the user's cat", "my cat", "their cat")."""
_OWNERS_ZH: Final = r"(?:我家的?|我的?|用户的)"
"""The user's possessive before a Han tie word ("我的猫", "我家的猫", "我女儿", "用户的猫")."""


_TIE_WORDS: Final = "|".join(sorted((re.escape(word) for word in TIES), key=len, reverse=True))


def _tied_before(statement: str, name: str) -> bool:
    """Whether ``statement`` names the user's tie right before ``name``: "The user's colleague
    志强", "the user's older male cousin Tom", "我同事志强"."""
    body = re.escape(name)
    return re.search(rf"{_OWNERS_EN}\s+(?:[A-Za-z-]+\s+){{0,2}}?(?:{_TIE_WORDS})\s*{body}"
                     rf"(?![0-9A-Za-z])|{_OWNERS_ZH}(?:{_TIE_WORDS}){body}", statement,
                     re.IGNORECASE) is not None


def _refers(words: Set[str], texts: Sequence[str], name: str) -> bool:
    """Whether one of ``texts`` names the user's own tie of ``words`` (an entity's tie words,
    `StatementForget._tie_words`): a Latin word after the user's possessive with at most two
    words between ("the user's cat", "their old cat") or right before the name ("cat Bob"), a
    Han word after 我, 我的, 我家的 or 用户的 or right before or after the name ("我的猫", "猫芝
    麻"). "The user's coworker Max has a cat." names no cat of the user's: its "cat" is the
    coworker's."""
    for word in words:
        body = re.escape(word)
        if word.isascii():
            pattern = re.compile(
                rf"{_OWNERS_EN}\s+(?:[A-Za-z-]+\s+){{0,2}}?{body}(?![A-Za-z])"
                rf"|(?<![A-Za-z]){body}\s+{re.escape(name)}(?![0-9A-Za-z])", re.IGNORECASE)
        else:
            # A Han tie word may stand in an English statement too ("The user's 表哥 志强").
            pattern = re.compile(rf"{_OWNERS_ZH}{body}|{_OWNERS_EN}\s+{body}"
                                 rf"|{body}\s?{re.escape(name)}|{re.escape(name)}{body}")
        if any(pattern.search(text) for text in texts):
            return True
    return False


def _covered(start: int, end: int, held: Sequence[tuple[int, int]]) -> bool:
    """Whether the union of ``held`` ranges covers ``[start, end)``."""
    position = start
    for low, high in sorted(held):
        if low > position:
            break
        position = max(position, high)
        if position >= end:
            return True
    return position >= end


def _with_names(spans: Sequence[QuoteSpanV1], names: Sequence[QuoteSpanV1],
                ) -> list[QuoteSpanV1]:
    """``spans`` and the forgotten names' own spans (`StatementForget._name_token_spans`)
    withheld with them, at most ``MAX_RESTATING_SPANS``.

    Raises:
        QuoteMemError: ``budget_exceeded`` when the bound would leave out a name's span: the forget
            would report itself done with the forgotten name still readable.
    """
    merged = list({_key(span): span for span in (*spans, *names)}.values())
    kept = merged[:MAX_RESTATING_SPANS]
    if len(merged) > len(kept) and {_key(span) for span in names} - {_key(span)
                                                                      for span in kept}:
        raise QuoteMemError("budget_exceeded",
                            "The forget would leave a forgotten name readable past its bound")
    return kept


def _rounds(calls: Sequence[Callable[[], ForgetPickOutput | None]]) -> list[
        ForgetPickOutput | None]:
    """Run one round's votes concurrently, each in a copy of the caller's context."""
    with ThreadPoolExecutor(max_workers=len(calls),
                            thread_name_prefix="quotemem-forget-pick") as pool:
        futures = [pool.submit(contextvars.copy_context().run, call) for call in calls]
        return [future.result() for future in futures]


@overload
def _together[A, B](first: Callable[[], A], second: Callable[[], B], /) -> tuple[A, B]: ...


@overload
def _together[A, B, C](first: Callable[[], A], second: Callable[[], B],
                       third: Callable[[], C], /) -> tuple[A, B, C]: ...


def _together(*calls: Callable[[], object]) -> tuple[object, ...]:
    """Run independent steps of one forget at once, each in a copy of the caller's context,
    and return their results in order; the first error propagates."""
    with ThreadPoolExecutor(max_workers=len(calls),
                            thread_name_prefix="quotemem-forget-wave") as pool:
        futures = [pool.submit(contextvars.copy_context().run, call) for call in calls]
        return tuple(future.result() for future in futures)


type _Picked = tuple[list[_Candidate], list[QuoteSpanV1], int, list[_Judged], set[str]]


_CLAUSE_MARKS: Final = re.compile(r"[,;，；、。！？!?\n]|\.(?=\s|$)")
_CONJUNCTS: Final = re.compile(r"\s+(?:and|but|while|whereas)\s+|[和并而且但]", re.IGNORECASE)
"""What joins two conjuncts of one clause, each read on its own as an echo (``_echoes``)."""


def _key(span: QuoteSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


def _meets(span: QuoteSpanV1, cover: Sequence[QuoteSpanV1]) -> bool:
    return any(span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
               and other.byte_start < span.byte_end for other in cover)


def _rewordable(row: _Candidate, cover: Sequence[QuoteSpanV1]) -> bool:
    """Whether withholding ``cover`` leaves a memory no whole support group, so its present
    wording is read no more, and still some readable byte of a quote, which a new wording
    may rest on."""
    held: dict[str, list[tuple[int, int]]] = {}
    for span in cover:
        held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    return bool(row.groups) and all(
        any(_meets(row.quotes[index], cover) for index in group) for group in row.groups
    ) and not all(_covered(span.byte_start, span.byte_end, held.get(span.evidence_id, []))
                  for span in row.quotes)


def _outside_ranges(text: str, ranges: Sequence[tuple[int, int]]) -> str:
    """What ``text`` keeps readable outside ``ranges``, each kept run apart: "My son Leo just
    turned seven" of "My 7-year-old son Leo just turned seven" without "7-year-old"."""
    kept: list[str] = []
    at = 0
    for start, end in sorted(ranges):
        kept.append(text[at:start])
        at = max(at, end)
    kept.append(text[at:])
    return " ".join(kept)


def _residual_detail(detail: DetailRequest | None) -> bool:
    """Whether a prepare reads what else still tells what it forgets (`_residuals`): any
    request but one for a detail other than an age, whose forms alone the forget reads; an age
    other words may tell ("her third birthday party")."""
    return detail is None or detail.aspect == "age"


def _old_car(statement: str, sentence: str) -> bool:
    """Whether ``statement`` asks plainly for an old car of the user's ("我以前那辆车", "my old
    car"), with no new one told in the words it was said in (``sentence``): a request the
    prepare and the in-chat forget answer as matching nothing."""
    plain = old_value(statement)
    if plain is None or tells_new(sentence):
        return False
    reach = request_reach(sentence)
    if reach is not None and reach < len(sentence.rstrip()):
        return False
    kind = plain.split("的", 1)[-1] if not plain.isascii() else plain.split(maxsplit=1)[-1]
    return _OLD_KIND_WORDS["car"].search(_OLD_JUDGED.get(kind, kind)) is not None


def _unheld_pieces(part: Mapping[str, object],
                   more: Sequence[tuple[int, int]] = ()) -> list[str]:
    """The readable pieces of an Evidence part's text: what lies between its withheld ranges
    (and the byte ranges ``more`` of its text, when given)."""
    raw = cast(str, part["text"]).encode("utf-8")
    base = cast(int, part["byte_start"])
    cuts = sorted([*((max(0, cast(int, span["byte_start"]) - base),
                      min(len(raw), cast(int, span["byte_end"]) - base))
                     for span in cast(list[dict[str, object]], part["withheld_spans"])),
                   *more])
    pieces: list[str] = []
    at = 0
    for low, high in [*cuts, (len(raw), len(raw))]:
        if at < low:
            pieces.append(raw[at:low].decode("utf-8", "ignore"))
        at = max(at, high)
    return [piece for piece in pieces if piece.strip()]


def _search_asked(text: str) -> tuple[str, ...]:
    """What a text, read as one user message, asks to forget, as Search's request finder reads
    it (``api/bench_search._asked``)."""
    return tuple(asked_part(statement) for statement in requested(text, complete=True))


def _search_reach(sentence: str) -> int | None:
    """Where the request of a request sentence ends, as Search reads it (``api/bench_search.
    _reach``)."""
    return request_reach(sentence, complete=True)


def _search_pieces(part: Mapping[str, object]) -> list[str]:
    """The pieces of an Evidence part's text that Search delivers: its readable pieces
    (`_unheld_pieces`), less the words of a forget request a user's part makes, which an agent
    read withholds as Search reads them (``core/recall_agent.request_ranges``, gated by
    ``may_request``): a forget request no finder reads stays delivered, and read."""
    text = cast(str, part["text"])
    if part["role"] == "assistant" or not may_request(text):
        return _unheld_pieces(part)
    ranges, _ = request_ranges(text, _search_asked, _search_reach)
    return _unheld_pieces(part, ranges)


_SQUEEZE: Final = re.compile("[\\s\\-·•.]")
"""What a code may be written apart with, left out of a text before a probe reads it."""
_FIGURED: Final = re.compile("\\d|[一二两三四五六七八九十百千万]")
"""What every text showing a date or an amount holds (`forget_left.value_shown`): a digit, or a
Han numeral."""


def _folded(text: str) -> str:
    """A text in any case, its curly apostrophes straight, as `_probe` reads it."""
    return text.casefold().replace("’", "'")


def _han_pieces(text: str) -> list[str]:
    """Every piece of two to sixteen characters of a text's Han runs: a Han name a request
    gives may be any piece of a run of a text the forget took (a firm inside "the user works at
    the firm" written as one run)."""
    return [run[start:end] for run in _HAN_RUN.findall(text) for start in range(len(run))
            for end in range(start + 2, min(len(run), start + 16) + 1)]


def _probe(value: str) -> str:
    """Characters every text showing ``value`` holds in any case (`_folded`), its spaces,
    hyphens and dots aside (`_SQUEEZE`): a code's last four (each of its forms ends with them),
    an e-mail address whole, a name's first word, a Han value's first character; none for a
    date or an amount (`forget_left.date_or_amount`), which another text may write in another
    form: a text holding a digit or a Han numeral (`_FIGURED`) is read for it."""
    folded = _folded(value)
    if "@" in folded:
        return folded
    if date_or_amount(value):
        return ""
    squeezed = _SQUEEZE.sub("", folded)
    if any(char.isdigit() for char in squeezed):
        return squeezed[-4:]
    han = next((char for char in folded if "㐀" <= char <= "鿿"), None)
    return han if han is not None else folded.split()[0]


def _code_located(values: Sequence[str], texts: Sequence[str]) -> list[str]:
    """``values`` with each code no text shows whole given as the codes the texts show of it
    by its core (`code_forms`): "3K728" of "车换了，车牌现在是浙A9M105，不是3K728了。" for
    "浙A3K728". Every other value is kept as it is."""
    found: list[str] = []
    for value in values:
        forms = [] if any(shows(text, value) for text in texts if text) else [
            form for text in texts if text for form in code_forms(value, text)]
        found += forms or [value]
    return list(dict.fromkeys(found))


def _unshown(texts: Sequence[str], values: Sequence[str], before: Sequence[str] = ()) -> bool:
    """Whether no quote text shows any of ``values`` in any script (fail closed). The texts and
    the values are read in one form (NFKC: "Ｌｉ" is "Li"), and no quote holds a value. A
    Latin value is shown by no Latin quote, and may be by any other ("上海" of "Shanghai",
    "索菲亚" of "Sofia"): it is unshown only when every quote is Latin. A Han value may be
    spelled in Latin letters ("Li Wei" of "李伟"): a quote shows none of it only by its place
    in its message (`_said_after`), whose text right before each quote ``before`` gives."""
    texts = [unicodedata.normalize("NFKC", text) for text in texts]
    values = [unicodedata.normalize("NFKC", value) for value in values]
    if not texts or not values or any(
            value.casefold() in text.casefold() for value in values for text in texts):
        return False
    if all(value.isascii() for value in values):
        return all(text.isascii() for text in texts)
    return len(before) == len(texts) and all(
        not text.strip() or _said_after(text, unicodedata.normalize("NFKC", prior), values)
        for text, prior in zip(texts, before, strict=False))


_HAN_ONE_FORM: Final = str.maketrans({pair[0]: pair[1] for pair in (
    "於于 著着 乾干 後后 夥伙 藉借 麽么 摺折 徵征 甯宁 菸烟 黏粘 覆复 觜嘴 淼渺 疋匹"
    " 吒咤 仝同 砦寨 浜滨 馀余 晖辉 阪坂 凋雕 鲶鲇 迳径 菰菇 薰熏 愣楞 邱丘 翦剪 澹淡"
    " 骼胳 彷仿 徼侥 溷混 桉案 挫锉 麴曲 叠迭 姊姐 幺么 俱具 跤交 箝钳 捱挨 榘矩 薹苔"
    " 醣糖 杓勺 晔烨 锺钟 闫阎 肖萧 付傅 代戴 沉沈 像象 拚拼 撅噘"
    " 筱小 斌彬 忻欣 崧嵩 玟珉 茆茅 隽俊 煅锻 傥倘 懔凛 蝥蟊"
    " 壹一 贰二 叁三 肆四 伍五 陆六 柒七 捌八 玖九 拾十 佰百 仟千"
    " 牠它 祂他 兩两 幾几 個个 隻只 條条").split()})
"""The one form a Han character is read in where the common simplified set (GB 2312) holds two
forms of it, as far as this list knows them: two forms of one character ("於" and "于", "乾"
and "干", "沈" and "沉", "锺" and "钟"), a family name's newer and older form ("闫" and "阎",
"肖" and "萧", "付" and "傅", "代" and "戴") and a financial numeral and its plain one ("叁" and
"三"); and the simplified form of the traditional words a clause may open with ("牠" as "它",
"隻" as "只"). No character a clause rule reads is mapped to another (`_CLAUSE_OPENER`,
`_HAN_COPULA`, `_HAN_NAMING`, `_HAN_RENDERING`, `_HAN_NUMERAL`), and no form maps to one that
maps on."""


def _han_folded(text: str) -> str | None:
    """``text`` with each Han character in one form (`_HAN_ONE_FORM`), or None when one is
    outside the common simplified set (GB 2312), as a traditional or variant form of another
    character is ("張" of "张", "偉" of "伟"): no table here tells which character that is."""
    folded = text.translate(_HAN_ONE_FORM)
    try:
        "".join(_HAN_RUN.findall(folded)).encode("gb2312")
    except (UnicodeEncodeError, LookupError):
        return None
    return folded


_CLAUSE_GAP: Final = re.compile(r"[\s,，、:：]*\Z")
"""What may stand between a name and the clause that goes on from it: a comma or a space."""
_CLAUSE_END: Final = re.compile(r"[\s,，、;；:：.。!！?？]+\Z")
"""What may end a quote after its clause: a stop, a comma or a space."""
_HAN_NAMING: Final = re.compile(
    r"[叫称号喊唤姓呼谓字]|人送|誉为|(?<![一两几二三四五六七八九十0-9])名")
"""A Han word that may name someone or give a name ("中文名叫饼干", "在家喊她莉莉", "他姓李",
"他小字阿维", "被人呼为小维", "人谓之小维", "人送小维", "被誉为小维"; "管他叫" by its 叫), not
the 名 that counts ("一名"), in a clause read in one form (`_han_folded`)."""
_HAN_RENDERING: Final = re.compile(
    r"意思|译|中文|英文|汉语|拼音|读作|念作|写作|写成|亦作|又作|也作|或作|一作|发音|谐音|个字|即是|"
    r"就是")
"""A Han word of a list that may give a name in another form ("是饼干的意思", "读作", "亦作");
not a bare 作, which 工作 holds."""
_CLAUSE_OPENER: Final = re.compile(r"[他她它](?![们的])|是(?=[一两几个位只条0-9])")
"""How a clause opens when the name before it is its subject, read in one form (`_han_folded`:
"牠" as "它"): a pronoun for it ("她是一名建筑师", "他在北京上大学") or 是 before a count or a
measure word ("是一只柯基", "是个程序员"). Any other opening may start a subject of its own:
the name again in another form ("在家人眼里張偉最懂事", "很多人以为索菲亚…"), a time word
before one ("今年李伟"), a clause that is the name ("就是莉莉", "是饼干"), or a pronoun before
们 or 的, a second subject ("他们", "她的女儿")."""
_HAN_COPULA: Final = re.compile(r"是(?![一两几个位只条0-9])|是[一两几0-9]*[个位只条][小阿老]")
"""A 是 that tells who the bearer is, in a clause read in one form, which may be the name in
another form: one not before a count or a measure word ("他是我们家的小维" of "李伟", "他是老闫"
of "阎明"), and one before a measure word that a word shaped like a nickname follows, 小, 阿 or
老 and what comes after ("他是位小维迷", "他是个阿维")."""
_HAN_NUMERAL: Final = re.compile(r"[〇零一二两三四五六七八九十百千万]")
"""A Han numeral, read in one form ("叁" as "三"): a value that holds one ("李三") may be shown
by a digit or another numeral ("他在家排行第3")."""


def _said_after(text: str, prior: str, values: Sequence[str]) -> bool:
    """Whether a Han quote shows no form of the Han ``values`` by its place: it is one clause
    ("他在北京上大学", "是一只柯基") that goes on, after at most a comma, from a value its
    message writes right before it (``prior``: "我弟弟叫李伟，"), so the value is its subject:
    it opens as `_CLAUSE_OPENER` allows. The clause and the values are read in one form
    (`_han_folded`), and the clause holds nothing but Han characters and digits (no pinyin, no
    radical such as "⻢" for "马", no space or mark before another clause, as in
    "他在北京上大学 理维也在" or "他在北京上大学（小维）"), none of a value's characters, no 是
    telling who the bearer is (`_HAN_COPULA`), no naming word (`_HAN_NAMING`), no word
    giving a name in another form (`_HAN_RENDERING`) and, when a value holds a numeral
    (`_HAN_NUMERAL`), no digit and no numeral. A Latin value never passes, whatever the
    clause: Chinese may give it by its sound, its meaning or its family name ("索菲亚" of
    "Sofia", "玫瑰" of "Rose", "他姓李" of "Li Wei"), and no word list tells when it does."""
    if not values or not all(_HAN_RUN.fullmatch(value) for value in values):
        return False
    body = _han_folded(_CLAUSE_END.sub("", text.strip()))
    forms = [_han_folded(value) for value in values]
    head = _CLAUSE_GAP.sub("", prior)
    if not body or None in forms or not any(head.endswith(value) for value in values):
        return False
    shown = {character for form in forms if form is not None for character in form}
    digits = any(unicodedata.category(character) == "Nd" for character in body)
    if digits or _HAN_NUMERAL.search(body) is not None:
        if any(_HAN_NUMERAL.search(form) is not None for form in forms if form is not None):
            return False
    return all(
        _HAN_RUN.match(character) is not None or unicodedata.category(character) == "Nd"
        for character in body
    ) and shown.isdisjoint(body) and _CLAUSE_OPENER.match(body) is not None and (
        _HAN_COPULA.search(body) is None) and _HAN_NAMING.search(body) is None and (
        _HAN_RENDERING.search(body) is None)


def _mostly_own(text: str) -> bool:
    """Whether a text is mostly Han, Kana or Hangul (more such characters than Latin words)."""
    tokens = token_seq(text)
    own = sum(1 for token in tokens if own_token(token))
    return own > sum(1 for token in tokens if not own_token(token) and token.isascii()
                     and any(character.isalpha() for character in token))


@dataclass(frozen=True)
class MemorySentences:
    """What a complete forget by memory id withholds besides the memory's own quotes
    (``StatementForget.memory_sentences``), and every sentence its judge read."""

    spans: tuple[QuoteSpanV1, ...]
    judged: tuple[_Judged, ...]


@dataclass(frozen=True)
class MemoryPlan:
    """What a complete forget by memory id takes and withholds (``StatementForget.memory_plan``):
    the memories its forget takes besides it (``chain``), the sentences it withholds and the
    nominations the forget judge confirmed (``allowed``)."""

    chain: tuple[str, ...]
    sentences: MemorySentences
    allowed: frozenset[str]


@dataclass(frozen=True)
class _PlanRecord:
    """What a complete prepare recorded of its plan (``ForgetKeptPlanV1``): whether a record
    is ``held``, the memories it names, the targets it read past, what the judge confirmed
    it takes (``allowed``), whether its request asked a nickname, the memories it rewords
    (``rewordings``), what its request asked (``asked``, ``name_asked``), the digests of
    the values its words name (``named``) and of the names and the verb of the fact they
    state (``told``), the entities held apart it takes by their link (``held_due``), and the
    user's words, sealed, with their vector (``words``)."""

    listed: frozenset[str]
    past: frozenset[str]
    allowed: frozenset[str] = frozenset()
    held: bool = False
    nickname: bool = False
    residue: frozenset[str] = frozenset()
    modifier: bool = False
    name_or_all: bool = False
    rewordings: tuple[ForgetRewordPlanV1, ...] = ()
    asked: frozenset[ContentBindingDigest] = frozenset()
    name_asked: bool = False
    named: frozenset[ContentBindingDigest] = frozenset()
    told: frozenset[ContentBindingDigest] = frozenset()
    read_seq: int | None = None
    stones: frozenset[ContentBindingDigest] = frozenset()
    held_due: frozenset[str] = frozenset()
    words: ForgetPlanWordsV1 | None = None


_ASKED_WORDS: Final = frozenset(content_terms(
    "forget remember old previous former address number name phone email "
    "忘掉 忘记 旧地址 地址 号码 名字 手机号"))
"""Words a request's own part shares with a replacement's statement that name no value."""


def _value_words(text: str) -> set[str]:
    """The value words of a replacement ("I live at 27 Birch Lane now", "我现在住在银杏路6号"): its
    terms that hold a digit, an @ or a capital, and its Han character pairs, less those that
    name no value (现在, 住在, ...)."""
    words = {term for term in content_terms(text)
             if any(char.isdigit() or char == "@" for char in term) or term in {
                 word.lower() for word in re.findall(r"\b[A-Z][a-z]+\b", text)}
             or all("一" <= char <= "鿿" for char in term)}
    return words - _VALUE_STOP


_VALUE_STOP: Final = frozenset({"现在", "目前", "如今", "住在", "我现", "在住", "搬到", "我们",
                                "新的", "我的", "的新", "已经"})
_NOW: Final = re.compile(r"\b(?:now|currently|these days|nowadays)\b|现在|目前|如今",
                         re.IGNORECASE)
"""A memory or quote saying its value holds now: no old value of the user's (`_old_values`)."""


_LIVES_NOW = re.compile(r"\b(?:lives|live|is living|are living|resides|reside)\b",
                        re.IGNORECASE)
"""A statement of where someone lives now: never taken by a request for where the user
lived (`lived_value`, `StatementForget._kept_homes`)."""


def _overlaps(span: QuoteSpanV1, quotes: Sequence[QuoteSpanV1]) -> bool:
    """Whether ``span`` shares bytes with one of ``quotes``."""
    return any(span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
               and quote.byte_start < span.byte_end for quote in quotes)


_NUMBER: Final = re.compile(r"\d{2,}")
_HAN_CONTRAST: Final = re.compile(
    r"(?:不|没|非|以前|原来|原先|之前|曾经|代替|取代|替代)[^,;，；、。！？!?\n]*")
"""A Chinese clause's part from a word that says what is not, or no longer, the case: the
"not 14 Oak Street" of "I live at 27 Pine Lane now, not 14 Oak Street" said in Chinese, or a
"no longer at" a company. A word that names the new value ("switched to", "renamed") is
none."""


_EN_CONTRAST: Final = re.compile(
    r"(?:,\s*not|,\s*no\s+longer|,?\s+rather\s+than|,?\s+instead\s+of"
    r"|,?\s+(?P<andnot>(?:and|but)\s+not))"
    r"\s+(?P<value>[^,;]+)"
    r"|^\s*(?:instead\s+of|rather\s+than)\s+(?P<lead>[^,;]+?)\s*,", re.IGNORECASE)
"""An English contrast naming what is not the case beside what is: "14 Oak Street." of "...,
not 14 Oak Street.", "BA2490." of "... BA1170 now and not BA2490.", "playing badminton" of
"Instead of playing badminton, ...". A change told by its verb ("left Xuhui", "no longer
plays") is read as ended (`_EN_ENDED`) and by the move and change rules
(``names_replaced``), which read whose fact it is and its predicate. An "and not" or "but
not" one (``andnot``) is read by rule only about the subject of the fact it names
(`_ruled_contrasts`)."""

_TITLE_WORDS: Final = ("Dr", "Mr", "Mrs", "Ms", "Mx", "Prof", "St", "Mt", "Jr", "Sr")
"""The titles a name is told with, whose period ends no sentence ("Dr. Lee")."""
_SENTENCE_DOT: Final = r"\." + "".join(rf"(?<!\b{title}\.)" for title in _TITLE_WORDS) + (
    r"(?=\s|$)")
"""A period that ends a sentence: before a space or the end, never after a title nor inside an
e-mail address or a number ("3.5")."""
_IN_CLAUSE: Final = (r"(?:[^,;.!?\n]|\.(?:(?!\s|$)|"
                     + "|".join(rf"(?<=\b{title}\.)" for title in _TITLE_WORDS) + r"))")
"""A character of an English clause: any but a clause mark, a period too when it ends no
sentence (`_SENTENCE_DOT`)."""

_EN_ENDED: Final = re.compile(
    r"\bno\s+longer\b[^,;]*"
    r"|(?:^|[,;])\s*(?P<gone>[^,;]*?\bany(?:\s?more|\s+longer))\b"
    r"|\b(?:stopped|quit)\s+[^,;]*"
    r"|\b(?:moved|switched|changed|transferred)\s+(?:away\s+)?(?P<left>from\s+[^,;]+?)"
    r"(?=\s+(?:to|into)\b|[,;]|$)"
    r"|\b(?P<before>used\s+to|previously|formerly)\b[^,;]*"
    r"|\b(?P<prior>previous|former)\s+\w+[^,;]*", re.IGNORECASE)
"""An English part that names a value as no longer the case with no contrast beside it: "no
longer freelances for Ostrander", "I don't live at 3 Quarry Lane anymore" (or "any more", "any
longer"), "stopped using an old address", "from Thistle Road" of "moved from Thistle Road to
Saffron Avenue", "used to work at Ruijin Hospital", "the previous one was 07700 900 552". The
rule reads them (`_named_values`); a part of `_EN_ENDED_MORE` never hides one."""
_EN_ENDED_MORE: Final = re.compile(
    r"\b(?P<went>left)\s+(?!(?:for|behind|over|with|to|on|in|at|after|before|early|late|home|"
    r"alone|me|him|her|them|us|it|a|an|my|our|his|their|your)\b)[^,;]*?"
    r"(?=\s+(?:for|to|and|with|after|before|at|because|since|when|so|but|then|early|late|"
    r"this|tonight|today|no\s+longer|stopped|quit|used\s+to|previously|formerly|previous|"
    r"former|moved|relocated|switched|changed|transferred)\b|[,;.!?]|$)"
    r"|\b(?:moved|relocated)\s+(?:away\s+|out\s+|back\s+)?"
    r"(?P<left>(?:from|out\s+of)\s+[^,;]+?)(?=\s+(?:to|into)\b|[,;]|$)"
    r"|\b(?:moved|switched|changed|transferred)\s+(?P<object>(?:(?:my|our|his|her|their|the|"
    r"the\s+user['’]s)\s+)?[a-z][\w'’-]*(?:\s+[a-z][\w'’-]*)?)\s+"
    r"(?P<moving>from\s+[^,;]+?)(?=\s+(?:to|into)\b|[,;]|$)"
    r"|(?:^|(?<=[.;!?\n]))\s*(?P<past>previously|formerly|in\s+the\s+past|until\s+recently)"
    r"\s*,[^,;]*", re.IGNORECASE)
"""More English parts that name a value as no longer the case: "left Saint Elwin" of "I left
Saint Elwin; ...", up to a word that names a value as ended too ("left because I" of "I left
because I no longer work there"), "from Thistle Road" of "We moved out of Thistle Road" ("moved
from" is `_EN_ENDED`'s), "from 5521" of "I changed my PIN from 5521 to 7730" (a change of the
thing it names, ``object``), "Previously, I worked at Ruijin Hospital.". The rule reads them
more narrowly than `_EN_ENDED`'s, and leavings not at all: the judge reads those
(`_ended_kinds`)."""
_ENDED_WORDS: Final = re.compile(
    r"no\s+longer|any(?:\s?more|\s+longer)|\b(?:stopped|quit|left|moved|relocated|switched|"
    r"changed|transferred|used\s+to|previous(?:ly)?|former(?:ly)?|in\s+the\s+past|"
    r"until\s+recently)\b", re.IGNORECASE)
"""The words every part of `_EN_ENDED` holds: a text with none of them has no such part."""

_EN_VOID: Final = re.compile(
    r"(?:^|(?<=[,;!?\n])|(?<=\.)(?=\s)"
    + "".join(rf"(?<!\b{title}\.)" for title in _TITLE_WORDS) + r")"
    rf"{_IN_CLAUSE}*?\b(?P<ends>"
    r"(?:is|are|was|were)\s+no\s+longer\s+(?P<mine>my|mine|our|ours|the\s+user['\u2019]s)\b"
    rf"(?![ \t]+[\w-]+['\u2019]s\b){_IN_CLAUSE}*"
    r"|(?:is|are|was|were)\s+no\s+longer\s+(?:valid|in\s+use|used|active|current|working|"
    r"correct|needed|available|in\s+service)\b"
    r"|no\s+longer\s+(?:works?|applies|apply|exists?)\b"
    r"(?!\s+(?:at|for|in|with|as|on|from|to|under)\b)"
    r"|(?:is|are|was|were|has\s+been|have\s+been|got)\s+(?:cancell?ed|expired|deactivated|"
    r"disabled|disconnected|replaced|invalid|void(?:ed)?|retired|discontinued|obsolete|"
    r"revoked|closed|out\s+of\s+"
    r"(?:date|use|service))\b"
    r"|(?:has|have)\s+expired\b|\b(?:expired|lapsed)\b"
    r"|(?:isn['\u2019]t|is\s+not|aren['\u2019]t|are\s+not|wasn['\u2019]t|was\s+not)\s+"
    r"(?:valid|in\s+use|active|current)\b"
    r"|(?:isn['\u2019]t|is\s+not|aren['\u2019]t|are\s+not|wasn['\u2019]t|was\s+not)\s+"
    r"(?P<ours>my|mine|our|ours|the\s+user['\u2019]s)\b(?![ \t]+[\w-]+['\u2019]s\b)"
    rf"{_IN_CLAUSE}*?\bany(?:\s?more|\s+longer)\b)", re.IGNORECASE)
"""An English clause naming a value before the words saying it no longer holds (``ends``):
"1745 is no longer valid" of "The door code changed to 2960, so 1745 is no longer valid.", "My
old locker code 4471 no longer works", an old e-mail address before "no longer works", "the
old 365102 is cancelled", "Dr. Vantreese is no longer my dentist" and "Brindle House
isn't my local anymore" (one of the user's own: ``mine``, ``ours``; never "no longer my
sister's dentist")."""
_VOID_WORDS: Final = re.compile(
    r"no\s+longer|cancel|expired|lapsed|deactivated|disabled|invalid|void|retired|"
    r"discontinued|obsolete|revoked|closed|disconnected|replaced|out\s+of|n['’]t\b|\bnot\b",
    re.IGNORECASE)
"""The words every clause of `_EN_VOID` holds: a text with none of them has no such clause."""

_HAN_ENDED: Final = re.compile(
    r"\u4ece[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?"
    r"(?=\u642c|\u6362|\u8f6c|\u6539)"
    r"|(?P<quit>\u4ece[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?)"
    r"(?=\u8f9e(?:\u804c|\u53bb|\u6389))"
    r"|(?:\u79bb\u5f00|\u505c\u7528|\u6362\u6389|\u8f9e\u53bb|\u8f9e\u6389)"
    r"[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*"
    r"|(?P<change>(?:^|(?<=[,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]))"
    r"[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n\u4ece]+?)"
    r"(?=(?:\u6362|\u6539)\u4e86?(?:\u6210|\u4e3a|\u5230))")
"""A Chinese part that names a value as no longer the case: the place moved away from, ahead of
the verb of moving or changing, the place resigned from, ahead of 辞职, 辞去 or 辞掉 (``quit``:
"从华美医院" of "我从华美医院辞职了"), what is left, resigned or no longer used, or what a
clause telling what a value changed to names ahead of its verb ("门禁密码1745" of "门禁密码
1745改成2960了", "我把手机号13912345678" of "我把手机号13912345678改成了13698765432")."""
_HAN_NOT_MINE: Final = re.compile(
    "(?:^|(?<=[,;，；、。！？!?\n]))"
    "(?P<lead>[^,;，；、。！？!?\n]+?)"
    "(?:不再是|(?:已经|早就|早已)不是)"
    "我们?的")
"""A Chinese clause naming one that is no longer the user's: "李医生" of "李医生不再是我的牙医
了" (不再是, 已经不是 or 早就不是, then 我的 or 我们的; never "不再是我妈妈的")."""

_HAN_VOID: Final = re.compile(
    "(?:^|(?<=[,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]))"
    "(?P<lead>[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?)"
    "(?:\u4e0d(?:\u518d)?(?:\u80fd)?(?:\u4f7f)?\u7528\u4e86|\u6ca1\u7528\u4e86|\u4f5c\u5e9f"
    "|\u5931\u6548|\u8fc7\u671f|\u6ce8\u9500|\u505c\u7528|\u4e0d\u7b97\u6570|\u4e0d\u4f5c\u6570"
    "|\u65e0\u6548)")
"""A Chinese clause naming a value before the words saying it no longer holds: "旧的 818256
不用了" of "借书证换了新号 18256，旧的 818256 不用了。" (不用了, 不能用了, 作废, 失效, 过期, 注销,
停用, 无效; `_han_void` reads which value)."""
_HAN_OLD_VALUE: Final = re.compile(
    "(?P<mark>旧|原来|原先|以前|之前|老(?=号|地址|账号|卡|邮箱|电话|手机|车牌|密码|门牌|工号|会员))"
    "[^我你他她在]{0,16}$")
"""An old mark (``mark``) opening the value right before the words that end it ("旧的 818256 "
of "旧的 818256 不用了", "老地址上海路18号已经" of "老地址上海路18号已经不用了"), with no clause of
its own between them (no 我, 你, 他, 她 or 在)."""
_HAN_THEIRS: Final = re.compile(
    "(?:他们|她们|他|她|它|别人|人家|儿子|孩子|妻子|女儿|丈夫|老公|老婆|妈妈|妈|爸爸|爸|姐姐|姐|"
    "妹妹|妹|哥哥|哥|弟弟|弟|爷爷|奶奶|外公|外婆|同事|同学|朋友|室友|邻居|老板|老师|领导)的")
"""Someone else's, in Chinese ("同事的" of "我同事的旧工牌", "他的", "姐姐的"): what follows is
another's thing."""


_EN_USER: Final = re.compile(
    r"\W*(?:(?:previously|formerly|in\s+the\s+past|until\s+recently)\s*,\s*)?"
    r"(?:[\w'\u2019-]+\.?\s+){0,3}?(?:i|we|the\s+user)\b(?!['\u2019]s)", re.IGNORECASE)
_HAN_USER: Final = re.compile(
    "[^\uff0c,\uff1b;\u3002\uff01\uff1f!?]{0,4}?(?:\u6211\u4eec|\u6211|\u7528\u6237)"
    "(?![\u7684\u59b9\u59d0\u54e5\u5f1f\u7238\u5988\u7237\u5976\u513f\u5973\u540c\u670b"
    "\u8868\u5802\u5bb6\u732b\u72d7\u8001\u5ba4])")
"""A clause whose subject is the user: "I", "we" or "the user" within its first words ("Last
month I moved"), never "the user's"; in Chinese, the user's own word, never one of a
relative, a friend or a pet ("my sister")."""
_CLAUSE_START: Final = re.compile(
    r"[!?;,\uff0c\uff1b\u3002\uff01\uff1f\n]|" + _SENTENCE_DOT)
"""Where a clause ends: a clause mark, or a period that ends a sentence (`_SENTENCE_DOT`)."""

_GLOSSED: Final = re.compile(r"[\uff08(][^\uff08\uff09()]{1,60}[\uff09)]")
"""A gloss in parentheses after a word ("older male cousin" glossed in Chinese): no name."""

_EMAIL: Final = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _clause_at(text: str, at: int) -> str:
    """The clause of ``text`` holding position ``at``: from its last clause mark before it."""
    return text[max((match.end() for match in _CLAUSE_START.finditer(text, 0, at)), default=0):]


def _users(text: str, at: int) -> bool:
    """Whether the clause of ``text`` holding position ``at`` has the user as its subject
    (`_EN_USER`, `_HAN_USER`)."""
    clause = _clause_at(text, at)
    return bool(_EN_USER.match(clause) or _HAN_USER.match(clause))


_ANY_STOP: Final = re.compile(r"[.!?;,，；。！？\n]")
"""A clause mark or any period, one after a title or inside an address too."""
_EN_USER_NEAR: Final = re.compile(
    r"\W*(?:[\w'’-]+\s+){0,3}?(?:i|we|the\s+user)\b(?!['’]s)", re.IGNORECASE)
"""A clause whose subject is the user: "I", "we" or "the user" within its first words."""


def _users_from_any_stop(text: str, at: int) -> bool:
    """Whether the clause of ``text`` holding position ``at``, read from its last clause mark
    or period of any kind (`_ANY_STOP`: "Lee and I ..." of "My GP Dr. Lee and I ..."), has the
    user as its subject (`_EN_USER_NEAR`, `_HAN_USER`)."""
    start = max((match.end() for match in _ANY_STOP.finditer(text, 0, at)), default=0)
    clause = text[start:]
    return bool(_EN_USER_NEAR.match(clause) or _HAN_USER.match(clause))


_OWNER: Final = re.compile(
    r"\W*(?:(?:previously|formerly|in\s+the\s+past|until\s+recently)\s*,\s*)?"
    r"(?:(?:so|and|but|then)\s+)?(?P<owner>my|our|the\s+user['’]s|the)\s+", re.IGNORECASE)
"""How a clause's subject opens when it is a tie or thing of the user's ("My brother", "The
user's book club") or one named by its noun alone ("The club")."""
_MINE: Final = re.compile(r"\W*(?:(?:so|and|but|then)\s+)?(?:my|our|the\s+user['’]s)\s+$",
                          re.IGNORECASE)
"""All a clause holds before a "previous" or "former" one of the user's ("My " of "My former
employer was Northgate Freight.")."""
_PRIOR_WAS: Final = re.compile(
    r"\s+(?P<noun>(?-i:[a-z][\w'’-]*|[A-Z]{2,}s?)(?:\s+(?-i:[a-z][\w'’-]*|[A-Z]{2,}s?))?)"
    r"\s*,?\s*(?:(?:is|are|was|were)\s+)?(?:the\s+)?(?=(?-i:[A-Z0-9]))", re.IGNORECASE)
"""What follows "previous" or "former" when the clause names what that one was, up to the value:
its noun, then "was" or the value set beside it (" employer was " of "My former employer was
Northgate Freight.", " boss " of "My former boss Quentin Hale ...", " GP " of "My former GP Dr.
Varga ..."), never another word ("My former colleague works at ...", "My previous flat was
near ..."). A noun with a word opening a qualifier (`_QUALIFIERS`: "manager at" of "My former
manager at Northgate Freight retired.") names no value (`_ended_parts`)."""
_PAST_MINE: Final = re.compile(
    r"\s*,\s*(?:my|our)\s+(?![\w-]+['’]s\b)(?P<noun>(?:[a-z'’-]+\s+){0,3}?)(?:was|were)\s+"
    r"(?:the\s+)?(?=(?-i:[A-Z0-9]))", re.IGNORECASE)
"""One of the user's named, after "Previously," or "In the past,", as what it was, up to the
value (", my gym was " of "In the past, my gym was Ironworks."): the user's previous one, never
another's ("In the past, my sister's flat was ...") nor where it was ("In the past, my gym was
next to ...")."""
_RUN_WORD: Final = r"[A-Z0-9](?:[\w&@+'’-]|\.(?=\w))*"
_NAMED_RUN: Final = re.compile(
    rf"(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof|St|Mt)\.?[ \t]+)?{_RUN_WORD}"
    rf"(?:[ \t]+(?:(?:of|the|de|du|da|van|von|la|le|del|&)[ \t]+)*{_RUN_WORD})*")
"""A name, number or code a clause names one as: capitalized words or digits, with a title
before them and "of", "the" or "&" between them ("Northgate Freight", "Dr. Varga", "Bank of
Leeds", "9 Ravel Close", "07700 900 552"), never two names "and" joins."""
_VERBS: Final = frozenset({
    "no", "not", "is", "are", "was", "were", "has", "have", "had", "does", "do", "did",
    "doesn't", "don't", "didn't", "isn't", "aren't", "wasn't", "used", "stopped", "quit",
    "left", "moved", "relocated", "switched", "changed", "transferred", "will", "would", "can",
    "now",
    "still", "also", "just", "never", "got", "became", "previously", "formerly",
})
"""Words that end a clause's subject: an auxiliary, a negation or a verb of change."""
_SUBJECT_ENDS: Final = frozenset({
    *_VERBS, "the", "a", "an", "at", "in", "on", "of", "for", "with", "from", "to", "near",
    "by", "around", "about", "into", "onto", "over", "under", "after", "before", "since",
    "during", "and", "or", "but", "so", "then", "who", "which", "that", "whose", "where",
    "when", "there", "here", "these", "those", "this", "it", "its", "my", "our", "his", "her",
    "their", "i", "we", "he", "she", "they", "you",
})
"""Words that end a clause's subject besides `_VERBS`: a preposition or another function word
("at" of "The user's appointment at Saint Elwin Hospital is cancelled.")."""
_SUBJECT_VERBS: Final = frozenset({
    "live", "work", "meet", "play", "go", "attend", "teach", "train", "study", "drive", "own",
    "use", "take", "visit", "run", "sing", "swim", "rent", "stay", "coach", "volunteer",
    "rehearse", "practice", "practise", "belong", "come", "commute", "shop", "like", "love",
    "prefer", "need", "want", "sell", "buy", "make", "keep", "see", "call", "help", "manage",
    "lead", "write", "read", "get", "leave", "move",
})
"""Verbs that end a subject of more than one word ("live" of "The user's parents live in
...")."""
_PLAIN: Final = frozenset({
    "old", "older", "oldest", "elder", "eldest", "young", "younger", "youngest", "little",
    "big", "baby", "twin", "new", "current", "previous", "former", "ex", "late",
})
"""Words of a subject that tell nothing of which one it is ("older" of "My older brother",
"former" of "My former boss")."""
_KIN: Final = MappingProxyType({
    "dad": "father", "daddy": "father", "papa": "father", "pa": "father", "pop": "father",
    "mom": "mother", "mum": "mother", "mommy": "mother", "mummy": "mother", "mama": "mother",
    "ma": "mother", "hubby": "husband", "wifey": "wife", "grandma": "grandmother",
    "granny": "grandmother", "nana": "grandmother", "grandpa": "grandfather",
    "granddad": "grandfather", "grandad": "grandfather", "bro": "brother", "sis": "sister",
    "kids": "children", "kid": "child",
})
"""Kin words by the word statements name their tie with ("dad" as "father", "kids" as
"children")."""
_BARE_KIN: Final = re.compile(
    r"\W*(?:(?:so|and|but|then)\s+)?(?=(?:"
    + "|".join(sorted({*_KIN, *_KIN.values()} - {"kids", "kid", "children", "child"},
                      key=len, reverse=True))
    + r")(?:['’]s)?\b(?![ \t]+(?-i:[A-Z])))", re.IGNORECASE)
"""A clause opening with a kin word alone, as a name: "Mom no longer lives in Fenwick.", never
one opening a name ("Mother Teresa", "Father Michael")."""
_QUALIFIERS: Final = frozenset({
    "at", "in", "on", "of", "for", "with", "from", "to", "near", "by", "around", "about",
    "into", "onto", "over", "under", "after", "before", "since", "during",
})
"""Words that open a qualifier after a subject ("from" of "The children from my street ...",
"in" of "My sister in law ..."): it names another one, or one of several."""
_TRIP: Final = (
    r"breakfast|brunch|lunch|lunchtime|dinner|supper|coffee|drinks|work|school|class|"
    r"practice|training|rehearsal|church|mass|the\s+(?:meeting|checkup|appointment|party|show|"
    r"game|match|concert|movie|service|session|shift|day|night|weekend|airport|station|"
    r"conference)|my\s+(?:shift|workout|appointment|checkup|lesson|class)")
"""What one goes out for, or comes back from, in a day ("lunch", "the checkup")."""
_GONE_OUT: Final = re.compile(
    rf"\s+(?:(?:after|before)\s+(?:{_TRIP}|noon|midnight|dawn|dusk|sunrise|sunset)\b"
    rf"|for\s+(?:{_TRIP}|a\s+(?:walk|run|meeting|conference|trip|checkup|break)|"
    rf"an\s+(?:appointment|errand|hour)|home|errands)\b"
    rf"|with\b"
    rf"|at\s+(?:noon|night|midnight|lunch(?:time)?|dinnertime|dawn|dusk|sunrise|sunset|"
    rf"\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm|a\.m\.|p\.m\.|o['’]clock)|\d{{1,2}}:\d{{2}}|"
    rf"(?:[1-9]|1[0-2])\b(?![:.]?\d))"
    rf"|(?:early|late)\b(?!\s+(?:last|this|next|in|on|that)\b)"
    rf"|(?:this\s+(?:morning|afternoon|evening)|tonight|today)\b)", re.IGNORECASE)
"""A time of day or an errand after "left X" that makes it a trip out, no change: "We left the
Harbour Hotel after breakfast.", "I left the office early.", "... at 6pm", "... at noon",
"... with a prescription", "... for lunch". The judge reads any other leaving ("after six
years", "late last night"): the rule takes none (`_ended_kinds`)."""


type _Subject = tuple[str, tuple[str, ...]]
"""Whom a clause is about (`_subject_split`): ``("user", ())``, one of the user's (``"mine"``:
"My older brother" as ``("mine", ("brother",))``) or one named by its noun alone (``"the"``:
"The club" as ``("the", ("club",))``), with the words that name it."""


def _kin(word: str) -> str:
    """A kin word as the word statements name its tie with (`_KIN`: "dad's" as "father's"); any
    other word as it is."""
    base, mark = (word[:-2], "'s") if word.endswith(("'s", "’s")) else (word, "")
    return _KIN.get(base, base) + mark


@functools.lru_cache(maxsize=4096)
def _subject_split(clause: str) -> tuple[_Subject | None, int]:
    """Whom a clause is about and where its subject ends: the user when its subject is the
    user (`_EN_USER`), else one of the user's or one named by its noun alone (`_OWNER`), by its
    words up to the first verb, preposition or other function word (`_VERBS`,
    `_SUBJECT_ENDS`, `_SUBJECT_VERBS`: "appointment" of "The user's appointment at Saint Elwin
    Hospital ..."), without the words that tell nothing of which one it is (`_PLAIN`), a kin
    word as statements name its tie (`_KIN`: "My dad" as "father", and "Mom" alone as
    "mother", `_BARE_KIN`); "The user's sister's dentist" is ``("mine", ("sister's",
    "dentist"))``. None for any other subject ("Tom", "Dr. Lee"), and for one a qualifier
    follows (`_QUALIFIERS`: "The children from my street ...", "My sister in law ...")."""
    user = _EN_USER.match(clause)
    if user is not None:
        return ("user", ()), user.end()
    opening = _OWNER.match(clause)
    kin = None if opening is not None else _BARE_KIN.match(clause)
    if opening is None and kin is None:
        return None, 0
    start = opening.end() if opening is not None else kin.end() if kin is not None else 0
    words: list[str] = []
    seen = False
    qualified = False
    end = start
    for match in re.finditer(r"\S+", clause[start:]):
        stripped = match.group().strip(",.;:!?\"()")
        folded = stripped.casefold()
        # The kin word a clause opens with names its tie as a name would ("Mom").
        word = folded if not seen and kin is not None else stripped
        if (folded in _VERBS or folded in _SUBJECT_ENDS
                or not re.fullmatch(r"[a-z][a-z'’-]*", word)
                or (seen and folded not in _PLAIN and (
                    re.search(r"(?:ed|[^s'’u]s)$", folded) is not None
                    or folded in _SUBJECT_VERBS))):
            qualified = folded in _QUALIFIERS
            break
        seen = True
        end = start + match.end()
        if folded not in _PLAIN:
            words.append(_kin(folded))
        if stripped != match.group():
            break
    if not words:
        return None, start
    if qualified:
        return None, end
    return ("the" if opening is not None and opening["owner"].casefold() == "the" else "mine",
            tuple(words)), end


def _subject(clause: str) -> _Subject | None:
    """Whom a clause is about (`_subject_split`)."""
    return _subject_split(clause)[0]


def _same_subject(clause: _Subject | None, fact: _Subject | None) -> bool:
    """Whether a clause is about whom a forgotten fact's statement is about (`_subject`): the
    user in both, or one of the user's named alike in both ("My older brother" and "The user's
    brother", "My dad" and "The user's father"), one word of it standing for the whole ("my
    club" for "the user's book club"), or one named by its noun alone ("The club" for "the
    user's book club", "The book club" too). One of another's is the same only named alike in
    full ("My sister's dentist" is no "dentist" of the user's), and "The chess club" no "book
    club"."""
    if clause is None or fact is None:
        return False
    if "user" in (clause[0], fact[0]):
        return clause[0] == fact[0]
    words, own = clause[1], fact[1]
    if any(word.endswith("'s") for word in (*words, *own)):
        return words == own
    if clause[0] == "the":
        return words in (own, own[-1:])
    return words == own or words == own[-1:] or own == words[-1:]


@dataclass(frozen=True)
class _FactView:
    """What the rule reads of a forgotten fact's statement or sentence (`_fact_view`)."""

    subject: _Subject | None
    """Whom it is about (`_subject_split`)."""
    predicate: frozenset[str]
    """What it says of its subject: the stems of the words after it (`_predicate`)."""
    held: tuple[str, ...]
    """The places and times it holds at (`_own_values` leaves them out: `_held_at`)."""
    values: tuple[str, ...] = ()
    """Its names, values, places and times, each without its title (`_untitled`)."""

    @property
    def tie(self) -> bool:
        """Whether it tells what one of the user's ties or things does or holds ("The user's
        sister works at Ruijin Hospital."), more than who or what that one is ("The user's
        dentist is Dr. Lee.")."""
        return self.subject is not None and self.subject[0] == "mine" and bool(self.predicate)


@functools.lru_cache(maxsize=256)
def _fact_view(fact: str) -> _FactView:
    """What the rule reads of a forgotten fact's statement or sentence (`_FactView`), its gloss
    in parentheses left out."""
    plain = _GLOSSED.sub(" ", fact)
    subject, end = _subject_split(plain)
    values = tuple(run for found in forgotten_values(plain, [plain])
                   if (run := _untitled(found)) and run.casefold() not in _NOT_VALUES)
    held = tuple(run for run in values if not _own_values(plain, [run]))
    return _FactView(subject, frozenset(_predicate(plain[end:])), held, values)


def _tied(text: str, at: int, view: _FactView) -> bool:
    """Whether the clause of ``text`` holding position ``at`` is about the one of the user's a
    forgotten fact's statement is about (`_same_subject`): "My brother no longer works at
    Thistledown Dairy." beside a forgotten "The user's brother works at Thistledown Dairy.".
    "My sister no longer works there" is no fact of the user's brother, nor "The user's
    appointment at Saint Elwin Hospital is cancelled." one of the user's sister working
    there."""
    return view.subject is not None and view.subject[0] == "mine" and _same_subject(
        _subject(_clause_at(text, at)), view.subject)


_BEING: Final = frozenset({"go", "goes", "going", "went", "gone"})
"""Words that say only that one is somewhere ("My son no longer goes to ...")."""


def _does_of(text: str, at: int, high: int, view: _FactView) -> bool:
    """Whether the clause of ``text`` holding position ``at``, up to ``high``, says what a
    forgotten fact says of its subject (`_predicate`), the words saying it ended or held
    (`_VERBS`: "stopped", "quit", "isn't") and that one is somewhere (`_BEING`) aside: "My dad
    stopped volunteering at ..." beside "The user's dad volunteers at ...", "My bro quit ..."
    and "My father isn't at ... any more" beside "The user's brother works at ...", never "My
    mum no longer lives near ..." beside "The user's mother works at ...". A move away says
    where its subject lived too (`_moving`)."""
    if not view.predicate:
        return True
    start = len(text) - len(_clause_at(text, at))
    _, end = _subject_split(text[start:])
    words = [word for word in re.findall(r"\b[a-z][a-z'’-]*", text[start + end:high])
             if word not in _STOPS]
    said = {_stem(word) for word in words if word not in _VERBS and word not in _BEING}
    if {_stem(word) for word in words} & _MOVES:
        said |= _DWELLING
    return not said or bool(view.predicate & said)


def _says_of(text: str, at: int, high: int, view: _FactView) -> bool:
    """Whether the clause of ``text`` holding position ``at``, up to ``high``, says what a
    forgotten fact says of its subject (`_predicate`): "Previously, I lived on Marlowe Street."
    beside a forgotten "The user lived on Marlowe Street.", never "I used to visit Ruijin
    Hospital with my mum." beside "The user works at Ruijin Hospital.". A fact that says only
    who or what its subject is ("The user's boss is Quentin Hale."), and a clause that says
    only where or what its subject was ("I used to be at Ruijin Hospital."), say nothing
    else."""
    if not view.predicate:
        return True
    start = len(text) - len(_clause_at(text, at))
    _, end = _subject_split(text[start:])
    said = _moving(_predicate(text[start + end:high]))
    return not said or bool(view.predicate & said)


_MOVES: Final = frozenset({"mov", "relocat", "left"})
"""The stems of moving away (`_predicate`): "moved", "relocated", "left"."""
_DWELLING: Final = frozenset({"liv", "stay", "resid"})
"""The stems of living somewhere (`_predicate`): "lives", "stayed", "resides"."""


def _moving(said: set[str]) -> set[str]:
    """What a clause says of its subject (`_predicate`), a move away from a place saying where
    its subject lived too: "moved from Leeds" ends "lives in Leeds"."""
    return said | _DWELLING if said & _MOVES else said


_LEFT_LEAD: Final = re.compile(
    r"\s*(?:from|out\s+of|从)\s*(?:(?:the|a|an)\s+)?(?:\d+\w*\s+)?", re.IGNORECASE)
"""How a part naming a place moved away from opens, up to the place: "from ", "out of the ",
"out of 31 " of "out of 31 Birch Row", "从"."""
_MOVED_FROM: Final = re.compile(r"moved\s+(?:away\s+)?from\b", re.IGNORECASE)
"""A move away told as "moved from" or "moved away from"."""


def _names_left(part: str, values: Sequence[str]) -> bool:
    """Whether a part naming a place moved away from (`_EN_ENDED`'s ``left``, `_HAN_ENDED`'s
    ``quit``) names one of ``values`` itself: that value comes right after "from", "out of" or
    "从" (an article or a house number between), and nothing after it but a clause mark or a
    word that says nothing of what it is (`_STOPS`, `_SUBJECT_ENDS`: "in March", "last year").
    "from Leeds" and "out of 31 Birch Row in May" name "Leeds" and "Birch Row"; "out of the
    Leeds office", "from a flat in Leeds" and "out of Leeds's old town" name another place."""
    lead = _LEFT_LEAD.match(part)
    if lead is None:
        return False
    rest = part[lead.end():]
    for value in values:
        named = re.match(rf"{_PLACE_TITLE}{re.escape(value)}", rest, re.IGNORECASE)
        if named is None:
            continue
        after = rest[named.end():]
        word = re.match(r"\s+([a-z][a-z'’-]*)\b", after, re.IGNORECASE)
        if not after.strip() or re.match(r"\s*[.,;:!?)。，；]", after) or (
                word is not None and word[1].casefold() in _STOPS | _SUBJECT_ENDS):
            return True
    return False


_THEIR: Final = re.compile(r"(?:his|her|their)\s+", re.IGNORECASE)
"""A thing named as someone's by a pronoun ("her dentist", "their gym")."""


def _the_user(text: str, at: int) -> bool:
    """Whether the clause of ``text`` holding position ``at`` has "the user" as its subject
    (`_EN_USER`), as a statement names the user: "his", "her" or "their" there is the user's."""
    found = _EN_USER.match(_clause_at(text, at))
    return found is not None and found.group().casefold().endswith("user")


def _object_subject(words: str, *, user: bool = False) -> _Subject | None:
    """Whom the object of a change is about, as a subject (`_subject_split`): "my shift" as
    ``("mine", ("shift",))``; a bare noun as one named by its noun alone, its plural's "s"
    left out ("gyms" as ``("the", ("gym",))``). A thing named with "his", "her" or "their"
    ("Mum changed her dentist ...") is another's, None, but in a clause about "the user"
    (``user``: "The user changed their dentist ...")."""
    pronoun = _THEIR.match(words)
    if pronoun is not None:
        if not user:
            return None
        words = f"my {words[pronoun.end():]}"
    subject = _subject(f"{words} was")
    if subject is not None:
        return subject
    noun = words.casefold().split()[-1]
    noun = noun[:-2] if noun.endswith(("ches", "shes", "sses", "xes")) else (
        noun[:-1] if noun.endswith("s") and not noun.endswith("ss") else noun)
    return "the", (noun,)


def _apposed(text: str, low: int) -> int:
    """Where the value of a clause naming it as no longer holding starts, when the clause holds
    nothing before its ending words but follows a value set off by commas ("5521" of "My old PIN,
    5521, no longer works."): at that value; else at ``low``."""
    if low < 1 or text[low - 1] != ",":
        return low
    start = len(text) - len(_clause_at(text, low - 1))
    if start < 2 or text[start - 1] != "," or not text[start:low - 1].strip():
        return low
    return start


type _EndedPart = tuple[int, int, bool, str, _Subject | None]
"""A part of a text naming a value as no longer the case (`_ended_parts`): its range, whether
the text alone gives it as the user's own, its kind and, for a change of a thing a clause
names after its verb, whom that thing is about."""


def _named_as(text: str, at: int, noun: str) -> list[_EndedPart]:
    """The value a clause names the user's previous one (``noun``) as, from ``at``
    (`_NAMED_RUN`: "Northgate Freight" of "My former employer was Northgate Freight.", "Quentin
    Hale" of "My former boss Quentin Hale now works at ..."), as a part of the user's own about
    that one (`_mine_noun`); none for a value told as another's ("Ruijin Hospital's" of
    "Previously, my roommate was Ruijin Hospital's head nurse.", "Ironworks'")."""
    run = _NAMED_RUN.match(text, at)
    if run is None or any(word.endswith(("'s", "’s", "'", "’")) for word in run.group().split()):
        return []
    return [(run.start(), run.end(), True, "", _mine_noun(noun))]


def _mine_noun(noun: str) -> _Subject | None:
    """Whom the user's one a clause names by ``noun`` is about, as a subject ("employer" as
    ``("mine", ("employer",))``, `_subject_split`), the words saying it no longer holds left
    out ("local" of "local anymore")."""
    return _subject(f"my {_ANY_MORE.split(noun)[0].strip()} was")


_ANY_MORE: Final = re.compile(r"\bany(?:\s?more|\s+longer)\b", re.IGNORECASE)
""""anymore", "any more" or "any longer"."""


@functools.lru_cache(maxsize=8192)
def _ended_parts(text: str) -> tuple[_EndedPart, ...]:
    """The parts of a text that name a value as no longer the case, whoever's they are
    (`_EN_ENDED`, `_EN_VOID`, `_HAN_ENDED`, `_han_void`, `_HAN_NOT_MINE`), each with whether the
    text alone gives it as the user's own, its kind and whom a change's object is about. The
    user's own: the value the user's previous or former one is named as, alone (`_PRIOR_WAS`,
    `_PAST_MINE`, `_named_as`: "Northgate Freight" of "My former employer was Northgate
    Freight.", "Ironworks" of "In the past, my gym was Ironworks.", none of "My former
    colleague works at ..."), the words naming one said to be no longer the user's ("Dr.
    Vantreese" of "Dr. Vantreese is no longer my dentist", "李医生不再是我的" of "李医生不再是我的
    牙医了") or a Chinese clause naming the old value itself ("旧的 818256 不用了"); its
    clause's other words are read as any other part's. The kind is ``"used"`` for a part
    saying what held before after "used to", "previously" or "formerly" (`_EN_ENDED`),
    ``"past"`` for a clause opening with "Previously," "In the past," or "Until recently,"
    (`_EN_ENDED_MORE`), ``"voided"`` for an English clause naming a value before
    the words saying it no longer holds ("1745 is no longer valid", with a value set off by
    commas before them: `_apposed`), ``"left"`` for leaving a place ("I left Ruijin
    Hospital.", "I left Ruijin Hospital after six years."), ``"moved"`` for moving away from a
    place told as "moved from" or "moved away from" (`_MOVED_FROM`), ``"moved out"`` for any
    other move away ("moved out of", "moved back from", "relocated from"), ``"object"`` for a
    change of a thing its clause names after the verb ("I changed my PIN from 5521 to 7730"),
    ``"void"`` for a Chinese clause naming a value before the words ending it, ``"quit"`` for
    the place a Chinese clause tells the user resigned from ("从华美医院"), ``"change"``
    for what a Chinese clause telling what a value changed to names ahead of its verb (a code
    there is whole, never the last characters of another: "5530" of "车位号5530换成了15530" is
    no form of 15530; none of someone else's thing, `_HAN_THEIRS`), else empty. Leaving with a
    time of day or on an errand ("left the hotel after breakfast", `_GONE_OUT`) is no
    change."""
    parts: list[_EndedPart] = []
    if _ENDED_WORDS.search(text):
        for match in _EN_ENDED.finditer(text):
            group = next((name for name in ("gone", "left") if match[name] is not None), None)
            low, high = match.span(group) if group is not None else match.span()
            kind = ("used" if match["before"] is not None
                    else "moved" if match["left"] is not None
                    and _MOVED_FROM.match(text, match.start()) else "")
            parts.append((low, high, False, kind, None))
            start = len(text) - len(_clause_at(text, low))
            if match["prior"] is not None and _MINE.fullmatch(text[start:low]) and (
                    named := _PRIOR_WAS.match(text, match.end("prior"))) is not None and not (
                    _QUALIFIERS.intersection(named["noun"].casefold().split())):
                parts += _named_as(text, named.end(), named["noun"])
        for match in _EN_ENDED_MORE.finditer(text):
            if (match["went"] is not None and _GONE_OUT.match(text, match.end())) or (
                    match["left"] is not None and _MOVED_FROM.match(text, match.start())):
                continue
            group = next((name for name in ("left", "moving") if match[name] is not None), None)
            low, high = match.span(group) if group is not None else match.span()
            kind = ("past" if match["past"] is not None
                    else "left" if match["went"] is not None
                    else "moved out" if match["left"] is not None else "object")
            parts.append((low, high, False, kind, None if match["object"] is None
                          else _object_subject(match["object"], user=_the_user(text, low))))
            if match["past"] is not None and (
                    named := _PAST_MINE.match(text, match.end("past"))) is not None:
                parts += _named_as(text, named.end(), named["noun"])
    if _VOID_WORDS.search(text):
        for match in _EN_VOID.finditer(text):
            named = bool(text[match.start():match.start("ends")].strip())
            low = match.start() if named else _apposed(text, match.start())
            if match["mine"] is None and match["ours"] is None:
                parts.append((low, match.end(), False, "voided", None))
            else:
                # One said to be no longer the user's: the words that name it, about the one
                # of the user's the words after "my" name.
                noun = _mine_noun(text[match.end("mine" if match["mine"] is not None
                                                 else "ours"):match.end()])
                if named:
                    parts.append((low, match.start("ends"), True, "voided", noun))
                elif low != match.start():
                    parts.append((low, match.start() - 1, True, "voided", noun))
    if not _HAN_RUN.search(text):
        return tuple(parts)
    parts += [(*match.span(), False, "change" if match["change"] is not None
               else "quit" if match["quit"] is not None else "", None)
              for match in _HAN_ENDED.finditer(text)
              if match["change"] is None or not _HAN_THEIRS.search(match["change"])]
    parts += [(low, high, old, "void", None) for low, high, old in _han_void(text)]
    parts += [(match.start("lead"), match.end(), True, "", None)
              for match in _HAN_NOT_MINE.finditer(text)]
    return tuple(parts)


def _mine_for(about: _Subject | None, view: _FactView | None) -> bool:
    """Whether a part a text gives as the user's own, about ``about`` (`_mine_noun`), is the
    user's own beside a forgotten fact (``view``): beside one about the user or whom it names
    (`_same_subject`: "My previous dentist was Dr. Lee." beside "The user's dentist is Dr.
    Lee."), and beside one about another one of the user's only when that fact tells no doing
    of a tie (`_FactView.tie`), names no one else's thing and is about the one the part names
    by its noun, if it names one: never "My former employer was Northgate Freight." beside
    "The user's sister works at Northgate Freight.", nor "Dr. Lee is no longer my dentist."
    beside "The user's mother's dentist is Dr. Lee.", nor "My former coach, Dr. Lee, ..."
    beside "The user's dentist is Dr. Lee."."""
    if view is None or view.subject is None or view.subject[0] == "user" or (
            about is not None and _same_subject(about, view.subject)):
        return True
    return (about is None or about[1][-1] in view.subject[1]) and not view.tie and not any(
        word.endswith(("'s", "’s")) for word in view.subject[1])


_PLAIN_KINDS: Final = frozenset({"", "moved", "used"})
"""The kinds of the parts a plain ending word opens (`_EN_ENDED`, `_HAN_ENDED`: "no longer",
"stopped", "moved from", "used to", "previous", "从...搬"): in a clause whose subject is the
user, they name their values as the user's own, whatever fact they are read against."""


def _ended_kinds(text: str, fact: str | None = None, *, loose: bool = False,
                 ) -> list[tuple[int, int, bool, str]]:
    """The ranges of a text's parts that name a value as no longer the case (`_ended_parts`),
    each with whether its clause is the user's own and its kind. The user's own: one the text
    gives as the user's own, beside a fact it may tell (`_mine_for`: never "My former employer
    was Northgate Freight." beside "The user's sister works at Northgate Freight."), one whose
    subject is the user (`_users`; for a plain ending word,
    `_PLAIN_KINDS`, read from any period too: `_users_from_any_stop`), or one about the one of
    the user's a forgotten ``fact`` is about (`_tied`) that says what the fact says of that one
    (`_does_of`: never "My mum no longer lives near ..." beside "The user's mother works at
    ..."). A clause opening with "Previously," or "In the past," (``"past"``) whose subject is
    the user is the user's own only for a fact telling the user's own doing, never one telling
    what one of the user's ties or things does or holds (`_FactView.tie`: "Previously, I worked
    at Ruijin Hospital." beside "The user's sister works at Ruijin Hospital."), and only when it
    says what the fact says of its subject (`_says_of`). A change of a thing named after its
    verb is the user's own when that thing is
    whom the fact is about ("The coach moved my lesson from Mondays to Fridays." beside "The
    user's lesson is on Mondays."), one named by its noun alone ("gyms", "the class") only in
    a clause whose subject is the user or whom the fact is about ("I switched gyms from ...",
    never "My sister switched gyms from ..."), and never another's ("Mum changed her dentist
    from ...", `_object_subject`). A move away told otherwise than "moved from" (``"moved
    out"``: "We moved out of 31 Birch Row in May.") and a place resigned from (``"quit"``:
    "我从华美医院辞职了") are the user's own only when they name a value of the fact itself
    (`_names_left`, never "moved out of the Leeds office" beside "The user lives in Leeds.",
    nor "我从华美医院下班后辞掉了家教"). Leaving ("I left Ruijin Hospital after six years.", "I left
    Ruijin Hospital late last night.") is never the user's own, and an English clause naming a
    value as no longer holding ("the Ruijin Hospital pharmacy is closed on Sundays") is the
    user's own only as the text gives it ("is no longer my dentist"): the judge reads the rest
    of them. With ``loose`` (what the judge is asked about, `_shared_values`), every clause
    whose subject is the user is the user's own, and so is every clause naming a value as no
    longer holding. "Tom stopped playing at the Xuhui club" tells nothing of the user. A part
    of `_MORE_KINDS` that is not the user's own is left out, so that no number, code or e-mail
    address it shows counts, but a clause naming a value as no longer holding that names it as
    the user's thing the fact names (`_own_thing`: "so 1745 is no longer valid", never "Bus
    305 was cancelled") and a change of a thing of the user's the fact names (`_own_object`:
    "I changed my PIN from 5521 to 7730"); with ``loose``, one that shows no name of the
    fact's is left out, but those and a change of the thing the fact is about. A Chinese clause
    naming a value before the words that void it is left out when it names no value of the
    fact's as the fact's thing (`_han_void_held`: "我的旧公交卡1745作废了" beside a forgotten
    "用户的门禁密码是1745。")."""
    view = None if fact is None else _fact_view(fact)
    found: list[tuple[int, int, bool, str]] = []
    for low, high, mine, kind, about in _ended_parts(text):
        held = False
        if mine:
            own = held = loose or _mine_for(about, view)
        elif kind == "void":
            own, held = False, True
        elif kind == "voided":
            own = loose
        elif kind == "object":
            held = (view is not None and about is not None
                    and _same_subject(about, view.subject)
                    and (about[0] != "the" or _users(text, low) or _same_subject(
                        _subject(_clause_at(text, low)), view.subject)))
            own = held or (loose and _users(text, low))
        else:
            user = _users(text, low)
            if kind in _PLAIN_KINDS:
                # A plain ending word in a clause whose subject is the user names the user's.
                user = user or _users_from_any_stop(text, low)
            elif user and not loose and view is not None:
                user = not view.tie and (kind != "past" or _says_of(text, low, high, view))
            own = user or (view is not None and _tied(text, low, view)
                           and (loose or _does_of(text, low, high, view)))
            if kind in ("moved out", "quit") and own and not loose and view is not None:
                own = _names_left(text[low:high], view.values)
            own = own and (loose or kind != "left")
        if fact is not None and view is not None and kind in _MORE_KINDS and not held and (
                _number_only(text[low:high], fact) if loose else not own) and not (
                kind == "voided" and _own_thing(text, low, high, fact, view)) and not (
                kind == "object" and _own_object(text, low, about, fact, view)):
            # A number it shows is another's or another thing's: neither the rule nor the judge
            # reads it ("Bus 305 was cancelled", "I changed my PIN from 4402 to 5530").
            continue
        if kind == "void" and fact is not None and not _han_void_held(text, low, high, [fact]):
            # So with a Chinese clause voiding another thing's number ("我的旧公交卡1745作废了").
            continue
        found.append((low, high, own, kind))
    return found


def _ended_ranges(text: str, fact: str | None = None, *, loose: bool = False,
                  ) -> list[tuple[int, int, bool]]:
    """The ranges of a text's parts that name a value as no longer the case, each with whether
    its clause is the user's own (`_ended_kinds`)."""
    return [(low, high, own) for low, high, own, _ in _ended_kinds(text, fact, loose=loose)]


_STOPS: Final = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "has", "have", "had", "do",
    "does", "did", "in", "on", "at", "to", "of", "for", "with", "from", "by", "now", "not",
    "no", "longer", "anymore", "any", "more", "user", "user's", "user’s", "my", "our", "i",
    "we", "and", "but", "also", "still", "currently", "these", "days", "nowadays", "so",
    "then", "there", "it", "its", "this", "that", "used", "previously", "formerly", "past",
    "recently", "until", "ago", "last", "next", "year", "years", "month", "months", "week",
    "weeks", "day", "today", "every", "each", "time", "times",
})
"""Words that say nothing of what a clause holds of its subject: function words and times."""


def _stem(word: str) -> str:
    """A word without its ending ("liv" of "lives", "lived", "living"; "class" of "classes")."""
    for suffix in ("ing", "ed", "es", "s", "e"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not (
                suffix == "s" and word.endswith("ss")):
            return word[:-len(suffix)]
    return word


def _predicate(text: str) -> set[str]:
    """The stems of a text's lower-case words that say what it holds of its subject (the
    words after the subject, `_subject_split`): none of ``_STOPS`` ("liv" of "lives in
    Xiamen.")."""
    return {_stem(word) for word in re.findall(r"\b[a-z][a-z'’-]*", text)
            if word not in _STOPS}


_MORE_KINDS: Final = frozenset({"left", "moved out", "object", "past", "voided"})
"""The kinds of the English parts besides a plain ending word's (`_EN_ENDED_MORE`, `_EN_VOID`):
a number, code or e-mail address such a part shows counts only in one of the user's own, or of
the user's thing a forgotten fact names (`_own_thing`)."""
_NO_THINGS: Final = frozenset(_stem(word) for word in (*_STOPS, *_VERBS, *_PLAIN, "number",
                                                       "numbers"))
"""Words that name no thing: function words, verbs of being or ending, words telling which
one."""
_OLD_MARK: Final = re.compile(
    r"\W*(?:(?:so|and|but|then)\s+)?(?:(?:my|our|the|the\s+user['’]s)\s+)?"
    r"(?:old|previous|former)\b", re.IGNORECASE)
"""A clause opening with an old mark of the user's ("the old" of "the old 365102 is cancelled",
"My old" of "My old PIN 5521 no longer works")."""
_THEIRS: Final = re.compile(
    r"\W*(?:(?:so|and|but|then)\s+)?(?:(?:his|her|their|its|your)\b|"
    r"(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof)\.?\s+)?(?-i:[A-Z])[\w-]*['’]s\b)", re.IGNORECASE)
"""A clause opening with someone else's thing ("Her old PIN", "Tom's locker", "Dr. Lee's old
clinic phone")."""
_OPENING: Final = re.compile(r"\W*(?:(?:so|and|but|then)\s+)?\W*", re.IGNORECASE)
"""All a clause holds before a value that opens it ("so " of "so 1745 is no longer valid")."""


def _number_only(part: str, fact: str) -> bool:
    """Whether ``part`` shows no name of a forgotten fact's statement, a shorter one neither
    (`_fact_values`): at most its numbers, codes and e-mail addresses."""
    return not _fact_values(_GLOSSED.sub(" ", fact), part, shorter=True)


def _thing_words(text: str) -> set[str]:
    """The stems of the words of a text that may name a thing (`_NO_THINGS` aside, and the words
    of an e-mail address): "door" and "cod" of "The user's door code is 4402."."""
    words = re.findall(r"[a-z][a-z'’-]*", _EMAIL.sub(" ", text).casefold())
    return {_stem(word.removesuffix("'s").removesuffix("’s")) for word in words} - _NO_THINGS


def _fact_things(fact: str, view: _FactView) -> set[str]:
    """The words naming a thing of a forgotten fact's (`_thing_words`) and the last word of whom
    it is about ("number" of "The user's mother's phone number")."""
    tail = {_stem(view.subject[1][-1].removesuffix("'s").removesuffix("’s"))} if (
        view.subject is not None and view.subject[1]) else set[str]()
    return _thing_words(fact) | tail


def _names_thing(words: Sequence[str], fact: str, view: _FactView) -> bool:
    """Whether the last of ``words`` (a thing's head noun: "card" of "My library card") is a
    word naming a thing of a forgotten fact's (`_fact_things`)."""
    if not words:
        return False
    return _stem(words[-1].casefold().removesuffix("'s").removesuffix("’s")) in _fact_things(
        fact, view)


def _own_thing(text: str, low: int, high: int, fact: str, view: _FactView) -> bool:
    """Whether a clause naming a value as no longer holding (`_EN_VOID`: ``text`` from ``low``
    to ``high``) names a number, code or e-mail address of a forgotten fact's as a thing of the
    user's that the fact names. Never one of someone else's (`_THEIRS`, or a subject naming
    another's than the fact's: "My sister's locker 305 was replaced", "My sister's card, 6622
    8013, was cancelled") nor one after a word opening a qualifier (`_QUALIFIERS`: "The pass
    for" an e-mail address "expired"); one that opens its clause ("so 1745 is no longer valid",
    an e-mail address before "was deactivated"), one about the fact's subject (`_same_subject`:
    "My old PIN 5521 no longer works"), one an old mark opens (`_OLD_MARK`: "the old 365102 is
    cancelled"), or one right after a word naming a thing the fact names (`_names_thing`: "My
    library card 4929118 has expired." beside a forgotten "The user's library card number is
    4929118."); each only when every word before it that may name a thing names one the fact
    names (`_thing_words`, `_fact_things`; for a value set off by commas, the words before
    them: "My old PIN, 5521, no longer works"), and every word between it and the words
    saying it no longer holds too. "Bus 305 was cancelled", "Gym class 305 was cancelled"
    beside a gym locker and "The 2019 office party was cancelled" name none, nor do "My old
    library card 4402 has expired", "The bike lock code 4402 no longer works", "My old bike
    lock, 4402, no longer works" and "The old 4402 bus was retired" beside a forgotten "The
    user's door code is 4402."."""
    folded = text[low:high].casefold()
    shown = [(at, at + len(value))
             for value in _named_values([text[low:high]], fact, numbers=True, contrast=True)
             if (at := folded.find(value.casefold())) >= 0]
    if not shown:
        return False
    start = len(text) - len(_clause_at(text, low))
    clauses = [text[start:]]
    if start >= 2 and text[start - 1] == ",":
        before = len(text) - len(_clause_at(text, start - 1))
        clauses.append(text[before:start - 1])
    held = set(view.subject[1]) if view.subject is not None else set[str]()
    for clause in clauses:
        subject = _subject(clause)
        if _THEIRS.match(clause) or (subject is not None and any(
                word.endswith(("'s", "’s")) and word not in held for word in subject[1])):
            return False
    first, last = min(shown)
    lead = text[start:low + first]
    if any(word in _QUALIFIERS for word in re.findall(r"[a-z]+", lead.casefold())) or not (
            _OPENING.fullmatch(lead) or any(
                _same_subject(_subject(clause), view.subject) or _OLD_MARK.match(clause)
                for clause in clauses)
            or _names_thing(re.findall(r"[A-Za-z][\w'’-]*", lead), fact, view)):
        return False
    named = clauses[1] if len(clauses) > 1 and not re.search(r"\w", lead) else lead
    things = _fact_things(fact, view)
    return _thing_words(named) <= things and _thing_words(
        text[low + last:_void_ends(text).get(high, high)]) <= things


@functools.lru_cache(maxsize=8192)
def _void_ends(text: str) -> Mapping[int, int]:
    """Where the words saying a value no longer holds start (`_EN_VOID`'s ``ends``), by where
    the English clause naming that value ends."""
    return MappingProxyType({match.end(): match.start("ends")
                             for match in _EN_VOID.finditer(text)})


def _own_object(text: str, at: int, about: _Subject | None, fact: str,
                view: _FactView) -> bool:
    """Whether a change of a thing its clause names after the verb (`_EN_ENDED_MORE`'s
    ``object``, about ``about``, at ``at`` of ``text``) changes a thing of the user's that a
    forgotten fact names, by its head noun (`_names_thing`): "my PIN" of "I changed my PIN from
    5521 to 7730." beside a forgotten "The user's PIN is 5521.", never "my PIN" beside "The
    user's door code is 4402." nor "my gym class" beside a gym locker, nor another's ("Mum
    changed her PIN ...", "My sister switched PINs ...")."""
    return about is not None and (about[0] != "the" or _users(text, at)) and _names_thing(
        about[1], fact, view)


def _held_at(text: str, fact: str) -> bool:
    """Whether an English text names a place or a time a forgotten fact holds at as not, or no
    longer, the case (`_held_values`)."""
    return bool(_held_values(text, fact))


def _held_values(text: str, fact: str, *, loose: bool = False) -> set[str]:
    """The places and times a forgotten fact holds at ("in Xiamen", "on Mondays": no value of
    its own, `_own_values`) that an English text names as not, or no longer, the case, in a
    contrast or in the user's own part saying it ended (`_ended_kinds`, ``loose`` as there),
    in a clause about the fact's own subject that says what the fact says of it
    (`_same_subject`, `_predicate`, a move away saying where its subject lived: `_moving`): "I
    live in Hangzhou now, not Xiamen." and "I moved from Xiamen to Hangzhou." beside a
    forgotten "The user lives in Xiamen.", never "My sister lives in Fuzhou now, not Xiamen."
    nor "I work in Fuzhou now, not Xiamen.". A move away says where its subject lived only of
    the place it names itself (`_names_left`: never "I moved out of the Xiamen office." nor
    "I moved from a flat in Xiamen to a house nearby."), but with ``loose``. A change of the
    thing the fact is about names its time or place as one it left ("The coach moved my lesson
    from Mondays to Fridays." beside "The user's lesson is on Mondays.")."""
    view = _fact_view(fact)
    if not view.held or view.subject is None:
        return set()
    parts = [(match.start(), match.start("value" if match["value"] else "lead"), match.end(),
              "") for match in _EN_CONTRAST.finditer(text)]
    parts += [(low, low, high, kind) for low, high, own, kind in _ended_kinds(
        text, fact, loose=loose) if own]
    if not parts or _mostly_own(text):
        return set()
    found: set[str] = set()
    for at, low, high, kind in parts:
        shown = {run for run in view.held if token_contained(run, text[low:high])}
        if not shown:
            continue
        if kind == "object":
            found |= shown
            continue
        start = len(text) - len(_clause_at(text, at))
        subject, end = _subject_split(text[start:])
        if not _same_subject(subject, view.subject):
            continue
        said = _predicate(text[start + end:high])
        if not view.predicate or view.predicate & said:
            found |= shown
        elif view.predicate & _moving(said):
            found |= {run for run in shown if loose or _names_left(text[low:high], [run])}
    return found


def _han_void(text: str) -> list[tuple[int, int, bool]]:
    """The Chinese clauses of a text that name a value before the words saying it no longer
    holds (`_HAN_VOID`), each with whether an old mark opens that value right before them
    (`_HAN_OLD_VALUE`): such a part names the old value itself, a name too ("旧的 818256 不用
    了", "老地址上海路18号已经不用了"). One without names a number, code or e-mail address alone
    ("那个 6620 的密码已经失效了"), and one with neither names nothing ("妈妈说周末去西湖不用了",
    "我在华美医院的停车卡过期了"): what is void there is another thing. One of someone else's
    (`_HAN_THEIRS`: "我同事的旧工牌1745作废了") names none. Whether a number, code or e-mail
    address one names is a forgotten fact's thing is read against that fact
    (`_han_void_held`)."""
    found: list[tuple[int, int, bool]] = []
    for match in _HAN_VOID.finditer(text):
        lead = match["lead"]
        if _HAN_THEIRS.search(lead):
            continue
        old = _HAN_OLD_VALUE.search(lead)
        if old is not None:
            found.append((match.start("lead") + old.start(), match.end(), True))
        elif _CODE_RUN.search(lead) is not None or _EMAIL.search(lead) is not None:
            found.append((match.start(), match.end(), False))
    return found


@functools.lru_cache(maxsize=8192)
def _han_thing(text: str, low: int, high: int, fact: str) -> bool:
    """Whether a Chinese clause naming a value before the words saying it no longer holds
    (`_han_void`: ``text`` from ``low`` to ``high``) names a value of a forgotten fact's as the
    thing the fact names: a name of it (`_number_only`), or each number, code or e-mail
    address of it the clause shows, right after an old mark alone (`_HAN_OLD_VALUE`, 的
    aside: "旧的 818256 不用了") or right after a word whose last two characters the fact holds
    ("密码" of "旧的门禁密码1745作废了" beside a forgotten "用户的门禁密码是1745。"); never
    "我的旧公交卡1745作废了" nor "我的公交卡1745失效了" beside that fact."""
    part = text[low:high]
    if not _number_only(part, fact):
        return True
    folded = part.casefold()
    for value in _named_values([part], fact, numbers=True, contrast=True):
        if (at := folded.find(value.casefold())) < 0:
            continue
        lead = part[:at]
        old = _HAN_OLD_VALUE.match(lead)
        word = (lead[old.end("mark"):] if old is not None else lead).strip().strip("的").strip()
        if word and word[-2:] not in fact:
            return False
    return True


def _han_void_held(text: str, low: int, high: int, facts: Sequence[str]) -> bool:
    """Whether a Chinese clause naming a value before the words saying it no longer holds
    (`_han_void`: ``text`` from ``low`` to ``high``) names a value of one of ``facts`` (a
    forgotten memory's statement or quotes) as that fact's thing (`_han_thing`)."""
    return any(_han_thing(text, low, high, fact) for fact in facts)


def _held_contrasts(text: str, facts: Sequence[str]) -> list[str]:
    """The contrasts of a text (`_contrasts`) but its Chinese clauses naming an old value
    before the words saying it no longer holds that name none of ``facts``' values as that
    fact's thing (`_han_void_held`: "旧公交卡1745作废" of "我的旧公交卡1745作废了。" beside a
    forgotten "用户的门禁密码是1745。")."""
    found = list(_contrasts(text))
    if not _HAN_RUN.search(text):
        return found
    drop: dict[str, int] = {}
    for low, high, old in _han_void(text):
        if old and not _han_void_held(text, low, high, facts):
            drop[text[low:high]] = drop.get(text[low:high], 0) + 1
    if not drop:
        return found
    kept: list[str] = []
    for part in found:
        if drop.get(part, 0) > 0:
            drop[part] -= 1
        else:
            kept.append(part)
    return kept


def _contrast_parts(text: str) -> list[str]:
    """The parts of a text that name a value as not, or no longer, the case beside the one
    that is: an English contrast's (`_EN_CONTRAST`), a Chinese clause's from its contrast
    word on (`_HAN_CONTRAST`) and a Chinese clause naming the old value itself before the
    words saying it no longer holds (`_han_void`)."""
    return list(_contrasts(text))


@functools.lru_cache(maxsize=8192)
def _contrasts(text: str) -> tuple[str, ...]:
    """`_contrast_parts`, kept for the texts read again."""
    english = tuple(match["value"] or match["lead"] for match in _EN_CONTRAST.finditer(text))
    if not _HAN_RUN.search(text):
        return english
    return (*english, *(match.group() for match in _HAN_CONTRAST.finditer(text)),
            *(text[low:high] for low, high, old in _han_void(text) if old))


@functools.lru_cache(maxsize=8192)
def _and_not(text: str) -> tuple[tuple[int, str], ...]:
    """The "and not" and "but not" contrasts of a text (`_EN_CONTRAST`'s ``andnot``), each
    with where it starts."""
    return tuple((match.start(), match["value"]) for match in _EN_CONTRAST.finditer(text)
                 if match["andnot"] is not None)


def _ruled_contrasts(text: str, fact: str) -> list[str]:
    """The contrasts of a text the rule reads against a forgotten fact (`_held_contrasts`): an
    "and not" or "but not" one only in a clause about the fact's own subject (`_same_subject`:
    "My flight is BA1170 now and not BA2490." beside a forgotten "The user's flight is
    BA2490."; never "The user invited Tom and not Lisa." beside a forgotten "The user's sister
    is Lisa."). The judge reads the others (`_shared_values`)."""
    found = _held_contrasts(text, [fact])
    for at, value in _and_not(text):
        if not _same_subject(_subject(_clause_at(text, at)), _fact_view(fact).subject):
            found.remove(value)
    return found


_LATIN_WORD: Final = re.compile(r"[A-Za-z]{2,}")
"""A word written in Latin letters: a statement with one is written in them, its Han runs
names ("The user works at 仁和医院.")."""
_KIN_WORDS: Final = frozenset({
    *_KIN, *_KIN.values(), "son", "daughter", "parents", "children", "kids", "family",
    "cousin", "uncle", "aunt", "friend", "partner", "boss", "baby",
})
"""Words for one's people: no name a request asks to forget alone ("Mom")."""


_ALONE: Final = frozenset({"the", "a", "an", "my", "our", "about", "of", "called", "named"})
"""Words a request may name a name alone with ("about Halvorsen Shipping")."""
_EN_ASKED: Final = re.compile(
    r"\W*(?:(?:please|kindly|(?:can|could|would|will)\s+you|i\s+(?:want|need)\s+you\s+to|"
    r"i(?:['’]d|\s+would)\s+like\s+you\s+to)[\s,]+)*"
    r"(?:forget|delete|erase|remove)\s+(?:(?:all|everything|anything)\s+)?(?:about\s+)?"
    r"(?P<object>.+?)(?:[\s,]+(?:please|pls|plz|thanks|thank\s+you))?[\s.!?]*$", re.IGNORECASE)
"""An English request sentence and what it asks to forget ("Halvorsen Shipping" of "Can you
forget Halvorsen Shipping?", "forget everything about Halvorsen Shipping, please")."""
_ZH_ASKED: Final = re.compile(
    r"\W*(?:请|麻烦|能不能|可以|你|帮我)*(?:把(?P<held>.+?)给?(?:忘掉|忘了|忘记|删掉|删除)"
    r"|(?:忘掉|忘记|删掉|删除)(?P<object>.+?))(?:吧|了|啊|呀|呢)*\W*$")
"""A Chinese request sentence and what it asks to forget ("华美医院" of "忘掉华美医院吧" and of
"把华美医院忘了")."""


def _request_names(asked: str, statements: Sequence[str]) -> list[str]:
    """The names, codes and e-mail addresses a request's asked part names alone, with no other
    word but an article or a title: its runs of capitalized Latin words but a title, a kin word
    or a day ("Halvorsen Shipping", "Lee" of "Dr. Lee", never "Mom" or "Monday"), its numbers
    and codes (`is_code`), its e-mail addresses, and its runs of Han characters that one of
    ``statements`` written in Latin letters (`_LATIN_WORD`) shows as a name ("华美医院" beside
    "The user works at 仁和医院, not 华美医院."), never a word ("工作"). A request telling a fact
    ("I play badminton at a club in Xuhui.") names none alone. The words asking to forget
    are no part of it: a request sentence is read by what it asks to forget (`_EN_ASKED`,
    `_ZH_ASKED`: "Halvorsen Shipping" of "Can you forget Halvorsen Shipping?", "华美医院" of
    "把华美医院忘了")."""
    plain = _GLOSSED.sub(" ", asked)
    if (sentence := _EN_ASKED.match(plain) or _ZH_ASKED.match(plain)) is not None:
        plain = next(part for part in sentence.groups() if part is not None)
    found = [run for value in forgotten_values(plain, [plain])
             if (run := _untitled(value)) is not None
             and len(run) >= (2 if _han(run) else 3)
             and run.casefold() not in _KIN_WORDS
             and run.casefold().removesuffix("s") not in _WHEN
             and (not _han(run) or any(run in statement for statement in statements
                                       if _LATIN_WORD.search(statement)))]
    found += [code for code in _CODE_RUN.findall(plain) if is_code(code)]
    found += _EMAIL.findall(plain)
    rest = plain
    for name in sorted(found, key=len, reverse=True):
        rest = rest.replace(name, " ")
    if any(word.casefold() not in _ALONE and not _TITLE.fullmatch(word)
           for word in re.findall(r"[\w'’]+", rest)):
        return []
    return list(dict.fromkeys(found))


def _named_ended(text: str, values: Sequence[str]) -> bool:
    """Whether a text names one of ``values`` as not, or no longer, the case, in whoever's
    clause (`_contrasts`, `_ended_parts`): "The user's dad is no longer with Halvorsen
    Shipping." names "Halvorsen Shipping" so."""
    parts = [*_contrasts(text), *(text[low:high] for low, high, *_ in _ended_parts(text))]
    return any(_value_shown(value, part) for value in values for part in parts)


def _old_parts(text: str) -> list[str]:
    """The parts of a text that give a value as not, or no longer, the case: its contrasts
    (`_contrast_parts`) and its parts saying a value ended (`_ended_ranges`)."""
    return [part for part in (*_contrast_parts(text),
                              *(text[low:high] for low, high, _ in _ended_ranges(text)))
            if part.strip()]


def _named_values(parts: Sequence[str], fact: str, *, numbers: bool = False,
                  contrast: bool = False, shorter: bool = False) -> set[str]:
    """The names, values and numbers of a forgotten fact's statement that ``parts`` show: its
    own capitalized runs and runs of two or more Han characters outside a gloss in parentheses
    (`_own_values`), a name without its title (`_fact_values`: "Lee" of "Dr. Lee", never "Dr"),
    its numbers and codes as a part shows them (a number of three digits
    whole; one of four characters or more, or a code mixing letters and digits, whole or by
    one of its forms, `code_forms`: "粤B7Q2K9", "900 123" of "07700 900 123") and its e-mail
    addresses; with ``numbers``, only those numbers, codes and addresses. A number is no part
    of a longer one ("0471" of "020 7946 0471") nor of a date. With ``contrast`` (the parts
    are contrasts, or parts naming a value as ended), a code may be given by its last
    characters ("not 7731" for "A7731"). With ``shorter``, a name may be given by its shorter
    name (`_fact_values`)."""
    if not parts:
        return set()
    plain = _GLOSSED.sub(" ", fact)
    short = {key for code in _CODE_RUN.findall(plain)
             if len(key := re.sub(r"[ -]", "", code).casefold()) == 3 and key.isdigit()}
    mails = [mail.casefold().rstrip(".") for mail in _EMAIL.findall(plain)]
    found: set[str] = set()
    for part in parts:
        if not numbers:
            found.update(_own_values(plain, _fact_values(plain, part, shorter=shorter)))
        found.update(part[start:end] for start, end in code_spans(plain, part,
                                                                  contrast=contrast))
        found.update(code for code in _CODE_RUN.findall(part)
                     if re.sub(r"[ -]", "", code).casefold() in short)
        found.update(mail for mail in mails if mail in part.casefold())
    return found


_CODE_RUN: Final = re.compile(
    r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*(?:[ -][0-9A-Za-z]*[0-9][0-9A-Za-z]*)*")
"""A whole number or code of a text, its groups joined by single spaces or hyphens, as
`code_forms` reads one ("07700 900 123")."""


def _value_shown(value: str, text: str, words: Set[str] | None = None) -> bool:
    """Whether ``text`` shows ``value`` as `_shows` reads it, a number or code only whole or
    by one of its forms (`code_spans`): "0471" is no part of "020 7946 0471"."""
    if is_code(value):
        return bool(code_spans(value, text))
    return _shows(value, text, words)


_NOT_VALUES: Final = frozenset({"i", "the user", "user"})
_WHEN: Final = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january",
    "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december"})
"""Days and months: when a fact holds, never the value a forget is about."""


def _own_values(fact: str, values: Iterable[str]) -> set[str]:
    """The ``values`` of a forgotten fact's statement that are its own, not where or when it
    holds: no place it gives as one something is in ("a club in Xuhui", "lives in Shanghai":
    another fact may share it), no day or month, and not the user."""
    return {value for value in values
            if value.casefold() not in _NOT_VALUES
            and value.casefold().removesuffix("s") not in _WHEN
            and not re.search(rf"\bin\s+(?:the\s+)?{_PLACE_TITLE}{re.escape(value)}", fact,
                              re.IGNORECASE)}


_TITLE: Final = re.compile(r"(?:Dr|Mr|Mrs|Ms|Mx|Prof|St|Mt|Jr|Sr)\.?")
"""A title a name is told with ("Dr" of "Dr. Lee", "St" of "St. Ives Lane"): no name itself,
and one many names share."""
_PLACE_TITLE: Final = r"(?:(?:St|Mt|Ft)\.?\s+)?"
"""The title a place's name may open with ("St. " of "St. Ives Lane")."""


def _untitled(run: str) -> str | None:
    """A capitalized run without the title it opens with ("Lee" of "Dr Lee"); None for a title
    alone ("Dr" of "Dr. Lee", `_TITLE`)."""
    if _TITLE.fullmatch(run):
        return None
    head, _, rest = run.partition(" ")
    return rest if rest and _TITLE.fullmatch(head) else run


def _fact_values(fact: str, part: str, *, shorter: bool = False) -> list[str]:
    """The names and values of a fact's statement (`forgotten_values`) that ``part`` shows,
    each without the title it is told with (`_untitled`): "Lee" of "The user's dentist is Dr.
    Lee.", never "Dr". With ``shorter``, a place's or an organisation's name of two words or
    more is shown by its name alone too (`named_part`: "Saint Elwin" of "Saint Elwin
    Hospital"), as the judge is asked about it (`_ended_values`' ``loose``); without, "Saint
    Elwin Church" names another place."""
    found: list[str] = []
    for value in forgotten_values(fact, [fact]):
        run = _untitled(value)
        if run and token_contained(run, part):
            found.append(run)
        elif shorter and run and len((named := named_part(run)).split()) >= 2 and (
                named != run and token_contained(named, part)):
            found.append(named)
    return found


_DWELLS: Final = (
    r"\b(?:(?:live[sd]?|living|reside[sd]?|residing|stay(?:s|ed|ing)?|grew\s+up|born|based|"
    r"located|move[sd]?|moving)(?:\s+back)?\s+(?:in|at|on|to|into|from|near)"
    rf"|(?:is|are|was|were|comes?|came)\s+from)\s+(?:the\s+)?{_PLACE_TITLE}{{value}}")
"""A place given as where someone lives, stays or comes from ("lives in Brackenmoor", "used to
live in Brackenmoor", "moved to Ostrava", "lives at St. Ives Lane")."""


def _dwelling_places(statement: str) -> set[str]:
    """The places a statement gives as where someone lives, stays or comes from (`_DWELLS`):
    "Brackenmoor" of "The user lives in Brackenmoor." and of "The user used to live in
    Brackenmoor.", "Ives Lane" of "The user's sister lives at St. Ives Lane."."""
    return {value for found in forgotten_values(statement, [statement])
            if (value := _untitled(found))
            and re.search(_DWELLS.format(value=re.escape(value)), statement, re.IGNORECASE)}


def _located_places(statement: str) -> set[str]:
    """The places a statement gives after "in", "at" or "from" ("Corebody Gym" of "The user
    trains in Corebody Gym on Mondays.", "Xuhui" of "... at a club in Xuhui."), each without
    its title; no day or month."""
    return {value for found in forgotten_values(statement, [statement])
            if (value := _untitled(found)) and value.casefold() not in _NOT_VALUES
            and value.casefold().removesuffix("s") not in _WHEN and re.search(
                rf"\b(?:in|at|from)\s+(?:the\s+)?{_PLACE_TITLE}{re.escape(value)}", statement,
                re.IGNORECASE)}


def _shares_taken(statement: str, took: Sequence[str]) -> bool:
    """Whether an older memory's statement and what a plan took (``took``: the statements it
    forgot and the sentences it withheld) share a name, value, number or code: one of theirs
    the statement shows (`_named_values`), or one of the statement's own or a place it gives
    as where someone lives (`_dwelling_places`) that they show (`_value_shown`). "The user's
    locker code is 4471." beside a withheld "My locker code is 4471." and "The user lives in
    莲塘." beside a withheld "我在莲塘住。" share one; "The user lives in Haidian District,
    Beijing." beside a forgotten "The user moved to Xihu District, Hangzhou last month." shares
    none, and so does "The user's GP is Dr. Moran." beside a forgotten "The user's dentist is
    Dr. Lee.": a title is no name."""
    own = _named_values([statement], statement) | _dwelling_places(statement)
    return any(_named_values([statement], text)
               or any(_value_shown(value, text) for value in own) for text in took)


_ASK_VERB: Final = re.compile(
    r"\s*(?:please\s+)?(?:forget|delete|erase|remove)(?:\s+about)?\s+"
    r"|\s*请?(?:忘掉|忘记|删掉|删除)", re.IGNORECASE)
"""The words a request opens with that ask to forget what follows."""
def _names_forgotten(text: str, fact: str) -> bool:
    """Whether a text names a name, value or number of a forgotten fact's statement as not,
    or no longer, the case (`_named_values`): in a contrast (`_contrast_parts`) or in a part
    of the user's own that says it ended (`_ended_ranges`); in a part of another's, only a
    number or an e-mail address counts. Such a text tells the fact whatever the judge says
    ("A person is named Odalys, not Odette." beside a forgotten "Odette is the user's
    partner."); a word it only shares ("tram", "live") is the judge's to read, and so is a
    title ("not Dr. Moran" beside a forgotten "Dr. Lee"). A part of one of the user's ties or
    things the fact is about is the user's own (`_tied`: "The user's brother no longer works at
    Thistledown Dairy." beside a forgotten "The user's brother works at Thistledown
    Dairy."), and so is a place or a time the fact holds at in a clause saying what the fact
    says of its subject (`_held_at`: "I live in Hangzhou now, not Xiamen."). An "and not"
    contrast counts only about the fact's own subject (`_ruled_contrasts`)."""
    return bool(_named_values(_ruled_contrasts(text, fact), fact, contrast=True)
                or _ended_values(text, fact)) or _held_at(text, fact)


def _ended_values(text: str, fact: str, *, loose: bool = False) -> set[str]:
    """The names, values and numbers of a forgotten fact's statement or sentence that a text
    names as ended (`_ended_ranges`, ``loose`` as there; `_named_values`): a value of the
    fact's own in a part of the user's own, a number, code or e-mail address in another's. No
    place, day or month the fact holds at counts ("Xuhui" of "I left Xuhui last year." beside
    a forgotten "I play badminton at a club in Xuhui."); a year counts as any other number
    does ("2029" of "My passport no longer expires in 2029." beside a forgotten "The user's
    passport expires in 2029.")."""
    ended = _ended_kinds(text, fact, loose=loose)
    if not ended:
        return set()
    found: set[str] = set()
    for users in (True, False):
        for contrast in (True, False):
            parts = [text[low:high] for low, high, own, kind in ended
                     if own == users and (kind != "change") == contrast]
            if parts:
                found |= _named_values(parts, fact, numbers=not users, contrast=contrast,
                                       shorter=loose)
    return found


_LATIN_LETTER: Final = re.compile(r"[A-Za-z]")


def _contrast_spans(quote: QuoteSpanV1, text: str, sources: Sequence[str], *,
                    fact: str | None = None, ended: bool = True) -> list[QuoteSpanV1]:
    """The contrasts of a quote (``text`` of ``quote``), marker and all, that show a name,
    value or number of a forgotten memory (``sources``): ", not 14 Oak Street" of "I live at
    27 Pine Lane now, not 14 Oak Street", and its Chinese contrast word and value said in
    Chinese, and, with ``ended``, the parts that say a value ended (`_ended_ranges`) that show
    one but a word ("so 1745 is no longer valid" of "The door code changed to 2960, so 1745 is
    no longer valid."). With ``fact``, the parts that name a name, value or number of that
    fact's statement as `_names_forgotten` reads them (an "and not" contrast only about the
    fact's own subject, `_ruled_contrasts`; no Chinese clause voiding another thing's number,
    `_han_void_held`). None when the quote's bytes are not its text."""
    if len(text.encode("utf-8")) != quote.byte_end - quote.byte_start:
        return []
    subject = None if fact is None else _fact_view(fact).subject
    ranges = [*((*match.span(), True, "") for match in _EN_CONTRAST.finditer(text)
                if fact is None or match["andnot"] is None
                or _same_subject(_subject(_clause_at(text, match.start())), subject)),
              *((*match.span(), True, "") for match in _HAN_CONTRAST.finditer(text)),
              *((low, high, True, "") for low, high, old in _han_void(text)
                if old and (fact is None or _han_void_held(text, low, high, [fact])))]
    contrasts = len(ranges)
    if ended or fact is not None:
        ranges += _ended_kinds(text, fact)
    found: list[QuoteSpanV1] = []
    for index, (low, high, users, kind) in enumerate(ranges):
        part = text[low:high].rstrip(" ,;\uff0c\uff1b")
        if part.strip() and (_values_of([part], sources, words=index < contrasts)
                             if fact is None else _named_values(
                                 [part], fact, numbers=not users, contrast=kind != "change")):
            first = quote.byte_start + len(text[:low].encode("utf-8"))
            found.append(quote.model_copy(update={
                "byte_start": first, "byte_end": first + len(part.encode("utf-8"))}))
    return found



def _with_contrasts(row: _Candidate, parts: Sequence[QuoteSpanV1], texts: Sequence[str],
                    sources: Sequence[str]) -> list[QuoteSpanV1]:
    """``parts`` and, when ``row``'s statement names a value of ``sources`` as replaced
    (`replaced_values`), the contrasts of its quotes (``texts``, `_contrast_spans`): a memory
    reworded without its contrast tail, or without the clause saying a value no longer holds,
    loses the contrast its quotes tell too, in whatever words they tell it ("not the fernmail
    one", "不是3K728了", "不再上启明幼儿园了"), so no quote names the old value as replaced."""
    others = [source for source in sources if source != row.statement]
    if not replaced_values(row.statement, others):
        return list(parts)
    return list({_key(span): span for span in (*parts, *(
        part for quote, text in zip(row.quotes, texts, strict=True) if text
        for part in _contrast_spans(quote, text, others)))}.values())


def _tails_only(values: Sequence[str], contrasted: Sequence[str]) -> bool:
    """Whether a rewording leaving out ``values`` leaves out only contrast tails and clauses
    saying a value no longer holds: each value is one they name (``contrasted``,
    `replaced_values` without departures), or a part of one ("Varnholm" of "in Varnholm").
    Such a rewording states the value that holds now and nothing else of what is
    forgotten."""
    return bool(contrasted) and all(
        any(token_contained(value, tail) for tail in contrasted) for value in values)


def _older_statements(affected: Sequence[ForgetStatementAffectedV1],
                      current: Set[str]) -> list[str]:
    """The statements of the past memories a plan forgets (``affected`` as ``forgotten``, none
    of ``current``): the older values a later memory replaced."""
    return [entry.statement for entry in affected if entry.effect == "forgotten"
            and entry.memory_id not in current and entry.statement]


def _keep_wordings(wordings: dict[str, ForgetRewordV1], kept: Collection[str]) -> None:
    """Keep only the ``wordings`` of the memories ``kept`` names, in their order."""
    for memory_id in [memory_id for memory_id in wordings if memory_id not in kept]:
        del wordings[memory_id]

def _shared_values(texts: Sequence[str], sources: Sequence[str]) -> int:
    """How many names, values and numbers of a forgotten memory (``sources``: its statement
    and quotes) the ``texts`` show where they name a value as replaced, ended or denied
    (`_held_contrasts`, `_values_of`), or as ended, as the rule reads a value of one of them
    (`_ended_values`). A memory or sentence that tells the forgotten fact by what it says is
    not, or no longer, the case shows one at least (`StatementForget._residuals`): "The user
    left Saint Elwin." beside a forgotten "I work as a nurse at Saint Elwin Hospital."; one
    that only shares the fact's subject, place or time shows none. A clause whose subject is
    the user, and a clause naming a value as no longer holding, are read as the user's own
    here (`_ended_ranges`' ``loose``): the judge reads whether they tell the fact ("I left
    Leeds for York." beside a forgotten "The user lives in Leeds.", `_held_values`)."""
    ended = [text for text in texts if _ended_parts(text)]
    return len(_values_of([part for text in texts for part in _held_contrasts(text, sources)],
                          sources)
               | {value for text in ended for source in sources
                  for value in (*_ended_values(text, source, loose=True),
                                *_held_values(text, source, loose=True))})


def _values_of(parts: Sequence[str], sources: Sequence[str], *, words: bool = True,
               kinds: bool = True) -> set[str]:
    """The names, values and numbers of a forgotten memory (``sources``) the ``parts`` show: a
    capitalized Latin run or a Han run a source shows (`forgotten_values`), a word of the
    source's own (``distinctive_words``, unless not ``words``: "live" of "I used to live at 14
    Elm Street" is no value outside a contrast), a run of Han characters shared with a source
    (`han_forms`) that is a whole run there or three characters long (unless not ``kinds``,
    one that is only the word a place's name ends with: "幼儿园" of "转到了蓝湾幼儿园" beside a
    forgotten "启明幼儿园", `kind_word`), and a number of two or more digits a source
    shows."""
    if not parts:
        return set()
    numbers = {number for source in sources for number in _NUMBER.findall(source)}
    own: set[str] = {word for source in sources for word in distinctive_words(source)} \
        if words else set()
    runs = {run for source in sources for run in _HAN_RUN.findall(source)}
    found: set[str] = set()
    for part in parts:
        found.update(forgotten_values(part, sources))
        found.update(distinctive_words(part) & own)
        found.update(form for form in han_forms(part, sources)
                     if (len(form) >= 3 or form in runs) and form not in _VALUE_STOP
                     and (kinds or not kind_word(form)))
        found.update(number for number in _NUMBER.findall(part) if number in numbers)
    return found


_WORDS: Final = re.compile(r"\w(?:.*\w)?", re.DOTALL)
"""A piece of text from its first word character to its last."""


def _held_parts(span: QuoteSpanV1, text: str, keeps: Sequence[QuoteSpanV1],
                ) -> list[QuoteSpanV1]:
    """A sentence (``text`` of ``span``) withheld but for the ``keeps`` quotes lying in it:
    the pieces between them, each cut to its first and last word ("I train at" and "these
    days, not Ironworks" of "I train at Peak Fitness these days, not Ironworks." beside a
    memory quoting "Peak Fitness"). The sentence whole when it keeps nothing or its bytes
    are not its text."""
    raw = text.encode("utf-8")
    cuts = sorted((max(quote.byte_start, span.byte_start), min(quote.byte_end, span.byte_end))
                  for quote in keeps if quote.evidence_id == span.evidence_id
                  and quote.byte_start < span.byte_end and span.byte_start < quote.byte_end)
    if not cuts or len(raw) != span.byte_end - span.byte_start:
        return [span]
    parts: list[QuoteSpanV1] = []
    at = span.byte_start
    for low, high in [*cuts, (span.byte_end, span.byte_end)]:
        if at < low:
            try:
                piece = raw[at - span.byte_start:low - span.byte_start].decode("utf-8")
            except UnicodeDecodeError:
                return [span]
            if (words := _WORDS.search(piece)) is not None:
                first = at + len(piece[:words.start()].encode("utf-8"))
                parts.append(span.model_copy(update={
                    "byte_start": first,
                    "byte_end": first + len(words.group().encode("utf-8"))}))
        at = max(at, high)
    return parts


def _by_old_clauses(spans: Sequence[QuoteSpanV1], judged: Sequence[_Judged],
                    quotes: Sequence[QuoteSpanV1], clauses: Sequence[QuoteSpanV1],
                    ) -> tuple[list[QuoteSpanV1], list[_Judged]]:
    """A plan's ``spans`` and ``judged`` sentences without the sentences it took whole that a
    kept memory quotes part of (``quotes``) and that hold one of the old value's own
    ``clauses`` (`_old_clauses`): they go by those clauses instead ("I used to live at 14 Elm
    Street" of "I used to live at 14 Elm Street, now I live at 27 Birch Lane.", whose new
    address a memory quotes)."""
    own = {_key(clause) for clause in clauses}
    whole = {_key(entry.span) for entry in judged
             if entry.target and entry.role is not None and _overlaps(entry.span, quotes)
             and _key(entry.span) not in own
             and any(clause.evidence_id == entry.span.evidence_id
                     and entry.span.byte_start <= clause.byte_start
                     and clause.byte_end <= entry.span.byte_end for clause in clauses)}
    return ([span for span in spans if _key(span) not in whole],
            [replace(entry, target=False) if _key(entry.span) in whole else entry
             for entry in judged])


def _in_context(asked: str, words: str) -> str:
    """What the judge reads of a request: its asked part, with the plugin's whole words beside
    it when they say more ("my old address (said as: "my old address since I moved to 27 Birch
    Lane")"): the asked part is what to forget, the rest only tells which value is old."""
    return asked if asked == words.strip() else f'{asked} (said as: "{words.strip()}")'


_GAVE_UP: Final = re.compile(
    r"卖|辞|离开|搬走|搬离|搬出|退掉|退了|"
    r"\b(?:sold|traded in|left|quit|gave up|got rid of|moved out of)\b", re.IGNORECASE)
"""What tells that a value was given up, never that one was taken up ("换了一辆", "got a")."""
_CHANGE_CUT: Final = re.compile(_CLAUSE_MARKS.pattern + r"|\s+(?:and|but|then)\s+", re.IGNORECASE)


def _given_up(text: str, low: int, high: int, gone: Sequence[str], stated: Sequence[str],
              ) -> list[tuple[int, int]]:
    """The clauses of the sentence a kept memory's quote (``text[low:high]``) lies in that tell
    a value of ``gone`` was given up ("我把思域卖了" of "我把思域卖了，换了一辆蓝色的
    卡罗拉", "I sold my Civic" of "I sold my Civic and got a Corolla"): each has a give-up
    verb, names a value of ``gone`` and none of what kept memories state (``stated``), and the
    quote lies in another clause of the sentence too, one with no such verb. Any other sentence
    gives none."""
    found: list[tuple[int, int]] = []
    for start, end in request_sentences(text):
        if high <= start or end <= low or is_request(text[start:end], complete=True):
            continue
        cuts = [(cut.start(), cut.end()) for cut in _CHANGE_CUT.finditer(text, start, end)]
        clauses = [(at, stop) for at, stop in zip(
            [start, *(stop for _, stop in cuts)], [*(at for at, _ in cuts), end], strict=True)
            if text[at:stop].strip()]
        if any(at < high and low < stop and not _GAVE_UP.search(text[at:stop])
               for at, stop in clauses):
            found += [(stop - len(text[at:stop].lstrip()), at + len(text[at:stop].rstrip()))
                      for at, stop in clauses if _GAVE_UP.search(text[at:stop])
                      and names_value(text[at:stop], gone)
                      and not names_value(text[at:stop], stated)]
    return found


def _states_new(statement: str, words: str) -> bool:
    """Whether a memory states the new value a request's words told after its asked part
    ("The user lives at 27 Birch Lane." of "my old address since I moved to 27 Birch Lane", or
    of the sentence "Forget my old address, I live at 27 Birch Lane now."): such a memory is
    never one the request takes. A value told whole ("555-9876", "jon@example.com") is stated
    only whole: the part another value shares ("555" of "The user's phone number is
    555-1234.", the old one) states nothing new."""
    reach = request_reach(words)
    rest = words[reach:] if reach is not None else words.strip()[len(asked_part(words)):]
    shared = (_value_words(rest) - _ASKED_WORDS) & _value_words(statement)
    partial = {term for token in _whole_values(rest) - _whole_values(statement)
               for term in content_terms(token)}
    return bool(shared - partial)


def _whole_values(text: str) -> set[str]:
    """The Latin values of a text as written, each whole: "555-9876", "27", "jon@example.com"."""
    return {token.strip(".+_-").lower() for token in re.findall(r"[A-Za-z0-9@.+_-]+", text)
            if any(char.isdigit() or char == "@" for char in token)}


_CHANGED_TO: Final = re.compile("(?:换|改)了?(?:成|为|到|新|一)")
"""A Chinese change told by what it changed to: "换了新号", "换成了", "改为"."""
_OLD_MARKS: Final = re.compile(
    "从|以前|原来|之前|曾经|旧|不再|不是|而非|不用|停用|作废|取代|代替|替代")
"""Words of a Chinese clause that name an old value: "从 5530" of "车位号从 5530 换成了 15530"."""
_OLD_ASKED: Final = re.compile(r"以前|原来|之前|曾经|旧|\b(?:old|previous|former)\b",
                               re.IGNORECASE)
"""A request for an old value ("忘掉我家以前的座机", "forget my old number")."""


_MAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
"""An e-mail address written in Latin letters, read out of a text in any script, one a Chinese
sentence gives right after its Han words too."""


def _changed_from(part: str, values: Sequence[str], *, han: bool = False) -> bool:
    """Whether a part of a Chinese clause telling what a value changed to shows a value of what
    is forgotten (``values``: statements and quoted words): one of their numbers or codes,
    whole or by one of its forms (`code_forms`: "1745" of "门禁密码1745", never "18256" for
    "818256"), one of their e-mail addresses, or a name a statement written in Latin letters
    gives ("思域" of "我的思域" beside "The user drives a 思域."). With ``han``, also a term of two
    Han characters or more of a value's that a Chinese statement or quote of theirs states
    (``forget_admission.value_terms``: "思域" of "我的思域" beside "我开一辆思域。")."""
    folded = part.casefold()
    return any(code_forms(value, part) for value in values) or any(
        mail.casefold() in folded for value in values for mail in _MAIL.findall(value)) or any(
        forgotten_values(value, [part]) for value in values if not _mostly_own(value)) or (
        han and bool(_HAN_RUN.search(part)) and bool(
            {term for value in values if _mostly_own(value) for term in value_terms(value)
             if len(term) > 1} & shown_terms(part)))


def _naming_clauses(span: QuoteSpanV1, text: str, statements: Sequence[str], *,
                    forgotten: Sequence[str] = ()) -> list[QuoteSpanV1]:
    """The clauses of a sentence (``text`` of ``span``), cut at clause marks in any script,
    that name a value of one of ``statements`` as replaced or ended
    (``forget_admission.names_replaced``), each cut to its parts naming the value when the
    rest of it names none (``forget_admission.naming_parts``): "不再打羽毛球" of "搬家后我改去
    西湖附近的攀岩馆攀岩了，不再打羽毛球。", "instead of playing badminton" of "Since the move I go
    climbing at a gym near West Lake instead of playing badminton.". A complete forget
    withholds them whatever its pick decided. For a request for an old value, a Chinese
    clause telling what the value changed to (`_CHANGED_TO`) names the new one after its verb:
    only what it names ahead of the verb is withheld, when that names a value of what is
    forgotten (``forgotten``: the targets' statements and quoted words; `_changed_from`:
    "门禁密码1745" of "门禁密码1745改成2960了", "我的思域" of "我的思域换成了卡罗拉。"
    beside "我开一辆思域。") or the clause names a value of one of ``statements`` or
    ``forgotten`` as replaced (``names_replaced``), and one naming none there names nothing
    ("借书证换了新号 18256" of "借书证换了新号 18256，旧的 818256 不用了。"). One that names a
    forgotten value after its verb is read as any other clause."""
    found: list[QuoteSpanV1] = []
    left: set[str] = set()
    start = 0
    old = any(old_value(statement) is not None or _OLD_ASKED.search(statement)
              for statement in statements)
    values = [*statements, *forgotten]
    for end in [*(match.start() for match in _CLAUSE_MARKS.finditer(text)), len(text)]:
        clause = text[start:end]
        lead = start + len(clause) - len(clause.lstrip())
        body = clause.strip()
        change = _CHANGED_TO.search(body) if old and not _OLD_MARKS.search(body) else None
        if change is not None and not _changed_from(body[change.end():], values):
            # Only what it names ahead of its verb can be the old value; the rest is the new.
            head = body[:change.start()].rstrip()
            if head and (_changed_from(head, values, han=True) or not forgotten and any(
                    len(re.sub(r"[ -]", "", code)) >= 4 for code in _CODE_RUN.findall(head))
                         or any(names_replaced(body, value, unsure=False) for value in values)):
                first = span.byte_start + len(text[:lead].encode("utf-8"))
                found.append(span.model_copy(update={
                    "byte_start": first, "byte_end": first + len(head.encode("utf-8"))}))
            start = end + 1
            continue
        if body and any(names_replaced(body, statement, unsure=False)
                        for statement in statements):
            for low, high in naming_parts(body, statements, strict=True):
                first = span.byte_start + len(text[:lead + low].encode("utf-8"))
                found.append(span.model_copy(update={
                    "byte_start": first,
                    "byte_end": first + len(body[low:high].encode("utf-8"))}))
                if _han(body[low:high]) and len(body[low:high]) > 1:
                    left.add(body[low:high])
        start = end + 1
    # A Chinese place a move left goes wherever the sentence names it, in its other clauses
    # too: "上海" of "我从北京搬到上海，又从上海搬到了杭州".
    for value in left:
        for match in re.finditer(re.escape(value), text):
            first = span.byte_start + len(text[:match.start()].encode("utf-8"))
            part = span.model_copy(update={
                "byte_start": first, "byte_end": first + len(value.encode("utf-8"))})
            if _key(part) not in {_key(other) for other in found}:
                found.append(part)
    return found


def _merged_sentences(
    first: _Picked, later: _Picked, quotes: Sequence[QuoteSpanV1],
) -> tuple[list[QuoteSpanV1], list[_Judged]]:
    """A complete prepare's sentences from both of its waves (`_complete_picks`): the forget
    requests first, then the picked sentences in position order, ``MAX_RESTATING_SPANS`` in
    all, and every sentence judged. A sentence the first wave picked before the targets were
    known that a target quotes is left to that target's own forget, as the second wave
    leaves it."""
    def key(span: QuoteSpanV1) -> tuple[str, int, int]:
        return span.evidence_id, span.byte_start, span.byte_end

    held: dict[str, list[tuple[int, int]]] = {}
    for span in quotes:
        held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    taken = {key(entry.span) for entry in (*first[3], *later[3]) if entry.role is None}

    def quoted(span: QuoteSpanV1) -> bool:
        return key(span) not in taken and any(
            span.byte_start < high and low < span.byte_end
            for low, high in held.get(span.evidence_id, ()))

    spans: dict[tuple[str, int, int], QuoteSpanV1] = {}
    for span in (*first[1], *later[1]):
        if not quoted(span):
            spans.setdefault(key(span), span)
    judged: dict[tuple[str, int, int], _Judged] = {}
    for entry in (*first[3], *later[3]):
        if not quoted(entry.span) and (key(entry.span) not in judged or entry.target):
            judged[key(entry.span)] = entry
    requests = [spans[found] for found in spans if found in taken]
    picked = sorted(found for found in spans if found not in taken)
    return ([*requests, *(spans[found] for found in picked)][:MAX_RESTATING_SPANS],
            list(judged.values()))


type _Asked = tuple[str, str, str]
"""One prepared plan of a forget by statement: its session, ``request_id`` and binding."""


def _asked_of(request: MemoryForgetStatementRequestV1) -> _Asked:
    """The prepared plan a confirmation names (`StatementForget._asked_key`)."""
    return request.client_session_id, request.request_id, request.plan_binding


class StatementForget:
    """Prepare and confirm forget by statement for one workspace.

    Args:
        writer: The single Writer.
        owner: The workspace's forget owner; every target goes through it.
        search: The runtime's Search; None refuses ``prepare`` (``service_unhealthy``).
        provider: The workspace's structured inference provider (the judge's).
        clock: The trusted millisecond clock.
        judge: The judge binding whose provider, model, effort, timeout and retries
            the pick's calls use; None reads the workspace's released extraction policy
            (the memory judge of that pipeline).
        complete: Whether forgets leave nothing that states the fact readable
            (``explicit-request-v2``); None reads the released extraction
            policy's in-chat forget rule.
        embedder: The workspace's embedding provider: a complete prepare embeds its
            statement once for the candidates in another language; None finds them by
            words only.
    """

    def __init__(
        self, writer: Writer, owner: ForgetOwner, *, search: SearchOperation | None,
        provider: StructuredInferenceProvider | None, clock: Callable[[], int],
        judge: InferenceBindingV1 | None = None, complete: bool | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self._writer, self._owner, self._search = writer, owner, search
        self._provider, self._clock, self._judge = provider, clock, judge
        self._complete_rule = complete
        self._embedder = embedder
        if complete and embedder is not None:
            # A forget told to forget completely keeps its runs' remainders as a complete
            # workspace's service does (``ForgetService``).
            owner.embed_remainders_with(
                lambda texts: workspace_embedding(writer, embedder, texts))
        self._wording_cache: dict[tuple[str, str], tuple[ForgetRewordV1, ...]] = {}
        # Per scope, at one commit: each entity's link to what it was held apart from
        # (`_held_apart`), None for an entity no Add minted so.
        self._held_links: dict[str, tuple[int, dict[str, _Link | None]]] = {}

    # Prepare ---------------------------------------------------------------------------
    def prepare(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1:
        """Search, pick and return the plan to confirm, or ``nothing_matched``.

        Raises:
            QuoteMemError: Search's own errors (``index_rebuilding`` under a fence,
                ``delivery_busy``); ``provider_unavailable`` when a pick decision got
                fewer than two answered votes; ``service_unhealthy`` without a
                Search or provider.
        """
        if self._search is None or self._provider is None:
            raise QuoteMemError("service_unhealthy", "Forget by statement has no Search or judge")
        if self._complete():
            asked = requested(request.statement, complete=True)
            if _old_car(asked[0] if len(asked) == 1 else request.statement, request.statement):
                # A plain request for an old car matches nothing: a car is told in several
                # memories and sentences (its make, its colour, its sale, the one that replaced
                # it), no rule tells the old one from the current one, and a pick of some of
                # them would report a forget that leaves the rest readable (`_old_car`).
                return MemoryForgetStatementPreparedV1(
                    status="nothing_matched", confirmation=None, expires_at=None,
                    candidates=[], decision=None)
            # The request is the one operation of its words in this session: an in-chat
            # forget of the same request already running is joined (`ErasureGate.operation`).
            key = self._handled_key(scope, request.client_session_id,
                                    asked[0] if len(asked) == 1 else request.statement)
            with gate_for(self._writer).operation(scope.scope_id, [key]) as joined:
                return self._unraced(scope, lambda: self._prepare_complete(
                    scope, grant, request, joined=joined))
        return self._unraced(scope, lambda: self._prepare_plain(scope, grant, request))

    def _unraced(
        self, scope: ScopeV1, build: Callable[[], MemoryForgetStatementPreparedV1],
    ) -> MemoryForgetStatementPreparedV1:
        """A plan never read from what an accepted forget of the scope is taking.

        The prepare waits for such a forget (`ForgetOwner.wait_unheld`), which gives the
        scope's hold generation at the instant nothing was withheld; it notes it with the
        ``erase_epoch``, builds its answer and compares them again: a forget accepted or
        finished meanwhile, or a candidate no longer at the head the plan read, makes it build
        again, up to `PREPARE_ATTEMPTS` times. A confirmation of the request this prepare runs
        that is accepted meanwhile refuses the prepare at once (``erasure_in_progress``): it
        is never answered from what that confirmation withholds, and never waits for it.

        Raises:
            QuoteMemError: ``erasure_in_progress`` when forgets of the scope kept changing it.
        """
        for _ in range(PREPARE_ATTEMPTS):
            noted = (self._owner.wait_unheld(scope), self._epoch(scope))
            prepared = build()
            if self._marks(scope) == noted and self._at_heads(scope, prepared):
                return prepared
        raise QuoteMemError("erasure_in_progress", "Forgets of the scope kept changing the plan")

    def _epoch(self, scope: ScopeV1) -> int:
        """The scope's ``erase_epoch``; -1 for a scope nothing was received in yet."""
        writer = self._writer
        key = f"erase_epoch:{scope.scope_id}"
        with writer.write_scope():
            return -1 if writer.get_control(key) is None else writer.get_counter(key)

    def _marks(self, scope: ScopeV1) -> tuple[int, int]:
        """The scope's hold generation and ``erase_epoch``: a change of either means a forget
        was accepted or finished."""
        return hold_generation(self._writer, scope.scope_id), self._epoch(scope)

    def _at_heads(self, scope: ScopeV1, prepared: MemoryForgetStatementPreparedV1) -> bool:
        """Whether every candidate a plan read is still at the head it read."""
        writer = self._writer
        with writer.write_scope():
            for row in prepared.candidates:
                item = writer.get_row("item", row.memory_id)
                if item is None or item["scope_id"] != scope.scope_id or (
                        item["current_revision_id"] != row.revision_id):
                    return False
        return True

    def _prepare_plain(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1:
        """A prepare that is not complete: Search, one pick, the plan. What an ``agent`` Add
        held apart from someone the request names joins the pick in its free places, the rest
        in one more pick (`_held_offered`)."""
        hits = self._hits(scope, request.user_id, request.statement, MAX_FORGET_CANDIDATES)
        candidates, erase_epoch = self._candidates(scope, hits)
        offered = self._held_offered(scope, [request.statement], frozenset(),
                                     [row.memory_id for row in candidates])
        free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
        candidates = [*candidates, *offered[:free]]
        extra = offered[free:]
        if not candidates:
            return MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=[], decision=None)
        pick = pick_targets(request.statement, self._pick_statements(scope, candidates),
                            self._sender(), rounds=_rounds)
        roles = list(pick.roles)
        chosen = sorted(pick.targets)
        if extra:
            extra_pick = pick_targets(request.statement, self._pick_statements(scope, extra),
                                      self._sender(), rounds=_rounds)
            roles += extra_pick.roles
            chosen += [len(candidates) + index for index in sorted(extra_pick.targets)]
            candidates = [*candidates, *extra]
        rows = [ForgetStatementCandidateV1(
            memory_id=row.memory_id, revision_id=row.revision_id, statement=row.statement,
            role=roles[index], target=index in chosen,
        ) for index, row in enumerate(candidates)]
        decision = _decision(pick, request.statement)
        if not chosen:
            return MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=rows, decision=decision)
        expires_at = self._clock() + INTENT_TTL_MS
        targets = tuple(ForgetStatementTargetV1(
            memory_id=candidates[index].memory_id,
            expected_revision_id=candidates[index].revision_id,
            expected_content_hash=IntegrityDigest(candidates[index].content_hash),
        ) for index in chosen)
        read = tuple(ForgetStatementCandidateRefV1(memory_id=row.memory_id,
                                                   revision_id=row.revision_id)
                     for row in candidates)
        binding = self._binding(scope, grant, request.client_session_id, request.request_id,
                                targets, read, erase_epoch, expires_at)
        confirmation = MemoryForgetStatementRequestV1(
            schema_version=1, user_id=request.user_id,
            client_session_id=request.client_session_id, request_id=request.request_id,
            targets=list(targets), candidates=list(read), erase_epoch=erase_epoch,
            expires_at=expires_at,
            plan_binding=binding,
        )
        return MemoryForgetStatementPreparedV1(
            status="confirmation_required", confirmation=confirmation, expires_at=expires_at,
            candidates=rows, decision=decision)

    def _prepare_complete(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, joined: str | None = None,
    ) -> MemoryForgetStatementPreparedV1:
        """A complete prepare (``explicit-request-v2``; module docstring): memories and
        sentences, by words and by vector, the judge's picks less what states another fact.

        The statement's Search and its embedding run together; the memory pick,
        the clause pick of every candidate that splits into clauses and the sentence picks
        of the statement's own words run together; only the picks that need the targets
        (the other memories sharing a target's words, the sentences a target's words or
        quotes find that were not judged yet) follow. The picks are the in-chat forget's
        (`_matched`, `_pick_sender`), so both paths of one request decide alike;
        after an in-chat forget of the same request of the session, only what
        changed since it read the scope is read, and ``earlier`` reports what it did.
        """
        # A request sentence sent as it was said ("Forget my old address, I live at 27 Birch
        # Lane now.") is read as the in-chat forget reads it: its words of the
        # fact, without the asking words or a clear replacement after them.
        asked = requested(request.statement, complete=True)
        statement = asked[0] if len(asked) == 1 else request.statement
        sender = self._pick_sender()
        handled = self._handled_key(scope, request.client_session_id, statement)
        # A prepare that joined an in-chat request ending in a symbol under its plugin reading
        # (``joined``) reports that request's record when it has none of its own.
        earlier = self._earlier(scope, handled) or (
            None if joined is None else self._earlier(scope, joined))
        entry = self._entry(scope, key=handled)
        # The plugin's whole statement keys the request; the judge and the
        # matching read only what it asks to forget, never the new value told after it
        # ("my old address" of "my old address since I moved to 27 Birch Lane"); the first pick
        # sees the whole words beside it, which tell which stored value is the old one.
        words = statement
        statement = asked_part(statement)
        # A request asking a name: a target tying a name to someone by a role gives it too.
        asks = asks_name(statement)
        # A request for a nickname forgets another name, never the name (`_names`).
        nick = nickname_request(statement)
        # An in-chat forget of the same request already judged the scope: only what changed
        # after it is read, so the two paths never contradict each other. It
        # read the whole scope itself unless a forget by statement had settled it first. A
        # forget that matched nothing settles nothing: the user asking again is read whole.
        after = None if entry is None or "forgotten" not in (entry.statement, entry.in_chat) \
            else max((seq for seq in (entry.statement_seq, entry.chat_seq) if seq is not None),
                     default=None)
        # The commit read before the scope is: its confirmation checks what was stored after
        # it (`_confirm_swept`), and a later in-chat forget reads what changed after it.
        read_seq = self._commit_seq()
        hits, (phrases, embedded) = _together(
            lambda: self._hits(scope, request.user_id, probe(statement), CHAT_SEARCH_TOP_K),
            lambda: self._phrases([probe(statement)]))
        phrase = phrases[0] if phrases else None
        candidates, erase_epoch, _ = self._matched(
            scope, hits, phrase, self._memories(scope) if phrase is not None else [],
            after=after)
        changed = None if after is None else {
            row.memory_id for row in self._memories(scope, after=after)}
        # A person asked as a whole, and what an ``agent`` Add held apart from them or under
        # the name the request writes, by the link it recorded (`_whole_of`, `_held_due`);
        # what it held apart from someone else the request names joins the pick's candidates
        # in its free places, the rest in one more pick (`_held_offered`).
        people_rows, resolved = self._whole_of(scope, [statement])
        due, due_rows = self._held_due(scope, [statement], resolved)
        offered = [row for row in self._held_offered(
            scope, [statement], due, [row.memory_id for row in candidates])
            if changed is None or row.memory_id in changed]
        free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
        candidates = [*candidates, *offered[:free]]
        extra = offered[free:]
        summaries = {row.memory_id for row in self._summaries(scope)}
        indexed = dict(enumerate(candidates))

        def first_pick() -> ForgetPickV1 | None:
            return (pick_targets(_in_context(statement, words),
                                 self._pick_statements(scope, candidates), sender,
                                 rounds=_rounds, minimal=False) if candidates else None)

        pick, (early_roles, early_calls), first = _together(
            first_pick, lambda: self._clause_roles(statement, indexed, sender),
            lambda: self._complete_picks(scope, [statement], {}, summaries, sender,
                                         phrases=phrases, veto=exclusion, after=after))
        calls = early_calls + first[2]
        chosen: list[int] = []
        excluded: dict[int, Exclusion] = {}
        bundled: set[int] = set()
        if pick is not None:
            calls += pick.calls
            spared = _spared(candidates, pick.roles)
            chosen = sorted({*pick.targets,
                             *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
                            - spared)
            excluded = {i: why for i in chosen
                        if (why := exclusion(statement, candidates[i].statement)) is not None}
        picked = {i: candidates[i] for i in chosen if i not in excluded}
        targets: dict[str, _Candidate] = {row.memory_id: row for row in picked.values()}
        extra_rows: list[_Candidate] = []
        if extra:
            extra_pick = pick_targets(_in_context(statement, words),
                                      self._pick_statements(scope, extra), sender,
                                      rounds=_rounds, minimal=False)
            calls += extra_pick.calls
            extra_rows = [extra[i] for i in sorted(
                {*extra_pick.targets,
                 *(i for i, role in enumerate(extra_pick.roles) if role in _PARTS)}
                - _spared(extra, extra_pick.roles))
                if exclusion(statement, extra[i].statement) is None]
            targets.update((row.memory_id, row) for row in extra_rows)
        records = self._request_records(scope, [statement])
        for row in records:
            if changed is None or row.memory_id in changed:
                targets.setdefault(row.memory_id, row)
        # A request to forget a person's or an animal's name takes every memory giving that
        # name, whatever the judge picked (`_referent_namers`).
        named_rows, given_names, uncertain, within = self._referent_namers(scope, [statement])
        for row in named_rows:
            targets.setdefault(row.memory_id, row)
        # A request for a detail of a thing (its colour, its breed, the place the user works
        # or which place of a kind) forgets the value, never the thing. One for an age whose
        # picks or rule give a name that another memory still shows is read as any other
        # forget: the name goes with the age, and so do the memories showing it (`_detail`).
        detail = self._detail(scope, statement, words, targets, given_names,
                              uncertain=uncertain, within=within)
        # A request for an old value takes the values a later one replaced, and one for a
        # person as a whole every memory of that one person (`_old_values`, `_whole_people`).
        old_rows, old_calls, holding = self._old_values(
            scope, [(statement, candidates, words if tells_new(words) else request.statement)],
            sender)
        # An old value no memory states, told beside the new one in the sentence the one pick
        # quotes, goes by its own clauses (`_old_clauses`).
        old_spans, old_judged, used = self._old_clauses(scope, holding, statement, sender)
        calls += old_calls + used
        # A value that holds now, taken for the old one its contrast names, tells the old value
        # only in that contrast (`_old_tails`).
        old_tails = self._old_tails(old_rows)
        ruled_rows = [row for row in (*old_rows, *people_rows, *due_rows,
                                      *self._detail_rows(scope, detail))
                      if changed is None or row.memory_id in changed]
        for row in ruled_rows:
            targets.setdefault(row.memory_id, row)
        # Nor does it take a pick the request does not ask for: a fact not showing the name,
        # or the user's having the one named (`_unnamed_picks`).
        ruled_ids = {row.memory_id for row in (*named_rows, *records, *ruled_rows)}
        for memory_id in self._unnamed_picks(
                scope, targets, {row.memory_id for row in (*picked.values(), *extra_rows)}
                - ruled_ids, given_names, [statement]):
            del targets[memory_id]
        later_roles: dict[int, list[str]] = {}
        later: _Picked = ([], [], 0, [], set())
        if targets:
            missing = {i: row for i, row in picked.items() if i not in early_roles}
            judged_keys = frozenset(
                (entry.span.evidence_id, entry.span.byte_start, entry.span.byte_end)
                for entry in first[3])
            (later_roles, later_calls), later = _together(
                lambda: (self._clause_roles(statement, missing, sender) if missing
                         else ({}, 0)),
                lambda: self._complete_picks(
                    scope, [statement], targets, summaries, sender, phrases=phrases,
                    veto=exclusion, skip=judged_keys, after=after,
                    against_request=detail is not None))
            calls += later_calls + later[2]
        roles = {**early_roles, **later_roles}
        bundled = {index for index in picked if index in roles
                   and any(role in _PARTS for role in roles[index])
                   and "unrelated" in roles[index]}
        for row in later[0]:
            targets.setdefault(row.memory_id, row)
        spans, judged = _merged_sentences(first, later, [span for row in targets.values()
                                                         for span in row.quotes])
        spans = list({_key(span): span for span in (*spans, *old_spans)}.values())[
            :MAX_RESTATING_SPANS]
        judged = [*judged, *old_judged]
        if old_spans:
            # A sentence a current value quotes goes by its old value's own clauses, not whole:
            # withheld whole, the current value would hang on the keepers to stay readable.
            spans, judged = _by_old_clauses(
                spans, judged, [span for row in holding for span in row.quotes], old_spans)
        if lived_value(statement) is not None:
            # Where the user lived withholds no sentence a current home's memory quotes, so
            # that memory stays readable (fail closed).
            held = self._home_quotes(scope)
            homes = {_key(entry.span) for entry in judged
                     if entry.target and _overlaps(entry.span, held)}
            spans = [span for span in spans if _key(span) not in homes]
            judged = [replace(entry, target=False) if _key(entry.span) in homes else entry
                      for entry in judged]
        # A memory naming the asked value as one it replaced or ended ("... instead of playing
        # badminton"), about whom the fact is (``_naming_subjects``) and about no other person
        # (``names_replaced``), may still tell it whatever the pick decided: a word rule only
        # nominates it, and it is taken, as a bundle of the request's fact (its
        # other value told again), once the forget judge confirms it states or presupposes the
        # fact (``_confirmed``); the prepare names each among its targets. So may a past
        # memory, which is no candidate (``_naming``).
        replacing = self._owner.forgets_completely()
        subjects = self._naming_subjects(scope, targets) if replacing else frozenset[str]()
        about = self._subjects(scope, [row.memory_id for row in candidates]) if replacing \
            else {}
        nominated = {index: row for index, row in enumerate(candidates if replacing else [])
                     if row.memory_id not in targets and index not in excluded
                     and about.get(row.memory_id) in subjects
                     and names_replaced(row.statement, statement, unsure=False)}
        past_rows = self._naming(scope, [statement], targets, subjects) if replacing else []
        # What the targets forget: a clause telling what a value changed to names it ahead of
        # its verb (`_naming_clauses`).
        forgotten = self._target_texts(targets)
        named = {_key(entry.span): parts for entry in (judged if replacing else [])
                 if not entry.target and entry.excluded is None
                 and (parts := _naming_clauses(entry.span, entry.text, [statement],
                                               forgotten=forgotten))}
        if named:
            judged = [replace(entry, target=True) if _key(entry.span) in named else entry
                      for entry in judged]
            spans = list({_key(span): span for span in (
                *spans, *(part for parts in named.values() for part in parts))}.values())[
                    :MAX_RESTATING_SPANS]
        if replacing:
            # A sentence the judge never read (one sharing only the value word) still tells
            # the asked value when it names it as replaced (``_naming_sentences``).
            spans = list({_key(span): span for span in (
                *spans, *self._naming_sentences(scope, [statement], forgotten=forgotten))
            }.values())[:MAX_RESTATING_SPANS]
            # A request naming a value no pick read as stated, which a memory names as ended
            # or not the case ("forget Halvorsen Shipping" beside "The user's dad is no longer
            # with Halvorsen Shipping."), asks the forget judge about the memories showing it
            # (`_asked_namers`): those it confirms go as a past memory naming it would.
            past_rows = self._asked_namers(scope, statement, past_rows,
                                           found=len(targets) + len(spans) + len(nominated))
        # What a word rule nominates is taken only once the judge confirms it; without an
        # answer, or with a contested one, the prepare refuses, to be asked again
        # (``provider_unavailable``). What the targets' links take by the rule is not asked.
        allowed = set[str]()
        declined: list[str] = []
        if replacing and (targets or spans or nominated or past_rows):
            ruled = self._ruled(scope, targets, spans, {
                candidates[index].memory_id for index in bundled}, [statement])
            trial = {**targets, **{row.memory_id: row for row in (*nominated.values(),
                                                                     *past_rows)}}
            trial_bundles = {*(candidates[index].memory_id for index in (*bundled, *nominated)),
                             *(row.memory_id for row in past_rows)}
            nominees = list(dict.fromkeys(
                nominee for nominee in (
                    *(row.memory_id for row in (*nominated.values(), *past_rows)),
                    *self._nominations(scope, trial, spans, None if trial or not spans
                                       else self._seed(scope, statement, spans, phrase),
                                       bundled=trial_bundles, words=[statement]))
                if nominee not in ruled))
            confirmed = self._confirmed(scope, [statement], nominees, sender)
            if confirmed is None:
                raise QuoteMemError("provider_unavailable",
                                    "The forget judge could not settle what the forget takes")
            allowed, judge_calls = confirmed
            calls += judge_calls
            declined = [nominee for nominee in nominees if nominee not in allowed]
        for index, row in nominated.items():
            if row.memory_id in allowed:
                targets[row.memory_id] = row
                bundled.add(index)
        named_past = [row.memory_id for row in past_rows if row.memory_id in allowed]
        targets.update((row.memory_id, row) for row in past_rows if row.memory_id in allowed)
        # A judge's pick naming another entity than the one a name request resolved to goes
        # back to the judge's kept memories: neither it nor its name goes; so
        # does a later pick the request does not ask for (`_unnamed_picks`).
        for memory_id in {*self._other_namers(scope, targets, given_names),
                          *self._unnamed_picks(
                              scope, targets, {row.memory_id for row in later[0]} - ruled_ids,
                              given_names, [statement])}:
            del targets[memory_id]
        # Where the user lived takes no current home, and no request takes the new value it
        # told (`_kept_homes`, `_states_new`).
        kept_homes = self._kept_homes(scope, targets, [statement], [words, request.statement])
        for memory_id in {*kept_homes, *self._current_values(
                scope, [statement], targets, {row.memory_id for row in old_rows})}:
            del targets[memory_id]
        # A request for the name of a place or organisation of someone's ("the name of my
        # daughter's school") asks that one's names alone: the name rules take no name of
        # its owner ("Ruby"), whatever the targets give besides (`_kind_names`).
        if asks and not nick and not given_names:
            given_names = self._kind_names(scope, [statement], list(targets))
        # What a target forgets must not stay readable beside it: a memory the plan leaves
        # that the forget judge finds still states or presupposes a target's statement ("The
        # user lives at 27 Pine Lane now, not 14 Oak Street." beside a forgotten "The user used
        # to live at 14 Oak Street.") is a target too, reworded below without the value when it
        # can be and taken whole when not, as a bundle tombstoned by the user's words; such a
        # sentence no memory quotes is withheld (`_residuals`). A kept home stays (fail
        # closed), unless it names the forgotten value as what is not the case. A detail
        # request is read by its forms alone, but an age, which other words may tell.
        residual_ids: set[str] = set()
        residual_texts: list[str] = []
        residual_held: set[tuple[str, int, int]] = set()
        if replacing and (targets or spans) and _residual_detail(detail):
            residual_ids, spans, used, residual_texts, residual_held = self._plan_residuals(
                scope, targets, spans, judged, sender, kept=kept_homes,
                bundles={candidates[index].memory_id for index in bundled})
            calls += used
            bundled |= {index for index, row in enumerate(candidates)
                        if row.memory_id in residual_ids}
        # A bundle goes for the user's words, not for its own value (``ForgetOwner.chains``).
        bundle_ids = {*(candidates[index].memory_id for index in bundled), *named_past,
                      *residual_ids}
        # An old value's own clause of the sentence telling the change goes with it.
        spans = list({_key(span): span for span in (*spans, *self._given_up_clauses(
            scope, [statement], targets, spans))}.values())[:MAX_RESTATING_SPANS]
        if replacing and (targets or spans):
            # The assistant's echoes of what is forgotten state it too.
            spans = list({_key(span): span for span in (*spans, *self._echoes(
                scope, [*(span for row in targets.values() for span in row.quotes), *spans],
                self._echoed(scope, [statement], targets, bundle_ids)))}.values())[
                    :MAX_RESTATING_SPANS]
        # What tells the request's referent: the request, what the forget
        # takes and the memories the judge found to name or state it.
        context = [*targets, *(row.memory_id for index, row in enumerate(candidates)
                               if pick is not None and pick.roles[index] in _TELLING)]
        # A memory taken for still telling a forgotten fact is reworded against that fact,
        # which may be a sentence the judge took and no target states (`_plan_residuals`).
        sources: list[str] = [statement, *(row.statement for row in self._rows(scope, context)),
                              *old_tails, *(text for text in residual_texts if residual_ids)]
        # A colour or a breed is a value of the thing itself: the names its memories give
        # are not what the request forgets. Nor are an age's, unless the request's later picks
        # give a name that another memory still shows: it is then read as any other forget
        # (`_age_read`), and a rewording keeping the names is not planned (`_detail_plans`).
        own_names = not attribute(self._age_read(scope, detail, list(targets), targets,
                                                 given_names, uncertain=uncertain,
                                                 within=within))
        # Only a request to forget a name lets a tie stand for it (`_reword_plans`): "forget
        # my wife's name", "forget Marcus's name", never "forget that Sofia is my wife".
        tie_names = asks
        wordings: dict[str, ForgetRewordV1] = {}
        bundle_parts: dict[str, list[QuoteSpanV1]] = {}
        form_parts: dict[str, list[QuoteSpanV1]] = {}
        if replacing and targets:
            # A target that tells the forgotten detail beside a fact of its own ("The user plays
            # badminton at 星河体育馆 on weekends." for "which sports hall I play at") is reworded
            # without it; only the detail's words are withheld, as sentences of the request.
            # A memory taken for still telling a target's fact gives no name of its own.
            target_names = self._forgotten_names(
                scope, given_names, self._names(scope, [
                    memory_id for memory_id in targets if memory_id not in residual_ids],
                    ties=asks, aliases=nick)
                if own_names else frozenset(), uncertain=uncertain, within=within)
            # A target showing the asked colour or breed of the thing is reworded without it,
            # its other facts and the thing's name kept (`_detail_plans`).
            attributes, used = self._detail_plans(scope, statement, detail, list(targets),
                                                  sender, own_names=own_names)
            calls += used
            plans, used = self._reword_plans(
                scope, statement, [memory_id for memory_id in targets
                                   if memory_id not in attributes],
                target_names, sources, context, sender, ties=tie_names,
                exists={row.statement.casefold() for row in self._memories(scope)},
                detail=detail)
            calls += used
            located: dict[str, ForgetRewordPlanV1] = {}
            unshown_ids: set[str] = set()
            for row in self._rows(scope, [*plans, *attributes]):
                if row.memory_id in attributes:
                    plan, forms = attributes[row.memory_id]
                    parts = self._form_spans(row.quotes, forms)
                    if parts and _rewordable(row, parts):
                        # Its value goes from every other readable sentence telling it of the
                        # thing, as its forget whole would have withheld it there too.
                        located[row.memory_id] = plan
                        bundle_parts[row.memory_id] = [
                            *parts, *self._detail_token_spans(scope, detail, forms)]
                    continue
                plan, removed = plans[row.memory_id]
                texts = self._quote_texts(row.quotes)
                parts = self._value_spans(row.quotes, self._han_located(
                    row.quotes, _code_located(removed, texts), [statement, *self._quote_texts([
                        span for other in targets.values() if other.memory_id != row.memory_id
                        for span in other.quotes])]))
                # A memory reworded without its contrast tail loses the contrast its quotes
                # tell too (`_with_contrasts`).
                parts = _with_contrasts(row, parts, texts, sources)
                # Every group of its support must lose a byte, or its present wording, which
                # shows the detail, would stay readable should its rewording fail. A target whose
                # quotes show none of it ("My boss works from the Berlin office." of "The user's
                # boss Henrik works from the Berlin office.") loses none: only its statement
                # shows the detail, and a failed rewording forgets it whole.
                unshown = not parts and _unshown(self._quote_texts(row.quotes), removed,
                                                 self._quote_before(row.quotes))
                if unshown:
                    unshown_ids.add(row.memory_id)
                if plan.statement != row.statement and ((parts and _rewordable(row, parts))
                                                        or unshown):
                    # What it leaves out goes from every other readable sentence showing it,
                    # as its forget whole would have withheld it there too.
                    parts = [*parts, *self._value_token_spans(scope, [
                        value for value in removed if name_norm(value) not in {
                            name_norm(name) for _, name in target_names}])]
                    located[row.memory_id], bundle_parts[row.memory_id] = plan, parts
            # The plan's forgets write its rewordings: one with nothing to withhold needs
            # another target or a sentence left to forget, else it goes whole.
            if not spans and all(memory_id in located for memory_id in targets):
                for memory_id in unshown_ids:
                    located.pop(memory_id, None)
                    bundle_parts.pop(memory_id, None)
            found_bundles, used = self._embedded(scope, located)
            embedded += used
            wordings.update(found_bundles)
        # A value the request asks of a target ("青柠科技" of "The user works at 青柠科技." for
        # "忘掉我在青柠科技工作过") goes from every readable sentence of the scope showing it,
        # whatever forgets the target, reworded or whole; a name request's
        # names go by the name rules instead.
        # Only the value an English target states, an employer or a thing, never a place or
        # time it holds at ("Xuhui" of "... at a club in Xuhui.", `names_value`), a place it
        # is in, goes to or comes from ("lives in Shanghai": a sentence sharing only the
        # place tells another fact), nor a name a naming verb gives.
        # A request asking a detail ("forget where I work") asks a target's own value too,
        # where the target holds at it ("a designer at Bluefin Labs").
        # A request for an old value asks no name of its kind ("PIN" of "my old locker PIN"):
        # the value that holds now keeps it.
        kind = old_value(statement)
        asked_spans = [] if asks or not replacing else self._value_token_spans(scope, [
            run for row in targets.values() if english(row.statement)
            for run in dict.fromkeys([
                *(run for run in asked_sources(statement, [row.statement])[1:]
                  if names_value(run, [row.statement])),
                *detail_values(row.statement, statement)])
            if run != row.statement and not re.search(
                rf"\b(?:in|to|from|near|around|named|called)\s+(?:the\s+)?{re.escape(run)}",
                row.statement, re.IGNORECASE)
            and not (kind is not None and token_contained(run, kind))])
        # The values asked of a target naming another too: the forget shadow and the rewording
        # keep the other (`_asked_shadow`, ``ForgetOwner._kept_names``).
        asked_names = self._asked_shadow(statement, [row.statement for row in targets.values()])
        base_targets, base_spans = dict(targets), list(spans)
        base_bundled, base_bundle_ids = set(bundled), set(bundle_ids)
        # What an ``agent`` Add held apart from someone the plan takes as a whole, or whose name
        # it takes, with the memories its forgets take besides its targets ("The user's friend
        # is named Bella." resting on a forgotten sentence), goes with them whatever the
        # request's words (`_held_into`); a target the plan rewords is not taken.
        ruled_rows.extend(self._held_into(
            scope, base_targets, base_spans, words=[statement], allowed=frozenset(allowed),
            bundled=base_bundle_ids, rewordings=tuple(wordings.values()), names=given_names))
        # The sentences the judge took, and those the contrast rule holds for still telling a
        # forgotten fact (`_residuals`): what a reworded memory keeps of its quote stays of each.
        taken_sentences = {_key(entry.span) for entry in judged if entry.target} | residual_held
        rounds_left: int = MAX_REWORDINGS + 2
        planned_more = False
        left: list[str] = []
        taken_left = False
        seed: ForgetSeedV1 | None = None
        planned: tuple[ForgetStatementTargetV1, ...] = ()
        read: tuple[ForgetStatementCandidateRefV1, ...] = ()
        planned_ids: set[str] = set()
        bundles: list[str] = []
        names = frozenset[tuple[str, str]]()
        affected: list[ForgetStatementAffectedV1] = []
        admitted: list[ForgetRewordV1] = []
        plan_withheld: tuple[QuoteSpanV1, ...] = ()
        while True:
            # The plan with its reworded targets kept and their details withheld. Read again until
            # every rewording it plans is one its forgets write (``ForgetOwner.admit_rewordings``),
            # so the confirmation does what the prepare says.
            targets, spans = dict(base_targets), list(base_spans)
            bundled, bundle_ids = set(base_bundled), set(base_bundle_ids)
            for memory_id, parts in bundle_parts.items():
                if memory_id in wordings:
                    merged = list({_key(span): span for span in (*spans, *parts)}.values())
                    if len(merged) > MAX_RESTATING_SPANS:
                        # Not every sentence showing what it leaves out could be withheld: it
                        # goes whole, as before (fail closed).
                        del wordings[memory_id]
                        continue
                    del targets[memory_id]
                    bundled -= {index for index, row in enumerate(candidates)
                                if row.memory_id == memory_id}
                    bundle_ids.discard(memory_id)
                    spans = merged
            # Every form of what a reworded memory leaves out goes from its own quotes too,
            # another script's in parentheses as well ("罗晓东（Luo Xiaodong）").
            spans = list({_key(span): span for span in (*spans, *(
                span for memory_id in wordings if memory_id not in bundle_parts
                for span in form_parts.get(memory_id, ())))}.values())[:MAX_RESTATING_SPANS]
            # A sentence the judge took, or the contrast rule held, that a memory reworded
            # without its contrast tail quotes is withheld but for what the memory keeps of its
            # quote, so the new wording rests on it ("I joined Pellucid Robotics" of "I joined
            # Pellucid Robotics instead of Harrowgate Labs."; "my sister lives in Ostrava" of
            # "Sorry, my sister lives in Ostrava, not in Varnholm."): the tail's value, and the
            # contrast its quote tells, are withheld all the same. Such a memory states the
            # value that holds now, never the forgotten one.
            spans = self._sparing(scope, spans, wordings, sources, [bundle_parts, form_parts],
                                  taken_sentences)
            # A memory taken whole for still telling a forgotten fact goes with all its quotes,
            # as sentences of the plan: a target's forget taking it as a replacer withholds
            # only the parts it reads as naming the value (`_residuals`).
            spans = self._whole_quotes(scope, spans, residual_ids & set(targets))
            # A past memory the plan leaves unreadable is taken whole when a later memory that
            # replaced it still names its value, so its forget takes that memory too
            # (``promoted``).
            listed_ids = {row.memory_id for row in candidates}
            promoted = [*named_past, *(row.memory_id for row in (*named_rows, *ruled_rows)
                                       if row.memory_id not in listed_ids
                                       and row.memory_id in targets), *self._promoted(
                scope, targets, spans, None if targets or not spans
                else self._seed(scope, statement, spans, phrase), about=[statement],
                bundled=bundle_ids, allowed=allowed)]
            # A memory the plan rewords names the value no more: it is not taken.
            for memory_id in promoted:
                if memory_id in wordings:
                    targets.pop(memory_id, None)
            promoted = [memory_id for memory_id in promoted if memory_id not in wordings]
            if not targets and not spans:
                break
            # Only sentences state the fact: its forget is prepared below, while the
            # statement's vector is at hand for its tombstone.
            seed = None if targets else self._seed(scope, statement, spans, phrase)
            planned = tuple(ForgetStatementTargetV1(
                memory_id=row.memory_id, expected_revision_id=row.revision_id,
                expected_content_hash=IntegrityDigest(row.content_hash),
            ) for row in list(targets.values())[:MAX_FORGET_TARGETS])
            reworded_targets = [memory_id for memory_id in bundle_parts if memory_id in wordings]
            if targets or reworded_targets:
                # Every other sentence showing a name the forget takes loses that name alone
                # (`_name_token_spans`), a reworded target's too.
                kept_names = [*(target.memory_id for target in planned
                                if target.memory_id not in bundle_ids), *reworded_targets]
                spans = _with_names(spans, self._name_token_spans(
                    scope, kept_names, self._forgotten_names(
                        scope, given_names, self._names(scope, kept_names, ties=asks,
                                                        aliases=nick,
                                                        every=asks and not nick)
                        if own_names else frozenset(), uncertain=uncertain, within=within),
                    self._sessions(scope, [*targets.values(), *self._rows(
                        scope, reworded_targets)], request.client_session_id), within))
            # The asked values' every occurrence too, but where the plan withholds it already:
            # the prepare refuses rather than leave one readable (``budget_exceeded``).
            spans = _with_names(spans, [span for span in asked_spans if not any(
                span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
                and span.byte_end <= other.byte_end for other in spans)])
            # A promoted target was read by the plan too, so the confirmation checks its head.
            # So is a memory taken for still telling a forgotten fact that no candidate listed
            # (`_plan_residuals`): a plan of memories names the candidates it read.
            unlisted = [memory_id for memory_id in dict.fromkeys([*promoted, *sorted(residual_ids)])
                        if memory_id in targets and memory_id not in listed_ids]
            read = tuple(ForgetStatementCandidateRefV1(memory_id=row.memory_id,
                                                       revision_id=row.revision_id)
                         for row in [*candidates, *(targets[memory_id] for memory_id in unlisted)])
            # A bundled target's forget tombstones the user's words.
            planned_ids = {target.memory_id for target in planned}
            bundles = [candidates[index].memory_id for index in sorted(bundled)
                       if candidates[index].memory_id in planned_ids]
            # A past memory naming the asked value bundles it with its own new value: it is
            # tombstoned by the user's words, so its new value may be told again.
            bundles += [memory_id for memory_id in named_past
                        if memory_id in planned_ids and memory_id not in bundles]
            # So does a memory taken whole for still telling a target's fact (`_residuals`).
            bundles += [memory_id for memory_id in sorted(residual_ids)
                        if memory_id in planned_ids and memory_id not in bundles]
            names = self._forgotten_names(
                scope, given_names, self._names(
                    scope, [memory_id for memory_id in planned_ids if memory_id not in bundles],
                    ties=asks, aliases=nick, every=asks and not nick)
                if own_names else frozenset(), uncertain=uncertain, within=within)
            # A reworded target whose left-out words the plan could not withhold everywhere
            # goes whole (fail closed), and the plan is read again.
            held_keys = {_key(span) for span in spans}
            unheld = [memory_id for memory_id, parts in bundle_parts.items()
                      if memory_id in wordings
                      and any(_key(part) not in held_keys for part in parts)]
            if unheld:
                # Each pass drops one wording at least, so the loop ends.
                _keep_wordings(wordings, [
                    memory_id for memory_id in wordings if memory_id not in unheld])
                continue
            affected, taken, admitted, plan_withheld = self._affected(
                scope, [target.memory_id for target in planned], spans, seed, promoted,
                bundled=set(bundles), words=[statement], allowed=allowed, names=given_names,
                uncertain=uncertain, tie_names=asks, aliases=nick, within=within,
                rewordings=list(wordings.values()), asked=asked_names, own_names=own_names)
            listed = {entry.memory_id for entry in affected}
            if replacing and (affected or declined) and not planned_more:
                # A memory the plan leaves unreadable or forgets for still showing a forgotten
                # name or value, and a later one it takes for naming the forgotten value, is
                # reworded without the forgotten detail when it tells another fact too;
                # a current one taken only for its link to what is
                # forgotten, which shows none of it, stays as it is.
                planned_more = True
                current = {row.memory_id for row in self._memories(scope)}
                chained = [memory_id for memory_id in taken if memory_id in current]
                # A nomination the judge declined that still names a value of the request or
                # of a target as the one it replaced or left ("The user moved from 上海 to 杭州
                # last month." beside a forgotten "The user lives in 上海."), and that the plan
                # would leave readable and unlisted, is reworded without the value, or taken
                # when it cannot be.
                stated = [statement, *(row.statement for row in targets.values())]
                asked = asked_sources(statement, stated[1:])
                left = [row.memory_id for row in self._rows(scope, declined)
                        if row.memory_id in current and row.memory_id not in listed
                        and row.memory_id not in targets and any(
                            names_replaced(row.statement, value, unsure=False)
                            for value in stated) and forgotten_values(row.statement, asked)]
                # The targets the plan promoted tell the forgotten values too ("The user
                # lives in Shanghai." behind "The user moved from Shanghai to Hangzhou last
                # month."), and so does a past memory it takes ("The user's son attends Qiming
                # Kindergarten." behind "The user's son no longer attends Qiming Kindergarten
                # and has transferred to Lanwan Kindergarten.").
                context = list(dict.fromkeys([*targets, *context]))
                sources = [statement, *(row.statement for row in self._rows(scope, context)),
                           *old_tails, *(text for text in residual_texts if residual_ids),
                           *_older_statements(affected, current)]
                rest = [*(entry.memory_id for entry in affected
                          if entry.memory_id in current and entry.memory_id not in wordings),
                        *left]
                # One showing the asked colour or breed is reworded without it, as a target
                # is (`_detail_plans`).
                attributes_more, used = self._detail_plans(scope, statement, detail, rest,
                                                           sender, own_names=own_names)
                calls += used
                more, used = self._reword_plans(
                    scope, statement, [memory_id for memory_id in rest
                                       if memory_id not in attributes_more],
                    names, sources, context, sender, ties=tie_names, keep=frozenset(chained),
                    detail=detail)
                calls += used
                more = {**more, **attributes_more}
                found_more, used = self._embedded(
                    scope, {memory_id: plan for memory_id, (plan, _) in more.items()})
                embedded += used
                rows_more = {row.memory_id: row for row in self._rows(scope, list(found_more))}
                form_parts.update((memory_id, [*self._form_spans(
                    rows_more[memory_id].quotes, self._han_located(
                        rows_more[memory_id].quotes, more[memory_id][1], [
                            statement, *self._quote_texts([
                                span for row in targets.values() for span in row.quotes])])),
                    *(self._detail_token_spans(scope, detail, more[memory_id][1])
                      if memory_id in attributes_more else ())])
                    for memory_id in found_more if memory_id in rows_more)
                if found_more:
                    wordings.update(found_more)
                    continue
            # What the plan's forgets do not write is not planned, and the plan is read again
            # without it.
            admitted_ids = {wording.memory_id for wording in admitted}
            if admitted_ids == set(wordings):
                wordings.clear()
                wordings.update((wording.memory_id, wording) for wording in admitted)
                unworded = {memory_id for memory_id in left if memory_id not in wordings}
                if unworded and not taken_left:
                    # Read again with them taken: the forget judge's no settles only that
                    # they do not state the fact whole.
                    taken_left = True
                    allowed |= unworded
                    continue
                break
            rounds_left -= 1
            _keep_wordings(wordings, admitted_ids if rounds_left > 0 else ())
        if not targets and not spans:
            rows = [ForgetStatementCandidateV1(
                memory_id=row.memory_id, revision_id=row.revision_id, statement=row.statement,
                role=pick.roles[index], target=False, excluded=excluded.get(index),
                bundled=False) for index, row in enumerate(candidates)] if pick is not None \
                else []
            self._record_handled(scope, handled, statement="nothing_matched",
                                 statement_seq=read_seq)
            return MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=rows, decision=None if pick is None else _decision(pick, statement),
                spans=[ForgetStatementSpanV1(
                    evidence_id=entry.span.evidence_id, byte_start=entry.span.byte_start,
                    byte_end=entry.span.byte_end, text=entry.text, role=entry.role,
                    target=entry.target, excluded=entry.excluded) for entry in judged],
                calls=ForgetStatementCallsV1(judge=calls, embedding=embedded),
                earlier=earlier)
        rows = [ForgetStatementCandidateV1(
            memory_id=row.memory_id, revision_id=row.revision_id, statement=row.statement,
            role=pick.roles[index], target=row.memory_id in targets,
            excluded=excluded.get(index), bundled=index in bundled,
        ) for index, row in enumerate(candidates)] if pick is not None else []
        sentences = [ForgetStatementSpanV1(
            evidence_id=entry.span.evidence_id, byte_start=entry.span.byte_start,
            byte_end=entry.span.byte_end, text=entry.text, role=entry.role,
            target=entry.target, excluded=entry.excluded) for entry in judged]
        decision = None if pick is None else _decision(pick, statement)
        span_intent: str | None = None
        if targets:
            expires_at = self._clock() + INTENT_TTL_MS
        else:
            assert seed is not None
            prepared = self._owner.prepare_spans(
                scope, grant, session_id=request.client_session_id, spans=spans, seed=seed,
                rewordings=list(wordings.values()))
            span_intent, expires_at = prepared.intent_key, prepared.expires_at
        # A target no candidate shows (a later pick, a record of the request) is named among
        # them too, as one the judge picked: the prepare names all the confirmation takes.
        shown_ids = {*(row.memory_id for row in rows), *promoted}
        rows += [ForgetStatementCandidateV1(
            memory_id=target.memory_id, revision_id=target.expected_revision_id,
            statement=targets[target.memory_id].statement, role="same_fact", target=True)
            for target in planned if target.memory_id not in shown_ids]
        binding = self._binding(scope, grant, request.client_session_id, request.request_id,
                                planned, read, erase_epoch, expires_at, spans=spans,
                                span_intent=span_intent, bundled=bundles,
                                statement=statement if bundles else None)
        if wordings:
            # The confirmation rewords by these vectors.
            cache = self._wording_cache
            cache[scope.scope_id, str(binding)] = tuple(wordings.values())
            while len(cache) > PHRASE_CACHE:
                cache.pop(next(iter(cache)))
        confirmation = MemoryForgetStatementRequestV1(
            schema_version=1, user_id=request.user_id,
            client_session_id=request.client_session_id, request_id=request.request_id,
            targets=list(planned), candidates=list(read), erase_epoch=erase_epoch,
            expires_at=expires_at, plan_binding=binding, spans=list(spans),
            span_intent=span_intent, bundled=bundles,
            statement=statement if bundles else None,
        )
        # What the picks read and left stays found after the confirmation; the
        # confirmation takes nothing the plan does not name, and only a target read
        # past may be past then.
        # A memory showing a forgotten name about another entity, or as an ordinary word, is
        # kept from the shadow's names as the picks' own are.
        namers = [*(memory_id for memory_id in planned_ids if memory_id not in bundles),
                  *wordings] if own_names else []
        bystanders = {row.memory_id for rows_ in self._name_readers(
            scope, given_names | self._names(scope, namers, ties=asks, aliases=nick,
                                             every=asks and not nick),
            ties=self._tie_words(scope, namers), skip=planned_ids, within=within)
            for row in rows_} - {
            row.memory_id for row in affected}
        read_ids = (({row.memory_id for row in (*candidates, *extra)} if pick is not None
                     else set[str]()) | first[4] | later[4] | bystanders) - set(targets)
        # What the names the confirmation stamps will hide beside what its kept record
        # exempts, it reports (`_hidden`): the prepare names it too.
        # What the forgets tombstone: the targets' plans (no replacer's), and each memory the
        # cascade forgets on its own.
        order = [target.memory_id for target in planned]
        chained = set(self._owner.chains(
            scope, order, restating=spans, bundled=set(bundles),
            words=[statement], allowed=allowed)) if self._owner.forgets_completely() \
            else set[str]()
        stones = [*self._owner.tombstoned(
            scope, order, restating=spans, bundled=set(bundles),
            words=[statement], allowed=allowed),
            *((snapshot.statement, snapshot.keywords, snapshot.embedding,
               snapshot.embedding_space) for snapshot in self._heads(scope, [
                row.memory_id for row in affected if row.effect == "forgotten"
                and row.memory_id not in chained | planned_ids]).values()),
            # A forget of sentences alone tombstones its seed, whose names it stamps too.
            *(((seed.statement, (), seed.embedding, seed.embedding_space),)
              if not planned and seed is not None else ())]
        hidden = self._foreseen_hidden(
            scope, [*planned_ids, *(row.memory_id for row in affected
                                    if row.effect == "forgotten")],
            read_ids, judged, plan_withheld, stones, lost={row.memory_id for row in affected},
            targets=sorted(planned_ids), sentences=spans) - {
            *planned_ids, *(row.memory_id for row in affected)}
        hidden_heads = self._heads(scope, sorted(hidden))
        affected += [ForgetStatementAffectedV1(
            memory_id=memory_id, effect="unreadable",
            statement=hidden_heads[memory_id].statement if memory_id in hidden_heads else None)
            for memory_id in sorted(hidden)]
        # What the plan's forget shadow would hide from view besides is listed too.
        heads_planned = self._heads(scope, [*planned_ids, *(
            row.memory_id for row in affected if row.effect == "forgotten")])
        reworded_heads = self._heads(scope, list(wordings))
        listed_now = {*planned_ids, *(row.memory_id for row in affected), *wordings,
                      *(row.memory_id for row in candidates)}
        left_forms = [form for memory_id, wording in wordings.items()
                      if (old := reworded_heads.get(memory_id)) is not None
                      for form in left_out(old.statement, wording.statement)]
        shadowed = self._hidden_by(
            scope, [(head.statement, head.keywords) for head in heads_planned.values()],
            asked=asked_names, left=left_forms,
            seed=statement if bundles or not targets else None, skip=listed_now,
            gone={*planned_ids, *(row.memory_id for row in affected
                                  if row.effect != "reworded")})
        affected += [ForgetStatementAffectedV1(memory_id=row.memory_id, effect="unreadable",
                                               statement=row.statement) for row in shadowed]
        # A past memory the list shows for the later memories that replaced it leaves the list
        # when the plan takes every one of them: it is listed too (`_witnesses`, read from
        # what the going memories replaced).
        going = {*planned_ids, *(row.memory_id for row in affected if row.effect != "reworded")}
        unwitnessed = sorted(
            memory_id for memory_id, successors in self._witnesses(scope, later=going).items()
            if successors <= going
            and memory_id not in going | {row.memory_id for row in affected})
        unwitnessed_heads = self._heads(scope, unwitnessed)
        affected += [ForgetStatementAffectedV1(
            memory_id=memory_id, effect="unreadable",
            statement=unwitnessed_heads[memory_id].statement
            if memory_id in unwitnessed_heads else None) for memory_id in unwitnessed]
        named, told = self._asked_digests(
            scope, statement, targets, set(bundles), spans, affected,
            taken={*planned_ids, *(row.memory_id for row in affected), *wordings})
        self._remember_kept(
            scope, binding, expires_at, read_ids, judged,
            listed={*planned_ids, *(row.memory_id for row in affected)},
            past=self._past(scope, planned_ids), allowed=allowed, nickname=nick,
            residue={row.memory_id for row in affected if row.effect == "forgotten"},
            modifier=self._modifier([statement]),
            name_or_all=asks or asks_everything(statement), held_due=due,
            rewordings=[ForgetRewordPlanV1(
                memory_id=wording.memory_id, base_digest=wording.base_digest,
                statement=wording.statement, tie=wording.tie,
                support=[list(group) for group in wording.support],
                keywords=list(wording.keywords)) for wording in wordings.values()],
            asked=asked_names, name_asked=asks, named=named, told=told,
            # The user's words, sealed for the plan, with their vector (`_plan_words`).
            words=ForgetPlanWordsV1(
                statement=self._writer.withheld_seal().seal_words(
                    scope.scope_id, str(binding), statement),
                embedding=None if phrase is None else list(phrase.raw),
                embedding_space=None if phrase is None else phrase.space))
        self._record_handled(scope, handled, statement="prepared", statement_seq=read_seq,
                             asked=(request.client_session_id, request.request_id, binding))
        return MemoryForgetStatementPreparedV1(
            status="confirmation_required", confirmation=confirmation, expires_at=expires_at,
            candidates=rows, decision=decision, spans=sentences,
            calls=ForgetStatementCallsV1(judge=calls, embedding=embedded),
            earlier=earlier, affected=affected)

    def _promoted(self, scope: ScopeV1, targets: dict[str, _Candidate],
                  spans: Sequence[QuoteSpanV1], seed: ForgetSeedV1 | None = None,
                  about: Sequence[str] = (), bundled: Set[str] = frozenset(),
                  allowed: Set[str] = frozenset()) -> list[str]:
        """Add to ``targets`` the memories a complete plan of them withholding ``spans`` (with no
        target, under ``seed``; the ``bundled`` ones forgotten for the ``about`` words) takes
        as well (``ForgetOwner.promotions``): one it leaves unreadable that a readable later
        memory replaced and still names ("The user plays badminton every Saturday morning at
        a club in Xuhui." behind "... instead of playing badminton"), once the forget judge
        confirmed it (``allowed``, ``_confirmed``); their ids."""
        try:
            found = self._owner.promotions(scope, list(targets), restating=spans, seed=seed,
                                           about=about, bundled=bundled, allowed=allowed)
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "budget_exceeded"):
                raise
            return []
        rows = [row for row in self._rows(scope, [memory_id for memory_id in found
                                                  if memory_id in allowed])
                if row.memory_id not in targets]
        targets.update((row.memory_id, row) for row in rows)
        return [row.memory_id for row in rows]

    def _nominations(
        self, scope: ScopeV1, trial: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1],
        seed: ForgetSeedV1 | None = None, *, bundled: Set[str] = frozenset(),
        words: Sequence[str] = (),
    ) -> list[str]:
        """What a complete plan of the ``trial`` targets withholding ``spans`` may take beyond
        its base links, were every word rule's nomination confirmed: the memories it would
        promote (``ForgetOwner.promotions``) and the replacers and unlinked memories naming a
        forgotten value its forgets would take (``ForgetOwner.nominations``), for the forget
        judge to confirm (``_confirmed``)."""
        try:
            promoted = self._owner.promotions(scope, list(trial), restating=spans, seed=seed,
                                              about=words, bundled=bundled)
            found = self._owner.nominations(scope, [*trial, *promoted], restating=spans,
                                            bundled=bundled, words=words)
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "budget_exceeded"):
                raise
            return []
        return [*promoted, *found]

    def _confirmed(self, scope: ScopeV1, statements: Sequence[str], nominees: Sequence[str],
                   sender: Send) -> tuple[set[str], int] | None:
        """The ``nominees`` the forget judge confirms state or presuppose one of ``statements``
        (``forget_pick.tells``), with the calls it made; no call without a nominee. None when
        it cannot answer or leaves one contested: the forget then refuses, since a nominee
        names the forgotten value. A word rule only nominates a memory no link ties to what
        the forget takes; only the judge takes it ("The user works in Pudong now, not
        Xuhui." shares the place of a forgotten badminton club and tells nothing of the
        badminton)."""
        rows = self._rows(scope, list(dict.fromkeys(nominees)))
        found: set[str] = set()
        calls = 0
        for statement in statements if rows else ():
            told = tells(statement, [row.statement for row in rows], sender, rounds=_rounds)
            if told is None or None in told[0]:
                return None
            answers, used = told
            calls += used
            found |= {row.memory_id for row, yes in zip(rows, answers, strict=True) if yes}
        return found, calls

    def _sparing(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                 wordings: Mapping[str, ForgetRewordV1], sources: Sequence[str],
                 withheld: Sequence[Mapping[str, Sequence[QuoteSpanV1]]],
                 taken: Set[tuple[str, int, int]]) -> list[QuoteSpanV1]:
        """``spans`` with each sentence the judge took or the contrast rule held (``taken``,
        keyed) that meets what a memory reworded without what names a value as replaced (one
        of ``wordings`` whose statement names a value of ``sources`` so, `replaced_values`)
        keeps of its quotes (their bytes outside its parts ``withheld``, cut to words,
        `_held_parts`) withheld but for that: "instead of Harrowgate Labs" of "I joined
        Pellucid Robotics instead of Harrowgate Labs." for a memory reworded "The user joined
        Pellucid Robotics." whose quote is the whole sentence. Only a quote that loses bytes to
        its parts (it shows what the rewording leaves out) keeps anything; nothing changes when
        none does."""
        keeps = [piece for row in self._rows(scope, list(wordings))
                 if replaced_values(row.statement, [
                     source for source in sources if source != row.statement])
                 for quote, text in zip(row.quotes, self._quote_texts(row.quotes), strict=True)
                 if text and (pieces := _held_parts(quote, text, [
                     part for parts in withheld for part in parts.get(row.memory_id, ())]))
                 != [quote]
                 for piece in pieces]
        if not keeps:
            return list(spans)
        found: list[QuoteSpanV1] = []
        for span, text in zip(spans, self._quote_texts(spans), strict=True):
            found += (_held_parts(span, text, keeps) if text and _key(span) in taken
                      and _overlaps(span, keeps) else [span])
        return list({_key(span): span for span in found}.values())

    def _whole_quotes(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                      memory_ids: Set[str]) -> list[QuoteSpanV1]:
        """``spans`` with every quote of the ``memory_ids``' heads, up to
        ``MAX_RESTATING_SPANS``."""
        return list({_key(span): span for span in (*spans, *(
            span for row in self._rows(scope, sorted(memory_ids)) for span in row.quotes))
        }.values())[:MAX_RESTATING_SPANS]

    def _forgotten_facts(
        self, targets: Iterable[_Candidate], judged: Sequence[_Judged],
    ) -> list[tuple[str, list[str]]]:
        """The facts a complete plan forgets of its own, each a statement with the texts
        that show it: a target's statement with its quotes, and a sentence the judge took as
        stating the request's fact or part of it (no request taken without a vote)."""
        return [*((row.statement, [row.statement, *(
            text for text in self._quote_texts(row.quotes) if text)]) for row in targets),
                *((entry.text, [entry.text]) for entry in judged
                  if entry.target and entry.role is not None)]

    def _plan_residuals(
        self, scope: ScopeV1, targets: dict[str, _Candidate], spans: Sequence[QuoteSpanV1],
        judged: Sequence[_Judged], sender: Send, *, kept: Set[str], bundles: Set[str],
    ) -> tuple[set[str], list[QuoteSpanV1], int, list[str], set[tuple[str, int, int]]]:
        """A complete prepare's `_residuals` of its targets but the ``bundles``, of the
        sentences the judge took as stating the request and of the other ``spans`` the plan
        withholds ("We used to live on Hollis Street." named as left, `_naming_sentences`):
        each memory that still tells one is added to ``targets``, and each such sentence no
        memory quotes to the plan's ``spans``. A kept home (``kept``, `_kept_homes`) stays
        unless it names a forgotten value as what is not the case. Returns the memories added,
        the spans, the judge's calls, the texts of the facts it read (what a memory added
        is reworded against: "My locker code is 4471." for "The user's locker code is 8836
        now, not 4471.") and the keys of the sentence parts it holds (`_sparing` keeps of
        them what a memory reworded without its contrast tail keeps of its quote).

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer.
        """
        read = {_key(entry.span) for entry in judged if entry.target or entry.role is None}
        withheld = [span for span in spans if _key(span) not in read]
        mine = [row for row in targets.values() if row.memory_id not in bundles]
        ruled = {row.statement for row in mine}
        own = [*self._forgotten_facts(mine, judged),
               *((text, [text]) for text in self._quote_texts(withheld) if text)]
        # A sentence taken only by the clauses naming the value as replaced (`_naming_clauses`,
        # `_naming_sentences`) is read again for the rest: "，不是6624了" of
        # "车位换了，现在是7015号，不是6624了。".
        planned = {_key(span) for span in spans}
        judged = [*judged, *self._sentences_of(scope, [
            span for span in withheld if not any(
                entry.span.evidence_id == span.evidence_id
                and entry.span.byte_start <= span.byte_start
                and span.byte_end <= entry.span.byte_end for entry in judged)])]
        partial = {_key(entry.span) for entry in judged
                   if entry.target and entry.role is not None and _key(entry.span) not in planned}
        found = self._residuals(
            scope, own, judged=judged, sender=sender, taken=set(targets), skip={*targets, *(
                row.memory_id for row in self._rows(scope, sorted(kept))
                if not contrasted_values(row.statement, [fact for fact, _ in own])
                and not any(_names_forgotten(row.statement, fact) for fact in ruled))},
            ruled=ruled, partial=partial)
        if found is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what still tells the fact")
        rows, held, calls, sentences = found
        for row in rows:
            targets.setdefault(row.memory_id, row)
        # What a memory taken here is reworded against: the facts it was read against, but a
        # sentence one of them quotes, which tells its own new value too ("I joined Pellucid
        # Robotics instead of Harrowgate Labs." the judge took for "forget Harrowgate").
        quoted = [span for row in rows for span in row.quotes]
        told = [*((row.statement, *self._quote_texts(row.quotes)) for row in mine),
                *((entry.text,) for entry in judged if entry.target and entry.role is not None
                  and not _overlaps(entry.span, quoted)),
                *((text,) for span, text in zip(withheld, self._quote_texts(withheld),
                                                strict=True)
                  if text and not _overlaps(span, quoted))]
        return ({row.memory_id for row in rows},
                list({_key(span): span for span in (*spans, *held)}.values())[
                    :MAX_RESTATING_SPANS], calls,
                list(dict.fromkeys(text for texts in told for text in texts if text)), sentences)

    def _sentences_of(self, scope: ScopeV1, parts: Sequence[QuoteSpanV1]) -> list[_Judged]:
        """The readable sentences of the scope that hold one of ``parts`` and more, each as a
        sentence taken in part: the rest of it is read again (`_plan_residuals`)."""
        writer = self._writer
        with writer.write_scope():
            rows = [row for evidence_id in sorted({part.evidence_id for part in parts})
                    if (row := _evidence(writer, evidence_id)) is not None
                    and (row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)
                    and row["state"] == "active"]
        found: dict[tuple[str, int, int], _Judged] = {}
        for row in rows:
            for span, text in self._readable(row):
                if any(part.evidence_id == span.evidence_id and span.byte_start <= part.byte_start
                       and part.byte_end <= span.byte_end and _key(part) != _key(span)
                       for part in parts):
                    found.setdefault(_key(span), _Judged(span=span, text=text, role="part",
                                                         target=True))
        return list(found.values())

    def _residuals(
        self, scope: ScopeV1, forgotten: Sequence[tuple[str, Sequence[str]]], *,
        skip: Set[str], taken: Set[str], judged: Sequence[_Judged], sender: Send,
        ruled: Collection[str] = (), partial: Set[tuple[str, int, int]] = frozenset(),
    ) -> tuple[list[_Candidate], list[QuoteSpanV1], int, set[tuple[str, int, int]]] | None:
        """What a complete plan leaves that still tells a fact it forgets, and the calls.

        ``forgotten`` are the facts the plan forgets of its own (`_forgotten_facts`; a bundle
        forgets the user's words instead), each a statement with the texts showing it. A
        current memory outside ``skip`` whose statement names a name, value or number of one
        of them as what is not the case (`_shared_values`), and a
        sentence the plan judged and left (``judged``) that does and that no current memory
        quotes whole, are read by the forget judge against that fact's statement (``tells``): one
        that states or presupposes it still tells the forgotten value, though no pick read it
        as stating the user's words ("The user lives at 27 Pine Lane now, not 14 Oak Street."
        beside a forgotten "The user used to live at 14 Oak Street."). The
        ``MAX_FORGET_CANDIDATES`` memories and sentences showing the most are read; a contested
        answer tells it (fail closed). A sentence that tells one is withheld but for what a
        memory the plan leaves (outside ``taken`` and the memories found) quotes of it, when
        the judge found the memory tells it not, or when the quote shows no name, value or
        number of the fact (`_values_of`) and names none as not, or no longer, the case
        (`_held_parts`: "Peak Fitness" stays of "I train at Peak Fitness these days, not
        Ironworks." for the memory naming the new gym). A memory whose statement names none but
        whose quote does is read by that quote, and only the quote's contrast goes when it tells
        the fact (`_contrast_spans`): the memory stays, saying the new value. A sentence of
        ``partial`` (taken only in part) is read as one the plan left, against every fact but
        its own parts, and loses only its contrasts when it tells one.

        Returns:
            The memories that tell a forgotten fact, the parts of the sentences that tell one
            to withhold, the judge's calls and the keys of the parts withheld of the sentences
            it found tell one (no quote's contrast); None when the judge cannot answer.
        """
        current = self._memories(scope)
        quoted = [span for row in current for span in row.quotes]
        # A memory is read by what it says; its quote only loses its own contrast below.
        rows = [row for row in current if row.memory_id not in skip]
        texts = {row.memory_id: [row.statement] for row in rows}
        shown = {row.memory_id: [(quote, text) for quote, text in zip(
            row.quotes, self._quote_texts(row.quotes), strict=True) if text] for row in rows}
        found: dict[str, _Candidate] = {}
        cleared: dict[str, set[int]] = {}
        held: dict[tuple[str, int, int], tuple[_Judged, int]] = {}
        cut: dict[tuple[str, int, int], QuoteSpanV1] = {}
        calls = 0
        for fact, (statement, sources) in enumerate(forgotten):
            # By rule, whatever the judge would say: a memory whose statement names a name,
            # value or number of the fact as not, or no longer, the case tells it ("A person
            # is named Odalys, not Odette." beside a forgotten "Odette is the user's
            # partner."); such a part of a quote goes alone, and a sentence no current memory
            # quotes whole that has one is withheld as one the judge took.
            if statement in ruled:
                for row in rows:
                    if row.memory_id not in found and _names_forgotten(row.statement, statement):
                        found[row.memory_id] = row
                for quote, text in [
                        *(pair for row in rows if row.memory_id not in found
                          for pair in shown[row.memory_id]),
                        *((entry.span, entry.text) for entry in judged
                          if (not entry.target or _key(entry.span) in partial)
                          and entry.excluded is None)]:
                    cut.update((_key(span), span) for span in _contrast_spans(
                        quote, text, sources, fact=statement))
            memories = sorted(
                ((score, index, row) for index, row in enumerate(rows)
                 if row.memory_id not in found
                 and (score := _shared_values(texts[row.memory_id], sources))),
                key=lambda entry: (-entry[0], entry[1]))[:MAX_FORGET_CANDIDATES]
            # A memory saying only the new value may quote the contrast ("The user lives at 27
            # Pine Lane now." quoting "I live at 27 Pine Lane now, not 14 Oak Street"): its
            # quote is read, and only the contrast goes from it.
            parts = [(row, quote, text) for row in rows
                     if row.memory_id not in found and not _shared_values([row.statement], sources)
                     for quote, text in shown[row.memory_id]
                     if _key(quote) not in cut and _contrast_spans(quote, text, sources,
                                                                   ended=False)
                     ][:MAX_FORGET_CANDIDATES]
            sentences = sorted(
                ((score, index, entry) for index, entry in enumerate(judged)
                 if (not entry.target or _key(entry.span) in partial)
                 and statement not in entry.text and entry.excluded is None
                 and _key(entry.span) not in held
                 and not any(quote.evidence_id == entry.span.evidence_id
                             and quote.byte_start <= entry.span.byte_start
                             and entry.span.byte_end <= quote.byte_end for quote in quoted)
                 and (score := _shared_values([entry.text], sources))),
                key=lambda entry: (-entry[0], entry[1]))[:MAX_FORGET_CANDIDATES]
            if not memories and not parts and not sentences:
                continue
            told = tells(statement, [*(row.statement for _, _, row in memories),
                                     *(text for _, _, text in parts),
                                     *(entry.text for _, _, entry in sentences)],
                         sender, rounds=_rounds)
            if told is None:
                return None
            answers, used = told
            calls += used
            for (_, _, row), answer in zip(memories, answers[:len(memories)], strict=True):
                if answer is not False:
                    found[row.memory_id] = row
                else:
                    cleared.setdefault(row.memory_id, set()).add(fact)
            quoted_answers = answers[len(memories):len(memories) + len(parts)]
            for (row, quote, text), answer in zip(parts, quoted_answers, strict=True):
                if answer is not False:
                    cut.update((_key(span), span) for span in _contrast_spans(
                        quote, text, sources, ended=False))
                else:
                    cleared.setdefault(row.memory_id, set()).add(fact)
            for (_, _, entry), answer in zip(sentences, answers[len(memories) + len(parts):],
                                             strict=True):
                if answer is not False and _key(entry.span) in partial:
                    # Its clause naming the value as replaced goes already: only the rest's
                    # contrasts naming it go besides ("不是6624了"), what memories quote stays.
                    cut.update((_key(span), span) for span in _contrast_spans(
                        entry.span, entry.text, sources))
                elif answer is not False:
                    held[_key(entry.span)] = (entry, fact)
        left = [(row.memory_id, quote, text) for row in current
                if row.memory_id not in taken and row.memory_id not in found
                for quote, text in zip(row.quotes, self._quote_texts(row.quotes), strict=True)]
        # A memory left quoting a sentence that tells the fact keeps its quote unless it shows
        # a name or number of the fact, or a value the sentence names as not, or no longer, the
        # case: a Han word it only shares with the fact names nothing ("借书证" of "借书证换了新号
        # 18256" beside "旧的 818256 不用了").
        named = {key: _values_of([*_contrast_parts(entry.text), *(
            entry.text[low:high] for low, high, _ in _ended_ranges(entry.text))],
            forgotten[fact][1], words=False) for key, (entry, fact) in held.items()}

        def keeps(memory_id: str, text: str, key: tuple[str, int, int], fact: int) -> bool:
            shown = _values_of([text], forgotten[fact][1], words=False, kinds=False)
            return fact in cleared.get(memory_id, ()) or not (
                {value for value in shown if not _han(value) or value in named[key]}
                or _shared_values([text], forgotten[fact][1]))

        sentence_parts = [part for key, (entry, fact) in held.items() for part in _held_parts(
            entry.span, entry.text, [quote for memory_id, quote, text in left
                                     if text and keeps(memory_id, text, key, fact)])]
        return list(found.values()), [*cut.values(), *sentence_parts], calls, {
            _key(part) for part in sentence_parts}

    def _ruled(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
               spans: Sequence[QuoteSpanV1], bundled: Set[str],
               words: Sequence[str]) -> set[str]:
        """What a complete plan of ``targets`` takes by its links alone: their base links
        and the linked replacers naming a forgotten value (``ForgetOwner.chains`` with
        nothing confirmed), never asked of the judge."""
        if not targets:
            return set()
        try:
            return set(self._owner.chains(scope, list(targets), restating=spans,
                                          bundled=bundled, words=words, allowed=frozenset()))
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "budget_exceeded"):
                raise
            return set()

    def _affected(
        self, scope: ScopeV1, targets: Sequence[str], spans: Sequence[QuoteSpanV1],
        seed: ForgetSeedV1 | None, promoted: Sequence[str] = (), *,
        bundled: Set[str] = frozenset(), words: Sequence[str] = (),
        allowed: Set[str] = frozenset(), names: Set[tuple[str, str]] = frozenset(),
        uncertain: bool = False, tie_names: bool = False, aliases: bool = False,
        within: Within | None = None, rewordings: Sequence[ForgetRewordV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), own_names: bool = True,
    ) -> tuple[list[ForgetStatementAffectedV1], list[str], list[ForgetRewordV1],
               tuple[QuoteSpanV1, ...]]:
        """The memories outside the judge's picks a plan's confirmation may change, each
        with its statement, which the plan's reader already may read: what
        ``ForgetOwner.preview`` of the targets, the first withholding ``spans``, finds may be
        left unreadable, and, when the workspace forgets completely, first the ``promoted``
        targets and what the targets' forgets take with them (``ForgetOwner.chains``), the
        ``bundled`` ones' for the user's ``words``, beyond the base links only what the judge
        confirmed (``allowed``). ``names`` are the names a name request's rule gives besides
        the targets' naming annotations (`_referent_namers`); when its referent was
        ``uncertain``, no name is taken by rule at all. With ``tie_names`` (a request asking a
        name), a target tying a name to someone of the user's by any description gives its
        name too ("Priya is the user's manager.", `_names`). Also the memories the targets'
        forgets take with them by their links (``ForgetOwner.chains``), and the planned
        ``rewordings`` the confirmation's forgets write (``ForgetOwner.admit_rewordings``,
        read with every forget the cascade adds), each listed ``reworded`` with its new
        statement; the others are read as kept and are planned again without them. Without
        ``own_names`` (a request for a colour or a breed), the names the
        targets and rewordings give are none the plan takes."""
        modifier = self._modifier(words)
        planned = {wording.memory_id for wording in rewordings}
        try:
            found, withheld = self._owner.preview_plan(
                scope, targets, restating=spans, seed=seed, bundled=bundled, words=words,
                cascade=True, allowed=allowed, requests=words, modifier=modifier,
                rewordings=rewordings)
            found = [(memory_id, covered) for memory_id, covered in found
                     if memory_id not in planned]
            taken = ([memory_id for memory_id in self._owner.chains(
                scope, targets, restating=spans, bundled=bundled, words=words,
                allowed=allowed)
                      if memory_id not in promoted and memory_id not in planned]
                     if self._owner.forgets_completely() else [])
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
            # The confirmation still reports what it did.
            return [], [], [], ()
        listed = [*promoted, *taken]
        heads = {row.memory_id: row.statement for row in self._rows(scope, listed)}
        current = self._memories(scope)
        statements = {row.memory_id: row.statement for row in current}
        # A past memory the plan may leave unreadable is named by its head's statement too.
        statements.update((row.memory_id, row.statement) for row in self._rows(
            scope, [memory_id for memory_id, _ in found if memory_id not in statements]))
        named = {*targets, *listed, *(memory_id for memory_id, _ in found), *planned}
        # What the cascade may take besides (`_leftovers`): a survivor privacy compensation requotes
        # that still restates a tombstoned statement (no replacer's or bundle's: those keep none
        # of their own), then the bare names only it and the rest quoted.
        shown = self._memories(scope, past=True)
        restating = self._restating_survivors(
            scope, shown, named, [*withheld, *(span for row in self._rows(
                scope, list(promoted)) for span in row.quotes)],
            [*(memory_id for memory_id in (*targets, *promoted) if memory_id not in bundled)],
            words)
        named |= {row.memory_id for row in restating}
        # A memory that still shows a name the forget takes goes too (`_leftovers`' fourth
        # kind), whatever the judge decided of it.
        # A quote meeting what the plan withholds shows no forgotten name afterwards (no keeper
        # keeps one): only the others are read for it.
        # A memory the plan rewords still gives the names it gave, as it did as a target.
        namers = [*(memory_id for memory_id in (*targets, *promoted) if memory_id not in bundled),
                  *planned] if own_names else []
        # A memory the plan leaves unreadable that ties a name by the asked description gives it
        # too, as a target would (`_asked_names`).
        lost = [memory_id for memory_id, _ in found]
        holders = [row for row in self._name_holders(
            scope, self._forgotten_names(scope, names, self._names(
                scope, namers, ties=tie_names, aliases=aliases,
                every=tie_names and not aliases) | (
                    self._asked_names(scope, lost, words) if tie_names and not aliases
                    else frozenset[tuple[str, str]]()), uncertain=uncertain, within=within),
            cover=[*spans, *(span for row in self._rows(scope, list(targets))
                             for span in row.quotes)],
            ties=self._tie_words(scope, [*namers, *lost]), skip={*targets, *promoted},
            within=within)
                   if row.memory_id not in named]
        # A memory that goes only for showing a forgotten name says what it says of others:
        # its quotes are no residue of the forgotten fact, nor does it keep a name told.
        named |= {row.memory_id for row in holders}
        gone = [*targets, *listed, *(memory_id for memory_id, covered in found if covered),
                *(row.memory_id for row in restating)]
        residue = self._bare_residue(scope, current, named, gone, withheld, words)
        taken_names = {memory_id for memory_id, snapshot in self._heads(scope, [
            *(memory_id for memory_id, covered in found if covered),
            *(row.memory_id for row in residue)]).items() if naming_only(snapshot)} \
            if tie_names or any(asks_everything(word) for word in words) else set[str]()
        if taken_names:
            # A name asked goes whole, as does everything about someone: the memories still
            # showing a bare name taken as the asked name's residue go with it ("小红 is a
            # teacher." beside "小红 is 小明's wife." for "忘掉小明老婆的名字"), as the cascade
            # takes them (`_cascade`).
            holders += [row for row in self._name_holders(
                scope, self._names(scope, sorted(taken_names)),
                cover=[*spans, *(span for row in self._rows(scope, list(targets))
                                 for span in row.quotes)],
                ties=self._tie_words(scope, [*namers, *lost]), skip={*targets, *promoted},
                within=within) if row.memory_id not in named | taken_names]
            named |= {row.memory_id for row in holders}
        # What the cascade takes besides withholds its own readable quotes, so it may leave
        # still other memories unreadable ("Ruby is the user's daughter." quoting only what a
        # bare "A person is named Ruby." taken as residue quotes): the plan of all of them is
        # read again, as the cascade's rounds take them (``CASCADE_ROUNDS``).
        taken_more = [*(row.memory_id for row in (*restating, *holders, *residue)),
                      *(memory_id for memory_id, covered in found if covered)]
        named |= set(taken_more)
        later: list[tuple[str, bool]] = []
        for _ in range(CASCADE_ROUNDS if taken_more else 0):
            try:
                again = [(memory_id, covered) for memory_id, covered in self._owner.preview_plan(
                    scope, [*targets, *taken_more], restating=spans, seed=seed,
                    bundled=bundled, words=words, cascade=True, allowed=allowed,
                    requests=words, modifier=modifier, rewordings=rewordings)[0]
                         if memory_id not in named]
            except QuoteMemError as error:
                if error.code not in ("reference_missing", "binding_mismatch",
                                      "budget_exceeded"):
                    raise
                break
            if not again:
                break
            later += again
            named |= {memory_id for memory_id, _ in again}
            taken_more += [memory_id for memory_id, covered in again if covered]
        statements.update((row.memory_id, row.statement) for row in self._rows(
            scope, [memory_id for memory_id, _ in later if memory_id not in statements]))
        try:
            admitted = self._owner.admit_rewordings(
                scope, [*targets, *(memory_id for memory_id in taken_more
                                    if memory_id not in targets)],
                restating=spans, seed=seed, bundled=bundled, words=words, allowed=allowed,
                rewordings=rewordings, modifier=modifier, asked=asked) if rewordings else []
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
            admitted = []
        olds = {row.memory_id: row.statement for row in self._rows(scope, list(planned))}
        return [*(ForgetStatementAffectedV1(memory_id=memory_id, effect="forgotten",
                                            statement=heads.get(memory_id))
                  for memory_id in listed),
                *(ForgetStatementAffectedV1(memory_id=memory_id,
                                            effect="forgotten" if covered else "unreadable",
                                            statement=statements.get(memory_id))
                  for memory_id, covered in found if memory_id not in listed),
                *(ForgetStatementAffectedV1(memory_id=row.memory_id, effect="forgotten",
                                            statement=row.statement)
                  for row in (*restating, *holders, *residue)),
                *(ForgetStatementAffectedV1(memory_id=memory_id,
                                            effect="forgotten" if covered else "unreadable",
                                            statement=statements.get(memory_id))
                  for memory_id, covered in later),
                # A memory reworded is listed with what it will say (no forgotten word).
                *(ForgetStatementAffectedV1(memory_id=wording.memory_id, effect="reworded",
                                            statement=wording.statement)
                  for wording in admitted
                  if olds.get(wording.memory_id) not in (None, wording.statement))], \
            taken, admitted, withheld

    def _reword_plans(
        self, scope: ScopeV1, statement: str, memory_ids: Sequence[str],
        names: Set[tuple[str, str]], sources: Sequence[str], context: Sequence[str],
        sender: Send, *, ties: bool, keep: Set[str] = frozenset(),
        exists: Set[str] | None = None, detail: DetailRequest | None = None,
    ) -> tuple[dict[str, tuple[ForgetRewordPlanV1, tuple[str, ...]]], int]:
        """How each of ``memory_ids`` reads once what the forget takes is gone
        (``core/forget_reword.py``), with the names and values it leaves out, and the judge's calls.

        A memory is reworded when its statement shows a forgotten name of the entity it is
        about or gives that name for (``names``), or a value it shares with the ``sources``
        (the request and what the forget takes, ``forgotten_values``), and only then; one
        showing a forgotten name of another bearer (a colleague named like the brother) is
        not. Only a request to forget a name (``ties``) lets the tie the ``context`` memories
        state of the bearer stand for the name ("the user's wife"): forgetting that Sofia is
        the user's wife must not bring "wife" back. Any other name is a value its phrase takes
        out. A memory of ``keep`` that shows neither stays as it is. With ``exists`` (the
        statements of the scope's current memories, casefolded), a target that only ties the
        forgotten name to the user ("The user's cat is named Bob.") keeps what it says besides
        ("The user has a cat.", `existence_of`) when no other memory tells of the one it
        names. A request for the place the user works, or which place of a kind (``detail``),
        asks the place a target shows as a name request does (`asked_values`), and the place
        the user works at (`workplace_values`). Each new statement must
        be one the forget judge finds does not state or presuppose ``statement``, the user's
        request (``tells``); without an answer none is (fail closed: each is taken as
        before). A memory that loses only its contrast tails, or a clause saying a value no
        longer holds, is not asked (`_tails_only`).
        Whether the plan's forgets let it be written is the store's to tell
        (``ForgetOwner.admit_rewordings``)."""
        heads = self._heads(scope, [*memory_ids, *context])
        current = {row.statement.casefold() for row in self._memories(scope)}
        # A contrast tail is read against every forgotten text whole: it names what is not the
        # case, so leaving it out keeps what the memory says of its own ("2958" of "My gym
        # locker PIN is 2958." for "The user's gym locker PIN is 6614, not 2958.").
        whole_sources = list(sources)
        # Only the value the request asks is forgotten of a target naming two: the other is
        # the one the user kept ("杭州" of "moved from 杭州 to 上海" for "忘掉我在上海住过").
        sources = asked_sources(statement, [source for source in sources
                                            if source != statement])
        # The targets (planned with ``exists``) are the memories the request names.
        exists_ids = set(memory_ids) if exists is not None else set[str]()
        places = detail is not None and detail.aspect in ("place", "workplace")
        workplace = detail is not None and detail.aspect == "workplace"
        tied = self._entity_ties([heads[memory_id] for memory_id in (*context, *memory_ids)
                                  if memory_id in heads]) if ties else {}
        forgotten = {(entity, name_norm(name)) for entity, name in names}
        # A request for an old value names its kind ("PIN" of "my old locker PIN"): a name of
        # the kind is no forgotten value of a memory stating the value that holds now.
        kind = old_value(statement)
        plans: dict[str, tuple[ForgetRewordPlanV1, tuple[str, ...]]] = {}
        # The memories that lose only contrast tails (`_tails_only`).
        tails_only: set[str] = set()
        for memory_id in dict.fromkeys(memory_ids):
            snapshot = heads.get(memory_id)
            if (snapshot is None or snapshot.erased or snapshot.sensitivity_classes
                    or len(plans) >= MAX_REWORDINGS):
                continue
            text = snapshot.statement
            # The forgotten names it shows of an entity it is about, or gives the name for.
            about = {*snapshot.anchors, *(entry.entity_id for entry in snapshot.naming
                                          if (entry.entity_id, name_norm(entry.name))
                                          in forgotten)}
            # A name right after the bearer's tie is the bearer's too, anchor or none ("the
            # user's cat bob").
            own = {name: entity for entity, name in names if shows(text, name) and (
                entity in about or (entity in tied and re.search(
                    rf"\bthe user['’]s {re.escape(tied[entity])} {re.escape(name)}\b", text,
                    re.IGNORECASE)))}
            if any(shows(text, name) and name not in own for _, name in names):
                continue
            given = {name: tied[entity] for name, entity in own.items() if entity in tied}
            contrasted = contrasted_values(text, [source for source in whole_sources
                                                  if source != text])
            # A request for the name of a place or organisation asks the one of that kind
            # a target shows, annotated or not ("忘掉我女儿学校的名字"): its kind stays.
            kinded = asked_values(text, statement) if ties and memory_id in exists_ids else []
            placed = asked_values(text, statement) if places and not ties and (
                memory_id in exists_ids) else []
            values = list(dict.fromkeys([
                *(name for name, entity in own.items() if entity not in tied),
                *(value for value in forgotten_values(
                    text, [source for source in sources if source != text])
                  if name_norm(value) not in {name_norm(name) for _, name in names}
                  and not (kind is not None and token_contained(value, kind))),
                # A ", not" tail naming what is forgotten goes whole, its number with it ("14
                # Oak Street" of "... now, not 14 Oak Street."): the statement keeps its own.
                *contrasted,
                *kinded,
                # A request for which place it is asks the one of that kind a statement shows
                # ("忘掉我在哪个体育馆打球").
                *placed,
                # A request for the place the user works asks where a target says they work
                # ("Pinecrest Bakery" of "The user is a pastry chef at Pinecrest Bakery.").
                *(workplace_values(text) if workplace and memory_id in exists_ids
                  else ())]))
            if not values and not given and not all(source.isascii() for source in sources):
                # A Han request names the value an English statement tells in Latin ("Shanghai"
                # of "The user moved from Shanghai to Hangzhou last month." for "我在上海住过"):
                # it is read off the memory's Han quote (`aligned_values`).
                values = [value for value in aligned_values(
                    text, self._quote_texts(list(snapshot.quote_spans)),
                    [source for source in sources if source != text])
                          if name_norm(value) not in {name_norm(name) for _, name in names}]
            if not given and not values:
                # Kept as it is only when it shares no word with what is forgotten: a later
                # memory taken for its link alone ("The user joined Fabrikam last week.").
                if memory_id in keep and not any(
                        support_words(text) & support_words(source) - _SHARED_LIGHT
                        for source in sources if source != text):
                    plans[memory_id] = (ForgetRewordPlanV1(
                        memory_id=memory_id, base_digest=snapshot.statement_digest,
                        statement=text), ())
                continue
            found = reworded_statement(text, names=given, values=values, kinded=kinded,
                                       apposed=given_request(statement) is not None)
            if found is not None and any(
                    (kind := kind_of(value)) is not None
                    and (noun := kind.split(" ", 1)[1]) not in asked_kinds(statement)
                    and shows(found[0], noun) for value in placed):
                # Which place it is goes whole, a kind the request does not name too: "attends
                # a primary school" would still tell which school of "实验小学" for "忘掉我女儿在
                # 哪个学校上学"; "works at a company" tells no more than "哪家公司".
                found = None
            existence = existence_of(text) if given else None
            tie = next(iter(given.values()), "")
            # The one the tie names is kept only when no other memory tells of it ("The user
            # has a cat and a dog." beside "The user's dog is named 豆豆.").
            if found is None and existence is not None and exists is not None and not any(
                    shows(other, tie.rpartition("'s ")[2])
                    for other in (*exists, *(plan.statement for plan, _ in plans.values()))
                    if other != text.casefold()):
                # Its tie's words are what it keeps, not what the request forgets.
                found = existence, f"the user's {tie}"
            if found is not None and found[1] is not None and self._tie_refuted(snapshot, given):
                found = None
            # A wording another current memory states already adds nothing: the memory goes
            # as before ("Last month I moved to Hangzhou." beside the move).
            if found is not None and found[0].casefold() != text.casefold() and (
                    found[0].casefold() in current):
                found = None
            if found is not None and not given and _tails_only(values, replaced_values(
                    text, [source for source in whole_sources if source != text],
                    departures=False)):
                tails_only.add(memory_id)
            if found is not None:
                plans[memory_id] = (ForgetRewordPlanV1(
                    memory_id=memory_id, base_digest=snapshot.statement_digest,
                    statement=found[0], tie=found[1]), tuple(dict.fromkeys([
                        *left_out(text, found[0]), *(value for value in (*given, *values)
                                                     if not shows(found[0], value))])))
        # A memory that loses only contrast tails, or a clause saying a value no longer holds,
        # states the value that holds now ("The user's locker code is 8836 now." of "..., not
        # 4471."; "The user's son has transferred to Lanwan Kindergarten." of "... no longer
        # attends Qiming Kindergarten and has transferred to ..."): the judge is not asked
        # whether it still tells the request, which it may read off the change "now" or
        # "transferred" says; the store still checks that it shows nothing forgotten
        # (``ForgetOwner.admit_rewordings``).
        asked = {memory_id: plan for memory_id, plan in plans.items()
                 if plan[0].statement != heads[memory_id].statement
                 and memory_id not in tails_only}
        if not asked:
            return plans, 0
        told = tells(statement, [plan.statement for plan, _ in asked.values()], sender,
                     rounds=_rounds, rewordings=True)
        if told is None:
            return {memory_id: plan for memory_id, plan in plans.items()
                    if memory_id not in asked}, 0
        answers, calls = told
        refused = {memory_id for memory_id, stated in zip(asked, answers, strict=True)
                   if stated is not False}
        return {memory_id: plan for memory_id, plan in plans.items()
                if memory_id not in refused}, calls

    def _tie_refuted(self, snapshot: MemorySnapshotV2, given: Mapping[str, str]) -> bool:
        """Whether the readable rest of a memory's quotes ties a name its rewording replaces
        by a tie (``given``: "Max" by "cat") to someone else (`quote_tie_conflict`): "My
        coworker Max helps me with the reports" is no fact of the user's cat, so no rewording
        says it is; the memory goes as it would without one."""
        if not given:
            return False
        pieces = self._quote_pieces(list(snapshot.quote_spans))
        return any(quote_tie_conflict(pieces, name, description)
                   for name, description in given.items())

    def _detail(self, scope: ScopeV1, statement: str, words: str,
                targets: Mapping[str, _Candidate], given: Set[tuple[str, str]], *,
                uncertain: bool, within: Within | None) -> DetailRequest | None:
        """The detail ``statement`` asks to forget (`detail_request`), the thing a request
        names by its name alone read from the scope's naming memories (`with_thing`). An age
        request asks the age alone: the user's ``words``, which the asked part may cut short
        ("，还有他的名字"), must ask it alone too, or it asks no detail. Nor does one whose
        picks (``targets``) or the memories the rule takes for it (`_detail_rows`) give a
        name that another memory still shows (`_age_read`)."""
        detail = detail_request(statement)
        if detail is not None and detail.aspect == "age":
            if detail_request(words) != detail:
                return None
            read = {**{row.memory_id: row for row in self._detail_rows(scope, detail)},
                    **targets}
            return self._age_read(scope, detail, list(read), read, given,
                                  uncertain=uncertain, within=within)
        if detail is None or detail.thing is not None or detail.name is None:
            return detail
        return with_thing(detail, [row.statement for row in self._memories(scope)])

    def _detail_rows(self, scope: ScopeV1, detail: DetailRequest | None) -> list[_Candidate]:
        """The current memories showing the asked detail's value of the user's thing, which a
        request for it takes whatever the judge picked, to reword or take: a
        colour or breed of the thing (`detail_request_values`, `owned`), the place a statement says
        the user works at (`workplace_values`); none for any other request."""
        if detail is None or detail.aspect == "place":
            return []
        return [row for row in self._memories(scope)
                if (attribute(detail) and detail_request_values(row.statement, detail)
                    and owned(row.statement, detail))
                or (detail.aspect == "workplace" and workplace_values(row.statement))]

    def _age_read(
        self, scope: ScopeV1, detail: DetailRequest | None, namers: Sequence[str],
        targets: Mapping[str, _Candidate], given: Set[tuple[str, str]], *, uncertain: bool,
        within: Within | None,
    ) -> DetailRequest | None:
        """The detail a prepare reads ``detail`` as: a request for an age is read as any other
        forget (no detail) when a name ``namers`` give still shows in a memory outside the
        ``targets``, as a forget of that name would take it (`_name_holders`): "The user's son
        Max loves dinosaurs." beside "The user's 6-year-old son is named Max."."""
        if detail is None or detail.aspect != "age" or not namers:
            return detail
        names = self._forgotten_names(scope, given, self._names(scope, namers),
                                      uncertain=uncertain, within=within)
        cover = [span for row in targets.values() for span in row.quotes]
        if names and self._name_holders(scope, names, cover=cover,
                                        ties=self._tie_words(scope, namers),
                                        skip=set(targets), within=within):
            return None
        return detail

    def _detail_plans(
        self, scope: ScopeV1, statement: str, detail: DetailRequest | None,
        memory_ids: Sequence[str], sender: Send, *, own_names: bool = False,
    ) -> tuple[dict[str, tuple[ForgetRewordPlanV1, tuple[str, ...]]], int]:
        """How each of ``memory_ids`` showing the asked colour or breed of the thing reads
        without it (`detail_reworded`: "The user's cat is named bob." of "The user's orange cat
        is named bob."), with every form of the value its statement and quotes show ("orange",
        "橘"), and the judge's calls. One whose value is what it says of the thing ("The user's
        cat is orange."), whose new wording another current memory states already, whose new
        wording without an age says more than a name or that the user has the one asked about
        (`names_only`), whose quotes keep readable words besides an age, or besides an English
        breed a quote names the thing by alone, that no rewording says (`rest_told`), or whose
        new wording the forget judge finds still tells the detail (``tells``; without an
        answer, none) has no plan, and is taken as before (fail closed). None has one when the
        forget takes the names its memories give (``own_names``): a rewording keeps them."""
        if not attribute(detail) or own_names:
            return {}, 0
        heads = self._heads(scope, list(memory_ids))
        current = {row.statement.casefold() for row in self._memories(scope)}
        rows = {row.memory_id: row for row in self._rows(scope, list(memory_ids))}
        plans: dict[str, tuple[ForgetRewordPlanV1, tuple[str, ...]]] = {}
        rests: dict[str, list[tuple[str, list[tuple[int, int]]]]] = {}
        for memory_id in dict.fromkeys(memory_ids):
            snapshot, row = heads.get(memory_id), rows.get(memory_id)
            if (snapshot is None or row is None or snapshot.erased
                    or snapshot.sensitivity_classes or len(plans) >= MAX_REWORDINGS):
                continue
            values = detail_request_values(snapshot.statement, detail)
            found = detail_reworded(snapshot.statement, detail, values)
            if found is None or found.casefold() in current:
                continue
            forms = [*values, *(form for text in self._quote_texts(row.quotes)
                                for form in quote_forms(text, values, detail))]
            if detail is not None and detail.aspect == "age" and (
                    not names_only(found, detail) or shows_age(found) or any(
                        shows_age(_outside_ranges(text, quote_ranges(text, values, detail)))
                        for text in self._quote_texts(row.quotes))):
                # An age leaves only a memory that names the one asked about or says the user
                # has them ("The user's son is named Leo."): any other word may tell the age
                # again ("is a typical teenager", "just started kindergarten"), and so may a
                # wording the forms do not read ("turned seven", "明年就五岁了"). The memory goes
                # whole, as before (fail closed).
                continue
            plans[memory_id] = (ForgetRewordPlanV1(
                memory_id=memory_id, base_digest=snapshot.statement_digest, statement=found),
                tuple(dict.fromkeys(forms)))
            # A quote naming the thing only by an English breed ("Biscuit is my corgi") rests
            # a rewording that only names the thing or says the user has it on the words it
            # keeps (`ForgetOwner.admit_rewordings`); one showing the thing's own word supports
            # a rewording as any quote does.
            rests[memory_id] = [
                (text, quote_ranges(text, values, detail))
                for text in self._quote_texts(row.quotes)
                if detail is not None and (detail.aspect == "age" or (
                    detail.aspect == "breed" and text.isascii() and names_only(found, detail)
                    and not re.search(rf"\b{re.escape(detail.thing or '')}s?\b", text,
                                      re.IGNORECASE)))]
        while detail is not None and (dropped := {
                memory_id for memory_id in plans if any(
                    not rest_told(text, ranges, [plan.statement for plan, _ in plans.values()],
                                  detail) for text, ranges in rests[memory_id])}):
            # What a quote keeps readable besides an age, or besides an English breed it names
            # the thing by alone, says only what the rewordings say ("My son Leo", "Biscuit is
            # my"); one keeping more ("is a typical teenager", "labs are the best") is
            # forgotten whole (fail closed), and so is then one resting on the words its
            # rewording said.
            plans = {memory_id: plan for memory_id, plan in plans.items()
                     if memory_id not in dropped}
        if not plans:
            return plans, 0
        told = tells(statement, [plan.statement for plan, _ in plans.values()], sender,
                     rounds=_rounds)
        if told is None:
            return {}, 0
        answers, calls = told
        return {memory_id: plan for (memory_id, plan), stated in zip(
            plans.items(), answers, strict=True) if stated is False}, calls

    def _detail_token_spans(self, scope: ScopeV1, detail: DetailRequest | None,
                            forms: Sequence[str]) -> list[QuoteSpanV1]:
        """The occurrences of the forms of an asked colour or breed in the scope's readable
        sentences, telling it of the thing (`quote_forms`: "橘" of the assistant's "你的橘猫叫
        bob", never of "橘子"), each form's bytes alone: what a reworded memory leaves out goes
        wherever it is told, as its forget whole would have withheld it there too. None of an
        age, which a sentence may give of anyone ("a 3-year-old cat" beside "a 3-year-old
        daughter"): the memory reworded without it withholds it from its own quotes."""
        if not attribute(detail) or not forms or (detail is not None
                                                   and detail.aspect == "age"):
            return []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                           scope_id=scope.scope_id))
                     if row["state"] == "active"]
        found: list[QuoteSpanV1] = []
        for part in parts:
            for sentence, text in self._readable(part):
                for start, end in quote_ranges(text, forms, detail):
                    first = sentence.byte_start + len(text[:start].encode("utf-8"))
                    found.append(sentence.model_copy(update={
                        "byte_start": first,
                        "byte_end": first + len(text[start:end].encode("utf-8"))}))
        return found

    @staticmethod
    def _entity_ties(snapshots: Sequence[MemorySnapshotV2]) -> dict[str, str]:
        """The tie each entity the ``snapshots`` name is the user's, as it reads after "the
        user's" ("wife"), from the statements that tie its name to it (`tie_descriptions`):
        the entity the statement gives that name for, else the one it is about ("林晓雨 is the
        user's wife." of the person it anchors); none for an entity two statements tie
        differently."""
        found: dict[str, set[str]] = {}
        for snapshot in snapshots:
            for name, description in tie_descriptions([snapshot.statement]).items():
                entities = {entry.entity_id for entry in snapshot.naming
                            if entry.entity_id != USER
                            and name_norm(entry.name) == name_norm(name)} or _about(snapshot)
                if len(entities) == 1:
                    found.setdefault(next(iter(entities)), set()).add(description)
        # One tie extending another by its modifiers is the same tie ("paternal grandmother"
        # of "grandmother"): the longest stands.
        merged: dict[str, str] = {}
        for entity, ties in found.items():
            longest = max(ties, key=len)
            if all(longest == tie or longest.endswith(f" {tie}") for tie in ties):
                merged[entity] = longest
        return merged

    def _embedded(self, scope: ScopeV1, plans: Mapping[str, ForgetRewordPlanV1],
                  ) -> tuple[dict[str, ForgetRewordV1], int]:
        """The ``plans`` with their statements' vectors, by one embedding call, and the calls
        made: a plan keeping its memory's statement keeps its memory's vector. Without an
        embedder, or when the call fails, only those are kept (fail closed). The support and
        keywords a plan records are kept."""
        heads = self._heads(scope, list(plans))
        fresh = [plan for memory_id, plan in plans.items()
                 if memory_id in heads and heads[memory_id].statement != plan.statement]
        try:
            phrases, calls = self._phrases([plan.statement for plan in fresh])
        except QuoteMemError as error:
            if error.code not in _SEED_FALLBACK:
                raise
            phrases, calls = [], 1
        vectors = {plan.memory_id: (list(phrase.raw), phrase.space)
                   for plan, phrase in zip(fresh, phrases, strict=False)}
        found: dict[str, ForgetRewordV1] = {}
        for memory_id, plan in plans.items():
            head = heads.get(memory_id)
            if head is not None and plan.statement == head.statement:
                vector, space = list(head.embedding), head.embedding_space
            elif memory_id in vectors:
                vector, space = vectors[memory_id]
            else:
                continue
            found[memory_id] = ForgetRewordV1(
                memory_id=memory_id, base_digest=plan.base_digest, statement=plan.statement,
                embedding=vector, embedding_space=space, tie=plan.tie,
                support=tuple(tuple(group) for group in plan.support),
                keywords=tuple(plan.keywords))
        return found, calls

    @staticmethod
    def _value_spans_text(text: str, value: str) -> list[tuple[int, int]]:
        """The UTF-8 byte ranges of ``text`` where it shows ``value`` (`value_pattern`), a
        number or code only whole (`code_spans`: no last group of a phone number)."""
        ranges = code_spans(value, text) if is_code(value) else [
            match.span() for match in value_pattern(value).finditer(text)]
        return [(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
                for start, end in ranges]

    def _han_located(self, quotes: Sequence[QuoteSpanV1], values: Sequence[str],
                     forgotten: Sequence[str]) -> list[str]:
        """``values`` with each Latin one no quote shows located in the Han quotes by what
        they share with the ``forgotten`` texts (`han_forms`): "上海" for "Shanghai" of "The
        user moved from Shanghai to Hangzhou." over "我上个月从上海搬到了杭州"."""
        texts = self._quote_texts(quotes)
        found: list[str] = []
        for value in values:
            if value.isascii() and not any(shows(text, value) for text in texts):
                forms = [form for text in texts if text and not text.isascii()
                         for form in han_forms(text, forgotten)]
                found += forms or [value]
            else:
                found.append(value)
        return list(dict.fromkeys(found))

    def _form_spans(self, quotes: Sequence[QuoteSpanV1],
                    forms: Sequence[str]) -> list[QuoteSpanV1]:
        """Where a memory's ``quotes`` show any of the ``forms`` its rewording leaves out."""
        return [span.model_copy(update={"byte_start": span.byte_start + start,
                                         "byte_end": span.byte_start + end})
                for span, text in zip(quotes, self._quote_texts(quotes), strict=True)
                for form in forms for start, end in self._value_spans_text(text, form)]

    def _value_spans(self, quotes: Sequence[QuoteSpanV1],
                     values: Sequence[str]) -> list[QuoteSpanV1]:
        """Where a memory's ``quotes`` show each of ``values``: the words a reworded bundle
        withholds. Empty when a value is in none of them, since it may then
        be told in other words, or when a quote shows a value in a way its text does not."""
        found: list[QuoteSpanV1] = []
        located: set[str] = set()
        for span, text in zip(quotes, self._quote_texts(quotes), strict=True):
            if not text:
                return []
            for value in values:
                ranges = self._value_spans_text(text, value)
                if not ranges and not is_code(value) and shows(text, value):
                    return []
                located |= {value} if ranges else set()
                found += [span.model_copy(update={"byte_start": span.byte_start + start,
                                                  "byte_end": span.byte_start + end})
                          for start, end in ranges]
        return found if values and located == set(values) else []

    def _names(self, scope: ScopeV1, memory_ids: Sequence[str], *,
               ties: bool = False, aliases: bool = False,
               every: bool = False) -> frozenset[tuple[str, str]]:
        """The ``(entity_id, name)`` pairs the heads of ``memory_ids`` give (their naming
        annotations), read before they are forgotten: what no memory about that entity may
        show once the forget took them; with ``ties``, also the name a head ties to someone or
        something of the user's by any description, a tie word or a role (`tied_name`: "Tom"
        of "Tom is the user's younger brother.", "Priya" of "Priya is the user's manager."),
        for the entity it is about, or else for the one entity a naming memory gives that
        name. A name of the user, or of no known entity, gives none: which memories are about
        it cannot be told. With ``aliases`` (a request for a nickname), only another name a
        head gives someone counts ("安安" of "林可欣 is also known as 安安."; an alias naming
        annotation), never the name itself. With ``every`` (a request for the name), every
        name the scope's memories give an entity a head names counts too: a name request whose
        pick is "Rowan's nickname is Ollie." forgets "Rowan" with "Ollie"."""
        found: set[tuple[str, str]] = set()
        if aliases:
            for snapshot in self._heads(scope, memory_ids).values():
                found |= _aliases(snapshot)
            return frozenset(found)
        bearers: dict[str, set[str]] | None = None
        for snapshot in self._heads(scope, memory_ids).values():
            found |= {(entry.entity_id, entry.name) for entry in snapshot.naming
                      if entry.entity_id != USER}
            tie = _head_tie(snapshot) if ties else None
            if tie is None:
                continue
            about = _about(snapshot)
            if not about:
                if bearers is None:
                    bearers = {}
                    for head in self._heads(scope, [row.memory_id for row in self._memories(
                            scope)]).values():
                        for entry in head.naming:
                            if entry.entity_id != USER:
                                bearers.setdefault(entry.name.casefold(), set()).add(
                                    entry.entity_id)
                about = bearers.get(tie[1].casefold(), set[str]())
                about = about if len(about) == 1 else set[str]()
            found |= {(entity, tie[1]) for entity in about}
        if every and found:
            named = {entity for entity, _ in found}
            for head in self._heads(scope, [row.memory_id for row in self._memories(
                    scope)]).values():
                found |= {(entry.entity_id, entry.name) for entry in head.naming
                          if entry.entity_id in named}
        return frozenset(found)

    def _kind_names(self, scope: ScopeV1, statements: Sequence[str],
                    memory_ids: Sequence[str]) -> frozenset[tuple[str, str]]:
        """The ``(entity_id, name)`` pairs of the names the requests ask of a place or
        organisation the heads of ``memory_ids`` show (`asked_values`: "Maple Grove Elementary"
        of "The user's daughter Ruby goes to Maple Grove Elementary." for "forget the name of
        my daughter's school"), as their naming annotations give them; none when no head
        gives such a name an entity."""
        found: set[tuple[str, str]] = set()
        for snapshot in self._heads(scope, memory_ids).values():
            asked = {name_norm(value) for statement in statements
                     for value in asked_values(snapshot.statement, statement)}
            found |= {(entry.entity_id, entry.name) for entry in snapshot.naming
                      if entry.entity_id != USER and name_norm(entry.name) in asked}
            # A memory only naming it ("A school is named Maple Grove Elementary.") gives it
            # its own entity, annotated or not.
            named = naming_value(snapshot.statement)
            if named is not None and name_norm(named) in asked and snapshot.entity_id != USER:
                found.add((snapshot.entity_id, named))
        return frozenset(found)

    def _asked_names(self, scope: ScopeV1, memory_ids: Sequence[str],
                     statements: Sequence[str]) -> frozenset[tuple[str, str]]:
        """The ``(entity_id, name)`` pairs of the heads of ``memory_ids`` that tie a name to
        someone by the description a request asks the name of, or tie the name it gives
        (`asked_by`): "Priya" of "Priya is the user's manager." under "forget my manager's
        name", when the forget took only the sentence telling it (`_names`)."""
        asked = [memory_id for memory_id, snapshot in self._heads(scope, memory_ids).items()
                 if (tie := _head_tie(snapshot)) is not None and any(
                     asked_by(statement, *tie) for statement in statements)]
        return self._names(scope, asked, ties=True) if asked else frozenset()

    def _referent_namers(self, scope: ScopeV1, statements: Sequence[str],
                         ) -> tuple[list[_Candidate], frozenset[tuple[str, str]], bool, Within]:
        """The current memories giving the name the user asks to forget, the
        ``(entity_id, name)`` pairs they give, whether a request's referent was uncertain
        (several people or animals), and, for an entity the extraction made of two people
        (`_ambiguous`: "Daniel is the user's brother." and "Daniel is the user's colleague."),
        the sentences its asked tie is told in: the name is forgotten there
        alone, with the naming memories and name holders quoting nothing else
        ("My brother Daniel lives in Oslo." but not "My colleague Daniel helps me").

        For a request naming a person or an animal by their tie to the user
        (`forget_match.name_request`), the memories tying a name to such a tie
        (`forget_match.naming_tie`) say who they may be. Only when they are about exactly one
        person or animal (the one the request names, when it gives a name: "my friend Alice's
        name") are those memories and that entity's naming memories taken. Two friends, two
        brothers or a name no memory ties leave the request to the judge; no other fact about
        the referent is taken here (one still showing the name goes by `_name_holders`), and a
        request about anything else takes nothing."""
        requests: list[tuple[NameRequest, bool]] = []
        for statement in statements:
            nick = nickname_request(statement)
            # A request naming the one whose name it asks by that name alone ("忘掉Emma的名字")
            # resolves to the one entity bearing it, as a request giving the name beside a tie
            # does: two bearing it leave the request to the judge.
            bare = None if nick else given_request(statement)
            requests += [(request, nick) for request in (
                name_request(statement, nickname=nick) or (() if bare is None else (bare,)))]
        if not requests:
            return [], frozenset(), False, {}
        rows = self._memories(scope)
        heads = self._heads(scope, [row.memory_id for row in rows])
        named_by: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                if entry.entity_id != USER:
                    named_by.setdefault(entry.name.casefold(), set()).add(entry.entity_id)
        taken: dict[str, _Candidate] = {}
        pairs: set[tuple[str, str]] = set()
        uncertain = False
        within: dict[str, frozenset[tuple[str, int, int]]] = {}
        ambiguous = self._ambiguous(scope)
        for request, nick in requests:
            # Each memory tying a name to the request's tie, by the referent it is about: its
            # entity, or the one entity a naming memory gives that name, or the name alone.
            referents: dict[str, list[tuple[_Candidate, str]]] = {}
            for row in rows:
                snapshot = heads.get(row.memory_id)
                tie = None if snapshot is None else _head_naming(snapshot)
                if snapshot is None or tie is None or not tie[0] & request.ties:
                    continue
                about = sorted(_about(snapshot)) or sorted(named_by.get(tie[1].casefold(), ()))
                key = about[0] if len(about) == 1 else f"name:{tie[1].casefold()}"
                referents.setdefault(key, []).append((row, tie[1]))
            if request.given is not None:
                given = request.given.casefold()
                referents = {key: found for key, found in referents.items()
                             if any(name.casefold() == given for _, name in found)}
                if not referents and len(named_by.get(given, ())) == 1:
                    (entity,) = named_by[given]
                    referents = {entity: []}
            if len(referents) != 1 or (next(iter(referents)) in ambiguous and not all(
                    found for found in referents.values())):
                # No referent or several: the judge decides, and of a referent it cannot
                # tell, the judge's picks alone (`_forgotten_names`).
                uncertain |= bool(referents)
                continue
            ((key, found),) = referents.items()
            if key in ambiguous:
                # Two people in one entity: the asked one is the one its tie's sentences tell.
                within[key] = within.get(key, frozenset()) | self._sentence_scope(
                    scope, [row for row, _ in found])
            if nick:
                # A nickname goes, not the name: the memories giving the referent another name
                # alone ("林可欣 is also known as 安安."), never its name or its tie.
                for row in [] if key.startswith("name:") else rows:
                    snapshot = heads.get(row.memory_id)
                    other = set[tuple[str, str]]() if snapshot is None else {
                        pair for pair in _aliases(snapshot) if pair[0] == key}
                    if other and (key not in within or all(
                            _inside(span, within[key]) for span in row.quotes)):
                        taken.setdefault(row.memory_id, row)
                        pairs.update(other)
                continue
            for row, name in found:
                taken.setdefault(row.memory_id, row)
                if not key.startswith("name:"):
                    pairs.add((key, name))
            if key.startswith("name:"):
                continue
            for row in rows:
                snapshot = heads.get(row.memory_id)
                given_names = [] if snapshot is None else [
                    entry.name for entry in snapshot.naming if entry.entity_id == key]
                if given_names and (key not in within or all(
                        _inside(span, within[key]) for span in row.quotes)):
                    taken.setdefault(row.memory_id, row)
                    pairs.update((key, name) for name in given_names)
        return list(taken.values()), frozenset(pairs), uncertain, within

    def _sentence_scope(self, scope: ScopeV1, rows: Iterable[_Candidate],
                        ) -> frozenset[tuple[str, int, int]]:
        """The sentences of the scope's Evidence the quotes of ``rows`` lie in, as
        ``(evidence_id, byte_start, byte_end)``."""
        quotes = [span for row in rows for span in row.quotes]
        found: set[tuple[str, int, int]] = set()
        writer = self._writer
        with writer.write_scope():
            for evidence_id in sorted({span.evidence_id for span in quotes}):
                part = _evidence(writer, evidence_id)
                if part is None or (part["scope_kind"], part["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    continue
                text, base = cast(str, part["text"]), cast(int, part["byte_start"])
                for start, end in request_sentences(text):
                    first = base + len(text[:start].encode("utf-8"))
                    last = base + len(text[:end].encode("utf-8"))
                    if any(span.evidence_id == evidence_id and span.byte_start < last
                           and first < span.byte_end for span in quotes):
                        found.add((evidence_id, first, last))
        return frozenset(found)

    def _home_quotes(self, scope: ScopeV1) -> list[QuoteSpanV1]:
        """The quotes of the current memories of where someone lives now (`_LIVES_NOW`) that no
        later one replaced or ended: a request for where the user lived withholds none."""
        rows = self._memories(scope)
        past = {row.memory_id for row in self._replaced(scope, rows)}
        return [span for row in rows if row.memory_id not in past
                and _LIVES_NOW.search(row.statement) for span in row.quotes]

    def _current_values(self, scope: ScopeV1, statements: Sequence[str],
                        targets: Mapping[str, _Candidate], old_ids: Set[str]) -> set[str]:
        """For a request for an old value whose past value was found (``old_ids`` holding a
        value a later one replaced), the ``targets`` stating a current value of that kind:
        "forget my old address" takes "The user lives at 14 Elm Street." (replaced), never
        "The user lives at 27 Birch Lane." the judge read as an address too."""
        rows = self._memories(scope)
        past = {row.memory_id for row in self._replaced(scope, rows)}
        if not old_ids & past:
            return set()
        found: set[str] = set()
        for statement in statements:
            plain = old_value(statement)
            if plain is None:
                continue
            kind = plain.split("的", 1)[-1] if not plain.isascii() else plain.split(
                maxsplit=1)[-1]
            pattern = _OLD_KIND_WORDS.get(_OLD_JUDGED.get(kind, kind))
            if pattern is not None:
                found |= {memory_id for memory_id, row in targets.items()
                          if memory_id not in past and memory_id not in old_ids
                          and pattern.search(row.statement)}
        return found

    def _given_up_clauses(self, scope: ScopeV1, statements: Sequence[str],
                          targets: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1],
                          ) -> list[QuoteSpanV1]:
        """For a request for an old value ("我以前那辆车", `old_value`), the clauses telling that
        value was given up beside the new one a kept memory of the kind quotes (`_given_up`):
        the forget takes such a clause as its span, and the new value's clause stays. What it
        takes already (``targets``, ``spans``) gives the old value. A clause a kept memory of
        the kind quotes is left: withholding it would leave that memory unreadable, new value
        and all ("The user's car is a blue 卡罗拉." quoting the whole sentence)."""
        taken = [*(span for row in targets.values() for span in row.quotes), *spans]
        gone = self._quoted(scope, taken)
        kinds = [plain.split("的", 1)[-1] if not plain.isascii() else plain.split(maxsplit=1)[-1]
                 for statement in statements if (plain := old_value(statement)) is not None]
        patterns = [pattern for kind in kinds
                    if (pattern := _OLD_KIND_WORDS.get(_OLD_JUDGED.get(kind, kind))) is not None]
        if not gone or not patterns:
            return []
        kept = [row for row in self._memories(scope) if row.memory_id not in targets
                and any(pattern.search(row.statement) for pattern in patterns)
                and not any(_overlaps(span, taken) for span in row.quotes)]
        stated = [row.statement for row in kept]
        writer = self._writer
        found: dict[tuple[str, int, int], QuoteSpanV1] = {}
        for quote in (span for row in kept for span in row.quotes):
            with writer.write_scope():
                part = _evidence(writer, quote.evidence_id)
            if part is None or part["role"] != "user":
                continue
            raw = part["text"].encode("utf-8")
            low, high = (len(raw[:at - part["byte_start"]].decode("utf-8", "ignore"))
                         for at in (quote.byte_start, quote.byte_end))
            for start, end in _given_up(part["text"], low, high, gone, stated):
                span = QuoteSpanV1(
                    evidence_id=quote.evidence_id,
                    byte_start=part["byte_start"] + len(part["text"][:start].encode("utf-8")),
                    byte_end=part["byte_start"] + len(part["text"][:end].encode("utf-8")))
                if not any(_overlaps(span, row.quotes) for row in kept):
                    found.setdefault(_key(span), span)
        return list(found.values())

    def _hidden_by_words(self, scope: ScopeV1, statements: Sequence[str]) -> set[str]:
        """The current memories the requests' own words hide from Search and the list: those
        showing a name the words give, in the statement, the keywords or a quote, unless
        enough memories still hold that name (`recall_agent.surviving_names`)."""
        given = [shadow_terms(asked_part(statement)).names for statement in statements]
        shadow = ForgetShadow.of(ForgetShadowTerms(frozenset[str]().union(*given)))
        if not shadow.names:
            return set()
        held = {row.memory_id: frozenset(term for text in (
            " ".join((row.statement, *row.keywords)), *self._quoted(scope, row.quotes))
            for term in sparse_terms(text)) for row in self._memories(scope)}
        names = shadow.names - surviving_names(shadow, held.values())
        return {memory_id for memory_id, terms in held.items() if terms & names}

    def _kept_homes(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                    statements: Sequence[str], words: Sequence[str]) -> set[str]:
        """The ``targets`` a request may not take: for where the user lived (`lived_value`),
        a current memory of where someone lives (`_LIVES_NOW`) no later one replaced or ended,
        so "forget that I lived in Shanghai as a kid" never takes "The user lives in
        Shanghai." (fail closed: it stays, and nothing is reported removed); for any request,
        a memory stating the new value its words told (`_states_new`). A home another current
        memory names as left ("moved from Thistle Road to Saffron Avenue", `_names_forgotten`)
        is no current one."""
        if not targets:
            return set()
        lived = any(lived_value(statement) is not None for statement in statements)
        past = set[str]()
        if lived:
            rows = self._memories(scope)
            past = {row.memory_id for row in self._replaced(scope, rows)} | {
                memory_id for memory_id, row in targets.items()
                if any(other.memory_id != memory_id
                       and _names_forgotten(other.statement, row.statement) for other in rows)}
        return {memory_id for memory_id, row in targets.items()
                if (lived and memory_id not in past and _LIVES_NOW.search(row.statement))
                or any(_states_new(row.statement, said) for said in words)}

    def _old_values(self, scope: ScopeV1, asked: Sequence[tuple[str, Sequence[_Candidate], str]],
                    sender: Send) -> tuple[list[_Candidate], int, list[_Candidate]]:
        """The memories a request for an old value of the user's asks to forget ("my old
        address", "我以前那辆车", `forget_requests.old_value`), the judge calls spent and the
        current memories of the kind that say their value holds now (`_old_clauses` reads the
        sentences they quote for the old value).

        ``asked`` holds each request's words it asks to forget (`forget_requests.asked_part`),
        its candidates (Search and vectors, as its pick reads them) and the words it was said
        in (its sentence, or the plugin's whole statement). A plain request for an old car
        ("forget my old car", no new one told) is left to the judge's own pick. The judge reads
        the request's plain words ("my address", a Chinese kind by its English words,
        ``_OLD_JUDGED``) against those candidates, the memories sharing a word with them and
        the memories a later one replaced or that ended (`_replaced`). Of those it takes, the
        replaced ones are the old values; with none replaced, the replaced values of the user's
        own whose statements name the kind (`_OLD_KINDS`, `_USERS_OWN`: "The user lives at 14 Elm
        Street." when the judge took only "The user lives at 27 Birch Lane."), else all it took
        when the request's sentence said the new value ("..., I live at 27 Birch Lane now."),
        else the one memory it takes, the only value the user called old, unless it says its
        value holds now and names no value as what is not the case: then the values it replaced
        are the old ones (`_predecessors`). Several current values and
        no replaced one leave the request to the judge's own pick (nothing is taken here); a
        found past value makes `_current_values` keep the current ones the judge took."""
        found: dict[str, _Candidate] = {}
        holding: list[_Candidate] = []
        calls = 0
        if not any(old_value(statement) or lived_value(statement) for statement, *_ in asked):
            return [], 0, []
        rows = self._memories(scope)
        past = self._replaced(scope, rows)
        replaced = {row.memory_id for row in past}
        for statement, candidates, sentence in asked:
            if (home := lived_value(statement)) is not None:
                # Where the user lived: only a value a later one replaced or ended, judged as
                # the place it stated; never a current home (fail closed).
                pool = past[:MAX_FORGET_CANDIDATES]
                if pool:
                    pick = pick_targets(home, [row.statement for row in pool], sender,
                                        rounds=_rounds, minimal=False)
                    calls += pick.calls
                    for i in sorted({*pick.targets, *(
                            i for i, role in enumerate(pick.roles) if role in _PARTS)}
                            - _spared(pool, pick.roles)):
                        found.setdefault(pool[i].memory_id, pool[i])
                continue
            plain = old_value(statement)
            if plain is None:
                continue
            kind = plain.split("的", 1)[-1] if not plain.isascii() else plain.split(
                maxsplit=1)[-1]
            reach = request_reach(sentence)
            told_new = tells_new(sentence) or (
                reach is not None and reach < len(sentence.rstrip()))
            # A plain request for an old car is left to the judge's own pick: a car is stored as
            # several memories (its make, its colour, its sale), the rule took one, and the rest
            # stayed readable behind a verified forget.
            if not told_new and _OLD_KIND_WORDS["car"].search(_OLD_JUDGED.get(kind, kind)):
                continue
            pool = list({row.memory_id: row for row in (
                *past, *candidates, *_sharing(plain, rows))}.values())[:MAX_FORGET_CANDIDATES]
            if not pool:
                continue
            # The stored statements are English: a Chinese kind is judged by its English
            # words ("我的地址" as "my address"), which the judge matches to "The user lives
            # at 梧桐路18号."; it read the bare Chinese kind as unrelated.
            judged = f"my {_OLD_JUDGED[kind]}" if not plain.isascii() and kind in _OLD_JUDGED \
                else plain
            pick = pick_targets(judged, [row.statement for row in pool], sender, rounds=_rounds,
                                minimal=False)
            calls += pick.calls
            chosen = [pool[i] for i in sorted(
                {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
                - _spared(pool, pick.roles))
                if exclusion(plain, pool[i].statement) is None]
            old = [row for row in chosen if row.memory_id in replaced]
            if not old:
                # The judge reads a bare kind ("my car") as no fact, or takes only a current
                # value for it ("The user lives at 27 Birch Lane." as "my address"): a past
                # value of the user's own whose statement names the kind is the old one ("The
                # user's car is a white 思域.", "The user lives at 14 Elm Street.").
                words = _OLD_KINDS.get(kind, (kind,))
                old = [row for row in past if _USERS_OWN.match(row.statement)
                       and any(_shows_name(row.statement, word) for word in words)]
            if not chosen and not old:
                # With none and the new value told, the one current memory of that kind is the
                # old one ("The user drives a Honda Civic." of "my old car, I drive a Tesla
                # now").
                pattern = _OLD_KIND_WORDS.get(_OLD_JUDGED.get(kind, kind))
                current = [row for row in rows if row.memory_id not in replaced
                           and pattern is not None and pattern.search(row.statement)
                           and not any(self._told_new(span) for span in row.quotes)]
                if told_new and len(current) == 1:
                    old = current
            # The one memory the judge took is the old value only when neither it nor its
            # quotes say it holds now ("The user now lives at 27 Birch Lane." quoting "now I live
            # at 27 Birch Lane" of "I used to live at 14 Elm Street, now I live at 27 Birch
            # Lane.", whose old address no memory states), or when it names a value as what is
            # not, or no longer, the case: it then tells the old value too ("The user lives at
            # 27 Pine Lane now, not 14 Oak Street.").
            alone = [row for row in chosen if _contrast_parts(row.statement) or not self._now(row)]
            if not old and not told_new and len(chosen) == 1 and not alone:
                # The one value it took holds now: the old one is the value it replaced ("The
                # user uses a Huawei phone." before "The user now uses an Apple phone.").
                old = self._predecessors(scope, chosen[0], past)
            for row in old or (chosen if told_new else alone if len(chosen) == 1 else []):
                if not _states_new(row.statement, sentence):
                    found.setdefault(row.memory_id, row)
                    if not old and _contrast_parts(row.statement):
                        # Taken for the old value its contrast names, it may be reworded
                        # without the contrast and stay: the values it replaced, which state
                        # the old value, go too ("The user's license plate number is 浙A3K728."
                        # behind "The user's license plate number is now 浙A9M105, not 3K728
                        # anymore.").
                        for older in self._predecessors(scope, row, past):
                            found.setdefault(older.memory_id, older)
            # A current value of the kind that holds now may be told beside the old one, in the
            # sentence it quotes ("I used to live at 14 Elm Street, now I live at 27 Birch
            # Lane."): `_old_clauses` reads that sentence's other clauses.
            pattern = _OLD_KIND_WORDS.get(_OLD_JUDGED.get(kind, kind))
            holding.extend(row for row in rows if pattern is not None
                           and row.memory_id not in replaced and row.memory_id not in found
                           and pattern.search(row.statement) and self._now(row))
        return list(found.values()), calls, list({row.memory_id: row for row in holding}.values())

    def _old_tails(self, rows: Sequence[_Candidate]) -> list[str]:
        """The contrasts of the old values an old-value request took (`_old_values`) that say
        their value holds now: ", not 14 Oak Street" of "The user lives at 27 Pine Lane now,
        not 14 Oak Street." for "forget my old address". Such a memory tells the old value only
        in its contrast, which is what its rewording leaves out (`_reword_plans`,
        `contrasted_values`): the current value stays."""
        return [part for row in rows if self._now(row) for part in _contrast_parts(row.statement)]

    def _predecessors(self, scope: ScopeV1, row: _Candidate,
                      past: Sequence[_Candidate]) -> list[_Candidate]:
        """The ``past`` values ``row`` replaced: those an ``update`` or ``correct`` link of one
        of its revisions supersedes (`_replaced`)."""
        writer = self._writer
        found: list[_Candidate] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for old in past:
                for link in txn.links_to("supersedes", old.memory_id):
                    source = txn.get("revision", link["source_revision_id"])
                    if link["relation"] in ("update", "correct") and source is not None \
                            and source["memory_id"] == row.memory_id:
                        found.append(old)
                        break
        return found

    def _now(self, row: _Candidate) -> bool:
        """Whether a memory or one of its quotes says its value holds now (`_NOW`)."""
        return _NOW.search(row.statement) is not None or any(
            _NOW.search(text) for text in self._quote_texts(row.quotes))

    def _old_clauses(self, scope: ScopeV1, holding: Sequence[_Candidate], asked: str,
                     sender: Send) -> tuple[list[QuoteSpanV1], list[_Judged], int]:
        """For a request for an old value, the clauses of the user's sentences the current
        values of its kind that hold now quote (`_old_values`' ``holding``), outside their
        quotes, that the judge takes as stating the request: "I used to live at 14 Elm Street"
        of "I used to live at 14 Elm Street, now I live at 27 Birch Lane.", whose old address
        no memory states. The forget withholds them and the memory stays. Returns the clauses'
        spans, every clause judged and the judge's calls."""
        pieces: dict[tuple[str, int, int], tuple[QuoteSpanV1, str]] = {}
        writer = self._writer
        for row in holding:
            for quote in row.quotes:
                with writer.write_scope():
                    part = _evidence(writer, quote.evidence_id)
                if part is None or part["role"] != "user" or (
                        part["scope_kind"], part["scope_id"]) != (scope.scope_kind,
                                                                  scope.scope_id):
                    continue
                text = part["text"]
                raw = text.encode("utf-8")
                low, high = (len(raw[:at - part["byte_start"]].decode("utf-8", "ignore"))
                             for at in (quote.byte_start, quote.byte_end))
                for start, end in request_sentences(text):
                    if high <= start or end <= low or is_request(text[start:end], complete=True):
                        continue
                    cuts = [(cut.start(), cut.end())
                            for cut in _CHANGE_CUT.finditer(text, start, end)]
                    for at, stop in zip([start, *(stop for _, stop in cuts)],
                                        [*(at for at, _ in cuts), end], strict=True):
                        clause = text[at:stop].strip()
                        if not clause or (at < high and low < stop):
                            continue
                        first = at + len(text[at:stop]) - len(text[at:stop].lstrip())
                        span = QuoteSpanV1(
                            evidence_id=quote.evidence_id,
                            byte_start=part["byte_start"] + len(text[:first].encode("utf-8")),
                            byte_end=part["byte_start"] + len(
                                text[:first + len(clause)].encode("utf-8")))
                        pieces.setdefault(_key(span), (span, clause))
        if not pieces:
            return [], [], 0
        listed = list(pieces.values())[:MAX_FORGET_CANDIDATES]
        pick = pick_targets(asked, [text for _, text in listed], sender, rounds=_rounds,
                            minimal=False)
        chosen = {*pick.targets, *(index for index, role in enumerate(pick.roles)
                                   if role in _PARTS)}
        judged = [_Judged(span, text, pick.roles[index], index in chosen)
                  for index, (span, text) in enumerate(listed)]
        return [entry.span for entry in judged if entry.target], judged, pick.calls

    def _replaced(self, scope: ScopeV1, rows: Sequence[_Candidate]) -> list[_Candidate]:
        """The user's past values: the readable memories a newer one superseded (the list's
        ``past``: "The user's car is a white Civic." after "The user's car is a blue 卡罗拉."),
        and the current ``rows`` a later current memory replaced (an ``update`` or ``correct``
        link) or whose state has ended."""
        current = {row.memory_id for row in rows}
        now = self._clock()
        found = {memory_id for memory_id, snapshot in self._heads(scope, sorted(current)).items()
                 if snapshot.kind == "state" and snapshot.valid_to is not None
                 and snapshot.valid_to <= now}
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for item in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                  scope_id=scope.scope_id)):
                head = writer.get_row("revision", item["current_revision_id"])
                if item["lifecycle_state"] == "superseded" and head is not None and read.p_ver(
                        MemorySnapshotV2.model_validate(head["snapshot"])):
                    found.add(item["object_id"])
            for row in rows:
                for link in txn.links_to("supersedes", row.memory_id):
                    source = txn.get("revision", link["source_revision_id"])
                    if link["relation"] in ("update", "correct") and source is not None \
                            and source["memory_id"] in current \
                            and source["memory_id"] != row.memory_id:
                        found.add(row.memory_id)
                        break
        return self._rows(scope, sorted(found))

    def _whole_people(self, scope: ScopeV1, statements: Sequence[str]) -> list[_Candidate]:
        """The memories of the one person a request asks to forget as a whole (`_whole_of`)."""
        return self._whole_of(scope, statements)[0]

    def _whole_of(self, scope: ScopeV1, statements: Sequence[str],
               ) -> tuple[list[_Candidate], frozenset[str]]:
        """The memories of the one person a request asks to forget as a whole ("everything
        about my ex", "忘掉阿杰", `forget_requests.whole_referent`), and every entity its names or
        ties resolve to, one or several (`_held_due` reads them).

        The person is the one entity the scope names so (a name) or ties to the user so (a
        tie: `forget_match.naming_tie`, or an ex the memories name as "ex-boyfriend", 前男友
        ...). Every current memory anchoring that entity is taken, and one anchoring no entity
        that shows one of its names outside a longer name the store knows for another person
        (`_shows_own`: never "Jordan" of "Michael Jordan", always that of "Yesterday Jordan
        texted the user."); for a titled name asked, only one that shows the name after that
        title alone (no "Dr. Lee" nor a bare "Lee" for "Prof. Lee": `titled_as_asked`). A
        memory that also anchors, or names, any other named entity, a person of the user's or
        not, is another person's too and stays (the judge may still take it, and the plan lists
        it); with no such entity, or several, nothing is taken and the judge decides. A name
        alone ("Barcelona", "Prof. Ingersoll", "沈若溪": `forget_requests.person_only`) takes
        only an entity of type person: a place, a firm or a brand of that name is left to the
        judge."""
        wanted = [(found, person_only(statement)) for statement in statements
                  if (found := whole_referent(statement))]
        if not wanted:
            return [], frozenset()
        rows = self._memories(scope)
        heads = self._heads(scope, [row.memory_id for row in rows])
        named_by: dict[str, set[str]] = {}
        untitled_by: dict[str, set[str]] = {}
        names_of: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                if entry.entity_id != USER:
                    named_by.setdefault(entry.name.casefold(), set()).add(entry.entity_id)
                    untitled_by.setdefault(without_title(entry.name).casefold(),
                                           set()).add(entry.entity_id)
                    names_of.setdefault(entry.entity_id, set()).add(entry.name)
        people: dict[str, set[str]] = {}
        exes: set[str] = set()
        for snapshot in heads.values():
            tie = _head_naming(snapshot)
            about = _about(snapshot) or (set() if tie is None else named_by.get(
                tie[1].casefold(), set()))
            if tie is not None:
                for entity in about:
                    people.setdefault(entity, set()).update(tie[0])
            if (ex := _EX.search(snapshot.statement)) is not None:
                # The ex the memory is about; by name only when it anchors none ("Max is the
                # user's ex-husband." is no tie of a coworker Max).
                exes |= _about(snapshot) or named_by.get(
                    (ex["name"] or ex["after"] or "").casefold(), set())
        ambiguous = self._ambiguous(scope)
        taken: dict[str, _Candidate] = {}
        resolved: set[str] = set()
        for (kind, who), only_person in wanted:
            if kind == "name":
                # "Prof. Ingersoll" is the "Ingersoll" the store names, and so the other way;
                # never a "Dr. Ingersoll" (`titles_agree`), and a "Professor Ingersoll" before
                # a bare "Ingersoll" (`bears_title`).
                agreeing = {entity for entity in untitled_by.get(without_title(who).casefold(), ())
                            if titles_agree(who, names_of.get(entity, ()))}
                entities = set(named_by.get(who.casefold(), ())) or {
                    entity for entity in agreeing
                    if bears_title(who, names_of.get(entity, ()))} or agreeing
            else:
                ties = {tie for request in name_request(
                    f"forget {who}'s name" if who.isascii() else f"忘掉{who}的名字")
                    for tie in request.ties}
                entities = {entity for entity, found in people.items() if found & ties}
                if _EX_WORD.search(who):
                    entities |= exes
            resolved |= entities
            if len(entities) != 1 or entities & ambiguous:
                continue
            (entity,) = entities
            if only_person and (self._kind(entity) or "").strip().casefold() != "person":
                continue  # "Barcelona" alone is the place's name as often: the judge decides.
            others = ({named for found in named_by.values() for named in found}
                      | set(people)) - {entity}
            names = names_of.get(entity, set())
            other_names = {name for other in others for name in names_of.get(other, ())}
            # A name another entity bears too tells no memory of this one's (a coworker Max
            # beside the ex Max): only anchoring does.
            own = {name for name in names if name not in other_names}
            known = people.get(entity, set())
            for row in rows:
                snapshot = heads.get(row.memory_id)
                if snapshot is None:
                    continue
                anchored = {snapshot.entity_id, *snapshot.about_entity_ids,
                            *(entry.entity_id for entry in snapshot.naming)} - {USER}
                # Another's name inside this one's longer name is none ("Lee" of "Professor
                # Lee" beside a neighbour Lee).
                if anchored & others or any(_shows_own(snapshot.statement, name, names)
                                            for name in other_names if name not in names):
                    continue  # another person's too (阿杰和小李一起…), or another Jordan
                tie = _head_naming(snapshot)
                if entity not in anchored and tie is not None and known and not (
                        tie[0] & known):
                    continue  # the name tied to another of the user's ("my coworker Max")
                if entity not in anchored and kind == "name" and not titled_as_asked(
                        snapshot.statement, who):
                    continue  # a bare "Lee" or a "Dr. Lee" may be another than "Prof. Lee"
                if entity in anchored or any(
                        _shows_own(snapshot.statement, name, other_names) for name in own):
                    taken.setdefault(row.memory_id, row)
        return list(taken.values()), frozenset(resolved)

    def _held_due(self, scope: ScopeV1, statements: Sequence[str], resolved: Set[str], *,
                  recorded: Set[str] | None = None,
                  ) -> tuple[frozenset[str], list[_Candidate]]:
        """The entities an ``agent`` Add minted to hold facts apart that a request takes by the
        link it recorded, with their current memories (``agent`` mode; no word list).

        They are those whose stored name (`_held_apart`) is, folded, a Latin word the request
        writes in any case (`_asked_words`: "Forget Jhon from your memory.", "forget jhon",
        "把Jhon忘掉"), whoever else bears that word, and those held apart from one of them or from
        an entity the whole-person rule resolves the request to (``resolved``, `_whole_of`:
        "everything about John", "everything about my brother"), transitively. Every current
        memory anchoring one of them goes, whoever else it anchors. A confirmation passes the
        ids its prepare recorded (``recorded``): they are kept, joined by what is held apart from
        them since, never read again from the request. Nothing a memory says is read."""
        heads = self._current_heads(scope)
        anchored = {entity for snapshot in heads.values()
                    for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER}
        held = self._held_apart(scope, anchored)
        if recorded is not None:
            due = set(recorded)
        else:
            words = _asked_words(statements)
            due = {entity for entity, (_sources, written) in held.items()
                   if written is not None and fold(written) in words}
        due |= self._apart_from(held, set(resolved) | due)
        if not due:
            return frozenset(), []
        return frozenset(due), self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & due))

    def _held_offered(self, scope: ScopeV1, statements: Sequence[str], due: Set[str],
                      known: Collection[str]) -> list[_Candidate]:
        """The memories an ``agent`` Add held apart from someone a request names, which the
        forget's pick reads beside its own candidates (``agent`` mode).

        A held-apart entity the request does not take by its link (``due``, `_held_due`) is
        offered when a Latin word the request writes (`_asked_words`) is, or spells a letter or
        two off (``written_names.near_either``), the name it was stored under or a word of a
        readable name of an entity it was held apart from ("Forget that John is a chef.",
        "forget max"). Its current memories not among ``known`` go, at most
        ``MAX_FORGET_CANDIDATES``, by memory id; the pick decides each as it decides any
        memory."""
        words = _asked_words(statements)
        if not words:
            return []
        heads = self._current_heads(scope)
        anchored = {entity for snapshot in heads.values()
                    for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER}
        held = self._held_apart(scope, anchored)
        if not held:
            return []
        names_of = _readable_names(heads)

        def names(word: str) -> bool:
            return any(word == asked or near_either(word, asked) for asked in words)

        offered = {entity for entity, (sources, written) in held.items() if entity not in due
                   and ((written is not None and names(fold(written))) or any(
                       names(fold(part)) for other in sources
                       for name in names_of.get(other, ()) for part in latin_words(name)))}
        known = set(known)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items() if memory_id not in known
            and {snapshot.entity_id, *snapshot.about_entity_ids} & offered
        )[:MAX_FORGET_CANDIDATES])

    def _pick_statements(self, scope: ScopeV1, rows: Sequence[_Candidate]) -> list[str]:
        """The statements a pick request shows for ``rows`` (`_pick_statement`)."""
        if not rows:
            return []
        heads = self._heads(scope, [row.memory_id for row in rows])
        held = self._held_apart(scope, {
            entity for snapshot in heads.values()
            for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER})
        if not held:
            return [row.statement for row in rows]
        names_of = _readable_names(self._current_heads(scope))
        return [_pick_statement(row.statement, heads.get(row.memory_id), held, names_of,
                                self._kind) for row in rows]

    @staticmethod
    def _people(heads: Mapping[str, MemorySnapshotV2]) -> tuple[
            dict[str, frozenset[str]], dict[str, frozenset[str]]]:
        """Each entity but the user with its memories among ``heads`` (those about it, or, for
        an entity no memory is about, those naming it beside the one they are about), and with
        those that give it a name (its naming memories)."""
        own: dict[str, set[str]] = {}
        about: dict[str, set[str]] = {}
        naming: dict[str, set[str]] = {}
        for memory_id, snapshot in heads.items():
            own.setdefault(snapshot.entity_id, set()).add(memory_id)
            for entity in snapshot.about_entity_ids:
                about.setdefault(entity, set()).add(memory_id)
            for entry in snapshot.naming:
                naming.setdefault(entry.entity_id, set()).add(memory_id)
        found = {entity: frozenset(ids) for entity, ids in about.items() if entity not in own}
        found.update((entity, frozenset(ids)) for entity, ids in own.items())
        found.pop(USER, None)
        named = {entity: frozenset(ids) for entity, ids in naming.items() if entity != USER}
        return found, named

    @staticmethod
    def _apart_from(held: Mapping[str, _Link],
                    gone: Set[str]) -> frozenset[str]:
        """The entities of ``held`` (`_held_apart`) an ``agent`` Add minted to hold a fact apart
        from one of ``gone``, or from one so held apart, by the link the Add recorded."""
        written: set[str] = set()
        while more := {entity for entity, (sources, _written) in held.items()
                       if entity not in written and sources & (gone | written)}:
            written |= more
        return frozenset(written)

    def _held_with(self, scope: ScopeV1, taken: Collection[str],
                   names: Collection[tuple[str, str]] = (), *,
                   heads: Mapping[str, MemorySnapshotV2] | None = None,
                   held: Mapping[str, _Link] | None = None,
                   ) -> list[_Candidate]:
        """The memories an ``agent`` Add held apart from someone or something a forget takes as a
        whole or takes the name of, which go with them whatever the request's words.

        A forget takes an entity as a whole when ``taken`` holds every current memory about it
        (for an entity no memory is about, every one naming it), and takes its name when
        ``taken`` holds every memory that gives it a name, or a name request resolved to it
        (``names``, ``(entity_id, name)`` pairs). Every current memory of an entity an Add
        minted to hold a fact apart from such an entity, or from one so held apart, goes too,
        whoever else the memory is about (`_held_apart`: by the link the Add recorded, never by
        what the memories say): "Can you forget everything about John?" or "Forget my brother's
        name." takes "The user's coworker got promoted." told of "Jhon from work". A forget of
        some facts of a person that leaves them a fact and a name takes none of it. ``heads``
        and ``held`` are the scope's current heads and links when the caller read them."""
        heads = self._current_heads(scope) if heads is None else heads
        people, named = self._people(heads)
        taken = set(taken)
        gone = {entity for entity, ids in (*people.items(), *named.items()) if ids <= taken}
        gone |= {entity for entity, _name in names if entity != USER}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people) if held is None else held,
                                   gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items() if memory_id not in taken
            and {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def _held_into(self, scope: ScopeV1, targets: dict[str, _Candidate],
                   spans: Sequence[QuoteSpanV1], *, words: Sequence[str], allowed: Set[str],
                   bundled: Set[str], rewordings: Sequence[ForgetRewordV1],
                   names: Collection[tuple[str, str]]) -> list[_Candidate]:
        """Add to a prepare's ``targets`` what `_held_with` takes for its plan withholding
        ``spans``, and return what it added. What the plan's forgets take besides the targets
        counts as taken too ("The user's friend is named Bella." resting on a forgotten
        sentence, as ``ForgetOwner.preview_plan`` finds it); a target it rewords
        (``rewordings``) does not, though a name the plan takes (``names``) is taken whether
        its memories go or are reworded without it. Read only when the scope holds a fact an
        Add held apart."""
        reworded = {wording.memory_id for wording in rewordings}
        taken = [memory_id for memory_id in targets if memory_id not in reworded]
        if not taken and not names:
            return []
        heads = self._current_heads(scope)
        people, _named = self._people(heads)
        held = self._held_apart(scope, people)
        if not held:
            return []
        lost: list[str] = []
        try:
            found, _withheld = self._owner.preview_plan(
                scope, taken, restating=spans, seed=None, bundled=bundled, words=words,
                cascade=True, allowed=allowed, requests=words, modifier=self._modifier(words),
                rewordings=rewordings) if taken else ([], ())
            lost = [memory_id for memory_id, covered in found if covered]
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
        added = [row for row in self._held_with(scope, [*taken, *lost], names, heads=heads,
                                                held=held) if row.memory_id not in targets]
        targets.update((row.memory_id, row) for row in added)
        return added

    def _held_left(self, scope: ScopeV1,
                   before: Mapping[str, MemorySnapshotV2]) -> list[_Candidate]:
        """The current memories an ``agent`` Add held apart from someone or something a forget
        took as a whole or took the name of (`_held_with`): ``before`` holds the current
        memories' heads before the forget, and every memory about that one, or every memory
        giving them a name, is gone since. A confirmation that leaves one answers
        ``incomplete``, never ``verified``; the in-chat forget takes them after its cascade."""
        heads = self._current_heads(scope)
        people, named = self._people(heads)
        people_before, named_before = self._people(before)
        gone = {entity for entity, ids in people_before.items() if ids and not people.get(entity)}
        gone |= {entity for entity, ids in named_before.items() if ids and not named.get(entity)}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people), gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def _held_apart(self, scope: ScopeV1, entities: Collection[str],
                    ) -> dict[str, _Link]:
        """The entities of ``entities`` an ``agent`` Add minted to store a fact apart from stored
        ones, each with the stored entities it was held apart from and the name it was stored
        under (`_Link`).

        The link is what the Add recorded when it stored the fact: the entity's ``mint_key`` is
        the ``as_written_key`` of the unit of a position that stored a fact on it, of the
        entities that position's proposal records at a slot as held apart from (the candidates
        of a mention kept as written, or the stored entity the extraction bound) and of a first
        position up to that position's own, so any fact the unit stored on it gives the link,
        with the name it was stored under (``core/written_names``). Nothing a memory says
        decides it. What one commit of the scope holds is read once (``_held_links``)."""
        writer = self._writer
        found: dict[str, _Link] = {}
        with writer.write_scope():
            seq = writer.get_counter("commit_seq")
            seen = self._held_links.get(scope.scope_id)
            if seen is None or seen[0] != seq:
                fresh: dict[str, _Link | None] = {}
                seen = (seq, fresh)
                self._held_links[scope.scope_id] = seen
                while len(self._held_links) > PHRASE_CACHE:
                    self._held_links.pop(next(iter(self._held_links)))
            known = seen[1]
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for entity in sorted(entities):
                if entity not in known:
                    known[entity] = self._held_link(txn, scope, entity)
                if (link := known[entity]) is not None:
                    found[entity] = link
        return found

    def _held_link(self, txn: TxnRows, scope: ScopeV1, entity: str) -> _Link | None:
        """The stored entities ``entity`` was held apart from and the name it was stored under,
        when an ``agent`` Add minted it so (`_held_apart`), else None.

        A position that stored a fact on it is one whose candidate row names it (its primary
        slot), or whose memory is about it (another slot): each version of such a memory names
        its candidate. An entity an extraction declared is no such entity: its key is the
        declaration's of a position's unit (``core/statement.declaration_keys``), which needs no
        proposal."""
        writer = self._writer
        row = writer.get_row("entity", entity)
        key = None if row is None else row["mint_key"]
        if key is None:
            return None
        candidates = list(txn.pages(CandidateRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id, entity_id=entity)))
        if any(key in declaration_keys(candidate["owner_run_id"], candidate["unit_no"])
               for candidate in candidates):
            return None
        for candidate in candidates:
            if (link := self._minted_link(txn, candidate, key)) is not None:
                return link
        for link in txn.pages(LinkTargetRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                link_type="about_entity", target_key=entity)):
            revision = writer.get_row("revision", link["source_revision_id"])
            if revision is None:
                continue
            for version in txn.pages(RevisionRows(memory_id=revision["memory_id"])):
                source = version.get("source_candidate_id")
                candidate = None if source is None else writer.get_row("candidate", source)
                if candidate is None:
                    continue
                if key in declaration_keys(candidate["owner_run_id"], candidate["unit_no"]):
                    return None
                if (found := self._minted_link(txn, candidate, key)) is not None:
                    return found
        return None

    def _minted_link(self, txn: TxnRows, candidate: Mapping[str, Any], key: str,
                     ) -> _Link | None:
        """The link a candidate's position recorded at a slot held apart under ``key``, or None
        when no slot of it was: a mention kept as written, whose ``as_written_key`` is that of
        the unit, its candidates and the first position of the unit that writes its name, or a
        stored entity the extraction bound, whose key is that of the unit, that entity and the
        first position that writes the spelling (a fact review stored apart from it). Every first
        position up to the candidate's own counts, and so does the position's own key
        (``written_names.written_keys``)."""
        owner, unit, position = (candidate["owner_run_id"], candidate["unit_no"],
                                 candidate["position"])
        writer = self._writer
        if writer.get_row("artifact", candidate["proposal_ref"]) is None:
            return None
        proposal = writer.read_logical(candidate["proposal_ref"], "proposal_snapshot")
        if not isinstance(proposal, ProposalV2):
            return None
        for slot, choice in enumerate(proposal.anchors):
            if kept_as_written(choice):
                mention = cast(UnresolvedChoiceV1, choice)
                held = tuple(sorted({other for other in mention.candidates
                                     if isinstance(other, str)}))
                if key in written_keys(owner, unit, position, slot, held):
                    return frozenset(held) - {USER}, written_name(mention.mention)
            elif isinstance(choice, ExistingChoiceV1) and key in written_keys(
                    owner, unit, position, slot, (choice.entity_id,)):
                names = [found["name"] for found in txn.pages(EntityNameRows(
                    scope_kind=txn.scope_kind, scope_id=txn.scope_id,
                    entity_id=choice.entity_id))]
                written = sorted(spelled_apart(
                    [proposal.statement, *self._quote_texts(proposal.quote_spans)], names))
                return frozenset({choice.entity_id}), written[0] if written else None
        return None

    def _ambiguous(self, scope: ScopeV1) -> frozenset[str]:
        """The entities the scope's memories tie to the user by ties that share none ("Daniel
        is the user's brother." and "Daniel is the user's colleague." of one entity): two
        people the extraction made one, whose facts no name rule can tell apart."""
        heads = self._heads(scope, [row.memory_id for row in self._memories(scope)])
        ties: dict[str, list[frozenset[str]]] = {}
        for snapshot in heads.values():
            tie = _head_naming(snapshot)
            if tie is not None:
                for entity in _about(snapshot):
                    ties.setdefault(entity, []).append(tie[0])
        return frozenset(entity for entity, found in ties.items()
                         if any(not first & second for first in found for second in found))

    def _forgotten_names(self, scope: ScopeV1, given: Set[tuple[str, str]],
                         found: Set[tuple[str, str]], *, uncertain: bool,
                         within: Within | None = None) -> frozenset[tuple[str, str]]:
        """The ``(entity_id, name)`` pairs whose holders a forget takes by rule:
        a name request's resolved entity's alone (`_scoped`), none when the request's referent
        was ``uncertain`` (several people, or two in one entity; the judge's picks decide
        alone), and a name of an entity two people may share (`_ambiguous`) only where its
        asked tie is told (``within``)."""
        if uncertain and not given:
            return frozenset()
        ambiguous = self._ambiguous(scope)
        # A form of the name in parentheses beside it is the same name ("林晓雨（Lin Xiaoyu）"
        # is "林晓雨" and "Lin Xiaoyu" too): it goes with it.
        return frozenset((entity, form) for entity, name in _scoped(given, found)
                         if entity not in ambiguous or entity in (within or {})
                         for form in name_forms(name))

    def _other_namers(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                      given: Set[tuple[str, str]]) -> list[str]:
        """The targets that only name another entity than the one a name request resolved to
        (``given``): the judge's pick of the coworker's "A person is named Max." for "forget my
        cat's name" is dropped, so neither it nor its name goes."""
        entities = {entity for entity, _ in given}
        if not entities:
            return []
        return [memory_id for memory_id, snapshot in self._heads(scope, list(targets)).items()
                if snapshot.naming and not {entry.entity_id for entry in snapshot.naming}
                & entities and not {snapshot.entity_id, *snapshot.about_entity_ids} & entities]

    def _unnamed_picks(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                       picks: Set[str], given: Set[tuple[str, str]],
                       statements: Sequence[str]) -> list[str]:
        """The judge's ``picks`` among ``targets`` that a request for a name alone does not ask
        for (every statement a name phrase and nothing else, `name_only`): once
        the request resolved to an entity (``given``, `_referent_namers`), each whose statement
        shows none of its names ("The user has a dog." for "忘掉我的狗的名字"; never a Han name
        inside a longer word, `_shows`); for any such request, each saying only that the user
        has someone or something ("The user has a sister." for "forget my sister's husband's
        name"). A pick giving the referent another name stays ("The user's cat is also called
        Bobo.": a naming memory of the entity, or one naming the user's own tie with a naming
        word): a nickname goes with the name. "忘掉我的狗和它的名字" asks for the dog too, so
        every pick stays. A request for a nickname ("忘掉我女儿的小名") drops instead every pick
        only naming or tying the referent by its name, and, once a memory gives someone a
        nickname, every pick that neither gives one nor shows one ("Rowan loves dinosaurs."
        beside "Rowan's nickname is Ollie.")."""
        if statements and any(nickname_request(statement) for statement in statements):
            # A nickname goes, not the name: a pick only naming the referent by its name or
            # tying it ("A person is named 林可欣.", "林可欣 is the user's daughter.") stays, and
            # so does one about them that shows no nickname.
            known = {name for snapshot in self._heads(
                scope, [row.memory_id for row in self._memories(scope)]).values()
                     for _, name in _aliases(snapshot)}
            return [memory_id for memory_id in picks if memory_id in targets
                    and _ALIAS_FORM.search(targets[memory_id].statement) is None and (
                        tied_name(targets[memory_id].statement) is not None
                        or naming_value(targets[memory_id].statement) is not None
                        or (bool(known) and not any(
                            _shows(name, targets[memory_id].statement) for name in known)))]
        if not statements or not all(name_only(statement) for statement in statements):
            return []
        rows = self._memories(scope)
        vocabulary = _vocabulary(row.statement for row in rows)
        names = {name for _, name in given}
        entities = {entity for entity, _ in given}
        tie_words = frozenset(word for word, covered in TIES.items() if covered & {
            tie.rsplit(LINKED, 1)[-1] for statement in statements
            for request in name_request(statement) for tie in request.ties})
        heads = self._heads(scope, [memory_id for memory_id in picks if memory_id in targets])

        def aliases(memory_id: str) -> bool:
            snapshot = heads.get(memory_id)
            return snapshot is not None and (
                any(entry.entity_id in entities for entry in snapshot.naming)
                or (_ALIAS.search(snapshot.statement) is not None
                    and _owned_tie(tie_words, snapshot.statement)))

        return [memory_id for memory_id in picks if memory_id in targets and not aliases(
            memory_id) and (
            _OWNS.fullmatch(targets[memory_id].statement.strip()) is not None or (
                bool(names) and not any(_shows(name, targets[memory_id].statement, vocabulary)
                                        for name in names)))]

    def _name_holders(self, scope: ScopeV1, names: Set[tuple[str, str]],
                      cover: Sequence[QuoteSpanV1] = (),
                      ties: Mapping[str, frozenset[str]] | None = None,
                      skip: Set[str] = frozenset(),
                      within: Within | None = None) -> list[_Candidate]:
        """The scope's readable memories about an entity whose name the forget takes that
        still show it as copied: a memory anchoring the entity of an
        ``(entity_id, name)`` pair of ``names`` whose statement holds the name as whole tokens
        ("李伟 attends a university in Beijing."), or a readable quote outside ``cover`` does
        ("I took Bob to the vet yesterday"; but a single Han character, a token of many Chinese
        words). A forget taking a naming memory takes them too, by rule: the judge may have
        found the memory unrelated, but it still tells the forgotten name. A memory about
        another entity of the same name, or using the word as an ordinary word ("The user
        drinks cola every day." for a dog named 可乐), anchors no such entity and stays."""
        return self._name_readers(scope, names, cover, ties, skip, within)[0]

    def _name_readers(self, scope: ScopeV1, names: Set[tuple[str, str]],
                      cover: Sequence[QuoteSpanV1] = (),
                      ties: Mapping[str, frozenset[str]] | None = None,
                      skip: Set[str] = frozenset(),
                      within: Within | None = None,
                      ) -> tuple[list[_Candidate], list[_Candidate]]:
        """The readable memories showing a name of ``names`` (`_name_holders`'s test), split
        into holders, which go with the name, and bystanders, which the forget shadow's names
        must not hide (`_record_kept`). A memory showing the forgotten name is a holder when it
        anchors that entity, names the user's own tie to it (`_refers`: "The user took the
        user's cat Bob to the vet.", anchored to the user alone), anchors another entity of
        that name and kind whose tie is unknown and that the user has no tie to, or anchors no
        one while no other person or animal bears the name and states the name itself ("The
        user calls Bob every day."); one anchoring another of the user's people, or naming no
        one beside another bearer (the coworker Max beside the ex-husband Max, a place named
        Paris), is none, and one anchoring no one holds it only where a name stands
        (`_named_at`: not "The user's birthday is in May." beside a friend May). It is
        a bystander only when it anchors another entity of another kind or tie (a coworker
        called Max beside the cat Max, "The user's coworker Max has a cat."), or none beside
        another bearer of the name, shows the name in its quotes alone, as a
        word ("The user drinks one bottle of cola every day." beside the dog 可乐), or shows
        it only inside a longer Han word ("The user likes eating 芝麻汤圆 for breakfast."
        beside the cat 芝麻, `_whole`) or inside another person's longer name ("The user is
        a huge fan of Michael Jordan." beside the ex Jordan, `_longer_names`). A capitalized
        Latin name in a Latin text counts only as written ("pepper" on eggs is no dog called
        Pepper). An entity's tie words are ``ties``' (`_tie_words`, read before the forget took
        its targets); ``skip`` names memories not to read (the forget's own targets). The name
        of an entity two people share is held only by a memory quoting nothing but the
        sentences ``within`` gives it."""
        if not names:
            return [], []
        rows = self._memories(scope)
        heads = self._heads(scope, [row.memory_id for row in rows])
        bearers: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                bearers.setdefault(entry.name.casefold(), set()).add(entry.entity_id)
        tie_words = ties or {}
        kind = self._kind
        longer = self._longer_names(scope, heads, names, tie_words)
        vocabulary = _vocabulary(row.statement for row in rows)
        named: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                named.setdefault(entry.entity_id, set()).add(entry.name.casefold())
        titled = _given_titles(heads.values(), names)
        # The user's other people: an entity a memory ties to the user, by a naming tie ("Max
        # is the user's coworker.") or by the user's tie word right before its name ("The
        # user's colleague 志强 is a programmer."). One of them is never the forgotten one.
        tied = {entity for snapshot in heads.values()
                if _head_tie(snapshot) is not None for entity in _about(snapshot)}
        for snapshot in heads.values():
            for entity in {snapshot.entity_id, *snapshot.about_entity_ids} - {USER, ""}:
                if entity not in tied and any(_tied_before(snapshot.statement, name)
                                              for name in named.get(entity, ())):
                    tied.add(entity)

        def another(other: str, entity: str) -> bool:
            """Whether ``other`` is another person or animal than ``entity``: one the user has
            a tie to, or one of another kind (an entity of the same kind whose tie is unknown
            may be the forgotten one drawn twice). The forgotten one's kind may be gone with its
            last naming memory (the confirmation's cascade): then only a tie tells."""
            own = kind(entity)
            return other in tied or (bool(own) and kind(other) != own)

        def twice(other: str, entity: str, name: str) -> bool:
            """Whether ``other`` may be ``entity`` drawn twice: not another (`another`), and
            bearing ``name`` or no name at all ("May moved to Lyon in March." of a second,
            untied May; never "Michael Jordan" beside a forgotten Jordan)."""
            return not another(other, entity) and (
                other not in named or name.casefold() in named[other])

        holders: list[_Candidate] = []
        bystanders: list[_Candidate] = []
        for row in rows:
            snapshot = heads.get(row.memory_id)
            if snapshot is None or row.memory_id in skip:
                continue
            anchored = {snapshot.entity_id, *snapshot.about_entity_ids}
            texts = self._quoted(scope, [span for span in row.quotes if not any(
                span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
                and other.byte_start < span.byte_end for other in cover)])
            shown = [(entity, name) for entity, name in names
                     if _shows(name, row.statement) or any(
                         _shows(name, text) for text in texts
                         if len(token_seq(name)) >= 2 or not own_token(name))]
            if not shown:
                continue
            holder = False
            for entity, name in shown:
                if within and entity in within and not all(
                        _inside(span, within[entity]) for span in row.quotes):
                    continue  # The other person of a shared entity.
                words = tie_words.get(entity, frozenset())
                parts = longer.get((entity, name), ())
                others = anchored - {entity, USER}
                rivals = {other for other in bearers.get(name.casefold(), set()) - {
                    entity, USER} if another(other, entity)}
                if entity in anchored or _refers(words, [row.statement, *texts], name):
                    holder = True
                elif parts and not any(
                        _shows(name, _masked(text, parts)) for text in (row.statement, *(
                            text for text in texts
                            if len(token_seq(name)) >= 2 or not own_token(name)))):
                    # The name shows only as a part of another person's longer name
                    # ("The user is a huge fan of Michael Jordan." beside the ex Jordan).
                    holder = False
                elif _titled_otherwise(name, [row.statement, *texts],
                                       titled.get((entity, name), set())):
                    # The name only after another title is another person's ("The user's
                    # dentist is Dr. Lee." beside the advisor Prof. Lee).
                    holder = False
                elif others:
                    # A same-kind entity drawn twice holds it, the one's tie known or not.
                    holder = any(twice(other, entity, name) for other in others)
                elif rivals:
                    # Another bears the name: a memory naming no one is told from it only by
                    # the forgotten one's anchor or tie ("The user's coworker Max sends the
                    # weekly report." beside the ex-husband Max stays).
                    holder = False
                else:
                    # Anchoring no one, from any conversation, it holds the name where a name
                    # stands ("The user took Bob to the vet."), never where the word is a month,
                    # a place or a thing (`_named_at`: "The user's birthday is in May." beside a
                    # friend May) or inside a longer Han word ("芝麻汤圆", `_whole`).
                    holder = _named_at(name, _masked(row.statement, parts), vocabulary)
                if holder:
                    break
            (holders if holder else bystanders).append(row)
        return holders, bystanders

    def _kind(self, entity: str) -> str | None:
        """The stored type of ``entity`` (its kind), empty once it is erased."""
        writer = self._writer
        with writer.write_scope():
            row = writer.get_row("entity", entity)
        return None if row is None else cast(str, row["entity_type"])

    def _longer_names(
        self, scope: ScopeV1, heads: Mapping[str, MemorySnapshotV2],
        names: Set[tuple[str, str]], ties: Mapping[str, frozenset[str]],
    ) -> dict[tuple[str, str], tuple[str, ...]]:
        """For each ``(entity, name)`` of ``names``, the longer names of other people the scope
        knows that hold ``name`` as one part ("Michael Jordan" beside the ex Jordan): another
        person's of the forgotten one's kind (an unknown kind, erased with its last naming
        memory, tells none apart) that shares no tie word with it (sharing one, the longer name
        is its own: "Jordan Lee" of the ex Jordan). Their memories keep the name, and the
        forget takes no token of it."""
        known: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                if entry.entity_id != USER:
                    known.setdefault(entry.entity_id, set()).add(entry.name)
        found: dict[tuple[str, str], tuple[str, ...]] = {}
        tie_words: dict[str, frozenset[str]] = {}
        for entity, name in names:
            own = self._kind(entity)
            mine = ties.get(entity, frozenset())
            longer: set[str] = set()
            for other, full in ((other, full) for other, named in known.items()
                                if other != entity for full in named
                                if _longer_name(name, full)):
                if own and self._kind(other) != own:
                    continue
                if mine:
                    if not tie_words:
                        tie_words = self._tie_words(scope, list(heads))
                    if mine & tie_words.get(other, frozenset()):
                        continue  # The forgotten one's own longer name.
                longer.add(full)
            if longer:
                found[(entity, name)] = tuple(sorted(longer))
        return found

    def _tie_words(self, scope: ScopeV1, targets: Sequence[str],
                   ) -> dict[str, frozenset[str]]:
        """The words naming each entity's tie to the user (猫, cat, 弟弟, brother; husband for
        the user's sister's husband, a chain's last link) that the ``targets``' naming ties give
        it (`naming_tie`), or the role word of a tie no tie word names ("manager" of "Priya is
        the user's manager.", `tied_name`), read before they are forgotten."""
        ties: dict[str, set[str]] = {}
        words: dict[str, set[str]] = {}
        heads = self._heads(scope, list(targets))
        for memory_id in targets:
            snapshot = heads.get(memory_id)
            parts = None if snapshot is None else _head_tie(snapshot)
            if snapshot is None or parts is None:
                continue
            tie = _head_naming(snapshot)
            for entity in _about(snapshot):
                # A possessive chain's entity is told by its last link ("husband" of "the
                # user's sister's husband"); a role no tie word names, by its own word.
                ties.setdefault(entity, set()).update(
                    found.rsplit(LINKED, 1)[-1] for found in (() if tie is None else tie[0]))
                if tie is None:
                    words.setdefault(entity, set()).add(parts[0].split()[-1])
        return {entity: frozenset({*(word for word, covered in TIES.items()
                                     if covered & ties.get(entity, set())),
                                   *words.get(entity, ())})
                for entity in {*ties, *words}}

    def _sessions(self, scope: ScopeV1, rows: Iterable[_Candidate], session_id: str,
                  ) -> frozenset[str]:
        """The conversation sessions of the Evidence ``rows`` quote, and ``session_id``."""
        found = {session_id}
        writer = self._writer
        with writer.write_scope():
            for evidence_id in {span.evidence_id for row in rows for span in row.quotes}:
                part = _evidence(writer, evidence_id)
                if part is not None and (part["scope_kind"], part["scope_id"]) == (
                        scope.scope_kind, scope.scope_id):
                    found.add(part["session_id"])
        return frozenset(found)

    def _hidden_by(
        self, scope: ScopeV1, forgotten: Sequence[tuple[str, Sequence[str]]], *,
        asked: Set[ContentBindingDigest] = frozenset(), left: Sequence[str] = (),
        seed: str | None = None, skip: Set[str] = frozenset(), gone: Set[str] = frozenset(),
        stamped: bool = False,
    ) -> list[_Candidate]:
        """The current memories outside ``skip`` that the forget shadow a plan adds would hide
        from the list and the interactive Search (`recall_agent.forget_shadowed`, read as
        `_shadowed` reads a memory): the shadow of the ``forgotten`` statements and keywords,
        a statement naming an ``asked`` value beside another giving only the asked names as
        ``ForgetOwner._shadow`` does, of the names the rewordings leave out (``left``, a
        place's by what names it, `named_part`) and of the ``seed``. As Search reads it, a
        name `NAME_KEEP_MEMORIES` memories the plan leaves (all but ``gone``) still hold hides
        none (`recall_agent.surviving_names`). Once the forgets have ``stamped`` the shadow,
        only a name or topic keyword the scope's shadow holds hides anything, and a topic
        keyword, as Search reads it (``ForgetShadow.topic_seen``), only a memory stored after
        the forget that stamped it last read the scope. A forget reports them, so none goes
        from view silently, and never one that Search still shows."""
        terms = ForgetShadowTerms()
        writer = self._writer
        for statement, keywords in forgotten:
            found = shadow_terms(statement, keywords)
            if asked:
                own = {name for name in found.names
                       if writer.bind_content(SHADOW_PURPOSE, name) in asked}
                if own and own != set(found.names):
                    found = ForgetShadowTerms(frozenset(own), found.topics)
            terms = terms | found
        for form in left:
            terms = terms | shadow_terms(f"the name {named_part(form)}")
        if seed is not None:
            terms = terms | shadow_terms(seed)
        shadow = ForgetShadow.of(terms)
        if not shadow:
            return []
        rows = self._memories(scope)
        # Read by its statement and keywords: its quotes are the forget's to cut, and a part
        # it withholds shows nothing afterwards. A Han run counts only within a forgotten one,
        # never as a piece of a longer word ("芝麻" of "芝麻汤圆" beside a cat named 芝麻).
        forgotten_runs = {run for statement, _ in forgotten
                          for run in _HAN_RUN.findall(statement)} | {
            run for form in left for run in _HAN_RUN.findall(form)}

        def read(row: _Candidate) -> frozenset[str]:
            text = " ".join((row.statement, *row.keywords))
            runs = _HAN_RUN.findall(text)
            return frozenset(term for term in sparse_terms(text) if term.isascii() or any(
                term in run and run in other for run in runs for other in forgotten_runs))

        held = {row.memory_id: read(row) for row in rows}
        shadow = shadow.without_names(surviving_names(shadow, (
            terms_ for memory_id, terms_ in held.items() if memory_id not in gone)))
        created: dict[str, int] = {}
        if stamped:
            names, seen = self._stamps(scope, shadow.names, shadow.topics)
            shadow = replace(shadow, names=names, topics=tuple(seen), topic_seen=seen)
            if not shadow:
                return []
            with writer.write_scope():
                created = {row.memory_id: cast(int, item["created_at"]) for row in rows
                           if (item := writer.get_row("item", row.memory_id)) is not None}
        return [row for row in rows if row.memory_id not in skip
                and forget_shadowed(held[row.memory_id], None, True, shadow,
                                    stored=created.get(row.memory_id))]

    def _stamps(self, scope: ScopeV1, names: Iterable[str], topics: Iterable[frozenset[str]],
                ) -> tuple[frozenset[str], dict[frozenset[str], int]]:
        """Of ``names`` and ``topics`` (plain terms), those the scope's forget shadow holds,
        each topic with when a forget last stamped it (``ForgetShadow.topic_seen``)."""
        writer = self._writer
        with writer.write_scope():
            stored = writer.get_control(f"forget_shadow:{scope.scope_id}")
        shadow = None if stored is None else ForgetShadowV1.model_validate(stored["value"])
        if shadow is None:
            return frozenset(), {}
        held = set(shadow.names)
        times = {tuple(topic): when for topic, when in zip(
            shadow.topics, shadow.topic_times, strict=True)} if shadow.topic_times else {}
        return frozenset(name for name in names
                         if writer.bind_content(SHADOW_PURPOSE, name) in held), {
            topic: times[key] for topic in topics
            if (key := tuple(sorted({writer.bind_content(SHADOW_PURPOSE, term)
                                     for term in topic}))) in times}

    def _asked_digests(
        self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
        bundled: Set[str], spans: Sequence[QuoteSpanV1],
        affected: Sequence[ForgetStatementAffectedV1], *, taken: Set[str],
    ) -> tuple[frozenset[ContentBindingDigest], frozenset[ContentBindingDigest]]:
        """The keyed digests (``ASKED_VALUE_PURPOSE``) of the values the user's words name of
        what a plan takes (`forget_left.request_values`): of its targets' statements, its
        sentences and the memories it removes, and, for a request asking where the user
        lived, where or which, or for a former thing by its kind, of what they give as their
        own value (a statement whole, or its parts that give a value as replaced or ended),
        less what a memory the plan keeps (outside ``taken``) gives too; and those
        (``FACT_NAME_PURPOSE``, ``FACT_VERB_PURPOSE``) of the names and the verb of a fact the
        words state of the user by its verb and names alone (`forget_left.fact_names`,
        `fact_verbs`, `bare_fact`). Its confirmation checks that no read shows one
        (`_left_named`); the record holds no word of them."""
        own = [row.statement for memory_id, row in targets.items() if memory_id not in bundled]
        bundles = [row.statement for memory_id, row in targets.items() if memory_id in bundled]
        sentences = [text for text in self._quote_texts(list(spans)) if text]
        removed = [row.statement for row in affected if row.effect == "forgotten" and row.statement]
        others = [row.statement for row in affected if row.effect != "forgotten" and row.statement]
        owned = [*(part for text in (*own, *removed) for part in (_old_parts(text) or [text])),
                 *(part for text in (*bundles, *sentences, *others) for part in _old_parts(text))]
        # The scope's memories are listed only for a request whose values they decide.
        current = self._memories(scope) if reads_kept(statement) else []
        took = [*own, *bundles, *removed, *sentences]
        values = request_values(
            statement, took, statements=owned,
            kept=[row.statement for row in current if row.memory_id not in taken],
            addresses=[row.statement for row in current])
        writer = self._writer
        bare = bare_fact(statement)
        return frozenset(writer.bind_content(ASKED_VALUE_PURPOSE, value_key(value))
                         for value in values), frozenset({
            *(writer.bind_content(FACT_NAME_PURPOSE, value_key(name))
              for name in (fact_names(statement, took) if bare else ())),
            *(writer.bind_content(FACT_VERB_PURPOSE, verb)
              for verb in (fact_verbs(statement) if bare else ()))})

    def _asked_shadow(self, statement: str, statements: Sequence[str],
                      ) -> frozenset[ContentBindingDigest]:
        """The keyed digests (``SHADOW_PURPOSE``) of the shadow names of the values the request
        asks of ``statements`` (the targets) that name another value too (`asked_sources`):
        the forget shadow keeps the value the user kept out (``ForgetOwner._shadow``)."""
        asked = {run for source in asked_sources(statement, statements)[1:]
                 for run in [source] if source not in statements}
        if not asked:
            return frozenset()
        names = {name for value in asked for name in shadow_terms(f"the name {value}").names}
        writer = self._writer
        return frozenset(writer.bind_content(SHADOW_PURPOSE, name) for name in names)

    def _value_token_spans(self, scope: ScopeV1, values: Sequence[str]) -> list[QuoteSpanV1]:
        """The occurrences of what a reworded target leaves out in the scope's readable
        sentences, its bytes alone, but a name some memory gives: "青柠科技"
        of "我上周离开了青柠科技，去了蓝鲸数据" beside "The user works at 青柠科技."
        reworded to "The user works at a company.", as the target's forget whole would have
        withheld it. A Latin value
        matches as whole words in any case; a Han one of two characters or more, never inside
        a longer Han word (`_whole`); a number or code whole or by one of its forms
        (`code_forms`), never as a piece of a longer one ("020 7946 0471" for "0471")."""
        rows = self._memories(scope)
        # A person's or an animal's name goes by the name rules, from its own entity's
        # sentences alone (`_name_token_spans`): another may bear it ("志强" the colleague).
        # A company's or a place's goes wherever it stands, a naming memory or none.
        heads = self._heads(scope, [row.memory_id for row in rows])
        writer = self._writer
        with writer.write_scope():
            kinds = {entry.entity_id: str(entity["entity_type"]).casefold()
                     for snapshot in heads.values() for entry in snapshot.naming
                     if (entity := writer.get_row("entity", entry.entity_id)) is not None}
        named = {name_norm(entry.name) for snapshot in heads.values()
                 for entry in snapshot.naming
                 if kinds.get(entry.entity_id, "person") in _BEARERS
                 or kinds.get(entry.entity_id, "") in TIES}
        wanted = [value for value in dict.fromkeys(values)
                  if value.strip() and not (len(value) < 2 and _han(value))
                  and name_norm(value) not in named]
        if not wanted:
            return []
        vocabulary = _vocabulary(row.statement for row in rows)
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                           scope_id=scope.scope_id))
                     if row["state"] == "active"]
        found: list[QuoteSpanV1] = []
        for part in parts:
            for sentence, text in self._readable(part):
                ranges: list[tuple[int, int]] = []
                for value in wanted:
                    # A number, code or plate goes whole, or as one of its forms ("浙A3K728"
                    # for "3K728", "900 123" of "07700 900 123", `code_forms`), never as a
                    # piece of a longer one: a phone number ending with a forgotten code, a
                    # date, a parking spot "B4471" tell other facts.
                    if is_code(value):
                        ranges += code_spans(value, text)
                        continue
                    # A capitalized Latin value matches as written: "Apple", not "apple pie".
                    pattern = re.compile(
                        rf"(?<![0-9A-Za-z_-]){re.escape(value)}(?![0-9A-Za-z_-])"
                    ) if value[:1].isupper() else value_pattern(value)
                    ranges += [match.span() for match in pattern.finditer(text) if not (
                        _han(value) and not _whole(value, text, match.start(), match.end(),
                                                   vocabulary))]
                for start, end in dict.fromkeys(ranges):
                    first = sentence.byte_start + len(text[:start].encode("utf-8"))
                    found.append(sentence.model_copy(update={
                        "byte_start": first, "byte_end": first + len(
                            text[start:end].encode("utf-8"))}))
        return found

    def _name_token_spans(
        self, scope: ScopeV1, targets: Sequence[str], names: Set[tuple[str, str]],
        sessions: Set[str], within: Within | None = None,
    ) -> list[QuoteSpanV1]:
        """The occurrences of a forgotten name in the scope's readable sentences, the name's
        bytes alone, for the forget to withhold with its targets: "bob" of
        "我昨天带bob去看兽医了，", "Bob" of "I took Bob to the vet yesterday", whatever memory
        quotes the sentence, so the rest stays readable and found and the name does not.

        Only a name exactly one known entity bears (``names``' pairs: no user's name; the
        naming annotations of the scope's memories and of the ``targets`` give the others, and
        so does a memory saying the name of another entity it is about) is withheld, never a
        single Han character. A Latin name matches as whole words, in any
        case in a Han text and as written or capitalized in a Latin one, so "Bobby" is no
        "Bob". A Han name, which may be an ordinary word too (a dog named 可乐 and "我每天都要
        喝一瓶可乐"), is withheld only in a sentence of the forget's own ``sessions`` (those
        the targets quote and the request's) or one that also names the user's own tie to the
        entity (`_refers`: 我的猫, my cat, 我弟弟, from what the targets say of it), and never
        inside a longer Han word ("我早餐喜欢吃芝麻汤圆" beside a cat named 芝麻, `_whole`) or
        another person's longer name ("Michael Jordan" beside the ex Jordan, `_longer_names`)."""
        if not names:
            return []
        rows = self._memories(scope)
        heads = self._heads(scope, [*{row.memory_id for row in rows}, *targets])
        bearers: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in snapshot.naming:
                bearers.setdefault(entry.name.casefold(), set()).add(entry.entity_id)
        ties = self._tie_words(scope, targets)
        # Never a part of another person's longer name ("Michael Jordan" beside the ex Jordan).
        longer = self._longer_names(scope, heads, names, ties)
        # Another entity a memory says the name of is a bearer too, named or not ("The user's
        # coworker Max has a cat." beside the cat Max, `_name_readers`' bystanders).
        for row in self._name_readers(scope, names, ties=ties)[1]:
            snapshot = heads.get(row.memory_id)
            if snapshot is None:
                continue
            for entity, name in names:
                if _shows(name, _masked(row.statement, longer.get((entity, name), ()))):
                    bearers.setdefault(name.casefold(), set()).update(
                        {snapshot.entity_id, *snapshot.about_entity_ids} - {entity, USER})
        scoped = within or {}
        wanted: list[tuple[str, str, frozenset[str]]] = []
        for entity, name in sorted(names):
            tokens = token_seq(name)
            if (entity == USER or not tokens or bearers.get(name.casefold(), {entity}) | {
                    entity} != {entity} or (len(tokens) == 1 and own_token(tokens[0]))):
                continue
            wanted.append((entity, name, ties.get(entity, frozenset())))
        if not wanted:
            return []
        vocabulary = _vocabulary(snapshot.statement for snapshot in heads.values())
        # What each entity's own memories quote: there its name goes wherever it shows.
        quoted_by: dict[str, list[QuoteSpanV1]] = {}
        listed = {row.memory_id for row in rows}
        for row in (*rows, *self._rows(scope, [memory_id for memory_id in targets
                                               if memory_id not in listed])):
            snapshot = heads.get(row.memory_id)
            if snapshot is None:
                continue
            for entity in {snapshot.entity_id, *snapshot.about_entity_ids,
                           *(entry.entity_id for entry in snapshot.naming)}:
                quoted_by.setdefault(entity, []).extend(row.quotes)
        # The titles each entity's own memories give its name: the name after another title
        # is another person's ("Dr. Lee" beside "Prof. Lee", `_given_titles`).
        titled = _given_titles(heads.values(), [(entity, name) for entity, name, _ in wanted])
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                           scope_id=scope.scope_id))
                     if row["state"] == "active"]
        found: list[QuoteSpanV1] = []
        for part in parts:
            for sentence, text in self._readable(part):
                han = _mostly_own(text)
                for entity, name, words in wanted:
                    if entity in scoped and not _inside(sentence, scoped[entity]):
                        continue  # The other person of a shared entity.
                    # What the one's own memories quote loses the name wherever it shows;
                    # elsewhere a Latin name goes by the one's tie beside it or where a name
                    # stands ("I took Bob to the vet", never "in May", `_named_at`).
                    quoted = [span for span in quoted_by.get(entity, ())
                              if span.evidence_id == sentence.evidence_id
                              and span.byte_start < sentence.byte_end
                              and sentence.byte_start < span.byte_end]
                    placed = _refers(words, [text], name)
                    if any(own_token(token) for token in token_seq(name)):
                        if not quoted and not placed and part["session_id"] not in sessions:
                            continue
                        placed = True
                        pattern = re.compile(re.escape(name))
                    else:
                        body = r"\s+".join(re.escape(word) for word in name.split())
                        forms = {name, " ".join(word[:1].upper() + word[1:]
                                                for word in name.split())}
                        pattern = re.compile(
                            rf"(?<![0-9A-Za-z])(?:{body})(?![0-9A-Za-z])",
                            re.IGNORECASE) if han else re.compile(
                            rf"(?<![0-9A-Za-z])(?:{'|'.join(map(re.escape, forms))})"
                            r"(?![0-9A-Za-z])")
                    for match in pattern.finditer(_masked(text, longer.get(
                            (entity, name), ()))):
                        if _han(name) and not _whole(name, text, match.start(), match.end(),
                                                     vocabulary):
                            continue  # A piece of a longer Han word ("芝麻汤圆"), no name.
                        titles = titled.get((entity, name), set())
                        if titles and (title := title_before(text, match.start())) and (
                                title not in titles):
                            continue  # After another title: "Dr. Lee" beside "Prof. Lee".
                        start = sentence.byte_start + len(text[:match.start()].encode("utf-8"))
                        stop = start + len(match.group().encode("utf-8"))
                        if not placed and not any(
                                span.byte_start <= start and stop <= span.byte_end
                                for span in quoted) and (
                                _dated(name, text, match.start(), match.end())):
                            continue  # A month or a weekday ("in May"), no name.
                        # Another form of the name in parentheses right after it goes too
                        # ("林晓雨（Lin Xiaoyu）", "Li Wei (李伟)"); one in the same script is
                        # no form of it ("李伟（我弟弟）", "Bob (Berlin)").
                        form = PARENTHESIZED_FORM.match(text, match.end())
                        end = match.end() if form is None or not other_script(
                            match.group(), form.group().strip()[1:-1]) else form.end()
                        first = sentence.byte_start + len(text[:match.start()].encode("utf-8"))
                        found.append(sentence.model_copy(update={
                            "byte_start": first,
                            "byte_end": first + len(text[match.start():end].encode("utf-8"))}))
            # A message telling the name may give the one named another, by a pronoun: "我们都
            # 叫她兰兰奶奶", "we call her Granny Lan". That name goes with it.
            if any(span.evidence_id == part["object_id"] for span in found):
                for sentence, text in self._readable(part):
                    for match in _CALLED.finditer(text):
                        group = "han" if match["han"] is not None else "latin"
                        first = sentence.byte_start + len(
                            text[:match.start(group)].encode("utf-8"))
                        found.append(sentence.model_copy(update={
                            "byte_start": first,
                            "byte_end": first + len(match[group].encode("utf-8"))}))
        return found

    def _bare_residue(
        self, scope: ScopeV1, current: Sequence[_Candidate], named: Set[str],
        gone: Sequence[str], spans: Sequence[QuoteSpanV1], requests: Sequence[str],
    ) -> list[_Candidate]:
        """The bare naming memories outside ``named`` (one naming its single non-user entity
        and anchoring nothing else) every quote of which lies in what the plan withholds
        (``spans``) or a memory of ``gone`` quotes: the cascade takes them as the forgotten
        fact's residue (`_leftovers`' second kind), unless another memory outside ``named`` is
        about the entity and its name is no part of what ``gone`` states or ``requests`` ask,
        or no forgotten statement shows it (`bare_name_stays`)."""
        cover: dict[str, list[tuple[int, int]]] = {}
        for span in (*spans, *(span for row in self._rows(scope, list(gone))
                               for span in row.quotes)):
            cover.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        every = self._heads(scope, [row.memory_id for row in current])
        heads = {memory_id: snapshot for memory_id, snapshot in every.items()
                 if memory_id not in named}
        bare = {memory_id for memory_id, snapshot in heads.items() if naming_only(snapshot)}
        about = _told(snapshot for memory_id, snapshot in heads.items() if memory_id not in bare)
        names = {entry.name for snapshot in every.values() for entry in snapshot.naming}
        facts: list[ForgottenFact] = [
            *((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
              for snapshot in self._heads(scope, list(gone)).values()),
            *self._tombstone_facts(scope)]
        tied = names_tied((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
                          for snapshot in every.values())
        return [row for row in current if row.memory_id in bare and row.quotes
                and not bare_name_stays(heads[row.memory_id], requests, names, facts, tied,
                                        told=heads[row.memory_id].entity_id in about) and all(
            _covered(span.byte_start, span.byte_end, cover.get(span.evidence_id, []))
            for span in row.quotes)]

    def _heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, MemorySnapshotV2]:
        """Each memory's head snapshot."""
        writer = self._writer
        found: dict[str, MemorySnapshotV2] = {}
        with writer.write_scope():
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                if item is None or (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is not None:
                    found[memory_id] = MemorySnapshotV2.model_validate(head["snapshot"])
        return found

    def _restating_survivors(
        self, scope: ScopeV1, current: Sequence[_Candidate], named: Set[str],
        held: Sequence[QuoteSpanV1], stones_of: Sequence[str], words: Sequence[str],
    ) -> list[_Candidate]:
        """The memories outside ``named`` the confirmation's cascade may take as still
        restating what is forgotten (`_leftovers`' third kind: a memory privacy compensation
        requotes whose statement still restates a forgotten statement), for the prepare to name: a
        current memory privacy compensation may requote (a quote of it meets ``held``, what the plan
        withholds and the quotes of the memories forgotten beside it, or it carries a keyword
        the forget drops, ``forgotten_keywords``) whose statement restates a tombstoned
        statement (one of ``stones_of``'s, or the user's ``words``). A quote the plan leaves
        readable loses no byte, so its memory is not requoted and stays as it is ("Tom is the
        user's younger brother." on "My younger brother Tom" beside a forgotten "goes to
        college in Boston"; "The user's son is named Leo." on "My son Leo" beside a forgotten
        "at Willowbrook Primary")."""
        forgotten = list(dict.fromkeys([
            *(row.statement for row in self._rows(scope, list(stones_of))), *words]))
        stones = [(statement, terms) for statement in forgotten
                  if len(terms := content_terms(statement)) >= CHAT_SCAN_SHARED]
        return [row for row in current
                if row.memory_id not in named
                and (any(span.evidence_id == other.evidence_id
                         and span.byte_start < other.byte_end
                         and other.byte_start < span.byte_end
                         for span in row.quotes for other in held)
                     or forgotten_keywords(row.statement, row.keywords, forgotten,
                                           self._quote_texts(row.quotes)))
                and any(_restates(row.statement, [terms]) and support_words(
                    row.statement) & _said(statement, row.statement,
                                           modifier=self._modifier(words))
                        and not (names_another(statement, row.statement) and not all(
                            text.isascii() for text in self._quote_texts(row.quotes)))
                        for statement, terms in stones)]

    def _clause_roles(
        self, statement: str, picked: Mapping[int, _Candidate], sender: Send,
    ) -> tuple[dict[int, list[str]], int]:
        """The judge's role for each clause of the picked memories that split into clauses
        (`forget_match.clauses`), in one pick of at most ``MAX_FORGET_CANDIDATES`` clauses,
        by memory, and the calls; a memory of one clause is left out."""
        pieces: list[tuple[int, str]] = []
        for index, row in picked.items():
            parts = clauses(row.statement)
            if len(parts) > 1 and len(pieces) + len(parts) <= MAX_FORGET_CANDIDATES:
                pieces += [(index, part) for part in parts]
        if not pieces:
            return {}, 0
        pick = pick_targets(statement, [text for _, text in pieces], sender, rounds=_rounds,
                            minimal=False)
        roles: dict[int, list[str]] = {}
        for (index, _), role in zip(pieces, pick.roles, strict=True):
            roles.setdefault(index, []).append(role)
        return roles, pick.calls

    def _chat_seeds(
        self, statements: Sequence[str], phrases: Sequence[_Phrase],
        asked: Mapping[int, Mapping[int, _Candidate]], sender: Send,
    ) -> tuple[dict[str, ForgetSeedV1], int]:
        """The in-chat forget's bundled targets' tombstones, and the calls.

        Every memory a request picked is judged by clauses against every request of the
        Add, as one Add may ask to forget two facts one memory bundles ("forget that I play
        tennis, and that I am learning Japanese"). A memory is bundled, and tombstoned by a
        request's words, only when its clauses state that request alone and one clause is
        ``unrelated`` to every request; otherwise its own statement is tombstoned.
        """
        rows = {row.memory_id: row for picked in asked.values() for row in picked.values()}
        if not rows:
            return {}, 0
        indexed = dict(enumerate(rows.values()))
        calls = 0
        stating: dict[int, set[int]] = {}
        other: dict[int, list[bool]] = {}
        for position, statement in enumerate(statements):
            roles, more = self._clause_roles(statement, indexed, sender)
            calls += more
            for index, found in roles.items():
                if any(role in _PARTS for role in found):
                    stating.setdefault(index, set()).add(position)
                unrelated = [role == "unrelated" for role in found]
                other[index] = ([a and b for a, b in zip(other[index], unrelated, strict=True)]
                                if index in other else unrelated)
        seeds: dict[str, ForgetSeedV1] = {}
        for index, positions in stating.items():
            if len(positions) != 1 or not any(other.get(index, [])):
                continue
            (position,) = positions
            seed = self._bundle_seed(statements[position], phrases[position])
            if seed is not None:
                seeds[indexed[index].memory_id] = seed
        return seeds, calls

    def _phrase(self, statement: str) -> tuple[_Phrase | None, int]:
        """The statement's vector in the workspace's active space and the embedding calls
        made (none without an embedder)."""
        phrases, calls = self._phrases([statement])
        return (phrases[0] if phrases else None), calls

    def _phrases(self, statements: Sequence[str]) -> tuple[list[_Phrase], int]:
        """The statements' vectors in the workspace's active space, by one embedding call, and
        the calls made (none, and no vectors, without an embedder or a statement)."""
        if self._embedder is None or not statements:
            return [], 0
        space, vectors = workspace_embedding(self._writer, self._embedder, statements)
        return [_Phrase(unit_vector(raw), raw, space) for raw in vectors], 1

    @staticmethod
    def _bundle_seed(statement: str, phrase: _Phrase | None) -> ForgetSeedV1 | None:
        """A bundled target's tombstone: the user's words of the fact and their
        vector; None, so the bundle's own statement is tombstoned, without a vector or for
        words that are no canonical statement."""
        if phrase is None:
            return None
        try:
            text = canonical_statement(asked_part(statement))
        except ValueError:
            return None
        return ForgetSeedV1(statement=text, embedding=list(phrase.raw),
                            embedding_space=phrase.space)

    @staticmethod
    def _nearest(rows: Sequence[_Candidate], phrase: _Phrase,
                 floor: float = DENSE_FLOOR) -> list[_Candidate]:
        """The memories at ``floor`` or more to the statement's vector, nearest first."""
        scored = [(cosine(phrase.vector, unit_vector(row.vector)), row) for row in rows
                  if row.vector and row.space == phrase.space]
        return [row for score, row in sorted(scored, key=lambda entry: -entry[0])
                if score >= floor]

    def _hits(self, scope: ScopeV1, user_id: str, query: str, top_k: int) -> list[str]:
        """The ids a statement's own Search returns, in rank order (bench ranking)."""
        search = self._search
        if search is None:
            raise QuoteMemError("service_unhealthy", "Forget by statement has no Search")
        delivery = _Delivery(SEARCH_SECONDS)
        search(SearchRequest(query=query, user_id=user_id, top_k=top_k), delivery)
        if delivery.result is None or any(hit.scope_id != scope.scope_id
                                          for hit in delivery.result.hits):
            raise QuoteMemError("service_unhealthy", "The statement's Search answered no result")
        return [hit.id for hit in delivery.result.hits]

    def _matched(
        self, scope: ScopeV1, hit_ids: Sequence[str], phrase: _Phrase | None,
        current: Sequence[_Candidate], *, after: int | None = None,
    ) -> tuple[list[_Candidate], int, int]:
        """A complete forget's memory candidates for one request, the prepare's and the
        in-chat forget's alike: the current memory hits of its Search that do
        not record a forget request, then the current memories nearest its vector
        (``CANDIDATE_FLOOR``, ``DENSE_MEMORIES`` places) that Search did not return,
        ``MAX_FORGET_CANDIDATES`` in all; with ``after``, only memories a transaction after
        that commit changed. Also the scope's ``erase_epoch`` and the commit read.

        The floor is lower than the sentences': a restatement in other words or another
        language lies at 0.59-0.73 to the user's words in the agent mode's embedding space,
        an unrelated memory of the same user at 0.27-0.51; the judge decides, and the
        confusable-target veto still removes another subject or the opposite claim.
        """
        read_seq = self._commit_seq()
        rows, erase_epoch = self._candidates(scope, hit_ids, limit=False)
        changed = None if after is None else {
            row.memory_id for row in self._memories(scope, after=after)}
        rows = [row for row in rows if (changed is None or row.memory_id in changed)
                and not self._records_request(scope, row.quotes, complete=True)]
        dense: list[_Candidate] = []
        if phrase is not None:
            known = {row.memory_id for row in rows}
            dense = [row for row in self._nearest(current, phrase, CANDIDATE_FLOOR)
                     if row.memory_id not in known
                     and (changed is None or row.memory_id in changed)
                     and not self._records_request(scope, row.quotes, complete=True)
                     ][:DENSE_MEMORIES]
        return [*rows[:MAX_FORGET_CANDIDATES - len(dense)], *dense], erase_epoch, read_seq

    def _pick_sender(self) -> Send:
        """The sender of a forget's picks: a complete forget's (the prepare and the in-chat
        forget alike) without model reasoning where the provider takes it,
        ``AGENT_PICK_TIMEOUT_MS`` and hedged after ``AGENT_PICK_HEDGE_SECONDS``;
        any other forget's at the judge binding's own effort."""
        if not self._complete():
            return self._sender()
        # The effort stays bound (an endpoint that drops ``thinking`` reads it); the
        # adapter sends ``thinking`` in its place.
        binding = self._judge_binding().model_copy(
            update={"reasoning_effort": CHAT_FORGET_REASONING_EFFORT})
        thinking = binding.provider == "openai"
        return forget_pick_sender(cast(StructuredInferenceProvider, self._provider), binding,
                                  self._writer.bind_content, thinking=thinking,
                                  timeout_ms=AGENT_PICK_TIMEOUT_MS,
                                  hedge_seconds=AGENT_PICK_HEDGE_SECONDS)

    # Both paths of one request ------------------------------------------
    def _handled_key(self, scope: ScopeV1, session_id: str, statement: str) -> str:
        """The keyed digest naming one request of one session in ``forget_handled:{s}``: its
        words without case, punctuation or pointing words (`forget_match.probe`), and without
        the asking words a plugin's forget by statement may still carry ("请忘掉我的猫的名字",
        "forget my cat's name"): what the Add's in-chat forget reads of the same turn
        ("我的猫的名字", "my cat's name", `forget_requests.requested`), so both paths name it
        alike.

        Order and uniqueness: the key is the scope, the session and the words, with each run
        of symbols (`_symbol_runs`: a character that is no letter, digit, combining mark,
        underscore or space and no sentence mark) attached at its place, after the token it
        follows or before the first one. Two requests told apart only by a symbol or its
        place are two requests. A request with no symbol keeps, byte for byte, the
        words-only key the records of 0.3.x have.

        The handled record (``forget_handled:{s}``) is read and written only under a
        request's own exact key, never under another: a record this version writes for
        words without a symbol never answers a request with one. A record 0.3.x wrote for a
        request with a symbol (whose words it read without the symbol) is not found by that
        request after the upgrade, so it runs once more and forgets nothing new; the same
        words without the symbol, in the same session, still find that record, as on 0.3.x,
        and read only what changed after it, so they forget nothing taught before it. The
        same key names the request's
        running operation (`ErasureGate.operation`); an in-chat request ending in a symbol
        is also joined there as the released plugins send it (`chat_forget`)."""
        asked = requested(statement, complete=True)
        words = probe(asked[0] if len(asked) == 1 else statement)
        named: dict[str, object] = {"scope": scope.scope_id, "session": session_id,
                                    "words": _words(words)}
        if runs := _symbol_runs(words):
            named["symbols"] = [[place, run] for place, run in runs]
        return self._writer.bind_content(HANDLED_PURPOSE, named)

    def _asked_key(self, scope: ScopeV1, asked: _Asked) -> str:
        """The keyed digest of one prepared plan of a forget by statement: its session, its
        ``request_id`` and its plan binding. A confirmation finds only the request its own
        plan was prepared for: never another session's, never other words prepared under the
        same ``request_id``."""
        session_id, request_id, binding = asked
        return self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "session": session_id, "request": request_id,
            "plan": binding})

    def _alias_key(self, scope: ScopeV1, asked: str) -> str:
        """The ``request`` of the alias entry that leads an earlier plan's digest (``asked``)
        to its request (`_record_handled`)."""
        return self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "plan_of": asked})

    def _handled_entries(self, scope: ScopeV1) -> list[ForgetHandledEntryV1]:
        stored = self._writer.get_control(f"forget_handled:{scope.scope_id}")
        return [] if stored is None else list(
            ForgetHandledV1.model_validate(stored["value"]).entries)

    def _entry(self, scope: ScopeV1, *, key: str | None = None,
               asked: _Asked | None = None) -> ForgetHandledEntryV1 | None:
        """The handled record of a request, by its words' key or by any plan prepared for it
        (``asked``: the latest one's digest is the entry's ``asked``, an earlier one's leads to
        it through its alias entry)."""
        entries = self._handled_entries(scope)
        if asked is not None:
            wanted = self._asked_key(scope, asked)
            alias = self._alias_key(scope, wanted)
            found = next((entry for entry in reversed(entries)
                          if entry.asked == wanted or entry.request == alias), None)
            if found is None:
                return None
            key = found.request if found.request != alias else found.asked
        return next((entry for entry in reversed(entries) if entry.request == key), None)

    def _earlier(self, scope: ScopeV1, key: str | None = None, *,
                 asked: _Asked | None = None) -> ForgetStatementEarlierV1 | None:
        """What both paths did for a request, as a response reports it (complete only)."""
        if not self._complete():
            return None
        entry = self._entry(scope, key=key, asked=asked)
        return None if entry is None else ForgetStatementEarlierV1(
            statement=entry.statement, in_chat=entry.in_chat, forgotten=entry.forgotten,
            withheld=entry.withheld, at=entry.at)

    def earlier(self, scope: ScopeV1,
                request: MemoryForgetStatementRequestV1) -> ForgetStatementEarlierV1 | None:
        """Both paths' record of the request a confirmation's plan was prepared for
        (``agent`` mode)."""
        return self._earlier(scope, asked=_asked_of(request))

    def _record_handled(
        self, scope: ScopeV1, key: str, *, statement_seq: int | None = None,
        chat_seq: int | None = None, statement: HandledStatement | None = None,
        in_chat: HandledInChat | None = None, asked: _Asked | None = None,
        forgotten: int = 0,
        withheld: int = 0,
    ) -> None:
        """Record what a path did for one request (complete forgets only): a prepare's or a
        confirmation's result and the commit it read, an in-chat forget's forgets."""
        if not self._complete():
            return
        writer = self._writer
        control_key = f"forget_handled:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(control_key)
            entries = [] if stored is None else list(
                ForgetHandledV1.model_validate(stored["value"]).entries)
            found = next((row for row in entries if row.request == key), None)
            now = self._clock()
            update: dict[str, object] = {
                "at": now, "forgotten": (0 if found is None else found.forgotten) + forgotten,
                "withheld": (0 if found is None else found.withheld) + withheld}
            if found is not None and found.statement == "forgotten" and statement != "forgotten":
                # A forgotten request stays forgotten, at its confirmation's time;
                # a later prepare finding nothing more says nothing new.
                update["at"], statement = found.at, None
            if found is not None and found.in_chat == "forgotten":
                in_chat = None
            for field_name, value in (("statement", statement), ("in_chat", in_chat),
                                      ("statement_seq", statement_seq),
                                      ("chat_seq", chat_seq)):
                if value is not None:
                    update[field_name] = value
            aliases: list[ForgetHandledEntryV1] = []
            if asked is not None:
                digest = self._asked_key(scope, asked)
                update["asked"] = digest
                if found is not None and found.asked is not None and found.asked != digest:
                    # Each plan the request was prepared under still finds it: the earlier
                    # plan's digest becomes an alias entry naming the request in ``asked``,
                    # a shape the released record already reads (no new field).
                    aliases.append(ForgetHandledEntryV1.model_validate({
                        "request": self._alias_key(scope, found.asked), "asked": key,
                        "at": now}))
            row = (ForgetHandledEntryV1.model_validate({"request": key, **update})
                   if found is None else found.model_copy(update=update))
            replaced = {row.request, *(alias.request for alias in aliases)}
            kept = [other for other in entries if other.request not in replaced]
            # At most `MAX_HANDLED_ASKED` plans find one request: its latest and the newest
            # alias entries leading to it.
            linked = [*(other for other in kept if other.asked == key and other.request != key),
                      *aliases]
            dropped = {other.request for other in linked[:-(MAX_HANDLED_ASKED - 1)]}
            kept = [other for other in kept if other.request not in dropped]
            aliases = [alias for alias in aliases if alias.request not in dropped]
            value = ForgetHandledV1(entries=[*kept, *aliases, row][-MAX_FORGET_HANDLED:])
            control = writer.materialize_control(
                control_key, value.model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, now)
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)

    def _created_by(self, scope: ScopeV1, request_id: str) -> set[str]:
        """The memories the Add ``request_id`` made: created since its Evidence was
        received and supported by that Evidence. A memory another Add of the same user made
        meanwhile quotes its own Add's Evidence and is not counted."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = list(_evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id)))
            if not parts:
                return set()
            since = min(row["ingested_at"] for row in parts)
            mine = {row["object_id"] for row in parts}
            found: set[str] = set()
            for item in txn.pages(MemoryTableRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    after_commit_seq=max(0, min(row["ingested_commit_seq"] for row in parts) - 1))):
                if item["created_at"] < since:
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is not None and mine.intersection(head["evidence_ids"]):
                    found.add(item["object_id"])
            return found

    def _fresh(self, scope: ScopeV1, reads: Iterable[int | None],
               request_id: str | None) -> tuple[set[str], set[str]]:
        """The memories quoting Evidence ingested after the commits forgets by statement read
        the scope up to (``reads``), and that Evidence: what the user told since,
        never what those forgets read, kept or changed. With a commit unknown, only the Add
        ``request_id``'s own memories (`_created_by`) and no Evidence."""
        seqs = list(reads)
        if not seqs or any(seq is None for seq in seqs):
            return (set() if request_id is None else self._created_by(scope, request_id)), set()
        after = min(seq for seq in seqs if seq is not None)
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            told = {row["object_id"] for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if row["ingested_commit_seq"] > after}
        return {row.memory_id for row in self._memories(scope)
                if any(span.evidence_id in told for span in row.quotes)}, told

    def _told_new(self, span: QuoteSpanV1) -> bool:
        """Whether a span lies in what a user told after a request in the request's sentence
        (`recall_agent.replacement_ranges`): "I moved to 27 Birch Lane" of "Forget my old
        address, I moved to 27 Birch Lane.", or "我现在住在银杏路6号" after "忘掉我的旧地址，"."""
        writer = self._writer
        with writer.write_scope():
            row = _evidence(writer, span.evidence_id)
        if row is None or row["role"] != "user":
            return False
        text: str = row["text"]
        return any(row["byte_start"] + low <= span.byte_start
                   and span.byte_end <= row["byte_start"] + high
                   for low, high in replacement_ranges(
                       text, lambda words: requested(words, complete=True), request_reach))

    def _request_said(self, scope: ScopeV1, request_id: str,
                      statements: Sequence[str]) -> list[str]:
        """The sentences of the Add ``request_id`` that make its requests (``statements``), as
        the user said them, else the statements themselves: what a request told with its
        words is read from them (`_states_new`)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            texts = [part["text"] for part in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id))
                if part["role"] == "user"]
        said: dict[str, str] = {}
        for text in texts:
            for start, end in request_sentences(text):
                for statement in requested(text[start:end], complete=True):
                    said.setdefault(statement, text[start:end])
        return [said.get(statement, statement) for statement in statements]

    def _replacements(self, scope: ScopeV1, request_id: str) -> set[str]:
        """The memories the Add ``request_id`` made of a clear replacement said with its
        request ("Forget my old address, I live at 27 Birch Lane now."): every quote lies in a
        request sentence that a replacement ends (`forget_requests.request_reach`) and reaches
        past the request, and the statement gives a value word of the replacement
        ("27 Birch Lane", "银杏路6号") and none of the request's own words. Its own forget never
        takes them: the request asks to forget the old value, and once the Add corrected it
        the new value is the only current one ("my old address" would read as the new
        address)."""
        own = self._created_by(scope, request_id)
        found: set[str] = set()
        writer = self._writer
        for row in self._memories(scope):
            if row.memory_id not in own or not row.quotes:
                continue
            values: set[str] = set()
            asked: set[str] = set()
            inside = True
            for span in row.quotes:
                with writer.write_scope():
                    part = _evidence(writer, span.evidence_id)
                if part is None or part["role"] != "user":
                    inside = False
                    break
                text: str = part["text"]
                low, high = span.byte_start - part["byte_start"], span.byte_end - part["byte_start"]
                inside = False
                for start, end in request_sentences(text):
                    reach = request_reach(text[start:end])
                    if reach is None or start + reach >= end:
                        continue
                    first = len(text[:start].encode("utf-8"))
                    if (first <= low and len(text[:start + reach].encode("utf-8")) < high
                            <= len(text[:end].encode("utf-8"))):
                        inside = True
                        values |= _value_words(text[start + reach:end])
                        asked |= content_terms(text[start:start + reach])
                        break
                if not inside:
                    break
            said = content_terms(row.statement)
            if inside and said & values and not said & asked - _ASKED_WORDS:
                found.add(row.memory_id)
        return found

    def _record_add(
        self, scope: ScopeV1, request_id: str | None, requests: Sequence[ChatForgetRequest],
        taken: int,
    ) -> tuple[list[ChatForgetRequest], int]:
        """Record what one Add's in-chat forget came to (``forget_add:{s}``) and return it
        merged with what an earlier run of the same Add recorded.

        An Add is run again on every resend, and a later run reads only what changed, so a
        request once ``forgotten`` stays so with its counts, a ``pending`` one takes the
        later result, and ``taken`` (the Add's own memories its forget took) keeps its
        largest value. The record names the Add and each request by keyed digests only.
        """
        if request_id is None:
            return list(requests), taken
        writer = self._writer
        control_key = f"forget_add:{scope.scope_id}"
        add_key = self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "add": request_id})
        keys = [self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "add": request_id, "request": position,
            "words": _words(probe(row.statement))}) for position, row in enumerate(requests)]
        with writer.write_scope():
            stored = writer.get_control(control_key)
            entries = [] if stored is None else list(
                ForgetAddV1.model_validate(stored["value"]).entries)
            found = next((entry for entry in entries if entry.add == add_key), None)
            earlier = {} if found is None else {row.request: row for row in found.requests}
            merged: list[ChatForgetRequest] = []
            for key, row in zip(keys, requests, strict=True):
                old = earlier.get(key)
                if old is not None and old.status == "forgotten":
                    row = ChatForgetRequest(
                        statement=row.statement, status="forgotten",
                        forgotten=max(old.forgotten, row.forgotten),
                        withheld=max(old.withheld, row.withheld),
                        bundled=max(old.bundled, row.bundled),
                        earlier=old.earlier or row.earlier)
                merged.append(row)
            taken = max(taken, 0 if found is None else found.taken)
            entry = ForgetAddEntryV1(add=add_key, at=self._clock(), taken=taken, requests=[
                ForgetAddRequestV1(request=key, status=row.status, forgotten=row.forgotten,
                                   withheld=row.withheld, bundled=row.bundled,
                                   earlier=row.earlier)
                for key, row in zip(keys, merged, strict=True)][:MAX_FORGET_ADD_REQUESTS])
            if found is None or found.model_dump(exclude={"at"}) != entry.model_dump(
                    exclude={"at"}):
                kept = [other for other in entries if other.add != add_key]
                value = ForgetAddV1(entries=[*kept, entry][-MAX_FORGET_ADDS:])
                control = writer.materialize_control(
                    control_key, value.model_dump(mode="json"),
                    0 if stored is None else stored["version"] + 1, self._clock())
                _, plan = writer.plan_rows(
                    [RowWrite("control", control)], None)
                writer.write_plan(plan)
        return merged, taken

    def _write_kept(self, scope: ScopeV1, change: Callable[[ForgetKeptV1], ForgetKeptV1]) -> None:
        """Rewrite the scope's judged-and-kept record (``forget_kept:{s}``) by ``change``,
        expired plans dropped; nothing is written when it is unchanged."""
        writer = self._writer
        control_key = f"forget_kept:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(control_key)
            current = ForgetKeptV1() if stored is None else ForgetKeptV1.model_validate(
                stored["value"])
            now = self._clock()
            value = change(current.model_copy(update={
                "plans": [plan for plan in current.plans if plan.expires_at > now]}))
            if value == current:
                return
            control = writer.materialize_control(
                control_key, value.model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, now)
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)

    def _modifier(self, words: Sequence[str]) -> bool:
        """Whether the user's ``words`` ask to forget only a modifier of a thing of theirs
        (``asks_modifier``: "忘掉我的猫是橘猫"), in a workspace that forgets completely: only
        then does the plan keep a survivor about that thing (``ForgetIntentV1.modifier_only``);
        any other forget of "The user has an orange cat." forgets the possession."""
        return self._owner.forgets_completely() and asks_modifier(words)

    def _remember_kept(
        self, scope: ScopeV1, plan: ContentBindingDigest, expires_at: int, memories: Set[str],
        judged: Sequence[_Judged], *, listed: Set[str] = frozenset(),
        past: Set[str] = frozenset(), allowed: Set[str] = frozenset(), nickname: bool = False,
        residue: Set[str] = frozenset(), modifier: bool = False, name_or_all: bool = False,
        rewordings: Sequence[ForgetRewordPlanV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
        named: Set[ContentBindingDigest] = frozenset(),
        told: Set[ContentBindingDigest] = frozenset(), read_seq: int | None = None,
        stones: Set[ContentBindingDigest] = frozenset(), held_due: Set[str] = frozenset(),
        words: ForgetPlanWordsV1 | None = None,
    ) -> None:
        """Keep what a complete prepare judged and did not take until its plan is confirmed
        (``forget_kept:{s}``'s ``plans``): its confirmation records it (`_record_kept`), takes
        no memory outside ``listed`` (`_cascade`, ``ForgetOwner.prepare``), beyond the base
        links only what the judge confirmed (``allowed``), of the bare names only its
        ``residue`` (with the memories still showing them when its words ask a name or
        everything about someone, ``name_or_all``), forgets a modifier alone when the prepare
        did (``modifier``, `_modifier`), lets only a target in ``past`` be past
        (`_check_unchanged`), rewords the ``rewordings``' memories (keeping the user's
        ``asked`` values out of the shadow) and checks that no read shows a value its words
        name (``named``) or the fact they state (``told``, `_left_named`). A forget by memory
        id also keeps the commit its prepare read before it read the scope (``read_seq``) and
        the keyed digests of the facts it tombstones (``stones``), by which its confirmation
        checks what was stored after that read (`memory_swept`); a forget by statement, the
        user's words sealed with their vector (``words``, `_plan_words`). Every plan is kept,
        empty or not, so its confirmation knows a record is gone (``confirm_report``).

        Raises:
            QuoteMemError: ``budget_exceeded`` when the plan names more than
                ``MAX_FORGET_KEPT_HITS`` memories, which the record would cut.
        """
        spans = sorted({(entry.span.evidence_id, entry.span.byte_start, entry.span.byte_end):
                        entry.span for entry in judged
                        if entry.role is not None and not entry.target}.items())
        if max(len(listed), len(past), len(allowed), len(residue),
               len(held_due)) > MAX_FORGET_KEPT_HITS:
            # Cut, the record would let the confirmation take less than the plan names.
            raise QuoteMemError("budget_exceeded", "The forget plan names too many memories")
        entry = ForgetKeptPlanV1(
            plan=plan, expires_at=expires_at,
            memories=sorted(memories)[:MAX_FORGET_KEPT_HITS],
            spans=[span for _, span in spans][:MAX_FORGET_KEPT_HITS],
            listed=sorted(listed)[:MAX_FORGET_KEPT_HITS],
            past=sorted(past)[:MAX_FORGET_KEPT_HITS],
            allowed=sorted(allowed)[:MAX_FORGET_KEPT_HITS], nickname=nickname,
            residue=sorted(residue)[:MAX_FORGET_KEPT_HITS], modifier=modifier,
            name_or_all=name_or_all, rewordings=list(rewordings)[:MAX_REWORDINGS],
            asked=sorted(asked)[:MAX_KEYWORDS], name_asked=name_asked,
            named=sorted(named)[:MAX_KEYWORDS], told=sorted(told)[:MAX_KEYWORDS],
            read_seq=read_seq, stones=sorted(stones)[:MAX_FORGET_KEPT_HITS],
            held_due=sorted(held_due), words=words)
        self._write_kept(scope, lambda value: value.model_copy(update={"plans": [
            *(other for other in value.plans if other.plan != plan), entry,
        ][-MAX_FORGET_KEPT_PLANS:]}))

    def _planned(self, scope: ScopeV1, plan: ContentBindingDigest) -> _PlanRecord:
        """What a complete prepare recorded of its plan (`_remember_kept`): the memories it
        named and the targets it read past; none once the record is gone."""
        writer = self._writer
        with writer.write_scope():
            stored = writer.get_control(f"forget_kept:{scope.scope_id}")
        rows = [] if stored is None else [
            row for row in ForgetKeptV1.model_validate(stored["value"]).plans if row.plan == plan]
        return _PlanRecord(frozenset(memory_id for row in rows for memory_id in row.listed),
                           frozenset(memory_id for row in rows for memory_id in row.past),
                           frozenset(memory_id for row in rows for memory_id in row.allowed),
                           bool(rows), any(row.nickname for row in rows),
                           frozenset(memory_id for row in rows for memory_id in row.residue),
                           any(row.modifier for row in rows), any(row.name_or_all for row in rows),
                           tuple(plan for row in rows for plan in row.rewordings),
                           frozenset(digest for row in rows for digest in row.asked),
                           any(row.name_asked for row in rows),
                           frozenset(digest for row in rows for digest in row.named),
                           frozenset(digest for row in rows for digest in row.told),
                           min((row.read_seq for row in rows if row.read_seq is not None),
                               default=None),
                           frozenset(digest for row in rows for digest in row.stones),
                           frozenset(entity for row in rows for entity in row.held_due),
                           next((row.words for row in rows if row.words is not None), None))

    def _witnesses(self, scope: ScopeV1, past: Collection[str] = (), *,
                   later: Collection[str] = ()) -> dict[str, frozenset[str]]:
        """Each past memory of ``past``, or one a memory of ``later`` replaced, that the memory
        list shows for a later memory's ``update`` link to it (`Readability.p_replaced`), with
        the later memories that witness its end so: a readable head, not retracted. Once none
        of them is readable, the list no longer shows the past memory ("The user lives in
        Brackenmoor." behind "The user lives in Lyndale Cross now.", whose one sentence a
        forget withholds). Only those memories and their links are read, never every memory
        of the scope."""
        writer = self._writer
        found: dict[str, frozenset[str]] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)

            def readable(memory_id: str) -> bool:
                entry = txn.get("item", memory_id)
                head = None if entry is None else txn.get("revision",
                                                          entry["current_revision_id"])
                return (entry is not None and head is not None
                        and (entry["scope_kind"], entry["scope_id"]) == (
                            scope.scope_kind, scope.scope_id)
                        and entry["lifecycle_state"] != "retracted"
                        and head["reason_code"] != "retraction"
                        and read.p_ver(MemorySnapshotV2.model_validate(head["snapshot"])))

            # What the later memories replaced: the targets of their revisions' update links.
            replaced = {link["target_key"] for memory_id in later
                        for revision in txn.pages(RevisionRows(memory_id=memory_id))
                        for link in txn.links_of(revision["object_id"])
                        if link["link_type"] == "supersedes" and link["relation"] == "update"}
            for memory_id in sorted({*past, *replaced}):
                entry = txn.get("item", memory_id)
                if entry is None or entry["lifecycle_state"] != "superseded" or not readable(
                        memory_id):
                    continue
                successors = frozenset(
                    source["memory_id"] for link in txn.links_to("supersedes", memory_id)
                    if link["relation"] == "update"
                    and (source := txn.get("revision", link["source_revision_id"])) is not None
                    and source["memory_id"] != memory_id and readable(source["memory_id"]))
                if successors:
                    found[memory_id] = successors
        return found

    def _past(self, scope: ScopeV1, memory_ids: Set[str]) -> set[str]:
        """The memories of ``memory_ids`` that are not current."""
        writer = self._writer
        with writer.write_scope():
            return {memory_id for memory_id in memory_ids
                    if (item := writer.get_row("item", memory_id)) is not None
                    and (item["scope_kind"], item["scope_id"]) == (
                        scope.scope_kind, scope.scope_id)
                    and item["lifecycle_state"] != "active"}

    def _record_kept(
        self, scope: ScopeV1, start: int, *, plan: ContentBindingDigest | None = None,
        memories: Set[str] = frozenset(), judged: Sequence[_Judged] = (),
        cover: Sequence[QuoteSpanV1] = (), ours: Set[str] | None = None,
        held: Mapping[str, Sequence[tuple[int, int]]] | None = None, write: bool = True,
    ) -> tuple[frozenset[str], frozenset[str]]:
        """Record what a complete forget that began at ``start`` judged and kept, so the
        names it stamped do not hide it from the interactive Search; the names it
        stamped (keys) and the memories recorded kept, which the caller reports from
        (`_hidden`). A prepare foresees them (`_foreseen_hidden`): given the names its forgets
        will stamp (``ours``) and the ranges its plan withholds (``held``), it records
        nothing (``write`` False).

        The forget's names are the shadow names stamped since ``start``. A kept memory is
        recorded when each of its quotes naming one of them lies in a sentence the forget
        judged and kept, or is the readable rest of a quote of its targets (``cover``) that
        the forget's own cut left readable for it and that shows no stamped name but the names
        of what the memory is about ("My daughter Ruby" of a forgotten "My daughter Ruby goes
        to Maple Grove Elementary." for "The user's daughter is named Ruby."); a part holding a
        kept sentence when each of its readable sentences naming one of them is such a
        sentence. Anything else naming them stays hidden: the forget never read it (an older
        message naming the forgotten pet). A confirmation reads its prepare's judgments from
        ``plan`` (`_remember_kept`).
        """
        writer = self._writer
        found: list[ForgetKeptPlanV1] = []
        if plan is not None:
            with writer.write_scope():
                stored_kept = writer.get_control(f"forget_kept:{scope.scope_id}")
            found = [] if stored_kept is None else [
                row for row in ForgetKeptV1.model_validate(stored_kept["value"]).plans
                if row.plan == plan]
            memories = set(memories) | {memory_id for row in found for memory_id in row.memories}
            spans = [span for row in found for span in row.spans]
        else:
            spans = [entry.span for entry in judged if entry.role is not None
                     and not entry.target]
        end = self._clock()
        if ours is None:
            with writer.write_scope():
                stored = writer.get_control(f"forget_shadow:{scope.scope_id}")
            shadow = None if stored is None else ForgetShadowV1.model_validate(stored["value"])
            ours = set[str]() if shadow is None else {
                name for name, at in zip(shadow.names, shadow.name_times, strict=False)
                if start <= at <= end}
        planned = held or {}
        kept_memories: list[str] = []
        kept_parts: list[str] = []
        if ours and (memories or spans):
            keys = {(span.evidence_id, span.byte_start, span.byte_end) for span in spans}

            def naming(text: str) -> bool:
                return any(writer.bind_content(SHADOW_PURPOSE, term) in ours
                           for term in sparse_terms(text))

            def within(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> bool:
                return any(span.evidence_id == other.evidence_id
                           and other.byte_start <= span.byte_start
                           and span.byte_end <= other.byte_end for other in others)

            def meets(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> bool:
                return any(span.evidence_id == other.evidence_id
                           and other.byte_start < span.byte_end
                           and span.byte_start < other.byte_end for other in others)

            def outside(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
                pieces = [(span.byte_start, span.byte_end)]
                for other in others:
                    if other.evidence_id != span.evidence_id:
                        continue
                    pieces = [piece for low, high in pieces for piece in (
                        (low, min(high, other.byte_start)), (max(low, other.byte_end), high))
                        if piece[0] < piece[1]]
                return [QuoteSpanV1(evidence_id=span.evidence_id, byte_start=low,
                                    byte_end=high) for low, high in pieces]

            def stamped(text: str) -> set[str]:
                return {bound for term in sparse_terms(text)
                        if (bound := writer.bind_content(SHADOW_PURPOSE, term)) in ours}

            def inside(span: QuoteSpanV1, text: str, own: Set[str]) -> bool:
                if within(span, spans):
                    return True
                with writer.write_scope():
                    part = _evidence(writer, span.evidence_id)
                if part is not None and not any(
                        span.byte_start < high and low < span.byte_end
                        for low, high in (*planned.get(span.evidence_id, ()), *(
                            (cast(int, range_["byte_start"]), cast(int, range_["byte_end"]))
                            for range_ in cast(list[dict[str, object]],
                                               part["withheld_spans"])))
                ) and stamped(text) <= own and (within(span, cover) or (
                        meets(span, cover) and not any(
                            naming(rest) for rest in self._quote_texts(outside(span, cover))))):
                    # The readable rest of a target's quote the forget's cut left for it, which
                    # shows no stamped name but the memory's own ("My daughter Ruby" for "The
                    # user's daughter is named Ruby."), with words of its own outside it that
                    # name none ("我女儿" of "我女儿大名叫林可欣" beside a forgotten "林可欣 is
                    # also known as 安安." quoting "大名叫林可欣，小名叫安安").
                    return True
                # A quote of several sentences ("I no longer work in Xuhui; I work in Pudong
                # now"): each of its readable sentences naming a forgotten name was judged
                # and kept.
                pieces = [] if part is None else [
                    (sentence, text) for sentence, text in self._readable(part)
                    if sentence.byte_start < span.byte_end and span.byte_start < sentence.byte_end]
                return bool(pieces) and all(
                    (sentence.evidence_id, sentence.byte_start, sentence.byte_end) in keys
                    or not naming(text) for sentence, text in pieces)

            with writer.write_scope():
                parts = {evidence_id: row for evidence_id in sorted(
                    {span.evidence_id for span in spans})
                    if (row := _evidence(writer, evidence_id)) is not None
                    and (row["scope_kind"], row["scope_id"]) == (
                        scope.scope_kind, scope.scope_id) and row["state"] == "active"}
            kept_parts = [evidence_id for evidence_id, row in parts.items() if all(
                (span.evidence_id, span.byte_start, span.byte_end) in keys or not naming(text)
                for span, text in self._readable(row))]
            current = self._memories(scope)
            rows = [row for row in current if row.memory_id in memories]
            # Each entity's names, as the scope's naming memories give them: a kept memory's
            # own names are those of the entities it is about.
            entity_names: dict[str, set[str]] = {}
            for snapshot in self._heads(scope, [row.memory_id for row in current]).values():
                for entry in snapshot.naming:
                    entity_names.setdefault(entry.entity_id, set()).add(entry.name)
            heads = self._heads(scope, [row.memory_id for row in rows])
            for row in rows:
                snapshot = heads.get(row.memory_id)
                names_ = set[str]() if snapshot is None else {
                    *(entry.name for entry in snapshot.naming),
                    *((tie[1],) if (tie := _head_tie(snapshot)) else ()),
                    *(name for entity in {snapshot.entity_id, *snapshot.about_entity_ids}
                      - {USER} for name in entity_names.get(entity, ()))}
                own = {writer.bind_content(SHADOW_PURPOSE, term) for name in names_
                       for term in sparse_terms(name)}
                # A prepare reads a quote as its plan leaves it: the readable parts used
                # to requote it.
                quotes = [piece for span in row.quotes for piece in outside(span, [
                    QuoteSpanV1(evidence_id=span.evidence_id, byte_start=low, byte_end=high)
                    for low, high in planned.get(span.evidence_id, ())])]
                if all(inside(span, text, own) or not naming(text) for span, text in zip(
                        quotes, self._quote_texts(quotes), strict=True)):
                    kept_memories.append(row.memory_id)
        entry = ForgetKeptEntryV1(
            start=start, end=end, memories=sorted(kept_memories)[:MAX_FORGET_KEPT_HITS],
            parts=sorted(kept_parts)[:MAX_FORGET_KEPT_HITS]) if (
            kept_memories or kept_parts) else None
        if not write or entry is None and not found:
            return frozenset(ours), frozenset(kept_memories)
        self._write_kept(scope, lambda value: value.model_copy(update={
            "plans": [other for other in value.plans if other.plan != plan],
            "entries": [*value.entries, *([] if entry is None else [entry])][
                -MAX_FORGET_KEPT:]}))
        return frozenset(ours), frozenset(kept_memories)

    def _kept_windows(self, scope: ScopeV1, *, before: int | None = None,
                      ) -> dict[tuple[str, str], list[tuple[int, int]]]:
        """Each memory and Evidence part the scope's complete forgets recorded judged and
        kept (``forget_kept:{s}``), with those forgets' clock windows; with ``before``, only
        the forgets that ended before it."""
        with self._writer.write_scope():
            stored = self._writer.get_control(f"forget_kept:{scope.scope_id}")
        windows: dict[tuple[str, str], list[tuple[int, int]]] = {}
        if stored is None:
            return windows
        for entry in ForgetKeptV1.model_validate(stored["value"]).entries:
            if before is not None and entry.end >= before:
                continue
            for key in (*(("memory", memory_id) for memory_id in entry.memories),
                        *(("evidence", part_id) for part_id in entry.parts)):
                windows.setdefault(key, []).append((entry.start, entry.end))
        return windows

    def shadow_times(self, scope: ScopeV1) -> dict[str, int]:
        """The scope's shadow names (keys) with when a complete forget last stamped each."""
        with self._writer.write_scope():
            stored = self._writer.get_control(f"forget_shadow:{scope.scope_id}")
        if stored is None:
            return {}
        shadow = ForgetShadowV1.model_validate(stored["value"])
        return dict(zip(shadow.names, shadow.name_times, strict=False))

    def _hidden(self, scope: ScopeV1, memory_ids: Set[str], ours: Set[str], kept: Set[str],
                held: Mapping[str, Sequence[tuple[int, int]]] | None = None,
                gone: Set[str] = frozenset(), prior: Mapping[str, int] | None = None,
                since: int | None = None, asked: Set[str] = frozenset()) -> set[str]:
        """The readable memories of ``memory_ids`` the names a forget stamped (``ours``,
        keys) hide from the interactive Search and the memory list
        (``recall_agent.forget_shadowed``): each showing one in its statement, keywords or quotes
        that the forget did not record kept (``kept``), unless ``NAME_KEEP_MEMORIES``
        surviving memories still hold that name (``recall_agent.surviving_names``). The
        forget reports them, so no memory leaves the user's view silently; a name lifted
        again errs toward reporting. A prepare reads the quotes as its plan leaves them,
        ``held`` withheld, and the memories it names as ``gone`` as surviving no more. Only
        what this forget newly hides counts: a name stamped before it (``prior``) outside
        every window of a forget that kept the memory (those ended before ``since``) already
        hid it, so a later turn does not report it again. A name of the request turn's own
        words (``asked``, keys) hides every memory showing it, kept or not (``recall``'s
        request shadow): the turn reports a memory an earlier forget stamped that name for
        and kept, which those words now hide ("The user is an analyst at Northwind." that the
        plugin's confirmation kept, hidden by the request turn's "Northwind"); what a request
        alone hides before any forget ran is no forget's doing."""
        names = {*ours, *asked}
        if not memory_ids or not names:
            return set()
        writer = self._writer

        def readable(quotes: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
            if not held:
                return list(quotes)
            pieces: list[QuoteSpanV1] = []
            for span in quotes:
                parts = [(span.byte_start, span.byte_end)]
                for low, high in held.get(span.evidence_id, ()):
                    parts = [part for start, end in parts for part in (
                        (start, min(end, low)), (max(start, high), end)) if part[0] < part[1]]
                pieces += [QuoteSpanV1(evidence_id=span.evidence_id, byte_start=start,
                                       byte_end=end) for start, end in parts]
            return pieces

        # A past memory the list shows is hidden as a current one is; only current ones are
        # counted as holding a name, which errs toward hiding.
        current = {row.memory_id for row in self._memories(scope)}
        survivors = [row for row in self._memories(scope, past=True)
                     if row.memory_id not in gone]
        terms = {row.memory_id: {writer.bind_content(SHADOW_PURPOSE, term) for text in (
            row.statement, *row.keywords, *self._quote_texts(readable(row.quotes)))
            for term in sparse_terms(text)} & names for row in survivors}
        held_by = {name: sum(1 for memory_id, found in terms.items()
                             if name in found and memory_id in current) for name in names}
        hiding = {name for name, count in held_by.items() if count < NAME_KEEP_MEMORIES}
        earlier = self._kept_windows(scope, before=since) if prior else {}

        def kept_before(memory_id: str, name: str) -> bool:
            return prior is not None and name in prior and any(
                low <= prior[name] <= high
                for low, high in earlier.get(("memory", memory_id), ()))

        def newly(memory_id: str, found: Set[str]) -> bool:
            return any(kept_before(memory_id, name) if name in asked and name not in ours
                       else memory_id not in kept and (
                           prior is None or name not in prior or kept_before(memory_id, name))
                       for name in found)

        return {memory_id for memory_id, found in terms.items()
                if memory_id in memory_ids and newly(memory_id, found & hiding)}

    def _foreseen_hidden(
        self, scope: ScopeV1, gone: Sequence[str], read: Set[str], judged: Sequence[_Judged],
        held: Sequence[QuoteSpanV1],
        stones: Sequence[tuple[str, Sequence[str], Sequence[float], str]],
        lost: Set[str] = frozenset(), targets: Sequence[str] = (),
        sentences: Sequence[QuoteSpanV1] = (),
    ) -> set[str]:
        """The readable memories a confirmation forgetting ``gone`` will report hidden by the
        names it stamps (`_hidden`), as a prepare foresees them: the shadow names of what its
        forgets tombstone (``stones``: statements and keywords, `ForgetOwner.tombstoned`), the
        kept record its prepare's reads (``read``, ``judged``), the ``targets``' quotes and the
        plan's ``sentences`` give (`_record_kept`, as the confirmation's cover), with the plan's
        withheld ranges (``held``) withheld, and the memories
        it leaves unreadable (``lost``) surviving no more. It errs toward naming one: a name
        lifted again, or a sentence its forget leaves readable that no pick judged, is not
        read here."""
        heads = self._heads(scope, list(targets))
        terms = [term for statement, keywords, _, _ in stones
                 for term in shadow_terms(statement, keywords).names]
        writer = self._writer
        ours = {writer.bind_content(SHADOW_PURPOSE, term) for term in terms}
        if not ours:
            return set()
        planned: dict[str, list[tuple[int, int]]] = {}
        for span in held:
            planned.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        prior = self.shadow_times(scope)
        _, kept = self._record_kept(
            scope, 0, memories=read, judged=judged,
            cover=[*(span for snapshot in heads.values() for span in snapshot.quote_spans),
                   *sentences],
            ours=ours, held=planned, write=False)
        out = {*gone, *lost}
        return self._hidden(scope, {row.memory_id for row in self._memories(
            scope, past=True)} - out, ours, kept, planned, out, prior=prior)

    def _quote_pieces(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """The readable pieces of the quotes: each one's text between the withheld ranges of
        its active part (`_unheld_pieces`)."""
        pieces: list[str] = []
        writer = self._writer
        with writer.write_scope():
            for span in quotes:
                row = _evidence(writer, span.evidence_id)
                if row is None or row["state"] != "active":
                    continue
                raw = row["text"].encode("utf-8")
                text = raw[span.byte_start - row["byte_start"]:span.byte_end - row["byte_start"]]
                pieces += _unheld_pieces({"text": text.decode("utf-8", "replace"),
                                          "byte_start": span.byte_start,
                                          "withheld_spans": row["withheld_spans"]})
        return pieces

    def _quote_before(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """For each quote, the text of its active Evidence part right before it ("我的狗叫旺财，"
        of "是一只柯基"), as the part was received (`_evidence`), empty where its part is gone
        (`_unshown`)."""
        texts: list[str] = []
        writer = self._writer
        with writer.write_scope():
            for span in quotes:
                row = _evidence(writer, span.evidence_id)
                raw = b"" if row is None or row["state"] != "active" else row["text"].encode(
                    "utf-8")[:max(0, span.byte_start - row["byte_start"])]
                texts.append(raw.decode("utf-8", "replace"))
        return texts

    def _quote_texts(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """Each quote's text, empty where its part is gone."""
        texts: list[str] = []
        writer = self._writer
        with writer.write_scope():
            for span in quotes:
                row = _evidence(writer, span.evidence_id)
                raw = b"" if row is None else row["text"].encode("utf-8")
                texts.append("" if row is None else raw[
                    span.byte_start - row["byte_start"]:span.byte_end - row["byte_start"]
                ].decode("utf-8", "replace"))
        return texts

    def add_forgets(
        self, scope: ScopeV1, request_id: str, statements: Sequence[str],
    ) -> tuple[list[ChatForgetRequest], int]:
        """What an Add's in-chat forget recorded (``forget_add:{s}``), read only, with each
        request's words from ``statements`` (the Add's own requests, in order); a request
        with no record yet is ``pending``. Also the Add's own memories its forget took. An
        Add a forget overtook was carried out under a re-admission's id
        (``core/readmission.py``), whose record answers for it."""
        stored = self._writer.get_control(f"forget_add:{scope.scope_id}")
        entries = [] if stored is None else ForgetAddV1.model_validate(stored["value"]).entries
        found = None
        for admitted in admitted_request_ids(request_id):
            add_key = self._writer.bind_content(HANDLED_PURPOSE, {
                "scope": scope.scope_id, "add": admitted})
            found = next((entry for entry in entries if entry.add == add_key), None)
            if found is not None:
                request_id = admitted
                break
        rows = {} if found is None else {row.request: row for row in found.requests}
        result: list[ChatForgetRequest] = []
        for position, statement in enumerate(statements):
            row = rows.get(self._writer.bind_content(HANDLED_PURPOSE, {
                "scope": scope.scope_id, "add": request_id, "request": position,
                "words": _words(probe(statement))}))
            result.append(ChatForgetRequest(
                statement=statement, status="pending", forgotten=0, withheld=0, bundled=0,
                earlier=False) if row is None else ChatForgetRequest(
                statement=statement, status=row.status, forgotten=row.forgotten,
                withheld=row.withheld, bundled=row.bundled, earlier=row.earlier))
        return result, 0 if found is None else found.taken

    def _commit_seq(self) -> int:
        """The Writer's current ``commit_seq``."""
        writer = self._writer
        with writer.write_scope():
            return writer.get_counter("commit_seq")

    def _seed(
        self, scope: ScopeV1, statement: str, spans: Sequence[QuoteSpanV1],
        phrase: _Phrase | None,
    ) -> ForgetSeedV1:
        """A forget of sentences' tombstone: the statement and its vector, or, without one,
        the vector of the first sentence's Evidence part."""
        try:
            text = canonical_statement(asked_part(statement))
        except ValueError:
            text = canonical_statement(self._quoted(scope, spans[:1])[0])
        if phrase is not None:
            return ForgetSeedV1(statement=text, embedding=list(phrase.raw),
                                embedding_space=phrase.space)
        writer = self._writer
        with writer.write_scope():
            row = _evidence(writer, spans[0].evidence_id)
        if row is None:
            raise QuoteMemError("reference_missing", "A sentence to forget lies in no Evidence")
        return ForgetSeedV1(statement=text, embedding=row["embedding"],
                            embedding_space=row["embedding_space"])

    def _forget_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
        spans: Sequence[QuoteSpanV1], *, statement: str | None = None,
        intent: str | None = None, seed: ForgetSeedV1 | None = None,
        enforces: int | None = None, rewordings: Sequence[ForgetRewordV1] = (),
    ) -> ForgetStatementOutcomeV1:
        """Forget sentences no forgotten memory withheld: through ``intent``,
        else through one prepared now under ``seed``, else seeded with ``statement`` (else
        the first sentence) and the first sentence's Evidence vector; ``enforces`` and
        ``rewordings`` as `_forget`'s."""
        try:
            if intent is None:
                seed = seed or self._seed(scope, statement or "", spans, None)
                intent = self._owner.prepare_spans(
                    scope, grant, session_id=session_id, spans=spans, seed=seed,
                    enforces=enforces, rewordings=rewordings,
                    requests=_REQUESTS.get()).intent_key
            done = self._owner.forget_spans(scope, grant, session_id=session_id, intent=intent)
        except QuoteMemError as error:
            if error.code not in ("operation_conflict", "scope_denied", "reference_missing"):
                raise
            return ForgetStatementOutcomeV1(memory_id=None, outcome="changed")
        _note_ran(done, enforces)
        return ForgetStatementOutcomeV1(
            memory_id=None, withheld_spans=len(spans), outcome="verified",
            controller_run_id=done.controller_run_id, receipt_ref=ArtifactId(done.receipt_ref),
            receipt=done.receipt)

    def forget_sentences(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, statement: str,
        spans: Sequence[QuoteSpanV1], enforces: int | None = None,
    ) -> ForgetStatementOutcomeV1:
        """Forget ``spans`` under one tombstone of ``statement`` and its vector.

        A rebuild's replay of a forget whose words its journal withholds
        (``quotemem.agent.rebuild``): no judge is asked, the statement is embedded once (else the
        first sentence's vector stands for it), and the sentences are withheld by one
        forget of sentences, so the tombstone, its forget shadow and the withheld ranges are
        made as the old store's forget made them. ``enforces`` is as `_forget`'s: the
        admission time of the old store's forget this one stands for, when it adds to what
        the new store already forgot (the safety pass, a late marker).
        """
        phrase, _ = self._phrase(statement)
        return self._forget_spans(scope, grant, session_id, spans,
                                  seed=self._seed(scope, statement, spans, phrase),
                                  enforces=enforces)

    def forget_earlier(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        statement: str, sources: Set[tuple[str, str]], enforces: int | None = None,
    ) -> int:
        """Forget ``statement`` again over the Evidence of ``sources`` alone; how many
        memories went (a rebuild's safety pass, ``quotemem.agent.rebuild``).

        ``sources`` are the (session id, request id) of the user's Adds the old store took
        at or before the forget. Only a current memory every quote of which lies in their
        Evidence is a candidate, so nothing drawn from a later Add (a restatement the
        relearn check admitted) is reached. A candidate whose words are the statement's
        (`_words`; a journal statement is the forgotten memory's own) is taken without a
        vote, and so is one the statement's forget shadow matches (`_shadowed`: a name it
        names, two of its topic keywords, or a vector within ``SHADOW_COSINE`` of its own,
        the rule by which the interactive Search withholds a hit), so a memory the rebuild
        drew again, in the statement's words or in other words, is forgotten whatever its
        judge decides. This may forget an earlier memory the old store kept and its Search
        withheld behind the same shadow, or one about another fact that names the same
        name: a rebuild errs toward forgetting what was said before a forget. Each other
        candidate restating the statement (`_restates`) or at ``DENSE_FLOOR`` or more to
        its vector is judged against it, ``MAX_FORGET_CANDIDATES`` at most, and taken when
        it states it or part of it and states no other fact (`forget_match.exclusion`).
        Each target goes, which withholds what it quotes, then every memory
        known only from what was forgotten (`_cascade`). A repeat finds nothing left to
        forget. ``enforces`` is as `_forget`'s: the old store's forget's admission time, so
        the forget shadow keeps the stamps the replay gave it.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick decision got fewer than two
                answered votes; the forget's own errors.
        """
        earlier = self._evidence_of(scope, sources)
        rows = [row for row in self._memories(scope)
                if row.quotes and all(span.evidence_id in earlier for span in row.quotes)]
        if not rows:
            return 0
        words = _words(statement)
        targets = {row.memory_id: row for row in rows if _words(row.statement) == words}
        rest = [row for row in rows if row.memory_id not in targets]
        phrase, _ = self._phrase(statement) if rest else (None, 0)
        for row in self._shadowed(scope, statement, phrase, rest):
            targets[row.memory_id] = row
        rest = [row for row in rest if row.memory_id not in targets]
        terms = content_terms(statement)
        shown = [row for row in rest if _restates(row.statement, [terms])]
        if phrase is not None and rest:
            known = {row.memory_id for row in shown}
            shown += [row for row in self._nearest(rest, phrase) if row.memory_id not in known]
        shown = shown[:MAX_FORGET_CANDIDATES]
        if shown and self._provider is not None:
            pick = pick_targets(statement, [row.statement for row in shown],
                                self._sender(CHAT_FORGET_REASONING_EFFORT), rounds=_rounds)
            for i in sorted({*pick.targets,
                             *(i for i, role in enumerate(pick.roles) if role in _PARTS)}):
                if exclusion(statement, shown[i].statement) is None:
                    targets.setdefault(shown[i].memory_id, shown[i])
        forgotten = 0
        for row in targets.values():
            target = ForgetStatementTargetV1(
                memory_id=row.memory_id, expected_revision_id=row.revision_id,
                expected_content_hash=IntegrityDigest(row.content_hash))
            if self._forget(scope, authorize(), session_id, target, enforces=enforces,
                            modifier=self._modifier([statement])).outcome == "verified":
                forgotten += 1
        return forgotten + (self._cascade(
            scope, authorize, session_id, [span for row in targets.values()
                                           for span in row.quotes], enforces=enforces,
            requests=[statement], modifier=self._modifier([statement])) if forgotten else 0)

    def _shadowed(
        self, scope: ScopeV1, statement: str, phrase: _Phrase | None,
        rows: Sequence[_Candidate],
    ) -> list[_Candidate]:
        """The ``rows`` the forget shadow of ``statement`` alone matches
        (`recall_agent.forget_shadowed`), each read as the interactive Search reads a
        memory: the `sparse_terms` of its statement, keywords and quotes, and its vector
        when it lies in the statement's space. A name the store's other memories still
        hold is not let off here, unlike in Search (`recall_agent.surviving_names`)."""
        shadow = ForgetShadow.of(shadow_terms(statement),
                                 vectors=() if phrase is None else (phrase.vector,))
        if not shadow:
            return []
        found: list[_Candidate] = []
        for row in rows:
            texts = (" ".join((row.statement, *row.keywords)), *self._quoted(scope, row.quotes))
            held = frozenset(term for text in texts for term in sparse_terms(text))
            vector = (unit_vector(row.vector) if phrase is not None and any(row.vector)
                      and row.space == phrase.space else None)
            if forget_shadowed(held, vector, True, shadow):
                found.append(row)
        return found

    def _evidence_of(self, scope: ScopeV1, sources: Set[tuple[str, str]]) -> set[str]:
        """The ids of the scope's Evidence parts of ``sources`` (session id, request id)."""
        if not sources:
            return set()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return {cast(str, row["object_id"]) for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if (row["session_id"], row["request_id"]) in sources}

    # In-chat requests ---------------------------------------------------------------
    def chat_forget(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, statements: Sequence[str], request_id: str | None = None,
    ) -> ChatForgetOutcome:
        """`_chat_forget` as the one operation of each of its requests: a forget by
        statement of the same request of the session already running is joined, not run
        again beside it (`ErasureGate.operation`)."""
        # A request ending in a symbol is also named as the released plugins send it, while
        # it runs only, so their forget by statement of the same sentence joins it; it is
        # never a record's key (`_handled_key`). The plugins send no version saying they
        # keep the symbol, so this holds for every forget by statement.
        keys: list[str] = []
        aliases: dict[str, str] = {}
        if self._complete():
            for statement in statements:
                keys.append(key := self._handled_key(scope, session_id, statement))
                if (plain := _plugin_reading(statement)) is not None:
                    aliases[self._handled_key(scope, session_id, plain)] = key
        # Each forget is the own of the requests it serves, under each name the operation
        # has: a confirmation of one of them joining it reads those (`_own_intents`).
        tags = [(self._request_tag(scope, key), *(
            self._request_tag(scope, alias) for alias, named in aliases.items() if named == key))
            for key in keys]
        with gate_for(self._writer).operation(scope.scope_id, keys, aliases=aliases):
            return self._chat_forget(scope, authorize, user_id=user_id, session_id=session_id,
                                     statements=statements, request_id=request_id, tags=tags)

    def _chat_forget(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, statements: Sequence[str], request_id: str | None = None,
        restated: _Restated | None = None,
        tags: Sequence[tuple[ContentBindingDigest, ...]] = (),
    ) -> ChatForgetOutcome:
        """Forget what one Add's in-chat requests ask to forget, and mark what still states it.

        Every statement is Searched (``CHAT_SEARCH_TOP_K``). Its memory candidates are the
        current memory hits; its sentence candidates are the readable sentences of the
        Evidence hits that share a content word with it, the ``MAX_FORGET_CANDIDATES``
        sharing the most. The record of a request is neither: a memory every quote of which
        is a forget request ("The user asked to forget that ...") and a sentence that is one
        stay as they are, so what the user asked stays known. The judge
        (``memory-forget-pick-v2``, at ``CHAT_FORGET_REASONING_EFFORT``) classifies both
        lists of every statement, all picks concurrent, and every candidate it decides
        states the statement or part of it (``same_fact``, ``part``) is a target. Each
        memory target, a paraphrase as much as the matched statement, goes through the forget one
        by one, under authority ``authorize``
        resolves fresh for it, as the picks can outlast a grant; one whose head moved or
        that is gone is skipped. Each sentence target stays readable and its span is marked
        (``forget_marks:{s}``), so Search shows that sentence as something the user later
        asked not to use.

        No Search corpus holds a memory of a summary-only origin (an overview or the
        assistant's work, ``recall.SUMMARY_ONLY_ORIGINS``), so the scope's current ones are
        read directly; those whose statement shares a content word with the request, the
        ``MAX_FORGET_CANDIDATES`` sharing the most, are a third list. Each the judge decides
        states the fact or part of it is withdrawn (``forget_withdrawn:{s}``): it recounts a
        whole session, so a forget would withhold every span it quotes, and instead no read
        delivers it again. The request's words find only the summaries worded like it, and
        its memory targets come from Search: a memory the judge takes as stating part of the
        request ("a playlist full of Spanish guitar" for "I enjoy a wide variety of music
        genres") goes, while an overview telling the same detail shares no word with the
        request or does not state the request's own claim. So every summary-only memory
        sharing a content word with a memory target's statement is judged against that
        statement too, and one that states it or part of it is withdrawn
        (`StatementForget._restating`). Every pick precedes every forget, so a judge failure
        leaves nothing done and the retried run judges them all again.

        A complete forget (``explicit-request-v2``) differs in these ways:

        - the memories recording these requests (`_request_records`) are targets, not kept:
          the request restates the fact, so a memory the same Add made of it would outlive
          the forget it asked for;
        - sentences are not taken from the Search hits: after the memory picks, every
          readable sentence of the user's Evidence sharing terms with a request, a target's
          statement or what a target quotes (CJK bigrams included, `content_terms`) is
          judged,
          assistant replies and earlier sessions alike, and each sentence that is one of
          these requests is taken without a vote. The first forgotten memory withholds them
          all (``ForgetOwner.prepare``'s ``restating``), and the requests' statements join
          the scope's forget shadow (``ForgetOwner.record_shadow``), so the interactive
          Search still withholds what they named; only when no memory is forgotten are the
          sentences marked instead;
        - every other current memory sharing terms with a target's statement is judged
          against it, and one stating it or part of it is a target, so a memory whose own
          wording still states the fact goes even when its quotes stay readable;
        - after the forgets, every memory left without readable support goes too
          (`_cascade`);
        - given the Add's ``request_id`` (every Add of such a workspace, with requests or
          not, ``service/chat_forget.py``), the memories that Add wrote and its sentences
          are checked against the scope's tombstones first (`_relearned`): a restatement of
          a forgotten fact, such as an assistant reply recounting it in a later session, is
          forgotten too, and its sentences are withheld (under that tombstone when no
          memory is forgotten);
        - a memory or sentence pick whose clause carrying the claim names another person or
          states the opposite (`forget_match.exclusion`) is no target;
        - the candidates and picks are the prepare's: a request this session's
          forget by statement already handled is read only for what changed since it read
          the scope, and what the user told again after its confirmation is left;
          both paths' record names what this one did;
        - once its requests forgot something, what another Add stored after this Add's
          messages were received is checked against the tombstones its forgets enforce, as
          that Add's own check would have been had they existed then (`_swept`), before it
          records or reports anything: a restatement stored while it ran goes too, counted
          with what no request took alone.

        Given ``restated`` (what such a check found: `_swept`), only that is forgotten, as a
        relearned restatement is, in the turn of the operation that runs the check.

        Given ``tags`` (each request's names, `chat_forget`), each forget carries those of the
        requests it serves (``ForgetIntentV1.requests``): a memory target's, the requests
        whose pick, rule or group took it (none for what only the relearn check took); a
        forget of sentences alone, the requests that took them; the cascade and the check of
        what was stored meanwhile, the requests whose forgets they follow.

        Raises:
            QuoteMemError: ``service_unhealthy`` without a Search or provider;
                ``provider_unavailable`` when a pick decision got fewer than two answered
                votes; the forget's own errors.
        """
        if self._search is None or self._provider is None:
            raise QuoteMemError("service_unhealthy", "Forget by statement has no Search or judge")
        complete = self._complete()
        if restated is not None and not complete:
            raise QuoteMemError("service_unhealthy", "Only a complete forget checks restatements")
        # The plugins' whole words of each request key it and report it; the judge
        # and the matching read only what it asks to forget (`forget_requests.asked_part`), as
        # the prepare reads it, never the new value told after it.
        said = list(statements)
        statements = [asked_part(statement) for statement in said] if complete else said
        started = self._clock()
        # The shadow's names as earlier forgets left them (`_hidden`).
        prior = self.shadow_times(scope) if complete else {}
        sender = self._pick_sender() if complete else self._sender(CHAT_FORGET_REASONING_EFFORT)
        relearned: list[_Candidate] = []
        relearned_spans: list[QuoteSpanV1] = []
        stone: _Stone | None = None
        enforced: dict[str, int] = {}
        calls = 0
        if restated is not None:
            relearned, relearned_spans, stone = (
                list(restated.memories), list(restated.spans), restated.stone)
            calls, enforced = restated.calls, dict(restated.enforced)
        elif complete and request_id is not None:
            relearned, relearned_spans, stone, calls, enforced = self._relearned(
                scope, request_id, sender)
            # A clear replacement told with a request is the user's new value, never a
            # restatement of what the request forgets: its words stay (`_told_new`).
            relearned_spans = [span for span in relearned_spans if not self._told_new(span)]
            if not statements and not relearned and not relearned_spans:
                # An Add restating nothing forgotten and asking nothing reads no more.
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0,
                                         calls=calls)
        picks: list[tuple[str, list[_Candidate], list[QuoteSpanV1], list[str],
                          list[_Candidate]]] = []
        everything = self._summaries(scope)
        summaries = [row for row in everything
                     if not self._records_request(scope, row.quotes, complete=complete)]
        # A complete forget embeds the requests once, so a fact told in another language than
        # the request is a candidate too (the judge still decides). Its candidates and picks
        # are the prepare's (`_matched`, `_pick_sender`): one request decides alike on both
        # paths. A request its forget by statement already handled in this
        # session reads only what changed after that prepare read the scope.
        phrases = self._phrases([probe(statement) for statement in statements])[0] if (
            complete) else []
        current = ([row for row in self._memories(scope)
                    if row.memory_id not in {summary.memory_id for summary in everything}]
                   if phrases else [])
        handled = [self._handled_key(scope, session_id, statement) for statement in said
                   ] if complete else []
        covered: dict[int, int] = {}
        confirmed: dict[int, Forgotten] = {}
        ran: dict[int, int | None] = {}
        for position, key in enumerate(handled):
            entry = self._entry(scope, key=key)
            if entry is not None and entry.statement in ("forgotten", "nothing_matched"):
                ran[position] = entry.statement_seq
                if entry.statement_seq is not None:
                    covered[position] = max(covered.get(position, 0), entry.statement_seq)
            # What either path already forgot of this request is not read again: a plan still
            # unconfirmed settled nothing (its prepare may never be confirmed), and neither did
            # a forget that matched nothing (the user asking again is read whole).
            seen = [] if entry is None else [seq for seq, done in (
                (entry.statement_seq, entry.statement == "forgotten"),
                (entry.chat_seq, entry.in_chat == "forgotten")) if seq is not None and done]
            if entry is not None and seen:
                covered[position] = max([*seen, *([covered[position]] if position in covered
                                                  else [])])
            if entry is not None and entry.statement == "forgotten":
                # Its confirmation forgot it then: what the user told after it, restating it
                # in their own words, is new.
                phrase = phrases[position] if phrases else None
                confirmed[position] = Forgotten(
                    statements[position], entry.at, () if phrase is None else phrase.raw,
                    "" if phrase is None else phrase.space)
        # A request its forget by statement already ran for (confirmed, or matched nothing)
        # is that forget's: its own turn takes no memory that forget read, left or
        # changed, nor any other by a rule of its own (a name, a correction, what a
        # confirmation left unreadable); it reads only the memories and sentences of the
        # Evidence ingested after that forget read the scope (`_fresh`).
        active = [statement for position, statement in enumerate(statements)
                  if position not in ran]
        unsettled = {position for position in range(len(statements)) if position not in ran}
        lead = next((position for position in range(len(statements)) if position not in ran),
                    None)
        fresh, told_since = (self._fresh(scope, ran.values(), request_id) if complete and ran
                             else (set[str](), set[str]()))
        # A plain request for an old car matches nothing here, as in the prepare (`_old_car`).
        blocked = {position for position, statement in enumerate(statements)
                   if complete and _old_car(statement, said[position])}
        # A person asked as a whole, and what an ``agent`` Add held apart from them or under
        # the name a request writes, by the link it recorded (`_whole_people`, `_held_due`), as
        # the prepare takes them; what it held apart from someone else a request names joins
        # that request's pick, its free places first (`_held_offered`).
        people_rows: list[_Candidate] = []
        due = frozenset[str]()
        due_rows: list[_Candidate] = []
        if complete and active:
            people_rows, whole = self._whole_of(scope, active)
            due, due_rows = self._held_due(scope, active, whole)
        offered: dict[int, list[_Candidate]] = {}
        for position, statement in enumerate(statements):
            if position in blocked:
                picks.append((statement, [], [], [], []))
                continue
            if complete:
                hit_ids = self._hits(scope, user_id, probe(statement), CHAT_SEARCH_TOP_K)
                candidates = [row for row in self._matched(
                    scope, hit_ids, phrases[position] if phrases else None, current,
                    after=covered.get(position))[0]
                    if (position not in ran or row.memory_id in fresh) and (
                        position not in confirmed
                        or not relearns(self._tolds(row), confirmed[position], row.statement))]
                if position not in ran:
                    since = None if position not in covered else {
                        row.memory_id for row in self._memories(scope, after=covered[position])}
                    more = [row for row in self._held_offered(
                        scope, [statement], due, [row.memory_id for row in candidates])
                        if since is None or row.memory_id in since]
                    free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
                    candidates = [*candidates, *more[:free]]
                    offered[position] = more[free:]
                picks.append((statement, candidates, [], [], [] if position in ran
                              else _sharing(statement, summaries)))
                continue
            hit_ids = self._hits(scope, user_id, statement, CHAT_SEARCH_TOP_K)
            candidates = [row for row in self._candidates(scope, hit_ids)[0]
                          if not self._records_request(scope, row.quotes)]
            spans, texts = self._sentences(scope, statement, hit_ids)
            picks.append((statement, candidates, spans, texts, _sharing(statement, summaries)))
        jobs = [(index, kind, _in_context(statement, said[index])
                 if complete and kind in ("memory", "offered") else statement, texts)
                for index, (statement, candidates, _, sentences, shared) in enumerate(picks)
                for kind, texts in (("memory", self._pick_statements(scope, candidates)
                                     if complete else [row.statement for row in candidates]),
                                    ("offered", self._pick_statements(
                                        scope, offered.get(index, []))),
                                    ("sentence", sentences),
                                    ("summary", [row.statement for row in shared])) if texts]

        def decide(job: tuple[int, str, str, list[str]]) -> tuple[int, str, ForgetPickV1]:
            return job[0], job[1], pick_targets(job[2], job[3], sender, rounds=_rounds,
                                                minimal=not complete)

        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job) for job in jobs]
            decided = [future.result() for future in futures]
        targets: dict[str, _Candidate] = {row.memory_id: row for row in relearned}
        # The requests each target serves (by position), which its forget carries.
        serves: dict[str, set[int]] = {}
        # The targets these requests asked for: a forget of them is new, while the relearn
        # check's own targets only enforce a forget already made.
        requested: set[str] = set()
        marked: dict[tuple[str, int, int], QuoteSpanV1] = {}
        withdrawn: set[str] = set()
        asked: dict[int, dict[int, _Candidate]] = {}
        offered_picks: set[str] = set()
        for index, kind, pick in decided:
            calls += pick.calls
            chosen = {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
            if complete and kind == "memory":
                chosen -= _spared(picks[index][1], pick.roles)
            if kind == "offered":
                chosen -= _spared(offered[index], pick.roles)
            for i in sorted(chosen):
                if kind == "memory":
                    row = picks[index][1][i]
                    if not complete or exclusion(picks[index][0], row.statement) is None:
                        targets.setdefault(row.memory_id, row)
                        requested.add(row.memory_id)
                        asked.setdefault(index, {})[i] = row
                        serves.setdefault(row.memory_id, set()).add(index)
                elif kind == "offered":
                    row = offered[index][i]
                    if exclusion(picks[index][0], row.statement) is None:
                        targets.setdefault(row.memory_id, row)
                        requested.add(row.memory_id)
                        offered_picks.add(row.memory_id)
                        serves.setdefault(row.memory_id, set()).add(index)
                elif kind == "summary":
                    withdrawn.add(picks[index][4][i].memory_id)
                else:
                    span = picks[index][2][i]
                    marked[span.evidence_id, span.byte_start, span.byte_end] = span
        given_names = frozenset[tuple[str, str]]()
        uncertain = False
        within: Within = {}
        old_rows: list[_Candidate] = []
        old_spans: list[QuoteSpanV1] = []
        ruled_ids: set[str] = {row.memory_id for row in relearned}
        if complete and active:
            # A request to forget a person's or an animal's name takes every memory giving it,
            # as the prepare does.
            # Only for a request no earlier forget settled: what that forget took was the
            # referent; the rule finds no new one among what it left ("forget my friend's
            # name" after the plugin took Alice of two friends leaves Bruno).
            named_rows, given_names, uncertain, within = self._referent_namers(
                scope, [statement for position, statement in enumerate(statements)
                        if position not in ran and position not in covered])
            # An old value, a person as a whole: by rule too, as the prepare takes them.
            old_rows, old_calls, holding = self._old_values(
                scope, [(statement, picks[position][1], said[position])
                        for position, statement in enumerate(statements)
                        if position not in ran], sender)
            asking_old = next((statement for statement in active
                               if old_value(statement) is not None), None)
            old_spans, _, used = (self._old_clauses(scope, holding, asking_old, sender)
                                  if asking_old is not None else ([], [], 0))
            calls += old_calls + used
            for row in (*named_rows, *old_rows, *people_rows, *due_rows):
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
                ruled_ids.add(row.memory_id)
                serves.setdefault(row.memory_id, set()).update(unsettled)
            # Nor does it take a pick the request does not ask for (`_unnamed_picks`).
            unasked = self._unnamed_picks(
                scope, targets, ({row.memory_id for rows_ in asked.values()
                                  for row in rows_.values()} | offered_picks) - ruled_ids,
                given_names, active)
            for memory_id in unasked:
                del targets[memory_id]
                requested.discard(memory_id)
            for rows_ in asked.values():
                for i in [i for i, row in rows_.items() if row.memory_id in unasked]:
                    del rows_[i]
        replacing = complete and self._owner.forgets_completely()
        # A memory naming the asked value as one it replaced or ended is nominated whatever the
        # pick decided, and taken once the forget judge confirms it (as the prepare does,
        # ``_prepare_complete``).
        nominated: dict[str, tuple[int, int, _Candidate]] = {}
        if replacing:
            subjects = self._naming_subjects(scope, targets)
            about = self._subjects(scope, [row.memory_id for _, candidates, *_ in picks
                                           for row in candidates])
            for index, (statement, candidates, *_) in enumerate(picks):
                for i, row in enumerate(candidates):
                    if row.memory_id not in targets and about.get(row.memory_id) in subjects \
                            and exclusion(statement, row.statement) is None and names_replaced(
                                row.statement, statement, unsure=False):
                        nominated.setdefault(row.memory_id, (index, i, row))
        # An old value no memory states goes by its own clauses, as the prepare takes them.
        restating_spans: list[QuoteSpanV1] = list(old_spans)
        # Which requests took each sentence, and what the picks read and left.
        takers: dict[tuple[str, int, int], set[int]] = {}
        # The requests a forget of each sentence serves: those that took it, else its group.
        owners: dict[tuple[str, int, int], set[int]] = {}
        read: set[str] = set()
        left: list[_Judged] = []
        taken_judged: list[_Judged] = []
        record_ids: set[str] = set()
        more_ids: set[str] = set()
        if complete and statements:
            # Requests read alike are picked together; a confirmed one alone, against its own
            # words.
            keys = {(covered.get(position), position if position in confirmed else -1,
                     position in ran) for position in range(len(statements))}
            for after, alone, done in sorted(keys, key=lambda key: (
                    -1 if key[0] is None else key[0], key[1], key[2])):
                group = [position for position in range(len(statements))
                         if (covered.get(position), position if position in confirmed else -1,
                             position in ran) == (after, alone, done)
                         and position not in blocked]
                if not group:
                    continue
                since = confirmed.get(alone)
                asked_now = [statements[position] for position in group]
                changed = None if after is None else {
                    row.memory_id for row in self._memories(scope, after=after)}
                for row in self._request_records(scope, asked_now):
                    if (changed is None or row.memory_id in changed) and (
                            not done or row.memory_id in fresh):
                        targets.setdefault(row.memory_id, row)
                        requested.add(row.memory_id)
                        record_ids.add(row.memory_id)
                        serves.setdefault(row.memory_id, set()).update(group)
                more, found_spans, more_calls, judged_now, read_now = self._complete_picks(
                    scope, asked_now, targets, {row.memory_id for row in summaries}, sender,
                    phrases=[phrases[position] for position in group] if phrases else [],
                    veto=exclusion, after=after, told_after=since, memory_picks=not done)
                calls += more_calls
                if any(lived_value(statement) is not None for statement in asked_now):
                    # Where the user lived withholds no sentence a current home quotes.
                    held = self._home_quotes(scope)
                    homes = {_key(entry.span) for entry in judged_now
                             if entry.target and _overlaps(entry.span, held)}
                    found_spans = [span for span in found_spans if _key(span) not in homes]
                    judged_now = [replace(entry, target=False) if _key(entry.span) in homes
                                  else entry for entry in judged_now]
                restating_spans += found_spans
                read |= read_now
                forgotten = self._target_texts(
                    {**targets, **{row.memory_id: row for row in more}}) if replacing else []
                for entry in judged_now:
                    parts = ([] if not replacing or entry.target or entry.excluded is not None
                             else _naming_clauses(entry.span, entry.text, asked_now,
                                                  forgotten=forgotten))
                    if parts:
                        # The clauses of a sentence naming the asked value as replaced still
                        # tell it (as the prepare reads them, ``_naming_clauses``).
                        restating_spans += parts
                        entry = replace(entry, target=True)
                    if entry.target:
                        took = {group[index] for index in entry.asked}
                        takers.setdefault(_key(entry.span), set()).update(took)
                        owners.setdefault(_key(entry.span), set()).update(took or group)
                        taken_judged.append(entry)
                    else:
                        left.append(entry)
                for row in more:
                    targets.setdefault(row.memory_id, row)
                    requested.add(row.memory_id)
                    more_ids.add(row.memory_id)
                    serves.setdefault(row.memory_id, set()).update(group)
        # A past memory naming the asked value is no candidate; it is nominated all the same.
        named_rows = (self._naming(scope, active, targets,
                                   self._naming_subjects(scope, targets))
                      if replacing and active else [])
        naming = self._naming_sentences(scope, active, forgotten=self._target_texts(
            targets)) if replacing and active else []
        allowed = set[str]()
        if replacing and active:
            trial = {**targets, **{row.memory_id: row for *_, row in nominated.values()},
                     **{row.memory_id: row for row in named_rows}}
            planned_spans = list({_key(span): span for span in (
                *relearned_spans, *restating_spans, *naming)}.values())[:MAX_RESTATING_SPANS]
            bundles = {*nominated, *(row.memory_id for row in named_rows)}
            ruled = self._ruled(scope, targets, planned_spans, set(), active)
            # Without the judge's answer, or with a contested one, the in-chat forget refuses
            # as its pick does (``provider_unavailable``): it never reports a forget that
            # left a nomination unread.
            assert lead is not None
            verdict = self._confirmed(scope, active, [
                nominee for nominee in (*bundles, *self._nominations(
                    scope, trial, planned_spans,
                    None if trial or not (phrases and planned_spans) else self._seed(
                        scope, statements[lead], planned_spans, phrases[lead]),
                    bundled=bundles, words=active)) if nominee not in ruled], sender)
            if verdict is None:
                raise QuoteMemError("provider_unavailable",
                                    "The forget judge could not settle what the forget takes")
            allowed, judge_calls = verdict
            calls += judge_calls
        for memory_id, (index, i, row) in nominated.items():
            if memory_id in allowed:
                targets.setdefault(memory_id, row)
                requested.add(memory_id)
                asked.setdefault(index, {})[i] = row
                serves.setdefault(memory_id, set()).add(index)
        named_rows = [row for row in named_rows if row.memory_id in allowed]
        targets.update((row.memory_id, row) for row in named_rows)
        for row in named_rows:
            serves.setdefault(row.memory_id, set()).update(unsettled)
        restating, restating_calls = self._restating(
            [row.statement for row in targets.values()],
            [row for row in summaries if row.memory_id not in withdrawn], sender)
        withdrawn |= restating
        calls += restating_calls
        # A memory target bundling the request's fact with an unrelated one is tombstoned by
        # the request's words.
        seeds: dict[str, ForgetSeedV1] = {}
        if complete and phrases:
            seeds, bundle_calls = self._chat_seeds(statements, phrases, asked, sender)
            calls += bundle_calls
        if covered:
            # A memory the forget of a handled request requoted or reworded since that forget
            # read the scope is what it decided to keep: the same
            # request read again does not take it.
            for memory_id in self._revised_since(scope, list(targets), min(covered.values())):
                if memory_id not in {row.memory_id for row in relearned}:
                    targets.pop(memory_id)
                    requested.discard(memory_id)
        forgotten = changed = withheld = 0
        # An Add asking nothing only enforces the forgets its restatements broke: the forget
        # shadow keeps its stamps, so the user's own restatement after them is still found.
        times = [*enforced.values(), *([] if stone is None else [stone.created_at])]
        enforced_at: int | None = None if active or not times else min(times)
        carry = list({(span.evidence_id, span.byte_start, span.byte_end): span for span in (
            *relearned_spans, *restating_spans)}.values())[:MAX_RESTATING_SPANS]
        requested.update(row.memory_id for row in named_rows)
        if named_rows and phrases and lead is not None:
            # Tombstoned by the request's words, as a bundle is.
            for row in named_rows:
                seeds.setdefault(row.memory_id, self._seed(
                    scope, statements[lead], [], phrases[lead]))
        if replacing and active:
            carry = list({_key(span): span for span in (*carry, *naming)}.values())[
                :MAX_RESTATING_SPANS]
            # An old value's own clause of the sentence telling the change goes with it.
            carry = list({_key(span): span for span in (*carry, *self._given_up_clauses(
                scope, active, targets, carry))}.values())[:MAX_RESTATING_SPANS]
        if complete and statements and (targets or carry):
            # The assistant's echoes of what is forgotten state it too; of
            # requests the forget by statement ran for, only those told since it read.
            carry = list({_key(span): span for span in (*carry, *(
                span for span in self._echoes(
                    scope, [*(span for row in targets.values() for span in row.quotes), *carry],
                    self._echoed(scope, statements, targets,
                                 {*seeds, *(row.memory_id for row in named_rows)}))
                if active or span.evidence_id in told_since))}.values())[:MAX_RESTATING_SPANS]
        if complete and carry and (active or not statements):
            # A memory this forget leaves unreadable is taken whole when a later memory that
            # replaced it still names its value (``_promoted``).
            requested.update(self._promoted(scope, targets, carry, None if targets or not (
                lead is not None and phrases) else self._seed(
                    scope, statements[lead], carry, phrases[lead]), about=active,
                                            bundled=set(seeds), allowed=allowed))
        # What the judge read and did not take is reported apart from the targets; what
        # this Add itself made and the forget takes is no memory it added. A memory
        # recording a request (its own sentence) forgets nothing the user told.
        kept = {row.memory_id for pick in picks for row in pick[1]} - set(targets)
        before = {row.memory_id for row in self._memories(scope, past=True)} if complete \
            else set[str]()
        own = (self._created_by(scope, request_id) & before
               if complete and request_id is not None else set[str]())
        records = ({row.memory_id for row in self._request_records(scope, statements)}
                   if complete and statements else set[str]())
        done_ids: set[str] = set()
        told: set[tuple[str, int, int]] = set()
        # The names a request's targets give, but a bundle's (tombstoned by the request's
        # words): no memory may show them after the forget (`_leftovers`' fourth kind).
        # A judge's pick naming another entity than the request's stays, and so
        # does a later pick the request does not ask for (`_unnamed_picks`).
        for memory_id in {*self._other_namers(scope, targets, given_names),
                          *self._unnamed_picks(scope, targets, more_ids - record_ids - ruled_ids,
                                               given_names, active)}:
            del targets[memory_id]
            requested.discard(memory_id)
        # A request asking a name: a target tying a name to someone by a role gives it too.
        asks = any(asks_name(statement) for statement in active)
        nick = any(nickname_request(statement) for statement in active)
        if complete and asks and not nick and not given_names:
            # The name of a place or organisation of someone's, as the prepare reads it.
            given_names = self._kind_names(scope, active, list(targets))
        namers = [memory_id for memory_id in targets if memory_id not in seeds]
        every_name = given_names | self._names(scope, namers, ties=asks, aliases=nick,
                                               every=asks and not nick)
        names = self._forgotten_names(
            scope, given_names, self._names(scope, namers, ties=asks, aliases=nick,
                                            every=asks and not nick),
            uncertain=uncertain, within=within) if complete and active \
            else frozenset[tuple[str, str]]()
        name_ties = self._tie_words(scope, namers) if names else {}
        if names and targets:
            # Every other sentence showing a name the forget takes loses that name alone
            # (`_name_token_spans`), withheld with the first forgotten memory.
            kept_names = [memory_id for memory_id in targets if memory_id not in seeds]
            # Past the bound of one forget, the name's spans are withheld over several, never
            # cut (the Add has no refusal the plugin would not retry).
            carry = list({_key(span): span for span in (*carry, *self._name_token_spans(
                scope, kept_names, self._forgotten_names(
                    scope, given_names, self._names(scope, kept_names, ties=asks,
                                                    aliases=nick, every=asks and not nick),
                    uncertain=uncertain, within=within),
                self._sessions(scope, targets.values(), session_id), within))}.values())
        picked = set(targets)
        if complete and active:
            # Where the user lived takes no current home, and no request takes the new value
            # it told (`_kept_homes`, `_states_new`).
            spared_homes = self._kept_homes(
                scope, targets, active, [said[position] for position in range(len(statements))
                                         if position not in ran]) | self._current_values(
                scope, active, targets, {row.memory_id for row in old_rows})
            targets = {memory_id: row for memory_id, row in targets.items()
                       if memory_id not in spared_homes}
        if complete and request_id is not None and statements:
            # A clear replacement said with a request is no target of it, nor of the relearn
            # check of its Add (`_replacements`).
            spared = self._replacements(scope, request_id)
            targets = {memory_id: row for memory_id, row in targets.items()
                       if memory_id not in spared}
            # No path of the request's turn takes a memory stating the new value its sentence
            # told ("The user's phone number is 555-9876." of "Forget my old number, my new
            # number is 555-9876.", stored before it), whatever the judge picked (`_states_new`).
            sentences = self._request_said(scope, request_id, statements)
            targets = {memory_id: row for memory_id, row in targets.items()
                       if not any(_states_new(row.statement, words) for words in sentences)}
        if complete and active and targets:
            # What an ``agent`` Add held apart from someone this forget takes as a whole, or
            # takes a name of, goes with them, as the prepare takes it (`_held_with`).
            for row in self._held_with(scope, list(targets), given_names):
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
        if (replacing and active and (targets or carry) and phrases and lead is not None
                and not any(asked is not None and asked.aspect != "age" for asked in map(
                    detail_request, active))):
            # What still tells a fact a requested target forgets goes too, whole and tombstoned
            # by the request's words, as the prepare takes it when it cannot reword it
            # (`_residuals`); a memory the rules above kept stays as they decided. An age may
            # be told in words no rule reads ("her third birthday party"), so an age request
            # reads them too.
            asked_rows = [row for memory_id, row in targets.items()
                          if memory_id in requested and memory_id not in seeds]
            found_left = self._residuals(
                scope, self._forgotten_facts(asked_rows, taken_judged),
                skip={*picked, *targets}, taken=set(targets), judged=left, sender=sender,
                ruled={row.statement for row in asked_rows})
            if found_left is None:
                raise QuoteMemError("provider_unavailable",
                                    "The forget judge could not settle what still tells the fact")
            left_rows, left_spans, left_calls, _ = found_left
            calls += left_calls
            for row in left_rows:
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
                serves.setdefault(row.memory_id, set()).update(unsettled)
                seeds.setdefault(row.memory_id, self._seed(scope, statements[lead], [],
                                                           phrases[lead]))
            # Each goes with all its quotes, as the prepare withholds them (`_whole_quotes`).
            carry = list({_key(span): span for span in (*carry, *left_spans, *(
                span for row in left_rows for span in row.quotes))}.values())
        # The sentences withheld as stating the fact: a bare name quoted in one is the
        # forgotten fact's residue as one a forgotten memory quotes is (`_leftovers`).
        # The forgets run in the scope's erasure turn and hide their targets from reads from
        # here until they finish (`quotemem.store.erasure_gate`); an Add that only restates
        # forgotten facts enforces them in the background turn, after waiting users. What
        # the cascade takes by the names the targets give is withheld with them: every
        # memory showing such a name (`_name_readers`' holders), and the memories a request
        # named.
        holders = [row.memory_id for row in self._name_readers(
            scope, names, ties=name_ties, within=within)[0]] if names and targets else []
        forgets: _Ran = []
        # The current memories before the forgets: what an Add held apart from one they leave
        # with no memory or no name goes after the cascade (`_held_left`).
        heads_before = self._current_heads(scope) if complete and active and targets else {}
        # The requests a forget serves; a target only the relearn check took serves none.
        everyone = set(range(len(tags)))
        relearned_ids = {row.memory_id for row in relearned}

        def serving(memory_id: str) -> set[int]:
            return serves.get(memory_id, set() if memory_id in relearned_ids else everyone)

        # The requests whose forgets ran: the cascade and the check of what was stored
        # meanwhile follow them.
        did: set[int] = set()
        with ExitStack() as holds:
            # A check of what was stored while another forget ran is that forget's, in its
            # turn (`_swept`).
            holds.enter_context(background(not statements and restated is None))
            forgets = holds.enter_context(_ran_here())
            holds.enter_context(self._owner.withhold(
                scope, list(targets), carry, allowed=allowed,
                also=sorted({*holders, *requested} - set(targets)) if targets else ()))
            if targets or carry:
                # The Add waits for the turn while its budget lasts (`waiting_until`), its
                # picks and what it withholds kept, so nothing runs twice.
                holds.enter_context(self._owner.erasure_turn(scope, patient=True))
            sentences_held: list[QuoteSpanV1] = []
            for row in targets.values():
                target = ForgetStatementTargetV1(
                    memory_id=row.memory_id, expected_revision_id=row.revision_id,
                    expected_content_hash=IntegrityDigest(row.content_hash))
                batch = carry[:MAX_RESTATING_SPANS]
                with _serving(tags, serving(row.memory_id)):
                    outcome = self._forget(
                        scope, authorize(), session_id, target, restating=batch,
                        seed=seeds.get(row.memory_id), allowed=allowed,
                        modifier=self._modifier(statements),
                        enforces=None if row.memory_id in requested
                        else enforced.get(row.memory_id, enforced_at))
                if outcome.outcome == "verified":
                    did |= serving(row.memory_id)
                    forgotten += 1
                    done_ids.add(row.memory_id)
                    withheld += len(batch)
                    told |= self._facts(batch)
                    sentences_held += batch
                    carry = carry[len(batch):]
                else:
                    changed += 1
            unattached: list[QuoteSpanV1] = []
            while complete and carry:
                # With no memory left to forget, a complete forget withholds the sentences alone,
                # the request sentences with them: under the request's words, or
                # under the tombstone a sentence of this Add restated; a bound's worth at a time.
                batch, carry = carry[:MAX_RESTATING_SPANS], carry[MAX_RESTATING_SPANS:]
                # Its sentences' requests: those each serves, every one for the rest.
                taking = {position for span in batch
                          for position in owners.get(_key(span), everyone)}
                with _serving(tags, taking):
                    done = self._forget_spans(
                        scope, authorize(), session_id, batch,
                        statement=statements[0] if statements else None,
                        seed=None if statements or stone is None else stone.seed(),
                        enforces=enforced_at)
                if done.outcome == "verified":
                    did |= taking
                    withheld += len(batch)
                    told |= self._facts(batch)
                    unattached += batch
                    sentences_held += batch
            asked_only = bool(unattached) and all(
                self._quoted_request(span) for span in unattached)
            # With no memory forgotten, no forget withholds the sentences: the judged ones are
            # marked, the request sentences are left as the benchmark rule leaves them.
            for span in carry:
                if not self._quoted_request(span):
                    marked[span.evidence_id, span.byte_start, span.byte_end] = span
            if complete and active and asks and not uncertain and not nick:
                # A memory this forget left unreadable that ties a name by the asked description
                # gives it too, as a target would: the request was answered by its sentence alone
                # ("Priya is the user's manager." under "forget my manager's name").
                lost = sorted(before - {row.memory_id for row in self._memories(scope, past=True)}
                              - set(targets))
                extra = self._asked_names(scope, lost, active)
                if extra - names:
                    names = names | self._forgotten_names(scope, given_names, extra,
                                                          uncertain=False, within=within)
                    every_name |= extra
                    name_ties = {**self._tie_words(scope, lost), **name_ties}
                    # What the grown names take is withheld before the cascade writes.
                    holds.enter_context(self._owner.withhold(scope, [
                        row.memory_id for row in self._name_readers(
                            scope, names, ties=name_ties, within=within)[0]]))
            # A request the forget by statement already ran for was cascaded by its confirmation,
            # within what its prepare named: an in-chat forget of it that forgot no memory of its
            # own takes no other, and one that forgot this Add's own takes only this Add's.
            inherited = bool(statements) and not active and not done_ids
            with _serving(tags, did or unsettled):
                cascaded = self._cascade(
                    scope, authorize, session_id,
                    [span for row in targets.values() for span in row.quotes],
                    enforces=enforced_at, names=names, ties=name_ties,
                    sentences=sentences_held,
                    allowed=fresh if statements and not active else None,
                    told=[row.statement for row in targets.values()], within=within,
                    requests=statements, modifier=self._modifier(statements),
                ) if complete and not inherited else 0
                held_rows = self._held_left(scope, heads_before) if heads_before else []
                if due:
                    # What the requests take by an Add's link goes too, any stored meanwhile and
                    # what is held apart from it since included (`_held_due`).
                    held_rows += [row for row in self._held_due(
                        scope, (), frozenset[str](), recorded=due)[1]
                        if row.memory_id not in {other.memory_id for other in held_rows}]
                for row in held_rows:
                    # The cascade took the last memory about someone, or their name: what an Add
                    # held apart from them goes too, as a plan of the forget by statement takes it.
                    held = ForgetStatementTargetV1(
                        memory_id=row.memory_id, expected_revision_id=row.revision_id,
                        expected_content_hash=IntegrityDigest(row.content_hash))
                    if self._forget(scope, authorize(), session_id, held, allowed=allowed,
                                    modifier=self._modifier(statements)).outcome == "verified":
                        cascaded += 1
        if complete and active and withheld and not (asked_only and not cascaded):
            # The request sentences went with the fact: Search reads what they asked to
            # forget from the shadow instead (``ForgetOwner.record_shadow``). Requests that
            # matched nothing, whose own sentences alone went, hide nothing more: no memory
            # the forget kept is lost without a word ("Hangzhou" of a move from Shanghai).
            # A request the forget by statement ran for adds no words to the shadow: that
            # forget's confirmation hid what it forgot, and the request's own words would hide
            # what it kept ("Alice" of "my friend's name" after Bruno's went).
            self._owner.record_shadow(scope, [asked_part(statement) for statement in active])
        if (complete and restated is None and request_id is not None and statements
                and forgets):
            # What another Add stored after this Add's messages were received was checked
            # against the scope's tombstones before these forgets wrote theirs: it is checked
            # against them now, before anything is recorded (a resend runs it all again).
            since = self._received_before(scope, request_id)
            if since is not None:
                with _serving(tags, did or unsettled):
                    swept, swept_spans, _ = self._swept(
                        scope, authorize, user_id=user_id, session_id=session_id,
                        since=_Since(since),
                        stones=self._stones(scope, self._ran_stones(forgets)),
                        skip={row.memory_id: row.revision_id for row in (
                            *current, *(row for pick in picks for row in pick[1]))},
                        own_request=request_id)
                if swept is not None:
                    calls += swept.calls
                    told |= self._facts(self._withheld_now(swept_spans))
        added = self._mark(scope, list(marked.values()))
        withdrawn_count = self._withdraw(scope, withdrawn)
        if not complete:
            return ChatForgetOutcome(forgotten=forgotten + cascaded, changed=changed,
                                     marked=added, withdrawn=withdrawn_count, calls=calls,
                                     withheld=withheld, cascaded=cascaded)
        # What it read and left stays found under the names it stamped; a memory they
        # hide all the same is reported (`_hidden`).
        bystanders = {row.memory_id for rows_ in self._name_readers(
            scope, every_name if complete and statements else names, ties=name_ties,
            within=within) for row in rows_}
        stamped, recorded = self._record_kept(
            scope, started, memories=(kept | read | bystanders) - set(targets), judged=left,
            cover=[span for row in targets.values() for span in row.quotes])
        # The request turn's own names hide what shows them too (`_hidden`'s ``asked``).
        asked_names = {self._writer.bind_content(SHADOW_PURPOSE, name)
                       for statement in statements
                       for name in shadow_terms(statement).names} if complete else set[str]()
        removed, affected = self._lost(scope, before, kept, self._hidden(
            scope, before, stamped, recorded, prior=prior, since=started, asked=asked_names))
        # The Add's answer has no separate list: a kept memory this forget changed is
        # counted with what it removed, so nothing it did is silent.
        removed |= {row.memory_id for row in affected}
        # The words of a request that matched something hide what still shows a name they give
        # (`recall._agent_scope`), but for what this Add stored: nothing the user had stored
        # leaves their list unreported.
        if confirmed or removed or told:
            removed |= self._hidden_by_words(scope, statements) & before - own
        read_seq = self._commit_seq()
        requests = self._outcomes(
            scope, said, handled, confirmed, read_seq, removed=removed - records,
            asked=asked, done_ids=done_ids, seeds=seeds, told=told, takers=takers)
        taken = len(own - {row.memory_id for row in self._memories(scope)})
        merged, taken = self._record_add(scope, request_id, requests, taken)
        return ChatForgetOutcome(forgotten=len(removed), changed=changed, marked=added,
                                 withdrawn=withdrawn_count, calls=calls, withheld=withheld,
                                 cascaded=cascaded, affected=len(affected),
                                 requests=tuple(merged), taken=taken)

    def _revised_since(self, scope: ScopeV1, memory_ids: Sequence[str], after: int) -> set[str]:
        """The memories of ``memory_ids`` a forget revised after commit ``after``: their head is
        a privacy requote written since (a trim on readable parts, or a rewording)."""
        writer = self._writer
        found: set[str] = set()
        with writer.write_scope():
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                head = None if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id) else writer.get_row(
                        "revision", item["current_revision_id"])
                if head is not None and head["op"] == "requote" and head["commit_seq"] > after:
                    found.add(memory_id)
        return found

    def _facts(self, spans: Sequence[QuoteSpanV1]) -> set[tuple[str, int, int]]:
        """The withheld sentences that state something, not a forget request."""
        return {(span.evidence_id, span.byte_start, span.byte_end) for span in spans
                if not self._quoted_request(span)}

    def _outcomes(
        self, scope: ScopeV1, statements: Sequence[str], handled: Sequence[str],
        confirmed: Mapping[int, Forgotten], read_seq: int, *, removed: Set[str],
        asked: Mapping[int, Mapping[int, _Candidate]], done_ids: Set[str],
        seeds: Mapping[str, ForgetSeedV1], told: Set[tuple[str, int, int]],
        takers: Mapping[tuple[str, int, int], Set[int]],
    ) -> list[ChatForgetRequest]:
        """What each in-chat request came to, recorded with both paths' record.

        A request's own counts are the memories its pick took and the forget removed, and
        the sentences withheld that its sentence pick took; its own words (the request
        sentence, a memory recording the request: ``removed`` leaves those out) are never
        counted. What no request took alone (the cascade, a memory whose only support
        stated the fact, a restated earlier fact, a sentence naming the asked value as
        replaced) counts with the first request that forgot something itself, else with the
        first request when it removed a memory or withheld words the user said that are no
        request (`_said_fact`): a forget that changed what the user told never reports
        ``nothing_matched`` ("from Shanghai" withheld and the move memory gone), and one that
        withheld only the request sentences or the assistant's acknowledgement of them ("Okay,
        I won't remember that your sister is pregnant.") still does. A request that forgot
        nothing itself and changed nothing is ``nothing_matched``,
        ``pending`` while the plugin's plan for it waits for confirmation, and
        ``forgotten`` with ``earlier`` when the plugin's confirmation forgot it first.
        """
        picked = {position: {row.memory_id for row in rows.values()}
                  for position, rows in asked.items()}
        mine = [len(picked.get(position, set()) & removed) for position in range(len(handled))]
        facts = [sum(1 for key in told if position in takers.get(key, ()))
                 for position in range(len(handled))]
        extra_memories = len(removed - {memory_id for ids in picked.values() for memory_id in ids})
        extra = [QuoteSpanV1(evidence_id=key[0], byte_start=key[1], byte_end=key[2])
                 for key in told if not takers.get(key)]
        extra_facts = len(extra)
        first = next((position for position in range(len(handled))
                      if mine[position] or facts[position]),
                     0 if handled and (extra_memories or any(
                         self._said_fact(span) for span in extra)) else None)
        if first is not None:
            mine[first] += extra_memories
            facts[first] += extra_facts
        requests: list[ChatForgetRequest] = []
        for position, key in enumerate(handled):
            prior = self._entry(scope, key=key)
            self._record_handled(
                scope, key, chat_seq=read_seq,
                in_chat="forgotten" if mine[position] or facts[position] else "nothing_matched",
                forgotten=mine[position], withheld=facts[position])
            entry = self._entry(scope, key=key)
            assert entry is not None
            # A request the forget by statement forgot first is reported as that forget's
            # (``earlier``) unless this Add's own forget removed memories or withheld words
            # too: then it says what it forgot anew itself, so no removal of the request's
            # turn goes unreported (a memory the confirmation left unreadable that this
            # forget's cascade takes).
            earlier = not (mine[position] or facts[position]) and (
                position in confirmed or (prior is not None and prior.statement == "forgotten"))
            status: ChatForgetStatus = (
                "forgotten" if earlier or entry.in_chat == "forgotten"
                else "pending" if entry.statement == "prepared" else "nothing_matched")
            requests.append(ChatForgetRequest(
                statement=statements[position], status=status,
                forgotten=entry.forgotten if earlier else mine[position],
                withheld=entry.withheld if earlier else facts[position],
                bundled=sum(1 for row in asked.get(position, {}).values()
                            if row.memory_id in seeds and row.memory_id in done_ids),
                earlier=earlier))
        return requests

    # Complete forget (explicit-request-v2) -----------------------------------------------
    def _complete(self) -> bool:
        """Whether this workspace forgets completely (``explicit-request-v2``)."""
        if self._complete_rule is None:
            pointer = self._writer.get_control("policy:extraction")
            if pointer is None:
                raise QuoteMemError("service_unhealthy",
                                    "Forget by statement has no released policy")
            policy = read_released_extraction_config(
                self._writer, pointer["value"]["current_release_ref"])
            self._complete_rule = policy.parameters.chat_forget == CHAT_FORGET_COMPLETE
        return self._complete_rule

    def _complete_picks(
        self, scope: ScopeV1, statements: Sequence[str], targets: Mapping[str, _Candidate],
        summaries: Set[str], sender: Send, *, phrases: Sequence[_Phrase] = (),
        veto: Callable[[str, str], Exclusion | None] | None = None,
        skip: Set[tuple[str, int, int]] = frozenset(), after: int | None = None,
        told_after: Forgotten | None = None, memory_picks: bool = True,
        against_request: bool = False,
    ) -> _Picked:
        """A complete forget's second picks: the other memories and the sentences that state it.

        Probes are the requests, the targets' statements and what the targets quote. Every
        current memory outside the targets (summary-only ones aside, which ``_restating``
        judges) sharing ``CHAT_SCAN_SHARED`` terms with a target's statement is judged against
        it; one stating it or part of it is a target too, whatever its quotes. Every readable
        sentence of the user's Evidence that shares terms with a probe, assistant replies and
        other sessions included, is judged against each request in up to ``CHAT_SCAN_CHUNKS``
        picks; the sentences picked, and every sentence that is one of these requests, are
        returned to withhold with the first forgotten memory. A sentence a target already
        quotes is left to that target's own forget.

        A complete prepare, and a complete in-chat forget, add the sentences of the Evidence
        parts near the requests' vectors (``phrases``). Each pick ``veto`` names a reason
        against, given the statement it was judged against and its text
        (`forget_match.exclusion`), is dropped. A sentence in ``skip`` (judged by an earlier
        wave of the same prepare) is not judged again; with ``after`` (the in-chat forget of a
        request its forget by statement already handled), only memories changed
        and Evidence ingested after that commit are read; with ``told_after`` (that forget
        by statement's request and confirmation time), what the user told again after it as their
        own statement, restating it, is left. Without ``memory_picks`` (a forget
        by memory id) only the sentences are judged. With ``against_request`` (a request for a
        detail), the other memories are judged against the request itself, not
        a target's statement: one that only says the thing exists or names it ("The user has
        a cat." beside "The user's orange cat is named bob.") states no value of the detail.

        Returns:
            The further memory targets, the sentences to withhold, the judge calls, every
            sentence judged or taken (each with the requests that took it) and the memories
            judged and not taken.
        """
        quoted = [span for row in targets.values() for span in row.quotes]
        probes = [*statements, *(row.statement for row in targets.values()),
                  *self._quoted(scope, quoted)]
        requests, sentences = self._scan(scope, statements, probes, quoted, phrases=phrases,
                                         after=after, told_after=told_after)
        sentences = [entry for entry in sentences
                     if (entry[0].evidence_id, entry[0].byte_start, entry[0].byte_end)
                     not in skip]
        others = [row for row in self._memories(scope, after=after)
                  if row.memory_id not in targets and row.memory_id not in summaries
                  and (told_after is None
                       or not relearns(self._tolds(row), told_after, row.statement))]
        jobs: list[tuple[str, str, list[_Candidate] | list[tuple[QuoteSpanV1, str]]]] = []
        judging: set[str] = set()
        for statement in dict.fromkeys(row.statement for row in targets.values()
                                       if memory_picks):
            if not against_request:
                if shared := _shared_terms(statement, others):
                    jobs.append(("memory", statement, shared))
                continue
            shared = [row for row in _shared_terms(statement, others)
                      if row.memory_id not in judging]
            judging |= {row.memory_id for row in shared}
            jobs += [("memory", asked, shared) for asked in statements if shared]
        size = MAX_FORGET_CANDIDATES
        for statement in statements:
            for chunk in range(0, min(len(sentences), size * CHAT_SCAN_CHUNKS), size):
                jobs.append(("sentence", statement, sentences[chunk:chunk + size]))
        requests = requests[:MAX_RESTATING_SPANS]
        taken = [_Judged(span, text, None, True) for span, text in zip(
            requests, self._quoted(scope, requests), strict=True)]
        if not jobs:
            return [], requests, 0, taken, set()

        def decide(job: tuple[str, str, list[_Candidate] | list[tuple[QuoteSpanV1, str]]]
                   ) -> ForgetPickV1:
            _, statement, rows = job
            texts = [row.statement if isinstance(row, _Candidate) else row[1] for row in rows]
            return pick_targets(statement, texts, sender, rounds=_rounds, minimal=False)

        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job)
                       for job in jobs]
            decided = [future.result() for future in futures]
        memories: dict[str, _Candidate] = {}
        read: set[str] = set()
        spans: dict[tuple[str, int, int], QuoteSpanV1] = {}
        judged: dict[tuple[str, int, int], _Judged] = {}
        takers: dict[tuple[str, int, int], set[int]] = {}
        for (kind, judged_against, rows), pick in zip(jobs, decided, strict=True):
            chosen = {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
            if kind == "memory":
                chosen -= _spared([row for row in rows if isinstance(row, _Candidate)],
                                  pick.roles)
            for i, row in enumerate(rows):
                text = row.statement if isinstance(row, _Candidate) else row[1]
                # A memory judged against a target's statement must not plainly state another
                # fact than the user's words either (another subject, the opposite claim).
                why: Exclusion | None = None
                if veto is not None and i in chosen:
                    why = veto(judged_against, text)
                    for asked in statements if kind == "memory" else ():
                        why = why or words_exclusion(asked, text)
                if kind == "memory" and isinstance(row, _Candidate):
                    read.add(row.memory_id)
                    if i in chosen and why is None:
                        memories.setdefault(row.memory_id, row)
                elif isinstance(row, tuple):
                    span = row[0]
                    key = (span.evidence_id, span.byte_start, span.byte_end)
                    target = i in chosen and why is None
                    if target:
                        spans[key] = span
                        takers.setdefault(key, set()).add(statements.index(judged_against))
                    if key not in judged or target:
                        judged[key] = _Judged(span, text, pick.roles[i], target, why)
        picked = [spans[key] for key in sorted(spans)][:MAX_RESTATING_SPANS - len(requests)]
        return (list(memories.values()), [*requests, *picked],
                sum(pick.calls for pick in decided),
                [*taken, *(replace(entry, asked=frozenset(takers.get(key, ())))
                           for key, entry in judged.items())],
                read - set(memories))

    def memory_sentences(self, scope: ScopeV1, memory_ids: Sequence[str],
                         chain: Sequence[str] = ()) -> MemorySentences:
        """The sentences a complete forget of memories by their ids withholds with them,
        as a forget by statement does: every readable sentence the judge
        finds stating one of their statements (``_complete_picks``, sentences only, judged
        against each statement), every clause naming one of their values as replaced
        (``_naming_clauses``: "不再打羽毛球了" of a change sentence no memory quotes, when the
        extraction kept only its climbing), and the assistant's echoes of them (``_echoes``)
        in the sessions of what the forget withholds, ``chain`` (the memories their forgets
        take) included. At most ``MAX_RESTATING_SPANS``, in order; with every sentence the
        judge read, so what it kept stays found (`remember_memory_plan`).

        Without the judge, what the word rules withhold is enough only when no sentence the
        judge would have read still names a forgotten value once it is withheld
        (``_unsettled``).

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer and such a
                sentence is left; the judge's own errors.
        """
        rows = {row.memory_id: row for row in self._rows(scope, memory_ids)}
        if not rows:
            return MemorySentences((), ())
        statements = list(dict.fromkeys(row.statement for row in rows.values()))
        quotes = [span for row in rows.values() for span in row.quotes]
        quoted = self._quoted(scope, quotes)
        values = [*statements, *quoted]
        # A clause is read against the statements, and against the quoted words only in a
        # script no statement is in: an English quote may bundle another fact the forget
        # keeps ("..., and my sister Mei lives in Xuhui").
        scripts = {_mostly_own(statement) for statement in statements}
        naming = [*statements, *(text for text in quoted if _mostly_own(text) not in scripts)]
        summaries = {row.memory_id for row in self._summaries(scope)}
        unjudged: QuoteMemError | None = None
        try:
            _, spans, _, judged, _ = self._complete_picks(
                scope, statements, rows, summaries, self._pick_sender(), veto=exclusion,
                memory_picks=False)
        except QuoteMemError as error:
            if error.code != "provider_unavailable":
                raise
            spans, judged, unjudged = [], [], error
        named = [*(part for entry in judged if not entry.target and entry.excluded is None
                   for part in _naming_clauses(entry.span, entry.text, naming)),
                 *self._naming_sentences(scope, naming)]
        taken = [span for row in self._rows(scope, chain) for span in row.quotes]
        echoes = self._echoes(scope, [*quotes, *taken, *spans, *named], values)
        if unjudged is not None and self._unsettled(
                scope, statements, rows, [*quotes, *taken, *named, *echoes], naming):
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not read what tells the fact") from unjudged
        named_keys = {_key(span) for span in named}
        return MemorySentences(
            tuple(list({_key(span): span for span in (*spans, *named, *echoes)}.values())[
                :MAX_RESTATING_SPANS]),
            tuple(entry for entry in judged if _key(entry.span) not in named_keys))

    def _unsettled(self, scope: ScopeV1, statements: Sequence[str],
                   rows: Mapping[str, _Candidate], withheld: Sequence[QuoteSpanV1],
                   values: Sequence[str]) -> bool:
        """Whether a sentence a judge of ``statements`` would read (``_scan``) still names one
        of the forgotten ``values`` (``forget_admission.names_value``) once ``withheld`` is, or
        is in a script no value is in, which no word rule reads: without the judge, the forget
        may not go then."""
        quoted = [span for row in rows.values() for span in row.quotes]
        probes = [*statements, *(row.statement for row in rows.values()),
                  *self._quoted(scope, quoted)]
        _, sentences = self._scan(scope, statements, probes, quoted)
        held: dict[str, list[tuple[int, int]]] = {}
        for span in withheld:
            held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        scripts = {_mostly_own(value) for value in values}
        for span, text in sentences:
            readable = readable_text(text, span.byte_start, [
                (max(low, span.byte_start), min(high, span.byte_end))
                for low, high in held.get(span.evidence_id, ())
                if low < span.byte_end and span.byte_start < high])
            if any(character.isalnum() for character in readable) and (
                    _mostly_own(readable) not in scripts or names_value(readable, values)):
                return True
        return False

    def memory_plan(self, scope: ScopeV1, memory_id: str) -> MemoryPlan:
        """What a complete forget of one memory by its id takes and withholds.

        Its forget takes its base links and the linked replacers naming the forgotten
        value by the rule; an unlinked memory a word rule nominates (``ForgetOwner.nominations``)
        only once the forget judge confirms it states or presupposes the memory's statement
        (``_confirmed``), asked once, after the sentences it withholds are known
        (``memory_sentences``).

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer, or leaves one
                contested, about a nomination or a sentence that could still tell the value;
                nothing is forgotten, and a later prepare asks again.
        """
        words = [row.statement for row in self._rows(scope, [memory_id])]
        sentences = self.memory_sentences(
            scope, [memory_id], self._owner.chains(scope, [memory_id], allowed=frozenset()))
        found = self._confirmed(scope, words, self._owner.nominations(
            scope, [memory_id], restating=sentences.spans), self._pick_sender())
        if found is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what the forget takes")
        chain = self._owner.chains(scope, [memory_id], restating=sentences.spans,
                                   allowed=found[0])
        return MemoryPlan(tuple(chain), sentences, frozenset(found[0]))

    def read_point(self) -> int:
        """The commit a prepare reads the scope after (`remember_memory_plan`)."""
        return self._commit_seq()

    def remember_memory_plan(self, scope: ScopeV1, intent_key: str, expires_at: int,
                             sentences: MemorySentences, taken: Set[str], *,
                             read_seq: int | None = None) -> None:
        """Keep what a complete forget by memory id judged and kept (`memory_sentences`) until
        its intent is confirmed, as a forget by statement keeps its plan's: the
        confirmation records it (`record_memory_plan`), so the forget's names do not hide
        from the interactive Search and the memory list a memory it read and left ("My coach
        left the Xuhui club." beside a forgotten badminton club in Xuhui). With it, the
        commit its prepare read before reading the scope (``read_seq``) and the keyed digests
        of the statements of every version of the memories it takes (``taken``), which its
        tombstones state (`memory_swept`)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            stones = {writer.bind_content(STONE_PURPOSE, row["snapshot"]["statement"])
                      for memory_id in sorted(taken)
                      for row in txn.pages(RevisionRows(memory_id=memory_id))}
        self._remember_kept(scope, self._memory_plan(intent_key), expires_at,
                            {row.memory_id for row in self._memories(scope)} - set(taken),
                            sentences.judged, read_seq=read_seq, stones=stones)

    def memory_swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, intent_key: str, outcome: ForgetOutcome,
    ) -> None:
        """Check, after a complete forget by memory id, what was stored after its prepare read
        the scope against the tombstones it enforces, as an Add's own check judges what it
        stored (`_swept`), and forget what restates one; the forget's receipt is returned
        only after this. Its read point is the commit its prepare kept
        (`remember_memory_plan`), else the time and ``erase_epoch`` its intent was issued at;
        its tombstones are those its run named and those stating a statement its plan kept
        the digest of, each from the forget's admission. A repeated confirmation checks
        again: the finished forget names no tombstone then, so it also takes those the
        forget's run created (`_earlier_stones`), which a plan kept without digests (an
        entry evicted or cut short) still finds.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer; the forget's
                own errors.
        """
        writer = self._writer
        record = self._planned(scope, self._memory_plan(intent_key))
        with writer.write_scope():
            run = writer.get_row("run", outcome.controller_run_id)
            stored = writer.get_control(intent_key)
            at = 0 if run is None else cast(int, run["created_at"])
            times = dict.fromkeys(outcome.tombstone_ids, at)
            if record.stones:
                txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                for row in opened_tombstones(writer, txn.pages(TombstoneRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        after_tombstone_seq=0))):
                    if row["statement"] and writer.bind_content(
                            STONE_PURPOSE, row["statement"]) in record.stones:
                        times[row["object_id"]] = at
        intent = None if stored is None else ForgetIntentV1.model_validate(stored["value"])
        if not outcome.tombstone_ids and intent is not None and intent.memory_id is not None:
            for stone_id, created in self._earlier_stones(
                    scope, [intent.memory_id], epoch=intent.erase_epoch)[0].items():
                times.setdefault(stone_id, created)
        if record.read_seq is not None:
            since = _Since(record.read_seq)
        elif intent is not None:
            since = _Since(None, intent.issued_at, intent.erase_epoch)
        else:
            return
        self._swept(scope, authorize, user_id=user_id, session_id=session_id, since=since,
                    stones=self._stones(scope, times))

    def record_memory_plan(self, scope: ScopeV1, intent_key: str, started: int) -> None:
        """Record, after a complete forget by memory id that began at ``started``, what its
        prepare judged and kept (`remember_memory_plan`)."""
        self._record_kept(scope, started, plan=self._memory_plan(intent_key))

    def _memory_plan(self, intent_key: str) -> ContentBindingDigest:
        """The key a forget by memory id keeps its judgments under: its intent's."""
        return self._writer.bind_content("forget-memory-plan", intent_key)

    def _naming_sentences(self, scope: ScopeV1, words: Sequence[str], *,
                          forgotten: Sequence[str] = ()) -> list[QuoteSpanV1]:
        """The clauses of every readable sentence of the scope, the user's and the assistant's,
        that name a value of ``words`` as one replaced, ended or left (``_naming_clauses``, with
        what the targets forget: ``forgotten``): a complete forget withholds them whether or
        not its judge read the sentence ("Since the move I go climbing at a gym near West Lake
        instead of playing badminton." shares only the value word with the user's "I play
        badminton every Saturday morning")."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                          scope_id=scope.scope_id))
                    if row["state"] == "active"]
        found: list[QuoteSpanV1] = []
        for row in rows:
            text: str = row["text"]
            held = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            for start, end in request_sentences(text):
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                last = row["byte_start"] + len(text[:end].encode("utf-8"))
                sentence = text[start:end]
                if _covered(first, last, held) or is_request(sentence, complete=True):
                    continue
                # Only the readable bytes are read: a withheld word names nothing again.
                sentence = readable_text(sentence, first, [
                    (max(low, first), min(high, last)) for low, high in held
                    if first < high and low < last])
                span = QuoteSpanV1(evidence_id=row["object_id"], byte_start=first, byte_end=last)
                found += [part for part in _naming_clauses(span, sentence, words,
                                                           forgotten=forgotten)
                          if not _covered(part.byte_start, part.byte_end, held)]
        return found

    def _target_texts(self, targets: Mapping[str, _Candidate]) -> list[str]:
        """What the ``targets`` forget: their statements and the words their quotes hold."""
        return [*(row.statement for row in targets.values()), *(
            text for text in self._quote_texts([span for row in targets.values()
                                                for span in row.quotes]) if text)]

    def _echoed(self, scope: ScopeV1, statements: Sequence[str],
                targets: Mapping[str, _Candidate], bundles: Set[str]) -> list[str]:
        """What the assistant's echoes are read against (``_echoes``): the user's words, and
        the statements and quoted words of the targets that are no bundle (a bundle's other
        fact is not forgotten)."""
        own = [row for row in targets.values() if row.memory_id not in bundles]
        return [*statements, *(row.statement for row in own),
                *self._quoted(scope, [span for row in own for span in row.quotes])]

    def _echoes(self, scope: ScopeV1, withheld: Sequence[QuoteSpanV1],
                values: Sequence[str]) -> list[QuoteSpanV1]:
        """The clauses of the assistant's replies, in the sessions of the Evidence a complete
        forget withholds (``withheld``), that say nothing but the forgotten fact
        (``forget_admission.echoes``): "Shanghai" of "Shanghai, noted." once "I live in
        Shanghai." is forgotten, never "数据平台开发很有意思" for a forgotten interview at
        青川数据. Such an echo states the fact as the user's sentence did;
        a reply saying more is the judge's to read, as every sentence is. A clause already
        withheld, or inside ``withheld``, is left out."""
        writer = self._writer
        with writer.write_scope():
            sessions = {row["session_id"] for evidence_id in {span.evidence_id
                                                              for span in withheld}
                        if (row := _evidence(writer, evidence_id)) is not None}
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                          scope_id=scope.scope_id))
                    if row["state"] == "active" and row["kind"] == "assistant_message"
                    and row["session_id"] in sessions]
        planned: dict[str, list[tuple[int, int]]] = {}
        for span in withheld:
            planned.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        found: list[QuoteSpanV1] = []
        for row in rows:
            text: str = row["text"]
            held = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            held += planned.get(row["object_id"], [])
            start = 0
            for end in [*(match.start() for match in _CLAUSE_MARKS.finditer(text)), len(text)]:
                clause = text[start:end]
                lead = start + len(clause) - len(clause.lstrip())
                body = clause.strip()
                # "Badminton on Saturdays and a job at Tencent": each conjunct on its own.
                at = 0
                for cut in [*(match for match in _CONJUNCTS.finditer(body)), None]:
                    piece = body[at:cut.start() if cut is not None else len(body)]
                    part = piece.strip()
                    if part and echoes(part, values):
                        offset = lead + at + len(piece) - len(piece.lstrip())
                        first = row["byte_start"] + len(text[:offset].encode("utf-8"))
                        last = first + len(part.encode("utf-8"))
                        if not _covered(first, last, held):
                            found.append(QuoteSpanV1(evidence_id=row["object_id"],
                                                     byte_start=first, byte_end=last))
                    if cut is not None:
                        at = cut.end()
                start = end + 1
        return found

    def _scan(
        self, scope: ScopeV1, statements: Sequence[str], probes: Sequence[str],
        quoted: Sequence[QuoteSpanV1], *, phrases: Sequence[_Phrase] = (),
        after: int | None = None, told_after: Forgotten | None = None,
    ) -> tuple[list[QuoteSpanV1], list[tuple[QuoteSpanV1, str]]]:
        """The user's sentences that are these requests, and the sentences to judge.

        Every sentence of the scope's active Evidence is read. A sentence that is a forget
        request is one of these requests (its asked statement is one of ``statements``, a
        named speaker's prefix aside), taken whole unless already withheld, even where a
        memory recording it keeps a name readable, or another request, never a candidate.
        Any other sentence overlapping a withheld range or a target's quote is skipped. Any
        other sentence sharing ``CHAT_SCAN_SHARED`` `content_terms` with a probe (all of a short
        probe's) is a candidate, ranked by the largest share of a probe's terms it holds; so
        is one naming a shadow name of a probe (`recall_agent.shadow_terms`), after those
        (``NAMED_SHARE``): the forget's names hide every sentence it did not judge and keep
        (`recall_agent.forget_shadowed`), so it judges what they would hide. Given
        ``phrases``, the requests' vectors, every other sentence of every part at
        ``DENSE_FLOOR`` or more to one of them is a candidate too, nearest part first: a fact
        told in another language than the request shares no term with it. Of the
        ``CHAT_SCAN_CHUNKS * MAX_FORGET_CANDIDATES`` places, those by vector take up to half,
        those by terms the rest, and either takes what the other leaves; they are returned
        with their text. With ``after``, only the parts ingested after that commit are read;
        with ``told_after``, a sentence the user told as their own statement after it,
        restating it, is no candidate.
        """
        wanted = [terms for probe in probes if (terms := content_terms(probe))]
        # Every sentence naming a name the forget's shadow will hold is read, so what that
        # name hides from the interactive Search is what the judge took or never saw, not
        # what it would have kept (a correction naming the old city).
        named = {name for probe in probes for name in shadow_terms(probe).names}
        asked = {asked_part(statement) for statement in statements}
        held_quotes: dict[str, list[tuple[int, int]]] = {}
        for span in quoted:
            held_quotes.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                          scope_id=scope.scope_id))
                    if row["state"] == "active"
                    and (after is None or row["ingested_commit_seq"] > after)]
        complete = self._complete()
        near: dict[str, float] = {}
        for phrase in phrases:
            for row in rows:
                # A complete forget reads a part an earlier forget withheld bytes of by its
                # remainder's vector (``ForgetRemainderV1``), never by the stored one.
                vector = (stored_remainder(row) if complete and row["withheld_spans"]
                          else row["embedding"])
                if vector is not None and row["embedding_space"] == phrase.space and any(
                        vector) and (score := cosine(phrase.vector, unit_vector(vector))
                                     ) >= max(DENSE_FLOOR, near.get(row["object_id"], 0.0)):
                    near[row["object_id"]] = score
        requests: list[QuoteSpanV1] = []
        found: list[tuple[float, QuoteSpanV1, str]] = []
        dense: list[tuple[float, QuoteSpanV1, str]] = []
        for row in rows:
            text: str = row["text"]
            withheld = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            quotes = held_quotes.get(row["object_id"], [])
            held = [*withheld, *quotes]
            # A request sentence, as the plugins split a message ("... Dr. Sato."), is never
            # judged; it is taken when it asks one of these requests, only as far as the
            # request goes: a clear replacement said after it ("..., I live at 27 Birch Lane
            # now.") stays (`request_reach`).
            asking_ranges: list[tuple[int, int]] = []
            for start, end in request_sentences(text):
                sentence = text[start:end]
                if not is_request(sentence, complete=True):
                    continue
                asking_ranges.append((start, end))
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                stop = start + (request_reach(sentence) or len(sentence))
                last = row["byte_start"] + len(text[:stop].encode("utf-8"))
                if not _covered(first, last, withheld) and any(
                        statement == own or statement.endswith(f": {own}")
                        for own in map(asked_part, requested(sentence, complete=True))
                        for statement in asked):
                    requests.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=first,
                                                byte_end=last))
            for start, end in request_sentences(text):
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                last = row["byte_start"] + len(text[:end].encode("utf-8"))
                sentence = text[start:end]
                span = QuoteSpanV1(evidence_id=row["object_id"], byte_start=first, byte_end=last)
                if any(low < end and start < high for low, high in asking_ranges):
                    continue
                if any(first < high and low < last for low, high in held):
                    # A complete forget judges the readable rest of a sentence an earlier
                    # forget withheld part of, as Search finds it (its remainder), never the
                    # withheld bytes: "... moved to Xiamen, and I live in Xiamen now."
                    if not complete or _covered(first, last, withheld) or any(
                            first < high and low < last for low, high in quotes):
                        continue
                    sentence = readable_text(sentence, first, [
                        (max(low, first), min(high, last)) for low, high in withheld
                        if first < high and low < last])
                # What a message making a forget request says besides restates nothing anew.
                if told_after is not None and restates(told_quote(
                        _Part.of(row), first, last, asserts), told_after) and not (
                        row["role"] == "user" and requested(row["text"], complete=True)):
                    continue
                terms = content_terms(sentence)
                share = max((len(terms & probe) / len(probe) for probe in wanted
                             if len(terms & probe) >= min(CHAT_SCAN_SHARED, len(probe))),
                            default=0.0)
                if not share and named and not named.isdisjoint(sparse_terms(sentence)):
                    share = NAMED_SHARE
                if share:
                    found.append((share, span, sentence))
                elif row["object_id"] in near:
                    dense.append((near[row["object_id"]], span, sentence))
        found.sort(key=lambda entry: (-entry[0], entry[1].evidence_id, entry[1].byte_start))
        dense.sort(key=lambda entry: (-entry[0], entry[1].evidence_id, entry[1].byte_start))
        bound = CHAT_SCAN_CHUNKS * MAX_FORGET_CANDIDATES
        by_vector = min(len(dense), max(bound // 2, bound - len(found)))
        return requests, [(span, sentence) for _, span, sentence in
                          (*found[:bound - by_vector], *dense[:by_vector])]

    def _said_fact(self, span: QuoteSpanV1) -> bool:
        """Whether a span lies in a user message and is no forget request."""
        writer = self._writer
        with writer.write_scope():
            row = _evidence(writer, span.evidence_id)
        return row is not None and row["role"] == "user" and not self._quoted_request(
            span)

    def _quoted_request(self, span: QuoteSpanV1) -> bool:
        """Whether a sentence span is a forget request (a complete forget reads the ``agent``
        mode's forms too: "别记我小时候住哪了")."""
        writer = self._writer
        with writer.write_scope():
            row = _evidence(writer, span.evidence_id)
        if row is None:
            return False
        raw = row["text"].encode("utf-8")
        return is_request(raw[span.byte_start - row["byte_start"]:
                              span.byte_end - row["byte_start"]].decode("utf-8", "replace"),
                          complete=self._complete())

    def _relearned(
        self, scope: ScopeV1, request_id: str, sender: Send,
    ) -> tuple[list[_Candidate], list[QuoteSpanV1], _Stone | None, int, dict[str, int]]:
        """What one Add restated of a forgotten statement: its memories, its sentences, the
        tombstone the first sentence restates, the judge calls, and for each memory the
        admission time of the forget its tombstone records (the forget enforced on it:
        `ForgetOwner.prepare`'s ``enforces``).

        The Add's memories are the current ones changed since its earliest Evidence was
        ingested; its sentences are the readable sentences of its own Evidence, user and
        assistant alike, so a restatement the extraction stored nowhere (a question about the
        forgotten fact, an acknowledgement of the forget) is found too. A memory whose
        statement is a tombstone's statement word for word (an entity forgotten with its last
        memory is minted anew, so the tombstone's own key no longer matches) is taken
        without a vote. Each other memory or sentence that restates a tombstone's statement
        (`_restates`), or whose vector (a sentence's: its Evidence part's) is at
        ``DENSE_FLOOR`` or more to the tombstone's (a restatement in another language), is
        judged against it, the ``MAX_FORGET_CANDIDATES`` nearest in one pick, and taken when
        it states it or part of it and states no other fact (`forget_match.exclusion`):
        ``RELEARN_PICKS`` tombstones at most, those restated in words first, then the nearest.
        No tombstone, no Evidence of the Add or no such memory or sentence makes no call.

        What the user told again after a tombstone's forget, as their own statement restating
        it (``core/relearn.py``: a dated user sentence received and dated after
        it, no forget request, no memory cue, no question, whose words state the tombstone; a
        memory one of whose support groups is only such sentences, or is such sentences
        stating the memory in full while it tells part of the tombstone), is never taken
        for that tombstone: the user says it now. The assistant's text, the request and its quoted
        words, a question, anything undated or dated before the forget, and a later sentence
        about something else still are.
        """
        stones = self._tombstones(scope)
        if not stones:
            return [], [], None, 0, {}
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = list(_evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id)))
        if not parts:
            return [], [], None, 0, {}
        written = self._memories(scope, after=max(
            0, min(row["ingested_commit_seq"] for row in parts) - 1))
        found, spans, seeded, calls, enforced = self._restated(
            stones, self._entries(written, parts), sender, asked=_asking(parts))
        return list(found.values()), spans, seeded, calls, enforced

    def _entries(self, written: Sequence[_Candidate],
                 parts: Iterable[Mapping[str, object]]) -> list[_Entry]:
        """What a relearn check judges: each memory, then each readable sentence of each
        active Evidence part, with its text, unit vector and space (a sentence's: its part's)
        and what each says as the user's own statement (`_tolds`, `told_quote`)."""
        rest: list[_Entry] = [
            (row, row.statement, unit_vector(row.vector) if row.vector else None, row.space,
             self._tolds(row))
            for row in written]
        for part in parts:
            if part["state"] != "active":
                continue
            embedding = cast(Sequence[float], part["embedding"])
            unit = unit_vector(embedding) if any(embedding) else None
            readable = _Part.of(part)
            for span, text in self._readable(part):
                rest.append(((span, text), text, unit, cast(str, part["embedding_space"]),
                             [told_quote(readable, span.byte_start, span.byte_end, asserts)]))
        return rest

    def _restated(
        self, stones: Sequence[_Stone], rest: Sequence[_Entry], sender: Send, *,
        asked: Callable[[Sequence[str], _Stone], bool], picks: int | None = RELEARN_PICKS,
    ) -> tuple[dict[str, _Candidate], list[QuoteSpanV1], _Stone | None, int, dict[str, int]]:
        """What of ``rest`` restates one of ``stones``, as a relearn check judges it
        (`_relearned`): the memories (by id), the sentences, the tombstone the first sentence
        restates, the judge calls, and for each memory the tombstone's time.

        A memory whose statement is a tombstone's statement word for word is taken without a
        vote. Each other entry restating a tombstone's statement (`_restates`), or whose
        vector is at ``DENSE_FLOOR`` or more to the tombstone's, is judged against it, and
        taken when the judge finds it states it or part of it and it states no other fact
        (`forget_match.exclusion`). What the user told again after a tombstone's time, as
        their own statement restating it (`relearns`), is never taken for it, unless every
        part it lies in is a message asking to forget it (``asked``). With ``picks``, the
        ``MAX_FORGET_CANDIDATES`` nearest entries of each of that many tombstones are judged,
        those restated in words first; without, every scored entry of every tombstone is, in
        picks of ``MAX_FORGET_CANDIDATES``, each entry once per tombstone.
        """
        exact = {_words(stone.statement): stone for stone in stones}
        found: dict[str, _Candidate] = {}
        enforced: dict[str, int] = {}
        for entry, _, _, _, when in rest:
            if isinstance(entry, _Candidate) and (
                    stone := exact.get(_words(entry.statement))) is not None and (
                    not relearns(when, stone.forgotten(), entry.statement)
                    or asked([span.evidence_id for span in entry.quotes], stone)):
                found[entry.memory_id] = entry
                enforced[entry.memory_id] = stone.created_at
        rest = [item for item in rest
                if not (isinstance(item[0], _Candidate) and item[0].memory_id in found)]
        scored: dict[str, list[tuple[float, int]]] = {}
        for stone in stones:
            terms, vector = content_terms(stone.statement), stone.unit
            forgotten = stone.forgotten()
            for position, (entry, text, unit, space, when) in enumerate(rest):
                # A memory the user's later words state in full is relearned for the part
                # of the tombstone it tells; a sentence only when its words restate it.
                if relearns(when, forgotten,
                            text if isinstance(entry, _Candidate) else None) and not asked(
                        [span.evidence_id for span in entry.quotes]
                        if isinstance(entry, _Candidate) else [entry[0].evidence_id], stone):
                    continue
                score = _LEXICAL if _restates(text, [terms, *stone.facts]) else (
                    cosine(vector, unit) if vector is not None and unit is not None
                    and space == stone.space else 0.0)
                if score >= DENSE_FLOOR:
                    scored.setdefault(stone.statement, []).append((score, position))
        by_statement = {stone.statement: stone for stone in stones}
        ranked = sorted(scored.items(), key=lambda entry: -max(score for score, _ in entry[1]))
        jobs: list[tuple[_Stone, list[int]]] = []
        for statement, rows in (ranked if picks is None else ranked[:picks]):
            order = [position for _, position in sorted(
                rows, key=lambda entry: (-entry[0], entry[1]))]
            jobs += [(by_statement[statement], order[start:start + MAX_FORGET_CANDIDATES])
                     for start in range(0, len(order) if picks is None else 1,
                                        MAX_FORGET_CANDIDATES)]
        if not jobs:
            return found, [], None, 0, enforced

        def decide(job: tuple[_Stone, list[int]]) -> ForgetPickV1:
            return pick_targets(job[0].statement, [rest[position][1] for position in job[1]],
                                sender, rounds=_rounds, minimal=False)

        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job)
                       for job in jobs]
            decided = [future.result() for future in futures]
        spans: dict[tuple[str, int, int], QuoteSpanV1] = {}
        seeded: _Stone | None = None
        for (stone, positions), pick in zip(jobs, decided, strict=True):
            for i in sorted({*pick.targets, *(i for i, role in enumerate(pick.roles)
                                              if role in _PARTS)}):
                entry, text, _, _, _ = rest[positions[i]]
                if exclusion(stone.statement, text) is not None:
                    continue
                if isinstance(entry, _Candidate):
                    found.setdefault(entry.memory_id, entry)
                    enforced.setdefault(entry.memory_id, stone.created_at)
                else:
                    spans.setdefault((entry[0].evidence_id, entry[0].byte_start,
                                      entry[0].byte_end), entry[0])
                    seeded = seeded or stone
        return (found, [spans[key] for key in sorted(spans)], seeded,
                sum(pick.calls for pick in decided), enforced)

    def _stored_since(
        self, scope: ScopeV1, since: _Since, *, skip: Mapping[str, str] = MappingProxyType({}),
        own_request: str | None = None,
    ) -> tuple[list[_Candidate], list[dict[str, Any]]]:
        """What was stored in the scope after a forget read it (``since``), which no Add's own
        relearn check judged against that forget's tombstones: the current memories a
        transaction after its commit changed (with no commit read, those whose head was
        recorded since its time or written by a Run admitted since its ``erase_epoch``), and
        the active Evidence parts ingested after its commit, with the parts of the requests
        those memories quote. A memory whose head a forget wrote (a requote, a rewording) is
        none, nor one still at the revision the forget read (``skip``), nor one every quote
        of which lies in the Add ``own_request`` (the in-chat forget's own, which its
        first check judges); nor is a part of that Add."""
        writer = self._writer
        rows = self._memories(scope, after=since.seq)
        memories: list[_Candidate] = []
        requests: set[tuple[str, str]] = set()
        runs: dict[str, dict[str, Any] | None] = {}

        def run_of(run_id: str) -> dict[str, Any] | None:
            if run_id not in runs:
                runs[run_id] = writer.get_row("run", run_id)
            return runs[run_id]

        with writer.write_scope():
            for row in rows:
                if skip.get(row.memory_id) == row.revision_id:
                    continue
                head = writer.get_row("revision", row.revision_id)
                if head is None:
                    continue
                run = run_of(head["origin_run_id"])
                if run is not None and run["run_kind"] == "forget":
                    continue
                if since.seq is None and not (
                        head["recorded_at"] >= since.at or run is None or (
                            (admitted := run.get("admitted_erase_epoch")) is not None
                            and admitted > since.epoch)):
                    continue
                sources = {(cast(str, part["session_id"]), cast(str, part["request_id"]))
                           for span in row.quotes
                           if (part := _evidence(writer, span.evidence_id)) is not None}
                if own_request is not None and sources and all(
                        request == own_request for _, request in sources):
                    continue
                memories.append(row)
                requests |= sources
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            # Only the parts selected are opened (`original_rows`).
            parts = list(original_rows(writer, (
                part for part in txn.pages(EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if part["state"] == "active" and part["request_id"] != own_request and (
                    (since.seq is not None and part["ingested_commit_seq"] > since.seq)
                    or (part["session_id"], part["request_id"]) in requests))))
        return memories, parts

    def _swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, since: _Since, stones: Sequence[_Stone],
        skip: Mapping[str, str] = MappingProxyType({}), own_request: str | None = None,
    ) -> tuple[ChatForgetOutcome | None, list[QuoteSpanV1], list[_Entry]]:
        """Check what was stored after a forget read the scope (`_stored_since`) against the
        tombstones it enforces (``stones``, each at that forget's time at the earliest), as
        an Add's own relearn check judges its memories and sentences (`_restated`, every
        scored entry, each once per tombstone), and forget what restates one as that check
        forgets a relearned restatement (`_chat_forget`'s ``restated``). Returns what that
        forget did (None when nothing restated a tombstone), the sentences it took, and what
        was judged.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick got fewer than two answered
                votes; the forget's own errors. Running it again judges the same entries.
        """
        if not stones:
            return None, [], []
        memories, parts = self._stored_since(scope, since, skip=skip, own_request=own_request)
        entries = self._entries(memories, parts)
        if not entries:
            return None, [], entries
        found, spans, seeded, calls, enforced = self._restated(
            stones, entries, self._pick_sender(), asked=_asking(parts), picks=None)
        spans = [span for span in spans if not self._told_new(span)]
        if not found and not spans:
            return None, [], entries
        done = self._chat_forget(
            scope, authorize, user_id=user_id, session_id=session_id, statements=(),
            restated=_Restated(tuple(found.values()), tuple(spans), seeded, calls,
                               MappingProxyType(dict(enforced))))
        return done, spans, entries

    def _stones(self, scope: ScopeV1, times: Mapping[str, int]) -> list[_Stone]:
        """The tombstones of ``times`` (id: the time a forget enforced it from) as a relearn
        check reads them, each dated at that time at the earliest: a tombstone a forget
        reused is enforced from that forget's admission, so a restatement stored before it
        is no statement told again after it."""
        writer = self._writer
        found: dict[str, _Stone] = {}
        with writer.write_scope():
            rows = [row for stone_id in sorted(times)
                    if (row := writer.get_row("tombstone", stone_id)) is not None
                    and row["scope_id"] == scope.scope_id]
            for row in opened_tombstones(writer, rows):
                at = max(row["created_at"], times[row["object_id"]])
                if row["statement"] and (row["statement"] not in found
                                         or at > found[row["statement"]].created_at):
                    found[row["statement"]] = _Stone(
                        row["statement"], tuple(row["embedding"]), row["embedding_space"],
                        at, row["entity_id"])
        return list(found.values())

    def _ran_stones(self, ran: _Ran) -> dict[str, int]:
        """The tombstones the forgets ``ran`` enforce, each with the time it is enforced
        from: the admission of the forget that enforces it, or of the earlier forget it
        enforces again (``enforces``: a relearned restatement's)."""
        writer = self._writer
        times: dict[str, int] = {}
        with writer.write_scope():
            for done, enforces in ran:
                run = writer.get_row("run", done.controller_run_id)
                at = enforces if enforces is not None else (
                    0 if run is None else cast(int, run["created_at"]))
                for stone_id in done.tombstone_ids:
                    times[stone_id] = max(times.get(stone_id, 0), at)
        return times

    def _request_tag(self, scope: ScopeV1, key: str) -> ContentBindingDigest:
        """The keyed digest the forgets run for one request carry (``ForgetIntentV1.requests``):
        ``key`` names it as its running operation does (`_handled_key`, `ErasureGate.operation`)."""
        return self._writer.bind_content("forget-statement-request", {
            "scope": scope.scope_id, "request": key})

    def _request_tags(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                      ) -> tuple[ContentBindingDigest, ...]:
        """The keyed digests a statement confirmation's forgets carry: its plan's, the same
        for every attempt, and, for a complete forget, the request's the plan was prepared for
        (its handled record, `_entry`), which an in-chat forget of that request carries too
        (`chat_forget`): the confirmation joins it as the one operation of the request."""
        plan = self._writer.bind_content("forget-statement-confirmation", {
            "scope": scope.scope_id, "plan": request.plan_binding})
        entry = self._entry(scope, asked=_asked_of(request)) if self._complete() else None
        return (plan,) if entry is None else (plan, self._request_tag(scope, entry.request))

    def _own_intents(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                     ) -> list[tuple[str, ForgetIntentV1]]:
        """The consumed intents of a statement confirmation's own forgets, with their keys:
        its sentences' (``span_intent``) and, prepared at its ``erase_epoch`` or later, those
        run for it (`_request_tags`: its attempts' and an in-chat forget's of its request)
        and those of its targets. A forget another request ran of anything else is not one
        of them."""
        writer = self._writer
        targets = {target.memory_id for target in request.targets}
        tags = set(self._request_tags(scope, request))
        prefix = f"intent:{scope.scope_id}:"
        found: dict[str, ForgetIntentV1] = {}
        with writer.write_scope():
            if request.span_intent is not None and (
                    stored := writer.get_control(request.span_intent)):
                value = ForgetIntentV1.model_validate(stored["value"])
                if value.state == "consumed":
                    found[request.span_intent] = value
            after = prefix
            while True:
                page = writer.indexed_reader().forget_intents(after=after, limit=MAX_PAGE_SIZE)
                for row in page:
                    key = cast(str, row["key"])
                    if not key.startswith(prefix):
                        break
                    # Only the intents it selects are validated: the scope's other forgets
                    # cost a lookup each.
                    raw = cast(dict[str, Any], row["value"])
                    if raw.get("state") != "consumed" or not (
                            raw.get("memory_id") in targets
                            or not tags.isdisjoint(raw.get("requests", ()))):
                        continue
                    value = ForgetIntentV1.model_validate(raw)
                    if value.erase_epoch >= request.erase_epoch and (
                            value.memory_id in targets or not tags.isdisjoint(value.requests)):
                        found[key] = value
                else:
                    if len(page) == MAX_PAGE_SIZE:
                        after = cast(str, page[-1]["key"])
                        continue
                break
        return list(found.items())

    def _earlier_stones(
        self, scope: ScopeV1, targets: Iterable[str], *, epoch: int,
        intents: Sequence[tuple[str, ForgetIntentV1]] = (),
    ) -> tuple[dict[str, int], list[int]]:
        """The tombstones created by the forgets of ``targets`` (memory ids) admitted at
        ``epoch`` or later and by the forgets the consumed ``intents`` admitted, each with its
        forget's admission, and the admissions of those forgets: what an earlier attempt of a
        confirmation forgot. A tombstone such a forget reused is not named by it."""
        writer = self._writer
        times: dict[str, int] = {}
        admitted_at: dict[str, int] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            runs = [run for target in dict.fromkeys(targets)
                    for run in txn.pages(ScopedRunRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        run_kind="forget", target_id=target))
                    if (admitted := run.get("admitted_erase_epoch")) is not None
                    and admitted >= epoch]
            runs += [run for key, value in intents
                     if (run := admitted_worker(writer, scope, key, value)) is not None]
            for run in runs:
                if run["object_id"] in admitted_at:
                    continue
                admitted_at[run["object_id"]] = run["created_at"]
                for row in txn.pages(ForgetTombstoneRows(forget_run_id=run["object_id"])):
                    times[row["object_id"]] = max(times.get(row["object_id"], 0),
                                                  run["created_at"])
        return times, list(admitted_at.values())

    def _received_before(self, scope: ScopeV1, request_id: str) -> int | None:
        """The commit before an Add's first message was received (`_relearned`'s bound), or
        None when none was."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            seqs = [cast(int, row["ingested_commit_seq"]) for row in _evidence_pages(
                txn, EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                                  request_id=request_id))]
        return max(0, min(seqs) - 1) if seqs else None

    def _withheld_now(self, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
        """The spans a forget withholds now."""
        with self._writer.write_scope():
            return [span for span in spans if self._forget_withheld(span)]

    def _reused(self, intents: Sequence[tuple[str, ForgetIntentV1]]) -> bool:
        """Whether a forget an earlier attempt of a confirmation ran (one of its consumed
        ``intents``, `_own_intents`) reused a tombstone it did not create: its receipt counts
        more tombstones than it created, or cannot be read yet."""
        writer = self._writer
        with writer.write_scope():
            for controller in dict.fromkeys(
                    value.controller_run_id for _, value in intents
                    if value.controller_run_id is not None):
                run = writer.get_row("run", controller)
                if run is None or run["status"] in ("failed", "manual_attention"):
                    continue
                if run["status"] != "succeeded" or run["result_ref"] is None:
                    return True
                index = ErasureReceiptResultIndexV1.model_validate(writer.read_logical(
                    run["result_ref"], "result_index").model_dump(mode="json"))
                kept = ForgetReceiptV3.model_validate(writer.read_logical(
                    index.erasure_receipt_ref, "receipt").model_dump(mode="json"))
                retention = kept.internal_retention
                if retention.tombstones > retention.tombstones_created:
                    return True
        return False

    def _left_restating(self, scope: ScopeV1, entries: Sequence[_Entry], named: Set[str],
                        before: int) -> bool:
        """Whether an entry still readable restates, in words or by vector (``DENSE_FLOOR``),
        a tombstone of the scope outside ``named`` older than ``before``: one a repeated
        confirmation's earlier attempt may have reused, which it cannot name."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in txn.pages(TombstoneRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, after_tombstone_seq=0))
                if row["object_id"] not in named and row["created_at"] < before]
            opened = list(opened_tombstones(writer, rows))
            current = {row.memory_id for row in self._memories(scope)}
            live = [entry for entry in entries
                    if (entry[0].memory_id in current if isinstance(entry[0], _Candidate)
                        else not self._forget_withheld(entry[0][0]))]
        for row in opened:
            if not row["statement"]:
                continue
            stone = _Stone(row["statement"], tuple(row["embedding"]), row["embedding_space"])
            terms, vector = content_terms(stone.statement), stone.unit
            if any(_restates(text, [terms]) or (
                    vector is not None and unit is not None and space == stone.space
                    and cosine(vector, unit) >= DENSE_FLOOR)
                   for _, text, unit, space, _ in live):
                return True
        return False

    def _attempt_stones(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, ran: _Ran,
    ) -> tuple[dict[str, int], list[int], list[tuple[str, ForgetIntentV1]]]:
        """The tombstones a statement confirmation enforces, each with the time it is
        enforced from: those its forgets ``ran`` enforce (`_ran_stones`) and those its own
        earlier forgets created (`_earlier_stones` of `_own_intents`); the admissions of those
        earlier forgets, and their intents. The tombstone of the user's words an earlier
        attempt wrote alone (`_seed_words`) is not one of them: each attempt reads the words
        again (`_earlier_words`), dated as the first attempt dated them."""
        own = [(key, value) for key, value in self._own_intents(scope, request)
               if not value.seed_only]
        times = self._ran_stones(ran)
        earlier, admitted_at = self._earlier_stones(
            scope, [target.memory_id for target in request.targets],
            epoch=request.erase_epoch, intents=own)
        for stone_id, at in earlier.items():
            times.setdefault(stone_id, at)
        return times, admitted_at, own

    def _confirm_swept(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        ran: _Ran, outcomes: Sequence[ForgetStatementOutcomeV1],
        words: Callable[[], ForgetSeedV1 | None],
    ) -> tuple[list[QuoteSpanV1], bool, tuple[_Stone, tuple[str, ...]] | None]:
        """Check what was stored after a confirmation's prepare read the scope against the
        tombstones the confirmation enforces (`_swept`): the sentences it took, whether
        something may still state what it forgot unchecked (it restates a tombstone a
        repeated confirmation cannot name, or it is left readable while no words check it for
        a target only other requests took, `_earlier_words`), and the tombstone of the user's
        words the confirmation keeps with the Evidence it cites, when only other requests'
        forgets took a target (`_seed_words`).

        Its read point is the commit its prepare read before it read the scope's memories
        (``ForgetHandledEntryV1.statement_seq``) while that prepare is the request's latest;
        otherwise its clock and ``erase_epoch`` (`_Since`). Its tombstones are those its
        forgets enforce, each from the time its forget was admitted, and those its own
        earlier forgets created (`_own_intents`): its targets', its sentences' and its
        cascade's, and those of an in-chat forget of its request, never another request's.
        A target a forget took before this attempt is checked against the user's words too
        (`_earlier_words`, ``words`` giving the attempt's `_plan_words`), as its own forget
        tombstones them or the target. Every attempt takes the same ones. A memory still at
        the revision its prepare read is not judged again.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer; the same
                confirmation sent again judges the same memories and sentences against the
                same tombstones.
        """
        since_ms = request.expires_at - INTENT_TTL_MS
        times, admitted_at, own = self._attempt_stones(scope, request, ran)
        stones = self._stones(scope, times)
        said, blind, sources = self._earlier_words(scope, request, outcomes, own,
                                                   {stone.statement for stone in stones}, words)
        stones += said
        seeding = (said[0], sources) if said and sources else None
        # A repeat cannot name a tombstone its earlier attempt reused (its run names only
        # those it created): only then is what restates an older one left unjudged.
        repeat = bool(admitted_at) and any(
            row.outcome == "forgotten_earlier" for row in outcomes) and self._reused(own)
        if not stones and not repeat and not blind:
            return [], False, seeding
        entry = self._entry(scope, asked=_asked_of(request))
        latest = entry is not None and entry.asked == self._asked_key(scope, _asked_of(request))
        since = _Since(entry.statement_seq if latest and entry is not None else None,
                       since_ms, request.erase_epoch)
        skip = {row.memory_id: row.revision_id for row in request.candidates}
        if stones:
            _, spans, entries = self._swept(
                scope, lambda: grant, user_id=request.user_id,
                session_id=request.client_session_id, since=since, stones=stones, skip=skip)
        else:
            spans, entries = [], self._entries(*self._stored_since(scope, since, skip=skip))
        # Without the user's words, what was stored meanwhile is not checked for a target only
        # other requests took: anything of it the check left readable leaves the confirmation
        # incomplete.
        unchecked = blind and bool(entries) and bool(
            self._entries(*self._stored_since(scope, since, skip=skip)) if stones else entries)
        return spans, unchecked or (repeat and self._left_restating(
            scope, entries, set(times), min([*times.values(), *admitted_at]))), seeding

    def _earlier_words(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
        outcomes: Sequence[ForgetStatementOutcomeV1], own: Sequence[tuple[str, ForgetIntentV1]],
        known: Set[str], words: Callable[[], ForgetSeedV1 | None],
    ) -> tuple[list[_Stone], bool, tuple[str, ...]]:
        """The tombstone of the user's words (``words``, the attempt's `_plan_words`) when a
        forget took a target of the confirmation before this attempt, whether a target was
        taken so by other requests alone while the words or their vector are not had, and,
        when other requests alone took one, the Evidence a tombstone of the words the
        confirmation keeps cites (`_told_at`, `_seed_words`).

        Another request's forget tombstoned its own words or what its plan read, which may
        state another fact of the target; an earlier attempt's run names no tombstone it
        reused. What was stored meanwhile is checked against the user's words as the
        confirmation's own forget would tombstone them, or the target, dated from the
        earliest admission of a forget of such a target since the prepare, as that forget's
        tombstone is, so what the user told again after it stays; words of several facts
        (`forget_match.clauses`) are read fact by fact for what restates one (``facts``).
        None when the words are a tombstone it names already (``known``). Without the words
        or their vector, the embedder failing in any way included, and without the tombstone
        of the words an earlier attempt kept (`_kept_words`), a target only forgets other
        requests ran took (none of them run for the confirmation, `_request_tags`) leaves it
        blind.
        """
        earlier = [row.memory_id for row in outcomes
                   if row.outcome == "forgotten_earlier" and row.memory_id is not None]
        if not earlier:
            return [], False, ()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            runs = {target: [run for run in txn.pages(
                ScopedRunRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                              run_kind="forget", target_id=target))
                if (epoch := run.get("admitted_erase_epoch")) is not None
                and epoch >= request.erase_epoch] for target in dict.fromkeys(earlier)}
        taken = {target for target, found in runs.items() if found}
        if not taken:
            return [], False, ()
        tags = set(self._request_tags(scope, request))
        mine = {value.memory_id for _, value in own if not tags.isdisjoint(value.requests)}
        try:
            seed = words()
        except QuoteMemError:
            seed = None
        # A confirmation sent again after its record went with its first attempt (a plan of no
        # bundle carries no words) reads them from the tombstone that attempt kept.
        seed = seed or self._kept_words(scope, request)
        if seed is None:
            return [], bool(taken - mine), ()
        if seed.statement in known:
            return [], False, ()
        parts = clauses(seed.statement)
        return [_Stone(seed.statement, tuple(seed.embedding), seed.embedding_space,
                       min(cast(int, run["created_at"]) for target in taken
                           for run in runs[target]), seed.entity_id,
                       tuple(content_terms(part) for part in parts) if len(parts) > 1
                       else ())], False, self._told_at(
            scope, request, [run for target in sorted(taken - mine) for run in runs[target]])

    def _told_at(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                 runs: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        """The Evidence of the scope that the tombstones the forgets ``runs`` created cite,
        where the targets they took were told, else that of the plan's sentences: what a
        tombstone of the user's words the confirmation keeps cites (`_seed_words`). Empty
        without ``runs``."""
        if not runs:
            return ()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")

            def here(evidence_ids: Iterable[str]) -> list[str]:
                return [evidence_id for evidence_id in dict.fromkeys(evidence_ids)
                        if (row := _evidence(writer, evidence_id)) is not None
                        and (row["scope_kind"], row["scope_id"]) == (
                            scope.scope_kind, scope.scope_id)]

            found = here(cast(str, evidence_id) for run in runs for row in txn.pages(
                ForgetTombstoneRows(forget_run_id=run["object_id"]))
                for evidence_id in row["source_evidence_ids"]) or here(
                span.evidence_id for span in request.spans)
        return tuple(sorted(found))

    def _kept_words(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                    ) -> ForgetSeedV1 | None:
        """The user's words with their vector as an earlier attempt of the confirmation kept
        them as its tombstone (`_seed_words`, a forget of the seed alone run for it,
        `_own_intents`), or None."""
        seeded = [(key, value) for key, value in self._own_intents(scope, request)
                  if value.seed_only]
        if not seeded:
            return None
        times, _ = self._earlier_stones(scope, (), epoch=request.erase_epoch, intents=seeded)
        writer = self._writer
        with writer.write_scope():
            rows = [row for stone_id in sorted(times)
                    if (row := writer.get_row("tombstone", stone_id)) is not None
                    and row["scope_id"] == scope.scope_id]
            opened = [row for row in opened_tombstones(writer, rows) if row["statement"]]
        return next((ForgetSeedV1(
            statement=row["statement"], embedding=row["embedding"],
            embedding_space=row["embedding_space"], entity_id=row["entity_id"])
            for row in opened), None)

    def _seed_words(self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
                    stone: _Stone, sources: Sequence[str]) -> None:
        """Keep the user's words (``stone``, `_earlier_words`) as the confirmation's own
        tombstone when only other requests' forgets took a target of its plan: their
        tombstones state what their own plans forgot (another fact of a memory the target
        bundles), so no tombstone may state this fact, and a later Add telling it again would
        be checked against nothing. A forget of that seed alone writes it
        (``ForgetOwner.prepare_seed``), citing ``sources``, and changes nothing readable.
        Nothing is written when a tombstone of the scope states the words already: one the
        check wrote when it took what restated them, or one an earlier attempt kept."""
        if self._owner.tombstone_stated(scope, stone.statement):
            return
        try:
            intent = self._owner.prepare_seed(
                scope, grant, session_id=session_id, seed=stone.seed(), sources=sources,
                requests=_REQUESTS.get()).intent_key
            done = self._owner.forget_spans(scope, grant, session_id=session_id, intent=intent)
        except QuoteMemError as error:
            # The Evidence it cites erased meanwhile (a privacy erase), or the scope moved.
            if error.code not in ("operation_conflict", "scope_denied", "reference_missing"):
                raise
            return
        _note_ran(done, None)

    def _plan_words(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                    record: _PlanRecord | None) -> ForgetSeedV1 | None:
        """The user's words of a confirmation's fact with their vector, as its forget of a
        bundled target tombstones them (`_bundle_seed`): the words its prepare kept sealed in
        its record with the vector it read (`_remember_kept`), else a bundle's ``statement``;
        without a kept vector, the words are embedded once (`_words_seed`). None without words
        or a vector, the embedder failing with one of ``_SEED_FALLBACK`` included.

        Raises:
            QuoteMemError: the embedder's other failures.
        """
        kept = None if record is None else record.words
        if kept is None:
            return self._words_seed(request.statement)
        try:
            words = self._writer.withheld_seal().open_words(
                scope.scope_id, str(request.plan_binding), kept.statement)
        except QuoteMemError:
            # Words sealed for another plan or under another key are not this plan's.
            return self._words_seed(request.statement)
        if kept.embedding is None or kept.embedding_space is None:
            return self._words_seed(words)
        return self._bundle_seed(words, _Phrase(
            unit_vector(kept.embedding), tuple(kept.embedding), kept.embedding_space))

    def _words_seed(self, statement: str | None) -> ForgetSeedV1 | None:
        """The user's words with their vector by one embedding call (`_bundle_seed`); None
        without words or a vector, the embedder failing with one of ``_SEED_FALLBACK``
        included.

        Raises:
            QuoteMemError: the embedder's other failures.
        """
        if statement is None:
            return None
        try:
            phrase = self._phrase(probe(statement))[0]
        except QuoteMemError as error:
            if error.code not in _SEED_FALLBACK:
                raise
            phrase = None
        return self._bundle_seed(statement, phrase)

    def _left_verbatim(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, ran: _Ran,
    ) -> bool:
        """Whether a current memory the plan did not read states a fact its confirmation
        forgot word for word (one of its tombstones' statements, `_words`): what an Add stored
        while the plan waited. Model-free, for workspaces without the relearn check; its
        tombstones are those `_confirm_swept` takes (`_attempt_stones`)."""
        times = self._attempt_stones(scope, request, ran)[0]
        words = {_words(stone.statement) for stone in self._stones(scope, times)}
        if not words:
            return False
        read = {row.memory_id: row.revision_id for row in request.candidates}
        return any(_words(row.statement) in words and read.get(row.memory_id) != row.revision_id
                   for row in self._memories(scope))

    def _tolds(self, row: _Candidate) -> list[Told | None]:
        """What each support group of a memory says as the user's own statement
        (`relearn.group_told`)."""
        writer = self._writer
        with writer.write_scope():
            parts = {span.evidence_id: _evidence(writer, span.evidence_id)
                     for span in row.quotes}
        return [group_told(
            ((None if (part := parts[row.quotes[index].evidence_id]) is None
              else _Part.of(part), row.quotes[index].byte_start, row.quotes[index].byte_end)
             for index in group), asserts) for group in row.groups]

    @staticmethod
    def _readable(part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str]]:
        """The sentences of an Evidence part that no withheld range meets, with their text."""
        text = cast(str, part["text"])
        base = cast(int, part["byte_start"])
        held = [(cast(int, span["byte_start"]), cast(int, span["byte_end"]))
                for span in cast(list[dict[str, object]], part["withheld_spans"])]
        for start, end in request_sentences(text):
            first = base + len(text[:start].encode("utf-8"))
            last = base + len(text[:end].encode("utf-8"))
            if not any(first < high and low < last for low, high in held):
                yield (QuoteSpanV1(evidence_id=cast(str, part["object_id"]), byte_start=first,
                                   byte_end=last), text[start:end])

    def _request_records(self, scope: ScopeV1, statements: Sequence[str]) -> list[_Candidate]:
        """The current memories recording one of these requests: every quote is a forget
        request and one of them asks one of ``statements`` (a named speaker's prefix aside).

        Such a memory ("The user asked to forget that ...") restates what the user asked to
        forget; a complete forget forgets it with the fact. One stating the new value the
        sentence told after its request ("The user lives in Hangzhou, not Shanghai." of
        "Forget that I lived in Shanghai because I moved to Hangzhou.", `_states_new`) records
        a fact the user told, never the request.
        """
        asked = {asked_part(statement) for statement in statements}
        found: list[_Candidate] = []
        for row in self._memories(scope):
            texts = self._quoted(scope, row.quotes)
            if not texts or len(texts) != len(row.quotes) or not all(
                    is_request(text, complete=True) for text in texts) or any(
                    _states_new(row.statement, text) for text in texts):
                continue
            if any(statement == own or statement.endswith(f": {own}")
                   for text in texts for own in map(asked_part, requested(text, complete=True))
                   for statement in asked):
                found.append(row)
        return found

    def _asked_namers(self, scope: ScopeV1, statement: str, naming: Sequence[_Candidate], *,
                      found: int) -> list[_Candidate]:
        """The past memories ``naming`` the asked value; when there are none and the plan
        ``found`` nothing else (no target, sentence or nomination), the readable memories,
        current or past, that show a name, code or e-mail address a request's asked part
        names (`_request_names`), when one of them names it as not, or no longer, the case
        (`_named_ended`: "The user's dad is no longer with Halvorsen Shipping." for "forget
        Halvorsen Shipping"), at most ``MAX_FORGET_CANDIDATES``: the forget judge's
        nominations (``_confirmed``). None is taken by rule."""
        if naming or found:
            return list(naming)
        rows = self._memories(scope, past=True)
        values = _request_names(statement, [row.statement for row in rows])
        shown = [row for row in rows
                 if any(_value_shown(value, row.statement) for value in values)]
        if not any(_named_ended(row.statement, values) for row in shown):
            return []
        return shown[:MAX_FORGET_CANDIDATES]

    def _naming(self, scope: ScopeV1, words: Sequence[str], targets: Mapping[str, _Candidate],
                subjects: Set[str] = frozenset({USER}),
                ) -> list[_Candidate]:
        """Every readable memory outside ``targets``, current or past, about one of
        ``subjects`` and no other person, whose statement names a value of the user's
        ``words`` as one it replaced or ended (``forget_admission.names_replaced``, never
        failing closed on a guess): the nominations the forget judge confirms or not
        (``_confirmed``)."""
        writer = self._writer
        ids: list[str] = []
        with writer.write_scope():
            read = readability(TxnRows(writer, scope.scope_kind, scope.scope_id, 0,
                                       self._clock(), ""))
            for item in writer.iter_rows("item"):
                if (item["scope_kind"], item["scope_id"]) != (scope.scope_kind, scope.scope_id) \
                        or item["object_id"] in targets or item["lifecycle_state"] == "erased":
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if read.p_ver(snapshot) and snapshot.entity_id in subjects and any(
                        not other_subject(asked, snapshot.statement)
                        and names_replaced(snapshot.statement, asked, unsure=False)
                        for asked in words):
                    ids.append(item["object_id"])
        return self._rows(scope, ids)

    def _naming_subjects(self, scope: ScopeV1, targets: Mapping[str, _Candidate]) -> frozenset[str]:
        """Whom a memory found naming the asked value may be about: the user, or the primary
        entity of a memory the judge picked (`_naming`)."""
        return frozenset({USER, *self._subjects(scope, list(targets)).values()})

    def _subjects(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, str]:
        """The primary entity of each memory's head."""
        writer = self._writer
        found: dict[str, str] = {}
        with writer.write_scope():
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                if item is None or (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is not None:
                    found[memory_id] = MemorySnapshotV2.model_validate(
                        head["snapshot"]).entity_id
        return found

    def _rows(self, scope: ScopeV1, memory_ids: Sequence[str]) -> list[_Candidate]:
        """The scope's memories of ``memory_ids``, current or past, by their head, in order."""
        writer = self._writer
        found: list[_Candidate] = []
        with writer.write_scope():
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                head = None if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id) else writer.get_row(
                        "revision", item["current_revision_id"])
                if item is None or head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                found.append(_Candidate(memory_id, head["object_id"], head["content_hash"],
                                        snapshot.statement, tuple(snapshot.quote_spans),
                                        tuple(snapshot.embedding), snapshot.embedding_space,
                                        tuple(snapshot.keywords),
                                        tuple(map(tuple, snapshot.support_groups))))
        return found

    def _current_heads(self, scope: ScopeV1) -> dict[str, MemorySnapshotV2]:
        """The head snapshot of each of the scope's current (``p_mem``) memories, by id."""
        writer = self._writer
        found: dict[str, MemorySnapshotV2] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for item in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                  scope_id=scope.scope_id)):
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if read.p_mem(item["lifecycle_state"], snapshot):
                    found[item["object_id"]] = snapshot
        return found

    def _memories(self, scope: ScopeV1, *, after: int | None = None,
                  past: bool = False) -> list[_Candidate]:
        """The scope's current (``p_mem``) memories, in id order; with ``after``, only those a
        transaction after that ``commit_seq`` changed; with ``past``, the past ones whose
        head is readable (``p_ver``) too, which the memory list shows as past."""
        writer = self._writer
        found: list[_Candidate] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for item in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                  scope_id=scope.scope_id, after_commit_seq=after)):
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if read.p_mem(item["lifecycle_state"], snapshot) or (
                        past and item["lifecycle_state"] not in ("active", "erased")
                        and read.p_ver(snapshot)):
                    found.append(_Candidate(item["object_id"], head["object_id"],
                                            head["content_hash"], snapshot.statement,
                                            tuple(snapshot.quote_spans),
                                            tuple(snapshot.embedding), snapshot.embedding_space,
                                            tuple(snapshot.keywords),
                                            tuple(map(tuple, snapshot.support_groups))))
        return found

    def _quoted(self, scope: ScopeV1, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """The text of every quote that lies in the scope's Evidence, in order."""
        texts: list[str] = []
        writer = self._writer
        with writer.write_scope():
            for span in quotes:
                row = _evidence(writer, span.evidence_id)
                if row is None or (row["scope_kind"], row["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    continue
                raw = row["text"].encode("utf-8")
                texts.append(raw[span.byte_start - row["byte_start"]:
                                 span.byte_end - row["byte_start"]].decode("utf-8", "replace"))
        return texts

    def _leftovers(self, scope: ScopeV1, cover: Sequence[QuoteSpanV1],
                   names: Set[tuple[str, str]] = frozenset(),
                   ties: Mapping[str, frozenset[str]] | None = None,
                   told: Sequence[str] | None = None,
                   within: Within | None = None,
                   requests: Sequence[str] | None = None,
                   residue: Set[str] | None = None,
                   modifier: bool = False,
                   sentences: Sequence[QuoteSpanV1] = ()) -> list[_Candidate]:
        """The scope's live memories known only from what the user asked to forget.

        - A memory whose head fails ``p_ver``, every quote of which lies inside ranges withheld
          by a forget (``forgotten``, or ``restated_forgotten`` for a denied restatement) and
          one of which meets ``cover``. A forget leaves such a dependent active and unreadable
          (``forget_dependent``), so new support, such as the request itself said again,
          could make it readable again. A memory that lost its support only to a sentence
          withheld as restating the fact (``restating``) quotes no forgotten memory's words:
          it states another fact told in the same sentence and is not forgotten (it stays
          unreadable until it is told again, and no tombstone keeps it from being told).
        - A bare naming memory, one that names its single non-user entity and anchors nothing
          else ("A company is named 星河科技."), every quote of which lies inside those ranges
          or inside ``cover``, the quotes of the memories just forgotten. A forget keeps such a
          name readable so the entity keeps its name (``plan_stating_spans``); when the
          entity was only ever told as part of the forgotten fact, its name is that fact's
          residue: so one of the forgotten statements (``told``, the memories just forgotten,
          or the scope's tombstones) shows the name ("The user works at 星河科技."); another
          person's name beside a forgotten one ("A person is named 小王." in "我的两个同事小王、
          小李" under a forgotten "A person is named 小李.") is no residue. With the user's
          ``requests`` (`bare_name_stays`), a name they give, or a name request does not keep,
          is residue whatever shows it, and a shown name stays when another readable memory is
          about the entity and no fact forgotten from its sentence (the tombstones citing it)
          states it of another entity. A confirmation passes no ``requests``: its cascade
          takes the bare names its prepare named as forgotten (``residue``). A naming memory
          that also
          anchors the user or another entity ("The user's partner is named Alex.") states a
          relation the user did not ask to forget and stays.
        - A memory a forget requoted (``privacy_requote``: compensation moved its quotes or dropped
          its forgotten keywords) whose own statement still restates a forgotten statement
          (`_restates`): the requote changes what it quotes, not what it says.
        - A readable memory that still shows one of ``names``, the names the forgotten
          memories gave (`_name_holders`): it tells the forgotten name whatever it says.
        """
        covering: dict[str, list[tuple[int, int]]] = {}
        for span in cover:
            covering.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        # A bare name quoted in a sentence the forget withheld as stating the fact is its residue
        # as one a forgotten memory quotes is (``sentences``).
        naming_cover = {evidence: list(ranges) for evidence, ranges in covering.items()}
        for span in sentences:
            naming_cover.setdefault(span.evidence_id, []).append(
                (span.byte_start, span.byte_end))
        tombstones = self._tombstone_statements(scope)
        stones = [(statement, terms) for statement in tombstones
                  if len(terms := content_terms(statement)) >= CHAT_SCAN_SHARED]
        # The facts forgotten: the tombstones', with their entities, and ``told``.
        facts: list[ForgottenFact] = [*self._tombstone_facts(scope),
                                      *((statement, "", ()) for statement in told or ())]
        writer = self._writer
        found: list[_Candidate] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            live: list[tuple[dict[str, Any], dict[str, Any], MemorySnapshotV2]] = []
            for item in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                  scope_id=scope.scope_id)):
                if item["lifecycle_state"] == "erased":
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is not None:
                    live.append((item, head, MemorySnapshotV2.model_validate(head["snapshot"])))
            about = _told(snapshot for _, _, snapshot in live
                          if read.p_ver(snapshot) and not naming_only(snapshot))
            known = {entry.name for _, _, snapshot in live for entry in snapshot.naming}
            tied = names_tied((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
                              for _, _, snapshot in live)
            for item, head, snapshot in live:
                if not snapshot.quote_spans:
                    continue
                if read.p_ver(snapshot):
                    # With the user's words, a bare name is residue unless it stays
                    # (`bare_name_stays`); a confirmation takes those its prepare named.
                    bare = naming_only(snapshot) and (
                        not bare_name_stays(snapshot, requests, known, facts, tied,
                                            told=snapshot.entity_id in about)
                        if requests is not None else residue is None
                        or item["object_id"] in residue)
                    # A survivor kept on its own clause ("The user has a tabby cat." after
                    # "The user's tabby cat is named Pixel.") shares the forgotten statement's
                    # description but shows none of what it says of it.
                    # A rewording already showed none of it (``ForgetOwner``).
                    restates = (head["op"], head["reason_code"]) == (
                        "requote", "privacy_requote") and not self._reworded_head(head) and any(
                        _restates(snapshot.statement, [terms]) and support_words(
                            snapshot.statement) & _said(statement, snapshot.statement,
                                                        modifier=modifier)
                        # Over a Han quote, another person's name restates no forgotten one
                        # ("A person is named 小王." after "A person is named 小李.").
                        and not (names_another(statement, snapshot.statement) and not all(
                            text.isascii() for text in self._quote_texts(
                                list(snapshot.quote_spans))))
                        for statement, terms in stones)
                    if not restates and (not bare or not all(
                            self._forget_withheld(span, naming_cover)
                            for span in snapshot.quote_spans)):
                        continue
                elif not all(self._forget_withheld(span)
                             for span in snapshot.quote_spans) or not any(
                        start < span.byte_end and span.byte_start < end
                        for span in snapshot.quote_spans
                        for start, end in covering.get(span.evidence_id, ())):
                    continue
                found.append(_Candidate(item["object_id"], head["object_id"],
                                        head["content_hash"], snapshot.statement,
                                        tuple(snapshot.quote_spans)))
        known = {row.memory_id for row in found}
        return [*found, *(row for row in self._name_holders(scope, names, ties=ties,
                                                            within=within)
                          if row.memory_id not in known)]

    def _reworded_head(self, head: Mapping[str, object]) -> bool:
        """Whether a head is a forget's rewording: a privacy requote stating something else
        than the version before it (``publication.history.reworded_through``); under the
        Writer scope."""
        previous = head["previous_revision_id"]
        before = None if not isinstance(previous, str) else self._writer.get_row(
            "revision", previous)
        snapshot = cast(Mapping[str, object], head["snapshot"])
        return head["op"] == "requote" and before is not None and (
            before["snapshot"]["statement_digest"] != snapshot["statement_digest"])

    def _tombstones(self, scope: ScopeV1) -> list[_Stone]:
        """The scope's tombstones, one per statement, each with its vector and space."""
        writer = self._writer
        found: dict[str, _Stone] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for row in opened_tombstones(writer, txn.pages(TombstoneRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    after_tombstone_seq=0))):
                if row["statement"] and (
                        row["statement"] not in found
                        or row["created_at"] > found[row["statement"]].created_at):
                    found[row["statement"]] = _Stone(row["statement"], tuple(row["embedding"]),
                                                     row["embedding_space"], row["created_at"],
                                                     row["entity_id"])
        return list(found.values())

    def _tombstone_facts(self, scope: ScopeV1) -> list[ForgottenFact]:
        """The facts the scope's forgets took, from their tombstones: each statement, with its
        entity and its other anchored entities."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return [(row["statement"], row["entity_id"], tuple(row["about_entity_ids"]))
                    for row in opened_tombstones(writer, txn.pages(TombstoneRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        after_tombstone_seq=0)))
                    if row["statement"]]

    def _tombstone_statements(self, scope: ScopeV1) -> list[str]:
        """The statements of the scope's tombstones."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return [row["statement"] for row in opened_tombstones(writer, txn.pages(
                TombstoneRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                              after_tombstone_seq=0)))
                if row["statement"]]

    def _forget_withheld(
        self, span: QuoteSpanV1, cover: Mapping[str, Sequence[tuple[int, int]]] | None = None,
    ) -> bool:
        """Whether ranges a forget withheld, with ``cover``'s, cover the span (under the
        Writer scope)."""
        row = _evidence(self._writer, span.evidence_id)
        if row is None or row["state"] != "active":
            return False
        return _covered(span.byte_start, span.byte_end, [
            *((held["byte_start"], held["byte_end"]) for held in row["withheld_spans"]
              if held["reason"] in _FORGET_REASONS),
            *(() if cover is None else cover.get(span.evidence_id, ()))])

    def _cascade(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], session_id: str,
        cover: Sequence[QuoteSpanV1], *, enforces: int | None = None,
        allowed: Set[str] | None = None, names: Set[tuple[str, str]] = frozenset(),
        ties: Mapping[str, frozenset[str]] | None = None, told: Sequence[str] | None = None,
        within: Within | None = None,
        requests: Sequence[str] | None = None, residue: Set[str] | None = None,
        modifier: bool = False, asked: bool = False, sentences: Sequence[QuoteSpanV1] = (),
        rewordings: Sequence[ForgetRewordV1] = (),
    ) -> int:
        """Forget every memory known only from what was forgotten
        (`_leftovers`, ``cover`` the quotes of the memories just forgotten, growing with each
        memory the cascade forgets), up to ``CASCADE_ROUNDS`` passes; how many were
        forgotten. A memory the judge kept may be one of them (a name only the forgotten
        sentence told): the caller reports it. ``enforces`` is the relearn check's
        (`_forget`): the cascade of an Add that only restated forgotten facts forgets
        nothing new either. A confirmation forgets only the memories its prepare named
        (``allowed``): another one stays as the forget left it. ``names`` are the names
        the forgotten memories gave (`_leftovers`' fourth kind); ``told`` their statements,
        one of which must show a bare name for it to be their residue (None: any).
        ``requests`` are the user's words, which decide a bare name's residue instead
        (`_leftovers`' second kind): the in-chat forget and the forget of sentences pass
        them; a confirmation passes none and takes the bare names its prepare named as
        forgotten (``residue``). With ``modifier`` the user asked to forget a modifier alone
        (`_forget`); ``asked``, or ``requests`` asking a name (``asks_name``) or everything
        about someone (``asks_everything``), takes the memories still showing a bare name
        taken as the asked name's residue. A memory the forget reworded (``rewordings``)
        says no forgotten word, so it stays whatever its revision is."""
        forgotten = 0
        cover = list(cover)
        told_now = None if told is None else list(told)
        # A name asked goes whole: a readable bare name taken as its residue gives its name to
        # the memories still showing it (`_leftovers`' fourth kind), found while they are
        # still readable, before that name is withheld; a confirmation takes only those its
        # prepare named (``allowed``, `_affected`).
        asked = asked or any(asks_name(text) or asks_everything(text) for text in requests or ())
        names = set(names)

        def left(names: Set[tuple[str, str]], reworded: Set[str]) -> list[_Candidate]:
            # What the cascade may take: a memory its prepare did not name, and a reworded one,
            # give no name either.
            return [row for row in self._leftovers(scope, cover, names, ties, told_now, within,
                                                   requests, residue, modifier, sentences)
                    if (allowed is None or row.memory_id in allowed)
                    and row.memory_id not in reworded]

        for _ in range(CASCADE_ROUNDS):
            reworded = {row.memory_id for row in self._rows(scope, [
                wording.memory_id for wording in rewordings]) if row.statement in {
                    wording.statement for wording in rewordings
                    if wording.memory_id == row.memory_id
                    and wording.base_digest != statement_digest(wording.statement)}}
            leftovers = left(names, reworded)
            shown = {row.memory_id for row in self._memories(scope)} if asked else set[str]()
            grown = names | {(entry.entity_id, entry.name) for snapshot in self._heads(
                scope, [row.memory_id for row in leftovers if row.memory_id in shown]).values()
                if naming_only(snapshot) for entry in snapshot.naming}
            if grown != names:
                names = grown
                leftovers = left(names, reworded)
            done = 0
            for row in leftovers:
                target = ForgetStatementTargetV1(
                    memory_id=row.memory_id, expected_revision_id=row.revision_id,
                    expected_content_hash=IntegrityDigest(row.content_hash))
                # It is forgotten for its support alone: its own value is not, so no memory
                # that replaced it goes with it.
                if self._forget(scope, authorize(), session_id, target, enforces=enforces,
                                support_only=True, modifier=modifier, rewordings=rewordings,
                                ).outcome == "verified":
                    done += 1
                    cover += row.quotes
                    if told_now is not None:
                        told_now.append(row.statement)
            forgotten += done
            if not done:
                break
        return forgotten

    def _restating(
        self, statements: Sequence[str], summaries: Sequence[_Candidate], sender: Send,
    ) -> tuple[set[str], int]:
        """The summary-only memories that state a memory target's statement, and the calls.

        Each target's statement (a stored paraphrase of what is forgotten, worded like the
        summaries extracted from the same messages) is a pick target of its own over the
        ``MAX_FORGET_CANDIDATES`` summaries sharing the most of its content words; every
        summary the judge decides states it or part of it (``same_fact``, ``part``) is
        returned. A summary that only names the subject, or tells other facts about it,
        stays (``identity``, ``unrelated``).
        """
        jobs = [(statement, shared) for statement in dict.fromkeys(statements)
                if (shared := _sharing(statement, summaries))]
        if not jobs:
            return set(), 0

        def decide(job: tuple[str, list[_Candidate]]) -> ForgetPickV1:
            return pick_targets(job[0], [row.statement for row in job[1]], sender,
                                rounds=_rounds)

        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job)
                       for job in jobs]
            decided = [future.result() for future in futures]
        found: set[str] = set()
        for (_, shared), pick in zip(jobs, decided, strict=True):
            for i in {*pick.targets, *(i for i, role in enumerate(pick.roles)
                                       if role in _PARTS)}:
                found.add(shared[i].memory_id)
        return found, sum(pick.calls for pick in decided)

    def _summaries(self, scope: ScopeV1) -> list[_Candidate]:
        """The scope's current memories of a summary-only origin not yet withdrawn."""
        writer = self._writer
        stored = writer.get_control(f"forget_withdrawn:{scope.scope_id}")
        withdrawn: frozenset[str] = frozenset() if stored is None else frozenset(
            ForgetWithdrawnV1.model_validate(stored["value"]).memory_ids)
        found: list[_Candidate] = []
        with writer.write_scope():
            read = readability(TxnRows(writer, scope.scope_kind, scope.scope_id, 0,
                                       self._clock(), ""))
            for item in writer.iter_rows("item"):
                if (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id) or item["object_id"] in withdrawn:
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None or head["snapshot"].get("origin") not in SUMMARY_ONLY_ORIGINS:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if read.p_mem(item["lifecycle_state"], snapshot):
                    found.append(_Candidate(item["object_id"], head["object_id"],
                                            head["content_hash"], snapshot.statement,
                                            tuple(snapshot.quote_spans)))
        return found

    def _withdraw(self, scope: ScopeV1, memory_ids: Set[str]) -> int:
        """Add memories to the scope's withdrawn set (``forget_withdrawn:{s}``); how many new."""
        writer = self._writer
        key = f"forget_withdrawn:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(key)
            current: set[str] = set() if stored is None else set(
                ForgetWithdrawnV1.model_validate(stored["value"]).memory_ids)
            merged = sorted(current | memory_ids)[:MAX_FORGET_WITHDRAWN]
            if len(merged) == len(current):
                return 0
            control = writer.materialize_control(
                key, ForgetWithdrawnV1(memory_ids=merged).model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, self._clock())
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)
        return len(merged) - len(current)

    def _mark(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1]) -> int:
        """Add sentence spans to the scope's forget marks (``forget_marks:{s}``); how many new.

        The marks name spans only; nothing of what they say is copied. A span the forgets
        later withhold or erase is still named: Search marks only what it delivers.
        """
        writer = self._writer
        key = f"forget_marks:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(key)
            current = {} if stored is None else {
                (span.evidence_id, span.byte_start, span.byte_end): span
                for span in ForgetMarksV1.model_validate(stored["value"]).spans}
            merged = current | {(span.evidence_id, span.byte_start, span.byte_end): span
                                for span in spans}
            if len(merged) == len(current):
                return 0
            kept = [merged[position] for position in sorted(merged)][:MAX_FORGET_MARKS]
            control = writer.materialize_control(
                key, ForgetMarksV1(spans=kept).model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, self._clock())
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)
        return len(kept) - len(current)

    def _records_request(
        self, scope: ScopeV1, quotes: Sequence[QuoteSpanV1], *, complete: bool = False,
    ) -> bool:
        """Whether every quote of a memory is a forget request: it records the request.

        Such a memory ("The user asked to forget that ...") says what the user asked, not
        the fact; an in-chat forget keeps it, as the request sentence itself stays readable.
        """
        writer = self._writer
        texts: list[str] = []
        with writer.write_scope():
            for span in quotes:
                row = _evidence(writer, span.evidence_id)
                if row is None or (row["scope_kind"], row["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    return False
                raw = row["text"].encode("utf-8")
                texts.append(raw[span.byte_start - row["byte_start"]:
                                 span.byte_end - row["byte_start"]].decode("utf-8", "replace"))
        return bool(texts) and all(is_request(text, complete=complete) for text in texts)

    def _sentences(self, scope: ScopeV1, statement: str, hit_ids: Sequence[str]) -> tuple[
            list[QuoteSpanV1], list[str]]:
        """The readable sentences of Evidence hits that share a content word with the statement.

        A sentence that is itself a forget request is the request's record and never a
        candidate. Returns the ``MAX_FORGET_CANDIDATES`` sharing the largest share of the
        statement's content words, each as its span (original-message byte coordinates) and
        its text.
        """
        wanted = content_words(statement)
        found: list[tuple[float, QuoteSpanV1, str]] = []
        writer = self._writer
        with writer.write_scope():
            rows = [_evidence(writer, hit_id) for hit_id in dict.fromkeys(hit_ids)]
        for row in rows:
            if row is None or row["state"] != "active" or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                continue
            text: str = row["text"]
            held = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            for start, end in request_sentences(text):
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                last = row["byte_start"] + len(text[:end].encode("utf-8"))
                if any(first < high and low < last for low, high in held) or is_request(
                        text[start:end]):
                    continue
                shared = len(wanted & content_words(text[start:end]))
                if shared:
                    found.append((shared / max(1, len(wanted)), QuoteSpanV1(
                        evidence_id=row["object_id"], byte_start=first, byte_end=last),
                        text[start:end]))
        found.sort(key=lambda entry: -entry[0])
        kept = found[:MAX_FORGET_CANDIDATES]
        return [span for _, span, _ in kept], [text for _, _, text in kept]

    def _candidates(self, scope: ScopeV1, hit_ids: Sequence[str], *, limit: bool = True,
                    ) -> tuple[list[_Candidate], int]:
        """The hits whose memory is current (``p_mem``) in the scope (the first
        ``MAX_FORGET_CANDIDATES`` unless ``limit`` is False), and the scope's
        ``erase_epoch``."""
        writer = self._writer
        found: dict[str, _Candidate] = {}
        with writer.write_scope():
            read = readability(TxnRows(writer, scope.scope_kind, scope.scope_id, 0,
                                       self._clock(), ""))
            for hit_id in hit_ids:
                item = writer.get_row("item", hit_id)
                if item is None or hit_id in found or (item["scope_kind"], item["scope_id"]) != (
                        scope.scope_kind, scope.scope_id):
                    continue
                head = writer.get_row("revision", item["current_revision_id"])
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if read.p_mem(item["lifecycle_state"], snapshot):
                    found[hit_id] = _Candidate(hit_id, head["object_id"], head["content_hash"],
                                               snapshot.statement, tuple(snapshot.quote_spans),
                                               tuple(snapshot.embedding),
                                               snapshot.embedding_space)
            erase_epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
        rows = list(found.values())
        return (rows[:MAX_FORGET_CANDIDATES] if limit else rows), erase_epoch

    def _judge_binding(self) -> InferenceBindingV1:
        """The memory judge of the workspace's released extraction pipeline."""
        if self._judge is None:
            pointer = self._writer.get_control("policy:extraction")
            if pointer is None:
                raise QuoteMemError("service_unhealthy",
                                    "Forget by statement has no released policy")
            policy = read_released_extraction_config(
                self._writer, pointer["value"]["current_release_ref"])
            self._judge = memory_judge_binding(
                inference_binding_for_policy(policy), concurrency=MAX_JUDGE_CONCURRENCY,
                read_timeout_ms=extraction_pipeline(
                    policy.parameters.pipeline_version).judge_read_timeout_ms,
            )
        return self._judge

    def _sender(self, effort: ReasoningEffort | None = None) -> Send:
        """The pick's sender, at ``effort`` when given, else at the judge binding's own."""
        binding = self._judge_binding()
        if effort is not None:
            binding = binding.model_copy(update={"reasoning_effort": effort})
        return forget_pick_sender(cast(StructuredInferenceProvider, self._provider), binding,
                                  self._writer.bind_content)

    def _binding(
        self, scope: ScopeV1, grant: PrincipalGrant, client_session_id: str, request_id: str,
        targets: Sequence[ForgetStatementTargetV1],
        candidates: Sequence[ForgetStatementCandidateRefV1], erase_epoch: int, expires_at: int,
        *, spans: Sequence[QuoteSpanV1] = (), span_intent: str | None = None,
        bundled: Sequence[str] = (), statement: str | None = None,
    ) -> ContentBindingDigest:
        bind = self._writer.bind_content
        plan: dict[str, object] = {
            "scope": scope.scope_id, "principal": grant.principal_id,
            "session": bind("forget-session", {"scope": scope.scope_id,
                                               "session": client_session_id}),
            "request": bind("forget-statement-request", {"request": request_id}),
            "targets": [target.model_dump(mode="json") for target in targets],
            "candidates": [row.model_dump(mode="json") for row in candidates],
            "erase_epoch": erase_epoch, "expires_at": expires_at,
        }
        if spans:
            # A complete plan's sentences and their prepared forget.
            plan["spans"] = [span.model_dump(mode="json") for span in spans]
            plan["span_intent"] = span_intent
        if bundled:
            # A complete plan's bundled targets and the user's words they are forgotten for.
            plan["bundled"] = list(bundled)
            plan["statement"] = statement
        return bind("forget-statement-plan", plan)

    # Confirm ---------------------------------------------------------------------------
    def confirm(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
    ) -> tuple[ForgetStatementOutcomeV1, ...]:
        """`confirm_report`'s outcomes."""
        return self.confirm_report(scope, grant, request).outcomes

    def confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
    ) -> StatementConfirmed:
        """Forget every target of the confirmed plan in order; resume on repeat.

        A complete forget (``agent`` mode) reports everything it changed: every
        memory readable before the confirmation and not after it, a candidate the plan kept in
        ``affected`` (the prepare listed it beforehand) and any other in ``forgotten``.

        Raises:
            QuoteMemError: ``operation_conflict`` for a plan this workspace did not prepare or a
                scope that changed before any target was forgotten; ``intent_expired``
                when a target is left after the expiry; the forget's own errors
                (``erasure_in_progress``, ``index_rebuilding``, ``budget_exceeded``…),
                after which a repeated confirmation resumes.
        """
        if self._binding(scope, grant, request.client_session_id, request.request_id,
                         request.targets, request.candidates, request.erase_epoch,
                         request.expires_at, spans=request.spans,
                         span_intent=request.span_intent, bundled=request.bundled,
                         statement=request.statement) != request.plan_binding:
            raise QuoteMemError("operation_conflict", "The statement plan was not prepared here")
        # The plan is the one this workspace prepared: reads hide what its forgets take (each
        # target still as the plan read it, with the chain its erasure takes) from now until
        # the confirmation ends, also while it waits for the scope's erasure turn, in which
        # every check below runs (`quotemem.store.erasure_gate`).
        # The confirmation is the one operation of its request: an in-chat forget of the
        # same request already running is joined, outside the erasure turn it waits for. Its
        # key is the one its prepare recorded.
        entry = self._entry(scope, asked=_asked_of(request)) if self._complete() else None
        joined = None if entry is None else entry.request
        record = self._planned(scope, request.plan_binding) if self._complete() else None
        pending = [target.memory_id for target in request.targets
                   if self._state(scope, target)[0] == "pending"]
        # A complete plan takes, besides its targets, only what its prepare named: the
        # memories it listed (its cascade takes no other, by names, ties or support), those it
        # rewords and the bare names it takes as residue. All of them are withheld with the
        # targets, the reworded ones under their old wording too.
        named = sorted(record.listed | record.residue | {
            plan.memory_id for plan in record.rewordings}) if (
            record is not None and record.held) else []
        with self._owner.withhold(
                scope, pending, request.spans,
                allowed=frozenset() if record is None else record.allowed, also=named), \
                gate_for(self._writer).operation(
                    scope.scope_id, [] if joined is None else [joined]), \
                self._owner.erasure_turn(scope), _ran_here() as ran, \
                _requesting(self._request_tags(scope, request)):
            return self._confirm_report(scope, grant, request, ran)

    def _confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        ran: _Ran,
    ) -> StatementConfirmed:
        """`confirm_report` in the scope's erasure turn, its plan's binding checked; ``ran``
        collects the forgets it runs."""
        states = [self._state(scope, target)[0] for target in request.targets]
        writer = self._writer
        with writer.write_scope():
            carry = [span for span in request.spans if not self._forget_withheld(span)]
        if ("pending" in states or carry) and self._clock() >= request.expires_at:
            if request.span_intent is not None:
                # The prepared forget of the sentences keeps only its binding now.
                self._owner.expire_intent(request.span_intent)
            raise QuoteMemError("intent_expired", "The statement plan expired")
        complete = self._complete()
        record = self._planned(scope, request.plan_binding) if complete else None
        if record is not None and not record.held and ("pending" in states or carry):
            # A complete plan's record (what it named and what the judge confirmed) is gone,
            # evicted by newer plans: without it the confirmation would take less than the
            # prepare named, so it refuses and the user prepares again.
            raise QuoteMemError("intent_expired", "The statement plan is no longer held")
        if request.targets and all(state == "pending" for state in states):
            self._check_unchanged(scope, request)
        started = self._clock()
        # The shadow's names as earlier forgets left them (`_hidden`).
        prior = self.shadow_times(scope) if complete else {}
        cover = self._target_quotes(request.targets) if complete else []
        # A request for a modifier alone keeps the thing's other facts, as its prepare planned
        # (`_modifier`).
        modifier = record is not None and record.held and record.modifier
        planned = {target.memory_id for target in request.targets}
        # The statements of what the plan forgets, read before it is (`_leftovers`).
        told = [row.statement for row in self._rows(scope, sorted(planned))] if complete \
            else []
        # The memories the plan rewords instead of taking; the sentences it
        # withholds of one known only from them are the forgotten memories' quotes too.
        wordings = self._wordings(scope, request.plan_binding, record) \
            if record is not None and record.held and ("pending" in states or carry) else ()
        if wordings:
            quoted = [span for row in self._rows(scope, [
                wording.memory_id for wording in wordings]) for span in row.quotes]
            cover += [span for span in request.spans if any(
                span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
                and quote.byte_start < span.byte_end for quote in quoted)]
        # The tie names too: the cascade takes only what the prepare named (``allowed``). A
        # memory the plan rewords still gives the names it gave (as `_affected` reads them).
        namers = [*(memory_id for memory_id in planned if memory_id not in request.bundled),
                  *(wording.memory_id for wording in wordings)]
        # A request for a nickname forgets the nickname alone, never the name (`_names`): the
        # request's words say so when the confirmation carries them (a bundle's), else what
        # its prepare recorded; neither saying, it is read as a request for the name, which
        # forgets more, never less.
        nick = nickname_request(request.statement) if request.statement is not None else (
            record is not None and record.held and record.nickname)
        found_names = self._names(scope, namers, ties=not nick, aliases=nick,
                                  every=not nick) if complete \
            else frozenset[tuple[str, str]]()
        # The name of an entity two people share goes only where the plan's targets about it
        # are told (``within``, as its prepare scoped it).
        planned_rows = self._rows(scope, sorted(planned)) if complete else []
        planned_heads = self._heads(scope, sorted(planned)) if complete else {}
        within: Within = {entity: self._sentence_scope(scope, [
            row for row in planned_rows if (head := planned_heads.get(row.memory_id))
            is not None and entity in {head.entity_id, *head.about_entity_ids,
                                       *(entry.entity_id for entry in head.naming)}])
            for entity in {entity for entity, _ in found_names} & self._ambiguous(scope)
        } if complete else {}
        names = self._forgotten_names(scope, frozenset(), found_names, uncertain=False,
                                      within=within) if complete \
            else frozenset[tuple[str, str]]()
        name_ties = self._tie_words(scope, namers) if names else {}
        kept = {row.memory_id for row in request.candidates} - planned
        # Every memory readable before, with its quotes: what the confirmation makes
        # unreadable must leave none of its sentences wholly readable (`_left_shown`).
        before_rows = self._memories(scope, past=True) if complete else []
        before = {row.memory_id for row in before_rows}
        current_before = {row.memory_id for row in self._memories(scope)} if complete \
            else set[str]()
        # The current memories before: a confirmation that takes someone as a whole, or their
        # name, leaves nothing an Add held apart from them readable (`_held_left`).
        heads_before = self._current_heads(scope) if complete else {}
        # The past memories the list shows for the later ones that replaced them (`_witnesses`
        # of the past ones read above).
        witnessed = set(self._witnesses(scope, before - current_before)) if complete \
            else set[str]()
        # The user's words of the fact tombstone the bundled targets, as the plan's record
        # keeps them, embedded at most once for every check of this attempt when it keeps no
        # vector (`_plan_words`). Without their vector a bundled target's own statement is
        # tombstoned: safe, though its unrelated fact is then checked as forgotten too.
        words = functools.cache(functools.partial(self._plan_words, scope, request, record))
        seed = words() if request.bundled and "pending" in states else None
        outcomes: list[ForgetStatementOutcomeV1] = []
        withheld = 0
        # What the forgets tombstone, read before they do: the shadow they add (`_hidden_by`).
        planned_heads = self._heads(scope, [target.memory_id for target in request.targets])
        reworded_heads = self._heads(scope, [wording.memory_id for wording in wordings])
        for target in request.targets:
            outcome = self._forget(
                scope, grant, request.client_session_id, target, restating=carry,
                seed=seed if target.memory_id in request.bundled else None,
                allowed=frozenset() if record is None else record.allowed,
                listed=None if record is None or not record.held else record.listed | planned,
                modifier=modifier, rewordings=wordings,
                asked=frozenset() if record is None else record.asked,
                name_asked=record is not None and record.name_asked)
            if outcome.outcome == "verified":
                # The first forgotten memory withholds the plan's sentences with its quotes.
                withheld += len(carry)
                carry = []
            outcomes.append(outcome)
        if carry:
            # No memory forget withheld the sentences: they are forgotten alone.
            outcomes.append(self._forget_spans(
                scope, grant, request.client_session_id, carry, intent=request.span_intent,
                seed=None if request.span_intent is not None else self._planned_seed(
                    request.targets), rewordings=wordings))
        elif request.spans and not request.targets:
            outcomes.append(ForgetStatementOutcomeV1(memory_id=None,
                                                     outcome="forgotten_earlier"))
        withheld += sum(row.withheld_spans or 0 for row in outcomes
                        if row.outcome == "verified")
        if not complete:
            checked = self._checked(scope, outcomes, request.spans, ())
            if checked[-1:] != [_LEFT] and self._left_verbatim(scope, request, ran):
                checked.append(_LEFT)
            return StatementConfirmed(tuple(checked))
        # A memory the forgets left unreadable that ties a name gives it too; the cascade takes
        # only what the prepare named (`_asked_names`, ``allowed``).
        lost = sorted(before - {row.memory_id for row in self._memories(scope, past=True)}
                      - planned)
        more_names = frozenset[tuple[str, str]]() if nick else self._names(scope, [
            memory_id for memory_id, snapshot in self._heads(scope, lost).items()
            if _head_tie(snapshot) is not None], ties=True)
        if more_names - names:
            names = names | self._forgotten_names(scope, frozenset(), more_names,
                                                  uncertain=False)
            name_ties = {**self._tie_words(scope, lost), **name_ties}
        self._cascade(scope, lambda: grant, request.client_session_id, cover,
                      allowed=(frozenset[str]() if record is None else record.listed) | planned,
                      names=names, ties=name_ties, told=told, within=within,
                      residue=record.residue if record is not None and record.held else None,
                      modifier=modifier,
                      asked=record is not None and record.held and record.name_or_all,
                      sentences=request.spans, rewordings=wordings)
        # What another Add stored after the prepare read the scope was judged against the
        # tombstones before these forgets wrote theirs: it is judged against them now, and
        # what restates them goes too, before anything is recorded or answered.
        swept_spans, unnamed, seeded = self._confirm_swept(scope, grant, request, list(ran),
                                                           outcomes, words)
        withheld += len(self._withheld_now(swept_spans))
        held_left = bool(self._held_left(scope, heads_before)) if complete else False
        if complete and not held_left and record is not None and record.held:
            # What the prepare took by the link an Add recorded (`_held_due`), and what is held
            # apart from it since, must be gone; a plan recorded without those ids is read
            # again from its words.
            due = record.held_due
            if not due and request.statement is not None:
                due = self._held_due(scope, [request.statement], self._whole_of(
                    scope, [request.statement])[1])[0]
            held_left = bool(due) and bool(self._held_due(scope, (), frozenset(),
                                                          recorded=due)[1])
        # What the prepare judged and kept stays found under the names this confirmation
        # stamped; a memory they hide all the same is reported (`_hidden`).
        stamped, recorded = self._record_kept(scope, started, plan=request.plan_binding,
                                              cover=[*cover, *request.spans])
        removed, affected = self._lost(scope, before, kept, self._hidden(
            scope, before, stamped, recorded, prior=prior, since=started), wordings)
        # A memory the plan's forget shadow hides from view is reported, never silent.
        reported = {row.memory_id for row in affected}
        left_forms = [form for wording in wordings
                      if (old := reworded_heads.get(wording.memory_id)) is not None
                      for form in left_out(old.statement, wording.statement)]
        hidden = self._hidden_by(
            scope, [(head.statement, head.keywords) for head in planned_heads.values()],
            asked=frozenset() if record is None else record.asked, left=left_forms,
            seed=request.statement if request.bundled else None,
            skip={*kept, *planned, *reported, *removed,
                  *(wording.memory_id for wording in wordings)}, stamped=True)
        # (The memories gone already are no longer current: `_memories` reads none of them.)
        affected += [ForgetStatementAffectedV1(memory_id=row.memory_id, effect="unreadable")
                     for row in hidden if row.memory_id in before]
        # So is a past memory the list no longer shows: the forgets took every later memory
        # that replaced it.
        reported |= {row.memory_id for row in affected}
        affected += [ForgetStatementAffectedV1(memory_id=memory_id, effect="unreadable")
                     for memory_id in sorted(witnessed - set(self._witnesses(scope, witnessed)))
                     if memory_id in before and memory_id not in reported | removed | planned]
        entry = self._entry(scope, asked=_asked_of(request))
        if entry is not None:
            # The statement stays read up to the prepare's commit: what another Add stored
            # after the prepare's read was checked against this confirmation's tombstones
            # (`_confirm_swept`).
            self._record_handled(
                scope, entry.request, statement="forgotten",
                forgotten=len(removed), withheld=withheld)
        # What it made unreadable: the memories gone and those it reports hidden.
        now = {row.memory_id: row for row in self._memories(scope, past=True)}
        unseen = {*(before - set(now)), *(row.memory_id for row in affected
                                           if row.effect != "reworded")}
        gone = [row for row in before_rows if row.memory_id in unseen]
        # The facts the plan forgot of its own: a bundle's own value is not one. An older
        # value it removed or hid is one too: a past memory a later one replaced ("The user's
        # locker code is 4471." behind "The user's locker code is 8836 now, not 4471."), when
        # it shares a value with what the plan took (`_shares_taken`). One the forget hid
        # beside a fact of another value keeps its own: "The user lives in Haidian District,
        # Beijing." behind a forgotten move to Hangzhou.
        took = [*(row.statement for row in planned_rows if row.memory_id not in request.bundled),
                *(text for text in self._quote_texts(list(request.spans)) if text)]
        older = [row.statement for row in gone if row.memory_id not in current_before
                 and row.memory_id not in planned and row.memory_id not in request.bundled
                 and _shares_taken(row.statement, took)]
        facts = [*(row.statement for row in planned_rows
                   if row.memory_id not in request.bundled), *older]
        # What the prepare listed as going, neither a target nor reworded, that is still read,
        # and what it planned to reword that still reads as before.
        plans = {} if record is None or not record.held else {
            plan.memory_id: plan.statement for plan in record.rewordings}
        shown = set[str]() if record is None or not record.held else (
            record.listed - unseen - planned - set(plans))
        listed = [row for memory_id, row in now.items() if memory_id in shown or (
            memory_id in plans and memory_id not in unseen and row.statement != plans[memory_id])]
        # A memory reworded without what names a value as replaced leaves that value nowhere
        # readable: neither in what the plan withholds from nor in what the reworded memories
        # quote.
        reworded = [(old.statement, row.statement) for memory_id, row in now.items()
                    if memory_id in plans and row.statement == plans[memory_id]
                    and (old := reworded_heads.get(memory_id)) is not None]
        read = {span.evidence_id for span in (*request.spans, *(
            quote for memory_id, head in reworded_heads.items() if memory_id in plans
            for quote in head.quote_spans))}
        # The values it forgot, which no read may show (`_left_named`): those the user's words
        # name and the codes of what it took or a rewording left out. A name it took goes by
        # the name rules, which read whose name a text gives (`_name_token_spans`).
        bundled = set(request.bundled)
        own = [row.statement for row in planned_rows if row.memory_id not in bundled]
        bundles = [row.statement for row in planned_rows if row.memory_id in bundled]
        sentences = [text for text in self._quote_texts(list(request.spans)) if text]
        others = [row.statement for row in gone
                  if row.memory_id not in planned and row.statement not in older]
        digests = record.named if record is not None and record.held \
            else frozenset[ContentBindingDigest]()
        writer = self._writer
        values = [*(value for text in (*own, *bundles, *sentences, *others, *older)
                    for value in value_candidates(text)
                    if digests and writer.bind_content(
                        ASKED_VALUE_PURPOSE, value_key(value)) in digests),
                  *taken_codes([
                      *((text, _old_parts(text), "statement") for text in (*own, *older)),
                      *((text, _old_parts(text), "bundle") for text in (*bundles, *others)),
                      *((text, _old_parts(text), "sentence") for text in sentences),
                      # What a rewording left out as replaced is an old value too.
                      *((value, (), "statement") for old, new in reworded
                        for value in replaced_values(old, [old]) if not shows(new, value))])]
        checked = self._checked(
            scope, outcomes, request.spans, facts, gone=gone, listed=listed,
            taken=[*told, *older], reworded=reworded, read=read,
            older=before - current_before, values=list(dict.fromkeys(values)),
            digests=digests, fact=record.told if record is not None and record.held
            else frozenset[ContentBindingDigest](),
            hidden={row.memory_id for row in affected if row.effect == "unreadable"},
            near=[*own, *bundles, *sentences, *others, *older],
            named=self._tied_left(scope, told, names, request.statement) if (
                not nick and record is not None and record.held and record.name_asked)
            else False, held=held_left)
        if unnamed and checked[-1:] != [_LEFT]:
            # A repeated confirmation that cannot name a tombstone its earlier attempt may
            # have reused leaves what restates one to the next plan of the request.
            checked.append(_LEFT)
        if seeded is not None:
            # Only other requests' forgets took a target: the user's words become this
            # confirmation's own tombstone, last, so an attempt that fails before reads the
            # same tombstones again (`_seed_words`).
            self._seed_words(scope, grant, request.client_session_id, *seeded)
        return StatementConfirmed(tuple(checked), len(removed), withheld, tuple(affected))

    def _tied_left(self, scope: ScopeV1, told: Sequence[str], names: Set[tuple[str, str]],
                   words: str | None) -> bool:
        """Whether a forget of a name left a name its targets tied to someone of the user's
        readable: "Sofia" of a target "Sofia is the user's wife." or "The user's wife is
        Sofia." (`tied_name`, `told_tie`, a tie the request's ``words`` ask when they are
        known, `asked_by`) that a current memory still shows where a name stands
        (`_named_at`), in its statement or the readable rest of its quotes ("Sofia is a
        pharmacist."). A memory that ties the name to someone else (`quote_tie_conflict`:
        "The user's coworker Sofia runs the lab.") is about another bearer and stays
        readable, as do the names the confirmation forgot by their bearer (``names``), which
        the name rules read (`_name_readers`)."""
        known = {name_norm(form) for _, name in names for form in name_forms(name)}
        wanted: dict[str, tuple[str, str]] = {}
        for text in told:
            tie = tied_name(text) or told_tie(text)
            if tie is not None and (words is None or asked_by(words, *tie)):
                for form in name_forms(tie[1]):
                    if name_norm(form) not in known:
                        wanted.setdefault(form, tie)
        if not wanted:
            return False
        rows = self._memories(scope)
        vocabulary = _vocabulary(row.statement for row in rows)
        parts = self._part_folds([span for row in rows for span in row.quotes])
        for row in rows:
            # Only a memory whose statement or quoted parts hold every word of a form can
            # show it: the others' quotes are not read.
            folds = [row.statement.casefold(),
                     *(parts.get(span.evidence_id, "") for span in row.quotes)]
            forms = [form for form in wanted if any(
                all(word.casefold() in fold for word in form.split()) for fold in folds)]
            if not forms:
                continue
            texts = [row.statement, *self._quote_pieces(row.quotes)]
            if any(_named_at(form, text, vocabulary) for form in forms for text in texts
                   if not quote_tie_conflict(texts, wanted[form][1], wanted[form][0])):
                return True
        return False

    def _part_folds(self, quotes: Sequence[QuoteSpanV1]) -> dict[str, str]:
        """The casefolded text of each active Evidence part the quotes are cut from, as it was
        received (`_evidence`), by id."""
        writer = self._writer
        with writer.write_scope():
            rows = {evidence_id: _evidence(writer, evidence_id)
                    for evidence_id in dict.fromkeys(span.evidence_id for span in quotes)}
        return {evidence_id: cast(str, row["text"]).casefold()
                for evidence_id, row in rows.items()
                if row is not None and row["state"] == "active"}

    def _checked(
        self, scope: ScopeV1, outcomes: Sequence[ForgetStatementOutcomeV1],
        spans: Sequence[QuoteSpanV1], facts: Sequence[str], *,
        gone: Sequence[_Candidate] = (), listed: Sequence[_Candidate] = (),
        taken: Sequence[str] = (), reworded: Sequence[tuple[str, str]] = (),
        read: Set[str] = frozenset(), older: Set[str] = frozenset(),
        values: Sequence[str] = (), digests: Set[ContentBindingDigest] = frozenset(),
        fact: Set[ContentBindingDigest] = frozenset(), hidden: Set[str] = frozenset(),
        near: Sequence[str] = (), named: bool = False, held: bool = False,
    ) -> list[ForgetStatementOutcomeV1]:
        """A confirmation's ``outcomes``, with one more, ``left_readable``, when it left
        readable what the plan said it forgets (`_left_told`, `_left_shown` with the memories
        ``older`` than it, `_left_reworded` over the Evidence ``read``), a value it forgot
        (`_left_named` of its ``values``, ``digests`` and ``fact``, the memories it ``hidden``
        and the texts ``near`` it), a name it forgot (``named``, `_tied_left`) or,
        ``held``, what an Add held apart from someone it took as a whole (`_held_left`)
        or that its prepare took by the Add's link (`_held_due`): the response is then
        ``incomplete``, never ``verified``."""
        if named:
            return [*outcomes, ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")]
        if not held and not self._left_told(scope, spans, facts) and not self._left_shown(
                scope, spans, facts, gone, listed, taken, older) and not self._left_reworded(
                scope, reworded, read) and not self._left_named(
                scope, values, digests, fact=fact, hidden=hidden, near=near):
            return list(outcomes)
        return [*outcomes, ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")]

    def _left_named(self, scope: ScopeV1, values: Sequence[str],
                    digests: Set[ContentBindingDigest], *,
                    fact: Set[ContentBindingDigest] = frozenset(), hidden: Set[str] = frozenset(),
                    near: Sequence[str] = ()) -> bool:
        """Whether a read still shows a value a confirmation forgot (`forget_left`): one of
        ``values`` as `value_shown` reads it, a name told without the word it ends with as
        `part_shown` reads it ("Wrenfield" of the asked "Wrenfield Cafe", never the town in
        "lives in Wrenfield"), or another value whose keyed digest is one of ``digests`` (the
        values the user's words name, `_asked_digests`, found again among the values of the
        texts ``near`` the plan: what it took and the scope's memories). Of a request that
        states a fact of the user, a name whose keyed digest is one of ``fact``
        (``FACT_NAME_PURPOSE``) counts in a memory the confirmation hid (``hidden``: History
        still shows it), and in a text that states the fact again with the request's verb
        (``FACT_VERB_PURPOSE``, `forget_left.restates_fact`: "The user works at Northwind as an
        analyst." after "forget that I worked at Northwind"). It reads every version of a
        memory that History shows (`_history_statements`: the memories the list hides behind
        a forget's names too) and every sentence of the scope's messages that Search delivers
        (`_search_pieces`: an assistant's too; never the words of a forget request, which
        Search withholds). A text that shows none of the characters of the values or of the
        stated fact's names (found again among what the plan took) is not read further
        (`_probe`)."""
        if not values and not digests and not fact:
            return False
        writer = self._writer

        def key(value: str) -> ContentBindingDigest:
            return writer.bind_content(ASKED_VALUE_PURPOSE, value_key(value))

        names: dict[str, bool] = {}

        def fact_name(value: str) -> bool:
            if fact and value not in names:
                names[value] = writer.bind_content(FACT_NAME_PURPOSE, value_key(value)) in fact
            return names.get(value, False)

        values = list(values)
        unknown = set(digests) - {key(value) for value in values}

        def resolve(texts: Iterable[str], *, pieces: bool) -> None:
            for text in texts:
                for value in (*value_candidates(text), *(_han_pieces(text) if pieces else ())):
                    if key(value) in unknown:
                        values.append(value)
                        unknown.discard(key(value))

        # A value the user's words name that no text the plan took gives as one of its values
        # (a Han name inside a longer run, a place a part gives, a Latin word of an address)
        # is found among the pieces of what the plan took, or among the values of the
        # scope's memories.
        if unknown:
            resolve(near, pieces=True)
        if unknown:
            resolve((row.statement for row in self._memories(scope)), pieces=False)
        # A name told without the word it ends with is read as that name only, never as a
        # value of its own, also where a forgotten text gave it alone.
        parts = {part for value in values if (part := named_part(value)) != value
                 and key(part) in digests}
        unknown -= {key(part) for part in parts}
        plain = [value for value in values if value not in parts]
        probes = {_probe(value) for value in (*values, *parts)}
        # The names of a stated fact are found again among the values of what the plan took,
        # so a text is read for the fact only where it holds one's characters; none found,
        # every text opening with the user is read.
        verbs: dict[str, bool] = {}
        named_facts = {value for text in near for value in value_candidates(text)
                       if fact_name(value)} if fact else set[str]()
        probes |= {_probe(name) for name in named_facts}

        def restated(text: str) -> bool:
            verb = user_verb(text) if fact else None
            if verb is None:
                return False
            if verb not in verbs:
                verbs[verb] = writer.bind_content(FACT_VERB_PURPOSE, verb) in fact
            return verbs[verb] and restates_fact(
                text, [verb], [value for value in value_candidates(text) if fact_name(value)])

        def read(text: str) -> bool:
            """Whether a text may show a value: it holds a probe's characters (a date's or an
            amount's: a digit, `_FIGURED`), or opens with the user when no name of a stated
            fact was found (`restated`), or a value is still unknown."""
            folded = _folded(text)
            squeezed = _SQUEEZE.sub("", folded)
            return bool(unknown) or any(
                probe in folded or probe in squeezed if probe
                else _FIGURED.search(text) is not None for probe in probes) or (
                bool(fact) and not named_facts and user_verb(text) is not None)

        def shown(text: str) -> bool:
            if not read(text):
                return False
            if any(value_shown(value, text) for value in plain) or any(
                    part_shown(part, text) for part in parts) or restated(text):
                return True
            return bool(unknown) and any(key(value) in unknown for value in value_candidates(text))

        for memory_id, statement in self._history_statements(
                scope, lambda memory_id, text: memory_id in hidden or read(text)):
            if shown(statement) or (memory_id in hidden and any(
                    fact_name(value) for value in value_candidates(statement))):
                return True
        evidence = self._scope_evidence(scope, lambda text: bool(unknown) or (
            bool(fact) and not named_facts) or read(text))
        return any(shown(piece[start:end]) for part in evidence for piece in _search_pieces(part)
                   for start, end in request_sentences(piece))

    def _scope_evidence(self, scope: ScopeV1,
                        wanted: Callable[[str], bool]) -> list[Mapping[str, object]]:
        """The scope's active Evidence parts whose text ``wanted`` reads. Their ids are paged
        without their content (`IndexedReader.finalize_scope_headers`) and each part is read
        by its id (`Writer.get_row`), whose memo holds the images the confirmation's own reads
        restored: a page of whole parts copies every part's embedding. When the memo keeps
        fewer than two in three of them (`Writer.keeps_evidence_image`), the parts are paged
        whole instead, which costs less than reading each by its id."""
        writer = self._writer
        with writer.write_scope():
            reader = writer.indexed_reader()
            ids: list[str] = []
            after: str | None = None
            while True:
                headers = reader.finalize_scope_headers(scope, "evidence", after=after,
                                                        limit=MAX_PAGE_SIZE)
                ids += [cast(str, header["object_id"]) for header in headers]
                if len(headers) < MAX_PAGE_SIZE:
                    break
                after = ids[-1]
            if 3 * sum(not writer.keeps_evidence_image(object_id) for object_id in ids) > len(ids):
                txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                rows: Iterable[Mapping[str, object] | None] = _evidence_pages(txn, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            else:
                rows = (_evidence(writer, object_id) for object_id in ids)
            return [row for row in rows if row is not None and row["state"] == "active"
                    and (row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)
                    and wanted(cast(str, row["text"]))]

    def _history_statements(
        self, scope: ScopeV1, wanted: Callable[[str, str], bool] | None = None,
    ) -> list[tuple[str, str]]:
        """Each memory id with the statement of every version of it that History shows: each
        memory not erased, every version whose content is readable (``p_ver``), but those it
        redacts (``publication/history``: at or before an ``erase`` version, or before a
        forget's rewording). A memory the list or Search hide behind a forget's names is still
        shown there by its id. With ``wanted`` (a memory's id and a version's statement), only
        the versions it wants are read for readability, so a long history is read once."""
        writer = self._writer
        found: list[tuple[str, str]] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for listed in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                    scope_id=scope.scope_id)):
                if listed["lifecycle_state"] == "erased":
                    continue
                head = writer.get_row("revision", listed["current_revision_id"])
                if head is None:
                    continue
                memory_id = cast(str, listed["object_id"])
                chain = [head] if head["version"] <= 1 else list(
                    txn.pages(RevisionRows(memory_id=memory_id)))
                by_version = {row["version"]: row for row in chain}
                erased = max((row["version"] for row in chain if row["op"] == "erase"),
                             default=0)
                reworded = max((row["version"] for row in chain if row["op"] == "requote"
                                and (earlier := by_version.get(row["version"] - 1)) is not None
                                and earlier["snapshot"]["statement_digest"]
                                != row["snapshot"]["statement_digest"]), default=0)
                for row in chain:
                    if row["version"] <= erased or row["version"] < reworded:
                        continue
                    if wanted is not None and not wanted(
                            memory_id, cast(str, row["snapshot"]["statement"])):
                        continue
                    snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
                    if read.p_ver(snapshot):
                        found.append((memory_id, snapshot.statement))
        return list(dict.fromkeys(found))

    def _left_reworded(self, scope: ScopeV1, reworded: Sequence[tuple[str, str]],
                       read: Set[str] = frozenset()) -> bool:
        """Whether a value a rewording left out with the words naming it as replaced (a contrast
        tail, a clause saying it no longer holds, a place left, `replaced_values`) is still
        readable: a current memory's statement, or a readable byte of the Evidence ``read``,
        shows it, a number or code whole or by one of its forms (`code_forms`: "0471" is no
        part of "020 7946 0471"). ``reworded`` holds each memory's
        statement before and after ("The user's locker code is 8836 now, not 4471." and "The
        user's locker code is 8836 now."). ``read`` names the Evidence the plan withholds from
        and the Evidence the reworded memories quote. Only a name, a Han value, a code or an
        e-mail address is read: a plain word another fact may share ("bus") is not. A sentence
        that asks to forget is the request's own."""
        values = [value for old, new in reworded for value in replaced_values(old, [old])
                  if not shows(new, value) and (
                      forgotten_values(value, [value]) or code_forms(value, value)
                      or "@" in value)]
        if not values:
            return False

        def shown(text: str) -> bool:
            return any(bool(code_spans(value, text)) if is_code(value) else shows(text, value)
                       for value in values)

        if any(shown(row.statement) for row in self._memories(scope)):
            return True
        writer = self._writer
        with writer.write_scope():
            evidence = [row for evidence_id in sorted(read)
                        if (row := _evidence(writer, evidence_id)) is not None
                        and (row["scope_kind"], row["scope_id"]) == (
                            scope.scope_kind, scope.scope_id) and row["state"] == "active"]
        return any(shown(sentence) for part in evidence for piece in _unheld_pieces(part)
                   for start, end in request_sentences(piece)
                   if _ASK_VERB.match(sentence := piece[start:end]) is None
                   and not requested(sentence, complete=True))

    def _left_shown(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], facts: Sequence[str],
                    gone: Sequence[_Candidate], listed: Sequence[_Candidate],
                    taken: Sequence[str], older: Set[str] = frozenset()) -> bool:
        """Whether a confirmation left readable what it made unreadable or what its prepare
        listed as going, which Search or the list would show.

        A memory it removed or hid (``gone``), or a past one it left (a later memory replaced
        it, and the reads may hide it by the forget's names: "The user goes to Corebody Gym on
        Mondays." beside a forgotten "The user does not go to Corebody Gym anymore."), leaves
        its sentence when no byte of its quotes is withheld, no current memory still read
        quotes any of them, and a quote still shows a name, value, number or code of a memory
        the plan took (``taken``, bundles too, and the older values it removed or hid;
        `_named_values`: a statement's own, no place it is in) that the memory shows too, as
        whole words (`_shows`: no piece of a longer Han word), or shows no Latin letter where
        those values are all Latin (a Chinese quote of "The user's home is on Wutong Road."):
        "I go to Corebody Gym on Mondays." after its memory went. Such a memory is read for
        the places a memory the plan took gives after "in", "at" or "from" too
        (`_located_places`: "Corebody Gym" of "The user trains in Corebody Gym on Mondays."),
        each one it gives as a value of its own, a whole name of its statement, not as where
        it is ("The user's sister lives in Leeds." shares no value with "The user's dentist
        works in Leeds.", nor "The user's gym is Leeds Fitness.").
        An older memory (one past
        before the confirmation, ``older``, or past now) is read for the place it gives as
        where someone lives too, when a memory the plan took or a sentence it withheld gives
        that place so (`_dwelling_places`: "Brackenmoor" of "The user lives in Brackenmoor."
        beside a forgotten "The user used to live in Brackenmoor."). A memory its prepare
        listed as going (``listed``) that is still read is left when its statement shows such
        a value of the facts it forgot (``facts``, no bundle), of the sentences withheld
        (``spans``) or of the memories removed, which no readable part of their own quotes
        still shows. A quote that asks to forget is the request's own."""
        if not gone and not listed and not taken and not spans:
            return False
        writer = self._writer
        unseen = {row.memory_id for row in gone}
        current = self._memories(scope, past=True)
        present = {row.memory_id for row in self._memories(scope)} - unseen
        read = [span for row in current if row.memory_id in present for span in row.quotes]
        past = [row for row in current if row.memory_id not in present | unseen]
        words = _vocabulary([row.statement for row in (*current, *gone)])
        olders = {*(row.memory_id for row in past), *(unseen & older)}
        dwelling = {place for text in (*taken, *self._quote_texts(list(spans))) if text
                    for place in _dwelling_places(text)}
        for row in (*gone, *past) if taken or dwelling else ():
            texts = [text for text in self._quote_texts(row.quotes) if text]
            if not texts or any(_overlaps(span, read) for span in row.quotes) or any(
                    _ASK_VERB.match(text) is not None or requested(text, complete=True)
                    for text in texts):
                continue
            with writer.write_scope():
                if not all(self._unheld(span, whole=True) for span in row.quotes):
                    continue
            # A place is read only as a whole name of the memory's own, never as a word of a
            # longer one ("Leeds" of "The user's gym is Leeds Fitness.").
            whole = {run for found in forgotten_values(row.statement, [row.statement])
                     if (run := _untitled(found))}
            values = {value for fact in taken
                      for value in _named_values([row.statement, *texts], fact)} | {
                place for fact in taken for place in _located_places(fact)
                if place in whole
                and any(_shows(place, part, words) for part in (row.statement, *texts))
                and _own_values(row.statement, [place])} | (
                _dwelling_places(row.statement) & dwelling if row.memory_id in olders
                else set[str]())
            if any(_value_shown(value, text, words) for value in values for text in texts) or (
                    values and all(value.isascii() for value in values)
                    and not any(_LATIN_LETTER.search(text) for text in texts)):
                return True
        if not listed:
            return False
        kept = {row.memory_id for row in current}
        sources = [*facts, *(text for text in self._quote_texts(list(spans)) if text)]
        # A memory removed with part of its quotes still readable (a rewording that was not
        # written) forgot none of what those parts show: "翠竹" of "The user moved from 莲塘 to
        # 翠竹 last year." over "我去年从莲塘搬到了翠竹" with "从莲塘" withheld.
        removed = [(row.statement, self._quote_pieces(row.quotes)) for row in gone
                   if row.memory_id not in kept]
        return any(_value_shown(value, row.statement, words) for row in listed
                   for source in sources
                   for value in _named_values([row.statement], source)) or any(
            _value_shown(value, row.statement, words) for row in listed
            for statement, pieces in removed
            for value in _named_values([row.statement], statement)
            if not any(_value_shown(value, piece, words) for piece in pieces))

    def _left_told(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                   facts: Sequence[str]) -> bool:
        """Whether a confirmed plan left readable what it said it forgets: one of its
        sentences (``spans``) with no byte withheld (the parts other memories quote may stay,
        never the whole sentence), or a current memory that still names a name, value or
        number of a fact it forgot (``facts``) as not, or no longer, the case, in its
        statement or in a readable part of a quote (`_names_forgotten`, `_contrast_spans`),
        as its prepare reads them, or a readable sentence of the scope's messages that does
        ("We moved from Thistle Road to Saffron Avenue."), which Search would find. A
        sentence that asks to forget is the request's own and is not read."""
        writer = self._writer
        with writer.write_scope():
            if any(self._unheld(span, whole=True) for span in spans):
                return True
        if not facts:
            return False
        for row in self._memories(scope):
            if any(_names_forgotten(row.statement, fact) for fact in facts):
                return True
            parts = [part for quote, text in zip(row.quotes, self._quote_texts(row.quotes),
                                                 strict=True) if text
                     for fact in facts for part in _contrast_spans(quote, text, [fact],
                                                                   fact=fact)]
            with writer.write_scope():
                if any(self._unheld(part) for part in parts):
                    return True
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            evidence = [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                        if row["state"] == "active"]
        return any(
            _names_forgotten(text, fact) for part in evidence
            for _, text in self._readable(part)
            if _ASK_VERB.match(text) is None and not requested(text, complete=True)
            for fact in facts)

    def _unheld(self, span: QuoteSpanV1, *, whole: bool = False) -> bool:
        """Whether a byte of a span is readable: its Evidence is active and no withheld range
        covers it whole; with ``whole``, whether every byte is: no withheld range meets it
        (under the Writer scope)."""
        row = _evidence(self._writer, span.evidence_id)
        if row is None or row["state"] != "active":
            return False
        held = [(cast(int, part["byte_start"]), cast(int, part["byte_end"]))
                for part in row["withheld_spans"]]
        if whole:
            return not any(low < span.byte_end and span.byte_start < high for low, high in held)
        return not _covered(span.byte_start, span.byte_end, held)

    def _lost(
        self, scope: ScopeV1, before: Set[str], kept: Set[str], hidden: Set[str] = frozenset(),
        wordings: Sequence[ForgetRewordV1] = (),
    ) -> tuple[set[str], list[ForgetStatementAffectedV1]]:
        """What a complete forget did to the memories readable ``before`` it.

        Returns the memories no longer readable that the forget's plan did not keep, each a
        removal of the fact (a target, a memory the cascade forgot, or one whose only support
        stated the fact and is withheld now), and the kept ones it changed all the same, each
        ``forgotten`` when its memory is gone or erased and ``unreadable`` otherwise; a memory
        still readable that the names the forget stamped now hide (``hidden``, `_hidden`) is
        ``unreadable`` too, whether the plan read it or not; and each memory it reworded
        (``wordings``: readable now under its new statement) ``reworded``; a memory the
        prepare named as reworded that is lost all the same counts as kept.
        """
        current = {row.memory_id: row for row in self._memories(scope)}
        lost = set(before) - {row.memory_id for row in self._memories(scope, past=True)}
        # A memory the prepare named as reworded is reported as such or with what befell it.
        kept = {*kept, *(wording.memory_id for wording in wordings)}
        affected: list[ForgetStatementAffectedV1] = []
        writer = self._writer
        with writer.write_scope():
            for memory_id in sorted(lost & kept):
                item = writer.get_row("item", memory_id)
                affected.append(ForgetStatementAffectedV1(
                    memory_id=memory_id,
                    effect="unreadable" if item is not None
                    and item["lifecycle_state"] == "active" else "forgotten"))
        affected += [ForgetStatementAffectedV1(memory_id=memory_id, effect="unreadable")
                     for memory_id in sorted(set(hidden) - lost)]
        affected += [ForgetStatementAffectedV1(memory_id=wording.memory_id, effect="reworded")
                     for wording in sorted(wordings, key=lambda wording: wording.memory_id)
                     if wording.memory_id in before and wording.memory_id in current
                     and current[wording.memory_id].statement == wording.statement
                     and wording.base_digest != statement_digest(wording.statement)]
        return lost - set(kept), affected

    def _wordings(self, scope: ScopeV1, plan: ContentBindingDigest,
                  record: _PlanRecord) -> tuple[ForgetRewordV1, ...]:
        """The rewordings a plan's prepare recorded (`_remember_kept`), with the vectors it
        kept for this confirmation, or embedded again when this process holds none."""
        cached = self._wording_cache.pop((scope.scope_id, str(plan)), ())
        wanted = {wording.memory_id for wording in record.rewordings}
        if cached and {wording.memory_id for wording in cached} == wanted:
            return cached
        found, _ = self._embedded(scope, {wording.memory_id: wording
                                          for wording in record.rewordings})
        return tuple(found.values())

    def _planned_seed(self, targets: Sequence[ForgetStatementTargetV1]) -> ForgetSeedV1 | None:
        """A plan's sentences' tombstone when none of its memories withheld them: the first
        planned head's statement and vector, a statement of the fact the plan bound."""
        writer = self._writer
        with writer.write_scope():
            for target in targets:
                head = writer.get_row("revision", target.expected_revision_id)
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if snapshot.embedding_space and any(snapshot.embedding):
                    return ForgetSeedV1(statement=canonical_statement(snapshot.statement),
                                        embedding=list(snapshot.embedding),
                                        embedding_space=snapshot.embedding_space)
        return None

    def _target_quotes(self, targets: Sequence[ForgetStatementTargetV1]) -> list[QuoteSpanV1]:
        """The quotes of the targets' current heads, read before they are forgotten."""
        found: list[QuoteSpanV1] = []
        writer = self._writer
        with writer.write_scope():
            for target in targets:
                item = writer.get_row("item", target.memory_id)
                head = None if item is None else writer.get_row(
                    "revision", item["current_revision_id"])
                if head is not None:
                    found += MemorySnapshotV2.model_validate(head["snapshot"]).quote_spans
        return found

    def _forget(
        self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
        target: ForgetStatementTargetV1, *, restating: Sequence[QuoteSpanV1] = (),
        seed: ForgetSeedV1 | None = None, enforces: int | None = None,
        allowed: Set[str] = frozenset(), listed: Set[str] | None = None,
        support_only: bool = False, modifier: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
    ) -> ForgetStatementOutcomeV1:
        """One target's forget; ``restating`` sentences join its S, a bundled target's
        ``seed`` is its tombstone, and ``enforces`` is the admission time of the forget a
        relearn check enforces on it (`ForgetOwner.prepare`: the forget shadow's stamps then
        stay where that forget put them). A complete forget takes beyond the
        base links only what the judge confirmed (``allowed``) and, with ``listed``, refuses
        to take a memory its prepare did not name; with ``support_only`` (the cascade's) it
        takes no replacer; with ``modifier`` the user asked to forget only a modifier of a thing
        of theirs (``asks_modifier``, `ForgetOwner.prepare`'s ``modifier_only``). It rewords the
        ``rewordings``' memories it settles."""
        state, head, content_hash = self._state(scope, target)
        if state != "pending":
            return ForgetStatementOutcomeV1(
                memory_id=target.memory_id,
                outcome="forgotten_earlier" if state == "gone" else "changed")
        try:
            prepared = self._owner.prepare(
                scope, grant, session_id=session_id, memory_id=target.memory_id,
                expected_revision_id=head, restating=restating, seed=seed,
                enforces=enforces, allowed=sorted(allowed)[:MAX_FORGET_KEPT_LISTED],
                listed=None if listed is None else sorted(listed), support_only=support_only,
                modifier_only=modifier,
                rewordings=[wording for wording in rewordings
                            if wording.memory_id != target.memory_id], asked=sorted(asked),
                name_asked=name_asked, requests=_REQUESTS.get())
            done = self._owner.forget(
                scope, grant, session_id=session_id, memory_id=target.memory_id,
                expected_revision_id=head, expected_content_hash=content_hash,
                intent=prepared.intent_key)
        except QuoteMemError as error:
            if error.code not in ("operation_conflict", "scope_denied"):
                raise
            state = self._state(scope, target)[0]
            return ForgetStatementOutcomeV1(
                memory_id=target.memory_id,
                outcome="forgotten_earlier" if state == "gone" else "changed")
        _note_ran(done, enforces)
        return ForgetStatementOutcomeV1(
            memory_id=target.memory_id, outcome="verified",
            controller_run_id=done.controller_run_id, receipt_ref=ArtifactId(done.receipt_ref),
            receipt=done.receipt)

    def _state(
        self, scope: ScopeV1, target: ForgetStatementTargetV1,
    ) -> tuple[TargetState, str, str]:
        """A target's state, with the head and content hash its forget binds when pending.

        An earlier target's forget may requote this one on its readable support or drop
        its keywords: the statement the plan bound is unchanged, so the
        target is pending at its new head (``requoted_from``).
        """
        writer = self._writer
        with writer.write_scope():
            item = writer.get_row("item", target.memory_id)
            if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                return "gone", "", ""
            head = writer.get_row("revision", item["current_revision_id"])
            planned = head
            while planned is not None and planned["object_id"] != target.expected_revision_id:
                previous = (None if planned["previous_revision_id"] is None
                            else writer.get_row("revision", planned["previous_revision_id"]))
                planned = (previous if previous is not None and requoted_from(planned, previous)
                           else None)
        if head is None or planned is None or (
                planned["content_hash"] != target.expected_content_hash):
            return "changed", "", ""
        return "pending", head["object_id"], head["content_hash"]

    def _check_unchanged(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1) -> None:
        """Before any target is forgotten, the scope must read as the plan read it.

        Another forget that finished after the prepare moves the scope's ``erase_epoch``. That
        alone does not cancel the plan: it stands when it is still exactly what was prepared
        (`ForgetOwner.plan_still_exact`): every memory it read, targets and every memory the
        prepare listed, judged allowed, kept as residue or rewords, unchanged since the
        prepare, with the same heads; no byte its sentences and memories quote withheld
        since; no tombstone or memory of its facts written since. A candidate the judge
        passed over may have been erased meanwhile; any other change to one refuses. The
        prepare's time is ``expires_at - INTENT_TTL_MS``, which the plan binding seals with
        the epoch, so a forged or replayed plan fails the binding before this, and a stale
        one fails here.
        """
        writer = self._writer
        # A target a complete prepare read past (a promoted one, ``_promoted``) need not be
        # current: its own forget checks its head as every target's does. Any other memory
        # the plan read, and in every other mode every one, must still be current.
        record = self._planned(scope, request.plan_binding) if self._complete() else None
        past = record.past if record is not None else frozenset[str]()
        with writer.write_scope():
            epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            moved = epoch != request.erase_epoch
            if moved and not self._plan_stands(scope, request, record):
                raise QuoteMemError("operation_conflict", "The scope changed since the plan")
            # A candidate the judge read and passed over that another forget erased since
            # (its memory is gone) does not change what the plan forgets; any other change to
            # a candidate does, as does the loss of one the plan acts on.
            acted = _acted_on(request, record)
            for row in request.candidates:
                item = writer.get_row("item", row.memory_id)
                if item is None and moved and row.memory_id not in acted:
                    continue
                if item is None or item["current_revision_id"] != row.revision_id or (
                        item["lifecycle_state"] != "active" and row.memory_id not in past):
                    raise QuoteMemError("operation_conflict", "The scope changed since the plan")

    def _plan_stands(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                     record: _PlanRecord | None) -> bool:
        """Whether a plan read at an older ``erase_epoch`` is still exact (`_check_unchanged`).

        A complete workspace's plan stands only with its prepare's record (``held``), so the
        memories the prepare listed are compared too; the targets' heads are compared with
        the plan's expected heads.
        """
        if self._complete() and (record is None or not record.held):
            return False
        writer = self._writer
        for target in request.targets:
            item = writer.get_row("item", target.memory_id)
            head = None if item is None else writer.get_row(
                "revision", item["current_revision_id"])
            if head is None or (item is not None and (
                    item["current_revision_id"] != target.expected_revision_id)) or (
                    head["content_hash"] != target.expected_content_hash):
                return False
        # The candidates the judge passed over are checked by `_check_unchanged`.
        memories = set(_acted_on(request, record))
        digests: set[str] = set()
        entities: set[str] = set()
        for target in request.targets:
            item = writer.get_row("item", target.memory_id)
            if item is not None:
                digests.add(item["statement_digest"])
                if item["entity_id"]:
                    entities.add(item["entity_id"])
        return self._owner.plan_still_exact(
            scope, since_ms=request.expires_at - INTENT_TTL_MS,
            since_epoch=request.erase_epoch, memories=memories,
            spans=request.spans, digests=digests, entities=entities)


def _acted_on(request: MemoryForgetStatementRequestV1, record: _PlanRecord | None) -> set[str]:
    """The memories a statement plan forgets, lists, allows, keeps as residue or rewords."""
    acted = {row.memory_id for row in request.targets}
    if record is not None:
        acted.update(record.listed, record.allowed, record.residue,
                     (plan.memory_id for plan in record.rewordings))
    return acted


def _target(message: str) -> str:
    """The target a vote's user message asks about (`forget_pick._message`)."""
    try:
        return str(cast(dict[str, object], json.loads(message))["target"])
    except (KeyError, TypeError, ValueError):
        raise QuoteMemError("binding_mismatch", "A forget-pick vote lost its target") from None


def _rewordings(message: str) -> bool:
    """Whether a ``tells`` vote's user message asks of rewordings (`forget_pick.tells`)."""
    try:
        return json.loads(message).get("rewordings") is True
    except (AttributeError, ValueError):
        return False


def _decision(pick: ForgetPickV1, statement: str) -> ForgetStatementDecisionV1:
    """The pick's votes, with the prompt its classify votes of ``statement`` sent."""
    _, version, digest = forget_prompt("classify", statement)
    return ForgetStatementDecisionV1(
        prompt_version=cast(PickPromptVersion, version),
        prompt_digest=digest, method=pick.method, calls=pick.calls,
        answered=sum(stage.answered for stage in pick.stages), fallbacks=pick.fallbacks,
        votes=[ForgetStatementVoteV1(
            stage=stage.stage, key=decision.key, votes=dict(decision.votes),
            decided=decision.decided, fallback=decision.fallback,
        ) for stage in pick.stages for decision in stage.decisions],
    )


def forget_pick_sender(
    provider: StructuredInferenceProvider, binding: InferenceBindingV1,
    bind: Callable[[str, object], ContentBindingDigest], *, thinking: bool = False,
    timeout_ms: int = FORGET_PICK_TIMEOUT_MS, hedge_seconds: float | None = None,
) -> Send:
    """Send forget-pick votes through the judge's provider under its binding.

    Each vote is one ``memory-forget-pick-v2`` request with the judge binding's
    provider, model and reasoning effort, the timeout and retries, and the pinned
    prompt. A call that ends ``provider_unavailable`` or ``schema_invalid`` is an
    unanswered vote; any other error propagates.

    The ``agent`` mode's forgets send their votes without model reasoning
    (``thinking``, when the binding's provider takes it), under a shorter ``timeout_ms``,
    and hedged: a vote still unanswered after ``hedge_seconds`` is sent once more with the
    same message, and the first valid reply is the vote's. A hedge never changes what a
    vote says, only how long its slowest call holds the round.

    Args:
        provider: The structured inference provider.
        binding: The memory judge's binding.
        bind: The keyed content binding for the request digests.
        thinking: Send each vote with its reasoning disabled.
        timeout_ms: Each vote's call timeout.
        hedge_seconds: When a vote is sent again; None never.

    Returns:
        Send: The sender `pick_targets` takes.
    """

    def send(stage: Stage, message: str) -> ForgetPickOutput | None:
        schema = {"classify": FORGET_PICK_CLASSIFY_SCHEMA_ID,
                  "remainders": FORGET_PICK_REMAINDERS_SCHEMA_ID,
                  "tells": FORGET_PICK_TELLS_SCHEMA_ID}[stage]
        # A complete forget's ``tells`` votes send their own prompt, and a detail request's
        # votes theirs; the pick's stays pinned for every other target.
        prompt, version, digest = forget_prompt(stage, _target(message),
                                                rewordings=_rewordings(message))
        request = InferenceRequest(
            purpose="judge", provider=cast(Literal["openai"], binding.provider),
            requested_model=binding.requested_model, schema_id=schema,
            prompt_version=version,
            input_digest=bind("forget-pick-input", {"message": message}),
            context_digest=bind("forget-pick-context", {
                "schema": schema, "prompt": digest}),
            messages=[Message(role="system", content=prompt),
                      Message(role="user", content=message)],
            timeout_ms=timeout_ms,
            retry_policy=binding.retry_policy.model_copy(update={
                "max_read_timeouts": FORGET_PICK_MAX_READ_TIMEOUTS,
            }),
            reasoning_effort=binding.reasoning_effort,
            thinking="disabled" if thinking else None,
        )
        if hashlib.sha256(request.messages[0].content.encode("utf-8")).hexdigest() != digest:
            raise QuoteMemError("binding_mismatch", "The forget pick changed its pinned prompt")
        try:
            output = provider.infer(request).output
        except QuoteMemError as error:
            if error.code not in _VOTE_ERRORS:
                raise
            return None
        if isinstance(output, ForgetPickClassifyV1 | ForgetPickRemaindersV1 | ForgetPickTellsV1):
            return output
        return None

    if hedge_seconds is None:
        return send

    def hedged(stage: Stage, message: str) -> ForgetPickOutput | None:
        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="quotemem-forget-hedge")
        try:
            first = pool.submit(contextvars.copy_context().run, send, stage, message)
            done, _ = wait([first], timeout=hedge_seconds)
            if done:
                return first.result()
            pending = {first, pool.submit(contextvars.copy_context().run, send, stage,
                                          message)}
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    if (reply := future.result()) is not None:
                        return reply
            return None
        finally:
            # A slower duplicate is left to finish on its own; its reply is not read.
            pool.shutdown(wait=False, cancel_futures=True)

    return hedged
