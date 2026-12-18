"""``quotemem serve``: compose and run one agent memory service.

Order of a start:

1. Resolve the provider endpoints, the data directory, the store binding and the
   token (``quotemem.agent.settings``). Configuration errors stop here, naming the
   variable to fix, and so does a store another process is using.
2. Bind the HTTP port at once with only ``AgentGateway`` behind it and probe both
   providers, retrying with backoff (1 s doubling to 60 s) until they answer or a
   signal arrives. Meanwhile ``/agent/status`` explains what fails and the memory
   routes answer 503 with ``Retry-After``, so a plugin keeps chatting without memory.
3. Open the store with the bench composition over the routing clients, on a worker
   thread, while the same listener keeps answering 503; then the opened runtime
   takes that listener over. The port is never closed between the phases, so a
   client never sees a refused connection (closing the probing listener before the
   open would refuse connections for as long as the store takes to open). Once the
   store is open the service records its address in ``<data-dir>/service.json``
   (``quotemem.agent.address``), where its clients on this computer find it; it removes
   the record when it stops. A port it cannot bind stops the start with ``port_in_use``,
   naming the program that holds it when the operating system tells.

A provider that fails after startup is handled by the core: Adds wait durably and
resume, and ``/agent/status`` shows each role's latest failure.

Data controls are composed here too: the daily spend guard (``quotemem.agent.spend``),
the privacy-data setting (``QUOTEMEM_PRIVACY_DATA``, ``quotemem.agent.secrets``; the console
changes it while the service runs, `privacy_changed`), the placeholders that replace email
addresses and phone numbers in every provider request (``quotemem.agent.pii``) whatever the
setting, the operator routes and store details (``quotemem.agent.admin``) and the opt-in
automatic quarantine repair (``QUOTEMEM_AUTO_REPAIR=resume|skip``), which logs one line per
action. A start with ``QUOTEMEM_KEEP_SECRETS`` or ``QUOTEMEM_SCRUB_PII`` set prints one line
naming ``QUOTEMEM_PRIVACY_DATA``, which replaced them; they do nothing.

So is the memory console (``quotemem.agent.console``): its sign-in, the client records in
``<data-dir>/console/clients.json`` (written once more when the service stops) and its
routes, which the gateway serves from the first phase on. ``overview`` reports the
service's nonsecret facts (`compose`): its data directory, process id, default user, Add
mode, review, and the models and host names of both providers, never a key. The tray icon
is attached once the port is bound (`start_tray`): in a desktop session it shows the
icon, its "Stop memory service" item stops the service as a signal would (`request_stop`),
and it closes when the service stops. Without one the console says it is unavailable.

So is the cloud copy (``quotemem.cloud``): its scheduler thread starts once the store is
attached and is joined after the drain; the stop signal halts it at once
(`CloudService.halt`: a run under way stops at its next piece), so the stop's time goes to
the drain and what changed is copied after the next start. ``/agent/status``, the console
overview and the tray read its summary.

So is the past-history import (``quotemem.agent.history_import``): its job file is opened
here, and its runner, a task of the serving loop, sends a confirmed import's Adds once the
store serves, resumes a running job after a restart and stops before the drain.

``check`` resolves the same configuration read-only: it creates, binds and writes
nothing, and probes the providers once.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import math
import os
import signal
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit

import httpx
from starlette.types import ASGIApp

from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.agent.address import (
    DEFAULT_PORT,
    address_url,
    bind_problem,
    record_address,
    remove_address,
)
from quotemem.agent.admin import AgentStore, RepairPolicy, repair_policy
from quotemem.agent.console.app import STATIC_DIR, STOPPING, ConsoleApp, console_link
from quotemem.agent.console.assist import Assistant
from quotemem.agent.console.auth import ConsoleAuth
from quotemem.agent.console.clients import CLIENTS_FILE, ClientTracker
from quotemem.agent.gateway import OPENING, AgentGateway, AgentState, is_loopback, plain_address
from quotemem.agent.history_import import HistoryImports
from quotemem.agent.import_routes import GatewayPort
from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.photos import PHOTOS_FILE, SubjectPhotos
from quotemem.agent.pii import has_pii
from quotemem.agent.place_models import PlaceModels
from quotemem.agent.probe import ProbeResult, probe_providers
from quotemem.agent.provider_settings import Applied, ProviderSettings
from quotemem.agent.routing import (
    ProviderHealth,
    ProviderRoutes,
    RoutedAsyncClient,
    RoutedClient,
)
from quotemem.agent.secret_registry import KeptSecrets, store_key
from quotemem.agent.secrets import (
    PRIVACY_DATA_ENV,
    SecretsSetting,
    replaced_variables,
    resolve_setting,
)
from quotemem.agent.settings import (
    AGENT_JOB_ID,
    ROUTED_KEYS,
    RoutedEnvironment,
    bind_store,
    check_binding,
    describe_binding,
    describe_endpoints,
    inspect_store,
    load_token,
    prepare_data_dir,
    read_binding,
    resolve_endpoints,
    resolve_judge,
    resolve_review,
    store_provider_config,
    token_source,
)
from quotemem.agent.sources import SOURCES_FILE, MemorySources
from quotemem.agent.spend import SPEND_FILE, CheckSpend, SpendGuard, SpendLimits
from quotemem.agent.tray.controller import TrayController
from quotemem.agent.users import kept_main_user
from quotemem.agent.utterances import UTTERANCES_FILE, Utterances
from quotemem.agent.value_port import MarkedValues
from quotemem.agent.value_sweeps import ValueSweeper, ValueSweeps
from quotemem.api.bench import DEFAULT_REQUEST_TIMEOUT_SECONDS
from quotemem.api.interactive_search import InteractiveSearch, SearchProfile
from quotemem.cloud.service import CloudService
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import AddMode, ReviewMode
from quotemem.core.forgotten_values import PORT_MARKER
from quotemem.core.model_identity import DEFAULT_CHAT_PATTERN, LOOPBACK_HOSTS
from quotemem.core.platform_files import (
    exclusive_owner,
    local_path,
    open_private_file,
    own_new_files,
)
from quotemem.core.request_budget import DEFAULT_REQUEST_CONTRACT_VERSION
from quotemem.ingestion.early_check import EarlyCheckSettings
from quotemem.ingestion.early_parts import FUSE_FILE, early_search_enabled
from quotemem.providers.config import DEFAULT_ADD_MODE, ProviderConfig, load_credentials
from quotemem.providers.factory import create_providers
from quotemem.service.heap_policy import limit_malloc_arenas
from quotemem.service.listener import UvicornListener, raise_descriptor_limit
from quotemem.service.runtime import BenchRuntime, Concurrency

AUTO_REPAIR_INTERVAL_SECONDS = 30.0
DEFAULT_REQUEST_TIMEOUT = 600.0
"""Seconds one Add or Search may take end to end; a plugin applies shorter deadlines."""
MAX_PROBE_BACKOFF_SECONDS = 60.0
STORE_IN_USE = ("Another QuoteMem process is using this data directory; stop it, or give "
                "this service another --data-dir")


@dataclass(frozen=True)
class AgentServeOptions:
    """Nonsecret options of one agent service.

    Attributes:
        data_dir: The agent data directory.
        host: The listen address; non-loopback requires ``allow_remote``.
        port: The listen port; 0 picks a free one, reported on stdout.
        default_user_id: The user of requests that name none.
        default_top_k: The Search result count when a request names none.
        request_timeout_seconds: The budget of one Add or Search.
        dimensions: The vector dimension of a new store; None keeps the store's.
        add_mode: The Add mode of a new store (None: ``agent``); None keeps an existing store's.
        review: The review of a new ``agent`` store (``--review``; None reads
            ``QUOTEMEM_REVIEW``, then ``standard``); an existing store keeps its own and
            refuses another (``settings.store_provider_config``).
        allow_remote: Permit a non-loopback listen address.
        search_profile: How Search answers; ``interactive`` (the default, a plugin's
            profile: no model call besides the query embedding, compact hits, a deadline
            with a keyword-only fallback) or ``bench``.
        search_deadline_seconds: The interactive profile's Search deadline.
        concurrency: ``interactive`` (the default: Search never waits for an Add, per-user
            delivery queues, recall rows written after the response) or ``bench``.
        privacy_data: ``--privacy-data`` (True keep, False off); None reads
            ``QUOTEMEM_PRIVACY_DATA``, then the data folder's saved setting
            (``quotemem.agent.secrets``).
        multi_user: Keep every ``user_id`` a separate user (``--multi-user``,
            ``QUOTEMEM_MULTI_USER``). Off, the service has one main user and every request
            uses it, whatever ``user_id`` it names (``gateway.AgentGateway.main_user``).
            ``quotemem serve`` turns it off unless asked; a composition in code keeps it on.
        user_configured: Whether ``default_user_id`` was given (``--user-id``,
            ``QUOTEMEM_USER_ID``). Without one, a one-user service keeps the main user its
            first start chose (``users.kept_main_user``).
    """

    data_dir: Path
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    default_user_id: str = "default"
    default_top_k: int = 10
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT
    dimensions: Literal[1024, 2048] | None = None
    add_mode: AddMode | None = None
    review: ReviewMode | None = None
    allow_remote: bool = False
    search_profile: SearchProfile = "interactive"
    search_deadline_seconds: float = 2.5
    concurrency: Concurrency = "interactive"
    privacy_data: bool | None = None
    multi_user: bool = True
    user_configured: bool = True


@dataclass(frozen=True)
class AgentService:
    """A composed agent service before it serves."""

    options: AgentServeOptions
    workspace: Path
    config: ProviderConfig
    routes: ProviderRoutes
    credentials: HTTPCredentials
    state: AgentState
    gateway: AgentGateway
    store: AgentStore
    repair_policy: RepairPolicy = "off"
    early_search: bool = True
    """Whether Search shows what was just said before it is stored (``QUOTEMEM_EARLY_SEARCH``)."""
    secrets: KeptSecrets | None = None
    """The privacy-data setting (``QUOTEMEM_PRIVACY_DATA``) and the registry of kept secret
    values, opened once the folder keeps or kept privacy data."""
    check_routes: ProviderRoutes | None = None
    """The early check's route view (`check_routes`): the same endpoints, PII scrubbing and
    secret placeholders, always without extended thinking, its own health record and its
    share of the spend guard."""
    cloud: CloudService | None = None
    """The cloud copy (``quotemem.cloud``); its scheduler starts once the store is attached."""

    def core_environment(self) -> RoutedEnvironment:
        """The core's environment: the placeholder keys and the current chat model."""
        return RoutedEnvironment(lambda: self.routes.chat, lambda: self.routes.judge)


