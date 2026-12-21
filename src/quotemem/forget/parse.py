"""Read whether a sentence asks the memory to forget, and what it asks, by one typed decision.

Which sentences of an Add's user messages are read is a model decision too: one screen vote
over all their sentences (`screen`) lists those that ask, or may ask, to forget; a message it
gives no reading of is parsed sentence by sentence. The Add's admission and its in-chat forget
read the same parses (`read_messages`), and so does a plugin's read of a turn (`read_text`). A
forget by statement parses every sentence of its words, unless they come from such a read
(``request_key``). The parse is one typed model call with recorded votes (two, and two more
on a split). Its reply gives the kind of request and quotes the words asked by source and exact
text; code finds each quote in its source and rejects a reply whose quote is not an exact
substring. Before a chat request stands, one intent vote checks the proposals against the
complete message. No free text of a reply is read.

A split, an unsure reply or a failed provider returns ``ask``. Admission reads
the original sentence coordinates even when the request remains unresolved.

The module reads no language itself: it holds no pattern, word list or wording, only the prompt
file it sends.
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import json
import logging
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence, Set
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from importlib.resources import files
from itertools import batched, pairwise
from typing import Any, Final, Literal, Protocol, TypedDict, cast, get_args
from uuid import uuid4

from pydantic import ConfigDict, Field

from quotemem.api.memory_forget import MAX_READ_REQUESTS
from quotemem.core import privacy_epoch
from quotemem.core.admission import session_request_family
from quotemem.core.early_check import beyond_latin
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_left import ask_clause
from quotemem.core.forget_match import negated, prohibits_forget
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.forget_remainder import readable_text
from quotemem.core.forget_reword import (
    change_parts,
    code_ranges,
    command_object,
    listed_values,
    possessive_reference,
)
from quotemem.core.forget_time import source_reference
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding
from quotemem.core.message_offsets import MessageByte, MessageOffsets, RenderedByte
from quotemem.core.privacy import clause_pieces, naming_value
from quotemem.core.query import ScopeV1
from quotemem.core.quote_location import NormalizedText
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall_agent import content_terms, distinct_name_head, request_sentences
from quotemem.core.run_inputs import SessionInventoryDurableRunInputV2
from quotemem.core.statement import (
    name_norm,
    own_token,
    statement_digest,
    token_contained,
    token_spans,
)
from quotemem.core.technical_types import ReadAbout, ReadHolding, ReadKind, ReadSource
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Inputs,
    Send,
    SendReply,
    SendRequest,
    Spec,
    call,
    resume,
)
from quotemem.forget.hidden import Span
from quotemem.forget.parse_reply import (
    HELD,
    PARSE_SCHEMA_ID,
    PREVIOUS,
    SCREEN_SCHEMA_ID,
    UNSOURCED,
    ParseReplyV1,
    QuoteV1,
    RequestAnswer,
    ScreenReplyV1,
)
from quotemem.forget.plan import VALUE, PlanRequest
from quotemem.forget.request_record import ParsedRequest
from quotemem.forget.rules import asks_topic, chosen_kind, limits_apart, limits_within
from quotemem.ingestion.forget_requests import (
    MAX_CHAT_FORGETS,
    command_target,
    direct_object,
    points_back,
    reports_change,
    requested,
    unlabelled,
    withdrawn,
)
from quotemem.service.forget_hooks import (
    AddParseInput,
    AddReadRequest,
    AddReadSource,
    AddTurnSource,
    AskedAt,
    AskedWords,
    ForgetHooks,
    HookStore,
    OwnNameReading,
    ReadIdentity,
    ReadMode,
    ReadQuote,
    ReadRequest,
    ReadVariant,
    RequestRange,
    SentenceParse,
    add_read_slot,
)
from quotemem.service.request_key import mint, turn_context
from quotemem.store.forget_ledger import (
    MAX_READING_QUOTES,
    ForgetLedger,
    ForgetTurnRequestsV1,
    RequestQuoteV1,
    RequestReadingV1,
    TurnRequestV1,
    UnsettledRangeV1,
    ledger_behind,
)
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    EntityNameRows,
    EvidenceRows,
    MemoryTableRows,
    RunRows,
)
from quotemem.store.metadata import StrictModel

Kind = ReadKind
"""What a request asks to forget: all of an entity, its names, a tie to the user, one property,
one value, or one statement."""
About = ReadAbout
NoneReason = Literal["dismissal", "reminder", "question", "instruction", "plan", "report", "none"]
Confidence = Literal["agreed", "split", "unsure", "unavailable", "refused"]
"""How a parse was settled: the votes agreed, or the safe side after a split, an unsure answer
or no usable answer."""
Unmet = Literal["command", "doubt"]
"""Why a sentence the count calls no request is still answered: others heard a command in it
too, or a single reader called it a request, which counts in a message without another."""
D7Outcome = Literal["request", "store", "store_hidden"]
"""What an Add does with a sentence's facts: none stored (a request), stored, or stored hidden
from recall until the user answers."""


_log = logging.getLogger(__name__)

KINDS: Final[tuple[Kind, ...]] = get_args(Kind)
_NAMES: Final[Kind] = "names"
_ATTRIBUTE: Final[Kind] = "attribute"
_CLAIM: Final[ReadHolding] = "claim"
_UNCLEAR: Final[About] = "unclear"
_DISMISSAL: Final = get_args(NoneReason)[0]
_QUESTION: Final = get_args(NoneReason)[2]
_INSTRUCTION: Final = get_args(NoneReason)[3]
_PLAN: Final = get_args(NoneReason)[4]
_REPORT: Final = get_args(NoneReason)[5]
_COMMAND, _DOUBT = get_args(Unmet)
PARSE_DECISION: Final = "forget_parse"
PARSE_PROMPT_VERSION: Final = "forget-parse-v2"
PARSE_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-parse-v2.txt").read_text(encoding="utf-8")
PARSE_PROMPT_DIGEST: Final = hashlib.sha256(PARSE_PROMPT.encode("utf-8")).hexdigest()
"""SHA-256 of the system prompt every parse vote sends."""
BESIDE_PROMPT_VERSION: Final = "forget-parse-beside-v1"
BESIDE_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-parse-beside-v1.txt").read_text(encoding="utf-8")
BESIDE_PROMPT_DIGEST: Final = hashlib.sha256(BESIDE_PROMPT.encode("utf-8")).hexdigest()
"""The parse's prompt and its digest for a sentence shown with the message before it, which
it may point at (`parse`)."""
QUESTION_PROMPT_VERSION: Final = "forget-parse-question-v1"
QUESTION_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-parse-question-v1.txt").read_text(encoding="utf-8")
QUESTION_PROMPT_DIGEST: Final = hashlib.sha256(QUESTION_PROMPT.encode("utf-8")).hexdigest()
"""The parse's prompt and its digest for a sentence a vote read as a question (`parse`)."""
PARSE_MAX_TOKENS: Final = 600
PARSE_TIMEOUT_MS: Final = 20_000
MAX_SENTENCES_BEFORE: Final = 12
MAX_SENTENCES_AFTER: Final = 3
"""The sentences offered around the target: earlier ones a reference back may quote, and a few
after it that may say what changed."""
READING_KEYS: Final = tuple(ParseReplyV1.model_fields)
"""The keys a vote's readings settle on, one per reply field."""
_KIND_KEY: Final = READING_KEYS[1]
_ABOUT_KEY: Final = READING_KEYS[2]
_SCOPE_KEY: Final = READING_KEYS[4]
_REPLACEMENT_KEY: Final = READING_KEYS[5]
_REQUEST_KEY: Final = READING_KEYS[0]
_ASKED_KEY: Final = READING_KEYS[3]
_NONE_REASON_KEY: Final = READING_KEYS[-1]
_YES: Final = get_args(RequestAnswer)[0]
_NO: Final = get_args(RequestAnswer)[1]
_UNSURE: Final = get_args(RequestAnswer)[2]
_AGREED: Final[Confidence] = "agreed"
_DISPUTED: Final[Confidence] = "split"
_OUTAGE: Final[Confidence] = "unavailable"
"""The provider gave no answer, and may give one later."""
_REFUSED: Final[Confidence] = "refused"
"""The provider refused the call for good, or gave no valid reply: an answer, not an outage."""
UNSURE: Final = frozenset({_UNSURE})
"""The canonical readings that mean unsure, for every key."""


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, frozen=True)


class Parse(_Frozen):
    """The parse of one sentence of a user message.

    ``confidence`` other than ``agreed`` is the safe side: ``is_request`` is True and nothing
    else is known (``kind`` None). An agreed request with a ``kind`` the votes split on keeps
    ``kind`` None (a doubtful kind); ``asked`` is empty when they split on the words.
    """

    version: Literal[1] = 1
    sentence: Span
    is_request: bool
    kind: Kind | None
    about: About | None
    asked: list[Span]
    scope: list[Span]
    replacement: Span | None
    none_reason: NoneReason | None
    confidence: Confidence
    decision_id: str | None
    projection_ready: bool = False
    whole: bool = False
    part_only: bool = Field(default=False, exclude_if=lambda value: not value)
    """A settled request for all of who or what its words name: its kind is one of
    `_WHOLE_KINDS` (``entity`` or ``tie``), or every vote that answered gave one of the two."""

    split: bool = Field(default=False, exclude_if=lambda value: not value)
    """The votes did not agree on ``kind``: the store chose it (``rules.chosen_kind``)."""
    mostly_whole: bool = Field(default=False, exclude_if=lambda value: not value)
    """More votes read it as asking for all of a thing than for one detail of it."""
    unnamed: bool = False
    """An unsettled request that could not name what it asks (`Reading.unnamed`)."""
    pending_start: int | None = Field(default=None, exclude=True)
    """A disjoint replacement before every possible target of an unresolved read."""

    pending_end: int | None = Field(default=None, exclude=True)
    """Start of a replacement that follows every proposed target."""

    @property
    def held_sentence(self) -> Span:
        """Only the disputed part is held. A settled read always uses its full sentence."""
        if self.settled or (self.pending_start is None and self.pending_end is None):
            return self.sentence
        return Span(source=self.sentence.source, start=self.pending_start or self.sentence.start,
                    end=self.pending_end or self.sentence.end)

    variants: tuple[tuple[tuple[Span, ...], tuple[Span, ...]], ...] = Field(
        default=(), exclude=True)
    """Per-vote target and scope quotes for an immediate, source-bound part decision."""

    possible_referent: Span | None = Field(default=None, exclude=True)
    """A disputed referent for a question only. Never an actionable target."""

    unmet: Unmet | None = Field(default=None, exclude=True)
    """No request by the count, though a reader called it one or every reader heard a command
    to forget something it names. It takes nothing and holds nothing: it is only answered."""

    unheard: bool = Field(default=False, exclude=True)
    """Unsettled for want of an answer, and no reader called it a request."""

    attribute_vote: bool = False
    """At least one vote read an attribute. Only used for reporting possible loss."""

    @property
    def settled(self) -> bool:
        """Whether the votes agreed on whether the sentence is a request."""
        return self.confidence == _AGREED


@dataclass(frozen=True)
class ParseContext:
    """A user message (NFC), its sentences as the plugins split it, the previous message, and
    the names the user's memories hold that the message shows (`held_names`)."""

    text: str = field(repr=False)
    previous: str = field(repr=False)
    sentences: tuple[tuple[int, int], ...]
    held: tuple[str, ...] = field(default=(), repr=False)
    received: str = field(default="", repr=False)
    received_previous: str = field(default="", repr=False)
    identity: ReadIdentity | None = None
    binding: str = ""
    add_turn: str | None = field(default=None, repr=False)
    scope_id: str = ""
    mode: ReadMode = "turn"
    screen_passes: tuple[tuple[int, str], ...] = ()
    epoch: int = field(default_factory=privacy_epoch.current, repr=False, compare=False)

    @classmethod
    def of(cls, text: str, previous: str = "", held: Sequence[str] = ()) -> ParseContext:
        """The received context together with its normalized parse inputs."""
        normalized = unicodedata.normalize("NFC", text)
        return cls(normalized, unicodedata.normalize("NFC", previous),
                   tuple(request_sentences(normalized)), tuple(held), text, previous)

    def key(self, sentence: int) -> str:
        """The id a sentence is offered under (``s1`` for the first)."""
        return f"s{sentence + 1}"

    def offered(self, sentence: int) -> range:
        """The sentences offered with a target sentence."""
        return range(max(0, sentence - MAX_SENTENCES_BEFORE),
                     min(len(self.sentences), sentence + 1 + MAX_SENTENCES_AFTER))

    def texts(self, sentence: int) -> dict[str, str]:
        """The quoted texts of one parse: the offered sentences by id, and the previous message."""
        texts = {self.key(index): self.text[start:end]
                 for index in self.offered(sentence)
                 for start, end in (self.sentences[index],)}
        texts[PREVIOUS] = self.previous
        if self.held:
            texts[HELD] = json.dumps(list(self.held), ensure_ascii=False)
        return texts

    def span(self, sentence: int) -> Span:
        """A sentence's span in the message."""
        start, end = self.sentences[sentence]
        return Span(source="message", start=start, end=end)

    def words(self, span: Span) -> str:
        """The characters a span covers."""
        return (self.text if span.source == "message" else self.previous)[span.start:span.end]


@dataclass(frozen=True)
class Reading:
    """What a typed call decided, per reading key: the accepted canonical value (None when not
    accepted) and how it was settled."""

    values: Mapping[str, str | None]
    reasons: Mapping[str, Confidence]
    decision_id: str | None
    kinds: tuple[str, ...] = ()
    """The kind each vote that read a request gave, settled or not (a vote unsure whether the
    sentence asks anything gives no kind: "my friend Nora" read entity by three votes and
    unsure by one asks for her whole)."""
    unnamed: bool = False
    """Whether a vote read a request and could name nothing it asks ("forget what I just
    said" shown without the message before it)."""
    unanimous: bool = False
    """Whether every vote asked was answered and read a request."""
    asked: tuple[str, ...] = ()
    """The quotes each vote that read a request gave, settled or not."""
    scopes: tuple[str, ...] = ()
    """Each request vote's scope, including an empty scope."""
    replacements: tuple[str, ...] = ()
    """Each request vote's replacement, including an empty one."""
    denied: bool = False
    suffix: str | None = None
    prefix: int | None = None
    field_request: str | None = None
    """The one complete field list every affirmative reader identified."""
    possible_referent: str | None = None
    """The common source coordinates when only the referent is in dispute."""
    joined: str | None = None
    """The one quote that holds every quote of all but one reader (`_joined_majority`)."""
    tied: str | None = None
    """On a tie, the one quote that holds every quote of half the readers when the other half
    read a request and quoted nothing (`_joined_majority`): the only change anybody named."""
    called: bool = False
    """Whether a vote called it a request, or could not tell."""
    denials: tuple[str | None, ...] = ()
    """What each vote that read no request heard instead."""
    question: bool = False
    """Whether a vote read no request because the sentence is a question."""
    abstained: bool = False
    """An explicit unsure reply, distinct from a denial or a missing ballot."""


class ParseDecider(Protocol):
    """Runs the parse decision over quoted texts for one target id (the wiring binds the typed
    call envelope with recorded votes). ``question`` reads a target worded as a question by
    the prompt for that."""

    def __call__(self, texts: Mapping[str, str], target: str, *,
                 question: bool = False) -> Reading: ...


def render(texts: Mapping[str, str], target: str) -> str:
    """The user message of one vote: the offered sentences in order, the target, the previous
    message and the held names (when there are), as JSON."""
    sentences = [{"id": key, "text": text} for key, text in texts.items()
                 if key not in (PREVIOUS, HELD)]
    message: dict[str, object] = {"task": "parse", "sentences": sentences, "target": target,
                                  "previous": texts.get(PREVIOUS, "")}
    if HELD in texts:
        message[HELD] = json.loads(texts[HELD])
    return json.dumps(message, ensure_ascii=False)


def _located(quote: QuoteV1, texts: Mapping[str, str],
             target: str | None = None) -> tuple[str, int, int] | None:
    """Where a quote stands in its offered text, or None when it is not an exact substring.
    A quote that names no source (`UNSOURCED`) is words of the ``target`` sentence alone. With
    no message before this one, "previous" can only mean a sentence shown here: the one
    sentence that holds the quoted words is where it stands."""
    key = target if quote.source == UNSOURCED else quote.source
    words = unicodedata.normalize("NFC", quote.text)
    if key == PREVIOUS and words and not texts.get(PREVIOUS):
        homes = [name for name, text in texts.items()
                 if name != HELD and words in unicodedata.normalize("NFC", text)]
        key = homes[0] if len(homes) == 1 else None
    source = None if key is None else texts.get(key)
    if key is None or key == HELD or source is None or not words:
        return None
    normalized = unicodedata.normalize("NFC", source)
    at = normalized.find(words)
    if at < 0 or normalized.find(words, at + 1) >= 0:
        return None
    return key, at, at + len(words)


def _coordinates(quotes: Sequence[QuoteV1], texts: Mapping[str, str],
                 target: str | None = None) -> str | None:
    # An empty quote beside one that names words names nothing more.
    worded = [quote for quote in quotes if quote.text] or quotes
    found = [_located(quote, texts, target) for quote in worded]
    if any(place is None for place in found):
        return None
    return json.dumps(sorted({place for place in found if place is not None}))


def read(reply: ParseReplyV1, texts: Mapping[str, str],
         target: str | None = None) -> dict[str, str] | None:
    """One vote's canonical readings by key, ids and coordinates only; None for a reply that
    quotes words not in its source. A request that quotes nothing says it cannot name what it
    asks from what it was shown (`Reading.unnamed`). ``target`` is the id of the sentence the
    vote was asked about, where a quote without a source must stand."""
    if reply.request != _YES:
        denied = reply.request == _NO
        return {"request": reply.request, "kind": "none" if denied else _UNSURE,
                "about": "none", "asked": "[]", "scope": "[]", "replacement": "null",
                "none_reason": reply.none_reason if denied else _UNSURE}
    asked = _coordinates(reply.asked, texts, target)
    scope = _coordinates(reply.scope, texts, target)
    replacement = _coordinates(
        [] if reply.replacement is None else [reply.replacement], texts, target)
    if asked is None or scope is None or replacement is None:
        return None
    return {"request": reply.request, "kind": reply.kind, "about": reply.about, "asked": asked,
            "scope": scope, "replacement": replacement, "none_reason": "not_applicable"}


def _spans(value: str | None, sentence: int, context: ParseContext) -> list[Span]:
    """Spans of a canonical coordinate list, in message coordinates."""
    if value is None:
        return []
    spans: list[Span] = []
    starts = {context.key(index): context.sentences[index][0]
              for index in context.offered(sentence)}
    for source, start, end in json.loads(value):
        if source == PREVIOUS:
            spans.append(Span(source="previous", start=start, end=end))
        else:
            spans.append(Span(source="message", start=starts[source] + start,
                              end=starts[source] + end))
    return spans


