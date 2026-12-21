"""One bounded dictionary request in a forget's value prefill, before it answers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Literal, cast

from quotemem.core import forget_thinking
from quotemem.core.early_check import letter_scripts
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_forms import (
    FORMS_PROMPT,
    FORMS_SCHEMA,
    ForgetFormsV1,
    FormIndexV1,
    indexed_forms,
)
from quotemem.core.identity import ContentBindingDigest, canonical_json
from quotemem.core.inference import InferenceBindingV1
from quotemem.core.judge_structure import distinctive_words
from quotemem.core.written_names import name_words
from quotemem.providers.contracts import InferenceRequest, Message, StructuredInferenceProvider


def _lookup(statement: str) -> tuple[str, str] | None:
    """A named value, or the terminal object of a fact about a named person.

    Leave out identifiers, complex statements and the person's name. The provider
    needs the relation to disambiguate the word and supply words for the local check.
    """
    words = statement.rstrip(".!?").split()
    if not 3 <= len(words) <= 12 or len(statement) > 160:
        return None
    letters = "".join(words).replace("'", "").replace("’", "")
    if letter_scripts(letters)["LATIN"] != len(letters):
        return None
    names = name_words(statement)
    value = words[-1]
    if not names or not 4 <= len(value) <= 48 or not distinctive_words(value):
        return None
    start = 2 if len(names) >= 2 and tuple(words[:2]) == names[:2] else 0
    if (not start and value not in names) or len(words) <= start + 1:
        return None
    if words[-2] in names or name_words(" ".join(words[start:-1])):
        return None
    return value, " ".join(words[start:-1])


def translated_forms(
    statements: Mapping[str, str], provider: StructuredInferenceProvider,
    judge: Callable[[], InferenceBindingV1], bind: Callable[[str, object], ContentBindingDigest],
) -> dict[str, FormIndexV1]:
    """Batch eligible statements by digest. An absent or malformed reply adds no matches."""
    lookups = {digest: entry for digest, statement in statements.items()
               if (entry := _lookup(statement)) is not None}
    if not lookups or len(lookups) > 8:
        return {}
    message = canonical_json([{"id": index, "value": value, "relation": relation}
                              for index, (value, relation) in enumerate(lookups.values())])
    binding = judge()
    request = InferenceRequest(
        purpose="judge", provider=cast(Literal["openai"], binding.provider),
        requested_model=binding.requested_model, schema_id=FORMS_SCHEMA,
        prompt_version=FORMS_SCHEMA, input_digest=bind("forget-forms-input", message),
        context_digest=bind("forget-forms-context", FORMS_PROMPT),
        messages=[Message(role="system", content=FORMS_PROMPT),
                  Message(role="user", content=message)],
        timeout_ms=8_000, max_output_tokens=min(4096, len(lookups) * 1024),
        retry_policy=binding.retry_policy.model_copy(update={
            "max_attempts": 1, "max_read_timeouts": None}),
        reasoning_effort=binding.reasoning_effort, thinking="disabled",
    )
    try:
        output = provider.infer(forget_thinking.apply(request)).output
    except QuoteMemError as error:
        if error.code not in {"provider_unavailable", "schema_invalid"}:
            raise
        return {}
    if not isinstance(output, ForgetFormsV1) or [item.id for item in output.items] != list(
            range(len(lookups))):
        return {}
    return {digest: index for (digest, (value, _)), item in zip(
        lookups.items(), output.items, strict=True)
            if (index := indexed_forms(value, item)) is not None}
