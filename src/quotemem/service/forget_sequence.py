"""The fixed order every forget runs its hooks in (``service/forget_hooks.py``).

A forget by statement, by id and inside a chat runs: ``on_prepare`` (at its prepare) -> the
prepare -> ``on_arm`` at the arm point -> the apply, with ``on_apply_txn`` inside each of its
transactions -> the verdict (``verdict_veto``, ``verdict_authority``) -> the answer
(``local_state``). With no hook registered each step does nothing and takes no lock: the
forget runs exactly as it did before.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from quotemem.api.bench import SearchRequest, SearchResult
from quotemem.api.memory_forget import ForgetStatementOutcomeV1, ForgetStatementTargetV1
from quotemem.core.controls import ControlRowV1, ScopeRegistrationV1
from quotemem.core.entities import GIVEN_KINDS, USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import own_name_request
from quotemem.core.forget_state import ForgetRewordV1
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, integrity_digest
from quotemem.core.own_name import own_statement, states_naming
from quotemem.core.query import ScopeV1
from quotemem.core.statement import name_norm
from quotemem.forget.written_amount import written_amount, written_amount_spans
from quotemem.forget_kernel.protect import kept_name_guard
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_evidence import quote_texts
from quotemem.service.forget_hooks import (
    CONTROL_FAMILIES,
    HOOKS,
    NAME_READ_KIND,
    USER_READ_SUBJECT,
    ApplyRequest,
    ArmEvent,
    HookStore,
    Kept,
    OwnNameReading,
    PrepareFacts,
    ReadRequest,
    Refusal,
    RemainRef,
    Route,
    SpanRef,
    Take,
    UserName,
    armed,
    facts_of,
    parsed,
    run_of,
)
from quotemem.service.forget_preview import row_sources
from quotemem.store.forget_run import ForgetOwner
from quotemem.store.indexed import MAX_PAGE_SIZE, EntityNameRows, EvidenceRows, IndexedReader
from quotemem.store.metadata import StrictModel
from quotemem.store.row_cache import MEMBERSHIP_ANY, membership_family, membership_key
from quotemem.store.writer import RowWrite, Writer

if TYPE_CHECKING:
    from quotemem.service.forget_statement import StatementForget


@dataclass(frozen=True, slots=True)
class StoreExtras:
    """What the runtime adds to its Writer's hook store (`configure_store`)."""

    early_texts: Callable[[str], Iterable[tuple[str, str]]] | None = None
    search_probe: Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None = None
    search_embedded: Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None = None
    judge_send: Callable[[Any], Any | None] | None = None


_EXTRAS: weakref.WeakKeyDictionary[Writer, StoreExtras] = weakref.WeakKeyDictionary()
_EXTRAS_LOCK = threading.Lock()
_USER: Final = "user"
_ACTIVE: Final = "active"


def configure_store(writer: Writer, extras: StoreExtras) -> None:
    """Give the hook store of ``writer`` the runtime's extras (``service/runtime.py``)."""
    with _EXTRAS_LOCK:
        _EXTRAS[writer] = extras


def _extras(writer: Writer) -> StoreExtras:
    with _EXTRAS_LOCK:
        return _EXTRAS.get(writer) or StoreExtras()


