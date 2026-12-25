"""The past conversations the import can read (``quotemem import``), and where they come from.

A `Source` says all the import job needs to know of one kind of conversations; the job names
none. One of them is the chat file of any program that a person hands over
(`agent.chat_import`). Each of the others is a tool, called its host, that keeps its
conversations in a `Folder` of this computer, one file per session:

- ``claude-code``: ``~/.claude/projects/<project>/<session>.jsonl`` (``$CLAUDE_CONFIG_DIR``
  instead of ``~/.claude`` when set), one record per line: ``{"type": "user"|"assistant",
  "message": {"content"}, "uuid", "timestamp", "cwd", "isSidechain", "isMeta"}``;
- ``codex``: ``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`` (``$CODEX_HOME`` instead of
  ``~/.codex``; older ones compressed as ``.jsonl.zst``), a ``session_meta`` record, then
  events: ``item_completed`` with a ``UserMessage`` or an ``AgentMessage`` (or the older
  ``user_message`` and ``agent_message`` events), ``task_started`` and ``task_complete``,
  each with its ``turn_id``;
- ``cursor``: ``~/.cursor/projects/<project>/agent-transcripts/<chat>/<chat>.jsonl``, as the
  plugins read it (``integrations/core/transcript.mjs``): ``{"role": "user", ...}`` lines with
  a ``<user_query>`` part and a ``<timestamp>``, ``{"role": "assistant"}`` lines and
  ``{"type": "turn_ended"}`` lines.

`turns_from_records` is the port of the plugins' ``turnsFromRecords`` (Claude Code's and
Cursor's lines); the fixture ``integrations/core/test/transcript-turns.json`` is read by both.
A turn is the user's message (more than one when the user added to a running turn) and the
last assistant text after it, its final reply. Sidechains (a subagent's thread) are skipped,
and so is a Codex session a subagent ran. Only regular files are read, a line of at most
`MAX_LINE_BYTES`, and nothing here writes, logs or keeps a word of what it reads.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import re
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final, cast

from quotemem.core.errors import QuoteMemError
from quotemem.core.tool_names import AI_CHAT_HOST

MAX_LINE_BYTES: Final = 16 * 1_048_576
"""A longer line (a pasted file, an image) is skipped."""
MAX_FILE_BYTES: Final = 1 << 30
"""A larger file is not read; the preview counts it as unreadable."""
_MS_2000: Final = 946_684_800_000
_DAY_MS: Final = 86_400_000


@dataclass(frozen=True, slots=True)
class Said:
    """One message: its text and when it was said (epoch ms; None when the host gives none)."""

    text: str
    time_ms: int | None


@dataclass(slots=True)
class Turn:
    """One user turn of a session.

    Attributes:
        key: The host's own id of the turn: Claude Code's user record ``uuid``, Codex's
            ``turn_id``, for Cursor (which keeps no ids) its place and words.
        ordinal: The turn's place in the session, from 0.
        users: What the user said, in order.
        assistant: The final assistant reply, None when there is none.
        ended: A later turn or an end marker follows, so the reply is final.
        before: What was said right before it, where the turn before it does not say it.
    """

    key: str
    ordinal: int
    users: list[Said]
    assistant: Said | None = None
    ended: bool = False
    before: str = ""


@dataclass(slots=True)
class Session:
    """One conversation file of a source.

    Attributes:
        host: The source's key.
        session_id: The host's session id (the plugins send ``<host>:<session_id>``).
        path: The file.
        project: The project folder the session ran in, when the host records it.
        modified_ms: The file's modification time.
        turns: The session's turns, in order.
        title: What the conversation is called in a list, where the source says it.
    """

    host: str
    session_id: str
    path: Path
    project: str | None
    modified_ms: int
    turns: list[Turn] = field(default_factory=list[Turn])
    title: str | None = None


class ImportRefused(Exception):
    """An import action that is not taken. The import's own routes answer it
    (`quotemem.agent.import_routes`); it never reaches the memory routes.

    Attributes:
        code: ``import_busy``, ``import_expired``, ``import_not_found``, ``import_state``,
            ``user_deleting``, ``disk_full``, or for a chat file ``chat_too_large``,
            ``chat_unreadable``, ``chat_field``, ``chat_speaker``, ``chat_people`` or
            ``chat_nobody``.
        message: The same in words.
        details: What else the answer says.
    """

    def __init__(self, code: str, message: str, **details: object) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details


class Unreadable(Exception):
    """A file that cannot be read: ``reason`` is ``compressed``, ``too_large`` or ``unreadable``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def sha16(value: object) -> str:
    """The first 16 hex digits of the SHA-256 of a value's compact JSON."""
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]


