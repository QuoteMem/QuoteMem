"""One unit's bounded extract-v12 call, its mechanical admission and its stored reply.

The stage persists or reconstructs the frozen context before calling
``extract``. The transport owns the only retry loop: network retries and
schema regenerations share the policy's send count and logical deadline.
The caller supplies the durable allowance and current grant/lease/privacy
check. The agent aligns compound proposals before admission. Admission
leaves its input untouched and attaches its record to the
result, which is the complete ``llm_output`` content.

`WriterReplies` is the stage's create-once reply storage (``ReplyStore``):
each logical call's accepted reply and its
``ExtractionAdmissionV2`` share one ``llm_output`` of the Add owner through the
single Writer (stages 4–6), keyed by the unit's input digest, the
frozen binding and the call number, and a stored reply reads back exactly what was stored.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol, cast

from pydantic import ValidationError

from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_output import (
    ENGLISH_PROMPT,
    ENGLISH_SCHEMA_ID,
    EnglishStatementV1,
    ExtractOutputV12,
    FactV12,
    extraction_messages,
)
from quotemem.core.extraction_policy import (
    JUDGE_MODES,
    QUESTION_SUPPORT_RULE,
    ExtractionPolicyConfigV2,
    agent_release,
    extraction_pipeline,
)
from quotemem.core.extraction_records import ExtractionRefused, WholeOutputFault
from quotemem.core.extraction_supplement import IMPLIED_HEALTH_RULES, SUPPLEMENTS
from quotemem.core.identity import (
    ArtifactId,
    ContentBindingDigest,
    canonical_json,
    integrity_digest,
)
from quotemem.core.inference import (
    MAX_JUDGE_CONCURRENCY,
    InferenceBindingV1,
    ProviderUsageV1,
    RetryPolicyV1,
    StoredInferenceOutput,
)
from quotemem.core.ingestion_limits import MAX_EVIDENCE_PART_BYTES
from quotemem.core.message_offsets import MessageOffsets
from quotemem.core.name_check import (
    MAX_CALL_CHECKS,
    MAX_UNIT_CHECKS,
    NAME_CHECK_ATTEMPTS,
    NAME_CHECK_MAX_OUTPUT_TOKENS,
    NAME_CHECK_PROMPT,
    NAME_CHECK_PROMPT_DIGEST,
    NAME_CHECK_PROMPT_VERSION,
    NAME_CHECK_READ_TIMEOUTS,
    NAME_CHECK_SCHEMA_ID,
    NAME_CHECK_TIMEOUT_MS,
    NAME_CHECK_VOTES,
    NO_VOTE,
    CheckItem,
    NameCheckEntryV3,
    NameChecksV3,
    NameCheckUsageV1,
    NameCheckVoteV3,
    Vote,
    accept_checks,
    check_message,
    combine,
    directed,
)
from quotemem.core.plain_names import MAX_PLAIN_NAMES, PlainNamesV1
from quotemem.core.provider_budget import CallAllowanceEnded, SendsSpent
from quotemem.core.provider_diagnostics import regenerable_refusal
from quotemem.core.run_inputs import MESSAGE_ROLE_USER, PrivacyPosition
from quotemem.core.session_rollup import (
    ROLLUP_MAX_TOKENS,
    ROLLUP_PROMPT,
    ROLLUP_PROMPT_VERSION,
    ROLLUP_SCHEMA_ID,
    ROLLUP_TIMEOUT_MS,
    SessionRollupV1,
    rollup_fact,
    rollup_message,
    rollup_quote,
)
from quotemem.core.settings_table import OFF
from quotemem.core.statement import fit_statement
from quotemem.decide.transport import provider_sender
from quotemem.decide.typed_call import Inputs
from quotemem.ingestion.context import ExtractionContext, build_request
from quotemem.ingestion.extraction_admission import Admission, admit, split_proposals
from quotemem.ingestion.model_words import without_values
from quotemem.ingestion.person_names import ground_people, left_out, with_left_out
from quotemem.ingestion.plain_names import PlainNames, about, ask, question, separate, shown
from quotemem.ingestion.sources import RenderedSource
from quotemem.ingestion.unread import Unanswered
from quotemem.providers.adapters import ProviderError
from quotemem.providers.attempts import (
    current_provider_attempt,
    provider_attempts,
    provider_attempts_from,
)
from quotemem.providers.bindings import inference_binding_for_policy, memory_judge_binding
from quotemem.providers.contracts import (
    InferenceRequest,
    InferenceResult,
    Message,
    OutputIdentity,
    ProviderName,
    StructuredInferenceProvider,
    validate_binding,
)
from quotemem.providers.egress_guard import extraction_texts, part_texts, request_texts
from quotemem.providers.reuse import stored_output, stored_result
from quotemem.service.forget_hooks import (
    HOOKS,
    AddParseInput,
    AddReadSource,
    AddTurnSource,
    HookStore,
    SentenceParse,
    add_parsed,
)
from quotemem.store.extraction_budget import pending_binding

if TYPE_CHECKING:
    from quotemem.ingestion.extraction_stage import StoredReply, UnitCallNumber, UnitExtraction
    from quotemem.store.writer import Writer, WriteTicket

_LOG = logging.getLogger(__name__)
_CHECKPOINT_SECONDS = 1.0
"""How long a finished extraction waits for the other readers before it needs a checkpoint."""
_DECLARED = re.compile(r"[NR][0-9]+")
"""A handle that a reply declares itself (new entities, unresolved referents)."""

_CHECK_ERRORS = frozenset({"provider_unavailable", "schema_invalid"})
"""Call failures that leave a name check's items unanswered; any other error propagates."""

class ExtractionAllowance(Protocol):
    """Bind a durable deadline and reserve physical sends for extraction or one name vote."""

    def __call__(
        self, binding: InferenceBindingV1, *, name_vote: int | None = None,
    ) -> AbstractContextManager[None]:
        """Enter the allowance, retaining spent sends across interruption and resume."""
        ...


@dataclass(frozen=True, slots=True)
class PartRequestRanges:
    """Message byte ranges read by the parse, and the settled request portions within them."""

    read: tuple[tuple[int, int], ...]
    requests: tuple[tuple[int, int], ...]
    asked: Mapping[tuple[int, int], str] = field(
        default_factory=dict[tuple[int, int], str], repr=False)
    """What a request portion asks to forget, in the user's words, where the source gives them."""


type RequestRanges = Mapping[str, PartRequestRanges]
"""The admission reading of one unit's fresh user sources, by Evidence part."""


