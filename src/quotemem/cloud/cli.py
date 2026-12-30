"""``quotemem cloud ...``: the cloud copy from the command line.

Every command but ``restore`` calls the running service as ``quotemem repair`` does: it
finds the service and its token (``--url``, ``QUOTEMEM_URL``, the recorded address, the
default; ``QUOTEMEM_TOKEN``, ``QUOTEMEM_TOKEN_FILE``, ``<data-dir>/token``), checks that the
listener holds the token, then sends the action to ``/agent/cloud/<action>``. Output is for
people on stdout (``--json`` prints the service's answer where offered); a failure prints
one JSON notice to stderr and exits 1. ``status`` without a running service reads the
cloud settings read-only. ``restore`` runs offline (``quotemem.cloud.restore``).

The 24 words are printed once by ``enable`` and ``recovery``; typed words are read from
standard input and never echoed, logged or sent anywhere but to this computer's service.
Protected actions read an approval code from the person using the CLI. The service displays
the code on its own terminal or sends it to the tray.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Final, cast

import httpx

from quotemem.cloud.formats import CloudError
from quotemem.cloud.remote import Server
from quotemem.cloud.restore import RestoreOptions, human_size, local_time, restore
from quotemem.cloud.state import CloudFiles
from quotemem.core.arguments import path_word, wait_seconds
from quotemem.core.errors import QuoteMemError, in_words
from quotemem.core.terminal import notice, printable, say

SETUP = "setup"
RESTORE = "restore"
FREQUENCIES: Final = {"manual": "only when you run quotemem cloud sync",
                      "15min": "every 15 minutes", "hourly": "every hour",
                      "daily": "every day"}
WAIT_LINES: Final = {
    "forget_open": "a forget is running; the copy waits until it finishes",
    "scrub_pending": "a forget's cleanup is still running",
    "add_open": "waiting for a memory that is being saved (at most 30 minutes)",
    "folder_unavailable": "the folder or the server is not available; connect the disk or drive, "
                          "or check the network",
    "store_starting": "the memory service is starting",
}
SYNC_WAIT_SECONDS: Final = 3600.0
RETRY_LINE: Final = "the last try failed; it is tried again soon"
PHASES: Final = {"snapshot": "Reading the store", "commit": "Finishing",
                 "purge": "Deleting older copies"}
WORDS_HEAD: Final = ("Your recovery key. Write these 24 words on paper, in order, and keep it "
                     "safe:")
WORDS_FOOT: Final = ("QuoteMem does not keep these words. Without them nobody can open the copy, "
                     "not even you.")


def add_cloud_commands(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
    url_help: str,
) -> argparse.ArgumentParser:
    """Register ``quotemem cloud`` and its subcommands; returns the ``cloud`` parser."""
    cloud = commands.add_parser(
        "cloud", help="Keep an end-to-end encrypted copy of the store in a folder you choose")
    actions = cloud.add_subparsers(dest="cloud_command", required=True)

    def command(name: str, help_: str, *, timeout: float = 30.0) -> argparse.ArgumentParser:
        parser = actions.add_parser(name, help=help_)
        parser.add_argument(
            "--data-dir", type=path_word, default=None,
            help="The service's store directory (default: $QUOTEMEM_DATA_DIR or "
                 "~/.local/share/quotemem)")
        parser.add_argument("--url", default=None, help=url_help)
        parser.add_argument("--timeout-seconds", type=wait_seconds, default=timeout)
        return parser

    command("status", "Show the cloud copy's state").add_argument(
        "--json", action="store_true", help="Print the status document")
    enable = command("enable", "Turn the cloud copy on (shows your 24-word recovery key)")
    enable.add_argument("--folder", type=path_word, required=True,
                        help="The folder that holds the copy (an external disk, a network "
                             "drive, a folder a cloud drive syncs)")
    enable.add_argument("--frequency", choices=tuple(FREQUENCIES), default="hourly")
    setup = command(SETUP, "Use a QuoteMem server")
    setup.add_argument("--invite", required=True, help="Invitation code, or - for hidden input")
    setup.add_argument("--frequency", choices=tuple(FREQUENCIES), default="hourly")
    sync = command("sync", "Copy now")
    sync.add_argument("--wait", action="store_true", help="Wait until the copy is up to date")
    sync.add_argument("--wait-seconds", type=wait_seconds, default=SYNC_WAIT_SECONDS,
                      help="How long --wait waits for the copy (default: one hour)")
    command("frequency", "Set how often the copy is made").add_argument(
        "mode", choices=tuple(FREQUENCIES))
    command("pause", "Pause copying (a forget still deletes the copy at once)")
    command("resume", "Resume copying")
    command("recovery", "Replace the recovery key (the copy is made again under a new key)")
    command("verify", "Check that your recovery words open the copy")
    command("reupload", "Make a new copy in the configured folder when needed")
    disable = command("disable", "Turn the cloud copy off and delete the copy",
                      timeout=600.0)
    disable.add_argument("--keep-copy", action="store_true",
                         help="Keep the copy in the folder (only when the folder is "
                              "unavailable, another computer keeps the copy, or the copy "
                              "cannot be deleted)")
    disable.add_argument("--yes", action="store_true",
                         help="Skip typing turn off and still ask for the approval code")
    restoring = actions.add_parser(
        RESTORE, help="Restore the store from a copy (offline; the service must not run)")
    source = restoring.add_mutually_exclusive_group(required=True)
    source.add_argument("--folder", type=path_word, help="The folder that holds the copy")
    source.add_argument("--server", help="The server locator from setup")
    restoring.add_argument("--data-dir", type=path_word, default=None,
                           help="The new data folder (default: $QUOTEMEM_DATA_DIR or "
                                "~/.local/share/quotemem); it must be missing or empty")
    restoring.add_argument("--no-continue", action="store_true",
                           help="Only test the copy: this computer does not take it over")
    return cloud


class _Service:
    """Calls to the running service's cloud routes."""

    def __init__(self, options: argparse.Namespace) -> None:
        from quotemem.agent.client import service_url
        from quotemem.agent.demo_control import DEMO_BACKUP, check_folder, installation
        from quotemem.agent.settings import default_data_dir

        self.data_dir = (cast(Path | None, options.data_dir)
                         or default_data_dir(os.environ)).expanduser()
        if installation(self.data_dir):
            raise QuoteMemError("workspace_unsafe", DEMO_BACKUP)
        check_folder(self.data_dir, demo=False)
        self.url = service_url(cast(str | None, options.url), os.environ, self.data_dir)
        self.timeout = cast(float, options.timeout_seconds)

    def call(self, action: str, body: dict[str, object] | None = None) -> dict[str, Any]:
        """One action; its answer. Raises `CloudError` for a refusal."""
        from quotemem.agent.client import (
            ListenerClient,
            service_token,
            unreachable,
            verify_listener,
        )

        token = service_token(self.url, self.data_dir, os.environ)
        try:
            with ListenerClient(timeout_seconds=self.timeout) as client:
                target = verify_listener(self.url, token, folder=self.data_dir,
                                         timeout_seconds=self.timeout, client=client)
                headers = {"Authorization": f"Bearer {token}"}
                if body is None:
                    response = client.get(f"{target}/agent/cloud/{action}", headers=headers)
                else:
                    response = client.post(f"{target}/agent/cloud/{action}", json=body,
                                           headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise unreachable(self.url, self.data_dir) from None
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy",
                                "The service did not finish answering") from None
        try:
            document = cast(object, response.json())
        except ValueError:
            document = None
        if not isinstance(document, dict):
            raise CloudError("service_unhealthy", "The service's answer is not JSON")
        found = cast(dict[str, Any], document)
        if response.status_code != 200:
            code = found.pop("code", "service_unhealthy")
            message = found.pop("message", None)
            raise CloudError(str(code), None if message is None else str(message), **found)
        return found


