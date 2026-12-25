"""The forget wish over a bounded snapshot, through the typed decision envelope."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from importlib.resources import files
from typing import TYPE_CHECKING, Annotated, Any, Final, cast

from pydantic import Field

from quotemem.core import forget_thinking
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_output import AdvertisedRequest
from quotemem.core.forget_parts import BEARER, RELATION, VALUE, Parts, Wish
from quotemem.core.forget_parts import WHOLE as OPAQUE
from quotemem.core.forget_reword import numbered_change
from quotemem.core.forget_wish import Ballot, Intent, decide_wish
from quotemem.core.statement import token_contained
from quotemem.decide.policy import whole_ballot
from quotemem.decide.records import MAX_OFFERED, MAX_READING_CHARS
from quotemem.decide.typed_call import (
    WHOLE,
    Bind,
    Candidate,
    Inputs,
    Send,
    Spec,
    call,
    call_kept,
    prompt_digest,
)
from quotemem.decide.typed_call import Ballot as Offer
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import ReadQuote, ReadRequest

WISH_SCHEMA_ID: Final = "forget-wish-v1"
_PROMPT: Final = (files("quotemem.forget") / "prompts" / "forget-wish-v1.txt"
                  ).read_text(encoding="utf-8")
_NO_REQUEST: Final = "none"
_REMOVE: Final = "forget"


class WishReplyV1(StrictModel):
    """A vote contains local handles and literal request evidence only."""

    intent: Intent
    targets: Annotated[list[str], Field(max_length=MAX_OFFERED)]
    keep: Annotated[list[str], Field(max_length=MAX_OFFERED)]
    whole: Annotated[list[str], Field(max_length=MAX_OFFERED)]
    values: Annotated[list[Annotated[str, Field(min_length=1, max_length=512)]],
                      Field(max_length=64)]


def readings_for_wish(reading: ReadRequest | None) -> tuple[ReadRequest, ...]:
    """Keep only readings of this authenticated request, never its neighbours."""
    if (reading is None or not reading.settled or reading.kind is None or not reading.asked
            or not reading.context_digest or not reading.sentence.source_digest):
        return ()
    return tuple(replace(reading, asked=v.asked, scope=v.scope, variants=())
                 for v in reading.variants) or (reading,)


def _bound_text(sentence: ReadQuote, quote: ReadQuote) -> str:
    start = quote.byte_start - sentence.byte_start
    end = quote.byte_end - sentence.byte_start
    raw = sentence.text.encode()
    if (quote.source != sentence.source or quote.source_digest != sentence.source_digest
            or not 0 <= start < end <= len(raw) or raw[start:end] != quote.text.encode()):
        raise QuoteMemError("binding_mismatch", "A part reading lost its source")
    return quote.text


def _inputs(request: str, rows: tuple[Parts, ...], readings: tuple[ReadRequest, ...]) -> Inputs:
    texts = {"request": request}
    if readings:
        first = readings[0]
        sentence = first.sentence
        if (request not in (first.statement, sentence.text) or not sentence.text
                or len(sentence.text.encode()) != sentence.byte_end - sentence.byte_start):
            raise QuoteMemError("binding_mismatch", "The wish lost its original request")
        texts["request"] = sentence.text
        options: list[dict[str, object]] = []
        for read in readings:
            if (not readings_for_wish(read) or read.sentence != sentence
                    or read.context_digest != first.context_digest
                    or read.scope_id != first.scope_id
                    or read.identity != first.identity or read.decision_id != first.decision_id):
                raise QuoteMemError("binding_mismatch", "The readings belong to different requests")
            options.append(dict(
                kind=read.kind, about=read.about,
                asked=[_bound_text(sentence, q) for q in read.asked],
                scope=[_bound_text(sentence, q) for q in read.scope],
                replacement=_bound_text(sentence, read.replacement) if read.replacement else None))
        texts["readings"] = json.dumps(options, ensure_ascii=False, separators=(",", ":"))
    bearers: dict[str, int] = {}
    candidates: list[Candidate] = []
    for index, row in enumerate(rows):
        subject = bearers.setdefault(row.bearer, len(bearers))
        for position, p in enumerate(row.parts):
            candidates.append(Candidate(p.id, {
                "fact": str(index), "subject": str(subject), "position": str(position),
                "kind": p.kind, "text": p.text, "value": p.value, "quoted": p.quoted,
                "quoted_value": p.quoted_value,
            }))
    return Inputs(texts, candidates)


def _render(inputs: Inputs, vote: Offer) -> str:
    # Keep each statement in reading order, randomising the order of
    # statements and their local handles independently on every ballot.
    facts: dict[str, list[dict[str, str]]] = {}
    for handle, candidate in vote.shown(inputs):
        fields = candidate.fields
        facts.setdefault(fields["fact"], []).append({"id": handle, **fields})
    parts = [p for fact in facts.values() for p in sorted(fact, key=lambda p: int(p["position"]))]
    shown: dict[str, object] = {
        "request": inputs.texts["request"], "parts": parts,
        "readings": json.loads(inputs.texts.get("readings", "[]"))}
    if message := inputs.texts.get("message"):
        shown["message"] = message
    return json.dumps(shown, ensure_ascii=False, separators=(",", ":"))


def _read(
    reply: StrictModel, vote: Offer, inputs: Inputs, *, complete: bool = False,
    listed: frozenset[str] = frozenset(),
) -> Mapping[str, str] | None:
    if not isinstance(reply, WishReplyV1):
        return None
    ids = [*reply.targets, *reply.keep, *reply.whole]
    if listed and reply.keep and (reply.whole or len(ids) != len(set(ids))
                                  or not set(ids) <= vote.handles.keys()):
        raise QuoteMemError("provider_unavailable", "A list ballot protected a part")
    if len(ids) != len(set(ids)) or not set(ids) <= vote.handles.keys():
        return None
    if reply.intent == _NO_REQUEST and ids:
        return None
    menu = dict(vote.shown(inputs))
    selected = {menu[key].fields["subject"] for key in (*reply.targets, *reply.whole)}
    if reply.intent == _REMOVE and len(selected) > 1:
        # This is a substantive conflict. A formatting retry must not
        # silently turn a different person's matching value into consent.
        raise QuoteMemError("provider_unavailable", "A part vote crossed subjects")
    # A reader can enumerate the predicate and every detail instead
    # of using the bearer as shorthand for the same complete assertion.
    if (complete or listed) and reply.intent == _REMOVE:
        if (reply.keep and not reply.whole
                and any(menu[k].fields["kind"] == RELATION for k in reply.targets)):
            raise QuoteMemError("provider_unavailable", "A predicate vote protected a part")
        anchors = [k for k, c in menu.items() if c.fields["kind"] == BEARER]
        # For one enumerated field the whole shorthand and both value
        # handles agree only when the reader actually names both examples.
        pair = {k for k, c in menu.items() if c.fields["kind"] == VALUE}
        covers = (listed and len(pair) == len(listed) == 2 and len(menu) == 4
                  and any(c.fields["kind"] == RELATION for c in menu.values())
                  and pair == set(reply.targets)
                  and frozenset(map(str.casefold, reply.values)) == listed)
        # An exact list ballot can redundantly use both representations.
        redundant = covers and reply.whole == anchors
        enumerated = not reply.whole and (
            covers or set(reply.targets).union(anchors) == menu.keys())
        if not reply.keep and len(anchors) == 1 and (redundant or enumerated):
            reply = reply.model_copy(update={"targets": [], "whole": anchors})
    whole = {menu[key].fields["fact"] for key in reply.whole}
    if len(whole) != len(reply.whole) or any(
            menu[key].fields["kind"] not in (BEARER, OPAQUE) for key in reply.whole):
        return None
    if any(menu[key].fields["fact"] in whole for key in (*reply.keep, *reply.targets)):
        return None
    if any(menu[key].fields["kind"] in (BEARER, RELATION, OPAQUE)
           for key in reply.targets):
        return None
    request = inputs.texts["request"]
    spans: list[tuple[int, int]] = []
    # Values supplement the handle vote. A reader may copy a value from
    # the memory, but only the user's own words establish an obligation.
    for value in dict.fromkeys(reply.values):
        start = request.find(value)
        if not value.strip() or start < 0:
            continue
        if reply.intent == _NO_REQUEST or request.find(value, start + 1) >= 0:
            return None
        first = len(request[:start].encode())
        spans.append((first, first + len(value.encode())))
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:], strict=False)):
        return None
    selections = [sorted(vote.handles[key] for key in group)
                  for group in (reply.targets, reply.keep, reply.whole)]
    # Persist only plan IDs and byte ranges. The offer never contains a store ID.
    reading = json.dumps([reply.intent, *selections, spans], separators=(",", ":"))
    return {WHOLE: reading} if len(reading) <= MAX_READING_CHARS else None


_SPEC: Final = Spec(
    decision="forget_ask", prompt_version=WISH_SCHEMA_ID, prompt=_PROMPT,
    prompt_digest=prompt_digest(_PROMPT), schema_id=WISH_SCHEMA_ID, reply=WishReplyV1,
    render=_render, read=_read, per_candidate=False, handle_prefix="p",
    max_tokens=2048, timeout_ms=2000,
)


def choose_wish(request: str, rows: tuple[Parts, ...], *, send: Send, bind: Bind,
                readings: tuple[ReadRequest, ...] = (), message: str | None = None,
                listed: frozenset[str] = frozenset()) -> Wish:
    """Read only offered parts. Signal unavailability so the route can use its fallback.

    ``message`` is the whole message the request stands in, shown beside it: it says what
    the request points at. Only the request's own words name a value to remove."""
    if not rows:
        return Wish(targets=(), keep=())
    inputs = _inputs(request, rows, readings)
    if message:
        inputs = replace(inputs, texts={**inputs.texts, "message": message})
    if not inputs.candidates or len(inputs.candidates) > MAX_OFFERED:
        raise QuoteMemError("provider_unavailable", "The part offer is outside the vote bound")
    sources = rows[0].sources
    complete = (len(rows) == 1 and len(sources) == 1 and bool(sources[0][1].strip())
                and sources[0][1] in inputs.texts["request"]
                and all(r.whole and not r.replacement for r in readings))
    timeout = forget_thinking.CALL_MS if forget_thinking.paper() else _SPEC.timeout_ms
    spec = replace(_SPEC, read=partial(_read, complete=complete, listed=listed),
                   timeout_ms=timeout)
    decision = call_kept(spec, inputs, send=send, bind=bind, store_version=0,
                         operation=bind("decide-operation", [r.revision_id for r in rows]))
    ballots: list[Ballot] = []
    for reading in whole_ballot([None if vote.readings is None else vote.readings[WHOLE]
                                 for vote in decision.record.votes]):
        if reading is None:
            # Only a complete named list can use the ordinary settled
            # answer after an abstention. All valid votes still take part,
            # so a single conflicting keep prevents whole selection.
            if listed and decision.outcomes[WHOLE].value is not None:
                continue
            raise QuoteMemError("provider_unavailable", "A part vote was unavailable")
        intent, targets, keep, whole, spans = json.loads(reading)
        ballots.append(Ballot(intent=intent, targets=tuple(targets), keep=tuple(keep),
                              whole=tuple(whole), values=tuple((a, b) for a, b in spans)))
    replacing = (bool(readings) and all(r.replacement and not r.scope for r in readings)
                 or len(rows) == 1 and numbered_change(rows[0].statement, request))
    wish = decide_wish(inputs.texts["request"], rows, ballots, replacing=replacing)
    if complete:
        # A verb stripped of every argument would leave a different fact.
        # Defer to the ordinary planner rather than inferring whole consent.
        details = {p.id for p in rows[0].parts if p.kind not in (BEARER, RELATION, OPAQUE)}
        if (len({v.whole for v in ballots}) > 1 or
                any(not t.whole and details <= set(t.part_ids) for t in wish.targets)):
            raise QuoteMemError("provider_unavailable", "Unresolved complete assertion")
    return wish


