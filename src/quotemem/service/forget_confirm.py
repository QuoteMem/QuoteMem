"""Forget by statement: the confirmation and the check of what is left readable."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import replace
from typing import Any, Final, cast

from quotemem.api.memory_forget import (
    ForgetStatementAffectedV1,
    ForgetStatementOutcomeV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementRequestV1,
)
from quotemem.core.controls import STONE_PURPOSE
from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_left import (
    ASKED_VALUE_PURPOSE,
    FACT_NAME_PURPOSE,
    FACT_VERB_PURPOSE,
    date_or_amount,
    part_shown,
    restates_fact,
    taken_codes,
    user_verb,
    value_candidates,
    value_key,
    value_shown,
)
from quotemem.core.forget_match import (
    asked_by,
    clauses,
    name_forms,
    nickname_request,
    quote_tie_conflict,
    tied_name,
    told_tie,
)
from quotemem.core.forget_receipts import ErasureReceiptResultIndexV1
from quotemem.core.forget_reword import (
    code_forms,
    code_spans,
    forgotten_values,
    is_code,
    left_out,
    named_part,
    replaced_values,
    shows,
)
from quotemem.core.forget_state import INTENT_TTL_MS, ForgetIntentV1, ForgetSeedV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import content_terms, may_request, request_ranges, request_sentences
from quotemem.core.statement import canonical_statement, name_norm
from quotemem.core.vector_score import cosine
from quotemem.forget_kernel import parity
from quotemem.forget_kernel.parity import Reader
from quotemem.ingestion.forget_requests import asked_part, request_reach, requested
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_hooks import HOOKS as HOOKS
from quotemem.service.forget_hooks import (
    VerdictInput,
    facts_of,
    plan_for,
    verdict,
    verdict_wanted,
)
from quotemem.service.forget_sequence import WriterStore, apply_plan, arm_in_turn
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_run import ForgetOutcome, admitted_worker
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    EvidenceRows,
    ForgetTombstoneRows,
    MemoryTableRows,
    RevisionRows,
    ScopedRunRows,
    TombstoneRows,
)
from quotemem.store.memory_commit import readability
from quotemem.store.withheld_bytes import opened_tombstones


class StatementConfirm(StatementForgetBase):
    """The confirmation of a forget by statement and its report."""

    def _held_left(self, scope: ScopeV1,
                   before: Mapping[str, MemorySnapshotV2]) -> list[_Candidate]:
        """The current memories an ``agent`` Add held apart from someone or something a forget
        took as a whole or took the name of (`_held_with`): ``before`` holds the current
        memories' heads before the forget, and every memory about that one, or every memory
        giving them a name, is gone since. A confirmation that leaves one answers
        ``incomplete``, never ``verified``; the in-chat forget takes them after its cascade."""
        heads = self._current_heads(scope)
        people, named = self._people(heads)
        people_before, named_before = self._people(before)
        gone = {entity for entity, ids in people_before.items() if ids and not people.get(entity)}
        gone |= {entity for entity, ids in named_before.items() if ids and not named.get(entity)}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people), gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def memory_swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, intent_key: str, outcome: ForgetOutcome,
    ) -> None:
        """Check, after a complete forget by memory id, what was stored after its prepare read
        the scope against the tombstones it enforces, as an Add's own check judges what it
        stored (`_swept`), and forget what restates one; the forget's receipt is returned
        only after this. Its read point is the commit its prepare kept
        (`remember_memory_plan`), else the time and ``erase_epoch`` its intent was issued at;
        its tombstones are those its run named and those stating a statement its plan kept
        the digest of, each from the forget's admission. A repeated confirmation checks
        again: the finished forget names no tombstone then, so it also takes those the
        forget's run created (`_earlier_stones`), which a plan kept without digests (an
        entry evicted or cut short) still finds.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer; the forget's
                own errors.
        """
        writer = self._writer
        record = self._planned(scope, self._memory_plan(intent_key))
        with writer.write_scope():
            run = writer.get_row("run", outcome.controller_run_id)
            stored = writer.get_control(intent_key)
            at = 0 if run is None else cast(int, run["created_at"])
            times = dict.fromkeys(outcome.tombstone_ids, at)
            if record.stones:
                txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                for row in opened_tombstones(writer, txn.pages(TombstoneRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        after_tombstone_seq=0))):
                    if row["statement"] and writer.bind_content(
                            STONE_PURPOSE, row["statement"]) in record.stones:
                        times[row["object_id"]] = at
        intent = None if stored is None else ForgetIntentV1.model_validate(stored["value"])
        if not outcome.tombstone_ids and intent is not None and intent.memory_id is not None:
            for stone_id, created in self._earlier_stones(
                    scope, [intent.memory_id], epoch=intent.erase_epoch)[0].items():
                times.setdefault(stone_id, created)
        if record.read_seq is not None:
            since = _Since(record.read_seq)
        elif intent is not None:
            since = _Since(None, intent.issued_at, intent.erase_epoch)
        else:
            return
        self._swept(scope, authorize, user_id=user_id, session_id=session_id, since=since,
                    stones=self._stones(scope, times))

    def _request_tags(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                      ) -> tuple[ContentBindingDigest, ...]:
        """The keyed digests a statement confirmation's forgets carry: its plan's, the same
        for every attempt, and, for a complete forget, the request's the plan was prepared for
        (its handled record, `_entry`), which an in-chat forget of that request carries too
        (`chat_forget`): the confirmation joins it as the one operation of the request."""
        plan = self._writer.bind_content("forget-statement-confirmation", {
            "scope": scope.scope_id, "plan": request.plan_binding})
        entry = self._entry(scope, asked=_asked_of(request)) if self._complete() else None
        return (plan,) if entry is None else (plan, self._request_tag(scope, entry.request))

    def _own_intents(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                     ) -> list[tuple[str, ForgetIntentV1]]:
        """The consumed intents of a statement confirmation's own forgets, with their keys:
        its sentences' (``span_intent``) and, prepared at its ``erase_epoch`` or later, those
        run for it (`_request_tags`: its attempts' and an in-chat forget's of its request)
        and those of its targets. A forget another request ran of anything else is not one
        of them."""
        writer = self._writer
        targets = {target.memory_id for target in request.targets}
        tags = set(self._request_tags(scope, request))
        prefix = f"intent:{scope.scope_id}:"
        found: dict[str, ForgetIntentV1] = {}
        with writer.write_scope():
            if request.span_intent is not None and (
                    stored := writer.get_control(request.span_intent)):
                value = ForgetIntentV1.model_validate(stored["value"])
                if value.state == "consumed":
                    found[request.span_intent] = value
            after = prefix
            while True:
                page = writer.indexed_reader().forget_intents(after=after, limit=MAX_PAGE_SIZE)
                for row in page:
                    key = cast(str, row["key"])
                    if not key.startswith(prefix):
                        break
                    # Only the intents it selects are validated: the scope's other forgets
                    # cost a lookup each.
                    raw = cast(dict[str, Any], row["value"])
                    if raw.get("state") != "consumed" or not (
                            raw.get("memory_id") in targets
                            or not tags.isdisjoint(raw.get("requests", ()))):
                        continue
                    value = ForgetIntentV1.model_validate(raw)
                    if value.erase_epoch >= request.erase_epoch and (
                            value.memory_id in targets or not tags.isdisjoint(value.requests)):
                        found[key] = value
                else:
                    if len(page) == MAX_PAGE_SIZE:
                        after = cast(str, page[-1]["key"])
                        continue
                break
        return list(found.items())

    def _earlier_stones(
        self, scope: ScopeV1, targets: Iterable[str], *, epoch: int,
        intents: Sequence[tuple[str, ForgetIntentV1]] = (),
    ) -> tuple[dict[str, int], list[int]]:
        """The tombstones created by the forgets of ``targets`` (memory ids) admitted at
        ``epoch`` or later and by the forgets the consumed ``intents`` admitted, each with its
        forget's admission, and the admissions of those forgets: what an earlier attempt of a
        confirmation forgot. A tombstone such a forget reused is not named by it."""
        writer = self._writer
        times: dict[str, int] = {}
        admitted_at: dict[str, int] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            runs = [run for target in dict.fromkeys(targets)
                    for run in txn.pages(ScopedRunRows(
                        scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                        run_kind="forget", target_id=target))
                    if (admitted := run.get("admitted_erase_epoch")) is not None
                    and admitted >= epoch]
            runs += [run for key, value in intents
                     if (run := admitted_worker(writer, scope, key, value)) is not None]
            for run in runs:
                if run["object_id"] in admitted_at:
                    continue
                admitted_at[run["object_id"]] = run["created_at"]
                for row in txn.pages(ForgetTombstoneRows(forget_run_id=run["object_id"])):
                    times[row["object_id"]] = max(times.get(row["object_id"], 0),
                                                  run["created_at"])
        return times, list(admitted_at.values())

    def _reused(self, intents: Sequence[tuple[str, ForgetIntentV1]]) -> bool:
        """Whether a forget an earlier attempt of a confirmation ran (one of its consumed
        ``intents``, `_own_intents`) reused a tombstone it did not create: its receipt counts
        more tombstones than it created, or cannot be read yet."""
        writer = self._writer
        with writer.write_scope():
            for controller in dict.fromkeys(
                    value.controller_run_id for _, value in intents
                    if value.controller_run_id is not None):
                run = writer.get_row("run", controller)
                if run is None or run["status"] in ("failed", "manual_attention"):
                    continue
                if run["status"] != "succeeded" or run["result_ref"] is None:
                    return True
                index = ErasureReceiptResultIndexV1.model_validate(writer.read_logical(
                    run["result_ref"], "result_index").model_dump(mode="json"))
                kept = ForgetReceiptV3.model_validate(writer.read_logical(
                    index.erasure_receipt_ref, "receipt").model_dump(mode="json"))
                retention = kept.internal_retention
                if retention.tombstones > retention.tombstones_created:
                    return True
        return False

    def _left_restating(self, scope: ScopeV1, entries: Sequence[_Entry], named: Set[str],
                        before: int) -> bool:
        """Whether an entry still readable restates, in words or by vector (``DENSE_FLOOR``),
        a tombstone of the scope outside ``named`` older than ``before``: one a repeated
        confirmation's earlier attempt may have reused, which it cannot name."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in txn.pages(TombstoneRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, after_tombstone_seq=0))
                if row["object_id"] not in named and row["created_at"] < before]
            opened = list(opened_tombstones(writer, rows))
            current = {row.memory_id for row in self._memories(scope)}
            live = [entry for entry in entries
                    if (entry[0].memory_id in current if isinstance(entry[0], _Candidate)
                        else not self._forget_withheld(entry[0][0]))]
        for row in opened:
            if not row["statement"]:
                continue
            stone = _Stone(row["statement"], tuple(row["embedding"]), row["embedding_space"])
            terms, vector = content_terms(stone.statement), stone.unit
            if any(_restates(text, [terms]) or (
                    vector is not None and unit is not None and space == stone.space
                    and cosine(vector, unit) >= DENSE_FLOOR)
                   for _, text, unit, space, _ in live):
                return True
        return False

    def _attempt_stones(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, ran: _Ran,
    ) -> tuple[dict[str, int], list[int], list[tuple[str, ForgetIntentV1]]]:
        """The tombstones a statement confirmation enforces, each with the time it is
        enforced from: those its forgets ``ran`` enforce (`_ran_stones`) and those its own
        earlier forgets created (`_earlier_stones` of `_own_intents`); the admissions of those
        earlier forgets, and their intents. The tombstone of the user's words an earlier
        attempt wrote alone (`_seed_words`) is not one of them: each attempt reads the words
        again (`_earlier_words`), dated as the first attempt dated them."""
        own = [(key, value) for key, value in self._own_intents(scope, request)
               if not value.seed_only]
        times = self._ran_stones(ran)
        earlier, admitted_at = self._earlier_stones(
            scope, [target.memory_id for target in request.targets],
            epoch=request.erase_epoch, intents=own)
        for stone_id, at in earlier.items():
            times.setdefault(stone_id, at)
        return times, admitted_at, own

    def _confirm_swept(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        ran: _Ran, outcomes: Sequence[ForgetStatementOutcomeV1],
        words: Callable[[], ForgetSeedV1 | None],
    ) -> tuple[list[QuoteSpanV1], bool, tuple[_Stone, tuple[str, ...]] | None]:
        """Check what was stored after a confirmation's prepare read the scope against the
        tombstones the confirmation enforces (`_swept`): the sentences it took, whether
        something may still state what it forgot unchecked (it restates a tombstone a
        repeated confirmation cannot name, or it is left readable while no words check it for
        a target only other requests took, `_earlier_words`), and the tombstone of the user's
        words the confirmation keeps with the Evidence it cites, when only other requests'
        forgets took a target (`_seed_words`).

        Its read point is the commit its prepare read before it read the scope's memories
        (``ForgetHandledEntryV1.statement_seq``) while that prepare is the request's latest;
        otherwise its clock and ``erase_epoch`` (`_Since`). Its tombstones are those its
        forgets enforce, each from the time its forget was admitted, and those its own
        earlier forgets created (`_own_intents`): its targets', its sentences' and its
        cascade's, and those of an in-chat forget of its request, never another request's.
        A target a forget took before this attempt is checked against the user's words too
        (`_earlier_words`, ``words`` giving the attempt's `_plan_words`), as its own forget
        tombstones them or the target. Every attempt takes the same ones. A memory still at
        the revision its prepare read is not judged again.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer; the same
                confirmation sent again judges the same memories and sentences against the
                same tombstones.
        """
        since_ms = request.expires_at - INTENT_TTL_MS
        times, admitted_at, own = self._attempt_stones(scope, request, ran)
        stones = self._stones(scope, times)
        said, blind, sources = self._earlier_words(scope, request, outcomes, own,
                                                   {stone.statement for stone in stones}, words)
        stones += said
        seeding = (said[0], sources) if said and sources else None
        # A repeat cannot name a tombstone its earlier attempt reused (its run names only
        # those it created): only then is what restates an older one left unjudged.
        repeat = bool(admitted_at) and any(
            row.outcome == "forgotten_earlier" for row in outcomes) and self._reused(own)
        if not stones and not repeat and not blind:
            return [], False, seeding
        entry = self._entry(scope, asked=_asked_of(request))
        latest = entry is not None and entry.asked == self._asked_key(scope, _asked_of(request))
        since = _Since(entry.statement_seq if latest and entry is not None else None,
                       since_ms, request.erase_epoch)
        skip = {row.memory_id: row.revision_id for row in request.candidates}
        if stones:
            _, spans, entries = self._swept(
                scope, lambda: grant, user_id=request.user_id,
                session_id=request.client_session_id, since=since, stones=stones, skip=skip)
        else:
            spans, entries = [], self._entries(*self._stored_since(scope, since, skip=skip))
        # Without the user's words, what was stored meanwhile is not checked for a target only
        # other requests took: anything of it the check left readable leaves the confirmation
        # incomplete.
        unchecked = blind and bool(entries) and bool(
            self._entries(*self._stored_since(scope, since, skip=skip)) if stones else entries)
        return spans, unchecked or (repeat and self._left_restating(
            scope, entries, set(times), min([*times.values(), *admitted_at]))), seeding

    def _earlier_words(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
        outcomes: Sequence[ForgetStatementOutcomeV1], own: Sequence[tuple[str, ForgetIntentV1]],
        known: Set[str], words: Callable[[], ForgetSeedV1 | None],
    ) -> tuple[list[_Stone], bool, tuple[str, ...]]:
        """The tombstone of the user's words (``words``, the attempt's `_plan_words`) when a
        forget took a target of the confirmation before this attempt, whether a target was
        taken so by other requests alone while the words or their vector are not had, and,
        when other requests alone took one, the Evidence a tombstone of the words the
        confirmation keeps cites (`_told_at`, `_seed_words`).

        Another request's forget tombstoned its own words or what its plan read, which may
        state another fact of the target; an earlier attempt's run names no tombstone it
        reused. What was stored meanwhile is checked against the user's words as the
        confirmation's own forget would tombstone them, or the target, dated from the
        earliest admission of a forget of such a target since the prepare, as that forget's
        tombstone is, so what the user told again after it stays; words of several facts
        (`forget_match.clauses`) are read fact by fact for what restates one (``facts``).
        None when the words are a tombstone it names already (``known``). Without the words
        or their vector, the embedder failing in any way included, and without the tombstone
        of the words an earlier attempt kept (`_kept_words`), a target only forgets other
        requests ran took (none of them run for the confirmation, `_request_tags`) leaves it
        blind.
        """
        earlier = [row.memory_id for row in outcomes
                   if row.outcome == "forgotten_earlier" and row.memory_id is not None]
        if not earlier:
            return [], False, ()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            runs = {target: [run for run in txn.pages(
                ScopedRunRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                              run_kind="forget", target_id=target))
                if (epoch := run.get("admitted_erase_epoch")) is not None
                and epoch >= request.erase_epoch] for target in dict.fromkeys(earlier)}
        taken = {target for target, found in runs.items() if found}
        if not taken:
            return [], False, ()
        tags = set(self._request_tags(scope, request))
        mine = {value.memory_id for _, value in own if not tags.isdisjoint(value.requests)}
        try:
            seed = words()
        except QuoteMemError:
            seed = None
        # A confirmation sent again after its record went with its first attempt (a plan of no
        # bundle carries no words) reads them from the tombstone that attempt kept.
        seed = seed or self._kept_words(scope, request)
        if seed is None:
            return [], bool(taken - mine), ()
        if seed.statement in known:
            return [], False, ()
        parts = clauses(seed.statement)
        return [_Stone(seed.statement, tuple(seed.embedding), seed.embedding_space,
                       min(cast(int, run["created_at"]) for target in taken
                           for run in runs[target]), seed.entity_id,
                       tuple(content_terms(part) for part in parts) if len(parts) > 1
                       else ())], False, self._told_at(
            scope, request, [run for target in sorted(taken - mine) for run in runs[target]])

    def _told_at(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                 runs: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        """The Evidence of the scope that the tombstones the forgets ``runs`` created cite,
        where the targets they took were told, else that of the plan's sentences: what a
        tombstone of the user's words the confirmation keeps cites (`_seed_words`). Empty
        without ``runs``."""
        if not runs:
            return ()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")

            def here(evidence_ids: Iterable[str]) -> list[str]:
                return [evidence_id for evidence_id in dict.fromkeys(evidence_ids)
                        if (row := _evidence(writer, evidence_id)) is not None
                        and (row["scope_kind"], row["scope_id"]) == (
                            scope.scope_kind, scope.scope_id)]

            found = here(cast(str, evidence_id) for run in runs for row in txn.pages(
                ForgetTombstoneRows(forget_run_id=run["object_id"]))
                for evidence_id in row["source_evidence_ids"]) or here(
                span.evidence_id for span in request.spans)
        return tuple(sorted(found))

    def _kept_words(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                    ) -> ForgetSeedV1 | None:
        """The user's words with their vector as an earlier attempt of the confirmation kept
        them as its tombstone (`_seed_words`, a forget of the seed alone run for it,
        `_own_intents`), or None."""
        seeded = [(key, value) for key, value in self._own_intents(scope, request)
                  if value.seed_only]
        if not seeded:
            return None
        times, _ = self._earlier_stones(scope, (), epoch=request.erase_epoch, intents=seeded)
        writer = self._writer
        with writer.write_scope():
            rows = [row for stone_id in sorted(times)
                    if (row := writer.get_row("tombstone", stone_id)) is not None
                    and row["scope_id"] == scope.scope_id]
            opened = [row for row in opened_tombstones(writer, rows) if row["statement"]]
        return next((ForgetSeedV1(
            statement=row["statement"], embedding=row["embedding"],
            embedding_space=row["embedding_space"], entity_id=row["entity_id"])
            for row in opened), None)

    def _seed_words(self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
                    stone: _Stone, sources: Sequence[str]) -> None:
        """Keep the user's words (``stone``, `_earlier_words`) as the confirmation's own
        tombstone when only other requests' forgets took a target of its plan: their
        tombstones state what their own plans forgot (another fact of a memory the target
        bundles), so no tombstone may state this fact, and a later Add telling it again would
        be checked against nothing. A forget of that seed alone writes it
        (``ForgetOwner.prepare_seed``), citing ``sources``, and changes nothing readable.
        Nothing is written when a tombstone of the scope states the words already: one the
        check wrote when it took what restated them, or one an earlier attempt kept."""
        if self._owner.tombstone_stated(scope, stone.statement):
            return
        try:
            intent = self._owner.prepare_seed(
                scope, grant, session_id=session_id, seed=stone.seed(), sources=sources,
                requests=_REQUESTS.get()).intent_key
            done = self._owner.forget_spans(scope, grant, session_id=session_id, intent=intent)
        except QuoteMemError as error:
            # The Evidence it cites erased meanwhile (a privacy erase), or the scope moved.
            if error.code not in ("operation_conflict", "scope_denied", "reference_missing"):
                raise
            return
        _note_ran(done, None)

    def _left_verbatim(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, ran: _Ran,
    ) -> bool:
        """Whether a current memory the plan did not read states a fact its confirmation
        forgot word for word (one of its tombstones' statements, `_words`): what an Add stored
        while the plan waited. Model-free, for workspaces without the relearn check; its
        tombstones are those `_confirm_swept` takes (`_attempt_stones`)."""
        times = self._attempt_stones(scope, request, ran)[0]
        words = {_words(stone.statement) for stone in self._stones(scope, times)}
        if not words:
            return False
        read = {row.memory_id: row.revision_id for row in request.candidates}
        return any(_words(row.statement) in words and read.get(row.memory_id) != row.revision_id
                   for row in self._memories(scope))

    def confirm(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
    ) -> tuple[ForgetStatementOutcomeV1, ...]:
        """`confirm_report`'s outcomes."""
        return self.confirm_report(scope, grant, request).outcomes

    def confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
    ) -> StatementConfirmed:
        """Forget every target of the confirmed plan in order; resume on repeat.

        A complete forget (``agent`` mode) reports everything it changed: every
        memory readable before the confirmation and not after it, a candidate the plan kept in
        ``affected`` (the prepare listed it beforehand) and any other in ``forgotten``.

        Raises:
            QuoteMemError: ``operation_conflict`` for a plan this workspace did not prepare or a
                scope that changed before any target was forgotten; ``intent_expired``
                when a target is left after the expiry; the forget's own errors
                (``erasure_in_progress``, ``index_rebuilding``, ``budget_exceeded``…),
                after which a repeated confirmation resumes.
        """
        if self._binding(scope, grant, request.client_session_id, request.request_id,
                         request.targets, request.candidates, request.erase_epoch,
                         request.expires_at, spans=request.spans,
                         span_intent=request.span_intent, bundled=request.bundled,
                         statement=request.statement) != request.plan_binding:
            raise QuoteMemError("operation_conflict", "The statement plan was not prepared here")
        # The plan is the one this workspace prepared: reads hide what its forgets take (each
        # target still as the plan read it, with the chain its erasure takes) from now until
        # the confirmation ends, also while it waits for the scope's erasure turn, in which
        # every check below runs (`quotemem.store.erasure_gate`).
        # The confirmation is the one operation of its request: an in-chat forget of the
        # same request already running is joined, outside the erasure turn it waits for. Its
        # key is the one its prepare recorded.
        entry = self._entry(scope, asked=_asked_of(request)) if self._complete() else None
        joined = None if entry is None else entry.request
        record = self._planned(scope, request.plan_binding) if self._complete() else None
        pending = [target.memory_id for target in request.targets
                   if self._state(scope, target)[0] == "pending"]
        # A complete plan takes, besides its targets, only what its prepare named: the
        # memories it listed (its cascade takes no other, by names, ties or support), those it
        # rewords and the bare names it takes as residue. All of them are withheld with the
        # targets, the reworded ones under their old wording too.
        named = sorted(record.listed | record.residue | {
            plan.memory_id for plan in record.rewordings}) if (
            record is not None and record.held) else []
        with self._owner.withhold(
                scope, pending, request.spans,
                allowed=frozenset() if record is None else record.allowed, also=named), \
                gate_for(self._writer).operation(
                    scope.scope_id, [] if joined is None else [joined]), \
                self._owner.erasure_turn(scope), \
                arm_in_turn(self._writer, scope, route="statement",
                            plan_ref=request.plan_binding, clock=self._clock), \
                _ran_here() as ran, _requesting(self._request_tags(scope, request)):
            if HOOKS.plan_executor and (plan := plan_for(
                    scope.scope_id, f"{request.client_session_id}:{request.request_id}")):
                from quotemem.service.forget_statement import StatementForget

                return StatementConfirmed(apply_plan(
                    cast(StatementForget, self), scope, lambda: grant,
                    request.client_session_id, plan))
            with _read_once():
                report = self._confirm_report(scope, grant, request, ran)
            if verdict_wanted("statement_confirm") and all(
                    row.outcome in ("verified", "forgotten_earlier") for row in report.outcomes):
                veto = verdict(VerdictInput(
                    "statement_confirm", "statement", scope.scope_id, request.plan_binding,
                    tuple(row.memory_id for row in report.outcomes if row.memory_id is not None),
                    facts_of(request.plan_binding), store=WriterStore(self._writer, self._clock)),
                    True)
                if not veto.clear:
                    # A hook found something of the plan left: the confirmation is not
                    # complete, and says what remains.
                    report = replace(report, outcomes=(*report.outcomes, _LEFT),
                                     remains=veto.remains)
            self._record_confirmed(scope, request, report)
            return report

    def _record_confirmed(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                          report: StatementConfirmed) -> None:
        """Record the request's confirmation (complete forgets only), with what it removed and
        withheld.

        A verified confirmation settles the request: the statement stays read up to the
        prepare's commit, and what another Add stored after the prepare's read was checked
        against this confirmation's tombstones (`_confirm_swept`), so its next round reads only
        what changed after that read. One answering ``incomplete`` (what it forgot left
        readable, a tombstone a repeated confirmation could not name, a verdict hook's veto)
        settles nothing: its next round reads the whole scope, so it reads again what this one
        left readable, not only what changed after it."""
        entry = self._entry(scope, asked=_asked_of(request))
        if entry is None:
            return
        verified = all(row.outcome in ("verified", "forgotten_earlier")
                       for row in report.outcomes)
        self._record_handled(
            scope, entry.request, statement="forgotten" if verified else None,
            forgotten=report.forgotten or 0, withheld=report.withheld or 0)

    def _confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        ran: _Ran,
    ) -> StatementConfirmed:
        """`confirm_report` in the scope's erasure turn, its plan's binding checked; ``ran``
        collects the forgets it runs."""
        states = [self._state(scope, target)[0] for target in request.targets]
        writer = self._writer
        with writer.write_scope():
            carry = [span for span in request.spans if not self._forget_withheld(span)]
        if ("pending" in states or carry) and self._clock() >= request.expires_at:
            if request.span_intent is not None:
                # The prepared forget of the sentences keeps only its binding now.
                self._owner.expire_intent(request.span_intent)
            raise QuoteMemError("intent_expired", "The statement plan expired")
        complete = self._complete()
        record = self._planned(scope, request.plan_binding) if complete else None
        if record is not None and not record.held and ("pending" in states or carry):
            # A complete plan's record (what it named and what the judge confirmed) is gone,
            # evicted by newer plans: without it the confirmation would take less than the
            # prepare named, so it refuses and the user prepares again.
            raise QuoteMemError("intent_expired", "The statement plan is no longer held")
        if request.targets and all(state == "pending" for state in states):
            self._check_unchanged(scope, request)
        started = self._clock()
        # The shadow's names as earlier forgets left them (`_hidden`).
        prior = self.shadow_times(scope) if complete else {}
        cover = self._target_quotes(request.targets) if complete else []
        # A request for a modifier alone keeps the thing's other facts, as its prepare planned
        # (`_modifier`).
        modifier = record is not None and record.held and record.modifier
        planned = {target.memory_id for target in request.targets}
        # The statements of what the plan forgets, read before it is (`_leftovers`).
        told = [row.statement for row in self._rows(scope, sorted(planned))] if complete \
            else []
        # The memories the plan rewords instead of taking; the sentences it
        # withholds of one known only from them are the forgotten memories' quotes too.
        wordings = self._wordings(scope, request.plan_binding, record) \
            if record is not None and record.held and ("pending" in states or carry) else ()
        if wordings:
            quoted = [span for row in self._rows(scope, [
                wording.memory_id for wording in wordings]) for span in row.quotes]
            cover += [span for span in request.spans if any(
                span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
                and quote.byte_start < span.byte_end for quote in quoted)]
        # The tie names too: the cascade takes only what the prepare named (``allowed``). A
        # memory the plan rewords still gives the names it gave (as `_affected` reads them).
        namers = [*(memory_id for memory_id in planned if memory_id not in request.bundled),
                  *(wording.memory_id for wording in wordings)]
        # A request for a nickname forgets the nickname alone, never the name (`_names`): the
        # request's words say so when the confirmation carries them (a bundle's), else what
        # its prepare recorded; neither saying, it is read as a request for the name, which
        # forgets more, never less.
        nick = nickname_request(request.statement) if request.statement is not None else (
            record is not None and record.held and record.nickname)
        found_names = self._names(scope, namers, ties=not nick, aliases=nick,
                                  every=not nick) if complete \
            else frozenset[tuple[str, str]]()
        # The name of an entity two people share goes only where the plan's targets about it
        # are told (``within``, as its prepare scoped it).
        planned_rows = self._rows(scope, sorted(planned)) if complete else []
        planned_heads = self._heads(scope, sorted(planned)) if complete else {}
        within: Within = {entity: self._sentence_scope(scope, [
            row for row in planned_rows if (head := planned_heads.get(row.memory_id))
            is not None and entity in {head.entity_id, *head.about_entity_ids,
                                       *(entry.entity_id for entry in head.naming)}])
            for entity in {entity for entity, _ in found_names} & self._ambiguous(scope)
        } if complete else {}
        names = self._forgotten_names(scope, frozenset(), found_names, uncertain=False,
                                      within=within) if complete \
            else frozenset[tuple[str, str]]()
        name_ties = self._tie_words(scope, namers) if names else {}
        kept = {row.memory_id for row in request.candidates} - planned
        # Every memory readable before, with its quotes: what the confirmation makes
        # unreadable must leave none of its sentences wholly readable (`_left_shown`).
        before_rows = self._memories(scope, past=True) if complete else []
        before = {row.memory_id for row in before_rows}
        current_before = {row.memory_id for row in self._memories(scope)} if complete \
            else set[str]()
        # The current memories before: a confirmation that takes someone as a whole, or their
        # name, leaves nothing an Add held apart from them readable (`_held_left`).
        heads_before = self._current_heads(scope) if complete else {}
        # The past memories the list shows for the later ones that replaced them (`_witnesses`
        # of the past ones read above).
        witnessed = set(self._witnesses(scope, before - current_before)) if complete \
            else set[str]()
        # The user's words of the fact tombstone the bundled targets, as the plan's record
        # keeps them, embedded at most once for every check of this attempt when it keeps no
        # vector (`_plan_words`). Without their vector a bundled target's own statement is
        # tombstoned: safe, though its unrelated fact is then checked as forgotten too.
        words = functools.cache(functools.partial(self._plan_words, scope, request, record))
        seed = words() if request.bundled and "pending" in states else None
        outcomes: list[ForgetStatementOutcomeV1] = []
        withheld = 0
        # What the forgets tombstone, read before they do: the shadow they add (`_hidden_by`).
        planned_heads = self._heads(scope, [target.memory_id for target in request.targets])
        reworded_heads = self._heads(scope, [wording.memory_id for wording in wordings])
        for target in request.targets:
            outcome = self._forget(
                scope, grant, request.client_session_id, target, restating=carry,
                seed=seed if target.memory_id in request.bundled else None,
                allowed=frozenset() if record is None else record.allowed,
                listed=None if record is None or not record.held else record.listed | planned,
                modifier=modifier, rewordings=wordings,
                asked=frozenset() if record is None else record.asked,
                name_asked=record is not None and record.name_asked)
            if outcome.outcome == "verified":
                # The first forgotten memory withholds the plan's sentences with its quotes.
                withheld += len(carry)
                carry = []
            outcomes.append(outcome)
        if carry:
            # No memory forget withheld the sentences: they are forgotten alone.
            outcomes.append(self._forget_spans(
                scope, grant, request.client_session_id, carry, intent=request.span_intent,
                seed=None if request.span_intent is not None else self._planned_seed(
                    request.targets), rewordings=wordings))
        elif request.spans and not request.targets:
            outcomes.append(ForgetStatementOutcomeV1(memory_id=None,
                                                     outcome="forgotten_earlier"))
        withheld += sum(row.withheld_spans or 0 for row in outcomes
                        if row.outcome == "verified")
        if not complete:
            checked = self._checked(scope, outcomes, request.spans, ())
            if checked[-1:] != [_LEFT] and self._left_verbatim(scope, request, ran):
                checked.append(_LEFT)
            return StatementConfirmed(tuple(checked))
        # A memory the forgets left unreadable that ties a name gives it too; the cascade takes
        # only what the prepare named (`_asked_names`, ``allowed``).
        lost = sorted(before - {row.memory_id for row in self._memories(scope, past=True)}
                      - planned)
        more_names = frozenset[tuple[str, str]]() if nick else self._names(scope, [
            memory_id for memory_id, snapshot in self._heads(scope, lost).items()
            if _head_tie(snapshot) is not None], ties=True)
        if more_names - names:
            names = names | self._forgotten_names(scope, frozenset(), more_names,
                                                  uncertain=False)
            name_ties = {**self._tie_words(scope, lost), **name_ties}
        self._cascade(scope, lambda: grant, request.client_session_id, cover,
                      allowed=(frozenset[str]() if record is None else record.listed) | planned,
                      names=names, ties=name_ties, told=told, within=within,
                      residue=record.residue if record is not None and record.held else None,
                      modifier=modifier,
                      asked=record is not None and record.held and record.name_or_all,
                      sentences=request.spans, rewordings=wordings)
        # What another Add stored after the prepare read the scope was judged against the
        # tombstones before these forgets wrote theirs: it is judged against them now, and
        # what restates them goes too, before anything is recorded or answered.
        swept_spans, unnamed, seeded = self._confirm_swept(scope, grant, request, list(ran),
                                                           outcomes, words)
        withheld += len(self._withheld_now(swept_spans))
        held_left = bool(self._held_left(scope, heads_before)) if complete else False
        if complete and not held_left and record is not None and record.held:
            # What the prepare took by the link an Add recorded (`_held_due`), and what is held
            # apart from it since, must be gone; a plan recorded without those ids is read
            # again from its words.
            due = record.held_due
            if not due and request.statement is not None:
                due = self._held_due(scope, [request.statement], self._whole_of(
                    scope, [request.statement])[1])[0]
            held_left = bool(due) and bool(self._held_due(scope, (), frozenset(),
                                                          recorded=due)[1])
        # What the prepare judged and kept stays found under the names this confirmation
        # stamped; a memory they hide all the same is reported (`_hidden`).
        stamped, recorded = self._record_kept(scope, started, plan=request.plan_binding,
                                              cover=[*cover, *request.spans])
        removed, affected = self._lost(scope, before, kept, self._hidden(
            scope, before, stamped, recorded, prior=prior, since=started), wordings)
        # A memory the plan's forget shadow hides from view is reported, never silent.
        reported = {row.memory_id for row in affected}
        left_forms = [form for wording in wordings
                      if (old := reworded_heads.get(wording.memory_id)) is not None
                      for form in left_out(old.statement, wording.statement)]
        hidden = self._hidden_by(
            scope, [(head.statement, head.keywords) for head in planned_heads.values()],
            asked=frozenset() if record is None else record.asked, left=left_forms,
            seed=request.statement if request.bundled else None,
            skip={*kept, *planned, *reported, *removed,
                  *(wording.memory_id for wording in wordings)}, stamped=True)
        # (The memories gone already are no longer current: `_memories` reads none of them.)
        affected += [ForgetStatementAffectedV1(memory_id=row.memory_id, effect="unreadable")
                     for row in hidden if row.memory_id in before]
        # So is a past memory the list no longer shows: the forgets took every later memory
        # that replaced it.
        reported |= {row.memory_id for row in affected}
        affected += [ForgetStatementAffectedV1(memory_id=memory_id, effect="unreadable")
                     for memory_id in sorted(witnessed - set(self._witnesses(scope, witnessed)))
                     if memory_id in before and memory_id not in reported | removed | planned]
        # What it made unreadable: the memories gone and those it reports hidden.
        now = {row.memory_id: row for row in self._memories(scope, past=True)}
        unseen = {*(before - set(now)), *(row.memory_id for row in affected
                                           if row.effect != "reworded")}
        gone = [row for row in before_rows if row.memory_id in unseen]
        # The facts the plan forgot of its own: a bundle's own value is not one. An older
        # value it removed or hid is one too: a past memory a later one replaced ("The user's
        # locker code is 4471." behind "The user's locker code is 8836 now, not 4471."), when
        # it shares a value with what the plan took (`_shares_taken`). One the forget hid
        # beside a fact of another value keeps its own: "The user lives in Haidian District,
        # Beijing." behind a forgotten move to Hangzhou.
        took = [*(row.statement for row in planned_rows if row.memory_id not in request.bundled),
                *(text for text in self._quote_texts(list(request.spans)) if text)]
        older = [row.statement for row in gone if row.memory_id not in current_before
                 and row.memory_id not in planned and row.memory_id not in request.bundled
                 and _shares_taken(row.statement, took)]
        facts = [*(row.statement for row in planned_rows
                   if row.memory_id not in request.bundled), *older]
        # What the prepare listed as going, neither a target nor reworded, that is still read,
        # and what it planned to reword that still reads as before.
        plans = {} if record is None or not record.held else {
            plan.memory_id: plan.statement for plan in record.rewordings}
        shown = set[str]() if record is None or not record.held else (
            record.listed - unseen - planned - set(plans))
        listed = [row for memory_id, row in now.items() if memory_id in shown or (
            memory_id in plans and memory_id not in unseen and row.statement != plans[memory_id])]
        # A memory reworded without what names a value as replaced leaves that value nowhere
        # readable: neither in what the plan withholds from nor in what the reworded memories
        # quote.
        reworded = [(old.statement, row.statement) for memory_id, row in now.items()
                    if memory_id in plans and row.statement == plans[memory_id]
                    and (old := reworded_heads.get(memory_id)) is not None]
        read = {span.evidence_id for span in (*request.spans, *(
            quote for memory_id, head in reworded_heads.items() if memory_id in plans
            for quote in head.quote_spans))}
        # The values it forgot, which no read may show (`_left_named`): those the user's words
        # name and the codes of what it took or a rewording left out. A name it took goes by
        # the name rules, which read whose name a text gives (`_name_token_spans`).
        bundled = set(request.bundled)
        own = [row.statement for row in planned_rows if row.memory_id not in bundled]
        bundles = [row.statement for row in planned_rows if row.memory_id in bundled]
        sentences = [text for text in self._quote_texts(list(request.spans)) if text]
        others = [row.statement for row in gone
                  if row.memory_id not in planned and row.statement not in older]
        digests = record.named if record is not None and record.held \
            else frozenset[ContentBindingDigest]()
        writer = self._writer
        values = [*(value for text in (*own, *bundles, *sentences, *others, *older)
                    for value in value_candidates(text)
                    if digests and writer.bind_content(
                        ASKED_VALUE_PURPOSE, value_key(value)) in digests),
                  *taken_codes([
                      *((text, _old_parts(text), "statement") for text in (*own, *older)),
                      *((text, _old_parts(text), "bundle") for text in (*bundles, *others)),
                      *((text, _old_parts(text), "sentence") for text in sentences),
                      # What a rewording left out as replaced is an old value too.
                      *((value, (), "statement") for old, new in reworded
                        for value in replaced_values(old, [old]) if not shows(new, value))])]
        checked = self._checked(
            scope, outcomes, request.spans, facts, gone=gone, listed=listed,
            taken=[*told, *older], reworded=reworded, read=read,
            older=before - current_before, values=list(dict.fromkeys(values)),
            digests=digests, fact=record.told if record is not None and record.held
            else frozenset[ContentBindingDigest](),
            hidden={row.memory_id for row in affected if row.effect == "unreadable"},
            near=[*own, *bundles, *sentences, *others, *older],
            named=self._tied_left(scope, told, names, request.statement) if (
                not nick and record is not None and record.held and record.name_asked)
            else False, held=held_left)
        if unnamed and checked[-1:] != [_LEFT]:
            # A repeated confirmation that cannot name a tombstone its earlier attempt may
            # have reused leaves what restates one to the next plan of the request.
            checked.append(_LEFT)
        if seeded is not None:
            # Only other requests' forgets took a target: the user's words become this
            # confirmation's own tombstone, last, so an attempt that fails before reads the
            # same tombstones again (`_seed_words`).
            self._seed_words(scope, grant, request.client_session_id, *seeded)
        return StatementConfirmed(tuple(checked), len(removed), withheld, tuple(affected))

    def _tied_left(self, scope: ScopeV1, told: Sequence[str], names: Set[tuple[str, str]],
                   words: str | None) -> bool:
        """Whether a forget of a name left a name its targets tied to someone of the user's
        readable: "Sofia" of a target "Sofia is the user's wife." or "The user's wife is
        Sofia." (`tied_name`, `told_tie`, a tie the request's ``words`` ask when they are
        known, `asked_by`) that a current memory still shows where a name stands
        (`_named_at`), in its statement or the readable rest of its quotes ("Sofia is a
        pharmacist."). A memory that ties the name to someone else (`quote_tie_conflict`:
        "The user's coworker Sofia runs the lab.") is about another bearer and stays
        readable, as do the names the confirmation forgot by their bearer (``names``), which
        the name rules read (`_name_readers`)."""
        known = {name_norm(form) for _, name in names for form in name_forms(name)}
        wanted: dict[str, tuple[str, str]] = {}
        for text in told:
            tie = tied_name(text) or told_tie(text)
            if tie is not None and (words is None or asked_by(words, *tie)):
                for form in name_forms(tie[1]):
                    if name_norm(form) not in known:
                        wanted.setdefault(form, tie)
        if not wanted:
            return False
        rows = self._memories(scope)
        vocabulary = _vocabulary(row.statement for row in rows)
        parts = self._part_folds([span for row in rows for span in row.quotes])
        for row in rows:
            # Only a memory whose statement or quoted parts hold every word of a form can
            # show it: the others' quotes are not read.
            folds = [row.statement.casefold(),
                     *(parts.get(span.evidence_id, "") for span in row.quotes)]
            forms = [form for form in wanted if any(
                all(word.casefold() in fold for word in form.split()) for fold in folds)]
            if not forms:
                continue
            texts = [row.statement, *self._quote_pieces(row.quotes)]
            if any(_named_at(form, text, vocabulary) for form in forms for text in texts
                   if not quote_tie_conflict(texts, wanted[form][1], wanted[form][0])):
                return True
        return False

    def _part_folds(self, quotes: Sequence[QuoteSpanV1]) -> dict[str, str]:
        """The casefolded text of each active Evidence part the quotes are cut from, as it was
        received (`_evidence`), by id."""
        writer = self._writer
        with writer.write_scope():
            rows = {evidence_id: _evidence(writer, evidence_id)
                    for evidence_id in dict.fromkeys(span.evidence_id for span in quotes)}
        return {evidence_id: cast(str, row["text"]).casefold()
                for evidence_id, row in rows.items()
                if row is not None and row["state"] == "active"}

    def _checked(
        self, scope: ScopeV1, outcomes: Sequence[ForgetStatementOutcomeV1],
        spans: Sequence[QuoteSpanV1], facts: Sequence[str], *,
        gone: Sequence[_Candidate] = (), listed: Sequence[_Candidate] = (),
        taken: Sequence[str] = (), reworded: Sequence[tuple[str, str]] = (),
        read: Set[str] = frozenset(), older: Set[str] = frozenset(),
        values: Sequence[str] = (), digests: Set[ContentBindingDigest] = frozenset(),
        fact: Set[ContentBindingDigest] = frozenset(), hidden: Set[str] = frozenset(),
        near: Sequence[str] = (), named: bool = False, held: bool = False,
    ) -> list[ForgetStatementOutcomeV1]:
        """A confirmation's ``outcomes``, with one more, ``left_readable``, when it left
        readable what the plan said it forgets (`_left_told`, `_left_shown` with the memories
        ``older`` than it, `_left_reworded` over the Evidence ``read``), a value it forgot
        (`_left_named` of its ``values``, ``digests`` and ``fact``, the memories it ``hidden``
        and the texts ``near`` it), a name it forgot (``named``, `_tied_left`) or,
        ``held``, what an Add held apart from someone it took as a whole (`_held_left`)
        or that its prepare took by the Add's link (`_held_due`): the response is then
        ``incomplete``, never ``verified``."""
        if parity.enabled():
            # Every reader runs, so the kernel's parity log sees each one's answer.
            left = [parity.note(Reader.TIED_LEFT, named), parity.note(Reader.HELD_LEFT, held),
                    parity.note(Reader.LEFT_TOLD, self._left_told(scope, spans, facts)),
                    parity.note(Reader.LEFT_SHOWN, self._left_shown(
                        scope, spans, facts, gone, listed, taken, older)),
                    parity.note(Reader.LEFT_REWORDED, self._left_reworded(scope, reworded, read)),
                    parity.note(Reader.LEFT_NAMED, self._left_named(
                        scope, values, digests, fact=fact, hidden=hidden, near=near))]
            if not any(left):
                return list(outcomes)
            return [*outcomes, ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")]
        if named:
            return [*outcomes, ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")]
        if not held and not self._left_told(scope, spans, facts) and not self._left_shown(
                scope, spans, facts, gone, listed, taken, older) and not self._left_reworded(
                scope, reworded, read) and not self._left_named(
                scope, values, digests, fact=fact, hidden=hidden, near=near):
            return list(outcomes)
        return [*outcomes, ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")]

    def _left_named(self, scope: ScopeV1, values: Sequence[str],
                    digests: Set[ContentBindingDigest], *,
                    fact: Set[ContentBindingDigest] = frozenset(), hidden: Set[str] = frozenset(),
                    near: Sequence[str] = ()) -> bool:
        """Whether a read still shows a value a confirmation forgot (`forget_left`): one of
        ``values`` as `value_shown` reads it, a name told without the word it ends with as
        `part_shown` reads it ("Wrenfield" of the asked "Wrenfield Cafe", never the town in
        "lives in Wrenfield"), or another value whose keyed digest is one of ``digests`` (the
        values the user's words name, `_asked_digests`, found again among the values of the
        texts ``near`` the plan: what it took and the scope's memories). Of a request that
        states a fact of the user, a name whose keyed digest is one of ``fact``
        (``FACT_NAME_PURPOSE``) counts in a memory the confirmation hid (``hidden``: History
        still shows it), and in a text that states the fact again with the request's verb
        (``FACT_VERB_PURPOSE``, `forget_left.restates_fact`: "The user works at Northwind as an
        analyst." after "forget that I worked at Northwind"). It reads every version of a
        memory that History shows (`_history_statements`: the memories the list hides behind
        a forget's names too) and every sentence of the scope's messages that Search delivers
        (`_search_pieces`: an assistant's too; never the words of a forget request, which
        Search withholds). A text that shows none of the characters of the values or of the
        stated fact's names (found again among what the plan took) is not read further
        (`_probe`)."""
        if not values and not digests and not fact:
            return False
        writer = self._writer

        def key(value: str) -> ContentBindingDigest:
            return writer.bind_content(ASKED_VALUE_PURPOSE, value_key(value))

        names: dict[str, bool] = {}

        def fact_name(value: str) -> bool:
            if fact and value not in names:
                names[value] = writer.bind_content(FACT_NAME_PURPOSE, value_key(value)) in fact
            return names.get(value, False)

        values = list(values)
        unknown = set(digests) - {key(value) for value in values}

        def resolve(texts: Iterable[str], *, pieces: bool) -> None:
            for text in texts:
                for value in (*value_candidates(text), *(_han_pieces(text) if pieces else ())):
                    if key(value) in unknown:
                        values.append(value)
                        unknown.discard(key(value))

        # A value the user's words name that no text the plan took gives as one of its values
        # (a Han name inside a longer run, a place a part gives, a Latin word of an address)
        # is found among the pieces of what the plan took, or among the values of the
        # scope's memories.
        if unknown:
            resolve(near, pieces=True)
        if unknown:
            resolve((row.statement for row in self._memories(scope)), pieces=False)
        # A name told without the word it ends with is read as that name only, never as a
        # value of its own, also where a forgotten text gave it alone.
        parts = {part for value in values if (part := named_part(value)) != value
                 and key(part) in digests}
        unknown -= {key(part) for part in parts}
        plain = [value for value in values if value not in parts]
        probes = {_probe(value) for value in (*values, *parts)}
        # The names of a stated fact are found again among the values of what the plan took,
        # so a text is read for the fact only where it holds one's characters; none found,
        # every text opening with the user is read.
        verbs: dict[str, bool] = {}
        named_facts = {value for text in near for value in value_candidates(text)
                       if fact_name(value)} if fact else set[str]()
        probes |= {_probe(name) for name in named_facts}

        def restated(text: str) -> bool:
            verb = user_verb(text) if fact else None
            if verb is None:
                return False
            if verb not in verbs:
                verbs[verb] = writer.bind_content(FACT_VERB_PURPOSE, verb) in fact
            return verbs[verb] and restates_fact(
                text, [verb], [value for value in value_candidates(text) if fact_name(value)])

        def read(text: str) -> bool:
            """Whether a text may show a value: it holds a probe's characters (a date's or an
            amount's: a digit, `_FIGURED`), or opens with the user when no name of a stated
            fact was found (`restated`), or a value is still unknown."""
            folded = _folded(text)
            squeezed = _SQUEEZE.sub("", folded)
            return bool(unknown) or any(
                probe in folded or probe in squeezed if probe
                else _FIGURED.search(text) is not None for probe in probes) or (
                bool(fact) and not named_facts and user_verb(text) is not None)

        def shown(text: str) -> bool:
            if not read(text):
                return False
            if any(value_shown(value, text) for value in plain) or any(
                    part_shown(part, text) for part in parts) or restated(text):
                return True
            return bool(unknown) and any(key(value) in unknown for value in value_candidates(text))

        for memory_id, statement in self._history_statements(
                scope, lambda memory_id, text: memory_id in hidden or read(text)):
            if shown(statement) or (memory_id in hidden and any(
                    fact_name(value) for value in value_candidates(statement))):
                return True
        evidence = self._scope_evidence(scope, lambda text: bool(unknown) or (
            bool(fact) and not named_facts) or read(text))
        return any(shown(piece[start:end]) for part in evidence for piece in _search_pieces(part)
                   for start, end in request_sentences(piece))

    def _scope_evidence(self, scope: ScopeV1,
                        wanted: Callable[[str], bool]) -> list[Mapping[str, object]]:
        """The scope's active Evidence parts whose text ``wanted`` reads. Their ids are paged
        without their content (`IndexedReader.finalize_scope_headers`) and each part is read
        by its id (`Writer.get_row`), whose memo holds the images the confirmation's own reads
        restored: a page of whole parts copies every part's embedding. When the memo keeps
        fewer than two in three of them (`Writer.keeps_evidence_image`), the parts are paged
        whole instead, which costs less than reading each by its id."""
        writer = self._writer
        with writer.write_scope():
            reader = writer.indexed_reader()
            ids: list[str] = []
            after: str | None = None
            while True:
                headers = reader.finalize_scope_headers(scope, "evidence", after=after,
                                                        limit=MAX_PAGE_SIZE)
                ids += [cast(str, header["object_id"]) for header in headers]
                if len(headers) < MAX_PAGE_SIZE:
                    break
                after = ids[-1]
            if 3 * sum(not writer.keeps_evidence_image(object_id) for object_id in ids) > len(ids):
                txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
                rows: Iterable[Mapping[str, object] | None] = _evidence_pages(txn, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            else:
                rows = (_evidence(writer, object_id) for object_id in ids)
            return [row for row in rows if row is not None and row["state"] == "active"
                    and (row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)
                    and wanted(cast(str, row["text"]))]

    def _history_statements(
        self, scope: ScopeV1, wanted: Callable[[str, str], bool] | None = None,
    ) -> list[tuple[str, str]]:
        """Each memory id with the statement of every version of it that History shows: each
        memory not erased, every version whose content is readable (``p_ver``), but those it
        redacts (``publication/history``: at or before an ``erase`` version, or before a
        forget's rewording). A memory the list or Search hide behind a forget's names is still
        shown there by its id. With ``wanted`` (a memory's id and a version's statement), only
        the versions it wants are read for readability, so a long history is read once."""
        writer = self._writer
        found: list[tuple[str, str]] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for listed in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                                    scope_id=scope.scope_id)):
                if listed["lifecycle_state"] == "erased":
                    continue
                head = writer.get_row("revision", listed["current_revision_id"])
                if head is None:
                    continue
                memory_id = cast(str, listed["object_id"])
                chain = [head] if head["version"] <= 1 else list(
                    txn.pages(RevisionRows(memory_id=memory_id)))
                by_version = {row["version"]: row for row in chain}
                erased = max((row["version"] for row in chain if row["op"] == "erase"),
                             default=0)
                reworded = max((row["version"] for row in chain if row["op"] == "requote"
                                and (earlier := by_version.get(row["version"] - 1)) is not None
                                and earlier["snapshot"]["statement_digest"]
                                != row["snapshot"]["statement_digest"]), default=0)
                for row in chain:
                    if row["version"] <= erased or row["version"] < reworded:
                        continue
                    if wanted is not None and not wanted(
                            memory_id, cast(str, row["snapshot"]["statement"])):
                        continue
                    snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
                    if read.p_ver(snapshot):
                        found.append((memory_id, snapshot.statement))
        return list(dict.fromkeys(found))

    def _left_reworded(self, scope: ScopeV1, reworded: Sequence[tuple[str, str]],
                       read: Set[str] = frozenset()) -> bool:
        """Whether a value a rewording left out with the words naming it as replaced (a contrast
        tail, a clause saying it no longer holds, a place left, `replaced_values`) is still
        readable: a current memory's statement, or a readable byte of the Evidence ``read``,
        shows it, a number or code whole or by one of its forms (`code_forms`: "0471" is no
        part of "020 7946 0471"). ``reworded`` holds each memory's
        statement before and after ("The user's locker code is 8836 now, not 4471." and "The
        user's locker code is 8836 now."). ``read`` names the Evidence the plan withholds from
        and the Evidence the reworded memories quote. Only a name, a Han value, a code or an
        e-mail address is read: a plain word another fact may share ("bus") is not. A sentence
        that asks to forget is the request's own."""
        values = [value for old, new in reworded for value in replaced_values(old, [old])
                  if not shows(new, value) and (
                      forgotten_values(value, [value]) or code_forms(value, value)
                      or "@" in value)]
        if not values:
            return False

        def shown(text: str) -> bool:
            return any(bool(code_spans(value, text)) if is_code(value) else shows(text, value)
                       for value in values)

        if any(shown(row.statement) for row in self._memories(scope)):
            return True
        writer = self._writer
        with writer.write_scope():
            evidence = [row for evidence_id in sorted(read)
                        if (row := _evidence(writer, evidence_id)) is not None
                        and (row["scope_kind"], row["scope_id"]) == (
                            scope.scope_kind, scope.scope_id) and row["state"] == "active"]
        return any(shown(sentence) for part in evidence for piece in _unheld_pieces(part)
                   for start, end in request_sentences(piece)
                   if _ASK_VERB.match(sentence := piece[start:end]) is None
                   and not requested(sentence, complete=True))

    def _left_shown(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], facts: Sequence[str],
                    gone: Sequence[_Candidate], listed: Sequence[_Candidate],
                    taken: Sequence[str], older: Set[str] = frozenset()) -> bool:
        """Whether a confirmation left readable what it made unreadable or what its prepare
        listed as going, which Search or the list would show.

        A memory it removed or hid (``gone``), or a past one it left (a later memory replaced
        it, and the reads may hide it by the forget's names: "The user goes to Corebody Gym on
        Mondays." beside a forgotten "The user does not go to Corebody Gym anymore."), leaves
        its sentence when no byte of its quotes is withheld, no current memory still read
        quotes any of them, and a quote still shows a name, value, number or code of a memory
        the plan took (``taken``, bundles too, and the older values it removed or hid;
        `_named_values`: a statement's own, no place it is in) that the memory shows too, as
        whole words (`_shows`: no piece of a longer Han word), or shows no Latin letter where
        those values are all Latin (a Chinese quote of "The user's home is on Wutong Road."):
        "I go to Corebody Gym on Mondays." after its memory went. Such a memory is read for
        the places a memory the plan took gives after "in", "at" or "from" too
        (`_located_places`: "Corebody Gym" of "The user trains in Corebody Gym on Mondays."),
        each one it gives as a value of its own, a whole name of its statement, not as where
        it is ("The user's sister lives in Leeds." shares no value with "The user's dentist
        works in Leeds.", nor "The user's gym is Leeds Fitness.").
        An older memory (one past
        before the confirmation, ``older``, or past now) is read for the place it gives as
        where someone lives too, when a memory the plan took or a sentence it withheld gives
        that place so (`_dwelling_places`: "Brackenmoor" of "The user lives in Brackenmoor."
        beside a forgotten "The user used to live in Brackenmoor."). A memory its prepare
        listed as going (``listed``) that is still read is left when its statement shows such
        a value of the facts it forgot (``facts``, no bundle), of the sentences withheld
        (``spans``) or of the memories removed, which no readable part of their own quotes
        still shows. A quote that asks to forget is the request's own."""
        if not gone and not listed and not taken and not spans:
            return False
        writer = self._writer
        unseen = {row.memory_id for row in gone}
        current = self._memories(scope, past=True)
        present = {row.memory_id for row in self._memories(scope)} - unseen
        read = [span for row in current if row.memory_id in present for span in row.quotes]
        past = [row for row in current if row.memory_id not in present | unseen]
        words = _vocabulary([row.statement for row in (*current, *gone)])
        olders = {*(row.memory_id for row in past), *(unseen & older)}
        dwelling = {place for text in (*taken, *self._quote_texts(list(spans))) if text
                    for place in _dwelling_places(text)}
        for row in (*gone, *past) if taken or dwelling else ():
            texts = [text for text in self._quote_texts(row.quotes) if text]
            if not texts or any(_overlaps(span, read) for span in row.quotes) or any(
                    _ASK_VERB.match(text) is not None or requested(text, complete=True)
                    for text in texts):
                continue
            with writer.write_scope():
                if not all(self._unheld(span, whole=True) for span in row.quotes):
                    continue
            # A place is read only as a whole name of the memory's own, never as a word of a
            # longer one ("Leeds" of "The user's gym is Leeds Fitness.").
            whole = {run for found in forgotten_values(row.statement, [row.statement])
                     if (run := _untitled(found))}
            values = {value for fact in taken
                      for value in _named_values([row.statement, *texts], fact)} | {
                place for fact in taken for place in _located_places(fact)
                if place in whole
                and any(_shows(place, part, words) for part in (row.statement, *texts))
                and _own_values(row.statement, [place])} | (
                _dwelling_places(row.statement) & dwelling if row.memory_id in olders
                else set[str]())
            if any(_value_shown(value, text, words) for value in values for text in texts) or (
                    values and all(value.isascii() for value in values)
                    and not any(_LATIN_LETTER.search(text) for text in texts)):
                return True
        if not listed:
            return False
        kept = {row.memory_id for row in current}
        sources = [*facts, *(text for text in self._quote_texts(list(spans)) if text)]
        # A memory removed with part of its quotes still readable (a rewording that was not
        # written) forgot none of what those parts show: "翠竹" of "The user moved from 莲塘 to
        # 翠竹 last year." over "我去年从莲塘搬到了翠竹" with "从莲塘" withheld.
        removed = [(row.statement, self._quote_pieces(row.quotes)) for row in gone
                   if row.memory_id not in kept]
        return any(_value_shown(value, row.statement, words) for row in listed
                   for source in sources
                   for value in _named_values([row.statement], source)) or any(
            _value_shown(value, row.statement, words) for row in listed
            for statement, pieces in removed
            for value in _named_values([row.statement], statement)
            if not any(_value_shown(value, piece, words) for piece in pieces))

    def _left_told(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                   facts: Sequence[str]) -> bool:
        """Whether a confirmed plan left readable what it said it forgets: one of its
        sentences (``spans``) with no byte withheld (the parts other memories quote may stay,
        never the whole sentence), or a current memory that still names a name, value or
        number of a fact it forgot (``facts``) as not, or no longer, the case, in its
        statement or in a readable part of a quote (`_names_forgotten`, `_contrast_spans`),
        as its prepare reads them, or a readable sentence of the scope's messages that does
        ("We moved from Thistle Road to Saffron Avenue."), which Search would find. A
        sentence that asks to forget is the request's own and is not read."""
        writer = self._writer
        with writer.write_scope():
            if any(self._unheld(span, whole=True) for span in spans):
                return True
        if not facts:
            return False
        for row in self._memories(scope):
            if any(_names_forgotten(row.statement, fact) for fact in facts):
                return True
            parts = [part for quote, text in zip(row.quotes, self._quote_texts(row.quotes),
                                                 strict=True) if text
                     for fact in facts for part in _contrast_spans(quote, text, [fact],
                                                                   fact=fact)]
            with writer.write_scope():
                if any(self._unheld(part) for part in parts):
                    return True
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            evidence = [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                        if row["state"] == "active"]
        return any(
            _names_forgotten(text, fact) for part in evidence
            for _, text in self._readable(part)
            if _ASK_VERB.match(text) is None and not requested(text, complete=True)
            for fact in facts)

    def _unheld(self, span: QuoteSpanV1, *, whole: bool = False) -> bool:
        """Whether a byte of a span is readable: its Evidence is active and no withheld range
        covers it whole; with ``whole``, whether every byte is: no withheld range meets it
        (under the Writer scope)."""
        row = _evidence(self._writer, span.evidence_id)
        if row is None or row["state"] != "active":
            return False
        held = [(cast(int, part["byte_start"]), cast(int, part["byte_end"]))
                for part in row["withheld_spans"]]
        if whole:
            return not any(low < span.byte_end and span.byte_start < high for low, high in held)
        return not _covered(span.byte_start, span.byte_end, held)

    def _planned_seed(self, targets: Sequence[ForgetStatementTargetV1]) -> ForgetSeedV1 | None:
        """A plan's sentences' tombstone when none of its memories withheld them: the first
        planned head's statement and vector, a statement of the fact the plan bound."""
        writer = self._writer
        with writer.write_scope():
            for target in targets:
                head = writer.get_row("revision", target.expected_revision_id)
                if head is None:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if snapshot.embedding_space and any(snapshot.embedding):
                    return ForgetSeedV1(statement=canonical_statement(snapshot.statement),
                                        embedding=list(snapshot.embedding),
                                        embedding_space=snapshot.embedding_space)
        return None

    def _target_quotes(self, targets: Sequence[ForgetStatementTargetV1]) -> list[QuoteSpanV1]:
        """The quotes of the targets' current heads, read before they are forgotten."""
        found: list[QuoteSpanV1] = []
        writer = self._writer
        with writer.write_scope():
            for target in targets:
                item = writer.get_row("item", target.memory_id)
                head = None if item is None else writer.get_row(
                    "revision", item["current_revision_id"])
                if head is not None:
                    found += MemorySnapshotV2.model_validate(head["snapshot"]).quote_spans
        return found


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    _HAN_RUN,
    _NOT_VALUES,
    _PLACE_TITLE,
    _REQUESTS,
    _WHEN,
    DENSE_FLOOR,
    StatementConfirmed,
    Within,
    _asked_of,
    _Candidate,
    _contrast_spans,
    _covered,
    _Entry,
    _evidence,
    _evidence_pages,
    _head_tie,
    _named_at,
    _named_values,
    _names_forgotten,
    _note_ran,
    _old_parts,
    _overlaps,
    _own_values,
    _Ran,
    _ran_here,
    _read_once,
    _requesting,
    _restates,
    _shows,
    _Since,
    _Stone,
    _unheld_pieces,
    _untitled,
    _value_shown,
    _vocabulary,
    _words,
)

