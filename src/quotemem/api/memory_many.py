"""One confirmation for a bounded, ordered selection of current memory revisions."""

from __future__ import annotations

from enum import StrEnum, auto
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, field_validator, model_validator

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetAccountV1
from quotemem.core.forget_outcome import Status
from quotemem.core.identity import ULID, IntegrityDigest
from quotemem.core.technical_types import ExternalId, Timestamp
from quotemem.service.request_key import ForgetRemainV1
from quotemem.store.metadata import StrictModel


class RevisionChanged(QuoteMemError):
    """Only ids the caller submitted can be returned with a conflict."""

    def __init__(self, memory_ids: list[str]) -> None:
        super().__init__("revision_changed", "Prepare the changed selection again")
        self.memory_ids = memory_ids


class ForgetIdentityV1(StrictModel):
    """External operation identity shared by the direct forms."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    client_session_id: Annotated[ExternalId, Field(repr=False)]
    request_id: Annotated[ExternalId, Field(repr=False)]
    reword: Annotated[list[ULID], Field(max_length=100, exclude_if=lambda v: not v)] = []
    """Additional rows to reword in a new preview, never to delete."""

    @field_validator("user_id", "client_session_id", "request_id")
    @classmethod
    def valid_identity(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Operation identity must contain valid Unicode") from None
        return value


class MemoryManyEntryV1(StrictModel):
    """One pinned memory in a selection."""

    model_config = ConfigDict(frozen=True, revalidate_instances="always")
    memory_id: ULID
    expected_revision_id: ULID


class MemoryManyPrepareV1(ForgetIdentityV1):
    """Select only named memories, without interpreting any user text."""

    memory_ids: Annotated[list[MemoryManyEntryV1], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({row.memory_id for row in self.memory_ids}) != len(self.memory_ids):
            raise ValueError("Select each memory once")
        return self


class MemoryManyConfirmV1(MemoryManyPrepareV1):
    """An opaque series reference and the exact selection, with no individual intents."""

    selection: Annotated[ULID, Field(repr=False)]
    spans: list[QuoteSpanV1]


class SelectedMemoryV1(StrictModel):
    """The readable head the person selected."""

    memory_id: ULID
    revision_id: ULID
    statement: Annotated[str, Field(repr=False)]


class OfferedEditV1(SelectedMemoryV1):
    """An optional change to another row. The server supplies both wordings."""

    after: Annotated[str, Field(repr=False)]


class SelectedSpanV1(QuoteSpanV1):
    """A projected range of source text the plan withholds."""

    text: Annotated[str, Field(repr=False)]


class DirectEffect(StrEnum):
    """Effects of a direct forget on other memories."""

    FORGOTTEN = auto()
    UNREADABLE = auto()
    REWORDED = auto()


class ManyAffectedV1(StrictModel):
    """Other memories that go or lose evidence with the selection."""

    memory_id: ULID
    effect: DirectEffect
    statement: Annotated[str | None, Field(repr=False, exclude_if=lambda v: v is None)] = None


class MemoryManyPreparedV1(StrictModel):
    """One preview, in input order, with the union of the effects."""

    schema_version: Literal[1] = 1
    status: Literal["confirmation_required"] = "confirmation_required"
    confirmation: MemoryManyConfirmV1
    expires_at: Timestamp
    retention_notice: Literal["forget_keeps_unreadable_tombstone_v1"] = (
        "forget_keeps_unreadable_tombstone_v1")
    selected: list[SelectedMemoryV1]
    spans: list[SelectedSpanV1]
    affected: list[ManyAffectedV1]
    edits: Annotated[list[OfferedEditV1], Field(exclude_if=lambda v: not v)] = []
    still_mentions: Annotated[list[SelectedMemoryV1], Field(exclude_if=lambda v: not v)] = []


class ManyOutcomeV1(StrictModel):
    """The outcome judge's verdict for one selection."""

    memory_id: ULID
    status: Status
    remains: list[ForgetRemainV1]


class MemoryManyResponseV1(StrictModel):
    """One overall verdict and each member's verdict, in input order."""

    schema_version: Literal[1] = 1
    request_digest: IntegrityDigest
    status: Status
    outcomes: list[ManyOutcomeV1]
    account: Annotated[ForgetAccountV1 | None, Field(exclude_if=lambda value: value is None)] = None


@runtime_checkable
class MemoryManyOperations(Protocol):
    """Direct grouped forget on the single Writer."""

    def prepare_many(self, request: MemoryManyPrepareV1) -> MemoryManyPreparedV1: ...

    def forget_many(self, request: MemoryManyConfirmV1) -> MemoryManyResponseV1: ...
