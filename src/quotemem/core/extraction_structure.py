"""Extraction structure, a measurement-only prototype behind ``QUOTEMEM_EXTRACT_STRUCTURE``.

The forget redesign wants each memory version to carry its structure: which words of the
statement (and of its quotes) name which anchor, the anchor's tie to the user, and where its
values sit. This module measures whether the existing extraction call can name that structure
without a second call. With ``QUOTEMEM_EXTRACT_STRUCTURE=on``:

- the extraction system message gains `STRUCTURE_RULE` after its template, and the advertised
  schema gains three arrays per fact (`extend_schema`): ``mentions`` ({source_text,
  statement_text, ref}), ``ties`` ({ref, tie}, a closed `TIES` enum) and ``values``
  ({source_text, statement_text, kind}, a closed `VALUE_KINDS` enum). ``source_text`` is
  copied from the user's message in its own script, ``statement_text`` from the statement; a
  name and a description of one anchor are two mentions. The model only names text; it never
  gives a position.
- the decoder takes the three arrays off each fact before the reply's own validation
  (`split_reply`) and keeps them beside the decoded reply (`stash` / `take`), so the reply that
  is admitted, stored and replayed has exactly the extract-v12 shape. A malformed structure
  costs only its own measurement, never the fact or the reply.
- code locates every named text by plain substring search (`locate`, no regular expressions),
  checks it (exact substring, word boundaries, the ref among the fact's anchors) and drops what
  fails with a reason (`check_fact`).
- one JSON line per extraction call (``extract``) and one per committed memory version
  (``commit``) are appended to the shadow file (`shadow_path`): the located spans against the
  extracted statement and against the final stored statement, the fact's quotes, the drop
  reasons and the call's token counts.

The shadow file is a plaintext measurement log that holds statements, quotes and mention texts;
it is outside the store, so no forget or erase reaches it. Use the setting on test stores only.
With the setting off (the default) nothing here runs: the prompt, schema, decoder, replay
digests and stored rows are those of the build without this module.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from quotemem.core import privacy_epoch

_LOG = logging.getLogger(__name__)

SHADOW_ENV: Final = "QUOTEMEM_XSTRUCT_SHADOW"
"""The shadow log, for measurement on test stores only: unset (the default) writes none; ``on``
writes the configured data directory's file; any other value is the file's path."""
SHADOW_FILE: Final = "xstruct-shadow.jsonl"
"""The shadow file's name inside a data directory."""

TIES: Final = (
    "friend", "partner", "spouse", "parent", "child", "sibling", "relative", "colleague", "boss",
    "teacher", "doctor", "neighbour", "pet", "other",
)
"""The closed tie enum: how an anchor is tied to the user, only when the sources state it."""
VALUE_KINDS: Final = ("place", "time", "number", "money", "contact", "id", "other")
"""The closed value-kind enum."""
STRUCTURE_KEYS: Final = ("mentions", "ties", "values")
"""The fact properties this prototype adds, after a fact's extract-v12 properties."""
MAX_MENTIONS: Final = 16
MAX_TIES: Final = 8
MAX_VALUES: Final = 16
MAX_STRUCTURE_TEXT: Final = 256

STRUCTURE_RULE: Final = (
    "11. Structure. After its other fields each fact lists mentions, ties and values; never "
    "give positions. mentions: for each anchor, one {source_text, statement_text, ref} for each "
    "name and one for each description (a role or tie noun such as sister, boss, cat) its "
    "quotes use for it; the user's own names too, never I or my. source_text is only that name "
    "or noun, copied exactly from the quote in the quote's own script (never translated or "
    "romanized), without possessives (my, the user's) and never a clause; statement_text is "
    "the statement's words for it, \"\" when none; ref is that anchor's handle. A fact whose "
    "quotes name or describe an anchor never has [] mentions. ties: {ref, tie} for an anchor "
    "whose tie to the user the sources state, tie one of friend, partner, spouse, parent, "
    "child, sibling, relative, colleague, boss, teacher, doctor, neighbour, pet or other. "
    "values: {source_text, statement_text, kind} for each place, time, number, money amount, "
    "contact detail or identifier the fact states, copied as for mentions, kind one of place, "
    "time, number, money, contact, id or other; [] when none. \"My 6-year-old daughter Ava "
    "lives in Oslo\" stated as \"The user's daughter Ava lives in Oslo.\" (anchors [N1, user]) "
    "gives mentions {\"daughter\", \"daughter\", N1} and {\"Ava\", \"Ava\", N1}, ties {N1, "
    "child}, values {\"Oslo\", \"Oslo\", place}; "
    "\"\u6211\u670b\u53cb\u963f\u654f\u662f\u62a4\u58eb\" stated as "
    "\"The user's friend A-Min is a nurse.\" gives mentions "
    "{\"\u670b\u53cb\", \"friend\", N1} and {\"\u963f\u654f\", \"A-Min\", N1}.\n"
)
"""The extraction system message's addition when the setting is on, after the template."""