def _agreed(reading: Reading, key: str) -> str | None:
    value = reading.values.get(key)
    return value if reading.reasons.get(key) == _AGREED and value not in UNSURE else None


def _widest(asked: Sequence[str]) -> str | None:
    """The quote that holds every other one, when each vote quotes one run of words: "Bella" and
    "everything about Bella" ask for the same thing in fewer or more of its words, and the
    wider quote asks for no more than the sentence does. None when two quotes only overlap or
    lie apart, or one is of another message."""
    quotes = [json.loads(vote) for vote in asked]
    if not quotes or any(len(quote) != 1 for quote in quotes):
        return None
    wide = max((quote[0] for quote in quotes), key=lambda span: span[2] - span[1])
    return json.dumps([wide]) if all(
        source == wide[0] and wide[1] <= start and end <= wide[2]
        for ((source, start, end),) in quotes) else None


def _common_objects(asked: Sequence[str], unattended: Callable[[], bool] | None) -> str | None:
    """With nobody to ask, keep one complete list whose words every reader quoted.

    The objects must be separate and match in order, each inside the corresponding
    quote of every other reader. Never join parts of different lists.
    """
    if unattended is None or not asked:
        return None
    lists: list[list[tuple[str, int, int]]] = [json.loads(vote) for vote in asked]
    size = len(lists[0])
    if size < 2 or any(len(items) != size for items in lists):
        return None
    common = min(lists, key=lambda items: sum(end - start for _, start, end in items))
    for items in lists:
        if any(a[0] == b[0] and a[2] > b[1] for a, b in pairwise(items)):
            return None
        for (source, start, end), (key, low, high) in zip(items, common, strict=True):
            if source == PREVIOUS or source != key or not start <= low < high <= end:
                return None
    return json.dumps(common) if unattended() else None


type Holds = Callable[[str], ReadHolding | None]
"""What the store holds under exactly these words (`held_under`)."""


def _split_kind(voted: Sequence[str], held: ReadHolding | None,
                unattended: Callable[[], bool] | None) -> Kind | None:
    """The kind of a request whose votes agree on the words asked and split on the kind alone.

    The store decides among the kinds voted. Words that are a stored name ask for their bearer
    when facts are told of it, and for the name when the name is all the store holds. Words no
    one bears ask for the kind most votes gave. On an unattended two-two split between a
    subject and a fact or attribute, the whole pick judges each candidate unless the words
    match a stored claim."""
    kinds = [kind for kind in KINDS if kind in voted]
    if not kinds:
        return None
    if held is not None and held != _CLAIM:
        subject: tuple[Kind, ...] = (KINDS[0], KINDS[2])
        for kind in (*subject, _NAMES) if held == "facts" else (_NAMES, *subject):
            if kind in kinds:
                return kind
    if (held is None and len(kinds) == 2 and kinds[0] in _WHOLE_KINDS
            and kinds[1] in (_ATTRIBUTE, KINDS[-1])
            and voted.count(kinds[0]) == voted.count(kinds[1]) == 2
            and unattended is not None and unattended()):
        return kinds[0]
    order: tuple[Kind, ...] = (*KINDS[3:], KINDS[0], KINDS[2])
    ranked: list[Kind] = [kind for kind in order if kind in kinds]
    return max(ranked, key=voted.count) if ranked else _NAMES


def _dismissed(reason: str | None) -> bool:
    """Whether a reader heard a conversational dismissal."""
    return reason == _DISMISSAL


def _unsettled(span: Span, reading: Reading, confidence: Confidence) -> Parse:
    """A sentence that may ask to forget something: the safe side, nothing else is known."""
    return Parse(sentence=span, is_request=True, kind=None, about=None, asked=[], scope=[],
                 replacement=None, none_reason=None, confidence=confidence,
                 decision_id=reading.decision_id, unnamed=reading.unnamed,
                 unheard=confidence in (_OUTAGE, _REFUSED) and not reading.called)


def _unmet(reading: Reading, text: str) -> Unmet | None:
    """Whether a sentence the count calls no request is answered all the same. What a reader
    heard as the report of something said or done asks for nothing."""
    heard = set(reading.denials)
    if reading.kinds and _REPORT not in heard:
        return _COMMAND if heard & {_INSTRUCTION, _DISMISSAL, _PLAN} else _DOUBT
    return _COMMAND if heard and heard <= {_INSTRUCTION, _DISMISSAL} and (
        command_objects(text)) else None


def _covering_scope(scopes: Sequence[str]) -> str | None:
    """Keep one actually voted set of limits that covers every quoted limit."""
    for candidate in scopes:
        limits = json.loads(candidate)
        if limits and all(any(k == key and a <= low < high <= b for k, a, b in limits)
                          for vote in scopes for key, low, high in json.loads(vote)):
            return candidate
    return None


def _held_target(
    context: ParseContext, sentence: int, reading: Reading,
) -> tuple[str, str] | None:
    """Resolve an entity only where at least three readers quote its sole held name.

    For a nested description the other words must also have been quoted as
    a limit. Never promote a second, unrelated target from one ballot.
    """
    key = context.key(sentence)
    text = context.words(context.span(sentence))
    name, = context.held
    if not name or text.count(name) != 1 or len(reading.asked) != len(reading.scopes):
        return None
    low = text.index(name)
    high = low + len(name)
    votes = [json.loads(v) for v in reading.asked]
    matching = [i for i, parts in enumerate(votes)
                if any(k == key and a <= low < high <= b for k, a, b in parts)]
    if len(matching) < 3:
        return None
    first = [votes[i][0] for i in matching]
    extras = {tuple(parts[1]) for parts in votes if len(parts) == 2}
    # The same trailing words are one reading whether a reader quotes them beside the
    # entity or as its limit: only the field differs, never the target.
    beside = {tuple(limit) for scope in reading.scopes for limit in json.loads(scope)}
    if (len(matching) == len(votes) and all(part == first[0] for part in first)
            and all(k == KINDS[0] for k in reading.kinds)
            and len(extras) == 1 and all(k == key and a >= high
                                         and possessive_reference(text[a:b]) for k, a, b in extras)
            and all(part[0] == key and part[1] <= low < high <= part[2] for part in first)
            and beside <= extras
            and any(len(vote) == 1 for vote in votes)
            and all(len(vote) <= 2 for vote in votes)):
        # The entity itself is the common target of the whole-entity votes.
        # Leave all longer alternatives attached for the candidate checks.
        return json.dumps(first[:1]), "[]"
    limits = sorted({(k, a, b) for i in matching
                     for k, a, b in json.loads(reading.scopes[i])})
    if (not limits or any(k != key or b > low for k, _, b in limits)
            or any(len(vote) != 1 for vote in votes)
            or any(tuple(vote[0]) not in limits for i, vote in enumerate(votes)
                   if i not in matching)
            or sum(part == [key, low, high] for part in first) < 2):
        return None
    return json.dumps([[key, low, high]]), json.dumps(limits)


def _all_heard(context: ParseContext, text: str, asked: Sequence[Span], beside: Sequence[Span],
               *, alone: bool, question: bool) -> bool:
    """Whether three readers of four leave nothing of a sentence unread that the fourth, who
    heard no request, may have meant: the words they ask for are all that is commanded, or
    they quote a limit or a new value beside them. ``alone``: nobody can be asked instead."""
    if len(asked) == 1 and context.words(asked[0]) == direct_object(unlabelled(text)):
        return True
    return bool(asked) and not question and (alone or any(
        limit.source != part.source or limit.end <= part.start or part.end <= limit.start
        for limit in beside for part in asked))


def _agreed_objects(reading: Reading, unattended: Callable[[], bool] | None) -> str | None:
    """Keep a supported list even if one reader enclosed it in a single quote."""
    wide = _widest(reading.asked)
    if wide:
        # One long extension need not have been requested by the other three.
        if reading.joined and reading.joined != wide and unattended and unattended():
            return reading.joined
        return wide
    if reading.joined and reading.unanimous and len(reading.asked) == 4:
        lists = [vote for vote in reading.asked if len(json.loads(vote)) > 1]
        if len(lists) == 3:
            # Require a submitted partition with the same boundaries in all three
            # lists, inside the single enclosing quote. A gap names no object.
            (source, start, end), = json.loads(reading.joined)
            if all(key == source and start <= low < high <= end
                   for vote in lists for key, low, high in json.loads(vote)):
                return _common_objects(lists, unattended)
    return _common_objects(reading.asked, unattended)


def _listed(reading: Reading, unattended: Callable[[], bool] | None) -> str | None:
    """The one list all readers but one quote (`_common_objects`), when that one read a
    request and quoted nothing: it names no other words, so it does not veto them."""
    named = [vote for vote in reading.asked if vote != "[]"]
    return _common_objects(named, unattended) if (
        reading.unanimous and len(named) == len(reading.asked) - 1 >= 3) else None


def _voted(reading: Reading) -> list[tuple[str, str]]:
    """Each request vote's words and limit, for the part decision; a reader who quoted
    nothing, not even a limit, offers no reading of its own."""
    if len(reading.scopes) != len(reading.asked):
        return []
    return [(words, limit) for words, limit in zip(reading.asked, reading.scopes, strict=True)
            if words != "[]" or limit != "[]"]


def _protected_scope(reading: Reading, agreed: str | None, asked: str | None,
                     unattended: Callable[[], bool] | None) -> str | None:
    """A majority on the target does not veto a separately quoted exception."""
    if (not agreed or not asked or reading.field_request or not reading.unanimous
            or len(set(reading.scopes)) < 2 or not unattended or not unattended()):
        return agreed
    # A selector inside a target is already part of its wording.
    protected = [*json.loads(asked), *json.loads(agreed)]
    if all(any(source == key and start <= low < high <= end
               for source, start, end in protected)
           for vote in reading.scopes for key, low, high in json.loads(vote)):
        return agreed
    return _covering_scope(reading.scopes)


def _nested_target(reading: Reading, key: str, unattended: Callable[[], bool] | None) -> str | None:
    """After an abstention only a repeated enclosing quote can name the shared object."""
    if (not reading.abstained or len(reading.asked) != 3 or unattended is None
            or set(reading.scopes) != {"[]"} or set(reading.replacements) != {"[]"}):
        return None
    wide = _widest(reading.asked)
    return wide if (wide and reading.asked.count(wide) >= 2
                    and json.loads(wide)[0][0] == key and unattended()) else None


def _attribute_limit(reading: Reading, unattended: Callable[[], bool] | None) -> bool:
    """On a tie keep a restriction both detail readers quoted in exactly the same place."""
    details = {_ATTRIBUTE, KINDS[-1]}
    if set(reading.kinds) == details:
        return True
    if (unattended is None or len(reading.kinds) != len(reading.scopes)
            or len(set(reading.scopes)) != 2 or reading.scopes.count("[]") != 2):
        return False
    limited = [kind for kind, limit in zip(reading.kinds, reading.scopes, strict=True)
               if limit != "[]"]
    return len(limited) == 2 and _ATTRIBUTE in limited and set(limited) <= details and unattended()


def _replacement_value(
    reading: Reading, context: ParseContext, sentence: int, asked: str | None, scope: str | None,
    unattended: Callable[[], bool] | None,
) -> str | None:
    """A tied update in a separate sentence leaves the command without an inline correction."""
    if reading.denied and len(set(reading.replacements)) > 1:
        return _covering_scope(reading.replacements)
    value = _agreed(reading, "replacement")
    if (value is not None or not reading.unanimous or not asked or scope != "[]"
            or set(reading.asked) != {asked} or reading.replacements.count("[]") != 2
            or any(key != context.key(sentence) for key, _, _ in json.loads(asked))
            or unattended is None):
        return value
    updates = [q for q in reading.replacements if q != "[]"]
    wide = _widest(updates) if len(updates) == 2 else None
    if wide and json.loads(wide)[0][0] == context.key(sentence + 1) and unattended():
        return "[]"
    return None


def from_reading(sentence: int, context: ParseContext, reading: Reading, *,
                 holds: Holds | None = None, unattended: Callable[[], bool] | None = None) -> Parse:
    """The parse of a sentence from the typed call's readings (the safe side unless the votes
    agreed whether it is a request). With ``holds``, votes that name the same words and split
    on the kind alone are settled by what the store holds under them (`_split_kind`)."""
    span = context.span(sentence)
    request = _agreed(reading, "request")
    text = context.words(span)
    dismissed = withdrawn(text)
    if dismissed or reports_change(text) or prohibits_forget(text):
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=_DISMISSAL if dismissed else None,
                     confidence=_AGREED, decision_id=reading.decision_id)
    listed = _listed(reading, unattended) if request == _YES and reading.unnamed else None
    if request is None or (request == _YES and reading.unnamed and listed is None):
        reason = reading.reasons.get("request", "unavailable")
        confidence: Confidence = _UNSURE if reason == _AGREED else reason
        return _unsettled(span, reading, confidence)
    if request == _NO:
        reason_value = _agreed(reading, "none_reason")
        none_reason = next((choice for choice in get_args(NoneReason)
                            if choice == reason_value), None)
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=none_reason, confidence=_AGREED,
                     decision_id=reading.decision_id,
                     unmet=_unmet(reading, text))
    kind_value = _agreed(reading, "kind")
    about_value = _agreed(reading, "about")
    # The message can be an instruction to disregard what another
    # person said. A dismissal vote, or a split between that person's
    # whole identity and one attribute, cannot authorize a deletion.
    if (about_value not in (_USER, _UNCLEAR, None) and (
            reading.denied or (len(set(reading.asked)) > 1
                               and _ATTRIBUTE in reading.kinds
                               and _WHOLE_KINDS.intersection(reading.kinds)))):
        return _unsettled(span, reading, "split")
    asked_value = _agreed(reading, "asked")
    if reading.field_request:
        asked_value = reading.field_request
        kind_value = _ATTRIBUTE
    if asked_value is None and (reading.unanimous or reading.denied):
        asked_value = listed or _agreed_objects(reading, unattended)
    if asked_value is None:
        asked_value = _nested_target(reading, context.key(sentence), unattended)
    scope_value = _agreed(reading, "scope")
    if reading.field_request:
        scope_value = "[]"
    elif _agreed(reading, "replacement") == "[]":
        if (reading.unanimous and len(set(reading.asked)) == 1 and asked_value
                and scope_value is None and len(reading.scopes) == len(reading.asked)):
            # Keep a quoted exception on an attribute. An unresolved time or
            # value limit still needs a decision before projecting the request.
            if (kind_value is None and about_value == _USER
                    and _attribute_limit(reading, unattended)):
                scope_value = _covering_scope(reading.scopes)
                if scope_value:
                    kind_value = _ATTRIBUTE
            elif kind_value == KINDS[0] and "[]" not in reading.scopes:
                scope_value = _covering_scope(reading.scopes)
        if (kind_value == KINDS[0] and not asked_value and len(context.held) == 1
                and not reading.denied and not reading.question):
            resolved = _held_target(context, sentence, reading)
            if resolved:
                asked_value, scope_value = resolved
    if reading.denied and len(set(reading.scopes)) > 1:
        # Who heard no request heard no limit and no new value. Keep what the others quoted.
        scope_value = _covering_scope(reading.scopes)
    if asked_value is None:
        # After every narrower resolution: the words all but one reader hold in common, or
        # on a tie the words half the readers name when the other half name nothing.
        asked_value = reading.joined or reading.tied
    # Pass the readers' own target and scope coordinates along. Agreement
    # about the request cannot be supplied by the later part vote.
    voted = _voted(reading)
    variants = ()
    if ((reading.unanimous or len(reading.asked) >= 3 and not reading.denied)
            and not reading.field_request and kind_value is not None
            and asked_value and len(voted) >= 2 and len(set(voted)) > 1):
        variants = tuple(
            (tuple(_spans(words, sentence, context)), tuple(_spans(limit, sentence, context)))
            for words, limit in voted)
        # A qualifier already inside the agreed words adds no limit. This
        # also applies to an entity such as the user's previous flight.
        # Never discard a separate limit or a missing vote.
        agreed = _spans(asked_value, sentence, context)
        if (scope_value is None and reading.reasons.get("scope") == _DISPUTED
                and len(agreed) == 1 and all(
                    part.source == agreed[0].source
                    and agreed[0].start <= part.start < part.end <= agreed[0].end
                    for _, limits in variants for part in limits)):
            scope_value = "[]"
    replacement_value = _replacement_value(
        reading, context, sentence, asked_value, scope_value, unattended)
    # Readers can quote a value or its enclosing clause. The wider quote
    # only protects text, and cannot resolve disagreement on a target.
    if (replacement_value is None and reading.unanimous and reading.suffix is not None
            and _agreed(reading, _ASKED_KEY) and scope_value is not None):
        # A shared component could be withheld on both sides. Only
        # distinct names with a common ending can safely share a word.
        told, = _spans(reading.suffix, sentence, context)
        words = content_terms(context.words(told))
        parts = _spans(asked_value, sentence, context)
        if any(words & content_terms(context.words(part)) for part in parts) and not (
                len(parts) == 1 and kind_value == KINDS[0]
                and distinct_name_head(context.words(parts[0]), context.words(told))):
            return _unsettled(span, reading, "split")
        replacement_value = reading.suffix
    replacement = _spans(replacement_value, sentence, context)
    asked = _spans(asked_value, sentence, context)
    scope_value = _protected_scope(reading, scope_value, asked_value, unattended)
    scope = _spans(scope_value, sentence, context)
    if scope_value is None and asked and not replacement:
        # A separate limit can only narrow a request. Keep its coordinates even
        # when some readers missed it, without settling the reading or its kind.
        apart = _spans(_covering_scope(reading.scopes), sentence, context)
        scope = [part for part in apart if part.source == span.source
                 and span.start <= part.start < part.end <= span.end
                 and all(word.source != part.source or word.end <= part.start
                         or part.end <= word.start for word in asked)]
    if reading.denied and not _all_heard(
            context, context.words(span), asked, (*scope, *replacement),
            alone=unattended is not None and unattended(), question=reading.question):
        return _unsettled(span, reading, "split")
    split = False
    if kind_value is None and asked and holds is not None:
        words = " ".join(context.words(part) for part in asked)
        # Separate quotes can name separate facts. Their joined text is not one subject.
        chosen = _split_kind(reading.kinds, holds(words), unattended if len(asked) == 1 else None)
        kind_value, split = chosen, chosen_kind(chosen, reading.kinds)
    if about_value is None and kind_value is not None:
        # Whose it is decides only whether a name asked is the user's own: a name the votes do
        # not agree on is not read as one, so the user's own names stay protected.
        about_value = _UNCLEAR
    return Parse(
        sentence=span, is_request=True,
        kind=next((kind for kind in KINDS if kind == kind_value), None),
        about=next((about for about in get_args(About) if about == about_value), None),
        asked=asked,
        scope=scope,
        replacement=replacement[0] if replacement else None, none_reason=None,
        confidence=_AGREED, decision_id=reading.decision_id,
        projection_ready=None not in (kind_value, about_value, asked_value, scope_value,
                                      replacement_value),
        whole=kind_value in _WHOLE_KINDS or (kind_value is None and bool(reading.kinds)
                                             and all(k in _WHOLE_KINDS for k in reading.kinds)),
        attribute_vote=_ATTRIBUTE in reading.kinds, variants=variants, split=split,
        mostly_whole=sum((kind in _WHOLE_KINDS) - (kind in _DETAIL_KINDS)
                         for kind in reading.kinds) > 0)


