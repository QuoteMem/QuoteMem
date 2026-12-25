"""The line that a request to a model provider leaves in the log of the service.

One request is one call of an adapter; its repeated sends are part of it. The adapter opens it
(`calling`) and says how it ended, the transport's accounting names each send and what came of
it, and the agent's routing the provider that got it. It holds numbers and words of the program
only: no prompt, answer, address, key or text of an error is handed to it.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from quotemem.core import service_log
from quotemem.core.provider_diagnostics import ProviderAttemptV1, ProviderSchemaReason


@dataclass(slots=True)
class ModelCall:
    """What the line of one request will say.

    Attributes:
        name: The contract its reply answers, ``embedding`` or ``assistant``.
        model: The model name sent; the log writes only a listed one.
        provider: The provider's settings name or ``local``; None without the agent's routing.
        refused: Why the routing let the latest send go nowhere.
        failure: Why the latest send failed.
        earlier: Why the sends before it failed.
        estimated: Whether the routing filled in the tokens of the latest reply.
    """

    name: str
    model: str
    provider: str | None = None
    refused: str | None = None
    failure: str | None = None
    earlier: list[str] = field(default_factory=list[str])
    sends: int = 0
    retries: int = 0
    status: int | None = None
    timeout: str | None = None
    unreached: bool = False
    tokens_in: int | None = None
    tokens_out: int | None = None
    estimated: bool = False
    began: float = field(default_factory=time.monotonic)

    def sending(self) -> None:
        """A send begins; after a failed one it is a retry."""
        self.retries += self.failure is not None
        self._set_aside()
        self.sends += 1

    def _set_aside(self) -> None:
        """Keep why the latest send failed: something else follows it."""
        if self.failure is not None:
            self.earlier.append(self.failure)
        self.failure = self.refused = self.status = self.timeout = None
        self.unreached = self.estimated = False

    def sent(self, attempt: ProviderAttemptV1) -> None:
        """What came of the send."""
        status = None if self.refused is not None else attempt.status_code
        self.status, self.timeout = status, attempt.timeout_phase
        self.unreached = attempt.unreached
        if attempt.outcome != "response":
            refusal = attempt.schema_refusal
            self.failure = self.refused or (
                f"http_{status}" if status is not None and not 200 <= status <= 299
                else attempt.outcome if refusal is None else refusal.reason)

    def used(self, tokens_in: int | None, tokens_out: int | None) -> None:
        """The tokens one reply reported, a refused one too, as the provider bills it."""
        if self.estimated:
            return
        if tokens_in is not None:
            self.tokens_in = (self.tokens_in or 0) + tokens_in
        if tokens_out is not None:
            self.tokens_out = (self.tokens_out or 0) + tokens_out

    def unusable(self, why: ProviderSchemaReason | None) -> None:
        """Why the reply is no whole answer, whatever is done with it; None for one that is."""
        self.failure = why

    def answered(self) -> None:
        """The request has its reply."""
        self._write(failed=self.failure is not None, provider_error=self.failure)

    def failed(self, how: str) -> None:
        """No usable answer came: ``how`` the provider failed, unless the routing refused."""
        if self.refused is None:
            self._write(failed=True, provider_error=how)
        else:
            self._write(failed=True, code=self.refused)

    def left(self, code: str) -> None:
        """Whoever asked waits no longer: a stop, or no time or send is left. That is a
        failure when the latest send had failed, and none when it was still on its way."""
        failed = self.failure is not None
        self._set_aside()
        self._write(failed=failed, code=code)

    def broke(self, error: BaseException) -> None:
        """The program refused the answer, or failed itself."""
        self._write(failed=True, error=error)

    def _write(self, *, failed: bool, provider_error: str | None = None,
               code: str | None = None, error: BaseException | None = None) -> None:
        if self.sends:
            service_log.model_call(
                call=self.name, provider=self.provider, model=self.model, failed=failed,
                ms=round((time.monotonic() - self.began) * 1000),
                provider_error=provider_error,
                provider_status=self.status if failed else None, code=code,
                timeout=self.timeout, unreached=self.unreached, tokens_in=self.tokens_in,
                tokens_out=self.tokens_out, retries=self.retries, earlier=tuple(self.earlier),
                error=error)


_OPEN: ContextVar[ModelCall | None] = ContextVar("quotemem_model_call", default=None)


@contextmanager
def calling(name: str, model: str) -> Iterator[ModelCall]:
    """The request this context sends until the block ends."""
    call = ModelCall(name, model)
    token = _OPEN.set(call)
    try:
        yield call
    finally:
        _OPEN.reset(token)


def routed(provider: str, model: str) -> None:
    """The open request goes to this provider's model."""
    call = _OPEN.get()
    if call is not None:
        call.provider, call.model = provider, model


def resent(why: str, *, tokens_in: int | None = None, tokens_out: int | None = None) -> None:
    """The routing itself sends the open request once more: ``why`` the reply it had was of no
    use, and the tokens that reply reported."""
    call = _OPEN.get()
    if call is not None:
        call.retries += 1
        call.earlier.append(why)
        call.used(tokens_in, tokens_out)


def estimated() -> None:
    """The reply to the open request reported no tokens; the routing filled in its estimate."""
    call = _OPEN.get()
    if call is not None:
        call.estimated = True


def refused(code: str) -> None:
    """The routing refused the open request here, so no provider got it."""
    call = _OPEN.get()
    if call is not None:
        call.refused = code
