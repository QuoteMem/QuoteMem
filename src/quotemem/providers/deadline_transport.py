"""Cancel and join HTTP work within its existing executor thread."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any

import httpx

from quotemem.core.errors import QuoteMemError
from quotemem.core.provider_diagnostics import ProviderFailureDetailV1
from quotemem.core.request_budget import RequestBudget
from quotemem.store.writer_mutex import ProgressCancellation

type AsyncClientFactory = Callable[[], httpx.AsyncClient]


class ProviderDeadlineExpired(QuoteMemError):
    """The owned HTTP wall timer expired; parent cancellation is a different event."""

    def __init__(self) -> None:
        super().__init__("delivery_busy", "The owned provider deadline expired")
        self.diagnostics: ProviderFailureDetailV1 | None = None


def check_wait(budget: RequestBudget | None, stop: ProgressCancellation | None) -> None:
    """A service stop ends the provider wait without changing the caller's budget."""
    if budget is not None:
        budget.check()
    if stop is not None and stop.cancelled:
        raise QuoteMemError("delivery_busy", "The service stopped the provider call")


def post_with_budget(
    factory: AsyncClientFactory,
    budget: RequestBudget | None,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float | httpx.Timeout,
    *, parent: RequestBudget | None = None,
    extensions: dict[str, Any] | None = None,
    stop: ProgressCancellation | None = None,
) -> httpx.Response:
    """Use a local event loop and close the actual HTTP request before returning.

    The caller's existing worker owns this loop; no detached provider thread is
    introduced. Phase inactivity settings retain their original binding. The
    request budget, when present, bounds the entire send, headers and body, even when a
    peer keeps an inactivity timer alive by sending occasional bytes. Client
    cleanup is joined separately and is never reported complete from a timeout.
    """
    check_wait(budget, stop)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise QuoteMemError("unsupported_variant", "Bounded sync provider needs its owned worker")

    async def send() -> httpx.Response:
        async with factory() as client:
            check_wait(budget, stop)
            loop = asyncio.get_running_loop()
            deadline = asyncio.timeout(budget.remaining() if budget is not None else None)
            observed_extensions = extensions
            if extensions is not None and "aml_judge_attempt" in extensions:
                observed_extensions = {**extensions,
                                       "aml_judge_deadline_expired": deadline.expired}

            async def post() -> httpx.Response:
                response = await client.post(
                    url, json=payload, headers=headers, timeout=timeout_seconds,
                    extensions=observed_extensions,
                )
                # The waiter can wake after both events. Order the stop at reply completion.
                check_wait(None, stop)
                return response

            pending = asyncio.create_task(post())
            interrupted: asyncio.Future[None] = loop.create_future()

            def cancel() -> None:
                # A stop callback can outlive its subscription when a reply wins the race.
                try:
                    loop.call_soon_threadsafe(interrupted.cancel)
                except RuntimeError:
                    if not loop.is_closed():
                        raise

            try:
                with ExitStack() as notifications:
                    if budget is not None:
                        notifications.enter_context(budget.on_cancel(cancel))
                        if parent is not None:
                            notifications.enter_context(parent.on_cancel(budget.cancel))
                    if stop is not None:
                        notifications.enter_context(stop.on_cancel(cancel))
                    check_wait(budget, stop)
                    # Expiring the wait must never cancel the transport during its cleanup.
                    async with deadline:
                        await asyncio.wait(
                            (pending, interrupted), return_when=asyncio.FIRST_COMPLETED,
                        )
                    if not pending.done():
                        check_wait(budget, stop)
                    response = pending.result()
            except TimeoutError:
                if budget is not None and deadline.expired():
                    # Event-loop deadlines can fire before a lower-resolution
                    # monotonic clock advances. Retain the actual timer outcome
                    # instead of leaking TimeoutError or starting another send.
                    if parent is not None and parent.deadline <= budget.deadline:
                        parent.cancel()
                    budget.cancel()
                    if extensions is not None and "aml_judge_attempt" in extensions:
                        raise ProviderDeadlineExpired from None
                    budget.check()
                raise
            except asyncio.CancelledError:
                check_wait(budget, stop)
                raise
            finally:
                interrupted.cancel()
                if not pending.done() and not pending.cancelling():
                    pending.cancel()
                # Awaiting cancellation acknowledges the actual transport; the
                # client context then closes before this worker returns.
                await asyncio.gather(pending, return_exceptions=True)
            if budget is not None:
                budget.check()
            return response

    with asyncio.Runner() as runner:
        return runner.run(send())


def wait_backoff(
    budget: RequestBudget | None, seconds: float, stop: ProgressCancellation | None = None,
) -> None:
    """Wake on request cancellation or a service stop."""
    check_wait(budget, stop)
    wake = threading.Event()
    with ExitStack() as subscriptions:
        if budget is not None:
            subscriptions.enter_context(budget.on_cancel(wake.set))
            seconds = min(seconds, budget.remaining())
        if stop is not None:
            subscriptions.enter_context(stop.on_cancel(wake.set))
        wake.wait(seconds)
    check_wait(budget, stop)