def text_of(content: object) -> str:
    """The text of a message content: a string, or the ``text`` blocks of a block list."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    texts = [cast(str, block["text"]) for block in cast(list[object], content)
             if isinstance(block, dict) and cast(dict[str, object], block).get("type") == "text"
             and isinstance(cast(dict[str, object], block).get("text"), str)]
    return "\n".join(texts).strip()


def time_of(value: object, *, now_ms: int | None = None) -> int | None:
    """A host's time of a record in epoch ms, or None when missing or not plausible (before
    2000, or more than a day ahead). A number below 1e11 is in seconds."""
    ms: float | None = None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        ms = float(value) * 1000 if value < 1e11 else float(value)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        ms = parsed.timestamp() * 1000
    if ms is None or ms != ms:
        return None
    limit = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) + _DAY_MS
    return int(ms) if _MS_2000 <= ms <= limit else None


# Cursor's <timestamp> ----------------------------------------------------------------------
_MONTHS: Final = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                  "dec")
_STAMP: Final = re.compile(
    r"([a-z]{3,9})\.?\s+(\d{1,2}),\s*(\d{4}),?\s+(\d{1,2}):(\d{2})\s*([ap]m)?\s*\(\s*"
    r"(?:utc|gmt)\s*(?:([+-])(\d{1,2})(?::?(\d{2}))?)?\s*\)", re.IGNORECASE)


def cursor_stamp_time(text: str, *, now_ms: int | None = None) -> int | None:
    """The time of a Cursor ``<timestamp>`` text ("Saturday, Nov 21, 2026, 11:00 AM (UTC+8)")
    in epoch ms, or None (``cursorStampTime``)."""
    match = _STAMP.search(text)
    if match is None:
        return None
    try:
        month = _MONTHS.index(match.group(1)[:3].lower())
    except ValueError:
        return None
    hour, minute = int(match.group(4)), int(match.group(5))
    half = (match.group(6) or "").lower()
    if hour > 23 or minute > 59 or (half and not 1 <= hour <= 12):
        return None
    if half == "pm" and hour < 12:
        hour += 12
    if half == "am" and hour == 12:
        hour = 0
    offset = 0
    if match.group(7):
        offset = (-1 if match.group(7) == "-" else 1) * (
            int(match.group(8)) * 60 + int(match.group(9) or 0))
    try:
        utc = datetime(int(match.group(3)), month + 1, int(match.group(2)), hour, minute,
                       tzinfo=UTC)
    except ValueError:
        return None
    return time_of(int(utc.timestamp() * 1000) - offset * 60_000, now_ms=now_ms)


def _cursor_user(text: str, *, now_ms: int | None) -> Said | None:
    start, end = text.find("<user_query>"), text.rfind("</user_query>")
    if start < 0 or end < start + len("<user_query>"):
        return None
    words = text[start + len("<user_query>"):end].strip()
    if not words:
        return None
    opened = text.find("<timestamp>")
    closed = text.find("</timestamp>", opened)
    stamp = text[opened + len("<timestamp>"):closed] if 0 <= opened < closed else None
    if stamp is not None and "<" in stamp:
        stamp = None
    return Said(words, cursor_stamp_time(stamp, now_ms=now_ms) if stamp is not None else None)


def _object(value: object) -> dict[str, object] | None:
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _message_content(record: Mapping[str, object]) -> object:
    message = _object(record.get("message"))
    return None if message is None else message.get("content")


def _is_user_message(record: Mapping[str, object]) -> bool:
    """A Claude Code user record holding words the user typed (``isUserMessage``)."""
    if record.get("type") != "user" or record.get("isSidechain") or record.get("isMeta") \
            or record.get("isCompactSummary"):
        return False
    return text_of(_message_content(record)) != ""


def turns_from_records(records: Iterable[object], *, now_ms: int | None = None) -> list[Turn]:
    """The user turns of Claude Code's or Cursor's lines, decoded (``turnsFromRecords``)."""
    turns: list[Turn] = []
    for raw in records:
        record = _object(raw)
        if record is None or record.get("isSidechain"):
            continue
        if record.get("role") == "user":
            said = _cursor_user(text_of(_message_content(record)), now_ms=now_ms)
            if said is None:
                continue
            if turns:
                turns[-1].ended = True
            ordinal = len(turns)
            turns.append(Turn(f"{ordinal}:{sha16(said.text)}", ordinal, [said]))
        elif _is_user_message(record):
            if turns:
                turns[-1].ended = True
            ordinal = len(turns)
            uuid = record.get("uuid")
            key = uuid if isinstance(uuid, str) and uuid else f"n{ordinal}"
            turns.append(Turn(key, ordinal, [Said(text_of(_message_content(record)),
                                                  time_of(record.get("timestamp"),
                                                          now_ms=now_ms))]))
        elif (record.get("role") == "assistant" or record.get("type") == "assistant") and turns:
            text = text_of(_message_content(record))
            if text:
                turns[-1].assistant = Said(text, time_of(record.get("timestamp"), now_ms=now_ms))
        elif record.get("type") == "turn_ended" and turns:
            turns[-1].ended = True
    return turns


def _decoded(lines: Iterable[str | bytes]) -> Iterator[object]:
    for line in lines:
        if len(line) > MAX_LINE_BYTES:
            continue
        try:
            yield json.loads(line)
        except ValueError:
            continue


# Codex ---------------------------------------------------------------------------------------
def _codex_text(content: object) -> str:
    """The text of a Codex item content: ``text`` / ``Text`` / ``input_text`` /
    ``output_text`` parts, or a string."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    texts: list[str] = []
    for entry in cast(list[object], content):
        part = _object(entry)
        if part is not None and str(part.get("type", "")).lower() in {
                "text", "input_text", "output_text"} and isinstance(part.get("text"), str):
            texts.append(cast(str, part["text"]))
    return "\n".join(texts).strip()