def parse(sentence: int, context: ParseContext, *, decide: ParseDecider,
          holds: Holds | None = None, unattended: Callable[[], bool] | None = None) -> Parse:
    """Parse one sentence of a user message (its index in ``context.sentences``).

    The sentence is read without the user's previous message first: shown it at once, the model
    took a "never mind" said after the name of the user's cat for a request to forget the cat.
    It is read beside that message (`BESIDE_SPEC`) only when that first reading asks and cannot
    name what ("forget what I just said"), or dismisses it: "forget it" reads as a dismissal
    alone. A dismissal becomes a request only when each of two readings made one after the
    other beside the message names one by every vote: a vote that says no, is unsure or gets
    no valid answer keeps it a dismissal.

    A sentence a vote read as a question is read once more by the prompt for one
    (`QUESTION_SPEC`), which tells a question asking for the forgetting ("could you forget where
    I live?") from one about it ("can you forget things?"). It is a request when every vote
    names one, and unsettled, so the user is asked, when the votes differ."""
    key, texts = context.key(sentence), context.texts(sentence)
    alone = {**texts, PREVIOUS: ""}

    def names(reading: Reading, read: Parse) -> bool:
        return reading.unanimous and read.settled and read.is_request and bool(read.asked)

    first = decide(alone, key)
    # A tie leaves words unnamed that the message before may name ("forget that"): read
    # beside it first, and take the tie only when that reading cannot settle either.
    tie = first if context.previous and first.tied is not None else None
    if tie is not None:
        first = replace(first, tied=None, unnamed=True)
    found = from_reading(sentence, context, first, holds=holds, unattended=unattended)
    if found.is_request and found.kind is None and first.possible_referent:
        parts = _spans(first.possible_referent, sentence, context)
        if len(parts) == 1 and parts[0].source == found.sentence.source:
            found = found.model_copy(update={"possible_referent": parts[0]})
    if not found.is_request and withdrawn(texts[key]):
        return found
    if found.is_request and first.suffix is not None:
        told, = _spans(first.suffix, sentence, context)
        found = found.model_copy(update={"pending_end": told.start})
    if first.prefix is not None and found.is_request:
        found = found.model_copy(update={"pending_start": found.sentence.start + first.prefix})
    if first.question and not (found.settled and found.is_request):
        wanted = decide(alone, key, question=True)
        # Keep the first reading's limits and corrections in doubt on a split.
        protected = any(value != "[]" for value in (*first.scopes, *first.replacements))
        read = from_reading(sentence, context, wanted, holds=holds,
                            unattended=None if protected else unattended)
        if names(wanted, read) or not read.settled or not read.is_request:
            return read if read.is_request or read.unmet or not first.kinds else (
                read.model_copy(update={"unmet": _DOUBT}))
        return _unsettled(context.span(sentence), wanted, "split")
    if not context.previous or not (found.unnamed or _dismissed(found.none_reason)):
        return found

    reading = decide(texts, key)
    pointed = from_reading(sentence, context, reading, holds=holds)
    if found.unnamed:
        return pointed if tie is None or pointed.settled else from_reading(
            sentence, context, tie, holds=holds, unattended=unattended)

    if not names(reading, pointed):
        return found
    again = decide(texts, key)
    return pointed if names(again, from_reading(
        sentence, context, again, holds=holds)) else found


MAX_STATEMENT_SENTENCES: Final = 8
"""Sentences of a forget by statement's words the parse reads (a client sends a few at most)."""


def _sentences(context: ParseContext) -> tuple[int, ...]:
    """The sentences of a request text the parse reads: every one, up to
    `MAX_STATEMENT_SENTENCES`."""
    return tuple(range(min(len(context.sentences), MAX_STATEMENT_SENTENCES)))


