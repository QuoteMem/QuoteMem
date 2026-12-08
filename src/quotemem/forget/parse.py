"""Read whether a sentence asks the memory to forget, and what it asks, by one typed decision.

Today's request readers (``ingestion/forget_requests.py``) only decide which sentences are read
at all: the trigger. Once the parse is on, they never decide what a sentence asks. The parse is
one typed model call with recorded votes (two, and two more on a split). Its reply gives the
kind of request and quotes the words asked by source and exact text; code finds each quote in
its source and rejects a reply whose quote is not an exact substring. No free text of a reply
is read.

A split, an unsure reply or a failed provider has one safe side, ``ask``: the sentence may be a
request. Its facts are stored hidden from recall until the user answers
(`ForgetRequestHiddenV1`, `d7_outcome`), and a fact naming the user is never hidden.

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
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, cast, get_args

from pydantic import ConfigDict

from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.recall_agent import request_sentences
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import Ballot, Bind, Inputs, Send, Spec, call, resume
from quotemem.forget import recall_hide
from quotemem.forget.hidden import ForgetRequestHiddenV1, Span
from quotemem.forget.parse_reply import PARSE_SCHEMA_ID, PREVIOUS, ParseReplyV1, QuoteV1
from quotemem.forget.plan import PlanRequest
from quotemem.ingestion.extraction_admission import asked_sentences
from quotemem.ingestion.forget_requests import MAX_CHAT_FORGETS, request_reach, requested
from quotemem.service.forget_hooks import (
    AddParseInput,
    ForgetHooks,
    HookStore,
    OwnNameReading,
    SentenceParse,
)
from quotemem.service.forget_switches import switches
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.writer import CommittedRows

Kind = Literal["entity", "names", "tie", "attribute", "value", "fact"]
"""What a request asks to forget: all of an entity, its names, a tie to the user, one property,
one value, or one statement."""
About = Literal["user", "other", "unclear"]
NoneReason = Literal["dismissal", "reminder", "question", "instruction", "plan", "report", "none"]
Confidence = Literal["agreed", "split", "unsure", "unavailable"]
"""How a parse was settled: the votes agreed, or the safe side after a split, an unsure answer
or no usable answer."""
D7Outcome = Literal["request", "store", "store_hidden"]
"""What an Add does with a sentence's facts: none stored (a request), stored, or stored hidden
from recall until the user answers."""


_log = logging.getLogger(__name__)

KINDS: Final[tuple[Kind, ...]] = get_args(Kind)
PARSE_DECISION: Final = "forget_parse"
PARSE_PROMPT_VERSION: Final = "forget-parse-v1"
PARSE_PROMPT: Final = files("quotemem.forget").joinpath(
    "prompts", "forget-parse-v1.txt").read_text(encoding="utf-8")
PARSE_PROMPT_DIGEST: Final = hashlib.sha256(PARSE_PROMPT.encode("utf-8")).hexdigest()
"""SHA-256 of the system prompt every parse vote sends."""
PARSE_MAX_TOKENS: Final = 600
PARSE_TIMEOUT_MS: Final = 20_000
MAX_SENTENCES_BEFORE: Final = 12
MAX_SENTENCES_AFTER: Final = 3
"""The sentences offered around the target: earlier ones a reference back may quote, and a few
after it that may say what changed."""
UNSURE: Final = frozenset({"unsure"})
"""The canonical readings that mean unsure, for every key."""
READING_KEYS: Final = tuple(ParseReplyV1.model_fields)
"""The keys a vote's readings settle on, one per reply field."""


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

    @property
    def settled(self) -> bool:
        """Whether the votes agreed on whether the sentence is a request."""
        return self.confidence == "agreed"


@dataclass(frozen=True)
class ParseContext:
    """A user message (NFC), its sentences as the plugins split it, and the previous message."""

    text: str
    previous: str
    sentences: tuple[tuple[int, int], ...]

    @classmethod
    def of(cls, text: str, previous: str = "") -> ParseContext:
        """The context of a user message and the user's previous message."""
        text = unicodedata.normalize("NFC", text)
        return cls(text, unicodedata.normalize("NFC", previous),
                   tuple(request_sentences(text)))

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


class ParseDecider(Protocol):
    """Runs the parse decision over quoted texts for one target id (the wiring binds the typed
    call envelope with recorded votes)."""

    def __call__(self, texts: Mapping[str, str], target: str) -> Reading: ...


