"""What a forget may change: the closed list its request's record consented to.

A forget reaches storage only through ``ForgetOwner.prepare``, ``prepare_spans`` and
``prepare_seed``. Each takes a `ConsentV1`; none has a default. The admission refuses a plan
that takes, rewords or withholds anything the list does not name, and the Writer's guard
compares what a person can read before and after every forget commit against the same list.

A list is made in one place, from the stored record of the request
(``store.forget_request.consent``) or, for an administrator's deletion or a replay, from row
facts the store proves itself (``store.forget_request.admin_consent``). A route cannot write
one of its own: the admission reads the record the list names and recomputes ``digest``.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self, cast

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.identity import ULID
from quotemem.core.statement import HexDigest
from quotemem.core.technical_types import ContentDigest
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

MAX_CONSENT_ITEMS = 512
"""The most items one list names; a larger selection is paged, each page with its own list."""
MAX_CONSENT_SOURCES = 4096
"""The most byte ranges one list lets a forget withhold."""

type ItemPart = Literal["whole", "reword", "versions"]
"""What of a memory an item covers: the memory with every version, its head's wording
(replaced by exactly one consented wording), or its earlier versions with the head untouched."""
type ConsentOrigin = Literal["votes", "answer", "admin"]
"""Why the list holds: every vote called each item asked, the person picked it from a
question they were shown, or the store computed it from rows for an administrator's act."""
type AdminKind = Literal["user", "conversation", "replay", "enforce", "value"]
"""The administrator's acts: a user's deletion, a conversation's deletion, a rebuild's replay
of an earlier forget, a forgotten fact a later Add restated, a kept value's sweep."""

PART_WHOLE: Final[ItemPart] = "whole"
PART_REWORD: Final[ItemPart] = "reword"
PART_VERSIONS: Final[ItemPart] = "versions"
VOTE_ASKED: Final = "asked"
VOTE_NOT_ASKED: Final = "not_asked"
VOTE_UNSURE: Final = "unsure"
VOTE_PART: Final = "part"
"""The closed answers of an effect vote the decision table reads (``forget.effect``)."""
type EffectAnswer = Literal["asked", "part", "not_asked", "unsure"]
"""What one vote says of one row a forget would take or change."""

_Local = Annotated[ULID, OpaqueIdSpec("local")]


def _array(value: object) -> object:
    """Accept JSON arrays without relaxing strict element validation."""
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


class ItemRef(StrictModel):
    """One memory a forget may change, at the head revision that was read and judged."""

    model_config = ConfigDict(frozen=True)
    memory_id: _Local
    revision_id: _Local
    part: ItemPart
    after_digest: Annotated[
        HexDigest | None, OpaqueIdSpec("digest"), Field(exclude_if=lambda value: value is None),
    ] = None
    """The statement digest of the one wording a ``reword`` item may become."""

    @model_validator(mode="after")
    def wording_bound(self) -> Self:
        if (self.after_digest is not None) != (self.part == PART_REWORD):
            raise ValueError("Exactly a reworded item names the wording it becomes")
        return self


class ConsentV1(StrictModel):
    """The closed list of one forget: the items it may change and the bytes it may withhold.

    An empty ``items`` is lawful: such a forget withholds ``sources`` and writes tombstones,
    and changes no memory.
    """

    model_config = ConfigDict(frozen=True)
    request: Annotated[str, Field(min_length=1, max_length=512), OpaqueIdSpec("local")]
    """The key of the request record (``forget_request:{scope}:{id}``) the list was made
    from; for an administrator's act, the key the store recorded the act under."""
    origin: ConsentOrigin
    admin_kind: Annotated[AdminKind | None, Field(exclude_if=lambda value: value is None)] = None
    items: Annotated[tuple[ItemRef, ...], Field(max_length=MAX_CONSENT_ITEMS),
                     BeforeValidator(_array)]
    sources: Annotated[tuple[QuoteSpanV1, ...], Field(max_length=MAX_CONSENT_SOURCES),
                       BeforeValidator(_array)] = ()
    """The only bytes the forget may withhold beyond what its whole items' versions cite: the
    request's own asked ranges, what a rewording drops, sentences judged with the list."""
    digest: ContentDigest
    """The keyed digest of ``(request, origin, admin_kind, items, sources)``."""

    @model_validator(mode="after")
    def admin_named(self) -> Self:
        if (self.admin_kind is not None) != (self.origin == "admin"):
            raise ValueError("Exactly an administrator's list names its kind")
        keys = [(item.memory_id, item.part) for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("A list names each part of a memory once")
        return self

    def whole(self) -> frozenset[str]:
        """The memories the forget may take with every version."""
        return frozenset(item.memory_id for item in self.items if item.part == PART_WHOLE)

    def reworded(self) -> dict[str, str]:
        """Each memory the forget may reword, with the digest of the wording it becomes."""
        return {item.memory_id: cast(str, item.after_digest)
                for item in self.items if item.part == PART_REWORD}

    def versions(self) -> frozenset[str]:
        """The memories whose earlier versions the forget may take, their head untouched."""
        return frozenset(item.memory_id for item in self.items if item.part == PART_VERSIONS)

    def item(self, memory_id: str) -> tuple[ItemRef, ...]:
        """The items naming one memory."""
        return tuple(item for item in self.items if item.memory_id == memory_id)


def consent_parts(consent: ConsentV1) -> list[object]:
    """The canonical parts ``digest`` binds, for the Writer's ``bind_content``."""
    return [
        consent.request, consent.origin, consent.admin_kind or "",
        sorted([item.memory_id, item.revision_id, item.part, item.after_digest or ""]
               for item in consent.items),
        sorted([span.evidence_id, span.byte_start, span.byte_end] for span in consent.sources),
    ]


CONSENT_PURPOSE = "forget-consent"
"""The ``bind_content`` purpose of a list's digest."""
