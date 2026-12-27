"""Content-free memory-forget receipts.

These values describe a verified operation; parsing them confers no write or
completion authority. The Writer's final scan must establish their bindings.
All content-derived receipt digests are tenant-keyed, including plan and scan.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Final, Literal, Self, cast

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from quotemem.core.identity import ULID, ArtifactId
from quotemem.core.technical_types import ContentDigest, NonNegativeInt, PositiveInt
from quotemem.store.metadata import OpaqueIdSpec, RefSpec, StrictModel

MAX_FORGET_TOMBSTONES = 256
MAX_FORGET_SOURCES = 2_000


MAX_REMAINS: Final = 256
RemainKind = Literal["unchecked", "restated", "readable", "protected", "bundled", "changed", "tied"]


class ForgetRemainV1(StrictModel):
    """One thing a forget left: the surface, the row, the kind and how many; never text."""

    model_config = ConfigDict(frozen=True)
    surface: Annotated[str, Field(min_length=1, max_length=64)]
    row_ref: Annotated[str, Field(min_length=1, max_length=256), OpaqueIdSpec("local")]
    part_id: Annotated[str | None, OpaqueIdSpec("local"), Field(
        min_length=1, max_length=64, exclude_if=lambda value: value is None)] = None
    kind: RemainKind
    count: PositiveInt = 1


type AccountState = Literal["asks", "forgotten", "partly", "nothing"]
type Stop = Literal[
    "nothing_matched", "refused", "held", "undecided", "unfinished", "unclear", "declined",
    "expired"]
"""Why a request did nothing, or not everything it asks. ``held``: its readers agreed that it was
meant, and a rule kept it, as more than what was asked could go. ``declined``: the message after
its question picked no line that takes anything."""

type _MemoryId = Annotated[ULID, OpaqueIdSpec("local")]


class TopicSearchV1(StrictModel):
    """Coverage of a stopped search. No unvisited memory is a finding.

    Attributes:
        near: The next match may stand among the ``remaining``: nothing shows that all of them
            are far from the request.
    """

    model_config = ConfigDict(frozen=True)
    checked: NonNegativeInt
    remaining: PositiveInt
    near: bool
    stopped: Literal["quiet", "budget", "unavailable", "filtered"]
    """A filtered search counts unquoted sentences left outside the review."""

    @classmethod
    def quiet(cls, checked: int, remaining: int) -> TopicSearchV1 | None:
        """A search that pages without a finding ended; None when it left nothing."""
        return cls(checked=checked, remaining=remaining, near=False, stopped="quiet",
                   ) if remaining else None

    @staticmethod
    def told(searches: Iterable[TopicSearchV1 | None]) -> TopicSearchV1 | None:
        """Give priority to pending reviews, then stopped pages, then filtered sentences."""
        return max(filter(None, searches), default=None,
                   key=lambda search: (search.near, search.stopped != "filtered", search.remaining))


class ForgetAccountV1(StrictModel):
    """What one forget did and what can still be read, by ids and counts.

    Every way to ask gives it (chat, by statement, by ID, a selection, a conversation), and a
    repeated request gives the same one.

    Attributes:
        state: ``forgotten`` when something changed and nothing is left; ``partly`` when
            something changed otherwise; ``nothing``; ``asks`` while its question waits.
        search: The counts and stopping point of a topic search that ended early.
        unplaced: Some words in the request had no decision.
        reason: Why nothing, or not everything, happened.
        gone: Memories no reader finds any more.
        reworded: Memories that now read otherwise.
        sentences: Sentences whose words are hidden, without the request's own.
        messages: How many messages those sentences are in.
        left: What can still be read of what was asked, or that nobody could check.
        kept: What looked close and stays: the votes, or the person, said it was not meant.
        unread: Places nobody checked beyond those ``left`` names.
        review_pending: The service has saved a check of unread messages for later.
        message: The account in English, with the texts the user's listing shows now. The
            product server words it for each reply; no record holds one.
    """

    model_config = ConfigDict(frozen=True)
    state: AccountState
    search: TopicSearchV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    reason: Annotated[Stop | None, Field(exclude_if=lambda value: value is None)] = None
    gone: Annotated[list[_MemoryId], Field(exclude_if=lambda value: not value)] = []
    reworded: Annotated[list[_MemoryId], Field(exclude_if=lambda value: not value)] = []
    sentences: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0
    messages: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0
    left: Annotated[list[ForgetRemainV1], Field(exclude_if=lambda value: not value)] = []
    kept: Annotated[list[ForgetRemainV1], Field(exclude_if=lambda value: not value)] = []
    unread: Annotated[NonNegativeInt, Field(exclude_if=lambda value: not value)] = 0
    unplaced: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    review_pending: Annotated[bool, Field(exclude_if=lambda value: not value)] = False
    message: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None


def _array(value: object) -> object:
    """Accept JSON arrays without relaxing strict element validation."""
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


class ForgetCountsV1(StrictModel):
    """Physical deletions and separate NL (natural-language) compensation/withholding effects.

    ``evidence_spans_withheld`` counts the spans of this one forget (the memory's own quotes and
    any sentence restating the fact withheld with them) in the messages it changed. It is this
    forget's own count: a sentence another forget of the same request also withholds (two
    memories quoting it) is in both receipts. ``evidence_rows_withheld`` counts the messages
    holding them.
    """

    model_config = ConfigDict(frozen=True)
    item: NonNegativeInt = 0
    revision: NonNegativeInt = 0
    link: NonNegativeInt = 0
    candidate: NonNegativeInt = 0
    run: NonNegativeInt = 0
    recall: NonNegativeInt = 0
    artifact: NonNegativeInt = 0
    control: NonNegativeInt = 0
    entity_name: NonNegativeInt = 0
    entity_erased: NonNegativeInt = 0
    dependent_requoted: NonNegativeInt = 0
    candidate_expired: NonNegativeInt = 0
    evidence_rows_withheld: Annotated[int, Field(ge=0, le=MAX_FORGET_SOURCES)] = 0
    evidence_spans_withheld: NonNegativeInt = 0
    tombstones_written: Annotated[int, Field(ge=0, le=MAX_FORGET_TOMBSTONES)] = 0


class ForgetWithheldSourceV1(StrictModel):
    """Keyed source identity and span-set binding, without source coordinates."""

    model_config = ConfigDict(frozen=True)
    source_token: ContentDigest
    spans_digest: ContentDigest


class ForgetInternalRetentionV1(StrictModel):
    """Disclose exactly the internal no-relearn retention and its end condition."""

    model_config = ConfigDict(frozen=True)
    kind: Literal["forget_tombstone"] = "forget_tombstone"
    purpose: Literal["block_relearning"] = "block_relearning"
    readable: Literal[False] = False
    tombstones: Annotated[int, Field(ge=0, le=MAX_FORGET_TOMBSTONES)]
    tombstones_created: Annotated[int, Field(ge=0, le=MAX_FORGET_TOMBSTONES)]
    tombstone_set_digest: ContentDigest
    content: Literal["statement_text_vector_anchors"] = "statement_text_vector_anchors"
    judge_provider_exposure: Literal["near_match_only"] = "near_match_only"
    provider_records: Literal["retained_unreadable"] = "retained_unreadable"
    retention_end: Literal["scope_purge_or_all_sources_privacy_erased"] = (
        "scope_purge_or_all_sources_privacy_erased"
    )

    @model_validator(mode="after")
    def bounded_creation(self) -> Self:
        if self.tombstones_created > self.tombstones:
            raise ValueError("Created tombstones exceed the selected retained set")
        return self


class _ForgetReceiptBinding(StrictModel):
    """The immutable reservation shared by the prepare and final receipts."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[3] = 3
    target_kind: Literal["memory"] = "memory"
    target_digest: ContentDigest
    worker_token: ContentDigest
    maintenance_handoff_digest: ContentDigest | None
    plan_digest: ContentDigest
    erase_epoch: NonNegativeInt
    tombstone_seq: NonNegativeInt
    intended_generation: NonNegativeInt
    intended_scope_seq: NonNegativeInt
    withheld_sources: Annotated[
        tuple[ForgetWithheldSourceV1, ...], Field(max_length=MAX_FORGET_SOURCES),
        BeforeValidator(_array),
    ]

    @model_validator(mode="after")
    def ordered_sources(self) -> Self:
        tokens = tuple(source.source_token for source in self.withheld_sources)
        if tokens != tuple(sorted(set(tokens))):
            raise ValueError("Withheld sources must be unique and token-ordered")
        return self


