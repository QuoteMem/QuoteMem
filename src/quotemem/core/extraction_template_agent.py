"""Extraction prompt template agent-v2: template v50 with the ``agent`` Add mode's rules.

The ``agent`` Add mode (``core/extraction_policy.AddMode``) fills a long-lived memory from live
chat a few turns at a time, so a batch often holds a fact and its correction, a mixed
sentence, or a question the user asks the assistant. Template v50 (``extraction_template_v50``)
stays the benchmark modes' template unchanged; this template is v50 with five of its
sentences replaced (`AGENT_RULES`), and only the ``agent`` policy names its digest
(``EXTRACTION_TEMPLATE_DIGESTS``):

- Latest value. v50 says "When the fresh sources state an assertion and
  then its correction, extract both." In one plugin batch ("我住在成都武侯区。" then
  "Correction: last month I moved from Chengdu to Xiamen, and I live in Xiamen now.") both
  facts went to one judge round as siblings, and in four Adds of eight the old city stayed
  current beside the new one or the new state was folded into the move event, so no
  residence was current. The agent template asks for the latest value only, as a plain fact:
  with ``corrects_text`` naming a value no memory holds, the fact waited as
  ``correction_target_unresolved`` or lost its review (three Adds of twelve).
- Atomic statements. "I only drink green tea — 我从来不喝咖啡" was stored as one
  statement, so forgetting the tea also forgot the coffee, and the judge refused other
  compounds ("lives in Xiamen now, having moved from Chengdu") as ``not_atomic``, losing both
  claims. A sentence joining claims that are not items of one list gives one fact per claim,
  across languages.
- Questions. "What sport do I play?" gave "The user plays a sport". A question states
  nothing about the user, not even what it presupposes; a fact said in passing inside a
  request is still a fact.
- Entities. v50 makes "an introduced entity no entry fits" new "however sparse", so a plugin
  Add of "clean up the WeChat and QQ chat records on the C drive" minted "chat records" and "the
  C drive" as nameless entities, which the console drew as unnamed planets. Under the agent
  template an entity is a specific one the sources may refer to again (a person or group, any
  animal, an organization, a project, a specific owned or named thing), except the kinds
  `NOT_SUBJECTS` lists (a blacklist): places, apps and products, generic
  objects and files, events, times, quantities and topics stay words in the fact, anchored to
  its entities or to the user who told it ("The user climbed 黄山."). A named entity keeps its
  name; one without a name is a specific referent ("my neighbour") whose descriptor is the
  phrase its statements name it by, which the commit gives it as its descriptive name
  (``core/entities.StoredNameKind``). Admission masks a declaration of a listed type
  (``ingestion/extraction_admission.not_a_subject``) or a nameless one whose descriptor is no
  label (``unlabelled``), and anchors a nameless one only to a fact whose statement holds its
  descriptor, so no subject is nameless. v50's anchor example (a kayak) becomes a dog.

The user wording ("the authenticated user is \"the user\"") is v50's, so admission's
``user_unattested`` guard (``ingestion/extraction_admission.USER_FORMS``) reads it unchanged.
"""

from __future__ import annotations

import hashlib
from typing import Final

from quotemem.core.extraction_template_v50 import WORKFLOW_EXTRACTION_TEMPLATE_V50
from quotemem.core.identity import IntegrityDigest

_V50_ATOMIC: Final = "One fact per statement, every clause's fact once. "
_V50_SKIP: Final = (
    "Skip greetings, thanks, small talk, filler, remarks about the conversation, unanswered "
    "questions and claims about people in general. "
)
_V50_CORRECTION: Final = (
    "When the fresh sources state an assertion and then its correction, extract both. "
)
_V50_NEW_ENTITY: Final = (
    "An introduced entity no entry fits is new however sparse: new_entities {handle N1 to N32, "
    "name as written or null, descriptor, broad type (e.g. person or pet)}. "
)
NOT_SUBJECTS: Final[tuple[tuple[str, str, frozenset[str]], ...]] = (
    ("places and locations", "\"黄山\", \"Hangzhou\", \"the C drive\", \"a room\"",
     frozenset({"place", "location", "city", "town", "country", "region", "mountain", "lake",
                "river", "landmark", "building", "room", "venue", "address", "site", "area"})),
    ("apps, software, products and brands", "\"WeChat\", \"QQ\"",
     frozenset({"app", "application", "software", "product", "brand", "service", "website",
                "platform", "program", "game"})),
    ("generic objects, materials, files and categories", "\"chat records\", \"documents\"",
     frozenset({"file", "document", "record", "records", "material", "category", "data"})),
    ("events, activities and meetings", "\"a meeting\"",
     frozenset({"event", "activity", "meeting", "trip", "holiday", "party", "appointment"})),
    ("times and dates", "", frozenset({"time", "date", "period", "day"})),
    ("quantities and amounts", "", frozenset({"quantity", "amount", "number", "money"})),
    ("abstract topics and ideas", "", frozenset({"topic", "idea", "concept", "subject",
                                                  "skill", "hobby"})),
)
"""What is never an entity under the agent template, the one list of it (a blacklist: a kind
of subject the list does not name is a subject): each category's words in the template, its
examples, and the declared types (folded) admission masks ``not_a_subject``
(``ingestion/extraction_admission.not_a_subject``). Move a category in or out here; the
template and admission both follow."""
NOT_SUBJECT_TYPES: Final = frozenset(
    kind for _words, _examples, types in NOT_SUBJECTS for kind in types)
