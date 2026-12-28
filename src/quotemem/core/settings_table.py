"""The table of QuoteMem's settings (`TABLE`) and the one parser of what a start says of them.

A start says a value on the command line, in an environment variable, or in the settings file
of the plugins, ``~/.quotemem/service.env``: the program that starts the service passes the
lines of that file on as variables and says in `FILE_VARIABLE` which ones they are.
`read_start` reads all of them before anything is written:

- a flag counts before a variable, and the first variable of a setting that is set counts. A
  blank variable is not set; a blank flag is a value, and no setting has it: the command line
  that means a folder or a protection and names none (``--data-dir "$DIR"``) must not start
  with another one;
- a value a setting does not have refuses the start, and the message names the setting, what
  it takes and where it stands, never the value. For the two settings of the icon, which touch
  no memory, key or access, the default counts and a note says so;
- a note names each variable that begins with ``QUOTEMEM_`` and is no setting, each line of the
  file that is no ``NAME=value``, and each value that means something else than it did in an
  earlier release (`Setting.turned`).

A value is kept as text in one spelling: `Setting.values` says which words, numbers or texts it
takes. `start_value` reads one setting where no start was read.

The provider, address, key and price of each model are parts of one setting, `MODELS`
(`Setting.part_of`): a start gives them by their own variables, and `read_start` also puts them
together as the one value that is chosen, kept and replaced as a whole. The embedding model
itself is no part: the stored vectors belong to it, so it is fixed with the folder.

`OTHERS` are the names that the plugins, the benchmark service and the libraries read, and
`INTERNAL` those our programs hand each other. ``python -m quotemem.core.settings --table``
writes the table of ``docs/configuration.md`` (`documented`).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal, Protocol, cast

from quotemem.core.errors import SettingsRefused
from quotemem.core.model_identity import endpoint_url, model_name, model_pattern, provider_key
from quotemem.core.ports import BLOCKED_PORTS
from quotemem.core.request_budget import DEFAULT_REQUEST_TIMEOUT_SECONDS

type Pairs = tuple[tuple[str, str], ...]
type Conditions = Pairs | Callable[[str], Pairs]
"""Other settings that affect a choice, possibly depending on the value chosen."""

type Kind = Literal["switch", "start", "folder"]
type Earlier = Literal["later", "waiting", "shown", "none"]
type Acts = Literal["now", "next_call", "next_message", "next_start", "new_folder"]
type Group = Literal["person", "operator", "experiment", "host"]
type Reader = Literal["client", "bench", "system"]

PRIVACY_DATA: Final = "privacy_data"
MODELS: Final = "models"
LOCK_SETTINGS: Final = "lock_settings"
UNATTENDED: Final = "unattended"
KEEP: Final = "keep"
ON: Final = "on"
OFF: Final = "off"
PRIVACY_FILE: Final = "kept-secrets.json"
"""Remembers the privacy-data switch, and that the folder has kept privacy data."""
SETTINGS_FILE: Final = "settings.json"
"""Remembers what a person chose of every other switch. A copy to the cloud leaves it out."""
PREFIX: Final = "QUOTEMEM_"
FILE_VARIABLE: Final = "QUOTEMEM_SETTINGS_FILE"
"""How the plugins' settings file reaches a service (``integrations/core/autostart.mjs``): a JSON
object with its ``path``, the ``names`` of the variables that come from it, and the numbers of
the lines that are no ``NAME=value`` (``unread``)."""


# What a setting takes -------------------------------------------------------------------
class Values(Protocol):
    """What a setting takes: `read` gives the one spelling of a text it accepts, else None,
    ``said`` says it in words, and ``words`` are the values, when they can be listed."""

    @property
    def said(self) -> str: ...

    @property
    def words(self) -> tuple[str, ...]: ...

    def read(self, text: str) -> str | None: ...


def _listed(words: Collection[str], before_last: str = " or ") -> str:
    *first, last = words
    return f"{', '.join(first)}{before_last}{last}" if first else last


@dataclass(frozen=True)
class Words:
    """One of a few words, each with the other words for it, in any letter case. ``tagged``:
    a longer word that begins with one names it, as ``zh-CN`` does ``zh``."""

    named: Mapping[str, tuple[str, ...]]
    tagged: bool = False

    @property
    def said(self) -> str:
        return _listed(self.named)

    @property
    def words(self) -> tuple[str, ...]:
        return tuple(self.named)

    def read(self, text: str) -> str | None:
        word = text.strip().lower()
        return next((value for value, others in self.named.items() if word == value
                     or word in others or self.tagged and word.startswith(value)), None)


@dataclass(frozen=True)
class Number:
    """A number from ``low`` (or, with ``above``, over it) to ``high``, and with ``none`` that
    word for no number at all."""

    low: float
    high: float | None = None
    whole: bool = False
    above: bool = False
    none: str = ""

    @property
    def words(self) -> tuple[str, ...]:
        return ()

    @property
    def said(self) -> str:
        what = "a whole number" if self.whole else "a number"
        if self.above:
            return f"{what} above {self.low:g}" + (
                "" if self.high is None else f", at most {self.high:g}")
        return (f"{what} of {self.low:g} or more" if self.high is None else (
            f"{what} from {self.low:g} to {self.high:g}")) + (
                f", or {self.none}" if self.none else "")

    def read(self, text: str) -> str | None:
        if self.none and text.strip().lower() == self.none:
            return self.none
        try:
            number = float(text)
        except ValueError:
            return None
        if not math.isfinite(number) or number < self.low or self.above and number == self.low or (
                self.high is not None and number > self.high):
            return None
        if self.whole:
            try:
                exact = Decimal(text)
            except InvalidOperation:
                return None
            return str(int(exact)) if exact == exact.to_integral_value() else None
        return str(int(number)) if number.is_integer() else repr(number)


class _Port(Number):
    def read(self, text: str) -> str | None:
        value = super().read(text)
        return None if value is None or int(value) in BLOCKED_PORTS else value


@dataclass(frozen=True)
class Text:
    """A text that is not blank: an address, a path, a name. ``check`` raises for one that cannot
    be used, and ``exact`` keeps the blanks around it."""

    said: str
    check: Callable[[str], object] = str
    exact: bool = False

    @property
    def words(self) -> tuple[str, ...]:
        return ()

    def read(self, text: str) -> str | None:
        bare = text.strip()
        try:
            self.check(bare)
        except ValueError:
            return None
        return (text if self.exact else bare) if bare else None


@dataclass(frozen=True)
class Whole:
    """The settings that are ``part_of`` one, as the JSON object of those that have a value."""

    of: str
    said: str = "an object of its parts, each a text"

    @property
    def words(self) -> tuple[str, ...]:
        return ()

    def read(self, text: str) -> str | None:
        try:
            held: object = json.loads(text)
        except ValueError:
            return None
        if not isinstance(held, dict):
            return None
        parts: dict[str, str] = {}
        for name, value in cast(dict[str, object], held).items():
            setting = TABLE.get(name)
            if setting is None or setting.part_of != self.of or not isinstance(value, str) or (
                    read := setting.read(value)) is None:
                return None
            parts[name] = read
        return joined(parts)


def joined(parts: Mapping[str, str]) -> str:
    """The one spelling of a value made of ``parts``."""
    return json.dumps(parts, sort_keys=True)


def parts_of(value: str) -> dict[str, str]:
    """The parts of a value of `MODELS`; none for the empty one."""
    return cast(dict[str, str], json.loads(value)) if value else {}


def _in_utf8(text: str) -> bool:
    """Whether the bytes ``text`` was read from were UTF-8. In place of others the plugins put
    U+FFFD, and Python's reader of the environment half of a surrogate pair."""
    try:
        return "\ufffd" not in text.encode().decode()
    except UnicodeEncodeError:
        return False


