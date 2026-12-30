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
the settings' owner (``quotemem.core.settings``: checked before anything is written, saved
when the store opens, a switch turned while the service runs) with what the privacy-data
switch does (``quotemem.agent.privacy``), the placeholders that replace email addresses and
phone numbers in every provider request (``quotemem.agent.pii``) whatever the switch says,
and the operator routes and store details (``quotemem.agent.admin``).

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
import os
import signal
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Final, Literal, cast
from urllib.parse import urlsplit

import httpx
from starlette.types import ASGIApp

from quotemem.adapters.http.auth import HTTPCredentials
from quotemem.agent.address import (
    address_url,
    bind_problem,
    of_this_computer,
    record_address,
    remove_address,
)
from quotemem.agent.admin import AgentStore
from quotemem.agent.console.app import STATIC_DIR, STOPPING, ConsoleApp, console_link
from quotemem.agent.console.assist import Assistant
from quotemem.agent.console.auth import ConsoleAuth
from quotemem.agent.console.clients import CLIENTS_FILE, ClientTracker
from quotemem.agent.disk_state import DiskState
from quotemem.agent.gateway import (
    OPENING,
    AgentGateway,
    AgentState,
    is_loopback,
    plain_address,
    provider_report,
)
from quotemem.agent.history_import import HistoryImports
from quotemem.agent.import_routes import GatewayPort
from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.photos import PHOTOS_FILE, SubjectPhotos
from quotemem.agent.pii import has_pii
from quotemem.agent.place_models import PlaceModels
from quotemem.agent.privacy import Privacy, followed, refuse_unfinished
from quotemem.agent.privacy_removal import Blocked, Parts, PrivacyRemoval, Remover
from quotemem.agent.probe import ProbeResult, probe_embedding, probe_providers
from quotemem.agent.provider_settings import ProviderSettings, ServiceModels
from quotemem.agent.routing import (
    Models,
    ProviderRoutes,
    RoutedAsyncClient,
    RoutedClient,
)
from quotemem.agent.secret_registry import store_key
from quotemem.agent.settings import (
    ROUTED_KEYS,
    RoutedEnvironment,
    bind_store,
    check_binding,
    default_data_dir,
    describe_endpoints,
    inspect_store,
    load_token,
    prepare_data_dir,
    read_binding,
    store_provider_config,
    token_source,
)
from quotemem.agent.sources import SOURCES_FILE, MemorySources
from quotemem.agent.spend import SPEND_FILE, SpendGuard, SpendLimits
from quotemem.agent.tray.controller import TrayController
from quotemem.agent.users import (
    MAX_USER_ID_CHARS,
    check_main_user,
    default_user_id,
    kept_main_user,
)
from quotemem.agent.utterances import UTTERANCES_FILE, Utterances
from quotemem.agent.value_port import MarkedValues
from quotemem.agent.value_sweeps import ValueSweeper, ValueSweeps
from quotemem.api.interactive_search import InteractiveSearch, SearchProfile
from quotemem.cloud.service import CloudService
from quotemem.core import service_log
from quotemem.core.bootstrap import ProviderAnswer
from quotemem.core.errors import OtherRelease, QuoteMemError, in_words
from quotemem.core.extraction_policy import AddMode, ReviewMode
from quotemem.core.failure_reason import failure_reason
from quotemem.core.model_identity import DEFAULT_CHAT_PATTERN, LOOPBACK_HOSTS
from quotemem.core.platform_files import (
    STORE_IN_USE,
    closings,
    exclusive_owner,
    local_path,
    own_new_files,
    replace_private,
    storage_path,
    validate_private_path,
)
from quotemem.core.request_budget import DEFAULT_REQUEST_CONTRACT_VERSION
from quotemem.core.service_log import Place
from quotemem.core.settings import (
    FORGET_SETTINGS,
    KEEP,
    MODELS,
    OFF,
    ON,
    PRIVACY_DATA,
    TABLE,
    Settings,
    Snapshot,
    Start,
    of_start,
    read_start,
)
from quotemem.core.terminal import notice
from quotemem.ingestion.early_check import EarlyCheckSettings
from quotemem.ingestion.early_parts import FUSE_FILE
from quotemem.providers.adapters import ProviderError
from quotemem.providers.config import (
    AGENT_JOB_ID,
    DEFAULT_ADD_MODE,
    ProviderConfig,
    load_credentials,
)
from quotemem.providers.contracts import EmbeddingResult
from quotemem.providers.factory import create_providers
from quotemem.service.heap_policy import limit_malloc_arenas
from quotemem.service.lifecycle import StartEnded
from quotemem.service.listener import (
    UvicornListener,
    raise_descriptor_limit,
    told_by_the_listener,
)
from quotemem.service.runtime import BenchRuntime, Concurrency

HOUSEKEEPING_INTERVAL_SECONDS = 30.0
SWEEP_STOP_SECONDS = 5.0
"""The longest a stop waits for the sweeps that are running."""
DEFAULT_REQUEST_TIMEOUT = float(TABLE["request_timeout_seconds"].default)
"""Seconds one Add or Search may take end to end; a plugin applies shorter deadlines."""
MAX_PROBE_BACKOFF_SECONDS = 60.0



