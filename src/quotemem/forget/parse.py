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

A split, an unsure reply or a failed provider has one safe side, ``ask``: the sentence may be a
request. Its facts are stored hidden from recall until the user answers
(`ForgetRequestHiddenV2`, `d7_outcome`), and a fact naming the user is never hidden.

The module reads no language itself: it holds no pattern, word list or wording, only the prompt
file it sends.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence, Set
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from importlib.resources import files
from typing import Any, Final, Literal, Protocol, TypedDict, cast, get_args
from uuid import uuid4

from pydantic import ConfigDict, Field

from quotemem.api.memory_forget import MAX_READ_REQUESTS
from quotemem.core import privacy_epoch
from quotemem.core.early_check import beyond_latin
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.forget_remainder import readable_text
from quotemem.core.forget_reword import change_parts, code_ranges
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding
from quotemem.core.privacy import naming_value
from quotemem.core.query import ScopeV1
from quotemem.core.quote_location import NormalizedText
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import name_norm, token_spans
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
from quotemem.forget.hidden import HIDDEN_TTL_MS as HIDDEN_TTL_MS
from quotemem.forget.hidden import HiddenSource, HiddenSpanV2, Span
from quotemem.forget.parse_reply import (
    HELD,
    PARSE_SCHEMA_ID,
    PREVIOUS,
    SCREEN_SCHEMA_ID,
    ParseReplyV1,
    QuoteV1,
    RequestAnswer,
    ScreenReplyV1,
)
from quotemem.forget.plan import VALUE, PlanRequest
from quotemem.ingestion.forget_requests import MAX_CHAT_FORGETS, requested
from quotemem.service.forget_hooks import (
    AddParseInput,
    AddReadRequest,
    AddReadSource,
    AddTurnSource,
    AskedWords,
    ForgetHooks,
    HookStore,
    OwnNameReading,
    ReadIdentity,
    ReadMode,
    ReadQuote,
    ReadRequest,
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
from quotemem.store.indexed import MAX_PAGE_SIZE, EntityNameRows, EvidenceRows, MemoryTableRows
from quotemem.store.metadata import StrictModel

Kind = ReadKind
"""What a request asks to forget: all of an entity, its names, a tie to the user, one property,
one value, or one statement."""
About = ReadAbout
NoneReason = Literal["dismissal", "reminder", "question", "instruction", "plan", "report", "none"]
Confidence = Literal["agreed", "split", "unsure", "unavailable"]
"""How a parse was settled: the votes agreed, or the safe side after a split, an unsure answer
or no usable answer."""
D7Outcome = Literal["request", "store", "store_hidden"]
"""What an Add does with a sentence's facts: none stored (a request), stored, or stored hidden
from recall until the user answers."""


_log = logging.getLogger(__name__)

KINDS: Final[tuple[Kind, ...]] = get_args(Kind)
_NAMES: Final[Kind] = "names"
_ATTRIBUTE: Final[Kind] = "attribute"
_UNCLEAR: Final[About] = "unclear"
_DISMISSAL: Final = get_args(NoneReason)[0]
_QUESTION: Final = get_args(NoneReason)[2]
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
_REQUEST_KEY: Final = READING_KEYS[0]
_ASKED_KEY: Final = READING_KEYS[3]
_NONE_REASON_KEY: Final = READING_KEYS[-1]
_YES: Final = get_args(RequestAnswer)[0]
_NO: Final = get_args(RequestAnswer)[1]
_UNSURE: Final = get_args(RequestAnswer)[2]
_AGREED: Final[Confidence] = "agreed"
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
    """A settled request for all of who or what its words name: its kind is one of
    `_WHOLE_KINDS` (``entity`` or ``tie``), or every vote that answered gave one of the two."""

    unnamed: bool = False
    """An unsettled request that could not name what it asks (`Reading.unnamed`)."""
    pending_start: int | None = Field(default=None, exclude=True)
    """A disjoint replacement before every possible target of an unresolved read."""

    @property
    def held_sentence(self) -> Span:
        """Only the disputed part is held. A settled read always uses its full sentence."""
        if self.settled or self.pending_start is None:
            return self.sentence
        return Span(source=self.sentence.source, start=self.pending_start, end=self.sentence.end)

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
    prefix: int | None = None
    question: bool = False
    """Whether a vote read no request because the sentence is a question."""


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


def _located(quote: QuoteV1, texts: Mapping[str, str]) -> tuple[str, int, int] | None:
    """Where a quote stands in its offered text, or None when it is not an exact substring."""
    source = texts.get(quote.source)
    words = unicodedata.normalize("NFC", quote.text)
    if source is None or quote.source == HELD or not words:
        return None
    normalized = unicodedata.normalize("NFC", source)
    at = normalized.find(words)
    if at < 0 or normalized.find(words, at + 1) >= 0:
        return None
    return quote.source, at, at + len(words)


def _coordinates(quotes: Sequence[QuoteV1], texts: Mapping[str, str]) -> str | None:
    found = [_located(quote, texts) for quote in quotes]
    if any(place is None for place in found):
        return None
    return json.dumps(sorted({place for place in found if place is not None}))


def read(reply: ParseReplyV1, texts: Mapping[str, str]) -> dict[str, str] | None:
    """One vote's canonical readings by key, ids and coordinates only; None for a reply that
    quotes words not in its source. A request that quotes nothing says it cannot name what it
    asks from what it was shown (`Reading.unnamed`)."""
    if reply.request != _YES:
        denied = reply.request == _NO
        return {"request": reply.request, "kind": "none" if denied else _UNSURE,
                "about": "none", "asked": "[]", "scope": "[]", "replacement": "null",
                "none_reason": reply.none_reason if denied else _UNSURE}
    asked = _coordinates(reply.asked, texts)
    scope = _coordinates(reply.scope, texts)
    replacement = _coordinates([] if reply.replacement is None else [reply.replacement], texts)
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


type Holds = Callable[[str], ReadHolding | None]
"""What the store holds under exactly these words as a stored name; None when they name no one
(`held_under`)."""


def _split_kind(voted: Sequence[str], held: ReadHolding | None) -> Kind | None:
    """The kind of a request whose votes agree on the words asked and split on the kind alone.

    The store decides among the kinds voted. Words that are a stored name ask for their bearer
    when facts are told of it, and for the name when the name is all the store holds. Words no
    one bears ask for the kind most votes gave, a claim before its subject; never for a name
    when another kind was voted, as there is no name to forget."""
    kinds = [kind for kind in KINDS if kind in voted]
    if not kinds:
        return None
    if held is not None:
        subject: tuple[Kind, ...] = (KINDS[0], KINDS[2])
        for kind in (*subject, _NAMES) if held == "facts" else (_NAMES, *subject):
            if kind in kinds:
                return kind
    order: tuple[Kind, ...] = (*KINDS[3:], KINDS[0], KINDS[2])
    ranked: list[Kind] = [kind for kind in order if kind in kinds]
    return max(ranked, key=voted.count) if ranked else _NAMES


def _unsettled(span: Span, reading: Reading, confidence: Confidence) -> Parse:
    """A sentence that may ask to forget something: the safe side, nothing else is known."""
    return Parse(sentence=span, is_request=True, kind=None, about=None, asked=[], scope=[],
                 replacement=None, none_reason=None, confidence=confidence,
                 decision_id=reading.decision_id, unnamed=reading.unnamed)


def from_reading(sentence: int, context: ParseContext, reading: Reading, *,
                 holds: Holds | None = None) -> Parse:
    """The parse of a sentence from the typed call's readings (the safe side unless the votes
    agreed whether it is a request). With ``holds``, votes that name the same words and split
    on the kind alone are settled by what the store holds under them (`_split_kind`)."""
    span = context.span(sentence)
    request = _agreed(reading, "request")
    if request is None or (request == _YES and reading.unnamed):
        reason = reading.reasons.get("request", "unavailable")
        confidence: Confidence = _UNSURE if reason == _AGREED else reason
        return _unsettled(span, reading, confidence)
    if request == _NO:
        reason_value = _agreed(reading, "none_reason")
        none_reason = next((choice for choice in get_args(NoneReason)
                            if choice == reason_value), None)
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=none_reason, confidence=_AGREED,
                     decision_id=reading.decision_id)
    kind_value = _agreed(reading, "kind")
    about_value = _agreed(reading, "about")
    asked_value = _agreed(reading, "asked")
    if asked_value is None and reading.unanimous:
        asked_value = _widest(reading.asked)
    scope_value = _agreed(reading, "scope")
    # A qualifier already inside the identical asked value adds no limit. Keep its
    # words in the target. Never discard a separate limit or an unavailable vote.
    if (scope_value is None and reading.unanimous and kind_value == "value"
            and reading.reasons.get("scope") == "split" and _agreed(reading, "asked")
            and reading.scopes and len(reading.scopes) == len(reading.asked)):
        agreed = _spans(asked_value, sentence, context)
        if len(agreed) == 1 and all(
                part.source == agreed[0].source
                and agreed[0].start <= part.start < part.end <= agreed[0].end
                for vote in reading.scopes for part in _spans(vote, sentence, context)):
            scope_value = "[]"
    replacement_value = _agreed(reading, "replacement")
    replacement = _spans(replacement_value, sentence, context)
    asked = _spans(asked_value, sentence, context)
    if kind_value is None and asked and holds is not None:
        kind_value = _split_kind(reading.kinds, holds(
            " ".join(context.words(part) for part in asked)))
    if about_value is None and kind_value is not None:
        # Whose it is decides only whether a name asked is the user's own: a name the votes do
        # not agree on is not read as one, so the user's own names stay protected.
        about_value = _UNCLEAR
    return Parse(
        sentence=span, is_request=True,
        kind=next((kind for kind in KINDS if kind == kind_value), None),
        about=next((about for about in get_args(About) if about == about_value), None),
        asked=asked,
        scope=_spans(scope_value, sentence, context),
        replacement=replacement[0] if replacement else None, none_reason=None,
        confidence=_AGREED, decision_id=reading.decision_id,
        projection_ready=None not in (kind_value, about_value, asked_value, scope_value,
                                      replacement_value),
        whole=kind_value in _WHOLE_KINDS or (bool(reading.kinds) and all(
            kind in _WHOLE_KINDS for kind in reading.kinds)),
        attribute_vote=_ATTRIBUTE in reading.kinds)


