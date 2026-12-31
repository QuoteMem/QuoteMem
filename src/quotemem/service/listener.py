"""Explicit ownership of the pinned Uvicorn listener and all its ASGI tasks."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import math
import ssl
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, ClassVar, Final

import uvicorn
from starlette.applications import Starlette
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.utils import get_remote_addr

from quotemem.core.errors import QuoteMemError

_UVICORN_LOGGER = "uvicorn.error"
_SHUTDOWN_TIMEOUT_REPORT = "Cancel %s running task(s), timeout graceful shutdown exceeded"


def _nothing_cancelled(message: object, args: object) -> bool:
    """Whether a log call is Uvicorn's shutdown-timeout error about no task."""
    return message == _SHUTDOWN_TIMEOUT_REPORT and args == (0,)


def told_by_the_listener(logger: str, message: object, args: object) -> bool:
    """Whether a log call of Uvicorn adds nothing to what `UvicornListener` does: the
    shutdown-timeout error about no task, and the error of an address it cannot bind, whose
    message is the exception itself and which `UvicornListener.start` raises."""
    return logger == _UVICORN_LOGGER and (
        _nothing_cancelled(message, args) or isinstance(message, OSError))


class _NothingCancelled(logging.Filter):
    """Drop Uvicorn's shutdown-timeout error when it cancelled no task.

    The listener sets ``timeout_graceful_shutdown=0``: `UvicornListener.drain` joins
    every connection and request itself, so Uvicorn's own wait always times out at
    once and logged this error on every clean stop. A stop that does cancel running
    requests still reports their number.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not _nothing_cancelled(record.msg, record.args)


logging.getLogger(_UVICORN_LOGGER).addFilter(_NothingCancelled())

_ACCEPT_TROUBLE = (
    "socket.accept() out of system resource",
    "Exception in callback BaseSelectorEventLoop._start_serving",
)

ACCEPT_REPORT_SECONDS = 60.0
"""Seconds between two reports of failing accepts; the ones between are only counted."""


class _AcceptTrouble(logging.Filter):
    """Report failing accepts in one short line per interval.

    At the descriptor limit asyncio logs a traceback for every queued connection and
    for every accept retry. A LAN flood of the phone port wrote 96 MB of them in two
    minutes. One line per interval names the error and how many reports it replaced.
    """

    def __init__(self) -> None:
        super().__init__()
        self._next = 0.0
        self._dropped = 0

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.msg
        if not isinstance(message, str) or not message.startswith(_ACCEPT_TROUBLE):
            return True
        now = time.monotonic()
        if now < self._next:
            self._dropped += 1
            return False
        self._next = now + ACCEPT_REPORT_SECONDS
        error = record.exc_info[1] if record.exc_info else None
        record.msg = "%s: %s (%d similar reports suppressed)"
        record.args = (message.partition("\n")[0], error, self._dropped)
        record.exc_info = record.exc_text = None
        self._dropped = 0
        return True


logging.getLogger("asyncio").addFilter(_AcceptTrouble())

DESCRIPTOR_TARGET = 65536
"""Soft descriptor limit a service asks for when its hard limit allows it."""


def raise_descriptor_limit() -> int | None:
    """Raise the soft open-file limit toward the hard one; the new soft limit or None.

    A terminal-started process on macOS gets 256 descriptors and a Linux one 1024,
    shared by both listeners, the store and the provider clients. macOS refuses a
    soft limit above its per-process maximum even when the hard limit is unlimited,
    so smaller steps are tried. Windows has no such limit to raise.
    """
    if sys.platform == "win32":
        return None
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    top = DESCRIPTOR_TARGET if hard == resource.RLIM_INFINITY else min(hard, DESCRIPTOR_TARGET)
    for target in (top, 10240, 4096):
        if soft != resource.RLIM_INFINITY and soft < target <= top:
            try:
                resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
            except (ValueError, OSError):
                continue
            return target
    return None


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        # Uvicorn otherwise adds this attribute only after startup reaches bind.
        self.servers = []

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        # The process composition owns signals and the full resource shutdown.
        # Uvicorn must not re-raise a signal before application workers drain.
        yield


def _remaining(deadline: float) -> float:
    if type(deadline) not in {int, float} or not math.isfinite(deadline):
        raise ValueError("Listener deadline must be finite absolute monotonic time")
    return max(0.0, deadline - time.monotonic())


def _measured_app(app: ASGIApp) -> ASGIApp:
    if not isinstance(app, Starlette):
        return app
    observer = getattr(app.state, "aml_add_transport_measurement", None)
    if observer is None:
        return app
    from quotemem.service.h11_measurement import H11SendObservation
    from quotemem.service.request_measurement import current_request_measurement

    if observer is not current_request_measurement:
        # Unknown instrumentation cannot grant transport evidence.
        return app

    async def observed(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/add":
            await app(scope, receive, H11SendObservation(send, observer=observer))
        else:
            await app(scope, receive, send)

    return observed


KEEP_ALIVE_IDLE_SECONDS = 75
"""Idle seconds before the server closes a keep-alive connection.

