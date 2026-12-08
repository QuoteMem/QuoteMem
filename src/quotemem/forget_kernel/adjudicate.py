"""Adjudication of a forget's general hits, before the forget takes effect.

A general hit is a needle (a forgotten name or word) found in a row that the forget keeps.
It is either cleared or kept as a remain, in this order:

1. **Reused**: a judgment of the same row at the same commit sequence, for the same needle
   and prompt, is read back (`AdjudicationV1` keyed by ``row@commit_seq``).
2. **Record clear**: the row is anchored, by the entity ids the extraction stored for it,
   to another entity that holds the needle as one of its name rows (a stored namesake) and
   that is neither merged with nor held apart from a forgotten entity; the row is not
   anchored to a forgotten entity; and the forget's pick did not judge the row as a
   candidate about it. A binding no extraction stored never clears.
3. **Masked judge**: every view of the needle is replaced by the same placeholder in the
   references and in the row's text, and the judge is asked whether the row says about
   the placeholder what a reference says, or speaks of the same one. A request that would
   still show a view of the needle is never sent. Only a unanimous ``no`` clears; ``yes``,
   a split or an unavailable judge keeps the hit (``unchecked`` when unavailable).

Everything runs in ``prejudge``, after the forget is armed and before it is applied. After
the apply nothing is sent: a hit seen then is a remain.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from typing import Annotated, Final, Literal, Protocol, cast

from pydantic import Field

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_pick import FORGET_PICK_TELLS_SCHEMA_ID, ForgetPickTellsV1
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Decision,
    Inputs,
    Send,
    Spec,
    ballot,
    call,
    input_digest,
    prompt_digest,
    resume,
)
from quotemem.store.metadata import StrictModel

ADJUDICATION_KIND: Final = "adjudication"
"""The artifact kind of `AdjudicationV1`."""
MASKED_PROMPT_VERSION: Final = "forget-masked-judge-v1"
MASKED_PROMPT: Final = (files("quotemem.forget_kernel") / "prompts" / "masked-judge-v1.txt"
                        ).read_text(encoding="utf-8")
MASKED_PROMPT_DIGEST: Final = prompt_digest(MASKED_PROMPT)
PLACEHOLDER: Final = "[X]"
"""What every view of the adjudicated needle becomes in a request."""
HIDDEN: Final = "[S]"
"""What every view of another masked needle becomes in a request."""
MAX_ROWS_PER_CALL: Final = 10
"""Rows per request: the judge's reply schema answers at most ten ids."""

# The closed codes this module compares and writes (its records' Literal values).
OFF: Final = "off"
AGREED: Final = "agreed"
NO: Final = "no"
UNAVAILABLE: Final = "unavailable"
UNCHECKED: Final = "unchecked"
FORM: Final = "form"
REMAIN: Final = "remain"
ITEM: Final = "item"
REVISION: Final = "revision"
ACTIVE: Final = "active"

type Mode = Literal["off", "shadow", "on"]
type How = Literal["record", "judge", "after_apply", "unsent"]


class AdjudicationV1(StrictModel):
    """One general hit's adjudication (artifact ``adjudication``), ids only.

    Attributes:
        plan: The forget plan it belongs to.
        row: The row reference the hit is in.
        seq: The row's commit sequence when it was judged; the judgment is reused while
            the row's sequence is unchanged.
        needle_id: The needle that hit.
        outcome: ``clear`` or ``remain``.
        how: ``record`` (cleared by the stored anchors), ``judge`` (the masked judge),
            ``after_apply`` (seen after the forget took effect: never sent) or ``unsent``
            (a view of the needle would have shown: never sent).
        remain_kind: ``form`` for a remain the judge kept or that was never judged,
            ``unchecked`` when the judge was unavailable; None when cleared.
        decision_id: The masked judge's `DecisionRecordV1`; None without a call.
        prompt_digest: The masked prompt's digest; None without a call.
    """

    plan: Annotated[str, Field(min_length=1, max_length=256)]
    row: Annotated[str, Field(min_length=1, max_length=256)]
    seq: Annotated[int, Field(ge=0)]
    needle_id: Annotated[str, Field(min_length=1, max_length=128)]
    outcome: Literal["clear", "remain"]
    how: How
    remain_kind: Literal["form", "unchecked"] | None = None
    decision_id: Annotated[str | None, Field(max_length=128)] = None
    prompt_digest: Annotated[str | None, Field(pattern=r"^[0-9a-f]{64}$")] = None


