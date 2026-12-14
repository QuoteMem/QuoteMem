"""The forget verification kernel's records and entry points.

The kernel answers one question for a forget plan: does any byte the plan took remain readable?
It records the plan's needles (the exact bytes it takes) at the prepare, sealed, and at the
confirm scans every registered surface in a fixed set of decoded views. A rule may only add
needles or force a remain; no rule can clear a hit. The types here are the frozen interface;
`install` connects the kernel to the forget sequence's hooks.

Every closed set is an enum; a record field of an enum type also accepts its value as a string.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import TYPE_CHECKING, Annotated, Final, Literal

from pydantic import ConfigDict, Field

from quotemem.store.metadata import OpaqueIdSpec, StrictModel

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import ForgetHooks


class NeedleClass(StrEnum):
    """``S``: any readable copy is a remain. ``G``: a copy may be about something else."""

    S = "S"
    G = "G"


class NeedleKind(StrEnum):
    """Where a needle's bytes come from: a withheld or quoted span, a taken statement, a name
    row, a registered secret, a typed value, a part of a name row or secret value, or the
    request itself."""

    SPAN = auto()
    STATEMENT = auto()
    NAME = auto()
    SECRET = auto()
    VALUE = auto()
    SUB = auto()
    REQUEST = auto()
    """The user's own request text: never looked for."""


class ValueType(StrEnum):
    """How a matcher reads a value, including a short code or a currency-anchored amount."""

    TEXT = auto()
    AMOUNT = auto()
    CURRENCY_AMOUNT = auto()
    DATE = auto()
    SHORT_CODE = auto()


class Surface(StrEnum):
    """A place a text can be read from (enforced, shadow, or plugin-local)."""

    MEMORY_HEAD = auto()
    REVISION = auto()
    EVIDENCE = auto()
    ENTITY = auto()
    ENTITY_NAME = auto()
    CANDIDATE = auto()
    EARLY_PART = auto()
    SEARCH_STATE = auto()
    RECALL_ROW = auto()
    ARTIFACT = auto()
    CONTROL = auto()
    RUN = auto()
    LLM_CACHE = auto()
    LOCAL = auto()


class RemainKind(StrEnum):
    """Why a forget is not complete: a copy in raw bytes, a copy in another written form, a
    restatement, a surface that could not be checked, a copy said after the forget,
    plugin-local state, a taken part bundled with other facts, or a protected fact."""

    EXACT = auto()
    FORM = auto()
    PARAPHRASE = auto()
    UNCHECKED = auto()
    SAID_AFTER = auto()
    LOCAL = auto()
    BUNDLED = auto()
    PROTECTED = auto()


class PublicRemainKind(StrEnum):
    """The kinds a forget answer shows."""

    UNCHECKED = auto()
    RESTATED = auto()
    READABLE = auto()
    PROTECTED = auto()
    BUNDLED = auto()


_PUBLIC_KIND: Final[dict[RemainKind, PublicRemainKind]] = {
    RemainKind.EXACT: PublicRemainKind.READABLE,
    RemainKind.FORM: PublicRemainKind.READABLE,
    RemainKind.SAID_AFTER: PublicRemainKind.READABLE,
    RemainKind.LOCAL: PublicRemainKind.READABLE,
    RemainKind.PARAPHRASE: PublicRemainKind.RESTATED,
    RemainKind.UNCHECKED: PublicRemainKind.UNCHECKED,
    RemainKind.BUNDLED: PublicRemainKind.BUNDLED,
    RemainKind.PROTECTED: PublicRemainKind.PROTECTED,
}


def public_remain_kind(kind: RemainKind) -> PublicRemainKind:
    """The kind a forget answer shows for a remain of ``kind``."""
    return _PUBLIC_KIND[kind]


class Route(StrEnum):
    """How the forget was asked."""

    STATEMENT = auto()
    IN_CHAT = auto()
    BY_ID = auto()
    SECRET = auto()


MAX_ID: Final = 128
MAX_REF: Final = 1024

_Id = Annotated[str, Field(min_length=1, max_length=MAX_ID), OpaqueIdSpec("local")]
_Ref = Annotated[str, Field(min_length=1, max_length=MAX_REF), OpaqueIdSpec("local")]
_Seq = Annotated[int, Field(ge=0)]
_Class = Annotated[NeedleClass, Field(strict=False)]
_Kind = Annotated[NeedleKind, Field(strict=False)]
_Value = Annotated[ValueType, Field(strict=False)]
_Surface = Annotated[Surface, Field(strict=False)]
_Remain = Annotated[RemainKind, Field(strict=False)]


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, frozen=True)


