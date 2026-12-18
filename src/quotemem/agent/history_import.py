"""The past-history import: a preview, then a durable background job of the service.

``quotemem import <host>`` and the console's "Import past history" ask the running service
for a preview (`HistoryImports.preview`): it reads the host's own conversation files
(``agent.transcripts``) for a date range (the last 30 days unless the request names another,
90 days, any dates, everything, or only what is new since the last import) and answers the
exact sessions, turns and Adds it would send, what it skips and why, and an estimate of the
model calls, tokens, cost and time. Nothing is sent then. The preview is kept as a job in
state ``previewed`` for `PREVIEW_TTL_MS`; `HistoryImports.start` confirms that very job,
and only then does the service send anything.

A turn is sent as the plugins send a live one (``integrations/core/capture.mjs``): the same
gate (slash commands and acknowledgements are skipped), the same redaction of secrets unless
the service keeps them, the same cut at `MAX_MESSAGE_CHARS`, the original times with this
computer's UTC offset, and the session id ``<host>:<session>``. Turns go in batches of up to
`TURNS_PER_ADD` on a fixed grid of the session's turns, each one Add through the gateway with
``Prefer: respond-async`` and ``x-quotemem-client: import:<host>`` (the normal agent Add path:
normalization, extraction, review, privacy, names, the spend guard and the sources record).
Its request id comes from the session and the host's own turn ids, so a turn is never
stored twice: the job's turn ledger skips a turn already imported, and the service answers a
request id it already stored with its stored result. Turns at or after the time the service
first saw the host's live plugin are left to it.

The job lives in ``<data-dir>/console/imports.sqlite3`` (`IMPORTS_FILE`): mode 600, one
transaction per change, the job, its Adds (files, turn ids, request ids and times, never a
word of content), the turn ledger and each host's last import. One job runs per host at a
time. `HistoryImports.run`, a task of the service, sends one Add at a time and only while no
live Add is in flight or arrived in the last `LIVE_QUIET_MS`, with a `PACE_MS` gap; it stops
for the day at `IMPORT_SHARE` of a capped day's chat calls or budget and waits out a
``spend_cap_reached``. After a restart it resumes a running job, sending an Add it had sent
again under the same request id and body. Pause, resume and cancel take effect after the Add
in flight.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Literal, Protocol, cast

from quotemem.agent.secrets import redact_text
from quotemem.agent.transcripts import (
    HOSTS,
    Host,
    Said,
    Session,
    Turn,
    Unreadable,
    host_root,
    read_session,
    session_files,
    sha16,
    within,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri

IMPORTS_FILE: Final = Path("console") / "imports.sqlite3"
"""The jobs' file, relative to the data directory."""
FORMAT_VERSION: Final = 1
DEFAULT_DAYS: Final = 30
TURNS_PER_ADD: Final = 3
"""Turns per Add: the plugins' default ``QUOTEMEM_CAPTURE_EVERY``."""
MAX_MESSAGE_CHARS: Final = 12_000
"""The plugins' default ``QUOTEMEM_MAX_MESSAGE_CHARS``."""
REDACT_MARGIN: Final = 512
MAX_MESSAGES: Final = 256
MAX_CONTENT_BYTES: Final = 1_048_576
MAX_ID_CHARS: Final = 1024
PREVIEW_TTL_MS: Final = 30 * 60_000
IN_PROGRESS_MS: Final = 120_000
"""A session's last turn without an end marker, in a file changed this recently, may still
be going on: it is left for the plugin."""
LIVE_QUIET_MS: Final = 5_000
PACE_MS: Final = 1_000
IMPORT_SHARE: Final = 0.5
MAX_SESSIONS_LISTED: Final = 200
MAX_FILTERS: Final = 10_000
MAX_TRIES: Final = 5
POLL_LIMIT_MS: Final = 4 * 3_600_000
"""How long an acknowledged import Add is read back before it counts as failed."""
SESSION_CACHE: Final = 16
"""Sessions kept read (their turns only) while a job sends their Adds."""
CLIENT_PREFIX: Final = "import:"
TRUNCATION: Final = "\n[truncated by the QuoteMem import]"

# The estimate. An Add makes about three chat calls (measured), each reading the batch.
CHAT_CALLS_PER_ADD: Final = 3
EMBED_CALLS_PER_ADD: Final = 2
CALL_PROMPT_TOKENS: Final = 4_500
"""A chat call's instructions and context besides the batch's own words (measured: about
5,000 input tokens a call for a batch of three short turns)."""
CALL_OUTPUT_TOKENS: Final = 400
CHARS_PER_TOKEN: Final = 3
SECONDS_PER_ADD: Final = 15
"""Measured: 5 to 13 seconds an Add with the default chat model, waits for live turns aside."""

type State = Literal["previewed", "running", "paused", "done", "cancelled", "failed", "expired"]
type ItemState = Literal["pending", "sent", "stored", "skipped", "failed"]
ACTIVE: Final[frozenset[str]] = frozenset({"running", "paused"})
_SCHEMA: Final = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE import_job (job_id TEXT PRIMARY KEY, host TEXT NOT NULL, "
    "user_id TEXT NOT NULL, state TEXT NOT NULL, since_ms INTEGER, until_ms INTEGER NOT NULL, "
    "keep INTEGER NOT NULL, created_ms INTEGER NOT NULL, started_ms INTEGER, "
    "finished_ms INTEGER, updated_ms INTEGER NOT NULL, preview TEXT NOT NULL, "
    "totals TEXT NOT NULL, wait TEXT, error TEXT)",
    "CREATE TABLE import_item (job_id TEXT NOT NULL, seq INTEGER NOT NULL, "
    "session_id TEXT NOT NULL, path TEXT NOT NULL, turn_keys TEXT NOT NULL, "
    "at_ms INTEGER NOT NULL, request_id TEXT NOT NULL, turns INTEGER NOT NULL, "
    "state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, outcome TEXT, "
    "PRIMARY KEY (job_id, seq)) WITHOUT ROWID",
    "CREATE TABLE import_turn (host TEXT NOT NULL, user_id TEXT NOT NULL, "
    "turn TEXT NOT NULL, at_ms INTEGER NOT NULL, PRIMARY KEY (host, user_id, turn)) "
    "WITHOUT ROWID",
    "CREATE TABLE import_mark (host TEXT NOT NULL, user_id TEXT NOT NULL, "
    "until_ms INTEGER NOT NULL, at_ms INTEGER NOT NULL, turns INTEGER NOT NULL, "
    "memories INTEGER NOT NULL, PRIMARY KEY (host, user_id)) WITHOUT ROWID",
)
_TRIVIAL: Final = re.compile(
    r"^(ok(ay)?|k|thanks?( you)?|thx|ty|cool|nice|great|got it|hi|hello|hey|bye|好的?|好滴|嗯+|"
    r"哦+|噢+|谢谢(你)?|多谢|收到|明白了?|知道了|行|继续|在吗|你好)[\s.!?,。！？，~～]*$",
    re.IGNORECASE)
_HOST_MARKUP: Final = ("<command-name>", "<command-message>", "<command-args>",
                       "<local-command-", "<bash-input>", "<bash-stdout>", "<bash-stderr>",
                       "<task-notification>", "<user-prompt-submit-hook>",
                       "[Request interrupted")
