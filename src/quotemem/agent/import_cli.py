"""``quotemem import``: import a tool's past conversations, or a chat file of any program,
through the running service.

``quotemem import <host>`` (``claude-code``, ``codex`` or ``cursor``) asks the service for a
preview of the last 30 days (``--range 90d|all|new``, or ``--since``/``--until`` dates), prints
it and asks for confirmation; only a ``y`` (or ``--yes``) starts the import, which the service
runs as a background job. ``--dry-run`` stops after the preview; ``--follow`` prints the
progress until the job ends. ``quotemem import status`` lists every source's imports and
jobs; ``quotemem import pause|resume|cancel <job id>`` controls one. Use ``import held`` to
list decisions, ``import confirm REF`` to submit one again, or ``import drop REF ...`` to
discard one or more. The service and its token
are found as for ``quotemem memories``; the user is ``--user``, else the one the plugins write
under (`users.plugin_user_id`).

``quotemem import FILE ...`` hands JSON, JSON Lines, CSV or a ZIP to the service on this
computer (`agent/chat_import.py`). It prints what is understood as a chat: the fields, who
speaks, when, the first messages and what is not certain, with every word of the file masked. A
question that decides what is imported is asked, or answered by an option (``--me``,
``--text``, ...); without a terminal the command ends with the question and the options that
answer it. Then come the preview and the confirmation, as for a tool. The chat goes into a
dataset of its own unless ``--into-my-memory`` is given. With ``--dry-run`` the files are read
here, without the service, and nothing is sent or stored.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, cast
from urllib.parse import urlsplit

import httpx

from quotemem.agent.transcripts import CHAT_FILE, SOURCES, ImportRefused
from quotemem.agent.users import DATASET
from quotemem.core.arguments import path_word, wait_seconds
from quotemem.core.errors import QuoteMemError
from quotemem.core.terminal import printable

REASONS = {
    "forgotten_conversation": "from a forgotten conversation",
    "saved_live": "saved live by the plugin", "already_imported": "imported before",
    "command": "commands", "trivial": "acknowledgements", "secret_only": "only secrets",
    "untimed": "without a time", "in_progress": "still in progress",
    "excluded": "excluded", "duplicate": "in the files twice",
    "out_of_range": "outside the time asked for", "changed": "no longer there or changed",
}
ACTIONS = ("status", "pause", "resume", "cancel")


class _Review(StrEnum):
    HELD = "held"
    CONFIRM = "confirm"
    DROP = "drop"


_TOOLS = tuple(source.key for source in SOURCES.values() if source.folder is not None)
_WORDS = (*_TOOLS, *ACTIONS, *_Review)
"""What the command does by name. Anything else is a file; ``./codex`` is one too."""
_FIELDS: Final = ("messages", "text", "answer", "speaker", "time", "conversation")
"""The fields of a chat file that an option names (`chat_shape.Chosen`)."""
_SPEAKERS: Final[Mapping[str, str]] = {
    "me": "This speaker is you", "ai": "This speaker is an AI",
    "person": "This speaker is another person", "leave_out": "Leave this speaker out"}
_OPTIONS: Final[Mapping[str, str]] = {
    "date_order": "--date-order day, month or year", "newest_first": "--order newest or oldest",
    "who": "--me NAME, and --ai, --person or --leave-out NAME for every other speaker"}
"""The options that say what is no field."""
_WHO: Final[Mapping[str, tuple[str, ...]]] = {
    "me": ("m", "me", "you"), "ai": ("a", "ai", "an ai"),
    "person": ("p", "person", "another person"),
    "leave_out": ("l", "leave out", "left out", "to be left out")}
"""What a person may type for who a speaker is."""


def add_import_command(operations: Any, url_help: str) -> argparse.ArgumentParser:
    """Register ``quotemem import``."""
    command = cast(argparse.ArgumentParser, operations.add_parser(
        "import", help="Import a tool's past conversations or a chat file into memory (preview "
                       "first)"))
    command.add_argument("target", metavar="host|action|FILE",
                         help=f"{', '.join(_TOOLS)}; or {', '.join(ACTIONS)}; "
                              "held lists items, confirm REF resubmits one, drop REF ... "
                              "discards; or a chat file (JSON, JSON Lines, CSV or a ZIP of them)")
    command.add_argument("name", nargs="?", default=None,
                         help="A job id, host (status) or item reference (confirm, drop)")
    command.add_argument("more", nargs="*", metavar="REF",
                         help="Additional items to drop, or files")
    chat = command.add_argument_group("a chat file")
    where = chat.add_mutually_exclusive_group()
    where.add_argument("--dataset", metavar="NAME", default=None,
                       help="Into the dataset of this name (default: one named after the program "
                            "or the file)")
    where.add_argument("--into-my-memory", action="store_true",
                       help="Into your own memory, or that of --user. It cannot be taken out "
                            "again as a whole")
    for name, text in _SPEAKERS.items():
        chat.add_argument(f"--{name.replace('_', '-')}", metavar="NAME", action="append",
                          default=[], dest=name, help=f"{text} (repeatable)")
    for name in _FIELDS:
        chat.add_argument(f"--{name}", metavar="FIELD", default=None, dest=f"field_{name}",
                          help=f"The field of the {name}, or none")
    chat.add_argument("--date-order", choices=("day", "month", "year"), default=None,
                      help="What stands first in a date of digits")
    chat.add_argument("--order", choices=("oldest", "newest"), default=None,
                      help="The message the file begins with")
    chat.add_argument("--day", metavar="YYYY-MM-DD",
                      help="Assign this day to conversations without dates (datasets only)")
    chat.add_argument("--no-header", action="store_true",
                      help="Read the first row of each CSV table as a message")
    chat.add_argument("--encoding", default=None,
                      help="The encoding of a chat file that is not UTF-8")
    command.add_argument("--limit", type=int, default=50, help="Held items per page (1 to 100)")
    command.add_argument("--offset", type=int, default=0, help="Held items to skip")
    command.add_argument("--range", dest="span", choices=("30d", "90d", "all", "new"),
                         default=None, help="30d (default), 90d, all, or new: what came after "
                                            "the last import")
    command.add_argument("--since", default=None, help="From this day (YYYY-MM-DD)")
    command.add_argument("--until", default=None, help="Up to and including this day")
    command.add_argument("--project", action="append", default=[], dest="projects",
                         help="Only this project folder (repeatable)")
    command.add_argument("--exclude-project", action="append", default=[],
                         dest="exclude_projects", help="Leave out this project (repeatable)")
    command.add_argument("--exclude-session", action="append", default=[],
                         dest="exclude_sessions", help="Leave out this session (repeatable)")
    command.add_argument("--user", default=None,
                         help="The user (default: $QUOTEMEM_USER_ID, else the name quotemem setup "
                              "saved, else the OS user name)")
    command.add_argument("--dry-run", action="store_true",
                         help="Show the preview only; of a chat file, what is understood of it")
    command.add_argument("--yes", action="store_true", help="Import without asking")
    command.add_argument("--follow", action="store_true", help="Print progress until it ends")
    command.add_argument("--json", action="store_true", help="Print the service's answers")
    command.add_argument(
        "--data-dir", type=path_word, default=None,
        help="The service's store directory, for its token file (default: "
             "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)")
    command.add_argument("--url", default=None, help=url_help)
    command.add_argument("--timeout-seconds", type=wait_seconds, default=600.0)
    return command


class _Service:
    """Authenticated requests to the running service, each after the listener check."""

    def __init__(self, options: argparse.Namespace) -> None:
        from quotemem.agent.client import is_local, service_token, service_url
        from quotemem.agent.demo_control import check_folder
        from quotemem.agent.export import check_stopped_store
        from quotemem.agent.settings import default_data_dir

        self.data_dir = (cast(Path | None, options.data_dir)
                         or default_data_dir(os.environ)).expanduser()
        check_folder(self.data_dir, demo=False)
        self.url = service_url(cast(str | None, options.url), os.environ, self.data_dir)
        if is_local(self.url):
            check_stopped_store(self.data_dir)
        self.token = service_token(self.url, self.data_dir, os.environ)
        self.seconds = cast(float, options.timeout_seconds)

    def call(self, method: str, action: str, body: Mapping[str, object] | None = None,
             ) -> tuple[int, dict[str, Any]]:
        from quotemem.agent.client import ListenerClient, unreachable, verify_listener

        try:
            with ListenerClient(timeout_seconds=self.seconds) as client:
                target = verify_listener(self.url, self.token, folder=self.data_dir,
                                         timeout_seconds=self.seconds, client=client)
                response = client.request(
                    method, target + action,
                    headers={"Authorization": f"Bearer {self.token}"},
                    json=None if body is None else dict(body))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise unreachable(self.url, self.data_dir) from None
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy",
                                "The service did not finish answering") from None
        try:
            document: object = response.json()
        except ValueError:
            document = {"code": "invalid_response"}
        return response.status_code, cast(dict[str, Any], document) if isinstance(
            document, dict) else {}


def _day(ms: object) -> str:
    if not isinstance(ms, int):
        return "the beginning"
    return datetime.fromtimestamp(ms / 1000).astimezone().strftime("%Y-%m-%d %H:%M")


def _count(value: object) -> str:
    number = value if isinstance(value, int | float) else 0
    if number >= 1_000_000:
        return f"{number / 1_000_000:.1f}M"
    if number >= 10_000:
        return f"{number / 1000:.0f}k"
    return f"{number:,}"


def _title(host: object) -> str:
    """A source's name for people."""
    source = SOURCES.get(str(host))
    return str(host) if source is None else source.title


