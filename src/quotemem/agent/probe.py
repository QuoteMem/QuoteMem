"""Probe providers and check any alternate embedding scale, with a hint on failure.

The service probes before it opens the store, because opening runs the embedding
canary and fails without a reachable provider. Embedding goes first: without it
neither Add nor Search works. The chat probe asks for a one-field JSON object in
the configured structured-output mode.

A reply whose model the routing did not admit fails the probe with ``model_mismatch``,
naming the reported model. A passed chat probe reports the model the reply named
(``ProbeResult.resolved_model``): the configured name, or a dated snapshot of it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import Any, Final, cast

import httpx

from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.routing import Part, ProviderRoutes, Role, RoutedClient
from quotemem.agent.settings import CANONICAL_CHAT_BASE_URL, CANONICAL_EMBEDDING_BASE_URL
from quotemem.core.calibration import CalibrationError
from quotemem.core.failure_reason import FailureReason, failure_reason
from quotemem.core.log_words import told_failure
from quotemem.core.model_identity import admits_model, on_this_computer
from quotemem.core.semantic import has_direction
from quotemem.providers.config import EMBEDDING_MODEL

PROBE_TIMEOUT_SECONDS = 30.0
PROBE_CHAT_READ_SECONDS = 60.0
"""The chat probe's read wait: under ``QUOTEMEM_CHAT_REASONING=high`` it leaves a reasoning
attempt 30 s and its resend without thinking 30 s (``quotemem.agent.routing``), so the probe
exercises the thinking parameters as every call sends them."""
_PROBE_SCHEMA = {
    "type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
    "additionalProperties": False,
}


_SETTINGS: Final[dict[Part, str]] = {
    "chat": "QUOTEMEM_CHAT", "judge": "QUOTEMEM_JUDGE", "embedding": "QUOTEMEM_EMBED"}
"""How the variables of each part start; a hint names the part's own."""
_NAMED: Final = re.compile(
    r"\bQUOTEMEM_[A-Z]+(?:_[A-Z]+)*(?:=[a-z_]+)?|--embedding-dimensions \d+")
"""A setting in a hint, with the value it is to have when the hint gives one."""


@dataclass(frozen=True)
class ProbeResult:
    """One probe's outcome; ``code``, ``provider_code`` and ``hint`` are content-free.

    ``provider_code`` is the provider's own error code of a refused call (Model
    Studio's ``Arrearage`` or ``invalid_api_key``), when its reply names one.
    ``resolved_model`` is the model a passed chat probe's reply named. ``judge`` marks a failed
    chat probe that was the judge's, sent to an endpoint of its own. ``here`` marks a failed
    probe of a model that runs on this computer. ``failure`` is the error of a probe that got
    no reply: one ``code`` stands for many causes.
    """

    ok: bool
    role: Role | None = None
    code: str | None = None
    hint: str | None = None
    provider_code: str | None = None
    resolved_model: str | None = None
    judge: bool = False
    here: bool = False
    failure: FailureReason | None = None

    @property
    def part(self) -> Part | None:
        """Whose model failed."""
        return "judge" if self.judge else self.role

    @property
    def settings(self) -> tuple[str, ...]:
        """The settings the hint names: what to change is the same in every language."""
        return tuple(dict.fromkeys(_NAMED.findall(self.hint or "")))

    @property
    def told(self) -> str | None:
        """The word a person is told for ``code``."""
        if self.code is None:
            return None
        trace = self.failure.trace if self.failure else ()
        return told_failure(self.code, here=self.here,
                            causes=(entry.exception_type for entry in trace))


_PROVIDER_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
"""A provider error code the report shows: one plain identifier, never free text."""