Uvicorn's default of five seconds closed pooled connections between a
client's phases, and a request the client had already put on such a
connection surfaced as a read error with no response (seen in a run
with 64 sessions). The value exceeds the bench client timeouts
(45 s Add, 30 s Search) so an idle gap shorter than a request budget never
meets a server-side close; it is a server resource setting, not a request or
measurement timeout. A client that begins a request has the same time to send its
headers (`_TimedH11`).
"""
HEADER_PRESSURE_SECONDS = 10.0
"""Time left to finish pending headers when the listener runs out of file descriptors."""


class _TimedBody:
    """A request's ``receive`` whose waits for body bytes have the connection's idle deadline.

    ``transport`` is the connection, as on the Uvicorn request cycle whose ``receive`` it
    wraps: whoever ends a request's connection finds it on the method's owner
    (`quotemem.agent.console.app`, for a phone that is removed).
    """

    def __init__(self, protocol: _TimedH11, receive: Receive) -> None:
        self.transport = protocol.transport
        self._protocol = protocol
        self._receive = receive

    async def receive(self) -> Message:
        protocol = self._protocol
        if not protocol.cycle.more_body:
            return await self._receive()
        deadline = protocol.loop.call_later(protocol.request_seconds, protocol.end)
        try:
            return await self._receive()
        finally:
            deadline.cancel()


class _TimedH11(H11Protocol):
    """An H11 connection that ends when its client begins a request and does not send it.

    Uvicorn closes only a connection that stands idle after an answer. One that never sent a
    whole request, or stopped within the headers of the next, stayed as long as its client:
    4,000 of them took every descriptor, and nobody else was served until they went. The
    deadline runs from accept, and from the first byte of every later request, to the end of
    the headers. Each wait for more body bytes has its own idle deadline. Processing a
    chunk or watching for disconnect after the body does not count against it.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.request_seconds: float = self.timeout_keep_alive
        self._deadline: asyncio.TimerHandle | None = None
        self._owed = True
        self._started: object = None
        app: ASGIApp = self.app

        async def timed(scope: Scope, receive: Receive, send: Send) -> None:
            await app(scope, _TimedBody(self, receive).receive, send)

        self.app = timed

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        if self._deadline is None:
            self._arm()

    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        self._track(arrived=True)

    def on_response_complete(self) -> None:
        super().on_response_complete()
        self._owed = True
        self._track(arrived=False)

    def connection_lost(self, exc: Exception | None) -> None:
        self._disarm()
        super().connection_lost(exc)

    def _track(self, *, arrived: bool) -> None:
        """Hold a deadline only while the client owes a started request's headers."""
        if self.cycle is not self._started:
            self._started = self.cycle
            self._owed = False
            self._disarm()
        elif self._owed and arrived and self._deadline is None:
            self._arm()

    def _arm(self) -> None:
        self._deadline = self.loop.call_later(self.request_seconds, self.end)

    def limit_wait(self) -> None:
        """Shorten only a pending header wait. A request body has a separate timer."""
        limit = self.loop.time() + HEADER_PRESSURE_SECONDS
        if self._deadline is not None and self._deadline.when() > limit:
            self._deadline.cancel()
            self._deadline = self.loop.call_at(limit, self.end)

    def _disarm(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None

    def end(self) -> None:
        """Abort the socket at once."""
        self._disarm()
        self.transport.abort()


@dataclass(frozen=True)
class ConnectionLimits:
    """Admission for a TLS listener that any host on a network can reach.

    A connection over either cap is closed right after accept, before any TLS work.
    A client gets ``first_request_seconds`` from accept to finish the handshake and
    send its first request's headers, and as long again from the first byte of any
    later request. Without them about 1,000 idle connections from one unpaired LAN
    host took every descriptor of the process, and the loopback listener with it.
    """

    total: int = 64
    per_client: int = 8
    first_request_seconds: float = 10.0
    backlog: int = 16
    """Connections asyncio accepts in one loop pass, and the kernel queue length.

    asyncio accepts up to the backlog in one pass before any of them can be refused,
    and Uvicorn's 2048 let a reconnecting flood hold a thousand descriptors at once.
    """

    def __post_init__(self) -> None:
        if not 0 < self.per_client <= self.total or not 0 < self.first_request_seconds < 3600 \
                or not 0 < self.backlog:
            raise ValueError("Connection limits must be positive")


class _Admission:
    """The admitted connections of one listener, counted per client address."""

    def __init__(self, limits: ConnectionLimits, context: ssl.SSLContext) -> None:
        self.limits = limits
        self.context = context
        self.live: set[_LimitedH11] = set()
        self._clients: Counter[str] = Counter()

    def admit(self, connection: _LimitedH11) -> bool:
        client = connection.client_address
        if len(self.live) >= self.limits.total or \
                self._clients[client] >= self.limits.per_client:
            return False
        self.live.add(connection)
        self._clients[client] += 1
        return True

    def release(self, connection: _LimitedH11) -> None:
        if connection in self.live:
            self.live.discard(connection)
            self._clients[connection.client_address] -= 1
            if not self._clients[connection.client_address]:
                del self._clients[connection.client_address]

    def abort(self) -> None:
        for connection in tuple(self.live):
            connection.end()


class _LimitedH11(_TimedH11):
    """Admit a plain TCP connection, then run TLS and HTTP on it under a deadline.

    Uvicorn's TLS server would start a handshake for every accepted socket and wait
    for a first request without end. This protocol counts the socket first, starts
    TLS itself and becomes an ordinary H11 connection once the handshake completes.
    """

    admission: ClassVar[_Admission]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.request_seconds = self.admission.limits.first_request_seconds
        self.client_address = ""
        self._raw: asyncio.Transport | None = None
        self._early: list[bytes] = []
        self._made = False

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        peer = get_remote_addr(transport)
        self.client_address = peer[0] if peer else ""
        self._raw = transport
        if not self.admission.admit(self):
            self._raw = None
            transport.abort()
            return
        # Nothing is read before TLS owns the socket.
        transport.pause_reading()
        self._arm()
        task = self.loop.create_task(self._secure(transport))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _secure(self, raw: asyncio.Transport) -> None:
        secured: asyncio.Transport | None = None
        try:
            if self._raw is not None:
                # A refused, reset or timed-out handshake closes only this connection.
                with contextlib.suppress(Exception):
                    secured = await self.loop.start_tls(
                        raw, self, self.admission.context, server_side=True,
                        ssl_handshake_timeout=self.request_seconds,
                    )
        finally:
            if secured is None or self._raw is None:
                self.end()
        if secured is None or self._raw is None:
            return
        self._made = True
        super().connection_made(secured)
        early, self._early = self._early, []
        for data in early:
            self.data_received(data)

    def data_received(self, data: bytes) -> None:
        if not self._made:
            # TLS can deliver the first request before the handshake waiter resumes.
            self._early.append(data)
            return
        super().data_received(data)

    def connection_lost(self, exc: Exception | None) -> None:
        self.end()
        if self._made:
            super().connection_lost(exc)

    def end(self) -> None:
        """Release the admission slot and abort the socket at once; idempotent."""
        self._disarm()
        self.admission.release(self)
        raw, self._raw = self._raw, None
        if raw is not None:
            raw.abort()


def _limited(limits: ConnectionLimits, tls: tuple[str, str]) -> type[_LimitedH11]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tls[0], tls[1])

    class Limited(_LimitedH11):
        admission = _Admission(limits, context)

    return Limited


