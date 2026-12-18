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
import math
import re
from dataclasses import dataclass
from typing import Any, cast

import httpx

from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.routing import EMBEDDING_PROBE_EXTENSION, ProviderRoutes, Role, RoutedClient
from quotemem.agent.settings import CANONICAL_CHAT_BASE_URL, CANONICAL_EMBEDDING_BASE_URL
from quotemem.core.calibration import CalibrationError
from quotemem.core.model_identity import admits_model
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


@dataclass(frozen=True)
class ProbeResult:
    """One probe's outcome; ``code``, ``provider_code`` and ``hint`` are content-free.

    ``provider_code`` is the provider's own error code of a refused call (Model
    Studio's ``Arrearage`` or ``invalid_api_key``), when its reply names one.
    ``resolved_model`` is the model a passed chat probe's reply named.
    """

    ok: bool
    role: Role | None = None
    code: str | None = None
    hint: str | None = None
    provider_code: str | None = None
    resolved_model: str | None = None


_PROVIDER_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
"""A provider error code the report shows: one plain identifier, never free text."""


def _provider_code(response: httpx.Response) -> str | None:
    """The ``error.code`` (or top-level ``code``) of a failed reply, when it is an identifier."""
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
    return code if isinstance(code, str) and _PROVIDER_CODE.fullmatch(code) else None


def _refused(role: Role, response: httpx.Response, structured: str) -> ProbeResult:
    provider_code = _provider_code(response)
    code, hint = _status_hint(role, response.status_code, structured)
    if provider_code == "Arrearage":
        hint = f"The {role} provider's account is overdue (Arrearage); top it up"
    elif provider_code == "AccessDenied":
        hint = f"Activate the {role} model and check that your account or API key can use it"
    return ProbeResult(False, role, code, hint, provider_code)


def _status_hint(role: Role, status: int, structured: str, *,
                 managed: bool = False) -> tuple[str, str]:
    prefix = "QUOTEMEM_CHAT" if role == "chat" else "QUOTEMEM_EMBED"
    if managed:
        prefix = "QUOTEMEM_HOST"
        if status == 401:
            return "http_401", "The host refused QUOTEMEM_HOST_TOKEN"
    if status == 401:
        return f"http_{status}", f"The {role} provider refused the key; check {prefix}_API_KEY"
    if status == 403:
        return "http_403", f"Check that your account or API key can use {prefix}_MODEL"
    if status == 404:
        return "http_404", f"Check {prefix}_BASE_URL (it ends before /chat/completions or " \
            f"/embeddings) and {prefix}_MODEL"
    if status == 429:
        return "http_429", f"The {role} provider is rate limiting or out of quota"
    if status == 400 and role == "chat" and structured == "json_schema":
        return "http_400", "The chat provider rejected the request; if it lacks strict JSON " \
            "schemas set QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object"
    if status == 400:
        return "http_400", f"The {role} provider rejected the request; check {prefix}_MODEL"
    return f"http_{status}", f"The {role} provider is unavailable"


_MODEL_SHOWN = 80
"""Characters of a reported model name a hint shows."""


def _mismatch(role: Role, routes: ProviderRoutes, reported: object,
              configured: str | None = None) -> ProbeResult:
    prefix = "QUOTEMEM_CHAT" if role == "chat" else "QUOTEMEM_EMBED"
    if configured is None:
        configured = routes.chat.model if role == "chat" else routes.embedding.model
    shown = reported[:_MODEL_SHOWN] if isinstance(reported, str) and reported else "no model"
    return ProbeResult(
        False, role, "model_mismatch",
        f"The {role} reply names {shown!r}, not the configured {configured!r}; set "
        f"{prefix}_MODEL to the served model, or {prefix}_MODEL_PATTERN to a pattern "
        "that matches both",
    )


