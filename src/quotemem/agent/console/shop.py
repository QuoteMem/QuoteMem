"""Which pieces of Parallel City's shop a user's memories speak for.

Nothing here reads a memory's words. `picks` works on the numbers of one `MemoryMatch`
with the sentences of the pieces (``console.shop_catalogue``):

- A memory supports one piece, the one it is nearest to, when it is near enough in Search's own
  units, nearer than to ordinary talk (`_CLEAR`), clearly nearer than to every rival piece
  (`_AHEAD`: a wish that several could answer names none of them, unless another memory of
  the same person names that piece clearly), and leans towards wanting (`core.leaning`,
  with the piece's own two sides).
- A memory that is near a piece and leans away takes it from everybody it is about, whatever
  another memory says, and whatever else it wants itself: a lost scarf that came back is no
  wish. It must stand out against the other pieces, or a dislike of late nights would empty
  the shop. A sensitive memory may only do that: silence tells nothing.
- Whom a piece is for comes from the graph: the only person a memory is about, or the first
  one a lasting fact is about. An event of several people says nothing about one of them.
- What several people did together adds a reason to a piece one of them already has. It
  never brings one.
- A person whose birthday or anniversary returns within `OCCASION_DAYS` comes first. The
  day alone asks for nothing.
- Asked for one person, the bars stay where they are: fewer answers, never weaker ones.

Silence is the default: a memory that says too little gives no pick.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache, lru_cache
from itertools import zip_longest
from typing import Any, Final, NamedTuple

import numpy as np

from quotemem.agent.console.shop_catalogue import Piece, Wearer, catalogue, texts
from quotemem.api.memory_match import Array, MatchedMemory, MemoryMatch
from quotemem.core.entities import USER
from quotemem.core.leaning import Leaning, Sides, fitted
from quotemem.core.time_zone import calendar_time, wall_clock, window_label

type Flags = np.ndarray[Any, np.dtype[np.bool_]]

MOST_PICKS: Final = 12
MOST_EACH: Final = 4
MOST_MEMORIES: Final = 3
MOST_CONTEXT: Final = 12
OCCASION_DAYS: Final = 30
WAIT_SECONDS: Final = 20.0
"""How long a visitor waits for the first vectors; the shop then opens without picks."""

# Chosen on some 450 invented memories with two embedding models, so that no pick goes against
# a refusal.
_NEAR: Final = 0.53
"""How near a memory must be to a piece, in Search's reference units."""
_CLEAR: Final = 0.05
"""How much nearer to the piece than to ordinary talk."""
_AHEAD: Final = 0.04
"""How much nearer to its piece than to any of that piece's rivals."""
_SIDES: Final = 10.0
"""Weight of the piece's own two sides against the general leaning."""
_WANTS: Final = 1.5
_REFUSES: Final = 0.0
_ABOUT: Final = 0.5
"""How near a memory must be to a piece to be about it at all."""
_APART: Final = 0.05
"""How much nearer a refusal must be to a piece than to the usual piece to take it away."""
_OCCASION: Final = 0.4
_OCCASION_CLEAR: Final = 0.1
_HEARSAY: Final = 0.05
_RISE: Final = 0.2
_REPEATED: Final = 0.05
"""What a piece loses each time it, or its person, is already picked."""


@cache
def _places() -> Mapping[str, int]:
    return {text: place for place, text in enumerate(texts())}


def _at(group: Sequence[str]) -> tuple[int, ...]:
    return tuple(_places()[text] for text in group)


@cache
def _topics() -> tuple[Sides, ...]:
    known = catalogue()
    return tuple((_at(group.fits), _at(group.against))
                 for group in (*known.pieces, *known.leaning))


@cache
def _rivals() -> tuple[tuple[int, ...], ...]:
    """For each piece, the places of the pieces of another form that share none of its wishes."""
    pieces = catalogue().pieces
    return tuple(tuple(place for place, other in enumerate(pieces)
                       if other.form != piece.form and not set(other.fits) & set(piece.fits))
                 for piece in pieces)


class _Reason(NamedTuple):
    """A memory that speaks for a piece. What several did together comes last, then the one
    with the better score first."""

    together: bool
    minus_score: float
    memory: str


