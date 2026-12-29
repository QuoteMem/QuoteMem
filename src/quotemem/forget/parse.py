"""Read whether a sentence asks the memory to forget, and what it asks, by one typed decision.

Which sentences of an Add's user messages are read is a model decision too: one screen vote
over all their sentences (`screen`) lists those that ask, or may ask, to forget; a message it
gives no reading of is parsed sentence by sentence. The Add's admission and its in-chat forget
read the same parses (`read_messages`), and so does a plugin's read of a turn (`read_text`). A
forget by statement parses every sentence of its words, unless they come from such a read
(``request_key``). The parse is one typed model call with recorded votes (`policy.RULES`): a
fifth reader is asked when four leave open whether something is asked, which thing is meant or
what kind of thing it is (`left_open`). Its reply gives the kind of request and quotes the
words asked by source and exact text; code finds each quote in its source and rejects a reply
whose quote is not an exact substring. Before a chat request stands, one intent vote checks the
proposals against the complete message. No free text of a reply is read.

A split, an unsure reply or a failed provider returns ``ask``. Admission reads
the original sentence coordinates even when the request remains unresolved.

The module reads no language itself: it holds no pattern, word list or wording, only the prompt
file it sends.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import json
import threading
import unicodedata
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from importlib.resources import files
from itertools import batched, groupby, pairwise
from typing import Any, Final, Literal, NamedTuple, Protocol, TypedDict, cast, get_args
from uuid import uuid4

from pydantic import ConfigDict, Field

from quotemem.agent.cut_values import clip, clips
from quotemem.agent.pii import contact_key
from quotemem.api.memory_forget import MAX_READ_REQUESTS
from quotemem.core import privacy_epoch, service_log
from quotemem.core.admission import session_request_family
from quotemem.core.clock import now_ms as _now_ms
from quotemem.core.controls import MAX_FORGET_ADD_ASKED, ForgetAddRangeV1
from quotemem.core.early_check import beyond_latin
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_cut import list_bounds
from quotemem.core.forget_detail import choice_number
from quotemem.core.forget_left import ask_clause, asked_characters
from quotemem.core.forget_match import (
    asks_everything,
    clauses,
    negated,
    only_joins,
    prohibits_forget,
)
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.forget_remainder import readable_text, says
from quotemem.core.forget_reword import (
    assignment_link,
    change_parts,
    code_ranges,
    command_object,
    given_value,
    listed_values,
    lone_characters,
    possessive_reference,
)
from quotemem.core.forget_time import source_reference
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding
from quotemem.core.message_offsets import MessageByte, MessageOffsets, RenderedByte
from quotemem.core.privacy import clause_pieces, naming_value
from quotemem.core.privacy_rule import contacts
from quotemem.core.privacy_words import MASK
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
    token_seq,
    token_spans,
)
from quotemem.core.storage_faults import storage_fault
from quotemem.core.technical_types import ReadAbout, ReadHolding, ReadKind, ReadSource
from quotemem.decide.book import MemoryBook
from quotemem.decide.policy import enough, full, half, unread, whole_ballot
from quotemem.decide.records import DecisionRecordV1, VoteV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Inputs,
    Send,
    SendReply,
    SendRequest,
    Spec,
    call,
    call_kept,
    input_digest,
    keeping,
)
from quotemem.decide.typed_call import (
    ballot as make_ballot,
)
from quotemem.forget.hidden import Span
from quotemem.forget.parse_reply import (
    HELD,
    PARSE_SCHEMA_ID,
    PREVIOUS,
    SCREEN_SCHEMA_ID,
    UNSOURCED,
    VALUE,
    ParseReplyV1,
    QuoteV1,
    RequestAnswer,
    ScreenReplyV1,
)
from quotemem.forget.request_record import ParsedRequest
from quotemem.forget.rules import chosen_kind, limits_apart, limits_within
from quotemem.ingestion.forget_requests import (
    MAX_CHAT_FORGETS,
    command_target,
    declines_forget,
    direct_object,
    points_at,
    points_back,
    reports_change,
    requested,
    speech_reference,
    whole_object,
    withdrawn,
)
from quotemem.ingestion.forget_requests import bounded_statement as _bounded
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
    SentenceParse,
    add_read_slot,
    egress,
)
from quotemem.service.request_key import RequestSpan, mint, turn_context
from quotemem.store.forget_ledger import (
    MAX_READING_QUOTES,
    ForgetLedger,
    ForgetTurnRequestsV1,
    PendingAnswerV1,
    PendingIntentV1,
    PendingParseV1,
    PendingPositionV1,
    PendingPrompt,
    PendingReadingV1,
    PendingVoteV1,
    RequestQuoteV1,
    RequestReadingV1,
    ScreenWindowV1,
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
    """An unsettled request that could not name what it asks: a reader quoted nothing."""
    beside: tuple[Parse, ...] = Field(default=(), exclude=True)
    """The other requests of its sentence, each a thing asked for by itself, and what only half
    of the readers ask for. A message read lists them all in its own order."""
    later: bool = Field(default=False, exclude=True)
    """Whether another request of its sentence comes before it."""
    repeats: int | None = Field(default=None, exclude=True)
    """The request of its message, by position, that already asks for the same."""
    references: tuple[Span, ...] = Field(default=(), exclude=True)
    """The complete set of earlier quotes that every reader gave together."""
    pending_start: int | None = Field(default=None, exclude=True)
    """A disjoint replacement before every possible target of an unresolved read."""

    pending_end: int | None = Field(default=None, exclude=True)
    """Start of a replacement that follows every proposed target."""

    @property
    def held_sentence(self) -> Span:
        """Only the disputed part is held. A settled read always uses its full sentence."""
        if self.settled or (self.pending_start is None and self.pending_end is None):
            return self.sentence
        start = self.sentence.start if self.pending_start is None else self.pending_start
        return Span(source=self.sentence.source, start=start,
                    end=self.pending_end or self.sentence.end)

    variants: tuple[tuple[tuple[Span, ...], tuple[Span, ...]], ...] = Field(
        default=(), exclude=True)
    """Per-vote target and scope quotes for an immediate, source-bound part decision. On an
    unsettled or ``unmet`` read, or a request that names nothing, they are all its readers
    quote; none when one heard something told in it."""

    possible_referent: Span | None = Field(default=None, exclude=True)
    """A disputed referent for a question only. Never an actionable target."""

    unmet: Unmet | None = Field(default=None, exclude=True)
    """No request by the count, though a reader called it one or every reader heard a command
    to forget something it names. It takes nothing and holds nothing: it is only answered."""

    unheard: bool = Field(default=False, exclude=True)
    """Unsettled for want of an answer, and no reader called it a request."""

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

    @property
    def current(self) -> bool:
        """Whether no privacy change touched its scope since: what it shows may still be read."""
        return not privacy_epoch.moved(self.epoch, self.scope_id)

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
    possible_referent: str | None = None
    """The common source coordinates when only the referent is in dispute."""
    called: bool = False
    """Whether a vote called it a request, or could not tell."""
    denials: tuple[str | None, ...] = ()
    """What each vote that read no request heard instead."""
    question: bool = False
    """Whether a vote read no request because the sentence is a question."""
    targets: Callable[[Holds | None, Callable[[], bool] | None], tuple[Target, ...]] = (
        field(default=lambda holds, unattended: (), compare=False, repr=False))
    """What the votes ask to forget (`targets`), given what the store holds under words and
    whether nobody is there to be asked."""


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


def _located(
    quote: QuoteV1, texts: Mapping[str, str], target: str | None,
    original: Mapping[str, str] | None,
) -> tuple[str, int, int] | None:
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
    shown = unicodedata.normalize("NFC", source)
    start = shown.find(words)
    end = start + len(words)
    if start < 0 or shown.find(words, start + 1) >= 0:
        return None
    if MASK in words:
        # Every mask must come from the guard, with a complete run and a visible anchor.
        if original is None or not any(
                c != MASK and unicodedata.category(c)[0] in "LNS" for c in words):
            return None
        raw = unicodedata.normalize("NFC", original[key])
        if (len(raw) != len(shown) or MASK in raw[start:end]
                or words.startswith(MASK) and start and shown[start - 1] == MASK
                or words.endswith(MASK) and shown.startswith(MASK, end)):
            return None
    return key, start, end


def _coordinates(
    quotes: Sequence[QuoteV1], texts: Mapping[str, str], target: str | None = None,
    original: Mapping[str, str] | None = None,
) -> str | None:
    # An empty quote beside one that names words names nothing more.
    worded = [quote for quote in quotes if quote.text] or quotes
    found = [_located(quote, texts, target, original) for quote in worded]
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
    replacements = [] if reply.replacement is None else [reply.replacement]
    original = texts
    if any(MASK in quote.text for quote in (*reply.asked, *reply.scope, *replacements)):
        shown = egress("/chat/completions", dict(texts))
        texts = {key: value for key, value in shown.items() if isinstance(value, str)}
    asked = _coordinates(reply.asked, texts, target, original)
    scope = _coordinates(reply.scope, texts, target, original)
    replacement = _coordinates(replacements, texts, target, original)
    if asked is None or scope is None or replacement is None:
        return None
    return {"request": reply.request, "kind": reply.kind, "about": reply.about, "asked": asked,
            "scope": scope, "replacement": replacement, "none_reason": "not_applicable"}


def _spans(value: str | None, sentence: int, context: ParseContext) -> list[Span]:
    """Spans of a canonical coordinate list, in message coordinates."""
    return [] if value is None else _placed(_places(value), sentence, context)


def _placed(places: Sequence[_Place], sentence: int, context: ParseContext) -> list[Span]:
    """Places in the offered texts, in message coordinates."""
    spans: list[Span] = []
    starts = {context.key(index): context.sentences[index][0]
              for index in context.offered(sentence)}
    for source, start, end in places:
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
"""What the store holds under exactly these words (`held_under`)."""


def _dismissed(reason: str | None) -> bool:
    """Whether a reader heard a conversational dismissal."""
    return reason == _DISMISSAL


def _unsettled(span: Span, reading: Reading, confidence: Confidence, *, unnamed: bool = False,
               variants: tuple[tuple[tuple[Span, ...], tuple[Span, ...]], ...] = ()) -> Parse:
    """A sentence that may ask to forget something: the safe side, nothing else is known."""
    return Parse(sentence=span, is_request=True, kind=None, about=None, asked=[], scope=[],
                 replacement=None, none_reason=None, confidence=confidence, variants=variants,
                 decision_id=reading.decision_id, unnamed=unnamed,
                 unheard=confidence in (_OUTAGE, _REFUSED) and not reading.called)


def _variants(reading: Reading, sentence: int, context: ParseContext,
              ) -> tuple[tuple[tuple[Span, ...], tuple[Span, ...]], ...]:
    """What each reader who called a sentence a request quotes; none when one of them heard
    something told in it."""
    if any(value != "[]" for value in reading.replacements):
        return ()
    return tuple((tuple(_spans(words, sentence, context)), tuple(_spans(near, sentence, context)))
                 for words, near in zip(reading.asked, reading.scopes, strict=False))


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


def _told(reading: Reading, key: str, named: Sequence[Target]) -> str | None:
    """The new value a sentence gives beside its request: the quote agreed on, else the widest
    of this sentence that holds every other reader's, as it protects the most words. None while
    they lie apart. Words the readers ask to forget are no new value."""
    if (agreed := _agreed(reading, "replacement")) is not None:
        return agreed
    own = [value for value in reading.replacements if value != "[]" and all(
        place[0] == key and not any(_inside(place, thing.place) for thing in named)
        for place in _places(value))]
    return _covering_scope(own) if own else "[]"


def _amount_of_it(words: str) -> bool:
    """A quantity pointing back, without a subject of its own."""
    parts = words.split()
    if not parts or not points_back(parts[-1]):
        return False
    return not content_terms(words) or asks_everything(" ".join(parts[:-1]), whole=True)


def _amount_scope(words: str) -> bool:
    """A scope may name only the amount of the subject a reader already points at."""
    if _amount_of_it(words):
        return True
    if not beyond_latin(words):
        return False
    return asks_everything(words, whole=True) or (
        asks_everything(words[:-1], whole=True) and beyond_latin(words[-1])
        and not lone_characters(words[-1]))


def _appended_amount(text: str, end: int) -> bool:
    """A continuation that names no object beyond the original subject."""
    tail = text[end:].rstrip(" .。")
    listing = listed_values(text, require_personal_label=False)
    return bool(listing and text[:end].casefold() in listing.values and len(listing.values) == 2
                and any(_amount_of_it(value) and tail.casefold().endswith(value)
                        and only_joins(tail[:-len(value)]) for value in listing.values))


def _own_things(things: Sequence[Target], sentence: int, context: ParseContext, *,
                subjects: bool) -> list[Target]:
    """The targets that name a thing of their own."""
    own: list[Target] = []
    for thing in things:
        part, = _placed([thing.place], sentence, context)
        if own and own[-1].kind in _WHOLE_KINDS and own[-1].state != "open":
            if possessive_reference(context.words(part)):
                continue
            if (subjects and len(things) == 2 and _amount_of_it(context.words(part))
                    and all(item.state == "settled" and item.place[0] == context.key(sentence)
                            for item in things)):
                continue
        own.append(thing)
    return own


def from_reading(sentence: int, context: ParseContext, reading: Reading, *,
                 holds: Holds | None = None, unattended: Callable[[], bool] | None = None,
                 ties: bool = True) -> Parse:
    """The parse of a sentence from the typed call's readings (the safe side unless the votes
    agreed whether it is a request). Each thing it asks to forget is a request of its own
    (`targets`): the first one, and the others `beside` it. ``holds`` is what the store holds
    under words. Without ``ties`` a thing only half of the readers name names nothing yet."""
    span = context.span(sentence)
    request = _agreed(reading, "request")
    text = context.words(span)
    dismissed = withdrawn(text)
    if dismissed or reports_change(text) or prohibits_forget(text):
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=_DISMISSAL if dismissed else None,
                     confidence=_AGREED, decision_id=reading.decision_id)
    subjects = (reading.unanimous and set(reading.kinds) == {KINDS[0]}
                and set(reading.scopes) == set(reading.replacements) == {"[]"})
    found = _own_things(reading.targets(holds, unattended), sentence, context,
                        subjects=subjects) if request == _YES else []
    named = [thing for thing in found if thing.state == "settled" or ties and thing.state == "tied"]
    unnamed = not named and "[]" in reading.asked
    if request is None or (request == _YES and unnamed):
        reason = reading.reasons.get("request", "unavailable")
        return _unsettled(span, reading, _UNSURE if reason == _AGREED else reason,
                          unnamed=unnamed, variants=_variants(reading, sentence, context))
    if request == _NO:
        reason_value = _agreed(reading, "none_reason")
        none_reason = next((choice for choice in get_args(NoneReason)
                            if choice == reason_value), None)
        unmet = _unmet(reading, text)
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=none_reason, confidence=_AGREED,
                     decision_id=reading.decision_id, unmet=unmet,
                     variants=_variants(reading, sentence, context) if unmet else ())
    about = _agreed(reading, "about")
    told_value = _told(reading, context.key(sentence), named)
    told = _spans(told_value, sentence, context)
    if not named:
        kind = _agreed(reading, "kind")
        return Parse(
            sentence=span, is_request=True, kind=next((k for k in KINDS if k == kind), None),
            about=next((whose for whose in get_args(About) if whose == about), None), asked=[],
            scope=_spans(_agreed(reading, "scope"), sentence, context),
            replacement=told[0] if told else None, none_reason=None, confidence=_AGREED,
            decision_id=reading.decision_id,
            whole=bool(reading.kinds) and _WHOLE_KINDS.issuperset(reading.kinds),
            mostly_whole=_mostly_whole(reading.kinds),
            variants=_variants(reading, sentence, context))
    # The previous message is pointed at once, whatever it says.
    before = [thing for thing in named if thing.place[0] == PREVIOUS]
    groups = [*([before] if before else []),
              *([thing] for thing in named if thing.place[0] != PREVIOUS)]
    rows = [_request(span, reading, group, sentence, context,
                     told[0] if told else None, ready=told_value is not None) for group in groups]
    if told and _agreed(reading, "replacement") is None:
        # A shared component could be withheld on both sides. Only
        # distinct names with a common ending can safely share a word.
        words = content_terms(context.words(told[0]))
        if any(words & content_terms(context.words(part)) and not (
                len(rows) == 1 and row.kind == KINDS[0]
                and distinct_name_head(context.words(part), context.words(told[0])))
               for row in rows for part in row.asked):
            return _unsettled(span, reading, "split")
    for thing in found:
        if thing.state == "open":
            part, = _placed([thing.place], sentence, context)
            rows.append(_unsettled(span, reading, "split", variants=tuple(
                (tuple(_placed(words, sentence, context)), tuple(_placed(near, sentence, context)))
                for _, words, near in thing.voices)).model_copy(update={} if (
                    part.source != span.source) else {
                        "pending_start": part.start, "pending_end": part.end}))
    first, *others = sorted(rows, key=lambda row: (
        not row.settled, [(part.source != PREVIOUS, part.start) for part in row.asked]))
    if others and subjects and len(set(reading.asked)) == 1:
        together = tuple(_spans(reading.asked[0], sentence, context))
        if all(part.source == span.source and part.end <= span.start for part in together):
            first = first.model_copy(update={"references": together})
    return first.model_copy(update={"beside": tuple(others)}) if others else first


def _mostly_whole(kinds: Sequence[str]) -> bool:
    return sum((kind in _WHOLE_KINDS) - (kind in _DETAIL_KINDS) for kind in kinds) > 0


def _request(span: Span, reading: Reading, things: Sequence[Target], sentence: int,
             context: ParseContext, told: Span | None, *, ready: bool) -> Parse:
    """The request for the things one reference names, counted by its best supported one."""
    lead = max(things, key=lambda thing: len(thing.voices))
    limits = list(dict.fromkeys(limit for thing in things for limit in thing.limits))
    said = [(words, near) for _, words, near in lead.voices if words or near]
    # Pass the readers' own target and scope coordinates along. Agreement
    # about the request cannot be supplied by the later part vote.
    apart = len(things) == 1 and not reading.denied and len(set(said)) > 1
    return Parse(
        sentence=span, is_request=True, kind=lead.kind, about=lead.about,
        asked=_placed([thing.place for thing in things], sentence, context),
        scope=_placed(limits, sentence, context), replacement=told, none_reason=None,
        confidence=_AGREED, decision_id=reading.decision_id,
        projection_ready=ready and lead.kind is not None,
        whole=lead.kind in _WHOLE_KINDS or lead.kind is None and _WHOLE_KINDS.issuperset(
            lead.kinds),
        variants=tuple((tuple(_placed(words, sentence, context)),
                        tuple(_placed(near, sentence, context)))
                       for words, near in said) if apart else (),
        split=lead.split, mostly_whole=_mostly_whole(lead.kinds))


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
    found = from_reading(sentence, context, first, holds=holds, unattended=unattended,
                         ties=not context.previous)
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
        # The first readers' limits and new values hold for what this reading settles.
        kept = [part for value in (*first.scopes, *first.replacements)
                for part in _spans(value, sentence, context)]
        read = _limited(from_reading(sentence, context, wanted, holds=holds,
                                     unattended=None if kept else unattended), kept)
        if names(wanted, read) or not read.settled or not read.is_request:
            return read if read.is_request or read.unmet or not first.kinds else (
                read.model_copy(update={"unmet": _DOUBT}))
        return _unsettled(context.span(sentence), wanted, "split")
    if not context.previous or not (found.unnamed or _dismissed(found.none_reason)):
        return found

    reading = decide(texts, key)
    pointed = from_reading(sentence, context, reading, holds=holds)
    if found.unnamed:
        tied = from_reading(sentence, context, first, holds=holds, unattended=unattended)
        return tied if tied.settled and not pointed.settled else pointed

    if not names(reading, pointed):
        return found
    again = decide(texts, key)
    return pointed if names(again, from_reading(
        sentence, context, again, holds=holds)) else found


def _limited(found: Parse, kept: Sequence[Span]) -> Parse:
    """A request with what the first readers of its sentence said stays, save words it asks
    for itself."""
    rows = [found, *found.beside]
    asked = [part for row in rows for part in row.asked]
    apart = [limit for limit in kept if not any(
        limit.source == part.source and limit.start < part.end and part.start < limit.end
        for part in asked)]
    first, *others = [row.model_copy(update={"scope": list(dict.fromkeys((*row.scope, *apart)))})
                      if row.settled and row.asked else row for row in rows]
    return first.model_copy(update={"beside": tuple(others)})


MAX_STATEMENT_SENTENCES: Final = 8
"""Sentences of a forget by statement's words the parse reads (a client sends a few at most)."""