_LEFT: Final = ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")
"""The last outcome of a confirmation that left readable something it forgot (`_checked`)."""


def _search_asked(text: str) -> tuple[str, ...]:
    """What a text, read as one user message, asks to forget, as Search's request finder reads
    it (``api/bench_search._asked``)."""
    return tuple(asked_part(statement) for statement in requested(text, complete=True))


def _search_reach(sentence: str) -> int | None:
    """Where the request of a request sentence ends, as Search reads it (``api/bench_search.
    _reach``)."""
    return request_reach(sentence, complete=True)


def _search_pieces(part: Mapping[str, object]) -> list[str]:
    """The pieces of an Evidence part's text that Search delivers: its readable pieces
    (`_unheld_pieces`), less the words of a forget request a user's part makes, which an agent
    read withholds as Search reads them (``core/recall_agent.request_ranges``, gated by
    ``may_request``): a forget request no finder reads stays delivered, and read."""
    text = cast(str, part["text"])
    if part["role"] == "assistant" or not may_request(text):
        return _unheld_pieces(part)
    ranges, _ = request_ranges(text, _search_asked, _search_reach)
    return _unheld_pieces(part, ranges)


_SQUEEZE: Final = re.compile("[\\s\\-·•.]")
"""What a code may be written apart with, left out of a text before a probe reads it."""


