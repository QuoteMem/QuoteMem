"""Which judge verdicts need confirmation, and which verdict stands after the votes.

One sampled verdict can change memory on its own: a ``restates`` tombstone verdict denies its
member, an ``update``, ``correct`` or ``retract`` ends a current memory the
member was issued, and a ``told_again`` tombstone verdict lets the user's own later words
bring a forgotten fact back. A verdict that does any of these is *consequential*. Its member
input is judged
again, alone, by fresh votes until two of at most ``CONFIRMATION_VOTES`` verdicts share a
consequence, and the earliest of those verdicts that supports the member stands (else the
earliest). A complete review of a single replacement can take precedence when a
majority confirms fidelity (see ``replacement_ballot``).
A verdict that only fails to support the member also ends nothing, and must not
reject a member another verdict of that consequence supports. Without a majority memory
stays as it is: a denial stands, and a member whose verdicts disagree on which heads it
ends, or how, is resolved by its first verdict with each head it ends read ``unclear``, so
it settles ``relation_unclear`` and ends nothing, and each ``told_again`` read ``restates``,
so a forget no majority found told again keeps the member out. Where a vote on the round's
facts follows (``ingestion.repeat_check``), a ``restates`` only names a pair for that vote and
denies nothing here. That vote does not ask whether the user tells the fact anew, so of what
they said after the forget (``told_after``) a ``restates`` needs confirmation like a
``told_again``.

The standing verdict's relation to a same-Add sibling is one more sample the votes did not
compare: ``same`` or ``supplement`` folds the member and its sibling into one write, and
a change of the sibling supersedes it. Such a fold stands only when every other
verdict sharing the standing verdict's consequence folds that sibling too; otherwise the
sibling relation is read ``independent`` and both write (a regression case, open-quit-job: the
quit event's first verdict ``supplement``-ed "Avery no longer works at Northstar
Analytics." and its vote related it ``independent``; the fold left the event to carry the
ended employment, a wrong target, and the employment's end was never written).

These functions are pure: the judge stage and the prompt lab apply the same rule.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Final, Literal

from quotemem.core.judge_output import (
    CatalogEntryV8,
    JudgeMemoryEntryV8,
    JudgeSiblingEntryV8,
    JudgeV8,
)
from quotemem.core.judge_records import CONFIRMATION_VOTES

_COMPLETE: Final = "complete"
_INCOMPLETE: Final = "incomplete"
_ATOMIC: Final = "atomic"
_SUPPORTED: Final = "supported"
ENDING_RELATIONS: Final = frozenset({"update", "correct", "retract"})
"""Relations that end the issued head they name (the head is no longer current)."""
DENIED: Final = "denied"
"""The consequence of a verdict that denies its member."""
TOLD_AGAIN: Final = ("", "told_again")
"""The part of a consequence that lets a forgotten fact the user told again back in: one
marker for every ``told_again`` of the ballot, whichever tombstones they name."""
NOT_ANEW: Final = ("", "restates")
"""The part of a consequence that names a forgotten fact in the user's own later words for the
vote on repeats, as not told anew."""
SIBLING_FOLDS: Final = frozenset({"same", "supplement", "update", "correct", "retract"})
"""Relations that fold a same-Add sibling into the member's write or supersede it."""

type Endings = frozenset[tuple[str, str]]
type Consequence = Literal["denied"] | Endings
"""What a verdict alone would do to memory: deny the member, or end these (head, relation)
pairs; the empty set is a verdict that does neither."""


def issued_heads(targets: Sequence[str], catalog: Mapping[str, CatalogEntryV8]) -> frozenset[str]:
    """The handles of a member's issued current memories: the heads a verdict may end.

    Args:
        targets (Sequence[str]): The member's issued target handles.
        catalog (Mapping[str, CatalogEntryV8]): A catalog holding them.

    Returns:
        frozenset[str]: The targets whose entry is a current ``memory``; siblings and
            earlier versions are not heads.
    """
    return frozenset(handle for handle in targets
                     if isinstance(catalog.get(handle), JudgeMemoryEntryV8))