def render(texts: Mapping[str, str], target: str) -> str:
    """The user message of one vote: the offered sentences in order, the target and the
    previous message, as JSON."""
    sentences = [{"id": key, "text": text} for key, text in texts.items() if key != PREVIOUS]
    return json.dumps({"task": "parse", "sentences": sentences, "target": target,
                       "previous": texts.get(PREVIOUS, "")}, ensure_ascii=False)


def _located(quote: QuoteV1, texts: Mapping[str, str]) -> tuple[str, int, int] | None:
    """Where a quote stands in its offered text, or None when it is not an exact substring."""
    source = texts.get(quote.source)
    words = unicodedata.normalize("NFC", quote.text)
    if source is None or not words:
        return None
    at = unicodedata.normalize("NFC", source).find(words)
    return None if at < 0 else (quote.source, at, at + len(words))


def _coordinates(quotes: Sequence[QuoteV1], texts: Mapping[str, str]) -> str | None:
    found = [_located(quote, texts) for quote in quotes]
    if any(place is None for place in found):
        return None
    return json.dumps(sorted({place for place in found if place is not None}))


def read(reply: ParseReplyV1, texts: Mapping[str, str]) -> dict[str, str] | None:
    """One vote's canonical readings by key, ids and coordinates only; None for a reply that
    quotes words not in its source or contradicts itself (a request asking nothing)."""
    if reply.request != "yes":
        return {"request": reply.request, "kind": "none" if reply.request == "no" else "unsure",
                "about": "none", "asked": "[]", "scope": "[]", "replacement": "null",
                "none_reason": reply.none_reason if reply.request == "no" else "unsure"}
    asked = _coordinates(reply.asked, texts)
    scope = _coordinates(reply.scope, texts)
    replacement = _coordinates([] if reply.replacement is None else [reply.replacement], texts)
    if asked is None or asked == "[]" or scope is None or replacement is None:
        return None
    return {"request": "yes", "kind": reply.kind, "about": reply.about, "asked": asked,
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
    return value if reading.reasons.get(key) == "agreed" and value not in UNSURE else None


def from_reading(sentence: int, context: ParseContext, reading: Reading) -> Parse:
    """The parse of a sentence from the typed call's readings (the safe side unless the votes
    agreed whether it is a request)."""
    span = context.span(sentence)
    request = _agreed(reading, "request")
    if request is None:
        reason = reading.reasons.get("request", "unavailable")
        confidence: Confidence = "unsure" if reason == "agreed" else reason
        return Parse(sentence=span, is_request=True, kind=None, about=None, asked=[], scope=[],
                     replacement=None, none_reason=None, confidence=confidence,
                     decision_id=reading.decision_id)
    if request == "no":
        reason_value = _agreed(reading, "none_reason")
        none_reason = next((choice for choice in get_args(NoneReason)
                            if choice == reason_value), None)
        return Parse(sentence=span, is_request=False, kind=None, about=None, asked=[],
                     scope=[], replacement=None, none_reason=none_reason, confidence="agreed",
                     decision_id=reading.decision_id)
    kind_value = _agreed(reading, "kind")
    about_value = _agreed(reading, "about")
    replacement = _spans(_agreed(reading, "replacement"), sentence, context)
    return Parse(
        sentence=span, is_request=True,
        kind=next((kind for kind in KINDS if kind == kind_value), None),
        about=next((about for about in get_args(About) if about == about_value), None),
        asked=_spans(_agreed(reading, "asked"), sentence, context),
        scope=_spans(_agreed(reading, "scope"), sentence, context),
        replacement=replacement[0] if replacement else None, none_reason=None,
        confidence="agreed", decision_id=reading.decision_id)


def parse(sentence: int, context: ParseContext, *, decide: ParseDecider) -> Parse:
    """Parse one sentence of a user message (its index in ``context.sentences``)."""
    return from_reading(sentence, context, decide(context.texts(sentence), context.key(sentence)))


def triggered(context: ParseContext, *, plugin_fired: bool = False) -> tuple[int, ...]:
    """The sentences today's readers send to the parse: each sentence the request reader reads
    as a request, in either of its modes; every sentence when the plugin's reader found a
    request in the message, or when the reader finds one in the whole message but in no
    sentence alone. So the parse reads every sentence the readers read, by construction."""
    if plugin_fired:
        return tuple(range(len(context.sentences)))
    fired = tuple(index for index, (start, end) in enumerate(context.sentences)
                  if any(request_reach(context.text[start:end], complete=complete) is not None
                         for complete in (True, False)))
    if fired or not context.text:
        return fired
    if requested(context.text, complete=True) or requested(context.text):
        return tuple(range(len(context.sentences)))
    return ()


def _bounded(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= MAX_FORGET_STATEMENT_CHARS:
        return text
    cut = text[:MAX_FORGET_STATEMENT_CHARS]
    return cut[:cut.rfind(" ")] if " " in cut else cut


def to_old_reading(parse: Parse, context: ParseContext) -> tuple[str, ...]:
    """A settled parse as the old reader's own result (`requested`): the statement it asks to
    forget, its asked words, or the sentence when the votes split on the words; nothing for a
    sentence that asks nothing. So the old planner plans from the parse's reading."""
    if not parse.is_request:
        return ()
    words = " ".join(context.words(span) for span in parse.asked) if parse.asked \
        else context.words(parse.sentence)
    statement = _bounded(words)
    return (statement,) if statement else ()


def reading_override(text: str, *, decide: ParseDecider,
                     previous: str = "") -> tuple[str, ...] | None:
    """What a read of ``text`` by the old reader becomes under the parse: None (the old value)
    when no reader fires or any triggered sentence's parse is unsettled; else the statements
    of its settled requests in order, each once."""
    context = ParseContext.of(text, previous)
    sentences = triggered(context)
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


def request_id_of(scope_id: str, evidence_id: str, sentence: Span) -> str:
    """The id of a possible request: one per scope, message and sentence."""
    key = json.dumps([scope_id, evidence_id, sentence.start, sentence.end])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def hidden_record(
    *, scope_id: str, session_id: str | None, evidence_id: str, found: Parse,
    memory_ids: Sequence[str], user_naming_ids: frozenset[str], created_ms: int,
) -> ForgetRequestHiddenV1 | None:
    """The record hiding a sentence's memories from recall after an unsettled parse, or None
    when nothing is hidden: a settled parse, or no memory but ones naming the user (a fact
    naming the user is never hidden or held)."""
    if found.settled:
        return None
    hidden = list(dict.fromkeys(memory for memory in memory_ids
                                 if memory not in user_naming_ids))
    if not hidden:
        return None
    return ForgetRequestHiddenV1(
        request_id=request_id_of(scope_id, evidence_id, found.sentence), scope_id=scope_id,
        session_id=session_id, evidence_id=evidence_id, sentence=found.sentence,
        memory_ids=hidden, decision_id=found.decision_id, state="hidden", created_ms=created_ms)


def answered(record: ForgetRequestHiddenV1, *, forget: bool | None) -> ForgetRequestHiddenV1:
    """A hidden request after the user's answer: forgotten on a yes, released on a no or, with
    ``forget`` None, when the session ends unanswered. An answered record stays as it is."""
    if record.state != "hidden":
        return record
    return record.model_copy(update={"state": "forgotten" if forget else "released"})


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


PARSE_SPEC: Final = Spec(
    decision="forget_parse", prompt_version=PARSE_PROMPT_VERSION, prompt=PARSE_PROMPT,
    prompt_digest=PARSE_PROMPT_DIGEST, schema_id=PARSE_SCHEMA_ID, reply=ParseReplyV1,
    render=_render_vote, read=_read_vote, unsure=UNSURE, per_candidate=False,
    whole_keys=READING_KEYS, max_tokens=PARSE_MAX_TOKENS, timeout_ms=PARSE_TIMEOUT_MS)
"""The parse as a typed decision: every reading key settled on its own by the decide policy."""


def decider(
    *, send: Send, bind: Bind, operation: str, store_version: int,
    recorded: Sequence[DecisionRecordV1] = (),
    on_record: Callable[[DecisionRecordV1], None] | None = None,
) -> ParseDecider:
    """The parse decider over the typed-call envelope: a resumed operation reads its recorded
    votes back (``recorded``) and never asks them again; every decision's record goes to
    ``on_record``."""

    def decide(texts: Mapping[str, str], target: str) -> Reading:
        inputs = Inputs(texts={**texts, TARGET: target})
        votes = next((found for record in recorded
                      if (found := resume(record, PARSE_SPEC, inputs, bind))), ())
        decision = call(PARSE_SPEC, inputs, votes, send=send, bind=bind, operation=operation,
                        store_version=store_version)
        if on_record is not None:
            on_record(decision.record)
        return Reading(values={key: found.value for key, found in decision.outcomes.items()},
                       reasons={key: found.reason for key, found in decision.outcomes.items()},
                       decision_id=decision.decision_id)

    return decide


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


_KEPT: Final = 256
"""Request parses kept per process, so the reads of one request in one prepare ask once."""
_parses: OrderedDict[str, tuple[Parse, ...]] = OrderedDict()
_parses_lock = threading.Lock()
_NAMES: Final[Kind] = "names"
_USER: Final[About] = "user"


def _statement_parses(text: str, store: ParseStore | None, previous: str | None, *,
                      ask: bool) -> tuple[ParseContext, tuple[Parse, ...]] | None:
    """The parses of the sentences the request readers pick in a request text, as a forget by
    statement's prepare made them (kept per request); with ``ask`` they are made when none are
    kept. None when the parse switch is off, the store has no judge sender, no reader picks a
    sentence, or (without ``ask``) none are kept."""
    if not switches().parse or store is None:
        return None
    key = store.bind_content("forget-parse-request", [text, previous or ""])
    context = ParseContext.of(text, previous or "")
    with _parses_lock:
        kept = _parses.get(key)
        if kept is not None:
            _parses.move_to_end(key)
            return context, kept
    send = store.judge_send
    sentences = triggered(context)
    if not ask or send is None or not sentences:
        return None
    decide = decider(send=cast(Send, send), bind=store.bind_content, operation=key,
                     store_version=0)
    found = tuple(parse(sentence, context, decide=decide) for sentence in sentences)
    with _parses_lock:
        _parses[key] = found
        while len(_parses) > _KEPT:
            _parses.popitem(last=False)
    return context, found


def store_override(text: str, store: ParseStore | None,
                   previous: str | None = None) -> tuple[str, ...] | None:
    """The parse's reading of a request text through a hook store, as the old reader's result;
    None (the old reading) when the parse switch is off, the store has no judge sender, no
    reader picks a sentence, or a picked sentence's parse is unsettled."""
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


def _recall_filter(scope_id: str, memory_ids: tuple[str, ...]) -> frozenset[str]:
    """The recall filter: what a hidden request keeps out of a read, while the parse is on."""
    return recall_hide.filter(scope_id, memory_ids) if switches().parse else frozenset()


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


HIDDEN_TTL_MS: Final = 30 * 60 * 1000
"""How long the memories of an unsettled request stay out of recall without an answer."""
MAX_ADD_PARSES: Final = 8
"""Parses of one Add's sentences run at once."""


@dataclass(frozen=True, slots=True)
class _Pending:
    """An unsettled request of an Add whose memories are not committed yet."""

    request_id: str
    scope_id: str
    spans: tuple[tuple[str, int, int], ...]
    """(evidence id, byte start, byte end) of the sentence in its stored message."""
    decision_id: str | None
    created_ms: int


_pending: list[_Pending] = []
_pending_lock = threading.Lock()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _evidence_spans(spans: Sequence[object] | None) -> tuple[tuple[str, int, int], ...]:
    return tuple((span.evidence_id, span.byte_start, span.byte_end) for span in spans or ()
                 if isinstance(span, QuoteSpanV1))


def _add_sentence(index: int, context: ParseContext, decide: ParseDecider,
                  ) -> tuple[Parse, SentenceParse]:
    found = parse(index, context, decide=decide)
    start, end = found.sentence.start, found.sentence.end
    if found.is_request and found.replacement is not None and (
            found.replacement.source == "message" and start < found.replacement.start < end):
        end = found.replacement.start  # what is told after the request is no part of it
    return found, SentenceParse(start, end, refuses=found.settled and found.is_request,
                                hidden=not found.settled, decision_id=found.decision_id)


def _add_parse(request: AddParseInput) -> dict[str, tuple[SentenceParse, ...]] | None:
    """The ``add_parse`` hook: the parse of every sentence a request reader picks in a fresh
    user source. An unsettled sentence's stored message spans wait for the commit
    (`_published`), which hides the memories quoting them."""
    if not switches().parse_add or request.send is None or request.bind is None:
        return None
    bind = request.bind
    jobs: list[tuple[str, ParseContext, int, Callable[[int, int], Sequence[object] | None]]] = []
    for source_id, text, spans in request.sources:
        context = ParseContext.of(text)
        if context.text != text:
            continue  # quote offsets count the source's own characters
        asked = set(asked_sentences(text))
        picked = set(triggered(context)) | {index for index, sentence
                                           in enumerate(context.sentences) if sentence in asked}
        jobs += [(source_id, context, index, spans) for index in sorted(picked)]
    if not jobs:
        return None
    found: dict[str, list[SentenceParse]] = {}
    with ThreadPoolExecutor(max_workers=min(MAX_ADD_PARSES, len(jobs))) as pool:
        futures = [pool.submit(_add_sentence, index, context, decider(
            send=cast(Send, request.send), bind=bind,
            operation=bind("forget-parse-add", [request.scope_id, source_id, context.text]),
            store_version=0)) for source_id, context, index, _ in jobs]
        for (source_id, _, _, spans), future in zip(jobs, futures, strict=True):
            parsed, sentence = future.result()
            found.setdefault(source_id, []).append(sentence)
            if sentence.hidden:
                stored = _evidence_spans(spans(sentence.start, sentence.end))
                if stored:
                    pending = _Pending(
                        request_id_of(request.scope_id, stored[0][0], parsed.sentence),
                        request.scope_id, stored, parsed.decision_id, _now_ms())
                    with _pending_lock:
                        _pending.append(pending)
    return {source_id: tuple(parses) for source_id, parses in found.items()}


def _overlaps(span: Mapping[str, object], stored: tuple[str, int, int]) -> bool:
    evidence, start, end = stored
    low, high = span.get("byte_start"), span.get("byte_end")
    return (span.get("evidence_id") == evidence and isinstance(low, int)
            and isinstance(high, int) and low < end and start < high)


def _published(rows: CommittedRows) -> None:
    """The ``published_listeners`` hook: the new memories that quote an unsettled request's
    sentence are hidden from recall, except a memory naming the user."""
    if not switches().parse_add:
        return
    oldest = _now_ms() - HIDDEN_TTL_MS
    with _pending_lock:
        _pending[:] = [entry for entry in _pending if entry.created_ms >= oldest]
        waiting = [entry for entry in _pending if entry.scope_id == rows.scope_id]
    if not waiting:
        return
    covered: dict[str, list[str]] = {}
    for kind, row in rows.written:
        snapshot = row.get("snapshot")
        if kind != "revision" or row.get("op") != "create" or not isinstance(snapshot, dict):
            continue
        shown = cast(dict[str, Any], snapshot)
        if any(naming.get("entity_id") == USER for naming in shown.get("naming") or ()):
            continue
        quotes = [cast(dict[str, object], span) for span in shown.get("quote_spans") or ()]
        for entry in waiting:
            if any(_overlaps(span, stored) for span in quotes for stored in entry.spans):
                covered.setdefault(entry.request_id, []).append(str(row.get("memory_id")))
    index = recall_hide.active()
    for entry in waiting:
        memories = covered.get(entry.request_id)
        if index is None or not memories:
            continue
        evidence, start, end = entry.spans[0]
        index.apply(ForgetRequestHiddenV1(
            request_id=entry.request_id, scope_id=entry.scope_id, session_id=None,
            evidence_id=evidence, sentence=Span(source="message", start=start, end=end),
            memory_ids=list(dict.fromkeys(memories)), decision_id=entry.decision_id,
            state="hidden", created_ms=entry.created_ms))
        with _pending_lock:
            if entry in _pending:
                _pending.remove(entry)


def install(hooks: object) -> None:
    """Register the parse on the forget hooks: the request reading of a forget by statement,
    the Add side (parse, then hide what an unsettled request's sentence stored) and the recall
    filter of hidden requests. Each reads its switch when it runs."""
    if isinstance(hooks, ForgetHooks):
        hooks.parse_override.append(_or_old(_statement_override))
        hooks.recall_filters.append(_recall_filter)
        hooks.add_parse.append(_or_old(_add_parse))
        hooks.published_listeners.append(_or_old(_published))
        if recall_hide.active() is None:
            recall_hide.activate(recall_hide.HiddenIndex(ttl_ms=HIDDEN_TTL_MS))