def _words(*words: str) -> Words:
    return Words({word: () for word in words})


MIN_TOKEN_LENGTH: Final = 24
"""The characters of a service token at least: every program of the computer can try one."""


def _service_token(text: str) -> None:
    if len(provider_key(text, PREFIX)) < MIN_TOKEN_LENGTH:
        raise ValueError("too short")


SWITCH: Final = Words({ON: ("1", "true", "yes"), OFF: ("0", "false", "no")})
NO_CAP: Final = "none"
"""The value of a cap that is lifted, also where the start gives one."""
_ADDRESS: Final = Text("an https URL (or http on this computer) without credentials",
                       lambda text: endpoint_url(text, PREFIX))
_MODEL: Final = Text("a model name", lambda text: model_name(text, PREFIX))
_PATTERN: Final = Text("a regular expression", lambda text: model_pattern(text, PREFIX))
_KEY: Final = Text("a key of visible ASCII characters without blanks",
                   lambda text: provider_key(text, PREFIX))
_TOKEN: Final = Text(f"a random text of at least {MIN_TOKEN_LENGTH} visible ASCII characters "
                     "without blanks", _service_token)
_REQUEST_SECONDS: Final = Number(0, DEFAULT_REQUEST_TIMEOUT_SECONDS, above=True)


# The table ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Turned:
    """Words that an earlier release read as the opposite, and what the start says of them."""

    words: tuple[str, ...]
    note: str


@dataclass(frozen=True, kw_only=True)
class Setting:
    """One entry of the table.

    Attributes:
        name: Its name in the file, the route, the status, the page's text keys and the docs.
        label: Its name in a line for a person.
        doc: One sentence for the docs and the command line.
        values: What it takes.
        default: The value nothing else names; empty when there is none.
        otherwise: What counts when there is no default, for the docs.
        variables: Its environment variables; the first that is set counts.
        flag: Its command line flag, which counts before a variable; empty without one.
        kind: ``switch``, ``start`` or ``folder`` (`core.settings`).
        earlier: What a change does to what is there: ``later`` only to what comes after,
            ``waiting`` also to messages still waiting, ``shown`` also hides or shows what is
            stored, ``none`` for a setting that touches no memory.
        group: Whom it is for: a ``person``, the ``operator`` of a service, an ``experiment``,
            or the ``host``, a desktop program that starts the service.
        secret: Only reported as ``set``.
        lenient: A value it does not take means the default.
        used_with: It has an effect only with one of these settings at this value, or given at
            all when the value is empty. Always, without an entry.
        partly: What it does only with those settings, for one that has an effect without them
            too.
        unused_with: It has no effect beside one of these settings, read as in ``used_with``.
        turned: The words whose meaning turned round.
        confirm: The value a change must confirm, whichever way it comes about.
        kept_in: The file of the data folder that remembers it; None for a start value.
        part_of: The switch that holds it with others and is changed as a whole.
    """

    name: str
    label: str
    doc: str
    values: Values
    default: str = ""
    otherwise: str = ""
    variables: tuple[str, ...] = ()
    flag: str = ""
    kind: Kind = "start"
    earlier: Earlier = "none"
    group: Group = "operator"
    secret: bool = False
    lenient: bool = False
    used_with: Conditions = ()
    partly: str = ""
    unused_with: Conditions = ()
    turned: Turned | None = None
    confirm: str | None = None
    kept_in: str | None = None
    part_of: str | None = None

    def read(self, text: str) -> str | None:
        """The one spelling of ``text``; None for a value the setting does not have."""
        return self.values.read(text) if _in_utf8(text) else None

    def remembered(self, value: str) -> str:
        """What the folder remembers of a start value, to know it again: ``value``, but of each
        key in it only the fingerprint."""
        if not isinstance(self.values, Whole):
            return value
        return joined({name: f"sha256:{hashlib.sha256(part.encode()).hexdigest()}"
                       if TABLE[name].secret else part
                       for name, part in parts_of(value).items()})

    def told(self, value: str) -> str:
        """``value`` in a line for a person: `otherwise` for none at all and for a lifted cap."""
        lifted = self.values.none if isinstance(self.values, Number) else ""
        return self.otherwise if value in ("", lifted) else value

    @property
    def words(self) -> str:
        """What it takes, in words: ``keep or off``."""
        return self.values.said

    @property
    def said(self) -> tuple[str, ...]:
        """Its flag and its variables."""
        return (*filter(None, (self.flag,)), *self.variables)

    @property
    def acts(self) -> Acts:
        """When a change of it acts."""
        if self.kind != "switch":
            return "next_start" if self.kind == "start" else "new_folder"
        if self.earlier == "waiting":
            return "next_call"
        return "next_message" if self.earlier == "later" else "now"

    @property
    def takes(self) -> dict[str, object]:
        """What a control for it offers: a page draws it from this alone."""
        if isinstance(self.values, Number):
            return {"number": {"low": self.values.low, "high": self.values.high,
                               "whole": self.values.whole, "none": self.values.none}}
        if isinstance(self.values, Whole):
            return {"parts": [name for name, setting in TABLE.items()
                              if setting.part_of == self.name]}
        return {"choices": list(self.values.words)}

    @property
    def free(self) -> bool:
        """Whether its value is shown and is a text somebody wrote, no word or number."""
        return isinstance(self.values, Text) and not self.secret


