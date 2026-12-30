"""``quotemem``: serve, check, back up, rebuild and administer an agent store.

``quotemem serve`` runs the service; ``quotemem check`` resolves the same
configuration read-only (it creates, binds and writes nothing), probes both
providers once and prints a JSON report; it exits 1 with ``"ok": false`` on any
failed probe, including a reply from a model other than the configured one
(``model_mismatch``). ``quotemem export`` writes a store's
source journal (a backup and the input of a rebuild) and ``quotemem rebuild``
makes a new store from one this release opens
(``quotemem.agent.rebuild``). ``quotemem repair`` and ``quotemem delete-user`` ask the
running service, authenticated with its token, to repair one user's stopped Add owner or
to erase one user's memories; deletion asks for the user id again unless ``--yes`` is
given. ``quotemem memories`` lists one user's memories with their status and quotes, from
the running service or, when none on this computer answers, read-only from the stopped
store (``quotemem.agent.memories``). ``quotemem report`` writes what the log of the service says
into a text file for whoever repairs the program (``quotemem.core.service_log``); it needs no
running service, and the person sends the file. ``quotemem open`` asks the running service on this
computer for a one-time link to its memory console and opens it in a window
(``quotemem.agent.tray.command``); it never starts a service. These four find the service
and its token as the plugins do (``quotemem.agent.client``): ``--url``, else
``QUOTEMEM_URL``, else the address the running service recorded in
``<data-dir>/service.json``, else ``http://127.0.0.1:28765``; ``QUOTEMEM_TOKEN``, then
``QUOTEMEM_TOKEN_FILE``, then, for a service on this computer, ``<data-dir>/token``.
For ``memories`` the user is ``--user``, else the user the plugins store under
(``quotemem.agent.users``: ``QUOTEMEM_USER_ID``, else the name ``quotemem setup`` saved, else the
OS account name, else ``default``), which is also the default user of ``quotemem serve``.
``--json`` prints the list, ``--html FILE`` writes one self-contained page. Keys and tokens
come only from the environment, the file ``QUOTEMEM_TOKEN_FILE`` names or the data directory,
and are never printed.

``quotemem settings`` lists the switches and changes them, on the running service of this
computer or in a stopped data folder (``quotemem.agent.settings_cli``).

``quotemem remove-kept`` counts the privacy data that Off only hides, and removes it for good
once that is confirmed (``quotemem.agent.removal_cli``).

``quotemem import <host>`` previews a tool's past conversations and, once confirmed, has the
running service import them as a background job (``quotemem.agent.import_cli``).

``quotemem cloud ...`` keeps an end-to-end encrypted copy of the store in a folder the user
picks, through the running service, and restores it on another computer
(``quotemem.cloud.cli``).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import cast, get_args

import httpx
from pydantic import ValidationError

from quotemem.core.arguments import path_word, wait_seconds
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import AddMode, ReviewMode
from quotemem.core.settings_table import ON, SWITCH, TABLE, read_start
from quotemem.core.storage_faults import storage_fault
from quotemem.core.terminal import notice

PLACE_COMMAND = "place"
MODEL_ACTION = "model"
PHONE_COMMAND = "phone"
SETTINGS_COMMAND = "settings"
REMOVAL_COMMAND = "remove-kept"
FORGET_COMMAND = "forget"


def _add_start_flags(command: argparse.ArgumentParser) -> None:
    """The flags of the settings (``core.settings_table``), each taken as text for the one
    parser of a start; a flag that turns something on may stand alone."""
    for setting in TABLE.values():
        if not setting.flag:
            continue
        other = " or ".join(f"${name}" for name in setting.variables)
        default = setting.default or setting.otherwise.replace("`", "")
        alone = setting.values is SWITCH
        command.add_argument(
            setting.flag, dest=setting.name, metavar="VALUE", nargs="?" if alone else None,
            const=ON if alone else None,
            help=f"{setting.doc} It takes {setting.words} "
                 f"(default: {f'{other}, else ' if other else ''}{default})")


def add_agent_commands(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
) -> None:
    """Register the ``quotemem`` subcommands."""
    from quotemem.agent.address import DEFAULT_PORT
    from quotemem.agent.console.phone import PhoneAction
    from quotemem.agent.serve import DEFAULT_REQUEST_TIMEOUT

    url_help = (f"The service (default: $QUOTEMEM_URL, else the address the running service "
                f"recorded in <data-dir>/service.json, else http://127.0.0.1:{DEFAULT_PORT})")

    operations = commands
    serve = operations.add_parser(
        "serve", help="Serve one agent memory store (provider keys only from the environment)",
    )
    check = operations.add_parser("check", help="Check configuration and probe the providers")
    check.add_argument("--store-only", action="store_true",
                       help="Check the stored schema without contacting providers")
    for command in (serve, check):
        _add_start_flags(command)
    inspect = operations.add_parser(
        "format", help="Show the store format and upgrade space or undo a pending upgrade",
    )
    inspect.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    inspect.add_argument("--undo", action="store_true",
                         help="Restore the saved store before an upgrade is accepted")
    inspect.add_argument("--json", action="store_true", help="Print the result as JSON")
    inspect.set_defaults(agent_command="format")
    export = operations.add_parser(
        "export", help="Write the store's source journal (stop the service first)",
    )
    export.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    export.add_argument("--out", type=path_word, required=True,
                        help="A new journal file (JSON Lines, mode 0600); never replaced")
    export.add_argument(
        "--passphrase-env", default=None, metavar="VAR",
        help="Seal forgotten statements with a key derived from the passphrase in this "
             "environment variable (default: the key in <data dir>/journal.key)",
    )
    compact = operations.add_parser(
        "compact", help="Rewrite the stopped store without the free pages that may keep "
                        "deleted words (stop the service first)",
    )
    compact.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    report = operations.add_parser(
        "report", help="Write a report file about what the service did and what failed; you "
                       "send it yourself",
    )
    report.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    report.add_argument("--out", type=path_word, default=None, metavar="FILE",
                        help="Where to write it (default: quotemem-report-<today>.txt in this "
                             "folder; - for standard output)")
    rebuild = operations.add_parser(
        "rebuild", help="Make a new store from one this release opens, or from a journal it wrote",
    )
    rebuild.add_argument("--from", dest="source", type=path_word, required=True,
                         help="A data directory, or a journal that this release exported")
    rebuild.add_argument("--to", dest="target", type=path_word, required=True,
                         help="A new, empty data directory, or this rebuild's unfinished one")
    rebuild.add_argument("--embedding-dimensions", type=int, choices=(1024, 2048),
                         default=None, help="Vector dimension (default: the old store's)")
    rebuild.add_argument("--add-mode", choices=get_args(AddMode), default=None,
                         help="Add mode of the new store (default: the old store's)")
    rebuild.add_argument("--review", choices=get_args(ReviewMode), default=None,
                         help="Review of the new store: fast, standard or full "
                              "(default: $QUOTEMEM_REVIEW, else the old store's)")
    rebuild.add_argument("--request-timeout-seconds", type=wait_seconds,
                         default=DEFAULT_REQUEST_TIMEOUT)
    rebuild.add_argument("--privacy-data", choices=("keep", "off"), default=None,
                         help="off: leave out the privacy data the old store kept, for good; "
                              "keep: show it in the new one (default: as in the old one, and "
                              "what is hidden there goes along, hidden)")
    rebuild.add_argument("--dry-run", action="store_true",
                         help="Export and print the plan and cost estimate, then stop")
    rebuild.add_argument(
        "--key-file", type=path_word, default=None,
        help="The key of a journal file: the exporting data directory's journal.key, or "
             "that data directory",
    )
    rebuild.add_argument(
        "--passphrase-env", default=None, metavar="VAR",
        help="The environment variable holding a journal file's passphrase",
    )
    repair = operations.add_parser(
        "repair", help="Resume a user's stopped Add or inspect it with --inspect",
    )
    delete = operations.add_parser(
        "delete-user", help="Erase one user's memories and sources from the running service",
    )
    forget = operations.add_parser(
        FORGET_COMMAND, help="Forget selected memories or a conversation")
    form = forget.add_mutually_exclusive_group(required=True)
    form.add_argument("--id", dest="memory_ids", action="append", metavar="ID",
                      help="Memory id (repeat for up to 100 memories)")
    form.add_argument("--conversation", metavar="HANDLE", help="Conversation from /memory/sessions")
    form.add_argument("--statement", metavar="TEXT", help="Describe the memory to forget")
    forget.add_argument("--user", "--user-id", help="Same default as quotemem memories")
    for command in (repair, delete):
        command.add_argument("--user-id", required=True)
    for command in (repair, delete, forget):
        command.add_argument(
            "--data-dir", type=path_word, default=None,
            help="The service's store directory, for its token file (default: "
                 "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
        )
        command.add_argument("--url", default=None, help=url_help)
        command.add_argument("--timeout-seconds", type=wait_seconds, default=900.0)
    memories = operations.add_parser(
        "memories", help="List one user's memories (from the service, else the stopped store)",
    )
    memories.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    memories.add_argument("--url", default=None, help=url_help)
    memories.add_argument("--missed-people", action="store_true", help=argparse.SUPPRESS)
    memories.add_argument(
        "--user", default=None,
        help="The user (default: $QUOTEMEM_USER_ID, else the name quotemem setup saved, else "
             "the OS user name, else default)",
    )
    memories.add_argument("--status", default="all",
                          choices=("all", "current", "past", "possibly_outdated"))
    memories.add_argument("--limit", type=int, default=None,
                          help="The most memories (default 50; with --html every one)")
    memories.add_argument("--json", action="store_true", help="Print the list response")
    memories.add_argument("--html", type=path_word, default=None, metavar="FILE",
                          help="Write one read-only HTML snapshot (mode 0600)")
    console = operations.add_parser(
        "open", help="Open the memory console of the running service in a window",
    )
    console.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The service's store directory, for its token file (default: "
             "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    console.add_argument("--url", default=None, help=url_help)
    console.add_argument("--no-window", action="store_true",
                         help="Print the one-time console link instead of opening it")
    console.add_argument("--timeout-seconds", type=wait_seconds, default=10.0)

    sample = operations.add_parser(
        "sample", help="Open demo mode with its own data and local search",
        description="Open demo mode on this computer. The sample has its own folder and "
                    "uses a local model for search. No key needed. Stop it with Ctrl+C.",
    )
    sample.add_argument("action", nargs="?", choices=["clear"],
                        help="Erase all demo data, changes and downloaded model files")
    sample.add_argument("--data-dir", type=path_word,
                        help="Demo folder only (default: ~/.quotemem-demo)")
    sample.add_argument("--yes", action="store_true", help="Clear without asking")
    sample.add_argument("--no-window", action="store_true",
                        help="Print the one-time link instead of opening it")
    sample.add_argument("--port", type=int, default=0, help="Loopback port (default: automatic)")
    sample.add_argument("--from-setup", action="store_true", help=argparse.SUPPRESS)
    sample.set_defaults(agent_command="sample")
    phone = operations.add_parser(PHONE_COMMAND, help="Connect a phone on a private network")
    phone.add_argument("action", choices=(PhoneAction.ON, PhoneAction.OFF,
                                          PhoneAction.STATUS, PhoneAction.PAIR))
    phone.add_argument("--address", help="Private computer address shown by phone status")
    phone.add_argument("--data-dir", type=path_word)
    phone.add_argument("--url", help=url_help)
    phone.set_defaults(agent_command=PHONE_COMMAND)
    from quotemem.agent.settings_cli import add_settings_command

    add_settings_command(operations, url_help).set_defaults(agent_command=SETTINGS_COMMAND)
    from quotemem.agent.removal_cli import add_removal_command

    add_removal_command(operations, url_help).set_defaults(agent_command=REMOVAL_COMMAND)
    repair.add_argument(
        "--inspect", action="store_true", help="Show the Add's state without resuming it",
    )
    delete.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    from quotemem.agent.import_cli import add_import_command
    from quotemem.agent.places import Action
    from quotemem.cloud.cli import add_cloud_commands

    place = operations.add_parser(PLACE_COMMAND, help="Manage local Parallel City data")
    place.set_defaults(agent_command=PLACE_COMMAND)
    from quotemem.agent.places.local import add_build

    actions = place.add_subparsers(required=True)
    add_build(actions.add_parser("build", help="Build a local square from OpenStreetMap"))
    from quotemem.agent.place_models.cli import add_model_commands

    model = actions.add_parser("model", help="3D models of places from your own photos")
    model.set_defaults(place_action=MODEL_ACTION)
    add_model_commands(model, url_help)
    for action, does in ((None, "List the places with their sizes"),
                         (Action.INSTALL, "Download and install a place"),
                         (Action.REMOVE, "Remove a place's files from this computer")):
        sub = actions.add_parser(action or "list", help=does)
        sub.set_defaults(place_action=action)
        sub.add_argument("--data-dir", type=path_word)
        if action is not None:
            sub.add_argument("place")
        if action == Action.INSTALL:
            sub.add_argument("--file", type=path_word, help="Install the official ZIP offline")

    cloud = add_cloud_commands(operations, url_help)
    add_import_command(operations, url_help).set_defaults(agent_command="import")
    for name, command in (("serve", serve), ("check", check), ("export", export),
                          ("compact", compact), ("report", report), ("rebuild", rebuild),
                          ("repair", repair),
                          ("delete-user", delete), (FORGET_COMMAND, forget),
                          ("memories", memories), ("open", console)):
        command.set_defaults(agent_command=name)
    cloud.set_defaults(agent_command="cloud")


def _flags(options: argparse.Namespace) -> dict[str, str | None]:
    return {name: cast(str | None, getattr(options, name))
            for name, setting in TABLE.items() if setting.flag}


def _options(options: argparse.Namespace) -> object:
    from quotemem.agent.serve import options_of

    return options_of(read_start(_flags(options), os.environ), os.environ)


def _start_folder(options: argparse.Namespace) -> Path:
    """Resolve the store location before reading model settings."""
    from quotemem.agent.demo_control import check_folder
    from quotemem.agent.serve import data_dir_of

    start = read_start(_flags(options), os.environ, only=("data_dir",))
    folder = data_dir_of(start, os.environ)
    check_folder(folder, demo=False)
    return folder


def _serve(options: argparse.Namespace) -> int:
    """Run the service. A start that a setting refuses is told in the log its folder has."""
    from quotemem.agent.serve import AgentServeOptions, run_agent
    from quotemem.core import service_log

    folder = _start_folder(options)
    with service_log.installed(data_dir=folder):
        try:
            resolved = _options(options)
        except QuoteMemError:
            from quotemem.agent.export import check_store_release

            check_store_release(folder)
            raise
    assert isinstance(resolved, AgentServeOptions)
    return run_agent(resolved, os.environ)


def check(
    options: object, environment: Mapping[str, str], *,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Probe both providers once, read-only, and print the report; 0 only when all passed.

    Args:
        options: The resolved ``AgentServeOptions``.
        environment: Provider and token variables.
        transport: A provider transport replacing the network (tests).
    """
    from quotemem.agent.serve import AgentServeOptions
    from quotemem.agent.serve import check as check_store

    assert isinstance(options, AgentServeOptions)
    report = check_store(options, environment, transport=transport)
    notice(report)
    return 0 if report["ok"] else 1


