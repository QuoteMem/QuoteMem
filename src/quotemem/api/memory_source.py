"""One user's original messages, for the console's original-text view: ``POST /memory/sessions``
and ``POST /memory/messages``.

The store keeps every message of every Add as Evidence parts. `SourceReading` reads them at
the same registered Search pin as the memory list (`quotemem.api.memory_list`), with the
listing's forget machinery, and answers in two routes:

- ``/memory/sessions``: the user's conversations (one per ``session_id`` the client sent)
  that still show a message, each with its first words (``preview``), the first and last
  said time of a message it shows (of one that says no time, when the service received its
  messages, and ``time_basis`` tells it), its message count, the listed memories that quote it
  and the tools that saved them or it. The
  session id is a label the client chose that may hold words a forget took and no reading
  can withhold, so it is never returned or matched: each conversation is opened and paged
  by an opaque ``conversation`` handle (a keyed digest of the session id). Newest last
  message first, then the handle; the cursor is the last listed conversation's time and
  handle. ``query`` keeps the conversations whose rendered text holds it, read through
  `quotemem.core.statement.folded` (NFKC, case folded).
- ``/memory/messages``: one conversation's messages in order (the order of the message's
  first part: said or received time, commit, ordinal, then the request id), opened by its
  ``conversation`` handle (never by the session id), by a listed memory (``memory_id``: the
  conversation of its first shown quote) or by one message part (``evidence_id``, the id of a
  Search "message" hit). Each message is rendered only through ``Readability.render_masked``.
  A page cursor names a message by a keyed digest of its first part's id (bound under the
  store's key), found again by scanning the conversation inside the pinned read: it carries no
  time, id, request id or order of a message that may be withheld (a part id is a ULID, which
  encodes when the service stored the message).

What a message shows, and never shows:

- A part shows only when it passes ``p_src`` (active, indexed, unexpired, in the exact
  scope). A message still being processed (a part not indexed yet) is ``processing`` and
  carries no text; while any part of it is withheld (every part, while a forget is accepted)
  it is ``withheld`` instead. A message nothing of which can be shown (every part withheld)
  is ``withheld``: one marker, with no role, speaker or time. A withheld message gives a
  conversation no time either, and a conversation that shows no message is not listed.
- A message the person deleted, or one of a life of the user that a deletion ended, is no
  message of the conversation: it leaves no marker and is not counted.
- Bytes a forget withheld are never rendered: each run of unreadable bytes is one withheld
  piece, so after the scrub no fill character is ever sent.
- The erasure and review gates apply here and in Search. A pending candidate holds its
  whole part. Once a part is readable, its remaining text needs no embedding to be shown.
- While a forget of the user is accepted and not yet erased (`quotemem.store.erasure_gate`),
  every message is withheld: until its run has read the scope, no reader knows which other
  sentences restate what it takes (an assistant echoing the fact), so none is shown. The
  conversation list then says so (``pending_forget``), so a client does not present the
  history as empty. A forget accepted while the answer is built makes it build again.
- The memories named are those the memory list shows, less any that Search hides. A piece
  names the memories whose readable quotes cover it, so a view highlights only text it
  already shows; a memory's statement is its delivery projection's, as in the list.
- Indexing lets the text show. Only a released Add result settles whether it was read.
  A waiting part still needs another reading. A review link needs an open decision.

Every field of an answer (text, previews, tool labels, handles, cursors, times, ids, filter
matches) is made by one function, `project`, inside the guarded pinned read, from the
rendered view and the final mask (the stored-text rule of the service's one projection,
``agent.privacy_projection``, which every answer also passes at its delivery), so a privacy
commit that revokes the pin fails the read instead of releasing withdrawn bytes. Each answer
carries the view mark it was read under (`quotemem.api.memory_graph.view_mark`, as
``view_mark``) and, beside the body (`SourceAnswer`), that mark, the first time a part it
read expires and the user's review version: the gateway delivers it only while the mark, the
version and the mask are unchanged and before that time, and reads it again otherwise.
Nothing else of the store is read: no tombstone, sealed byte, candidate, run, artifact,
judge record or vector reaches an answer. A user the store has never seen has no
conversations and is not registered.

The text a message sends is split into pieces rather than carrying offsets, so the mask can
rewrite the text without breaking a highlight.

Cost: every read takes the scope's agent listing (`agent_listing`) and its hidden parts
(`Hiding.withheld_parts`) over all of the user's memories and Evidence, and renders each message it
reads once. The root's recall cache keeps both, under every input of the forget rules, until
the root changes or what Search hides of it does. The conversation list renders every
message of the user (for its times, previews and the query). `SourceCache` keeps the last
list rendered, before any mask, so the next page and each query keystroke render nothing
again while nothing changed: it is kept under the pinned root, the view mark, what Search
hides of that root (`quotemem.api.bench_search.Hiding.identity`) and the process privacy
epoch (`quotemem.core.privacy_epoch`), and not while a forget withholds anything or a message
shows on the early check alone. What Search hides is gathered for each read, so a message
stored or reviewed since changes the key. It answers only a read made before the first part
it read expires (a source reaching its deadline changes what shows without a commit), and
for at most `SOURCE_CACHE_TTL_MS`, since statuses move with the clock. A read with any other
key drops the kept list, and every forget, forget confirmation and user deletion clears it,
so forgotten text does not stay in the process. A page masks only what it reads: the query is
matched in list order until the page and one more conversation are found, and only the
page's previews are cut.
"""

from __future__ import annotations

import base64
import binascii
import json
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from typing import Annotated, Final, Literal, Self, cast

from pydantic import ConfigDict, Field, field_validator, model_validator

from quotemem.api.bench_search import (
    Hiding,
    ShadowKey,
    quote_speakers,
    review_version,
    scope_hiding,
)
from quotemem.api.memory_graph import ViewMark, mark_digest, view_mark
from quotemem.api.memory_neighbourhood import (
    MAX_NEIGHBOURS,
    NOT_FOUND,
    USER_KIND,
    USER_NAME,
    ChangeNeighbourV1,
    MemoryNeighbourhoodRequestV1,
    MemoryNeighbourhoodV1,
    MessageNeighbourV1,
    NeighbourConversationV1,
    NeighbourSubjectV1,
    SubjectNeighbourV1,
)
from quotemem.core import privacy_epoch
from quotemem.core.add_read_view import span_sigma
from quotemem.core.delivery import delivery_projections
from quotemem.core.entities import QuoteSpanV1, taken_whole
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_state import CONVERSATION_PURPOSE
from quotemem.core.identity import scope_id
from quotemem.core.query import ReturnedMemoryV1, ScopeV1
from quotemem.core.readability import MaskedText, Readability
from quotemem.core.recall import ListedMemory
from quotemem.core.recall_agent import Status
from quotemem.core.recall_snapshot import RecallSnapshot, SourceRowV2
from quotemem.core.request_json import parsed
from quotemem.core.statement import folded
from quotemem.core.technical_types import ExternalId
from quotemem.core.tool_names import NameCheck, shown_tool, unchecked
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.publication.add_items import item_key, item_ref
from quotemem.store.add_outcome import source_adds
from quotemem.store.add_review import open_reviews, tool_of
from quotemem.store.metadata import StrictModel
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer

MAX_SESSION_LIMIT: Final = 200
DEFAULT_SESSION_LIMIT: Final = 50
MAX_MESSAGE_LIMIT: Final = 500
DEFAULT_MESSAGE_LIMIT: Final = 100
MAX_SPAN_BYTE: Final = 1_048_576
"""The last message byte a quote span may name (`QuoteSpanV1`)."""
MAX_QUERY: Final = 200
PREVIEW_CHARS: Final = 160
"""The most characters of text a conversation's preview holds."""
PREVIEW_MORE: Final = "\u2026"
"""Ends a preview cut short."""
SOURCE_CACHE_TTL_MS: Final = 60_000
"""How long a kept conversation list may answer again (`SourceCache`)."""
CURSOR_PURPOSE: Final = "source-message-cursor"
"""The purpose a message cursor's token is bound under (`_Reading.token`)."""
_PAGE_ATTEMPTS: Final = 3
"""How often an answer is built again because a forget was accepted while it was built."""

