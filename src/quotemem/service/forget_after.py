"""What follows every carry-out of a forget, the same for every route.

``ForgetCore`` calls `After` at one place: when the store has carried out what the votes, an
answer or an administrator asked for, and before the request's record ends. A route (chat,
tagged, plugin, MCP, console, terminal, direct, nobody there) calls no step itself and cannot
leave one out.

A step reads the store as it is now and says what it found (`Found`). It never widens what was
asked: what it takes, it takes by `forget_enforce.enforce`, whose list the store proves from
its rows, and what still tells the fact and may not be taken is named in ``left``. The reply
says "forgotten" only when every step finished and named nothing. A step that cannot finish
(the provider does not answer) undoes nothing and is named in ``unfinished``.

To add a step: write a function from `CarriedOut` to `Found` and name it in
``StatementForget.after_steps``. The steps run in that order, each on what the ones before it left.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from quotemem.core.errors import QuoteMemError
from quotemem.forget.request_record import UNFINISHED
from quotemem.forget.seams import OutcomeRow
from quotemem.forget_kernel.api import PublicRemainKind

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.forget_consent import AdminKind
    from quotemem.core.query import ScopeV1
    from quotemem.forget.request_record import ForgetRequestV1, Stop
    from quotemem.providers.auth import PrincipalGrant

STILL_MENTIONS: Final = "still_mentions"
"""The reason of a row or a message in ``left``."""
OWN_DAY: Final = PublicRemainKind.OWN_DAY.value
"""The reason of a row that only gives the day of what went as the day of another fact."""
_OWN_ACTS: Final[frozenset[AdminKind | None]] = frozenset({"enforce", "replay"})
"""What a step itself asks the store for (``forget_enforce``): no step follows it."""


@dataclass(frozen=True, slots=True)
class CarriedOut:
    """One carry-out that just ended, as a step reads it."""

    scope: ScopeV1
    grant: PrincipalGrant
    session_id: str
    record: ForgetRequestV1
    """The request with its words, units and votes; ``runs`` holds the Runs of its forgets. An
    administrator's act has its kind in ``record.admin_kind`` and no words."""
    taken: frozenset[int]
    """The numbers carried out now."""
    receipts: tuple[str, ...] = ()
    before: object = None
    """What ``before`` read when nothing was carried out yet (``forget_last.look_before``)."""


@dataclass(frozen=True, slots=True)
class Found:
    """What one step found, and what it did about it."""

    memory_ids: tuple[str, ...] = ()
    """Memories it took."""
    withheld: tuple[QuoteSpanV1, ...] = ()
    """Sentences it withheld."""
    left: tuple[OutcomeRow, ...] = ()
    """What still tells the fact (`memory_left`, `message_left`)."""
    matches: tuple[str, ...] = field(default=(), repr=False)
    """Spellings that may be the asked name: offered, never taken."""
    stop: Stop | None = None
    """Why it could not look to the end: nothing says whether something tells the fact."""


def memory_left(memory_id: str, revision_id: str, statement: str) -> OutcomeRow:
    """A memory that still tells the fact."""
    return OutcomeRow(0, memory_id, revision_id, "whole", statement, reason=STILL_MENTIONS)


def message_left(evidence_id: str, text: str, span: QuoteSpanV1 | None = None) -> OutcomeRow:
    """A message, by its Evidence part, that still tells the fact in its readable ``text``,
    with the bytes that tell it where they are known."""
    return OutcomeRow(0, "", "", "sentence", text, reason=STILL_MENTIONS, message=evidence_id,
                      span=span)


type Step = Callable[[CarriedOut], Found]


@dataclass(frozen=True, slots=True)
class Followed:
    """What every step found, by its name."""

    found: Mapping[str, Found] = MappingProxyType({})
    unfinished: tuple[str, ...] = ()

    @property
    def left(self) -> tuple[OutcomeRow, ...]:
        """Each row and each place of a message once, however many steps named it."""
        rows: dict[tuple[object, ...], OutcomeRow] = {}
        for row in (row for found in self.found.values() for row in found.left):
            key = (row.memory_id, "" if row.memory_id else row.message or row.revision_id,
                   row.span)
            if row.reason != OWN_DAY or key not in rows:
                rows[key] = row
        return tuple(rows.values())

    @property
    def matches(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            name for found in self.found.values() for name in found.matches))

    @property
    def stop(self) -> Stop | None:
        return UNFINISHED if self.unfinished else next(
            (found.stop for found in self.found.values() if found.stop), None)

    @property
    def clean(self) -> bool:
        return not self.left and self.stop is None


@dataclass(frozen=True, slots=True)
class After:
    """The steps, in order."""

    steps: Mapping[str, Step] = MappingProxyType({})

    def __call__(self, act: CarriedOut) -> Followed:
        if act.record.admin_kind in _OWN_ACTS:
            return Followed()
        found: dict[str, Found] = {}
        unfinished: list[str] = []
        for name, step in self.steps.items():
            try:
                found[name] = step(act)
            except QuoteMemError:
                # The forget itself is done and stays done: the reply only stops short of
                # "forgotten".
                unfinished.append(name)
        return Followed(MappingProxyType(found), tuple(unfinished))


NOTHING_AFTER: Final = After()
