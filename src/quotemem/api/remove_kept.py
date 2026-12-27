"""Remove for good the privacy data one user's rows still hold.

Privacy data at Off hides what was kept earlier; the removal takes it out of the store. A mark
takes the place of each value and every other word stays (``store.value_rows``). No memory goes
and nothing is sent to a model.

`KeptRemoval` works on one scope, in this order, and each step is one transaction:

1. `look` reads every text of the user's rows, sealed ones opened, and names the units that hold
   a value (`Look`). It writes nothing.
2. Memories with all their versions, messages, facts that wait for review and
   what ended forgets keep (``Writer.commit_removal``, ``forgotten_needles.take_out``). The
   first transaction advances ``erase_epoch``, so nothing read before it is used afterwards.
3. The records of model calls and of searches, by the background cleaner
   (``store.records_scrub``), which reads what to look for from ``value_removal.leaving_of``.
4. `look` again, until it finds nothing.

A step runs only while the scope has no open work: an Add that is not saved yet read the old
words and may write them again, a saved one is kept sealed as it was sent until its forget work
is done, and a forget holds words of its own. `waits` names what is open, for a look as well;
`pursue`, for a removal alone, also has the forget work done of a saved Add that nobody works on.
The Writer asks for unfinished Adds again inside the transaction (``value_removal.unfinished``).
After `GAP_SECONDS` a step can join the users' queue or pause new Adds while
the accepted ones finish. It checks again inside the turn.

Everything is read from the store, so a stop between two steps leaves what the next run finds.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final, Literal, Protocol, cast

from quotemem.core.admission import admission_identity, canonicalize_admission
from quotemem.core.artifacts import ManifestV1, parse_artifact_body
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import new_ulid
from quotemem.core.privacy_words import MARKS, Group
from quotemem.core.proposal import ProposalV2
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import EntityUpdateKeyV1, RemoveKeptRunInputV1, RemoveKeptV1
from quotemem.core.service_turns import BACKGROUND_SECONDS as GAP_SECONDS
from quotemem.core.service_turns import Turn
from quotemem.ingestion.authorization import check_add_grant
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.service.search_priority import unhurried
from quotemem.store import forgotten_needles
from quotemem.store.add_review import HeldReview
from quotemem.store.domain import DOMAIN_ADAPTERS
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_ledger import (
    KEPT_FAMILY,
    PLAN_FAMILY,
    REFERENCE_FAMILY,
    parse_key,
)
from quotemem.store.forget_request import clear_standing, expire_requests, requests_of
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    EvidenceRows,
    MemoryTableRows,
    TombstoneRows,
)
from quotemem.store.owed_adds import owed_adds, settle_owed
from quotemem.store.read_model import StoreReadModel
from quotemem.store.records_scrub import nudge, pending_rows
from quotemem.store.registry import extract_text_leaves
from quotemem.store.value_removal import (
    Leaving,
    RemovalUnit,
    UnitKind,
    pages,
    set_leaving,
    unfinished,
)
from quotemem.store.value_rows import (
    Found,
    RowFinder,
    digests_gone,
    message_after,
    opened_stone,
    runs_of,
    version_after,
)
from quotemem.store.withheld_bytes import restored_row
from quotemem.store.writer import RowWrite, Writer, WriteTicket

STEP_SECONDS: Final = 0.4
"""How long one transaction should take: the next one takes more units or fewer."""
MIN_UNITS: Final = 4
"""The fewest units of a transaction, but for the first: with fewer it takes as long, because
most of its time does not depend on them, and the Adds beside it wait for more of them."""
MAX_UNITS: Final = 32
PAUSE_SECONDS: Final = 0.4
"""The longest pause between two transactions; a shorter one pauses as long as it took."""
SEARCH_WAIT_SECONDS: Final = 10.0
"""How long a transaction lets the Searches that already run finish. Each one changes what a
Search reads, so without the wait a Search over many memories would never keep up."""
WAIT_SECONDS: Final = 0.25
"""How often open work is looked at again."""
SHORT_GAP_SECONDS: Final = 2.0
"""Each step that had to claim its turn halves the next wait down to this limit."""
DOOR_SECONDS: Final = 60.0
"""How long the door stays shut at most while the Adds that were let in end."""
ROUNDS: Final = 5
_BREATH: Final = 0.02
"""How long the reading of texts goes on before it lets the service's requests run."""