def _role(role: str, label: str, what: str, provider: Words, otherwise: tuple[str, str, str, str],
          kind: Kind = "start") -> Iterator[Setting]:
    """The provider, model, address, key and pattern of one role (``core.model_identity``)."""
    name, prefix = role.lower(), f"{PREFIX}{role}_"
    served, model, address, key = otherwise
    unused: dict[str, Conditions] = {}
    if role == "EMBED":
        unused = {"API_KEY": _WITH_PROGRAM, "MODEL_PATTERN": _WITH_PROGRAM,
                  "PROVIDER": lambda value: _WITH_COMMAND if value == "local" else
                  (*_WITH_COMMAND, *_WITH_HOST)}
    for part, title, doc, values, default in (
        ("PROVIDER", "provider", f"Who serves {what}.", provider, served),
        ("MODEL", "model", f"The model that serves {what}, by the provider's name for it.",
         _MODEL, model),
        ("BASE_URL", "address", f"The address of the service that serves {what}.", _ADDRESS,
         address),
        ("API_KEY", "key", f"The key for {what}.", _KEY, key),
        ("MODEL_PATTERN", "model name pattern",
         "What a reply may name as its model, matched against the whole name.", _PATTERN,
         "the model's name, or the name and a date"),
    ):
        yield Setting(name=f"{name}_{part.lower()}", label=f"{label} {title}", doc=doc,
                      values=values, otherwise=default, variables=(prefix + part,),
                      kind=kind if part == "MODEL" else "start", earlier="waiting",
                      group="person", secret=part == "API_KEY",
                      unused_with=unused.get(part, () if unused else _WITH_HOST),
                      part_of=None if part == "MODEL" and kind == "folder" else MODELS)


_WITH_THINKING: Final = (("chat_reasoning", "high"),)
_WITH_OWN_EFFORT: Final = (("chat_reasoning", "effort"), ("chat_reasoning", "passthrough"))
_WITH_EFFORT: Final = (*_WITH_THINKING, *_WITH_OWN_EFFORT)
_WITH_COMMAND: Final = (("embed_command", ""),)
_WITH_LOCAL: Final = (("embed_provider", "local"),)
_WITH_PROGRAM: Final = (*_WITH_COMMAND, *_WITH_LOCAL)
_WITH_HOST: Final = (("host_base_url", ""),)
_PROVIDERS: Final = _words("dashscope", "custom")

