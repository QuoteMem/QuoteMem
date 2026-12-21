"""Keep the actual questions and answers for cuts refined after the initial reading."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from quotemem.core.forget_consent import VOTE_NOT_ASKED
from quotemem.forget.request_record import ASKED, CUT, BasisV1, EffectAnswer, UnitV1
from quotemem.forget.units import CandidateRow, effect_key

type Ballots = tuple[EffectAnswer, ...]
type _Key = tuple[str, str, str, tuple[tuple[int, int], ...], str]


def _key(unit: UnitV1) -> _Key:
    return (unit.row, unit.item.revision_id if unit.item else "", unit.now or "",
            unit.details, unit.after or "")


def _agreed(votes: Ballots, answer: EffectAnswer) -> bool:
    return (len(votes) == 2 and votes.count(answer) == 2
            or len(votes) == 4 and votes.count(answer) >= 3)


def _leaves(raw: bytes, low: int, high: int, after: str | None) -> bool:
    """Allow only whitespace normalization at the two edges of the deletion."""
    left, right = raw[:low].rstrip(), raw[high:].lstrip()
    return bool(after and after.encode() in (left + right, left + b" " + right))


class DetailReadings:
    """Extra readings within one request, keyed by revision and the exact split shown."""

    def __init__(self) -> None:
        self._ends: dict[_Key, tuple[UnitV1, Ballots, Ballots]] = {}
        self._comparisons: dict[_Key, tuple[Ballots, Ballots]] = {}
        self._verified: set[_Key] = set()

    def weigh(
        self, pieces: Sequence[UnitV1], left: str, given: Mapping[str, Ballots], rest: Ballots,
    ) -> None:
        """The selector is still in this remainder. It is a different question from the
        shortest offered remainder. Never assign a combined remainder to a single piece.
        """
        if len(pieces) != 1:
            return
        unit = pieces[0]
        if not unit.now or unit.after != left or not _leaves(
                unit.now.encode(), *unit.details[0], left):
            return
        heard = given.get(effect_key(unit), ())
        prior, retained = self._comparisons.get(_key(unit), ((), ()))
        # Keep the first cohort. Further adaptive readings cannot outvote it.
        if len(heard) == len(rest) and len(prior) + len(heard) <= 4:
            self._comparisons[_key(unit)] = (*prior, *heard), (*retained, *rest)

    def narrow(
        self, original: UnitV1, cut: UnitV1, row: CandidateRow,
        ends: Sequence[tuple[str, str]], answers: Mapping[str, Ballots],
    ) -> None:
        """Locate a voted end and its surviving neighbour on both original surfaces."""
        if not cut.item or cut.item.revision_id != row.revision_id or cut.now != row.statement:
            return
        raw = row.statement.encode()
        (start, stop), = original.details
        (low, high), = cut.details
        if not (0 <= start <= low < high <= stop <= len(raw)
                and _leaves(raw, start, stop, original.after)
                and _leaves(raw, low, high, cut.after)):
            return
        removed = raw[low:high]
        for a, b in ends:
            if not a or not b or a == b:
                continue
            if low == start and removed == a.encode() and raw[high:stop].strip() == b.encode():
                gone, kept = a, b
            elif high == stop and removed == b.encode() and raw[start:low].strip() == a.encode():
                gone, kept = b, a
            else:
                continue
            # A repeated end elsewhere in a quote does not inherit this vote.
            value = raw[start:stop]
            spans = set(cut.sources)
            for source, text in zip(row.quotes, row.quote_texts, strict=False):
                data = text.encode()
                if len(data) != source.byte_end - source.byte_start or data.count(value) != 1:
                    continue
                base = source.byte_start + data.index(value) - start
                spans.discard(source.model_copy(update={
                    "byte_start": base + low, "byte_end": base + high}))
            if cut.sources and not spans:
                self._ends[_key(cut)] = original, answers.get(gone, ()), answers.get(kept, ())
            return

    def bind(self, unit: UnitV1, basis: Callable[[UnitV1], BasisV1]) -> BasisV1:
        """Retain raw votes only for the matching effect, before any rule promotion."""
        proof = basis(unit)
        if unit.change != CUT:
            return proof
        key = _key(unit)
        if key in self._ends:
            self._verified.discard(key)
            original, lost, kept = self._ends[key]
            parent = basis(original)
            if (_agreed(parent.effect, ASKED) and _agreed(parent.remainder, VOTE_NOT_ASKED)
                    and len(kept) in (2, 4) and not _agreed(kept, ASKED)):
                self._verified.add(key)
                return proof.model_copy(update={
                    "effect": proof.effect or lost,
                    "tied": proof.tied or any(2 * v.count(ASKED) == len(v) for v in (lost, kept)
                                              if v)})
        if key in self._comparisons and not proof.remainder:
            lost, kept = self._comparisons[key]
            if _agreed(lost, ASKED):
                return proof.model_copy(update={"remainder": kept})
        return proof

    def refined(self, unit: UnitV1) -> bool:
        """The approved parent was narrowed to one end by the existing tie rule."""
        return _key(unit) in self._verified

    def proven(self, unit: UnitV1, proof: BasisV1) -> bool:
        """An independently settled detail and a proved boundary for its exact survivor."""
        if not _agreed(proof.effect, ASKED):
            return False
        key = _key(unit)
        if key in self._verified:
            _, lost, kept = self._ends[key]
            return not proof.remainder and proof.effect == lost and not _agreed(kept, ASKED)
        if key in self._comparisons:
            lost, kept = self._comparisons[key]
            return (_agreed(lost, ASKED) and proof.remainder == kept
                    and _agreed(kept, VOTE_NOT_ASKED))
        return False
