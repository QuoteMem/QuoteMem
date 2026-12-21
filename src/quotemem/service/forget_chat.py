"""Forget by statement: a request inside a stored message, and what was done about it."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import contextvars
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.controls import (
    HANDLED_PURPOSE,
    MAX_FORGET_ADD_PARTS,
    MAX_FORGET_ADD_REQUESTS,
    MAX_FORGET_ADDS,
    MAX_FORGET_WITHDRAWN,
    ForgetAddEntryV1,
    ForgetAddPartV1,
    ForgetAddRangeV1,
    ForgetAddRequestV1,
    ForgetAddV1,
    ForgetDetailV1,
    ForgetRewordPlanV1,
    ForgetWithdrawnV1,
)
from quotemem.core.entities import USER, QuoteSpanV1, given_naming
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import VOTE_NOT_ASKED
from quotemem.core.forget_detail import detail_question, detail_request
from quotemem.core.forget_left import ask_clause
from quotemem.core.forget_match import (
    asks_name,
    exclusion,
    given_request,
    nickname_request,
    other_subject,
    probe,
)
from quotemem.core.forget_outcome import INCOMPLETE, VERIFIED, ChatStatus, with_losses
from quotemem.core.forget_parts import BEARER, RELATION, WHOLE, using_parts
from quotemem.core.forget_pick import (
    IDENTITY,
    MAX_FORGET_CANDIDATES,
    MAX_FORGET_STATEMENT_CHARS,
    PART,
    UNRELATED,
    ForgetPickV1,
    Send,
    pick_targets,
    tells,
)
from quotemem.core.forget_receipts import sentence_count
from quotemem.core.forget_remainder import readable_text
from quotemem.core.forget_reword import (
    MAX_REWORDINGS,
    contrast_tail,
    correction_pair,
    forgotten_values,
    listed_values,
    selected_value,
    shows,
)
from quotemem.core.forget_state import MAX_RESTATING_SPANS, ForgetRewordV1, ForgetSeedV1
from quotemem.core.forgotten_names import NEUTRAL
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.inference import MAX_JUDGE_CONCURRENCY
from quotemem.core.judge_structure import ended_parts
from quotemem.core.privacy import clause_pieces
from quotemem.core.query import ScopeV1
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall_agent import (
    content_terms,
    may_request,
    request_sentences,
)
from quotemem.core.relearn import Forgotten
from quotemem.core.relearn import relearned as relearns
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import name_norm, token_contained, token_seq
from quotemem.core.technical_types import ReadKind
from quotemem.decide.transport import provider_sender
from quotemem.decide.typed_call import Send as DecisionSend
from quotemem.forget.effect import Effect, named_words, unasked
from quotemem.forget.past import PastSupport
from quotemem.forget.seams import Classification, Outcome, Proposal
from quotemem.forget.units import CandidateRow, Offer, name_group, rested_no_more
from quotemem.identity.records import IdentityFieldsV1
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.early_parts import known_early
from quotemem.ingestion.forget_requests import (
    asked_part,
    asks_all_of,
    is_request,
    lived_value,
    old_value,
    points_back,
    request_reach,
    requested,
    tells_new,
    whole_words,
    without_title,
)
from quotemem.providers.auth import PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.forget_base import StatementForgetBase, plain
from quotemem.service.forget_core import At, Carry, remain_of
from quotemem.service.forget_enforce import Enforced
from quotemem.service.forget_hooks import (
    HOOKS,
    AddReadSource,
    PlanInput,
)
from quotemem.service.forget_parts import (
    BoundWish,
    keep_labels,
    read_sources,
    split,
)
from quotemem.service.forget_sequence import WriterStore, apply_plan
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_admission import event_participant, names_replaced
from quotemem.store.forget_ledger import NOTHING_MATCHED, WHICH_ONE
from quotemem.store.forget_request import protected_reply
from quotemem.store.forget_run import naming_only
from quotemem.store.forget_wording import add_report_digest
from quotemem.store.indexed import EvidenceRows
from quotemem.store.writer import RowWrite

if TYPE_CHECKING:
    from quotemem.service.forget_statement import StatementForget


class StatementChat(StatementForgetBase):
    """A forget asked in chat."""

    def _unshared_names(
        self, scope: ScopeV1, targets: Set[str], found: frozenset[tuple[str, str]],
        asked: Set[str],
    ) -> frozenset[tuple[str, str]]:
        """Only withdraw incidental names whose last introduction the plan takes."""
        if not found:
            return found
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            surviving = self._owner.surviving_names(
                txn, targets, {key for key, _ in found} - asked)
        return frozenset((entity, name) for entity, name in found
                         if (entity, name_norm(name)) not in surviving)

    def _event_context(
        self, scope: ScopeV1, rows: Sequence[_Candidate], pick: ForgetPickV1,
    ) -> set[int]:
        """Separate a voted event from the memories of those it mentions.

        A memory that any ballot read as the asked fact itself is never set aside.
        """
        asked = {item.key for stage in pick.stages[:1] for item in stage.decisions
                 if any(role == "same_fact" and count for role, count in item.votes)}
        claims = [row for row, role in zip(rows, pick.roles, strict=True) if role in _PARTS]
        fragments = {i for i, (row, role) in enumerate(zip(rows, pick.roles, strict=True))
                     if role in (IDENTITY, PART) and f"role:{i}" not in asked
                     and len(row.quotes) == 1}
        if not claims or not fragments:
            return set()
        heads = self._heads(scope, sorted({row.memory_id for row in claims}.union(
            rows[i].memory_id for i in fragments)))
        events = [head for row in claims if (head := heads.get(row.memory_id))]
        return {i for i in fragments if (head := heads.get(rows[i].memory_id))
                and any(event_participant(event, head) for event in events)}

    @staticmethod
    def _selects(window: forget_hooks.RequestRange | None) -> bool:
        """Whether a limit inside the words of a whole object says which memories are meant.

        Such a time, place or person is no detail of a row: the rows it selects go to the
        effect votes as they are, and nothing is cut from them. A limit outside the words
        still limits what may be taken.
        """
        return window is not None and window.scoped and not window.separate

    @staticmethod
    def _chat_nominations(pick: ForgetPickV1, *, scoped: bool, selects: bool) -> ForgetPickV1:
        """Count every nomination before deciding which matches came from presence alone."""
        keys = {item.key for stage in pick.stages[:1] for item in stage.decisions
                if any(role in _PARTS and count for role, count in item.votes)}
        proposed = {i for i in range(len(pick.roles)) if f"role:{i}" in keys}.union(pick.also)
        if selects:
            return replace(pick, targets=tuple(sorted(
                proposed.union(pick.targets, pick.tells_only))), tells_only=())
        if not proposed:
            return pick
        # Presence alone cannot authorize an entire assertion. The effect votes
        # decide independently nominated assertions, subject to the original limits.
        return replace(pick, targets=tuple(sorted(proposed.union(pick.targets))),
                       tells_only=tuple(i for i in pick.tells_only if scoped or i not in proposed))

    def _chat_pick_indices(
        self, kind: str, pick: ForgetPickV1, candidates: Sequence[_Candidate],
        offered: Sequence[_Candidate], statement: str, original: str, contrast_ids: set[str], *,
        complete: bool, enumerated: set[str],
    ) -> list[int]:
        """Apply the chat vote, retaining the explicit targets of a field or correction."""
        chosen = {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
        if kind == "offered":
            return [i for i in sorted(chosen - _spared(offered, pick.roles))
                    if not other_subject(statement, offered[i].statement)]
        if kind != "memory":
            return sorted(chosen)
        listed = self._listed_targets(statement, candidates)
        enumerated.update(listed)
        if complete:
            chosen -= _spared(candidates, pick.roles)
            cuts = _correction_targets(original, candidates)
            contrast_ids.update(cuts)
            listed.update(cuts)
        if listed:
            chosen.update(i for i, row in enumerate(candidates) if row.memory_id in listed)
        # "I'm not visiting her anymore" names the fact by its ending: the votes decide on it.
        return [i for i in sorted(chosen) if not complete or candidates[i].memory_id in listed
                or not other_subject(statement, candidates[i].statement)]

    def unasked_effects(
        self, scope: ScopeV1, message: str, effects: Sequence[Effect], *,
        question: str | None = None, original: str | None = None,
        objects: Sequence[str] = (), named: Sequence[str] = (),
        protected: Set[str] = frozenset(), partial: set[str] | None = None,
        limited: Set[str] = frozenset(),
    ) -> tuple[str, ...] | None:
        """Ask the effect judge about a computed plan (`forget.effect.unasked`).

        What both votes call asked is done. A memory that would disappear while the
        request's ``objects`` are only an optional detail of it does not go whole. A
        stored person's name is no such object: a request for a person takes what
        names that person.
        """
        if self._provider is None:
            return None
        send = provider_sender(self._provider, self._judge_binding(), self._writer.bind_content,
                               once=True)
        bind = self._writer.bind_content
        heads = self._heads(scope, [effect.memory_id for effect in effects])
        # A memory about someone other than the user is taken by a request for
        # that someone: the votes decide there.
        beings = {memory_id for memory_id, head in heads.items() if any(
            (self._kind(entity) or "person").casefold() in _BEARERS
            for entity in {head.entity_id, *head.about_entity_ids, *(
                entry.entity_id for entry in given_naming(head.naming))} - {USER})}
        # Both votes decide what was asked. Four rows are held back whatever they say:
        # - a memory the pick called a part, as it says more than the fact asked for;
        # - a memory an open detail question is about, until that question is closed;
        # - a statement that sets one value against another, unless the request lists both:
        #   it also tells the value nobody asked to lose;
        # - a memory in which the named thing is only an optional detail.
        whole = [effect for effect in effects if effect.after is None and not effect.proven]
        paired = {effect.memory_id for effect in whole if _tells_current(effect.now, objects)}
        if paired:
            paired -= self._listed_targets(message, self._rows(scope, sorted(paired)))
        held = paired | {effect.memory_id for effect in whole
                         if effect.memory_id in protected or effect.memory_id in limited}
        # Does the request name a thing in this memory? Look for its words in all
        # the store holds of the memory in the person's own words: the statement,
        # its keywords, the names it gives and its quotes. Found in none, the
        # request describes a set of memories.
        things = [words for words in dict.fromkeys((*objects, *named))
                  if not self._names_person(scope, words)]
        rows: list[tuple[str, str, str]] = []
        for effect in whole:
            if effect.memory_id in beings or effect.memory_id in held:
                continue
            head = heads.get(effect.memory_id)
            said = [effect.now] if head is None else [
                effect.now, *self._quote_texts(head.quote_spans)]
            if any(words.strip(" .。").casefold() == text.strip(" .。").casefold()
                   for words in things for text in said):
                # The request says the whole sentence: it names the fact, not a part.
                continue
            labels = [] if head is None else [
                *head.keywords, *(entry.name for entry in given_naming(head.naming))]
            words = next((found for text in said if (found := named_words(text, things))), None)
            words = words or next((w for w in things for label in labels
                                   if w.casefold() == label.casefold()), None)
            if words is not None:
                rows.append((effect.memory_id, effect.now, words))
        held |= self._optional_details(scope, rows, send)
        failed = unasked(message, effects, send=send, bind=bind,
                         question=question, original=original, partial=partial)
        if failed is None:
            return None
        return tuple(effect.memory_id for effect in effects
                     if effect.memory_id in failed or effect.memory_id in held)

    def _optional_details(
        self, scope: ScopeV1, rows: Sequence[tuple[str, str, str]], send: DecisionSend,
    ) -> set[str]:
        """The memories that say more than the thing named in them, an optional detail.

        The parts reading tells the role of the named thing in its statement, in one
        call for the plan. As the bearer, the predicate or a detail the predicate cannot
        stand without, it is what the memory says. As an optional detail (a place, a
        time, a companion) the memory says more. A row with no parts, or whose parts do
        not hold the named words, is not returned. Words that cover more than one part
        ("I pay for tram tickets and repairs") tell the fact and name no detail of it: the
        votes read the whole statement and decide.
        """
        if not rows:
            return set()
        optional: set[str] = set()
        sources = read_sources(self._writer, scope, [row[0] for row in rows], now=self._clock())
        read = {parts.memory_id: parts for parts in split(sources, send=send).rows}
        for memory_id, _, words in rows:
            parts = read.get(memory_id)
            hits = [] if parts is None else [
                part for part in parts.parts if part.kind != WHOLE and any(
                    text and (token_contained(words, text) or token_contained(text, words))
                    for text in (part.value, part.quoted_value))]
            hit = hits[0] if len(hits) == 1 else None
            if parts is not None and hit is not None and hit.kind not in (
                    BEARER, RELATION) and hit.id not in parts.required:
                optional.add(memory_id)
        return optional

    def planned_loss(
        self, scope: ScopeV1, memory_ids: Sequence[str], spans: Sequence[QuoteSpanV1],
        words: Sequence[str],
    ) -> set[str] | None:
        """Every memory a prepared plan may remove or hide, by the owner's dry cascade.

        None when the cascade cannot be computed: the effect is then unknown.
        """
        try:
            found, _ = self._owner.preview_plan(
                scope, list(memory_ids), restating=list(spans), cascade=True,
                words=list(words), requests=list(words), modifier=self._modifier(list(words)))
        except QuoteMemError as exc:
            if exc.code not in ("reference_missing", "binding_mismatch", "budget_exceeded",
                                "provider_unavailable"):
                raise
            return None
        return {*memory_ids, *(memory_id for memory_id, _ in found)}

    def _name_wordings(
        self, scope: ScopeV1, statement: str, phrase: _Phrase, targets: Mapping[str, _Candidate],
        spans: Sequence[QuoteSpanV1], sender: Send, *, requested: Set[str], bundled: Set[str],
        given: Set[tuple[str, str]], names: Set[tuple[str, str]], uncertain: bool,
        within: Within, nick: bool, allowed: Set[str],
        other_targets: Set[str] = frozenset(), written: Sequence[QuoteSpanV1] = (),
        ties: bool = True,
    ) -> tuple[list[ForgetRewordV1], list[str], list[QuoteSpanV1], int]:
        """Reword an in-chat forget of a name or corrected value as in `_prepare_complete`.
        Reword its ``requested`` targets except the ``bundled`` ones without the requested
        value (`_target_wordings`), then the memories the forgets would
        leave unreadable or take for showing it (`_left_wordings`), kept as the forgets admit
        them (``ForgetOwner.admit_rewordings``, through `_affected`). Also the targets still
        forgotten, the sentences withheld (``spans`` and what each rewording leaves out) and
        the judge's calls; without a rewording, the targets and ``spans`` as given."""
        own = {memory_id: row for memory_id, row in targets.items()
               if memory_id in requested and memory_id not in bundled}
        context = [memory_id for memory_id in targets if memory_id not in other_targets]
        sources = [statement, *(targets[memory_id].statement for memory_id in context)]
        quoted = [span for memory_id in context for span in targets[memory_id].quotes]
        if written:
            wordings, parts, calls = self._chat_written_wordings(
                scope, statement, own, written, given, sender)
        else:
            wordings, parts, calls, _ = self._target_wordings(
                scope, statement, own, self._forgotten_names(scope, given, self._names(
                    scope, list(own), ties=ties, aliases=nick,
                    person=_AskedPerson(_people_asked([statement]))),
                    uncertain=uncertain, within=within),
                sources, context, sender, ties=ties, detail=None, own_names=True,
                sentences=bool(spans))
        forms: dict[str, list[QuoteSpanV1]] = {}
        more = True
        left, held = list(targets), list(spans)
        for _ in range(MAX_REWORDINGS + 2):
            # A reworded target is not forgotten: what it leaves out is withheld instead.
            left = [memory_id for memory_id in targets if memory_id not in parts
                    or memory_id not in wordings]
            held = list({_key(span): span for span in (*spans, *(
                span for memory_id in wordings
                for span in (*parts.get(memory_id, ()), *forms.get(memory_id, ()))))}.values())
            affected, taken, admitted, _ = self._affected(
                scope, left, held, None if left else self._seed(scope, statement, held, phrase),
                bundled=set(bundled) & set(left), words=[statement], allowed=allowed,
                names=given, uncertain=uncertain, tie_names=ties, aliases=nick, within=within,
                rewordings=list(wordings.values()))
            if more and affected and not written:
                more = False
                current = {row.memory_id for row in self._memories(scope)}
                found, found_forms, used, _ = self._left_wordings(
                    scope, statement, [entry.memory_id for entry in affected
                                       if entry.memory_id in current
                                       and entry.memory_id not in wordings
                                       and entry.memory_id not in other_targets],
                    names, sources, context, sender, ties=ties,
                    keep=frozenset(memory_id for memory_id in taken if memory_id in current),
                    detail=None, own_names=True, quoted=quoted)
                calls += used
                forms.update(found_forms)
                if found:
                    wordings.update(found)
                    continue
            admitted_ids = {wording.memory_id for wording in admitted}
            if admitted_ids == set(wordings):
                return admitted, left, held, calls
            # What the forgets do not write is not planned: read again without it.
            _keep_wordings(wordings, admitted_ids)
        return [], list(targets), list(spans), calls

    def _coordinated_wordings(
        self, scope: ScopeV1, statement: str, names: Set[tuple[str, str]],
        holders: Sequence[str], targets: Sequence[str], spans: Sequence[QuoteSpanV1], *,
        bundled: Set[str], allowed: Set[str],
        beside: Mapping[str, frozenset[str]] = MappingProxyType({}),
    ) -> list[ForgetRewordV1]:
        """Admit an independently named member of an explicitly scoped forget."""
        plans = self._coordinated_plans(
            scope, statement, names,
            [memory_id for memory_id in holders if memory_id not in targets], beside=beside)
        if not plans:
            return []
        wordings, _ = self._embedded(scope, plans)
        return self._owner.admit_rewordings(
            scope, targets, restating=spans, bundled=bundled, words=(statement,), allowed=allowed,
            seed=None if targets else self._seed(scope, statement, spans, None),
            rewordings=list(wordings.values()))

    def _spare_shared(
        self, targets: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1],
        beside: Mapping[str, frozenset[str]], reworded: Sequence[ForgetRewordV1],
    ) -> tuple[dict[str, _Candidate], list[QuoteSpanV1], set[str]]:
        """The ``targets`` an in-chat forget still takes and the ``spans`` it withholds: none of
        those about someone else too (``beside``, `_shared`). One ``reworded`` goes on without
        the person asked; any other is hidden: the name's own bytes go, and it stays stored,
        unreadable (the third part), so its request does not end complete."""
        stated = {wording.memory_id for wording in reworded}
        hidden = {memory_id for memory_id in beside if memory_id in targets
                  and memory_id not in stated}
        parts = [span for memory_id in sorted(hidden)
                 for span in self._name_parts(targets[memory_id], beside[memory_id])]
        return ({memory_id: row for memory_id, row in targets.items() if memory_id not in beside},
                list({_key(span): span for span in (*parts, *spans)}.values()), hidden)

    def _admitted_past_wordings(
        self, scope: ScopeV1,
        retained: Sequence[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]],
        targets: Mapping[str, _Candidate], spans: Sequence[QuoteSpanV1], *,
        bundled: Set[str], words: Sequence[str], allowed: Set[str],
    ) -> tuple[list[ForgetRewordV1], int]:
        """Test a successor's support while previewing only the remaining erasures."""
        wordings, calls = self._embedded(
            scope, {wording.memory_id: wording for _, _, wording in retained})
        remaining = [memory_id for memory_id in targets if memory_id not in wordings]
        if not remaining:
            return [], calls
        return self._owner.admit_rewordings(
            scope, remaining, restating=spans, bundled=bundled, words=words,
            allowed=allowed, rewordings=list(wordings.values())), calls

    def _chat_effect_wordings(
        self, scope: ScopeV1, asked: str, candidates: Sequence[_Candidate],
        spans: list[QuoteSpanV1], judged: list[_Judged],
        retained: Sequence[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]],
        old_spans: Sequence[QuoteSpanV1], *, eligible: bool,
    ) -> tuple[list[QuoteSpanV1], list[_Judged], list[ForgetRewordV1], int]:
        """Keep a ``retained`` successor's quote but for its old clauses (``old_spans``), and
        admit a source-only detail cut against what chat will actually withhold."""
        if retained:
            spans, judged = _by_old_clauses(
                spans, judged, [quote for _, quote, _ in retained], old_spans)
        if not eligible:
            return spans, judged, [], 0
        effects = self._effect_support(scope, detail_request(asked), candidates, judged)
        if not effects:
            return spans, judged, [], 0
        (source, cuts, wording), = effects
        kept_spans, kept_judged = _by_old_clauses(spans, judged, [source], cuts)
        narrowed = _with_names(kept_spans, cuts)
        if len(narrowed) > MAX_RESTATING_SPANS:
            return spans, judged, [], 0
        embedded, calls = self._embedded(scope, {wording.memory_id: wording})
        admitted = self._owner.admit_rewordings(
            scope, [], restating=narrowed, seed=self._seed(scope, asked, narrowed, None),
            rewordings=list(embedded.values()))
        return (narrowed, kept_judged, admitted, calls) if admitted else (spans, judged, [], calls)

    def _chat_seeds(
        self, statements: Sequence[str], phrases: Sequence[_Phrase],
        asked: Mapping[int, Mapping[int, _Candidate]], sender: Send,
    ) -> tuple[dict[str, ForgetSeedV1], int]:
        """The in-chat forget's bundled targets' tombstones, and the calls.

        Every memory a request picked is judged by clauses against every request of the
        Add, as one Add may ask to forget two facts one memory bundles ("forget that I play
        tennis, and that I am learning Japanese"). A memory is bundled, and tombstoned by a
        request's words, only when its clauses state that request alone and one clause is
        ``unrelated`` to every request; otherwise its own statement is tombstoned.
        """
        rows = {row.memory_id: row for picked in asked.values() for row in picked.values()}
        if not rows:
            return {}, 0
        indexed = dict(enumerate(rows.values()))
        calls = 0
        stating: dict[int, set[int]] = {}
        other: dict[int, list[bool]] = {}
        for position, statement in enumerate(statements):
            roles, more = self._clause_roles(statement, indexed, sender)
            calls += more
            for index, found in roles.items():
                if any(role in _PARTS for role in found):
                    stating.setdefault(index, set()).add(position)
                unrelated = [role == UNRELATED for role in found]
                other[index] = ([a and b for a, b in zip(other[index], unrelated, strict=True)]
                                if index in other else unrelated)
        seeds: dict[str, ForgetSeedV1] = {}
        for index, positions in stating.items():
            if len(positions) != 1 or not any(other.get(index, [])):
                continue
            (position,) = positions
            seed = self._bundle_seed(statements[position], phrases[position])
            if seed is not None:
                seeds[indexed[index].memory_id] = seed
        return seeds, calls

    def _fresh(self, scope: ScopeV1, reads: Iterable[int | None],
               request_id: str | None) -> tuple[set[str], set[str]]:
        """The memories quoting Evidence ingested after the commits forgets by statement read
        the scope up to (``reads``), and that Evidence: what the user told since,
        never what those forgets read, kept or changed. With a commit unknown, only the Add
        ``request_id``'s own memories (`_created_by`) and no Evidence."""
        seqs = list(reads)
        if not seqs or any(seq is None for seq in seqs):
            return (set() if request_id is None else self._created_by(scope, request_id)), set()
        after = min(seq for seq in seqs if seq is not None)
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            told = {row["object_id"] for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if row["ingested_commit_seq"] > after}
        return {row.memory_id for row in self._memories(scope)
                if any(span.evidence_id in told for span in row.quotes)}, told

    def _request_said(self, scope: ScopeV1, request_id: str,
                      statements: Sequence[str]) -> list[str]:
        """The sentences of the Add ``request_id`` that make its requests (``statements``), as
        the user said them, else the statements themselves: what a request told with its
        words is read from them (`_states_new`)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            texts = [part["text"] for part in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id))
                if part["role"] == "user"]
        said: dict[str, str] = {}
        for text in texts:
            for start, end in request_sentences(text):
                for statement in requested(text[start:end], complete=True):
                    said.setdefault(statement, text[start:end])
        return [said.get(statement, statement) for statement in statements]

    def _replacements(self, scope: ScopeV1, request_id: str) -> set[str]:
        """The memories the Add ``request_id`` made of a clear replacement said with its
        request ("Forget my old address, I live at 27 Birch Lane now."): every quote lies in a
        request sentence that a replacement ends (`forget_requests.request_reach`) and reaches
        past the request, and the statement gives a value word of the replacement
        ("27 Birch Lane", "银杏路6号") and none of the request's own words. Its own forget never
        takes them: the request asks to forget the old value, and once the Add corrected it
        the new value is the only current one ("my old address" would read as the new
        address)."""
        own = self._created_by(scope, request_id)
        found: set[str] = set()
        writer = self._writer
        for row in self._memories(scope):
            if row.memory_id not in own or not row.quotes:
                continue
            values: set[str] = set()
            asked: set[str] = set()
            inside = True
            for span in row.quotes:
                with writer.write_scope():
                    part = _user_evidence(writer, span.evidence_id)
                if part is None:
                    inside = False
                    break
                text: str = part["text"]
                low, high = span.byte_start - part["byte_start"], span.byte_end - part["byte_start"]
                inside = False
                for start, end in request_sentences(text):
                    reach = request_reach(text[start:end])
                    if reach is None or start + reach >= end:
                        continue
                    first = len(text[:start].encode("utf-8"))
                    if (first <= low and len(text[:start + reach].encode("utf-8")) < high
                            <= len(text[:end].encode("utf-8"))):
                        inside = True
                        values |= _value_words(text[start + reach:end])
                        asked |= content_terms(text[start:start + reach])
                        break
                if not inside:
                    break
            said = content_terms(row.statement)
            if inside and said & values and not said & asked - _ASKED_WORDS:
                found.add(row.memory_id)
        return found

    def _request_parts(self, scope: ScopeV1, session_id: str, request_id: str | None,
                       unmatched: Set[str] = frozenset(),
                       said: dict[tuple[int, int], str] | None = None, *,
                       originals: dict[str, str] | None = None,
                       turns_by_request: dict[str, _Turn] | None = None,
                       part_only: dict[str, str | None] | None = None,
                       windows: dict[str, forget_hooks.RequestRange] | None = None,
                       without_requests: bool = False,
                       unsettled: list[str] | None = None) -> list[ForgetAddPartV1]:
        """The request parse's ranges in the Add's stored user messages, by message
        (`forget_hooks.request_ranges`, the reading the Add's admission made): the agent reads
        withhold those requests and nothing else of a message the parse settled. A message it
        could not settle has an empty reading. What a request of ``unmatched``
        (its asked words) names is left out: it matched nothing, so its words hide nothing
        ("Forget the spelling Mjke." beside a kept "Mjke lent me his drill."). ``said`` takes
        each request's asked words by its message and first byte. For an Add without requests,
        record a reading only where the fallback reader would otherwise infer a request."""
        left_out = {" ".join(words.split()) for words in unmatched}
        if request_id is None or not forget_hooks.HOOKS.request_ranges:
            return []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, session_id=session_id,
                request_id=request_id)) if row["kind"] == _USER_MESSAGE]
        messages: dict[int, list[tuple[int, str]]] = {}
        turns: dict[int, str | None] = {}
        for row in rows:
            start = int(row["byte_start"])
            visible = readable_text(str(row["text"]), start, [
                (span["byte_start"], span["byte_end"]) for span in row["withheld_spans"] or ()
                if span["reason"] == "forgotten_value"])
            messages.setdefault(int(row["ordinal"]), []).append((start, visible))
            described = cast(Mapping[str, str | None], row["source_descriptor"] or {})
            turns[int(row["ordinal"])] = described.get("forget_turn_binding")
        store = WriterStore(writer, self._clock)
        parts: list[ForgetAddPartV1] = []
        for ordinal, pieces in sorted(messages.items()):
            screened = without_requests and not any(
                may_request(piece) and is_request(piece, complete=True) for _, piece in pieces)
            if screened and unsettled is None:
                continue
            text = "".join(piece for _, piece in sorted(pieces))
            source = AddReadSource(turns[ordinal], session_id, request_id, ordinal,
                                   lambda: None, include_pending=True)
            found = forget_hooks.request_ranges(scope.scope_id, text, source, store)
            pending = any(row.pending for row in found or ())
            if unsettled is not None and pending:
                # Use the same admission reading as the Add report. An
                # unavailable reading authorizes no selection.
                read = forget_hooks.chat_add_requested(
                    scope.scope_id, (text,), store, (source,), ask=False)
                unsettled.extend([row.words for row in read or () if row.unsettled] or [""])
            # The timed hold owns unsettled sentences. An explicit empty
            # reading also prevents the fallback reader masking them forever.
            if pending or found is None and not screened:
                screened = False
                found = tuple(row for row in found or () if not row.pending)
            raw = text.encode("utf-8")
            words = {} if said is None else said
            several = sum(bool(row.asked) for row in found or ()) > 1
            for found_ in found or ():
                words[ordinal, found_.start] = " ".join(" ".join(
                    raw[low:high].decode("utf-8")
                    for low, high in found_.asked).split())
                if turns_by_request is not None:
                    # A request whose words the readers did not agree on goes by its sentence.
                    asking = " ".join(raw[found_.start:found_.stop].decode().split())
                    turns_by_request[words[ordinal, found_.start] or asking] = _Turn(
                        text, asking, named=bool(found_.asked) and several)
                if part_only is not None and found_.part_only:
                    part_only[words[ordinal, found_.start]] = _part_context(
                        raw[found_.start:found_.end].decode(), found_.scoped)
                if originals is not None and found_.asked:
                    original = raw[found_.start:found_.end].decode()
                    parsed = words[ordinal, found_.start]
                    if originals.get(parsed, original) != original:
                        original = parsed
                    originals[parsed] = original
                    if windows is not None:
                        windows[parsed] = found_
            if (not screened and found is not None
                    and not (without_requests and any(row.asked for row in found))):
                parts.append(ForgetAddPartV1(ordinal=ordinal, requests=[
                    ForgetAddRangeV1(start=found_.start, end=found_.end, stop=found_.stop,
                                     asked=[] if words[ordinal, found_.start] in left_out
                                     else [list(pair) for pair in found_.asked])
                    for found_ in found]))
        return parts[:MAX_FORGET_ADD_PARTS]

    def keep_request_parts(self, scope: ScopeV1, session_id: str, request_id: str,
                           unmatched: Set[str] = frozenset()) -> None:
        """Record where the Add's messages ask to forget (`_request_parts`) before any forget
        of it runs, so no read shows a request's words once it was carried out."""
        self._record_add(scope, request_id, (), 0, self._request_parts(
            scope, session_id, request_id, unmatched))

    def _record_add(
        self, scope: ScopeV1, request_id: str | None, requests: Sequence[ChatForgetRequest],
        taken: int, parts: Sequence[ForgetAddPartV1] = (), *, only_new: bool = False,
        question: ForgetDetailV1 | None = None, answered: ForgetDetailV1 | None = None,
    ) -> tuple[list[ChatForgetRequest], int]:
        """Record what one Add's in-chat forget came to (``forget_add:{s}``) and return it
        merged with what an earlier run of the same Add recorded.

        An Add is run again on every resend, and a later run reads only what changed, so a
        settled request keeps its status until a new attempt establishes a different outcome.
        Effect counts and ``taken`` keep their largest values. The record names the Add and
        each request by keyed digests only.
        """
        if request_id is None:
            return list(requests), taken
        writer = self._writer
        control_key = f"forget_add:{scope.scope_id}"
        add_key = add_report_digest(writer, scope.scope_id, request_id)
        keys = [self._add_report_key(scope, request_id, position, row.statement)
                for position, row in enumerate(requests)]
        with writer.write_scope():
            stored = writer.get_control(control_key)
            entries = [] if stored is None else list(
                ForgetAddV1.model_validate(stored["value"]).entries)
            found = next((entry for entry in entries if entry.add == add_key), None)
            if only_new and found is not None:
                return [], found.taken
            earlier = {} if found is None else {row.request: row for row in found.requests}
            merged: list[ChatForgetRequest] = []
            for key, row in zip(keys, requests, strict=True):
                old = earlier.get(key)
                if old is not None and old.status in ("forgotten", "incomplete"):
                    status = row.status if row.status in ("forgotten", "incomplete") else old.status
                    lost = tuple(sorted(set(old.lost) | set(row.lost)))
                    extra = max(old.withheld, row.withheld)
                    total = max(old.withheld if old.withheld_spans is None else old.withheld_spans,
                                row.withheld if row.withheld_spans is None else row.withheld_spans)
                    row = ChatForgetRequest(
                        statement=row.statement, status=with_losses(status, lost), lost=lost,
                        forgotten=max(old.forgotten, row.forgotten),
                        withheld=extra, withheld_spans=total if total != extra else None,
                        bundled=max(old.bundled, row.bundled),
                        earlier=old.earlier or row.earlier,
                        remains=row.remains if row.status == status else tuple(old.remains),
                        possible_matches=row.possible_matches,
                        unchecked_evidence=row.unchecked_evidence if row.status == status
                        else old.unchecked_evidence)
                merged.append(row)
            taken = max(taken, 0 if found is None else found.taken)
            entry = ForgetAddEntryV1(add=add_key, at=self._clock(), taken=taken, parts=list(
                parts or (() if found is None else found.parts)), requests=[
                ForgetAddRequestV1(request=key, status=row.status, detail=row.detail,
                                   forgotten=row.forgotten, withheld_spans=row.withheld_spans,
                                   withheld=row.withheld, bundled=row.bundled,
                                   earlier=row.earlier, lost=list(row.lost),
                                   remains=list(row.remains),
                                   unchecked_evidence=row.unchecked_evidence)
                for key, row in zip(keys, merged, strict=True)][:MAX_FORGET_ADD_REQUESTS])
            if question is not None:
                entry = entry.model_copy(update={"question": question})
            if found is None or found.model_dump(exclude={"at"}) != entry.model_dump(
                    exclude={"at"}):
                kept = [other for other in entries if other.add != add_key]
                if answered and merged and all(r.status == "forgotten" for r in merged):
                    kept = [self._close_detail(other, answered) for other in kept]
                value = ForgetAddV1(entries=[*kept, entry][-MAX_FORGET_ADDS:])
                control = writer.materialize_control(
                    control_key, value.model_dump(mode="json"),
                    0 if stored is None else stored["version"] + 1, self._clock())
                _, plan = writer.plan_rows(
                    [RowWrite("control", control)], None)
                writer.write_plan(plan)
        return merged, taken

    def _add_report_key(
        self, scope: ScopeV1, request_id: str, position: int, statement: str,
    ) -> ContentBindingDigest:
        return self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "add": request_id, "request": position,
            "words": _words(probe(statement))})

    def _add_report_entry(
        self, scope: ScopeV1, request_id: str,
    ) -> tuple[str, ForgetAddEntryV1 | None]:
        stored = self._writer.get_control(f"forget_add:{scope.scope_id}")
        entries = [] if stored is None else ForgetAddV1.model_validate(stored["value"]).entries
        for admitted in admitted_request_ids(request_id):
            key = add_report_digest(self._writer, scope.scope_id, admitted)
            found = next((entry for entry in entries if entry.add == key), None)
            if found is not None:
                return admitted, found
        return request_id, None

    def detail_questions(self, scope: ScopeV1, request_id: str) -> set[int]:
        """Do not promote these recorded clarifications to whole-memory choices."""
        with self._writer.mutex:
            _, entry = self._add_report_entry(scope, request_id)
        return {i for i, row in enumerate(entry.requests) if row.detail} if entry else set()

    def _detail_binding(
        self, scope: ScopeV1, session: str, request: str, rows: Mapping[str, _Candidate],
    ) -> ContentBindingDigest:
        return self._writer.bind_content("forget-detail-question", [
            scope.scope_id, session, request,
            sorted((mid, r.revision_id) for mid, r in rows.items())])

    def _detail_limit(
        self, scope: ScopeV1, session_id: str, rows: Iterable[_Candidate],
    ) -> ForgetDetailV1:
        return ForgetDetailV1(
            session=self._writer.bind_content(
                "forget-detail-session", [scope.scope_id, session_id]),
            heads={r.memory_id: r.revision_id for r in rows})

    @staticmethod
    def _close_detail(entry: ForgetAddEntryV1, answered: ForgetDetailV1) -> ForgetAddEntryV1:
        """Only close the selected heads. A sibling question keeps its own authority."""
        question = entry.question
        if question is None or question.session != answered.session:
            return entry
        remaining = {mid: rev for mid, rev in question.heads.items() if mid not in answered.heads}
        return entry.model_copy(update={"question": (
            question.model_copy(update={"heads": remaining}) if remaining else None)})

    def open_details(
        self, scope: ScopeV1, session_id: str, request_id: str | None = None,
    ) -> dict[str, str] | None:
        """Outstanding limits, across intervening messages and service restarts.

        A request cannot answer its own question. A limit without a
        resolved head gives no authority at all to a subsequent number.
        """
        session = self._detail_limit(scope, session_id, ()).session
        with self._writer.mutex:
            stored = self._writer.get_control(f"forget_add:{scope.scope_id}")
            if stored is None:
                return None
            own = (add_report_digest(self._writer, scope.scope_id, request_id)
                   if request_id else None)
            entries = ForgetAddV1.model_validate(stored["value"]).entries
        active = [e.question for e in entries if e.add != own and e.question is not None
                  and e.question.session == session]
        return {mid: rev for q in active for mid, rev in q.heads.items()} if active else None

    def recorded_add_forgets(
        self, scope: ScopeV1, request: AddRequestV1,
    ) -> list[ChatForgetRequest] | None:
        """Project settled native results from the caller's message and recorded offsets."""
        admitted, entry = self._add_report_entry(scope, request.request_id)
        if entry is None or not entry.requests or not entry.parts:
            return None
        statements: dict[str, None] = {}
        for part in entry.parts:
            if part.ordinal >= len(request.messages):
                return None
            message = request.messages[part.ordinal]
            if message.role != "user":
                return None
            raw = message.content.encode()
            for span in part.requests:
                if span.stop > len(raw):
                    return None
                quotes = span.asked or [(span.start, span.stop)]
                try:
                    quoted = " ".join(raw[start:end].decode() for start, end in quotes)
                    words = " ".join(quoted.split())
                except UnicodeDecodeError:
                    return None
                if len(words) > MAX_FORGET_STATEMENT_CHARS:
                    words = words[:MAX_FORGET_STATEMENT_CHARS]
                    if " " in words:
                        words = words[:words.rfind(" ")]
                statements.setdefault(words, None)
        if len(statements) != len(entry.requests):
            return None
        result: list[ChatForgetRequest] = []
        for position, (statement, row) in enumerate(zip(statements, entry.requests, strict=True)):
            if self._add_report_key(scope, admitted, position, statement) != row.request:
                return None
            result.append(ChatForgetRequest(
                statement=statement, status=row.status, forgotten=row.forgotten,
                withheld=row.withheld, bundled=row.bundled, earlier=row.earlier,
                withheld_spans=row.withheld_spans,
                lost=tuple(row.lost), remains=tuple(row.remains),
                possible_matches=tuple(self.readable_spellings(scope, statement))
                if row.status == _INCOMPLETE else (
                    tuple(self.choices(scope, statement)) if row.status == WHICH_ONE else ()),
                unchecked_evidence=row.unchecked_evidence, detail=row.detail))
        return result

    def add_forgets(
        self, scope: ScopeV1, request_id: str, statements: Sequence[str],
    ) -> tuple[list[ChatForgetRequest], int]:
        """What an Add's in-chat forget recorded (``forget_add:{s}``), read only, with each
        request's words from ``statements`` (the Add's own requests, in order); a request
        with no record yet is ``pending``. Also the Add's own memories its forget took. An
        Add a forget overtook was carried out under a re-admission's id
        (``core/readmission.py``), whose record answers for it."""
        request_id, found = self._add_report_entry(scope, request_id)
        rows = {} if found is None else {row.request: row for row in found.requests}
        result: list[ChatForgetRequest] = []
        for position, statement in enumerate(statements):
            row = rows.get(self._add_report_key(scope, request_id, position, statement))
            result.append(ChatForgetRequest(
                statement=statement, status="pending", forgotten=0, withheld=0, bundled=0,
                earlier=False) if row is None else ChatForgetRequest(
                statement=statement, status=row.status, forgotten=row.forgotten,
                withheld=row.withheld, bundled=row.bundled, earlier=row.earlier,
                withheld_spans=row.withheld_spans,
                lost=tuple(row.lost), remains=tuple(row.remains),
                possible_matches=tuple(self.readable_spellings(scope, statement))
                if row.status == _INCOMPLETE else (
                    tuple(self.choices(scope, statement)) if row.status == WHICH_ONE else ()),
                unchecked_evidence=row.unchecked_evidence, detail=row.detail))
        return result, 0 if found is None else found.taken

    def chat_forget(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, statements: Sequence[str], request_id: str | None = None,
        whole: Set[str] = frozenset(), names: Set[str] = frozenset(),
        attributes: Set[str] = frozenset(),
        core_records: Mapping[str, str] | None = None, answer_turn: str | None = None,
    ) -> ChatForgetOutcome:
        """`_chat_forget` as the one operation of each of its requests: a forget by
        statement of the same request of the session already running is joined, not run
        again beside it (`ErasureGate.operation`)."""
        # A request ending in a symbol is also named as the released plugins send it, while
        # it runs only, so their forget by statement of the same sentence joins it; it is
        # never a record's key (`_handled_key`). The plugins send no version saying they
        # keep the symbol, so this holds for every forget by statement.
        keys: list[str] = []
        aliases: dict[str, str] = {}
        if self._complete():
            for statement in statements:
                keys.append(key := self._handled_key(scope, session_id, statement))
                if (plain := _plugin_reading(statement)) is not None:
                    aliases[self._handled_key(scope, session_id, plain)] = key
        # Each forget is the own of the requests it serves, under each name the operation
        # has: a confirmation of one of them joining it reads those (`_own_intents`).
        tags = [(self._request_tag(scope, key), *(
            self._request_tag(scope, alias) for alias, named in aliases.items() if named == key))
            for key in keys]
        with gate_for(self._writer).operation(scope.scope_id, keys, aliases=aliases):
            # Unbound callers can supply a single bundle as several clauses.
            # A group of whole referents uses the shared identity resolution.
            if (request_id is None or len(statements) <= 1 or not self._complete()
                    or all(text in whole for text in statements)):
                result = self._asking(statements)._chat_forget(
                    scope, authorize, user_id=user_id, session_id=session_id,
                    statements=statements, request_id=request_id, tags=tags,
                    whole_asks=whole, name_asks=names, attribute_asks=attributes,
                    core_records=core_records, answer_turn=answer_turn)
                if statements and core_records and request_id is not None and self._complete():
                    self.enforce_own_words(
                        scope, authorize, session_id=session_id, request_id=request_id)
                return result

            # Keep the operation and report together, but never pool authority,
            # candidates or effect decisions across independent requests.
            items = _ChatItems()
            items.rows, _ = self.add_forgets(scope, request_id, statements)
            items.created = self._created_by(scope, request_id)
            outcomes: list[ChatForgetOutcome] = []
            for i, words in enumerate(statements):
                items.position = i
                result = self._asking([words])._chat_forget(
                    scope, authorize, user_id=user_id, session_id=session_id,
                    statements=[words], request_id=request_id, tags=tags[i:i + 1],
                    whole_asks=whole & {words}, name_asks=names & {words},
                    attribute_asks=attributes & {words}, items=items, core_records=core_records,
                    answer_turn=answer_turn)
                items.rows = list(result.requests)
                outcomes.append(result)
            if core_records:
                self.enforce_own_words(
                    scope, authorize, session_id=session_id, request_id=request_id)
            return ChatForgetOutcome(
                forgotten=sum(r.forgotten for r in outcomes),
                changed=sum(r.changed for r in outcomes), marked=sum(r.marked for r in outcomes),
                withdrawn=sum(r.withdrawn for r in outcomes), calls=sum(r.calls for r in outcomes),
                withheld=sum(r.withheld for r in outcomes),
                cascaded=sum(r.cascaded for r in outcomes),
                affected=sum(r.affected for r in outcomes), requests=tuple(items.rows),
                taken=max(r.taken for r in outcomes),
                veto=next((r.veto for r in outcomes if r.veto is not None), None))

    def _chat_openings(
        self, scope: ScopeV1, session_id: str, said: list[str],
        tags: Sequence[tuple[ContentBindingDigest, ...]], whole_asks: Set[str],
        originals: Mapping[str, str],
    ) -> tuple[list[str], Sequence[tuple[ContentBindingDigest, ...]], dict[int, str]]:
        """Hold unresolved requests out of the batch while retaining their positions."""
        # A grouped Add must settle identity before pooling targets and
        # evidence. An open sibling supplies neither authority nor a shadow.
        # Keep the original positions for the durable per-request digests.
        pending: dict[int, str] = {}
        if len(said) > 1 and self._complete():
            for slot, text in enumerate(said):
                statement = asked_part(_listed_request(originals.get(text, text), text))
                if tells_new(text):
                    continue
                entry = self._entry(scope, key=self._handled_key(scope, session_id, text))
                if entry and entry.statement in ("forgotten", "nothing_matched"):
                    continue
                alternatives, _ = self._alternatives(
                    scope, statement, None, whole=text in whole_asks)
                if len(alternatives) > 1 and not (self._core and self.people_apart(
                        scope, statement, whole=text in whole_asks)):
                    pending[slot] = text
            if pending:
                said = [text for slot, text in enumerate(said) if slot not in pending]
                tags = [tag for slot, tag in enumerate(tags) if slot not in pending]
        return said, tags, pending

    @staticmethod
    def _names_whole(rows: Mapping[str, _Candidate], said: Sequence[str]) -> bool:
        return bool(rows) and all(any(token_seq(r.statement) == token_seq(text)
                                      for text in said) for r in rows.values())

    @staticmethod
    def _open_rows(
        opened: Mapping[str, str] | None, rows: Sequence[_Candidate], said: Sequence[str],
    ) -> dict[str, _Candidate]:
        """Keep the current head even if the originally displayed revision has moved."""
        if not opened:
            return {}
        return {row.memory_id: row for row in rows if row.memory_id in opened and not any(
            token_seq(row.statement) == token_seq(text) for text in said)}

    @staticmethod
    def _literal_answer(
        value: str, windows: Mapping[str, forget_hooks.RequestRange],
        rows: Mapping[str, _Candidate],
    ) -> bool:
        window = windows.get(value)
        if window is None or len(window.asked) != 1 or window.separate:
            return False
        head = next(iter(rows.values())).statement
        tail = contrast_tail(head)
        return token_contained(value, head) and (tail is None or (
            token_contained(value, tail[1]) and not token_contained(value, tail[0])))

    def _check_chat_cut(
        self, scope: ScopeV1, session_id: str, request_id: str | None,
        request_parts: Sequence[ForgetAddPartV1] | None, said: Sequence[str],
        statements: Sequence[str], active: Sequence[str], originals: Mapping[str, str],
        windows: Mapping[str, forget_hooks.RequestRange], attribute_asks: Set[str],
        restricted: bool, part_context: str | None,
        list_request: str | None, targets: Mapping[str, _Candidate],
        to_forget: dict[str, _Candidate], carry: list[QuoteSpanV1], cut: str | None,
        reworded: list[ForgetRewordV1], chat_parts: BoundWish | None,
        limited_rows: dict[str, _Candidate], partial_rows: dict[str, _Candidate],
        enumerated: Mapping[int, set[str]], independent: Sequence[_Candidate],
        before_rows: Sequence[_Candidate], contrast_ids: Set[str], taken_judged: Sequence[_Judged],
        serves: Mapping[str, set[int]], declined: set[str],
        conflicts: list[list[str]], undivided: dict[str, list[str]], due: bool, may_edit: bool,
        reported: Callable[[Sequence[ChatForgetRequest]], list[ChatForgetRequest]], calls: int,
        *, proposes: bool = False,
    ) -> ChatForgetOutcome | tuple[BoundWish | None, list[QuoteSpanV1], str | None,
                                   list[ForgetRewordV1], int, ForgetDetailV1 | None, str | None]:
        """Validate edits and their complete impact before the writer can act.

        With ``proposes`` (a forget core decides and nobody is there to answer) a plan this
        check would stop is handed on as it stands: no question is asked that nobody could
        answer, nothing is recorded here, and the core's votes decide row by row.
        """
        part_seed: ForgetSeedV1 | None = None
        single = len(said) == 1
        opened = self.open_details(scope, session_id, request_id) if active and request_id else None
        if single and len(active) == 1 and may_edit and not due and not list_request:
            blocked_changes: set[str] = set()
            change = self._ended_change(
                scope, said[0], before_rows, to_forget.keys(), extra=carry, blocked=blocked_changes,
                partial=partial_rows.keys(),
                own=lambda value: self._assignment_spans(
                    scope, session_id, request_id, request_parts or (),
                    originals.get(said[0], said[0]), (value,)))
            if change:
                edit, prior, used = change
                to_forget.clear()
                if prior:
                    to_forget[prior.memory_id] = prior
                answered = (self._detail_limit(scope, session_id, [
                    row for row in before_rows if row.memory_id in edit.wordings])
                    if opened is not None else None)
                return (None, edit.spans, edit.seed.statement, list(edit.wordings.values()),
                        calls + used, answered, edit.prior_value)
            if blocked_changes:
                declined.update(blocked_changes)
                attribute_asks = {*attribute_asks, said[0]}
        # Exact statements identify an entire fact. A number or a new
        # entity vote cannot silently widen an earlier detail request.
        held = self._open_rows(opened, before_rows, said)
        reply = opened is not None and (
            bool(held.keys() & targets.keys()) or not targets or (
                not opened and not self._names_whole(targets, said)))
        # A missing or undecided earlier reading conveys no authority.
        # A literal old value in a mixed assertion still has a current
        # counterpart, even when the earlier question was never parsed.
        if single and active and not reply:
            reply = any((pair := contrast_tail(row.statement)) is not None
                        and token_contained(said[0], pair[1])
                        and not token_contained(said[0], pair[0]) for row in targets.values())
        matched = bool(single and len(targets) == 1 and opened and all(
            opened.get(mid) == r.revision_id for mid, r in targets.items()))
        literal = (reply and matched and may_edit and statements[0] == said[0]
                   and self._literal_answer(said[0], windows, targets)
                   and not (chat_parts and chat_parts[0].keep))
        if literal:
            # A mechanical whole-ID wish grants no authority over other parts.
            chat_parts = None
        if literal or (chat_parts is not None and chat_parts[0].keep):
            preview, used = self._preview_cut(
                scope, statements[0], list(to_forget.values()), to_forget.keys(), [],
                whole=False, phrase=None, asks=False, pick=None, wordings={},
                replacing=True, unqualified=True, bound=chat_parts, literal=literal)
            calls += used
            if not isinstance(preview, _ProjectedCut):
                declined.update(to_forget)
            else:
                cut = preview.seed.statement
                part_seed = preview.seed
                reworded = list(preview.wordings.values())
                carry = [*preview.spans, *carry]
                to_forget.clear()
        _decline_undivided(undivided, to_forget.keys(), declined, conflicts)
        if (limited_rows and single and not restricted and not (attribute_asks & set(said))
                and len(statements) == 1):
            _independent_scope(limited_rows, chat_parts, statements[0], independent)
        limited_rows.update(held)
        if reply:
            limited_rows.update(targets)
        partial_rows.update(limited_rows)
        chat_parts = _protect_scope(
            chat_parts, partial_rows, {mid for ids in enumerated.values() for mid in ids},
            required=limited_rows.keys())
        if single and chat_parts and not declined:
            assigned_values: tuple[str, ...] = ()
            if literal and part_seed is not None:
                assigned_values = (said[0],)
            elif list_request and chat_parts[0].assignments:
                assigned_values = chat_parts[0].targets[0].values
            elif part_seed is not None and _grounded_part_edit(
                    chat_parts, said[0], to_forget.keys(), reworded):
                # A supported edit can leave the selected detail readable
                # in the command until the later sweep. Use only the leaf
                # grounded in both the source and the admitted request.
                chosen_leaf = chat_parts[0].targets[0].part_ids
                assigned_values = tuple(p.quoted_value for p in chat_parts[1][0].parts
                                        if p.id in chosen_leaf)
            if assigned_values:
                own_values = self._assignment_spans(
                    scope, session_id, request_id, request_parts or (),
                    list_request or originals.get(said[0], said[0]), assigned_values)
                carry.extend(span for span in own_values if not _overlaps(span, carry))
        obligations = chat_parts[0].obligations if chat_parts is not None else ()
        part_versions = chat_parts[0].retained if chat_parts else ()
        chat_held: list[_Candidate] = []
        if (obligations or part_versions) and not self._owner.keeps_readable(
                scope, obligations, removed=to_forget.keys(), spans=carry, wordings=reworded,
                retained=part_versions):
            declined.update(ob.memory_id for ob in obligations)
            chat_held = [partial_rows[mid] for mid, _ in part_versions]
            declined.update(row.memory_id for row in chat_held)
        part_blocked = restricted and (
            not single or part_seed is None or due or not _grounded_part_edit(
                chat_parts, said[0], to_forget.keys(), reworded, part_context))
        # Only an explicit scope outside the object limits that object.
        qualified = {text for text in said if text in windows and windows[text].separate}
        if reply:
            qualified.update(said)
        # An answer must demonstrably cut the selected detail. Withholding
        # just its occurrence in the command is never a successful edit.
        missed = reply and (not matched or part_seed is None or (not literal and not (
            _grounded_part_edit(chat_parts, said[0], to_forget.keys(), reworded))))
        # The chat scan already separated request spans from judged evidence.
        former = _superseded_value(
            originals[said[0]], before_rows, contrast_ids, reworded, taken_judged,
            lambda row: self._former_assignment(scope, row),
        ) if single and qualified and contrast_ids and not to_forget and not reply else None
        whole_blocked = bool(qualified and (to_forget or _takes_sentence(
            taken_judged, carry, former.quotes if former else ())))
        if not (part_blocked or whole_blocked) and (restricted or (qualified and carry)):
            # The cut's preview covered its own spans. Check it again with
            # every restating span that this chat turn is about to withhold.
            # A spans-only forget is admitted against its seed. Preview the
            # same statement and evidence as _forget_spans will prepare.
            preview_seed = part_seed
            if former and carry and preview_seed is None:
                preview_seed = self._seed(scope, cut or statements[0], carry, None)
            with using_parts(chat_parts):
                impacts, _, admitted, _ = self._affected(
                    scope, (), carry, preview_seed, words=active, rewordings=reworded,
                    own_names=False)
            lost = _unavailable(impacts)
            if former and admitted == reworded and former.memory_id != reworded[0].memory_id:
                # Only an admitted replacement can release its former value.
                lost.discard(former.memory_id)
            whole_blocked = bool(qualified and (
                lost or ((former or reply) and admitted != reworded)))
            part_blocked = restricted and not _grounded_part_edit(
                chat_parts, said[0], _unavailable(impacts), admitted, part_context)
        if proposes and (declined or part_blocked or whole_blocked or missed):
            return chat_parts, carry, cut, reworded, calls, None, None
        if declined or part_blocked or whole_blocked or missed:
            # Chat has no confirmation at which to accept a larger loss. Bind the
            # choice to the request that selected the head, never to its neighbour.
            # Presence alone can nominate a cut, not a whole take. A later
            # judgement can relabel that head without removing its limit.
            limited = limited_rows.keys() & declined
            no_choice = bool(restricted or qualified or limited or (attribute_asks & set(said))
                             or conflicts or (chat_parts and chat_parts[0].keep))
            binding = (self._detail_binding(scope, session_id, request_id, targets)
                       if no_choice and request_id else None)
            labels = [] if no_choice else (conflicts[0] if conflicts else keep_labels(chat_parts))
            questions_for_add: list[ChatForgetRequest] = []
            for index, words in enumerate(said):
                mine_held = [] if no_choice else [
                    row for row in chat_held if single or index in serves.get(row.memory_id, ())]
                if mine_held and not (restricted or conflicts):
                    self._ask_parts(scope, session_id, (words, statements[index],
                                    originals.get(words, words)), mine_held)
                choices = tuple(labels) if single else ()
                # The plan stopped before any write. There is no partial
                # result or unchecked evidence to report.
                questions_for_add.append(ChatForgetRequest(
                    words, WHICH_ONE, 0, 0, 0, False, possible_matches=choices, detail=binding))
            question = (self._detail_limit(scope, session_id, targets.values())
                        if binding and opened is None else None)
            merged, taken = self._record_add(
                scope, request_id, reported(questions_for_add), 0, request_parts or (),
                question=question)
            return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0,
                                     calls=calls, requests=tuple(merged), taken=taken)
        answered = (self._detail_limit(scope, session_id, targets.values())
                    if opened is not None and targets else None)
        return chat_parts, carry, cut, reworded, calls, answered, None

    def _chat_forget(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, statements: Sequence[str], request_id: str | None = None,
        items: _ChatItems | None = None,
        tags: Sequence[tuple[ContentBindingDigest, ...]] = (), whole_asks: Set[str] = frozenset(),
        name_asks: Set[str] = frozenset(),
        attribute_asks: Set[str] = frozenset(),
        core_records: Mapping[str, str] | None = None, answer_turn: str | None = None,
    ) -> ChatForgetOutcome:
        """Propose changes for the requests in one Add and report the core decisions.

        With a core and a record for every request (``core_records``: the request's words to
        the id ``ForgetCore.read`` gave when it was read), everything this method plans is
        only a proposal: it is handed to the core (`_settle_chat`) and this method writes
        nothing. ``answer_turn`` names the turn of the one person who reads the reply here and
        can answer in the same conversation; without it nobody is asked.

        ``whole_asks`` are the statements that ask for all of who or what they name, and
        ``name_asks`` those that ask for a name.

        The Add enforces earlier forgets separately, even when it carries no request.
        A request already settled by a confirmation keeps its earlier result. No
        proposal is carried out without the record of what the person asked.

        Raises:
            QuoteMemError: ``service_unhealthy`` without a Search or provider;
                ``provider_unavailable`` when a pick decision got fewer than two answered
                votes; the forget's own errors.
        """
        # Counters declared up front (annotation only): strict Pyright need not re-infer them
        # through the loops of the forget block.
        calls: int
        position: int
        index: int
        i: int
        used: int
        alone: int
        more_calls: int
        taken: int
        said = list(statements)
        grouped = items or _ChatItems()
        asked_words, originals = grouped.words, grouped.originals
        windows, part_only = grouped.windows, grouped.part_only
        if said and grouped.parts is None:
            grouped.parts = self._request_parts(
                scope, session_id, request_id, said=asked_words, originals=originals,
                part_only=part_only, windows=windows, turns_by_request=grouped.turns)
        request_parts = grouped.parts
        said, tags, pending = self._chat_openings(
            scope, session_id, said, tags, whole_asks, originals)

        def reported(rows: Sequence[ChatForgetRequest]) -> list[ChatForgetRequest]:
            ordered = list(rows)
            for slot, text in pending.items():
                ordered.insert(slot, ChatForgetRequest(text, WHICH_ONE, 0, 0, 0, False))
            if items is None:
                return ordered
            combined = items.rows.copy()
            combined[items.position:items.position + 1] = ordered
            return combined

        restricted = any(text in part_only for text in said)
        if (not pending and not restricted and HOOKS.plan_override and HOOKS.plan_executor
                and (plan := forget_hooks.planned(PlanInput(
                    scope.scope_id, "in_chat", f"{session_id}:{request_id}", self._commit_seq(),
                    tuple(said)))) is not None):
            applied = apply_plan(cast("StatementForget", self), scope, authorize, session_id,
                                 plan)
            return ChatForgetOutcome(
                forgotten=sum(row.outcome == VERIFIED and row.memory_id is not None
                              for row in applied),
                changed=sum(row.outcome == "changed" for row in applied), marked=0,
                withdrawn=0, calls=0,
                withheld=sum(row.withheld_spans or 0 for row in applied))
        if self._search is None or self._provider is None:
            raise QuoteMemError("service_unhealthy", "Forget by statement has no Search or judge")
        complete = self._complete()
        # The plugins' whole words of each request key it and report it; the judge
        # and the matching read only what it asks to forget (`forget_requests.asked_part`), as
        # the prepare reads it, never the new value told after it.
        if not plain(complete):
            request_parts = None
        part_context = part_only.get(said[0]) if plain(complete) and len(said) == 1 else None
        statements = [part_context or asked_part(_listed_request(originals.get(text, text), text))
                      for text in said] if plain(complete) else said
        sender = (self._pick_sender() if plain(complete)
                  else self._sender(CHAT_FORGET_REASONING_EFFORT))
        back = Enforced()
        calls = 0
        if plain(complete) and plain(request_id) is not None and not grouped.position:
            back = self.enforce_add(scope, authorize, session_id=session_id,
                                    request_id=cast(str, request_id))
            calls = back.calls
            if back.changed and (early := known_early(self._writer)) is not None:
                early.purge(scope.scope_id)
            if not plain(statements):
                if pending:
                    merged, taken = self._record_add(
                        scope, request_id, reported([]), len(back.memory_ids),
                        request_parts or ())
                    return ChatForgetOutcome(
                        forgotten=len(back.memory_ids), changed=0, marked=0, withdrawn=0,
                        calls=calls, withheld=len(back.withheld), requests=tuple(merged),
                        taken=taken)
                # Recall falls back to reading each piece when the Add has no recorded
                # ranges. Preserve an explicit empty reading for a quote or a refusal,
                # without replacing a tagged Add's earlier result on a resend.
                unresolved: list[str] = []
                parts = self._request_parts(scope, session_id, request_id, without_requests=True,
                                            unsettled=unresolved)
                if parts or unresolved:
                    # A refused reading can restrict a later selection.
                    # It can never authorize an edit on its own.
                    question = self._detail_limit(scope, session_id, _sharing(
                        " ".join(unresolved), self._memories(scope))) if unresolved else None
                    self._record_add(scope, request_id, (), 0, parts, only_new=True,
                                     question=question)
                taken = 0
                if back.memory_ids:
                    _, taken = self._record_add(
                        scope, request_id, (), len(back.memory_ids), parts)
                return ChatForgetOutcome(
                    forgotten=len(back.memory_ids), changed=0, marked=0, withdrawn=0,
                    calls=calls, withheld=len(back.withheld), taken=taken)
            if request_parts is None:
                request_parts = self._request_parts(scope, session_id, request_id)
        picks: list[tuple[str, list[_Candidate], list[QuoteSpanV1], list[str],
                          list[_Candidate]]] = []
        overviews = {row.memory_id for row in self._overviews(scope)}
        summaries = [row for row in self._summaries(scope)
                     if not self._records_request(scope, row.quotes, complete=complete)]
        # A complete forget embeds the requests once, so a fact told in another language than
        # the request is a candidate too (the judge still decides). Its candidates and picks
        # are the prepare's (`_matched`, `_pick_sender`): one request decides alike on both
        # paths. A request its forget by statement already handled in this
        # session reads only what changed after that prepare read the scope.
        phrases = self._phrases([probe(statement) for statement in statements])[0] if (
            plain(complete)) else []
        current = ([row for row in self._memories(scope)
                    if row.memory_id not in overviews]
                   if phrases else [])
        handled = [self._handled_key(scope, session_id, statement) for statement in said
                   ] if plain(complete) else []
        covered: dict[int, int] = {}
        confirmed: dict[int, Forgotten] = {}
        ran: dict[int, int | None] = {}
        for position, key in enumerate(handled):
            entry = self._entry(scope, key=key)
            if entry is not None and entry.statement in ("forgotten", "nothing_matched"):
                ran[position] = entry.statement_seq
                if entry.statement_seq is not None:
                    covered[position] = max(covered.get(position, 0), entry.statement_seq)
            # What either path already forgot of this request is not read again: a plan still
            # unconfirmed settled nothing (its prepare may never be confirmed), and neither did
            # a forget that matched nothing (the user asking again is read whole).
            seen = [] if entry is None else [seq for seq, done in (
                (entry.statement_seq, entry.statement == "forgotten"),
                (entry.chat_seq, entry.in_chat == "forgotten")) if seq is not None and done]
            if entry is not None and seen:
                covered[position] = max([*seen, *([covered[position]] if position in covered
                                                  else [])])
            if entry is not None and entry.statement == "forgotten":
                # Its confirmation forgot it then: what the user told after it, restating it
                # in their own words, is new.
                phrase = phrases[position] if phrases else None
                confirmed[position] = Forgotten(
                    statements[position], entry.at, () if phrase is None else phrase.raw,
                    "" if phrase is None else phrase.space)
        # A request its forget by statement already ran for (confirmed, or matched nothing)
        # is that forget's: its own turn takes no memory that forget read, left or
        # changed, nor any other by a rule of its own (a name, a correction, what a
        # confirmation left unreadable); it reads only the memories and sentences of the
        # Evidence ingested after that forget read the scope (`_fresh`).
        active = [statement for position, statement in enumerate(statements)
                  if position not in ran]
        unsettled = {position for position in range(len(statements)) if position not in ran}
        lead = next((position for position in range(len(statements)) if position not in ran),
                    None)
        fresh, told_since = (self._fresh(scope, ran.values(), request_id) if plain(complete) and ran
                             else (set[str](), set[str]()))
        old_cars = {position for position, statement in enumerate(statements)
                    if plain(complete) and _old_car(statement, said[position])}
        blocked = set(old_cars)
        single = len(statements) == 1
        previous, successors = self._alternatives(
            scope, statements[0], None, whole=said[0] in whole_asks) if (
            plain(complete) and plain(single) and not ran and not tells_new(said[0])) else ([], [])
        ambiguous = len(previous) > 1
        if ambiguous:
            active = []
            unsettled.clear()
            lead = None
            blocked.add(0)
        elif old_cars == {0} and plain(single) and 0 not in ran:
            if previous or self._has_grounded_old_car(scope, statements[0], current):
                blocked.clear()
            else:
                # Nothing tells which car is the old one: as the prepare, nothing is judged.
                active = []
                unsettled.clear()
                lead = None
        # A person asked as a whole, and what an ``agent`` Add held apart from them or under
        # the name a request writes, by the link it recorded (`_whole_people`, `_held_due`), as
        # the prepare takes them; what it held apart from someone else a request names joins
        # that request's pick, its free places first (`_held_offered`).
        people_rows: list[_Candidate] = []
        due = whole = frozenset[str]()
        whole_people: frozenset[str] = frozenset()
        persons = [whole_words(statement, words in whole_asks)
                   for statement, words in zip(statements, said, strict=True)]
        due_rows: list[_Candidate] = []
        replacing = plain(complete) and self._owner.forgets_completely()
        bound = {
            position: decision for position in sorted(unsettled - blocked - covered.keys())
            if replacing and len(active) > 1 and asks_name(statements[position])
            and (decision := self._chat_bound_name(scope, statements[position]))[1]
        }
        rules: dict[int, list[_Candidate]] = {}
        offered_due: dict[int, frozenset[str]] = {}
        if bound:
            for position in sorted(unsettled - blocked):
                if position in bound:
                    rows, names_for_request, _, _ = bound[position]
                    rules[position] = rows
                    offered_due[position] = frozenset(entity for entity, _ in names_for_request)
                    continue
                person_rows, resolved, taken_whole = self._with_records(
                    scope, [persons[position]], *self._whole_of(scope, [persons[position]]))
                whole_people |= taken_whole
                held, held_rows = self._held_due(scope, [statements[position]], resolved)
                rules[position] = [*person_rows, *held_rows]
                offered_due[position] = held
                due |= held
        elif plain(complete) and plain(active):
            asked_people = [persons[position] for position in sorted(unsettled)]
            people_rows, whole, whole_people = self._with_records(
                scope, asked_people, *self._whole_of(scope, asked_people))
            due, due_rows = self._held_due(scope, active, whole)
        person: _AskedPerson = _AskedPerson(_people_asked(active), whole)
        offered: dict[int, list[_Candidate]] = {}
        # The rest of the person's message says what a request points at ("forget both").
        whole_turns = [turn.more if plain(complete) and (turn := grouped.turns.get(words)) else None
                       for words in said]
        # A request for a whole thing may mean many rows, so the core's votes decide on every
        # row one vote of any reader names, and the readers see all that the Search found.
        topics: set[int] = {
            i for i, words in enumerate(said)
            if self._core is not None and core_records and plain(complete)
            and i not in ran and words in core_records and words not in part_only
            and (window := windows.get(words)) is not None
            and window.topic and not window.separate}
        further: list[tuple[int, list[_Candidate]]] = []
        named: dict[str, _Candidate] = {}
        evidence: dict[int, list[Classification]] = {}
        doubted: dict[int, set[str]] = {}
        itself: dict[int, set[str]] = {}
        for position, statement in enumerate(statements):
            if position in blocked:
                picks.append((statement, [], [], [], []))
                continue
            if plain(complete):
                # Words the readers did not agree on find nothing alone: search the message.
                query, phrase = probe(statement), phrases[position] if phrases else None
                if (message := whole_turns[position]) and said[position] not in originals:
                    query = probe(message[-MAX_FORGET_STATEMENT_CHARS:])
                    phrase = next(iter(self._phrases([query])[0]), None)
                hit_ids = self._hits(scope, user_id, query, CHAT_SEARCH_TOP_K)
                beyond: list[_Candidate] = []
                candidates = [row for row in self._matched(
                    scope, hit_ids, phrase, current, words=query,
                    after=covered.get(position),
                    beyond=beyond if position in topics else None)[0]
                    if (position not in ran or row.memory_id in fresh) and (
                        position not in confirmed
                        or not relearns(self._tolds(row), confirmed[position], row.statement))]
                if position not in ran:
                    since = None if position not in covered else {
                        row.memory_id for row in self._memories(scope, after=covered[position])}
                    more = [row for row in self._held_offered(
                        scope, [statement], offered_due.get(position, due),
                        [row.memory_id for row in candidates])
                        if since is None or row.memory_id in since]
                    free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
                    candidates = [*candidates, *more[:free]]
                    offered[position] = more[free:]
                    if position in topics:
                        further += [(position, page) for page in topic_pages(
                            beyond, (*candidates, *more))]
                picks.append((statement, candidates, [], [], [] if position in ran
                              else _sharing(statement, summaries)))
                continue
            hit_ids = self._hits(scope, user_id, statement, CHAT_SEARCH_TOP_K)
            candidates = [row for row in self._candidates(scope, hit_ids)[0]
                          if not self._records_request(scope, row.quotes)]
            spans, texts = self._sentences(scope, statement, hit_ids)
            picks.append((statement, candidates, spans, texts, _sharing(statement, summaries)))
        all_of = {words: statement for words, statement in zip(said, statements, strict=False)
                  if asks_all_of(statement, words in whole_asks)
                  and words not in name_asks and words not in attribute_asks}

        def in_context(index: int) -> str:
            return _in_context(
                statements[index], whole_turns[index] or part_context or said[index],
                whole=said[index] in whole_asks)

        jobs = [(index, kind, in_context(index)
                 if plain(complete) and kind in ("memory", "offered") else statement, texts)
                for index, (statement, candidates, _, sentences, shared) in enumerate(picks)
                for kind, texts in (("memory", self._pick_statements(
                                         scope, candidates, all_of=all_of.get(said[index]))
                                     if plain(complete) else [row.statement for row in candidates]),
                                    ("offered", self._pick_statements(
                                        scope, offered.get(index, []),
                                        all_of=all_of.get(said[index]))),
                                    ("sentence", sentences),
                                    ("summary", [row.statement for row in shared])) if texts]

        def decide(job: tuple[int, str, str, list[str]]) -> tuple[int, str, ForgetPickV1]:
            whole = plain(complete) and said[job[0]] in whole_asks
            return job[0], job[1], pick_targets(
                job[2], job[3], self._whole_sender(sender, whole), rounds=_rounds,
                minimal=not complete, whole=whole,
                widely=plain(complete) and job[1] in ("memory", "offered", "further"))

        jobs += [(index, "further", in_context(index), self._pick_statements(scope, page))
                 for index, page in further]
        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job) for job in jobs]
            decided = [future.result() for future in futures]
        # The pages past the first one stand last, in order.
        read_on = [pick for _, _, pick in decided[len(decided) - len(further):]]
        del decided[len(decided) - len(further):]

        def name(index: int, rows: Sequence[_Candidate]) -> None:
            for row in rows:
                named.setdefault(row.memory_id, row)
                serves.setdefault(row.memory_id, set()).add(index)

        targets: dict[str, _Candidate] = {}
        # The requests each target serves (by position), which its forget carries.
        serves: dict[str, set[int]] = {}
        requested: set[str] = set()
        withdrawn: set[str] = set()
        asked: dict[int, dict[int, _Candidate]] = {}
        partial_rows: dict[str, _Candidate] = {}
        says_more: set[str] = set()
        limited_rows: dict[str, _Candidate] = {}
        unrelated_heads: set[str] = set()
        told_only: set[str] = set()
        dependent: dict[str, str] = {}
        offered_picks: set[str] = set()
        contrast_ids: set[str] = set()
        whose_ids: set[str] = set()
        enumerated: dict[int, set[str]] = {}
        participants: set[str] = set()
        for (index, page), pick in zip(further, read_on, strict=True):
            calls += pick.calls
            evidence.setdefault(index, []).extend(classifications(pick, page))
            name(index, topic_rows([(pick, page)]))
            doubted.setdefault(index, set()).update(not_the_fact(pick, page))
            itself.setdefault(index, set()).update(the_fact_itself(pick, page))
        for index, kind, pick in decided:
            calls += pick.calls
            if kind in ("memory", "offered"):
                judged_rows = picks[index][1] if kind == "memory" else offered[index]
                evidence.setdefault(index, []).extend(classifications(pick, judged_rows))
                if plain(complete) and said[index] in name_asks:
                    pick, whose = self._with_whose_name(
                        scope, statements[index], pick, judged_rows)
                    whose_ids |= whose
                doubted.setdefault(index, set()).update(not_the_fact(pick, judged_rows))
                itself.setdefault(index, set()).update(the_fact_itself(pick, judged_rows))
                if index in topics:
                    # What only some votes named is their candidate, not yet this plan's.
                    name(index, topic_rows([(pick, judged_rows)]))
                    pick = replace(
                        pick, targets=tuple(i for i in pick.targets if i not in pick.tells_only),
                        tells_only=(), roles=tuple(
                            UNRELATED if i in pick.tells_only else role
                            for i, role in enumerate(pick.roles)))
                window = windows.get(said[index])
                detail = said[index] in attribute_asks or said[index] in part_only
                if plain(complete) and index not in topics:
                    pick = self._chat_nominations(
                        pick, scoped=detail or restricted or window is None or bool(window.scoped),
                        selects=said[index] in whole_asks and self._selects(window))
                if (plain(complete) and said[index] not in whole_asks | name_asks
                        and not asks_name(statements[index])):
                    context = self._event_context(scope, judged_rows, pick)
                    participants.update(judged_rows[i].memory_id for i in context)
                    if context:
                        pick = replace(pick, roles=tuple(
                            IDENTITY if i in context else role
                            for i, role in enumerate(pick.roles)),
                            targets=tuple(i for i in pick.targets if i not in context),
                            tells_only=tuple(i for i in pick.tells_only if i not in context))
                unrelated_heads.update(_unrelated_heads(pick, judged_rows))
                limited_rows.update(_tells_scope(pick, judged_rows, detail=detail))
                if said[index] not in whole_asks:
                    # A row called a part that holds words of the request states the asked
                    # fact beside others. One that holds none is a member of what was asked
                    # ("all the health information"), and the votes decide on it.
                    says_more |= {
                        mid for mid, row in _part_scope(pick, judged_rows).items()
                        if content_terms(statements[index]) & content_terms(" ".join(
                            (row.statement, *self._quote_texts(row.quotes))))}
                    # In the standard ballot a part covers some of the request.
                    # Only the detail ballot defines it as a row saying more.
                    # Keep the seal for a limited cut. Independent members of
                    # a set still need the whole effect check before removal.
                    if (not plain(complete) or window is None or window.scoped
                            or restricted or detail_question(statements[index])):
                        partial_rows.update(_part_scope(pick, judged_rows))
                    if plain(single):
                        dependent.update(_dependent_identities(pick, judged_rows))
            chosen = self._chat_pick_indices(
                kind, pick, picks[index][1], offered.get(index, []), picks[index][0],
                originals.get(said[index], said[index]), contrast_ids, complete=complete,
                enumerated=enumerated.setdefault(index, set()))
            for i in chosen:
                if kind == "memory":
                    row = picks[index][1][i]
                    targets.setdefault(row.memory_id, row)
                    requested.add(row.memory_id)
                    asked.setdefault(index, {})[i] = row
                    serves.setdefault(row.memory_id, set()).add(index)
                elif kind == "offered":
                    row = offered[index][i]
                    targets.setdefault(row.memory_id, row)
                    requested.add(row.memory_id)
                    offered_picks.add(row.memory_id)
                    serves.setdefault(row.memory_id, set()).add(index)
                elif kind == "summary":
                    withdrawn.add(picks[index][4][i].memory_id)
        given_names = frozenset[tuple[str, str]]()
        uncertain = False
        within: Within = {}
        old_rows: list[_Candidate] = []
        old_spans: list[QuoteSpanV1] = []
        retained: list[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]] = []
        ruled_ids = contrast_ids | whose_ids
        if plain(complete) and plain(single) and plain(active) and 0 not in blocked:
            selected = {row.memory_id: row for row in asked.get(0, {}).values()}
            retained, used = self._bound_past(
                scope, statements[0], selected, picks[0][1], sender)
            calls += used
            if previous:
                for row in successors:
                    selected.pop(row.memory_id, None)
            if previous or (
                    0 in old_cars and not retained and self._without_successors(scope, selected)):
                followed = {row.memory_id for row in asked.get(0, {}).values()} - selected.keys()
                for memory_id in followed & targets.keys():
                    del targets[memory_id]
                requested -= followed
                asked[0] = {i: row for i, row in asked.get(0, {}).items()
                            if row.memory_id in selected}
            elif 0 in old_cars and not retained:
                blocked.add(0)
                targets.clear()
                requested.clear()
                asked.pop(0, None)
                serves.clear()
                active = []
                unsettled.clear()
                lead = None
        if plain(complete) and plain(active):
            # A request to forget a person's or an animal's name takes every memory giving it,
            # as the prepare does.
            # Only for a request no earlier forget settled: what that forget took was the
            # referent; the rule finds no new one among what it left ("forget my friend's
            # name" after the plugin took Alice of two friends leaves Bruno).
            named_rows, given_names, uncertain, within = self._referent_namers(
                scope, [statement for position, statement in enumerate(statements)
                        if position not in ran and position not in covered
                        and position not in bound])
            # An old value, a person as a whole: by rule too, as the prepare takes them.
            old_rows, old_calls, holding = (previous, 0, []) if previous else self._old_values(
                scope, [(statement, picks[position][1], said[position])
                        for position, statement in enumerate(statements)
                        if position not in ran], sender)
            asking_old = next((statement for statement in active
                               if old_value(statement) is not None), None)
            if asking_old and len(active) == 1:
                old_rows = self._specific_home(targets, old_rows)
            old_spans, _, used = (self._old_clauses(scope, holding, asking_old, sender)
                                  if asking_old is not None else ([], [], 0))
            calls += old_calls + used
            old_spans.extend(placement.predecessor for placement, _, _ in retained)
            for row in (*named_rows, *old_rows, *people_rows, *due_rows):
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
                ruled_ids.add(row.memory_id)
                serves.setdefault(row.memory_id, set()).update(unsettled)
            for position, rows in rules.items():
                for row in rows:
                    targets.setdefault(row.memory_id, row)
                    requested.add(row.memory_id)
                    ruled_ids.add(row.memory_id)
                    serves.setdefault(row.memory_id, set()).add(position)
            # A name request's exclusions apply only to the targets it serves.
            unnamed = self._unnamed_picks(
                scope, targets, ({row.memory_id for rows_ in asked.values()
                                  for row in rows_.values()} | offered_picks) - ruled_ids,
                given_names, active) if not bound else []
            for memory_id in unnamed:
                del targets[memory_id]
                requested.discard(memory_id)
            for rows_ in asked.values():
                for i in [i for i, row in rows_.items() if row.memory_id in unnamed]:
                    del rows_[i]
        # A memory naming the asked value as one it replaced or ended is nominated whatever the
        # pick decided, and taken once the forget judge confirms it (as the prepare does,
        # ``_prepare_complete``).
        nominated: dict[str, tuple[int, int, _Candidate]] = {}
        if replacing:
            subjects = self._naming_subjects(scope, targets)
            about = self._subjects(scope, [row.memory_id for _, candidates, *_ in picks
                                           for row in candidates])
            for index, (statement, candidates, *_) in enumerate(picks):
                for i, row in enumerate(candidates):
                    if row.memory_id not in targets and about.get(row.memory_id) in subjects \
                            and exclusion(statement, row.statement) is None and names_replaced(
                                row.statement, statement, unsure=False):
                        nominated.setdefault(row.memory_id, (index, i, row))
        # An old value no memory states goes by its own clauses, as the prepare takes them.
        restating_spans: list[QuoteSpanV1] = list(old_spans)
        effect_wordings: list[ForgetRewordV1] = []
        # Which requests took each sentence, and what the picks read and left.
        takers: dict[tuple[str, int, int], set[int]] = {}
        left: list[_Judged] = []
        taken_judged: list[_Judged] = []
        reviewed: dict[int, tuple[QuoteSpanV1, ...]] = {}
        record_ids: set[str] = set()
        more_ids: set[str] = set()
        unchecked_requests: dict[int, int] = {}
        unseen: dict[int, tuple[QuoteSpanV1, ...]] = {}
        if plain(complete) and plain(statements):
            # Requests read alike are picked together; a confirmed one alone, against its own
            # words.
            keys: set[tuple[int | None, int, bool]] = {
                (covered.get(position), position if position in confirmed else -1,
                 position in ran) for position in range(len(statements))}
            for after, alone, done in sorted(keys, key=lambda key: (
                    -1 if key[0] is None else key[0], key[1], key[2])):
                group = [position for position in range(len(statements))
                         if (covered.get(position), position if position in confirmed else -1,
                             position in ran) == (after, alone, done)
                         and position not in blocked]
                if not group:
                    continue
                since = confirmed.get(alone)
                asked_now = [statements[position] for position in group]
                changed = None if after is None else {
                    row.memory_id for row in self._memories(scope, after=after)}
                for row in self._request_records(scope, asked_now):
                    if (changed is None or row.memory_id in changed) and (
                            not done or row.memory_id in fresh):
                        targets.setdefault(row.memory_id, row)
                        requested.add(row.memory_id)
                        record_ids.add(row.memory_id)
                        serves.setdefault(row.memory_id, set()).update(group)
                (
                    more, found_spans, more_calls, judged_now, _, unchecked,
                ) = self._complete_picks(
                    scope, asked_now, targets,
                    participants.union(row.memory_id for row in summaries), sender,
                    phrases=[phrases[position] for position in group] if phrases else [],
                    veto=exclusion, after=after, told_after=since, memory_picks=not done,
                    dependent=dependent,
                    partial=partial_rows if any(said[i] not in whole_asks for i in group) else None,
                    own=(request_id, request_parts or ()))
                if unchecked:
                    unchecked_requests.update(dict.fromkeys(group, len(unchecked)))
                    unseen.update(dict.fromkeys(group, tuple(unchecked)))
                calls += more_calls
                # The same sentence cannot get a second whole vote by returning
                # as a semantic neighbour. Keep the original group boundaries.
                reviewed.update(dict.fromkeys(group, tuple(e.span for e in judged_now)))
                found_spans, judged_now, kept_effects, used = self._chat_effect_wordings(
                    scope, asked_now[0], picks[group[0]][1], found_spans, judged_now,
                    retained, old_spans,
                    eligible=replacing and plain(single) and not (targets or more or done))
                calls += used
                effect_wordings.extend(kept_effects)
                held = [quote for row in successors for quote in row.quotes]
                if any(lived_value(statement) is not None for statement in asked_now):
                    held.extend(self._home_quotes(scope))
                if held:
                    # A sentence supporting the successor cannot go with its predecessor.
                    homes = {_key(entry.span) for entry in judged_now
                             if entry.target and _overlaps(entry.span, held)}
                    found_spans = [span for span in found_spans if _key(span) not in homes]
                    judged_now = [replace(entry, target=False) if _key(entry.span) in homes
                                  else entry for entry in judged_now]
                restating_spans += found_spans
                forgotten = self._target_texts(
                    {**targets, **{row.memory_id: row for row in more}}) if replacing else []
                for topic in sorted(topics.intersection(group)):
                    evidence.setdefault(topic, []).extend(
                        sentence_classifications(judged_now, current, group.index(topic)))
                    name(topic, topic_rows((), judged_now, current, known=[
                        row for key, row in named.items() if topic in serves[key]]))
                for entry in judged_now:
                    parts = ([] if not replacing or entry.target or entry.excluded is not None
                             else _naming_clauses(entry.span, entry.text, asked_now,
                                                  forgotten=forgotten))
                    if parts:
                        # The clauses of a sentence naming the asked value as replaced still
                        # tell it (as the prepare reads them, ``_naming_clauses``).
                        restating_spans += parts
                        entry = replace(entry, target=True)
                    if entry.target:
                        took = {group[index] for index in entry.asked}
                        takers.setdefault(_key(entry.span), set()).update(took)
                        taken_judged.append(entry)
                    else:
                        left.append(entry)
                for row in more:
                    targets.setdefault(row.memory_id, row)
                    requested.add(row.memory_id)
                    more_ids.add(row.memory_id)
                    serves.setdefault(row.memory_id, set()).update(group)
        # A past memory naming the asked value is no candidate; it is nominated all the same.
        named_rows = (self._naming(scope, active, targets,
                                   self._naming_subjects(scope, targets))
                      if replacing and plain(active) else [])
        naming = self._naming_sentences(scope, active, forgotten=self._target_texts(
            targets)) if replacing and plain(active) else []
        allowed = set[str]()
        if replacing and plain(active):
            trial = {**targets, **{row.memory_id: row for *_, row in nominated.values()},
                     **{row.memory_id: row for row in named_rows}}
            planned_spans = list({_key(span): span for span in (
                *restating_spans, *naming)}.values())[:MAX_RESTATING_SPANS]
            bundles = {*nominated, *(row.memory_id for row in named_rows)}
            ruled = self._ruled(scope, targets, planned_spans, set(), active)
            # Without the judge's answer, or with a contested one, the in-chat forget refuses
            # as its pick does (``provider_unavailable``): it never reports a forget that
            # left a nomination unread.
            assert lead is not None
            verdict = self._confirmed(scope, active, [
                nominee for nominee in (*bundles, *self._nominations(
                    scope, trial, planned_spans,
                    None if trial or not (phrases and planned_spans) else self._seed(
                        scope, statements[lead], planned_spans, phrases[lead]),
                    bundled=bundles, words=active)) if nominee not in ruled], sender)
            if verdict is None:
                raise QuoteMemError("provider_unavailable",
                                    "The forget judge could not settle what the forget takes")
            allowed, judge_calls = verdict
            calls += judge_calls
            if (restricted or attribute_asks & set(said)) and (
                    additional := allowed - targets.keys()):
                limited_rows.update((r.memory_id, r) for r in self._rows(scope, sorted(additional)))
        for memory_id, (index, i, row) in nominated.items():
            if memory_id in allowed:
                targets.setdefault(memory_id, row)
                requested.add(memory_id)
                asked.setdefault(index, {})[i] = row
                serves.setdefault(memory_id, set()).add(index)
        named_rows = [row for row in named_rows if row.memory_id in allowed]
        targets.update((row.memory_id, row) for row in named_rows)
        for row in named_rows:
            serves.setdefault(row.memory_id, set()).update(unsettled)
        restating, restating_calls = self._restating(
            [row.statement for row in targets.values()],
            [row for row in summaries if row.memory_id not in withdrawn], sender)
        withdrawn |= restating
        calls += restating_calls
        # A memory target bundling the request's fact with an unrelated one is tombstoned by
        # the request's words.
        seeds: dict[str, ForgetSeedV1] = {}
        if plain(complete) and phrases:
            seeds, bundle_calls = self._chat_seeds(statements, phrases, asked, sender)
            calls += bundle_calls
        if covered:
            # A memory the forget of a handled request requoted or reworded since that forget
            # read the scope is what it decided to keep: the same
            # request read again does not take it.
            for memory_id in self._revised_since(scope, list(targets), min(covered.values())):
                targets.pop(memory_id)
                requested.discard(memory_id)
        restated_all = list({
            (span.evidence_id, span.byte_start, span.byte_end): span
            for span in restating_spans}.values())
        carry: list[QuoteSpanV1] = restated_all[:MAX_RESTATING_SPANS]
        if len(restated_all) > MAX_RESTATING_SPANS:
            # What no list has room for is not withheld: the reply counts it as not done.
            for position in unsettled:
                unchecked_requests[position] = unchecked_requests.get(position, 0) + (
                    len(restated_all) - MAX_RESTATING_SPANS)
        requested.update(row.memory_id for row in named_rows)
        if named_rows and phrases and lead is not None:
            # Tombstoned by the request's words, as a bundle is.
            for row in named_rows:
                seeds.setdefault(row.memory_id, self._seed(
                    scope, statements[lead], [], phrases[lead]))
        if successors:
            for row in successors:
                targets.pop(row.memory_id, None)
                requested.discard(row.memory_id)
            protected = [quote for row in successors for quote in row.quotes]
            carry = [span for span in carry if not _overlaps(span, protected)]
        if replacing and plain(active):
            carry = list({_key(span): span for span in (*carry, *naming)}.values())[
                :MAX_RESTATING_SPANS]
            # An old value's own clause of the sentence telling the change goes with it.
            carry = list({_key(span): span for span in (*carry, *self._given_up_clauses(
                scope, active, targets, carry))}.values())[:MAX_RESTATING_SPANS]
        if plain(complete) and plain(statements) and (targets or carry):
            # The assistant's echoes of what is forgotten state it too; of
            # requests the forget by statement ran for, only those told since it read.
            carry = list({_key(span): span for span in (*carry, *(
                span for span in self._echoes(
                    scope, [*(span for row in targets.values() for span in row.quotes), *carry],
                    self._echoed(scope, statements, targets,
                                 {*seeds, *(row.memory_id for row in named_rows)}),
                    sources=(row for key, row in targets.items() if key not in seeds))
                if plain(active) or span.evidence_id in told_since
            ))}.values())[:MAX_RESTATING_SPANS]
        if plain(complete) and carry and (plain(active) or not plain(statements)):
            # A memory this forget leaves unreadable is taken whole when a later memory that
            # replaced it still names its value (``_promoted``).
            requested.update(self._promoted(scope, targets, carry, None if targets or not (
                lead is not None and phrases) else self._seed(
                    scope, statements[lead], carry, phrases[lead]), about=active,
                                            bundled=set(seeds), allowed=allowed))
        before_rows: list[_Candidate] = self._memories(scope, past=True) if plain(complete) else []
        before = {row.memory_id for row in before_rows}
        created: set[str] = (self._created_by(scope, cast(str, request_id)) & before
               if plain(complete) and plain(request_id) is not None else set[str]())
        # The names a request's targets give, but a bundle's (tombstoned by the request's
        # words): no memory may show them after the forget (`_leftovers`' fourth kind).
        # A judge's pick naming another entity than the request's stays, and so
        # does a later pick the request does not ask for (`_unnamed_picks`).
        # A request taking only what an Add held apart by the spelling it writes keeps the naming
        # memory of the one it was held apart from, as the prepare does.
        spelled_only = frozenset((entity, "") for entity in whole | due)
        unasked: set[str] = set()
        if bound:
            for position, (_, given, _, _) in bound.items():
                owned = {memory_id: row for memory_id, row in targets.items()
                         if position in serves.get(memory_id, ())}
                for memory_id in {
                    *self._other_namers(scope, owned, given),
                    *self._unnamed_picks(scope, owned, set(owned) - record_ids - ruled_ids,
                                         given, [statements[position]]),
                }:
                    serves[memory_id].discard(position)
                    if not serves[memory_id]:
                        unasked.add(memory_id)
                    if position in asked:
                        asked[position] = {i: row for i, row in asked[position].items()
                                           if row.memory_id != memory_id}
        else:
            # Two the request points at alike are told apart by the votes or by the person.
            unasked.update(memory_id for memory_id in self._other_namers(
                scope, targets, given_names | spelled_only) if memory_id not in whose_ids)
            unasked.update(self._unnamed_picks(scope, targets, more_ids - record_ids - ruled_ids,
                                               given_names, active))
        for memory_id in unasked:
            del targets[memory_id]
            requested.discard(memory_id)
        # A request asking a name: a target tying a name to someone by a role gives it too.
        asks = any(asks_name(statement) for statement in active)
        nick = any(nickname_request(statement) for statement in active) and not bound
        legacy_asks = plain(asks) and not bound
        if plain(complete) and legacy_asks and not nick and not given_names:
            # The name of a place or organisation of someone's, as the prepare reads it.
            given_names = self._kind_names(scope, active, list(targets))
        namers: list[str] = [memory_id for memory_id in targets if memory_id not in seeds
                             and not serves.get(memory_id, set()) & bound.keys()]
        found_names = self._names(scope, namers, ties=legacy_asks, aliases=nick,
                                  every=legacy_asks and not nick, person=person)
        if plain(complete) and plain(active) and not legacy_asks and not nick:
            found_names = self._unshared_names(
                scope, targets.keys(), found_names, whole_people | {e for e, _ in given_names})
        every_name = given_names | found_names
        names: frozenset[tuple[str, str]] = self._forgotten_names(
            scope, given_names, found_names, uncertain=uncertain, within=within
        ) if plain(complete) and plain(active) else frozenset[tuple[str, str]]()
        name_ties = self._tie_words(scope, namers) if names else {}
        if names and targets:
            # Every other sentence showing a name the forget takes loses that name alone
            # (`_name_token_spans`), withheld with the first forgotten memory.
            # Past the bound of one forget, withhold the name's spans over several writes.
            carry = list({_key(span): span for span in (*carry, *self._name_token_spans(
                scope, namers, names, self._sessions(scope, targets.values(), session_id),
                within))}.values())
        named_people = frozenset[str]() if nick or uncertain or not legacy_asks else frozenset(
            entity for entity, _ in given_names)
        people = self._person_records(scope) if whole_people | named_people else {}
        carry, told_sentences = self._chat_person_spans(
            scope, active, targets, carry, people, whole_people, named_people,
            complete=complete, asks=asks, nick=nick, unbound=not (given_names or nick or uncertain),
            whole_asks=whole_asks)
        picked = set(targets)
        if plain(complete) and plain(active):
            # Where the user lived takes no current home, and no request takes the new value
            # it told (`_kept_homes`, `_states_new`).
            spared_homes = self._kept_homes(
                scope, targets, active, [said[position] for position in range(len(statements))
                                         if position not in ran]) | self._current_values(
                scope, active, targets, {row.memory_id for row in old_rows})
            targets = {memory_id: row for memory_id, row in targets.items()
                       if memory_id not in spared_homes and row not in successors}
        if plain(complete) and plain(request_id) is not None and plain(statements):
            # A clear replacement said with a request is no target of it, nor of the relearn
            # check of its Add (`_replacements`).
            spared = self._replacements(scope, cast(str, request_id))
            targets = {memory_id: row for memory_id, row in targets.items()
                       if memory_id not in spared}
            # No path of the request's turn takes a memory stating the new value its sentence
            # told ("The user's phone number is 555-9876." of "Forget my old number, my new
            # number is 555-9876.", stored before it), whatever the judge picked (`_states_new`).
            sentences = self._request_said(scope, cast(str, request_id), statements)
            targets = {memory_id: row for memory_id, row in targets.items()
                       if not any(_states_new(row.statement, words) for words in sentences)}
        if plain(complete) and plain(active) and targets and not plain(asks):
            # What an ``agent`` Add held apart from someone this forget takes as a whole goes
            # with them, as the prepare takes it (`_held_with`); a name request takes none.
            for row in self._held_with(scope, list(targets)):
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
        # A target about someone else too is reworded without the one asked
        # (`_coordinated_wordings`) or hidden, never taken (`_shared`).
        beside = self._shared(scope, list(targets), person) if replacing else {}
        if (replacing and plain(active) and (targets or carry) and phrases and lead is not None
                and not any(asked is not None and asked.aspect != "age" for asked in map(
                    detail_request, active))):
            # What still tells a fact a requested target forgets goes too, whole and tombstoned
            # by the request's words, as the prepare takes it when it cannot reword it
            # (`_residuals`); a memory the rules above kept stays as they decided. An age may
            # be told in words no rule reads ("her third birthday party"), so an age request
            # reads them too.
            asked_rows = [row for memory_id, row in targets.items()
                          if memory_id in requested and memory_id not in seeds
                          and memory_id not in beside]
            found_left = self._residuals(
                scope, self._forgotten_facts(asked_rows, taken_judged),
                skip={*picked, *targets, *participants, *(
                    self._namesake_plans(scope, set(targets)) if plain(asks) else ())},
                taken=set(targets), judged=left, sender=sender,
                ruled={row.statement for row in asked_rows})
            if found_left is None:
                raise QuoteMemError("provider_unavailable",
                                    "The forget judge could not settle what still tells the fact")
            left_rows, left_spans, left_calls, _ = found_left
            calls += left_calls
            told_only.update(row.memory_id for row in left_rows
                             if row.memory_id not in requested)
            for row in left_rows:
                if row.memory_id in unrelated_heads:
                    limited_rows[row.memory_id] = row
                targets.setdefault(row.memory_id, row)
                requested.add(row.memory_id)
                serves.setdefault(row.memory_id, set()).update(unsettled)
                seeds.setdefault(row.memory_id, self._seed(scope, statements[lead], [],
                                                           phrases[lead]))
            # Each goes with all its quotes, as the prepare withholds them (`_whole_quotes`).
            carry = list({_key(span): span for span in (*carry, *left_spans, *(
                span for row in left_rows for span in row.quotes))}.values())
        bundled_ids = set(seeds)
        reworded: list[ForgetRewordV1] = list(effect_wordings)
        wording_calls = 0
        # Each bound name's own names and limits join those the rules found.
        all_names, limits = set(names), dict(within)
        for position, (_, given, limited, written) in bound.items():
            own = {memory_id for memory_id in requested
                   if serves.get(memory_id) == {position}}
            namers = [memory_id for memory_id in targets if memory_id in own
                      and memory_id not in seeds]
            aliases = nickname_request(statements[position])
            if written:
                scoped_names, name_spans = given, written
            else:
                found = self._names(scope, namers, ties=True, aliases=aliases, every=not aliases)
                scoped_names = self._forgotten_names(
                    scope, given, self._unshared_names(
                        scope, targets.keys(), found, whole_people | {e for e, _ in given}),
                    uncertain=False, within=limited)
                name_spans = self._name_token_spans(
                    scope, namers, scoped_names,
                    self._sessions(scope, [targets[memory_id] for memory_id in namers],
                                   session_id), limited)
            all_names |= scoped_names
            every_name |= scoped_names
            name_ties.update(self._tie_words(scope, namers))
            for entity, places in limited.items():
                limits[entity] = limits.get(entity, frozenset()) | places
            known_spans = {_key(span) for span in carry}
            carry = list({_key(span): span for span in (*carry, *name_spans)}.values())
            wordings, left_ids, carry, used = self._name_wordings(
                scope, statements[position], phrases[position], targets, carry, sender,
                requested=own, bundled=bundled_ids, given=given, names=scoped_names,
                uncertain=False, within=limited, nick=aliases, allowed=allowed,
                other_targets=(set(targets) - own) | {row.memory_id for row in reworded},
                written=written)
            reworded += wordings
            wording_calls += used
            for memory_id in targets.keys() - set(left_ids):
                del targets[memory_id]
            for span in (*name_spans, *(span for span in carry if _key(span) not in known_spans)):
                takers.setdefault(_key(span), set()).add(position)
        names, within = frozenset(all_names), limits
        holders = [row.memory_id for row in self._name_readers(
            scope, names, ties=name_ties, within=within)[0]] if names and targets else []
        # Use the same cut as the statement route when one side of a
        # correction is explicitly kept. The full request remains in the receipt.
        cut = _chat_cut(active, said, lead, originals, contrast_ids, asks, targets) if (
            replacing and len(active) == 1) else None
        if cut and phrases and lead is not None and targets:
            reworded, left_ids, carry, used = self._name_wordings(
                scope, cut, phrases[lead], targets, carry, sender, requested=requested,
                bundled=bundled_ids, given=given_names, names=names, uncertain=uncertain,
                within=within, nick=nick, allowed=allowed, ties=bool(asks))
            wording_calls += used
            targets = {memory_id: targets[memory_id] for memory_id in left_ids}
        elif replacing and len(active) == 1 and (names and holders or beside) and targets:
            reworded = self._coordinated_wordings(
                scope, active[0], names, [*holders, *beside],
                sorted(set(targets) - set(beside)), carry[:MAX_RESTATING_SPANS],
                bundled=bundled_ids, allowed=allowed, beside=beside)
        to_forget, carry, hidden = self._spare_shared(targets, carry, beside, reworded)
        # No check of a plan the core decides asks for itself: its doubt goes to the core.
        proposes = self._gate_proposes(core_records, said, active, complete)
        if (plain(single) and replacing and not ran and not plain(asks) and not proposes and any(
                _joint_pair(targets[key].statement) for key in hidden)):
            if request_parts is None:
                request_parts = self._request_parts(scope, session_id, request_id)
            choice = ChatForgetRequest(said[0], WHICH_ONE, 0, 0, 0, False)
            merged, taken = self._record_add(
                scope, request_id, reported([choice]), 0, request_parts)
            return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0,
                                     calls=calls + wording_calls, requests=tuple(merged),
                                     taken=taken)
        if retained and to_forget:
            admitted, used = self._admitted_past_wordings(
                scope, retained, to_forget, carry[:MAX_RESTATING_SPANS],
                bundled=bundled_ids, words=active, allowed=allowed)
            wording_calls += used
            reworded.extend(admitted)
            for wording in admitted:
                to_forget.pop(wording.memory_id, None)
        # What the sentences of a person asked as a whole say besides, as the prepare plans it.
        told_rest, _ = self._told_rest(told_sentences, to_forget.keys())
        # A sentence about them may be voted to stay, and their name in it goes all the same.
        inside = [span for span in carry if _within(span, told_rest)]
        carry = [*(span for span in carry if not _within(span, told_rest)), *told_rest]
        if successors:
            protected = [quote for row in successors for quote in row.quotes]
            carry = [span for span in carry if not _overlaps(span, protected)]
            for row in successors:
                to_forget.pop(row.memory_id, None)
        projected, used = self._add_wordings(
            scope, session_id, request_id if plain(active) else None, to_forget.keys(),
            {w.memory_id: w for w in reworded}, request_parts)
        wording_calls += used
        if projected:
            remaining = [mid for mid in to_forget if mid not in projected]
            outside = self._outside_kept(carry, projected)
            admitted = self._owner.admit_rewordings(
                scope, remaining, restating=outside, bundled=bundled_ids, words=active,
                seed=self._seed(scope, statements[0], outside, None)
                if outside and not remaining and plain(statements) else None,
                allowed=allowed, rewordings=[*(w for w in reworded if w.memory_id not in projected),
                                              *projected.values()])
            if projected.keys() <= {w.memory_id for w in admitted}:
                reworded = admitted
                carry = outside
                for mid in projected:
                    to_forget.pop(mid, None)
        spared = _spare_limited(to_forget, limited_rows, carry) if plain(complete) else set[str]()
        # Bind the same scoped cut as a prepared request, before freezing
        # the ids and the protected parts for admission and the final check.
        declined: set[str] = set()
        conflicts: list[list[str]] = []
        undivided: dict[str, list[str]] = {}
        focus = None
        if (plain(single) and replacing and plain(active) and len(to_forget) == 1 and request_parts
                and not any((ran, asks, cut, nick, whole, due))):
            # An unsplit chat request is already the full sentence. Only a
            # parsed fragment needs the original words restored for the vote.
            original = originals.get(said[0], said[0])
            if not (said[0] in whole_asks and self._selects(windows.get(said[0]))) and (
                    not carry or self._quote_texts(carry) == [original]):
                focus = (statements[0], original, said[0] in attribute_asks)
        list_request = None
        if plain(single) and replacing and len(to_forget) > 1 and partial_rows and not reworded:
            original = originals.get(said[0], said[0])
            listing = listed_values(original)
            if listing and listing.inclusive and ask_clause(original) == original:
                list_request = original
        chat_parts, chat_used = self.selected_parts(
            scope, {row.memory_id: row.revision_id for row in to_forget.values()}
            if plain(statements) and not reworded else {}, request=list_request, declined=declined,
            focus=focus,
            conflicts=conflicts, part_context=part_context, undivided=undivided,
            message=whole_turns[0] if plain(single) else None)
        wording_calls += chat_used
        selection = self._check_chat_cut(
            scope, session_id, request_id, request_parts, said, statements, active, originals,
            windows, attribute_asks, restricted, part_context, list_request,
            targets, to_forget, carry, cut, reworded, chat_parts, limited_rows, partial_rows,
            enumerated, [*people_rows, *old_rows], before_rows, contrast_ids, taken_judged,
            serves, declined, conflicts, undivided, bool(due),
            replacing and not ran, reported, calls + wording_calls,
            proposes=proposes)
        if isinstance(selection, ChatForgetOutcome):
            return selection
        _, carry, cut, reworded, calls, answered, _ = selection
        # A memory no request asked for, which only names the old value as replaced, stays. It
        # says its current value, and each clause of its sentence telling the old one goes.
        told_ids = {*spared, *(told_only & to_forget.keys())} - {w.memory_id for w in reworded}
        beside, beside_cuts, used = self._beside_wordings(
            scope, [row for key, row in to_forget.items() if key not in told_ids],
            [to_forget[mid] if mid in to_forget else limited_rows[mid]
             for mid in sorted(told_ids)])
        calls += used
        if beside:
            kept_parts = [span for w in beside for group in w.support for span in group]
            for wording in beside:
                to_forget.pop(wording.memory_id, None)
            reworded = [*reworded, *beside]
            carry = [span for span in carry if not _overlaps(span, kept_parts)]
            carry += [span for span in beside_cuts if not _within(span, carry)]
        commands: list[tuple[int, QuoteSpanV1]] = []
        if plain(complete) and plain(request_id) and request_parts and plain(active) and (
                to_forget or reworded or carry):
            selected = {index for mid in (*to_forget, *(w.memory_id for w in reworded))
                        for index in serves.get(mid, ())}
            selected.update(index for span in carry for index in takers.get(_key(span), ()))
            if plain(single):
                selected.add(0)
            commands = self._request_sources(
                scope, session_id, cast(str, request_id), request_parts, asked_words,
                {said[i]: i for i in selected if i in unsettled})
            for _, span in commands:
                if not _within(span, carry):
                    carry.append(span)
        namesakes = [self.people_apart(scope, statement, whole=words in whole_asks)
                if plain(complete)
                     else () for statement, words in zip(statements, said, strict=True)]
        if (self._core is not None and core_records and plain(complete)
                and (plain(active) or any(namesakes))
                and all(words in core_records for words in said)):
            # A memory that only gives the name of what goes is read with it, as a prepare
            # does, unless something that stays tells of whom or what it names.
            going = {*to_forget, *holders, *(wording.memory_id for wording in reworded)}
            memories = self._memories(scope) if to_forget else []
            residue = self._bare_residue(
                scope, memories, going, [*to_forget], carry,
                [cut or statement for statement in statements])
            if residue:
                heads = self._heads(
                    scope, [row.memory_id for row in memories if row.memory_id not in going])
                known = {USER} | _told(head for head in heads.values() if not naming_only(head))
                residue = [row for row in residue
                           if heads[row.memory_id].entity_id not in known | participants]
            return self._settle_chat(
                scope, authorize, session_id, request_id, said, core_records, answer_turn,
                to_forget, reworded, [*carry, *(span for span in inside if span not in carry)],
                requested, [*holders, *(row.memory_id for row in residue)], serves, takers,
                bool(asks),
                created, calls, request_parts or (), reported, answered,
                [cut or statement for statement in statements], tags, seeds, namesakes,
                all_of.keys(),
                unchecked_requests, unseen,
                {_key(entry.span) for entry in taken_judged}, {_key(span) for _, span in commands},
                {words for statement, words in zip(statements, said, strict=True)
                 if words in name_asks or asks_name(statement)},
                tuple(named), [doubted.get(i, set[str]()) for i in range(len(said))],
                [itself.get(i, set[str]()) for i in range(len(said))], evidence,
                {i for i, text in enumerate(said) if text in windows and windows[text].split},
                [(None if window is None else window.kind,
                  words in whole_asks and self._selects(window),
                  window is not None and window.separate,
                  window is not None and window.mostly_whole)
                 for words, window in ((words, windows.get(words)) for words in said)],
                covered, dict(zip(map(probe, statements), phrases, strict=False)), reviewed)
        # The planner has no authority of its own. A prior confirmation can be
        # reported, but this Add cannot claim a new removal without a core decision.
        requests: list[ChatForgetRequest] = []
        for position, words in enumerate(said):
            entry = self._entry(scope, key=handled[position]) if plain(complete) else None
            if entry is not None and entry.statement == "forgotten":
                requests.append(ChatForgetRequest(
                    words, "forgotten", entry.forgotten, entry.withheld, 0, True))
            else:
                status: ChatStatus = NOTHING_MATCHED
                if ambiguous:
                    status = WHICH_ONE
                elif entry is not None and entry.statement == "prepared":
                    status = "pending"
                elif plain(active) or any(namesakes):
                    status = INCOMPLETE
                requests.append(ChatForgetRequest(words, status, 0, 0, 0, False))
        merged, taken = self._record_add(
            scope, request_id, reported(requests), len(back.memory_ids), request_parts or ())
        return ChatForgetOutcome(
            forgotten=len(back.memory_ids), changed=0, marked=0, withdrawn=0,
            calls=calls, withheld=len(back.withheld), requests=tuple(merged), taken=taken)

    def _gate_proposes(
        self, core_records: Mapping[str, str] | None,
        said: Sequence[str], active: Sequence[str], complete: bool,
    ) -> bool:
        """Whether the chat gate hands its finding to the forget core instead of asking.

        With a core and a record for every request: what the gate would stop is a proposal,
        and the votes decide. A person is shown the core's list, which offers the detail they
        named; the gate could only ask them to write it out. Nobody there, nobody is asked.
        """
        return bool(
            self._core is not None and core_records and complete and active
            and all(words in core_records for words in said))

    def _settle_chat(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], session_id: str,
        request_id: str | None, said: Sequence[str], records: Mapping[str, str],
        answer_turn: str | None,
        to_forget: Mapping[str, _Candidate], reworded: Sequence[ForgetRewordV1],
        carry: Sequence[QuoteSpanV1], requested: Set[str], also: Sequence[str],
        serves: Mapping[str, set[int]], takers: Mapping[tuple[str, int, int], set[int]],
        naming: bool,
        own: Set[str], calls: int, parts: Sequence[ForgetAddPartV1],
        reported: Callable[[Sequence[ChatForgetRequest]], list[ChatForgetRequest]],
        answered: ForgetDetailV1 | None, seeds: Sequence[str],
        tags: Sequence[tuple[ContentBindingDigest, ...]],
        bundles: Mapping[str, ForgetSeedV1], people: Sequence[tuple[str, ...]],
        all_of: Set[str], unread: Mapping[int, int],
        unseen: Mapping[int, tuple[QuoteSpanV1, ...]],
        judged: Set[tuple[str, int, int]], commands: Set[tuple[str, int, int]],
        names_asked: Set[str],
        named: Sequence[str], doubted: Sequence[Set[str]],
        itself: Sequence[Set[str]], evidence: Mapping[int, Sequence[Classification]],
        split: Set[int],
        kinds: Sequence[tuple[ReadKind | None, bool, bool, bool]],
        covered: Mapping[int, int], known: Mapping[str, _Phrase],
        reviewed: Mapping[int, Sequence[QuoteSpanV1]],
    ) -> ChatForgetOutcome:
        """Hand an Add's chat plan to the core, one proposal per request, and report.

        The plan is a proposal and may be wrong in every part. Its targets, the memories its
        rules and its cascade would have taken with them (``also``) and the memories its
        rewordings name are candidates; its rewordings are offers; the sentences its pick
        called the asked fact (``judged``) are nominations. Every other span it found by a
        rule of its own, a name wherever it is said or the clause that tells an old value, is
        voted where it stands (``Proposal.words``): no pick is asked about a bare fragment.
        The requests' own words (``commands``) are no candidates, as the record takes them.
        The rows one vote of any reader named (``named``) are candidates too.
        What "still mentions it" is checked against are the picks of the judge
        (``requested``) and what the votes left in doubt. A memory only a rule of the plan
        reached is no pick: when every vote refused it, it stays on purpose and is not named.
        The core builds the units from the stored rows, takes the votes and carries out only
        what the request's record consents to. Nothing is written here: no forget, no
        withholding, no shadow, no cascade.

        How the owner writes what was consented goes beside the proposal and widens nothing
        (``Carry``): the planner's wording objects, used only where one says exactly the
        consented text; the request's words (``seeds``) as the tombstone of sentences no
        memory quotes and of a memory that also tells another fact (``bundles``); the
        request's names (``tags``).
        """
        core, provider = self._core, self._provider
        if core is None or provider is None:
            raise QuoteMemError("service_unhealthy", "The forget core has no judge")
        if request_id is not None:
            # Also those of a request that found nothing: its own sentence is not what it asks.
            asking = {(part.ordinal, request.start): "" for part in parts
                      for request in part.requests}
            commands = {*commands, *(_key(span) for _, span in self._request_sources(
                scope, session_id, request_id, parts, asking, {"": 0}))}
        everyone = set(range(len(said)))
        # An overview is withdrawn after the write (``forget_rescan``), never voted on.
        overviews = {row.memory_id for row in self._overviews(scope)}
        rows = self._candidate_rows.heads(scope, [memory_id for memory_id in dict.fromkeys(
            (*to_forget, *(wording.memory_id for wording in reworded), *requested, *also, *named))
            if memory_id not in overviews])
        bind = self._writer.bind_content
        send = provider_sender(provider, self._judge_binding(), bind, once=True)
        # An earlier message that asked the same was picked for no request by name: each may
        # mean it, and the votes say which does. This Add's own requests are never offered.
        unnamed = [span for span in carry if takers.get(_key(span)) == set()]
        own_parts: set[str] = set()
        if unnamed and request_id is not None:
            with self._writer.write_scope():
                txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                own_parts = {row["object_id"] for row in _evidence_pages(txn, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    session_id=session_id, request_id=request_id))}
        asked_before = {_key(span) for span in unnamed if span.evidence_id not in own_parts}
        limits: dict[str, frozenset[str]] = {}
        outcomes: list[Outcome] = []
        owner = cast("StatementForget", self)
        for position, words in enumerate(said):
            mine = [memory_id for memory_id in rows
                    if position in serves.get(memory_id, everyone)]
            offers = [Offer(wording.memory_id, "reword" if naming else "cut",
                            after=wording.statement,
                            sources=rested_no_more(rows[wording.memory_id], wording.support, carry),
                            group=name_group(rows[wording.memory_id]) if naming else None)
                      for wording in reworded if wording.memory_id in mine]
            found = [span for span in carry
                     if not any(span.evidence_id == evidence_id and start <= span.byte_start
                                 and span.byte_end <= end for evidence_id, start, end in commands)
                     and position in (
                         everyone if _key(span) in asked_before else
                         takers.get(_key(span), everyone))]
            told = tuple(span for span in found if _key(span) in judged)
            listed = self.listed_memories(
                scope, words, seeds[position] if position < len(seeds) else words)
            proposal = Proposal(
                rows=tuple(rows[memory_id] for memory_id in mine), offers=tuple(offers),
                sentences=told, picked=told,
                words=tuple(span for span in found if _key(span) not in judged),
                same_fact=tuple(memory_id for memory_id in mine if memory_id in requested),
                unread=unread.get(position, 0) - len(unseen.get(position, ())),
                unseen=unseen.get(position, ()),
                listed=listed,
                people=people[position], all_of=words in all_of,
                named_people=self.choice_named(scope, words) if people[position] else {},
                refers=seeds[position] if position < len(seeds) and points_back(words)
                and not token_contained(seeds[position], words) else "",
                naming=words in names_asked,
                part=tuple(sorted(doubted[position])),
                classifications=tuple(evidence.get(position, ())), split=position in split,
                itself=tuple(sorted(itself[position] - doubted[position])),
                kind=kinds[position][0], selects=kinds[position][1], keeps=kinds[position][2],
                mostly_whole=kinds[position][3])
            grant = authorize()
            if answer_turn is not None and grant.principal_id not in limits:
                limits[grant.principal_id] = frozenset(protected_reply(
                    self._writer, scope, session_id, answer_turn, grant.principal_id,
                    now=self._clock()))
            after = covered.get(position)
            seen = reviewed.get(position, ())
            turn_core = core.continuing(
                after, lambda scope, targets, after=after, seen=seen: owner.nearby(
                    scope, targets, known=known, after=after, reviewed=seen))
            outcomes.append(turn_core.settle(
                scope, grant, records[words], proposal, send=send, bind=bind,
                at=At(session_id, answer_turn or request_id or records[words],
                      answer_turn is not None,
                      protected=limits.get(grant.principal_id, frozenset())),
                carry=Carry(
                    wordings=tuple(w for w in reworded if w.memory_id in mine),
                    seed=self._seed(scope, seeds[position], found, None)
                    if found and position < len(seeds) else None,
                    bundles={mid: seed for mid, seed in bundles.items()
                             if mid in mine and mid not in listed},
                    requests=tags[position] if position < len(tags) else ())))
        gone = sum(outcome.removed for outcome in outcomes)
        # An ended request repeats its per-request receipt but applies
        # no additional masks to this Add.
        withheld = sum(outcome.withheld for outcome in outcomes if not outcome.replayed_sentences)
        changed = sum(len(outcome.changed.reworded) if outcome.changed is not None else
                      sum(row.after is not None for row in outcome.done) for outcome in outcomes)
        if (gone or changed) and (early := known_early(self._writer)) is not None:
            early.purge(scope.scope_id)
        taken = len(own - {row.memory_id for row in self._memories(scope)}) if gone else 0
        merged, taken = self._record_add(
            scope, request_id, reported([
                self._chat_settled(words, outcome, spans=add_spans(outcome, own, rows, commands))
                for words, outcome in zip(said, outcomes, strict=True)]),
            taken, parts, answered=answered)
        return ChatForgetOutcome(forgotten=gone, changed=0, marked=0, withdrawn=0, calls=calls,
                                 withheld=withheld, affected=changed, requests=tuple(merged),
                                 taken=taken)

    @staticmethod
    def _chat_settled(words: str, outcome: Outcome, *,
                      spans: int | None = None) -> ChatForgetRequest:
        """One request's line of the Add's report, from what the core did for it.

        "forgotten" is the core's own word and never said here by another rule. Rows that
        still tell the fact are named as remains.

        A question the core opened is reported by its status alone. Its lines are shown
        from the record, each under the number the record gives it, the line "nothing"
        included (``ForgetChoices.ask_chat``). A list of labels here would number them by
        their place among the lines that take something, and a person answering "2" could
        then pick another memory than the one they read.
        """
        status: ChatStatus = _SETTLED_STATUS[outcome.state]
        listed = outcome.question is not None
        if listed and not outcome.done:
            status = WHICH_ONE
        if outcome.unread and status != WHICH_ONE or (
                status == NOTHING_MATCHED and outcome.mentions and any(
                    row.reason != VOTE_NOT_ASKED for row in outcome.left)):
            # What may have been asked for and stays is named, also when nothing went.
            status = INCOMPLETE
        if status == "forgotten" and outcome.words_only:
            # "Forgotten" is said of memories. Here none matched and only words are withheld.
            status = NOTHING_MATCHED
        total = outcome.withheld if spans is None else spans
        extra = total if outcome.changed is None or outcome.words_only else min(
            total, sum(not row.memory_id for row in outcome.done))
        return ChatForgetRequest(
            words, status, outcome.removed, extra, 0, False,
            withheld_spans=total if total != extra else None,
            unchecked_evidence=outcome.unread,
            possible_matches=() if outcome.followed is None else outcome.followed.matches,
            remains=tuple(remain_of(row) for row in outcome.mentions))

    def _requoted_names(
        self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], skip: Collection[str], *,
        requote: bool, apply: bool = True,
    ) -> tuple[list[QuoteSpanV1], dict[str, ForgetRewordV1]]:
        """Keep a memory no reader selected when bytes of its quote are asked alone.

        A request that is not for a whole person or a name gives authority over the asked
        bytes only. Where those bytes lie in the quote of a current memory whose statement
        and keywords do not show them, the plan either rests that same statement on the rest
        of its quote, admitted by the Writer, or leaves those bytes alone. It never cuts the
        support and lets the memory go.
        """
        kept = list(spans)
        found: dict[str, ForgetRewordV1] = {}
        if not spans or not apply:
            return kept, found
        for memory_id, head in self._current_heads(scope).items():
            inside = sorted((span for span in spans if _within(span, head.quote_spans)),
                            key=lambda span: span.byte_start)
            if not inside or memory_id in skip:
                continue
            asked = self._quote_texts(inside)
            if any(token_contained(words, shown) for words in asked
                   for shown in (head.statement, *head.keywords)):
                continue
            wording = None
            if requote and len(head.quote_spans) == 1 and not head.sensitivity_classes:
                quote, = head.quote_spans
                pieces: list[QuoteSpanV1] = []
                at = quote.byte_start
                for span in inside:
                    if span.byte_start > at:
                        pieces.append(quote.model_copy(update={
                            "byte_start": at, "byte_end": span.byte_start}))
                    at = max(at, span.byte_end)
                if at < quote.byte_end:
                    pieces.append(quote.model_copy(update={"byte_start": at}))
                pieces = [piece for piece, text in zip(
                    pieces, self._quote_texts(pieces), strict=True) if token_seq(text)]
                if pieces:
                    wording = ForgetRewordV1(
                        memory_id=memory_id, base_digest=head.statement_digest,
                        statement=head.statement, embedding=head.embedding,
                        embedding_space=head.embedding_space, support=(tuple(pieces),),
                        keywords=tuple(head.keywords))
                    if self._owner.admit_rewordings(
                            scope, [], restating=inside,
                            seed=self._seed(scope, asked[0], inside, None),
                            rewordings=[wording]) != [wording]:
                        wording = None
            if wording is None:
                kept = [span for span in kept if span not in inside]
            else:
                found[memory_id] = wording
        return kept, found

    def _chat_person_spans(
        self, scope: ScopeV1, active: Sequence[str], targets: Mapping[str, _Candidate],
        carry: list[QuoteSpanV1], people: Mapping[str, PersonRecord],
        whole_people: Set[str], named_people: Set[str], *, complete: bool,
        asks: bool, nick: bool, unbound: bool, whole_asks: Set[str] = frozenset(),
    ) -> tuple[list[QuoteSpanV1], list[ToldSentence]]:
        """Use the same name and clause boundaries as a statement preview."""
        if complete and asks and unbound:
            carry.extend(self._naming_source(scope, targets.values(), active))
        raw_asked: dict[str, list[QuoteSpanV1]] = {}
        if complete and not (targets or nick):
            for words in active:
                shown = self._unrecorded_spans(scope, words)
                if shown and not (asks or asks_name(words) or words in whole_asks):
                    shown, _ = self._requoted_names(scope, shown, targets, requote=False)
                if shown:
                    raw_asked[words] = shown
        told_sentences = self._told_sentences(scope, people, whole_people)
        for statement in raw_asked:
            if not (asks or asks_name(statement)):
                told_sentences += self._told_sentences(
                    scope, {}, frozenset(), self._unrecorded_name(scope, statement))
        raw_names = [span for spans in raw_asked.values() for span in spans]
        if raw_names and len(active) == 1:
            local = [*raw_names, *(part.span for part in told_sentences)]
            carry = [span for span in carry if not _overlaps(span, local)]
        carry = list({_key(span): span for span in (
            *carry, *self._person_spans(scope, people, whole_people | named_people),
            *raw_names)}.values())
        return carry, told_sentences

    def _chat_bound_name(
        self, scope: ScopeV1, statement: str,
    ) -> tuple[list[_Candidate], frozenset[tuple[str, str]], Within, list[QuoteSpanV1]]:
        """Resolve one name request and read any exact ranges from its as-written link."""
        rows, names, uncertain, within = self._referent_namers(scope, [statement])
        if uncertain:
            return [], frozenset(), {}, []
        resolved = rows, names, within, list[QuoteSpanV1]()
        request = given_request(statement)
        if (names and (rows or within)) or request is None or request.given is None:
            return resolved
        # An owned occurrence can resolve the bearer without a naming memory. Its
        # recorded as-written range still selects the neutral wording for that bearer.
        heads = self._current_heads(scope)
        anchors = {entity for head in heads.values() for entity in head.anchors} - {USER}
        asked = name_norm(without_title(request.given))
        exact = frozenset(
            (entity, written) for entity, (_, written) in self._held_apart(scope, anchors).items()
            if written is not None and name_norm(without_title(written)) == asked
        )
        if len(exact) != 1 or self._rivals(scope, exact):
            return resolved
        ((entity, name),) = exact
        if any(owner != entity or name_norm(without_title(given)) != asked
               for owner, given in names):
            return resolved
        row = self._writer.get_row("entity", entity)
        if row is None or row.get("identity") is None:
            return resolved
        candidates = self._rows(scope, [memory_id for memory_id, head in heads.items()
                                       if entity in head.anchors])
        record = IdentityFieldsV1.model_validate(row["identity"])
        spans = [QuoteSpanV1(evidence_id=span.evidence_id, byte_start=span.byte_start,
                             byte_end=span.byte_end) for span in record.as_written]
        spans = [span for span, text in zip(spans, self._quote_texts(spans), strict=True)
                 if text and name_norm(without_title(text)) == name_norm(without_title(name))
                 and any(_meets(span, candidate.quotes) for candidate in candidates)]
        if not spans:
            return resolved
        return [row for row in candidates if shows(row.statement, name)], exact, {}, spans

    def _chat_written_wordings(
        self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
        written: Sequence[QuoteSpanV1], names: Set[tuple[str, str]], sender: Send,
    ) -> tuple[dict[str, ForgetRewordV1], dict[str, list[QuoteSpanV1]], int]:
        """Render a stored as-written name without borrowing the other bearer's description."""
        ((entity, name),) = names
        heads = self._heads(scope, list(targets))
        current = self._current_statement_keys(scope)
        plans: dict[str, ForgetRewordPlanV1] = {}
        parts: dict[str, list[QuoteSpanV1]] = {}
        for memory_id, row in targets.items():
            head = heads.get(memory_id)
            if (head is None or head.erased or head.sensitivity_classes
                    or entity not in head.anchors or naming_only(head)):
                continue
            spans = [span for span in written if _meets(span, row.quotes)]
            if not _rewordable(row, spans):
                continue
            text = said_neutrally(head.statement, [name])
            if text is None or text.casefold() in current:
                continue
            parts[memory_id] = spans
            plans[memory_id] = ForgetRewordPlanV1(
                memory_id=memory_id, base_digest=head.statement_digest, statement=text, tie=NEUTRAL)
            if len(plans) >= MAX_REWORDINGS:
                break
        if not plans:
            return {}, {}, 0
        told = tells(statement, [plan.statement for plan in plans.values()], sender,
                     rounds=_rounds, rewordings=True)
        if told is None:
            return {}, {}, 0
        answers, calls = told
        admitted, _ = self._embedded(scope, {
            memory_id: plan
            for (memory_id, plan), stated in zip(plans.items(), answers, strict=True)
            if stated is False
        })
        return admitted, {memory_id: parts[memory_id] for memory_id in admitted}, calls

    def _revised_since(self, scope: ScopeV1, memory_ids: Sequence[str], after: int) -> set[str]:
        """The memories of ``memory_ids`` a forget revised after commit ``after``: their head is
        a privacy requote written since (a trim on readable parts, or a rewording)."""
        writer = self._writer
        found: set[str] = set()
        with writer.write_scope():
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                head = None if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id) else writer.get_row(
                        "revision", item["current_revision_id"])
                if head is not None and head["op"] == "requote" and head["commit_seq"] > after:
                    found.add(memory_id)
        return found

    def said_phrases(self, scope: ScopeV1, request_id: str) -> tuple[str, ...]:
        """The exact words an Add's requests asked about, by their recorded byte ranges."""
        _, entry = self._add_report_entry(scope, request_id)
        if entry is None:
            return ()
        asked = {part.ordinal: part.requests for part in entry.parts}
        found: list[str] = []
        for row in self._user_messages(scope, request_id=request_id):
            raw, base = row["text"].encode(), int(row["byte_start"])
            found += [raw[start - base:stop - base].decode(errors="replace")
                      for request in asked.get(int(row["ordinal"]), ())
                      for start, stop in request.asked
                      if base <= start < stop <= base + len(raw)]
        return tuple(dict.fromkeys(found))

    def _user_messages(self, scope: ScopeV1, *, request_id: str | None = None,
                       session_id: str | None = None) -> list[Mapping[str, Any]]:
        """The active message parts the person wrote in one Add or one conversation."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id,
                session_id=session_id)) if row["kind"] == _USER_MESSAGE
                and row["role"] == MESSAGE_ROLE_USER and _active_evidence(row)]

    def _withdraw(self, scope: ScopeV1, memory_ids: Set[str]) -> int:
        """Add memories to the scope's withdrawn set (``forget_withdrawn:{s}``); how many new."""
        writer = self._writer
        key = f"forget_withdrawn:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(key)
            current: set[str] = set() if stored is None else set(
                ForgetWithdrawnV1.model_validate(stored["value"]).memory_ids)
            merged = sorted(current | memory_ids)[:MAX_FORGET_WITHDRAWN]
            if len(merged) == len(current):
                return 0
            control = writer.materialize_control(
                key, ForgetWithdrawnV1(memory_ids=merged).model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, self._clock())
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)
        return len(merged) - len(current)


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_person import PersonRecord, ToldSentence
from quotemem.service.forget_statement import (
    _ASKED_WORDS,
    _BEARERS,
    _PARTS,
    _USER_MESSAGE,
    CHAT_FORGET_REASONING_EFFORT,
    CHAT_SEARCH_TOP_K,
    ChatForgetOutcome,
    ChatForgetRequest,
    Within,
    _active_evidence,
    _AskedPerson,
    _by_old_clauses,
    _Candidate,
    _correction_targets,
    _decline_undivided,
    _dependent_identities,
    _evidence_pages,
    _grounded_part_edit,
    _in_context,
    _independent_scope,
    _joint_pair,
    _Judged,
    _keep_wordings,
    _key,
    _listed_request,
    _meets,
    _naming_clauses,
    _old_car,
    _overlaps,
    _part_context,
    _part_scope,
    _people_asked,
    _Phrase,
    _ProjectedCut,
    _protect_scope,
    _rewordable,
    _rounds,
    _sharing,
    _spared,
    _states_new,
    _takes_sentence,
    _tells_scope,
    _told,
    _unavailable,
    _unrelated_heads,
    _user_evidence,
    _value_words,
    _with_names,
    _within,
    _words,
    classifications,
    not_the_fact,
    said_neutrally,
    sentence_classifications,
    the_fact_itself,
    topic_pages,
    topic_rows,
)