def request_projection(context: ExtractionContext) -> RequestRanges:
    """Project the admission reading through the same character-to-Evidence map as quotes."""
    if not context.request_parses:
        return {}
    read: dict[str, list[tuple[int, int]]] = {}
    requests: dict[str, dict[tuple[int, int], str]] = {}
    for source in context.sources:
        parses = context.request_parses.get(source.source_id)
        if parses is None or not source.fresh:
            continue
        for part in source.run.parts:
            start = max(part.byte_start, source.run.byte_start)
            end = min(part.byte_end, source.run.byte_end)
            if start < end:
                read.setdefault(part.object_id, []).append((start, end))
        for sentence in parses:
            if not sentence.refuses:
                continue
            words = " ".join(source.text[low:high] for low, high in sorted(sentence.asked))
            for low, high in source.readable_ranges():
                start, end = max(low, sentence.start), min(high, sentence.end)
                if start >= end:
                    continue
                for span in source.masked.spans(start, end) or ():
                    requests.setdefault(span.evidence_id, {})[
                        span.byte_start, span.byte_end] = words
    return {part: PartRequestRanges(tuple(ranges), tuple(found), {
        place: words for place, words in found.items() if words})
        for part, ranges in read.items() for found in (requests.get(part, {}),)}


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """A completed per-unit call, admitted before any output persistence.

    Attributes:
        binding: The frozen provider binding derived from the owner's policy.
        request: The exact request and frozen context's keyed provenance.
        result: The verbatim typed reply and provider accounting, carrying
            ``admission.record`` as its admission record: the complete
            ``llm_output`` content.
        admission: Admitted/refused positions and the content-free record
            stored beside the reply. A valid empty reply returns normally;
            The extraction stage alone decides whether its zero-proposal rule needs a fresh call.
        request_ranges: The fresh user sources' admission reading in Evidence coordinates.
    """

    binding: InferenceBindingV1
    request: InferenceRequest
    result: InferenceResult
    admission: Admission
    request_ranges: RequestRanges = field(default_factory=dict[str, PartRequestRanges])


def _whole_output_fault(error: ProviderError) -> WholeOutputFault | None:
    refusal = error.schema_refusal
    if error.error_class != "schema_invalid" or refusal is None:
        return None
    if refusal.reason == "output_bound":
        return "output_bound"
    if not regenerable_refusal(refusal):
        return None
    return "truncated" if refusal.reason == "truncated" else "provider_schema_invalid"


def extraction_request(
    context: ExtractionContext, policy: ExtractionPolicyConfigV2,
) -> tuple[InferenceBindingV1, InferenceRequest]:
    """Build a unit's frozen binding and its exact extract-v12 request.

    The request is a pure function of the frozen context and the owner's
    policy, so a resumed or replayed unit rebuilds the same bytes.

    Args:
        context: the selected or reconstructed context.
        policy: The owner's frozen extraction config.

    Returns:
        The binding the policy derives and the request it binds.

    Raises:
        QuoteMemError: binding_mismatch if the request leaves its binding.
    """
    pipeline = extraction_pipeline(policy.parameters.pipeline_version)
    binding = inference_binding_for_policy(policy)
    system, user = extraction_messages(
        build_request(context), policy.parameters.prompt_template_digest,
    )
    request = InferenceRequest(
        purpose="extract",
        provider=pipeline.provider,
        requested_model=binding.requested_model,
        schema_id=binding.schema_id,
        prompt_version=binding.prompt_version,
        input_digest=context.record.input_digest,
        context_digest=context.record.context_digest,
        messages=[Message(role="system", content=system), Message(role="user", content=user)],
        timeout_ms=binding.timeout_ms,
        retry_policy=binding.retry_policy,
        call_budget=binding.call_budget,
        retry_output_schema=binding.retry_output_schema,
        reasoning_effort=binding.reasoning_effort,
    )
    validate_binding(request, binding)
    return binding, request


def supplement_request(
    context: ExtractionContext, policy: ExtractionPolicyConfigV2,
) -> InferenceRequest | None:
    """Build a unit's supplement request beside its extraction request, or None.

    The supplement sends the extraction request's user message under its rule's system
    message, without reasoning (``core/extraction_supplement.py``), so it is a pure
    function of the frozen context and policy too.

    Args:
        context: the selected or reconstructed context.
        policy: The owner's frozen extraction config.

    Returns:
        The supplement request, or None when the policy names no supplement rule.
    """
    rule = policy.parameters.extraction_supplement
    if rule is None:
        return None
    system, effort = SUPPLEMENTS[rule]
    _, request = extraction_request(context, policy)
    return request.model_copy(update={
        "messages": [Message(role="system", content=system), request.messages[1]],
        "reasoning_effort": effort, "thinking": "disabled",
    })


def merged_reply(reply: ExtractOutputV12, supplement: ExtractOutputV12) -> ExtractOutputV12:
    """Append the supplement's facts to an extraction reply, before its admission.

    The extraction reply alone declares new entities and unresolved referents, so a
    supplement fact naming a handle that a reply declares (``N`` or ``R``) is left out:
    in the joint reply that handle would mean the extraction reply's entity. A supplement
    statement over the statement bound (an overview recounting a long source, most often)
    is cut at its last clause within it (``core/statement.fit_statement``) rather than
    refused at admission. The joint
    reply keeps the structural bounds of a single reply; when it would break them, the
    extraction reply stands alone.

    Args:
        reply: The extraction call's verbatim reply.
        supplement: The supplement call's verbatim reply.

    Returns:
        The extraction reply with the supplement's facts after its own, from
        ``supplement_from``, so admission marks them ``extraction_supplement`` (an
        implied health statement under its rule ``implied_health``).
    """
    kept = [
        fact for fact in supplement.facts
        if not any(_DECLARED.fullmatch(handle)
                   for handle in (*fact.anchors, *(naming.entity for naming in fact.naming)))
    ]
    if not kept:
        return reply
    body = reply.model_dump(mode="json")
    body["supplement_from"] = len(reply.facts)
    body["facts"] += [
        fact.model_copy(update={"statement": fit_statement(fact.statement)}).model_dump(mode="json")
        for fact in kept
    ]
    try:
        return ExtractOutputV12.model_validate(body)
    except ValidationError:
        return reply


def _fresh_span(context: ExtractionContext) -> tuple[int | None, int | None]:
    """The earliest and latest source time of the unit's fresh sources."""
    times = [source.observed_at for source in context.sources
             if source.fresh and source.observed_at is not None]
    return (min(times), max(times)) if times else (None, None)


def rollup_request(
    context: ExtractionContext, supplement: InferenceRequest, reply: ExtractOutputV12,
) -> InferenceRequest | None:
    """Build the session rollup request over a supplement reply, or None without its facts.

    It reads the session's newest rollup (``context.rollup``) and the supplement's statements
    about the fresh sources, with their span, less any entry or note restating a forgotten
    statement (``context.forgotten``, ``core/session_rollup.py``), and goes to the
    supplement's model without reasoning, under the supplement request's digests.

    Args:
        context: The unit's frozen context.
        supplement: The unit's supplement request.
        reply: The supplement call's reply.

    Returns:
        The rollup request, or None when the reply states no fact.
    """
    if not reply.facts:
        return None
    first, last = _fresh_span(context)
    message = rollup_message(context.rollup, [fact.statement for fact in reply.facts], first, last,
                             context.forgotten)
    return InferenceRequest.model_validate(supplement.model_copy(update={
        "schema_id": ROLLUP_SCHEMA_ID, "prompt_version": ROLLUP_PROMPT_VERSION,
        "messages": [Message(role="system", content=ROLLUP_PROMPT),
                     Message(role="user", content=message)],
        "timeout_ms": ROLLUP_TIMEOUT_MS, "call_budget": None,
        "retry_output_schema": False, "max_output_tokens": ROLLUP_MAX_TOKENS,
    }).model_dump(mode="python", exclude_unset=False))


def session_rollup(
    context: ExtractionContext, reply: ExtractOutputV12, entries: Sequence[str],
) -> FactV12 | None:
    """The rollup fact of a rollup reply: its span runs from the session's first day.

    Args:
        context: The unit's frozen context.
        reply: The supplement call's reply, whose keywords the fact takes.
        entries: The rollup call's timeline, oldest first.

    Returns:
        The fact, quoting the unit's first fresh user source with a quote (`rollup_quote`),
        or None without such a source or when nothing of it can stand (`rollup_fact`).
    """
    quoted = next(((source.source_id, quote) for source in context.sources
                   if source.fresh and source.attribution.authenticated_self
                   for text in source.readable_texts() if (quote := rollup_quote(text))), None)
    if quoted is None:
        return None
    first, last = _fresh_span(context)
    prior = context.rollup
    start = first if prior is None or prior.start is None else prior.start
    return rollup_fact(entries, *quoted, reply, start, last, context.forgotten)