def _operator(options: argparse.Namespace) -> int:
    """``repair`` and ``delete-user``: one authenticated call to the running service."""
    from quotemem.agent.client import (
        ListenerClient,
        service_token,
        service_url,
        unreachable,
        verify_listener,
    )
    from quotemem.agent.failures import refusal_in_words
    from quotemem.agent.settings import default_data_dir

    user_id = cast(str, options.user_id)
    data_dir = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    url = service_url(cast(str | None, options.url), os.environ, data_dir)
    token = service_token(url, data_dir, os.environ)
    if options.agent_command == "delete-user":
        if not options.yes:
            print(f"This erases every memory and source of user {user_id!r}; it cannot be "
                  "undone.\nType the user id to confirm: ", end="", file=sys.stderr, flush=True)
            if sys.stdin.readline().strip() != user_id:
                notice({"status": "cancelled", "code": "confirmation_required"}, error=True)
                return 1
        path, body = "/agent/admin/delete-user", {"user_id": user_id, "confirm": user_id}
    else:
        action = "inspect" if options.inspect else "resume"
        path, body = "/agent/admin/repair", {"user_id": user_id, "action": action}
    try:
        # The token goes only to a listener that holds it (another user may have the port),
        # on the connection the check proved.
        seconds = cast(float, options.timeout_seconds)
        with ListenerClient(timeout_seconds=seconds) as client:
            target = verify_listener(url, token, folder=data_dir, timeout_seconds=seconds,
                                     client=client)
            response = client.post(target + path, json=body,
                                   headers={"Authorization": f"Bearer {token}"})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise unreachable(url, data_dir) from None
    except httpx.HTTPError:
        then = "" if options.agent_command == "repair" else (
            ". A deletion that began goes on, also after a restart. "
            "Run the same command again until it says done")
        raise QuoteMemError("service_unhealthy",
                            f"The service did not finish answering{then}") from None
    try:
        document = response.json()
    except ValueError:
        document = {"code": "invalid_response"}
    ok = response.status_code == 200
    answer = cast(dict[str, object], document) if isinstance(document, dict) else {}
    notice({"status": "done" if ok else "failed", "http_status": response.status_code,
            **(answer if ok else refusal_in_words(answer, response.status_code))}, error=not ok)
    return 0 if ok else 1


