"""Agent-profile settings: environment, data directory, token and store binding.

An agent store lives in one data directory:

- ``workspace/``: the QuoteMem workspace (mode 0700), served by the bench composition;
- ``agent.json``: the nonsecret binding of the store to its embedding model;
- ``token``: the generated HTTP bearer token (mode 0600) unless one is configured.

Provider endpoints are resolved from the environment on every start and never
written into the workspace (``quotemem.agent.routing``), so a gateway URL or key can
change without making the store unopenable. The embedding model and dimension
stay bound: vectors of another model would share no space with the stored ones.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, cast

import httpx
from pydantic import ValidationError

from quotemem.agent.local_embedding import EmbeddingCommand, LocalModel
from quotemem.agent.model_cache import LOCAL_PROVIDER, LocalFiles
from quotemem.core.bootstrap import WorkspaceConfiguration
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import AddMode, ReviewMode
from quotemem.core.model_identity import (
    LOOPBACK_HOSTS,
    ROLES,
    VARIABLES,
    ResolvedRole,
    Role,
    endpoint_url,
    model_name,
    model_pattern,
    provider_key,
    resolve_role,
    variable,
)
from quotemem.core.platform_files import (
    WorkspaceUnsafe,
    ensure_private_directory,
    exclusive_owner,
    open_private_file,
    replace_private,
    storage_path,
    validate_private_path,
)
from quotemem.core.settings_table import TABLE, given_value, read_start, start_value
from quotemem.providers.config import (
    AGENT_JOB_ID,
    CANONICAL_CHAT_BASE_URL,
    CANONICAL_EMBEDDING_BASE_URL,
    DEFAULT_ADD_MODE,
    ProviderConfig,
)
from quotemem.store.metadata import StrictModel

ROUTED_KEYS: Final[Mapping[str, str]] = {
    "DASHSCOPE_API_KEY": "agent-routed", "OPENAI_API_KEY": "agent-routed",
}
"""Placeholder credentials for the core: the routing clients replace them on the wire."""

type StructuredOutput = Literal["json_schema", "json_object"]
type ReasoningParameters = Literal["off", "high", "none", "effort", "passthrough"]

DEFAULT_REASONING_TOKENS: Final = int(TABLE["chat_reasoning_tokens"].default)
"""The reasoning tokens ``high`` adds to the output bound of a chat call that thinks
(``quotemem.agent.routing``).

DeepSeek v4.1 flash (1017) on DashScope at high effort, over one test conversation, a
correction batch and a statement forget (88 calls): reasoning tokens per call were
p50 1,884, p90 8,903 and at most 22,270 for extraction, p50 5,263, p90 22,633 and at most
22,712 for the judge, and at most 3,929 for a forget vote, with answers of at most 1,344
tokens. A one-member judge reply bounded at 4,096 answer tokens then has 28,672 in all, the
benchmark modes' four-member bound. At the 181 tokens a second measured, 24,576 reasoning
tokens take about 136 s, so ``DEFAULT_REASONING_SECONDS`` usually ends a long reasoning
reply first; the bound stops a faster runaway."""
DEFAULT_REASONING_SECONDS: Final = float(TABLE["chat_reasoning_seconds"].default)
"""How long ``high`` waits for one reasoning reply before asking again without thinking.

In the same run 86 of 88 calls answered within it (extraction at most 108 s); two judge
replies of 22,633 and 22,712 reasoning tokens (126 s and 135 s) were asked again without
thinking and answered in about 5 s. A call thus waits at most this long plus its answer
without thinking. A call with a shorter time limit waits at most half of it, and at most
that limit less 30 s, so the resend without thinking keeps time to answer
(``quotemem.agent.routing``)."""
_CHAT_OPTIONS: Final = ("chat_structured_output", "chat_reasoning", "chat_reasoning_tokens",
                        "chat_reasoning_seconds")
_EMBED_OPTIONS: Final = ("embed_provider", "embed_timeout_seconds", "embed_send_dimensions",
                         "embed_shorten")
_COMMAND_SECONDS: Final = 30.0
_LOCAL_SECONDS: Final = 120.0
"""How long one batch of an embedding command, and of the local model, may take."""
AGENT_ADD_MODE: Final[AddMode] = "agent"
"""The Add mode a new agent store is created with: long-lived memory from live chat.

