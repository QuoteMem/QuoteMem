"""Route the core's provider calls to generic OpenAI-compatible endpoints.

An agent workspace names two fixed endpoints (``CANONICAL_CHAT_BASE_URL`` and
``CANONICAL_EMBEDDING_BASE_URL``). The routing clients here are ordinary ``httpx``
clients handed to the bench composition; each request to a canonical endpoint is
rewritten for the configured endpoint before it leaves the process:

- the URL and bearer key become the configured ones, and the core's
  ``x-aml-deadline-ms`` gateway header is dropped;
- the ``model`` field becomes the configured model;
- chat: ``json_object`` mode replaces strict ``json_schema`` when configured (the
  schema is then stated in a system message, and the core still validates every
  reply against it). For calls without thinking the probe and ordinary calls share
  one choice per endpoint and model (``agent.thinking``). Under ``none`` the choice
  starts empty. A reply that shows reasoning moves the next call to the next control.
  A named refusal retries the same call. An ambiguous refusal of an unproven control
  allows one comparison without it. Strict checks never send a bare comparison.
- chat under ``high``: a call that the core sends without thinking stays one; every other
  asks for it (``thinking: {"type": "enabled"}``)
  and requests ``reasoning_effort: "high"``. DashScope's compatible mode accepts both
  and validates the effort's value, but no effect of the effort was measurable there
  (``none``, ``low`` and ``high`` reasoned alike); the
  thinking itself comes from ``thinking: enabled`` and the model's default. Reasoning
  counts toward ``max_tokens``, so the call's output bound gets the endpoint's
  ``reasoning_room`` on top of the core's own (``REASONING_ANSWER_TOKENS`` stands in
  for a call the core leaves unbounded), and the core's bound keeps bounding the answer.
  A reasoning attempt waits at most ``reasoning_wait`` and never more than the time the
  core gave the call (its read wait and its ``x-aml-deadline-ms``, read before the header
  is dropped) less what the resend needs (``REASONING_RESEND_SECONDS`` or half that time,
  whichever is more); when less than ``REASONING_MIN_SECONDS`` would be left, the call
  goes without thinking at once (``reasoning_skips``). A reasoning reply cut off by its
  bound (``finish_reason`` ``length``) or slower than its wait is never handed to the
  core: the same call goes again without thinking, under the core's own bound and the
  core's time left, exactly as ``off`` sends it (``reasoning_cutoffs``,
  ``reasoning_timeouts``); so does a reasoning resend after a ``thinking`` refusal.
  So a reasoning reply that its bound cuts off, or that its wait ends, is never used; a
  call the core asked to go without thinking (``thinking: disabled``) goes without it;
- embeddings: ``dimensions`` is omitted when configured.

A successful reply is checked against the configured model (the configured name, or
it with a date suffix, or a configured pattern; ``quotemem.core.model_identity``). A
chat reply keeps the name it reported, which the core admits under the same configuration
and stores as the reply's model; an embedding reply is reported under the store's bound
model. A reply from any other model keeps its reported name, which the core refuses.
Embedding vectors shorter than the
store's dimension are zero-padded, which keeps every cosine similarity exactly;
missing ``index`` fields are filled by position. A reply without usage (embeddings or
chat) gets an estimate of four characters per token, and the reply is counted in
``estimated_replies``. Each role sums the prompt and completion tokens of its
successful replies, reported or estimated. Every call, success and failure is
recorded per role for ``/agent/status``. An asynchronous call cancelled after its
request went out and before its reply was read (whatever cancelled it: a judge
confirmation vote no decision needs any more, a deadline, a client that went away, a
shutdown) is counted as a call and in ``cancelled``, and the spend guard counts it as a
sent call without usage: no usage came back, and the provider may still bill the work it
did. A call cancelled before its request went out (waiting for a connection) counts
nothing, and one whose reply was already read is accounted as that reply was.
Keys never leave this module except in the outgoing ``Authorization`` header.

Two optional controls act here, on the wire (``quotemem.agent.spend``, ``quotemem.agent.pii``):
a spend guard refuses a call locally, as a 429 without any network request, once its
daily cap is reached and prices each reply's usage; and PII scrubbing replaces email
addresses and phone numbers in every outgoing text and restores them in chat replies.

Whatever the privacy-data setting (``quotemem.agent.secrets``), every recognized or
registered secret value, a forgotten one too, is replaced, before PII, by a placeholder such
as ``[secret-1]``: in each string of a chat message that is JSON (its identifier fields
excepted; a message is encoded again only when one of its strings changed) or in its plain
text, and in each embedding input. A value recognized in one text of a request is replaced
in all of them (``secrets.SecretScrubbing``). A chat reply that
is JSON has its strings restored after PII; an extraction fact whose statement, keywords
or naming hold a placeholder its own quotes do not hold keeps its quotes unrestored, so
the core refuses exactly that fact (``secret_binding_refused``), and every other string of
an extraction reply gets back only the values it may take (``secrets.restore_reply``):
outside the facts, those of the request's own fresh sources. The requests of one question to
the console's assistant share their placeholders (`Conversation`), and it restores them.

The early check of a recent message (``ingestion/early_check.py``) sends its calls through a
route view of its own (`ProviderRoutes.strict_thinking`): the same endpoints, PII scrubbing
and secret placeholders, always without extended thinking, its own health record, and its
own share of the spend guard. It shares the storing route's choice of control.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import Any, Final, Literal, cast
from urllib.parse import urlsplit

import httpx

from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.pii import Scrubbing
from quotemem.agent.proxy import provider_options
from quotemem.agent.secrets import (
    ExtractionTexts,
    SecretMatcher,
    SecretScrubbing,
    restore_reply,
)
from quotemem.agent.settings import ChatEndpoint, EmbeddingEndpoint, RoutedEnvironment
from quotemem.agent.spend import Asked, CheckSpend, Prices, SpendGuard
from quotemem.agent.thinking import Control, Thinking
from quotemem.core.calibration import Calibration
from quotemem.core.clock import now_ms
from quotemem.core.identity import canonical_json
from quotemem.core.log_words import told_failure
from quotemem.core.model_identity import (
    PROFILE_EXTENSION,
    ChatModelProfile,
    on_this_computer,
    provider_kind,
)
from quotemem.core.settings import without_keys
from quotemem.providers import call_log
from quotemem.providers.config import CANONICAL_CHAT_BASE_URL, CANONICAL_EMBEDDING_BASE_URL

_CONTROL: Final = "quotemem_thinking_control"
_COMPARE: Final = "quotemem_thinking_comparison"
_REFUSED: Final = "quotemem_refused_controls"
type _Destination = tuple[str, str, str]
type Role = Literal["chat", "embedding"]
type Part = Literal["chat", "judge", "embedding"]
"""Whose model a call asks: the judge's calls have the chat role."""
EMBEDDING_ROLE_NAME: Final[Role] = "embedding"
CONVERSATION_EXTENSION: Final = "quotemem_conversation"
"""The `Conversation` a chat request belongs to (a question to the console's assistant):

- its messages are words, read as one text also where a person typed JSON, so a value stands
  beside its label; only a tool's result is a document of the service's own, read leaf by leaf;
- its placeholders are the conversation's, and its reply keeps them as the provider wrote them:
  the assistant puts the values back where a person or a read on this computer needs them."""