class WriterStore:
    """The Writer as a hook sees it (`forget_hooks.HookStore`)."""

    def __init__(self, writer: Writer, clock: Callable[[], int],
                 scope: ScopeV1 | None = None) -> None:
        self._writer, self._clock, self._scope = writer, clock, scope

    @property
    def scope(self) -> ScopeV1 | None:
        """The scope a forget by statement reads (its request's held words, `forget/parse`);
        None for a store no one request is read for."""
        return self._scope

    def now(self) -> int:
        """The Writer owner's clock for pending request holds."""
        return self._clock()

    @property
    def writer(self) -> Writer:
        """The Writer behind this store (the plan ledger keeps its own Controls there)."""
        return self._writer

    def memory_reading_proof(self, scope_kind: str, scope_id: str,
                             read: Any) -> Callable[[], bool]:
        """A proof that a reading of the scope's memories still holds.

        Call it before the reading starts and fill ``read`` (its ``items``, ``revisions``,
        ``evidence`` and ``chains`` ids) while reading. The returned check is true while the
        Writer proves that none of those rows was written or deleted since, no item joined
        the scope and no revision joined a paged chain (``Writer.is_borrow_unchanged``).
        """
        writer = self._writer
        token = writer.storage_epoch

        def unchanged() -> bool:
            keys: list[tuple[str, str]] = [
                MEMBERSHIP_ANY, membership_family("item"), membership_family("revision"),
                membership_key("item", f"{scope_kind}:{scope_id}")]
            keys.extend(("item", identity) for identity in read.items)
            keys.extend(("revision", identity) for identity in read.revisions)
            keys.extend(("evidence", identity) for identity in read.evidence)
            keys.extend(membership_key("revision", identity) for identity in read.chains)
            return writer.is_borrow_unchanged(keys, token)

        return unchanged

    def evidence_reading_proof(self) -> Callable[[], bool]:
        """A proof that a paging of Evidence parts still holds: call it before the paging
        starts. The returned check is true while the Writer names no Evidence row as
        written or deleted since, in any scope (``Writer.evidence_changed_since``)."""
        writer = self._writer
        token = writer.storage_epoch
        return lambda: not writer.evidence_changed_since(token)

    def bind_content(self, purpose: str, value: object) -> ContentBindingDigest:
        """The Writer's tenant-keyed digest of ``value`` for ``purpose``."""
        return self._writer.bind_content(purpose, value)

    def _answer_slot(self, scope: str, binding: str) -> ContentBindingDigest:
        """Separate the evidence decision from every slot that can issue a request."""
        return self.bind_content("forget-answer-source", [scope, binding])

    def mark_answer(self, scope: str, binding: str) -> None:
        """Keep a position across restarts without words, request keys or authority."""
        from quotemem.store.forget_ledger import ForgetTurnRequestsV1, ledger_of

        slot = self._answer_slot(scope, binding)
        ledger_of(self._writer).keep_turn(scope, slot, ForgetTurnRequestsV1(
            context=slot, requests=[]))

    def is_answer(self, scope: str, binding: str) -> bool:
        """Is this the same user message that answered a forget question?"""
        from quotemem.store.forget_ledger import ledger_of

        slot = self._answer_slot(scope, binding)
        found = ledger_of(self._writer).turn(scope, slot)
        return found is not None and found.context == slot

    def indexed_reader(self) -> IndexedReader:
        """The Writer's bounded index reader."""
        return self._writer.indexed_reader()

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]:
        """The stored rows of ``kind`` by id, None for a missing one."""
        return self._writer.get_rows(kind, object_ids)

    def iter_rows(self, kind: str) -> Iterator[dict[str, Any]]:
        """Every stored row of ``kind``."""
        return self._writer.iter_rows(kind)

    def read_logical(self, reference: str, expected_kind: str) -> StrictModel:
        """A logical artifact by reference."""
        return self._writer.read_logical(reference, expected_kind)

    @property
    def early_texts(self) -> Callable[[str], Iterable[tuple[str, str]]] | None:
        """The runtime's early-parts reader (`forget_hooks.HookStore.early_texts`)."""
        return _extras(self._writer).early_texts

    @property
    def search_probe(self) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None:
        """The runtime's lexical-only Search (`forget_hooks.HookStore.search_probe`)."""
        return _extras(self._writer).search_probe

    @property
    def search_embedded(
        self,
    ) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None:
        """The runtime's interactive Search with its query embedding
        (`forget_hooks.HookStore.search_embedded`)."""
        return _extras(self._writer).search_embedded

    @property
    def judge_send(self) -> Callable[[Any], Any | None] | None:
        """The runtime's judge sender (`forget_hooks.HookStore.judge_send`)."""
        return _extras(self._writer).judge_send

    def read_control(self, key: str) -> dict[str, Any] | None:
        """A Control row by key."""
        with self._writer.write_scope():
            return self._writer.get_control(key)

    def write_control(self, key: str, value: StrictModel) -> None:
        """Write one Control of a registered hook family (`forget_hooks.CONTROL_FAMILIES`)."""
        if not any(key.startswith(family) for family in CONTROL_FAMILIES):
            raise QuoteMemError("invalid_write_mode", "A hook writes only its own Controls")
        writer = self._writer
        with writer.write_scope():
            stored = writer.get_control(key)
            control = writer.materialize_control(
                key, value.model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, self._clock())
            _, plan = writer.plan_rows([RowWrite("control", control)], None)
            writer.write_plan(plan)


