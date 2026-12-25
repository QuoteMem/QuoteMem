"""Model and provider settings: presets, models and providers, resolved per role.

QuoteMem calls models in three roles, each named by a preset: ``chat`` (extraction, labels,
forget and Search calls), ``judge`` (the Add review's memory judge; it follows ``chat``
unless set) and ``embed`` (embeddings). A preset names a model of the catalog
(``MODELS``) and a provider (``PROVIDERS``); the model gives the name sent to that provider
and the names its replies may report. Settings come from variables, per role
``QUOTEMEM_<ROLE>_{PROVIDER,MODEL,BASE_URL,API_KEY,MODEL_PATTERN}``:

- ``PROVIDER``: ``dashscope`` (Alibaba Cloud Model Studio, the default) or ``custom``, any
  OpenAI-compatible service, which needs its ``BASE_URL`` and a concrete ``MODEL`` (nothing
  is guessed); a judge or embed role that names neither provider nor base URL is served
  where chat is when chat names one;
- ``MODEL``: a catalog name or alias, or the provider's own model name;
- ``BASE_URL``: overrides the provider's URL (``DASHSCOPE_BASE_URL`` sets the provider's);
- ``API_KEY``: else the provider's key variable (``DASHSCOPE_API_KEY``), else the chat key. A
  server on this computer gets the provider's key only when a setting names that provider,
  and the chat key only when chat is on this computer too;
- ``MODEL_PATTERN``: a full-match pattern for reported model names, else the catalog's, else
  the name and the name with a date suffix.

The defaults are DeepSeek v4.1 flash for chat and the judge and ``qwen3.7-text-embedding``
for embeddings, both on Model Studio. ``ResolvedRole.describe`` shows the resolved settings
with the key redacted.

The frozen extraction pipelines bind a logical chat model, ``PIPELINE_CHAT_MODEL``: it names
the pipelines' chat role in every stored binding and binding digest. A call names the
resolved model of its role instead (``ChatModelProfile``), a reply is admitted only when it
reports that model (``admits_model``), and each stored reply keeps the model it reported as
its ``resolved_model``. The configured model is part of no binding, so changing it applies
to the next call and never makes a store's work unreadable.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal
from urllib.parse import urlsplit

from quotemem.core.errors import QuoteMemError

type Role = Literal["chat", "judge", "embed"]
type ProviderName = Literal["dashscope", "custom"]
type ChatRole = Literal["chat", "judge"]

ROLES: Final[tuple[Role, ...]] = ("chat", "judge", "embed")
PIPELINE_CHAT_MODEL: Final = "deepseek-v4.1-flash"
"""The logical chat model of the v50 extraction pipelines, frozen in every stored binding.

Its value is the name of the model the pipelines were released with; it identifies the
binding only. A call names its role's resolved model, by default the same name."""
DEFAULT_PROVIDER_BASE_URL: Final = "https://dashscope.aliyuncs.com/compatible-mode/v1"
"""The OpenAI-compatible endpoint of Alibaba Cloud Model Studio (DashScope)."""
DEFAULT_CHAT_MODEL: Final = PIPELINE_CHAT_MODEL
"""The chat and judge model used when none is configured."""
DEFAULT_EMBEDDING_MODEL: Final = "qwen3.7-text-embedding"
"""The embedding model used when none is configured."""
DEFAULT_CHAT_PATTERN: Final = re.compile(
    r"deepseek-v4\.1-flash(?:-1017)?|deepseek-v4-1-flash-[0-9]{6}",
)
"""The names the default chat model's replies report: its name, its dated name, and the
gateway's dashed dated snapshots (``deepseek-v4-1-flash-261017``). The provider upgrades the
snapshot behind the name, so pinning one would turn each upgrade into an outage."""
MAX_MODEL_NAME: Final = 200
"""The longest model name accepted."""
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})

_DATE_SUFFIX = re.compile(r"-(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{4,8})")


@dataclass(frozen=True)
class ProviderSpec:
    """One provider: where its models are served and which variables configure it.

    Attributes:
        name: The provider's settings name.
        description: What it is, for the console and ``quotemem check``.
        base_url: The service root; None for ``custom``, which needs one configured.
        api_key_variable: The variable holding its key; None for ``custom``.
        base_url_variable: The variable overriding its URL; None for ``custom``.
    """

    name: ProviderName
    description: str
    base_url: str | None
    api_key_variable: str | None
    base_url_variable: str | None