def memories_user(user: str | None, environment: Mapping[str, str]) -> str:
    """The user ``quotemem memories`` lists: ``--user``, else the user the plugins store under
    (``quotemem.agent.users.plugin_user_id``)."""
    from quotemem.agent.users import plugin_user_id

    return user or plugin_user_id(environment)


def _memories(options: argparse.Namespace) -> int:
    from quotemem.agent.client import service_url
    from quotemem.agent.memories import run_memories
    from quotemem.agent.settings import default_data_dir

    data_dir = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    html = cast(Path | None, options.html)
    if options.missed_people:
        from quotemem.agent.rebuild import missed_people

        missed_people(data_dir, service_url(options.url, os.environ, data_dir), os.environ)
        return 0
    return run_memories(
        data_dir, url=service_url(cast(str | None, options.url), os.environ, data_dir),
        user_id=memories_user(cast(str | None, options.user), os.environ),
        status=cast(str, options.status),
        limit=cast(int | None, options.limit), as_json=cast(bool, options.json),
        html_path=None if html is None else html.expanduser(), environment=os.environ,
    )


def _open(options: argparse.Namespace) -> int:
    from quotemem.agent.client import service_url
    from quotemem.agent.settings import default_data_dir
    from quotemem.agent.tray.command import open_console, show_console_link

    environment = os.environ
    window = not options.no_window
    if options.agent_command == "sample":
        from quotemem.agent.demo_control import default_folder, installation
        from quotemem.agent.sample import run_sample

        clear = options.action == "clear"
        if clear and options.from_setup:
            print("Close setup before clearing demo data.", file=sys.stderr)
            return 2
        if options.yes and not clear:
            print("Use --yes only with 'quotemem sample clear'.", file=sys.stderr)
            return 2
        expected = None
        if clear and not options.yes:
            expected = installation((options.data_dir or default_folder()).expanduser()) or ""
            print("Clear all demo memories, quotes, people, photos, changes, the demo key and "
                  "downloaded model? Keep the passphrase for exported demos. "
                  "Your own memories stay untouched. [y/N] ",
                  file=sys.stderr, end="", flush=True)
            if sys.stdin is None or sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                print("Demo data kept.")
                return 0
        if not clear and not options.from_setup:
            print("Demo mode keeps sample memories separate. Local search needs a one-time "
                  "download of about 667 MB.", file=sys.stderr)

        def report(answer: dict[str, object]) -> None:
            if answer["status"] == "opened":
                print("Demo mode is open. Press Ctrl+C here to stop it.", flush=True)
            else:
                notice(answer)

        def show(link: str) -> None:
            show_console_link(link, environment=environment,
                              window=window and not options.from_setup, say=report)

        result = run_sample(port=options.port, setup=options.from_setup, show=show,
                            environment=environment, data_dir=options.data_dir,
                            clear=clear, yes=clear, expected=expected)
        if clear and result == 0:
            print("Demo data cleared. Your own memories are unchanged.")
        return result

    data_dir = (cast(Path | None, options.data_dir) or default_data_dir(environment)).expanduser()
    from quotemem.agent.demo_control import check_folder

    check_folder(data_dir, demo=False)
    return open_console(
        data_dir, url=service_url(cast(str | None, options.url), environment, data_dir),
        environment=environment, window=window,
        timeout_seconds=cast(float, options.timeout_seconds),
    )


