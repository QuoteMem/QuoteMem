"""The fixed order every forget runs its hooks in (``service/forget_hooks.py``).

A forget by statement, by id and inside a chat runs: ``on_prepare`` (at its prepare) -> the
prepare -> ``on_arm`` at the arm point -> ``prejudge`` (before the apply) -> the apply, with
``on_apply_txn`` inside each of its transactions -> the verdict (``verdict_veto``,
``verdict_authority``) -> the answer (``local_state``). With no hook registered each step does
nothing and takes no lock: the forget runs exactly as it did before.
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
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import own_name_request
from quotemem.core.forget_state import ForgetRewordV1
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, integrity_digest
from quotemem.core.query import ScopeV1
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_hooks import (
    CONTROL_FAMILIES,
    HOOKS,
    ApplyRequest,
    ArmEvent,
    HookStore,
    Kept,
    OwnNameReading,
    PrejudgeInput,
    PrepareFacts,
    Refusal,
    RemainRef,
    Route,
    SpanRef,
    Take,
    UserName,
    armed,
    facts_of,
    parsed,
    prejudged,
    run_of,
)
from quotemem.store.forget_run import ForgetOwner
from quotemem.store.indexed import MAX_PAGE_SIZE, EntityNameRows, IndexedReader
from quotemem.store.metadata import StrictModel
from quotemem.store.writer import RowWrite, Writer

if TYPE_CHECKING:
    from quotemem.service.forget_statement import StatementForget


@dataclass(frozen=True, slots=True)
class StoreExtras:
    """What the runtime adds to its Writer's hook store (`configure_store`)."""

    early_texts: Callable[[str], Iterable[tuple[str, str]]] | None = None
    search_probe: Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None = None
    judge_send: Callable[[Any], Any | None] | None = None


_EXTRAS: weakref.WeakKeyDictionary[Writer, StoreExtras] = weakref.WeakKeyDictionary()
_EXTRAS_LOCK = threading.Lock()


def configure_store(writer: Writer, extras: StoreExtras) -> None:
    """Give the hook store of ``writer`` the runtime's extras (``service/runtime.py``)."""
    with _EXTRAS_LOCK:
        _EXTRAS[writer] = extras


def _extras(writer: Writer) -> StoreExtras:
    with _EXTRAS_LOCK:
        return _EXTRAS.get(writer) or StoreExtras()


class WriterStore:
    """The Writer as a hook sees it (`forget_hooks.HookStore`)."""

    def __init__(self, writer: Writer, clock: Callable[[], int]) -> None:
        self._writer, self._clock = writer, clock

    @property
    def writer(self) -> Writer:
        """The Writer behind this store (the plan ledger keeps its own Controls there)."""
        return self._writer

    def bind_content(self, purpose: str, value: object) -> ContentBindingDigest:
        """The Writer's tenant-keyed digest of ``value`` for ``purpose``."""
        return self._writer.bind_content(purpose, value)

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


