"""One memory's neighbourhood: ``POST /memory/neighbourhood``, for the console's memory drawer
and its universe.

The answer names, for one listed memory, its subjects and three lists of other memories:

- ``same_message``: the memories whose quotes come from a message the memory itself quotes,
  in the order they first show in the message. They are read from the index the Original text
  view highlights a message's pieces by (``memory_source.SourceReading``): the pieces of each
  rendered message name the listed memories whose readable quotes cover them.
- ``changes``: the links between listed memories the memory list gives it
  (``memory_list.ListedFields``), one entry each, named by the link's kind (``supersedes``,
  ``superseded_by``, ``contradicts``, ``contradicted_by``, ``corrects_history``,
  ``corrected_by``, ``possible_match``).
- ``same_subject``: the other memories anchored to at least one of its subjects, newest change
  first, without those already in ``same_message`` or ``changes``.

Each list holds at most `MAX_NEIGHBOURS`. ``conversation`` is the conversation of the first
message the memory quotes, by its opaque handle (as ``/memory/sessions`` names it) and its
first words as the conversation list previews them (``title``); null when the memory shows no
original text.

The whole answer is read inside the Original text view's pinned read
(``SourceReading.neighbourhood``), from its listing: a memory that is forgotten, being
forgotten (an accepted forget withholds it), withheld or hidden by Search is in no list, and
an id naming one is refused ``memory_not_found``, as is any id of a user the store never saw.
Every statement is its delivery projection's and every text passes the stored-text mask
inside the read, as the conversation pages do.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator

from quotemem.api.memory_list import ListedLinkKind
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import scope_id
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import Status
from quotemem.core.technical_types import ExternalId
from quotemem.store.metadata import StrictModel

MAX_NEIGHBOURS: Final = 12
"""The most memories one list of an answer holds."""
NOT_FOUND: Final = "memory_not_found"
"""The code of an id that names no listed memory of the user."""
USER_NAME: Final = "You"
"""The name the user's own subject is given when no memory names it."""
USER_KIND: Final = "user"
"""The role of the user's own messages and the kind of the user's own subject."""


class MemoryNeighbourhoodRequestV1(StrictModel):
    """``POST /memory/neighbourhood``: one listed memory of the user, by its id."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    memory_id: Annotated[str, Field(min_length=1, max_length=64)]

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("The user id must contain valid Unicode") from None
        return value

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class NeighbourSubjectV1(StrictModel):
    """One subject of the memory: its entity id, its first name and its graph type."""

    model_config = ConfigDict(frozen=True)
    subject_id: str
    name: str
    kind: str


class MessageNeighbourV1(StrictModel):
    """A memory quoting the same message."""

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    status: Status


class SubjectNeighbourV1(StrictModel):
    """A memory sharing a subject: ``subject_ids`` are the subjects it shares."""

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    status: Status
    subject_ids: list[str]


class ChangeNeighbourV1(StrictModel):
    """A memory linked to this one, with the link's kind as the memory list names it."""

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    relation: ListedLinkKind


class NeighbourConversationV1(StrictModel):
    """The conversation of the memory's first quoted message."""

    model_config = ConfigDict(frozen=True)
    handle: str
    title: str


class MemoryNeighbourhoodV1(StrictModel):
    """``POST /memory/neighbourhood`` response (see the module docstring)."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    memory_id: str
    statement: str
    subjects: list[NeighbourSubjectV1]
    same_message: list[MessageNeighbourV1]
    same_subject: list[SubjectNeighbourV1]
    changes: list[ChangeNeighbourV1]
    conversation: NeighbourConversationV1 | None


def parse_neighbourhood_request(body: bytes) -> MemoryNeighbourhoodRequestV1:
    """Parse one ``/memory/neighbourhood`` body; ``invalid_request`` for any body it does not
    accept."""
    try:
        return MemoryNeighbourhoodRequestV1.model_validate_json(body)
    except ValidationError:
        raise QuoteMemError("invalid_request", "Memory neighbourhood request is invalid"
                            ) from None
