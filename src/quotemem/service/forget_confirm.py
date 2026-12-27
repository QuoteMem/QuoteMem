"""Forget by statement: the confirmation and the check of what is left readable."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from enum import StrEnum, auto
from functools import partial
from itertools import batched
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
from quotemem.core.calibration import calibration
from quotemem.core.controls import STONE_PURPOSE, ForgetKeptPlanV1, ForgetRewordPlanV1
from quotemem.core.entities import NAME, USER, MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_detail import COLOURS
from quotemem.core.forget_left import (
    ASKED_VALUE_PURPOSE,
    CALENDAR_NAMES,
    FACT_NAME_PURPOSE,
    FACT_VERB_PURPOSE,
    date_or_amount,
    part_shown,
    restates_fact,
    states_fact,
    taken_codes,
    untitled,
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
    negated,
    nickname_request,
    quote_tie_conflict,
    tied_name,
    told_tie,
    words_exclusion,
)
from quotemem.core.forget_outcome import (
    INCOMPLETE,
    VERIFIED,
    Finding,
    Requested,
    stored_status,
)
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES, MAX_FORGET_STATEMENT_CHARS, tells_once
from quotemem.core.forget_receipts import ErasureReceiptResultIndexV1, sentence_count
from quotemem.core.forget_reword import (
    Projection,
    code_forms,
    code_spans,
    contrast_tail,
    ended_projection,
    forgotten_values,
    is_code,
    named_part,
    prior_assignment,
    quoted_projections,
    replaced_values,
    reworded_statement,
    shows,
)
from quotemem.core.forget_state import (
    INTENT_TTL_MS,
    MAX_RESTATING_SPANS,
    ForgetIntentV1,
    ForgetRewordV1,
    ForgetSeedV1,
)
from quotemem.core.forgotten_names import occurrences
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, integrity_digest
from quotemem.core.judge_structure import distinctive_words
from quotemem.core.privacy import clause_words, naming_value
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
from quotemem.core.statement import (
    canonical_statement,
    name_norm,
    statement_digest,
    token_contained,
    token_seq,
)
from quotemem.core.vector_score import cosine
from quotemem.core.written_names import latin_words, name_words, near_either, near_spelling
from quotemem.forget.account import Account, staying
from quotemem.forget.guard import same_statement
from quotemem.forget.request_record import (
    NOTHING_OPEN,
    UNFINISHED,
    ForgetRequestV1,
    LeftOpen,
    LeftV1,
    Unread,
    left_span,
)
from quotemem.forget.substitute import deletes_span
from quotemem.forget.units import CandidateRow, says_no_more
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.forget_kernel.matcher import MIN_DIGITS
from quotemem.forget_kernel.needles import text_values
from quotemem.forget_kernel.surfaces import one_reading
from quotemem.forget_kernel.views import SEPARATOR, View, digits_text
from quotemem.forget_kernel.views import apply as value_views
from quotemem.ingestion.forget_requests import (
    asked_part,
    bare_tie,
    old_value,
    request_reach,
    requested,
    whole_referent,
)
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_after import CarriedOut
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_complete import MOST_READ, reading_ends
from quotemem.service.forget_core import asked_words, places_of
from quotemem.service.forget_evidence import (
    direct_answers,
    grouped_quotes,
    original_evidence,
    readable_pieces,
    shown_spans,
    withheld_texts,
)
from quotemem.service.forget_evidence import unheld_pieces as _unheld_pieces
from quotemem.service.forget_hooks import HOOKS as HOOKS
from quotemem.service.forget_hooks import (
    RemainRef,
    SpanRef,
    VerdictInput,
    applied,
    applied_remains,
    facts_of,
    hook_verdict,
    lost_memories,
    verdict_wanted,
)
from quotemem.service.forget_outcome import (
    Before,
    answer_remains,
    check_outcome,
    from_selection,
    places,
    readable_at,
    references,
    shared_citations,
    still_joined,
    subject_only,
    told_remains,
)
from quotemem.service.forget_parts import applying_parts, by_message_part
from quotemem.service.forget_preview import Previews, ShownRow, row_sources, within_sources
from quotemem.service.forget_sequence import WriterStore, arm_in_turn
from quotemem.service.forget_who import names_kept
from quotemem.store.consent import PlanExceeds
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_admission import (
    DENSE_FLOOR,
    _value_words,
    asks_colour,
    carries_forgotten,
    masked_forgotten,
    possession_entailed,
    reply_assertion,
    value_phrases,
    value_terms,
)
from quotemem.store.forget_ledger import (
    PlanReceiptV1,
    StatementAffectedReceiptV1,
    StatementOutcomeReceiptV1,
    StatementPlanReceiptV1,
    StatementRemainReceiptV1,
    WriterControls,
    ledger_of,
)
from quotemem.store.forget_run import ForgetOutcome, admitted_worker, joined, naming_only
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

type _ReceiptSource = QuoteSpanV1 | str
"""A readable evidence span or the id of a remaining memory."""


class Reader(StrEnum):
    """The searches of `_finds`."""

    LEFT_TOLD = auto()
    LEFT_SHOWN = auto()
    LEFT_REWORDED = auto()
    LEFT_NAMED = auto()
    TIED_LEFT = auto()
    HELD_LEFT = auto()


def _collect_losses(ties: Set[str], report: StatementConfirmed,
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
    return replace(report, remains=(*remains, *missing))


def _entities(snapshot: MemorySnapshotV2) -> frozenset[str]:
    """The entities a head is about, the user's own left out."""
    return frozenset({snapshot.entity_id, *snapshot.about_entity_ids}) - {"", "user"}


