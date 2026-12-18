"""Private indexes carried inside the sealed value control and rebuild journal."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from quotemem.store.metadata import StrictModel

type Fingerprint = Annotated[str, Field(min_length=32, max_length=32)]


class RoleIndex(StrictModel):
    """One grounded phrase, both wordings, with optional stems for inflections."""

    phrases: dict[str, list[Fingerprint]]
    stems: list[Fingerprint]


class Slot(StrictModel):
    """Exact context around one time or place, in normalized token coordinates."""

    start: int
    end: int
    context: Fingerprint
    script: Fingerprint
    spellings: list[Fingerprint]


class GateRecord(StrictModel):
    """An assertion's parts. Only keyed fingerprints, never source text.

    The containing tombstone supplies the authenticated owner, vector and
    space, original cutoff and scope. The forms control supplies translations.
    """

    key: Annotated[str, Field(min_length=64, max_length=64, repr=False)]
    whole: bool
    bearer: RoleIndex
    relation: RoleIndex
    targets: list[RoleIndex]
    retained: list[RoleIndex]
    slots: list[Slot]