def commit_seq(writer: Writer) -> int:
    """The Writer's current ``commit_seq``."""
    with writer.write_scope():
        return writer.get_counter("commit_seq")


def previous_parts(store: HookStore, scope: ScopeV1, session_id: str,
                   request_id: str, *, stored: bool = False) -> list[dict[str, Any]]:
    """The preceding user message in commit order, optionally requiring a stored reply."""
    reader = store.indexed_reader()
    query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                         session_id=session_id)
    messages: dict[tuple[int, int], list[dict[str, Any]]] = {}
    own: int | None = None
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        for row in page:
            at = int(row["ingested_commit_seq"])
            if row["request_id"] == request_id:
                own = at if own is None else min(own, at)
            elif row["role"] == _USER:
                messages.setdefault((at, int(row["ordinal"])), []).append(row)
        if len(page) < MAX_PAGE_SIZE:
            break
        after = str(page[-1]["object_id"])
    earlier = [at for at in messages if own is None or at[0] < own]
    if not earlier or stored and own is None:
        return []
    return sorted(messages[max(earlier)], key=lambda row: int(row["part_no"]))


def told_before(store: HookStore, scope: ScopeV1, session_id: str,
                request_id: str) -> str | None:
    """The user's last message of the session stored before the Add ``request_id``, as that
    Add's admission showed it to its request parse: "" when there is none, None when it can no
    longer be read whole."""
    parts = previous_parts(store, scope, session_id, request_id)
    if any(row["state"] != _ACTIVE or row["withheld_spans"] or row["speaker_entity"] is not None
           or row["source_participant"] is not None for row in parts):
        return None
    return "".join(str(row["text"]) for row in parts)


def _value_sources(writer: Writer, head: MemorySnapshotV2) -> tuple[SpanRef, ...]:
    """Arm only a whole, unambiguous amount repeated in the selected assertion's quote.

    These references feed the residual check. They confer no permission to mask a quote.
    """
    original = [SpanRef(s.evidence_id, s.byte_start, s.byte_end)
                for s in row_sources(writer, head.statement, head.quote_spans)]
    forms = [written_amount(head.statement[a:b], canonical_grouping=True)
             for a, b in written_amount_spans(head.statement)]
    if len(forms) != 1 or forms[0] is None:
        return tuple(original)
    matches: list[SpanRef] = []
    for q, text in zip(head.quote_spans, quote_texts(writer, head.quote_spans), strict=True):
        if len(text.encode()) != q.byte_end - q.byte_start:
            continue
        for a, b in written_amount_spans(text):
            if written_amount(text[a:b], canonical_grouping=True) == forms[0]:
                matches.append(SpanRef(q.evidence_id, q.byte_start + len(text[:a].encode()),
                                       q.byte_start + len(text[:b].encode())))
    if len(matches) == 1 and not any(r.evidence_id == matches[0].evidence_id
                                     and r.byte_start <= matches[0].byte_start
                                     and r.byte_end >= matches[0].byte_end for r in original):
        original.extend(matches)
    return tuple(original)


