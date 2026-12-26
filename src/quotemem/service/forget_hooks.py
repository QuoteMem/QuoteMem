"""Typed extension points of the forget path and of the stores and providers around it.

Each hook is a list of callables, empty by default. With every list empty the code behaves
exactly as without this module: each site builds its payload only when a hook is registered.
Modules that plug in define ``install(hooks)`` and append to these lists; the runtime calls each
``install`` once (``service/runtime.py``). No hook has an exemption or bypass parameter.

Payloads hold ids and coordinates, never stored text, unless a field says so.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, cast

from quotemem.core.technical_types import (
    NameReadKind,
    ReadAbout,
    ReadKind,
    ReadSource,
    UserReadSubject,
)
from quotemem.decide.book import DECISION_FAMILY
from quotemem.forget.parse_reply import RequestAnswer

if TYPE_CHECKING:
    from quotemem.core.controls import ForgetAddRangeV1
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.core.message_offsets import MessageOffsets
    from quotemem.forget.request_record import ParsedRequest
    from quotemem.service.request_key import RequestSpan
    from quotemem.store.forget_ledger import TurnRequestV1
    from quotemem.store.indexed import IndexedReader
    from quotemem.store.metadata import StrictModel

type Route = Literal["statement", "in_chat", "by_id"]
"""How a forget was asked: by a statement, inside a chat, or by a memory's id."""

STATEMENT_ROUTE: Final[Route] = "statement"

type VerdictSite = Literal[
    "conversation_preview",
    "statement_confirm", "statement_spans", "statement_earlier", "statement_cascade",
    "statement_apply", "in_chat", "by_id", "service_statement", "agent_swept",
    "agent_rechecked", "agent_sweeps", "admin_withheld", "admin_secret_sweep", "rebuild",
]
"""A check of a forget plan before or after it is carried out."""
type IncompleteKind = Literal["bundled", "protected", "unchecked", "remains", "refused"]
"""Why a forget that a hook stopped answers ``incomplete``."""


# The store a hook reads -------------------------------------------------------------------
class HookStore(Protocol):
    """The store as a hook sees it: the Writer's reads and its tenant-keyed digest, and Control
    writes of the families hooks own (`CONTROL_FAMILIES`) only."""

    def bind_content(self, purpose: str, value: object) -> ContentBindingDigest: ...

    def indexed_reader(self) -> IndexedReader: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]: ...

    def iter_rows(self, kind: str) -> Iterator[dict[str, Any]]: ...

    def read_logical(self, reference: str, expected_kind: str) -> StrictModel: ...

    def read_control(self, key: str) -> dict[str, Any] | None: ...

    def write_control(self, key: str, value: StrictModel) -> None:
        """Write one Control of a family in `CONTROL_FAMILIES`; any other key is refused."""
        ...

    @property
    def early_texts(self) -> Callable[[str], Iterable[tuple[str, str]]] | None:
        """(row ref, readable text) of a scope's searchable early parts; None when this store
        does not provide them (the surface is reported as not checked)."""
        ...

    @property
    def search_probe(self) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None:
        """(row ref, hit content) of a lexical-only interactive Search of the queries (no
        embedding request); None when this store does not provide it."""
        ...

    @property
    def search_embedded(
        self,
    ) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None:
        """(row ref, hit content) of the interactive Search of the queries with their embedding
        (one embedding request each); None when this store does not provide it."""
        ...

    @property
    def judge_send(self) -> Callable[[Any], Any | None] | None:
        """Sends one typed judge request through the workspace's provider (its memory judge
        binding, reasoning off; every request passes the egress filters); None when the store
        has no judge."""
        ...


CONTROL_FAMILIES: set[str] = {f"{DECISION_FAMILY}:"}
"""The Control key prefixes (``<family>:``) written through `HookStore`: the readings of a
decision (``decide.book``), which no hook owns, and what the runtime's registration adds."""


# Payloads ---------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SpanRef:
    """Bytes ``[byte_start, byte_end)`` of one Evidence part."""

    evidence_id: str
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class Take:
    """A memory a forget plan takes: whole, or only the withheld spans of its sources."""

    memory_id: str
    revision_id: str | None
    whole: bool
    withheld: tuple[SpanRef, ...] = ()
    about_entity_ids: tuple[str, ...] = ()
    """The other entities the memory is about."""


