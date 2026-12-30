"""Initialization and owned benchmark HTTP service composition.

``quotemem bench serve`` runs ``BenchRuntime`` on the production Add owner
(``add_controller_factory`` over ``composed_owner_factory``), the
runtime-owned Search, the memory reads with ``/memory/add-items``, and the
``ForgetService`` behind ``forget_factory``. Provider keys and the HTTP
secret come only from the environment; argv carries nonsecret configuration.
``quotemem bench serve --help`` lists its flags.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import signal
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Annotated, Literal, TypedDict, cast, get_args

import httpx
from pydantic import Field, TypeAdapter, ValidationError
from starlette.types import ASGIApp

from quotemem import __version__
from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.agent.cli import FORGET_COMMAND, PLACE_COMMAND, add_agent_commands, run_agent_command
from quotemem.api.bench import DEFAULT_REQUEST_TIMEOUT_SECONDS
from quotemem.api.interactive_search import SEARCH_PROFILES, InteractiveSearch
from quotemem.api.job_cli import add_job_commands, run_job_command
from quotemem.bench.call_census import CensusAsyncClient, CensusClient, ProviderCallCensus
from quotemem.core import service_log
from quotemem.core.arguments import path_word
from quotemem.core.bootstrap import open_initialized_workspace
from quotemem.core.dependency_warnings import silence_known_dependency_warnings
from quotemem.core.errors import QuoteMemError, in_words
from quotemem.core.extraction_policy import AddMode, ExtractionContractVersion
from quotemem.core.gc_safe import collector_paused
from quotemem.core.model_identity import DEFAULT_PROVIDER_BASE_URL
from quotemem.core.provider_budget import ExtractionCallBudgetTrial
from quotemem.core.request_budget import DEFAULT_REQUEST_CONTRACT_VERSION, RequestContractVersion
from quotemem.core.service_log import Place
from quotemem.core.settings import FORGET_SETTINGS, Snapshot, of_start
from quotemem.core.settings_table import ON, UNATTENDED, by_default, read_start
from quotemem.core.technical_types import ExternalId
from quotemem.core.terminal import notice, say
from quotemem.ingestion.add_controller_factory import (
    WriterRecovery,
    add_controller_factory,
    composed_owner_factory,
)
from quotemem.ingestion.judge_input import MemberInputObserver
from quotemem.ingestion.owner_measure import measure_unit
from quotemem.ingestion.owner_rounds import CommitObserver
from quotemem.providers.config import DEFAULT_ADD_MODE, AddTiersV1, ProviderConfig
from quotemem.providers.deadline_transport import AsyncClientFactory
from quotemem.service.forget import ForgetService
from quotemem.service.heap_policy import (
    arena_override,
    freeze_started_heap,
    limit_malloc_arenas,
    tune_collector,
)
from quotemem.service.lifecycle import StartEnded
from quotemem.service.listener import UvicornListener
from quotemem.service.request_measurement import MeasurementCollector
from quotemem.service.runtime import (
    BenchRuntime,
    Concurrency,
    ControllerFactory,
    ForgetFactory,
    RuntimeDrainResult,
    RuntimeInspection,
)

# The npm package's own subcommands (plugin setup and service management); the Python
# command only points at them.
PLUGIN_COMMANDS = frozenset({
    "install", "mcp", "hook", "doctor", "setup", "start", "status", "stop", "autostart",
    "uninstall", "update",
})
OPENING_SECONDS = 60.0
"""After how long the log says where a start is that still opens its store."""
_DRAIN_RETRY_SECONDS = 1.0
_FAILED_DRAIN_SECONDS = 60.0
_DEFAULT_MEASUREMENT_CAPACITY = 100_000
_EXTRACTION_CALL_BUDGET: TypeAdapter[ExtractionCallBudgetTrial | None] = TypeAdapter(
    ExtractionCallBudgetTrial | None,
)


class _Deployment(TypedDict):
    """The variables that guard and name a ``quotemem bench serve``. A refusal names them."""

    QUOTEMEM_HTTP_AUTH_MODE: Literal["token", "bearer", "x-api-key"]
    QUOTEMEM_HTTP_AUTH_SECRET: Annotated[str, Field(min_length=1)]
    QUOTEMEM_JOB_ID: ExternalId


async def _listener_stopped(listener: UvicornListener) -> bool:
    try:
        await listener.wait_stopped()
        return True
    except BaseException:
        return False


async def _drain_unattached(listener: UvicornListener) -> bool:
    deadline = time.monotonic() + 10
    try:
        while not await listener.drain(deadline):
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)
    except BaseException:
        return False
    return True


async def _cut_off(hook: Awaitable[None], place: Place) -> bool:
    """Await a hook of the stop, which goes on after its failure. Whether it was cancelled."""
    try:
        await hook
    except BaseException as error:
        service_log.fault(place, error)
        return not isinstance(error, Exception)
    return False


async def _runtime_failed(runtime: BenchRuntime) -> bool:
    while not runtime.failed:
        await asyncio.sleep(0.05)
    return False


@dataclass(frozen=True)
class _TrafficDetail:
    """What is known of a drain that waits for the job's traffic records."""

    traffic_call_pending: bool | None = None
    traffic_outcome: str | None = None
    traffic_joined: bool | None = None
    traffic_failure: str | None = None
    traffic_pending: bool | None = None
    traffic_in_flight: bool | None = None
    traffic_retry_ms: int | None = None