class GHit(Protocol):
    """What adjudication reads of a kernel hit."""

    @property
    def needle_id(self) -> str: ...

    @property
    def row(self) -> str: ...

    @property
    def seq(self) -> int: ...


class Masker(Protocol):
    """The kernel's needle views, applied to outgoing text."""

    def mask(self, text: str, needle_ids: Sequence[str], placeholder: str) -> str:
        """``text`` with every view of the named needles replaced by ``placeholder``."""
        ...

    def shows(self, text: str, needle_ids: Sequence[str]) -> bool:
        """Whether any view of a named needle still occurs in ``text``."""
        ...


class AdjudicationContext(Protocol):
    """What one forget's adjudication reads, built by the wiring from the prejudge input.

    ``anchors`` must return the entity ids the extraction stored for a row (its entity and
    about-entity ids), never an annotate binding.
    """

    @property
    def mode(self) -> Mode: ...

    @property
    def plan(self) -> str: ...

    @property
    def store_version(self) -> int: ...

    @property
    def applied(self) -> bool:
        """The forget already took effect (past the apply point)."""
        ...

    @property
    def forgotten(self) -> frozenset[str]:
        """The forgotten entities and every entity merged with or held apart from them."""
        ...

    @property
    def pick_rows(self) -> frozenset[str]:
        """The rows the forget's pick judged as candidates about the forgotten facts."""
        ...

    @property
    def masked(self) -> tuple[str, ...]:
        """Every other name, value and secret needle of the plan: masked in every request
        as `HIDDEN`. (Statement and span needles are the references themselves.)"""
        ...

    @property
    def masker(self) -> Masker: ...

    def references(self) -> Sequence[str]:
        """The forgotten facts as the prepare read them (readable before the apply point)."""
        ...

    def text(self, row: str, seq: int) -> str | None:
        """The row's readable text at that sequence; None when it cannot be read."""
        ...

    def anchors(self, row: str) -> frozenset[str]:
        """The entity ids the extraction stored for the row."""
        ...

    def namesake(self, entity_id: str, needle_id: str) -> bool:
        """Whether the entity holds the needle's exact bytes as one of its name rows."""
        ...

    def reused(self, row: str, seq: int, needle_id: str) -> AdjudicationV1 | None:
        """A judgment stored for the same row, sequence, needle and prompt."""
        ...

    def recorded(self, input_digest: str) -> DecisionRecordV1 | None:
        """The masked judge's record of this plan for that input digest (a resumed
        operation); None when there is none."""
        ...

    @property
    def send(self) -> Send:
        """The transport of one call (the judge's provider, thinking off)."""
        ...

    @property
    def bind(self) -> Bind:
        """The workspace's keyed content binder."""
        ...

    def keep(self, record: DecisionRecordV1, calls: int) -> None:
        """Store a decision's record (artifact ``decision_record``) and count its calls."""
        ...


def record_clears(ctx: AdjudicationContext, hit: GHit) -> bool:
    """Whether a hit is cleared by the stored anchors alone (module docstring, step 2)."""
    anchors = ctx.anchors(hit.row)
    if not anchors or anchors & ctx.forgotten or hit.row in ctx.pick_rows:
        return False
    return any(ctx.namesake(entity, hit.needle_id) for entity in sorted(anchors))


def _render(inputs: Inputs, vote: Ballot) -> str:
    references = [inputs.texts[key] for key in sorted(inputs.texts)]
    return json.dumps({"task": "masked", "references": references, "memories": [
        {"id": handle, "statement": candidate.fields["statement"]}
        for handle, candidate in vote.shown(inputs)]},
        ensure_ascii=False, separators=(",", ":"))