def words_block(listed: list[str]) -> str:
    """The recovery words, numbered, four to a row."""
    rows = ["".join(f"{number:>4} {listed[number - 1]:<10}"
                    for number in range(start, start + 4)).rstrip()
            for start in range(1, 25, 4)]
    return "\n".join([WORDS_HEAD, "", *rows, "", WORDS_FOOT])


def _section(document: dict[str, Any], name: str) -> dict[str, Any]:
    found = document.get(name)
    return cast(dict[str, Any], found) if isinstance(found, dict) else {}


def _ago(now_ms: int, then_ms: int) -> str:
    minutes = max(0, (now_ms - then_ms) // 60_000)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 1440:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} d ago"


def status_lines(document: dict[str, Any], *, now_ms: int, offline: bool = False) -> list[str]:
    """The human status (one line each)."""
    suffix = " (the memory service is not running)" if offline else ""
    if not document.get("enabled"):
        return ["Cloud copy: off. Turn it on with quotemem cloud enable --folder PATH."
                + suffix]
    state = document.get("state")
    running = _section(document, "running")
    if state == "replaced":
        first = "Cloud copy: replaced"
    elif state == "syncing":
        total = cast(int, running.get("total_bytes") or 0)
        done = cast(int, running.get("done_bytes") or 0)
        first = f"Cloud copy: on (copying {round(100 * done / total)}%)" if total \
            else "Cloud copy: on (copying)"
    elif state == "waiting":
        reason = _section(document, "waiting").get("reason")
        line = WAIT_LINES.get(str(reason)) if reason else (
            RETRY_LINE if _section(document, "last_run").get("result") == "failed" else None)
        first = f"Cloud copy: on (waiting: {line})" if line else "Cloud copy: on (waiting)"
    elif state == "paused":
        first = "Cloud copy: on (paused)"
    elif state == "attention":
        first = "Cloud copy: on (needs attention)"
    else:
        first = "Cloud copy: on (up to date)"
    lines = [first + suffix]
    free = document.get("folder_free_bytes")
    if document.get("account"):
        lines.append(f"Account: {document['account']}")
    label = "Server" if document.get("server") else "Folder"
    lines.append(f"{label}: {document.get('folder')}"
                 + ("" if free is None else f" ({human_size(free)} free)"))
    mode = cast(str, document.get("mode") or "hourly")
    lines.append(f"Frequency: {FREQUENCIES.get(mode, mode)}")
    copy = document.get("copy")
    last = document.get("last_success_ms")
    if copy and last:
        lines.append(f"Last copy: {local_time(last)} ({_ago(now_ms, last)}), "
                     f"{human_size(copy['bytes'])}, key version {copy['epoch']}")
    else:
        lines.append("Last copy: none yet")
    due = document.get("next_due_ms")
    if mode == "manual":
        lines.append("Next copy: when you run quotemem cloud sync")
    elif due is not None and not document.get("paused"):
        lines.append(f"Next copy: {local_time(due)}, if anything changed")
    recovery = document.get("recovery_set_at_ms")
    if recovery is not None:
        lines.append(f"Recovery key: set {local_time(recovery)[:10]}")
    if document.get("recovery_pending"):
        lines.append("Recovery key: the copy is being made again under your new key; until "
                     "that finishes, only your old words open it")
    attention = document.get("attention")
    if attention:
        lines.append(f"Needs attention: {attention.get('message')}")
    return lines


def _offline_status(data_dir: Path) -> dict[str, Any]:
    files = CloudFiles(data_dir)
    settings, state, keys = files.read_settings(), files.read_state(), files.read_keys()
    if settings is None or state is None or keys is None or not state.enabled:
        return {"enabled": False}
    head = state.head
    return {"enabled": True,
            "state": "replaced" if state.replaced else "paused" if settings.paused
            else "attention" if state.attention else "ok",
            "folder": settings.folder, "folder_free_bytes": None, "mode": settings.mode,
            **({"server": Server.parse(settings.folder).origin,
                "account": Server.parse(settings.folder).name}
               if settings.folder.startswith("https://") else {}),
            "paused": settings.paused, "last_success_ms": state.last_success_ms,
            "next_due_ms": None, "copy": None if head is None or state.copy is None else {
                "epoch": head.epoch, "bytes": state.copy.bytes},
            "recovery_set_at_ms": keys.recovery_set_at_ms, "attention": state.attention,
            "running": None, "waiting": None}


def _type_back(service: _Service, action: str, answer: dict[str, Any],
               ask: Callable[[str], str]) -> dict[str, Any]:
    say(words_block(cast(list[str], answer["words"])))
    positions = cast(list[int], answer["confirm_positions"])
    while True:
        answers = {str(number): ask(f"Type word {number}: ") for number in positions}
        try:
            return service.call(action, {"setup_id": answer["setup_id"], "answers": answers})
        except CloudError as error:
            if error.code != "cloud_words_mismatch":
                raise
            say(f"That word does not match word {error.extra.get('position')}. "
                f"{error.extra.get('attempts_left')} tries left.", error=True)


def _line(*, hidden: bool = False) -> str:
    """One line of standard input ("" at its end); a hidden one is read from a terminal
    without echo, so recovery words never stay on the screen or in its scrollback."""
    if hidden and sys.stdin.isatty():
        try:
            return getpass.getpass("", stream=sys.stderr) + "\n"
        except EOFError:
            return ""
    return sys.stdin.readline()


def _ask(prompt: str, *, hidden: bool = False) -> str:
    sys.stdout.flush()
    print(prompt, end="", file=sys.stderr, flush=True)
    line = _line(hidden=hidden)
    if not line:
        raise CloudError("invalid_request", "No answer was typed; nothing was changed")
    return line.strip()


def _ask_word(prompt: str) -> str:
    return _ask(prompt, hidden=True)


def _approved(service: _Service, action: str,
              request: dict[str, object]) -> dict[str, Any]:
    """Ask for a code displayed by the service, then use it for this request."""
    if not sys.stdin.isatty():
        raise CloudError("cloud_confirm_required", "Run this command in a terminal to type "
                         "the code from the service's tray or foreground terminal")
    issued = service.call("approval", {"action": action, "request": request})
    code = _ask(f"Type the code for approval {issued['reference']} from the QuoteMem tray "
                "or the terminal running quotemem serve: ", hidden=True)
    return service.call(action, {"approval_id": issued["approval_id"], "approval_code": code})


def _read_words() -> str:
    from quotemem.cloud.words import tokens

    typed: list[str] = []
    while (count := len(tokens(" ".join(typed)))) < 24:
        if typed and sys.stdin.isatty():
            say(f"{count} of 24 words", error=True)
        line = _line(hidden=True)
        if not line:
            break
        typed.append(line)
    return " ".join(typed)


def _wait(service: _Service, timeout: float, *,
          until: Callable[[dict[str, Any]], bool],
          on_status: Callable[[dict[str, Any]], None],
          late: Callable[[dict[str, Any]], CloudError] | None = None) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        document = service.call("status")
        on_status(document)
        if until(document):
            return document
        if time.monotonic() >= deadline:
            raise late(document) if late is not None else CloudError(
                "service_unhealthy", "The cloud copy did not finish in time")
        time.sleep(1.0)


def run_cloud(options: argparse.Namespace) -> int:
    """Run one ``quotemem cloud`` command; the exit code."""
    command = cast(str, options.cloud_command)
    try:
        if command == RESTORE:
            return _restore(options)
        service = _Service(options)
        if command == "status":
            return _status(service, cast(bool, options.json))
        if command == SETUP:
            invite = getpass.getpass("Invite: ") if options.invite == "-" else options.invite
            answer = _approved(service, "setup", {"invite": invite, "mode": options.frequency})
            say("Keep this restore locator with your recovery words: "
                f"{printable(answer['path'])}")
            say("Forget cannot reach copies kept outside QuoteMem, such as a folder backup. "
                "These words still open them, so keep such copies as safe as the words.")
            status = _type_back(service, "setup/confirm", answer, _ask_word)
            say(f"Cloud copy is on. Account: {printable(status['account'])}")
            return 0
        if command == "enable":
            folder = str(cast(Path, options.folder).expanduser())
            checked = service.call("check-folder", {"path": folder})
            if not checked.get("ok"):
                raise CloudError(str(checked.get("code")), checked.get("message"))
            free = checked.get("free_bytes")
            say(f"Checking {printable(checked['path'])}: ok"
                + ("" if free is None else f" ({human_size(free)} free)") + ".")
            for warning in cast(list[str], checked.get("warnings", [])):
                say(WARNINGS[warning])
            answer = _approved(service, "setup", {"path": checked["path"],
                                                   "mode": options.frequency})
            _type_back(service, "setup/confirm", answer, _ask_word)
            say("Cloud copy is on. The first copy is being made; see quotemem cloud status.")
            return 0
        if command == "sync":
            return _sync(service, cast(bool, options.wait), cast(float, options.wait_seconds))
        if command == "frequency":
            service.call("frequency", {"mode": options.mode})
            say(f"Cloud copy frequency: {FREQUENCIES[options.mode]}.")
            return 0
        if command in ("pause", "resume"):
            _approved(service, command, {})
            say("Cloud copy paused. A forget still deletes the copy at once."
                if command == "pause" else "Cloud copy resumed.")
            return 0
        if command == "recovery":
            answer = _approved(service, "recovery", {})
            _type_back(service, "recovery/confirm", answer, _ask_word)
            say("New recovery key set. The copy is being made again under the new key; until "
                "that finishes, only your old words open the copy, so keep them until "
                "then.")
            return 0
        if command == "reupload":
            _approved(service, command, {})
            say("A new cloud copy has been requested in the configured folder.")
            return 0
        if command == "verify":
            say("Type your 24 recovery words, then press Enter:", error=True)
            checked = service.call("recovery/verify", {"words": _read_words()})
            folder = printable(str(service.call("status").get("folder")))
            say(f"This recovery key opens the copy in {folder} "
                f"(copy from {local_time(checked['taken_at_ms'])}).")
            return 0
        return _disable(service, keep=cast(bool, options.keep_copy), yes=cast(bool, options.yes))
    except (CloudError, QuoteMemError, OSError, httpx.HTTPError) as error:
        code = error.code if isinstance(error, CloudError | QuoteMemError) else \
            "configuration_failed"
        failure: dict[str, object] = {"status": "failed", "code": code, "message": in_words(error)}
        if isinstance(error, CloudError):
            failure.update({key: value for key, value in error.extra.items()
                            if key in ("position", "attempts_left", "release", "needed_bytes",
                                       "free_bytes")})
        notice(failure, error=True)
        return 1


WARNINGS: Final = {
    "same_disk": "Note: this folder is on the same disk as your memory, so it does not "
                 "protect you if this disk fails.",
    "cloud_drive": "Note: a cloud drive syncs this folder. Keep it downloaded on this "
                   "computer. The drive's trash and version history may keep deleted copy "
                   "files; only your recovery key opens them.",
}


def _status(service: _Service, as_json: bool) -> int:
    from quotemem.agent.client import service_answers

    offline = False
    try:
        document = service.call("status")
    except QuoteMemError:
        if service_answers(service.url, timeout_seconds=2.0):
            raise
        document, offline = _offline_status(service.data_dir), True
    if as_json:
        notice(document)
    else:
        for line in status_lines(document, now_ms=time.time_ns() // 1_000_000, offline=offline):
            say(printable(line))
    return 0


def _refused(document: dict[str, Any]) -> str | None:
    """The code that refuses every copy from now on, as a new request would hear it."""
    if document.get("enabled") is False:
        return "cloud_off"
    if document.get("state") == "replaced":
        return "cloud_replaced"
    return "cloud_paused" if document.get("paused") else None


def _sync(service: _Service, wait: bool, wait_seconds: float) -> int:
    started = time.time_ns() // 1_000_000
    answer = service.call("sync", {})
    if answer.get("running") and answer.get("queued"):
        say("A copy is already running; another will follow it.")
    elif answer.get("queued"):
        say("Cloud copy queued; it starts as soon as the current wait ends.")
    else:
        say("Cloud copy started.")
    if not wait:
        return 0
    shown: list[str] = []
    unplugged: list[bool] = []

    def show(document: dict[str, Any]) -> None:
        running = document.get("running")
        if running is None:
            reason = _section(document, "waiting").get("reason")
            line = f"Waiting: {WAIT_LINES[reason]}" if reason in WAIT_LINES else None
        else:
            phase = running.get("phase")
            line = PHASES.get(phase) if phase != "upload" else (
                f"Copying {human_size(running.get('done_bytes', 0))} of "
                f"{human_size(running.get('total_bytes', 0))}")
        if line and (not shown or shown[-1] != line):
            shown.append(line)
            say(line)

    def answered(document: dict[str, Any]) -> bool:
        """Whether the last run answers this request: it began after it. One that was already
        under way had looked at the copy before."""
        return cast(int, _section(document, "last_run").get("started_at_ms") or 0) >= started

    def done(document: dict[str, Any]) -> bool:
        if document.get("running") is not None:
            return False
        if answered(document) or _refused(document):
            return True
        # A missing folder needs the user; seen twice, so a folder that just came back
        # has had its tick.
        reason = _section(document, "waiting").get("reason")
        unplugged.append(reason == "folder_unavailable")
        return unplugged[-2:] == [True, True]

    def late(document: dict[str, Any]) -> CloudError:
        reason = _section(document, "waiting").get("reason")
        why = f" ({WAIT_LINES[reason]})" if reason in WAIT_LINES else ""
        return CloudError("cloud_sync_unfinished",
                          f"The copy did not finish within {wait_seconds:g} seconds{why}; it "
                          "goes on by itself. See quotemem cloud status")

    document = _wait(service, wait_seconds, until=done, on_status=show, late=late)
    last = _section(document, "last_run")
    if not answered(document) or last.get("result") != "ok":
        if refused := _refused(document):
            raise CloudError(refused)
        if not answered(document):
            raise CloudError("cloud_folder_unavailable")
        attention = _section(document, "attention")
        code = str(last.get("code") or "cloud_run_failed")
        raise CloudError(code, str(attention["message"]) if attention.get("code") == code
                         and attention.get("message") else
                         "The copy did not finish; see quotemem cloud status")
    say("Cloud copy is up to date.")
    return 0


def _disable(service: _Service, *, keep: bool, yes: bool) -> int:
    folder = printable(str(service.call("status").get("folder")))
    if not yes:
        effect = "keeps" if keep else "deletes"
        say(f"This {effect} the encrypted copy in {folder}.", error=True)
        if _ask('Type "turn off" to confirm: ') != "turn off":
            raise CloudError("invalid_request", "Not confirmed; nothing was changed")
    _approved(service, "disable", {"confirm": "turn off", "keep_copy": keep})
    told: list[bool] = []

    def show(document: dict[str, Any]) -> None:
        if not told and document.get("state") != "off":
            told.append(True)
            say("Deleting the copy...")

    document = _wait(service, service.timeout, on_status=show,
                     until=lambda document: document.get("state") == "off")
    receipts = cast(list[dict[str, Any]], document.get("receipts") or [])
    kept = bool(receipts) and receipts[0].get("kind") == "kept"
    say(f"Cloud copy is off; the copy in {folder} was kept; your recovery key still opens it."
        if kept else f"Cloud copy is off; the copy in {folder} was deleted.")
    return 0


def _restore(options: argparse.Namespace) -> int:
    from quotemem import __version__
    from quotemem.agent.settings import default_data_dir

    data_dir = (cast(Path | None, options.data_dir)
                or default_data_dir(os.environ)).expanduser().absolute()
    restore(RestoreOptions(folder=options.folder, data_dir=data_dir,
                           server=getattr(options, "server", None),
                           continue_copy=not cast(bool, options.no_continue)),
            release=__version__, read_words=_read_words,
            say=lambda line: say(printable(line)), prompt=partial(say, error=True))
    return 0
