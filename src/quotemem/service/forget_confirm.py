"""Forget by statement: the confirmation and the check of what is left readable."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import replace
from functools import partial
from typing import Any, Final, cast

from quotemem.api.bench_search import add_parsed
from quotemem.api.memory_forget import (
    SPELLING_HELP,
    ForgetStatementAffectedV1,
    ForgetStatementOutcomeV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementRequestV1,
)
from quotemem.core import privacy_epoch
from quotemem.core.controls import STONE_PURPOSE, ForgetRewordPlanV1
from quotemem.core.entities import NAME, MemorySnapshotV2, QuoteSpanV1, given_naming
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
    given_request,
    name_forms,
    nickname_request,
    quote_tie_conflict,
    tied_name,
    told_tie,
)
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES, MAX_FORGET_STATEMENT_CHARS, tells_once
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
from quotemem.core.forget_state import INTENT_TTL_MS, ForgetIntentV1, ForgetRewordV1, ForgetSeedV1
from quotemem.core.forgotten_names import occurrences
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, integrity_digest
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import (
    ParsedRange,
    content_terms,
    may_request,
    parsed_ranges,
    request_ranges,
    request_sentences,
)
from quotemem.core.relearn import relearned
from quotemem.core.statement import canonical_statement, name_norm
from quotemem.core.vector_score import cosine
from quotemem.core.written_names import latin_words, name_words, near_either, near_spelling
from quotemem.forget.substitute import deletes_span
from quotemem.forget_kernel import parity
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.forget_kernel.matcher import MIN_DIGITS
from quotemem.forget_kernel.needles import text_values
from quotemem.forget_kernel.parity import Reader
from quotemem.forget_kernel.views import SEPARATOR, View, digits_text
from quotemem.forget_kernel.views import apply as value_views
from quotemem.ingestion.forget_requests import (
    asked_part,
    old_value,
    request_reach,
    requested,
    whole_referent,
)
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_evidence import original_evidence, readable_pieces
from quotemem.service.forget_evidence import unheld_pieces as _unheld_pieces
from quotemem.service.forget_hooks import HOOKS as HOOKS
from quotemem.service.forget_hooks import (
    RemainRef,
    SpanRef,
    VerdictInput,
    applied,
    applied_remains,
    facts_of,
    lost_memories,
    plan_for,
    verdict,
    verdict_wanted,
)
from quotemem.service.forget_sequence import WriterStore, apply_plan, arm_in_turn
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_admission import DENSE_FLOOR, masked_forgotten
from quotemem.store.forget_ledger import (
    PlanReceiptV1,
    StatementAffectedReceiptV1,
    StatementOutcomeReceiptV1,
    StatementPlanReceiptV1,
    StatementRemainReceiptV1,
    ledger_of,
)
from quotemem.store.forget_run import ForgetOutcome, admitted_worker, untrimmed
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


def _kept_lost(ties: Set[str], report: StatementConfirmed,
               partial: Set[str] = frozenset()) -> StatementConfirmed:
    """Name every lost neighbour, even when another check already vetoed the plan."""
    lost = _unavailable(report.affected) & ties
    taken = {row.memory_id for row in report.outcomes if row.memory_id is not None
             and row.memory_id in partial and row.outcome == "verified"}
    reported = {row.row_ref for row in (*report.remains, *applied_remains())
                if row.surface == Surface.MEMORY_HEAD.value}
    applied(lost_memories((report.lost | taken) - reported))
    if not lost and not applied_remains():
        return report
    remains = tuple(dict.fromkeys((*report.remains, *applied_remains())))
    named = {row.row_ref for row in remains if row.surface == Surface.MEMORY_HEAD.value}
    missing = tuple(RemainRef(Surface.MEMORY_HEAD.value, memory_id, PublicRemainKind.BUNDLED.value)
                    for memory_id in sorted(lost - named))
    outcomes = report.outcomes
    if _verified_outcomes(outcomes):
        outcomes = (*outcomes, _LEFT)
    return replace(report, outcomes=outcomes, remains=(*remains, *missing))


def _entities(snapshot: MemorySnapshotV2) -> frozenset[str]:
    """The entities a head is about, the user's own left out."""
    return frozenset({snapshot.entity_id, *snapshot.about_entity_ids}) - {"", "user"}


def _verified_outcomes(outcomes: Sequence[ForgetStatementOutcomeV1]) -> bool:
    """Whether every outcome clears the confirmation."""
    return all(row.outcome in ("verified", "forgotten_earlier") for row in outcomes)