@dataclass(frozen=True)
class ModelSpec:
    """One catalog model.

    Attributes:
        key: The canonical name.
        kind: ``chat`` (chat and judge roles) or ``embed``.
        aliases: Other names that select it.
        identifiers: The name sent to each provider that serves it.
        reply_pattern: The names its replies may report; None admits the sent name and the
            sent name with a date suffix.
    """

    key: str
    kind: Literal["chat", "embed"]
    aliases: tuple[str, ...] = ()
    identifiers: Mapping[ProviderName, str] = field(default_factory=dict[ProviderName, str])
    reply_pattern: re.Pattern[str] | None = None


@dataclass(frozen=True)
class PresetSpec:
    """One role's default: a catalog model on a provider, or another preset's choice.

    Attributes:
        role: The role it configures.
        description: What the role does.
        model: The catalog model, or None to follow ``follows``.
        provider: The provider, or None to follow ``follows``.
        follows: The preset whose resolved settings this one takes when it sets nothing.
    """

    role: Role
    description: str
    model: str | None
    provider: ProviderName | None
    follows: Role | None = None


PROVIDERS: Final[Mapping[ProviderName, ProviderSpec]] = MappingProxyType({
    "dashscope": ProviderSpec(
        "dashscope", "Alibaba Cloud Model Studio (DashScope), OpenAI-compatible mode",
        DEFAULT_PROVIDER_BASE_URL, "DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL",
    ),
    "custom": ProviderSpec(
        "custom", "Any OpenAI-compatible service; set its base URL and model", None, None, None,
    ),
})
MODELS: Final[Mapping[str, ModelSpec]] = MappingProxyType({
    DEFAULT_CHAT_MODEL: ModelSpec(
        DEFAULT_CHAT_MODEL, "chat", aliases=("ds-flash",),
        identifiers={"dashscope": DEFAULT_CHAT_MODEL}, reply_pattern=DEFAULT_CHAT_PATTERN,
    ),
    "qwen3.7-flash": ModelSpec("qwen3.7-flash", "chat", identifiers={"dashscope": "qwen3.7-flash"}),
    "qwen3.7-plus": ModelSpec("qwen3.7-plus", "chat", aliases=("qwen-plus",),
                              identifiers={"dashscope": "qwen3.7-plus"}),
    DEFAULT_EMBEDDING_MODEL: ModelSpec(
        DEFAULT_EMBEDDING_MODEL, "embed", identifiers={"dashscope": DEFAULT_EMBEDDING_MODEL},
    ),
})
"""The models QuoteMem knows by name; any other name is sent to the provider as given."""
PRESETS: Final[Mapping[Role, PresetSpec]] = MappingProxyType({
    "chat": PresetSpec("chat", "Extraction, labels, forget and Search calls",
                       DEFAULT_CHAT_MODEL, "dashscope"),
    "judge": PresetSpec("judge", "The memory judge of an Add's review", None, None,
                        follows="chat"),
    "embed": PresetSpec("embed", "Embeddings of memories and queries",
                        DEFAULT_EMBEDDING_MODEL, "dashscope"),
})
VARIABLES: Final[Mapping[Role, Mapping[str, str]]] = MappingProxyType({
    "chat": MappingProxyType({
        "PROVIDER": "QUOTEMEM_CHAT_PROVIDER", "MODEL": "QUOTEMEM_CHAT_MODEL",
        "BASE_URL": "QUOTEMEM_CHAT_BASE_URL", "API_KEY": "QUOTEMEM_CHAT_API_KEY",
        "MODEL_PATTERN": "QUOTEMEM_CHAT_MODEL_PATTERN",
    }),
    "judge": MappingProxyType({
        "PROVIDER": "QUOTEMEM_JUDGE_PROVIDER", "MODEL": "QUOTEMEM_JUDGE_MODEL",
        "BASE_URL": "QUOTEMEM_JUDGE_BASE_URL", "API_KEY": "QUOTEMEM_JUDGE_API_KEY",
        "MODEL_PATTERN": "QUOTEMEM_JUDGE_MODEL_PATTERN",
    }),
    "embed": MappingProxyType({
        "PROVIDER": "QUOTEMEM_EMBED_PROVIDER", "MODEL": "QUOTEMEM_EMBED_MODEL",
        "BASE_URL": "QUOTEMEM_EMBED_BASE_URL", "API_KEY": "QUOTEMEM_EMBED_API_KEY",
        "MODEL_PATTERN": "QUOTEMEM_EMBED_MODEL_PATTERN",
    }),
})
"""Each role's setting variables."""