def _sentences(context: ParseContext) -> tuple[int, ...]:
    """The sentences of a request text the parse reads: every one, up to
    `MAX_STATEMENT_SENTENCES`."""
    return tuple(range(min(len(context.sentences), MAX_STATEMENT_SENTENCES)))


def to_old_reading(parse: Parse, context: ParseContext) -> tuple[str, ...]:
    """A settled parse as the old reader's own result (`requested`): the statement it asks to
    forget, its asked words, or the sentence when the votes split on the words; nothing for a
    sentence that asks nothing. So the old planner plans from the parse's reading.

    Raises:
        privacy_epoch.Crossed: A privacy change touched the scope since the message was read.
    """
    if not context.current:
        raise privacy_epoch.Crossed
    if not parse.is_request:
        return ()
    words = " ".join(context.words(span) for span in parse.asked) if parse.asked \
        else context.words(parse.sentence)
    statement = _bounded(words)
    return (statement,) if statement else ()


_SMALLER_FIRST: Final[tuple[Kind, ...]] = (*KINDS[3:], KINDS[0], KINDS[2], _NAMES)
"""The kinds by how much they take. A name is a kind of its own: the store tells one."""
_WHOLE_KINDS: Final = frozenset((KINDS[0], KINDS[2]))
"""The kinds that ask for all of who or what the words name: ``entity`` and ``tie``."""
_DETAIL_KINDS: Final[frozenset[Kind]] = frozenset((_ATTRIBUTE, "value"))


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


def _agreed_list(
    texts: Mapping[str, str], target: str, votes: Sequence[Mapping[str, str] | None],
    *, expand: bool = False,
) -> tuple[_Place, Kind, tuple[_Place, ...]] | None:
    """A field or subject and its examples form one target.

    A subject needs agreement on the whole and two readings of the complete list.
    A personal field can stand on its own when every reader who names it agrees.
    """
    if unread(votes):
        return None
    nothing = [vote for vote in votes if vote is not None and vote.get(_REQUEST_KEY) == _YES
               and vote.get(_ASKED_KEY) == "[]" and vote.get(_SCOPE_KEY) == "[]"]
    if nothing and enough(len(votes) - len(nothing), len(votes)):
        votes = [vote for vote in votes if vote not in nothing]
    readings: list[tuple[list[_Place], list[_Place]]] = []
    personal = entity = True
    for vote in votes:
        if (vote is None or vote.get(_REQUEST_KEY) != _YES
                or vote.get("replacement") != "[]"):
            return None
        quotes = _places(vote[_ASKED_KEY])
        asked = [part for part in quotes if part[0] == target]
        if not asked:
            return None
        # A reference in another sentence must pass the same test in either role.
        scope = _places(vote[_SCOPE_KEY])
        scope.extend(part for part in quotes if part[0] != target)
        readings.append((asked, scope))
        personal &= vote.get(_ABOUT_KEY) == _USER
        entity &= vote.get(_KIND_KEY) == KINDS[0]
    text = texts[target]
    starts = {min(low for _, low, _ in asked) for asked, _ in readings}
    start = min(starts)
    clause = text[start:]
    field = listed_values(clause)
    listing = field or listed_values(clause, require_personal_label=False)
    if not listing or not listing.inclusive or ask_clause(clause) != clause:
        return None
    subject = entity and not nothing and (field is None or asks_everything(listing.label)
                                          or not any(scope for _, scope in readings))
    if not subject and (not personal or len(starts) != 1 or not (field or expand)):
        return None
    label_end = start + len(listing.label)
    end = len(text.rstrip(" .。"))
    place = (target, start, end)
    label = (target, start, label_end)
    prefix = text[start:max(starts)]
    named = whole_object(text[max(starts):label_end] if points_back(prefix) else listing.label)
    limits: set[_Place] = set()
    if subject:
        if not any(label in asked or place in asked for asked, _ in readings):
            return None
        # Readers can finish an enumeration before naming another subject.
        ends = Counter(high for asked, _ in readings
                       for (_, base, high), (_, low, stop) in pairwise(asked)
                       if label_end < high < low and (outer := list_bounds(text[base:stop]))
                       and outer.spans[-2][1] == high - base and outer.spans[-1][0] == low - base)
        for cut in sorted(ends):
            if not enough(ends[cut], len(readings)):
                continue
            earlier = listed_values(text[start:cut], require_personal_label=False)
            if earlier and earlier.inclusive:
                if any(key == target and high > cut for _, scope in readings
                       for key, _, high in scope):
                    return None
                listing = earlier
                place = target, start, cut
                break
    anchored = field is not None
    complete = 0
    requested = False
    for asked, scope in readings:
        anchored &= any(low == start and high >= label_end for _, low, high in asked)
        if subject:
            # The readers name one common subject, in more or fewer words.
            heads = [quote for quote in asked if quote[1] < label_end]
            if (len(heads) != 1 or heads[0][2] <= max(starts)
                    or not (_inside(heads[0], label) or heads[0][2] in (place[2], end))):
                return None
        for key, low, high in scope:
            if subject and (key, low, high) == place:
                continue
            # A reader can quote the subject itself as scope, or the
            # reference preceding it. A qualifier alone is a real limit.
            if subject and _inside((key, low, high), label):
                if not (token_contained(named, text[low:high])
                        or asks_everything(text[low:high], whole=True)
                        or low == start and high in starts and points_back(text[low:high])):
                    limits.add((key, low, high))
                continue
            if (subject and key != PREVIOUS and tuple(texts).index(key) > tuple(texts).index(target)
                    and _amount_scope(texts[key][low:high])):
                continue
            if key != target or low < label_end or high < end:
                return None
            if text[label_end:low].strip(" ,，"):
                quoted = listed_values(text[low:high])
                if quoted is None or quoted.values != listing.values:
                    return None
        examples = [text[max(low, label_end):min(high, place[2])]
                    for key, low, high in (*asked, *scope)
                    if key == target and high > label_end and low < place[2]]
        if all(any(token_contained(value, quote) for quote in examples)
               for value in listing.values):
            complete += 1
            requested |= not scope
    if subject:
        return (place, KINDS[0], tuple(sorted(limits))) if complete >= 2 and requested else None
    if not anchored and (not expand or complete < 2):
        return None
    return place, _ATTRIBUTE, ()


type _Place = tuple[str, int, int]
"""The offered text words stand in, and their characters there."""
type _Votes = Sequence[Mapping[str, str] | None]
"""The canonical reading of each vote asked (`read`); None for a vote without one."""
type _State = Literal["settled", "tied", "open"]
"""``settled``: a majority names a thing. ``tied``: half of the readers do and the others name
nothing at all. ``open``: half of them do. A fifth reader leaves neither of the last two."""


