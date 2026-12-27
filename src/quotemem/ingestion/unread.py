"""Whose fault a missing model answer is: the provider's, or the message's.

Every model call of an Add owner's invocation goes through one ``ProviderWatch``. When a
call gets no answer, the watch asks the same provider one control question: a tiny request
in the failed call's own form with fixed text, whose answer is thrown away.

- The control question fails too: an outage (``ProviderError.outage``). The failure says
  nothing of the message, so the owner waits, uncounted and without an end, and the
  invocation sends nothing more. The next one asks the control question of each form before
  its first call in it, so a long outage costs one small call a wait.
- The control question is answered: the message may be the problem. An extraction unit then
  has ``UNREAD_TRIES`` tries, spread over the waits between them, before it is refused.

A refused key (401, 403) and a host that was not reached are judged the same way: a gateway
may refuse one message for its words and answer all others. A rate limit (429) may let the
small control question pass and refuse the large call, and it passes within minutes: it
counts as an outage for the owner's first ``RATE_LIMIT_PAUSES`` pauses of that kind.
An extraction with another saved input behind it gets its usual unit tries instead if the
control succeeds. Its unread messages can then wait separately for their next turn. No
control question is asked for a reply that was given but cut short, nor for a malformed
label or review reply: each has an end of its own. A form that no owner waits for has no
control question.

The embedder is watched too (`WatchedEmbedder`): its control question is one fixed text, and
one text has tries of its own as well (`TextTries`).

A provider may answer the message well and never the control question. After malformed
replies the control question alone therefore does not decide: after the owner's first,
second, fourth, eighth and so on such pause its own questions are asked again. That finds
the provider back after at most twice the outage, and a long one costs few large calls.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import cache
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_output import (
    EXTRACT_V12_SCHEMA_ID,
    ExtractRequestV12,
    ExtractSourceV12,
)
from quotemem.core.forget_pick import FORGET_PICK_CLASSIFY_SCHEMA_ID
from quotemem.core.identity import canonical_json
from quotemem.core.judge_output import (
    JUDGE_BATCH_V8_SCHEMA_ID,
    JudgeAnchorV8,
    JudgeBatchItemRequestV8,
    JudgeBatchRequestV8,
    JudgeEntityEntryV8,
    JudgeMemberV8,
    JudgeMessageEntryV8,
    JudgeQuoteV8,
    JudgeTimeV8,
)
from quotemem.core.plain_names import PLAIN_NAMES_SCHEMA_ID
from quotemem.core.provider_budget import UNREAD_TRIES, SendsSpent
from quotemem.core.provider_diagnostics import ProviderFailureDetailV1, access_refused
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.request_budget import RequestBudget, current_budget, request_budget
from quotemem.core.source_labels import SOURCE_LABELS_VERSION
from quotemem.decide.typed_call import SendRequest, prompt_digest
from quotemem.forget.parse_reply import PARSE_SCHEMA_ID, SCREEN_SCHEMA_ID
from quotemem.providers.adapters import ProviderError
from quotemem.providers.attempts import provider_attempts
from quotemem.providers.contracts import (
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResult,
    InferenceRequest,
    InferenceResult,
    Message,
    StructuredInferenceProvider,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from quotemem.core.artifacts import SessionProviderFailureResultIndexV1

CONTROL_PROMPT_VERSION: Final = "provider-control-v1"
CONTROL_TIMEOUT_MS: Final = 60_000
CONTROL_VOTE_TOKENS: Final = 4096
RATE_LIMIT_PAUSES: Final = 8
"""Pauses for a rate limit that count as an outage: about six minutes of growing waits."""
TEXT_TRIES_SECONDS: Final = 30.0
"""The least time the ``UNREAD_TRIES`` failures of one text to embed lie apart: the service
sends a saved message again after less than a second, and a server in trouble may answer the
fixed text that long and not a longer one."""
MAX_TEXTS_TRIED: Final = 1000
"""How many failing texts are remembered."""
_SYSTEM: Final = (
    "This request checks the connection. Reply with one short JSON object of the given schema."
)
_TEXT: Final = "Hello."
_ENTITY, _MESSAGE, _QUOTE = "Eaaaaaaaaaa", "Qaaaaaaaaaa", "Caaaaaaaaaa"
_MALFORMED: Final = "schema_invalid"
_CUT: Final = frozenset({"truncated", "output_bound"})
"""A reply that was cut short or outgrew its bound was given: its length is the message's."""
_SETTLED: Final = frozenset({
    SOURCE_LABELS_VERSION, JUDGE_BATCH_V8_SCHEMA_ID, PLAIN_NAMES_SCHEMA_ID})