def _traffic_shutdown_detail(result: RuntimeDrainResult) -> _TrafficDetail:
    """Project only closed drain state; never report watermarks or private causes."""
    if result.stage != "traffic":
        return _TrafficDetail()
    if result.traffic is None:
        return _TrafficDetail(traffic_call_pending=not result.failed)
    traffic = result.traffic
    state = traffic.traffic
    wait = None if state is None else state.wait_seconds
    return _TrafficDetail(
        traffic_outcome=traffic.outcome, traffic_joined=traffic.joined,
        traffic_failure=None if traffic.failure is None else traffic.failure.value,
        traffic_pending=None if state is None else state.pending_at is not None,
        traffic_in_flight=None if state is None else state.in_flight,
        traffic_retry_ms=math.ceil(wait * 1000)
        if wait is not None and math.isfinite(wait) else None)


def _end_process() -> None:
    """End a failed service whose drain did not finish in time."""
    service_log.stopped(1, forced=True)
    os._exit(1)


def stop_signals() -> tuple[signal.Signals, ...]:
    """Signals that request the service's graceful shutdown on this platform."""
    signals = (signal.SIGINT, signal.SIGTERM)
    sigbreak = getattr(signal, "SIGBREAK", None)
    return signals if sigbreak is None else (*signals, sigbreak)


async def _started(runtime: BenchRuntime, stop: asyncio.Event) -> ASGIApp:
    """Start ``runtime`` on a worker thread; a stop ends the start's wait for its provider.
    While the start takes long, the log says where it is."""
    threads: list[int] = []

    def start() -> ASGIApp:
        threads.append(threading.get_ident())
        return runtime.start()

    starting = asyncio.create_task(asyncio.to_thread(start))
    stopped = asyncio.create_task(stop.wait())
    telling = asyncio.create_task(_tell_where(threads))
    try:
        await asyncio.wait((starting, stopped), return_when=asyncio.FIRST_COMPLETED)
        if not starting.done():
            runtime.stop_work()
        stopped.cancel()
        return await starting
    finally:
        telling.cancel()


async def _tell_where(threads: list[int]) -> None:
    """Write the place in the code where the first of ``threads`` is: after `OPENING_SECONDS`,
    and each time after twice as long, until this is cancelled."""
    wait = OPENING_SECONDS
    while True:
        await asyncio.sleep(wait)
        wait *= 2
        for thread in threads[:1]:
            service_log.still_opening(thread)