def structure_enabled() -> bool:
    """Whether the agent release's extraction calls name the structure: the forget switch
    ``structure`` (``service/forget_switches``), off by default. Off, the extraction call, the
    stored reply and the committed versions are exactly those of the build without it."""
    from quotemem.service.forget_switches import switches

    return switches().structure


def shadow_enabled() -> bool:
    """Whether the measurement shadow log is on (``QUOTEMEM_XSTRUCT_SHADOW`` is set)."""
    return bool(os.environ.get(SHADOW_ENV, "").strip())


def with_structure_rule(system: str) -> str:
    """Return an extraction system message with `STRUCTURE_RULE` after it."""
    return system + STRUCTURE_RULE


def requests_structure(system: str) -> bool:
    """Whether an extraction system message asks for the structure (ends with the rule)."""
    return system.endswith(STRUCTURE_RULE)


# ---------------------------------------------------------------------------- schema


def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object", "additionalProperties": False, "required": list(properties),
        "properties": properties,
    }


def extend_schema(schema: dict[str, Any], refs: Sequence[str]) -> dict[str, Any]:
    """Add the three structure arrays to an advertised extract-v12 schema's ``Fact``.

    Args:
        schema: The request's advertised schema; it is copied, never changed.
        refs: The handles a mention or tie may name: the fact anchors' enum.

    Returns:
        dict[str, Any]: The schema whose ``Fact`` requires ``mentions``, ``ties`` and
            ``values`` after its own properties, each array of a closed object.
    """
    extended = json.loads(json.dumps(schema))
    refs_enum = {"type": "string", "enum": list(refs)}
    defs = extended["$defs"]
    said = {"type": "string", "maxLength": MAX_STRUCTURE_TEXT}
    defs["Mention"] = _closed({"source_text": said, "statement_text": said, "ref": refs_enum})
    defs["Tie"] = _closed({"ref": refs_enum, "tie": {"type": "string", "enum": list(TIES)}})
    defs["Value"] = _closed({
        "source_text": said, "statement_text": said,
        "kind": {"type": "string", "enum": list(VALUE_KINDS)},
    })
    fact = defs["Fact"]
    for key, item, bound in (("mentions", "Mention", MAX_MENTIONS), ("ties", "Tie", MAX_TIES),
                             ("values", "Value", MAX_VALUES)):
        fact["properties"][key] = {
            "type": "array", "maxItems": bound, "items": {"$ref": f"#/$defs/{item}"},
        }
    fact["required"] = list(fact["properties"])
    return extended


# ---------------------------------------------------------------------------- decode side


@dataclass(frozen=True, slots=True)
class RawStructure:
    """One fact's structure as the reply gave it, before any check.

    Attributes:
        mentions: The ``mentions`` items, each as returned.
        ties: The ``ties`` items.
        values: The ``values`` items.
        missing: The structure keys the fact lacked or gave as a non-list.
    """

    mentions: tuple[object, ...]
    ties: tuple[object, ...]
    values: tuple[object, ...]
    missing: tuple[str, ...]


def split_reply(raw: object) -> tuple[object, tuple[RawStructure, ...] | None]:
    """Take the structure arrays off each fact of a decoded reply.

    Args:
        raw: The reply's decoded JSON value.

    Returns:
        tuple[object, tuple[RawStructure, ...] | None]: The reply without any structure key
            (a copy; ``raw`` itself is unchanged) and each fact's structure in fact order, or
            ``raw`` and None when it is not an object with a list of facts.
    """
    if not isinstance(raw, dict):
        return raw, None
    body = cast(dict[str, object], raw)
    facts = body.get("facts")
    if not isinstance(facts, list):
        return body, None
    kept: list[object] = []
    found: list[RawStructure] = []
    for fact in cast(list[object], facts):
        if not isinstance(fact, dict):
            kept.append(fact)
            found.append(RawStructure((), (), (), STRUCTURE_KEYS))
            continue
        fields = dict(cast(dict[str, object], fact))
        arrays: dict[str, tuple[object, ...]] = {}
        missing: list[str] = []
        for key in STRUCTURE_KEYS:
            value = fields.pop(key, None)
            if isinstance(value, list):
                arrays[key] = tuple(cast(list[object], value))
            else:
                arrays[key] = ()
                missing.append(key)
        kept.append(fields)
        found.append(RawStructure(arrays["mentions"], arrays["ties"], arrays["values"],
                                  tuple(missing)))
    return {**body, "facts": kept}, tuple(found)


