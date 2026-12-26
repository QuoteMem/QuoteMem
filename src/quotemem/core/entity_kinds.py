"""The broad types extraction names and the closed kinds a reader may show."""

from __future__ import annotations

import unicodedata
from typing import Final, Literal, cast, get_args

from quotemem.core import privacy_epoch
from quotemem.core.category_terms import category_terms

type EntityType = Literal["user", "person", "pet", "project", "place", "organization", "group",
                          "activity", "object", "event", "other"]
ENTITY_TYPES: Final[frozenset[str]] = frozenset(get_args(EntityType.__value__)) - {"user", "other"}
"""Only the virtual user can be a user. Unknown stored types stay private."""

AGENT_TYPES: Final[dict[str, EntityType]] = {
    "person": "person", "animal": "pet", "organization": "organization", "project": "project",
    "thing": "object",
}
"""Example spellings in the agent template, in prompt order."""
AGENT_EXAMPLES: Final = ", ".join(tuple(AGENT_TYPES)[:-1]) + " or " + next(reversed(AGENT_TYPES))
V50_EXAMPLES: Final = f"{AGENT_TYPES['person']} or {AGENT_TYPES['animal']}"
GROUP: Final = "group of people"
PLACE_TYPES: Final = frozenset({
    "place", "location", "city", "town", "country", "region", "mountain", "lake",
    "river", "landmark", "building", "room", "venue", "address", "site", "area",
})
OWNED_ONLY_TYPES: Final = frozenset({"object", "thing", "item", "device", "drive", "folder"})
"""Generic objects need a name or owner under the agent entity rule."""


def named_animals(text: str) -> frozenset[str]:
    """The species a type or description names, excluding generic animal words."""
    from quotemem.core.forget_detail import thing_noun
    from quotemem.core.forget_match import named_ties, ties

    text = unicodedata.normalize("NFKC", text)
    words = text.rsplit(maxsplit=1)
    noun = thing_noun(words[-1]) if words else None
    found = named_ties(text)
    if noun:
        found = found.union((noun,))
    return found & ties("pet")


@privacy_epoch.memo(maxsize=256)
def graph_type(stored: str) -> EntityType:
    """Map a stored type to a display kind without disclosing the stored text."""
    folded = unicodedata.normalize("NFKC", stored).casefold().strip()
    words = folded.replace("-", " ").replace("_", " ").split()
    if not words:
        return "other"
    head = words[-1]
    if head in ENTITY_TYPES:
        return cast(EntityType, head)
    if head in AGENT_TYPES:
        return AGENT_TYPES[head]
    if head == "organisation":
        return "organization"
    if head in PLACE_TYPES:
        return "place"
    if head in OWNED_ONLY_TYPES:
        return "object"

    # Templates load before the rules that interpret declarations and ties.
    from quotemem.core.forgotten_names import kind_of
    from quotemem.core.judge_structure import GROUP_NOUNS

    kind = kind_of("", head)
    if kind.animal or "animal" in category_terms((folded,)) or named_animals(head):
        return "pet"
    if " ".join(words) == GROUP or head in GROUP_NOUNS:
        return "group"
    return "person" if kind.person else "other"