def _read(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    del inputs
    if not isinstance(reply, ForgetPickTellsV1):
        return None
    handles = [row.id for row in reply.memories]
    if handles != list(vote.handles):
        # Out of the given order or naming another id: the vote answered nothing.
        return None
    readings: dict[str, str] = {}
    for row in reply.memories:
        identity = vote.id(row.id)
        if identity is None:
            return None
        readings[identity] = "yes" if row.tells else "no"
    return readings


MASKED_SPEC: Final = Spec(
    decision="masked_judge", prompt_version=MASKED_PROMPT_VERSION, prompt=MASKED_PROMPT,
    prompt_digest=MASKED_PROMPT_DIGEST, schema_id=FORGET_PICK_TELLS_SCHEMA_ID,
    reply=ForgetPickTellsV1, render=_render, read=_read, max_tokens=512)


def _result(ctx: AdjudicationContext, hit: GHit, how: How, *, clear: bool = False,
            kind: Literal["form", "unchecked"] | None = FORM,
            decision: Decision | None = None) -> AdjudicationV1:
    return AdjudicationV1(
        plan=ctx.plan, row=hit.row, seq=hit.seq, needle_id=hit.needle_id,
        outcome="clear" if clear else "remain", how=how, remain_kind=None if clear else kind,
        decision_id=None if decision is None else decision.decision_id,
        prompt_digest=None if decision is None else MASKED_PROMPT_DIGEST)


def prejudge(ctx: AdjudicationContext, hits: Sequence[GHit]) -> list[AdjudicationV1]:
    """Adjudicate a forget's general hits (module docstring), in hit order.

    Off: nothing, and no call. After the apply: every hit not reused is a remain, and no
    call is made. Each decision's record goes to ``ctx.keep``.
    """
    if ctx.mode == OFF or not hits:
        return []
    send, bind = ctx.send, ctx.bind
    results: dict[int, AdjudicationV1] = {}
    asked: dict[str, list[int]] = {}
    for index, hit in enumerate(hits):
        reused = ctx.reused(hit.row, hit.seq, hit.needle_id)
        if reused is not None:
            results[index] = reused
        elif ctx.applied:
            results[index] = _result(ctx, hit, "after_apply")
        elif record_clears(ctx, hit):
            results[index] = _result(ctx, hit, "record", clear=True)
        else:
            asked.setdefault(hit.needle_id, []).append(index)
    for needle_id, indexes in sorted(asked.items()):
        shown = (needle_id, *ctx.masked)

        def masked(text: str, needle: str = needle_id) -> str:
            hidden = ctx.masker.mask(text, (needle,), PLACEHOLDER)
            return ctx.masker.mask(hidden, ctx.masked, HIDDEN) if ctx.masked else hidden

        texts = {f"r{number + 1}": masked(reference)
                 for number, reference in enumerate(ctx.references())}
        rows: dict[str, list[int]] = {}
        for index in indexes:
            rows.setdefault(f"{hits[index].row}@{hits[index].seq}", []).append(index)
        candidates: list[Candidate] = []
        for key, members in rows.items():
            hit = hits[members[0]]
            found = ctx.text(hit.row, hit.seq)
            if found is None:
                for index in members:
                    results[index] = _result(ctx, hits[index], "unsent")
                continue
            candidates.append(Candidate(key, {"statement": masked(found)}))
        for start in range(0, len(candidates), MAX_ROWS_PER_CALL):
            chunk = candidates[start:start + MAX_ROWS_PER_CALL]
            inputs = Inputs(texts, chunk)
            digest = input_digest(MASKED_SPEC, inputs, bind)
            message = MASKED_SPEC.render(inputs, ballot(MASKED_SPEC, inputs, digest, 1))
            if not texts or ctx.masker.shows(message, shown):
                # Nothing is sent while a view of a masked needle still shows.
                for candidate in chunk:
                    for index in rows[candidate.id]:
                        results[index] = _result(ctx, hits[index], "unsent")
                continue
            recorded = ctx.recorded(digest)
            decision = call(MASKED_SPEC, inputs, resume(recorded, MASKED_SPEC, inputs, bind),
                            send=send, bind=bind, operation=ctx.plan,
                            store_version=ctx.store_version)
            ctx.keep(decision.record, decision.calls)
            for candidate in chunk:
                outcome = decision.outcomes[candidate.id]
                for index in rows[candidate.id]:
                    if outcome.reason == AGREED and outcome.value == NO:
                        results[index] = _result(ctx, hits[index], "judge", clear=True,
                                                 decision=decision)
                    else:
                        results[index] = _result(
                            ctx, hits[index], "judge", decision=decision,
                            kind=UNCHECKED if outcome.reason == UNAVAILABLE else FORM)
    return [results[index] for index in range(len(hits))]


# The forget sequence's prejudge hook ----------------------------------------------------------
class HookMasker(Protocol):
    """What adjudication uses of the masker the kernel's arm hook returns."""

    def mask_for(self, row_ref: str, text: str, needle_id: str) -> str:
        """``text`` with every view of the needle as `PLACEHOLDER` and of the plan's other
        needles as `HIDDEN`."""
        ...

    def shows(self, text: str) -> bool:
        """Whether a view of any of the plan's needles still occurs in ``text``."""
        ...

    def matches(self, needle_id: str, text: str) -> bool:
        """Whether the needle's bytes equal ``text`` under the kernel's fold."""
        ...


class HookTake(Protocol):
    @property
    def memory_id(self) -> str: ...

    @property
    def revision_id(self) -> str | None: ...

    @property
    def statement_revision_id(self) -> str | None: ...


class HookFacts(Protocol):
    @property
    def scope_id(self) -> str: ...

    @property
    def plan_ref(self) -> str: ...

    @property
    def take(self) -> Sequence[HookTake]: ...


class HookHit(Protocol):
    @property
    def needle_id(self) -> str: ...

    @property
    def row_ref(self) -> str: ...

    @property
    def row_seq(self) -> int: ...


class RowReader(Protocol):
    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, object] | None]:
        ...


