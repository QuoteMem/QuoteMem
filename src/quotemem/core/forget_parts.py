"""One grounded reading of a forget candidate and the parts requested by a user."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Annotated, Final, Literal, Self, cast, get_args

from pydantic import (
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.privacy import clause_words
from quotemem.core.statement import token_spans
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

type PartKind = Literal[
    "bearer", "relation", "value", "place", "time", "companion", "number", "name", "whole"
]

BEARER: Final[PartKind] = "bearer"
RELATION: Final[PartKind] = "relation"
VALUE: Final[PartKind] = "value"
PLACE: Final[PartKind] = "place"
TIME: Final[PartKind] = "time"
COMPANION: Final[PartKind] = "companion"
NUMBER: Final[PartKind] = "number"
NAME: Final[PartKind] = "name"
WHOLE: Final[PartKind] = "whole"


@dataclass(frozen=True, slots=True)
class Part:
    """One exact phrase and its value on each side of the evidence binding."""

    id: str
    kind: PartKind
    text: str = field(repr=False)
    start: int
    end: int
    quote: QuoteSpanV1 | None
    quoted: str = field(repr=False)
    value: str = field(repr=False)
    quoted_value: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Parts:
    """The ordered parts of a single revision in the prepare snapshot."""

    memory_id: str
    revision_id: str
    bearer: str
    statement: str = field(repr=False)
    parts: tuple[Part, ...]
    required: tuple[str, ...] = ()
    sources: tuple[tuple[QuoteSpanV1, str], ...] = field(default=(), repr=False)
    # The gate can check an aligned qualifier without licensing a partial cut.
    gate_parts: tuple[Part, ...] = field(default=(), repr=False)
    # Phrases bound one by one: they may overlap or leave words between them.
    gate_loose: bool = False


@dataclass(frozen=True, slots=True)
class Target:
    """One requested fact, including named values without a matching part."""

    bearer: str
    part_ids: tuple[str, ...]
    values: tuple[str, ...] = field(default=(), repr=False)
    whole: bool = False


@dataclass(frozen=True, slots=True)
class KeepObligation:
    """A protected occurrence on the exact head that supplied it."""

    memory_id: str
    revision_id: str
    bearer: str
    part: Part = field(repr=False)

    @property
    def quoted_bytes(self) -> bytes:
        """Use the original UTF-8 spelling, including punctuation and whitespace."""
        return self.part.quoted.encode()


@dataclass(frozen=True, slots=True)
class Wish:
    """One request and the parts it protects, before any cut is planned."""

    targets: tuple[Target, ...]
    keep: tuple[str, ...]
    unclear: str | None = field(default=None, repr=False)
    obligations: tuple[KeepObligation, ...] = field(default=(), repr=False)

    # A partial match can outlive a failed split. Bind the revision independently
    # of the optional proof of which individual words must survive.
    retained: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    # A single complete list may span several heads. Keep the proof on
    # the exact group, never attribute individual translations to a row.
    assignments: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    def protecting(self, rows: tuple[Parts, ...], ids: set[str]) -> Wish:
        """Resolve protected handles once, before sealing the plan."""
        protected = tuple(KeepObligation(row.memory_id, row.revision_id, row.bearer, part)
                          for row in rows for part in row.parts if part.id in ids)
        if len(protected) != len(ids) or not ids.issubset(self.keep):
            raise ValueError("A keep must identify a distinct retained part")
        return replace(self, obligations=protected)


SCHEMA_ID: Final = "forget-parts-v1"
MAX_ROWS: Final = 6
MAX_PARTS: Final = 16
MAX_QUOTES: Final = 8
MAX_PHRASE: Final = 1024


@dataclass(frozen=True, slots=True)
class Source:
    """One readable revision with projections from the same authorized snapshot."""

    memory_id: str
    revision_id: str
    bearer: str
    statement: str = field(repr=False)
    quotes: tuple[tuple[QuoteSpanV1, str], ...] = field(repr=False)
    time_text: str | None = field(default=None, repr=False)


_Text = Annotated[str, Field(min_length=1, max_length=MAX_PHRASE, repr=False)]


_Inner = Annotated[str, Field(max_length=MAX_PHRASE, repr=False)]


class PhraseV1(StrictModel):
    """A proposed phrase. Only code can decide its source offsets."""

    kind: Literal["bearer", "relation", "value", "place", "time", "companion", "number", "name"]
    text: _Text
    q: Annotated[int, Field(ge=0, lt=MAX_QUOTES)]
    quoted: _Text
    value: _Inner
    quoted_value: _Inner
    required: bool


_KINDS: Final = frozenset(get_args(PhraseV1.model_fields["kind"].annotation))


class ReadingV1(StrictModel):
    """One candidate's ordered split or an explicit abstention."""

    id: Annotated[str, Field(min_length=1, max_length=12), OpaqueIdSpec("local")]
    parts: Annotated[list[PhraseV1], Field(max_length=MAX_PARTS)]

    @field_validator("parts", mode="wrap")
    @classmethod
    def reject_bad_split(
        cls, value: object, validate: ValidatorFunctionWrapHandler
    ) -> list[PhraseV1]:
        """A bad phrase rejects the entire split for this ID, including its valid prefix."""
        try:
            return cast(list[PhraseV1], validate(value))
        except ValidationError:
            return []

    # A cut needs every phrase to be valid. Recognizing the same assertion in a
    # later message needs only phrases that are found exactly in the statement
    # and its quote, whatever the reply called them.
    _located: tuple[PhraseV1, ...] = PrivateAttr(default=())

    @model_validator(mode="wrap")
    @classmethod
    def keep_located_phrases(cls, data: object, validate: ModelWrapValidatorHandler[Self]) -> Self:
        """Keep a rejected split's phrases when only a kind was outside the list.

        They license no cut. `ground` binds them like any other phrase and offers
        them to the gate alone, each as a plain detail.
        """
        reading = validate(data)
        raw = cast(dict[str, object], data).get("parts") if isinstance(data, dict) else None
        if reading.parts or not isinstance(raw, list):
            return reading
        located: list[PhraseV1] = []
        try:
            for item in cast(list[object], raw)[:MAX_PARTS]:
                phrase = dict(cast(dict[str, object], item)) if isinstance(item, dict) else {}
                if isinstance(phrase.get("kind"), str) and phrase["kind"] not in _KINDS:
                    phrase["kind"] = VALUE
                located.append(PhraseV1.model_validate(phrase))
        except ValidationError:
            return reading
        if len(located) == len(cast(list[object], raw)):
            reading._located = tuple(located)
        return reading

    @property
    def located(self) -> ReadingV1 | None:
        """The same reading with its located phrases, for the gate alone."""
        if not self._located:
            return None
        return self.model_copy(update={"parts": list(self._located)})