def notice(value: dict[str, object], *, error: bool = False) -> None:
    """Write one content-free JSON status line."""
    try:
        print(json.dumps(value, sort_keys=True), file=sys.stderr if error else sys.stdout,
              flush=True)
    except (OSError, ValueError):
        pass


def compose(options: AgentServeOptions, environment: Mapping[str, str]) -> AgentService:
    """Resolve and bind everything the service needs, without network access.

    Raises:
        QuoteMemError: For configuration that cannot serve; the message names the fix.
            ``workspace_locked`` (`STORE_IN_USE`) for a store another process holds,
            before its binding or token is written.
        OSError: When the data directory cannot be made private.
    """
    if not options.host or not 0 <= options.port <= 65535:
        raise QuoteMemError("schema_invalid", "The listen address is invalid")
    if options.host not in LOOPBACK_HOSTS and not options.allow_remote:
        raise QuoteMemError("schema_invalid", "A non-loopback --host requires --allow-remote")
    if not 0 < options.request_timeout_seconds <= DEFAULT_REQUEST_TIMEOUT_SECONDS:
        raise QuoteMemError("schema_invalid", "The request timeout is out of range")
    if not 1 <= options.default_top_k <= 100 or not options.default_user_id:
        raise QuoteMemError("schema_invalid", "The Search defaults are invalid")
    if not (math.isfinite(options.search_deadline_seconds)
            and 0 < options.search_deadline_seconds <= options.request_timeout_seconds):
        raise QuoteMemError("schema_invalid", "The Search deadline is out of range")
    chat, embedding = resolve_endpoints(environment)
    judge = resolve_judge(environment)
    limits = SpendLimits.from_environment(environment)
    policy = repair_policy(environment.get("QUOTEMEM_AUTO_REPAIR", ""))
    review = resolve_review(options.review, environment)
    if replaced := replaced_variables(environment):
        notice({"status": "setting_replaced", "variables": replaced, "use": PRIVACY_DATA_ENV,
                "hint": f"Set {PRIVACY_DATA_ENV}=keep|off or --privacy-data instead"},
               error=True)
    own_new_files()
    workspace = prepare_data_dir(options.data_dir)
    if workspace.parent != options.data_dir:
        options = replace(options, data_dir=workspace.parent)
    # Before the binding or the token is written: a refused start writes nothing.
    require_store_free(workspace)
    setting = resolve_setting(options.privacy_data, environment, options.data_dir, write=True)
    config = store_provider_config(
        workspace, dimensions=options.dimensions, add_mode=options.add_mode, review=review,
    )
    if isinstance(embedding.command, LocalModel):
        previous = read_binding(options.data_dir.expanduser())
        if previous:
            check_binding(previous, embedding_model=embedding.model,
                          dimensions=config.embedding_dimensions)
        embedding.command.prepare(config.embedding_dimensions)
    binding = bind_store(
        options.data_dir, embedding_model=embedding.model,
        dimensions=config.embedding_dimensions, chat_model=chat.model,
    )
    token, token_source = load_token(options.data_dir, environment)
    credentials = HTTPCredentials("bearer", token)
    spend = SpendGuard(limits, options.data_dir / SPEND_FILE) if limits.capped else None
    kept = KeptSecrets(setting, options.data_dir.expanduser(), workspace)
    # Placeholders replace every email address and phone number in each provider request,
    # whatever the setting, and in a folder that keeps or kept privacy data every secret the
    # detector finds or the folder registered.
    routes = ProviderRoutes(chat, embedding, config.embedding_dimensions, spend=spend, scrub=True,
                            secrets=kept.wire, judge=judge,
                            calibration_dir=options.data_dir.expanduser(), cache_calibration=True)
    routes.health.kept = setting.kept_store
    check = check_routes(routes)
    state = AgentState(
        store={
            **describe_binding(binding), "data_dir": str(local_path(options.data_dir)),
            "add_mode": config.add_mode or DEFAULT_ADD_MODE, "review": config.review_mode,
            "token_source": token_source,
        },
        health=routes.health,
        endpoints={
            "chat": {"base_url": chat.base_url, "model": chat.model,
                     "structured_output": chat.structured_output,
                     "reasoning": chat.reasoning,
                     **({"reasoning_room": chat.reasoning_room,
                         "reasoning_wait": chat.reasoning_wait}
                        if chat.reasoning == "high" else {})},
            "embedding": {"base_url": embedding.base_url, "model": embedding.model,
                          "send_dimensions": embedding.send_dimensions},
            **({"judge": {"base_url": judge.base_url, "model": judge.model}}
               if judge is not None else {}),
        },
        controls={**setting.controls(), "auto_repair": policy, "spend_capped": limits.capped},
    )
    main_user = (options.default_user_id if options.multi_user or options.user_configured
                 else kept_main_user(options.data_dir.expanduser(), options.default_user_id))
    store = AgentStore()
    gateway = AgentGateway(
        credentials, state, default_user_id=main_user,
        default_top_k=options.default_top_k, store=store, spend=spend,
        self_identity=config.self_identity, secrets=kept,
    )
    gateway.main_user = None if options.multi_user else main_user
    # The store's commits check the marks of forgotten kept values; a store that kept
    # privacy data refuses to store an Add without them (``core.forgotten_values``). Until the
    # folder keeps privacy data there are no marks, and the checks find nothing.
    port = MarkedValues()
    sweeps = ValueSweeps(kept, store, port, log=gateway.log)
    gateway.sweeps = sweeps

    def opening() -> None:
        # Before any Add the last run left goes on and anything is sent of a stored message.
        sweeps.load()
        kept.read_stored(store.cut_messages)

    store.port, store.on_open = port, opening
    if setting.kept_store:
        mark_kept_store(workspace)
    gateway.prepare_privacy = lambda coming: (
        mark_kept_store(workspace) if coming.kept_store else None)
    gateway.on_privacy = lambda now: privacy_changed(now, store, sweeps, (routes, check))
    data_dir = options.data_dir.expanduser().resolve()
    gateway.sources = MemorySources(data_dir / SOURCES_FILE)
    gateway.utterances = Utterances(data_dir / UTTERANCES_FILE, lambda: store_key(workspace))
    gateway.photos = SubjectPhotos(data_dir / PHOTOS_FILE, lambda: store_key(workspace))
    from quotemem import __version__ as release
    from quotemem.agent.place_models import connect as connect_place_models

    gateway.place_models = connect_place_models(
        data_dir, lambda: store_key(workspace), gateway.photos,
        lambda: store if store.open else None, version=release, log=gateway.log)
    # The shutdown enters "stopping" first (`_begin_shutdown`): no build starts after it.
    gateway.place_models.stopping = lambda: state.phase == STOPPING
    # A forget warns about, and removes, the models built from the photos it removes.
    gateway.photo_forgets.models = gateway.place_models
    facts: dict[str, object] = {
        "url": None, "data_dir": str(local_path(data_dir)), "pid": os.getpid(),
        "default_user_id": main_user, "multi_user": options.multi_user,
        "add_mode": config.add_mode or DEFAULT_ADD_MODE, "review": config.review_mode,
        "chat_model": chat.model, "embedding_model": embedding.model,
        "judge_model": None if judge is None else judge.model,
        "chat_host": urlsplit(chat.base_url).hostname,
        "embedding_host": urlsplit(embedding.base_url).hostname,
    }
    def changed(applied: Applied) -> None:
        chat_now, judge_now = applied.chat, applied.judge
        facts.update(chat_model=chat_now.model, chat_host=urlsplit(chat_now.base_url).hostname,
                     embedding_host=urlsplit(applied.embedding.base_url).hostname,
                     judge_model=None if judge_now is None else judge_now.model)
        state.endpoints["chat"].update(base_url=chat_now.base_url, model=chat_now.model)
        state.endpoints["embedding"].update(base_url=applied.embedding.base_url)
        if judge_now is None:
            state.endpoints.pop("judge", None)
        else:
            state.endpoints["judge"] = {"base_url": judge_now.base_url, "model": judge_now.model}
        bind_store(options.data_dir, embedding_model=applied.embedding.model,
                   dimensions=config.embedding_dimensions, chat_model=chat_now.model)

    gateway.console = ConsoleApp(
        gateway, ConsoleAuth(), ClientTracker(data_dir / CLIENTS_FILE), STATIC_DIR,
        info=lambda: dict(facts), tray=None,
        photos=gateway.photos,
        providers=ProviderSettings(environment, routes, views=(check,),
                                   embedding_model=embedding.model, on_change=changed),
    )
    gateway.console.assistant = Assistant(routes, log=gateway.log)
    from quotemem import __version__

    cloud = CloudService(data_dir, store, release=__version__)
    gateway.cloud = cloud
    gateway.imports = HistoryImports(
        data_dir, GatewayPort(gateway, routes.health, limits,
                              address=lambda: ("127.0.0.1", options.port)),
        environment=environment, release=__version__)
    gateway.imports.log = gateway.log
    return AgentService(options, workspace, config, routes, credentials, state, gateway,
                        store, policy, early_search_enabled(environment), kept, check,
                        cloud)