def prepare_facts(
    writer: Writer, scope: ScopeV1, *, route: Route, plan_ref: str, read_seq: int,
    take: Sequence[tuple[str, str | None]], clock: Callable[[], int],
    withheld: Sequence[QuoteSpanV1] = (), kept: Iterable[str] = (),
    part_marked: Iterable[str] = (), requests: Sequence[str] = (),
) -> PrepareFacts:
    """A prepare's facts, by id: ``take`` holds (memory id, the revision the plan read), each
    taken whole; the referents and names come from the taken memories' current heads. Whether
    it forgets one of the user's own names is the reading of its ``requests`` (`own_name`),
    never what it takes: a forget by id has none."""
    takes: list[Take] = []
    referents: dict[str, None] = {}
    with writer.write_scope():
        for memory_id, revision_id in take:
            item = writer.get_row("item", memory_id)
            head = None if item is None else writer.get_row("revision",
                                                            item["current_revision_id"])
            snapshot = None if head is None else MemorySnapshotV2.model_validate(head["snapshot"])
            anchor = None if snapshot is None else snapshot.entity_id or None
            about = () if snapshot is None else tuple(snapshot.about_entity_ids)
            takes.append(Take(memory_id, revision_id, True, anchor_entity_id=anchor,
                              about_entity_ids=about))
            referents.update(dict.fromkeys(entity for entity in (anchor, *about)
                                           if entity is not None and entity != USER))
        name_rows = [row for entity in list(referents)[:_REFERENTS]
                     for row in _names(writer, scope, entity)]
        user_rows = _names(writer, scope, USER)
    taken = {memory_id for memory_id, _ in take}
    store = WriterStore(writer, clock)
    return PrepareFacts(
        scope_kind=scope.scope_kind, scope_id=scope.scope_id, route=route, plan_ref=plan_ref,
        request_key=None, read_seq=read_seq, referent_entity_ids=tuple(referents),
        user_entity_id=USER, take=tuple(takes),
        withheld=tuple(SpanRef(span.evidence_id, span.byte_start, span.byte_end)
                       for span in withheld),
        kept=tuple(Kept(memory_id, "kept") for memory_id in sorted(set(kept) - taken)),
        part_marked=tuple(sorted(set(part_marked))),
        name_row_ids=tuple(str(row["object_id"]) for row in name_rows),
        user_names=tuple(UserName(str(row["object_id"]), integrity_digest(
            {"name_norm": row["name_norm"]}), str(row["naming_memory_id"]))
            for row in user_rows),
        forgets_own_name=any(own_name(request, store=store) for request in requests),
        store=store)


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
    """``on_arm`` at the arm point and ``prejudge`` before the apply that the ``with`` body runs.
    The caller holds the scope's erasure turn; the arm point is the commit read now. The judgments
    reach the apply's ``on_apply_txn`` hooks (`forget_hooks.running`)."""
    if not HOOKS.on_arm and not HOOKS.prejudge:
        yield
        return
    arm_seq = commit_seq(writer)
    found = armed(ArmEvent(
        scope_kind=scope.scope_kind, scope_id=scope.scope_id, route=route,
        plan_ref=plan_ref, arm_seq=arm_seq, clock_ms=clock(),
        user_folded_names=tuple(sorted({str(row["name_norm"])
                                        for row in _names(writer, scope, USER)})),
        store=WriterStore(writer, clock)))
    facts = facts_of(plan_ref)
    judgments = prejudged(PrejudgeInput(
        facts=facts, arm_seq=arm_seq, store_version=commit_seq(writer),
        entity_closure=() if facts is None else facts.referent_entity_ids,
        pick_rows=() if facts is None else tuple(vote.memory_id for vote in facts.pick_votes),
        g_hits=tuple(hit for result in found for hit in result.g_hits),
        masker=next((result.masker for result in found if result.masker is not None), None),
        reference_facts=tuple(fact for result in found for fact in result.reference_facts),
        delta_rows=tuple(row for result in found for row in result.delta_rows),
        applied=any(result.applied for result in found), store=WriterStore(writer, clock),
    )) if HOOKS.prejudge else ()
    with run_of(facts, judgments):
        yield


@contextmanager
def armed_run(
    writer: Writer, owner: ForgetOwner, scope: ScopeV1, *, route: Route, plan_ref: str,
    clock: Callable[[], int],
) -> Iterator[None]:
    """`arm_in_turn` for a route whose apply takes the erasure turn itself (a forget by id):
    with an ``on_arm`` or ``prejudge`` hook the whole operation holds the turn
    (``ForgetOwner.erasure_turn``), so nothing else erases the scope between the arm point and the
    apply."""
    if not HOOKS.on_arm and not HOOKS.prejudge:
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


_USERS: dict[str, str] = {}
"""By scope id, the external user whose forget resolved it (`note_user`); a Search probe
names the user."""
_USERS_KEPT = 4096


def note_user(scope_id: str, user_id: str) -> None:
    """Remember which user a scope is, for `search_probe` (bounded)."""
    with _EXTRAS_LOCK:
        _USERS[scope_id] = user_id
        while len(_USERS) > _USERS_KEPT:
            _USERS.pop(next(iter(_USERS)))


def user_of(scope_id: str) -> str | None:
    """The user `note_user` noted for the scope."""
    with _EXTRAS_LOCK:
        return _USERS.get(scope_id)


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
) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]]:
    """A `HookStore.search_probe` over ``search``, a Search whose embedding never answers, so
    it runs on its keyword routes alone and sends no embedding request."""

    def probe(scope_id: str, queries: Sequence[str]) -> Iterable[tuple[str, str]]:
        user = user_of(scope_id)
        if user is None:
            return []
        found: list[tuple[str, str]] = []
        for query in queries:
            delivery = ProbeDelivery()
            search(SearchRequest(query=query, user_id=user, top_k=top_k), delivery)
            found += [(hit.id, hit.content) for result in delivery.results for hit in result.hits]
        return found

    return probe
