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
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Final, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from quotemem.core.forget import MAX_REMAINS as MAX_REMAINS
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget import ForgetRemainV1 as ForgetRemainV1
from quotemem.core.forget import RemainKind as RemainKind
from quotemem.core.identity import ULID, ArtifactId, ContentBindingDigest, IntegrityDigest
from quotemem.core.technical_types import ContentDigest
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.forget_ledger import ForgetTurnCoordinate, ForgetTurnRequestsV1

REQUEST_KEY_PURPOSE: Final = "forget-request-key"
"""The keyed-digest purpose of a request key."""
RequestKey = ContentDigest
LocalState = Literal["checked", "unchecked", "hits"]


def mint(bind: Callable[[str, object], ContentBindingDigest], *, session_id: str,
         received_text: str, span: tuple[int, int], turn_key: str | None = None,
         request_id: str | None = None, scope_id: str = "", previous: str = "",
         ) -> ContentBindingDigest:
    """Bind one request to the scope, its source messages and its sentence byte range.

    The client session and either its turn key or its direct operation id identify this input.
    The source digests cover the full message and the previous message offered to the read.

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
        "scope": scope_id,
        "session": session_id,
        **({"turn": turn_key} if turn_key is not None else {"request": request_id}),
        "span": [start, end],
        "message": hashlib.sha256(data).hexdigest(),
        "previous": hashlib.sha256(previous.encode("utf-8")).hexdigest(),
    })


def prepare_binding(
    bind: Callable[[str, object], ContentBindingDigest], *, scope_id: str,
    user_id: str, session_id: str, statement: str,
) -> ContentBindingDigest:
    """Bind the authorized input that can rejoin a prepared request after a restart."""
    return bind("forget-keyed-prepare", [scope_id, user_id, session_id, statement])


def turn_context(
    bind: Callable[[str, object], ContentBindingDigest], turn: str, previous: str,
) -> ContentBindingDigest:
    """Bind the previous message offered with one authenticated current turn."""
    digest = hashlib.sha256(previous.encode("utf-8")).hexdigest()
    return bind("forget-turn-context", [turn, digest])


MAX_EARLY_READS: Final = 1024
"""How many of these wait in one process; the oldest goes first."""


@dataclass(frozen=True, slots=True)
class EarlyRead:
    """A request read before its user had anything stored: no record can be kept of it yet."""

    scope_id: str
    session_id: str
    principal_id: str
    prepare_binding: ContentBindingDigest
    """Who may prepare it and with which words (``core.identity.prepare_binding``)."""
    turn: ForgetTurnCoordinate
    read: ForgetTurnRequestsV1
    sealed_text: str = field(repr=False)
    expires_at: int


class EarlyReads:
    """The requests of users nothing was ever stored for, until their first Add.

    A plugin reads a message before it stores the turn before it. In a person's very first
    conversation that read comes before the user exists, so the store can hold no record of
    it. It waits here, its text sealed, and the first prepare after the Add writes the record.
    """

    def __init__(self, clock: Callable[[], int], ttl_ms: int) -> None:
        self._clock, self._ttl_ms = clock, ttl_ms
        self._lock = threading.Lock()
        self._reads: OrderedDict[RequestKey, EarlyRead] = OrderedDict()

    def keep(self, key: RequestKey, read: Callable[[int], EarlyRead]) -> None:
        """Keep a read for the key it issued; ``read`` is given when it expires."""
        found = read(self._clock() + self._ttl_ms)
        with self._lock:
            self._reads[key] = found
            self._reads.move_to_end(key)
            while len(self._reads) > MAX_EARLY_READS:
                self._reads.popitem(last=False)

    def take(self, key: RequestKey, *, scope_id: str, session_id: str, principal_id: str,
             prepare_binding: ContentBindingDigest) -> EarlyRead | None:
        """The read this key was issued by, for the caller and the words it was issued for."""
        with self._lock:
            found = self._reads.get(key)
            if found is None or self._clock() >= found.expires_at:
                self._reads.pop(key, None)
                return None
            if (found.scope_id, found.session_id, found.principal_id, found.prepare_binding) != (
                    scope_id, session_id, principal_id, prepare_binding):
                return None
            return self._reads.pop(key)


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
