"""Tell wanting from refusing with the vectors a store already has.

A model puts "needs a kettle" and "has just bought a kettle" close together: cosines
alone answer what a statement is about, not which way it leans. Yet across many topics the
difference between such pairs has a common direction. `fitted` finds it from example
sentences only (ridge regression on each topic's two sides about their middle) and
measures its scale on topics left out, so no number here belongs to one model.

Everything is computed from cosines. A statement's own vector is never needed, only its
cosines with the examples, so one table of cosines answers both questions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from quotemem.core.vector_score import solved

type Array = np.ndarray[Any, np.dtype[np.float64]]
type Sides = tuple[tuple[int, ...], tuple[int, ...]]
"""One topic's examples, as places in the table of texts: for it, then against it."""

RIDGE: Final = 0.5
FOLDS: Final = 7
"""A topic with many examples is also measured in this many parts."""


@dataclass(frozen=True)
class Leaning:
    """The direction as weights of the example texts, and its measured middle and spread."""

    weights: Array
    middle: float
    spread: float

    def of(self, cosines: Array) -> Array:
        """How far each row leans: positive wants, negative refuses, about 1 per spread.

        Args:
            cosines: One row per statement, its cosine with every text.
        """
        return (cosines @ self.weights - self.middle) / self.spread


def _weights(between: Array, topics: Sequence[Sides]) -> Array:
    rows: list[Array] = []
    signs: list[float] = []
    for sides in topics:
        middle = np.zeros(len(between))
        for side in sides:
            np.add.at(middle, list(side), 0.5 / len(side))
        for side, sign in zip(sides, (1.0, -1.0), strict=True):
            for place in side:
                row = -middle
                row[place] += 1
                rows.append(row)
                signs.append(sign)
    centred = np.array(rows)
    kernel = centred @ between @ centred.T
    kernel[np.diag_indices_from(kernel)] += RIDGE
    return centred.T @ solved(kernel, np.array(signs))


def _splits(topics: Sequence[Sides]) -> list[tuple[list[Sides], Sides]]:
    """Each topic measured by the others, and a large topic also by its own other parts."""
    splits: list[tuple[list[Sides], Sides]] = []
    for place, topic in enumerate(topics):
        others = [*topics[:place], *topics[place + 1:]]
        if min(map(len, topic)) <= FOLDS:
            splits.append((others, topic))
            continue
        for fold in range(FOLDS):
            kept = tuple(tuple(x for i, x in enumerate(side) if i % FOLDS != fold)
                         for side in topic)
            out = tuple(side[fold::FOLDS] for side in topic)
            splits.append(([*others, (kept[0], kept[1])], (out[0], out[1])))
    return splits


def fitted(between: Array, topics: Sequence[Sides]) -> Leaning:
    """Fit the direction on every topic and its scale on topics left out.

    Args:
        between: The cosine of every text with every text.
        topics: Two or more topics with examples on both sides.
    """
    used = [place for sides in topics for side in sides for place in side]
    centre = between[used].mean(axis=0)
    measured: tuple[list[float], list[float]] = ([], [])
    for others, topic in _splits(topics):
        weights = _weights(between, others)
        for side, found in zip(topic, measured, strict=True):
            found.extend(((between[list(side)] - centre) @ weights).tolist())
    for_it, against = (np.array(found) for found in measured)
    weights = _weights(between, topics)
    return Leaning(weights, float(centre @ weights + (for_it.mean() + against.mean()) / 2),
                   float(np.sqrt((for_it.var() + against.var()) / 2)) or 1.0)
