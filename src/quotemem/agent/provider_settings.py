"""The models of a running service, as the memory console shows and changes them.

The provider, model, address, key, options and prices of chat, judge and embeddings are one
setting with three parts, `core.settings_table.MODELS`: a judge without a setting of its own is
chat, and embeddings that name no address are served where chat is, so a change of one part can
move another. A change names the parts that become another value; the others stay as they are,
and the whole is checked, tested and kept as one value.

`ProviderSettings.view` shows each role (``chat``, ``judge``, ``embed``) as resolved
(``core/model_identity.resolve_role``): provider, model, base URL and whether a key is set,
never the key; the catalog of presets, models and providers; and what the other parts are.

`ProviderSettings.change` checks new models as a start would, then asks each new endpoint
once, outside any lock, and only then lets `core.settings.Settings.change` save them in the
data folder and put them in force (`Settings.follow`: the next model call takes them). The
embedding model is no part of the setting: the folder holds that model's vectors, and another
one needs ``quotemem rebuild`` into a new folder.

**A key never goes to an address it was not given for.** A changed address needs its key typed
again; an address on this computer needs none, and the earlier one is dropped. This holds for
each role as resolved: a new chat address also moves a judge and embeddings that name no
address of their own. A key typed for one of these is kept with the address it is for. No test
call is made before this check.

**A price belongs to a model.** Another model or address of a part drops the part's prices
unless the same change names them. With a daily budget it must (``price_needed``): chat and
embeddings have no other price, and a judge that loses a price of its own would be counted at
chat's. Naming none for the judge says so; a judge that has none is counted at chat's.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import Final, cast
from urllib.parse import urlsplit

import httpx

from quotemem.agent.local_embedding import EmbeddingCommand, LocalModel
from quotemem.agent.model_cache import LOCAL_PROVIDER, LocalFiles
from quotemem.agent.probe import ProbeResult, probe_chat, probe_providers
from quotemem.agent.routing import Models, ProviderRoutes, RoutedClient
from quotemem.agent.settings import (
    EMBED_ROLE_NAME,
    EmbeddingEndpoint,
    embeds_here,
    judge_apart,
    resolve_endpoints,
    resolve_judge,
    resolve_roles,
)
from quotemem.agent.spend import Prices, unpriced
from quotemem.core.errors import QuoteMemError
from quotemem.core.model_identity import (
    DEFAULT_EMBEDDING_MODEL,
    PRESETS,
    PROVIDERS,
    ROLES,
    ResolvedRole,
    Role,
    endpoint_url,
    on_this_computer,
    variable,
)
from quotemem.core.model_identity import MODELS as CATALOG
from quotemem.core.privacy_words import MARKS
from quotemem.core.settings import CHOSEN, DEFAULT_SOURCE, Changed, Settings, Snapshot, without_keys
from quotemem.core.settings_table import MODELS, PARTS, TABLE, joined, parts_of

MAX_VALUE: Final = 2_048
"""The longest value a part takes."""
_IDENTITY: Final = ("provider", "model", "base_url", "model_pattern")


class ModelsRefused(QuoteMemError):
    """Why new models were not taken; ``about`` says which part, for the words of the page."""

    def __init__(self, code: str, message: str, **about: str) -> None:
        super().__init__(code, message)
        self.about = about


class ServiceModels:
    """The models of one service, by its settings.

    Args:
        environment: The variables the service started with.
        bound: The model whose vectors the folder holds; None for a new one.
    """

    def __init__(self, environment: Mapping[str, str], bound: str | None,
                 local: LocalModel | None = None) -> None:
        self.environment = environment
        self.bound = bound
        self._local = local
        self.optional_chat = local is not None

    def variables(self, settings: Snapshot) -> Mapping[str, str]:
        """The variables the models resolve from: those of the start, or with a choice in force
        its parts in place of the start's."""
        if settings[MODELS].source != CHOSEN:
            return self.environment
        return self.with_parts(parts_of(settings[MODELS].value))

    def with_parts(self, parts: Mapping[str, str]) -> dict[str, str]:
        """The variables with these parts of the models and no other. The embedding model is the
        one of the folder, or of a new folder the default, where the start names none, whoever
        serves it now."""
        own = {variable for part in PARTS for variable in TABLE[part].variables}
        variables = {name: value for name, value in self.environment.items() if name not in own}
        variables.update({TABLE[part].variables[0]: value for part, value in parts.items()})
        if not embeds_here(variables) and not variables.get("QUOTEMEM_EMBED_MODEL", "").strip():
            variables["QUOTEMEM_EMBED_MODEL"] = self.bound or DEFAULT_EMBEDDING_MODEL
        return variables

    def of(self, settings: Snapshot) -> Models:
        """The models a service with these settings asks. The model on this computer is one
        program, however often it is resolved.

        Raises:
            QuoteMemError: As `resolve_endpoints`.
        """
        variables = self.variables(settings)
        chat, embedding = resolve_endpoints(variables, optional_chat=self.optional_chat)
        if isinstance(embedding.command, LocalModel):
            self._local = self._local or embedding.command
            embedding = replace(embedding, command=self._local)
        return Models(chat, embedding, resolve_judge(variables),
                      Prices.of(settings, here=embedding.command is not None))

    def budget_lacks(self, settings: Snapshot) -> QuoteMemError | None:
        """The refusal of a budget that lacks the price of a model in use, or None."""
        variables = self.variables(settings)
        return unpriced(settings, judge=judge_apart(variables), here=embeds_here(variables))

    def stop_unused(self, embedding: EmbeddingEndpoint) -> None:
        """End the program of the model on this computer when ``embedding`` does not use it."""
        if self._local is not None and embedding.command is not self._local:
            self._local.close()


