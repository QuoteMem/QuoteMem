"""Typed model decisions: one envelope (`typed_call`), one vote table (`policy`) and one
record (`records`) for every model decision on the forget path.

`install` registers the forget's judgments between its arm point and its apply point on the
``prejudge`` hook: the masked adjudication of the kernel's general hits and the semantic
check (``forget_kernel.adjudicate``, ``forget_kernel.semantic``). They run only when the
forget switches have ``adjudicate`` on and the store gives a judge transport; otherwise
nothing is sent and nothing is judged.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import Judgment, PrejudgeInput

_log = logging.getLogger(__name__)


def _switched_on() -> bool:
    """Whether the forget switches have ``adjudicate`` on."""
    from quotemem.service.forget_switches import switches

    return switches().adjudicate


def _names(store: Any, scope_kind: str, scope_id: str) -> Any:
    from quotemem.store.indexed import MAX_PAGE_SIZE, EntityNameRows

    cache: dict[str, list[str]] = {}

    def names(entity_id: str) -> list[str]:
        if entity_id not in cache:
            query = EntityNameRows(scope_kind=scope_kind, scope_id=scope_id,  # type: ignore[arg-type]
                                   entity_id=entity_id)
            found: list[str] = []
            after: str | None = None
            while True:
                page = store.indexed_reader().page(query, after=after, limit=MAX_PAGE_SIZE)
                found += [str(row["name"]) for row in page]
                if len(page) < MAX_PAGE_SIZE:
                    break
                after = str(page[-1]["object_id"])
            cache[entity_id] = found
        return cache[entity_id]

    return names


def prejudge(request: PrejudgeInput) -> Sequence[Judgment]:
    """The ``prejudge`` hook: adjudicate the kernel's general hits, then check the references'
    neighbours and the delta, before the apply. Judgments carry ids only."""
    from quotemem.forget_kernel.adjudicate import (
        REMAIN,
        HookAdjudication,
        KeptBook,
        adjudicate_hits,
    )
    from quotemem.forget_kernel.semantic import HookSemantic, StoreHeads, check
    from quotemem.service.forget_hooks import Judgment

    store, facts = request.store, request.facts
    if store is None or facts is None or not _switched_on():
        return ()
    send = getattr(store, "judge_send", None)
    if send is None:
        return ()
    book = KeptBook(cast(Any, store))
    pick_rows = [row if ":" in row else f"item:{row}" for row in request.pick_rows]
    adjudication = HookAdjudication(
        mode="on", scope_id=facts.scope_id, plan_ref=facts.plan_ref,
        store_version=request.store_version, applied=request.applied,
        forgotten=request.entity_closure, pick_rows=pick_rows, takes=facts.take,
        masker=request.masker, rows=cast(Any, store), book=book,
        names=_names(store, facts.scope_kind, facts.scope_id), send=send,
        bind=store.bind_content)
    try:
        adjudicated = adjudicate_hits(adjudication, request.g_hits, book, facts.scope_id)
    except Exception:  # a judgment never fails the forget: no judgment, the hits stay unjudged
        _log.warning("Adjudication failed; the G hits stay unjudged", exc_info=True)
        return ()
    kept = [(found.row, found.seq) for found in adjudicated if found.outcome == REMAIN]
    semantic = HookSemantic(
        mode="on", scope_id=facts.scope_id, plan_ref=facts.plan_ref,
        store_version=request.store_version, applied=request.applied, takes=facts.take,
        kept=kept, delta=request.delta_rows, rows=cast(Any, store),
        heads=StoreHeads(cast(Any, store), facts.scope_id), book=book, send=send,
        bind=store.bind_content)
    try:
        restated = check(semantic)
    except Exception:  # the same for the semantic check
        _log.warning("The semantic check failed; it reports nothing", exc_info=True)
        restated = []
    return (*(Judgment(found.row, found.seq, found.needle_id, found.outcome,
                       found.remain_kind) for found in adjudicated),
            *(Judgment(found.row, found.seq, "", REMAIN, found.kind) for found in restated))


def install(hooks: object) -> None:
    """Register `prejudge` on the forget hooks (``service/forget_hooks.py``)."""
    from quotemem.service.forget_hooks import ForgetHooks

    if isinstance(hooks, ForgetHooks):
        hooks.prejudge.append(prejudge)