@dataclass(frozen=True)
class AgentServeOptions:
    """Nonsecret options of one agent service. The values and defaults of all but the two that
    code alone gives (``multi_user``, ``user_configured``) are those of ``core.settings_table``.

    Attributes:
        data_dir: The agent data directory.
        host: The listen address; non-loopback requires ``allow_remote``.
        port: The listen port; 0 picks a free one, reported on stdout.
        default_user_id: The user of requests that name none.
        default_top_k: The Search result count when a request names none.
        request_timeout_seconds: The budget of one Add or Search.
        dimensions: The vector dimension of a new store; None keeps the store's.
        add_mode: The Add mode of a new store (None: ``agent``); None keeps an existing store's.
        review: The review of a new ``agent`` store; None asks the variable, then counts as
            ``standard``. An existing store keeps its own and refuses another
            (``settings.store_provider_config``).
        allow_remote: Permit a non-loopback listen address.
        search_profile: How Search answers; ``interactive`` (the default, a plugin's
            profile: no model call besides the query embedding, compact hits, a deadline
            with a keyword-only fallback) or ``bench``.
        search_deadline_seconds: The interactive profile's Search deadline.
        search_embedding_seconds: How long to wait for a query vector within that deadline.
        concurrency: ``interactive`` (the default: Search never waits for an Add, per-user
            delivery queues, recall rows written after the response) or ``bench``.
        privacy_data: ``--privacy-data``, ``keep`` or ``off``; None asks the variable, then
            the folder (``quotemem.core.settings``).
        lock_settings: ``--lock-settings``, ``on`` or ``off``; None asks the variable.
        multi_user: Keep every ``user_id`` a separate user (``--multi-user``,
            ``QUOTEMEM_MULTI_USER``). Off, the service has one main user and every request
            uses it, whatever ``user_id`` it names (``gateway.AgentGateway.main_user``).
            ``quotemem serve`` turns it off unless asked; a composition in code keeps it on.
        user_configured: Whether ``default_user_id`` was given (``--user-id``,
            ``QUOTEMEM_USER_ID``). Without one, a one-user service keeps the main user its
            first start chose (``users.kept_main_user``).
        start: What the command line and the variables say, when these options come from them
            (`options_of`). None reads the variables beside these options.
    """

    data_dir: Path
    host: str = TABLE["host"].default
    port: int = int(TABLE["port"].default)
    default_user_id: str = "default"
    default_top_k: int = int(TABLE["default_top_k"].default)
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT
    dimensions: Literal[1024, 2048] | None = None
    add_mode: AddMode | None = None
    review: ReviewMode | None = None
    allow_remote: bool = False
    search_profile: SearchProfile = "interactive"
    search_deadline_seconds: float = float(TABLE["search_deadline_seconds"].default)
    search_embedding_seconds: float = float(TABLE["search_embedding_seconds"].default)
    concurrency: Concurrency = "interactive"
    privacy_data: str | None = None
    lock_settings: str | None = None
    multi_user: bool = True
    user_configured: bool = True
    start: Start | None = None


def data_dir_of(start: Start, environment: Mapping[str, str]) -> Path:
    """The data folder of a start that is read, with or without its other settings."""
    folder = start.get("data_dir")
    return (default_data_dir(environment) if folder is None
            else storage_path(Path(folder))).expanduser()


def options_of(start: Start, environment: Mapping[str, str]) -> AgentServeOptions:
    """The options of a start that is read (``core.settings_table.read_start``)."""
    user = start.get("user_id")
    dimensions = start.get("embedding_dimensions")
    return AgentServeOptions(
        data_dir=data_dir_of(start, environment),
        host=start["host"], port=int(start["port"]),
        default_user_id=(user or default_user_id(environment))[:MAX_USER_ID_CHARS],
        default_top_k=int(start["default_top_k"]),
        request_timeout_seconds=float(start["request_timeout_seconds"]),
        dimensions=cast(Literal[1024, 2048] | None, dimensions and int(dimensions)),
        add_mode=cast(AddMode | None, start.get("add_mode")),
        review=cast(ReviewMode | None, start.get("review")),
        allow_remote=start.on("allow_remote"),
        search_profile=cast(SearchProfile, start["search_profile"]),
        search_deadline_seconds=float(start["search_deadline_seconds"]),
        search_embedding_seconds=float(start["search_embedding_seconds"]),
        concurrency=cast(Concurrency, start["concurrency"]),
        privacy_data=start.get(PRIVACY_DATA), lock_settings=start.get("lock_settings"),
        multi_user=start.on("multi_user"), user_configured=user is not None, start=start)


def started(options: AgentServeOptions, environment: Mapping[str, str]) -> Start:
    """What a start says of every setting, checked before anything is written.

    Raises:
        QuoteMemError: ``schema_invalid`` for a value a setting does not have, for two values
            that do not go together, and for a ``--host`` that nothing here can listen on.
    """
    start = options.start or read_start(_flags(options), environment)
    if options.host not in LOOPBACK_HOSTS:
        if not options.allow_remote:
            raise QuoteMemError("schema_invalid", "A non-loopback --host requires --allow-remote")
        if not of_this_computer(options.host):
            raise QuoteMemError("schema_invalid", f"--host is {TABLE['host'].words}. "
                                                  "Correct it on the command line")
    if options.search_deadline_seconds > options.request_timeout_seconds:
        raise QuoteMemError("schema_invalid", "--search-deadline-seconds is at most "
                                              "--request-timeout-seconds")
    check_main_user(options.default_user_id)
    return start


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
    settings: Settings
    """The one owner of the settings' values (``core.settings``)."""
    privacy: Privacy
    """What the privacy-data switch does, with the registry of kept secret values, opened
    once the folder keeps or kept privacy data."""
    forget_settings: Snapshot
    """The start values used for forgets, also when a rebuild supplies only folder switches."""
    early_search: bool = True
    """Whether Search shows what was just said before it is stored (``QUOTEMEM_EARLY_SEARCH``)."""
    check_routes: ProviderRoutes | None = None
    """The early check's route view (`check_routes`): the same endpoints, PII scrubbing and
    secret placeholders, always without extended thinking, its own health record and its
    share of the spend guard."""
    cloud: CloudService | None = None
    """The cloud copy (``quotemem.cloud``); its scheduler starts once the store is attached."""
    trial: bool = False
    demo_owner: contextlib.ExitStack | None = None

    def core_environment(self) -> RoutedEnvironment:
        """The core's environment: the placeholder keys and the current chat model."""
        return RoutedEnvironment(lambda: self.routes.chat, lambda: self.routes.judge)

    def close_files(self) -> None:
        """Close every file the service keeps beside the store, once nothing uses them.

        A file that cannot be closed is noted and the others are closed all the same. The
        console's client records are written once more, with what the requests that ended after
        the stop began changed; then neither they nor the day's ledger are written any more,
        whatever still runs: a model call may outlive the request it was sent for.
        """
        gateway = self.gateway
        models, imports = gateway.place_models, gateway.imports
        for file in (gateway.tracker, gateway.spend, gateway.sources, gateway.photos,
                     gateway.utterances, self.privacy.kept,
                     None if models is None else models.vault,
                     None if imports is None else imports.store):
            if file is None:
                continue
            try:
                file.close()
            except (OSError, sqlite3.Error) as error:
                service_log.fault(Place.FILE_CLOSE, error, file=type(file))
        if self.demo_owner:
            self.demo_owner.close()


