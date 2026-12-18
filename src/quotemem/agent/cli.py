"""``quotemem``: serve, check, back up, rebuild and administer an agent store.

``quotemem serve`` runs the service; ``quotemem check`` resolves the same
configuration read-only (it creates, binds and writes nothing), probes both
providers once and prints a JSON report; it exits 1 with ``"ok": false`` on any
failed probe, including a reply from a model other than the configured one
(``model_mismatch``). ``quotemem export`` writes a store's
source journal (a backup and the input of a rebuild) and ``quotemem rebuild``
makes a new store from one within the same release
(``quotemem.agent.rebuild``). ``quotemem repair`` and ``quotemem delete-user`` ask the
running service, authenticated with its token, to repair one user's stopped Add owner or
to erase one user's memories; deletion asks for the user id again unless ``--yes`` is
given. ``quotemem memories`` lists one user's memories with their status and quotes, from
the running service or, when none on this computer answers, read-only from the stopped
store (``quotemem.agent.memories``). ``quotemem open`` asks the running service on this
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
from dataclasses import asdict, replace
from pathlib import Path
from typing import cast, get_args

import httpx
from pydantic import ValidationError

from quotemem.api.interactive_search import SEARCH_PROFILES
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import AddMode, ReviewMode

PLACE_COMMAND = "place"
MODEL_ACTION = "model"
PHONE_COMMAND = "phone"
FORGET_COMMAND = "forget"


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
    for command in (serve, check):
        command.add_argument(
            "--data-dir", type=Path, default=None,
            help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
        )
        command.add_argument("--host", default="127.0.0.1")
        command.add_argument("--port", type=int, default=DEFAULT_PORT,
                             help="0 selects a free port, reported on stdout")
        command.add_argument("--allow-remote", action="store_true",
                             help="Permit a non-loopback --host")
        command.add_argument(
            "--user-id", default=None,
            help="The main user: every request uses it, whatever user it names, unless "
                 "--multi-user (default: $QUOTEMEM_USER_ID, else the one the first start "
                 "chose: the OS user name, else default)",
        )
        command.add_argument(
            "--multi-user", action="store_true",
            help="Keep every user_id a separate user (default: $QUOTEMEM_MULTI_USER, else "
                 "off: one main user)",
        )
        command.add_argument("--default-top-k", type=int, default=10)
        command.add_argument("--request-timeout-seconds", type=float,
                             default=DEFAULT_REQUEST_TIMEOUT)
        command.add_argument("--embedding-dimensions", type=int, choices=(1024, 2048),
                             default=None, help="Vector dimension of a new store (1024)")
        command.add_argument("--add-mode", choices=get_args(AddMode), default=None,
                             help="Add mode of a new store (default: agent)")
        command.add_argument(
            "--privacy-data", choices=("keep", "off"), default=None,
            help="keep: store passwords, keys, tokens, ID and card numbers, email addresses "
                 "and phone numbers as written and let Search find them; off: redact them "
                 "and hide what was kept (default: $QUOTEMEM_PRIVACY_DATA, else the setting "
                 "saved in the data directory, else off); either pins the console's switch",
        )
        command.add_argument(
            "--review", choices=get_args(ReviewMode), default=None,
            help="Review of a new agent store: fast (local rules, no judge model call), "
                 "standard (the targeted judge) or full (the judge model for every new "
                 "memory) (default: $QUOTEMEM_REVIEW, else standard); fixed per store",
        )
    serve.add_argument("--search-profile", choices=SEARCH_PROFILES, default="interactive",
                       help="interactive (default): no model call besides the query "
                            "embedding, compact hits, a deadline; bench: the benchmark Search")
    serve.add_argument("--search-deadline-seconds", type=float, default=2.5,
                       help="The interactive Search deadline (default 2.5)")
    serve.add_argument("--concurrency", choices=("interactive", "bench"), default="interactive",
                       help="interactive (default): Search never waits for an Add")
    export = operations.add_parser(
        "export", help="Write the store's source journal (stop the service first)",
    )
    export.add_argument(
        "--data-dir", type=Path, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    export.add_argument("--out", type=Path, required=True,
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
        "--data-dir", type=Path, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    rebuild = operations.add_parser(
        "rebuild", help="Make a new store from a store or journal of this same release",
    )
    rebuild.add_argument("--from", dest="source", type=Path, required=True,
                         help="A data directory or exported journal from this release")
    rebuild.add_argument("--to", dest="target", type=Path, required=True,
                         help="A new, empty data directory, or this rebuild's unfinished one")
    rebuild.add_argument("--embedding-dimensions", type=int, choices=(1024, 2048),
                         default=None, help="Vector dimension (default: the old store's)")
    rebuild.add_argument("--add-mode", choices=get_args(AddMode), default=None,
                         help="Add mode of the new store (default: agent)")
    rebuild.add_argument("--review", choices=get_args(ReviewMode), default=None,
                         help="Review of the new store: fast, standard or full "
                              "(default: $QUOTEMEM_REVIEW, else standard)")
    rebuild.add_argument("--request-timeout-seconds", type=float,
                         default=DEFAULT_REQUEST_TIMEOUT)
    rebuild.add_argument("--privacy-data", choices=("keep", "off"), default="off",
                         help="keep: the new store keeps the privacy data the old one kept; "
                              "off (default): it is hidden as each Add is replayed")
    rebuild.add_argument("--dry-run", action="store_true",
                         help="Export and print the plan and cost estimate, then stop")
    rebuild.add_argument(
        "--key-file", type=Path, default=None,
        help="The key of a journal file: the exporting data directory's journal.key, or "
             "that data directory",
    )
    rebuild.add_argument(
        "--passphrase-env", default=None, metavar="VAR",
        help="The environment variable holding a journal file's passphrase",
    )
    repair = operations.add_parser(
        "repair", help="Inspect, resume or skip one user's stopped or quarantined Add owner; "
                       "a forget that needs repair runs again first",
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
            "--data-dir", type=Path, default=None,
            help="The service's store directory, for its token file (default: "
                 "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
        )
        command.add_argument("--url", default=None, help=url_help)
        command.add_argument("--timeout-seconds", type=float, default=900.0)
    memories = operations.add_parser(
        "memories", help="List one user's memories (from the service, else the stopped store)",
    )
    memories.add_argument(
        "--data-dir", type=Path, default=None,
        help="The store directory (default: $QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    memories.add_argument("--url", default=None, help=url_help)
    memories.add_argument(
        "--user", default=None,
        help="The user (default: $QUOTEMEM_USER_ID, else the OS user name, else default)",
    )
    memories.add_argument("--status", default="all",
                          choices=("all", "current", "past", "possibly_outdated"))
    memories.add_argument("--limit", type=int, default=None,
                          help="The most memories (default 50; with --html every one)")
    memories.add_argument("--json", action="store_true", help="Print the list response")
    memories.add_argument("--html", type=Path, default=None, metavar="FILE",
                          help="Write one read-only HTML snapshot (mode 0600)")
    console = operations.add_parser(
        "open", help="Open the memory console of the running service in a window",
    )
    console.add_argument(
        "--data-dir", type=Path, default=None,
        help="The service's store directory, for its token file (default: "
             "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)",
    )
    console.add_argument("--url", default=None, help=url_help)
    console.add_argument("--no-window", action="store_true",
                         help="Print the one-time console link instead of opening it")
    console.add_argument("--timeout-seconds", type=float, default=10.0)
    phone = operations.add_parser(PHONE_COMMAND, help="Connect a phone on a private network")
    phone.add_argument("action", choices=(PhoneAction.ON, PhoneAction.OFF,
                                          PhoneAction.STATUS, PhoneAction.PAIR))
    phone.add_argument("--address", help="Private computer address shown by phone status")
    phone.add_argument("--data-dir", type=Path)
    phone.add_argument("--url", help=url_help)
    phone.set_defaults(agent_command=PHONE_COMMAND)
    repair.add_argument("--skip", action="store_true",
                        help="Skip the quarantined cycle instead of resuming its owner "
                             "(a forget that needs repair is run again, never skipped)")
    repair.add_argument("--inspect", action="store_true", help="Only report the owner's state")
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
    for action in (None, Action.INSTALL, Action.REMOVE):
        sub = actions.add_parser(action or "list")
        sub.set_defaults(place_action=action)
        sub.add_argument("--data-dir", type=Path)
        if action is not None:
            sub.add_argument("place")
        if action == Action.INSTALL:
            sub.add_argument("--file", type=Path, help="Install the official ZIP offline")

    cloud = add_cloud_commands(operations, url_help)
    add_import_command(operations, url_help).set_defaults(agent_command="import")
    for name, command in (("serve", serve), ("check", check), ("export", export),
                          ("compact", compact), ("rebuild", rebuild), ("repair", repair),
                          ("delete-user", delete), (FORGET_COMMAND, forget),
                          ("memories", memories), ("open", console)):
        command.set_defaults(agent_command=name)
    cloud.set_defaults(agent_command="cloud")


def _options(options: argparse.Namespace) -> object:
    from quotemem.agent.serve import AgentServeOptions
    from quotemem.agent.settings import default_data_dir
    from quotemem.agent.users import default_user_id, multi_user

    data_dir = cast(Path | None, options.data_dir) or default_data_dir(os.environ)
    resolved = AgentServeOptions(
        data_dir=data_dir.expanduser(), host=cast(str, options.host),
        port=cast(int, options.port),
        default_user_id=cast(str | None, options.user_id) or default_user_id(os.environ),
        multi_user=cast(bool, options.multi_user) or multi_user(os.environ),
        user_configured=bool(cast(str | None, options.user_id)
                             or os.environ.get("QUOTEMEM_USER_ID")),
        default_top_k=cast(int, options.default_top_k),
        request_timeout_seconds=cast(float, options.request_timeout_seconds),
        dimensions=options.embedding_dimensions, add_mode=options.add_mode,
        review=options.review, allow_remote=cast(bool, options.allow_remote),
        privacy_data=None if options.privacy_data is None else options.privacy_data == "keep",
    )
    if options.agent_command != "serve":
        return resolved
    return replace(
        resolved, search_profile=options.search_profile, concurrency=options.concurrency,
        search_deadline_seconds=cast(float, options.search_deadline_seconds),
    )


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
    from quotemem.agent.serve import AgentServeOptions, notice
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
    from quotemem.agent.serve import notice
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
        action = "inspect" if options.inspect else "skip" if options.skip else "resume"
        path, body = "/agent/admin/repair", {"user_id": user_id, "action": action}
    try:
        # The token goes only to a listener that holds it (another user may have the port),
        # on the connection the check proved.
        seconds = cast(float, options.timeout_seconds)
        with ListenerClient(timeout_seconds=seconds) as client:
            target = verify_listener(url, token, timeout_seconds=seconds, client=client)
            response = client.post(target + path, json=body,
                                   headers={"Authorization": f"Bearer {token}"})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise unreachable(url) from None
    except httpx.HTTPError:
        raise QuoteMemError("service_unhealthy", "The service did not finish answering") from None
    try:
        document = response.json()
    except ValueError:
        document = {"code": "invalid_response"}
    ok = response.status_code == 200
    notice({"status": "done" if ok else "failed", "http_status": response.status_code,
            **(document if isinstance(document, dict) else {})}, error=not ok)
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
    from quotemem.agent.tray.command import open_console

    data_dir = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    return open_console(
        data_dir, url=service_url(cast(str | None, options.url), os.environ, data_dir),
        environment=os.environ, window=not cast(bool, options.no_window),
        timeout_seconds=cast(float, options.timeout_seconds),
    )


def _phone(options: argparse.Namespace) -> int:
    from quotemem.agent.client import (
        ListenerClient,
        is_local,
        service_token,
        service_url,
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
        target = verify_listener(url, token, client=client)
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


def _export(options: argparse.Namespace) -> int:
    from quotemem.agent.export import export_store
    from quotemem.agent.journal_key import passphrase_from
    from quotemem.agent.serve import notice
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
    from quotemem.agent.serve import notice
    from quotemem.agent.settings import default_data_dir

    data_dir = cast(Path | None, options.data_dir) or default_data_dir(os.environ)
    # The old release still opens its store: nothing of it changes.
    require_store_release(data_dir)
    done = compact_store(data_dir.expanduser(), os.environ)
    notice({"status": "compacted", "files": [
        {"file": item.name, "bytes_before": item.before, "bytes_after": item.after}
        for item in done]})
    return 0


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
        privacy_data=options.privacy_data == "keep",
    ), os.environ, keys=keys)


def _place(options: argparse.Namespace) -> int:
    from quotemem.agent.places import WATERFRONT, Action, Place, State, listing
    from quotemem.agent.places.local import build, lookup
    from quotemem.agent.serve import notice
    from quotemem.agent.settings import default_data_dir

    if options.place_action == MODEL_ACTION:
        from quotemem.agent.place_models.cli import run_model

        return run_model(options)
    root = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    if options.place_action is None:
        notice(listing(root))
        return 0
    if options.place_action is build:
        row = build(root, options)
        notice(row)
        return int(row["state"] != State.READY)
    pack = lookup(root, options.place)
    if pack is None or not pack.url and options.place_action != Action.REMOVE:
        notice({"error": "built_in" if options.place == WATERFRONT["id"] else "unknown_place"},
               error=True)
        return 1
    source = cast(Path | None, getattr(options, "file", None))
    local = source.expanduser() if source else None
    row = Place(root, pack).change(options.place_action, local=local)
    notice(row)
    expected = State.READY if options.place_action == Action.INSTALL else State.ABSENT
    return int(row["state"] != expected)


def run_agent_command(options: argparse.Namespace) -> int | None:
    """Dispatch ``quotemem``; None for other commands."""
    if getattr(options, "agent_command", None) is None:
        return None
    from quotemem.agent.rebuild import describe_upgrade
    from quotemem.agent.serve import AgentServeOptions, notice, run_agent
    from quotemem.core.platform_files import storage_path

    try:
        if getattr(options, "data_dir", None) is not None:
            options.data_dir = storage_path(options.data_dir)
        if options.agent_command == PLACE_COMMAND:
            return _place(options)
        if options.agent_command == "export":
            return _export(options)
        if options.agent_command == "rebuild":
            return _rebuild(options)
        if options.agent_command == "compact":
            return _compact(options)
        if options.agent_command in {"repair", "delete-user"}:
            return _operator(options)
        if options.agent_command == FORGET_COMMAND:
            from quotemem.agent.forget_cli import run_forget

            return run_forget(options, memories_user(cast(str | None, options.user), os.environ))
        if options.agent_command == "memories":
            return _memories(options)
        if options.agent_command == PHONE_COMMAND:
            return _phone(options)
        if options.agent_command == "open":
            return _open(options)
        if options.agent_command == "import":
            from quotemem.agent.import_cli import run_import

            return run_import(options)
        if options.agent_command == "cloud":
            from quotemem.cloud.cli import run_cloud

            return run_cloud(options)
        resolved = _options(options)
        assert isinstance(resolved, AgentServeOptions)
        if options.agent_command == "check":
            return check(resolved, os.environ)
        return run_agent(resolved, os.environ)
    except (QuoteMemError, ValidationError, OSError, httpx.HTTPError) as error:
        detail: dict[str, object] = {"status": "failed", "code": (
            error.code if isinstance(error, QuoteMemError) else "configuration_failed"
        )}
        if isinstance(error, QuoteMemError):
            # Agent configuration messages name variables and fixes, never values.
            detail["message"] = str(error)
            detail.update(describe_upgrade(error.code) or {})
        notice(detail, error=True)
        return 1