async def serve_bench(
    runtime: BenchRuntime, *, host: str, port: int,
    wrap_app: Callable[[ASGIApp], ASGIApp] | None = None,
    on_failure: Callable[[BaseException], None] | None = None,
    on_serving: Callable[[], None] | None = None,
    listener: UvicornListener | None = None,
    before_drain: Callable[[bool], Awaitable[None]] | None = None,
    before_close: Callable[[], Awaitable[None]] | None = None,
) -> int:
    """Own signals and the event loop until the real runtime acknowledges closure.

    ``wrap_app`` puts a front in front of the started application before the listener
    binds (the agent profile's ``AgentGateway``); None serves the application itself.
    ``on_failure`` sees a startup or serving failure after its line in the log (the
    agent profile explains a store it cannot open); it must not raise.
    ``on_serving`` records a successful activation. It must not raise.

    ``listener`` is a listener the caller already started on ``port`` whose
    application is the front ``wrap_app`` returns (the agent profile keeps its port
    bound and answering 503 while the store opens). The runtime then starts on a
    worker thread so that listener keeps answering, and the listener is attached
    instead of binding a new one. None binds after the start, as ``quotemem bench serve`` does.

    ``before_drain`` closes admission on every exit, including a failed start. Its argument
    is true only for an orderly stop after activation, when the store can still be used.
    ``before_close`` runs once everything accepted has ended and the store's lock is still
    held: what the caller writes in the folder beside the store ends there, for the next
    service may open the folder as soon as the lock is free.
    A failure of a hook is noted and the stop continues.

    The drain is a process stop's (``BenchRuntime.stop_work``): it cancels the Add
    owners' work, the model calls in flight included, and leaves each durable owner
    for the next start, so no model call or saved backlog holds the stop.

    A timed-out drain keeps the workspace owned and unavailable. A failed
    service gets a bounded final drain window; expiry terminates this process
    without pretending its live workers or storage handles were closed. The OS
    releases process ownership and the next startup uses normal epoch recovery.
    """
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    previous = {signum: signal.getsignal(signum) for signum in stop_signals()}
    installed: list[signal.Signals] = []
    waiters: list[asyncio.Task[bool]] = []
    failed = False
    attached = False
    bound = listener is not None
    stage = "signal_setup"
    clean_stop = False

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    try:
        for signum in previous:
            if os.name == "nt":
                signal.signal(signum, request_stop)
            else:
                loop.add_signal_handler(signum, stop.set)
            installed.append(signum)
        stage = "runtime_start"
        limit_malloc_arenas()
        if (arenas := arena_override()) is not None:
            service_log.phase("memory_arenas", arenas=arenas)
        tune_collector()
        # A start builds what the service keeps: the one collection of the freeze is enough.
        with collector_paused():
            app: ASGIApp = runtime.start() if listener is None else await _started(runtime, stop)
            # Users' memories are read ahead after the freeze and before the front: a cycle in
            # the frozen heap is never reclaimed, and the front reports the service ready.
            freeze_started_heap()
        if not stop.is_set():
            await asyncio.to_thread(runtime.warm_searches)
        if wrap_app is not None:
            app = wrap_app(app)
        stage = "listener_attach"
        if listener is None:
            listener = UvicornListener(app, host=host, port=port)
        runtime.attach_listener(listener)
        attached = True
        if not stop.is_set():
            if not bound:
                stage = "listener_start"
                await listener.start(time.monotonic() + 30)
            if not stop.is_set():
                stage = "runtime_activate"
                runtime.activate()
                stage = "serving"
                service_log.phase("serving", port=listener.port, told=True)
                if not say(json.dumps({"status": "serving", "port": listener.port})):
                    failed = True
                    stop.set()
                elif on_serving is not None:
                    on_serving()
                waiters = [asyncio.create_task(stop.wait()),
                           asyncio.create_task(_listener_stopped(listener)),
                           asyncio.create_task(_runtime_failed(runtime))]
                await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                if (reason := runtime.failure_reason) is not None:
                    service_log.fault(Place.SERVICE, reason, stage="runtime")
                failed = failed or not stop.is_set()
                clean_stop = not failed
    except StartEnded:
        pass
    except BaseException as error:
        failed = True
        service_log.fault(Place.SERVICE, error, stage=stage)
        if on_failure is not None:
            on_failure(error)

    # A stop never waits for Add work: each owner is durable and the next start resumes
    # it, so the drain cancels the owners' work, model calls included (`stop_work`).
    runtime.stop_work()
    if before_drain is not None:
        failed = await _cut_off(before_drain(clean_stop), Place.BEFORE_DRAIN) or failed

    # This code intentionally sits outside an exception handler: a long drain
    # must not retain a bootstrap/request traceback in sys.exception().
    previous_blocked: tuple[object, ...] | None = None
    termination: asyncio.TimerHandle | None = None
    closing = False
    while True:
        if (runtime.failed or failed or closing) and termination is None:
            # This is process ownership, not a worker cancellation or a storage
            # close. A blocking worker cannot keep a failed foreground process
            # alive indefinitely. Startup, listener and close failures also
            # enter this same bounded window, and so does a close still under
            # way after its first attempt: one that never returns cannot keep
            # the process alive either. Keep it across cancelled drains.
            termination = loop.call_later(_FAILED_DRAIN_SECONDS, _end_process)
        stage = "runtime"
        attempt_failed = False
        attempt_error: BaseException | None = None
        traffic_detail = _TrafficDetail()
        try:
            result = await runtime.drain(time.monotonic() + 2)
            stage, attempt_failed = result.stage, result.failed
            traffic_detail = _traffic_shutdown_detail(result)
            if result.complete:
                stage = "runtime"
                if before_close is not None:
                    leaving, before_close = before_close(), None
                    failed = await _cut_off(leaving, Place.BEFORE_CLOSE) or failed
                if await runtime.close_async(time.monotonic() + 2):
                    if termination is not None:
                        termination.cancel()
                    break
                # The same disposal is still running (a loaded disk, a scanner): that
                # is progress, not a failure; the next attempt joins it.
                closing = True
        except BaseException as error:
            attempt_failed, attempt_error = True, error
        failed = failed or attempt_failed
        runtime_failed = runtime.failed
        watchdog_armed = termination is not None
        blocked = (stage, attempt_failed, type(attempt_error), runtime_failed, watchdog_armed,
                   replace(traffic_detail, traffic_retry_ms=None))
        if blocked != previous_blocked:
            service_log.stop_blocked(
                stage=stage, failed=attempt_failed, error=attempt_error,
                runtime_failed=runtime_failed, watchdog=watchdog_armed,
                **asdict(traffic_detail))
            previous_blocked = blocked
        # The next wait must not keep the frames of a failed attempt.
        attempt_error = None
        try:
            await asyncio.sleep(_DRAIN_RETRY_SECONDS)
        except asyncio.CancelledError:
            failed = True

    if bound and listener is not None and not attached:
        # A caller's listener the runtime never took over (its start failed) is
        # drained here; an attached one was drained with the runtime.
        failed = not await _drain_unattached(listener) or failed
    for number, waiter in enumerate(waiters):
        # Listener drainage already joined its server loop. Let that observer
        # report an actual failure even when a signal arrived simultaneously.
        cancelled_here = number != 1 and not waiter.done()
        if cancelled_here:
            waiter.cancel()
        try:
            if not await waiter:
                failed = True
        except BaseException:
            failed = failed or not cancelled_here
    for signum in installed:
        if os.name != "nt":
            loop.remove_signal_handler(signum)
        signal.signal(signum, previous[signum])
    return 1 if failed or runtime.failed else 0