def prepare_facts(
    writer: Writer, scope: ScopeV1, *, route: Route, plan_ref: str, read_seq: int,
    take: Sequence[tuple[str, str | None]], clock: Callable[[], int],
    withheld: Sequence[QuoteSpanV1] = (), kept: Iterable[str] = (),
    part_marked: Iterable[str] = (), requests: Sequence[str] = (),
    value_requests: Sequence[str] = (),
    request_key: str | None = None, reading: ReadRequest | None = None,
) -> PrepareFacts:
    """A prepare's facts, by id: ``take`` holds (memory id, the revision the plan read), each
    taken whole; the referents and names come from the taken memories' current heads. Whether
    it forgets one of the user's own names is the reading of its ``requests`` (`own_name`),
    never what it takes: a forget by id has none."""
    takes: list[Take] = []
    referents: dict[str, None] = {}
    statements: list[str] = []
    heads: list[MemorySnapshotV2 | None] = []
    with writer.write_scope():
        for memory_id, revision_id in take:
            item = writer.get_row("item", memory_id)
            head = None if item is None else writer.get_row("revision",
                                                            item["current_revision_id"])
            snapshot = None if head is None else MemorySnapshotV2.model_validate(head["snapshot"])
            heads.append(snapshot)
            if snapshot is not None:
                statements.append(snapshot.statement)
            anchor = None if snapshot is None else snapshot.entity_id or None
            about = () if snapshot is None else tuple(snapshot.about_entity_ids)
            # A whole selection can have no separate repeats. Retain the original
            # wording of its own assertion without arming the rest of a shared quote.
            original = ()
            if (snapshot is not None and head is not None and item is not None
                    and revision_id == head["object_id"]
                    and (item["scope_kind"], item["scope_id"]) == (
                        scope.scope_kind, scope.scope_id)):
                original = _value_sources(writer, snapshot)
            takes.append(Take(memory_id, revision_id, True, original, anchor_entity_id=anchor,
                              about_entity_ids=about))
            referents.update(dict.fromkeys(entity for entity in (anchor, *about)
                                           if entity is not None and entity != USER))
        name_rows = [row for entity in list(referents)[:_REFERENTS]
                     for row in _names(writer, scope, entity)]
        user_rows = _names(writer, scope, USER)
    taken = {memory_id for memory_id, _ in take}
    store = WriterStore(writer, clock)
    asked_names: set[str] = set()
    if (
        reading is not None
        and reading.kind == NAME_READ_KIND
        and reading.about == USER_READ_SUBJECT
    ):
        asked_names = {name_norm(quote.text) for quote in reading.asked}
    return PrepareFacts(
        scope_kind=scope.scope_kind, scope_id=scope.scope_id, route=route, plan_ref=plan_ref,
        request_key=request_key, read_seq=read_seq, referent_entity_ids=tuple(referents),
        user_entity_id=USER, take=tuple(takes),
        withheld=tuple(SpanRef(span.evidence_id, span.byte_start, span.byte_end)
                       for span in withheld),
        kept=tuple(Kept(memory_id, "kept") for memory_id in sorted(set(kept) - taken)),
        part_marked=tuple(sorted(set(part_marked))),
        name_row_ids=tuple(str(row["object_id"]) for row in name_rows),
        user_names=tuple(UserName(str(row["object_id"]), integrity_digest(
            {"name_norm": row["name_norm"]}), str(row["naming_memory_id"]))
            for row in user_rows),
        forgets_own_name=reading is None and (any(
            own_name(request, store=store) for request in requests)
            or _states_own_name(heads, requests)),
        requested_user_name_rows=None if reading is None else tuple(
            str(row["object_id"]) for row in user_rows if row["name_norm"] in asked_names),
        requests=tuple(requests),
        asked_names=tuple(dict.fromkeys(name for request in requests
                                        for name in request_names(request, statements))),
        store=store, value_requests=tuple(value_requests))


