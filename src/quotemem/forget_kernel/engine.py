"""The kernel on the forget path: needles at the prepare, the verdict at every answering site.

``on_prepare`` reads the plan's needles from the store at its read point and keeps them sealed
in the plan's ``forget_needles`` Control (and in this process). ``on_arm`` hands the plan's
strict forms to the hooks after it. The verdict authority answers, at every site that would
say ``verified`` or ``swept``: clear only when the old answer is clear and no strict or span
needle remains readable on an enforced surface. So the kernel can turn an old ``verified``
into ``incomplete``, never the reverse.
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
    ValueType,
    Verdict,
    public_remain_kind,
)
from quotemem.forget_kernel.needles import (
    NeedleBuilder,
    collect,
    identifier,
    identifier_spans,
    open_needles,
)
from quotemem.forget_kernel.surfaces import StoreSurfaces
from quotemem.forget_kernel.verdict import GPolicy, check_plan
from quotemem.forget_kernel.views import digit_value, is_letter_number

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import (
        ArmEvent,
        ArmResult,
        ForgetHooks,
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
_UTF8: Final = "utf-8"
FINAL_SITES: Final = frozenset({"statement_confirm", "by_id", "in_chat", "service_statement"})
_ARMED: Final = frozenset({NeedleKind.VALUE})
"""The strict needle kinds armed at the arm point: long identifier values. A withheld sentence is
not armed: a later restatement of it goes through the restatement review, not a mask. A secret is
the kept-secret path's (its marks and sweep): armed here as well, it was withheld twice, from the
user's own later statement and, when short, from another fact saying the same digits."""
# The kind the prepare finds as secrets in the taken texts (armed by the kept-secret path) and
# the request itself (it names the forget's own Search queries): never judged here.
_FOUND_KINDS: Final = frozenset({NeedleKind.SECRET, NeedleKind.REQUEST})
"""The sites that answer for a whole plan; a site for one target of it keeps its own answer,
since the plan's other targets are not applied yet."""
SCOPE_FAMILY: Final = "scope:"
_INCOMPLETE: Final = "remains"
_ROUTES: Final = {member.value: member for member in Route}


def needle_key(scope_id: str, plan_ref: str) -> str:
    """The Control key of a plan's needle set: the plan by digest, since a plan reference may
    hold the key's separator."""
    return f"{FAMILY}{scope_id}:{hashlib.sha256(plan_ref.encode(_UTF8)).hexdigest()}"


@dataclass
class _Plan:
    scope_kind: str
    scope_id: str
    read_seq: int
    needles: list[Needle]
    store: HookStore | None = None
    kept: tuple[str, ...] = ()
    referents: tuple[str, ...] = ()

    def surfaces(self, store: HookStore) -> StoreSurfaces:
        """The plan's surfaces in ``store``."""
        return StoreSurfaces(store, early_parts=getattr(store, "early_texts", None),
                             search_probe=getattr(store, "search_probe", None),
                             skip_missing=True, kept=self.kept, referents=self.referents)



def judged(needles: list[Needle]) -> list[Needle]:
    """Check numbers and whole identifiers. The later sweep owns passwords and secret parts."""
    secrets = [needle.text for needle in needles if needle.kind is NeedleKind.SECRET]
    return [needle for needle in needles if needle.kind not in _FOUND_KINDS and not (
        needle.kind is NeedleKind.VALUE and (not _checked_value(needle) or any(
            needle.text in value for value in secrets)))]