@dataclass(slots=True)
class _CodexReply:
    text: str
    time_ms: int | None
    final: bool


def codex_turns(records: Iterable[object], *, now_ms: int | None = None,
                ) -> tuple[dict[str, object], list[Turn]]:
    """The ``session_meta`` payload and the user turns of a Codex rollout's records."""
    meta: dict[str, object] = {}
    turns: list[Turn] = []
    by_key: dict[str, Turn] = {}
    replies: dict[int, _CodexReply] = {}
    current: str | None = None

    def turn_for(key: str | None) -> Turn | None:
        if key is not None and key in by_key:
            return by_key[key]
        return turns[-1] if turns else None

    def user(key: str | None, text: str, at: int | None) -> None:
        if not text:
            return
        last = turns[-1] if turns else None
        if last is not None and key is not None and last.key == key:
            if not any(said.text == text for said in last.users):
                last.users.append(Said(text, at))
            return
        if last is not None:
            last.ended = True
        ordinal = len(turns)
        turn = Turn(key or f"n{ordinal}", ordinal, [Said(text, at)])
        turns.append(turn)
        by_key[turn.key] = turn

    def reply(key: str | None, text: str, at: int | None, final: bool) -> None:
        turn = turn_for(key)
        if turn is None or not text:
            return
        known = replies.get(turn.ordinal)
        if known is None or final or not known.final:
            replies[turn.ordinal] = _CodexReply(text, at, final)

    for raw in records:
        record = _object(raw)
        if record is None:
            continue
        kind = record.get("type")
        payload = _object(record.get("payload")) or {}
        at = time_of(record.get("timestamp"), now_ms=now_ms)
        if kind == "session_meta":
            meta = payload
            continue
        if kind == "turn_context":
            turn_id = payload.get("turn_id")
            current = turn_id if isinstance(turn_id, str) and turn_id else current
            continue
        if kind != "event_msg":
            continue
        event = payload.get("type")
        turn_id = payload.get("turn_id")
        key = turn_id if isinstance(turn_id, str) and turn_id else current
        if event == "task_started":
            current = key
        elif event == "item_completed":
            item = _object(payload.get("item")) or {}
            done = time_of(payload.get("completed_at_ms"), now_ms=now_ms) or at
            if item.get("type") == "UserMessage":
                user(key, _codex_text(item.get("content")), done)
            elif item.get("type") == "AgentMessage":
                reply(key, _codex_text(item.get("content")), done,
                      item.get("phase") == "final_answer")
        elif event == "user_message" and isinstance(payload.get("message"), str):
            user(key, cast(str, payload["message"]).strip(), at)
        elif event == "agent_message" and isinstance(payload.get("message"), str):
            reply(key, cast(str, payload["message"]).strip(), at, False)
        elif event == "task_complete":
            turn = turn_for(key)
            last = payload.get("last_agent_message")
            if turn is not None:
                if isinstance(last, str) and last.strip():
                    reply(turn.key, last.strip(), at, True)
                turn.ended = True
    for turn in turns:
        found = replies.get(turn.ordinal)
        if found is not None:
            turn.assistant = Said(found.text, found.time_ms)
    return meta, turns