def with_rollup(reply: ExtractOutputV12, rollup: FactV12) -> ExtractOutputV12:
    """Append the rollup fact after a merged reply's supplement facts, before admission.

    Args:
        reply: A `merged_reply` result.
        rollup: The session rollup's fact.

    Returns:
        The reply with the rollup as its last fact, from ``rollup_from``, so admission
        marks it ``session_rollup``; the reply unchanged when it holds no supplement fact
        or the joint reply would break a structural bound.
    """
    if reply.supplement_from is None:
        return reply
    body = reply.model_dump(mode="json")
    body["rollup_from"] = len(reply.facts)
    body["facts"].append(rollup.model_dump(mode="json"))
    try:
        return ExtractOutputV12.model_validate(body)
    except ValidationError:
        return reply


def _supplement(
    provider: StructuredInferenceProvider, request: InferenceRequest,
    check: Callable[[], None] | None,
) -> InferenceResult | None:
    """Send the supplement request; its failure leaves the extraction reply standing.

    It runs under exactly the attempt check bound before the extraction call's allowance:
    every send still checks grant, lease, cancellation and privacy, and none spends the
    extraction call's own sends, so a slow or refused supplement never costs extraction a
    retry. The copied context keeps the call's request budget, which bounds its time.
    """
    try:
        with provider_attempts_from(check):
            result = provider.infer(request)
    except Exception as error:  # a supplement never fails its extraction call
        _LOG.warning("Extraction supplement dropped: %s", type(error).__name__)
        return None
    return result if isinstance(result.output, ExtractOutputV12) else None


def _rollup(
    provider: StructuredInferenceProvider, request: InferenceRequest,
    check: Callable[[], None] | None,
) -> InferenceResult | None:
    """Send the rollup request like the supplement's: its failure leaves no rollup."""
    try:
        with provider_attempts_from(check):
            result = provider.infer(request)
    except Exception as error:  # a rollup never fails its extraction call
        _LOG.warning("Session rollup dropped: %s", type(error).__name__)
        return None
    return result if isinstance(result.output, SessionRollupV1) else None


def name_check_request(
    context: ExtractionContext, policy: ExtractionPolicyConfigV2, message: str,
    bind: Callable[[str, object], ContentBindingDigest] | None = None,
) -> InferenceRequest:
    """Build one ``name-check-v3`` request of a unit (``core/name_check.py``).

    It goes to the owner's memory judge (its provider, model and reasoning effort, sent
    without reasoning where the provider takes that), with the pinned prompt, a 60 s
    timeout, two attempts that stop on the first read timeout and a 2,048-token completion
    bound. Its input digest is the unit's; its context digest binds the message (``bind``),
    or is the unit's without a binder. Each vote sends this same request (`ask_checks`).

    Args:
        context: The unit's frozen context.
        policy: The owner's frozen extraction config.
        message: The call's user message (``core/name_check.check_message``).
        bind: The keyed content binding, or None.

    Returns:
        The request.

    Raises:
        QuoteMemError: binding_mismatch if the prompt is not the pinned one.
    """
    pipeline = extraction_pipeline(policy.parameters.pipeline_version)
    judge = memory_judge_binding(
        inference_binding_for_policy(policy), concurrency=MAX_JUDGE_CONCURRENCY,
        read_timeout_ms=pipeline.judge_read_timeout_ms)
    retry = RetryPolicyV1.model_validate({
        **judge.retry_policy.model_dump(mode="json"), "max_attempts": NAME_CHECK_ATTEMPTS,
        "max_read_timeouts": NAME_CHECK_READ_TIMEOUTS})
    request = InferenceRequest(
        purpose="judge", provider=cast(ProviderName, judge.provider),
        requested_model=judge.requested_model,
        schema_id=NAME_CHECK_SCHEMA_ID, prompt_version=NAME_CHECK_PROMPT_VERSION,
        input_digest=context.record.input_digest,
        context_digest=context.record.context_digest if bind is None
        else bind("name-check", message),
        messages=[Message(role="system", content=NAME_CHECK_PROMPT),
                  Message(role="user", content=message)],
        timeout_ms=NAME_CHECK_TIMEOUT_MS, retry_policy=retry,
        reasoning_effort=judge.reasoning_effort,
        thinking="disabled" if judge.provider == "openai" else None,
        max_output_tokens=NAME_CHECK_MAX_OUTPUT_TOKENS,
    )
    if hashlib.sha256(request.messages[0].content.encode("utf-8")).hexdigest() != (
            NAME_CHECK_PROMPT_DIGEST):
        raise QuoteMemError("binding_mismatch", "The name check changed its pinned prompt")
    return request


@dataclass(frozen=True, slots=True)
class CheckVotes:
    """One call of checks, sent once per vote (`ask_checks`).

    Attributes:
        votes: For each check of the call, in order, each vote in sending order: its verdict,
            the name it says that one has now and its confidence.
        usage: The tokens every answered vote reported.
        resolved_model: The model the first answered vote resolved to; None without one.
        calls: The calls sent, one a vote.
    """

    votes: tuple[tuple[Vote, ...], ...]
    usage: NameCheckUsageV1
    resolved_model: str | None
    calls: int


def _vote(provider: StructuredInferenceProvider, request: InferenceRequest,
          check: Callable[[], None] | None, allowance: ExtractionAllowance,
          binding: InferenceBindingV1, vote: int) -> tuple[InferenceResult | None, str, int]:
    """Send one vote of a call: its result or None, its outcome and its milliseconds."""
    began = time.monotonic()
    entered = False
    try:
        with provider_attempts_from(check), allowance(binding, name_vote=vote):
            entered = True
            result = provider.infer(request)
    except (SendsSpent, CallAllowanceEnded):
        outcome = "failed:allowance" if entered else "unavailable:allowance"
        return None, outcome, round((time.monotonic() - began) * 1000)
    except ProviderError as error:
        return None, f"failed:{error.error_class}", round((time.monotonic() - began) * 1000)
    except QuoteMemError as error:
        if error.code not in _CHECK_ERRORS:
            raise
        return None, f"failed:{error.code}", round((time.monotonic() - began) * 1000)
    return result, "ok", round((time.monotonic() - began) * 1000)