Wait = Literal["add", "attention", "forget", "answer", "quarantined", "records"]
"""Why a scope's rows are not touched now: an Add that is not saved yet, one that stopped until
its next try, a forget or the forget work of a saved Add, a question of a forget nobody answered
yet, a scope closed for repair, or the cleaner's work on the records."""


class Values(RowFinder, Protocol):
    """The user's values, learnt from the texts (``agent.kept_values.ValueFinder``)."""

    def learn(self, text: str) -> bool:
        """Read one text and keep its values; whether it holds one."""
        ...

    def close(self, messages: Iterable[Sequence[Row]]) -> None:
        """Bind ambiguous values to their sources after reading the texts."""
        ...

    def forget_texts(self) -> None:
        """Let go of the texts; the list stays."""
        ...

    def in_name(self, name: str) -> bool:
        """Whether an id that a program chose holds a value."""
        ...


class Stopped(Exception):
    """The removal was asked to stop. The rows done so far stay done."""


class Progress(Protocol):
    """What the caller learns, and how it stops the work."""

    def stopping(self) -> bool:
        """Whether to stop before the next transaction."""
        ...

    def waiting(self, why: Wait | None) -> None:
        """The work waits, or goes on again (None)."""
        ...

    def done(self, kind: UnitKind, count: int) -> None:
        """So many units of a kind were written."""
        ...


@dataclass(frozen=True, slots=True)
class Look:
    """What one scope still holds of its user's values.

    Attributes:
        units: What a removal would write, by kind.
        values: How many different values the texts hold, by group.
        prints: The plain digests of words with a value: those its rows keep now and no more
            once they are changed.
        named: Ids of messages that hold a value (a chat named by a phone number).
            Ids stay as they were sent.
    """

    units: dict[UnitKind, tuple[RemovalUnit, ...]] = field(
        default_factory=dict["UnitKind", "tuple[RemovalUnit, ...]"])
    values: dict[Group, int] = field(default_factory=dict["Group", int])
    prints: frozenset[str] = frozenset()
    named: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        """Whether any row holds a value."""
        return any(self.units.values())

    def count(self, kind: UnitKind) -> int:
        """How many units of ``kind`` hold a value."""
        return len(self.units.get(kind, ()))


@dataclass(frozen=True, slots=True)
class _Said:
    """One unit as it was read: its texts, its rows that keep digests, and those of them that
    a removal changes, as they read then."""

    unit: RemovalUnit
    texts: tuple[str, ...]
    rows: Sequence[Row] = ()
    changed: Callable[[RowFinder], Sequence[Row]] | None = None

    def matches(self, values: RowFinder) -> Iterator[tuple[str, Sequence[Found]]]:
        """Only the start of the message can have registered character positions."""
        finder = values.at(self.rows)
        for index, text in enumerate(self.texts):
            if index == 0 and self.unit.kind == "message":
                yield text, values.at(self.rows, body=text).find(text)
            else:
                yield text, finder.find(text)


