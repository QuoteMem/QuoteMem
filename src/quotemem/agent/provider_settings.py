"""The provider settings a running service shows and changes (the memory console).

``ProviderSettings.view`` shows each role (``chat``, ``judge``, ``embed``) as resolved
(``core/model_identity.resolve_role``): provider, model, base URL and whether a key is set,
never the key; the catalog of presets, models and providers; and where a change is saved.

``ProviderSettings.change`` takes new settings for one or more roles, checks them as a start
would, refuses a different embedding model (the store holds that model's vectors; a new one
needs ``quotemem rebuild`` into a new data directory), probes the new endpoints with one call
each, then saves them to ``~/.quotemem/service.env`` (mode 600, the file ``quotemem setup``
writes and the plugins start the service from) and sends every later call to them. A key is
written only when one is given; an empty value removes a setting, so its default applies.
Without that file the change applies until the service stops, and the answer says so.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, cast

import httpx

from quotemem.agent.local_embedding import EmbeddingCommand, LocalModel
from quotemem.agent.model_cache import LOCAL_MODEL, LOCAL_PROVIDER
from quotemem.agent.probe import ProbeResult, probe_providers
from quotemem.agent.routing import ProviderRoutes, RoutedClient
from quotemem.agent.settings import (
    EMBED_ROLE_NAME,
    HOST_SETTINGS,
    ChatEndpoint,
    EmbeddingEndpoint,
    describe_endpoints,
    resolve_endpoints,
    resolve_judge,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.model_identity import (
    MODELS,
    PRESETS,
    PROVIDERS,
    ROLES,
    variable,
)
from quotemem.core.platform_files import open_private_file, validate_private_path

SETTINGS: Final = ("provider", "model", "base_url", "api_key", "model_pattern")
"""The settings of one role, each the ``QUOTEMEM_<ROLE>_<SETTING>`` variable."""
MAX_VALUE: Final = 2_048
"""The longest value a setting takes."""


def service_env_path() -> Path:
    """``~/.quotemem/service.env``, where ``quotemem setup`` writes the settings."""
    return Path.home() / ".quotemem" / "service.env"


def _variables() -> frozenset[str]:
    return frozenset(variable(role, setting.upper()) for role in ROLES for setting in SETTINGS)


def provider_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """The variables a role's resolution reads: every ``QUOTEMEM_<ROLE>_*`` setting, the
    chat options and the providers' own variables."""
    names = _variables() | HOST_SETTINGS | {
        "QUOTEMEM_EMBED_COMMAND", "QUOTEMEM_EMBED_TIMEOUT_SECONDS", "QUOTEMEM_EMBED_WORKERS",
        "QUOTEMEM_LOCAL_MODEL_SOURCE",
    } | {
        name for spec in PROVIDERS.values()
        for name in (spec.api_key_variable, spec.base_url_variable) if name
    } | {"QUOTEMEM_CHAT_STRUCTURED_OUTPUT", "QUOTEMEM_CHAT_REASONING",
         "QUOTEMEM_CHAT_REASONING_TOKENS", "QUOTEMEM_CHAT_REASONING_SECONDS",
         "QUOTEMEM_EMBED_SEND_DIMENSIONS"}
    return {name: value for name, value in environment.items() if name in names}


def catalog() -> dict[str, object]:
    """The presets, models and providers a setting may name."""
    return {
        "local_embedding": LOCAL_MODEL,
        "presets": [{"role": spec.role, "description": spec.description, "model": spec.model,
                     "provider": spec.provider, "follows": spec.follows}
                    for spec in PRESETS.values()],
        "models": [{"model": spec.key, "kind": spec.kind, "aliases": list(spec.aliases),
                    "providers": sorted(spec.identifiers)} for spec in MODELS.values()],
        "providers": [{"provider": spec.name, "description": spec.description,
                       "base_url": spec.base_url} for spec in PROVIDERS.values()],
    }


def _quoted(value: str) -> str:
    """A value as a service.env line holds it: as written, unless the reader would take its
    outer quotes off."""
    if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
        return ("'" if value[0] == '"' else '"') + value + ("'" if value[0] == '"' else '"')
    return value