def ask_checks(provider: StructuredInferenceProvider, request: InferenceRequest, count: int,
               check: Callable[[], None] | None, *, allowance: ExtractionAllowance,
               binding: InferenceBindingV1, first_vote: int, unit: str = "",
               recorded: Sequence[NameCheckEntryV3] = ()) -> CheckVotes:
    """Send one call of ``count`` checks once per vote and read every vote.

    The votes are `NAME_CHECK_VOTES` separate calls of the same request (same prompt and
    message, without reasoning where the provider takes that), sent at the same time, each in a
    copy of the caller's context with its own allowance and the attempt check ``check``. A vote
    that fails (a provider failure, a timeout or a refusal) or whose reply is invalid
    leaves its answers ``unavailable``; any other error, a revoked authorization among them,
    propagates. One content-free log line a vote.

    Args:
        provider: The structured provider.
        request: The call's request (`name_check_request`).
        count: The checks the request lists.
        check: The attempt check bound before the extraction call's allowance.
        allowance: The durable allowances for the unit's votes.
        binding: The unit's frozen extraction binding.
        first_vote: The first vote's index among the unit's checks.
        unit: The unit's input digest prefix, for the log.
        recorded: The votes of the first call on the same page of checks.

    Returns:
        Each check's votes, the tokens, the model and the calls sent.
    """
    saved: dict[int, list[Vote]] = {}
    for number in range(NAME_CHECK_VOTES):
        given = [item.votes[number] for item in recorded]
        if len(given) == count and all(v.verdict != "unavailable" for v in given):
            saved[number] = [(v.verdict, v.current, v.confidence) for v in given]
    with ThreadPoolExecutor(max_workers=NAME_CHECK_VOTES,
                            thread_name_prefix="quotemem-name-check") as pool:
        futures = {
            number: pool.submit(contextvars.copy_context().run, _vote, provider, request,
                                check, allowance, binding, first_vote + number)
            for number in range(NAME_CHECK_VOTES) if number not in saved
        }
    usage = NameCheckUsageV1()
    resolved: str | None = None
    found: list[list[Vote]] = []
    calls = 0
    for index in range(NAME_CHECK_VOTES):
        if index in saved:
            found.append(saved[index])
            continue
        number = index + 1
        result, outcome, ms = futures[index].result()
        calls += int(outcome != "unavailable:allowance")
        answers = accept_checks(None if result is None else result.output, count)
        if result is not None:
            usage = NameCheckUsageV1(input_tokens=usage.input_tokens + result.usage.input_tokens,
                                     output_tokens=usage.output_tokens
                                     + result.usage.output_tokens)
            resolved = resolved or result.resolved_model
        found.append(answers)
        counts = {verdict: sum(1 for answer in answers if answer[0] == verdict) for verdict in (
            "renames", "also_called", "past_name", "other", "mention", "unsure", "unavailable")}
        _LOG.info("Name check: unit=%s vote=%d items=%d verdicts=%s high=%d turned=%d ms=%d "
                  "outcome=%s", unit, number, count,
                  ",".join(f"{verdict}:{amount}" for verdict, amount in counts.items()),
                  sum(1 for answer in answers if answer[2] == "high"),
                  sum(1 for answer in answers if directed(answer)[0] != answer[0]), ms, outcome)
    votes = tuple(tuple(answers[index] for answers in found) for index in range(count))
    _LOG.info("Name check votes: unit=%s items=%d certain=%d", unit, count,
              sum(1 for pair in votes if combine([directed(vote) for vote in pair])[1] == "high"))
    return CheckVotes(votes, usage, resolved, calls)


def _check_pages(items: Sequence[CheckItem]) -> list[list[int]]:
    """The positions sent together, omitting checks with no sentence to show."""
    sendable = [i for i, item in enumerate(items[:MAX_UNIT_CHECKS]) if item.sentences]
    return [sendable[start:start + MAX_CALL_CHECKS]
            for start in range(0, len(sendable), MAX_CALL_CHECKS)]


def name_checks(
    context: ExtractionContext, policy: ExtractionPolicyConfigV2,
    provider: StructuredInferenceProvider, items: Sequence[CheckItem],
    check: Callable[[], None] | None,
    bind: Callable[[str, object], ContentBindingDigest] | None = None,
    *, allowance: ExtractionAllowance, binding: InferenceBindingV1,
    previous: UnitExtraction | None = None,
) -> NameChecksV3:
    """Ask a unit's name checks and record their votes (``core/name_check.py``).

    One call carries at most `MAX_CALL_CHECKS` items, in item order, up to `MAX_UNIT_CHECKS`
    items in all; later items are ``unavailable`` by rule (``beyond``), and so is an item that
    quotes no sentence of the user's, without a call. The calls need nothing of each other and
    are sent at the same time. Each call is sent once per vote
    (`ask_checks`: `NAME_CHECK_VOTES` separate calls of one request), so a unit sends at most
    three calls of checks times two votes, each with at most two reserved attempts. Every send
    checks grant, lease, cancellation and privacy before spending its vote's allowance.
    A vote that fails or whose reply is not valid for its items leaves its answers
    ``unavailable``: a check never fails, pauses or retries the extraction. Any other error, a
    revoked authorization among them, propagates.

    Args:
        context: The unit's frozen context.
        policy: The owner's frozen extraction config.
        provider: The structured provider.
        items: The reply's check items (``Admission.check_items``).
        check: The attempt check bound before the extraction call's allowance.
        bind: The keyed content binding of the requests, or None.
        allowance: The durable allowances for the unit's votes.
        binding: The unit's frozen extraction binding.
        previous: The first call on this frozen unit, with any votes that answered.

    Returns:
        The checks to record with the reply, their votes, the calls sent, their tokens and the
        model that answered.
    """
    asked = list(items[:MAX_UNIT_CHECKS])
    votes: list[tuple[Vote, ...]] = [(NO_VOTE,) * NAME_CHECK_VOTES] * len(asked)
    usage = NameCheckUsageV1()
    resolved: str | None = None
    calls = 0
    chunks = _check_pages(asked)
    saved: dict[tuple[CheckItem, ...], list[NameCheckEntryV3]] = {}
    if previous and isinstance(previous.reply.name_checks, NameChecksV3):
        checks = previous.reply.name_checks
        earlier = previous.admission.check_items
        if not previous.admission.check_mismatch:
            for page in _check_pages(earlier):
                saved[tuple(earlier[i] for i in page)] = [checks.items[i] for i in page]

    def ask_chunk(at: int) -> CheckVotes:
        chunk = tuple(asked[number] for number in chunks[at])
        request = name_check_request(context, policy, check_message(chunk), bind)
        return ask_checks(provider, request, len(chunk), check,
                          allowance=allowance, binding=binding,
                          first_vote=at * NAME_CHECK_VOTES, recorded=saved.get(chunk, ()),
                          unit=context.record.input_digest[:16])

    with ThreadPoolExecutor(max_workers=max(1, len(chunks)),
                            thread_name_prefix="quotemem-name-checks") as pool:
        sent = [pool.submit(contextvars.copy_context().run, ask_chunk, at)
                for at in range(len(chunks))]
    for numbers, answer in zip(chunks, sent, strict=True):
        found = answer.result()
        for number, pair in zip(numbers, found.votes, strict=True):
            votes[number] = pair
        usage = NameCheckUsageV1(input_tokens=usage.input_tokens + found.usage.input_tokens,
                                 output_tokens=usage.output_tokens + found.usage.output_tokens)
        resolved = resolved or found.resolved_model
        calls += found.calls
    return NameChecksV3(
        prompt_version=NAME_CHECK_PROMPT_VERSION,
        items=[NameCheckEntryV3(position=item.position, slot=item.slot, source=item.source,
                                index=item.index, votes=[
                                    NameCheckVoteV3(verdict=verdict, current=current,
                                                    confidence=confidence)
                                    for verdict, current, confidence in pair])
               for item, pair in zip(asked, votes, strict=True)],
        beyond=max(0, len(items) - MAX_UNIT_CHECKS), calls=calls, usage=usage,
        resolved_model=resolved)