def _applied_all(outcomes: Sequence[ForgetStatementOutcomeV1]) -> bool:
    """Worker acknowledgements only. An empty batch is not a write."""
    return bool(outcomes) and all(
        row.outcome in ("verified", "forgotten_earlier") for row in outcomes)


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

    def _held_left(self, scope: ScopeV1, before: Mapping[str, MemorySnapshotV2],
                   after: Mapping[str, MemorySnapshotV2] | None = None) -> list[_Candidate]:
        """The current memories an ``agent`` Add held apart from someone or something a forget
        took as a whole (`_held_with`): ``before`` holds the current memories' heads before the
        forget, and every memory about that one is gone since. A confirmation that leaves one
        answers ``incomplete``, never ``verified``; the in-chat forget takes them after its
        cascade. A name request reads none: the spelling goes as the name does. ``after``
        are the heads a forget not run yet would leave; None reads the stored ones."""
        heads = self._current_heads(scope) if after is None else after
        people, _named = self._people(heads)
        people_before, _named_before = self._people(before)
        gone = {entity for entity, ids in people_before.items() if ids and not people.get(entity)}
        if not gone:
            return []
        written = self._apart_from(self._held_apart(scope, people), gone)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & written))

    def _display_stones(
        self, scope: ScopeV1, key: str, intent: ForgetIntentV1, stones: Sequence[_Stone],
    ) -> set[str]:
        """Recover only display changes made by this exact forget on a retry.

        The kept plan has gone. The Writer still binds the active revision to
        the worker, the previous revision and its evidence. Require the exact
        same projection on that chain before distinguishing the old display
        from the selected naming.
        """
        writer = self._writer
        edits = {item.memory_id: item for item in intent.consent.items
                 if item.after_digest} if intent.consent else {}
        ties = [pair for stone in stones if (pair := tied_name(stone.statement))]
        if not edits and len(ties) != 1:
            return set()
        found: set[str] = set()
        with writer.write_scope():
            worker = admitted_worker(writer, scope, key, intent)
            if worker is None:
                return found
            for mid, head in self._current_heads(scope).items():
                item = writer.get_row("item", mid)
                if item is None:
                    continue
                row = writer.get_row("revision", item["current_revision_id"])
                if (not row or row["origin_run_id"] != worker["object_id"]
                        or row["op"] != "requote" or row["reason_code"] != "privacy_requote"
                        or not row["previous_revision_id"]):
                    continue
                old = writer.get_row("revision", row["previous_revision_id"])
                if (not old or old["memory_id"] != mid or old["evidence_ids"] != row["evidence_ids"]
                        or old["snapshot"]["entity_id"] != head.entity_id):
                    continue
                text = old["snapshot"]["statement"]
                if edits:
                    chosen = edits.get(mid)
                    if (chosen and chosen.revision_id == row["previous_revision_id"]
                            and statement_digest(head.statement) == chosen.after_digest):
                        found.add(old["snapshot"]["statement_digest"])
                    continue
                role, name = ties[0]
                projected = reworded_statement(text, names={name: role}, values=[])
                if projected and projected[0] == head.statement and projected[0] != text:
                    found.add(old["snapshot"]["statement_digest"])
        return found

    def memory_swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        intent_key: str, outcome: ForgetOutcome, before: Before, asked_at: int,
        owe: Callable[[Sequence[str], Sequence[QuoteSpanV1]], None],
        enforces: int | None = None, preview_key: str | None = None, unread: Unread,
    ) -> tuple[tuple[SpanRef, ...], Before, Unread]:
        """Check, after a complete forget by memory id, what was stored after its prepare read
        the scope against the tombstones it enforces, as an Add's own check judges what it
        stored (`_swept`), and forget what restates one; the forget's receipt is returned
        only after this. Its read point is the commit its prepare kept
        (`remember_memory_plan`), else the time and ``erase_epoch`` its intent was issued at;
        its tombstones are those its run named and those stating a statement its plan kept
        the digest of, each from the forget's admission. A repeated confirmation checks
        again: the finished forget names no tombstone then, so it also takes those the
        forget's run created (`_earlier_stones`), which a plan kept without digests (an
        entry evicted or cut short) still finds. A grouped forget enforces one cutoff for
        all pages, including a page executed after the user taught the fact again.
        ``preview_key`` names the plan its preview kept when the intent was made later, and
        ``asked_at`` is when the person was shown that preview: what they told after it stays
        and is named.
        Return only the short numbers the receipt check found belonged to other facts,
        for the kernel's kept reads, and what this check leaves of the ``unread`` sentences.
        With what the prepare read it asks about ``MOST_READ`` sentences, those that share the
        most words with the fact first.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer; the forget's
                own errors.
        """
        writer = self._writer
        plan = self._memory_plan(preview_key or intent_key)
        record = self._planned(scope, plan, accepted_at=enforces)
        with writer.write_scope():
            run = writer.get_row("run", outcome.controller_run_id)
            stored = writer.get_control(intent_key)
            at = 0 if run is None else cast(int, run["created_at"])
            if enforces is not None:
                at = enforces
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
                times.setdefault(stone_id, created if enforces is None else enforces)
        if record.read_seq is not None:
            since = _Since(record.read_seq)
        elif intent is not None:
            since = _Since(None, intent.issued_at, intent.erase_epoch)
        else:
            return (), before, unread
        stones = self._stones(scope, times)
        done, entries = self._swept(scope, authorize, session_id=session_id, since=since,
                                    stones=stones, asked_at=asked_at, by_id_from=at)
        applied([RemainRef(Surface.MEMORY_HEAD.value, memory_id, PublicRemainKind.READABLE.value)
                 for memory_id in done.left] + list(map(readable_at, done.open)))
        replaced: set[str] = set()
        if record.rewordings:
            # A tombstone also fences each superseded display wording.
            # Its predicate was explicitly retained, so it is not another
            # selected fact. Check the naming itself against every surface,
            # including the kept head. A missing projection stays unchecked.
            current = self._heads(scope, [row.memory_id for row in record.rewordings])
            for row in record.rewordings:
                head = current.get(row.memory_id)
                if head is None or head.statement != row.statement:
                    applied([RemainRef(Surface.MEMORY_HEAD.value, row.memory_id,
                                       PublicRemainKind.UNCHECKED.value)])
                else:
                    replaced.add(row.base_digest)
        elif (intent and intent.state == "consumed" and intent.memory_id
              and (intent.name_asked or intent.consent and intent.consent.reworded())
              and intent.controller_run_id == outcome.controller_run_id):
            replaced = self._display_stones(scope, intent_key, intent, stones)
        if replaced:
            stones = [stone for stone in stones
                      if statement_digest(stone.statement) not in replaced]
        if not stones:
            return (), before, unread
        before = before.restored((stone.object_id, stone.entity_id, stone.statement)
                                 for stone in stones)
        # Either scan can miss a bare name or number. Check readable sentences
        # once more, including those stored before prepare. Never send a request
        # or a withheld range, or reopen a sentence already judged and kept.
        plans = self._kept_plan(scope, plan, accepted_at=enforces)
        kept = {_key(span) for plan in plans for span in plan.spans}
        heads = self._current_heads(scope)
        others: set[str] = set()
        if before.other_people:
            with writer.write_scope():
                others = {key for key, revision in before.other_people
                          if (item := writer.get_row("item", key))
                          and item["current_revision_id"] == revision}
        selected = name_norm(" ".join(stone.statement for stone in stones))
        known = {key for entity, names in _readable_names(heads).items() for name in names
                 if (key := name_norm(name)) in selected and self._kind(entity) == "person"}
        # Cross-check a linked assertion even when its own citation is
        # disjoint. A masked post-cut question cannot settle a conflict
        # between two renderings of the same source.
        citations: dict[str, set[str]] = {}
        if before.by_id:
            scalar = {row.statement for target in before.wish.targets if target.whole
                      for row in before.rows if any(p.id in target.part_ids for p in row.parts)
                      and any(is_code(value) for value in target.values)}
            for original in stones:
                if original.statement in scalar:
                    continue
                record_row = writer.get_row("tombstone", original.object_id)
                if record_row is None:
                    applied([RemainRef(Surface.MEMORY_HEAD.value, original.object_id,
                                       PublicRemainKind.UNCHECKED.value)])
                    continue
                evidence = set(record_row["source_evidence_ids"])
                citations[original.object_id] = evidence
                for key, head in heads.items():
                    if key in others and any(
                            row.statement == original.statement and row.bearer == original.entity_id
                            for row in before.rows):
                        continue
                    linked = [q for q in head.quote_spans if q.evidence_id in evidence
                              and not before.identifies_bearer(
                                  original.statement, original.entity_id, head.statement, q)]
                    if linked and any(id_quote(original, head, text, same_fact=True)
                                      for text in self._quote_texts(linked)):
                        applied([RemainRef(Surface.MEMORY_HEAD.value, key,
                                           PublicRemainKind.UNCHECKED.value)])
            # A question with the entire identifier masked cannot settle
            # whether it remains. The reader checks it and its written forms.
            stones = [stone for stone in stones if stone.statement not in scalar]
        if not stones:
            return (), before, unread
        tests = [_receipt_value(stone.statement, known) for stone in stones]

        def matches(text: str) -> bool:
            return any(test(text) for test in tests)

        projected: dict[str, QuoteSpanV1] = {}
        if (before.by_id and len(stones) == 1 and intent
                and intent.scope_id == scope.scope_id and not intent.local_only
                and intent.memory_id and intent.controller_run_id == outcome.controller_run_id
                and (intent.kept_projection or any(plan.spans for plan in plans))):
            projected = self._kept_projections(intent_key, intent, plans, heads, stones[0], matches)
            kept.update(_key(span) for span in projected.values())
        # A decision to keep a different assertion does not settle how much of the
        # original exchange can still be read. Report that context without retrying it.
        contexts = {stone.object_id: stone.statement for stone in stones
                    if stone.object_id in citations and _fact_view(stone.statement).held}
        cited = {key for ref in contexts for key in citations[ref]}
        sessions: set[str] = set()
        if cited:
            with writer.write_scope():
                sources = writer.scope_messages().rows(writer, sorted(cited))
                sessions = {part["session_id"] for part in sources if part is not None}
        parts = self._scope_evidence(scope, matches, sessions=sessions)
        if sessions:
            turns = (part for part in parts if part["session_id"] in sessions)
            for quoted, reply in direct_answers(turns, cited):
                for ref, fact in contexts.items():
                    if quoted & citations[ref]:
                        applied([readable_at(span) for span in shown_spans(
                            reply, partial(_answer_context, fact))])
            parts = [part for part in parts if part["state"] == "active"
                     and (part["session_id"] not in sessions or matches(str(part["text"])))]
        sentences = self._mention_sentences(scope, parts, matches, kept)
        # One question per batch, with identical evidence asked only once per
        # fact. A second tombstone competes for the same four slots as the first.
        checked = {key for plan in plans for key in plan.memories}
        checked.update(entry.memory_id for entry, *_ in entries if isinstance(entry, _Candidate))
        batches: list[tuple[int, str, dict[str, list[_ReceiptSource]]]] = []
        for stone, mentions in zip(stones, tests, strict=True):
            statement = stone.statement
            terms = content_terms(statement)
            judged = {_key(entry[0]) for entry, text, unit, space, when in entries
                      if not isinstance(entry, _Candidate) and (
                          _restates(text, [terms, *stone.facts]) or _close(stone, unit, space)
                          or relearned(when, stone.forgotten()))}
            pending: dict[str, list[_ReceiptSource]] = {}
            for span, text in sentences:
                if _key(span) not in judged and mentions(text):
                    # The erased version's own sentence is still readable.
                    # Report that residue directly without resending it.
                    if (span.evidence_id in citations.get(stone.object_id, set())
                            and stone.entity_id == USER and same_statement(statement, text)):
                        applied([readable_at(span)])
                    else:
                        pending.setdefault(text, []).append(span)
            # A kept quote such as "they loved it" can still be rendered as a
            # statement naming the forgotten activity. Check that wording too.
            for key, head in heads.items():
                if not mentions(head.statement):
                    continue
                # These exact revisions belong to a different person from
                # the numbered choice. Only skip the text-only comparison
                # against the selected fact. Source checks remain independent.
                if key in others and any(
                        row.statement == statement and row.bearer == stone.entity_id
                        for row in before.rows):
                    continue
                if key in projected or (
                        key in checked and head.statement in self._quote_texts(head.quote_spans)):
                    continue
                # A quoted fragment kept for another person can name the same
                # place. Its rendering still needs checking if it says the fact.
                if (key in checked and stone.entity_id != head.entity_id
                        and stone.entity_id not in head.about_entity_ids
                        and not head.sensitivity_classes and head.quote_spans
                        and all(any(eid == span.evidence_id and start <= span.byte_start
                                    and span.byte_end <= end for eid, start, end in kept)
                                for span in head.quote_spans)
                        and not _restates(head.statement, [terms])
                        and not carries_forgotten(statement, [head.statement], head.statement,
                                                  close=False)):
                    continue
                pending.setdefault(head.statement, []).append(key)
            scores = {text: len(terms & content_terms(text)) for text in pending
                      if len(text) <= MAX_FORGET_STATEMENT_CHARS}
            ranked = sorted(scores, key=scores.__getitem__, reverse=True)
            if long := pending.keys() - scores.keys():
                batches.append((-1, statement, {text: pending[text] for text in sorted(long)}))
            for at in range(0, len(ranked), MAX_FORGET_CANDIDATES):
                batch = {text: pending[text] for text in ranked[at:at + MAX_FORGET_CANDIDATES]}
                batches.append((scores[ranked[at]], statement, batch))
        batches.sort(key=lambda row: row[0], reverse=True)
        send = self._pick_sender(once=True)
        things = {stone.statement for stone in stones if stone.topic}
        replies: list[list[bool] | None] = []
        ends = reading_ends()
        # A wave without an answer ends the reading: what is left stays unchecked.
        most = max(_AT_ONCE, (MOST_READ - len(kept)) // MAX_FORGET_CANDIDATES)
        for wave in batched([row for row in batches if row[0] >= 0][:most], _AT_ONCE):
            if replies and (None in replies or time.monotonic() >= ends):
                break
            calls: list[Callable[[], list[bool] | None]] = []
            for _, statement, batch in wave:
                texts = list(batch)
                # Mask compound words one word at a time so the judge can still
                # see a component present in the readable text.
                target = statement if any(map(str.isdigit, statement)) else (
                    statement.replace("-", " "))
                masked = masked_forgotten(target, texts, (other.statement for other in stones),
                                          thing=statement in things)
                calls.append(partial(tells_once, masked, texts, send))
            replies += _rounds(calls)
        cleared: list[SpanRef] = []
        read, left = set[QuoteSpanV1](), set[QuoteSpanV1]()
        for i, (_, statement, batch) in enumerate(batches):
            answers = replies[i] if i < len(replies) else None
            for j, (text, spans) in enumerate(batch.items()):
                (left if answers is None else read).update(
                    source for source in spans if not isinstance(source, str))
                if answers is None or answers[j]:
                    kind = (PublicRemainKind.UNCHECKED if answers is None
                            else PublicRemainKind.READABLE)
                    applied([RemainRef(Surface.MEMORY_HEAD.value, source, kind.value)
                             if isinstance(source, str) else readable_at(source)
                             if kind is PublicRemainKind.READABLE else
                             RemainRef(Surface.EVIDENCE.value, source.evidence_id, kind.value)
                             for source in spans])
                elif len(stones) == 1:
                    for source in spans:
                        if not isinstance(source, str):
                            cleared.extend(_kept_numbers(statement, source, text))
        unread = unread.after(read - left, left)
        # The preview already bound its unread citations. A receipt can also find
        # messages outside them. Never extend this work past the preview's read.
        waiting = dict.fromkeys(unread.places)
        if None in replies and record.read_seq is not None:
            with writer.write_scope():
                for span in sorted(left, key=_key):
                    part = writer.get_row("evidence", span.evidence_id)
                    if part and part["ingested_commit_seq"] <= record.read_seq:
                        waiting[span] = None
        if waiting:
            owe([stone.object_id for stone in stones], list(waiting))
        return tuple(cleared), before, unread

    def _kept_projections(
        self, key: str, intent: ForgetIntentV1, plans: Sequence[ForgetKeptPlanV1],
        heads: Mapping[str, MemorySnapshotV2], stone: _Stone, mentions: Callable[[str], bool],
    ) -> dict[str, QuoteSpanV1]:
        """Reuse a kept sentence only for a verbatim projection of its own assertion.

        Confirmation consumes the prepare record. Keep one binding on the consumed
        intent so a retry can recognize exactly the same set without keeping any
        readable text or treating a later revision as part of the original judgment.
        """
        if stone.entity_id != USER or intent.read_seq is None or not user_verb(stone.statement):
            return {}
        writer = self._writer
        projected: dict[str, QuoteSpanV1] = {}
        bindings: dict[str, object] = {}
        with writer.write_scope():
            for mid, head in heads.items():
                if (head.entity_id != USER or head.sensitivity_classes
                        or len(head.quote_spans) != 1 or not _OWNER.match(head.statement)
                        or not mentions(head.statement)):
                    continue
                span, = head.quote_spans
                quote, = self._quote_texts([span])
                if not _attributed_quote(stone.statement, head.statement, quote):
                    continue
                item = writer.get_row("item", mid)
                if item is None or item["commit_seq"] > intent.read_seq:
                    return {}
                projected[mid] = span
                bindings[mid] = [item["current_revision_id"], head.statement,
                                 span.model_dump(mode="json"), quote]
            if not bindings:
                return {}
            digest = writer.bind_content("forget-kept-projection", [
                key, intent.selection_digest, stone.object_id, stone.statement, bindings])
            if intent.kept_projection is not None:
                return projected if digest == intent.kept_projection else {}
            spans = {_key(span) for span in projected.values()}
            if not any(projected.keys() <= set(plan.memories)
                       and spans <= {_key(span) for span in plan.spans} for plan in plans):
                return {}
            controls = WriterControls(writer)
            stored = controls.read(key)
            if not stored or ForgetIntentV1.model_validate(stored[1]) != intent:
                return {}
            bound = intent.model_copy(update={"kept_projection": digest})
            controls.write([(key, bound, stored[0] + 1)])
            return projected

    def _mention_sentences(
        self, scope: ScopeV1, parts: Sequence[Mapping[str, object]], matches: Callable[[str], bool],
        kept: Set[tuple[str, int, int]] = frozenset(),
    ) -> list[tuple[QuoteSpanV1, str]]:
        """Read matching sentences outside requests, withheld ranges and kept spans."""
        writer = self._writer
        parsed = add_parsed(writer, scope, writer.bind_content)
        sentences: list[tuple[QuoteSpanV1, str]] = []
        for part in parts:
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
        return sentences

    def _check_mentions(
        self, scope: ScopeV1, stones: Sequence[_Stone], entries: Sequence[_Entry],
        remains: list[RemainRef],
    ) -> None:
        """Veto success for unscored mentions still readable after the sweep. A statement
        preview already checked the original evidence, so reopen only the sweep's parts."""
        writer = self._writer
        matches = _value_test([stone.statement for stone in stones])
        ids = {entry[0].evidence_id for entry, *_ in entries
               if not isinstance(entry, _Candidate)}
        with writer.write_scope():
            parts: list[Mapping[str, object]] = [
                part for key in sorted(ids)
                if (part := original_evidence(writer, key)) is not None
                and _active_evidence(part) and matches(part["text"])]
        sentences = self._mention_sentences(scope, parts, matches)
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
                masked = masked_forgotten(statement, texts, (other.statement for other in stones),
                                          thing=stone.topic)
                answers = tells_once(masked, texts, self._pick_sender(once=True))
                asked = True
            for i, (span, _) in enumerate(pending):
                if answers is None or i >= len(answers) or answers[i]:
                    remains.append(RemainRef(Surface.EVIDENCE.value, span.evidence_id,
                                             PublicRemainKind.UNCHECKED.value))

    def _request_tags(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                      ) -> tuple[ContentBindingDigest, ...]:
        """The keyed digests a statement confirmation's forgets carry: its plan's, the same
        for every attempt, and the request's the plan was prepared for (its handled record,
        `_entry`), which an in-chat forget of that request carries too (`chat_forget`): the
        confirmation joins it as the one operation of the request."""
        plan = self._writer.bind_content("forget-statement-confirmation", {
            "scope": scope.scope_id, "plan": request.plan_binding})
        entry = self._entry(scope, asked=_asked_of(request))
        return (plan,) if entry is None else (plan, self._request_tag(scope, entry.request))

    def _earlier_attempts(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
    ) -> tuple[set[str], set[str], list[QuoteSpanV1]]:
        """Memories taken and reworded, and sentences withheld, by this request before an
        interruption: what the record of each of its lists says went."""
        tags, previews = set(self._request_tags(scope, request)), Previews(
            self._writer, self._clock)
        lists = {self._confirmed_list(scope, request), *(
            intent.consent.request.rsplit(":", 1)[1]
            for _, intent in self._own_intents(scope, request)
            if intent.consent is not None and not tags.isdisjoint(intent.requests))} - {""}
        taken, reworded, spans = set[str](), set[str](), list[QuoteSpanV1]()
        for record in sorted(lists):
            gone, changed, hidden = previews.changes_by(scope, record)
            taken.update(gone)
            reworded.update(changed)
            spans.extend(hidden)
        return taken, reworded, spans

    def _own_intents(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                     ) -> list[tuple[str, ForgetIntentV1]]:
        """The consumed intents of a statement confirmation's own forgets, with their keys:
        its sentences' (``span_intent``) and, prepared at its ``erase_epoch`` or later, those
        run for it (`_request_tags`: its attempts' and an in-chat forget's of its request)
        and those of its targets. A forget another request ran of anything else is not one
        of them."""
        return self._consumed_intents(
            scope, set(self._request_tags(scope, request)), epoch=request.erase_epoch,
            targets={target.memory_id for target in request.targets}, span=request.span_intent)

    def _confirmed_stones(self, scope: ScopeV1, key: str) -> set[str]:
        """A request stored after its confirmation can only join its own completed forget."""
        entry = self._entry(scope, key=key)
        if (entry is None or entry.statement != "forgotten"
                or not (entry.forgotten or entry.withheld)):
            return set()
        intents = self._consumed_intents(scope, {self._request_tag(scope, key)})
        times, _ = self._earlier_stones(scope, (), epoch=0, intents=intents)
        return set(times)

    def _consumed_intents(
        self, scope: ScopeV1, tags: Set[ContentBindingDigest], *, epoch: int = 0,
        targets: Set[str] = frozenset(), span: str | None = None,
    ) -> list[tuple[str, ForgetIntentV1]]:
        """Consumed intents carrying these request tags or belonging to these targets."""
        writer = self._writer
        prefix = f"intent:{scope.scope_id}:"
        found: dict[str, ForgetIntentV1] = {}
        with writer.write_scope():
            if span is not None and (stored := writer.get_control(span)):
                value = ForgetIntentV1.model_validate(stored["value"])
                if value.state == "consumed":
                    found[span] = value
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
                    if value.erase_epoch >= epoch and (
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
                        run_kind="forget", target_ids=(target,)))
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
                        before: int) -> list[_Entry]:
        """Still readable entries that might restate, in words or by vector (``DENSE_FLOOR``),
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
        found: dict[int, _Entry] = {}
        for row in opened:
            if not row["statement"]:
                continue
            stone = _Stone(row["statement"], tuple(row["embedding"]), row["embedding_space"])
            terms, vector = content_terms(stone.statement), stone.unit
            for index, entry in enumerate(live):
                _, text, unit, space, _ = entry
                if index not in found and (_restates(text, [terms]) or (
                        vector is not None and unit is not None and space == stone.space
                        and cosine(vector, unit) >= calibration(space).cross(DENSE_FLOOR))):
                    found[index] = entry
        return list(found.values())

    def _still_readable(self, entries: Sequence[_Entry], kind: str) -> list[RemainRef]:
        """Name the surviving heads and their readable citations, even when
        a citation is only part of the sentence the sweep considered."""
        refs: list[RemainRef] = []
        with self._writer.write_scope():
            for item, *_ in entries:
                if isinstance(item, _Candidate):
                    refs.append(RemainRef(Surface.MEMORY_HEAD.value, item.memory_id, kind))
                    spans = item.quotes
                else:
                    spans = (item[0],)
                refs.extend(replace(readable_at(span), kind=kind)
                            for span in spans if self._unheld(span, whole=True))
        return refs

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
        words: Callable[[], ForgetSeedV1 | None], mentions: list[RemainRef],
        asked: str | None = None,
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
        ``asked`` is the person's own request, which what restates its words is taken for.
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
            done, entries = self._swept(
                scope, lambda: grant, session_id=request.client_session_id, since=since,
                stones=stones, asked_at=since_ms, skip=skip, request=asked,
                handled=entry.request if entry is not None else None)
            spans = list(done.withheld)
            # A prior Add can identify a fresh telling before the sweep.
            # That exempts it from removal, never from the receipt.
            known = [item.memory_id for item, *_ in entries if isinstance(item, _Candidate)
                     and not item.told_again.isdisjoint(times)]
            heads = {*done.left, *(self._heads(scope, known) if known else ())}
            # What stays is named where the sweep found it, which may be one clause of a
            # sentence. It is read to the end, whatever the readings made of it.
            mentions.extend(self._still_readable(
                [entry for entry in entries if isinstance(entry[0], _Candidate)
                 and entry[0].memory_id in heads], PublicRemainKind.READABLE.value))
            mentions.extend(map(readable_at, done.open))
            if entries:
                self._check_mentions(scope, stones, entries, mentions)
        else:
            spans = []
            entries = self._entries(*self._stored_since(scope, since, skip=skip))
        # Without the user's words, what was stored meanwhile is not checked for a target only
        # other requests took: anything of it the check left readable leaves the confirmation
        # incomplete.
        unchecked = blind and bool(entries) and bool(
            self._entries(*self._stored_since(scope, since, skip=skip)) if stones else entries)
        if repeat:
            possible = self._left_restating(
                scope, entries, set(times), min([*times.values(), *admitted_at]))
            mentions.extend(self._still_readable(possible, PublicRemainKind.UNCHECKED.value))
            unchecked |= bool(possible)
        return spans, unchecked, seeding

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
                              run_kind="forget", target_ids=(target,)))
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

    def confirm(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
    ) -> tuple[ForgetStatementOutcomeV1, ...]:
        """`confirm_report`'s outcomes."""
        return self.confirm_report(scope, grant, request).outcomes

    @staticmethod
    def pending_replacement(report: StatementConfirmed) -> StatementConfirmed:
        """Record the erased targets, withholding verification until native Add is checked."""
        if report.status != VERIFIED:
            return report
        return replace(report, status=INCOMPLETE, outcomes=(*report.outcomes, _LEFT),
                       remains=(RemainRef("plan", "plan", PublicRemainKind.UNCHECKED.value),))

    @contextmanager
    def _withhold_plan(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, record: _PlanRecord,
    ) -> Iterator[tuple[list[str], frozenset[str]]]:
        """Hold only the accepted numbers. A reach or a linked row is never a selection."""
        pending = [target.memory_id for target in request.targets
                   if self._state(scope, target)[0] == "pending"]
        beside = self._beside(scope, request, record)
        voted = None if record.request is None else Previews(
            self._writer, self._clock).voted(scope, record.request)
        if voted is not None:
            if voted.answer is not None:
                chosen = voted.answer.numbers
            elif voted.question is not None and voted.question.preview:
                chosen = tuple(n for line in voted.question.shown for n in line)
            else:
                chosen = tuple(unit.n for unit in voted.units if unit.asked and not unit.choosable)
            hold = self._owner.withhold_changes(scope, voted, chosen)
        else:
            cuts = list(request.spans)
            for row in self._rows(scope, pending):
                cuts.extend(row_sources(self._writer, row.statement, row.quotes))
            bounds = self._owner.surviving_sources(
                scope, cuts, set(pending), set()).withheld
            hold = self._owner.withhold(scope, pending, bounds)
        with hold:
            yield pending, beside

    @contextmanager
    def add_turn(self, scope: ScopeV1, plan: MemoryForgetStatementRequestV1) -> Iterator[None]:
        """A tagged Add waits patiently for the turn of a plan it confirms, its rows hidden."""
        record = self._planned(scope, plan.plan_binding)
        with self._withhold_plan(scope, plan, record), \
                self._owner.erasure_turn(scope, patient=True):
            yield

    def confirm_report(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        *, recheck: bool = False, replacement: bool = False,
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
            saved = ledger.plan(scope.scope_id, request.plan_binding)
            return StatementConfirmed(
                tuple(ForgetStatementOutcomeV1(
                    memory_id=row.memory_id, outcome=row.outcome, withheld_spans=row.withheld_spans,
                    controller_run_id=row.controller_run_id, receipt_ref=row.receipt_ref,
                ) for row in statement.outcomes if not swept or row.outcome != _LEFT.outcome),
                receipt.taken if statement.reports_counts else None,
                receipt.withheld if statement.reports_counts else None,
                tuple(ForgetStatementAffectedV1(memory_id=row.memory_id, effect=row.effect)
                      for row in statement.affected),
                () if swept else tuple(RemainRef(row.surface, row.row_ref, row.kind,
                                                 row.count, row.part_id)
                                       for row in statement.remains),
                status=stored_status(None if saved is None else saved.state,
                                     statement.recheck_verified),
                told=statement.account,
            )

        def settle(report: StatementConfirmed) -> StatementConfirmed:
            # A transaction, sweep or hook proposes places. The request's account decides
            # what each one is, by its votes (`Previews.settle`).
            remains = [*report.remains, *applied_remains(), *self.ended_remains(scope, ended)]
            # Even an opaque fallback has a known loss if this confirmation
            # removed the entire memory whose preview warned about that loss.
            # A declined edit or an unapplied target is no evidence of removal.
            if record.disclosed:
                remains.extend(
                    RemainRef(Surface.MEMORY_HEAD.value, row.memory_id,
                              PublicRemainKind.BUNDLED.value)
                    for row in report.outcomes if row.outcome == "verified"
                    and row.memory_id is not None and row.memory_id in record.disclosed)
            blocked = unsaid = False
            with one_reading():
                if verdict_wanted("statement_confirm"):
                    veto = hook_verdict(VerdictInput(
                        "statement_confirm", "statement", scope.scope_id, request.plan_binding,
                        tuple(row.memory_id for row in report.outcomes
                              if row.memory_id is not None),
                        facts_of(request.plan_binding),
                        store=WriterStore(self._writer, self._clock)), True)
                    blocked = not veto.clear
                    unsaid = veto.silent
                    remains.extend(veto.remains)
                if recheck:
                    previous = ledger.statement_receipt(scope.scope_id, request.plan_binding)
                    if previous is not None and previous.statement is not None:
                        remains.extend(RemainRef(row.surface, row.row_ref, row.kind,
                                                     row.count, row.part_id)
                                       for row in previous.statement.remains
                                       if row.kind == PublicRemainKind.BUNDLED.value)
                    if HOOKS.verdict_veto or HOOKS.verdict_authority:
                        checked = hook_verdict(
                            VerdictInput("agent_rechecked", "statement", None, None, ()), True)
                        blocked |= not checked.clear
                        unsaid |= checked.silent
                        remains.extend(checked.remains)
                result = check_outcome(
                    self._writer, scope, before.wish, before.rows, clock=self._clock,
                    applied=_applied_all(report.outcomes), remains=remains, blocked=blocked,
                    announced=before.announced, request=original, refused=stays | called)
            # Check removes announced losses from its public findings.
            # Only a remaining bundle on the target itself is a whole take.
            bundled = {item.row_ref for item in result.remains
                       if item.surface == Surface.MEMORY_HEAD.value
                       and item.kind == PublicRemainKind.BUNDLED.value}
            outcomes = tuple(
                row.model_copy(update={"outcome": "taken_whole"})
                if row.outcome == VERIFIED and row.memory_id in bundled else row
                for row in report.outcomes)
            whole = any(row.outcome == "taken_whole" for row in outcomes)
            account = self._account(scope, report, result.remains, unsaid=unsaid,
                                    swept=recheck, called=called, asked=record.request)
            left = told_remains(account, references(result.remains))
            status = VERIFIED if account.complete else INCOMPLETE
            if status == INCOMPLETE and left and _applied_all(report.outcomes) and (
                    not whole or any(row.kind != PublicRemainKind.BUNDLED.value for row in left)):
                outcomes = (*outcomes, _LEFT)
            # Approved collateral losses still need a public name. Do
            # not duplicate an effect already described by the apply.
            named = {row.memory_id for row in report.affected}
            losses = {row.row_ref for row in result.losses
                      if row.surface == Surface.MEMORY_HEAD.value and (
                          row.part_id is not None or row.row_ref in record.disclosed)}
            additional = tuple(ForgetStatementAffectedV1(memory_id=mid, effect="unreadable")
                               for mid in sorted(losses - named))
            save = (replacement and not recheck and not blocked and _applied_all(report.outcomes)
                    and any(row.outcome == VERIFIED for row in report.outcomes)
                    and (account.complete or bool(left) and all(
                        row.kind == PublicRemainKind.UNCHECKED.value for row in left)))
            report = replace(report, outcomes=outcomes, status=status, account=account,
                             affected=(*report.affected, *additional),
                             remains=left, save_replacement=save)
            return report

        def persist(report: StatementConfirmed) -> StatementConfirmed:
            if recheck:
                ledger.record_statement_recheck(
                    scope.scope_id, request.plan_binding, verified=report.status == VERIFIED,
                    account=None if report.account is None else report.account.public)
            else:
                stored = self.pending_replacement(report) if report.save_replacement else report
                self._keep_confirm_receipt(scope, request, stored)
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
        entry = self._entry(scope, asked=_asked_of(request))
        joined = None if entry is None else entry.request
        record = self._planned(scope, request.plan_binding)
        stays, called = self._stays(scope, record)
        with self._withhold_plan(scope, request, record) as (pending, beside), \
                gate_for(self._writer).operation(
                    scope.scope_id, [] if joined is None else [joined]), \
                self._owner.erasure_turn(scope), \
                arm_in_turn(self._writer, scope, route="statement",
                            plan_ref=request.plan_binding, clock=self._clock), \
                _ran_here() as ran, requesting(self._request_tags(scope, request)), \
                ExitStack() as active_parts:
            if (previous := replay()) is not None:
                return previous
            prepared = ledger.plan(scope.scope_id, request.plan_binding)
            approved = frozenset[str]()
            if prepared is not None and not prepared.from_add:
                approved = beside - set(pending)
            before = from_selection(
                self._writer, scope, request.plan_binding,
                [target.memory_id for target in request.targets], clock=self._clock,
                spans=request.spans, announced=approved)
            if prepared is None or not prepared.from_add:
                # A sealed loss warning is stronger than listing an opaque
                # target. Only a person confirming that exact preview can
                # accept it. No other loss on the same plan is covered.
                accepted = record.disclosed & record.part_marked & set(pending)
                before = replace(before, announced=before.announced | accepted)
            words = self._plan_text(scope, request, record)
            if record.words is not None and record.words.original is not None:
                words = self._writer.withheld_seal().open_words(
                    scope.scope_id, f"request:{request.plan_binding}", record.words.original)
            original = self._requested_values(words, lambda: self._memories(scope, past=True))
            ended = self.ended_values(scope, words) if record.held else {}
            active_parts.enter_context(applying_parts(before.reading))
            # A fact alone does not take its bearer. Still check possible links if the
            # selected rows account for every memory of that bearer.
            pending_matches = self._possible_people(
                scope, frozenset() if words and states_fact(words) and not record.name_or_all
                else record.bound_people | record.held_due, set(record.listed),
                naming=record.name_asked)
            if pending_matches:
                # The explicit statement route also supports stores without the optional
                # arm hook. Keep the same one-shot receipt for their follow-up answers.
                pending_plan = ledger.plan(scope.scope_id, request.plan_binding)
                if (pending_plan is not None and pending_plan.arm_seq is None
                        and pending_plan.ended_at is None):
                    ledger.arm(scope.scope_id, request.plan_binding, seq=self._commit_seq(),
                               epoch=self._epoch(scope))
            ties = self._kept_ties(scope, request, record) if record.held else frozenset[str]()
            report = self._confirm_report(scope, grant, request, ran)
            if record.held and _applied_all(report.outcomes):
                hidden = self._missing_reword_support(scope, record.rewordings)
                if hidden:
                    report = replace(report, remains=(*report.remains, *hidden))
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
                        report = replace(
                            report, outcomes=(*report.outcomes, match),
                            leads=(*report.leads, LeftV1(memory_id=memory_id, unread=True)))
            if record.held:
                report = _collect_losses(ties, report, record.part_marked)
            report = settle(report)
            if request.spans and report.status == VERIFIED:
                from quotemem.store.add_review import close_forgotten

                close_forgotten(self._writer, scope.scope_id, request.spans, self._clock(),
                                self._plan_text(scope, request, record))
            self._record_confirmed(scope, request, report)
            persist(report)
            # The plan is kept until its receipt is: a death before that confirms it again.
            self._record_kept(scope, 0, plan=request.plan_binding)
            return report

    def _keep_confirm_receipt(
        self, scope: ScopeV1, request: MemoryForgetStatementRequestV1, report: StatementConfirmed,
    ) -> None:
        """Keep the verdict and its dispositions with the armed statement plan."""
        ledger = ledger_of(self._writer, self._clock)
        plan = ledger.plan(scope.scope_id, request.plan_binding)
        if plan is None or plan.arm_seq is None:
            return
        verified = report.status == VERIFIED
        remains = [] if verified else answer_remains(report.remains or applied_remains())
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
                        part_id=row.part_id,
                    ) for row in remains],
                    reports_counts=report.forgotten is not None,
                    request_digest=integrity_digest(request.model_dump(mode="json"))
                    if plan.request_key is not None else None,
                    account=None if report.account is None else report.account.public,
                    record=ContentBindingDigest(report.record) if report.record else None,
                ),
            ),
        )

    def _record_confirmed(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                          report: StatementConfirmed) -> None:
        """Record the request's confirmation, with what it removed and withheld.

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
        verified = report.status == VERIFIED
        self._record_handled(
            scope, entry.request, statement="forgotten" if verified else None,
            forgotten=report.forgotten or 0, withheld=report.restated or 0)

    def _beside(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                record: _PlanRecord) -> frozenset[str]:
        """The memories a confirmed plan showed as going with its targets: those it listed as
        forgotten and every bare name. Any other listed memory only loses words of a quote. It
        tells a fact of its own and stays, unless the request takes a name or all of someone:
        then what is about nobody but the targets' own people goes with them."""
        if not record.held:
            return frozenset()
        reworded = {plan.memory_id for plan in record.rewordings}
        if record.name_or_all:
            return record.listed - reworded
        words = self._plan_text(scope, request, record) or ""
        objects = requested(words, complete=True) or [words]
        someone = len(objects) == 1 and (
            whole_referent(objects[0]) is not None or bare_tie(objects[0]) is not None)
        people = frozenset[str]().union(*(_entities(head) for head in self._heads(
            scope, [target.memory_id for target in request.targets]).values())) if (
            someone) else frozenset[str]()
        others = sorted(record.listed - record.residue)
        return ((record.listed & record.residue) | {
            memory_id for memory_id, head in self._heads(scope, others).items()
            if naming_only(head) or (about := _entities(head)) and about <= people}) - reworded

    def _agreed(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        record: _PlanRecord, wordings: Sequence[ForgetRewordV1],
        spans: Sequence[QuoteSpanV1],
    ) -> str:
        """The record of what the confirmed plan showed, every row as the person read it: the
        targets and the memories listed to go with them, whole; the memories it rewords, with
        the wording they become; and the sentences. A repeated confirmation finds the same.

        Every forget of the confirmation is admitted under a list this record makes
        (`Previews.consent`). What a check finds later is named in the answer, never taken.
        """
        previews = Previews(self._writer, self._clock)
        if record.request is not None:
            # The prepare settled the request's own record: its shown line is the list.
            previews.accept(scope, record.request, str(request.plan_binding))
            return record.request
        whole = {target.memory_id for target in request.targets
                 if self._state(scope, target)[0] == "pending"}
        worded = {wording.memory_id: wording for wording in wordings}
        rows = [ShownRow(row.memory_id, row.revision_id, row.statement,
                         None if row.memory_id in whole else worded[row.memory_id].statement)
                for row in self._rows(scope, sorted(whole | worded.keys()))
                if row.memory_id in whole or (
                    statement_digest(row.statement) == worded[row.memory_id].base_digest)]
        if not rows and not spans:
            return ""
        shown = previews.show(
            scope, grant, key=str(request.plan_binding), expires=request.expires_at,
            rows=rows, sources=spans)
        previews.accept(scope, shown, str(request.plan_binding))
        return shown

    def _confirmed_list(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1) -> str:
        """The record of the list an earlier attempt of this confirmation carried out, also
        after the plan's time, and once the attempt ended with a receipt; "" without one."""
        kept = self._kept_plan(scope, request.plan_binding, accepted_at=request.expires_at - 1)
        receipt = ledger_of(self._writer, self._clock).statement_receipt(
            scope.scope_id, request.plan_binding)
        ended = receipt.statement.record if receipt and receipt.statement else None
        return Previews(self._writer, self._clock).confirmed(
            scope, next((row.record for row in kept if row.record is not None), ended),
            key=str(request.plan_binding))

    def _asked_left(self, scope: ScopeV1, previews: Previews, record: str | None,
                    before: Mapping[str, CandidateRow]) -> LeftOpen:
        """Where the asked words can still be read, by the searches every route has
        (`ForgetCore.left_open`)."""
        live = previews.voted(scope, record) if record else None
        if self._core is None or live is None:
            return NOTHING_OPEN
        core = self._core
        if self.source_before is not None:
            from quotemem.service.forget_statement import StatementForget

            earlier = cast(StatementForget, self).within(scope, self.source_before)
            core = earlier._core or core
        return core.left_open(
            scope, live, live.answer.numbers if live.answer else live.taken, before)

    def _account(self, scope: ScopeV1, report: StatementConfirmed,
                 findings: Sequence[Finding | RemainRef], *, unsaid: bool, swept: bool,
                 called: Set[str], asked: str | None) -> Account:
        """The account of the confirmed list, closed with what every check found. The memories
        that only say what somebody is ``called`` (`_stays`) are no places of it. ``asked`` is
        the record of the request the plan was made for."""
        previews = Previews(self._writer, self._clock)
        live = previews.voted(scope, report.record) if report.record else None
        found = places(self._writer, findings, voted=live is not None and any(
            unit.votes for unit in live.units))
        leads = LeftOpen(
            report.leads, report.stop, report.given,
            (*report.ruled_out, *(LeftV1(memory_id=memory_id) for memory_id in sorted(called))),
        ).joined(LeftOpen(found.left))
        checking = unsaid or found.stop is not None
        account = previews.settle(scope, report.record, self._candidate_rows, leads=leads,
                                  failed=not _applied_all(report.outcomes),
                                  swept=swept, values=swept, checking=checking) if report.record \
            else None
        # Everything had gone before the first attempt, so no list was carried out: what the
        # checks found is all, and how far the request itself was searched.
        request = previews.voted(scope, asked) if asked else None
        return account or Account.found(
            leads if _applied_all(report.outcomes) and not checking
            else leads.joined(LeftOpen(stop=UNFINISHED)),
            request.topic.search if request and request.topic else None)

    def _left_beside(self, scope: ScopeV1, record: _PlanRecord) -> LeftOpen:
        """What a confirmed plan did not list and is still open. A selection asks this after its
        last page; one confirmation names each place itself. What the votes did not settle and
        what nobody read stands in the request's record, and settling that record names it."""
        if not record.held or (
                record.request is not None and self._judged_record(scope, record) is None):
            return LeftOpen(stop=UNFINISHED)  # Nothing says any more what the request reached.
        return self._asked_left(
            scope, Previews(self._writer, self._clock), record.request, {}).joined(LeftOpen(
                tuple(LeftV1(memory_id=row.memory_id) for row in self._memories(scope, past=True)
                      if row.memory_id in record.standing),
                UNFINISHED if record.cut or record.unchecked_sentences else None))

    def _forget_shown_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementRequestV1,
        spans: Sequence[QuoteSpanV1], *, consent: ConsentV1,
        rewordings: Sequence[ForgetRewordV1], naming: ForgetSeedV1 | None,
    ) -> ForgetStatementOutcomeV1:
        """Forget the plan's sentences that no memory forget withheld, under its list. The seed
        the prepare sealed in its own intent is used again; that intent itself ends."""
        seed = None
        if request.span_intent is not None:
            with self._writer.write_scope():
                stored = self._writer.get_control(request.span_intent)
            if stored is not None:
                kept = ForgetIntentV1.model_validate(stored["value"])
                seed, naming = kept.seed, kept.naming or naming
            self._owner.expire_intent(request.span_intent, refused=True)
        seed = seed or self._planned_seed(request.targets)
        if seed is None and self._core is not None:
            seed = self._core.asked_seed(scope, consent.request.rsplit(":", 1)[1])
        seed = seed or self._seed(scope, "", spans, None)
        try:
            intent = self._owner.prepare_spans(
                scope, grant, session_id=request.client_session_id, spans=spans, seed=seed,
                rewordings=rewordings, requests=_REQUESTS.get(), naming=naming,
                consent=consent).intent_key
        except PlanExceeds:
            # The store refused the edit before admission. Leave its support intact and
            # run the usual read-back to report what remains alongside earlier changes.
            return _LEFT
        return self._forget_spans(scope, grant, request.client_session_id, spans, intent=intent)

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
        record = self._planned(scope, request.plan_binding)
        if not record.held and (has_pending or carry):
            # The plan's record (what it named and what the judge confirmed) is gone,
            # evicted by newer plans: without it the confirmation would take less than the
            # prepare named, so it refuses and the user prepares again.
            raise QuoteMemError("intent_expired", "The statement plan is no longer held")
        if all_pending and not any(self._earlier_attempts(scope, request)):
            self._check_unchanged(scope, request)
        cover = self._target_quotes(request.targets)
        # A request for a modifier alone keeps the thing's other facts, as its prepare planned
        # (`_modifier`).
        modifier = record.held and record.modifier
        planned = {target.memory_id for target in request.targets}
        # The statements of what the plan forgets, read before it is (`_leftovers`).
        told = [row.statement for row in self._rows(scope, sorted(planned))]
        # The memories the plan rewords instead of taking; the sentences it
        # withholds of one known only from them are the forgotten memories' quotes too.
        wordings = self._wordings(scope, request.plan_binding, record) \
            if record.held and (has_pending or carry) else ()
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
            record.held and record.nickname)
        found_names = self._names(
            scope, namers, ties=not nick, aliases=nick, every=not nick,
            person=self._asked_person(record))
        # The name of an entity two people share goes only where the plan's targets about it
        # and the memories it rewords (which gave the name) are told (``within``, as its
        # prepare scoped it from the memories naming the asked tie, `_referent_namers`).
        planned_rows = self._rows(scope, sorted(planned))
        scoped = sorted({*planned, *(wording.memory_id for wording in wordings)})
        planned_heads = self._heads(scope, scoped)
        within: Within = {entity: self._sentence_scope(scope, [
            row for row in self._rows(scope, scoped) if (head := planned_heads.get(row.memory_id))
            is not None and entity in {head.entity_id, *head.about_entity_ids,
                                       *(entry.entity_id for entry in given_naming(head.naming))}])
            for entity in ({entity for entity, _ in found_names} & self._ambiguous(scope)
                           if found_names else ())}
        names = self._forgotten_names(scope, frozenset(), found_names, uncertain=False,
                                      within=within)
        if record.held and record.name_asked and not nick and (
                asked_for := self._judged_record(scope, record)) and asked_for.question:
            from quotemem.service.forget_statement import StatementForget

            names -= names_kept(cast(StatementForget, self), scope, asked_for, {
                number for line in asked_for.question.shown for number in line}, names)
        name_ties = self._tie_words(scope, namers) if names else {}
        # What the store records of the people the plan takes, read before they go.
        bound = record.bound_people if record.held else frozenset[str]()
        whole_people = self._people_taken(bound, planned_heads)
        named_people = frozenset(entity for entity, _ in names) if (
            record.held and record.name_asked and not nick
        ) else frozenset[str]()
        people = self._person_records(scope) if whole_people | named_people else {}
        # A name request can pick a project by its old name. Do not
        # expand it to the new name independently given in this same Add.
        # Keep checking every other name and the original requested values.
        plan = ledger_of(self._writer, self._clock).plan(scope.scope_id, request.plan_binding)
        previews = Previews(writer, self._clock)
        if named_people and plan and plan.from_add:
            asked_name = self._plan_text(scope, request, record)
            voted = previews.voted(scope, record.request) if record.request else None
            if asked_name and voted and voted.said.evidence:
                # Another row may give the replacement on its own, without a rewording.
                for entity, name in self._names_beside(
                        scope, voted.said.evidence, asked_name, names, named_people):
                    names = names - {(entity, name)}
                    if entity in people:
                        people[entity] = replace(
                            people[entity], names=people[entity].names - {name})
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
        raw = None if request.targets else self._plan_text(scope, request, record)
        # A correction may lose its support in this very operation. Retain the
        # two ends in memory for the read-back only, never in a stored receipt.
        asked_spellings = {name for _, name in names}
        if raw:
            asked_spellings.update(self._asked_spellings(raw))
        corrections = self._open_renames(scope, asked_spellings) if not nick else set[str]()
        told_sentences = self._told_sentences(
            scope, people, whole_people,
            None if raw is None or record.name_asked else self._unrecorded_name(scope, raw))
        kept = {row.memory_id for row in request.candidates} - planned
        # Every memory readable before, with its quotes: what the confirmation makes
        # unreadable must leave none of its sentences wholly readable (`_left_shown`).
        before_rows = self._memories(scope, past=True)
        covered_fields = {row.memory_id for row in before_rows
                          if raw and request.spans and not wordings and row.memory_id in kept
                          and self._single_field(scope, raw, row, request.spans)}
        details = self._asked_details(
            self._plan_text(scope, request, record), before_rows, set(scoped),
            reworded={wording.memory_id: wording.statement for wording in wordings},
        ) if record.held and scoped else []
        before = {row.memory_id for row in before_rows}
        current_before = {row.memory_id for row in self._memories(scope)}
        # Only a confirmation without a kept record compares heads for held links.
        heads_before = {} if record.held else self._current_heads(scope)
        # The user's words of the fact tombstone the bundled targets, as the plan's record
        # keeps them, embedded at most once for every check of this attempt when it keeps no
        # vector (`_plan_words`). Without their vector a bundled target's own statement is
        # tombstoned: safe, though its unrelated fact is then checked as forgotten too.
        words = privacy_epoch.memo(maxsize=1)(partial(self._plan_words, scope, request, record))
        seed = words() if request.bundled and has_pending else None
        # A request for all of who or what a name names tombstones the name too, when what
        # the plan takes or rewords shows it (`_naming_seed`), with the vector of the words.
        naming = self._naming_seed(
            self._plan_text(scope, request, record) if record.whole else None, [
                *told, *(head.statement for head in self._heads(
                    scope, [wording.memory_id for wording in wordings]).values())], words)
        # The record ends with the write: what nobody read is taken from it now.
        judged = self._judged_record(scope, record)
        links = shared_citations(
            scope, self._candidate_rows.heads, judged.units, set(planned)) if judged else ()
        subjects = subject_only(scope, self._candidate_rows.heads, judged, set(planned))
        agreed = self._agreed(scope, grant, request, record, wordings, request.spans) if (
            has_pending or carry) else ""
        if not agreed and (has_pending or carry):
            return StatementConfirmed((), stop=UNFINISHED)
        # A resend that has nothing to change answers for the list its first attempt changed.
        confirmed = agreed or self._confirmed_list(scope, request)
        live = previews.voted(scope, confirmed) if confirmed else None
        cut_rows: Mapping[str, CandidateRow] = {} if (
            self._core is None or live is None or live.answer is None) else (
                self._core.cut_rows(scope, live, live.answer.numbers))

        lists: list[ConsentV1] = []

        def listing(memory_id: str | None = None) -> ConsentV1:
            # One list covers every forget of the confirmation: what an earlier one wrote
            # stays on it. Only a head that moved since (a dropped keyword) needs it anew.
            if not lists:
                lists.append(previews.consent(scope, agreed))
            item = None if memory_id is None else writer.get_row("item", memory_id)
            if item is None or any(named.revision_id == item["current_revision_id"]
                                   for named in lists[0].item(str(memory_id))):
                return lists[0]
            return previews.consent(scope, agreed)

        def still(given: ConsentV1) -> list[ForgetRewordV1]:
            worded = given.reworded()
            heads = self._heads(scope, [wording.memory_id for wording in wordings])
            return [wording for wording in wordings if wording.memory_id in worded
                    and (head := heads.get(wording.memory_id)) is not None
                    and head.statement_digest == wording.base_digest]

        outcomes: list[ForgetStatementOutcomeV1] = []
        # The plan's sentences alone, never the targets' quotes: what the request's record keeps,
        # as an in-chat forget counts (`StatementConfirmed.restated`).
        restated = 0
        # Capture the heads before the transaction changes them.
        planned_heads = self._heads(scope, [target.memory_id for target in request.targets])
        reworded_heads = self._heads(scope, [wording.memory_id for wording in wordings])
        # What the forgets may withhold, read before they run: the targets' quotes, the plan's
        # sentences and the prepared claim's late ones (``carry``) that no forget has withheld
        # yet (`_unwithheld`); the answer counts those withheld after, each sentence once
        # (`sentence_count`).
        unwithheld = self._unwithheld([
            *(quote for head in planned_heads.values() for quote in head.quote_spans),
            *request.spans, *carry])
        with self._writer.write_scope():
            intact = [span for span in unwithheld if self._unheld(span, whole=True)]
        # A memory drawn from an agreed sentence since the prepare is on the list with it.
        late = [] if not agreed else [ForgetStatementTargetV1(
            memory_id=row.memory_id, expected_revision_id=row.revision_id,
            expected_content_hash=IntegrityDigest(row.content_hash))
            for row in self._rows(scope, sorted({
                item.memory_id for item in (listing(), previews.drawn(scope, agreed))[1]}
                - planned))]
        planned |= {target.memory_id for target in late}
        told += [row.statement for row in self._rows(scope, [row.memory_id for row in late])]
        beside = sorted(self._beside(scope, request, record) - planned)
        # The message that asks is stored already when its Add carries out the plan.
        own = self._unwithheld(previews.own_words(scope, agreed)) if agreed else []
        if agreed and carry:
            carry = list(within_sources(carry, listing().sources))
        # One confirmation can name more sources than fit in a single write.
        room = max(0, MAX_RESTATING_SPANS - len(own))
        carry, later = carry[:room], carry[room:]
        # All targets go in one forget, so a death leaves all of them or none.
        targets = [*request.targets, *late]
        before_death, edited, held_back = self._earlier_attempts(scope, request)
        groups = joined([target.memory_id for target in targets
                         if self._state(scope, target)[0] == "pending"],
                        {} if seed is None else dict.fromkeys(request.bundled, seed))
        together: dict[str, ForgetStatementOutcomeV1] = {}

        def run(target: ForgetStatementTargetV1, restating: Sequence[QuoteSpanV1],
                companions: Sequence[ForgetStatementTargetV1] = ()) -> ForgetStatementOutcomeV1:
            given = listing(target.memory_id) if self._state(scope, target)[
                0] == "pending" else None
            return self._forget(
                scope, grant, request.client_session_id, target, restating=restating,
                seed=seed if target.memory_id in request.bundled else None,
                allowed=record.allowed,
                listed=None if given is None else given.whole(),
                modifier=modifier, rewordings=() if given is None else still(given),
                asked=record.asked,
                name_asked=record.name_asked, naming=naming,
                consent=given, companions=companions)

        for target in targets:
            mine = target.memory_id
            group = next((group for group in groups if mine in group), [mine])
            if mine not in together and len(group) > 1:
                lead, *rest = (next(row for row in targets if row.memory_id == memory)
                               for memory in group)
                outcome = run(lead, [*carry, *own], rest)
                if outcome.outcome == "verified":
                    together |= {row.memory_id: outcome.model_copy(update={
                        "memory_id": row.memory_id}) for row in (lead, *rest)}
                    restated += len(carry)
                    carry, own = [], []
                groups.remove(group)  # refused together, each alone says which
            if mine in together:
                outcomes.append(together[mine])
                continue
            outcome = run(target, [*carry, *own])
            if outcome.outcome == "verified":
                # The first forgotten memory withholds the plan's sentences with its quotes; its
                # receipt counts them.
                restated += len(carry)
                carry, own = [], []
            outcomes.append(outcome)
        if carry or later:
            given = listing()
            for page in batched((*carry, *own, *later), MAX_RESTATING_SPANS):
                outcomes.append(self._forget_shown_spans(
                    scope, grant, request, page, consent=given, rewordings=still(given),
                    naming=naming))
        elif request.spans and not request.targets:
            outcomes.append(ForgetStatementOutcomeV1(memory_id=None,
                                                     outcome="forgotten_earlier"))
        restated += sum(row.withheld_spans or 0 for row in outcomes if row.outcome == "verified")
        mentions: list[RemainRef] = []
        # The memories the prepare showed as going with the targets, each for its support
        # alone: what replaced one of them stays.
        # One that still tells a fact of its own stays too: the finder names the others, the
        # list binds it.
        for row in () if not beside or not agreed else self._leftovers(
                scope, cover, names, name_ties, told, within, None,
                record.residue, modifier, request.spans):
            if row.memory_id not in beside:
                continue
            given = listing(row.memory_id)
            if row.memory_id in given.whole():
                self._forget(
                    scope, grant, request.client_session_id, ForgetStatementTargetV1(
                        memory_id=row.memory_id, expected_revision_id=row.revision_id,
                        expected_content_hash=IntegrityDigest(row.content_hash)),
                    listed=given.whole(), support_only=True, modifier=modifier, consent=given)
        # A memory the forgets left unreadable that ties a name gives it too (`_asked_names`).
        lost = sorted(before - {row.memory_id for row in self._memories(scope, past=True)}
                      - planned)
        more_names = frozenset[tuple[str, str]]() if nick else self._names(scope, [
            memory_id for memory_id, snapshot in self._heads(scope, lost).items()
            if _head_tie(snapshot) is not None], ties=True)
        if more_names - names:
            names = names | self._forgotten_names(scope, frozenset(), more_names,
                                                  uncertain=False)
            name_ties = {**self._tie_words(scope, lost), **name_ties}
        # What another Add stored after the prepare read the scope was judged against the
        # tombstones before these forgets wrote theirs: it is judged against them now, and
        # what restates them goes too, before anything is recorded or answered.
        swept_spans, unnamed, seeded = self._confirm_swept(
            scope, grant, request, list(ran), outcomes, words, mentions,
            record.request)
        swept = self._withheld_now(swept_spans)
        restated += len(swept) + sum(span in request.spans for span in held_back)
        # Each sentence once, however many forgets withheld it: a receipt counts its own
        # forget's spans, so two targets quoting one sentence both count it.
        # A precise mask can remove a predicate without its sentence's
        # other words. Count that sentence once, without promising those
        # remaining bytes as withheld to any consent or repeat check.
        with self._writer.write_scope():
            touched = [span for span in intact if self._unheld(span)
                       and not self._unheld(span, whole=True)]
        withheld = sentence_count(
            [*self._withheld_now(unwithheld), *touched, *swept, *held_back])
        if record.held:
            # Follow current links from the plan's pinned IDs, even when the sets are empty.
            apart = self._held_due(scope, (), record.bound_people, recorded=record.held_due)[
                1] if record.bound_people or record.held_due else []
        else:
            apart = self._held_left(scope, heads_before) if heads_before else []
        # One the plan reworded without that person is what it keeps of the others.
        stated = {(wording.memory_id, wording.statement) for wording in wordings}
        held_left = [LeftV1(memory_id=row.memory_id) for row in apart
                     if (row.memory_id, row.statement) not in stated]
        # A retry has no new work for a wording already written. Report it from this
        # request's changes only if the memory still says what the plan showed.
        prior = () if wordings else tuple(
            plan for plan in record.rewordings if plan.memory_id in edited)
        removed, affected = self._lost(scope, before, kept, wordings or prior)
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
                *(text for text in withheld_texts(self._writer, request.spans) if text)]
        older = [row.statement for row in gone if row.memory_id not in current_before
                 and row.memory_id not in planned and row.memory_id not in request.bundled
                 and _shares_taken(row.statement, took)]
        facts = [*(row.statement for row in planned_rows
                   if row.memory_id not in request.bundled), *older]
        # What the prepare showed as going with the targets that is still read, and what it
        # planned to reword that still reads as before.
        plans = {} if not record.held else {
            plan.memory_id: plan.statement for plan in record.rewordings}
        shown = set[str]() if not record.held else (
            set(beside) - unseen - planned - set(plans))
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
        sentences = [text for text in withheld_texts(self._writer, request.spans) if text]
        others = [row.statement for row in gone
                  if row.memory_id not in planned and row.statement not in older]
        digests = record.named if record.held else frozenset[ContentBindingDigest]()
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
        open_places = self._asked_left(scope, previews, confirmed, cut_rows)
        stop = open_places.stop
        leads = [*open_places.left, *self._messages_left(
            scope, grant, request.client_session_id, previews, confirmed)]
        leads += self._finds(
            scope, request.spans, facts, gone=gone, listed=listed,
            taken=[*told, *older], reworded=reworded, read=read,
            kept=staying(live) if live else frozenset(),
            older=before - current_before, values=list(dict.fromkeys(values)),
            digests=digests, fact=record.told if record.held
            else frozenset[ContentBindingDigest](),
            hidden={row.memory_id for row in affected if row.effect == "unreadable"},
            near=[*own, *bundles, *sentences, *others, *older],
            named=self._tied_left(scope, told, names, request.statement) if (
                not nick and record.held and record.name_asked)
            else (), held=held_left)
        told_left = self._told_left(scope, people, whole_people | named_people, told_sentences)
        # A name the store itself ties to the person may still be readable somewhere.
        leads += self._person_left(scope, people, whole_people, named_people) if people else []
        leads += map(left_span, self._unrecorded_spans(scope, raw) if raw is not None else ())
        if unnamed or record.cut:
            # Its bound cut the plan, or a repeated confirmation cannot name a tombstone its
            # earlier attempt may have reused: the request's next round reads what is left.
            stop = UNFINISHED
        if seeded is not None:
            # Only other requests' forgets took a target: the user's words become this
            # confirmation's own tombstone, last, so an attempt that fails before reads the
            # same tombstones again (`_seed_words`).
            self._seed_words(scope, grant, request.client_session_id, *seeded)
        # A message still telling, or possibly telling, of someone it took is named as left.
        # The unkeyed parse retains the words but may lose the name kind.
        # Check names actually removed, including names on shared targets.
        if record.held and not nick:
            evidence = self._spelling_evidence(scope, asked_spellings, corrections)
            if evidence:
                told_left = sorted(set(told_left) | evidence.keys())
                outcomes.append(ForgetStatementOutcomeV1(
                    memory_id=None, outcome="left_readable", message=SPELLING_HELP,
                    possible_matches=sorted({word for row in evidence.values() for word in row})))
        # The words a forgotten memory was drawn from tell its fact as it did: one whole support
        # of it, never a piece another fact of the sentence shares ("last week").
        with self._writer.write_scope():
            whole_quotes = {
                readable_at(row.quotes[at]) for row in planned_rows
                if row.memory_id not in request.bundled and row.memory_id not in now
                and (row.memory_id, row.revision_id) not in subjects
                for group in row.groups or (tuple(range(len(row.quotes))),)
                if group and all(self._unheld(row.quotes[at], whole=True) for at in group)
                for at in group}
        whole_messages = still_joined(scope, self._candidate_rows.heads, links, self._quote_texts)
        remains = (*sorted(whole_quotes, key=lambda row: (row.row_ref, row.spans)), *(
            RemainRef(Surface.EVIDENCE.value, message, PublicRemainKind.READABLE.value)
            for message in sorted({*whole_messages, *told_left})))
        # A memory that still shows the name asked to go keeps its other fact: it stays, and the
        # answer says which one.
        telling = sorted(row.memory_id for memory_id, row in now.items()
                         if memory_id in record.listed and memory_id not in unseen
                         and memory_id not in plans
                         and any(shows(row.statement, name) for _, name in names)) if (
            record.held and record.name_asked and not nick) else []
        # What the preview said it leaves in doubt: still read as it was, it is named.
        telling = sorted({*telling, *(
            mid for mid in record.standing if mid in now and mid not in plans)})
        remains = (*remains, *(RemainRef(Surface.MEMORY_HEAD.value, memory_id,
                                         PublicRemainKind.READABLE.value)
                               for memory_id in telling))
        remains = (*remains, *dict.fromkeys(mentions))
        if details:
            remains = (*remains, *self._readable_pairs(scope, lambda text: any(
                cut.told_by(text) and words_exclusion(source.statement, text) is None
                for cut, source in details)))
        if record.name_asked and not nick:
            remains = (*remains, *self._namesake_left(scope, names, name_ties))
        if record.unchecked_sentences:
            stop = UNFINISHED
        if (not planned and not removed and not reworded and request.spans
                and not remains and not leads and _applied_all(outcomes)):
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
                outcomes = [row.model_copy(update={
                    "outcome": "left_readable", "receipt": None, "receipt_ref": None,
                }) for row in outcomes]
        losses = _other_losses(before_rows, affected, planned, whole=(
            record.whole and not record.name_asked))
        losses -= covered_fields
        # A whole take can also remove a supported fact when one of the
        # statements inherited the attribute and could not be reworded.
        if details:
            kept_facts = {row.statement for mid, row in now.items() if mid not in unseen}
            losses |= {source.memory_id for cut, source in details
                       if source.memory_id in unseen and cut.statement not in kept_facts}
        # A span-only forget can erase the head it was meant to reword.
        # There is no per-memory outcome for that loss.
        missed = {mid for mid, text in plans.items()
                  if mid not in now or now[mid].statement != text}
        losses |= record.part_marked & (unseen | missed)
        return StatementConfirmed(tuple(outcomes), len(removed) + len(before_death), withheld,
                                  tuple(affected), remains, restated=restated, lost=losses,
                                  record=confirmed, leads=tuple(leads), given=open_places.given,
                                  ruled_out=open_places.ruled_out, stop=stop)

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
        evidence: set[RemainRef] = set()
        memories: set[str] = set()
        independent = False
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)
        with self._writer.write_scope():
            parts = {key: original_evidence(self._writer, key)
                     for key in {span.evidence_id for span in spans}}
        for span, text in zip(spans, withheld_texts(self._writer, spans), strict=True):
            part = parts[span.evidence_id]
            if part is None or part["state"] != "active" or not text:
                continue
            # Even a clipped noun inside a request belongs to that request.
            base = part["byte_start"]
            ranges = parsed(part["request_id"]).get(part["ordinal"])
            if _covered(span.byte_start - base, span.byte_end - base, _request_cuts(part, ranges)):
                continue
            # A previous assistant assertion can itself be the requested
            # original text. The reply to the instruction proves no removal.
            independent |= part["role"] == "user" or not parsed(part["request_id"])
            # A surviving name or a separate clause supports only its own fact.
            # Look for the same single assertion, quoted in full by a memory that still
            # states it, and for a substantive part of that assertion still showing.
            pieces = self._quote_pieces([span])
            if len(clauses(text)) == 1:
                linked = {row.memory_id for row in rows if _overlaps(span, row.quotes)
                          and any(_words(quote) == _words(text)
                                  for quote in withheld_texts(self._writer, row.quotes))}
                memories.update(linked)
                if linked and any(clauses(piece) for piece in pieces):
                    evidence.add(readable_at(span))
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
                        evidence.add(readable_at(sentence))
                        memories.update(linked)
        if independent and not evidence and not memories:
            return None
        return (*(RemainRef(Surface.MEMORY_HEAD.value, key, PublicRemainKind.READABLE.value)
                  for key in sorted(memories)),
                *sorted(evidence, key=lambda row: (row.row_ref, row.spans)))

    def _tied_left(self, scope: ScopeV1, told: Sequence[str], names: Set[tuple[str, str]],
                   words: str | None) -> list[LeftV1]:
        """The current memories in which a forget of a name left a name its targets tied to
        someone of the user's readable: "Sofia" of a target "Sofia is the user's wife." or "The
        user's wife is Sofia." (`tied_name`, `told_tie`, a tie the request's ``words`` ask when
        they are known, `asked_by`) that a current memory still shows where a name stands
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
            return []
        found: list[LeftV1] = []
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
                found.append(LeftV1(memory_id=row.memory_id))
        return found

    def _wording_namers(self, scope: ScopeV1, wordings: Sequence[ForgetRewordV1]) -> list[str]:
        """A namesake losing only a trailing aside keeps the name it gives."""
        ids = [row.memory_id for row in wordings if row.substitution]
        heads = self._heads(scope, ids) if ids else {}
        return [row.memory_id for row in wordings
                if row.memory_id not in heads or not deletes_span(
                    heads[row.memory_id].statement, row.statement, row.substitution)]

    def _ended_matches(
        self, request: str, rows: Sequence[_Candidate],
    ) -> Iterator[tuple[_Candidate, Projection]]:
        """Read an explicit replacement from its statement and its own quote."""
        for row in rows:
            if row.other_only or len(row.quotes) != 1 or not _contrasts(row.statement):
                continue
            quote, = self._quote_texts(row.quotes)
            cut = ended_projection(request, row.statement, row.quotes[0], quote)
            if cut is not None:
                yield row, cut

    @staticmethod
    def _precedes(other: _Candidate, head: _Candidate, change: Projection, value: str) -> bool:
        """The older independent assertion has the same subject and predicate."""
        terms = token_seq(other.statement)
        current = token_seq(change.statement)
        old = token_seq(value)
        prefix = terms[:-len(old)]
        return (len(prefix) >= 2 and len(prefix) < len(current)
                and current[:len(prefix)] == prefix and terms[-len(old):] == old
                and len(other.quotes) == 1 and not other.other_only
                and not _overlaps(other.quotes[0], head.quotes))

    def ended_values(
        self, scope: ScopeV1, words: str | None = None, *, direct: str | None = None,
        mentions: Set[str] | None = None,
    ) -> dict[str, frozenset[str]]:
        """Bind both spellings before either can disappear, even on a span-only plan.

        A row selection refers to that assertion alone. A namesake or another
        field with the same old value is not evidence the selected row survived.
        These witnesses authorize no write and live only through the sweep.
        """
        if not words and not direct:
            return {}
        rows = self._memories(scope, past=True)
        prior = next((r for r in rows if r.memory_id == direct), None) if direct else None
        if direct and (prior is None or contrast_tail(prior.statement)):
            return {}
        request = prior.statement if prior else words
        found: dict[str, frozenset[str]] = {}
        for head, change in self._ended_matches(request or "", rows):
            if mentions is not None and head.memory_id not in mentions:
                continue
            contrast = contrast_tail(head.statement)
            old = contrast[1] if contrast else change.value
            if prior and not self._precedes(prior, head, change, old):
                continue
            for row in (head, prior):
                if row is not None:
                    for key in (row.memory_id, *(q.evidence_id for q in row.quotes)):
                        found[key] = found.get(key, frozenset()) | {old, change.value}
        return found

    def ended_remains(
        self, scope: ScopeV1, values: Mapping[str, frozenset[str]],
    ) -> tuple[RemainRef, ...]:
        """Read back the correction and its evidence, including readable history."""
        def visible(names: frozenset[str]) -> tuple[RemainRef, ...]:
            return self._readable_pairs(
                scope, lambda text: any(token_contained(v, text) for v in names))

        return tuple(ref for names in dict.fromkeys(values.values())
                     for ref in visible(names) if values.get(ref.row_ref) == names)

    def _asked_details(
        self, request: str | None, rows: Sequence[_Candidate], selected: Set[str], *,
        reworded: Mapping[str, str],
    ) -> list[tuple[Projection, _Candidate]]:
        """Bind the value before the write, without retaining its words in the receipt.

        A selected statement may inherit its modifier. For read-back alone
        another message can identify that same modifier on the same bearer.
        It never supplies bytes to a rewrite across messages.
        """
        if not request:
            return []
        colour = asks_colour(request)
        if not colour and not reworded:
            return []
        selected_rows = [row for row in rows if row.memory_id in selected]
        sources = {span.evidence_id for row in selected_rows for span in row.quotes}
        colours: set[str] = set()
        if colour:
            colours = {value for forms, _ in COLOURS for value in forms
                       if any(shows(row.statement, value) for row in selected_rows)}
        found: list[tuple[Projection, _Candidate]] = []
        cuts = quoted_projections(request, {
            row.memory_id: (row.statement, row.quotes, self._quote_texts(row.quotes))
            for row in rows if len(row.groups) == 1 and row.quotes
            and (row.quotes[0].evidence_id in sources
                 or any(shows(row.statement, value) for value in colours))
            and not words_exclusion(request, row.statement)
        }, colour=colour)
        for row in rows:
            cut = cuts.get(row.memory_id)
            if cut is None:
                continue
            if reworded.get(row.memory_id) == cut.statement or colour and any(
                    cut.told_by(other.statement) and not words_exclusion(
                        other.statement, row.statement) for other in selected_rows):
                found.append((cut, row))
        return found

    def _names_beside(
        self, scope: ScopeV1, evidence: tuple[str, str, int], asked: str,
        names: Set[tuple[str, str]], bearers: Set[str],
    ) -> set[tuple[str, str]]:
        """Names explicitly given beside a request for a different name of the same bearer."""
        named = {entity for entity, name in names if entity in bearers and shows(asked, name)}
        found: set[tuple[str, str]] = set()
        for head in self._current_heads(scope).values():
            for entry in given_naming(head.naming):
                entity, name = entry.entity_id, entry.name
                if entity not in named or shows(asked, name) or not shows(head.statement, name):
                    continue
                for span, text in zip(head.quote_spans, self._quote_texts(head.quote_spans),
                                      strict=True):
                    if not text or not shows(text, name):
                        continue
                    part = self._writer.get_row("evidence", span.evidence_id)
                    if part and (part["session_id"], part["request_id"],
                                 part["ordinal"]) == evidence:
                        found.add((entity, name))
        return found

    def _namesake_left(
        self, scope: ScopeV1, names: Set[tuple[str, str]], ties: Mapping[str, frozenset[str]],
    ) -> tuple[RemainRef, ...]:
        """Read back both the kept statements and what Search can still quote.

        An anchor on a namesake protects their own facts. It does not clear an
        explicit pairing of the forgotten role and spelling elsewhere in the text.
        A memory about the bearer that still states the name, as no wording without it was
        found, is named first.
        """
        kept = tuple(
            RemainRef(Surface.MEMORY_HEAD.value, memory_id, PublicRemainKind.READABLE.value)
            for memory_id, head in self._current_heads(scope).items() if any(
                entity in head.anchors and shows(head.statement, name)
                for entity, name in names))
        pairs = [(name, ties[entity]) for entity, name in names if ties.get(entity)]
        if not pairs:
            return kept

        def shows_pair(text: str) -> bool:
            return any(_names_bearer(text, name, words) for name, words in pairs)

        return tuple(dict.fromkeys((*kept, *self._readable_pairs(scope, shows_pair))))

    def _requested_values(
        self, words: str | None, before: Callable[[], Sequence[_Candidate]],
    ) -> Requested | None:
        """Bind the user's field to its translations before its quote disappears."""
        if not words:
            return None
        original = Requested.read(words)
        listing = original.listing
        if listing is None:
            return original
        fields = {field for row in before() if not row.other_only
                  if (field := listing.selects(row.statement, self._quote_texts(row.quotes)))}
        return replace(original, fields=frozenset(fields))

    def _readable_pairs(
        self, scope: ScopeV1, shows_pair: Callable[[str], bool], *,
        replacing: Set[str] = frozenset(), covering: Sequence[QuoteSpanV1] = (),
    ) -> tuple[RemainRef, ...]:
        """Find readable occurrences outside the exact rows and bytes of a proposed cut.

        After a write, pass neither exclusion to check what is actually visible.
        """
        memories = {mid for mid, _ in self._history_statements(
            scope, lambda mid, text: mid not in replacing and shows_pair(text))}
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)
        evidence: list[RemainRef] = []
        for part in self._scope_evidence(scope, shows_pair):
            ranges = parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))
            base = cast(int, part["byte_start"])
            cuts = [*_request_cuts(part, ranges), *(
                (span.byte_start - base, span.byte_end - base) for span in covering
                if span.evidence_id == part["object_id"])]
            evidence.extend(map(readable_at, shown_spans(part, shows_pair, cuts, whole=True)))
        return (*(RemainRef(Surface.MEMORY_HEAD.value, key, PublicRemainKind.READABLE.value)
                  for key in sorted(memories)),
                *sorted(evidence, key=lambda row: (row.row_ref, row.spans)))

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

    def _finds(
        self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], facts: Sequence[str], *,
        gone: Sequence[_Candidate] = (), listed: Sequence[_Candidate] = (),
        taken: Sequence[str] = (), reworded: Sequence[tuple[str, str]] = (),
        read: Set[str] = frozenset(), older: Set[str] = frozenset(),
        kept: Set[str] = frozenset(),
        values: Sequence[str] = (), digests: Set[ContentBindingDigest] = frozenset(),
        fact: Set[ContentBindingDigest] = frozenset(), hidden: Set[str] = frozenset(),
        near: Sequence[str] = (), named: Sequence[LeftV1] = (), held: Sequence[LeftV1] = (),
    ) -> list[LeftV1]:
        """Where a confirmation may have left readable what the plan said it forgets
        (`_left_told`, `_left_shown` with the memories ``older`` than it, `_left_reworded` over
        the Evidence ``read``), a value it forgot (`_left_named` of its ``values``, ``digests``
        and ``fact``, the memories it ``hidden`` and the texts ``near`` it), a name it forgot
        (``named``, `_tied_left`) or, ``held``, what an Add held apart from someone it took as a
        whole (`_held_left`) or that its prepare took by the Add's link (`_held_due`). The
        account decides what each place is."""
        found = {
            Reader.TIED_LEFT: named, Reader.HELD_LEFT: held,
            Reader.LEFT_TOLD: self._left_told(scope, spans, facts),
            Reader.LEFT_SHOWN: self._left_shown(
                scope, spans, facts, gone, listed, taken, older, kept),
            Reader.LEFT_REWORDED: self._left_reworded(scope, reworded, read),
            Reader.LEFT_NAMED: self._left_named(scope, values, digests, fact=fact, hidden=hidden,
                                                near=near)}
        return list(dict.fromkeys(place for left in found.values() for place in left))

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
                    near: Sequence[str] = ()) -> list[LeftV1]:
        """Where a read still shows a value a confirmation forgot (`forget_left`): one of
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
            return []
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

        memories = dict.fromkeys(
            memory_id for memory_id, statement in self._history_statements(
                scope, lambda memory_id, text: memory_id in hidden or read(text))
            if shown(statement) or memory_id in hidden and any(
                fact_name(value) for value in value_candidates(statement)))
        evidence = self._scope_evidence(scope, lambda text: bool(unknown) or (
            bool(fact) and not named_facts) or read(text))
        parsed = add_parsed(self._writer, scope, self._writer.bind_content)

        def read_ranges(part: Mapping[str, object]) -> tuple[ParsedRange, ...] | None:
            return parsed(str(part["request_id"])).get(cast(int, part["ordinal"]))

        return [*(LeftV1(memory_id=memory_id) for memory_id in memories), *(
            left_span(span) for part in evidence
            for span in shown_spans(part, shown, _request_cuts(part, read_ranges(part))))]

    def _judged_record(self, scope: ScopeV1, record: _PlanRecord,
                       ) -> ForgetRequestV1 | None:
        """The plan's request with its units and votes; None without one."""
        return None if record.request is None else Previews(
            self._writer, self._clock).voted(scope, record.request)

    def _stays(self, scope: ScopeV1, record: _PlanRecord,
               ) -> tuple[frozenset[str], frozenset[str]]:
        """The memories the plan's request leaves on purpose (`staying`), and those that only
        say what somebody of the fact it asks about is called."""
        voted = self._judged_record(scope, record)
        if voted is None or voted.question is None:
            return frozenset(), frozenset()
        left = staying(voted)
        if voted.whole or record.name_asked:
            return left, frozenset()
        # What somebody is called stays beside a fact about them, when the request says that
        # fact: "The user's sister is named Maya." beside "Maya lives in Lisbon".
        shown = {number for line in voted.question.shown for number in line}
        said = " ".join((USER, *asked_words(voted)))
        facts = [unit.item.memory_id for unit in voted.units if unit.item is not None
                 and unit.n in shown and unit.now and naming_value(unit.now) is None
                 and says_no_more(unit.now, said)]
        about = {head.entity_id for head in self._heads(scope, facts).values()} - {USER}
        judged = {unit.row for unit in voted.units}
        return left, frozenset(
            memory_id for memory_id, head in (self._current_heads(scope) if about else {}).items()
            if memory_id not in judged and naming_value(head.statement) is not None
            and about & {entry.entity_id for entry in given_naming(head.naming)})

    def _messages_left(self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
                       previews: Previews, record: str | None) -> list[LeftV1]:
        """The messages that still tell what the confirmed list took, read again by the one
        reader every route has (`StatementRescan._read_messages`)."""
        found = previews.voted(scope, record) if record else None
        if found is None or found.answer is None:
            return []
        read = self._read_messages(CarriedOut(
            scope, grant, session_id, found, frozenset(found.answer.numbers)))
        return [place for row in read.left if row.message for place in places_of(row)]

    def _scope_evidence(
        self, scope: ScopeV1, wanted: Callable[[str], bool], *, sessions: Set[str] = frozenset(),
    ) -> list[Mapping[str, object]]:
        """Read active matches and retain message order even across erased turns in sessions."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            return [row for row in _evidence_pages(txn, query)
                    if row["session_id"] in sessions
                    or row["state"] == "active" and wanted(row["text"])]

    def _missing_reword_support(
        self, scope: ScopeV1, rewordings: Sequence[ForgetRewordPlanV1],
    ) -> tuple[RemainRef, ...]:
        """Check the prepared rewrites against what the Writer wrote: the wording on the
        support its plan named. A quote the forget withheld hides the quote alone. A past
        memory is reworded too, and shows as one."""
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
                    # A memory that keeps its statement is not written again: only bytes of
                    # its quote go, and it stands on what is left of it.
                    same = plan.base_digest == statement_digest(plan.statement)
                    if (snapshot.statement == plan.statement
                            and (read.p_mem(item["lifecycle_state"], snapshot)
                                 or item["lifecycle_state"] != "active" and read.p_ver(snapshot))
                            and (same or any(
                                frozenset(snapshot.quote_spans[index] for index in group)
                                in promised for group in snapshot.support_groups))):
                        continue
                missing.append(RemainRef(Surface.MEMORY_HEAD.value, plan.memory_id,
                                         PublicRemainKind.PROTECTED.value))
        return tuple(missing)

    def _asked_person(self, record: _PlanRecord) -> _AskedPerson:
        """Whom the plan's request asked for by name, as its prepare recorded it."""
        return _AskedPerson() if not record.held else _AskedPerson(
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
                    if (row["version"] <= erased or row["version"] < reworded
                            or not read.p_old(row["version"], listed.get("history_from"))):
                        continue
                    if wanted is not None and not wanted(
                            memory_id, cast(str, row["snapshot"]["statement"])):
                        continue
                    snapshot = MemorySnapshotV2.model_validate(row["snapshot"])
                    if read.p_ver(snapshot):
                        found.append((memory_id, snapshot.statement))
        return list(dict.fromkeys(found))

    def _left_reworded(self, scope: ScopeV1, reworded: Sequence[tuple[str, str]],
                       read: Set[str] = frozenset()) -> list[LeftV1]:
        """Where a value a rewording left out with the words naming it as replaced (a contrast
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
            return []

        def shown(text: str) -> bool:
            return any(bool(code_spans(value, text)) if is_code(value) else shows(text, value)
                       for value in values)

        found = [LeftV1(memory_id=row.memory_id) for row in self._memories(scope)
                 if shown(row.statement)]
        writer = self._writer
        with writer.write_scope():
            evidence = [row for evidence_id in sorted(read)
                        if (row := original_evidence(writer, evidence_id)) is not None
                        and (row["scope_kind"], row["scope_id"]) == (
                            scope.scope_kind, scope.scope_id) and row["state"] == "active"]
        return [*found, *(left_span(span) for part in evidence for span in shown_spans(
            part, lambda text: shown(text) and _ASK_VERB.match(text) is None
            and not requested(text, complete=True)))]

    def _left_shown(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1], facts: Sequence[str],
                    gone: Sequence[_Candidate], listed: Sequence[_Candidate],
                    taken: Sequence[str], older: Set[str], kept: Set[str]) -> list[LeftV1]:
        """Where a confirmation left readable what it made unreadable or what its prepare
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
            return []
        found: list[LeftV1] = []
        writer = self._writer
        unseen = {row.memory_id for row in gone}
        current = self._memories(scope, past=True)
        present = {row.memory_id for row in self._memories(scope)} - unseen
        read = by_message_part(
            span for row in current if row.memory_id in present for span in row.quotes)
        past = [row for row in current
                if row.memory_id not in present and row.memory_id not in unseen]
        words = _vocabulary([row.statement for row in (*current, *gone)])
        olders = {*(row.memory_id for row in past), *(unseen & older)}
        dwelling = {place for text in (*taken, *withheld_texts(self._writer, spans)) if text
                    for place in _dwelling_places(text)}
        hidden = (*gone, *past) if taken or dwelling else ()
        said = grouped_quotes(writer, (row.quotes for row in hidden),
                              whole=(scope.scope_kind, scope.scope_id))
        shown = [(row, texts) for row, quotes in zip(hidden, said, strict=True)
                 if (texts := [text for text in quotes if text])
                 and not any(_overlaps(span, read.get(span.evidence_id, ()))
                             for span in row.quotes)
                 and not any(_ASK_VERB.match(text) is not None or requested(text, complete=True)
                             for text in texts)]
        with writer.write_scope():
            shown = [(row, texts) for row, texts in shown
                     if all(self._unheld(span, whole=True) for span in row.quotes)]
        corrections: dict[str, dict[str, str]] = {}
        for fact in taken:
            if prior := prior_assignment(fact):
                claim, head = prior
                corrections.setdefault(statement_digest(claim), {})[fact] = head
        for row, texts in shown:
            # A past assignment kept on purpose can be the value a correction denies.
            # Its quote still has to be checked for the replacement.
            compare = taken
            if row.memory_id in kept and row.memory_id not in unseen and (
                    replacements := corrections.get(statement_digest(row.statement))):
                compare = [replacements.get(fact, fact) for fact in taken]
            # A place is read only as a whole name of the memory's own, never as a word of a
            # longer one ("Leeds" of "The user's gym is Leeds Fitness.").
            whole = {run for value in forgotten_values(row.statement, [row.statement])
                     if (run := untitled(value))}
            values = {value for fact in compare
                      for value in _named_values([row.statement, *texts], fact)} | {
                place for fact in compare for place in _located_places(fact)
                if place in whole
                and any(_shows(place, part, words) for part in (row.statement, *texts))
                and _own_values(row.statement, [place])} | (
                _dwelling_places(row.statement) & dwelling if row.memory_id in olders
                else set[str]())
            if any(_value_shown(value, text, words) for value in values for text in texts) or (
                    values and all(value.isascii() for value in values)
                    and not any(_LATIN_LETTER.search(text) for text in texts)):
                found.extend(map(left_span, row.quotes))
        if not listed:
            return found
        readable = {row.memory_id for row in current}
        sources = [*facts, *(text for text in withheld_texts(self._writer, spans) if text)]
        # A memory removed with part of its quotes still readable (a rewording that was not
        # written) forgot none of what those parts show: "翠竹" of "The user moved from 莲塘 to
        # 翠竹 last year." over "我去年从莲塘搬到了翠竹" with "从莲塘" withheld.
        removed = [(row.statement, self._quote_pieces(row.quotes)) for row in gone
                   if row.memory_id not in readable]
        return [*found, *(LeftV1(memory_id=row.memory_id) for row in listed if any(
            _value_shown(value, row.statement, words) for source in sources
            for value in _named_values([row.statement], source)) or any(
            _value_shown(value, row.statement, words) for statement, pieces in removed
            for value in _named_values([row.statement], statement)
            if not any(_value_shown(value, piece, words) for piece in pieces)))]

    def _left_told(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                   facts: Sequence[str]) -> list[LeftV1]:
        """Where a confirmed plan left readable what it said it forgets: one of its
        sentences (``spans``) with no byte withheld (the parts other memories quote may stay,
        never the whole sentence), or a current memory that still names a name, value or
        number of a fact it forgot (``facts``) as not, or no longer, the case, in its
        statement or in a readable part of a quote (`_names_forgotten`, `_contrast_spans`),
        as its prepare reads them, or a readable sentence of the scope's messages that does
        ("We moved from Thistle Road to Saffron Avenue."), which Search would find. A
        sentence that asks to forget is the request's own and is not read."""
        writer = self._writer
        with writer.write_scope():
            found = [left_span(span) for span in dict.fromkeys(spans)
                     if self._unheld(span, whole=True)]
        if not facts:
            return found
        current = self._memories(scope)
        groups = grouped_quotes(writer, (row.quotes for row in current),
                                whole=(scope.scope_kind, scope.scope_id))
        for row, texts in zip(current, groups, strict=True):
            if any(_names_forgotten(row.statement, fact) for fact in facts):
                found.append(LeftV1(memory_id=row.memory_id))
                continue
            parts = [part for quote, text in zip(row.quotes, texts, strict=True) if text
                     for fact in facts for part in _contrast_spans(quote, text, [fact],
                                                                   fact=fact)]
            if not parts:
                continue
            with writer.write_scope():
                found.extend(left_span(part) for part in parts if self._unheld(part))
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            evidence = [row for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                        if row["state"] == "active"]
        return [*found, *(left_span(span) for part in evidence
                          for span, text in self._readable(part)
                          if _ASK_VERB.match(text) is None and not requested(text, complete=True)
                          and any(_names_forgotten(text, fact) for fact in facts))]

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
                                        embedding_space=snapshot.embedding_space, stated=True)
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
from quotemem.core.ended_parts import _HAN_RUN, _OWNER
from quotemem.service.forget_statement import (
    _NOT_VALUES,
    _PLACE_TITLE,
    _REQUESTS,
    StatementConfirmed,
    Within,
    _active_evidence,
    _asked_of,
    _AskedPerson,
    _Candidate,
    _close,
    _contrast_spans,
    _contrasts,
    _covered,
    _Entry,
    _evidence_pages,
    _fact_view,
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
    _predicate,
    _Ran,
    _ran_here,
    _readable_names,
    _restates,
    _rounds,
    _shows,
    _Since,
    _Stone,
    _unavailable,
    _value_shown,
    _value_test,
    _vocabulary,
    _words,
    id_quote,
    requesting,
)