@dataclass(frozen=True, slots=True)
class Kept:
    """A memory the judge kept, with the judge's reason code."""

    memory_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class UserName:
    """One of the user's names, by its name row: an opaque key, never the name."""

    name_row_id: str
    name_key: str
    naming_memory_id: str | None = None


@dataclass(frozen=True, slots=True)
class PrepareFacts:
    """What a forget's prepare decided, at the commit it read (``read_seq``, the read point)."""

    scope_kind: str
    scope_id: str
    route: Route
    plan_ref: str
    request_key: str | None
    read_seq: int
    referent_entity_ids: tuple[str, ...] = ()
    user_entity_id: str | None = None
    take: tuple[Take, ...] = ()
    withheld: tuple[SpanRef, ...] = ()
    """The sentences the plan withholds apart from any memory it takes."""
    kept: tuple[Kept, ...] = ()
    offered: tuple[str, ...] = ()
    """The memories the request offers a change of. Its votes, and not the kernel, say whether a
    value they give is what was asked."""
    part_marked: tuple[str, ...] = ()
    name_row_ids: tuple[str, ...] = ()
    secret_refs: tuple[str, ...] = ()
    user_names: tuple[UserName, ...] = ()
    forgets_own_name: bool = False
    """Whether the request forgets one of the user's own names: the request's reading
    (`OwnNameReading`), never what the plan takes."""
    requests: tuple[str, ...] = ()
    """The user's request texts; held in this process only (the kernel seals what it reads
    of them)."""
    asked_names: tuple[str, ...] = ()
    """The names, codes and e-mail addresses the requests name alone (the request readers'
    reading); held in this process only."""
    store: HookStore | None = None
    value_requests: tuple[str, ...] = field(default=(), repr=False)
    """The settled asked text for a narrow value check, before any replacement."""
    requested_user_name_rows: tuple[str, ...] | None = None
    """The exact user name rows authorized by a validated reading. An empty tuple authorizes
    no rows. None means the live caller has yet to bind a reading."""


@dataclass(frozen=True, slots=True)
class OwnNameReading:
    """Whether a request asks to forget one of the user's own names (a names request about
    the user). The old readers give it (``core/forget_match.own_name_request``); a
    ``parse_override`` hook returns its own reading when a settled parse decides
    (`parsed`)."""

    forgets_own_name: bool


@dataclass(frozen=True, slots=True)
class ArmEvent:
    """A confirmation started: under the scope's erasure turn, at commit ``arm_seq`` (the arm
    point)."""

    scope_kind: str
    scope_id: str
    route: Route
    plan_ref: str
    arm_seq: int
    clock_ms: int
    """The trusted clock at the arm point."""
    needles: tuple[str, ...] = ()
    """The plan's forgotten forms opened at the arm point (text), as the hooks registered earlier
    found them (`ArmResult.needles`)."""
    user_folded_names: tuple[str, ...] = ()
    """The user's names, folded (text)."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class ArmResult:
    """What an ``on_arm`` hook found at the arm point."""

    needles: tuple[str, ...] = ()
    """The forgotten forms this hook opened (text), passed to the hooks after it."""


@dataclass(frozen=True, slots=True)
class RemainRef:
    """What keeps a forget from being complete: ids and counts, never text."""

    surface: str
    row_ref: str
    kind: str
    count: int = 1
    part_id: str | None = None
    spans: tuple[tuple[int, int], ...] = ()
    """The bytes of the message that show it. Empty: somewhere in it."""


@dataclass(frozen=True, slots=True)
class ApplyEffects:
    """What one transaction of a forget's apply is about to commit (``phase``: the erasure
    phase it records)."""

    facts: PrepareFacts | None
    scope_id: str
    intent_key: str
    phase: str
    taken_memory_ids: tuple[str, ...]
    withheld: tuple[SpanRef, ...]
    revisions_written: tuple[str, ...]
    name_rows_removed: tuple[str, ...]
    entity_changes: tuple[str, ...]
    store: HookStore | None = None


class Refusal(Exception):
    """Raised by an ``on_apply_txn`` hook: the apply does not commit and the forget answers a
    terminal ``incomplete`` of ``kind`` (never a retryable code)."""

    def __init__(self, kind: IncompleteKind, remains: Sequence[RemainRef] = ()) -> None:
        super().__init__(kind)
        self.kind: IncompleteKind = kind
        self.remains: tuple[RemainRef, ...] = tuple(remains)


@dataclass(frozen=True, slots=True)
class Veto:
    """A hook's verdict on a ``verified`` or ``swept`` answer."""

    clear: bool = True
    remains: tuple[RemainRef, ...] = ()
    """What the hook names; beside a clear verdict only what stays as another fact."""
    kind: IncompleteKind | None = None
    unsaid: bool = False
    """One hook did not clear and named nothing, beside others that did (`silent`)."""

    @property
    def silent(self) -> bool:
        """Whether a hook gave no answer: it did not clear and named nothing."""
        return not self.clear and (self.unsaid or not self.remains)


