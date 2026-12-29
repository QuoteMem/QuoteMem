"""The past-history import: a preview, then a durable background job of the service.

``quotemem import <host>`` and the console's "Import past history" ask the running service
for a preview (`HistoryImports.preview`): it reads the host's own conversation files
(``agent.transcripts``) for a date range (the last 30 days unless the request names another,
90 days, any dates, everything, or only what is new since the last import) and answers the
exact sessions, turns and Adds it would send, what it skips and why, and an estimate of the
model calls, tokens, cost and time. Nothing is sent then. The preview is kept as a job in
state ``previewed`` for `PREVIEW_TTL_MS`; `HistoryImports.start` confirms that very job,
and only then does the service send anything.

The chat file of any program (`transcripts.CHAT_FILE`) is handed over first and waits sealed in
the service (`agent.chat_folder`). Its preview (`agent.chat_import`) says what was understood
and takes the person's answers, counts its dates back from the newest message in it, and keeps
the Adds as they will be sent; the job does with them what it does with any other.

A turn is sent as the plugins send a live one (``integrations/core/capture.mjs``): the same
gate (slash commands and acknowledgements are skipped), the same privacy data taken out
unless the service keeps it, cut at `MAX_MESSAGE_CHARS`, the original times with this
computer's UTC offset, and the session id ``<host>:<session>``. Turns go in batches of up to
`TURNS_PER_ADD` on a fixed grid of the session's turns, each one Add through the gateway with
``Prefer: respond-async`` and ``x-quotemem-client: import:<host>`` (the normal agent Add path:
normalization, extraction, review, privacy, names, the spend guard and the sources record).
Its request id comes from the session and the host's own turn ids, so a turn is never
stored twice: the job's turn ledger skips a turn already imported, the service answers a
request id it already stored with its stored result, and the store tells which turns it holds,
each known by its place and time, or by its own id (`Held`: a rebuilt store has neither the
ledger nor the words a forget withheld). Turns at or after the time the host's live plugin
first saved for that user are left to it.

One user is meant everywhere: the service says which one a request's name is
(`ServicePort.user_of`), and a job sends to that user or, should another service go on with
its jobs that means another one by the name, to nobody (`HistoryImports._end_unmeant`). What was
imported counts for one life of a user (`ServicePort.erasures`), and so does a preview. An
erasure ends their jobs and drops the notes (`HistoryImports.drop_user`), the request ids after
it differ from those before, and what the plugin had saved is no longer its own, so the same
history can come in again.

The job lives in ``<data-dir>/console/imports.sqlite3`` (`IMPORTS_FILE`): mode 600, one
transaction per change, the job, its Adds (files, turn ids, request ids and times, never a
word of content), the turn ledger and each host's last import. One job runs per host and user
at a time. `HistoryImports.run` sends one Add at a time. Gaps between live saves count
toward `LIVE_QUIET_MS` until the waiting limit. The job stops for the day at
`IMPORT_SHARE` of a capped day's chat calls or budget and
waits out a ``spend_cap_reached``. After a restart it resumes a running job, sending an Add it
had sent again under the same request id and body. Pause, resume and cancel take effect after
the Add in flight.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, NamedTuple, Protocol, cast

from quotemem.agent import chat_import
from quotemem.agent.chat_files import ChatParts
from quotemem.agent.chat_folder import CHATS_DIR, GONE, ChatFolder, Seal
from quotemem.agent.chat_shape import MAX_BRANCHED, Reading, fields_of, reading_of
from quotemem.agent.cut_values import TELLS, clip
from quotemem.agent.secrets import redact_text
from quotemem.agent.transcripts import (
    CHAT_FILE,
    SOURCES,
    ImportRefused,
    Said,
    Session,
    Source,
    Turn,
    Unreadable,
    read_session,
    session_files,
    sha16,
    source_of,
    within,
)
from quotemem.agent.users import DATASET, MAX_USER_ID_CHARS, dataset_name
from quotemem.core import service_log
from quotemem.core.clock import now_ms as clock_now
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.core.service_turns import BACKGROUND_SECONDS
from quotemem.core.service_turns import Turn as ServiceTurn
from quotemem.core.sqlite_transaction import transaction
from quotemem.core.storage_faults import storage_fault

IMPORTS_FILE: Final = Path("console") / "imports.sqlite3"
"""The jobs' file, relative to the data directory."""
FORMAT_VERSION: Final = 1
DEFAULT_DAYS: Final = 30
TURNS_PER_ADD: Final = 3
"""Turns per Add: the plugins' default ``QUOTEMEM_CAPTURE_EVERY``."""
SKIP_PAGE: Final = 128
"""Bound one transaction that retires pending batches of a forgotten conversation."""
MAX_MESSAGE_CHARS: Final = 12_000
"""An import cuts a longer message here, whatever the plugins are set to."""
REDACT_MARGIN: Final = 512
MAX_MESSAGES: Final = 256
MAX_CONTENT_BYTES: Final = 1_048_576
MAX_ID_CHARS: Final = 1024
PREVIEW_TTL_MS: Final = 30 * 60_000
IN_PROGRESS_MS: Final = 120_000
"""A session's last turn without an end marker, in a file changed this recently, may still
be going on: it is left for the plugin."""
LIVE_QUIET_MS: Final = 5_000
LIVE_POLL_MS: Final = 500
ENDED_POLL_SECONDS: Final = 0.25
"""How often the job looks whether the Add it sent has ended (`HistoryImports._ended`)."""
SWEEP_SECONDS: Final = 5
IMPORT_SHARE: Final = 0.5
MAX_SESSIONS_LISTED: Final = 200
MAX_FILTERS: Final = 10_000
"""The names a request may list, and so the conversations of a chat file that a preview does."""
MAX_TRIES: Final = 5
_WAITS: Final = {"spend_cap_reached": "daily_limit", "provider_unavailable": "provider"}
"""What a running job waits for, by the code of an answer 429; ``service_busy`` for another."""
POLL_LIMIT_MS: Final = 4 * 3_600_000
"""How long an acknowledged import Add is read back before it counts as failed."""
UNTOLD_LIMIT_MS: Final = 60_000
"""How long a stored Add is asked again what it did, which a forget hides while it runs."""
SESSION_CACHE: Final = 16
"""Sessions kept read (their turns only) while a job sends their Adds."""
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
MEASURED_ADDS: Final = 20
"""From so many of the service's own Adds on, their averages take the place of these numbers."""
TESTED_ADDS: Final = 5_000
"""No larger import was ever tested; the preview says so."""
KEPT_READINGS: Final = 8
"""How many readings of chat files are kept for a user."""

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
"""An Add without a time has 0 in ``import_item.at_ms``."""
_INDEX: Final = ("CREATE INDEX IF NOT EXISTS import_requests ON import_item"
                 "(session_id, request_id) WHERE state='stored'")
"""Not of the format: a ledger without it gets it when it is opened."""
_TRIVIAL: Final = re.compile(
    r"^(ok(ay)?|k|thanks?( you)?|thx|ty|cool|nice|great|got it|hi|hello|hey|bye|好的?|好滴|嗯+|"
    r"哦+|噢+|谢谢(你)?|多谢|收到|明白了?|知道了|行|继续|在吗|你好)[\s.!?,。！？，~～]*$",
    re.IGNORECASE)
_ROTATED: Final = r":r\d+"
"""What a new attempt adds to a planned request id after a conflict."""
_PLACES: Final = re.compile(rf":h(\d+)-(\d+):[0-9a-f]{{16}}(?:{_ROTATED})?$")
"""The first and last turn's place in an import's request id (`request_id`), also a rotated
one's."""
_NAMES: Final = re.compile(
    rf":h\d+:([0-9a-f]{{16}}(?:-[0-9a-f]{{16}})*)(?::o((?:[0-9a-f]{{16}})+))?(?:{_ROTATED})?$")
"""The turns' own ids and any opening fingerprint held by their request."""
_HOST_MARKUP: Final = ("<command-name>", "<command-message>", "<command-args>",
                       "<local-command-", "<bash-input>", "<bash-stdout>", "<bash-stderr>",
                       "<task-notification>", "<user-prompt-submit-hook>",
                       "[Request interrupted")
"""How a host writes a command, its output or an interruption into the user's turn."""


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


def wire_message(role: str, said: Said, *, at: int | None, keep: bool, commands: bool = True,
                 before: str = "") -> tuple[dict[str, object] | None, bool, bool]:
    """One message as the plugins send it (``wireMessage``): redacted unless ``keep``, cut
    to `MAX_MESSAGE_CHARS`; None for a command (``commands``: `transcripts.Source`), an empty
    text or one that is mostly a secret. Also whether it was redacted and whether it was cut.
    ``before``: what was said right before it, which another Add may hold."""
    text = said.text
    if not text or (commands and is_command(text)):
        return None, False, False
    said_text = clip(text, end=MAX_MESSAGE_CHARS + REDACT_MARGIN)
    cut = len(said_text) < len(text)
    redacted = False
    if not keep:
        said_text, secret_only, kinds = redact_text(said_text, before[-TELLS:])
        if secret_only:
            return None, bool(kinds), False
        redacted = bool(kinds)
    content = said_text.strip()
    if not content:
        return None, redacted, False
    truncated = cut or len(content) > MAX_MESSAGE_CHARS
    if truncated:
        content = clip(content, end=MAX_MESSAGE_CHARS) + TRUNCATION
    message: dict[str, object] = {"role": role, "content": content}
    if at is None:
        message["undated_import"] = True
    else:
        message["timestamp"] = at
        if offset := local_offset(at):
            message["utc_offset_minutes"] = offset
    return message, redacted, truncated


def _saves_replies(request: Mapping[str, object]) -> bool:
    """Whether the assistant's final reply of a turn is saved: unless a preview request says
    ``capture_assistant`` ``none``, as the plugins' ``QUOTEMEM_CAPTURE_ASSISTANT`` does."""
    return str(request.get("capture_assistant", "final")).strip().lower() != "none"


def wire_turn(turn: Turn, *, question: bool, keep: bool, assistant: bool = True,
              commands: bool = True, before: str = "", include_undated: bool = False,
              ) -> Wired | str:
    """One turn's messages (``recordTurn``), or why it is skipped: ``secret_only`` (only
    secrets), ``untimed`` (the host gives no time) or, where a source's turns can be commands
    (``commands``: `transcripts.Source`), ``command`` (only slash commands or host markup) and
    ``trivial`` (only acknowledgements, not answering a question). ``before``: what was said
    right before it."""
    first = turn.users[0].time_ms if turn.users else None
    if first is None and not include_undated:
        return "untimed"
    heard = (before, *(said.text for said in turn.users))
    texts = [(said, earlier) for said, earlier in zip(turn.users, heard, strict=False)
             if not (commands and is_command(said.text))]
    if not texts:
        return "command"
    kept = [(said, earlier) for said, earlier in texts if (
        said.text.strip() if question or not commands else not is_trivial(said.text))]
    if not kept:
        return "trivial"
    wired = Wired([])
    last = first
    for said, earlier in kept:
        at = said.time_ms if last is None else max(last, said.time_ms or last)
        message, redacted, truncated = wire_message("user", said, at=at, keep=keep,
                                                    commands=commands, before=earlier)
        wired.redacted += int(redacted)
        if message is not None:
            wired.messages.append(message)
            wired.truncated += int(truncated)
            last = at
    if not wired.messages:
        return "secret_only"
    reply = turn.assistant if assistant else None
    if reply is not None:
        at = reply.time_ms if last is None else max(last, reply.time_ms or last)
        message, redacted, truncated = wire_message("assistant", reply, at=at, keep=keep,
                                                    commands=commands, before=heard[-1])
        wired.redacted += int(redacted)
        if message is not None:
            wired.messages.append(message)
            wired.truncated += int(truncated)
    return wired


