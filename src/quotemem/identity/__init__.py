"""Identity decisions an Add records on entity and name rows, and their readers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, cast

from quotemem.identity.index import TIE_INDEX, IdentityIndex

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import HookStore, PrepareFacts, VerdictInput, Veto

MAX_PAGE: int = 512
"""Rows one read of the scope's entities pages."""


def _entities(store: HookStore, scope_kind: str, scope_id: str) -> Iterator[dict[str, Any]]:
    """The scope's active entity rows, paged through the store's entity index."""
    from quotemem.store.indexed import EntityRows

    query = EntityRows(scope_kind=cast(Any, scope_kind), scope_id=scope_id, state="active")
    after: str | None = None
    while True:
        page = store.indexed_reader().page(query, after=after, limit=MAX_PAGE)
        yield from page
        if len(page) < MAX_PAGE:
            return
        after = str(page[-1]["object_id"])


def _readable(store: HookStore, facts: PrepareFacts) -> list[dict[str, Any]] | None:
    """The scope's active entity rows through ``store``, or None when the store is closed."""
    try:
        return list(_entities(store, facts.scope_kind, facts.scope_id))
    except RuntimeError:
        return None


def held_veto(request: VerdictInput) -> Veto:
    """Stop a ``verified`` answer that may leave a fact held apart from what a forget took.

    A forget that resolves the entities it takes (``PrepareFacts.referent_entity_ids``) takes
    what the Add held apart from them by the record on each minted entity's row. A minted entity
    of the scope whose record is not complete (its commit could not build it) may be held apart
    from one of them, and nothing tells: the answer is ``incomplete`` with that entity as what
    remains. Any other forget, and a scope whose minted entities all carry a complete record,
    is left as it is.
    """
    from quotemem.service.forget_hooks import VETO_CLEAR, RemainRef, Veto, facts_of, running

    facts = request.facts or facts_of(request.plan_ref) or running()[0]
    if facts is None or not facts.referent_entity_ids:
        return VETO_CLEAR
    rows = _readable(request.store, facts) if request.store is not None else None
    if rows is None and facts.store is not None:
        # The prepare's store: closed when a runtime of this process was replaced since.
        rows = _readable(facts.store, facts)
    if rows is None:
        return VETO_CLEAR
    index = IdentityIndex(rows, ())
    undecided = sorted(index.undecided(row["object_id"] for row in rows))
    if not undecided:
        return VETO_CLEAR
    return Veto(clear=False, kind="remains", remains=tuple(
        RemainRef(surface="identity", row_ref=f"entity:{entity}", kind="held_apart_unknown")
        for entity in undecided))


def install(hooks: object) -> None:
    """Register the identity verdict veto and the tie index's listener with the service's
    hook registry."""
    from quotemem.service.forget_hooks import ForgetHooks

    registry = cast(ForgetHooks, hooks)
    if held_veto not in registry.verdict_veto:
        registry.verdict_veto.append(held_veto)
    if TIE_INDEX.published not in registry.published_listeners:
        registry.published_listeners.append(TIE_INDEX.published)