def with_name_checks(reply: ExtractOutputV12, checks: NameChecksV3) -> ExtractOutputV12:
    """The reply with its name checks recorded (``ExtractOutputV12.name_checks``).

    Raises:
        QuoteMemError: binding_mismatch if the checks name no fact of the reply.
    """
    try:
        return ExtractOutputV12.model_validate({**reply.model_dump(mode="json"),
                                                "name_checks": checks.model_dump(mode="json")})
    except ValidationError:
        raise QuoteMemError("binding_mismatch", "A reply's name checks name no fact of it") \
            from None


@dataclass(frozen=True, slots=True)
class _Supplemented:
    """The supplement call's result and the rollup call's result after it."""

    supplement: InferenceResult | None
    rollup: InferenceResult | None


def _supplemented(
    provider: StructuredInferenceProvider, request: InferenceRequest,
    check: Callable[[], None] | None, context: ExtractionContext,
) -> _Supplemented:
    """Send the supplement, then the session rollup over its reply, one after the other."""
    supplement = _supplement(provider, request, check)
    if supplement is None or not isinstance(supplement.output, ExtractOutputV12):
        return _Supplemented(supplement, None)
    follow = rollup_request(context, request, supplement.output)
    return _Supplemented(supplement, None if follow is None else _rollup(provider, follow, check))


def _start_supplement(
    provider: StructuredInferenceProvider, request: InferenceRequest | None,
    check: Callable[[], None] | None, context: ExtractionContext,
) -> Future[_Supplemented] | None:
    """Start the supplement and rollup calls in a copy of the current context, at the same
    time as extraction."""
    if request is None:
        return None
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quotemem-supplement")
    try:
        return pool.submit(
            contextvars.copy_context().run, _supplemented, provider, request, check, context,
        )
    finally:
        pool.shutdown(wait=False)


def _infer(
    context: ExtractionContext, policy: ExtractionPolicyConfigV2,
    provider: StructuredInferenceProvider, authorize: Callable[[], None],
    allowance: ExtractionAllowance, binding: InferenceBindingV1, request: InferenceRequest,
) -> InferenceResult:
    """Collect the extraction and its optional supplements."""
    extra = supplement_request(context, policy)
    supplemented = _Supplemented(None, None)
    check: Callable[[], None] | None = None
    try:
        with provider_attempts(authorize), request_texts(extraction_texts(context, policy)):
            check = current_provider_attempt()
            with allowance(binding):
                pending = _start_supplement(provider, extra, check, context)
                result = provider.infer(request)
                authorize()
                if pending is not None:
                    supplemented = pending.result()
    except ProviderError as error:
        fault = _whole_output_fault(error)
        if fault is None:
            raise
        raise ExtractionRefused(
            fault, "Extraction reply failed its whole-output contract",
        ) from error
    if result.schema_id != binding.schema_id or not isinstance(result.output, ExtractOutputV12):
        raise QuoteMemError("binding_mismatch",
                            "Extraction provider returned another output contract")
    output, usage = result.output, result.usage
    supplement, rollup = supplemented.supplement, supplemented.rollup
    if supplement is not None and isinstance(supplement.output, ExtractOutputV12):
        output = merged_reply(result.output, supplement.output)
        usage = ProviderUsageV1(
            input_tokens=usage.input_tokens + supplement.usage.input_tokens,
            output_tokens=usage.output_tokens + supplement.usage.output_tokens,
        )
        if rollup is not None and isinstance(rollup.output, SessionRollupV1):
            usage = ProviderUsageV1(
                input_tokens=usage.input_tokens + rollup.usage.input_tokens,
                output_tokens=usage.output_tokens + rollup.usage.output_tokens,
            )
            fact = session_rollup(context, supplement.output, rollup.output.entries)
            if fact is not None:
                output = with_rollup(output, fact)

    return result.model_copy(update={"output": output, "usage": usage})


def _pause(error: ProviderError) -> None:
    raise error


def _beside[T, R, N](
    call: Callable[[], T], read: Callable[[], R] | None, name: Callable[[], N] | None,
    checkpoint: Callable[[T, N | None], None] | None,
) -> tuple[T, R | None, N | None]:
    """Run ``call`` and, at the same time in copies of the current context, ``read`` and ``name``;
    None is not run.

    Checkpoint a finished call if its readers are still working after a second.
    All have ended when this returns or raises. A failed ``call`` raises first.
    """
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="quotemem-reader") as pool:
        reading = pool.submit(contextvars.copy_context().run, read) if read else None
        naming = pool.submit(contextvars.copy_context().run, name) if name else None
        called = call()
        if checkpoint is not None:
            pending: list[Future[Any]] = [
                task for task in (reading, naming) if task is not None and not task.done()
            ]
            if pending and wait(pending, timeout=_CHECKPOINT_SECONDS).not_done:
                answered = (naming is not None and naming.done() and not naming.cancelled()
                            and naming.exception() is None)
                checkpoint(called, naming.result() if naming is not None and answered else None)
    return (called, reading.result() if reading else None, naming.result() if naming else None)


def _english(
    output: ExtractOutputV12, admission: Admission, context: ExtractionContext,
    read: Callable[[ExtractOutputV12], Admission], ask: Callable[[str], str | None],
    privacy: PrivacyPosition | None,
) -> tuple[ExtractOutputV12, Admission]:
    """Keep a wording only when admission changes that statement and nothing else.

    The recorded reply includes the accepted words, so replay never needs a translation.
    """
    for index, fact in enumerate(admission.facts):
        names = fact.translation_names(context)
        if names is None:
            continue
        answer = ask(canonical_json({"statement": fact.statement, "names": list(names)}))
        if answer is None or (changed := fact.translated(answer, names)) is None:
            continue
        facts = list(output.facts)
        facts[fact.position] = facts[fact.position].model_copy(
            update={"statement": changed.statement})
        try:
            proposed = ExtractOutputV12.model_validate({**output.model_dump(), "facts": facts})
            if privacy == OFF and without_values(proposed, context) != proposed:
                continue
        except (ValidationError, ExtractionRefused):
            continue
        except QuoteMemError as error:
            if error.code != "schema_invalid":
                raise
            continue
        checked = read(proposed)
        expected = list(admission.facts)
        expected[index] = changed
        if checked == replace(admission, facts=tuple(expected)):
            output, admission = proposed, checked
    return output, admission