A store created before this default stored no mode and keeps ``DEFAULT_ADD_MODE``
(``lean-local``); a store's frozen mode is never rewritten."""


@dataclass(frozen=True)
class ChatEndpoint:
    """One OpenAI-compatible chat-completions endpoint.

    Attributes:
        base_url: The service root, ``https`` or loopback ``http``.
        model: The model name sent on the wire.
        api_key: The bearer credential; never represented or persisted.
        structured_output: ``json_schema`` sends strict schemas; ``json_object``
            sends JSON mode and states the schema in a system message.
        reasoning: ``off`` asks for no thinking from the start. ``none`` starts without a
            field and asks only after observing reasoning. Both learn the provider's
            control from replies. ``high`` adds ``reasoning_room`` for calls that may think
            and resends cut or late replies without thinking. ``effort`` keeps only
            ``reasoning_effort``. ``passthrough`` keeps the core's parameters.
        reasoning_room: Under ``high``, the reasoning tokens added to each call's output
            bound (``QUOTEMEM_CHAT_REASONING_TOKENS``).
        reasoning_wait: Under ``high``, the longest wait in seconds for one reasoning reply
            (``QUOTEMEM_CHAT_REASONING_SECONDS``).
        managed: The host supplies a loopback gateway and an optional scoped token.
        model_pattern: A full-match pattern for reported model ids; None admits the
            configured name and that name with a date suffix.
    """

    base_url: str
    model: str
    api_key: str = field(repr=False)
    structured_output: StructuredOutput = "json_schema"
    reasoning: ReasoningParameters = "off"
    model_pattern: re.Pattern[str] | None = None
    reasoning_room: int = DEFAULT_REASONING_TOKENS
    reasoning_wait: float = DEFAULT_REASONING_SECONDS
    managed: bool = False


@dataclass(frozen=True)
class EmbeddingEndpoint:
    """One OpenAI-compatible HTTP or local executable embeddings endpoint.

    Attributes:
        base_url: The service root, ``https`` or loopback ``http``.
        model: The model name sent on the wire.
        api_key: The bearer credential; never represented or persisted.
        send_dimensions: Send the store's dimension; models without that parameter
            return their native size, which is zero-padded when smaller.
        model_pattern: As for chat.
        command: A model on this computer in place of HTTP.
        shorten: Keep the first numbers of a longer vector, as many as the store holds. Right
            only for a model trained so that they stand alone (Matryoshka).
    """

    base_url: str
    model: str
    api_key: str = field(repr=False)
    send_dimensions: bool = True
    model_pattern: re.Pattern[str] | None = None
    command: EmbeddingCommand | LocalModel | None = None
    shorten: bool = False


class RoutedEnvironment(Mapping[str, str]):
    """The core's environment in an agent store, read at each call.

    The placeholder keys (``ROUTED_KEYS``; the routing clients send the real ones) and the
    model and reply-model pattern of the current chat and judge endpoints, so the core names
    and admits the model the routing sends each call to
    (``core/model_identity.ChatModelProfile``), and a changed endpoint applies to the next
    call. The base URLs are the canonical ones the routing maps.
    """

    def __init__(self, chat: Callable[[], ChatEndpoint],
                 judge: Callable[[], ChatEndpoint | None] = lambda: None) -> None:
        self._chat = chat
        self._judge = judge

    def _values(self) -> dict[str, str]:
        values = {**ROUTED_KEYS}
        endpoints: list[tuple[Role, ChatEndpoint]] = [("chat", self._chat())]
        judge = self._judge()
        if judge is not None:
            endpoints.append(("judge", judge))
        for role, endpoint in endpoints:
            values.update({
                variable(role, "PROVIDER"): "custom",
                variable(role, "BASE_URL"): CANONICAL_CHAT_BASE_URL,
                variable(role, "MODEL"): endpoint.model,
                variable(role, "MODEL_PATTERN"): (
                    "" if endpoint.model_pattern is None else endpoint.model_pattern.pattern),
            })
        return values

    def __getitem__(self, name: str) -> str:
        return self._values()[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values())

    def __len__(self) -> int:
        return len(self._values())