SCHEMA_INSTRUCTION = (
    "Return only one JSON object, with no surrounding text, that conforms to this "
    "JSON Schema:\n"
)
"""The system message that carries the output schema in ``json_object`` mode."""
_DROPPED_REQUEST_HEADERS = frozenset({
    "authorization", "x-aml-deadline-ms", "content-length", "host", "x-api-key",
})
_DROPPED_RESPONSE_HEADERS = frozenset({"content-length", "content-encoding", "transfer-encoding"})
REASONING_RESEND_SECONDS: Final = 30.0
"""The least time a reasoning attempt leaves of its call for the resend without thinking.

A reasoning attempt waits at most the call's time less this or half that time, whichever is
more, so a resend after a cut-off or late reasoning reply still answers within the core's
deadline (non-thinking replies took 5 to 16 s on DashScope)."""
REASONING_MIN_SECONDS: Final = 10.0
"""A call that leaves a reasoning attempt less than this goes without thinking at once."""
REASONING_ANSWER_TOKENS: Final = 8_192
"""The answer room ``high`` gives a chat call whose core request sets no output bound.

An unbounded reasoning reply would wait as long as the model thinks; with this room plus
the endpoint's reasoning room the reasoning attempt is bounded, and a reply that needs more
goes again without thinking and without a bound, as under ``off``."""


@dataclass
class RoleHealth:
    """One role's call record, read by ``/agent/status``."""

    calls: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    last_success_ms: int | None = None
    last_failure_ms: int | None = None
    last_failure: str | None = None
    last_failure_told: str | None = None
    """The word a person is told for it (``log_words.told_failure``)."""
    last_failure_part: Part | None = None
    """Whose model failed; the judge's calls on its own endpoint are the chat role's too."""
    refused_until_ms: int | None = None
    """Until when the provider refuses, as its answer to the latest call said."""
    scrubbed: int = 0
    spend_refusals: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_replies: int = 0
    unreported_model: int = 0
    model_mismatch: int = 0
    padded_vectors: int = 0
    shortened_vectors: int = 0
    thinking_refused: int = 0
    reasoning_tokens: int = 0
    reasoning_cutoffs: int = 0
    reasoning_timeouts: int = 0
    reasoning_skips: int = 0
    cancelled: int = 0
    resolved_model: str | None = None
    """The model the latest admitted reply named."""
    judge_resolved_model: str | None = None
    """The model the latest admitted reply from the judge's own endpoint named."""


SECRET_COUNTERS: Final = ("scrubbed_secrets", "secret_binding_refused")
"""What the secret placeholders did: the values replaced, and the facts refused because a
reply moved one."""


@dataclass
class ProviderHealth:
    """Thread-safe call records of both roles."""

    clock_ms: Callable[[], int] = field(default=now_ms)
    chat_refused: Callable[[ChatEndpoint, httpx.Response], None] | None = None
    _roles: dict[Role, RoleHealth] = field(
        default_factory=lambda: {"chat": RoleHealth(), "embedding": RoleHealth()},
    )
    _secrets: dict[Role, dict[str, int]] = field(default_factory=lambda: {
        "chat": dict.fromkeys(SECRET_COUNTERS, 0),
        "embedding": dict.fromkeys(SECRET_COUNTERS, 0)})
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, role: Role, *, failure: str | None = None, part: Part | None = None,
               here: bool = False, resolved: str | None = None,
               judge_resolved: str | None = None, refused_seconds: float | None = None,
               **counts: int) -> None:
        """Record one finished call; ``counts`` add to the role's named counters, and
        ``resolved`` (``judge_resolved`` for the judge's own endpoint) names the model an
        admitted reply reported. A failed one is that of ``part``, the role's own unless
        named, whose model runs on this computer when it is ``here``; ``refused_seconds`` is
        how long its provider said that it goes on refusing."""
        with self._lock:
            health = self._roles[role]
            health.calls += 1
            for name, value in counts.items():
                setattr(health, name, getattr(health, name) + value)
            if resolved is not None:
                health.resolved_model = resolved
            if judge_resolved is not None:
                health.judge_resolved_model = judge_resolved
            if failure is None:
                health.consecutive_failures = 0
                health.refused_until_ms = None
                health.last_success_ms = self.clock_ms()
            else:
                health.failures += 1
                if failure != "spend_cap_reached":  # The user's own cap: no fault of a model.
                    health.consecutive_failures += 1
                    health.refused_until_ms = None if refused_seconds is None else (
                        self.clock_ms() + round(refused_seconds * 1000))
                health.last_failure_ms = self.clock_ms()
                health.last_failure = failure
                health.last_failure_told = told_failure(failure, here=here)
                health.last_failure_part = part or role

    def add(self, role: Role, **counts: int) -> None:
        """Add to the role's named counters without recording a call."""
        with self._lock:
            health = self._roles[role]
            for name, value in counts.items():
                setattr(health, name, getattr(health, name) + value)

    def record_cancel(self, role: Role) -> None:
        """Record one call its caller closed before the reply: a call without usage."""
        with self._lock:
            health = self._roles[role]
            health.calls += 1
            health.cancelled += 1

    def record_scrub(self, role: Role, replaced: int) -> None:
        """Count the texts scrubbing replaced in one outgoing request."""
        with self._lock:
            self._roles[role].scrubbed += replaced

    def add_secret(self, role: Role, name: str, value: int) -> None:
        """Add to one of `SECRET_COUNTERS`."""
        with self._lock:
            self._secrets[role][name] += value

    def refused_seconds(self) -> int:
        """How long a provider goes on refusing, as its answer to the latest call of a role
        said; 0 when none does."""
        with self._lock:
            until = max(health.refused_until_ms or 0 for health in self._roles.values())
        return max(0, math.ceil((until - self.clock_ms()) / 1000))

    def count(self, role: Role, name: str) -> int:
        """One counter of one role."""
        with self._lock:
            return cast(int, getattr(self._roles[role], name))

    def moved(self, role: Role) -> None:
        """The role has another model, address or key: what the calls to the earlier one said of
        it no longer holds. The counters go on."""
        with self._lock:
            health = self._roles[role]
            health.consecutive_failures = 0
            health.last_failure = health.last_failure_ms = None
            health.last_failure_told = health.last_failure_part = None
            health.refused_until_ms = None
            health.resolved_model = health.judge_resolved_model = None

    def snapshot(self) -> dict[Role, dict[str, object]]:
        """A copy of both roles' records."""
        with self._lock:
            return {role: {**vars(health), **self._secrets[role]}
                    for role, health in self._roles.items()}


@dataclass(frozen=True)
class Models:
    """The models of a service at one moment: each part's endpoint and the prices.

    Attributes:
        judge: The memory judge's own endpoint; None sends judge attempts to ``chat``.
    """

    chat: ChatEndpoint
    embedding: EmbeddingEndpoint
    judge: ChatEndpoint | None = None
    prices: Prices = Prices()


