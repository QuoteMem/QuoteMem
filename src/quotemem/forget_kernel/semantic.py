"""The semantic check of a forget, before it takes effect: kept rows that restate a
forgotten fact without sharing a needle.

References are the forgotten facts the prepare recorded, with the vectors it read for them
(no new embedding call). Candidates are, for each reference, the general hits adjudication
kept as remains, the nearest current rows by those recorded vectors (`NEIGHBOURS`), and
every row written between the prepare's read and the arm. The forget judge (its ``tells``
prompt, unchanged) reads them unmasked, as the prepare already sent them: two votes, and
any ``states`` vote, a split or an unavailable judge keeps the row as a remain
(``paraphrase``, or ``unchecked`` when unavailable).

It runs in ``prejudge``, after the arm and before the apply. After the apply it sends
nothing and answers no remain of its own.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol, cast

from quotemem.core.forget_pick import (
    FORGET_PICK_TELLS_SCHEMA_ID,
    FORGET_TELLS_PROMPT,
    FORGET_TELLS_PROMPT_DIGEST,
    FORGET_TELLS_PROMPT_VERSION,
    MAX_FORGET_CANDIDATES,
    ForgetPickTellsV1,
)
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Inputs,
    Send,
    Spec,
    call,
    input_digest,
    resume,
)
from quotemem.forget_kernel.adjudicate import (
    ACTIVE,
    AGREED,
    ITEM,
    NO,
    OFF,
    REVISION,
    UNAVAILABLE,
    UNCHECKED,
    HookTake,
    RecordBook,
    RowReader,
    read_statement,
)
from quotemem.store.metadata import StrictModel

NEIGHBOURS: Final = 16
"""Nearest current rows per reference, by the prepare's recorded vectors."""

type Mode = Literal["off", "shadow", "on"]
_PARAPHRASE: Final = "paraphrase"
_ITEM_TABLES: Final = frozenset({ITEM, REVISION})


@dataclass(frozen=True, slots=True)
class Remain:
    """A kept row the check found restating a forgotten fact, by ids only.

    Attributes:
        row: The row reference.
        seq: Its commit sequence when judged.
        kind: ``paraphrase`` (a vote said it states the fact, or the votes split) or
            ``unchecked`` (the judge was unavailable).
        decision_id: The judge's `DecisionRecordV1`.
    """

    row: str
    seq: int
    kind: Literal["paraphrase", "unchecked"]
    decision_id: str


@dataclass(frozen=True, slots=True)
class Reference:
    """One forgotten fact: its text as the prepare read it and its recorded vector."""

    text: str
    vector: Sequence[float] | None


class SemanticContext(Protocol):
    """What one forget's semantic check reads, built by the wiring."""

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

    def references(self) -> Sequence[Reference]: ...

    def remains(self) -> Sequence[tuple[str, int]]:
        """The (row, seq) of the general hits adjudication kept."""
        ...

    def neighbours(self, vector: Sequence[float], k: int) -> Sequence[tuple[str, int]]:
        """The k nearest current rows by their stored vectors; no embedding call."""
        ...

    def delta(self) -> Sequence[tuple[str, int]]:
        """Rows written after the prepare's read and up to the arm."""
        ...

    def text(self, row: str, seq: int) -> str | None:
        """The row's readable text at that sequence; None when it cannot be read."""
        ...

    def recorded(self, input_digest: str) -> DecisionRecordV1 | None:
        """The judge's record of this plan for that input (a resumed operation)."""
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


def _render(inputs: Inputs, vote: Ballot) -> str:
    return json.dumps({"task": "tells", "target": inputs.texts["target"], "memories": [
        {"id": handle, "statement": candidate.fields["statement"]}
        for handle, candidate in vote.shown(inputs)]},
        ensure_ascii=False, separators=(",", ":"))