def extract(
    context: ExtractionContext,
    policy: ExtractionPolicyConfigV2,
    provider: StructuredInferenceProvider,
    *,
    authorize: Callable[[], None],
    allowance: ExtractionAllowance,
    bind: Callable[[str, object], ContentBindingDigest] | None = None,
    store: HookStore | None = None,
    replies: WriterReplies | None = None,
    call: UnitCallNumber = 0,
    previous: UnitExtraction | None = None,
    unread: Callable[[ProviderError], None] = _pause,
    privacy: PrivacyPosition | None = None,
) -> ExtractionResult | None:
    """Send one logical extraction call for a frozen unit and admit its reply.

    Args:
        context: the selected or reconstructed context, already persisted.
        policy: The owner's frozen extraction config, including its template and definitions.
        provider: the structured provider, which owns retries and regeneration.
        authorize: Recheck grant, lease, cancellation and privacy validity. Called
            before allowance creation, before every physical send (including
            retries), after the reply and after admission. Failures propagate.
        allowance: Bind the durable reservation and deadline for this unit and
            logical call, using the supplied frozen binding. Authorization wraps
            the allowance so a revoked send fails before its reservation.
        bind: The workspace's keyed content binding, for the name check's request
            digests; None keeps the unit's.
        store: The user's store, for the words a message's request parse is shown.
        replies: The owner's storage for a paid reply awaiting the request reader.
        call: Its logical call number.
        previous: The stored first call on the same frozen unit, for a fresh call.
        unread: Decides about request readings that got no answer: raises the failure to
            wait for them, or returns to admit the reply with their sentences hidden.
        privacy: The position of the privacy-data switch the unit's Add arrived under. With
            ``off`` the reply's own words are kept without the values they hold
            (``model_words.without_values``), before anything reads or stores them.

    Returns:
        The verbatim result and pure admission, or None without allocating an
        allowance or invoking the provider when no readable fresh source exists.

    Raises:
        ExtractionRefused: A content fault after the transport finishes its
            allowed regenerations; output_bound is never regenerated. The
            original ProviderError remains the cause with its diagnostics.
        ProviderError: Network failures and invalid provider metadata/envelopes, of the
            extraction or of a request reading ``unread`` waits for.
        QuoteMemError: Revoked authority, exhausted owner allowance, or binding mismatch.

    An ``agent`` release asks whom the names in small letters name at the same time as the
    extraction, too (``ingestion/plain_names.py``), only when the user wrote
    such a name. When a fact of the reply then writes the name of somebody known, in small
    letters or in a writing without capitals, and does not list them, the same question is asked
    about that name (``person_names.left_out``). Its answers are read once and recorded with the
    reply, without the names; when the extraction fails they are kept for its resume.

    The request readings are asked at the same time as the extraction, and a pending reply
    asks for them alone. Admission reads both. When the extraction fails, the readings it
    was asked with are kept (``forget_hooks.add_parsed``) and its resume asks none again.

    A slow or unanswered read checkpoints the pending reply. The integration must replay any
    stored reply with ``replay_admission`` before invoking it, and atomically
    recheck authority at the Writer boundary before storing reply and admission.

    A policy with a supplement rule sends its supplement request at the same time
    (`supplement_request`), outside the call's send allowance, and waits for both; the
    supplement's facts join the reply before admission (`merged_reply`) and its tokens
    the reply's usage, so the stored reply is the one replay reads. A supplement that
    fails is left out and the extraction reply stands alone. As soon as the supplement
    answers, the session rollup request follows it (`rollup_request`), still beside the
    extraction call; its fact follows the supplement's (`with_rollup`) and its tokens join
    the usage too. A rollup that fails, or whose fact cannot stand, is left out.

    In an ``agent`` release, when the merged reply's admission needs name checks
    (``Admission.check_items``: a fact gives a stored one a name a letter or two off one of
    its names, or writes their name that way), they are asked next (`name_checks`: each call
    of checks sent twice, as two votes), with their own send allowances, and recorded with
    the reply (`with_name_checks`), whose admission then reads their votes; their tokens stay
    apart from the reply's usage. The second admission needs exactly the checks the first did,
    else ``binding_mismatch``.
    """
    authorize()
    if not any(source.fresh and source.readable_texts() for source in context.sources):
        return None
    pipeline = extraction_pipeline(policy.parameters.pipeline_version)
    binding, request = extraction_request(context, policy)
    waiting = None if replies is None else replies.pending(binding, request, call)
    heard = Unanswered(provider)

    judged = memory_judge_binding(
        inference_binding_for_policy(policy), concurrency=MAX_JUDGE_CONCURRENCY,
        read_timeout_ms=pipeline.judge_read_timeout_ms)

    def read() -> dict[str, tuple[SentenceParse, ...]]:
        """The request parse of the sentences the request readers pick in the fresh user
        sources, which admission reads (``forget_hooks.add_parsed``)."""
        with provider_attempts(authorize):
            return add_parsed(AddParseInput(
                context.scope_id, tuple(
                    (source.source_id, source.text, source.masked.spans)
                    for source in context.sources
                    if source.fresh and source.attribution.authenticated_self),
                send=None if bind is None else provider_sender(heard, judged, bind),
                bind=bind, store=store,
                turns=add_turn_sources(context)))

    def infer() -> InferenceResult:
        result = _infer(context, policy, provider, authorize, allowance, binding, request)
        return result.model_copy(update={"output": without_values(result.output, context)}) if (
            privacy == OFF and isinstance(result.output, ExtractOutputV12)) else result

    def name(asked: Inputs, bind: Callable[[str, object], ContentBindingDigest],
             previous: PlainNamesV1 | None = None, remaining: int | None = None) -> PlainNames:
        """Whom the names of a question name (``ingestion/plain_names.py``)."""
        pair = (separate(asked, remaining=MAX_PLAIN_NAMES, fresh=context) if remaining is None
                else separate(asked, remaining=remaining))
        if pair:
            first, second = pair
            heard = name(first, bind, previous)
            rest = previous.answers[len(first.candidates):] if previous else []
            later = PlainNamesV1(answers=rest, model=previous.model) if previous and rest else None
            return heard.joined(name(second, bind, later))
        carried = part_texts(extraction_texts(context, policy), shown(asked))
        with provider_attempts(authorize), request_texts(carried):
            return ask(asked, send=provider_sender(provider, judged, bind, once=True), bind=bind,
                       add=context.record.unit.owner_run_id, previous=previous)

    staged = waiting is not None

    def checkpoint(answer: InferenceResult, names: PlainNames | None) -> None:
        """Keep the sanitized extraction and any finished name readings together."""
        nonlocal staged
        if replies is not None and not staged:
            if names is not None and isinstance(answer.output, ExtractOutputV12):
                output = answer.output.model_copy(update={"plain_names": names.record})
                answer = answer.model_copy(update={"output": output})
            replies.defer(binding, request, call, answer)
            staged = True

    asked = question(context) if agent_release(policy) else None
    prior_names = previous.reply.plain_names if previous else None
    if waiting is not None and isinstance(waiting.output, ExtractOutputV12):
        prior_names = waiting.output.plain_names or prior_names
    naming = partial(name, asked, bind, prior_names) if asked and bind else None
    result, parsed, named = _beside(
        infer if waiting is None else lambda: waiting,
        read if HOOKS.add_parse else None, naming,
        checkpoint if replies is not None and not staged else None)
    readings = parsed or {}
    if not isinstance(result.output, ExtractOutputV12):
        raise QuoteMemError("binding_mismatch", "A pending extraction lost its output")
    output, usage = result.output, result.usage
    with provider_attempts(authorize):
        check = current_provider_attempt()

    model_review = policy.parameters.judge_mode != JUDGE_MODES["lean-local"]

    def admitted_reply(reply: ExtractOutputV12) -> Admission:
        return admit(
            reply, context, pipeline.profile,
            pipeline_version=policy.parameters.pipeline_version,
            implied_health_rule=policy.parameters.extraction_supplement in IMPLIED_HEALTH_RULES,
            self_identity=policy.parameters.self_identity is not None,
            question_support_rule=policy.parameters.quote_grounding == QUESTION_SUPPORT_RULE,
            model_review=model_review,
            plain_corrections=agent_release(policy), names_rules=agent_release(policy),
        )

    if HOOKS.add_parse:
        # A paid reply waits for the readings of all its messages.
        if any(span.unanswered for spans in readings.values() for span in spans) or (
            waiting is not None and any(
                source.source_id not in readings for source in context.sources
                if source.fresh and source.attribution.authenticated_self
                and source.readable_texts())
        ):
            checkpoint(result, named)
            unread(heard.failure())
        context = replace(context, request_parses=support_readings(context, readings, store))
    output = split_proposals(
        output, context, agent=agent_release(policy),
        model_review=model_review,
    )
    if agent_release(policy):
        output = ground_people(output, context, named.answers if named else None,
                               readings=named.readings if named else None)
        used = len(named.record.answers) if named else 0
        remaining = MAX_PLAIN_NAMES - used
        missing = left_out(output, context, named.answers if named else (), remaining=remaining)
        if missing and bind:
            # Only one question per unit can split.
            room = 0 if named and used > len(named.answers) else remaining
            told = name(about((said for one in missing for said in one.sentences),
                              (one.name for one in missing)), bind, remaining=room)
            output = with_left_out(output, missing, told.readings)
            named = told if named is None else named.joined(told)
        if named:
            output = output.model_copy(update={"plain_names": named.record})
    admission = admitted_reply(output)
    if admission.check_items:
        items = admission.check_items
        output = with_name_checks(output, name_checks(
            context, policy, provider, items, check, bind, allowance=allowance, binding=binding,
            previous=previous,
        ))
        admission = admitted_reply(output)
        if admission.check_mismatch or admission.check_items != items:
            raise QuoteMemError("binding_mismatch",
                                "A reply's name checks are not the checks it needs")

    def english(message: str) -> str | None:
        """Ask only about this statement. A missing reply leaves the first wording in place."""
        nonlocal usage
        question = InferenceRequest(
            purpose="judge", provider=cast(ProviderName, judged.provider),
            requested_model=judged.requested_model,
            schema_id=ENGLISH_SCHEMA_ID, prompt_version=ENGLISH_SCHEMA_ID,
            input_digest=context.record.input_digest,
            context_digest=context.record.context_digest if bind is None
            else bind(ENGLISH_SCHEMA_ID, message),
            messages=[Message(role="system", content=ENGLISH_PROMPT),
                      Message(role="user", content=message)],
            timeout_ms=30_000, max_output_tokens=2048,
            retry_policy=judged.retry_policy.model_copy(update={
                "max_attempts": 1, "max_read_timeouts": None}),
            reasoning_effort=judged.reasoning_effort,
            thinking="disabled" if judged.provider == "openai" else None,
        )
        try:
            with provider_attempts(authorize):
                answer = provider.infer(question)
        except QuoteMemError as error:
            if error.code not in _CHECK_ERRORS and error.code not in (
                    "budget_exceeded", "deadline_exceeded"):
                raise
            return None
        usage = ProviderUsageV1(input_tokens=usage.input_tokens + answer.usage.input_tokens,
                                output_tokens=usage.output_tokens + answer.usage.output_tokens)
        return answer.output.statement if isinstance(answer.output, EnglishStatementV1) else None

    output, admission = _english(output, admission, context, admitted_reply, english, privacy)
    if agent_release(policy):
        log_refusals(context.record.input_digest, admission)
    authorize()
    admitted = InferenceResult(
        resolved_model=result.resolved_model, schema_id=result.schema_id, output=output,
        usage=usage, provider_request_id=result.provider_request_id,
        provider_attempts=result.provider_attempts, admission=admission.record,
    )
    request_ranges: RequestRanges = request_projection(context) if (
        policy.parameters.quote_grounding == QUESTION_SUPPORT_RULE) else {}
    return ExtractionResult(
        binding, request, admitted, admission, request_ranges=request_ranges,
    )