class _Offer(NamedTuple):
    """A piece for one person, with the memories that speak for it."""

    piece: Piece
    person: str
    reasons: list[_Reason]

    def cited(self) -> list[str]:
        """The memories a card shows, the nearest first."""
        return [reason.memory for reason in sorted(
            self.reasons, key=lambda reason: reason[1:])[:MOST_MEMORIES]]


@dataclass(frozen=True, slots=True)
class _Occasion:
    memory: str
    days: int


def picks(match: MemoryMatch, whom: str | None = None) -> list[dict[str, object]]:
    """The picks of one user's match, best first (see the module docstring), or those for
    the one person or pet ``whom``."""
    offers, occasions = _offers(match)
    return _arranged([offer for offer in offers if whom in (None, offer.person)], occasions)


def _offers(match: MemoryMatch) -> tuple[list[_Offer], Mapping[str, _Occasion]]:
    """Every piece the memories speak for, by person, and the feasts that come up."""
    if not match.memories:
        return [], {}
    known = catalogue()
    fits, against, leans = _sides(match, _leaning(match.between.tobytes()))
    # Nearer than this to a piece, a memory is about it rather than ordinary talk.
    clear = np.maximum(_ABOUT, _CLEAR + _nearest(match, [
        text for group in known.leaning for text in (*group.fits, *group.against)]))
    feasts = _feasts(match)
    children = _children(match)
    near = np.maximum(fits, against)
    named = near >= np.maximum(clear, _APART + np.median(near, axis=1))[:, None]
    refused = {(person, column)
               for row, column in np.argwhere(named & (leans < _REFUSES)).tolist()
               for person in match.memories[row].subjects}
    said: list[tuple[list[str], Piece, _Reason]] = []
    sure: set[tuple[str, str]] = set()
    for row, memory in enumerate(match.memories):
        if not memory.automatic or feasts[row]:
            continue
        found = _spoken_for(match, memory, fits[row], children)
        column = found[0] if found else int(fits[row].argmax())
        if fits[row, column] < max(_NEAR, clear[row]) or leans[row, column] < _WANTS:
            continue
        piece = known.pieces[column]
        whose = [person for person in ([found[1]] if found else _people(match, memory))
                 if (person, column) not in refused]
        ahead = fits[row, column] >= fits[row, list(_rivals()[column])].max() + _AHEAD
        if ahead:
            sure.update((person, piece.id) for person in whose)
        if found or ahead:
            score = float(fits[row, column]) - (0 if memory.own else _HEARSAY)
            said.append((whose, piece, _Reason(found is None, -score, memory.memory_id)))
    offers: dict[tuple[str, str], _Offer] = {}
    for whose, piece, reason in sorted(said, key=lambda one: one[2]):
        for person in whose:
            key = person, piece.id
            if key in offers or key in sure and not reason.together:
                offers.setdefault(key, _Offer(piece, person, [])).reasons.append(reason)
    return list(offers.values()), _occasions(match, feasts, OCCASION_DAYS)


def candidates(match: MemoryMatch, whom: str | None = None) -> list[dict[str, object]]:
    """Today's `picks`, each with ``context``: the other memories of its person that may be
    shown and are nearest to the piece or to a refusal, the same whomever is asked for."""
    offers, occasions = _offers(match)
    return _with_context(match, offers, _arranged(
        [offer for offer in offers if whom in (None, offer.person)], occasions))


def of_a_visit(match: MemoryMatch) -> list[dict[str, object]]:
    """All `candidates` one visit can come to: everybody's first, then each person's own."""
    offers, occasions = _offers(match)
    found: dict[tuple[object, object], dict[str, object]] = {}
    for whom in (None, *dict.fromkeys(offer.person for offer in offers)):
        for pick in _arranged(
                [offer for offer in offers if whom in (None, offer.person)], occasions):
            found.setdefault((pick["for"], pick["piece"]), pick)
    return _with_context(match, offers, list(found.values()))