def _sentences(spans: Iterable[QuoteSpanV1]) -> int:
    """How many sentences ``spans`` are, each counted once: spans of one message whose byte
    ranges overlap are one sentence (two targets quoting one sentence, or a quote inside a
    sentence the plan lists), so a sentence several forgets withhold is counted once."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    for span in spans:
        ranges.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    count = 0
    for found in ranges.values():
        end: int | None = None
        for low, high in sorted(found):
            if end is None or low >= end:
                count, end = count + 1, high
            else:
                end = max(end, high)
    return count


class StatementConfirm(StatementForgetBase):
    """The confirmation of a forget by statement and its report."""

    def _written_match(self, entity: str) -> list[str]:
        """Only the still readable spelling of a surviving independently held fact."""
        from quotemem.core.written_names import written_name
        from quotemem.identity.records import IdentityFieldsV1

        row = self._writer.get_row("entity", entity)
        if row is None or not row.get("identity"):
            return []
        record = IdentityFieldsV1.model_validate(row["identity"])
        for span in record.as_written:
            quote = QuoteSpanV1(evidence_id=span.evidence_id, byte_start=span.byte_start,
                                byte_end=span.byte_end)
            if not self._unheld(quote, whole=True):
                continue
            (word,) = self._quote_texts([quote])
            if word and (name := written_name(word)):
                return [name]
        return []

    def match_key(self, scope: ScopeV1, session: str, plan: str, memory: str,
                  ) -> ContentBindingDigest:
        """Bind the question to one scope, session and immutable surviving head."""
        item = self._writer.get_row("item", memory)
        if item is None or (item["scope_kind"], item["scope_id"]) != (
                scope.scope_kind, scope.scope_id):
            raise QuoteMemError("operation_conflict", "The possible match is unavailable")
        return self._writer.bind_content("identity-match", [
            scope.scope_kind, scope.scope_id, session, plan, memory, item["current_revision_id"]])

    def _possible_people(
        self, scope: ScopeV1, bound: Set[str], targets: set[str], *, naming: bool,
    ) -> dict[str, str]:
        """Other bearers that may still need a separate decision after this forget."""
        from quotemem.core.entities import USER
        from quotemem.identity.records import IdentityFieldsV1

        heads = self._current_heads(scope)
        anchors = {entity for head in heads.values() for entity in head.anchors} - {USER}
        matched: dict[str, set[str]] = {}
        for entity in anchors:
            row = self._writer.get_row("entity", entity)
            if row is None or not row.get("identity"):
                continue
            record = IdentityFieldsV1.model_validate(row["identity"])
            for other in record.possible_links() & anchors:
                matched.setdefault(entity, set()).add(other)
                matched.setdefault(other, set()).add(entity)
        if not matched:
            return {}
        people, _ = self._people(heads)
        asked = set(bound) | {entity for entity, ids in people.items()
                              if ids and (set(ids) <= targets or naming and ids & targets)}
        others = {other for who in asked for other in matched.get(who, ())} - set(asked)
        # A single reply may authorize only one unambiguous bearer. Ask once per bearer.
        questions: dict[str, str] = {}
        for key, head in sorted(heads.items()):
            for entity in others.intersection(head.anchors):
                if set(head.anchors) - {USER} == {entity}:
                    questions[entity] = key
                else:
                    questions.setdefault(entity, key)
        return {key: entity for entity, key in questions.items()}

    @staticmethod
    def _asked_spellings(statement: str) -> set[str]:
        """What the request names directly, even for an evidence-only target."""
        given = given_request(statement)
        if given and given.given:
            return {given.given}
        whole = whole_referent(statement)
        return {whole[1]} if whole and whole[0] == NAME else set()

    def _spelling_evidence(
        self, scope: ScopeV1, names: Set[str], corrections: Set[str], *, unmatched: bool = False,
    ) -> dict[str, list[str]]:
        """Read spellings Search still exposes, even when an Add admitted no fact.

        A name with its own bearer has an identity decision. Only the recorded
        possible links can reopen that decision. A word in unassigned evidence
        is a question only and never an input to a plan.
        """
        if not names:
            return {}
        owned = {name_norm(name) for group in _readable_names(
            self._current_heads(scope)).values() for name in group}
        names = {name for name in names if name_norm(name) not in owned}
        if not names and not corrections:
            return {}
        latin = {word for name in names for word in latin_words(name)}
        # A request for a spelling itself may get no target even though
        # the source says it and a nearby name owns the memory.
        if unmatched:
            corrections = corrections | {word for word in latin
                                         if any(near_spelling(word, name) for name in owned)}
        han = {name for name in names if 2 <= len(name) <= 4 and _han(name)}
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)
        found: dict[str, list[str]] = {}
        for part in self._scope_evidence(scope, lambda _: True):
            ranges = parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))
            matches: set[str] = set()
            for piece in _search_pieces(part, ranges):
                matches.update(word for word in name_words(piece)
                               if any(near_spelling(word, name) for name in latin))
                # Han names can abut the next word. Keep the family name and
                # width fixed and allow one differing character in the given name.
                for name in han:
                    for run in _HAN_RUN.findall(piece):
                        for start, char in enumerate(run):
                            if char != name[0]:
                                continue
                            word = run[start:start + len(name)]
                            if len(word) == len(name) and sum(
                                    a != b for a, b in zip(name, word, strict=True)) == 1:
                                matches.add(word)
                matches.update(name for name in corrections if occurrences(name, piece))
            if unclaimed := sorted(word for word in matches
                                   if word in corrections or name_norm(word) not in owned):
                found[str(part["object_id"])] = unclaimed
        return found

    def readable_spellings(
        self, scope: ScopeV1, statement: str, *, unmatched: bool = False,
    ) -> list[str]:
        """Rebuild a chat question from visible text without retaining names in a receipt."""
        asked = self._asked_spellings(statement) or set(name_words(statement))
        alternatives = self._open_renames(scope, asked)
        if not unmatched:
            # The surviving end of a possible link may have an ordinary
            # naming row. Re-read it only for an already incomplete result.
            for group in _readable_names(self._current_heads(scope)).values():
                alternatives.update(name for name in group
                                    if any(near_either(name, word) for word in asked))
        evidence = self._spelling_evidence(scope, asked, alternatives, unmatched=unmatched)
        return sorted({word for row in evidence.values() for word in row})

    def _held_left(self, scope: ScopeV1,
                   before: Mapping[str, MemorySnapshotV2]) -> list[_Candidate]:
        """The current memories an ``agent`` Add held apart from someone or something a forget
        took as a whole (`_held_with`): ``before`` holds the current memories' heads before the
        forget, and every memory about that one is gone since. A confirmation that leaves one
        answers ``incomplete``, never ``verified``; the in-chat forget takes them after its
        cascade. A name request reads none: the spelling goes as the name does."""
        heads = self._current_heads(scope)
        people, _named = self._people(heads)
        people_before, _named_before = self._people(before)
        gone = {entity for entity, ids in people_before.items() if ids and not people.get(entity)}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people), gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def memory_swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, user_id: str,
        session_id: str, intent_key: str, outcome: ForgetOutcome,
    ) -> tuple[SpanRef, ...]:
        """Check, after a complete forget by memory id, what was stored after its prepare read
        the scope against the tombstones it enforces, as an Add's own check judges what it
        stored (`_swept`), and forget what restates one; the forget's receipt is returned
        only after this. Its read point is the commit its prepare kept
        (`remember_memory_plan`), else the time and ``erase_epoch`` its intent was issued at;
        its tombstones are those its run named and those stating a statement its plan kept
        the digest of, each from the forget's admission. A repeated confirmation checks
        again: the finished forget names no tombstone then, so it also takes those the
        forget's run created (`_earlier_stones`), which a plan kept without digests (an
        entry evicted or cut short) still finds. Return only the short numbers the
        receipt check found belonged to other facts, for the kernel's kept reads.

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
            return ()
        stones = self._stones(scope, times)
        _, _, entries = self._swept(scope, authorize, user_id=user_id, session_id=session_id,
                                    since=since, stones=stones)
        if not stones:
            return ()
        # Either scan can miss a bare name or number. Check readable sentences
        # once more, including those stored before prepare. Never send a request
        # or a withheld range, or reopen a sentence already judged and kept.
        kept = {_key(span) for plan in self._kept_plan(scope, self._memory_plan(intent_key))
                for span in plan.spans}
        matches = _value_test([stone.statement for stone in stones])
        parsed = add_parsed(writer, scope, writer.bind_content)
        sentences: list[tuple[QuoteSpanV1, str]] = []
        for part in self._scope_evidence(scope, matches):
            ranges = parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))
            for base, piece in readable_pieces(part, _request_cuts(part, ranges)):
                for start, end in request_sentences(piece):
                    text = piece[start:end]
                    if matches(text):
                        first = base + len(piece[:start].encode())
                        span = QuoteSpanV1(evidence_id=str(part["object_id"]), byte_start=first,
                                           byte_end=first + len(text.encode()))
                        if _key(span) not in kept:
                            sentences.append((span, text))
        cleared: list[SpanRef] = []
        asked = False
        for stone in stones:
            statement = stone.statement
            terms = content_terms(statement)
            judged = {_key(entry[0]) for entry, text, unit, space, when in entries
                      if not isinstance(entry, _Candidate) and (
                          _restates(text, [terms, *stone.facts]) or _close(stone, unit, space)
                          or relearned(when, stone.forgotten()))}
            mentions = _value_test([statement])
            pending = [(span, text) for span, text in sentences
                       if _key(span) not in judged and mentions(text)]
            if not pending:
                continue
            answers = None
            texts = [text for _, text in pending[:MAX_FORGET_CANDIDATES]]
            if not asked and all(len(text) <= MAX_FORGET_STATEMENT_CHARS for text in texts):
                masked = masked_forgotten(statement, texts, (other.statement for other in stones))
                answers = tells_once(masked, texts, self._pick_sender(once=True))
                asked = True
            for i, (span, text) in enumerate(pending):
                if answers is None or i >= len(answers) or answers[i]:
                    applied([RemainRef(Surface.EVIDENCE.value, span.evidence_id,
                                       PublicRemainKind.UNCHECKED.value)])
                elif len(stones) == 1:
                    cleared.extend(_kept_numbers(statement, span, text))
        return tuple(cleared)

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
        otherwise its clock and ``erase_epoch`` (``_Since``). Its tombstones are those its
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
                        if (row := original_evidence(writer, evidence_id)) is not None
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
        *, recheck: bool = False,
    ) -> StatementConfirmed:
        """Forget every target in order and replay its settled verdict for 24 hours.

        A complete forget (``agent`` mode) reports everything it changed: every
        memory readable before the confirmation and not after it, a candidate the plan kept in
        ``affected`` (the prepare listed it beforehand) and any other in ``forgotten``.

        The kept-value sweep can request a single recheck of its completed work.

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
        ledger = ledger_of(self._writer, self._clock)

        def replay() -> StatementConfirmed | None:
            receipt = ledger.statement_receipt(scope.scope_id, request.plan_binding)
            if receipt is None or (statement := receipt.statement) is None:
                return None
            if recheck and statement.recheck_verified is None:
                return None
            swept = statement.recheck_verified is True
            return StatementConfirmed(
                tuple(ForgetStatementOutcomeV1(
                    memory_id=row.memory_id, outcome=row.outcome, withheld_spans=row.withheld_spans,
                    controller_run_id=row.controller_run_id, receipt_ref=row.receipt_ref,
                ) for row in statement.outcomes if not swept or row.outcome != _LEFT.outcome),
                receipt.taken if statement.reports_counts else None,
                receipt.withheld if statement.reports_counts else None,
                tuple(ForgetStatementAffectedV1(memory_id=row.memory_id, effect=row.effect)
                      for row in statement.affected),
                () if swept else tuple(RemainRef(row.surface, row.row_ref, row.kind, row.count)
                                       for row in statement.remains),
            )

        def keep_receipt(report: StatementConfirmed) -> StatementConfirmed:
            if not recheck:
                self._keep_confirm_receipt(scope, request, report)
                return report
            previous = ledger.statement_receipt(scope.scope_id, request.plan_binding)
            if previous is not None and previous.statement is not None:
                lost = tuple(RemainRef(row.surface, row.row_ref, row.kind, row.count)
                             for row in previous.statement.remains
                             if row.kind == PublicRemainKind.BUNDLED.value)
                if lost:
                    report = replace(report, outcomes=(*report.outcomes, _LEFT)
                                     if _verified_outcomes(report.outcomes) else report.outcomes,
                                     remains=tuple(dict.fromkeys((*report.remains, *lost))))
            verified = _verified_outcomes(report.outcomes)
            if verified and (HOOKS.verdict_veto or HOOKS.verdict_authority):
                checked = verdict(
                    VerdictInput("agent_rechecked", "statement", None, None, ()), True)
                if not checked.clear:
                    report = replace(report, outcomes=(*report.outcomes, _LEFT),
                                     remains=checked.remains)
                    verified = False
            ledger.record_statement_recheck(scope.scope_id, request.plan_binding, verified=verified)
            return report

        if (previous := replay()) is not None:
            return previous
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
                _ran_here() as ran, _requesting(self._request_tags(scope, request)), \
                untrimmed() as left_untrimmed:
            if (previous := replay()) is not None:
                return previous
            if HOOKS.plan_executor and (plan := plan_for(
                    scope.scope_id, f"{request.client_session_id}:{request.request_id}")):
                from quotemem.service.forget_statement import StatementForget

                report = StatementConfirmed(apply_plan(
                    cast(StatementForget, self), scope, lambda: grant,
                    request.client_session_id, plan))
                return keep_receipt(report)
            pending_matches = self._possible_people(
                scope, record.bound_people | record.held_due, set(record.listed),
                naming=record.name_asked
            ) if record is not None else {}
            if pending_matches:
                # The explicit statement route also supports stores without the optional
                # arm hook. Keep the same one-shot receipt for their follow-up answers.
                pending_plan = ledger.plan(scope.scope_id, request.plan_binding)
                if (pending_plan is not None and pending_plan.arm_seq is None
                        and pending_plan.ended_at is None):
                    ledger.arm(scope.scope_id, request.plan_binding, seq=self._commit_seq(),
                               epoch=self._epoch(scope))
            ties = self._kept_ties(scope, request, record) if (
                record is not None and record.held) else frozenset[str]()
            with _read_once():
                report = self._confirm_report(scope, grant, request, ran)
            if record is not None and record.held and _verified_outcomes(report.outcomes):
                report = self._take_unseen(scope, grant, request, record, report, keep=ties)
            done = _verified_outcomes(report.outcomes)
            if verdict_wanted("statement_confirm") and done:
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
                    done = False
            if done and left_untrimmed:
                # A refused dependents batch left these unreadable: not what the prepare listed.
                report = replace(report, outcomes=(*report.outcomes, _LEFT),
                                 remains=(*(report.remains or ()), *left_untrimmed))
                done = False
            if done and record is not None and record.held:
                affected = {row.memory_id for row in report.affected}
                hidden = (*(self._hidden_untaken(scope, record, affected)
                            if not request.targets else ()),
                          *self._withheld_untaken(scope, request.spans, record.listed | affected),
                          *self._missing_reword_support(scope, record.rewordings))
                if hidden:
                    report = replace(report, outcomes=(*report.outcomes, _LEFT),
                                     remains=(*(report.remains or ()), *hidden))
            if pending_matches:
                survivors = self._current_heads(scope)
                for memory_id, entity in pending_matches.items():
                    if memory_id in survivors and entity in survivors[memory_id].anchors:
                        names = sorted({entry.name for head in survivors.values()
                                        for entry in head.naming if entry.entity_id == entity})
                        names = self._written_match(entity) or names
                        match = ForgetStatementOutcomeV1(
                            memory_id=memory_id, outcome="left_readable", possible_matches=names,
                            message=SPELLING_HELP,
                            match_key=self.match_key(scope, request.client_session_id,
                                                     request.plan_binding, memory_id))
                        report = replace(report, outcomes=(*report.outcomes, match))
            if record is not None and record.held:
                report = _kept_lost(ties, report, record.part_marked)
            self._record_confirmed(scope, request, report)
            return keep_receipt(report)

    def _keep_confirm_receipt(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, report: StatementConfirmed,
    ) -> None:
        """Keep the verdict and its dispositions with the armed statement plan."""
        from quotemem.service.forget import _answer_remains

        ledger = ledger_of(self._writer, self._clock)
        plan = ledger.plan(scope.scope_id, request.plan_binding)
        if plan is None or plan.arm_seq is None:
            return
        verified = _verified_outcomes(report.outcomes)
        remains = [] if verified else _answer_remains(report.remains or applied_remains())
        ledger.finish(
            scope.scope_id, request.plan_binding, verified=verified,
            incomplete=None if verified else "restated", receipt=PlanReceiptV1(
                taken=report.forgotten or 0, withheld=report.withheld or 0, remains=len(remains),
                statement=StatementPlanReceiptV1(
                    outcomes=[StatementOutcomeReceiptV1(
                        memory_id=row.memory_id, outcome=row.outcome,
                        withheld_spans=row.withheld_spans, controller_run_id=row.controller_run_id,
                        receipt_ref=row.receipt_ref,
                    ) for row in report.outcomes],
                    affected=[StatementAffectedReceiptV1(memory_id=row.memory_id, effect=row.effect)
                              for row in report.affected],
                    remains=[StatementRemainReceiptV1(
                        surface=row.surface, row_ref=row.row_ref, kind=row.kind, count=row.count,
                    ) for row in remains],
                    reports_counts=report.forgotten is not None,
                    request_digest=integrity_digest(request.model_dump(mode="json"))
                    if plan.request_key is not None else None,
                ),
            ),
        )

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
        verified = _verified_outcomes(report.outcomes)
        self._record_handled(
            scope, entry.request, statement="forgotten" if verified else None,
            forgotten=report.forgotten or 0, withheld=report.restated or 0)

    def _confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        ran: _Ran,
    ) -> StatementConfirmed:
        """`confirm_report` in the scope's erasure turn, its plan's binding checked; ``ran``
        collects the forgets it runs."""
        states = [self._state(scope, target)[0] for target in request.targets]
        has_pending = "pending" in states
        all_pending = bool(states) and all(state == "pending" for state in states)
        writer = self._writer
        with writer.write_scope():
            carry = [span for span in request.spans if not self._forget_withheld(span)]
        if (has_pending or carry) and self._clock() >= request.expires_at:
            if request.span_intent is not None:
                # The prepared forget of the sentences keeps only its binding now.
                self._owner.expire_intent(request.span_intent)
            raise QuoteMemError("intent_expired", "The statement plan expired")
        complete = self._complete()
        record = self._planned(scope, request.plan_binding) if complete else None
        if record is not None and not record.held and (has_pending or carry):
            # A complete plan's record (what it named and what the judge confirmed) is gone,
            # evicted by newer plans: without it the confirmation would take less than the
            # prepare named, so it refuses and the user prepares again.
            raise QuoteMemError("intent_expired", "The statement plan is no longer held")
        if all_pending:
            self._check_unchanged(scope, request)
        if (record is not None and record.held and record.read_seq is not None and all_pending and
                self._epoch(scope) == request.erase_epoch):
            carry.extend(span for span in self._prepared_claim_spans(scope, request, record)
                         if span not in carry)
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
            if record is not None and record.held and (has_pending or carry) else ()
        if wordings:
            quoted = [span for row in self._rows(scope, [
                wording.memory_id for wording in wordings]) for span in row.quotes]
            cover += [span for span in request.spans if any(
                span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
                and quote.byte_start < span.byte_end for quote in quoted)]
        # The tie names too: the cascade takes only what the prepare named (``allowed``). A
        # memory the plan rewords still gives the names it gave (as `_affected` reads them),
        # but for the others' of one about someone else too.
        namers = [*(memory_id for memory_id in planned if memory_id not in request.bundled),
                  *self._wording_namers(scope, wordings)]
        # A request for a nickname forgets the nickname alone, never the name (`_names`): the
        # request's words say so when the confirmation carries them (a bundle's), else what
        # its prepare recorded; neither saying, it is read as a request for the name, which
        # forgets more, never less.
        nick = nickname_request(request.statement) if request.statement is not None else (
            record is not None and record.held and record.nickname)
        found_names = self._names(
            scope, namers, ties=not nick, aliases=nick, every=not nick,
            person=self._asked_person(record)) if complete \
            else frozenset[tuple[str, str]]()
        # The name of an entity two people share goes only where the plan's targets about it
        # and the memories it rewords (which gave the name) are told (``within``, as its
        # prepare scoped it from the memories naming the asked tie, `_referent_namers`).
        planned_rows = self._rows(scope, sorted(planned)) if complete else []
        scoped = sorted({*planned, *(wording.memory_id for wording in wordings)})
        planned_heads = self._heads(scope, scoped) if complete else {}
        within: Within = {entity: self._sentence_scope(scope, [
            row for row in self._rows(scope, scoped) if (head := planned_heads.get(row.memory_id))
            is not None and entity in {head.entity_id, *head.about_entity_ids,
                                       *(entry.entity_id for entry in given_naming(head.naming))}])
            for entity in {entity for entity, _ in found_names} & self._ambiguous(scope)
        } if complete else {}
        names = self._forgotten_names(scope, frozenset(), found_names, uncertain=False,
                                      within=within) if complete \
            else frozenset[tuple[str, str]]()
        name_ties = self._tie_words(scope, namers) if names else {}
        # What the store records of the people the plan takes, read before they go.
        bound = record.bound_people if record is not None and record.held else frozenset[str]()
        whole_people = self._people_taken(bound, planned_heads)
        named_people = frozenset(entity for entity, _ in names) if (
            record is not None and record.held and record.name_asked and not nick
        ) else frozenset[str]()
        people = self._person_records(scope) if whole_people | named_people else {}
        # A name request can pick a project by its old name. Do not
        # expand it to the new name independently given in this same Add.
        # Keep checking every other name and the original requested values.
        plan = ledger_of(self._writer, self._clock).plan(scope.scope_id, request.plan_binding)
        if named_people and record and plan and plan.from_add:
            asked_name = self._plan_text(scope, request, record)
            for wording in wordings:
                mid = wording.memory_id
                if mid not in record.part_marked or mid not in planned_heads or not asked_name:
                    continue
                head = planned_heads[mid]
                for naming_entry in given_naming(head.naming):
                    entity, name = naming_entry.entity_id, naming_entry.name
                    if (entity in named_people and entity in people
                            and self._kind(entity) in ("project", "other")
                            and shows(wording.statement, name) and not shows(asked_name, name)
                            and any(owner == entity and shows(asked_name, old)
                                    for owner, old in names)
                            and any(shows(text, name) for text in self._quote_texts(
                                list(head.quote_spans)) if text)):
                        names = names - {(entity, name)}
                        people[entity] = replace(
                            people[entity], names=people[entity].names - {name})
        named_people = self._people_named(scope, people, named_people, request.spans)
        raw = None if request.targets or not complete else self._plan_text(scope, request, record)
        # A correction may lose its support in this very operation. Retain the
        # two ends in memory for the read-back only, never in a stored receipt.
        asked_spellings = {name for _, name in names}
        if raw:
            asked_spellings.update(self._asked_spellings(raw))
        corrections = self._open_renames(scope, asked_spellings) if not nick else set[str]()
        told_sentences = self._told_sentences(
            scope, people, whole_people, None if raw is None or (
                record is not None and record.name_asked) else self._unrecorded_name(scope, raw))
        kept = {row.memory_id for row in request.candidates} - planned
        # Every memory readable before, with its quotes: what the confirmation makes
        # unreadable must leave none of its sentences wholly readable (`_left_shown`).
        before_rows = self._memories(scope, past=True) if complete else []
        before = {row.memory_id for row in before_rows}
        current_before = {row.memory_id for row in self._memories(scope)} if complete \
            else set[str]()
        # Only a complete confirmation without a kept record compares heads for held links.
        heads_before = self._current_heads(scope) if record is not None and not record.held else {}
        # The past memories the list shows for the later ones that replaced them (`_witnesses`
        # of the past ones read above).
        witnessed = set(self._witnesses(scope, before - current_before)) if complete \
            else set[str]()
        # The user's words of the fact tombstone the bundled targets, as the plan's record
        # keeps them, embedded at most once for every check of this attempt when it keeps no
        # vector (`_plan_words`). Without their vector a bundled target's own statement is
        # tombstoned: safe, though its unrelated fact is then checked as forgotten too.
        words = privacy_epoch.memo(maxsize=1)(partial(self._plan_words, scope, request, record))
        seed = words() if request.bundled and has_pending else None
        # A request for all of who or what a name names tombstones the name too, when what
        # the plan takes or rewords shows it (`_naming_seed`), with the vector of the words.
        naming = self._naming_seed(None if record is None or not record.whole
                                   else self._plan_text(scope, request, record), [
            *told, *(head.statement for head in self._heads(
                scope, [wording.memory_id for wording in wordings]).values())], words) \
            if complete else None
        outcomes: list[ForgetStatementOutcomeV1] = []
        # The plan's sentences alone, never the targets' quotes: what the request's record keeps,
        # as an in-chat forget counts (`StatementConfirmed.restated`).
        restated = 0
        # What the forgets tombstone, read before they do: the shadow they add (`_hidden_by`).
        planned_heads = self._heads(scope, [target.memory_id for target in request.targets])
        reworded_heads = self._heads(scope, [wording.memory_id for wording in wordings])
        # What the forgets may withhold, read before they run: the targets' quotes, the plan's
        # sentences and the prepared claim's late ones (``carry``) that no forget has withheld
        # yet (`_unwithheld`); the answer counts those withheld after, each sentence once
        # (`_sentences`).
        unwithheld = self._unwithheld([
            *(quote for head in planned_heads.values() for quote in head.quote_spans),
            *request.spans, *carry])
        for target in request.targets:
            outcome = self._forget(
                scope, grant, request.client_session_id, target, restating=carry,
                seed=seed if target.memory_id in request.bundled else None,
                allowed=frozenset() if record is None else record.allowed,
                listed=None if record is None or not record.held else record.listed | planned,
                modifier=modifier, rewordings=wordings,
                asked=frozenset() if record is None else record.asked,
                name_asked=record is not None and record.name_asked, naming=naming)
            if outcome.outcome == "verified":
                # The first forgotten memory withholds the plan's sentences with its quotes; its
                # receipt counts them.
                restated += len(carry)
                carry = []
            outcomes.append(outcome)
        if carry:
            # No memory forget withheld the sentences: they are forgotten alone.
            outcomes.append(self._forget_spans(
                scope, grant, request.client_session_id, carry, intent=request.span_intent,
                seed=None if request.span_intent is not None else self._planned_seed(
                    request.targets), rewordings=wordings, naming=naming))
        elif request.spans and not request.targets:
            outcomes.append(ForgetStatementOutcomeV1(memory_id=None,
                                                     outcome="forgotten_earlier"))
        restated += sum(row.withheld_spans or 0 for row in outcomes if row.outcome == "verified")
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
        swept = self._withheld_now(swept_spans)
        restated += len(swept)
        # Each sentence once, however many forgets withheld it: a receipt counts its own
        # forget's spans, so two targets quoting one sentence both count it.
        withheld = _sentences([*self._withheld_now(unwithheld), *swept])
        if record is not None and record.held:
            # Follow current links from the plan's pinned IDs, even when the sets are empty.
            apart = self._held_due(scope, (), record.bound_people, recorded=record.held_due)[
                1] if record.bound_people or record.held_due else []
        else:
            apart = self._held_left(scope, heads_before) if heads_before else []
        # One the plan reworded without that person is what it keeps of the others.
        stated = {(wording.memory_id, wording.statement) for wording in wordings}
        held_left = any((row.memory_id, row.statement) not in stated for row in apart)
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
        unseen = (before - set(now)) | _unavailable(affected)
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
        if names and name_ties:
            listed = [row for row in listed if row.memory_id not in shown or not _kept_namesake(
                self._writer, row.revision_id, names, name_ties)]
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
        if len(planned_rows) == 1 and (mailbox := self._bound_mailbox(digests, planned_rows[0])):
            digests = frozenset({writer.bind_content(ASKED_VALUE_PURPOSE, value_key(mailbox))})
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
        told_left = self._told_left(scope, people, whole_people | named_people, told_sentences)
        if checked[-1:] != [_LEFT] and (told_left or
                people and self._person_left(scope, people, whole_people, named_people)
                or raw is not None and self._unrecorded_spans(scope, raw)):
            # A name the store itself ties to the person is still readable somewhere.
            checked.append(_LEFT)
        if record is not None and record.cut and checked[-1:] != [_LEFT]:
            # Its bound cut the plan: what it left out of the asked values' occurrences is
            # still readable, for the request's next round.
            checked.append(_LEFT)
        if unnamed and checked[-1:] != [_LEFT]:
            # A repeated confirmation that cannot name a tombstone its earlier attempt may
            # have reused leaves what restates one to the next plan of the request.
            checked.append(_LEFT)
        if seeded is not None:
            # Only other requests' forgets took a target: the user's words become this
            # confirmation's own tombstone, last, so an attempt that fails before reads the
            # same tombstones again (`_seed_words`).
            self._seed_words(scope, grant, request.client_session_id, *seeded)
        # A message still telling, or possibly telling, of someone it took is named as left.
        # The unkeyed parse retains the words but may lose the name kind.
        # Check names actually removed, including names on shared targets.
        if record is not None and record.held and not nick:
            evidence = self._spelling_evidence(scope, asked_spellings, corrections)
            if evidence:
                told_left = sorted(set(told_left) | evidence.keys())
                checked.append(ForgetStatementOutcomeV1(
                    memory_id=None, outcome="left_readable", message=SPELLING_HELP,
                    possible_matches=sorted({word for row in evidence.values() for word in row})))
        remains = tuple(RemainRef(Surface.EVIDENCE.value, message, PublicRemainKind.READABLE.value)
                        for message in told_left)
        if record is not None and record.name_asked and not nick:
            contrasts = self._namesake_left(scope, names, name_ties)
            if contrasts:
                remains = (*remains, *contrasts)
                if checked[-1:] != [_LEFT]:
                    checked.append(_LEFT)
        if record is not None and record.unchecked_sentences:
            if checked[-1:] != [_LEFT]:
                checked.append(_LEFT)
            surface = Surface.EVIDENCE.value
            remains = (*remains, RemainRef(surface, surface, PublicRemainKind.UNCHECKED.value,
                                           record.unchecked_sentences))
        # Only an Add puts the request itself into the listing's shadow.
        # A direct confirmation can keep a head with the very same name.
        if plan is not None and plan.from_add and (
                statement := self._plan_text(scope, request, record)):
            obscured = self._hidden_by_words(scope, [statement]) & before
            reported = {row.memory_id for row in affected}
            affected.extend(ForgetStatementAffectedV1(memory_id=mid, effect="unreadable")
                            for mid in sorted(obscured - reported - planned))
        if (not planned and not removed and not reworded and request.spans
                and _verified_outcomes(checked)):
            # A span receipt proves that the write ran. Check the result before settling
            # the request, including for a later Add replaying this same confirmation.
            # A kept statement may now quote only the bytes its keeper saved.
            # Compare the span with its original support, before that trimming.
            kept_rows = [row for row in before_rows if row.memory_id in now
                         and now[row.memory_id].statement == row.statement]
            left = self._span_remains(scope, raw, request.spans, kept_rows)
            if left is not None:
                remains = (*remains, *left)
                # The worker verified its byte edits only. Keep its run ID, but
                # do not attach that success to this answer or hydrate it on replay.
                checked = [row.model_copy(update={
                    "outcome": "left_readable", "receipt": None, "receipt_ref": None,
                }) for row in checked]
        losses = _other_losses(before_rows, affected, planned, whole=bool(
            record and record.whole and not record.name_asked))
        # A span-only forget can erase the head it was meant to reword.
        # There is no per-memory outcome for that loss.
        if record is not None:
            missed = {mid for mid, text in plans.items()
                      if mid not in now or now[mid].statement != text}
            losses |= record.part_marked & (unseen | missed)
        return StatementConfirmed(tuple(checked), len(removed), withheld, tuple(affected), remains,
                                  restated=restated, lost=losses)

    def _span_remains(
        self, scope: ScopeV1, asked: str | None, spans: Sequence[QuoteSpanV1],
        rows: Sequence[_Candidate],
    ) -> tuple[RemainRef, ...] | None:
        """Read back a forget that only withheld original text.

        A protected quote can leave the middle of a planned sentence readable. Also,
        cutting a property label in a correction can leave the old value beside it.
        Check that sentence alone and link the surviving value to its own memory.
        None clears the request. Hiding just the request clears nothing.
        """
        plain = old_value(asked) if asked else None
        label = _words(_old_label(plain)) if plain else None
        evidence: set[str] = set()
        memories: set[str] = set()
        independent = False
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)
        with self._writer.write_scope():
            parts = {key: original_evidence(self._writer, key)
                     for key in {span.evidence_id for span in spans}}
        for span, text in zip(spans, self._quote_texts(spans), strict=True):
            part = parts[span.evidence_id]
            if part is None or part["state"] != "active" or not text:
                continue
            # Even a clipped noun inside a request belongs to that request.
            base = part["byte_start"]
            ranges = parsed(part["request_id"]).get(part["ordinal"])
            if _covered(span.byte_start - base, span.byte_end - base, _request_cuts(part, ranges)):
                continue
            independent = True
            # A surviving name or a separate clause supports only its own fact.
            # Look for the same single assertion, quoted in full by a readable
            # memory, with a substantive part of that assertion still showing.
            pieces = self._quote_pieces([span])
            if pieces and len(clauses(text)) == 1 and any(clauses(piece) for piece in pieces):
                linked = {row.memory_id for row in rows if _overlaps(span, row.quotes)
                          and any(_words(quote) == _words(text)
                                  for quote in self._quote_texts(row.quotes))}
                if linked:
                    evidence.add(span.evidence_id)
                    memories.update(linked)
            if not label or _words(text) != label:
                continue
            # Find the sentence with its original boundaries, then read only visible bytes.
            for sentence, original in self._readable({**part, "withheld_spans": []}):
                if not _overlaps(span, [sentence]):
                    continue
                # Even when the correction was masked in full, the earlier memory
                # may still state its old code. Never count the replacement as old.
                codes = taken_codes([(original, _old_parts(original), "bundle")])
                memories.update(row.memory_id for row in rows
                                if any(shows(row.statement, code) for code in codes))
                for piece in self._quote_pieces([sentence]):
                    old = _old_parts(piece)
                    if not old:
                        continue
                    linked = {row.memory_id for row in rows if _shares_taken(row.statement, old)}
                    if linked or taken_codes([(piece, old, "bundle")]):
                        evidence.add(span.evidence_id)
                        memories.update(linked)
        if independent and not evidence and not memories:
            return None
        return tuple(RemainRef(surface.value, key, PublicRemainKind.READABLE.value)
                     for surface, keys in ((Surface.MEMORY_HEAD, memories),
                                           (Surface.EVIDENCE, evidence))
                     for key in sorted(keys))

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

    def _wording_namers(self, scope: ScopeV1, wordings: Sequence[ForgetRewordV1]) -> list[str]:
        """A namesake losing only a trailing aside keeps the name it gives."""
        ids = [row.memory_id for row in wordings if row.substitution]
        heads = self._heads(scope, ids) if ids else {}
        return [row.memory_id for row in wordings
                if row.memory_id not in heads or not deletes_span(
                    heads[row.memory_id].statement, row.statement, row.substitution)]

    def _namesake_left(
        self, scope: ScopeV1, names: Set[tuple[str, str]], ties: Mapping[str, frozenset[str]],
    ) -> tuple[RemainRef, ...]:
        """Read back both the kept statements and what Search can still quote.

        An anchor on a namesake protects their own facts. It does not clear an
        explicit pairing of the forgotten role and spelling elsewhere in the text.
        """
        pairs = [(name, ties[entity]) for entity, name in names if ties.get(entity)]
        if not pairs:
            return ()

        def shows_pair(text: str) -> bool:
            return any(_names_bearer(text, name, words) for name, words in pairs)

        memories = {mid for mid, _ in self._history_statements(
            scope, lambda _, text: shows_pair(text))}
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)
        evidence = set[str]()
        for part in self._scope_evidence(scope, shows_pair):
            ranges = parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))
            if any(shows_pair(piece) for piece in _search_pieces(part, ranges)):
                evidence.add(str(part["object_id"]))
        return tuple(RemainRef(surface.value, key, PublicRemainKind.READABLE.value)
                     for surface, keys in ((Surface.MEMORY_HEAD, memories),
                                           (Surface.EVIDENCE, evidence))
                     for key in sorted(keys))

    def _part_folds(self, quotes: Sequence[QuoteSpanV1]) -> dict[str, str]:
        """The casefolded text of each active Evidence part the quotes are cut from, as it was
        received (`original_evidence`), by id."""
        writer = self._writer
        with writer.write_scope():
            rows = {evidence_id: original_evidence(writer, evidence_id)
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

    def _bound_mailbox(self, digests: Set[ContentBindingDigest], target: _Candidate) -> str | None:
        """Ground a mailbox handle only when the target supplies its unique full address."""
        if not digests:
            return None
        writer = self._writer
        matches = {
            value.casefold() for _, value in text_values(target.statement)
            if digests <= {
                writer.bind_content(ASKED_VALUE_PURPOSE, value_key(form))
                for form in (value, value.partition("@")[0])
            } and "@" in value
        }
        return next(iter(matches)) if len(matches) == 1 else None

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
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)

        def read_ranges(part: Mapping[str, object]) -> tuple[ParsedRange, ...] | None:
            return parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))

        return any(shown(piece[start:end]) for part in evidence
                   for piece in _search_pieces(part, read_ranges(part))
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
                rows = (original_evidence(writer, object_id) for object_id in ids)
            return [row for row in rows if row is not None and row["state"] == "active"
                    and (row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)
                    and wanted(cast(str, row["text"]))]

    def _missing_reword_support(
        self, scope: ScopeV1, rewordings: Sequence[ForgetRewordPlanV1],
    ) -> tuple[RemainRef, ...]:
        """Check the prepared rewrites against the support the Writer actually left."""
        planned = [plan for plan in rewordings if plan.support]
        if not planned:
            return ()
        missing: list[RemainRef] = []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for plan in planned:
                item = txn.get("item", plan.memory_id)
                head = None if item is None else txn.get("revision", item["current_revision_id"])
                if item is not None and head is not None:
                    snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                    promised = {frozenset(group) for group in plan.support}
                    if (snapshot.statement == plan.statement
                            and read.p_mem(item["lifecycle_state"], snapshot)
                            and any(
                                frozenset(snapshot.quote_spans[index] for index in group)
                                in promised and read.p_group(snapshot.quote_spans, group)
                                for group in snapshot.support_groups)):
                        continue
                missing.append(RemainRef(Surface.MEMORY_HEAD.value, plan.memory_id,
                                         PublicRemainKind.PROTECTED.value))
        return tuple(missing)

    def _hidden_untaken(self, scope: ScopeV1, record: _PlanRecord,
                        affected: Set[str]) -> tuple[RemainRef, ...]:
        """A plan that takes no memory: each memory the confirmation reports ``affected`` (hidden
        from view by the forget, never reworded) that History still shows, as a ``readable``
        remain. The forget hid it without taking it (rv-en-old-flatmate), so the confirmation is
        not complete."""
        hidden = set(affected) - {plan.memory_id for plan in record.rewordings}
        if not hidden:
            return ()
        shown = {memory_id for memory_id, _ in self._history_statements(
            scope, lambda memory_id, _statement: memory_id in hidden)}
        return tuple(RemainRef(surface=Surface.MEMORY_HEAD.value, row_ref=memory_id,
                               kind=PublicRemainKind.READABLE.value)
                     for memory_id in sorted(shown))

    def _asked_person(self, record: _PlanRecord | None) -> _AskedPerson:
        """Whom the plan's request asked for by name, as its prepare recorded it."""
        return _AskedPerson() if record is None or not record.held else _AskedPerson(
            bearers=record.bound_people, digests=record.named)

    def _kept_ties(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                   record: _PlanRecord) -> frozenset[str]:
        """The memories the prepare judged and kept (a candidate, or one it listed, neither a
        target nor reworded) that tie a bearer of a target to someone else, or are about
        someone else than the person asked too (`_shared`): read before the forgets run, as
        the targets go."""
        targets = [target.memory_id for target in request.targets]
        planned = {*targets, *(wording.memory_id for wording in record.rewordings)}
        kept = sorted({*(row.memory_id for row in request.candidates), *record.listed} - planned)
        if not kept:
            return frozenset()
        heads = self._heads(scope, [*targets, *kept])
        shared = self._shared(scope, kept, self._asked_person(record))
        bearers = frozenset[str]().union(*(_entities(heads[memory_id]) for memory_id in targets
                                      if memory_id in heads))
        return frozenset(memory_id for memory_id in kept if memory_id in heads and (
            memory_id in shared or (
                found := _entities(heads[memory_id])) & bearers and found - bearers))

    def _take_unseen(self, scope: ScopeV1, grant: PrincipalGrant,
                     request: MemoryForgetStatementRequestV1, record: _PlanRecord,
                     report: StatementConfirmed, *, keep: Set[str]) -> StatementConfirmed:
        """``report``, of a confirmation whose forgets all verified, with each memory it leaves
        stored and unseen taken whole: current or past, every quote byte in the sentences it
        withheld and no version readable (`_unseen`), whatever the prepare named or a pick
        judged. No read shows such a memory, so the forget takes it rather
        than leave it stored unreadable, but for one of ``keep`` (`_kept_ties`), about someone
        else too: it stays stored, hidden. The counts stand: one readable before is already
        counted ``forgotten`` (``removed``), and one the prepare listed ``unreadable`` is now
        listed ``forgotten``. ``withheld`` adds the sentences of their quotes no forget had
        withheld before and that are withheld now (normally none: every quote byte was
        withheld already). A take that does not verify leaves the memory as it was, named as
        left."""
        if not (unseen := [memory_id for memory_id in self._unseen(scope, request.spans)
                           if memory_id not in keep]):
            return report
        outcomes = list(report.outcomes)
        affected = {row.memory_id: row for row in report.affected}
        left: list[RemainRef] = []
        # The user's words tombstone each, as a bundled target's (`_plan_words`): its own
        # statement may hold a fact the user never asked to forget, which a later Add may
        # store again. Taken for its support alone, it takes no memory that replaced it.
        seed = self._plan_words(scope, request, record)
        rows = self._rows(scope, unseen)
        unwithheld = self._unwithheld([span for row in rows for span in row.quotes])
        for row in rows:
            outcome = self._forget(scope, grant, request.client_session_id,
                                   ForgetStatementTargetV1(
                                       memory_id=row.memory_id,
                                       expected_revision_id=row.revision_id,
                                       expected_content_hash=IntegrityDigest(row.content_hash)),
                                   seed=seed, support_only=True)
            outcomes.append(outcome)
            if not _verified_outcomes([outcome]):
                # Not taken: named as left, whatever the prepare listed it as.
                left.append(RemainRef(surface=Surface.MEMORY_HEAD.value, row_ref=row.memory_id,
                                      kind=PublicRemainKind.READABLE.value))
            elif row.memory_id in affected:
                affected[row.memory_id] = ForgetStatementAffectedV1(memory_id=row.memory_id,
                                                                    effect="forgotten")
        if left:
            outcomes.append(_LEFT)
        taken = _sentences(self._withheld_now(unwithheld))
        return replace(report, outcomes=tuple(outcomes), affected=tuple(affected.values()),
                       withheld=None if report.withheld is None else report.withheld + taken,
                       remains=(*(report.remains or ()), *left) if left else report.remains)

    def _unseen(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1]) -> list[str]:
        """Each memory stored, current or past, no version of which is readable (``p_ver``) and
        every byte of whose every quote ``spans`` withhold: what no read shows, and whose take
        withholds no byte the forget leaves readable. One with a quote partly readable ("now
        teaches at Ironworks" beside a withheld name) stays as the prepare listed it."""
        if not spans:
            return []
        found: list[str] = []
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for listed, head in _unerased(self._writer, txn, scope):
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if snapshot.quote_spans and not read.p_ver(snapshot) and all(
                        _covered(quote.byte_start, quote.byte_end,
                                 [(span.byte_start, span.byte_end) for span in spans
                                  if span.evidence_id == quote.evidence_id])
                        for quote in snapshot.quote_spans):
                    found.append(cast(str, listed["object_id"]))
        return sorted(found)

    def _withheld_untaken(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                          named: Set[str]) -> tuple[RemainRef, ...]:
        """Each memory the plan leaves stored, current or past, whose every quote lies in the
        sentences it withholds, and that neither its prepare nor this confirmation names
        (``named``: what a plan leaves unreadable on purpose it lists as ``unreadable``): no read
        shows it, yet the forget never took it and never said so, so each is a ``readable``
        remain naming the memory. A memory with a quote the plan leaves readable (a successor
        keeping its own words) is no remain."""
        if not spans:
            return ()
        writer = self._writer
        left: list[str] = []
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for listed, head in _unerased(writer, txn, scope):
                if listed["object_id"] in named:
                    continue
                snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
                if snapshot.quote_spans and not read.p_ver(snapshot) and all(
                        _overlaps(quote, spans) for quote in snapshot.quote_spans):
                    left.append(cast(str, listed["object_id"]))
        return tuple(RemainRef(surface=Surface.MEMORY_HEAD.value, row_ref=memory_id,
                               kind=PublicRemainKind.READABLE.value)
                     for memory_id in sorted(left))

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
            for listed, head in _unerased(writer, txn, scope):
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
                        if (row := original_evidence(writer, evidence_id)) is not None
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

    def _unwithheld(self, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
        """The spans no forget has withheld yet (`_withheld_now` reads the others): what a
        forget about to run may withhold anew."""
        with self._writer.write_scope():
            return [span for span in spans if not self._forget_withheld(span)]

    def _unheld(self, span: QuoteSpanV1, *, whole: bool = False) -> bool:
        """Whether a byte of a span is readable: its Evidence is active and no withheld range
        covers it whole; with ``whole``, whether every byte is: no withheld range meets it
        (under the Writer scope)."""
        row = original_evidence(self._writer, span.evidence_id)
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
    StatementConfirmed,
    Within,
    _asked_of,
    _AskedPerson,
    _Candidate,
    _close,
    _contrast_spans,
    _covered,
    _Entry,
    _evidence_pages,
    _han,
    _head_tie,
    _kept_namesake,
    _key,
    _named_at,
    _named_values,
    _names_bearer,
    _names_forgotten,
    _note_ran,
    _old_label,
    _old_parts,
    _other_losses,
    _overlaps,
    _own_values,
    _PlanRecord,
    _Ran,
    _ran_here,
    _read_once,
    _readable_names,
    _requesting,
    _restates,
    _shows,
    _Since,
    _Stone,
    _unavailable,
    _untitled,
    _value_shown,
    _value_test,
    _vocabulary,
    _words,
)

