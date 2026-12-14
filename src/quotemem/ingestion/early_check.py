"""Run the early check of a saved message of a user who forgot something.

``ingestion/early_parts.py`` shows a saved, unordered Add of a user with a forget tombstone
only when this check clears it. One check reads one Add (``core/early_check.py`` holds the
prompts, replies and decision of each call):

- **step 1**: the first sentence check of each user message of the batch and, when the batch
  has marked terms, the word check, sent together;
- **step 2**, only when every step-1 call cleared: the second and third sentence checks of
  each user message, sent together.

Each sentence vote has its own statement order (seeded by the store's keyed digest of the
Run, the vote and the message), its own made-up statement and message and its own data tag.
The Add is ``clear`` only when every call is valid, ties its made-up item to its made-up
statement, and clears every judged message and term; otherwise its kind is the first that
applies of ``untrusted``, ``invalid``, ``failed``, ``touch`` and ``unsure``. A call not
answered within its read timeout and half a second is ``failed``, and nothing waits for it.

An Add is not checked at all (`check_input`) when the user forgot more than 16 statements or
3,000 characters of them, when its batch has a system message, a message with a source
participant, more than two user messages, a user message over 4,000 characters, more than 24
marked terms or a term over 64 characters, or when the messages read with it are over 6,000
characters (``bounds``); and, under PII scrubbing, when a statement and a message read with it
both hold an email address or a phone number (``pii``).

Nothing of a check is stored, cached on disk or logged with content: the forgotten statements
live in one check's requests only, the replies are numbers and true or false values, and a
failure is recorded by its kind, code and exception type only.
"""

from __future__ import annotations

import logging
import random
import secrets
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Final, Literal, cast