def privacy_changed(setting: SecretsSetting, store: AgentStore, sweeps: ValueSweeps,
                    views: tuple[ProviderRoutes, ...]) -> None:
    """After the console changed the privacy-data setting (a folder that is to keep privacy
    data was marked as a kept store before the change, `mark_kept_store`): its route views
    report the secret counters, and the store's commits read the registry's marks once it is
    open (``ValueSweeps.load``; a store not yet open loads them when it opens)."""
    if not setting.kept_store:
        return
    for view in views:
        view.health.kept = True
    if store.open:
        sweeps.load()


def mark_kept_store(workspace: Path) -> None:
    """Write the store's mark of a folder that keeps or kept secrets (``PORT_MARKER``): its
    store then refuses an Add from a process without the checks of forgotten kept values."""
    path = workspace / PORT_MARKER
    if path.exists():
        return
    descriptor = open_private_file(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write('{"version": 1}\n')


def check_routes(routes: ProviderRoutes) -> ProviderRoutes:
    """The early check's view of ``routes``: the same endpoints, PII scrubbing and secret
    placeholders (``ProviderRoutes.secrets``), every chat call without extended thinking and
    failed (never sent again without it) when the provider refuses the parameter, its own
    health record (reporting the secret counters as the store's does), and its own share of
    the spend guard (`CheckSpend`)."""
    spend = routes.spend
    return ProviderRoutes(
        replace(routes.chat, reasoning="off"), routes.embedding, routes.dimensions,
        health=ProviderHealth(kept=routes.health.kept),
        spend=CheckSpend(spend) if isinstance(spend, SpendGuard) else None,
        scrub=routes.scrub, secrets=routes.secrets, strict_thinking=True,
        judge=None if routes.judge is None else replace(routes.judge, reasoning="off"),
    )


def early_check_settings(
    service: AgentService, client: httpx.Client | None,
) -> EarlyCheckSettings | None:
    """The early check of a served agent, or None when none may run: no client for its
    route view, early search off, a Search profile other than the interactive one, a chat model
    other than the default (``measured_for_early_check``, the model the check was measured
    with), or a provider that refused the ``thinking`` parameter.

    A check that runs reads the same for each Add, so a model changed while the service runs
    (the console's provider settings) stops it: such an Add is ``unsupported`` and waits for
    its review."""
    view = service.check_routes
    if client is None or view is None or not service.early_search or (
            service.options.search_profile != "interactive") or (
            service.routes.thinking_refused() or view.thinking_refused()) or (
            not measured_for_early_check(service.routes.chat.model)):
        return None
    inference = create_providers(
        service.config, load_credentials(service.config, ROUTED_KEYS), client,
        environment=RoutedEnvironment(lambda: view.chat, lambda: view.judge)).inference
    spend = service.gateway.spend
    routes = service.routes
    return EarlyCheckSettings(
        scrub=routes.scrub, pii=has_pii, inference=inference,
        thinking_refused=lambda: routes.thinking_refused() or view.thinking_refused() or (
            not measured_for_early_check(routes.chat.model)),
        admit=spend.admit_check if spend is not None else lambda: True,
        fuse_path=service.options.data_dir.expanduser().resolve() / FUSE_FILE,
    )


def measured_for_early_check(model: str) -> bool:
    """Whether the early check may call ``model``: a name of the default chat model
    (``DEFAULT_CHAT_PATTERN``), the model its prompts and thresholds were measured with."""
    return DEFAULT_CHAT_PATTERN.fullmatch(model) is not None


def check(
    options: AgentServeOptions, environment: Mapping[str, str], *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, object]:
    """Resolve the service's configuration and probe the providers, read-only.

    The store, token and spend ledger are left untouched. A local model can
    populate its separate download cache.
    Configuration errors raise exactly as ``compose`` would, and so does a
    Windows token under which the store's new files would not be owned by the user.

    Returns:
        The report: ``ok``, the failing role and hint, the store and providers.
    """
    if options.host not in LOOPBACK_HOSTS and not options.allow_remote:
        raise QuoteMemError("schema_invalid", "A non-loopback --host requires --allow-remote")
    chat, embedding = resolve_endpoints(environment)
    limits = SpendLimits.from_environment(environment)
    policy = repair_policy(environment.get("QUOTEMEM_AUTO_REPAIR", ""))
    own_new_files()
    store, dimensions = inspect_store(
        options.data_dir, embedding_model=embedding.model, dimensions=options.dimensions,
        add_mode=options.add_mode, review=resolve_review(options.review, environment),
    )
    store["token_source"] = token_source(options.data_dir, environment)
    routes = ProviderRoutes(chat, embedding, dimensions, scrub=True,
                            judge=resolve_judge(environment),
                            calibration_dir=options.data_dir.expanduser())
    setting = resolve_setting(options.privacy_data, environment, options.data_dir, write=False)
    local = embedding.command if isinstance(embedding.command, LocalModel) else None
    if local:
        local.prepare(dimensions)
    try:
        with RoutedClient(routes, transport=transport) as client:
            result = probe_providers(client, routes)
    finally:
        if local:
            local.close()
    providers = routes.health.snapshot()
    ok, role, code, hint = result.ok, result.role, result.code, result.hint
    refused = [name for name, record in providers.items() if record.get("model_mismatch")]
    if ok and refused:
        # Never report ok over a reply the routing refused, however the probe read it.
        ok, role, code = False, refused[0], "model_mismatch"
        hint = (f"The {refused[0]} provider answered as another model; see "
                "/agent/status providers or set the model or its pattern")
    return {
        "status": "checked", "ok": ok, "role": role, "code": code,
        "hint": hint, "provider_code": result.provider_code, "store": store,
        "controls": {**setting.controls(), "auto_repair": policy,
                     "spend": limits.describe() if limits.capped else None,
                     **({"replaced_variables": replaced}
                        if (replaced := replaced_variables(environment)) else {})},
        "providers": {
            "chat": {"base_url": chat.base_url, "model": chat.model, **providers["chat"]},
            "embedding": {"base_url": embedding.base_url, "model": embedding.model,
                          **providers["embedding"]},
            **({"judge": {"base_url": routes.judge.base_url, "model": routes.judge.model}}
               if routes.judge is not None else {}),
        },
        "settings": describe_endpoints(environment),
    }


class _AutoRepair(threading.Thread):
    """Every interval: sweep the forget intents that expired unconfirmed, keeping only their
    binding (``AgentStore.expire_forget_intents``), and apply the opt-in quarantine policy;
    one log line per repair action. With ``sources``, it also settles every user's
    memory sources (``MemorySources.sweep``) every interval, so a forget that completed in
    the background or before a restart drops their rows; with ``photos``, it shreds the
    photos of subjects such a forget took (``SubjectPhotos.sweep``)."""

    def __init__(self, store: AgentStore, policy: RepairPolicy, interval: float,
                 sources: MemorySources | None = None,
                 photos: SubjectPhotos | None = None,
                 place_models: PlaceModels | None = None) -> None:
        super().__init__(name="quotemem-auto-repair", daemon=True)
        self._store = store
        self._sources = sources
        self._photos = photos
        self._place_models = place_models
        self._policy: RepairPolicy = policy
        self._interval = interval
        self.stopped = threading.Event()

    def run(self) -> None:
        while not self.stopped.wait(self._interval):
            self._sweep()
            try:
                self._store.expire_forget_intents()
            except (QuoteMemError, RuntimeError) as error:
                notice({"status": "forget_intent_sweep", "ok": False,
                        "code": getattr(error, "code", "service_unhealthy")}, error=True)
            try:
                actions = self._store.auto_repair(self._policy)
            except QuoteMemError as error:
                actions = [{"ok": False, "code": error.code}]
            for action in actions:
                notice({"status": "auto_repair", "policy": self._policy, **{
                    key: value for key, value in action.items() if key != "user_id"
                }, "scope": "user"}, error=not action.get("ok"))

    def _sweep(self) -> None:
        self._sweep_photos()
        self.sweep_place_models()
        sources = self._sources
        if sources is None:
            return
        try:
            dropped, failed = sources.sweep(self._store)
        except (OSError, RuntimeError, sqlite3.Error, QuoteMemError) as error:
            notice({"status": "memory_sources_sweep", "ok": False,
                    "error": type(error).__name__}, error=True)
            return
        if dropped or failed:
            notice({"status": "memory_sources_sweep", "ok": not failed, "dropped": dropped,
                    "users_unread": failed}, error=bool(failed))

    def _sweep_photos(self) -> None:
        photos = self._photos
        if photos is None:
            return
        try:
            shredded, failed = photos.sweep(self._store)
        except (OSError, RuntimeError, sqlite3.Error, QuoteMemError) as error:
            notice({"status": "subject_photos_sweep", "ok": False,
                    "error": type(error).__name__}, error=True)
            return
        if shredded or failed:
            notice({"status": "subject_photos_sweep", "ok": not failed, "shredded": shredded,
                    "users_unread": failed}, error=bool(failed))

    def sweep_place_models(self) -> None:
        models = self._place_models
        if models is None or not self._store.open:
            return
        try:
            removed, failed = models.sweep()
        except (OSError, sqlite3.Error, ValueError) as error:
            notice({"status": "place_models_sweep", "ok": False,
                    "error": type(error).__name__}, error=True)
            return
        if removed or failed:
            notice({"status": "place_models_sweep", "ok": not failed, "removed": removed,
                    "users_unread": failed}, error=bool(failed))

    def recover_photos(self) -> None:
        """Recover before serving. Busy users remain fenced until a sweep succeeds."""
        photos = self._photos
        if photos is None:
            return
        for user in photos.debts.users():
            try:
                photos.recover(user, self._store)
            except (OSError, QuoteMemError, sqlite3.Error, ValueError, RuntimeError):
                notice({"status": "subject_photos_sweep", "ok": False}, error=True)


def _begin_shutdown(service: AgentService) -> None:
    """Close build admission before the first drain, even if startup never finished."""
    console = service.gateway.console
    with console.builds.admission if console is not None else contextlib.nullcontext():
        service.state.enter("stopping")


async def bind_gateway(service: AgentService) -> UvicornListener:
    """Bind the port with only the gateway behind it; every memory route answers 503.

    The same listener serves through the probing and opening phases and is then
    taken over by the opened runtime, so the port never refuses a connection.

    Raises:
        QuoteMemError: ``port_in_use`` when the port is held or refused (`bind_problem`
            names the holder and the fix); ``service_unhealthy`` when it cannot be bound
            within 30 seconds for another reason.
    """
    options = service.options
    listener = UvicornListener(service.gateway, host=options.host, port=options.port)
    try:
        await listener.start(time.monotonic() + 30)
    except BaseException as error:
        _begin_shutdown(service)
        await drain_listener(listener)
        if isinstance(error, QuoteMemError):
            problem = await asyncio.to_thread(bind_problem, options.host, options.port)
            if problem is not None:
                raise QuoteMemError("port_in_use", problem) from None
        raise
    return listener


async def drain_listener(listener: UvicornListener) -> bool:
    """Withdraw and join a listener the runtime has not taken over; False on timeout."""
    listener.withdraw()
    deadline = time.monotonic() + 10
    while not await listener.drain(deadline):
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.05)
    return True