def _read(reply: StrictModel, vote: Ballot, inputs: Inputs) -> Mapping[str, str] | None:
    del inputs
    if not isinstance(reply, ForgetPickTellsV1):
        return None
    if [row.id for row in reply.memories] != list(vote.handles):
        return None
    readings: dict[str, str] = {}
    for row in reply.memories:
        identity = vote.id(row.id)
        if identity is None:
            return None
        readings[identity] = "states" if row.tells else "no"
    return readings


SEMANTIC_SPEC: Final = Spec(
    decision="semantic", prompt_version=FORGET_TELLS_PROMPT_VERSION,
    prompt=FORGET_TELLS_PROMPT, prompt_digest=FORGET_TELLS_PROMPT_DIGEST,
    schema_id=FORGET_PICK_TELLS_SCHEMA_ID, reply=ForgetPickTellsV1, render=_render,
    read=_read, max_tokens=512)


def check(ctx: SemanticContext) -> list[Remain]:
    """Find the kept rows that restate a forgotten fact (module docstring); each decision's
    record goes to ``ctx.keep``."""
    if ctx.mode == OFF or ctx.applied:
        return []
    send, bind = ctx.send, ctx.bind
    remains: dict[tuple[str, int], Remain] = {}
    for reference in ctx.references():
        rows: dict[tuple[str, int], None] = dict.fromkeys(ctx.remains())
        if reference.vector is not None:
            rows.update(dict.fromkeys(ctx.neighbours(reference.vector, NEIGHBOURS)))
        rows.update(dict.fromkeys(ctx.delta()))
        candidates: list[Candidate] = []
        for row, seq in rows:
            text = ctx.text(row, seq)
            if text is not None:
                candidates.append(Candidate(f"{row}@{seq}", {"statement": text}))
        for start in range(0, len(candidates), MAX_FORGET_CANDIDATES):
            inputs = Inputs({"target": reference.text},
                            candidates[start:start + MAX_FORGET_CANDIDATES])
            recorded = ctx.recorded(input_digest(SEMANTIC_SPEC, inputs, bind))
            decision = call(SEMANTIC_SPEC, inputs, resume(recorded, SEMANTIC_SPEC, inputs, bind),
                            send=send, bind=bind, operation=ctx.plan,
                            store_version=ctx.store_version)
            ctx.keep(decision.record, decision.calls)
            for candidate in inputs.candidates:
                outcome = decision.outcomes[candidate.id]
                if outcome.reason == AGREED and outcome.value == NO:
                    continue
                row, _, seq = candidate.id.rpartition("@")
                key = (row, int(seq))
                if key not in remains or remains[key].kind == UNCHECKED:
                    remains[key] = Remain(
                        row, int(seq),
                        UNCHECKED if outcome.reason == UNAVAILABLE else _PARAPHRASE,
                        decision.decision_id)
    return list(remains.values())


# The forget sequence's prejudge hook ----------------------------------------------------------
class HookRow(Protocol):
    @property
    def table(self) -> str: ...

    @property
    def object_id(self) -> str: ...

    @property
    def seq(self) -> int: ...


class HeadRows(Protocol):
    """The scope's memory heads with their recorded vectors, for the nearest-row search."""

    def heads(self) -> Iterable[tuple[str, int, Sequence[float], str]]:
        """(``item:<memory id>``, the item row's commit sequence, the head's vector, its
        space) of every current memory of the scope the plan keeps."""
        ...


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