def _provider_configuration(options: argparse.Namespace) -> ProviderConfig:
    """Resolve one nonsecret configuration before application ownership or provider calls."""
    if options.provider_config is not None:
        if any(value is not None for value in (
            options.profile, options.embedding_dimensions, options.extraction_contract_version,
            options.extraction_call_budget_trial, options.add_mode, options.add_tier_fast_mode,
            options.add_tier_fast_from_chunk, options.add_tier_fast_from_source_bytes,
        )):
            raise QuoteMemError("schema_invalid", "Provider config conflicts with selector flags")
        raw = options.provider_config.read_bytes()
        if options.provider_config_sha256 is not None and (
            hashlib.sha256(raw).hexdigest() != options.provider_config_sha256
        ):
            raise QuoteMemError("binding_mismatch", "Provider config differs from its frozen bytes")
        config = ProviderConfig.model_validate_json(raw)
        if config.profile not in {"product", "bench"} or (
            options.command == "serve" and config.profile != "bench"
        ):
            raise QuoteMemError("schema_invalid",
                                "Provider config differs from the command profile")
        return config
    if options.provider_config_sha256 is not None:
        raise QuoteMemError("schema_invalid", "Provider config digest requires its explicit file")
    serving = options.command == "serve"
    thresholds = options.add_tier_fast_from_chunk, options.add_tier_fast_from_source_bytes
    if options.add_tier_fast_mode is None and any(value is not None for value in thresholds):
        raise QuoteMemError("schema_invalid", "Add tier thresholds require --add-tier-fast-mode")
    return ProviderConfig(
        profile=options.profile or ("bench" if serving else "product"),
        openai_base_url=os.environ.get("OPENAI_BASE_URL", DEFAULT_PROVIDER_BASE_URL),
        embedding_dimensions=(
            options.embedding_dimensions
            if options.embedding_dimensions is not None else 2048 if serving else 1024
        ),
        extraction_contract_version=cast(
            ExtractionContractVersion | None, options.extraction_contract_version,
        ),
        extraction_call_budget_trial=_EXTRACTION_CALL_BUDGET.validate_python(
            options.extraction_call_budget_trial, strict=True,
        ),
        add_mode=options.add_mode,
        add_tiers=None if options.add_tier_fast_mode is None else AddTiersV1(
            fast_mode=options.add_tier_fast_mode,
            fast_from_chunk=options.add_tier_fast_from_chunk,
            fast_from_source_bytes=options.add_tier_fast_from_source_bytes,
        ),
    )


