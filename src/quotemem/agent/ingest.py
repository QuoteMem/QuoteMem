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
  service that keeps privacy data (``QUOTEMEM_PRIVACY_DATA=keep``, `AddSecrets`) stores them
  as sent and registers their values (``quotemem.agent.secret_registry``), and a service that
  does not keep them hides every secret either detector finds, and every value it registered
  earlier, in every Add, whatever its client declared (an unlabelled card or ID number
  included; ``AgentGateway._add_secrets``). With the privacy-data setting off, each email
  address and phone number of a message is replaced by its redaction
  (``agent.pii.redact_pii``) too. Words said before a forget of a kept value and saved after
  it are hidden by the store when it orders them, not here, so normalization stays a
  function of the body;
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
text parts read as the contract reads them, joined in order) and answer choices, and a
forget's statement, are hidden by one function (`SearchQueries`): with the setting off,
before the Search ranks them or anything is sent to a model provider (their email
addresses and phone numbers too); in either position of the setting, in the ``recall`` row
the Search writes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final, cast

from quotemem.agent.pii import redact_pii
from quotemem.agent.secrets import (
    Registered,
    SecretMatcher,
    mask_across,
    registrations,
)
from quotemem.core.extraction_policy import SelfIdentityRule
from quotemem.core.ingestion_limits import MAX_ADD_UTF8_BYTES
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL
from quotemem.core.time_zone import valid_utc_offset
from quotemem.ingestion.boundary import recognized_credential_value_spans

REDACTION: Final = "[redacted credential]"
DROPPED_ROLES: Final = frozenset({MESSAGE_ROLE_TOOL, "function"})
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
    redacted_pii: int = 0
    """Email addresses and phone numbers redacted (the privacy-data setting off)."""
    dropped_messages: int = 0
    dropped_user_speakers: int = 0
    """User messages whose speaker metadata was dropped (`USER_SPEAKER_FIELDS`)."""
    scaled_timestamps: int = 0
    parsed_timestamps: int = 0
    derived_request_id: bool = False
    defaults: list[str] = field(default_factory=lambda: [])


def redact_credentials(text: str) -> tuple[str, int]:
    """Replace each recognized credential's value; overlapping spans merge. A labeled form
    ("password: x", "my password is x") keeps its label and separator, so what the message
    says of the credential ("old password: [redacted credential] no longer works") still
    reads.

    Returns:
        The text and the number of merged spans replaced.
    """
    data = text.encode("utf-8", errors="surrogatepass")
    spans = sorted((start, end) for _, start, end in recognized_credential_value_spans(data))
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
class SearchQueries:
    """How a Search hides the values in its query and answer choices
    (``QUOTEMEM_PRIVACY_DATA``), as an Add hides them in its messages.

    Attributes:
        keep: The service keeps privacy data: a Search ranks with its query as sent, so it finds
            a kept value by its characters, and the provider routes put a placeholder in
            place of each recognized or registered value (``agent.routing``).
        matcher: The registered values of a store that keeps or kept secrets, of one user,
            forgotten ones too; None for a store that never kept any (the detector alone).
    """

    keep: bool = False
    matcher: Callable[[str | None], SecretMatcher] | None = None

    def searched(self, text: str, user_id: str | None) -> str:
        """What a Search ranks with and sends to the embedding provider.

        With the setting keep, ``text`` as sent. With it off, ``text`` as its ``recall`` row
        keeps it (`recorded`), from every client: the wire copy never shows more than the
        stored one, and a Search by a hidden value finds nothing.
        """
        if self.keep:
            return text
        return self.recorded(text, user_id)

    def stated(self, text: str, user_id: str | None) -> str:
        """What a forget by statement reads: as `searched`, but with the switch off in a store
        that kept secrets, a value the store registered (``matcher`` without the detector)
        stays as said, every other value hidden. The forget must find that value in the
        memories still holding it, and every provider route of such a store puts a
        placeholder in its place (``agent.routing``), so no provider receives it. Each email
        address and phone number is redacted, as an Add's are: the statement is stored with
        the forget, and a forget by meaning still finds what said one."""
        if self.keep:
            return text
        if self.matcher is None:
            return self._hidden(text, user_id, (), pii=True)
        registered = replace(self.matcher(user_id), detect=False).spans(text)
        return self._hidden(text, user_id, [(start, end) for _, start, end in registered],
                            pii=True)

    def recorded(self, text: str, user_id: str | None) -> str:
        """What a Search's ``recall`` row keeps: ``text`` with every value either detector
        finds, every registered value and every credential the service's own detector
        recognizes hidden, in either position of the setting, and with it off each email
        address and phone number redacted (``agent.pii.redact_pii``) after them.

        Both detectors read ``text`` as sent and their spans are hidden together, once: a
        placeholder is never read again as a value. A span reaching into a placeholder the
        text already holds (`REDACTION`, a client's redaction) is left as it is, so a
        recorded text is recorded unchanged."""
        return self._hidden(text, user_id, (), pii=not self.keep)

    def _hidden(self, text: str, user_id: str | None,
                kept: Sequence[tuple[int, int]], *, pii: bool = False) -> str:
        """``text`` with every value either detector finds hidden once (`recorded`), but the
        ``kept`` character ranges, which stay as said as a placeholder does; with ``pii``,
        then each email address and phone number redacted."""
        spans = [(start, end) for _, start, end in self._matcher(user_id).spans(text)]
        data = text.encode("utf-8", errors="surrogatepass")

        def at(offset: int) -> int:
            return len(data[:offset].decode("utf-8", errors="surrogatepass"))

        spans.extend((at(start), at(end))
                     for _, start, end in recognized_credential_value_spans(data))
        # A span holding a kept value stays whole.
        spans = [(start, end) for start, end in spans
                 if not any(start < high and low < end for low, high in kept)]
        held: list[tuple[int, int]] = []
        found = text.find(REDACTION)
        while found >= 0:
            held.append((found, found + len(REDACTION)))
            found = text.find(REDACTION, found + len(REDACTION))
        pieces_of: list[tuple[int, int]] = []
        for start, end in spans:
            # A span less the placeholders it reaches into: a placeholder is no value.
            for low, high in held:
                if start < high and low < end:
                    if start < low and text[start:low].strip():
                        pieces_of.append((start, low))
                    start = max(start, high)
            if start < end and text[start:end].strip():
                pieces_of.append((start, end))
        hidden: list[list[int]] = []
        for start, end in sorted(pieces_of):
            if hidden and start <= hidden[-1][1]:
                hidden[-1][1] = max(hidden[-1][1], end)
            else:
                hidden.append([start, end])
        pieces: list[str] = []
        cursor = 0
        for start, end in hidden:
            pieces.extend((text[cursor:start], REDACTION))
            cursor = end
        pieces.append(text[cursor:])
        joined = "".join(pieces)
        return redact_pii(joined)[0] if pii else joined

    def _matcher(self, user_id: str | None) -> SecretMatcher:
        return SecretMatcher() if self.matcher is None else self.matcher(user_id)