class HookSemantic:
    """`SemanticContext` over the forget sequence's prejudge input: the references are the
    plan's taken revisions (statement and recorded vector), the remains are the general hits
    adjudication kept, the neighbours are the nearest kept heads by recorded vectors (no
    embedding call), and the delta is the rows written between the prepare's read and the
    arm."""

    def __init__(self, *, mode: Mode, scope_id: str, plan_ref: str, store_version: int,
                 applied: bool, takes: Sequence[HookTake], kept: Sequence[tuple[str, int]],
                 delta: Sequence[HookRow], rows: RowReader, heads: HeadRows,
                 book: RecordBook, send: Send, bind: Bind) -> None:
        self._mode: Mode = mode
        self._scope = scope_id
        self._plan = plan_ref
        self._version = store_version
        self._applied = applied
        self._takes = tuple(takes)
        self._kept = tuple(kept)
        self._delta = tuple(f"{row.table}:{row.object_id}" for row in delta
                            if row.table in _ITEM_TABLES)
        self._delta_seq = {f"{row.table}:{row.object_id}": row.seq for row in delta}
        self._rows = rows
        self._heads = heads
        self._book = book
        self._send = send
        self._bind = bind
        self._space: dict[str, str] = {}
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
    def send(self) -> Send:
        return self._send

    @property
    def bind(self) -> Bind:
        return self._bind

    @property
    def calls(self) -> int:
        """The provider calls this check made."""
        return self._calls

    def references(self) -> Sequence[Reference]:
        found: list[Reference] = []
        ids = [take.statement_revision_id or take.revision_id for take in self._takes]
        for row in self._rows.get_rows("revision", [i for i in ids if i]):
            snapshot = None if row is None else row.get("snapshot")
            if not isinstance(snapshot, Mapping):
                continue
            fields = cast(Mapping[str, object], snapshot)
            statement = fields.get("statement")
            vector = fields.get("embedding")
            space = fields.get("embedding_space")
            if not isinstance(statement, str) or not statement:
                continue
            values = ([float(v) for v in cast(list[float], vector)]
                      if isinstance(vector, list) and isinstance(space, str) else None)
            if values is not None:
                self._space[statement] = cast(str, space)
            found.append(Reference(statement, values))
        return found

    def remains(self) -> Sequence[tuple[str, int]]:
        return self._kept

    def neighbours(self, vector: Sequence[float], k: int) -> Sequence[tuple[str, int]]:
        taken = {f"item:{take.memory_id}" for take in self._takes}
        spaces = set(self._space.values())
        scored = [(-_cosine(vector, head), row, seq)
                  for row, seq, head, space in self._heads.heads()
                  if row not in taken and len(head) == len(vector)
                  and (not spaces or space in spaces)]
        return [(row, seq) for _, row, seq in sorted(scored)[:k]]

    def delta(self) -> Sequence[tuple[str, int]]:
        return [(row, self._delta_seq[row]) for row in self._delta]

    def text(self, row: str, seq: int) -> str | None:
        return read_statement(self._rows, row, seq)

    def recorded(self, input_digest: str) -> DecisionRecordV1 | None:
        return self._book.decision(self._scope, input_digest)

    def keep(self, record: DecisionRecordV1, calls: int) -> None:
        self._book.keep_decision(self._scope, record)
        self._calls += calls


class ItemReader(Protocol):
    def iter_rows(self, kind: str) -> Iterable[Mapping[str, object]]: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, object] | None]:
        ...


class StoreHeads:
    """`HeadRows` over the store: the scope's active memories, their item row's commit
    sequence and their current revision's recorded vector."""

    def __init__(self, store: ItemReader, scope_id: str) -> None:
        self._store = store
        self._scope = scope_id

    def heads(self) -> Iterable[tuple[str, int, Sequence[float], str]]:
        items = [item for item in self._store.iter_rows("item")
                 if item.get("scope_id") == self._scope
                 and item.get("lifecycle_state") == ACTIVE]
        revisions = self._store.get_rows(
            "revision", [str(item.get("current_revision_id")) for item in items])
        for item, revision in zip(items, revisions, strict=True):
            snapshot = None if revision is None else revision.get("snapshot")
            if not isinstance(snapshot, Mapping):
                continue
            fields = cast(Mapping[str, object], snapshot)
            vector, space, seq = (fields.get("embedding"), fields.get("embedding_space"),
                                  item.get("commit_seq"))
            if isinstance(vector, list) and isinstance(space, str) and isinstance(seq, int):
                yield (f"item:{item.get('object_id')}", seq,
                       [float(v) for v in cast(list[float], vector)], space)