@dataclass(frozen=True)
class Target:
    """One thing a sentence asks to forget, counted over the readers who name it."""

    place: _Place
    state: _State
    kind: Kind | None
    split: bool
    """Its readers did not agree on ``kind``, which was chosen among theirs
    (``rules.chosen_kind``)."""
    about: About
    limits: tuple[_Place, ...]
    """What a reader says stays, or selects by, beside this target."""
    voices: tuple[tuple[str, tuple[_Place, ...], tuple[_Place, ...]], ...]
    """Of each reader who names it: the kind, and the words and the limits it quoted."""

    @property
    def kinds(self) -> tuple[str, ...]:
        """The kind each of its readers gave."""
        return tuple(kind for kind, _, _ in self.voices)


def _inside(part: _Place, whole: _Place) -> bool:
    return part[0] == whole[0] and whole[1] <= part[1] and part[2] <= whole[2]


def _overlap(one: _Place, other: _Place) -> bool:
    return one[0] == other[0] and one[1] < other[2] and other[1] < one[2]


def _places(quotes: str) -> list[_Place]:
    return [(source, start, end) for source, start, end in json.loads(quotes)]


def _runs_of(quotes: Sequence[_Place], texts: Mapping[str, str]) -> list[_Place]:
    """Quotes as runs of words: those that touch are one."""
    runs: list[_Place] = []
    for source, start, end in sorted(quotes):
        if runs and runs[-1][0] == source and not texts[source][runs[-1][2]:start].strip():
            runs[-1] = source, runs[-1][1], max(runs[-1][2], end)
        else:
            runs.append((source, start, end))
    return runs


def _things(quotes: Sequence[_Place], texts: Mapping[str, str]) -> list[_Place]:
    """One reader's quotes, each thing apart. A word between two runs, or the comma of a Chinese
    list, tells two things apart. All of them are one with only punctuation between them ("the
    old one, 4471")."""
    runs = _runs_of(quotes, texts)
    if len({source for source, _, _ in runs}) != 1 or any(
            char.isalnum() or char == "、" for (source, _, low), (_, high, _) in pairwise(runs)
            for char in texts[source][low:high]):
        return runs
    return [(runs[0][0], runs[0][1], runs[-1][2])]


def _counted_kind(kinds: Sequence[str], readers: int,
                  held: Callable[[], ReadHolding | None] | None,
                  alone: Callable[[], bool], limiting: Set[str]) -> tuple[Kind | None, bool]:
    """The kind most readers of a target gave, and whether they did not agree on it. None when
    they did not and no store can be asked what it holds under the words.

    Of two that as many gave, the smaller one: a detail before a thing. When they do not agree,
    words that are a stored name ask for their bearer when facts are told of it, and for the
    name when the name is all the store holds. Words no one bears are no name. With nobody to
    ask, a tie between a subject and a fact or attribute of it looks for the subject, unless
    the words are a stored claim: the votes on each memory still decide what goes. It looks
    for the detail where only readers of one quote a limit (``limiting``, their kinds): the
    others missed that something of the subject stays.
    """
    voted: list[Kind] = [kind for kind in _SMALLER_FIRST if kind in kinds]
    if not voted:
        return None, False
    most = max(voted, key=kinds.count)
    if len(voted) == 1 or enough(kinds.count(most), readers):
        return most, False
    if held is None:
        return None, False
    holding = held()
    if holding is not None and holding != _CLAIM:
        subject = (KINDS[0], KINDS[2])
        for kind in (*subject, _NAMES) if holding == "facts" else (_NAMES, *subject):
            if kind in voted:
                return kind, True
    subjects: list[Kind] = [kind for kind in voted if kind in _WHOLE_KINDS]
    details: list[Kind] = [kind for kind in voted if kind in (_ATTRIBUTE, KINDS[-1])]
    if holding is None and full(kinds) and alone() and 2 * sum(map(kinds.count, subjects)) == (
            2 * sum(map(kinds.count, details))) == len(kinds):
        if limiting and limiting <= set(details):
            return max(details, key=kinds.count), True
        if len(subjects) == len(details) == 1:
            return subjects[0], True
    voted = [kind for kind in voted if kind != _NAMES]
    return max(voted, key=kinds.count), True


def targets(votes: _Votes, texts: Mapping[str, str], target: str,
            holds: Holds | None = None, unattended: Callable[[], bool] | None = None, *,
            expand_fields: bool = False) -> tuple[Target, ...]:
    """What the readers of one sentence ask to forget, each thing counted by itself.

    A thing needs a majority of the readers who answered (`policy.enough`). A missing vote is no
    evidence, and a reader who quotes nothing names nothing and vetoes nothing. When a majority
    divides the words, each piece is a target, in the narrowest words that hold what half of the
    readers quote of it. Else the narrowest run one of them quoted that holds every quote of a
    majority is the target, unless it joins a thing that a majority names with one that fewer do.
    A wider quote speaks for every piece inside it. What less than half of the readers name is
    dropped.

    One reader is enough for a limit that stands apart in the sentence that asks. Words beside
    the asked ones or in another sentence need half of the readers where a person sees what was
    done, and one where nobody does. Words within the asked ones, which say which things are
    meant, need as many as a target. What as many readers ask for is no limit when it is a
    target, or when the thing is one another sentence says ("Keep none of it.").
    A limit between two targets holds both: where it stands does not say whose it is.

    Args:
        votes: The canonical reading of each vote.
        texts: The offered texts by id.
        target: The id of the sentence the votes were asked about.
        holds: What the store holds under words.
        unattended: Whether nobody is there to answer a question.
        expand_fields: Whether a field may be recognized without a personal label.

    Returns:
        The targets in the order of their places.
    """
    count = sum(vote is not None for vote in votes)
    if not enough(count, count):
        return ()
    heard = {at: vote for at, vote in enumerate(votes)
             if vote is not None and vote.get(_REQUEST_KEY) == _YES}
    asked = {at: _things(_places(vote[_ASKED_KEY]), texts) for at, vote in heard.items()}
    scopes = {at: _places(vote[_SCOPE_KEY]) for at, vote in heard.items()}
    # A reader who quotes only the limit of a thing names it by that, where another names it.
    speaks = {at: runs or scopes[at] for at, runs in asked.items()}
    quoted = sorted({run for runs in asked.values() for run in runs},
                    key=lambda run: (run[2] - run[1], run))
    listing = _agreed_list(texts, target, votes, expand=expand_fields)
    pieces: list[_Place] = []
    for run in quoted:
        if not any(_overlap(run, piece) for piece in pieces):
            pieces.append(run)

    def readers(piece: _Place) -> set[int]:
        """Who names a thing: words that only cross its edge name another one."""
        return {at for at, runs in speaks.items() if any(
            _inside(run, piece) or _inside(piece, run) for run in runs)}

    def holding(runs: Sequence[_Place], piece: _Place | None,
                many: Callable[[int, int], bool]) -> _Place | None:
        """The narrowest run that holds what so many readers quoted (of ``piece``, or at all)."""
        for run in runs:
            quotes = [[quote for quote in quoted_by if piece is None or _overlap(quote, piece)]
                      for quoted_by in speaks.values()]
            if many(sum(bool(parts) and all(_inside(part, run) for part in parts)
                        for parts in quotes), count):
                return run
        return None

    whole = listing[0] if listing else None
    if whole is None and not enough(sum(len(runs) > 1 for runs in asked.values()), count):
        whole = holding(quoted, None, enough)
        if whole is not None:
            joined = [piece for piece in pieces if _inside(piece, whole)]
            agreed = [enough(len(readers(piece)), count) for piece in joined]
            if len(_things(joined, texts)) > 1 and any(agreed) and not all(agreed):
                whole = None
    found = {} if whole is None else {whole: set(heard) if listing else readers(whole)}
    for piece in pieces:
        if listing and piece[0] != target or whole is not None and _overlap(piece, whole):
            continue
        own = [run for run in quoted if _overlap(run, piece)
               and sum(_overlap(run, other) for other in pieces) == 1]
        found[holding(own, piece, half) or own[-1]] = readers(piece)
    silent = {at for at, runs in speaks.items() if not runs}

    def state(place: _Place, who: set[int]) -> _State | None:
        if enough(len(who), count):
            return "settled"
        if not half(len(who), count):
            return None
        # Who names nothing here cannot leave the previous message to the others.
        return "tied" if len(who) == len(silent) == count - len(silent) and (
            place[0] != PREVIOUS) else "open"

    kept: dict[_Place, _State] = {
        place: named for place, who in sorted(found.items()) if (named := state(place, who))}

    def limited(place: _Place, limit: _Place) -> bool:
        """Whether a limit is one of this target's."""
        said = sum(any(_overlap(quote, limit) for quote in quotes) for quotes in scopes.values())
        if any(_inside(other, limit) and len(found[other]) >= said for other in kept) or (
                place[0] != target and len(found.get(limit, ())) >= said):
            return False
        if any(_inside(limit, other) for other in kept):
            return _inside(limit, place) and enough(said, count)
        if (place[0] == limit[0] == target and place[2] <= limit[1] and len(kept) == 1
                and all(vote[_KIND_KEY] == KINDS[0] for vote in heard.values())
                and _appended_amount(texts[target][place[1]:], place[2] - place[1])):
            return False
        beside = limit[0] != target or any(
            other[0] == target and len(_runs_of((other, limit), texts)) == 1
            for other in kept if other == place or kept[other] != "open")
        return not beside or half(said, count) or unattended is not None and unattended()

    def voice(at: int, place: _Place, limits: Sequence[_Place]) -> tuple[
            str, tuple[_Place, ...], tuple[_Place, ...]]:
        """What one reader says of a target: its own quotes when that is all the sentence asks
        for, else those of this target, and of a quote that names another too only its part."""
        kind = heard[at][_KIND_KEY]
        if listing and place == whole:
            return kind, (place,), listing[2]
        if len(kept) == 1:
            return kind, tuple(_places(heard[at][_ASKED_KEY])), tuple(scopes[at])
        words = tuple(place if any(_overlap(run, other) for other in kept if other != place)
                      else run for run in asked[at] if _overlap(run, place))
        return kind, words, tuple(limit for limit in scopes[at] if limit in limits)

    result: list[Target] = []
    for place, named in kept.items():
        # Who read a request and quotes nothing of it speaks for the only thing it asks.
        who = sorted(found[place] | silent if len(kept) == 1 else found[place])
        limits = sorted({limit for quotes in scopes.values() for limit in quotes
                         if (not listing or place != whole or limit[0] != target)
                         and limited(place, limit)})
        if listing and place == whole:
            limits.extend(listing[2])
        words = texts[place[0]][place[1]:place[2]]
        kinds = [heard[at][_KIND_KEY] for at in who]
        kind, split = (listing[1], False) if listing and place == whole else _counted_kind(
            kinds, count, None if holds is None else functools.partial(holds, words),
            lambda: len(kept) == 1 and unattended is not None and unattended(),
            {heard[at][_KIND_KEY] for at in who if any(limit in limits for limit in scopes[at])})
        about = Counter(heard[at][_ABOUT_KEY] for at in who).most_common(1)[0]
        result.append(Target(
            place=place, state=named, kind=kind, split=split and chosen_kind(kind, kinds),
            about=next((choice for choice in get_args(About) if choice == about[0]
                        and (enough(about[1], count) or about[1] == len(who))), _UNCLEAR),
            limits=tuple(limit for limit in limits if not any(
                limit != other and _inside(limit, other) for other in limits)),
            voices=tuple(voice(at, place, limits) for at in who)))
    return tuple(result)


def left_open(votes: Sequence[Mapping[str, str]], inputs: Inputs) -> bool:
    """Whether the readers of a sentence leave open if it asks for something, which thing it
    asks for or what kind of thing that is, and one more who says what one of them said would
    settle it. A field that decides nothing, or where a quote ends, is not asked about."""
    texts, target = _quoted(inputs), inputs.texts[TARGET]

    def unsettled(given: Sequence[Mapping[str, str]]) -> bool:
        said = [vote[_REQUEST_KEY] for vote in given]
        if not enough(said.count(_YES), len(said)):
            return not enough(said.count(_NO), len(said))
        named = targets(given, texts, target)
        return not named or any(
            thing.state != "settled" or thing.kind is None for thing in named)

    return unsettled(votes) and any(not unsettled([*votes, vote]) for vote in votes)


PARSE_SPEC: Final = Spec(
    decision="forget_parse", prompt_version=PARSE_PROMPT_VERSION, prompt=PARSE_PROMPT,
    prompt_digest=PARSE_PROMPT_DIGEST, schema_id=PARSE_SCHEMA_ID, reply=ParseReplyV1,
    render=_render_vote, read=_read_vote, unsure=UNSURE, open=left_open, per_candidate=False,
    whole_keys=READING_KEYS, max_tokens=PARSE_MAX_TOKENS, timeout_ms=PARSE_TIMEOUT_MS)
