"""The words that the log of the service may hold (`quotemem.core.service_log`).

A field of the log takes a word only from its list, so nothing a person or another program
said can enter it. The lists name things of ``service``, ``agent`` and libraries, which
``core`` does not import: a test holds each list equal to what the program really uses. The
codes of the errors are `quotemem.core.errors.ERROR_CODES`.
"""

from __future__ import annotations

import re
import socket
import ssl
from collections.abc import Iterable, Mapping
from typing import Final, Literal, cast, get_args

from pydantic_core import core_schema

from quotemem.core.settings_table import SWITCHES, TABLE

STEPS: Final = (
    "credentials", "storage_owner", "workspace_keyring", "owner_storage_probe", "layout_probe",
    "providers", "hb_runtime", "writer_epoch", "catalog_repair", "bench_invariants",
    "embedding_canary", "policies", "forget_recovery", "owner_settlement", "privacy_recovery",
    "inputless_add_recovery", "cold_builds", "ready", "store_scrub", "entity_name_audit",
    "tombstone_index_cold_build", "armed_values_rearm", "recall_snapshot_cold_build",
    "service_start", "search_warm",
)
"""The steps of opening a store (``core.bootstrap``) and of the runtime after it."""
STAGES: Final = (
    "signal_setup", "runtime_start", "listener_attach", "listener_start", "runtime_activate",
    "serving", "runtime", "listener", "controller", "http", "traffic", "records_scrub",
    "inspection", "publisher", "drained",
)
"""How far a start came (``api.cli.serve_bench``), or a drain (``service.runtime``)."""
FORGET_STAGES: Final = (
    "admitting", "admitted", "deleted", "purged", "scanned", "scrubbed", "receipted",
)
"""How far a forget had come (``core.forget_state.ErasurePhase``)."""
READABLE_ENTRIES: Final = ("memory", "version", "name", "evidence")
"""What a person reads of the store (``store.readable_effect.EntryKind``)."""
OWNER_STAGES: Final = ("extract", "embedding", "source_labels", "judge")
"""The part of making memories whose provider failed, so that every Add of the user waits
(``store.owner_pause.PauseKind``)."""
TRAY_STAGES: Final = (
    "start", "show", "hide", "close", "spawn", "event", "link", "sync", "stop", "welcome",
    "snapshot", "clients", "refresh", "host_exited", "host_error", "unreadable_event",
)
"""What the tray icon was doing when it failed, or what its host program did
(``agent.tray.controller``)."""
TRAFFIC_OUTCOMES: Final = ("settled", "pending_timeout", "active_timeout", "join_timeout",
                           "failed")
TRAFFIC_FAILURES: Final = ("persistence_failed", "observation_failed", "observation_after_seal",
                           "failure_callback_failed", "worker_failed")
TRANSPORT_ERRORS: Final = (
    "CloseError", "ConnectError", "ConnectTimeout", "DecodingError", "HTTPStatusError",
    "LocalProtocolError", "NetworkError", "PoolTimeout", "ProtocolError", "ProxyError",
    "ReadError", "ReadTimeout", "RemoteProtocolError", "RequestError", "TimeoutException",
    "TooManyRedirects", "TransportError", "UnsupportedProtocol", "WriteError", "WriteTimeout",
)
"""The errors of a call to a provider (httpx), which the probe names instead of a code."""
MODEL_CALLS: Final = (
    "source-labels-v2", "extract-v12", "session-rollup-v1", "judge-batch-v8", "judge-v8",
    "name-check-v3", "early-check-v2", "early-word-check-v1", "forget-parse-reply-v1",
    "forget-screen-reply-v1", "forget-wish-v1", "forget-effect-v1", "forget-parts-v1",
    "forget-forms-v1", "forget-pick-classify-v1", "forget-pick-remainders-v1",
    "forget-pick-tells-v1", "plain-names-v1", "search-premise-v1", "search-rerank-v1",
    "search-conflict-v1", "search-reader-v1", "english-statement-v1", "embedding", "assistant",
)
"""What a request to a model is for: the contract its reply answers
(``providers.contracts.registered_outputs``), vectors, or the console's assistant."""
MODEL_FAILURES: Final = (
    "rate_limited", "server_error", "timeout", "client_error", "schema_invalid", "unavailable",
    "response_json", "response_shape", "message_refusal", "truncated", "content_json",
    "output_schema", "output_bound", "usage_metadata", "model_metadata", "request_metadata",
)
"""Why a model gave no usable answer (``core.provider_diagnostics``: ``ProviderErrorClass``,
and for a reply that was refused ``ProviderSchemaReason``)."""