_STASH_LIMIT: Final = 256
_STASH: OrderedDict[str, tuple[RawStructure, ...]] = OrderedDict()
_STASH_LOCK = threading.Lock()


def _clear_stash() -> None:
    with _STASH_LOCK:
        _STASH.clear()


privacy_epoch.owned(_clear_stash)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stash(reply_json: str, structures: tuple[RawStructure, ...]) -> None:
    """Keep a decoded reply's structures, keyed by the reply's canonical JSON, until taken."""
    with _STASH_LOCK:
        _STASH[_digest(reply_json)] = structures
        while len(_STASH) > _STASH_LIMIT:
            _STASH.popitem(last=False)


def take(reply_json: str) -> tuple[RawStructure, ...] | None:
    """Return and forget the structures stashed for a decoded reply, or None."""
    with _STASH_LOCK:
        return _STASH.pop(_digest(reply_json), None)


# ---------------------------------------------------------------------------- locate and check

_UNSPACED: Final = ((0x0E00, 0x0EFF), (0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFF66, 0xFF9F),
                    (0x20000, 0x3FFFF))
"""Scripts written without spaces between words (Thai and Lao, CJK, kana): no word boundary."""


def _wordish(character: str) -> bool:
    """A letter or digit of a script that separates words with spaces."""
    if not character.isalnum():
        return False
    code = ord(character)
    return not any(low <= code <= high for low, high in _UNSPACED)


def _bounded(haystack: str, start: int, end: int) -> bool:
    text = haystack[start:end]
    before = start == 0 or not (_wordish(text[0]) and _wordish(haystack[start - 1]))
    after = end == len(haystack) or not (_wordish(text[-1]) and _wordish(haystack[end]))
    return before and after


@dataclass(frozen=True, slots=True)
class Located:
    """Where one text occurs in one haystack.

    Attributes:
        spans: Every occurrence on word boundaries, as half-open character offsets.
        reason: None when ``spans`` is not empty; otherwise ``not_found``, ``word_boundary``
            (every occurrence splits a word), ``case_only`` (found only ignoring case) or
            ``normalization`` (found only after NFC normalization).
    """

    spans: tuple[tuple[int, int], ...]
    reason: str | None


def locate(text: str, haystack: str) -> Located:
    """Find every occurrence of ``text`` in ``haystack`` by plain substring search.

    Args:
        text: The named text, as the reply gave it.
        haystack: A statement or a quote.

    Returns:
        Located: The occurrences on word boundaries, or the reason there is none.
    """
    if not text:
        return Located((), "not_found")
    spans: list[tuple[int, int]] = []
    raw = 0
    start = haystack.find(text)
    while start != -1:
        raw += 1
        end = start + len(text)
        if _bounded(haystack, start, end):
            spans.append((start, end))
        start = haystack.find(text, start + 1)
    if spans:
        return Located(tuple(spans), None)
    if raw:
        return Located((), "word_boundary")
    if text.casefold() in haystack.casefold():
        return Located((), "case_only")
    if unicodedata.normalize("NFC", text) in unicodedata.normalize("NFC", haystack):
        return Located((), "normalization")
    return Located((), "not_found")


def _utf8_span(haystack: str, span: tuple[int, int]) -> list[int]:
    start = len(haystack[:span[0]].encode("utf-8"))
    return [start, start + len(haystack[span[0]:span[1]].encode("utf-8"))]


def _fields(item: object) -> Mapping[str, object]:
    empty: dict[str, object] = {}
    return cast(dict[str, object], item) if isinstance(item, dict) else empty


def _string(item: Mapping[str, object], key: str) -> str | None:
    value = item.get(key)
    return value if isinstance(value, str) else None


def _texts(fields: Mapping[str, object]) -> tuple[str, str] | str:
    """An item's (source_text, statement_text), or the reason it has none usable."""
    source, stated = _string(fields, "source_text"), _string(fields, "statement_text")
    if source is None or stated is None:
        return "bad_shape"
    if not (source.strip() or stated.strip()) or max(len(source), len(stated)) > (
        MAX_STRUCTURE_TEXT
    ):
        return "bad_text"
    return source, stated