def compose(options: AgentServeOptions, environment: Mapping[str, str],
            settings: Settings | None = None, *, demo: LocalModel | None = None) -> AgentService:
    """Resolve and bind everything the service needs, without network access.

    Args:
        options: The start's options.
        environment: The start's variables.
        settings: The settings of the folder, for a caller that opened them (a rebuild); None
            opens them as a start does.

    Raises:
        QuoteMemError: For configuration that cannot serve; the message names the fix.
            ``workspace_locked`` (`STORE_IN_USE`) for a store another process holds,
            before its binding or token is written, and ``operation_conflict`` for a start on
            an unfinished rebuild (``agent.rebuild.settle``).
        OSError: When the data directory cannot be made private.
    """
    from quotemem.agent.demo_control import DemoControl, check_folder, installation

    check_folder(options.data_dir, demo=demo is not None, environment=environment)
    if bool(installation(options.data_dir.expanduser())) != (demo is not None):
        raise QuoteMemError("workspace_unsafe", "Open a demo folder with quotemem sample")
    closed = closings()
    start = started(options, environment)
    # Before anything is written: a start that cannot serve leaves no new folder.
    remembered, served = _remembered(
        start, environment, options.data_dir, resuming=settings is not None)
    if demo is not None:
        served = ServiceModels(environment, demo.files.model, local=demo)
    settings = settings or remembered
    models = served.of(settings.now())
    early_search = start.on("early_search")
    own_new_files()
    workspace = prepare_data_dir(options.data_dir, demo=demo is not None)
    if workspace.parent != options.data_dir:
        options = replace(options, data_dir=workspace.parent)
    service_log.open_folder(options.data_dir)
    if demo is None and closings() != closed:
        service_log.phase("closed_to_others", told=True)
        notice({"status": "closed_to_others", "path": str(local_path(options.data_dir)),
                "message": CLOSED_TO_OTHERS})
    # Before the binding or the token is written: a refused start writes only its log.
    require_store_free(workspace)
    if settings is remembered:
        from quotemem.agent.rebuild import settle

        settle(options.data_dir)
    settings.require(served.budget_lacks)
    if settings.now()[PRIVACY_DATA].value == KEEP:
        refuse_unfinished(options.data_dir)
    config = store_provider_config(
        workspace, dimensions=options.dimensions, add_mode=options.add_mode,
        review=cast(ReviewMode | None, start.get("review")),
    )
    settings.made_with(_made_with(config.embedding_dimensions, config.add_mode or DEFAULT_ADD_MODE,
                                  config.review_mode))
    embedding = models.embedding
    previous = read_binding(options.data_dir.expanduser())
    if previous:
        check_binding(previous, embedding_model=embedding.model,
                      dimensions=config.embedding_dimensions)
    if demo is not None:
        if embedding.command is not demo or embedding.model != demo.files.model:
            raise QuoteMemError("binding_mismatch", "Demo mode requires its local model")
    elif isinstance(embedding.command, LocalModel):
        embedding.command.prepare()
    token, token_source = load_token(options.data_dir, environment)
    binding = bind_store(
        options.data_dir, embedding_model=embedding.model,
        dimensions=config.embedding_dimensions,
        chat_model=settings.now().marked(models.chat.model),
    )
    served.bound = embedding.model  # a new folder holds this model's vectors from now on
    credentials = HTTPCredentials("bearer", token)
    spend = SpendGuard(lambda: SpendLimits.of(settings.now()), options.data_dir / SPEND_FILE,
                       asked=lambda: routes.asked(), starting=lambda: state.starting)
    privacy = Privacy.of_service(settings, options.data_dir.expanduser(), workspace)
    # Placeholders replace every email address, phone number and secret in each provider
    # request, whatever the switch says.
    routes = ProviderRoutes(models.chat, embedding, config.embedding_dimensions, spend=spend,
                            scrub=True, secrets=privacy.provider, judge=models.judge,
                            model_label=lambda text: settings.now().marked(text),
                            prices=models.prices,
                            calibration_dir=options.data_dir.expanduser(), cache_calibration=True)
    check = check_routes(routes)
    state = AgentState(
        store={
            **binding.model_dump(exclude={"chat_model"}),  # `endpoints` name the one asked now
            "embedding_model": settings.now().marked(embedding.model),
            "data_dir": str(local_path(options.data_dir)),
            "add_mode": config.add_mode or DEFAULT_ADD_MODE, "review": config.review_mode,
            "token_source": token_source,
        },
        health=routes.health, endpoints=_endpoints(models),
        thinking_unavailable=routes.thinking_unavailable,
        shown=lambda document: settings.now().all_marked(document),
    )
    main_user = (options.default_user_id if options.multi_user or options.user_configured
                 else kept_main_user(options.data_dir.expanduser(), options.default_user_id))
    store = AgentStore(demo=demo is not None)
    store.capped = spend.exhausted
    gateway = AgentGateway(
        credentials, state, default_user_id=main_user,
        default_top_k=options.default_top_k, store=store, spend=spend,
        self_identity=config.self_identity, settings=settings, privacy=privacy,
    )
    gateway.main_user = None if options.multi_user else main_user
    if options.host in LOOPBACK_HOSTS:
        gateway.launch_nonce = environment.get("QUOTEMEM_LAUNCH_NONCE") or None
        gateway.stop_for_update = request_stop
    # The store's commits check the marks of forgotten kept values; a store that kept
    # privacy data refuses to store an Add without them (``core.forgotten_values``). Until the
    # folder keeps privacy data there are no marks, and the checks find nothing.
    port = MarkedValues(words=privacy.left_marks)
    assert privacy.kept is not None
    sweeps = ValueSweeps(privacy.kept, store, port)
    gateway.sweeps, privacy.withheld = sweeps, sweeps.hidden_values

    def ask(now: Snapshot) -> None:
        # Everything that waits goes on with these models. The store's record of the latest
        # chat model comes last: it only informs.
        # A demo rebuild has its own temporary key for replay.
        models = routes.models if demo is not None and settings.stopped else served.of(now)
        routes.use(models)
        check.use(models, share=routes)
        state.endpoints = _endpoints(models)
        served.stop_unused(models.embedding)
        store.read_waiting_again()
        bind_store(options.data_dir, embedding_model=embedding.model,
                   dimensions=config.embedding_dimensions,
                   chat_model=now.marked(models.chat.model))

    settings.follow(MODELS, after=ask)

    def ready() -> None:
        # Before any Add the last run left goes on and anything is sent of a stored message.
        assert privacy.kept is not None
        sweeps.load()
        privacy.kept.read_stored(store.cut_messages)
        # A choice made since the start was read counts.
        ask(settings.now())

    def turned() -> None:
        # The store's commits read the registry's marks; a store not open yet loads them when
        # it opens.
        if store.open:
            sweeps.load()

    followed(settings, workspace, turned)
    store.port, store.on_open = port, lambda: settings.commit_start(ready)
    data_dir = options.data_dir.expanduser().resolve()
    gateway.sources = MemorySources(data_dir / SOURCES_FILE)
    gateway.utterances = Utterances(data_dir / UTTERANCES_FILE, lambda: store_key(workspace),
                                    store.erasures)
    gateway.photos = SubjectPhotos(data_dir / PHOTOS_FILE, lambda: store_key(workspace))
    from quotemem import __version__ as release
    from quotemem.agent.place_models import connect as connect_place_models

    gateway.place_models = connect_place_models(
        data_dir, lambda: store_key(workspace), gateway.photos,
        lambda: store if store.open else None, version=release, log=notice)
    # The shutdown enters "stopping" first (`_begin_shutdown`): no build starts after it.
    gateway.place_models.stopping = lambda: state.phase == STOPPING
    # A forget warns about, and removes, the models built from the photos it removes.
    gateway.photo_forgets.models = gateway.place_models
    facts: dict[str, object] = {
        "url": None, "data_dir": str(local_path(data_dir)), "pid": os.getpid(),
        "default_user_id": main_user, "multi_user": options.multi_user,
        "add_mode": config.add_mode or DEFAULT_ADD_MODE, "review": config.review_mode,
    }
    gateway.models = ProviderSettings(served, routes, settings, embedding_model=embedding.model)
    gateway.console = ConsoleApp(
        gateway, ConsoleAuth(),
        ClientTracker(data_dir / CLIENTS_FILE, names=gateway.tool_names), STATIC_DIR,
        info=lambda: {**facts, **settings.now().all_marked(_asked(routes.models))}, tray=None,
        photos=gateway.photos, demo=demo is not None,
    )
    gateway.console.assistant = Assistant(routes)
    gateway.console.demo = DemoControl(gateway.console, routes, data_dir, demo, environment)
    from quotemem import __version__

    cloud = None if demo is not None else CloudService(
        data_dir, store, release=__version__, main_user=gateway.main_user,
        settle_photos=partial(gateway.photos.sweep, store))
    gateway.cloud = cloud
    gateway.disk = DiskState(data_dir)
    gateway.imports = HistoryImports(
        data_dir, GatewayPort(gateway, routes, address=lambda: ("127.0.0.1", options.port)),
        environment=environment, store_key=lambda: store_key(workspace), release=__version__)
    gateway.imports.log = notice
    imports, models = gateway.imports, gateway.place_models

    def blocked() -> Blocked | None:
        if (data_dir / "rebuild" / "journal.jsonl").exists():
            return "rebuild"
        return "import" if imports.chats.waiting() else None

    gateway.removal = PrivacyRemoval(
        data_dir, workspace, store, privacy, Parts(gateway.photos, models.vault),
        blocked=blocked)
    gateway.removal.stopping = lambda: state.phase == STOPPING
    store.taking_out = gateway.removal.busy
    trial = environment.get("QUOTEMEM_UPDATE_TRIAL") == "1"
    return AgentService(options, workspace, config, routes, credentials, state, gateway,
                        store, settings, privacy, of_start(start, FORGET_SETTINGS),
                        early_search, check, cloud, trial=trial)