def _phone(options: argparse.Namespace) -> int:
    from quotemem.agent.client import (
        ListenerClient,
        is_local,
        service_token,
        service_url,
        unreachable,
        verify_listener,
    )
    from quotemem.agent.console.phone import PhoneAction
    from quotemem.agent.settings import default_data_dir
    from quotemem.agent.tray.command import CONSOLE_CODE_ROUTE

    data = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    url = service_url(cast(str | None, options.url), os.environ, data)
    if not is_local(url):
        raise QuoteMemError("schema_invalid", "Use the service on this computer")
    action = PhoneAction(options.action)
    if action == PhoneAction.PAIR and not sys.stdout.isatty():
        raise QuoteMemError("schema_invalid", "Use an interactive terminal for the QR code")
    token = service_token(url, data, os.environ)
    with ListenerClient(timeout_seconds=20) as client:
        try:
            target = verify_listener(url, token, folder=data, client=client)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise unreachable(url, data) from None
        response = client.post(target + CONSOLE_CODE_ROUTE, json={},
                               headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        base = target + "/console/api/"
        session = client.post(base + "session", json={"code": response.json()["code"]})
        session.raise_for_status()
        client.headers["x-quotemem-console"] = session.json()["key"]
        try:
            response = client.post(base + "phone", json={
                "action": action, "address": cast(str | None, options.address)})
            response.raise_for_status()
            result = response.json()
        finally:
            client.post(base + "logout", json={})
    if result["active"]:
        print("Phone on", result["host"])
        print("Certificate SHA-256", result["fingerprint"])
        for device in result["devices"]:
            print(device["browser"], "last seen", device["last"])
        if action in (PhoneAction.ON, PhoneAction.PAIR) and sys.stdout.isatty():
            import segno

            print("On a trusted network, check the address and scan within two minutes.")
            segno.make_qr(result["link"]).terminal(compact=True)
        return 0
    print("Phone paused" if result["enabled"] else "Phone off")
    if not result["addresses"]:
        print("No eligible private network. Check for a public network or hotspot.")
    elif action != PhoneAction.OFF:
        print("Use phone on --address with one of", *result["addresses"])
    return int(action in (PhoneAction.ON, PhoneAction.PAIR))


def _format(options: argparse.Namespace) -> int:
    from quotemem.agent.settings import default_data_dir
    from quotemem.store.forms import report

    folder = cast(Path | None, options.data_dir) or default_data_dir(os.environ)
    if options.undo:
        from quotemem.store.upgrade import undo

        result = undo(folder)
    else:
        result = report(folder)
    if options.json:
        notice(result)
    else:
        print(f"Store format {result['form']} ({result['state']}). "
              f"This version writes format {result['newest']}. "
              f"Upgrade needs {result['needs_bytes']} bytes, {result['free_bytes']} free.")
        if result["undo"]:
            print("An upgrade is pending. Use --undo to restore the earlier store.")
    return 0 if result["state"] in {"current", "older", "empty"} else 2


def _export(options: argparse.Namespace) -> int:
    from quotemem.agent.export import export_store
    from quotemem.agent.journal_key import passphrase_from
    from quotemem.agent.settings import default_data_dir

    data_dir = cast(Path | None, options.data_dir) or default_data_dir(os.environ)
    variable = cast(str | None, options.passphrase_env)
    result = export_store(
        data_dir.expanduser(), cast(Path, options.out).expanduser(),
        passphrase=None if variable is None else passphrase_from(os.environ, variable),
        environment=os.environ,
    )
    notice({"status": "exported", "out": str(options.out), "sha256": result.end.sha256,
            **result.end.counts.model_dump(), "skipped": asdict(result.skips),
            "photos": result.photos, "models": result.models,
            **({"photos_left_out": result.photos_left_out} if result.photos_left_out else {}),
            **({"photos_file": f"{options.out}.photos"} if result.photos else {}),
            "key_id": result.key_id,
            "key": f"passphrase in {variable}" if result.key_file is None
            else str(result.key_file),
            "restore_with": f"--passphrase-env {variable}" if result.key_file is None
            else f"--key-file {result.key_file}"})
    return 0


def _compact(options: argparse.Namespace) -> int:
    from quotemem.agent.compact import compact_store
    from quotemem.agent.export import require_store_release
    from quotemem.agent.settings import default_data_dir

    data_dir = cast(Path | None, options.data_dir) or default_data_dir(os.environ)
    require_store_release(data_dir)
    done = compact_store(data_dir.expanduser(), os.environ)
    notice({"status": "compacted", "files": [
        {"file": item.name, "bytes_before": item.before, "bytes_after": item.after}
        for item in done]})
    return 0


def _report(options: argparse.Namespace) -> int:
    from quotemem.agent.memories import write_private
    from quotemem.agent.settings import default_data_dir
    from quotemem.core import service_log

    data_dir = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    try:
        text = service_log.report(data_dir)
    except OSError as error:
        return _no_report(f"The log of {data_dir} could not be read", error,
                          "Name another data folder with --data-dir <folder>.")
    out = (cast(Path | None, options.out) or Path(service_log.report_name())).expanduser()
    if out == Path("-"):
        print(text, end="")
        return 0
    try:
        write_private(out, text)
    except OSError as error:
        return _no_report(f"The report could not be written to {out.absolute()}", error,
                          "Name another file with --out <file>, or print it with --out -.")
    notice({"status": "report_written", "file": str(out.absolute()), "next": (
        "Nothing was sent. Read the file, then attach it to an issue at "
        f"{service_log.ISSUES_URL} . An issue on GitHub is public.")})
    return 0


def _no_report(what: str, error: OSError, repair: str) -> int:
    reason = error.strerror or type(error).__name__
    notice({"status": "failed", "code": "report_failed",
            "message": f"{what} ({reason}). {repair}"}, error=True)
    return 1


def _rebuild(options: argparse.Namespace) -> int:
    from quotemem.agent.journal_key import KeySource, passphrase_from
    from quotemem.agent.rebuild import RebuildOptions, run_rebuild

    variable = cast(str | None, options.passphrase_env)
    keys = KeySource(
        key_file=cast(Path | None, options.key_file),
        passphrase=None if variable is None else passphrase_from(os.environ, variable),
        passphrase_variable=variable,
    )
    return run_rebuild(RebuildOptions(
        source=cast(Path, options.source), target=cast(Path, options.target),
        dimensions=options.embedding_dimensions, add_mode=options.add_mode,
        review=options.review, dry_run=cast(bool, options.dry_run),
        request_timeout_seconds=cast(float, options.request_timeout_seconds),
        privacy_data=options.privacy_data,
    ), os.environ, keys=keys)


def _place(options: argparse.Namespace) -> int:
    from quotemem.agent.failures import place_row
    from quotemem.agent.places import WATERFRONT, Action, Place, State, listing
    from quotemem.agent.places.local import build, lookup
    from quotemem.agent.settings import default_data_dir

    if options.place_action == MODEL_ACTION:
        from quotemem.agent.place_models.cli import run_model

        return run_model(options)
    root = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    if options.place_action is None:
        notice(listing(root))
        return 0
    if options.place_action is build:
        row = place_row(build(root, options))
        notice(row)
        return int(row["state"] != State.READY)
    pack = lookup(root, options.place)
    if pack is not None and pack.bundled:
        raise QuoteMemError("built_in", "This place comes with QuoteMem")
    if pack is None or not pack.url and options.place_action != Action.REMOVE:
        raise QuoteMemError("built_in", "The waterfront is built in, always there") if (
            options.place == WATERFRONT["id"]) else QuoteMemError(
            "invalid_request",
            "There is no place of this name. `quotemem place list` names them")
    source = cast(Path | None, getattr(options, "file", None))
    local = source.expanduser() if source else None
    row = place_row(Place(root, pack).change(options.place_action, local=local))
    notice(row)
    expected = State.READY if options.place_action == Action.INSTALL else State.ABSENT
    return int(row["state"] != expected)


def run_agent_command(options: argparse.Namespace) -> int | None:
    """Dispatch ``quotemem``; None for other commands."""
    if getattr(options, "agent_command", None) is None:
        return None
    from quotemem.agent.failures import failure_line
    from quotemem.agent.serve import AgentServeOptions
    from quotemem.core.platform_files import storage_path

    try:
        if isinstance(data_dir := getattr(options, "data_dir", None), Path):
            options.data_dir = storage_path(data_dir)
        if options.agent_command == PLACE_COMMAND:
            return _place(options)
        if options.agent_command == "format":
            return _format(options)
        if options.agent_command == "export":
            return _export(options)
        if options.agent_command == "rebuild":
            return _rebuild(options)
        if options.agent_command == "compact":
            return _compact(options)
        if options.agent_command == "report":
            return _report(options)
        if options.agent_command in {"repair", "delete-user"}:
            return _operator(options)
        if options.agent_command == FORGET_COMMAND:
            from quotemem.agent.forget_cli import run_forget

            return run_forget(options, memories_user(cast(str | None, options.user), os.environ))
        if options.agent_command == "memories":
            return _memories(options)
        if options.agent_command == PHONE_COMMAND:
            return _phone(options)
        if options.agent_command in ("open", "sample"):
            return _open(options)
        if options.agent_command == SETTINGS_COMMAND:
            from quotemem.agent.settings_cli import run_settings

            return run_settings(options, os.environ)
        if options.agent_command == REMOVAL_COMMAND:
            from quotemem.agent.removal_cli import run_removal

            return run_removal(options, os.environ)
        if options.agent_command == "import":
            from quotemem.agent.import_cli import run_import

            return run_import(options)
        if options.agent_command == "cloud":
            from quotemem.cloud.cli import run_cloud

            return run_cloud(options)
        if options.agent_command == "check":
            if options.store_only:
                from quotemem.agent.export import check_store_release

                check_store_release(_start_folder(options))
                return 0
            resolved = _options(options)
            assert isinstance(resolved, AgentServeOptions)
            return check(resolved, os.environ)
        return _serve(options)
    except Exception as error:
        if storage_fault(error) is None and not isinstance(
                error, QuoteMemError | ValidationError | OSError | httpx.HTTPError):
            raise
        notice(failure_line(error), error=True)
        return 1