"""How a host writes a command, its output or an interruption into the user's turn."""


class ImportRefused(Exception):
    """An import action the job cannot take now (``code``: ``import_busy``,
    ``import_expired``, ``import_not_found`` or ``import_state``). The import's own routes
    answer it (`quotemem.agent.import_routes`); it never reaches the memory routes."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def is_trivial(text: str) -> bool:
    """An acknowledgement or another message with nothing to remember (``isTrivial``)."""
    stripped = text.strip()
    return not stripped or _TRIVIAL.match(stripped) is not None


def is_command(text: str) -> bool:
    """A slash command or a shell escape (``isCommand``), or the host's own markup of one."""
    start = text.lstrip()
    if start.startswith("!") or start.startswith(_HOST_MARKUP):
        return True
    if not start.startswith("/"):
        return False
    name = start[1:].split(maxsplit=1)[0] if len(start) > 1 and not start[1].isspace() else ""
    return bool(name) and all(char.isalnum() or char in "_:-" for char in name)


def ends_with_question(text: str) -> bool:
    return text.rstrip().endswith(("?", "？"))


def local_offset(ms: int) -> int:
    """This computer's UTC offset in minutes at a time; 0 beyond 18 hours."""
    offset = datetime.fromtimestamp(ms / 1000).astimezone().utcoffset()
    minutes = 0 if offset is None else int(offset.total_seconds() // 60)
    return minutes if abs(minutes) <= 1080 else 0


@dataclass(slots=True)
class Wired:
    """The messages of one turn as they are sent, and what was changed on the way."""

    messages: list[dict[str, object]]
    redacted: int = 0
    truncated: int = 0


def wire_message(role: str, said: Said, *, at: int, keep: bool,
                 max_chars: int = MAX_MESSAGE_CHARS) -> tuple[dict[str, object] | None, bool, bool]:
    """One message as the plugins send it (``wireMessage``): redacted unless ``keep``, cut
    to ``max_chars``; None for a command, an empty text or one that is mostly a secret. Also
    whether it was redacted and whether it was cut."""
    text = said.text
    if not text or is_command(text):
        return None, False, False
    cut = len(text) > max_chars + REDACT_MARGIN
    said_text = text[:max_chars + REDACT_MARGIN] if cut else text
    redacted = False
    if not keep:
        said_text, secret_only, kinds = redact_text(said_text)
        if secret_only:
            return None, bool(kinds), False
        redacted = bool(kinds)
    content = said_text.strip()
    if not content:
        return None, redacted, False
    truncated = cut or len(content) > max_chars
    if truncated:
        content = content[:max_chars] + TRUNCATION
    message: dict[str, object] = {"role": role, "content": content, "timestamp": at}
    offset = local_offset(at)
    if offset:
        message["utc_offset_minutes"] = offset
    return message, redacted, truncated


@dataclass(frozen=True, slots=True)
class Capture:
    """The plugins' capture settings an import follows: ``assistant`` (the final reply is
    saved, ``QUOTEMEM_CAPTURE_ASSISTANT`` not ``none``) and ``max_chars``
    (``QUOTEMEM_MAX_MESSAGE_CHARS``)."""

    assistant: bool = True
    max_chars: int = MAX_MESSAGE_CHARS

    @classmethod
    def of(cls, request: Mapping[str, object], environment: Mapping[str, str]) -> Capture:
        """From a preview request, else the plugins' variables in ``environment``."""
        said = request.get("capture_assistant",
                           environment.get("QUOTEMEM_CAPTURE_ASSISTANT", "final"))
        chars = request.get("max_message_chars",
                            environment.get("QUOTEMEM_MAX_MESSAGE_CHARS", MAX_MESSAGE_CHARS))
        try:
            limit = int(cast(int | str, chars))
        except (TypeError, ValueError):
            limit = MAX_MESSAGE_CHARS
        return cls(str(said).strip().lower() != "none", min(500_000, max(200, limit)))

    def document(self) -> dict[str, object]:
        return {"assistant": self.assistant, "max_chars": self.max_chars}


DEFAULT_CAPTURE: Final = Capture()
"""The plugins' defaults: the final reply saved, messages cut at `MAX_MESSAGE_CHARS`."""


def wire_turn(turn: Turn, *, question: bool, keep: bool,
              max_chars: int = MAX_MESSAGE_CHARS, assistant: bool = True) -> Wired | str:
    """One turn's messages (``recordTurn``), or why it is skipped: ``command`` (only slash
    commands or host markup), ``trivial`` (only acknowledgements, not answering a question),
    ``secret_only`` (only secrets) or ``untimed`` (the host gives no time)."""
    first = turn.users[0].time_ms if turn.users else None
    if first is None:
        return "untimed"
    texts = [said for said in turn.users if not is_command(said.text)]
    if not texts:
        return "command"
    kept = [said for said in texts if (said.text.strip() if question else not is_trivial(
        said.text))]
    if not kept:
        return "trivial"
    wired = Wired([])
    last = first
    for said in kept:
        at = max(last, said.time_ms if said.time_ms is not None else last)
        message, redacted, truncated = wire_message("user", said, at=at, keep=keep,
                                                    max_chars=max_chars)
        wired.redacted += int(redacted)
        if message is not None:
            wired.messages.append(message)
            wired.truncated += int(truncated)
            last = at
    if not wired.messages:
        return "secret_only"
    reply = turn.assistant if assistant else None
    if reply is not None:
        at = max(last, reply.time_ms if reply.time_ms is not None else last)
        message, redacted, truncated = wire_message("assistant", reply, at=at, keep=keep,
                                                    max_chars=max_chars)
        wired.redacted += int(redacted)
        if message is not None:
            wired.messages.append(message)
            wired.truncated += int(truncated)
    return wired


def request_id(session_id: str, turns: Sequence[Turn]) -> str:
    """A batch's request id: the session, the turns' places and a hash of the host's turn
    ids, so the same turns always give the same id."""
    suffix = f":h{turns[0].ordinal}-{turns[-1].ordinal}:{sha16([turn.key for turn in turns])}"
    return f"{session_id[:MAX_ID_CHARS - len(suffix)]}{suffix}"


def turn_hash(host: str, session_id: str, key: str) -> str:
    """A turn's entry in the ledger: never its words. A Claude Code turn is its record's
    ``uuid`` alone, the same in every file that holds it (a resumed or forked session)."""
    return sha16(["turn", host, "" if host == "claude-code" else session_id, key])


# Plans ---------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlanRequest:
    """What a preview reads."""

    host: Host
    user_id: str
    since_ms: int | None
    until_ms: int
    label: str
    projects: tuple[str, ...] = ()
    exclude_projects: tuple[str, ...] = ()
    exclude_sessions: frozenset[str] = frozenset()


@dataclass(slots=True)
class PlannedAdd:
    """One Add of a plan."""

    session_id: str
    path: str
    turn_keys: list[str]
    at_ms: int
    request_id: str
    turns: int
    messages: int
    chars: int


@dataclass(slots=True)
class Plan:
    """A preview's counts and Adds."""

    request: PlanRequest
    adds: list[PlannedAdd] = field(default_factory=list[PlannedAdd])
    sessions: int = 0
    turns: int = 0
    messages: int = 0
    redacted: int = 0
    truncated: int = 0
    chars: int = 0
    skipped: dict[str, int] = field(default_factory=dict[str, int])
    unreadable: dict[str, int] = field(default_factory=dict[str, int])
    projects: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    listed: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    found: bool = False

    def skip(self, reason: str, count: int = 1) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + count


def _matches(project: str | None, filters: Sequence[str]) -> bool:
    if project is None:
        return False
    return any(project == entry or project.startswith(entry.rstrip("/") + "/")
               for entry in filters)


def session_adds(session: Session, request: PlanRequest, *, keep: bool, done: set[str],
                 live_since: int | None, now_ms: int, plan: Plan | None = None,
                 only: frozenset[str] | None = None, capture: Capture = DEFAULT_CAPTURE,
                 seen: set[str] | None = None, forgotten: bool = False,
                 keys: list[list[str]] | None = None,
                 ) -> list[tuple[list[Turn], list[dict[str, object]]]]:
    """The batches of one session to send, each with its messages, counting into ``plan``.

    ``only``: rebuild exactly these turns (a job sending a planned Add), ignoring the range,
    the ledger and the live cutoff, which the plan already applied. ``keys`` receives, for
    each batch, the host's turn id of each message (``x-quotemem-turns``).
    """
    sid = f"{session.host}:{session.session_id}"
    cells: dict[int, list[tuple[Turn, Wired]]] = {}
    question = False
    for index, turn in enumerate(session.turns):
        asked, reply = question, turn.assistant
        question = reply is not None and ends_with_question(reply.text)
        if only is not None:
            if turn.key not in only:
                continue
        else:
            at = turn.users[0].time_ms if turn.users else None
            if at is not None and (at >= request.until_ms or (
                    request.since_ms is not None and at < request.since_ms)):
                continue
            reason: str | None = None
            if forgotten:
                reason = "forgotten_conversation"
            elif at is None:
                reason = "untimed"
            elif live_since is not None and at >= live_since:
                reason = "saved_live"
            elif turn_hash(session.host, sid, turn.key) in done:
                reason = "already_imported"
            elif seen is not None and turn_hash(session.host, sid, turn.key) in seen:
                reason = "duplicate"
            elif index == len(session.turns) - 1 and not turn.ended and (
                    reply is None or now_ms - session.modified_ms < IN_PROGRESS_MS):
                reason = "in_progress"
            if reason is not None:
                if plan is not None:
                    plan.skip(reason)
                continue
        wired = wire_turn(turn, question=asked, keep=keep, max_chars=capture.max_chars,
                          assistant=capture.assistant)
        if isinstance(wired, str):
            if plan is not None:
                plan.skip(wired)
            continue
        cells.setdefault(turn.ordinal // TURNS_PER_ADD, []).append((turn, wired))
    batches: list[tuple[list[Turn], list[dict[str, object]]]] = []
    for cell in (cells[key] for key in sorted(cells)):
        messages = [message for _, wired in cell for message in wired.messages]
        size = sum(len(str(message["content"]).encode("utf-8", "surrogatepass"))
                   for message in messages)
        groups = [cell] if len(messages) <= MAX_MESSAGES and size <= MAX_CONTENT_BYTES \
            else [[entry] for entry in cell]
        for group in groups:
            batches.append(([turn for turn, _ in group],
                            [message for _, wired in group for message in wired.messages]))
            if keys is not None:
                keys.append([turn.key for turn, wired in group for _ in wired.messages])
        if plan is not None:
            for _, wired in cell:
                plan.redacted += wired.redacted
                plan.truncated += wired.truncated
    return batches


def build_plan(request: PlanRequest, *, environment: Mapping[str, str], keep: bool,
               done: set[str], live_since: int | None, now_ms: int,
               home: Path | None = None, capture: Capture = DEFAULT_CAPTURE,
               live_from: Callable[[str], int | Literal["forgotten_conversation"] | None]
               = lambda _session: None) -> Plan:
    """Read a host's files for a preview; no content is kept beyond the counts.

    ``live_since``: when the host's plugin was first seen; ``live_from(session)``: when the
    plugin's own Adds of one session begin in the store. A turn from the earlier on is the
    plugin's.
    """
    plan = Plan(request)
    seen: set[str] = set()
    root = host_root(request.host, environment, home)
    plan.found = root.is_dir()
    for path, modified in session_files(request.host, root):
        if request.since_ms is not None and modified < request.since_ms:
            continue
        try:
            session = read_session(request.host, path, modified, now_ms=now_ms)
        except Unreadable as error:
            plan.unreadable[error.reason] = plan.unreadable.get(error.reason, 0) + 1
            continue
        if session is None:
            continue
        excluded = session.session_id in request.exclude_sessions or _matches(
            session.project, request.exclude_projects) or (
            bool(request.projects) and not _matches(session.project, request.projects))
        sid = f"{session.host}:{session.session_id}"
        start = None if excluded else live_from(sid)
        cutoffs = [at for at in (live_since, start) if isinstance(at, int)]
        batches = session_adds(session, request, keep=keep, done=done,
                               live_since=min(cutoffs) if cutoffs else None, now_ms=now_ms,
                               plan=None if excluded else plan, capture=capture, seen=seen,
                               forgotten=start == "forgotten_conversation")
        turns = sum(len(turns) for turns, _ in batches)
        if excluded:
            if turns:
                plan.skip("excluded", turns)
            continue
        if not batches:
            continue
        seen.update(turn_hash(session.host, sid, turn.key) for turns_of, _ in batches
                    for turn in turns_of)
        plan.sessions += 1
        plan.turns += turns
        first = min(int(cast(int, batch[1][0]["timestamp"])) for batch in batches)
        last = max(int(cast(int, batch[1][-1]["timestamp"])) for batch in batches)
        for turns_of, messages in batches:
            chars = sum(len(str(message["content"])) for message in messages)
            plan.messages += len(messages)
            plan.chars += chars
            plan.adds.append(PlannedAdd(
                sid, str(path), [turn.key for turn in turns_of],
                int(cast(int, messages[0]["timestamp"])), request_id(sid, turns_of),
                len(turns_of), len(messages), chars))
        project = session.project or ""
        counts = plan.projects.setdefault(project, [0, 0])
        counts[0] += 1
        counts[1] += turns
        plan.listed.append({"session_id": session.session_id, "project": session.project,
                            "first_ms": first, "last_ms": last, "turns": turns})
    plan.adds.sort(key=lambda add: (add.at_ms, add.request_id))
    plan.listed.sort(key=lambda row: cast(int, row["last_ms"]), reverse=True)
    return plan


@dataclass(frozen=True, slots=True)
class Prices:
    """The configured prices in US dollars per million tokens (0: not set) and the model."""

    chat_input: float = 0.0
    chat_output: float = 0.0
    embedding: float = 0.0
    chat_model: str | None = None
    chat_host: str | None = None


def estimate(adds: int, chars: int, prices: Prices) -> dict[str, object]:
    """The model calls, tokens, cost and time an import of ``adds`` Adds holding ``chars``
    characters may take: an estimate, with its basis."""
    content = chars // CHARS_PER_TOKEN
    chat_calls = adds * CHAT_CALLS_PER_ADD
    input_tokens = chat_calls * CALL_PROMPT_TOKENS + CHAT_CALLS_PER_ADD * content
    output_tokens = chat_calls * CALL_OUTPUT_TOKENS
    embed_tokens = EMBED_CALLS_PER_ADD * content
    priced = prices.chat_input > 0 or prices.chat_output > 0
    cost = (input_tokens * prices.chat_input + output_tokens * prices.chat_output
            + embed_tokens * prices.embedding) / 1_000_000 if priced else None
    return {
        "estimate": True, "chat_calls": chat_calls, "embedding_calls": adds * EMBED_CALLS_PER_ADD,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "embedding_tokens": embed_tokens,
        "cost_usd": None if cost is None else round(cost, 4),
        "seconds": adds * (SECONDS_PER_ADD + PACE_MS // 1000),
        "basis": {
            "chat_calls_per_add": CHAT_CALLS_PER_ADD, "turns_per_add": TURNS_PER_ADD,
            "chat_model": prices.chat_model, "chat_host": prices.chat_host,
            "prices_per_mtok": {"chat_input": prices.chat_input,
                                "chat_output": prices.chat_output,
                                "embedding": prices.embedding} if priced else None,
            "seconds_per_add": SECONDS_PER_ADD,
        },
    }


# Ranges --------------------------------------------------------------------------------------
def _day_start(text: str) -> int:
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise QuoteMemError("invalid_request", "A date is YYYY-MM-DD")
    try:
        day = datetime.strptime(text, "%Y-%m-%d").astimezone()
    except ValueError:
        raise QuoteMemError("invalid_request", "A date is YYYY-MM-DD") from None
    return int(day.timestamp() * 1000)


def _moment(value: object, *, end: bool) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise QuoteMemError("invalid_request", "A date is YYYY-MM-DD or epoch milliseconds")
    if isinstance(value, int):
        if value < 0:
            raise QuoteMemError("invalid_request", "A time is not negative")
        return value
    if isinstance(value, str):
        start = _day_start(value)
        if not end:
            return start
        # Resolve the next local midnight with its own UTC offset after a clock change.
        following = datetime.fromtimestamp(start / 1000) + timedelta(days=1)
        return int(following.replace(hour=0, minute=0, second=0).timestamp() * 1000)
    raise QuoteMemError("invalid_request", "A date is YYYY-MM-DD or epoch milliseconds")


def resolve_range(request: Mapping[str, object], *, now_ms: int, mark: int | None,
                  ) -> tuple[int | None, int, str]:
    """``(since, until, label)`` of a preview request: ``range`` ``30d`` (the default),
    ``90d``, ``all`` or ``new`` (from the last import's end; 30 days without one), or
    ``since``/``until`` dates (YYYY-MM-DD in local time, ``until`` inclusive) or times."""
    label = request.get("range")
    since, until = request.get("since"), request.get("until")
    end = _moment(until, end=True)
    end = now_ms if end is None else min(end, now_ms)
    if since is not None:
        start = _moment(since, end=False)
        if start is not None and start >= end:
            raise QuoteMemError("invalid_request", "since must come before until")
        return start, end, "dates"
    if label in (None, "30d"):
        return end - DEFAULT_DAYS * 86_400_000, end, "30d"
    if label == "90d":
        return end - 90 * 86_400_000, end, "90d"
    if label == "all":
        return None, end, "all"
    if label == "new":
        # A day before the last import's end, so a turn then in progress is not missed; the
        # ledger skips the turns already imported.
        return (mark - 86_400_000 if mark is not None else end - DEFAULT_DAYS * 86_400_000), \
            end, "new"
    raise QuoteMemError("invalid_request", "range is 30d, 90d, all or new")


def _strings(value: object, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(cast(list[object], value)) > MAX_FILTERS or not all(
            isinstance(entry, str) and 0 < len(entry) <= 4096
            for entry in cast(list[object], value)):
        raise QuoteMemError("invalid_request", f"{name} is a list of names")
    return tuple(cast(list[str], value))


# The job file --------------------------------------------------------------------------------
class ImportStore:
    """The jobs, their Adds, the turn ledger and each host's last import (SQLite)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        ensure_private_directory(self.path.parent)
        for attempt in range(2):
            db: sqlite3.Connection | None = None
            try:
                os.close(open_private_file(self.path, os.O_RDWR | os.O_CREAT))
                db = sqlite3.connect(sqlite_uri(self.path), uri=True,
                                     check_same_thread=False, isolation_level=None)
                db.execute("PRAGMA secure_delete=ON")
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not tables:
                    db.execute("BEGIN IMMEDIATE")
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO meta VALUES ('format', ?)", (str(FORMAT_VERSION),))
                    db.execute("COMMIT")
                row = db.execute("SELECT value FROM meta WHERE key='format'").fetchone()
                if row is None or row[0] != str(FORMAT_VERSION):
                    raise sqlite3.DatabaseError("format")
                return db
            except sqlite3.DatabaseError:
                if db is not None:
                    db.close()
                if attempt:
                    raise
                # A file that is not this format is started again.
                for stale in (self.path, Path(f"{self.path}-journal")):
                    stale.unlink(missing_ok=True)
        raise AssertionError("unreachable")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def transact[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        """Run ``work`` in one transaction."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                result = work(self._db)
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
            return result

    def read[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return work(self._db)


def _totals(adds: int, turns: int, forgotten: int) -> dict[str, object]:
    skipped = {"forgotten_conversation": forgotten} if forgotten else {}
    return {"adds": adds, "turns": turns, "adds_done": 0, "turns_stored": 0, "memories": 0,
            "held": 0, "skipped": skipped, "failed_adds": 0, "calls": {"chat": 0, "embedding": 0},
            "tokens": {"chat_input": 0, "chat_output": 0, "embedding": 0}}


# The service the job runs in ---------------------------------------------------------------
class ServicePort(Protocol):
    """What the job needs from the running service."""

    def serving(self) -> bool:
        """Whether the store is open and Adds are served."""
        ...

    def live_adds(self) -> int:
        """Adds being answered or completing in the background (the import's own Add is
        never in flight when this is read)."""
        ...

    def usage(self) -> dict[str, int]:
        """Cumulative provider counters: ``chat_calls``, ``embedding_calls``,
        ``chat_input``, ``chat_output``, ``embedding_tokens``."""
        ...

    def spend(self) -> dict[str, object] | None:
        """The spend guard's snapshot; None when uncapped."""
        ...

    def keep_secrets(self) -> bool:
        ...

    def live_since(self, host: str) -> int | None:
        """When the service first saw the host's live plugin; None if never."""
        ...

    def session_labels(self, user_id: str) -> Callable[[str], str | None]:
        """Project tool-supplied titles for the preview only."""
        ...

    def live_session_start(self, user_id: str, session_id: str,
                           ) -> int | Literal["forgotten_conversation"] | None:
        """When the store's first Add of a session other than an import's was said; None
        when it holds none (or cannot tell)."""
        ...

    def prices(self) -> Prices:
        ...

    async def post(self, path: str, body: Mapping[str, object], headers: Mapping[str, str],
                   ) -> tuple[int, dict[str, str], bytes]:
        """One request through the service's own routes."""
        ...


type Sleep = Callable[[float], Awaitable[None]]


class HistoryImports:
    """Previews, jobs and the runner of the past-history import.

    Args:
        data_dir: The service's data directory.
        port: The running service.
        environment: Where the host folders' variables are read (`host_root`).
        release: The service release, named in the import's client header.
        clock_ms: The wall clock.
        home: The home folder the hosts' files are under (tests).
    """

    def __init__(self, data_dir: Path, port: ServicePort, *, environment: Mapping[str, str],
                 release: str = "", clock_ms: Callable[[], int] | None = None,
                 home: Path | None = None) -> None:
        self.port = port
        self.environment = dict(environment)
        self.release = release
        self.home = home
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self.store = ImportStore(data_dir.expanduser() / IMPORTS_FILE)
        self.wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sessions: dict[str, tuple[int, Session]] = {}
        self._turns: dict[str, list[str]] = {}
        """The host turn id of each message of an Add about to be sent (`body_of`)."""
        self._last_live_ms = 0
        self._last_sent_ms = 0
        self.log: Callable[[dict[str, object]], None] = lambda _line: None

    # Previews --------------------------------------------------------------------------------
    def plan_request(self, request: Mapping[str, object], default_user: str) -> PlanRequest:
        host = request.get("host")
        if host not in HOSTS:
            raise QuoteMemError("invalid_request", f"host is one of {', '.join(HOSTS)}")
        user = request.get("user_id", default_user)
        if not isinstance(user, str) or not 0 < len(user) <= 128:
            raise QuoteMemError("invalid_request", "user_id is 1 to 128 characters")
        mark = self.store.read(lambda db: db.execute(
            "SELECT until_ms FROM import_mark WHERE host=? AND user_id=?",
            (host, user)).fetchone())
        since, until, label = resolve_range(request, now_ms=self.clock_ms(),
                                            mark=None if mark is None else int(mark[0]))
        return PlanRequest(
            host, user, since, until, label,
            projects=_strings(request.get("projects"), "projects"),
            exclude_projects=_strings(request.get("exclude_projects"), "exclude_projects"),
            exclude_sessions=frozenset(_strings(request.get("exclude_sessions"),
                                                "exclude_sessions")))

    def preview(self, request: Mapping[str, object], *, default_user: str) -> dict[str, object]:
        """Scan the host's files and keep the plan as a job awaiting confirmation."""
        plan_request = self.plan_request(request, default_user)
        host, user = plan_request.host, plan_request.user_id
        busy = self.store.read(lambda db: db.execute(
            "SELECT 1 FROM import_job WHERE host=? AND state IN ('running','paused') LIMIT 1",
            (host,)).fetchone())
        if busy is not None:
            raise ImportRefused("import_busy", "An import of this source is under way")
        keep = self.port.keep_secrets()
        capture = Capture.of(request, self.environment)
        done = set(self.store.read(lambda db: [row[0] for row in db.execute(
            "SELECT turn FROM import_turn WHERE host=? AND user_id=?", (host, user))]))
        now = self.clock_ms()
        live_since = self.port.live_since(host)
        plan = build_plan(plan_request, environment=self.environment, keep=keep, done=done,
                          live_since=live_since, now_ms=now, home=self.home, capture=capture,
                          live_from=lambda session: self.port.live_session_start(user, session))
        labels = self.port.session_labels(user)
        listed = plan.listed[:MAX_SESSIONS_LISTED]
        for row in listed:
            row["session_id"] = labels(str(row["session_id"]))
        job_id = f"imp-{secrets.token_hex(8)}"
        document: dict[str, object] = {
            "preview_id": job_id, "host": host, "user_id": user, "found": plan.found,
            "range": {"label": plan_request.label, "since_ms": plan_request.since_ms,
                      "until_ms": plan_request.until_ms},
            "live_since_ms": live_since, "redaction": not keep, "capture": capture.document(),
            "sessions": plan.sessions, "turns": plan.turns, "adds": len(plan.adds),
            "messages": plan.messages, "redacted_messages": plan.redacted,
            "truncated_messages": plan.truncated, "skipped": dict(sorted(plan.skipped.items())),
            "unreadable_files": dict(sorted(plan.unreadable.items())),
            "projects": [{"project": project or None, "sessions": counts[0], "turns": counts[1]}
                         for project, counts in sorted(plan.projects.items())],
            "session_list": listed,
            "sessions_listed": min(len(plan.listed), MAX_SESSIONS_LISTED),
            "estimate": estimate(len(plan.adds), plan.chars, self.port.prices()),
            "expires_at_ms": now + PREVIEW_TTL_MS,
        }

        def keep_plan(db: sqlite3.Connection) -> None:
            # A newer preview of the host replaces an unconfirmed one.
            stale = [row[0] for row in db.execute(
                "SELECT job_id FROM import_job WHERE host=? AND state='previewed'", (host,))]
            for old in stale:
                db.execute("DELETE FROM import_item WHERE job_id=?", (old,))
                db.execute("DELETE FROM import_job WHERE job_id=?", (old,))
            totals = _totals(len(plan.adds), plan.turns,
                             plan.skipped.get("forgotten_conversation", 0))
            summary = {name: value for name, value in document.items()
                       if name not in ("session_list", "projects")}
            db.execute(
                "INSERT INTO import_job VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, host, user, "previewed", plan_request.since_ms,
                 plan_request.until_ms, int(keep), now, None, None, now,
                 json.dumps(summary, sort_keys=True), json.dumps(totals), None, None))
            db.executemany(
                "INSERT INTO import_item VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(job_id, seq, add.session_id, add.path, json.dumps(add.turn_keys), add.at_ms,
                  add.request_id, add.turns, "pending", 0, None)
                 for seq, add in enumerate(plan.adds)])

        self.store.transact(keep_plan)
        self.log({"event": "import_previewed", "host": host, "adds": len(plan.adds),
                  "turns": plan.turns})
        return document

    def start(self, preview_id: object) -> dict[str, object]:
        """Confirm a preview: its job starts. Nothing was sent before."""
        if not isinstance(preview_id, str):
            raise QuoteMemError("invalid_request", "preview_id is required")
        now = self.clock_ms()
        keep = self.port.keep_secrets()

        def confirm(db: sqlite3.Connection) -> str:
            row = db.execute("SELECT host, state, created_ms FROM import_job WHERE job_id=?",
                             (preview_id,)).fetchone()
            if row is None or row[1] != "previewed":
                raise ImportRefused("import_not_found", "No preview with this id is waiting")
            if now - int(row[2]) > PREVIEW_TTL_MS:
                db.execute("UPDATE import_job SET state='expired', updated_ms=? WHERE job_id=?",
                           (now, preview_id))
                return "expired"
            busy = db.execute("SELECT 1 FROM import_job WHERE host=? AND state IN "
                              "('running','paused') LIMIT 1", (row[0],)).fetchone()
            if busy is not None:
                raise ImportRefused("import_busy", "An import of this source is under way")
            # An import of the host that ended after this preview may have stored some of its
            # turns, and the secrets setting decides what is sent: either change needs a new
            # preview.
            later = db.execute("SELECT 1 FROM import_job WHERE host=? AND finished_ms > ? "
                               "AND state IN ('done','cancelled','failed') LIMIT 1",
                               (row[0], int(row[2]))).fetchone()
            kept = db.execute("SELECT keep FROM import_job WHERE job_id=?",
                              (preview_id,)).fetchone()
            if later is not None or bool(kept[0]) != keep:
                db.execute("UPDATE import_job SET state='expired', updated_ms=? WHERE job_id=?",
                           (now, preview_id))
                return "expired"
            db.execute("UPDATE import_job SET state='running', started_ms=?, updated_ms=? "
                       "WHERE job_id=?", (now, now, preview_id))
            return "running"

        state = self.store.transact(confirm)
        if state == "expired":
            raise ImportRefused("import_expired", "The preview expired; preview again")
        self._poke()
        self.log({"event": "import_started", "job": preview_id})
        return self.job(preview_id)

    def control(self, job_id: object, action: object) -> dict[str, object]:
        """``pause``, ``resume`` or ``cancel`` a job; it takes effect after the Add in flight."""
        if not isinstance(job_id, str) or action not in ("pause", "resume", "cancel"):
            raise QuoteMemError("invalid_request", "job_id and action pause|resume|cancel")
        now = self.clock_ms()
        moves = {"pause": ({"running"}, "paused"), "resume": ({"paused"}, "running"),
                 "cancel": ({"running", "paused", "previewed"}, "cancelled")}
        allowed, target = moves[cast(str, action)]

        def move(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT state FROM import_job WHERE job_id=?",
                             (job_id,)).fetchone()
            if row is None:
                raise ImportRefused("import_not_found", "No import with this id")
            if row[0] not in allowed:
                raise ImportRefused("import_state", f"The import is {row[0]}")
            finished = now if target == "cancelled" else None
            db.execute("UPDATE import_job SET state=?, updated_ms=?, wait=NULL, "
                       "finished_ms=COALESCE(?, finished_ms) WHERE job_id=?",
                       (target, now, finished, job_id))

        self.store.transact(move)
        self._poke()
        return self.job(job_id)

    def _poke(self) -> None:
        """Wake the runner; safe from any thread (the routes run these calls in threads)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self.wake.set)
        except RuntimeError:
            pass

    # Reads -----------------------------------------------------------------------------------
    def job(self, job_id: str) -> dict[str, object]:
        def read(db: sqlite3.Connection) -> dict[str, object]:
            row = db.execute(
                "SELECT job_id, host, user_id, state, since_ms, until_ms, created_ms, "
                "started_ms, finished_ms, updated_ms, preview, totals, wait, error "
                "FROM import_job WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise ImportRefused("import_not_found", "No import with this id")
            return _job_document(row)

        return self.store.read(read)

    def status(self, host: object = None) -> dict[str, object]:
        """Every host: whether its folder exists, its last import and its jobs, newest first."""
        if host is not None and host not in HOSTS:
            raise QuoteMemError("invalid_request", f"host is one of {', '.join(HOSTS)}")
        now = self.clock_ms()

        def read(db: sqlite3.Connection) -> dict[str, object]:
            jobs = [_job_document(row) for row in db.execute(
                "SELECT job_id, host, user_id, state, since_ms, until_ms, created_ms, "
                "started_ms, finished_ms, updated_ms, preview, totals, wait, error "
                "FROM import_job WHERE state != 'previewed' OR created_ms > ? "
                "ORDER BY created_ms DESC LIMIT 50", (now - PREVIEW_TTL_MS,))]
            marks = {(row[0], row[1]): row for row in db.execute(
                "SELECT host, user_id, until_ms, at_ms, turns, memories FROM import_mark")}
            return {"jobs": jobs, "marks": marks}

        found = self.store.read(read)
        jobs = cast(list[dict[str, object]], found["jobs"])
        marks = cast(dict[tuple[str, str], tuple[object, ...]], found["marks"])
        sources: list[dict[str, object]] = []
        for name in HOSTS:
            if host is not None and name != host:
                continue
            root = host_root(name, self.environment, self.home)
            sources.append({
                "host": name, "found": root.is_dir(), "live_since_ms": self.port.live_since(name),
                "imports": [{"user_id": user, "until_ms": row[2], "at_ms": row[3],
                             "turns": row[4], "memories": row[5]}
                            for (mark_host, user), row in sorted(marks.items())
                            if mark_host == name],
                "jobs": [job for job in jobs if job["host"] == name][:10],
            })
        return {"now_ms": now, "sources": sources}

    # The runner ------------------------------------------------------------------------------
    def _next(self) -> tuple[str, str, str, bool, dict[str, object]] | None:
        """The next Add: ``(job, host, user, keep, item)``. First an Add a cancelled job had
        sent, read back so its turns are known stored; then the oldest running job's, a job
        with none left being finished first. ``item["capture"]``: the job's capture settings,
        ``item["settling"]``: the Add belongs to a cancelled job."""
        now = self.clock_ms()

        def pick(db: sqlite3.Connection) -> tuple[str, str, str, bool, dict[str, object]] | None:
            jobs = db.execute(
                "SELECT job_id, host, user_id, keep, state, preview FROM import_job "
                "WHERE state IN ('running','cancelled') "
                "ORDER BY state='running', started_ms, job_id").fetchall()
            for job_id, host, user, keep, state, preview in jobs:
                settling = state == "cancelled"
                item = db.execute(
                    "SELECT seq, session_id, path, turn_keys, at_ms, request_id, turns, state, "
                    "tries FROM import_item WHERE job_id=? AND state IN "
                    + ("('sent')" if settling else "('sent','pending')")
                    + " ORDER BY state='pending', seq LIMIT 1", (job_id,)).fetchone()
                if item is None:
                    if not settling:
                        _finish(db, job_id, host, user, now)
                    continue
                found: object = cast(dict[str, object], json.loads(preview)).get("capture")
                capture = cast(dict[str, object], found) if isinstance(found, dict) else {}
                return job_id, host, user, bool(keep), {
                    "seq": item[0], "session_id": item[1], "path": item[2],
                    "turn_keys": json.loads(item[3]), "at_ms": item[4], "request_id": item[5],
                    "turns": item[6], "state": item[7], "tries": item[8],
                    "capture": capture, "settling": settling}
            return None

        return self.store.transact(pick)

    def _session(self, host: Host, path: Path) -> Session | None:
        try:
            modified = int(path.lstat().st_mtime * 1000)
        except OSError:
            return None
        cached = self._sessions.pop(str(path), None)
        if cached is not None and cached[0] == modified:
            self._sessions[str(path)] = cached
            return cached[1]
        try:
            session = read_session(host, path, modified, now_ms=self.clock_ms())
        except Unreadable:
            return None
        if session is not None:
            self._sessions[str(path)] = (modified, session)
            while len(self._sessions) > SESSION_CACHE:
                del self._sessions[next(iter(self._sessions))]
        return session

    def body_of(self, host: Host, user: str, keep: bool, item: Mapping[str, object],
                ) -> dict[str, object] | None:
        """The Add of a planned item, read again from its file; None when its turns are gone
        or changed."""
        path = Path(cast(str, item["path"]))
        if not within(path, host_root(host, self.environment, self.home)):
            return None
        session = self._session(host, path)
        keys = cast(list[str], item["turn_keys"])
        if session is None:
            return None
        sid = f"{host}:{session.session_id}"
        never = PlanRequest(host, user, None, 0, "")
        settings = cast(dict[str, object], item.get("capture") or {})
        capture = Capture(bool(settings.get("assistant", True)),
                          int(cast(int, settings.get("max_chars", MAX_MESSAGE_CHARS))))
        turn_keys: list[list[str]] = []
        batches = session_adds(session, never, keep=keep, done=set(), live_since=None,
                               now_ms=self.clock_ms(), only=frozenset(keys), capture=capture,
                               keys=turn_keys)
        for (turns, messages), said in zip(batches, turn_keys, strict=True):
            # A rotated id (`_rotate`) keeps the planned id as its start.
            if [turn.key for turn in turns] == keys and sid == item["session_id"] \
                    and cast(str, item["request_id"]).startswith(request_id(sid, turns)):
                self._turns[cast(str, item["request_id"])] = said
                return {"user_id": user, "session_id": sid, "request_id": item["request_id"],
                        "messages": messages}
        return None

    def _set_wait(self, job_id: str, wait: str | None) -> None:
        self.store.transact(lambda db: db.execute(
            "UPDATE import_job SET wait=? WHERE job_id=? AND state='running'", (wait, job_id)))

    def _state_of(self, job_id: str) -> str | None:
        row = self.store.read(lambda db: db.execute(
            "SELECT state FROM import_job WHERE job_id=?", (job_id,)).fetchone())
        return None if row is None else cast(str, row[0])

    async def _gate(self, job_id: str, sleep: Sleep, *, settling: bool = False) -> bool:
        """Wait until an import Add may go: serving, no live Add for `LIVE_QUIET_MS`, the
        pace kept and the day's share left. False when the job is no longer running (or,
        ``settling``, no longer cancelled)."""
        while True:
            if self._state_of(job_id) != ("cancelled" if settling else "running"):
                return False
            now = self.clock_ms()
            wait: str | None = None
            if not self.port.serving():
                wait = "service_starting"
            elif self.port.live_adds() > 0:
                self._last_live_ms = now
                wait = "live_turns"
            elif now - self._last_live_ms < LIVE_QUIET_MS:
                wait = "live_turns"
            elif now - self._last_sent_ms < PACE_MS:
                wait = None
            else:
                spend = self.port.spend()
                if spend is not None and _over_share(spend):
                    wait = "daily_share"
                else:
                    self._set_wait(job_id, None)
                    return True
            self._set_wait(job_id, wait)
            await sleep(0.5 if wait != "daily_share" else 60)

    async def _send(self, host: str, keep: bool, body: Mapping[str, object], sleep: Sleep,
                    job_id: str = "", settling: bool = False,
                    ) -> tuple[int, dict[str, object], dict[str, str]]:
        """Send one Add and read it until it is stored or refused. Status 0: left in flight
        (the job was paused or cancelled; it is read again later under the same id); 504
        ``import_timeout``: still not stored after `POLL_LIMIT_MS`."""
        started = self.clock_ms()
        turns = self._turns.pop(cast(str, body.get("request_id")), None)
        headers = {"prefer": "respond-async",
                   **({} if turns is None else {"x-quotemem-turns": json.dumps(turns)}),
                   "x-quotemem-client": f"{CLIENT_PREFIX}{host}" + (
                       f"/{self.release}" if 0 < len(self.release) <= 32 and all(
                           char.isascii() and (char.isalnum() or char in "._+-")
                           for char in self.release) else "")}
        if keep:
            headers["x-quotemem-secrets"] = "kept"
        polls = 0
        while True:
            status, answer_headers, raw = await self.port.post("/memory/add", body, headers)
            try:
                document: object = json.loads(raw) if raw else {}
            except ValueError:
                document = {}
            if not isinstance(document, dict):
                document = {}
            if status != 202:
                return status, cast(dict[str, object], document), answer_headers
            if job_id and self._state_of(job_id) != ("cancelled" if settling else "running"):
                return 0, {}, {}
            if self.clock_ms() - started > POLL_LIMIT_MS:
                return 504, {"code": "import_timeout"}, {}
            polls += 1
            hint = _retry_after(answer_headers)
            await sleep(min(60.0, hint) if hint is not None else min(3.0, 2.0 ** min(polls, 2)))

    async def run_once(self, sleep: Sleep) -> bool:
        """Send the next Add of a running job; False when there is none."""
        picked = await asyncio.to_thread(self._next)
        if picked is None:
            return False
        job_id, host, user, keep, item = picked
        settling = bool(item.get("settling"))
        if not settling and self.port.keep_secrets() != keep:
            # What may be sent changed with the secrets setting: preview again.
            await asyncio.to_thread(self._fail, job_id, "secrets_setting_changed")
            return True
        if cast(int, item["tries"]) >= 2 * MAX_TRIES:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                    {"code": "too_many_tries"}, None)
            return True
        if not await self._gate(job_id, sleep, settling=settling):
            return True
        # The conversation may have been forgotten while this job waited.
        start = await asyncio.to_thread(self.port.live_session_start, user,
                                        cast(str, item["session_id"]))
        if start == "forgotten_conversation":
            await asyncio.to_thread(self._settle, job_id, host, user, item, "skipped",
                                    {"reason": start}, None)
            return True
        body = await asyncio.to_thread(self.body_of, cast(Host, host), user, keep, item)
        seq = cast(int, item["seq"])
        if body is None:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "skipped",
                                    {"reason": "changed"}, None)
            return True
        await asyncio.to_thread(self._mark_sent, job_id, seq)
        before = self.port.usage()
        status, document, headers = await self._send(host, keep, body, sleep, job_id, settling)
        after = self.port.usage()
        self._last_sent_ms = self.clock_ms()
        used = {name: max(0, after.get(name, 0) - before.get(name, 0)) for name in after}
        code = document.get("code")
        if status == 0:
            return True
        if status == 200:
            report = document.get("agent")
            agent = cast(dict[str, object], report) if isinstance(report, dict) else {}
            reasons = agent.get("reasons")
            count = (cast(dict[str, object], reasons).get("possible_restatement")
                     if isinstance(reasons, dict) else None)
            held = count if type(count) is int else 0
            if agent.get("refused_units"):
                await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                        {"status": status, "code": "extraction_refused",
                                         "held": held}, used)
                return True
            added = agent.get("added")
            await asyncio.to_thread(self._settle, job_id, host, user, item, "stored", {
                "status": 200, "held": held, "memories": added if isinstance(added, int) else 0},
                used)
        elif status == 429 and code == "spend_cap_reached":
            self._set_wait(job_id, "daily_limit")
            hint = _retry_after(headers)
            await sleep(min(3600.0, hint if hint is not None else 600.0))
        elif status in (429, 503) or status >= 500:
            tries = cast(int, item["tries"]) + 1
            if tries >= MAX_TRIES and status >= 500 and status != 503:
                await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                        {"status": status, "code": code}, used)
            else:
                hint = _retry_after(headers)
                await sleep(min(300.0, hint if hint is not None else 5.0 * tries))
        elif status == 422 and code == "operation_conflict":
            # Nothing was stored under this id now (a forget or a change committed while it
            # was admitted, an acknowledgement that expired, or other words stored under it
            # before): the turns go again under a new id.
            if cast(int, item["tries"]) + 1 >= MAX_TRIES:
                await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                        {"status": status, "code": code}, used)
            else:
                await asyncio.to_thread(self._rotate, job_id, item)
        elif status in (401, 403):
            await asyncio.to_thread(self._fail, job_id, f"refused_{status}")
        else:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                    {"status": status, "code": code}, used)
        return True

    def _rotate(self, job_id: str, item: Mapping[str, object]) -> None:
        """Give an Add a new request id: its planned id with ``:r<tries>``."""
        planned = cast(str, item["request_id"])
        if planned.rsplit(":", 1)[-1].startswith("r"):
            planned = planned.rsplit(":", 1)[0]
        rotated = f"{planned[:MAX_ID_CHARS - 4]}:r{int(cast(int, item['tries'])) + 1}"
        self.store.transact(lambda db: db.execute(
            "UPDATE import_item SET request_id=? WHERE job_id=? AND seq=?",
            (rotated, job_id, item["seq"])))

    def _mark_sent(self, job_id: str, seq: int) -> None:
        self.store.transact(lambda db: db.execute(
            "UPDATE import_item SET state='sent', tries=tries+1 WHERE job_id=? AND seq=?",
            (job_id, seq)))

    def _fail(self, job_id: str, error: str) -> None:
        now = self.clock_ms()
        self.store.transact(lambda db: db.execute(
            "UPDATE import_job SET state='failed', error=?, finished_ms=?, updated_ms=? "
            "WHERE job_id=?", (error, now, now, job_id)))

    def _settle(self, job_id: str, host: str, user: str, item: Mapping[str, object],
                state: ItemState, outcome: dict[str, object],
                used: Mapping[str, int] | None) -> None:
        now = self.clock_ms()
        keys = cast(list[str], item["turn_keys"])
        session = cast(str, item["session_id"])

        def settle(db: sqlite3.Connection) -> None:
            db.execute("UPDATE import_item SET state=?, outcome=? WHERE job_id=? AND seq=?",
                       (state, json.dumps(outcome, sort_keys=True), job_id, item["seq"]))
            row = db.execute("SELECT totals FROM import_job WHERE job_id=?",
                             (job_id,)).fetchone()
            totals = cast(dict[str, object], json.loads(row[0]))
            totals["held"] = (cast(int, totals.get("held", 0))
                              + cast(int, outcome.get("held", 0)))
            totals["adds_done"] = cast(int, totals["adds_done"]) + 1
            if state == "stored":
                totals["turns_stored"] = cast(int, totals["turns_stored"]) + len(keys)
                totals["memories"] = cast(int, totals["memories"]) + cast(
                    int, outcome.get("memories", 0))
            elif state == "skipped":
                skipped = cast(dict[str, int], totals["skipped"])
                reason = str(outcome.get("reason"))
                skipped[reason] = skipped.get(reason, 0) + len(keys)
            else:
                totals["failed_adds"] = cast(int, totals["failed_adds"]) + 1
            if used:
                calls = cast(dict[str, int], totals["calls"])
                tokens = cast(dict[str, int], totals["tokens"])
                calls["chat"] += used.get("chat_calls", 0)
                calls["embedding"] += used.get("embedding_calls", 0)
                tokens["chat_input"] += used.get("chat_input", 0)
                tokens["chat_output"] += used.get("chat_output", 0)
                tokens["embedding"] += used.get("embedding_tokens", 0)
            db.execute("UPDATE import_job SET totals=?, updated_ms=? WHERE job_id=?",
                       (json.dumps(totals, sort_keys=True), now, job_id))
            if state in ("stored", "skipped"):
                db.executemany("INSERT OR IGNORE INTO import_turn VALUES (?,?,?,?)",
                               [(host, user, turn_hash(host, session, key), now)
                                for key in keys])

        self.store.transact(settle)

    async def run(self, stop: asyncio.Event, *, sleep: Sleep | None = None) -> None:
        """Run the jobs until ``stop`` is set."""
        async def pause(seconds: float) -> None:
            if stop.is_set():
                raise asyncio.CancelledError
            try:
                await asyncio.wait_for(stop.wait(), seconds)
            except TimeoutError:
                return
            raise asyncio.CancelledError

        waiter = sleep or pause
        self._loop = asyncio.get_running_loop()
        try:
            while not stop.is_set():
                try:
                    worked = await self.run_once(waiter)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # noqa: BLE001 - the runner outlives one bad Add
                    self.log({"event": "import_error", "error": type(error).__name__})
                    worked = False
                    await waiter(5)
                if not worked:
                    self.wake.clear()
                    try:
                        await asyncio.wait_for(self._woken(stop), 5)
                    except TimeoutError:
                        pass
        except asyncio.CancelledError:
            return

    async def _woken(self, stop: asyncio.Event) -> None:
        waits = [asyncio.ensure_future(self.wake.wait()), asyncio.ensure_future(stop.wait())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiting in waits:
                waiting.cancel()


def _finish(db: sqlite3.Connection, job_id: str, host: str, user: str, now: int) -> None:
    row = db.execute("SELECT until_ms, totals FROM import_job WHERE job_id=?",
                     (job_id,)).fetchone()
    totals = cast(dict[str, object], json.loads(row[1]))
    db.execute("UPDATE import_job SET state='done', finished_ms=?, updated_ms=?, wait=NULL "
               "WHERE job_id=?", (now, now, job_id))
    previous = db.execute("SELECT until_ms, turns, memories FROM import_mark WHERE host=? "
                          "AND user_id=?", (host, user)).fetchone()
    until = int(row[0]) if previous is None else max(int(row[0]), int(previous[0]))
    turns = cast(int, totals["turns_stored"]) + (0 if previous is None else int(previous[1]))
    memories = cast(int, totals["memories"]) + (0 if previous is None else int(previous[2]))
    db.execute("INSERT OR REPLACE INTO import_mark VALUES (?,?,?,?,?,?)",
               (host, user, until, now, turns, memories))


def _job_document(row: Sequence[object]) -> dict[str, object]:
    (job_id, host, user, state, since, until, created, started, finished, updated, preview,
     totals, wait, error) = row
    counts = json.loads(cast(str, totals))
    counts.setdefault("held", 0)  # Jobs started before review counts were recorded.
    hint = ("Run `quotemem import held` for this user to review the original messages "
            "in your own copy and confirm or drop each item." if counts["held"] else None)
    return {"job_id": job_id, "host": host, "user_id": user, "state": state,
            "range": {"since_ms": since, "until_ms": until}, "created_ms": created,
            "started_ms": started, "finished_ms": finished, "updated_ms": updated,
            "preview": json.loads(cast(str, preview)), "totals": counts, "held_hint": hint,
            "wait": wait, "error": error}


def _retry_after(headers: Mapping[str, str]) -> float | None:
    for name, value in headers.items():
        if name.lower() == "retry-after":
            try:
                return max(0.1, float(value))
            except ValueError:
                return None
    return None


def _over_share(spend: Mapping[str, object]) -> bool:
    """Whether a capped day has used `IMPORT_SHARE` of its chat calls or budget."""
    limits = cast(dict[str, object], spend.get("limits") or {})
    calls = cast(dict[str, object], spend.get("calls") or {})
    cap, budget = limits.get("chat_calls"), limits.get("budget_usd")
    used, spent = calls.get("chat"), spend.get("spent_usd")
    if spend.get("exhausted") is True:
        return True
    if isinstance(cap, int) and isinstance(used, int) and used >= IMPORT_SHARE * cap:
        return True
    return isinstance(budget, int | float) and isinstance(spent, int | float) and (
        spent >= IMPORT_SHARE * budget)