@dataclass(frozen=True)
class AddSecrets:
    """How one Add treats secrets (``QUOTEMEM_PRIVACY_DATA``).

    Attributes:
        keep: Store them as sent; their values are returned for registration.
        mask: Hide every span this matcher finds, across messages, instead of the
            service's own redaction: a request declared unredacted reaching a service that
            does not keep secrets.
    """

    keep: bool = False
    mask: SecretMatcher | None = None


def _redact_field(fields: dict[str, Any], name: str) -> int:
    """Redact the email addresses and phone numbers of one text field (`redact_pii`); how many."""
    text = fields.get(name)
    if not isinstance(text, str):
        return 0
    fields[name], count = redact_pii(text)
    return count


def _utf8_size(texts: Iterable[str]) -> int:
    """The UTF-8 size of ``texts`` together, as the core measures an Add."""
    return sum(len(text.encode("utf-8", errors="surrogatepass")) for text in texts)


def _secret_contents(messages: list[Any], secrets: AddSecrets, notes: IngestNotes,
                     registered: list[Registered] | None) -> None:
    """Apply ``secrets`` to every message's text, read together across messages.

    The result depends on the body alone: words said before a forget of a value and saved
    after it are hidden by the store when it orders them (``core.forgotten_values``), not
    here, so an Add sent again normalizes to the same bytes.

    The core's size bound (``MAX_ADD_UTF8_BYTES``) applies to the texts as they leave here,
    after hiding: an Add that hiding brings under it is accepted. The hidden texts always
    leave here, also when hiding makes them longer than the bound (a placeholder can be
    longer than the value it hides): the core then refuses the Add with its values hidden,
    and none of them is counted or registered. An Add over twice the bound is left as sent
    unread, which bounds the matching work of one Add; the core refuses it as well."""
    texts: list[tuple[int, dict[str, Any], str]] = [
        (ordinal, fields, fields["content"]) for ordinal, fields in enumerate(messages)
        if isinstance(fields, dict) and isinstance(cast(dict[str, Any], fields).get("content"),
                                                   str)
    ]
    if _utf8_size(text for _, _, text in texts) > _MATCHED_UP_TO:
        return
    sent = [text for _, _, text in texts]
    redacted = 0
    final: list[str] = []
    if secrets.mask is not None:
        final = mask_across(sent, secrets.mask)
        redacted += sum(after.count(REDACTION) - before.count(REDACTION)
                        for before, after in zip(sent, final, strict=True))
    elif secrets.keep:
        final = sent
    else:
        for text in sent:
            text, count = redact_credentials(text)
            redacted += count
            final.append(text)
    for (_, fields, _), text in zip(texts, final, strict=True):
        fields["content"] = text
    if _utf8_size(final) > MAX_ADD_UTF8_BYTES:
        return
    notes.redacted_spans += redacted
    if registered is not None and secrets.mask is None:
        ordinals = [ordinal for ordinal, _, _ in texts]
        for entry in registrations(sent):
            registered.append(Registered(entry.kind, entry.values, tuple(
                (value, ordinals[index], start, end)
                for value, index, start, end in entry.places)))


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