def _subagent(meta: Mapping[str, object]) -> bool:
    """Whether a Codex session was run by another agent (a subagent's thread)."""
    source = meta.get("source")
    if isinstance(source, dict):
        return "subagent" in cast(dict[str, object], source)
    return isinstance(source, str) and "subagent" in source.lower()


def _codex_id(path: Path) -> str:
    """A rollout's session id from its file name: its last 36 characters before the
    extension (a UUID), else the whole stem."""
    stem = path.name.split(".")[0]
    return stem[-36:] if len(stem) > 36 and stem[-37] == "-" else stem


# Sources -------------------------------------------------------------------------------------
type Conversation = tuple[str, str | None, list[Turn]]
"""What a file holds: its session id, the project folder when the source records one, and its
turns."""
type Reader = Callable[[Iterator[object], Path, int | None], Conversation | None]
"""Reads a file's decoded records, its path and the present time (epoch ms; None: the clock's);
None for a conversation that is not the user's."""


@dataclass(frozen=True, slots=True)
class Folder:
    """Where a tool keeps its conversations.

    Attributes:
        home: The folder the tool keeps its files in, below the user's home folder.
        variable: The tool's own environment variable that names another one, if it has one.
        below: Where the conversations are in it.
        patterns: The conversation files below that.
        read: The reader of one file.
    """

    home: str
    variable: str | None
    below: str
    patterns: tuple[str, ...]
    read: Reader

    def root(self, environment: Mapping[str, str], home: Path | None = None) -> Path:
        """The folder the conversations are in."""
        named = environment.get(self.variable) if self.variable else None
        return (Path(named).expanduser() if named else (home or Path.home()) / self.home
                ) / self.below


@dataclass(frozen=True, slots=True)
class Source:
    """One kind of past conversations.

    Attributes:
        key: Its name in requests, in the job file and in the turn ledger.
        title: Its name for people.
        folder: Where the conversations are; None for files that a person hands over.
        session_prefix: What the session ids of its Adds begin with.
        client: The name its Adds are sent under (``x-quotemem-client``).
        live: A plugin saves the turns of new conversations, so the turns said after its first
            Add for a user are the plugin's there.
        own_ids: A turn's id and its time are the same in every file that holds the turn.
        named_turns: A turn's id is made from the turn itself (16 hex digits). The request id
            of an Add names those of its turns, so a store without the notes of the import
            still tells which turns it holds.
        commands: The user's turns can be commands to the tool and acknowledgements of its
            work, which are left out.
    """

    key: str
    title: str
    folder: Folder | None
    session_prefix: str
    client: str
    live: bool = False
    own_ids: bool = False
    named_turns: bool = False
    commands: bool = False


def _claude_code(records: Iterator[object], path: Path, now_ms: int | None) -> Conversation:
    folders: list[str] = []

    def noted() -> Iterator[object]:
        for raw in records:
            record = _object(raw)
            if not folders and record is not None and isinstance(record.get("cwd"), str):
                folders.append(cast(str, record["cwd"]))
            yield raw

    turns = turns_from_records(noted(), now_ms=now_ms)
    return path.stem, folders[0] if folders else path.parent.name, turns


def _codex(records: Iterator[object], path: Path, now_ms: int | None) -> Conversation | None:
    meta, turns = codex_turns(records, now_ms=now_ms)
    if _subagent(meta):
        return None
    session, cwd = meta.get("id") or meta.get("session_id"), meta.get("cwd")
    return (session if isinstance(session, str) and session else _codex_id(path),
            cwd if isinstance(cwd, str) else None, turns)


def _cursor(records: Iterator[object], path: Path, now_ms: int | None) -> Conversation:
    return (path.parent.name, path.parent.parent.parent.name,
            turns_from_records(records, now_ms=now_ms))


def _tool(key: str, title: str, folder: Folder, *, own_ids: bool = False) -> Source:
    """A tool with a plugin: its sessions are named as that plugin names them."""
    return Source(key, title, folder, session_prefix=f"{key}:", client=f"import:{key}",
                  live=True, own_ids=own_ids, commands=True)


CHAT_FILE: Final = Source("chat-file", "Chat file", None, session_prefix=f"{AI_CHAT_HOST}:",
                          client="import:chat-file", own_ids=True, named_turns=True)