def _states_own_name(heads: Sequence[MemorySnapshotV2 | None],
                     requests: Sequence[str]) -> bool:
    """Whether a request forgets the user's own name by stating the naming itself ("forget
    that my name is Noor"), which is a request for the user's own name as "forget my name"
    is.

    Every memory the plan takes must be a record of the user's own name and nothing else
    (``own_name.own_statement``: the naming frame, about the user alone, one given name),
    and for each of them a statement the request asks to forget (``forget_requests.requested``)
    must be that naming in the first person (``own_name.states_naming``). A plan that takes
    anything else, or a request that only mentions the name ("what Noor told me", "that Noor
    likes swimming", "that my cat is called Noor"), forgets no name of the user's: the
    protection of the user's names holds as before."""
    from quotemem.ingestion.forget_requests import requested

    asked = [statement for request in requests for statement in requested(request,
                                                                          complete=True)]
    if not heads or not asked:
        return False
    for snapshot in heads:
        if snapshot is None or snapshot.anchors != (USER,):
            return False
        given = [row for row in snapshot.naming if row.name_kind in GIVEN_KINDS]
        if len(given) != 1 or given[0].entity_id != USER or not own_statement(
                snapshot.statement, given[0].name):
            return False
        if not any(states_naming(statement, given[0].name) for statement in asked):
            return False
    return True


def request_names(request: str, statements: Sequence[str]) -> list[str]:
    """The names, codes and e-mail addresses a request names alone, as the request readers
    read them (``forget_statement._request_names``): "Halberd Choir" of "forget the Halberd
    Choir", none of "forget that I sing in a choir"."""
    from quotemem.service.forget_statement import request_names as read

    return read(request, statements)


def own_name(request: str, *, store: HookStore | None = None) -> bool:
    """Whether a request asks to forget one of the user's own names: the old readers'
    reading (``forget_match.own_name_request``), or a settled parse's when a
    ``parse_override`` hook gives one (`forget_hooks.parsed`, which passes it ``store``)."""
    return parsed(request, OwnNameReading(own_name_request(request)),
                  store=store).forgets_own_name


_REFERENTS = 32
"""The most referents whose name rows a prepare's facts list."""


def _names(writer: Writer, scope: ScopeV1, entity_id: str) -> list[dict[str, object]]:
    query = EntityNameRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                           entity_id=entity_id)
    rows: list[dict[str, object]] = []
    after: str | None = None
    while True:
        page = writer.indexed_reader().page(query, after=after, limit=MAX_PAGE_SIZE)
        rows += page
        if len(page) < MAX_PAGE_SIZE:
            return rows
        after = str(page[-1]["object_id"])


@contextmanager
def arm_in_turn(
    writer: Writer, scope: ScopeV1, *, route: Route, plan_ref: str, clock: Callable[[], int],
) -> Iterator[None]:
    """``on_arm`` at the arm point, before the apply that the ``with`` body runs. The caller
    holds the scope's erasure turn; the arm point is the commit read now. The prepare's facts
    reach the apply's ``on_apply_txn`` hooks (`forget_hooks.running`)."""
    if not HOOKS.on_arm:
        yield
        return
    event = ArmEvent(
        scope_kind=scope.scope_kind, scope_id=scope.scope_id, route=route,
        plan_ref=plan_ref, arm_seq=commit_seq(writer), clock_ms=clock(),
        user_folded_names=tuple(sorted({str(row["name_norm"])
                                        for row in _names(writer, scope, USER)})),
        store=WriterStore(writer, clock))
    with kept_name_guard(event):
        armed(event)
        with run_of(facts_of(plan_ref)):
            yield


@contextmanager
def armed_run(
    writer: Writer, owner: ForgetOwner, scope: ScopeV1, *, route: Route, plan_ref: str,
    clock: Callable[[], int],
) -> Iterator[None]:
    """`arm_in_turn` for a route whose apply takes the erasure turn itself (a forget by id):
    with an ``on_arm`` hook the whole operation holds the turn (``ForgetOwner.erasure_turn``),
    so nothing else erases the scope between the arm point and the apply."""
    if not HOOKS.on_arm:
        yield
        return
    with owner.erasure_turn(scope), arm_in_turn(writer, scope, route=route, plan_ref=plan_ref,
                                                clock=clock):
        yield