def request_id(session_id: str, turns: Sequence[Turn], life: int = 0) -> str:
    """A batch's request id: the session, the turns' places and a hash of the host's turn
    ids, so the same turns always give the same id. After an erasure of the user (``life``:
    how many there were) the hash counts them too: the store answers ``deleted`` for good to
    the ids of an earlier life."""
    hashed: list[object] = [*([life] if life else []), *(turn.key for turn in turns)]
    suffix = f":h{turns[0].ordinal}-{turns[-1].ordinal}:{sha16(hashed)}"
    return f"{session_id[:MAX_ID_CHARS - len(suffix)]}{suffix}"


def _planned_id(source: Source, session_id: str, turns: Sequence[Turn], life: int) -> str:
    """The request id of an Add of a source: `request_id`, or, where the turns have ids made
    from themselves, those (`Held.of` reads them)."""
    if not source.named_turns:
        return request_id(session_id, turns, life)
    opening = chat_import.opening_of(turns)
    suffix = f":o{opening}" if opening else ""
    return f"{session_id}:h{life}:{'-'.join(turn.key for turn in turns)}{suffix}"


CHAT_PREFIXES: Final = (CHAT_FILE.session_prefix, chat_import.PEOPLE_PREFIX)


def imports_own(session_id: str, request: str) -> bool:
    """Whether an Add of a session bears an import's request id (`_planned_id`)."""
    return request.startswith(f"{session_id}:h")


def planned_id(request: str) -> str:
    """The request id an Add was planned under, from the id it was last sent under."""
    return re.sub(rf"{_ROTATED}$", "", request)


def turn_hash(host: str, session_id: str, key: str) -> str:
    """A turn's entry in the ledger: never its words. A turn with an id of its own
    (``own_ids``: `transcripts.Source`) is that id alone, the same in every file that holds it (a
    resumed or forked session)."""
    return sha16(["turn", host, "" if SOURCES[host].own_ids else session_id, key])


type SaidKey = tuple[str, int, int]


def _said_keys(source: Source, session_id: str, turn: Turn, messages: Sequence[
        Mapping[str, object]]) -> set[SaidKey]:
    """What an Add that holds a turn is known by."""
    if source.named_turns:
        return {(turn.key, 0, 0)}
    return {said_key(source.key, session_id, turn.ordinal, cast(int, message["timestamp"]))
            for message in messages}


def said_key(host: str, session_id: str, place: int, at: int) -> SaidKey:
    """One message as an Add keeps it, without its words: its session, its turn's place there
    and when it was said. Times can be whole minutes, as Cursor's are, so only the place tells
    two turns of a minute apart. A turn with an id of its own keeps its time, to the
    millisecond, in every file that holds it (`turn_hash`), at any place."""
    return ("", 0, at) if SOURCES[host].own_ids else (session_id, place, at)


type HeldAdds = Mapping[tuple[str, str], tuple[
    Set[int], bool, int, Mapping[int, tuple[str, str, str | None]]]]
"""The Adds a store holds, by session and request id: when each one's messages were said,
whether words of it are withheld, when the store received it, and each speaker's participant
id, conversation id and name by message number."""


type HeldBy = Mapping[SaidKey, Set[str]]
"""Messages, each with the planned ids of the Adds that name its place and time."""


class Person(NamedTuple):
    """Who said a held message. One source conversation can span several imports."""

    participant: str
    session_id: str
    conversation_id: str
    name: str | None


class _Opening(NamedTuple):
    """The saved fingerprints of successive prefixes, starting with two messages."""

    session_id: str
    proof: str

    def match(self, proof: str) -> int:
        """Compare all available messages, even if the speakers were reclassified."""
        width = min(len(proof), len(self.proof))
        return width if self.proof[:width] == proof[:width] else 0


type Openings = Mapping[str, Sequence[_Opening]]


def _by_first_exchange(saved: set[_Opening]) -> Openings:
    """Keep each continuation. A longer one also matches a shorter copy."""
    by_exchange: dict[str, list[_Opening]] = defaultdict(list)
    previous: _Opening | None = None
    # Extensions sort immediately before their prefix within each session.
    for item in sorted(saved, reverse=True):
        if (previous is None or previous.session_id != item.session_id
                or not previous.proof.startswith(item.proof)):
            by_exchange[item.proof[:chat_import.DIGEST_CHARS]].append(item)
        previous = item
    return by_exchange


@dataclass(frozen=True, slots=True)
class Held:
    """The messages of a host the store holds for one user, by `said_key`.

    ``withheld``: of the Adds with withheld words, which never go again; ``whole``: of the
    others. ``unread``: the planned ids of the Adds an import sent whose result it did not
    read or that failed. Such an Add may go again exactly as it was planned, as the store
    answers its id with its result; its turns never go in another Add. ``live_since``: when the
    store received the first Add the host's plugin sent for the user, None without one.
    ``people``: who said a turn, by the turn's own id. ``sessions``: chats held by session ID
    for a source whose request ids name the turns. ``openings``: saved sequences keyed by the
    first two messages of anonymous undated chats.
    """

    withheld: HeldBy = field(default_factory=dict[SaidKey, Set[str]])
    whole: HeldBy = field(default_factory=dict[SaidKey, Set[str]])
    unread: frozenset[str] = frozenset()
    live_since: int | None = None
    people: Mapping[str, Person] = field(default_factory=dict[str, Person])
    sessions: frozenset[str] = frozenset()
    openings: Openings = field(default_factory=dict[str, Sequence[_Opening]])

    @classmethod
    def of(cls, host: str, adds: HeldAdds, unread: frozenset[str] = frozenset()) -> Held:
        """From a store's Adds. Only an import's request id tells the places: those from its
        first turn to its last, also one between them that it went without (`holds`); or the
        turns' own ids."""
        keys: dict[bool, dict[SaidKey, set[str]]] = {True: {}, False: {}}
        people: dict[str, Person] = {}
        sessions: set[str] = set()
        openings: set[_Opening] = set()
        for (session_id, request), (times, withheld, _, who) in adds.items():
            if SOURCES[host].named_turns:
                sessions.add(session_id)
                named = _NAMES.search(request)
                names = named[1].split("-") if named else []
                if named and named[2]:
                    openings.add(_Opening(session_id.rpartition(":")[2], named[2]))
                for name in names:
                    keys[withheld].setdefault((name, 0, 0), set()).add(planned_id(request))
                # Each message of an Add with participants is a turn.
                people |= {names[place]: Person(one, session_id, chat, name)
                           for place, (one, chat, name) in who.items() if place < len(names)}
                continue
            places = range(1)
            if not SOURCES[host].own_ids:
                if (found := _PLACES.search(request)) is None:
                    continue
                first = int(found[1])
                places = range(first, min(int(found[2]) + 1, first + TURNS_PER_ADD))
            for place in places:
                for at in times:
                    keys[withheld].setdefault(said_key(host, session_id, place, at),
                                              set()).add(planned_id(request))
        live = (received for (session_id, request), (_, _, received, _) in adds.items()
                if SOURCES[host].live and not imports_own(session_id, request))
        return cls(keys[True], keys[False], unread, min(live, default=None), people,
                   frozenset(sessions), _by_first_exchange(openings))


def holds(adds: HeldBy, said: Set[SaidKey], without: str) -> bool:
    """Whether one of ``adds`` holds a message of a turn (``said``). ``without``: the id of an
    Add of the turns beside it, which names its place and yet does not hold it."""
    return any(adds.get(key, frozenset[str]()) - {without} for key in said)


HOLDS_NOTHING: Final = Held()


# Plans ---------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlanRequest:
    """What a preview reads."""

    host: str
    user_id: str
    since_ms: int | None
    until_ms: int
    label: str
    projects: tuple[str, ...] = ()
    exclude_projects: tuple[str, ...] = ()
    exclude_sessions: frozenset[str] = frozenset()
    include_undated: bool = False
    sessions: frozenset[str] | None = None
    """Only these, when it is not None."""

    def leaves_out(self, session_id: str) -> bool:
        """Whether a session is left out by its own id."""
        return session_id in self.exclude_sessions or (
            self.sessions is not None and session_id not in self.sessions)


@dataclass(slots=True)
class PlannedAdd:
    """One Add of a plan."""

    session_id: str
    path: str
    turn_keys: list[str]
    at_ms: int | None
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
    word_matches: int = 0
    unreadable: dict[str, int] = field(default_factory=dict[str, int])
    projects: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    listed: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    found: bool = False

    def skip(self, reason: str, count: int = 1, *, turn: Turn | None = None) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + count
        if reason in ("duplicate", "already_imported") and isinstance(turn, chat_import.FileTurn):
            self.word_matches += turn.words_only


def _matches(project: str | None, filters: Sequence[str]) -> bool:
    if project is None:
        return False
    return any(project == entry or project.startswith(entry.rstrip("/") + "/")
               for entry in filters)


def _session_id(session: Session) -> str:
    prefix = chat_import.PEOPLE_PREFIX if session.turns and isinstance(
        session.turns[0], chat_import.PersonTurn) else SOURCES[session.host].session_prefix
    return prefix + session.session_id


def session_adds(session: Session, request: PlanRequest, *, keep: bool, done: set[str],
                 live_since: int | None, now_ms: int, plan: Plan | None = None,
                 only: frozenset[str] | None = None, assistant: bool = True,
                 seen: set[str] | None = None, forgotten: bool = False,
                 keys: list[list[str]] | None = None, held: Held = HOLDS_NOTHING, life: int = 0,
                 conversation_id: str | None = None,
                 ) -> list[tuple[list[Turn], list[dict[str, object]]]]:
    """The batches of one session to send, each with its messages, counting into ``plan``.

    ``only``: rebuild exactly these turns (a job sending a planned Add), ignoring the range,
    the ledger and the live cutoff, which the plan already applied. ``keys`` receives, for
    each batch, the host's turn id of each message (``x-quotemem-turns``). ``held``: what the
    store holds; a turn with a message in it stays out. ``life``: as `request_id`'s.
    ``conversation_id``: the source conversation shared by all participants of the session.
    """
    source = SOURCES[session.host]
    sid = _session_id(session)
    cells: dict[int, list[tuple[Turn, Wired]]] = {}
    known: set[str] = set()
    question, said_last = False, ""
    for index, turn in enumerate(session.turns):
        asked, reply = question, turn.assistant
        question = reply is not None and ends_with_question(reply.text)
        before = turn.before or said_last
        said_last = next((said.text for said in (reply, *turn.users[-1:]) if said), "")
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
            elif at is None and not request.include_undated:
                reason = "untimed"
            elif live_since is not None and at is not None and at >= live_since:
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
                    plan.skip(reason, turn=turn)
                continue
        wired = wire_turn(turn, question=asked, keep=keep, assistant=assistant,
                          commands=source.commands, before=before,
                          include_undated=request.include_undated)
        if isinstance(wired, str):
            if plan is not None:
                plan.skip(wired)
            continue
        said = _said_keys(source, sid, turn, wired.messages)
        beside = [near for near in session.turns[max(0, index - 1):index + 2]
                  if near is not turn]
        without = _planned_id(source, sid, beside, life) if beside else ""
        if holds(held.withheld, said, without):
            if plan is not None:
                plan.skip("already_imported", turn=turn)
            continue
        if holds(held.whole, said, without):
            known.add(turn.key)
        batch = turn.ordinal // TURNS_PER_ADD
        if isinstance(turn, chat_import.PersonTurn):
            batch = turn.batch
            message = wired.messages[0]
            if turn.speaker is None:
                message["attributed"] = True  # the person's own words, but not to the assistant
            else:
                message.update(role="assistant", speaker=turn.speaker, source_participant={
                    "schema_version": 1, "namespace": CHAT_FILE.key,
                    "conversation_id": conversation_id or session.session_id,
                    "participant_id": turn.participant})
        cells.setdefault(batch, []).append((turn, wired))
    batches: list[tuple[list[Turn], list[dict[str, object]]]] = []
    for cell in (cells[key] for key in sorted(cells)):
        messages = [message for _, wired in cell for message in wired.messages]
        size = sum(len(str(message["content"]).encode("utf-8", "surrogatepass"))
                   for message in messages)
        groups = [cell] if len(messages) <= MAX_MESSAGES and size <= MAX_CONTENT_BYTES \
            else [[entry] for entry in cell]
        for group in groups:
            if known and _planned_id(source, sid, [turn for turn, _ in group], life
                                     ) not in held.unread:
                if plan is not None:
                    for turn, _ in group:
                        if turn.key in known:
                            plan.skip("already_imported", turn=turn)
                group = [entry for entry in group if entry[0].key not in known]
            if not group:
                continue
            batches.append(([turn for turn, _ in group],
                            [message for _, wired in group for message in wired.messages]))
            if keys is not None:
                keys.append([turn.key for turn, wired in group for _ in wired.messages])
            if plan is not None:
                for _, wired in group:
                    plan.redacted += wired.redacted
                    plan.truncated += wired.truncated
    return batches