class ForgetPartsReplyV1(StrictModel):
    """The complete judge envelope, before grounding against the offered sources."""

    rows: Annotated[list[ReadingV1], Field(min_length=1, max_length=MAX_ROWS)]


def whole(source: Source, handle: str) -> Parts:
    """Retain the exact row with no permission to cut a detail."""
    text = source.statement
    part = Part(handle + "p0", WHOLE, text, 0, len(text.encode()), None, "", text, "")
    return Parts(source.memory_id, source.revision_id, source.bearer, text, (part,), (part.id,))


def has_content(text: str) -> bool:
    """Whether a source fragment contains more than punctuation and spacing."""
    return any(not c.isspace() and not unicodedata.category(c).startswith("P") for c in text)


def unique_at(text: str, phrase: str) -> int | None:
    """Where a phrase stands, if it stands there once. The same letters inside a longer word
    are no second place: "I" of "I speak Italian"."""
    if not has_content(phrase):
        return None
    found = [match.start() for match in re.finditer(rf"(?={re.escape(phrase)})", text)]
    if len(found) > 1:
        words = [(start, end) for _, start, end in token_spans(text, original=True)]
        found = [at for at in found if not any(
            start < edge < end for start, end in words for edge in (at, at + len(phrase)))]
    return found[0] if len(found) == 1 else None


def _anchor(source: Source, piece: PhraseV1) -> QuoteSpanV1 | None:
    if piece.q >= len(source.quotes):
        return None
    span, text = source.quotes[piece.q]
    start = unique_at(text, piece.quoted)
    if start is None or len(text.encode()) != span.byte_end - span.byte_start:
        return None
    if unique_at(piece.quoted, piece.quoted_value) is None:
        return None
    offset = span.byte_start + len(text[:start].encode())
    return QuoteSpanV1(
        evidence_id=span.evidence_id,
        byte_start=offset,
        byte_end=offset + len(piece.quoted.encode()),
    )


