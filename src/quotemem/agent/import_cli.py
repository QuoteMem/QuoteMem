"""``quotemem import``: import a host's past conversations through the running service.

``quotemem import <host>`` (``claude-code``, ``codex`` or ``cursor``) asks the service for a
preview of the last 30 days (``--range 90d|all|new``, or ``--since``/``--until`` dates), prints
it and asks for confirmation; only a ``y`` (or ``--yes``) starts the import, which the service
runs as a background job. ``--dry-run`` stops after the preview; ``--follow`` prints the
progress until the job ends. ``quotemem import status`` lists every source's imports and
jobs; ``quotemem import pause|resume|cancel <job id>`` controls one. Use ``import held`` to
list decisions, ``import confirm REF`` to submit one again, or ``import drop REF ...`` to
discard one or more. The service and its token
are found as for ``quotemem memories``; the user is ``--user``, else ``QUOTEMEM_USER_ID``, else
the OS user name, the memory the plugins write to.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import httpx

from quotemem.agent.transcripts import HOSTS
from quotemem.core.errors import QuoteMemError

TOOL_TITLES = {"claude-code": "Claude Code", "codex": "Codex", "cursor": "Cursor"}
REASONS = {
    "forgotten_conversation": "from a forgotten conversation",
    "saved_live": "saved live by the plugin", "already_imported": "imported before",
    "command": "commands", "trivial": "acknowledgements", "secret_only": "only secrets",
    "untimed": "without a time", "in_progress": "still in progress",
    "excluded": "excluded", "duplicate": "in two files",
}
ACTIONS = ("status", "pause", "resume", "cancel")


class _Review(StrEnum):
    HELD = "held"
    CONFIRM = "confirm"
    DROP = "drop"


def add_import_command(operations: Any, url_help: str) -> argparse.ArgumentParser:
    """Register ``quotemem import``."""
    command = cast(argparse.ArgumentParser, operations.add_parser(
        "import", help="Import a tool's past conversations into memory (preview first)"))
    command.add_argument("target", choices=(*HOSTS, *ACTIONS, *_Review), metavar="host|action",
                         help=f"{', '.join(HOSTS)}; or {', '.join(ACTIONS)}; "
                              "held lists items, confirm REF resubmits one, drop REF ... discards")
    command.add_argument("name", nargs="?", default=None,
                         help="A job id, host (status) or item reference (confirm, drop)")
    command.add_argument("more", nargs="*", metavar="REF", help="Additional items to drop")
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
    command.add_argument("--user", default=None, help="The user (default: $QUOTEMEM_USER_ID, "
                                                      "else the OS user name)")
    command.add_argument("--dry-run", action="store_true", help="Show the preview only")
    command.add_argument("--yes", action="store_true", help="Import without asking")
    command.add_argument("--follow", action="store_true", help="Print progress until it ends")
    command.add_argument("--json", action="store_true", help="Print the service's answers")
    command.add_argument(
        "--data-dir", type=Path, default=None,
        help="The service's store directory, for its token file (default: "
             "$QUOTEMEM_DATA_DIR or ~/.local/share/quotemem)")
    command.add_argument("--url", default=None, help=url_help)
    command.add_argument("--timeout-seconds", type=float, default=600.0)
    return command


class _Service:
    """Authenticated requests to the running service, each after the listener check."""

    def __init__(self, options: argparse.Namespace) -> None:
        from quotemem.agent.client import service_token, service_url
        from quotemem.agent.settings import default_data_dir

        data_dir = (cast(Path | None, options.data_dir)
                    or default_data_dir(os.environ)).expanduser()
        self.url = service_url(cast(str | None, options.url), os.environ, data_dir)
        self.token = service_token(self.url, data_dir, os.environ)
        self.seconds = cast(float, options.timeout_seconds)

    def call(self, method: str, action: str, body: Mapping[str, object] | None = None,
             ) -> tuple[int, dict[str, Any]]:
        from quotemem.agent.client import ListenerClient, unreachable, verify_listener

        try:
            with ListenerClient(timeout_seconds=self.seconds) as client:
                target = verify_listener(self.url, self.token, timeout_seconds=self.seconds,
                                         client=client)
                response = client.request(
                    method, target + action,
                    headers={"Authorization": f"Bearer {self.token}"},
                    json=None if body is None else dict(body))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise unreachable(self.url) from None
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


def describe_preview(document: Mapping[str, Any]) -> list[str]:
    """The preview in plain lines."""
    span = cast(dict[str, Any], document.get("range") or {})
    label = {"30d": "the last 30 days", "90d": "the last 90 days", "all": "everything",
             "new": "what is new since the last import", "dates": "the dates given"}.get(
        str(span.get("label")), "")
    host = str(document.get("host"))
    lines = [f"{TOOL_TITLES.get(host, host)}: past conversations from {_day(span.get('since_ms'))} "
             f"to {_day(span.get('until_ms'))} ({label}), for user {document.get('user_id')}"]
    if not document.get("found"):
        lines.append("  No conversations of this tool were found on this computer.")
    lines.append(f"  {document.get('sessions', 0)} sessions, {document.get('turns', 0)} turns "
                 f"-> {document.get('adds', 0)} Adds ({document.get('messages', 0)} messages)")
    skipped = cast(dict[str, int], document.get("skipped") or {})
    if skipped:
        lines.append("  skipped turns: " + ", ".join(
            f"{count} {REASONS.get(reason, reason)}" for reason, count in skipped.items()))
    unreadable = cast(dict[str, int], document.get("unreadable_files") or {})
    if unreadable:
        lines.append("  files not read: " + ", ".join(
            f"{count} {reason.replace('_', ' ')}" for reason, count in unreadable.items()))
    if document.get("redaction"):
        redacted = document.get("redacted_messages", 0)
        lines.append(f"  secrets are redacted before anything is sent ({redacted} of the "
                     "messages had some)")
    if document.get("truncated_messages"):
        lines.append(f"  {document['truncated_messages']} long messages are cut to 12,000 "
                     "characters")
    estimate = cast(dict[str, Any], document.get("estimate") or {})
    basis = cast(dict[str, Any], estimate.get("basis") or {})
    cost = estimate.get("cost_usd")
    priced = (f"about ${cost:,.2f} at the configured prices" if isinstance(cost, int | float)
              else "no cost shown: set QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK and "
                   "QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK to see one")
    minutes = max(1, round(cast(int, estimate.get("seconds", 0)) / 60))
    if document.get("adds"):
        lines.append(
            f"  estimate: about {_count(estimate.get('chat_calls'))} chat calls and "
            f"{_count(estimate.get('embedding_calls'))} embedding calls to "
            f"{basis.get('chat_model') or 'the chat model'}, "
            f"{_count(estimate.get('input_tokens'))} input and "
            f"{_count(estimate.get('output_tokens'))} output tokens; {priced}; about "
            f"{minutes} minute{'' if minutes == 1 else 's'} (about "
            f"{basis.get('chat_calls_per_add', 3)} chat calls per Add of up to "
            f"{basis.get('turns_per_add', 3)} turns)")
    projects = cast(list[dict[str, Any]], document.get("projects") or [])
    if projects:
        lines.append("  projects: " + "; ".join(
            f"{row.get('project') or '(none)'} ({row.get('sessions')} sessions, "
            f"{row.get('turns')} turns)" for row in projects[:20])
            + ("; ..." if len(projects) > 20 else ""))
    return lines


def describe_job(job: Mapping[str, Any]) -> str:
    totals = cast(dict[str, Any], job.get("totals") or {})
    calls = cast(dict[str, int], totals.get("calls") or {})
    parts = [f"{job.get('job_id')} {TOOL_TITLES.get(str(job.get('host')), job.get('host'))} "
             f"{job.get('state')}"]
    if job.get("wait"):
        parts.append(f"waiting: {str(job['wait']).replace('_', ' ')}")
    parts.append(f"{totals.get('adds_done', 0)}/{totals.get('adds', 0)} Adds, "
                 f"{totals.get('turns_stored', 0)} of {totals.get('turns', 0)} turns stored, "
                 f"{totals.get('memories', 0)} memories created, {totals.get('held', 0)} held")
    skipped = cast(dict[str, int], totals.get("skipped") or {})
    if skipped:
        parts.append("skipped " + ", ".join(f"{count} {REASONS.get(reason, reason)}"
                                            for reason, count in skipped.items()))
    if totals.get("failed_adds"):
        parts.append(f"{totals['failed_adds']} Adds failed")
    parts.append(f"{calls.get('chat', 0)} chat and {calls.get('embedding', 0)} embedding calls")
    if job.get("held_hint"):
        parts.append(str(job["held_hint"]))
    return "; ".join(parts)


def _ask(question: str) -> bool:
    print(question, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _fail(status: int, document: Mapping[str, Any]) -> int:
    print(json.dumps({"status": "failed", "http_status": status, **document}, sort_keys=True),
          file=sys.stderr)
    return 1


def run_import(options: argparse.Namespace) -> int:
    """``quotemem import``; the exit code."""
    from quotemem.agent.cli import memories_user

    service = _Service(options)
    target = cast(str, options.target)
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
            if as_json:
                print(json.dumps(document, sort_keys=True))
                return 0
            for source in sources:
                if options.name not in (None, source.get("host")):
                    continue
                host = str(source.get("host"))
                found = "found" if source.get("found") else "none found"
                print(f"{TOOL_TITLES.get(host, host)} ({found})")
                for mark in cast(list[dict[str, Any]], source.get("imports") or []):
                    print(f"  imported for {mark.get('user_id')}: up to "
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
    for name in ("since", "until"):
        if getattr(options, name):
            request[name] = getattr(options, name)
    if options.span:
        request["range"] = options.span
    for name in ("projects", "exclude_projects", "exclude_sessions"):
        if getattr(options, name):
            request[name] = getattr(options, name)
    # The plugins' capture settings, so imported turns are saved as live ones are.
    if os.environ.get("QUOTEMEM_CAPTURE_ASSISTANT"):
        request["capture_assistant"] = os.environ["QUOTEMEM_CAPTURE_ASSISTANT"]
    if os.environ.get("QUOTEMEM_MAX_MESSAGE_CHARS"):
        request["max_message_chars"] = os.environ["QUOTEMEM_MAX_MESSAGE_CHARS"]
    status, preview = service.call("POST", "/agent/import/preview", request)
    if status != 200:
        return _fail(status, preview)
    print(json.dumps(preview, sort_keys=True) if as_json else "\n".join(
        describe_preview(preview)))
    if options.dry_run:
        return 0
    if not preview.get("turns"):
        print("Nothing to import.", file=sys.stderr)
        return 0
    if not options.yes:
        if not sys.stdin.isatty():
            print("quotemem import: run again with --yes to import without a question",
                  file=sys.stderr)
            return 1
        if not _ask(f"Import {preview.get('turns')} turns now? Nothing is sent until you "
                    "answer y. [y/N] "):
            print("Nothing was sent.", file=sys.stderr)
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
                return 0 if jobs[0].get("state") == "done" else 1
    except KeyboardInterrupt:
        print("\nStopped following; the import goes on in the service.", file=sys.stderr)
        return 0
