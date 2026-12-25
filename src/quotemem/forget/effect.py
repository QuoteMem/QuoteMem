"""Judge what a forget would take from the person before anything is written.

A plan can be right about what it matched and still take more than was asked:
a current value beside an old one, a memory that only mentions the same name.
This step reads the result, not the request's parse. It sees the person's own
message, the open question it may answer, and each memory as it is now and as
it would be afterwards. Nothing here selects or cuts. It can only stop a write.
"""

from __future__ import annotations

import contextvars
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from importlib.resources import files
from typing import Annotated, Final

from pydantic import Field

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import VOTE_ASKED, VOTE_PART
from quotemem.decide.policy import NO_RULES, SCALE, RuleName, ballot, one_mind
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Inputs,
    Send,
    Spec,
    call_kept,
    prompt_digest,
)
from quotemem.forget.request_record import EffectAnswer
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

EFFECT_SCHEMA_ID: Final = "forget-effect-v1"
MAX_EFFECTS: Final = 12
"""The rows of one page of votes."""
_PAGES_AT_ONCE: Final = 4
_READING: Final = "reading"
"""The number of the page and the rules it is asked by, which no reader is shown: they tell two
readings of the same rows apart (`typed_call.call_kept`)."""
PROMPT: Final = (files("quotemem.forget") / "prompts" / "forget-effect-v1.txt"
                  ).read_text(encoding="utf-8")


@dataclass(frozen=True, slots=True)
class Effect:
    """One current memory the plan would change: its statement now and afterwards.

    ``after`` is None for a memory that would disappear, and the remaining
    statement for one that would only lose words.
    """

    memory_id: str
    now: str = field(repr=False)
    after: str | None = field(default=None, repr=False)
    proven: bool = False
    """The planner proved this cut removes only the statement's own replaced value,
    and that value is the one the request names. Such a cut is asked by construction."""
    about: tuple[str, ...] = field(default=(), repr=False)
    """The name the request says, where this whole memory is told of that person alone and does
    not say it (``StatementForget.who_about``). Never on a piece."""
    line: int | None = None
    """The number of the question's line that makes this change, where the message answers one.
    Lines about two memories can lose the same words: "Elio" of each person called so."""
    page: int = 0
    """Rows of one page are shown together. A row as it stands and the same row without its
    details are kept apart: side by side, the longer one is called partly asked for. Rows read
    again by the same rule stand on a page of another number."""


class EffectRowV1(StrictModel):
    """One closed answer for one offered item."""

    id: Annotated[str, Field(min_length=1, max_length=12), OpaqueIdSpec("local")]
    answer: EffectAnswer


class EffectReplyV1(StrictModel):
    """Every offered item once, in the order shown."""

    items: Annotated[list[EffectRowV1], Field(min_length=1, max_length=MAX_EFFECTS)]


def _render(inputs: Inputs, vote: Ballot) -> str:
    items = [{"id": handle, "now": candidate.fields["now"],
              "after": candidate.fields.get("after"),
             **({"about": json.loads(names)} if (names := candidate.fields.get("about")) else {}),
             **({"line": int(line)} if (line := candidate.fields.get("line")) else {})}
             for handle, candidate in vote.shown(inputs)]
    return json.dumps({"message": inputs.texts["message"],
                       "question": inputs.texts.get("question"),
                       "original": inputs.texts.get("original"), "items": items},
                      ensure_ascii=False, separators=(",", ":"))