"""Forms whose malformed reply has its own end, which keeps the message's words: the labels
stay ambiguous, the review stays pending, the names link nobody."""


@cache
def control_messages() -> Mapping[str, str]:
    """The control question's user message for each output form an Add asks its unit, name,
    label and judge questions in, and its vote on what the user forgot; the reply schema is
    built from it, so it is well formed."""
    sentences = {"sentences": [{"id": "s1", "text": _TEXT}], "previous": ""}
    return MappingProxyType({
        EXTRACT_V12_SCHEMA_ID: canonical_json(ExtractRequestV12(
            sources=[ExtractSourceV12(
                source_id="S1", fresh=True, batch="current", role="user", speaker=None,
                speaker_handle=None, observed_at=None, text=_TEXT,
            )], entities=[], bindings=[], memories=[], catalog_truncated=False,
        )),
        SOURCE_LABELS_VERSION: canonical_json({
            "rule_version": SOURCE_LABELS_VERSION,
            "messages": [{"labels": [
                {"label_id": 0, "label": "Note", "line": "Note: hello", "line_number": 1},
            ]}],
        }),
        PLAIN_NAMES_SCHEMA_ID: canonical_json({
            "sentences": [_TEXT], "names": [{"id": "n1", "text": "hello"}]}),
        SCREEN_SCHEMA_ID: canonical_json({"task": "screen", **sentences}),
        PARSE_SCHEMA_ID: canonical_json({"task": "parse", **sentences, "target": "s1"}),
        FORGET_PICK_CLASSIFY_SCHEMA_ID: canonical_json({
            "task": "classify", "target": _TEXT, "memories": [{"id": "m1", "statement": _TEXT}],
        }),
        JUDGE_BATCH_V8_SCHEMA_ID: canonical_json(JudgeBatchRequestV8(
            catalog={
                _ENTITY: JudgeEntityEntryV8(type="entity", binding="self", entity_type="person",
                                         names=[], facts=[]),
                _MESSAGE: JudgeMessageEntryV8(
                    type="message", role="user", speaker=None,
                    said_at="2024-01-01T00:00:00.000Z", text=_TEXT, excerpt=False),
            },
            items=[JudgeBatchItemRequestV8(member_id="m1", member=JudgeMemberV8(
                statement=_TEXT, kind="state",
                time=JudgeTimeV8(text=None, valid_from=None, valid_to=None, granularity=None),
                said_at="2024-01-01T00:00:00.000Z", naming=[],
                anchors=[JudgeAnchorV8(slot=0, role="primary", binding="self", entity=_ENTITY,
                                       mention=None, candidates=[], catalog_complete=None)],
                quotes=[JudgeQuoteV8(handle=_QUOTE, source=_MESSAGE, text=_TEXT)],
                support_groups=[[_QUOTE]], context=[], sensitivity_classes=[],
                correction_requested=False, corrects_text=None, revises=[],
                entity_partition_complete=True, external_only_allowed=False, targets=[],
                history=[], tombstones=[],
            ))],
        )),
    })


def control_request(failed: InferenceRequest) -> InferenceRequest | None:
    """The control question in the form of a call: its model, schema, effort and endpoint,
    with fixed text, one send and at most ``CONTROL_TIMEOUT_MS``.

    Args:
        failed: The call that got no answer.

    Returns:
        The question, or None for a form whose missing answer no owner waits for.
    """
    text = control_messages().get(failed.schema_id)
    if text is None:
        return None
    changed: dict[str, Any] = {
        "prompt_version": CONTROL_PROMPT_VERSION,
        "messages": [Message(role="system", content=_SYSTEM), Message(role="user", content=text)],
        "timeout_ms": min(failed.timeout_ms, CONTROL_TIMEOUT_MS),
        "retry_policy": failed.retry_policy.model_copy(update={
            "max_attempts": 1, "max_read_timeouts": None,
        }),
        "call_budget": None, "retry_output_schema": False,
    }
    return InferenceRequest.model_validate(
        failed.model_copy(update=changed).model_dump(mode="python", exclude_unset=False))