_PART: Final = "part"


def _scope(reply: StrictModel, vote: Offer, inputs: Inputs) -> Mapping[str, str] | None:
    """Read only how much of the row a vote asks for, never what to cut."""
    if not isinstance(reply, WishReplyV1):
        return None
    ids = [*reply.targets, *reply.keep, *reply.whole]
    if len(ids) != len(set(ids)) or not set(ids) <= vote.handles.keys():
        return None
    if reply.intent != _REMOVE or reply.whole or not reply.targets:
        return {WHOLE: "[]"}
    # Only the speaker's own words count as naming a value, as in a wish.
    request = inputs.texts["request"]
    named = sorted({value for value in reply.values if value.strip() and value in request})
    reading = json.dumps([_PART, sorted(vote.handles[key] for key in reply.targets), named],
                         ensure_ascii=False, separators=(",", ":"))
    return {WHOLE: reading} if len(reading) <= MAX_READING_CHARS else None


def narrower_parts(request: str, row: Parts, *, send: Send, bind: Bind,
                   readings: tuple[ReadRequest, ...] = ()) -> tuple[str, ...] | None:
    """Which parts of one row do two readers of one mind ask for, when none asks for the row?

    The row may be an unplaced reading, so the answer can place no cut. It only
    says that the request is narrower than the memory. Any whole vote, other
    intent, or two readers naming different parts returns None: a reader can
    list the parts of a whole request one by one, and no two readers list them
    alike.

    The answer is for a detail the request describes without naming it. When
    a reader quotes from the request the very value of a targeted detail, the
    speaker named the thing itself, and what such a request takes is settled
    by its reading before any part is offered.
    """
    inputs = _inputs(request, (row,), readings)
    if not inputs.candidates or len(inputs.candidates) > MAX_OFFERED:
        return None
    # Its readings quote words of the request, so they are not kept.
    decision = call(replace(_SPEC, read=_scope, rules={WHOLE: "forget_beyond"}), inputs,
                    send=send, bind=bind, store_version=0,
                    operation=bind("decide-operation", [row.revision_id]))
    if decision.outcomes[WHOLE].reason == "unavailable":
        return None
    chosen: set[frozenset[str]] = set()
    named: set[str] = set()
    for vote in decision.record.votes:
        if vote.readings is None:
            continue
        kind, *rest = json.loads(vote.readings[WHOLE]) or [""]
        if kind != _PART:
            return None
        ids, values = cast(tuple[list[str], list[str]], rest)
        chosen.add(frozenset(ids))
        named.update(values)
    if len(chosen) != 1:
        return None
    parts = tuple(p for p in row.parts if p.id in next(iter(chosen)))
    for part in parts:
        if part.kind in (BEARER, RELATION):
            continue
        own = [text for text in (part.value, part.quoted_value) if text]
        if any(token_contained(value, text) or token_contained(text, value)
               for value in named for text in own):
            return None
    return tuple(p.id for p in parts) or None


def advertise_wish(request: AdvertisedRequest) -> dict[str, Any]:
    """Limit each reply to the handles of its own shuffled offer."""
    try:
        payload = cast(dict[str, list[dict[str, str]]], json.loads(request.messages[-1].content))
        handles = [p["id"] for p in payload["parts"]]
    except (IndexError, TypeError, KeyError, ValueError):
        raise QuoteMemError("binding_mismatch", "The wish lost its parts") from None
    if not handles or len(set(handles)) != len(handles):
        raise QuoteMemError("binding_mismatch", "The wish lost its handles")
    schema = WishReplyV1.model_json_schema()
    fields = schema["properties"]
    fields["targets"]["items"]["enum"] = handles
    fields["keep"]["items"]["enum"] = handles
    fields["whole"]["items"]["enum"] = handles
    return schema
