"""The structure of one memory version: which statement words name which anchor, ties, values.

``MemoryStructureV1`` is an optional field of a memory version's snapshot. It is written in
the same commit as the version and erased with it: the erased snapshot carries none. It holds
offsets, closed codes and entity ids only, never text, so a forget that withholds bytes leaves
it harmless.

Every offset is relative to the snapshot that carries it:

- a statement span is a half-open character range of ``snapshot.statement``;
- a quote hit is ``[i, start, end]``: half-open original-message UTF-8 byte offsets inside
  ``snapshot.quote_spans[i]``.

``binding`` is the digest of the snapshot fields the offsets and bindings depend on (statement,
quote spans, anchors and naming). A snapshot copied into a later version with another
statement, other quotes or other anchors no longer matches it, and readers then treat the
structure as absent (``structure.read``). That keeps a copied structure harmless without any
check inside the snapshot's own validation.

The tie and value codes are the closed enums the extraction call names them from.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from quotemem.core.identity import ULID, canonical_json
from quotemem.core.statement import MAX_STATEMENT_CHARS, HexDigest
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

TieKind = Literal[
    "friend", "partner", "spouse", "parent", "child", "sibling", "relative", "colleague", "boss",
    "teacher", "doctor", "neighbour", "pet", "other",
]
"""How an anchor is tied to the user, when the sources state it."""
TIE_KINDS: Final[tuple[TieKind, ...]] = get_args(TieKind)

ValueKind = Literal["place", "time", "number", "money", "contact", "id", "other"]
"""What kind of value a statement span states."""
VALUE_KINDS: Final[tuple[ValueKind, ...]] = get_args(ValueKind)

StructureSource = Literal["extraction", "backfill", "admission"]
"""How the structure was located: extraction, one-time backfill or admitted evidence."""

ADMISSION_SOURCE: Final[StructureSource] = "admission"

Agreement = Literal["confirmed", "unconfirmed", "conflict"]
"""How far a mention's binding may be trusted (the forget's contract).

- ``confirmed``: stored signals or admitted evidence prove the binding (`Basis`). Only a
  confirmed binding may be used for a span substitution, a rewording or a direct take.
- ``unconfirmed``: nothing stored disagrees, nothing confirms. It may only nominate its memory
  for the forget's judge; the kernel verifies; nothing is reworded from it.
- ``conflict``: stored data disagrees: the words hold a name the version gives another anchor,
  or equal one of the user's own names while bound to another entity, or are bound to the user
  without being one of the user's names. Kept for measurement; never used.
"""

Basis = Literal["name", "tie", "admitted", "none"]
"""What confirmed a binding at write time.

