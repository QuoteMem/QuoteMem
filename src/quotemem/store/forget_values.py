"""The vectors of a tombstone's values, sealed in a Control of their own.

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
"""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Final

from pydantic import Field

from quotemem.core.entities import SealedBytesV1
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.withheld_bytes import WithheldSeal
    from quotemem.store.writer import Writer

VALUES_FAMILY: Final = "forget_values"
"""The Control family of a tombstone's value vectors: ``forget_values:{scope}:{tombstone}``."""
MAX_VALUES: Final = 8
"""Value vectors one tombstone keeps, one per fact of its statement."""


class ForgetValuesV1(StrictModel):
    """A tombstone's value vectors as the store keeps them.

    Attributes:
        space: The embedding space they are in.
        count: How many vectors the sealed bytes hold, each of the same length.
        sealed: The vectors as little-endian 32-bit floats, one after another, sealed for the
            Control's key (`values_key`).
    """

    space: Annotated[str, Field(min_length=1, max_length=256)]
    count: Annotated[int, Field(ge=1, le=MAX_VALUES)]
    sealed: SealedBytesV1


def values_key(scope_id: str, tombstone_id: str) -> str:
    """The Control key of a tombstone's value vectors."""
    return f"{VALUES_FAMILY}:{scope_id}:{tombstone_id}"


def sealed_values(seal: WithheldSeal, scope_id: str, tombstone_id: str, space: str,
                  vectors: Sequence[Sequence[float]]) -> ForgetValuesV1:
    """A tombstone's value vectors sealed for its Control (`values_key`)."""
    packed = b"".join(struct.pack(f"<{len(vector)}f", *vector) for vector in vectors)
    return ForgetValuesV1(space=space, count=len(vectors), sealed=SealedBytesV1.model_validate(
        seal.seal_bytes(values_key(scope_id, tombstone_id).encode(), packed)))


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
    return opened_values(writer.withheld_seal(), scope_id, tombstone_id, row["value"])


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
    size = len(floats) // value.count
    return value.space, [floats[at * size:(at + 1) * size] for at in range(value.count)]