def derive_request_id(user_id: object, session_id: object, messages: object) -> str:
    """A deterministic request id for one capture."""
    digest = hashlib.sha256(json.dumps(
        {"user_id": user_id, "session_id": session_id, "messages": messages},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8", errors="surrogatepass")).hexdigest()
    return "agent-" + digest[:40]


def normalize_add(
    body: bytes, *, default_user_id: str, self_identity: SelfIdentityRule | None = None,
    secrets: AddSecrets | None = None, registered: list[Registered] | None = None,
    pii: bool = False, imported: bool = False,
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
        registered: Filled with what each secret found registers when ``secrets.keep``
            (``secrets.Registered``: its value and long cuts, and a short value's places by
            message ordinal; never logged).
        imported: Preserve the provenance of undated history across queue retries.
        pii: Redact each email address and phone number of every message's text and speaker
            name (``agent.pii``, `redact_pii`): the privacy-data setting is off.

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
        if fields.get("role") in DROPPED_ROLES and not (
            fields["role"] == MESSAGE_ROLE_TOOL and request.get("include_tool_output") is True
        ):
            notes.dropped_messages += 1
            continue
        if "content" in fields:
            content = _text(fields["content"])
            if isinstance(content, str) and secrets is None:
                content, count = redact_credentials(content)
                notes.redacted_spans += count
            fields["content"] = content
        if imported and fields.get("timestamp") is None:
            fields["undated_import"] = True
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
    if pii:
        for message in messages:
            if not isinstance(message, dict):
                continue
            fields = cast(dict[str, Any], message)
            # The words and the name a message is said under are stored; its participant
            # identity is an opaque id, not personal data.
            notes.redacted_pii += _redact_field(fields, "content")
            notes.redacted_pii += _redact_field(fields, "speaker")
    request["messages"] = messages
    if request.get("request_id") in (None, ""):
        request["request_id"] = derive_request_id(
            request["user_id"], request["session_id"], messages,
        )
        notes.derived_request_id = True
    return json.dumps(request).encode("ascii"), notes


def _object(body: bytes) -> dict[str, Any] | None:
    """``body`` as the strict contract reads a JSON object (UTF-8, no duplicate field), or
    None for any other body."""

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return fields

    try:
        raw: object = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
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
                     queries: SearchQueries | None = None) -> bytes:
    """Fill a Search body's missing ``user_id`` and ``top_k`` and, with ``queries``, hide
    the values in its query and answer choices (`SearchQueries.searched`); a query of text
    parts whose joined text has a value to hide is sent on as that text, hidden. A body
    nothing changes keeps its bytes; malformed bodies are unchanged."""
    request = _object(body)
    if request is None:
        return body
    changed = "user_id" not in request or "top_k" not in request
    request.setdefault("user_id", default_user_id)
    request.setdefault("top_k", default_top_k)
    if queries is not None:
        user = request["user_id"]
        user_id = user if isinstance(user, str) else None
        query = _query_text(request.get("query"))
        if query is not None and (hidden := queries.searched(query, user_id)) != query:
            request["query"], changed = hidden, True
        options = request.get("options")
        if isinstance(options, list):
            choices = [queries.searched(option, user_id) if isinstance(option, str) else option
                       for option in cast(list[object], options)]
            if choices != options:
                request["options"], changed = choices, True
    if not changed:
        return body
    return json.dumps(request).encode("ascii")


def normalize_statement(body: bytes, *, queries: SearchQueries) -> bytes:
    """A forget by statement's body with the values in its ``statement`` hidden as a forget
    reads them (`SearchQueries.stated`, for the body's ``user_id``). A body nothing changes
    keeps its bytes; malformed bodies are unchanged."""
    request = _object(body)
    if request is None or not isinstance(statement := request.get("statement"), str):
        return body
    user = request.get("user_id")
    hidden = queries.stated(statement, user if isinstance(user, str) else None)
    if hidden == statement:
        return body
    return json.dumps({**request, "statement": hidden}).encode("ascii")


def normalize_read(body: bytes, *, queries: SearchQueries) -> bytes:
    """A forget read's body with the values in its ``text`` and ``previous`` hidden as a Search
    query's are (`SearchQueries.searched`, for the body's ``user_id``). A body nothing changes
    keeps its bytes; malformed bodies are unchanged."""
    request = _object(body)
    if request is None:
        return body
    user = request.get("user_id")
    owner = user if isinstance(user, str) else None
    text, previous = request.get("text"), request.get("previous")
    hidden = {**request}
    if isinstance(text, str):
        hidden["text"] = queries.searched(text, owner)
    if isinstance(previous, str):
        hidden["previous"] = queries.searched(previous, owner)
    if hidden == request:
        return body
    return json.dumps(hidden).encode("ascii")