def describe_preview(document: Mapping[str, Any]) -> list[str]:
    """The preview in plain lines."""
    span = cast(dict[str, Any], document.get("range") or {})
    label = {"30d": "the last 30 days", "90d": "the last 90 days", "all": "everything",
             "new": "what is new since the last import", "dates": "the dates given"}.get(
        str(span.get("label")), "")
    lines = [f"{_title(document.get('host'))}: past conversations from "
             f"{_day(span.get('since_ms'))} to {_day(span.get('until_ms'))} ({label}), "
             f"{_whose(document.get('user_id'))}"]
    if (chat := document.get("chat")) and chat["since_ms"] is None:
        lines[0] = f"{_title(document.get('host'))}: " + (
            f"your day {chat['day']}" if chat.get("day") else "undated conversations"
        ) + f", {_whose(document.get('user_id'))}"
    if not document.get("found"):
        lines.append("  No conversations of this tool were found on this computer.")
    lines.append(f"  {document.get('sessions', 0)} sessions, {document.get('turns', 0)} turns "
                 f"-> {document.get('adds', 0)} Adds ({document.get('messages', 0)} messages)")
    skipped = cast(dict[str, int], document.get("skipped") or {})
    if skipped:
        lines.append("  skipped turns: " + ", ".join(
            f"{count} {REASONS.get(reason, reason)}" for reason, count in skipped.items()))
    passed = cast(dict[str, int], document.get("messages_skipped") or {})
    if passed:
        words = {"ai": "of an AI in a chat between people",
                 "left_out": "of speakers who are left out",
                 "before_me": "of an AI before your first"}
        lines.append("  messages in no turn: " + ", ".join(
            f"{count} {words.get(reason, reason)}" for reason, count in passed.items()))
    if matches := document.get("word_matches"):
        lines.append(f"  {_of(matches, 'skipped turn')} matched by words alone.")
    if combined := document.get("combined_chats"):
        lines.append(f"  {_of(combined, 'chat')} would combine turns from multiple files.")
    if matches or combined:
        lines.append("  For separate chats, import each file into its own dataset.")
    if joined := document.get("joined_by_id"):
        lines.append(f"  {_of(joined, 'conversation')} would join existing chats by ID alone. "
                     "For a different program, use a separate --dataset NAME.")
    unreadable = cast(dict[str, int], document.get("unreadable_files") or {})
    if unreadable:
        lines.append("  files not read: " + ", ".join(
            f"{count} {reason.replace('_', ' ')}" for reason, count in unreadable.items()))
    if document.get("redaction"):
        redacted = document.get("redacted_messages", 0)
        when = "before import" if chat else "before anything is sent"
        lines.append(f"  secrets are redacted {when} ({redacted} of the messages had some)")
    if document.get("truncated_messages"):
        lines.append(f"  {document['truncated_messages']} long messages are cut to 12,000 "
                     "characters")
    estimate = cast(dict[str, Any], document.get("estimate") or {})
    basis = cast(dict[str, Any], estimate.get("basis") or {})
    cost = estimate.get("cost_usd")
    priced = (f"about ${cost:,.2f} at the configured prices" if isinstance(cost, int | float)
              else "no cost shown: the service does not know the prices of its models "
                   "(console, Settings, Models and providers)")
    if document.get("adds"):
        lines.append(
            f"  estimate: about {_count(estimate.get('chat_calls'))} chat calls and "
            f"{_count(estimate.get('embedding_calls'))} embedding calls to "
            f"{basis.get('chat_model') or 'the chat model'}, "
            f"{_count(estimate.get('input_tokens'))} input and "
            f"{_count(estimate.get('output_tokens'))} output tokens; {priced}; "
            f"{_time(estimate.get('seconds'))} (about "
            f"{basis.get('chat_calls_per_add', 3)} chat calls per Add of up to "
            f"{basis.get('turns_per_add', 3)} turns"
            + (f", as in the last {basis['measured_adds']:,} Adds"
               if basis.get("measured_adds") else "") + ")")
    if estimate.get("untested"):
        lines.append("  This is larger than any import that was tested. Dates (--since, --until) "
                     "make it smaller.")
    projects = cast(list[dict[str, Any]], document.get("projects") or [])
    if projects:
        lines.append("  projects: " + "; ".join(
            f"{printable(row.get('project') or '(none)')} ({row.get('sessions')} sessions, "
            f"{row.get('turns')} turns)" for row in projects[:20])
            + ("; ..." if len(projects) > 20 else ""))
    return lines


