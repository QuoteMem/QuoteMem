"""The kernel on the forget path: needles at the prepare, the verdict at every answering site.

``on_prepare`` reads the plan's needles from the store at its read point and keeps them sealed
in the plan's ``forget_needles`` Control (and in this process). ``on_arm`` hands the plan's
strict forms to the hooks after it and a masker for a masked judge. The verdict authority
answers, at every site that would say ``verified`` or ``swept``: clear only when the old answer
is clear and no strict or span needle remains readable on an enforced surface. So the kernel
can turn an old ``verified`` into ``incomplete``, never the reverse.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from quotemem.forget_kernel import parity
from quotemem.forget_kernel.api import (
    ConfirmContext,
    Needle,
    NeedleClass,
    NeedleKind,
    NeedleSetV1,
    RemainKind,
    Route,
    Surface,
    Verdict,
    public_remain_kind,
)
from quotemem.forget_kernel.matcher import Masker, Matcher
from quotemem.forget_kernel.needles import NeedleBuilder, collect, open_needles
from quotemem.forget_kernel.surfaces import RowKind, StoreSurfaces
from quotemem.forget_kernel.verdict import GPolicy, check_plan
from quotemem.forget_kernel.views import fold

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import (
        ArmEvent,
        ArmResult,
        ForgetHooks,
        GHit,
        HookStore,
        PrepareFacts,
        RemainRef,
        VerdictInput,
        Veto,
    )

LOG: Final = logging.getLogger("quotemem.forget_kernel")
FAMILY: Final = "forget_needles:"
"""The Control family holding each plan's sealed needle set."""
KEPT_PLANS: Final = 1024
"""Opened needle sets kept in this process; older ones are read again from their Control."""
PLACEHOLDER: Final = "[...]"
_UTF8: Final = "utf-8"
FINAL_SITES: Final = frozenset({"statement_confirm", "by_id", "in_chat", "service_statement"})
_ARMED: Final = frozenset({NeedleKind.VALUE})
"""The strict needle kinds armed at the arm point: long identifier values. A withheld sentence is
not armed: a later restatement of it goes through the restatement review, not a mask. A secret is
the kept-secret path's (its marks and sweep): armed here as well, it was withheld twice, from the
user's own later statement and, when short, from another fact saying the same digits."""
# The kinds the prepare finds as values in the taken texts: armed or not, never judged.
_FOUND_KINDS: Final = frozenset({NeedleKind.SECRET, NeedleKind.VALUE})
"""The sites that answer for a whole plan; a site for one target of it keeps its own answer,
since the plan's other targets are not applied yet."""
ASKED: Final = "[X]"
_TABLE: Final = {Surface.MEMORY_HEAD: RowKind.ITEM, Surface.REVISION: RowKind.REVISION}
OTHER: Final = "[S]"
SCOPE_FAMILY: Final = "scope:"
_INCOMPLETE: Final = "remains"
_ROUTES: Final = {member.value: member for member in Route}


def needle_key(scope_id: str, plan_ref: str) -> str:
    """The Control key of a plan's needle set: the plan by digest, since a plan reference may
    hold the key's separator."""
    return f"{FAMILY}{scope_id}:{hashlib.sha256(plan_ref.encode(_UTF8)).hexdigest()}"


class PlanMasker:
    """A plan's masker for a masked judge: every view of every plan needle replaced. Needle
    bytes stay inside; callers name needles by id."""

    def __init__(self, needles: list[Needle]) -> None:
        self._masker = Masker(needles)
        self._ids = [needle.id for needle in needles]
        self._folded = {needle.id: fold(needle.text).strip(" ") for needle in needles}

    def matches(self, needle_id: str, text: str) -> bool:
        """Whether ``text`` is the needle's bytes under the fold view."""
        folded = self._folded.get(needle_id)
        return folded is not None and folded == fold(text).strip(" ")

    def __call__(self, row_ref: str, text: str) -> str:
        """``text`` with every plan needle written as the neutral placeholder."""
        del row_ref
        return self._masker.mask(text, self._ids, PLACEHOLDER)

    def mask_for(self, row_ref: str, text: str, needle_id: str) -> str:
        """``text`` with ``needle_id`` written as the asked placeholder and every other plan
        needle as the other placeholder."""
        del row_ref
        return self._masker.mask_labeled(text, [needle_id], ASKED, self._ids, OTHER)

    def shows(self, text: str) -> bool:
        """Whether any view of any plan needle is still in ``text``."""
        return self._masker.shows(text, self._ids)