def _local_model(environment: Mapping[str, str]) -> str | None:
    """The model that would run on this computer, or None while its settings are unusable."""
    try:
        return LocalFiles.from_environment(environment).model
    except QuoteMemError:
        return None


def catalog(environment: Mapping[str, str]) -> dict[str, object]:
    """The presets, models and providers a setting may name."""
    return {
        "local_embedding": _local_model(environment),
        "presets": [{"role": spec.role, "description": spec.description, "model": spec.model,
                     "provider": spec.provider, "follows": spec.follows}
                    for spec in PRESETS.values()],
        "models": [{"model": spec.key, "kind": spec.kind, "aliases": list(spec.aliases),
                    "providers": sorted(spec.identifiers)} for spec in CATALOG.values()],
        "providers": [{"provider": spec.name, "description": spec.description,
                       "base_url": spec.base_url} for spec in PROVIDERS.values()],
    }


class ProviderSettings:
    """The models of a service, shown and changed by the console and ``quotemem settings``.

    Args:
        models: What the service's settings resolve to.
        routes: The service's routes, for the health record and what a test call needs.
        settings: The owner of the choice.
        embedding_model: The model whose vectors the store holds.
        transport: The test calls' transport (tests); None for the network.
    """

    def __init__(self, models: ServiceModels, routes: ProviderRoutes, settings: Settings, *,
                 embedding_model: str, transport: httpx.BaseTransport | None = None) -> None:
        self._models = models
        self._routes = routes
        self._settings = settings
        self._embedding_model = embedding_model
        self.transport = transport
        self._testing = threading.Lock()

    def view(self) -> dict[str, object]:
        """Each role as it is used now with its key shown only as set or missing, the parts
        somebody gave or chose by name, the value of each part that takes one of a few words
        with these (``options``), the catalog, the latest model chat's replies named, and the
        ``revision`` that a change of what is shown here names."""
        now = self._settings.now()
        variables = self._models.variables(now)
        roles = {role: found.describe() for role, found in resolve_roles(variables).items()}
        roles["chat"]["resolved_model"] = self._routes.health.snapshot()["chat"].get(
            "resolved_model")
        for details in roles.values():
            for name in ("model", "model_pattern", "base_url", "resolved_model"):
                if isinstance(text := details.get(name), str):
                    details[name] = now.marked(text)
        return {
            "revision": now.revision, "roles": roles,
            "judge_follows_chat": not judge_apart(variables),
            "parts": {part: now.shown(part) for part in _in_force(now)},
            "options": {part: {"value": now[part].value, "choices": choices} for part in PARTS
                        if not part.endswith("_provider")
                        and (choices := TABLE[part].takes.get("choices"))},
            "embedding_bound": now.marked(self._embedding_model),
            "catalog": now.all_marked(catalog(variables)),
        }

    def change(self, value: object, since: object) -> Changed:
        """Replace the models, or drop the choice (``value`` None), so that those of the start
        count again.

        Args:
            value: The parts that change (`PARTS`), each a text, or None for none; a judge whose
                own settings are all taken away follows chat again, and its key goes too.
            since: The ``revision`` of the `view` the change was made from.

        Raises:
            QuoteMemError: ``settings_locked``; ``invalid_request`` for a malformed value;
                ``invalid_value`` and ``not_a_switch`` naming the part; ``schema_invalid`` or
                ``provider_unavailable`` for models a start would refuse (naming the setting,
                never a value); ``key_required`` when a key would go to an address it was not
                given for or an address has none; ``price_needed``;
                ``workspace_binding_mismatch`` for another
                embedding model; ``provider_unavailable`` when a new endpoint does not answer
                as its model (its code and hint); ``settings_changed`` when the models changed
                after ``since``; ``settings_not_saved``.
        """
        self._settings.refuse_locked(MODELS)
        if value is not None and type(since) is not int:
            raise QuoteMemError("invalid_request", "Send the revision the models were read at")
        at = since if type(since) is int else self._settings.now().revision
        with self._testing:
            self._settings.refuse_changed(MODELS, at)
            chosen = None if value is None else joined(self._after(value))
            try:
                self._test(self._settings.would_be(MODELS, chosen, since=at))
                return self._settings.change(MODELS, chosen, since=at)
            finally:
                self._models.stop_unused(self._routes.embedding)

    def _after(self, value: object) -> dict[str, str]:
        """Every part after the edit, each key with the address it was given for."""
        snapshot = self._settings.now()
        before = _in_force(snapshot)
        now = resolve_roles(self._models.with_parts(before))
        changes = _named(value, snapshot, now)
        if isinstance(self._routes.embedding.command, EmbeddingCommand) and any(
                part.startswith(EMBED_ROLE_NAME) for part in changes):
            raise QuoteMemError("invalid_request", "A program that the service starts makes the "
                                "vectors (QUOTEMEM_EMBED_COMMAND). Start the service without it "
                                "to change the embeddings")
        if changes.get("embed_provider") == LOCAL_PROVIDER:
            changes |= dict.fromkeys(("embed_base_url", "embed_api_key", "embed_model_pattern"))
        if all(changes.get(f"judge_{name}", "") is None for name in _IDENTITY):
            changes["judge_api_key"] = None  # a key of its own would keep it apart from chat
        after = _merged(before, changes)
        then = resolve_roles(self._models.with_parts(after))
        dropped: set[str] = set()
        for role in ROLES:
            if (key := f"{role}_api_key") not in changes and then[role].base_url != (
                    now[role].base_url) and on_this_computer(then[role].base_url):
                after.pop(key, None)
            if (then[role].base_url, then[role].model) != (now[role].base_url, now[role].model):
                dropped |= {part for part in after
                            if part not in changes and part.startswith(f"{role}_price_")}
        after = {part: held for part, held in after.items() if part not in dropped}
        after |= self._own_addresses(after, changes)
        self._check_keys(before, after, changes)
        self._check_judge_price(after, dropped)
        return after

    def _check_judge_price(self, after: Mapping[str, str], dropped: Collection[str]) -> None:
        """Refuse to count a judge that had a price of its own at chat's without a word.

        Raises:
            ModelsRefused: ``price_needed``.
        """
        own = [name for name in PARTS if name.startswith("judge_price_")]
        if (self._settings.now().amount("daily_budget_usd") is not None
                and any(name in dropped for name in own)
                and judge_apart(self._models.with_parts(after))):
            raise ModelsRefused(
                "price_needed", "The price of the judge belongs to the model and the address it "
                f"had, and a daily budget counts by it. Name the new one in the same change "
                f"({' and '.join(own)}), or null to count the judge at the price of chat",
                role="judge")

    def _test(self, settings: Snapshot) -> None:
        """Check the folder's binding and ask each part once if the models change."""
        current = self._settings.now()

        def label(text: str) -> str:
            return current.marked(settings.marked(text))

        models = self._models.of(settings)
        if models.embedding.model != self._embedding_model:
            raise QuoteMemError(
                "workspace_binding_mismatch",
                f"This folder holds vectors of {label(self._embedding_model)}. "
                "Another embedding model needs a new folder. "
                "Run `quotemem rebuild --from <this data dir> "
                "--to <new data dir>` with the new model set, then use the new data dir",
            )
        now = self._routes.models
        if (models.chat, models.embedding, models.judge) == (now.chat, now.embedding, now.judge):
            return
        # The demo downloads its fixed local model independently of chat.
        chat_only = self._models.optional_chat
        if chat_only and not models.chat.api_key:
            return
        if not chat_only and isinstance(models.embedding.command, LocalModel):
            models.embedding.command.prepare()
        routes = ProviderRoutes(models.chat, models.embedding, self._routes.dimensions,
                                judge=models.judge, calibration_dir=self._routes.calibration_dir,
                                model_label=label)
        with RoutedClient(routes, transport=self.transport) as client:
            result = (probe_chat if chat_only else probe_providers)(client, routes)
        if not result.ok:
            raise _failure(result)

    def _own_addresses(self, after: Mapping[str, str],
                       changes: Mapping[str, str | None]) -> dict[str, str]:
        """What each role a key is typed for that names no address takes from chat or the
        defaults: its provider, model and address, and chat's reply pattern where it follows
        chat. Kept with the key, so that a later change of chat leaves all of it where it is."""
        found: dict[str, str] = {}
        for role, resolved in resolve_roles(self._models.with_parts(after)).items():
            if role == "chat" or not changes.get(f"{role}_api_key") or f"{role}_base_url" in after:
                continue
            own = {part: value for part, value in (
                (f"{role}_provider", resolved.provider), (f"{role}_model", resolved.model),
                (f"{role}_base_url", resolved.base_url)) if part in PARTS and part not in after}
            alone = resolve_roles(self._models.with_parts({**after, **own}))[role]
            if resolved.pattern is not None and alone.pattern != resolved.pattern:
                own[f"{role}_model_pattern"] = resolved.pattern.pattern
            found.update(own)
        return found

    def _check_keys(self, before: Mapping[str, str], after: Mapping[str, str],
                    changes: Mapping[str, str | None]) -> None:
        """Refuse a change that would send a key to an address it was not given for, or leave a
        role without the key its address needs.

        A key typed in this change is for its own role's address, and it replaces the earlier key
        where that one is used while that address stays. Any other key goes where it goes now.

        Raises:
            ModelsRefused: ``key_required`` naming the role, the host and the variable to set.
        """
        earlier, later = self._models.with_parts(before), self._models.with_parts(after)
        now, then = resolve_roles(earlier), resolve_roles(later)
        current = self._settings.now()
        keys = current.secret_values()
        keys.update(value for name, value in after.items() if TABLE[name].secret)
        given = {(role.api_key, role.base_url) for role in now.values()} | _to_providers(earlier)
        given |= {(key, address) for key, address in _to_providers(later)
                  if key in changes.values()}
        for role in ROLES:
            typed, address = changes.get(f"{role}_api_key"), then[role].base_url
            if typed:
                given.add((typed, address))
                if address == now[role].base_url:
                    given |= {(typed, other.base_url) for other in now.values()
                              if other.sources.get("api_key") == variable(role, "API_KEY")}
        # A model name goes on the wire too, even if the form only showed a mark.
        for role, target in then.items():
            if target.base_url != now[role].base_url:
                hidden = (key for key in keys if (key, target.base_url) not in given)
                if without_keys(target.model, *hidden) != target.model:
                    raise ModelsRefused("invalid_value", "Enter the model for the new address",
                                        role=role, part="model")
        refused = next((role for role in then.values() if (
            (role.api_key, role.base_url) not in given if role.api_key else
            not role.keyless and not (role.role == EMBED_ROLE_NAME and embeds_here(later)))), None)
        if refused is None:
            return
        role, address = refused.role, refused.base_url
        asked = f"First type a key for {role} in its own settings ({variable(role, 'API_KEY')})"
        if any(part.startswith(role) for part in changes):
            asked = f"Type the key for it in the same change ({variable(role, 'API_KEY')})" + (
                "; any text will do if it needs none" if on_this_computer(address) else "")
        lacks = "with a key given for another address" if refused.api_key else "without a key"
        host = urlsplit(address).hostname or ""
        shown = current.marked(without_keys(host, *keys))
        raise ModelsRefused(
            "key_required", f"{role} would call {shown} {lacks}. {asked}", role=role)