def _visible_reading(source: RenderedSource, start: int, end: int) -> tuple[SentenceParse, ...]:
    """Intersect message bytes with visible segments, even across masks and part cuts."""
    result: list[SentenceParse] = []
    for segment in source.masked.segments:
        low = max(segment.msg_byte_start, start)
        high = min(segment.msg_byte_end, end)
        if low >= high:
            continue
        offset = segment.rendered_char_start
        data = source.text[offset:segment.rendered_char_end].encode()
        left = offset + len(data[:low - segment.msg_byte_start].decode())
        right = offset + len(data[:high - segment.msg_byte_start].decode())
        result.append(SentenceParse(left, right, refuses=True))
    return tuple(result)


def support_readings(
    context: ExtractionContext, readings: dict[str, tuple[SentenceParse, ...]],
    store: HookStore | None,
) -> dict[str, tuple[SentenceParse, ...]]:
    """Freeze the answer and earlier request positions without reading the model again."""
    from quotemem.service.forget_sequence import WriterStore
    from quotemem.store.forget_ledger import ledger_behind

    if not isinstance(store, WriterStore):
        return readings
    ledger = ledger_behind(store)
    for source in context.sources:
        if not source.attribution.authenticated_self:
            continue
        message = source.run.message
        key = AddReadSource(source.run.head.forget_turn_binding, message.session_id,
                            message.request_id, message.ordinal, lambda: None)
        binding = key.record(store.bind_content)
        if store.is_answer(context.scope_id, binding):
            readings[source.source_id] = tuple(
                SentenceParse(start, end, refuses=True) for start, end in source.readable_ranges())
        elif not source.fresh and ledger is not None:
            record = ledger.turn(context.scope_id, ContentBindingDigest(binding))
            if record is not None and (record.requests or record.unsettled):
                settled = (span for entry in record.requests if entry.reading is not None
                           for span in _visible_reading(
                               source, entry.request_start, entry.reading.end))
                unclear = (SentenceParse(span.start, span.end, hidden=True)
                           for part in record.unsettled
                           for span in _visible_reading(source, part.byte_start, part.byte_end))
                readings[source.source_id] = tuple(sorted(
                    (*settled, *unclear), key=lambda span: span.start))
    return readings


def add_turn_sources(context: ExtractionContext) -> dict[str, AddTurnSource]:
    """Locate the fresh user sources and their readable previous user message at the pin."""
    previous: dict[str, str | None] = {}
    turns: dict[str, AddTurnSource] = {}
    for source in context.sources:
        if source.role != MESSAGE_ROLE_USER:
            continue
        message = source.run.message
        binding = source.run.head.forget_turn_binding
        readable = source.readable_ranges() == ((0, len(source.text)),)
        if source.fresh:
            before = previous.get(message.session_id, "") if readable else None
            turns[source.source_id] = AddTurnSource(
                binding, message.session_id, message.request_id, message.ordinal, before,
                MessageOffsets.of(source.masked, source.run.byte_start, source.run.byte_end),
            )
        # The renderer can keep only a prefix or suffix of a message. A short
        # terminal part proves the source ended before the splitter's ceiling.
        run = source.run
        last = run.parts[-1]
        complete = (run.byte_start == 0 and run.byte_end == last.byte_end
                    and last.byte_end - last.byte_start < MAX_EVIDENCE_PART_BYTES - 3)
        previous[message.session_id] = (
            source.text if readable and complete and source.attribution.authenticated_self
            and run.label is None else None
        )
    return turns


def log_refusals(unit: str, admission: Admission) -> None:
    """Log each fact admission refused, with the rule that refused it.

    One warning a refused position: the unit's input digest, the position, its rule and
    reason code, and the rule of each of its support groups that admission dropped and of
    each anchor it degraded. Content-free: no statement, quote or name, so the service log of
    an ``agent`` workspace says why a correction never reached the judge.
    """
    record = admission.record
    if record is None:
        return
    for refused in admission.refused:
        groups = [f"{note.group}:{note.rule}" for note in record.groups
                  if note.position == refused.position]
        anchors = [f"{note.anchor}:{note.rule}" for note in record.anchors
                   if note.position == refused.position]
        _LOG.warning("Extraction item refused: unit=%s position=%d rule=%s code=%s groups=[%s] "
                     "anchors=[%s]", unit[:16], refused.position, refused.rule, refused.code,
                     ",".join(groups), ",".join(anchors))


