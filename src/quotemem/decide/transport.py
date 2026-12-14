"""The provider transport of the typed-call envelope: one call of one vote."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, cast

from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.inference import InferenceBindingV1
from quotemem.decide.typed_call import Send, SendReply, SendRequest, prompt_digest
from quotemem.providers.contracts import (
    InferenceRequest,
    Message,
    ProviderName,
    StructuredInferenceProvider,
)

_UNANSWERED: Final = frozenset({"provider_unavailable", "schema_invalid", "budget_exceeded",
                                "deadline_exceeded"})
"""Provider errors that leave one call without a reply; any other error propagates."""


_DISABLED: Final = "disabled"
"""The thinking setting that turns thinking off."""
_OPENAI: Final = "openai"
"""The provider kind whose requests can turn thinking off."""


def provider_sender(provider: StructuredInferenceProvider, binding: InferenceBindingV1,
                    bind: Callable[[str, object], ContentBindingDigest], *,
                    thinking: bool = True) -> Send:
    """The transport of one call through the memory judge's provider under its binding
    (provider, model, effort and retries), with each decision's own prompt, schema, token cap
    and timeout. ``thinking``: sent with model reasoning disabled where the provider takes
    it. A call that ends unavailable, refused, over budget or past its deadline answers
    None."""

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
            timeout_ms=request.timeout_ms, max_output_tokens=request.max_tokens,
            retry_policy=binding.retry_policy.model_copy(update={"max_read_timeouts": 1}),
            reasoning_effort=binding.reasoning_effort,
            thinking=_DISABLED if thinking and binding.provider == _OPENAI else None)
        try:
            result = provider.infer(inference)
        except QuoteMemError as error:
            if error.code not in _UNANSWERED:
                raise
            return None
        return SendReply(result.output, str(result.resolved_model))

    return send
