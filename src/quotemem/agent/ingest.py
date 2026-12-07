"""Normalize ordinary agent chat input before the strict bench wire contract reads it.

The bench contract was written for a benchmark platform that always sends complete,
well-formed requests. A plugin capturing live chat sends what the chat has. Every
rule here is a pure function of the request body, so a retried capture produces the
identical normalized request and keeps Add idempotent:

- ``user_id`` defaults to the service's default user and ``session_id`` to
  ``default``;
- a missing ``request_id`` is derived from the user, session and normalized
  messages (``agent-`` and 40 hex digits);
- ``tool`` and ``function`` messages are dropped: tool output is not the user's
  conversation;
- in a store with the ``user-role-v1`` self-identity rule (the ``agent`` Add mode) a
  ``user`` message is the user's own words, so its ``speaker`` and
  ``source_participant`` are dropped (`USER_SPEAKER_FIELDS`): that mode remembers one
  person, the authenticated user, and its first-person facts and updates bind to that
  user. Another person's words go in the content with a line label
  (``Alice: I moved to Lisbon.``). An ``assistant`` message keeps its speaker. The
  ``full`` and ``lean-local`` Add modes keep the speaker metadata of every message;
- text-part arrays are joined, and credential spans that the code-owned detector
  recognizes are replaced by ``[redacted credential]`` instead of storing them (the
  bench profile stores them verbatim, the product profile rejects the whole Add). A
  service that keeps secrets (``QUOTEMEM_KEEP_SECRETS``, `AddSecrets`) stores them as
  sent and registers their values (``quotemem.agent.secret_registry``); in a store that
  kept secrets, words said before a forget of a value and saved after it have that value
  hidden; and a service that does not keep secrets hides every secret either detector
  finds in a request whose client declares it unredacted;
- timestamps in seconds become milliseconds, and ISO 8601 strings become Unix
  milliseconds (UTC when they carry no offset). A nonzero offset of whole minutes
  that an ISO 8601 string carries (a trailing ``+08:00``) becomes the message's
  ``utc_offset_minutes`` unless the message states one, so its relative dates are
  read on the sender's clock. Missing timestamps stay missing:
  stamping the receive time would make a retry differ from its first attempt, so
  the client stamps each message when it captures it.

Search gets the default user and ``top_k`` when they are absent. Malformed bodies
are forwarded untouched, so the strict contract reports them as before.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, cast

from quotemem.agent.secrets import (
    SecretMatcher,
    ValueKey,
    mask_across,
    match_tokens,
    secret_spans_across,
    span_values,
    value_if,
)
from quotemem.core.extraction_policy import SelfIdentityRule
from quotemem.core.ingestion_limits import MAX_ADD_UTF8_BYTES
from quotemem.core.time_zone import valid_utc_offset
from quotemem.ingestion.boundary import recognized_credential_spans

REDACTION: Final = "[redacted credential]"
DROPPED_ROLES: Final = frozenset({"tool", "function"})
USER_SPEAKER_FIELDS: Final = ("speaker", "source_participant")
"""Speaker metadata a ``user`` message does not carry under the ``user-role-v1`` rule:
the service would read it as another person's turn, not the authenticated user's."""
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
    dropped_messages: int = 0
    dropped_user_speakers: int = 0
    """User messages whose speaker metadata was dropped (`USER_SPEAKER_FIELDS`)."""
    scaled_timestamps: int = 0
    parsed_timestamps: int = 0
    derived_request_id: bool = False
    defaults: list[str] = field(default_factory=lambda: [])


def redact_credentials(text: str) -> tuple[str, int]:
    """Replace each recognized credential span; overlapping spans merge.

    Returns:
        The text and the number of merged spans replaced.
    """
    data = text.encode("utf-8", errors="surrogatepass")
    spans = sorted((start, end) for _, start, end in recognized_credential_spans(data))
    if not spans:
        return text, 0
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    pieces: list[bytes] = []
    cursor = 0
    for start, end in merged:
        pieces.extend((data[cursor:start], REDACTION.encode()))
        cursor = end
    pieces.append(data[cursor:])
    return b"".join(pieces).decode("utf-8", errors="surrogatepass"), len(merged)


@dataclass(frozen=True)
class AddSecrets:
    """How one Add treats secrets (``QUOTEMEM_KEEP_SECRETS``).

    Attributes:
        keep: Store them as sent; their values are returned for registration.
        mask: Hide every span this matcher finds, across messages, instead of the
            service's own redaction: a request declared unredacted reaching a service that
            does not keep secrets.
        key: The registry's digest key, for ``forgotten``.
        forgotten: Each forgotten value's digest and when it was forgotten: a message
            stamped before that time has the value hidden (a late batch).
    """

    keep: bool = False
    mask: SecretMatcher | None = None
    key: ValueKey | None = None
    forgotten: Mapping[str, int] = field(default_factory=dict[str, int])


def _late(text: str, at: object, secrets: AddSecrets) -> tuple[str, int]:
    """``text`` with the values forgotten after ``at`` hidden, and how many were."""
    key = secrets.key
    if key is None or not secrets.forgotten or type(at) is not int:
        return text, 0
    said: int = at

    def forgotten_since(value: str) -> bool:
        forgotten = secrets.forgotten.get(key.digest(value))
        return forgotten is not None and said < forgotten

    spans: list[tuple[int, int]] = []
    for start, end in match_tokens(text):
        if value_if(text[start:end], forgotten_since) is not None and not any(
                low <= start and end <= high for low, high in spans):
            spans = [(low, high) for low, high in spans if not (start <= low and high <= end)]
            spans.append((start, end))
    if not spans:
        return text, 0
    pieces: list[str] = []
    cursor = 0
    for start, end in sorted(spans):
        pieces.extend((text[cursor:start], REDACTION))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), len(spans)


def _utf8_size(texts: Iterable[str]) -> int:
    """The UTF-8 size of ``texts`` together, as the core measures an Add."""
    return sum(len(text.encode("utf-8", errors="surrogatepass")) for text in texts)


def _secret_contents(messages: list[Any], secrets: AddSecrets, notes: IngestNotes,
                     registered: list[tuple[str, str]] | None) -> None:
    """Apply ``secrets`` to every message's text, read together across messages.

    The core's size bound (``MAX_ADD_UTF8_BYTES``) applies to the texts as they leave here,
    after hiding: an Add that hiding brings under it is accepted. The hidden texts always
    leave here, also when hiding makes them longer than the bound (a placeholder can be
    longer than the value it hides): the core then refuses the Add with its values hidden,
    and none of them is counted or registered. An Add over twice the bound is left as sent
    unread, which bounds the matching work of one Add; the core refuses it as well."""
    texts: list[tuple[dict[str, Any], str]] = [
        (fields, fields["content"]) for fields in messages
        if isinstance(fields, dict) and isinstance(cast(dict[str, Any], fields).get("content"),
                                                   str)
    ]
    if _utf8_size(text for _, text in texts) > _MATCHED_UP_TO:
        return
    redacted = 0
    late: list[str] = []
    for fields, text in texts:
        text, count = _late(text, fields.get("timestamp"), secrets)
        redacted += count
        late.append(text)
    final: list[str] = []
    if secrets.mask is not None:
        final = mask_across(late, secrets.mask)
        redacted += sum(after.count(REDACTION) - before.count(REDACTION)
                        for before, after in zip(late, final, strict=True))
    elif secrets.keep:
        final = late
    else:
        for text in late:
            text, count = redact_credentials(text)
            redacted += count
            final.append(text)
    for (fields, _), text in zip(texts, final, strict=True):
        fields["content"] = text
    if _utf8_size(final) > MAX_ADD_UTF8_BYTES:
        return
    notes.redacted_spans += redacted
    if registered is not None and secrets.mask is None:
        for text, spans in zip(late, secret_spans_across(late), strict=True):
            for found in span_values(text, spans):
                if found not in registered:
                    registered.append(found)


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
        notes.parsed_timestamps += 1
        minutes, rest = divmod(0 if stated is None else int(stated.total_seconds()), 60)
        offset = minutes if not rest and minutes and valid_utc_offset(minutes) else None
        return round(moment.timestamp() * 1000), offset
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


def derive_request_id(user_id: object, session_id: object, messages: object) -> str:
    """A deterministic request id for one capture."""
    digest = hashlib.sha256(json.dumps(
        {"user_id": user_id, "session_id": session_id, "messages": messages},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8", errors="surrogatepass")).hexdigest()
    return "agent-" + digest[:40]


def normalize_add(
    body: bytes, *, default_user_id: str, self_identity: SelfIdentityRule | None = None,
    secrets: AddSecrets | None = None, registered: list[tuple[str, str]] | None = None,
) -> tuple[bytes, IngestNotes]:
    """Normalize one Add body.

    Args:
        body: The HTTP body as received.
        default_user_id: The user of a request that names none.
        self_identity: The store's self-identity rule (``ProviderConfig.self_identity``).
            Under ``user-role-v1`` a user message's speaker metadata is dropped; None
            keeps it.
        secrets: How secrets are treated (`AddSecrets`); None redacts the recognized
            credentials, as a service that never kept secrets does.
        registered: Filled with the (kind, normalized value) of each secret found when
            ``secrets.keep`` (never logged).

    Returns:
        The body to forward and what changed; the original bytes when it is not a
        JSON object with a ``messages`` array.
    """
    notes = IngestNotes()
    try:
        raw: object = json.loads(body)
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
        if fields.get("role") in DROPPED_ROLES:
            notes.dropped_messages += 1
            continue
        if "content" in fields:
            content = _text(fields["content"])
            if isinstance(content, str) and secrets is None:
                content, count = redact_credentials(content)
                notes.redacted_spans += count
            fields["content"] = content
        if "timestamp" in fields:
            fields["timestamp"], offset = _timestamp(fields["timestamp"], notes)
            if offset is not None and fields.get("utc_offset_minutes") is None:
                fields["utc_offset_minutes"] = offset
        if self_identity == "user-role-v1" and fields.get("role") == "user" and any(
                key in fields for key in USER_SPEAKER_FIELDS):
            for key in USER_SPEAKER_FIELDS:
                fields.pop(key, None)
            notes.dropped_user_speakers += 1
        messages.append(fields)
    if secrets is not None:
        _secret_contents(messages, secrets, notes, registered if secrets.keep else None)
    request["messages"] = messages
    if request.get("request_id") in (None, ""):
        request["request_id"] = derive_request_id(
            request["user_id"], request["session_id"], messages,
        )
        notes.derived_request_id = True
    return json.dumps(request).encode("ascii"), notes


def normalize_search(body: bytes, *, default_user_id: str, default_top_k: int) -> bytes:
    """Fill a Search body's missing ``user_id`` and ``top_k``; other bodies are unchanged."""
    try:
        raw: object = json.loads(body)
    except (ValueError, RecursionError):
        return body
    if not isinstance(raw, dict):
        return body
    request = cast(dict[str, Any], raw)
    if "user_id" in request and "top_k" in request:
        return body
    request.setdefault("user_id", default_user_id)
    request.setdefault("top_k", default_top_k)
    return json.dumps(request).encode("ascii")