@dataclass(frozen=True)
class ProviderRoutes:
    """The configured endpoints, the store's dimension and the shared health record.

    A call takes one frozen copy (`of_call`) and does everything with it, so a change of the
    models (`use`) never sends a key to another model's address, and never reads or prices a
    reply as another model's.

    Attributes:
        prices: What the model of each part costs.
        spend: The daily spend guard; None where nothing is counted (a provider check).
        scrub: Replace email addresses and phone numbers in outgoing texts.
        secrets: The matcher of the secret values no request carries (``KeptSecrets.wire``),
            read for each request; None where no user's text is sent (a provider check).
        strict_thinking: Stop early checks when no control can turn off thinking.
        model_label: Hide credentials in a model name or pattern before showing it.
    """

    chat: ChatEndpoint
    embedding: EmbeddingEndpoint
    dimensions: int
    health: ProviderHealth = field(default_factory=ProviderHealth)
    spend: SpendGuard | CheckSpend | None = None
    scrub: bool = False
    secrets: Callable[[], SecretMatcher] | None = None
    strict_thinking: bool = False
    judge: ChatEndpoint | None = None
    """The memory judge's own endpoint; None sends judge attempts to ``chat``."""
    prices: Prices = field(default_factory=Prices)
    calibration_dir: Path | None = None
    cache_calibration: bool = False
    model_label: Callable[[str], str] = field(default=str, repr=False, compare=False)
    _controls: dict[_Destination, Thinking] = field(
        default_factory=dict[_Destination, Thinking], repr=False)
    _earlier: dict[tuple[bool, ChatModelProfile], ProviderRoutes] = field(
        default_factory=dict[tuple[bool, ChatModelProfile], "ProviderRoutes"], repr=False)
    """The routes before a change, by the chat model a call reads its replies by, the judge's or
    not: a call that began with that model ends with it."""
    _turning: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def client_options(
        self, options: dict[str, Any], *, asynchronous: bool = False,
    ) -> dict[str, Any]:
        """Keep local-only providers direct even with an environment proxy."""
        if self.chat.managed:
            options["trust_env"] = False
            options["follow_redirects"] = False
        return provider_options(options, asynchronous=asynchronous)

    @property
    def models(self) -> Models:
        return Models(self.chat, self.embedding, self.judge, self.prices)

    def check_view(self) -> ProviderRoutes:
        """Share the model controls while keeping separate health and spending limits."""
        spend = CheckSpend(self.spend) if isinstance(self.spend, SpendGuard) else None
        return replace(self, spend=spend, health=ProviderHealth(), strict_thinking=True,
                       _earlier={})

    def use(self, models: Models, *, share: ProviderRoutes | None = None) -> None:
        """Send every later call to these models. The embedding model and the store's
        dimension never change here (``agent/provider_settings.py``)."""
        with self._turning:
            before = replace(self)
            self._earlier.update({(judged, self._profile(judged)): before
                                  for judged in (False, True)})
            active = {(endpoint.base_url, endpoint.model, models.chat.reasoning)
                      for endpoint in (models.chat, models.judge) if endpoint is not None}
            controls = share._controls if share is not None else {
                key: value for key, value in self._controls.items() if key in active}
            object.__setattr__(self, "_controls", controls)
            for name in ("chat", "embedding", "judge", "prices"):
                object.__setattr__(self, name, getattr(models, name))
        if (before.chat, before.judge) != (models.chat, models.judge):
            self.health.moved("chat")
        if before.embedding != models.embedding:
            self.health.moved("embedding")

    def of_call(self, request: httpx.Request) -> ProviderRoutes:
        """The routes of one call, which no change reaches. The core takes no reply of another
        chat model than the one it asked (`PROFILE_EXTENSION`), so a call that a change
        overtakes between two tries ends with the models it began with."""
        with self._turning:
            now = replace(self)
            asked = request.extensions.get(PROFILE_EXTENSION)
            judged = request.extensions.get("aml_judge_attempt") is not None
            if asked is None or not self._earlier or asked == self._profile(judged):
                return now
            return self._earlier.get((judged, asked), now)

    def _profile(self, judged: bool) -> ChatModelProfile:
        """The chat model by which the core reads a reply of these routes."""
        return ChatModelProfile.from_environment(
            RoutedEnvironment(lambda: self.chat, lambda: self.judge),
            "judge" if judged else "chat")

    def chat_endpoint(self, request: httpx.Request) -> ChatEndpoint:
        """The endpoint of one chat call: the judge's for a memory judge attempt (its
        ``aml_judge_attempt`` extension) when the judge has its own, else chat's."""
        if self.judge is not None and request.extensions.get("aml_judge_attempt") is not None:
            return self.judge
        return self.chat

    def endpoint(self, role: Role, request: httpx.Request) -> ChatEndpoint | EmbeddingEndpoint:
        """The endpoint of one call."""
        return self.chat_endpoint(request) if role == "chat" else self.embedding

    def finished(self, role: Role, request: httpx.Request, failure: str | None = None, *,
                 reported: str | None = None, refused_seconds: float | None = None,
                 **counts: int) -> None:
        """Record one call by whose model it asked: ``reported``, the name an admitted reply
        gave, or why there is no usable reply (and for how long the provider refuses). A judge
        reply on its own endpoint does not stand for the chat model."""
        endpoint = self.endpoint(role, request)
        judged = endpoint is self.judge
        self.health.record(role, failure=failure, here=on_this_computer(endpoint.base_url),
                           part="judge" if judged else role, resolved=None if judged else reported,
                           judge_resolved=reported if judged else None,
                           refused_seconds=refused_seconds, **counts)

    def asked(self) -> tuple[Asked, ...]:
        """The models in use with their prices."""
        parts = (("chat", self.chat, self.prices.chat), ("judge", self.judge, self.prices.judge),
                 ("embedding", self.embedding, self.prices.embedding))
        return tuple(Asked(f"{part} {endpoint.model} {urlsplit(endpoint.base_url).netloc}", price)
                     for part, endpoint, price in parts if endpoint is not None)

    def _charge(self, role: Role, request: httpx.Request, usage: object = None) -> None:
        """Count one call that was sent, at the price of the model it went to."""
        if self.spend is None:
            return
        chat, *judge, embedding = self.asked()
        called = embedding if role == EMBEDDING_ROLE_NAME else (
            judge[0] if self.chat_endpoint(request) is self.judge else chat)
        self.spend.charge(role, usage, called)

    def _thinking(self, endpoint: ChatEndpoint) -> Thinking:
        key = endpoint.base_url, endpoint.model, self.chat.reasoning
        with self._turning:
            if key not in self._controls:
                self._controls[key] = Thinking(bare=self.chat.reasoning == "none")
            return self._controls[key]

    def thinking_unavailable(self, part: str = "chat") -> bool:
        """Whether this model has rejected or ignored every control."""
        endpoint = self.chat if part == "chat" else self.judge if part == "judge" else None
        return endpoint is not None and self._thinking(endpoint).unavailable

    def role(self, request: httpx.Request) -> Role:
        """The role of a request to a canonical endpoint.

        Raises:
            httpx.UnsupportedProtocol: For any other destination, which an agent
                composition never sends.
        """
        url = str(request.url)
        if url.startswith(CANONICAL_CHAT_BASE_URL + "/"):
            return "chat"
        if url.startswith(CANONICAL_EMBEDDING_BASE_URL + "/"):
            return "embedding"
        raise httpx.UnsupportedProtocol("Agent routing has no endpoint for this request")

    def route(self, request: httpx.Request) -> tuple[Role, str, httpx.Request]:
        """Rewrite one canonical request for its configured endpoint.

        Returns:
            (role, the model name the core requested, the outgoing request).
        """
        role, logical, outgoing, _ = self.route_scrubbed(request)
        return role, logical, outgoing

    def route_scrubbed(
        self, request: httpx.Request, *, thinking: bool = True, spent: float | None = None,
        compare: Control | None = None, refused: tuple[Control, ...] = (),
    ) -> tuple[Role, str, httpx.Request, WireScrubbing | None]:
        """``route``, also returning the placeholders scrubbing issued (None when off).

        A retry after a cut or late reasoning reply goes without thinking.
        A comparison omits every thinking control. ``spent`` is the time in
        seconds earlier attempts of this call took, None for its first attempt; under
        ``high`` it comes off the time the core gave the call. A resend is told by
        ``spent`` being set, never by its value: Windows' monotonic clock ticks every
        15.6 ms, so an attempt shorter than one tick has spent 0.0.
        """
        role = self.role(request)
        payload = cast(dict[str, Any], json.loads(request.content))
        logical = cast(str, payload.get("model", ""))
        scrubbing = Scrubbing() if self.scrub else None
        matcher = self.secrets() if self.secrets is not None else None
        hidden: SecretScrubbing | None = None
        extraction: ExtractionTexts | None = None
        secret_count = 0
        control: Control | None = None
        high = role == "chat" and self.chat.reasoning == "high" and not self.strict_thinking
        left = _time_left(request, spent or 0.0) if high or spent is not None else None
        wait: float | None = None
        if high and thinking and not _thinking_off(payload):
            wait = _attempt_wait(self.chat.reasoning_wait, left)
            if wait is None:
                thinking = False
                self.health.add(role, reasoning_skips=1)
        talk = _conversation(request)
        if talk is not None and scrubbing is not None:
            scrubbing = talk.contacts
        if role == "chat":
            chat = self.chat_endpoint(request)
            endpoint: ChatEndpoint | EmbeddingEndpoint = chat
            base, canonical = chat.base_url, CANONICAL_CHAT_BASE_URL
            if matcher is not None:
                hidden = SecretScrubbing(matcher) if talk is None else talk.begin()
                extraction = _scrub_secret_messages(payload, hidden,
                                                    conversation=talk is not None)
                secret_count = hidden.replaced
            if scrubbing is not None:
                _scrub_messages(payload, scrubbing)
            control = self._chat_payload(payload, thinking=thinking, endpoint=chat,
                                         bare=compare is not None, refused=refused)
        else:
            endpoint = self.embedding
            base, canonical = self.embedding.base_url, CANONICAL_EMBEDDING_BASE_URL
            payload["model"] = self.embedding.model
            if not self.embedding.send_dimensions:
                payload.pop("dimensions", None)
            if matcher is not None:
                secret_count = _scrub_secret_inputs(payload, matcher)
            if scrubbing is not None:
                _scrub_inputs(payload, scrubbing)
        if scrubbing is not None and scrubbing.replaced:
            self.health.record_scrub(role, scrubbing.replaced)
        if secret_count:
            self.health.add_secret(role, "scrubbed_secrets", secret_count)
        headers = [
            (name, value) for name, value in request.headers.multi_items()
            if name.lower() not in _DROPPED_REQUEST_HEADERS
        ]
        if endpoint.api_key:
            headers.append(("Authorization", f"Bearer {endpoint.api_key}"))
        call_log.routed(provider_kind(endpoint.base_url), endpoint.model)
        extensions: Mapping[str, Any] = request.extensions
        if refused:
            extensions = {**extensions, _REFUSED: refused}
        if compare is not None:
            extensions = {**extensions, _COMPARE: compare}
        elif control is not None:
            extensions = {**extensions, _CONTROL: control}
        if wait is not None:
            extensions = _read_wait(extensions, wait, shortened=True)
        elif spent is not None and left is not None:
            extensions = _read_wait(extensions, max(1.0, left), shortened=False)
        outgoing = httpx.Request(
            request.method, base + str(request.url)[len(canonical):], headers=headers,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            extensions=extensions,
        )
        wire = None if scrubbing is None and hidden is None else WireScrubbing(
            scrubbing, hidden, extraction)
        return role, logical, outgoing, wire

    def _uncontrolled(self, role: Role, outgoing: httpx.Request) -> bool:
        """A strict check needs an actual control, even while none is still learning."""
        sent = outgoing.extensions.get(_CONTROL)
        return self.strict_thinking and role == "chat" and (
            not isinstance(sent, Control) or not sent.name)

    def refusal(self, role: Role, request: httpx.Request,
                outgoing: httpx.Request) -> httpx.Response | None:
        """A local 429 when the spend guard refuses this call, a local 400 for a chat call of a
        strict view with no remaining control, else None."""
        if role == "chat" and not self.chat.api_key and (
            isinstance(self.embedding.command, LocalModel)
            and self.embedding.command.files.cache is not None
        ):
            return httpx.Response(401, json={"error": {"code": "chat_required"}},
                                  request=request)
        if self._uncontrolled(role, outgoing):
            self.finished(role, request, "thinking_refused")
            call_log.refused("thinking_refused")
            return httpx.Response(400, json={"error": {
                "code": "thinking_refused",
                "message": "No control is available to turn off thinking",
            }}, request=request)
        if self.spend is None or self.spend.admit(role):
            return None
        self.finished(role, request, "spend_cap_reached", spend_refusals=1)
        call_log.refused("spend_cap_reached")
        return httpx.Response(429, json={"error": {
            "code": "spend_cap_reached", "message": "The daily provider spend cap is reached",
        }}, headers={"retry-after": str(self.spend.retry_after_seconds())}, request=request)

    def _chat_payload(self, payload: dict[str, Any], *, thinking: bool,
                      endpoint: ChatEndpoint, bare: bool,
                      refused: tuple[Control, ...]) -> Control | None:
        payload["model"] = endpoint.model
        response_format = payload.get("response_format")
        if self.chat.structured_output == "json_object" and isinstance(response_format, dict):
            described = cast(dict[str, Any], response_format)
            schema = cast(dict[str, Any], described.get("json_schema") or {}).get("schema")
            payload["response_format"] = {"type": "json_object"}
            if schema is not None:
                messages = cast(list[Any], payload.get("messages") or [])
                payload["messages"] = [{
                    "role": "system",
                    "content": SCHEMA_INSTRUCTION + json.dumps(
                        schema, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                    ),
                }, *messages]
        reasoning = "off" if self.strict_thinking else self.chat.reasoning
        if reasoning in ("off", "none") or (
                reasoning == "high" and (not thinking or _thinking_off(payload))):
            return self._thinking(endpoint).apply(payload, high=False, bare=bare, refused=refused)
        if reasoning == "high":
            bound = payload.get("max_tokens")
            answer = bound if type(bound) is int and bound > 0 else REASONING_ANSWER_TOKENS
            payload["max_tokens"] = answer + self.chat.reasoning_room
            return self._thinking(endpoint).apply(payload, high=True)
        if reasoning == "effort":
            payload.pop("thinking", None)
        return None

    def reasoning_cut(self, role: Role, outgoing: httpx.Request,
                      response: httpx.Response) -> bool:
        """Whether this is a reasoning reply its bound cut off; records and charges it.

        The caller sends the call again without thinking, so the cut reply never reaches
        the core; its usage is still counted and charged, as the provider bills it.
        """
        if (role != "chat" or self.chat.reasoning != "high" or not response.is_success
                or not outgoing.extensions.get(_SHORTENED_WAIT)):
            return False
        try:
            values = cast(dict[str, Any], json.loads(response.content))
            choice: object = cast(list[Any], values["choices"])[0]
        except (ValueError, RecursionError, KeyError, IndexError, TypeError):
            return False
        if not isinstance(choice, dict) or (
            cast(dict[str, Any], choice).get("finish_reason") != "length"
        ):
            return False
        usage = values.get("usage")
        reported = cast(dict[str, Any], usage) if isinstance(usage, dict) else {}
        self._charge(role, outgoing, reported or None)
        entered = _token_count(reported.get("prompt_tokens"))
        written = _token_count(reported.get("completion_tokens"))
        self.health.add(role, reasoning_cutoffs=1, prompt_tokens=entered,
                        completion_tokens=written, reasoning_tokens=_reasoning_tokens(reported))
        call_log.resent("truncated", tokens_in=entered or None, tokens_out=written or None)
        return True

    def reasoning_late(self, role: Role, outgoing: httpx.Request, error: Exception) -> bool:
        """Whether ``error`` is the reasoning wait running out; records it.

        Only a read timeout of a reasoning attempt, whose wait ``high`` set, counts: the
        core's own wait running out on a call without thinking stays the core's timeout.
        """
        if (role != "chat" or self.chat.reasoning != "high"
                or not isinstance(error, httpx.ReadTimeout)
                or not outgoing.extensions.get(_SHORTENED_WAIT)):
            return False
        # The provider may bill the unanswered call; no usage came back to price.
        self._charge(role, outgoing)
        self.health.add(role, reasoning_timeouts=1)
        call_log.resent("timeout")
        return True

    def cancelled(self, role: Role, request: httpx.Request) -> None:
        """Count a call its caller closed before the reply (no usage came back)."""
        # The provider may bill the unanswered call; no usage came back to price.
        self._charge(role, request)
        self.health.record_cancel(role)

    def retry(
        self, role: Role, request: httpx.Request, outgoing: httpx.Request,
        response: httpx.Response | None, started: float,
    ) -> tuple[Role, str, httpx.Request, WireScrubbing | None] | None:
        """Resend a cut or late reply, a named refusal or one unproven control."""
        thinking = False
        compare = None
        refused: tuple[Control, ...] = outgoing.extensions.get(_REFUSED, ())
        if response is not None and not self.reasoning_cut(role, outgoing, response):
            sent = outgoing.extensions.get(_CONTROL)
            if not isinstance(sent, Control) or (refusal := sent.rejection(response)) is None:
                return None
            choice = self._thinking(self.chat_endpoint(outgoing))
            if refusal:
                refused = (*refused, sent)
                if choice.advance(sent, refusal):
                    self.health.add(role, thinking_refused=1)
                thinking = bool(outgoing.extensions.get(_SHORTENED_WAIT))
            elif not self.strict_thinking and choice.compare(sent):
                compare = sent
            else:
                return None
        routed = self.route_scrubbed(request, thinking=thinking, compare=compare,
                                     refused=refused, spent=time.monotonic() - started)
        if self._uncontrolled(role, routed[2]):
            return None
        if response is not None and not response.is_success:
            call_log.resent("thinking_comparison" if compare else "thinking_refused")
        return routed

    def adapt(
        self, role: Role, logical: str, request: httpx.Request, response: httpx.Response,
        scrubbing: WireScrubbing | None = None,
    ) -> httpx.Response:
        """Map one reply back to the core's identities and record the call.

        A chat reply has every placeholder ``scrubbing`` issued restored first, but for one of
        a `Conversation`, which restores its own.
        """
        if not response.is_success:
            self._charge(role, request)
            self.finished(role, request, f"http_{response.status_code}",
                          refused_seconds=_retry_after(response.headers))
            if role == "chat" and self.health.chat_refused:
                self.health.chat_refused(self.chat_endpoint(request), response)
            return response
        try:
            raw: object = json.loads(response.content)
        except (ValueError, RecursionError):
            self.finished(role, request, "reply_not_json")
            return response
        if not isinstance(raw, dict):
            self.finished(role, request, "reply_not_object")
            return response
        values = cast(dict[str, Any], raw)
        counts: dict[str, int] = {}
        endpoint = self.endpoint(role, request)
        reported = values.get("model")
        if reported is None or reported == "":
            # Some local servers omit it; the request went only to this endpoint.
            reported = endpoint.model
            counts["unreported_model"] = 1
        failure: str | None = None
        if ChatModelProfile(endpoint.model, endpoint.model_pattern).admits(reported):
            # A chat reply keeps the model it reported, which the core admits under the same
            # configuration and stores; an embedding reply names the store's bound model.
            values["model"] = reported if role == "chat" else logical
        else:
            # The name goes into an error, and a provider can name the key it was sent.
            values["model"] = without_keys(reported, endpoint.api_key) if (
                isinstance(reported, str)) else reported
            counts["model_mismatch"] = 1
            failure = "model_mismatch"
        if role == "embedding":
            counts.update(self._embedding_reply(values))
        elif scrubbing is not None and _conversation(request) is None:
            if scrubbing.pii is not None:
                _restore_choices(values, scrubbing.pii)
            if scrubbing.secrets is not None:
                refused = _restore_secret_choices(values, scrubbing.secrets,
                                                  scrubbing.extraction)
                if refused:
                    self.health.add_secret(role, "secret_binding_refused", refused)
        counts.update(_usage(role, values, request))
        if failure is None and role == "chat":
            compared = response.request.extensions.get(_COMPARE)
            sent = response.request.extensions.get(_CONTROL)
            if isinstance(compared, Control):
                if self._thinking(self.chat_endpoint(request)).advance(compared, ""):
                    self.health.add(role, thinking_refused=1)
            elif isinstance(sent, Control):
                self._thinking(self.chat_endpoint(request)).observe(
                    sent, values, counts.get("reasoning_tokens", 0))
        if "estimated_replies" in counts:
            call_log.estimated()
        self._charge(role, request, values.get("usage"))
        self.finished(role, request, failure,
                      reported=None if failure is not None else cast(str, reported), **counts)
        headers = [
            (name, value) for name, value in response.headers.multi_items()
            if name.lower() not in _DROPPED_RESPONSE_HEADERS
        ]
        return httpx.Response(
            response.status_code, headers=headers, request=request,
            # A reply cut inside an emoji can hold half of a character, which UTF-8 cannot.
            content=json.dumps(values, ensure_ascii=False).encode("utf-8", errors="replace"),
        )

    def _embedding_reply(self, values: dict[str, Any]) -> dict[str, int]:
        """Fit each vector to the store: a shorter one is filled up with zeros, which change
        neither norms nor dot products, and a longer one is cut if its model allows it."""
        counts: dict[str, int] = {}
        entries = values.get("data")
        if isinstance(entries, list):
            for position, entry in enumerate(cast(list[Any], entries)):
                if not isinstance(entry, dict):
                    continue
                item = cast(dict[str, Any], entry)
                item.setdefault("index", position)
                vector = item.get("embedding")
                if not isinstance(vector, list):
                    continue
                numbers = cast(list[Any], vector)
                if (missing := self.dimensions - len(numbers)) > 0:
                    item["embedding"] = [*numbers, *([0.0] * missing)]
                    counts["padded_vectors"] = counts.get("padded_vectors", 0) + 1
                elif missing and self.embedding.shorten:
                    item["embedding"] = _unit(numbers[:self.dimensions])
                    counts["shortened_vectors"] = counts.get("shortened_vectors", 0) + 1
        return counts