def apply_plan(
    statements: StatementForget, scope: ScopeV1, grant_of: Callable[[], PrincipalGrant],
    session_id: str, request: ApplyRequest,
) -> tuple[ForgetStatementOutcomeV1, ...]:
    """Apply a plan executor's request through the forget owner, with the same hooks in the
    same order as the old path: each taken memory by id as a forget by id takes it, the
    withheld sentences with the first one (alone when nothing is taken), and the rewordings by
    substitution with that first forget, each admitted by the Writer's recomputed-equality
    check. Asks and "which one?" apply nothing: the forget ends in a terminal ``incomplete``
    naming the ids to ask about. A rewording without its substitution, or with nothing to
    forget beside it, is refused (a final ``incomplete``)."""
    if request.asks or request.which_one:
        raise Refusal("remains", [RemainRef("entity", f"entity:{entity}", "which_one")
                                  for entity in request.which_one]
                      or [RemainRef("request", ask, "ask") for ask in request.asks])
    spans = [QuoteSpanV1(evidence_id=span.evidence_id, byte_start=span.byte_start,
                         byte_end=span.byte_end) for span in request.withheld]
    rewordings = _substitutions(statements, scope, request, spans)
    if request.rewordings and not (request.take or spans):
        raise Refusal("refused")
    outcomes: list[ForgetStatementOutcomeV1] = []
    for row in statements._rows(scope, list(request.take)):
        target = ForgetStatementTargetV1(
            memory_id=row.memory_id, expected_revision_id=row.revision_id,
            expected_content_hash=IntegrityDigest(row.content_hash))
        outcomes.append(statements._forget(scope, grant_of(), session_id, target,
                                           restating=[] if outcomes else spans,
                                           rewordings=[] if outcomes else rewordings))
    if spans and not outcomes:
        outcomes.append(statements._forget_spans(scope, grant_of(), session_id, spans,
                                                 rewordings=rewordings))
    plan = getattr(request, "plan", None)
    offered = tuple(getattr(plan, "offered", ()))
    if offered or getattr(plan, "reasons", ()):
        # What the plan could not settle stays (offered, bundled, protected, unstructured):
        # the forget is incomplete, never verified, though what it took is gone.
        raise Refusal("remains", [RemainRef("memory", f"item:{memory}", "offered")
                                  for memory in offered]
                      or [RemainRef("plan", "plan", "unsettled")])
    return tuple(outcomes)