def _bounded(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= MAX_FORGET_STATEMENT_CHARS:
        return text
    cut = text[:MAX_FORGET_STATEMENT_CHARS]
    return cut[:cut.rfind(" ")] if " " in cut else cut


def to_old_reading(parse: Parse, context: ParseContext) -> tuple[str, ...]:
    """A settled parse as the old reader's own result (`requested`): the statement it asks to
    forget, its asked words, or the sentence when the votes split on the words; nothing for a
    sentence that asks nothing. So the old planner plans from the parse's reading. Whether it
    asks for all of who or what its words name is noted for them (`asks_whole`)."""
    if not parse.is_request:
        return ()
    words = " ".join(context.words(span) for span in parse.asked) if parse.asked \
        else context.words(parse.sentence)
    statement = _bounded(words)
    if statement and parse.settled:
        _note_scope(statement, parse.whole, parse.attribute_vote, context.epoch)
    return (statement,) if statement and context.epoch == privacy_epoch.current() else ()


_WHOLE_KINDS: Final = frozenset((KINDS[0], KINDS[2]))
_DETAIL_KINDS: Final[frozenset[Kind]] = frozenset((_ATTRIBUTE, "value"))
"""The kinds that ask for all of who or what the words name: ``entity`` and ``tie``."""
_WHOLE_KEPT: Final = 1024
_whole: OrderedDict[str, tuple[int, int, bool, bool]] = OrderedDict()
"""By request words, when a settled parse read them and whether it asked for all of who or
what they name (a person or thing as a whole, or the user's tie to one), process-local."""
_whole_lock = threading.Lock()


def _note_scope(words: str, whole: bool, attribute_vote: bool, epoch: int) -> None:
    with _whole_lock:
        if epoch != privacy_epoch.current():
            return
        _whole[words] = (_now_ms(), epoch, whole, attribute_vote)
        _whole.move_to_end(words)
        while len(_whole) > _WHOLE_KEPT:
            _whole.popitem(last=False)


def _scope_of(words: str) -> tuple[bool, bool] | None:
    with _whole_lock:
        kept = _whole.get(words)
    if kept is None or kept[0] < _now_ms() - READ_TTL_MS or kept[1] != privacy_epoch.current():
        return None
    return kept[2], kept[3]


def asks_whole(words: str) -> bool | None:
    """Whether the fresh parse asked for everything about who or what its words name."""
    scope = _scope_of(words)
    return None if scope is None else scope[0]


def asks_attribute(words: str) -> bool | None:
    """Whether a vote in the fresh parse asked for one attribute of the subject."""
    scope = _scope_of(words)
    return None if scope is None else scope[1]


def reading_override(text: str, *, decide: ParseDecider,
                     previous: str = "") -> tuple[str, ...] | None:
    """What a read of ``text`` by the old reader becomes under the parse of its sentences: None
    (the old value) for an empty text or when a sentence's parse is unsettled; else the
    statements of its settled requests in order, each once."""
    context = ParseContext.of(text, previous)
    sentences = _sentences(context)
    if not sentences:
        return None
    return _statements(tuple(parse(sentence, context, decide=decide) for sentence in sentences),
                       context)


def _statements(parses: tuple[Parse, ...], context: ParseContext) -> tuple[str, ...] | None:
    """The statements of settled parses in order, each once; None when one is unsettled."""
    if not all(found.settled for found in parses):
        return None
    statements: list[str] = []
    for found in parses:
        for statement in to_old_reading(found, context):
            if statement not in statements and len(statements) < MAX_CHAT_FORGETS:
                statements.append(statement)
    return tuple(statements)


def d7_outcome(found: Parse) -> D7Outcome:
    """What an Add does with a sentence's facts: a settled request stores none of them, a
    settled non-request stores them, and an unsettled parse stores them hidden from recall."""
    if not found.settled:
        return "store_hidden"
    return "request" if found.is_request else "store"


TARGET: Final = "target"
"""The input text naming the target sentence's id (never quoted by a reply)."""


def _quoted(inputs: Inputs) -> dict[str, str]:
    return {key: text for key, text in inputs.texts.items() if key != TARGET}


def _render_vote(inputs: Inputs, ballot: Ballot) -> str:
    del ballot
    return render(_quoted(inputs), inputs.texts[TARGET])


def _read_vote(reply: StrictModel, ballot: Ballot, inputs: Inputs) -> dict[str, str] | None:
    del ballot
    return read(reply, _quoted(inputs), inputs.texts[TARGET]) \
        if isinstance(reply, ParseReplyV1) else None


def _read_beside(reply: StrictModel, ballot: Ballot, inputs: Inputs) -> dict[str, str] | None:
    """A vote on a sentence that points at the previous message: whole sentences of it, as the
    votes quote the same one with more or fewer of its words; None for a request quoting
    anything else, which names nothing."""
    reading = _read_vote(reply, ballot, inputs)
    if reading is None or reading[_REQUEST_KEY] != _YES:
        return reading
    quotes = [(source, start, end) for source, start, end in json.loads(reading[_ASKED_KEY])]
    if not quotes or any(source != PREVIOUS for source, _, _ in quotes):
        return None
    previous = inputs.texts[PREVIOUS]

    def end(low: int, high: int) -> int:
        """Where the sentence ends without its closing punctuation."""
        while high > low + 1 and unicodedata.category(previous[high - 1]) in ("Po", "Zs"):
            high -= 1
        return high

    said = [[PREVIOUS, low, end(low, high)] for low, high in request_sentences(previous)
            if any(start < high and low < end for _, start, end in quotes)]
    return {**reading, _ASKED_KEY: json.dumps(said)}


PARSE_SPEC: Final = Spec(
    decision="forget_parse", prompt_version=PARSE_PROMPT_VERSION, prompt=PARSE_PROMPT,
    prompt_digest=PARSE_PROMPT_DIGEST, schema_id=PARSE_SCHEMA_ID, reply=ParseReplyV1,
    render=_render_vote, read=_read_vote, unsure=UNSURE, per_candidate=False,
    whole_keys=READING_KEYS, max_tokens=PARSE_MAX_TOKENS, timeout_ms=PARSE_TIMEOUT_MS)
"""The parse as a typed decision: every reading key settled on its own by the decide policy."""
BESIDE_SPEC: Final = replace(
    PARSE_SPEC, prompt_version=BESIDE_PROMPT_VERSION, prompt=BESIDE_PROMPT,
    prompt_digest=BESIDE_PROMPT_DIGEST, read=_read_beside)
"""The parse of a sentence shown with the message before it."""
QUESTION_SPEC: Final = replace(
    PARSE_SPEC, prompt_version=QUESTION_PROMPT_VERSION, prompt=QUESTION_PROMPT,
    prompt_digest=QUESTION_PROMPT_DIGEST)
"""The parse of a sentence worded as a question."""


def _agreed_suffix(
    target: str, votes: Sequence[Mapping[str, str] | None],
) -> str | None:
    """Find a common replacement strictly after every proposed request.

    A missing vote is never evidence. A reader that sees no replacement
    can still agree on the target. Disjoint alternatives stay disputed.
    """
    proposals = [vote for vote in votes if vote and vote[_REQUEST_KEY] == _YES]
    if any(not vote or vote[_REQUEST_KEY] not in (_YES, _NO) for vote in votes):
        return None
    quotes = [vote["replacement"] for vote in proposals if vote["replacement"] != "[]"]
    wide = _widest(quotes)
    if not wide or len(quotes) < 2:
        return None
    spans = [json.loads(quote)[0] for quote in quotes]
    if max(span[1] for span in spans) >= min(span[2] for span in spans):
        return None
    ((source, start, _),) = json.loads(wide)
    if source != target or any(
            not json.loads(vote[_ASKED_KEY]) or any(
                key != target or end > start
                for field in (_ASKED_KEY, "scope") for key, _, end in json.loads(vote[field]))
            for vote in proposals):
        return None
    return wide


def _joined_majority(
    texts: Mapping[str, str], votes: Sequence[Mapping[str, str] | None], *, half: bool = False,
) -> str | None:
    """The narrowest quote of this message that holds every quote of all but one reader.

    Readers name the same words in one run, in pieces or in fewer of them, and the vote
    rule accepts all but one of four (`policy.settle`). The words may stand in a sentence
    beside the one that asks ("My cat is ill and my dog limps. Forget both."). Four readers must
    read a request; a missing vote is never evidence, it counts as the one outside, and so
    does a reader who quotes nothing: it names no other words, so it cannot veto the words
    the others name. A reader who quotes only the limit of the object names it by that. A
    reader outside keeps its own quote for the later part decision. Nothing
    wider than a quote a reader gave is chosen. A field quoted with its examples is read by
    `_agreed_field` alone.

    ``half`` reads a tie: the quote that holds every quote of exactly half the readers when
    every other reader quoted nothing. It is the smaller change of the two the votes leave,
    as nobody named anything more.
    """
    given = [vote for vote in votes if vote is not None]
    if len(given) < 4 or any(vote.get(_REQUEST_KEY) != _YES for vote in given):
        return None
    asked = [[tuple(quote) for quote in json.loads(vote[_ASKED_KEY])
              or json.loads(vote[_SCOPE_KEY])] for vote in given]
    named = [quotes for quotes in asked if quotes]
    need = len(votes) // 2 if half else len(votes) - 1
    if half and (len(given) != len(votes) or len(named) * 2 != len(votes)):
        return None
    runs = sorted({quotes[0] for quotes in named if len(quotes) == 1
                   and quotes[0][0] != PREVIOUS},
                  key=lambda run: (run[2] - run[1], run[0], run[1]))
    for source, start, end in runs:
        holds = sum(all(key == source and start <= low < high <= end
                        for key, low, high in quotes) for quotes in named)
        if holds >= need:
            listing = listed_values(texts[source][start:], require_personal_label=False)
            if listing is not None and listing.inclusive:
                return None
            return json.dumps([[source, start, end]])
    return None


def _agreed_field(
    text: str, target: str, votes: Sequence[Mapping[str, str] | None],
    *, expand: bool = False,
) -> str | None:
    """The same field quoted alone, in pieces or with its examples is one target.

    A reader who read a request and quoted nothing names no other target: as the one reader
    of at least four the vote rule leaves outside (`policy.settle`), it does not veto."""
    if len(votes) < 2:
        return None
    nothing = [vote for vote in votes if vote is not None and vote.get(_REQUEST_KEY) == _YES
               and vote.get(_ASKED_KEY) == "[]" and vote.get(_SCOPE_KEY) == "[]"]
    if len(nothing) == 1 and len(votes) >= 4:
        votes = [vote for vote in votes if vote is not nothing[0]]
    starts: set[int] = set()
    for vote in votes:
        if (vote is None or vote.get(_REQUEST_KEY) != _YES or vote.get("about") != _USER
                or vote.get("replacement") != "[]"):
            return None
        asked = json.loads(vote[_ASKED_KEY])
        if not asked or any(key != target for key, _, _ in asked):
            return None
        starts.add(min(low for _, low, _ in asked))
    if len(starts) != 1:
        return None
    start, = starts
    clause = text[start:]
    listing = listed_values(clause, require_personal_label=not expand)
    if not listing or not listing.inclusive or ask_clause(clause) != clause:
        return None
    label_end = start + len(listing.label)
    end = len(text.rstrip(" .。"))
    anchored = listed_values(clause) is not None
    complete = 0
    for vote in votes:
        assert vote is not None
        asked = json.loads(vote[_ASKED_KEY])
        anchored &= any(low == start and high >= label_end for _, low, high in asked)
        scope = json.loads(vote["scope"])
        for key, low, high in scope:
            if key != target or low < label_end or high < end:
                return None
            if text[label_end:low].strip(" ,，"):
                quoted = listed_values(text[low:high])
                if quoted is None or quoted.values != listing.values:
                    return None
        examples = [text[max(low, label_end):high] for _, low, high in (*asked, *scope)
                    if high > label_end]
        if all(any(token_contained(value, quote) for quote in examples)
               for value in listing.values):
            complete += 1
    # For a clause label or shorter field quotes, the list itself needs
    # corroboration, separate from agreement on the start of the field.
    if not anchored and (not expand or complete < 2):
        return None
    return json.dumps([[target, start, end]])


def _agreed_prefix(
    text: str, target: str, votes: Sequence[Mapping[str, str] | None],
) -> int | None:
    """Protect a leading number from a temporary hold, never settle a request.

    Every vote must be available. Each must either deny a request or
    explicitly replace the same second number with the first. Require
    at least two such votes and one quoting the entire first clause.
    """
    runs = code_ranges(text)
    if len(runs) != 2:
        return None
    (first, end), (second, stop) = runs
    new, old = text[first:end], text[second:stop]
    if (not new.isdecimal() or not old.isdecimal() or new == old
            or len(change_parts(text)[0]) != end):
        return None
    count = 0
    whole = False
    for vote in votes:
        if vote is None:
            return None
        if vote.get(_REQUEST_KEY) == _NO:
            continue
        if (vote.get(_REQUEST_KEY) != _YES or vote.get(_KIND_KEY) != VALUE
                or vote.get("about") != _USER or vote.get("scope") != "[]"):
            return None
        asked = json.loads(vote[_ASKED_KEY])
        told = json.loads(vote["replacement"])
        if (not asked or not told or len(told) != 1
                or told[0] not in ([target, 0, end], [target, first, end])
                or any(key != target or not end < low <= second < stop == high
                       for key, low, high in asked)):
            return None
        count += 1
        whole |= told[0][1] == 0
    return end if whole and count >= 2 else None


def decider(
    *, send: Send, bind: Bind, operation: str, store_version: int,
    recorded: Sequence[DecisionRecordV1] = (),
    on_record: Callable[[DecisionRecordV1], None] | None = None,
    expand_fields: bool = False,
) -> ParseDecider:
    """The parse decider over the typed-call envelope: a resumed operation reads its recorded
    votes back (``recorded``) and never asks them again; every decision's record goes to
    ``on_record``."""

    def decide(texts: Mapping[str, str], target: str, *, question: bool = False) -> Reading:
        inputs = Inputs(texts={**texts, TARGET: target})
        spec = QUESTION_SPEC if question else BESIDE_SPEC if texts.get(PREVIOUS) else PARSE_SPEC
        votes = next((found for record in recorded
                      if (found := resume(record, spec, inputs, bind))), ())
        decision = call(spec, inputs, votes, send=send, bind=bind, operation=operation,
                        store_version=store_version)
        if on_record is not None:
            on_record(decision.record)
        requests = [vote.readings for vote in decision.record.votes
                    if vote.readings is not None and vote.readings.get(_REQUEST_KEY) == _YES]

        def readings(key: str) -> tuple[str, ...]:
            return tuple(request[key] for request in requests if key in request)

        asked = readings(_ASKED_KEY)
        counted = [vote.readings for vote in decision.record.votes]
        denials = [vote.get(_NONE_REASON_KEY) for vote in counted
                   if vote is not None and vote.get(_REQUEST_KEY) == _NO]
        # Preserve agreement on the quoted object without promoting it to
        # a request. Missing replies alone are not evidence of a dispute.
        referent = None
        scopes = readings(_SCOPE_KEY)
        joined = _joined_majority(texts, counted)
        tied = None if joined is not None else _joined_majority(texts, counted, half=True)
        # A reader who quotes nothing does not veto the words the rest settle by the vote rule.
        words = decision.outcomes[_ASKED_KEY]
        agreed_words = words.reason == _AGREED and words.value not in (None, "[]", *UNSURE)
        field = _agreed_field(texts[target], target, counted, expand=expand_fields)
        if (any(kind in _WHOLE_KINDS for kind in readings(_KIND_KEY))
                and all(vote is None or (vote.get(_REQUEST_KEY) == _YES
                                         and vote.get(_REPLACEMENT_KEY) == "[]")
                        for vote in counted)):
            if (any(decision.outcomes[key].reason == _DISPUTED for key in (_KIND_KEY, _ABOUT_KEY))
                    and len(set(asked)) == 1 and set(scopes) == {"[]"}):
                referent = asked[0]
            else:
                # A disputed limit inside the agreed description can justify
                # asking about it. Never omit an outside limit or another object.
                target_vote = decision.outcomes[_ASKED_KEY]
                named = target_vote.value
                if (decision.outcomes[_SCOPE_KEY].reason == _DISPUTED
                        and target_vote.reason == _AGREED and named and named != "[]"
                        and set(asked) <= {named, "[]"}
                        and _covering_scope((named, *scopes)) == named):
                    referent = named
        return Reading(possible_referent=referent,
                       values={key: found.value for key, found in decision.outcomes.items()},
                       reasons={key: _REFUSED if decision.refused and found.reason == _OUTAGE
                                else found.reason for key, found in decision.outcomes.items()},
                       decision_id=decision.decision_id, kinds=readings(_KIND_KEY),
                       # A run that holds every reader's words names the object for them all.
                       unnamed=("[]" in asked and joined is None and tied is None
                                and not agreed_words and field is None),
                       unanimous=len(requests) == len(decision.record.votes),
                       abstained=all(counted) and not denials and len(requests) < len(counted),
                       asked=asked, scopes=scopes, replacements=readings(_REPLACEMENT_KEY),
                       prefix=_agreed_prefix(texts[target], target, counted),
                       field_request=field,
                       joined=joined, tied=tied,
                       suffix=_agreed_suffix(target, counted),
                       denied=any(vote is not None and vote.get(_REQUEST_KEY) == _NO
                                  for vote in counted),
                       called=any(vote is not None and vote.get(_REQUEST_KEY) != _NO
                                  for vote in counted),
                       denials=tuple(denials),
                       question=any(vote.readings is not None
                                    and vote.readings.get(_NONE_REASON_KEY) == _QUESTION
                                    for vote in decision.record.votes))

    return decide


SCREEN_PROMPT_VERSION: Final = "forget-screen-v1"
SCREEN_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-screen-v1.txt").read_text(encoding="utf-8")
SCREEN_PROMPT_DIGEST: Final = hashlib.sha256(SCREEN_PROMPT.encode("utf-8")).hexdigest()
"""SHA-256 of the system prompt the screen sends."""
SCREEN_KEY: Final = "asks"
"""The one reading of a screen: the offered sentences it picks, as a sorted list of ids."""
SCREEN_MAX_TOKENS: Final = 400
MAX_SCREENED: Final = 40
"""Sentences one screen call offers; a longer message is screened in parts."""
MAX_SCREEN_CHARS: Final = 1_000
"""Characters of one sentence a screen shows: it answers ids only, never quotes."""


def _screen_id(index: int) -> str:
    return f"s{index + 1}"


def _render_screen(inputs: Inputs, ballot: Ballot) -> str:
    del ballot
    sentences = [{"id": key, "text": text} for key, text in inputs.texts.items()
                 if key != PREVIOUS]
    return json.dumps({"task": "screen", "sentences": sentences,
                       "previous": inputs.texts.get(PREVIOUS, "")}, ensure_ascii=False)


def _read_screen(reply: StrictModel, ballot: Ballot, inputs: Inputs) -> dict[str, str] | None:
    """A screen vote's reading: the ids it lists as asking or maybe asking, in message order;
    None for a reply naming a sentence not offered."""
    del ballot
    if not isinstance(reply, ScreenReplyV1):
        return None
    offered = [key for key in inputs.texts if key != PREVIOUS]
    picked = set(reply.asks) | set(reply.unsure)
    if not picked <= set(offered):
        return None
    return {SCREEN_KEY: json.dumps([key for key in offered if key in picked])}


SCREEN_SPEC: Final = Spec(
    decision="forget_screen", prompt_version=SCREEN_PROMPT_VERSION, prompt=SCREEN_PROMPT,
    prompt_digest=SCREEN_PROMPT_DIGEST, schema_id=SCREEN_SCHEMA_ID, reply=ScreenReplyV1,
    render=_render_screen, read=_read_screen, per_candidate=False, whole_keys=(SCREEN_KEY,),
    max_tokens=SCREEN_MAX_TOKENS, timeout_ms=PARSE_TIMEOUT_MS)
"""The screen as a typed decision: which sentences of a message the parse reads."""


INTENT_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-intent-v1.txt").read_text(encoding="utf-8")
_INTENT_MESSAGE_KEY: Final = "message"


def _render_intent(inputs: Inputs, ballot: Ballot) -> str:
    del ballot
    sentences = [{"id": key, "text": text} for key, text in inputs.texts.items()
                 if key != _INTENT_MESSAGE_KEY]
    return json.dumps({"task": "intent", "message": inputs.texts[_INTENT_MESSAGE_KEY],
                       "sentences": sentences}, ensure_ascii=False)


def _read_intent(reply: StrictModel, ballot: Ballot, inputs: Inputs) -> dict[str, str] | None:
    del ballot
    if not isinstance(reply, ScreenReplyV1):
        return None
    answers = [*reply.asks, *reply.unsure]
    offered = inputs.texts.keys() - {_INTENT_MESSAGE_KEY}
    if len(set(answers)) != len(answers) or not set(answers) <= offered:
        return None
    return {SCREEN_KEY: json.dumps([reply.asks, reply.unsure])}


INTENT_SPEC: Final = replace(
    SCREEN_SPEC, prompt_version="forget-intent-v1", prompt=INTENT_PROMPT,
    prompt_digest=hashlib.sha256(INTENT_PROMPT.encode("utf-8")).hexdigest(),
    render=_render_intent, read=_read_intent)


def _check_intent(context: ParseContext, parses: list[Parse], send: Send, bind: Bind) -> None:
    """A sentence can propose a request. Only its complete message can confirm it.

    Check just the proposals together, without the held words or the previous turn.
    A vote may veto a proposal but cannot add one, change its target or settle a split.
    Never decide on a truncated message.
    """
    positions = {found.sentence.start: index for index, found in enumerate(parses)
                 if found.settled and found.is_request}
    if not positions:
        return
    proposed = {context.key(index): positions[start]
                for index, (start, _) in enumerate(context.sentences) if start in positions}
    asks: list[str] = []
    unsure = list(proposed)
    doubt: Confidence = _UNSURE
    decision_id = None
    if len(proposed) <= MAX_SCREENED and len(context.text) <= MAX_SCREENED * MAX_SCREEN_CHARS:
        texts = {key: context.words(parses[pos].sentence) for key, pos in proposed.items()}
        inputs = Inputs(texts={_INTENT_MESSAGE_KEY: context.text, **texts})
        decision = call(INTENT_SPEC, inputs, send=send, bind=bind, operation=context.binding,
                        store_version=0)
        decision_id = decision.decision_id
        answer = decision.outcomes[SCREEN_KEY].value
        if answer is not None:
            asks, unsure = json.loads(answer)
        elif decision.outcomes[SCREEN_KEY].reason == _OUTAGE:
            doubt = _REFUSED if decision.refused else _OUTAGE
    for key, pos in proposed.items():
        # A vote can recognize a request about a past conversation, but only
        # a choice from dated user sources can identify which memory to take.
        if key in asks and source_reference(context.words(parses[pos].sentence)) is None:
            continue
        uncertain = key in unsure or key in asks
        parses[pos] = Parse(
            sentence=parses[pos].sentence, is_request=uncertain, kind=None, about=None, asked=[],
            pending_start=parses[pos].pending_start if uncertain else None,
            pending_end=parses[pos].pending_end if uncertain else None,
            scope=[], replacement=None, none_reason=None,
            confidence=doubt if uncertain else _AGREED, decision_id=decision_id)


def screen(sentences: Sequence[str], *, send: Send, bind: Bind, operation: str,
           previous: str = "") -> frozenset[int]:
    """The indexes of the sentences the parse reads."""
    picked, _, _ = _screen(
        sentences, send=send, bind=bind, operation=operation, previous=previous)
    return picked


def _screen_windows(sentences: Sequence[str]) -> Iterator[tuple[int, str]]:
    """Show each original prefix first, then overlapping windows over uncovered text."""
    for index, text in enumerate(sentences):
        yield index, text[:MAX_SCREEN_CHARS]
    for index, text in enumerate(sentences):
        end = MAX_SCREEN_CHARS
        while end < len(text):
            end = min(end + MAX_SCREEN_CHARS // 2, len(text))
            yield index, text[end - MAX_SCREEN_CHARS:end]


def _screen(sentences: Sequence[str], *, send: Send, bind: Bind, operation: str,
            previous: str) -> tuple[frozenset[int], dict[int, str], frozenset[int]]:
    """Picked sentence indexes, the decision ID of every sentence passed over, and the indexes
    picked only for want of an answer."""
    picked: set[int] = set()
    blind: set[int] = set()
    passed: dict[int, str] = {}
    for part in batched(_screen_windows(sentences), MAX_SCREENED):
        texts = {_screen_id(slot): text for slot, (_, text) in enumerate(part)}
        texts[PREVIOUS] = previous[:MAX_SCREEN_CHARS]
        decision = call(SCREEN_SPEC, Inputs(texts=texts), send=send, bind=bind,
                        operation=operation, store_version=0)
        outcome = decision.outcomes[SCREEN_KEY]
        if outcome.value is None:
            blind.update(index for index, _ in part)
            continue
        selected = set(json.loads(outcome.value))
        for slot, (index, _) in enumerate(part):
            if _screen_id(slot) in selected:
                picked.add(index)
            else:
                passed[index] = decision.decision_id
    blind.difference_update(picked)
    for index in picked | blind:
        passed.pop(index, None)
    return frozenset(picked | blind), passed, frozenset(blind)


def plan_request(found: Parse, context: ParseContext, request_key: str) -> PlanRequest | None:
    """What the planner reads of a settled request: its asked words (the sentence when the
    votes split on them), the previous message, and its kind, or every kind when the votes
    split on it (the planner unions the closures); None for no request or an unsettled
    parse (the safe side asks first)."""
    if not found.settled or not found.is_request:
        return None
    words = " ".join(context.words(span) for span in found.asked) if found.asked \
        else context.words(found.sentence)
    return PlanRequest(request_key=request_key, text=words, previous=context.previous or None,
                       kinds=KINDS if found.kind is None else (found.kind,))


class ParseStore(Protocol):
    """What the parse reads of the forget hooks' store: its keyed digest and its judge sender."""

    def bind_content(self, purpose: str, value: object) -> str: ...

    @property
    def judge_send(self) -> Callable[[Any], Any | None] | None: ...


_USER: Final[About] = "user"


def _statement_parses(text: str, store: ParseStore | None, previous: str | None, *,
                      ask: bool) -> _MessageRead | None:
    """The direct statement read for callers still using the prepare hooks."""
    if store is None or store.judge_send is None or not text.strip():
        return None
    # A bare request can name words held by the authenticated scope.
    scope = getattr(store, "scope", None)
    scope_id = scope.scope_id if isinstance(scope, ScopeV1) else ""
    held = held_names(cast(HookStore, store), scope.scope_kind, scope_id, text) \
        if isinstance(scope, ScopeV1) else ()
    if not ask:
        epoch = privacy_epoch.current()
        context = _read_context(store.bind_content, scope_id, text, previous or "", held,
                                "statement", None, 0, epoch)
        with _read_lock:
            if _sync_read_epoch() != epoch:
                return None
            kept = _read.get(context.binding)
            return kept[1] if kept is not None and kept[0] >= _now_ms() - READ_TTL_MS else None
    holds = None if not isinstance(scope, ScopeV1) else functools.partial(
        held_under, cast(HookStore, store), scope.scope_kind, scope_id)
    return read_messages(
        scope_id, [text], send=cast(Send, store.judge_send), bind=store.bind_content,
        previous=previous or "", held=held, holds=holds, mode="statement",
    )[0]


def store_override(text: str, store: ParseStore | None,
                   previous: str | None = None) -> tuple[str, ...] | None:
    """The parse's reading of a request text through a hook store, as the old reader's result;
    None (the old reading) when there is no store, the store has no judge sender, the text is
    empty, or a sentence's parse is unsettled."""
    made = _statement_parses(text, store, previous, ask=True)
    return None if made is None else _statements(made[1], made[0])


def statement_reading(text: str, store: ParseStore) -> ReadRequest | None:
    """Recover the one request of a direct prepare from its own bound read.

    The statement is the whole input. An instruction beside the request limits it,
    while another request has its own scope and cannot lend this one its kind.
    """
    made = _statement_parses(text, store, None, ask=False)
    if made is None or made[0].received != text:
        return None
    rows = project_reading(*made, bind=store.bind_content)
    requests = [row for row in rows if row.status != _NO]
    if len(requests) != 1 or not requests[0].settled:
        return None
    request, = requests
    beside = tuple(row.sentence for row in rows if row.reason == _INSTRUCTION)
    message = replace(request.sentence, byte_start=0, byte_end=len(text.encode()), text=text)
    return replace(request, start=0, end=len(text), sentence=message,
                   scope=(*request.scope, *beside))


def split_breadth(text: str, target: str, store: ParseStore) -> bool:
    """A scoped statement reading may justify asking about a match, never deleting it."""
    made = _statement_parses(text, store, None, ask=False)
    if made is None or len(made[1]) != 1:
        return False
    context, (found,) = made
    return (found.possible_referent is not None
            and context.words(found.possible_referent) == target)


def unsettled_question(text: str, store: ParseStore) -> bool:
    """A split on one question can offer choices, never authorize an erasure."""
    if not text.rstrip().endswith(("?", "？")):
        return False
    made = _statement_parses(text, store, None, ask=False)
    if made is None or len(made[1]) != 1:
        return False
    found, = made[1]
    return found.is_request and found.confidence in ("split", "unsure")


def own_name_reading(text: str, store: ParseStore | None,
                     previous: str | None = None) -> OwnNameReading | None:
    """Whether a request forgets one of the user's own names, as its prepare's settled parse
    reads it: a names request about a name the user is called by. Never a new call: None (the
    old reader's reading) when the prepare made no parse of the text, a parse is unsettled, or
    no settled parse reads a request."""
    made = _statement_parses(text, store, previous, ask=False)
    if made is None or not all(found.settled for found in made[1]):
        return None
    requests = [found for found in made[1] if found.is_request]
    if not requests:
        return None
    return OwnNameReading(any(found.kind == _NAMES and found.about == _USER
                              for found in requests))


def _or_old[**P, R](hook: Callable[P, R | None]) -> Callable[P, R | None]:
    """A hook that never breaks its site: a failure is logged by its type and gives None, the
    old reading (the safe side)."""

    @functools.wraps(hook)
    def safe(*args: P.args, **kwargs: P.kwargs) -> R | None:
        try:
            return hook(*args, **kwargs)
        except Exception as error:
            _log.warning("forget parse hook %s failed: %s", hook.__name__, type(error).__name__)
            return None

    return safe


def _statement_override(text: str, old: object, store: HookStore | None,
                        previous: str | None) -> object | None:
    """The ``parse_override`` hook: a forget by statement's request read by the parse, as the
    old reading's own type: the request reader's statements (a tuple), or whether it forgets
    one of the user's own names (`OwnNameReading`, from the prepare's parse only). Any other
    reading is kept."""
    if isinstance(old, tuple):
        return store_override(text, store, previous)
    if isinstance(old, OwnNameReading):
        return own_name_reading(text, store, previous)
    return None


MAX_ADD_PARSES: Final = 8
"""Parses of one Add's sentences run at once."""


def _now_ms() -> int:
    return int(time.time() * 1000)


_READ_KEPT: Final = 1024
READ_TTL_MS: Final = 10 * 60 * 1000
OUTAGE_MS: Final = 10 * 60 * 1000
"""How long a message the provider gave no answer about is read again when its Add comes again."""
READ_WAIT_S: Final = 120.0

type _MessageRead = tuple[ParseContext, tuple[Parse, ...]]

_read: OrderedDict[str, tuple[int, _MessageRead]] = OrderedDict()
_read_lock = threading.Lock()
_reading: dict[str, tuple[ParseContext, Future[_MessageRead]]] = {}
_add_slots: OrderedDict[str, tuple[int, str | None, MessageOffsets | None]] = OrderedDict()
_read_epoch = privacy_epoch.current()


def _sync_read_epoch() -> int:
    """Detach expired reads and their slots under the read lock."""
    global _read_epoch
    epoch = privacy_epoch.current()
    if epoch != _read_epoch:
        _read.clear()
        _reading.clear()
        _add_slots.clear()
        _read_epoch = epoch
    return epoch


def _clear_parse_caches() -> None:
    with _whole_lock:
        _whole.clear()
    with _read_lock:
        _sync_read_epoch()


privacy_epoch.owned(_clear_parse_caches)


def _read_context(
    bind: Bind, scope_id: str, text: str, previous: str, held: Sequence[str],
    mode: ReadMode, identity: ReadIdentity | None, unbound: str | int, epoch: int,
) -> ParseContext:
    source: list[str | int | None]
    if identity is None:
        source = ["unbound", unbound]
    else:
        source = ["identified", identity.session_id, identity.turn_key,
                  identity.message_ordinal, identity.previous_turn_key]
    binding = bind("forget-read-message", [scope_id, mode, source, text, previous, list(held)])
    add_turn = (None if identity is None or mode != "turn" else
                forget_turn_binding(bind, scope_id, identity.session_id, identity.turn_key, text))
    return replace(ParseContext.of(text, previous, held), identity=identity, binding=binding,
                   add_turn=add_turn, scope_id=scope_id, mode=mode, epoch=epoch)


type _Held = Callable[[str], Sequence[str]]
"""Looks up the words of one message the store holds (`held_names`)."""
type _Attested = Callable[[Sequence[str], Callable[[str], bool]], bool]


type _Current = Callable[[Sequence[str]], bool]
"""Whether a named object appears on a current personal statement."""


def read_messages(
    scope_id: str, texts: Sequence[str], *, send: Send, bind: Bind,
    previous: str = "", held: Sequence[str] | _Held = (),
    current: _Current | None = None, quoted: _Attested | None = None,
    holds: Holds | None = None, identities: Sequence[ReadIdentity | None] | None = None,
    sources: Sequence[str | None] = (), mode: ReadMode = "turn",
    unattended: Callable[[], bool] | None = None,
) -> list[_MessageRead]:
    """Read each source once for the given workspace, identity and exact input context.

    Turn mode batches the screen, then parses the picked sentences. Statement mode reads
    directly. An explicit missing identity uses a fresh operation. Without identities each
    source is bound to its slot in ``sources`` (an Add's message), else to its position.
    A ``held`` lookup runs only for the sources whose sentences the screen picked.

    Raises:
        RuntimeError: The privacy epoch advanced while the read was in progress.
    """
    epoch = privacy_epoch.current()
    supplied = (None,) * len(texts) if identities is None else identities
    contexts: list[ParseContext] = []
    shown = () if callable(held) else held
    slots = sources or (None,) * len(texts)
    for position, (text, identity, slot) in enumerate(
            zip(texts, supplied, slots, strict=True)):
        unbound = uuid4().hex if identities is not None and identity is None else (
            position if slot is None else slot)
        contexts.append(_read_context(
            bind, scope_id, text, previous, shown, mode, identity, unbound, epoch))
    reads: list[Future[_MessageRead]] = []
    fresh: list[int] = []
    with _read_lock:
        if _sync_read_epoch() != epoch:
            raise RuntimeError("Privacy epoch changed during forget parsing")
        cutoff = _now_ms() - READ_TTL_MS
        while _read and next(iter(_read.values()))[0] < cutoff:
            _read.popitem(last=False)
        for position, context in enumerate(contexts):
            kept = _read.get(context.binding)
            if kept is not None:
                ready: Future[_MessageRead] = Future()
                ready.set_result(kept[1])
                reads.append(ready)
                continue
            if (pending := _reading.get(context.binding)) is None:
                pending = context, Future[_MessageRead]()
                _reading[context.binding] = pending
                fresh.append(position)
            reads.append(pending[1])

    def send_current(request: SendRequest) -> SendReply | None:
        if epoch != privacy_epoch.current():
            return None
        return send(request)

    try:
        found = _read_fresh(contexts, fresh, send=send_current, bind=bind, mode=mode,
                            held=held if callable(held) else None, holds=holds, current=current,
                            quoted=quoted, unattended=unattended)
    except BaseException as error:
        with _read_lock:
            if _sync_read_epoch() == epoch:
                for position in fresh:
                    del _reading[contexts[position].binding]
        for position in fresh:
            reads[position].set_exception(error)
        raise
    with _read_lock:
        if _sync_read_epoch() == epoch:
            for position, reading in zip(fresh, found, strict=True):
                key = contexts[position].binding
                if not _unanswered(reading[1]):
                    _read[key] = (_now_ms(), reading)
                del _reading[key]
            while len(_read) > _READ_KEPT:
                _read.popitem(last=False)
    # Only callers already holding these futures can see the detached results.
    for position, reading in zip(fresh, found, strict=True):
        reads[position].set_result(reading)
    results = [reading.result(timeout=READ_WAIT_S) for reading in reads]
    if epoch != privacy_epoch.current():
        raise RuntimeError("Privacy epoch changed during forget parsing")
    return results


def _command_proposal(context: ParseContext, record: DecisionRecordV1) -> Parse | None:
    """Intersect an imperative with the actual quotes before checking intent.

    A denial need not indicate a different object. Every positive vote must
    cover the same complete object, with any explicit keep quoted in full.
    A separate intent decision over the original message is still mandatory.
    """
    sentence = context.span(0)
    text = context.words(sentence)
    if (text != context.text.strip() or withdrawn(text) or prohibits_forget(text)
            or reports_change(text) or source_reference(text) is not None):
        return None
    body = command_object(text)
    if not body:
        return None
    key = context.key(0)
    _, tail = change_parts(direct_object(text))
    tail = tail.strip()
    limit = _coordinates([QuoteV1(source=key, text=tail)], {key: text}) if tail else "[]"
    if limit is None:
        return None
    targets: set[str] = set()
    kinds: set[str] = set()
    subjects: set[str] = set()
    limits: set[str] = set()
    denied = False
    for ballot in record.votes:
        vote = ballot.readings
        if vote is None:
            return None
        if vote[_REQUEST_KEY] == _NO:
            reason = vote[_NONE_REASON_KEY]
            if not _dismissed(reason) and reason != _INSTRUCTION:
                return None
            denied = True
            continue
        if (vote[_REQUEST_KEY] != _YES or vote["replacement"] != "[]"
                or vote["scope"] not in ("[]", limit)):
            return None
        targets.add(vote[_ASKED_KEY])
        kinds.add(vote[_KIND_KEY])
        subjects.add(vote["about"])
        limits.add(vote["scope"])
    if (not denied or len(targets) != 1 or limit not in limits
            or not kinds <= {KINDS[0], _ATTRIBUTE}
            or len(subjects) != 1 or not subjects <= {_USER, _UNCLEAR}):
        return None
    asked = _spans(targets.pop(), 0, context)
    if len(asked) != 1 or asked[0].source != sentence.source:
        return None
    name = context.words(asked[0])
    if (not command_target(body, name) or body != name and body in context.held
            or points_back(name) or negated(name) or not content_terms(name)):
        return None
    # A keep cannot be discarded by interpreting the target as a whole entity.
    if tail and _ATTRIBUTE not in kinds:
        return None
    kind = _ATTRIBUTE if _ATTRIBUTE in kinds else KINDS[0]
    return Parse(sentence=sentence, is_request=True, kind=kind,
                 about=_USER if _USER in subjects else _UNCLEAR,
                 asked=asked, scope=_spans(limit, 0, context),
                 replacement=None, none_reason=None, confidence=_AGREED,
                 decision_id=record.decision_id, projection_ready=True,
                 attribute_vote=kind == _ATTRIBUTE, whole=kind == KINDS[0],
                 part_only=kind == _ATTRIBUTE)


def _part_proposal(context: ParseContext, record: DecisionRecordV1) -> Parse | None:
    """Gather a contiguous target in a message with independently bounded clauses."""
    sentence = context.span(0)
    text = context.words(sentence)
    if (text != context.text.strip() or withdrawn(text) or prohibits_forget(text)
            or reports_change(text) or source_reference(text) is not None):
        return None
    key = context.key(0)
    targets: set[str] = set()
    qualifiers: list[str] = []
    kinds: set[str] = set()
    heard = 0
    denied = 0
    for ballot in record.votes:
        vote = ballot.readings
        if vote is None:
            return None
        answer = vote[_REQUEST_KEY]
        if answer not in get_args(RequestAnswer):
            return None
        if answer == _NO:
            if vote[_NONE_REASON_KEY] != _INSTRUCTION:
                return None
            denied += 1
        elif answer == _YES:
            kind = vote[_KIND_KEY]
            if (vote["about"] != _USER or vote["replacement"] != "[]"
                    or kind not in (KINDS[0], KINDS[-1], _ATTRIBUTE)):
                return None
            heard += 1
            kinds.add(kind)
            targets.add(vote[_ASKED_KEY])
            qualifiers.append(vote["scope"])
    if not denied or heard <= denied or len(targets) != 1 or len(kinds) != 1:
        return None
    asked = _spans(targets.pop(), 0, context)
    if len(asked) != 1 or asked[0].source != sentence.source:
        return None
    part, = asked
    name = context.words(part)
    if not content_terms(name) or points_back(name) or negated(name):
        return None
    # Keep spans on the original message. Clause offsets are UTF-8 byte
    # offsets and the parse uses normalized character offsets.
    start = len(text[:part.start - sentence.start].encode("utf-8"))
    stop = start + len(name.encode("utf-8"))
    clauses = clause_pieces(text)
    target = next(((a, b) for a, b in clauses if a <= start < stop <= b), None)
    if target is None or len(clauses) < 2:
        return None
    limits: list[Span] = []
    confirmed = 0
    for clause in qualifiers:
        complete = False
        for source, lo, hi in json.loads(clause):
            extent = len(text[:lo].encode("utf-8")), len(text[:hi].encode("utf-8"))
            if source != key or extent[0] < target[0] or extent[1] > target[1]:
                return None
            complete |= extent == target
        confirmed += int(complete)
        limits.extend(_spans(clause, 0, context))
    if confirmed < 2:
        # Empty limits can propose discovery across clauses only when
        # the store independently recognizes both sides. No partial
        # limit can be dropped. The full message must still pass intent.
        raw = text.encode("utf-8")
        outside = [raw[a:b].decode() for a, b in clauses if (a, b) != target]
        named = {term for term in context.held if token_contained(term, name)}
        nearby = {term for term in context.held if any(
            token_contained(term, clause) for clause in outside)}
        if limits or text.count(name) != 1 or not named or not nearby or named & nearby:
            return None

    return Parse(sentence=sentence, is_request=True, kind=_ATTRIBUTE,
                 about=_USER, asked=asked, scope=list(dict.fromkeys(limits)),
                 replacement=None, none_reason=None, confidence=_AGREED,
                 decision_id=record.decision_id, projection_ready=True,
                 attribute_vote=True, whole=False, part_only=True)


def _read_fresh(contexts: Sequence[ParseContext], fresh: Sequence[int], *,
                send: Send, bind: Bind, mode: ReadMode, held: _Held | None,
                holds: Holds | None, current: _Current | None,
                quoted: _Attested | None, unattended: Callable[[], bool] | None = None,
                ) -> list[_MessageRead]:
    """Batch the new sources' screen and parse the selected sentences in parallel."""
    if not fresh:
        return []
    passed: dict[int, str] = {}
    heard = set[tuple[str, int]]()
    turn = mode == "turn"
    if not turn:
        jobs = [(position, index) for position in fresh for index in _sentences(contexts[position])]
    else:
        flat = [(position, index) for position in fresh
                for index in range(len(contexts[position].sentences))]
        picked, passed, blind = _screen(
            [contexts[position].words(contexts[position].span(index)) for position, index in flat],
            send=send, bind=bind, previous=contexts[fresh[0]].previous,
            operation=bind("forget-screen-add", [contexts[position].binding for position in fresh]),
        )
        # One missed direct command naming an independently stored object can
        # nominate a closer read. The usual parse and complete intent still decide.
        nominated: dict[int, int] = {}
        if current is not None and unattended is not None:
            for at in passed:
                position, index = flat[at]
                context = contexts[position]
                if position in nominated:
                    continue
                terms = command_objects(context.words(context.span(index)))
                if terms and unattended() and current(terms):
                    nominated[position] = at
        for at in nominated.values():
            del passed[at]
        jobs = [flat[at] for at in sorted(picked.union(nominated.values()))]
        heard = {(contexts[flat[at][0]].binding, flat[at][1]) for at in picked - blind}
        passes: dict[int, list[tuple[int, str]]] = {position: [] for position in fresh}
        for at, decision_id in passed.items():
            position, index = flat[at]
            passes[position].append((index, decision_id))
        asking = {position for position, _ in jobs} if held is not None else set[int]()

        def held_words(context: ParseContext) -> tuple[str, ...]:
            assert held is not None
            words = tuple(held(context.text))
            if words or current is None or len(context.sentences) != 1:
                return words
            # The Add's Search may see its own source before admission. Only
            # an independently stored current object may supply the missing
            # context. The normal intent check still owns authorization.
            objects = command_objects(context.text)
            return objects if len(objects) == 1 and current(objects) else ()

        contexts = [replace(
            context, screen_passes=tuple(passes[position]),
            held=held_words(context) if position in asking else context.held,
        ) if position in passes else context for position, context in enumerate(contexts)]
    found: dict[int, list[Parse]] = {position: [] for position in fresh}

    def read_one(context: ParseContext, index: int) -> Parse:
        records: list[DecisionRecordV1] = []
        decide = decider(send=send, bind=bind, operation=context.binding,
                         store_version=0, on_record=records.append,
                         expand_fields=turn and context.identity is not None)
        result = parse(index, context, decide=decide, holds=holds, unattended=unattended)
        if result.unheard and turn and (context.binding, index) in heard:
            result = result.model_copy(update={"unheard": False})  # The screen picked it.
        if (turn and not result.projection_ready and len(context.sentences) == 1
                and len(records) == 1):
            return (_command_proposal(context, records[0])
                    or (_part_proposal(context, records[0]) if len(contexts) == 1 else None)
                    or result)
        return result

    if jobs:
        with ThreadPoolExecutor(max_workers=min(MAX_ADD_PARSES, len(jobs))) as pool:
            futures = [pool.submit(contextvars.copy_context().run, read_one,
                                   contexts[position], index)
                       for position, index in jobs]
            for (position, _), future in zip(jobs, futures, strict=True):
                found[position].append(future.result())
            if turn:
                checks = [pool.submit(contextvars.copy_context().run, _check_intent,
                                      contexts[position], found[position], send, bind)
                          for position in fresh if found[position]]
                for check in checks:
                    check.result()
    if turn:
        for position in fresh:
            context = contexts[position]
            if current is not None:
                _check_object(context, found[position], current)
            if context.identity is None:
                found[position] = [_fact_items(context, row, quoted) for row in found[position]]
    return [(contexts[position], tuple(found[position])) for position in fresh]


def command_objects(text: str) -> tuple[str, ...]:
    """Object phrases eligible to nominate a choice after an unresolved command.

    Use only a direct imperative. Neither reported speech nor a negative or
    dismissed request can borrow authority from a word in a stored fact.
    This lookup never licenses a deletion.
    """
    clause = ask_clause(text)
    if withdrawn(text) or not text.startswith(clause):
        return ()
    target = command_object(clause)
    if not target or negated(target) or points_back(target):
        return ()
    listing = listed_values(target)
    objects = sorted(listing.values) if listing else target.split("、")
    return tuple(part for part in objects if content_terms(part)
                 or len(part) == 1 and own_token(part))


def _crosses(joined: str, before: str, after: str, name: str) -> bool:
    """The full stored wording needs material on both sides of the proposed break."""
    return (token_contained(name, joined) and not token_contained(name, before)
            and not token_contained(name, after))


def _fact_items(context: ParseContext, found: Parse, current: _Attested | None) -> Parse:
    """Keep an attested name across a break between two quoted objects.

    Resolve the boundary before the reading is recorded. A later receipt must
    use the same boundaries even after the memory supplying the name is gone.
    """
    if (found.kind != KINDS[-1] or not found.projection_ready or found.scope
            or found.part_only or found.replacement or len(found.asked) < 2
            or any(q.source == PREVIOUS for q in found.asked)):
        return found
    items: list[Span] = []
    for part in found.asked:
        if items and items[-1].end <= part.start:
            left = items[-1]
            joined = context.text[left.start:part.end]
            across = functools.partial(_crosses, joined, context.text[left.start:part.start],
                                       context.text[left.end:part.end])
            if any(map(across, context.held)) or (current and current((joined,), across)):
                items[-1] = left.model_copy(update={"end": part.end})
                continue
        items.append(part)
    return found.model_copy(update={"asked": items})


def _check_object(context: ParseContext, parses: list[Parse], current: _Current) -> None:
    """A missed command naming a current object warrants a question, never an erasure.

    Keep the original decision and source offsets even when the screen passed it over.
    A separate keep clause stays outside the unresolved range.
    """
    if len(context.sentences) != 1 or any(found.is_request for found in parses):
        return
    sentence = context.span(0)
    words = context.words(sentence)
    terms = command_objects(words)
    if not terms or not current(terms):
        return
    before = change_parts(ask_clause(words))[0].rstrip()
    decision = parses[0].decision_id if parses else dict(context.screen_passes).get(0)
    parses[:] = [Parse(
        sentence=sentence, is_request=True, kind=None, about=None, asked=[], scope=[],
        pending_end=sentence.start + len(before) if before != words else None,
        replacement=None, none_reason=None, confidence="split", decision_id=decision)]


@dataclass(frozen=True, slots=True)
class _RequestWindow:
    """Request end and, for a preceding replacement, its exact interval."""

    end: int
    prefix_start: int | None = None
    prefix_end: int | None = None


def _request_window(
    sentence: Span | ReadQuote, told: Span | ReadQuote | None,
    asked: Sequence[Span | ReadQuote], scope: Sequence[Span | ReadQuote],
) -> _RequestWindow:
    """Place the request relative to the quoted replacement in the source's own units.

    A reader may quote just the new value inside a longer introductory clause.
    Treat it as preceding the request only if every object and qualifier follows.
    The Add's character spans and the ledger's byte ranges must choose the same side.
    """
    def offsets(q: Span | ReadQuote) -> tuple[int, int]:
        return (q.start, q.end) if isinstance(q, Span) else (q.byte_start, q.byte_end)

    def same_source(q: Span | ReadQuote) -> bool:
        if isinstance(sentence, Span):
            return isinstance(q, Span) and q.source == sentence.source
        return (isinstance(q, ReadQuote) and q.source == sentence.source
                and q.source_digest == sentence.source_digest)

    start, stop = offsets(sentence)
    if told is None or not same_source(told):
        return _RequestWindow(stop)
    low, high = offsets(told)
    if (start <= low < high < stop and asked and all(
            same_source(q) and high <= offsets(q)[0] < offsets(q)[1] <= stop
            for q in (*asked, *scope))):
        return _RequestWindow(stop, low, high)
    return _RequestWindow(low if start < low < stop else stop)


def command_range(row: ReadRequest) -> tuple[int, int]:
    """The original byte interval, omitting a replacement on either side."""
    if not row.settled:
        return row.sentence.byte_start, row.hold_end
    window = _request_window(row.sentence, row.replacement, row.asked, row.scope)
    return window.prefix_end or row.sentence.byte_start, window.end


def _add_sentence(found: Parse) -> SentenceParse:
    sentence = found.held_sentence
    window = _request_window(sentence, found.replacement if found.is_request else None,
                             found.asked if found.settled else (), found.scope)
    return SentenceParse(window.prefix_end or sentence.start, window.end,
                         refuses=found.settled and found.is_request,
                         hidden=not found.settled, decision_id=found.decision_id,
                         unanswered=_unanswered((found,)),
                         asked=tuple((part.start, part.end) for part in found.asked
                                     if part.source == sentence.source and not (
                                         sentence.start < part.end and part.start < sentence.end))
                         if found.settled and found.is_request else ())


def _bound_add_read(
    scope_id: str, text: str, turn: AddTurnSource, bind: Bind,
) -> _MessageRead | None:
    """Join an existing read only when the rendered source proves its bound context."""
    if turn.previous is None or turn.turn_binding is None:
        return None

    def matches(context: ParseContext) -> bool:
        identity = context.identity
        return (
            context.scope_id == scope_id and context.mode == "turn" and identity is not None
            and identity.message_ordinal == 0 and identity.previous_turn_key is None
            and context.received == text and context.received_previous == turn.previous
            and context.add_turn == turn.turn_binding
        )

    with _read_lock:
        epoch = _sync_read_epoch()
        cutoff = _now_ms() - READ_TTL_MS
        kept = [read for created, read in _read.values() if created >= cutoff and matches(read[0])]
        pending = [future for context, future in _reading.values() if matches(context)]
    if len(kept) + len(pending) != 1:
        return None
    reading = kept[0] if kept else pending[0].result(timeout=READ_WAIT_S)
    slot = add_read_slot(bind, turn.turn_binding, turn.request_id, turn.ordinal)
    return reading if _keep_slot(slot, reading, epoch) else None


def _keep_slot(
    slot: str, reading: _MessageRead, epoch: int, offsets: MessageOffsets | None = None,
) -> bool:
    """Keep which reading an Add's message was admitted with; False when the epoch moved or
    the same message was admitted with another reading."""
    with _read_lock:
        if _sync_read_epoch() != epoch:
            return False
        now = _now_ms()
        key = reading[0].binding
        prior = _add_slots.get(slot)
        if prior is not None and prior[0] >= now - READ_TTL_MS and prior[1] != key:
            _add_slots[slot] = (now, None, None)
            return False
        _add_slots[slot] = (now, key, offsets)
        _add_slots.move_to_end(slot)
        while len(_add_slots) > _READ_KEPT:
            _add_slots.popitem(last=False)
    return True


def _add_parse(request: AddParseInput) -> dict[str, tuple[SentenceParse, ...]] | None:
    """The ``add_parse`` hook: the parse of every sentence the screen picks in the fresh user
    sources (`read_messages`), shown the words the user's store holds as a forget by statement
    shows them, and no parse for a source whose sentences it picked none of
    (the source was read: admission takes no request from it by rule)."""
    if request.send is None or request.bind is None:
        return None
    sources = [(source_id, text, spans) for source_id, text, spans in request.sources
               if ParseContext.of(text).text == text]  # quote offsets count its own characters
    if not sources:
        return None
    turns = [request.turns.get(source_id) for source_id, _, _ in sources]
    ledger = ledger_behind(request.store)
    readings: list[_MessageRead | None] = []
    kept: list[ForgetTurnRequestsV1 | None] = []
    fresh: list[int] = []
    for index, ((_, text, _), turn) in enumerate(zip(sources, turns, strict=True)):
        tagged = turn is not None and turn.turn_binding is not None
        reading = _bound_add_read(request.scope_id, text, turn, request.bind) if (
            turn is not None and tagged) else None
        record = None if turn is None or reading is not None or ledger is None else _kept_record(
            ledger, request.scope_id, _source_of(turn).record(request.bind), text, turn.offsets)
        # Admission can retry an interrupted check on the same fresh source.
        # A tagged turn must retain its client's previous-message binding.
        if not tagged and record is not None and record.unanswered and not record.refused:
            record = None
        readings.append(reading)
        kept.append(record)
        if reading is None and record is None and not (tagged and ledger is None):
            # Nothing of it was read yet: a client's tag without a reading is no reading.
            fresh.append(index)
    slots = [None if (turn := turns[index]) is None else _source_of(turn).slot(request.bind)
             for index in fresh]
    epoch = privacy_epoch.current()
    for index, slot, reading in zip(fresh, slots, read_messages(
        request.scope_id, [sources[index][1] for index in fresh],
        send=cast(Send, request.send), bind=request.bind, sources=slots,
        **_lookups(request.store, request.scope_id, next(
            (turn for turn in turns if turn is not None), None)),
    ), strict=True):
        readings[index] = reading
        turn = turns[index]
        if slot is not None:
            _keep_slot(slot, reading, epoch, turn.offsets if turn else None)
        if ledger is not None and turn is not None:
            _keep_record(ledger, request.scope_id, _source_of(turn), reading, request.bind,
                         turn.offsets)
    found: dict[str, tuple[SentenceParse, ...]] = {}
    for (source_id, text, _), reading, record, turn in zip(
            sources, readings, kept, turns, strict=True):
        if reading is not None:
            parsed = tuple(_add_sentence(sentence) for sentence in reading[1])
        elif record is not None:
            parsed = _recorded_sentences(record, text, turn.offsets if turn else None)
        else:
            continue
        # Read: the parse, not the request rules, decides it.
        found[source_id] = (*found.get(source_id, ()), *parsed)
    return found or None


def _source_of(turn: AddTurnSource) -> AddReadSource:
    return AddReadSource(turn.turn_binding, turn.session_id, turn.request_id, turn.ordinal,
                         lambda: turn.previous)


# How a message was read, kept --------------------------------------------------------------
def _scope_stop(row: ReadRequest | None, end: int) -> int:
    """Read enough original bytes to recover a following limit, keeping the command end."""
    if row is None or row.replacement is not None:
        return end
    return max([end, *(q.byte_end for q in row.scope if q.source == row.sentence.source
                       and q.source_digest == row.sentence.source_digest)])


def _sentence_stop(reading: RequestReadingV1) -> int:
    """A trailing scope quote extends the evidence window without supplying a replacement."""
    if any(reading.end <= q.byte_start and q.byte_end == reading.stop for q in reading.scope):
        return reading.end
    return reading.stop


def _scope_ranges(sentence: ReadQuote, qualifiers: Sequence[ReadQuote],
                  stop: int) -> list[RequestQuoteV1]:
    """Keep only ranges recoverable from the authenticated original message."""
    return [RequestQuoteV1(byte_start=q.byte_start, byte_end=q.byte_end)
            for q in qualifiers if q.source == sentence.source != PREVIOUS
            and sentence.byte_start <= q.byte_start < q.byte_end <= stop]


def _prior_replacement(row: ReadRequest | None) -> RequestQuoteV1 | None:
    """Preserve the read's evidence of a correction outside the planner's sentence.

    The two intervals stay disjoint. No replacement text becomes part of the request.
    """
    if (row is None or row.status != _YES or row.kind != VALUE or row.about != _USER
            or row.part_only or row.whole or row.refers_back or len(row.asked) != 1):
        return None
    told, sentence = row.replacement, row.sentence
    if (told is None or sentence.source != "message" or not sentence.source_digest
            or not 0 <= told.byte_start < told.byte_end <= sentence.byte_start
            or any(q.source != sentence.source or q.source_digest != sentence.source_digest
                   or len(q.text.encode("utf-8")) != q.byte_end - q.byte_start
                   for q in (told, *row.asked, *row.scope))
            or any(not sentence.byte_start <= q.byte_start < q.byte_end <= sentence.byte_end
                   for q in (*row.asked, *row.scope))):
        return None
    return RequestQuoteV1(byte_start=told.byte_start, byte_end=told.byte_end)


def message_record(
    context: ParseContext, parses: Sequence[Parse], rows: Sequence[ReadRequest],
    key: Callable[[tuple[int, int]], str], coordinate: ContentBindingDigest,
) -> ForgetTurnRequestsV1 | None:
    """Everything a later step needs of a message's reading, without a word of it: each
    request's key, byte ranges, kind and scope, and the sentences left unsettled. None for a
    message that asks nothing."""
    ready = {row.sentence.byte_start: row for row in rows if row.status == _YES}
    requests: list[TurnRequestV1] = []
    unsettled: list[UnsettledRangeV1] = []
    unmet: list[UnsettledRangeV1] = []
    for found in parses:
        sentence = _bound_quote(context, found.held_sentence, "")
        if sentence is None:
            continue
        span = (sentence.byte_start, sentence.byte_end)
        if found.settled and not found.is_request:
            if found.unmet == _COMMAND or found.unmet and not any(
                    row.is_request for row in parses):
                unmet.append(UnsettledRangeV1(byte_start=span[0], byte_end=span[1]))
            continue
        if not found.settled or max(len(found.asked), len(found.scope)) > MAX_READING_QUOTES:
            unsettled.append(UnsettledRangeV1(
                byte_start=span[0], byte_end=span[1], unheard=found.unheard))
            continue
        told = None if found.replacement is None or found.replacement.source == PREVIOUS \
            else _bound_quote(context, found.replacement, "")
        asked = [quote for part in found.asked
                 if (quote := _bound_quote(context, part, "")) is not None]
        scope = [quote for part in found.scope
                 if (quote := _bound_quote(context, part, "")) is not None]
        complete = len(asked) == len(found.asked) and len(scope) == len(found.scope)
        window = _request_window(sentence, told, asked if complete else (), scope)
        stop = _scope_stop(ready.get(span[0]), span[1])
        requests.append(TurnRequestV1(
            sentence_start=span[0], request_key=ContentBindingDigest(key(span)),
            reading=RequestReadingV1(
                end=window.end, stop=stop, prefix_start=window.prefix_start,
                prefix_end=window.prefix_end, prior_replacement=_prior_replacement(
                    ready.get(span[0])),
                asked=[RequestQuoteV1(
                    previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                    byte_end=quote.byte_end)
                       for quote in asked]
                if len(asked) == len(found.asked) else [],
                scope=_scope_ranges(sentence, scope, stop),
                kind=found.kind, about=found.about, whole=found.whole,
                ready=span[0] in ready, part_only=found.part_only, split=found.split,
                mostly_whole=found.mostly_whole)))
    if not requests and not unsettled and not unmet:
        return None
    return ForgetTurnRequestsV1(
        context=coordinate, requests=requests[:MAX_READ_REQUESTS],
        unsettled=unsettled[:MAX_READ_REQUESTS], unmet=unmet[:MAX_READ_REQUESTS],
        length=len(context.received.encode("utf-8")),
        unanswered=_unanswered(parses), refused=_unanswered(parses) and not any(
            not found.settled and found.confidence == _OUTAGE for found in parses),
        read_at=_now_ms())


def _unanswered(parses: Sequence[Parse]) -> bool:
    """Whether the provider gave no reading of a sentence, by an outage or a refusal. A doubt
    of its votes is a reading."""
    return any(not found.settled and found.confidence in (_OUTAGE, _REFUSED) for found in parses)


def read_record(
    rows: Sequence[ReadRequest], key: Callable[[tuple[int, int]], str],
    coordinate: ContentBindingDigest, length: int,
) -> ForgetTurnRequestsV1 | None:
    """`message_record` of a read already projected to its caller: the requests it issues and
    the sentences it answers unsure about."""
    spans = {row.sentence.byte_start: (row.sentence.byte_start, row.sentence.byte_end)
             for row in rows}
    requests = [TurnRequestV1(
        sentence_start=row.sentence.byte_start,
        request_key=ContentBindingDigest(key(spans[row.sentence.byte_start])),
        reading=RequestReadingV1(
            end=window.end, stop=stop, prefix_start=window.prefix_start,
            prefix_end=window.prefix_end, prior_replacement=_prior_replacement(row),
            asked=[RequestQuoteV1(previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                                  byte_end=quote.byte_end) for quote in row.asked],
            scope=_scope_ranges(row.sentence, row.scope, stop),
            kind=row.kind, about=row.about, whole=row.whole, ready=True, part_only=row.part_only,
            split=row.split, mostly_whole=row.mostly_whole))
        for row in rows if row.status == _YES and len(row.asked) <= MAX_READING_QUOTES
        for stop in (_scope_stop(row, row.sentence.byte_end),)
        for window in (_request_window(row.sentence, row.replacement, row.asked, row.scope),)]
    unsettled = [UnsettledRangeV1(byte_start=row.sentence.byte_start, byte_end=row.hold_end)
                 for row in rows if row.status == _UNSURE]
    if not requests and not unsettled:
        return None
    return ForgetTurnRequestsV1(
        context=coordinate, requests=requests[:MAX_READ_REQUESTS],
        unsettled=unsettled[:MAX_READ_REQUESTS], length=length, read_at=_now_ms())


def _digests(bind: Bind) -> Callable[[str, object], ContentBindingDigest]:
    return lambda purpose, value: ContentBindingDigest(bind(purpose, value))


def _kept_record(ledger: ForgetLedger, scope_id: str, binding: str,
                 text: str, offsets: MessageOffsets | None = None) -> ForgetTurnRequestsV1 | None:
    """The kept reading of a message of exactly this length; None without one."""
    record = ledger.turn(scope_id, ContentBindingDigest(binding))
    length = offsets.size if offsets is not None else len(text.encode())
    return record if record is not None and record.length == length else None


def _message_positions(
    record: ForgetTurnRequestsV1, offsets: MessageOffsets,
) -> ForgetTurnRequestsV1:
    """Publish only original coordinates. No later reader needs the rendered source."""
    def at(position: int) -> MessageByte:
        return offsets.message(RenderedByte(position))

    def quote(q: RequestQuoteV1) -> RequestQuoteV1:
        if q.previous:
            return q
        return RequestQuoteV1(byte_start=at(q.byte_start), byte_end=at(q.byte_end))

    def sentence(q: UnsettledRangeV1) -> UnsettledRangeV1:
        return q.model_copy(update={"byte_start": at(q.byte_start), "byte_end": at(q.byte_end)})

    def original(entry: TurnRequestV1) -> TurnRequestV1:
        reading = entry.reading
        if reading is not None:
            prior = reading.prior_replacement
            start = reading.prefix_start
            reading = reading.model_copy(update={
                "end": at(reading.end), "stop": at(reading.stop),
                "prefix_start": at(start) if start is not None else None,
                "prefix_end": at(reading.prefix_end) if reading.prefix_end is not None else None,
                "prior_replacement": quote(prior) if prior else None,
                "asked": [quote(q) for q in reading.asked],
                "scope": [quote(q) for q in reading.scope],
            })
        return TurnRequestV1(sentence_start=at(entry.sentence_start),
                             request_key=entry.request_key, reading=reading)

    return ForgetTurnRequestsV1(
        context=record.context, read_at=record.read_at, length=offsets.size,
        unanswered=record.unanswered, refused=record.refused,
        requests=[original(entry) for entry in record.requests],
        unsettled=[sentence(q) for q in record.unsettled],
        unmet=[sentence(q) for q in record.unmet])


def _keep_record(ledger: ForgetLedger | None, scope_id: str, source: AddReadSource,
                 reading: _MessageRead, bind: Bind,
                 offsets: MessageOffsets | None = None) -> ForgetTurnRequestsV1:
    """Keep how an Add's message was read; a message that asks nothing keeps nothing."""
    context, parses = reading
    binding = source.record(bind)
    digest = _digests(bind)
    coordinate = turn_context(digest, binding, context.received_previous)
    # A first turn can be read before the user's scope exists. Its Add
    # then persists the issued reading for the first time. Keep the key
    # the plugin already received for that very sentence.
    identity = context.identity
    turn = identity.turn_key if identity is not None and context.add_turn == binding else None
    message = None if turn is not None else bind(
        "forget-add-message", [source.request_id, source.ordinal])
    record = message_record(
        context, parses, project_reading(context, parses, bind=bind),
        lambda span: mint(digest, scope_id=scope_id, session_id=source.session_id,
                          turn_key=turn, request_id=message, received_text=context.received,
                          previous=context.received_previous, span=span),
        coordinate)
    if record is None:
        if ledger is None or ledger.turn(scope_id, ContentBindingDigest(binding)) is None:
            return ForgetTurnRequestsV1(context=coordinate, requests=[])
        # It asks nothing after all: that replaces what an outage left open.
        record = ForgetTurnRequestsV1(context=coordinate, requests=[],
                                      length=len(context.received.encode("utf-8")))
    if offsets is not None:
        record = _message_positions(record, offsets)
    return record if ledger is None else ledger.keep_turn(
        scope_id, ContentBindingDigest(binding), record)


def _recorded_sentences(
    record: ForgetTurnRequestsV1, text: str, offsets: MessageOffsets | None,
) -> tuple[SentenceParse, ...]:
    data = text.encode("utf-8")

    def at(byte: int) -> int:
        index = offsets.rendered(MessageByte(byte)) if offsets is not None else byte
        return len(data[:index].decode("utf-8"))

    return tuple(sorted((
        *(SentenceParse(at(entry.request_start), at(entry.reading.end), refuses=True, asked=tuple(
            (at(quote.byte_start), at(quote.byte_end)) for quote in entry.reading.asked
            if not quote.previous and not (entry.sentence_start < quote.byte_end
                                           and quote.byte_start < _sentence_stop(entry.reading))))
          for entry in record.requests if entry.reading is not None),
        *(SentenceParse(at(span.byte_start), at(span.byte_end), hidden=True,
                        unanswered=record.unanswered)
          for span in record.unsettled)), key=lambda sentence: sentence.start))


def _recorded_words(record: ForgetTurnRequestsV1, entry: TurnRequestV1, binding: str, text: str,
                    previous: Callable[[], str | None], bind: Bind) -> tuple[ReadQuote, ...] | None:
    """The quotes of what a kept request asks, read from its message again (its sentence when
    the votes split on the words); None when it quotes a previous message that can no longer
    be proven the one it was read beside."""
    assert entry.reading is not None
    quotes = entry.reading.asked or [RequestQuoteV1(
        byte_start=entry.sentence_start, byte_end=entry.reading.stop)]
    data = {"message": text.encode("utf-8")}
    if any(quote.previous for quote in quotes):
        before = previous()
        if before is None or turn_context(
                _digests(bind), binding, before) != record.context:
            return None
        data[PREVIOUS] = before.encode("utf-8")
    return tuple(ReadQuote(
        source, bind("forget-read-source", [binding, source]), quote.byte_start,
        quote.byte_end, data[source][quote.byte_start:quote.byte_end].decode("utf-8"))
        for quote in quotes for source in (_quoted_in(quote),))


def _quoted_in(quote: RequestQuoteV1) -> ReadSource:
    return PREVIOUS if quote.previous else "message"


def recorded_request(
    scope_id: str, entry: TurnRequestV1, binding: str, asked: tuple[ReadQuote, ...],
    sentence: str, bind: Bind, *, mode: ReadMode = "turn",
) -> ReadRequest:
    """A kept reading as the planner reads it, with the words its caller still holds."""
    reading = entry.reading
    assert reading is not None and reading.kind is not None and reading.about is not None
    digest = bind("forget-read-source", [binding, "message"])
    start, stop = entry.sentence_start, _sentence_stop(reading)
    # Recover qualifiers before trimming the evidence to the original command.
    # Saved offsets are message-relative UTF-8 bytes.
    data = sentence.encode("utf-8")
    qualifiers = tuple(ReadQuote(
        "message", digest, q.byte_start, q.byte_end,
        data[q.byte_start - start:q.byte_end - start].decode("utf-8")) for q in reading.scope)
    if stop < reading.stop:
        sentence = data[:stop - start].decode("utf-8")
    replacement = None
    if reading.prefix_end is not None or reading.end < stop:
        low, high = ((reading.prefix_start or start, reading.prefix_end)
                     if reading.prefix_end is not None else (reading.end, stop))
        text = data[low - start:high - start].decode("utf-8")
        replacement = ReadQuote("message", digest, low, high, text)
    return ReadRequest(
        start=0, end=len(sentence), statement=_bounded(" ".join(part.text for part in asked)),
        kind=reading.kind, status=_YES,
        refers_back=any(part.source == PREVIOUS or part.byte_start < start for part in asked),
        scope_id=scope_id, identity=None, context_digest=binding, mode=mode,
        sentence=ReadQuote("message", digest, start, stop, sentence), about=reading.about,
        whole=reading.whole, asked=asked, scope=qualifiers,
        replacement=replacement, decision_id=None, reason=None, part_only=reading.part_only,
        corrected_earlier=reading.prior_replacement is not None, split=reading.split,
        mostly_whole=reading.mostly_whole)


def issued_request(record: ForgetTurnRequestsV1, request_key: str, scope_id: str, binding: str,
                   statement: str, bind: Bind, *, original: str) -> ReadRequest | None:
    """A kept reading for a prepare, whose client sends back the words the read gave it; None
    for a key the message's reading does not list as ready."""
    entry = next((entry for entry in record.requests if entry.request_key == request_key), None)
    if entry is None or entry.reading is None or not entry.reading.ready:
        return None
    if (_sentence_stop(entry.reading) < entry.reading.stop
            and len(original.encode("utf-8")) != entry.reading.stop - entry.sentence_start):
        return None
    quotes = entry.reading.asked
    texts = [statement]
    if len(quotes) > 1:
        # The statement joins the quoted words by one space each (`_bounded`).
        data, at, texts = statement.encode("utf-8"), 0, list[str]()
        for quote in quotes:
            size = quote.byte_end - quote.byte_start
            texts.append(data[at:at + size].decode("utf-8", "ignore"))
            at += size + 1
    asked = tuple(ReadQuote(source, bind("forget-read-source", [binding, source]),
                            quote.byte_start, quote.byte_end, text)
                  for quote, text in zip(quotes, texts, strict=True)
                  for source in (_quoted_in(quote),))
    return replace(recorded_request(scope_id, entry, binding, asked, original, bind),
                   statement=statement)


def chat_statements(scope_id: str, texts: Sequence[str],
                    store: HookStore | None) -> tuple[str, ...] | None:
    """The ``chat_requests`` hook: what an Add's user messages ask to forget, as their settled
    parses read it (`to_old_reading`), in message order, each once; None when the store has no
    judge. An unsettled sentence asks nothing here: its facts are hidden until the user
    answers (`d7_outcome`)."""
    if store is None or store.judge_send is None:
        return None
    readings = read_messages(scope_id, texts, send=cast(Send, store.judge_send),
                             bind=store.bind_content, **_lookups(store, scope_id, None))
    statements: list[str] = []
    for context, parses in readings:
        for found in parses:
            if not found.settled:
                continue
            for statement in to_old_reading(found, context):
                if statement not in statements and len(statements) < MAX_CHAT_FORGETS:
                    statements.append(statement)
    return tuple(statements)


def _staged_read(
    scope_id: str, slot: str | None,
) -> tuple[_MessageRead, MessageOffsets | None] | None:
    if slot is None:
        return None
    with _read_lock:
        _sync_read_epoch()
        cutoff = _now_ms() - READ_TTL_MS
        stage = _add_slots.get(slot)
        cached = (None if stage is None or stage[1] is None or stage[0] < cutoff
                  else _read.get(stage[1]))
        if (stage is None or cached is None or cached[0] < cutoff
                or cached[1][0].scope_id != scope_id):
            return None
        return cached[1], stage[2]


def screen_texts(scope_id: str, messages: Sequence[tuple[str, AddReadSource]],
                 store: HookStore) -> list[str]:
    """A wholly withheld Add can skip extraction and its request reading.
    The fallback screen gets the same blank bytes as admission, even after
    restart. Keep the original offsets for any request beside a blank.
    """
    source = messages[0][1]
    reader = store.indexed_reader()
    hidden: dict[int, list[tuple[int, int]]] = {}
    # A forget can overtake an acknowledged Add. Its report is read
    # under the original id, its Evidence under the re-admission's.
    for admitted in admitted_request_ids(source.request_id):
        query = EvidenceRows(scope_kind="user", scope_id=scope_id,
                             session_id=source.session_id, request_id=admitted)
        after: str | None = None
        while True:
            page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
            for row in page:
                for span in row["withheld_spans"] or ():
                    if span["reason"] == "forgotten_value":
                        hidden.setdefault(row["ordinal"], []).append(
                            (span["byte_start"], span["byte_end"]))
            if len(page) < MAX_PAGE_SIZE:
                break
            after = page[-1]["object_id"]
        if page or after is not None:
            break

    return [readable_text(text, 0, hidden[item.ordinal]) if item.ordinal in hidden else text
            for text, item in messages]


def _reading_text(scope_id: str, text: str, source: AddReadSource, store: HookStore,
                  record: ForgetTurnRequestsV1) -> str | None:
    """Never project offsets in a rendered source onto the original UTF-8 bytes."""
    if ledger_behind(store) is None:
        return text
    masked, = screen_texts(scope_id, [(text, source)], store)
    return masked if record.length == len(masked.encode("utf-8")) else None


def waits_for_answer(record: ForgetTurnRequestsV1) -> bool:
    """Whether a message the provider gave no answer about is read again: within
    `OUTAGE_MS` of the first try, and always while a sentence was not heard at all. After
    that the person is told it could not be read."""
    return record.unanswered and (any(span.unheard for span in record.unsettled)
                                  or _now_ms() < (record.read_at or 0) + OUTAGE_MS)


def _add_records(scope_id: str, messages: Sequence[tuple[str, AddReadSource]],
                 store: HookStore, *, ask: bool = True) -> list[ForgetTurnRequestsV1]:
    """How each message of an Add was read: by the reading its admission made, kept in this
    process or in the store, else by one read now with the same inputs, which is kept too.
    Without ``ask`` nothing is sent, and a message with no reading asks nothing."""
    bind = store.bind_content
    ledger = ledger_behind(store)
    records: dict[int, ForgetTurnRequestsV1] = {}
    for index, (text, source) in enumerate(messages):
        record = None if ledger is None else _kept_record(
            ledger, scope_id, source.record(bind), text)
        if record is None and (staged := _staged_read(scope_id, source.slot(bind))) is not None:
            record = _keep_record(ledger, scope_id, source, staged[0], bind, staged[1])
        if record is not None and not (ask and waits_for_answer(record)):
            records[index] = record
    unread = [index for index in range(len(messages)) if index not in records]
    if not ask:
        records.update((index, ForgetTurnRequestsV1(context=turn_context(
            _digests(bind), messages[index][1].record(bind), ""), requests=[]))
            for index in unread)
    elif unread:
        slots = [messages[index][1].slot(bind) for index in unread]
        epoch = privacy_epoch.current()
        # Only a persisted Add has sealed Evidence. An unbound reader
        # can be asked before it has a workspace or a stored scope.
        pending = [messages[index] for index in unread]
        texts = screen_texts(scope_id, pending, store) if ledger is not None else [
            text for text, _ in pending]
        for index, slot, reading in zip(unread, slots, read_messages(
                scope_id, texts,
                send=cast(Send, store.judge_send), bind=bind, sources=slots,
                **_lookups(store, scope_id, messages[0][1])), strict=True):
            _keep_slot(slot, reading, epoch)
            records[index] = _keep_record(ledger, scope_id, messages[index][1], reading, bind)
    return [records[index] for index in range(len(messages))]


def _separate_facts(source: AddReadSource, reading: RequestReadingV1) -> bool:
    """One source of item boundaries for execution, receipts and source withholding."""
    return (source.turn_binding is None and reading.ready and reading.kind == KINDS[-1]
            and not reading.part_only and not reading.scope and reading.end == reading.stop
            and reading.prefix_end is None and reading.prior_replacement is None
            and len(reading.asked) > 1 and not any(q.previous for q in reading.asked)
            and all(a.byte_end <= b.byte_start
                    for a, b in zip(reading.asked, reading.asked[1:], strict=False)))


def _limits_apart(reading: RequestReadingV1) -> tuple[tuple[int, int], ...]:
    """Where the message limits a kept reading outside its asked words (``limits_apart``)."""
    return limits_apart(*_own_places(reading))


def _own_places(reading: RequestReadingV1) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Where this message says what a reading asks for, and what limits it."""
    asked, limits = ([(quote.byte_start, quote.byte_end) for quote in quotes
                      if not quote.previous] for quotes in (reading.asked, reading.scope))
    return asked, limits


def _entry_places(entry: TurnRequestV1, reading: RequestReadingV1) -> ParsedRequest:
    """A kept reading's own ranges: the command and the one object it points at in another
    sentence, what it keeps and what it tells instead. A qualifier within the words of what is
    asked says which thing is meant and keeps nothing."""
    start, limits = entry.sentence_start, _limits_apart(reading)
    told = None
    if reading.prefix_end is not None:
        told = (start if reading.prefix_start is None else reading.prefix_start,
                reading.prefix_end)
    elif reading.end < _sentence_stop(reading):
        told = reading.end, reading.stop
    elsewhere = _objects_elsewhere(entry, reading)
    return ParsedRequest(asked=tuple(sorted(((entry.request_start, reading.end), *elsewhere))),
        limits=limits, selects=limits_within(*_own_places(reading)), told=told,
        named=() if any(q.previous for q in reading.asked) else tuple(
            (quote.byte_start, quote.byte_end) for quote in reading.asked),
        whole=reading.whole or reading.kind == _NAMES)


def _objects_elsewhere(
    entry: TurnRequestV1, reading: RequestReadingV1,
) -> tuple[tuple[int, int], ...]:
    """Exact objects outside the command, leaving the gaps between siblings intact."""
    if len(reading.asked) > 1 and (not reading.ready or any(q.previous for q in reading.asked)):
        return ()
    stop = _sentence_stop(reading)
    spans = tuple((q.byte_start, q.byte_end) for q in reading.asked if not q.previous
                  and (q.byte_end <= entry.sentence_start or stop <= q.byte_start))
    return spans if all(a[1] <= b[0] for a, b in pairwise(spans)) else ()


def _statement_nomination(entry: TurnRequestV1, reading: RequestReadingV1, text: str) -> bool:
    """Keep the verb as context when a bare name could change the request.

    Only a single terminal object of a disputed kind qualifies. Leave known
    imperatives to their normal object lookup and never include another clause.
    """
    if (not reading.ready or not reading.split or not reading.whole or not reading.mostly_whole
            or len(reading.asked) != 1 or reading.scope or reading.prefix_end is not None
            or reading.prior_replacement or entry.sentence_start or reading.end != reading.stop):
        return False
    quote, = reading.asked
    data = text.encode("utf-8")
    if (quote.previous or not 0 < quote.byte_start < quote.byte_end <= reading.end == len(data)
            or len(text) > MAX_FORGET_STATEMENT_CHARS or command_object(text)):
        return False
    clauses = clause_pieces(text)
    return (len(clauses) == 1 and clauses[0][0] == 0
            and not token_spans(data[quote.byte_end:].decode("utf-8")))


def chat_add_statements(
    scope_id: str, texts: tuple[str, ...], store: HookStore, sources: Sequence[AddReadSource],
    ask: bool = True,
) -> tuple[AskedWords, ...] | None:
    """The ``chat_add_requests`` hook: what an Add's user messages ask to forget, as they were
    read (`_add_records`, which ``ask`` lets read one now), in message order, each once. A
    tagged message asks only what a keyed forget may be prepared from. A sentence that could
    not be read for sure comes marked so (`AskedWords.unsettled`)."""
    if store.judge_send is None:
        return None
    bind = store.bind_content
    asked: list[AskedWords] = []
    messages = list(zip(texts, sources, strict=True))
    for (text, source), record in zip(
            messages, _add_records(scope_id, messages, store, ask=ask), strict=True):
        # A queued repeat of a command can lose its object before the
        # screen reads it. Report an unresolved command locally without
        # exposing the object or claiming another verified erasure.
        if (not record.requests and not record.unsettled and not record.unmet
                and source.turn_binding is None
                and requested(text, complete=True) and ledger_behind(store) is not None
                and screen_texts(scope_id, [(text, source)], store)[0] != text):
            asked.append(AskedWords(WITHHELD_MARKER, unsettled=True))
        if not record.requests and not record.unsettled and not record.unmet:
            continue
        visible = _reading_text(scope_id, text, source, store, record)
        if visible is None:
            asked.append(AskedWords(WITHHELD_MARKER, unsettled=True))
            continue
        text = visible
        data = text.encode("utf-8")
        for span in record.unsettled:
            words = data[span.byte_start:span.byte_end].decode("utf-8")
            asked.append(AskedWords(
                words, unsettled=True, ordinal=source.ordinal, waits=waits_for_answer(record),
                refused=record.refused, unheard=span.unheard,
                at=AskedAt(text, ParsedRequest(asked=((span.byte_start, span.byte_end),)))))
        for span in record.unmet:
            # Without a place nobody is offered a choice for it.
            words = data[span.byte_start:span.byte_end].decode("utf-8")
            asked.append(AskedWords(words, unsettled=True, ordinal=source.ordinal))
        for entry in record.requests:
            if entry.reading is None:
                continue
            if not entry.reading.ready and add_unattended(store, scope_id, source):
                # No statement fallback can resolve a disagreement on the target.
                words = data[entry.sentence_start:entry.reading.stop].decode("utf-8")
                asked.append(AskedWords(words, unsettled=True, ordinal=source.ordinal))
                continue
            if not entry.reading.ready and source.turn_binding is not None:
                continue
            quotes = _recorded_words(record, entry, source.record(bind), text, source.previous,
                                     bind)
            if not quotes:
                asked.append(AskedWords(WITHHELD_MARKER, unsettled=True, ordinal=source.ordinal))
                continue
            reading = entry.reading
            if (source.turn_binding is None and _statement_nomination(entry, reading, text)
                    and add_unattended(store, scope_id, source)):
                # Search the statement, retaining its exact named bytes without
                # granting a whole-subject request on the strength of a split.
                places = _entry_places(entry, reading).model_copy(update={"whole": False})
                asked.append(AskedWords(_bounded(text), ordinal=source.ordinal,
                                        at=AskedAt(text, places)))
                continue
            # Independent quoted facts need independent searches. A scope,
            # replacement or plugin key belongs to its whole reading.
            separate = _separate_facts(source, reading)
            spans = tuple((part.byte_start, part.byte_end) for part in quotes)
            items = [(part.text, ParsedRequest(
                asked=(span,), named=(span,), siblings=tuple(s for s in spans if s != span)))
                     for part, span in zip(quotes, spans, strict=True)] if separate else [
                (" ".join(part.text for part in quotes), _entry_places(entry, reading))]
            for item, places in items:
                if words := _bounded(item):
                    asked.append(AskedWords(
                        words, reading.whole, reading.kind == _NAMES,
                        attribute=reading.kind == _ATTRIBUTE, ordinal=source.ordinal,
                        at=AskedAt(text, places)))
    # Chat opens records by words. Never let a second binding inherit the
    # first one's scope or turn, even if their bounded statements are equal.
    unique: dict[str, AskedWords] = {}
    for row in asked:
        unique.setdefault(row.words, row)
    if len(unique) != len(asked) and sources and add_unattended(store, scope_id, sources[0]):
        counts = Counter(row.words for row in asked)
        return tuple(row if counts[row.words] == 1 else replace(
            row, unsettled=True, at=None) for row in asked[:MAX_CHAT_FORGETS])
    return tuple(unique.values())[:MAX_CHAT_FORGETS]


class _Lookups(TypedDict):
    held: Sequence[str] | _Held
    holds: Holds | None
    current: _Current | None
    quoted: _Attested | None
    unattended: Callable[[], bool] | None


def add_unattended(store: HookStore, scope_id: str, source: AddReadSource | AddTurnSource) -> bool:
    """Read the original Add's decision, including after re-admission or a restart."""
    scope = ScopeV1(scope_kind="user", scope_id=scope_id)
    reader = store.indexed_reader()
    for admitted in admitted_request_ids(source.request_id):
        family = session_request_family(scope, source.session_id, admitted)
        query = RunRows(run_kind="session_ingestion", idempotency_key=family)
        after = None
        while page := reader.page(query, after=after, limit=MAX_PAGE_SIZE):
            for run in store.get_rows("run", [row["object_id"] for row in page]):
                if (run is None or run["scope_id"] != scope_id or run["scope_kind"] != "user"
                        or run["input_ref"] is None):
                    continue
                body = store.read_logical(run["input_ref"], "run_input")
                if (isinstance(body, SessionInventoryDurableRunInputV2)
                        and body.admission_digest == run["admission_digest"]
                        and body.business_key.session_id == source.session_id
                        and body.business_key.request_id == admitted):
                    return body.unattended
            if len(page) < MAX_PAGE_SIZE:
                break
            after = page[-1]["object_id"]
    return False


def _lookups(store: HookStore | None, scope_id: str,
             source: AddReadSource | AddTurnSource | None) -> _Lookups:
    """What an Add's reading looks up in the user's store: the words it holds of a message
    besides the Add ``request_id`` itself (`held_names`) and what it holds under a name
    (`held_under`)."""
    if store is None:
        return {"held": (), "holds": None, "current": None, "quoted": None, "unattended": None}
    request_id = source.request_id if source else None
    return {"unattended": (functools.partial(add_unattended, store, scope_id, source)
                           if source else None),
            "held": functools.partial(held_names, store, "user", scope_id,
                                      but=request_id),
            "current": functools.partial(_current_object, store, "user", scope_id, request_id),
            "quoted": functools.partial(_current_object, store, "user", scope_id, request_id),
            "holds": functools.partial(held_under, store, "user", scope_id)}


def _current_object(store: HookStore, scope_kind: str, scope_id: str,
                    request_id: str | None, objects: Sequence[str],
                    across: Callable[[str], bool] | None = None) -> bool:
    """Only current personal statements count. The incoming Add cannot prove itself.

    A readable quote can additionally attest a name boundary between two
    already authorized objects. It never supplies authority for a command.
    """
    reader = store.indexed_reader()
    query = MemoryTableRows(scope_kind=cast(Any, scope_kind), scope_id=scope_id,
                            entity_id=USER, lifecycle_state="active")
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        heads = [str(row["current_revision_id"]) for row in page]
        spans: list[QuoteSpanV1] = []
        for row in store.get_rows("revision", heads):
            if row is None:
                continue
            snapshot = row["snapshot"]
            if any(token_contained(obj, str(snapshot["statement"])) for obj in objects):
                if request_id is None or not _written_by(
                        store, scope_kind, scope_id, request_id, row["evidence_ids"]):
                    return True
            if across is not None:
                spans.extend(QuoteSpanV1.model_validate(q) for q in snapshot.get("quote_spans", ()))
        if spans and across is not None:
            ids = list(dict.fromkeys(q.evidence_id for q in spans))
            parts = dict(zip(ids, store.get_rows("evidence", ids), strict=True))
            for q in spans:
                part = parts[q.evidence_id]
                if not part or part["request_id"] == request_id or not part["text"] or any(
                        span["byte_start"] < q.byte_end and q.byte_start < span["byte_end"]
                        for span in part["withheld_spans"] or ()):
                    continue
                base = int(part["byte_start"])
                raw = str(part["text"]).encode()[q.byte_start - base:q.byte_end - base]
                text = raw.decode()
                if across(text) or any(token_contained(obj, text) for obj in objects):
                    return True
        if len(page) < MAX_PAGE_SIZE:
            return False
        after = str(page[-1]["object_id"])


def held_under(store: HookStore, scope_kind: str, scope_id: str, words: str) -> ReadHolding | None:
    """What the scope holds of whoever bears ``words`` as a stored name: ``facts`` when a
    current memory giving the name, or about its bearer, tells more than the name
    (`naming_value`), ``name`` when none does. The user's own names are only ever names.
    For words no one bears, return ``claim`` if they match a current statement, else None."""
    norm = name_norm(words)
    if not norm:
        return None
    reader = store.indexed_reader()
    named = reader.page(EntityNameRows(
        scope_kind=cast(Any, scope_kind), scope_id=scope_id, name_norms=(norm,)),
        after=None, limit=MAX_PAGE_SIZE)
    if not named:
        query = MemoryTableRows(scope_kind=cast(Any, scope_kind), scope_id=scope_id,
                                statement_digest=statement_digest(words))
        after = None
        while page := reader.page(query, after=after, limit=MAX_PAGE_SIZE):
            if any(row["lifecycle_state"] == "active" for row in page):
                return _CLAIM
            if len(page) < MAX_PAGE_SIZE:
                break
            after = str(page[-1]["object_id"])
        return None
    bearers = {str(row["entity_id"]) for row in named} - {USER}
    if not bearers:
        return "name"
    items = {str(row["naming_memory_id"]) for row in named if row["entity_id"] != USER}
    for bearer in sorted(bearers):
        items |= {str(row["object_id"]) for row in reader.page(MemoryTableRows(
            scope_kind=cast(Any, scope_kind), scope_id=scope_id, entity_id=bearer,
            lifecycle_state="active"), after=None, limit=MAX_PAGE_SIZE)}
    heads = [str(row["current_revision_id"]) for row in store.get_rows("item", sorted(items))
             if row is not None and row["lifecycle_state"] == "active"]
    told = any(row is not None and naming_value(str(row["snapshot"]["statement"])) is None
               for row in store.get_rows("revision", heads))
    return "facts" if told else "name"


MAX_HELD: Final = 16
"""Held names one parse is shown."""


def _written_by(store: HookStore, scope_kind: str, scope_id: str, request_id: str,
                refs: Sequence[str]) -> set[str]:
    """Which Search hits are the Add ``request_id``'s own messages or rest on one."""
    page = store.indexed_reader().page(EvidenceRows(
        scope_kind=cast(Any, scope_kind), scope_id=scope_id, request_id=request_id),
        after=None, limit=MAX_PAGE_SIZE)
    own = {str(row["object_id"]) for row in page}
    found = own.intersection(refs)
    items = {ref: str(row["current_revision_id"]) for ref, row in zip(
        refs, store.get_rows("item", refs), strict=True) if row is not None}
    heads = store.get_rows("revision", list(items.values()))
    return found | {ref for ref, head in zip(items, heads, strict=True)
                    if head is not None and own.intersection(head["evidence_ids"])}


def held_names(store: HookStore, scope_kind: str, scope_id: str, text: str, *,
               but: str | None = None) -> tuple[str, ...]:
    """The words of ``text`` the scope's memories hold, at most `MAX_HELD`, in message order:
    its entity names (entity name rows, token for token as names are stored,
    `statement.name_norm`), and, of each sentence that gives none, the content words
    (`content_terms`) that a lexical Search of the sentence finds in a stored memory, adjacent
    ones joined as the message writes them ("Corvane Labs" of "The user works at Corvane
    Labs.": a company is no entity). The parse
    reads a bare "forget X" of held words as a request and of any other as a dismissal. Only
    words the message itself says are shown, and never as held by the Add ``but`` that says
    them, whose messages are stored before they are read."""
    shown = f" {name_norm(text)} "
    found: dict[str, None] = {}
    reader = store.indexed_reader()
    query = EntityNameRows(scope_kind=cast(Any, scope_kind), scope_id=scope_id,
                           after_commit_seq=0)
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        for row in page:
            norm = str(row.get("name_norm") or "")
            if norm and f" {norm} " in shown:
                found.setdefault(str(row.get("name") or norm))
        if len(page) < MAX_PAGE_SIZE:
            break
        after = str(page[-1]["object_id"])
    for start, end in request_sentences(text)[:MAX_STATEMENT_SENTENCES]:
        # Each sentence has its own Search: of several requests in one message a Search of the
        # whole finds what most of its words name, and the others would read as dismissals.
        said = text[start:end]
        terms = content_terms(said)
        if not terms or any(f" {name_norm(name)} " in f" {name_norm(said)} " for name in found):
            continue
        for probe in (store.search_probe, store.search_embedded if beyond_latin(said) else None):
            # The memories are stored in English: a sentence in another script (Chinese,
            # Russian) shares no keyword with them, and only a Search with its embedding finds
            # the one whose quotes hold its words (one embedding request, then only when no
            # keyword route found a held word).
            if probe is None:
                continue
            hits = list(probe(scope_id, [said]))
            own = set[str]() if but is None or not hits else _written_by(
                store, scope_kind, scope_id, but, list(dict.fromkeys(ref for ref, _ in hits)))
            stored = {term for ref, content in hits if ref not in own
                      for term in content_terms(content)} & terms
            if words := _runs(said, stored):
                found.update(dict.fromkeys(words))
                break
    return tuple(found)[:MAX_HELD]



def _runs(text: str, terms: Set[str]) -> list[str]:
    """The runs of ``text`` whose tokens (`statement.token_spans`) write ``terms``: a token,
    or two adjacent tokens of their own (a Han term is two characters), adjacent ones
    (apart by spaces only) joined, in message order."""
    tokens = token_spans(text)
    marked: set[int] = set()
    for index, (token, _, _) in enumerate(tokens):
        if token in terms:
            marked.add(index)
        if index + 1 < len(tokens) and token + tokens[index + 1][0] in terms:
            marked.update((index, index + 1))
    joined: list[list[int]] = []
    for index in sorted(marked):
        _, start, end = tokens[index]
        if joined and not text[joined[-1][1]:start].strip():
            joined[-1][1] = end
        else:
            joined.append([start, end])
    return [text[start:end] for start, end in joined]


def message_ranges(scope_id: str, text: str, source: AddReadSource,
                   store: HookStore) -> tuple[RequestRange, ...] | None:
    """The ``request_ranges`` hook: the requests the parse settled in one stored user message
    (`_add_records`, the reading its Add was admitted with), as UTF-8 byte offsets: the request
    to its replacement, what follows in its sentence, and its asked quotes. None when the store
    has no judge, the text differs from its NFC form or a sentence is unsettled. Recall
    also requests pending ranges, which withhold only the sentence's own words."""
    if store.judge_send is None or ParseContext.of(text).text != text:
        return None
    (record,) = _add_records(scope_id, [(text, source)], store)
    if record.unsettled and not source.include_pending:
        return None
    settled: list[RequestRange] = []
    for entry in record.requests:
        reading = entry.reading
        if reading is None:
            continue
        if _separate_facts(source, reading):
            # An object quoted from another sentence owns only its exact bytes.
            # Within the command, partition the original range without overlapping
            # a sibling. This also keeps the source words bound on a retry.
            start = entry.request_start
            for index, quote in enumerate(reading.asked):
                low, high = quote.byte_start, quote.byte_end
                if entry.sentence_start <= low and high <= reading.end:
                    end = reading.end if index == len(reading.asked) - 1 else high
                    settled.append(RequestRange(start, end, end, ((low, high),)))
                    start = end
                else:
                    settled.append(RequestRange(low, high, high, ((low, high),)))
            if start < reading.end:
                settled.append(RequestRange(start, reading.end, reading.stop))
            continue
        asked = tuple((quote.byte_start, quote.byte_end) for quote in reading.asked
                      if not quote.previous and entry.sentence_start <= quote.byte_start
                      and quote.byte_end <= reading.end)
        found = RequestRange(
            entry.request_start, reading.end, _sentence_stop(reading), asked,
            part_only=reading.ready and reading.part_only,
            scoped=bool(reading.scope),
            topic=asks_topic(reading.kind, reading.whole or reading.split),
            kind=None if reading.split else reading.kind, separate=bool(_limits_apart(reading)),
            mostly_whole=reading.mostly_whole, split=reading.split)
        if source.turn_binding is None and (elsewhere := _objects_elsewhere(entry, reading)):
            for low, high in elsewhere:
                settled.append(replace(found, start=low, end=high, stop=high,
                                       asked=((low, high),)))
            if not asked:
                found = RequestRange(found.start, found.end, found.stop)
        settled.append(found)
    pending = [RequestRange(span.byte_start, span.byte_end, span.byte_end, pending=True)
               for span in record.unsettled]
    # The Add admits at most MAX_CHAT_FORGETS items, even when a single
    # sentence names several. Pending spans have their own admission.
    return tuple(sorted((*settled[:MAX_CHAT_FORGETS], *pending), key=lambda row: row.start))


def _bound_quote(context: ParseContext, span: Span, source_digest: str) -> ReadQuote | None:
    normalized, received = ((context.text, context.received) if span.source == "message"
                            else (context.previous, context.received_previous))
    if normalized == received:
        start, end = span.start, span.end
    else:
        source = NormalizedText.of(received)
        if source.text != normalized:
            return None
        start, end = source.origin[span.start], source.origin[span.end]
    if start is None or end is None or end <= start:
        return None
    return ReadQuote(span.source, source_digest, len(received[:start].encode("utf-8")),
                     len(received[:end].encode("utf-8")), received[start:end])


def _bound_scope(context: ParseContext, index: int, found: Parse,
                 decisions: Mapping[int, Parse]) -> bool:
    """A following sentence can restrict a command but cannot extend its authority."""
    start, end = context.sentences[index]
    for limit in found.scope:
        if limit.source == PREVIOUS or limit.start < start:
            return False
        if limit.end <= end:
            continue
        if found.replacement is not None or index + 1 >= len(context.sentences):
            return False
        low, high = context.sentences[index + 1]
        other = decisions.get(low)
        if not low <= limit.start < limit.end <= high or (
                other is not None and other.settled and other.is_request):
            return False
    return True


def project_reading(context: ParseContext, parses: tuple[Parse, ...], *,
                    bind: Bind) -> tuple[ReadRequest, ...]:
    """Project the selected parses and screen negatives from a bound message read."""
    if not context.binding:
        raise ValueError("A request projection needs a bound message reading")
    digests = {source: bind("forget-read-source", [context.binding, source])
               for source in ("message", "previous")}

    def quote(span: Span) -> ReadQuote | None:
        return _bound_quote(context, span, digests[span.source])

    decisions = {found.sentence.start: found for found in parses}
    passed = dict(context.screen_passes)
    rows: list[ReadRequest] = []
    received = context.received.encode("utf-8")
    for index, (start, _) in enumerate(context.sentences):
        found = decisions.get(start)
        if found is None and index not in passed:
            continue
        sentence = quote(found.held_sentence if found is not None else context.span(index))
        if sentence is None:
            raise ValueError("A parsed sentence has no received source range")
        beginning = len(received[:sentence.byte_start].decode("utf-8"))
        if found is None:
            rows.append(ReadRequest(
                start=beginning, end=beginning + len(sentence.text), statement="", kind=None,
                status=_NO, refers_back=False, scope_id=context.scope_id,
                identity=context.identity, context_digest=context.binding, mode=context.mode,
                sentence=sentence, about=None, whole=False, asked=(), scope=(),
                replacement=None, decision_id=passed[index], reason="screen_pass"))
            continue
        asked = tuple(part for part in map(quote, found.asked) if part is not None)
        scope = tuple(part for part in map(quote, found.scope) if part is not None)
        replacement = quote(found.replacement) if found.replacement is not None else None
        ready = (found.projection_ready and found.decision_id is not None
                 and found.kind is not None and found.about is not None
                 and 0 < len(asked) == len(found.asked) <= MAX_READING_QUOTES
                 and len(scope) == len(found.scope) <= MAX_READING_QUOTES
                 and _bound_scope(context, index, found, decisions)
                 and (found.replacement is None or replacement is not None)
                 and (replacement is None or not any(
                     part.source == replacement.source and part.byte_start < replacement.byte_end
                     and replacement.byte_start < part.byte_end for part in (*asked, *scope))))
        status: RequestAnswer
        reason: str | None
        if not found.settled:
            status, reason, statement = _UNSURE, found.confidence, sentence.text
        elif not found.is_request:
            status, reason, statement = _NO, found.none_reason, ""
        elif ready:
            status, reason = _YES, None
            statement = _bounded(" ".join(part.text for part in asked))
        else:
            status, reason, statement = _UNSURE, "unbound_request", sentence.text
        refers_back = any(part.source == "previous" or part.byte_start < sentence.byte_start
                          for part in asked)
        variants: list[ReadVariant] = []
        if ready and status == _YES:
            for words, limits in found.variants:
                targets = tuple(q for q in map(quote, words) if q is not None)
                qualifiers = tuple(q for q in map(quote, limits) if q is not None)
                if len(targets) != len(words) or len(qualifiers) != len(limits):
                    variants.clear()
                    break
                variants.append(ReadVariant(targets, qualifiers))
        rows.append(ReadRequest(
            start=beginning, end=beginning + len(sentence.text), statement=statement,
            kind=found.kind, status=status, refers_back=refers_back, scope_id=context.scope_id,
            identity=context.identity, context_digest=context.binding, mode=context.mode,
            sentence=sentence, about=found.about, whole=found.whole, asked=asked, scope=scope,
            replacement=replacement, decision_id=found.decision_id, reason=reason,
            variants=tuple(variants), part_only=found.part_only, split=found.split,
            mostly_whole=found.mostly_whole))
    return tuple(rows) if context.epoch == privacy_epoch.current() else ()


def read_add_requests(
    scope_id: str, messages: Sequence[tuple[str, AddReadSource]], store: HookStore,
    *, ask: bool = True,
) -> list[AddReadRequest]:
    """The requests of an Add's user messages a keyed forget may be prepared from, in message
    and sentence order, each with the key its reading was kept under.

    Args:
        scope_id: Authenticated workspace scope.
        messages: The Add's user messages, received as they are, in order.
        store: The workspace's reader and keyed binder.
        ask: Whether a message without a kept reading is read now.

    Returns:
        The requests; one whose words can no longer be read from its messages has no reading.
    """
    bind = store.bind_content
    ledger = ledger_behind(store)
    if ask and store.judge_send is not None:
        records: list[ForgetTurnRequestsV1 | None] = [*_add_records(scope_id, messages, store)]
    else:
        records = [None if ledger is None else _kept_record(
            ledger, scope_id, source.record(bind), text) for text, source in messages]
    projected: list[AddReadRequest] = []
    for (text, source), record in zip(messages, records, strict=True):
        if record is None or not record.requests:
            continue
        visible = _reading_text(scope_id, text, source, store, record)
        if visible is None:
            continue
        text = visible
        for entry in record.requests:
            if entry.reading is None or not entry.reading.ready:
                continue
            binding = source.record(bind)
            asked = _recorded_words(record, entry, binding, text, source.previous, bind)
            data = text.encode("utf-8")
            sentence = data[entry.sentence_start:_sentence_stop(entry.reading)].decode("utf-8")
            original = data[entry.sentence_start:entry.reading.stop].decode("utf-8")
            projected.append(AddReadRequest(
                source.ordinal, ContentBindingDigest(entry.request_key), sentence, entry,
                ContentBindingDigest(record.context),
                None if asked is None else recorded_request(
                    scope_id, entry, binding, asked, original, bind)))
    return projected


def read_text(
    scope_kind: str, scope_id: str, text: str, previous: str, store: HookStore | None, *,
    identity: ReadIdentity | None = None, mode: ReadMode = "turn",
) -> tuple[str, tuple[ReadRequest, ...]] | None:
    """Read a received message. The HTTP adapter projects only possible requests."""
    if store is None or store.judge_send is None:
        return None
    ((context, parses),) = read_messages(
        scope_id, [text], send=cast(Send, store.judge_send), bind=store.bind_content,
        previous=previous, held=held_names(store, scope_kind, scope_id, text),
        holds=functools.partial(held_under, store, scope_kind, scope_id),
        current=functools.partial(_current_object, store, scope_kind, scope_id, None),
        identities=(identity,), mode=mode)
    bind = store.bind_content
    rows = project_reading(context, parses, bind=bind)
    return context.received, tuple(row for row in rows if row.status != _NO)


def install(hooks: object) -> None:
    """Register the parse on the forget hooks: the request reading of a forget by statement,
    the Add side (screen and parse, with coverage coordinates for unsettled sentences),
    and the in-chat forget's reading of the same messages."""
    if isinstance(hooks, ForgetHooks):
        hooks.parse_override.append(_or_old(_statement_override))
        hooks.add_parse.append(_or_old(_add_parse))
        hooks.chat_requests.append(_or_old(chat_statements))
        hooks.chat_add_requests.append(_or_old(chat_add_statements))
        hooks.read_requests.append(_or_old(read_text))
        hooks.whole_asks.append(_or_old(asks_whole))
        hooks.attribute_asks.append(_or_old(asks_attribute))
        hooks.request_ranges.append(_or_old(message_ranges))