def _provider_code(response: httpx.Response, key: str) -> str | None:
    """The ``error.code`` (or top-level ``code``) of a failed reply, when it is an identifier
    and not the ``key`` the provider was sent."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    document = cast(dict[str, Any], body)
    error = document.get("error")
    if isinstance(error, dict):
        document = cast(dict[str, Any], error)
    code = document.get("code")
    return code if isinstance(code, str) and code != key and _PROVIDER_CODE.fullmatch(
        code) else None


def _failed(part: Part, code: str, hint: str, provider_code: str | None = None) -> ProbeResult:
    role: Role = "embedding" if part == "embedding" else "chat"
    return ProbeResult(False, role, code, hint, provider_code, judge=part == "judge")


def _refused(part: Part, response: httpx.Response, structured: str, key: str) -> ProbeResult:
    provider_code = _provider_code(response, key)
    code, hint = _status_hint(part, response.status_code, structured)
    if provider_code == "Arrearage":
        hint = f"The {part} provider's account is overdue (Arrearage); top it up"
    elif provider_code == "AccessDenied":
        hint = f"Activate the {part} model and check that your account or API key can use it"
    return _failed(part, code, hint, provider_code)


def _status_hint(part: Part, status: int, structured: str, *,
                 managed: bool = False) -> tuple[str, str]:
    prefix = _SETTINGS[part]
    if managed:
        prefix = "QUOTEMEM_HOST"
        if status == 401:
            return "http_401", "The host refused QUOTEMEM_HOST_TOKEN"
    if status == 401:
        return f"http_{status}", f"The {part} provider refused the key; check {prefix}_API_KEY"
    if status == 403:
        return "http_403", f"Check that your account or API key can use {prefix}_MODEL"
    if status == 404:
        return "http_404", f"Check {prefix}_BASE_URL (it ends before /chat/completions or " \
            f"/embeddings) and {prefix}_MODEL"
    if status == 429:
        return "http_429", f"The {part} provider is rate limiting or out of quota"
    if status == 400 and part != "embedding" and structured == "json_schema":
        return "http_400", f"The {part} provider rejected the request; if it lacks strict JSON " \
            "schemas set QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object"
    if status == 400 and part == "embedding":
        return "http_400", "The embedding provider rejected the request; check " \
            "QUOTEMEM_EMBED_MODEL, and set QUOTEMEM_EMBED_SEND_DIMENSIONS=false if it does not " \
            "accept a dimensions parameter"
    if status == 400:
        return "http_400", f"The {part} provider rejected the request; check {prefix}_MODEL"
    return f"http_{status}", f"The {part} provider is unavailable"


LARGEST_STORE: Final = 2048
"""The most dimensions a store can hold. A shorter vector is filled up to the store's size."""
_MODEL_SHOWN = 80
"""Characters of a reported model name a hint shows."""


def _mismatch(part: Part, configured: str, reported: object) -> ProbeResult:
    prefix = _SETTINGS[part]
    shown = reported[:_MODEL_SHOWN] if isinstance(reported, str) and reported else "no model"
    return _failed(
        part, "model_mismatch",
        f"The {part} reply names {shown!r}, not the configured {configured!r}; set "
        f"{prefix}_MODEL to the served model, or {prefix}_MODEL_PATTERN to a pattern "
        "that matches both",
    )


_COMMAND_HINTS: Final[dict[type[httpx.HTTPError], str]] = {
    httpx.ConnectError: "Check the executable path and permissions",
    httpx.ReadTimeout: "The executable exceeded the embedding deadline",
    httpx.ReadError: "The executable failed. Check its arguments and model files",
    httpx.RemoteProtocolError: "Check the JSON, model, indexes and vector dimensions",
}


_CONNECTION_HINTS: Final = {
    "certificate_invalid": "The server's TLS certificate could not be verified.",
    "tls_failed": "The TLS connection failed. Check whether the server supports HTTPS.",
    "connection_refused": "The connection was refused. Check the server and port.",
    "lookup_failed": "The host name could not be resolved.",
}


def _unreached(part: Part, address: str, error: httpx.HTTPError, hint: str) -> ProbeResult:
    """Name the cause of a failed connection without exposing the exception text."""
    result = replace(_failed(part, type(error).__name__, hint),
                     here=on_this_computer(address), failure=failure_reason("", error))
    cause = _CONNECTION_HINTS.get(result.told or "")
    return replace(result, hint=f"{cause} {hint}") if cause else result


def _embedding_unreached(routes: ProviderRoutes, error: httpx.HTTPError) -> ProbeResult:
    """No reply of the embedding model came: ``error`` of the network, or of the program on
    this computer that makes the vectors."""
    command = routes.embedding.command
    hint = "Check QUOTEMEM_EMBED_BASE_URL, the network and any proxy settings"
    if isinstance(command, LocalModel):
        hint = "Check local model runtime, memory and embedding deadline"
    elif command:
        hint = "QUOTEMEM_EMBED_COMMAND: " + _COMMAND_HINTS.get(
            type(error), "Check the embedding executable")
    return _unreached("embedding", routes.embedding.base_url, error, hint)