def _with_context(match: MemoryMatch, offers: Sequence[_Offer],
                  found: Sequence[dict[str, object]]) -> list[dict[str, object]]:
    """``found`` with each pick's ``context``, at most `MOST_CONTEXT` memories a person: the
    first of each piece the person could be offered, then the second of each."""
    if not found:
        return []
    known = catalogue()
    general = _nearest(match, [
        *(text for group in (*known.pieces, *known.leaning) for text in group.against),
        *known.occasion, *known.anniversary]) - 0.05
    ranked: dict[str, dict[str, list[str]]] = {str(pick["for"]): {} for pick in found}
    for offer in offers:
        if offer.person not in ranked:
            continue
        near = np.maximum(general, _nearest(match, (*offer.piece.fits, *offer.piece.against)))
        cited = offer.cited()
        ranked[offer.person][offer.piece.id] = [memory_id for _, memory_id in sorted(
            (-float(near[row]), memory.memory_id) for row, memory in enumerate(match.memories)
            if memory.automatic and offer.person in memory.subjects
            and memory.memory_id not in cited)]
    pools = {person: set(list(dict.fromkeys(
        memory_id for turn in zip_longest(*lists.values()) for memory_id in turn
        if memory_id is not None))[:MOST_CONTEXT]) for person, lists in ranked.items()}
    return [{**pick, "context": [
        memory_id for memory_id in ranked[person][str(pick["piece"])]
        if memory_id in pools[person]]} for pick in found for person in [str(pick["for"])]]


def people(match: MemoryMatch) -> list[dict[str, object]]:
    """Everybody a memory that may be shown is about, but the user. ``days``: until the next
    birthday, when a dated memory tells it. The nearest birthday comes first."""
    if not match.memories:
        return []
    known = catalogue()
    births = _feasts(match) & (_nearest(match, known.occasion)
                               >= _nearest(match, known.anniversary))
    days = {who: feast.days for who, feast in _occasions(match, births, 366).items()}
    found = dict.fromkeys(
        who for memory in match.memories if memory.automatic for who in memory.subjects
        if match.entities[who].entity_type in ("person", "pet") and who != USER)
    return [{"id": who, **({"days": days[who]} if who in days else {})}
            for who in sorted(found, key=lambda who: days.get(who, 367))]


@lru_cache(maxsize=4)
def _leaning(between: bytes) -> Leaning:
    """The leaning of the shop's texts, fitted once per set of vectors."""
    table = np.frombuffer(between).reshape(len(texts()), -1)
    return fitted(table, _topics())


def _nearest(match: MemoryMatch, group: Sequence[str]) -> Array:
    return match.relevance(match.cosines[:, list(_at(group))].max(axis=1))


def _sides(match: MemoryMatch, leaning: Leaning) -> tuple[Array, Array, Array]:
    """Each memory's nearness to each piece's two sides, and how it leans there."""
    fits, against = (np.stack([_nearest(match, group) for group in groups], axis=1)
                     for groups in zip(*((piece.fits, piece.against)
                                         for piece in catalogue().pieces), strict=True))
    return fits, against, leaning.of(match.cosines)[:, None] + _SIDES * (fits - against)


def _children(match: MemoryMatch) -> frozenset[str]:
    """Whom a memory of their own describes as a child, one that may be shown: a pick for a
    child tells of it. Never the user: what they say of their own child is as near to it."""
    known = catalogue()
    young, grown = _nearest(match, known.child), _nearest(match, known.grown)
    return frozenset(people[0] for row, memory in enumerate(match.memories)
                     if memory.automatic and young[row] >= max(_ABOUT, grown[row])
                     and len(people := _people(match, memory)) == 1 and people[0] != USER)


def _people(match: MemoryMatch, memory: MatchedMemory) -> list[str]:
    return [subject for subject in memory.subjects
            if match.entities[subject].entity_type in ("user", "person")]


def _whose(match: MemoryMatch, memory: MatchedMemory, wearer: Wearer,
           children: frozenset[str]) -> str | None:
    """The one the graph says a memory is about, among those who could wear a piece."""
    fitting = ([subject for subject in memory.subjects
                if match.entities[subject].species == "dog"] if wearer == "dog"
               else _people(match, memory))
    if len(fitting) != 1 and not (
            fitting and memory.kind == "state" and fitting[0] == memory.subjects[0]):
        return None
    return None if wearer == "child" and fitting[0] not in children else fitting[0]