EMBED_ROLE_NAME: Final[Role] = "embed"
HOST_SETTINGS: Final = frozenset({
    "QUOTEMEM_HOST_BASE_URL", "QUOTEMEM_HOST_MODEL", "QUOTEMEM_HOST_TOKEN",
    "QUOTEMEM_HOST_MODEL_PATTERN",
})


def host_managed(environment: Mapping[str, str]) -> bool:
    """A partial launch configuration must never fall back to another chat provider."""
    return not HOST_SETTINGS.isdisjoint(environment)


def _role(environment: Mapping[str, str], role: Role) -> ResolvedRole:
    """Keep launch credentials separate from the normal cross-role key defaults."""
    command = role == EMBED_ROLE_NAME and given_value("embed_command", environment) is not None
    selector = "QUOTEMEM_EMBED_PROVIDER"
    if role == EMBED_ROLE_NAME and start_value("embed_provider", environment) == LOCAL_PROVIDER:
        if command or environment.get("QUOTEMEM_EMBED_BASE_URL", "").strip():
            raise QuoteMemError("schema_invalid", "Local embeddings cannot use an embedding "
                                "command or URL. Remove that setting and retry")
        model = LocalFiles.from_environment(environment).model
        if environment.get("QUOTEMEM_EMBED_MODEL", "").strip() not in ("", model):
            raise QuoteMemError("schema_invalid", f"The local embedding model is {model}. Remove "
                                "QUOTEMEM_EMBED_MODEL or set it to this name")
        return ResolvedRole(role, LOCAL_PROVIDER, model, "local://127.0.0.1", None, None,
                            None, {"model": selector, "base_url": selector})
    if not command and not host_managed(environment):
        return resolve_role(environment, role)

    host = role != EMBED_ROLE_NAME
    prefix = "QUOTEMEM_HOST" if host else "QUOTEMEM_EMBED"
    name = prefix + "_MODEL"
    url = prefix + "_BASE_URL"
    if host and not all(environment.get(field, "").strip() for field in (name, url)):
        present = ", ".join(sorted(HOST_SETTINGS.intersection(environment)))
        raise QuoteMemError(
            "schema_invalid",
            f"Setting {present} selects host mode even when empty. "
            f"Set {url} to the local gateway and {name} to its chat model, "
            "or unset all the listed settings to leave host mode")
    model = model_name(environment.get(name, ""), name)
    sources = {"model": name}
    key = None
    pattern = None
    if command:
        if environment.get(url, "").strip():
            raise QuoteMemError("schema_invalid",
                                "Choose QUOTEMEM_EMBED_COMMAND or QUOTEMEM_EMBED_BASE_URL")
        base = "stdio://local"
        sources["base_url"] = "QUOTEMEM_EMBED_COMMAND"
    else:
        try:
            base = endpoint_url(environment.get(url, ""), url)
            target = httpx.URL(base)
        except (ValueError, httpx.InvalidURL):
            raise QuoteMemError("schema_invalid", f"Check {url}") from None
        if host and target.host not in LOOPBACK_HOSTS:
            raise QuoteMemError("schema_invalid", f"{url} must use loopback")
        sources["base_url"] = url
        auth = "QUOTEMEM_HOST_TOKEN" if host else "QUOTEMEM_EMBED_API_KEY"
        if environment.get(auth):
            key = provider_key(environment[auth], auth)
            sources["api_key"] = auth
        elif not host and target.host not in LOOPBACK_HOSTS:
            raise QuoteMemError("provider_unavailable", f"Set {auth} for remote embeddings")
        match = prefix + "_MODEL_PATTERN"
        pattern = model_pattern(environment.get(match, ""), match)
        if pattern:
            sources["model_pattern"] = match
    return ResolvedRole(role, "custom", model, base, key, pattern, None, sources)


def resolve_roles(environment: Mapping[str, str]) -> dict[Role, ResolvedRole]:
    """Each role as this service resolves it."""
    return {role: _role(environment, role) for role in ROLES}