PEER_SCOPE: Final = "quotemem.peer"
"""The scope key of the connection's own client, ``(address, port)``: what the socket says,
where ``client`` is what a forwarding header of a proxy on this computer says instead."""


class _AcceptPressure:
    """Asyncio reports a failed accept to the loop before a protocol exists for it."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.previous = loop.get_exception_handler()
        self.servers: set[_Server] = set()
        self.pending: set[_Server] = set()

    @classmethod
    @contextmanager
    def watching(cls, server: _Server) -> Iterator[None]:
        loop = asyncio.get_running_loop()
        handler = loop.get_exception_handler()
        if not isinstance(handler, cls):
            handler = cls(loop)
            loop.set_exception_handler(handler)
        handler.servers.add(server)
        try:
            yield
        finally:
            handler.servers.discard(server)
            if not handler.servers and loop.get_exception_handler() is handler:
                loop.set_exception_handler(handler.previous)

    def __call__(self, loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        error, sock = context.get("exception"), context.get("socket")
        if isinstance(error, OSError) and error.errno == errno.EMFILE and sock is not None:
            for server in self.servers - self.pending:
                if any(s.fileno() == sock.fileno() for bound in server.servers
                       for s in bound.sockets or ()):
                    # Many accepts can fail together. Visit existing connections once.
                    self.pending.add(server)
                    loop.call_soon(self._limit_waits, server)
        if self.previous is None:
            loop.default_exception_handler(context)
        else:
            self.previous(loop, context)

    def _limit_waits(self, server: _Server) -> None:
        self.pending.discard(server)
        if server in self.servers:
            for connection in server.server_state.connections:
                if isinstance(connection, _TimedH11):
                    connection.limit_wait()


class _Config(uvicorn.Config):
    """Uvicorn's configuration, whose application is also told `PEER_SCOPE`."""

    def load(self) -> None:
        """Load as Uvicorn does. The peer is read before Uvicorn reads the forwarding headers."""
        super().load()
        loaded: ASGIApp = self.loaded_app

        async def told(scope: Scope, receive: Receive, send: Send) -> None:
            await loaded({**scope, PEER_SCOPE: scope.get("client")}, receive, send)

        self.loaded_app = told