"""Every declared type of `NOT_SUBJECTS`."""
OWNED_ONLY_TYPES: Final = frozenset({"object", "thing", "item", "device", "drive", "folder"})
"""Generic object types: one without a name is a subject only when the reply gives its owner
(``owner``: "the user's red bike"), else it is the generic object `NOT_SUBJECTS` lists ("the C
drive")."""
_V50_ANCHOR_EXAMPLE: Final = "(\"Al's kayak Skiff leaks\": Skiff, then Al)"

AGENT_RULES: Final = {
    _V50_ANCHOR_EXAMPLE: "(\"Al's dog Rex limps\": Rex, then Al)",
    _V50_ATOMIC: (
        "One fact per statement, every clause's fact once. Each fact states one claim that can "
        "be corrected on its own: a sentence that joins claims which are not items of one list "
        "(a positive and a negative claim, an activity and a preference, a move and the new "
        "home, an employer and a role, an event and what someone said about it, a name and "
        "where that person lives, clauses in two languages) gives one fact per claim (\"I only "
        "drink green tea — 我从来不喝咖啡\": \"The user only drinks green tea.\" and \"The user "
        "never drinks coffee.\"), each quoting only its own clause. "
    ),
    _V50_SKIP: (
        "Skip greetings, thanks, small talk, filler, remarks about the conversation, unanswered "
        "questions and claims about people in general. A question states nothing about who "
        "asks it, not even what it presupposes: \"What sport do I play?\" gives no fact (never "
        "\"The user plays a sport.\"); a fact the user states in passing inside a question or "
        "request is still a fact. "
    ),
    _V50_CORRECTION: (
        "When the sources state a value and a later fresh source changes or corrects it (a "
        "move, a switch, \"Correction:\", \"actually\", 更正), extract only the latest value, "
        "quoting the later source; never a separate fact for the replaced value, not even in "
        "the past tense (no \"The user lived in A.\" beside \"The user lives in B now.\"). A "
        "dated change "
        "(\"last month I moved from A to B\") may also be an event fact, but the current state "
        "the user states (\"I live in B now\") is its own state fact. A value the fresh sources "
        "replace is no memory, so such a fact has corrects_text null; revises still names a "
        "listed memory that it changes. "
    ),
    _V50_NEW_ENTITY: (
        "An introduced entity no entry fits is new when it is a specific one the sources may "
        "refer to again: a person or a group of people, any animal, an organization, a project, "
        "or a specific thing someone owns or names (\"my red bike\", a car named Bumblebee). "
        "Never an entity, whatever its name: " + "; ".join(
            words + (f" ({examples})" if examples else "")
            for words, examples, _types in NOT_SUBJECTS) + ". Such a thing stays words in the "
        "fact, which anchors only its entities, the user when the user tells it (\"I climbed "
        "黄山\": \"The user climbed 黄山.\", anchors [user]). new_entities {handle N1 to N32, "
        "name as written or null, name_type, descriptor, broad type (e.g. person, animal, "
        "organization, project or thing), called, distinct_from, owner}: a named one gets its name "
        "as written, name_type proper for a given or proper name, else description; called is the "
        "words its statements use for it, written there exactly, the short form when they use one "
        "(\"Lisa\" for JacksonLisa); distinct_from is an entry or new entity of the same name only "
        "when this message denies they are one or writes that name for both (\"My dog is Otto. "
        "That Otto at work is not my dog.\": N2, distinct_from N1), never for a catalog entry "
        "alone, else null; owner is the user, an entry or a new entity the sources say it belongs "
        "to (\"my red bike\": user), else null. Declare an entity once however the sources write "
        "its name: a full and a short form (\"BrownKaren\", \"Karen\") are one entity, named by "
        "the full one; a "
        "catalog name of kind label is what its memories call it. One without a name is only a "
        "specific referent (\"my neighbour\", \"the boys\"), and its descriptor is the short noun "
        "phrase that names it in every statement about it, written there exactly (\"the user's "
        "neighbour\"): it becomes its descriptive name. "
    ),
}
"""Each v50 sentence the agent template replaces, with its replacement."""


def _agent_template() -> str:
    text = WORKFLOW_EXTRACTION_TEMPLATE_V50
    for old, new in AGENT_RULES.items():
        if text.count(old) != 1:
            raise RuntimeError("Template v50 lost a sentence the agent template replaces")
        text = text.replace(old, new)
    return text


WORKFLOW_EXTRACTION_TEMPLATE_AGENT_V2: Final = _agent_template()
"""The ``agent`` Add mode's extraction template (module docstring)."""

WORKFLOW_TEMPLATE_AGENT_V2_DIGEST: Final = IntegrityDigest(
    hashlib.sha256(WORKFLOW_EXTRACTION_TEMPLATE_AGENT_V2.encode("utf-8")).hexdigest()
)
"""SHA-256 of ``WORKFLOW_EXTRACTION_TEMPLATE_AGENT_V2`` in UTF-8; pinned by its test."""
