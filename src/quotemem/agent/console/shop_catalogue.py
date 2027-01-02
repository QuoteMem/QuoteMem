"""The 24 pieces of Parallel City's shop and the sentences their match needs.

``shop.json`` gives each piece a name and a line for the page, and short sentences for the
match: some that hold for a person the piece would suit, some for one it would not. Each names a
wish, a need, a use or a loss, never a scene: "likes being out in the rain" is near to anything
said about rain.
``shop.i8`` holds the vectors of all these sentences for the release's own local model, bound
to the exact texts and model as the sample's vectors are (``store.sample_vectors``). The shop
then needs no model running, in demo mode and in a store that uses that model.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Final, Literal

from pydantic import TypeAdapter

from quotemem.core.errors import QuoteMemError
from quotemem.core.vector_score import unit_vector
from quotemem.store.metadata import StrictModel
from quotemem.store.sample_vectors import DIMENSIONS, header

type Wearer = Literal["adult", "child", "dog", "any"]

CATALOGUE_PATH: Final = Path(__file__).with_name("shop.json")
VECTOR_PATH: Final = Path(__file__).with_name("shop.i8")
VECTOR: Final = struct.Struct(f"{DIMENSIONS}b")


class Words(StrictModel):
    en: str
    zh: str


class Piece(StrictModel):
    """One piece: what the page shows, and the sentences for and against it."""

    id: str
    form: str
    wearer: Wearer
    name: Words
    line: Words
    fits: list[str]
    against: list[str]


class Examples(StrictModel):
    fits: list[str]
    against: list[str]


class Catalogue(StrictModel):
    """The pieces and the general examples the match needs."""

    pieces: list[Piece]
    leaning: list[Examples]
    occasion: list[str]
    anniversary: list[str]
    ordinary: list[str]
    child: list[str]
    grown: list[str]


@cache
def catalogue() -> Catalogue:
    return TypeAdapter(Catalogue).validate_json(CATALOGUE_PATH.read_bytes())


@cache
def pieces() -> list[dict[str, object]]:
    """The pieces as the page receives them."""
    return [piece.model_dump(include={"id", "form", "wearer", "name", "line"})
            for piece in catalogue().pieces]


@cache
def texts() -> tuple[str, ...]:
    """Every text the shop embeds, once: product and example sentences only."""
    known = catalogue()
    return tuple(dict.fromkeys((
        *(text for group in (*known.pieces, *known.leaning)
          for text in (*group.fits, *group.against)),
        *known.occasion, *known.anniversary, *known.ordinary, *known.child, *known.grown)))


def encode(vectors: Sequence[Sequence[float]]) -> bytes:
    """One signed byte per number, scaled by the vector's largest: the direction is kept."""
    rows: list[bytes] = []
    for vector in vectors:
        scale = 127 / max(map(abs, vector))
        rows.append(VECTOR.pack(*(round(value * scale) for value in vector)))
    return b"".join(rows)


def decode(raw: bytes, of: Sequence[str]) -> bytes:
    """Refuse changed texts, another model or a damaged file before using any row."""
    length = len(of) * VECTOR.size
    body = raw[-length:]
    if len(body) != length or raw[:-length] != header(list(of), body):
        raise QuoteMemError("binding_mismatch", "Invalid shop vectors. Reinstall QuoteMem.")
    return body


@cache
def _ready() -> tuple[dict[str, int], bytes]:
    known = texts()
    return ({text: place for place, text in enumerate(known)},
            decode(VECTOR_PATH.read_bytes(), known))


def ready_vectors(of: Sequence[str]) -> list[list[float]] | None:
    """The release's vectors when it has every text, else None."""
    places, body = _ready()
    if not all(text in places for text in of):
        return None
    return [list(unit_vector(VECTOR.unpack_from(body, places[text] * VECTOR.size)))
            for text in of]