type MessageState = Literal["shown", "processing", "withheld"]
type MessageOrder = tuple[int, int, int, int, int, str, int]
"""A message's place in its conversation: its first part's σ, its request id and ordinal."""
type AddKey = tuple[str, str]
"""An Add's session id and request id."""


def conversation_handle(bind: Callable[[str, object], str], scope: ScopeV1,
                        session_id: str) -> str:
    """The same opaque conversation handle for a source page and a held item in this scope."""
    return str(bind(CONVERSATION_PURPOSE, [scope.scope_id, session_id]))


def _valid_user(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The user id must contain valid Unicode") from None
    return value


class HeldRequest(StrictModel):
    """A page of one user's unresolved restatement decisions."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    user_id: ExternalId
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    offset: Annotated[int, Field(ge=0)] = 0

    @property
    def scope(self) -> ScopeV1:
        """The exact user authorized for the read."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class HeldItem(StrictModel):
    """A supporting message in the newest contributing Add. No proposal or quoted words."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    item_ref: str
    said_at_ms: int | None
    conversation: str | None
    position: int
    tool: str
    reason_code: Literal["possible_restatement"] = "possible_restatement"
    reason: str = "Looks like something you asked to forget."


class HeldPage(StrictModel):
    """A count before paging, after visibility checks."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    total: int
    limit: int
    next_offset: int | None
    items: list[HeldItem]


def parse_held_request(body: bytes) -> HeldRequest:
    """Parse a held list request, rejecting bad pagination before reading the store."""
    return parsed(HeldRequest, body, "Held list")


class MemorySessionsRequestV1(StrictModel):
    """``POST /memory/sessions``: one page of a user's conversations; ``query`` keeps only the
    conversations whose shown text (or session id) holds it."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    limit: Annotated[int, Field(ge=1, le=MAX_SESSION_LIMIT)] = DEFAULT_SESSION_LIMIT
    cursor: Annotated[str | None, Field(max_length=2048)] = None
    query: Annotated[str | None, Field(min_length=1, max_length=MAX_QUERY, repr=False)] = None

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        return _valid_user(value)

    @field_validator("query")
    @classmethod
    def valid_query(cls, value: str | None) -> str | None:
        """Keep a query that is valid Unicode and holds more than spaces."""
        if value is not None and not folded(_valid_user(value)).strip():
            raise ValueError("The query holds no text")
        return value

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class MemoryMessagesRequestV1(StrictModel):
    """``POST /memory/messages``: one page of one conversation, named by exactly one of
    ``conversation`` (the opaque handle a listed conversation carries), ``memory_id`` or
    ``evidence_id``; ``cursor`` pages forward and ``before`` back, and only from a
    ``conversation``. The session id a tool sent opens nothing: it is a label that may hold
    forgotten words, and a lookup by it would confirm them."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    conversation: Annotated[str | None, Field(min_length=1, max_length=128)] = None
    memory_id: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    evidence_id: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    limit: Annotated[int, Field(ge=1, le=MAX_MESSAGE_LIMIT)] = DEFAULT_MESSAGE_LIMIT
    cursor: Annotated[str | None, Field(max_length=4096)] = None
    before: Annotated[str | None, Field(max_length=4096)] = None

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        return _valid_user(value)

    @model_validator(mode="after")
    def one_target(self) -> Self:
        """Require exactly one target, and paging only within a named conversation."""
        named = [value for value in (self.conversation, self.memory_id, self.evidence_id)
                 if value is not None]
        if len(named) != 1:
            raise ValueError("Name exactly one of conversation, memory_id or evidence_id")
        if self.cursor is not None and self.before is not None:
            raise ValueError("Page with cursor or before, not both")
        if self.conversation is None and (self.cursor is not None or self.before is not None):
            raise ValueError("Pages follow a conversation")
        return self

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class PreviewPieceV1(StrictModel):
    """One run of a conversation's preview: shown text, or a withheld run (``text`` null)."""

    model_config = ConfigDict(frozen=True)
    text: str | None
    withheld: bool

    @model_validator(mode="after")
    def text_or_withheld(self) -> Self:
        """A withheld piece carries no text."""
        if self.withheld != (self.text is None):
            raise ValueError("A piece is text or withheld")
        return self


class SourceSessionV1(StrictModel):
    """One conversation: its first words (``preview``: the first shown user message, else the
    first shown message, as the conversation renders it, cut to `PREVIEW_CHARS`), the first
    and last time of a message it shows (a withheld message gives no time), how many messages
    it holds (in any state), the listed memories quoting it and the tools whose Adds saved
    those memories, or itself in an import. ``time_basis``: whether the times are when messages
    were said or, as none of them says when it was, when they were received. ``conversation``
    is the opaque handle that opens and pages it; the session id the client sent is a label
    that may hold forgotten words, and is never returned."""

    model_config = ConfigDict(frozen=True)
    conversation: str
    preview: list[PreviewPieceV1]
    first_at_ms: int
    last_at_ms: int
    time_basis: Literal["said", "received"]
    messages: int
    memories: int
    memory_ids: list[str]
    tools: list[str]


class MemorySessionsV1(StrictModel):
    """``POST /memory/sessions`` response. ``pending_forget``: a forget of the user is accepted
    and not yet erased, so every message is withheld until it finishes and only a conversation
    with a message still being processed is listed; a client says so rather than showing an
    empty history. ``view_mark``: the user's view mark the answer was read under
    (`quotemem.api.memory_graph.view_mark`, the digest ``/memory/graph/mark`` answers)."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    sessions: list[SourceSessionV1]
    next_cursor: str | None
    pending_forget: bool
    view_mark: str | None


class MessagePieceV1(StrictModel):
    """One run of a shown message: text the listed ``memory_ids`` quote (none: plain text),
    or a withheld run (``text`` null)."""

    model_config = ConfigDict(frozen=True)
    text: str | None
    withheld: bool
    memory_ids: list[str]

    @model_validator(mode="after")
    def text_or_withheld(self) -> Self:
        """A withheld piece carries no text and names no memory."""
        if self.withheld != (self.text is None) or (self.withheld and self.memory_ids):
            raise ValueError("A piece is text or withheld")
        return self


class SourceMessageV1(StrictModel):
    """One message of a conversation (see the module docstring for ``state``)."""

    model_config = ConfigDict(frozen=True)
    position: int
    role: str | None
    speaker: str | None
    said_at_ms: int | None
    received_at_ms: int | None
    utc_offset_minutes: int | None
    state: MessageState
    pieces: list[MessagePieceV1]
    memory_ids: list[str]
    add_state: Literal["reading", "waiting", "held", "completed"] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    waiting_reason: str | None = Field(default=None, exclude_if=lambda value: value is None)


class MessageMemoryV1(StrictModel):
    """A listed memory a page names: its statement and status, as the memory list gives them."""

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    status: Status


class MessageFocusV1(StrictModel):
    """The message a page was opened on, and the memory that opened it."""

    model_config = ConfigDict(frozen=True)
    position: int
    memory_id: str | None


class MemoryMessagesV1(StrictModel):
    """``POST /memory/messages`` response: ``conversation`` is the opaque handle that pages
    it, ``view_mark`` the view mark the answer was read under (as `MemorySessionsV1`)."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    conversation: str
    total: int
    messages: list[SourceMessageV1]
    memories: list[MessageMemoryV1]
    next_cursor: str | None
    prev_cursor: str | None
    focus: MessageFocusV1 | None
    view_mark: str | None


def parse_sessions_request(body: bytes) -> MemorySessionsRequestV1:
    """Parse one ``/memory/sessions`` body; ``invalid_request`` for any it does not accept."""
    return parsed(MemorySessionsRequestV1, body, "Conversation list")


def parse_messages_request(body: bytes) -> MemoryMessagesRequestV1:
    """Parse one ``/memory/messages`` body; ``invalid_request`` for any it does not accept."""
    return parsed(MemoryMessagesRequestV1, body, "Conversation")


def _encode(value: list[object]) -> str:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode(cursor: str) -> list[object]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value: object = json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise QuoteMemError("invalid_request", "The cursor is invalid") from None
    if not isinstance(value, list):
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return cast(list[object], value)


def _whole(value: object) -> int:
    """One whole number of a cursor; ``invalid_request`` for anything else."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return value


def _text(value: object) -> str:
    """One string of a cursor; ``invalid_request`` for anything else."""
    if not isinstance(value, str):
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return value


def _session_key(cursor: str) -> tuple[int, str]:
    """The (last_at_ms, handle) place a conversation cursor names (`_Listed.key`)."""
    value = _decode(cursor)
    if len(value) != 2:
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return _whole(value[0]), _text(value[1])


def _message_key(cursor: str) -> str:
    """The token a message cursor carries (`_Reading.token`); resolved only by scanning the
    conversation inside the pinned read (`_Reading.position`)."""
    value = _decode(cursor)
    if len(value) != 1:
        raise QuoteMemError("invalid_request", "The cursor is invalid")
    return _text(value[0])


@dataclass(frozen=True, slots=True)
class _Range:
    """A withheld byte range of a rendered part."""

    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class _Part:
    """One Evidence part as the view renders it: the stored part, with every range the view
    withholds beside the forget's own (the whole part when it is withheld whole)."""

    object_id: str
    scope_kind: str
    scope_id: str
    state: str
    route_state: str
    expires_at: int | None
    session_id: str
    request_id: str
    ordinal: int
    part_no: int
    byte_start: int
    byte_end: int
    text: str
    withheld_spans: tuple[_Range, ...]

    @classmethod
    def of(cls, row: SourceRowV2, *, whole: bool) -> _Part:
        """``row`` as rendered; ``whole`` withholds every byte of it."""
        spans = (_Range(row.byte_start, row.byte_end),) if whole and row.byte_end > (
            row.byte_start) else tuple(_Range(span.byte_start, span.byte_end)
                                       for span in row.withheld_spans)
        return cls(row.object_id, row.scope_kind, row.scope_id, row.state, row.route_state,
                   row.expires_at, row.session_id, row.request_id, row.ordinal, row.part_no,
                   row.byte_start, row.byte_end, row.text, spans)


@dataclass(frozen=True, slots=True)
class _Message:
    """Every part of one message, by ``part_no``."""

    parts: tuple[SourceRowV2, ...]

    @property
    def order(self) -> MessageOrder:
        first = self.parts[0]
        return (*span_sigma(first, first.byte_start), first.request_id, first.ordinal)

    @property
    def at(self) -> int:
        """Its time: the first part's said time, else when the service received it."""
        return self.order[0]

    @property
    def said(self) -> bool:
        """Whether `at` is when it was said."""
        return self.parts[0].source_observed_at is not None

    @property
    def add(self) -> AddKey:
        """The Add that brought it."""
        return self.parts[0].session_id, self.parts[0].request_id


@dataclass(frozen=True, slots=True)
class _Whole:
    """A version quoting one whole message, to resolve the message's speaker."""

    quote_spans: tuple[QuoteSpanV1, ...]
    statement: str = ""
    support_groups: tuple[tuple[int, ...], ...] = ((0,),)


@dataclass(slots=True)
class _Reading:
    """What one pinned read of a scope shows of its messages."""

    root: RecallSnapshot
    scope: ScopeV1
    read: Readability
    now: int
    sessions: dict[str, list[_Message]]
    listed: dict[str, ListedMemory]
    quoted: dict[str, list[tuple[str, int, int]]]
    """By part: (memory id, byte start, byte end) of each readable quote of a listed memory."""
    hidden: frozenset[str]
    pending: bool
    """Whether an accepted forget not yet erased withholds every message."""
    bind: Callable[[str, object], str]
    """The store's keyed digest (`Writer.bind_content`), for message cursors."""
    orders: dict[str, list[MessageOrder]] = field(default_factory=lambda: dict[
        str, list[MessageOrder]]())
    rendered: dict[tuple[str, int], SourceMessageV1] = field(default_factory=lambda: dict[
        tuple[str, int], SourceMessageV1]())
    """Each message rendered so far, by (session id, position): one pin renders it once."""

    def messages(self, session_id: str) -> list[_Message]:
        """A listed conversation's messages; ``invalid_request`` for any other."""
        messages = self.sessions.get(session_id)
        if messages is None:
            raise QuoteMemError("invalid_request", "No such conversation")
        return messages

    def order(self, session_id: str) -> list[MessageOrder]:
        found = self.orders.get(session_id)
        if found is None:
            found = self.orders[session_id] = [message.order for message in
                                               self.messages(session_id)]
        return found

    @property
    def until(self) -> int | None:
        """The first time a part it read expires after it was read (None: none does): what
        it shows may change then without a commit."""
        return min((part.expires_at for messages in self.sessions.values()
                    for message in messages for part in message.parts
                    if part.expires_at is not None and part.expires_at > self.now), default=None)

    def handle(self, session_id: str) -> str:
        """The opaque handle a conversation is opened and paged by: a keyed digest of the
        scope and its session id. The session id is the client's label and may hold what a
        mask hides, so cursors carry this handle instead, and the console opens by it."""
        return conversation_handle(self.bind, self.scope, session_id)

    def session_of(self, handle: str) -> str:
        """The conversation ``handle`` names; ``invalid_request`` for one it does not."""
        for session in self.sessions:
            if self.handle(session) == handle:
                return session
        raise QuoteMemError("invalid_request", "No such conversation")

    def token(self, session_id: str, message: _Message) -> str:
        """The token a cursor names ``message`` by: a keyed digest of the scope, the
        conversation and the id of its first part. A part id is a ULID, whose leading bits are
        the time the service stored the message, so the id itself never leaves the read."""
        return str(self.bind(CURSOR_PURPOSE, [self.scope.scope_id, session_id,
                                              message.parts[0].object_id]))

    def cursor(self, session_id: str, message: _Message) -> str:
        """The cursor naming ``message``: its token, nothing of its time, id or order."""
        return _encode([self.token(session_id, message)])

    def position(self, session_id: str, token: str) -> int:
        """The position of the message a cursor's ``token`` names; ``invalid_request`` when
        the conversation holds none."""
        for index, message in enumerate(self.messages(session_id)):
            if self.token(session_id, message) == token:
                return index
        raise QuoteMemError("invalid_request", "The cursor is invalid")


def _pieces(masked: MaskedText, quoted: Mapping[str, Sequence[tuple[str, int, int]]],
            ) -> list[MessagePieceV1]:
    """The pieces of one rendered message: its readable runs, split where a listed memory's
    quote starts or ends, and one withheld piece for each marker between them."""
    pieces: list[MessagePieceV1] = []

    def add(text: str | None, memory_ids: list[str]) -> None:
        last = pieces[-1] if pieces else None
        if text is None:
            if last is None or not last.withheld:
                pieces.append(MessagePieceV1(text=None, withheld=True, memory_ids=[]))
            return
        if not text:
            return
        if last is not None and not last.withheld and last.memory_ids == memory_ids:
            assert last.text is not None
            pieces[-1] = MessagePieceV1(text=last.text + text, withheld=False,
                                        memory_ids=memory_ids)
            return
        pieces.append(MessagePieceV1(text=text, withheld=False, memory_ids=memory_ids))

    cursor = 0
    for segment in masked.segments:
        if segment.rendered_char_start > cursor:
            add(None, [])
        text = masked.text[segment.rendered_char_start:segment.rendered_char_end]
        raw = text.encode("utf-8")
        cuts = {0, len(text)}
        covering: list[tuple[str, int, int]] = []
        for memory_id, start, end in quoted.get(segment.evidence_id, ()):
            low, high = max(start, segment.msg_byte_start), min(end, segment.msg_byte_end)
            if low >= high:
                continue
            try:
                first = len(raw[:low - segment.msg_byte_start].decode("utf-8"))
                last = len(raw[:high - segment.msg_byte_start].decode("utf-8"))
            except UnicodeDecodeError:
                continue  # Not on a character boundary: no highlight, the text stays.
            cuts.update((first, last))
            covering.append((memory_id, first, last))
        for low, high in pairwise(sorted(cuts)):
            add(text[low:high], sorted({memory_id for memory_id, first, last in covering
                                        if first <= low and high <= last}))
        cursor = segment.rendered_char_end
    if cursor < len(masked.text):
        add(None, [])
    return pieces


def _masked_run(run: Sequence[MessagePieceV1], mask: Callable[[str], str],
                ) -> list[MessagePieceV1]:
    """One run of readable pieces masked as one text; one piece when the mask changed it."""
    joined = "".join(piece.text or "" for piece in run)
    masked = mask(joined)
    if masked == joined:
        return list(run)
    return [MessagePieceV1(text=masked, withheld=False, memory_ids=sorted({
        memory_id for piece in run for memory_id in piece.memory_ids}))]


def _runs(pieces: Sequence[MessagePieceV1]) -> tuple[str | None, ...]:
    """A rendered message's text as runs: each run of shown text joined, None for each
    withheld run between them."""
    runs: list[str | None] = []
    texts: list[str] = []
    for piece in pieces:
        if piece.text is not None:
            texts.append(piece.text)
            continue
        if texts:
            runs.append("".join(texts))
            texts = []
        runs.append(None)
    if texts:
        runs.append("".join(texts))
    return tuple(runs)


def _lead(messages: Sequence[SourceMessageV1]) -> int | None:
    """Prefer a user's first words over punctuation left after a redaction."""
    shown = [i for i, entry in enumerate(messages) if entry.state == "shown"]
    users = [i for i in shown if messages[i].role == USER_KIND]
    for index in users or shown:
        pieces = messages[index].pieces
        if not any(piece.withheld for piece in pieces) or any(
            char.isalnum() for piece in pieces for char in piece.text or ""
        ):
            return index
    return (users or shown)[0] if shown else None


def _preview(runs: Sequence[str | None]) -> list[PreviewPieceV1]:
    """A conversation's first words: the (masked) runs of its preview message, cut to
    `PREVIEW_CHARS` characters of text."""
    preview: list[PreviewPieceV1] = []
    room = PREVIEW_CHARS
    for run in runs:
        if run is None:
            preview.append(PreviewPieceV1(text=None, withheld=True))
            continue
        if not run:
            continue
        if len(run) > room:
            preview.append(PreviewPieceV1(text=run[:room].rstrip() + PREVIEW_MORE,
                                          withheld=False))
            break
        preview.append(PreviewPieceV1(text=run, withheld=False))
        room -= len(run)
        if not room:
            break
    return preview


@dataclass(frozen=True, slots=True)
class _Listed:
    """One listed conversation as a reading renders it, before any mask: all a page of the
    conversation list needs of it."""

    handle: str
    first_at_ms: int
    last_at_ms: int
    said: bool
    """Whether the times are said times, and not when its messages were received."""
    messages: int
    add: AddKey
    """The Add of the first message it shows."""
    memory_ids: tuple[str, ...]
    runs: tuple[tuple[str | None, ...], ...]
    """Each message's text as runs (`_runs`); a processing message has none."""
    lead: int | None
    """The message its preview reads: its first shown user message, else its first shown one;
    None when it shows no text."""

    @property
    def key(self) -> tuple[int, str]:
        """Its place in the list: newest last message first, then its handle (a cursor names
        this place)."""
        return -self.last_at_ms, self.handle


@dataclass(frozen=True, slots=True)
class _Listing:
    """A scope's listed conversations in list order, whether an accepted forget not yet
    erased withholds every message, and the first time a part it read expires after it was
    read (``until``, None: none expires), when what it shows may change without a commit."""

    sessions: tuple[_Listed, ...]
    pending: bool
    until: int | None


type SourceKey = tuple[str, tuple[int, str], ViewMark, tuple[object, ...] | None, int]
"""Scope id, the pinned root (its generation and identity), view mark, what Search hides of
that root (`quotemem.api.bench_search.Hiding.identity`) and process privacy epoch
(`quotemem.core.privacy_epoch`)."""


@dataclass(frozen=True, slots=True)
class _KeptListing:
    key: SourceKey
    listing: _Listing
    at_ms: int


class SourceCache:
    """The last conversation list rendered, read again under the same key (see the module
    docstring).

    Args:
        clock: Trusted wall clock in epoch milliseconds.
        ttl_ms: How long a kept list may answer.
    """

    def __init__(self, clock: Callable[[], int], ttl_ms: int = SOURCE_CACHE_TTL_MS) -> None:
        self._clock, self._ttl_ms = clock, ttl_ms
        self._lock = threading.Lock()
        self._kept: _KeptListing | None = None
        privacy_epoch.owned(self.clear)

    def get(self, key: SourceKey, now: int) -> _Listing | None:
        """Reuse a list from its query time up to the first expiry, for at most one
        minute of elapsed time. An older pin cannot evict a newer generation."""
        from time import monotonic_ns

        with self._lock:
            kept = self._kept
            if kept is None or key[1][0] < kept.key[1][0]:
                return None
            until = kept.listing.until
            if (kept.key != key or key[-1] != privacy_epoch.current()
                    or now < kept.at_ms or monotonic_ns() >= self._deadline_ns
                    or until is not None and now >= until):
                self._kept = None
                return None
            return kept.listing

    def put(self, key: SourceKey, listing: _Listing, *, now: int | None = None) -> None:
        """Keep the list read at query time ``now`` unless a newer generation won the race."""
        from time import monotonic_ns

        with self._lock:
            if key[-1] != privacy_epoch.current():
                return
            if self._kept is not None and key[1][0] < self._kept.key[1][0]:
                return
            self._deadline_ns = monotonic_ns() + self._ttl_ms * 1_000_000
            self._kept = _KeptListing(key, listing, self._clock() if now is None else now)

    def clear(self) -> None:
        """Drop the kept list (a forget, its confirmation or a user deletion)."""
        with self._lock:
            self._kept = None

    @property
    def keeps(self) -> bool:
        """Whether a list is kept."""
        with self._lock:
            return self._kept is not None


type ToolsOf = Callable[[Sequence[str], Sequence[AddKey]], Mapping[str | AddKey, str]]
"""The tool that saved each of some listed memories, by memory id, and the one each of some
Adds was imported from, as it is shown (`quotemem.core.tool_names.shown_tool`); what has no
record is left out."""


@dataclass(frozen=True, slots=True)
class SessionsView:
    """What one conversation list page is projected from: the scope's rendered conversations
    (unmasked), the page's place and its filter (`project`)."""

    listing: _Listing
    after: tuple[int, str] | None
    query: str | None
    """The filter, folded (`quotemem.core.statement.folded`)."""
    limit: int


@dataclass(frozen=True, slots=True)
class MessagesView:
    """What one conversation page is projected from: the page as rendered, unmasked, with
    no view mark (`project`)."""

    page: MemoryMessagesV1


@dataclass(frozen=True, slots=True)
class NeighbourhoodView:
    """What one memory's neighbourhood is projected from: the answer with its statements and
    subject names unmasked, and the runs of its conversation's preview message (`project`)."""

    answer: MemoryNeighbourhoodV1
    lead: tuple[str | None, ...]

    def projected(self, text: Callable[[str], str], label: Callable[[str], str]) -> bytes:
        """The answer with every statement masked by ``text``, each subject's name by
        ``label`` and the conversation's title cut from masked runs, as a preview is. The
        names are masked last: ``label`` may hide a name that shows a value ``text`` found
        (``PrivacySnapshot.read_masks``)."""
        answer = self.answer
        conversation = answer.conversation
        if conversation is not None:
            title = "".join(PREVIEW_MORE if piece.text is None else piece.text for piece in
                            _preview([None if run is None else text(run) for run in self.lead]))
            conversation = conversation.model_copy(update={"title": title})
        update: dict[str, object] = {
            "statement": text(answer.statement),
            "same_message": [entry.model_copy(update={"statement": text(entry.statement)})
                             for entry in answer.same_message],
            "same_subject": [entry.model_copy(update={"statement": text(entry.statement)})
                             for entry in answer.same_subject],
            "changes": [entry.model_copy(update={"statement": text(entry.statement)})
                        for entry in answer.changes],
            "conversation": conversation,
        }
        update["subjects"] = [subject.model_copy(update={"name": label(subject.name)})
                              for subject in answer.subjects]
        return answer.model_copy(update=update).model_dump_json().encode("utf-8")


@dataclass(frozen=True, slots=True)
class SourceAnswer:
    """One answer of a source route, built whole inside the pinned read (`project`): its
    body, the view mark it was read under (`quotemem.api.memory_graph.view_mark`; None for a
    user the store never saw), the first time a part it read expires (None: none does) and
    the scope's review version (`quotemem.api.bench_search.review_version`). It may be
    delivered only while the mark and the review version are the same and before that time."""

    body: bytes
    mark: ViewMark | None
    until: int | None
    review: int = -1


def project(view: SessionsView | MessagesView | HeldPage | NeighbourhoodView, *,
            mask: Callable[[str], str] | None,
            tools: ToolsOf | None, mark: str | None,
            words: Callable[[str], str] | None = None) -> bytes:
    """The one projection every source answer leaves through, inside the pinned read: every
    field the answer returns is made here from the rendered view, with the final ``mask``
    (the stored-text rule of the service's one projection,
    ``agent.privacy_projection.PrivacySnapshot.masks``) applied to every text it holds, before
    a filter reads it and before a preview is cut. Text is the only thing masked: handles,
    cursors, ids, counts and times are opaque or numeric.

    - Held items carry only locators. The opaque handle opens the message without
      disclosing a tool's free-form session label.
    - A conversation page: each run of readable pieces is masked as one text, so a value a
      highlight splits is still found (a run the mask changes becomes one piece naming every
      memory its pieces named); statements are masked too, and a speaker's label, one word, by
      ``words`` when given (the marker over a whole label that shows a hidden value in any
      case, ``PrivacySnapshot.word_mask``).
    - A conversation list page: the filter matches the masked runs of each conversation, in
      list order, until the page and one more are found; each preview is cut from masked
      runs; ``tools`` names the tools that saved the listed memories, and those that the
      page's conversations were imported from, as they are shown. The
      session id the client sent is never returned or matched: it is a label that may hold
      forgotten words no reading can withhold.

    Both answers carry ``mark``, the digest of the view mark they were read under.
    """
    def text(value: str) -> str:
        return value if mask is None else mask(value)

    label = text if words is None else words

    if isinstance(view, HeldPage):
        return view.model_dump_json().encode("utf-8")
    if isinstance(view, NeighbourhoodView):
        return view.projected(text, label)
    if isinstance(view, MessagesView):
        messages: list[SourceMessageV1] = []
        for message in view.page.messages:
            pieces: list[MessagePieceV1] = []
            run: list[MessagePieceV1] = []
            for piece in message.pieces:
                if piece.withheld:
                    pieces += _masked_run(run, text) if run else []
                    run = []
                    pieces.append(piece)
                else:
                    run.append(piece)
            pieces += _masked_run(run, text) if run else []
            messages.append(message.model_copy(update={
                "pieces": pieces,
                **({"add_state": None, "waiting_reason": None}
                   if pieces != message.pieces else {}),
                "speaker": None if message.speaker is None else label(message.speaker)}))
        memories = [memory.model_copy(update={"statement": text(memory.statement)})
                    for memory in view.page.memories]
        return view.page.model_copy(update={
            "messages": messages, "memories": memories, "view_mark": mark,
        }).model_dump_json().encode("utf-8")
    found: list[_Listed] = []
    for entry in view.listing.sessions:
        if view.after is not None and entry.key <= (-view.after[0], view.after[1]):
            continue
        if view.query is not None and not any(
                view.query in folded(text(run)) for runs in entry.runs for run in runs
                if run is not None):
            continue
        found.append(entry)
        if len(found) > view.limit:
            break
    page = found[:view.limit]
    last = page[-1] if page and len(found) > view.limit else None
    named = sorted({memory_id for entry in page for memory_id in entry.memory_ids})
    saved: Mapping[str | AddKey, str] = {} if tools is None or not page else tools(
        named, [entry.add for entry in page])
    return MemorySessionsV1(
        sessions=[SourceSessionV1(
            conversation=entry.handle,
            preview=[] if entry.lead is None else _preview(
                [None if run is None else text(run) for run in entry.runs[entry.lead]]),
            first_at_ms=entry.first_at_ms, last_at_ms=entry.last_at_ms,
            time_basis="said" if entry.said else "received",
            messages=entry.messages, memories=len(entry.memory_ids),
            memory_ids=list(entry.memory_ids),
            tools=sorted({saved[known] for known in (entry.add, *entry.memory_ids)
                          if known in saved}),
        ) for entry in page],
        next_cursor=None if last is None else _encode([last.last_at_ms, last.handle]),
        pending_forget=view.listing.pending, view_mark=mark,
    ).model_dump_json().encode("utf-8")


class SourceReading:
    """Read one user's conversations and messages through the registered Search pin (see the
    module docstring).

    Args:
        writer: The sole Writer, read only.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        clock: Trusted wall clock in epoch milliseconds.
        cache: The kept conversation list to answer from and to fill; None renders every time.
    """

    def __init__(
        self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider, *,
        clock: Callable[[], int], cache: SourceCache | None = None,
    ) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "Reading requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth, self._clock = writer, publisher, auth, clock
        self._cache = cache

    @cached_property
    def _shadow_key(self) -> ShadowKey:
        return ShadowKey(self._writer.bind_content)

    def _pinned(self, scope: ScopeV1,
                build: Callable[[RecallSnapshot, int, ViewMark], tuple[
                    SessionsView | MessagesView | HeldPage | NeighbourhoodView,
                    int | None]],
                mask: Callable[[str], str] | None, tools: ToolsOf | None,
                words: Callable[[str], str] | None, hidden: bool) -> SourceAnswer | None:
        """One answer inside the guarded pinned read: ``build`` (of the pinned root, the
        read's time and the view mark read before it) gives the rendered view and its first
        expiry, and `project` makes the whole answer from it; its mark names ``hidden``, the
        privacy-data setting off, as ``/memory/graph/mark`` does (`mark_digest`). A forget
        accepted, released or expired while it is built (the view mark changed) makes it
        build again. The answer carries the review version read before the pin
        (`quotemem.api.bench_search.review_version`): the root then holds whatever every
        review counted by it withheld. None for a scope never registered (nothing is read
        and nothing registered)."""
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            return None
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        review = review_version(self._writer, scope)
        context = self._publisher.begin_search(grant, query_time=self._clock())
        now = context.query_time
        answers: list[SourceAnswer] = []
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                for _ in range(_PAGE_ATTEMPTS):
                    mark = view_mark(self._writer, scope.scope_id, now=now)
                    if mark is None:
                        raise QuoteMemError("service_unhealthy", "The scope left the store")
                    view, until = build(root, now, mark)
                    body = project(view, mask=mask, tools=tools, words=words,
                                   mark=mark_digest(mark, hidden=hidden))
                    if view_mark(self._writer, scope.scope_id, now=now) == mark:
                        answers.append(SourceAnswer(body, mark, until, review))
                        return
                raise QuoteMemError("delivery_busy", "Forgets kept changing the conversation")

            guard.consume_search(context, operation)
        if len(answers) != 1:
            raise QuoteMemError("service_unhealthy", "The read did not deliver one answer")
        return answers[0]

    def _hiding(self, root: RecallSnapshot, scope: ScopeV1, now: int) -> Hiding:
        """What Search hides of the scope at this pinned read (`scope_hiding`)."""
        return scope_hiding(self._writer, root, scope, now=now, digest=self._shadow_key)

    def _reading(self, root: RecallSnapshot, scope: ScopeV1, now: int, hiding: Hiding,
                 ) -> _Reading:
        """The scope's messages at ``root``, its listed memories and withheld parts by
        ``hiding``."""
        root, _ = hiding.projected(root, scope, now)
        cache = self._publisher.recall_corpora(root)
        assert hiding.agent is not None
        listed = hiding.listing(root, scope, now=now, cache=cache)
        read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
        rows = root.scope_sources(scope.scope_id)
        # Until an accepted forget's run has read the scope, nothing tells which sentences
        # restate what it takes: every part is withheld, where Search withholds its targets.
        hidden = (frozenset(row.object_id for row in rows) if hiding.held
                  else hiding.withheld_parts(root, scope, cache))
        quoted: dict[str, list[tuple[str, int, int]]] = {}
        for memory in listed:
            for span in memory.document.snapshot.quote_spans:
                if span.evidence_id not in hidden and read.p_span(span):
                    quoted.setdefault(span.evidence_id, []).append(
                        (memory.document.memory_id, span.byte_start, span.byte_end))
        sessions = self._sessions(rows, scope)
        return _Reading(root, scope, read, now, sessions,
                        {memory.document.memory_id: memory for memory in listed}, quoted,
                        hidden, bool(hiding.held), self._writer.bind_content)

    @staticmethod
    def _sessions(rows: Sequence[SourceRowV2], scope: ScopeV1) -> dict[str, list[_Message]]:
        """Group parts once, in the order used for both messages and held locators."""
        parts: dict[tuple[str, str, int], list[SourceRowV2]] = {}
        for row in rows:
            if (row.scope_kind, row.scope_id) != (scope.scope_kind, scope.scope_id):
                raise QuoteMemError("service_unhealthy", "A part crossed its exact scope")
            if row.state == "erased" or taken_whole(row.withheld_spans):
                continue
            parts.setdefault((row.session_id, row.request_id, row.ordinal), []).append(row)
        sessions: dict[str, list[_Message]] = {}
        for (session, _, _), members in parts.items():
            sessions.setdefault(session, []).append(
                _Message(tuple(sorted(members, key=lambda row: row.part_no))))
        for messages in sessions.values():
            messages.sort(key=lambda message: message.order)
        return sessions

    def held(self, request: HeldRequest, mask: Callable[[str], str] | None,
             origin: tuple[str, str] | None = None,
             refs: frozenset[str] | None = None, *, names: NameCheck = unchecked) -> SourceAnswer:
        """Read only visible review locators. Apply the same test to an individual decision.
        The tool of each is shown under ``names``."""
        scope = request.scope
        empty = HeldPage(total=0, limit=request.limit, next_offset=None, items=[])

        def build(root: RecallSnapshot, now: int, mark: ViewMark) -> tuple[HeldPage, int | None]:
            hiding = self._hiding(root, scope, now)
            if hiding.held:
                return empty, None
            read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
            sources = root.scope_sources(scope.scope_id)
            sessions = self._sessions(sources, scope)
            owners = None if refs is None else {item_key(ref)[0] for ref in refs}
            eligible = {
                part.object_id: (message, index)
                for sid, messages in sessions.items() if origin is None or sid == origin[0]
                for index, message in enumerate(messages) for part in message.parts
                if part.withheld_spans and read.p_src(part)
                and part.object_id not in hiding.unreviewed.parts
                and (origin is None or part.request_id == origin[1])
                and (owners is None or part.object_id in owners)}
            visible: list[tuple[MessageOrder, HeldItem]] = []
            for row, state, offsets in open_reviews(self._writer, scope.scope_id, eligible):
                evidence = row["object_id"]
                tool, _ = shown_tool(tool_of(self._writer.withheld_seal(), row, state),
                                     None, names)
                message, position = eligible[evidence]
                head = message.parts[0]
                for offset in offsets:
                    ref = item_ref(evidence, offset // 512, offset % 512)
                    if refs is not None and ref not in refs:
                        continue
                    visible.append((message.order, HeldItem(
                        item_ref=ref, said_at_ms=head.source_observed_at,
                        conversation=conversation_handle(
                            self._writer.bind_content, scope, head.session_id),
                        position=position, tool=tool)))
            visible.sort(key=lambda entry: (entry[0], entry[1].item_ref), reverse=True)
            end = request.offset + request.limit if origin is None else len(visible)
            items = [item for _, item in visible[request.offset:end]]
            until = min((part.expires_at for part in sources
                         if part.expires_at is not None and part.expires_at > now), default=None)
            return HeldPage(total=len(visible), limit=request.limit, items=items,
                            next_offset=end if end < len(visible) else None), until

        answer = self._pinned(scope, build, mask, None, None, False)
        return answer or SourceAnswer(empty.model_dump_json().encode("utf-8"), None, None)

    # Conversations -----------------------------------------------------------------------
    def sessions(self, request: MemorySessionsRequestV1,
                 mask: Callable[[str], str] | None = None, tools: ToolsOf | None = None, *,
                 hidden: bool = False) -> SourceAnswer:
        """One page of the user's conversations as ``/memory/sessions`` answers it.

        A conversation is listed while it shows a message (shown or processing); its times
        are those messages'. The rendered list is kept (`SourceCache`); `project` makes the
        page from it with ``mask`` and ``tools`` (the tool that saved each listed memory),
        inside the pinned read. ``hidden``: the privacy-data setting is off.

        Raises:
            QuoteMemError: ``invalid_request`` for a bad cursor; the authorization, pin and
                projection refusals of a Search (``index_rebuilding`` while a forget or
                erasure is unfinished).
        """
        after = None if request.cursor is None else _session_key(request.cursor)
        query = None if request.query is None else folded(request.query)
        scope = request.scope

        def build(root: RecallSnapshot, now: int, mark: ViewMark,
                  ) -> tuple[SessionsView, int | None]:
            # The list is a function of the pinned root, the read's time and what Search hides
            # of the root now (`Hiding.identity`): it is kept under them, and only while
            # something can be compared. The mark is read again after the build, so a list a
            # forget has overtaken is not put back into the process.
            hiding = self._hiding(root, scope, now)
            hides = hiding.identity
            key: SourceKey = (scope.scope_id, (root.generation, root.root_identity), mark, hides,
                              privacy_epoch.current())
            listing = None if self._cache is None or hides is None else self._cache.get(key, now)
            if listing is None:
                listing = self._listing(self._reading(root, scope, now, hiding))
                if self._cache is not None:
                    if hides is not None and view_mark(
                            self._writer, scope.scope_id, now=now) == mark:
                        self._cache.put(key, listing, now=now)
                    else:
                        self._cache.clear()
            return SessionsView(listing, after, query, request.limit), listing.until

        answer = self._pinned(scope, build, mask, tools, None, hidden)
        if answer is not None:
            return answer
        return SourceAnswer(MemorySessionsV1(
            sessions=[], next_cursor=None, pending_forget=False, view_mark=None,
        ).model_dump_json().encode("utf-8"), None, None)

    def _listing(self, reading: _Reading) -> _Listing:
        """The scope's listed conversations, each message rendered once, before any mask."""
        listed: list[_Listed] = []
        for session, messages in reading.sessions.items():
            rendered = [self._shown(reading, session, index) for index in range(len(messages))]
            visible = [message for message, entry in zip(messages, rendered, strict=True)
                       if entry.state != "withheld"]
            if not visible:
                continue
            times = [message.at for message in visible if message.said]
            said = bool(times)
            times = times or [message.at for message in visible]
            memory_ids = sorted({memory_id for message in messages for part in message.parts
                                 for memory_id, _, _ in reading.quoted.get(part.object_id, ())})
            listed.append(_Listed(
                handle=reading.handle(session),
                first_at_ms=min(times), last_at_ms=max(times), said=said,
                messages=len(messages), add=visible[0].add, memory_ids=tuple(memory_ids),
                runs=tuple(_runs(entry.pieces) for entry in rendered),
                lead=_lead(rendered)))
        listed.sort(key=lambda entry: entry.key)
        return _Listing(tuple(listed), reading.pending, reading.until)

    # Messages ----------------------------------------------------------------------------
    def messages(self, request: MemoryMessagesRequestV1,
                 mask: Callable[[str], str] | None = None, *,
                 words: Callable[[str], str] | None = None, hidden: bool = False,
                 capped: bool = False,
                 ) -> SourceAnswer:
        """One page of one conversation as ``/memory/messages`` answers it, made by `project`
        with ``mask`` and ``words`` inside the pinned read. ``hidden``: the privacy-data
        setting is off.

        Raises:
            QuoteMemError: ``invalid_request`` for a bad cursor or a conversation, memory or
                part the user's listing does not show; the refusals of a Search read.
        """
        after = None if request.cursor is None else _message_key(request.cursor)
        before = None if request.before is None else _message_key(request.before)

        def build(root: RecallSnapshot, now: int, mark: ViewMark,
                  ) -> tuple[MessagesView, int | None]:
            hiding = self._hiding(root, request.scope, now)
            reading = self._reading(root, request.scope, now, hiding)
            focus: MessageFocusV1 | None = None
            if request.conversation is not None:
                session = reading.session_of(request.conversation)
            else:
                session, position = self._target(reading, request)
                focus = MessageFocusV1(position=position, memory_id=request.memory_id)
            messages = reading.messages(session)
            if focus is not None:
                start = focus.position // request.limit * request.limit
                end = start + request.limit
            elif after is not None:
                start = reading.position(session, after) + 1
                end = start + request.limit
            elif before is not None:
                end = reading.position(session, before)
                start = max(0, end - request.limit)
            else:
                start, end = 0, request.limit
            end = min(end, len(messages))
            shown = [self._shown(reading, session, index) for index in range(start, end)]
            shown = self._with_speakers(reading, messages[start:end], shown)
            self._add_states(reading, hiding, messages[start:end], shown, owner, capped)
            named = sorted({memory_id for message in shown for memory_id in message.memory_ids})
            return MessagesView(MemoryMessagesV1(
                conversation=reading.handle(session), total=len(messages), messages=shown,
                memories=self._memories(reading, named),
                next_cursor=reading.cursor(session, messages[end - 1])
                if end < len(messages) else None,
                prev_cursor=reading.cursor(session, messages[start])
                if 0 < start < len(messages) else None,
                focus=focus, view_mark=None,
            )), reading.until

        def cycle() -> tuple[str, str] | None:
            row = self._writer.get_control(f"lease:finalize:{request.scope.scope_id}")
            if row is None:
                return None
            return row["value"]["state"], row["value"]["owner_run_id"]

        # The lease brackets the pin. A release must not pair a fresh result with
        # the previous owner's frozen view, even when the privacy mark stands.
        for _ in range(_PAGE_ATTEMPTS):
            before_cycle = cycle()
            owner = before_cycle[1] if before_cycle and before_cycle[0] == "held" else None
            answer = self._pinned(request.scope, build, mask, None, words, hidden)
            if answer is None:
                raise QuoteMemError("invalid_request", "No such conversation")
            if cycle() == before_cycle:
                return answer
        raise QuoteMemError("delivery_busy", "Adds kept changing the conversation")

    def _add_states(self, reading: _Reading, hiding: Hiding, messages: Sequence[_Message],
                    shown: list[SourceMessageV1], owner: str | None, capped: bool) -> None:
        """Annotate only this page, and only with facts available at its pin."""
        visible = {index: message for index, message in enumerate(messages)
                   if shown[index].state == "shown" and shown[index].role == "user"
                   and not message.parts[0].published}
        eligible = {part.object_id: index for index, message in visible.items()
                    for part in message.parts if part.withheld_spans and reading.read.p_src(part)
                    and part.object_id not in hiding.unreviewed.parts}
        for row, _, _ in open_reviews(self._writer, reading.scope.scope_id, eligible):
            index = eligible[row["object_id"]]
            shown[index] = shown[index].model_copy(update={"add_state": "held"})
        whole = {index: message for index, message in visible.items()
                 if not any(piece.withheld for piece in shown[index].pieces)
                 and shown[index].add_state is None}
        adds = source_adds(self._writer, reading.scope, (msg.add for msg in whole.values()),
                           owner=owner, capped=capped)
        for index, message in whole.items():
            result = adds[message.add]
            waits = any(part.object_id in result.waiting for part in message.parts)
            reason = result.reason if waits or not result.finished else None
            state = "waiting" if reason else "completed" if result.finished else "reading"
            shown[index] = shown[index].model_copy(update={
                "add_state": state, "waiting_reason": reason})

    # Neighbourhood -----------------------------------------------------------------------
    def neighbourhood(self, request: MemoryNeighbourhoodRequestV1,
                      mask: Callable[[str], str] | None = None, *,
                      words: Callable[[str], str] | None = None, hidden: bool = False,
                      ) -> SourceAnswer:
        """One listed memory's neighbourhood (``api.memory_neighbourhood``), read from this
        view's listing and its message index, and made by `project` with ``mask`` and, for a
        subject's name, ``words`` inside the pinned read. ``hidden``: the privacy-data setting
        is off.

        Raises:
            QuoteMemError: ``memory_not_found`` for an id the listing does not show (unknown,
                forgotten, being forgotten, withheld or hidden) and for a user the store never
                saw; the refusals of a Search read.
        """
        def build(root: RecallSnapshot, now: int, mark: ViewMark,
                  ) -> tuple[NeighbourhoodView, int | None]:
            reading = self._reading(root, request.scope, now,
                                    self._hiding(root, request.scope, now))
            return self._neighbourhood(reading, request.memory_id), reading.until

        answer = self._pinned(request.scope, build, mask, None, words, hidden)
        if answer is None:
            raise QuoteMemError(NOT_FOUND, "No such memory")
        return answer

    def _neighbourhood(self, reading: _Reading, memory_id: str) -> NeighbourhoodView:
        """The neighbourhood of ``memory_id`` in ``reading``, unmasked."""
        from quotemem.api.memory_list import ListedFields

        target = reading.listed.get(memory_id)
        if target is None:
            raise QuoteMemError(NOT_FOUND, "No such memory")
        # The messages it quotes, in conversation order, and the memories their pieces name.
        places = sorted((message.order, session, index)
                        for session, messages in reading.sessions.items()
                        for index, message in enumerate(messages)
                        if any(named == memory_id for part in message.parts
                               for named, _, _ in reading.quoted.get(part.object_id, ())))
        siblings: list[str] = []
        first: str | None = None
        for _, session, index in places:
            shown = self._shown(reading, session, index)
            if memory_id not in shown.memory_ids:
                continue
            first = session if first is None else first
            for piece in shown.pieces:
                siblings += [named for named in piece.memory_ids
                             if named != memory_id and named not in siblings]
        siblings = siblings[:MAX_NEIGHBOURS]
        listed = tuple(reading.listed.values())
        fields = ListedFields(reading.root, listed, reading.scope, reading.now)
        presented = delivery_projections(
            reading.root, scope=reading.scope, returned=(ReturnedMemoryV1(
                kind="memory", object_id=memory_id,
                revision_id=target.document.row.current_revision_id,
                content_hash=target.document.row.content_hash, rank=1, score=0.0),),
            mode="plain", at_time=reading.now, speakers={}, replaced=True)[0].memory
        if presented is None:
            raise QuoteMemError("service_unhealthy", "A listed memory has no presentation")
        own = fields.of(target, presented, [], [])
        links = own["links"][:MAX_NEIGHBOURS]
        anchors = target.document.snapshot.anchors
        taken = {memory_id, *siblings, *(link.memory_id for link in links)}
        sharing = sorted(
            ((memory, [anchor for anchor in memory.document.snapshot.anchors
                       if anchor in anchors]) for memory in listed
             if memory.document.memory_id not in taken),
            key=lambda entry: (-entry[0].document.row.updated_at, entry[0].document.memory_id))
        shared = [(memory, ids) for memory, ids in sharing if ids][:MAX_NEIGHBOURS]
        wanted = dict.fromkeys([*siblings, *(link.memory_id for link in links),
                                *(memory.document.memory_id for memory, _ in shared)])
        named = {memory.memory_id: memory for memory in self._memories(reading, list(wanted))}
        conversation: NeighbourConversationV1 | None = None
        lead: tuple[str | None, ...] = ()
        if first is not None:
            rendered = [self._shown(reading, first, index)
                        for index in range(len(reading.sessions[first]))]
            index = _lead(rendered)
            lead = _runs(rendered[index].pieces) if index is not None else ()
            conversation = NeighbourConversationV1(handle=reading.handle(first), title="")
        return NeighbourhoodView(MemoryNeighbourhoodV1(
            memory_id=memory_id, statement=presented.statement,
            subjects=[NeighbourSubjectV1(
                subject_id=subject.entity_id, kind=subject.entity_type,
                name=subject.names[0].name if subject.names else
                USER_NAME if subject.entity_type == USER_KIND else "")
                for subject in own["subjects"]],
            same_message=[MessageNeighbourV1(
                memory_id=sibling, statement=named[sibling].statement,
                status=named[sibling].status) for sibling in siblings],
            same_subject=[SubjectNeighbourV1(
                memory_id=memory.document.memory_id,
                statement=named[memory.document.memory_id].statement,
                status=memory.status, subject_ids=ids) for memory, ids in shared],
            changes=[ChangeNeighbourV1(memory_id=link.memory_id,
                                       statement=named[link.memory_id].statement,
                                       relation=link.kind) for link in links],
            conversation=conversation), lead)

    @staticmethod
    def _target(reading: _Reading, request: MemoryMessagesRequestV1) -> tuple[str, int]:
        """The conversation and message position a memory or a part opens."""
        if request.memory_id is not None:
            if request.memory_id not in reading.listed:
                raise QuoteMemError("invalid_request", "No such memory")
            places: list[tuple[MessageOrder, str]] = []
            for session, messages in reading.sessions.items():
                for message in messages:
                    if any(memory_id == request.memory_id for part in message.parts
                           for memory_id, _, _ in reading.quoted.get(part.object_id, ())):
                        places.append((message.order, session))
            if not places:
                raise QuoteMemError("invalid_request", "The memory shows no original text")
            order, session = min(places)
        else:
            row = reading.root.get_source(request.evidence_id or "")
            if row is None or (row.scope_kind, row.scope_id) != (
                    reading.scope.scope_kind, reading.scope.scope_id):
                raise QuoteMemError("invalid_request", "No such message")
            session = row.session_id
            order = next((message.order for message in reading.sessions.get(session, [])
                          if any(part.object_id == row.object_id for part in message.parts)),
                         None)
            if order is None:
                raise QuoteMemError("invalid_request", "No such message")
        reading.messages(session)
        return session, reading.order(session).index(order)

    @classmethod
    def _shown(cls, reading: _Reading, session: str, position: int) -> SourceMessageV1:
        """The message at ``position`` of ``session`` as rendered, once per reading."""
        key = (session, position)
        found = reading.rendered.get(key)
        if found is None:
            found = reading.rendered[key] = cls._message(
                reading, reading.sessions[session][position], position)
        return found

    @staticmethod
    def _message(reading: _Reading, message: _Message, position: int) -> SourceMessageV1:
        """One message as the view shows it (see the module docstring)."""
        withheld = SourceMessageV1(
            position=position, role=None, speaker=None, said_at_ms=None, received_at_ms=None,
            utc_offset_minutes=None, state="withheld",
            pieces=[MessagePieceV1(text=None, withheld=True, memory_ids=[])], memory_ids=[])
        processing = any(part.state == "active" and part.route_state != "indexed"
                         for part in message.parts)
        if processing and any(part.object_id in reading.hidden for part in message.parts):
            # A message still being processed shows only its role and times; one a forget or
            # a Search withholds any part of (every part while a forget is accepted) shows
            # nothing, not even those.
            return withheld
        head = message.parts[0]
        if processing:
            return SourceMessageV1(
                position=position, role=head.role, speaker=None,
                said_at_ms=head.source_observed_at, received_at_ms=head.ingested_at,
                utc_offset_minutes=head.utc_offset_minutes or None, state="processing",
                pieces=[], memory_ids=[])
        try:
            masked = reading.read.render_masked(
                [_Part.of(part, whole=part.object_id in reading.hidden)
                 for part in message.parts])
        except ValueError:
            raise QuoteMemError("service_unhealthy", "A stored message cannot be rendered"
                                ) from None
        if not masked.segments:
            return withheld
        pieces = _pieces(masked, reading.quoted)
        return SourceMessageV1(
            position=position, role=head.role, speaker=None,
            said_at_ms=head.source_observed_at, received_at_ms=head.ingested_at,
            utc_offset_minutes=head.utc_offset_minutes or None, state="shown",
            pieces=pieces, memory_ids=sorted({memory_id for piece in pieces
                                              for memory_id in piece.memory_ids}))

    def _with_speakers(self, reading: _Reading, messages: Sequence[_Message],
                       shown: list[SourceMessageV1]) -> list[SourceMessageV1]:
        """Each shown message with its speaker: the frozen labels' speaker of the whole
        message (one source), kept only when the message's own speaker metadata names it or
        its shown text holds it, so a withheld label never names it."""
        wholes: dict[int, QuoteSpanV1] = {}
        for index, (message, entry) in enumerate(zip(messages, shown, strict=True)):
            if entry.state != "shown":
                continue
            low = min(part.byte_start for part in message.parts)
            high = max(part.byte_end for part in message.parts)
            if low < high <= MAX_SPAN_BYTE:
                wholes[index] = QuoteSpanV1(evidence_id=message.parts[0].object_id,
                                            byte_start=low, byte_end=high)
        if not wholes:
            return shown
        found = quote_speakers(self._writer, reading.root, reading.scope,
                               [_Whole((span,)) for span in wholes.values()], now=reading.now)
        result = list(shown)
        for index, span in wholes.items():
            speaker = found.get((span.evidence_id, span.byte_start, span.byte_end))
            text = "".join(piece.text or "" for piece in shown[index].pieces)
            if speaker and (speaker == messages[index].parts[0].speaker_entity
                            or speaker in text):
                result[index] = shown[index].model_copy(update={"speaker": speaker})
        return result

    @staticmethod
    def _memories(reading: _Reading, named: Sequence[str]) -> list[MessageMemoryV1]:
        """The page's memories with their presented statements and listed statuses."""
        if not named:
            return []
        memories = [reading.listed[memory_id] for memory_id in named]
        projections = delivery_projections(
            reading.root, scope=reading.scope, returned=tuple(ReturnedMemoryV1(
                kind="memory", object_id=memory.document.memory_id,
                revision_id=memory.document.row.current_revision_id,
                content_hash=memory.document.row.content_hash, rank=rank, score=0.0,
            ) for rank, memory in enumerate(memories, 1)),
            mode="plain", at_time=reading.now, speakers={}, replaced=True)
        found: list[MessageMemoryV1] = []
        for memory, projection in zip(memories, projections, strict=True):
            presented = projection.memory
            if presented is None:
                raise QuoteMemError("service_unhealthy", "A listed memory has no presentation")
            found.append(MessageMemoryV1(memory_id=memory.document.memory_id,
                                         statement=presented.statement, status=memory.status))
        return found
