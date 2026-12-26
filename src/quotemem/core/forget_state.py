"""The durable forget Controls: the bound intent and the erasure fence plan.

``intent:{scope}:{principal}:forget:{binding}:{ulid}`` holds one prepared
selection; the atomic admission consumes it in the transaction that
installs ``erasure:{scope}:{controller}``. The fence carries the frozen plan
inputs: the selected memory, the stating spans S, the tombstones of
D, the post-bump epochs and the phase a restart resumes from. Parsing a value
authorizes nothing; the Writer-side owner (`store/forget_run.py`) rechecks
every row each batch reads.

A forget of sentences selects no memory: a fact the user stated that no
memory states is forgotten by its sentences alone. Its intent and fence name no memory,
S is exactly the selected sentences, and its one tombstone is the ``ForgetSeedV1`` the
selection froze (the user's words of the fact and their vector), so a later restatement
is checked against it as against any forgotten statement.

A complete forget of a memory that bundles the fact asked with an unrelated one carries a seed too:
the user's words of the fact. Its tombstone stands for the head's statement, so a later Add may
teach the unrelated fact again while a restatement of the forgotten one is still checked against the
user's words; the memory's earlier statements keep their own tombstones.

An active intent that expired (``ForgetOwner.expire_intents``, or the first admission that
finds it expired) keeps no seed: it becomes ``expired``, keeping only its
``selection_digest``.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self, cast

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from quotemem.core.entities import EntityRef, QuoteSpanV1, SealedBytesV1, WholeCut
from quotemem.core.forget import MAX_FORGET_SOURCES, MAX_FORGET_TOMBSTONES, ForgetCountsV1
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_receipts import ForgetChangedV1
from quotemem.core.forget_reword import MAX_REWORDINGS
from quotemem.core.identity import ULID, ArtifactId, PrincipalId, ScopeId
from quotemem.core.semantic import EmbeddingVector
from quotemem.core.statement import (
    MAX_KEYWORD_CHARS,
    MAX_KEYWORDS,
    MAX_MEMORY_SPANS,
    MAX_STATEMENT_CHARS,
    MAX_SUPPORT_GROUPS,
    MAX_TOMBSTONE_SOURCES,
    HexDigest,
    canonical_statement,
)
from quotemem.core.technical_types import ContentDigest, NonNegativeInt, Timestamp
from quotemem.store.metadata import OpaqueIdSpec, StrictModel


def _optional_array(value: object) -> object:
    """``_array``, None kept."""
    return None if value is None else _array(value)


def _array(value: object) -> object:
    """Accept JSON arrays without relaxing strict element validation."""
    return tuple(cast(list[object], value)) if isinstance(value, list) else value

MAX_FORGET_SPANS = 4_096
"""The forgotten span set S a fence may carry; a larger S is ``budget_exceeded`` before writes."""
MAX_FORGET_ENTITIES = 512
"""Entities whose anchoring the forgotten memory may have held (erasure candidates)."""
MAX_FORGET_ARTIFACTS = 16_384
"""Retention-unit Artifacts (with their manifest parts) one forget deletes."""
MAX_FORGET_CONTROLS = 4_096
"""Retention-unit Controls (``judge_output`` locators) one forget deletes."""
MAX_FORGET_RECALLS = 16_384
"""Search deliveries (``recall`` rows) one forget deletes."""
MAX_FORGET_CHAIN = 64
MAX_FORGET_KEPT_LISTED = 512
"""The most memories a forget's intent records its prepare named (``ForgetIntentV1.listed``)."""
"""Memories the selected one ended by ``correct`` or ``retract``, transitively, that one forget
takes with it; a longer chain is ``budget_exceeded`` before writes."""
CONVERSATION_PURPOSE: Final = "source-conversation"
"""Binds the same scoped handle for reading, erasure and replay."""
MAX_RESTATING_SPANS = 256
"""Restating sentences one intent adds to its S (`ForgetIntentV1.restating_spans`)."""
MAX_INTENT_REQUESTS = 34
"""The forget requests one intent names (``ForgetIntentV1.requests``): two for each request
of an Add (``MAX_CHAT_FORGETS``: its own key and the plugins' reading of it), two for a
statement confirmation."""
INTENT_TTL_MS = 10 * 60 * 1000
"""A prepared forget intent's lifetime; confirmation after it is ``intent_expired``."""

_Local = Annotated[ULID, OpaqueIdSpec("local")]