_SETTINGS: Final = (
    Setting(name=PRIVACY_DATA, label="privacy data", group="person",
            doc="Keep the passwords, keys, ID and card numbers, email addresses and phone numbers "
                "a message holds (keep), or redact the ones it recognizes before it is stored "
                "(off).",
            values=_words(KEEP, OFF), default=OFF, variables=("QUOTEMEM_PRIVACY_DATA",),
            flag="--privacy-data", kind="switch", earlier="shown",
            confirm=KEEP, kept_in=PRIVACY_FILE),
    Setting(name="auto_update", label="automatic updates", group="person", kind="switch",
            kept_in=SETTINGS_FILE, values=SWITCH, default=ON,
            variables=("QUOTEMEM_AUTO_UPDATE",),
            doc="Check the public version number daily and update the service, desktop app "
                "and plugins when idle. The check sends none of your messages or memories."),
    Setting(name="user_id", label="main user", group="person", earlier="shown",
            doc="The main user: every request that names no dataset uses it, and with several "
                "users those that name none.",
            values=Text("a name", exact=True),
            otherwise="the name `quotemem setup` saved, else the one the first start chose: "
                      "your OS account name, else `default`",
            variables=("QUOTEMEM_USER_ID",), flag="--user-id"),
    Setting(name="review", label="review of new memories", group="person", kind="folder",
            doc="The review of a new store: local rules only (fast), the judge for what needs it "
                "(standard) or for every new memory (full).",
            values=_words("fast", "standard", "full"), default="standard",
            variables=("QUOTEMEM_REVIEW",), flag="--review"),
    Setting(name=MODELS, label="models", group="person", kind="switch", earlier="waiting",
            kept_in=SETTINGS_FILE, doc="The models, with their addresses, keys and prices.",
            values=Whole(MODELS), otherwise="the default models"),
    Setting(name="dashscope_api_key", label="Model Studio key", group="person", secret=True,
            earlier="waiting", part_of=MODELS,
            doc="The key of Alibaba Cloud Model Studio, for each model it serves that has no "
                "key of its own.",
            values=_KEY, variables=("DASHSCOPE_API_KEY",), otherwise="none",
            unused_with=_WITH_HOST),
    Setting(name="dashscope_base_url", label="Model Studio address", group="person",
            earlier="waiting", part_of=MODELS,
            doc="Another address of Model Studio, such as its international one.",
            values=_ADDRESS, variables=("DASHSCOPE_BASE_URL",),
            otherwise="`https://dashscope.aliyuncs.com/compatible-mode/v1`",
            unused_with=_WITH_HOST),
    *_role("CHAT", "chat", "extraction, labels, forgetting and Search", _PROVIDERS,
           ("`dashscope`", "`deepseek-v4.1-flash`",
            "the provider's; `DASHSCOPE_BASE_URL` changes it", "`DASHSCOPE_API_KEY`")),
    Setting(name="chat_structured_output", label="chat output format", group="person",
            earlier="waiting", part_of=MODELS,
            doc="Ask for replies by a strict schema (json_schema) or in JSON mode (json_object).",
            values=_words("json_schema", "json_object"), default="json_schema",
            variables=("QUOTEMEM_CHAT_STRUCTURED_OUTPUT",)),
    Setting(name="chat_reasoning", label="thinking", group="person", earlier="waiting",
            part_of=MODELS,
            doc="Ask for no thinking from the first call (off) or only after a reply shows "
                "thinking (none). Ask for high effort except on small checks (high), send "
                "only reasoning_effort (effort) or keep the original parameters (passthrough).",
            values=_words(OFF, "high", "none", "effort", "passthrough"), default=OFF,
            variables=("QUOTEMEM_CHAT_REASONING",)),
    Setting(name="chat_reasoning_tokens", label="room for thinking (tokens)", earlier="waiting",
            doc="The tokens added to each call's output bound for its thinking.",
            values=Number(1024, 131072, whole=True), default="24576",
            variables=("QUOTEMEM_CHAT_REASONING_TOKENS",), used_with=_WITH_THINKING),
    Setting(name="chat_reasoning_seconds", label="time for thinking (seconds)",
            earlier="waiting", doc="The longest wait for one reply with thinking.",
            values=Number(10, 900), default="120",
            variables=("QUOTEMEM_CHAT_REASONING_SECONDS",), used_with=_WITH_THINKING),
    *_role("JUDGE", "judge", "the review of new memories", _PROVIDERS,
           ("as chat", "as chat", "as chat", "as chat")),
    *_role("EMBED", "embedding", "the vectors of memories and searches",
           _words("dashscope", "custom", "local"),
           ("as chat", "`qwen3.7-text-embedding`", "as chat", "as chat"), kind="folder"),
    Setting(name="embed_send_dimensions", label="send the vector size", group="person",
            earlier="waiting", part_of=MODELS,
            doc="Send the size of a vector with each request; off for a server that refuses it.",
            values=SWITCH, default=ON, variables=("QUOTEMEM_EMBED_SEND_DIMENSIONS",)),
    Setting(name="embed_shorten", label="shorten vectors", group="person", earlier="waiting",
            part_of=MODELS,
            doc="Keep only the first numbers of a vector longer than the store's, for a model "
                "trained so that they stand alone.",
            values=SWITCH, default=OFF, variables=("QUOTEMEM_EMBED_SHORTEN",)),
    Setting(name="local_model", label="local embedding model", group="person",
            doc="Your own GGUF embedding model for embeddings on this computer.",
            values=Text("the full path of a GGUF file"),
            otherwise="Qwen3 Embedding 0.6B, downloaded once",
            variables=("QUOTEMEM_LOCAL_MODEL",), used_with=_WITH_LOCAL),
    Setting(name="local_server", label="local embedding server", group="person",
            doc="Your own llama-server for embeddings on this computer.",
            values=Text("the full path of a llama-server program"),
            otherwise="the pinned llama.cpp build, downloaded once",
            variables=("QUOTEMEM_LOCAL_SERVER",), used_with=_WITH_LOCAL),
    Setting(name="local_model_source", label="source of the local model", group="person",
            doc="The site the local embedding model is downloaded from first.",
            values=_words("huggingface", "modelscope"), default="huggingface",
            variables=("QUOTEMEM_LOCAL_MODEL_SOURCE",), used_with=_WITH_LOCAL),
    Setting(name="embed_command", label="embedding command", secret=True, earlier="waiting",
            doc="A program on this computer that makes the vectors, in place of an address.",
            values=Text("a JSON array that begins with an absolute path"), otherwise="none",
            variables=("QUOTEMEM_EMBED_COMMAND",)),
    Setting(name="embed_workers", label="embedding processes",
            doc="How many processes of the embedding command share one batch.",
            values=Number(1, 20, whole=True), default="1",
            variables=("QUOTEMEM_EMBED_WORKERS",), used_with=_WITH_COMMAND),
    Setting(name="embed_timeout_seconds", label="time for one embedding batch (seconds)",
            doc="The time one batch may take, loading the model included.",
            values=Number(0.01, 900), otherwise="30 with a command, 120 with a local model",
            variables=("QUOTEMEM_EMBED_TIMEOUT_SECONDS",),
            used_with=_WITH_PROGRAM),
    *(Setting(name=name, label=label, group="person", kind="switch", earlier="waiting",
              kept_in=SETTINGS_FILE, doc=doc, values=values, otherwise="no cap",
              variables=(variable,))
      for name, label, doc, values, variable in (
          ("daily_budget_usd", "daily budget (US dollars)",
           "The most one UTC day may spend on provider calls; it needs the prices of the chat "
           "model and of embeddings.", Number(0, none=NO_CAP), "QUOTEMEM_DAILY_BUDGET_USD"),
          ("daily_chat_calls", "chat calls a day at most", "The most chat calls in one UTC day.",
           Number(0, whole=True, none=NO_CAP), "QUOTEMEM_DAILY_CHAT_CALLS"),
          ("daily_embed_calls", "embedding calls a day at most",
           "The most embedding calls in one UTC day.", Number(0, whole=True, none=NO_CAP),
           "QUOTEMEM_DAILY_EMBED_CALLS"))),
    *(Setting(name=name, label=label, group="person", earlier="waiting", part_of=MODELS,
              doc=f"US dollars for a million {tokens}.", values=Number(0),
              otherwise=otherwise, variables=(variable,),
              unused_with=_WITH_PROGRAM if name == "embed_price_per_mtok" else ())
      for name, label, tokens, otherwise, variable in (
          ("chat_price_input_per_mtok", "price of chat input", "tokens sent to the chat model",
           "not known", "QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK"),
          ("chat_price_output_per_mtok", "price of chat output",
           "tokens the chat model answers with", "not known",
           "QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK"),
          ("judge_price_input_per_mtok", "price of judge input", "tokens sent to the judge",
           "as chat", "QUOTEMEM_JUDGE_PRICE_INPUT_PER_MTOK"),
          ("judge_price_output_per_mtok", "price of judge output",
           "tokens the judge answers with", "as chat", "QUOTEMEM_JUDGE_PRICE_OUTPUT_PER_MTOK"),
          ("embed_price_per_mtok", "price of embeddings", "embedded tokens", "not known",
           "QUOTEMEM_EMBED_PRICE_PER_MTOK"))),
    Setting(name="tray", label="icon", group="person", lenient=True,
            doc="Show the icon in a desktop session (auto), never (off), or try it everywhere "
                "(on).",
            values=Words({"auto": (), **SWITCH.named}), default="auto",
            variables=("QUOTEMEM_TRAY",)),
    Setting(name="lang", label="language of the icon", group="person", lenient=True,
            doc="The language of the icon's menu and notices.",
            values=Words({"en": (), "zh": ()}, tagged=True),
            otherwise="the system's language, else `en`", variables=("QUOTEMEM_LANG",)),
    Setting(name=LOCK_SETTINGS, label="settings lock",
            doc="Lock every switch for this run: what the start says counts, and nobody can "
                "change a setting while the service runs.",
            values=SWITCH, default=OFF, variables=("QUOTEMEM_LOCK_SETTINGS",),
            flag="--lock-settings"),
    Setting(name="data_dir", label="data folder", earlier="shown",
            doc="The folder that holds the memories, the token and the log.",
            values=Text("a path"),
            otherwise="`$XDG_DATA_HOME/quotemem`, else `~/.local/share/quotemem`",
            variables=("QUOTEMEM_DATA_DIR",), flag="--data-dir"),
    Setting(name="host", label="listen address",
            doc="The address the service listens on; one that other computers reach needs "
                "--allow-remote.",
            values=Text("an address of this computer"), default="127.0.0.1", flag="--host"),
    Setting(name="port", label="port",
            doc="The port the service listens on; 0 picks a free one and prints it.",
            values=_Port(0, 65535, whole=True), default="28765", flag="--port"),
    Setting(name="allow_remote", label="other computers",
            doc="Let --host name an address that other computers reach.",
            values=SWITCH, default=OFF, flag="--allow-remote"),
    Setting(name="token", label="service token", secret=True,
            doc="What a program must send with each request.", values=_TOKEN,
            otherwise="made once, in `<data-dir>/token`",
            variables=("QUOTEMEM_TOKEN", "QUOTEMEM_HTTP_AUTH_SECRET")),
    Setting(name="multi_user", label="several users", earlier="shown",
            doc="Keep every user_id a user of its own; off, the service has one main user.",
            values=SWITCH, default=OFF, variables=("QUOTEMEM_MULTI_USER",), flag="--multi-user",
            turned=Turned((ON, "true", "yes"), "it did nothing in earlier releases, and now "
                          "keeps every user_id a user of its own. Set it to off for one main "
                          "user, as before")),
    Setting(name=UNATTENDED, label="nobody answers", earlier="later",
            doc="Say that nobody reads this service's answers (an experiment, a batch): a forget "
                "request is decided and never ends in a question.",
            values=SWITCH, default=OFF, variables=("QUOTEMEM_UNATTENDED",),
            turned=Turned((OFF, "false", "no"), "it meant on in earlier releases, and now a "
                          "forget request can end in a question. Set it to on for none, as "
                          "before")),
    Setting(name="embedding_dimensions", label="vector size", kind="folder",
            doc="How many numbers a vector of a new store has.",
            values=_words("1024", "2048"), default="1024", flag="--embedding-dimensions"),
    Setting(name="default_top_k", label="search results",
            doc="How many results a Search gives that names no number; the interactive profile "
                "gives at most 20.",
            values=Number(1, 100, whole=True), default="10", flag="--default-top-k"),
    Setting(name="request_timeout_seconds", label="time for one request (seconds)",
            doc="The time one Add or Search may take.",
            values=_REQUEST_SECONDS, default="600", flag="--request-timeout-seconds"),
    Setting(name="search_deadline_seconds", label="time for one search (seconds)",
            doc="The time a Search of the interactive profile may take.",
            values=_REQUEST_SECONDS, default="2.5", flag="--search-deadline-seconds",
            used_with=(("search_profile", "interactive"),)),
    Setting(name="search_embedding_seconds", label="wait for a query vector (seconds)",
            doc="Wait for a query vector.",
            values=_REQUEST_SECONDS, default="1.5", flag="--search-embedding-seconds",
            used_with=(("search_profile", "interactive"),)),
    Setting(name="host_base_url", label="host's chat address", group="host", earlier="waiting",
            doc="The address of the desktop program's chat service, on this computer.",
            values=_ADDRESS, variables=("QUOTEMEM_HOST_BASE_URL",), otherwise="none"),
    Setting(name="host_model", label="host's chat model", group="host", earlier="waiting",
            doc="The model of that service.", values=_MODEL,
            variables=("QUOTEMEM_HOST_MODEL",), otherwise="none"),
    Setting(name="host_token", label="host's chat key", group="host", earlier="waiting",
            doc="The key for that service.", values=_KEY, secret=True,
            variables=("QUOTEMEM_HOST_TOKEN",), otherwise="none"),
    Setting(name="host_model_pattern", label="host's model name pattern", group="host",
            earlier="waiting", doc="What a reply of that service may name as its model.",
            values=_PATTERN, variables=("QUOTEMEM_HOST_MODEL_PATTERN",),
            otherwise="the model's name, or the name and a date"),
    Setting(name="early_search", label="early search", group="experiment", earlier="waiting",
            doc="Let Search find what the user said before it is stored.",
            values=SWITCH, default=ON, variables=("QUOTEMEM_EARLY_SEARCH",)),
    Setting(name="forget_tie", label="even votes of a forget", group="experiment",
            earlier="later",
            doc="What a forget request takes when its votes are even: the smaller change, the "
                "whole memory, or nothing.",
            values=_words("smaller", "whole", "none"), default="smaller",
            variables=("QUOTEMEM_FORGET_TIE",),
            used_with=(("forget_whole_threshold", "3"),)),
    Setting(name="forget_whole_threshold", label="votes to forget a whole memory",
            group="experiment", earlier="later",
            doc="How many votes take a memory whole.",
            values=_words("2", "3"), default="3",
            variables=("QUOTEMEM_FORGET_WHOLE_THRESHOLD",)),
    Setting(name="forget_thinking", label="thinking of a forget", group="experiment",
            earlier="later",
            doc="How a forget request thinks: as the other chat calls (off), or with the paper's "
                "room and waits (paper). The paper's effort goes with it only where "
                "QUOTEMEM_CHAT_REASONING is effort or passthrough.",
            values=_words(OFF, "paper"), default=OFF, variables=("QUOTEMEM_FORGET_THINKING",),
            used_with=_WITH_OWN_EFFORT, partly="sends the paper's effort"),
    Setting(name="extract_request_effort", label="effort of the extraction", group="experiment",
            earlier="later",
            doc="Send the extraction of memories a lower reasoning effort (low) or none (none).",
            values=_words("low", "none"), otherwise="as the extraction asks",
            variables=("QUOTEMEM_EXTRACT_REQUEST_EFFORT",),
            used_with=lambda value: _WITH_EFFORT if value == "none" else _WITH_OWN_EFFORT),
    Setting(name="add_mode", label="way of saving", group="experiment", kind="folder",
            doc="How a new store makes memories.",
            values=_words("full", "lean-local", "agent"), default="agent", flag="--add-mode"),
    Setting(name="search_profile", label="way of searching", group="experiment",
            doc="How Search answers: no model call besides the query's vector, short results and "
                "a time limit (interactive), or the benchmark's Search (bench).",
            values=_words("interactive", "bench"), default="interactive",
            flag="--search-profile"),
    Setting(name="concurrency", label="order of requests", group="experiment",
            doc="Search never waits for an Add (interactive), or the benchmark's order (bench).",
            values=_words("interactive", "bench"), default="interactive", flag="--concurrency"),
)
TABLE: Final[Mapping[str, Setting]] = {setting.name: setting for setting in _SETTINGS}
SWITCHES: Final = (*(name for name, setting in TABLE.items() if setting.kind == "switch"),
                   LOCK_SETTINGS)