def _retry_after(headers: httpx.Headers) -> float | None:
    """The seconds of a ``Retry-After``; None without one or for one that names a date."""
    try:
        seconds = float(headers.get("retry-after", ""))
    except ValueError:
        return None
    return seconds if 0 <= seconds < 1e9 else None


def _unit(numbers: list[Any]) -> list[Any]:
    """The same direction at length one. Anything that is not a direction stays as it is, for
    the caller's own check to refuse."""
    if not all(isinstance(value, int | float) for value in numbers):
        return numbers
    length = math.hypot(*numbers)
    return [value / length for value in numbers] if 0 < length < math.inf else numbers


def _scrub_messages(payload: dict[str, Any], scrubbing: Scrubbing) -> None:
    """Scrub every chat message's text, reserving placeholders the texts already hold."""
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return
    entries = [cast(dict[str, Any], entry) for entry in cast(list[Any], messages)
               if isinstance(entry, dict)]
    parts: list[dict[str, Any]] = []
    for entry in entries:
        content = entry.get("content")
        if isinstance(content, str):
            scrubbing.reserve(content)
        elif isinstance(content, list):
            for part in cast(list[Any], content):
                values = cast(dict[str, Any], part) if isinstance(part, dict) else {}
                if isinstance(values.get("text"), str):
                    parts.append(values)
                    scrubbing.reserve(cast(str, values["text"]))
    for entry in entries:
        if isinstance(entry.get("content"), str):
            entry["content"] = scrubbing.scrub(cast(str, entry["content"]))
    for part in parts:
        part["text"] = scrubbing.scrub(cast(str, part["text"]))