_AT_ONCE: Final = 4
"""How many batches of sentences the receipt check sends at the same time."""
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


def _attributed_quote(statement: str, rendered: str, quote: str) -> bool:
    """A kept citation can be displayed with its subject attributed to the user.

    Require the same subject description and the entire predicate verbatim.
    The attribution itself must not restore a forgotten possession or fact.
    """
    owner, cited = _OWNER.match(rendered), _OWNER.match(quote)
    if (not owner or not cited or owner.start("owner") or cited.start("owner")
            or rendered[owner.end():] != quote[cited.end():]):
        return False
    subject = _fact_view(quote).subject
    return bool(subject and subject[0] == "the" and _fact_view(rendered).tie
                and not possession_entailed(statement, rendered)
                and not carries_forgotten(statement, [rendered], rendered, close=False))


def _answer_context(statement: str, text: str) -> bool:
    """An answer can mention both the activity and its setting without naming its bearer."""
    fact = _fact_view(statement)
    # Prefer the object over the verb when the predicate names both.
    action = next((word for token in reversed(token_seq(statement))
                   for word in clause_words(token) if word in fact.predicate), None)
    if not action:
        return False
    for clause in clauses(text, min_terms=1):
        if (not reply_assertion(clause) or negated(clause) != negated(statement)
                or not any(occurrences(name, clause) for name in fact.held)
                or _fact_view(clause).subject):
            continue
        if any(word == action or (action.startswith(word) or word.startswith(action))
               and near_spelling(word, action) for word in clause_words(clause)):
            return True
    return False