from quotemem.core.early_check import (
    CHECK_TIMEOUT_MS,
    CHECK_VOTES,
    EARLY_CHECK_PROMPT_VERSION,
    EARLY_CHECK_SCHEMA_ID,
    EARLY_WORD_PROMPT_VERSION,
    EARLY_WORD_SCHEMA_ID,
    MAX_CONTEXT_CHARS,
    MAX_JUDGED_MESSAGES,
    MAX_MARKED_TERMS,
    MAX_MESSAGE_CHARS,
    MAX_TERM_CHARS,
    SENTENCE_MAX_TOKENS,
    CallResult,
    CheckCall,
    EarlyCheckReplyV1,
    EarlyWordReplyV1,
    decide,
    marked_terms,
    sentence_call,
    word_call,
    word_max_tokens,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.inference import InferenceBindingV1, RetryPolicyV1
from quotemem.providers.contracts import InferenceRequest, Message, StructuredInferenceProvider

_LOG = logging.getLogger(__name__)

SESSION_HOLD_MS: Final = 30 * 60_000
"""How long an Add held for what it says holds the other Adds of its session, before and
after it, and how recent a forget's withholding in the session's previous batch holds the
next Add."""
VOTE_WORKERS: Final = 12
"""Threads that send the calls of the checks running at once."""
STEP_GRACE_S: Final = 0.5
"""What a step waits beyond its calls' read timeout before it counts them failed."""
_ONE_SEND = RetryPolicyV1(
    max_attempts=1, initial_backoff_ms=0, max_backoff_ms=0, multiplier=1.0,
    jitter_mode="none", retryable_error_classes=[],
)

type AddKind = Literal["clear", "touch", "unsure", "untrusted", "invalid", "failed", "reserve",
                       "bounds", "pii", "order", "withheld", "session", "unreadable", "paused",
                       "unsupported", "restart", "fused"]
"""What one Add's check found: ``clear`` shows it; every other kind holds it."""
_HOLD_ORDER: Final = ("untrusted", "invalid", "failed", "touch", "unsure")


@dataclass(frozen=True, slots=True)
class ForgottenSet:
    """A scope's forgotten statements for one check, opened by the Add owner's loader.

    Attributes:
        statements: The statements, de-duplicated, in the order they were forgotten.
        tombstone_seq: The scope's tombstone counter they were read at.
        digest: A keyed digest of their statement digests.
        over: More statements or characters than one call may carry; nothing was opened
            past the count.
    """

    statements: tuple[str, ...] = ()
    tombstone_seq: int = 0
    digest: str = ""
    over: bool = False


@dataclass(frozen=True, slots=True)
class CheckContext:
    """The session's previous batch as the check reads it, withheld text masked.

    Attributes:
        messages: Its messages as (role, text), in their order; empty when the session has
            no stored batch.
        key: A keyed digest of its request and texts.
        order: The check cannot prove it is the batch extraction reads before the Add
            (a source conversation, or commit order unlike source order).
        over: Past the bounds of what one call reads.
        participant: A part carries a source participant.
        withheld_recent: A forget withheld text of it less than half an hour ago.
    """

    messages: tuple[tuple[str, str], ...] = ()
    key: str = ""
    order: bool = False
    over: bool = False
    participant: bool = False
    withheld_recent: bool = False


@dataclass(frozen=True)
class EarlyCheckSettings:
    """What the served agent gives the early check.

    Attributes:
        scrub: Whether email addresses and phone numbers are scrubbed toward the providers
            (always, in a served agent).
        pii: Whether a text holds an email address or a phone number (``agent.pii``).
        inference: The check's own inference provider, over its route view.
        thinking_refused: Whether a route view learned that the provider refuses the
            ``thinking`` parameter.
        admit: Whether the day's spend leaves the check a call (``SpendGuard.admit_check``).
        fuse_path: The private file that keeps the scopes the check stopped for, or None.
    """

    scrub: bool
    pii: Callable[[str], bool]
    inference: StructuredInferenceProvider
    thinking_refused: Callable[[], bool]
    admit: Callable[[], bool] = field(default=lambda: True)
    fuse_path: Path | None = None


@dataclass(frozen=True, slots=True)
class CheckInput:
    """One Add as the check reads it.

    Attributes:
        run_id: Its Run.
        statements: The forgotten statements.
        batch: The batch's messages (role, text), in order.
        judged: The indexes in ``batch`` of its user messages.
        context: The messages read before the batch: the session's previous batch and the
            cleared earlier unordered Adds of the session.
        terms: The batch's marked terms.
    """

    run_id: str
    statements: tuple[str, ...]
    batch: tuple[tuple[str, str], ...]
    judged: tuple[int, ...]
    context: tuple[tuple[str, str], ...]
    terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """What one check found and spent (content-free).

    Attributes:
        kind: ``clear`` or the kind that holds the Add.
        calls: The calls sent.
        input_tokens: Their reported input tokens.
        output_tokens: Their reported output tokens.
        steps: The calls' outcomes, per step, by reader (``sentence``/``word``) and result.
    """

    kind: AddKind
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    steps: tuple[tuple[tuple[str, str], ...], ...] = ()


def check_input(
    run_id: str, statements: Sequence[str], batch: Sequence[tuple[str, str]],
    context: Sequence[tuple[str, str]], *, participant: bool, scrub: bool,
    pii: Callable[[str], bool],
) -> CheckInput | AddKind:
    """The check's input for one Add, or the kind that holds it without a call.

    Args:
        run_id: The Add's Run.
        statements: The forgotten statements.
        batch: The batch's messages (role, text).
        context: The messages read before the batch.
        participant: A message of the batch carries a source participant.
        scrub: Whether PII scrubbing is on.
        pii: Whether a text holds an email address or a phone number.
    """
    judged = tuple(index for index, (role, _) in enumerate(batch) if role == "user")
    if participant or not judged or len(judged) > MAX_JUDGED_MESSAGES or any(
            role == "system" for role, _ in batch) or any(
            len(batch[index][1]) > MAX_MESSAGE_CHARS for index in judged):
        return "bounds"
    read = sum(len(text) for _, text in context) + sum(
        len(text) for _, text in batch) - min(len(batch[index][1]) for index in judged)
    if read > MAX_CONTEXT_CHARS:
        return "bounds"
    terms = tuple(dict.fromkeys(term for index in judged for term in marked_terms(
        batch[index][1])))
    if len(terms) > MAX_MARKED_TERMS or any(len(term) > MAX_TERM_CHARS for term in terms):
        return "bounds"
    if scrub and any(pii(statement) for statement in statements) and any(
            pii(text) for _, text in (*context, *batch)):
        return "pii"
    return CheckInput(run_id, tuple(statements), tuple(batch), judged, tuple(context), terms)


class EarlyCheck:
    """The early check of one served store (module documentation).

    Args:
        settings: The served agent's settings.
        binding: The pipeline's memory judge binding (provider, model, effort).
        bind: The store's keyed content binding.
    """

    def __init__(
        self, settings: EarlyCheckSettings, binding: InferenceBindingV1,
        bind: Callable[[str, object], ContentBindingDigest],
    ) -> None:
        if binding.purpose != "judge" or binding.provider != "openai":
            raise QuoteMemError("binding_mismatch", "The early check runs on the judge binding")
        self.settings = settings
        self._binding = binding
        self._bind = bind
        self._calls = ThreadPoolExecutor(VOTE_WORKERS, thread_name_prefix="quotemem-early-vote")
        self._closed = threading.Event()

    @property
    def model(self) -> str:
        """The model the check's calls name."""
        return self._binding.requested_model

    def close(self) -> None:
        """Stop sending; a call in flight ends on its own read timeout."""
        self._closed.set()
        self._calls.shutdown(wait=False, cancel_futures=True)

    def bind(self, purpose: str, value: object) -> str:
        """The store's keyed digest of ``value``."""
        return str(self._bind(purpose, value))

    def judge(self, add: CheckInput) -> CheckOutcome:
        """Check one Add: step 1, then step 2 when step 1 cleared (module documentation)."""
        if self.settings.thinking_refused():
            return CheckOutcome("unsupported")
        tally = _Tally()
        first = [self._sentence(add, index, 1) for index in add.judged]
        if add.terms:
            first.append(self._word(add))
        kind = self._step(first, tally)
        if kind is None:
            kind = self._step([self._sentence(add, index, vote) for vote in
                               range(2, CHECK_VOTES + 1) for index in add.judged], tally)
        return CheckOutcome(kind or "clear", tally.calls, tally.input_tokens,
                            tally.output_tokens, tuple(tally.steps))

    def _sentence(self, add: CheckInput, index: int, vote: int) -> tuple[str, CheckCall]:
        order = random.Random(self.bind("early-check-order", [add.run_id, vote, index]))
        context = (*add.context, *add.batch[:index])
        call = sentence_call(add.statements, add.batch[index][1], context=context,
                             later=add.batch[index + 1:], order=order, rng=secrets.SystemRandom())
        return "sentence", call

    def _word(self, add: CheckInput) -> tuple[str, CheckCall]:
        order = random.Random(self.bind("early-check-order", [add.run_id, "word"]))
        return "word", word_call(add.statements, add.terms, order=order,
                                 rng=secrets.SystemRandom())

    def _step(self, calls: Sequence[tuple[str, CheckCall]], tally: _Tally) -> AddKind | None:
        """Send the calls together; None when every one cleared, else the holding kind."""
        if not calls:
            return None
        if self._closed.is_set():
            return "failed"
        if not self.settings.admit():
            return "reserve"
        futures: list[Future[CallResult | str]] = []
        for reader, call in calls:
            try:
                futures.append(self._calls.submit(self._send, reader, call, tally))
            except RuntimeError:
                return "failed"
        deadline = monotonic() + CHECK_TIMEOUT_MS / 1000 + STEP_GRACE_S
        results: list[tuple[str, CallResult | str]] = []
        for (reader, _), future in zip(calls, futures, strict=True):
            try:
                results.append((reader, future.result(timeout=max(0.0, deadline - monotonic()))))
            except FutureTimeout:
                results.append((reader, "failed"))
            except Exception:  # noqa: BLE001 - a call that raised holds the Add
                results.append((reader, "failed"))
        tally.steps.append(tuple((reader, _named(result)) for reader, result in results))
        kinds: list[str] = []
        for _, result in results:
            if isinstance(result, str):
                kinds.append(result)
            elif result.kind != "answered":
                kinds.append(result.kind)
            else:
                kinds.extend(item for item in result.items if item != "clear")
        for kind in _HOLD_ORDER:
            if kind in kinds:
                return cast(AddKind, kind)
        return None

    def _send(self, reader: str, call: CheckCall, tally: _Tally) -> CallResult | str:
        """One call: its decided result, or ``invalid``/``failed`` for a refused reply or a
        provider failure (recorded by its kind and exception type only)."""
        sentence = reader == "sentence"
        schema = EARLY_CHECK_SCHEMA_ID if sentence else EARLY_WORD_SCHEMA_ID
        prompt = EARLY_CHECK_PROMPT_VERSION if sentence else EARLY_WORD_PROMPT_VERSION
        binding = self._binding
        request = InferenceRequest(
            purpose="judge", provider=cast(Literal["openai"], binding.provider),
            requested_model=binding.requested_model, schema_id=schema, prompt_version=prompt,
            input_digest=self._bind("early-check-input", {"system": call.system,
                                                          "user": call.user}),
            context_digest=self._bind("early-check-context", {"schema": schema,
                                                              "prompt": prompt}),
            messages=[Message(role="system", content=call.system),
                      Message(role="user", content=call.user)],
            timeout_ms=CHECK_TIMEOUT_MS, retry_policy=_ONE_SEND,
            reasoning_effort=binding.reasoning_effort, thinking="disabled",
            max_output_tokens=SENTENCE_MAX_TOKENS if sentence else word_max_tokens(
                len(call.layout.judged)),
        )
        tally.sent()
        try:
            result = self.settings.inference.infer(request)
        except QuoteMemError as error:
            _LOG.info("early check: call failed: %s %s", type(error).__name__, error.code)
            return "invalid" if error.code == "schema_invalid" else "failed"
        except Exception as error:  # noqa: BLE001 - any failure holds the Add
            _LOG.info("early check: call failed: %s", type(error).__name__)
            return "failed"
        tally.used(result.usage.input_tokens, result.usage.output_tokens)
        output = result.output
        if not isinstance(output, EarlyCheckReplyV1 | EarlyWordReplyV1):
            return "invalid"
        return decide(output, call.layout)


def _named(result: CallResult | str) -> str:
    if isinstance(result, str):
        return result
    if result.kind != "answered":
        return result.kind
    return "clear" if result.clear else next(item for item in result.items if item != "clear")


class _Tally:
    """The calls and tokens of one check, counted from the calls' threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = self.input_tokens = self.output_tokens = 0
        self.steps: list[tuple[tuple[str, str], ...]] = []

    def sent(self) -> None:
        with self._lock:
            self.calls += 1

    def used(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