"""The parse as a typed decision: every reading key settled on its own by the decide policy, and
the last reader asked for what the sentence asks (`left_open`)."""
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
    votes: MemoryBook | None = None,
    on_record: Callable[[DecisionRecordV1], None] | None = None,
    expand_fields: bool = False,
) -> ParseDecider:
    """The parse decider over the typed-call envelope: a parse made again reads the votes it
    was given before back from ``votes`` and never asks them again; every decision's record
    goes to ``on_record``."""
    given = MemoryBook() if votes is None else votes
    asked_before = Counter[str]()

    def decide(texts: Mapping[str, str], target: str, *, question: bool = False) -> Reading:
        inputs = Inputs(texts={**texts, TARGET: target})
        spec = QUESTION_SPEC if question else BESIDE_SPEC if texts.get(PREVIOUS) else PARSE_SPEC
        # A second reading of the same words has votes of its own.
        shown = input_digest(spec, inputs, bind)
        asked_before[shown] += 1
        with keeping(given, f"{operation}:{asked_before[shown]}"):
            decision = call_kept(spec, inputs, send=send, bind=bind, operation=operation,
                                 store_version=store_version)
        if on_record is not None:
            on_record(decision.record)
        requests = [vote.readings for vote in decision.record.votes
                    if vote.readings is not None and vote.readings.get(_REQUEST_KEY) == _YES]

        def readings(key: str) -> tuple[str, ...]:
            return tuple(request[key] for request in requests if key in request)

        asked = readings(_ASKED_KEY)
        counted = whole_ballot([vote.readings for vote in decision.record.votes])
        denials = [vote.get(_NONE_REASON_KEY) for vote in counted
                   if vote is not None and vote.get(_REQUEST_KEY) == _NO]
        # Preserve agreement on the quoted object without promoting it to
        # a request. Missing replies alone are not evidence of a dispute.
        referent = None
        scopes = readings(_SCOPE_KEY)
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
                       unanimous=len(requests) == len(counted),
                       asked=asked, scopes=scopes, replacements=readings(_REPLACEMENT_KEY),
                       prefix=_agreed_prefix(texts[target], target, counted),
                       suffix=_agreed_suffix(target, counted),
                       denied=any(vote is not None and vote.get(_REQUEST_KEY) == _NO
                                  for vote in counted),
                       called=any(vote is not None and vote.get(_REQUEST_KEY) != _NO
                                  for vote in counted),
                       denials=tuple(denials),
                       question=any(vote.readings is not None
                                    and vote.readings.get(_NONE_REASON_KEY) == _QUESTION
                                    for vote in decision.record.votes),
                       targets=functools.partial(targets, counted, texts, target,
                                                 expand_fields=expand_fields))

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


def _check_intent(context: ParseContext, parses: list[Parse], send: Send, bind: Bind,
                  votes: MemoryBook) -> None:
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
        with keeping(votes, context.binding):
            decision = call_kept(INTENT_SPEC, inputs, send=send, bind=bind,
                                 operation=context.binding, store_version=0)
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
        # A veto still deserves an answer for a direct, limited command.
        proposal = parses[pos]
        limited = (not uncertain and len(context.sentences) == 1 and proposal.asked
                   and proposal.scope and command_objects(context.text))
        parses[pos] = Parse(
            sentence=parses[pos].sentence, is_request=uncertain, kind=None, about=None, asked=[],
            pending_start=parses[pos].pending_start if uncertain else None,
            pending_end=parses[pos].pending_end if uncertain else None,
            scope=[], replacement=None, none_reason=None,
            confidence=doubt if uncertain else _AGREED, decision_id=decision_id,
            unmet=_COMMAND if limited else None)


def _screen_windows(sentences: Sequence[str]) -> Iterator[tuple[int, int, str]]:
    """Each sentence's windows with their numbers: every original prefix first, then
    overlapping windows over uncovered text."""
    shown: list[list[str]] = []
    for text in sentences:
        ends = [MAX_SCREEN_CHARS]
        while ends[-1] < len(text):
            ends.append(min(ends[-1] + MAX_SCREEN_CHARS // 2, len(text)))
        shown.append(clips(text, [(end - MAX_SCREEN_CHARS, end) for end in ends]))
    for index, windows in enumerate(shown):
        yield index, 0, windows[0]
    for index, windows in enumerate(shown):
        for number, window in enumerate(windows[1:], 1):
            yield index, number, window


type _Screened = dict[int, str | None]
"""What the screen answered of one sentence, by window: the ID of the decision that passed over
the window, or None where it was picked."""


def _screen(sentences: Sequence[str], answered: Sequence[_Screened], *, send: Send, bind: Bind,
            operation: str, previous: str,
            ) -> tuple[frozenset[int], dict[int, str], frozenset[int]]:
    """Picked sentence indexes, the decision ID of every sentence passed over, and the indexes
    picked only for want of an answer. Only windows ``answered`` has no answer for are sent,
    whatever sentences they were first sent with; it takes the answers given now."""
    missing: set[int] = set()
    unread = [window for window in _screen_windows(sentences)
              if window[1] not in answered[window[0]]]
    for part in batched(unread, MAX_SCREENED):
        texts = {_screen_id(slot): text for slot, (_, _, text) in enumerate(part)}
        texts[PREVIOUS] = clip(previous, end=MAX_SCREEN_CHARS)
        decision = call(SCREEN_SPEC, Inputs(texts=texts), send=send, bind=bind,
                        operation=operation, store_version=0)
        outcome = decision.outcomes[SCREEN_KEY]
        if outcome.value is None:
            missing.update(index for index, _, _ in part)
            continue
        selected = set(json.loads(outcome.value))
        for slot, (index, number, _) in enumerate(part):
            answered[index][number] = (
                None if _screen_id(slot) in selected else decision.decision_id)
    picked = {index for index, windows in enumerate(answered) if None in windows.values()}
    read = frozenset(picked | missing)
    passed = {index: last for index, windows in enumerate(answered)
              if index not in read and (last := windows[max(windows)]) is not None}
    return read, passed, frozenset(missing - picked)


class ParseStore(Protocol):
    """What the parse reads of the forget hooks' store: its keyed digest and its judge sender."""

    def bind_content(self, purpose: str, value: object) -> str: ...

    @property
    def judge_send(self) -> Callable[[Any], Any | None] | None: ...


_USER: Final[About] = "user"


READ_TRIES: Final = 3
"""Times a message is read while privacy changes of its own scope cross the reading."""


def _read_again[**P, R](read: Callable[P, R], tries: int = READ_TRIES) -> Callable[P, R]:
    """A reading a privacy change of its scope crossed is made again of what is stored then: it
    never passes for a message that asks nothing.

    Raises:
        QuoteMemError: ``delivery_busy`` when every try was crossed.
    """

    @functools.wraps(read)
    def again(*args: P.args, **kwargs: P.kwargs) -> R:
        for _ in range(tries):
            with contextlib.suppress(privacy_epoch.Crossed):
                return read(*args, **kwargs)
        raise QuoteMemError("delivery_busy", "Forgets kept crossing the reading of a message")

    return again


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
        context = _read_context(store.bind_content, scope_id, text, previous or "", held,
                                "statement", None, 0, privacy_epoch.current())
        with _read_lock:
            _drop_stale_reads()
            kept = _read.get(context.binding)
            return None if kept is None else kept[1]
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


@_read_again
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


def _or_old[**P, R](
    hook: Callable[P, R | None], tries: int = READ_TRIES,
) -> Callable[P, R | None]:
    """A hook that never breaks its site: a failure is logged by its type and gives None, the
    old reading (the safe side). Two failures say nothing about the message: a disk that
    refuses stops the whole operation, so its fault is raised, the caller is told of it and
    tries again; a reading that a privacy change crossed is made again (`_read_again`), up to
    ``tries`` times."""

    @functools.wraps(hook)
    def safe(*args: P.args, **kwargs: P.kwargs) -> R | None:
        try:
            return hook(*args, **kwargs)
        except Exception as error:
            if isinstance(error, privacy_epoch.Crossed) or storage_fault(error) is not None:
                raise
            service_log.fault(service_log.Place.FORGET, error, file=Parse)
            return None

    return _read_again(safe, tries)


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


_READ_KEPT: Final = 1024
READ_TTL_MS: Final = 10 * 60 * 1000
"""How long a reading not bound to a turn answers: the same words may be said again. One bound to
its turn answers for the turn's Add, however late a client sends it."""
OUTAGE_MS: Final = 10 * 60 * 1000
"""How long a message the provider gave no answer about is read again when its Add comes again."""
READ_WAIT_S: Final = 120.0

type _MessageRead = tuple[ParseContext, tuple[Parse, ...]]


class _AddSlot(NamedTuple):
    """Which reading an Add's message was admitted with: its key in `_read`, None after two."""

    at: int
    scope_id: str
    epoch: int
    key: str | None
    offsets: MessageOffsets | None


class _VotesGiven(NamedTuple):
    """What is answered of a message, read in its scope at a privacy epoch: by the screen, for
    each of its sentences, and by the votes on them."""

    scope_id: str
    epoch: int
    screened: Sequence[_Screened]
    book: MemoryBook


def _pending_binding(binding: str, bind: Bind) -> ContentBindingDigest:
    return ContentBindingDigest(bind("forget-screen-answers", [
        binding, SCREEN_PROMPT_DIGEST, SCREEN_SCHEMA_ID, MAX_SCREEN_CHARS]))


_PENDING_SPECS: Final[dict[PendingPrompt, Spec]] = {
    "parse": PARSE_SPEC, "beside": BESIDE_SPEC, "question": QUESTION_SPEC, "intent": INTENT_SPEC,
}


def _saved_reading(values: Mapping[str, str]) -> PendingParseV1 | PendingIntentV1:
    """Store only closed answers and coordinates of validated votes."""
    if SCREEN_KEY in values:
        asks, unsure = json.loads(values[SCREEN_KEY])
        return PendingIntentV1(asks=[int(key[1:]) for key in asks],
                               unsure=[int(key[1:]) for key in unsure])

    def places(key: str) -> list[PendingPositionV1]:
        return [PendingPositionV1(sentence=0 if source == PREVIOUS else int(source[1:]),
                                  start=start, end=end)
                for source, start, end in json.loads(values[key])]

    return PendingParseV1.model_validate({
        **values, "asked": places("asked"), "scope": places("scope"),
        "replacement": None if values["replacement"] == "null" else places("replacement")})


def _saved_answers(book: MemoryBook) -> list[PendingAnswerV1]:
    answers: list[PendingAnswerV1] = []
    prompts: dict[str, PendingPrompt] = {
        spec.prompt_digest: name for name, spec in _PENDING_SPECS.items()}
    for operation, records in book.answers().items():
        for record in records:
            votes = [PendingVoteV1(
                vote=vote.vote, reply_digest=ContentBindingDigest(vote.reply_digest),
                retried=vote.retried, reading=_saved_reading(vote.readings))
                for vote in record.votes if vote.readings is not None and vote.reply_digest]
            if votes:
                occurrence = int(operation.rsplit(":", 1)[1]) if ":" in operation else 0
                answers.append(PendingAnswerV1(
                    occurrence=occurrence, prompt=prompts[record.prompt_digest],
                    input_digest=ContentBindingDigest(record.input_digest),
                    decision_id=ContentBindingDigest(record.decision_id),
                    created_ms=record.created_ms, votes=votes))
    return answers


def _vote_readings(reading: PendingParseV1 | PendingIntentV1) -> dict[str, str]:
    if isinstance(reading, PendingIntentV1):
        return {SCREEN_KEY: json.dumps([[f"s{n}" for n in numbers]
                                        for numbers in (reading.asks, reading.unsure)])}

    def places(items: list[PendingPositionV1] | None) -> str:
        return json.dumps(None if items is None else [
            (f"s{p.sentence}" if p.sentence else PREVIOUS, p.start, p.end) for p in items])

    return {"request": reading.request, "kind": reading.kind, "about": reading.about,
            "none_reason": reading.none_reason, "asked": places(reading.asked),
            "scope": places(reading.scope), "replacement": places(reading.replacement)}


def _resume_votes(context: ParseContext, saved: PendingReadingV1 | None) -> _VotesGiven:
    votes = _VotesGiven(context.scope_id, context.epoch, [{} for _ in context.sentences],
                        MemoryBook())
    if saved is not None:
        for one in saved.screened:
            if one.sentence < len(votes.screened):
                votes.screened[one.sentence][one.window] = one.passed
        for answer in saved.answers:
            spec = _PENDING_SPECS[answer.prompt]
            digest = answer.input_digest
            # Neither parse nor intent shuffles candidates. The input digest includes the
            # prompt and schema, so an earlier version cannot supply votes for a new one.
            given = [VoteV1(vote=v.vote,
                            order_seed=make_ballot(spec, Inputs(), digest, v.vote).seed,
                            reply_digest=v.reply_digest, retried=v.retried,
                            readings=_vote_readings(v.reading)) for v in answer.votes]
            operation = context.binding
            if answer.occurrence:
                operation += f":{answer.occurrence}"
            votes.book.keep_decision(operation, DecisionRecordV1(
                decision_id=answer.decision_id, decision=spec.decision, operation=context.binding,
                prompt_version=spec.prompt_version, prompt_digest=spec.prompt_digest,
                schema_id=spec.schema_id, store_version=0, input_digest=digest,
                votes=given, created_ms=answer.created_ms))
    return votes


_read: OrderedDict[str, tuple[int, _MessageRead]] = OrderedDict()
_votes: OrderedDict[str, _VotesGiven] = OrderedDict()
"""What is answered of each message the provider has not wholly read yet, by its binding."""
_read_lock = threading.Lock()
_reading: dict[str, tuple[ParseContext, Future[_MessageRead]]] = {}
_add_slots: OrderedDict[str, _AddSlot] = OrderedDict()
_read_epoch = privacy_epoch.current()


def _drop_stale_reads() -> None:
    """Detach the reads and slots that are too old (`READ_TTL_MS`), and the reads, their slots
    and the votes given, of every scope a privacy change touched since. The caller holds the
    read lock."""
    global _read_epoch
    cutoff = _now_ms() - READ_TTL_MS
    for key in [key for key, (at, (context, _)) in _read.items()
                if at < cutoff and context.identity is None]:
        del _read[key]
    for key in [key for key, slot in _add_slots.items() if slot.at < cutoff]:
        del _add_slots[key]
    epoch = privacy_epoch.current()
    if epoch == _read_epoch:
        return
    for key in [key for key, (_, reading) in _read.items() if not reading[0].current]:
        del _read[key]
    for key in [key for key, (context, _) in _reading.items() if not context.current]:
        del _reading[key]
    for key in [key for key, slot in _add_slots.items()
                if privacy_epoch.moved(slot.epoch, slot.scope_id)]:
        del _add_slots[key]
    for key in [key for key, given in _votes.items()
                if privacy_epoch.moved(given.epoch, given.scope_id)]:
        del _votes[key]
    _read_epoch = epoch


def _clear_parse_caches() -> None:
    with _read_lock:
        _drop_stale_reads()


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
    saved: Sequence[PendingReadingV1 | None] = (),
) -> list[_MessageRead]:
    """Read each source once for the given workspace, identity and exact input context.

    Turn mode batches the screen, then parses the picked sentences. Statement mode reads
    directly. An explicit missing identity uses a fresh operation. Without identities each
    source is bound to its slot in ``sources`` (an Add's message), else to its position.
    A ``held`` lookup runs only for the sources whose sentences the screen picked.
    A source the provider gave no whole reading of is read again by the next call, which asks
    only what was not answered (`_votes`).

    Raises:
        privacy_epoch.Crossed: A privacy change touched the scope while the read was in progress.
    """
    epoch = privacy_epoch.current()

    def moved() -> bool:
        return privacy_epoch.moved(epoch, scope_id)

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
    resume = {i: answer for i, answer in enumerate(saved) if answer is not None
              and answer.binding == _pending_binding(contexts[i].binding, bind)}
    reads: list[Future[_MessageRead]] = []
    fresh: list[int] = []
    votes: dict[int, _VotesGiven] = {}
    with _read_lock:
        _drop_stale_reads()
        if moved():
            raise privacy_epoch.Crossed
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
                if context.binding not in _votes:
                    _votes[context.binding] = _resume_votes(context, resume.get(position))
                votes[position] = _votes[context.binding]
                _votes.move_to_end(context.binding)
            reads.append(pending[1])
        while len(_votes) > _READ_KEPT:
            _votes.popitem(last=False)

    def send_current(request: SendRequest) -> SendReply | None:
        return None if moved() else send(request)

    try:
        found = _read_fresh(contexts, fresh, votes, send=send_current, bind=bind, mode=mode,
                            held=held if callable(held) else None, holds=holds, current=current,
                            quoted=quoted, unattended=unattended)
    except BaseException as error:
        with _read_lock:
            _drop_stale_reads()
            if not moved():
                for position in fresh:
                    del _reading[contexts[position].binding]
        for position in fresh:
            reads[position].set_exception(error)
        raise
    with _read_lock:
        _drop_stale_reads()
        if not moved():
            for position, reading in zip(fresh, found, strict=True):
                key = contexts[position].binding
                if not _unanswered(reading[1]):
                    _read[key] = (_now_ms(), reading)
                    _votes.pop(key, None)
                del _reading[key]
            while len(_read) > _READ_KEPT:
                _read.popitem(last=False)
    # Only callers already holding these futures can see the detached results.
    for position, reading in zip(fresh, found, strict=True):
        reads[position].set_result(reading)
    results = [reading.result(timeout=READ_WAIT_S) for reading in reads]
    if moved():
        raise privacy_epoch.Crossed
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
    for vote in whole_ballot([ballot.readings for ballot in record.votes]):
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
                 whole=kind == KINDS[0], part_only=kind == _ATTRIBUTE)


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
    for vote in whole_ballot([ballot.readings for ballot in record.votes]):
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
                 whole=False, part_only=True)