def parse(sentence: int, context: ParseContext, *, decide: ParseDecider,
          holds: Holds | None = None) -> Parse:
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
    found = from_reading(sentence, context, first, holds=holds)
    if first.prefix is not None and found.is_request:
        found = found.model_copy(update={"pending_start": found.sentence.start + first.prefix})
    if first.question and not (found.settled and found.is_request):
        wanted = decide(alone, key, question=True)
        read = from_reading(sentence, context, wanted, holds=holds)
        if names(wanted, read) or not read.settled or not read.is_request:
            return read
        return _unsettled(context.span(sentence), wanted, "split")
    if not context.previous or not (found.unnamed or found.none_reason == _DISMISSAL):
        return found

    reading = decide(texts, key)
    pointed = from_reading(sentence, context, reading, holds=holds)
    if found.unnamed:
        return pointed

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
    return read(reply, _quoted(inputs)) if isinstance(reply, ParseReplyV1) else None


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
        return Reading(values={key: found.value for key, found in decision.outcomes.items()},
                       reasons={key: found.reason for key, found in decision.outcomes.items()},
                       decision_id=decision.decision_id, kinds=readings(_KIND_KEY),
                       unnamed="[]" in asked, unanimous=len(requests) == len(decision.record.votes),
                       asked=asked, scopes=readings("scope"),
                       prefix=_agreed_prefix(texts[target], target, [
                           vote.readings for vote in decision.record.votes]),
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
    for key, pos in proposed.items():
        if key in asks:
            continue
        uncertain = key in unsure
        parses[pos] = Parse(
            sentence=parses[pos].sentence, is_request=uncertain, kind=None, about=None, asked=[],
            pending_start=parses[pos].pending_start if uncertain else None,
            scope=[], replacement=None, none_reason=None,
            confidence=_UNSURE if uncertain else _AGREED, decision_id=decision_id)


def screen(sentences: Sequence[str], *, send: Send, bind: Bind, operation: str,
           previous: str = "") -> frozenset[int]:
    """The indexes of the sentences the parse reads."""
    picked, _ = _screen(sentences, send=send, bind=bind, operation=operation, previous=previous)
    return picked


def _screen(sentences: Sequence[str], *, send: Send, bind: Bind, operation: str,
            previous: str) -> tuple[frozenset[int], dict[int, str]]:
    """Picked sentence indexes and the decision ID of every sentence passed over."""
    picked: set[int] = set()
    passed: dict[int, str] = {}
    for first in range(0, len(sentences), MAX_SCREENED):
        part = sentences[first:first + MAX_SCREENED]
        texts = {_screen_id(index): text[:MAX_SCREEN_CHARS] for index, text in enumerate(part)}
        texts[PREVIOUS] = previous[:MAX_SCREEN_CHARS]
        decision = call(SCREEN_SPEC, Inputs(texts=texts), send=send, bind=bind,
                        operation=operation, store_version=0)
        outcome = decision.outcomes[SCREEN_KEY]
        if outcome.value is None:
            picked.update(range(first, first + len(part)))
            continue
        keys = {_screen_id(index): index for index in range(len(part))}
        selected = {first + keys[key] for key in json.loads(outcome.value)}
        picked.update(selected)
        passed.update((index, decision.decision_id) for index in range(first, first + len(part))
                      if index not in selected)
    return frozenset(picked), passed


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
READ_WAIT_S: Final = 120.0

type _MessageRead = tuple[ParseContext, tuple[Parse, ...]]

_read: OrderedDict[str, tuple[int, _MessageRead]] = OrderedDict()
_read_lock = threading.Lock()
_reading: dict[str, tuple[ParseContext, Future[_MessageRead]]] = {}
_add_slots: OrderedDict[str, tuple[int, str | None]] = OrderedDict()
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


def read_messages(
    scope_id: str, texts: Sequence[str], *, send: Send, bind: Bind,
    previous: str = "", held: Sequence[str] | _Held = (),
    holds: Holds | None = None, identities: Sequence[ReadIdentity | None] | None = None,
    sources: Sequence[str | None] = (), mode: ReadMode = "turn",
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
                            held=held if callable(held) else None, holds=holds)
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


def _read_fresh(contexts: Sequence[ParseContext], fresh: Sequence[int], *,
                send: Send, bind: Bind, mode: ReadMode, held: _Held | None,
                holds: Holds | None) -> list[_MessageRead]:
    """Batch the new sources' screen and parse the selected sentences in parallel."""
    if not fresh:
        return []
    passed: dict[int, str] = {}
    if mode == "statement":
        jobs = [(position, index) for position in fresh for index in _sentences(contexts[position])]
    else:
        flat = [(position, index) for position in fresh
                for index in range(len(contexts[position].sentences))]
        picked, passed = _screen(
            [contexts[position].words(contexts[position].span(index)) for position, index in flat],
            send=send, bind=bind, previous=contexts[fresh[0]].previous,
            operation=bind("forget-screen-add", [contexts[position].binding for position in fresh]),
        )
        jobs = [flat[at] for at in sorted(picked)]
        passes: dict[int, list[tuple[int, str]]] = {position: [] for position in fresh}
        for at, decision_id in passed.items():
            position, index = flat[at]
            passes[position].append((index, decision_id))
        asking = {position for position, _ in jobs} if held is not None else set[int]()
        contexts = [replace(
            context, screen_passes=tuple(passes[position]),
            held=tuple(held(context.text)) if held is not None and position in asking
            else context.held,
        ) if position in passes else context for position, context in enumerate(contexts)]
    found: dict[int, list[Parse]] = {position: [] for position in fresh}
    if jobs:
        with ThreadPoolExecutor(max_workers=min(MAX_ADD_PARSES, len(jobs))) as pool:
            futures = [pool.submit(parse, index, contexts[position], decide=decider(
                send=send, bind=bind, operation=contexts[position].binding,
                store_version=0), holds=holds) for position, index in jobs]
            for (position, _), future in zip(jobs, futures, strict=True):
                found[position].append(future.result())
            if mode == "turn":
                checks = [pool.submit(_check_intent, contexts[position], found[position],
                                      send, bind) for position in fresh if found[position]]
                for check in checks:
                    check.result()
    return [(contexts[position], tuple(found[position])) for position in fresh]


def _leading_value(sentence: ReadQuote, told: ReadQuote | None, asked: Sequence[ReadQuote],
                   scope: Sequence[ReadQuote]) -> int | None:
    """Cut a leading replacement only when all requested words follow it."""
    if (told is not None and told.source == sentence.source and asked
            and sentence.byte_start == told.byte_start < told.byte_end < sentence.byte_end
            and all(q.source == sentence.source and told.byte_end <= q.byte_start
                    and q.byte_end <= sentence.byte_end for q in (*asked, *scope))):
        return told.byte_end
    return None


def _add_sentence(found: Parse) -> SentenceParse:
    start, end = found.held_sentence.start, found.sentence.end
    if found.is_request and found.replacement is not None and (
            found.replacement.source == "message" and start < found.replacement.start < end):
        end = found.replacement.start  # what is told after the request is no part of it
    told = found.replacement
    if (found.settled and found.is_request and told is not None and told.source == "message"
            and start == told.start < told.end < end and found.asked
            and all(q.source == "message" and told.end <= q.start and q.end <= end
                    for q in (*found.asked, *found.scope))):
        start = told.end
    return SentenceParse(start, end, refuses=found.settled and found.is_request,
                         hidden=not found.settled, decision_id=found.decision_id)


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


def _keep_slot(slot: str, reading: _MessageRead, epoch: int) -> bool:
    """Keep which reading an Add's message was admitted with; False when the epoch moved or
    the same message was admitted with another reading."""
    with _read_lock:
        if _sync_read_epoch() != epoch:
            return False
        now = _now_ms()
        key = reading[0].binding
        prior = _add_slots.get(slot)
        if prior is not None and prior[0] >= now - READ_TTL_MS and prior[1] != key:
            _add_slots[slot] = (now, None)
            return False
        _add_slots[slot] = (now, key)
        _add_slots.move_to_end(slot)
        while len(_add_slots) > _READ_KEPT:
            _add_slots.popitem(last=False)
    return True


def _add_parse(request: AddParseInput) -> dict[str, tuple[SentenceParse, ...]] | None:
    """The ``add_parse`` hook: the parse of every sentence the screen picks in the fresh user
    sources (`read_messages`), shown the words the user's store holds as a forget by statement
    shows them, and no parse for a source whose sentences it picked none of
    (the source was read: admission takes no request from it by rule). An unsettled
    sentence's original byte coordinates accompany the accepted extraction reply.
    The Writer binds them before later publication can cover its revisions."""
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
            ledger, request.scope_id, _source_of(turn).record(request.bind), text)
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
            (turn.request_id for turn in turns if turn is not None), None)),
    ), strict=True):
        readings[index] = reading
        if slot is not None:
            _keep_slot(slot, reading, epoch)
        if ledger is not None and (turn := turns[index]) is not None:
            _keep_record(ledger, request.scope_id, _source_of(turn), reading, request.bind)
    found: dict[str, tuple[SentenceParse, ...]] = {}
    for (source_id, text, spans), reading, record in zip(sources, readings, kept, strict=True):
        if reading is not None:
            parsed = tuple(_add_sentence(sentence) for sentence in reading[1])
        elif record is not None:
            parsed = _recorded_sentences(record, text)
        else:
            continue
        # Read: the parse, not the request rules, decides it.
        found[source_id] = (*found.get(source_id, ()), *parsed)
        for sentence in parsed:
            if sentence.hidden and request.stage_hidden is not None:
                stored = tuple(
                    HiddenSpanV2(evidence_id=span.evidence_id, byte_start=span.byte_start,
                                 byte_end=span.byte_end)
                    for span in spans(sentence.start, sentence.end) or ()
                    if isinstance(span, QuoteSpanV1)
                )
                if stored:
                    request.stage_hidden(HiddenSource(stored, sentence.decision_id))
    return found or None