def variable(role: Role, setting: str) -> str:
    """The variable of one role's setting: ``QUOTEMEM_<ROLE>_<SETTING>``."""
    return VARIABLES[role][setting]


def admits_model(configured: str, pattern: re.Pattern[str] | None, reported: object) -> bool:
    """Whether a reply's ``model`` is the configured model.

    Args:
        configured: The configured wire model name.
        pattern: A configured full-match pattern, which replaces the default rule.
        reported: The reply's ``model`` value.

    Returns:
        With a pattern, whether it fully matches. Otherwise whether the reply names
        the configured model exactly, or followed by one date-like suffix
        (``-2024-07-18``, ``-0613``, ``-261017``), as OpenAI-compatible services
        report dated snapshots.
    """
    if not isinstance(reported, str) or not reported:
        return False
    if pattern is not None:
        return pattern.fullmatch(reported) is not None
    if reported == configured:
        return True
    return reported.startswith(configured) and (
        _DATE_SUFFIX.fullmatch(reported[len(configured):]) is not None
    )


def model_name(value: str, name: str) -> str:
    """Validate one model name.

    Args:
        value: The configured name.
        name: The variable or field that supplied it, named in a refusal.

    Returns:
        The name without surrounding blanks.

    Raises:
        QuoteMemError: ``schema_invalid`` unless it is 1 to ``MAX_MODEL_NAME`` visible ASCII
            characters.
    """
    text = value.strip()
    if not 0 < len(text) <= MAX_MODEL_NAME or not all(0x21 <= ord(c) <= 0x7E for c in text):
        raise QuoteMemError("schema_invalid", f"{name} must be a model name")
    return text


def provider_key(value: str, name: str) -> str:
    """Validate one key, which goes out in the header of every request.

    Args:
        value: The configured key.
        name: The variable or field that supplied it, named in a refusal.

    Returns:
        The key without surrounding blanks.

    Raises:
        QuoteMemError: ``schema_invalid`` unless it is visible ASCII characters without blanks.
    """
    text = value.strip()
    if not text or not all(0x21 <= ord(c) <= 0x7E for c in text):
        raise QuoteMemError("schema_invalid", f"{name} must be visible ASCII")
    return text


def model_pattern(value: str, name: str) -> re.Pattern[str] | None:
    """Compile a configured reply-model pattern; a blank value is None.

    Raises:
        QuoteMemError: ``schema_invalid`` naming ``name`` for an invalid pattern.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return re.compile(text)
    except re.error:
        raise QuoteMemError("schema_invalid", f"{name} is not a valid regular expression") from None


def endpoint_url(value: str, name: str) -> str:
    """Validate one provider service root.

    Args:
        value: The configured URL.
        name: The variable or field that supplied it, named in a refusal.

    Returns:
        The URL without its trailing slash.

    Raises:
        QuoteMemError: ``schema_invalid`` unless it is ``https``, or ``http`` to a loopback
            host, with no credentials, query or fragment.
    """
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme not in {"https", "http"} or not parsed.hostname
        or parsed.username or parsed.password or parsed.query or parsed.fragment
        or (parsed.scheme == "http" and parsed.hostname not in LOOPBACK_HOSTS)
    ):
        raise QuoteMemError(
            "schema_invalid",
            f"{name} must be an https URL (or http on loopback) without credentials",
        )
    return value.strip().rstrip("/")


def provider_kind(base_url: str) -> ProviderName | Literal["local"]:
    """Whose service a root is: one on this computer, a listed provider's, or any other."""
    if on_this_computer(base_url):
        return "local"
    for name, spec in PROVIDERS.items():
        if spec.base_url == base_url:
            return name
    return "custom"


