"""Rebind a fact without changing its words or evidence."""

from quotemem.core.entities import (
    DESCRIPTIVE,
    NAME,
    MemorySnapshotV2,
    NamingAnnotationV1,
    StoredNameKind,
)
from quotemem.core.statement import name_norm
from quotemem.structure.read import binding_of, structure_of
from quotemem.structure.records import MemoryStructureV1, StructureMentionV1, StructureTieV1


def rebound(snapshot: MemorySnapshotV2, source: str, target: str,
            alias: str | None = None, *, name: str | None = None) -> MemorySnapshotV2:
    """Replace every occurrence of the anchor, maintaining the derived name keys."""
    primary = target if snapshot.entity_id == source else snapshot.entity_id
    about = {target if entity == source else entity for entity in snapshot.about_entity_ids}
    names: dict[tuple[str, str, StoredNameKind], NamingAnnotationV1] = {}
    alias_norm = name_norm(alias) if alias is not None else None
    for entry in snapshot.naming:
        entity = target if entry.entity_id == source else entry.entity_id
        norm = name_norm(entry.name)
        kind = entry.name_kind
        if (entry.entity_id == source and kind == NAME) or (
            entity == target and norm == alias_norm and kind == DESCRIPTIVE
        ):
            kind = "alias"
        names[(entity, norm, kind)] = NamingAnnotationV1(
            entity_id=entity, name=entry.name, name_kind=kind)
    if alias is not None and alias_norm is not None:
        names[(target, alias_norm, "alias")] = NamingAnnotationV1(
            entity_id=target, name=alias, name_kind="alias")
    if name is not None:
        norm = name_norm(name)
        names.pop((target, norm, "alias"), None)
        names[(target, norm, NAME)] = NamingAnnotationV1(
            entity_id=target, name=name, name_kind=NAME)
    rebound = MemorySnapshotV2.model_validate({
        **snapshot.model_dump(mode="python"), "entity_id": primary,
        "about_entity_ids": sorted(about - {primary}), "naming": list(names.values()),
    })
    structure = structure_of(snapshot)
    if not isinstance(structure, MemoryStructureV1) or rebound == snapshot:
        return rebound

    # The source bytes and their offsets did not change. Rebind ownership to the new
    # anchors, and flag competing records that collapse onto the same key.
    mentions: dict[tuple[str, tuple[int, ...], tuple[int, ...]], StructureMentionV1 | None] = {}
    for mention in structure.mentions:
        if mention.entity_id == source:
            mention = mention.model_copy(update={"entity_id": target})
        if mentions.setdefault(mention.order_key, mention) != mention:
            mentions[mention.order_key] = None
    ties: dict[str, StructureTieV1 | None] = {}
    for tie in structure.ties:
        if tie.entity_id == source:
            tie = tie.model_copy(update={"entity_id": target})
        if ties.setdefault(tie.entity_id, tie) != tie:
            ties[tie.entity_id] = None
    kept_mentions = [mention for _, mention in sorted(mentions.items()) if mention is not None]
    kept_ties = [tie for _, tie in sorted(ties.items()) if tie is not None]
    dropped = len(mentions) - len(kept_mentions) + len(ties) - len(kept_ties)
    rebound_structure = structure.model_copy(update={
        "binding": binding_of(rebound), "mentions": kept_mentions, "ties": kept_ties,
        "dropped": structure.dropped + dropped,
    })
    return rebound.model_copy(update={"structure": rebound_structure})