class _Known:
    """What the store and the ledger know of the chats in files, by all that the files hold.

    One message alone does not tell who said it: two people say "Good night!" in one minute, and
    one of them deletes his. So each message of a speaker that the store holds counts for the
    participant who said it there, and `NAME_WORTH` more count for the one who has the speaker's
    id and name, or else his name in a session that holds messages of the chat. Nobody is two
    speakers of one chat.

    Attributes:
        met: The file and session pairs with a turn in the store or the ledger.
        people: The participant that a speaker of a session is, by the one that the file gives.
        marked: Returning participants whose exact marked label the session already holds.
        conversations: The source conversation of a session, when established by held turns.
    """

    NAME_WORTH: Final = 2

    def __init__(self, held: Held, done: Set[str], sessions: Iterable[Session]) -> None:
        self.met: set[tuple[int, str]] = set()
        self.people: dict[tuple[str, str], str] = {}
        self.marked: dict[tuple[str, str], str] = {}
        # A participant without a name is named after his first message.
        named = {one.participant for one in held.people.values()} - held.people.keys()
        names: dict[tuple[str, str | None], set[str]] = defaultdict(set)
        stored: dict[str, set[str]] = defaultdict(set)
        for one in held.people.values():
            names[one.session_id, one.name].add(one.participant)
            stored[one.session_id].add(one.conversation_id)
        adopted = {sid for sid, ids in stored.items()
                   if sid.removeprefix(chat_import.PEOPLE_PREFIX) not in ids}
        votes: dict[tuple[str, str], Counter[str]] = {}
        shown: dict[tuple[str, str], str] = {}
        where: dict[str, set[str]] = defaultdict(set)
        first: dict[tuple[str, str], str] = {}
        repeated: set[tuple[str, str]] = set()
        for session in sessions:
            sid = _session_id(session)
            for turn in session.turns:
                if (key := (turn.key, 0, 0)) in held.whole or key in held.withheld \
                        or turn_hash(session.host, sid, turn.key) in done:
                    self.met.add((cast(chat_import.FileTurn, turn).part, sid))
                if isinstance(turn, chat_import.PersonTurn) and turn.speaker is not None:
                    shown[who := (sid, turn.participant)] = turn.speaker
                    if turn.marked and names.get((sid, turn.marked)) == {turn.participant}:
                        self.marked[who] = turn.marked
                    said = votes.setdefault(who, Counter())
                    if one := held.people.get(turn.key):
                        said[one.participant] += 1
                        where[sid].add(one.session_id)
                        if sid not in stored or sid in adopted:
                            words = turn.words_key()
                            if first.setdefault(who, words) != words:
                                repeated.add(who)
        alike = {(sid, own): {own} if own in named else {
            one for held_in in where[sid] for one in names[held_in, name]}
            for (sid, own), name in shown.items()}
        # Only the messages can establish a shared conversation. Count them before the names.
        matched = {who: next(iter(said)) for who, said in votes.items()
                   if who in repeated and len(said) == 1}
        for who, those in alike.items():
            votes[who].update(dict.fromkeys(those, self.NAME_WORTH))
            sid, own = who
            if sid in adopted:
                # A continuation of an adopted session can bring another speaker.
                # One shared line in the original conversation cannot identify them.
                local = names[sid, shown[who]]
                if who not in matched and not local:
                    votes[who].clear()
                    if own in held.people:
                        self.people[who] = sha16(["another", own])
        taken: set[tuple[str, str]] = set()
        for _, _, who, one in sorted(((-count, one not in alike[who], who, one) for who, said in
                                      votes.items() for one, count in said.items())):
            if who not in self.people and (who[0], one) not in taken:
                self.people[who] = one
                taken.add((who[0], one))
        # Each returning speaker needs two distinct turns in the same conversation.
        adopt = {sid for sid, _ in matched} - stored.keys()
        for who, said in votes.items():
            if said and (who not in matched or matched[who] != self.people.get(who)):
                adopt.discard(who[0])
        for sid in adopt:
            stored[sid] = {conversation for seen in where[sid] for conversation in stored[seen]}
        self.conversations = {sid: next(iter(ids)) for sid, ids in stored.items() if len(ids) == 1}
        for sid, own in votes.keys() - self.people.keys():
            self.people[sid, own] = own if (sid, own) not in taken else sha16(["another", own])


type LiveFrom = Callable[[str], int | Literal["forgotten_conversation"] | None]
"""When the plugin's own Adds of a session begin in the store."""


class _Planner:
    """Plans the Adds of one session after another. No content is kept beyond the counts.

    Args:
        request: What is asked for.
        keep: The privacy setting (`ServicePort.verbatim`).
        done: The turns in the ledger.
        now_ms: The present.
        assistant: As `wire_turn`'s.
        live_from: A turn from this time of its session on, or from ``held.live_since`` on, is
            the plugin's.
        held: As `session_adds`'s, and ``life`` as `request_id`'s.
        write: Keeps the messages of an Add and the turn id of each; the place it returns
            stands for the file they are read from again.
    """

    def __init__(self, request: PlanRequest, *, keep: bool, done: set[str], now_ms: int,
                 assistant: bool = True, live_from: LiveFrom = lambda _session: None,
                 held: Held = HOLDS_NOTHING, life: int = 0,
                 write: Callable[[Mapping[str, object]], str] | None = None) -> None:
        self.plan = Plan(request)
        self.source = SOURCES[request.host]
        self.keep = keep
        self.done = done
        self.now_ms = now_ms
        self.assistant = assistant
        self.live_from = live_from
        self.held = held
        self.life = life
        self.write = write
        self.seen: set[str] = set()
        self.listed: dict[str, dict[str, object]] = {}
        self.combined_chats = 0
        self.joined_by_id: set[str] = set()
        self.known = _Known(held, done, ())
        self.session_ids: dict[int, str] = {}

    def learn(self, look: chat_import.Look, *, explicit: bool) -> bool:
        """Compare both openings of an undated chat. Return whether to reverse it."""
        reading = look.found.reading
        compare = bool(self.held.openings and look.found.undated) and (
            reading.newest_first or look.found.messages <= MAX_BRANCHED)
        if not compare and not self.held.sessions:
            return False
        matched: dict[int, tuple[int, bool]] = {}

        def consider(talk: int, newest: bool, saved: _Opening, width: int) -> None:
            best = matched.get(talk, (0, newest))[0]
            if not width or width < best:
                return
            if width == best:
                previous = self.session_ids[talk]
                if previous != saved.session_id and self.live_from(
                        CHAT_FILE.session_prefix + previous) == "forgotten_conversation":
                    return
            matched[talk] = width, newest
            self.session_ids[talk] = saved.session_id

        def sessions(newest: bool) -> Iterator[Session]:
            found = replace(look.found, reading=replace(reading, newest_first=newest))
            trial = replace(look, found=found, skipped=chat_import.Skipped())
            for session in trial.sessions(None, sys.maxsize):
                first = cast(chat_import.FileTurn, session.turns[0])
                if compare and (proof := chat_import.opening_of(session.turns)):
                    key = proof[:chat_import.DIGEST_CHARS]
                    for saved in self.held.openings.get(key, ()):
                        consider(first.talk, newest, saved, saved.match(proof))
                session.session_id = self.session_ids.get(first.talk, session.session_id)
                yield session

        # Look at the other end first. Even an explicit order keeps a known session ID.
        other = (_Known(self.held, self.done, sessions(not reading.newest_first))
                 if compare else None)
        self.known = _Known(self.held, self.done, sessions(reading.newest_first))
        if other is None or explicit or not matched or any(
                newest == reading.newest_first for _, newest in matched.values()):
            return False
        self.known = other
        return True

    def add(self, session: Session) -> None:
        """Plan one session, or a further piece of the one before."""
        plan, request = self.plan, self.plan.request
        left_out = request.leaves_out(session.session_id)
        excluded = left_out or _matches(session.project, request.exclude_projects) or (
            bool(request.projects) and not _matches(session.project, request.projects))
        sid = _session_id(session)
        for turn in session.turns:
            if isinstance(turn, chat_import.PersonTurn):
                participant = self.known.people.get((sid, turn.participant), turn.participant)
                if participant == turn.participant and turn.speaker is not None:
                    turn.speaker = self.known.marked.get((sid, participant), turn.speaker)
                turn.participant = participant
        start = None if excluded else self.live_from(sid)
        cutoffs = [at for at in (self.held.live_since, start) if isinstance(at, int)]
        keys: list[list[str]] = []
        batches = session_adds(session, request, keep=self.keep, done=self.done,
                               live_since=min(cutoffs) if cutoffs else None, now_ms=self.now_ms,
                               plan=None if excluded else plan, assistant=self.assistant,
                               seen=self.seen, forgotten=start == "forgotten_conversation",
                               keys=keys, held=self.held, life=self.life,
                               conversation_id=self.known.conversations.get(sid))
        if not batches:
            return
        turns = sum(len(turns) for turns, _ in batches)
        dates = [at for _, batch in batches for message in batch
                 if isinstance(at := message.get("timestamp"), int)]
        row = self.listed.get(sid)
        if row is not None:
            dates.extend(at for at in (row["first_ms"], row["last_ms"]) if isinstance(at, int))
            row.update(first_ms=min(dates, default=None), last_ms=max(dates, default=None),
                       turns=cast(int, row["turns"]) + turns)
        elif left_out or not excluded:
            # One that is left out by its own id stays in the list, where it was chosen.
            self.listed[sid] = {"session_id": session.session_id, "title": session.title,
                                "project": session.project, "first_ms": min(dates, default=None),
                                "last_ms": max(dates, default=None),
                                "turns": turns, "chosen": not excluded}
        if excluded:
            plan.skip("excluded", turns)
            return
        entry = self.listed[sid]
        for (turns_of, messages), said in zip(batches, keys, strict=True):
            for turn in turns_of:
                self.seen.add(turn_hash(session.host, sid, turn.key))
                if isinstance(turn, chat_import.FileTurn):
                    if sid in self.held.sessions and (turn.part, sid) not in self.known.met:
                        self.joined_by_id.add(sid)
                    first = entry.setdefault("_part", turn.part)
                    if first is not None and first != turn.part:
                        entry["_part"] = None
                        self.combined_chats += 1
            chars = sum(len(str(message["content"])) for message in messages)
            plan.messages += len(messages)
            plan.chars += chars
            plan.adds.append(PlannedAdd(
                sid, str(session.path) if self.write is None else self.write(
                    {"messages": messages, "turns": said}), [turn.key for turn in turns_of],
                cast(int | None, messages[0].get("timestamp")),
                _planned_id(self.source, sid, turns_of, self.life),
                len(turns_of), len(messages), chars))
        plan.turns += turns
        plan.sessions += row is None
        if self.source.folder is not None:
            counts = plan.projects.setdefault(session.project or "", [0, 0])
            counts[0] += row is None
            counts[1] += turns

    def finish(self) -> Plan:
        plan = self.plan
        # A file's order breaks ties, including all messages assigned the same day.
        plan.adds.sort(key=lambda add: (add.at_ms is None, add.at_ms or 0))
        plan.listed = sorted(self.listed.values(), key=lambda row: cast(int, row["last_ms"] or 0),
                             reverse=True)
        for row in plan.listed:
            row.pop("_part", None)
        return plan