VETO_CLEAR = Veto()


@dataclass(frozen=True, slots=True)
class VerdictInput:
    """A site about to answer ``verified`` or ``swept``."""

    site: VerdictSite
    route: Route | None
    scope_id: str | None
    plan_ref: str | None
    memory_ids: tuple[str, ...]
    facts: PrepareFacts | None = None
    fence_seq: int | None = None
    """The commit the plan's fence recorded, when the plan has one."""
    store: HookStore | None = None
    kept_values: tuple[SpanRef, ...] = ()
    """Exact byte ranges of short numbers the confirmation found belong to other facts."""


@dataclass(frozen=True, slots=True)
class FilterMessage:
    """One message an Add is about to store, whole: its parts joined across part cuts."""

    row_refs: tuple[str, ...]
    """The rows that hold its parts, in order."""
    text: str
    """The whole message (text)."""
    role: str
    received_at: int
    message_date: int | None
    """The date the message carries, when it differs from its receipt."""
    byte_start: int = 0
    """The message byte where ``text`` starts (its first part's ``byte_start``)."""
    part_bytes: tuple[tuple[int, int], ...] = ()
    """Each part's ``[byte_start, byte_end)`` in the message, in ``row_refs`` order."""


@dataclass(frozen=True, slots=True)
class CommitFilterInput:
    """The user text a commit is about to write (text), by row and by whole message."""

    scope_id: str
    texts: Mapping[str, str]
    messages: tuple[FilterMessage, ...] = ()
    add_mode: str | None = None
    """The Add's mode (``agent``, ``lean-local`` or ``full``): the workspace's configured one."""
    run_id: str | None = None
    """The Add's run, which withholds what the filters return."""
    store: HookStore | None = None
    """The store, for reads (a filter writes nothing itself)."""


@dataclass(frozen=True, slots=True)
class SentenceParse:
    """What an Add does with the facts of one sentence the request readers picked in a fresh
    user source: none stored (``refuses``: a settled request), stored hidden from recall
    (``hidden``: an unsettled parse), or stored (neither)."""

    start: int
    end: int
    """The sentence's characters in its source's text."""
    refuses: bool = False
    hidden: bool = False
    decision_id: str | None = None
    asked: tuple[tuple[int, int], ...] = ()
    """The targets and limits the request marks in this source, in its sentence or outside it."""
    unanswered: bool = False
    """No reader answered this sentence. Admission must wait for a reading."""


@dataclass(frozen=True, slots=True)
class AddTurnSource:
    """An Add's user source and the previous user text readable at the extraction pin.
    ``turn_binding`` proves the turn a client tagged it with; None for an untagged source."""

    turn_binding: str | None
    session_id: str = field(repr=False)
    request_id: str
    ordinal: int
    previous: str | None = field(repr=False)
    offsets: MessageOffsets | None = None


def add_read_slot(bind: Callable[[str, object], str], turn_binding: str | None,
                  request_id: str, ordinal: int) -> str:
    """Bind the Add position a reading was admitted at: the tagged turn's, or the Add's own."""
    return bind("forget-add-read-slot", [turn_binding, request_id, ordinal])


@dataclass(frozen=True, slots=True)
class AddReadSource:
    """Which of an Add's user messages is read, and where its reading is kept.

    ``turn_binding`` is the tagged turn's; None for an untagged message. ``previous`` looks up
    the user's message before it, which a client's read can quote; it gives None for one that
    can no longer be read whole. The Add's own read is never shown it: beside "My cat is
    called Muffin.", "never mind, forget it" was read as a request for the cat."""

    turn_binding: str | None
    session_id: str = field(repr=False)
    request_id: str
    ordinal: int
    previous: Callable[[], str | None] = field(repr=False)

    def slot(self, bind: Callable[[str, object], str]) -> str:
        """The Add position its reading was admitted at (`add_read_slot`)."""
        # An untagged request ID is unique only within its session.
        turn = self.turn_binding or bind("forget-add-session", self.session_id)
        return add_read_slot(bind, turn, self.request_id, self.ordinal)

    def record(self, bind: Callable[[str, object], str]) -> str:
        """The key its durable reading is kept under: its turn's, or its Add position."""
        return self.turn_binding or self.slot(bind)


