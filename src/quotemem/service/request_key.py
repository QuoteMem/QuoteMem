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
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Annotated, Final, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.identity import ULID, ArtifactId, ContentBindingDigest, IntegrityDigest
from quotemem.core.technical_types import ContentDigest, PositiveInt
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.forget_ledger import ForgetTurnCoordinate, ForgetTurnRequestsV1

REQUEST_KEY_PURPOSE: Final = "forget-request-key"
"""The keyed-digest purpose of a request key."""
MAX_READINGS: Final = 1024
MAX_REMAINS: Final = 256
"""Remains one answer lists; the count of the last says how many more."""

RequestKey = ContentDigest
LocalState = Literal["checked", "unchecked", "hits"]
RemainKind = Literal["unchecked", "restated", "readable", "protected", "bundled", "changed"]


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


@dataclass(frozen=True, slots=True)
class _IssuedKey:
    scope_id: str
    session_id: str
    statement: ContentBindingDigest
    turn: ForgetTurnCoordinate
    read: ForgetTurnRequestsV1
    expires_at: int


class IssuedKeys:
    """The request keys the service's reads issued within one workspace: which caller each was
    issued to, for which words (a keyed digest), for which sentence of which turn and how that
    turn was read. It keeps no text, so an erasure elsewhere takes no issued key with it."""

    def __init__(self, bind: Callable[[str, object], ContentBindingDigest],
                 clock: Callable[[], int], ttl_ms: int) -> None:
        self._bind, self._clock, self._ttl_ms = bind, clock, ttl_ms
        self._lock = threading.Lock()
        self._issued: OrderedDict[RequestKey, _IssuedKey] = OrderedDict()

    def _words(self, statement: str) -> ContentBindingDigest:
        return self._bind("forget-issued-statement", statement)

    def keep(self, key: RequestKey, *, scope_id: str, session_id: str, statement: str,
             turn: ForgetTurnCoordinate, read: ForgetTurnRequestsV1) -> None:
        """Keep whom this key was issued to and for what.

        Raises:
            QuoteMemError: If the key is live for other inputs.
        """
        issued = _IssuedKey(scope_id, session_id, self._words(statement), turn, read,
                            self._clock() + self._ttl_ms)
        with self._lock:
            known = self._issued.get(key)
            if known is not None and self._clock() < known.expires_at and replace(
                    known, expires_at=issued.expires_at, read=read) != issued:
                raise QuoteMemError("binding_mismatch", "The issued request read changed")
            self._issued[key] = issued
            self._issued.move_to_end(key)
            while len(self._issued) > MAX_READINGS:
                self._issued.popitem(last=False)

    def resolve(self, key: RequestKey, *, scope_id: str, session_id: str,
                statement: str) -> tuple[ForgetTurnCoordinate, ForgetTurnRequestsV1]:
        """The sentence a key was issued for, and how its turn was read.

        Raises:
            QuoteMemError: If the key is stale, unknown, or was issued for other inputs.
        """
        with self._lock:
            known = self._issued.get(key)
            if known is not None and self._clock() >= known.expires_at:
                self._issued.pop(key)
                known = None
        if known is None or (known.scope_id, known.session_id, known.statement) != (
                scope_id, session_id, self._words(statement)):
            raise QuoteMemError("binding_mismatch",
                                "Prepare requires a matching read of the original message")
        return known.turn, known.read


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