def model_failure(word: str, status: int | None) -> str:
    """How a model provider failed, of `MODEL_FAILURES`: what its ``status`` says, where that
    is a refusal, before ``word``, the class that decides whether the request is sent again. An
    embedding refused with 400 is sent again like an outage and is none."""
    if status is None or 200 <= status <= 299:
        return word
    return "rate_limited" if status == 429 else "server_error" if status >= 500 else "client_error"


def waiting_reason(error_class: str | None, status: int | None, *, capped: bool = False) -> str:
    """The reason shown for a save waiting on a model, including a local spending cap."""
    if error_class is None:
        return "unknown"
    word = model_failure(error_class, status)
    if capped and word == "rate_limited":
        return "spend_cap_reached"
    return "reply_unusable" if word == "schema_invalid" else word


def told_failure(code: str, *, here: bool = False, causes: Iterable[str] = ()) -> str:
    """The word a person is told for ``code``, the failure that the routing or a probe recorded
    of a call (``agent.routing.RoleHealth``, ``agent.probe.ProbeResult``): the console has a
    sentence for each. ``here``: the model runs on this computer, so nothing between it and the
    service is to blame. The exception types in ``causes`` can explain a transport failure."""
    if code in TRANSPORT_ERRORS:
        for cause in causes:
            if (told := TOLD_FAILURES.get(cause)) is not None:
                return told
    if (told := TOLD_FAILURES.get(code)) is not None:
        return told
    if (status := _HTTP_FAILURE.fullmatch(code)) is not None:
        return model_failure("unavailable", int(status[1]))
    if code in _UNUSABLE_REPLIES:
        return "reply_unusable"
    word = "timeout" if "Timeout" in code else "unavailable"
    return PROGRAM_FAILURES[word] if here else word


PROGRAM_FAILURES: Final[Mapping[str, str]] = {
    "unavailable": "program_silent", "timeout": "program_slow"}
"""What a person is told for a model on this computer that gave no answer: no provider and no
internet connection is to blame."""
_HTTP_FAILURE: Final = re.compile(r"http_([0-9]{3})")
_UNUSABLE_REPLIES: Final = frozenset({
    "reply_not_json", "reply_not_object", "reply_shape", "vector_invalid"})
"""What the routing and the probes record of a reply that came and is of no use."""
PROVIDER_REFUSALS: Final[Mapping[str, str]] = {
    "model_not_found": "unknown_model", "Arrearage": "arrears", "AccessDenied": "access",
}
"""Provider protocol codes that identify a refusal more precisely than HTTP."""
TOLD_FAILURES: Final[Mapping[str, str]] = {
    **PROVIDER_REFUSALS,
    "model_pattern": "model_pattern", "certificate_time": "certificate_time",
    "ProxyError": "proxy_failed", "http_407": "proxy_failed",
    ssl.SSLCertVerificationError.__name__: "certificate_invalid",
    ssl.SSLError.__name__: "tls_failed",
    ConnectionRefusedError.__name__: "connection_refused",
    socket.gaierror.__name__: "lookup_failed",
    "http_400": "request_refused", "http_404": "not_found", "model_mismatch": "other_model",
    "dimension_mismatch": "vector_too_long", "calibration_failed": "model_unfit",
    "thinking_refused": "client_error", "spend_cap_reached": "spend_cap_reached",
}
"""The recorded failures that one sentence tells apart from the others: what to change is known."""
LOCAL_REFUSALS: Final = ("thinking_refused", "spend_cap_reached")
"""Why the routing sent a request nowhere (``agent.routing.ProviderRoutes.refusal``), or sent
it once more without the parameter that the provider does not take."""
TIMEOUTS: Final = ("connect", "pool", "write", "read", "deadline", "unknown")
"""What a send waited for when its time ended (``core.provider_diagnostics.TimeoutPhase``)."""
SETTINGS: Final = SWITCHES
SETTING_VALUES: Final = tuple(sorted({
    word for name in SWITCHES for word in TABLE[name].values.words}))
