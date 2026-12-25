"""The assistant's read-only SQL: one question's projection of readable memories.

The guard stack is adapted, with permission, from an earlier read-only SQL path by the same
author: one SELECT or WITH statement, ``query_only``, an authorizer allow-list, a
progress-handler deadline and SQLite limits.

`Projection` holds, in a private in-memory SQLite database, only what the console's listing
shows for one user at one forget mark (``/memory/graph`` and the saving tool of
``/memory/list``): memories, their quotes as delivered (withheld bytes are never readable
there), their subjects and names, and their replacement links. No system table, tombstone,
message text, digest, vector or id of a hidden memory goes in. The projection is built once
per question, after the reads it holds, and closed with the question.

`Projection.query` runs one statement under the guard:

- exactly one ``SELECT`` or ``WITH`` statement (comments allowed), at most `MAX_SQL_CHARS`;
- ``PRAGMA query_only = ON`` and an authorizer allowing only SELECT, READ, FUNCTION and
  RECURSIVE, denying ``load_extension``, ``readfile``, ``writefile``, ``edit`` and the
  ``pragma_*`` tables: so no write, ATTACH, PRAGMA, DDL, transaction or extension;
- a wall-clock limit of `WALL_SECONDS` (a progress handler), and SQLite's own length and
  column limits;
- at most `MAX_ROWS` rows and `MAX_COLUMNS` columns delivered, each cell at most
  `MAX_CELL_CHARS` characters; the answer says when rows were cut.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, cast

from quotemem.agent.cut_values import clip

MAX_SQL_CHARS: Final = 4_000
MAX_ROWS: Final = 100
MAX_COLUMNS: Final = 32
MAX_CELL_CHARS: Final = 500
MAX_LENGTH: Final = 200_000
"""SQLite's limit on one string or blob built while a statement runs."""
WALL_SECONDS: Final = 2.0
PROGRESS_OPS: Final = 2_000
"""Virtual machine steps between deadline checks."""
_READONLY_ACTIONS: Final = frozenset({
    sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
})
_UNSAFE_FUNCTIONS: Final = frozenset({"load_extension", "readfile", "writefile", "edit",
                                      "fts3_tokenizer"})
_LEADING_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.S)
_FIRST_WORD = re.compile(r"[A-Za-z]+")

SCHEMA: Final = """\
CREATE TABLE memories (
  id TEXT PRIMARY KEY, statement TEXT NOT NULL, status TEXT NOT NULL, kind TEXT NOT NULL,
  said_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status_since TEXT,
  saved_by TEXT, replaced_by TEXT, relation TEXT);
CREATE TABLE quotes (
  memory_id TEXT NOT NULL, position INTEGER NOT NULL, message INTEGER, role TEXT,
  speaker TEXT, said_at TEXT, text TEXT NOT NULL);
CREATE TABLE subjects (id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT);
CREATE TABLE subject_names (subject_id TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE memory_subjects (memory_id TEXT NOT NULL, subject_id TEXT NOT NULL,
  role TEXT NOT NULL);
CREATE TABLE links (from_id TEXT NOT NULL, to_id TEXT NOT NULL, type TEXT NOT NULL,
  relation TEXT);
"""
DESCRIPTION: Final = """\
Tables (times are text 'YYYY-MM-DD HH:MM:SS' on the owner's clock; use date(), strftime()):
- memories(id, statement, status ['current'|'past'|'possibly_outdated'], kind ['state'|'event'],
  said_at [when the user said it], created_at [when saved], updated_at, status_since,
  saved_by [the tool that saved it], replaced_by [id of the memory replacing it],
  relation [of its own replacement link: 'update'|'correct'|'retract'])
- quotes(memory_id, position, message [index of the quoted message within the memory], role,
  speaker, said_at, text [the user's words; '[withheld]' where forgotten])
- subjects(id, type, name)   -- 'user' is the user
- subject_names(subject_id, name, kind ['name'|'alias'|'former'|'descriptive'])
- memory_subjects(memory_id, subject_id, role ['about'|'anchor'])
- links(from_id, to_id, type ['supersedes'], relation)  -- from_id replaces to_id
"""