def describe_endpoints(environment: Mapping[str, str]) -> dict[Role, dict[str, object]]:
    """The resolved service roles without credentials or command arguments."""
    return {role: found.describe() for role, found in resolve_roles(environment).items()}


def _keyed(resolved: ResolvedRole) -> str:
    """The key a role is asked with. A server on this computer may have none."""
    if resolved.keyless:
        return ""
    if resolved.api_key is None:
        raise QuoteMemError("provider_unavailable",
                            f"Set {variable(resolved.role, 'API_KEY')} or the provider's key, or "
                            "save your keys with `quotemem setup`")
    return resolved.api_key


def _chat_endpoint(environment: Mapping[str, str], resolved: ResolvedRole, *,
                   optional: bool = False) -> ChatEndpoint:
    managed = host_managed(environment)
    options = read_start({}, environment, only=_CHAT_OPTIONS)
    return ChatEndpoint(
        base_url=resolved.base_url, model=resolved.model, managed=managed,
        api_key=(resolved.api_key or "") if managed or optional else _keyed(resolved),
        structured_output=cast(StructuredOutput, options["chat_structured_output"]),
        reasoning=cast(ReasoningParameters, options["chat_reasoning"]),
        model_pattern=resolved.pattern,
        reasoning_room=int(options["chat_reasoning_tokens"]),
        reasoning_wait=float(options["chat_reasoning_seconds"]),
    )


def resolve_endpoints(
    environment: Mapping[str, str], *, optional_chat: bool = False,
) -> tuple[ChatEndpoint, EmbeddingEndpoint]:
    """Resolve the chat and embedding endpoints, without network access.

    Each role resolves its preset, model and provider (``core/model_identity.resolve_role``):
    DeepSeek v4.1 flash and ``qwen3.7-text-embedding`` on Model Studio unless configured.
    The structured-output and reasoning settings (``QUOTEMEM_CHAT_*``) apply to chat and the
    judge; ``QUOTEMEM_EMBED_SEND_DIMENSIONS`` and ``QUOTEMEM_EMBED_SHORTEN`` to embeddings.

    Raises:
        QuoteMemError: ``provider_unavailable`` naming a missing key, or ``schema_invalid``
            naming a malformed variable. Values are never named.
    """
    chat = resolve_chat(environment, optional=optional_chat)
    embed = _role(environment, EMBED_ROLE_NAME)
    options = read_start({}, environment, only=_EMBED_OPTIONS)
    timeout = options.amount("embed_timeout_seconds")
    command: EmbeddingCommand | LocalModel | None = None
    if embed.provider == LOCAL_PROVIDER:
        command = LocalModel(timeout or _LOCAL_SECONDS, LocalFiles.from_environment(environment))
    elif given_value("embed_command", environment) is not None:
        command = EmbeddingCommand.from_environment(environment, embed.model,
                                                    timeout or _COMMAND_SECONDS)
    send_dimensions = options.on("embed_send_dimensions")
    if command and not send_dimensions:
        setting = ("QUOTEMEM_EMBED_COMMAND" if isinstance(command, EmbeddingCommand)
                   else "QUOTEMEM_EMBED_PROVIDER=local")
        raise QuoteMemError("schema_invalid", f"{setting} requires dimensions")
    embedding = EmbeddingEndpoint(
        base_url=embed.base_url, model=embed.model, command=command,
        api_key=(embed.api_key or "") if command or chat.managed else _keyed(embed),
        send_dimensions=send_dimensions, model_pattern=embed.pattern,
        shorten=options.on("embed_shorten"),
    )
    return chat, embedding


def resolve_chat(environment: Mapping[str, str], *, optional: bool = False) -> ChatEndpoint:
    """The chat endpoint alone. With ``optional``, one that lacks its key is returned too."""
    return _chat_endpoint(environment, _role(environment, "chat"), optional=optional)


def resolve_judge(environment: Mapping[str, str]) -> ChatEndpoint | None:
    """The judge's own endpoint, or None when it follows chat (no ``QUOTEMEM_JUDGE_*``
    variable is set).

    Raises:
        QuoteMemError: As ``resolve_endpoints``.
    """
    return _chat_endpoint(environment, resolve_role(environment, "judge")) if (
        judge_apart(environment)) else None


