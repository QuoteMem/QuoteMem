"""The kernel's verdict: clear only when nothing that must not remain is readable.

A hit of a strict needle on an enforced surface is a remain. A general hit (a short span, a
name, a statement, a sub-needle, a number inside a longer one) is a remain only when general
hits are enforced (``g_policy="enforce"``) and no record cleared it; otherwise it is logged by ids:
a short span such as a name is as often another person's (a namesake) as the forgotten one's. A hit
on a shadow surface is logged. A surface that could not be read is unchecked, and anything unchecked
keeps the verdict from clear. A rule can only add remains (`ForceRemains`).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from enum import StrEnum, auto
from typing import Final

from quotemem.forget_kernel.api import (
    ConfirmContext,
    ForceRemains,
    Hit,
    Needle,
    NeedleClass,
    NeedleKind,
    Remain,
    RemainKind,
    Surface,
    ValueType,
    Verdict,
)
from quotemem.forget_kernel.matcher import Matcher, PossibleValue
from quotemem.forget_kernel.needles import MIN_S_SPAN
from quotemem.forget_kernel.surfaces import ENFORCED, Row, StoreSurfaces
from quotemem.forget_kernel.views import View


class GPolicy(StrEnum):
    """Whether general hits decide (``enforce``) or are logged (``shadow``)."""

    SHADOW = auto()
    ENFORCE = auto()


LOG: Final = logging.getLogger("quotemem.forget_kernel")


def enforced(hit: Hit, needle: Needle | None, g_policy: GPolicy,
             cleared: Collection[tuple[str, str]]) -> bool:
    """Whether ``hit`` keeps the forget from being complete."""
    del needle
    if hit.needle_class is NeedleClass.S or isinstance(hit, PossibleValue):
        return True
    return g_policy is GPolicy.ENFORCE and (hit.needle_id, hit.row_ref) not in cleared


def _kind(hit: Hit) -> RemainKind:
    return RemainKind.EXACT if hit.view == View.RAW else RemainKind.FORM


def decide(hits: Iterable[Hit], needles: Mapping[str, Needle], *,
           enforced_surfaces: Collection[Surface],
           forced: Iterable[ForceRemains] = (),
           unchecked: Iterable[Surface] = (),
           g_policy: GPolicy = GPolicy.SHADOW,
           cleared: Collection[tuple[str, str]] = (),
           plan_ref: str = "") -> Verdict:
    """The verdict on a plan's hits; general and shadow hits are logged by ids only."""
    counts: Counter[tuple[Surface, str, RemainKind]] = Counter()
    logged = 0
    for hit in hits:
        if hit.surface in enforced_surfaces and enforced(
                hit, needles.get(hit.needle_id), g_policy, cleared):
            counts[(hit.surface, hit.row_ref, _kind(hit))] += 1
            continue
        logged += 1
        LOG.info("forget kernel shadow hit plan=%s needle=%s class=%s surface=%s row=%s view=%s",
                 plan_ref, hit.needle_id, hit.needle_class, hit.surface, hit.row_ref, hit.view)
    for force in forced:
        for remain in force.remains:
            counts[(remain.surface, remain.row_ref, remain.kind)] += remain.count
    remains = [Remain(surface=surface, row_ref=row_ref, kind=kind, count=count)
                 for (surface, row_ref, kind), count in sorted(counts.items())]
    missing = sorted(set(unchecked))
    if logged:
        LOG.info("forget kernel plan=%s shadow_hits=%d remains=%d", plan_ref, logged,
                 len(remains))
    return Verdict(clear=not remains and not missing, remains=remains, unchecked=missing)


def kept_read(row: Row, hit: Hit, needles: Mapping[str, Needle]) -> bool:
    """Whether ``hit`` is a value, a name or a short span inside what a memory the prepare's
    judge kept reads (`Row.kept`): the judge found that memory states another fact, so the
    same date, number or name there is that fact's (a namesake, a same-day event, a date with
    a code's digits), not the forgotten one left readable. A span of `MIN_S_SPAN` characters
    or a statement found there still counts. A complete currency amount also counts
    when the currency and full numeric value agree.

    The kernel's needle classifier defines the boundary between strict and general spans
    (`needles.needle_class`, docs/forgetting.md). Below the bound, only a run of `MIN_S_RUN`
    digits can be strict. A hit on such a run, such as "120719" inside a kept "12-07-19",
    is ignored inside the kept span. A span of `MIN_S_SPAN` characters or more still
    counts wherever it is read."""
    needle = needles.get(hit.needle_id)
    if needle is None or needle.value_type is ValueType.CURRENCY_AMOUNT or not row.kept:
        return False
    if not (
            needle.kind in _SHORT_KINDS or needle.parent_id is not None or (
                needle.kind is NeedleKind.SPAN and len(needle.text) < MIN_S_SPAN)):
        return False
    return any(start <= hit.start and hit.end <= end for start, end in row.kept)


_SHORT_KINDS: Final = frozenset({NeedleKind.VALUE, NeedleKind.NAME})
MAX_PROBES: Final = 3


def search_probes(needles: Iterable[Needle]) -> list[str]:
    """The texts Search is probed with: the longest strict and name needles, at most 3."""
    chosen = sorted((needle.text for needle in needles
                     if needle.needle_class is NeedleClass.S or needle.kind is NeedleKind.NAME),
                    key=lambda text: (-len(text), text))
    return list(dict.fromkeys(chosen))[:MAX_PROBES]


def check_plan(ctx: ConfirmContext, needles: Sequence[Needle], surfaces: StoreSurfaces,
               scope_kind: str, *, g_policy: GPolicy = GPolicy.SHADOW,
               forced: Iterable[ForceRemains] = (),
               ) -> tuple[Verdict, list[Hit]]:
    """Scan every enforced surface of the plan's scope for its needles; the verdict and the
    hits it read."""
    from quotemem.store.occurrences import kernel_reader

    matcher = Matcher(needles, map_g=g_policy is GPolicy.ENFORCE)
    # A row whose occurrence record rules every needle out is not scanned again (the setting
    # of ``store.occurrences``); the reader is taken before the first row is read.
    reader = kernel_reader(surfaces.store, matcher)
    scan = matcher.scan if reader is None else reader.scan
    hits = [hit for row in surfaces.rows(scope_kind, ctx.scope, search_probes(needles))
            for hit in scan(row) if not kept_read(row, hit, matcher.needles)]
    verdict = decide(hits, matcher.needles, enforced_surfaces=ENFORCED, forced=forced,
                     unchecked=surfaces.unchecked, g_policy=g_policy,
                     plan_ref=ctx.plan_ref)
    return verdict, hits