def _assigned(line: str) -> str | None:
    """The variable a ``NAME=value`` line (``export`` allowed) sets, else None."""
    head, equals, _ = line.partition("=")
    words = head.split()
    if words[:1] == ["export"]:
        words = words[1:]
    return words[0] if equals and len(words) == 1 else None


def save_settings(path: Path, changes: Mapping[str, str | None]) -> None:
    """Rewrite ``changes`` in the env file at ``path``, keeping every other line.

    A value replaces the variable's line (or is added at the end); None removes it. The file
    is replaced atomically by a mode-600 file in its private folder.

    Raises:
        QuoteMemError: ``workspace_unsafe`` when the file or its folder is not private.
        OSError: When it cannot be read or written.
    """
    validate_private_path(path.parent, directory=True)
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
        lines = stream.read().splitlines()
    written: set[str] = set()
    kept: list[str] = []
    for line in lines:
        name = _assigned(line)
        if name is None or name not in changes:
            kept.append(line)
            continue
        value = changes[name]
        if value is not None and name not in written:
            kept.append(f"{name}={_quoted(value)}")
            written.add(name)
    kept.extend(f"{name}={_quoted(value)}" for name, value in changes.items()
                if value is not None and name not in written)
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    if staged.exists():
        staged.unlink()
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write("\n".join(kept) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class Applied:
    """The endpoints a change resolved to."""

    chat: ChatEndpoint
    embedding: EmbeddingEndpoint
    judge: ChatEndpoint | None


class ProviderSettings:
    """The service's provider settings, shown and changed by the console.

    Args:
        environment: The variables the service started with; only ``provider_environment``
            of them is kept.
        routes: The service's routes, which a change moves to the new endpoints.
        views: Further route views to move with them (the early check's, always without
            extended thinking).
        embedding_model: The model whose vectors the store holds.
        on_change: Called with the new endpoints after a change applied.
        env_file: The settings file to save to; None for ``service_env_path``.
        transport: The probe's transport (tests); None for the network.
    """

    def __init__(
        self, environment: Mapping[str, str], routes: ProviderRoutes, *,
        views: tuple[ProviderRoutes, ...] = (), embedding_model: str,
        on_change: Callable[[Applied], None] = lambda _applied: None,
        env_file: Path | None = None, transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._environment = provider_environment(environment)
        self._routes = routes
        self._views = views
        self._embedding_model = embedding_model
        self._on_change = on_change
        self._env_file = env_file
        self._transport = transport
        self._lock = threading.Lock()

    def _file(self) -> Path | None:
        path = self._env_file if self._env_file is not None else service_env_path()
        return path if path.is_file() else None

    def view(self) -> dict[str, object]:
        """Each role's settings with keys shown only as set or missing, the catalog, the
        latest model each role's replies named, and the file a change is saved to."""
        with self._lock:
            roles = describe_endpoints(self._environment)
        health = self._routes.health.snapshot()
        chat = roles.get("chat")
        if isinstance(chat, dict):
            cast(dict[str, object], chat)["resolved_model"] = health["chat"].get(
                "resolved_model")
        judge_set = any(self._environment.get(variable("judge", setting.upper()))
                        for setting in SETTINGS)
        managed = self._routes.chat.managed
        path = None if managed else self._file()
        return {
            "roles": roles, "judge_follows_chat": managed or not judge_set,
            "host_managed": managed,
            "embedding_bound": self._embedding_model, "catalog": catalog(),
            "saved_to": None if path is None else str(path),
        }

    def change(self, request: Mapping[str, object]) -> dict[str, object]:
        """Apply new settings: ``{"chat": {...}, "judge": {...}, "embed": {...}}``, each with
        any of ``SETTINGS`` as text; an empty text removes the setting (an empty key keeps the
        saved one). A judge whose other settings are all emptied follows chat again, and
        its own key goes too.

        Returns:
            ``view`` after the change, with ``saved``: whether the settings file holds it.

        Raises:
            QuoteMemError: ``invalid_request`` for a malformed body; ``schema_invalid`` or
                ``provider_unavailable`` for settings a start would refuse (naming the
                variable, never a value); ``workspace_binding_mismatch`` for another embedding
                model; ``provider_unavailable`` when a new endpoint does not answer as its
                model (its code and hint).
        """
        if self._routes.chat.managed or (
                isinstance(self._routes.embedding.command, EmbeddingCommand)
                and EMBED_ROLE_NAME in request):
            raise QuoteMemError("invalid_request", "Change launch settings and restart QuoteMem")
        changes = _changes(request)
        if changes.get("QUOTEMEM_EMBED_PROVIDER") == LOCAL_PROVIDER:
            changes["QUOTEMEM_EMBED_MODEL"] = LOCAL_MODEL
            for field in ("BASE_URL", "API_KEY", "MODEL_PATTERN"):
                changes["QUOTEMEM_EMBED_" + field] = None
        with self._lock:
            updated = dict(self._environment)
            for name, value in changes.items():
                if value is None:
                    updated.pop(name, None)
                else:
                    updated[name] = value
            chat, embedding = resolve_endpoints(updated)
            judge = resolve_judge(updated)
            if embedding.model != self._embedding_model:
                raise QuoteMemError(
                    "workspace_binding_mismatch",
                    f"This store holds vectors of {self._embedding_model}; another embedding "
                    "model needs a new store: run `quotemem rebuild --from <this data dir> "
                    "--to <new data dir>` with the new model set, then use the new data dir",
                )
            current = self._routes.embedding.command
            if isinstance(embedding.command, LocalModel):
                if isinstance(current, LocalModel):
                    embedding = self._routes.embedding
                else:
                    embedding.command.prepare(self._routes.dimensions)
            routes = ProviderRoutes(chat, embedding, self._routes.dimensions, judge=judge,
                                    calibration_dir=self._routes.calibration_dir)
            with RoutedClient(routes, transport=self._transport) as client:
                result = probe_providers(client, routes)
            if not result.ok:
                raise QuoteMemError("provider_unavailable", _failure(result))
            path = self._file()
            if path is not None:
                save_settings(path, changes)
            self._environment = updated
            self._routes.use_endpoints(chat, embedding, judge)
            for view in self._views:
                view.use_endpoints(
                    replace(chat, reasoning="off"), embedding,
                    None if judge is None else replace(judge, reasoning="off"))
        self._on_change(Applied(chat, embedding, judge))
        return {**self.view(), "saved": path is not None}


def _failure(result: ProbeResult) -> str:
    return f"The {result.role or 'provider'} check failed ({result.code}): {result.hint or ''}"


def _changes(request: Mapping[str, object]) -> dict[str, str | None]:
    """The variables a change body sets (a value) or removes (None).

    Raises:
        QuoteMemError: ``invalid_request`` naming the field that is not a role, a setting
            or one line of printable text.
    """
    changes: dict[str, str | None] = {}
    for role, settings in request.items():
        if role not in ROLES or not isinstance(settings, dict):
            raise QuoteMemError("invalid_request",
                                "The body maps chat, judge or embed to their settings")
        for setting, value in cast(dict[str, object], settings).items():
            if setting not in SETTINGS or not isinstance(value, str):
                raise QuoteMemError("invalid_request",
                                    f"{role} settings are text: {', '.join(SETTINGS)}")
            text = value.strip()
            if len(text) > MAX_VALUE or not all(0x20 <= ord(c) < 0x7F for c in text):
                raise QuoteMemError("invalid_request",
                                    f"{role}.{setting} is one line of printable text")
            if setting == "api_key" and not text:
                continue
            changes[variable(role, setting.upper())] = text or None
    if not changes:
        raise QuoteMemError("invalid_request", "The body changes no setting")
    key = variable("judge", "API_KEY")
    own = {variable("judge", setting.upper()) for setting in SETTINGS} - {key}
    if own <= {name for name, value in changes.items() if value is None}:
        changes[key] = None  # the judge follows chat again: a key of its own would keep it apart
    return changes
