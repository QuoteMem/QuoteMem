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

Every forget is complete: after a confirmation, and after an in-chat forget, every memory a
forget left without readable support is forgotten too (`StatementForget._cascade`), and the
in-chat forget also takes the memories recording its requests, the other memories stating
the fact, and withholds the sentences restating it (`StatementForget.chat_forget`).

A prepare is complete too (`StatementForget._prepare_complete`):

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
  value, ``_beyond_the_words``) and in chat. What a word rule withholds alone is only the words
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
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, contextmanager
from copy import copy
from dataclasses import dataclass, field, replace
from itertools import batched, chain
from types import MappingProxyType
from typing import Any, Final, Literal, cast, overload

from quotemem.agent.cut_values import clip
from quotemem.api.bench import SearchRequest, SearchResult
from quotemem.api.bench_service import SearchOperation
from quotemem.api.memory_forget import (
    ForgetStatementAffectedV1,
    ForgetStatementCandidateRefV1,
    ForgetStatementEarlierV1,
    ForgetStatementOutcomeV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
)
from quotemem.core import forget_thinking, privacy_epoch
from quotemem.core.calibration import calibration
from quotemem.core.controls import (
    HANDLED_PURPOSE,
    MAX_FORGET_MARKS,
    ForgetAddEntryV1,
    ForgetAddPartV1,
    ForgetAddRangeV1,
    ForgetMarksV1,
    ForgetPlanWordsV1,
    ForgetRewordPlanV1,
    ForgetWithdrawnV1,
)
from quotemem.core.ended_parts import (
    _EN_USER,  # pyright: ignore[reportPrivateUsage]
    _EN_VOID,  # pyright: ignore[reportPrivateUsage]
    _HAN_OLD_VALUE,  # pyright: ignore[reportPrivateUsage]
    _HAN_RUN,  # pyright: ignore[reportPrivateUsage]
    _KIN,  # pyright: ignore[reportPrivateUsage]
    _OWNER,  # pyright: ignore[reportPrivateUsage]
    _PLAIN,  # pyright: ignore[reportPrivateUsage]
    _QUALIFIERS,  # pyright: ignore[reportPrivateUsage]
    _SUBJECT_ENDS,  # pyright: ignore[reportPrivateUsage]
    _VERBS,  # pyright: ignore[reportPrivateUsage]
    EMAIL_VALUE,
    _clause_at,  # pyright: ignore[reportPrivateUsage]
    _ended_parts,  # pyright: ignore[reportPrivateUsage]
    _han_void,  # pyright: ignore[reportPrivateUsage]
    _Subject,  # pyright: ignore[reportPrivateUsage]
    _subject,  # pyright: ignore[reportPrivateUsage]
    _subject_split,  # pyright: ignore[reportPrivateUsage]
    over,
    replaced_part,
    still_told,
)
from quotemem.core.entities import (
    DESCRIPTIVE,
    FORMER,
    NAME,
    USER,
    MemorySnapshotV2,
    QuoteSpanV1,
    given_naming,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import extraction_pipeline
from quotemem.core.forget import ForgetAccountV1, ForgetReceiptV3, ForgetRemainV1, TopicSearchV1
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute,
    detail_request,
    detail_reworded,
    names_only,
    quote_forms,
    quote_ranges,
    rest_told,
    shows_age,
    workplace_values,
)
from quotemem.core.forget_detail import detail_values as detail_request_values
from quotemem.core.forget_left import (
    ASKED_VALUE_PURPOSE,
    CALENDAR_NAMES,
    LATIN_EMAIL,
    ask_clause,
    tells_now,
    untitled,
    user_verb,
    value_key,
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
    direct_user_tie,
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
from quotemem.core.forget_match import (
    ties as subject_ties,
)
from quotemem.core.forget_outcome import INCOMPLETE, VERIFIED, ChatStatus, Status
from quotemem.core.forget_parts import BEARER, RELATION, WHOLE, Wish, current_parts, using_parts
from quotemem.core.forget_pick import (
    FORGET_PICK_CLASSIFY_SCHEMA_ID,
    FORGET_PICK_MAX_READ_TIMEOUTS,
    FORGET_PICK_REMAINDERS_SCHEMA_ID,
    FORGET_PICK_TELLS_SCHEMA_ID,
    FORGET_PICK_TIMEOUT_MS,
    IDENTITY,
    MAX_FORGET_CANDIDATES,
    MAX_FORGET_STATEMENT_CHARS,
    PART,
    UNRELATED,
    ForgetPickClassifyV1,
    ForgetPickOutput,
    ForgetPickRemaindersV1,
    ForgetPickTellsV1,
    ForgetPickV1,
    PickText,
    Role,
    Send,
    Stage,
    forget_prompt,
    left_split,
    named_by_one,
    pick_targets,
    tells,
    unsaid,
)
from quotemem.core.forget_remainder import readable_text
from quotemem.core.forget_reword import (
    CODE_RUN,
    HAN_CONTRAST,
    MAX_REWORDINGS,
    Projection,
    ValueList,
    aligned_values,
    asked_kinds,
    asked_sources,
    asked_values,
    change_parts,
    code_forms,
    code_spans,
    contrast_tail,
    contrasted_values,
    coordinated_remainder,
    corrected_field,
    existence_of,
    forgotten_values,
    han_forms,
    is_code,
    kind_of,
    kind_word,
    left_out,
    linked_projection,
    listed_names,
    listed_values,
    member_removed,
    named_part,
    quoted_apposition,
    quoted_projections,
    replaced_values,
    reworded_statement,
    selected_value,
    shows,
    telling_clauses,
    tie_descriptions,
    title_before,
    value_pattern,
)
from quotemem.core.forget_state import (
    MAX_INTENT_REQUESTS,
    MAX_RESTATING_SPANS,
    ForgetRewordV1,
    ForgetSeedV1,
    ReplyEchoV1,
)
from quotemem.core.forgotten_names import (
    NEUTRAL,
    asked_name,
    naming_statement,
    tie_of,
    written_form,
)
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, new_ulid
from quotemem.core.inference import (
    MAX_JUDGE_CONCURRENCY,
    InferenceBindingV1,
    ReasoningEffort,
)
from quotemem.core.judge_structure import distinctive_words, repeated_predicate
from quotemem.core.privacy import (
    clause_pieces,
    clause_words,
    english,
    fact_terms,
    naming_value,
    shown_terms,
    support_words,
)
from quotemem.core.privacy_words import MARKS
from quotemem.core.query import ScopeV1
from quotemem.core.readability import Readability
from quotemem.core.recall import SUMMARY_ONLY_ORIGINS
from quotemem.core.recall_agent import (
    SHADOW_PURPOSE,
    content_terms,
    content_words,
    distinct_name_head,
    replacement_ranges,
    request_sentences,
    word_stem,
)
from quotemem.core.relearn import Forgotten, Told, group_told
from quotemem.core.relearn import relearned as relearns
from quotemem.core.relearn import told as told_quote
from quotemem.core.retained_policy import read_released_extraction_config
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL, MESSAGE_ROLE_USER
from quotemem.core.sensitivity_rules import CREDENTIALS
from quotemem.core.session_rollup import RESTATED_SHARE
from quotemem.core.shared_clause import spoken_clauses
from quotemem.core.snapshot_memo import snapshot_unit
from quotemem.core.statement import (
    canonical_statement,
    name_norm,
    own_token,
    statement_digest,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.core.vector_score import (
    SCORED_TOGETHER,
    UnitRows,
    UnitVector,
    cosine,
    unit_vector,
)
from quotemem.core.written_names import misspelt_in
from quotemem.decide.policy import enough
from quotemem.decide.transport import provider_sender
from quotemem.forget.account import Account
from quotemem.forget.effect import Effect
from quotemem.forget.effect import judge as judge_effects
from quotemem.forget.effect_target import select_effect_target
from quotemem.forget.grounded_alias import PlaceAliasProposal, project_place_alias
from quotemem.forget.guard import same_statement
from quotemem.forget.parse_reply import VALUE
from quotemem.forget.past import (
    PastSupport,
    PastValue,
    clock_values,
    project_clock_successor,
    project_past_support,
)
from quotemem.forget.request_record import ForgetRequestV1, LeftV1, Stop, TopicProgressV1
from quotemem.forget.rules import Stored
from quotemem.forget.seams import Classification, Outcome, Proposal
from quotemem.forget.substitute import deletion
from quotemem.forget.targets import short_value_spans
from quotemem.forget.units import CandidateRow
from quotemem.forget_kernel.matcher import MIN_DIGITS
from quotemem.forget_kernel.needles import copied_identifiers, identifier_spans
from quotemem.forget_kernel.views import SEPARATOR, digits_text
from quotemem.identity.index import confirmed_name_occurrences
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.extraction_admission import is_question
from quotemem.ingestion.forget_requests import (
    CONVERSING,
    asked_part,
    asks_all_of,
    asks_email,
    bears_title,
    direct_object,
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
from quotemem.ingestion.late_message import withheld_words
from quotemem.ingestion.relearn import asserts, only_names
from quotemem.providers.auth import PrincipalGrant
from quotemem.providers.bindings import inference_binding_for_policy, memory_judge_binding
from quotemem.providers.contracts import (
    EmbeddingProvider,
    InferenceRequest,
    Message,
    StructuredInferenceProvider,
)
from quotemem.service.forget_complete import MOST_READ, MOST_TAKEN, reading_ends
from quotemem.service.forget_core import At, ForgetCore, asked_words, store_core
from quotemem.service.forget_evidence import (
    embedded_original,
    grouped_quotes,
    original_evidence,
    quote_before,
    quote_pieces,
    quote_texts,
    requests_only,
    scope_parts,
    scoped_quote_texts,
    unheld_pieces,
    withheld_texts,
)
from quotemem.service.forget_forms import translated_forms
from quotemem.service.forget_hooks import AskedWords, ReadRequest, RemainRef, Veto
from quotemem.service.forget_parts import BoundWish, by_message_part, cut_offers, selected
from quotemem.service.forget_reach import shadow_candidates
from quotemem.service.forget_replacement import replacement_quotes
from quotemem.service.forget_resume import restore_statement_resume
from quotemem.service.forget_rows import ReachedRows, StoreRows
from quotemem.service.forget_sentences import PickedSentences
from quotemem.service.forget_sequence import WriterStore, scope_seq
from quotemem.service.forget_told import Reach, Spot
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.forget_admission import (
    CLAUSE_COSINE,
    DENSE_FLOOR,
    asks_colour,
    asks_modifier,
    cites_value,
    echoes,
    names_another,
    names_apart,
    names_replaced,
    names_value,
    naming_parts,
    predicate_words,
    value_near,
)
from quotemem.store.forget_ledger import (
    ForgetPlanV2,
    ForgetTurnCoordinate,
    ForgetTurnRequestsV1,
    ledger_of,
)
from quotemem.store.forget_request import ForgetRequests, load, requests_of
from quotemem.store.forget_run import (
    ForgetOutcome,
    ForgetOwner,
    ForgottenFact,
    asks_everything,
    bare_name_stays,
    names_tied,
    naming_only,
    own_name_terms,
    workspace_embedding,
)
from quotemem.store.forget_values import stored_values
from quotemem.store.forget_wording import add_report_digest, update_targets
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    EvidenceRows,
    ForgetTombstoneRows,
    MemoryTableRows,
    RevisionRows,
    SupersedingRows,
    TombstoneRows,
)
from quotemem.store.memory_commit import readability
from quotemem.store.occurrences import SentenceReader
from quotemem.store.row_cache import MEMBERSHIP_ANY, MISSING
from quotemem.store.scope_reading import ScopeReading
from quotemem.store.withheld_bytes import opened_tombstones, original_rows
from quotemem.store.writer import RowWrite, Writer
from quotemem.structure.records import ValueKind

type TargetState = Literal["pending", "gone", "changed"]

SEARCH_SECONDS = 120.0
"""The statement's own Search budget, queue time included."""
CHAT_SEARCH_TOP_K = 30
"""An in-chat request's Search depth: its memory and sentence candidates both come from it."""
TOPIC_MEMORIES: Final = 60
"""The memories the readers always see of a request that may be about many
(``rules.asks_topic``): what its Search found, then the nearest of the rest."""
TOPIC_WORD_ROWS: Final = 3
"""How many memories may use a word that still ties one of them to what a reader named
(`_told_with`): more of them, and the word names no one thing."""
_PARTS: frozenset[Role] = frozenset({"same_fact", PART})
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
vote's reasoning longer."""
CHAT_SCAN_CHUNKS = 4
"""A complete in-chat forget's sentence picks per request: each judges up
to ``MAX_FORGET_CANDIDATES`` sentences of the user's Evidence, those sharing the largest share
of a probe's terms first."""
SCAN_AFTER: Final = 2 * MAX_FORGET_CANDIDATES
"""The sentences in a row that none of its readers named before a request reads no more."""
CHAT_SCAN_SHARED = 2
"""The terms (`content_terms`) a sentence or memory shares with a probe to be judged, or all
of a probe's terms when it has fewer."""
CASCADE_ROUNDS = 3
"""Passes that forget the memories a forget left without readable support
(`StatementForget._cascade`); one usually leaves none."""
_FORGET_REASONS = frozenset({"forgotten", "restated_forgotten", "forgotten_value"})
"""Withheld-span reasons a forget writes: a forget's own spans and a denied restatement's."""
_VOTE_ERRORS = frozenset({"provider_unavailable", "schema_invalid"})
"""Call failures that leave one vote unanswered; any other error propagates."""
_SEED_FALLBACK = frozenset({"provider_unavailable", "schema_invalid", "embedding_space_mismatch"})
"""Embedding failures after which a confirmed plan's bundled targets are tombstoned by their
own statements instead of the user's words (``confirm``)."""
DENSE_MEMORIES = 4
"""Candidate places a complete prepare keeps for the memories nearest the statement's vector
that Search did not return."""
CUT_MEMORIES = 4
"""Candidate places a complete forget keeps for what its Search returned past the last place:
Search gives the newest of many memories of one kind first, so the one a request names may
stand behind ten others ("my bike model is ..." of a person who told of a dozen)."""
CANDIDATE_FLOOR = 0.5
"""The cosine to a request's vector from which a current memory is a complete forget's
candidate (`StatementForget._matched`): lower than ``DENSE_FLOOR``, which bounds the
sentences, as only ``DENSE_MEMORIES`` memories are taken this way."""
AGENT_PICK_TIMEOUT_MS = 20_000
"""A complete forget's vote timeout: a vote is a short classification."""
AGENT_PICK_HEDGE_SECONDS = 4.0
WHOLE_PICK_TIMEOUT_MS: Final = 60_000
"""A whole referent's vote timeout: the vote reasons first."""
WHOLE_PICK_HEDGE_SECONDS: Final = 20.0
"""When a whole referent's still unanswered vote is sent again."""
"""When a complete forget sends a still unanswered vote again."""
PREPARE_ATTEMPTS: Final = 3
"""How often a prepare builds its plan again because a forget of its scope was accepted or
finished while it was built."""
PHRASE_CACHE = 64
"""Prepared plans whose rewordings' vectors a complete prepare keeps for the confirmation, in
this process only."""

def _active_evidence(part: Mapping[str, object]) -> bool:
    """Only active evidence may supply clauses for a plan or a relearn check."""
    return part["state"] == "active"


def _reply_evidence(part: Mapping[str, object]) -> bool:
    """Assistant and tool evidence may repeat a fact but cannot teach it again."""
    return part["role"] in (MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL)


def _user_evidence(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """Return only the original user part of a quoted correction."""
    part = original_evidence(writer, evidence_id)
    return part if part is not None and part["role"] == "user" else None


def _read_user_quote(writer: Writer, read: Readability, span: QuoteSpanV1) -> str | None:
    """The exact bytes of a currently readable user quote in this scope."""
    part = _user_evidence(writer, span.evidence_id)
    if part is None or not read.p_span(span):
        return None
    start = span.byte_start - part["byte_start"]
    end = span.byte_end - part["byte_start"]
    encoded = part["text"].encode("utf-8")
    if 0 <= start < end <= len(encoded):
        return encoded[start:end].decode("utf-8")
    return None


def _evidence_pages(txn: TxnRows, query: EvidenceRows) -> Iterator[dict[str, Any]]:
    """The Evidence parts of ``query`` as a forget reads them (`original_evidence`); those of a
    whole scope come without their vectors."""
    if query.session_id is not None or query.request_id is not None or (
            query.high_watermark is not None or query.after_ingested_commit_seq is not None):
        return original_rows(txn.writer, txn.pages(query))
    return scope_parts(txn.writer, query.scope_kind, query.scope_id)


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
"""The forget requests whose forgets run in this context (`requesting`)."""


@contextmanager
def requesting(requests: Iterable[ContentBindingDigest]) -> Iterator[None]:
    """Prepare every forget run in this context for ``requests``
    (``ForgetIntentV1.requests``, at most ``MAX_INTENT_REQUESTS``): its targets', its
    sentences' and its cascade's."""
    token = _REQUESTS.set(tuple(dict.fromkeys(requests))[:MAX_INTENT_REQUESTS])
    try:
        yield
    finally:
        _REQUESTS.reset(token)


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
    other_only: bool = field(default=False, kw_only=True, compare=False)
    told_again: frozenset[str] = frozenset()
    """The tombstones the Add judge found the user told again after their forget
    (``MemorySnapshotV2.told_again``): a relearn check never takes the memory for them."""

    head: MemorySnapshotV2 | None = field(default=None, kw_only=True, compare=False, repr=False)
    """The snapshot it was read from, whose unit vector every reader shares."""

    @functools.cached_property
    def unit(self) -> UnitVector:
        """Normalize this immutable candidate only when a dense comparison needs it."""
        return unit_vector(self.vector) if self.head is None else snapshot_unit(self.head)


def _candidate(head: Mapping[str, Any], snapshot: MemorySnapshotV2) -> _Candidate:
    return _Candidate(head["memory_id"], head["object_id"], head["content_hash"],
                      snapshot.statement, tuple(snapshot.quote_spans),
                      tuple(snapshot.embedding), snapshot.embedding_space,
                      tuple(snapshot.keywords), tuple(map(tuple, snapshot.support_groups)),
                      frozenset(snapshot.told_again), other_only=USER not in snapshot.anchors,
                      head=snapshot)


def _nearness(phrase: _Phrase | None, rows: Iterable[_Candidate]) -> dict[str, float]:
    """How near the memories with a vector of the phrase's space are to it, by memory id."""
    near: dict[str, float] = {}
    if phrase is not None:
        for batch in batched((row for row in rows if row.vector and row.space == phrase.space),
                             SCORED_TOGETHER):
            near.update(zip((row.memory_id for row in batch), UnitRows(
                [row.unit for row in batch]).cosines(phrase.vector), strict=True))
    return near


# What a forget reads of its user's memories (`ScopeReading`), by the function that derives it.
def _row(reading: ScopeReading, place: int) -> _Candidate:
    head = reading.heads[place]
    assert head is not None
    return _candidate(head, reading.snapshot(place))


def _places(reading: ScopeReading, past: bool = False) -> Iterator[int]:
    """The places of the current (``p_mem``) memories; the readable past ones too."""
    return (place for place in reading.readable_places() if reading.items[place][
        "lifecycle_state"] == "active" or past and reading.items[place][
        "lifecycle_state"] != "erased")


def _live(reading: ScopeReading) -> tuple[_Candidate, ...]:
    return tuple(reading.fact(place, _row) for place in _places(reading))


def _listed(reading: ScopeReading) -> tuple[_Candidate, ...]:
    return tuple(reading.fact(place, _row) for place in _places(reading, past=True))


def _current(reading: ScopeReading) -> dict[str, MemorySnapshotV2]:
    return {reading.items[place]["object_id"]: reading.told(place) for place in _places(reading)}


def _summing(reading: ScopeReading) -> tuple[_Candidate, ...]:
    return tuple(reading.fact(place, _row) for place in _places(reading)
                 if reading.snapshot(place).origin in SUMMARY_ONLY_ORIGINS)


def _requests(reading: ScopeReading, places: Sequence[int]) -> Iterator[bool]:
    return requests_only(reading.writer, (reading.snapshot(place).quote_spans
                                          for place in places), reading.scope)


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
    clock_ahead_ms: int = 0
    request_id: str = ""

    @classmethod
    def of(cls, row: Mapping[str, object], *, arrived: bool = False) -> _Part:
        """``arrived``: a message without a date was said when it was received."""
        descriptor = cast(Mapping[str, int | None], row.get("source_descriptor") or {})
        observed = cast(int | None, row["source_observed_at"])
        received = cast(int, row["ingested_at"])
        ahead = descriptor.get("clock_ahead_ms") or 0
        if observed is None and arrived:
            observed, ahead = received, 0
        return cls(cast(str | None, row["role"]), observed, received,
                   cast(int, row["byte_start"]), cast(str, row["text"]),
                   tuple(cast(Sequence[float], row["embedding"])),
                   cast(str, row["embedding_space"]), ahead, cast(str, row["request_id"]))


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
    unnamed: frozenset[str] = frozenset()
    """The requests that it was read for and that no vote named it for."""
    nomination: int | None = None
    """The request that nominated this sentence, even if the pick did not settle it."""
    named: bool = False
    """One vote at least called it the asked fact or a part of it, whatever was decided."""
    voted: bool = False
    """The pick established this sentence as a restatement of the selected fact."""
    primary: tuple[tuple[str, int], ...] = ()
    calls: int = 0
    voteless: bool = False
    """Only a further pick of a request about many memories read it: the votes may do too."""


def places_checked(settled: Sequence[QuoteSpanV1], judged: Sequence[_Judged],
                   ) -> tuple[QuoteSpanV1, ...]:
    """Where the readers of a request looked, those of earlier requests in the same words
    (``settled``) included. A forget request that is taken without a vote is no such place."""
    asking = {_key(entry.span) for entry in judged if entry.role is None}
    return tuple(dict.fromkeys(span for span in (*settled, *(entry.span for entry in judged))
                               if _key(span) not in asking))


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
    scope_id: str = ""
    object_id: str = ""
    """The tombstone row, whose value vectors a relearn check reads (``store.forget_values``);
    empty for the user's words of several facts, which keep none."""

    tombstone_seq: int = 0
    echoes: tuple[ReplyEchoV1, ...] = ()
    ran: int | None = None
    """When its forget ran, for a statement of the date ``created_at`` (`Forgotten.ran`)."""
    topic: bool = False
    """Whether its statement only names what to forget (`only_names`), so that nothing denies
    it: "I never told her about the abortion" tells of "the abortion" too."""
    told: tuple[str, ...] = ()
    """What the forget took from the person's messages that its statement does not say in these
    words (`withheld_words`): a relearn check compares them beside it."""

    @property
    def unit(self) -> UnitVector | None:
        return unit_vector(self.raw) if any(self.raw) else None

    @property
    def when(self) -> tuple[int, int]:
        """The order of the forgets of one statement: only what came after the last counts."""
        return self.created_at, self.ran or 0

    def forgotten(self) -> Forgotten:
        """This tombstone as a later statement is compared with it."""
        return Forgotten(self.statement, self.created_at, self.raw, self.space, self.ran)

    def seed(self) -> ForgetSeedV1:
        """This tombstone as the seed of a forget of sentences restating it: the same
        tombstone (``ForgetOwner._seed_tombstone`` finds it by its entity and statement), so
        enforcing it writes no new one."""
        return ForgetSeedV1(statement=canonical_statement(self.statement),
                            embedding=list(self.raw), embedding_space=self.space,
                            entity_id=self.entity_id, echoes=self.echoes)


type _Entry = tuple[_Candidate | tuple[QuoteSpanV1, str], str, UnitVector | None, str,
                    list[Told | None]]
"""What a relearn check judges (`StatementForget._entries`): a memory or a sentence (its span
and what a judge reads of it), its text, unit vector and space, and what it says as the user's
own statement. The text of a sentence keeps blanks where words of it are hidden, so that its
places are those of the message; a judge reads the rest without them."""


@dataclass(frozen=True)
class _Since:
    """When a forget read the scope: the commit it read (``seq``), or, without one, its
    clock (``at``) and ``erase_epoch``: the read point the fence's
    ``forget_kernel.fence.unchanged_since`` checks a plan against."""

    seq: int | None
    at: int = 0
    epoch: int = 0


@dataclass(frozen=True)
class StatementConfirmed:
    """What one confirmation of a forget by statement did (`StatementForget.confirm_report`).

    Attributes:
        outcomes: Each target's outcome, then the plan's sentences' when no memory forget
            withheld them.
        forgotten: The memories it removed (``agent`` mode; None otherwise): every memory
            readable before it and not after it that the plan did not keep.
        withheld: The sentences it withheld (``agent`` mode; the answer's ``withheld_spans``),
            each once: the targets' quotes and the plan's sentences no forget had withheld
            before it, and the sentences saved after the prepare, that it withheld; spans of one
            message that overlap are one sentence. The outcomes count per target, so two
            targets quoting one sentence both count it; this does not.
        restated: The plan's sentences restating the fact among them, never the targets' own
            quotes (``agent`` mode): what the request's handled record keeps, which an in-chat
            forget of the same request counts the same way.
        affected: The memories the plan kept that it changed all the same.
        remains: What a verdict hook that stopped the confirmation said remains (with what
            its apply transactions returned, `forget_hooks.verdict`).
        lost: Other facts the confirmation removed or hid.
    """

    outcomes: tuple[ForgetStatementOutcomeV1, ...]
    forgotten: int | None = None
    withheld: int | None = None
    affected: tuple[ForgetStatementAffectedV1, ...] = ()
    remains: tuple[RemainRef, ...] = ()
    restated: int | None = None
    lost: frozenset[str] = frozenset()
    status: Status = INCOMPLETE
    save_replacement: bool = False  # Never set by receipt replay.
    record: str = ""
    """The record of the confirmed list, which holds its account."""
    leads: tuple[LeftV1, ...] = ()
    """Where the confirmation's checks found that something may still be told."""
    given: tuple[LeftV1, ...] = ()
    ruled_out: tuple[LeftV1, ...] = ()
    """How far a refusal reaches in ``leads`` (`LeftOpen`)."""
    stop: Stop | None = None
    account: Account | None = None
    told: ForgetAccountV1 | None = None
    """The account a stored receipt gives again."""


def _only_identifies(statement: str | None, claim: str) -> bool:
    """A separate naming head may disappear with the exact name it records."""
    if not statement:
        return False
    tie = tie_of(statement)
    return tie is not None and tie[0] == claim.partition(" — ")[2]


def _unavailable(affected: Sequence[ForgetStatementAffectedV1]) -> set[str]:
    """Affected memories that did not survive under a new wording."""
    return {row.memory_id for row in affected if row.effect in ("unreadable", "forgotten")}


def _other_losses(
    before: Sequence[_Candidate], affected: Sequence[ForgetStatementAffectedV1],
    taken: Set[str], *, whole: bool,
) -> frozenset[str]:
    """Lost neighbours, excluding another statement of the requested fact.

    A second memory can say just what the target says ("the cat is called Bob"
    beside "the cat is named Bob"). A kept copy of a name alone can also go
    when a longer statement is reworded. Compare each with one fact at a time.
    """
    changed = _unavailable(affected)
    if not changed:
        return frozenset()
    sources = taken | ({row.memory_id for row in affected} - changed)
    asked = [support_words(row.statement) for row in before if row.memory_id in sources]
    lost: set[str] = set()
    for row in before:
        if row.memory_id not in changed:
            continue
        words = support_words(row.statement)
        if any(words <= fact for fact in asked):
            continue
        if whole and any(words & fact for fact in asked):
            continue
        lost.add(row.memory_id)
    return frozenset(lost)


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
    veto: Veto | None = None
    """A verdict hook's veto of what the forget did (``in_chat``): the forget is not complete."""


type ChatForgetStatus = ChatStatus


@dataclass(frozen=True)
class ChatForgetRequest:
    """What one in-chat forget request of an Add came to (``agent`` mode).

    Attributes:
        statement: The request's words as extracted (``forget_requests``); held in memory
            only, never stored.
        status: ``forgotten`` when either path forgot something for it, ``pending`` while
            the plugin's forget by statement has a plan not yet confirmed,
            ``which_one`` for multiple possible targets, else ``nothing_matched``.
        forgotten: The memories removed for it (both paths' when ``earlier``).
        withheld: The sentences restating the fact withheld for it besides its forgotten
            memories' own quotes (both paths' when ``earlier``).
        bundled: Its forgotten memories that bundled an unrelated fact.
        earlier: Whether the plugin's prepare and confirmation of the same request had
            forgotten it before this Add's in-chat forget read it.
        lost: The other memories this request removed or hid, by id.
        withheld_spans: Public count including the memories' own source ranges, if different.
        account: What it changed and what can still be read; None for a request no record
            answers for.
    """

    statement: str
    status: ChatForgetStatus
    forgotten: int
    withheld: int
    bundled: int
    earlier: bool
    unchecked_evidence: int = 0
    lost: tuple[str, ...] = ()
    remains: tuple[ForgetRemainV1, ...] = ()
    possible_matches: tuple[str, ...] = ()
    detail: ContentBindingDigest | None = None
    withheld_spans: int | None = None
    account: ForgetAccountV1 | None = None


def _joint_pair(statement: str) -> tuple[str, str] | None:
    """The two bare names that share the statement's opening predicate."""
    lists = listed_names(statement)
    if len(lists) != 1 or len(lists[0]) != 2:
        return None
    first, second = lists[0]
    return (first, second) if statement.startswith(f"{first} and {second} ") else None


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


def _close(stone: _Stone, unit: UnitVector | None, space: str) -> bool:
    """Whether a text's vector is within the relearn floor (``DENSE_FLOOR``) of a tombstone's
    stored one: how a restatement in another script than the tombstone's carries its value."""
    vector = stone.unit
    return (vector is not None and unit is not None and space == stone.space
            and cosine(vector, unit) >= calibration(space).cross(DENSE_FLOOR))


def _value_test(words: Sequence[str]) -> Callable[[str], bool]:
    """Match a bare value or a whole digit run in any script the kernel reads."""
    codes = {run for word in words for run in digits_text(word).split(SEPARATOR)
             if len(run) >= MIN_DIGITS}

    def mentions(text: str) -> bool:
        return names_value(text, words) or bool(
            codes and not codes.isdisjoint(digits_text(text).split(SEPARATOR)))

    return mentions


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
    unrelated = [span for row, role in zip(rows, roles, strict=True) if role == UNRELATED
                 for span in row.quotes]
    return {index for index, (row, role) in enumerate(zip(rows, roles, strict=True))
            if role == PART and any(
                span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
                and span.byte_end <= other.byte_end
                and (span.byte_start, span.byte_end) != (other.byte_start, other.byte_end)
                for span in row.quotes for other in unrelated)}


def _words(statement: str) -> str:
    """A statement's tokens (`token_seq`), joined: its wording without case or punctuation."""
    return " ".join(token_seq(statement))


def _about(snapshot: MemorySnapshotV2) -> set[str]:
    """The non-user entities a naming tie of ``snapshot`` may name: its primary entity, else
    the entities its naming annotations name."""
    if snapshot.entity_id != USER:
        return {snapshot.entity_id}
    return {entry.entity_id for entry in given_naming(snapshot.naming) if entry.entity_id != USER}


_EX_TIE = r"ex(?:-?(?:boyfriend|girlfriend|husband|wife|partner|fianc[eé]e?))?"
_EX = re.compile(
    rf"\b(?:(?P<name>[A-Z][a-z]+) is the user's {_EX_TIE}\b|[Tt]he user's {_EX_TIE},? "
    rf"(?:is named |is called )?(?P<after>[A-Z][a-z]+))")
_OLD_KINDS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType({
    "car": ("car", "车"), "cars": ("car",), "bike": ("bike", "bicycle"),
    "自行车": ("bike", "bicycle"), "电脑": ("computer", "laptop"), "笔记本": ("laptop",),
    "房子": ("house", "home", "apartment"), "house": ("house", "home"), "宠物": ("pet",),
    "address": ("address", "lives at", "lives in", "lived at", "lived in"),
    "旧地址": ("address", "lives at", "lives in"), "company": ("company", "employer"),
    "phone number": ("number",), "email address": ("email",),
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


def _head_bearers(
    heads: Iterable[MemorySnapshotV2], *, include_user: bool = True,
) -> dict[str, set[str]]:
    """Group the given names on the heads by their exact case-folded spelling."""
    bearers: dict[str, set[str]] = {}
    for head in heads:
        for entry in given_naming(head.naming):
            if include_user or entry.entity_id != USER:
                bearers.setdefault(entry.name.casefold(), set()).add(entry.entity_id)
    return bearers


def _readable_names(heads: Mapping[str, MemorySnapshotV2]) -> dict[str, list[str]]:
    """Each entity's readable names (``name`` and ``alias``) as the current memories give
    them, each once, in memory order."""
    found: dict[str, list[str]] = {}
    for snapshot in heads.values():
        for entry in given_naming(snapshot.naming):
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
    if not sources:
        return statement
    parts: list[str] = []
    for other in sorted(sources):
        names = names_of.get(other, ())
        parts += [json.dumps(clip(name, end=64) or "…", ensure_ascii=False)
                  for name in names] if names else [f"the user's {kind(other) or 'entity'}"]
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
               *(entry.entity_id for entry in given_naming(snapshot.naming))}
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


_BEARERS: Final = frozenset({
    "person", "people", "pet", "animal", "man", "woman", "boy", "girl", "child", "baby",
})
"""Entity types whose names the name rules withhold, from their own entity's sentences."""


def _han(name: str) -> bool:
    """Whether a name is written in Han characters alone ("芝麻", "李伟")."""
    return _HAN_RUN.fullmatch(name) is not None


def _bare_bearer(statement: str) -> str | None:
    """Return the name alone, including Han spellings without a known surname."""
    person = person_name_alone(whole_referent(statement))
    if not person and 2 <= len(statement) <= 4 and _han(statement):
        return statement
    return person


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
        low <= start and end <= high
        for word in words if len(word) > len(name) and name in word
        for low, high in written_form(word, text))


def _shows(name: str, text: str, words: Set[str] | None = None) -> bool:
    """Whether ``text`` shows ``name`` as whole tokens: a capitalized Latin name in a Latin
    text as written only ("Pepper", not the "pepper" on eggs), any other in any case
    (`token_contained`). Given ``words`` (`_vocabulary`), a Han name counts only where it is
    no piece of a longer Han word (`_whole`): the 芝麻 of "芝麻汤圆" is no cat called 芝麻."""
    if not token_contained(name, text):
        return False
    if _han(name):
        return words is None or any(_whole(name, text, low, high, words)
                                    for low, high in written_form(name, text))
    if name == name.casefold() or _mostly_own(text) or any(own_token(token)
                                                           for token in token_seq(name)):
        return True
    return bool(written_form(name, text, folded=False))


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
    found = {(entry.entity_id, entry.name) for entry in given_naming(snapshot.naming)
             if entry.entity_id != USER and entry.name_kind == "alias"}
    alias = naming_value(snapshot.statement) if _ALIAS_FORM.search(snapshot.statement) else None
    if alias is not None:
        found |= {(entity, alias) for entity in {
            snapshot.entity_id, *snapshot.about_entity_ids, *_about(snapshot)} - {USER, ""}}
    return found


def _head_tie(snapshot: MemorySnapshotV2, *, any_tie: bool = False,
              ) -> tuple[str, str] | None:
    """The description and the name a head ties to someone or something of the user's
    (`tied_name`), or that it tells after "is" alone ("The user's wife is Sofia.",
    `told_tie`, by any description with ``any_tie``) when its own naming annotation gives
    that name: a word told after "is" may be no name ("The user's dog is Labrador.")."""
    tie = tied_name(snapshot.statement)
    if tie is not None:
        return tie
    told = told_tie(snapshot.statement, any_tie=any_tie)
    return told if told is not None and any(
        name_norm(entry.name) == name_norm(told[1])
        for entry in given_naming(snapshot.naming)) else None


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
    return _refers(words, [statement])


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


def _refers(words: Set[str], texts: Sequence[str], name: str | None = None) -> bool:
    """Whether one of ``texts`` names the user's own tie of ``words`` (an entity's tie words,
    `StatementForget._tie_words`): a Latin word after the user's possessive with at most two
    words between ("the user's cat", "their old cat") or right before the name ("cat Bob"), a
    Han word after 我, 我的, 我家的 or 用户的 or right before or after the name ("我的猫", "猫芝
    麻"). "The user's coworker Max has a cat." names no cat of the user's: its "cat" is the
    coworker's."""
    form = re.escape(name or "")
    for word in words:
        body = re.escape(word)
        if word.isascii():
            owned = rf"{_OWNERS_EN}\s+(?:[A-Za-z-]+\s+){{0,2}}?{body}(?![A-Za-z])"
            named = rf"(?<![A-Za-z]){body}\s+{form}(?![0-9A-Za-z])"
        else:
            owned = rf"{_OWNERS_ZH}{body}|{_OWNERS_EN}\s+{body}"
            named = rf"{body}\s?{form}|{form}{body}"
        pattern = re.compile(owned if name is None else f"{owned}|{named}",
                             re.IGNORECASE if word.isascii() else 0)
        if any(pattern.search(text) for text in texts):
            return True
    return False


def _names_bearer(text: str, name: str, words: Set[str]) -> bool:
    """An adjacent role and name still identify the bearer, even in a denial.

    Check the words immediately before each occurrence. A separate reference to
    the cat in "Max is my colleague, not my cat" does not give the cat's name.
    """
    roles = [token_seq(word) for word in words if word]
    for low, _ in written_form(name, text):
        prefix = text[:low].rstrip()
        if not prefix or not token_seq(prefix[-1]):
            continue
        tokens = token_seq(prefix)
        if any(role and tokens[-len(role):] == role for role in roles):
            return True
    return False


def _name_aside(text: str, name: str, words: Collection[str]) -> tuple[int, int] | None:
    """The exact final aside after a namesake, up to the closing punctuation.

    Leave any extra argument or clause to the read-back. The first name must itself
    finish the retained clause and the second must directly follow the asked tie.
    """
    matches = written_form(name, text)
    if len(matches) != 2:
        return None
    (_, first), (second, end) = matches
    if text[end:].strip(".。!?！？"):
        return None
    between = text[first:second].strip()
    clause = between.lstrip(",，").lstrip().removeprefix("who is ")
    if clause == between:
        return None
    role = clause.removeprefix("not ").removeprefix("不是")
    if role == clause:
        return None
    for word in words:
        if role.endswith(word):
            owner = role.removesuffix(word).strip()
            if not owner or owner == "the" or re.fullmatch(
                    _OWNERS_EN if owner.isascii() else _OWNERS_ZH, owner):
                return first, end
    return None


def _privacy_requote(head: Mapping[str, object]) -> bool:
    """Whether compensation changed the support of this revision."""
    return (head["op"], head["reason_code"]) == ("requote", "privacy_requote")


def _independent_name(
    writer: Writer, head: MemorySnapshotV2, names: Set[tuple[str, str]],
    ties: Mapping[str, frozenset[str]],
) -> str | None:
    """A single other bearer with its own confirmed occurrence and no requested tie."""
    if len(names) != 1 or head.sensitivity_classes or head.structure is None:
        return None
    (entity, name), = names
    words = ties.get(entity)
    others = set(head.anchors) - {USER}
    if not words or entity in others or len(others) != 1:
        return None
    (other,) = others
    if not any(entry.entity_id == other and name_norm(entry.name) == name_norm(name)
               for entry in given_naming(head.naming)):
        return None
    texts = quote_texts(writer, head.quote_spans)
    if (not all(texts) or _refers(words, [head.statement, *texts], name)
            or len(written_form(name, head.statement)) != 1
            or sum(len(written_form(name, text)) for text in texts) != 1):
        return None
    hits = confirmed_name_occurrences(head, quote=lambda span: quote_texts(writer, [span])[0])
    return name if any(owner == other and name_norm(text) == name_norm(name)
                       for owner, text, _ in hits) else None


def _kept_namesake(writer: Writer, revision: str, names: Set[tuple[str, str]],
                   ties: Mapping[str, frozenset[str]]) -> bool:
    """Only the comparison was cut from the quote supporting a different bearer.

    A predicted loss can instead be a successful requote. Both the cleanup and
    the final read-back must recognize that same retained prefix.
    """
    with writer.write_scope():
        head = writer.get_row("revision", revision)
        if (head is None or not _privacy_requote(head)
                or not (previous := head["previous_revision_id"])):
            return False
        before = writer.get_row("revision", previous)
        if before is None:
            return False
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        old = MemorySnapshotV2.model_validate(before["snapshot"])
        # Removing a keyword can requote a memory without moving its support.
        if (snapshot.statement == old.statement and snapshot.anchors == old.anchors
                and snapshot.quote_spans == old.quote_spans
                and _independent_name(writer, old, names, ties)):
            return True
        tie = _head_tie(snapshot)
        if not tie or not _about(snapshot) or snapshot.statement != old.statement:
            return False
        for entity, name in names:
            words = ties.get(entity, frozenset())
            if (entity in snapshot.anchors or name_norm(name) != name_norm(tie[1])
                    or not words or _refers(words, [snapshot.statement], name)):
                continue
            for quote, text in zip(old.quote_spans, quote_texts(writer, old.quote_spans),
                                   strict=True):
                if text and (cut := _name_aside(text, name, words)):
                    end = quote.byte_start + len(text[:cut[0]].encode())
                    if any(span.evidence_id == quote.evidence_id
                           and span.byte_start == quote.byte_start and span.byte_end == end
                           for span in snapshot.quote_spans):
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


PICKS_AT_ONCE: Final = 128
"""How many picks of one round run at the same time. A request for hundreds of memories has
thousands, and each is a thread that opens more for its votes."""


def _rounds[T](calls: Sequence[Callable[[], T]]) -> list[T]:
    """Run one round's votes concurrently, each in a copy of the caller's context."""
    with ThreadPoolExecutor(max_workers=min(len(calls), PICKS_AT_ONCE),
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


type Reading = Literal["start", "once", "on"]
"""How far the picks of a request's sentences go past the ones nearest to it. "on": to all that
may restate the fact and that no memory quotes (`_quoted_apart`), and then while they name some.
"once": no further than the first of these, for a request about many memories: each has its own
ballot, and `complete` has the votes on the rest.
"start": no further yet, the same request's next picks begin where these end."""
type _Picked = tuple[
    list[_Candidate], list[QuoteSpanV1], int, list[_Judged], set[str], list[QuoteSpanV1],
    list[QuoteSpanV1]]


_CLAUSE_MARKS: Final = re.compile(r"[,;，；、。！？!?\n]|\.(?=\s|$)")
_CONJUNCTS: Final = re.compile(r"\s+(?:and|but|while|whereas)\s+|[和并而且但]", re.IGNORECASE)
"""What joins two conjuncts of one clause, each read on its own as an echo (``_echoes``)."""


def one_clause(text: str) -> bool:
    """Whether no mark or conjunct cuts a text into clauses."""
    return _CLAUSE_MARKS.search(text) is None and _CONJUNCTS.search(text) is None


def _key(span: QuoteSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


def _within(span: QuoteSpanV1, cover: Sequence[QuoteSpanV1]) -> bool:
    return any(span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
               and span.byte_end <= other.byte_end for other in cover)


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


def _current_values(row: _Candidate) -> set[str]:
    """The values still asserted, apart from any value explicitly replaced."""
    split = replaced_part(row.statement)
    return _value_words(split[0] if split else row.statement)


def _tells_both(gone: Set[str], followed: Set[str], rows: Iterable[_Candidate]) -> bool:
    """Whether one memory tells the value words ``gone`` and those of a memory of ``followed``
    ("The user sold the user's Civic and replaced it with a blue Corolla."). Forgotten for the
    old car it takes the new one with it, so nothing tells which of its words may go."""
    said = [(row.memory_id, _current_values(row)) for row in rows]
    kept = frozenset[str]().union(*(words for memory_id, words in said if memory_id in followed))
    return any(gone & words and kept & words for _, words in said)


def _old_car(statement: str, sentence: str) -> bool:
    """Whether ``statement`` asks plainly for an old car of the user's ("我以前那辆车", "my old
    car"), with no new one told in the words it was said in (``sentence``): a request the
    prepare and the in-chat forget require an independent successor for."""
    plain = old_value(statement)
    return plain is not None and not _told_next(sentence) and _states_car(_old_kind(plain)[0])


def _people_asked(requests: Iterable[str]) -> frozenset[str]:
    """The ``name_norm`` of each person ``requests`` ask for by name alone ("小王", "Xiao Wang's
    name"). A request for more ("my trip with Xiao Wang") asks a fact, and gives none."""
    found: set[str] = set()
    for request in requests:
        whole, given = whole_referent(request), given_request(request)
        if given is not None and given.given:
            found.add(name_norm(given.given))
        elif name := person_name_alone(whole):
            found.add(name_norm(name))
    return frozenset(found)


def _ties_alone(statement: str, name: str) -> bool:
    """Whether ``statement`` only ties ``name`` to someone of the user's ("小王 is the user's
    colleague.", `naming_tie`)."""
    tie = naming_tie(statement)
    return tie is not None and name_norm(tie[1]) == name_norm(name)


def _states_car(statement: str) -> bool:
    """Use the registered car reading for a stored statement or known property."""
    return _OLD_KIND_WORDS["car"].search(statement) is not None


def _old_label(plain: str) -> str:
    """The kind as written in the request reader's old-value phrase."""
    return plain.split("的", 1)[-1] if not plain.isascii() else plain.split(maxsplit=1)[-1]


def _old_labels(plain: str) -> tuple[str, ...]:
    """The names of a property in extracted statements and in its source language."""
    label = _old_label(plain)
    kind, _ = _old_kind(plain)
    return _OLD_KINDS.get(label, _OLD_KINDS.get(kind, (kind,)))


def _old_kind(plain: str) -> tuple[str, re.Pattern[str] | None]:
    """The registered English kind for the request reader's old-value phrase, and the reading
    of the stored statements of that kind when one is registered."""
    label = _old_label(plain)
    kind = _OLD_JUDGED.get(label, label)
    return kind, _OLD_KIND_WORDS.get(kind)


def _part_context(original: str, scoped: bool) -> str | None:
    """Discovery text for a part lacking an independently quoted clause."""
    return original if not scoped and len(clause_pieces(original)) > 1 else None


def _grounded_part_edit(
    bound: BoundWish | None, asked: str, removed: Set[str], wordings: Sequence[ForgetRewordV1],
    original: str | None = None,
) -> bool:
    """A part-only request admits one grounded edit and no whole removal."""
    if bound is None or removed or len(wordings) != 1:
        return False
    wish, rows = bound
    if len(rows) != 1 or len(wish.targets) != 1 or wish.targets[0].whole:
        return False
    row, = rows
    edit, = wordings
    selected = set(wish.targets[0].part_ids)
    exact = [p for p in row.parts if p.id in selected and p.quote is not None
             and p.kind not in (BEARER, RELATION, WHOLE) and token_contained(p.quoted_value, asked)]
    if original is not None:
        # These proposals are about the user. Matching the same words
        # in another bearer's account cannot resolve that identity.
        if row.bearer != USER or wish.targets[0].bearer != row.bearer:
            return False
        raw = original.encode("utf-8")
        clauses = [raw[a:b].decode() for a, b in clause_pieces(original)]
        others = [text for text in clauses if asked not in text]
        terms = content_terms(" ".join(others)) - content_terms(asked)
        if (original.count(asked) != 1 or len(others) != len(clauses) - 1
                or any(token_contained(p.quoted_value, text) for p in exact for text in others)
                or not any(p.id in wish.keep and p.kind != BEARER and p.quote is not None
                           and terms & content_terms(p.quoted) for p in row.parts)
                or any(p.id not in selected and p.kind not in (BEARER, RELATION)
                       and token_contained(p.quoted_value, asked) for p in row.parts)):
            return False
    complement = {part.id for part in row.parts if part.id not in selected}
    return (edit.memory_id == row.memory_id and bool(edit.support)
            and len(selected) == len(exact) == 1
            and bool(complement) and complement == {ob.part.id for ob in wish.obligations}
            and all(ob.memory_id == row.memory_id and ob.revision_id == row.revision_id
                    for ob in wish.obligations))


def _takes_sentence(
    judged: Sequence[_Judged], withheld: Sequence[QuoteSpanV1], requests: Sequence[QuoteSpanV1],
) -> bool:
    """A selected assertion may exist only in evidence, with no memory head to protect."""
    cover: dict[str, list[tuple[int, int]]] = {}
    for span in withheld:
        cover.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    return any(row.target and row.role is not None and not _within(row.span, requests)
               and _covered(row.span.byte_start, row.span.byte_end,
                            cover.get(row.span.evidence_id, [])) for row in judged)


def _part_scope(
    pick: ForgetPickV1 | None, rows: Sequence[_Candidate],
) -> dict[str, _Candidate]:
    """Together concerns the set, never permission to remove one of its members whole."""
    if pick is None:
        return {}
    return {row.memory_id: row for row, role in zip(rows, pick.roles, strict=True)
            if role == PART}


def _tells_scope(
    pick: ForgetPickV1 | None, rows: Sequence[_Candidate], *, detail: bool,
) -> dict[str, _Candidate]:
    """A presence vote alone can nominate a cut, never authorize a whole removal."""
    if pick is None or (pick.together and not detail):
        return {}
    return {rows[i].memory_id: rows[i] for i in pick.tells_only}


def _unrelated_heads(pick: ForgetPickV1 | None, rows: Sequence[_Candidate]) -> set[str]:
    """Heads denied by the request, even if a later probe finds its value inside them."""
    if pick is None or not pick.stages or not any(
            item.key == "together" and item.decided == "false"
            for item in pick.stages[0].decisions):
        return set()
    # One reading that names a memory brings it to the votes, and nothing here holds it back.
    named = {rows[index].memory_id for index in named_by_one(pick)}
    return {row.memory_id for row, role in zip(rows, pick.roles, strict=True)
            if role == UNRELATED and row.memory_id not in named}


def _independent_scope(
    limited: dict[str, _Candidate], bound: BoundWish | None, asked: str,
    selected: Sequence[_Candidate],
) -> None:
    """Resolve nominations that also have an independent, revision-bound selection."""
    for row in selected:
        if row.memory_id in limited and limited[row.memory_id].revision_id == row.revision_id:
            del limited[row.memory_id]
    if bound is None or bound[0].keep or len(bound[1]) != 1:
        return
    # The whole-ID wish is mechanical. Require the user's words on both
    # tracks of the sole object, with no other content in the source.
    split, = bound[1]
    head = limited.get(split.memory_id)
    if (head is None or head.revision_id != split.revision_id or len(split.sources) != 1
            or split.gate_loose or split.gate_parts
            or [p.kind for p in split.parts] != [BEARER, RELATION, VALUE]
            or any(p.quote is None for p in split.parts)):
        return
    value = split.parts[-1]
    terms = content_terms(asked)
    quoted = " ".join(p.quoted for p in split.parts)
    if (terms and token_seq(split.sources[0][1]) == token_seq(quoted)
            and all(token_contained(asked, text) and content_terms(text) == terms
                    for text in (value.text, value.quoted, value.value, value.quoted_value))):
        del limited[split.memory_id]


def _dependent_identities(
    pick: ForgetPickV1 | None, rows: Sequence[_Candidate],
) -> dict[str, str]:
    """A bare identity can depend on the sole citation of a whole-voted claim.

    The later vote compares that identity to the claim rather than the
    request. It must not nominate another target. Ordinary support checking
    decides whether the identity survives the authorized edit.
    """
    if pick is None:
        return {}
    judged = list(zip(rows, pick.roles, strict=True))
    claims = {_key(row.quotes[0]): row.statement for row, role in judged
              if role == "same_fact" and len(row.quotes) == 1}
    return {row.memory_id: claims[_key(row.quotes[0])] for row, role in judged
            if role == IDENTITY and len(row.quotes) == 1 and _key(row.quotes[0]) in claims}


def _protect_scope(
    bound: BoundWish | None, partial: Mapping[str, _Candidate], authorized: Set[str],
    *, required: Set[str],
) -> BoundWish | None:
    """Seal partial matches independently of split, projection and the final target list."""
    if not partial:
        return bound
    wish, rows = bound if bound is not None else (Wish((), ()), ())
    # A whole wish selected by the readers names the values. The mechanical
    # take_all() used for fingerprinting selected IDs has no such votes.
    whole = {key for target in wish.targets if target.whole and target.values
             for key in target.part_ids}
    voted = {row.memory_id for row in rows if row.parts and all(p.id in whole for p in row.parts)}
    retained = tuple((mid, row.revision_id) for mid, row in partial.items()
                     if mid in required or (mid not in authorized and mid not in voted))
    return (replace(wish, retained=retained), rows) if retained else bound


def _single_code(text: str) -> str | None:
    """A unique occurrence, so mixed support cannot exempt another code."""
    codes = CODE_RUN.findall(text)
    return codes[0] if len(codes) == 1 else None


def _code_located(values: Sequence[str], texts: Sequence[str]) -> list[str]:
    """``values`` with each code no text shows whole given as the codes the texts show of it
    by its core (`code_forms`): "3K728" of "车换了，车牌现在是浙A9M105，不是3K728了。" for
    "浙A3K728". Every other value is kept as it is."""
    found: list[str] = []
    for value in values:
        forms = [] if any(shows(text, value) for text in texts if text) else [
            form for text in texts if text for form in code_forms(value, text)]
        forms.extend(word for word in value.split() if "@" in word and any(
            token_contained(word, text) for text in texts))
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


def _latin_unshown(texts: Sequence[str], values: Sequence[str]) -> bool:
    """Whether no quote text shows the Latin ``values`` in any script (`_unshown`); true when
    there are none."""
    latin = [value for value in values if value.isascii()]
    return not latin or _unshown(texts, latin)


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
    copies: tuple[QuoteSpanV1, ...] = ()
    """Whole identifiers and independently bound codes, at their exact occurrences."""
    open: tuple[QuoteSpanV1, ...] = ()
    """The sentences nothing settled (`_complete_picks`): they stay, and the answer names them."""
    search: TopicSearchV1 | None = None
    """How far its judge read, when not to the last sentence."""


@dataclass(frozen=True)
class _AskedPerson:
    """The people a request asks for by name alone: their names as its words give them
    (``name_norm``), the entities those resolve to, and, for a confirmation, which holds no
    words, the digests of the values they named (`_PlanRecord.named`)."""

    names: frozenset[str] = frozenset()
    bearers: frozenset[str] = frozenset()
    digests: frozenset[ContentBindingDigest] = frozenset()


@dataclass(frozen=True)
class _PlanRecord:
    """What a complete prepare recorded of its plan (``ForgetKeptPlanV1``): whether a record
    is ``held``, the memories it names, the targets it read past, what the judge confirmed
    it takes (``allowed``), whether its request asked a nickname or all of who or what it
    names (``whole``), the memories it rewords
    (``rewordings``), what its request asked (``asked``, ``name_asked``), the digests of
    the values its words name (``named``) and of the names and the verb of the fact they
    state (``told``), the people its prepare resolved (``bound_people``), the entities it takes
    by their held-apart link (``held_due``), the user's sealed words with their vector
    (``words``), whether it reached its bound (``cut``), and the request record whose shown
    preview it is (``request``), the one maker of the list it may take."""

    listed: frozenset[str]
    past: frozenset[str]
    allowed: frozenset[str] = frozenset()
    held: bool = False
    nickname: bool = False
    residue: frozenset[str] = frozenset()
    modifier: bool = False
    name_or_all: bool = False
    whole: bool = False
    rewordings: tuple[ForgetRewordPlanV1, ...] = ()
    asked: frozenset[ContentBindingDigest] = frozenset()
    name_asked: bool = False
    named: frozenset[ContentBindingDigest] = frozenset()
    told: frozenset[ContentBindingDigest] = frozenset()
    read_seq: int | None = None
    stones: frozenset[ContentBindingDigest] = frozenset()
    bound_people: frozenset[str] = frozenset()
    held_due: frozenset[str] = frozenset()
    words: ForgetPlanWordsV1 | None = None
    cut: bool = False
    unchecked_sentences: int = 0
    part_marked: frozenset[str] = frozenset()
    disclosed: frozenset[str] = frozenset()
    request: str | None = None
    standing: frozenset[str] = frozenset()


_ASKED_WORDS: Final = frozenset(content_terms(
    "forget remember old previous former address number name phone email "
    "忘掉 忘记 旧地址 地址 号码 名字 手机号"))
"""Words a request's own part shares with a replacement's statement that name no value."""


def _value_words(text: str) -> set[str]:
    """The value words of a replacement ("I live at 27 Birch Lane now", "我现在住在银杏路6号"): its
    terms that hold a digit, an @ or a capital, and its Han character pairs, less those that
    name no value (现在, 住在, ...)."""
    capitals = {word.lower() for word in re.findall(r"\b[A-Z][a-z]+\b", text, re.ASCII)}
    return {term for term in content_terms(text) - _VALUE_STOP
            if term in capitals or any(char.isdigit() or char == "@" for char in term)
            or all("一" <= char <= "鿿" for char in term)}


_VALUE_STOP: Final = frozenset({"现在", "目前", "如今", "住在", "我现", "在住", "搬到", "我们",
                                "新的", "我的", "的新", "已经"})
_NOW: Final = re.compile(r"\b(?:now|currently|these days|nowadays)\b|现在|目前|如今",
                         re.IGNORECASE)
"""A memory or quote saying its value holds now: no old value of the user's (`_old_values`)."""


_LIVES_NOW = re.compile(r"\b(?:lives|live|is living|are living|resides|reside)\b",
                        re.IGNORECASE)
"""A statement of where someone lives now: never taken by a request for where the user
lived (`lived_value`, `StatementForget._kept_homes`)."""


@dataclass(frozen=True, slots=True)
class TopicStart:
    """Where the search of a request goes on: past the unchanged revisions of a topic and past
    the sentences that a request in the same words has settled. After the last one it reads
    only what is new or changed."""

    key: ContentBindingDigest
    seen: frozenset[str] = frozenset()
    sentences: tuple[QuoteSpanV1, ...] = ()

    @classmethod
    def of(cls, writer: Writer, scope: ScopeV1, record: str, words: str) -> TopicStart:
        key = writer.bind_content(HANDLED_PURPOSE, {"topic": words, "scope": scope.scope_id})
        current = load(writer, scope, record)
        if current is None:
            return cls(key)
        prior = max((row for row in requests_of(writer, scope)
                     if row.topic and row.topic.key == key and row.state in ("done", "kept")
                     and row.id != record and row.session == current.session
                     and row.principal_id == current.principal_id
                     and row.said.route == current.said.route
                     and row.said.speaker == current.said.speaker
                     and row.said.received_seq <= current.said.received_seq),
                    key=lambda row: (row.said.received_seq, row.created_at), default=None)
        return cls(key, frozenset(prior.topic.revisions), prior.topic.sentences) if (
            prior and prior.topic) else cls(key)

    def read(self, topic: TopicProgressV1 | None, statement: str, judged: Iterable[_Judged],
             *, left: bool) -> TopicProgressV1 | None:
        """``topic`` with the sentences that need no reader again: those ``judged`` for the
        ``statement`` now or before and named by no vote, as soon as one search ``left``
        some."""
        if not (left or self.sentences):
            return topic
        settled = (entry.span for entry in judged if statement in entry.unnamed)
        return (topic or TopicProgressV1(key=self.key)).model_copy(update={
            "sentences": tuple(dict.fromkeys((*self.sentences, *settled)))})


@dataclass(frozen=True, slots=True)
class TopicRead:
    """What the readers saw past the first page of a request that may be about many memories."""

    pages: tuple[tuple[ForgetPickV1, Sequence[_Candidate]], ...] = ()
    unread: tuple[_Candidate, ...] = ()
    """The memories of a page that was sent but had no answer."""
    rest: tuple[_Candidate, ...] = ()
    stopped: Literal["quiet", "budget", "unavailable"] | None = None

    def progress(self, start: TopicStart, first: Sequence[_Candidate],
                 phrase: _Phrase | None) -> TopicProgressV1 | None:
        """How far this read got, None where one read reaches every memory.

        The rest is far from the request only when two quiet pages ended the read and each of
        its memories has a comparable score below the pick floor. A read that time or a missing
        answer cut off may stand before the next match.
        """
        if not self.rest and not start.seen:
            return None
        read = {row.revision_id for row in first}
        read.update(row.revision_id for _, page in self.pages for row in page)
        report = None
        if self.rest and self.stopped:
            near = True
            if phrase is not None and self.stopped == "quiet":
                floor = calibration(phrase.space).query(CANDIDATE_FLOOR)
                near = any(not row.vector or row.space != phrase.space
                           or cosine(phrase.vector, row.unit) >= floor for row in self.rest)
            report = TopicSearchV1(checked=len(read), remaining=len(self.rest), near=near,
                                   stopped=self.stopped)
        return TopicProgressV1(key=start.key, search=report,
                               revisions=tuple(sorted(start.seen | read)))

    def unseen(self) -> tuple[QuoteSpanV1, ...]:
        """Where the ``unread`` memories are told."""
        return tuple(quote for row in self.unread for quote in row.quotes[:1])


def read_on(
    beyond: Sequence[_Candidate], least: int, read: Iterable[_Candidate],
    now: Callable[[Sequence[_Candidate]], Sequence[_Candidate]],
    pick: Callable[[Sequence[_Candidate]], ForgetPickV1],
) -> TopicRead:
    """Read what stands past the first page of a request (`StatementForget._matched`), the
    nearest first, in pages of its ``pick``, without those already ``read``. The pages take each
    memory as it stands ``now`` (`StatementForget._as_they_stand`): another request may have
    forgotten or changed it while an earlier page was read.

    The readers see ``least`` of them and then go on while pages bring something: two pages in
    a row in which none of them names a memory end the topic. A page without an answer is no
    such page, and stays unread. The unsent tail has no verdict.
    """
    known = {row.memory_id for row in read}
    rest = [row for row in beyond if row.memory_id not in known]
    end = reading_ends()

    def answered(page: Sequence[_Candidate]) -> ForgetPickV1 | None:
        try:
            return pick(page)
        except QuoteMemError as error:
            if error.code != "provider_unavailable":
                raise
            return None

    seen: list[tuple[ForgetPickV1, Sequence[_Candidate]]] = []
    unread: list[_Candidate] = []
    size, empty = max(1, -(-least // MAX_FORGET_CANDIDATES)), 0
    while rest and empty < 2:
        standing, rest = now(rest[:size * MAX_FORGET_CANDIDATES]), rest[
            size * MAX_FORGET_CANDIDATES:]
        if not standing:
            continue
        wave = [list(page) for page in batched(standing, MAX_FORGET_CANDIDATES)]
        named: list[bool] = []
        for page, found in zip(wave, _rounds(
                [functools.partial(answered, page) for page in wave]), strict=True):
            if found is None:
                unread, empty = [*unread, *page], 0
                continue
            seen.append((found, page))
            named.append(bool(named_by_one(found)))
            empty = 0 if named[-1] else empty + 1
        if rest and (not named or empty < 2 and time.monotonic() >= end):
            return TopicRead(tuple(seen), tuple(unread), tuple(rest),
                             "budget" if named else "unavailable")
        # Two more pages can end the topic. While every page names something, none is close.
        size = 4 if all(named) else 2
    return TopicRead(tuple(seen), tuple(unread), tuple(rest), "quiet" if rest else None)


def _told_with(texts: Iterable[str], rows: Sequence[_Candidate]) -> list[_Candidate]:
    """The memories that share with one of ``texts`` a word hardly another memory uses.

    "The user considers the classroom example stronger than the physiotherapy experience." is
    about an essay to a reader who sees it alone. Beside "I also completed physiotherapy for a
    knee injury", which a reader called part of the asked topic, it tells of that too.
    """
    terms = {row.memory_id: {word_stem(term) for term in content_terms(row.statement)}
             - _SHARED_LIGHT for row in rows}
    uses = Counter(term for found in terms.values() for term in found)
    # A word of every memory ("用户") ties none of them.
    most = min(TOPIC_WORD_ROWS, len(rows) - 1)
    named = {stem for text in texts for term in content_terms(text)
             if 0 < uses[stem := word_stem(term)] <= most}
    return [row for row in rows if terms[row.memory_id] & named]


def topic_rows(
    picks: Iterable[tuple[ForgetPickV1, Sequence[_Candidate]]],
    judged: Iterable[_Judged] = (), current: Sequence[_Candidate] = (),
    known: Iterable[_Candidate] = (),
) -> list[_Candidate]:
    """Every memory the votes on the loss decide on for such a request: what one vote of any
    reader named, in the pick, as telling it, or by the sentence the memory is drawn from, and
    the ``current`` memories told of the same thing as one of these (`_told_with`), or as one
    of ``known``, which an earlier call named."""
    found = [rows[index] for pick, rows in picks for index in sorted(named_by_one(pick))]
    named = [entry for entry in judged if entry.named]
    quoting = [row for row in current if any(
        _overlaps(entry.span, row.quotes) for entry in named)]
    texts = [*(row.statement for row in (*known, *found, *quoting)),
             *(entry.text for entry in named)]
    return list({row.memory_id: row for row in (
        *found, *quoting, *_told_with(texts, current))}.values())


def _reply_claim(
    statement: str, text: str, span: QuoteSpanV1,
) -> tuple[QuoteSpanV1, str] | None:
    """Isolate a complete, speaker-adjusted repetition after a separate preface."""
    words = token_seq(statement)
    tokens = token_spans(text, original=True)
    if (len(words) < 3 or len(tokens) <= len(words) or is_question(text)
            or len(text.encode()) != span.byte_end - span.byte_start):
        return None
    subject, start, _ = tokens[-len(words)]
    stop = tokens[-1][2]
    tail = text[start:stop]
    if (not CONVERSING.fullmatch(subject) or token_seq(tail)[1:] != words[1:]
            or not repeated_predicate(tail, statement, subject)
            or exclusion(statement, tail) is not None):
        return None
    return span.model_copy(update={
        "byte_start": span.byte_start + len(text[:start].encode()),
        "byte_end": span.byte_start + len(text[:stop].encode())}), tail


def _voted_repeat(pick: ForgetPickV1, index: int) -> bool:
    """Both a complete and a partial restatement count, but never a tied fallback."""
    if pick.roles[index] not in _PARTS:
        return False
    if not pick.primary or not pick.stages:
        return not any(d.fallback for stage in pick.stages[:1] for d in stage.decisions
                       if d.key == f"role:{index}")
    count = sum(n for role, n in pick.primary[index] if role in _PARTS)
    calls = pick.stages[0].calls
    return enough(count, calls)


def classifications(pick: ForgetPickV1, rows: Sequence[_Candidate]) -> tuple[Classification, ...]:
    """Bind page-local roles to the heads that were actually shown, before any expansion."""
    if not pick.primary:
        return ()
    slots = tuple(Classification(row.memory_id, row.revision_id, roles,
                                 pick.stages[0].calls, index in pick.also)
                  for index, (row, roles) in enumerate(zip(rows, pick.primary, strict=True)))
    # The presence reader also nominates a row for an independent loss
    # vote. Keep its nomination distinct from the primary role tally.
    return (*slots, *(Classification(rows[i].memory_id, rows[i].revision_id, (), 0, True)
                      for i in sorted(named_by_one(pick)) if i < len(rows)))


def sentence_classifications(
    judged: Iterable[_Judged], current: Sequence[_Candidate], index: int,
) -> tuple[Classification, ...]:
    """An independently judged repetition can bind only its own assertion and occurrence."""
    found: list[Classification] = []
    for entry in judged:
        if entry.excluded is not None or len(clause_pieces(entry.text)) != 1:
            continue
        voted = entry.target and entry.asked == frozenset((index,))
        if not voted and entry.nomination != index:
            continue
        for row in current:
            if not _within(entry.span, row.quotes):
                continue
            if entry.primary and voted and same_statement(row.statement, entry.text):
                found.append(Classification(row.memory_id, row.revision_id, entry.primary,
                                            entry.calls, False))
            if entry.nomination == index and row.quotes == (entry.span,):
                # The nomination can put the exact single-source assertion to
                # the full effect vote. It supplies no classification votes.
                found.append(Classification(row.memory_id, row.revision_id, (), 0, True))
        if entry.nomination == index:
            # A topic nomination reaches a neighboring assertion only
            # through the same rare term used to find it for the vote.
            for related in _told_with((entry.text,), current):
                if (len(related.quotes) == 1
                        and related.quotes[0].evidence_id == entry.span.evidence_id
                        and 0 <= related.quotes[0].byte_start - entry.span.byte_end <= 1):
                    found.append(Classification(
                        related.memory_id, related.revision_id, (), 0, True))
    return tuple(found)


def not_the_fact(pick: ForgetPickV1 | None, rows: Sequence[_Candidate]) -> set[str]:
    """The memories a pick read and did not call the asked fact itself. One that a reading
    beside the votes calls so is not held by the others' word: the effect votes decide."""
    return set() if pick is None else {
        row.memory_id for index, (row, role) in enumerate(zip(rows, pick.roles, strict=True))
        if role == PART or role == UNRELATED and index not in pick.also_itself
        or index in pick.not_fact}


def the_fact_itself(pick: ForgetPickV1 | None, rows: Sequence[_Candidate]) -> set[str]:
    """The memories most votes of a pick called the asked fact itself and none a part of it."""
    return set() if pick is None else {
        row.memory_id for index, (row, role) in enumerate(zip(rows, pick.roles, strict=True))
        if role == "same_fact" and index not in pick.not_fact + pick.some_part}


def _quoted_apart(
    sentences: Sequence[tuple[QuoteSpanV1, str]], rows: Iterable[_Candidate],
) -> tuple[list[tuple[QuoteSpanV1, str]], list[tuple[QuoteSpanV1, str]]]:
    """The ``sentences`` that no memory of ``rows`` quotes whole, and those that one does: they
    say what it says, and go or stay with it."""
    quotes = by_message_part(span for row in rows for span in row.quotes)
    apart: list[tuple[QuoteSpanV1, str]] = []
    held: list[tuple[QuoteSpanV1, str]] = []
    for span, text in sentences:
        rest = readable_text(text, span.byte_start, [
            (max(span.byte_start, quote.byte_start), min(span.byte_end, quote.byte_end))
            for quote in quotes.get(span.evidence_id, ()) if _overlaps(span, (quote,))])
        (apart if any(map(str.isalnum, rest)) else held).append((span, text))
    return apart, held


def _overlaps(span: QuoteSpanV1, quotes: Sequence[QuoteSpanV1]) -> bool:
    """Whether ``span`` shares bytes with one of ``quotes``."""
    return any(span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
               and quote.byte_start < span.byte_end for quote in quotes)


_NUMBER: Final = re.compile(r"\d{2,}")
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


_HAN_USER: Final = re.compile(
    "[^\uff0c,\uff1b;\u3002\uff01\uff1f!?]{0,4}?(?:\u6211\u4eec|\u6211|\u7528\u6237)"
    "(?![\u7684\u59b9\u59d0\u54e5\u5f1f\u7238\u5988\u7237\u5976\u513f\u5973\u540c\u670b"
    "\u8868\u5802\u5bb6\u732b\u72d7\u8001\u5ba4])")
"""A clause whose subject is the user: "I", "we" or "the user" within its first words ("Last
month I moved"), never "the user's"; in Chinese, the user's own word, never one of a
relative, a friend or a pet ("my sister")."""

_GLOSSED: Final = re.compile(r"[\uff08(][^\uff08\uff09()]{1,60}[\uff09)]")
"""A gloss in parentheses after a word ("older male cousin" glossed in Chinese): no name."""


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
    """Its names, values, places and times, each without its title (`untitled`)."""

    @property
    def owned(self) -> bool:
        """The subject is one of the user's ties or possessions."""
        return self.subject is not None and self.subject[0] == "mine"

    @property
    def tie(self) -> bool:
        """Whether it tells what one of the user's ties or things does or holds ("The user's
        sister works at Ruijin Hospital."), more than who or what that one is ("The user's
        dentist is Dr. Lee.")."""
        return self.owned and bool(self.predicate)


@privacy_epoch.memo(maxsize=256)
def _fact_view(fact: str) -> _FactView:
    """What the rule reads of a forgotten fact's statement or sentence (`_FactView`), its gloss
    in parentheses left out."""
    plain = _GLOSSED.sub(" ", fact)
    subject, end = _subject_split(plain)
    values = tuple(run for found in forgotten_values(plain, [plain])
                   if (run := untitled(found)) and run.casefold() not in _NOT_VALUES)
    held = tuple(run for run in values if not _own_values(plain, [run]))
    return _FactView(subject, frozenset(_predicate(plain[end:])), held, values)


def _tied(text: str, at: int, view: _FactView) -> bool:
    """Whether the clause of ``text`` holding position ``at`` is about the one of the user's a
    forgotten fact's statement is about (`_same_subject`): "My brother no longer works at
    Thistledown Dairy." beside a forgotten "The user's brother works at Thistledown Dairy.".
    "My sister no longer works there" is no fact of the user's brother, nor "The user's
    appointment at Saint Elwin Hospital is cancelled." one of the user's sister working
    there."""
    return view.owned and _same_subject(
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
    words = re.findall(r"[a-z][a-z'’-]*", EMAIL_VALUE.sub(" ", text).casefold())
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


@privacy_epoch.memo(maxsize=8192)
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
              "") for match in _english_contrasts(text)]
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


@privacy_epoch.memo(maxsize=8192)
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


@privacy_epoch.derived
@privacy_epoch.memo(maxsize=8192)
def _english_contrasts(text: str) -> tuple[re.Match[str], ...]:
    """Read the start, subject and value of each contrast in a single pass."""
    return tuple(_EN_CONTRAST.finditer(text))


def _held_contrasts(text: str, facts: Sequence[str]) -> list[str]:
    """The contrasts of a text (`_contrasts`) but its Chinese clauses naming an old value
    before the words saying it no longer holds that name none of ``facts``' values as that
    fact's thing (`_han_void_held`: "旧公交卡1745作废" of "我的旧公交卡1745作废了。" beside a
    forgotten "用户的门禁密码是1745。")."""
    found = list(_contrasts(text))
    if not found:
        return []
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
    word on (`HAN_CONTRAST`) and a Chinese clause naming the old value itself before the
    words saying it no longer holds (`_han_void`)."""
    return list(_contrasts(text))


@privacy_epoch.derived
@privacy_epoch.memo(maxsize=8192)
def _contrasts(text: str) -> tuple[str, ...]:
    """`_contrast_parts`, kept for the texts read again."""
    english = tuple(match["value"] or match["lead"] for match in _english_contrasts(text))
    if not _HAN_RUN.search(text):
        return english
    return (*english, *(match.group() for match in HAN_CONTRAST.finditer(text)),
            *(text[low:high] for low, high, old in _han_void(text) if old))


@privacy_epoch.memo(maxsize=8192)
def _and_not(text: str) -> tuple[tuple[int, str], ...]:
    """The "and not" and "but not" contrasts of a text (`_EN_CONTRAST`'s ``andnot``), each
    with where it starts."""
    return tuple((match.start(), match["value"]) for match in _english_contrasts(text)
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
             if (run := untitled(value)) is not None
             and len(run) >= (2 if _han(run) else 3)
             and run.casefold() not in _KIN_WORDS
             and run.casefold().removesuffix("s") not in CALENDAR_NAMES
             and (not _han(run) or any(run in statement for statement in statements
                                       if _LATIN_WORD.search(statement)))]
    found += [code for code in CODE_RUN.findall(plain) if is_code(code)]
    found += EMAIL_VALUE.findall(plain)
    rest = plain
    for name in sorted(found, key=len, reverse=True):
        rest = rest.replace(name, " ")
    if any(word.casefold() not in _ALONE and untitled(word) is not None
           for word in re.findall(r"[\w'’]+", rest)):
        return []
    return list(dict.fromkeys(found))


def request_names(asked: str, statements: Sequence[str]) -> list[str]:
    """`_request_names`, for the forget kernel's prepare facts (`forget_sequence`)."""
    return _request_names(asked, statements)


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
    short = {key for code in CODE_RUN.findall(plain)
             if len(key := re.sub(r"[ -]", "", code).casefold()) == 3 and key.isdigit()}
    mails = [mail.casefold().rstrip(".") for mail in EMAIL_VALUE.findall(plain)]
    found: set[str] = set()
    for part in parts:
        if not numbers:
            found.update(_own_values(plain, _fact_values(plain, part, shorter=shorter)))
        found.update(part[start:end] for start, end in code_spans(plain, part,
                                                                  contrast=contrast))
        found.update(code for code in CODE_RUN.findall(part)
                     if re.sub(r"[ -]", "", code).casefold() in short)
        found.update(mail for mail in mails if mail in part.casefold())
    return found


def _value_shown(value: str, text: str, words: Set[str] | None = None) -> bool:
    """Whether ``text`` shows ``value`` as `_shows` reads it, a number or code only whole or
    by one of its forms (`code_spans`): "0471" is no part of "020 7946 0471"."""
    if is_code(value):
        return bool(code_spans(value, text))
    return _shows(value, text, words)


_NOT_VALUES: Final = frozenset({"i", "the user", "user"})


def _own_values(fact: str, values: Iterable[str]) -> set[str]:
    """The ``values`` of a forgotten fact's statement that are its own, not where or when it
    holds: no place it gives as one something is in ("a club in Xuhui", "lives in Shanghai":
    another fact may share it), no day or month, and not the user."""
    return {value for value in values
            if value.casefold() not in _NOT_VALUES
            and value.casefold().removesuffix("s") not in CALENDAR_NAMES
            and not re.search(rf"\bin\s+(?:the\s+)?{_PLACE_TITLE}{re.escape(value)}", fact,
                              re.IGNORECASE)}


_PLACE_TITLE: Final = r"(?:(?:St|Mt|Ft)\.?\s+)?"
"""The title a place's name may open with ("St. " of "St. Ives Lane")."""


def _fact_values(fact: str, part: str, *, shorter: bool = False) -> list[str]:
    """The names and values of a fact's statement (`forgotten_values`) that ``part`` shows,
    each without the title it is told with (`untitled`): "Lee" of "The user's dentist is Dr.
    Lee.", never "Dr". With ``shorter``, a place's or an organisation's name of two words or
    more is shown by its name alone too (`named_part`: "Saint Elwin" of "Saint Elwin
    Hospital"), as the judge is asked about it (`_ended_values`' ``loose``); without, "Saint
    Elwin Church" names another place."""
    found: list[str] = []
    for value in forgotten_values(fact, [fact]):
        run = untitled(value)
        if run and token_contained(run, part):
            found.append(run)
        elif shorter and run and len((named := named_part(run)).split()) >= 2 and (
                named != run and token_contained(named, part)):
            found.append(named)
    return found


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


def _telling_spans(
    quote: QuoteSpanV1, text: str, sources: Sequence[str],
) -> list[QuoteSpanV1]:
    """The clauses of a quote that tell the value one of ``sources`` told, beside a clause
    that says it is no longer the case (`telling_clauses`)."""
    if len(text.encode("utf-8")) != quote.byte_end - quote.byte_start:
        return []
    return [quote.model_copy(update={
        "byte_start": quote.byte_start + len(text[:low].encode("utf-8")),
        "byte_end": quote.byte_start + len(text[:high].encode("utf-8"))})
        for source in sources if (told := telling_clauses(source, text)) is not None
        for low, high in told[1]]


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
    ranges = [*((*match.span(), True, "") for match in _english_contrasts(text)
                if fact is None or match["andnot"] is None
                or _same_subject(_subject(_clause_at(text, match.start())), subject)),
              *((*match.span(), True, "") for match in HAN_CONTRAST.finditer(text)),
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


def _checked_wordings(
    statement: str, plans: Mapping[str, ForgetRewordPlanV1], sender: Send,
    still_tells: set[str], *, rewordings: bool = True,
) -> tuple[set[str], int]:
    """Keep the verdict on the wording for every proposal of this request."""
    pending = {mid: plan.statement for mid, plan in plans.items()
               if plan.statement not in still_tells}
    if not pending:
        return set(), 0
    told = tells(statement, list(pending.values()), sender, rounds=_rounds, rewordings=rewordings)
    if told is None:
        return set(), 0
    answers, calls = told
    still_tells.update(text for text, answer in zip(pending.values(), answers, strict=True)
                       if answer is True)
    return {mid for mid, answer in zip(pending, answers, strict=True)
            if answer is False and pending[mid] not in still_tells}, calls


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


def id_quote(target: MemorySnapshotV2 | _Stone, head: MemorySnapshotV2, text: str,
              *, same_fact: bool = False) -> bool:
    """Can this citation take its memory with an explicitly selected memory?"""
    if not text or head.entity_id != target.entity_id:
        return False
    statement = target.statement
    # An exact duplicate can be stored in translation. After erasure the
    # original quote is unavailable, but its wording and bearer still match.
    if head.statement == statement and _mostly_own(text) != _mostly_own(statement):
        return True
    if cites_value(statement, text) or names_replaced(text, statement, unsure=False):
        return True
    if not same_fact:
        return False
    # An ended habit can cite its original assertion. A gift described
    # in two ways can name the giver in the quote and the item in both
    # statements. A time or place alone does not establish either.
    return names_replaced(statement, text, unsure=False) or (
        _restates(head.statement, [content_terms(statement)])
        and names_value(head.statement, [statement])
        and bool(_values_of([text], [statement])))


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


def _told_beside(
    span: QuoteSpanV1, text: str, statements: Sequence[str], along: Sequence[str] = (),
) -> list[QuoteSpanV1]:
    """What a sentence (``text`` of ``span``) says beside the clause that tells one of the
    forgotten ``statements`` whole: its other clauses, which nobody asked to forget. Nothing
    when no clause tells one whole: it is told in other words, and which is not known here. A
    clause that says the name a statement gives, or a word only a memory going ``along`` says
    ("not Python" beside the Rust that replaced it), is no other matter."""
    if len(text.encode("utf-8")) != span.byte_end - span.byte_start:
        return []
    told = [said for statement in statements
            if not (said := spoken_clauses(text, [statement], ())).missing]
    if not told:
        return []
    names = [name for statement in statements if (name := naming_value(statement))]
    barred = frozenset[str]().union(*map(fact_terms, along)).difference(
        *map(fact_terms, statements))
    raw = text.encode("utf-8")
    same = [piece for piece in clause_pieces(text)
            if shown_terms(words := raw[slice(*piece)].decode("utf-8")) & barred
            or any(token_contained(name, words) for name in names)]
    beside = [(a, b) for low, high in told[0].others if all(
        any(a <= low and high <= b for a, b in said.others) for said in told[1:])
        for a, b in _outside((low, high), same)]
    return [span.model_copy(update={"byte_start": span.byte_start + low,
                                    "byte_end": span.byte_start + high})
            for low, high in beside if clause_words(raw[low:high].decode("utf-8"))]


def _outside(whole: tuple[int, int], gone: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """What of the range ``whole`` lies outside the ordered ranges ``gone``."""
    found: list[tuple[int, int]] = []
    at, end = whole
    for low, high in [*gone, (end, end)]:
        if at < min(low, end):
            found.append((at, min(low, end)))
        at = max(at, high)
    return found


def _states_current_home(statement: str) -> bool:
    """Use the registered current-residence reading for this statement."""
    return _LIVES_NOW.search(statement) is not None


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


def _outer(spans: Sequence[QuoteSpanV1], judged: Sequence[_Judged], clauses: Sequence[_Judged],
           ) -> tuple[list[QuoteSpanV1], list[_Judged]]:
    """A plan's ``spans`` and ``judged`` sentences without the old value's ``clauses``
    (`_old_clauses`) inside a sentence that goes whole: they go with it."""
    inner = {_key(entry.span) for entry in clauses if _within(
        entry.span, [span for span in spans if _key(span) != _key(entry.span)])}
    return ([span for span in spans if _key(span) not in inner],
            [entry for entry in judged if _key(entry.span) not in inner])


_USER_MESSAGE: Final = "user_message"
"""The Evidence kind of a user message part."""
WHOLE_ASK: Final = "asked to forget: everything about who or what these words name"
"""What the judge reads beside words the request parse read as a person or thing as a whole:
without it a bare description ("我的房东", "my boss") is read as one claim, and a memory about
that one is judged unrelated or only identifying."""


def _in_context(asked: str, words: str, *, whole: bool) -> str:
    """What the judge reads of a request: its asked part, with the plugin's whole words beside
    it when they say more ("my old address (said as: "my old address since I moved to 27 Birch
    Lane")"): the asked part is what to forget, the rest only tells which value is old; and
    `WHOLE_ASK` when the request parse read the asked part as a person or thing as a whole."""
    said = asked if asked == words.strip() else f'{asked} (said as: "{words.strip()}")'
    return f"{said} ({WHOLE_ASK})" if whole else said


def _named_change(reading: ReadRequest | None) -> bool:
    """One named target and an explicit replacement in this request."""
    return (reading is not None and reading.replacement is not None
            and reading.kind == "entity" and len(reading.asked) == 1)


def _correction_targets(original: str, rows: Sequence[_Candidate]) -> set[str]:
    """Both sides must match the same personal correction before overriding a vote."""
    return {row.memory_id for row in rows if not row.other_only
            and selected_value(original, [row.statement]) != original}


def _listed_request(original: str, parsed: str) -> str:
    """Use the original conjunctions for a field list, even after a split-span read."""
    if len(original) > MAX_FORGET_STATEMENT_CHARS or not original:
        return parsed
    listing = listed_values(original)
    if len(request_sentences(original)) != 1:
        return parsed
    if (listing and (listing.label or parsed.partition(" — ")[0] == original)
            and ask_clause(original) == original):
        return original
    # A greeting or request verb may precede the exact field the reader
    # returned. Recover its examples only within the same affirmative clause.
    if parsed and original.count(parsed) == 1:
        _, label, tail = original.partition(parsed)
        examples = listed_values(label + tail)
        if (examples and examples.inclusive and token_seq(examples.label) == token_seq(label)
                and ask_clause(label + tail) == label + tail
                and label + tail in ask_clause(original)):
            return label + tail
    return parsed


def listed_pair(listing: ValueList, statement: str, quotes: Sequence[str]) -> bool:
    """Match a whole pair stored together and asserted separately by the user.

    Both source sentences must repeat the same predicate and supply exactly
    the two requested objects. Extra clauses and a different subject fail.
    """
    if not listing.inclusive or len(listing.values) != 2:
        return False
    subject, offset = _subject_split(statement)
    if subject != (USER, ()):
        return False
    verb, _, objects = statement[offset:].strip().partition(" ")
    stored = listed_values(objects)
    predicate = token_seq(verb)
    if (not stored or stored.label or stored.values != listing.values
            or len(predicate) != 1 or any(len(token_seq(v)) != 1 for v in listing.values)):
        return False
    stem = _stem(predicate[0])
    if not _han(listing.label) and not any(
            word.startswith(stem) for word in token_seq(listing.label)):
        return False
    clauses = [text[start:end] for text in quotes for start, end in request_sentences(text)]
    if len(clauses) != 2:
        return False
    found: set[str] = set()
    for clause in clauses:
        owner, end = _subject_split(clause)
        pair = token_seq(clause[end:])
        if owner != subject or len(token_seq(clause[:end])) != 1 or len(pair) != 2:
            return False
        if _stem(pair[0]) != stem:
            return False
        found.add(pair[1])
    return frozenset(found) == listing.values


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
    rest = _told_next(words)
    shared = (_value_words(rest) - _ASKED_WORDS) & _value_words(statement)
    partial = {term for token in _whole_values(rest) - _whole_values(statement)
               for term in content_terms(token)}
    return bool(shared - partial)


def _new_told(text: str) -> str:
    """What a text tells as the case now: all of it but what it says is over (`still_told`), and
    nothing where that leaves no value: "I left Elm Hall in May."."""
    left = still_told(text).strip()
    return left if left == text.strip() or _value_words(left) - CALENDAR_NAMES else ""


def _told_next(words: str) -> str:
    """What a request tells as the case now (`_new_told`) after its asked part, in a sentence or
    in its words alone."""
    reach = request_reach(words)
    return _new_told(words[reach:] if reach is not None
                     else words.strip()[len(asked_part(words)):])


def _told_instead(message: str, kinds: Iterable[str]) -> str:
    """The words in which a message tells what followed the old values it asks to forget: after
    what a request asks for (`_told_next`), beside what the request itself says is over ("my old
    address, I moved from Elm Street to 27 Birch Lane"), and any sentence beside it that tells
    one of the ``kinds`` as it is now ("Forget my old gate code. My new gate code is 7160.")."""
    labels = [label for kind in kinds for label in _old_labels(kind)]
    found: list[str] = []
    for start, end in request_sentences(message):
        sentence = message[start:end]
        raw = sentence.encode("utf-8")
        clauses = [raw[low:high].decode("utf-8") for low, high in clause_pieces(sentence)]
        if rest := _told_next(sentence) or " ".join(filter(None, (
                _new_told(clause) for clause in clauses
                if over(clause) and not direct_object(clause)))):
            found.append(rest)
        elif (not is_request(sentence, complete=True) and tells_now(sentence)
              and any(_shows_name(sentence, label) for label in labels)):
            found.append(sentence)
    return " ".join(found)


def _states_no_more(statement: str, told: str) -> bool:
    """Whether a memory states a value and none that ``told`` does not say: "The user's gym
    today is Birch Hall." beside "I joined Birch Hall", never "The user's gym is Elm Hall."."""
    values = _value_words(statement) - _ASKED_WORDS
    return bool(values) and values <= _value_words(told)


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


def _changed_from(part: str, values: Sequence[str]) -> bool:
    """Only a named value, address or code can establish the old side of a change."""
    folded = part.casefold()
    numbers = set(_NUMBER.findall(part))
    return any(code_forms(value, part) or numbers.intersection(_NUMBER.findall(value))
               for value in values) or any(
        mail.casefold() in folded
        for value in values for mail in LATIN_EMAIL.findall(value)) or any(
        forgotten_values(value, [part]) for value in values if not _mostly_own(value))


def _asks_complete(sentence: str) -> bool:
    """Whether a sentence is a forget request, read as a complete forget reads one."""
    return is_request(sentence, complete=True)


def _naming_clauses(span: QuoteSpanV1, text: str, statements: Sequence[str], *,
                    forgotten: Sequence[str] = ()) -> list[QuoteSpanV1]:
    """The clauses of a sentence (``text`` of ``span``), cut at clause marks in any script,
    that name a value of one of ``statements`` as replaced or ended
    (``forget_admission.names_replaced``), each cut to its parts naming the value when the
    rest of it names none (``forget_admission.naming_parts``): "不再打羽毛球" of "搬家后我改去
    西湖附近的攀岩馆攀岩了，不再打羽毛球。", "instead of playing badminton" of "Since the move I go
    climbing at a gym near West Lake instead of playing badminton.". A complete forget
    withholds them whatever its pick decided. Shared subject words never establish
    a past value. A current clause may itself cite an explicit old name or code."""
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
            # A shared subject does not identify a prior value. A quoted
            # name must occur as the old assertion's object, or be named
            # independently in the request and the assertion.
            head = body[:change.start()].rstrip()
            named = any(
                head.endswith(name) and not value.startswith(head) and (
                    value.rstrip(".。").endswith(name) or any(name in q for q in statements))
                for value in forgotten or statements for name in han_forms(head, [value]))
            if head and (named or _changed_from(head, values)):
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


type _Asked = tuple[str, str, str]
"""One prepared plan of a forget by statement: its session, ``request_id`` and binding."""


def _asked_of(request: MemoryForgetStatementRequestV1) -> _Asked:
    """The prepared plan a confirmation names (`StatementForget._asked_key`)."""
    return request.client_session_id, request.request_id, request.plan_binding


# The method groups that live in their own modules; they import this module's helpers
# back, so they are imported here, after those helpers and before the class.
from quotemem.service.forget_apply import StatementApply  # noqa: E402
from quotemem.service.forget_confirm import StatementConfirm  # noqa: E402
from quotemem.service.forget_identity import StatementIdentity  # noqa: E402
from quotemem.service.forget_identity import said_neutrally as said_neutrally  # noqa: E402
from quotemem.service.forget_kept import StatementKept  # noqa: E402
from quotemem.service.forget_person import (  # noqa: E402
    StatementPerson,
    person_name_alone,
    spelling_target,
)


@dataclass(frozen=True, slots=True)
class StatementPlanReplay:
    """The existing request plan and its still-live statement confirmation, if available."""

    plan: ForgetPlanV2
    confirmation: MemoryForgetStatementRequestV1 | None


@dataclass(frozen=True, slots=True)
class _RequestReservation:
    """The authenticated turn proof and the caller that will apply this operation."""

    from_add: bool
    turn: ForgetTurnCoordinate | None
    issued: ForgetTurnRequestsV1 | None
    add_id: str | None
    original: str = field(repr=False)
    stated: str | None = field(default=None, repr=False)
    """What the caller sends with the key, when the request is planned in other words."""


@dataclass(frozen=True, slots=True)
class _DeclinedCut:
    """Grounded edits that failed admission cannot authorize a larger deletion."""

    affected: frozenset[str]
    embedded: int


@dataclass(frozen=True, slots=True)
class _ProjectedCut:
    """One admission of a cut and its effect on the rest of the plan."""

    wordings: dict[str, ForgetRewordV1]
    spans: list[QuoteSpanV1]
    seed: ForgetSeedV1
    affected: list[ForgetStatementAffectedV1]
    withheld: tuple[QuoteSpanV1, ...]
    prior_value: str | None = None


def _decline_undivided(
    undivided: Mapping[str, list[str]], taken_whole: Set[str], declined: set[str],
    conflicts: list[list[str]],
) -> None:
    """Ask about a row whose request is for a part only where the plan still takes it whole."""
    for memory_id, labels in undivided.items():
        if memory_id in taken_whole and memory_id not in declined:
            declined.add(memory_id)
            conflicts.append(labels)


# The parts of the class that read the helpers above: imported after the last of them.
from quotemem.service.forget_chat import StatementChat  # noqa: E402
from quotemem.service.forget_prepare import StatementPrepare  # noqa: E402
from quotemem.service.forget_rescan import StatementRescan  # noqa: E402


class StatementForget(StatementChat, StatementPrepare, StatementRescan, StatementConfirm,
                      StatementIdentity, StatementPerson, StatementKept, StatementApply):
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
        core: The workspace's forget core (``service.forget_core``); None keeps every
            route on its own plan and writes.
        embedder: The workspace's embedding provider: a complete prepare embeds its
            statement once for the candidates in another language; None finds them by
            words only.
    """

    def __init__(
        self, writer: Writer, owner: ForgetOwner, *, search: SearchOperation | None,
        provider: StructuredInferenceProvider | None, clock: Callable[[], int],
        judge: InferenceBindingV1 | None = None,
        embedder: EmbeddingProvider | None = None, core: ForgetCore | None = None,
    ) -> None:
        self._writer, self._owner, self._search = writer, owner, search
        # With a core, a route whose request has a record only proposes: the core builds
        # the units, takes the votes and carries out what the record consents to.
        self._core = core or store_core(
            writer, owner, ForgetRequests(writer, clock), judge=judge_effects,
            reach=shadow_candidates, clock=clock, parts=cut_offers,
            after=lambda act: self.after_steps()(act),
            nearby=self.nearby, handled=self.handled_here,
            about=self.who_about,
            clauses=lambda scope, asked, said: self.own_clauses(scope, asked, said),
            sentences=self._picked_sentences,
            stored=self.stored_readings, before=self.look_before,
            embed=None if embedder is None else (
                lambda texts: workspace_embedding(writer, embedder, texts)))
        self._candidate_rows = StoreRows(writer, clock)
        self._acts = self._core
        self._provider, self._clock, self._judge = provider, clock, judge
        self._embedder = embedder
        if embedder is not None:
            # Its runs keep their remainders as the service's do (``ForgetService``), and its
            # tombstones their values' vectors.
            owner.embed_remainders_with(
                lambda texts: workspace_embedding(writer, embedder, texts))
            owner.embed_values_with(
                lambda texts: workspace_embedding(writer, embedder, texts),
                forms=None if provider is None else lambda statements: translated_forms(
                    statements, provider, self._judge_binding, writer.bind_content))
        self._wording_cache: dict[tuple[str, str], tuple[ForgetRewordV1, ...]] = {}

    _reach: Reach | None = None
    _command: tuple[str, str] | None = None

    def for_fixed_plan(self, before: int) -> StatementForget:
        """A bounded confirmation cannot expand to facts saved while it waited."""
        view = copy(self)
        view.source_before = before
        return view

    def within(self, scope: ScopeV1, before: int,
               source: tuple[str, str] | None = None, *,
               command: tuple[str, str] | None = None,
               spot: Spot | None = None,
               about: tuple[str, str] | None = None) -> StatementForget:
        """A request-local view of what was told before the command (`Reach`).

        A replay can only read a single late Add, ``source``. ``command`` is the Add that
        asks and ``spot`` where it does; without one its kept reading says where. ``about``
        is the one Add whose memories it asks for.
        """
        view = self.for_fixed_plan(before)
        view._command = command
        spots = () if spot is None else (spot,)
        if command is not None and spot is None:
            spots = tuple(Spot(part.ordinal, found.start, found.end)
                          for part in self._request_parts(scope, *command)
                          for found in part.requests)
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                                 session_id=source[0] if source else None,
                                 request_id=source[1] if source else None)
            rows = _evidence_pages(txn, query)
            view._reach = (Reach.of_request(rows, before, command, spots, about)
                           if source is None else Reach.of_late_add(rows, before))
        return view._asking(())

    def carry_awaited(self, scope: ScopeV1, grant: PrincipalGrant, record: ForgetRequestV1,
                      add: tuple[str, str]) -> Outcome | None:
        """Carry out a request on what an Add before it told, which was read after it
        (``store.forget_request.awaited``).

        Every memory of that Add is a candidate, and the votes alone say which are meant: the
        request ended for everything else, so nothing else is asked about again. Nobody is
        there to answer a question. None when the Add told nothing the request can reach.
        """
        said = record.said
        spots = record.in_message(record.asked)
        view = self.within(
            scope, min(said.told_at or record.created_at, record.created_at), about=add,
            command=None if said.evidence is None else said.evidence[:2],
            spot=None if said.evidence is None or not spots else Spot(
                said.evidence[2], min(low for low, _ in spots), max(high for _, high in spots)))
        core, provider, reach = view._core, self._provider, view._reach
        if core is None or provider is None or reach is None:
            raise QuoteMemError("service_unhealthy", "The forget core has no judge")
        overviews = {row.memory_id for row in self._overviews(scope)}
        rows = tuple(row for row in ReachedRows(self._candidate_rows, reach).pool(scope)
                     if row.memory_id not in overviews)
        if not rows:
            return None
        words = asked_words(record)
        naming = any(map(asks_name, words))
        bind = self._writer.bind_content
        return core.settle(
            scope, grant, record.id, Proposal(
                rows=rows, naming=naming,
                all_of=not naming and any(asks_all_of(text, record.whole) for text in words)),
            send=provider_sender(provider, self._judge_binding(), bind, once=True), bind=bind,
            at=At(record.id, record.id))

    def _picked_sentences(
        self, statements: Sequence[str], spans: Sequence[QuoteSpanV1],
        rows: Sequence[CandidateRow], *, picked: Sequence[QuoteSpanV1] = (),
    ) -> PickedSentences:
        """The core's pick over sentences, with the sender this workspace has when it is asked."""
        return self.sentence_pick()(statements, spans, rows, picked=picked)

    def _asking(self, asked: Sequence[AskedWords]) -> StatementForget:
        """The view of these requests of the Add alone: each has its own place in it."""
        if self._reach is None:
            return self
        view = copy(self)
        view._reach = reach = self._reach.asking(lambda spot: any(
            row.asks_at(spot.ordinal, spot.start, spot.end) for row in asked))
        if self._core is not None:
            view._core = self._core.reaching(reach)
        return view

    def _eligible(self, quotes: Sequence[QuoteSpanV1]) -> bool:
        return self._reach is None or self._reach.eligible(quotes)

    def _permits(self, scope: ScopeV1, ids: Set[str], spans: Sequence[QuoteSpanV1]) -> bool:
        """A cascade or edit must stay inside the same boundary as its targets."""
        if self._reach is None:
            return True
        heads = self._heads(scope, sorted(ids))
        return (set(heads) == ids and all(self._eligible(h.quote_spans) for h in heads.values())
                and all(map(self._reach.allows, spans)))

    def permits_plan(self, scope: ScopeV1, plan: MemoryForgetStatementRequestV1, asked: str,
                     affected: Sequence[ForgetStatementAffectedV1]) -> bool:
        loss = self.planned_loss(scope, [t.memory_id for t in plan.targets], plan.spans, [asked])
        return loss is not None and self._permits(
            scope, {*loss, *(row.memory_id for row in affected)}, plan.spans)

    def prepare_direct(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Reserve the service-minted request id of a statement without a read turn."""
        return self._prepare(scope, grant, request, reading=None,
                             reservation=_RequestReservation(
                                 False, None, None, None, request.statement))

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

    def question_choice(
        self, scope: ScopeV1, session: str, request_id: str, text: str,
    ) -> tuple[str, str] | None:
        """Nominate the one revision this Add asked about, never an earlier question."""
        with self._writer.mutex:
            _, entry = self._add_report_entry(scope, request_id)
        if entry is None or entry.question is None or len(entry.question.heads) != 1:
            return None
        if entry.question.session != self._detail_limit(scope, session, ()).session:
            return None
        (mid, revision), = entry.question.heads.items()
        head = self._current_heads(scope).get(mid)
        if head is None or head.sensitivity_classes:
            return None
        if entry.requests:
            # A read request may have an explicit limit. Never override it.
            return None
        # An unsettled reading binds rows by shared words only. Require
        # a direct command naming the distinguishing value of a correction.
        objects = self.command_words(text)
        change = contrast_tail(head.statement)
        if len(objects) != 1 or change is None:
            return None
        current, former = change
        distinct = content_words(former) - content_words(current)
        if not distinct or not distinct <= content_words(objects[0]):
            return None
        return mid, revision

    def _listed_targets(
        self, statement: str, rows: Sequence[_Candidate],
    ) -> set[str]:
        """The user's assignments explicitly included in a forget, regardless of the vote."""
        listing = listed_values(statement)
        if listing is None or (listing.inclusive and ask_clause(statement) != statement):
            return set()
        included: set[str] = set()
        paired: set[str] = set()
        for row in rows:
            if row.other_only:
                continue
            quotes = self._quote_texts(row.quotes)
            if listing.selects(row.statement, quotes):
                included.add(row.memory_id)
            elif listed_pair(listing, row.statement, quotes):
                paired.add(row.memory_id)
        return paired if len(paired) == 1 and not included else included

    def listed_memories(self, scope: ScopeV1, original: str, parsed: str) -> tuple[str, ...]:
        """The memories, current and past, whose every value the request lists: they are what
        was asked for, whatever a pick read. One of the same field with a value that is not in
        the list (`_listed_targets`) is the votes' to decide, and so is every one when a list
        that names no field fits two. What a reader took out of the sentence is the list only
        where nothing follows it there and no value of it stands before: an exception would."""
        request = _listed_request(original, parsed)
        listing = listed_values(request)
        if listing is None:
            return ()
        if request == parsed != original:
            before, found, after = original.partition(parsed)
            if not found or token_seq(after) or any(
                    token_contained(value, before) for value in listing.values):
                return ()
        rows = self._memories(scope, past=True)
        targets = self._listed_targets(request, rows)
        if not listing.label or not targets:
            # When neither surface uses the label's script, only an unambiguous
            # pair can identify the field, just as for a list without a label.
            pair = ValueList("", listing.values)
            labels = {field for row in rows if not row.other_only
                      and (field := pair.selects(row.statement, ()))
                      and (not listing.label or other_script(listing.label, row.statement)
                           and all(other_script(listing.label, q)
                                   for q in self._quote_texts(row.quotes)))}
            if len(labels) == 1:
                listing = ValueList("my " + labels.pop().casefold(), listing.values)
                targets = {row.memory_id for row in rows if not row.other_only
                           and listing.covers(row.statement, ())}
        fields: dict[str, str | None] = {}
        for row in rows:
            quotes = self._quote_texts(row.quotes) if row.memory_id in targets else []
            if row.memory_id in targets and (listing.covers(row.statement, quotes)
                                             or listed_pair(listing, row.statement, quotes)):
                fields[row.memory_id] = listing.selects(row.statement, quotes)
        return tuple(sorted(fields)) if listing.label or len(set(fields.values())) == 1 else ()

    def selected_parts(
        self, scope: ScopeV1, expected: Mapping[str, str], *,
        request: str | None = None, reading: ReadRequest | None = None,
        declined: set[str] | None = None, focus: tuple[str, str, bool] | None = None,
        conflicts: list[list[str]] | None = None, part_context: str | None = None,
        sole: set[str] | None = None, undivided: dict[str, list[str]] | None = None,
        message: str | None = None,
    ) -> tuple[BoundWish | None, int]:
        """Read only the revisions selected by this request, once before publication."""
        if self._provider is None or not expected:
            return None, 0
        send = provider_sender(self._provider, self._judge_binding(), self._writer.bind_content,
                               once=True)
        return selected(self._writer, scope, expected, now=self._clock(), send=send,
                        request=request, reading=reading, declined=declined, focus=focus,
                        conflicts=conflicts, part_context=part_context, sole=sole,
                        undivided=undivided, message=message)

    def _names_person(self, scope: ScopeV1, words: str) -> bool:
        """Whether the words are, or hold, a name some current memory gives a person."""
        for head in self._current_heads(scope).values():
            for entry in given_naming(head.naming):
                if entry.entity_id != USER and (
                        self._kind(entry.entity_id) or "person").casefold() in _BEARERS and (
                        token_contained(entry.name, words) or token_contained(words, entry.name)):
                    return True
        return False

    @staticmethod
    def command_words(request: str) -> tuple[str, ...]:
        """The object a direct command names, for the effect list."""
        from quotemem.forget.parse import command_objects

        return command_objects(request)

    def _active_parts(self, scope: ScopeV1) -> list[dict[str, Any]]:
        """Scan active evidence in this scope for clauses naming a forgotten value."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            rows = [row for row in _evidence_pages(txn, query) if _active_evidence(row)]
        reach = self._reach
        return rows if reach is None else [
            part for row in rows if (part := reach.part(row)) is not None]

    def answer_sources(
        self, scope: ScopeV1, session_id: str, *, request_id: str | None, position: int,
        turn: str | None, region: tuple[int, int] | None,
    ) -> list[QuoteSpanV1] | None:
        """Return the earlier command by its turn and range, before any edit."""
        with self._writer.write_scope():
            if request_id is not None:
                admitted, entry = self._add_report_entry(scope, request_id)
                if entry is None:
                    return None
                return self._opening_spans(scope, session_id, entry, position, admitted)
            if turn is None or region is None:
                return None
            start, end = region
            if start >= end:
                return None
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, session_id=session_id))
            # A tagged turn can be stored after the answer. Its ledger then
            # supplies these same offsets to Add.
            return [QuoteSpanV1(evidence_id=row["object_id"], byte_start=low, byte_end=high)
                    for row in parts if _active_evidence(row) and row["kind"] == _USER_MESSAGE
                    and cast(Mapping[str, str | None], row["source_descriptor"] or {}).get(
                        "forget_turn_binding") == turn
                    and (low := max(start, row["byte_start"])) < (
                        high := min(end, row["byte_end"]))]

    def _opening_spans(
        self, scope: ScopeV1, session_id: str, entry: ForgetAddEntryV1, position: int,
        admitted: str | None = None,
    ) -> list[QuoteSpanV1] | None:
        """Resolve a single stored request, excluding its replacement and siblings."""
        ranges = [(part.ordinal, req) for part in entry.parts for req in part.requests]
        if len(ranges) != len(entry.requests) or not 0 <= position < len(ranges):
            return None
        ordinal, command = ranges[position]
        txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
        rows = _evidence_pages(txn, EvidenceRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id, session_id=session_id,
            request_id=admitted))
        spans = [QuoteSpanV1(evidence_id=row["object_id"], byte_start=low, byte_end=high)
                 for row in rows if _active_evidence(row) and row["kind"] == _USER_MESSAGE
                 and row["ordinal"] == ordinal and add_report_digest(
                     self._writer, scope.scope_id, str(row["request_id"])) == entry.add
                 and (low := max(command.start, row["byte_start"])) < (
                     high := min(command.end, row["byte_end"]))]
        length = sum(q.byte_end - q.byte_start for q in spans)
        if not spans or length != command.end - command.start:
            return None
        return spans

    def replacement_sequence(self, scope: ScopeV1, binding: str) -> int | None:
        """A single fresh tombstone of this plugin request, if there is one."""
        plan = ledger_of(self._writer, self._clock).plan(scope.scope_id, binding)
        if plan is None or plan.request_key is None:
            return None
        sequences = self._verified_sequences(plan, plugin=True)
        return next(iter(sequences)) if len(sequences) == 1 else None

    def replacement_present(
        self, scope: ScopeV1, request: AddRequestV1, old: str,
    ) -> bool:
        """Recheck both sides against the Writer after native Add finishes."""
        support: set[str] = set()
        for part in self._active_parts(scope):
            if any(code_forms(old, piece) for piece in unheld_pieces(part)):
                return False
            if (part["request_id"] == request.request_id and part["role"] == "user"
                    and part["session_id"] == request.session_id and not part["withheld_spans"]
                    and any(message.content == part["text"] for message in request.messages)):
                support.add(part["object_id"])
        if not support:
            return False
        rows = self._memories(scope, past=True)
        if any(code_forms(old, row.statement) for row in rows):
            return False
        return any(row.quotes and _single_code(row.statement)
                   and all(q.evidence_id in support for q in row.quotes)
                   and any(code_forms(row.statement, text)
                           for text in self._quote_texts(row.quotes))
                   for row in self._memories(scope))

    def plugin_replacement(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
    ) -> tuple[str, tuple[str, ...], str] | None:
        """Recover an unhandled correction from the same sealed plugin plan, before apply."""
        from quotemem.forget.parse import issued_request

        ledger = ledger_of(self._writer, self._clock)
        source = ledger.plugin_turn(scope.scope_id, request.plan_binding)
        if source is None:
            return None
        key, turn, read = source
        if restore_statement_resume(
                self._writer, scope, request.plan_binding, user_id=request.user_id,
                client_session_id=request.client_session_id, clock=self._clock) != request:
            return None
        held = self._planned(scope, request.plan_binding)
        if held.words is None or held.words.original is None:
            return None
        statement = self._plan_text(scope, request, held)
        if not statement or self._own_request_spans(scope, request.client_session_id, key, turn):
            return None
        original = self._writer.withheld_seal().open_words(
            scope.scope_id, f"request:{request.plan_binding}", held.words.original)
        reading = issued_request(
            read, key, scope.scope_id, turn.binding, statement,
            WriterStore(self._writer, self._clock).bind_content, original=original)
        if reading is None:
            return None
        quotes = replacement_quotes(reading, _single_code)
        if quotes is None or not (old := _single_code(reading.asked[0].text)):
            return None
        return old, quotes, turn.binding

    @staticmethod
    def _assignment_ranges(
        request: ForgetAddRangeV1, original: str, values: Sequence[str],
    ) -> list[tuple[int, int]]:
        """The exact value occurrences inside this settled request only."""
        if request.end - request.start != len(original.encode("utf-8")):
            return []
        cuts: list[tuple[int, int]] = []
        for value in values:
            spans = StatementForget._value_spans_text(original, value)
            if len(spans) != 1:
                return []
            low, high = spans[0]
            low += request.start
            high += request.start
            if not any(a <= low < high <= b for a, b in request.asked):
                return []
            cuts.append((low, high))
        return cuts

    def _assignment_spans(
        self, scope: ScopeV1, session_id: str, request_id: str | None,
        parts: Sequence[ForgetAddPartV1], original: str, values: Sequence[str],
    ) -> list[QuoteSpanV1]:
        """Withhold selected values in the Add itself before the readback.

        The later Add sweep covers the instruction, but the receipt must
        already see those values gone. A different utterance, even one
        with the same words, cannot supply the requested offsets.
        """
        settled = [(part.ordinal, req) for part in parts for req in part.requests]
        if not request_id or len(settled) != 1:
            return []
        (ordinal, request), = settled
        cuts = self._assignment_ranges(request, original, values)
        if not cuts:
            return []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            sources = [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                session_id=session_id, request_id=request_id))
                if row["kind"] == _USER_MESSAGE and _active_evidence(row)
                and row["ordinal"] == ordinal and row["byte_start"] <= request.start
                and request.end <= row["byte_end"]]
        if len(sources) != 1:
            return []
        source, = sources
        offset = source["byte_start"]
        body = source["text"].encode("utf-8")
        if body[request.start - offset:request.end - offset] != original.encode("utf-8"):
            return []
        return [QuoteSpanV1(evidence_id=source["object_id"], byte_start=low, byte_end=high)
                for low, high in cuts]

    def _request_sources(
        self, scope: ScopeV1, session_id: str, request_id: str,
        parts: Sequence[ForgetAddPartV1], selected: Sequence[AskedWords] | None = None,
    ) -> list[QuoteSpanV1]:
        """The settled requests of this Add, or those that own a write, at their original
        offsets.

        A projection can replace every chosen span. Its source command remains
        part of the same write. Never extend a request into its replacement or
        another message, even if they contain the same words.
        """
        ranges = [(part.ordinal, request.start, request.end)
                  for part in parts for request in part.requests
                  if selected is None or any(row.asks_at(
                      part.ordinal, request.start, request.end) for row in selected)]
        if not ranges:
            return []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                session_id=session_id, request_id=request_id))
            return [QuoteSpanV1(evidence_id=row["object_id"], byte_start=low, byte_end=high)
                    for row in rows if _active_evidence(row) and row["kind"] == _USER_MESSAGE
                    for ordinal, start, end in ranges if row["ordinal"] == ordinal
                    and (low := max(start, row["byte_start"])) < (
                        high := min(end, row["byte_end"]))]

    def _own_request_spans(
        self, scope: ScopeV1, session_id: str, key: str | None,
        turn: ForgetTurnCoordinate, *, request_id: str | None = None,
        issued: ForgetTurnRequestsV1 | None = None, defer_shared: bool = False,
    ) -> list[QuoteSpanV1]:
        """The tagged Add's own request bytes, without a correction they introduce.

        A span-only forget can remove the last memory naming a place. Then
        _unrecorded_spans and the final verdict will see the name in the
        request itself. Withhold it in the plan instead of waiting for the
        Add's later sweep. Require the very same turn, key and settled range.
        """
        writer = self._writer
        record = ledger_of(writer, self._clock).turn(scope.scope_id, turn.binding) or issued
        if record is None or record.context != turn.context:
            return []
        # Add prepares every request before confirming any. Editing a shared
        # message here would invalidate the next plan's evidence. Its final
        # sweep can withhold these requests together.
        if defer_shared and len(record.requests) > 1:
            return []
        reading = next((entry.reading for entry in record.requests
                        if entry.sentence_start == turn.sentence_start
                        and entry.request_key == key), None)
        if key is None or reading is None or not reading.ready:
            return []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                session_id=session_id, request_id=request_id))
            return [QuoteSpanV1(evidence_id=part["object_id"], byte_start=low, byte_end=high)
                    for part in parts if _active_evidence(part) and part["role"] == "user"
                    and cast(Mapping[str, str | None], part["source_descriptor"] or {}).get(
                        "forget_turn_binding") == turn.binding
                    for start, end in record.owned(key)
                    if (low := max(start, part["byte_start"])) < (
                        high := min(end, part["byte_end"]))]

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
            row.quotes, texts, strict=True) if text] for row, texts in zip(rows, grouped_quotes(
                self._writer, (row.quotes for row in rows),
                whole=(scope.scope_kind, scope.scope_id)), strict=True)}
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
        staying = [row for row in current if held and row.memory_id not in taken
                   and row.memory_id not in found]
        left = [(row.memory_id, quote, text) for row, texts in zip(staying, grouped_quotes(
            self._writer, (row.quotes for row in staying),
            whole=(scope.scope_kind, scope.scope_id)), strict=True)
            for quote, text in zip(row.quotes, texts, strict=True)]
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

        sentence_parts: list[QuoteSpanV1] = []
        for key, (entry, fact) in held.items():
            quotes = [(quote, text) for memory_id, quote, text in left
                      if text and keeps(memory_id, text, key, fact)]
            sentence_parts += _held_parts(entry.span, entry.text, [quote for quote, _ in quotes])
            # The sentence tells the fact: of a quote it keeps, the clause telling it goes, not
            # only what stands beside the quote ("，不是陈小雨" of "我的牙医叫陈晓雨，不是陈小雨").
            cut.update((_key(part), part) for quote, text in quotes
                       if _overlaps(quote, [entry.span])
                       for part in _telling_spans(quote, text, forgotten[fact][1]))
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

    def _namesake_plans(
        self, scope: ScopeV1, targets: Set[str],
    ) -> dict[str, ForgetRewordPlanV1 | None]:
        """Namesakes to spare from a whole residual take, and their supported cuts.

        The named bearer must be different, even by the anchors. An uncuttable
        contrast stays on its memory and is reported by the final read-back.
        """
        heads = self._heads(scope, sorted(targets))
        pairs = [(entity, tie[1]) for head in heads.values()
                 if (tie := _head_tie(head)) for entity in _about(head)]
        if not pairs:
            return {}
        words = self._tie_words(scope, sorted(targets))
        current = self._current_heads(scope)
        bearers = _head_bearers(current.values(), include_user=False)
        found: dict[str, ForgetRewordPlanV1 | None] = {}
        for mid, head in current.items():
            if mid in targets:
                continue
            for entity, name in pairs:
                ties = words.get(entity, frozenset())
                if (entity in head.anchors or not bearers.get(
                        name.casefold(), set()).intersection(head.anchors)
                        or not _names_bearer(head.statement, name, ties)):
                    continue
                found[mid] = None
                cut = _name_aside(head.statement, name, ties)
                if cut is None or head.sensitivity_classes:
                    break
                start, end = cut
                kept = head.statement[:start] + head.statement[end:]
                texts = self._quote_texts(head.quote_spans)
                if (_refers(ties, [kept, *texts], name)
                        or not any(_shows(name, text) for text in texts)):
                    break
                found[mid] = ForgetRewordPlanV1(
                    memory_id=mid, base_digest=head.statement_digest, statement=kept,
                    support=[[head.quote_spans[i] for i in group] for group in head.support_groups])
                break
        return found

    def _linked_change(
        self, scope: ScopeV1, request: str, selected: Set[str], rows: Sequence[_Candidate],
        extra: Sequence[QuoteSpanV1], blocked: set[str] | None, partial: Set[str],
    ) -> tuple[_Candidate, Projection, _Candidate] | None:
        """Follow a selected update in either direction, never a shared name alone."""
        nominated = selected or {row.memory_id for row in rows
                                 if any(_overlaps(q, extra) for q in row.quotes)}
        if not nominated or len(nominated) > 2:
            return None
        links = self._witnesses(scope, nominated, later=nominated)
        if len(links) != 1:
            return None
        prior_id, later = next(iter(links.items()))
        if len(later) != 1 or not nominated <= {prior_id, *later}:
            return None
        linked = {r.memory_id: r for r in self._rows(scope, [prior_id, *later])}
        prior, head = linked.get(prior_id), linked.get(next(iter(later)))
        if not prior or not head or prior.other_only or head.other_only:
            return None
        if blocked is not None and prior_id in selected and old_value(request) and (
                _contrasts(head.statement) or contrast_tail(head.statement)):
            blocked.add(head.memory_id)
        if (len(prior.quotes) != 1 or _overlaps(prior.quotes[0], head.quotes)
                or self._former_assignment(scope, head)):
            return None
        source, *texts = self._quote_texts([prior.quotes[0], *head.quotes])
        # Only the prior claim or its cited source can authorize this unit.
        # A vote on the successor by itself is not a vote on its history.
        if prior_id not in selected and not _overlaps(prior.quotes[0], extra):
            return None
        change = linked_projection(prior.statement, source, head.statement, head.quotes, texts)
        if blocked is not None and change:
            blocked.add(head.memory_id)
        # A partial nomination can refer to the old clause. A whole
        # nomination of both claims cannot be reduced to just one of them.
        if (head.memory_id in selected and prior_id in selected
                and head.memory_id not in partial and not old_value(request)):
            return None
        return (head, change, prior) if change else None

    def _beside_wordings(
        self, scope: ScopeV1, taken: Collection[_Candidate], rows: Collection[_Candidate],
    ) -> tuple[list[ForgetRewordV1], list[QuoteSpanV1], int]:
        """How each of ``rows`` reads without the value of a ``taken`` memory it names as no
        longer the case, the clauses of its quote that tell it, and the embedding's calls.

        The forget judge found that these tell a forgotten fact, and no request asked for
        them: each keeps its current value (`linked_projection`)."""
        plans: dict[str, ForgetRewordPlanV1] = {}
        cuts: dict[str, tuple[QuoteSpanV1, ...]] = {}
        current: list[_Candidate] | None = None
        for row in rows:
            if row.other_only or contrast_tail(row.statement) is None:
                continue  # One that only tells an ending has no current value to keep.
            texts = self._quote_texts(row.quotes)
            for prior in taken:
                if len(prior.quotes) != 1 or _overlaps(prior.quotes[0], row.quotes):
                    continue
                source, = self._quote_texts(prior.quotes)
                change = linked_projection(
                    prior.statement, source, row.statement, row.quotes, texts)
                if change is not None:
                    # A separate fact can cite a shorter repeat without appearing in the
                    # pick. Protect it only when extending the cut beyond the clauses that
                    # already tell the old value on their own.
                    if len(change.cuts) > 1 and not any(
                            _overlaps(span, change.cuts)
                            and (told := telling_clauses(source, text)) is not None
                            and len(told[1]) == len(change.cuts)
                            for span, text in zip(row.quotes, texts, strict=True)):
                        if current is None:
                            current = self._all_memories(scope)
                        if any(_overlaps(cut, other.quotes) for other in current
                               if other.memory_id != row.memory_id for cut in change.cuts):
                            continue
                    cuts[row.memory_id] = change.cuts
                    plans[row.memory_id] = ForgetRewordPlanV1(
                        memory_id=row.memory_id, base_digest=statement_digest(row.statement),
                        statement=change.statement, support=[list(change.support)])
                    break
        if not plans:
            return [], [], 0
        found, calls = self._embedded(scope, plans)
        return list(found.values()), [
            span for memory_id in found for span in cuts[memory_id]], calls

    def _ended_change(
        self, scope: ScopeV1, request: str, rows: Sequence[_Candidate],
        selected: Set[str], *, direct: str | None = None,
        extra: Sequence[QuoteSpanV1] = (), blocked: set[str] | None = None,
        partial: Set[str] = frozenset(),
        own: Callable[[str], Sequence[QuoteSpanV1]] | None = None,
    ) -> tuple[_ProjectedCut, _Candidate | None, int] | None:
        """Project a single explicit correction and prove its entire write set.

        The older assertion must have the same subject and predicate. It
        can be a previous revision or a separate head, never both. A
        separate ID is a normal target, not a side effect of the rewording.
        """
        if not request or " — " in request or len(selected) > 2:
            return None
        matches = list(self._ended_matches(request, rows))
        if not matches and not direct and (linked := self._linked_change(
                scope, request, selected, rows, extra, blocked, partial)):
            head, change, old = linked
            return self._admit_ended(scope, request, selected, head, change, old, None,
                                     self._memories(scope, past=True), direct, extra, own)
        if len(matches) != 1:
            return None
        head, change = matches[0]
        contrast = contrast_tail(head.statement)
        value = contrast[1] if contrast else change.value

        def previous(other: _Candidate) -> bool:
            return self._precedes(other, head, change, value)

        # A past row is absent from the current candidate set. The plan
        # must bind it as well, or it will remain readable after the cut.
        all_heads = self._memories(scope, past=True)
        others = [r for r in all_heads if r.memory_id != head.memory_id and previous(r)]
        earlier = self._former_assignment(scope, head)
        if len(others) > 1 or (earlier and (others or not previous(earlier))):
            return None
        prior = others[0] if others else None
        return self._admit_ended(scope, request, selected, head, change, prior, earlier,
                                 all_heads, direct, extra, own)

    def _admit_ended(
        self, scope: ScopeV1, request: str, selected: Set[str], head: _Candidate,
        change: Projection, prior: _Candidate | None, earlier: _Candidate | None,
        all_heads: Sequence[_Candidate], direct: str | None, extra: Sequence[QuoteSpanV1],
        own: Callable[[str], Sequence[QuoteSpanV1]] | None,
    ) -> tuple[_ProjectedCut, _Candidate | None, int] | None:
        """Admit the exact former target and the independently cited current wording."""
        ids = [prior.memory_id] if prior else []
        if (not selected <= {head.memory_id, *ids} or (direct and direct not in ids)
                or any(r.memory_id not in {head.memory_id, *ids} and (
                    token_contained(change.value, r.statement) or r.statement == change.statement)
                    for r in all_heads)):
            return None
        spans = [*change.cuts, *(earlier.quotes if earlier else ())]
        spans.extend(q for q in extra if self._quoted_request(q) and q not in spans)
        if own is not None:
            spans.extend(q for q in own(change.value) if not _overlaps(q, spans))
        # A mention need not have become a memory. Never replace a wider
        # plan by a correction that leaves another readable assertion.
        if self._readable_pairs(
                scope, lambda text: token_contained(change.value, text),
                replacing={head.memory_id, *ids},
                covering=[*spans, *(prior.quotes if prior else ())]):
            return None
        try:
            seed = self._seed(scope, change.claim(request), spans, None)
        except ValueError:
            return None
        proposed, used = self._embedded(scope, {head.memory_id: ForgetRewordPlanV1(
            memory_id=head.memory_id, base_digest=statement_digest(head.statement),
            statement=change.statement, support=[list(change.support)])})
        if not proposed:
            return None
        effects, _, admitted, withheld = self._affected(
            scope, ids, spans, None if prior else seed, words=[request],
            rewordings=list(proposed.values()), own_names=False)
        if (len(admitted) != 1 or admitted[0].statement != change.statement
                or admitted[0].support != (change.support,) or _unavailable(effects)
                or not all(_within(span, withheld) for span in spans)):
            return None
        return _ProjectedCut({head.memory_id: admitted[0]}, spans, seed,
                             effects, withheld, change.value), prior, used

    def memory_edits(
        self, scope: ScopeV1, memory_id: str, told: Sequence[str], selection: Set[str],
    ) -> list[tuple[_Candidate, Projection]]:
        """Offer each independently quoted correction of this particular assertion."""
        rows = self._memories(scope, past=True)
        prior = next((r for r in rows if r.memory_id == memory_id), None)
        if (not prior or prior.other_only or len(prior.quotes) != 1
                or contrast_tail(prior.statement)):
            return []
        source, = self._quote_texts(prior.quotes)
        offers: list[tuple[_Candidate, Projection]] = []
        for head in rows:
            contrast = contrast_tail(head.statement)
            if (not contrast or head.memory_id in selection or head.other_only
                    or _overlaps(prior.quotes[0], head.quotes)):
                continue
            change = linked_projection(prior.statement, source, head.statement, head.quotes,
                                       self._quote_texts(head.quotes))
            if change is None:
                matches = self._ended_matches(prior.statement, [head])
                change = next((cut for _, cut in matches), None)
            if change and (head.memory_id in told or self._precedes(
                    prior, head, change, contrast[1])):
                offers.append((head, change))
        return offers

    def approved_edits(
        self, scope: ScopeV1, memory_id: str, offers: Sequence[tuple[_Candidate, Projection]],
        chosen: Sequence[str], sources: Sequence[QuoteSpanV1],
    ) -> tuple[tuple[ForgetRewordV1, ...], tuple[QuoteSpanV1, ...]]:
        """Protect unchosen citations. Admit checked lines against the whole proposed cut."""
        plans = {row.memory_id: ForgetRewordPlanV1(
            memory_id=row.memory_id, base_digest=statement_digest(row.statement),
            statement=cut.statement, support=[list(cut.support)])
            for row, cut in offers if row.memory_id in chosen}
        kept = [q for row, _ in offers for q in row.quotes]
        spans = [span for span in sources if not _overlaps(span, kept)]
        if not plans:
            return (), tuple(spans)
        spans.extend(q for row, change in offers if row.memory_id in plans for q in change.cuts)
        if len(plans) > MAX_REWORDINGS:
            raise QuoteMemError("budget_exceeded", "Select fewer changes")
        proposed, _ = self._embedded(scope, plans)
        admitted = self._owner.admit_rewordings(
            scope, [memory_id], restating=spans, allowed=frozenset(),
            rewordings=list(proposed.values()))
        if (set(plans) != {row.memory_id for row in admitted}
                or any(row.statement != plans[row.memory_id].statement
                       or [list(group) for group in row.support] != plans[row.memory_id].support
                       for row in admitted)):
            raise QuoteMemError("operation_conflict", "Prepare the rewording again")
        return tuple(admitted), tuple(spans)

    def _preview_cut(
        self, scope: ScopeV1, statement: str, candidates: Sequence[_Candidate],
        planned_ids: Set[str], spans: Sequence[QuoteSpanV1], *,
        whole: bool, phrase: _Phrase | None, asks: bool, pick: ForgetPickV1 | None,
        wordings: Mapping[str, ForgetRewordV1], unqualified: bool, bound: BoundWish | None,
        prior: Sequence[ForgetStatementAffectedV1] = (), literal: bool = False,
    ) -> tuple[_ProjectedCut | _DeclinedCut | None, int]:
        """Preview only a fully grounded cut that preserves earlier choices."""
        if not (unqualified and (not wordings or asks and planned_ids)
                and not old_value(statement)):
            return None, 0
        # An identity vote can be the only answer to a name request.
        # It authorizes no whole take. Require the requested role and
        # a unique name cut in that memory's own words.
        identity = None
        if (pick is not None and not planned_ids and not spans and not wordings
                and not whole and name_only(statement) and pick.roles.count(IDENTITY) == 1):
            identity = candidates[pick.roles.index(IDENTITY)].memory_id
        with using_parts(bound):
            projected = self._projected(
                scope, statement, self._rows(scope, [row.memory_id for row in candidates]),
                planned_ids, spans, whole=whole, phrase=phrase, identity=identity, literal=literal)
            if projected is None:
                return None, 0
            if isinstance(projected, _DeclinedCut):
                return projected, projected.embedded
            proposed, held, seed, used = projected
            preview, _, accepted, withheld = self._affected(
                scope, [], held, seed, words=[statement],
                rewordings=list(proposed.values()), own_names=False)
        omitted = _unavailable(preview)
        if ({w.memory_id for w in accepted} != proposed.keys()
                or any(mid not in proposed or proposed[mid].statement != old.statement
                       for mid, old in wordings.items())):
            return _DeclinedCut(frozenset(proposed) | omitted, used), used
        if any(not _only_identifies(row.statement, seed.statement)
               for row in preview if row.memory_id in omitted):
            # A different way of withholding the same name can cost a
            # co-cited head its support. Keep the earlier admission only
            # when it preserves every edit and loses just the naming.
            if (asks and wordings and wordings.keys() == proposed.keys()
                    and not _unavailable(prior)
                    and planned_ids <= {r.memory_id for r in candidates
                                        if _only_identifies(r.statement, seed.statement)}
                    and all(w.support for w in wordings.values())):
                return None, used
            return _DeclinedCut(frozenset(proposed) | omitted, used), used
        return _ProjectedCut(
            {w.memory_id: w for w in accepted}, held, seed, preview, withheld), used

    def _projected(
        self, scope: ScopeV1, statement: str, rows: Sequence[_Candidate],
        targets: Set[str], spans: Sequence[QuoteSpanV1], *, whole: bool, phrase: _Phrase | None,
        identity: str | None = None, literal: bool = False,
    ) -> (tuple[dict[str, ForgetRewordV1], list[QuoteSpanV1], ForgetSeedV1, int]
          | _DeclinedCut | None):
        """Reserve the remaining source bytes only for a complete, unambiguous cut."""
        if not rows or len(rows) > MAX_REWORDINGS or " — " in statement:
            return None
        plans: dict[str, ForgetRewordPlanV1] = {}
        parts: dict[tuple[str, int, int], QuoteSpanV1] = {}
        claims: set[str] = set()
        colour = asks_colour(statement)
        cuts = quoted_projections(statement, {
            row.memory_id: (row.statement, row.quotes, self._quote_texts(row.quotes))
            for row in rows if len(row.groups) == 1 and exclusion(statement, row.statement) is None
        }, colour=colour, literal=literal)
        for row in rows:
            projection = cuts.get(row.memory_id)
            if projection is None:
                continue
            member = member_removed(row.statement, projection.statement)
            if member and not whole:
                continue
            if row.memory_id not in targets and not (member or colour
                    or projection.role and row.memory_id == identity
                    or shows(statement, projection.value) or _overlaps(projection.removed, spans)):
                continue
            try:
                claims.add(projection.claim(statement))
            except ValueError:
                return None
            parts[_key(projection.removed)] = projection.removed
            plans[row.memory_id] = ForgetRewordPlanV1(
                memory_id=row.memory_id, base_digest=statement_digest(row.statement),
                statement=projection.statement, support=[list(projection.support)])
        if len(claims) != 1 or not parts:
            return None
        # An independent head may have cited the very same quote. Keep
        # its statement, but have the Writer readmit only the trimmed support.
        for row in rows:
            if row.memory_id in plans or len(row.quotes) != 1:
                continue
            same = [cut for mid, cut in cuts.items() if mid in plans
                    and not cut.told_by(row.statement) and _within(cut.removed, row.quotes)
                    and all(_within(piece, row.quotes) for piece in cut.support)]
            if len(same) == 1:
                plans[row.memory_id] = ForgetRewordPlanV1(
                    memory_id=row.memory_id, base_digest=statement_digest(row.statement),
                    statement=row.statement, support=[list(same[0].support)])
        # A duplicate head supplies its own support. Keep the ordinary whole
        # take in that case, including shorter forms in the original quote.
        remaining = {head.statement for mid, head in self._current_heads(scope).items()
                     if mid not in plans}
        if any(plan.statement in remaining for plan in plans.values()):
            return None
        kept = [piece for plan in plans.values() for group in plan.support for piece in group]
        covered = {row.memory_id for row in rows if row.quotes and all(
            _overlaps(q, list(parts.values())) or _within(q, kept) for q in row.quotes)}
        if not targets <= plans.keys() | covered or any(
                not (_overlaps(span, list(parts.values())) or _within(span, kept))
                for span in spans):
            return None
        claim, = claims
        found, used = self._embedded(scope, plans)
        if found.keys() != plans.keys():
            return _DeclinedCut(frozenset(plans), used)
        held = list(parts.values())
        seed = self._seed(scope, claim, held, phrase)
        if seed.statement != claim:
            return _DeclinedCut(frozenset(plans), used)
        return found, held, seed, used

    def _target_wordings(
        self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
        names: Set[tuple[str, str]], sources: Sequence[str], context: Sequence[str],
        sender: Send, *, ties: bool, detail: DetailRequest | None, own_names: bool,
        sentences: bool, still_tells: set[str],
    ) -> tuple[dict[str, ForgetRewordV1], dict[str, list[QuoteSpanV1]], int, int]:
        """How the ``targets`` read without what the forget takes (`_detail_plans`,
        `_reword_plans`, ``names`` the names they give), embedded (`_embedded`), each with the
        sentence parts withheld instead of it; the judge's calls and the embedding's.
        ``sentences``: the forget withholds sentences besides. The prepare and the in-chat
        forget of a name request plan alike (`_name_wordings`)."""
        bundle_parts: dict[str, list[QuoteSpanV1]] = {}
        # A target showing the asked colour or breed of the thing is reworded without it,
        # its other facts and the thing's name kept (`_detail_plans`).
        attributes, calls = self._detail_plans(scope, statement, detail, list(targets),
                                               sender, own_names=own_names, still_tells=still_tells)
        plans, used = self._reword_plans(
            scope, statement, [memory_id for memory_id in targets
                               if memory_id not in attributes],
            names, sources, context, sender, ties=ties,
            exists=self._current_statement_keys(scope),
            detail=detail, still_tells=still_tells)
        calls += used
        located: dict[str, ForgetRewordPlanV1] = {}
        unshown_ids: set[str] = set()
        spelled = self._spelled(scope, names)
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
            if parts:
                # A quote writing the name another way ("Mjke lent me his drill") loses that.
                parts = [*parts, *self._form_spans(row.quotes, [
                    name for _, name in sorted(spelled) if name not in removed])]
            # A memory reworded without its contrast tail loses the contrast its quotes
            # tell too (`_with_contrasts`).
            parts = _with_contrasts(row, parts, texts, sources)
            # Every group of its support must lose a byte, or its present wording, which
            # shows the detail, would stay readable should its rewording fail. A target whose
            # quotes show none of it ("My boss works from the Berlin office." of "The user's
            # boss Henrik works from the Berlin office.") loses none: only its statement
            # shows the detail, and a failed rewording forgets it whole.
            # One that only leaves a person out of a list rests on quotes showing none of them
            # as it did before, whoever the rest of the sentence names ("住了两晚").
            unshown = not parts and (
                member_removed(row.statement, plan.statement) is not None or _unshown(
                    self._quote_texts(row.quotes), removed, self._quote_before(row.quotes)))
            if unshown:
                unshown_ids.add(row.memory_id)
            if plan.statement != row.statement and ((parts and _rewordable(row, parts))
                                                    or unshown):
                # What it leaves out goes from every other readable sentence showing it,
                # as its forget whole would have withheld it there too.
                parts = [*parts, *self._value_token_spans(scope, [
                    value for value in removed if name_norm(value) not in {
                        name_norm(name) for _, name in names}])]
                located[row.memory_id], bundle_parts[row.memory_id] = plan, parts
        # The plan's forgets write its rewordings: one with nothing to withhold needs another
        # target, a sentence or another rewording's parts left to forget, else it goes whole.
        if not sentences and all(memory_id in located for memory_id in targets) and not any(
                bundle_parts[memory_id] for memory_id in located if memory_id not in unshown_ids):
            for memory_id in unshown_ids:
                located.pop(memory_id, None)
                bundle_parts.pop(memory_id, None)
        if ties and names:
            for mid, aside in self._namesake_plans(scope, set(targets)).items():
                if aside is not None and len(located) < MAX_REWORDINGS:
                    located[mid] = aside
        found, embedded = self._embedded(scope, located)
        return found, {memory_id: parts for memory_id, parts in bundle_parts.items()
                       if memory_id in found}, calls, embedded

    def _left_wordings(
        self, scope: ScopeV1, statement: str, rest: Sequence[str], names: Set[tuple[str, str]],
        sources: Sequence[str], context: Sequence[str], sender: Send, *, ties: bool,
        keep: Set[str], detail: DetailRequest | None, own_names: bool,
        quoted: Sequence[QuoteSpanV1], still_tells: set[str],
    ) -> tuple[dict[str, ForgetRewordV1], dict[str, list[QuoteSpanV1]], int, int]:
        """How each of ``rest``, a memory a plan's forgets would leave unreadable or take,
        reads without the forgotten detail (`_detail_plans`, `_reword_plans`; ``keep`` those
        taken for their link alone), embedded (`_embedded`), with the forms of what each leaves
        out in its own quotes (``quoted`` the targets' quotes, which locate them); the judge's
        calls and the embedding's."""
        # One showing the asked colour or breed is reworded without it, as a target is
        # (`_detail_plans`).
        attributes, calls = self._detail_plans(scope, statement, detail, rest, sender,
                                               own_names=own_names, still_tells=still_tells)
        more, used = self._reword_plans(
            scope, statement, [memory_id for memory_id in rest if memory_id not in attributes],
            names, sources, context, sender, ties=ties, keep=keep, detail=detail,
            still_tells=still_tells)
        more = {**more, **attributes}
        rows = {row.memory_id: row for row in self._rows(scope, list(more))}
        forms = {memory_id: [*self._form_spans(rows[memory_id].quotes, self._han_located(
            rows[memory_id].quotes, more[memory_id][1], [statement, *self._quote_texts(quoted)])),
            *(self._detail_token_spans(scope, detail, more[memory_id][1])
              if memory_id in attributes else ())]
            for memory_id in more if memory_id in rows}
        # One whose quotes show none of a Latin name or value it leaves out is reworded only
        # when they show it in no other form either (`_latin_unshown`), as a target is
        # (`_target_wordings`): a Han clause after a Latin name may give it ("是饼干的意思"
        # of Biscuit), so the memory is taken whole, its quotes with it, whatever the judge
        # called it.
        more = {memory_id: (plan, removed) for memory_id, (plan, removed) in more.items()
                if memory_id in attributes or memory_id not in rows or forms[memory_id]
                or plan.statement == rows[memory_id].statement or _latin_unshown(
                    self._quote_texts(rows[memory_id].quotes), removed)}
        found, embedded = self._embedded(
            scope, {memory_id: plan for memory_id, (plan, _) in more.items()})
        return found, {memory_id: spans for memory_id, spans in forms.items()
                       if memory_id in found}, calls + used, embedded

    def _joint_subject(self, head: MemorySnapshotV2, name: str) -> str | None:
        """Keep a plural predicate intact when it cannot be said of one subject.

        Require two distinct named people in both the head and its own quote.
        Only the bare name can be replaced. No title, role or other mention
        of that person may survive the substitution.
        """
        if head.sensitivity_classes or len(head.quote_spans) != 1:
            return None
        subjects = _joint_pair(head.statement)
        if subjects is None or name not in subjects:
            return None
        first, second = subjects
        pair = [{entry.entity_id for entry in given_naming(head.naming)
                 if entry.name == word and entry.entity_id != USER} for word in (first, second)]
        if any(len(ids) != 1 for ids in pair) or pair[0] == pair[1] or not all(
                self._person(entity) for ids in pair for entity in ids):
            return None
        quote, = self._quote_texts(head.quote_spans)
        if any(len(written_form(word, text)) != 1 for word in (first, second)
               for text in (head.statement, quote)):
            return None
        return said_neutrally(head.statement, [name])

    def _coordinated_plans(
        self, scope: ScopeV1, statement: str, names: Set[tuple[str, str]],
        holders: Sequence[str], *, limit: int = MAX_REWORDINGS,
        beside: Mapping[str, frozenset[str]] = MappingProxyType({}),
    ) -> dict[str, ForgetRewordPlanV1]:
        """Propose remainders for holders of the single name the request shows: the asked
        entity's, or the one a memory of ``beside`` (`_shared`) shows."""
        asked = [(entity, name) for entity, name in names if shows(statement, name)]
        plans: dict[str, ForgetRewordPlanV1] = {}
        for memory_id, snapshot in self._heads(scope, holders).items():
            shown = beside.get(memory_id) or {
                name for entity, name in asked if entity in snapshot.anchors}
            if snapshot.erased or len(shown) != 1 or not (beside or len(asked) == 1):
                continue
            name, = shown
            remainder = coordinated_remainder(snapshot.statement, name)
            text = (remainder.statement if remainder else
                    self._joint_subject(snapshot, name) if memory_id in beside else None)
            if text is None:
                continue
            plans[memory_id] = ForgetRewordPlanV1(
                memory_id=memory_id, base_digest=snapshot.statement_digest,
                statement=text, tie=None if remainder else NEUTRAL)
            if len(plans) == limit:
                break
        return plans

    def _reword_plans(
        self, scope: ScopeV1, statement: str, memory_ids: Sequence[str],
        names: Set[tuple[str, str]], sources: Sequence[str], context: Sequence[str],
        sender: Send, *, ties: bool, still_tells: set[str], keep: Set[str] = frozenset(),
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
        longer holds, is not asked (`_tails_only`), nor one that loses only the person asked
        of those it lists (`member_removed`): what it says of the others is not the request's.
        That last rewording is the only one a memory with a sensitivity class may have.
        Whether the plan's forgets let it be written is the store's to tell
        (``ForgetOwner.admit_rewordings``)."""
        heads = self._heads(scope, [*memory_ids, *context])
        current = self._current_statement_keys(scope)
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
        spelled = self._spelled(scope, names)
        # The quotes of each current memory showing a forgotten name that does not only name
        # someone (the existence rule below).
        current_heads = self._current_heads(scope)
        quoted = {memory_id: snapshot.quote_spans for memory_id, snapshot in
                  current_heads.items() if any(shows(snapshot.statement, name) for _, name in names)
                  and (not naming_only(snapshot) or any(
                      entity == snapshot.entity_id and entity in tied and reworded_statement(
                          snapshot.statement, names={name: tied[entity]}, values=())
                      for entity, name in names))}
        # What another bearer of the name's memories say tells nothing of this one ("Max is the
        # user's coworker, not the user's cat." beside the cat Max).
        rivals = self._rivals(scope, names)
        told = [snapshot.statement for snapshot in current_heads.values()
                if not {snapshot.entity_id, *snapshot.about_entity_ids} & rivals]
        # A request for an old value names its kind ("PIN" of "my old locker PIN"): a name of
        # the kind is no forgotten value of a memory stating the value that holds now.
        kind = old_value(statement)
        plans: dict[str, tuple[ForgetRewordPlanV1, tuple[str, ...]]] = {}
        # The memories that lose only contrast tails (`_tails_only`) or the person asked.
        tails_only: set[str] = set()
        asked_people = _people_asked([statement])
        listing = listed_values(statement)
        for memory_id in dict.fromkeys(memory_ids):
            snapshot = heads.get(memory_id)
            if snapshot is None or snapshot.erased or len(plans) >= MAX_REWORDINGS:
                continue
            text = snapshot.statement
            # A contrast-only rewrite would keep an explicitly requested value.
            if listing and listing.selects(text, self._quote_texts(snapshot.quote_spans)):
                continue
            # The forgotten names it shows of an entity it is about, or gives the name for.
            about = {*snapshot.anchors, *(entry.entity_id for entry in given_naming(snapshot.naming)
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
            # Of a request to forget a name, a spelling an Add held someone apart under, whom no
            # tie stands for, reads "someone" (`said_neutrally`): "Someone lent the user his
            # drill." of "Mjke lent the user his drill." after "forget Mike's name".
            neutral = [name for name, entity in own.items()
                       if ties and (entity, name) in spelled and entity not in tied]
            said = said_neutrally(text, neutral) if neutral else text
            if said is None:
                continue
            contrasted = contrasted_values(text, [source for source in whole_sources
                                                  if source != text])
            # A request for the name of a place or organisation asks the one of that kind
            # a target shows, annotated or not ("忘掉我女儿学校的名字"): its kind stays.
            kinded = asked_values(text, statement) if ties and memory_id in exists_ids else []
            placed = asked_values(text, statement) if places and not ties and (
                memory_id in exists_ids) else []
            values = list(dict.fromkeys([
                *(name for name, entity in own.items()
                  if entity not in tied and name not in neutral),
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
            if snapshot.sensitivity_classes and not asked_people:
                continue
            if not given and not values and said == text:
                # Kept as it is only when it shares no word with what is forgotten: a later
                # memory taken for its link alone ("The user joined Fabrikam last week.").
                if memory_id in keep and not snapshot.sensitivity_classes and not any(
                        support_words(text) & support_words(source) - _SHARED_LIGHT
                        for source in sources if source != text):
                    plans[memory_id] = (ForgetRewordPlanV1(
                        memory_id=memory_id, base_digest=snapshot.statement_digest,
                        statement=text), ())
                continue
            found = reworded_statement(said, names=given, values=values, kinded=kinded,
                                       apposed=given_request(statement) is not None) if (
                given or values) else (said, None)
            # A later predicate can have its own citation. Keep its original
            # bearer and evidence, and still require the judge and Writer.
            if (found is None and not given and len(values) == 1 and values[0] in own
                    and said == text and len(snapshot.quote_spans) == 1):
                found = quoted_apposition(
                    statement, text, values[0], self._quote_texts(snapshot.quote_spans)[0])
            if (found is None and not ties and len(values) == 1 and values[0] in own
                    and (name_norm(values[0]) in asked_people or statement == values[0])
                    and (joint := self._joint_subject(snapshot, values[0]))):
                found = joint, NEUTRAL
            if found is not None and neutral and found[1] is None:
                # "Someone" stands for the one it leaves out, as a tie would.
                found = found[0], NEUTRAL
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
            # has a cat and a dog." beside "The user's dog is named 豆豆."), or when another
            # memory showing the name quotes only its words: taken whole, it would take that
            # one's quotes with it ("My brother John is a chef." of the naming and of the chef).
            if found is None and existence is not None and exists is not None and (not any(
                    shows(other, tie.rpartition("'s ")[2])
                    for other in (*told, *(plan.statement for plan, _ in plans.values()))
                    if other != text) or any(
                    other != memory_id and spans and all(any(
                        span.evidence_id == mine.evidence_id and mine.byte_start <= span.byte_start
                        and span.byte_end <= mine.byte_end for mine in snapshot.quote_spans)
                        for span in spans) for other, spans in quoted.items())):
                # Its tie's words are what it keeps, not what the request forgets.
                found = existence, f"the user's {tie}"
            if found is not None and found[1] is not None and self._tie_refuted(snapshot, given):
                found = None
            # A title already in the quote needs no substitution. Keep
            # the subject in the support check, even when the remaining
            # words alone do not identify the language of the predicate.
            if (found and found[1] and len(given) == 1 and not values and
                    (name := next(iter(given))) and _han(name)
                    and text.replace(f" {name} ", " ", 1) == found[0]
                    and name_norm(text.partition(name)[0]) == name_norm(found[1])
                    and len(snapshot.quote_spans) == 1
                    and (role := subject_ties(found[1]))
                    and role == subject_ties(self._quote_texts(snapshot.quote_spans)[0])):
                found = found[0], None
            # A wording another current memory states already adds nothing: the memory goes
            # as before ("Last month I moved to Hangzhou." beside the move).
            if found is not None and found[0].casefold() != text.casefold() and (
                    found[0].casefold() in current):
                found = None
            # A rewording that only leaves the person asked out of those a statement lists.
            exact = found is not None and asked_people and name_norm(
                member_removed(text, found[0]) or "") in asked_people
            if snapshot.sensitivity_classes and not exact:
                found = None  # a classed memory is reworded by no other rule
            if found is not None and not given and (exact or _tails_only(values, replaced_values(
                    text, [source for source in whole_sources if source != text],
                    departures=False))):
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
        asked = {mid: plan for mid, (plan, _) in plans.items()
                 if plan.statement != heads[mid].statement and mid not in tails_only}
        cleared, calls = _checked_wordings(statement, asked, sender, still_tells)
        return {mid: plan for mid, plan in plans.items()
                if mid not in asked or mid in cleared}, calls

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

    def _single_field(
        self, scope: ScopeV1, statement: str, row: _Candidate,
        spans: Sequence[QuoteSpanV1] | None = None,
    ) -> bool:
        """A correction of one field, optionally covered entirely by a span plan."""
        if row.other_only or len(row.quotes) != 1 or not contrast_tail(row.statement):
            return False
        previous = self._former_assignment(scope, row)
        if previous is None:
            return False
        quotes = (*previous.quotes, *row.quotes)
        if spans is not None and not all(_within(q, spans) for q in quotes):
            return False
        source, revised = self._quote_texts(quotes)
        return corrected_field(statement, previous.statement, row.statement, row.keywords,
                               source, revised)

    def _detail_plans(
        self, scope: ScopeV1, statement: str, detail: DetailRequest | None,
        memory_ids: Sequence[str], sender: Send, *, still_tells: set[str], own_names: bool = False,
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
        current = self._current_statement_keys(scope)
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
        cleared, calls = _checked_wordings(
            statement, {mid: plan for mid, (plan, _) in plans.items()}, sender, still_tells,
            rewordings=False)
        return {mid: plan for mid, plan in plans.items() if mid in cleared}, calls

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
        parts = self._active_parts(scope)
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
                entities = {entry.entity_id for entry in given_naming(snapshot.naming)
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
        substitutions: dict[str, tuple[tuple[int, int, str], ...]] = {}
        borne: dict[str, list[str]] | None = None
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
            # Recover the exact deletion from the original head on a cold confirmation too.
            if head is not None and plan.support and plan.statement != head.statement:
                if borne is None:
                    borne = _readable_names(self._current_heads(scope))
                for name in (n for entity in head.anchors if entity != USER
                             for n in borne.get(entity, ())):
                    cut = _name_aside(head.statement, name, TIES)
                    if cut and plan.statement == head.statement[:cut[0]] + head.statement[cut[1]:]:
                        substitutions[memory_id] = deletion(*cut)
                        break
            found[memory_id] = ForgetRewordV1(
                memory_id=memory_id, base_digest=plan.base_digest, statement=plan.statement,
                embedding=vector, embedding_space=space, tie=plan.tie,
                support=tuple(tuple(group) for group in plan.support),
                keywords=tuple(plan.keywords), substitution=substitutions.get(memory_id))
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

    def _shared(self, scope: ScopeV1, memory_ids: Sequence[str],
                person: _AskedPerson) -> dict[str, frozenset[str]]:
        """Of ``memory_ids``, the memories about someone else than the ``person`` asked too,
        each with the names of that person it shows: one listing them beside others
        (`listed_names`), or one whose own subject is not they and that anchors, or gives a
        name for, another person. What such a memory says of the others is not asked: it is
        reworded without the one asked or hidden, never taken. One about a place or a firm
        beside them alone is theirs."""
        found: dict[str, frozenset[str]] = {}
        if not (person.names or person.digests or person.bearers):
            return found
        for memory_id, head in self._heads(scope, memory_ids).items():
            given = {(entry.entity_id, entry.name) for entry in given_naming(head.naming)}
            lists = listed_names(head.statement)
            named = {name for names in lists for name in names} | {name for _, name in given}
            # An anchor alone makes no memory theirs: an Add may anchor the wrong person, and
            # one that shows no name asked leaves nothing of it readable.
            asked = {name for name in named if shows(head.statement, name)
                     and self._asks_for(person, name)} or {
                         name for name in person.names if shows(head.statement, name)}
            if not asked and not person.names:
                asked = {name for entity, name in given if entity in person.bearers
                         and _han(name) and not whole_referent(name)
                         and shows(head.statement, name)}
            if not asked:
                continue
            own = person.bearers | {entity for entity, name in given if name in asked}
            others = {head.entity_id, *head.about_entity_ids, *(entity for entity, _ in given)
                      } - own - {USER, ""}
            listed = any(asked & set(names) and set(names) - asked for names in lists)
            told = own & {*head.about_entity_ids, *(entity for entity, _ in given)}
            if listed or head.entity_id not in own and told and any(
                    self._person(entity) for entity in others):
                found[memory_id] = frozenset(asked)
        return found

    def _asks_for(self, person: _AskedPerson, name: str) -> bool:
        """Whether the request asks for someone by ``name``, by its words or its digests."""
        return name_norm(name) in person.names or bool(person.digests) and (
            self._writer.bind_content(ASKED_VALUE_PURPOSE, value_key(name)) in person.digests)

    def _name_parts(self, row: _Candidate, names: Set[str]) -> list[QuoteSpanV1]:
        """What hides ``row``: where its quotes show ``names``, each quote that shows none
        whole, so every group of its support loses a byte."""
        parts = self._form_spans(row.quotes, sorted(names))
        return [*parts, *(quote for quote in row.quotes if not _overlaps(quote, parts))]

    def _names(self, scope: ScopeV1, memory_ids: Sequence[str], *,
               ties: bool = False, aliases: bool = False, every: bool = False,
               person: _AskedPerson | None = None) -> frozenset[tuple[str, str]]:
        """The ``(entity_id, name)`` pairs the heads of ``memory_ids`` give (their naming
        annotations), read before they are forgotten: what no memory about that entity may
        show once the forget took them; with ``ties``, also the name a head ties to
        someone or something of the user's by any description, a tie word or a role
        (`tied_name`: "Tom" of "Tom is the user's younger brother.", "Priya" of "Priya is
        the user's manager."), for the entity it is about, or else for the one entity a
        naming memory gives that name. A name of the user, or of no known entity, gives
        none: which memories are about it cannot be told. A ``descriptive`` name gives
        none either: it is the phrase the statements describe someone by ("the user's
        neighbor"), no name a forget takes (``core/entities.StoredNameKind``). With
        ``aliases`` (a request for a nickname), only another name a head gives someone
        counts ("安安" of "林可欣 is also known as 安安."; an alias naming annotation), never the
        name itself. With ``every`` (a request for the name), every name the scope's
        memories give an entity a head names counts too: a name request whose pick is
        "Rowan's nickname is Ollie." forgets "Rowan" with "Ollie". A head about
        someone else too gives only the name of the ``person`` asked (`_shared`): the others'
        names stay theirs, whatever becomes of it."""
        found: set[tuple[str, str]] = set()
        if aliases:
            for snapshot in self._heads(scope, memory_ids).values():
                found |= _aliases(snapshot)
            return frozenset(found)
        bearers: dict[str, set[str]] | None = None
        shared = {} if person is None else self._shared(scope, memory_ids, person)
        for memory_id, snapshot in self._heads(scope, memory_ids).items():
            asked = shared.get(memory_id)
            found |= {(entry.entity_id, entry.name) for entry in given_naming(snapshot.naming)
                      if entry.entity_id != USER and (asked is None or entry.name in asked)}
            tie = _head_tie(snapshot) if ties else None
            if tie is None:
                continue
            about = _about(snapshot)
            if not about:
                if bearers is None:
                    heads = self._heads(scope, [row.memory_id for row in self._memories(scope)])
                    bearers = _head_bearers(heads.values(), include_user=False)
                about = bearers.get(tie[1].casefold(), set[str]())
                about = about if len(about) == 1 else set[str]()
            found |= {(entity, tie[1]) for entity in about}
        if every and found:
            named = {entity for entity, _ in found}
            for head in self._heads(scope, [row.memory_id for row in self._memories(
                    scope)]).values():
                found |= {(entry.entity_id, entry.name) for entry in given_naming(head.naming)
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
            found |= {(entry.entity_id, entry.name) for entry in given_naming(snapshot.naming)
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

    def _inline_role(self, head: MemorySnapshotV2, name: str, *,
                     label: bool = False) -> str | None:
        """An inline naming must introduce the same subject in the statement and quote."""
        parts = written_form(name, head.statement)
        if (len(parts) != 1 or head.sensitivity_classes
                or (not label and len(head.quote_spans) != 1)):
            return None
        prefix = head.statement[:parts[0][0]].rstrip()
        subject, end = _subject_split(prefix)
        if not subject or not subject[1] or end != len(prefix) or not _fact_view(prefix).owned:
            return None
        role = subject[1][-1]
        if len(subject[1]) != 1 and (not label or subject_ties(prefix) != subject_ties(role)):
            return None
        openings = [text[:start] for text in self._quote_texts(head.quote_spans)
                    for start, _ in written_form(name, text)]
        if len(openings) != 1:
            return None
        opening, = openings
        # A verbatim user role can label an option even if the matcher
        # has no relationship for it. It cannot authorize a removal.
        if label and name_norm(opening) == name_norm("my " + role):
            return role
        if subject_ties(role) and direct_user_tie(opening) == subject_ties(role):
            return role
        return None

    def _referent_namers(self, scope: ScopeV1, statements: Sequence[str], *,
                         grounded_name: str | None = None,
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
            if bare is None and not nick and grounded_name == statement:
                bare = NameRequest(frozenset(), grounded_name)
            requests += [(request, nick) for request in (
                name_request(statement, nickname=nick) or (() if bare is None else (bare,)))]
        if not requests:
            return [], frozenset(), False, {}
        rows = self._memories(scope)
        heads = self._heads(scope, [row.memory_id for row in rows])
        named_by = _head_bearers(heads.values(), include_user=False)
        revisions = {row.memory_id: row.revision_id for row in rows}
        for entries in self._owned_names(scope, heads, revisions).values():
            for entity, name, _ in entries:
                if entity != USER:
                    named_by.setdefault(name.casefold(), set()).add(entity)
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
                if snapshot is None:
                    continue
                tie = _head_naming(snapshot)
                name = tie[1] if tie else naming_value(row.statement)
                if not name and not nick and request.ties and len(snapshot.naming) == 1:
                    # A single naming can share its head with a job. Only
                    # the explicit subject of both texts may supply the role.
                    entry, = snapshot.naming
                    if (entry.name_kind == NAME and set(snapshot.anchors) - {USER}
                            == {entry.entity_id} and (role_word := self._inline_role(
                                snapshot, entry.name))):
                        name = entry.name
                        tie = subject_ties(role_word), name
                if not name:
                    continue
                folded = name.casefold()
                if (tie is None and len(named_by.get(folded, ())) > 1
                        and naming_only(snapshot) and len(row.quotes) == 1):
                    # A naming clause without a possessive can still specify
                    # which namesake. The same role must lead its own quote.
                    text, = self._quote_texts(row.quotes)
                    role = subject_ties(row.statement)
                    if (role and role == subject_ties(text) and text.endswith(name)
                            and (subject_ties(text[:1]) or subject_ties(text.split()[0])) == role):
                        tie = role, name
                if tie is None or not tie[0] & request.ties:
                    continue
                about = sorted(_about(snapshot)) or sorted(named_by.get(folded, ()))
                key = about[0] if len(about) == 1 else f"name:{folded}"
                referents.setdefault(key, []).append((row, tie[1]))
            if request.given is not None:
                # A titled name asked is the name stored without its title too ("Mr. Neill"
                # of a neighbor named "Neill"), as `_whole_of` reads it.
                # An apostrophe is the same typed straight or curly inside a name.
                asked = {name.casefold().replace("\u2019", "'")
                         for name in (request.given, without_title(request.given))}
                referents = {key: found for key, found in referents.items() if any(
                    name.casefold().replace("\u2019", "'") in asked for _, name in found)}
                bearers = {entity for name, entities in named_by.items()
                           if name.replace("\u2019", "'") in asked for entity in entities}
                if not referents and len(bearers) == 1:
                    referents = {next(iter(bearers)): []}
            if len(referents) > 1:
                # One an ``agent`` Add held apart from another referent, by the link it recorded,
                # is no second referent ("The user's cat is named Maxx." kept apart from the cat
                # Max): its spelling goes with the other's name (`_held_spellings`).
                held = self._held_apart(scope, set(referents))
                referents = {key: found for key, found in referents.items()
                             if key not in held or not held[key][0] & set(referents)}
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
                    entry.name for entry in given_naming(snapshot.naming) if entry.entity_id == key]
                if given_names and (key not in within or all(
                        _inside(span, within[key]) for span in row.quotes)):
                    taken.setdefault(row.memory_id, row)
                    pairs.update((key, name) for name in given_names)
            if request.given is not None and not nick:
                # A title asked with the name goes with it ("Mr." of "Mr. Neill" for a neighbor
                # named "Neill"), as the name rules read the name asked.
                pairs.add((key, request.given))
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
                part = original_evidence(writer, evidence_id)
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
                and _states_current_home(row.statement) for span in row.quotes]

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
            _, pattern = _old_kind(plain)
            if pattern is not None:
                found |= {memory_id for memory_id, row in targets.items()
                          if memory_id not in past and memory_id not in old_ids
                          and pattern.search(row.statement)}
        return found

    @staticmethod
    def _choice(row: _Candidate) -> str:
        """Name a possession by its subject alone, never by the stored value."""
        owner = _OWNER.match(row.statement)
        subject, end = _subject_split(row.statement, possession=True)
        if not owner or not subject or not _fact_view(row.statement).owned:
            return ""
        return "my " + row.statement[owner.end():end]

    def _choice_labels(self, rows: Sequence[_Candidate]) -> list[str]:
        """Give each masked address a selectable subject.

        If one subject describes both accounts, distinguish the unqualified
        entry in the question itself. The generic words alone still select
        neither, even on a new request or after the candidates change.
        """
        labels = [self._choice(row) for row in rows]
        if (len(labels) == 2 and all(labels) and len(set(labels)) == 2
                and all(MARKS["email"] in row.statement for row in rows)):
            for i, label in enumerate(labels):
                if labels[1 - i].endswith(" " + label.removeprefix("my ")):
                    labels[i] = label + " (unlabeled)"
        return labels

    def _bearer_labels(self, scope: ScopeV1, rows: Sequence[_Candidate],
                       name: str) -> list[str]:
        """Give two namesakes their own quoted roles, once per bearer."""
        labels: dict[str, set[str]] = {}
        current = self._current_heads(scope)
        for row in rows:
            head = current.get(row.memory_id)
            if head is None or head.sensitivity_classes:
                return []
            people = set(head.anchors) - {USER}
            if len(people) != 1:
                return []
            person, = people
            if not any(entry.entity_id == person and name_norm(entry.name) == name_norm(name)
                       for entry in given_naming(head.naming)):
                return []
            roles = labels.setdefault(person, set())
            tie = _head_tie(head)
            if tie and name_norm(tie[1]) == name_norm(name):
                role = tie[0]
                if len(token_seq(role)) == 1 and subject_ties(role) and any(
                        subject_ties(text) == subject_ties(role)
                        for text in self._quote_texts(row.quotes)):
                    roles.add("my " + role)
            elif inline := self._inline_role(head, name, label=True):
                roles.add("my " + inline)
        if len(labels) != 2 or any(len(roles) != 1 for roles in labels.values()):
            return []
        return sorted({role for roles in labels.values() for role in roles})

    def choices(self, scope: ScopeV1, statement: str) -> list[str]:
        """Recheck readability before naming either possible subject."""
        rows, _ = self._alternatives(scope, statement, None)
        if len(rows) < 2:
            return []
        name = _bare_bearer(statement)
        if name:
            matches = self._bearer_labels(scope, rows, name)
            return matches if len(matches) == 2 else []
        if len(rows) != 2:
            return []
        current = {row.memory_id for row in self._memories(scope)}
        labels = self._choice_labels([row for row in rows if row.memory_id in current])
        return sorted(labels) if all(labels) and len(set(labels)) == 2 else []

    def ended_choices(self, scope: ScopeV1, text: str) -> tuple[str, ...]:
        """A translated replacement may name the value only in its quoted source."""
        heads = self._current_heads(scope)
        return tuple(row.memory_id for row, _ in self._ended_matches(text, self._memories(scope))
                     if row.memory_id in heads and not heads[row.memory_id].sensitivity_classes)

    def choice_limits(self, scope: ScopeV1, text: str, effects: Sequence[Effect]) -> set[str]:
        """Which rows require explicit authorization for their whole contents?"""
        objects = self.command_words(text) or (text,)
        more = {e.memory_id for e in effects if _contrasts(e.now)
                or not any(token_contained(w, e.now) for w in objects)}
        remaining = [e for e in effects if e.memory_id not in more]
        if remaining:
            failed = self.unasked_effects(scope, text, remaining, objects=objects)
            more.update(failed if failed is not None else (e.memory_id for e in remaining))
        return more

    def _choice_edit(
        self, scope: ScopeV1, text: str, memory_id: str, revision_id: str,
    ) -> tuple[_ProjectedCut, _Candidate | None] | None:
        """Only a full admission of this exact revision supplies a partial option."""
        rows = self._memories(scope)
        row = next((r for r in rows if r.memory_id == memory_id), None)
        if row is None or row.revision_id != revision_id:
            return None
        result = self._ended_change(scope, text, rows, {memory_id})
        if result is not None:
            cut, prior, _ = result
            return (cut, prior) if set(cut.wordings) == {memory_id} else None

        # A literal detail must be removable once from both the person's
        # words and the current statement, leaving a supported predicate.
        objects = self.command_words(text)
        if (len(objects) != 1 or contrast_tail(row.statement)
                or self._names_person(scope, objects[0])):
            return None
        value, = objects
        preview, _ = self._preview_cut(
            scope, value, [row], {memory_id}, [], whole=False, phrase=None, asks=False,
            pick=None, wordings={}, unqualified=True, bound=None, literal=True)
        if (not isinstance(preview, _ProjectedCut) or set(preview.wordings) != {memory_id}
                or _unavailable(preview.affected) or tuple(preview.spans) != preview.withheld
                or token_contained(value, preview.wordings[memory_id].statement)):
            return None
        return preview, None

    def choice_cut(
        self, scope: ScopeV1, text: str, memory_id: str, revision_id: str,
    ) -> tuple[str, tuple[str, str] | None] | None:
        """Bind the retained text and any older independent assertion it replaces."""
        result = self._choice_edit(scope, text, memory_id, revision_id)
        if not result:
            return None
        edit, prior = result
        earlier = (prior.memory_id, prior.revision_id) if prior else None
        return edit.wordings[memory_id].statement, earlier

    def prepare_choice_cut(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        memory_id: str, revision_id: str, retained: str, *,
        commands: Sequence[QuoteSpanV1] = (),
    ) -> MemoryForgetStatementPreparedV1:
        """A partial choice cannot fall back to a whole take or change its promise."""
        return self._prepare_quoted_choice(
            scope, grant, request, memory_id, revision_id, retained=retained, commands=commands)

    def choice_named(self, scope: ScopeV1, statement: str, *, limit: int = 5) -> dict[str, str]:
        """By memory, the person a memory bound to nobody is offered with (`choice_ids`)."""
        named: dict[str, str] = {}
        if not (spelling_target(statement) or detail_request(statement) is not None):
            self._bearer_choice_ids(scope, statement, limit=limit, named=named)
        return named

    def stored_readings(self, scope: ScopeV1, statements: Sequence[str], message: str,
                        taken: Sequence[str], told: str = "") -> Stored:
        """What the readers of the statement route say of one request, as ids for the core's
        rules (``forget.rules``, rules 6 and 7). They are called as the prepare calls them.

        `_alternatives`: the separate things of the person the words do not tell apart, and
        what stands beside or followed the one they do name. For a request for old values of
        the person's alone: which of the picked rows hold now (`_standing`). Where the message
        tells what followed, as its reading ``told`` or by itself (`_told_instead`), only those
        that state it. Never one of which it says that it is the old one: by its value, or by
        what it says is over (`over`).
        """
        asked = [direct_object(words) or words for words in statements or (message,)]
        plain = not tells_new(message)
        previous, successors = self._alternatives(scope, asked[0], None) if (
            plain and len(asked) == 1) else ([], [])
        standing, hidden = frozenset[str](), set[str]()
        kinds = [kind for one in asked if (kind := old_value(one, roles=True)) is not None]
        if len(kinds) == len(asked) and not previous:
            wanted = set(taken)
            rows = self._memories(scope)
            instead = _new_told(told) or _told_instead(message, kinds)
            old = " ".join((*kinds, *(message[low:high] for low, high in over(message))))
            standing = self._standing(scope, [
                row for row in rows if row.memory_id in wanted
                and not _states_no_more(row.statement, old) and (
                    not instead or _states_no_more(row.statement, instead))],
                self._replaced(scope, rows), said=message)
            # The line of a sensitive memory shows the asking words, so it would call the
            # current value the old one: that memory is never offered.
            hidden = {memory_id for memory_id, head in self._heads(scope, sorted(standing)).items()
                      if head.sensitivity_classes}
        return Stored(
            alike=(tuple(row.memory_id for row in previous),) if len(previous) > 1 else (),
            followers=(*(row.memory_id for row in successors), *sorted(hidden)),
            standing=tuple(sorted(standing - hidden)),
            old=tuple(asked) if len(kinds) == len(asked) else (),
            meant=self._meant_by_tie(scope, statements or (message,)))

    def _meant_by_tie(self, scope: ScopeV1, statements: Sequence[str]) -> tuple[str, ...]:
        """Whom a request that misspells a stored name means by the tie it says: the one bearer
        of that tie, when no stored name stands in the request as it is written."""
        heads = self._current_heads(scope)
        names = [name for who, group in _readable_names(heads).items() if who != USER
                 for name in group]
        if any(token_contained(name, text) for name in names for text in statements) or not any(
                misspelt_in(text, name) for name in names for text in statements):
            return ()
        tied = [who for who, words in sorted(self._tie_words(scope, list(heads)).items())
                if who != USER and any(
                    token_contained(word, text) for word in words for text in statements)]
        return tuple(tied) if len(tied) == 1 else ()

    def exact_ids(self, scope: ScopeV1, statement: str) -> tuple[str, ...]:
        """The current memories whose statement is the request's own words: such a request
        names them, so no search or judge decides what it is about."""
        try:
            asked = canonical_statement(statement)
        except ValueError:
            return ()
        return tuple(sorted(mid for mid, head in self._current_heads(scope).items()
                            if head.statement == asked))

    def choice_ids(self, scope: ScopeV1, statement: str, *, limit: int = 5) -> tuple[str, ...]:
        """Nominate a stored object only to clarify an unresolved direct command."""
        from quotemem.forget.parse import command_objects

        if spelling_target(statement) or detail_request(statement) is not None:
            return ()
        if choices := self._bearer_choice_ids(scope, statement, limit=limit):
            return choices
        objects = command_objects(statement)
        if len(objects) != 1:
            return ()
        target, = objects
        heads = self._current_heads(scope)
        matches = tuple(mid for mid, head in heads.items()
                        if head.entity_id == USER and not head.sensitivity_classes
                        and token_contained(target, head.statement))
        if len(matches) != 1:
            return ()
        # The reply would authorize losing this entire memory. A named
        # object inside a list or alongside a protected value needs a cut.
        claim = heads[matches[0]].statement
        _, protected = change_parts(statement)
        if listed_values(claim) or set(token_seq(protected)).intersection(token_seq(claim)):
            return ()
        return matches

    def _bearer_choice_ids(self, scope: ScopeV1, statement: str, *, limit: int = 5,
                           named: dict[str, str] | None = None) -> tuple[str, ...]:
        """Offer current heads in rounds, one per matching bearer before a second.

        A full name takes precedence over the shared first word. Keep joint
        facts out of a choice that authorizes losing just one person's memory.
        """
        if asks_name(statement) or detail_request(statement) is not None:
            return ()
        words = token_seq(_bare_bearer(statement) or statement)
        if not words:
            return ()
        heads = self._current_heads(scope)
        groups: dict[str, list[str]] = {}
        matches: set[str] = set()
        exact: set[str] = set()
        for mid, head in sorted(heads.items()):
            owners = {head.entity_id, *head.about_entity_ids} - {USER}
            for entry in given_naming(head.naming):
                entity = entry.entity_id
                if owners != {entity}:
                    continue
                name = token_seq(entry.name)
                if not name or name[0] not in words or not self._person(entity):
                    continue
                if not token_contained(entry.name, head.statement):
                    continue
                if token_contained(entry.name, statement) and (len(name) > 1 or _han(entry.name)):
                    exact.add(entity)
                elif len(name[0]) < 2:
                    continue
                matches.add(name[0])
                rows = groups.setdefault(entity, [])
                if not rows or rows[-1] != mid:
                    rows.append(mid)
        if exact:
            groups = {entity: rows for entity, rows in groups.items() if entity in exact}
        if len(matches) != 1 or len(groups) < 2:
            return ()
        # A relationship qualifies the bearer, including their other
        # memories that need not repeat the relationship.
        if ties := subject_ties(statement):
            scoped = {entity: rows for entity, rows in groups.items()
                      if any(ties & subject_ties(heads[mid].statement) for mid in rows)}
            if len(scoped) == 1:
                return ()
            groups = scoped or groups
        # A row stands for the person, so for every current memory the store binds to
        # that person alone, whether or not its own text repeats the name.
        # One bound to nobody goes with the only person whose full name it shows, where
        # no one else bears that name.
        bearers: dict[str, set[str]] = {}
        for head in heads.values():
            for entry in given_naming(head.naming):
                if len(token_seq(entry.name)) > 1 and self._person(entry.entity_id):
                    bearers.setdefault(entry.name, set()).add(entry.entity_id)
        for mid, head in sorted(heads.items()):
            owners = {head.entity_id, *head.about_entity_ids} - {USER}
            shown = set[str]() if owners else {
                entity for name, people in bearers.items()
                if token_contained(name, head.statement) for entity in people}
            who = owners or shown
            if len(who) == 1 and (rows := groups.get(next(iter(who)))) is not None \
                    and mid not in rows and not head.sensitivity_classes:
                rows.append(mid)
                if named is not None and not owners:
                    named[mid] = next(iter(who))
        ordered = sorted((index, mid) for rows in groups.values()
                         for index, mid in enumerate(rows))
        return tuple(mid for _, mid in ordered[:limit])

    def _alternatives(
        self, scope: ScopeV1, statement: str, reading: ReadRequest | None, *, whole: bool = False,
    ) -> tuple[list[_Candidate], list[_Candidate]]:
        """Find independent predecessors and protect their successors before picking.

        A state may still be an active record when its own subject describes a past
        possession. Bind the property to the user's subject or source, and check its
        history independently. A replacement told in this turn can also identify its
        predecessor by the exact name the user asked for.
        """
        # The same spelling can still be current for someone else after a
        # correction. A bare request cannot choose between those two people.
        person = _bare_bearer(statement)
        if person and not asks_name(statement):
            who = name_norm(person)
            current = self._current_heads(scope)
            former = {entry.entity_id for head in current.values() for entry in head.naming
                      if entry.name_kind == FORMER and name_norm(entry.name) == who}
            bearers = {entry.entity_id for head in current.values()
                       for entry in given_naming(head.naming)
                       if entry.entity_id != USER and name_norm(entry.name) == who}
            if (former and bearers - former) or (
                    len(bearers) > 1 and all(self._kind(e) in _BEARERS for e in bearers)):
                choices = [row for row in self._memories(scope)
                           if row.memory_id in current and any(
                               name_norm(entry.name) == who
                               for entry in current[row.memory_id].naming)]
                if len(choices) > 1 or former:
                    return choices, []
        if (person or whole) and (ids := self._bearer_choice_ids(scope, statement)):
            return [row for row in self._memories(scope) if row.memory_id in ids], []
        plain = old_value(statement, roles=True)
        email = asks_email(statement) or any(
            label in statement and kind == "email address" for label, kind in _OLD_JUDGED.items())
        named = _named_change(reading)
        if not (plain or email or named):
            return [], []
        rows = self._memories(scope, past=True)
        if email:
            if LATIN_EMAIL.search(statement) or (not plain and _OLD_ASKED.search(statement)):
                return [], []
            # Redaction destroys the handle and domain. A shared mask identifies
            # neither account. A qualified subject can still identify one.
            # Preserve a literal address or a time-qualified provider request
            # for the value reader, even when two addresses share the provider.
            mail = [row for row in rows if MARKS["email"] in row.statement
                    or LATIN_EMAIL.search(row.statement)]
            if len(mail) > 1 and all(MARKS["email"] in row.statement for row in mail):
                # Only an explicit, distinguishing subject can select a
                # masked account. Keep the others out of the judge's pick.
                labels = self._choice_labels(mail)
                named_mail = [row for row, label in zip(mail, labels, strict=True)
                              if label == statement]
                if len(named_mail) == 1 and not any(
                        label.endswith(statement.removeprefix("my "))
                        for label in labels if label != statement):
                    return named_mail, [row for row in mail if row not in named_mail]
                if not plain:
                    return mail, []
            matching = [row for row in mail
                        if _same_subject(_subject(statement), _subject(row.statement))
                        or any(text.startswith(statement)
                               for text in self._quoted(scope, row.quotes))]
            if not plain:
                return (mail, []) if len(mail) > 1 and len(matching) != 1 else ([], [])
        if not plain:
            past = [row for row in rows if _shows_name(row.statement, statement)]
            links = self._witnesses(scope, [row.memory_id for row in past])
            old = [row for row in past if row.memory_id in links]
            kept = [row for row in rows if any(row.memory_id in ids for ids in links.values())
                    and not _shows_name(row.statement, statement)]
            return (old, kept) if old and kept and len(past) == len(old) else ([], [])
        kind, pattern = _old_kind(plain)
        if kind == "address":
            return [], []
        labels = _old_labels(plain)
        replaced = {row.memory_id for row in self._replaced(scope, self._memories(scope))}
        # Resolve the requested property before considering temporal evidence.
        # A translated role can be grounded by its source and shared by rows
        # whose quotes use different words. A predicate mentioning it cannot.
        owned: list[tuple[_Candidate, _Subject, str]] = []
        properties: set[_Subject] = set()
        for row in rows:
            subject, end = _subject_split(row.statement, possession=True)
            if subject is None or subject[0] != "mine":
                continue
            head = row.statement[:end]
            if pattern and not pattern.search(head):
                continue
            owned.append((row, subject, head))
            if any(_same_subject(subject, ("mine", tuple(label.split())))
                   and len(subject[1]) >= len(label.split()) for label in labels) or any(
                    text.startswith(statement) for text in self._quoted(scope, row.quotes)):
                properties.add(subject)
        old, kept = list[_Candidate](), list[_Candidate]()
        for row, topic, head in owned:
            if topic not in properties:
                continue
            if row.memory_id in replaced or (_OLD_ASKED.search(head) and not self._now(row)):
                old.append(row)
            else:
                kept.append(row)
        if len(old) != 1:
            return old, []

        def given_up(row: _Candidate) -> bool:
            return any(_GAVE_UP.search(text) for text in self._quoted(scope, row.quotes))

        if not kept and _states_car(kind):
            # A separately quoted sale identifies the old car even
            # when the next clause gives just the successor's model.
            # Require a single pair of independent source clauses and
            # never infer an old possession from a lone current one.
            gone = _value_words(old[0].statement)
            sales = [row for row in rows if row.memory_id != old[0].memory_id
                     and gone & _value_words(row.statement) and given_up(row)]
            if len(sales) == 1 and len(sales[0].quotes) == 1:
                sold, = sales[0].quotes
                following = [row for row in rows if len(row.quotes) == 1
                             and row.quotes[0].evidence_id == sold.evidence_id
                             and sold.byte_end <= row.quotes[0].byte_start
                             and _value_words(row.statement) and not given_up(row)]
                if len(following) == 1:
                    kept = following
        # A lone possession and a joint account need the ordinary clause
        # projection. Only override the pick for independent counterparts.
        if not kept or any(_overlaps(quote, other.quotes) for row in old for quote in row.quotes
                           for other in kept):
            return [], []
        if _states_car(kind) and (any(given_up(row) for row in kept) or _tells_both(
                set[str]().union(*(_value_words(row.statement) for row in old)),
                {row.memory_id for row in kept}, rows)):
            return [], []
        return old, kept

    def _has_grounded_old_car(
        self, scope: ScopeV1, asked: str, current: Sequence[_Candidate],
    ) -> bool:
        """Whether the scoped car rows can prove a predecessor and independent successor, in one
        quote (`_past_support`) or by a message that told the change (`_car_successors`)."""
        cars = [row for row in current if _states_car(row.statement)]
        return bool(self._car_successors(scope)) or (
            1 < len(cars) <= MAX_FORGET_CANDIDATES and any(
                self._past_support(scope, asked, {row.memory_id: row}, cars) for row in cars))

    def _without_successors(self, scope: ScopeV1, targets: dict[str, _Candidate]) -> bool:
        """Whether another car followed the asked one and the pick took the old one. The car
        that followed leaves ``targets``: it is never the old one, whatever the pick read."""
        successors = frozenset[str]().union(*self._car_successors(scope).values())
        for memory_id in successors & targets.keys():
            del targets[memory_id]
        return bool(successors and targets)

    def _car_successors(self, scope: ScopeV1) -> dict[str, frozenset[str]]:
        """By the memory of a car told before, the memories of the one a message told beside its
        end: "The user now has a blue Corolla." of "I sold my Civic and got a blue Corolla.",
        whose other memory ("The user sold the user's Civic.") shares its value with the car
        told before ("The user's former car was a white Civic."). A successor naming that value
        too proves no change, and neither does a car no other message told of, nor one a memory
        tells together with the old car (`_tells_both`)."""
        current = self._memories(scope)
        told: dict[str, list[_Candidate]] = {}
        for row in current:
            for evidence_id in dict.fromkeys(span.evidence_id for span in row.quotes):
                told.setdefault(evidence_id, []).append(row)
        found: dict[str, frozenset[str]] = {}
        for car in current:
            gone = _value_words(car.statement)
            if not gone or not _states_car(car.statement):
                continue
            for rows in told.values():
                if car in rows or not any(gone & _value_words(row.statement) for row in rows):
                    continue
                followed = {row.memory_id for row in rows
                            if (values := _current_values(row)) and not gone & values
                            and (_states_car(row.statement) or self._now(row))}
                if followed and not _tells_both(gone, followed, current):
                    found[car.memory_id] = found.get(car.memory_id, frozenset()) | followed
        return found

    def _correction_revisions(
        self, row: _Candidate, read: Readability,
    ) -> tuple[MemorySnapshotV2, MemorySnapshotV2, str, str] | None:
        """The readable, same-subject pair of an in-place correction under the Writer."""
        writer = self._writer
        revision = writer.get_row("revision", row.revision_id)
        if (revision is None or revision["reason_code"] != "correction"
                or revision["previous_revision_id"] is None):
            return None
        prior = writer.get_row("revision", revision["previous_revision_id"])
        if prior is None or prior["memory_id"] != row.memory_id:
            return None
        old = MemorySnapshotV2.model_validate(prior["snapshot"])
        head = MemorySnapshotV2.model_validate(revision["snapshot"])
        if (not read.p_ver(old) or len(old.quote_spans) != 1
                or old.sensitivity_classes or head.sensitivity_classes
                or (head.entity_id, head.about_entity_ids)
                != (old.entity_id, old.about_entity_ids)):
            return None
        return old, head, prior["object_id"], prior["content_hash"]

    def _former_assignment(self, scope: ScopeV1, row: _Candidate) -> _Candidate | None:
        """Find the exact preceding user assertion of an in-place correction."""
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            pair = self._correction_revisions(row, read)
            if pair is None:
                return None
            old, _, revision_id, content_hash = pair
            if not _read_user_quote(self._writer, read, old.quote_spans[0]):
                return None
            return _Candidate(row.memory_id, revision_id, content_hash,
                              old.statement, tuple(old.quote_spans))

    def _bound_past(
        self, scope: ScopeV1, asked: str, targets: Mapping[str, _Candidate],
        candidates: Sequence[_Candidate], sender: Send,
    ) -> tuple[list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]], int]:
        """Resolve a selected predecessor with same-form or affirmed source bindings."""
        retained = self._past_support(scope, asked, targets, candidates)
        if retained:
            return retained, 0
        return self._alias_support(scope, asked, targets, sender)

    def _alias_support(
        self, scope: ScopeV1, asked: str, targets: Mapping[str, _Candidate],
        sender: Send,
    ) -> tuple[list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]], int]:
        """Confirm a source's explicitly related spellings and its separate current claim."""
        if len(targets) != 1:
            return [], 0
        old, = targets.values()
        old_names = _fact_values(old.statement, asked)
        if len(old_names) != 1 or len(old.quotes) != 1:
            return [], 0
        old_name, = old_names
        old_quote, = old.quotes
        old_text, = self._quote_texts([old_quote])
        if not old_text or lived_value(old_text) is None:
            return [], 0
        options = [row for row in self._memories(scope) if row.memory_id != old.memory_id
                   and _states_current_home(row.statement) and _overlaps(old_quote, row.quotes)]
        if not options or len(options) > MAX_FORGET_CANDIDATES:
            return [], 0
        heads = self._heads(scope, [old.memory_id, *(row.memory_id for row in options)])
        baseline = heads.get(old.memory_id)
        if baseline is None or baseline.erased or baseline.sensitivity_classes:
            return [], 0
        proposals: list[tuple[
            str, MemorySnapshotV2, QuoteSpanV1, str, PlaceAliasProposal]] = []
        for row in options:
            head = heads.get(row.memory_id)
            if (head is None or head.erased or head.sensitivity_classes
                    or (head.entity_id, head.about_entity_ids)
                    != (baseline.entity_id, baseline.about_entity_ids)):
                continue
            for quote, text in zip(row.quotes, self._quote_texts(row.quotes), strict=True):
                if not text or quote.evidence_id != old_quote.evidence_id:
                    continue
                alternate = contrasted_values(row.statement, [text])
                values = [value for value in _fact_values(row.statement, text)
                          if value not in alternate]
                if (len(alternate) != 1 or len(values) != 1
                        or not other_script(old_name, alternate[0])):
                    continue
                projected = project_place_alias(
                    text, quote, old_quote, old=old_name, alternate=alternate[0],
                    current=values[0], statement=row.statement)
                if projected is not None:
                    proposals.append((row.memory_id, head, quote, alternate[0], projected))
        if len(proposals) != 1:
            return [], 0
        memory_id, head, quote, alternate, projection = proposals[0]
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            available = readability(txn)
            if (_read_user_quote(self._writer, available, projection.support.predecessor)
                    != projection.old_clause
                    or _read_user_quote(self._writer, available, projection.support.successor)
                    != projection.current_clause):
                return [], 0
        alignment, successor = _together(
            lambda: tells(f"{alternate} is another spelling of {old_name} for the same place.",
                          [projection.old_clause], sender, rounds=_rounds),
            lambda: tells(projection.wording, [projection.current_clause], sender, rounds=_rounds),
        )
        used = sum(result[1] for result in (alignment, successor) if result is not None)
        if any(result is None or result[0] != [True] for result in (alignment, successor)):
            return [], used
        return [(projection.support, quote, ForgetRewordPlanV1(
            memory_id=memory_id, base_digest=head.statement_digest, statement=projection.wording,
            support=[[projection.support.successor]], keywords=list(head.keywords)))], used

    def _effect_support(
        self, scope: ScopeV1, detail: DetailRequest | None,
        candidates: Sequence[_Candidate], judged: Sequence[_Judged],
    ) -> list[tuple[QuoteSpanV1, tuple[QuoteSpanV1, ...], ForgetRewordPlanV1]]:
        """Bind an accepted detail occurrence to the current head using the same source."""
        if not attribute(detail) or detail is None or not detail.claimed:
            return []
        sources = [entry.span for entry in judged if entry.target and entry.role is not None]
        rows = [row for row in candidates if any(_overlaps(quote, sources) for quote in row.quotes)]
        if not rows:
            return []
        heads = self._heads(scope, [row.memory_id for row in rows])
        writer = self._writer
        found: list[tuple[QuoteSpanV1, tuple[QuoteSpanV1, ...], ForgetRewordPlanV1]] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)

            def quoted(span: QuoteSpanV1) -> str | None:
                return _read_user_quote(writer, read, span)

            for memory_id, head in heads.items():
                if head.erased or head.sensitivity_classes:
                    continue
                for source in sources:
                    selected = select_effect_target(detail, head, source, read, quoted=quoted)
                    if selected is not None:
                        found.append((source, selected.cuts, ForgetRewordPlanV1(
                            memory_id=memory_id, base_digest=head.statement_digest,
                            statement=selected.statement, keywords=list(selected.support.keywords),
                            support=[list(group) for group in selected.support.groups])))
        return found if len(found) == 1 else []

    def _past_support(
        self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
        candidates: Sequence[_Candidate],
    ) -> list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]]:
        """Bind a chosen old value and keep its successor on its own user-source clause."""
        if not targets:
            return []
        plain = old_value(statement)
        times = clock_values(statement) if plain is None else ()
        if plain is None:
            if len(times) != 1:
                return []
            previous = [row for row in targets.values() if clock_values(row.statement) == times]
            current = [row for row in candidates if len(clock_values(row.statement)) == 2
                       and times[0] in clock_values(row.statement)]
            kind: ValueKind = "time"
        else:
            named, pattern = _old_kind(plain)
            if pattern is None or named not in ("car", "address"):
                return []
            kind = "place" if named == "address" else "other"
            previous = [row for row in targets.values() if pattern.search(row.statement)]
            current = [row for row in candidates if row.memory_id not in targets
                       and pattern.search(row.statement)]
        if len(previous) != 1 or not current:
            return []
        old = previous[0]
        heads = self._heads(scope, [old.memory_id, *(row.memory_id for row in current)])
        old_head = heads.get(old.memory_id)
        if old_head is None or old_head.erased or old_head.sensitivity_classes:
            return []
        writer = self._writer
        kept: list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]] = []
        for row in current:
            head = heads.get(row.memory_id)
            if (head is None or head.erased or head.sensitivity_classes
                    or (head.entity_id, head.about_entity_ids)
                    != (old_head.entity_id, old_head.about_entity_ids)):
                continue
            for quote in head.quote_spans:
                with writer.write_scope():
                    txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                    text = _read_user_quote(writer, readability(txn), quote)
                if text is None:
                    continue
                if plain is None:
                    old_values = times
                    new_values = tuple(value for value in clock_values(row.statement)
                                       if value not in times)
                else:
                    old_values = _fact_values(old.statement, text)
                    new_values = _fact_values(row.statement, text)
                if len(old_values) != 1 or len(new_values) != 1:
                    continue
                placed = project_past_support(
                    text, quote,
                    predecessor=PastValue(kind, old_values[0]),
                    successor=PastValue(kind, new_values[0]))
                if placed is None:
                    continue
                past_bytes = text.encode("utf-8")[placed.predecessor.byte_start - quote.byte_start:
                                                  placed.predecessor.byte_end - quote.byte_start]
                wording = head.statement
                support = (placed.successor,)
                if plain is None:
                    result = project_clock_successor(old.statement, head.statement, text, quote,
                                              placed, old_values[0], new_values[0])
                    if result is None:
                        continue
                    placed, wording, support = result
                elif not (_names_forgotten(past_bytes.decode("utf-8"), old.statement)
                          or _given_up(text, 0, len(text), old_values, new_values)):
                    continue
                kept.append((placed, quote, ForgetRewordPlanV1(
                    memory_id=row.memory_id, base_digest=head.statement_digest,
                    statement=wording, support=[list(support)], keywords=list(head.keywords))))
        return kept if len(kept) == 1 else []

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
        patterns = [pattern for statement in statements
                    if (plain := old_value(statement)) is not None
                    and (pattern := _old_kind(plain)[1]) is not None]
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
                part = _user_evidence(writer, quote.evidence_id)
            if part is None:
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

    def _kept_homes(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                    statements: Sequence[str], words: Sequence[str]) -> set[str]:
        """The ``targets`` a request may not take: for where the user lived (`lived_value`),
        a current memory of where someone lives (`_LIVES_NOW`) no later one replaced or ended,
        so "forget that I lived in Shanghai as a kid" never takes "The user lives in
        Shanghai." (fail closed: it stays, and nothing is reported removed); for any request,
        a memory stating the new value its words told (`_states_new`). A home another current
        memory names as left ("moved from Thistle Road to Saffron Avenue", `_names_forgotten`)
        is no current one. For an old car, the car that replaced it stays too, whatever a later
        pick reads (`_car_successors`), a target or not."""
        followed = frozenset[str]().union(*(self._car_successors(scope).values() if any(
            _old_car(statement, said) for statement in statements for said in words) else ()))
        if not targets:
            return set(followed)
        lived = any(lived_value(statement) is not None for statement in statements)
        past = set[str]()
        if lived:
            rows = self._memories(scope)
            past = {row.memory_id for row in self._replaced(scope, rows)} | {
                memory_id for memory_id, row in targets.items()
                if any(other.memory_id != memory_id
                       and _names_forgotten(other.statement, row.statement) for other in rows)}
        return {memory_id for memory_id, row in targets.items()
                if (lived and memory_id not in past and _states_current_home(row.statement))
                or any(_states_new(row.statement, said) for said in words)} | followed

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
            registered, pattern = _old_kind(plain)
            told_new = bool(_told_next(sentence))
            # A plain request for an old car is left to the judge's own pick: a car is stored as
            # several memories (its make, its colour, its sale), the rule took one, and the rest
            # stayed readable behind a verified forget.
            if not told_new and _states_car(registered):
                continue
            pool = list({row.memory_id: row for row in (
                *past, *candidates, *_sharing(plain, rows))}.values())[:MAX_FORGET_CANDIDATES]
            if not pool:
                continue
            # The stored statements are English: a Chinese kind is judged by its English
            # words ("我的地址" as "my address"), which the judge matches to "The user lives
            # at 梧桐路18号."; it read the bare Chinese kind as unrelated.
            judged = f"my {registered}" if not plain.isascii() and registered.isascii() else plain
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
                words = _old_labels(plain)
                old = [row for row in past if _USERS_OWN.match(row.statement)
                       and any(_shows_name(row.statement, word) for word in words)]
            if not old and not plain.isascii():
                # An update can be stored in a different language. Ground the
                # field in both user quotes and the old identifier in the
                # successor's contrast, independently of the translated pick.
                label = _old_label(plain)
                matches = [row for row in past if label and _fact_view(row.statement).owned
                           and _single_code(row.statement) and any(
                               label in text and code_forms(row.statement, text)
                               for text in self._quote_texts(row.quotes))]
                if len(matches) == 1 and any(
                        _subject(row.statement) == _subject(matches[0].statement)
                        and any(label in text and any(code_forms(matches[0].statement, part)
                                                      for part in _contrast_parts(text))
                                for text in self._quote_texts(row.quotes))
                        and self._predecessors(scope, row, matches) for row in rows):
                    old = matches
            if not chosen and not old:
                # With none and the new value told, the one current memory of that kind is the
                # old one ("The user drives a Honda Civic." of "my old car, I drive a Tesla
                # now").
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
            standing = self._standing(scope, chosen, past)
            alone = [row for row in chosen if _contrast_parts(row.statement)
                     or row.memory_id not in standing]
            if (not old and not told_new and len(chosen) == 1
                    and not _contrast_parts(chosen[0].statement)
                    and (not alone or (pattern is not None
                                       and pattern.search(chosen[0].statement)))):
                # A direct update proves which value is older even if neither
                # wording says "now". Only prefer an actual predecessor here.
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
            holding.extend(row for row in chosen
                           if row.memory_id in standing and row.memory_id not in found)
        return list(found.values()), calls, list({row.memory_id: row for row in holding}.values())

    def _specific_home(
        self, targets: Mapping[str, _Candidate], broad: list[_Candidate],
    ) -> list[_Candidate]:
        """Prefer the exact former home clause to a conflicting broad field pick."""
        if len(broad) != 1 or broad[0].memory_id in targets or not targets:
            return broad
        # Merging support can add a second quote of the same former home.
        # A repeated extraction may instead leave two identical heads.
        # Neither changes the clause immediately before the new address.
        if len(broad[0].quotes) != 1 or len({row.statement for row in targets.values()}) != 1:
            return broad
        left, = self._quote_before(broad[0].quotes)
        if _CHANGE_CUT.search(left) is not None and any(
                lived_value(former) and _words(left) == _words(former)
                for row in targets.values() for former in self._quote_texts(row.quotes)):
            return list(targets.values())
        return broad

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

    def _standing(self, scope: ScopeV1, rows: Iterable[_Candidate],
                  replaced: Sequence[_Candidate], *, said: str = "") -> frozenset[str]:
        """The ``rows`` whose value holds now as far as the store tells, by id: each says so in
        the present tense (`tells_now`), is none of the ``replaced`` values (`_replaced`) and no
        car another followed (`_car_successors`).
        No other memory, no sentence of the user's and no words the request was ``said`` in name
        its value as not, or no longer, the case (`_names_forgotten`)."""
        ended = {row.memory_id for row in replaced} | self._car_successors(scope).keys()
        held = {row.memory_id: split[0] if (split := replaced_part(row.statement)) else
                row.statement for row in rows
                if row.memory_id not in ended and tells_now(row.statement)}
        if not held:
            return frozenset()
        told = [("", said), *((row.memory_id, row.statement) for row in self._memories(scope))]
        told += [("", text) for part in self._active_parts(scope) if part["role"] == "user"
                 for _, text in self._readable(part)]
        return frozenset(memory_id for memory_id, value in held.items() if not any(
            who != memory_id and _names_forgotten(text, value) for who, text in told))

    def _now(self, row: _Candidate) -> bool:
        """Whether a memory or one of its quotes says its value holds now (`_NOW`)."""
        return _NOW.search(row.statement) is not None or any(
            _NOW.search(text) for text in self._quote_texts(row.quotes))

    def _old_clauses(self, scope: ScopeV1, holding: Sequence[_Candidate], asked: str,
                     sender: Send) -> tuple[list[QuoteSpanV1], list[_Judged], int]:
        """For a request for an old value, the clauses of the user's messages the current
        values of its kind that hold now quote (`_old_values`' ``holding``), outside their
        quotes, that the judge takes as stating the request: "I used to live at 14 Elm Street"
        of "I used to live at 14 Elm Street, now I live at 27 Birch Lane.", whose old address
        no memory states. Of the message's other sentences only the clauses no memory quotes are
        read, the nearest first. The forget withholds them and the memory stays. Returns the
        clauses' spans, every clause judged and the judge's calls."""
        pieces: dict[tuple[str, int, int], tuple[int, QuoteSpanV1, str]] = {}
        writer = self._writer
        quoted: dict[str, list[QuoteSpanV1]] = {}
        for quote in (quote for row in (self._memories(scope) if holding else ())
                      for quote in row.quotes):
            quoted.setdefault(quote.evidence_id, []).append(quote)
        for row in holding:
            for quote in row.quotes:
                with writer.write_scope():
                    part = _user_evidence(writer, quote.evidence_id)
                if part is None or (
                        part["scope_kind"], part["scope_id"]) != (scope.scope_kind,
                                                                  scope.scope_id):
                    continue
                text = part["text"]
                raw = text.encode("utf-8")
                told = [(len(raw[:max(other.byte_start - part["byte_start"], 0)].decode(
                    "utf-8", "ignore")), len(raw[:max(
                        other.byte_end - part["byte_start"], 0)].decode("utf-8", "ignore")))
                        for other in (quote, *quoted.get(quote.evidence_id, ()))]
                low, high = told[0]
                for start, end in request_sentences(text):
                    beside = high <= start or end <= low
                    if is_request(text[start:end], complete=True):
                        continue
                    cuts = [(cut.start(), cut.end())
                            for cut in _CHANGE_CUT.finditer(text, start, end)]
                    for at, stop in zip([start, *(stop for _, stop in cuts)],
                                        [*(at for at, _ in cuts), end], strict=True):
                        clause = text[at:stop].strip()
                        if not clause or any(at < until and since < stop for since, until in (
                                told if beside else told[:1])):
                            continue
                        first = at + len(text[at:stop]) - len(text[at:stop].lstrip())
                        span = QuoteSpanV1(
                            evidence_id=quote.evidence_id,
                            byte_start=part["byte_start"] + len(text[:first].encode("utf-8")),
                            byte_end=part["byte_start"] + len(
                                text[:first + len(clause)].encode("utf-8")))
                        far = max(start - high, low - end, 0)
                        pieces.setdefault(_key(span), (far, span, clause))
        if not pieces:
            return [], [], 0
        listed = [(span, text) for _, span, text in sorted(
            pieces.values(), key=lambda piece: piece[0])][:MAX_FORGET_CANDIDATES]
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
            read = readability(txn, whole=True)
            query = MemoryTableRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            past = (item for item in txn.pages(query) if item["lifecycle_state"] == "superseded")
            for item, head in txn.heads(past):
                if head is not None and read.p_ver(
                        MemorySnapshotV2.model_validate(head["snapshot"])):
                    found.add(item["object_id"])
            # This read-only transaction has no Link overlay. One walk of the scope's
            # supersessions replaces a separate negative lookup for every current memory.
            links = SupersedingRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            for listed in txn.pages(links):
                target = listed["target_key"]
                if target not in current:
                    continue
                link = txn.get("link", listed["object_id"])
                if (link is None or link["target_key"] != target
                        or link["link_type"] != links.link_type):
                    continue
                source = txn.get("revision", link["source_revision_id"])
                if (link["relation"] in ("update", "correct") and source is not None
                        and source["memory_id"] in current and source["memory_id"] != target):
                    found.add(target)
        return self._rows(scope, sorted(found))

    def _whole_people(self, scope: ScopeV1, statements: Sequence[str]) -> list[_Candidate]:
        """The memories of the one person a request asks to forget as a whole (`_whole_of`)."""
        return self._whole_of(scope, statements)[0]

    def _whole_of(self, scope: ScopeV1, statements: Sequence[str],
               ) -> tuple[list[_Candidate], frozenset[str]]:
        """The memories of the one person a request asks to forget as a whole ("everything
        about my ex", "忘掉阿杰", `forget_requests.whole_referent`), and the unambiguous entities
        its names or ties resolve to for kept-apart links (`_held_due`).

        The person is the one entity the scope names so (a name) or ties to the user so (a
        tie: `forget_match.naming_tie`, or an ex the memories name as "ex-boyfriend", 前男友
        ...). Every current memory anchoring that entity is taken, and one anchoring no entity
        that shows one of its names outside a longer name the store knows for another person
        (`_shows_own`: never "Jordan" of "Michael Jordan", always that of "Yesterday Jordan
        texted the user."); for a titled name asked, only one that shows the name after that
        title alone (no "Dr. Lee" nor a bare "Lee" for "Prof. Lee": `titled_as_asked`). A
        memory that also anchors, or names, any other named entity, a person of the user's or
        not, is another person's too: one whose own subject is not this one is taken to be
        reworded without them or hidden (`_shared`), as is one listing a name no entity bears
        with a tie of the user's (one only tying it, `_ties_alone`, goes), and any other stays
        (the judge may still take it, and the plan lists it); with no such entity, or several,
        nothing is taken and the judge decides. A name alone ("Barcelona", "Prof. Ingersoll",
        "沈若溪": `forget_requests.person_only`) takes only an entity of type person: a place, a
        firm or a brand of that name is left to the judge."""
        wanted: list[tuple[tuple[str, str], bool, bool]] = []
        for text in statements:
            if found := whole_referent(text):
                wanted.append((found, person_only(text), False))
            elif 2 <= len(text) <= 4 and _han(text) and not name_request(text):
                # An unrecognized surname needs an exact catalog match.
                wanted.append((("name", text), True, True))
        if not wanted:
            return [], frozenset()
        rows = self._memories(scope)
        heads = self._heads(scope, [row.memory_id for row in rows])
        named_by: dict[str, set[str]] = {}
        untitled_by: dict[str, set[str]] = {}
        names_of: dict[str, set[str]] = {}
        owned = self._owned_names(scope, heads, {row.memory_id: row.revision_id for row in rows})
        quoted_names = (
            (entity, name, True) for entries in owned.values() for entity, name, _ in entries
        )
        annotated_names = (
            (entry.entity_id, entry.name, entry.name_kind != DESCRIPTIVE)
            for snapshot in heads.values() for entry in snapshot.naming
        )
        # A spelling the Add stored separately has its own bearer even when
        # extraction used the original name in the statement and omitted naming.
        written = self._held_apart(scope, self._people(heads)[0])
        independent = ((key, word, False) for key, (_, word) in written.items() if word)
        for entity, name, match_without_title in chain(quoted_names, annotated_names, independent):
            if entity == USER:
                continue
            named_by.setdefault(name.casefold(), set()).add(entity)
            names_of.setdefault(entity, set()).add(name)
            # A descriptive name ("Karen" declared with no naming fact) is asked only
            # exactly, never by a title it drops or a spelling near it.
            if match_without_title:
                untitled_by.setdefault(without_title(name).casefold(), set()).add(entity)
        for entity, name in self._former_names(scope, names_of):
            named_by.setdefault(name.casefold(), set()).add(entity)
            names_of.setdefault(entity, set()).add(name)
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
        for (kind, who), only_person, recorded_only in wanted:
            if recorded_only:
                entities = set(named_by.get(who, ()))
            elif kind == "name":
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
                if not ties:
                    # A tie no tie word names ("my trainer") is the one a naming memory gives
                    # in the same words ("The user's trainer is Dario.", `_head_tie`).
                    entities |= {entity for snapshot in heads.values() if (
                        tie := _head_tie(snapshot, any_tie=True)) is not None
                        and name_norm(tie[0]) == name_norm(who.split(maxsplit=1)[-1])
                        for entity in _about(snapshot)}
            if not entities and kind == "name" and not recorded_only:
                # An extraction that made no entity of them leaves the name in its statements
                # alone: the ones tying it to the user, and the ones listing it with a tie.
                taken.update((row.memory_id, row) for row in rows if _ties_alone(
                    row.statement, who) or (
                        left := coordinated_remainder(row.statement, who)) is not None
                    and left.role)
            if len(entities) != 1 or entities & ambiguous:
                continue
            (entity,) = entities
            # The kind check limits whole-owner targeting. A settled entity still identifies
            # the bearer a kept-apart naming was linked to.
            resolved.add(entity)
            if only_person and not self._person(entity):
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
                            *(entry.entity_id for entry in given_naming(snapshot.naming)),
                            *(bearer for bearer, _, _ in owned.get(row.memory_id, ()))} - {USER}
                # Another's name inside this one's longer name is none ("Lee" of "Professor
                # Lee" beside a neighbour Lee).
                if anchored & others or any(_shows_own(snapshot.statement, name, names)
                                            for name in other_names if name not in names):
                    # Another person's too (阿杰和小李一起…), or another Jordan's.
                    if kind == "name" and entity in anchored and self._shared(
                            scope, [row.memory_id], _AskedPerson(
                                frozenset({name_norm(who)}), frozenset({entity}))):
                        taken.setdefault(row.memory_id, row)
                    continue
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

    def _as_they_stand(self, scope: ScopeV1, rows: Sequence[_Candidate]) -> list[_Candidate]:
        """``rows`` without those forgotten since they were read, each changed one as it is now."""
        now = {row.memory_id: row for row in self._rows(scope, [row.memory_id for row in rows])}
        return [row if now[row.memory_id].revision_id == row.revision_id else now[row.memory_id]
                for row in rows if row.memory_id in now]

    def _pick_statements(self, scope: ScopeV1, rows: Sequence[_Candidate], *,
                         all_of: str | None = None) -> list[str]:
        """The statements a pick request shows for ``rows`` (`_pick_statement`). ``all_of`` are
        the words of a request for all of somebody (``Proposal.all_of``): what is told of them
        alone says so (`who_about`)."""
        if not rows:
            return []
        heads = self._heads(scope, [row.memory_id for row in rows])
        about = self.who_about(
            scope, [row.memory_id for row in rows], [all_of]) if all_of else {}
        held = self._held_apart(scope, {
            entity for snapshot in heads.values()
            for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER})
        names_of = _readable_names(self._current_heads(scope)) if held else {}
        return [PickText.of(
            _pick_statement(row.statement, heads.get(row.memory_id), held, names_of, self._kind),
            unsaid(about.get(row.memory_id, ()), row.statement)) for row in rows]

    def who_about(self, scope: ScopeV1, memory_ids: Sequence[str],
                  statements: Sequence[str]) -> dict[str, tuple[str, ...]]:
        """The memories told of one person alone whom a request's words name, each with the names
        the request says: ("Jhon",) for "The user's coworker got promoted." and "Forget Jhon.".

        The store alone knows whose such a memory is. It has no entry when it tells of anybody
        else too, or when two bear the name: then the request is asked about. Names come from
        the current memories a person can read; one marked sensitive gives none. The same store
        gives the same names in the same order.
        """
        wanted = {memory_id: head.entity_id for memory_id, head in self._heads(
            scope, list(dict.fromkeys(memory_ids))).items()
            if head.entity_id not in (USER, "") and not head.about_entity_ids}
        if not wanted:
            return {}
        named: dict[str, dict[str, str]] = {}
        told_of: set[str] = set()
        for _, head in sorted(self._current_heads(scope).items()):
            if head.sensitivity_classes:
                continue
            told_of.update(head.anchors)
            for entry in given_naming(head.naming):
                if entry.name_kind in ("name", "alias"):
                    named.setdefault(entry.entity_id, {}).setdefault(
                        name_norm(entry.name), entry.name)
        for entity, (_, written) in self._held_apart(scope, told_of - {USER}).items():
            if written is not None:
                named.setdefault(entity, {}).setdefault(name_norm(written), written)
        bearers = Counter(name for names in named.values() for name in names)
        said = {entity: tuple(name for norm, name in sorted(names.items()) if bearers[norm] == 1
                              and any(token_contained(name, text) for text in statements))
                for entity, names in named.items()}
        return {memory_id: names for memory_id, entity in wanted.items()
                if (names := said.get(entity, ()))}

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
            for entry in given_naming(snapshot.naming):
                naming.setdefault(entry.entity_id, set()).add(memory_id)
        found = {entity: frozenset(ids) for entity, ids in about.items() if entity not in own}
        found.update((entity, frozenset(ids)) for entity, ids in own.items())
        found.pop(USER, None)
        named = {entity: frozenset(ids) for entity, ids in naming.items() if entity != USER}
        return found, named

    @staticmethod
    def _apart_from(held: Mapping[str, _Link],
                    gone: Set[str]) -> frozenset[str]:
        """Traverse confirmed links only. A separate spelling contributes no edges."""
        written: set[str] = set()
        while more := {entity for entity, (sources, _written) in held.items()
                       if entity not in written and sources & (gone | written)}:
            written |= more
        return frozenset(written)

    def _held_with(self, scope: ScopeV1, taken: Collection[str], *,
                   heads: Mapping[str, MemorySnapshotV2] | None = None,
                   held: Mapping[str, _Link] | None = None,
                   ) -> list[_Candidate]:
        """Complete a whole-person plan across confirmed identity links only."""
        heads = self._current_heads(scope) if heads is None else heads
        people, _named = self._people(heads)
        taken = set(taken)
        gone = {entity for entity, ids in people.items() if ids <= taken}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people) if held is None else held,
                                   gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items() if memory_id not in taken
            and {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def _held_apart(self, scope: ScopeV1, entities: Collection[str],
                    ) -> dict[str, _Link]:
        """Each bearer's own spelling and only its confirmed links, read together and kept while
        its identity row and the messages it cites stand."""
        writer, memo = self._writer, self._writer.binding_memo()
        with writer.write_scope():
            found = {entity: memo.lookup(("held_link", entity)) for entity in sorted(entities)}
            for batch in batched([entity for entity, link in found.items() if link is MISSING],
                                 MAX_PAGE_SIZE):
                epoch = writer.storage_epoch
                for entity, row in zip(batch, writer.get_rows("entity", batch), strict=True):
                    link: _Link | None = None
                    cited: list[str] = []
                    if row is not None and row["mint_key"] is not None:
                        link = self._recorded_link(row)
                        record = cast(Mapping[str, Any], row["identity"] or {})
                        cited = [span["evidence_id"] for span in record.get("as_written", ())]
                    found[entity] = link
                    memo.store(("held_link", entity), epoch, [
                        MEMBERSHIP_ANY, ("entity", entity),
                        *(("evidence", identity) for identity in cited)], link)
        return {entity: link for entity, link in found.items() if link is not None}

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
        asked tie is told (``within``). A spelling an Add stored a fact under apart from a
        forgotten name's bearer is forgotten with it (`_held_spellings`)."""
        if uncertain and not given:
            return frozenset()
        ambiguous = self._ambiguous(scope)
        # A form of the name in parentheses beside it is the same name ("林晓雨（Lin Xiaoyu）"
        # is "林晓雨" and "Lin Xiaoyu" too): it goes with it.
        found = frozenset((entity, form) for entity, name in _scoped(given, found)
                          if entity not in ambiguous or entity in (within or {})
                          for form in name_forms(name))
        return found | self._held_spellings(scope, found)

    def _other_namers(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                      given: Set[tuple[str, str]]) -> list[str]:
        """The targets that only name another entity than the one a name request resolved to
        (``given``), or are about another bearer of its name and not about it: the judge's pick
        of the coworker's "A person is named Max." or "Max helps the user with the quarterly
        reports." for "forget my cat's name" is dropped, so neither it nor its name goes."""
        entities = {entity for entity, _ in given}
        if not entities:
            return []
        rivals = self._rivals(scope, given)
        if any(not name for _, name in given):
            heads = self._current_heads(scope)
            written = self._held_apart(scope, self._people(heads)[0])
            rivals |= frozenset(_readable_names(heads).keys() | written.keys()) - entities - {USER}
        return [memory_id for memory_id, snapshot in self._heads(scope, list(targets)).items()
                if not {snapshot.entity_id, *snapshot.about_entity_ids} & entities and (
                    {snapshot.entity_id, *snapshot.about_entity_ids} & rivals or (
                        given_naming(snapshot.naming) and not {
                            entry.entity_id for entry in given_naming(snapshot.naming)}
                        & entities))]

    def _rivals(self, scope: ScopeV1, names: Set[tuple[str, str]]) -> frozenset[str]:
        """The other entities bearing one of the ``names`` (``(entity_id, name)`` pairs) as a
        readable name (`_readable_names`): the coworker Max beside the cat Max."""
        entities = {entity for entity, _ in names}
        asked = {name_norm(name) for _, name in names}
        return frozenset(entity for entity, borne in _readable_names(
            self._current_heads(scope)).items()
            if entity not in entities and entity != USER and {name_norm(name) for name in borne}
            & asked)

    def _unnamed_picks(self, scope: ScopeV1, targets: Mapping[str, _Candidate],
                       picks: Set[str], given: Set[tuple[str, str]],
                       statements: Sequence[str], *, name_read: bool = False) -> list[str]:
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
        if not name_read and (not statements or not all(name_only(text) for text in statements)):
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
                any(entry.entity_id in entities for entry in given_naming(snapshot.naming))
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
        bearers = _head_bearers(heads.values())
        tie_words = ties or {}
        kind = self._kind
        longer = self._longer_names(scope, heads, names, tie_words)
        vocabulary = _vocabulary(row.statement for row in rows)
        named: dict[str, set[str]] = {}
        for snapshot in heads.values():
            for entry in given_naming(snapshot.naming):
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

        # A spelling an Add stored a fact under apart is held only by a memory anchoring that
        # entity (`_spelled`).
        spelled = self._spelled(scope, names)
        # The rendered statement may use the extractor's normalized name.
        # A different spelling with a separate bearer and no confirmed tie
        # must not become residue of the requested name through that text.
        independent = {key for key, (linked, word) in self._held_apart(
            scope, self._people(heads)[0]).items() if not linked and word}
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
                if (entity, name) in spelled:
                    holder = entity in anchored
                elif entity in anchored:
                    holder = True
                elif others & independent:
                    holder = False
                elif others & rivals:
                    # It is about another bearer of the name, whatever tie words it says ("Max
                    # is the user's coworker, not the user's cat." beside the cat Max).
                    holder = False
                elif _refers(words, [row.statement, *texts], name):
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
            for entry in given_naming(snapshot.naming):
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
                part = original_evidence(writer, evidence_id)
                if part is not None and (part["scope_kind"], part["scope_id"]) == (
                        scope.scope_kind, scope.scope_id):
                    found.add(part["session_id"])
        return frozenset(found)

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
                     for snapshot in heads.values() for entry in given_naming(snapshot.naming)
                     if (entity := writer.get_row("entity", entry.entity_id)) is not None}
        named = {name_norm(entry.name) for snapshot in heads.values()
                 for entry in given_naming(snapshot.naming)
                 if kinds.get(entry.entity_id, "person") in _BEARERS
                 or kinds.get(entry.entity_id, "") in TIES}
        wanted = [value for value in dict.fromkeys(values)
                  if value.strip() and not (len(value) < 2 and _han(value))
                  and name_norm(value) not in named]
        if not wanted:
            return []
        vocabulary = _vocabulary(row.statement for row in rows)
        parts = self._active_parts(scope)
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
        bearers = _head_bearers(heads.values())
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
        requested = {(entity, name_norm(without_title(name)), name) for entity, name in names
                     if entity != USER}
        revisions = {row.memory_id: row.revision_id for row in rows}
        proved = {
            _key(span): span for entries in self._owned_names(scope, heads, revisions).values()
            for entity, name, span in entries
            if any(owner == entity and norm == name_norm(without_title(name))
                   and titles_agree(asked, (name,)) for owner, norm, asked in requested)
            and (entity not in scoped or _inside(span, scoped[entity]))
        }
        # A spelling an Add stored a fact under apart goes only where that entity's own memories
        # quote it, whoever else bears the word (`_spelled`).
        spelled = self._spelled(scope, names)
        wanted: list[tuple[str, str, frozenset[str]]] = []
        for entity, name in sorted(names):
            tokens = token_seq(name)
            if (entity == USER or not tokens or ((entity, name) not in spelled and bearers.get(
                    name.casefold(), {entity}) | {entity} != {entity})
                    or (len(tokens) == 1 and own_token(tokens[0]))):
                continue
            wanted.append((entity, name, ties.get(entity, frozenset())))
        if not wanted:
            return list(proved.values())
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
                           *(entry.entity_id for entry in given_naming(snapshot.naming))}:
                quoted_by.setdefault(entity, []).extend(row.quotes)
        # The titles each entity's own memories give its name: the name after another title
        # is another person's ("Dr. Lee" beside "Prof. Lee", `_given_titles`).
        titled = _given_titles(heads.values(), [(entity, name) for entity, name, _ in wanted])
        parts = self._active_parts(scope)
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
                    if not quoted and (entity, name) in spelled:
                        continue
                    placed = _refers(words, [text], name)
                    if any(own_token(token) for token in token_seq(name)):
                        if not quoted and not placed and part["session_id"] not in sessions:
                            continue
                        placed = True
                    masked = _masked(text, longer.get((entity, name), ()))
                    for low, high in written_form(name, masked, folded=han):
                        if _han(name) and not _whole(name, text, low, high, vocabulary):
                            continue  # A piece of a longer Han word ("芝麻汤圆"), no name.
                        titles = titled.get((entity, name), set())
                        if titles and (title := title_before(text, low)) and title not in titles:
                            continue
                        start = sentence.byte_start + len(text[:low].encode())
                        stop = start + len(text[low:high].encode())
                        if not placed and not any(
                                span.byte_start <= start and stop <= span.byte_end
                                for span in quoted) and _dated(name, text, low, high):
                            continue
                        form = PARENTHESIZED_FORM.match(text, high)
                        if form and other_script(text[low:high], form.group().strip()[1:-1]):
                            stop += len(form.group().encode())
                        found.append(sentence.model_copy(update={
                            "byte_start": start, "byte_end": stop}))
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
        return list({**proved, **{_key(span): span for span in found}}.values())

    def _heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> dict[str, MemorySnapshotV2]:
        """Each memory's head snapshot."""
        writer = self._writer
        found: dict[str, MemorySnapshotV2] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            # The operation may have read the whole scope already.
            if writer.scope_readings().made(txn):
                reading = self._owner.reading(txn)
                return {identity: reading.told(place) for identity in memory_ids
                        if (place := reading.place(identity)) is not None}
            for batch in batched(memory_ids, 128):
                items = (item for item in writer.get_rows("item", batch)
                         if item is not None and (item["scope_kind"], item["scope_id"]) == (
                             scope.scope_kind, scope.scope_id))
                for item, head in txn.heads(items):
                    if head is not None:
                        found[item["object_id"]] = txn.named_as_told(
                            head, MemorySnapshotV2.model_validate(head["snapshot"]))
        return {identity: found[identity] for identity in memory_ids if identity in found}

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

    def _phrase(self, statement: str) -> tuple[_Phrase | None, int]:
        """The statement's vector in the workspace's active space and the embedding calls
        made (none without an embedder)."""
        phrases, calls = self._phrases([statement])
        return (phrases[0] if phrases else None), calls

    def nearby(
        self, scope: ScopeV1, targets: Sequence[str], *,
        known: Mapping[str, _Phrase] | None = None, after: int | None = None,
        reviewed: Sequence[QuoteSpanV1] = (),
    ) -> list[tuple[Sequence[str], Sequence[QuoteSpanV1]]]:
        """Possible paraphrases of each target, by one embedding batch and the existing local
        scan: the memories and the sentences, the nearest first."""
        cache = dict(known or {})
        queries = [probe(text) for text in targets]
        missing = list(dict.fromkeys(query for query in queries if query not in cache))
        if missing:
            cache.update(zip(missing, self._phrases(missing)[0], strict=False))
        vectors = [cache[q] for q in queries if q in cache]
        current = self._memories(scope, past=True, after=after)
        # Rank within each target. A neighbour of a different target in the
        # same batch must not inherit this one's subject or qualifications.
        terms = tuple((content_terms(text), user_verb(text)) for text in targets)

        def linked(text: str, claim: tuple[frozenset[str], str | None]) -> bool:
            target, verb = claim
            # Shared nouns alone do not bind another action by the same speaker.
            # Exact values are checked separately in the scope inventory.
            if verb and (other := user_verb(text)) and verb != other:
                return False
            return bool(target) and len(target & content_terms(text)) >= min(2, len(target))

        _, *found = self._scan(
            scope, targets, targets, (), phrases=vectors, after=after)
        judged = by_message_part(reviewed)
        sentences = [(span, text) for span, text in chain.from_iterable(found)
                     if not _overlaps(span, judged.get(span.evidence_id, ()))]
        return [(
            [row.memory_id for row in self._nearest(current, cache[q], CANDIDATE_FLOOR)
             if linked(row.statement, target)] if q in cache else [],
            [span for span, text in sentences if linked(text, target)])
            for target, q in zip(terms, queries, strict=True)]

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
                 floor: float | None = None) -> list[_Candidate]:
        """The memories at ``floor`` or more to the statement's vector, nearest first."""
        profile = calibration(phrase.space)
        floor = profile.cross(DENSE_FLOOR) if floor is None else profile.query(floor)
        near = _nearness(phrase, rows)
        return sorted((row for row in rows if (score := near.get(row.memory_id)) is not None
                       and score >= floor), key=lambda row: -near[row.memory_id])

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
        current: Sequence[_Candidate], *, words: str, after: int | None = None,
        beyond: list[_Candidate] | None = None, seen_revisions: frozenset[str] = frozenset(),
    ) -> tuple[list[_Candidate], int, int]:
        """A complete forget's memory candidates for one request, the prepare's and the
        in-chat forget's alike: the current memory hits of its Search that do
        not record a forget request, then the current memories nearest its vector
        (``CANDIDATE_FLOOR``, ``DENSE_MEMORIES`` places) that Search did not return,
        ``MAX_FORGET_CANDIDATES`` in all. When the hits do not all fit, ``CUT_MEMORIES`` of
        their places go to those past the last place that share the most with the request's
        ``words``, then the nearest its vector. With ``after``, only memories a transaction after
        that commit changed. Also the scope's ``erase_epoch`` and the commit read.
        ``beyond`` receives what the Search returned past those places, then every other
        current memory, the nearest first.

        The floor is lower than the sentences': a restatement in other words or another
        language lies at 0.59-0.73 to the user's words in the agent mode's embedding space,
        an unrelated memory of the same user at 0.27-0.51; the judge decides, and the
        confusable-target veto still removes another subject or the opposite claim.
        """
        read_seq = self._commit_seq()
        rows, erase_epoch = self._candidates(scope, hit_ids, limit=False)
        if seen_revisions:
            rows = [row for row in rows if row.revision_id not in seen_revisions]
            current = [row for row in current if row.revision_id not in seen_revisions]
        changed = None if after is None else {
            row.memory_id for row in self._memories(scope, after=after)}
        rows = self._no_requests(scope, (row for row in rows if (
            changed is None or row.memory_id in changed)))
        dense: list[_Candidate] = []
        if phrase is not None:
            known = {row.memory_id for row in rows}
            dense = self._no_requests(scope, (
                row for row in self._nearest(current, phrase, CANDIDATE_FLOOR)
                if row.memory_id not in known and (
                    changed is None or row.memory_id in changed)))[:DENSE_MEMORIES]
        found = rows
        room = MAX_FORGET_CANDIDATES - len(dense)
        if len(rows) > room:
            first = room - CUT_MEMORIES
            wanted = content_terms(words)
            near = _nearness(phrase, rows[first:])
            closest = {row.memory_id for row in sorted(rows[first:], key=lambda row: (
                -len(wanted & content_terms(row.statement)),
                -near.get(row.memory_id, 0.0)))[:CUT_MEMORIES]}
            rows = [*rows[:first], *(row for row in rows[first:] if row.memory_id in closest)]
        if beyond is not None:
            first_page = {row.memory_id for row in rows}
            beyond += (row for row in found if row.memory_id not in first_page)
            seen = {row.memory_id for row in (*rows, *dense, *beyond)}
            rest = self._no_requests(scope, (row for row in current if row.memory_id not in seen
                                             and (changed is None or row.memory_id in changed)))
            near = _nearness(phrase, rest)
            rest.sort(key=lambda row: -near.get(row.memory_id, 0.0))
            beyond += rest
        return [*rows, *dense], erase_epoch, read_seq

    def _whole_sender(self, sender: Send, whole: bool) -> Send:
        """The sender of a pick for a whole referent ("我的房东", "my old car"): with model
        reasoning (`WHOLE_PICK_TIMEOUT_MS`), as the reasoning-off votes split on whether a
        memory is about the one the words name; ``sender`` otherwise."""
        if not whole or self._provider is None:
            return sender
        binding = self._judge_binding().model_copy(
            update={"reasoning_effort": CHAT_FORGET_REASONING_EFFORT})
        return forget_pick_sender(self._provider, binding,
                                  self._writer.bind_content, thinking=False,
                                  timeout_ms=WHOLE_PICK_TIMEOUT_MS,
                                  hedge_seconds=WHOLE_PICK_HEDGE_SECONDS)

    def _pick_sender(self, *, once: bool = False,
                     provider: StructuredInferenceProvider | None = None) -> Send:
        """The sender of a forget's picks (the prepare and the in-chat forget alike): without
        model reasoning where the provider takes it, ``AGENT_PICK_TIMEOUT_MS`` and hedged
        after ``AGENT_PICK_HEDGE_SECONDS``. ``provider`` is the service's own, watched by the
        caller."""
        # The effort stays bound (an endpoint that drops ``thinking`` reads it); the
        # adapter sends ``thinking`` in its place.
        binding = self._judge_binding().model_copy(
            update={"reasoning_effort": CHAT_FORGET_REASONING_EFFORT})
        thinking = binding.provider == "openai"
        return forget_pick_sender(
            provider or cast(StructuredInferenceProvider, self._provider), binding,
            self._writer.bind_content, thinking=thinking, timeout_ms=AGENT_PICK_TIMEOUT_MS,
            hedge_seconds=None if once else AGENT_PICK_HEDGE_SECONDS, once=once)

    # Both paths of one request ------------------------------------------
    def _asked_key(self, scope: ScopeV1, asked: _Asked) -> str:
        """The keyed digest of one prepared plan of a forget by statement: its session, its
        ``request_id`` and its plan binding. A confirmation finds only the request its own
        plan was prepared for: never another session's, never other words prepared under the
        same ``request_id``."""
        session_id, request_id, binding = asked
        return self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "session": session_id, "request": request_id,
            "plan": binding})

    def earlier(self, scope: ScopeV1,
                request: MemoryForgetStatementRequestV1) -> ForgetStatementEarlierV1 | None:
        """Both paths' record of the request a confirmation's plan was prepared for
        (``agent`` mode)."""
        return self._earlier(scope, asked=_asked_of(request))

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

    def _told_new(self, span: QuoteSpanV1) -> bool:
        """Whether a span lies in what a user told after a request in the request's sentence
        (`recall_agent.replacement_ranges`): "I moved to 27 Birch Lane" of "Forget my old
        address, I moved to 27 Birch Lane.", or "我现在住在银杏路6号" after "忘掉我的旧地址，"."""
        writer = self._writer
        with writer.write_scope():
            row = _user_evidence(writer, span.evidence_id)
        if row is None:
            return False
        text: str = row["text"]
        return any(row["byte_start"] + low <= span.byte_start
                   and span.byte_end <= row["byte_start"] + high
                   for low, high in replacement_ranges(
                       text, lambda words: requested(words, complete=True), request_reach))

    def _add_assertions(
        self, scope: ScopeV1, session: str, add_id: str | None,
        parts: Sequence[ForgetAddPartV1] | None = None,
    ) -> Iterator[tuple[_Candidate, QuoteSpanV1, str, set[str]]]:
        """Each current head with user evidence outside this Add's settled requests.

        Evidence identity, not creation time, binds an in-place change. Remove
        every request interval before testing a quote. An inherited quote in
        the very same group is never proof of a replacement.
        """
        if add_id is None:
            return
        if parts is None:
            _, entry = self._add_report_entry(scope, add_id)
            parts = entry.parts if entry else ()
        ranges = {part.ordinal: part.requests for part in parts}
        if not any(ranges.values()):
            return
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            evidence = {part["object_id"]: part for part in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                session_id=session, request_id=add_id))
                if _active_evidence(part) and part["role"] == MESSAGE_ROLE_USER
                and part["speaker_entity"] in (None, USER) and part["ordinal"] in ranges
                and part["kind"] == _USER_MESSAGE}
        asked: list[str] = []
        cuts: list[QuoteSpanV1] = []
        for key, part in evidence.items():
            base = part["byte_start"]
            raw = part["text"].encode()
            for request in ranges[part["ordinal"]]:
                if request.start < request.end:
                    cuts.append(QuoteSpanV1(evidence_id=key, byte_start=request.start,
                                            byte_end=request.end))
                asked.extend(raw[a - base:b - base].decode() for a, b in request.asked
                             if base <= a < b <= base + len(raw))
        if not asked:
            return
        since = min(part["ingested_commit_seq"] for part in evidence.values())
        for row in self._memories(scope, after=max(0, since - 1)):
            fresh = [q for q in row.quotes if q.evidence_id in evidence]
            if not fresh:
                continue
            values = {*asked, *_named_values(asked, row.statement)}
            for quote, text in zip(fresh, self._quote_texts(fresh), strict=True):
                if not text:
                    continue
                for piece in _held_parts(quote, text, cuts):
                    told = text.encode()[piece.byte_start - quote.byte_start:
                                         piece.byte_end - quote.byte_start].decode()
                    if not any(shows(told, v) or code_forms(v, told) for v in values):
                        yield row, piece, told, values

    def add_witnesses(
        self, scope: ScopeV1, session: str, add_id: str,
    ) -> dict[str, list[QuoteSpanV1]]:
        """Capture the independent assertions before a confirmation or plugin sweep."""
        result: dict[str, list[QuoteSpanV1]] = {}
        for row, span, _, _ in self._add_assertions(scope, session, add_id):
            result.setdefault(row.memory_id, []).append(span)
        return result

    def lost_assertions(
        self, scope: ScopeV1, witnesses: Mapping[str, Sequence[QuoteSpanV1]],
    ) -> list[str]:
        """Read back actual current support after the last write, including the sweep."""
        if not witnesses:
            return []
        current = self._current_heads(scope)
        return sorted(mid for mid, spans in witnesses.items()
                      if mid not in current or not any(
                          _within(span, current[mid].quote_spans) for span in spans))

    def _add_wordings(
        self, scope: ScopeV1, session: str, add_id: str | None,
        targets: Set[str], existing: Mapping[str, ForgetRewordV1],
        parts: Sequence[ForgetAddPartV1] | None = None,
    ) -> tuple[dict[str, ForgetRewordV1], int]:
        """Give a threatened memory its own support before admitting the final targets."""
        plans: dict[str, ForgetRewordPlanV1] = {}
        for row, piece, told, values in self._add_assertions(scope, session, add_id, parts):
            mid = row.memory_id
            if mid in plans or len(existing.keys() | plans.keys() | {mid}) > MAX_REWORDINGS:
                continue

            def contains(text: str, values: set[str] = values) -> bool:
                return any(shows(text, value) or code_forms(value, text) for value in values)

            # The final name scan can still mark a clean quote on an
            # unrelated row. Reserve its bytes even before that scan.
            wording = row.statement
            shared = content_terms(told) & content_terms(wording) - _ASKED_WORDS - _VALUE_STOP
            # An unrelated translation can share no literal words with
            # its source. Reserving its evidence need not rewrite its text.
            if contains(wording) or (mid in targets and not shared):
                cut = reworded_statement(wording, names={}, values=values)
                if cut and not contains(cut[0]) and shared & content_terms(cut[0]):
                    wording = cut[0]
                else:
                    try:
                        wording = canonical_statement(told)
                    except ValueError:
                        continue
            plans[mid] = ForgetRewordPlanV1(
                memory_id=mid, base_digest=statement_digest(row.statement),
                statement=wording, support=[[piece]],
                keywords=[word for word in row.keywords if not contains(word)])
        found, used = self._embedded(scope, plans) if plans else ({}, 0)
        return found, used

    def _outside_kept(
        self, spans: list[QuoteSpanV1], wordings: Mapping[str, ForgetRewordV1],
    ) -> list[QuoteSpanV1]:
        """Subtract only independently supported bytes, including from later name marks."""
        keeps = [span for w in wordings.values() for group in w.support for span in group]
        if not keeps:
            return spans
        return _with_names([], [
            part for span, text in zip(spans, self._quote_texts(spans), strict=True)
            for part in _held_parts(span, text, keeps)])

    def _distinct_head(
        self, statement: str, targets: Mapping[str, _Candidate], candidates: Sequence[_Candidate],
        binding: str | tuple[str, int], start: int, end: int,
    ) -> frozenset[ContentBindingDigest]:
        """Bind a common ending to the replacement only on proof from this Add."""
        if len(targets) == 1 and token_contained(statement, next(iter(targets.values())).statement):
            for row in candidates:
                head = distinct_name_head(statement, row.statement)
                if (head and row.memory_id not in targets
                        and self._bound_replacements([row], binding, start, end, {head})
                        and any(distinct_name_head(statement, text) == head
                                for text in self._quote_texts(row.quotes))):
                    return frozenset({self._writer.bind_content(SHADOW_PURPOSE, head)})
        return frozenset()

    def _bound_replacements(
        self, targets: Iterable[_Candidate], binding: str | tuple[str, int],
        start: int, end: int, asked: Set[str],
    ) -> set[str]:
        """Keep a new value supported only by the bound turn's replacement bytes."""
        kept: set[str] = set()
        with self._writer.write_scope():
            for row in targets:
                terms = content_terms(row.statement)
                if not row.quotes or (terms & asked) - _ASKED_WORDS:
                    continue
                values: set[str] = set()
                for span in row.quotes:
                    part = _user_evidence(self._writer, span.evidence_id)
                    if (part is None
                            or not start <= span.byte_start < span.byte_end <= end):
                        break
                    source = cast(Mapping[str, str | None], part["source_descriptor"] or {})
                    if isinstance(binding, tuple):
                        if binding != (part["request_id"], part["ordinal"]):
                            break
                    elif source.get("forget_turn_binding") != binding:
                        break
                    base = part["byte_start"]
                    text = part["text"].encode("utf-8")[
                        span.byte_start - base:span.byte_end - base].decode("utf-8")
                    values |= _value_words(text)
                else:
                    if terms & values:
                        kept.add(row.memory_id)
        return kept

    def _modifier(self, words: Sequence[str]) -> bool:
        """Whether the user's ``words`` ask to forget only a modifier of a thing of theirs
        (``asks_modifier``: "忘掉我的猫是橘猫"): only then does the plan keep a survivor about
        that thing (``ForgetIntentV1.modifier_only``); any other forget of "The user has an
        orange cat." forgets the possession."""
        return asks_modifier(words)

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
            replaced = {prior for memory_id in later
                        for revision in txn.pages(RevisionRows(memory_id=memory_id))
                        for prior in update_targets(txn, revision["object_id"])}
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

    def _quote_pieces(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """The readable pieces of the quotes: each one's text between the withheld ranges of
        its active part."""
        return quote_pieces(self._writer, quotes)

    def _quote_before(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """For each quote, the text of its active Evidence part right before it ("我的狗叫旺财，"
        of "是一只柯基"), as received (`original_evidence`), empty where that part
        is gone (`_unshown`)."""
        return quote_before(self._writer, quotes)

    def _quote_texts(self, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """Each quote's text, empty where its part is gone."""
        return quote_texts(self._writer, quotes)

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
            # A forget of the same request may have withheld these words already.
            text = canonical_statement(withheld_texts(self._writer, spans[:1])[0])
        if phrase is not None:
            return ForgetSeedV1(statement=text, embedding=list(phrase.raw),
                                embedding_space=phrase.space)
        writer = self._writer
        with writer.write_scope():
            row = writer.get_row("evidence", spans[0].evidence_id)
        if row is None:
            raise QuoteMemError("reference_missing", "A sentence to forget lies in no Evidence")
        return ForgetSeedV1(statement=text, embedding=row["embedding"],
                            embedding_space=row["embedding_space"])

    def _facts(self, spans: Sequence[QuoteSpanV1]) -> set[tuple[str, int, int]]:
        """The withheld sentences that state something, not a forget request."""
        return {(span.evidence_id, span.byte_start, span.byte_end) for span in spans
                if not self._quoted_request(span)}

    # Complete forget (explicit-request-v2) -----------------------------------------------
    def _complete_picks(
        self, scope: ScopeV1, statements: Sequence[str], targets: Mapping[str, _Candidate],
        summaries: Set[str], sender: Send, *, phrases: Sequence[_Phrase] = (),
        veto: Callable[[str, str], Exclusion | None] | None = None,
        skip: Mapping[tuple[str, int, int], bool] = MappingProxyType({}),
        after: int | None = None,
        told_after: Forgotten | None = None, memory_picks: bool = True,
        against_request: bool = False,
        partial: dict[str, _Candidate] | None = None,
        dependent: Mapping[str, str] | None = None,
        own: tuple[str | None, Sequence[ForgetAddPartV1]] | None = None,
        reading: Reading = "on", settled: Sequence[QuoteSpanV1] = (),
    ) -> _Picked:
        """A complete forget's second picks: the other memories and the sentences that state it.

        Probes are the requests, the targets' statements and what the targets quote. Every
        current memory outside the targets (summary-only ones aside, which ``_restating``
        judges) sharing ``CHAT_SCAN_SHARED`` terms with a target's statement is judged against
        it; one stating it or part of it is a target too, whatever its quotes. Every readable
        sentence of the user's Evidence that shares terms with a probe, assistant replies and
        other sessions included, is judged against each request, in ``CHAT_SCAN_CHUNKS`` picks
        and, as ``reading`` says, on: every one that may restate a probe (`_scan`) and that no
        memory quotes, and then while one of a request's last two picks names a sentence
        (`read_on`), as what follows stands farther from it. No reading shows more than
        ``MOST_READ`` or takes more than ``MOST_TAKEN``. The ``settled`` ones were read for
        earlier requests in the same words: with them, every other sentence may be read,
        whatever ``after`` is. The sentences picked, and every sentence that is one of these
        requests, are returned to withhold with the first forgotten memory. A sentence a target
        already quotes is left to that target's own forget.

        A complete prepare, and a complete in-chat forget, add the sentences of the Evidence
        parts near the requests' vectors (``phrases``). Each pick ``veto`` names a reason
        against, given the statement it was judged against and its text
        (`forget_match.exclusion`), is dropped. A sentence in ``skip`` (judged by an earlier
        wave of the same prepare, which named it or not) is not judged again; with ``after``
        (the in-chat forget of a request its forget by statement already handled), only
        memories changed and Evidence ingested after that commit are read; with ``told_after``
        (that forget by statement's request and confirmation time), what the user told again
        after it as their own statement, restating it, is left. Without ``memory_picks`` (a
        forget by memory id) only the sentences are judged. With ``against_request`` (a request
        for a detail), the other memories are judged against the request itself, not
        a target's statement: one that only says the thing exists or names it ("The user has
        a cat." beside "The user's orange cat is named bob.") states no value of the detail.

        Returns:
            The further memory targets, the sentences to withhold, the judge calls, every
            sentence judged or taken (each with the requests that took it), the memories
            judged and not taken, the sentences left open: they may restate a probe and no pick
            had a place for them, no cut had one, or the votes were split over them; and the
            others past the pages that ended the reading.
        """
        quoted = [span for row in targets.values() for span in row.quotes]
        probes = [*statements, *(row.statement for row in targets.values()),
                  *self._quoted(scope, quoted)]
        since = None if settled else after
        requests, shown, near, past = self._scan(
            scope, statements, probes, quoted, phrases=phrases, after=since,
            told_after=told_after, own=own, settled=settled)
        near, held = _quoted_apart(near, (
            row for row in self._memories(scope, after=since) if row.memory_id not in summaries))
        sentences, near, past = ([entry for entry in entries if _key(entry[0]) not in skip]
                                 for entries in (shown, near, (*held, *past)))
        others = [row for row in self._memories(scope, after=after)
                  if row.memory_id not in targets and row.memory_id not in summaries
                  and (told_after is None
                       or not relearns(self._tolds(row), told_after, row.statement))]
        jobs: list[tuple[str, str, list[_Candidate] | list[tuple[QuoteSpanV1, str]]]] = []
        judging: set[str] = set()
        # What a target about someone else too says of them is not asked (`_shared`), so no
        # other memory is judged to state it.
        beside = self._shared(scope, list(targets), _AskedPerson(_people_asked(statements)))
        for statement in dict.fromkeys(row.statement for row in targets.values()
                                       if memory_picks and row.memory_id not in beside):
            if not against_request:
                if shared := _shared_terms(statement, others):
                    jobs.append(("memory", statement, shared))
                continue
            shared = [row for row in _shared_terms(statement, others)
                      if row.memory_id not in judging]
            judging |= {row.memory_id for row in shared}
            jobs += [("memory", asked, shared) for asked in statements if shared]
        named_of = {statement: dict(skip) for statement in statements}
        jobs += [("sentence", statement, list(page)) for statement in named_of
                 for page in batched(sentences, MAX_FORGET_CANDIDATES)]
        requests, unseen = requests[:MOST_TAKEN], requests[MOST_TAKEN:]
        taken = [_Judged(span, text, None, True) for span, text in zip(
            requests, self._quote_texts(requests), strict=True)]

        def decide(job: tuple[str, str, list[_Candidate] | list[tuple[QuoteSpanV1, str]]]
                   ) -> ForgetPickV1:
            _, statement, rows = job
            texts = [row.statement if isinstance(row, _Candidate) else row[1] for row in rows]
            return pick_targets(statement, texts, sender, rounds=_rounds, minimal=False)

        def read(jobs: Sequence[tuple[
                str, str, list[_Candidate] | list[tuple[QuoteSpanV1, str]]]]) -> list[ForgetPickV1]:
            with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                    thread_name_prefix="quotemem-chat-forget") as pool:
                futures = [pool.submit(contextvars.copy_context().run, decide, job)
                           for job in jobs]
                found = [future.result() for future in futures]
            for (_, statement, rows), pick in zip(jobs, found, strict=True):
                named = named_by_one(pick)
                for i, row in enumerate(rows):
                    if isinstance(row, tuple):
                        named_of[statement][_key(row[0])] = i in named
            return found

        def asking() -> list[str]:
            """The requests that a further page may still find something of."""
            return [statement for statement, named in named_of.items() if (
                len(last := [named[key] for key in order if key in named][-SCAN_AFTER:])
                < SCAN_AFTER or any(last))]

        order = [_key(span) for span, _ in shown]
        further_on = len(jobs)
        decided = read(jobs) if jobs else []
        ends = reading_ends()
        room = MOST_READ - len(skip.keys() | order) * len(named_of)
        while (reading != "start" and (
                still := list(named_of) if near else asking() if past and reading == "on" else [])
               and time.monotonic() < ends
               and sum(sum(named.values()) for named in named_of.values()) < MOST_TAKEN):
            size = min(room // len(still), SCAN_AFTER if not near else max(
                MAX_FORGET_CANDIDATES,
                MAX_JUDGE_CONCURRENCY * MAX_FORGET_CANDIDATES // len(still)))
            if size <= 0:
                break
            page = (near or past)[:size]
            further = [("sentence", statement, list(rows)) for statement in still
                       for rows in batched(page, MAX_FORGET_CANDIDATES)]
            try:
                decided += read(further)
            except QuoteMemError as error:
                if error.code != "provider_unavailable":
                    raise
                break
            jobs += further
            order += (_key(span) for span, _ in page)
            room -= len(page) * len(still)
            if near:
                near = near[size:]
            else:
                past = past[size:]
        beyond = [span for span, _ in past]
        unseen += (span for span, _ in near)
        if reading == "on" and asking():
            beyond, unseen = [], [*unseen, *beyond]
        memories: dict[str, _Candidate] = {}
        seen: set[str] = set()
        spans: dict[tuple[str, int, int], QuoteSpanV1] = {}
        judged: dict[tuple[str, int, int], _Judged] = {}
        takers: dict[tuple[str, int, int], set[int]] = {}
        divided: dict[tuple[str, int, int], QuoteSpanV1] = {}
        for at, ((kind, judged_against, rows), pick) in enumerate(zip(jobs, decided, strict=True)):
            chosen = {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
            named, split = named_by_one(pick), left_split(pick)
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
                    seen.add(row.memory_id)
                    if i in chosen and why is None:
                        if (pick.roles[i] == PART and not against_request and dependent
                                and dependent.get(row.memory_id) == judged_against):
                            continue
                        memories.setdefault(row.memory_id, row)
                        if partial is not None and pick.roles[i] == PART:
                            partial[row.memory_id] = row
                elif isinstance(row, tuple):
                    span = row[0]
                    if (why == "negated" and own and own[0] and pick.roles[i] == "same_fact"
                            and _voted_repeat(pick, i)
                            and (claim := _reply_claim(judged_against, text, span))):
                        with self._writer.write_scope():
                            source = original_evidence(self._writer, span.evidence_id)
                        if (source is not None and source["role"] == MESSAGE_ROLE_ASSISTANT
                                and source["request_id"] == own[0]):
                            span, text = claim
                            why = None
                    key = (span.evidence_id, span.byte_start, span.byte_end)
                    target = i in chosen and why is None
                    if target:
                        spans[key] = span
                        takers.setdefault(key, set()).add(statements.index(judged_against))
                    elif i in split - chosen and (
                            veto is None or veto(judged_against, text) is None):
                        divided[key] = span
                    if key not in judged or target:
                        calls = pick.stages[0].calls if pick.stages else 0
                        judged[key] = _Judged(span, text, pick.roles[i], target, why,
                                              nomination=statements.index(
                                                  judged_against) if i in named else None,
                                              named=i in named,
                                              voted=target and _voted_repeat(pick, i),
                                              primary=pick.primary[i] if pick.primary else (),
                                              calls=calls, voteless=(
                                                  reading == "once" and at >= further_on))
        picked = [spans[key] for key in sorted(spans)]
        room = MOST_TAKEN - len(requests)
        unseen += [*picked[room:], *(span for key, span in divided.items() if key not in spans)]
        return (list(memories.values()), [*requests, *picked[:room]],
                sum(pick.calls for pick in decided),
                [*taken, *(replace(entry, asked=frozenset(takers.get(key, ())), unnamed=frozenset(
                    statement for statement, named in named_of.items() if named.get(key) is False))
                           for key, entry in judged.items())],
                seen - set(memories), unseen, beyond)

    def local_memory_remains(self, scope: ScopeV1, outcome: ForgetOutcome) -> list[RemainRef]:
        """Check the committed scope, including Adds since prepare, without asking the judge.

        The ordinary verdict still scans strict values and names. Treat every candidate
        the sentence scan or relearn comparison would send to a judge as unresolved.
        A replay only has the receipt, so reopen the controller's tombstones.
        """
        writer = self._writer
        with writer.write_scope():
            read_seq = scope_seq(writer, scope)
            times = dict.fromkeys(outcome.tombstone_ids, 0)
            if not times:
                txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                times = {row["object_id"]: 0 for row in txn.pages(
                    ForgetTombstoneRows(forget_run_id=outcome.controller_run_id))}
            stones = self._stones(scope, times)
        if (not stones or len(times) != outcome.receipt.internal_retention.tombstones
                or any(stone.unit is None for stone in stones)):
            # The selected memory is gone: this names no row, but a check without an answer.
            return [RemainRef("memory_head", "memory_head", "unchecked")]
        words = [stone.statement for stone in stones]
        phrases = [_Phrase(unit, stone.raw, stone.space) for stone in stones
                   if (unit := stone.unit) is not None]
        # A different person's fact can share the topic ("bike model"). Only its
        # own exact sentence can be cleared with it. A shared value or a close
        # paraphrase still needs review, whatever the recorded subject.
        own = all(stone.entity_id == USER for stone in stones)
        mentions = _value_test(words)
        other: dict[tuple[str, int, int], str] = {}
        remains: list[RemainRef] = []
        terms = [content_terms(word) for word in words]
        for row in self._memories(scope, past=True):
            vector = row.unit if any(row.vector) else None
            if (vector is None or any(phrase.space != row.space for phrase in phrases)
                    or mentions(row.statement)):
                remains.append(RemainRef("memory_head", row.memory_id, "unchecked"))
                continue
            score = max(cosine(phrase.vector, vector) for phrase in phrases)
            profile = calibration(row.space)
            if (own and row.other_only and score < profile.same(CLAUSE_COSINE)
                    and one_clause(row.statement.rstrip(".。"))):
                other.update((_key(span), row.statement) for span in row.quotes)
            elif score >= profile.cross(DENSE_FLOOR) or _restates(row.statement, terms):
                remains.append(RemainRef("memory_head", row.memory_id, "unchecked"))
        requests, sentences, *missed = self._scan(
            scope, words, words, (), phrases=phrases, local_others=other,
            local_value=mentions)
        refs = {span.evidence_id for span, _ in sentences}
        refs.update(span.evidence_id for span in requests)
        remains.extend(RemainRef("evidence", ref, "unchecked") for ref in sorted(refs))
        if more := sum(map(len, missed)):
            remains.append(RemainRef("evidence", "evidence", "unchecked", more))
        if scope_seq(writer, scope) != read_seq:
            remains.append(RemainRef("evidence", "evidence", "unchecked"))
        return remains

    def _id_restatements(
        self, scope: ScopeV1, targets: Sequence[MemorySnapshotV2 | _Stone], taken: Set[str],
        spans: Sequence[QuoteSpanV1], judged: Sequence[_Judged], *, clauses: bool = False,
    ) -> MemorySentences:
        """Protect other memories before withholding sentence picks, changes and echoes.

        A vote about the whole sentence cannot establish what a separate quote within it
        says: read each citation alone. One that does not tell the fact stays. One that does
        is withheld, unless its memory tells the fact itself: that memory stays by the
        person's choice, with its sentence, and the answer names it. With ``clauses``, a
        sentence one clause of which tells the fact loses that clause (`_told_beside`).
        """
        if not spans:
            return MemorySentences((), tuple(judged))
        others = self._owner.citing_heads(scope, {span.evidence_id for span in spans})
        citations: dict[str, list[tuple[MemorySnapshotV2, QuoteSpanV1]]] = {}
        for key, head in others.items():
            if key not in taken:
                for quote in head.quote_spans:
                    citations.setdefault(quote.evidence_id, []).append((head, quote))
        votes = {_key(entry.span): entry for entry in judged}
        statements = [target.statement for target in targets]
        along = [head.statement for head in self._heads(scope, sorted(taken)).values()]
        cuts: list[QuoteSpanV1] = []
        kept: list[_Judged] = []
        for span, sentence in zip(spans, self._quote_texts(spans), strict=True):
            beside = _told_beside(span, sentence, statements, along) if clauses else []
            vote = votes.get(_key(span))
            same = vote is not None and vote.role == "same_fact"
            keeps = [quote for head, quote in citations.get(span.evidence_id, ())
                     if _overlaps(span, [quote]) and not any(
                         id_quote(target, head, *self._quote_texts([quote]), same_fact=same)
                         and not id_quote(target, head, head.statement, same_fact=same)
                         for target in targets)]
            if not keeps:
                cuts.extend(_held_parts(span, sentence, beside))
                continue
            parts = _held_parts(span, sentence, [*keeps, *beside]) if sentence else []
            cuts.extend(part for part in parts if not _overlaps(part, keeps))
            if vote is not None and vote.target:
                # Keep just the surviving citations visible to interactive reads.
                # A mixed sentence can contain both a repeat and a kept quote.
                if not parts:
                    votes[_key(span)] = replace(vote, target=False, asked=frozenset())
                else:
                    for quote in keeps:
                        if span.byte_start <= quote.byte_start and quote.byte_end <= span.byte_end:
                            text, = self._quote_texts([quote])
                            kept.append(_Judged(quote, text, vote.role, False))
        return MemorySentences(tuple(cuts[:MAX_RESTATING_SPANS]), (*votes.values(), *kept),
                               open=tuple(cuts[MAX_RESTATING_SPANS:]))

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
        judge read, so what it kept stays found (`remember_memory_plan`). A sentence
        shared with another memory loses only the bytes that memory does not quote
        (``_id_restatements``).

        Without the judge, what the word rules withhold is enough only when no sentence the
        judge would have read still names a forgotten value once it is withheld
        (``_beyond_the_words``).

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
            _, spans, _, judged, _, left, past = self._complete_picks(
                scope, statements, rows, summaries, self._pick_sender(), veto=exclusion,
                memory_picks=False)
        except QuoteMemError as error:
            if error.code != "provider_unavailable":
                raise
            spans, judged, left, past, unjudged = [], [], None, [], error
        named = [*(part for entry in judged if not entry.target and entry.excluded is None
                   for part in _naming_clauses(entry.span, entry.text, naming)),
                 *self._naming_sentences(scope, naming)]
        taken = [span for row in self._rows(scope, chain) for span in row.quotes]
        copies: list[QuoteSpanV1] = []
        echoes = self._echoes(scope, [*quotes, *taken, *spans, *named], values,
                              sources=rows.values(), copied=copies)
        if left is None:
            left = self._beyond_the_words(
                scope, statements, rows, [*quotes, *taken, *named, *echoes], naming)
        if left is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not read what tells the fact") from unjudged
        named_keys = {_key(span) for span in named}
        result = self._id_restatements(
            scope, list(self._heads(scope, list(rows)).values()), {*rows, *chain},
            list({_key(span): span for span in (*spans, *named, *echoes)}.values()),
            [entry for entry in judged if _key(entry.span) not in named_keys], clauses=True)
        admitted = set(result.spans)
        return replace(result, copies=tuple(span for span in copies if span in admitted),
                       open=(*left, *result.open),
                       search=TopicSearchV1.quiet(len(judged), len(past)))

    def _beyond_the_words(self, scope: ScopeV1, statements: Sequence[str],
                          rows: Mapping[str, _Candidate], withheld: Sequence[QuoteSpanV1],
                          values: Sequence[str]) -> list[QuoteSpanV1] | None:
        """The sentences past the bound of what a judge of ``statements`` would read
        (``_scan``), for a forget without the judge. None when one it would read still names
        one of the forgotten ``values`` (``forget_admission.names_value``) once ``withheld``
        is, or is in a script no value is in, which no word rule reads: the forget may not go
        then."""
        quoted = [span for row in rows.values() for span in row.quotes]
        probes = [*statements, *(row.statement for row in rows.values()),
                  *self._quoted(scope, quoted)]
        _, sentences, *unseen = self._scan(scope, statements, probes, quoted)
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
                return None
        return [span for span, _ in chain.from_iterable(unseen)]

    def _naming_sentences(self, scope: ScopeV1, words: Sequence[str], *,
                          forgotten: Sequence[str] = ()) -> list[QuoteSpanV1]:
        """The clauses of every readable sentence of the scope, the user's and the assistant's,
        that name a value of ``words`` as one replaced, ended or left (``_naming_clauses``, with
        what the targets forget: ``forgotten``): a complete forget withholds them whether or
        not its judge read the sentence ("Since the move I go climbing at a gym near West Lake
        instead of playing badminton." shares only the value word with the user's "I play
        badminton every Saturday morning")."""
        cuts = SentenceReader(self._writer, request_sentences, _asks_complete)
        rows = self._active_parts(scope)
        found: list[QuoteSpanV1] = []
        for row in rows:
            text: str = row["text"]
            held = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            for start, end, asking in cuts(row):
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                last = row["byte_start"] + len(text[:end].encode("utf-8"))
                sentence = text[start:end]
                if _covered(first, last, held) or asking:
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
                values: Sequence[str], *, sources: Iterable[_Candidate],
                copied: list[QuoteSpanV1] | None = None) -> list[QuoteSpanV1]:
        """The clauses of the assistant's replies, in the sessions of the Evidence a complete
        forget withholds (``withheld``), that say nothing but the forgotten fact
        (``forget_admission.echoes``): "Shanghai" of "Shanghai, noted." once "I live in
        Shanghai." is forgotten, never "数据平台开发很有意思" for a forgotten interview at
        青川数据. Such an echo states the fact as the user's sentence did;
        a reply saying more is the judge's to read, as every sentence is. A clause already
        withheld, or inside ``withheld``, is left out. A whole identifier from a taken
        statement can be repeated by any role, in any session. Withhold just its bytes
        outside quotes. The verdict reports copies that support a separate memory."""
        taken = {row.memory_id: row for row in sources}
        statements = {mid: row.statement for mid, row in taken.items()}
        identifiers = {key for source in statements.values() for key in copied_identifiers(source)}
        numeric = {mid: code for mid, text in statements.items() if (code := _single_code(text))
                   and code.isdecimal() and 3 <= len(code) < 8}
        credentials = {mid: numeric[mid] for mid, head in self._heads(scope, list(numeric)).items()
                       if CREDENTIALS in head.sensitivity_classes}
        codes = set(credentials.values())
        quoted: dict[str, list[tuple[int, int]]] = {}
        if identifiers or codes:
            for memory in self._memories(scope, past=True):
                for quote in memory.quotes:
                    quoted.setdefault(quote.evidence_id, []).append(
                        (quote.byte_start, quote.byte_end))
        writer = self._writer
        with writer.write_scope():
            sessions = {row["session_id"] for evidence_id in {span.evidence_id
                                                              for span in withheld}
                        if (row := original_evidence(writer, evidence_id)) is not None}
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                          scope_id=scope.scope_id))
                    if _active_evidence(row) and (identifiers or codes or (
                        row["kind"] == "assistant_message" and row["session_id"] in sessions))]
        # A bare number can be a room. Only a reply to the very message
        # supplying the credential is bound, and only when the entire
        # exchange contains that one user message and its bare echoes.
        supports = {span.evidence_id: code for mid, code in credentials.items()
                    for span in taken[mid].quotes if span in withheld}
        bound: dict[tuple[str, str], str] = {}
        if supports:
            turns: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for row in rows:
                turns.setdefault((row["session_id"], row["request_id"]), []).append(row)
            for key, turn in turns.items():
                users = [part for part in turn if not _reply_evidence(part)]
                if len(users) != 1 or users[0]["role"] != MESSAGE_ROLE_USER:
                    continue
                user = users[0]
                code = supports.get(user["object_id"])
                if (code and _single_code(user["text"]) == code
                        and all(part is user or part["text"].strip() == code for part in turn)):
                    bound[key] = code
        planned: dict[str, list[tuple[int, int]]] = {}
        for span in withheld:
            planned.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        found: list[QuoteSpanV1] = []
        copies: dict[tuple[str, ...], dict[str, list[QuoteSpanV1]]] = {}
        for row in rows:
            text: str = row["text"]
            held = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            held += planned.get(row["object_id"], [])
            if identifiers or codes:
                occupied = held + quoted.get(row["object_id"], [])
                for key, low, high in identifier_spans(text):
                    if key not in identifiers:
                        continue
                    first = row["byte_start"] + len(text[:low].encode("utf-8"))
                    last = first + len(text[low:high].encode("utf-8"))
                    if not any(first < end and start < last for start, end in occupied):
                        found.append(QuoteSpanV1(evidence_id=row["object_id"],
                                                 byte_start=first, byte_end=last))
                        if copied is not None:
                            copied.append(found[-1])
                # A short number is not an identifier on its own. Only
                # bind an unquoted, single-value exchange echoed by the
                # user, assistant and tool in the same Add. Other matches
                # stay readable for the strict remainder check.
                for width in {len(code) for code in codes}:
                    for code, low, high in short_value_spans(text, codes, width=width):
                        if any(c.isdecimal() for c in text[:low] + text[high:]):
                            continue
                        first = row["byte_start"] + len(text[:low].encode())
                        last = first + len(text[low:high].encode())
                        if any(first < end and start < last for start, end in occupied):
                            continue
                        if (_reply_evidence(row)
                                and bound.get((row["session_id"], row["request_id"])) == code):
                            found.append(QuoteSpanV1(evidence_id=row["object_id"],
                                                     byte_start=first, byte_end=last))
                            if copied is not None:
                                copied.append(found[-1])
                            continue
                        # Repetition alone can be a shared room number.
                        # Only bind a result with a field boundary before
                        # the number and a reported outcome after it.
                        prefix, outcome = text[:low].split(), text[high:].strip()
                        if not prefix or not prefix[-1].endswith(":") or not content_terms(outcome):
                            continue
                        key = (row["session_id"], row["request_id"], code, prefix[-1], outcome)
                        copies.setdefault(key, {}).setdefault(row["role"], []).append(
                            QuoteSpanV1(evidence_id=row["object_id"],
                                        byte_start=first, byte_end=last))
            if row["kind"] != "assistant_message" or row["session_id"] not in sessions:
                continue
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
        for roles in copies.values():
            if {MESSAGE_ROLE_USER, MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_TOOL} <= roles.keys():
                found.extend(chain.from_iterable(roles.values()))
                if copied is not None:
                    copied.extend(chain.from_iterable(roles.values()))
        return found

    def _quoted_request(self, span: QuoteSpanV1) -> bool:
        """Whether a sentence span is a forget request (a complete forget reads the ``agent``
        mode's forms too: "别记我小时候住哪了")."""
        writer = self._writer
        with writer.write_scope():
            row = original_evidence(writer, span.evidence_id)
        if row is None:
            return False
        raw = row["text"].encode("utf-8")
        return is_request(raw[span.byte_start - row["byte_start"]:
                              span.byte_end - row["byte_start"]].decode("utf-8", "replace"),
                          complete=True)

    def _verified_sequences(self, plan: ForgetPlanV2, *, plugin: bool = False) -> set[int]:
        """The tombstone sequences this Add's own verified erasures wrote.

        A reused tombstone retains its earlier sequence, so the Add must still
        check its replacement against that independent forget.
        """
        if (plan.from_add == plugin or (not plugin and plan.state != VERIFIED)
                or plan.read_tombstone_seq is None
                or plan.receipt is None or plan.receipt.statement is None):
            return set()
        with self._writer.write_scope():
            sequences = {ForgetReceiptV3.model_validate(self._writer.read_logical(
                outcome.receipt_ref, "receipt").model_dump(mode="json")).tombstone_seq
                for outcome in plan.receipt.statement.outcomes
                if outcome.outcome in (VERIFIED, "taken_whole")
                and outcome.receipt_ref is not None}

        return {seq for seq in sequences if seq > plan.read_tombstone_seq}

    def _entries(self, written: Sequence[_Candidate], parts: Iterable[Mapping[str, object]], *,
                 arrived: bool = False, rests: bool = False) -> list[_Entry]:
        """What a relearn check judges: each memory, then each readable sentence of each
        active Evidence part, with its text, unit vector and space (a sentence's: its part's)
        and what each says as the user's own statement (`_tolds`, `told_quote`; ``arrived``:
        `_Part.of`). With ``rests`` also what is readable of the sentences some words of which
        are hidden (`_rests`): one hidden fact is no reason not to read the others."""
        rest: list[_Entry] = [
            (row, row.statement, row.unit if row.vector else None, row.space,
             self._tolds(row, arrived=arrived))
            for row in written]
        for part in parts:
            if not _active_evidence(part):
                continue
            embedding = cast(Sequence[float], part["embedding"])
            unit = unit_vector(embedding) if any(embedding) else None
            readable = _Part.of(part, arrived=arrived)
            space = cast(str, part["embedding_space"])
            found = [(span, text, text, unit) for span, text in self._readable(part)]
            if rests:
                # A part hidden before it was embedded has the vector of its rest. A later
                # withholding leaves the vector of the words it took.
                rested = unit if all(
                    held["reason"] == "forgotten_value"
                    for held in cast(list[dict[str, object]], part["withheld_spans"])) else None
                found += [(span, " ".join(text.split()), text, rested)
                          for span, text in self._rests(part)]
            for span, read, text, vector in found:
                rest.append(((span, read), text, vector, space,
                             [told_quote(readable, span.byte_start, span.byte_end, asserts)]))
        return rest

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
            runs = self._runs_of(rows)
            for row in opened_tombstones(writer, rows):
                run = runs.get(row["forget_run_id"], {})
                stone = _Stone(
                    row["statement"], tuple(row["embedding"]), row["embedding_space"],
                    max(row["created_at"], times[row["object_id"]]), row["entity_id"],
                    scope_id=row["scope_id"], object_id=row["object_id"],
                    ran=run.get("created_at"), topic=only_names(run, row["statement"]))
                if stone.statement and (stone.statement not in found
                                        or stone.when > found[stone.statement].when):
                    found[stone.statement] = stone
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

    def _withheld_now(self, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
        """The spans a forget withholds now."""
        with self._writer.write_scope():
            return [span for span in spans if self._forget_withheld(span)]

    def _plan_words(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                    record: _PlanRecord) -> ForgetSeedV1 | None:
        """The user's words of a confirmation's fact with their vector, as its forget of a
        bundled target tombstones them (`_bundle_seed`): the words its prepare kept sealed in
        its record with the vector it read (`_remember_kept`), else a bundle's ``statement``;
        without a kept vector, the words are embedded once (`_words_seed`). None without words
        or a vector, the embedder failing with one of ``_SEED_FALLBACK`` included.

        Raises:
            QuoteMemError: the embedder's other failures.
        """
        kept = record.words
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

    def _prepared_claim_spans(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, record: _PlanRecord,
    ) -> list[QuoteSpanV1]:
        """Read late Evidence against the sealed claim at its original read point.

        The kept sequence exists only for a bound fact or value reading. The
        existing sweep still owns incomplete attempts and their tombstones.
        """
        words = record.words
        if self.source_before is not None:
            return []
        if record.read_seq is None or words is None or len(request.targets) != 1:
            return []
        target = request.targets[0]
        rows = self._rows(scope, [target.memory_id])
        if not rows:
            return []
        try:
            ask = self._writer.withheld_seal().open_words(
                scope.scope_id, str(request.plan_binding), words.statement)
        except QuoteMemError:
            return []
        raw, space = words.embedding, words.embedding_space
        phrases = [_Phrase(unit_vector(raw), tuple(raw), space)] if (
            raw is not None and space is not None) else []
        _, _, _, judged, _, _, _ = self._complete_picks(
            scope, [ask], {target.memory_id: rows[0]}, frozenset(), self._pick_sender(),
            phrases=phrases, veto=exclusion, after=record.read_seq, memory_picks=False)
        verified = [entry.span for entry in judged
                    if entry.target and entry.role == "same_fact"]
        verified.extend(self._late_bound_mailbox(scope, ask, record, rows[0], judged, verified))
        return verified

    def _late_bound_mailbox(
        self, scope: ScopeV1, ask: str, record: _PlanRecord, target: _Candidate,
        judged: Sequence[_Judged], verified: Sequence[QuoteSpanV1],
    ) -> list[QuoteSpanV1]:
        """Read the one literal address the plan's value digest binds to its target.

        Egress masks addresses before a pick. The target's validated statement
        grounds the full address. Keep bytes outside that exact value readable.
        """
        mailbox = self._bound_mailbox(record.named, target)
        if mailbox is None:
            return []
        late = [entry.span for entry in judged if exclusion(ask, entry.text) is None]
        return [
            span for span in self._value_token_spans(scope, [mailbox])
            if any(entry.evidence_id == span.evidence_id
                   and entry.byte_start <= span.byte_start < span.byte_end <= entry.byte_end
                   for entry in late)
            and not any(entry.evidence_id == span.evidence_id
                        and entry.byte_start <= span.byte_start < span.byte_end <= entry.byte_end
                        for entry in verified)
        ]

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

    def _plan_text(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                   record: _PlanRecord) -> str | None:
        """The user's words of a confirmation's fact as `_plan_words` reads them: those its
        prepare kept sealed in its record, else a bundle's ``statement``."""
        kept = record.words
        if kept is None:
            return request.statement
        try:
            return self._writer.withheld_seal().open_words(
                scope.scope_id, str(request.plan_binding), kept.statement)
        except QuoteMemError:
            return request.statement

    @staticmethod
    def _naming_seed(words: str | None, told: Sequence[str],
                     vector: Callable[[], ForgetSeedV1 | None]) -> ForgetSeedV1 | None:
        """The name a request for it, or for all of who or what its ``words`` name, asks
        ("忘掉瑞金医院")
        as a tombstone of its own (``ForgetIntentV1.naming``): "A
        thing is named 瑞金医院." under an entity of its own, with the words' vector
        (``vector``, `_plan_words`'s or a phrase's), so a later Add withholds the name. None
        without words (a request for a fact, "forget that I work at 瑞金医院", gives none: by
        design it forgets no name),
        for words no statement of ``told`` (what the forget takes) shows as a name
        (`asked_name`), or without a vector."""
        if words is None:
            return None
        name = asked_name(words, told)
        statement = None if name is None else naming_statement(name)
        seed = None if statement is None else vector()
        if statement is None or seed is None:
            return None
        return ForgetSeedV1(statement=statement, embedding=seed.embedding,
                            embedding_space=seed.embedding_space, entity_id=new_ulid())

    def _tolds(self, row: _Candidate, *, arrived: bool = False) -> list[Told | None]:
        """What each support group of a memory says as the user's own statement
        (`relearn.group_told`; ``arrived``: `_Part.of`)."""
        writer = self._writer
        with writer.write_scope():
            parts = {span.evidence_id: embedded_original(writer, span.evidence_id)
                     for span in row.quotes}
        return [group_told(
            ((None if (part := parts[row.quotes[index].evidence_id]) is None
              else _Part.of(part, arrived=arrived),
              row.quotes[index].byte_start, row.quotes[index].byte_end)
             for index in group), asserts) for group in row.groups]

    @classmethod
    def _readable(cls, part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str]]:
        """The sentences of an Evidence part that no withheld range meets, with their text."""
        return ((span, text) for span, text, whole in cls._sentence_rests(part) if whole)

    @classmethod
    def _rests(cls, part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str]]:
        """The other sentences of an Evidence part that still say something, with blanks for
        what is withheld."""
        return ((span, text) for span, text, whole in cls._sentence_rests(part)
                if not whole and clause_words(text))

    @staticmethod
    def _sentence_rests(part: Mapping[str, object]) -> Iterator[tuple[QuoteSpanV1, str, bool]]:
        """The sentences of an Evidence part, each with its readable text and whether no
        withheld range meets it."""
        text = cast(str, part["text"])
        base = cast(int, part["byte_start"])
        held = [(cast(int, span["byte_start"]), cast(int, span["byte_end"]))
                for span in cast(list[dict[str, object]], part["withheld_spans"])]
        # A semicolon separates requests but can join two parts of one reply sentence.
        # Keep those parts together for the vote, retaining the original byte coordinates.
        boundaries = (text.replace(";", ",").replace("；", "，")
                      if _reply_evidence(part) else text)
        for start, end in request_sentences(boundaries):
            first = base + len(text[:start].encode("utf-8"))
            last = base + len(text[:end].encode("utf-8"))
            cuts = [(max(first, low), min(last, high)) for low, high in held
                    if first < high and low < last]
            yield (QuoteSpanV1(evidence_id=cast(str, part["object_id"]), byte_start=first,
                               byte_end=last),
                   readable_text(text[start:end], first, cuts) if cuts else text[start:end],
                   not cuts)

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
        current = self._memories(scope)
        groups = grouped_quotes(self._writer, (row.quotes for row in current), scope)
        for row, texts in zip(current, groups, strict=True):
            if not texts or len(texts) != len(row.quotes) or not all(
                    is_request(text, complete=True) for text in texts) or any(
                    _states_new(row.statement, text) for text in texts):
                continue
            if any(statement == own or statement.endswith(f": {own}")
                   for text in texts for own in map(asked_part, requested(text, complete=True))
                   for statement in asked):
                found.append(row)
        return found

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
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            reading = self._owner.reading(txn)
            for place in reading.naming(words):
                item, snapshot = reading.items[place], reading.snapshot(place)
                if (item["object_id"] not in targets and item["lifecycle_state"] != "erased"
                        and snapshot.entity_id in subjects and reading.readable(place) and any(
                            names_replaced(snapshot.statement, asked, unsure=False)
                            and not other_subject(asked, snapshot.statement)
                            for asked in words)):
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
        with writer.write_scope():
            return dict(self._owner.reading(TxnRows(
                writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")).whole(_current))

    def _current_statement_keys(self, scope: ScopeV1) -> set[str]:
        """The exact case-folded statements already current in the scope."""
        return {row.statement.casefold() for row in self._memories(scope)}

    def _memories(self, scope: ScopeV1, *, after: int | None = None,
                  past: bool = False) -> list[_Candidate]:
        rows = self._all_memories(scope, after=after, past=past)
        return rows if self._reach is None else [r for r in rows if self._eligible(r.quotes)]

    def _all_memories(self, scope: ScopeV1, *, after: int | None = None,
                      past: bool = False) -> list[_Candidate]:
        """The scope's current (``p_mem``) memories, in id order; with ``after``, only those a
        transaction after that ``commit_seq`` changed; with ``past``, the past ones whose
        head is readable (``p_ver``) too, which the memory list shows as past."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            if after is None:
                return list(self._owner.reading(txn).whole(_listed if past else _live))
            read = readability(txn)
            query = MemoryTableRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                                    after_commit_seq=after)
            changed = [(item, head, MemorySnapshotV2.model_validate(head["snapshot"]))
                       for item, head in txn.heads(txn.pages(query), sources=True)
                       if head is not None]
            return [_candidate(head, snapshot) for item, head, snapshot in changed
                    if read.p_mem(item["lifecycle_state"], snapshot) or (
                        past and item["lifecycle_state"] != "erased" and read.p_ver(snapshot))]

    def _quoted(self, scope: ScopeV1, quotes: Sequence[QuoteSpanV1]) -> list[str]:
        """The text of every quote that lies in the scope's Evidence, in order."""
        return scoped_quote_texts(self._writer, scope, quotes)

    def _leftovers(self, scope: ScopeV1, cover: Sequence[QuoteSpanV1],
                   names: Set[tuple[str, str]] = frozenset(),
                   ties: Mapping[str, frozenset[str]] | None = None,
                   told: Sequence[str] | None = None,
                   within: Within | None = None,
                   requests: Sequence[str] | None = None,
                   residue: Set[str] | None = None,
                   modifier: bool = False,
                   sentences: Sequence[QuoteSpanV1] = (),
                   participants: Set[str] = frozenset(),
                   agreed: Mapping[str, str] = MappingProxyType({})) -> list[_Candidate]:
        """The scope's live memories known only from what the user asked to forget.

        - A memory of ``agreed`` that still says what both votes called asked, current or past
          and whatever became of its quotes: a forget may take only the sentence it rests on,
          and withheld bytes hide a quote, never the statement. One the votes did not call
          asked stays, its quote masked.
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
        # A bare name quoted in a sentence the forget withheld as stating the fact is its residue
        # as one a forgotten memory quotes is (``sentences``).
        naming_cover: dict[str, list[tuple[int, int]]] = {}
        for span in (*cover, *sentences):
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
            reading = self._owner.reading(txn)
            read = reading.reads()
            live = [(item, head, reading.snapshot(place)) for place, (item, head) in enumerate(
                        zip(reading.items, reading.heads, strict=True))
                    if head is not None and item["lifecycle_state"] != "erased"]
            about = _told(snapshot for _, _, snapshot in live
                          if read.p_ver(snapshot) and not naming_only(snapshot))
            known = {entry.name for _, _, snapshot in live
                     for entry in given_naming(snapshot.naming)}
            tied = names_tied((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
                              for _, _, snapshot in live)
            for item, head, snapshot in live:
                if agreed.get(item["object_id"]) == snapshot.statement:
                    found.append(_Candidate(item["object_id"], head["object_id"],
                                            head["content_hash"], snapshot.statement,
                                            tuple(snapshot.quote_spans)))
                    continue
                if not snapshot.quote_spans or not read.p_ver(snapshot):
                    continue
                # With the user's words, a bare name is residue unless it stays
                # (`bare_name_stays`); a confirmation takes those its prepare named.
                bare = naming_only(snapshot) and (
                    not bare_name_stays(snapshot, requests, known, facts, tied,
                                        told=snapshot.entity_id in about,
                                        participant=item["object_id"] in participants)
                    if requests is not None else residue is None
                    or item["object_id"] in residue)
                # A survivor kept on its own clause ("The user has a tabby cat." after
                # "The user's tabby cat is named Pixel.") shares the forgotten statement's
                # description but shows none of what it says of it.
                # A rewording already showed none of it (``ForgetOwner``).
                restates = _privacy_requote(head) and not self._reworded_head(head) and any(
                    _restates(snapshot.statement, [terms]) and (
                        same := support_words(snapshot.statement) & _said(
                            statement, snapshot.statement, modifier=modifier))
                    # Over a Han quote, another person's name restates no forgotten one
                    # ("A person is named 小王." after "A person is named 小李."), nor
                    # does one that only names them over any quote (`names_apart`).
                    and not names_apart(statement, snapshot.statement)
                    and not (names_another(statement, snapshot.statement) and not all(
                        text.isascii() for text in self._quote_texts(
                            list(snapshot.quote_spans))))
                    # Nor does a word of its own person's name ("Xiao Li is a designer."
                    # after "Xiao Wang is the user's colleague.").
                    and not same <= own_name_terms(txn, [statement], snapshot)
                    for statement, terms in stones)
                if restates and names and ties and _kept_namesake(
                        writer, head["object_id"], names, ties):
                    restates = False
                if not restates and (not bare or not all(
                        self._forget_withheld(span, naming_cover)
                        for span in snapshot.quote_spans)):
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
            rows = list(txn.pages(TombstoneRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, after_tombstone_seq=0)))
            runs = self._runs_of(rows)
            for row in opened_tombstones(writer, rows):
                run = runs.get(row["forget_run_id"], {})
                topic = only_names(run, row["statement"])
                stone = _Stone(
                    row["statement"], tuple(row["embedding"]), row["embedding_space"],
                    row["created_at"], row["entity_id"], scope_id=row["scope_id"],
                    object_id=row["object_id"], tombstone_seq=row["tombstone_seq"],
                    ran=run.get("created_at"), topic=topic,
                    told=withheld_words(writer, scope.scope_id, row, topic=topic))
                if stone.statement and (stone.statement not in found
                                        or stone.when > found[stone.statement].when):
                    found[stone.statement] = stone
        return list(found.values())

    def _runs_of(
        self, tombstones: Iterable[Mapping[str, Any]],
    ) -> dict[str, Mapping[str, Any]]:
        """The forget Runs of some tombstones, by their ids."""
        writer = self._writer
        ids = dict.fromkeys(str(row["forget_run_id"]) for row in tombstones)
        writer.read_ahead("run", ids)
        return {key: run for key in ids if (run := writer.get_row("run", key)) is not None}

    def _near(self, stone: _Stone) -> Callable[[str], bool] | None:
        """Whether what a text says instead of ``stone``'s value lies near one of the values it
        keeps (`value_near`): the user's own words embedded by the workspace's embedder, the
        tombstone's sealed vectors opened only when asked (``store.forget_values``). None
        without an embedder."""
        embedder, writer = self._embedder, self._writer
        if embedder is None:
            return None
        return value_near(
            lambda texts: workspace_embedding(writer, embedder, texts),
            lambda: stored_values(writer, stone.scope_id, stone.object_id)
            if stone.object_id else None)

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
        row = original_evidence(self._writer, span.evidence_id)
        if row is None or not _active_evidence(row):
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
        rewordings: Sequence[ForgetRewordV1] = (), participants: Set[str] = frozenset(),
        agreed: Mapping[str, str] = MappingProxyType({}),
    ) -> int:
        """Forget every memory known only from what was forgotten
        (`_leftovers`, ``cover`` the quotes of the memories just forgotten, growing with each
        memory the cascade forgets), up to ``CASCADE_ROUNDS`` passes; how many were
        forgotten. A memory the judge kept may be one of them (a name only the forgotten
        sentence told): the caller reports it. ``enforces`` is the relearn check's
        (`_forget`): the cascade of an Add that only restated forgotten facts forgets
        nothing new either. A confirmation forgets only the memories its prepare named
        (``allowed``): another one stays as the forget left it. A memory of ``agreed``, with the
        statement both votes called asked, goes if it still says it; a confirmation passes
        none, as its prepare only predicted what it listed. ``names`` are the names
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
                                                   requests, residue, modifier, sentences,
                                                   participants, agreed)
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
                if naming_only(snapshot) for entry in given_naming(snapshot.naming)}
            if grown != names:
                names = grown
                leftovers = left(names, reworded)
            done = 0
            # What is left only from the forgotten facts goes together: two of them may
            # rest on the same words.
            with self._owner.listing(row.memory_id for row in leftovers):
                for row in leftovers:
                    target = ForgetStatementTargetV1(
                        memory_id=row.memory_id, expected_revision_id=row.revision_id,
                        expected_content_hash=IntegrityDigest(row.content_hash))
                    # It is forgotten for its support alone: its own value is not, so no
                    # memory that replaced it goes with it.
                    if self._forget(scope, authorize(), session_id, target, enforces=enforces,
                                    support_only=True, modifier=modifier, rewordings=rewordings,
                                    ).outcome == VERIFIED:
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
                if (shared := _sharing(statement, summaries)
                    or _shared_terms(statement, summaries))]  # no spaces part Chinese words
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
            for i, row in enumerate(shared):
                if _voted_repeat(pick, i):
                    found.add(row.memory_id)
        return found, sum(pick.calls for pick in decided)

    def _summaries(self, scope: ScopeV1) -> list[_Candidate]:
        """The scope's current overviews (`_overviews`) not yet withdrawn. One that also covers
        what was told after the request still tells what was told before it."""
        stored = self._writer.get_control(f"forget_withdrawn:{scope.scope_id}")
        withdrawn: frozenset[str] = frozenset() if stored is None else frozenset(
            ForgetWithdrawnV1.model_validate(stored["value"]).memory_ids)
        return [row for row in self._overviews(scope) if row.memory_id not in withdrawn and (
            self._reach is None or any(map(self._reach.before, row.quotes)))]

    def _overviews(self, scope: ScopeV1) -> list[_Candidate]:
        """The scope's current memories of a summary-only origin, withdrawn ones included. Each
        quotes a whole session, so it is never a candidate of a request asked in chat: a doubt
        about it would hold back every memory of that session."""
        writer = self._writer
        with writer.write_scope():
            return list(self._owner.reading(TxnRows(
                writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")).whole(_summing))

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

    def _no_requests(self, scope: ScopeV1, rows: Iterable[_Candidate]) -> list[_Candidate]:
        """These memories without the records of a forget request (`requests_only`)."""
        writer, listed = self._writer, list(rows)
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            places: dict[int, int] = {}
            if writer.scope_readings().made(txn):
                reading = self._owner.reading(txn)
                for index, row in enumerate(listed):
                    place = reading.place(row.memory_id)
                    if place is not None and (
                            reading.items[place]["current_revision_id"] == row.revision_id):
                        places[index] = place
                kept = dict(zip(places, reading.sourced(
                    list(places.values()), _requests), strict=True))
            else:
                kept = {}
        others = [index for index in range(len(listed)) if index not in kept]
        kept |= zip(others, requests_only(
            writer, (listed[index].quotes for index in others),
            (scope.scope_kind, scope.scope_id)), strict=True)
        return [row for index, row in enumerate(listed) if not kept[index]]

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
        rows = [row for row in found.values() if self._eligible(row.quotes)]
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

    def _sender(self, effort: ReasoningEffort) -> Send:
        """The pick's sender at ``effort``."""
        binding = self._judge_binding().model_copy(update={"reasoning_effort": effort})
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
    def _lost(
        self, scope: ScopeV1, before: Set[str], kept: Set[str],
        wordings: Sequence[ForgetRewordV1 | ForgetRewordPlanV1] = (),
    ) -> tuple[set[str], list[ForgetStatementAffectedV1]]:
        """What a complete forget did to the memories readable ``before`` it.

        Returns the memories no longer readable that the forget's plan did not keep, each a
        removal of the fact (a target, a memory the cascade forgot, or one whose only support
        stated the fact and is withheld now), and the kept ones it changed all the same, each
        ``forgotten`` when its memory is gone or erased and ``unreadable`` otherwise,
        and each memory it reworded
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
        active = current_parts()
        protected = {ob.memory_id for ob in active[0].obligations} if active else set[str]()
        affected += [ForgetStatementAffectedV1(
                         memory_id=wording.memory_id,
                         effect="requoted" if wording.memory_id in protected else "reworded")
                     for wording in sorted(wordings, key=lambda wording: wording.memory_id)
                     if wording.memory_id in before and wording.memory_id in current
                     and current[wording.memory_id].statement == wording.statement
                     and (wording.support or wording.base_digest
                          != statement_digest(wording.statement))]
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


def forget_pick_sender(
    provider: StructuredInferenceProvider, binding: InferenceBindingV1,
    bind: Callable[[str, object], ContentBindingDigest], *, thinking: bool = False,
    timeout_ms: int = FORGET_PICK_TIMEOUT_MS, hedge_seconds: float | None = None,
    once: bool = False,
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
        once: Disable provider retries for a single receipt check.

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
                                                rewordings=_rewordings(message), receipt=once)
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
                "max_attempts": 1, "max_read_timeouts": None,
            } if once else {
                "max_read_timeouts": FORGET_PICK_MAX_READ_TIMEOUTS,
            }),
            reasoning_effort=binding.reasoning_effort,
            thinking="disabled" if thinking else None,
        )
        if hashlib.sha256(request.messages[0].content.encode("utf-8")).hexdigest() != digest:
            raise QuoteMemError("binding_mismatch", "The forget pick changed its pinned prompt")
        request = forget_thinking.apply(request)
        try:
            output = provider.infer(request).output
        except QuoteMemError as error:
            if error.code not in _VOTE_ERRORS:
                raise
            return None
        if isinstance(output, ForgetPickClassifyV1 | ForgetPickRemaindersV1 | ForgetPickTellsV1):
            return output
        return None

    if binding.provider == "openai":
        hedge_seconds = forget_thinking.hedge_seconds(hedge_seconds)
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


# Helpers that only the other parts of `StatementForget` read.
__all__ = [
    "_Since",
    "_by_old_clauses",
    "_close",
    "_correction_targets",
    "_decline_undivided",
    "_dependent_identities",
    "_grounded_part_edit",
    "_in_context",
    "_independent_scope",
    "_keep_wordings",
    "_listed_request",
    "_note_ran",
    "_old_parts",
    "_other_losses",
    "_outer",
    "_part_context",
    "_part_scope",
    "_protect_scope",
    "_ran_here",
    "_takes_sentence",
    "_tells_scope",
    "_unrelated_heads",
    "_value_shown",
]