def _read(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    if not isinstance(reply, EffectReplyV1):
        return None
    handles = [row.id for row in reply.items]
    if len(set(handles)) != len(handles) or set(handles) != set(vote.handles):
        return None
    return {vote.handles[row.id]: row.answer for row in reply.items}


_SPEC: Final = Spec(
    decision="forget_ask", prompt_version=EFFECT_SCHEMA_ID, prompt=PROMPT,
    prompt_digest=prompt_digest(PROMPT), schema_id=EFFECT_SCHEMA_ID, reply=EffectReplyV1,
    render=_render, read=_read, per_candidate=True, handle_prefix="e",
    max_tokens=1024, timeout_ms=8000, scale=SCALE,
)


def _page(
    texts: Mapping[str, str], effects: Sequence[Effect], send: Send, bind: Bind,
    rules: Mapping[str, RuleName],
) -> dict[str, tuple[EffectAnswer, ...]]:
    """The votes that count for each row of one page (`policy.ballot`), ``()`` for a row that too
    few readers answered: a reader who gave no answer costs his own vote."""
    candidates = [Candidate(effect.memory_id, {
        "now": effect.now, **({} if effect.after is None else {"after": effect.after}),
        **({"about": json.dumps(effect.about, ensure_ascii=False)} if effect.about else {}),
        **({} if effect.line is None else {"line": str(effect.line)})})
        for effect in effects]
    none: dict[str, tuple[EffectAnswer, ...]] = {effect.memory_id: () for effect in effects}
    try:
        decision = call_kept(
            replace(_SPEC, rules=rules),
            Inputs({**texts, _READING: json.dumps([effects[0].page, sorted(set(rules.values()))])},
                   candidates), send=send, bind=bind, store_version=0, operation=bind(
                "decide-operation", [effect.memory_id for effect in effects]))
    except QuoteMemError as exc:
        if exc.code != "provider_unavailable":
            raise
        return none
    readings = [vote.readings for vote in decision.record.votes]
    return {effect.memory_id: ballot(
        [None if reading is None else reading[effect.memory_id] for reading in readings],
        rules.get(effect.memory_id, _SPEC.decision)) for effect in effects}


def judge(message: str, effects: Sequence[Effect], *, send: Send, bind: Bind,
          question: str | None = None, original: str | None = None,
          rules: Mapping[str, RuleName] = NO_RULES) -> Mapping[str, tuple[EffectAnswer, ...]]:
    """What each vote says about each row a forget would take or change.

    The rows of each ``Effect.page`` go in pages of ``MAX_EFFECTS``, asked side by side. A
    page that fails answers only for its own rows.

    Args:
        message: The person's whole message.
        effects: The rows, each under its own id.
        send: The transport of one call.
        bind: The keyed content binder for the digests.
        question: The open question the message may answer.
        original: The request that question was about.
        rules: The vote rule of a row that has another than ``forget_ask``'s, by its id.

    Returns:
        Mapping[str, tuple[EffectAnswer, ...]]: Every vote's answer by row id, in vote order;
            ``()`` for a row no complete vote answered.

    Raises:
        ValueError: Two rows of a page share an id.
        QuoteMemError: Any failure but a provider that cannot answer.
    """
    if not message.strip():
        return {effect.memory_id: () for effect in effects}
    texts = {"message": message} | ({"question": question} if question else {}) | (
        {"original": original} if original else {})
    apart = [[effect for effect in effects if effect.page == page]
             for page in sorted({effect.page for effect in effects})]
    pages = [rows[at:at + MAX_EFFECTS] for rows in apart
             for at in range(0, len(rows), MAX_EFFECTS)]
    if len(pages) < 2:
        return _page(texts, effects, send, bind, rules) if effects else {}
    # Each page runs in a copy of the caller's context: its deadline and its budget.
    with ThreadPoolExecutor(max_workers=min(len(pages), _PAGES_AT_ONCE)) as pool:
        asked = [pool.submit(contextvars.copy_context().run, _page, texts, page, send, bind,
                             rules)
                 for page in pages]
        return {key: votes for page in asked for key, votes in page.result().items()}


def unasked(message: str, effects: Sequence[Effect], *, send: Send, bind: Bind,
            question: str | None = None, original: str | None = None,
            partial: set[str] | None = None) -> tuple[str, ...] | None:
    """The memories whose change the person did not clearly ask for.

    An empty tuple lets the plan run. Every vote must call an item asked (`judge`).
    None means no row got an answer: the caller treats every item as not asked.
    ``partial`` collects the memories some vote calls asked only in part.
    """
    effects = [effect for effect in effects if not effect.proven]
    votes = judge(message, effects, send=send, bind=bind, question=question, original=original)
    if effects and not any(votes.values()):
        return None
    if partial is not None:
        partial.update(key for key, answers in votes.items() if VOTE_PART in answers)
    return tuple(key for key, answers in votes.items() if not one_mind(answers, VOTE_ASKED))


def advertise_effect(request: object) -> dict[str, object]:
    """The strict reply schema as the provider is shown it."""
    del request
    return EffectReplyV1.model_json_schema()


def named_words(statement: str, asked: Sequence[str]) -> str | None:
    """The asked words that stand in a statement word for word, the longest first."""
    low = statement.casefold()
    for words in sorted({w.strip() for w in asked if w.strip()}, key=len, reverse=True):
        if words.casefold() in low and len(words) < len(statement.strip()):
            return words
    return None
