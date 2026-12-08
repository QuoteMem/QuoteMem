"""The ask: what a forget request names, as ids over a menu (``forget-ask-v1``).

The menu holds the people, animals, places and things the store knows, each as a card of
ids and stored names; the user is never a menu entry, except for a request about the user's
own names. The decision goes through the typed-call envelope: two votes, two more on a
split; a split, an ``unsure`` kind or an ``ambiguous`` mode answers "which one?", and
nothing is taken on a guess.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from typing import Annotated, Any, Final, Literal, cast, get_args

from pydantic import Field

from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_output import AdvertisedRequest
from quotemem.decide.records import DecisionRecordV1, VoteV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Decision,
    Inputs,
    Send,
    Spec,
    call,
    prompt_digest,
)
from quotemem.forget.closure import RequestKind
from quotemem.forget.placeholders import TieKind, ValueKind
from quotemem.store.metadata import StrictModel

ASK_PROMPT_VERSION: Final = "forget-ask-v1"
ASK_SCHEMA_ID: Final = "forget-ask-reply-v1"
ASK_PROMPT: Final = (files("quotemem.forget") / "prompts" / "forget-ask-v1.txt"
                     ).read_text(encoding="utf-8")
ASK_PROMPT_DIGEST: Final = prompt_digest(ASK_PROMPT)
MAX_MENU: Final = 40
"""Menu entries per ask."""
MAX_NAMES: Final = 8
"""Stored names per card."""
MAX_SAID: Final = 4
"""Stored descriptions per card."""
ASK_KEYS: Final = ("kind", "entities", "mode", "attribute", "tie")
_KINDS: Final = frozenset(get_args(RequestKind.__value__))
_ATTRIBUTES: Final = frozenset(get_args(ValueKind.__value__))
_TIES: Final = frozenset(get_args(TieKind.__value__))

type Mode = Literal["one", "several", "none", "ambiguous"]


class AskReplyV1(StrictModel):
    """One ask vote: the kind, the menu handles meant, the mode and the asked detail."""

    kind: Literal["entity", "names", "tie", "attribute", "value", "fact", "unsure"]
    entities: Annotated[list[Annotated[str, Field(pattern=r"^e[1-9][0-9]?$")]],
                        Field(max_length=MAX_MENU)]
    mode: Mode
    attribute: ValueKind | None
    tie: TieKind | None


@dataclass(frozen=True, slots=True)
class Card:
    """One menu entry, by ids and stored names.

    Attributes:
        entity_id: The entity.
        type: Its type.
        names: Its stored names (name, alias, former and as-written rows).
        tie: The user's current tie to it, when stored.
        memories: How many current memories mention it.
        said: How stored statements describe it, without its name (the recorded spans of
            its tie or description mentions, such as "the user's cat"), at most
            `MAX_SAID`.
    """

    entity_id: str
    type: str
    names: tuple[str, ...]
    tie: TieKind | None
    memories: int
    said: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AskRequest:
    """The request an ask reads: the user's words and the message before them."""

    text: str
    previous: str | None = None


@dataclass(frozen=True, slots=True)
class AskDecision:
    """What the ask settled.

    Attributes:
        outcome: ``asked`` (settled), ``which_one`` (the votes did not settle the referent,
            or it is ambiguous) or ``unclear`` (the kind was not settled).
        kind: The settled kind; None unless ``asked``.
        entities: The settled entity ids.
        attribute: The asked attribute, for ``attribute`` and ``value``.
        tie: The asked tie, for ``tie``.
        candidates: The menu ids to ask "which one?" about.
        decision_id: The ask's `DecisionRecordV1`.
    """

    outcome: Literal["asked", "which_one", "unclear"]
    kind: RequestKind | None
    entities: tuple[str, ...]
    attribute: ValueKind | None
    tie: TieKind | None
    candidates: tuple[str, ...]
    decision_id: str | None


def _render(inputs: Inputs, vote: Ballot) -> str:
    return json.dumps({
        "task": "ask", "request": inputs.texts["request"],
        "previous": inputs.texts.get("previous"),
        "menu": [{"id": handle, "type": candidate.fields["type"],
                  "names": json.loads(candidate.fields["names"]),
                  "tie": candidate.fields.get("tie"),
                  "said": json.loads(candidate.fields.get("said", "[]")),
                  "memories": int(candidate.fields["memories"])}
                 for handle, candidate in vote.shown(inputs)]},
        ensure_ascii=False, separators=(",", ":"))