def _checked_value(needle: Needle) -> bool:
    """A number, date or identifier in its entirety, including any attached letters."""
    text = needle.text
    return needle.value_type is not ValueType.TEXT or not any(
        is_letter_number(char) and digit_value(char) is None for char in text
    ) or any(start == 0 and end == len(text) for _, start, end in identifier_spans(text))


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
        builder.kept = tuple(sorted({item.memory_id for item in facts.kept}))
        builder.referents = tuple(sorted(set(facts.referent_entity_ids)))
        approved = [take for take in facts.take if take.memory_id not in builder.kept]
        spans = [(span.evidence_id, span.byte_start, span.byte_end) for span in (
            *facts.withheld, *(span for take in approved if not take.whole
                               for span in take.withheld))]
        revisions = {take.memory_id: take.revision_id for take in approved if take.whole}
        originals = {take.memory_id: [(span.evidence_id, span.byte_start, span.byte_end)
                                      for span in take.withheld]
                     for take in approved if take.whole}
        collect(builder, store, memory_ids=revisions, revisions=revisions, originals=originals,
                spans=spans, name_row_ids=facts.name_row_ids, requests=facts.requests,
                asked_names=facts.asked_names, value_requests=facts.value_requests)
        try:
            store.write_control(needle_key(facts.scope_id, facts.plan_ref),
                                builder.sealed(store.bind_content))
        except Exception:  # the prepare goes on; this process keeps the needles
            LOG.warning("forget kernel: the needle set of plan %s was not stored",
                        facts.plan_ref, exc_info=True)
        self._keep(facts.plan_ref, _Plan(facts.scope_kind, facts.scope_id, facts.read_seq,
                                         builder.needles, store, builder.kept,
                                         builder.referents))

    def _plan(self, plan_ref: str, scope_id: str, scope_kind: str | None,
              store: HookStore) -> _Plan | None:
        with self._lock:
            known = self._plans.get(plan_ref)
        if known is not None and known.scope_id == scope_id and (
                scope_kind is None or known.scope_kind == scope_kind):
            return known
        stored = store.read_control(needle_key(scope_id, plan_ref))
        if stored is None:
            return None
        record = NeedleSetV1.model_validate(stored["value"], strict=False)
        if record.scope != scope_id or record.plan_ref != plan_ref:
            return None
        plan = _Plan(scope_kind or _scope_kind(store, scope_id), scope_id, record.read_seq,
                     open_needles(record, store.bind_content), kept=tuple(record.kept),
                     referents=tuple(record.referents))
        self._keep(plan_ref, plan)
        return plan

    def on_arm(self, event: ArmEvent) -> ArmResult | None:
        """The plan's armed forms for the hooks after this one.

        Arm only strict identifiers derived from accepted statements or withheld ranges."""
        from quotemem.service.forget_hooks import ArmResult

        store = event.store
        if store is None:
            return None
        plan = self._plan(event.plan_ref, event.scope_id, event.scope_kind, store)
        if plan is None or plan.read_seq > event.arm_seq:
            return None
        return ArmResult(
            needles=tuple(needle.text for needle in plan.needles
                          if needle.needle_class is NeedleClass.S and needle.kind in _ARMED
                          and needle.value_type is not ValueType.CURRENCY_AMOUNT
                          and identifier(needle.text)))

    def check(self, request: VerdictInput) -> Verdict | None:
        """The kernel's verdict for a site's plan; None when the site names no known plan."""
        if request.plan_ref is None or request.scope_id is None:
            return None
        # Only the site's own store: a store kept from the prepare may be closed by now.
        store = request.store
        if store is None:
            return None
        facts = request.facts
        plan = self._plan(request.plan_ref, request.scope_id,
                          None if facts is None else facts.scope_kind, store)
        if plan is None:
            return None
        route = _ROUTES.get(request.route or "", Route.STATEMENT)
        context = ConfirmContext(scope=plan.scope_id, plan_ref=request.plan_ref,
                                 read_seq=plan.read_seq, fence_seq=plan.read_seq, route=route)
        surfaces = plan.surfaces(store)
        surfaces.kept_values = tuple((span.evidence_id, span.byte_start, span.byte_end)
                                     for span in request.kept_values)
        verdict, _ = check_plan(context, judged(plan.needles), surfaces,
                                plan.scope_kind, g_policy=self.g_policy)
        self.last[request.plan_ref] = verdict
        return verdict

    def check_context(self, ctx: ConfirmContext) -> Verdict:
        """The kernel's verdict on one confirm of a plan this process prepared.

        Raises:
            LookupError: when this process holds no needles of the plan.
        """
        with self._lock:
            plan = self._plans.get(ctx.plan_ref)
        if plan is None or plan.store is None or plan.scope_id != ctx.scope:
            raise LookupError("This process holds no needles of the plan")
        verdict, _ = check_plan(ctx, judged(plan.needles), plan.surfaces(plan.store),
                                plan.scope_kind, g_policy=self.g_policy)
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

