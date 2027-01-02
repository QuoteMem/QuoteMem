"""Translate semantic decision boundaries while preserving raw ranks and evidence.

The bundled rows are (class, first language, left, right, reference cosine).
The reference is qwen3.7-text-embedding at 1024 dimensions. No provider vectors
are distributed. A space names an immutable profile through its canary digest,
so worker threads, replays and concurrent workspaces select the same curves.
"""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any, Final

import numpy as np

from quotemem.core.errors import QuoteMemError

type Pair = tuple[str, str, str, str, float]


@cache
def samples() -> tuple[Pair, ...]:
    """Load the synthetic English and Chinese facts and query examples on demand."""
    rows: list[Pair] = json.loads(files(__package__).joinpath("calibration.json").read_bytes())
    return tuple((kind, lang, a, b, score) for kind, lang, a, b, score in rows)


@dataclass(frozen=True)
class Curve:
    """Paired empirical quantiles, with a linear tail to each physical endpoint."""

    reference: tuple[float, ...] = ()
    observed: tuple[float, ...] = ()

    def __call__(self, threshold: float) -> float:
        """Return the model cutoff at the reference threshold's percentile."""
        return _translate(threshold, self.reference, self.observed)

    def inverse(self, score: float) -> float:
        """Express a cosine in reference units before mixing it with lexical scores."""
        return _translate(score, self.observed, self.reference)

    def inverse_many(
        self, scores: np.ndarray[Any, np.dtype[np.float64]],
    ) -> np.ndarray[Any, np.dtype[np.float64]]:
        """Vectorized `inverse`, with the same midpoint rank on tied samples."""
        if not self.observed:
            return scores
        source = np.asarray(self.observed, dtype=np.float64)
        target = np.asarray(self.reference, dtype=np.float64)
        interior = (scores > -1) & (scores < 1)
        if not interior.any():
            return scores
        result = np.array(scores, dtype=np.float64, copy=True)
        values = result[interior]
        left = np.searchsorted(source, values, side="left")
        right = np.searchsorted(source, values, side="right")
        if (((left == 0) | (left == len(source))) & (left == right)).any() or (
                right > len(source)).any():
            result[interior] = [self.inverse(float(value)) for value in values.tolist()]
            return result
        mapped = np.empty_like(values)
        tied = left != right
        if tied.any():
            mapped[tied] = (target[left[tied]] + target[right[tied] - 1]) / 2
        between = ~tied
        if between.any():
            at = left[between]
            fraction = (values[between] - source[at - 1]) / (source[at] - source[at - 1])
            mapped[between] = target[at - 1] + fraction * (target[at] - target[at - 1])
        result[interior] = mapped
        return result


def _translate(value: float, source: tuple[float, ...], target: tuple[float, ...]) -> float:
    if not source or value <= -1 or value >= 1:
        return value
    # The midpoint rank for ties also makes the inverse deterministic.
    left = bisect_left(source, value)
    right = bisect_right(source, value)
    if left != right:
        return (target[left] + target[right - 1]) / 2
    fraction = (value - source[left - 1]) / (source[left] - source[left - 1])
    return target[left - 1] + fraction * (target[left] - target[left - 1])


@dataclass(frozen=True)
class Calibration:
    """One scale per decision family. Empty curves are exact identity functions."""

    fingerprint: str = ""
    paraphrase: Curve = Curve()
    cross: Curve = Curve()
    topic: Curve = Curve()
    person: Curve = Curve()
    query: Curve = Curve()

    def same(self, threshold: float) -> float:
        """Keep the false-positive rate on different facts about the same topic bounded.

        Matching paraphrase recall alone can admit more distinct facts to nomination,
        judgment and erasure. Require both percentiles at every same-fact decision.
        """
        if not self.fingerprint:
            return threshold
        return max(self.paraphrase(threshold), self.topic(threshold))


REFERENCE: Final = Calibration()
_profiles: dict[str, Calibration] = {}


def bind_profile(space: str, profile: Calibration) -> None:
    """Intern a content-addressed profile before opening the space to any reader."""
    if profile.fingerprint and _profiles.setdefault(space, profile) != profile:
        raise QuoteMemError("binding_mismatch", "Embedding calibration changed")


def calibration(space: str) -> Calibration:
    """Resolve a profile registered at bootstrap by its complete embedding space."""
    return _profiles.get(space, REFERENCE)


class CalibrationError(ValueError):
    """A provider cannot support the semantic decisions required by this store."""


def fit(binding: str, scores: Sequence[float]) -> Calibration:
    """Check both languages and fit percentile maps to ordered sample scores.

    Require a paraphrase to beat unrelated text in at least four of five
    pairwise comparisons, including across scripts. Against hard negatives
    (same topic, wrong answer), require performance above chance. Check each
    direction separately so success in one language cannot mask failure in another.
    """
    if len(scores) != len(samples()) or any(
        not math.isfinite(score) or abs(score) > 1 for score in scores
    ):
        raise CalibrationError("Expected one finite cosine per calibration pair")
    groups: dict[tuple[str, str], list[float]] = {}
    for (kind, lang, _, _, _), score in zip(samples(), scores, strict=True):
        groups.setdefault((kind, lang), []).append(score)
    for (kind, lang), group in groups.items():
        if len(set(group)) < len(group) / 2:
            raise CalibrationError(f"Too few distinct {lang} {kind} similarities")
    languages = sorted({language for _, language in groups})
    for positive, negative, minimum, check_tail in (
        ("same", "unrelated", 0.8, False),
        ("cross", "unrelated", 0.8, True),
        ("same", "topic", 0.55, True),
        ("same", "person", 0.55, False),
        ("query_hit", "query_miss", 0.55, False),
    ):
        ceiling = max(max(groups[negative, lang]) for lang in languages)
        for lang in languages:
            hits, misses = groups[positive, lang], groups[negative, lang]
            wins = sum((a > b) + 0.5 * (a == b) for a in hits for b in misses)
            if wins < minimum * len(hits) * len(misses):
                raise CalibrationError(
                    f"The model cannot separate {positive} from {negative} pairs ({lang})"
                )
            # At zero observed false positives, retain at least one in ten
            # real matches in each language above the common negative ceiling.
            if check_tail and sum(score > ceiling for score in hits) < len(hits) / 10:
                raise CalibrationError(
                    f"Too few {lang} {positive} matches above the {negative} pairs"
                )

    def curve(*kinds: str) -> Curve:
        rows = [
            (row[4], score) for row, score in zip(samples(), scores, strict=True) if row[0] in kinds
        ]
        return Curve(
            (-1.0, *sorted(ref for ref, _ in rows), 1.0),
            (-1.0, *sorted(value for _, value in rows), 1.0),
        )

    # Translation cutoffs guard against false matches. Every reference
    # translation exceeds both cutoffs, so use the unrelated distribution.
    # Computing a mixed relevance score needs query units for both matches
    # and misses, including values below the lowest matching question.
    digest = hashlib.sha256(json.dumps([binding, scores]).encode()).hexdigest()
    return Calibration(
        digest,
        paraphrase=curve("same"),
        cross=curve("unrelated"),
        topic=curve("topic"),
        person=curve("person"),
        query=curve("query_hit", "query_miss"),
    )