class ReplyEchoV1(StrictModel):
    """The exact sentence and forgotten fact paired by the Add's relearn review."""

    span: QuoteSpanV1
    tombstone: _Local


class ForgetSeedV1(StrictModel):
    """The tombstone a forget of sentences writes: what the user asked to
    forget, in the user's words, and its vector in the workspace's embedding space.

    No version states the fact, so the seed stands for one: its tombstone is the user's
    primary entity's, a state without time. Like every tombstone it is never readable.
    """

    model_config = ConfigDict(frozen=True)
    echoes: Annotated[tuple[ReplyEchoV1, ...], BeforeValidator(_array),
                      Field(exclude_if=lambda value: not value)] = ()
    statement: Annotated[str, Field(min_length=1, max_length=MAX_STATEMENT_CHARS)]
    embedding: EmbeddingVector
    embedding_space: Annotated[str, Field(min_length=1, max_length=1024)]
    entity_id: Annotated[
        EntityRef, OpaqueIdSpec("local"), Field(exclude_if=lambda value: value == "user"),
    ] = "user"
    """The tombstone's primary entity: the user's for a forget of sentences, the bundling
    head's for a bundled memory; left out when the user's."""
    left: Annotated[str | None, Field(min_length=1, max_length=MAX_STATEMENT_CHARS,
                                      exclude_if=lambda value: value is None)] = None
    """What the tombstone says where it may not say ``statement``: the words with a mark in
    place of each value of privacy data (``ForgetOwner._as_left``). The forget itself works
    with ``statement`` until it ends. Fixed when its intent is issued; left out otherwise."""
    stated: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """Whether ``statement`` is what a memory said and not the words of a request. The
    tombstone says it too (``ForgetValuesV1.stated``)."""

    with_message: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """Whether a replayed statement went only with its message."""
    bearer: Annotated[ULID | None, OpaqueIdSpec("local"),
                      Field(exclude_if=lambda value: value is None)] = None
    """The bearer of a name in a replayed statement, even if no memory of them remains."""

    @property
    def stone(self) -> str:
        """The statement of the seed's tombstone."""
        return self.left or self.statement

    @model_validator(mode="after")
    def canonical(self) -> Self:
        if any(canonical_statement(text) != text for text in (self.statement, self.stone)):
            raise ValueError("A forget seed keeps a canonical statement")
        return self


_Support = Annotated[
    tuple[Annotated[tuple[QuoteSpanV1, ...], Field(min_length=1, max_length=MAX_MEMORY_SPANS),
                    BeforeValidator(_array)], ...],
    Field(max_length=MAX_SUPPORT_GROUPS), BeforeValidator(_array),
]


class ForgetRewordV1(StrictModel):
    """A complete forget's planned rewording of a memory that tells the forgotten detail beside
    other facts (``core/forget_reword.py``): the statement it reads once the detail is gone,
    that statement's vector in the workspace's embedding space, the support it rests on and
    the keywords it keeps.

    The prepare plans it against everything the confirmation withholds (``ForgetOwner.
    admit_rewordings``): ``support`` is the groups of the memory's quotes, whole or in readable
    parts, that none of the plan's forgets withholds and that carry the new statement;
    ``keywords`` are the memory's keywords showing nothing forgotten. The first forget of the
    plan tombstones the present wording (``base_digest``, the planned head's
    ``statement_digest``) and writes the new statement as the memory's next head on that
    support, once it checks it again (``ForgetOwner._admit_wording``); otherwise the memory
    is left as the plan's withholding leaves it. ``tie`` is the tie the statement names the
    forgotten name's bearer by ("the user's wife"), the only words it may share with what is
    forgotten. The statement shows nothing forgotten, so it may be kept."""

    model_config = ConfigDict(frozen=True)
    memory_id: _Local
    base_digest: Annotated[HexDigest, OpaqueIdSpec("digest")]
    statement: Annotated[str, Field(min_length=1, max_length=MAX_STATEMENT_CHARS)]
    embedding: EmbeddingVector
    embedding_space: Annotated[str, Field(min_length=1, max_length=1024)]
    support: _Support = ()
    keywords: Annotated[tuple[Annotated[str, Field(min_length=1, max_length=MAX_KEYWORD_CHARS)],
                              ...], Field(max_length=MAX_KEYWORDS), BeforeValidator(_array)] = ()
    tie: Annotated[str | None, Field(max_length=256, exclude_if=lambda value: value is None)] = None
    substitution: Annotated[
        tuple[Annotated[tuple[Annotated[int, Field(ge=0, le=MAX_STATEMENT_CHARS)],
                              Annotated[int, Field(ge=0, le=MAX_STATEMENT_CHARS)],
                              Annotated[str, Field(min_length=1, max_length=64)]],
                        BeforeValidator(_array)], ...] | None,
        Field(max_length=64, exclude_if=lambda value: value is None), BeforeValidator(_array),
    ] = None
    """A rewording by span substitution (``forget/substitute.py``): the head statement's
    replaced character ranges and their placeholder keys. The Writer recomputes it from the
    head and admits the rewording only when it equals ``statement``."""

    @model_validator(mode="after")
    def canonical(self) -> Self:
        if canonical_statement(self.statement) != self.statement:
            raise ValueError("A rewording keeps a canonical statement")
        return self


