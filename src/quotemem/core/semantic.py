"""Retained leaf value types: scopes, time, text bounds, vectors and support.

The NL (natural-language) memory model is in ``quotemem.core.entities`` and
``quotemem.core.statement``.
These primitives are the ones it and the copied infrastructure share: scope and
time types, the bounded text and unit types, the embedding vector, the time
expression and anchor of a fact, source spans and support-group validation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    Field,
    model_validator,
)

from quotemem.store.metadata import StrictModel

ScopeKind = Literal["user", "project", "agent", "organization"]
TimeGranularity = Literal["HOUR", "DAY", "MONTH", "YEAR", "unanchored"]
HistoricalTimestamp = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
UtcOffsetMinutes = Annotated[int, Field(ge=-1080, le=1080)]
"""A sender's clock minus UTC, in minutes: 480 eight hours east, -300 five hours west."""
SystemTimestamp = Annotated[int, Field(ge=0, le=253402300799000)]
ShortText = Annotated[str, Field(max_length=1024)]
LongText = Annotated[str, Field(max_length=65535)]
UnitFloat = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
SecurityLevel = Literal["internal", "confidential", "restricted"]
TrustTier = Literal["verified", "reported", "inferred", "untrusted"]
UNTRUSTED: Final = "untrusted"
"""External evidence that must never speak for the user."""
PRODUCT_PIPELINE_V50: Final = "extract-v50-gateway-deepseek-v4-1-flash-260910-medium"
BENCH_PIPELINE_V50: Final = "extract-v50-bench-gateway-deepseek-v4-1-flash-260910-medium"
CURRENT_EXTRACTION_PIPELINES: Final = frozenset({PRODUCT_PIPELINE_V50, BENCH_PIPELINE_V50})
"""The extraction pipelines, product and bench: the only pipeline identities.

Each id is frozen in every stored policy and binding; the model it names is the logical chat
model of the pipelines (``core/model_identity.PIPELINE_CHAT_MODEL``), never the model called."""


def validate_vector(vector: list[float]) -> list[float]:
    """Check the two admitted dimensions without calling an embedding provider."""
    # A finite total proves every element finite, and costs a tenth of scanning
    # them one at a time. Addition can also reach an infinity of its own, so a
    # non-finite total only sends the vector to the elementwise check that tells
    # a value that was never finite from one the summation produced.
    if len(vector) not in {1024, 2048} or (
        not math.isfinite(sum(vector)) and not all(math.isfinite(value) for value in vector)
    ):
        raise ValueError("Embedding must contain 1024 or 2048 finite values")
    return vector


def has_direction(vector: Sequence[float]) -> bool:
    """Whether a vector can be scaled to unit length (``core.vector_score.unit_vector``): every
    value is finite and their squares add up to a finite number above zero."""
    return 0 < sum(value * value for value in vector) < math.inf


EmbeddingVector = Annotated[list[float], AfterValidator(validate_vector)]


class NoTimeExpressionV1(StrictModel):
    """A proposal with no source time expression."""

    kind: Literal["none"]


class SourceTimeExpressionV1(StrictModel):
    """An absolute or relative expression preserved from source text."""

    kind: Literal["absolute", "relative"]
    text: Annotated[str, Field(min_length=1, max_length=1024)]


TimeExpressionV1 = Annotated[
    NoTimeExpressionV1 | SourceTimeExpressionV1, Field(discriminator="kind")
]


class AnchorV1(StrictModel):
    """Describe time anchoring without duplicating the source-span Evidence authority.

    ``utc_offset_minutes`` is the sender's UTC offset an anchored window was read
    in, when the message stated a nonzero one; without it the window was read in
    UTC. A DAY, MONTH or YEAR window stands for the sender's dates in that offset
    (`quotemem.core.time_zone.window_instant`); an HOUR window is an instant.
    ``reference_undated`` marks an expression that points back at a date
    (`quotemem.core.back_reference`) and to which admission could give none: no read
    gives it one.
    """

    kind: Literal["source_observed_at", "absolute_source_text", "unanchored", "not_applicable"]
    source_time: HistoricalTimestamp | None = None
    utc_offset_minutes: UtcOffsetMinutes | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    reference_undated: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def check_source_time(self) -> Self:
        """Keep a timestamp on observed anchors only, an offset on anchored windows only."""
        if (self.kind == "source_observed_at") != (self.source_time is not None):
            raise ValueError("source_time is required only for source_observed_at")
        if self.utc_offset_minutes is not None and (
            self.kind not in {"source_observed_at", "absolute_source_text"}
            or self.utc_offset_minutes == 0
        ):
            raise ValueError("A nonzero utc_offset_minutes belongs to an anchored window")
        if self.reference_undated and self.kind != "unanchored":
            raise ValueError("An anchored window is no undated reference")
        return self


def validate_support_groups(
    groups: list[list[int]], size: int, *, allow_empty: bool = False
) -> None:
    """Validate canonical OR-of-AND groups and full coverage of a local index domain."""
    if size == 0 and allow_empty and groups == []:
        return
    if (
        not groups
        or groups != sorted(groups)
        or len({tuple(group) for group in groups}) != len(groups)
    ):
        raise ValueError("Support groups must be nonempty, sorted, and unique")
    covered: set[int] = set()
    for group in groups:
        if not group or group != sorted(set(group)):
            raise ValueError("Support group positions must be increasing and unique")
        if any(index < 0 or index >= size for index in group):
            raise ValueError("Support group position is outside its local domain")
        covered.update(group)
    if covered != set(range(size)):
        raise ValueError("Every support position must belong to a complete group")