@dataclass
class _Plan:
    scope_kind: str
    scope_id: str
    read_seq: int
    needles: list[Needle]
    store: HookStore | None = None



def judged(needles: list[Needle]) -> list[Needle]:
    """The needles a verdict reads: not the armed values (secrets and identifier values the
    prepare found in the taken texts). They are armed against being said again; whether the
    text that holds them is still readable is read through its spans and statements. The
    secrets path removes another memory holding the same value only after the forget's own
    verdict (``secrets.also_forgotten``), so judging the value there would answer
    incomplete for a forget that completes."""
    return [needle for needle in needles if needle.kind not in _FOUND_KINDS]

@dataclass
class Kernel:
    """The kernel's hooks for one process."""

    g_policy: GPolicy = GPolicy.SHADOW
    _plans: OrderedDict[str, _Plan] = field(default_factory=lambda: OrderedDict[str, _Plan]())
    _lock: threading.Lock = field(default_factory=threading.Lock)
    last: dict[str, Verdict] = field(default_factory=lambda: dict[str, Verdict]())
    """The latest verdict per plan, for tests and the parity log."""

    def _keep(self, plan_ref: str, plan: _Plan) -> None:
        with self._lock:
            self._plans[plan_ref] = plan
            self._plans.move_to_end(plan_ref)
            while len(self._plans) > KEPT_PLANS:
                self._plans.popitem(last=False)

    def on_prepare(self, facts: PrepareFacts) -> None:
        """Record the plan's needles at its read point."""
        store = facts.store
        if store is None:
            return
        builder = NeedleBuilder(facts.plan_ref, facts.scope_id, facts.read_seq)
        spans = [(span.evidence_id, span.byte_start, span.byte_end)
                 for span in (*facts.withheld, *(span for take in facts.take
                                                 for span in take.withheld))]
        collect(builder, store, memory_ids=[take.memory_id for take in facts.take if take.whole],
                spans=spans, name_row_ids=facts.name_row_ids)
        try:
            store.write_control(needle_key(facts.scope_id, facts.plan_ref),
                                builder.sealed(store.bind_content))
        except Exception:  # the prepare goes on; this process keeps the needles
            LOG.warning("forget kernel: the needle set of plan %s was not stored",
                        facts.plan_ref, exc_info=True)
        self._keep(facts.plan_ref, _Plan(facts.scope_kind, facts.scope_id, facts.read_seq,
                                         builder.needles, store))

    def _plan(self, plan_ref: str, scope_id: str, scope_kind: str | None,
              store: HookStore) -> _Plan | None:
        with self._lock:
            known = self._plans.get(plan_ref)
        if known is not None:
            return known
        stored = store.read_control(needle_key(scope_id, plan_ref))
        if stored is None:
            return None
        record = NeedleSetV1.model_validate(stored["value"], strict=False)
        plan = _Plan(scope_kind or _scope_kind(store, scope_id), scope_id, record.read_seq,
                     open_needles(record, store.bind_content))
        self._keep(plan_ref, plan)
        return plan

    def on_arm(self, event: ArmEvent) -> ArmResult | None:
        """The plan's armed forms for the hooks after this one, and a masker.

        Armed are the strict needles of the kinds a later message must not repeat: secrets,
        values and withheld spans; names, statements and sub-needles are not armed."""
        from quotemem.service.forget_hooks import ArmResult

        store = event.store
        if store is None:
            return None
        plan = self._plan(event.plan_ref, event.scope_id, event.scope_kind, store)
        if plan is None:
            return None
        return ArmResult(
            g_hits=self._g_hits(event, plan, store),
            masker=PlanMasker(plan.needles),
            needles=tuple(needle.text for needle in plan.needles
                          if needle.needle_class is NeedleClass.S and needle.kind in _ARMED))

    def _g_hits(self, event: ArmEvent, plan: _Plan, store: HookStore) -> tuple[GHit, ...]:
        """The general hits on the memories the plan keeps, at the arm point, for a masked
        judge; only when a ``prejudge`` hook is registered."""
        from quotemem.service.forget_hooks import HOOKS, GHit, facts_of

        if not HOOKS.prejudge:
            return ()
        facts = facts_of(event.plan_ref)
        taken: set[str] = set() if facts is None else {take.memory_id for take in facts.take}
        matcher = Matcher(plan.needles, map_g=False)
        rows = StoreSurfaces(store).memories(plan.scope_kind, plan.scope_id)
        found = {(hit.needle_id, f"{_TABLE[row.surface]}:{hit.row_ref}", hit.row_seq)
                 for row in rows if row.row_ref not in taken for hit in matcher.scan(row)
                 if hit.needle_class is NeedleClass.G}
        return tuple(GHit(needle_id, row_ref, row_seq)
                     for needle_id, row_ref, row_seq in sorted(found))

    def check(self, request: VerdictInput) -> Verdict | None:
        """The kernel's verdict for a site's plan; None when the site names no known plan."""
        if request.plan_ref is None or request.scope_id is None:
            return None
        # Only the site's own store: a store kept from the prepare may be closed by now.
        store = request.store
        if store is None:
            return None
        with self._lock:
            known = self._plans.get(request.plan_ref)
        facts = request.facts
        plan = known or self._plan(request.plan_ref, request.scope_id,
                                   None if facts is None else facts.scope_kind, store)
        if plan is None:
            return None
        route = _ROUTES.get(request.route or "", Route.STATEMENT)
        context = ConfirmContext(scope=plan.scope_id, plan_ref=request.plan_ref,
                                 read_seq=plan.read_seq, fence_seq=plan.read_seq, route=route)
        surfaces = StoreSurfaces(store, early_parts=getattr(store, "early_texts", None),
                                 search_probe=getattr(store, "search_probe", None),
                                 skip_missing=True)
        verdict, _ = check_plan(context, judged(plan.needles), surfaces, plan.scope_kind,
                                g_policy=self.g_policy)
        self.last[request.plan_ref] = verdict
        return verdict

    def check_context(self, ctx: ConfirmContext) -> Verdict:
        """The kernel's verdict on one confirm of a plan this process prepared.

        Raises:
            LookupError: when this process holds no needles of the plan.
        """
        with self._lock:
            plan = self._plans.get(ctx.plan_ref)
        if plan is None or plan.store is None:
            raise LookupError("This process holds no needles of the plan")
        surfaces = StoreSurfaces(plan.store, early_parts=getattr(plan.store, "early_texts", None),
                                 search_probe=getattr(plan.store, "search_probe", None),
                                 skip_missing=True)
        verdict, _ = check_plan(ctx, judged(plan.needles), surfaces, plan.scope_kind,
                                g_policy=self.g_policy)
        return verdict

    def authority(self, request: VerdictInput, old: bool) -> Veto:
        """The site's verdict: clear only when the old answer and the kernel are both clear."""
        from quotemem.service.forget_hooks import Veto

        verdict = self.check(request) if request.site in FINAL_SITES else None
        if verdict is not None and request.plan_ref is not None and parity.enabled():
            parity.report(request.plan_ref, parity.taken(), verdict.clear)
            parity.report_verdict(request.plan_ref, verdict.clear, [
                (remain.surface.value, remain.row_ref, remain.kind.value, remain.count)
                for remain in verdict.remains] + [
                (surface.value, surface.value, RemainKind.UNCHECKED.value, 1)
                for surface in verdict.unchecked])
        if verdict is None or verdict.clear:
            return Veto() if old else Veto(clear=False)
        return Veto(clear=False, remains=_remains(verdict), kind=_INCOMPLETE)

    def install(self, hooks: ForgetHooks) -> None:
        """Register this kernel's hooks."""
        hooks.on_prepare.append(self.on_prepare)
        hooks.on_arm.append(self.on_arm)
        hooks.verdict_authority.append(self.authority)


def _remains(verdict: Verdict) -> tuple[RemainRef, ...]:
    from quotemem.service.forget_hooks import RemainRef

    found = [RemainRef(surface=remain.surface.value, row_ref=remain.row_ref,
                       kind=public_remain_kind(remain.kind).value, count=remain.count)
             for remain in verdict.remains]
    found += [RemainRef(surface=surface.value, row_ref=surface.value,
                        kind=public_remain_kind_unchecked(), count=1)
              for surface in verdict.unchecked]
    return tuple(found)


def public_remain_kind_unchecked() -> str:
    """The public kind of a surface that could not be read."""
    from quotemem.forget_kernel.api import RemainKind

    return public_remain_kind(RemainKind.UNCHECKED).value


def _scope_kind(store: HookStore, scope_id: str) -> str:
    """A scope's kind, from its registration Control."""
    row = store.read_control(f"{SCOPE_FAMILY}{scope_id}")
    if row is None:
        raise LookupError("The scope is not registered")
    return str(row["value"]["scope_kind"])

