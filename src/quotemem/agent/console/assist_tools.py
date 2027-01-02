"""The assistant's tools: the tool set of an earlier dashboard assistant by the same author,
adapted with permission by name and shape, each backed by a forget-respecting read the console
already serves (none reads storage itself).

- ``list_stores``: ``/memory/system/tables``, each store's count; only counts for the stores
  that may not show rows, and one total for tombstones;
- ``describe_store``: the same answer's schema, how each column may be shown (as
  stored, masked, as counts only or never);
- ``sample_rows``: ``/memory/system/rows``, a few rows of a browsable store, safe columns only;
- ``column_stats``: ``/memory/system/stats``;
- ``query``: read-only SQL over the question's projection of readable memories (`assist_sql`);
- ``explain``: ``/memory/provenance`` (Why), without evidence ids or byte offsets;
- ``search``: ``/memory/search``, the agent path; message hits carry no source id;
- ``memory``, ``related``, ``around``, ``same_day``: ``/memory/graph`` and ``/memory/list``;
  ``same_day`` gives the other memories said on one memory's calendar day in the owner's
  time zone (the page's UTC offset; UTC without one): those the user shares with its other
  subjects first, then those only about them; like every listing read it counts and names
  only listed memories;
- ``counts``: the same reads, plus each store's total from ``/memory/system/tables`` (counts
  only; tombstones as one total);
- ``history``: ``/memory/history``; a redacted version stays redacted.

Every read names the session's user; no tool takes a user. A memory id the listing does not
show is answered as unknown, never as forgotten, and is never named in a result: rows of the
system stores that name one are left out. A system read refused while a forget runs or the
store changes is a result the model reads (try again), never the question's failure.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Protocol, cast

from quotemem.agent.console.assist_sql import DESCRIPTION, Listed, Projection, said_ms
from quotemem.agent.cut_values import clip
from quotemem.core.storage_faults import STORAGE_CODES

MAX_ROWS: Final = 20
MAX_RESULT_CHARS: Final = 6_000
TEXT_CHARS: Final = (600, 300, 150, 75)
"""What a text of a result that is too long is cut to: the first that lets it fit."""
MAX_LIST_PAGES: Final = 10
MAX_GRAPH_PAGES: Final = 8
"""Graph pages a question reads at most (each up to 5,000 memories or 8 MiB)."""
SYSTEM_TABLES: Final = "/memory/system/tables"
SYSTEM_ROWS: Final = "/memory/system/rows"
SYSTEM_STATS: Final = "/memory/system/stats"
MEMORY_ID_PATTERN: Final = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")
"""A memory id (a ULID) in text."""
_DIGEST = re.compile(r"\b[0-9a-f]{40,64}\b")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
COUNT_BY: Final = ("status", "kind", "subject", "source", "month")
_FILTERS: Final = frozenset({"status", "kind", "source", "subject", "since", "until"})
_MEMORY_FIELDS: Final = ("memory_id", "from_id", "to_id")
"""Row fields of the system stores that may name a memory."""
_ID: Final[dict[str, object]] = {"type": "string", "description": "A memory id"}


def _object(required: Sequence[str], properties: Mapping[str, object]) -> dict[str, object]:
    return {"type": "object", "additionalProperties": False, "required": list(required),
            "properties": dict(properties)}


def _tool(name: str, description: str, parameters: dict[str, object]) -> dict[str, object]:
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": parameters}}


_STORE: Final[dict[str, object]] = {"type": "string",
                                   "description": "A store name from list_stores"}
TOOLS: Final[list[dict[str, object]]] = [
    _tool("search", "Semantic search over this user's memories and messages. Memory hits give "
          "id, statement, status and a quote; message hits give role, date and text, with "
          "'[withheld]' where the user forgot something.", _object(["query"], {
              "query": {"type": "string"},
              "k": {"type": "integer", "minimum": 1, "maximum": 10}})),
    _tool("memory", "One memory by id: statement, status, kind, dates, quotes, subjects (id, "
          "name, type), what it replaces or what replaces it, and the tool that saved it.",
          _object(["id"], {"id": _ID})),
    _tool("explain", "Why a memory is kept: the change that made it, the review's outcome and "
          "reason, related memories the review named, and its quotes.",
          _object(["id"], {"id": _ID})),
    _tool("related", "Memories related to one memory: what it replaces or what replaces it, "
          "contradictions, memories about the same subjects or from the same message, and the "
          "closest search hits for its statement.", _object(["id"], {"id": _ID})),
    _tool("history", "The versions of one memory, oldest first.", _object(["id"], {"id": _ID})),
    _tool("around", "Memories involving all of the given subjects that the user said within a "
          "date window (inclusive, dates in the owner's time zone), oldest first.",
          _object(["subject_ids"], {
              "subject_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                              "description": "Subject ids (or names) from memory or context"},
              "from": {"type": "string", "description": "YYYY-MM-DD"},
              "to": {"type": "string", "description": "YYYY-MM-DD"}})),
    _tool("same_day", "The other memories the user said on the same calendar day as one "
          "memory, in the owner's time zone. 'together' are those involving the user and "
          "any of the memory's other subjects (or the given ones): what the user did with "
          "them; 'about_them' mention them without the user (things said about them); "
          "'else' are the other memories that day. Oldest first.",
          _object(["id"], {
              "id": _ID,
              "subject_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                              "description": "Subject ids (or names); default: the memory's "
                                             "other subjects"}})),
    _tool("counts", "Count this user's memories grouped by status, kind, subject, source (the "
          "tool that saved them) or month saved, with optional filters. Always gives how many "
          "memories were forgotten, and each store's total.", _object(["by"], {
              "by": {"type": "string", "enum": list(COUNT_BY)},
              "filter": _object([], {
                  "status": {"type": "string"}, "kind": {"type": "string"},
                  "source": {"type": "string"}, "subject": {"type": "string"},
                  "since": {"type": "string", "description": "YYYY-MM-DD"},
                  "until": {"type": "string", "description": "YYYY-MM-DD"}})})),
    _tool("query", "Read-only SQLite over this user's readable memories (one SELECT or WITH "
          "statement, at most 100 rows). " + DESCRIPTION, _object(["sql"], {
              "sql": {"type": "string"}})),
    _tool("list_stores", "The service's stores for this user with their counts: memories, "
          "original text, quotes, links, subjects, names, versions, and the pipeline's "
          "working stores, which give counts only. Tombstones give one total.", _object([], {})),
    _tool("describe_store", "One store's columns and each one's treatment: shown as stored, "
          "masked (only through the forget rules), counts only, or never shown.",
          _object(["store"], {"store": _STORE})),
    _tool("sample_rows", "A few rows of a browsable store (quotes, links, subjects, names, "
          "versions, memories), safe columns only.", _object(["store"], {
              "store": _STORE,
              "filter": {"type": "object", "description": "Equality on fields shown as stored"},
              "q": {"type": "string", "description": "Text search over masked text"},
              "limit": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS}})),
    _tool("column_stats", "One column's statistics in a store: counts per value, a time range "
          "and months, percentiles, or text lengths.", _object(["store", "field"], {
              "store": _STORE, "field": {"type": "string"},
              "filter": {"type": "object"}, "q": {"type": "string"}})),
]
"""The tools the model may call; none writes, none takes a user."""
_ARGS: Final[Mapping[str, frozenset[str]]] = {
    str(cast(dict[str, object], tool["function"])["name"]): frozenset(cast(
        dict[str, object], cast(dict[str, object], cast(dict[str, object], tool["function"])[
            "parameters"])["properties"])) for tool in TOOLS}
NAMES: Final = frozenset(_ARGS)
_FROM_LISTING: Final = frozenset({"memory", "explain", "related", "history", "around",
                                  "same_day", "counts", "query", "search", "sample_rows",
                                  "column_stats"})
"""Tools whose results are built from, or filtered by, the question's listing."""