def add_spans(
    outcome: Outcome, own: Set[str], rows: Mapping[str, CandidateRow],
    commands: Set[tuple[str, int, int]],
) -> int:
    """A fact introduced and withdrawn in the same turn counts once on Add.

    The physical receipt still counts every mask. Only the new memory's
    citation and the command beside it are already represented by its removal.
    """
    changed = outcome.changed
    if not changed or not commands or not own:
        return outcome.withheld
    requests = {key for key, _, _ in commands}
    citations = {_key(s) for key in changed.taken if key in own and key in rows
                 for s in rows[key].quotes if s.evidence_id in requests}
    if not citations:
        return outcome.withheld
    inline = {key for key, _, _ in citations}
    included = citations | {span for span in commands if span[0] in inline}
    return sentence_count(s for s in changed.withheld if not any(
        key == s.evidence_id and low <= s.byte_start and s.byte_end <= high
        for key, low, high in included))


# What the core's reply state is called in an Add's report of a request.
_SETTLED_STATUS: Final[Mapping[str, ChatStatus]] = {
    "forgotten": "forgotten", "partly": INCOMPLETE, "asked": WHICH_ONE,
    "left": NOTHING_MATCHED, "nothing": NOTHING_MATCHED, "failed": INCOMPLETE,
}


@dataclass(frozen=True, slots=True)
class _Turn:
    """The whole message a request stands in, and the sentence of it that asks."""

    text: str = field(repr=False)
    asking: str = field(repr=False)
    named: bool = False
    """One of several requests of the message, by words of its own: they alone tell it from
    the others, and the message would offer it what the others ask for."""

    @property
    def more(self) -> str | None:
        """The message, when it says more of this request than the sentence that asks."""
        return None if self.named or " ".join(self.text.split()) == self.asking else self.text