@dataclass(frozen=True, slots=True)
class AskedAt:
    """One request in its message: what the request's record is opened with."""

    message: str = field(repr=False)
    """The whole message as its reading saw it: a word withheld by now is blank, every byte
    in its place."""
    places: ParsedRequest
    """The request's own byte ranges in it."""


@dataclass(frozen=True, slots=True)
class AskedWords:
    """What one request asks to forget, in the user's words."""

    words: str = field(repr=False)
    whole: bool = False
    """Whether it asks for all of who or what the words name."""
    name: bool = False
    """Whether it asks for a name alone."""
    unsettled: bool = False
    """Whether the words are a sentence that may ask to forget something and could not be read
    for sure: nothing is forgotten for it, and the Add's report says so."""
    waits: bool = False
    """Whether an unsettled sentence is read again when its Add comes again."""
    refused: bool = False
    """Whether the provider refused to read it: an answer, so its Add does not wait for it."""
    unheard: bool = False
    """Whether no reader called it a request before the provider failed: no report names it."""
    attribute: bool = False
    """Whether it asks for a single attribute."""
    ordinal: int | None = None
    """Message in the Add that supplied this request."""
    at: AskedAt | None = field(default=None, repr=False)
    """Where that message says it; None when no parse read it."""
    reading: ReadRequest | None = field(default=None, repr=False)
    """What the parse read of it; None when nothing but its words is known."""
    command: str | None = field(default=None, repr=False)
    """The part of its message it is made with; None when its words do not all stand there."""
    context: str | None = field(default=None, repr=False)
    """Its message, when it says more of this request than the sentence that asks."""
    record: str | None = None
    """The forget record it was opened under."""

    @property
    def part_only(self) -> bool:
        return self.reading is not None and self.reading.part_only

    @property
    def separate(self) -> bool:
        """Whether a limit stands outside its words: it limits what may be taken."""
        return self.command is not None and self.at is not None and bool(self.at.places.limits)

    @property
    def selects(self) -> bool:
        """Whether a limit inside the words of a whole object says which memories are meant.

        Such a time, place or person is no detail of a row: the rows it selects go to the
        effect votes as they are, and nothing is cut from them.
        """
        return (self.whole and self.command is not None and self.reading is not None
                and bool(self.reading.scope) and not self.separate)

    def asks_at(self, ordinal: int, start: int, end: int) -> bool:
        """Whether these bytes of a message of its Add are among those it asks with."""
        return ordinal == self.ordinal and self.at is not None and any(
            low < end and start < high for low, high in self.at.places.asked)


@dataclass(frozen=True, slots=True)
class AddParseInput:
    """The fresh user sources of one Add's unit, before its admission (text)."""

    scope_id: str
    sources: tuple[tuple[str, str, Callable[[int, int], Sequence[object] | None]], ...]
    """(source id, text, span map) of each fresh source the user wrote; the span map gives
    the stored message spans of a range of the text (None where it covers withheld text)."""
    send: Callable[[Any], Any | None] | None = None
    """The judge transport of one typed call; None when the unit has none."""
    bind: Callable[[str, object], str] | None = None
    """The workspace's keyed digest; None when the unit has none."""
    store: HookStore | None = None
    """The user's store, for the words it holds of a message that asks to forget."""
    turns: Mapping[str, AddTurnSource] = field(default_factory=dict[str, AddTurnSource])


@dataclass(frozen=True, slots=True)
class ReadIdentity:
    """The authenticated session and turn of one source in a read.

    A direct statement uses its operation ID as the turn key, with mode "statement".
    """

    session_id: str = field(repr=False)
    turn_key: str = field(repr=False)
    message_ordinal: int = 0
    previous_turn_key: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.session_id or not self.turn_key or self.message_ordinal < 0:
            raise ValueError("A read needs a session, turn key and nonnegative message ordinal")


ReadMode = Literal["turn", "statement"]

NAME_READ_KIND: Final[NameReadKind] = "names"
USER_READ_SUBJECT: Final[UserReadSubject] = "user"

REQUEST_FOUND: Final[RequestAnswer] = "yes"
REQUEST_NOT_FOUND: Final[RequestAnswer] = "no"
REQUEST_UNSURE: Final[RequestAnswer] = "unsure"