def _place(source: str, stated: str, statement: str, quotes: Sequence[str]) -> dict[str, object]:
    """Locate ``stated`` in the statement and ``source`` in each quote, independently."""
    found = locate(stated, statement) if stated.strip() else Located((), "empty")
    hits = [[index, *span] for index, quote in enumerate(quotes) if source.strip()
            for span in locate(source, quote).spans]
    reason = None
    if not found.spans and not hits:
        reason = f"statement_{found.reason}" if stated.strip() else "source_not_found"
    return {
        "spans": [list(span) for span in found.spans],
        "bytes": [_utf8_span(statement, span) for span in found.spans],
        "reason": reason,
        "quote_spans": hits,
    }


def check_fact(structure: RawStructure, statement: str, quotes: Sequence[str],
               anchors: Sequence[str]) -> dict[str, Any]:
    """Locate and check one fact's structure against a statement and its quotes.

    A mention or value names two texts: ``statement_text`` is located on word boundaries in
    ``statement`` and ``source_text`` in each quote, independently. It is kept when either is
    located (and, for a mention, its ref is among ``anchors``); a tie when its ref is among
    ``anchors`` and its tie is in `TIES`. Everything else is dropped with its reason.

    Args:
        structure: The fact's structure as returned.
        statement: The statement to locate against (the extracted or the final one).
        quotes: The fact's quotes, in support-group order.
        anchors: The fact's anchor handles.

    Returns:
        dict[str, Any]: ``mentions``, ``ties`` and ``values`` (the kept items with their
            spans: ``text`` is the statement text, ``source_text`` the source text),
            ``dropped`` ([kind, index, reason]) and ``missing`` (structure keys the fact
            lacked).
    """
    anchor_set = set(anchors)
    dropped: list[list[object]] = []
    mentions: list[dict[str, object]] = []
    seen: set[tuple[str, str, str]] = set()
    for index, item in enumerate(structure.mentions):
        fields = _fields(item)
        texts, ref = _texts(fields), _string(fields, "ref")
        if ref is None:
            texts = "bad_shape"
        if isinstance(texts, str):
            dropped.append(["mention", index, texts])
            continue
        source, stated = texts
        if (source, stated, cast(str, ref)) in seen:
            dropped.append(["mention", index, "duplicate"])
            continue
        seen.add((source, stated, cast(str, ref)))
        placed = _place(source, stated, statement, quotes)
        if ref not in anchor_set:
            dropped.append(["mention", index, "ref_not_anchor"])
        elif placed["reason"] is not None:
            dropped.append(["mention", index, placed["reason"]])
        else:
            mentions.append({"text": stated, "source_text": source, "ref": ref, **placed})
    ties: list[dict[str, object]] = []
    for index, item in enumerate(structure.ties):
        fields = _fields(item)
        ref, tie = _string(fields, "ref"), _string(fields, "tie")
        if ref is None or tie is None:
            dropped.append(["tie", index, "bad_shape"])
        elif tie not in TIES:
            dropped.append(["tie", index, "unknown_tie"])
        elif ref not in anchor_set:
            dropped.append(["tie", index, "ref_not_anchor"])
        else:
            ties.append({"ref": ref, "tie": tie})
    values: list[dict[str, object]] = []
    for index, item in enumerate(structure.values):
        fields = _fields(item)
        texts, kind = _texts(fields), _string(fields, "kind")
        if kind is None:
            texts = "bad_shape"
        if isinstance(texts, str):
            dropped.append(["value", index, texts])
            continue
        if kind not in VALUE_KINDS:
            dropped.append(["value", index, "unknown_kind"])
            continue
        source, stated = texts
        placed = _place(source, stated, statement, quotes)
        if placed["reason"] is not None:
            dropped.append(["value", index, placed["reason"]])
        else:
            values.append({"text": stated, "source_text": source, "kind": kind, **placed})
    return {"mentions": mentions, "ties": ties, "values": values, "dropped": dropped,
            "missing": list(structure.missing)}


# ---------------------------------------------------------------------------- shadow log


@dataclass(frozen=True, slots=True)
class FactStructure:
    """One extraction-call fact with its returned structure.

    Attributes:
        position: The fact's position in the reply.
        statement: The extracted statement.
        anchors: The fact's anchor handles.
        quotes: The fact's quotes, in support-group order.
        structure: Its structure as returned.
    """

    position: int
    statement: str
    anchors: tuple[str, ...]
    quotes: tuple[str, ...]
    structure: RawStructure