def judge_apart(environment: Mapping[str, str]) -> bool:
    """Whether the judge has a setting of its own; without one it follows chat."""
    return not host_managed(environment) and any(
        environment.get(name, "").strip() for name in VARIABLES["judge"].values())


def embeds_here(environment: Mapping[str, str]) -> bool:
    """Whether a program on this computer makes the vectors: the local model or a command."""
    return given_value("embed_command", environment) is not None or (
        start_value("embed_provider", environment) == LOCAL_PROVIDER)


def default_data_dir(environment: Mapping[str, str]) -> Path:
    """``QUOTEMEM_DATA_DIR``, else ``$XDG_DATA_HOME/quotemem``, else ~/.local/share/quotemem."""
    configured = start_value("data_dir", environment)
    if configured:
        return storage_path(Path(configured).expanduser())
    base = environment.get("XDG_DATA_HOME", "").strip()
    return storage_path((Path(base) if base else Path.home() / ".local" / "share") / "quotemem")


RESTORING: Final = "restoring"
"""A file in a data folder while ``quotemem cloud restore`` fills it; the last thing to go."""


def prepare_data_dir(data_dir: Path, *, restoring: bool = False, demo: bool = False) -> Path:
    """Create the private data directory and its workspace directory.

    Args:
        data_dir: The agent data directory; its parents are created as needed.
        restoring: For the restore itself, which may find its own mark (`RESTORING`).

    Returns:
        The private workspace directory inside it.

    Raises:
        QuoteMemError: ``workspace_unsafe`` (`WorkspaceUnsafe`) for a folder that cannot hold
            memories; one of QuoteMem's that other accounts may open is closed to them.
            ``cloud_restore_unfinished`` for a folder that a restore fills, or was filling when
            it was cut off.
    """
    from quotemem.agent.demo_control import check_folder

    check_folder(data_dir, demo=demo)
    data_dir = storage_path(data_dir.expanduser())
    workspace = data_dir / "workspace"
    try:
        data_dir.parent.mkdir(parents=True, exist_ok=True)
        ensure_private_directory(data_dir)
        ensure_private_directory(workspace)
    except OSError as error:
        # Win32 reports an overlong component as ERROR_INVALID_NAME on
        # verbatim paths, or PATH_NOT_FOUND if the component is a parent.
        code = getattr(error, "winerror", None)
        if code == 206 or (code in (3, 123) and any(
                len(part.encode("utf-16-le")) > 2 * 255 for part in data_dir.parts)):
            raise WorkspaceUnsafe(
                "path_too_long",
                "Windows refused the length of the data folder name. "
                "Choose a shorter path with --data-dir or QUOTEMEM_DATA_DIR and try again.",
            ) from error
        raise
    if not restoring and (data_dir / RESTORING).exists():
        raise QuoteMemError(
            "cloud_restore_unfinished",
            "A restore from the cloud copy into this folder is still running or was cut off. "
            "Let it end, run the same quotemem cloud restore again, or name another folder with "
            "--data-dir")
    return workspace


def _token_in(path: Path) -> str:
    """The token the private file ``path`` holds."""
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "r", encoding="ascii") as stream:
        token = TABLE["token"].read(stream.read())
    if token is None:
        raise QuoteMemError(
            "schema_invalid", f"The token in {path} is not {TABLE['token'].words}")
    return token


def load_token(data_dir: Path, environment: Mapping[str, str]) -> tuple[str, str]:
    """The HTTP bearer token and its source, creating one when none is configured.

    ``QUOTEMEM_TOKEN``, then ``QUOTEMEM_HTTP_AUTH_SECRET``, then ``<data-dir>/token``,
    which is generated (mode 0600) on first use.

    Returns:
        (token, source), the source being the variable name or ``file``.

    Raises:
        QuoteMemError: ``schema_invalid`` for a token that the setting does not take,
            ``workspace_locked`` when another process holds the store of a folder without one.
        OSError: When the file cannot be written; then there is none.
    """
    configured = given_value("token", environment)
    if configured is not None:
        return configured.value, configured.said
    path = data_dir / "token"
    if not (path.exists() or path.is_symlink()):
        # Under the store's lock: of two first starts at the same time one makes the token.
        with exclusive_owner(data_dir / "workspace"):
            if not (path.exists() or path.is_symlink()):
                replace_private(path, secrets.token_urlsafe(32).encode("ascii") + b"\n")
    return _token_in(path), "file"