def _receipt_value(statement: str, known: Set[str]) -> Callable[[str], bool]:
    """Nominate a sentence for what the fact says, not its bearer or its verb.

    A bare number, name or place can carry the value by itself. A relationship
    between two people needs both names together. For a descriptive phrase use
    its object ("piano" in "learning the piano"), retaining compound words.
    """
    codes = {run for run in digits_text(statement).split(SEPARATOR) if len(run) >= MIN_DIGITS}
    if codes:
        places = _dwelling_places(statement)
        return lambda text: (not codes.isdisjoint(digits_text(text).split(SEPARATOR))
                             or any(occurrences(place, text) for place in places))
    if value_terms(statement):
        bearers = {name for key in known if (name := "".join(key.split())) in statement}
        rest = statement
        for name in sorted(bearers, key=len, reverse=True):
            rest = rest.replace(name, " ")
        if len(bearers) == 2 and len(value_terms(rest)) <= 1:
            return lambda text: all(name in text for name in bearers)
        if len(value_terms(rest)) <= 1 and not statement.startswith(tuple(bearers)):
            return _value_test([statement])
        return _value_test([rest if value_terms(rest) else statement])
    view = _fact_view(statement)
    names = _own_values(statement, view.values) | _dwelling_places(statement)
    phrases = value_phrases(statement)
    people = [name for name in names if name_norm(name) in known or statement.startswith(name)
              or not any(name in phrase for phrase in phrases)]
    if (len(names) == 2 and people and not view.held
            and sum(len(term) > 1 for term in view.predicate) <= 1):
        return lambda text: all(occurrences(name, text) for name in names)
    objects = [name for name in names if name not in people]
    if objects:
        return lambda text: any(occurrences(name, text) for name in objects)
    subjects = distinctive_words(" ".join(people))
    primary = _value_words(statement, whole=any(name_norm(name) in known for name in people))
    anchors: list[set[str]] = []
    # A list can include a value between clauses that the individual
    # phrases omit (e.g. the second sport in a list of three).
    if len(phrases) > 1:
        anchors.extend({word} for word in primary - subjects - distinctive_words(" ".join(phrases)))
    if not view.subject and not names and phrases:
        # A possessive can name the object before the verb ("my cactus painting").
        if len(item := distinctive_words(statement.partition(phrases[0])[0])) > 1:
            anchors.append(item)
    for phrase in phrases:
        for word in reversed(phrase.split()):
            if _predicate(word) and content_terms(word) and (
                    anchor := (distinctive_words(word) - subjects) & primary):
                anchors.append(anchor)
                break
    if not anchors:
        return _value_test([statement])

    def matches(text: str) -> bool:
        words = distinctive_words(text)
        return any(anchor <= words or (bool(anchor & words) and bool(subjects & words))
                   for anchor in anchors)

    return matches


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
    return next((char for char in folded if "㐀" <= char <= "鿿"), folded.split()[0])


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
            if (value := untitled(found))
            and re.search(_DWELLS.format(value=re.escape(value)), statement, re.IGNORECASE)}


def _located_places(statement: str) -> set[str]:
    """The places a statement gives after "in", "at" or "from" ("Corebody Gym" of "The user
    trains in Corebody Gym on Mondays.", "Xuhui" of "... at a club in Xuhui."), each without
    its title; no day or month."""
    return {value for found in forgotten_values(statement, [statement])
            if (value := untitled(found)) and value.casefold() not in _NOT_VALUES
            and value.casefold().removesuffix("s") not in CALENDAR_NAMES and re.search(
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