def _remembered(start: Start, environment: Mapping[str, str],
                data_dir: Path, *, probing: bool = False,
                resuming: bool = False) -> tuple[Settings, ServiceModels]:
    """The settings of a start with what the folder remembers, which counts for the models as for
    the rest, and what they resolve to. Writes nothing; a folder that others may open is closed
    to them before anything in it is read (``validate_private_path``)."""
    from quotemem.agent.export import check_store_release

    folder = storage_path(data_dir.expanduser())
    try:
        check_store_release(folder, resuming=resuming)
    except QuoteMemError as error:
        # Provider checks also run alongside the service.
        if not probing or error.code != "workspace_locked":
            raise
    if os.path.lexists(folder):
        validate_private_path(folder, directory=True)
    binding = read_binding(folder)
    return Settings.of(start, folder), ServiceModels(
        environment, None if binding is None else binding.embedding_model)


def _asked(models: Models) -> dict[str, object]:
    """Which models are asked, and where, as the console's overview names them."""
    judge = models.judge
    return {"chat_model": models.chat.model, "embedding_model": models.embedding.model,
            "judge_model": None if judge is None else judge.model,
            "chat_host": urlsplit(models.chat.base_url).hostname,
            "embedding_host": urlsplit(models.embedding.base_url).hostname}