@dataclass(frozen=True, slots=True)
class ReplyStructure:
    """One extraction call's structure: its facts and its own token counts.

    Attributes:
        facts: The extraction call's facts in position order (supplement facts excluded).
        input_tokens: The extraction call's input tokens.
        output_tokens: The extraction call's output tokens (reasoning included where the
            provider counts it so).
    """

    facts: tuple[FactStructure, ...]
    input_tokens: int
    output_tokens: int


def reply_structure(output: Any, structures: tuple[RawStructure, ...] | None,
                    input_tokens: int, output_tokens: int) -> ReplyStructure:
    """Pair a decoded extraction reply's facts with their stashed structures.

    Args:
        output: The decoded ``ExtractOutputV12`` of the extraction call alone.
        structures: `take`'s result for it; None gives every fact an empty structure.
        input_tokens: The call's input tokens.
        output_tokens: The call's output tokens.

    Returns:
        ReplyStructure: Each fact's statement, anchors, quotes and structure.
    """
    facts: list[FactStructure] = []
    for position, fact in enumerate(output.facts):
        structure = (structures[position] if structures is not None
                     and position < len(structures) else RawStructure((), (), (), STRUCTURE_KEYS))
        quotes = tuple(quote.quote for group in fact.support_groups for quote in group.quotes)
        facts.append(FactStructure(position, fact.statement, tuple(fact.anchors), quotes,
                                   structure))
    return ReplyStructure(tuple(facts), input_tokens, output_tokens)


@dataclass
class _Shadow:
    """The process's shadow log: its path, its lock and the replies its commits cite."""

    configured: Path | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    replies: dict[str, ReplyStructure] = field(default_factory=dict[str, ReplyStructure])
    candidates: dict[str, tuple[str, int]] = field(default_factory=dict[str, tuple[str, int]])
    scanned: set[str] = field(default_factory=set[str])
    unavailable: bool = False


_SHADOW = _Shadow()
_CANDIDATE_LIMIT: Final = 200_000


def configure_shadow(data_dir: Path) -> None:
    """Name the data directory whose `SHADOW_FILE` the shadow log appends to."""
    _SHADOW.configured = data_dir.expanduser().resolve() / SHADOW_FILE


def shadow_path() -> Path | None:
    """The shadow file: ``$QUOTEMEM_XSTRUCT_SHADOW``, the configured data directory's, else
    ``$QUOTEMEM_DATA_DIR``'s; None when none is known."""
    explicit = os.environ.get(SHADOW_ENV, "").strip()
    if not explicit:
        return None
    if explicit.lower() != "on":
        return Path(explicit).expanduser()
    if _SHADOW.configured is not None:
        return _SHADOW.configured
    data = os.environ.get("QUOTEMEM_DATA_DIR", "").strip()
    return Path(data).expanduser() / SHADOW_FILE if data else None


def _append(record: dict[str, object]) -> None:
    if not shadow_enabled():
        return
    path = shadow_path()
    if path is None:
        if not _SHADOW.unavailable:
            _SHADOW.unavailable = True
            _LOG.warning("Extraction structure is on but no shadow file is known")
        return
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with _SHADOW.lock:
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
            handle.write(line)


def _structure_json(structure: RawStructure) -> dict[str, object]:
    return {"mentions": list(structure.mentions), "ties": list(structure.ties),
            "values": list(structure.values), "missing": list(structure.missing)}


def _raw_structure(body: Mapping[str, object]) -> RawStructure:
    def items(key: str) -> tuple[object, ...]:
        value = body.get(key)
        return tuple(cast(list[object], value)) if isinstance(value, list) else ()

    missing = body.get("missing")
    return RawStructure(items("mentions"), items("ties"), items("values"),
                        tuple(str(key) for key in cast(list[object], missing))
                        if isinstance(missing, list) else ())


def observe_decode(outcome: str) -> None:
    """Record one decode of an extraction reply under the setting: ``ok`` or its fault."""
    try:
        _append({"type": "decode", "outcome": outcome})
    except Exception as error:  # measurement never fails an Add
        _LOG.warning("Extraction structure decode record dropped: %s", type(error).__name__)