def _whose(user: object) -> str:
    name = printable(str(user))
    return f"into the dataset {name.removeprefix(DATASET)}" if name.startswith(DATASET) \
        else f"for user {name}"


def _time(seconds: object) -> str:
    """How long something may take, in days when it is more than two."""
    minutes = (seconds if isinstance(seconds, int | float) else 0) / 60
    each, unit = (1_440, "day") if minutes >= 2_880 else (60, "hour") if minutes >= 120 \
        else (1, "minute")
    count = max(1, round(minutes / each))
    return f"about {count} {unit}{'' if count == 1 else 's'}"


def describe_job(job: Mapping[str, Any]) -> str:
    totals = cast(dict[str, Any], job.get("totals") or {})
    calls = cast(dict[str, int], totals.get("calls") or {})
    parts = [f"{job.get('job_id')} {_title(job.get('host'))} "
             + (f"{_whose(job['user_id'])} " if job.get("host") == CHAT_FILE.key else "")
             + str(job.get("state"))]
    if job.get("wait"):
        parts.append(f"waiting: {str(job['wait']).replace('_', ' ')}")
    if job.get("error"):
        parts.append(f"stopped: {str(job['error']).replace('_', ' ')}")
    parts.append(f"{totals.get('adds_done', 0)}/{totals.get('adds', 0)} Adds, "
                 f"{totals.get('turns_stored', 0)} of {totals.get('turns', 0)} turns stored, "
                 f"{totals.get('memories', 0)} memories created, {totals.get('held', 0)} held")
    skipped = cast(dict[str, int], totals.get("skipped") or {})
    if skipped:
        parts.append("skipped " + ", ".join(f"{count} {REASONS.get(reason, reason)}"
                                            for reason, count in skipped.items()))
    if totals.get("failed_adds"):
        why = cast(dict[str, int], totals.get("failed") or {})
        parts.append(f"{totals['failed_adds']} Adds failed" + (" (" + ", ".join(
            f"{count} {reason.replace('_', ' ')}" for reason, count in why.items()) + ")"
            if why else ""))
    parts.append(f"{calls.get('chat', 0)} chat and {calls.get('embedding', 0)} embedding calls")
    if (rest := cast(dict[str, Any] | None, job.get("rest"))) and rest.get("chat_calls"):
        parts.append(f"{_time(rest.get('seconds'))} left")
    if job.get("held_hint"):
        parts.append(str(job["held_hint"]))
    return "; ".join(parts)