def _endpoints(models: Models) -> dict[str, dict[str, object]]:
    """The endpoints of the status, without keys."""
    chat, embedding, judge = models.chat, models.embedding, models.judge
    shared: dict[str, object] = {
        "structured_output": chat.structured_output, "reasoning": chat.reasoning,
    }
    if chat.reasoning == "high":
        shared.update(reasoning_room=chat.reasoning_room, reasoning_wait=chat.reasoning_wait)
    return {
        "chat": {"base_url": chat.base_url, "model": chat.model, **shared},
        "embedding": {"base_url": embedding.base_url, "model": embedding.model,
                      "send_dimensions": embedding.send_dimensions},
        **({"judge": {"base_url": judge.base_url, "model": judge.model, **shared}}
           if judge is not None else {}),
    }


def _flags(options: AgentServeOptions) -> dict[str, str | None]:
    """Options that code gives, as a command line would name them. One at its default is not
    named, unless a variable could say something else."""
    named = {
        "data_dir": str(options.data_dir), "host": options.host, "port": str(options.port),
        "user_id": options.default_user_id if options.user_configured else None,
        "default_top_k": str(options.default_top_k),
        "request_timeout_seconds": str(options.request_timeout_seconds),
        "embedding_dimensions": None if options.dimensions is None else str(options.dimensions),
        "add_mode": options.add_mode, "review": options.review,
        "allow_remote": ON if options.allow_remote else OFF,
        "search_profile": options.search_profile,
        "search_deadline_seconds": str(options.search_deadline_seconds),
        "search_embedding_seconds": str(options.search_embedding_seconds),
        "concurrency": options.concurrency, "privacy_data": options.privacy_data,
        "lock_settings": options.lock_settings, "multi_user": ON if options.multi_user else OFF}
    return {name: value for name, value in named.items() if value is not None and (
        TABLE[name].variables or TABLE[name].read(value) != TABLE[name].default)}


def _made_with(dimensions: int, add_mode: str, review: str) -> dict[str, str]:
    """The settings a folder is made with, as `Settings.made_with` takes them."""
    return {"embedding_dimensions": str(dimensions), "add_mode": add_mode, "review": review}


def check_routes(routes: ProviderRoutes) -> ProviderRoutes:
    """The early check shares the chat controls with its own health and spending limits."""
    return routes.check_view()