def observe_reply(reference: str, unit: str, call: int, reply: ReplyStructure) -> None:
    """Record one stored extraction reply's structure and keep it for the commits citing it.

    Args:
        reference: The reply's ``llm_output`` reference, which candidates cite.
        unit: The unit's input digest.
        call: The unit call number.
        reply: The extraction call's structure.
    """
    try:
        _SHADOW.replies[reference] = reply
        _append({
            "type": "extract", "reply": reference, "unit": unit, "call": call,
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
            "facts": [{
                "position": fact.position, "statement": fact.statement,
                "anchors": list(fact.anchors), "quotes": list(fact.quotes),
                "structure": _structure_json(fact.structure),
                "checked": check_fact(fact.structure, fact.statement, fact.quotes, fact.anchors),
            } for fact in reply.facts],
        })
    except Exception as error:  # measurement never fails an Add
        _LOG.warning("Extraction structure reply record dropped: %s", type(error).__name__)


def _reply(reference: str) -> ReplyStructure | None:
    found = _SHADOW.replies.get(reference)
    if found is not None or reference in _SHADOW.scanned:
        return found
    _SHADOW.scanned.add(reference)
    path = shadow_path()
    if path is None or not path.is_file():
        return None
    with _SHADOW.lock, path.open(encoding="utf-8") as handle:
        for line in handle:
            record = cast(dict[str, object], json.loads(line))
            if record.get("type") != "extract" or record.get("reply") != reference:
                continue
            facts = cast(list[dict[str, object]], record.get("facts") or [])
            found = ReplyStructure(tuple(FactStructure(
                int(cast(int, fact["position"])), str(fact["statement"]),
                tuple(cast(list[str], fact["anchors"])), tuple(cast(list[str], fact["quotes"])),
                _raw_structure(cast(dict[str, object], fact["structure"])),
            ) for fact in facts), int(cast(int, record.get("input_tokens") or 0)),
                int(cast(int, record.get("output_tokens") or 0)))
    if found is not None:
        _SHADOW.replies[reference] = found
    return found


def observe_commit(written: Sequence[tuple[str, dict[str, Any]]]) -> None:
    """Record one line per memory version a committed transaction wrote from a candidate.

    A published candidate names its revision; the revision's statement is the final
    statement, and the candidate's reply and position give the fact whose structure is
    located in it. Candidate rows seen earlier are remembered, so a revision whose
    candidate was written in another transaction still finds its fact.

    Args:
        written: The transaction's written rows, each as (kind, post-image).
    """
    try:
        revisions: list[dict[str, Any]] = []
        for kind, row in written:
            if kind == "candidate":
                if len(_SHADOW.candidates) >= _CANDIDATE_LIMIT:
                    _SHADOW.candidates.clear()
                _SHADOW.candidates[str(row["object_id"])] = (
                    str(row["extraction_ref"]), int(row["position"]))
            elif kind == "revision" and row.get("source_candidate_id"):
                revisions.append(row)
        for row in revisions:
            _commit_record(row)
    except Exception as error:  # measurement never fails an Add
        _LOG.warning("Extraction structure commit record dropped: %s", type(error).__name__)


def _commit_record(row: dict[str, Any]) -> None:
    snapshot = cast(dict[str, Any], row.get("snapshot") or {})
    statement = str(snapshot.get("statement") or "")
    record: dict[str, object] = {
        "type": "commit", "memory": row.get("memory_id"), "revision": row.get("object_id"),
        "version": row.get("version"), "op": row.get("op"), "reason": row.get("reason_code"),
        "statement_digest": snapshot.get("statement_digest"),
        "statement_chars": len(statement),
        "quote_spans": len(cast(list[object], snapshot.get("quote_spans") or [])),
        "anchors": 1 + len(cast(list[object], snapshot.get("about_entity_ids") or []))
        if snapshot.get("entity_id") else 0,
    }
    cited = _SHADOW.candidates.get(str(row.get("source_candidate_id")))
    if cited is None:
        _append({**record, "status": "candidate_unknown"})
        return
    reference, position = cited
    record.update({"reply": reference, "position": position})
    reply = _reply(reference)
    if reply is None:
        _append({**record, "status": "reply_unknown"})
        return
    if position >= len(reply.facts):
        _append({**record, "status": "not_extraction_fact"})
        return
    fact = reply.facts[position]
    _append({
        **record, "status": "located", "statement": statement,
        "extracted_statement": fact.statement, "same_statement": statement == fact.statement,
        "output_tokens": reply.output_tokens,
        "checked": check_fact(fact.structure, statement, fact.quotes, fact.anchors),
    })