def _source_of(turn: AddTurnSource) -> AddReadSource:
    return AddReadSource(turn.turn_binding, turn.session_id, turn.request_id, turn.ordinal,
                         lambda: turn.previous)


# How a message was read, kept --------------------------------------------------------------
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
    for found in parses:
        sentence = _bound_quote(context, found.held_sentence, "")
        if sentence is None or (found.settled and not found.is_request):
            continue
        span = (sentence.byte_start, sentence.byte_end)
        if not found.settled:
            unsettled.append(UnsettledRangeV1(byte_start=span[0], byte_end=span[1]))
            continue
        told = None if found.replacement is None or found.replacement.source == PREVIOUS \
            else _bound_quote(context, found.replacement, "")
        asked = [quote for part in found.asked
                 if (quote := _bound_quote(context, part, "")) is not None]
        scope = [quote for part in found.scope
                 if (quote := _bound_quote(context, part, "")) is not None]
        requests.append(TurnRequestV1(
            sentence_start=span[0], request_key=ContentBindingDigest(key(span)),
            reading=RequestReadingV1(
                end=told.byte_start if told is not None and span[0] < told.byte_start < span[1]
                else span[1], stop=span[1],
                prefix_end=_leading_value(sentence, told, asked, scope)
                if len(asked) == len(found.asked) and len(scope) == len(found.scope) else None,
                asked=[RequestQuoteV1(
                    previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                    byte_end=quote.byte_end)
                       for quote in asked][:MAX_READING_QUOTES]
                if len(asked) == len(found.asked) else [],
                kind=found.kind, about=found.about, whole=found.whole,
                ready=span[0] in ready)))
    if not requests and not unsettled:
        return None
    return ForgetTurnRequestsV1(
        context=coordinate, requests=requests[:MAX_READ_REQUESTS],
        unsettled=unsettled[:MAX_READ_REQUESTS], length=len(context.received.encode("utf-8")),
        read_at=_now_ms())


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
            end=row.sentence.byte_end if (told := row.replacement) is None
            or told.source != row.sentence.source
            or not row.sentence.byte_start < told.byte_start < row.sentence.byte_end
            else told.byte_start, stop=row.sentence.byte_end,
            prefix_end=_leading_value(row.sentence, row.replacement, row.asked, row.scope),
            asked=[RequestQuoteV1(previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                                  byte_end=quote.byte_end) for quote in row.asked],
            kind=row.kind, about=row.about, whole=row.whole, ready=True))
        for row in rows if row.status == _YES and len(row.asked) <= MAX_READING_QUOTES]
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
                 text: str) -> ForgetTurnRequestsV1 | None:
    """The kept reading of a message of exactly this length; None without one."""
    record = ledger.turn(scope_id, ContentBindingDigest(binding))
    return record if record is not None and record.length == len(text.encode("utf-8")) else None