def early_check_settings(
    service: AgentService, client: httpx.Client | None,
) -> EarlyCheckSettings | None:
    """The early check of a served agent, or None when none may run: no client for its
    route view, early search off, or a Search profile other than the interactive one.

    Each Add reads whether the chat model of that moment is the one the check was measured with
    (``measured_for_early_check``) and can turn off thinking. Otherwise the Add is
    ``unsupported`` and waits for its review, until the models change again."""
    view = service.check_routes
    if client is None or view is None or not service.early_search or (
            service.options.search_profile != "interactive"):
        return None
    inference = create_providers(
        service.config, load_credentials(service.config, ROUTED_KEYS), client,
        environment=RoutedEnvironment(lambda: view.chat, lambda: view.judge)).inference
    spend = service.gateway.spend
    routes = service.routes
    return EarlyCheckSettings(
        scrub=routes.scrub, pii=has_pii, inference=inference,
        thinking_refused=lambda: routes.thinking_unavailable() or (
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
    from quotemem.agent.demo_control import check_folder

    check_folder(options.data_dir, demo=False)
    start = started(options, environment)
    settings, served = _remembered(start, environment, options.data_dir, probing=True)
    models = served.of(settings.now())
    chat, embedding, judge = models.chat, models.embedding, models.judge
    settings.require(served.budget_lacks)
    own_new_files()
    store, dimensions = inspect_store(
        options.data_dir, embedding_model=embedding.model, dimensions=options.dimensions,
        add_mode=options.add_mode, review=cast(ReviewMode | None, start.get("review")),
    )
    store["token_source"] = token_source(options.data_dir, environment)
    routes = ProviderRoutes(chat, embedding, dimensions, scrub=True, judge=judge,
                            model_label=settings.now().marked,
                            calibration_dir=options.data_dir.expanduser())
    settings.made_with(_made_with(dimensions, str(store["add_mode"]), str(store["review"])))
    local = embedding.command if isinstance(embedding.command, LocalModel) else None
    if local:
        local.prepare()
    try:
        with RoutedClient(routes, transport=transport) as client:
            result = probe_providers(client, routes)
    finally:
        if local:
            local.close()
    providers = cast(Mapping[str, dict[str, object]], routes.health.snapshot())
    ok, role, code, hint = result.ok, result.role, result.code, result.hint
    refused = [name for name, record in providers.items() if record.get("model_mismatch")]
    if ok and refused:
        # Never report ok over a reply the routing refused, however the probe read it.
        ok, role, code = False, refused[0], "model_mismatch"
        hint = (f"The {refused[0]} provider answered as another model; see "
                "/agent/status providers or set the model or its pattern")
    now = settings.now()
    if isinstance(binding := store.get("binding"), dict):
        store["binding"] = now.all_marked(cast(dict[str, object], binding))
    return {
        "status": "checked", "ok": ok, "role": role, "code": code,
        "part": result.part, "told": result.told, "pattern": result.pattern,
        "hint": hint, "provider_code": result.provider_code, "store": store,
        "settings": now.report(),
        "providers": provider_report(_endpoints(models), providers, routes.thinking_unavailable,
                                     now.all_marked),
        "endpoints": {asked: now.all_marked(found) for asked, found in describe_endpoints(
            served.variables(now)).items()},
    }


class _Housekeeping(threading.Thread):
    """Every interval: sweep the forget intents that expired unconfirmed, keeping only their
    binding (``AgentStore.expire_forget_intents``). With ``sources``, it also settles every user's
    memory sources (``MemorySources.sweep``) every interval, so a forget that completed in
    the background or before a restart drops their rows; with ``tracker``, such a forget
    takes the names of tools it hides out of the clients' records (``ClientTracker.settle``);
    with ``photos``, it shreds the photos of subjects it took (``SubjectPhotos.sweep``).
    What broke off goes on: the erases of a deletion that nobody runs any more
    (``AgentStore.finish_left_erases``) and, with ``resume_forgets``, the accepted forgets.
    An account that was let in to the data ``folder`` meanwhile is shut out again; the store
    looks at its own files at each of its steps (``WorkspaceOwner.validate``)."""

    def __init__(self, folder: Path, store: AgentStore, interval: float,
                 sources: MemorySources | None = None,
                 photos: SubjectPhotos | None = None,
                 place_models: PlaceModels | None = None,
                 tracker: ClientTracker | None = None,
                 resume_forgets: Callable[[], None] | None = None) -> None:
        super().__init__(name="quotemem-housekeeping", daemon=True)
        self._resume_forgets = resume_forgets
        self._folder = folder
        self._store = store
        self._sources = sources
        self._photos = photos
        self._place_models = place_models
        self._tracker = tracker
        self._interval = interval
        self.stopped = threading.Event()
        self.value_sweeper: ValueSweeper | None = None
        """The thread that sweeps forgotten kept values, stopped with this one."""
        self.remover: Remover | None = None
        """The thread that removes kept privacy data for good, stopped with this one."""

    def stop(self) -> None:
        """Begin no other sweep and wait for the running ones: they read the service's files.

        A sweep ends at the next user. One step longer than `SWEEP_STOP_SECONDS` is left to
        end with the process.
        """
        self.stopped.set()
        deadline = time.monotonic() + SWEEP_STOP_SECONDS
        if self.value_sweeper is not None:
            self.value_sweeper.sweeps.wake.set()
        if self.remover is not None:
            self.remover.removal.wake.set()
        for thread in (self, self.value_sweeper, self.remover):
            if thread is not None and thread.is_alive():
                thread.join(max(0.0, deadline - time.monotonic()))

    def run(self) -> None:
        while not self.stopped.wait(self._interval):
            for place, sweep in (
                (Place.DATA_FOLDER, self._close_folder),
                (Place.SUBJECT_PHOTOS_SWEEP, self._sweep_photos),
                (Place.PLACE_MODELS_SWEEP, self._sweep_place_models),
                (Place.MEMORY_SOURCES_SWEEP, self._sweep_sources),
                (Place.CLIENT_TRACKING, self._sweep_tools),
                (Place.FORGET_INTENT_SWEEP, self._store.expire_forget_intents),
                (Place.FORGET_INTENT_SWEEP, self._store.finish_left_erases),
                (Place.FORGET_INTENT_SWEEP, self._resume_forgets),
            ):
                if self.stopped.is_set():
                    return
                if sweep is not None:
                    self._step(place, sweep)

    @staticmethod
    def _step(place: Place, sweep: Callable[[], object]) -> None:
        """Run one sweep. Whatever stops it is said in the log, and the next one tries again."""
        try:
            sweep()
        except Exception as error:  # noqa: BLE001 - the thread outlives every sweep
            service_log.not_done(place, error)

    def _close_folder(self) -> None:
        validate_private_path(self._folder, directory=True)

    def settle_sources(self) -> None:
        """Finish checking tool names before a clean stop closes the store to new reads.

        A client may stop the service as soon as it gets a list, while that request's
        post-response cleanup still has store reads to make.
        """
        self._step(Place.MEMORY_SOURCES_SWEEP, self._sweep_sources)

    def _sweep_sources(self) -> None:
        sources = self._sources
        if sources is not None and (dropped := sources.sweep(self._store, self.stopped)):
            service_log.work(Place.MEMORY_SOURCES_SWEEP, done=dropped)

    def _sweep_tools(self) -> None:
        if self._tracker is not None and self._store.open:
            self._tracker.settle()

    def _sweep_photos(self) -> None:
        photos = self._photos
        if photos is not None and (shredded := photos.sweep(self._store, self.stopped)):
            service_log.work(Place.SUBJECT_PHOTOS_SWEEP, done=shredded)

    def _sweep_place_models(self) -> None:
        models = self._place_models
        if models is None or not self._store.open:
            return
        removed, failed = models.sweep(self.stopped)
        if removed or failed:
            service_log.work(Place.PLACE_MODELS_SWEEP, done=removed, unread=failed)

    def recover(self) -> None:
        """Before serving: finish outstanding key deletions and remove models whose memory
        photos went while the service was stopped. A busy user remains fenced until a sweep
        succeeds."""
        photos = self._photos
        if photos is not None:
            for user in photos.debts.users():
                self._step(Place.SUBJECT_PHOTOS_SWEEP, partial(photos.recover, user, self._store))
        self._step(Place.PLACE_MODELS_SWEEP, self._sweep_place_models)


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


class _ProviderWait:
    """One wait for the providers: what a try that failed tells, and when the next one is."""

    def __init__(self, service: AgentService, first_backoff_seconds: float) -> None:
        self._state, self._pause = service.state, first_backoff_seconds
        self._refused: tuple[object, ...] | None = None

    def tell(self, result: ProbeResult) -> float:
        """Show one result in the status, the log and the terminal.

        Returns:
            The seconds until the next try; 0 once the providers answered.

        Raises:
            QuoteMemError: provider_unavailable when no later try can pass.
        """
        self._state.probed(result)
        if result.ok:
            service_log.phase("providers_ready")
            return 0
        behind = () if result.failure is None else result.failure.trace
        refused = (result.part, result.code, result.told,
                   *((error.exception_type, error.errno) for error in behind))
        if refused != self._refused:
            self._refused = refused
            service_log.providers_unavailable(result.part, result.code, here=result.here,
                                              error=result.failure, reason=result.told)
        if result.code == "calibration_failed":
            raise QuoteMemError("provider_unavailable", result.hint or "Calibration failed")
        pause, self._pause = self._pause, min(self._pause * 2, MAX_PROBE_BACKOFF_SECONDS)
        notice({"status": "providers_unavailable", "role": result.role, "code": result.code,
                "hint": result.hint, "retry_seconds": pause}, error=True)
        return pause


def asked_until_answered(service: AgentService, client: httpx.Client, runtime: BenchRuntime,
                         first_backoff_seconds: float) -> ProviderAnswer:
    """How the opening of the store asks its provider (``BenchRuntime.opening_answer``).

    The provider answered the probe, and can be away again when the store, opened meanwhile,
    is compared with it. The opening then waits as the start did before it, until the provider
    answers or a stop ends the start (``StartEnded``).
    """
    def answer(ask: Callable[[], EmbeddingResult]) -> EmbeddingResult:
        waiting: _ProviderWait | None = None
        while True:
            try:
                vectors = ask()
            except ProviderError as error:
                waiting = waiting or _ProviderWait(service, first_backoff_seconds)
                # A probe names what is wrong and how to repair it.
                probed = probe_embedding(client, service.routes)
                if runtime.work_stopped(waiting.tell(probed if not probed.ok else ProbeResult(
                        False, "embedding", error.code,
                        "The embedding provider did not answer the check of the store",
                        failure=failure_reason("", error)))):
                    raise StartEnded from None
            else:
                if waiting is not None:
                    waiting.tell(ProbeResult(True))
                return vectors

    return answer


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
        waiting = _ProviderWait(service, first_backoff_seconds)
        while not stop.is_set():
            result = await asyncio.to_thread(probe, client, service.routes)
            if stop.is_set():
                return False
            pause = waiting.tell(result)
            if result.ok:
                return True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=pause)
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
        start_settings=service.forget_settings,
        controller_factory=service.store.capturing(serving_controller_factory()),
        interactive=InteractiveSearch.within(
            options.search_deadline_seconds, early_parts=service.early_search,
            embedding_seconds=options.search_embedding_seconds,
        ) if options.search_profile == "interactive" else None,
        concurrency=options.concurrency,
        recorded_query=service.gateway.privacy.recorded,
        forget_factory=ForgetService if service.gateway.sweeps is None
        else service.store.forgetting(service.gateway.sweeps.chat_watch),
    )
    def progress(step: str) -> None:
        service.state.opening_step(step)
        service_log.phase("step", step=step)

    def moved(foreign: bool, older: bool) -> None:
        message = ("This store was last used on another computer. "
                   "Use it on only one computer at a time. " if foreign else "")
        if older:
            message += ("This is an older copy of the store. What you saved or forgot after "
                        "it was made is not in it, so forgotten things can be back. ")
        message += ("Check model keys and file paths here. "
                    "If your phone cannot connect, pair it again in Settings.")
        kind = "computer" if foreign else "backup" if older else "folder"
        service.state.store.update(moved=kind, older=older, move_notice=message)
        notice({"status": "folder_moved", "message": message})

    runtime.on_move = moved
    runtime.opening_progress = progress
    runtime.opening_rows = service.state.opening_rows
    service.state.followups_running = runtime.followups_running
    service.state.add_forgets = runtime.add_forgets
    service.state.swept_forgets = partial(runtime.add_forgets, swept=True)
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
    service.store.finish_add = runtime.finish_add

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
    housekeeping_interval_seconds: float = HOUSEKEEPING_INTERVAL_SECONDS,
) -> tuple[Callable[[ASGIApp], ASGIApp], _Housekeeping]:
    """The ``wrap_app`` that binds the store to the started runtime and the gateway.

    Returns:
        (the wrapper, the housekeeping thread it starts). The caller calls the thread's
        ``stop`` once the runtime stops; in a folder that keeps or kept secrets that also
        stops the thread the wrapper starts for the sweeps of forgotten kept values
        (``agent.value_sweeps``).
    """
    housekeeping = _Housekeeping(
        service.options.data_dir, service.store, housekeeping_interval_seconds,
        service.gateway.sources,
        service.gateway.photos, service.gateway.place_models, service.gateway.tracker,
        runtime.resume_forgets)
    if service.gateway.sweeps is not None:
        housekeeping.value_sweeper = ValueSweeper(service.gateway.sweeps, housekeeping.stopped)
    if service.gateway.removal is not None:
        housekeeping.remover = Remover(service.gateway.removal, housekeeping.stopped)

    def front(app: ASGIApp) -> ASGIApp:
        service.store.attach(runtime.lifetime, main_user=service.gateway.main_user)
        # Before any request or cloud copy.
        housekeeping.recover()
        runtime.accept_location()
        housekeeping.start()
        threading.Thread(
            target=service.gateway.finish_deletions, name="quotemem-user-deletions", daemon=True,
            args=(service.options.port if is_loopback(service.options.host) else None,
                  housekeeping.stopped)).start()
        if service.gateway.place_models is not None:
            service.gateway.place_models.jobs.start()
        if housekeeping.value_sweeper is not None:
            housekeeping.value_sweeper.start()
        if housekeeping.remover is not None:
            housekeeping.remover.start()
        if service.cloud is not None:
            service.cloud.start()
        return service.gateway.serving(app)

    return front, housekeeping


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
    once the store is open, so the icon shows a reached spend cap, a quarantined user, a
    forget that needs attention or a disk that refuses as ``/agent/status`` does.
    """
    document = service.state.snapshot()
    gateway = service.gateway
    if gateway.spend is not None:
        document["spend"] = gateway.spend.snapshot()
    document["store"] = {**cast(dict[str, object], document["store"]), **gateway.store_details()}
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

    However it ends, the service's own files are closed (`AgentService.close_files`): before
    the store's lock is free, when the store was opened.
    """
    try:
        return await _serve_agent(service, client, open_runtime, probe=probe,
                                  first_backoff_seconds=first_backoff_seconds)
    finally:
        command = service.routes.embedding.command
        if isinstance(command, LocalModel):
            await asyncio.to_thread(command.close)
        await asyncio.to_thread(service.close_files)