class RecordBook(Protocol):
    """Where a plan's adjudications and decision records are kept."""

    def adjudications(self, scope_id: str, plan_ref: str) -> Sequence[AdjudicationV1]: ...

    def keep_adjudications(self, scope_id: str, plan_ref: str,
                           found: Sequence[AdjudicationV1]) -> None: ...

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None: ...

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None: ...


@dataclass(frozen=True, slots=True)
class _HitView:
    needle_id: str
    row: str
    seq: int


class _Masking:
    """`Masker` over the kernel's masker: one needle as `PLACEHOLDER`, the others as
    `HIDDEN`, in one pass. Without the kernel's methods it masks nothing and reports every
    text as still showing, so nothing is sent."""

    def __init__(self, masker: object | None) -> None:
        self._masker = masker

    def mask(self, text: str, needle_ids: Sequence[str], placeholder: str) -> str:
        mask_for = getattr(self._masker, "mask_for", None)
        if placeholder != PLACEHOLDER or not needle_ids or not callable(mask_for):
            return text
        return str(mask_for("", text, needle_ids[0]))

    def shows(self, text: str, needle_ids: Sequence[str]) -> bool:
        del needle_ids
        shows = getattr(self._masker, "shows", None)
        return True if not callable(shows) else bool(shows(text))

    def matches(self, needle_id: str, text: str) -> bool:
        matches = getattr(self._masker, "matches", None)
        return False if not callable(matches) else bool(matches(needle_id, text))


def _snapshot(row: Mapping[str, object] | None) -> Mapping[str, object] | None:
    if row is None:
        return None
    snapshot = row.get("snapshot")
    return cast(Mapping[str, object], snapshot) if isinstance(snapshot, Mapping) else None


def read_revision(rows: RowReader, row: str, seq: int | None) -> Mapping[str, object] | None:
    """The revision a row ref reads: a memory head (``item``, the item row at ``seq``) reads
    its current revision; an earlier version (``revision``) reads itself at ``seq``. None for
    any other table or another sequence (``seq`` None: any)."""
    table, _, object_id = row.partition(":")
    if table == ITEM:
        head = rows.get_rows(ITEM, [object_id])[0]
        if head is None or (seq is not None and head.get("commit_seq") != seq):
            return None
        current = head.get("current_revision_id")
        return rows.get_rows("revision", [current])[0] if isinstance(current, str) else None
    if table != REVISION:
        return None
    found = rows.get_rows("revision", [object_id])[0]
    if found is None or (seq is not None and found.get("commit_seq") != seq):
        return None
    return found


def read_statement(rows: RowReader, row: str, seq: int | None) -> str | None:
    """The readable statement of a row ref at ``seq``; None when it cannot be read."""
    snapshot = _snapshot(read_revision(rows, row, seq))
    statement = None if snapshot is None else snapshot.get("statement")
    return statement if isinstance(statement, str) and statement else None


