"""The record of one typed model decision (artifact ``decision_record``).

A record names what was offered and what each vote answered by ids and coordinates only,
never by text: an answer is the decision's canonical reading (handles mapped back to the
caller's ids, quotes as offsets), and the input and each reply are kept as keyed digests.
A resumed, replayed or confirmed again operation reads its recorded votes back and never
asks again, so one operation has one outcome. The record scrub has nothing to remove from
it.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import Field

from quotemem.store.metadata import OpaqueIdSpec, StrictModel

MAX_OFFERED: Final = 512
MAX_VOTES: Final = 8
MAX_KEY_CHARS: Final = 256
MAX_READING_CHARS: Final = 4096

type DecisionName = Literal[
    "forget_ask", "forget_parse", "forget_screen", "plain_names", "relearn_same", "relearn_tells"]
type ReasonName = Literal["agreed", "split", "unsure", "unavailable"]

_Key = Annotated[str, Field(min_length=1, max_length=MAX_KEY_CHARS)]
_Digest = Annotated[str, Field(min_length=1, max_length=128), OpaqueIdSpec("digest")]


class VoteV1(StrictModel):
    """One vote of a decision.

    Attributes:
        vote: The vote's number, from 1.
        order_seed: The seed of the candidate order and handles it showed.
        model: The model the provider reported for its reply; None without a reply.
        reply_digest: The keyed digest of its readings; None without a valid reply.
        readings: Decision key to the canonical answer (ids and offsets only); None when
            the vote gave no valid reply after its one retry.
        retried: Its first reply was invalid and it was asked once more.
    """

    vote: Annotated[int, Field(ge=1, le=MAX_VOTES)]
    order_seed: _Digest
    model: Annotated[str | None, Field(max_length=256)] = None
    reply_digest: _Digest | None = None
    readings: dict[_Key, Annotated[str, Field(max_length=MAX_READING_CHARS)]] | None = None
    retried: bool = False


class OutcomeV1(StrictModel):
    """How one decision key ended.

    Attributes:
        key: The decision key: an offered id, or the one key of a whole-input decision.
        value: The accepted answer; None unless ``reason`` is ``agreed``.
        reason: How it ended.
        safe_side: The decision's safe side when it did not agree; else None.
    """

    key: _Key
    value: Annotated[str | None, Field(max_length=MAX_READING_CHARS)] = None
    reason: ReasonName
    safe_side: Annotated[str | None, Field(max_length=64)] = None


class DecisionRecordV1(StrictModel):
    """One typed decision of one operation (module docstring).

    Attributes:
        decision_id: The keyed digest of (operation, decision, input).
        decision: Which decision.
        operation: The operation it belongs to (a plan reference).
        prompt_version: The pinned prompt's version.
        prompt_digest: SHA-256 of the system prompt sent.
        schema_id: The provider output schema.
        store_version: The commit sequence the offer was built at.
        input_digest: The keyed digest of everything shown, texts included.
        offered: The offered ids, in the caller's order.
        votes: Every vote, in the order they were asked.
        outcomes: One per decision key.
        created_ms: When its last round of votes ended (the server's clock).
        unread: How often it was left without a reading it needs by a provider that answers
            others (`KeptBook.unanswered`).
    """

    decision_id: _Digest
    decision: DecisionName
    operation: _Key
    prompt_version: Annotated[str, Field(min_length=1, max_length=128)]
    prompt_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$"), OpaqueIdSpec("digest")]
    schema_id: Annotated[str, Field(min_length=1, max_length=128), OpaqueIdSpec("external")]
    store_version: Annotated[int, Field(ge=0)]
    input_digest: _Digest
    offered: Annotated[list[_Key], Field(max_length=MAX_OFFERED)] = []
    votes: Annotated[list[VoteV1], Field(max_length=MAX_VOTES)] = []
    outcomes: Annotated[list[OutcomeV1], Field(max_length=MAX_OFFERED + 1)] = []
    created_ms: Annotated[int, Field(ge=0)]
    unread: Annotated[int, Field(ge=0)] = 0