def _time(ms: object, offset: int) -> str | None:
    """An epoch-millisecond time on the clock ``offset`` minutes from UTC."""
    if not isinstance(ms, int) or isinstance(ms, bool):
        return None
    try:
        return datetime.fromtimestamp(ms / 1000 + offset * 60, UTC).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return None


def said_ms(row: Mapping[str, object]) -> object:
    """When a listed memory was said, None when nobody knows. The listing then gives the time
    the memory was recorded, to put it in an order (`memory_graph.ToldBasis`)."""
    return None if row.get("told_basis") == "recorded" else row.get("told_at_ms")


def _strs(value: object) -> list[str]:
    listed = cast(list[object], value) if isinstance(value, list) else []
    return [item for item in listed if isinstance(item, str)]


def _dicts(value: object) -> list[dict[str, object]]:
    listed = cast(list[object], value) if isinstance(value, list) else []
    return [cast(dict[str, object], item) for item in listed if isinstance(item, dict)]


def single_select(sql: str) -> str:
    """The statement when it starts with SELECT or WITH after comments and has no second
    statement after a semicolon; else ValueError. SQLite and the authorizer check it again."""
    text = sql.strip().rstrip(";").strip()
    if not text or len(text) > MAX_SQL_CHARS:
        raise ValueError(f"The query is one statement of 1 to {MAX_SQL_CHARS} characters")
    lead = _LEADING_COMMENTS.match(text)
    body = text[lead.end() if lead else 0:]
    word = _FIRST_WORD.match(body)
    if word is None or word.group(0).upper() not in ("SELECT", "WITH"):
        raise ValueError("Only one SELECT or WITH statement is allowed")
    if not sqlite3.complete_statement(text + ";") or _has_second(text):
        raise ValueError("Only one SELECT or WITH statement is allowed")
    return text


def _has_second(text: str) -> bool:
    """Whether a semicolon outside strings, identifiers and comments separates statements."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`[":
            close = "]" if c == "[" else c
            i += 1
            while i < n and text[i] != close:
                i += 1
            i += 1
        elif text.startswith("--", i):
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif c == ";":
            return text[i + 1:].strip() != ""
        else:
            i += 1
    return False


def _authorizer(action: int, arg1: str | None, arg2: str | None, _db: str | None,
                _source: str | None) -> int:
    """Allow only query actions; refuse unsafe functions (SQLite names a function in arg2)."""
    if action not in _READONLY_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and (arg1 or "").lower().startswith("pragma_"):
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or arg1 or "").lower() in _UNSAFE_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


@dataclass(frozen=True)
class Listed:
    """What a projection is built from: the listing's memories and entities, and each
    memory's saving tool."""

    memories: Mapping[str, Mapping[str, object]]
    entities: Sequence[Mapping[str, object]]
    sources: Mapping[str, str]