async def _serve_agent(
    service: AgentService, client: httpx.Client, open_runtime: Callable[[], BenchRuntime], *,
    probe: Callable[[httpx.Client, ProviderRoutes], ProbeResult],
    first_backoff_seconds: float,
) -> int:
    listener = await bind_gateway(service)
    port = listener.port
    service_log.phase("probing", port=port)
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
    runtime.opening_answer = asked_until_answered(
        service, client, runtime, first_backoff_seconds)
    service.state.enter(OPENING)
    service_log.phase("opening", port=port)
    front, housekeeping = agent_front(service, runtime)
    recorded: list[str] = []
    console = service.gateway.console
    phone = console.phone if console is not None else None

    def opened(app: ASGIApp) -> ASGIApp:
        # serve_bench wraps the runtime once it started, so the store is open and its
        # lock held: no other service of this data directory runs when it is recorded.
        service_log.hold_store()
        if imports is not None and runtime.followups is not None:
            runtime.followups.on_end = imports.add_ended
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
    tracker = service.gateway.tracker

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
        if clean:
            await asyncio.to_thread(housekeeping.settle_sources)
        if clean and photos is not None:
            # A last settle while the store is open: an export of the stopped folder carries
            # only photos checked after the store's last change (``SubjectPhotos.records``).
            with contextlib.suppress(OSError, sqlite3.Error, QuoteMemError):
                await asyncio.to_thread(photos.sweep, service.store)
        if clean and tracker is not None:
            # A tool's name is checked against the store, so one first seen just before the
            # stop is written while the store is open.
            await asyncio.to_thread(tracker.flush)

    async def leave() -> None:
        # The next service may open the folder once the store's lock is free, so every write
        # beside the store ends before.
        if console and console.demo:
            await asyncio.to_thread(console.demo.close)
        if importing is not None:
            importing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await importing
        await asyncio.to_thread(housekeeping.stop)
        if cloud is not None:
            await asyncio.to_thread(cloud.stop)
        await asyncio.to_thread(service.close_files)

    try:
        return await serve_bench(
            runtime, host=service.options.host, port=port, wrap_app=opened,
            listener=listener, on_failure=lambda error: explain_failure(error, service.state),
            on_serving=lambda: record_trial(service),
            before_drain=halt, before_close=leave,
        )
    finally:
        if phone is not None:
            await phone.close()
        for nonce in recorded:
            with contextlib.suppress(OSError):
                remove_address(service.options.data_dir.expanduser().resolve(), nonce)