@dataclass(frozen=True, slots=True)
class ReadQuote:
    """A validated quote at half-open UTF-8 byte offsets in the received source.

    Text is transient for planning and exact row resolution. Persist the binding and range.
    """

    source: ReadSource
    source_digest: str
    byte_start: int
    byte_end: int
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ReadVariant:
    """Only validated alternatives about the same request, in original source bytes."""

    asked: tuple[ReadQuote, ...]
    scope: tuple[ReadQuote, ...]


@dataclass(frozen=True, slots=True)
class ReadRequest:
    """A sentence's bound request decision and its validated source quotes.

    The start and end index characters in the received message for the HTTP adapter.
    Durable readers use the sentence and individual quotes' byte ranges.
    """

    start: int
    end: int
    statement: str = field(repr=False)
    kind: ReadKind | None
    status: RequestAnswer
    refers_back: bool
    scope_id: str
    identity: ReadIdentity | None
    context_digest: str
    mode: ReadMode
    sentence: ReadQuote
    about: ReadAbout | None
    whole: bool
    asked: tuple[ReadQuote, ...]
    scope: tuple[ReadQuote, ...]
    replacement: ReadQuote | None
    decision_id: str | None
    reason: str | None
    variants: tuple[ReadVariant, ...] = ()
    part_only: bool = False
    """Authority is limited to an exact part with a proved retained complement."""
    corrected_earlier: bool = False
    """The saved read proved a correction before this sentence in the same message."""
    split: bool = False
    """The votes did not agree on ``kind``: the store chose it (``rules.chosen_kind``)."""
    mostly_whole: bool = False
    """More votes read it as asking for all of a thing than for one detail of it."""
    siblings: tuple[tuple[int, int], ...] = ()
    """The bytes of what the other requests of its sentence ask for."""
    target: int | None = None
    """The first byte of what a later request of its sentence asks for; None for the first."""
    repeats: RequestSpan | None = None
    """The ``span`` of the request of its message that already asks for the same."""
    again: tuple[tuple[int, int], ...] = ()
    """The bytes with which later requests of its message ask for the same."""
    unheard: bool = False
    """Unsettled as the provider gave no answer, and no reader called it a request."""
    reported_replacement: bool = False
    """The original read reported a replacement. This alone authorizes no change."""

    @property
    def refused(self) -> bool:
        """Whether the provider refuses to read it, so that no later read hears more."""
        return self.unheard and self.reason == "refused"

    @property
    def span(self) -> RequestSpan:
        """What its key is minted over: its sentence, and which request of it this is."""
        sentence = self.sentence.byte_start, self.sentence.byte_end
        return sentence if self.target is None else (*sentence, self.target)

    @property
    def settled(self) -> bool:
        return self.status != REQUEST_UNSURE

    @property
    def hold_end(self) -> int:
        """End of the unresolved request, before a separately grounded replacement.

        Keep the whole sentence on a disputed reading or overlapping scope. An
        unbound request can still have an agreed, disjoint replacement.
        """
        sentence, told = self.sentence, self.replacement
        if (self.status == REQUEST_UNSURE and self.reason == "unbound_request"
                and told is not None and self.asked
                and (told.source, told.source_digest) == (sentence.source, sentence.source_digest)
                and sentence.byte_start < told.byte_start < told.byte_end <= sentence.byte_end
                and all(part.source != told.source or (
                    part.source_digest == told.source_digest and part.byte_end <= told.byte_start)
                    for part in (*self.asked, *self.scope))):
            return told.byte_start
        return sentence.byte_end

    @property
    def keeps_rest(self) -> bool:
        return self.replacement is not None or self.reported_replacement


@dataclass(frozen=True, slots=True)
class AddReadRequest:
    """A request of an Add as its message's kept reading lists it.

    Attributes:
        message_ordinal: The message's place in the Add.
        request_key: The key the reading was kept under.
        sentence: The words of its sentence.
        entry: Its kept reading.
        context: The context coordinate the message was read in.
        reading: What the planner reads; None when its words can no longer be read.
        beside: Its sentence asks for something else too, settled or not.
    """

    message_ordinal: int
    request_key: ContentBindingDigest
    sentence: str = field(repr=False)
    entry: TurnRequestV1
    context: ContentBindingDigest
    reading: ReadRequest | None
    beside: bool