def probe_embedding(client: httpx.Client, routes: ProviderRoutes) -> ProbeResult:
    """Embed one text and check the vector fits the store."""
    mismatches = routes.health.count("embedding", "model_mismatch")
    try:
        response = client.post(CANONICAL_EMBEDDING_BASE_URL + "/embeddings", json={
            "model": EMBEDDING_MODEL, "input": ["QuoteMem provider probe"],
            "dimensions": routes.dimensions, "encoding_format": "float",
        }, timeout=(routes.embedding.command.timeout if routes.embedding.command
                    else PROBE_TIMEOUT_SECONDS))
    except httpx.HTTPError as error:
        return _embedding_unreached(routes, error)
    if not response.is_success:
        return _refused("embedding", response, "", routes.embedding.api_key)
    try:
        raw = cast(dict[str, Any], response.json())
        vector = cast(object, cast(list[Any], raw["data"])[0]["embedding"])
        if not isinstance(vector, list):
            raise ValueError("embedding must be a list")
    except (ValueError, KeyError, IndexError, TypeError):
        return ProbeResult(False, "embedding", "reply_shape",
                           "The embedding reply is not an OpenAI-compatible embeddings object")
    if routes.health.count("embedding", "model_mismatch") > mismatches or (
        raw.get("model") != EMBEDDING_MODEL
    ):
        return _mismatch("embedding", routes.embedding.model, raw.get("model"))
    values = cast(list[object], vector)
    if len(values) > routes.dimensions:
        way = (f"create the store with --embedding-dimensions {LARGEST_STORE}"
               if len(values) <= LARGEST_STORE else
               f"choose a model with at most {LARGEST_STORE} dimensions")
        if not routes.embedding.shorten:
            way += (", or set QUOTEMEM_EMBED_SHORTEN=true if the model's publisher says its "
                    "vectors can be shortened (Matryoshka)")
        return ProbeResult(False, "embedding", "dimension_mismatch",
                           f"The model returns {len(values)} dimensions and the store holds "
                           f"{routes.dimensions}; {way}")
    try:
        valid = all(
            isinstance(value, int | float) and not isinstance(value, bool) for value in values
        ) and has_direction([float(cast(float, value)) for value in values])
    except OverflowError:
        valid = False
    if not valid:
        return ProbeResult(False, "embedding", "vector_invalid",
                           "The model must return a finite, nonzero embedding vector")
    return ProbeResult(True, "embedding")


def probe_chat(client: httpx.Client, routes: ProviderRoutes, *, judge: bool = False) -> ProbeResult:
    """Ask for ``{"ok": true}`` in the configured structured-output mode; with ``judge``, as a
    memory judge attempt, which the routing sends to the judge's own endpoint."""
    endpoint = routes.judge if judge and routes.judge is not None else routes.chat
    part: Part = "judge" if judge and routes.judge is not None else "chat"
    structured = endpoint.structured_output
    mismatches = routes.health.count("chat", "model_mismatch")
    try:
        response = client.post(CANONICAL_CHAT_BASE_URL + "/chat/completions", json={
            "model": endpoint.model, "stream": False, "max_tokens": 256,
            "messages": [
                {"role": "system", "content": 'Reply with the JSON object {"ok": true}.'},
                {"role": "user", "content": "ping"},
            ],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "probe", "strict": True, "schema": _PROBE_SCHEMA,
            }},
        }, timeout=httpx.Timeout(PROBE_TIMEOUT_SECONDS, read=PROBE_CHAT_READ_SECONDS),
            extensions={"aml_judge_attempt": 1} if judge else None)
    except httpx.HTTPError as error:
        hint = ("Check QUOTEMEM_HOST_BASE_URL" if endpoint.managed else
                f"Check {_SETTINGS[part]}_BASE_URL, the network and any proxy settings")
        return _unreached("chat" if endpoint.managed else part, endpoint.base_url, error, hint)
    if not response.is_success:
        if endpoint.managed:
            code, hint = _status_hint("chat", response.status_code, structured, managed=True)
            return ProbeResult(False, "chat", code, hint)
        return _refused(part, response, structured, endpoint.api_key)
    try:
        raw = cast(dict[str, Any], response.json())
        content = cast(str, cast(list[Any], raw["choices"])[0]["message"]["content"])
        json.loads(content)
    except (ValueError, KeyError, IndexError, TypeError):
        return _failed(part, "reply_shape", f"The {part} reply is not one JSON object; try "
                       "QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object")
    reported = raw.get("model")
    if routes.health.count("chat", "model_mismatch") > mismatches or not admits_model(
        endpoint.model, endpoint.model_pattern, reported,
    ):
        if endpoint.managed:
            return ProbeResult(False, "chat", "model_mismatch",
                               "Check QUOTEMEM_HOST_MODEL and QUOTEMEM_HOST_MODEL_PATTERN")
        return _mismatch(part, endpoint.model, reported)
    return ProbeResult(True, "chat", resolved_model=cast(str, reported))


def probe_providers(client: httpx.Client, routes: ProviderRoutes) -> ProbeResult:
    """Probe embedding, then chat; the first failure is returned, else the chat probe's
    resolved model."""
    embedded = probe_embedding(client, routes)
    if not embedded.ok:
        return embedded
    if isinstance(client, RoutedClient):
        try:
            _ = client.embedding_calibration
        except CalibrationError as error:
            return ProbeResult(False, "embedding", "calibration_failed",
                               f"Embedding calibration failed. {error}. Choose an embedding "
                               "model that supports English and Chinese.")
        except httpx.HTTPStatusError as error:
            refused = _refused("embedding", error.response, "", routes.embedding.api_key)
            return refused if refused.code != "http_400" else replace(
                refused, hint="Check the provider and batch limit for embedding calibration")
        except httpx.HTTPError as error:
            return _embedding_unreached(routes, error)
    chatted = probe_chat(client, routes)
    if not chatted.ok:
        return chatted
    if routes.judge is not None:
        judged = probe_chat(client, routes, judge=True)
        if not judged.ok:
            return judged
    return ProbeResult(True, resolved_model=chatted.resolved_model)
