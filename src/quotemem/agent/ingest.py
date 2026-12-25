"""Normalize ordinary agent chat input before the strict bench wire contract reads it.

The bench contract was written for a benchmark platform that always sends complete,
well-formed requests. A plugin capturing live chat sends what the chat has. Every
rule here is a pure function of the request body, so a retried capture produces the
identical normalized request and keeps Add idempotent:

- ``user_id`` defaults to the service's default user and ``session_id`` to
  ``default``;
- a missing ``request_id`` is derived from the user, session and normalized
  messages (``agent-`` and 40 hex digits);
- ``function`` messages are dropped. ``tool`` messages are kept as external evidence
  only when the caller sets ``include_tool_output``;
- a versioned named speaker and any participant id travel with the message.
  Under ``user-role-v1``, unversioned labels and participants without a name
  mark a turn as attributed even when the label cannot be passed on;
- text-part arrays are joined, and what of the words and speaker names may be stored is
  asked of the privacy rules (``agent.privacy.Rules.arriving``): with the switch off every
  recognized secret, email address and phone number leaves a marker in its place, with it
  keep they stay as sent. Words said before a forget of a kept value and saved after it are
  hidden by the store when it orders them, not here, so normalization stays a function of
  the body;
- timestamps in seconds become milliseconds, and ISO 8601 strings become Unix
  milliseconds (UTC when they carry no offset). A nonzero offset of whole minutes
  that an ISO 8601 string carries (a trailing ``+08:00``) becomes the message's
  ``utc_offset_minutes`` unless the message states one, so its relative dates are
  read on the sender's clock. Missing timestamps stay missing:
  stamping the receive time would make a retry differ from its first attempt, so
  the client stamps each message when it captures it.

Search gets the default user and ``top_k`` when they are absent. Malformed bodies
(a duplicate field, bytes that are not UTF-8, a query part that is not text) are forwarded
untouched, so the strict contract reports them as before. A Search's query (a string, or
text parts read as the contract reads them, joined in order) and answer choices, a
forget's statement and the message read for one pass the same rules before anything ranks
them or sends them on (``Rules.asked``, ``Rules.stated``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final, cast

from quotemem.agent.privacy import NOTHING_KEPT, Arrived, Rules, Stored
from quotemem.core.extraction_policy import SelfIdentityRule
from quotemem.core.ingestion_limits import MAX_ADD_UTF8_BYTES
from quotemem.core.request_json import request_json
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL
from quotemem.core.time_zone import valid_utc_offset

DROPPED_ROLES: Final = frozenset({MESSAGE_ROLE_TOOL, "function"})
USER_SPEAKER_FIELDS: Final = ("speaker", "source_participant")
"""User attribution that must not be mistaken for a personal command."""
DEFAULT_SESSION_ID: Final = "default"
_SECONDS_LIMIT: Final = 100_000_000_000
"""Positive timestamps below this are seconds: as milliseconds it is March 1973."""
_MATCHED_UP_TO: Final = 2 * MAX_ADD_UTF8_BYTES
"""The largest Add, as sent, whose texts are read for secrets: hiding may bring an Add over
the core's bound under it, never by more than this allows."""


@dataclass
class IngestNotes:
    """What normalization changed in one request; counts only, no content."""

    redacted_spans: int = 0
    redacted_pii: int = 0
    """Email addresses and phone numbers redacted."""
    dropped_messages: int = 0
    dropped_user_speakers: int = 0
    """User messages whose speaker metadata was dropped (`USER_SPEAKER_FIELDS`)."""
    scaled_timestamps: int = 0
    parsed_timestamps: int = 0
    derived_request_id: bool = False
    defaults: list[str] = field(default_factory=lambda: [])
    arrived: Arrived | None = None
    """What the Add keeps, for the registry (``Rules.register``); None for an Add the core
    refuses for its size or its form."""
    received: tuple[tuple[str, str], ...] = ()
    """The name and the words of each message handed on, as they were received."""


def _utf8_size(texts: Iterable[str]) -> int:
    """The UTF-8 size of ``texts`` together, as the core measures an Add."""
    return sum(len(text.encode("utf-8", errors="surrogatepass")) for text in texts)