class Reads(Protocol):
    """One forget-respecting read through the gateway, as the console: the route, the body →
    the status and the decoded answer (None when it was not JSON)."""

    def __call__(self, route: str, body: Mapping[str, object]
                 ) -> Awaitable[tuple[int, object]]:
        """Run the read."""
        ...


class ReadFailure(Exception):
    """A read the question cannot go on without: its code, message and HTTP status."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def data(document: object) -> dict[str, object]:
    """A public answer's ``data`` object, or the answer itself."""
    values = cast(dict[str, object], document) if isinstance(document, dict) else {}
    inner = values.get("data")
    return cast(dict[str, object], inner) if isinstance(inner, dict) else values


def items(value: object) -> list[dict[str, object]]:
    """The objects of a list."""
    return [cast(dict[str, object], item) for item in cast(list[object], value)
            if isinstance(item, dict)] if isinstance(value, list) else []


def strs(value: object) -> list[str]:
    """The strings of a list."""
    return [item for item in cast(list[object], value)
            if isinstance(item, str)] if isinstance(value, list) else []


def mentioned(row: Mapping[str, object]) -> list[str]:
    """Every subject a listed memory is about, its main subject first: the listing keeps the
    main one in ``entity_id`` and only the others in ``about_entity_ids``."""
    main = row.get("entity_id")
    return list(dict.fromkeys([*([main] if isinstance(main, str) and main else []),
                               *strs(row.get("about_entity_ids"))]))


def others_of(row: Mapping[str, object]) -> list[str]:
    """A listed memory's subjects other than the user, its main subject first."""
    return [entity for entity in mentioned(row) if entity != "user"]


def involves_user(row: Mapping[str, object]) -> bool:
    """Whether the user is one of a listed memory's subjects."""
    return "user" in mentioned(row)


@dataclass
class Graph:
    """One read of the user's listing: memories, subject names and types, the forgotten
    total, and the forget mark and the user's write sequence it was read at."""

    memories: dict[str, dict[str, object]]
    entities: list[dict[str, object]]
    names: dict[str, str]
    types: dict[str, str]
    forgotten: int
    truncated: bool
    mark: str | None
    scope_seq: int


_BLOCK = re.compile(r'<memory untrusted="true">\n([\s\S]*)\n</memory>')
_TAG = re.compile(r"&lt;(?=/?memory\b)", re.I)
_NOT_READ = "\nStatus: not_reviewed"
_QUOTE_LINE = re.compile(r'^- (.+?): "([\s\S]*)"$')
_MESSAGE = re.compile(r"^([a-z]+)(?:, ([^:\n]+))?: ([\s\S]*)\Z", re.M)


def parse_hit(hit: Mapping[str, object]) -> dict[str, object]:
    """A Search hit: a memory (statement, status, first quote) or a message (role, date, text,
    and how far the service trusts it), as the console's Memories page reads it.

    ``gateway.original_text`` has restored the characters of the text, all but the ``<`` of a
    ``memory`` tag inside it."""
    content = hit.get("content")
    text = content if isinstance(content, str) else ""
    if wrapped := _BLOCK.fullmatch(text):
        text = _TAG.sub("<", wrapped.group(1))
    if hit.get("kind") == "message":
        waits = text.endswith(_NOT_READ)
        # Above a message stand only the service's own lines to an agent.
        message = _MESSAGE.search(text.removesuffix(_NOT_READ))
        return {"kind": "text"} if message is None else {
            "kind": "message", "role": message.group(1), "when": message.group(2),
            "text": message.group(3), **({"status": "not_reviewed"} if waits else {}),
            **({"trust_tier": hit["trust_tier"]} if hit.get("trust_tier") else {})}
    lines = text.split("\n")
    for at, line in enumerate(lines):
        status = re.fullmatch(r"Status: (current|past|possibly_outdated)", line)
        if status and at > 0:
            quotes = [match for match in (_QUOTE_LINE.match(rest) for rest in lines[at + 1:])
                      if match]
            return {"kind": "memory", "statement": lines[at - 1], "status": status.group(1),
                    "quote": {"who": quotes[0].group(1), "text": quotes[0].group(2)}
                    if quotes else None}
    return {"kind": "text"}


def _quote(quote: Mapping[str, object], offset: int) -> dict[str, object]:
    said = quote.get("said_at_ms")
    return {"role": quote.get("role"), "speaker": quote.get("speaker"),
            "said": local(said, offset) if said is not None else quote.get("source_time"),
            "text": quote.get("text") if quote.get("text") is not None else quote.get("quote")}


LISTED_STATUSES: Final = frozenset({"current", "past", "possibly_outdated"})
"""The statuses a listed memory has; a row with any other (one awaiting review, say) is never
read as a memory of the day."""
SAME_DAY_ELSE: Final = 8
"""The user's other memories of the day ``same_day`` gives at most (the answer is brief)."""


