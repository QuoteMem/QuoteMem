"""The kernel's verdict: clear only when nothing that must not remain is readable.

A hit of a strict needle on an enforced surface is a remain. A general hit (a short span, a
name, a statement, a sub-needle, a number inside a longer one) is a remain only when general
hits are enforced (``g_policy="enforce"``) and no record cleared it; otherwise it is counted:
a short span such as a name is as often another person's (a namesake) as the forgotten one's. A hit
on a shadow surface is logged. A surface that could not be read is unchecked, and anything unchecked
keeps the verdict from clear. A rule can only add remains (`ForceRemains`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import Final

from quotemem.core import service_log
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
           cleared: Collection[tuple[str, str]] = ()) -> Verdict:
    """The verdict on a plan's hits; only the count of shadow hits is logged."""
    counts: Counter[tuple[Surface, str, RemainKind]] = Counter()
    where: dict[tuple[Surface, str, RemainKind], set[tuple[tuple[int, int], ...]]] = {}
    logged = 0
    for hit in hits:
        if hit.surface in enforced_surfaces and enforced(
                hit, needles.get(hit.needle_id), g_policy, cleared):
            key = (hit.surface, hit.row_ref, _kind(hit))
            counts[key] += 1
            where.setdefault(key, set()).add(hit.spans)
            continue
        logged += 1
    for force in forced:
        for remain in force.remains:
            key = (remain.surface, remain.row_ref, remain.kind)
            counts[key] += remain.count
            where.setdefault(key, set()).add(remain.spans)
    # One hit whose bytes are not known leaves the whole message open.
    remains = [Remain(surface=surface, row_ref=row_ref, kind=kind, count=count,
                      spans=() if () in (found := where[surface, row_ref, kind])
                      else tuple(sorted({span for spans in found for span in spans})))
               for (surface, row_ref, kind), count in sorted(counts.items())]
    missing = sorted(set(unchecked))
    if logged:
        service_log.work(service_log.Place.FORGET_RECHECK, done=logged)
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
    counts wherever it is read.

    A value inside what a memory reads that the request offered (`Row.named`) counts: the
    votes on that memory say whose value it is."""
    needle = needles.get(hit.needle_id)
    if needle is None or needle.value_type is ValueType.CURRENCY_AMOUNT or not (
            row.kept or row.named):
        return False
    if not (
            needle.kind in _SHORT_KINDS or needle.parent_id is not None or (
                needle.kind is NeedleKind.SPAN and len(needle.text) < MIN_S_SPAN)):
        return False
    ranges = row.kept if needle.kind is NeedleKind.VALUE else (*row.kept, *row.named)
    return any(start <= hit.start and hit.end <= end for start, end in ranges)


@dataclass
class _Days:
    """The whole dates of a plan that other facts share.

    A date the request writes counts wherever it is read. Any other is a day: inside the
    statement of a memory the request did not offer, and the words that memory quotes, it is
    the day of that memory's own fact. Nobody was asked whether that fact tells what went, so
    the verdict still names it (``RemainKind.OWN_DAY``)."""

    surfaces: StoreSurfaces
    needles: Set[str]
    _given: dict[str, set[str]] = field(default_factory=lambda: dict[str, set[str]]())
    _quoted: dict[str, Mapping[str, Sequence[tuple[int, int]]]] = field(
        default_factory=lambda: dict[str, Mapping[str, Sequence[tuple[int, int]]]]())

    def own(self, row: Row, hit: Hit) -> bool:
        """Whether ``hit`` is such a day. The current statements are read first."""
        if hit.needle_id not in self.needles:
            return False
        given = self._given.setdefault(hit.needle_id, set())
        if row.surface is Surface.MEMORY_HEAD and row.memory not in self.surfaces.offered:
            given.add(row.memory)
        if row.memory:
            return row.memory in given
        if hit.needle_id not in self._quoted:
            self._quoted[hit.needle_id] = self.surfaces.quoted(given)
        quotes = self._quoted[hit.needle_id].get(hit.row_ref, ())
        return bool(hit.spans) and all(any(
            low <= start and end <= high for low, high in quotes) for start, end in hit.spans)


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
    hits that count against it."""
    from quotemem.store.occurrences import kernel_reader

    matcher = Matcher(needles, map_g=g_policy is GPolicy.ENFORCE)
    # A row whose occurrence record rules every needle out is not scanned again (the setting
    # of ``store.occurrences``); the reader is taken before the first row is read.
    reader = kernel_reader(surfaces.store, matcher)
    scan = matcher.scan if reader is None else reader.scan
    hits: list[Hit] = []
    shared: list[Hit] = []
    heads: set[str] = set()
    stored: set[tuple[str, str]] = set()
    days = _Days(surfaces, {needle.id for needle in needles if (
        needle.value_type is ValueType.DATE and needle.source_ref != ctx.plan_ref)})
    for row in surfaces.rows(scope_kind, ctx.scope, search_probes(needles)):
        if row.surface is Surface.MEMORY_HEAD:
            heads.add(row.row_ref)
        for hit in scan(row):
            if row.surface is not Surface.SEARCH_STATE:
                stored.update(((hit.needle_id, hit.row_ref), (hit.needle_id, row.surface.value)))
            elif (hit.needle_id, hit.row_ref) in stored or row.row_ref in heads and (
                    hit.needle_id, Surface.EVIDENCE.value) in stored:
                # Search shows messages, and memories with the words they quote. What it shows
                # of a stored text is judged where that text is read.
                continue
            if row.parts and enforced(hit, None, g_policy, ()):
                hit = hit.model_copy(update={"spans": row.bytes_of(hit.start, hit.end)})
            if not kept_read(row, hit, matcher.needles):
                (shared if days.own(row, hit) else hits).append(hit)
    verdict = decide(hits, matcher.needles, enforced_surfaces=ENFORCED, forced=forced,
                     unchecked=surfaces.unchecked, g_policy=g_policy)
    named = decide(shared, matcher.needles, enforced_surfaces=ENFORCED, g_policy=g_policy).remains
    return verdict.model_copy(update={"remains": [*verdict.remains, *(
        remain.model_copy(update={"kind": RemainKind.OWN_DAY}) for remain in named)]}), hits