def _interactive_search(options: argparse.Namespace, start: Snapshot) -> InteractiveSearch | None:
    """The interactive Search settings ``--search-profile interactive`` selects, else None."""
    if options.search_profile != "interactive":
        return None
    return InteractiveSearch.within(options.search_deadline_seconds,
                                    early_parts=start["early_search"].value == ON)


def _serve_options_valid(options: argparse.Namespace) -> bool:
    """Check listener, timeout and capture options before any ownership or provider call."""
    return bool(options.host) and 0 <= options.port <= 65535 and math.isfinite(
        options.search_timeout_seconds,
    ) and 0 < options.search_timeout_seconds <= DEFAULT_REQUEST_TIMEOUT_SECONDS and (
        options.completion_work_budget_ms is None or options.completion_work_budget_ms > 0
    ) and math.isfinite(options.search_deadline_seconds) and (
        0 < options.search_deadline_seconds <= options.search_timeout_seconds
    ) and options.measurement_capacity > 0 and all(
        path is None or not path.exists() for path in (
            options.provider_census, options.measurement_output,
        )
    ) and (
        options.provider_census is None or options.provider_census != options.measurement_output
    )


def _write_measurement(
    path: Path, measurement: MeasurementCollector, *, closed: bool, service_exit: int | None,
) -> None:
    """Write the collector's scalar records; seal only after the runtime closed."""
    sealed = False
    if closed:
        try:
            observed, finalizes = measurement.seal()
            sealed = True
        except ValueError:
            observed, finalizes = measurement.observed()
    else:
        observed, finalizes = measurement.observed()
    document = {
        "schema_version": 1, "kind": "aml_serve_measurement", "sealed": sealed,
        "service_exit": service_exit,
        "requests": [asdict(row) for row in observed],
        "finalizes": [asdict(row) for row in finalizes],
        "budgets": [asdict(row) for row in measurement.observed_budgets()],
        **measurement.extraction_summary(),
    }
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(document, sort_keys=True, default=str) + "\n")


def serving_controller_factory(
    completion_work_budget_ms: int | None = None, *,
    judge_members: MemberInputObserver | None = None, commits: CommitObserver | None = None,
) -> ControllerFactory:
    """The Add owner ``quotemem bench serve`` runs.

    The composed owner (``composed_owner_factory`` with ``measure_unit``) under
    ``WriterRecovery``; an invalid completion allowance is refused before any owner exists.
    ``judge_members`` sees each reviewed member input with its pin (the recorded-replay
    harness's member registration); ``commits`` sees each round's membership and
    each component's fence as the commit runs (for the recorded replay).
    """
    return add_controller_factory(
        owner=composed_owner_factory(measure=measure_unit, observe=judge_members,
                                     commits=commits),
        recovery=WriterRecovery(), completion_work_budget_ms=completion_work_budget_ms,
    )


def bench_runtime(
    workspace: Path, config: ProviderConfig, environment: Mapping[str, str], *, job_id: str,
    credentials: HTTPCredentials, search_timeout_seconds: float,
    request_contract_version: RequestContractVersion, client: httpx.Client | None,
    async_client_factory: AsyncClientFactory | None, measurement: MeasurementCollector | None,
    inspection: RuntimeInspection | None, controller_factory: ControllerFactory | None = None,
    judge_members: MemberInputObserver | None = None,
    interactive: InteractiveSearch | None = None, concurrency: Concurrency = "bench",
    recorded_query: Callable[[str, str], str] | None = None,
    forget_factory: ForgetFactory = ForgetService,
    start_settings: Snapshot | None = None,
) -> BenchRuntime:
    """Compose ``BenchRuntime`` as ``quotemem bench serve`` serves it.

    The serving Add owner (`serving_controller_factory`, unless the caller built it first
    to validate its allowance), the runtime-owned Search, the memory reads and
    ``ForgetService``. ``quotemem bench serve`` and the research harness's service children
    build their runtime here, so
    every served lifetime runs one composition. A recorded or replayed lifetime brings
    its provider transport in ``client`` and ``async_client_factory`` and its member
    registration in ``judge_members``. ``interactive`` selects the interactive
    Search profile (``quotemem bench serve --search-profile interactive``);
    None serves bench Search.
    ``concurrency="interactive"`` (``quotemem bench serve --concurrency interactive``) serves a
    plugin's one user (``service/runtime.py``). ``recorded_query`` hides a Search's query in
    its ``recall`` row (``api/bench_search.py``). ``forget_factory`` builds the forget
    operations (``ForgetService`` unless the caller wraps it). A service that has read its
    settings supplies its snapshot in ``start_settings``.

    Raises:
        ValueError: ``judge_members`` beside a caller-built ``controller_factory``.
    """
    if controller_factory is not None and judge_members is not None:
        raise ValueError("judge_members_require_the_serving_controller")
    if start_settings is None:
        start = read_start({}, environment, only=FORGET_SETTINGS)
        start_settings = of_start(start, FORGET_SETTINGS)
    return BenchRuntime(
        workspace, config, environment, job_id=job_id, credentials=credentials,
        start_settings=start_settings,
        controller_factory=serving_controller_factory(judge_members=judge_members)
        if controller_factory is None else controller_factory,
        search_timeout_seconds=search_timeout_seconds,
        request_contract_version=request_contract_version, client=client,
        async_client_factory=async_client_factory, measurement=measurement,
        inspection=inspection, forget_factory=forget_factory, interactive=interactive,
        concurrency=concurrency, recorded_query=recorded_query,
    )


