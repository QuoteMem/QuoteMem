"""Content-free coordinates for an unsettled forget request."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Annotated, Final, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from quotemem.store.metadata import OpaqueIdSpec, StrictModel

Source = Literal["message", "previous"]
_Id = Annotated[str, OpaqueIdSpec("local")]
HIDDEN_TTL_MS: Final = 30 * 60 * 1000
HIDDEN_STATE: Final = "hidden"


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, frozen=True)


class Span(_Frozen):
    """Characters of the message or previous message used by the request parse."""

    source: Source
    start: int
    end: int


class HiddenSpanV2(_Frozen):
    """Half-open UTF-8 offsets in the original message, clipped to one Evidence part."""

    evidence_id: _Id
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(gt=0)]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        """Require a nonempty byte range."""
        if self.byte_end <= self.byte_start:
            raise ValueError("Hidden source range is empty or reversed")
        return self


class CoveredRevisionV2(_Frozen):
    """The revision and memory identities covered at publication."""

    memory_id: _Id
    revision_id: _Id


@dataclass(frozen=True, slots=True)
class HiddenSource:
    """A parsed sentence waiting for the Writer to bind its scope, session and time."""

    spans: tuple[HiddenSpanV2, ...]
    decision_id: str | None


class ForgetRequestHiddenV2(_Frozen):
    """An unsettled request and the revisions it keeps out of recall.

    Session identity is a keyed digest of the received session identifier. The
    source and revision locators do not keep their target rows alive.
    """

    version: Literal[2] = 2
    request_id: _Id
    scope_id: _Id
    session_id: Annotated[str, OpaqueIdSpec("digest")]
    spans: Annotated[list[HiddenSpanV2], Field(min_length=1)]
    covered: list[CoveredRevisionV2]
    decision_id: _Id | None
    state: Literal["hidden", "forgotten", "released"]
    created_ms: Annotated[int, Field(ge=0)]
    expires_ms: Annotated[int, Field(gt=0)]

    @model_validator(mode="after")
    def coordinates(self) -> Self:
        """Require a contiguous message range and one entry per revision."""
        if self.expires_ms != self.created_ms + HIDDEN_TTL_MS:
            raise ValueError("Hidden request lifetime differs from the visibility policy")
        if any(left.byte_end != right.byte_start
               for left, right in pairwise(self.spans)):
            raise ValueError("Hidden source parts do not cover one contiguous source")
        if len({span.evidence_id for span in self.spans}) != len(self.spans):
            raise ValueError("Hidden source repeats an Evidence part")
        if len({ref.revision_id for ref in self.covered}) != len(self.covered):
            raise ValueError("Hidden request repeats a covered revision")
        return self

    @property
    def key(self) -> str:
        """The exact Writer Control namespace and coordinates."""
        return f"forget_hidden:{self.scope_id}:{self.request_id}"

    def active_at(self, now: int) -> bool:
        """Whether the hold still covers its published revisions at the read clock."""
        return self.state == HIDDEN_STATE and now < self.expires_ms
