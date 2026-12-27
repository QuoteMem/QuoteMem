"""The vectors of a tombstone's values and its sealed translation index.

When a forget gets a dictionary reply, only keyed digests of alternate forms and
relation words survive. They share the vectors' lifetime, with a distinct seal for
the index. The old-message check opens the index alone before any provider call.

A forget embeds what each statement it tombstones states as its values
(``forget_admission.value_phrases``) before it answers, and keeps the vectors in
``forget_values:{scope}:{tombstone}`` (`values_key`), sealed under the store's key for that
key, in the transaction that writes the tombstone (``ForgetOwner._apply_effects``). A later
text that says a value in other words is read against them (``forget_admission.value_near``).
They are never read but by that check and an export, which seals them in its journal with the
tombstone's statement (``quotemem.agent.journal``) so a rebuild in the same space keeps them
instead of embedding the values again (``ForgetOwner.carry_seed_values``); they are never sent.
A privacy erase that deletes the tombstone deletes them in the same transaction
(``Writer.apply_privacy_erase``). A tombstone without one (written before they were kept, by a
forget resumed after a restart, or by a rebuild into another space) has no values.

A forget of sentences writes the words of a request ("the old address") as well as what a
memory said ("Boris is the user's neighbour.", in every rebuild). Its tombstone says here which
of the two its words are (`ForgetValuesV1.stated`, `memory_said`).
The deletion of a message or conversation writes here that nobody asked to forget what its
tombstones say (`ForgetValuesV1.with_message`, `went_with_message`).
"""

from __future__ import annotations

import secrets
import struct
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Annotated, Final, Self

from pydantic import Field, TypeAdapter, model_validator

from quotemem.core.entities import SealedBytesV1
from quotemem.core.forget_forms import FormIndexV1
from quotemem.core.forget_gate import GateRecord
from quotemem.core.statement import statement_digest
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.core.forget_parts import Parts, Wish
    from quotemem.store.withheld_bytes import WithheldSeal
    from quotemem.store.writer import Writer

VALUES_FAMILY: Final = "forget_values"
"""The Control family of a tombstone's value vectors: ``forget_values:{scope}:{tombstone}``."""
MAX_VALUES: Final = 8
"""Value vectors one tombstone keeps, one per fact of its statement."""


type GateSet = dict[tuple[str, str], GateRecord]
_ACTIVE: ContextVar[GateSet | None] = ContextVar("forget_parts", default=None)
_INDEXES = TypeAdapter(dict[str, FormIndexV1])


@contextmanager
def part_gates(wish: Wish, rows: tuple[Parts, ...]) -> Iterator[None]:
    """Carry only the selected fingerprints across the apply call.

    Match both the bound entity and revision text. A related version or a
    collateral deletion cannot inherit the gate of the selected head.
    """
    from quotemem.ingestion.part_gate import compile_gate

    gates = compile_gate(wish, rows)
    active = {(row.bearer, statement_digest(row.statement)): gates[row.memory_id]
              for row in rows if row.memory_id in gates}
    token = _ACTIVE.set(active)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def _binding(scope: str, worker: str) -> bytes:
    return f"admitting-gates:{scope}:{worker}".encode()


def freeze_gates(seal: WithheldSeal, scope: str, worker: str,
                 stones: Mapping[tuple[str, str], str], created: set[str],
                 forms: Mapping[str, FormIndexV1 | None], *,
                 asked_at: int | None = None) -> SealedBytesV1 | None:
    """Freeze only the indexes that this transaction is about to install."""
    indexes: dict[str, FormIndexV1] = {}
    gates = _ACTIVE.get() or {}
    for pair, stone in stones.items():
        if stone not in created:
            continue
        index = forms.get(pair[1])
        if (record := gates.get(pair)) is not None:
            index = index or FormIndexV1(key=record.key, values={}, relations={})
            index = index.model_copy(update={"gate": record})
        if asked_at is not None:
            index = index or FormIndexV1(key=secrets.token_hex(32), values={}, relations={})
            index = index.model_copy(update={"asked_at": asked_at})
        if index is not None and index.local:
            indexes[stone] = index
    if not indexes:
        return None
    return SealedBytesV1.model_validate(seal.seal_bytes(
        _binding(scope, worker), _INDEXES.dump_json(indexes)))


def thaw_gates(seal: WithheldSeal, scope: str, worker: str,
               sealed: SealedBytesV1 | None) -> dict[str, FormIndexV1]:
    """Recover the admitting fence without re-reading a wish or contacting a provider."""
    if sealed is None:
        return {}
    return _INDEXES.validate_json(seal.open_bytes(
        _binding(scope, worker), sealed.model_dump(), "A sealed forget gate failed authentication"))