def _read(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    del inputs
    if not isinstance(reply, AskReplyV1):
        return None
    ids: list[str] = []
    for handle in reply.entities:
        identity = vote.id(handle)
        if identity is None:
            return None
        ids.append(identity)
    if len(set(ids)) != len(ids):
        return None
    return {"kind": reply.kind, "entities": json.dumps(sorted(ids)), "mode": reply.mode,
            "attribute": reply.attribute or "", "tie": reply.tie or ""}


ASK_SPEC: Final = Spec(
    decision="forget_ask", prompt_version=ASK_PROMPT_VERSION, prompt=ASK_PROMPT,
    prompt_digest=ASK_PROMPT_DIGEST, schema_id=ASK_SCHEMA_ID, reply=AskReplyV1,
    render=_render, read=_read, unsure=frozenset({"unsure", "ambiguous"}),
    per_candidate=False, whole_keys=ASK_KEYS, handle_prefix="e", max_tokens=400)


def menu_of(cards: Sequence[Card], user_id: str, *, own_names: bool) -> list[Card]:
    """The menu from nominated cards: each entity once, in order, at most `MAX_MENU`; the
    user only for a request of the user's own names (``own_names``)."""
    seen: set[str] = set()
    menu: list[Card] = []
    for card in cards:
        if card.entity_id in seen or (card.entity_id == user_id and not own_names):
            continue
        seen.add(card.entity_id)
        menu.append(card)
    return menu[:MAX_MENU]


def ask_inputs(menu: Sequence[Card], request: AskRequest) -> Inputs:
    """What the ask shows: the request, the message before it and the menu."""
    texts = {"request": request.text}
    if request.previous is not None:
        texts["previous"] = request.previous
    return Inputs(texts, [Candidate(card.entity_id, {
        "type": card.type, "names": json.dumps(list(card.names[:MAX_NAMES]),
                                               ensure_ascii=False),
        **({"tie": card.tie} if card.tie is not None else {}),
        **({"said": json.dumps(list(card.said[:MAX_SAID]), ensure_ascii=False)}
           if card.said else {}),
        "memories": str(card.memories)}) for card in menu[:MAX_MENU]])


def settled(decision: Decision, menu: Sequence[Card], user_id: str = "user") -> AskDecision:
    """Read an ask decision into ids: a kind or a referent the votes did not settle answers
    "which one?" over the menu (or over the entities a vote named when they agree). The
    user among the entities of anything but a request of the user's own names is contested
    too."""
    outcomes = decision.outcomes
    menu_ids = tuple(card.entity_id for card in menu)
    kind = outcomes["kind"]
    entities = outcomes["entities"]
    mode = outcomes["mode"]
    named = tuple(json.loads(entities.value)) if entities.value is not None else ()
    if kind.value is None:
        # The referents may still be settled: a request parse that names the kinds in doubt
        # lets the planner take the union of their closures (`forget.plan.make`).
        settled_ids = named if entities.value is not None and mode.value is not None else ()
        attribute = outcomes["attribute"].value or ""
        return AskDecision(
            "unclear", None, settled_ids,
            cast(ValueKind, attribute) if attribute in _ATTRIBUTES else None, None,
            menu_ids, decision.decision_id)
    if entities.value is None or mode.value is None:
        return AskDecision("which_one", None, (), None, None, named or menu_ids,
                           decision.decision_id)
    attribute = outcomes["attribute"].value or ""
    tie = outcomes["tie"].value or ""
    if kind.value not in _KINDS or (attribute and attribute not in _ATTRIBUTES) or (
            tie and tie not in _TIES):
        return AskDecision("unclear", None, (), None, None, menu_ids, decision.decision_id)
    if user_id in named and kind.value != "names":
        return AskDecision("which_one", None, (), None, None, named, decision.decision_id)
    return AskDecision(
        "asked", cast(RequestKind, kind.value), named,
        cast(ValueKind, attribute) if attribute else None,
        cast(TieKind, tie) if tie else None, (), decision.decision_id)


def ask(menu: Sequence[Card], request: AskRequest, votes: Sequence[VoteV1] = (), *,
        send: Send, bind: Bind, operation: str, store_version: int,
        user_id: str = "user",
        keep: Callable[[DecisionRecordV1, int], None] | None = None) -> AskDecision:
    """Ask what a request names (module docstring); ``votes`` are the ask's recorded votes
    when the operation resumes; ``keep`` stores the decision's record."""
    decision = call(ASK_SPEC, ask_inputs(menu, request), votes, send=send, bind=bind,
                    operation=operation, store_version=store_version)
    if keep is not None:
        keep(decision.record, decision.calls)
    return settled(decision, menu, user_id)


def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}


def advertise_forget_ask(request: AdvertisedRequest) -> dict[str, Any]:
    """The strict ``forget-ask-reply-v1`` schema of one request: the menu's handles only.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a request that lost its menu.
    """
    try:
        payload = cast(dict[str, object], json.loads(request.messages[-1].content))
        rows = cast(list[dict[str, object]], payload["menu"])
        handles = [str(row["id"]) for row in rows]
    except (IndexError, KeyError, TypeError, ValueError):
        raise QuoteMemError("binding_mismatch", "A forget ask request lost its menu") from None
    if len(set(handles)) != len(handles):
        raise QuoteMemError("binding_mismatch", "A forget ask request repeats a handle")
    entity: dict[str, Any] = (
        {"type": "string", "enum": handles} if handles else {"type": "string", "enum": ["e0"]})
    return _closed({
        "kind": {"type": "string", "enum": sorted(_KINDS | {"unsure"})},
        "entities": {"type": "array", "maxItems": max(len(handles), 0), "items": entity},
        "mode": {"type": "string", "enum": ["one", "several", "none", "ambiguous"]},
        "attribute": {"anyOf": [{"type": "string", "enum": sorted(_ATTRIBUTES)},
                                {"type": "null"}]},
        "tie": {"anyOf": [{"type": "string", "enum": sorted(_TIES)}, {"type": "null"}]},
    })