@dataclass
class _ChatItems:
    """One Add's source ranges, read before any item can erase them, and ordered receipts."""

    rows: list[ChatForgetRequest] = field(default_factory=lambda: list[ChatForgetRequest]())
    position: int = 0
    parts: list[ForgetAddPartV1] | None = None
    words: dict[tuple[int, int], str] = field(default_factory=dict[tuple[int, int], str])
    originals: dict[str, str] = field(default_factory=dict[str, str])
    turns: dict[str, _Turn] = field(default_factory=dict[str, "_Turn"])
    windows: dict[str, forget_hooks.RequestRange] = field(
        default_factory=dict[str, forget_hooks.RequestRange])
    part_only: dict[str, str | None] = field(default_factory=dict[str, str | None])
    created: set[str] = field(default_factory=set[str])


_INCOMPLETE: Final = "incomplete"
_PLUGIN_TRAILING: Final = re.compile(r"[^\w]+$")
"""What the released plugins (0.3.0, 0.3.1) strip from the end of a request: every mark that
is no letter, digit or underscore, the "++" of "C++" with the full stop."""


def _plugin_reading(statement: str) -> str | None:
    """A request as the released plugins send it when it ends in a symbol: "I write code in C++"
    arrives without its "++"; None when they send it as it is."""
    stripped = _PLUGIN_TRAILING.sub("", statement.strip())
    return stripped if stripped and stripped != statement.strip() else None