_SETTINGS = (UNATTENDED, "early_search", "forget_tie", "forget_whole_threshold",
             "forget_thinking", "extract_request_effort")
"""The settings of the agent service that the benchmark service follows, from the environment."""


@by_default({UNATTENDED: ON})
def _serve(
    options: argparse.Namespace, config: ProviderConfig, *,
    inspection: RuntimeInspection | None, measurement: MeasurementCollector | None,
) -> int:
    """Run the owned service on the production Add owner, Search and forget.

    Configuration is validated before the census file, the runtime or the
    workspace is touched. Keys are read by the runtime from ``os.environ``, and so are
    `_SETTINGS`; the ones that are not at their default stand in one startup line. Nobody
    reads its answers, so it is unattended unless the environment says otherwise.
    The census and measurement file are completed after the foreground returns.
    """
    if not _serve_options_valid(options):
        raise QuoteMemError("schema_invalid", "Invalid HTTP service configuration")
    deployment = TypeAdapter(_Deployment).validate_python({
        "QUOTEMEM_HTTP_AUTH_MODE": "bearer",
        **{name: os.environ[name] for name in _Deployment.__required_keys__ & os.environ.keys()},
    }, strict=True)
    credentials = HTTPCredentials(deployment["QUOTEMEM_HTTP_AUTH_MODE"],
                                  deployment["QUOTEMEM_HTTP_AUTH_SECRET"])
    said = of_start(read_start({}, os.environ, only=_SETTINGS), _SETTINGS)
    notice({"status": "settings", "settings": said.lines()})
    controller_factory = serving_controller_factory(options.completion_work_budget_ms)
    collector = measurement
    if collector is None:
        collector = MeasurementCollector(
            request_capacity=options.measurement_capacity,
            finalize_capacity=options.measurement_capacity,
        )
    census = None if options.provider_census is None else ProviderCallCensus(
        options.provider_census, boundary="runtime",
    )
    client = None if census is None else CensusClient(census)
    service_exit: int | None = None
    try:
        runtime = bench_runtime(
            options.workspace, config, os.environ, job_id=deployment["QUOTEMEM_JOB_ID"],
            credentials=credentials,
            search_timeout_seconds=options.search_timeout_seconds,
            request_contract_version=cast(
                RequestContractVersion, options.request_contract_version,
            ),
            client=client,
            async_client_factory=None if census is None else partial(CensusAsyncClient, census),
            measurement=collector, inspection=inspection, controller_factory=controller_factory,
            interactive=_interactive_search(options, said), start_settings=said,
            concurrency=cast(Concurrency, options.concurrency),
        )
        service_exit = asyncio.run(serve_bench(runtime, host=options.host, port=options.port))
        return service_exit
    finally:
        if client is not None:
            client.close()
        if census is not None:
            census.close()
        if options.measurement_output is not None:
            try:
                _write_measurement(
                    options.measurement_output, collector,
                    closed=service_exit == 0, service_exit=service_exit,
                )
            except (OSError, TypeError, ValueError):
                # An observer failure never replaces the service's own result.
                notice({"status": "measurement_failed"}, error=True)