class HookAdjudication:
    """`AdjudicationContext` over the forget sequence's prejudge input.

    Rows are read as ``<table>:<object id>``: ``item`` (a memory head; its current revision
    is read) or ``revision`` (an earlier version); a row whose commit sequence is not the hit's
    is not read (the hit stays a remain). References are the statements of the plan's taken
    revisions, read before the apply. Anchors are the extraction's stored entity and
    about-entity ids.
    """

    def __init__(self, *, mode: Mode, scope_id: str, plan_ref: str, store_version: int,
                 applied: bool, forgotten: Sequence[str], pick_rows: Sequence[str],
                 takes: Sequence[HookTake], masker: object | None, rows: RowReader,
                 book: RecordBook, names: Callable[[str], Sequence[str]], send: Send,
                 bind: Bind) -> None:
        self._mode: Mode = mode
        self._scope = scope_id
        self._plan = plan_ref
        self._version = store_version
        self._applied = applied
        self._forgotten = frozenset(forgotten)
        self._picks = frozenset(pick_rows)
        self._takes = tuple(takes)
        self._masking = _Masking(masker)
        self._rows = rows
        self._book = book
        self._names = names
        self._send = send
        self._bind = bind
        self._known = {(a.row, a.seq, a.needle_id): a
                       for a in book.adjudications(scope_id, plan_ref)
                       if a.prompt_digest in (None, MASKED_PROMPT_DIGEST)}
        self._calls = 0

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def plan(self) -> str:
        return self._plan

    @property
    def store_version(self) -> int:
        return self._version

    @property
    def applied(self) -> bool:
        return self._applied

    @property
    def forgotten(self) -> frozenset[str]:
        return self._forgotten

    @property
    def pick_rows(self) -> frozenset[str]:
        return self._picks

    @property
    def masked(self) -> tuple[str, ...]:
        return ()

    @property
    def masker(self) -> Masker:
        return self._masking

    @property
    def send(self) -> Send:
        return self._send

    @property
    def bind(self) -> Bind:
        return self._bind

    @property
    def calls(self) -> int:
        """The provider calls this adjudication made."""
        return self._calls

    def references(self) -> Sequence[str]:
        ids = [take.statement_revision_id or take.revision_id for take in self._takes]
        found: list[str] = []
        for row in self._rows.get_rows("revision", [i for i in ids if i]):
            snapshot = _snapshot(row)
            statement = None if snapshot is None else snapshot.get("statement")
            if isinstance(statement, str) and statement:
                found.append(statement)
        return found

    def _revision(self, row: str, seq: int | None) -> Mapping[str, object] | None:
        return read_revision(self._rows, row, seq)

    def text(self, row: str, seq: int) -> str | None:
        return read_statement(self._rows, row, seq)

    def anchors(self, row: str) -> frozenset[str]:
        snapshot = _snapshot(self._revision(row, None))
        if snapshot is None:
            return frozenset()
        about = snapshot.get("about_entity_ids")
        primary = snapshot.get("entity_id")
        ids = [primary] if isinstance(primary, str) and primary else []
        if isinstance(about, list):
            ids += [str(entity) for entity in cast(list[object], about)]
        return frozenset(ids)

    def namesake(self, entity_id: str, needle_id: str) -> bool:
        return any(self._masking.matches(needle_id, name) for name in self._names(entity_id))

    def reused(self, row: str, seq: int, needle_id: str) -> AdjudicationV1 | None:
        return self._known.get((row, seq, needle_id))

    def recorded(self, input_digest: str) -> DecisionRecordV1 | None:
        return self._book.decision(self._scope, input_digest)

    def keep(self, record: DecisionRecordV1, calls: int) -> None:
        self._book.keep_decision(self._scope, record)
        self._calls += calls


def adjudicate_hits(ctx: HookAdjudication, hits: Sequence[HookHit],
                    book: RecordBook, scope_id: str) -> list[AdjudicationV1]:
    """Adjudicate the kernel's general hits for the prejudge hook and keep the results for the
    confirm (`lookup`)."""
    found = prejudge(ctx, [_HitView(hit.needle_id, hit.row_ref, hit.row_seq) for hit in hits])
    if found:
        book.keep_adjudications(scope_id, ctx.plan, found)
    return found


def lookup(book: RecordBook, scope_id: str, plan_ref: str,
           ) -> dict[tuple[str, int, str], AdjudicationV1]:
    """A plan's adjudications by (row ref, row seq, needle id), for the kernel's confirm."""
    return {(a.row, a.seq, a.needle_id): a for a in book.adjudications(scope_id, plan_ref)}