class ForgetValuesV1(StrictModel):
    """A tombstone's value vectors as the store keeps them.

    Attributes:
        space: The embedding space they are in.
        count: How many vectors the sealed bytes hold, each of the same length.
        sealed: The vectors as little-endian 32-bit floats, one after another, sealed for the
            Control's key (`values_key`).
        forms: Keyed translation index, sealed separately when present.
        stated: Whether the tombstone of a forget of sentences holds what a memory said.
        with_message: Whether the deletion of a message or conversation left the tombstone.
    """

    space: Annotated[str, Field(min_length=1, max_length=256)]
    count: Annotated[int, Field(ge=0, le=MAX_VALUES)]
    sealed: SealedBytesV1
    forms: SealedBytesV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    with_message: bool = Field(default=False, exclude_if=lambda value: not value)
    stated: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def require_content(self) -> Self:
        """An empty vector set is valid only with a sealed assertion index or the word of what
        the tombstone holds."""
        if not self.count and self.forms is None and not (self.stated or self.with_message):
            raise ValueError("Missing sealed assertion index")
        return self


def values_key(scope_id: str, tombstone_id: str) -> str:
    """The Control key of a tombstone's value vectors."""
    return f"{VALUES_FAMILY}:{scope_id}:{tombstone_id}"


def sealed_values(seal: WithheldSeal, scope_id: str, tombstone_id: str, space: str,
                  vectors: Sequence[Sequence[float]],
                  forms: FormIndexV1 | None = None, *,
                  stated: bool = False, with_message: bool = False) -> ForgetValuesV1:
    """A tombstone's value vectors sealed for its Control (`values_key`)."""
    packed = b"".join(struct.pack(f"<{len(vector)}f", *vector) for vector in vectors)
    key = values_key(scope_id, tombstone_id).encode()
    return ForgetValuesV1(
        space=space, count=len(vectors),
        sealed=SealedBytesV1.model_validate(seal.seal_bytes(key, packed)),
        forms=None if forms is None else SealedBytesV1.model_validate(
            seal.seal_bytes(key + b":forms", forms.model_dump_json().encode())),
        stated=stated, with_message=with_message,
    )


def memory_said(writer: Writer, scope_id: str, tombstone_id: str) -> bool:
    """Whether the tombstone of a forget of sentences holds what a memory said, and not the
    words of a request. One written without this word says False: then its grammar decides
    (``relearn.only_names``), so that a request goes on hiding what tells of its thing."""
    row = writer.get_control(values_key(scope_id, tombstone_id))
    return row is not None and bool(row["value"].get("stated"))


def went_with_message(writer: Writer, scope_id: str, tombstone_id: str) -> bool:
    """Whether the deletion of a message or conversation left a tombstone. One without the word
    was asked for: what it names stays hidden."""
    row = writer.get_control(values_key(scope_id, tombstone_id))
    return row is not None and bool(row["value"].get("with_message"))


def stored_forms(writer: Writer, scope_id: str, tombstone_id: str) -> FormIndexV1 | None:
    """Read only the keyed index, without unpacking any vectors."""
    row = writer.get_control(values_key(scope_id, tombstone_id))
    if row is None or not row["value"].get("forms"):
        return None
    return opened_forms(writer.withheld_seal(), scope_id, tombstone_id, row["value"])


def opened_forms(seal: WithheldSeal, scope_id: str, tombstone_id: str,
                 stored: Mapping[str, object]) -> FormIndexV1 | None:
    """Authenticate the index separately from the vectors, under its own associated data."""
    forms = ForgetValuesV1.model_validate(stored).forms
    if forms is None:
        return None
    key = values_key(scope_id, tombstone_id).encode() + b":forms"
    return FormIndexV1.model_validate_json(seal.open_bytes(
        key, forms.model_dump(), "A tombstone's sealed forms failed authentication"))


def stored_values(writer: Writer, scope_id: str, tombstone_id: str,
                  ) -> tuple[str, list[tuple[float, ...]]] | None:
    """A tombstone's value vectors and their space, opened for the value check alone; None
    when it keeps none.

    Raises:
        QuoteMemError: ``parity_mismatch`` when the sealed bytes fail authentication (edited,
            moved to another tombstone or sealed under another key).
    """
    row = writer.get_control(values_key(scope_id, tombstone_id))
    if row is None:
        return None
    opened = opened_values(writer.withheld_seal(), scope_id, tombstone_id, row["value"])
    return opened if opened[1] else None


def opened_values(seal: WithheldSeal, scope_id: str, tombstone_id: str,
                  stored: Mapping[str, object]) -> tuple[str, list[tuple[float, ...]]]:
    """The value vectors and space of a tombstone's stored Control value (`ForgetValuesV1`),
    opened with the store's ``seal``.

    Raises:
        QuoteMemError: ``parity_mismatch`` when the sealed bytes fail authentication.
    """
    key = values_key(scope_id, tombstone_id)
    value = ForgetValuesV1.model_validate(stored)
    raw = seal.open_bytes(key.encode(), value.sealed.model_dump(),
                          "A tombstone's sealed values failed authentication")
    floats = struct.unpack(f"<{len(raw) // 4}f", raw)
    if not value.count:
        return value.space, []
    size = len(floats) // value.count
    return value.space, [floats[at * size:(at + 1) * size] for at in range(value.count)]