class ConfirmContext(_Frozen):
    """One confirm of one plan.

    ``read_seq`` is the plan's read point, ``arm_seq`` its arm point (where its needles became
    active, when the order step records it) and ``fence_seq`` its apply point (its apply
    transaction).
    """

    scope: _Id
    plan_ref: _Ref
    read_seq: _Seq
    arm_seq: _Seq | None = None
    fence_seq: _Seq
    route: Annotated[Route, Field(strict=False)]


class SealedNeedleV1(_Frozen):
    """One needle as stored: its bytes sealed with AES-256-GCM, bound to plan and needle id."""

    id: _Id
    needle_class: _Class
    kind: _Kind
    value_type: _Value = ValueType.TEXT
    source_ref: _Ref
    parent_id: _Id | None = None
    nonce: Annotated[str, Field(min_length=1, max_length=64)]
    ciphertext: Annotated[str, Field(min_length=1)]


class NeedleSetV1(_Frozen):
    """A plan's needles, recorded at the prepare. ``salt`` keys the plugin's local digests."""

    version: Literal[1] = 1
    plan_ref: _Ref
    scope: _Id
    read_seq: _Seq
    salt: Annotated[str, Field(min_length=32, max_length=64)]
    needles: list[SealedNeedleV1] = []
    kept: list[_Id] = []
    """The memories the prepare's judge kept (ids only)."""
    referents: list[_Id] = []
    """The forget's referent entities (ids only)."""


@dataclass(frozen=True, slots=True)
class Needle:
    """One opened needle. It lives only in the process; its text never shows in a repr."""

    id: str
    needle_class: NeedleClass
    kind: NeedleKind
    source_ref: str
    text: str = field(repr=False)
    value_type: ValueType = ValueType.TEXT
    parent_id: str | None = None


class Hit(_Frozen):
    """One needle found on one row in one view; ``start``/``end`` are raw character offsets."""

    needle_id: _Id
    needle_class: _Class
    surface: _Surface
    row_ref: _Ref
    row_seq: _Seq
    view: Annotated[str, Field(min_length=1, max_length=32)]
    start: _Seq
    end: _Seq
    whole_run: bool = True


class Remain(_Frozen):
    """What keeps a forget from being complete. It holds ids and counts, never text."""

    surface: _Surface
    row_ref: _Ref
    kind: _Remain
    count: Annotated[int, Field(ge=1)] = 1


class Verdict(_Frozen):
    """The kernel's answer for one plan. ``clear`` holds only with no remain and nothing
    unchecked."""

    clear: bool
    remains: list[Remain] = []
    unchecked: list[_Surface] = []


class Trigger(_Frozen):
    """A rule's only say on the request: ask the kernel's owner to look at it."""

    source: _Id


class Nomination(_Frozen):
    """A rule's only say on the take: propose a memory, never decide it."""

    memory_id: _Id
    source: _Id


class NeedleSpec(_Frozen):
    """A needle a rule adds; the kernel decides its class from its bytes."""

    text: Annotated[str, Field(min_length=1, repr=False)]
    kind: _Kind
    source_ref: _Ref


class WidenNeedles(_Frozen):
    """A rule's only say on what must not remain: more needles."""

    needles: list[NeedleSpec]
    source: _Id


class ForceRemains(_Frozen):
    """A rule's only say on the verdict: these remain."""

    remains: list[Remain]
    source: _Id


class WidenTake(_Frozen):
    """Kernel-internal: withhold the exact bytes of one strict hit. No rule returns it."""

    hit: Hit


RuleRole = Trigger | Nomination | WidenNeedles | ForceRemains
"""Everything a rule may return."""


def check(ctx: ConfirmContext) -> Verdict:
    """The kernel's verdict on one confirm.

    Raises:
        RuntimeError: when the kernel is not installed on a store.
    """
    runner = _RUNNER.get(_CHECK)
    if runner is None:
        raise RuntimeError("The forget kernel is not installed")
    return runner(ctx)


_CHECK: Final = 0
_RUNNER: dict[int, Callable[[ConfirmContext], Verdict]] = {}


def install(hooks: ForgetHooks) -> None:
    """Register the kernel on the forget sequence's ``hooks``: needles at every prepare, the
    hits before the apply and the masker at the arm, and the verdict at every answering site."""
    from quotemem.forget_kernel.engine import Kernel

    kernel = Kernel()
    _RUNNER[_CHECK] = kernel.check_context
    kernel.install(hooks)
