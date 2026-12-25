"""The one envelope every typed model decision goes through.

A decision (`Spec`) shows quoted texts and a list of candidates (`Inputs`). Each vote shows
the candidates under fresh handles in its own seeded order (`Ballot`), so a vote never sees
another vote's handles or order. A reply is read only through the decision's own reader,
which maps handles back to the caller's ids and keeps every quote as offsets, validated as
an exact substring of the text it cites (`Ballot.quote`); no free text of a reply is ever
read. A reply that is not an instance of the decision's strict reply model, or that its
reader refuses, is asked once more with the same input; a second refusal makes the vote
unavailable. The votes are counted by `policy.settle` only, and a decision that does not
agree lands on its safe side (`policy.SAFE_SIDE`).

Every decision ends with a `DecisionRecordV1`, which `call` can also hand over after each
round (``keep``). Votes already recorded for the same input are read back and never asked
again (`call`'s ``votes``). An operation that may stop and run again opens a book for both
(`keeping`), and `call_kept` uses it.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import random
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import count, islice
from typing import TYPE_CHECKING, Final

from quotemem.core.clock import now_ms as clock_now
from quotemem.decide.policy import (
    NO_RULES,
    SAFE_SIDE,
    DecisionKind,
    Reason,
    RuleName,
    last_round,
    settle,
)
from quotemem.decide.records import DecisionRecordV1, OutcomeV1, VoteV1
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.decide.book import Book

DEFAULT_TIMEOUT_MS: Final = 20_000
"""One call's timeout: a decision on the forget path is short."""
MAX_ATTEMPTS: Final = 2
"""Attempts per vote: one retry with the same input after an invalid reply."""
WHOLE: Final = "decision"
"""The one decision key of a decision over its whole input rather than per candidate."""

type Bind = Callable[[str, object], str]
"""The workspace's keyed content binder: (purpose, value) to a digest."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """One offered thing: the caller's stable ``id`` and the texts shown for it."""

    id: str
    fields: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True, slots=True)
class Inputs:
    """What a decision shows: named quoted ``texts`` and the ``candidates``."""

    texts: Mapping[str, str] = field(default_factory=dict[str, str])
    candidates: Sequence[Candidate] = ()


@dataclass(frozen=True, slots=True)
class Span:
    """A validated quote: character offsets into the NFC form of one shown text.

    ``source`` names the text: a key of ``Inputs.texts``, or ``<candidate id>/<field>``.
    """

    source: str
    start: int
    end: int

    def reading(self) -> str:
        """The span as a canonical reading part: offsets only, never text."""
        return f"{self.source}:{self.start}:{self.end}"


def nfc(text: str) -> str:
    """The canonical form quotes are checked against."""
    return unicodedata.normalize("NFC", text)


@dataclass(frozen=True, slots=True)
class Ballot:
    """What one vote shows: its number, its seed, and its handles in shown order.

    Attributes:
        vote: The vote's number, from 1.
        seed: The seed of its order.
        handles: Handle to the caller's candidate id, in the order shown.
    """

    vote: int
    seed: str
    handles: Mapping[str, str]

    def shown(self, inputs: Inputs) -> list[tuple[str, Candidate]]:
        """The candidates as this vote shows them: (handle, candidate) in order."""
        by_id = {candidate.id: candidate for candidate in inputs.candidates}
        return [(handle, by_id[identity]) for handle, identity in self.handles.items()]

    def id(self, handle: str) -> str | None:
        """The caller's id of a handle this vote showed; None for any other handle."""
        return self.handles.get(handle)

    def answered_once(self, handles: Sequence[str]) -> bool:
        """Whether ``handles`` names every handle this vote showed exactly once."""
        return len(handles) == len(set(handles)) and set(handles) == set(self.handles)

    def quote(self, inputs: Inputs, source: str, start: int, end: int,
              text: str) -> Span | None:
        """A quote of a reply, validated: ``text`` must equal the NFC form of the named
        shown text at ``start:end`` (character offsets). A candidate's text is named by
        its handle in this vote (``<handle>/<field>``) and kept under the caller's id.
        None for any other quote."""
        shown = inputs.texts.get(source)
        kept = source
        if shown is None:
            handle, _, name = source.partition("/")
            identity = self.id(handle)
            if identity is None:
                return None
            for candidate in inputs.candidates:
                if candidate.id == identity:
                    shown = candidate.fields.get(name)
            kept = f"{identity}/{name}"
        if shown is None or not text or not 0 <= start < end:
            return None
        canonical = nfc(shown)
        if end > len(canonical) or canonical[start:end] != nfc(text):
            return None
        return Span(kept, start, end)

    def find(self, inputs: Inputs, source: str, text: str) -> Span | None:
        """A quote given by its text alone, validated as `quote` is: its first occurrence
        in the NFC form of the named shown text; None when it does not occur."""
        shown = inputs.texts.get(source)
        if shown is None:
            handle, _, name = source.partition("/")
            identity = self.id(handle)
            shown = next((c.fields.get(name) for c in inputs.candidates
                          if c.id == identity), None)
        if shown is None or not text:
            return None
        start = nfc(shown).find(nfc(text))
        return None if start < 0 else self.quote(inputs, source, start,
                                                 start + len(nfc(text)), text)