def record_trial(service: AgentService) -> None:
    """Leave proof of activation if the updater went away during startup."""
    from quotemem import __version__

    nonce = service.gateway.launch_nonce
    if service.trial and nonce:
        receipt = json.dumps({"nonce": nonce, "version": __version__}).encode("utf-8")
        try:
            replace_private(Path.home() / ".quotemem" / "update-served.json", receipt)
        except (OSError, QuoteMemError, RuntimeError) as error:
            service_log.fault(Place.ADDRESS_RECORD, error)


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
        service_log.fault(Place.ADDRESS_RECORD, error)
        return None
    service.gateway.address_nonce = nonce
    service_log.phase("address_recorded")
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
    from quotemem.agent.demo_control import check_folder

    check_folder(options.data_dir, demo=False)
    limit_malloc_arenas()
    raise_descriptor_limit()
    with service_log.installed(ignored=told_by_the_listener, data_dir=options.data_dir):
        exit_code = _run_agent(options, environment, transport, async_transport)
        service_log.stopped(exit_code)
        return exit_code


def _run_agent(
    options: AgentServeOptions, environment: Mapping[str, str],
    transport: httpx.BaseTransport | None, async_transport: httpx.AsyncBaseTransport | None,
) -> int:
    service = compose(options, environment)
    routes, settings = service.routes, service.settings.now()
    notice({"status": "settings", "settings": settings.logged()})
    privacy = settings[PRIVACY_DATA]
    service_log.configured(
        chat_model=routes.chat.model,
        judge_model=None if routes.judge is None else routes.judge.model,
        embedding_model=routes.embedding.model,
        local_model=isinstance(routes.embedding.command, LocalModel),
        dimensions=service.config.embedding_dimensions,
        add_mode=service.config.add_mode or DEFAULT_ADD_MODE, review=service.config.review_mode,
        privacy=privacy.value, privacy_source=privacy.source, locked=settings.locked,
        search_profile=options.search_profile, concurrency=options.concurrency,
        early_search=service.early_search, multi_user=options.multi_user,
        spend_capped=SpendLimits.of(settings).capped)
    view = service.check_routes or check_routes(routes)
    with RoutedClient(routes, transport=transport) as client, RoutedClient(
            view, transport=transport) as check_client:
        return asyncio.run(serve_agent(
            service, client,
            lambda: agent_runtime(service, client, async_transport=async_transport,
                                  check_client=check_client),
        ))


CLOSED_TO_OTHERS: Final = (
    "Other accounts of this computer could open the memory folder. Now only yours can. Nothing "
    "in it was changed")
"""What a start says once when it closed the folder (``platform_files``)."""


def require_store_free(workspace: Path) -> None:
    """Refuse at once a store another process holds (`compose` calls it).

    The service's own storage owner takes the same lock when the store opens; this
    early look names the cause before anything is written, the port is bound or a
    provider is called.

    Raises:
        QuoteMemError: ``workspace_locked`` with `STORE_IN_USE`.
    """
    with exclusive_owner(workspace):
        pass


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


def explain_failure(error: BaseException, state: AgentState | None = None) -> None:
    """Say why a start or the service ended and what to do; `quotemem start` and `status` read
    the line back (core/autostart.mjs ``startFailure``)."""
    from quotemem.agent.failures import failure_line
    from quotemem.agent.rebuild import describe_upgrade

    if _store_locked(error):
        error = QuoteMemError("workspace_locked", STORE_IN_USE)
    if isinstance(error, QuoteMemError) and (hint := describe_upgrade(error.code)) is not None:
        if isinstance(error, OtherRelease):
            hint["upgrade"] = in_words(error)
        if error.code == "schema_mismatch" and state is not None:
            state.opening_refusal = {"code": error.code, "message": hint["upgrade"]}
        if error.code == "workspace_moved":
            hint["message"] = in_words(error)
        notice({"status": "store_unopenable", "code": error.code, **hint}, error=True)
    else:
        notice(failure_line(error, "start the service again"), error=True)