class Conversation:
    """The placeholders of one question to the console's assistant, in all it sends: its
    messages and what its tools read.

    The model names a value by its placeholder, in its answer and in a tool's arguments, and
    never sees the value. Equal values have one placeholder, and so have the spellings of one
    contact, so a condition on one (SQL over the rows read) finds the rows that hold it. The
    values go back only on this computer: into a read's request and into what the page shows
    (`restored`, `values_in`).

    Args:
        matcher: The secret values no request carries (``privacy.Privacy.provider``).
    """

    def __init__(self, matcher: Callable[[], SecretMatcher] | None = None) -> None:
        self._matcher = matcher or SecretMatcher
        self.secrets = SecretScrubbing(self._matcher())
        self.contacts = Scrubbing()

    def begin(self) -> SecretScrubbing:
        """Before a request or a read is written: the secret placeholders, which look for the
        values registered since too."""
        self.secrets.follow(self._matcher())
        return self.secrets

    def heard(self, text: str) -> str:
        """``text`` as it is, once its values and the placeholders it holds are known: such a
        placeholder is never issued, and a value is replaced also where no label names it."""
        self.secrets.read(text)
        self.contacts.reserve(text)
        return text

    def text(self, text: str) -> str:
        """``text`` with every value as its placeholder."""
        return self.contacts.scrub(self.secrets.scrub(text))

    def name(self, text: str) -> str:
        """An identifier or an object key, with every registered value as its placeholder."""
        return self.secrets.scrub_name(text)

    def originals(self) -> Iterable[str]:
        """The secret values replaced so far."""
        return self.secrets.originals.values()

    def restored(self, value: object) -> object:
        """A JSON value with the values back in its strings."""
        if isinstance(value, str):
            # A contact can hold a secret's placeholder; a secret holds none.
            return self.secrets.restore(self.contacts.restore(value))
        if isinstance(value, list):
            return [self.restored(item) for item in cast(list[object], value)]
        if isinstance(value, dict):
            return {key: self.restored(item)
                    for key, item in cast(dict[str, object], value).items()}
        return value

    def values_in(self, text: str) -> dict[str, object]:
        """The placeholders ``text`` holds, each with its value."""
        issued = {**self.contacts.originals, **self.secrets.originals}
        return {token: self.restored(token) for token in issued if token in text}