def _in_force(now: Snapshot) -> dict[str, str]:
    """The parts somebody gave or chose; the others follow their default."""
    return {part: now[part].value for part in PARTS if now[part].source != DEFAULT_SOURCE}


def _merged(before: Mapping[str, str], changes: Mapping[str, str | None]) -> dict[str, str]:
    return {part: value for part in PARTS
            if (value := changes[part] if part in changes else before.get(part)) is not None}


def _to_providers(variables: Mapping[str, str]) -> set[tuple[str | None, str]]:
    """Each provider's own key with the provider's address."""
    return {(key, endpoint_url(variables.get(spec.base_url_variable or "") or spec.base_url,
                               spec.base_url_variable or ""))
            for spec in PROVIDERS.values() if spec.base_url is not None
            and (key := variables.get(spec.api_key_variable or ""))}


def _failure(result: ProbeResult) -> ModelsRefused:
    part = result.part or "provider"
    return ModelsRefused("provider_unavailable",
                         f"The {part} check failed ({result.code}): {result.hint or ''}",
                         role="embed" if part == "embedding" else part, why=str(result.code))


def _named(value: object, snapshot: Snapshot,
           roles: Mapping[Role, ResolvedRole]) -> dict[str, str | None]:
    """The parts a change names, each in its one spelling, or None for none.

    Raises:
        QuoteMemError: ``invalid_request`` for a malformed value, ``not_a_switch`` for a setting
            that is no part.
        ModelsRefused: ``invalid_value``, naming the part and what it takes.
    """
    if not isinstance(value, dict) or not value:
        raise QuoteMemError("invalid_request", "The models change by an object of their parts, "
                                               'such as {"chat_model": "...", "judge_model": null}')
    changes: dict[str, str | None] = {}
    for part, text in cast(dict[str, object], value).items():
        if part not in PARTS:
            raise QuoteMemError("not_a_switch", f"{TABLE[part].label} is no part of the models "
                                f"({' or '.join(TABLE[part].said)})" if part in TABLE
                                else "The models have no part of this name")
        if text is not None and not isinstance(text, str):
            raise QuoteMemError("invalid_request", f"{part} is a text or null")
        role, _, name = part.partition("_")
        if text and MARKS["secret"] in text and TABLE[part].free:
            # A judge leaving chat sends its whole form, including unchanged hidden fields.
            original = roles[cast(Role, role)].describe().get(name) if role in roles else None
            if not isinstance(original, str) or snapshot.marked(original) != text:
                raise ModelsRefused("invalid_value", f"Enter the full {TABLE[part].label}",
                                    role=role, part=name)
            text = original
        read = None if text is None else TABLE[part].read(text)
        if text is not None and (read is None or len(read) > MAX_VALUE):
            raise ModelsRefused("invalid_value", f"{TABLE[part].label} is {TABLE[part].words}",
                                role=role, part=name)
        changes[part] = read
    return changes