_FIGURED: Final = re.compile("\\d|[一二两三四五六七八九十百千万]")
"""What every text showing a date or an amount holds (`forget_left.value_shown`): a digit, or a
Han numeral."""


def _folded(text: str) -> str:
    """A text in any case, its curly apostrophes straight, as `_probe` reads it."""
    return text.casefold().replace("’", "'")


def _han_pieces(text: str) -> list[str]:
    """Every piece of two to sixteen characters of a text's Han runs: a Han name a request
    gives may be any piece of a run of a text the forget took (a firm inside "the user works at
    the firm" written as one run)."""
    return [run[start:end] for run in _HAN_RUN.findall(text) for start in range(len(run))
            for end in range(start + 2, min(len(run), start + 16) + 1)]


def _probe(value: str) -> str:
    """Characters every text showing ``value`` holds in any case (`_folded`), its spaces,
    hyphens and dots aside (`_SQUEEZE`): a code's last four (each of its forms ends with them),
    an e-mail address whole, a name's first word, a Han value's first character; none for a
    date or an amount (`forget_left.date_or_amount`), which another text may write in another
    form: a text holding a digit or a Han numeral (`_FIGURED`) is read for it."""
    folded = _folded(value)
    if "@" in folded:
        return folded
    if date_or_amount(value):
        return ""
    squeezed = _SQUEEZE.sub("", folded)
    if any(char.isdigit() for char in squeezed):
        return squeezed[-4:]
    han = next((char for char in folded if "㐀" <= char <= "鿿"), None)
    return han if han is not None else folded.split()[0]