SETTING_SOURCES: Final = (
    "default", "chosen", "last_run", *(said for name in SWITCHES for said in TABLE[name].said))
"""The settings that can change while the service runs, and their lock
(``core.settings_table``), what they can say, and who said it."""
LOGGERS: Final = ("quotemem", "heavenbase", "asyncio", "concurrent", "uvicorn", "starlette",
                  "httpx", "httpcore", "sqlalchemy", "omegaconf", "PIL", "root")
"""The packages whose log records are named; a library outside them is ``other``."""
SYSTEMS: Final = ("Darwin", "Linux", "Windows", "FreeBSD", "OpenBSD", "NetBSD")
MACHINES: Final = ("arm64", "aarch64", "x86_64", "AMD64", "ARM64", "i686", "x86", "armv7l",
                   "ppc64le", "riscv64", "s390x")
CRASHES: Final[Mapping[str, str]] = {
    "Segmentation fault": "segmentation_fault", "Aborted": "aborted", "Bus error": "bus_error",
    "Illegal instruction": "illegal_instruction",
    "Floating-point exception": "floating_point_exception",
    "access violation": "access_violation", "stack overflow": "stack_overflow",
}
"""The interpreter's words of a crash and the word the log has for each."""
REFUSAL_KINDS: Final[tuple[str, ...]] = get_args(core_schema.ErrorType)
"""The kinds of a refused value (pydantic)."""
METHODS: Final = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
SERVICE_ROUTES: Final = (
    "/agent/admin/delete-user", "/agent/admin/repair", "/agent/console/code", "/agent/history",
    "/agent/listener", "/agent/ready", "/agent/settings", "/agent/status", "/agent/update",
    "/health",
    "/memory/add", "/memory/add-held", "/memory/add-results", "/memory/add-review",
    "/memory/forget/confirm",
    "/memory/forget/prepare", "/memory/forget/read", "/memory/graph", "/memory/graph/mark",
    "/memory/history", "/memory/list", "/memory/messages", "/memory/neighbourhood",
    "/memory/provenance", "/memory/search", "/memory/sessions", "/memory/system/rows",
    "/memory/system/stats", "/memory/system/tables",
)
"""The routes of the gateway (``agent.gateway``) that a line names in full."""
CONSOLE_ROUTES: Final = (
    "activity", "add", "add-held", "add-review", "assist", "assist/status", "assist/stream",
    "attachment/get", "attachment/keep", "attachment/put", "attachment/remove", "attachment/tag",
    "attachment/untag", "attachments/index", "attachments/thumbs", "clients", "cloud/approval",
    "cloud/check-folder", "cloud/disable", "cloud/frequency", "cloud/pause", "cloud/places",
    "cloud/recovery", "cloud/recovery/confirm", "cloud/recovery/verify", "cloud/resume",
    "cloud/reupload", "cloud/setup", "cloud/setup/cancel", "cloud/setup/confirm", "cloud/status",
    "cloud/sync", "cloud/web/approve", "cloud/web/pending", "delete-user", "demo", "faults",
    "figures", "figures/index", "forget/confirm", "forget/prepare", "graph", "graph_mark",
    "history", "import/control", "import/file", "import/preview", "import/start", "imports",
    "logout",
    "memories", "messages", "neighbourhood", "overview", "pair", "people", "phone",
    "place-model/cancel", "place-model/capture",
    "place-model/delete", "place-model/engine", "place-model/engine/cancel",
    "place-model/engine/file", "place-model/engine/install", "place-model/file/put",
    "place-model/glb", "place-model/job", "place-model/photo/add", "place-model/photo/put",
    "place-model/photo/remove", "place-model/placement", "place-model/rename",
    "place-model/restart", "place-model/start", "place-models", "places", "provenance",
    "providers", "remove-kept/confirm", "remove-kept/end", "remove-kept/list",
    "remove-kept/look", "remove-kept/resume", "remove-kept/status", "remove-kept/stop",
    "reopen", "report", "search", "session", "sessions", "settings", "shop",
    "subject-photo/get", "subject-photo/keep", "subject-photo/permit", "subject-photo/put",
    "subject-photo/remove", "subject-photos", "system/rows", "system/stats", "system/tables",
    "tray", "users",
)
"""The routes under ``/console/api/`` (``agent.console.app.API_ROUTES``)."""
ROUTE_FAMILIES: Final = (
    "/agent/cloud", "/agent/import", "/agent/place-models", "/agent/remove-kept",
    "/console/api", "/console",
)
"""What a line names for any other path under one of these."""
QUIET_ROUTES: Final = frozenset({
    "/health", "/agent/listener", "/agent/ready", "/agent/status", "/memory/graph/mark", "/console",
    *(f"/console/api/{route}" for route in (
        "activity", "assist/status", "clients", "cloud/status", "faults", "graph_mark", "imports",
        "overview", "phone", "place-model/job", "remove-kept/status", "users")),
})
"""What an open page, a plugin or a container asks again and again, and the page's own files.
Only a refusal or a failure of these leaves a line, not the 503 of a service that opens."""
type Work = Literal[
    "start", "stop", "add", "search", "forget", "read", "assist", "import", "photos", "places",
    "cloud", "phone", "settings", "delete_user", "repair", "cleanup", "model", "local_model",
    "tray", "other",
]
"""What the service was doing, as a person is told of a fault (`service_log.faults`)."""
ROUTE_WORK: Final[Mapping[str, Work]] = {
    "add": "add", "add-held": "add", "add-results": "add", "add-review": "add",
    "search": "search", "forget": "forget", "assist": "assist",
    **dict.fromkeys(("graph", "graph_mark", "history", "list", "memories", "messages",
                     "neighbourhood", "overview", "provenance", "sessions", "shop", "system",
                     "users"), cast(Work, "read")),
    "import": "import", "imports": "import",
    **dict.fromkeys(("attachment", "attachments", "figures", "subject-photo", "subject-photos"),
                    cast(Work, "photos")),
    "place-model": "places", "place-models": "places", "places": "places",
    "cloud": "cloud", "phone": "phone", "pair": "phone",
    "settings": "settings", "providers": "settings", "remove-kept": "settings", "tray": "tray",
    "delete-user": "delete_user", "admin/delete-user": "delete_user", "admin/repair": "repair",
}
"""What a route is for: its name under ``/memory/``, ``/agent/`` or ``/console/api/``, else the
first part of it. Any other route is ``other``."""
EVENT_WORK: Final[Mapping[str, Work]] = {
    "add_done": "add", "model_call": "model", "providers_unavailable": "start",
    "stop_blocked": "stop"}