def probe_embedding(client: httpx.Client, routes: ProviderRoutes) -> ProbeResult:
    """Embed one text and check the vector fits the store."""
    mismatches = routes.health.count("embedding", "model_mismatch")
    try:
        response = client.post(CANONICAL_EMBEDDING_BASE_URL + "/embeddings", json={
            "model": EMBEDDING_MODEL, "input": ["QuoteMem provider probe"],
            "dimensions": routes.dimensions, "encoding_format": "float",
        }, timeout=(routes.embedding.command.timeout if routes.embedding.command
                    else PROBE_TIMEOUT_SECONDS), extensions={EMBEDDING_PROBE_EXTENSION: True})
    except httpx.HTTPError as error:
        if isinstance(routes.embedding.command, LocalModel):
            return ProbeResult(False, "embedding", type(error).__name__,
                               "Check local model runtime, memory and embedding deadline")
        if routes.embedding.command:
            hints: dict[type[httpx.HTTPError], str] = {
                httpx.ConnectError: "Check the executable path and permissions",
                httpx.ReadTimeout: "The executable exceeded the embedding deadline",
                httpx.ReadError: "The executable failed. Check its arguments and model files",
                httpx.RemoteProtocolError: "Check the JSON, model, indexes and vector dimensions",
            }
            hint = hints.get(type(error), "Check the embedding executable")
            return ProbeResult(False, "embedding", type(error).__name__,
                               f"QUOTEMEM_EMBED_COMMAND: {hint}")
        return ProbeResult(False, "embedding", type(error).__name__,
                           "Check QUOTEMEM_EMBED_BASE_URL, the network and any proxy settings")
    if not response.is_success:
        return _refused("embedding", response, "")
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
        return _mismatch("embedding", routes, raw.get("model"))
    values = cast(list[object], vector)
    if len(values) < routes.dimensions:
        return ProbeResult(False, "embedding", "dimension_mismatch",
                           f"The model returns fewer than {routes.dimensions} dimensions; "
                           "choose a model that can return the configured dimensions")
    if len(values) > routes.dimensions:
        return ProbeResult(False, "embedding", "dimension_mismatch",
                           f"The model returns more than {routes.dimensions} dimensions; set "
                           "QUOTEMEM_EMBED_SEND_DIMENSIONS=true if it accepts a dimensions "
                           "parameter, or choose a smaller model")
    try:
        valid = all(
            isinstance(value, int | float) and not isinstance(value, bool)
            and math.isfinite(value) for value in values
        ) and any(values)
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
        if endpoint.managed:
            return ProbeResult(False, "chat", type(error).__name__, "Check QUOTEMEM_HOST_BASE_URL")
        return ProbeResult(False, "chat", type(error).__name__,
                           "Check QUOTEMEM_CHAT_BASE_URL, the network and any proxy settings")
    if not response.is_success:
        if endpoint.managed:
            code, hint = _status_hint("chat", response.status_code, structured, managed=True)
            return ProbeResult(False, "chat", code, hint)
        return _refused("chat", response, structured)
    try:
        raw = cast(dict[str, Any], response.json())
        content = cast(str, cast(list[Any], raw["choices"])[0]["message"]["content"])
        json.loads(content)
    except (ValueError, KeyError, IndexError, TypeError):
        return ProbeResult(False, "chat", "reply_shape",
                           "The chat reply is not one JSON object; try "
                           "QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object")
    reported = raw.get("model")
    if routes.health.count("chat", "model_mismatch") > mismatches or not admits_model(
        endpoint.model, endpoint.model_pattern, reported,
    ):
        if endpoint.managed:
            return ProbeResult(False, "chat", "model_mismatch",
                               "Check QUOTEMEM_HOST_MODEL and QUOTEMEM_HOST_MODEL_PATTERN")
        return _mismatch("chat", routes, reported, endpoint.model)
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
        except httpx.HTTPError:
            return ProbeResult(False, "embedding", "calibration_unavailable",
                               "Check the provider and batch limit for embedding calibration")
    chatted = probe_chat(client, routes)
    if not chatted.ok:
        return chatted
    if routes.judge is not None:
        judged = probe_chat(client, routes, judge=True)
        if not judged.ok:
            return judged
    return ProbeResult(True, resolved_model=chatted.resolved_model)