"""What ``quotemem settings`` shows and changes on a stopped store: the switches and their
lock."""
PARTS: Final = tuple(name for name, setting in TABLE.items() if setting.part_of == MODELS)
_HOST: Final = tuple(name for name, setting in TABLE.items() if setting.group == "host")
_SECRET_VARIABLES: Final = frozenset(
    name for setting in TABLE.values() if setting.secret for name in setting.variables)


def child_environment(**more: str) -> dict[str, str]:
    """This process's environment, and ``more``, for a program that calls no provider and not
    the service: a browser, the icon, a helper. The variables of every secret setting are left
    out."""
    return {**{name: value for name, value in os.environ.items()
               if name.upper() not in _SECRET_VARIABLES}, **more}


# Names that are no setting of the service -----------------------------------------------
@dataclass(frozen=True)
class Other:
    """A name another program reads, and what for."""

    reader: Reader
    doc: str


_OTHERS: Final[Mapping[Reader, Mapping[str, str]]] = {
    "client": {
        "QUOTEMEM_URL": "The address of the service.",
        "QUOTEMEM_TOKEN_FILE": "A private file that holds only the service's token.",
        "QUOTEMEM_AUTOSTART": "`0` keeps the plugins from starting the service.",
        "QUOTEMEM_ENV_FILE": "The plugins' settings file, in place of `~/.quotemem/env`.",
        "QUOTEMEM_STATE_DIR": "Where a plugin keeps its queue and session files.",
        "QUOTEMEM_AUTO": "`1` hides `quotemem_add`, because an adapter saves each conversation.",
        "QUOTEMEM_CAPTURE_EVERY": "How many user turns are saved together; `off` saves none.",
        "QUOTEMEM_CAPTURE_ASSISTANT": "Save the agent's `final` reply of a turn, or `none`.",
        "QUOTEMEM_MAX_MESSAGE_CHARS": "Longer messages are cut before they are saved.",
        "QUOTEMEM_IDLE_FLUSH_MS": "Idle time before the last turns are saved.",
        "QUOTEMEM_INCLUDE_SUBAGENTS": "Also save and recall in subagent sessions.",
        "QUOTEMEM_CAPTURE_TIMEOUT_MS": "The time one save may take.",
        "QUOTEMEM_CAPTURE_MAX_ATTEMPTS": "Failed tries before a save lets the others go on.",
        "QUOTEMEM_CAPTURE_MAX_AGE_MS": "An older save that never got through is given up.",
        "QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS": "How long a forget waits for a busy service.",
        "QUOTEMEM_CAPTURE_QUEUE_MAX": "How many saves wait at most.",
        "QUOTEMEM_CAPTURE_RETRY_BASE_MS": "The first wait before a save is tried again.",
        "QUOTEMEM_FLUSHER_MAX_WAIT_MS": "The longest wait the background sender sleeps through.",
        "QUOTEMEM_RECALL": "Search before a turn: `gated`, `always` or `off`.",
        "QUOTEMEM_RECALL_GATE": "What `gated` searches for: `questions` or `broad`.",
        "QUOTEMEM_RECALL_MIN_CHARS": "A shorter message is not searched for.",
        "QUOTEMEM_RECALL_MIN_SCORE": "Results below this relevance are left out.",
        "QUOTEMEM_RECALL_REPEAT_TURNS": "Turns before the same memory is inserted again.",
        "QUOTEMEM_RECALL_TIMEOUT_MS": "The time the search before a turn may take.",
        "QUOTEMEM_TOP_K": "How many memories are inserted at most.",
        "QUOTEMEM_MAX_INJECT_CHARS": "The size of the inserted memories at most.",
        "QUOTEMEM_QUERY_MAX_CHARS": "A longer message is cut for the search.",
        "QUOTEMEM_SEARCH_OPTIONS": "Options sent with each search before a turn.",
        "QUOTEMEM_FORGET":
            "`off`: a plugin starts no forget. What a saved chat asks is still done.",
        "QUOTEMEM_FORGET_TIMEOUT_MS": "How long a turn waits for a forget to finish.",
        "QUOTEMEM_CURSOR_PROMPT_CONTEXT": "Whether a hook in Cursor adds notes to a prompt.",
        "QUOTEMEM_TIMEOUT_MS": "The time one tool call may take.",
        "QUOTEMEM_SESSION_ID": "The session of what `quotemem_add` saves.",
        "QUOTEMEM_DEBUG": "Lines for finding a fault: counts and ids only.",
        "QUOTEMEM_NODE": "The Node.js program that runs the tools in DSH.",
        "QUOTEMEM_MCP_SERVER": "The program of the tools in DSH.",
        "QUOTEMEM_SKILL_ROOT": "The folder of the skills in DSH.",
        "QUOTEMEM_GOOSE_MOIM_FILE": "The file through which goose reads the notes of a hook.",
        "QUOTEMEM_HOOK": "The program Cline's hooks run.",
    },
    "bench": {
        "QUOTEMEM_HTTP_AUTH_MODE": "How a program sends the token: `bearer`, `token` or "
                                   "`x-api-key`. The plugins read it too.",
        "QUOTEMEM_JOB_ID": "The name of the deployment.",
        "QUOTEMEM_BENCH_TOKEN": "The key that `replay` of the benchmark tools sends.",
    },
    "system": {
        "HTTPS_PROXY": "The proxy for requests to providers; also `HTTP_PROXY`, `ALL_PROXY` and "
                       "`NO_PROXY`.",
        "XDG_DATA_HOME": "The folder that holds the data folder.",
        "MALLOC_ARENA_MAX": "How glibc shares memory between threads; the service sets it.",
    },
}
OTHERS: Final[Mapping[str, Other]] = {
    name: Other(reader, doc) for reader, named in _OTHERS.items() for name, doc in named.items()}