def control_vote() -> SendRequest:
    """The control question as one vote on what the user forgot, for a forget, whose votes only
    tell that an answer is missing."""
    return SendRequest(
        decision="forget_ask", schema_id=FORGET_PICK_CLASSIFY_SCHEMA_ID,
        prompt_version=CONTROL_PROMPT_VERSION, prompt_digest=prompt_digest(_SYSTEM),
        system=_SYSTEM, user=control_messages()[FORGET_PICK_CLASSIFY_SCHEMA_ID],
        max_tokens=CONTROL_VOTE_TOKENS, timeout_ms=CONTROL_TIMEOUT_MS, vote=0, attempt=1)


def _malformed_outage(pause: SessionProviderFailureResultIndexV1) -> bool:
    return pause.outage and pause.provider_failure is not None and (
        pause.provider_failure.error_class == _MALFORMED)


def _rate_limited(failure: ProviderFailureDetailV1 | None) -> bool:
    return failure is not None and failure.attempts[-1].status_code == 429


class ProviderWatch:
    """What one owner invocation knows of its provider (module docstring).

    Created before the owner's first call, it keeps that point's context: a control question
    runs under the owner's own time and authority, never under the failed call's spent ones.

    Args:
        authorize: Rechecks the invocation and its lease before every control question.
        pauses: The owner's pauses, the latest last. After an outage the first call asks first.
        queued: Whether another saved message waits behind this owner.
    """

    def __init__(self, authorize: Callable[[], None],
                 pauses: Sequence[SessionProviderFailureResultIndexV1] = (), *,
                 queued: Callable[[], bool] | None = None) -> None:
        self._authorize = authorize
        self._queued = queued
        self._context = contextvars.copy_context()
        self._owner = current_budget()
        self._lock = threading.Lock()
        pause = pauses[-1] if pauses else None
        self._malformed = pause is not None and _malformed_outage(pause)
        times = sum(map(_malformed_outage, pauses))
        self._unsure = pause is not None and (
            times & times - 1 != 0 if self._malformed else pause.outage)
        self._limits = sum(_rate_limited(pause.provider_failure) for pause in pauses)
        self._sure: set[str] = set()
        """The forms asked first: a provider that answered in one may be unable to in another."""
        self._out: ProviderError | None = None
        self._replied = self._answered = 0.0
        self._answered_schema: str | None = None

    def over(self, provider: StructuredInferenceProvider) -> StructuredInferenceProvider:
        """The provider with every missing answer judged by this watch."""
        return _Watched(provider, self)

    def require(self, provider: StructuredInferenceProvider, request: InferenceRequest) -> None:
        """Refuse a call while the provider is known to be out, asking first after an outage.

        Raises:
            ProviderError: The outage.
        """
        if self._unsure and request.schema_id not in self._sure:
            with self._lock:
                if (self._out is None and request.schema_id not in self._sure
                        and (control := control_request(request)) is not None):
                    self._ask(provider, control, malformed=self._malformed)
                    self._sure.add(request.schema_id)
        if self._out is not None:
            raise _outage(self._out)

    def out(self, provider: StructuredInferenceProvider, request: InferenceRequest,
            error: ProviderError, began: float) -> bool:
        """Whether a call failed for its provider: a control question sent after the call
        ``began`` gets no answer either. Calls that fail together share one question."""
        control = control_request(request)
        malformed = error.error_class == _MALFORMED
        cut = error.schema_refusal is not None and error.schema_refusal.reason in _CUT
        if control is None or cut or malformed and request.schema_id in _SETTLED:
            return self._out is not None or access_refused(error.diagnostics)
        with self._lock:
            if self._out is None and (self._answered if malformed else self._replied) <= began:
                self._ask(provider, control, malformed=malformed)
            return self._out is not None or self.limited(error) and not (
                self._answered_schema == request.schema_id == EXTRACT_V12_SCHEMA_ID
                and self._answered > began
                and self._queued is not None and self._queued()
            )

    def limited(self, error: ProviderError) -> bool:
        """Whether a call failed for a rate limit that has not lasted ``RATE_LIMIT_PAUSES``
        of the owner's pauses yet."""
        return _rate_limited(error.diagnostics) and self._limits < RATE_LIMIT_PAUSES

    def silent(self, request: InferenceRequest, error: QuoteMemError) -> bool:
        """Whether an extraction or label call ended because its own time ran out, while the
        owner still has time and authority: the provider never answered it."""
        budget = current_budget()
        if (request.purpose != "extract" or error.code != "delivery_busy"
                or isinstance(error, SendsSpent) or budget is None or not budget.cancelled
                or self._owner is not None and self._owner.cancelled):
            return False
        self._authorize()
        return True

    def _ask(self, provider: StructuredInferenceProvider, control: InferenceRequest, *,
             malformed: bool) -> None:
        """Ask the control question. Any reply shows that the provider replies; only a valid
        one shows that it can answer, which a ``malformed`` reply left open."""
        try:
            self._context.copy().run(self._send, provider, control)
        except ProviderError as error:
            if error.error_class != _MALFORMED or malformed:
                self._out = error
                return
        else:
            self._answered = time.monotonic()
            self._answered_schema = control.schema_id
        self._replied = time.monotonic()

    def _send(self, provider: StructuredInferenceProvider, control: InferenceRequest) -> None:
        self._authorize()
        owner = self._owner
        limited = RequestBudget(control.timeout_ms / 1000 if owner is None else min(
            control.timeout_ms / 1000, max(owner.remaining(), 0.001)))
        with provider_attempts(self._authorize), request_budget(limited):
            try:
                if owner is None:
                    provider.infer(control)
                else:
                    with owner.on_cancel(limited.cancel):
                        provider.infer(control)
            except ProviderError:
                raise
            except QuoteMemError as error:
                if owner is not None:
                    owner.check()
                self._authorize()
                if error.code != "delivery_busy":
                    raise
                raise ProviderError("timeout") from None