def _conversation(request: httpx.Request) -> Conversation | None:
    """The conversation a request belongs to (`CONVERSATION_EXTENSION`)."""
    found: object = request.extensions.get(CONVERSATION_EXTENSION)
    return found if isinstance(found, Conversation) else None


@dataclass(frozen=True)
class WireScrubbing:
    """What one outgoing request replaced: PII placeholders, secret placeholders and, for an
    extraction request, its texts (scrubbed) that its reply may take values from."""

    pii: Scrubbing | None
    secrets: SecretScrubbing | None
    extraction: ExtractionTexts | None = None


def _extraction_texts(value: object) -> ExtractionTexts | None:
    """An extraction request's texts (one with ``sources``): its listed memories' string
    leaves by handle, its sources' texts and its fresh sources' texts; else None."""
    if not isinstance(value, dict):
        return None
    fields = cast(dict[str, object], value)
    listed = fields.get("sources")
    if not isinstance(listed, list):
        return None
    sources = [cast(dict[str, object], source) for source in cast(list[object], listed)
               if isinstance(source, dict)]
    memories: dict[str, tuple[str, ...]] = {}
    found = fields.get("memories")
    for memory in cast(list[object], found) if isinstance(found, list) else []:
        if not isinstance(memory, dict):
            continue
        entry = cast(dict[str, object], memory)
        if isinstance(handle := entry.get("handle"), str):
            memories[handle] = tuple(_leaves(entry))
    return ExtractionTexts(
        memories=memories,
        sources=tuple(text for source in sources if isinstance(text := source.get("text"), str)),
        fresh=tuple(text for source in sources
                    if source.get("fresh") is True and isinstance(text := source.get("text"), str)))