@dataclass(frozen=True, slots=True)
class SendRequest:
    """One call of one vote, for the transport the wiring builds over the provider."""

    decision: DecisionKind
    schema_id: str
    prompt_version: str
    prompt_digest: str
    system: str
    user: str
    max_tokens: int
    timeout_ms: int
    vote: int
    attempt: int


@dataclass(frozen=True, slots=True)
class SendReply:
    """A decoded reply and the model the provider reported for it."""

    output: StrictModel
    resolved_model: str


class RefusedReply(StrictModel):
    """The output of a call the provider refused for good: an answer, and no reading."""


type Send = Callable[[SendRequest], SendReply | None]
"""Send one call; None when it gave no reply (unavailable, timed out, refused)."""

type Render = Callable[[Inputs, Ballot], str]
"""The user message of one vote."""

type Read = Callable[[StrictModel, Ballot, Inputs], Mapping[str, str] | None]
"""One reply's readings (decision key to canonical answer); None to refuse it."""


@dataclass(frozen=True, slots=True)
class Spec:
    """One decision: its prompt, its reply model and how a vote is shown and read.

    Attributes:
        decision: Which decision (its safe side is `policy`'s).
        prompt_version: The pinned prompt's version.
        prompt: The system prompt.
        prompt_digest: SHA-256 hex of ``prompt``; `call` refuses a prompt that differs.
        schema_id: The provider output schema of a reply.
        reply: The strict reply model; any other reply is invalid.
        render: Builds one vote's user message.
        read: Reads one reply into readings, ids and offsets only; None refuses it.
        unsure: Readings that mean the votes could not tell.
        counts: Reading to the answer it votes for, for readings that say more than the
            decision asks; any other reading votes for itself.
        scale: The answers by how much they ask for, where a middle answer can decide.
        rules: The vote rule (`policy.RULES`) of a key that has another than the decision's own.
        open: Whether the readings given leave something open that the last round could settle,
            for a decision whose keys do not each need a majority. Without it every key does.
        per_candidate: Decision keys are the candidates' ids; otherwise ``whole_keys``.
        whole_keys: The keys of a decision over its whole input (each settled on its own).
        handle_prefix: The letter of a vote's handles (``m`` gives m1, m2, ...).
        max_tokens: The reply's token cap.
        timeout_ms: One call's timeout.
    """

    decision: DecisionKind
    prompt_version: str
    prompt: str
    prompt_digest: str
    schema_id: str
    reply: type[StrictModel]
    render: Render
    read: Read
    unsure: frozenset[str] = frozenset()
    counts: Mapping[str, str] = field(default_factory=dict[str, str])
    scale: tuple[str, ...] = ()
    rules: Mapping[str, RuleName] = NO_RULES
    open: Callable[[Sequence[Mapping[str, str]], Inputs], bool] | None = None
    per_candidate: bool = True
    whole_keys: tuple[str, ...] = (WHOLE,)
    handle_prefix: str = "m"
    max_tokens: int = 1024
    timeout_ms: int = DEFAULT_TIMEOUT_MS

    def keys(self, inputs: Inputs) -> tuple[str, ...]:
        """The decision keys of an input."""
        if self.per_candidate:
            return tuple(candidate.id for candidate in inputs.candidates)
        return self.whole_keys


@dataclass(frozen=True, slots=True)
class Outcome:
    """How one decision key ended (`OutcomeV1` without the key)."""

    value: str | None
    reason: Reason
    safe_side: str | None