def _overlaps(left: QuoteSpanV1, right: QuoteSpanV1) -> bool:
    return (
        left.evidence_id == right.evidence_id
        and left.byte_start < right.byte_end
        and right.byte_start < left.byte_end
    )


def _structural(piece: PhraseV1) -> bool:
    return piece.kind in (BEARER, RELATION)


def stated(source: Source, reading: ReadingV1) -> Parts | None:
    """The split of the statement alone, whatever words the quote uses for a phrase.

    A quote in another language, or one that tells a phrase with a pronoun, does not show
    the phrase, so the row has no grounded split. Every phrase still stands once and in
    order in the statement and together they cover it. These parts carry no quote: they
    tell what a phrase is to the statement and which statement stays without it, and can
    never name a byte of a source to withhold. A reading in the order of the quote is put in
    the order of the statement.
    """
    ordered = sorted(reading.parts, key=lambda piece: source.statement.find(piece.text))
    return _ground(source, reading.model_copy(update={"parts": ordered}), quoted=False)


def _ground(source: Source, reading: ReadingV1, *, quoted: bool = True) -> Parts | None:
    kinds: list[PartKind] = [piece.kind for piece in reading.parts]
    if kinds.count(BEARER) != 1 or kinds.count(RELATION) != 1:
        return None
    statement = source.statement
    # The statement orders the phrases, whatever order the reader named them in.
    places = [unique_at(statement, piece.text) for piece in reading.parts]
    if None not in places:
        reading = reading.model_copy(update={"parts": [
            piece for _, _, piece in sorted(zip(
                places, range(len(places)), reading.parts, strict=True))]})
    cursor = 0
    parts: list[Part] = []
    required: list[str] = []
    spans: list[QuoteSpanV1] = []
    for i, piece in enumerate(reading.parts):
        if (
            i == len(reading.parts) - 1
            and not piece.required
            and not _structural(piece)
            and not has_content(piece.text)
            and piece.text == piece.quoted
            and piece.text == statement[cursor:]
            and piece.q < len(source.quotes)
            and source.quotes[piece.q][1].endswith(piece.quoted)
            and (piece.value, piece.quoted_value) in (("", ""), (piece.text, piece.quoted))
        ):
            # The prompt allows a punctuation gap. Leave it outside selectable text.
            break
        if not piece.value and not piece.quoted_value:
            piece = piece.model_copy(update={"value": piece.text, "quoted_value": piece.quoted})
        if _structural(piece) and (
            not piece.required or piece.text != piece.value
            or quoted and piece.quoted != piece.quoted_value
        ):
            return None
        start = unique_at(statement, piece.text)
        if start is None or start < cursor or has_content(statement[cursor:start]):
            return None
        if unique_at(piece.text, piece.value) is None:
            return None
        span = _anchor(source, piece) if quoted else None
        if quoted and (span is None or any(_overlaps(old, span) for old in spans)):
            return None
        if span is not None:
            spans.append(span)
        offset = len(statement[:start].encode())
        cursor = start + len(piece.text)
        part_id = f"{reading.id}p{i}"
        parts.append(
            Part(
                part_id,
                piece.kind,
                piece.text,
                offset,
                offset + len(piece.text.encode()),
                span,
                piece.quoted,
                piece.value,
                piece.quoted_value,
            )
        )
        if piece.required:
            required.append(part_id)
    if has_content(statement[cursor:]):
        return None
    return Parts(
        source.memory_id,
        source.revision_id,
        source.bearer,
        statement,
        tuple(parts),
        tuple(required),
        source.quotes if quoted else (),
    )