def denies(verdict: JudgeV8) -> bool:
    """Whether a verdict denies its member as a restated forgotten fact.

    A ``restates`` tombstone verdict with support ``contradicted`` rejects the member
    as unsupported instead, so it denies nothing.
    """
    return verdict.support != "contradicted" and any(
        entry.verdict == "restates" for entry in verdict.tombstones)


def consequence(verdict: JudgeV8, heads: Collection[str], *, repeat_vote: bool = False,
                told_after: Collection[str] = ()) -> Consequence:
    """Return what a verdict alone would do to memory.

    Args:
        verdict (JudgeV8): An accepted verdict.
        heads (Collection[str]): The member's ``issued_heads``.
        repeat_vote (bool): A later vote decides whether the member states a forgotten fact,
            so the verdict alone never denies it.
        told_after (Collection[str]): The member's tombstones whose forget the user's own words
            came after.

    Returns:
        Consequence: ``DENIED`` when it denies the member; else, for a supported member,
            the (head, relation) pairs it ends, with `TOLD_AGAIN` when it finds a forgotten
            fact told again and `NOT_ANEW` when a later vote is to hold one that the user could
            have told again; else the empty set, since an unsupported member writes nothing.
            Which of the member's tombstones each ballot finds told again is not compared:
            ballots that agree the member tells a forgotten fact again, and restates none,
            agree on letting it in, and the standing ballot's own tombstone verdicts stand.
    """
    if not repeat_vote and denies(verdict):
        return DENIED
    if verdict.support != _SUPPORTED:
        return frozenset()
    told = {TOLD_AGAIN for entry in verdict.tombstones if entry.verdict == "told_again"}
    held = {NOT_ANEW for entry in verdict.tombstones
            if entry.verdict == "restates" and entry.tombstone in told_after}
    return frozenset((item.target, item.relation) for item in verdict.relations
                     if item.relation in ENDING_RELATIONS and item.target in heads) | told | held


def consequential(found: Consequence) -> bool:
    """Whether a consequence needs confirmation: a denial, or at least one ended head."""
    return found == DENIED or bool(found)


def standing(found: Sequence[Consequence], *, closed: bool,
             supported: Sequence[bool] = ()) -> int | Literal["unclear"] | None:
    """Decide which ballot stands once a consequential first verdict has had its votes.

    Args:
        found (Sequence[Consequence]): The consequences of the ballots so far, the first
            verdict first, then each vote in order.
        closed (bool): Whether no further vote can come (a vote ended unavailable).
        supported (Sequence[bool]): Per ballot, whether its support is ``supported``; a
            ballot that only fails to support the member also ends nothing, so among the
            ballots sharing the majority consequence the earliest supporting one stands.

    Returns:
        int | Literal["unclear"] | None: The index of the ballot that stands: of the ballots
            sharing a consequence with another, the earliest that supports the member, else
            the earliest; None while another vote may still decide; once no majority can
            form, 0 when the first verdict denies (the denial stands) and ``"unclear"``
            otherwise (the member ends nothing, ``unclear_endings``).

    Examples:
        ```python
        standing([DENIED, frozenset()], closed=False)                # None
        standing([DENIED, frozenset(), frozenset()], closed=False)  # 1
        standing([frozenset({("M1", "update")}), frozenset({("M1", "correct")}),
                  frozenset({("M1", "correct")})], closed=False)    # 1
        ```
    """
    for index, value in enumerate(found):
        if value in found[index + 1:]:
            shared = [other for other, item in enumerate(found) if item == value]
            return next((other for other in shared
                         if other < len(supported) and supported[other]), index)
    if not closed and len(found) < CONFIRMATION_VOTES:
        return None
    return 0 if found and found[0] == DENIED else "unclear"


