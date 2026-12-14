"""The structure field as a ``commit_fields`` builder (``service/forget_hooks``).

Before a component commit's transaction, `build_fields` gives each revision it writes from an
extraction candidate the structure that candidate's reply named (``structure.fields``): the
snapshot with its ``structure`` and the matching ``content_hash``. It reads the candidate's
slot entities and reply position from the hook's input, the quotes' readable bytes and the
scope's names from the store, and the scope's tie holders from the identity index when it has
them. It writes nothing; a revision it cannot build for keeps its snapshot as it is.

The builder is registered only while the forget switch ``structure`` is on
(``structure.install``); off, no commit reads or changes anything here.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, cast

from quotemem.core.entities import DESCRIPTIVE, USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.identity import integrity_digest
from quotemem.service.forget_hooks import CandidateSlots, CommitFieldsInput, HookStore
from quotemem.service.forget_switches import switches
from quotemem.store.indexed import MAX_PAGE_SIZE, EntityNameRows, IndexedQuery
from quotemem.structure.build import ScopeSignals
from quotemem.structure.fields import structure_for
from quotemem.structure.records import TIE_KINDS

ITEM: Final = "item"
REVISION: Final = "revision"
ENTITY_NAME: Final = "entity_name"
"""Row kinds of the commit's written rows."""

TieHolders = Callable[[HookStore, str, str], frozenset[str] | None]
"""The identity index's ``tie_holders(store, scope_id, tie)``: None while not known."""


def readable_part(row: Mapping[str, Any] | None, byte_start: int, byte_end: int) -> str | None:
    """The text of a range of one Evidence part, or None unless every byte is readable.

    Args:
        row: The part's stored row, or None when gone.
        byte_start: The range's first byte, in message coordinates.
        byte_end: The range's end, in message coordinates.

    Returns:
        str | None: The text; None when the part is gone (an erased part keeps no range), the
            range leaves it, or any withheld range overlaps it.
    """
    if row is None:
        return None
    if not row["byte_start"] <= byte_start < byte_end <= row["byte_end"]:
        return None
    for span in row.get("withheld_spans") or ():
        if span["byte_start"] < byte_end and byte_start < span["byte_end"]:
            return None
    data = str(row["text"]).encode("utf-8")
    try:
        return data[byte_start - row["byte_start"]:byte_end - row["byte_start"]].decode("utf-8")
    except UnicodeDecodeError:
        return None


def _pages(store: HookStore, query: IndexedQuery) -> list[dict[str, Any]]:
    reader = store.indexed_reader()
    found: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        found += page
        if len(page) < MAX_PAGE_SIZE:
            return found
        after = str(page[-1]["object_id"])


def _tie_holders_reader() -> TieHolders | None:
    """The identity index's tie holders, when the identity package provides them."""
    module = importlib.import_module("quotemem.identity.index")
    found = getattr(module, "tie_holders", None)
    return cast(TieHolders, found) if callable(found) else None


def _signals(request: CommitFieldsInput, store: HookStore, scope_kind: str,
             snapshot: MemorySnapshotV2) -> ScopeSignals:
    """The user's names, every holder of each name the version's anchors bear (stored and
    written in this commit), and the scope's tie holders when all are known."""
    written_names = list(_written(request).get(ENTITY_NAME, {}).values())
    norms: set[str] = set()
    for anchor in set(snapshot.anchors) - {USER}:
        query = EntityNameRows(scope_kind=cast(Any, scope_kind), scope_id=request.scope_id,
                               entity_id=anchor)
        # A descriptive name is a label, never a stored name that confirms a binding
        # (core/entities.StoredNameKind).
        norms.update(str(row["name_norm"]) for row in _pages(store, query)
                     if row["name_kind"] != DESCRIPTIVE)
        norms.update(str(row["name_norm"]) for row in written_names
                     if row.get("entity_id") == anchor and row.get("name_kind") != DESCRIPTIVE)
    holders: dict[str, set[str]] = {}
    ordered = sorted(norms)
    for start in range(0, len(ordered), 32):
        query = EntityNameRows(scope_kind=cast(Any, scope_kind), scope_id=request.scope_id,
                               name_norms=tuple(ordered[start:start + 32]))
        for row in _pages(store, query):
            if row["name_kind"] != DESCRIPTIVE:
                holders.setdefault(str(row["name"]).casefold(), set()).add(str(row["entity_id"]))
    for row in written_names:
        if str(row.get("name_norm")) in norms and row.get("name_kind") != DESCRIPTIVE:
            holders.setdefault(str(row["name"]).casefold(), set()).add(str(row["entity_id"]))
    ties: dict[str, frozenset[str]] | None = None
    reader = _tie_holders_reader()
    if reader is not None:
        ties = {}
        for tie in TIE_KINDS:
            found = reader(store, request.scope_id, tie)
            if found is None:
                ties = None
                break
            ties[tie] = found
    return ScopeSignals(request.user_names(),
                        {name: frozenset(found) for name, found in holders.items()}, ties)


def _written(request: CommitFieldsInput) -> dict[str, dict[str, Mapping[str, Any]]]:
    """The commit's written rows by kind, then by id."""
    found: dict[str, dict[str, Mapping[str, Any]]] = {}
    for kind, row in request.written:
        found.setdefault(kind, {})[str(row.get("object_id"))] = row
    return found


def build_fields(request: CommitFieldsInput) -> dict[str, dict[str, object]]:
    """The ``snapshot`` and ``content_hash`` of each revision whose structure can be built.

    Args:
        request: The commit's rows, candidates and store.

    Returns:
        dict[str, dict[str, object]]: By revision row ref; empty while the switch is off.
    """
    store = request.store
    if not switches().structure or store is None or not request.revision_positions:
        return {}
    slots: Mapping[tuple[str, int, int], CandidateSlots] = {
        candidate.position_key: candidate for candidate in request.candidates}
    written = _written(request)
    items = written.get(ITEM, {})
    revisions = {f"{REVISION}:{object_id}": row
                 for object_id, row in written.get(REVISION, {}).items()}

    def quote_text(span: QuoteSpanV1) -> str | None:
        (row,) = store.get_rows("evidence", [span.evidence_id])
        return readable_part(row, span.byte_start, span.byte_end)

    built: dict[str, dict[str, object]] = {}
    for ref, key in request.revision_positions.items():
        row, candidate = revisions.get(ref), slots.get(key)
        if row is None or candidate is None:
            continue
        entities: Sequence[str | None] = candidate.anchors
        if any(entity is None for entity in entities):
            continue
        snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
        item = items.get(str(row["memory_id"]))
        if snapshot.erased or snapshot.structure is not None or item is None:
            continue
        scope_kind = str(item["scope_kind"])
        made = structure_for(
            snapshot, extraction_ref=candidate.extraction_ref, position=candidate.position,
            slot_entities=[cast(str, entity) for entity in entities], quote_text=quote_text,
            signals=_signals(request, store, scope_kind, snapshot))
        if made is None:
            continue
        rich = MemorySnapshotV2.model_validate(
            {**snapshot.model_dump(mode="json"), "structure": made.model_dump(mode="json")})
        built[ref] = {"snapshot": rich.model_dump(mode="json"),
                      "content_hash": str(integrity_digest(rich))}
    return built