def _route(options: argparse.Namespace) -> int:
    """Serve the user_id router until SIGINT or SIGTERM (``quotemem.adapters.http.router``)."""
    import uvicorn

    from quotemem.adapters.http.router import RouterConfig, router_app

    try:
        config = RouterConfig(tuple(cast(list[str], options.shards)))
    except ValueError:
        notice({"status": "failed", "code": "configuration_failed"}, error=True)
        return 1
    shape_path = cast(Path | None, options.shape_log)
    shape_log = None
    if shape_path is not None:
        try:
            # Owner-only, append-only: the records hold no values, but they are evaluation metadata.
            shape_log = os.fdopen(os.open(
                shape_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600,
            ), "a", encoding="utf-8")
        except OSError:
            notice({"status": "failed", "code": "shape_log_unwritable"}, error=True)
            return 1
    notice({"status": "routing", "port": cast(int, options.port), "shards": len(config.shards),
             "shape_log": shape_log is not None})
    try:
        uvicorn.run(
            router_app(config, shape_log=shape_log),
            host=cast(str, options.host), port=cast(int, options.port),
            access_log=False, log_level="warning", timeout_keep_alive=int(config.request_seconds),
        )
    finally:
        if shape_log is not None:
            shape_log.close()
    return 0


def main(
    *, inspection: RuntimeInspection | None = None,
    measurement: MeasurementCollector | None = None,
) -> int:
    """Adapt CLI configuration to the actual initialization or service owner."""
    silence_known_dependency_warnings()
    if sys.argv[1:2] and sys.argv[1] in PLUGIN_COMMANDS:
        print(f"that is a plugin command: run `npx quotemem {sys.argv[1]}`", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog="quotemem")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    add_agent_commands(commands)
    bench = commands.add_parser(
        "bench", help="The benchmark HTTP service: init, serve, route, status and purge",
    )
    bench_commands = bench.add_subparsers(dest="bench_command", metavar="command", required=True)
    add_job_commands(bench_commands)
    initialize = bench_commands.add_parser(
        "init", help="Initialize one private benchmark workspace",
    )
    initialize.add_argument("--workspace", type=path_word, required=True)
    initialize.add_argument("--profile", choices=("product", "bench"), default=None)
    initialize.add_argument("--embedding-dimensions", type=int, choices=(1024, 2048), default=None)
    serve = bench_commands.add_parser(
        "serve", help="Run the owned benchmark HTTP service (keys only from the environment)",
    )
    serve.add_argument("--workspace", type=path_word, required=True)
    serve.add_argument("--profile", choices=("bench",), default=None)
    serve.add_argument("--embedding-dimensions", type=int, choices=(1024, 2048), default=None)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000, help="0 selects a free port")
    serve.add_argument(
        "--search-timeout-seconds", type=float, default=DEFAULT_REQUEST_TIMEOUT_SECONDS,
    )
    serve.add_argument(
        "--search-profile", choices=SEARCH_PROFILES, default="bench",
        help="bench: the benchmark Search contract; interactive: a memory plugin's Search "
             "(no model calls besides the query embedding, top_k 8 by default and at most "
             "20, compact hits, a deadline with a lexical-routes fallback)",
    )
    serve.add_argument(
        "--search-deadline-seconds", type=float, default=2.5,
        help="The interactive profile's Search deadline; it waits at most 60%% of it "
             "(and 1.5 s) for the query embedding",
    )
    serve.add_argument(
        "--request-contract-version", type=int, choices=(2,),
        default=DEFAULT_REQUEST_CONTRACT_VERSION,
    )
    serve.add_argument(
        "--completion-work-budget-ms", type=int, default=None,
        help="Request-completion work allowance; omitted keeps the stored or default policy",
    )
    serve.add_argument(
        "--provider-census", type=path_word, default=None,
        help="Create this content-free provider HTTP call census (boundary runtime)",
    )
    serve.add_argument(
        "--measurement-output", type=path_word, default=None,
        help="Create this scalar request/finalize measurement JSON after shutdown",
    )
    serve.add_argument(
        "--concurrency", choices=("bench", "interactive"), default="bench",
        help="interactive serves a plugin: Search never waits for a background Add",
    )
    serve.add_argument(
        "--measurement-capacity", type=int, default=_DEFAULT_MEASUREMENT_CAPACITY,
        help="Bound on measured requests and finalizes; overflow only marks it unsealed",
    )
    route = bench_commands.add_parser(
        "route",
        help="Route user-scoped requests to N user_id-sharded quotemem bench serve processes",
    )
    route.add_argument(
        "--shard", action="append", required=True, dest="shards",
        help="A shard's base URL, repeated in frozen shard order (http://127.0.0.1:8001)",
    )
    route.add_argument("--host", default="127.0.0.1")
    route.add_argument("--port", type=int, default=7999)
    route.add_argument(
        "--shape-log", type=path_word, default=None,
        help="Append one value-free JSON shape record per user-route request (off by default)",
    )
    for command in (initialize, serve):
        command.add_argument(
            "--provider-config", type=path_word,
            help="Read nonsecret ProviderConfig JSON; keep API keys in environment variables",
        )
        command.add_argument(
            "--provider-config-sha256",
            help="Require the exact provider-config bytes frozen by a registered caller",
        )
        command.add_argument(
            "--extraction-contract-version", type=int,
            choices=get_args(ExtractionContractVersion), default=None,
            help="Select an explicit frozen extraction contract for a new workspace",
        )
        command.add_argument(
            "--extraction-call-budget-trial", choices=get_args(ExtractionCallBudgetTrial),
            default=None, help="Select a frozen extraction wall budget for a new workspace",
        )
        command.add_argument(
            "--add-mode", choices=get_args(AddMode), default=None,
            help=f"Select the Add mode of a new workspace (default: {DEFAULT_ADD_MODE})",
        )
        command.add_argument(
            "--add-tier-fast-mode", choices=get_args(AddMode), default=None,
            help="Run a user's Adds past a tier threshold in this faster Add mode",
        )
        command.add_argument(
            "--add-tier-fast-from-chunk", type=int, default=None,
            help="The 1-based Add ordinal of a user from which the fast tier runs",
        )
        command.add_argument(
            "--add-tier-fast-from-source-bytes", type=int, default=None,
            help="The cumulative source bytes of a user from which the fast tier runs",
        )
    args = sys.argv[1:]
    if args[:2] == ["import", "sample"]:
        args[:2] = ["sample"]
    elif args[:1] == [PLACE_COMMAND]:
        from quotemem.agent.places.local import build_args

        args = build_args(args)
    elif args[:1] == [FORGET_COMMAND] and "--conversation" in args:
        # A base64url handle can begin with a dash. Bind it to its option before
        # argparse interprets it as another flag. Leave real flags alone.
        from quotemem.core.identity import ContentBindingDigest

        index = args.index("--conversation")
        if index + 1 < len(args) and args[index + 1].startswith("-"):
            try:
                handle = ContentBindingDigest(args[index + 1])
            except QuoteMemError:
                pass
            else:
                args[index:index + 2] = [f"--conversation={handle}"]
    options = parser.parse_args(args)
    agent_result = run_agent_command(options)
    if agent_result is not None:
        return agent_result
    job_result = run_job_command(options)
    if job_result is not None:
        return job_result
    # `quotemem bench init|serve|route`: below, the command is the benchmark command.
    options.command = options.bench_command
    if options.command == "serve":
        # Before the workspace opens and any worker thread allocates.
        limit_malloc_arenas()
    if options.command == "route":
        return _route(options)
    try:
        config = _provider_configuration(options)
        if options.command == "serve":
            return _serve(options, config, inspection=inspection, measurement=measurement)
        with open_initialized_workspace(options.workspace, config, os.environ) as workspace:
            print(
                json.dumps(
                    {
                        "status": "initialized",
                        "generation": workspace.projection.generation,
                        "embedding_state": workspace.drift_state,
                        "mean_cosine_deviation": workspace.mean_cosine_deviation,
                    },
                    sort_keys=True,
                )
            )
    except (QuoteMemError, ValidationError, OSError) as error:
        code = error.code if isinstance(error, QuoteMemError) else (
            "initialization_failed" if options.command == "init" else "configuration_failed"
        )
        detail: dict[str, object] = {"status": "failed", "code": code}
        # Configuration messages name settings, choices and rules, never values.
        if code == "schema_invalid" and isinstance(error, QuoteMemError):
            detail["message"] = in_words(error)
        elif isinstance(error, ValidationError):
            # A rule about several settings has no place of its own and names them itself.
            whole = "" if options.provider_config is None else "--provider-config"
            detail["message"] = "; ".join(
                ": ".join(filter(None, (".".join(map(str, fault["loc"])) or whole,
                                        fault["msg"].removeprefix("Value error, "))))
                for fault in error.errors(
                    include_url=False, include_context=False, include_input=False,
                )
            )
        notice(detail, error=options.command == "serve")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