def _spare_limited(
    taking: dict[str, _Candidate], limited: Mapping[str, _Candidate],
    carry: list[QuoteSpanV1],
) -> set[str]:
    """Keep a limited neighbour out of a whole plan and return its id for readback.

    The neighbour stays sealed through preview and writing. Shared support
    that cannot survive the remaining plan still blocks that plan.
    """
    blocked = taking.keys() & limited.keys()
    if not blocked or not taking.keys() - blocked:
        return set()
    held: list[QuoteSpanV1] = []
    for mid in blocked:
        held.extend(taking.pop(mid).quotes)
    carry[:] = [span for span in carry if not _overlaps(span, held)]
    return blocked


def _superseded_value(
    request: str, rows: Sequence[_Candidate], corrections: Set[str],
    admitted: Sequence[ForgetRewordV1], judged: Sequence[_Judged],
    earlier: Callable[[_Candidate], _Candidate | None],
) -> _Candidate | None:
    """Exempt only the former value when the preview proves its replacement survives."""
    if len(admitted) != 1:
        return None
    edit, = admitted
    if edit.memory_id not in corrections or not edit.support:
        return None
    changed = next((r for r in rows if r.memory_id == edit.memory_id and not r.other_only), None)
    if changed is None:
        return None
    value = selected_value(request, [changed.statement])
    if value == request:
        return None
    citations = [j.span for j in judged if j.target and j.role == "same_fact"
                 and len(clause_pieces(j.text)) == 1 and token_contained(value, j.text)]
    prior = [r for r in rows if r.memory_id != edit.memory_id and not r.other_only
             and len(r.quotes) == 1 and r.quotes[0] in citations
             and not _overlaps(r.quotes[0], changed.quotes)
             and correction_pair(request, r.statement, changed.statement, edit.statement)]
    if prior:
        return prior[0] if len(prior) == 1 else None
    # A correction may revise the same memory. Only the old revision's
    # sole citation can then be released, never the active head itself.
    previous = earlier(changed)
    if (previous and previous.quotes[0] in citations
            and not _overlaps(previous.quotes[0], changed.quotes)
            and correction_pair(request, previous.statement, changed.statement, edit.statement)):
        return previous
    return None


def _chat_cut(
    active: Sequence[str], said: Sequence[str], lead: int | None, originals: Mapping[str, str],
    contrast_ids: Set[str], asks: bool, targets: Mapping[str, _Candidate],
) -> str | None:
    """Cut only the requested side of a correction, or a name explicitly requested."""
    if lead is None:
        return None
    original = originals.get(said[lead], active[0]) if contrast_ids else active[0]
    cut = selected_value(original, [row.statement for row in targets.values()])
    return cut if asks or cut != original else None


def _tells_current(statement: str, asked: Sequence[str]) -> bool:
    """Whether a statement sets its current value against a replaced one, and the asked words
    do not name the current value alone: taken whole, it would lose what nobody asked for."""
    replaced = [part for part in ended_parts(statement, displaced=True) if part.strip(" .。")]
    if not replaced:
        return False
    named = forgotten_values(statement, asked)
    return not named or any(token_contained(value, part) or token_contained(part, value)
                            for value in named for part in replaced)