ADJUDICATION_FAMILY: Final = "forget_adjudication:"
DECISION_FAMILY: Final = "forget_decision:"
MAX_KEPT_ADJUDICATIONS: Final = 4096


class AdjudicationListV1(StrictModel):
    """A plan's adjudications, as one Control (``forget_adjudication:{scope}:{plan}``)."""

    items: Annotated[list[AdjudicationV1], Field(max_length=MAX_KEPT_ADJUDICATIONS)] = []


class ControlStore(Protocol):
    """The Control reads and writes of the hook store."""

    def read_control(self, key: str) -> Mapping[str, object] | None: ...

    def write_control(self, key: str, value: StrictModel) -> None: ...


def _value(control: Mapping[str, object] | None) -> object | None:
    return None if control is None else control.get("value")


class ControlBook:
    """`RecordBook` over Controls: a plan's adjudications under
    ``forget_adjudication:{scope}:{plan}`` and each decision record under
    ``forget_decision:{scope}:{input digest}``."""

    def __init__(self, store: ControlStore) -> None:
        self._store = store

    def adjudications(self, scope_id: str, plan_ref: str) -> Sequence[AdjudicationV1]:
        found = _value(self._store.read_control(f"{ADJUDICATION_FAMILY}{scope_id}:{plan_ref}"))
        if found is None:
            return ()
        try:
            return tuple(AdjudicationListV1.model_validate(found).items)
        except ValueError:
            return ()  # an undecodable record is asked again, before the apply

    def keep_adjudications(self, scope_id: str, plan_ref: str,
                           found: Sequence[AdjudicationV1]) -> None:
        kept = {(a.row, a.seq, a.needle_id): a for a in self.adjudications(scope_id, plan_ref)}
        kept.update({(a.row, a.seq, a.needle_id): a for a in found})
        items = list(kept.values())[-MAX_KEPT_ADJUDICATIONS:]
        self._store.write_control(f"{ADJUDICATION_FAMILY}{scope_id}:{plan_ref}",
                                  AdjudicationListV1(items=items))

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None:
        found = _value(self._store.read_control(f"{DECISION_FAMILY}{scope_id}:{input_digest}"))
        if found is None:
            return None
        try:
            return DecisionRecordV1.model_validate(found)
        except ValueError:
            return None

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None:
        self._store.write_control(f"{DECISION_FAMILY}{scope_id}:{record.input_digest}", record)


_KEPT: dict[str, object] = {}
"""Records a store refused to keep, in this process (`KeptBook`)."""


class KeptBook(ControlBook):
    """`ControlBook` that keeps a record in this process when the store refuses the Control (its
    family not registered): the records then last as long as the process, so the kernel's
    confirm in the same process still reads them, and a resumed confirm in another process
    asks again, before the apply."""

    def adjudications(self, scope_id: str, plan_ref: str) -> Sequence[AdjudicationV1]:
        kept = _KEPT.get(f"{ADJUDICATION_FAMILY}{scope_id}:{plan_ref}")
        if isinstance(kept, AdjudicationListV1):
            return tuple(kept.items)
        return super().adjudications(scope_id, plan_ref)

    def keep_adjudications(self, scope_id: str, plan_ref: str,
                           found: Sequence[AdjudicationV1]) -> None:
        try:
            super().keep_adjudications(scope_id, plan_ref, found)
        except QuoteMemError:
            kept = {(a.row, a.seq, a.needle_id): a
                    for a in self.adjudications(scope_id, plan_ref)}
            kept.update({(a.row, a.seq, a.needle_id): a for a in found})
            _KEPT[f"{ADJUDICATION_FAMILY}{scope_id}:{plan_ref}"] = AdjudicationListV1(
                items=list(kept.values())[-MAX_KEPT_ADJUDICATIONS:])

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None:
        kept = _KEPT.get(f"{DECISION_FAMILY}{scope_id}:{input_digest}")
        if isinstance(kept, DecisionRecordV1):
            return kept
        return super().decision(scope_id, input_digest)

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None:
        try:
            super().keep_decision(scope_id, record)
        except QuoteMemError:
            _KEPT[f"{DECISION_FAMILY}{scope_id}:{record.input_digest}"] = record
