"""One key per forget request, assigned by the service over the text it received.

A forget request is one sentence of one turn. The service names it by the session, the turn
(or, for an API call without a turn, the request id) and the sentence's UTF-8 byte range in
the text the service received, keyed under the workspace's key (`mint`). Every route of the
same request uses that key: the Add that carries the request returns it, and the plugin's
forget by statement sends it back, so the plugin never computes a byte range itself. A
request that comes without a key (an API call with no turn) gets one minted from what it sent.

A forget answer may carry, beside its own fields (`ForgetAnswerExtrasV1`): the request key,
what remains (surface, row, kind and count; never text) and the local state a
``local_state`` hook gives.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Annotated, Final, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.identity import ULID, ArtifactId, ContentBindingDigest, IntegrityDigest
from quotemem.core.technical_types import ContentDigest, PositiveInt
from quotemem.store.metadata import StrictModel

REQUEST_KEY_PURPOSE: Final = "forget-request-key"
"""The keyed-digest purpose of a request key."""
MAX_REMAINS: Final = 256
"""Remains one answer lists; the count of the last says how many more."""

RequestKey = ContentDigest
LocalState = Literal["checked", "unchecked", "hits"]
RemainKind = Literal["unchecked", "restated", "readable", "protected", "bundled", "changed"]


def mint(bind: Callable[[str, object], ContentBindingDigest], *, session_id: str,
         received_text: str, span: tuple[int, int], turn_key: str | None = None,
         request_id: str | None = None) -> ContentBindingDigest:
    """The key of the forget request at ``span`` (UTF-8 byte offsets) of ``received_text``,
    the text the service received in ``session_id``'s turn ``turn_key``, or, for an API call
    without a turn, under its ``request_id``.

    Raises:
        ValueError: Without exactly one of ``turn_key`` and ``request_id``, or for a span
            outside the text, empty, or not on character boundaries.
    """
    if (turn_key is None) == (request_id is None):
        raise ValueError("A request key names a turn or a request id, not both")
    data = received_text.encode("utf-8")
    start, end = span
    if not 0 <= start < end <= len(data):
        raise ValueError("A request key's span lies inside the received text")
    try:
        sentence = data[start:end].decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("A request key's span lies on character boundaries") from None
    del sentence
    return bind(REQUEST_KEY_PURPOSE, {
        "session": session_id,
        **({"turn": turn_key} if turn_key is not None else {"request": request_id}),
        "span": [start, end],
        "bytes": hashlib.sha256(data[start:end]).hexdigest(),
    })


class ForgetRemainV1(StrictModel):
    """One thing a forget left: the surface, the row, the kind and how many; never text."""

    model_config = ConfigDict(frozen=True)
    surface: Annotated[str, Field(min_length=1, max_length=64)]
    row_ref: Annotated[str, Field(min_length=1, max_length=256)]
    kind: RemainKind
    count: PositiveInt = 1


class ForgetAnswerExtrasV1(StrictModel):
    """Optional fields a forget by statement's or an in-chat forget's answer carries."""

    model_config = ConfigDict(frozen=True)
    request_key: Annotated[RequestKey | None, Field(exclude_if=lambda value: value is None)] = None
    remains: Annotated[list[ForgetRemainV1], Field(max_length=MAX_REMAINS,
                                                   exclude_if=lambda value: not value)] = []
    local: Annotated[LocalState | None, Field(exclude_if=lambda value: value is None)] = None


class MemoryForgetResponseV3(StrictModel):
    """A forget by memory id's answer: ``verified``, or ``incomplete`` with what remains."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[3] = 3
    status: Literal["verified", "incomplete"]
    request_digest: IntegrityDigest
    controller_run_id: Annotated[ULID | None, Field(exclude_if=lambda value: value is None)] = None
    receipt_ref: Annotated[ArtifactId | None, Field(exclude_if=lambda value: value is None)] = None
    receipt: Annotated[ForgetReceiptV3 | None, Field(exclude_if=lambda value: value is None)] = None
    """The forget's receipt; absent only when a hook refused the forget before it erased
    anything (``incomplete``)."""
    scope_state: Literal["ready", "maintenance_pending"]
    request_key: Annotated[RequestKey | None, Field(exclude_if=lambda value: value is None)] = None
    remains: Annotated[list[ForgetRemainV1], Field(max_length=MAX_REMAINS,
                                                   exclude_if=lambda value: not value)] = []
    local: Annotated[LocalState | None, Field(exclude_if=lambda value: value is None)] = None

    @model_validator(mode="after")
    def validate_status(self) -> Self:
        """Require remains exactly for an ``incomplete`` answer."""
        if (self.status == "incomplete") != bool(self.remains):
            raise ValueError("An incomplete answer, and only one, lists what remains")
        receipted = (self.controller_run_id, self.receipt_ref, self.receipt)
        if any(value is None for value in receipted) and (
                self.status == "verified" or any(value is not None for value in receipted)):
            raise ValueError("A verified answer carries its receipt; a refused one none of it")
        return self


def install(hooks: object) -> None:
    """Register the request key's hooks; registers nothing until its wiring."""
    del hooks