_LEFT: Final = ForgetStatementOutcomeV1(memory_id=None, outcome="left_readable")
"""The last outcome of a confirmation that left readable something it forgot (`_checked`)."""


def _unerased(writer: Any, txn: TxnRows, scope: ScopeV1,
              ) -> Iterator[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """Each memory of the scope not erased, with its current head."""
    for listed in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                            scope_id=scope.scope_id)):
        if listed["lifecycle_state"] == "erased":
            continue
        head = writer.get_row("revision", listed["current_revision_id"])
        if head is not None:
            yield listed, head


def _search_asked(text: str) -> tuple[str, ...]:
    """What a text, read as one user message, asks to forget, as Search's request finder reads
    it (``api/bench_search._asked``)."""
    return tuple(asked_part(statement) for statement in requested(text, complete=True))


def _search_reach(sentence: str) -> int | None:
    """Where the request of a request sentence ends, as Search reads it (``api/bench_search.
    _reach``)."""
    return request_reach(sentence, complete=True)


def _search_pieces(part: Mapping[str, object],
                   parsed: Sequence[ParsedRange] | None) -> list[str]:
    """The pieces of an Evidence part's text that Search delivers: its readable pieces
    (`_unheld_pieces`), less the words of a forget request a user's part makes, which an agent
    read withholds as Search reads them: where the request parse read them (``parsed``, the
    Add's recorded ranges), else by the request rules (``core/recall_agent.request_ranges``,
    gated by ``may_request``): a forget request neither reads stays delivered, and read."""
    return _unheld_pieces(part, _request_cuts(part, parsed))