def _keep_record(ledger: ForgetLedger | None, scope_id: str, source: AddReadSource,
                 reading: _MessageRead, bind: Bind) -> ForgetTurnRequestsV1:
    """Keep how an Add's message was read; a message that asks nothing keeps nothing."""
    context, parses = reading
    binding = source.record(bind)
    message = bind("forget-add-message", [source.request_id, source.ordinal])
    digest = _digests(bind)
    coordinate = turn_context(digest, binding, context.received_previous)
    record = message_record(
        context, parses, project_reading(context, parses, bind=bind),
        lambda span: mint(digest, scope_id=scope_id, session_id=source.session_id,
                          request_id=message, received_text=context.received, span=span),
        coordinate)
    if record is None:
        return ForgetTurnRequestsV1(context=coordinate, requests=[])
    return record if ledger is None else ledger.keep_turn(
        scope_id, ContentBindingDigest(binding), record)


def _recorded_sentences(record: ForgetTurnRequestsV1, text: str) -> tuple[SentenceParse, ...]:
    data = text.encode("utf-8")

    def at(byte: int) -> int:
        return len(data[:byte].decode("utf-8"))

    return tuple(sorted((
        *(SentenceParse(at(entry.request_start), at(entry.reading.end), refuses=True)
          for entry in record.requests if entry.reading is not None),
        *(SentenceParse(at(span.byte_start), at(span.byte_end), hidden=True)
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
    start, stop = entry.sentence_start, reading.stop
    return ReadRequest(
        start=0, end=len(sentence), statement=_bounded(" ".join(part.text for part in asked)),
        kind=reading.kind, status=_YES,
        refers_back=any(part.source == PREVIOUS or part.byte_start < start for part in asked),
        scope_id=scope_id, identity=None, context_digest=binding, mode=mode,
        sentence=ReadQuote("message", digest, start, stop, sentence), about=reading.about,
        whole=reading.whole, asked=asked, scope=(),
        replacement=ReadQuote("message", digest, start, reading.prefix_end, "")
        if reading.prefix_end is not None else None if reading.end >= stop else ReadQuote(
            "message", digest, reading.end, stop, ""),
        decision_id=None, reason=None)


def issued_request(record: ForgetTurnRequestsV1, request_key: str, scope_id: str, binding: str,
                   statement: str, bind: Bind) -> ReadRequest | None:
    """A kept reading for a prepare, whose client sends back the words the read gave it; None
    for a key the message's reading does not list as ready."""
    entry = next((entry for entry in record.requests if entry.request_key == request_key), None)
    if entry is None or entry.reading is None or not entry.reading.ready:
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
    return replace(recorded_request(scope_id, entry, binding, asked, statement, bind),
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


def _staged_read(scope_id: str, slot: str | None) -> _MessageRead | None:
    if slot is None:
        return None
    with _read_lock:
        _sync_read_epoch()
        cutoff = _now_ms() - READ_TTL_MS
        stage = _add_slots.get(slot)
        cached = (None if stage is None or stage[1] is None or stage[0] < cutoff
                  else _read.get(stage[1]))
        if cached is None or cached[0] < cutoff or cached[1][0].scope_id != scope_id:
            return None
        return cached[1]


def _screen_texts(scope_id: str, messages: Sequence[tuple[str, AddReadSource]],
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
            record = _keep_record(ledger, scope_id, source, staged, bind)
        if record is not None:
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
        texts = _screen_texts(scope_id, pending, store) if ledger is not None else [
            text for text, _ in pending]
        for index, slot, reading in zip(unread, slots, read_messages(
                scope_id, texts,
                send=cast(Send, store.judge_send), bind=bind, sources=slots,
                **_lookups(store, scope_id, messages[0][1].request_id)), strict=True):
            _keep_slot(slot, reading, epoch)
            records[index] = _keep_record(ledger, scope_id, messages[index][1], reading, bind)
    return [records[index] for index in range(len(messages))]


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
    asked: dict[str, AskedWords] = {}
    messages = list(zip(texts, sources, strict=True))
    for (text, source), record in zip(
            messages, _add_records(scope_id, messages, store, ask=ask), strict=True):
        # A queued repeat of a command can lose its object before the
        # screen reads it. Report an unresolved command locally without
        # exposing the object or claiming another verified erasure.
        if (not record.requests and not record.unsettled and source.turn_binding is None
                and requested(text, complete=True) and ledger_behind(store) is not None
                and _screen_texts(scope_id, [(text, source)], store)[0] != text):
            asked.setdefault(WITHHELD_MARKER, AskedWords(WITHHELD_MARKER, unsettled=True))
        data = text.encode("utf-8")
        for span in record.unsettled:
            words = data[span.byte_start:span.byte_end].decode("utf-8")
            asked.setdefault(words, AskedWords(words, unsettled=True))
        for entry in record.requests:
            if entry.reading is None or not (entry.reading.ready or source.turn_binding is None):
                continue
            quotes = _recorded_words(record, entry, source.record(bind), text, source.previous,
                                     bind)
            if quotes and (words := _bounded(" ".join(part.text for part in quotes))):
                asked.setdefault(words, AskedWords(
                    words, entry.reading.whole, entry.reading.kind == _NAMES,
                    attribute=entry.reading.kind == _ATTRIBUTE))
    return tuple(asked.values())[:MAX_CHAT_FORGETS]


class _Lookups(TypedDict):
    held: Sequence[str] | _Held
    holds: Holds | None


def _lookups(store: HookStore | None, scope_id: str, request_id: str | None) -> _Lookups:
    """What an Add's reading looks up in the user's store: the words it holds of a message
    besides the Add ``request_id`` itself (`held_names`) and what it holds under a name
    (`held_under`)."""
    if store is None:
        return {"held": (), "holds": None}
    return {"held": functools.partial(held_names, store, "user", scope_id,
                                      but=request_id),
            "holds": functools.partial(held_under, store, "user", scope_id)}


def held_under(store: HookStore, scope_kind: str, scope_id: str, words: str) -> ReadHolding | None:
    """What the scope holds of whoever bears ``words`` as a stored name: ``facts`` when a
    current memory giving the name, or about its bearer, tells more than the name
    (`naming_value`), ``name`` when none does; None when no one bears it. The user's own names
    are only ever names: no request for one asks for everything about the user."""
    norm = name_norm(words)
    if not norm:
        return None
    reader = store.indexed_reader()
    named = reader.page(EntityNameRows(
        scope_kind=cast(Any, scope_kind), scope_id=scope_id, name_norms=(norm,)),
        after=None, limit=MAX_PAGE_SIZE)
    bearers = {str(row["entity_id"]) for row in named} - {USER}
    if not bearers:
        return "name" if named else None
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
    settled = [RequestRange(
        entry.request_start, entry.reading.end, entry.reading.stop,
        tuple((quote.byte_start, quote.byte_end) for quote in entry.reading.asked
              if not quote.previous and entry.sentence_start <= quote.byte_start
              and quote.byte_end <= entry.reading.end))
        for entry in record.requests if entry.reading is not None]
    pending = [RequestRange(span.byte_start, span.byte_end, span.byte_end)
               for span in record.unsettled]
    return tuple(sorted((*settled, *pending), key=lambda row: row.start))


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
                 and bool(asked) and len(asked) == len(found.asked)
                 and len(scope) == len(found.scope)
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
        rows.append(ReadRequest(
            start=beginning, end=beginning + len(sentence.text), statement=statement,
            kind=found.kind, status=status, refers_back=refers_back, scope_id=context.scope_id,
            identity=context.identity, context_digest=context.binding, mode=context.mode,
            sentence=sentence, about=found.about, whole=found.whole, asked=asked, scope=scope,
            replacement=replacement, decision_id=found.decision_id, reason=reason))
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
        for entry in () if record is None else record.requests:
            if record is None or entry.reading is None or not entry.reading.ready:
                continue
            binding = source.record(bind)
            asked = _recorded_words(record, entry, binding, text, source.previous, bind)
            sentence = text.encode("utf-8")[entry.sentence_start:entry.reading.stop].decode("utf-8")
            projected.append(AddReadRequest(
                source.ordinal, ContentBindingDigest(entry.request_key), sentence, entry,
                ContentBindingDigest(record.context),
                None if asked is None else recorded_request(
                    scope_id, entry, binding, asked, sentence, bind)))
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
