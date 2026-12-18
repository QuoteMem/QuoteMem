"""Source coordinates for the request parser."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict

from quotemem.store.metadata import StrictModel


class Span(StrictModel):
    """Characters of the message or previous message used by the request parse."""

    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, frozen=True)

    source: Literal["message", "previous"]
    start: int
    end: int