def _readable_parts(quote: QuoteSpanV1, withheld: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
    """The parts of a quote that no withheld span of the same Evidence covers."""
    cuts = sorted((span.byte_start, span.byte_end) for span in withheld
                  if span.evidence_id == quote.evidence_id
                  and span.byte_start < quote.byte_end and quote.byte_start < span.byte_end)
    parts: list[QuoteSpanV1] = []
    cursor = quote.byte_start
    for start, end in cuts:
        if start > cursor:
            parts.append(QuoteSpanV1(evidence_id=quote.evidence_id, byte_start=cursor,
                                     byte_end=start))
        cursor = max(cursor, end)
    if cursor < quote.byte_end:
        parts.append(QuoteSpanV1(evidence_id=quote.evidence_id, byte_start=cursor,
                                 byte_end=quote.byte_end))
    return parts


def _substitutions(
    statements: StatementForget, scope: ScopeV1, request: ApplyRequest,
    withheld: Sequence[QuoteSpanV1],
) -> list[ForgetRewordV1]:
    """The request's rewordings as substitution wordings: the new statement, its vector (one
    embedding call), the readable parts of the memory's quotes as its support, and the
    substitution the Writer recomputes. A rewording the planner gave no substitution for is
    refused; one whose memory has no readable support or no vector is left out (the memory
    stays as the withholding leaves it)."""
    if not request.rewordings:
        return []
    plan = getattr(request, "plan", None)
    replaced = {} if plan is None else {
        wording.memory_id: tuple((r.start, r.end, r.key) for r in wording.replaced)
        for wording in getattr(plan, "substitutions", ())}
    if any(rewording.memory_id not in replaced for rewording in request.rewordings):
        raise Refusal("refused")
    heads = statements._heads(scope, [rewording.memory_id for rewording in request.rewordings])
    wanted = [rewording for rewording in request.rewordings if rewording.memory_id in heads]
    try:
        phrases, _ = statements._phrases([rewording.substitution for rewording in wanted])
    except QuoteMemError as error:
        if error.code not in ("provider_unavailable", "budget_exceeded", "deadline_exceeded"):
            raise
        phrases = []
    found: list[ForgetRewordV1] = []
    for rewording, phrase in zip(wanted, phrases, strict=False):
        head = heads[rewording.memory_id]
        support = tuple(part for quote in head.quote_spans
                        for part in _readable_parts(quote, withheld))
        if not support or phrase.space != head.embedding_space:
            continue
        found.append(ForgetRewordV1(
            memory_id=rewording.memory_id, base_digest=head.statement_digest,
            statement=rewording.substitution, embedding=list(phrase.raw),
            embedding_space=phrase.space, support=(support,),
            substitution=replaced[rewording.memory_id]))
    return found


def registered_user(writer: Writer, scope_id: str) -> str | None:
    """The external user a user scope is registered to, which a Search probe names; None for
    a scope no Add registered."""
    with writer.write_scope():
        row = writer.get_control(f"scope:{scope_id}")
    value = None if row is None else ControlRowV1.model_validate(row).value
    return value.raw_external_id if isinstance(value, ScopeRegistrationV1) \
        and value.scope_kind == _USER else None


PROBE_SECONDS: Final = 30.0
"""How long the forget kernel's Search probe may take, its snapshot build included. The
interactive Search's own deadline (2.5 s) is for a person waiting; at 5,000 memories, a snapshot
rebuilt after a forget takes longer, and the probe then always answered busy."""


class ProbeDelivery:
    """A request-local Search delivery that keeps the one result (`search_probe`)."""

    def __init__(self, budget: float = PROBE_SECONDS) -> None:
        self._received = time.monotonic()
        self._deadline = self._received + budget
        self.results: list[SearchResult] = []

    @property
    def received_at(self) -> float:
        """When the probe started (``time.monotonic``)."""
        return self._received

    @property
    def deadline(self) -> float:
        """When the probe gives up."""
        return self._deadline

    @property
    def cancelled(self) -> bool:
        """A probe is never cancelled."""
        return False

    def on_cancel(self, wake: Callable[[], None]) -> AbstractContextManager[None]:
        """A probe is never cancelled: nothing to register."""
        del wake
        return nullcontext()

    def deliver(self, result: SearchResult) -> None:
        """Keep the result."""
        self.results.append(result)


def search_prober(
    search: Callable[[SearchRequest, ProbeDelivery], None], top_k: int,
    registered: Callable[[str], str | None],
) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]]:
    """A `HookStore.search_probe` over ``search``: with a Search whose embedding never answers,
    its keyword routes alone and no embedding request; with the interactive Search, every
    route (`HookStore.search_embedded`)."""

    def probe(scope_id: str, queries: Sequence[str]) -> Iterable[tuple[str, str]]:
        user = registered(scope_id)
        if user is None:
            return []
        found: list[tuple[str, str]] = []
        for query in queries:
            delivery = ProbeDelivery()
            search(SearchRequest(query=query, user_id=user, top_k=top_k), delivery)
            found += [(hit.id, hit.content) for result in delivery.results for hit in result.hits]
        return found

    return probe