def on_this_computer(base_url: str) -> bool:
    """Whether a service root is a program or a loopback address here."""
    address = urlsplit(base_url)
    return address.scheme not in {"https", "http"} or address.hostname in LOOPBACK_HOSTS


def catalog_model(name: str) -> ModelSpec | None:
    """The catalog model a name or alias selects, else None."""
    found = MODELS.get(name)
    if found is not None:
        return found
    return next((spec for spec in MODELS.values() if name in spec.aliases), None)


@dataclass(frozen=True)
class ResolvedRole:
    """One role's resolved settings.

    Attributes:
        role: The role.
        provider: The provider's settings name.
        model: The model name sent on the wire.
        base_url: The service root.
        api_key: The key, or None when none is configured; never represented.
        pattern: The reply-model pattern; None admits the name and a dated name.
        catalog: The catalog model's canonical name, or None for a name the catalog does
            not know.
        sources: Which variable set each setting, or ``default``.
    """

    role: Role
    provider: ProviderName | Literal["local"]
    model: str
    base_url: str
    api_key: str | None = field(repr=False)
    pattern: re.Pattern[str] | None
    catalog: str | None
    sources: Mapping[str, str]

    def admits(self, reported: object) -> bool:
        """Whether a reply reporting ``reported`` comes from this model."""
        return admits_model(self.model, self.pattern, reported)

    @property
    def keyless(self) -> bool:
        """Whether this role runs on this computer and has no key, which it may do without."""
        return on_this_computer(self.base_url) and not self.api_key

    def describe(self) -> dict[str, object]:
        """A JSON-ready view with the key redacted."""
        key = "set" if self.api_key else "not_needed" if self.keyless else "missing"
        return {
            "provider": self.provider, "model": self.model, "catalog_model": self.catalog,
            "base_url": self.base_url, "api_key": key,
            "model_pattern": None if self.pattern is None else self.pattern.pattern,
            "sources": dict(self.sources),
        }


def _read(environment: Mapping[str, str], role: Role, setting: str) -> tuple[str, str] | None:
    """A role's setting and the variable it came from, or None when it is unset."""
    name = variable(role, setting)
    value = environment.get(name, "").strip()
    return (name, value) if value else None


