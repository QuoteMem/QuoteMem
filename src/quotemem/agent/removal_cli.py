"""``quotemem remove-kept``: look at the privacy data that Off only hides, and with
``--yes-for-good`` remove it for good (``agent.privacy_removal``).

A service that runs on the data folder does the work, so the command asks it, on this computer
only. While none runs there the command opens the folder itself, as ``quotemem serve`` would and
with the same settings, and closes it when the removal has ended. (Opening a store asks the
embedding model for one fixed text; the removal itself asks no model.)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, cast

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
from quotemem.agent.privacy import REMOVAL_FILE, Privacy
from quotemem.agent.settings import default_data_dir
from quotemem.core.errors import QuoteMemError
from quotemem.core.terminal import notice, printable, say

WORD: Final = "remove"
"""What a person types, or a script passes with ``--confirm``, before anything is removed."""
SHUT_SECONDS: Final = 60.0
ELSEWHERE: Final = ("Privacy data is removed on the computer the service runs on: run this "
                    "command there")
AT_KEEP: Final = ("Privacy data is at Keep. Turn it off first: `quotemem settings set "
                  "privacy_data off`")
type Ask = Callable[..., dict[str, Any]]
"""One action of ``agent.removal_routes`` with its fields; the answer."""


def add_removal_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
    url_help: str,
) -> argparse.ArgumentParser:
    """Register ``quotemem remove-kept``."""
    command = commands.add_parser(
        "remove-kept",
        help="Show the privacy data that is stored but hidden, or remove it for good",
        description="With privacy data at Off, what was kept earlier is hidden and still "
                    "stored. Without an option this counts it and changes nothing.")
    command.add_argument("--data-dir", type=Path, default=None,
                         help="The store directory (default: $QUOTEMEM_DATA_DIR or "
                              "~/.local/share/quotemem)")
    command.add_argument("--url", default=None, help=url_help)
    act = command.add_mutually_exclusive_group()
    act.add_argument("--yes-for-good", action="store_true",
                     help="Remove it for good, or go on with a removal that stopped")
    act.add_argument("--stop", action="store_true", help="Stop a removal after its next step")
    act.add_argument("--end", action="store_true",
                     help="End a stopped removal: what is gone stays gone, the rest stays hidden")
    command.add_argument("--confirm", metavar="WORD", default=None,
                         help=f"For scripts: {WORD}, instead of typing it")
    return command


def _many(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _counted(counts: Mapping[str, int]) -> str:
    return (f"{_many(counts.get('memory', 0), 'memory', 'memories')} and "
            f"{_many(counts.get('message', 0), 'message', 'messages')}")


_WAITS: Final[Mapping[str, str]] = {
    "add": "a message is not saved yet, maybe because the model provider does not answer",
    "attention": "a message cannot be read at the moment and is tried again by itself: "
                 "`quotemem status` says why",
    "forget": "a forget is not finished yet",
    "answer": "a forget waits for an answer where it was asked; without one the removal goes on "
              "after 10 minutes at most",
    "quarantined": "the memory is closed for repair: run `quotemem repair`",
    "records": "the records of earlier model calls are being cleaned, which takes longer while "
               "messages are being saved",
}


def _show_names(look: Mapping[str, Any]) -> None:
    if look["named"]:
        say("These names stay as they are: " + ", ".join(map(printable, look["named"])))


def _show(look: Mapping[str, Any]) -> bool:
    """Print what a look found; whether there is anything to remove."""
    counts, values = look["counts"], look["values"]
    if not any(counts.values()) and not look["registered"] and not look["names"]:
        say("Nothing is stored that Off hides.")
        _show_names(look)
        return False
    say(f"Still stored, but hidden: {_counted(counts)} hold "
        f"{_many(values.get('secret', 0), 'password or key', 'passwords or keys')}, "
        f"{_many(values.get('email', 0), 'email address', 'email addresses')} and "
        f"{_many(values.get('phone', 0), 'phone number', 'phone numbers')}.")
    if look["registered"]:
        say(f"The sealed list of kept values holds {look['registered']}.")
    for row in look["users"]:
        say(f"  {printable(row['user'])}: {_many(row['memories'], 'memory', 'memories')}, "
            f"{_many(row['messages'], 'message', 'messages')}")
    if counts.get("fact"):
        say(f"Also goes: {_many(counts['fact'], 'fact', 'facts')} not settled yet (the "
            "messages stay).")
    _show_names(look)
    for wait in look["waits"]:
        say(f"Before {printable(wait['user'])} can be done: {_WAITS[wait['why']]}.")
    return True


GOES: Final = (
    "In each of these memories and messages, every password, key, address and phone number is "
    "replaced by a mark. The same word in an unrelated message can become visible again. "
    "A pending forget request resumes and can delete the memories it names. The note "
    "\"why was this saved\" of these memories and of some saved after them, and what was typed "
    "into Search, go too.\n"
    "This cannot be undone. No copy is kept, and no backup key helps. Somebody who has this "
    "folder can still find a very short password or a phone number by trying all of them: if "
    "such a password is in use, change it.\n"
    "It does not reach files you exported, older data folders, backups of this computer, other "
    "computers, pictures, forget requests that your agents' plugins keep, encrypted, for up to a "
    "week, and what your agents and their model providers already received.")


def _follow(ask: Ask) -> int:
    """Say how the removal goes until it ends or stops; 0 when it is done."""
    said = ""
    while True:
        now = ask("status")
        state = now["state"]
        job: dict[str, Any] = now["job"] or {}
        line = ""
        if state == "removing":
            counts, done = job["counts"], job["done"]
            line = f"Removing: {sum(done.values())} of {sum(counts.values())}"
            for wait in job["waiting"]:
                line += f"\nWaiting for {printable(wait['user'])}: {_WAITS[wait['why']]}"
        if line and line != said:
            say(line)
            said = line
        if state != "removing":
            return _ended(now)
        time.sleep(0.5)


def _ended(now: Mapping[str, Any]) -> int:
    state, result = now["state"], now["result"]
    job: dict[str, Any] = now["job"] or {}
    error: dict[str, Any] = now["error"] or {}
    if state == "done" and result:
        say(f"Removed for good from {_counted(result['counts'])}. All entries and all "
            f"{result['files']} files of the folder were read again: no value was found.")
        if result["inside"]:
            say(f"The characters of {_many(result['inside'], 'value', 'values')} also stand "
                "in ordinary words, links, order numbers or another user's text.")
        if result["short"]:
            say(f"{_many(result['short'], 'value', 'values')} matched entries in a file "
                "that had too little space for a rewrite.")
        for name in result["logs"]:
            say(f"The old log file {name} held a value and was deleted.")
        say("If a tool was not used since, it cleans its own waiting messages the next time. A "
            "cloud copy is made anew by the running service, and the old one is deleted then.")
        return 0
    if state == "stopped":
        say("Stopped. What is gone stays gone; the rest is hidden. Go on with --yes-for-good, "
            "or end it with --end.")
        return 1
    for user in job.get("not_done_for", ()):
        say(f"Not done for {printable(user)}: {_WAITS['quarantined']}", error=True)
    for place in job.get("places", ()):
        say({"entry": "An entry of the store still holds a value.",
             "old_part": "An old part of the store's file still holds a value. Stop QuoteMem and "
                         "run `quotemem compact`.",
             "file": f"This file still holds a value: {place.get('file')}. Delete it if you do "
                     "not need it."}[place["kind"]], error=True)
    code = error.get("code")
    if state == "failed" and code:
        say(f"The removal could not go on ({code}). It is tried again later and at the next "
            "start of the service.", error=True)
    return 1


def _looked(ask: Ask) -> Mapping[str, Any]:
    """Look and wait for the counts."""
    ask("look")
    while (now := ask("status"))["state"] == "looking":
        time.sleep(0.2)
    if now["look"] is None:
        error: dict[str, Any] = now["error"] or {}
        raise QuoteMemError(error.get("code", "removal_state"), "The store could not be looked at")
    return now["look"]


def _run(options: argparse.Namespace, ask: Ask) -> int:
    """The command over a service that answers."""
    now = ask("status")
    if options.stop:
        ask("stop")
        return _follow(ask)
    if options.end:
        ask("end")
        say("Ended. What is gone stays gone; the rest stays hidden.")
        return 0
    if now["job"] is not None:
        if options.yes_for_good:
            if now["state"] != "removing":
                ask("resume")
            return _follow(ask)
        counts, done = now["job"]["counts"], now["job"]["done"]
        say(f"A removal is not finished: {sum(done.values())} of {sum(counts.values())} done.")
        return _ended(now) if now["state"] != "removing" else 0
    if not now["off"]:
        raise QuoteMemError("removal_state", AT_KEEP)
    look = _looked(ask)
    while True:
        if not _show(look) or not options.yes_for_good:
            return 0
        say(GOES)
        word = options.confirm
        if word is None:
            say(f"Type {WORD} to remove it for good:", error=True)
            word = sys.stdin.readline().strip()
        if word != WORD:
            notice({"status": "cancelled", "code": "confirmation_required"}, error=True)
            return 1
        ask("confirm", look=look["id"])
        while (now := ask("status"))["state"] == "looking":
            time.sleep(0.2)
        if now["state"] != "looked":
            return _follow(ask)
        # The store changed since, and so did the counts.
        look = now["look"]
        say("Meanwhile the counts changed:")


def _over(url: str, token: str, options: argparse.Namespace) -> int:
    with ListenerClient(timeout_seconds=60.0) as client:
        target = verify_listener(url, token, client=client)
        headers = {"Authorization": f"Bearer {token}"}

        def ask(action: str, **fields: Any) -> dict[str, Any]:
            return answered(client.post(f"{target}/agent/remove-kept/{action}", headers=headers,
                                        json=fields))

        return _run(options, ask)


async def _opened(data_dir: Path, environment: Mapping[str, str],
                  options: argparse.Namespace) -> int:
    """Open the stopped folder in this process, on a port of its own, for this command."""
    from quotemem.agent.console.app import STOPPING
    from quotemem.agent.gateway import OPENING
    from quotemem.agent.routing import RoutedClient
    from quotemem.agent.serve import AgentServeOptions, agent_front, agent_runtime, compose
    from quotemem.service.listener import UvicornListener

    service = compose(AgentServeOptions(data_dir=data_dir, port=0), environment)
    # The command is no tool of the user's, and the running service makes the cloud copy.
    service.gateway.console = None
    if service.cloud is not None:
        service.cloud.ticking = False
    with RoutedClient(service.routes) as client:
        runtime = agent_runtime(service, client)
        service.state.enter(OPENING)
        front, housekeeping = agent_front(service, runtime)
        try:
            listener = UvicornListener(front(runtime.start()), host="127.0.0.1", port=0)
            runtime.attach_listener(listener)
            await listener.start(time.monotonic() + SHUT_SECONDS)
            runtime.activate()
            return await asyncio.to_thread(
                _over, f"http://127.0.0.1:{listener.port}", service.credentials.secret, options)
        finally:
            service.state.enter(STOPPING)
            await asyncio.to_thread(housekeeping.stop)
            until = time.monotonic() + SHUT_SECONDS
            while not (await runtime.drain(time.monotonic() + 2)).complete and (
                    time.monotonic() < until):
                pass
            while not await runtime.close_async(time.monotonic() + 2) and (
                    time.monotonic() < until):
                pass
            await asyncio.to_thread(service.close_files)


def run_removal(options: argparse.Namespace, environment: Mapping[str, str]) -> int:
    """``quotemem remove-kept``: 0 once it counted, or removed everything.

    Raises:
        QuoteMemError: The refusals of `PrivacyRemoval`, ``schema_invalid`` for a service on
            another computer, those of the service's check and token (``agent.client``) and,
            for a stopped folder, those of a start.
    """
    data_dir = (cast(Path | None, options.data_dir)
                or default_data_dir(environment)).expanduser()
    url = service_url(cast(str | None, options.url), environment, data_dir)
    if not on_this_computer(url):
        raise QuoteMemError("schema_invalid", ELSEWHERE)
    named = options.url is not None or bool(environment.get("QUOTEMEM_URL"))
    if named and service_answers(url) or held(data_dir / "workspace"):
        try:
            return _over(url, service_token(url, data_dir, environment, here=True), options)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise QuoteMemError("service_unreachable", (
                f"A program uses this store, but no service answers at {url}. If the service "
                "listens on another address, name it with --url")) from None
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy",
                                "The service did not finish answering") from None
    if not (data_dir / "workspace").is_dir():
        raise QuoteMemError("schema_invalid", f"No memory is stored in {data_dir}")
    if options.stop:
        raise QuoteMemError("removal_state", "No service runs on this folder")
    if options.end:
        # Without its file there is no removal; the rows need no change.
        path = data_dir / REMOVAL_FILE
        if not path.exists():
            raise QuoteMemError("removal_state", "No removal is under way")
        path.unlink()
        say("Ended. What is gone stays gone; the rest stays hidden.")
        return 0
    if not Privacy.of_folder(data_dir, environment).removes_kept:
        raise QuoteMemError("removal_state", AT_KEEP)
    return asyncio.run(_opened(data_dir, environment, options))