def zone(offset: int) -> str:
    """A UTC offset in minutes as ``UTC+08:00`` (``UTC`` for 0)."""
    if not offset:
        return "UTC"
    sign = "+" if offset > 0 else "-"
    hours, minutes = divmod(abs(offset), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def local(ms: object, offset: int) -> str | None:
    """An epoch-millisecond time on the clock ``offset`` minutes from UTC, as
    ``YYYY-MM-DD HH:MM``; None for no time."""
    if not isinstance(ms, int) or isinstance(ms, bool):
        return None
    try:
        return datetime.fromtimestamp(ms / 1000 + offset * 60, UTC).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return None


def local_day(ms: object, offset: int) -> str:
    """The calendar day of an epoch-millisecond time on that clock; empty for no time."""
    stamp = local(ms, offset)
    return stamp[:10] if stamp else ""


_FIRST_INSTANT_MS: Final = 100_000_000_000
"""From here on (1973) a ``..._ms`` number is a time; below it, a duration."""


def _instant(text: str) -> int | None:
    """The epoch milliseconds of a text that is one time with its UTC offset, else None."""
    try:
        stamp = datetime.fromisoformat(text)
        return None if stamp.tzinfo is None else round(stamp.timestamp() * 1000)
    except (OverflowError, ValueError):
        return None


def on_clock(value: object, offset: int, key: str = "") -> object:
    """A tool result with every time on the owner's clock: a text that is nothing but a time with
    its UTC offset, as a route gives its own, and the epoch milliseconds of a ``..._ms`` field.
    The model never gets a UTC time, so it cannot give one for the owner's."""
    if isinstance(value, dict):
        return {name: on_clock(item, offset, name)
                for name, item in cast(dict[str, object], value).items()}
    if isinstance(value, list):
        return [on_clock(item, offset, key) for item in cast(list[object], value)]
    if isinstance(value, str):
        return local(_instant(value), offset) or value
    if key.endswith("_ms") and isinstance(value, int) and value >= _FIRST_INSTANT_MS:
        return local(value, offset) or value
    return value


@dataclass
class Session:
    """The reads of one question: the user is fixed here, never by the model."""

    user_id: str
    reads: Reads
    utc_offset_minutes: int = 0
    """The owner's UTC offset (the page's clock): the calendar days the tools read and give."""
    graph_read: Graph | None = None
    sources: dict[str, str] | None = None
    projection: Projection | None = None
    system_read: dict[str, object] | None = None
    shown: dict[str, dict[str, object]] = field(default_factory=lambda: {})
    """Every memory a tool listed in this question: id → statement and status."""

    async def read(self, route: str, body: Mapping[str, object]) -> tuple[int, object]:
        """One read; a service that is not ready fails the question."""
        status, document = await self.reads(route, body)
        if status in (500, 502) or (status == 503 and route not in (
                SYSTEM_TABLES, SYSTEM_ROWS, SYSTEM_STATS)):
            raise ReadFailure("service_unhealthy", "The memory service is not ready", 503)
        return status, document

    async def _graph_page(self, before_ms: int | None) -> dict[str, object]:
        body: dict[str, object] = {"schema_version": 1, "user_id": self.user_id}
        if before_ms is not None:
            body["before_ms"] = before_ms
        status, document = await self.read("/memory/graph", body)
        if status != 200 or not isinstance(document, dict):
            raise ReadFailure("memories_unreadable", "The memories could not be read", 502)
        return cast(dict[str, object], document)

    async def graph(self) -> Graph:
        """The user's listed memories and subjects, read once per question.

        One graph answer keeps only its newest memories (by said time) within its size
        bounds, so while it is cut the older ones are read page by page (``before_ms`` just
        past the oldest one read), at most `MAX_GRAPH_PAGES` pages, all at the same forget
        mark, until every listed memory (the answer's status counts) is read. ``truncated``
        says the listing is still incomplete after that.

        Raises:
            ReadFailure: The graph could not be read; ``memories_changed`` when a forget
                landed between two pages.
        """
        if self.graph_read is not None:
            return self.graph_read
        values = await self._graph_page(None)
        memories = {cast(str, row["memory_id"]): row for row in items(values.get("memories"))
                    if isinstance(row.get("memory_id"), str)}
        entities = items(values.get("entities"))
        counts = values.get("counts")
        listed_total = sum(
            number for number in cast(dict[str, object], counts).values()
            if isinstance(number, int) and not isinstance(number, bool)
        ) if isinstance(counts, dict) else 0
        cut = values.get("truncated") is True
        page = list(memories.values())
        for _ in range(MAX_GRAPH_PAGES - 1):
            told = [row.get("told_at_ms") for row in page]
            oldest = min((value for value in told if isinstance(value, int)
                          and not isinstance(value, bool)), default=None)
            if not cut or len(memories) >= listed_total or oldest is None:
                break
            older = await self._graph_page(oldest + 1)
            if older.get("forget_mark") != values.get("forget_mark"):
                raise ReadFailure("memories_changed",
                                  "Memories changed while answering; ask again", 409)
            page = [row for row in items(older.get("memories"))
                    if isinstance(row.get("memory_id"), str)
                    and row["memory_id"] not in memories]
            if not page:
                break
            memories.update((cast(str, row["memory_id"]), row) for row in page)
            known = {entity.get("entity_id") for entity in entities}
            entities.extend(entity for entity in items(older.get("entities"))
                            if entity.get("entity_id") not in known)
        if cut and listed_total:
            cut = len(memories) < listed_total
        names: dict[str, str] = {}
        types: dict[str, str] = {}
        for entity in entities:
            identity = entity.get("entity_id")
            if not isinstance(identity, str):
                continue
            listed = items(entity.get("names"))
            preferred = [row for row in listed if row.get("kind") == "name"] or listed
            name = preferred[0].get("name") if preferred else None
            names[identity] = name if isinstance(name, str) else (
                "the user" if identity == "user" else f"unnamed {entity.get('entity_type')}")
            types[identity] = str(entity.get("entity_type", "other"))
        forgotten, mark = values.get("forgotten"), values.get("forget_mark")
        sequence = values.get("scope_seq")
        self.graph_read = Graph(memories, entities, names, types,
                                forgotten if isinstance(forgotten, int) else 0,
                                cut, mark if isinstance(mark, str) else None,
                                sequence if isinstance(sequence, int) else 0)
        return self.graph_read

    async def source_of(self) -> dict[str, str]:
        """Each listed memory's saving tool (``/memory/list``'s ``source``)."""
        if self.sources is not None:
            return self.sources
        found: dict[str, str] = {}
        cursor: str | None = None
        for _ in range(MAX_LIST_PAGES):
            body: dict[str, object] = {"user_id": self.user_id, "status": "all", "limit": 200}
            if cursor is not None:
                body["cursor"] = cursor
            status, document = await self.read("/memory/list", body)
            if status != 200 or not isinstance(document, dict):
                break
            values = cast(dict[str, object], document)
            for row in items(values.get("memories")):
                source = row.get("source")
                client = cast(dict[str, object], source).get("client") if isinstance(
                    source, dict) else None
                if isinstance(row.get("memory_id"), str):
                    found[cast(str, row["memory_id"])] = client if isinstance(
                        client, str) else "unknown"
            following = values.get("next_cursor")
            if not isinstance(following, str):
                break
            cursor = following
        self.sources = found
        return found

    def note(self, memory_id: str, row: Mapping[str, object]) -> None:
        """Record a listed memory a tool showed (its id may be cited): its statement and
        status, the day it was said in the owner's time zone, when that is known, and its other
        subjects' names, which the page draws on the memory's chip."""
        graph = self.graph_read
        names = [graph.names[entity] for entity in others_of(row)
                 if entity in graph.names] if graph else []
        self.shown[memory_id] = {"statement": row.get("statement"), "status": row.get("status"),
                                 "day": local_day(said_ms(row),
                                                  self.utc_offset_minutes) or None,
                                 "subjects": names}

    def brief(self, memory_id: str, row: Mapping[str, object]) -> dict[str, object]:
        """A listed memory in one line: id, statement, status, saved and said times (on the
        owner's clock, as every time here)."""
        self.note(memory_id, row)
        offset = self.utc_offset_minutes
        return {"id": memory_id, "statement": row.get("statement"), "status": row.get("status"),
                "saved": local(row.get("created_at_ms"), offset),
                "said": local(said_ms(row), offset)}

    def subjects(self, graph: Graph, row: Mapping[str, object]) -> list[dict[str, object]]:
        """A memory's subjects other than the user: id, name and type."""
        return [{"id": entity, "name": graph.names.get(entity), "type": graph.types.get(entity)}
                for entity in others_of(row)]

    async def known(self, memory_id: object) -> tuple[str, dict[str, object]] | None:
        """The listed memory with this id, or None (unknown and forgotten read alike)."""
        if not isinstance(memory_id, str):
            return None
        graph = await self.graph()
        row = graph.memories.get(memory_id.strip())
        return None if row is None else (memory_id.strip(), row)

    def close(self) -> None:
        """Drop the question's SQL projection."""
        if self.projection is not None:
            self.projection.close()
            self.projection = None

    # Tools ------------------------------------------------------------------------------
    async def run(self, name: str, arguments: object) -> dict[str, object]:
        """One tool call; a refusal is a result the model reads, never an exception. While
        the listing could not be read whole (`graph`), every result built from it says so."""
        result = await self._run(name, arguments)
        graph = self.graph_read
        if graph is not None and graph.truncated and name in _FROM_LISTING:
            result["listing_truncated"] = True
            result.setdefault("listing_note", "Only the newest memories could be read; counts "
                              "and lists may miss older ones, and an older id reads as unknown.")
        return cast(dict[str, object], on_clock(result, self.utc_offset_minutes))

    async def _run(self, name: str, arguments: object) -> dict[str, object]:
        if name not in _ARGS:
            return {"error": "unknown_tool",
                    "note": "That tool does not exist. Every tool only reads; see the list."}
        if not isinstance(arguments, dict):
            return {"error": "invalid_arguments", "note": "Arguments are one JSON object."}
        args = cast(dict[str, object], arguments)
        extra = sorted(set(args) - _ARGS[name])
        if extra:
            return {"error": "invalid_arguments",
                    "note": f"Unknown argument {extra[0]}. The user is fixed by the console; "
                            "tools take no user."}
        if name == "search":
            return await self.search(args.get("query"), args.get("k"))
        if name == "counts":
            return await self.counts(args.get("by"), args.get("filter"))
        if name == "around":
            return await self.around(args.get("subject_ids"), args.get("from"), args.get("to"))
        if name == "same_day":
            return await self.same_day(args.get("id"), args.get("subject_ids"))
        if name == "query":
            return await self.query(args.get("sql"))
        if name == "list_stores":
            return await self.list_stores()
        if name == "describe_store":
            return await self.describe_store(args.get("store"))
        if name == "sample_rows":
            return await self.sample_rows(args)
        if name == "column_stats":
            return await self.column_stats(args)
        found = await self.known(args.get("id"))
        if found is None:
            return {"error": "not_found",
                    "note": "No memory with this id is listed for this user."}
        memory_id, row = found
        if name == "memory":
            return await self.memory(memory_id, row)
        if name == "explain":
            return await self.explain(memory_id)
        if name == "history":
            return await self.history(memory_id)
        return await self.related(memory_id, row)

    async def search(self, query: object, k: object) -> dict[str, object]:
        """``/memory/search``: memory hits and message hits, no source ids."""
        if not isinstance(query, str) or not query.strip():
            return {"error": "invalid_arguments", "note": "query is required"}
        top = k if isinstance(k, int) and not isinstance(k, bool) and 1 <= k <= 10 else 8
        status, document = await self.read("/memory/search", {
            "user_id": self.user_id, "query": clip(query, end=1000), "top_k": top})
        if status != 200:
            return {"error": "search_failed", "status": status}
        graph = await self.graph()
        hits: list[dict[str, object]] = []
        answer = cast(dict[str, object], document) if isinstance(document, dict) else {}
        for hit in items(answer.get("data")):
            parsed = parse_hit(hit)
            identity = hit.get("id")
            if parsed.get("kind") == "memory":
                row = graph.memories.get(identity) if isinstance(identity, str) else None
                if row is None:
                    continue  # a hit the listing does not show is never named
                hits.append({**self.brief(cast(str, identity), row),
                             "quote": parsed.get("quote")})
            elif parsed.get("kind") == "message":
                hits.append({"message": {
                    key: value for key, value in parsed.items() if key != "kind"}})
        return {"hits": hits, **({"keyword_only": True} if answer.get("keyword_only") else {})}

    async def memory(self, memory_id: str, row: Mapping[str, object]) -> dict[str, object]:
        """One listed memory, as the graph and the list show it."""
        graph = await self.graph()
        sources = await self.source_of()
        successor = row.get("superseded_by")
        return {
            **self.brief(memory_id, row), "kind": row.get("kind"),
            "updated": local(row.get("updated_at_ms"), self.utc_offset_minutes),
            "status_since": local(row.get("status_since_ms"), self.utc_offset_minutes),
            "subjects": self.subjects(graph, row),
            "quotes": [_quote(quote, self.utc_offset_minutes)
                       for quote in items(row.get("quotes"))],
            "replaces": [self.brief(other, graph.memories[other])
                         for other in strs(row.get("supersedes")) if other in graph.memories],
            "replaced_by": self.brief(successor, graph.memories[successor])
            if isinstance(successor, str) and successor in graph.memories else None,
            "relation": row.get("relation"),
            "saved_by": sources.get(memory_id, "unknown"),
        }

    async def explain(self, memory_id: str) -> dict[str, object]:
        """``/memory/provenance`` (Why): the change, the review's outcome and reason, the
        related memories the review named (listed ones only) and the quotes."""
        status, document = await self.read("/memory/provenance", {
            "schema_version": 2, "user_id": self.user_id,
            "target": {"kind": "memory", "memory_id": memory_id}})
        if status != 200:
            return {"error": "not_found" if status == 404 else "explain_failed"}
        values = data(document)
        graph = await self.graph()
        outcome = values.get("outcome")
        verdict = values.get("verdict")
        review = cast(dict[str, object], verdict) if isinstance(verdict, dict) else {}
        result: dict[str, object] = {
            "id": memory_id, "change": values.get("change"), "redacted": values.get("redacted"),
            "outcome": {key: cast(dict[str, object], outcome).get(key)
                        for key in ("category", "reason_code")}
            if isinstance(outcome, dict) else None,
            "quotes": [_quote(quote, self.utc_offset_minutes)
                       for quote in items(values.get("quotes"))],
        }
        if review:
            result["review"] = {
                "support": review.get("support"), "judged": review.get("judged_at"),
                "reason": review.get("reason"), "reason_withheld": review.get("reason_withheld"),
                "related": [{**self.brief(cast(str, relation["memory_id"]),
                                          graph.memories[cast(str, relation["memory_id"])]),
                             "relation": relation.get("relation")}
                            for relation in items(review.get("relations"))
                            if relation.get("memory_id") in graph.memories],
            }
        return result

    async def history(self, memory_id: str) -> dict[str, object]:
        """``/memory/history``: versions, oldest first; links to listed memories only."""
        status, entries = await self._history(memory_id)
        if status != 200:
            return {"error": "not_found" if status == 404 else "history_failed"}
        graph = await self.graph()
        versions: list[dict[str, object]] = []
        for entry in entries:
            redacted = entry.get("redacted") is True
            versions.append({
                "memory": entry.get("memory_id") if entry.get("memory_id") in (
                    graph.memories) else None,
                "version": entry.get("version"), "change": entry.get("change"),
                "recorded": entry.get("recorded_at"), "redacted": redacted,
                "statement": "(redacted)" if redacted else entry.get("statement"),
                "valid_from": entry.get("valid_from"), "valid_to": entry.get("valid_to"),
                "quotes": [] if redacted else [_quote(quote, self.utc_offset_minutes)
                                               for quote in items(entry.get("quotes"))],
                "replaces": [link.get("memory_id") for link in items(entry.get("supersedes"))
                             if link.get("memory_id") in graph.memories],
                "contradicts": [other for other in strs(entry.get("contradicts"))
                                if other in graph.memories],
            })
        return {"id": memory_id, "versions": versions}

    async def _history(self, memory_id: str) -> tuple[int, list[dict[str, object]]]:
        status, document = await self.read("/memory/history", {
            "schema_version": 3, "user_id": self.user_id, "memory_id": memory_id})
        return status, items(data(document).get("entries")) if status == 200 else []

    async def related(self, memory_id: str, row: Mapping[str, object]) -> dict[str, object]:
        """The memories linked to one memory, each listed one at most once."""
        graph = await self.graph()
        taken = {memory_id}

        def take(ids: Sequence[str]) -> list[dict[str, object]]:
            found: list[dict[str, object]] = []
            for other in ids:
                if other in graph.memories and other not in taken:
                    taken.add(other)
                    found.append(self.brief(other, graph.memories[other]))
            return found

        successor = row.get("superseded_by")
        replaces = take(strs(row.get("supersedes")))
        replaced_by = take([successor] if isinstance(successor, str) else [])
        status, entries = await self._history(memory_id)
        contradicts = take([other for entry in entries for other in strs(
            entry.get("contradicts"))] if status == 200 else [])
        subjects = set(others_of(row))
        newest = sorted(graph.memories.items(),
                        key=lambda pair: -cast(int, pair[1].get("told_at_ms") or 0))
        same_subject = take([other for other, values in newest if subjects & set(others_of(
            values))])[:10]
        said = {(quote.get("role"), quote.get("said_at_ms")) for quote in items(row.get("quotes"))
                if isinstance(quote.get("said_at_ms"), int)}
        same_message = take([other for other, values in newest if said & {
            (quote.get("role"), quote.get("said_at_ms"))
            for quote in items(values.get("quotes"))}])[:10]
        similar = await self.search(row.get("statement"), 6)
        return {
            "id": memory_id, "statement": row.get("statement"),
            "replaces": replaces, "replaced_by": replaced_by, "contradicts": contradicts,
            "same_subject": same_subject, "subjects": self.subjects(graph, row),
            "same_message": same_message,
            "similar": [hit for hit in items(similar.get("hits"))
                        if hit.get("id") not in taken][:6],
        }

    def _subjects_named(self, graph: Graph, values: object) -> list[str] | str:
        """Subject ids for ids or names (at most five), or the value no listed subject has."""
        wanted: list[str] = []
        for value in strs(values)[:5]:
            if value in graph.names:
                wanted.append(value)
                continue
            match = [entity for entity, name in graph.names.items()
                     if name.casefold() == value.strip().casefold()]
            if not match:
                return value
            wanted.append(match[0])
        return list(dict.fromkeys(wanted))

    def dated(self, memory_id: str, row: Mapping[str, object], graph: Graph,
              ) -> dict[str, object]:
        """A listed memory with its said time on the owner's clock and its other subjects."""
        self.note(memory_id, row)
        return {"id": memory_id, "statement": row.get("statement"), "status": row.get("status"),
                "kind": row.get("kind"),
                "said": local(said_ms(row), self.utc_offset_minutes),
                "subjects": [graph.names.get(entity, entity)
                             for entity in others_of(row)]}

    async def around(self, subject_ids: object, start: object, end: object,
                     ) -> dict[str, object]:
        """Listed memories about every given subject, said within ``[start, end]`` (days on
        the owner's clock)."""
        graph = await self.graph()
        wanted = self._subjects_named(graph, subject_ids)
        if isinstance(wanted, str):
            return {"error": "not_found", "note": f"No listed subject is {wanted!r}."}
        if not wanted:
            return {"error": "invalid_arguments", "note": "Name at least one subject id."}
        for value in (start, end):
            if value is not None and not (isinstance(value, str) and _DATE.fullmatch(value)):
                return {"error": "invalid_arguments", "note": "Dates are YYYY-MM-DD."}
        found: list[tuple[str, dict[str, object]]] = []
        for memory_id, row in graph.memories.items():
            about = set(mentioned(row))
            day = local_day(said_ms(row), self.utc_offset_minutes)
            if set(wanted) <= about and (day or start is None and end is None) and (
                    start is None or day >= cast(str, start)) and (
                    end is None or day <= cast(str, end)):
                found.append((memory_id, row))
        found.sort(key=lambda pair: (cast(int, pair[1].get("told_at_ms") or 0), pair[0]))
        return {"subjects": [{"id": entity, "name": graph.names.get(entity)}
                             for entity in wanted],
                "from": start, "to": end, "time_zone": zone(self.utc_offset_minutes),
                "matching": len(found),
                "memories": [{**self.brief(memory_id, row), "kind": row.get("kind")}
                             for memory_id, row in found[:MAX_ROWS]]}

    async def same_day(self, memory_id: object, subject_ids: object) -> dict[str, object]:
        """The other listed memories said on one memory's day, on the owner's clock.

        "We" are the user and the memory's other subjects (or the given ones); when the memory
        does not involve the user, only its subjects. ``together`` holds the day's memories
        that involve the user and any of them (what the user did with them), ``about_them``
        those that mention them without the user (things said about them), ``else`` briefly
        the rest. Only listed memories are read, so a forgotten, withheld or pending one is
        neither named nor counted, and nothing says how many the listing hides.
        """
        found = await self.known(memory_id)
        if found is None:
            return {"error": "not_found",
                    "note": "No memory with this id is listed for this user."}
        anchor, row = found
        graph = await self.graph()
        offset = self.utc_offset_minutes
        day = local_day(said_ms(row), offset)
        if not day:
            return {"error": "no_date", "note": "This memory has no said date."}
        if subject_ids is None:
            people = [entity for entity in others_of(row) if entity in graph.names]
        else:
            named = self._subjects_named(graph, subject_ids)
            if isinstance(named, str):
                return {"error": "not_found", "note": f"No listed subject is {named!r}."}
            people = [entity for entity in named if entity != "user"]
        together: list[tuple[int, str, dict[str, object], list[str]]] = []
        about_them: list[tuple[int, str, dict[str, object], list[str]]] = []
        others: list[tuple[int, str, dict[str, object], list[str]]] = []
        for other, values in graph.memories.items():
            told = said_ms(values)
            if other == anchor or values.get("status") not in LISTED_STATUSES or not isinstance(
                    told, int) or isinstance(told, bool) or local_day(told, offset) != day:
                continue
            about = set(mentioned(values))
            hit = [entity for entity in people if entity in about]
            group = others if not hit else together if "user" in about else about_them
            group.append((told, other, values, hit))
        for group in (together, about_them, others):
            group.sort(key=lambda entry: (entry[0], entry[1]))
        self.note(anchor, row)
        with_user = involves_user(row)
        result: dict[str, object] = {
            "id": anchor, "day": day, "time_zone": zone(offset),
            "we": [*([{"id": "user", "name": "the user"}] if with_user else []), *(
                {"id": entity, "name": graph.names.get(entity), "type": graph.types.get(entity)}
                for entity in people)],
            "together": [{**self.dated(other, values, graph),
                          "with": [graph.names.get(entity) for entity in hit]}
                         for _, other, values, hit in together[:MAX_ROWS]],
            "together_matching": len(together),
            "about_them": [{**self.dated(other, values, graph),
                            "mentions": [graph.names.get(entity) for entity in hit]}
                           for _, other, values, hit in about_them[:MAX_ROWS]],
            "about_them_matching": len(about_them),
            "else": [self.dated(other, values, graph)
                     for _, other, values, _ in others[:SAME_DAY_ELSE]],
            "else_matching": len(others),
        }
        notes: list[str] = []
        if people and not with_user:
            notes.append("This memory does not involve the user: 'we' are only its subjects.")
        if not people:
            notes.append("This memory involves only the user: 'else' is the rest of the day.")
        elif not together and not about_them and not others:
            notes.append("Nothing else is stored for that day.")
        elif not together and not about_them:
            notes.append("Nothing else with them is stored for that day.")
        elif not together:
            notes.append("Nothing the user did with them is stored for that day; 'about_them' "
                         "are only things said about them.")
        if notes:
            result["note"] = " ".join(notes)
        return result

    async def counts(self, by: object, filters: object) -> dict[str, object]:
        """Counts over the listed memories, and the forgotten total."""
        if by not in COUNT_BY:
            return {"error": "invalid_arguments", "note": f"by is one of {', '.join(COUNT_BY)}"}
        graph = await self.graph()
        conditions = cast(dict[str, object], filters) if isinstance(filters, dict) else {}
        extra = sorted(set(conditions) - _FILTERS)
        if extra:
            return {"error": "invalid_arguments", "note": f"Unknown filter {extra[0]}"}
        sources = await self.source_of() if by == "source" or "source" in conditions else {}
        tally: dict[str, int] = {}
        matched = 0
        for memory_id, row in graph.memories.items():
            subjects = [graph.names.get(entity, entity)
                        for entity in others_of(row)]
            if not _matches(row, conditions, sources.get(memory_id, "unknown"), subjects,
                            self.utc_offset_minutes):
                continue
            matched += 1
            if by == "subject":
                keys = subjects or ["(the user only)"]
            elif by == "source":
                keys = [sources.get(memory_id, "unknown")]
            elif by == "month":
                keys = [local_day(row.get("created_at_ms"), self.utc_offset_minutes)[:7]
                        or "unknown"]
            else:
                keys = [str(row.get(cast(str, by)))]
            for key in keys:
                tally[key] = tally.get(key, 0) + 1
        ordered = sorted(tally.items(), key=lambda pair: (-pair[1], pair[0]))
        return {"by": by, "filter": conditions, "matching": matched,
                "counts": [{"key": key, "count": count} for key, count in ordered],
                "listed_total": len(graph.memories), "forgotten": graph.forgotten,
                "listing_truncated": graph.truncated, "stores": await self.store_totals()}

    async def store_totals(self) -> dict[str, object]:
        """Each system store's total (counts only, tombstones one total), or why not."""
        tables = await self._tables()
        if "error" in tables:
            return dict(tables)
        return {cast(str, store["store"]): store["total"] for store in items(tables.get("stores"))
                if isinstance(store.get("store"), str) and isinstance(store.get("total"), int)
                and not isinstance(store.get("total"), bool)}

    async def query(self, sql: object) -> dict[str, object]:
        """Read-only SQL over the question's projection, built on first use."""
        if self.projection is None:
            graph = await self.graph()
            self.projection = Projection(Listed(graph.memories, graph.entities,
                                                await self.source_of()),
                                         self.utc_offset_minutes)
        result = await asyncio.to_thread(self.projection.query, sql)
        graph = await self.graph()
        for row in cast(list[list[object]], result.get("rows") or []):
            for value in row:
                if isinstance(value, str) and value in graph.memories:
                    self.note(value, graph.memories[value])
        return result

    # The system data stores -------------------------------------------------------------
    async def _tables(self) -> dict[str, object]:
        if self.system_read is not None:
            return self.system_read
        status, document = await self.read(SYSTEM_TABLES, {
            "schema_version": 1, "user_id": self.user_id})
        if status != 200 or not isinstance(document, dict):
            return _store_failure(status, document)
        self.system_read = cast(dict[str, object], document)
        return self.system_read

    async def list_stores(self) -> dict[str, object]:
        """Each store's mode and total; for counts-only stores their groups and measures."""
        tables = await self._tables()
        graph = await self.graph()
        if "error" in tables:
            return {**tables, "memories": len(graph.memories), "forgotten": graph.forgotten}
        stores: list[dict[str, object]] = []
        for store in items(tables.get("stores")):
            entry: dict[str, object] = {key: store.get(key) for key in ("store", "mode", "total")}
            if store.get("mode") == "counts":
                entry["summary"] = _summary(store.get("summary"), self.utc_offset_minutes)
            stores.append(entry)
        return {"stores": stores, "forgotten": graph.forgotten,
                "note": "Stores with mode 'counts' or 'total' never show rows."}

    async def describe_store(self, store: object) -> dict[str, object]:
        """One store's columns and treatments (the System data schema)."""
        tables = await self._tables()
        if "error" in tables:
            return dict(tables)
        schema = tables.get("schema")
        described = cast(dict[str, object], schema).get(store) if isinstance(
            schema, dict) and isinstance(store, str) else None
        if not isinstance(described, dict):
            return {"error": "not_found", "note": "No store of that name; see list_stores."}
        listed = next((entry for entry in items(tables.get("stores"))
                       if entry.get("store") == store), dict[str, object]())
        return {"store": store, "mode": listed.get("mode"), "total": listed.get("total"),
                "columns": [{key: column.get(key) for key in (
                    "field", "type", "treatment", "description", "reason")
                    if column.get(key) is not None}
                    for column in items(cast(dict[str, object], described).get("columns"))]}

    async def sample_rows(self, args: Mapping[str, object]) -> dict[str, object]:
        """``/memory/system/rows`` of a browsable store; rows naming a memory the listing does
        not show are left out."""
        limit = args.get("limit")
        body: dict[str, object] = {
            "schema_version": 1, "user_id": self.user_id, "store": args.get("store"),
            "offset": 0, "limit": limit if isinstance(limit, int) and not isinstance(
                limit, bool) and 1 <= limit <= MAX_ROWS else 10}
        for key in ("filter", "q"):
            if args.get(key) is not None:
                body[key] = args.get(key)
        status, document = await self.read(SYSTEM_ROWS, body)
        if status != 200 or not isinstance(document, dict):
            return _store_failure(status, document)
        values = cast(dict[str, object], document)
        graph = await self.graph()
        rows: list[dict[str, object]] = []
        for row in items(values.get("rows")):
            if _names_hidden(row, graph):
                continue  # Never named; not counted either: it is no hidden data.
            rows.append({key: value for key, value in row.items()
                         if not (isinstance(value, str) and _DIGEST.fullmatch(value))})
            for key in _MEMORY_FIELDS:
                value = row.get(key)
                if isinstance(value, str) and value in graph.memories:
                    self.note(value, graph.memories[value])
        return {"store": values.get("store"), "columns": strs(values.get("columns")),
                "rows": rows, "total": values.get("total"), "has_more": values.get("has_more")}

    async def column_stats(self, args: Mapping[str, object]) -> dict[str, object]:
        """``/memory/system/stats``: one column's statistics; ids the listing does not show
        are left out of value counts."""
        body: dict[str, object] = {"schema_version": 1, "user_id": self.user_id,
                                   "store": args.get("store"), "field": args.get("field")}
        for key in ("filter", "q"):
            if args.get(key) is not None:
                body[key] = args.get(key)
        status, document = await self.read(SYSTEM_STATS, body)
        if status != 200 or not isinstance(document, dict):
            return _store_failure(status, document)
        values = cast(dict[str, object], document)
        graph = await self.graph()
        result = {key: values.get(key) for key in (
            "store", "field", "kind", "total", "nulls", "months", "percentiles",
            "lengths", "truncated") if values.get(key) is not None}
        span = values.get("range")
        if isinstance(span, dict):
            bounds = cast(dict[str, object], span)
            result["range"] = {"first": local(bounds.get("min"), self.utc_offset_minutes),
                               "last": local(bounds.get("max"), self.utc_offset_minutes)}
        if "values" in values:
            kept = [entry for entry in items(values.get("values"))
                    if not _hidden_value(entry.get("value"), graph)]
            result["values"] = kept
        return result


def _hidden_value(value: object, graph: Graph) -> bool:
    if not isinstance(value, str):
        return False
    if _DIGEST.fullmatch(value):
        return True
    return MEMORY_ID_PATTERN.fullmatch(value) is not None and value not in graph.memories and (
        value not in graph.names)


def _names_hidden(row: Mapping[str, object], graph: Graph) -> bool:
    """Whether a system row names a memory id the listing does not show."""
    for key in _MEMORY_FIELDS:
        value = row.get(key)
        if key == "to_id" and row.get("to_kind") not in (None, "memory"):
            continue
        if (isinstance(value, str) and MEMORY_ID_PATTERN.fullmatch(value)
                and value not in graph.memories):
            return True
    return False


def _summary(value: object, offset: int) -> dict[str, object]:
    """A counts-only store's summary: group code words with counts, numeric measures and the
    first and last dates; nothing else."""
    summary = cast(dict[str, object], value) if isinstance(value, dict) else {}
    groups: list[dict[str, object]] = []
    for group in items(summary.get("groups")):
        groups.append({"name": group.get("name"), "values": [
            {"value": entry.get("value"), "count": entry.get("count")}
            for entry in items(group.get("values"))
            if isinstance(entry.get("value"), str | type(None)) and not (
                isinstance(entry.get("value"), str) and (
                    MEMORY_ID_PATTERN.search(cast(str, entry.get("value")))
                    or _DIGEST.search(cast(str, entry.get("value")))
                    or len(cast(str, entry.get("value"))) > 64))]})
    measures = [{key: number for key, number in measure.items()
                 if key == "name" or isinstance(number, int | float)}
                for measure in items(summary.get("measures"))]
    return {"groups": groups, "measures": measures,
            "first": local(summary.get("first_ms"), offset),
            "last": local(summary.get("last_ms"), offset)}


def _store_failure(status: int, document: object) -> dict[str, object]:
    code = cast(dict[str, object], document).get("code") if isinstance(document, dict) else None
    if code == "index_rebuilding":
        return {"error": "forget_running", "note": "A forget is running; try again later."}
    if code in STORAGE_CODES:
        return {"error": str(code), "note": "The disk of the store refuses."}
    if code in ("reception_stale", "delivery_busy") or status in (409, 503):
        return {"error": "store_changed",
                "note": "The store changed while it was read; try again."}
    if code == "invalid_request" or status == 422:
        return {"error": "invalid_arguments",
                "note": "See describe_store: filters, order and stats take only columns "
                        "shown as stored (stats also masked text); rows only for browsable "
                        "stores."}
    return {"error": "store_failed", "note": "The store could not be read."}


def _matches(row: Mapping[str, object], conditions: Mapping[str, object], source: str,
             subjects: Sequence[str], offset: int) -> bool:
    for key, wanted in conditions.items():
        if not isinstance(wanted, str) or not wanted:
            continue
        if key in ("status", "kind") and row.get(key) != wanted:
            return False
        if key == "source" and source != wanted:
            return False
        if key == "subject" and not any(wanted.casefold() in name.casefold()
                                        for name in subjects):
            return False
        if key in ("since", "until") and _DATE.fullmatch(wanted):
            day = local_day(row.get("created_at_ms"), offset)
            if not day or (day < wanted if key == "since" else day > wanted):
                return False
    return True


def cap_result(result: dict[str, object]) -> str:
    """A tool result as JSON within `MAX_RESULT_CHARS` characters: lists of more than
    `MAX_ROWS` items are cut (SQL rows go up to the query's own cap), then long texts, and the
    result says what was cut."""
    def rows(value: object, key: str = "") -> object:
        if isinstance(value, dict):
            return {name: rows(item, name) for name, item in cast(
                dict[str, object], value).items()}
        if isinstance(value, list):
            listed = cast(list[object], value)
            cap = len(listed) if key in ("rows", "columns") and isinstance(
                result.get("columns"), list) else MAX_ROWS
            return [rows(item) for item in listed[:cap]]
        return value

    shaped = cast(dict[str, object], rows(result))
    if _longer(result, shaped):
        shaped["truncated_rows"] = True
    text = json.dumps(shaped, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= MAX_RESULT_CHARS:
        return text
    shaped["truncated_text"] = True

    def cut(limit: int, head: Callable[[str, int], str]) -> str:
        return json.dumps(_shorten(shaped, limit, head), ensure_ascii=False,
                          separators=(",", ":"))

    # What fits is measured with plain cuts; only the texts that stay are read for values, and
    # such a cut is never longer than the plain one.
    limit = next((size for size in TEXT_CHARS if len(cut(size, _head)) <= MAX_RESULT_CHARS),
                 TEXT_CHARS[-1])
    while len(cut(limit, _head)) > MAX_RESULT_CHARS:
        shaped = cast(dict[str, object], _halve(shaped))
        shaped["truncated_rows"] = True
    return cut(limit, lambda text, end: clip(text, end=end))


def _longer(before: object, after: object) -> bool:
    if isinstance(before, dict) and isinstance(after, dict):
        return any(_longer(item, cast(dict[str, object], after).get(key))
                   for key, item in cast(dict[str, object], before).items())
    if isinstance(before, list) and isinstance(after, list):
        first, second = cast(list[object], before), cast(list[object], after)
        return len(first) != len(second) or any(_longer(a, b) for a, b in zip(
            first, second, strict=False))
    return False


def _head(text: str, end: int) -> str:
    return text[:end]


def _shorten(value: object, limit: int, head: Callable[[str, int], str]) -> object:
    """A result with each text of more than ``limit`` characters cut to its ``head``."""
    if isinstance(value, str):
        return value if len(value) <= limit else head(value, limit) + " [...]"
    if isinstance(value, dict):
        return {key: _shorten(item, limit, head)
                for key, item in cast(dict[str, object], value).items()}
    if isinstance(value, list):
        return [_shorten(item, limit, head) for item in cast(list[object], value)]
    return value


def _halve(value: object) -> object:
    if isinstance(value, dict):
        return {key: _halve(item) for key, item in cast(dict[str, object], value).items()}
    if isinstance(value, list):
        listed = cast(list[object], value)
        return [_halve(item) for item in listed[:max(0, len(listed) // 2)]]
    return value