def replacement_ballot(verdicts: Sequence[JudgeV8], found: Sequence[Consequence],
                       winner: int) -> int:
    """Prefer a complete winning review of one independently confirmed replacement.

    All reviews must support the same atomic change from the same quote. They may
    disagree about update versus correction, but the returned review must carry
    both the winning relation and the majority fidelity. Never combine reviews.
    """
    first = verdicts[winner]
    if (first.fidelity != _INCOMPLETE or first.change_span is None
            or len(first.relations) != 1 or first.atomicity != _ATOMIC
            or first.group_support != [_SUPPORTED] or first.tombstones
            or first.restates_history or len(verdicts) != CONFIRMATION_VOTES):
        return winner
    target = first.relations[0].target

    def evidence(review: JudgeV8) -> tuple[object, ...]:
        return (review.support, review.group_support, review.atomicity, review.change_span,
                review.entities, review.sensitive_attribution, review.external_only,
                review.tombstones, review.restates_history)

    fixed = evidence(first)
    complete: list[int] = []
    for index, review in enumerate(verdicts):
        if (found[index] not in (frozenset({(target, "update")}),
                                 frozenset({(target, "correct")}))
                or len(review.relations) != 1
                or evidence(review) != fixed):
            return winner
        if review.fidelity == _COMPLETE:
            complete.append(index)
    if len(complete) > len(verdicts) // 2:
        return next((i for i in complete if found[i] == found[winner]), winner)
    return winner


def unclear_endings(verdict: JudgeV8, heads: Collection[str]) -> JudgeV8:
    """The verdict a member is resolved by when no majority confirmed its ended heads.

    Args:
        verdict (JudgeV8): The member's first verdict, which ends some issued head.
        heads (Collection[str]): The member's issued current memories.

    Returns:
        JudgeV8: The verdict with each relation that ends an issued head read ``unclear``
            ("you cannot decide"), so resolution settles ``relation_unclear``
            and no head ends, and each ``told_again`` read ``restates``, so the forget
            stands; every other field is the verdict's own.
    """
    return verdict.model_copy(update={"relations": [
        item.model_copy(update={"relation": "unclear"})
        if item.relation in ENDING_RELATIONS and item.target in heads else item
        for item in verdict.relations
    ], "tombstones": [
        entry.model_copy(update={"verdict": "restates"}) if entry.verdict == "told_again"
        else entry for entry in verdict.tombstones
    ]})


def undenied(verdict: JudgeV8) -> JudgeV8:
    """The verdict without its denials, for a round whose repeats a vote decides: each
    ``restates`` reads ``other``."""
    if not any(entry.verdict == "restates" for entry in verdict.tombstones):
        return verdict
    return verdict.model_copy(update={"tombstones": [
        entry.model_copy(update={"verdict": "other"}) if entry.verdict == "restates" else entry
        for entry in verdict.tombstones]})


def issued_siblings(targets: Sequence[str],
                    catalog: Mapping[str, CatalogEntryV8]) -> frozenset[str]:
    """The handles of a member's issued same-Add siblings.

    Args:
        targets (Sequence[str]): The member's issued target handles.
        catalog (Mapping[str, CatalogEntryV8]): A catalog holding them.

    Returns:
        frozenset[str]: The targets whose entry is a ``sibling``.
    """
    return frozenset(handle for handle in targets
                     if isinstance(catalog.get(handle), JudgeSiblingEntryV8))


def agreed_folds(ballots: Sequence[JudgeV8], found: Sequence[Consequence], index: int,
                 siblings: Collection[str]) -> JudgeV8:
    """The standing ballot with each sibling fold its agreeing ballots do not share read
    ``independent``.

    Args:
        ballots (Sequence[JudgeV8]): The member's verdicts, the first verdict first, then
            each vote in order.
        found (Sequence[Consequence]): Their consequences, in the same order.
        index (int): The ballot that stands (`standing`).
        siblings (Collection[str]): The member's ``issued_siblings``.

    Returns:
        JudgeV8: The standing ballot itself when every other ballot sharing its
            consequence folds each sibling it folds (``SIBLING_FOLDS``); else a copy with
            each such disputed sibling relation read ``independent``.
    """
    standing_ballot = ballots[index]
    fellows = [ballot for other, ballot in enumerate(ballots)
               if other != index and found[other] == found[index]]
    disputed = {
        item.target for item in standing_ballot.relations
        if item.target in siblings and item.relation in SIBLING_FOLDS and any(
            next((relation.relation for relation in fellow.relations
                  if relation.target == item.target), None) not in SIBLING_FOLDS
            for fellow in fellows)
    }
    if not disputed:
        return standing_ballot
    return standing_ballot.model_copy(update={"relations": [
        item.model_copy(update={"relation": "independent"}) if item.target in disputed else item
        for item in standing_ballot.relations
    ]})