def _tool_sessions(plan: Plan, root: Path, now_ms: int) -> Iterator[Session]:
    """A tool's sessions that a request may mean, from its own files."""
    request = plan.request
    plan.found = root.is_dir()
    for path, modified in session_files(request.host, root):
        if request.since_ms is not None and modified < request.since_ms:
            continue
        try:
            session = read_session(request.host, path, modified, now_ms=now_ms)
        except Unreadable as error:
            plan.unreadable[error.reason] = plan.unreadable.get(error.reason, 0) + 1
            continue
        if session is not None:
            yield session


@dataclass(frozen=True, slots=True)
class Prices:
    """The configured prices in US dollars per million tokens (0: not set) and the model."""

    chat_input: float = 0.0
    chat_output: float = 0.0
    embedding: float = 0.0
    chat_model: str | None = None
    chat_host: str | None = None


@dataclass(slots=True)
class Measured:
    """What Adds of imports took that were answered at the first try, by one chat model."""

    model: str | None
    adds: int = 0
    seconds: float = 0.0
    chat_calls: int = 0
    embedding_calls: int = 0
    chat_input: int = 0
    chat_output: int = 0
    embedding_tokens: int = 0

    def count(self, more: Mapping[str, object]) -> None:
        for name in ("adds", "seconds", "chat_calls", "embedding_calls", "chat_input",
                     "chat_output", "embedding_tokens"):
            number = more.get(name)
            setattr(self, name, getattr(self, name) + (
                number if isinstance(number, int | float) else 0))