def resolve_role(environment: Mapping[str, str], role: Role) -> ResolvedRole:
    """Resolve one role's settings from ``environment``, without network access.

    A role that sets none of provider, model and base URL takes the preset it follows
    whole (the judge follows chat); its key still comes from its own variable first.

    Raises:
        QuoteMemError: ``schema_invalid`` naming a malformed variable, an unknown provider,
            a ``custom`` provider without its base URL or model, or a catalog model of the
            other kind.
    """
    preset = PRESETS[role]
    own = {setting: _read(environment, role, setting)
           for setting in ("PROVIDER", "MODEL", "BASE_URL", "MODEL_PATTERN")}
    if preset.follows is not None and not any(
        own[setting] for setting in ("PROVIDER", "MODEL", "BASE_URL")
    ):
        followed = resolve_role(environment, preset.follows)
        key = _read(environment, role, "API_KEY")
        return ResolvedRole(
            role=role, provider=followed.provider, model=followed.model,
            base_url=followed.base_url,
            api_key=followed.api_key if key is None else key[1],
            pattern=followed.pattern if own["MODEL_PATTERN"] is None else model_pattern(
                own["MODEL_PATTERN"][1], own["MODEL_PATTERN"][0]),
            catalog=followed.catalog,
            sources={**followed.sources, **({"api_key": key[0]} if key else {})},
        )
    base = PRESETS[preset.follows] if preset.follows is not None else preset
    sources: dict[str, str] = {}
    chosen = own["PROVIDER"]
    url = own["BASE_URL"]
    if role != "chat" and chosen is None and url is None and any(
        _read(environment, "chat", setting) for setting in ("PROVIDER", "BASE_URL")
    ):
        # A role that names no provider of its own is served where chat is.
        chat = resolve_role(environment, "chat")
        provider_name: str = chat.provider
        url = (chat.sources["base_url"], chat.base_url)
        sources["provider"] = chat.sources["provider"]
    elif chosen is None:
        provider_name = base.provider or "dashscope"
        sources["provider"] = "default"
    else:
        provider_name = chosen[1].lower()
        sources["provider"] = chosen[0]
    if provider_name not in PROVIDERS:
        raise QuoteMemError("schema_invalid",
                            f"{variable(role, 'PROVIDER')} is one of {', '.join(PROVIDERS)}")
    provider = PROVIDERS[provider_name]  # pyright: ignore[reportArgumentType]
    if url is not None:
        base_url = endpoint_url(url[1], url[0])
        sources["base_url"] = url[0]
    elif provider.base_url is None:
        raise QuoteMemError("schema_invalid",
                            f"The custom provider needs {variable(role, 'BASE_URL')}")
    else:
        override = environment.get(provider.base_url_variable or "", "").strip()
        base_url = endpoint_url(override, provider.base_url_variable or "") if override else (
            provider.base_url)
        sources["base_url"] = (provider.base_url_variable or "default") if override else "default"
    named = own["MODEL"]
    if named is None:
        if provider.name == "custom":
            raise QuoteMemError("schema_invalid",
                                f"The custom provider needs {variable(role, 'MODEL')}")
        requested = base.model or DEFAULT_CHAT_MODEL
        sources["model"] = "default"
    else:
        requested = model_name(named[1], named[0])
        sources["model"] = named[0]
    spec = None if provider.name == "custom" else catalog_model(requested)
    kind = "embed" if role == "embed" else "chat"
    if spec is not None and spec.kind != kind:
        raise QuoteMemError("schema_invalid",
                            f"{variable(role, 'MODEL')} names a model of another kind")
    wire = requested if spec is None else spec.identifiers.get(provider.name, requested)
    pattern_set = own["MODEL_PATTERN"]
    if pattern_set is not None:
        pattern = model_pattern(pattern_set[1], pattern_set[0])
    elif spec is not None:
        pattern = spec.reply_pattern
    else:
        pattern = DEFAULT_CHAT_PATTERN if DEFAULT_CHAT_PATTERN.fullmatch(wire) else None
    key = _read(environment, role, "API_KEY")
    here = on_this_computer(base_url)
    named = sources["provider"] != "default" or sources["base_url"] == provider.base_url_variable
    if key is None and provider.api_key_variable and (named or not here):
        value = environment.get(provider.api_key_variable, "").strip()
        key = (provider.api_key_variable, value) if value else None
    if key is None and role != "chat" and (
        not here or on_this_computer(resolve_role(environment, "chat").base_url)
    ):
        key = _read(environment, "chat", "API_KEY")
    if key is not None:
        sources["api_key"] = key[0]
    return ResolvedRole(
        role=role, provider=provider.name, model=wire, base_url=base_url,
        api_key=None if key is None else key[1], pattern=pattern,
        catalog=None if spec is None else spec.key, sources=sources,
    )


PROFILE_EXTENSION: Final = "quotemem_model"
"""The request extension with the `ChatModelProfile` a chat call reads its replies by. It never
leaves the process."""


@dataclass(frozen=True)
class ChatModelProfile:
    """The model a chat or judge call names and its reply must report.

    Attributes:
        model: The model name sent on the wire.
        pattern: A full-match pattern for reported model names; None admits the name and
            the name with a date suffix (``admits_model``).
    """

    model: str = DEFAULT_CHAT_MODEL
    pattern: re.Pattern[str] | None = DEFAULT_CHAT_PATTERN

    def admits(self, reported: object) -> bool:
        """Whether a reply reporting ``reported`` comes from this model."""
        return admits_model(self.model, self.pattern, reported)

    @classmethod
    def from_environment(
        cls, environment: Mapping[str, str], role: ChatRole = "chat",
    ) -> ChatModelProfile:
        """The profile of ``role`` as ``resolve_role`` resolves it.

        Raises:
            QuoteMemError: ``schema_invalid`` naming a malformed setting.
        """
        resolved = resolve_role(environment, role)
        return cls(model=resolved.model, pattern=resolved.pattern)