INTERNAL: Final = frozenset({
    FILE_VARIABLE,
    *(PREFIX + name for name in (
        "ACCEPTANCE_REPORT", "AUTH_MODE", "CHECK_FROM", "CHECK_PID", "CHECK_UNTIL", "CLIENT",
        "CODEX_BIN", "FLUSHER_SETTINGS", "IDLE_LOCK", "LAUNCH", "LAUNCHER", "LAUNCH_NONCE",
        "PHOTO3D_HELPER",
        "PLUGIN_OPTION_TOKEN", "PLUGIN_OPTION_URL", "PLUGIN_OPTION_USER_ID", "SECRET",
        "SESSION_DIGEST", "SETUP_WINPTY", "STARTED_DIRECTLY", "START_PID",
        "STOP_PID", "STOP_SINCE", "TEST_LAUNCH_HOLD", "TOKEN_PATH",
        "UNINSTALL_PID", "UNINSTALL_ROOT", "UPDATE_TRIAL", "WORKER_EPOCH", "WORKER_ID")),
})
"""What our own programs hand each other, and what only their tests set."""
_KNOWN: Final = frozenset({*OTHERS, *INTERNAL, *(
    variable for setting in _SETTINGS for variable in setting.variables)})
_NAME: Final = re.compile(rf"{PREFIX}[A-Z][A-Z0-9_]{{0,60}}")