"""The chat files of any program. All of them share one key, so that a program which is only
recognized later, or a file with another name, brings nothing twice."""
SOURCES: Final[Mapping[str, Source]] = {source.key: source for source in (
    _tool("claude-code", "Claude Code", Folder(
        ".claude", "CLAUDE_CONFIG_DIR", "projects", ("*/*.jsonl",), _claude_code), own_ids=True),
    _tool("codex", "Codex", Folder(
        ".codex", "CODEX_HOME", "sessions",
        ("*/*/*/rollout-*.jsonl", "*/*/*/rollout-*.jsonl.zst"), _codex)),
    _tool("cursor", "Cursor", Folder(
        ".cursor", None, "projects", ("*/agent-transcripts/*/*.jsonl",), _cursor)),
    CHAT_FILE,
)}
"""The sources whose past conversations can be imported, by key."""


def source_of(key: object) -> Source:
    """The source a request names. Any other name is refused (``invalid_request``)."""
    if not isinstance(key, str) or key not in SOURCES:
        raise QuoteMemError("invalid_request", f"host is one of {', '.join(SOURCES)}")
    return SOURCES[key]


# Files ---------------------------------------------------------------------------------------
def _regular(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def _folder(host: str) -> Folder:
    folder = SOURCES[host].folder
    assert folder is not None, "only a tool keeps its conversations in a folder"
    return folder


def session_files(host: str, root: Path) -> Iterator[tuple[Path, int]]:
    """Each session file of a tool under ``root`` with its modification time (epoch ms):
    regular files only, never through a link."""
    if not root.is_dir():
        return
    for pattern in _folder(host).patterns:
        for path in sorted(root.glob(pattern)):
            info = _regular(path)
            if info is not None and within(path, root):
                yield path, int(info.st_mtime * 1000)


def within(path: Path, root: Path) -> bool:
    """Whether ``path`` is under ``root`` with no link on the way (a linked folder is not
    followed)."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    step = root
    for part in relative.parts[:-1]:
        step = step / part
        if step.is_symlink():
            return False
    return True


def _decompressor() -> Callable[[IO[bytes]], IO[bytes]] | None:
    """A zstd stream reader: ``compression.zstd`` (Python 3.14) or ``zstandard``; else None."""
    try:
        module: Any = importlib.import_module("compression.zstd")
        return lambda stream: cast(IO[bytes], module.ZstdFile(stream))
    except ImportError:
        pass
    try:
        module = importlib.import_module("zstandard")
        return lambda stream: cast(IO[bytes], module.ZstdDecompressor().stream_reader(stream))
    except ImportError:
        return None


def _lines(path: Path) -> Iterator[bytes]:
    """The lines of a file, decompressed for ``.zst``; a line over the limit is skipped."""
    info = _regular(path)
    if info is None:
        raise Unreadable("unreadable")
    if info.st_size > MAX_FILE_BYTES:
        raise Unreadable("too_large")
    opener = None
    if path.name.endswith(".zst"):
        opener = _decompressor()
        if opener is None:
            raise Unreadable("compressed")
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(path, flags)
    except OSError:
        raise Unreadable("unreadable") from None
    with os.fdopen(descriptor, "rb") as raw:
        if not stat.S_ISREG(os.fstat(raw.fileno()).st_mode):
            raise Unreadable("unreadable")
        stream: IO[bytes] = raw if opener is None else opener(raw)
        reader = io.BufferedReader(cast(Any, stream), buffer_size=1 << 20) \
            if opener is not None else stream
        while True:
            line = reader.readline(MAX_LINE_BYTES + 1)
            if not line:
                return
            if len(line) > MAX_LINE_BYTES:
                # Skip the rest of the long line.
                while line and not line.endswith(b"\n"):
                    line = reader.readline(MAX_LINE_BYTES + 1)
                continue
            yield line


def read_session(host: str, path: Path, modified_ms: int, *,
                 now_ms: int | None = None) -> Session | None:
    """One session file of a tool; None for a session that is not the user's (a subagent's).

    Raises:
        Unreadable: When the file cannot be read.
    """
    try:
        # The records are read as a stream: only the turns' own words are kept.
        found = _folder(host).read(_decoded(_lines(path)), path, now_ms)
    except Unreadable:
        raise
    except Exception:  # noqa: BLE001 - an unreadable file or a damaged compressed stream
        raise Unreadable("unreadable") from None
    if found is None:
        return None
    session_id, project, turns = found
    return Session(host, session_id, path, project, modified_ms, turns)
