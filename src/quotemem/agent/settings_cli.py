"""``quotemem settings``: list the switches, ``set`` one and ``clear`` the choice of one.

A service that runs on the data folder owns its settings, so the command asks it, on this
computer only (``agent.gateway`` ``/agent/settings``). While none runs there, the command
opens the folder's settings itself (``core.settings``) and holds the store's lock while it
changes one. ``--url`` or ``QUOTEMEM_URL`` name the service, by any address of this computer;
otherwise the lock tells whether one holds the folder, whatever else answers at the default
address.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final, cast

import httpx

from quotemem.agent.client import (
    ListenerClient,
    answered,
    held,
    on_this_computer,
    service_answers,
    service_token,
    service_url,
    verify_listener,
)
from quotemem.agent.privacy import followed
from quotemem.agent.provider_settings import ServiceModels
from quotemem.agent.settings import default_data_dir, prepare_data_dir
from quotemem.core.arguments import path_word
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import exclusive_owner
from quotemem.core.settings import MODELS, SWITCHES, TABLE, Settings, line
from quotemem.core.terminal import notice, say

ELSEWHERE: Final = ("Settings are changed on the computer the service runs on: run this "
                    "command there")
WITH_KEYS: Final = ("The models hold keys, which no command line should: change them on the "
                    "console's Settings page or with `quotemem setup`")
MODEL_TEST_SECONDS: Final = 300.0
"""A change of the models waits for a test call to each of them."""
FOLLOW_UP_FAILED: Final = ("The change holds, but not everything after it worked: the data "
                           "directory could not be flushed to the disk, or the service could not "
                           "empty one of its caches. Restart the service if one runs")

type Change = Callable[[str, str | None, str | None], dict[str, object]]
"""Turns a switch: its name, the value (None drops the choice) and the confirmation."""


def add_settings_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
    url_help: str,
) -> argparse.ArgumentParser:
    """Register ``quotemem settings [set <name> <value> | clear <name> [--next-start]]``."""
    names = [name for name, setting in TABLE.items() if setting.kind == "switch"]
    switches = " ".join(f"{name}: {TABLE[name].doc}" for name in names)
    command = commands.add_parser(
        "settings", help="List the settings of a store, or change one",
        description=f"Without an action it lists the settings. {switches}")
    command.set_defaults(action=None)
    command.add_argument("--data-dir", type=path_word, default=None,
                         help="The store directory (default: $QUOTEMEM_DATA_DIR or "
                              "~/.local/share/quotemem)")
    command.add_argument("--url", default=None, help=url_help)
    actions = command.add_subparsers(dest="action")
    change = actions.add_parser("set", help="Change a setting; it acts at once")
    clear = actions.add_parser(
        "clear", help="Drop your choice, so that what the service is started with counts")
    for action in (change, clear):
        action.add_argument("name", metavar="NAME", help=" or ".join(names))
        action.add_argument("--confirm", action="store_true",
                            help="Do not ask before a change that needs a confirmation")
    change.add_argument("value", metavar="VALUE")
    clear.add_argument("--next-start", action="store_true",
                       help="Leave a running service as it is until it is started again")
    return command


def _asked(name: str) -> bool:
    """Ask before the value of a setting that must be confirmed."""
    setting = TABLE[name]
    say(f"{setting.doc}\nType {setting.confirm} to change it:", error=True)
    return sys.stdin.readline().strip() == setting.confirm


def _change(options: argparse.Namespace, change: Change) -> int:
    name = cast(str, options.name)
    value = cast(str | None, getattr(options, "value", None))
    confirmed = TABLE[name].confirm if options.confirm and name in TABLE else None
    try:
        item = change(name, value, confirmed)
    except QuoteMemError as error:
        if error.code != "confirm_needed":
            raise
        if not _asked(name):
            notice({"status": "cancelled", "code": "confirmation_required"}, error=True)
            return 1
        item = change(name, value, TABLE[name].confirm)
    say(line(item))
    if "follow_up" in item:
        say(FOLLOW_UP_FAILED, error=True)
    return 0


def _owner(data_dir: Path, environment: Mapping[str, str]) -> Settings:
    """The switches as the next start with this environment has them, with the rule that a start
    and a running service hold (``ServiceModels.budget_lacks``)."""
    settings = Settings.open({}, environment, data_dir, stopped=True, only=SWITCHES)
    settings.require(ServiceModels(environment, None).budget_lacks)
    return settings


def _check_next_start(name: str, data_dir: Path, environment: Mapping[str, str]) -> None:
    """Refuse to drop the choice of ``name`` where the next start would lack a price: the
    service that runs does not know what that start is given.

    Raises:
        QuoteMemError: ``price_needed``, and as `Settings.would_be`.
    """
    confirm = TABLE[name].confirm if name in TABLE else None
    then = _owner(data_dir, environment).would_be(name, None, confirm)
    if (refused := ServiceModels(environment, None).budget_lacks(then)) is not None:
        raise refused


def _running(options: argparse.Namespace, url: str, token: str) -> int:
    """The command on the service at ``url``, which holds ``token``."""
    models = options.action is not None and options.name == MODELS
    with ListenerClient(timeout_seconds=MODEL_TEST_SECONDS if models else 30.0) as client:
        target = verify_listener(url, token, client=client)
        headers = {"Authorization": f"Bearer {token}"}
        if options.action is None:
            status = answered(client.get(target + "/agent/status", headers=headers))
            settings = status.get("settings")
            if not isinstance(settings, dict):
                raise QuoteMemError("service_unhealthy", "The service reports no settings: it "
                                    "is another release. Run `quotemem stop`, then `quotemem "
                                    "start`; for a `quotemem serve` you started, stop that one "
                                    "and start the current release")
            for text in cast(list[str], cast(dict[str, object], settings)["lines"]):
                say(text)
            return 0
        later = {"from": "next_start"} if getattr(options, "next_start", False) else {}
        return _change(options, lambda name, value, confirm: answered(client.post(
            target + "/agent/settings", headers=headers,
            json={"name": name, "value": value, "confirm": confirm, **later})))


def _stopped(options: argparse.Namespace, data_dir: Path,
             environment: Mapping[str, str]) -> int:
    """The command on a folder no service holds."""
    if options.action is None:
        for text in Settings.open({}, environment, data_dir, stopped=True).now().lines():
            say(text)
        return 0
    workspace = prepare_data_dir(data_dir)

    def change(name: str, value: str | None, confirm: str | None) -> dict[str, object]:
        with exclusive_owner(workspace):
            settings = followed(_owner(data_dir, environment), workspace)
            return settings.change(name, value, confirm).answer()

    return _change(options, change)


def run_settings(options: argparse.Namespace, environment: Mapping[str, str]) -> int:
    """``quotemem settings``: 0 once it listed or changed, 1 for a question not answered with
    the value.

    Raises:
        QuoteMemError: The refusals of `core.settings.Settings.change`,
            ``schema_invalid`` for a service on another computer, and the refusals of the
            service's check and token (``agent.client``).
    """
    data_dir = (cast(Path | None, options.data_dir)
                or default_data_dir(environment)).expanduser()
    url = service_url(cast(str | None, options.url), environment, data_dir)
    if not on_this_computer(url):
        raise QuoteMemError("schema_invalid", ELSEWHERE)
    if options.action == "set" and options.name == MODELS:
        raise QuoteMemError("schema_invalid", WITH_KEYS)
    if getattr(options, "next_start", False):
        _check_next_start(options.name, data_dir, environment)
    named = options.url is not None or bool(environment.get("QUOTEMEM_URL"))
    if named and service_answers(url) or held(data_dir / "workspace"):
        try:
            return _running(options, url, service_token(url, data_dir, environment, here=True))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise QuoteMemError("service_unreachable", (
                f"A program uses this store, but no service answers at {url}. If the service "
                "listens on another address, name it with --url")) from None
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy",
                                "The service did not finish answering") from None
    return _stopped(options, data_dir, environment)
