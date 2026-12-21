"""The provider transport of the typed-call envelope: one call of one vote."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, cast

from quotemem.core import forget_thinking
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.inference import InferenceBindingV1
from quotemem.core.provider_diagnostics import ProviderFailureDetailV1, access_refused
from quotemem.decide.typed_call import (
    RefusedReply,
    Send,
    SendReply,
    SendRequest,
    prompt_digest,
)
from quotemem.providers.contracts import (
    InferenceRequest,
    Message,
    ProviderName,
    StructuredInferenceProvider,
)

_UNANSWERED: Final = frozenset({"provider_unavailable", "schema_invalid", "budget_exceeded",
                                "deadline_exceeded"})
"""Provider errors that leave one call without a reply; any other error propagates."""


def _refused(error: QuoteMemError) -> bool:
    """Whether the provider refused this very call for good: its content, or a reply no retry
    made valid. Its key's access or quota, a timeout and a fault of its own all pass."""
    if error.code == "schema_invalid":
        return True
    detail = getattr(error, "diagnostics", None)
    return (isinstance(detail, ProviderFailureDetailV1) and detail.error_class == "client_error"
            and not access_refused(detail))


_DISABLED: Final = "disabled"
"""The thinking setting that turns thinking off."""
_OPENAI: Final = "openai"
"""The provider kind whose requests can turn thinking off."""


def provider_sender(provider: StructuredInferenceProvider, binding: InferenceBindingV1,
                    bind: Callable[[str, object], ContentBindingDigest], *,
                    thinking: bool = True, once: bool = False, refusals: bool = False) -> Send:
    """The transport of one call through the memory judge's provider under its binding
    (provider, model, effort and retries), with each decision's own prompt, schema, token cap
    and timeout. ``thinking``: sent with model reasoning disabled where the provider takes
    it unless the paper forget policy selects reasoning. A call that ends unavailable, refused,
    over budget or past its deadline answers None. Set once to prohibit every provider retry.
    With ``refusals`` a call refused for good answers a `RefusedReply`, so that its caller can
    tell it from an outage."""

    def send(request: SendRequest) -> SendReply | None:
        if prompt_digest(request.system) != request.prompt_digest:
            raise ValueError("A decision's prompt differs from its pinned digest")
        inference = InferenceRequest(
            purpose="judge", provider=cast(ProviderName, binding.provider),
            requested_model=binding.requested_model, schema_id=request.schema_id,
            prompt_version=request.prompt_version,
            input_digest=bind("decide-call-input", {"user": request.user}),
            context_digest=bind("decide-call-context", {
                "schema": request.schema_id, "prompt": request.prompt_digest}),
            messages=[Message(role="system", content=request.system),
                      Message(role="user", content=request.user)],
            timeout_ms=forget_thinking.call_ms(request.schema_id, request.timeout_ms),
            max_output_tokens=request.max_tokens,
            retry_policy=binding.retry_policy.model_copy(update={
                "max_attempts": 1, "max_read_timeouts": None,
            } if once else {"max_read_timeouts": 1}),
            reasoning_effort=binding.reasoning_effort,
            thinking=_DISABLED if thinking and binding.provider == _OPENAI else None)
        try:
            result = provider.infer(forget_thinking.apply(inference))
        except QuoteMemError as error:
            if error.code not in _UNANSWERED:
                raise
            return SendReply(RefusedReply(), binding.requested_model) if (
                refusals and _refused(error)) else None
        return SendReply(result.output, str(result.resolved_model))

    return send