class ForgetPrepareReceiptV3(_ForgetReceiptBinding):
    """A bound reservation, never evidence of completed deletion."""

    receipt_kind: Literal["erasure_prepare"] = "erasure_prepare"
    status: Literal["prepared"] = "prepared"


class ForgetReceiptV3(_ForgetReceiptBinding):
    """The forget's final verification with the explicit residual and copy disclosures."""

    receipt_kind: Literal["erasure_final"] = "erasure_final"
    status: Literal["verified"] = "verified"
    prepare_ref: Annotated[
        ArtifactId, RefSpec("artifact", scope_rule="global", artifact_kinds=("receipt",)),
    ]
    counts: ForgetCountsV1
    final_scan_digest: ContentDigest
    readable_residual_count: Literal[0] = 0
    internal_retention: ForgetInternalRetentionV1
    not_covered: Annotated[
        tuple[
            Literal["backups"], Literal["existing_exports"], Literal["host_session_logs"],
            Literal["provider_copies"], Literal["replicas"], Literal["wal"],
        ], BeforeValidator(_array),
    ] = ("backups", "existing_exports", "host_session_logs", "provider_copies", "replicas", "wal")

    @model_validator(mode="after")
    def consistent_counts(self) -> Self:
        if self.counts.tombstones_written != self.internal_retention.tombstones_created:
            raise ValueError("Written tombstones differ from the retention disclosure")
        if self.counts.evidence_rows_withheld > len(self.withheld_sources):
            raise ValueError("Withheld row count exceeds the bound source set")
        if (self.counts.evidence_rows_withheld == 0) != (
            self.counts.evidence_spans_withheld == 0
        ) or self.counts.evidence_spans_withheld < self.counts.evidence_rows_withheld:
            raise ValueError("Withheld row and span counts disagree")
        return self
