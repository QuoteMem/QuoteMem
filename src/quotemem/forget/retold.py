"""Whether a text states a fact the user asked to forget: one question under one vote rule.

What was told before a forget and is stored after it may state the forgotten fact in other
words, and only a reader can tell. It is asked the question that the forget itself asks for such
a target (``core.forget_pick.telling``). Of a fact each text gets one role: the fact itself or a
part of it says ``yes``, every other role ``no``. Of a thing that a request only named each text
tells or does not. The question can also be turned round: whether the forgotten fact says all
that a text does, and there only the whole fact says ``yes``. ``decide.policy`` counts the
readings as ``relearn_tells`` and ``relearn_same``: the first two given decide a text when they
agree, else a majority of up to five does. The other texts of a page, and a reading the provider
did not give, change nothing of a text that is decided.

Each reading is recorded when it is given (``decide.book``), by ids and never by text, so a
check that runs again asks only for what it lacks, and comes to what it came to before. A text
without a majority lacks a reading, and its answer is ``unavailable``: an outage settles nothing.
"""

from __future__ import annotations

import contextvars
import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final, Literal, cast

from quotemem.core.forget_pick import (
    FORGET_PICK_CLASSIFY_SCHEMA_ID,
    FORGET_PICK_TELLS_SCHEMA_ID,
    IDENTITY,
    PART,
    UNRELATED,
    ForgetPickClassifyV1,
    ForgetPickTellsV1,
    Role,
    Stage,
    forget_prompt,
    telling,
)
from quotemem.core.inference import MAX_JUDGE_CONCURRENCY
from quotemem.core.provider_budget import UNREAD_TRIES
from quotemem.decide.book import KeptBook
from quotemem.decide.policy import DecisionKind, settle
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Decision,
    Inputs,
    Send,
    Spec,
    call_kept,
    keeping,
)
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.forget.footprint import Support
    from quotemem.forget.request_record import SupportedV1

type Answer = Literal["yes", "no", "unavailable"]

_KIND: Final[DecisionKind] = "relearn_tells"
_TURNED: Final[DecisionKind] = "relearn_same"
_FACT: Final = "target"
_TEXT: Final = "statement"
_YES: Final = "yes"
_NO: Final = "no"
_WHOLE_FACT: Final[Role] = "same_fact"
SUPPORT: Final = "support"
"""The id of the one text of a `support_page`."""
_TELLS: Final = "tells"
_OTHER: Final = "other"
_COUNTS: Final[Mapping[DecisionKind, Mapping[str, str]]] = {
    _KIND: {_WHOLE_FACT: _YES, PART: _YES, IDENTITY: _NO, UNRELATED: _NO,
            _TELLS: _YES, _OTHER: _NO},
    _TURNED: {_WHOLE_FACT: _YES, PART: _NO, IDENTITY: _NO, UNRELATED: _NO},
}
"""What each answer counts for, by decision."""


@dataclass(frozen=True, slots=True)
class Page:
    """One forgotten fact, as the reader may see it, and the texts asked about, by their ids:
    at most ``MAX_FORGET_CANDIDATES``.

    ``thing`` says that a request only named it, and that the reader sees all of its name. A
    page can be ``turned`` round: then ``fact`` is a text and ``texts`` what it repeats."""

    fact: str = field(repr=False)
    texts: Mapping[str, str] = field(repr=False)
    thing: bool = False
    turned: bool = False


@dataclass(frozen=True, slots=True)
class Retold:
    """What the readings of one text come to.

    Attributes:
        answer: Whether it states the forgotten fact or a part of it.
        whole: The readings call it the whole fact, by the same rule.
        unrelated: The readings call it about something else, by the same rule.
    """

    answer: Answer
    whole: bool = False
    unrelated: bool = False


@dataclass(frozen=True, slots=True)
class Readings:
    """Every page's answers by text id, the calls made now, and the input digest of each page
    that lacks a reading which could still decide a text of it."""

    pages: tuple[Mapping[str, Retold], ...]
    calls: int
    waiting: tuple[str, ...] = ()


def _render(task: Stage, inputs: Inputs, vote: Ballot) -> str:
    return json.dumps({"task": task, "target": inputs.texts[_FACT], "memories": [
        {"id": handle, "statement": candidate.fields[_TEXT]}
        for handle, candidate in vote.shown(inputs)]}, ensure_ascii=False, separators=(",", ":"))