_DWELLS: Final = (
    r"\b(?:(?:live[sd]?|living|reside[sd]?|residing|stay(?:s|ed|ing)?|grew\s+up|born|based|"
    r"located|move[sd]?|moving)(?:\s+back)?\s+(?:in|at|on|to|into|from|near)"
    rf"|(?:is|are|was|were|comes?|came)\s+from)\s+(?:the\s+)?{_PLACE_TITLE}{{value}}")
"""A place given as where someone lives, stays or comes from ("lives in Brackenmoor", "used to
live in Brackenmoor", "moved to Ostrava", "lives at St. Ives Lane")."""


def _dwelling_places(statement: str) -> set[str]:
    """The places a statement gives as where someone lives, stays or comes from (`_DWELLS`):
    "Brackenmoor" of "The user lives in Brackenmoor." and of "The user used to live in
    Brackenmoor.", "Ives Lane" of "The user's sister lives at St. Ives Lane."."""
    return {value for found in forgotten_values(statement, [statement])
            if (value := _untitled(found))
            and re.search(_DWELLS.format(value=re.escape(value)), statement, re.IGNORECASE)}


def _located_places(statement: str) -> set[str]:
    """The places a statement gives after "in", "at" or "from" ("Corebody Gym" of "The user
    trains in Corebody Gym on Mondays.", "Xuhui" of "... at a club in Xuhui."), each without
    its title; no day or month."""
    return {value for found in forgotten_values(statement, [statement])
            if (value := _untitled(found)) and value.casefold() not in _NOT_VALUES
            and value.casefold().removesuffix("s") not in _WHEN and re.search(
                rf"\b(?:in|at|from)\s+(?:the\s+)?{_PLACE_TITLE}{re.escape(value)}", statement,
                re.IGNORECASE)}