def _said(question: str) -> str:
    print(question, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip()


def _ask(question: str) -> bool:
    return _said(question).lower() in ("y", "yes")


def _choose(question: str, offered: Mapping[str, tuple[str, ...]]) -> str | None:
    """Ask until an answer is one of the words that are ``offered`` for each choice; None for an
    empty line."""
    while said := _said(question).lower():
        for one, words in offered.items():
            if said in words:
                return one
        print("  Type one of the letters in brackets, or only Enter to stop.", file=sys.stderr)
    return None


def _fail(status: int, document: Mapping[str, Any]) -> int:
    from quotemem.agent.failures import refusal_in_words

    print(json.dumps({"status": "failed", "http_status": status,
                      **refusal_in_words(document, status)}, sort_keys=True), file=sys.stderr)
    return 1


def run_import(options: argparse.Namespace) -> int:
    """``quotemem import``; the exit code."""
    from quotemem.agent.cli import memories_user

    target = cast(str, options.target)
    if target not in _WORDS:
        return _import_files(options)
    if (given := _file_options(options)):
        print(f"quotemem import: {given[0]} is for a chat file.", file=sys.stderr)
        return 2
    service = _Service(options)
    as_json = cast(bool, options.json)
    if options.more and target != _Review.DROP:
        print("Only drop accepts multiple references.", file=sys.stderr)
        return 2
    if target in _Review:
        review: dict[str, object] = {"user_id": memories_user(options.user, os.environ)}
        if target == _Review.HELD:
            if options.name:
                print("Use --user to select a user.", file=sys.stderr)
                return 2
            review.update(limit=options.limit, offset=options.offset)
            status, document = service.call("POST", "/memory/add-held", review)
        else:
            if not options.name:
                print("Name an item reference from `quotemem import held`.", file=sys.stderr)
                return 2
            review["action"] = target
            if options.more:
                review["item_refs"] = [options.name, *options.more]
            else:
                review["item_ref"] = options.name
            status, document = service.call("POST", "/memory/add-review", review)
        if status != 200:
            return _fail(status, document)
        if as_json or target != _Review.HELD:
            print(json.dumps(document, sort_keys=True))
        else:
            print(f"{document['total']} held")
            for row in document["items"]:
                at = _day(row["said_at_ms"]) if row["said_at_ms"] is not None else "undated"
                print(f"{row['item_ref']}  {at}  {row['tool']}  "
                      f"message {row['position'] + 1}  "
                      f"{row['reason']}")
            if document["next_offset"] is not None:
                print(f"Next page with --offset {document['next_offset']}")
        return 0
    if target in ACTIONS:
        if target == "status":
            status, document = service.call("GET", "/agent/import/status")
            if status != 200:
                return _fail(status, document)
            sources = cast(list[dict[str, Any]], document.get("sources") or [])
            hosts = [str(source.get("host")) for source in sources]
            if options.name not in (None, *hosts):
                print(f"quotemem import: {options.name} is none of {', '.join(hosts)}",
                      file=sys.stderr)
                return 2
            if as_json:
                print(json.dumps(document, sort_keys=True))
                return 0
            for source in sources:
                if options.name not in (None, source.get("host")):
                    continue
                found = "" if source.get("host") == CHAT_FILE.key else \
                    " (found)" if source.get("found") else " (none found)"
                print(f"{_title(source.get('host'))}{found}")
                for mark in cast(list[dict[str, Any]], source.get("imports") or []):
                    print(f"  imported {_whose(mark.get('user_id'))}: up to "
                          f"{_day(mark.get('until_ms'))}, {mark.get('turns')} turns, "
                          f"{mark.get('memories')} memories")
                jobs = [job for job in cast(list[dict[str, Any]], source.get("jobs") or [])
                        if job.get("state") != "previewed"]
                for job in jobs[:5]:
                    print(f"  {describe_job(job)}")
            return 0
        if not options.name:
            print("quotemem import: name the job id", file=sys.stderr)
            return 2
        status, document = service.call("POST", "/agent/import/control",
                                        {"job_id": options.name, "action": target})
        if status != 200:
            return _fail(status, document)
        print(json.dumps(document, sort_keys=True) if as_json else describe_job(document))
        return 0
    request: dict[str, object] = {"host": target,
                                  "user_id": memories_user(options.user, os.environ)}
    _say_what(options, request)
    for name in ("projects", "exclude_projects", "exclude_sessions"):
        if getattr(options, name):
            request[name] = getattr(options, name)
    status, preview = service.call("POST", "/agent/import/preview", request)
    if status != 200:
        return _fail(status, preview)
    print(json.dumps(preview, sort_keys=True) if as_json else "\n".join(
        describe_preview(preview)))
    return 0 if options.dry_run else _confirm(service, options, preview)


def _say_what(options: argparse.Namespace, request: dict[str, object]) -> None:
    """Put into a preview request what part of the conversations is asked for, and the
    plugins' setting for the replies, so that imported turns are saved as live ones are."""
    for name in ("since", "until"):
        if getattr(options, name):
            request[name] = getattr(options, name)
    if options.span:
        request["range"] = options.span
    if os.environ.get("QUOTEMEM_CAPTURE_ASSISTANT"):
        request["capture_assistant"] = os.environ["QUOTEMEM_CAPTURE_ASSISTANT"]


def _confirm(service: _Service, options: argparse.Namespace, preview: Mapping[str, Any]) -> int:
    """Ask for the import that was previewed, and start it."""
    as_json = cast(bool, options.json)
    if not preview.get("turns"):
        print("Nothing to import.", file=sys.stderr)
        return 0
    if not options.yes:
        if not sys.stdin.isatty():
            print("quotemem import: run again with --yes to import without a question",
                  file=sys.stderr)
            return 1
        files = preview.get("host") == CHAT_FILE.key
        turns = preview["turns"]
        question = ("The local service received your files for preview. "
                    f"Start importing {_of(turns, 'turn')} now? [y/N] " if files else
                    f"Import {turns} turns now? Nothing is sent until you answer y. [y/N] ")
        if not _ask(question):
            print("Nothing was imported." if files else "Nothing was sent.", file=sys.stderr)
            if files:
                service.call("POST", "/agent/import/control", {
                    "job_id": preview.get("preview_id"), "action": "cancel"})
            return 0
    status, job = service.call("POST", "/agent/import/start",
                               {"preview_id": preview.get("preview_id")})
    if status != 200:
        return _fail(status, job)
    print(json.dumps(job, sort_keys=True) if as_json else
          f"Import started as {job.get('job_id')}; the service runs it in the background "
          "(`quotemem import status` shows it).")
    if not options.follow:
        return 0
    last = ""
    try:
        while True:
            time.sleep(2)
            status, document = service.call("GET", "/agent/import/status")
            if status != 200:
                return _fail(status, document)
            jobs = [entry for source in cast(list[dict[str, Any]], document.get("sources") or [])
                    for entry in cast(list[dict[str, Any]], source.get("jobs") or [])
                    if entry.get("job_id") == job.get("job_id")]
            if not jobs:
                return 1
            line = describe_job(jobs[0])
            if line != last:
                print(json.dumps(jobs[0], sort_keys=True) if as_json else line, flush=True)
                last = line
            if jobs[0].get("state") in ("done", "cancelled", "failed"):
                totals = cast(dict[str, Any], jobs[0].get("totals") or {})
                return 0 if jobs[0]["state"] == "done" and not totals.get("failed_adds") else 1
    except KeyboardInterrupt:
        print("\nStopped following; the import goes on in the service.", file=sys.stderr)
        return 0


# A chat file -----------------------------------------------------------------------------------
def describe_chat(name: str, chat: Mapping[str, Any]) -> list[str]:
    """What `chat_import.chat_document` holds, in plain lines."""
    from quotemem.agent.chat_import import LEFT_OUT
    from quotemem.agent.chat_shape import local_zone

    times = cast(dict[str, Any], chat["times"])
    dated = chat["since_ms"] is not None
    program = f"{chat['program']}, " if chat["program"] else ""
    lines = [f"{name}: {program}{_of(chat['conversations'], 'conversation')}, "
             f"{_of(chat['messages'], 'message')}"
             + (f", {_day(chat['since_ms'])} to {_day(chat['until_ms'])}" if dated else "")]
    lines.append("  read from: " + "; ".join(
        f"{field.replace('_', ' ')} = {path or 'each value of the file'}"
        for field, path in cast(dict[str, str], chat["fields"]).items()))
    if chat.get("csv_headers"):
        lines.append("  The first row supplies column names. Use --no-header to read it too.")
    lines.append("  who speaks:")
    known = {"me": "you", "person": "another person", "ai": "an AI",
             "leave_out": "left out", None: "not known"}
    speakers = cast(list[dict[str, Any]], chat["speakers"])
    lines.extend(f"    {row['name']}  {_of(row['messages'], 'message')}  ({known[row['who']]})"
                 + (f"  \"{row['example']}\"" if row["example"] else "") for row in speakers[:20])
    if further := sum(row["messages"] for row in speakers[20:]):
        lines.append(f"    further speakers  {_of(further, 'message')}")
    if others := chat["messages_of_further_speakers"]:
        lines.append(f"  You can choose roles for {len(speakers)} speakers. "
                     f"The import treats {_of(others, 'message')} from other speakers as "
                     "messages from people. These chats can go only into a dataset. "
                     "Split the file to choose roles for those speakers.")
    lines.append("  first messages:")
    lines.extend(
        "    " + (f"{_day(row['time_ms'])}  " if row["time_ms"] is not None else "")
        + f"{row['speaker']}: {row['text']}" for row in chat["first"])
    mine = [row["name"] for row in speakers if row["who"] == "me"]
    if mine and chat["conversations"] > 1:
        lines.append(f"  In {_of(chat['conversations_with_me'], 'conversation')} \""
                     + '", "'.join(mine[:5]) + "\" counts as you. If some are another "
                     "person's, their words would count as yours.")
    if chat.get("people"):
        lines.append("  Chats between people go only into a dataset. Other people's words "
                     "go to your model provider too.")
    if chat["suggested"]:
        lines.append(f"  {chat['suggested']} is in all of the conversations: perhaps you.")
    if times["without_a_zone"]:
        lines.append(f"  Times without a zone use this computer's time zone ({local_zone()}).")
    if times["of_the_message_before"]:
        lines.append(f"  {_of(times['of_the_message_before'], 'message')} without a time: the "
                     "time of the message before it counts.")
    if times["of_the_conversation"]:
        lines.append(f"  {_of(times['of_the_conversation'], 'message')} without a time: only "
                     "the time of the conversation is known.")
    questions = cast(list[dict[str, str]], chat["questions"])
    if times["none"] and dated:
        lines.append(f"  {_of(times['none'], 'message')} without a date.")
    elif times["none"] and not {"date", "time"} & {question["about"] for question in questions}:
        lines.append("  No dates are found in this file.")
    if times["none"]:
        lines.append("  Only a dataset can take these chats. " + (
            f"Your day {chat['day']} applies to conversations without dates." if chat.get("day")
            else "They stay undated unless you give --day YYYY-MM-DD. File order counts. "
                 "They can replace dated facts in the same dataset."))
    if chat["newest_first"]:
        lines.append("  The file begins with the newest message.")
    if chat["letters_mended"]:
        lines.append("  Its letters were saved wrongly (\"JosÃ©\" for \"José\") and are mended.")
    left = cast(dict[str, int], chat["left_out"])
    if left:
        lines.append("  left out: " + "; ".join(
            f"{words}: {left[key]:,}" for key, words in LEFT_OUT if key in left))
    files = cast(dict[str, int], chat["files"])
    if files["another_kind_of_chat"]:
        lines.append(f"  {_of(files['another_kind_of_chat'], 'file')} with another kind of chat. "
                     "Choose them in a second import.")
    if files["no_chat"]:
        lines.append(f"  {_of(files['no_chat'], 'file')} without a chat.")
    if questions:
        lines.append("  not certain:")
        lines.extend(f"    {question['text']}" for question in questions)
    if chat.get("changed"):
        lines.append("  Other fields are read than the last time, so messages that were imported "
                     "then come in again.")
    return lines


def _of(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _file_options(options: argparse.Namespace) -> list[str]:
    """The options that were given and mean only a chat file."""
    named = ("dataset", "into_my_memory", *_SPEAKERS, *(f"field_{name}" for name in _FIELDS),
             "date_order", "order", "encoding", "day", "no_header")
    return ["--" + name.removeprefix("field_").replace("_", "-") for name in named
            if getattr(options, name)]


def _answers(options: argparse.Namespace) -> dict[str, Any]:
    """The person's answers as a preview request takes them (`chat_import.Answers`)."""
    fields = {name: None if said == "none" else said for name in _FIELDS
              if (said := getattr(options, f"field_{name}")) is not None}
    who = {name: one for one in _SPEAKERS for name in cast(list[str], getattr(options, one))}
    found: dict[str, Any] = {"fields": fields, "who": who}
    if options.day:
        found["day"] = options.day
    if options.date_order:
        found["date_order"] = options.date_order
    if options.order:
        found["newest_first"] = options.order == "newest"
    if options.no_header:
        found["no_header"] = True
    if options.encoding:
        found["encoding"] = options.encoding
    return found


def _import_files(options: argparse.Namespace) -> int:
    """``quotemem import FILE ...``; the exit code."""
    from quotemem.agent.chat_files import known_encoding
    from quotemem.agent.chat_import import masked

    paths = [Path(os.path.expanduser(name)) for name in (
        options.target, options.name, *options.more) if name is not None]
    absent = [path for path in paths if not os.path.isfile(path)]
    wrong = None
    if absent:
        wrong = f"{masked(absent[0])} is no file" + (
            f", and no word of this command ({', '.join(_WORDS)})." if absent[0] is paths[0]
            else ". After a file only more files can stand.")
    elif options.projects or options.exclude_projects or options.exclude_sessions:
        wrong = "A chat file has no projects and no sessions to choose."
    elif options.encoding and not known_encoding(options.encoding):
        wrong = f"There is no encoding {masked(options.encoding)}."
    elif options.dry_run and (options.span or options.since or options.until):
        wrong = "With --dry-run a chat file is read whole: leave out the range and the dates."
    elif options.user and not options.into_my_memory:
        wrong = "--user is for --into-my-memory. Without that a chat file goes into a dataset " \
                "(--dataset NAME)."
    elif options.span == "new":
        wrong = "A chat file has no range new: messages that were imported before are left out " \
                "in any."
    if wrong:
        print(f"quotemem import: {wrong}", file=sys.stderr)
        return 2
    name = masked(paths[0].name) + (f" and {_of(len(paths) - 1, 'more file')}"
                                    if len(paths) > 1 else "")
    if options.dry_run:
        return _look_at_files(options, name, paths)
    return _import_chat(options, name, paths)


def _refused(name: str, document: Mapping[str, Any]) -> int:
    """Say why a chat file is not taken."""
    print(f"quotemem import: {name}: {document.get('message')}", file=sys.stderr)
    shown = cast(dict[str, str], document.get("shown") or {})
    if shown:
        print("Which line can you read? Run again with its --encoding:", file=sys.stderr)
    for encoding, line in shown.items():
        print(f"  --encoding {encoding}: {line}", file=sys.stderr)
    return 1


def _look_at_files(options: argparse.Namespace, name: str, paths: list[Path]) -> int:
    """Show what is understood of the files, without the service."""
    from quotemem.agent.chat_files import ChatParts
    from quotemem.agent.chat_import import Answers, look, refused

    try:
        answers = Answers.of(_answers(options))
        with refused(), ChatParts(paths, no_header=answers.no_header) as parts:
            files = look(parts, answers, (), now_ms=time.time_ns() // 1_000_000)
            if options.into_my_memory:
                files.check_destination(dataset=False)
            document = files.document()
    except ImportRefused as refusal:
        return _refused(name, {"message": refusal.message, **refusal.details})
    print(json.dumps(document, sort_keys=True) if options.json else "\n".join(
        [*describe_chat(name, document), "Nothing was sent or stored."]))
    return 0


def _hand_over(service: _Service, paths: list[Path]) -> tuple[int, dict[str, Any]]:
    """Give the files to the service in parts; its last answer, with the ``upload_id``."""
    from quotemem.agent.chat_folder import PART_BYTES

    status, answer = 200, dict[str, Any]()
    for number, path in enumerate(paths):
        size, offset = path.stat().st_size, 0
        with path.open("rb") as raw:
            while offset < size or not offset:
                # What a program adds to the file meanwhile comes with the next import.
                data = raw.read(due := min(PART_BYTES, size - offset))
                if len(data) < due:
                    return 409, {"message": "The file changed while it was read. Run the "
                                            "command again."}
                status, answer = service.call("POST", "/agent/import/file", {
                    **({"upload_id": answer["upload_id"]} if answer else {}), "file": number,
                    "name": path.name, "offset": offset, "total_bytes": size,
                    "data": base64.b64encode(data).decode("ascii")})
                if status != 200:
                    return status, answer
                offset += len(data)
                if not data:
                    break
    return status, answer


def _import_chat(options: argparse.Namespace, name: str, paths: list[Path]) -> int:
    """Import chat files: hand them over, show and ask what is open, preview and confirm."""
    from quotemem.agent.chat_import import masked
    from quotemem.agent.cli import memories_user
    from quotemem.agent.client import LOOPBACK_HOSTS

    service = _Service(options)
    if urlsplit(service.url).hostname not in LOOPBACK_HOSTS:
        print("quotemem import: a chat file is only given to a service on this computer.",
              file=sys.stderr)
        return 2
    status, document = _hand_over(service, paths)
    if status != 200:
        return _refused(name, document)
    request: dict[str, Any] = {"host": CHAT_FILE.key, "upload_id": document["upload_id"],
                               **_answers(options)}
    if options.dataset is not None:
        request["user_id"] = DATASET + cast(str, options.dataset)
    elif options.into_my_memory:
        request["user_id"] = memories_user(options.user, os.environ)
    _say_what(options, request)
    while True:
        status, preview = service.call("POST", "/agent/import/preview", request)
        if status != 200:
            return _refused(name, preview)
        chat = cast(dict[str, Any], preview["chat"])
        if options.json:
            print(json.dumps(preview, sort_keys=True))
        else:
            print("\n".join(describe_chat(name, chat)))
        if preview.get("preview_id") is not None:
            break
        if options.yes or not sys.stdin.isatty():
            print("quotemem import: nothing was imported. First answer:", file=sys.stderr)
            for question in cast(list[dict[str, Any]], chat["questions"]):
                if question["answer"] is not None:
                    print(f"  {question['text']}\n    {option_for(question)}", file=sys.stderr)
            return 1
        if not _ask_open(chat, request):
            print("Nothing was imported.", file=sys.stderr)
            return 1
    if not options.json:
        print("\n".join(describe_preview(preview)))
        if not str(preview["user_id"]).startswith(DATASET):
            print(f"  It goes into the memory of {masked(preview['user_id'])}. It cannot be taken "
                  "out again as a whole; a dataset can (--dataset NAME).")
    return _confirm(service, options, preview)


def option_for(question: Mapping[str, Any]) -> str:
    """The option that answers a question of a chat file."""
    answer = cast(str, question["answer"])
    return _OPTIONS.get(answer) or f"--{answer} FIELD" + (
        f", or --{answer} none" if None in question["choices"] else "")


def _ask_open(chat: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """Ask the person what the files leave open, and put his answers into the request; False
    when he gives none."""
    fields, who = request["fields"], request["who"]
    for question in cast(list[dict[str, Any]], chat["questions"]):
        answer = question["answer"]
        if answer == "who":
            for row in cast(list[dict[str, Any]], chat["speakers"]):
                if row["who"] is not None:
                    continue
                one = _choose(f"Who is {row['name']} ({_of(row['messages'], 'message')})? You "
                              "(m), an AI (a), another person (p) or to be left out (l): ", _WHO)
                if one is None:
                    return False
                who[row["name"]] = one
        elif answer == "date_order":
            order = _choose(f"{question['text']} (d, m or y): ",
                            {one: (one[0], one) for one in ("day", "month", "year")})
            if order is None:
                return False
            cast(dict[str, Any], request)["date_order"] = order
        elif answer == "newest_first":
            cast(dict[str, Any], request)["newest_first"] = _ask(f"{question['text']} [y/N] ")
        elif answer is not None:
            none = ", none" if None in question["choices"] else ""
            said = _said(f"{question['text']}\n  A field{none}, or Enter for what is read here: ")
            fields[answer] = None if none and said == "none" else said or \
                chat["fields"].get(answer)
    return True