@dataclass(frozen=True, slots=True)
class Decision:
    """A decision's outcomes by key, its record and the calls it made now."""

    outcomes: Mapping[str, Outcome]
    record: DecisionRecordV1
    calls: int
    refused: bool = False
    """Whether the provider answered every call made now with a refusal or an invalid reply:
    asking again changes nothing. False when any call met an outage."""

    @property
    def decision_id(self) -> str:
        """The record's id."""
        return self.record.decision_id


def prompt_digest(prompt: str) -> str:
    """SHA-256 hex of a system prompt."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def input_digest(spec: Spec, inputs: Inputs, bind: Bind) -> str:
    """The keyed digest of everything a decision shows."""
    return bind("decide-input", {
        "decision": spec.decision, "prompt": spec.prompt_digest, "schema": spec.schema_id,
        "texts": dict(sorted(inputs.texts.items())),
        "candidates": [[candidate.id, dict(sorted(candidate.fields.items()))]
                       for candidate in inputs.candidates]})


def ballot(spec: Spec, inputs: Inputs, digest: str, vote: int) -> Ballot:
    """Vote ``vote``'s handles and order: fresh handles over a seeded shuffle."""
    seed = hashlib.sha256(
        f"{spec.prompt_digest}:{spec.decision}:{digest}:{vote}".encode()).hexdigest()[:32]
    order = [candidate.id for candidate in inputs.candidates]
    random.Random(seed).shuffle(order)
    return Ballot(vote, seed, {f"{spec.handle_prefix}{position + 1}": identity
                               for position, identity in enumerate(order)})


def _canonical(readings: Mapping[str, str]) -> str:
    return json.dumps(dict(sorted(readings.items())), ensure_ascii=False,
                      separators=(",", ":"))


def _ask(spec: Spec, inputs: Inputs, vote: Ballot, send: Send, bind: Bind,
         keys: tuple[str, ...]) -> tuple[VoteV1, int, bool]:
    """Ask one vote, retrying once after an invalid reply. Also the calls made and whether
    the provider refused: it answered, and gave no valid reply."""
    message = spec.render(inputs, vote)
    calls = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        calls += 1
        reply = send(SendRequest(
            decision=spec.decision, schema_id=spec.schema_id,
            prompt_version=spec.prompt_version, prompt_digest=spec.prompt_digest,
            system=spec.prompt, user=message, max_tokens=spec.max_tokens,
            timeout_ms=spec.timeout_ms, vote=vote.vote, attempt=attempt))
        if reply is None:
            # No reply is no answer: asking the same again would only repeat the outage.
            return VoteV1(vote=vote.vote, order_seed=vote.seed, retried=attempt > 1), calls, False
        if isinstance(reply.output, RefusedReply):
            return VoteV1(vote=vote.vote, order_seed=vote.seed, retried=attempt > 1), calls, True
        readings = (spec.read(reply.output, vote, inputs)
                    if isinstance(reply.output, spec.reply) else None)
        if readings is not None and set(readings) == set(keys):
            return VoteV1(vote=vote.vote, order_seed=vote.seed, model=reply.resolved_model,
                          reply_digest=bind("decide-reply", _canonical(readings)),
                          readings=dict(sorted(readings.items())),
                          retried=attempt > 1), calls, False
    return VoteV1(vote=vote.vote, order_seed=vote.seed, retried=True), calls, True


def resume(record: DecisionRecordV1 | None, spec: Spec, inputs: Inputs,
           bind: Bind) -> tuple[VoteV1, ...]:
    """The recorded votes a resumed decision reads back: the record's, when it recorded
    this decision of this very input; none otherwise."""
    if record is None or record.decision != spec.decision or (
            record.prompt_digest != spec.prompt_digest
            or record.input_digest != input_digest(spec, inputs, bind)):
        return ()
    return tuple(record.votes)


_BOOK: Final = contextvars.ContextVar[tuple["Book", str] | None]("kept_votes", default=None)


@contextmanager
def keeping(book: Book, scope_id: str) -> Iterator[None]:
    """Keep the votes of every `call_kept` inside in ``book`` under ``scope_id``, and read back
    those an earlier run of the operation left there."""
    token = _BOOK.set((book, scope_id))
    try:
        yield
    finally:
        _BOOK.reset(token)