def _leaves(value: object) -> list[str]:
    """Every string leaf of a JSON value."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in cast(list[object], value) for text in _leaves(item)]
    if isinstance(value, dict):
        return [text for item in cast(dict[str, object], value).values()
                for text in _leaves(item)]
    return []


def _document(content: str) -> object | None:
    """The JSON object or array ``content`` is, else None."""
    try:
        loaded: object = json.loads(content)
    except (ValueError, RecursionError):
        return None
    return cast(object, loaded) if isinstance(loaded, dict | list) else None


def _scrub_secret_messages(payload: dict[str, Any], scrubbing: SecretScrubbing, *,
                           conversation: bool = False) -> ExtractionTexts | None:
    """Replace the secret values in every chat message: a document the service wrote (JSON)
    leaf by leaf, any other one, and what a person or the model says in a ``conversation``
    (`CONVERSATION_EXTENSION`), as one text. For an extraction request, its texts as scrubbed
    (None for any other request)."""
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return None
    entries = [cast(dict[str, Any], entry) for entry in cast(list[Any], messages)
               if isinstance(entry, dict)]
    parsed: list[tuple[dict[str, Any], object | None]] = []
    for entry in entries:
        content = entry.get("content")
        if not isinstance(content, str):
            continue
        document = _document(content) if (
            not conversation or entry.get("role") == "tool") else None
        parsed.append((entry, document))
        if document is None:
            scrubbing.read(content)
        else:
            scrubbing.read_leaves(document)
    extraction: ExtractionTexts | None = None
    for entry, document in parsed:
        content = cast(str, entry["content"])
        if document is None:
            entry["content"] = scrubbing.scrub(content)
            continue
        scrubbed, changed = scrubbing.scrub_leaves(document)
        if changed:
            entry["content"] = canonical_json(scrubbed)
        extraction = _extraction_texts(scrubbed) or extraction
    return extraction


def _scrub_secret_inputs(payload: dict[str, Any], matcher: SecretMatcher) -> int:
    """Replace the secret values of every embedding input, each input's placeholders
    numbered on their own (`SecretScrubbing.alone`); how many were replaced."""
    texts = payload.get("input")
    inputs = [texts] if isinstance(texts, str) else (
        cast(list[Any], texts) if isinstance(texts, list) else [])
    request = SecretScrubbing(matcher)
    for text in inputs:
        if isinstance(text, str):
            request.read(text)
    count = 0
    scrubbed: list[Any] = []
    for text in inputs:
        if isinstance(text, str):
            own = request.alone()
            text = own.scrub(text)
            count += own.replaced
        scrubbed.append(text)
    if count:
        payload["input"] = scrubbed[0] if isinstance(texts, str) else scrubbed
    return count


def _restore_secret_choices(values: dict[str, Any], scrubbing: SecretScrubbing,
                            extraction: ExtractionTexts | None) -> int:
    """Restore secret placeholders in every chat choice whose content is JSON
    (`restore_reply`); a choice that is not JSON keeps them (the core refuses it). How many
    facts were refused."""
    choices = values.get("choices")
    if not isinstance(choices, list) or not scrubbing.originals:
        return 0
    refused = 0
    for choice in cast(list[Any], choices):
        message = cast(dict[str, Any], choice).get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            continue
        content = cast(dict[str, Any], message).get("content")
        if not isinstance(content, str) or not scrubbing.issued_in(content):
            continue
        try:
            document: object = json.loads(content)
        except (ValueError, RecursionError):
            continue
        restored, count = restore_reply(document, scrubbing, extraction)
        refused += count
        cast(dict[str, Any], message)["content"] = json.dumps(
            restored, ensure_ascii=False, separators=(",", ":"))
    return refused


def _scrub_inputs(payload: dict[str, Any], scrubbing: Scrubbing) -> None:
    """Scrub embedding inputs; vectors of scrubbed text are never restored."""
    texts = payload.get("input")
    if isinstance(texts, str):
        payload["input"] = scrubbing.scrub(texts)
    elif isinstance(texts, list):
        payload["input"] = [scrubbing.scrub(text) if isinstance(text, str) else text
                            for text in cast(list[Any], texts)]


def _restore_choices(values: dict[str, Any], scrubbing: Scrubbing) -> None:
    """Restore the issued placeholders in every chat choice's content."""
    choices = values.get("choices")
    if not isinstance(choices, list) or not scrubbing.originals:
        return
    for choice in cast(list[Any], choices):
        message = cast(dict[str, Any], choice).get("message") if isinstance(choice, dict) else None
        if isinstance(message, dict):
            content = cast(dict[str, Any], message).get("content")
            if isinstance(content, str):
                cast(dict[str, Any], message)["content"] = scrubbing.restore(content)


def _tokens(characters: int) -> int:
    return max(1, math.ceil(characters / 4))


def _token_count(value: object) -> int:
    return value if type(value) is int and value >= 0 else 0


def _reasoning_tokens(usage: dict[str, Any]) -> int:
    """A reply's reported reasoning tokens (``completion_tokens_details``), else 0."""
    details = usage.get("completion_tokens_details")
    if not isinstance(details, dict):
        return 0
    return _token_count(cast(dict[str, Any], details).get("reasoning_tokens"))


_SHORTENED_WAIT: Final = "aml_agent_reasoning_wait"
"""The outgoing extension marking a reasoning attempt, whose read wait ``high`` set."""


def _thinking_off(payload: dict[str, Any]) -> bool:
    """Whether the core asked this call to go without thinking."""
    thinking = payload.get("thinking")
    return thinking == "disabled" or (
        isinstance(thinking, dict) and cast(dict[str, Any], thinking).get("type") == "disabled"
    )


def _time_left(request: httpx.Request, spent: float) -> float | None:
    """The seconds the core gave this call, less ``spent``; None when it set no limit.

    The core bounds a call by its read wait and, for a call under a request budget, by
    the whole send (``post_with_budget``); the adapter states the smaller of the two in
    ``x-aml-deadline-ms``.
    """
    limits: list[float] = []
    timeout = request.extensions.get("timeout")
    if isinstance(timeout, dict):
        read = cast(dict[str, Any], timeout).get("read")
        if isinstance(read, int | float):
            limits.append(float(read))
    header = request.headers.get("x-aml-deadline-ms")
    if header is not None:
        try:
            limits.append(int(header) / 1000)
        except ValueError:
            pass
    return None if not limits else min(limits) - spent


def _attempt_wait(reasoning_wait: float, left: float | None) -> float | None:
    """The wait of a reasoning attempt, or None when the call has no time for one."""
    if left is None:
        return reasoning_wait
    wait = min(reasoning_wait, left - max(REASONING_RESEND_SECONDS, left / 2))
    return wait if wait >= REASONING_MIN_SECONDS else None


def _read_wait(extensions: Mapping[str, Any], seconds: float, *,
               shortened: bool) -> Mapping[str, Any]:
    """``extensions`` with the read wait at most ``seconds``.

    ``shortened`` marks a reasoning attempt, whose timeout is then ``high``'s own.
    """
    timeout = extensions.get("timeout")
    waits = dict(cast(dict[str, Any], timeout)) if isinstance(timeout, dict) else {}
    read = waits.get("read")
    if read is None or read > seconds:
        waits["read"] = seconds
    marked = {_SHORTENED_WAIT: True} if shortened else {}
    return {**extensions, "timeout": waits, **marked}