class Projection:
    """One question's private in-memory database of readable memories (`SCHEMA`)."""

    def __init__(self, listed: Listed, utc_offset_minutes: int = 0) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self._db.executescript(SCHEMA)
        self._fill(listed, utc_offset_minutes)
        self._db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_LENGTH)
        self._db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_CHARS)
        self._db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, MAX_COLUMNS)
        self._db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        self._db.execute("PRAGMA query_only = ON")
        self._db.set_authorizer(_authorizer)

    def _fill(self, listed: Listed, offset: int) -> None:
        memories = listed.memories
        rows: list[tuple[object, ...]] = []
        quotes: list[tuple[object, ...]] = []
        about: list[tuple[object, ...]] = []
        links: list[tuple[object, ...]] = []
        for memory_id, row in memories.items():
            successor = row.get("superseded_by")
            rows.append((
                memory_id, str(row.get("statement", "")), str(row.get("status", "")),
                str(row.get("kind", "")), _time(said_ms(row), offset),
                _time(row.get("created_at_ms"), offset) or "",
                _time(row.get("updated_at_ms"), offset) or "",
                _time(row.get("status_since_ms"), offset),
                listed.sources.get(memory_id), successor if successor in memories else None,
                row.get("relation") if isinstance(row.get("relation"), str) else None))
            for position, quote in enumerate(_dicts(row.get("quotes"))):
                quotes.append((memory_id, position, quote.get("message"), quote.get("role"),
                               quote.get("speaker"), _time(quote.get("said_at_ms"), offset),
                               str(quote.get("text", ""))))
            anchor = row.get("entity_id")
            if isinstance(anchor, str):
                about.append((memory_id, anchor, "anchor"))
            about.extend((memory_id, entity, "about") for entity in _strs(
                row.get("about_entity_ids")) if entity != anchor)
            links.extend((memory_id, target, "supersedes", row.get("relation"))
                         for target in _strs(row.get("supersedes")) if target in memories)
        subjects: list[tuple[object, ...]] = []
        names: list[tuple[object, ...]] = []
        for entity in listed.entities:
            identity = entity.get("entity_id")
            if not isinstance(identity, str):
                continue
            listed_names = [(str(name.get("name")), str(name.get("kind")))
                            for name in _dicts(entity.get("names"))
                            if isinstance(name.get("name"), str)]
            preferred = [name for name, kind in listed_names if kind == "name"] or [
                name for name, _ in listed_names]
            subjects.append((identity, str(entity.get("entity_type", "other")),
                             preferred[0] if preferred else (
                                 "the user" if identity == "user" else None)))
            names.extend((identity, name, kind) for name, kind in listed_names)
        insert = self._db.executemany
        insert("INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        insert("INSERT INTO quotes VALUES (?,?,?,?,?,?,?)", quotes)
        insert("INSERT OR IGNORE INTO subjects VALUES (?,?,?)", subjects)
        insert("INSERT INTO subject_names VALUES (?,?,?)", names)
        insert("INSERT INTO memory_subjects VALUES (?,?,?)", about)
        insert("INSERT INTO links VALUES (?,?,?,?)", links)

    def query(self, sql: object) -> dict[str, object]:
        """Run one guarded statement; a refusal or failure is a result, never an exception."""
        if not isinstance(sql, str):
            return {"error": "invalid_arguments", "note": "sql is one SELECT statement"}
        try:
            statement = single_select(sql)
        except ValueError as error:
            return {"error": "query_refused", "note": str(error)}
        with self._lock:
            deadline = time.monotonic() + WALL_SECONDS
            fired = [False]

            def check() -> int:
                if time.monotonic() >= deadline:
                    fired[0] = True
                    return 1
                return 0

            self._db.set_progress_handler(check, PROGRESS_OPS)
            try:
                cursor = self._db.execute(statement)
                columns = [str(column[0]) for column in cursor.description or ()]
                fetched = cursor.fetchmany(MAX_ROWS + 1)
            except sqlite3.DatabaseError as error:
                if fired[0]:
                    return {"error": "query_timeout",
                            "note": f"The query ran over {WALL_SECONDS:g} s; simplify it."}
                return {"error": "query_failed", "note": _sqlite_message(error)}
            except (sqlite3.Warning, sqlite3.ProgrammingError, ValueError) as error:
                return {"error": "query_refused", "note": _sqlite_message(error)}
            finally:
                self._db.set_progress_handler(None, 0)
        rows = [[_cell(value) for value in row] for row in fetched[:MAX_ROWS]]
        result: dict[str, object] = {"columns": columns, "rows": rows,
                                     "returned": len(rows)}
        if len(fetched) > MAX_ROWS:
            result["truncated"] = True
            result["note"] = (f"More than {MAX_ROWS} rows matched and only {MAX_ROWS} are "
                              "returned; use COUNT(*) for a total.")
        return result

    def close(self) -> None:
        """Drop the projection."""
        with self._lock:
            self._db.close()


def _cell(value: object) -> object:
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, str) and len(value) > MAX_CELL_CHARS:
        return clip(value, end=MAX_CELL_CHARS) + " [...]"
    return value


def _sqlite_message(error: BaseException) -> str:
    text = str(error)
    if "not authorized" in text or "prohibited" in text:
        return "Only reading the memory tables is allowed."
    return clip(text, end=300)