def token_source(data_dir: Path, environment: Mapping[str, str]) -> str:
    """Where ``load_token`` would take the token from, without creating one.

    Returns:
        The variable name, ``file`` for an existing token file, or ``generate``
        when the first ``quotemem serve`` would create it.

    Raises:
        QuoteMemError: ``schema_invalid`` for a token that the setting does not take.
    """
    configured = given_value("token", environment)
    if configured is not None:
        return configured.said
    path = data_dir / "token"
    if not (path.exists() or path.is_symlink()):
        return "generate"
    _token_in(path)
    return "file"


TOKEN_HELP: Final = (
    "If this service uses a token from service.env, set QUOTEMEM_TOKEN in the command's "
    "environment or set QUOTEMEM_TOKEN_FILE to a private file holding only that token")


def read_token(data_dir: Path, environment: Mapping[str, str]) -> str:
    """The service token for a client command, without creating one.

    Raises:
        QuoteMemError: ``authentication_failed`` when none is configured or stored.
    """
    source = token_source(data_dir, environment)
    if source == "generate":
        from quotemem.agent.address import recorded_url

        if recorded_url(data_dir) is not None:
            raise QuoteMemError(
                "authentication_failed",
                f"The service recorded in {data_dir} has no token file there. {TOKEN_HELP}")
        raise QuoteMemError(
            "authentication_failed",
            f"No token is in {data_dir}: the memory service makes it when it first starts, so "
            "start it once (`quotemem start`, or `quotemem serve`). If yours keeps its data in "
            "another folder, name that folder with --data-dir (or set QUOTEMEM_DATA_DIR), or a "
            "file that holds its token with QUOTEMEM_TOKEN_FILE",
        )
    return load_token(data_dir, environment)[0]


def no_store(data_dir: Path) -> QuoteMemError:
    """``reference_missing`` for a data directory that holds no store, with what to do."""
    return QuoteMemError(
        "reference_missing",
        f"No QuoteMem store is in {data_dir}: the memory service makes it when it first "
        "starts, so start it once (`quotemem start`, or `quotemem serve`), or name the store's "
        "folder with --data-dir (or set QUOTEMEM_DATA_DIR)",
    )


def inspect_store(
    data_dir: Path, *, embedding_model: str, dimensions: Literal[1024, 2048] | None,
    add_mode: AddMode | None, review: ReviewMode | None = None,
) -> tuple[dict[str, object], Literal[1024, 2048]]:
    """Check an agent data directory as ``quotemem serve`` would open it.

    Nothing is created, bound or written: an absent directory, binding or
    workspace is reported as what the first serve would create. A folder that other
    accounts may open is closed to them, as the start does.

    Returns:
        (the report, the vector dimension the store has or would be created with).

    Raises:
        QuoteMemError: ``workspace_unsafe`` for a directory that cannot hold memories,
            ``workspace_binding_mismatch`` for a store bound to another embedding
            model, dimension, Add mode or review, ``schema_invalid`` for a malformed file
            or a review the Add mode cannot take.
    """
    data_dir = data_dir.expanduser()
    report: dict[str, object] = {"data_dir": str(data_dir)}
    if not (data_dir.exists() or data_dir.is_symlink()):
        report["state"] = "new"
        new = agent_provider_config(dimensions=dimensions or 1024, add_mode=add_mode,
                                    review=review)
        report.update(dimensions=new.embedding_dimensions, add_mode=new.add_mode,
                      review=new.review_mode)
        return report, new.embedding_dimensions
    validate_private_path(data_dir, directory=True)
    workspace = data_dir / "workspace"
    if workspace.exists() or workspace.is_symlink():
        validate_private_path(workspace, directory=True)
    config = store_provider_config(workspace, dimensions=dimensions, add_mode=add_mode,
                                   review=review)
    binding = read_binding(data_dir)
    if binding is not None:
        check_binding(binding, embedding_model=embedding_model,
                      dimensions=config.embedding_dimensions)
        report["binding"] = binding.model_dump()
    report["state"] = "existing" if stored_provider_config(workspace) is not None else "unopened"
    report.update(dimensions=config.embedding_dimensions,
                  add_mode=config.add_mode or DEFAULT_ADD_MODE, review=config.review_mode)
    return report, config.embedding_dimensions