def _spoken_for(match: MemoryMatch, memory: MatchedMemory, fits: Array,
                children: frozenset[str]) -> tuple[int, str] | None:
    """The nearest piece that somebody the memory is about could wear, and who."""
    whose = [(column, person) for column, piece in enumerate(catalogue().pieces)
             if (person := _whose(match, memory, piece.wearer, children)) is not None]
    return max(whose, key=lambda found: (fits[found[0]], -found[0]), default=None)


def _feasts(match: MemoryMatch) -> Flags:
    """The memories that tell of a birthday or an anniversary. They speak for no piece."""
    known = catalogue()
    near = _nearest(match, [*known.occasion, *known.anniversary])
    other = np.maximum(_nearest(match, known.ordinary), _nearest(match, [
        text for group in known.leaning for text in (*group.fits, *group.against)]))
    return (near >= _OCCASION) & (near >= other + _OCCASION_CLEAR)


def _occasions(match: MemoryMatch, feasts: Flags, within: int) -> dict[str, _Occasion]:
    """Whose birthday or anniversary returns ``within`` days, by a dated memory about them
    alone."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    now_offset = match.utc_offset_minutes
    today = (epoch + timedelta(milliseconds=wall_clock(
        calendar_time(match.now_ms, now_offset), now_offset))).date()
    known = catalogue()
    mutual = _nearest(match, known.anniversary) > _nearest(match, known.occasion)
    found: dict[str, _Occasion] = {}
    for row, memory in enumerate(match.memories):
        if (not memory.automatic or memory.time is None
                or memory.time.granularity not in ("DAY", "HOUR") or not feasts[row]):
            continue
        people = _people(match, memory)
        others = [person for person in people if person != USER]
        if len(people) == 1:
            person = others[0] if others else None
        elif len(others) == 1 and (bool(mutual[row]) or (
                memory.kind == "state" and memory.subjects[0] == others[0])):
            person = others[0]
        else:
            person = None
        if person is None:
            continue
        shown_ms = window_label(memory.time.valid_from_ms, memory.time.granularity,
                                memory.utc_offset_minutes)
        at = (epoch + timedelta(milliseconds=calendar_time(shown_ms, None))).date()
        days = (_next(at, today) - today).days
        if days <= within and (person not in found or days < found[person].days):
            found[person] = _Occasion(memory.memory_id, days)
    return found


def _next(at: date, today: date) -> date:
    """The next return of a day of the year. 29 February returns on 1 March."""
    def in_year(year: int) -> date:
        try:
            return at.replace(year=year)
        except ValueError:
            return date(year, 3, 1)

    this = in_year(today.year)
    return this if this >= today else in_year(min(today.year + 1, date.max.year))


def _arranged(offers: list[_Offer], occasions: Mapping[str, _Occasion]) -> list[dict[str, object]]:
    """Order the offers: near occasions first, and variety over repetition."""
    chosen: list[dict[str, object]] = []
    forms: set[tuple[str, str]] = set()
    left = [(offer, (_RISE if offer.person in occasions else 0) - offer.reasons[0].minus_score)
            for offer in offers]
    while left and len(chosen) < MOST_PICKS:
        def worth(entry: tuple[_Offer, float]) -> tuple[float, str, str]:
            offer, score = entry
            repeated = sum((pick["piece"] == offer.piece.id) + (pick["for"] == offer.person)
                           for pick in chosen)
            return -(score - _REPEATED * repeated), offer.piece.id, offer.person

        offer, score = best = min(left, key=worth)
        left.remove(best)
        if ((offer.person, offer.piece.form) in forms
                or sum(pick["for"] == offer.person for pick in chosen) >= MOST_EACH):
            continue
        forms.add((offer.person, offer.piece.form))
        occasion = occasions.get(offer.person)
        chosen.append({
            "piece": offer.piece.id, "for": offer.person,
            "memories": offer.cited(),
            **({"occasion": {"memory": occasion.memory, "days": occasion.days}}
               if occasion else {}),
            "score": round(min(score, 1.0), 3)})
    return chosen