def _read_fresh(contexts: Sequence[ParseContext], fresh: Sequence[int],
                votes: Mapping[int, _VotesGiven], *, send: Send, bind: Bind, mode: ReadMode,
                held: _Held | None, holds: Holds | None, current: _Current | None,
                quoted: _Attested | None, unattended: Callable[[], bool] | None = None,
                ) -> list[_MessageRead]:
    """Batch the new sources' screen and parse the selected sentences in parallel. Each source
    keeps what is answered of it in ``votes``."""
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
            [votes[position].screened[index] for position, index in flat],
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

    def read_one(position: int, index: int) -> Parse:
        context = contexts[position]
        records: list[DecisionRecordV1] = []
        decide = decider(send=send, bind=bind, operation=context.binding,
                         store_version=0, votes=votes[position].book, on_record=records.append,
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
            futures = [pool.submit(contextvars.copy_context().run, read_one, position, index)
                       for position, index in jobs]
            for (position, _), future in zip(jobs, futures, strict=True):
                found[position].append(future.result())
            if turn:
                checks = [pool.submit(contextvars.copy_context().run, _check_intent,
                                      contexts[position], found[position], send, bind,
                                      votes[position].book)
                          for position in fresh if found[position]]
                for check in checks:
                    check.result()
    if turn and current is not None:
        for position in fresh:
            _check_object(contexts[position], found[position], current)
            _missed_list(contexts[position], found[position], current)
    each = _requests_of if turn else _one_request_of
    rows = {position: [row for sentence in found[position]
                       for row in each(contexts[position], sentence, quoted)]
            for position in fresh}
    if quoted is not None:
        rows = {position: [_known_value(contexts[position], row, quoted) for row in found_rows]
                for position, found_rows in rows.items()}
    return [(contexts[position], tuple(
        _each_once(contexts[position], rows[position]) if turn else rows[position]))
        for position in fresh]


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


def _requests_of(context: ParseContext, found: Parse, current: _Attested | None) -> list[Parse]:
    """What one sentence asks, each thing by itself, with a stored name kept whole where it
    runs across the break between two of them.

    Resolve the boundary before the reading is recorded. A later receipt must
    use the same boundaries even after the memory supplying the name is gone.
    """
    rows: list[Parse] = []
    for row in (found.model_copy(update={"beside": ()}), *found.beside):
        if rows and _bare(rows[-1]) and _bare(row) and rows[-1].kind == row.kind:
            (left,), (right,) = rows[-1].asked, row.asked
            joined = context.text[left.start:right.end]
            across = functools.partial(_crosses, joined, context.text[left.start:right.start],
                                       context.text[left.end:right.end])
            if any(map(across, context.held)) or (current and current((joined,), across)):
                rows[-1] = rows[-1].model_copy(update={
                    "asked": [left.model_copy(update={"end": right.end})], "variants": ()})
                continue
        rows.append(row.model_copy(update={"later": True}) if rows and row.settled else row)
    return rows


def _known_value(context: ParseContext, row: Parse, stored: _Attested) -> Parse:
    """A request whose "new value" the store already held says which value it asks for.

    "Forget my locker code, it is 4471." gives no new code where an earlier memory says that
    the code is 4471. As a replacement, the value would be kept from the forget and stored
    again beside it. It is one more name of what is asked, and nothing is told besides.
    """
    if row.kind != VALUE or len(row.asked) != 1 or row.asked[0].source == PREVIOUS:
        return row
    target, = row.asked
    told = row.replacement
    if told is None:
        # A reader may have left the assignment in the request itself.
        sentence = row.sentence
        if row.scope or not sentence.start <= target.start < target.end < sentence.end:
            return row
        text = context.words(sentence)
        pieces = clause_pieces(text)
        if len(pieces) != 2 or pieces[0][1] != len(text[:target.end - sentence.start].encode()):
            return row
        start = sentence.start + len(text.encode()[:pieces[1][0]].decode())
        told = sentence.model_copy(update={"start": start})
    if told.source == PREVIOUS:
        return row
    field, said = context.words(target), context.words(told)
    values: list[tuple[int, int]] = []

    def gives(text: str) -> bool:
        if value := given_value(text, field, said):
            values.append(value)
        return bool(value)

    if not stored((), gives):
        return row
    start, end = values[-1]
    if row.replacement is None and not assignment_link(said[:start], ""):
        return row
    value = told.model_copy(update={"start": told.start + start, "end": told.start + end})
    return row.model_copy(update={"replacement": None, "asked": sorted(
        (*row.asked, value), key=lambda part: part.start)})


def _one_request_of(
    context: ParseContext, found: Parse, current: _Attested | None,
) -> list[Parse]:
    """What one sentence of a forget by statement asks. The statement is one plan, so its
    things are one request, of the smallest kind among them."""
    rows = _requests_of(context, found, current)
    asks = [row for row in rows if row.settled]
    if len(asks) < 2:
        return rows
    kind = next((kind for kind in _SMALLER_FIRST if any(row.kind == kind for row in asks)), None)
    about = {row.about for row in asks}
    return [asks[0].model_copy(update={
        "kind": kind, "about": about.pop() if len(about) == 1 else _UNCLEAR,
        "asked": [part for row in asks for part in row.asked],
        "scope": list(dict.fromkeys(limit for row in asks for limit in row.scope)),
        "whole": kind in _WHOLE_KINDS, "split": any(row.split for row in asks), "variants": (),
        "mostly_whole": all(row.mostly_whole for row in asks),
        "projection_ready": all(row.projection_ready for row in asks)}),
        *(row for row in rows if not row.settled)]


def _each_once(context: ParseContext, rows: Sequence[Parse]) -> list[Parse]:
    """The requests of a message, each thing once.

    A request for the same words with the same kind, limits and selection says which one it
    repeats. So does a sentence without a thing of its own ("Forget all of it, please.") that
    points at one request. A sentence whose readers settle no thing it asks for is left out where
    one of them points at what is asked for already and nobody names another thing ("Keep none of
    it."): it is unsettled, or no request though a reader calls it one, or a request for nothing
    a majority names.
    """
    def said(parts: Sequence[Span]) -> tuple[tuple[str, ...], ...]:
        return tuple(tuple(token_seq(context.words(part))) for part in parts)

    def same(row: Parse) -> object:
        return row.kind, row.whole, row.part_only, said(row.asked), sorted(said(row.scope))

    def back(part: Span) -> bool:
        return points_back(context.words(part))

    def names_another(later: str) -> bool:
        another = direct_object(later)
        return bool((another and not _amount_of_it(another))
                    or listed_values(later, require_personal_label=False)
                    or len(clauses(later, min_terms=1)) > 1)

    def subject_only(item: Parse) -> bool:
        return (item.kind == KINDS[0] and item.projection_ready and not item.replacement
                and not item.split and not item.part_only and len(item.asked) == 1
                and item.asked[0].source != PREVIOUS)

    def same_start(part: Span, subject: Span) -> bool:
        low, high = sorted((part.start, subject.start))
        return low == high or speech_reference(context.text[low:high].strip())

    def within(part: Span, subject: Span, end: int) -> bool:
        return (part.source == subject.source and subject.start <= part.end <= end
                and (subject.start <= part.start or same_start(part, subject)))

    def refers(part: Span, subject: Span, later: Span) -> bool:
        """A word in the original subject or its quantity in the later request."""
        return within(part, subject, subject.end) or (
            part.source == later.source and later.start <= part.start < part.end <= later.end
            and _amount_scope(context.words(part)))

    def included(ask: Parse, row: Parse) -> bool:
        """A later reading repeats the subject or its complete enumeration."""
        if not subject_only(ask) or not subject_only(row):
            return False
        original, again = ask.asked[0], row.asked[0]
        if again.start >= row.sentence.start:
            return (not ask.scope and not row.scope and len(asks) == 1
                    and _amount_of_it(context.words(again)))
        later = context.words(row.sentence)
        if names_another(later):
            return False
        clause = context.text[original.start:ask.sentence.end].rstrip(" .。")
        if (not ask.scope and not row.scope and len(asks) == 1
                and original.end <= again.start and again.end == original.start + len(clause)
                and _amount_of_it(context.words(again)) and _appended_amount(
                    clause, original.end - original.start)):
            return True
        listing = listed_values(clause, require_personal_label=False)
        end = stop = original.end
        if listing and listing.inclusive:
            end = original.start + len(listing.label)
            if original.end == end and ask_clause(clause) == clause:
                stop = original.start + len(clause)
            if any(limit.source != original.source or not (
                    row.sentence.start <= limit.start < limit.end <= row.sentence.end
                    and _amount_scope(context.words(limit))
                    or end <= limit.start < limit.end == stop and all(
                        token_contained(value, context.words(limit)) for value in listing.values))
                   for limit in ask.scope):
                return False
        elif ask.scope:
            return False
        if not within(again, original, stop):
            return False

        if not all(refers(limit, original, row.sentence) for limit in row.scope):
            return False
        if (listing and listing.inclusive and again.end in (end, stop)
                and same_start(again, original)):
            return True
        # The same sentence can quote the head and its examples separately.
        # A name inside a description can be a different subject by itself.
        parts: list[Span] = []
        peers = [peer for peer in rows if peer.sentence == row.sentence]
        for peer in peers:
            if not subject_only(peer) or not all(
                    refers(limit, original, row.sentence) for limit in peer.scope):
                return False
            part, = peer.asked
            if within(part, original, stop):
                parts.append(part)
            elif not refers(part, original, row.sentence):
                return False
        if not parts or parts[-1].end != stop:
            return False
        head, *examples = parts
        if listing and listing.inclusive:
            return (context.text[original.start:head.end].casefold() == listing.label
                    and all(any(token_contained(value, context.words(part)) for part in examples)
                            for value in listing.values))
        # Individual majorities cannot establish a joint reference. A later
        # sentence that names or counts the targets has its own selection.
        if listing or len(asks) != 1 or len(examples) < 2:
            return False
        if (any(content_terms(context.words(part)) & content_terms(later) for part in parts)
                or any(choice_number(word) == len(parts) for word in token_seq(later))):
            return False
        if any(len(token_seq(context.text[a.end:b.start])) > 1 for a, b in pairwise(parts)):
            return False
        return peers[0].references == tuple(parts) or any(
            words == tuple(parts) and not limits for words, limits in ask.variants)

    def meant(part: Span, ask: Parse) -> bool:
        words = context.words(part)
        return any(said([part]) == said([own]) or part.source == own.source
                   and part.start < own.end and own.start < part.end and (
                       part.start <= own.start and own.end <= part.end
                       or content_terms(words) == content_terms(context.words(own)))
                   for own in ask.asked)

    def new_thing(part: Span, row: Parse) -> bool:
        """Whether the words name something else than what is asked for: no fewer words of it,
        and no amount of what the words point at ("none of it", "刚才说的一点")."""
        words, before = context.words(part), context.text[row.sentence.start:part.start]
        return not (
            points_back(words.split()[-1]) or before[-1:].isalnum() and points_back(before)
            or content_terms(words) <= {term for ask in asks for own in ask.asked
                                        for term in content_terms(context.words(own))})

    asks: list[Parse] = []
    kept: list[Parse] = []
    for row in rows:
        if row.settled and row.is_request and row.asked and row.replacement is None:
            own = [part for part in row.asked if part.source == row.sentence.source
                   and row.sentence.start < part.end and part.start < row.sentence.end]
            points = all(back(part) for part in (*own, *row.scope))
            first = next((ask for ask in asks if same(ask) == same(row)), None) or next(
                (ask for ask in reversed(asks) if ask.sentence != row.sentence and (
                    included(ask, row) or points and all(
                        back(part) or meant(part, ask) for part in row.asked))), None)
            if first is not None:
                at = next(i for i, other in enumerate(kept) if other is first)
                if (row.scope or first.scope) and first.sentence != row.sentence and included(
                        first, row):
                    # A qualifier in the original subject stays in its quoted
                    # words. A later reader can confirm the complete examples
                    # another reader called a limit, never a subset of them.
                    row = row.model_copy(update={"scope": [
                        part for part in row.scope if part.start >= row.sentence.start]})
                    end = row.asked[0].end
                    if first.scope and end >= first.asked[0].end and all(
                            limit.start >= row.sentence.start or limit.end <= end
                            for limit in first.scope):
                        whole = first.asked[0].model_copy(update={"end": end})
                        kept[at] = first.model_copy(update={
                            "scope": [], "variants": (), "asked": [whole]})
                        asks[asks.index(first)] = kept[at]
                row = row.model_copy(update={"repeats": at})
        if row.settled and row.is_request and row.asked and row.repeats is None:
            asks.append(row)
        kept.append(row)

    def nothing_new(row: Parse) -> bool:
        before = any(ask.sentence.start < row.sentence.start for ask in asks)
        names = Counter[Span]()
        named = [part for words, _ in row.variants for part in words]
        for words, limits in row.variants:
            # What another reader asks for is no limit.
            if not words or any(part not in named and not back(part) and not any(
                    meant(part, ask) for ask in asks) for part in limits):
                return False
            names.update(words)
        pointed = [part for part in names if before and back(part)
                   or any(meant(part, ask) for ask in asks)]
        return bool(pointed) and all(part in pointed or count == 1 and not new_thing(part, row)
                                     for part, count in names.items())

    left = [row.settled and row.unmet is None and (not row.is_request or bool(row.asked))
            or _unanswered((row,)) or not nothing_new(row) for row in kept]
    return [row if row.repeats is None else row.model_copy(update={
        "repeats": sum(left[:row.repeats])}) for row, stays in zip(kept, left, strict=True)
        if stays]


def _bare(found: Parse) -> bool:
    """Whether a request is one run of words of this message with nothing beside it."""
    return (found.projection_ready and not found.scope and not found.replacement
            and len(found.asked) == 1 and found.asked[0].source != PREVIOUS)


def _missed_list(context: ParseContext, parses: list[Parse], current: _Current) -> None:
    """Report a direct command naming a stored list without proposing any change."""
    if any(row.is_request or not row.settled or row.unmet for row in parses):
        return
    passed = dict(context.screen_passes)
    by_start = {row.sentence.start: i for i, row in enumerate(parses)}
    for index, (start, _) in enumerate(context.sentences):
        at = by_start.get(start)
        if index not in passed and (at is None or parses[at].none_reason != _INSTRUCTION):
            continue
        sentence = context.span(index)
        words = context.words(sentence)
        body = direct_object(words)
        if not body or declines_forget(words, ()) or negated(body):
            continue
        # A final clause may qualify the whole list. It cannot authorize a cut.
        before, _, _ = body.replace("，", ",").rpartition(",")
        if not any(part and list_bounds(part) and current((part,)) for part in (before, body)):
            continue
        if at is not None:
            parses[at] = parses[at].model_copy(update={"unmet": _COMMAND})
        else:
            parses.append(Parse(
                sentence=sentence, is_request=False, kind=None, about=None, asked=[], scope=[],
                replacement=None, none_reason=None, confidence=_AGREED, decision_id=passed[index],
                unmet=_COMMAND))
            parses.sort(key=lambda row: row.sentence.start)
        return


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


def _add_sentences(parses: Sequence[Parse]) -> tuple[SentenceParse, ...]:
    """What an Add does with the sentences read, which all requests of a sentence share."""
    return _one_each(map(_add_sentence, parses))


def _one_each(rows: Iterable[SentenceParse]) -> tuple[SentenceParse, ...]:
    """Combine every target and limit of the same request window."""
    joined: list[SentenceParse] = []
    for row in rows:
        if joined and row.refuses and replace(row, asked=joined[-1].asked) == joined[-1]:
            joined[-1] = replace(row, asked=(*joined[-1].asked, *row.asked))
        else:
            joined.append(row)
    return tuple(joined)


def _add_sentence(found: Parse) -> SentenceParse:
    sentence = found.held_sentence
    window = _request_window(sentence, found.replacement if found.is_request else None,
                             found.asked if found.settled else (), found.scope)
    refuses = found.settled and found.is_request
    return SentenceParse(window.prefix_end or sentence.start, window.end, refuses=refuses,
                         hidden=not found.settled, decision_id=found.decision_id,
                         unanswered=_unanswered((found,)),
                         asked=tuple((part.start, part.end)
                                     for part in (*found.asked, *found.scope)
                                     if part.source == sentence.source) if refuses else ())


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
        _drop_stale_reads()
        kept = [read for _, read in _read.values() if matches(read[0])]
        pending = [future for context, future in _reading.values() if matches(context)]
    if len(kept) + len(pending) != 1:
        return None
    reading = kept[0] if kept else pending[0].result(timeout=READ_WAIT_S)
    slot = add_read_slot(bind, turn.turn_binding, turn.request_id, turn.ordinal)
    return reading if _keep_slot(slot, reading) else None


def _keep_slot(
    slot: str, reading: _MessageRead, offsets: MessageOffsets | None = None,
) -> bool:
    """Keep which reading an Add's message was admitted with; False when a privacy change
    touched its scope since or the same message was admitted with another reading."""
    context, _ = reading
    with _read_lock:
        _drop_stale_reads()
        if not context.current:
            return False
        kept = _AddSlot(_now_ms(), context.scope_id, context.epoch, context.binding, offsets)
        prior = _add_slots.get(slot)
        if prior is not None and prior.key != kept.key:
            _add_slots[slot] = kept._replace(key=None, offsets=None)
            return False
        _add_slots[slot] = kept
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
    saved: dict[int, PendingReadingV1 | None] = {}
    fresh: list[int] = []
    for index, ((_, text, _), turn) in enumerate(zip(sources, turns, strict=True)):
        tagged = turn is not None and turn.turn_binding is not None
        reading = _bound_add_read(request.scope_id, text, turn, request.bind) if (
            turn is not None and tagged) else None
        record = None if turn is None or reading is not None or ledger is None else _kept_record(
            ledger, request.scope_id, _source_of(turn).record(request.bind), text, turn.offsets)
        # A reading without an answer is no reading: the source is read again.
        if reading is not None and _unanswered(reading[1]):
            reading = None
        if record is not None and record.unanswered:
            saved[index] = record.pending
            record = None
        readings.append(reading)
        kept.append(record)
        if reading is None and record is None and not (tagged and ledger is None):
            # Nothing of it was read yet: a client's tag without a reading is no reading.
            fresh.append(index)
    slots = [None if (turn := turns[index]) is None else _source_of(turn).slot(request.bind)
             for index in fresh]
    for index, slot, reading in zip(fresh, slots, read_messages(
        request.scope_id, [sources[index][1] for index in fresh],
        send=cast(Send, request.send), bind=request.bind, sources=slots,
        saved=[saved.get(index) for index in fresh],
        **_lookups(request.store, request.scope_id, next(
            (turn for turn in turns if turn is not None), None)),
    ), strict=True):
        readings[index] = reading
        turn = turns[index]
        if slot is not None:
            _keep_slot(slot, reading, turn.offsets if turn else None)
        if ledger is not None and turn is not None:
            _keep_record(ledger, request.scope_id, _source_of(turn), reading, request.bind,
                         turn.offsets)
    found: dict[str, tuple[SentenceParse, ...]] = {}
    for (source_id, text, _), reading, record, turn in zip(
            sources, readings, kept, turns, strict=True):
        if reading is not None:
            parsed = _add_sentences(reading[1])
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


def _first_asked(asked: Sequence[ReadQuote]) -> tuple[str, int] | None:
    return (asked[0].source, asked[0].byte_start) if asked else None


def _limited_requests(
    requests: list[TurnRequestV1], unsettled: list[UnsettledRangeV1] | None = None,
) -> list[TurnRequestV1]:
    """Keep the issued requests and every place that asks for one of them again."""
    if len(requests) <= MAX_READ_REQUESTS:
        return requests
    issued: set[str] = set()
    kept: list[TurnRequestV1] = []
    for entry in requests:
        if entry.repeats is None and len(issued) < MAX_READ_REQUESTS:
            issued.add(entry.request_key)
        if (entry.repeats or entry.request_key) in issued:
            kept.append(entry)
        elif (unsettled is not None and len(unsettled) < MAX_READ_REQUESTS
              and entry.reading is not None):
            start = entry.sentence_start if entry.target is None else entry.target
            if not any(row.byte_start <= start < row.byte_end for row in unsettled):
                unsettled.append(UnsettledRangeV1(
                    byte_start=start, byte_end=_sentence_stop(entry.reading)))
    return kept


def message_record(
    context: ParseContext, parses: Sequence[Parse], rows: Sequence[ReadRequest],
    key: Callable[[RequestSpan], str], coordinate: ContentBindingDigest,
) -> ForgetTurnRequestsV1 | None:
    """Everything a later step needs of a message's reading, without a word of it: each
    request's key, byte ranges, kind and scope, and the sentences left unsettled. None for a
    message that asks nothing."""
    ready = {(row.sentence.byte_start, _first_asked(row.asked)): row
             for row in rows if row.status == _YES}
    requests: list[TurnRequestV1] = []
    keys: dict[int, ContentBindingDigest] = {}
    unsettled: list[UnsettledRangeV1] = []
    unmet: list[UnsettledRangeV1] = []
    for position, found in enumerate(parses):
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
        row = ready.get((span[0], _first_asked(asked)))
        stop = _scope_stop(row, span[1])
        target = asked[0].byte_start if found.later and asked else None
        keys[position] = ContentBindingDigest(key(span if target is None else (*span, target)))
        requests.append(TurnRequestV1(
            sentence_start=span[0], target=target, request_key=keys[position],
            repeats=None if found.repeats is None else keys.get(found.repeats),
            reading=RequestReadingV1(
                end=window.end, stop=stop, prefix_start=window.prefix_start,
                prefix_end=window.prefix_end, prior_replacement=_prior_replacement(row),
                keeps_rest=found.replacement is not None,
                asked=[RequestQuoteV1(
                    previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                    byte_end=quote.byte_end)
                       for quote in asked]
                if len(asked) == len(found.asked) else [],
                scope=_scope_ranges(sentence, scope, stop),
                kind=found.kind, about=found.about, whole=found.whole,
                ready=row is not None, part_only=found.part_only, split=found.split,
                mostly_whole=found.mostly_whole)))
    if not requests and not unsettled and not unmet:
        return None
    doubts = [found.confidence for found in parses if not found.settled]
    return ForgetTurnRequestsV1(
        context=coordinate, requests=_limited_requests(requests, unsettled),
        unsettled=unsettled[:MAX_READ_REQUESTS], unmet=unmet[:MAX_READ_REQUESTS],
        length=len(context.received.encode("utf-8")),
        unanswered=_no_answer(doubts), refused=_no_answer(doubts) and _OUTAGE not in doubts,
        read_at=_now_ms())


def _no_answer(doubts: Sequence[str | None]) -> bool:
    """Whether the provider gave no reading of a sentence, by an outage or a refusal, of what
    left each sentence unsettled. A doubt of its votes is a reading."""
    return _OUTAGE in doubts or _REFUSED in doubts


def _unanswered(parses: Sequence[Parse]) -> bool:
    """Whether the provider gave no reading of a sentence of these parses."""
    return _no_answer([found.confidence for found in parses if not found.settled])


def read_record(
    rows: Sequence[ReadRequest], key: Callable[[RequestSpan], str],
    coordinate: ContentBindingDigest, length: int, *, bind: Bind | None = None,
) -> ForgetTurnRequestsV1 | None:
    """`message_record` of a read already projected to its caller: the requests it issues and
    the sentences it answers unsure about."""
    found = [row for row in rows
             if row.status == _YES and len(row.asked) <= MAX_READING_QUOTES]
    spans = {row.span for row in found}
    requests = [TurnRequestV1(
        sentence_start=row.sentence.byte_start, target=row.target,
        request_key=ContentBindingDigest(key(row.span)),
        repeats=ContentBindingDigest(key(row.repeats)) if row.repeats in spans else None,
        reading=RequestReadingV1(
            end=window.end, stop=stop, prefix_start=window.prefix_start,
            prefix_end=window.prefix_end, prior_replacement=_prior_replacement(row),
            keeps_rest=row.keeps_rest,
            asked=[RequestQuoteV1(previous=quote.source == PREVIOUS, byte_start=quote.byte_start,
                                  byte_end=quote.byte_end) for quote in row.asked],
            scope=_scope_ranges(row.sentence, row.scope, stop),
            kind=row.kind, about=row.about, whole=row.whole, ready=True, part_only=row.part_only,
            split=row.split, mostly_whole=row.mostly_whole))
        for row in found
        for stop in (_scope_stop(row, row.sentence.byte_end),)
        for window in (_request_window(row.sentence, row.replacement, row.asked, row.scope),)]
    doubtful = [row for row in rows if row.status == _UNSURE]
    if not requests and not doubtful:
        return None
    doubts = [row.reason for row in doubtful]
    record = ForgetTurnRequestsV1(
        context=coordinate, requests=_limited_requests(requests),
        unsettled=[UnsettledRangeV1(byte_start=row.sentence.byte_start, byte_end=row.hold_end,
                                    unheard=row.unheard)
                   for row in doubtful[:MAX_READ_REQUESTS]],
        length=length, unanswered=_no_answer(doubts),
        refused=_no_answer(doubts) and _OUTAGE not in doubts, read_at=_now_ms())
    return _with_pending(record, rows[0].context_digest, bind) if bind else record


def _with_pending(
    record: ForgetTurnRequestsV1, binding: str, bind: Bind,
) -> ForgetTurnRequestsV1:
    """Persist only the completed decisions of a reading awaiting another attempt."""
    if not record.unanswered:
        return record
    with _read_lock:
        _drop_stale_reads()
        votes = _votes.get(binding)
        if votes is None:
            return record
        windows = [ScreenWindowV1(
            sentence=index, window=window,
            passed=ContentBindingDigest(decision) if decision else None)
                   for index, parts in enumerate(votes.screened)
                   for window, decision in parts.copy().items()]
        answers = _saved_answers(votes.book)
    pending = PendingReadingV1(binding=_pending_binding(binding, bind),
                               screened=windows, answers=answers)
    return record.model_copy(update={"pending": pending})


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
                             target=None if entry.target is None else at(entry.target),
                             request_key=entry.request_key, repeats=entry.repeats,
                             reading=reading)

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
    record = _with_pending(record, context.binding, bind)
    return record if ledger is None else ledger.keep_turn(
        scope_id, ContentBindingDigest(binding), record)