class AgentBindingV1(StrictModel):
    """``agent.json``: what an agent store is bound to; nothing secret.

    Attributes:
        format_version: This file's format.
        job_id: The store's fixed job identity.
        embedding_model: The wire model whose vectors the store holds.
        embedding_dimensions: The stored vector dimension.
        chat_model: The chat model of the latest start, recorded and not enforced.
        created_at_ms: When the store was bound.
        updated_at_ms: The latest start that changed this file.
    """

    format_version: Literal[1] = 1
    job_id: str = AGENT_JOB_ID
    embedding_model: str
    embedding_dimensions: Literal[1024, 2048]
    chat_model: str
    created_at_ms: int
    updated_at_ms: int


def _write_binding(path: Path, binding: AgentBindingV1) -> None:
    replace_private(path, (binding.model_dump_json(indent=2) + "\n").encode("utf-8"))


def read_binding(data_dir: Path) -> AgentBindingV1 | None:
    """``agent.json``, or None when the store is not bound yet; never writes.

    Raises:
        QuoteMemError: ``schema_invalid`` for a malformed file.
    """
    path = data_dir / "agent.json"
    if not (path.exists() or path.is_symlink()):
        return None
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        raw = stream.read()
    try:
        return AgentBindingV1.model_validate_json(raw)
    except ValidationError:
        raise QuoteMemError("schema_invalid", "agent.json is not a valid agent binding") from None


def check_binding(
    binding: AgentBindingV1, *, embedding_model: str, dimensions: Literal[1024, 2048],
) -> None:
    """Refuse an embedding model or dimension other than the store's.

    Raises:
        QuoteMemError: ``workspace_binding_mismatch`` naming the fix.
    """
    if binding.embedding_model != embedding_model:
        raise QuoteMemError(
            "workspace_binding_mismatch",
            "This store holds vectors of another embedding model; set QUOTEMEM_EMBED_MODEL "
            "back to the model named in agent.json, or use a new --data-dir",
        )
    if binding.embedding_dimensions != dimensions:
        raise QuoteMemError("workspace_binding_mismatch", "The store's embedding dimension differs")


def bind_store(
    data_dir: Path, *, embedding_model: str, dimensions: Literal[1024, 2048],
    chat_model: str, clock_ms: int | None = None,
) -> AgentBindingV1:
    """Create or check ``agent.json``.

    Returns:
        The binding as now stored.

    Raises:
        QuoteMemError: ``workspace_binding_mismatch`` when the store holds vectors of
            another embedding model or dimension; ``schema_invalid`` for a
            malformed file.
    """
    now = now_ms() if clock_ms is None else clock_ms
    path = data_dir / "agent.json"
    binding = read_binding(data_dir)
    if binding is None:
        binding = AgentBindingV1(
            embedding_model=embedding_model, embedding_dimensions=dimensions,
            chat_model=chat_model, created_at_ms=now, updated_at_ms=now,
        )
        _write_binding(path, binding)
        return binding
    check_binding(binding, embedding_model=embedding_model, dimensions=dimensions)
    if binding.chat_model != chat_model:
        binding = binding.model_copy(update={"chat_model": chat_model, "updated_at_ms": now})
        _write_binding(path, binding)
    return binding


def _stored(workspace: Path) -> WorkspaceConfiguration | None:
    path = workspace / "workspace.json"
    if not (path.exists() or path.is_symlink()):
        return None
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        return WorkspaceConfiguration.model_validate_json(stream.read())