class KeptRemoval:
    """Finds and removes one user's values (module docstring).

    Args:
        writer: The sole Writer.
        auth: Resolves the exact scope's grant.
        publisher: The read model registered for ``writer``.
        clock: The trusted wall clock in epoch milliseconds.
        finish: Has the forget work of a saved Add done; whether anybody does it
            (``AddFollowups.goes_on``).
    """

    def __init__(
        self, writer: Writer, auth: AuthProvider, publisher: StoreReadModel,
        *, clock: Callable[[], int], finish: Callable[[AddRequestV1], bool],
    ) -> None:
        self._writer, self._auth, self._publisher, self._clock = writer, auth, publisher, clock
        self._finish = finish
        self._gap = GAP_SECONDS

    # Looking ----------------------------------------------------------------------------
    def look(self, scope: ScopeV1, values: Values,
             stopping: Callable[[], bool] = lambda: False) -> Look:
        """Read every text of the scope's rows and say what holds a value. Writes nothing.

        Read every text before judging any. Distinctive values also count in other
        sentences. A short one needs a label or a citation of its source.

        Raises:
            Stopped: When ``stopping`` said so.
        """
        breath = _Breath(stopping)
        said: list[_Said] = []
        names: set[str] = set()
        for part in self._read(scope, names):
            said.append(part)
            for text in part.texts:
                breath()
                values.learn(text)
        values.close(part.rows for part in said if part.unit.kind == "message")
        units: dict[UnitKind, list[RemovalUnit]] = {}
        changes: list[tuple[str, Sequence[Row], Sequence[Row]]] = []
        found: Counter[Group] = Counter()
        seen: set[str] = set()
        for part in said:
            hit = False
            for text, matches in part.matches(values):
                breath()
                for one in matches:
                    hit = True
                    value = text[one.start:one.end]
                    if value not in seen:
                        seen.add(value)
                        found[_GROUP_OF[one.mark]] += 1
            if hit:
                group = units.setdefault(part.unit.kind, [])
                if not group or group[-1] != part.unit:
                    group.append(part.unit)
            if part.changed is not None:
                entity = "revision" if part.unit.kind == "memory" else "evidence"
                changes.append((entity, part.rows, part.changed(values) if hit else ()))
        prints = digests_gone(changes)
        named = _named(names, values)
        facts = self._facts(scope, Leaving(values, frozenset(prints), named), breath)
        if facts:
            units["fact"] = facts
        values.forget_texts()
        return Look({kind: tuple(rows) for kind, rows in units.items()}, dict(found),
                    frozenset(prints), named)

    def _read(self, scope: ScopeV1, names: set[str]) -> Iterator[_Said]:
        """Every unit of the scope with the texts its rows hold, sealed parts opened. The ids
        a client gave go to ``names``."""
        writer = self._writer
        seal = writer.withheld_seal()
        kind, scope_id = scope.scope_kind, scope.scope_id
        # Old forgets first: what one keeps of a value without its label is known by the
        # sentence of another.
        for row in pages(writer, TombstoneRows(
                scope_kind=kind, scope_id=scope_id, after_tombstone_seq=0)):
            yield _Said(RemovalUnit("forgotten", (row["object_id"],)), (opened_stone(seal, row),))
        kept = tuple(text for _, text in forgotten_needles.opened_kept(writer, scope_id))
        if kept:
            yield _Said(RemovalUnit("forgotten", ()), kept)
        for said in self._messages(scope):
            names.update((said.rows[0]["session_id"], said.rows[0]["request_id"]))
            if said.texts:
                yield said
        memories = [row["object_id"] for row in pages(writer, MemoryTableRows(
            scope_kind=kind, scope_id=scope_id))]
        for row in writer.indexed_reader().versions_of(memories):
            yield _memory(_plain(row))

    def _messages(self, scope: ScopeV1) -> Iterator[_Said]:
        """Every message of the scope: its parts, and its texts, each read whole over the parts
        that follow each other."""
        seal = self._writer.withheld_seal()
        messages: dict[tuple[str, str, int], list[Row]] = {}
        for row in pages(self._writer, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id)):
            messages.setdefault((row["session_id"], row["request_id"], row["ordinal"]),
                                []).append(row)
        for parts in messages.values():
            texts: list[str] = []
            rows = [_plain(part) for part in parts]
            opened = [restored_row(seal, row) if row["state"] == "active" else row for row in rows]
            for run in runs_of(opened):
                if not texts and run[0]["byte_start"]:
                    texts.append("")
                texts.append("".join(part["text"] for part in run))
                for part in run:
                    texts.extend(_beside(seal, part))
            yield _Said(RemovalUnit("message", tuple(part["object_id"] for part in rows)),
                        tuple(texts), opened, partial(message_after, seal, rows))

    def _facts(self, scope: ScopeV1, leaving: Leaving, breath: _Breath) -> list[RemovalUnit]:
        """The facts that wait for a review and whose records must leave: what the model
        proposed says a value, or it revises a memory and what the model was shown leaves.
        Their messages stay."""
        writer = self._writer
        found: list[RemovalUnit] = []
        shown: dict[str, bool] = {}
        for row in pages(writer, CandidateRows(scope_kind=scope.scope_kind,
                                               scope_id=scope.scope_id, status="pending")):
            breath()
            body = writer.read_listed(row["proposal_ref"], "proposal_snapshot")
            gone = body is not None and leaving.holds(body)
            if not gone and isinstance(body, ProposalV2):
                owner = str(body.position_key[0])
                if owner not in shown:
                    shown[owner] = any(self._says(leaving, reference, kind) for kind in (
                        "decision_set", "semantic_embedding")
                        for reference in writer.find_logical_candidate_refs(owner, kind))
                gone = shown[owner]
            if gone:
                found.append(RemovalUnit("fact", (row["object_id"],)))
        return found

    def _says(self, leaving: Leaving, reference: str, kind: str) -> bool:
        """Whether a record of a listing holds what must leave."""
        record = self._writer.read_listed(reference, kind)
        return record is not None and leaving.holds(record)

    def named(self, scope: ScopeV1, values: Values) -> tuple[str, ...]:
        """The ids of the scope's chats and requests that hold a value. They stay as they were
        sent."""
        names = {row[field] for row in pages(self._writer, EvidenceRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            for field in ("session_id", "request_id")}
        return _named(names, values)

    def shown(self, values: RowFinder, memories: Sequence[str]) -> dict[str, str]:
        """What each of the named memories reads afterwards: the newest statement it has, with
        the marks."""
        said: dict[str, str] = {}
        for row in self._writer.indexed_reader().versions_of(memories):
            if row["snapshot"]["statement"]:
                after = version_after(row, values.at((row,))) or row
                said[row["memory_id"]] = after["snapshot"]["statement"]
        return said

    # Proving ----------------------------------------------------------------------------
    def records_left(self, owners: Mapping[str, Leaving],
                     stopping: Callable[[], bool] = lambda: False) -> dict[str, int]:
        """How many records of model calls and of searches still hold a value of their user,
        by scope. ``owners`` says what each scope's values and old digests are.

        Raises:
            Stopped: When ``stopping`` said so.
        """
        writer, breath = self._writer, _Breath(stopping)
        found: Counter[str] = Counter()
        for row in writer.iter_rows("artifact"):
            leaving = owners.get(row["scope_id"] or "")
            if leaving is None or row["artifact_kind"] == "part":
                continue
            breath()
            kind = row["artifact_kind"] if row["artifact_kind"] != "manifest" else (
                ManifestV1.model_validate_json(row["body"]).logical_kind)
            found[row["scope_id"]] += self._says(leaving, row["object_id"], kind)
        for row in writer.iter_rows("recall"):
            allowed = row.get("allowed_scopes")
            scope_id = "" if allowed is None else allowed["requested_scope"]["scope_id"]
            if (leaving := owners.get(scope_id)) is not None:
                breath()
                found[scope_id] += leaving.holds(writer.parse_row("recall", row))
        return {scope: count for scope, count in found.items() if count}

    def said(self, wanted: Collection[str], owners: Mapping[str, Leaving],
             stopping: Callable[[], bool] = lambda: False) -> tuple[set[str], bool]:
        """Read in every row which of ``wanted`` it says in clear, and judge each such row as
        the removal of its own user does.

        The same characters can stand where they are no value: in a longer word, an order number
        or a link (``agent.kept_values``), or in what another user said as plain words. Off
        shows them there, so they stay.

        Args:
            wanted: Values, and old digests of words that held one.
            owners: What had to go from each scope the removal did.
            stopping: Whether to stop.

        Returns:
            Those that a row says, and whether a row says one that had to go.

        Raises:
            Stopped: When ``stopping`` said so.
        """
        writer, breath = self._writer, _Breath(stopping)
        forms = {form: text for text in wanted for form in (text, json.dumps(text)[1:-1])}
        found, messages, records = set[str](), set[str](), set[str]()
        wrong = False
        for kind in writer.entities:
            for row in writer.iter_rows(kind):
                breath()
                leaves = [leaf for leaf in _strings(row) if any(form in leaf for form in forms)]
                if not leaves:
                    continue
                hits = {text for form, text in forms.items() if any(
                    form in leaf for leaf in leaves)}
                found |= hits
                scope_id = self._owner(kind, row)
                if scope_id is not None and scope_id not in owners:
                    continue  # Another user's own words.
                judges = list(owners.values()) if scope_id is None else [owners[scope_id]]
                wrong |= any(not hits.isdisjoint(judge.prints) for judge in judges)
                # One row of a message or of a record holds a part of it: it is read whole below.
                if scope_id is not None and kind == "evidence":
                    messages.add(scope_id)
                elif scope_id is not None and kind in ("artifact", "recall"):
                    records.add(scope_id)
                else:
                    if kind == "artifact" and row["body"] in leaves:
                        # A global record can mention a field name beside an unrelated digest.
                        body = parse_artifact_body(
                            row["artifact_kind"], row["body"], row["schema_version"])
                        leaves.remove(row["body"])
                        leaves.extend(part.value for part in extract_text_leaves(body)
                                      if any(form in part.value for form in forms))
                    wrong |= any(leaf not in judge.ids and judge.finder.at((row,)).find(leaf)
                                 for judge in judges for leaf in leaves)
        for scope_id in messages:
            for said in self._messages(ScopeV1(scope_kind="user", scope_id=scope_id)):
                breath()
                wrong |= any(matches for _, matches in said.matches(owners[scope_id].finder))
        if records:
            wrong |= bool(self.records_left({one: owners[one] for one in records}, stopping))
        return found, wrong

    def _owner(self, kind: str, row: Row) -> str | None:
        """The scope whose words a row holds; None where it names none."""
        if kind == "control":
            return next((part for part in row["key"].split(":") if part.startswith("sc_")), None)
        if kind == "recall":
            allowed = row["allowed_scopes"]
            return None if allowed is None else allowed["requested_scope"]["scope_id"]
        if kind == "revision":
            item = self._writer.get_row("item", row["memory_id"])
            return None if item is None else item["scope_id"]
        return row.get("scope_id")

    # Waiting ----------------------------------------------------------------------------
    def waits(self, scope: ScopeV1) -> Wait | None:
        """What is open, without pursuing work or releasing a reading early."""
        return self._waits(scope, removing=False)

    def _waits(self, scope: ScopeV1, *, removing: bool) -> Wait | None:
        writer, scope_id = self._writer, scope.scope_id
        if writer.is_scope_quarantined(scope_id):
            return "quarantined"
        if (adds := unfinished(writer, scope_id)) is not None:
            return adds
        gate = gate_for(writer)
        if gate.withheld(scope_id) or gate.busy(scope_id) and not gate.holds(scope_id):
            return "forget"
        with writer.write_scope():
            pending, fences = writer.admission_reads_hint(scope_id)
            if pending or fences or writer.get_control(f"tomb:{scope_id}") is not None:
                return "forget"
            # Every forget has its request's record, and only a live one is still to do: the
            # plan of one that is done stands as armed until it expires. One that only waits
            # for a message to be read is not open work: that can take as long as it likes.
            now = self._clock()
            release = removing and not gate.adds(scope_id) and not gate.reading(scope_id)
            expire_requests(writer, scope, now=now, removing=release)
            for record in requests_of(writer, scope):
                if record.live and not record.standing:
                    return "answer" if record.waits(now) else "forget"
        return None

    def pursue(self, scope: ScopeV1) -> Wait | None:
        """`waits` for a removal that the person confirmed: it has the forget work done of a saved
        Add that nobody works on. The kept request of one that nobody can finish leaves: its work
        will not be done."""
        why = self.waits(scope)
        # An Add at work now may be the one that finishes it.
        if why != "forget" or gate_for(self._writer).adds(scope.scope_id):
            return why
        for _, request in owed_adds(self._writer, scope.scope_id):
            if not self._finish(request):
                settle_owed(self._writer, scope, request.session_id, request.request_id)
        return self._waits(scope, removing=True)

    def _active_work(self, scope: ScopeV1, why: Wait | None) -> Literal["add", "turn"] | None:
        """An active Add can keep a saved Add's forget waiting for a gap."""
        if why == "add":
            return "add"
        gate, name = gate_for(self._writer), scope.scope_id
        if why == "forget" and not gate.withheld(name):
            if gate.adds(name):
                return "add"
            if gate.busy(name):
                return "turn"
        return None

    def before_steps(self, scope: ScopeV1) -> Wait | None:
        """Let the first step claim a turn alongside active requests."""
        why = self.pursue(scope)
        return why if self._active_work(scope, why) is None else None

    def _controls(self, family: str, scope_id: str) -> list[str]:
        reader = self._writer.indexed_reader()
        keys: list[str] = []
        while True:
            page = reader.scope_family_controls(
                family, scope_id, after=keys[-1] if keys else None, limit=MAX_PAGE_SIZE)
            keys += (row["key"] for row in page)
            if len(page) < MAX_PAGE_SIZE:
                return keys

    # Removing ---------------------------------------------------------------------------
    def remove(self, scope: ScopeV1, job: str, values: Values, look: Look,
               progress: Progress, ready: Callable[[], None] = lambda: None) -> Look:
        """Take out what ``look`` found, and what a new look finds after it.

        Args:
            scope: The user's scope.
            job: The removal's id, a ULID.
            values: The user's values, complete.
            look: The first look; its digests are the ones no record may keep.
            progress: The caller.
            ready: Runs whenever a transaction that advances ``erase_epoch`` is about to be
                tried, once nothing of the scope is open.

        Returns:
            The last look. It holds nothing when the scope is done.

        Raises:
            Stopped: When the caller asked for it.
            QuoteMemError: The Writer's refusals.
        """
        prints, ids = set(look.prints), set(look.named)
        leaving = Leaving(values, prints, ids)
        set_leaving(self._writer, scope.scope_id, leaving)
        try:
            for _ in range(ROUNDS):
                leaving.ready = False
                prints |= look.prints
                ids.update(look.named)
                self._rows(scope, job, values, look, progress, ready)
                self._forgets(scope, values, progress)
                leaving.ready = True
                self._records(scope, progress)
                look = self.look(scope, values, progress.stopping)
                if not look:
                    break
            return look
        finally:
            set_leaving(self._writer, scope.scope_id, None)

    def _rows(self, scope: ScopeV1, job: str, values: Values, look: Look,
              progress: Progress, ready: Callable[[], None]) -> None:
        run = _Runs(self, scope, job)
        first = True
        try:
            # Keep the source positions of short values intact until their citations are done.
            for kind in ("memory", "message", "fact", "forgotten"):
                units = [unit for unit in look.units.get(kind, ()) if unit.ids]
                size = 2
                while units:
                    batch, units = units[:size], units[size:]
                    wrote, took = self._quietly(scope, progress, lambda batch=batch, first=first: (
                        run.commit(batch, values, first=first)), ready if first else None)
                    first = first and not wrote
                    progress.done(kind, len(batch))
                    size = max(MIN_UNITS, min(MAX_UNITS, int(size * min(
                        2.0, max(0.5, STEP_SECONDS / max(took, 0.001))))))
                    if units:
                        time.sleep(min(PAUSE_SECONDS, took))
        finally:
            run.end()

    def _forgets(self, scope: ScopeV1, values: Values, progress: Progress) -> None:
        """What ended forgets keep sealed beside their tombstones: the values they guard with,
        those their checks looked for, what an ended plan was going to forget, and the words of
        those that wait for messages nobody has read yet."""
        def step() -> None:
            forgotten_needles.take_out(self._writer, scope.scope_id, values, now=self._clock())
            clear_standing(self._writer, scope, values, now=self._clock())
            ended = [f"{family}:{scope.scope_id}:{parsed.plan_id}"
                     for key in self._controls(PLAN_FAMILY, scope.scope_id)
                     if (parsed := parse_key(key)) is not None
                     for family in (REFERENCE_FAMILY, KEPT_FAMILY)]
            self._writer.delete_controls(ended)

        self._quietly(scope, progress, step)

    def _quietly[T](self, scope: ScopeV1, progress: Progress, step: Callable[[], T],
                    ready: Callable[[], None] | None = None) -> T:
        """Run one step while nothing of the scope is open, ``ready`` right before it."""
        gate = gate_for(self._writer)
        turn = Turn(self._gap)
        told: Wait | None = None
        while True:
            if progress.stopping():
                raise Stopped
            why = self.pursue(scope)
            active = self._active_work(scope, why)
            now = time.monotonic()
            turn.defer(active is not None, now)
            due = turn.due(now)
            shut = due and active == "add"
            with gate.shut(scope.scope_id) if shut else nullcontext():
                until = now + (DOOR_SECONDS if due else WAIT_SECONDS)
                # An admitted Add may need the erasure turn to finish.
                while shut and time.monotonic() < until:
                    if progress.stopping():
                        raise Stopped
                    why = self.pursue(scope)
                    active = self._active_work(scope, why)
                    if active != "add":
                        break
                    time.sleep(WAIT_SECONDS)
                if why is None or due and active == "turn":
                    claim = partial(gate.turn, scope.scope_id, user=due, deadline=until,
                                    stopping=progress.stopping)
                    try:
                        if ready is not None and why is not None:
                            with claim():
                                why = self.waits(scope)
                        if ready is not None and why is None:
                            ready()  # What it settles may need a turn of its own.
                        if ready is None or why is None:
                            with claim():
                                if progress.stopping():
                                    raise Stopped
                                why = self.waits(scope)
                                if why is None:
                                    result = step()
                                    break
                    except QuoteMemError as error:
                        why = _WAITS.get(error.code)
                        if why is None:
                            raise
                    # Work can arrive between the first check and the turn itself.
                    turn.defer(why in ("add", "forget"), time.monotonic())
            if why != told:
                told = why
                progress.waiting(why)
            if shut:
                # An Add that does not end is no reason to refuse the others for good.
                self._gap = GAP_SECONDS
                turn = Turn(self._gap)
            time.sleep(WAIT_SECONDS)
        self._gap = max(self._gap / 2, SHORT_GAP_SECONDS) if due else GAP_SECONDS
        if told is not None:
            progress.waiting(None)
        return result

    def _records(self, scope: ScopeV1, progress: Progress) -> None:
        """Have the cleaner read every record of the scope, and wait for it."""
        writer, scope_id = self._writer, scope.scope_id
        with writer.write_scope():
            _, plan = writer.plan_rows(pending_rows(
                writer, scope_id, since_ms=0, now=self._clock()), None)
            writer.write_plan(plan)
        nudge(writer)
        progress.waiting("records")
        while writer.get_control(f"scrub:pending:{scope_id}") is not None:
            if progress.stopping():
                raise Stopped
            time.sleep(WAIT_SECONDS)
        progress.waiting(None)

    # Runs -------------------------------------------------------------------------------
    def admit(self, scope: ScopeV1, job: str) -> WriteTicket:
        """Admit one run of the removal in the scope, with its input attached."""
        writer = self._writer
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        check_add_grant(grant, scope, self._clock())
        request = RemoveKeptV1(op="remove_kept", request_id=f"remove:{new_ulid()}", job=job)
        key = EntityUpdateKeyV1(request_id=request.request_id)
        admission = canonicalize_admission({
            "v": 1, "run_kind": "entity_update", "commit_mode": "single_compensatable",
            "principal_id": grant.principal_id, **scope.model_dump(mode="json"),
            "target_kind": "scope", "target_locator": scope.scope_id,
            "raw_business_key": key.model_dump(),
            "request_payload": request.model_dump(mode="json"), "options": {},
        })
        family, digest, payload = admission_identity(admission, writer.bind_content)
        with writer.write_scope():
            check_add_grant(grant, scope, self._clock())
            lease = writer.get_control("lease:writer")
            if lease is None:
                raise QuoteMemError("lease_lost", "A removal needs the active Writer")
            now = self._clock()
            ticket = writer.admit_run(DOMAIN_ADAPTERS["run"].validate_python({
                "object_id": new_ulid(), "run_kind": "entity_update",
                "commit_mode": "single_compensatable", "status": "queued",
                "stage": "await_input", "attempt": 0, "idempotency_key": family,
                "run_generation": 0, "admission_digest": digest,
                "principal_id": grant.principal_id, "scope_kind": scope.scope_kind,
                "scope_id": scope.scope_id, "target_kind": "scope",
                "target_id": scope.scope_id, "writer_epoch": lease["value"]["writer_epoch"],
                "admitted_erase_epoch": writer.get_counter(f"erase_epoch:{scope.scope_id}"),
                "admitted_consent_epoch": writer.get_counter(f"consent_epoch:{scope.scope_id}"),
                "created_at": now,
            }))
            reference = writer.put_logical_artifact(ticket, "run_input", RemoveKeptRunInputV1(
                admission_digest=digest, payload_digest=payload, run_kind="entity_update",
                source="remove_kept", business_key=key, request=request), created_at=now)
            run = cast("Row", writer.get_row("run", cast(str, ticket.run_id)))
            writer.write_bookkeeping(ticket, [RowWrite("run", DOMAIN_ADAPTERS[
                "run"].validate_python({**run, "input_ref": reference, "status": "running",
                                        "stage": "commit", "started_at": now,
                                        "updated_at": now}))])
        return ticket

    def commit(self, ticket: WriteTicket, units: Sequence[RemovalUnit], finder: RowFinder, *,
               first: bool) -> tuple[bool, float]:
        """Write one step (``Writer.commit_removal``): whether it wrote anything, and how long
        it kept the Writer. The wait for the Writer says nothing of the step's size."""
        writer = self._writer
        with unhurried(SEARCH_WAIT_SECONDS), writer.write_scope():
            began = time.monotonic()
            wrote = writer.commit_removal(
                ticket, units, finder, first=first, updated_at=self._clock(),
                publish=lambda committed: self._publisher.publish_commit(writer, committed),
            ) is not None
            return wrote, time.monotonic() - began

    def end(self, ticket: WriteTicket) -> None:
        """End a run that is still running."""
        writer = self._writer
        with writer.write_scope():
            run = writer.get_row("run", cast(str, ticket.run_id))
            if run is not None and run["status"] == "running":
                now = self._clock()
                writer.write_bookkeeping(ticket, [RowWrite("run", DOMAIN_ADAPTERS[
                    "run"].validate_python({**run, "status": "succeeded", "updated_at": now,
                                            "finished_at": now}))])


class _Runs:
    """The run a scope's transactions are written under: a new one after each that advanced
    the scope's erase epoch and so ended its own."""

    def __init__(self, removal: KeptRemoval, scope: ScopeV1, job: str) -> None:
        self._removal, self._scope, self._job = removal, scope, job
        self._ticket: WriteTicket | None = None

    def commit(self, units: Sequence[RemovalUnit], finder: RowFinder, *,
               first: bool) -> tuple[bool, float]:
        """Write one step under the run (`KeptRemoval.commit`)."""
        if self._ticket is None:
            self._ticket = self._removal.admit(self._scope, self._job)
        try:
            wrote, took = self._removal.commit(self._ticket, units, finder, first=first)
        except QuoteMemError as error:
            if error.code in _FENCED:
                # Another forget of the user went first: its epoch needs a new run.
                self._ticket = None
            raise
        if wrote and (first or any(unit.kind == "forgotten" for unit in units)):
            self._ticket = None
        return wrote, took

    def end(self) -> None:
        """End the run, if one is open."""
        if self._ticket is not None:
            ticket, self._ticket = self._ticket, None
            self._removal.end(ticket)


Row = dict[str, Any]
_GROUP_OF: Final[dict[str, Group]] = {mark: group for group, mark in MARKS.items()}
_FENCED: Final = frozenset({"erase_fenced", "consent_fenced", "run_terminal"})
_WAITS: Final[dict[str, Wait]] = {
    "finalize_pending": "add", "erasure_in_progress": "forget", "index_rebuilding": "forget",
    "erase_fenced": "forget", "scope_quarantined": "quarantined"}
"""The refusals of a step that another try after a while gets past."""


@dataclass(slots=True)
class _Breath:
    """Lets other threads run now and then while many texts are read."""

    stopping: Callable[[], bool]
    since: float = field(default_factory=time.monotonic)

    def __call__(self) -> None:
        now = time.monotonic()
        if now - self.since < _BREATH:
            return
        if self.stopping():
            raise Stopped
        time.sleep(_BREATH / 4)
        self.since = time.monotonic()


def _named(names: Iterable[str], values: Values) -> tuple[str, ...]:
    """Those ids of a scope that hold a value."""
    return tuple(sorted(name for name in names if values.in_name(name)))


def _strings(value: object) -> Iterator[str]:
    """Every text of a decoded row, keys included."""
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            yield current
        elif isinstance(current, dict):
            for key, inner in cast("dict[str, object]", current).items():
                pending += (key, inner)
        elif isinstance(current, list) and not (current and isinstance(current[0], float)):
            pending += cast("list[object]", current)


def _memory(row: Row) -> _Said:
    """Each version has its own sources. Versions of a memory are written together."""
    snapshot = row["snapshot"]
    texts = (snapshot["statement"], *snapshot["keywords"],
             *(entry["name"] for entry in snapshot["naming"]),
             snapshot["time_expr"].get("text") or "")

    def changed(values: RowFinder) -> Sequence[Row]:
        return [after] if (after := version_after(row, values.at((row,)))) else []

    return _Said(RemovalUnit("memory", (row["memory_id"],)),
                 tuple(text for text in texts if text), (row,), changed)


def _plain(row: Row) -> Row:
    """A row without its vector."""
    return {key: value for key, value in row.items() if key != "embedding"}


def _beside(seal: Any, part: Row) -> Iterable[str]:
    """The texts one message part holds beside its words: who said it, the tool, and the
    reviews it carries."""
    if part["speaker_entity"]:
        yield part["speaker_entity"]
    details = cast("Row", part["source_descriptor"] or {})
    tool = details.get("tool_name")
    if tool:
        yield seal.open_words(part["scope_id"], f'tool:{part["object_id"]}', tool) \
            if tool.startswith("sealed:") else tool
    for index, sealed in enumerate(details.get("reviews") or ()):
        held = HeldReview.model_validate_json(seal.open_words(
            part["scope_id"], f'review:{part["object_id"]}:{index}', sealed))
        yield held.words
        yield held.tool