def _allowed(messages: list[Any], user_id: object, rules: Rules,
             notes: IngestNotes) -> None:
    """Leave in the messages what ``rules`` let the store keep of their words, read
    together across messages, and of the names they are said under. A participant's identity
    is an opaque id.

    The core's size bound (``MAX_ADD_UTF8_BYTES``) applies to the words as they leave here:
    an Add that hiding brings under it is accepted. The hidden words always leave here, also
    when hiding makes them longer than the bound (a placeholder can be longer than the value
    it hides): the core then refuses the Add with its values hidden, and none of them is
    counted or registered. An Add over twice the bound is left as sent unread, which bounds
    the work of one Add; the core refuses it as well."""
    def of(name: str) -> list[tuple[int, dict[str, Any], str]]:
        return [(ordinal, fields, text) for ordinal, message in enumerate(messages)
                if isinstance(message, dict) and isinstance(
                    text := (fields := cast(dict[str, Any], message)).get(name), str)]

    contents, speakers = of("content"), of("speaker")
    if _utf8_size(text for _, _, text in contents) > _MATCHED_UP_TO:
        return
    arrived = rules.arriving(user_id if isinstance(user_id, str) else "",
                             [text for _, _, text in contents],
                             [text for _, _, text in speakers])
    for (_, fields, _), text in zip(contents, arrived.texts, strict=True):
        fields["content"] = text
    for (_, fields, _), text in zip(speakers, arrived.names, strict=True):
        fields["speaker"] = text
    if _utf8_size(arrived.texts) > MAX_ADD_UTF8_BYTES:
        return
    notes.redacted_spans, notes.redacted_pii = arrived.secrets, arrived.contacts
    # A place is counted over all messages, also those without words.
    ordinals = [ordinal for ordinal, _, _ in contents]
    notes.arrived = replace(arrived, registers=tuple(
        replace(entry, places=tuple((value, ordinals[index], start, end)
                                    for value, index, start, end in entry.places))
        for entry in arrived.registers))


def _timestamp(value: object, notes: IngestNotes) -> tuple[object, int | None]:
    """The timestamp in milliseconds and the nonzero UTC offset it states, if any."""
    if isinstance(value, bool):
        return value, None
    if isinstance(value, int | float) and 0 < value < _SECONDS_LIMIT:
        notes.scaled_timestamps += 1
        return round(value * 1000), None
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return value, None
        stated = moment.utcoffset()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        minutes, rest = divmod(0 if stated is None else int(stated.total_seconds()), 60)
        if rest or not valid_utc_offset(minutes):
            # An offset in seconds or beyond 18 hours ("+19:00", "+08:00:30") is no offset
            # a sender's clock has: the timestamp stays as written, so the Add refuses it.
            return value, None
        notes.parsed_timestamps += 1
        return round(moment.timestamp() * 1000), minutes or None
    return value, None


def _text(content: object) -> object:
    if not isinstance(content, list):
        return content
    parts = cast(list[Any], content)
    if all(
        isinstance(part, str) or (
            isinstance(part, dict) and isinstance(cast(dict[str, Any], part).get("text"), str)
        ) for part in parts
    ):
        return "".join(
            part if isinstance(part, str) else cast(dict[str, Any], part)["text"]
            for part in parts
        )
    return parts


def _received(message: object) -> tuple[str, str]:
    fields = cast(dict[str, object], message) if isinstance(message, dict) else {}
    speaker, content = fields.get("speaker"), fields.get("content")
    return (speaker if isinstance(speaker, str) else "",
            content if isinstance(content, str) else "")