def estimate(adds: int, chars: int, prices: Prices, measured: Measured | None = None,
             *, turns_per_add: int = TURNS_PER_ADD) -> dict[str, object]:
    """The model calls, tokens, cost and time an import of ``adds`` Adds holding ``chars``
    characters may take: an estimate, with its basis. From `MEASURED_ADDS` on, the averages of
    the Adds this service sent (``measured``) are the basis."""
    content = chars // CHARS_PER_TOKEN
    known = measured is not None and measured.adds >= MEASURED_ADDS
    if measured is not None and known:
        each = adds / measured.adds
        chat_calls, embedding_calls = (round(each * number) for number in (
            measured.chat_calls, measured.embedding_calls))
        input_tokens, output_tokens, embed_tokens = (round(each * number) for number in (
            measured.chat_input, measured.chat_output, measured.embedding_tokens))
        calls_per_add = round(measured.chat_calls / measured.adds, 1)
        seconds_per_add = round(measured.seconds / measured.adds, 1)
    else:
        chat_calls, embedding_calls = adds * CHAT_CALLS_PER_ADD, adds * EMBED_CALLS_PER_ADD
        input_tokens = chat_calls * CALL_PROMPT_TOKENS + CHAT_CALLS_PER_ADD * content
        output_tokens = chat_calls * CALL_OUTPUT_TOKENS
        embed_tokens = EMBED_CALLS_PER_ADD * content
        calls_per_add, seconds_per_add = CHAT_CALLS_PER_ADD, SECONDS_PER_ADD
    priced = prices.chat_input > 0 or prices.chat_output > 0
    cost = (input_tokens * prices.chat_input + output_tokens * prices.chat_output
            + embed_tokens * prices.embedding) / 1_000_000 if priced else None
    return {
        "estimate": True, "chat_calls": chat_calls, "embedding_calls": embedding_calls,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "embedding_tokens": embed_tokens,
        "cost_usd": None if cost is None else round(cost, 4),
        "seconds": round(adds * seconds_per_add),
        "untested": adds > TESTED_ADDS,
        "basis": {
            "chat_calls_per_add": calls_per_add, "turns_per_add": turns_per_add,
            "chat_model": prices.chat_model, "chat_host": prices.chat_host,
            "prices_per_mtok": {"chat_input": prices.chat_input,
                                "chat_output": prices.chat_output,
                                "embedding": prices.embedding} if priced else None,
            "seconds_per_add": seconds_per_add,
            "measured_adds": measured.adds if measured is not None and known else None,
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
                    with transaction(db):
                        for statement in _SCHEMA:
                            db.execute(statement)
                        db.execute("INSERT INTO meta VALUES ('format', ?)",
                                   (str(FORMAT_VERSION),))
                row = db.execute("SELECT value FROM meta WHERE key='format'").fetchone()
                if row is None or row[0] != str(FORMAT_VERSION):
                    raise sqlite3.DatabaseError("format")
                with suppress(sqlite3.OperationalError):  # it only makes a read faster
                    db.execute(_INDEX)
                return db
            except sqlite3.DatabaseError as error:
                if db is not None:
                    db.close()
                if attempt or storage_fault(error) is not None:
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
        with self._lock, transaction(self._db):
            return work(self._db)

    def read[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return work(self._db)


def _totals(plan: Plan) -> dict[str, object]:
    forgotten = plan.skipped.get("forgotten_conversation", 0)
    skipped = {"forgotten_conversation": forgotten} if forgotten else {}
    return {"adds": len(plan.adds), "turns": plan.turns, "chars": plan.chars, "adds_done": 0,
            "turns_stored": 0, "memories": 0, "held": 0, "skipped": skipped, "failed_adds": 0,
            "calls": {"chat": 0, "embedding": 0},
            "tokens": {"chat_input": 0, "chat_output": 0, "embedding": 0}}


def _readings_key(user: str) -> str:
    return f"readings:{sha16([user])}"


def _life_key(user: str) -> str:
    return f"life:{sha16([user])}"


def _noted_life(db: sqlite3.Connection, user: str) -> int:
    """The life of a user the notes are of (`ServicePort.erasures`)."""
    row = db.execute("SELECT value FROM meta WHERE key=?", (_life_key(user),)).fetchone()
    return 0 if row is None else int(row[0])


def _drop_user(db: sqlite3.Connection, user: str) -> None:
    """Drop a user's jobs, their Adds, the turn ledger, the last imports and the readings of
    their chat files."""
    db.execute("DELETE FROM import_item WHERE job_id IN "
               "(SELECT job_id FROM import_job WHERE user_id=?)", (user,))
    for table in ("import_job", "import_turn", "import_mark"):
        db.execute(f"DELETE FROM {table} WHERE user_id=?", (user,))
    db.execute("DELETE FROM meta WHERE key=?", (_readings_key(user),))


# The service the job runs in ---------------------------------------------------------------
class ServicePort(Protocol):
    """What the job needs from the running service. `erasures`, `live_session_start`,
    `held_adds` and `holds_add` read its store and raise ``service_unhealthy`` while it is not
    open."""

    def user_of(self, name: str | None) -> str:
        """The user a request's name means, None for one that names nobody."""
        ...

    def erasures(self, user_id: str) -> int:
        """How often the user was erased, which numbers their present life. Raises
        `ImportRefused` ``user_deleting`` while the user is being erased: the store then still
        holds part of the life that ends."""
        ...

    def serving(self) -> bool:
        """Whether the store is open and Adds are served."""
        ...

    def live_adds(self) -> int:
        """Adds being answered or completing in the background, the import's own among them
        until the service has completed it (`HistoryImports._ended`)."""
        ...

    def usage(self) -> dict[str, int]:
        """Cumulative provider counters: ``chat_calls``, ``embedding_calls``,
        ``chat_input``, ``chat_output``, ``embedding_tokens``."""
        ...

    def spend(self) -> dict[str, object] | None:
        """The spend guard's snapshot; None when uncapped."""
        ...

    def verbatim(self) -> bool:
        """Whether what is sent now is stored as written (``privacy.Rules.verbatim``)."""
        ...

    def session_labels(self, user_id: str) -> Callable[[str], str | None]:
        """Project tool-supplied titles for the preview only."""
        ...

    def live_session_start(self, user_id: str, session_id: str,
                           ) -> int | Literal["forgotten_conversation"] | None:
        """When the store's first Add of a session other than an import's was said; None
        when it holds none."""
        ...

    def held_adds(self, user_id: str, host: str) -> HeldAdds:
        """The Adds of a host's sessions the store holds."""
        ...

    def holds_add(self, user_id: str, session_id: str, request_id: str) -> bool:
        """Whether the store holds this exact Add, including one still being read."""
        ...

    async def add_result(self, user_id: str, session_id: str, request_id: str,
                         ) -> tuple[dict[str, object] | None, dict[str, str]]:
        """The visible report and headers. None means try again, an empty report ends the read."""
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
        environment: Where the tools' own variables are read (`transcripts.Folder.root`).
        store_key: The store's 32-byte key, which seals what a chat file leaves here.
        release: The service release, named in the import's client header.
        clock_ms: The wall clock.
        home: The home folder the hosts' files are under (tests).
    """

    def __init__(self, data_dir: Path, port: ServicePort, *, environment: Mapping[str, str],
                 store_key: Callable[[], bytes], release: str = "",
                 clock_ms: Callable[[], int] | None = None, home: Path | None = None) -> None:
        self.port = port
        self.environment = dict(environment)
        self.release = release
        self.home = home
        self.clock_ms = clock_ms or clock_now
        self.store = ImportStore(data_dir.expanduser() / IMPORTS_FILE)
        self.chats = ChatFolder(data_dir.expanduser() / CHATS_DIR, store_key, self.clock_ms)
        self.wake = asyncio.Event()
        self._waiting: asyncio.Future[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sessions: dict[str, tuple[int, Session]] = {}
        self._turns: dict[str, list[str]] = {}
        """The host turn id of each message of an Add about to be sent (`body_of`)."""
        self._turn = ServiceTurn(BACKGROUND_SECONDS, quiet=LIVE_QUIET_MS / 1000)
        self.log: Callable[[dict[str, object]], None] = lambda _line: None
        self.store.transact(self._end_unmeant)
        self.store.transact(lambda db: db.execute(
            "UPDATE import_job SET state='expired', updated_ms=? WHERE host=? "
            "AND state='previewed'", (self.clock_ms(), CHAT_FILE.key)))
        self.sweep()

    # Users -----------------------------------------------------------------------------------
    def drop_user(self, user: str) -> None:
        """End a user's imports and forget what they brought: part of the user's deletion."""
        self.store.transact(lambda db: _drop_user(db, user))
        self.chats.drop_user(user)
        self.sweep()

    def _life(self, user: str) -> int:
        """The user's present life. What imports of an earlier one noted here goes first, if
        their deletion did not reach it."""
        life = self.port.erasures(user)

        def settle(db: sqlite3.Connection) -> None:
            if _noted_life(db, user) != life:
                _drop_user(db, user)
                db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)",
                           (_life_key(user), str(life)))

        self.store.transact(settle)
        return life

    def _end_unmeant(self, db: sqlite3.Connection) -> None:
        """End what a service before this one left under way for a user this one does not mean:
        it would store the turns under another user than the person confirmed."""
        now = self.clock_ms()
        for (user,) in db.execute("SELECT DISTINCT user_id FROM import_job").fetchall():
            if self.port.user_of(user) == user:
                continue
            db.execute("UPDATE import_job SET state='expired', updated_ms=? "
                       "WHERE user_id=? AND state='previewed'", (now, user))
            db.execute("UPDATE import_job SET state='failed', error='user_changed', "
                       "finished_ms=?, updated_ms=? WHERE user_id=? "
                       "AND state IN ('running','paused')", (now, now, user))
            # An Add whose answer was never read is not asked for again, nor a cancelled job's.
            db.execute("UPDATE import_item SET state='failed' WHERE state='sent' AND job_id IN "
                       "(SELECT job_id FROM import_job WHERE user_id=?)", (user,))

    # Previews --------------------------------------------------------------------------------
    def plan_request(self, request: Mapping[str, object], source: Source, user: str,
                     newest_ms: int | None = None) -> PlanRequest:
        """What a request asks for. ``newest_ms``: the latest message of a chat file, from
        which a range of days counts back; such a file can be years old."""
        host, now = source.key, self.clock_ms()
        mark = self.store.read(lambda db: db.execute(
            "SELECT until_ms FROM import_mark WHERE host=? AND user_id=?",
            (host, user)).fetchone())
        if source.folder is None and request.get("range") == "new":
            raise QuoteMemError("invalid_request", "A chat file has no range new: messages that "
                                                   "were imported before are left out in any")
        since, until, label = resolve_range(
            request, now_ms=now if newest_ms is None or request.get("since") is not None
            else min(now, newest_ms + 1), mark=None if mark is None else int(mark[0]))
        return PlanRequest(
            host, user, since, until, label,
            projects=_strings(request.get("projects"), "projects"),
            exclude_projects=_strings(request.get("exclude_projects"), "exclude_projects"),
            exclude_sessions=frozenset(_strings(request.get("exclude_sessions"),
                                                "exclude_sessions")),
            include_undated=source.folder is None and label == "all"
            and request.get("until") is None,
            sessions=None if request.get("sessions") is None else frozenset(
                _strings(request.get("sessions"), "sessions")))

    def preview(self, request: Mapping[str, object]) -> dict[str, object]:
        """Read a tool's files, or the chat files that were handed over, and keep the plan as a
        job awaiting confirmation."""
        source = source_of(request.get("host"))
        if source.folder is None:
            return self._preview_chats(request, source)
        user = self.port.user_of(_named_user(request))
        life = self._life(user)
        planner = self._planner(request, self.plan_request(request, source, user), life)
        for session in _tool_sessions(planner.plan, source.folder.root(
                self.environment, self.home), planner.now_ms):
            planner.add(session)
        return self._offer(f"imp-{secrets.token_hex(8)}", planner, {})

    def _preview_chats(self, request: Mapping[str, object], source: Source,
                       ) -> dict[str, object]:
        """The preview of chat files. While a question is open that decides what is imported,
        it says what was understood and has no ``preview_id``; so does a refusal that comes after
        the files were understood."""
        answers = chat_import.Answers.of(request, interactive=True)
        with _understood() as found, chat_import.refused(), self.chats.reading(
                request.get("upload_id")) as (upload, files), ChatParts(
                    files, no_header=answers.no_header) as parts:
            try:
                user = self.port.user_of(_named_user(request) or DATASET + chat_import.dataset_for(
                    parts, answers.encoding, files[0].name))
                life, before = self._life(user), [*map(reading_of, self._readings(user))]
                look = chat_import.look(parts, answers, before, now_ms=self.clock_ms())
            finally:
                if parts.csv:
                    found["csv"] = True
            found |= {"user_id": user, "software": look.software, "chat": look.document()}
            look.check_destination(dataset=bool(dataset_name(user)))
            if look.open:
                return {"preview_id": None, "host": source.key, **found}
            newest = look.found.until_ms
            if look.found.undated:
                if look.day_ms is not None:
                    newest = max(newest or 0, look.day_ms)
                elif request.get("range") is None:
                    request = {**request, "range": "all"}
            plan_request = self.plan_request(request, source, user, newest)
            job_id = f"imp-{secrets.token_hex(8)}"
            with self.chats.adds(job_id) as adds:
                planner = self._planner(request, plan_request, life, adds.write)
                if planner.learn(look, explicit=answers.choices.newest_first is not None):
                    reverse = not look.found.reading.newest_first
                    choices = replace(answers.choices, newest_first=reverse)
                    look = chat_import.look(parts, replace(answers, choices=choices), before,
                                            now_ms=look.now_ms)
                    found["chat"] = look.document()
                planner.plan.found = True
                for session in look.sessions(
                        plan_request.since_ms, plan_request.until_ms,
                        include_undated=plan_request.include_undated,
                        leaves_out=plan_request.leaves_out, session_ids=planner.session_ids):
                    planner.add(session)
                found["outside_chats"] = look.skipped.outside_chats
                found["joined_by_id"] = len(planner.joined_by_id)
                found["combined_chats"] = planner.combined_chats
                found["word_matches"] = planner.plan.word_matches + look.skipped.word_matches
                found["undated_only"] = look.found.since_ms is None
                for reason in ("out_of_range", "duplicate"):
                    if count := getattr(look.skipped, reason):
                        planner.plan.skip(reason, count)
                found["messages_skipped"] = {
                    name: count for name in ("left_out", "before_me", "ai")
                    if (count := getattr(look.skipped, name))}
                document = self._offer(job_id, planner, found, replaces=upload.preview)
            upload.user, upload.preview, upload.agreed = user, job_id, look.found.reading
            return document

    def _planner(self, request: Mapping[str, object], plan_request: PlanRequest, life: int,
                 write: Callable[[Mapping[str, object]], str] | None = None) -> _Planner:
        host, user = plan_request.host, plan_request.user_id
        self.store.read(lambda db: _refuse_second(db, host, user))
        done = set(self.store.read(lambda db: [row[0] for row in db.execute(
            "SELECT turn FROM import_turn WHERE host=? AND user_id=?", (host, user))]))
        unread = frozenset(self.store.read(lambda db: [planned_id(row[0]) for row in db.execute(
            "SELECT request_id FROM import_item JOIN import_job USING (job_id) "
            "WHERE host=? AND user_id=? AND import_item.state IN ('sent','failed')",
            (host, user))]))
        now = self.clock_ms()
        return _Planner(plan_request, keep=self.port.verbatim(), done=done, now_ms=now,
                        assistant=_saves_replies(request),
                        live_from=lambda session: _live_start(self.port, user, session),
                        held=Held.of(host, self.port.held_adds(user, host), unread), life=life,
                        write=write)

    def _offer(self, job_id: str, planner: _Planner, found: Mapping[str, object],
               replaces: str | None = None) -> dict[str, object]:
        """Note a plan as a job and answer its preview. ``found``: what else the preview
        says."""
        plan, request, now = planner.finish(), planner.plan.request, planner.now_ms
        host, user = request.host, request.user_id
        labels = self.port.session_labels(user)
        listed = plan.listed[:MAX_SESSIONS_LISTED if planner.source.folder else MAX_FILTERS]
        for row in listed:
            row["session_id"] = labels(str(row["session_id"]))
            row["title"] = row["title"] and labels(chat_import.masked(row["title"]))
        prices = self.port.prices()
        document: dict[str, object] = {
            "preview_id": job_id, "host": host, "user_id": user, "found": plan.found, **found,
            "range": {"label": request.label, "since_ms": request.since_ms,
                      "until_ms": request.until_ms},
            "live_since_ms": planner.held.live_since, "redaction": not planner.keep,
            "saves_replies": planner.assistant,
            "sessions": plan.sessions, "turns": plan.turns, "adds": len(plan.adds),
            "messages": plan.messages, "redacted_messages": plan.redacted,
            "truncated_messages": plan.truncated, "skipped": dict(sorted(plan.skipped.items())),
            "unreadable_files": dict(sorted(plan.unreadable.items())),
            "projects": [{"project": project or None, "sessions": counts[0], "turns": counts[1]}
                         for project, counts in sorted(plan.projects.items())],
            "session_list": listed,
            "sessions_listed": len(listed),
            "estimate": estimate(len(plan.adds), plan.chars, prices,
                                 self.store.read(lambda db: _measured(db, prices.chat_model)),
                                 turns_per_add=chat_import.PEOPLE_PER_ADD if any(
                                     add.session_id.startswith(chat_import.PEOPLE_PREFIX)
                                     for add in plan.adds) else TURNS_PER_ADD),
            "expires_at_ms": now + PREVIEW_TTL_MS,
        }

        self._life(user)  # Notes an erasure since the scan began; refused while one runs.

        def keep_plan(db: sqlite3.Connection) -> None:
            if _noted_life(db, user) != planner.life:
                # The plan leaves out turns that the erasure took from the store since.
                raise ImportRefused("import_expired", "This user's memory was erased while the "
                                                      "preview was made; preview again")
            # A newer preview of the same conversations replaces an unconfirmed one.
            stale = [row[0] for row in db.execute(
                "SELECT job_id FROM import_job WHERE state='previewed' "
                "AND (host=? AND user_id=? OR job_id=?)", (host, user, replaces))]
            for old in stale:
                db.execute("DELETE FROM import_item WHERE job_id=?", (old,))
                db.execute("DELETE FROM import_job WHERE job_id=?", (old,))
            summary = {name: value for name, value in document.items()
                       if name not in ("session_list", "projects", "chat")}
            db.execute(
                "INSERT INTO import_job VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, host, user, "previewed", request.since_ms, request.until_ms,
                 int(planner.keep), now, None, None, now, json.dumps(summary, sort_keys=True),
                 json.dumps(_totals(plan)), None, None))
            db.executemany(
                "INSERT INTO import_item VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(job_id, seq, add.session_id, add.path, json.dumps(add.turn_keys),
                  add.at_ms or 0, add.request_id, add.turns, "pending", 0, None)
                 for seq, add in enumerate(plan.adds)])

        self.store.transact(keep_plan)
        self.log({"event": "import_previewed", "host": host, "adds": len(plan.adds),
                  "turns": plan.turns, **({} if planner.source.folder is not None else {
                      "software": found.get("software") or "other"})})
        return document

    # Chat files ------------------------------------------------------------------------------
    def hand_over(self, request: Mapping[str, object]) -> dict[str, object]:
        """Take one part of a chat file (`ChatFolder.take`)."""
        return self.chats.take(request, keep=self.port.verbatim())

    def _readings(self, user: str) -> list[dict[str, object]]:
        """How the chat files of a user were read before (`fields_of`), the latest first."""
        key = _readings_key(user)
        row = self.store.read(lambda db: db.execute(
            "SELECT value FROM meta WHERE key=?", (key,)).fetchone())
        opened = None if row is None else Seal.under(self.chats.store_key()).open(
            base64.b64decode(row[0]), key)
        return [] if opened is None else json.loads(opened)

    def _keep_reading(self, user: str, reading: Reading) -> None:
        """Keep a reading that the person confirmed, sealed: it tells who was in a chat."""
        key, fields = _readings_key(user), fields_of(reading)
        kept = [fields, *(one for one in self._readings(user) if one != fields)]
        sealed = Seal.under(self.chats.store_key()).close(
            json.dumps(kept[:KEPT_READINGS]).encode("ascii"), key)
        self.store.transact(lambda db: db.execute(
            "INSERT OR REPLACE INTO meta VALUES (?,?)",
            (key, base64.b64encode(sealed).decode("ascii"))))

    def sweep(self) -> None:
        """Remove the chat files nobody waits for any more (`ChatFolder.sweep`). A change of the
        privacy setting ends their imports, for what waits was written under the other one."""
        if not self.chats.waiting():
            return
        keep, now = self.port.verbatim(), self.clock_ms()

        def awaited(db: sqlite3.Connection) -> frozenset[str]:
            db.execute("UPDATE import_job SET state='failed', error='secrets_setting_changed', "
                       "finished_ms=?, updated_ms=?, wait=NULL WHERE host=? AND keep!=? "
                       "AND state IN ('running','paused')", (now, now, CHAT_FILE.key, int(keep)))
            db.execute("UPDATE import_job SET state='expired', updated_ms=? WHERE host=? "
                       "AND state='previewed' AND (keep!=? OR created_ms<?)",
                       (now, CHAT_FILE.key, int(keep), now - PREVIEW_TTL_MS))
            # An Add that a cancelled job had sent is still read back.
            return frozenset(row[0] for row in db.execute(
                "SELECT job_id FROM import_job WHERE host=? AND (state IN "
                "('previewed','running','paused') OR state='cancelled' AND EXISTS (SELECT 1 "
                "FROM import_item WHERE import_item.job_id=import_job.job_id "
                "AND import_item.state='sent'))", (CHAT_FILE.key,)))

        self.chats.sweep(lambda: self.store.transact(awaited), keep=keep)

    def start(self, preview_id: object) -> dict[str, object]:
        """Confirm a preview: its job starts. Nothing was sent before."""
        if not isinstance(preview_id, str):
            raise QuoteMemError("invalid_request", "preview_id is required")
        planned = self.store.read(lambda db: db.execute(
            "SELECT user_id FROM import_job WHERE job_id=?", (preview_id,)).fetchone())
        if planned is not None:
            self._life(planned[0])  # A preview of an earlier life is gone after this.
        now = self.clock_ms()
        keep = self.port.verbatim()

        def confirm(db: sqlite3.Connection) -> str:
            row = db.execute("SELECT host, state, created_ms, user_id, keep FROM import_job "
                             "WHERE job_id=?", (preview_id,)).fetchone()
            if row is not None and row[0] == CHAT_FILE.key and (
                    row[1] == "expired" or row[1] == "previewed"
                    and not self.chats.holds(preview_id)):
                raise ImportRefused("import_expired", GONE, reason="files")
            if row is None or row[1] != "previewed":
                raise ImportRefused("import_not_found", "No preview with this id is waiting")
            if now - int(row[2]) > PREVIEW_TTL_MS:
                db.execute("UPDATE import_job SET state='expired', updated_ms=? WHERE job_id=?",
                           (now, preview_id))
                return "expired"
            _refuse_second(db, row[0], row[3])
            # An import of the same conversations that ended after this preview may have stored
            # some of its turns, and the secrets setting decides what is sent: each change needs
            # a new preview.
            later = db.execute("SELECT 1 FROM import_job WHERE host=? AND user_id=? "
                               "AND finished_ms > ? AND state IN ('done','cancelled','failed') "
                               "LIMIT 1", (row[0], row[3], int(row[2]))).fetchone()
            if later is not None or bool(row[4]) != keep:
                db.execute("UPDATE import_job SET state='expired', updated_ms=? WHERE job_id=?",
                           (now, preview_id))
                return "expired"
            db.execute("UPDATE import_job SET state='running', started_ms=?, updated_ms=? "
                       "WHERE job_id=?", (now, now, preview_id))
            return "running"

        state = self.store.transact(confirm)
        if state == "expired":
            raise ImportRefused("import_expired", "The preview expired; preview again")
        if (agreed := self.chats.release(preview_id)) is not None:
            self._keep_reading(*cast(tuple[str, Reading], agreed))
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
        if target == "cancelled":
            self.chats.release(job_id)
        self.sweep()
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
    def tools_for(self, user: str, requests: Iterable[tuple[str, str]],
                  ) -> dict[tuple[str, str], str]:
        """The program each of a user's Adds came from, by session and request id, for those
        that an import of this folder stored."""
        def read(db: sqlite3.Connection) -> dict[tuple[str, str], str]:
            jobs: dict[tuple[str, str], str] = {}
            for session, request in requests:
                if imports_own(session, request) and (row := db.execute(
                        "SELECT job_id FROM import_item JOIN import_job USING(job_id) "
                        "WHERE user_id=? AND session_id=? AND request_id=? "
                        "AND import_item.state='stored' ORDER BY started_ms LIMIT 1",
                        (user, session, request)).fetchone()):
                    jobs[session, request] = row[0]
            clients = {job: _client(*db.execute(
                "SELECT host, json_extract(preview, '$.software') FROM import_job "
                "WHERE job_id=?", (job,)).fetchone()) for job in set(jobs.values())}
            return {add: clients[job] for add, job in jobs.items()}

        return self.store.read(read)

    _JOB = (
        "SELECT job_id, host, user_id, state, since_ms, until_ms, created_ms, "
        "started_ms, finished_ms, updated_ms, preview, totals, wait, error, "
        "state IN ('paused','cancelled') AND EXISTS (SELECT 1 FROM import_item "
        "WHERE import_item.job_id=import_job.job_id AND state='sent') FROM import_job ")

    def job(self, job_id: str) -> dict[str, object]:
        prices = self.port.prices()

        def read(db: sqlite3.Connection) -> dict[str, object]:
            row = db.execute(
                self._JOB + "WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise ImportRefused("import_not_found", "No import with this id")
            return _job_document(row, prices, _measured(db, prices.chat_model))

        return self.store.read(read)

    def status(self, host: object = None) -> dict[str, object]:
        """Every source, or the one named: whether its folder exists (true for a chat file, which
        has none), its last imports and its jobs, newest first."""
        asked = SOURCES.values() if host is None else (source_of(host),)
        now, prices = self.clock_ms(), self.port.prices()

        def read(db: sqlite3.Connection) -> dict[str, object]:
            measured = _measured(db, prices.chat_model)
            jobs = [_job_document(row, prices, measured) for row in db.execute(
                self._JOB + "WHERE state != 'previewed' OR created_ms > ? "
                "ORDER BY created_ms DESC LIMIT 50", (now - PREVIEW_TTL_MS,))]
            marks = {(row[0], row[1]): row for row in db.execute(
                "SELECT host, user_id, until_ms, at_ms, turns, memories FROM import_mark")}
            return {"jobs": jobs, "marks": marks}

        found = self.store.read(read)
        jobs = cast(list[dict[str, object]], found["jobs"])
        marks = cast(dict[tuple[str, str], tuple[object, ...]], found["marks"])
        sources: list[dict[str, object]] = []
        for source in asked:
            name = source.key
            sources.append({
                "host": name, "found": source.folder is None or source.folder.root(
                    self.environment, self.home).is_dir(),
                "imports": [{"user_id": user, "until_ms": row[2], "at_ms": row[3],
                             "turns": row[4], "memories": row[5]}
                            for (mark_host, user), row in sorted(marks.items())
                            if mark_host == name],
                "jobs": [job for job in jobs if job["host"] == name][:10],
            })
        return {"now_ms": now, "sources": sources}

    # The runner ------------------------------------------------------------------------------
    def busy(self) -> bool:
        """A job can still send or settle an Add, even after a pause or cancellation."""
        return self.store.read(lambda db: db.execute(
            "SELECT 1 FROM import_job WHERE state='running' OR "
            "(state IN ('paused','cancelled') AND EXISTS (SELECT 1 FROM import_item "
            "WHERE import_item.job_id=import_job.job_id AND state='sent')) LIMIT 1"
        ).fetchone() is not None)

    def _next(self) -> tuple[str, str, str, bool, dict[str, object]] | None:
        """The next Add: ``(job, host, user, keep, item)``. First an Add a stopped job had
        sent, read back so its turns are known stored; then the oldest running job's, a job
        with none left being finished first. ``item["preview"]``: what the job's preview said;
        ``item["settling"]``: only settle an Add already sent."""
        now = self.clock_ms()

        def pick(db: sqlite3.Connection) -> tuple[str, str, str, bool, dict[str, object]] | None:
            jobs = db.execute(
                "SELECT job_id, host, user_id, keep, state, preview FROM import_job "
                "WHERE state IN ('running','paused','cancelled') "
                "ORDER BY state='running', started_ms, job_id").fetchall()
            for job_id, host, user, keep, state, preview in jobs:
                settling = state != "running"
                item = db.execute(
                    "SELECT seq, session_id, path, turn_keys, request_id, turns, state, "
                    "tries FROM import_item WHERE job_id=? AND state IN "
                    + ("('sent')" if settling else "('sent','pending')")
                    + " ORDER BY state='pending', seq LIMIT 1", (job_id,)).fetchone()
                if item is None:
                    if not settling:
                        _finish(db, job_id, host, user, now)
                    continue
                return job_id, host, user, bool(keep), {
                    "seq": item[0], "session_id": item[1], "path": item[2],
                    "turn_keys": json.loads(item[3]), "request_id": item[4],
                    "turns": item[5], "state": item[6], "tries": item[7],
                    "preview": json.loads(preview), "settling": settling}
            return None

        return self.store.transact(pick)

    def _session(self, host: str, path: Path) -> Session | None:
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

    def body_of(self, job_id: str, host: str, user: str, keep: bool,
                item: Mapping[str, object], life: int) -> dict[str, object] | None:
        """The Add of a planned item: as it waits in the service, or read again from its tool's
        file. None when it is gone or its turns are changed."""
        source = SOURCES[host]
        if source.folder is None:
            waiting = self.chats.add(job_id, cast(str, item["path"]))
            if waiting is None:
                return None
            self._turns[cast(str, item["request_id"])] = waiting["turns"]
            return {"user_id": user, "session_id": item["session_id"],
                    "request_id": item["request_id"], "messages": waiting["messages"],
                    **({"source_metadata_version": 1} if any(
                        "source_participant" in message for message in waiting["messages"])
                       else {})}
        path = Path(cast(str, item["path"]))
        if not within(path, source.folder.root(self.environment, self.home)):
            return None
        session = self._session(host, path)
        keys = cast(list[str], item["turn_keys"])
        if session is None:
            return None
        sid = f"{source.session_prefix}{session.session_id}"
        never = PlanRequest(host, user, None, 0, "")
        said_first = cast(dict[str, object], item["preview"])
        turn_keys: list[list[str]] = []
        batches = session_adds(session, never, keep=keep, done=set(), live_since=None,
                               now_ms=self.clock_ms(), only=frozenset(keys),
                               assistant=bool(said_first.get("saves_replies", True)),
                               keys=turn_keys, life=life)
        for (turns, messages), said in zip(batches, turn_keys, strict=True):
            if [turn.key for turn in turns] == keys and sid == item["session_id"] \
                    and planned_id(cast(str, item["request_id"])) == request_id(
                        sid, turns, life):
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

    async def _gate(self, job_id: str, keep: bool, sleep: Sleep, *, settling: bool = False,
                    ) -> bool:
        """Wait for service, a turn beside live Adds and the day's remaining share.

        False when the job is no longer running (or, ``settling``, no longer
        paused or cancelled). A job that was planned under another privacy setting (``keep``)
        ends here, also while it waits: it is previewed again."""
        allowed = ("paused", "cancelled") if settling else ("running",)
        quiet_ms = 0
        checked = self.clock_ms()
        while True:
            if self._state_of(job_id) not in allowed:
                return False
            if not settling and self.port.verbatim() != keep:
                await asyncio.to_thread(self._fail, job_id, "secrets_setting_changed")
                return False
            now = self.clock_ms()
            serving = self.port.serving()
            busy = serving and self.port.live_adds() > 0
            # An idle observation counts at most one poll, even just after a live save.
            if serving and not busy:
                quiet_ms += min(LIVE_POLL_MS, max(0, now - checked))
            checked = now
            if not serving:
                wait = "service_starting"
            elif self._turn.defer(busy, now / 1000) and (busy or quiet_ms < LIVE_QUIET_MS):
                wait = "live_turns"
            elif (spend := self.port.spend()) is not None and _over_share(spend):
                quiet_ms = 0
                wait = "daily_share"
            else:
                self._set_wait(job_id, None)
                return True
            self._set_wait(job_id, wait)
            await sleep(LIVE_POLL_MS / 1000 if wait != "daily_share" else 60)

    def add_ended(self) -> None:
        """A completion thread wakes the importer once no other Add is in flight."""
        waiting = self._waiting
        if waiting is None:
            return

        def check() -> None:
            if not waiting.done() and self.port.live_adds() == 0:
                waiting.set_result(None)

        with suppress(RuntimeError):
            waiting.get_loop().call_soon_threadsafe(check)

    async def _ended(self, sleep: Sleep, longest: float) -> bool:
        """Wait until the service completes no Add any more, the one just sent included, at most
        ``longest`` seconds; whether it came to that. A live Add beside it is noted (`_gate`)."""
        # Subscribe before reading the count. Keep checking for live requests that came
        # and went while the import's own background Add was running.
        async def poll() -> bool:
            for step in range(math.ceil(longest / ENDED_POLL_SECONDS) + 1):
                if step:
                    await sleep(ENDED_POLL_SECONDS)
                running = self.port.live_adds()
                if running == 0:
                    return True
                if running > 1:
                    self._turn.defer(True, self.clock_ms() / 1000)
            return False

        waiting: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting = waiting
        checking = asyncio.create_task(poll())
        try:
            await asyncio.wait((checking, waiting), return_when=asyncio.FIRST_COMPLETED)
            return checking.result() if checking.done() else True
        finally:
            self._waiting = None
            waiting.cancel()
            checking.cancel()
            await asyncio.gather(checking, return_exceptions=True)

    async def _send(self, client: str, keep: bool, body: Mapping[str, object], sleep: Sleep,
                    job_id: str,
                    ) -> tuple[int, dict[str, object], dict[str, str], bool]:
        """Read the same Add to completion even after a pause or cancel, and whether the
        service took it before that answer. An erased user ends the job (status 0). A timeout
        leaves the request id for another try. An Add still being completed is asked again
        once it has ended (`_ended`), and after a pause if that question started it again."""
        started = self.clock_ms()
        turns = self._turns.pop(cast(str, body.get("request_id")), None)
        headers = {"prefer": "respond-async",
                   **({} if turns is None else {"x-quotemem-turns": json.dumps(turns)}),
                   "x-quotemem-client": client + (
                       f"/{self.release}" if 0 < len(self.release) <= 32 and all(
                           char.isascii() and (char.isalnum() or char in "._+-")
                           for char in self.release) else "")}
        if keep:
            headers["x-quotemem-secrets"] = "kept"
        polls, ended = 0, False
        while True:
            status, answer_headers, raw = await self.port.post("/memory/add", body, headers)
            try:
                document: object = json.loads(raw) if raw else {}
            except ValueError:
                document = {}
            if not isinstance(document, dict):
                document = {}
            if status != 202:
                return status, cast(dict[str, object], document), answer_headers, polls > 0
            if self._state_of(job_id) is None:
                return 0, {}, {}, True
            if self.clock_ms() - started > POLL_LIMIT_MS:
                return 504, {"code": "import_timeout"}, {}, True
            polls += 1
            hint = _retry_after(answer_headers)
            pause = min(60.0, _poll_delay(polls, hint))
            if ended or hint is not None:
                await sleep(pause)
                ended = False
            else:
                ended = await self._ended(sleep, pause)

    async def _read_result(self, job_id: str, user: str, session: str, request: str,
                           sleep: Sleep, headers: Mapping[str, str] | None = None,
                           ) -> dict[str, object]:
        """Read a confirmed Add without submitting it again, even when its result is busy."""
        until = self.clock_ms() + UNTOLD_LIMIT_MS
        remaining = UNTOLD_LIMIT_MS
        attempt = 0
        while True:
            if headers is not None:
                attempt += 1
                remaining = min(remaining, until - self.clock_ms())
                if remaining <= 0 or self._state_of(job_id) != "running":
                    break
                hint = _retry_after(headers)
                if hint is not None and hint * 1000 > remaining:
                    break
                # Bound scheduled waits too if the clock moves back.
                delay = min(remaining / 1000, max(hint or 0, _poll_delay(attempt, None)))
                remaining -= max(1, int(delay * 1000))
                await sleep(delay)
                if self.clock_ms() > until or self._state_of(job_id) != "running":
                    break
            try:
                report, headers = await self.port.add_result(user, session, request)
            except Exception as error:  # noqa: BLE001 - the Add is already stored
                service_log.hidden(error)
                report, headers = None, {}
            if report is not None:
                return report
        return {}

    async def run_once(self, sleep: Sleep) -> bool:
        """Send the next Add of a running job; False when there is none."""
        picked = await asyncio.to_thread(self._next)
        if picked is None:
            return False
        job_id, host, user, keep, item = picked
        settling = bool(item.get("settling"))
        if cast(int, item["tries"]) >= 2 * MAX_TRIES:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                    {"code": "too_many_tries"}, None)
            return True
        if not await self._gate(job_id, keep, sleep, settling=settling):
            return True
        # The user may have been erased, or the conversation forgotten, while this job waited.
        try:
            life = await asyncio.to_thread(self._life, user)
        except ImportRefused:
            await sleep(1)  # The user is being erased, which ends this job too.
            return True
        session_id = cast(str, item["session_id"])
        start = await asyncio.to_thread(_live_start, self.port, user, session_id)
        if start == "forgotten_conversation":
            await asyncio.to_thread(self._settle, job_id, host, user, item, "skipped",
                                    {"reason": start}, None)
            return True
        body = await asyncio.to_thread(self.body_of, job_id, host, user, keep, item, life)
        seq = cast(int, item["seq"])
        if body is None:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "skipped",
                                    {"reason": "changed"}, None)
            return True
        # Rebuilding a large Add can outlast the gap between live saves.
        if self.port.live_adds() and self._turn.defer(True, self.clock_ms() / 1000):
            self._turns.pop(cast(str, item["request_id"]), None)
            return True
        if not await asyncio.to_thread(self._mark_sent, job_id, seq):
            self._turns.pop(cast(str, item["request_id"]), None)
            return True
        self._turn = ServiceTurn(BACKGROUND_SECONDS, quiet=LIVE_QUIET_MS / 1000)
        software = cast(dict[str, object], item["preview"]).get("software")
        before, sent_ms = self.port.usage(), self.clock_ms()
        status, document, headers, taken = await self._send(
            _client(host, software), keep, body, sleep, job_id)
        after = self.port.usage()
        seconds = (self.clock_ms() - sent_ms) / 1000
        used = {name: max(0, after.get(name, 0) - before.get(name, 0)) for name in after}
        first = item["state"] == "pending" and not item["tries"]
        code = document.get("code")
        if status == 0:
            return True
        if status in (429, 503) and item["state"] == "pending" and not taken:
            # Nothing of it is stored: it waits like the others, and a pause or a cancel
            # holds it back.
            if not await asyncio.to_thread(self._requeue, job_id, user, item):
                return True
        report = document.get("agent")
        agent = cast(dict[str, object], report) if isinstance(report, dict) else {}
        erased = status == 200 and agent.get("status") == "deleted"
        if status == 200 and not erased:
            if "added" in agent and agent["added"] is None:
                agent = await self._read_result(job_id, user, session_id,
                                                cast(str, item["request_id"]), sleep, headers)
            await asyncio.to_thread(self._settle, job_id, host, user, item, "stored",
                                    {"status": 200, **_counts(agent)}, used,
                                    seconds if first else None)
        elif status == 429:
            # The service does not take or finish it now: that can last a day (a reached cap, a
            # provider that is out) and says nothing of the Add, so the answer uses up no try.
            await asyncio.to_thread(self._untried, job_id, seq)
            self._set_wait(job_id, _WAITS.get(cast(str, code), "service_busy"))
            await sleep(min(300.0, _retry_after(headers) or 60.0))
        elif status >= 500:
            tries = cast(int, item["tries"]) + 1
            if tries >= MAX_TRIES and status != 503:
                await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                        {"status": status, "code": code}, used)
            else:
                hint = _retry_after(headers)
                await sleep(min(300.0, hint if hint is not None else 5.0 * tries))
        elif status == 422 and await asyncio.to_thread(
                _live_start, self.port, user, session_id) == "forgotten_conversation":
            await asyncio.to_thread(self._settle, job_id, host, user, item, "skipped",
                                    {"reason": "forgotten_conversation"}, used)
        elif status == 422 and code == "operation_conflict" and await asyncio.to_thread(
                self.port.holds_add, user, session_id, cast(str, item["request_id"])):
            # The turn ids survive a change in the file or its privacy setting.
            saved = await self._read_result(job_id, user, session_id,
                                            cast(str, item["request_id"]), sleep)
            await asyncio.to_thread(self._settle, job_id, host, user, item, "stored",
                                    {"status": status, "code": code, **_counts(saved)}, used)
        elif erased or status == 422 and code == "operation_conflict":
            # Nothing is stored under this id (a forget or a change committed while it was
            # admitted, an acknowledgement that expired, or an erasure of the user, which a
            # rebuilt store counts from 0 again): the turns go again under a new id, unless
            # the job was cancelled.
            if settling or cast(int, item["tries"]) + 1 >= MAX_TRIES:
                await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                        {"status": status, "code": code}, used)
            else:
                await asyncio.to_thread(self._requeue, job_id, user, item, rotate=True)
        elif status in (401, 403):
            await asyncio.to_thread(self._fail, job_id, f"refused_{status}")
        else:
            await asyncio.to_thread(self._settle, job_id, host, user, item, "failed",
                                    {"status": status, "code": code}, used)
        return True

    def _requeue(self, job_id: str, user: str, item: Mapping[str, object],
                 *, rotate: bool = False) -> bool:
        """Return an unaccepted Add to the queue unless its conversation was forgotten."""
        request = cast(str, item["request_id"])
        if rotate:
            planned = planned_id(request)
            request = f"{planned[:MAX_ID_CHARS - 4]}:r{cast(int, item['tries']) + 1}"
        changed = self.store.transact(lambda db: db.execute(
            "UPDATE import_item SET request_id=?, state='pending' "
            "WHERE job_id=? AND seq=? AND state='sent'", (request, job_id, item["seq"])).rowcount)
        if not changed:
            return False
        # A cut that passed a sent item cannot miss it again once it is pending.
        session = cast(str, item["session_id"])
        if _live_start(self.port, user, session) == "forgotten_conversation":
            self.forget_conversation(user, lambda: session)
            return False
        return True

    def _mark_sent(self, job_id: str, seq: int) -> bool:
        """A picked item can be skipped by a conversation cut while it waits."""
        return self.store.transact(lambda db: db.execute(
            "UPDATE import_item SET state='sent', tries=tries+1 WHERE job_id=? AND seq=? "
            "AND (state='sent' OR (state='pending' AND EXISTS (SELECT 1 FROM import_job "
            "WHERE import_job.job_id=import_item.job_id AND state='running')))",
            (job_id, seq)).rowcount) == 1

    def _untried(self, job_id: str, seq: int) -> None:
        """Give back the try an answer 429 took."""
        self.store.transact(lambda db: db.execute(
            "UPDATE import_item SET tries=max(0, tries-1) WHERE job_id=? AND seq=?",
            (job_id, seq)))

    def _fail(self, job_id: str, error: str) -> None:
        now = self.clock_ms()
        self.store.transact(lambda db: db.execute(
            "UPDATE import_job SET state='failed', error=?, finished_ms=?, updated_ms=? "
            "WHERE job_id=?", (error, now, now, job_id)))

    def forget_conversation(self, user: str, lookup: Callable[[], str | None]) -> None:
        """Apply a proved conversation cut to unsent turns of already confirmed jobs."""
        jobs = self.store.read(lambda db: db.execute(
            "SELECT job_id, host FROM import_job WHERE user_id=? AND state IN ('running','paused')",
            (user,)).fetchall())
        if not jobs or (session := lookup()) is None:
            return

        def first(db: sqlite3.Connection, job: str, name: str, after: int,
                  ) -> tuple[int, str] | None:
            return db.execute(
                "SELECT i.seq, i.turn_keys FROM import_item i JOIN import_job j USING(job_id) "
                "WHERE job_id=? AND i.seq>? AND i.session_id=? AND i.state='pending' "
                "AND j.state IN ('running','paused') ORDER BY i.seq LIMIT 1",
                (job, after, name)).fetchone()

        for job_id, host in jobs:
            for name in _session_names(session):
                after = -1
                while row := self.store.read(partial(first, job=job_id, name=name, after=after)):
                    after = row[0]
                    item = {"seq": after, "turn_keys": json.loads(row[1]), "session_id": name}
                    self._settle(job_id, host, user, item, "skipped",
                                 {"reason": "forgotten_conversation"}, None, pending_only=True)

    def _settle(self, job_id: str, host: str, user: str, item: Mapping[str, object],
                state: ItemState, outcome: dict[str, object],
                used: Mapping[str, int] | None, seconds: float | None = None,
                *, pending_only: bool = False) -> None:
        """Record an outcome once. Only the sender can settle an Add in flight."""
        now, model = self.clock_ms(), self.port.prices().chat_model
        session = cast(str, item["session_id"])

        def settle(db: sqlite3.Connection) -> None:
            row = db.execute(
                "SELECT j.totals, j.state, i.state FROM import_job j JOIN import_item i "
                "ON j.job_id=i.job_id WHERE j.job_id=? AND i.seq=?",
                (job_id, item["seq"])).fetchone()
            if row is None or row[2] not in ("pending", "sent"):
                return
            if pending_only and (row[1] not in ACTIVE or row[2] != "pending"):
                return
            keys = list(cast(list[str], item["turn_keys"]))
            batch = [cast(int, item["seq"])]
            forgotten = outcome.get("reason") == "forgotten_conversation"
            if forgotten and row[1] in ACTIVE:
                # A session tombstone covers unsent turns without opening their files.
                for seq, pending in db.execute(
                    "SELECT seq, turn_keys FROM import_item WHERE job_id=? AND seq>? "
                    "AND seq<? AND session_id=? AND state='pending'",
                    (job_id, batch[0], batch[0] + SKIP_PAGE, session),
                ):
                    batch.append(seq)
                    keys.extend(json.loads(pending))
            encoded = json.dumps(outcome, sort_keys=True)
            db.executemany("UPDATE import_item SET state=?, outcome=? WHERE job_id=? AND seq=?",
                           ((state, encoded, job_id, seq) for seq in batch))
            totals = cast(dict[str, object], json.loads(row[0]))
            totals["held"] = (cast(int, totals.get("held", 0))
                              + cast(int, outcome.get("held", 0)))
            totals["adds_done"] = cast(int, totals["adds_done"]) + len(batch)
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
                failed = cast(dict[str, int], totals.setdefault("failed", {}))
                reason = str(outcome.get("code") or f"answer_{outcome.get('status')}")
                failed[reason] = failed.get(reason, 0) + 1
            if used:
                calls = cast(dict[str, int], totals["calls"])
                tokens = cast(dict[str, int], totals["tokens"])
                calls["chat"] += used.get("chat_calls", 0)
                calls["embedding"] += used.get("embedding_calls", 0)
                tokens["chat_input"] += used.get("chat_input", 0)
                tokens["chat_output"] += used.get("chat_output", 0)
                tokens["embedding"] += used.get("embedding_tokens", 0)
                if seconds is not None:
                    by_model = cast(dict[str, dict[str, object]],
                                    totals.setdefault("measured", {}))
                    took = Measured(model)
                    for more in (by_model.get(str(model), {}),
                                 {**used, "adds": 1, "seconds": seconds}):
                        took.count(more)
                    by_model[str(model)] = {name: value for name, value in asdict(took).items()
                                            if name != "model"}
            db.execute("UPDATE import_job SET totals=?, updated_ms=? WHERE job_id=?",
                       (json.dumps(totals, sort_keys=True), now, job_id))
            # A turn that was no longer there was not sent; it can come in when it is back.
            if state == "stored" or forgotten:
                db.executemany("INSERT OR IGNORE INTO import_turn VALUES (?,?,?,?)",
                               [(host, user, turn_hash(host, session, key), now)
                                for key in keys])
            if pending_only and row[1] == "running" and totals["adds_done"] == totals["adds"]:
                _finish(db, job_id, host, user, now)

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
        sweeping = asyncio.create_task(self._sweep_often())
        try:
            while not stop.is_set():
                try:
                    worked = await self.run_once(waiter)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # noqa: BLE001 - the runner outlives one bad Add
                    service_log.fault(service_log.Place.IMPORT, error)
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
        finally:
            sweeping.cancel()

    async def _sweep_often(self) -> None:
        """`sweep` beside the Adds, for an erasure, a changed setting or time ends a wait too."""
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                await asyncio.to_thread(self.sweep)
            except Exception as error:  # noqa: BLE001 - it is tried again
                service_log.fault(service_log.Place.IMPORT, error)

    async def _woken(self, stop: asyncio.Event) -> None:
        waits = [asyncio.ensure_future(self.wake.wait()), asyncio.ensure_future(stop.wait())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiting in waits:
                waiting.cancel()


def _counts(agent: Mapping[str, object]) -> dict[str, int]:
    """Count what the report shows for a new or recovered Add."""
    reasons = agent.get("reasons")
    count = (cast(dict[str, object], reasons).get("possible_restatement")
             if isinstance(reasons, dict) else None)
    added = agent.get("added")
    return {"held": count if type(count) is int else 0,
            "memories": added if type(added) is int else 0}


def _session_names(session_id: str) -> list[str]:
    """Chat files can name the same conversation under different speaker assignments."""
    for prefix in CHAT_PREFIXES:
        if session_id.startswith(prefix):
            return [one + session_id.removeprefix(prefix) for one in CHAT_PREFIXES]
    return [session_id]


def _live_start(port: ServicePort, user: str, session_id: str,
                ) -> int | Literal["forgotten_conversation"] | None:
    """A conversation is forgotten when it was forgotten under any speaker assignment."""
    starts = [start for name in _session_names(session_id)
              if (start := port.live_session_start(user, name)) is not None]
    return "forgotten_conversation" if "forgotten_conversation" in starts else min(
        (start for start in starts if isinstance(start, int)), default=None)


def _client(host: str, software: object) -> str:
    """The name an import's Adds are sent under."""
    return f"import:{software}" if software else SOURCES[host].client


def _named_user(request: Mapping[str, object]) -> str | None:
    named = request.get("user_id")
    if named is not None and (
            not isinstance(named, str) or not 0 < len(named) <= MAX_USER_ID_CHARS):
        raise QuoteMemError("invalid_request", f"user_id is 1 to {MAX_USER_ID_CHARS} characters")
    return named


@contextmanager
def _understood() -> Iterator[dict[str, object]]:
    """What is understood of chat files: a refusal says it too, so that the person can answer
    in another way."""
    found: dict[str, object] = {}
    try:
        yield found
    except ImportRefused as refusal:
        refusal.details = {**found, **refusal.details}
        raise


def _refuse_second(db: sqlite3.Connection, host: str, user: str) -> None:
    """Refuse an import beside one of the same source for the same user."""
    if db.execute("SELECT 1 FROM import_job WHERE host=? AND user_id=? AND state IN "
                  "('running','paused') LIMIT 1", (host, user)).fetchone() is not None:
        raise ImportRefused("import_busy", "An import of this source is under way")


def _measured(db: sqlite3.Connection, model: str | None) -> Measured:
    """What the Adds of all imports took that ``model`` read."""
    found = Measured(model)
    for (totals,) in db.execute("SELECT totals FROM import_job"):
        by_model = cast(dict[str, dict[str, object]], json.loads(totals).get("measured") or {})
        found.count(by_model.get(str(model), {}))
    return found


def _finish(db: sqlite3.Connection, job_id: str, host: str, user: str, now: int) -> None:
    db.execute("UPDATE import_job SET state='done', finished_ms=?, updated_ms=?, wait=NULL "
               "WHERE job_id=?", (now, now, job_id))
    # Only a completed range advances --range new. Every stored Add counts, even after cancel.
    db.execute(
        "INSERT OR REPLACE INTO import_mark "
        "SELECT host, user_id, max(until_ms) FILTER (WHERE state='done'), ?, "
        "sum(json_extract(totals, '$.turns_stored')), sum(json_extract(totals, '$.memories')) "
        "FROM import_job WHERE host=? AND user_id=? AND state IN ('done','cancelled','failed') "
        "GROUP BY host, user_id", (now, host, user))


def _job_document(row: Sequence[object], prices: Prices, measured: Measured,
                  ) -> dict[str, object]:
    """A job as it is shown; ``rest`` is what one under way may still take."""
    (job_id, host, user, state, since, until, created, started, finished, updated, preview,
     totals, wait, error, settling) = row
    counts = json.loads(cast(str, totals))
    counts.setdefault("held", 0)  # Jobs started before review counts were recorded.
    hint = ("Run `quotemem import held` for this user to review the original messages "
            "in your own copy and confirm or drop each item." if counts["held"] else None)
    return {"job_id": job_id, "host": host, "user_id": user, "state": state,
            "range": {"since_ms": since, "until_ms": until}, "created_ms": created,
            "started_ms": started, "finished_ms": finished, "updated_ms": updated,
            "preview": json.loads(cast(str, preview)), "totals": counts, "held_hint": hint,
            "rest": _rest(counts, prices, measured) if state in ACTIVE else None,
            "wait": wait, "error": error, "settling": bool(settling)}


def _rest(counts: Mapping[str, Any], prices: Prices, measured: Measured) -> dict[str, object]:
    adds, done = int(counts["adds"]), int(counts["adds_done"])
    left = max(0, adds - done)
    return estimate(left, int(counts.get("chars", 0)) * left // max(1, adds), prices, measured)


def _poll_delay(attempt: int, hint: float | None) -> float:
    """Seconds until the next result check."""
    return hint if hint is not None else 2.0 if attempt == 1 else 3.0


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