# What a start says ----------------------------------------------------------------------
@dataclass(frozen=True)
class Given:
    """A value a start names, the flag or variable that named it, and the file that variable
    stands in, when it is one."""

    value: str = field(repr=False)
    said: str
    file: str | None = None
    fixed: bool = False
    """It counts whatever the folder remembers, and nobody can change it in this run: the
    models of a service that a desktop program starts with its own."""


def amount_of(value: str) -> float | None:
    """The number a value names; None for no value and for `NO_CAP`."""
    if value in ("", NO_CAP):
        return None
    return int(value) if value.isdecimal() else float(value)


@dataclass(frozen=True)
class Start:
    """What one start says of the settings.

    Attributes:
        given: Each setting it names a value for.
        notes: What it says that does nothing, or something else than it did (module
            docstring), a sentence each.
    """

    given: Mapping[str, Given] = field(default_factory=dict[str, Given])
    notes: tuple[str, ...] = ()

    def __getitem__(self, name: str) -> str:
        """The value given, else the default."""
        given = self.given.get(name)
        return default_of(name) if given is None else given.value

    def get(self, name: str) -> str | None:
        """The value given, else None."""
        given = self.given.get(name)
        return None if given is None else given.value

    def on(self, name: str) -> bool:
        return self[name] == ON

    def amount(self, name: str) -> float | None:
        """The number given, else the default; None when there is neither."""
        return amount_of(self[name])


@dataclass(frozen=True)
class _File:
    """The settings file whose lines are variables here (`FILE_VARIABLE`)."""

    path: str = ""
    names: frozenset[str] = frozenset()
    unread: tuple[int, ...] = ()

    @classmethod
    def of(cls, environment: Mapping[str, str]) -> _File:
        try:
            held: object = json.loads(environment.get(FILE_VARIABLE, "null"))
        except ValueError:
            held = None
        if not isinstance(held, dict):
            return cls()
        fields = cast(dict[str, Any], held)
        path, names, unread = (fields.get(name) for name in ("path", "names", "unread"))
        if not isinstance(path, str) or not isinstance(names, list):
            return cls()
        lines = cast(list[object], unread) if isinstance(unread, list) else []
        return cls(path, frozenset(filter(None, map(str, cast(list[object], names)))),
                   tuple(line for line in lines if type(line) is int))

    def holds(self, said: str) -> str | None:
        """The path of the file ``said`` stands in."""
        return self.path if said in self.names else None


_defaults: dict[str, str] = {}


def default_of(name: str) -> str:
    """The default of a setting in this process (`by_default`)."""
    return _defaults.get(name, TABLE[name].default)


@contextmanager
def by_default(values: Mapping[str, str]) -> Iterator[None]:
    """Give settings another default in this process: the benchmark service, whose answers
    nobody reads. What a start says counts before it."""
    before = {name: _defaults.get(name) for name in values}
    _defaults.update(values)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                _defaults.pop(name, None)
            else:
                _defaults[name] = value