def _aligned_purchase(source: Source, row: ReadingV1) -> tuple[Part, ...]:
    """Preserve the complete payment and action between a time and a priced item."""
    parts = row.parts
    if len(parts) not in (5, 6):
        return ()
    actor = parts[0]
    if (actor.kind != BEARER or actor.q >= len(source.quotes)
            or source.quotes[actor.q][1] != source.statement
            or any(p.q != actor.q or p.quoted != p.text or p.value not in ("", p.text)
                   or p.quoted_value != p.value or unique_at(source.statement, p.text) is None
                   for p in parts)):
        return ()
    if len(parts) == 5 and parts[1].kind == RELATION and parts[-1].kind == TIME:
        # A reading may leave the connector before the amount or date
        # outside both phrases. Keep it fixed in the surrounding context.
        _, verb, item, cost, day = parts
        if (item.kind not in (NAME, VALUE) or cost.kind not in (NUMBER, VALUE)
                or not any(c.isdecimal() for c in cost.text)):
            return ()
        fixed = [actor, verb, item]
        for part in (cost, day):
            start = source.statement.index(fixed[-1].text) + len(fixed[-1].text)
            end = source.statement.index(part.text)
            gap = source.statement[start:end]
            if end < start or clause_words(gap) or len(gap.split()) > 1:
                return ()
            phrase = gap.lstrip() + part.text
            fixed.append(part.model_copy(update=dict(text=phrase, quoted=phrase,
                                                     value=part.text, quoted_value=part.text)))
        result = _ground(source, row.model_copy(update={"parts": fixed}))
        return () if result is None else result.parts
    _, day, verb, cost, *tail = parts
    item = tail[-1]
    if (day.kind != TIME or verb.kind != RELATION or not verb.required
            or cost.kind not in (NUMBER, VALUE) or item.kind not in (NAME, VALUE)
            or not any(c.isdecimal() for c in cost.text)):
        return ()
    if len(tail) == 2:
        if tail[0].kind != RELATION or not tail[0].required:
            return ()
        action = verb.text + cost.text + tail[0].text
    else:
        action = verb.text.removesuffix(item.text)
        left, _, right = action.partition(cost.text)
        if not has_content(left) or not has_content(right):
            return ()
    if not source.statement.startswith(actor.text + day.text + action + item.text):
        return ()
    joined = verb.model_copy(update=dict(text=action, quoted=action, value=action,
                                         quoted_value=action))
    result = _ground(source, row.model_copy(update={"parts": [actor, day, joined, item]}))
    return () if result is None else result.parts


def _aligned_place(source: Source, row: ReadingV1) -> tuple[Part, ...]:
    """Resolve a place embedded in a predicate solely for whole-fact replay.

    Require the same unique, contiguous wording in the statement and quote.
    Retain the particle before the place and all the following action words.
    """
    kinds = [p.kind for p in row.parts]
    if kinds not in ([BEARER, RELATION, PLACE], [BEARER, RELATION, PLACE, VALUE],
                     [BEARER, RELATION, PLACE, RELATION]):
        return ()
    actor, left, city, *tail = row.parts
    if (any(p.q != actor.q or p.quoted != p.text or p.value not in ("", p.text)
            or p.quoted_value != p.value for p in row.parts)
            or actor.q >= len(source.quotes) or source.quotes[actor.q][1] != source.statement
            or city.required or unique_at(source.statement, city.text) is None):
        return ()
    if tail and tail[0].kind == RELATION:
        if len(left.text) != 1 or tail[0].required == left.required:
            return ()
        action = tail.pop().text
    else:
        if not left.required or unique_at(left.text, city.text) != 1:
            return ()
        action = left.text[1 + len(city.text):]
    prefix = left.text[0] + city.text
    if (not has_content(action) or not source.statement.startswith(actor.text + prefix + action)
            or not left.text[0].isalpha() or left.text[0].isascii()):
        return ()
    location = city.model_copy(update=dict(text=prefix, quoted=prefix, value=city.text,
                                          quoted_value=city.text))
    verb = left.model_copy(update=dict(text=action, quoted=action, required=True,
                                      value=action, quoted_value=action))
    aligned = row.model_copy(update={"parts": [actor, location, verb, *tail]})
    result = _ground(source, aligned)
    return () if result is None else result.parts


def ground(
    offered: tuple[tuple[str, Source], ...],
    reply: ForgetPartsReplyV1 | None,
) -> tuple[Parts, ...]:
    """Use exact text from both surfaces or retain the complete row.

    Membership and order bind the batch. A semantically invalid row forfeits its
    entire split, including valid-looking prefixes. Never reuse an offset supplied
    by the model or infer a span from translated or normalized text.
    """
    if reply is None or [r.id for r in reply.rows] != [handle for handle, _ in offered]:
        return tuple(whole(source, handle) for handle, source in offered)
    return tuple(
        _ground(source, row) or _gated(whole(source, handle), source, row)
        for (handle, source), row in zip(offered, reply.rows, strict=True)
    )