_Rewordings = Annotated[
    tuple[ForgetRewordV1, ...],
    Field(max_length=MAX_REWORDINGS, exclude_if=lambda value: not value),
    BeforeValidator(_array),
]


class ForgetIntentV1(StrictModel):
    """One prepared, bounded forget selection.

    ``active`` until the atomic admission consumes it; the consumed value
    names its controller so a repeated confirm returns the original admission.
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    state: Literal["active", "consumed", "expired"]
    scope_id: Annotated[ScopeId, OpaqueIdSpec("local")]
    principal_id: Annotated[PrincipalId, OpaqueIdSpec("local")]
    session_token: ContentDigest
    memory_id: _Local | None
    """The selected memory; None for a forget of sentences."""
    kept_projection: ContentDigest | None = Field(default=None, exclude_if=lambda v: v is None)
    """Keyed binding of the already judged quote projections on a consumed by-ID intent."""
    expected_revision_id: _Local | None
    selection_digest: ContentDigest
    local_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """The caller chose a by-ID check without provider calls, including on a retry."""
    erase_epoch: NonNegativeInt
    read_seq: Annotated[NonNegativeInt | None,
                        Field(exclude_if=lambda value: value is None)] = None
    """The ``commit_seq`` read with ``erase_epoch``, before the selection was read."""
    read_tombstone_seq: Annotated[NonNegativeInt | None,
                                  Field(exclude_if=lambda value: value is None)] = None
    """The scope's ``tombstone_seq`` read with ``erase_epoch``."""
    issued_at: Timestamp
    expires_at: Timestamp
    controller_run_id: _Local | None = None
    restating_spans: Annotated[
        tuple[QuoteSpanV1, ...],
        Field(max_length=MAX_RESTATING_SPANS, exclude_if=lambda value: not value),
        BeforeValidator(_array),
    ] = ()
    """Sentences that restate what is forgotten without being cited by the memory's versions
    (``ForgetOwner.prepare``'s ``restating``): admission adds them to S, so the forget
    withholds them with the rest. Empty for every forget but a complete forget's, and then
    left out of the stored value. A forget of sentences selects exactly these."""
    seed: Annotated[ForgetSeedV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """A forget of sentences' tombstone, or the user's words of the fact a
    bundled memory is forgotten for; None, and left out, otherwise. A consumed
    intent drops it: the fence carries it on, the intent keeps only the
    ``selection_digest`` that binds it. An expired one drops it too."""
    naming: Annotated[ForgetSeedV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """The name a request for all of who or what a name names asked ("A thing is named
    Ruijin Hospital.", under an entity of its own, with the request's vector): admission
    writes it as one more tombstone, counted and listed nowhere (``ForgetOwner._naming_row``),
    so a later Add withholds the name (``core/forgotten_names``). Only a version the forget
    tombstones (its own, or the present wording of one it rewords) showing the name makes it
    written, and not when one of the forget's own or a stored tombstone gives the name already
    or an entity bears it. None, and left out, for every other forget; a consumed or expired
    intent drops it as it drops ``seed``."""

    enforces: Annotated[Timestamp | None, Field(exclude_if=lambda value: value is None)] = None
    """When the forget this one enforces was admitted (the ``agent`` mode): the
    relearn check withholding a restatement of an already forgotten fact (an assistant echo)
    forgets nothing new, so the forget shadow keeps the stamps of the terms it holds and
    stamps a term it adds with this time, not with now; the user's own restatement after
    that forget still lifts them. None, and left out, for every other forget."""
    allowed: Annotated[tuple[_Local, ...] | None, Field(
        max_length=MAX_FORGET_KEPT_LISTED, exclude_if=lambda value: value is None),
        BeforeValidator(_optional_array)] = None
    """What a complete forget may take besides the base links: the memories the forget
    judge confirmed state or presuppose the forgotten fact (``forget_pick.tells``), among
    those a word rule nominated; None, and left out, for a forget whose chain is the base
    one."""
    listed: Annotated[tuple[_Local, ...] | None, Field(
        max_length=MAX_FORGET_KEPT_LISTED, exclude_if=lambda value: value is None),
        BeforeValidator(_optional_array)] = None
    """What the prepare named it takes or changes: an admission whose chain takes a memory
    outside it refuses (``operation_conflict``); None, and left out, when unbounded."""
    companions: Annotated[tuple[_Local, ...], Field(
        max_length=MAX_FORGET_CHAIN, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """Other selected head revisions: of this page of a confirmed statement, or the further
    whole items of the consent, which go in the same forget."""
    consent: Annotated[ConsentV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """The closed list this forget is bound to (``core/forget_consent.py``): the admission
    refuses a plan that takes, rewords or withholds anything it does not name
    (``consent_exceeded``). None, and left out, for a forget prepared without one."""
    deletes: Annotated[tuple[_Local, ...] | None, Field(
        max_length=MAX_FORGET_CHAIN, exclude_if=lambda value: value is None),
        BeforeValidator(_optional_array)] = None
    """A user deletion's page (``agent.admin``'s ``delete_user``): the other memories of the
    user this forget takes with its memory, as its chain, in place of the chain its links and
    replacers give; None, and left out, for every other forget."""
    support_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A forget of a memory only for its support, which other forgets withheld (a complete
    forget's cascade): it takes its base links and no replacer, since its own value is
    not forgotten; left out when False."""
    modifier_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A forget the user asked for a modifier alone of a thing of theirs ("forget that my
    cat is orange",
    ``forget_admission.asks_modifier``): a survivor about that thing keeps what does not show
    the modifier (``ForgottenCitation.modifier``), at admission as at the deletion stage; left
    out when False."""
    rewordings: _Rewordings = ()
    """The memories the forget rewords instead of taking (``ForgetRewordV1``): a complete
    forget's; the fence carries them on and a consumed intent drops them. Left out when
    empty."""
    asked: Annotated[tuple[ContentDigest, ...], Field(
        max_length=MAX_KEYWORDS, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """The keyed digests (``SHADOW_PURPOSE``) of the shadow names of the values the user asked
    to forget, when the request shows a value of a statement naming more than one: the forget
    shadow takes only these of such a statement's names, never the value the user kept
    ("Hangzhou" of "The user moved from Hangzhou to Shanghai." for "forget that I lived in
    Shanghai"). A consumed intent drops them; left out when empty."""
    name_asked: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """Whether the user asked to forget a name (``forget_match.asks_name``): of what the
    forget withholds, a rewording then reads only the name's words as forgotten
    (``ForgetOwner._wording_words``). Left out when False."""
    requests: Annotated[tuple[ContentDigest, ...], Field(
        max_length=MAX_INTENT_REQUESTS, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """The keyed digests of the forget requests it is run for
    (``StatementForget._request_tags``): a statement confirmation's plan and the request the
    plan was prepared for, or an in-chat forget's requests. Its targets', its sentences' and
    its cascade's forgets carry them, and the consumed intent keeps them, so a confirmation
    of the same request finds every forget that request ran. Left out when empty, as for
    every other forget."""

    conversation: ContentDigest | None = Field(default=None, exclude_if=lambda v: v is None)
    single_messages: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """The cut takes messages the person deleted one by one, not the whole ``conversation``
    they lie in. Left out when False."""
    seed_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A forget of no sentence and no memory that writes its seed's tombstone alone (a complete
    confirmation's tombstone of a fact whose target another forget took first,
    ``ForgetOwner.prepare_seed``): nothing readable changes. Left out when False."""
    sources: Annotated[tuple[_Local, ...], Field(
        max_length=MAX_TOMBSTONE_SOURCES, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """The Evidence a seed alone's tombstone cites (``seed_only``): where the fact's target was
    told. Left out when empty, as for every other forget."""

    @model_validator(mode="after")
    def consumed_names_controller(self) -> Self:
        if (self.state == "consumed") != (self.controller_run_id is not None):
            raise ValueError("Only a consumed intent names its controller")
        if self.kept_projection is not None and (
                self.controller_run_id is None or self.memory_id is None or self.local_only):
            raise ValueError("Only a consumed by-ID check binds kept projections")
        if self.conversation is not None and (
                self.memory_id or self.seed or self.seed_only or self.rewordings or self.naming):
            raise ValueError("A conversation cut takes only whole message parts")
        if self.single_messages and self.conversation is None:
            raise ValueError("Deleted messages name their conversation")
        if (self.memory_id is None) != (self.expected_revision_id is None) or (
                self.memory_id is None and bool(self.restating_spans) == self.seed_only) or (
                self.memory_id is None and self.state == "active" and self.seed is None
                and self.conversation is None) or (
                self.seed_only and self.memory_id is not None) or (
                bool(self.sources) != self.seed_only):
            raise ValueError("An intent selects an Item at its head, or sentences with a seed")
        if self.companions and (self.memory_id is None or self.deletes is not None or (
                self.consent is None and (self.listed is None or self.enforces is None))):
            raise ValueError("A statement page requires a fixed selection and cutoff")
        if self.state == "expired" and (self.seed is not None or self.naming is not None):
            raise ValueError("An expired intent keeps no seed")
        if self.expires_at <= self.issued_at:
            raise ValueError("A forget intent must expire after it is issued")
        return self


MAX_FORGET_SHADOW_TERMS: Final = 4096
"""Name keys, and topic keywords, one scope's forget shadow holds at most (the oldest go)."""
MAX_SHADOW_TOPIC_TERMS: Final = 8
"""Terms one shadow topic keyword holds at most."""


class ForgetShadowV1(StrictModel):
    """What the scope's forgotten facts were about, as keyed digests: ``forget_shadow:{s}``.

    Every forget (so also each target of an in-chat forget) adds the name terms and
    topic keywords of the versions it tombstones, a forget of sentences those
    of its seed (``recall_agent.shadow_terms``), each term as the workspace's keyed digest
    ``forget-shadow-term``; nothing of what they say is copied. The interactive Search
    drops the hits they mark (``recall_agent.forget_shadowed``);
    the bench Search never reads it.
    """

    names: Annotated[list[ContentDigest], Field(max_length=MAX_FORGET_SHADOW_TERMS)]
    topics: Annotated[
        list[Annotated[list[ContentDigest],
                       Field(min_length=1, max_length=MAX_SHADOW_TOPIC_TERMS)]],
        Field(max_length=MAX_FORGET_SHADOW_TERMS),
    ]
    name_times: Annotated[list[Timestamp], Field(max_length=MAX_FORGET_SHADOW_TERMS,
                                                 exclude_if=lambda value: not value)] = []
    """When a complete forget (``explicit-request-v2``, the ``agent`` Add mode) last added
    each name, in ``names`` order; empty (left out) in every other mode. The interactive
    Search does not shadow with a name what the user stated again in their own words after
    it (``ingestion/relearn.py``)."""
    topic_times: Annotated[list[Timestamp], Field(max_length=MAX_FORGET_SHADOW_TERMS,
                                                  exclude_if=lambda value: not value)] = []
    """The same for each topic keyword, in ``topics`` order."""

    @model_validator(mode="after")
    def validate_shadow(self) -> Self:
        """Require sorted, unique names, topics and topic terms, and some content."""
        if self.names != sorted(set(self.names)):
            raise ValueError("Shadow names are sorted and unique")
        if any(topic != sorted(set(topic)) for topic in self.topics) or (
                self.topics != sorted({tuple(topic): topic for topic in self.topics}.values())):
            raise ValueError("Shadow topics are sorted and unique")
        if not self.names and not self.topics:
            raise ValueError("A forget shadow names something")
        if (self.name_times or self.topic_times) and (
                len(self.name_times) != len(self.names)
                or len(self.topic_times) != len(self.topics)):
            raise ValueError("Shadow times name every name and topic")
        return self


ErasurePhase = Literal[
    "admitting", "admitted", "deleted", "purged", "scanned", "scrubbed", "receipted",
]
"""Fence installed (step a); admission effects committed; memory deletion committed;
retention records deleted; final scan bound; withheld bytes filled and sealed; receipts
written, which releases the fence."""


class ErasureFenceV1(StrictModel):
    """The scope's single erasure fence and its frozen forget plan.

    Attributes:
        phase: Where a restart resumes (`ForgetOwner.resume`).
        controller_run_id / worker_run_id: The global controller and the
            scoped destructive worker admitted.
        memory_id: The selected memory; the final scan proves it and its retention rows gone. None
            for a forget of sentences, whose S is the selected sentences and whose
            one tombstone is ``seed``'s.
        chain_ids: The memories the selected one ended by ``correct`` or ``retract``,
            transitively, in id order: a correction or retraction that changed
            the primary anchor created a new memory, so these are the selected
            memory's earlier versions. D, S and the final scan cover them like the selected memory.
        reworded_ids: The surviving memories whose head a forgotten correction reworded,
            in id order: outside the chain, the versions they had before that
            rewording join D, and their head's own groups stay readable.
        intent_key: The consumed intent.
        spans: S, the stating spans: every span of every support group of every
            non-erased version, less the phrase a surviving readable naming memory
            of that version's primary entity quotes as its own support and less a
            bare name a neutral-type-only naming memory of a non-user entity quotes,
            and less the quote of a detail keeper (an owner- or user-anchored naming
            memory of an entity the version states a different detail of),
            unless that would leave a group with nothing withheld. Sensitive naming
            heads keep nothing on any path; a bare name or a detail keeper keeps
            nothing when any forgotten version has a sensitivity class
            (``plan_stating_spans``).
        tombstone_ids: One tombstone per element of D (reused or created).
        created_tombstone_ids: The subset admission created.
        entity_ids: Entities the memory's versions anchored (erasure candidates).
        erase_epoch / tombstone_seq / scope_seq / commit_seq: The values after admission.
        counts: Accumulated effects; the final scan recounts what it can prove.
        spans_done: How many spans of S the batches withheld.
        dependents_after: The last memory, in id order, whose dependent
            compensation committed; the next batch starts after it.
        expired_after: The last pending candidate, in id order, whose expiry
            committed; the next expiry batch starts after it.
        cancelled_owner_run_id: The live Add owner whose finalize lease admission
            cancelled, or None. Deletion settles its cohort before the
            memory's own rows leave.
        trim_dependents: Whether deletion may keep a dependent readable on the readable
            quotes of one of its groups (``trimmed_support``): admission sets it
            when no forgotten version has a sensitivity class.
        artifacts / controls: The deleted positions' retention records,
            frozen with the deletion of their rows.
        recalls: The Search deliveries that returned a deleted memory or an
            Evidence row of S, frozen with the same deletion; the
            fence bars every delivery of the scope from admission on.
            ``purged`` counts the Artifacts, then the Controls, then these
            deliveries the batches deleted.
        scan_digest / prepare_ref / final_ref / index_ref: Bound by the scan and release;
            ``index_ref`` is the controller's ``result_ref``.
        scrub_after: The last Evidence part, in id order, whose withheld bytes the
            scrub step filled and sealed; the next batch starts after it.
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    state: Literal["active"] = "active"
    phase: ErasurePhase
    scope_id: Annotated[ScopeId, OpaqueIdSpec("local")]
    controller_run_id: _Local
    worker_run_id: _Local
    memory_id: _Local | None
    chain_ids: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_CHAIN), BeforeValidator(_array),
    ] = ()
    reworded_ids: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_CHAIN), BeforeValidator(_array),
    ] = ()
    intent_key: Annotated[str, Field(min_length=1, max_length=512)]
    spans: Annotated[
        tuple[QuoteSpanV1, ...], Field(max_length=MAX_FORGET_SPANS), BeforeValidator(_array),
    ]
    late_reviews: Annotated[
        tuple[ContentDigest, ...], Field(max_length=MAX_RESTATING_SPANS,
                                         exclude_if=lambda value: not value),
        BeforeValidator(_array),
    ] = ()
    tombstone_ids: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_TOMBSTONES), BeforeValidator(_array),
    ]
    created_tombstone_ids: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_TOMBSTONES), BeforeValidator(_array),
    ]
    entity_ids: Annotated[
        tuple[Annotated[EntityRef, OpaqueIdSpec("local")], ...],
        Field(max_length=MAX_FORGET_ENTITIES), BeforeValidator(_array),
    ]
    erase_epoch: NonNegativeInt
    tombstone_seq: NonNegativeInt
    scope_seq: NonNegativeInt
    commit_seq: NonNegativeInt
    counts: ForgetCountsV1
    sealed_gates: SealedBytesV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    """Bound assertion indexes for the admitting phase, including after a restart."""
    shadow: ForgetShadowV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    """The scope's forget shadow as this forget leaves it, until its first effects are written:
    a forget that is refused before that leaves none."""
    replay_at: Annotated[Timestamp | None, Field(exclude_if=lambda value: value is None)] = None
    """Original cutoff for tombstones, including after a resumed rebuild."""
    changed: ForgetChangedV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    """What the forget changes for a reader, compared at its admission; left out for a user's
    deletion."""
    spans_done: NonNegativeInt = 0
    dependents_after: _Local | None = None
    expired_after: _Local | None = None
    cancelled_owner_run_id: _Local | None = None
    trim_dependents: bool = False
    kept_keywords: Annotated[tuple[_Local, ...], Field(
        max_length=MAX_FORGET_CHAIN, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """The surviving memories that keep keywords the forget would drop, since the Writer refused
    to write them without (``ForgetOwner._rekey_dependents``); left out when empty."""
    artifacts: Annotated[
        tuple[Annotated[ArtifactId, OpaqueIdSpec("local")], ...],
        Field(max_length=MAX_FORGET_ARTIFACTS), BeforeValidator(_array),
    ] = ()
    controls: Annotated[
        tuple[Annotated[str, Field(min_length=1, max_length=512)], ...],
        Field(max_length=MAX_FORGET_CONTROLS), BeforeValidator(_array),
    ] = ()
    recalls: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_RECALLS), BeforeValidator(_array),
    ] = ()
    purged: NonNegativeInt = 0
    scan_digest: ContentDigest | None = None
    prepare_ref: Annotated[str, OpaqueIdSpec("local")] | None = None
    final_ref: Annotated[str, OpaqueIdSpec("local")] | None = None
    index_ref: Annotated[str, OpaqueIdSpec("local")] | None = None
    scrub_after: Annotated[_Local | None, Field(exclude_if=lambda value: value is None)] = None
    seed: Annotated[ForgetSeedV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """A forget of sentences' tombstone (``ForgetIntentV1.seed``), or a bundled memory's:
    its tombstone stands for the head's statement; None, and left out, otherwise."""
    naming: Annotated[ForgetSeedV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """``ForgetIntentV1.naming``: the name the forget's request asked, written as a tombstone
    of its own at admission (``ForgetOwner._naming_row``); None, and left out, otherwise."""
    deleting: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """A page of a user deletion (``ForgetIntentV1.deletes``): every memory of the scope goes
    in the same deletion, so none survives to settle as a dependent (`ForgetOwner._dependents`
    finds none); left out when False."""
    any_script: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """Whether the clause keeper cut quotes in any script (``plan_stating_spans``) and the
    trim does (``trimmed_support``): a complete forget's; left out when False."""
    replacer_ids: Annotated[
        tuple[_Local, ...], Field(max_length=MAX_FORGET_CHAIN, exclude_if=lambda value: not value),
        BeforeValidator(_array),
    ] = ()
    """The chain's memories taken only because they replaced a forgotten memory and still name its
    value (a complete forget's ``ForgetOwner._chain_parts``), in id order: D and S cover them,
    but their versions get no tombstone and no forget shadow, since their own value was not
    forgotten (so a dependent's trim is not refused for sharing their words); left out when
    empty."""
    rewordings: _Rewordings = ()
    """The memories the deletion stage rewords instead of taking (``ForgetIntentV1.rewordings``): a
    replacer among them leaves the chain, so its quotes' parts naming the forgotten value are
    withheld and it is settled as a dependent; left out when empty."""
    name_asked: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """``ForgetIntentV1.name_asked``, which the rewording reads; left out when False."""
    asked: Annotated[tuple[ContentDigest, ...], Field(
        max_length=MAX_KEYWORDS, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """``ForgetIntentV1.asked``, which the rewording reads (``ForgetOwner._kept_names``);
    left out when empty."""
    conversation: ContentDigest | None = Field(default=None, exclude_if=lambda v: v is None)
    single_messages: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """``ForgetIntentV1.single_messages``, which a resumed forget marks its parts by; left out
    when False."""
    seed_only: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    """``ForgetIntentV1.seed_only``: a forget writing its seed's tombstone alone, with no
    sentence and no memory; left out when False."""
    sources: Annotated[tuple[_Local, ...], Field(
        max_length=MAX_TOMBSTONE_SOURCES, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """``ForgetIntentV1.sources``: the Evidence a seed alone's tombstone cites; left out when
    empty."""

    consent: Annotated[ConsentV1 | None, Field(exclude_if=lambda value: value is None)] = None
    """The closed list the forget was admitted under (``core/forget_consent.py``): what its
    commits may change is read from it. None, and left out, for a forget admitted without one."""
    listed: Annotated[tuple[_Local, ...], Field(
        max_length=MAX_FORGET_KEPT_LISTED + MAX_FORGET_CHAIN, exclude_if=lambda value: not value),
        BeforeValidator(_array)] = ()
    """The memories the forget may take, in id order (``ForgetIntentV1.listed``, and the selected
    memories themselves), until every route brings a consent. Left out when empty."""

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.conversation is not None:
            if (not self.spans or self.memory_id or self.seed or self.seed_only or self.chain_ids
                    or self.reworded_ids or self.rewordings or self.tombstone_ids or self.naming):
                raise ValueError("A conversation cut takes only whole message parts")
        elif self.memory_id is None and (
                self.seed is None or self.chain_ids or self.reworded_ids
                or not self.tombstone_ids or (self.seed_only and self.rewordings)
                or (not (self.consent is not None and self.consent.versions()) and (
                    bool(self.spans) == self.seed_only and not self.rewordings
                    or len(self.tombstone_ids) > 1 + len(self.rewordings)))):
            # Its tombstones are the seed and the present wordings of what it rewords; a seed
            # alone withholds nothing and writes its one tombstone. A forget of earlier
            # versions tombstones each wording, and may find no byte of them left to withhold.
            # Nor may a forget that rewords a memory: another one can need the words it loses.
            raise ValueError("A forget of sentences withholds them under its one seed")
        if self.single_messages and self.conversation is None:
            raise ValueError("Deleted messages name their conversation")
        if bool(self.sources) != self.seed_only:
            raise ValueError("Only a seed alone cites its sources apart from its sentences")
        if not set(self.created_tombstone_ids) <= set(self.tombstone_ids):
            raise ValueError("Created tombstones must belong to the plan's tombstone set")
        if list(self.tombstone_ids) != sorted(set(self.tombstone_ids)):
            raise ValueError("Tombstones must be unique and ordered")
        if list(self.chain_ids) != sorted(set(self.chain_ids) - {self.memory_id}):
            raise ValueError("The chain must be unique, ordered and exclude the selected Item")
        if list(self.reworded_ids) != sorted(
                set(self.reworded_ids) - {self.memory_id, *self.chain_ids}):
            raise ValueError("Reworded Items must be unique, ordered and outside the chain")
        if list(self.replacer_ids) != sorted(set(self.replacer_ids) & set(self.chain_ids)):
            raise ValueError("Replacers must be unique, ordered and in the chain")
        if self.spans_done > len(self.spans):
            raise ValueError("Withholding progress exceeds the frozen span set")
        records = len(self.artifacts) + len(self.controls) + len(self.recalls)
        if self.purged > records or (
            self.phase in {"purged", "scanned", "scrubbed", "receipted"}
            and self.purged != records
        ):
            raise ValueError("Retention-record progress disagrees with the frozen records")
        if any(list(frozen) != sorted(set(frozen))
               for frozen in (self.artifacts, self.controls, self.recalls)):
            raise ValueError("Retention records must be unique and ordered")
        evidence = {span.evidence_id for span in self.spans}
        if len(evidence) > MAX_FORGET_SOURCES:
            raise ValueError("The forgotten span set cites too many Evidence rows")
        if self.phase in {"scanned", "scrubbed", "receipted"} and self.scan_digest is None:
            raise ValueError("A scanned fence binds its final scan digest")
        if (self.phase == "receipted") != (self.index_ref is not None) or (
            (self.final_ref is None) != (self.index_ref is None)
        ) or (
            self.final_ref is not None and self.prepare_ref is None
        ):
            raise ValueError("Only a receipted fence names its receipt pair")
        return self

    @property
    def whole(self) -> WholeCut | None:
        """What its message parts go with; None for a forget of memories or sentences."""
        if self.conversation is None:
            return None
        return "message" if self.single_messages else "conversation"

    @property
    def evidence_ids(self) -> frozenset[str]:
        """The Evidence rows S cites."""
        return frozenset(span.evidence_id for span in self.spans)
