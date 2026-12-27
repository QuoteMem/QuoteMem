"""Which subjects of one user are live, read through the registered Search pin.

A subject is an entity row, which holds no name and is never deleted; a forget erases an
extraction entity it left with no anchor. So whether "the subject was forgotten" is read from
its memories: a subject is live when it is ``user`` (the user's own), or when it is an active
entity of the user's scope and at least one memory an agent may see names it, as an anchor
or in ``about_entity_ids``. The memories are Search's listing (``core.recall.agent_listing``)
at one pinned root, less what an accepted forget withholds (``store.erasure_gate``): the
same read the memory graph makes, without its size cut.

Each live subject carries only ids and digests (`LiveSubject`): its mapped type
(``api.memory_graph.graph_type``), the memories that name it in a ``naming`` annotation, and
a digest of each original message its memories quote (`message_key`). A rebuild replays every
message with its user, session and request ids and its position, so those digests find the
same subject again after its entity id changed. Only a prepare preview compares a planned
rewording with a shared statement and its naming annotations. No words leave the pin.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from quotemem.api.bench_search import scope_hiding
from quotemem.api.memory_graph import USER, EntityType, graph_type
from quotemem.api.moment_reads import LiveMoments, LivePart, Locator, Moment, MomentPlan, PlanEffect
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_reword import member_removed
from quotemem.core.query import ScopeV1
from quotemem.core.readability import Readability
from quotemem.core.recall_agent import SHADOW_PURPOSE
from quotemem.core.recall_snapshot import RecallSnapshot
from quotemem.core.run_inputs import MESSAGE_ROLE_TOOL
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer

_ATTEMPTS: Final = 3
_ACTIVE: Final = "active"
_TOOL_KIND: Final = "tool_result"
_CORRECTION: Final = "supersedes"
MAX_SHADOW_DIGESTS: Final = 4096


@dataclass(frozen=True, slots=True)
class LiveSubject:
    """One live subject of a user: ids and digests only.

    Attributes:
        type: Its mapped type (``user`` for the user's own).
        namers: The memories that name it in a ``naming`` annotation.
        keys: `message_key` of each original message its memories quote.
    """

    type: EntityType
    namers: frozenset[str]
    keys: frozenset[str]


def message_key(session_id: str, request_id: str, ordinal: int) -> str:
    """A digest of one original message's ids: the same for the same message after a
    rebuild, and no id in clear."""
    raw = "\0".join((session_id, request_id, str(ordinal))).encode("utf-8", "surrogatepass")
    return hashlib.sha256(b"quotemem subject message v1\0" + raw).hexdigest()[:32]


class SubjectReads:
    """Read one user's live subjects through the registered Search pin.

    Args:
        writer: The sole Writer, read only.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        clock: Trusted wall clock in epoch milliseconds.
    """

    def __init__(self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider, *,
                 clock: Callable[[], int]) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "The subject read requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth, self._clock = writer, publisher, auth, clock
        self._shadow_keys: dict[str, str] = {}

    def _shadow_key(self, term: str) -> str:
        key = self._shadow_keys.get(term)
        if key is None:
            if len(self._shadow_keys) >= MAX_SHADOW_DIGESTS:
                self._shadow_keys = {}
            key = self._shadow_keys[term] = self._writer.bind_content(SHADOW_PURPOSE, term)
        return key

    def live(self, scope: ScopeV1) -> dict[str, LiveSubject]:
        """The scope's live subjects by id; ``user`` is always one.

        Raises:
            QuoteMemError: The authorization, pin and projection refusals of a Search
                (``index_rebuilding`` while a forget or erasure is unfinished);
                ``delivery_busy`` when forgets kept changing the store.
        """
        return self.moments(scope).subjects

    def moments(self, scope: ScopeV1, *, plan: MomentPlan | None = None) -> LiveMoments:
        """Read both indexes under one pin and retry both if the held set changes."""
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            return LiveMoments({USER: LiveSubject("user", frozenset(), frozenset())}, {})
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        context = self._publisher.begin_search(grant, query_time=self._clock())
        found: list[LiveMoments] = []
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                # A forget accepted while the subjects are read makes them read again.
                for _ in range(_ATTEMPTS):
                    holds = hold_generation(self._writer, scope.scope_id)
                    subjects = self._read(root, scope, context.query_time, plan)
                    if hold_generation(self._writer, scope.scope_id) == holds:
                        found.append(subjects)
                        return
                raise QuoteMemError("delivery_busy", "Forgets kept changing the subjects")

            guard.consume_search(context, operation)
        if len(found) != 1:
            raise QuoteMemError("service_unhealthy", "The subjects were not read once")
        return found[0]

    def _read(self, root: RecallSnapshot, scope: ScopeV1, now: int,
              plan: MomentPlan | None) -> LiveMoments:
        hiding = scope_hiding(self._writer, root, scope, now=now, digest=self._shadow_key)
        cache = self._publisher.recall_corpora(root)
        listed = hiding.listing(root, scope, now=now, cache=cache)
        # An incomplete forget may cut through the quoted evidence. That removes
        # the memory even from a plain listing, while its published head stays active.
        # Retention alone never grants permission to display the photo.
        shown = {entry.document.memory_id for entry in listed}
        hidden = frozenset(
            doc.memory_id for doc in cache.memory(scope.scope_id).documents
            if doc.row.lifecycle_state == _ACTIVE and doc.memory_id not in shown
            and any((part := root.get_source(span.evidence_id)) is not None
                    and (part.expires_at is None or part.expires_at > now)
                    and any(cut.byte_start < span.byte_end and cut.byte_end > span.byte_start
                            for cut in part.withheld_spans)
                    for span in doc.snapshot.quote_spans))
        planned = plan.cuts if plan else []
        targets: dict[str, str | None] = {}
        effects = {row.memory_id: row for row in plan.affected} if plan else {}
        if plan:
            choice = plan.confirmation
            targets.update((row.memory_id, row.expected_revision_id) for row in choice.targets)
            if choice.memory_id:
                targets[choice.memory_id] = choice.expected_revision_id
        picked = {name.entity_id for entry in listed
                  if entry.document.memory_id in targets
                  for name in entry.document.snapshot.naming}
        # A by-id forget can also revise the other memories naming a
        # subject of a shared statement whose support it cuts.
        nearby = {subject for entry in listed
                  if plan and plan.confirmation.memory_id
                  and (side := effects.get(entry.document.memory_id))
                  and side.effect == PlanEffect.UNREADABLE
                  for subject in (*entry.document.snapshot.anchors,
                                  *entry.document.snapshot.about_entity_ids) if subject != USER}
        uncertain: set[str] = set()
        pending: set[str] = set()
        namers: dict[str, set[str]] = {USER: set()}
        keys: dict[str, set[str]] = {USER: set()}
        moments: dict[str, Moment] = {}
        read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
        for memory in listed:
            snapshot = memory.document.snapshot
            memory_id = memory.document.memory_id
            # Listing omits an entire quote group when a sibling's forget
            # cuts through it. For this same visible revision, recover only
            # the coordinates of its still readable passages on this pin.
            spans = snapshot.quote_spans
            stored = cache.memory(scope.scope_id).document(memory_id)
            if (stored and len(stored.snapshot.quote_spans) > len(spans)
                    and stored.row.current_revision_id == memory.document.row.current_revision_id):
                head = stored.snapshot
                used = {i for g in read.sources(head) for i in head.support_groups[g]}
                spans = [head.quote_spans[i] for i in sorted(used)]
            quoted: set[str] = set()
            locators: set[Locator] = set()
            effect = effects.get(memory_id)
            cut_parts: set[str] = ({part.evidence_id for part in plan.confirmation.spans}
                       if plan and effect and effect.effect == PlanEffect.REQUOTED else set())
            for span in spans:
                if span.evidence_id in cut_parts:
                    continue
                source = root.get_source(span.evidence_id)
                if source is None or not read.p_src(source):
                    continue
                if source.role == MESSAGE_ROLE_TOOL or source.kind == _TOOL_KIND:
                    # Even mixed support must never let a tool supply an anchor.
                    locators.clear()
                    quoted.clear()
                    break
                key = message_key(source.session_id, source.request_id, source.ordinal)
                passage = Locator(key, span.byte_start, span.byte_end)
                pieces = passage.excluding(sorted(
                    [(part.byte_start, part.byte_end) for part in source.withheld_spans]
                    + [(cut.byte_start, cut.byte_end) for cut in planned
                       if cut.evidence_id == span.evidence_id]))
                if pieces:
                    quoted.add(key)
                    locators.update(pieces)
            if not quoted:
                continue
            anchors = {*(snapshot.anchors or (USER,)), *snapshot.about_entity_ids}
            revision = memory.document.row.current_revision_id
            dropped: set[str] = set()
            if memory_id in targets and revision == targets[memory_id]:
                continue
            cut = plan and not planned and any(
                part.evidence_id == span.evidence_id and part.byte_start < span.byte_end
                and span.byte_start < part.byte_end for span in spans
                for part in plan.confirmation.spans)
            if effect and effect.effect == PlanEffect.REWORDED and effect.statement:
                removed = member_removed(snapshot.statement, effect.statement)
                dropped = {n.entity_id for n in snapshot.naming if n.name == removed}
            if memory_id in targets or (effect and effect.effect == PlanEffect.REWORDED
                                        and len(dropped) != 1):
                pending.add(memory_id)
                uncertain.update(anchors)
                continue
            if dropped:
                anchors.difference_update(dropped)
                revision = ""
            elif effect and plan and plan.confirmation.memory_id:
                # The target takes this side memory's evidence with it.
                continue
            elif cut and not cut_parts and (not picked or not picked.isdisjoint(anchors)):
                # Withholding a named passage removes this support for tags.
                # The memory itself may be held pending a complete confirmation.
                pending.add(memory_id)
                continue
            elif effect or not nearby.isdisjoint(anchors):
                # A statement preview lists possible collateral effects, even
                # on independent facts that keep their subjects on a new head.
                revision = ""
            if locators:
                row = memory.document.row
                moments[memory_id] = Moment(
                    tuple(sorted(locators)),
                    frozenset(anchors), revision,
                    frozenset(link.target_key for link in row.links
                              if link.link_type == _CORRECTION),
                    hashlib.sha256(snapshot.statement.encode("utf-8")).hexdigest())
            for subject in anchors:
                namers.setdefault(subject, set())
                keys.setdefault(subject, set()).update(quoted)
            for naming in snapshot.naming:
                if naming.entity_id not in dropped:
                    namers.setdefault(naming.entity_id, set()).add(memory_id)
        live: dict[str, LiveSubject] = {}
        for subject, named in namers.items():
            if subject not in keys:
                continue  # Named, but no memory anchors it: not a subject of the store.
            if subject == USER:
                live[subject] = LiveSubject("user", frozenset(named), frozenset(keys[subject]))
                continue
            row = root.get_entity(subject)
            if row is None or (row.scope_kind, row.scope_id) != (scope.scope_kind,
                                                                  scope.scope_id):
                continue
            live[subject] = LiveSubject(graph_type(row.entity_type), frozenset(named),
                                        frozenset(keys[subject]))
        merged: dict[str, str] = {}
        parted: dict[str, str] = {}
        undo_part: dict[str, LivePart] = {}
        for entity in root.entity_rows(scope.scope_id):
            if entity.decision == "part" and entity.partner:
                undo_part[entity.object_id] = LivePart(
                    entity.partner, frozenset(entity.parted_revisions))
            if entity.merged_into:
                merged[entity.object_id] = entity.merged_into
            if entity.parted_from:
                parted[entity.object_id] = entity.parted_from
        return LiveMoments(live, moments, hidden | pending, frozenset(uncertain - live.keys()),
                           merged, parted, undo_part)
