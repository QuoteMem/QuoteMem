"""Advance a copied job's judge binding without relabeling any of its answers."""

from typing import Any, cast

from pydantic import ValidationError

from quotemem.core.controls import JobValueV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.inference import MAX_JUDGE_CONCURRENCY
from quotemem.core.judge_timeout import JUDGE_FIRST_TIMEOUT_MS
from quotemem.providers.bindings import LEAN_JUDGE_MODEL, memory_judge_binding


def upgrade_judge(value: object, *, source: int, target: int) -> dict[str, Any]:
    """Verify the published job and change only the revision used for new reviews."""
    if not isinstance(value, dict):
        raise QuoteMemError("schema_invalid", "The stored job is not a record")
    raw = cast(dict[str, Any], value)
    try:
        bindings = JobValueV1.model_validate(raw).provider_bindings
    except ValidationError:
        raise QuoteMemError("schema_invalid", "The stored job is malformed") from None
    expected = memory_judge_binding(
        bindings.extract, read_timeout_ms=JUDGE_FIRST_TIMEOUT_MS, concurrency=MAX_JUDGE_CONCURRENCY,
    )
    if bindings.judge.requested_model == LEAN_JUDGE_MODEL:
        expected = expected.model_copy(update={"requested_model": LEAN_JUDGE_MODEL})
    if bindings.judge != expected.model_copy(update={"schema_revision": source}):
        raise QuoteMemError("binding_mismatch", "The stored job has another judge binding")
    providers = raw["provider_bindings"]
    return {**raw, "provider_bindings": {
        **providers, "judge": {**providers["judge"], "schema_revision": target},
    }}