def _shares_taken(statement: str, took: Sequence[str]) -> bool:
    """Whether an older memory's statement and what a plan took (``took``: the statements it
    forgot and the sentences it withheld) share a name, value, number or code: one of theirs
    the statement shows (`_named_values`), or one of the statement's own or a place it gives
    as where someone lives (`_dwelling_places`) that they show (`_value_shown`). "The user's
    locker code is 4471." beside a withheld "My locker code is 4471." and "The user lives in
    莲塘." beside a withheld "我在莲塘住。" share one; "The user lives in Haidian District,
    Beijing." beside a forgotten "The user moved to Xihu District, Hangzhou last month." shares
    none, and so does "The user's GP is Dr. Moran." beside a forgotten "The user's dentist is
    Dr. Lee.": a title is no name."""
    own = _named_values([statement], statement) | _dwelling_places(statement)
    return any(_named_values([statement], text)
               or any(_value_shown(value, text) for value in own) for text in took)


_ASK_VERB: Final = re.compile(
    r"\s*(?:please\s+)?(?:forget|delete|erase|remove)(?:\s+about)?\s+"
    r"|\s*请?(?:忘掉|忘记|删掉|删除)", re.IGNORECASE)
"""The words a request opens with that ask to forget what follows."""


_LATIN_LETTER: Final = re.compile(r"[A-Za-z]")