# Hook signatures ----------------------------------------------------------------------------
type OnPrepare = Callable[[PrepareFacts], None]
type ParseOverride = Callable[[str, object, HookStore | None, str | None], object | None]
"""(the request text, the old reader's result, the store, the user's previous message) -> None
for the old value, or a value of the old reader's own result type."""
type AddParse = Callable[[AddParseInput], Mapping[str, tuple[SentenceParse, ...]] | None]
"""-> by source id, the parsed sentences of a unit's fresh user sources; None for none."""
type ChatRequests = Callable[[str, tuple[str, ...], HookStore | None], tuple[str, ...] | None]
type ChatAddRequests = Callable[
    [str, tuple[str, ...], HookStore, Sequence[AddReadSource], bool],
    tuple[AskedWords, ...] | None,
]
"""(scope id, an Add's user messages, the store) -> what they ask to forget, in order; None for
the old reader's reading."""
class ReadRequests(Protocol):
    """The received message and its read requests, or None when unavailable."""

    def __call__(
        self, scope_kind: str, scope_id: str, text: str, previous: str, store: HookStore | None,
        *, identity: ReadIdentity | None = None, mode: ReadMode = "turn",
    ) -> tuple[str, tuple[ReadRequest, ...]] | None: ...


type RequestRanges = Callable[
    [str, str, AddReadSource, HookStore], tuple[tuple[ForgetAddRangeV1, ...], bool] | None]
"""(scope id, a user message, its place in its Add, the store) -> where the parse found it to
ask (nowhere in a message it read as asking nothing), and whether a sentence of it is
unsettled; None when no reading is available."""
type OnArm = Callable[[ArmEvent], ArmResult | None]
type OnApplyTxn = Callable[[ApplyEffects], Sequence[RemainRef]]
type OnLoss = Callable[[frozenset[str]], Sequence[RemainRef]]
type VerdictVeto = Callable[[VerdictInput], Veto]
type VerdictAuthority = Callable[[VerdictInput, bool], Veto]
type WithheldRanges = Mapping[str, Sequence[tuple[int, int]]]
"""By row ref (``evidence:<object id>``), message byte ranges ``[start, end)`` to withhold."""
type CommitFilter = Callable[[CommitFilterInput], WithheldRanges]
"""-> the message bytes to withhold, by row. The commit withholds them beside the row's own
withheld spans (their union, as ``memory_commit.withhold_spans`` keeps them) as
``restated_forgotten`` under the Add's run, filled and sealed in the same commit."""
type EgressFilter = Callable[[str, dict[str, object]], dict[str, object]]
"""(request path, request body) -> the body to send."""


@dataclass(slots=True)
class ForgetHooks:
    """The registry: one list per hook, empty by default."""

    on_prepare: list[OnPrepare] = field(default_factory=list[OnPrepare])
    parse_override: list[ParseOverride] = field(default_factory=list[ParseOverride])
    add_parse: list[AddParse] = field(default_factory=list[AddParse])
    chat_requests: list[ChatRequests] = field(default_factory=list[ChatRequests])
    chat_add_requests: list[ChatAddRequests] = field(default_factory=list[ChatAddRequests])
    read_requests: list[ReadRequests] = field(default_factory=list[ReadRequests])
    request_ranges: list[RequestRanges] = field(default_factory=list[RequestRanges])
    on_arm: list[OnArm] = field(default_factory=list[OnArm])
    on_apply_txn: list[OnApplyTxn] = field(default_factory=list[OnApplyTxn])
    on_loss: list[OnLoss] = field(default_factory=list[OnLoss])
    verdict_veto: list[VerdictVeto] = field(default_factory=list[VerdictVeto])
    verdict_authority: list[VerdictAuthority] = field(default_factory=list[VerdictAuthority])
    commit_filters: list[CommitFilter] = field(default_factory=list[CommitFilter])
    egress_filters: list[EgressFilter] = field(default_factory=list[EgressFilter])

    def empty(self) -> bool:
        """Whether no hook is registered."""
        return not any(getattr(self, hook.name) for hook in fields(self))


HOOKS = ForgetHooks()
"""The process's registry. Sites read it; ``install`` functions append to it."""


# Dispatch used by the sites -------------------------------------------------------------------
_FACTS: OrderedDict[str, PrepareFacts] = OrderedDict()
_FACTS_KEPT = 4096
_FACTS_LOCK = threading.Lock()
_RUNNING: ContextVar[PrepareFacts | None] = ContextVar("forget_running", default=None)