@dataclass(frozen=True, slots=True)
class WriterReplies:
    """Create-once storage of each call's accepted reply through the Writer (``ReplyStore``).

    A call's reply is the Add owner's ``llm_output`` whose input digest and
    binding are the unit's and whose ``call_no`` is the call's: the
    verbatim reply, its provider accounting and its admission record
    in one body, chunked with ``part`` when large. A unit's call 0 and
    its fresh call 1 send the identical request, so the call number keeps
    their replies apart and the write-once check holds per call. Lookup
    rebuilds each body from the unit's frozen request, so a stored reply that
    differs from its binding, context or request fails.

    Attributes:
        writer: The single Writer.
        ticket: The Add owner's ticket; the owner creates every reply.
        policy: The owner's frozen extraction config.
        authorize: Rechecks grant, lease, cancellation and privacy validity
            right before a reply is written.
        clock: The trusted time in epoch milliseconds, for a new reply.
    """

    writer: Writer
    ticket: WriteTicket
    policy: ExtractionPolicyConfigV2
    authorize: Callable[[], None]
    clock: Callable[[], int]

    def _identity(
        self, binding: InferenceBindingV1, request: InferenceRequest, call: UnitCallNumber,
        *, pending: bool = False,
    ) -> OutputIdentity:
        if self.ticket.run_id is None:
            raise QuoteMemError("invalid_write_mode", "A unit's reply needs its admitted Add owner")
        return OutputIdentity(
            run_id=self.ticket.run_id, purpose="extract", input_digest=request.input_digest,
            inference_binding_digest=pending_binding(
                integrity_digest(binding), self.ticket.scope_id, self.ticket.erase_epoch,
                self.ticket.consent_epoch,
            ) if pending else integrity_digest(binding), call_no=call,
        )

    def _lookup(
        self, binding: InferenceBindingV1, request: InferenceRequest,
    ) -> dict[tuple[UnitCallNumber, bool], tuple[ArtifactId, StoredInferenceOutput]]:
        identity = self._identity(binding, request, 0)
        staged = self._identity(binding, request, 0, pending=True)
        found: dict[tuple[UnitCallNumber, bool], tuple[ArtifactId, StoredInferenceOutput]] = {}
        for reference, body in self.writer.find_logical_candidates(identity.run_id,
                                                                   "llm_output"):
            # A unit's replies are those of its input in its context: two units of one Add
            # whose messages repeat the same text share an input digest, not a context
            # (the messages around them), and each keeps its own reply.
            if not isinstance(body, StoredInferenceOutput) or (
                body.purpose, body.input_digest, body.context_digest,
            ) != (identity.purpose, identity.input_digest, request.context_digest):
                continue
            pending = body.inference_binding_digest == staged.inference_binding_digest
            if not pending and body.inference_binding_digest != identity.inference_binding_digest:
                continue
            if (body.call_no, pending) in found:
                raise QuoteMemError("artifact_digest_collision",
                                    "A unit's call has more than one stored reply")
            call_identity = self._identity(binding, request, body.call_no, pending=pending)
            if body != stored_output(call_identity, request, stored_result(body)):
                raise QuoteMemError("binding_mismatch",
                                    "A stored reply differs from its frozen request")
            found[body.call_no, pending] = (reference, body)
        return found

    def pending(
        self, binding: InferenceBindingV1, request: InferenceRequest, call: UnitCallNumber,
    ) -> InferenceResult | None:
        """Recover only a pre-admission reply from the same owner, epochs and frozen inputs."""
        found = self._lookup(binding, request).get((call, True))
        if found is None:
            return None
        if found[1].admission is not None:
            raise QuoteMemError("binding_mismatch", "A pending reply cannot decide admission")
        self.authorize()
        return stored_result(found[1])

    def defer(
        self, binding: InferenceBindingV1, request: InferenceRequest, call: UnitCallNumber,
        result: InferenceResult,
    ) -> None:
        """Checkpoint the merged reply under a separate binding before pausing the owner."""
        body = stored_output(self._identity(binding, request, call, pending=True), request, result)
        self.authorize()
        self.writer.put_logical_artifact(
            self.ticket, "llm_output", body, security_level="restricted", created_at=self.clock(),
        )

    def _discard_pending(self, waiting: tuple[ArtifactId, StoredInferenceOutput] | None) -> None:
        """After the admitted reply is durable, retire only its unreferenced checkpoint."""
        from quotemem.store.finalize_privacy import delete_record_groups
        from quotemem.store.privacy_compensation import record_groups

        if waiting is not None:
            with self.writer.write_scope():
                self.authorize()
                self.writer.check_ticket(self.ticket)
                delete_record_groups(self.writer, record_groups(self.writer, [waiting[0]]))

    def stored(self, context: ExtractionContext) -> tuple[StoredReply, ...]:
        """Return the unit's stored replies with their admission records, in call order.

        Args:
            context: The unit's frozen context.

        Returns:
            Each stored call's verbatim reply and its record exactly as stored
            (None when admission changed nothing), at most one per call and
            empty before the first is stored; the stage replays admission
            against them.

        Raises:
            QuoteMemError: binding_mismatch if a stored body leaves the unit's
                frozen request; artifact_digest_collision for two replies of
                one call.
        """
        from quotemem.ingestion.extraction_stage import StoredReply

        binding, request = extraction_request(context, self.policy)
        replies: list[StoredReply] = []
        found = self._lookup(binding, request)
        for (call, pending), (reference, body) in sorted(found.items()):
            if pending:
                continue
            if not isinstance(body.output, ExtractOutputV12):
                raise QuoteMemError("binding_mismatch",
                                    "A unit's stored reply has another output contract")
            # Also finish cleanup after a crash between the final put and retirement.
            self._discard_pending(found.get((call, True)))
            replies.append(StoredReply(reference, call, body.output, body.admission))
        return tuple(replies)

    def store(
        self, context: ExtractionContext, call: UnitCallNumber, extraction: ExtractionResult,
    ) -> ArtifactId:
        """Store one logical call's accepted reply with its admission record, once.

        Storing the same reply again for the call returns its ``llm_output``;
        another body at the call's identity is refused.

        Args:
            context: The unit's frozen context.
            call: The logical call that made the reply.
            extraction: The call's admitted reply from `extract`.

        Returns:
            The reply's ``llm_output``.

        Raises:
            QuoteMemError: binding_mismatch if the reply was made for another
                request or lost its admission record;
                artifact_digest_collision if the call stored another reply;
                the owner's authorization and Writer refusals.
        """
        binding, request = extraction_request(context, self.policy)
        if extraction.binding != binding or extraction.request != request:
            raise QuoteMemError("binding_mismatch", "A reply belongs to another unit request")
        if extraction.result.admission != extraction.admission.record:
            raise QuoteMemError("binding_mismatch", "A reply lost its admission record")
        body = stored_output(self._identity(binding, request, call), request, extraction.result)
        stored = self._lookup(binding, request)
        found = stored.get((call, False))
        if found is not None:
            reference, existing = found
            if canonical_json(existing) != canonical_json(body):
                raise QuoteMemError(
                    "artifact_digest_collision", "The unit's call already stored another reply",
                )
            return reference
        self.authorize()
        now = self.clock()
        reference = self.writer.put_logical_artifact(
            self.ticket, "llm_output", body, security_level="restricted", created_at=now,
        )
        self._discard_pending(stored.get((call, True)))
        return reference