def _read(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    del inputs
    rows = cast(ForgetPickClassifyV1, reply).memories
    if not vote.answered_once([row.id for row in rows]):
        return None
    return {vote.handles[row.id]: row.role for row in rows}


def _read_tells(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    del inputs
    rows = cast(ForgetPickTellsV1, reply).memories
    if not vote.answered_once([row.id for row in rows]):
        return None
    return {vote.handles[row.id]: _TELLS if row.tells else _OTHER for row in rows}


def _spec(page: Page) -> Spec:
    stage = telling(page.thing)
    prompt, version, digest = forget_prompt(stage, page.fact)
    schema, reply, read = (
        (FORGET_PICK_TELLS_SCHEMA_ID, ForgetPickTellsV1, _read_tells) if stage == "tells" else
        (FORGET_PICK_CLASSIFY_SCHEMA_ID, ForgetPickClassifyV1, _read))
    kind = _TURNED if page.turned else _KIND
    return Spec(decision=kind, prompt_version=version, prompt=prompt, prompt_digest=digest,
                schema_id=schema, reply=reply, render=partial(_render, stage), read=read,
                counts=_COUNTS[kind])


def _come_to(record: DecisionRecordV1, text_id: str) -> Retold:
    roles = [None if vote.readings is None else vote.readings[text_id]
             for vote in record.votes]
    answer = next(outcome.value for outcome in record.outcomes if outcome.key == text_id)
    if answer is None:
        return Retold("unavailable")
    # The roles are counted over the readings that decided the answer: a later one was asked
    # for another text of the page.
    kind, counts = record.decision, _COUNTS[record.decision]
    decided = next(taken for taken in range(1, len(roles) + 1) if settle(
        kind, [None if role is None else counts[role] for role in roles[:taken]]).value)
    role = settle(kind, roles[:decided]).value
    return Retold(cast(Answer, answer), whole=role in (_WHOLE_FACT, _TELLS),
                  unrelated=role in (UNRELATED, _OTHER))


def answers(records: Sequence[DecisionRecordV1]) -> dict[str, Retold]:
    """What the readings of a check came to, by text id (`KeptBook.recorded`). A page that
    still waits for a reading came to nothing: it is asked again as it was."""
    found: dict[str, Retold] = {}
    for record in records:
        page = {text_id: _come_to(record, text_id) for text_id in record.offered}
        if record.unread >= UNREAD_TRIES or not _waits(page):
            found.update(page)
    return found


def _waits(page: Mapping[str, Retold]) -> bool:
    return any(found.answer == "unavailable" for found in page.values())


def _ask(
    page: Page, *, send: Send, bind: Bind, operation: str, store_version: int,
) -> Decision:
    inputs = Inputs({_FACT: page.fact}, [
        Candidate(text_id, {_TEXT: text}) for text_id, text in page.texts.items()])
    return call_kept(_spec(page), inputs, send=send, bind=bind, operation=operation,
                     store_version=store_version)


def _at_once(pages: Sequence[Page], ask: Callable[[Page], Decision]) -> list[Decision]:
    """The decisions about the pages, asked at the same time."""
    if not pages:
        return []
    with ThreadPoolExecutor(max_workers=min(len(pages), MAX_JUDGE_CONCURRENCY),
                            thread_name_prefix="quotemem-chat-forget") as pool:
        futures = [pool.submit(contextvars.copy_context().run, ask, page) for page in pages]
        return [future.result() for future in futures]


def supported(checks: Sequence[Support], *, send: Send, bind: Bind) -> tuple[SupportedV1, ...]:
    """The memories that the readers find told whole in what a cut leaves of their citations.
    Their readings stay in the book of the operation under way (``typed_call.keeping``)."""
    def ask(page: Page) -> Decision:
        return _ask(page, send=send, bind=bind, store_version=0,
                    operation=bind("decide-operation", ["support", page.fact]))

    decided = _at_once([support_page(check) for check in checks], ask)
    return tuple(check.found() for check, decision in zip(checks, decided, strict=True)
                 if _come_to(decision.record, SUPPORT).whole)


def support_page(check: Support) -> Page:
    """The question whether what a cut leaves of a memory's citations still tells it whole."""
    return Page(check.claim, {SUPPORT: check.text})


def retold(
    pages: Sequence[Page], *, send: Send, bind: Bind, book: KeptBook, scope_id: str,
    operation: str, store_version: int,
) -> Readings:
    """Ask of each page which of its texts state its forgotten fact.

    Args:
        pages: The questions; they are asked at the same time.
        send: The transport of one reading.
        bind: The keyed content binder for the digests.
        book: Where the readings of the check are recorded and read back, until its caller
            ends it (`KeptBook.finish`).
        scope_id: The user the readings belong to.
        operation: The check they are asked for.
        store_version: The commit sequence the texts were read at.
    """

    def ask(page: Page) -> Decision:
        with keeping(book, scope_id):
            return _ask(page, send=send, bind=bind, operation=operation,
                        store_version=store_version)

    decided = _at_once(pages, ask)
    found = tuple({text_id: _come_to(decision.record, text_id) for text_id in page.texts}
                  for page, decision in zip(pages, decided, strict=True))
    return Readings(found, sum(decision.calls for decision in decided), tuple(
        decision.record.input_digest for page, decision in zip(found, decided, strict=True)
        if _waits(page)))