def prepared(facts: PrepareFacts) -> None:
    """Tell every ``on_prepare`` hook what a prepare decided, and keep the facts for the
    confirmation in this process (`facts_of`)."""
    with _FACTS_LOCK:
        _FACTS[facts.plan_ref] = facts
        _FACTS.move_to_end(facts.plan_ref)
        while len(_FACTS) > _FACTS_KEPT:
            _FACTS.popitem(last=False)
    for hook in HOOKS.on_prepare:
        hook(facts)


def wants_facts() -> bool:
    """Whether a registered hook reads a prepare's facts (sites build them only then)."""
    return bool(HOOKS.on_prepare or HOOKS.on_arm or HOOKS.on_apply_txn or HOOKS.verdict_veto
                or HOOKS.verdict_authority)


def facts_of(plan_ref: str | None) -> PrepareFacts | None:
    """The facts of the plan's prepare, when this process ran it."""
    if plan_ref is None:
        return None
    with _FACTS_LOCK:
        return _FACTS.get(plan_ref)


def running() -> PrepareFacts | None:
    """The facts of the forget this context runs (`forget_sequence`)."""
    return _RUNNING.get()


@contextmanager
def run_of(facts: PrepareFacts | None) -> Iterator[None]:
    """Make ``facts`` this context's (`running`) while the forget runs."""
    token = _RUNNING.set(facts)
    try:
        yield
    finally:
        _RUNNING.reset(token)


def parsed[T](request: str, old: T, *, store: HookStore | None = None,
              previous: str | None = None) -> T:
    """The request reading to use: the first override's value, else the old reader's."""
    for hook in HOOKS.parse_override:
        value = hook(request, old, store, previous)
        if value is not None:
            return cast(T, value)  # an override returns the old reader's own type
    return old


def add_parsed(request: AddParseInput) -> dict[str, tuple[SentenceParse, ...]]:
    """By source id, the parsed sentences of a unit's fresh user sources; empty with no hook."""
    for hook in HOOKS.add_parse:
        value = hook(request)
        if value is not None:
            return dict(value)
    return {}


def chat_requested(scope_id: str, texts: Sequence[str],
                   store: HookStore | None) -> tuple[str, ...] | None:
    """What an Add's user messages ask to forget, as the first ``chat_requests`` hook reads
    them; None (the old reader's reading) with no hook or no reading."""
    for hook in HOOKS.chat_requests:
        value = hook(scope_id, tuple(texts), store)
        if value is not None:
            return value
    return None


def chat_add_requested(
    scope_id: str, texts: tuple[str, ...], store: HookStore, sources: Sequence[AddReadSource],
    *, ask: bool,
) -> tuple[AskedWords, ...] | None:
    """What an Add's user messages ask to forget, by the readings they were admitted with, or,
    when it may ``ask``, by one made now."""
    for hook in HOOKS.chat_add_requests:
        value = hook(scope_id, texts, store, sources, ask)
        if value is not None:
            return value
    return None


def read_requested(
    scope_kind: str, scope_id: str, text: str, previous: str, store: HookStore | None,
    *, identity: ReadIdentity | None = None, mode: ReadMode = "turn",
) -> tuple[str, tuple[ReadRequest, ...]] | None:
    """The message and requests from the first available reading hook."""
    for hook in HOOKS.read_requests:
        value = hook(scope_kind, scope_id, text, previous, store, identity=identity, mode=mode)
        if value is not None:
            return value
    return None



def armed(event: ArmEvent) -> None:
    """Tell every ``on_arm`` hook, in registration order, that a confirmation started. Each
    hook sees the forms the hooks before it opened."""
    for hook in HOOKS.on_arm:
        result = hook(event)
        if result is not None and result.needles:
            event = replace(event, needles=(*event.needles, *result.needles))


def in_apply(effects: ApplyEffects) -> tuple[RemainRef, ...]:
    """Run the ``on_apply_txn`` hooks inside the apply transaction. A hook may raise
    `Refusal`; the remains the others return are collected."""
    return tuple(remain for hook in HOOKS.on_apply_txn for remain in hook(effects))


_APPLIED: ContextVar[dict[RemainRef, None] | None] = ContextVar("forget_applied", default=None)
"""The remains kept for this context's verdicts, each once, as keys in the order they came: a
sweep of a large scope reports thousands, and finding each new one in a list of all the
earlier ones made keeping them quadratic."""