def _named(setting: Setting, flags: Mapping[str, str | None],
           environment: Mapping[str, str]) -> tuple[str, str] | None:
    """The flag or variable that names a value of the setting, and its text."""
    if (text := flags.get(setting.name)) is not None:
        return setting.flag, text
    for name in setting.variables:
        if (text := environment.get(name)) and text.strip():
            return name, text
    return None


def _refused(setting: Setting, said: str, text: str, file: str | None) -> str:
    """Why the ``text`` that ``said`` names is no value, and where to correct it."""
    where = "on the command line" if said == setting.flag else (
        "in the environment the service is started with" if file is None else f"in {file}")
    if isinstance(setting.values, _Port) and Number.read(setting.values, text) is not None:
        return (f"{said} names a port that browsers and plugins block. "
                f"Choose another port, for example {setting.default}. Correct it {where}")
    return f"{said} is {setting.words if _in_utf8(text) else 'text in UTF-8'}. Correct it {where}"


def start_value(name: str, environment: Mapping[str, str]) -> str:
    """The value the variables of one setting name, else its default.

    Raises:
        QuoteMemError: ``schema_invalid``, as `read_start`.
    """
    given = given_value(name, environment)
    return default_of(name) if given is None else given.value


def given_value(name: str, environment: Mapping[str, str]) -> Given | None:
    """The value the variables of one setting name, and which; None when none is set.

    Raises:
        QuoteMemError: ``schema_invalid``, as `read_start`.
    """
    return _read({}, environment, (name,), _File.of(environment)).given.get(name)


def read_start(flags: Mapping[str, str | None], environment: Mapping[str, str], *,
               only: Collection[str] | None = None) -> Start:
    """What a start says of every setting, or of those in ``only``.

    Args:
        flags: The text the command line gave each setting; None gives none.
        environment: The variables, and the settings file some come from (`FILE_VARIABLE`); a
            blank one gives none.
        only: The settings to read.

    Raises:
        QuoteMemError: ``schema_invalid`` for every value a setting does not have, with the
            setting, what it takes and where it stands. The value is never named.
    """
    file = _File.of(environment)
    start = _read(flags, environment, TABLE if only is None else only, file)
    return Start(start.given, (*start.notes, *_unknown(environment, file)))


def _read(flags: Mapping[str, str | None], environment: Mapping[str, str],
          names: Collection[str], file: _File) -> Start:
    given: dict[str, Given] = {}
    refused: dict[str, str] = {}
    notes: list[str] = []
    for name in dict.fromkeys((*names, *((*PARTS, *_HOST) if MODELS in names else ()))):
        setting = TABLE[name]
        named = _named(setting, flags, environment)
        if named is None:
            continue
        said, text = named
        value, where = setting.read(text), file.holds(said)
        if value is not None:
            given[name] = Given(value, said, where)
            if setting.turned is not None and said != setting.flag and (
                    text.strip().lower() in setting.turned.words):
                notes.append(f"{said}={text.strip().lower()}{_in(where)}: {setting.turned.note}.")
        elif setting.lenient:
            notes.append(f"{said}{_in(where)} is {setting.words}; the value it has does nothing.")
        else:
            refused[name] = _refused(setting, said, text, where)
    if refused:
        raise SettingsRefused(tuple(refused), ". ".join(refused.values()))
    if MODELS in names and (models := _models(given)) is not None:
        given[MODELS] = models
    return Start(given, tuple(notes))


def _models(given: Mapping[str, Given]) -> Given | None:
    """The value of `MODELS` that its parts give together, or None when a start gives none."""
    parts = {name: given[name] for name in PARTS if name in given}
    host = next((given[name] for name in _HOST if name in given), None)
    if host is None and not parts:
        return None
    first, *others = (host,) if host is not None else tuple(parts.values())
    files = {one.file for one in parts.values()}
    return Given(joined({name: one.value for name, one in parts.items()}),
                 first.said + (f" and {len(others)} more" if others else ""),
                 first.file if len(files) == 1 else None, fixed=host is not None)


def _in(file: str | None) -> str:
    return "" if file is None else f" (in {file})"


def _unknown(environment: Mapping[str, str], file: _File) -> Iterator[str]:
    """A note for each variable with our prefix that is no setting, and for each line of the
    settings file that is no ``NAME=value``. A name that has not the shape of ours is not
    repeated: it may hold what belongs into a value."""
    for name in sorted(environment):
        if not name.upper().startswith(PREFIX) or name in _KNOWN:
            continue
        shown = name if _NAME.fullmatch(name) else f"A variable that begins with {PREFIX}"
        yield f"{shown}{_in(file.holds(name))} is not a setting of this release and does nothing."
    for line in file.unread:
        yield f"Line {line} of {file.path} is not NAME=value and does nothing."


# The docs -------------------------------------------------------------------------------
_GROUPS: Final[tuple[tuple[Group, str], ...]] = (
    ("person", "What you may want to set"), ("operator", "Running a service"),
    ("experiment", "Experiments"), ("host", "A desktop program that starts the service"))
_READERS: Final[tuple[tuple[Reader, str], ...]] = (
    ("client", "Read by the agents' plugins and the commands"),
    ("bench", "Read by the benchmark service"),
    ("system", "Names of other programs that the service follows"))


def _code(words: Collection[str]) -> str:
    return ", ".join(f"`{word}`" for word in words)


def documented() -> str:
    """The table of the docs, in Markdown: one part for each group, then the names other
    programs read."""
    parts: list[str] = []
    for group, title in _GROUPS:
        rows = [f"| {_code(setting.said)} | {setting.doc} | "
                f"{_code(setting.values.words) or setting.words} | "
                f"{f'`{setting.default}`' if setting.default else setting.otherwise} |"
                for setting in _SETTINGS if setting.group == group and setting.said]
        parts.append("\n".join((f"#### {title}", "", "| Name | Meaning | Values | Default |",
                                "|---|---|---|---|", *rows)))
    for reader, title in _READERS:
        rows = [f"| `{name}` | {other.doc} |" for name, other in OTHERS.items()
                if other.reader == reader]
        parts.append("\n".join((f"#### {title}", "", "| Name | Meaning |", "|---|---|", *rows)))
    return "\n\n".join(parts) + "\n"