"""What an event that names no place is part of; of a phase, by its own name, the ones that can
be a fault."""
type Count = Literal[
    "messages", "top_k", "hits", "added", "corrected", "rejected", "supplemented", "unchanged",
    "unresolved", "dropped_messages", "dropped_user_speakers", "redacted_spans", "redacted_pii",
    "chat_calls", "tool_calls", "incomplete",
]
"""The numbers of a request's or a background Add's line, besides its status and time."""
JUDGE_REFUSALS: Final = (
    "envelope", "missing", "result_schema", "group_support", "entities", "relations",
    "restates_history", "tombstones", "external_only", "change_span", "sensitive_attribution",
    "response_json", "response_shape", "message_refusal", "truncated", "content_json",
    "output_schema", "output_bound", "usage_metadata", "model_metadata", "request_metadata",
)
"""Why no reply of the judge about a memory was accepted (``core.judge_records.JudgeFault``,
``core.provider_diagnostics.ProviderSchemaReason``)."""
RECORD_WORDS: Final = (
    "no_valid_group", "statement_invalid", "kind_invalid", "fact_bound", "secret",
    "sensitive_inference", "user_unattested", "fact_count_exceeded", "naming_spelling",
    "single_part", "unit_bound",
)
"""What else the program's own records of ``logging`` name: the rule that refused a statement
(``core.extraction_records.FactRule``) and why a unit of messages was not split
(``ingestion.extraction_stage.UnsplitReason``)."""
