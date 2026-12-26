"""The fields the console needs from a graph or a page of conversations."""

from __future__ import annotations

from typing import cast


def hue_anchors(graph: dict[str, object]) -> dict[str, object]:
    """Only subjects and their ties determine chip colours. The user has a fixed hue."""
    entities = cast(list[dict[str, object]], graph["entities"])
    memories = cast(list[dict[str, object]], graph["memories"])
    anchors = ("memory_id", "entity_id", "about_entity_ids")
    return {
        "entities": [{"entity_id": e["entity_id"]} for e in entities],
        "memories": [{key: m[key] for key in anchors} for m in memories
                     if m["entity_id"] != "user" or m["about_entity_ids"]],
    }


def conversation_page(page: dict[str, object]) -> dict[str, object]:
    """The list shows the service's counts. Message pages carry the links."""
    for entry in cast(list[dict[str, object]], page["sessions"]):
        entry.pop("memory_ids", None)
    return page