@contextmanager
def applying() -> Iterator[None]:
    """Keep the remains the ``on_apply_txn`` hooks return for the forgets of the ``with`` body
    (`applied`): the verdicts given in it see them (`verdict`)."""
    token = _APPLIED.set({})
    try:
        yield
    finally:
        _APPLIED.reset(token)


def applied(remains: Sequence[RemainRef]) -> None:
    """Keep the remains of an apply transaction that committed, for this context's verdicts."""
    kept = _APPLIED.get()
    if kept is not None:
        for remain in remains:
            kept.setdefault(remain)


def applied_remains() -> tuple[RemainRef, ...]:
    """The remains this context's committed apply transactions returned (`applying`)."""
    kept = _APPLIED.get()
    return () if kept is None else tuple(kept)


def lost_memories(ids: frozenset[str]) -> tuple[RemainRef, ...]:
    """Collect the plan's losses after the cascade, including changes to visibility."""
    return tuple(row for hook in HOOKS.on_loss for row in hook(ids)) if ids else ()


PER_TARGET_SITES: frozenset[VerdictSite] = frozenset({
    "statement_apply", "statement_spans", "statement_earlier", "statement_cascade"})
"""Verdict sites that answer one target of a plan, not the plan: they keep their own answer,
and the remains of the plan's apply transactions answer only the plan's site (a target's own
outcome never turns ``left_readable`` for them, so they never change what the plan takes)."""


def verdict_wanted(site: VerdictSite) -> bool:
    """Whether a verdict site asks `verdict`: a verdict hook is registered, or an apply
    transaction of this context returned remains and the site answers the whole plan."""
    return bool(HOOKS.verdict_veto or HOOKS.verdict_authority
                or (site not in PER_TARGET_SITES and applied_remains()))


def verdict(request: VerdictInput, old: bool) -> Veto:
    """The final verdict of a site that would answer ``verified``/``swept`` when ``old``.

    With no hook it is ``old``. A registered authority replaces ``old``; every veto is ANDed
    after it. The remains of every hook that did not clear are returned together, with the
    remains this context's apply transactions returned (`applied_remains`): any stops it."""
    left = () if request.site in PER_TARGET_SITES else applied_remains()
    vote = hook_verdict(request, old)
    return Veto(False, (*vote.remains, *left), vote.kind, vote.silent) if left else vote


def hook_verdict(request: VerdictInput, old: bool) -> Veto:
    """Return the independent vote when the caller accounts for applied remains itself."""
    if not HOOKS.verdict_veto and not HOOKS.verdict_authority:
        return VETO_CLEAR if old else Veto(clear=False)
    answers = [authority(request, old) for authority in HOOKS.verdict_authority[:1]]
    if not answers:
        answers.append(VETO_CLEAR if old else Veto(clear=False))
    answers += [veto(request) for veto in HOOKS.verdict_veto]
    stopped = [answer for answer in answers if not answer.clear]
    named = tuple(r for answer in answers for r in answer.remains)
    if not stopped:
        return Veto(remains=named) if named else VETO_CLEAR
    kinds: list[IncompleteKind] = [answer.kind for answer in stopped if answer.kind is not None]
    kind = kinds[0] if kinds else None
    return Veto(clear=False, remains=named, kind=kind,
                unsaid=bool(named) and any(answer.silent for answer in stopped))


def commit_filtered(request: CommitFilterInput) -> dict[str, tuple[tuple[int, int], ...]]:
    """The message byte ranges every ``commit_filters`` hook withholds, by row: their union,
    sorted; an empty range is dropped."""
    found: dict[str, set[tuple[int, int]]] = {}
    for hook in HOOKS.commit_filters:
        for row_ref, ranges in hook(request).items():
            found.setdefault(row_ref, set()).update(
                (start, end) for start, end in ranges if end > start)
    return {row_ref: tuple(sorted(ranges)) for row_ref, ranges in found.items() if ranges}


def egress(path: str, body: dict[str, object]) -> dict[str, object]:
    """The request body after every egress filter (no exemption)."""
    for hook in HOOKS.egress_filters:
        body = hook(path, body)
    return body


def request_ranges(scope_id: str, text: str, source: AddReadSource,
                   store: HookStore) -> tuple[tuple[ForgetAddRangeV1, ...], bool] | None:
    """The ranges to withhold in one user message and whether a sentence of it is unsettled,
    as the first ``request_ranges`` hook reads them; None without a hook or a reading."""
    for hook in HOOKS.request_ranges:
        value = hook(scope_id, text, source, store)
        if value is not None:
            return value
    return None