class UvicornListener:
    """Run one TCP HTTP server in the composition's existing asyncio loop.

    Construction is inert. Attach this listener to BenchRuntime before start,
    then activate that runtime only after start acknowledges the bound socket.
    There is no automatic lifespan-driven application resource closure. The
    configured response budget belongs to the HTTP/application composition.
    """

    def __init__(self, app: ASGIApp, *, host: str, port: int,
                 tls: tuple[str, str] | None = None,
                 limits: ConnectionLimits | None = None) -> None:
        if type(host) is not str or not host or type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Listener requires a host and a valid TCP port")
        if limits is not None and tls is None:
            raise ValueError("Connection limits apply to a TLS listener")
        # A limited listener runs TLS itself, after admission; Uvicorn sees plain TCP.
        protocol = _limited(limits, tls) if limits is not None and tls is not None else None
        uvicorn_tls = tls if protocol is None else None
        self._tls = tls is not None
        self._admission = protocol.admission if protocol is not None else None
        self._server = _Server(_Config(
            _measured_app(app), host=host, port=port, loop="asyncio",
            http=protocol or _TimedH11, ws="none", lifespan="off", access_log=False,
            log_config=None,
            ssl_certfile=uvicorn_tls[0] if uvicorn_tls else None,
            ssl_keyfile=uvicorn_tls[1] if uvicorn_tls else None,
            proxy_headers=tls is None, backlog=limits.backlog if limits is not None else 2048,
            timeout_graceful_shutdown=0, timeout_keep_alive=KEEP_ALIVE_IDLE_SECONDS,
            # A request that resumes a paused connection (a body over 64 KiB) leaves its context
            # with the connection's reader, and the next request would start inside it.
            reset_contextvars=True,
        ))
        self._task: asyncio.Task[None] | None = None
        self._withdrawn = False
        self._failed = False
        self._refused: OSError | None = None
        """Why the address could not be bound: the system's number alone."""

    async def _serve(self) -> None:
        try:
            with contextlib.nullcontext() if self._tls else _AcceptPressure.watching(self._server):
                await self._server.serve()
        except BaseException as error:
            # Retain a closed failure fact, not an exception with application or
            # server frames. Actual sockets/tasks must still positively drain.
            self._failed = True
            # Uvicorn leaves with SystemExit while it handles the error of the bind.
            bound = error.__context__ if isinstance(error, SystemExit) else None
            if isinstance(bound, OSError):
                self._refused = OSError(bound.errno, bound.strerror)

    async def start(self, deadline: float) -> None:
        """Start once and wait for actual bound sockets within the supplied budget.

        Any failed, cancelled or incomplete startup remains owned. Its caller
        must withdraw and drain before closing the application resource owner.

        Raises:
            QuoteMemError: ``service_unhealthy``; its cause is the operating system's error
                when the address could not be bound.
        """
        _remaining(deadline)
        if self._task is not None or self._withdrawn:
            raise RuntimeError("Listener can start only once")
        self._task = asyncio.create_task(self._serve(), name="quotemem-http-listener")
        while not self._server.started:
            if self._task.done() or not _remaining(deadline):
                self.withdraw()
                raise QuoteMemError(
                    "service_unhealthy", "HTTP listener did not start") from self._refused
            await asyncio.sleep(min(0.01, _remaining(deadline)))
        if self._withdrawn or self._failed or self._task.done():
            raise QuoteMemError("service_unhealthy", "HTTP listener startup was withdrawn")

    @property
    def port(self) -> int:
        """Return the actual sole bound port, including an assigned ephemeral port."""
        if not self._server.started or self._withdrawn:
            raise RuntimeError("Listener is not serving")
        ports = {
            int(sock.getsockname()[1]) for server in self._server.servers
            for sock in server.sockets or ()
        }
        if len(ports) != 1:
            raise RuntimeError("Listener does not have one bound TCP port")
        return ports.pop()

    def require_ready(self) -> None:
        """Reject a stopped, withdrawn or failed server without any network request."""
        if self._task is None or self._task.done() or self._failed or self._withdrawn \
                or not self._server.started or not all(
                    server.is_serving() for server in self._server.servers
                ):
            raise QuoteMemError("service_unhealthy", "HTTP listener is not accepting connections")

    async def wait_stopped(self) -> None:
        """Wait only for the server loop; the caller must still drain ASGI ownership."""
        if self._task is None:
            raise RuntimeError("Listener has not started")
        await asyncio.shield(self._task)
        if self._failed:
            raise QuoteMemError("service_unhealthy", "HTTP listener stopped unexpectedly")

    def withdraw(self) -> None:
        """Stop connection admission immediately without mistaking cancellation for join."""
        self._withdrawn = True
        self._server.should_exit = True
        for server in self._server.servers:
            server.close()
        if self._admission is not None:
            # Connections still in their TLS handshake are not Uvicorn connections yet.
            self._admission.abort()
        for connection in tuple(self._server.server_state.connections):
            # Revocation must not wait for a phone to acknowledge TLS close_notify.
            if self._tls and isinstance(connection, H11Protocol):
                connection.transport.abort()
            else:
                connection.shutdown()

    async def drain(self, deadline: float) -> bool:
        """Join actual server, ASGI tasks and connections; retain everything on timeout.

        Uvicorn 0.52.4 shutdown cancels timed-out tasks and can return before they
        finish. Its serve-task completion is therefore only one of these checks.
        This wait never cancels the serving task or a previous drain attempt.
        A caller cancellation leaves the same live owners available to retry.
        """
        _remaining(deadline)
        self.withdraw()
        task = self._task
        if task is None:
            return True
        while True:
            # Startup can finish binding after withdrawal. Reapply the same
            # shutdown to any sockets/connections it has since established.
            self.withdraw()
            active = {pending for pending in self._server.server_state.tasks if not pending.done()}
            if task.done():
                # An interrupted server task may have skipped Uvicorn shutdown.
                # Wake its surviving ASGI requests but retain them until joined.
                for request in active:
                    request.cancel()
            if task.done() and not active and not self._server.server_state.connections:
                servers = tuple(self._server.servers)
                if any(server.is_serving() for server in servers):
                    return False
                for server in servers:
                    try:
                        await asyncio.wait_for(server.wait_closed(), _remaining(deadline))
                    except TimeoutError:
                        return False
                return True
            remaining = _remaining(deadline)
            if not remaining:
                return False
            pending: set[asyncio.Task[None]] = set(active)
            if not task.done():
                pending.add(task)
            if pending:
                await asyncio.wait(pending, timeout=min(0.02, remaining))
            else:
                await asyncio.sleep(min(0.01, remaining))