def call_kept(spec: Spec, inputs: Inputs, *, send: Send, bind: Bind, operation: str,
              store_version: int) -> Decision:
    """Run one decision (`call`) with the votes the operation under way keeps (`keeping`). A
    reading the provider did not give is asked again; a given one never is.

    A page asked twice on purpose has to differ in its ``Inputs``, or its first votes would
    answer for the second ones too.
    """
    held = _BOOK.get()
    if held is None:
        return call(spec, inputs, send=send, bind=bind, operation=operation,
                    store_version=store_version)
    book, scope_id = held
    recorded = resume(book.decision(scope_id, input_digest(spec, inputs, bind)),
                      spec, inputs, bind)
    return call(spec, inputs, [vote for vote in recorded if vote.readings is not None],
                send=send, bind=bind, operation=operation, store_version=store_version,
                keep=lambda record: book.keep_decision(scope_id, record))


def call(spec: Spec, inputs: Inputs, votes: Sequence[VoteV1] = (), *, send: Send,
         bind: Bind, operation: str, store_version: int,
         now_ms: Callable[[], int] | None = None,
         keep: Callable[[DecisionRecordV1], None] | None = None) -> Decision:
    """Run one decision to its outcomes.

    Args:
        spec: The decision.
        inputs: What it shows.
        votes: Votes already recorded for this decision and input (a resumed operation), in
            the order they were asked: they are read back and never asked again; only votes
            its rule still needs are asked, under the lowest numbers none of them has.
        send: The transport of one call.
        bind: The keyed content binder for the digests.
        operation: The operation (plan reference) the record belongs to.
        store_version: The commit sequence the offer was built at.
        now_ms: The clock of ``created_ms``; the wall clock by default.
        keep: Takes the record as it stands after every round asked now, so that a stop
            before the end loses no vote.

    Returns:
        Decision: The outcome of every key, the record and the calls made now.

    Raises:
        ValueError: The prompt differs from its pinned digest, a candidate id repeats, or a
            recorded vote does not fit the decision.
    """
    if prompt_digest(spec.prompt) != spec.prompt_digest:
        raise ValueError("A decision's prompt differs from its pinned digest")
    ids = [candidate.id for candidate in inputs.candidates]
    if len(set(ids)) != len(ids):
        raise ValueError("A decision offers one id twice")
    keys = spec.keys(inputs)
    digest = input_digest(spec, inputs, bind)
    asked: list[VoteV1] = []
    for recorded in votes:
        if any(recorded.vote == vote.vote for vote in asked) or (
                recorded.readings is not None and set(recorded.readings) != set(keys)):
            raise ValueError("A recorded vote does not fit its decision")
        asked.append(recorded)
    calls, refusals = 0, list[bool]()
    clock = now_ms or clock_now
    while True:
        settled = {key: settle(spec.rules.get(key, spec.decision), [
            None if vote.readings is None else spec.counts.get(
                vote.readings[key], vote.readings[key]) for vote in asked],
            spec.unsure, spec.scale) for key in keys}
        outcomes = {key: Outcome(found.value, found.reason,
                                 None if found.reason == "agreed" else SAFE_SIDE[spec.decision])
                    for key, found in settled.items()}
        record = DecisionRecordV1(
            decision_id=bind("decide-decision", [operation, spec.decision, digest]),
            decision=spec.decision, operation=operation, prompt_version=spec.prompt_version,
            prompt_digest=spec.prompt_digest, schema_id=spec.schema_id,
            store_version=store_version, input_digest=digest, offered=ids, votes=asked,
            outcomes=[OutcomeV1(key=key, value=outcome.value,
                                reason=outcome.reason,
                                safe_side=outcome.safe_side)
                      for key, outcome in outcomes.items()],
            created_ms=clock())
        if calls and keep is not None:
            keep(record)
        more = max((found.more for found in settled.values()), default=0)
        if spec.open is not None and (
                last := last_round(spec.decision, [vote.readings for vote in asked])):
            more = last if spec.open(
                [vote.readings for vote in asked if vote.readings is not None], inputs) else 0
        if more == 0:
            return Decision(outcomes, record, calls, refused=bool(refusals) and all(refusals))
        free = (number for number in count(1) if all(vote.vote != number for vote in asked))
        ballots = [ballot(spec, inputs, digest, number) for number in islice(free, more)]
        if more == 1:
            answers = [_ask(spec, inputs, ballots[0], send, bind, keys)]
        else:
            # The votes a rule asks at once are independent: they go out together, each in a
            # copy of the caller's context (its deadline and budget).
            with ThreadPoolExecutor(max_workers=more) as pool:
                futures = [pool.submit(contextvars.copy_context().run, _ask, spec, inputs,
                                       shown, send, bind, keys) for shown in ballots]
                answers = [future.result() for future in futures]
        for vote, made, refused in answers:
            asked.append(vote)
            calls += made
            refusals.append(refused)