def stored_identity(workspace: Path) -> str | None:
    """What tells the store of ``workspace`` from every other one, else None when new. A copy of
    the folder has the same."""
    configuration = _stored(workspace)
    return None if configuration is None else configuration.db_uuid


def stored_provider_config(workspace: Path) -> ProviderConfig | None:
    """The provider configuration of an existing agent workspace, else None when new.

    Raises:
        QuoteMemError: ``workspace_binding_mismatch`` when the workspace was not made by
            the agent profile.
    """
    configuration = _stored(workspace)
    if configuration is None:
        return None
    stored = configuration.providers
    if not stored.agent_routed:
        raise QuoteMemError(
            "workspace_binding_mismatch", "This workspace was not created by the agent profile",
        )
    return stored


def agent_provider_config(
    *, dimensions: Literal[1024, 2048] = 1024, add_mode: AddMode | None = None,
    review: ReviewMode | None = None,
) -> ProviderConfig:
    """The provider configuration a new agent workspace is created with.

    The bench profile's storage pipeline, with endpoints that only the agent
    routing clients resolve. None selects ``AGENT_ADD_MODE``, stored explicitly, and
    the ``standard`` review, which is stored as None.

    Raises:
        QuoteMemError: ``schema_invalid`` for a review other than the one the ``full`` or
            ``lean-local`` Add mode carries out.
    """
    mode = add_mode or AGENT_ADD_MODE
    config = ProviderConfig(
        profile="bench", embedding_dimensions=dimensions,
        openai_base_url=CANONICAL_CHAT_BASE_URL,
        model_studio_base_url=CANONICAL_EMBEDDING_BASE_URL, add_mode=mode,
        review=review if mode == "agent" else None,
    )
    if review is not None and review != config.review_mode:
        raise QuoteMemError(
            "schema_invalid",
            f"The {mode} Add mode always reviews {config.review_mode}; --review and "
            "QUOTEMEM_REVIEW choose the review of the agent Add mode",
        )
    return config


def store_provider_config(
    workspace: Path, *, dimensions: Literal[1024, 2048] | None, add_mode: AddMode | None,
    review: ReviewMode | None = None,
) -> ProviderConfig:
    """The configuration to open ``workspace`` with: its own when it exists.

    The review is fixed when the store is created: its extraction policy is released
    once, and a reopen under another one would be refused by the bootstrap. A store
    moves to another review by ``quotemem rebuild --review`` into a new data directory.

    Args:
        workspace: The agent workspace directory.
        dimensions: A requested dimension; None takes the store's (1024 when new).
        add_mode: A requested Add mode; None takes the store's (``AGENT_ADD_MODE`` when
            new; ``DEFAULT_ADD_MODE`` for an existing store that stored none).
        review: A requested review; None takes the store's (``standard`` when new).

    Raises:
        QuoteMemError: ``workspace_binding_mismatch`` when a request differs from an
            existing store; ``schema_invalid`` for a review a new store's Add mode
            cannot take.
    """
    stored = stored_provider_config(workspace)
    if stored is None:
        return agent_provider_config(dimensions=dimensions or 1024, add_mode=add_mode,
                                     review=review)
    if dimensions is not None and dimensions != stored.embedding_dimensions:
        raise QuoteMemError("workspace_binding_mismatch", "The store's embedding dimension differs")
    if add_mode is not None and add_mode != (stored.add_mode or DEFAULT_ADD_MODE):
        raise QuoteMemError("workspace_binding_mismatch",
                            "The store was created with another Add mode")
    if review is not None and review != stored.review_mode:
        raise QuoteMemError(
            "workspace_binding_mismatch",
            f"This store was created with review {stored.review_mode}, which is fixed for "
            f"the store; unset QUOTEMEM_REVIEW and --review (or set {stored.review_mode}) "
            f"to keep it. To switch, rebuild it with this release: "
            f"`quotemem rebuild --from <this data dir> --to "
            f"<new data dir> --review {review}"
            f"{'' if stored.add_mode == AGENT_ADD_MODE else f' --add-mode {AGENT_ADD_MODE}'}`",
        )
    return stored