async def wait_for_providers(
    service: AgentService, client: httpx.Client, *,
    probe: Callable[[httpx.Client, ProviderRoutes], ProbeResult] = probe_providers,
    first_backoff_seconds: float = 1.0,
) -> bool:
    """Probe both providers, with backoff, until they answer or a signal arrives.

    The caller keeps the gateway listener bound meanwhile (`bind_gateway`).

    Returns:
        True once both providers answered; False when a signal stopped the wait.
    """
    from quotemem.api.cli import stop_signals

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    installed: list[signal.Signals] = []
    previous = {signum: signal.getsignal(signum) for signum in stop_signals()}
    for signum in previous:
        if os.name == "nt":
            signal.signal(signum, lambda _signum, _frame: loop.call_soon_threadsafe(stop.set))
        else:
            loop.add_signal_handler(signum, stop.set)
        installed.append(signum)
    try:
        backoff = first_backoff_seconds
        while not stop.is_set():
            result = await asyncio.to_thread(probe, client, service.routes)
            if stop.is_set():
                return False
            service.state.probed(ok=result.ok, role=result.role, code=result.code,
                                 hint=result.hint)
            if result.ok:
                routes = service.routes
                notice({"status": "providers_ready", "chat_model": routes.chat.model,
                        "chat_resolved_model": result.resolved_model,
                        "judge_model": None if routes.judge is None else routes.judge.model,
                        "embedding_model": routes.embedding.model})
                return True
            if result.code == "calibration_failed":
                raise QuoteMemError("provider_unavailable", result.hint or "Calibration failed")
            notice({"status": "providers_unavailable", "role": result.role,
                    "code": result.code, "hint": result.hint,
                    "retry_seconds": backoff}, error=True)
            try:
                await asyncio.wait_for(stop.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(backoff * 2, MAX_PROBE_BACKOFF_SECONDS)
        return False
    finally:
        for signum in installed:
            if os.name != "nt":
                loop.remove_signal_handler(signum)
            signal.signal(signum, previous[signum])


def agent_runtime(
    service: AgentService, client: httpx.Client, *,
    async_transport: httpx.AsyncBaseTransport | None = None,
    check_client: httpx.Client | None = None,
) -> BenchRuntime:
    """The bench runtime over the routing clients, its controller captured by the store.

    It serves the options' Search profile and concurrency, by default the plugin's:
    the interactive Search profile and interactive concurrency. Its background Add
    completions are counted in the status (``adds.completing``), held while the daily
    spend cap is reached and read the store's deletions, results and erase epochs
    (``service/add_followup.py``). ``check_client`` routes through the early check's view
    (`check_routes`); without it no early check runs (`early_check_settings`).
    """
    from quotemem.api.cli import bench_runtime, serving_controller_factory
    from quotemem.service.forget import ForgetService

    options = service.options
    runtime = bench_runtime(
        service.workspace, service.config, service.core_environment(), job_id=AGENT_JOB_ID,
        credentials=service.credentials,
        search_timeout_seconds=service.options.request_timeout_seconds,
        request_contract_version=DEFAULT_REQUEST_CONTRACT_VERSION, client=client,
        async_client_factory=lambda: RoutedAsyncClient(service.routes, transport=async_transport),
        measurement=None, inspection=None,
        controller_factory=service.store.capturing(serving_controller_factory()),
        interactive=InteractiveSearch.within(options.search_deadline_seconds,
                                             early_parts=service.early_search)
        if options.search_profile == "interactive" else None,
        concurrency=options.concurrency,
        recorded_query=lambda text, user_id: service.gateway.search_queries.recorded(
            text, user_id),
        forget_factory=ForgetService if service.gateway.sweeps is None
        else service.store.forgetting(service.gateway.sweeps.chat_watch),
    )
    def progress(step: str) -> None:
        service.state.opening_step(step)
        notice({"status": "opening_step", **service.state.startup()})

    runtime.opening_progress = progress
    service.state.followups_running = runtime.followups_running
    service.state.add_forgets = runtime.add_forgets
    if service.gateway.spend is not None:
        runtime.followup_hold = service.gateway.spend.exhausted
    runtime.early_check = early_check_settings(service, check_client)
    view = service.check_routes

    def early_check() -> dict[str, object] | None:
        status = runtime.early_check_status()
        if status is None or view is None:
            return status
        spend = service.gateway.spend
        return {**status, "provider": view.health.snapshot()["chat"],
                **({"spend": spend.snapshot()["check"]} if spend is not None else {})}

    service.state.early_check = early_check

    runtime.followup_store = service.store

    def overtaken() -> dict[str, int]:
        followups = runtime.followups
        return {"readmitted": 0, "unstored": 0} if followups is None else followups.readmissions()

    def refused() -> list[tuple[str, str, str]]:
        followups = runtime.followups
        return [] if followups is None else followups.refused()

    service.state.followups_overtaken = overtaken
    service.state.followups_refused = refused
    console = service.gateway.console
    if console is not None and console.assistant is not None:
        # The console's assistant calls the chat provider through this same routed client.
        console.assistant.bind(client)
    return runtime


def agent_front(
    service: AgentService, runtime: BenchRuntime, *,
    repair_interval_seconds: float = AUTO_REPAIR_INTERVAL_SECONDS,
) -> tuple[Callable[[ASGIApp], ASGIApp], _AutoRepair | None]:
    """The ``wrap_app`` that binds the store to the started runtime and the gateway.

    Returns:
        (the wrapper, the housekeeping thread it starts: the forget intent sweep, and the
        automatic repair unless that is off). The caller sets the thread's ``stopped`` once
        the runtime stops; in a folder that keeps or kept secrets that also stops the thread
        the wrapper starts for the sweeps of forgotten kept values (``agent.value_sweeps``).
    """
    repair = _AutoRepair(service.store, service.repair_policy, repair_interval_seconds,
                         service.gateway.sources, service.gateway.photos,
                         service.gateway.place_models)
    sweeps = service.gateway.sweeps
    sweeper = None if sweeps is None else ValueSweeper(sweeps, repair.stopped)

    def front(app: ASGIApp) -> ASGIApp:
        service.store.attach(runtime.lifetime)
        # Recover outstanding key deletions before any request or cloud copy.
        repair.recover_photos()
        repair.start()
        if service.gateway.place_models is not None:
            # Before serving: remove models whose memory photos went while it was stopped.
            repair.sweep_place_models()
            service.gateway.place_models.jobs.start()
        if sweeper is not None:
            sweeper.start()
        if service.cloud is not None:
            service.cloud.start()
        return service.gateway.serving(app)

    return front, repair


def request_stop() -> None:
    """Stop this service as SIGTERM (POSIX) or Ctrl+C (Windows) would, from any thread.

    The tray's "Stop memory service" item calls it: the handler of the current phase (the
    provider wait's, then the server's) runs the same graceful shutdown as ``quotemem stop``.
    """
    if os.name == "nt":
        signal.raise_signal(signal.SIGINT)
    else:
        os.kill(os.getpid(), signal.SIGTERM)


def tray_snapshot(service: AgentService) -> dict[str, object]:
    """The status document the tray reads every few seconds, without the event loop.

    The state's snapshot, plus the day's spend and the store details (cached by the store)
    once the store is open, so the icon shows a reached spend cap, a quarantined user or a
    forget that needs attention as ``/agent/status`` does.
    """
    document = service.state.snapshot()
    gateway = service.gateway
    if gateway.spend is not None:
        document["spend"] = gateway.spend.snapshot()
    store = gateway.store
    if store is not None and gateway.inner is not None and store.open:
        try:
            details = store.details()
        except QuoteMemError as error:
            details = {"unavailable": error.code}
        document["store"] = {**cast(dict[str, object], document["store"]), **details}
    if service.cloud is not None:
        document["cloud"] = service.cloud.summary()
    return document


def _reaches_loopback(host: str) -> bool:
    """Whether a service listening on ``host`` answers on this computer's loopback address:
    a loopback address, ``localhost``, or every address (``0.0.0.0``, ``::``)."""
    if host.strip().lower() == "localhost" or is_loopback(host):
        return True
    try:
        return ipaddress.ip_address(plain_address(host)).is_unspecified
    except ValueError:
        return False


def start_tray(service: AgentService, port: int,
               environ: Mapping[str, str] | None = None) -> TrayController | None:
    """Start the tray icon of a service bound to ``port``; None when it has no console, or
    listens on an address that is neither this computer's loopback nor every address
    (the console answers only on loopback, so the icon could open nothing).

    The controller decides by itself whether to show an icon (``QUOTEMEM_TRAY``, a desktop
    session, a host for this platform) and never raises; the console's ``tray`` is set
    either way, so the console can say why there is no icon.
    """
    console = service.gateway.console
    host = service.options.host
    if console is None or not _reaches_loopback(host):
        return None
    auth, tracker = console.auth, console.tracker
    link_host = host if is_loopback(host) else "127.0.0.1"
    tray = TrayController(
        snapshot=lambda: tray_snapshot(service),
        clients=lambda: {"clients": tracker.clients()},
        link=lambda: console_link(port, auth.mint_code(), host=link_host),
        section_link=lambda section: console_link(port, auth.mint_code(section), host=link_host,
                                                  section=section),
        sync_now=None if service.cloud is None else service.cloud.request_sync,
        stop=request_stop,
        data_dir=service.options.data_dir.expanduser().resolve(),
        environ=os.environ if environ is None else environ,
    )
    console.tray = tray
    tray.start()
    if service.cloud is not None:
        service.cloud.approvals.present = lambda message: _present_approval(tray, message)
    return tray


def _present_approval(tray: TrayController, message: str) -> bool:
    """Show an approval on every local channel that is up: a native notification can be
    dropped silently (notifications turned off, no notification daemon), so a foreground
    terminal shows the code as well."""
    from quotemem.cloud.approval import terminal_approval

    notified = tray.show_cloud_approval(message)
    printed = terminal_approval(message)
    return notified or printed


async def serve_agent(
    service: AgentService, client: httpx.Client, open_runtime: Callable[[], BenchRuntime], *,
    probe: Callable[[httpx.Client, ProviderRoutes], ProbeResult] = probe_providers,
    first_backoff_seconds: float = 1.0,
) -> int:
    """Bind, probe, open and serve on one port; the process exit code.

    The port is bound first and stays bound: while the providers are probed and the
    store opens, ``/memory/add``, ``/memory/search`` and the other memory routes answer 503
    with ``Retry-After``, and ``/agent/ready`` and ``/agent/status`` answer at once.

    Args:
        service: The composed service.
        client: The provider client the probes and the runtime share.
        open_runtime: Builds the (unstarted) runtime once the providers answer.
        probe: The provider probe (tests replace it).
        first_backoff_seconds: The first wait after a failed probe.

    However it ends, the console's client records are written once more and the memory
    sources' file is closed.
    """
    try:
        return await _serve_agent(service, client, open_runtime, probe=probe,
                                  first_backoff_seconds=first_backoff_seconds)
    finally:
        command = service.routes.embedding.command
        if isinstance(command, LocalModel):
            await asyncio.to_thread(command.close)
        tracker = service.gateway.tracker
        if tracker is not None:
            await asyncio.to_thread(tracker.flush)
        sources = service.gateway.sources
        if sources is not None:
            await asyncio.to_thread(sources.close)
        photos = service.gateway.photos
        if photos is not None:
            await asyncio.to_thread(photos.close)
        imports = service.gateway.imports
        if imports is not None:
            await asyncio.to_thread(imports.store.close)


async def _serve_agent(
    service: AgentService, client: httpx.Client, open_runtime: Callable[[], BenchRuntime], *,
    probe: Callable[[httpx.Client, ProviderRoutes], ProbeResult],
    first_backoff_seconds: float,
) -> int:
    listener = await bind_gateway(service)
    port = listener.port
    notice({"status": "probing", "port": port})
    tray = start_tray(service, port)
    try:
        return await _serve_bound(service, client, open_runtime, listener, port, probe=probe,
                                  first_backoff_seconds=first_backoff_seconds)
    finally:
        if tray is not None:
            await asyncio.to_thread(tray.close)


async def _serve_bound(
    service: AgentService, client: httpx.Client, open_runtime: Callable[[], BenchRuntime],
    listener: UvicornListener, port: int, *,
    probe: Callable[[httpx.Client, ProviderRoutes], ProbeResult],
    first_backoff_seconds: float,
) -> int:
    from quotemem.api.cli import serve_bench

    try:
        ready = await wait_for_providers(
            service, client, probe=probe, first_backoff_seconds=first_backoff_seconds,
        )
        runtime = open_runtime() if ready else None
    except BaseException:
        _begin_shutdown(service)
        await drain_listener(listener)
        raise
    if runtime is None:
        _begin_shutdown(service)
        return 0 if await drain_listener(listener) else 1
    service.state.enter(OPENING)
    notice({"status": "opening", "port": port})
    front, repair = agent_front(service, runtime)
    recorded: list[str] = []
    console = service.gateway.console
    phone = console.phone if console is not None else None

    def opened(app: ASGIApp) -> ASGIApp:
        # serve_bench wraps the runtime once it started, so the store is open and its
        # lock held: no other service of this data directory runs when it is recorded.
        wrapped = front(app)
        if phone is not None:
            phone.start()
        if (nonce := record_service_address(service, port)) is not None:
            recorded.append(nonce)
        return wrapped

    cloud = service.cloud
    imports = service.gateway.imports
    stop_imports = asyncio.Event()
    # The past-history import sends its Adds once the store serves; it stops before the drain.
    importing = None if imports is None else asyncio.create_task(imports.run(stop_imports))

    photos = service.gateway.photos

    async def halt(clean: bool) -> None:
        _begin_shutdown(service)
        if phone is not None:
            await phone.close()
        stop_imports.set()
        if cloud is not None:
            cloud.halt()
        if service.gateway.place_models is not None:
            # Stops a running build (its engine process too); it is queued again at start.
            await asyncio.to_thread(service.gateway.place_models.jobs.stop)
        if clean and photos is not None:
            # A last settle while the store is open: an export of the stopped folder carries
            # only photos checked after the store's last change (``SubjectPhotos.records``).
            with contextlib.suppress(OSError, sqlite3.Error, QuoteMemError):
                await asyncio.to_thread(photos.sweep, service.store)

    try:
        return await serve_bench(
            runtime, host=service.options.host, port=port, wrap_app=opened,
            listener=listener, on_failure=explain_failure, before_drain=halt,
        )
    finally:
        if phone is not None:
            await phone.close()
        stop_imports.set()
        if importing is not None:
            importing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await importing
        if repair is not None:
            repair.stopped.set()
        if cloud is not None:
            await asyncio.to_thread(cloud.stop)
        for nonce in recorded:
            with contextlib.suppress(OSError):
                remove_address(service.options.data_dir.expanduser().resolve(), nonce)


def record_service_address(service: AgentService, port: int) -> str | None:
    """Record where the service listens in ``<data-dir>/service.json`` (`record_address`).

    Returns:
        The record's nonce; None when the host is not reached through loopback or the
        file cannot be written (the clients then use QUOTEMEM_URL or the default address).
    """
    url = address_url(service.options.host, port)
    if url is None:
        return None
    from quotemem import __version__

    try:
        nonce = record_address(service.options.data_dir.expanduser().resolve(), url,
                               release=__version__)
    except (OSError, QuoteMemError) as error:
        notice({"status": "address_not_recorded", "error": type(error).__name__}, error=True)
        return None
    service.gateway.address_nonce = nonce
    notice({"status": "address_recorded", "url": url})
    return nonce


def run_agent(
    options: AgentServeOptions, environment: Mapping[str, str], *,
    transport: httpx.BaseTransport | None = None,
    async_transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Run one agent service until a signal; the process exit code.

    Args:
        options: The service options.
        environment: Provider and token variables.
        transport: A provider transport replacing the network (tests).
        async_transport: Its asynchronous counterpart.
    """
    limit_malloc_arenas()
    raise_descriptor_limit()
    service = compose(options, environment)
    notice({"status": "agent_configured", "data_dir": str(local_path(options.data_dir)),
            "token_source": service.state.store["token_source"],
            "chat_model": service.routes.chat.model,
            "embedding_model": service.routes.embedding.model,
            "dimensions": service.config.embedding_dimensions,
            "review": service.config.review_mode,
            "privacy_data": None if service.secrets is None else service.secrets.setting.name})
    view = service.check_routes or check_routes(service.routes)
    with RoutedClient(service.routes, transport=transport) as client, RoutedClient(
            view, transport=transport) as check_client:
        return asyncio.run(serve_agent(
            service, client,
            lambda: agent_runtime(service, client, async_transport=async_transport,
                                  check_client=check_client),
        ))


def require_store_free(workspace: Path) -> None:
    """Refuse at once a store another process holds (`compose` calls it).

    The service's own storage owner takes the same lock when the store opens; this
    early look names the cause before anything is written, the port is bound or a
    provider is called.

    Raises:
        QuoteMemError: ``workspace_locked`` with `STORE_IN_USE`.
    """
    try:
        with exclusive_owner(workspace):
            pass
    except QuoteMemError as error:
        if error.code == "workspace_locked":
            raise QuoteMemError("workspace_locked", STORE_IN_USE) from None
        raise


def _store_locked(error: BaseException) -> bool:
    """Whether the storage owner failed because another process holds the store's lock:
    an `OwnershipError` caused by the lock's `BlockingIOError` (as `read_offline` reads it)."""
    from quotemem.service.ownership import OwnershipError

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if isinstance(current, OwnershipError) and isinstance(current.__cause__, BlockingIOError):
            return True
        seen.add(id(current))
        current = current.__cause__
    return False


def explain_failure(error: BaseException) -> None:
    """Explain a store locked by another process or refused for its schema or settings."""
    from quotemem.agent.rebuild import describe_upgrade

    if _store_locked(error):
        notice({"status": "failed", "code": "workspace_locked", "message": STORE_IN_USE},
               error=True)
    elif isinstance(error, QuoteMemError) and (hint := describe_upgrade(error.code)) is not None:
        notice({"status": "store_unopenable", "code": error.code, **hint}, error=True)