def _usage(role: Role, values: dict[str, Any], request: httpx.Request) -> dict[str, int]:
    """Estimate missing usage in place and return the reply's token counts."""
    usage = values.get("usage")
    if isinstance(usage, dict):
        reported = cast(dict[str, Any], usage)
        prompt = _token_count(reported.get("prompt_tokens", reported.get("total_tokens")))
        completion = _token_count(reported.get("completion_tokens")) if role == "chat" else 0
        counts = {"prompt_tokens": prompt, "completion_tokens": completion}
        if role == "chat" and (reasoning := _reasoning_tokens(reported)):
            counts["reasoning_tokens"] = reasoning
        return counts
    sent = cast(dict[str, Any], json.loads(request.content))
    if role == "embedding":
        prompt = _tokens(sum(len(text) for text in cast(list[Any], sent.get("input") or [])
                             if isinstance(text, str)))
        values["usage"] = {"prompt_tokens": prompt, "total_tokens": prompt}
        return {"prompt_tokens": prompt, "completion_tokens": 0, "estimated_replies": 1}
    prompt = _tokens(sum(
        len(content) for message in cast(list[Any], sent.get("messages") or [])
        if isinstance(message, dict)
        and isinstance(content := cast(dict[str, Any], message).get("content"), str)
    ))
    completion = _tokens(sum(
        len(content) for choice in cast(list[Any], values.get("choices") or [])
        if isinstance(choice, dict)
        and isinstance(message := cast(dict[str, Any], choice).get("message"), dict)
        and isinstance(content := cast(dict[str, Any], message).get("content"), str)
    ))
    values["usage"] = {"prompt_tokens": prompt, "completion_tokens": completion,
                       "total_tokens": prompt + completion}
    return {"prompt_tokens": prompt, "completion_tokens": completion, "estimated_replies": 1}


class RoutedClient(httpx.Client):
    """A synchronous client that sends canonical provider requests through ``routes``.

    Without a transport of its own it reaches the providers by the system-proxy rules of
    `quotemem.agent.proxy` (`provider_options`).
    """

    def __init__(self, routes: ProviderRoutes, **kwargs: Any) -> None:
        super().__init__(**routes.client_options(kwargs))
        self.routes = routes

    @cached_property
    def embedding_calibration(self) -> Calibration:
        """Share one verified profile between provider admission and store bootstrap."""
        from quotemem.agent.calibration import calibrate

        return calibrate(self, self.routes)

    @property
    def embedding_timeout_ms(self) -> int | None:
        """Use the launch timeout up to the core's five-minute provider attempt limit."""
        command = self.routes.embedding.command
        return min(300_000, int(command.timeout * 1000)) if command else None

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        """Route, send and adapt one request; a spend refusal sends nothing."""
        routes = self.routes.of_call(request)
        started = time.monotonic()
        role, logical, outgoing, scrubbing = routes.route_scrubbed(request)
        refused = routes.refusal(role, request, outgoing)
        if refused is not None:
            return refused
        try:
            command = routes.embedding.command if role == EMBEDDING_ROLE_NAME else None
            if command:
                left = _time_left(request, time.monotonic() - started)
                response = command.send(outgoing, left)
            else:
                while True:
                    response = self._attempt(routes, role, outgoing, **kwargs)
                    retry = routes.retry(role, request, outgoing, response, started)
                    if retry is None:
                        assert response is not None
                        break
                    if response is not None:
                        response.close()
                    role, logical, outgoing, scrubbing = retry
        except Exception as error:
            routes.finished(role, request, type(error).__name__)
            raise
        return routes.adapt(role, logical, request, response, scrubbing)

    def _attempt(self, routes: ProviderRoutes, role: Role, outgoing: httpx.Request,
                 **kwargs: Any) -> httpx.Response | None:
        """Send one attempt; None when it was a reasoning attempt that ran out of its wait."""
        try:
            response = super().send(outgoing, **kwargs)
            response.read()
        except httpx.ReadTimeout as error:
            if not routes.reasoning_late(role, outgoing, error):
                raise
            return None
        return response


class RoutedAsyncClient(httpx.AsyncClient):
    """The asynchronous counterpart, used for the core's bounded calls."""

    def __init__(self, routes: ProviderRoutes, **kwargs: Any) -> None:
        super().__init__(**routes.client_options(kwargs, asynchronous=True))
        self.routes = routes

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        """Route, send and adapt one request; a spend refusal sends nothing."""
        routes = self.routes.of_call(request)
        started = time.monotonic()
        role, logical, outgoing, scrubbing = routes.route_scrubbed(request)
        refused = routes.refusal(role, request, outgoing)
        if refused is not None:
            return refused
        unread = _Unread()
        try:
            command = routes.embedding.command if role == EMBEDDING_ROLE_NAME else None
            if command:
                left = _time_left(request, time.monotonic() - started)
                unread.sent = True
                response = await command.send_async(outgoing, left)
                unread.sent = False
            else:
                while True:
                    response = await self._attempt(routes, role, outgoing, unread, **kwargs)
                    retry = routes.retry(role, request, outgoing, response, started)
                    if retry is None:
                        assert response is not None
                        break
                    if response is not None:
                        await response.aclose()
                    role, logical, outgoing, scrubbing = retry
        except asyncio.CancelledError:
            if unread.sent:
                routes.cancelled(role, request)
            raise
        except Exception as error:
            routes.finished(role, request, type(error).__name__)
            raise
        return routes.adapt(role, logical, request, response, scrubbing)

    async def _attempt(self, routes: ProviderRoutes, role: Role, outgoing: httpx.Request,
                       unread: _Unread, **kwargs: Any) -> httpx.Response | None:
        """Send one attempt; None when it was a reasoning attempt that ran out of its wait."""
        try:
            return await self._read(outgoing, unread, **kwargs)
        except httpx.ReadTimeout as error:
            if not routes.reasoning_late(role, outgoing, error):
                raise
            unread.sent = False  # charged as an unanswered call
            return None

    async def _read(self, outgoing: httpx.Request, unread: _Unread,
                    **kwargs: Any) -> httpx.Response:
        """Send one physical call and read its reply, keeping ``unread`` current.

        ``unread.sent`` turns true once the call's request headers start going out
        (httpcore's ``trace`` extension) and false once its reply is read; whoever reads
        the reply accounts for it. Behind an HTTPS proxy httpcore passes the request's
        extensions, ``trace`` included, to its CONNECT request, so a cancel during the
        CONNECT or the TLS handshake is charged although the provider received nothing:
        this errs toward counting a call that was not billed, never the reverse.
        """
        previous = outgoing.extensions.get("trace")

        async def trace(name: str, info: dict[str, Any]) -> None:
            if name.endswith(".send_request_headers.started"):
                unread.sent = True
            if previous is not None:
                result = previous(name, info)
                if inspect.isawaitable(result):
                    await result

        outgoing.extensions = {**outgoing.extensions, "trace": trace}
        response = await super().send(outgoing, **kwargs)
        await response.aread()
        unread.sent = False
        return response


@dataclass
class _Unread:
    """Whether a call's latest request went out and its reply is not read yet."""

    sent: bool = False