def _request_cuts(part: Mapping[str, object],
                  parsed: Sequence[ParsedRange] | None) -> Sequence[tuple[int, int]]:
    """The request bytes Search excludes, relative to this part."""
    text = cast(str, part["text"])
    if part["role"] != "assistant" and parsed is not None:
        low = cast(int, part["byte_start"])
        ranges, _, _ = parsed_ranges(text, low, parsed)
        return [(start - low, end - low) for start, end in ranges]
    if part["role"] == "assistant" or not may_request(text):
        return ()
    ranges, _ = request_ranges(text, _search_asked, _search_reach)
    return ranges


def _kept_numbers(statement: str, span: QuoteSpanV1, text: str) -> Iterator[SpanRef]:
    """Keep only a shared four-digit run, never the sentence or a longer identifier."""
    codes = {run for run in digits_text(statement).split(SEPARATOR) if len(run) == MIN_DIGITS}
    if codes:
        view, = value_views(text, [View.DIGITS])
        at = 0
        for run in view.text.split(SEPARATOR):
            if run in codes:
                low, high = view.raw_span(at, at + len(run))
                yield SpanRef(span.evidence_id, span.byte_start + len(text[:low].encode()),
                              span.byte_start + len(text[:high].encode()))
            at += len(run) + 1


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