def _recorded_sentences(
    record: ForgetTurnRequestsV1, text: str, offsets: MessageOffsets | None,
) -> tuple[SentenceParse, ...]:
    data = text.encode("utf-8")

    def at(byte: int) -> int:
        index = offsets.rendered(MessageByte(byte)) if offsets is not None else byte
        return len(data[:index].decode("utf-8"))

    return _one_each(sorted((
        *(SentenceParse(at(entry.request_start), at(entry.reading.end), refuses=True, asked=tuple(
            (at(quote.byte_start), at(quote.byte_end))
            for quote in (*entry.reading.asked, *entry.reading.scope) if not quote.previous))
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
    scope_id: str, record: ForgetTurnRequestsV1, entry: TurnRequestV1, binding: str,
    asked: tuple[ReadQuote, ...], sentence: str, bind: Bind,
) -> ReadRequest:
    """A kept reading as the planner reads it, with the words its caller still holds."""
    reading = entry.reading
    assert reading is not None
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
        scope_id=scope_id, identity=None, context_digest=binding, mode="turn",
        sentence=ReadQuote("message", digest, start, stop, sentence), about=reading.about,
        whole=reading.whole, asked=asked, scope=qualifiers,
        replacement=replacement, decision_id=None, reason=None, part_only=reading.part_only,
        reported_replacement=reading.keeps_rest,
        corrected_earlier=reading.prior_replacement is not None, split=reading.split,
        mostly_whole=reading.mostly_whole, target=entry.target, siblings=tuple(
            place for other in record.requests
            if other.sentence_start == start and other.request_key != entry.request_key
            and other.reading is not None for place in _said(other.reading)),
        again=_elsewhere((place for other in record.requests
                          if other.repeats == entry.request_key and other.reading is not None
                          for place in _said(other.reading)), asked))


def _said(reading: RequestReadingV1) -> list[tuple[int, int]]:
    """Where its message says the words a request asks for."""
    return [(quote.byte_start, quote.byte_end) for quote in reading.asked if not quote.previous]


def _elsewhere(places: Iterable[tuple[int, int]],
               asked: Sequence[ReadQuote]) -> tuple[tuple[int, int], ...]:
    """Where a repeated request says its words, beside the first one's own."""
    return tuple(dict.fromkeys(
        (low, high) for low, high in places if not any(
            part.source == "message" and low < part.byte_end and part.byte_start < high
            for part in asked)))


def request_places(reading: ReadRequest) -> ParsedRequest:
    """A request's own byte ranges in its message.

    The only request of a sentence owns the command, without a replacement on either side, and
    the objects it points at in other sentences. One of several owns the words that name its
    thing. Each owns the words that ask for the same again. A quote of the previous message
    describes the target, but cannot authorize withholding bytes in the new message. A
    qualifier within the asked words says which thing is meant, so it keeps nothing.
    """
    asked, limits = ([(q.byte_start, q.byte_end) for q in quotes if q.source == "message"]
                     for quotes in (reading.asked, reading.scope))
    here = asked if len(asked) == len(reading.asked) else []
    sentence, told = reading.sentence, reading.replacement
    elsewhere = [(low, high) for low, high in here
                 if high <= sentence.byte_start or sentence.byte_end <= low]
    return ParsedRequest(
        asked=tuple(sorted((*reading.again, *(asked if reading.siblings and asked else (
            command_range(reading), *elsewhere))))),
        limits=limits_apart(asked, limits), selects=limits_within(asked, limits),
        told=(told.byte_start, told.byte_end) if told and told.source == "message" else None,
        named=tuple(here), whole=reading.whole or reading.kind == _NAMES,
        siblings=reading.siblings, again=reading.again)


def message_beside(
    words: str, text: str, base: int, sentence: tuple[int, int], own: Sequence[tuple[int, int]],
    others: Iterable[tuple[tuple[int, int], tuple[int, int]]],
    unsettled: Iterable[tuple[int, int]] = (),
) -> str | None:
    """The message (from byte ``base`` on) as one request of it is read: what it tells beside the
    request's ``words``. None when only sentences that ask stand there.

    What the ``others`` ask for (their words, with the sentence) and what is ``unsettled`` is left
    out, or this request would be offered that too. Words that point at someone keep what was
    asked for before them ("Lin's number and his address").
    """
    raw, others = text.encode("utf-8"), tuple(others)
    stop = base + len(raw)

    def told(start: int, end: int, left_out: Iterable[tuple[int, int]]) -> str:
        parts: list[str] = []
        for low, high in sorted(left_out):
            if start <= low and high <= end and not any(
                    low < last and first < high for first, last in own):
                parts.append(raw[start - base:low - base].decode("utf-8"))
                start = high
        return "\u2026".join([*parts, raw[start - base:end - base].decode("utf-8")])

    points, at = points_at(words), min((low for low, _ in own), default=sentence[0])
    left = [other for other in others if not points or other[0][0] > at]
    asking = [asks for _, asks in left]
    if len(left) == len(others) and not any(map(str.isalnum, told(
            base, sentence[0], asking) + told(sentence[1], stop, asking))):
        return None
    return told(base, stop, (*(place for place, _ in left), *unsettled))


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
    return replace(recorded_request(scope_id, record, entry, binding, asked, original, bind),
                   statement=statement)


def chat_statements(scope_id: str, texts: Sequence[str],
                    store: HookStore | None) -> tuple[str, ...] | None:
    """The ``chat_requests`` hook: what an Add's user messages ask to forget, as their settled
    parses read it (`to_old_reading`), in message order, each once; None when the store has no
    judge. An unsettled sentence asks nothing here: its facts are hidden until the user
    answers."""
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
        _drop_stale_reads()
        stage = _add_slots.get(slot)
        cached = None if stage is None or stage.key is None else _read.get(stage.key)
        if stage is None or cached is None or cached[1][0].scope_id != scope_id:
            return None
        return cached[1], stage.offsets


def screen_texts(scope_id: str, messages: Sequence[tuple[str, AddReadSource]],
                 store: HookStore) -> list[str]:
    """A wholly withheld Add can skip extraction and its request reading.
    The fallback screen gets the same blank bytes as admission, even after
    restart. Keep the original offsets for any request beside a blank. A message
    whose rest says nothing is blank as a whole, so no model is asked about it.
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

    shown: list[str] = []
    for text, item in messages:
        if ranges := hidden.get(item.ordinal):
            text = readable_text(text, 0, ranges)
            if not says(text):
                text = " " * len(text.encode("utf-8"))
        shown.append(text)
    return shown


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
    saved: dict[int, PendingReadingV1 | None] = {}
    for index, (text, source) in enumerate(messages):
        record = None if ledger is None else _kept_record(
            ledger, scope_id, source.record(bind), text)
        if record is None and (staged := _staged_read(scope_id, source.slot(bind))) is not None:
            record = _keep_record(ledger, scope_id, source, staged[0], bind, staged[1])
        if record is not None:
            if ask and waits_for_answer(record):
                saved[index] = record.pending
            else:
                records[index] = record
    unread = [index for index in range(len(messages)) if index not in records]
    if not ask:
        records.update((index, ForgetTurnRequestsV1(context=turn_context(
            _digests(bind), messages[index][1].record(bind), ""), requests=[]))
            for index in unread)
    elif unread:
        slots = [messages[index][1].slot(bind) for index in unread]
        # Only a persisted Add has sealed Evidence. An unbound reader
        # can be asked before it has a workspace or a stored scope.
        pending = [messages[index] for index in unread]
        texts = screen_texts(scope_id, pending, store) if ledger is not None else [
            text for text, _ in pending]
        for index, slot, reading in zip(unread, slots, read_messages(
                scope_id, texts,
                send=cast(Send, store.judge_send), bind=bind, sources=slots,
                saved=[saved.get(index) for index in unread],
                **_lookups(store, scope_id, messages[0][1])), strict=True):
            _keep_slot(slot, reading)
            records[index] = _keep_record(ledger, scope_id, messages[index][1], reading, bind)
    return [records[index] for index in range(len(messages))]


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
    read (`_add_records`, which ``ask`` lets read one now), in message order, each message's
    requests once. A tagged message asks only what a keyed forget may be prepared from. A
    sentence that could not be read for sure comes marked so (`AskedWords.unsettled`)."""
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
        ranges = _command_ranges(record, tagged=source.turn_binding is not None)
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
            if entry.reading is None or entry.repeats is not None:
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
            request = recorded_request(
                scope_id, record, entry, source.record(bind), quotes if reading.asked else (),
                data[entry.sentence_start:reading.stop].decode("utf-8"), bind)
            places = request_places(request)
            if (source.turn_binding is None and _statement_nomination(entry, reading, text)
                    and add_unattended(store, scope_id, source)):
                # Search the statement, retaining its exact named bytes without
                # granting a whole-subject request on the strength of a split.
                asked.append(AskedWords(_bounded(text), ordinal=source.ordinal, at=AskedAt(
                    text, places.model_copy(update={"whole": False}))))
                continue
            if words := _bounded(" ".join(part.text for part in quotes)):
                own = next((row for other, row in ranges if other is entry and row.asked
                            and len(row.asked) == len(reading.asked)), None)
                sentence = entry.request_start, _sentence_stop(reading)
                asked.append(AskedWords(
                    words, reading.whole, reading.kind == _NAMES,
                    attribute=reading.kind == _ATTRIBUTE, ordinal=source.ordinal,
                    at=AskedAt(text, places), reading=request,
                    command=None if own is None else data[own.start:own.end].decode("utf-8"),
                    context=message_beside(
                        words, text, 0, sentence, _said(reading), (
                            (place, (other.request_start, _sentence_stop(other.reading)))
                            for other in record.requests if other.reading is not None
                            and entry.request_key not in (other.request_key, other.repeats)
                            for place in _said(other.reading)),
                        ((span.byte_start, span.byte_end) for span in record.unsettled
                         if sentence[0] <= span.byte_start and span.byte_end <= sentence[1]))))
    # What nobody could settle and what one Add can hold no more of is only named, and the same
    # words once.
    kept: list[AskedWords] = []
    named: set[str] = set()
    room = MAX_CHAT_FORGETS
    for row in asked:
        if not row.unsettled and room:
            room -= 1
            kept.append(row)
        elif row.words not in named and len(named) < MAX_CHAT_FORGETS:
            named.add(row.words)
            kept.append(row if row.unsettled else AskedWords(
                row.words, unsettled=True, ordinal=row.ordinal))
    return tuple(kept)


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

    A statement or a readable quote can additionally attest what `across` looks for: a name
    boundary between two already authorized objects, or a value told again beside the request.
    It never supplies authority for a command.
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
            statement = str(snapshot["statement"])
            if any(token_contained(obj, statement) for obj in objects) or (
                    across is not None and across(statement)):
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


def _stored_texts(store: HookStore, scope_id: str, refs: Sequence[str]) -> Iterator[str]:
    """What the Search hits ``refs`` hold in the user's store: a memory's statement and its
    quotes, a message part's text, each without its withheld ranges. A hit as Search renders it
    has words of the service beside them ("Status: current", a notice, dates)."""
    items = [row for row in store.get_rows("item", refs) if row is not None]
    heads = store.get_rows("revision", [str(row["current_revision_id"]) for row in items])
    snapshots = [head["snapshot"] for head in heads if head is not None]
    yield from (str(snapshot["statement"]) for snapshot in snapshots)
    quotes = [QuoteSpanV1.model_validate(q) for snapshot in snapshots
              for q in snapshot.get("quote_spans", ())]
    ids = list(dict.fromkeys((*refs, *(quote.evidence_id for quote in quotes))))
    parts = {key: row for key, row in zip(ids, store.get_rows("evidence", ids), strict=True)
             if row is not None and row["text"]}
    said = {key: readable_text(str(row["text"]), int(row["byte_start"]), [
        (span["byte_start"], span["byte_end"]) for span in row["withheld_spans"] or ()])
        for key, row in parts.items()}
    yield from (said[ref] for ref in refs if ref in said)
    for quote in quotes:
        if quote.evidence_id in said:
            base = int(parts[quote.evidence_id]["byte_start"])
            yield said[quote.evidence_id].encode()[
                quote.byte_start - base:quote.byte_end - base].decode()
    if store.early_texts is not None:
        yield from (words for ref, words in store.early_texts(scope_id) if ref in refs)


def held_names(store: HookStore, scope_kind: str, scope_id: str, text: str, *,
               but: str | None = None) -> tuple[str, ...]:
    """The words of ``text`` the scope's memories hold, at most `MAX_HELD`, in message order:
    its entity names (entity name rows, token for token as names are stored,
    `statement.name_norm`), and, of each sentence that gives none, the content words
    (`content_terms`) that a lexical Search of the sentence, else of its clauses, finds in a
    stored memory, adjacent ones joined as the message writes them ("Corvane Labs" of "The user
    works at Corvane Labs.": a company is no entity), and the things a Han request names with one
    character ("忘掉梨。", `asked_characters`). The parse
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
        alone = asked_characters(said)
        terms = content_terms(said) | alone
        if not terms or any(f" {name_norm(name)} " in f" {name_norm(said)} " for name in found):
            continue
        whole = {(one.start, one.end): contact_key(said[one.start:one.end])
                 for one in contacts(said)}
        for probe in (store.search_probe, store.search_embedded if beyond_latin(said) else None):
            # The memories are stored in English: a sentence in another script (Chinese,
            # Russian) shares no keyword with them, and only a Search with its embedding finds
            # the one whose quotes hold its words (one embedding request, then only when no
            # keyword route found a held word).
            if probe is None:
                continue
            # A Search finds what most of the query's words name. In a sentence that says more
            # than its request ("Forget Thai and Mexican, only remember Italian.") the words of
            # each clause are found by the clause.
            parts = clauses(said, min_terms=1)
            for queries in ([said], parts if len(parts) > 1 else ()):
                hits = list(dict.fromkeys(
                    ref for ref, _ in probe(scope_id, queries))) if queries else []
                own = set[str]() if but is None or not hits else _written_by(
                    store, scope_kind, scope_id, but, hits)
                stored: set[str] = set()
                keys: set[str] = set()
                for passage in _stored_texts(
                        store, scope_id, [ref for ref in hits if ref not in own]):
                    stored.update(content_terms(passage) | alone.intersection(token_seq(passage)))
                    if whole:
                        keys.update(contact_key(passage[c.start:c.end]) for c in contacts(passage))
                if words := _runs(said, stored & terms, whole, keys):
                    break
            else:
                continue
            found.update(dict.fromkeys(words))
            break
    return tuple(found)[:MAX_HELD]



def _runs(text: str, terms: Set[str], whole: Mapping[tuple[int, int], str],
          keys: Set[str]) -> list[str]:
    """The runs of ``text`` that write ``terms``, in message order: its tokens
    (`statement.token_spans`), or two adjacent tokens of their own (a Han term is two
    characters), adjacent ones (apart by spaces only) joined. An email address or a phone number
    is one word. Its complete contact key must occur in a readable search hit."""
    tokens = token_spans(text, original=True)
    marked: set[int] = set()
    for index, (token, _, _) in enumerate(tokens):
        if token in terms:
            marked.add(index)
        if index + 1 < len(tokens) and token + tokens[index + 1][0] in terms:
            marked.update((index, index + 1))
    words = [(low, high) for _, low, high in map(tokens.__getitem__, marked)
             if not any(low < end and start < high for start, end in whole)]
    words += [span for span, key in whole.items() if key in keys]
    joined: list[list[int]] = []
    for start, end in sorted(words):
        if joined and not text[joined[-1][1]:start].strip():
            joined[-1][1] = end
        else:
            joined.append([start, end])
    return [text[start:end] for start, end in joined]


def message_ranges(scope_id: str, text: str, source: AddReadSource, store: HookStore,
                   ) -> tuple[tuple[ForgetAddRangeV1, ...], bool] | None:
    """The ``request_ranges`` hook: where one stored user message asks to forget
    (`_command_ranges` of `_add_records`, the reading its Add was admitted with), and whether
    a sentence of it is unsettled. None when the store has no judge or the text differs from
    its NFC form."""
    if store.judge_send is None or ParseContext.of(text).text != text:
        return None
    (record,) = _add_records(scope_id, [(text, source)], store)
    ranges = _command_ranges(record, tagged=source.turn_binding is not None)
    return (tuple(sorted((row for _, row in ranges), key=lambda row: row.start)),
            bool(record.unsettled))


def _command_ranges(record: ForgetTurnRequestsV1, *, tagged: bool,
                    ) -> list[tuple[TurnRequestV1, ForgetAddRangeV1]]:
    """The part of its message each request is made with, and what its sentence tells after it.

    The requests of one sentence share its command: each has it from where the one before it
    ends to the end of its own words, the last one to the end of the command. An object named
    in another sentence has its own bytes alone, so what stands between is not withheld.
    """
    ranges: list[tuple[TurnRequestV1, ForgetAddRangeV1]] = []
    for _, found in groupby(record.requests, key=lambda entry: entry.sentence_start):
        rows = [(entry, entry.reading) for entry in found if entry.reading is not None]
        at = min((entry.request_start for entry, _ in rows), default=0)
        for entry, reading in rows:
            last, stop = entry is rows[-1][0], _sentence_stop(reading)
            asked = [[quote.byte_start, quote.byte_end] for quote in reading.asked
                     if not quote.previous]
            inside = [part for part in asked if at <= part[0] and part[1] <= reading.end]
            if last or inside:
                end = reading.end if last else inside[-1][1]
                ranges.append((entry, ForgetAddRangeV1(
                    start=min(at, end), end=end, stop=stop if last else end,
                    asked=inside[:MAX_FORGET_ADD_ASKED])))
                at = max(at, end)
            if len(rows) == 1 and (tagged or len(reading.asked) > 1 and (
                    not reading.ready or len(asked) != len(reading.asked))):
                continue
            ranges.extend((entry, ForgetAddRangeV1(start=low, end=high, stop=high,
                                                   asked=[[low, high]]))
                          for low, high in asked if [low, high] not in inside and (
                              len(rows) > 1 or high <= entry.sentence_start or stop <= low))
    return ranges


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
                 decisions: Mapping[int, Sequence[Parse]]) -> bool:
    """A following sentence can restrict a command but cannot extend its authority."""
    start, end = context.sentences[index]
    for limit in found.scope:
        if limit.source == PREVIOUS or limit.start < start:
            return False
        # A new value can be part of a trailing keep. Preserve both ranges,
        # provided the entire keep follows every target of this sentence.
        told = found.replacement
        if (told and told.source == limit.source and told.start < limit.end
                and limit.start < told.end and not (
                    limit.start <= told.start < told.end <= limit.end <= end
                    and all(part.source == limit.source and start <= part.start
                            and part.end <= limit.start
                            for row in decisions[start] for part in row.asked))):
            return False
        if limit.end <= end:
            continue
        if found.replacement is not None or index + 1 >= len(context.sentences):
            return False
        low, high = context.sentences[index + 1]
        if not low <= limit.start < limit.end <= high or any(
                other.settled and other.is_request for other in decisions.get(low, ())):
            return False
    return True


def project_reading(context: ParseContext, parses: tuple[Parse, ...], *,
                    bind: Bind) -> tuple[ReadRequest, ...]:
    """Project the selected parses and screen negatives from a bound message read.

    Raises:
        privacy_epoch.Crossed: A privacy change touched the scope since the message was read.
    """
    if not context.binding:
        raise ValueError("A request projection needs a bound message reading")
    digests = {source: bind("forget-read-source", [context.binding, source])
               for source in ("message", "previous")}

    def quote(span: Span) -> ReadQuote | None:
        return _bound_quote(context, span, digests[span.source])

    def span(found: Parse) -> RequestSpan | None:
        sentence, asked = quote(found.sentence), [
            part for part in map(quote, found.asked) if part is not None]
        return None if sentence is None else (
            sentence.byte_start, sentence.byte_end, asked[0].byte_start) if (
                found.later and asked) else (sentence.byte_start, sentence.byte_end)

    again: dict[int, list[tuple[int, int]]] = {}
    for found in parses:
        if found.repeats is not None:
            again.setdefault(id(parses[found.repeats]), []).extend(
                (part.byte_start, part.byte_end) for part in map(quote, found.asked)
                if part is not None and part.source == "message")
    decisions = {start: list(found) for start, found in groupby(
        parses, key=lambda found: found.sentence.start)}
    passed = dict(context.screen_passes)
    rows: list[ReadRequest] = []
    received = context.received.encode("utf-8")
    for index, found in ((place, one) for place, (start, _) in enumerate(context.sentences)
                         for one in decisions.get(start, [None] if place in passed else [])):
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
                     and replacement.byte_start < part.byte_end for part in asked)))
        siblings = tuple(
            (part.byte_start, part.byte_end) for other in decisions[found.sentence.start]
            if other is not found and other.settled
            for part in map(quote, other.asked) if part is not None and part.source == "message")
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
            mostly_whole=found.mostly_whole, siblings=siblings,
            target=asked[0].byte_start if found.later and asked else None,
            repeats=None if found.repeats is None else span(parses[found.repeats]),
            again=_elsewhere(again.get(id(found), ()), asked), unheard=found.unheard))
    if not context.current:
        raise privacy_epoch.Crossed
    return tuple(rows)


@_read_again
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
            if entry.reading is None or not entry.reading.ready or entry.repeats is not None:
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
                    scope_id, record, entry, binding, asked, original, bind),
                any(other is not entry and other.repeats is None
                    and other.sentence_start == entry.sentence_start for other in record.requests)
                or any(entry.sentence_start <= span.byte_start < _sentence_stop(entry.reading)
                       for span in record.unsettled)))
    return projected


def _issued_turn(
    scope_id: str, text: str, previous: str, identity: ReadIdentity, binding: str,
    record: ForgetTurnRequestsV1, bind: Bind,
) -> tuple[ReadRequest, ...] | None:
    """Reconstruct a settled turn only from its original message and context."""
    if (not record.requests or record.unsettled or record.unmet or record.unanswered
            or record.context != turn_context(_digests(bind), ContentBindingDigest(binding),
                                               previous)):
        return None
    data = text.encode()
    result: list[ReadRequest] = []
    for entry in record.requests:
        if entry.repeats is not None:
            continue
        if not entry.reading or not entry.reading.ready or not entry.reading.asked:
            return None
        quotes = _recorded_words(record, entry, binding, text, lambda: previous, bind)
        if not quotes:
            return None
        sentence = data[entry.sentence_start:entry.reading.stop].decode()
        row = recorded_request(scope_id, record, entry, binding, quotes, sentence, bind)
        start = len(data[:entry.sentence_start].decode())
        result.append(replace(row, start=start, end=start + len(row.sentence.text),
                              identity=identity))
    return tuple(result)


def read_text(
    scope_kind: str, scope_id: str, text: str, previous: str, store: HookStore | None, *,
    identity: ReadIdentity | None = None, mode: ReadMode = "turn",
) -> tuple[str, tuple[ReadRequest, ...]] | None:
    """Read a received message. The HTTP adapter projects only possible requests."""
    if store is None:
        return None
    saved = None
    if (mode == "turn" and identity is not None and not identity.message_ordinal
            and identity.previous_turn_key is None and (ledger := ledger_behind(store))):
        bind = store.bind_content
        binding = forget_turn_binding(bind, scope_id, identity.session_id, identity.turn_key, text)
        if (record := _kept_record(ledger, scope_id, binding, text)) is not None:
            issued = _issued_turn(scope_id, text, previous, identity, binding, record, bind)
            if issued is not None:
                return text, issued
            saved = record.pending
    if store.judge_send is None:
        return None
    ((context, parses),) = read_messages(
        scope_id, [text], send=cast(Send, store.judge_send), bind=store.bind_content,
        previous=previous, held=held_names(store, scope_kind, scope_id, text),
        holds=functools.partial(held_under, store, scope_kind, scope_id),
        current=functools.partial(_current_object, store, scope_kind, scope_id, None),
        identities=(identity,), mode=mode, saved=(saved,))
    bind = store.bind_content
    rows = project_reading(context, parses, bind=bind)
    return context.received, tuple(row for row in rows if row.status != _NO)


def install(hooks: object) -> None:
    """Register the parse on the forget hooks: the request reading of a forget by statement,
    the Add side (screen and parse, with coverage coordinates for unsettled sentences),
    and the in-chat forget's reading of the same messages."""
    if isinstance(hooks, ForgetHooks):
        hooks.parse_override.append(_or_old(_statement_override))
        # These two are given words taken from the store before: the caller takes them again.
        hooks.add_parse.append(_or_old(_add_parse, tries=1))
        hooks.chat_requests.append(_or_old(chat_statements, tries=1))
        hooks.chat_add_requests.append(_or_old(chat_add_statements))
        hooks.read_requests.append(_or_old(read_text))
        hooks.request_ranges.append(_or_old(message_ranges))