def unplaced(source: Source, handle: str, reading: ReadingV1) -> Parts | None:
    """Offer a split that does not tile its statement, for the scope question alone.

    Whether a request asks for all of a memory does not depend on where its
    phrases start. These parts carry no offset and no quote, so no cut, span or
    deletion can be built from them, and nothing here is checked against the
    source. The reading must leave a detail to choose.
    """
    kinds = [piece.kind for piece in reading.parts]
    if kinds.count(BEARER) != 1 or RELATION not in kinds:
        return None
    parts: list[Part] = []
    required: list[str] = []
    for i, piece in enumerate(reading.parts):
        if not has_content(piece.text) or not has_content(piece.quoted):
            return None
        value = piece.value or piece.text
        quoted_value = piece.quoted_value or piece.quoted
        if value not in piece.text or quoted_value not in piece.quoted:
            return None
        part_id = f"{handle}p{i}"
        parts.append(Part(part_id, piece.kind, piece.text, 0, 0, None, piece.quoted, value,
                          quoted_value))
        if piece.required or _structural(piece):
            required.append(part_id)
    if len(required) == len(parts):
        return None
    return Parts(source.memory_id, source.revision_id, source.bearer, source.statement,
                 tuple(parts), tuple(required))


def _gated(row: Parts, source: Source, proposal: ReadingV1) -> Parts:
    """Phrases the gate may compare when the row itself stays whole."""
    reading = proposal.located or proposal
    if reading is not proposal:
        exact = _ground(source, reading)
        if exact is not None:
            return replace(row, gate_parts=exact.parts)
    aligned = _aligned_place(source, reading) or _aligned_purchase(source, reading)
    if aligned:
        return replace(row, gate_parts=aligned)
    return replace(row, gate_parts=_phrases(source, reading), gate_loose=True)


def _phrases(source: Source, reading: ReadingV1) -> tuple[Part, ...]:
    """Bind each phrase on its own when the split does not tile the statement.

    A reading can put a detail inside its relation, name it again afterwards
    or leave a connecting word between two phrases. None of that licenses a
    cut. Each phrase that occurs exactly once in the statement and in its
    quote still says where one part of the assertion is, and the relation
    may come in more than one phrase. One phrase that is not found there
    forfeits them all.
    """
    kinds = [piece.kind for piece in reading.parts]
    if kinds.count(BEARER) != 1 or RELATION not in kinds:
        return ()
    statement = source.statement
    parts: list[Part] = []
    for i, piece in enumerate(reading.parts):
        if not piece.value and not piece.quoted_value:
            piece = piece.model_copy(update={"value": piece.text, "quoted_value": piece.quoted})
        start = unique_at(statement, piece.text)
        span = None
        if start is not None and unique_at(piece.text, piece.value) is not None:
            span = _anchor(source, piece)
        if _structural(piece) and (
            span is None or not piece.required
            or piece.text != piece.value or piece.quoted != piece.quoted_value
        ):
            return ()
        if start is None or span is None:
            if has_content(piece.text):
                return ()
            continue
        offset = len(statement[:start].encode())
        parts.append(Part(f"{reading.id}p{i}", piece.kind, piece.text, offset,
                          offset + len(piece.text.encode()), span, piece.quoted, piece.value,
                          piece.quoted_value))
    return tuple(parts) if len(parts) > 2 else ()



_ACTIVE: ContextVar[tuple[Wish, tuple[Parts, ...]] | None] = ContextVar(
    "forget_projection", default=None)


@contextmanager
def using_parts(bound: tuple[Wish, tuple[Parts, ...]] | None) -> Iterator[None]:
    """Limit a source-bound projection to the current preview or erasure."""
    token = _ACTIVE.set(bound)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def current_parts() -> tuple[Wish, tuple[Parts, ...]] | None:
    """Return only the current operation's authorized candidate rows."""
    return _ACTIVE.get()


def advance_retained(memory_id: str, before: str, after: str) -> None:
    """Carry a committed revision forward within this one multi-step forget."""
    active = current_parts()
    if active is None or (memory_id, before) not in active[0].retained:
        return
    wish, rows = active
    retained = tuple((mid, after if mid == memory_id and revision == before else revision)
                     for mid, revision in wish.retained)
    _ACTIVE.set((replace(wish, retained=retained), rows))