def _outage(found: ProviderError) -> ProviderError:
    """A failure of a call the outage kept from being sent, with its evidence."""
    error = ProviderError(found.error_class, schema_refusal=found.schema_refusal)
    error.diagnostics, error.outage = found.diagnostics, True
    return error


@dataclass(frozen=True, slots=True)
class _Watched:
    provider: StructuredInferenceProvider
    watch: ProviderWatch

    def infer(self, request: InferenceRequest) -> InferenceResult:
        """Send the call; a failure leaves with ``outage`` decided."""
        self.watch.require(self.provider, request)
        began = time.monotonic()
        try:
            return self.provider.infer(request)
        except QuoteMemError as error:
            failure = error if isinstance(error, ProviderError) else (
                ProviderError("timeout") if self.watch.silent(request, error) else None)
            if failure is None:
                raise
            if not failure.outage:
                failure.outage = self.watch.out(self.provider, request, failure, began)
            if failure is error:
                raise
            raise failure from error


class TextTries:
    """How often the embedder failed for a text alone while it answered the fixed one, since
    the service started. Of a text only its digest is kept, until the embedder answers it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._failed: OrderedDict[str, tuple[int, float]] = OrderedDict()

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def suspects(self, texts: Iterable[str]) -> dict[str, None]:
        """Those of the texts that failed the last time they were sent, in order."""
        with self._lock:
            return {text: None for text in texts if self._key(text) in self._failed}

    def answered(self, texts: Sequence[str]) -> None:
        """The embedder gave these texts their vectors."""
        with self._lock:
            for text in texts:
                self._failed.pop(self._key(text), None)

    def failed(self, text: str) -> bool:
        """Note one more failure; whether the embedder is taken to accept the text never:
        after ``UNREAD_TRIES`` of them within no less than ``TEXT_TRIES_SECONDS``."""
        now = self._clock()
        with self._lock:
            key = self._key(text)
            times, since = self._failed.pop(key, (0, now))
            self._failed[key] = times + 1, since
            if len(self._failed) > MAX_TEXTS_TRIED:
                self._failed.popitem(last=False)
        return times + 1 >= UNREAD_TRIES and now - since >= TEXT_TRIES_SECONDS


@dataclass(frozen=True, slots=True)
class WatchedEmbedder:
    """The embedder with every failure judged (module docstring).

    While it answers the fixed text, each text it answers alone gets its vector. A text it
    fails for alone fails the request, which is sent again as a whole, until its tries are used
    up (`TextTries`) or the server says that it cannot take it: from then on it gets the fixed
    text's vector, so its words are kept and found, only not by their meaning. What else fails
    is an outage, or a rate limit that has not lasted yet.
    """

    embedder: EmbeddingProvider
    watch: ProviderWatch | None = None
    """The Add owner's watch, whose pauses tell how long a rate limit lasts."""
    tries: TextTries = field(default_factory=TextTries)

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        """Embed the request's texts. One that failed before is sent alone, so it takes
        nothing from the others."""
        apart = self.tries.suspects(request.texts)
        if not apart:
            return self._sent(request)
        texts = dict.fromkeys(request.texts)
        return self._joined(request, [
            [text for text in texts if text not in apart], *([text] for text in apart)])

    def _joined(self, request: EmbeddingRequest, parts: Iterable[list[str]]) -> EmbeddingResult:
        """The vectors of the request's texts, asked in ``parts``. Every part is asked before
        the failure of one text leaves, so the tries of several such texts count together. A
        part nobody answers in time is not sent again at once."""
        vectors: dict[str, list[float]] = {}
        failure: ProviderError | None = None
        result: EmbeddingResult | None = None
        for texts in filter(None, parts):
            try:
                result = self._sent(request.model_copy(update={
                    "texts": texts, "retry_policy": request.retry_policy.model_copy(
                        update={"max_read_timeouts": 1})}))
                if len(result.vectors) != len(texts):
                    raise ProviderError("schema_invalid")
            except ProviderError as error:
                if error.outage:
                    raise
                failure = error
                continue
            vectors.update(zip(texts, result.vectors, strict=True))
        if failure is not None or result is None:
            raise failure or ProviderError("schema_invalid")
        return result.model_copy(update={"vectors": [vectors[text] for text in request.texts]})

    def _sent(self, request: EmbeddingRequest) -> EmbeddingResult:
        texts = request.texts
        try:
            return self._answered(request)
        except ProviderError as error:
            failure = error
        try:
            control = self.embedder.embed(request.model_copy(update={
                "texts": [WITHHELD_MARKER],
                "retry_policy": request.retry_policy.model_copy(update={"max_attempts": 1})}))
        except ProviderError:
            failure.outage = True
            raise failure from None
        failure.outage = self.watch is not None and self.watch.limited(failure)
        if failure.outage or self.watch is None and _rate_limited(failure.diagnostics):
            raise failure
        if len(texts) > 1:
            half = len(texts) // 2
            return self._joined(request, [texts[:half], texts[half:]])
        if failure.code == "invalid_request":
            return control
        if self.watch is not None and failure.error_class != "timeout":
            # A connection that dropped once is no word on the text: an Add's owner asks again
            # at once. Who reads a saved Add early has a pause of its own for that.
            with contextlib.suppress(ProviderError):
                return self._answered(request)
        if self.tries.failed(texts[0]):
            return control
        raise failure

    def _answered(self, request: EmbeddingRequest) -> EmbeddingResult:
        """The texts' vectors, which end their tries."""
        result = self.embedder.embed(request)
        self.tries.answered(request.texts)
        return result


class Unanswered:
    """A provider that remembers why its calls got no answer, for a reader that only tells
    that one is missing."""

    def __init__(self, provider: StructuredInferenceProvider) -> None:
        self._provider = provider
        self._errors: list[ProviderError] = []

    def infer(self, request: InferenceRequest) -> InferenceResult:
        try:
            return self._provider.infer(request)
        except ProviderError as error:
            self._errors.append(error)
            raise

    def failure(self) -> ProviderError:
        """The failure to act on: one the request waits for, else the last."""
        return next((error for error in self._errors if error.waits),
                    self._errors[-1] if self._errors else ProviderError("unavailable"))