def derive_request_id(user_id: object, session_id: object, messages: object) -> str:
    """A deterministic request id for one capture."""
    digest = hashlib.sha256(json.dumps(
        {"user_id": user_id, "session_id": session_id, "messages": messages},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8", errors="surrogatepass")).hexdigest()
    return "agent-" + digest[:40]


def normalize_add(
    body: bytes, *, default_user_id: str, rules: Rules = NOTHING_KEPT,
    self_identity: SelfIdentityRule | None = None, imported: bool = False,
) -> tuple[bytes, IngestNotes]:
    """Normalize one Add body.

    Args:
        body: The HTTP body as received.
        default_user_id: The user of a request that names none.
        rules: What may be stored of the words and names (``Rules.arriving``).
        self_identity: The store's self-identity rule (``ProviderConfig.self_identity``).
            Under ``user-role-v1``, keep unknown attribution when no valid
            versioned speaker can be forwarded.
        imported: Preserve the provenance of undated history across queue retries.

    Returns:
        The body to forward and what changed; the original bytes when it is not a
        JSON object with a ``messages`` array.
    """
    notes = IngestNotes()
    try:
        raw = request_json(body)
    except (ValueError, RecursionError):
        return body, notes
    if not isinstance(raw, dict) or not isinstance(cast(dict[str, Any], raw).get("messages"),
                                                     list):
        return body, notes
    request = cast(dict[str, Any], raw)
    if request.get("user_id") in (None, ""):
        request["user_id"] = default_user_id
        notes.defaults.append("user_id")
    if request.get("session_id") in (None, ""):
        request["session_id"] = DEFAULT_SESSION_ID
        notes.defaults.append("session_id")
    messages: list[Any] = []
    for message in cast(list[Any], request["messages"]):
        if not isinstance(message, dict):
            messages.append(message)
            continue
        fields = dict(cast(dict[str, Any], message))
        role = fields.get("role")
        if isinstance(role, str) and role in DROPPED_ROLES and not (
            role == MESSAGE_ROLE_TOOL and request.get("include_tool_output") is True
        ):
            notes.dropped_messages += 1
            continue
        if "content" in fields:
            fields["content"] = _text(fields["content"])
        if imported and fields.get("timestamp") is None:
            fields["undated_import"] = True
        if "timestamp" in fields:
            fields["timestamp"], offset = _timestamp(fields["timestamp"], notes)
            if offset is not None and fields.get("utc_offset_minutes") is None:
                fields["utc_offset_minutes"] = offset
        if (self_identity == "user-role-v1" and fields.get("role") == "user"
                and any(fields.get(key) is not None for key in USER_SPEAKER_FIELDS)
                and (request.get("source_metadata_version") != 1 or fields.get("speaker") is None)):
            # A participant id alone cannot name a speaker in the source contract.
            fields["attributed"] = True
            for key in USER_SPEAKER_FIELDS:
                fields.pop(key, None)
            notes.dropped_user_speakers += 1
        messages.append(fields)
    notes.received = tuple(_received(message) for message in messages)
    _allowed(messages, request["user_id"], rules, notes)
    request["messages"] = messages
    if request.get("request_id") in (None, ""):
        request["request_id"] = derive_request_id(
            request["user_id"], request["session_id"], messages,
        )
        notes.derived_request_id = True
    return json.dumps(request).encode("ascii"), notes


def _object(body: bytes) -> dict[str, Any] | None:
    """``body`` as the strict contract reads a JSON object (UTF-8), or None for any other
    body."""
    try:
        raw = request_json(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return cast(dict[str, Any], raw) if isinstance(raw, dict) else None


def _query_text(value: object) -> str | None:
    """A Search query as the strict contract reads it: a string, or text parts (strings or
    ``{"type": "text" | "input_text", "text"}``) joined in order; None for anything else."""
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return None
    parts: list[str] = []
    for part in cast(list[object], value):
        if isinstance(part, dict):
            fields = cast(dict[str, object], part)
            part = fields.get("text") if fields.get("type") in ("text", "input_text") else None
        if not isinstance(part, str):
            return None
        parts.append(part)
    return "".join(parts)


def normalize_search(body: bytes, *, default_user_id: str, default_top_k: int,
                     rules: Rules = NOTHING_KEPT) -> bytes:
    """Fill a Search body's missing ``user_id`` and ``top_k``, and leave in its query and
    answer choices what may be asked (``Rules.asked``); a query of text parts whose joined
    text has a value to hide is sent on as that text, hidden. A body nothing changes keeps
    its bytes; malformed bodies are unchanged."""
    request = _object(body)
    if request is None:
        return body
    changed = "user_id" not in request or "top_k" not in request
    request.setdefault("user_id", default_user_id)
    request.setdefault("top_k", default_top_k)
    user = request["user_id"]
    user_id = user if isinstance(user, str) else None
    query = _query_text(request.get("query"))
    if query is not None and (hidden := rules.asked(query, user_id)) != query:
        request["query"], changed = hidden, True
    options = request.get("options")
    if isinstance(options, list):
        choices = [rules.asked(option, user_id) if isinstance(option, str) else option
                   for option in cast(list[object], options)]
        if choices != options:
            request["options"], changed = choices, True
    if not changed:
        return body
    return json.dumps(request).encode("ascii")


def normalize_statement(body: bytes, *, rules: Rules, store: Stored | None = None,
                        fields: Sequence[str] = ("statement",)) -> bytes:
    """The body of a forget by statement, or of the read of a message for a request to forget,
    with the values in its text ``fields`` hidden as a forget reads them (``Rules.stated``, for
    the body's ``user_id`` and what the ``store`` holds of that user). A body nothing changes
    keeps its bytes; malformed bodies are unchanged."""
    request = _object(body)
    if request is None:
        return body
    user = request.get("user_id")
    owner = user if isinstance(user, str) else None
    hidden = {**request, **{field: rules.stated(text, owner, store) for field in fields
                            if isinstance(text := request.get(field), str)}}
    if hidden == request:
        return body
    return json.dumps(hidden).encode("ascii")
