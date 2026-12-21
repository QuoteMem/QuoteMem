"""What was stored after a forget and tells the forgotten fact again: found by a check, taken
by one administrator's act per tombstone.

A check (``StatementForget``'s relearn check after every Add, the check of what other Adds
stored while a forget ran, a rebuild's replay) only finds and judges. It says which memories
and sentences tell which tombstone again (`Restatement`) and which Adds they came from. Taking
them is `enforce`: one `ForgetCore.admin` act per tombstone, bound to those Adds. The store
computes the list itself and keeps only what its rows prove, so a check that names an older
memory, or bytes of another message, takes nothing of them:

- a memory goes only when it began with those Adds: no version of it cites anything older, or
  it was first written after the person asked, by an Add that was still being read then;
- a sentence goes only when it is one of those Adds' own.

An older memory an Add changed is therefore never taken here. It says again what it said before
that Add (`Enforced.restored`), and one that cannot is named (`Enforced.left`).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, Final

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import PART_WHOLE
from quotemem.core.forget_state import MAX_RESTATING_SPANS
from quotemem.forget.request_record import AdminFacts
from quotemem.forget.units import subtract_spans
from quotemem.service.forget_core import Carry

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.forget_consent import AdminKind
    from quotemem.core.forget_state import ForgetSeedV1
    from quotemem.core.query import ScopeV1
    from quotemem.forget.seams import Outcome
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_core import ForgetCore

type AddKey = tuple[str, str]
"""(session id, request id) of one Add."""

ENFORCE: Final = "enforce"
REPLAY: Final = "replay"
_REFUSED: Final = "consent_refused"


@dataclass(frozen=True, slots=True)
class Restatement:
    """What tells one tombstone's fact again."""

    tombstone_id: str
    """Empty for the words of ``request``, which kept none: the act writes it."""
    seed: ForgetSeedV1
    """The tombstone as the seed of a forget of sentences alone: the same tombstone, with the
    reply echoes a review paired with it."""
    at: int
    """The time the fact was forgotten from. What the person told again after it stays."""
    memory_ids: tuple[str, ...] = ()
    spans: tuple[QuoteSpanV1, ...] = ()
    request: str | None = None
    """The person's request (its record's id) whose words are told again."""


@dataclass(frozen=True, slots=True)
class Enforced:
    """What the acts of one check did, by committed rows."""

    memory_ids: tuple[str, ...] = ()
    withheld: tuple[QuoteSpanV1, ...] = ()
    """The sentences of the acts that were carried out."""
    left: tuple[str, ...] = ()
    """Memories a check named that no act took: older than the Adds it was bound to, or
    refused by the owner. They still tell the fact."""
    calls: int = 0
    """The judge calls the check made."""
    open: tuple[QuoteSpanV1, ...] = ()
    """Sentences a check named that no act took: they still show."""
    receipts: tuple[str, ...] = field(default=())
    restored: tuple[str, ...] = ()
    """Older memories that say again what they said before those Adds changed them."""

    @property
    def changed(self) -> bool:
        return bool(self.memory_ids or self.withheld or self.restored)


def enforce(
    core: ForgetCore, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *,
    session_id: str, found: Sequence[Restatement], adds: Collection[AddKey], calls: int = 0,
    kind: AdminKind = ENFORCE,
) -> Enforced:
    """Take what a check found, one act per tombstone, bound to the Adds it read.

    Running it again finds nothing left to take: a memory that is gone and a sentence that is
    withheld prove nothing any more.

    Raises:
        QuoteMemError: What the carry-out raises. The acts before it stay done.
    """
    taken: dict[str, None] = {}
    restored: dict[str, None] = {}
    named: dict[str, None] = {}
    withheld: list[QuoteSpanV1] = []
    nominated: list[QuoteSpanV1] = []
    receipts: list[str] = []
    bound = tuple(sorted(set(adds)))
    for entry in found:
        memory_ids = tuple(key for key in dict.fromkeys(entry.memory_ids) if key not in taken)
        named.update(dict.fromkeys(memory_ids))
        # The memories go in the first act with the first page of sentences, as one forget.
        pages = [tuple(page) for page in batched(
            dict.fromkeys(entry.spans), MAX_RESTATING_SPANS)] or [()]
        for position, page in enumerate(pages):
            ids = memory_ids if position == 0 else ()
            if not ids and not page:
                continue
            outcome = act(core, scope, authorize(), session_id=session_id, kind=kind,
                          facts=AdminFacts(memory_ids=ids, spans=page, adds=bound,
                                           tombstone_ids=(entry.tombstone_id,)
                                           if entry.tombstone_id else (),
                                           request=entry.request),
                          seed=entry.seed, enforces=entry.at)
            nominated.extend(page)
            if outcome is None:
                continue
            taken.update(dict.fromkeys(
                row.memory_id for row in outcome.done if row.change == PART_WHOLE))
            restored.update(dict.fromkeys(
                row.memory_id for row in outcome.done if row.change != PART_WHOLE))
            if outcome.changed is not None:
                withheld.extend(outcome.changed.withheld)
            elif outcome.receipts and outcome.state == "forgotten":
                # Legacy owners report only whole-page success. Partial
                # receipts without committed intervals close no ranges.
                withheld.extend(page)
            receipts += outcome.receipts
    return Enforced(tuple(taken), tuple(withheld), tuple(
        key for key in named if key not in taken and key not in restored), calls,
        subtract_spans(nominated, withheld), tuple(receipts), tuple(restored))


def act(core: ForgetCore, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str,
        kind: AdminKind, facts: AdminFacts, seed: ForgetSeedV1 | None,
        enforces: int | None) -> Outcome | None:
    """One administrator's act, or None when no row of the store proves what was named."""
    try:
        return core.admin(scope, grant, kind, facts, session_id=session_id,
                          carry=Carry(seed=seed, enforces=enforces))
    except QuoteMemError as error:
        if error.code != _REFUSED:
            raise
        return None