- ``name``: the words are a stored name (a name row or this version's naming) of exactly one
  entity of the scope, the bound one. Two entities with one name never confirm by name.
- ``tie``: the version states the bound entity's tie to the user and exactly one entity of the
  scope holds that tie.
- ``admitted``: the revision's admitted evidence locates an exact source occurrence for
  this anchor. A statement span requires unique ownership in that revision.
- ``none``: not confirmed. A reader that needs certainty now re-checks the basis against the
  scope as it is (a namesake may have been added since).
"""

StructureEntity = Annotated[
    str, StringConstraints(pattern=r"^(?:user|[0-7][0-9A-HJKMNP-TV-Z]{25})$"),
]
"""An anchor of the version: an entity id or ``user``."""

ADMITTED_BASIS: Final[Basis] = "admitted"
NAMED_BASIS: Final[Basis] = "name"

MAX_STRUCTURE_ITEMS: Final = 32
"""At most this many mentions, ties and values each."""
MAX_ITEM_SPANS: Final = 32
"""At most this many statement spans and quote hits per item."""
MAX_QUOTE_INDEX: Final = 255
MAX_MESSAGE_BYTES: Final = 1_048_576

_Char = Annotated[int, Field(ge=0, le=MAX_STATEMENT_CHARS)]
_Byte = Annotated[int, Field(ge=0, le=MAX_MESSAGE_BYTES)]
_QuoteIndex = Annotated[int, Field(ge=0, le=MAX_QUOTE_INDEX)]

StatementSpan = Annotated[list[_Char], Field(min_length=2, max_length=2)]
"""``[start, end]``: a half-open character range of the statement."""
QuoteHit = Annotated[list[int], Field(min_length=3, max_length=3)]
"""``[quote_index, byte_start, byte_end]``: message bytes inside one of the version's quotes."""


def _check_spans(spans: Sequence[Sequence[int]], hits: Sequence[Sequence[int]]) -> None:
    if not spans and not hits:
        raise ValueError("structure_item_unlocated")
    keys = [tuple(span) for span in spans]
    if keys != sorted(set(keys)):
        raise ValueError("structure_spans_sorted_unique")
    if any(start >= end for start, end in keys):
        raise ValueError("structure_span_empty")


def _check_hits(hits: Sequence[Sequence[int]]) -> None:
    keys = [tuple(hit) for hit in hits]
    if keys != sorted(set(keys)):
        raise ValueError("structure_quote_hits_sorted_unique")
    for index, start, end in keys:
        if not 0 <= index <= MAX_QUOTE_INDEX or not 0 <= start < end <= MAX_MESSAGE_BYTES:
            raise ValueError("structure_quote_hit_range")


class StructureMentionV1(StrictModel):
    """Where the statement (and its quotes) name one anchor.

    Attributes:
        entity_id: The anchor the words denote.
        statement: Its occurrences in the statement, sorted.
        quotes: Its occurrences in the version's quotes, sorted. Statement and quotes hold
            at least one occurrence between them.
        agreement: How far the binding may be trusted (`Agreement`).
        basis: What confirmed it (`Basis`); ``none`` exactly when it is not confirmed.
    """

    model_config = ConfigDict(frozen=True)
    entity_id: Annotated[StructureEntity, OpaqueIdSpec("local")]
    statement: Annotated[list[StatementSpan], Field(max_length=MAX_ITEM_SPANS)]
    quotes: Annotated[list[QuoteHit], Field(max_length=MAX_ITEM_SPANS)]
    agreement: Agreement
    basis: Basis

    @property
    def order_key(self) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
        """Mentions are ordered by entity, then first statement span, then first quote hit."""
        return (self.entity_id, tuple(self.statement[0]) if self.statement else (),
                tuple(self.quotes[0]) if self.quotes else ())

    @model_validator(mode="after")
    def check_mention(self) -> Self:
        """Spans sorted, unique and non-empty; at least one in the statement or a quote; a
        basis exactly for a confirmed binding."""
        _check_spans(self.statement, self.quotes)
        _check_hits(self.quotes)
        if (self.agreement == "confirmed") != (self.basis != "none"):
            raise ValueError("structure_mention_basis")
        return self


class StructureTieV1(StrictModel):
    """One anchor's tie to the user, as the sources state it.

    Attributes:
        entity_id: The tied anchor; never ``user``.
        tie: The closed tie code.
        quotes: The admitted source ranges that prove the tie, in quote order.
    """

    model_config = ConfigDict(frozen=True)
    entity_id: Annotated[ULID, OpaqueIdSpec("local")]
    tie: TieKind
    quotes: Annotated[list[QuoteHit], Field(
        max_length=MAX_ITEM_SPANS, exclude_if=lambda value: not value)] = []

    @model_validator(mode="after")
    def check_quotes(self) -> Self:
        """The tie cites sorted, distinct source ranges."""
        _check_hits(self.quotes)
        return self


class StructureValueV1(StrictModel):
    """One value the statement states.

    Attributes:
        kind: The closed value kind.
        statement: Its occurrences in the statement, sorted.
        quotes: Its occurrences in the version's quotes, sorted. Statement and quotes hold
            at least one occurrence between them.
    """

    model_config = ConfigDict(frozen=True)
    kind: ValueKind
    statement: Annotated[list[StatementSpan], Field(max_length=MAX_ITEM_SPANS)]
    quotes: Annotated[list[QuoteHit], Field(max_length=MAX_ITEM_SPANS)]

    @property
    def order_key(self) -> tuple[tuple[int, ...], tuple[int, ...], str]:
        """Values are ordered by first statement span, then first quote hit, then kind."""
        return (tuple(self.statement[0]) if self.statement else (),
                tuple(self.quotes[0]) if self.quotes else (), self.kind)

    @model_validator(mode="after")
    def check_value(self) -> Self:
        """Spans sorted, unique and non-empty; at least one in the statement or a quote."""
        _check_spans(self.statement, self.quotes)
        _check_hits(self.quotes)
        return self


class MemoryStructureV1(StrictModel):
    """The structure of one memory version (a field of its snapshot).

    Attributes:
        schema_version: Always 1.
        source: How it was located (`StructureSource`).
        binding: `structure_binding` of the snapshot it was located in.
        mentions: Each name or description located for an anchor, by `StructureMentionV1.order_key`.
        ties: The anchors' ties to the user, at most one per entity, by entity id.
        values: The values the fact states, by `StructureValueV1.order_key`.
        dropped: How many named items the validation dropped (0 means complete).
    """

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1]
    source: StructureSource
    binding: HexDigest
    mentions: Annotated[list[StructureMentionV1], Field(max_length=MAX_STRUCTURE_ITEMS)]
    ties: Annotated[list[StructureTieV1], Field(max_length=MAX_STRUCTURE_ITEMS)]
    values: Annotated[list[StructureValueV1], Field(max_length=MAX_STRUCTURE_ITEMS)]
    dropped: Annotated[int, Field(ge=0)]

    @property
    def complete(self) -> bool:
        """Whether every named item passed validation."""
        return self.dropped == 0

    @model_validator(mode="after")
    def check_structure(self) -> Self:
        """One mention and one tie per entity, each list in its canonical order."""
        mentioned = [mention.order_key for mention in self.mentions]
        if mentioned != sorted(set(mentioned)):
            raise ValueError("structure_mentions_ordered")
        tied = [tie.entity_id for tie in self.ties]
        if tied != sorted(set(tied)):
            raise ValueError("structure_ties_by_entity")
        keys = [value.order_key for value in self.values]
        if keys != sorted(set(keys)):
            raise ValueError("structure_values_ordered")
        return self


def structure_binding(
    statement: str,
    quote_spans: Sequence[tuple[str, int, int]],
    anchors: Sequence[str],
    naming: Sequence[tuple[str, str, str]],
) -> str:
    """The digest a structure records of the snapshot it was located in.

    Args:
        statement: The snapshot's statement.
        quote_spans: ``(evidence_id, byte_start, byte_end)`` per quote, in snapshot order.
        anchors: The primary anchor followed by the about anchors.
        naming: ``(entity_id, name, name_kind)`` per naming annotation, in snapshot order.

    Returns:
        str: SHA-256 hex of their canonical JSON.
    """
    payload = canonical_json({
        "anchors": list(anchors), "naming": [list(entry) for entry in naming],
        "quote_spans": [list(span) for span in quote_spans], "statement": statement,
    })
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
