"""Forget by statement: the plans kept for a confirmation and the requests handled."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence, Set
from itertools import batched
from typing import Final

from quotemem.api.memory_forget import ForgetStatementEarlierV1
from quotemem.core.controls import (
    HANDLED_PURPOSE,
    MAX_FORGET_HANDLED,
    MAX_FORGET_KEPT_HITS,
    MAX_HANDLED_ASKED,
    STONE_PURPOSE,
    ForgetHandledEntryV1,
    ForgetHandledV1,
    ForgetKeptPlanV1,
    ForgetNameProtectionV1,
    ForgetPlanWordsV1,
    ForgetRewordPlanV1,
    HandledInChat,
    HandledStatement,
)
from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import probe, tied_name
from quotemem.core.forget_outcome import rollup_repeat
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES
from quotemem.core.forget_receipts import StayV1
from quotemem.core.forget_reword import MAX_REWORDINGS
from quotemem.core.forget_state import ForgetIntentV1, ForgetRewordV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.naming_syntax import bare_naming
from quotemem.core.privacy import clause_words
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import content_terms
from quotemem.core.statement import MAX_KEYWORDS, token_contained, token_seq
from quotemem.core.technical_types import ContentDigest
from quotemem.forget.footprint import Settled, Support, divided, passages, rests_apart, together
from quotemem.forget.guard import bound_spans
from quotemem.forget.request_record import SupportedV1
from quotemem.forget.retold import SUPPORT, Answer, Page, Retold, retold, support_page
from quotemem.forget.units import subtract_spans
from quotemem.ingestion.forget_requests import requested
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_parts import BoundWish, seal_wish
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_guard import kept_words
from quotemem.store.forget_ledger import WriterControls, kept_key, open_statement_plan
from quotemem.store.indexed import RevisionRows
from quotemem.store.writer import RowWrite

type ClauseReadings = dict[tuple[str, QuoteSpanV1], Retold]
"""What readers found of a statement in one clause of a message."""


class StatementKept(StatementForgetBase):
    """The kept plans and the handled requests of forget by statement."""

    def _handled_key(self, scope: ScopeV1, session_id: str, statement: str) -> str:
        """The keyed digest naming one request of one session in ``forget_handled:{s}``: its
        words without case, punctuation or pointing words (`forget_match.probe`), and without
        the asking words a plugin's forget by statement may still carry ("请忘掉我的猫的名字",
        "forget my cat's name"): what the Add's in-chat forget reads of the same turn
        ("我的猫的名字", "my cat's name", `forget_requests.requested`), so both paths name it
        alike.

        Order and uniqueness: the key is the scope, the session and the words, with each run
        of symbols (`_symbol_runs`: a character that is no letter, digit, combining mark,
        underscore or space and no sentence mark) attached at its place, after the token it
        follows or before the first one. Two requests told apart only by a symbol or its
        place are two requests. A request with no symbol keeps, byte for byte, the
        words-only key the records of 0.3.x have.

        The handled record (``forget_handled:{s}``) is read and written only under a
        request's own exact key, never under another: a record this version writes for
        words without a symbol never answers a request with one. A record 0.3.x wrote for a
        request with a symbol (whose words it read without the symbol) is not found by that
        request after the upgrade, so it runs once more and forgets nothing new; the same
        words without the symbol, in the same session, still find that record, as on 0.3.x,
        and read only what changed after it, so they forget nothing taught before it. The
        same key names the request's
        running operation (`ErasureGate.operation`); an in-chat request ending in a symbol
        is also joined there as the released plugins send it (`chat_forget`)."""
        asked = requested(statement, complete=True)
        words = probe(asked[0] if len(asked) == 1 else statement)
        named: dict[str, object] = {"scope": scope.scope_id, "session": session_id,
                                    "words": _words(words)}
        if runs := _symbol_runs(words):
            named["symbols"] = [[place, run] for place, run in runs]
        return self._writer.bind_content(HANDLED_PURPOSE, named)

    def _alias_key(self, scope: ScopeV1, asked: str) -> str:
        """The ``request`` of the alias entry that leads an earlier plan's digest (``asked``)
        to its request (`_record_handled`)."""
        return self._writer.bind_content(HANDLED_PURPOSE, {
            "scope": scope.scope_id, "plan_of": asked})

    def _handled_entries(self, scope: ScopeV1) -> list[ForgetHandledEntryV1]:
        stored = self._writer.get_control(f"forget_handled:{scope.scope_id}")
        return [] if stored is None else list(
            ForgetHandledV1.model_validate(stored["value"]).entries)

    def _entry(self, scope: ScopeV1, *, key: str | None = None,
               asked: _Asked | None = None) -> ForgetHandledEntryV1 | None:
        """The handled record of a request, by its words' key or by any plan prepared for it
        (``asked``: the latest one's digest is the entry's ``asked``, an earlier one's leads to
        it through its alias entry)."""
        entries = self._handled_entries(scope)
        if asked is not None:
            wanted = self._asked_key(scope, asked)
            alias = self._alias_key(scope, wanted)
            found = next((entry for entry in reversed(entries)
                          if entry.asked == wanted or entry.request == alias), None)
            if found is None:
                return None
            key = found.request if found.request != alias else found.asked
        return next((entry for entry in reversed(entries) if entry.request == key), None)

    def _earlier(self, scope: ScopeV1, key: str | None = None, *,
                 asked: _Asked | None = None) -> ForgetStatementEarlierV1 | None:
        """What both paths did for a request, as a response reports it."""
        entry = self._entry(scope, key=key, asked=asked)
        return None if entry is None else ForgetStatementEarlierV1(
            statement=entry.statement, in_chat=entry.in_chat, forgotten=entry.forgotten,
            withheld=entry.withheld, at=entry.at)

    def _record_handled(
        self, scope: ScopeV1, key: str, *, statement_seq: int | None = None,
        chat_seq: int | None = None, statement: HandledStatement | None = None,
        in_chat: HandledInChat | None = None, asked: _Asked | None = None,
        forgotten: int = 0,
        withheld: int = 0,
        request_key: ContentDigest | None = None, open_plan: bool = True,
    ) -> None:
        """Record what a path did for one request: a prepare's or a confirmation's result and
        the commit it read, an in-chat forget's forgets. A prepare opens its plan at the commit
        it read unless it already reserved the plan (``open_plan=False``)."""
        if (open_plan and statement == "prepared" and asked is not None
                and statement_seq is not None):
            open_statement_plan(self._writer, scope.scope_id, asked[2], statement_seq,
                                self._clock, request_key=request_key)
        writer = self._writer
        control_key = f"forget_handled:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(control_key)
            entries = [] if stored is None else list(
                ForgetHandledV1.model_validate(stored["value"]).entries)
            found = next((row for row in entries if row.request == key), None)
            now = self._clock()
            update: dict[str, object] = {
                "at": now, "forgotten": (0 if found is None else found.forgotten) + forgotten,
                "withheld": (0 if found is None else found.withheld) + withheld}
            if found is not None and found.statement == "forgotten" and statement != "forgotten":
                # A forgotten request stays forgotten, at its confirmation's time;
                # a later prepare finding nothing more says nothing new.
                update["at"], statement = found.at, None
            if found is not None and found.in_chat == "forgotten":
                in_chat = None
            for field_name, value in (("statement", statement), ("in_chat", in_chat),
                                      ("statement_seq", statement_seq),
                                      ("chat_seq", chat_seq)):
                if value is not None:
                    update[field_name] = value
            aliases: list[ForgetHandledEntryV1] = []
            if asked is not None:
                digest = self._asked_key(scope, asked)
                update["asked"] = digest
                if found is not None and found.asked is not None and found.asked != digest:
                    # Each plan the request was prepared under still finds it: the earlier
                    # plan's digest becomes an alias entry naming the request in ``asked``,
                    # a shape the released record already reads (no new field).
                    aliases.append(ForgetHandledEntryV1.model_validate({
                        "request": self._alias_key(scope, found.asked), "asked": key,
                        "at": now}))
            row = (ForgetHandledEntryV1.model_validate({"request": key, **update})
                   if found is None else found.model_copy(update=update))
            replaced = {row.request, *(alias.request for alias in aliases)}
            kept = [other for other in entries if other.request not in replaced]
            # At most `MAX_HANDLED_ASKED` plans find one request: its latest and the newest
            # alias entries leading to it.
            linked = [*(other for other in kept if other.asked == key and other.request != key),
                      *aliases]
            dropped = {other.request for other in linked[:-(MAX_HANDLED_ASKED - 1)]}
            kept = [other for other in kept if other.request not in dropped]
            aliases = [alias for alias in aliases if alias.request not in dropped]
            value = ForgetHandledV1(entries=[*kept, *aliases, row][-MAX_FORGET_HANDLED:])
            control = writer.materialize_control(
                control_key, value.model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, now)
            _, plan = writer.plan_rows(
                [RowWrite("control", control)], None)
            writer.write_plan(plan)

    def _remember_kept(
        self, scope: ScopeV1, plan: ContentBindingDigest, expires_at: int, memories: Set[str],
        judged: Sequence[_Judged], *, listed: Set[str] = frozenset(),
        past: Set[str] = frozenset(), allowed: Set[str] = frozenset(), nickname: bool = False,
        residue: Set[str] = frozenset(), modifier: bool = False, name_or_all: bool = False,
        whole: bool = False,
        rewordings: Sequence[ForgetRewordPlanV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
        named: Set[ContentBindingDigest] = frozenset(),
        told: Set[ContentBindingDigest] = frozenset(), read_seq: int | None = None,
        stones: Set[ContentBindingDigest] = frozenset(), bound_people: Set[str] = frozenset(),
        held_due: Set[str] = frozenset(),
        words: ForgetPlanWordsV1 | None = None, cut: bool = False,
        name_protection: ForgetNameProtectionV1 | None = None,
        unchecked_sentences: int = 0,
        part_marked: Set[str] = frozenset(), disclosed: Set[str] = frozenset(),
        standing: Set[str] = frozenset(),
        write: bool = True, parts: BoundWish | None = None, record: str | None = None,
    ) -> ForgetKeptPlanV1:
        """Keep what a complete prepare judged and did not take until its plan is confirmed
        (``forget_plan_kept:{s}:{plan}``). What the confirmation may take comes from the
        stored request record alone (`StatementConfirm._agreed`); this row tells it what the
        prepare showed as going beside its targets (``residue``, and the ``listed`` memories
        of someone asked whole), which links the judge confirmed (``allowed``), and what to
        check afterwards. It forgets a modifier alone when the prepare
        did (``modifier``, `_modifier`), lets only a target in ``past`` be past
        (`_check_unchanged`), rewords the ``rewordings``' memories (keeping the user's
        ``asked`` values out of the shadow) and checks that no read shows a value its words
        name (``named``) or the fact they state (``told``, `_left_named`). The plan keeps the
        commit the prepare read before it read the scope (``read_seq``). A forget by memory
        id keeps the keyed digests of the facts it tombstones (``stones``) for checking later
        writes (`memory_swept`). A forget by statement keeps its resolved entities
        (``bound_people``), the entities taken by held-apart links (``held_due``), and the
        user's sealed words with their vector (``words``, `_plan_words`). A plan that reached
        its bound (``cut``) answers incomplete (`StatementConfirm._confirm_report`). Every
        plan has a record, even if empty (``confirm_report``). With ``write=False``, return the
        staged row for the statement reservation. A plan the forget core settled names the
        request's ``record``, the one maker of the list its confirmation may take, and the
        memories that still tell the fact, or may, in no number shown (``standing``).

        Raises:
            QuoteMemError: ``budget_exceeded`` when the plan names more than
                ``MAX_FORGET_KEPT_HITS`` memories or people in a set.
        """
        spans = sorted({(entry.span.evidence_id, entry.span.byte_start, entry.span.byte_end):
                        entry.span for entry in judged
                        if entry.role is not None and not entry.target}.items())
        if max(len(listed), len(past), len(allowed), len(residue), len(part_marked),
               len(standing), len(bound_people), len(held_due)) > MAX_FORGET_KEPT_HITS:
            # Cut, the record would let the confirmation take less than the plan names.
            raise QuoteMemError(
                "budget_exceeded", "The forget plan names too many memories or people")
        entry = ForgetKeptPlanV1(
            plan=plan, expires_at=expires_at,
            part_marked=sorted(part_marked), disclosed=sorted(disclosed & part_marked),
            memories=sorted(memories)[:MAX_FORGET_KEPT_HITS],
            spans=[span for _, span in spans][:MAX_FORGET_KEPT_HITS],
            listed=sorted(listed)[:MAX_FORGET_KEPT_HITS],
            past=sorted(past)[:MAX_FORGET_KEPT_HITS],
            allowed=sorted(allowed)[:MAX_FORGET_KEPT_HITS], nickname=nickname,
            residue=sorted(residue)[:MAX_FORGET_KEPT_HITS], modifier=modifier,
            name_or_all=name_or_all, whole=whole, rewordings=list(rewordings)[:MAX_REWORDINGS],
            asked=sorted(asked)[:MAX_KEYWORDS], name_asked=name_asked,
            named=sorted(named)[:MAX_KEYWORDS], told=sorted(told)[:MAX_KEYWORDS],
            read_seq=read_seq, stones=sorted(stones)[:MAX_FORGET_KEPT_HITS],
            bound_people=sorted(bound_people), held_due=sorted(held_due), words=words, cut=cut,
            unchecked_sentences=unchecked_sentences, name_protection=name_protection,
            record=record, standing=sorted(standing))
        if parts is not None:
            entry = seal_wish(self._writer, scope, entry, parts)
        if write:
            self._keep_plan(scope, entry)
        return entry

    def _keep_plan(self, scope: ScopeV1, entry: ForgetKeptPlanV1) -> None:
        """Store a plan's kept record in its own ledger row (``forget_plan_kept:{s}:{plan}``):
        one row per plan, so any number of plans wait at once."""
        controls = WriterControls(self._writer)
        key = kept_key(scope.scope_id, str(entry.plan))
        with self._writer.write_scope():
            stored = controls.read(key)
            controls.write([(key, entry, 0 if stored is None else stored[0] + 1)])

    def _kept_plan(
        self, scope: ScopeV1, plan: ContentBindingDigest, *, accepted_at: int | None = None,
    ) -> list[ForgetKeptPlanV1]:
        """Read a witness valid at acceptance of a selection, or at lookup otherwise.

        The selection already checked every deadline before recording its start.
        Its original judgments must survive the time taken by the other members.
        Only this read uses that cutoff. Admission and current evidence stay live.
        """
        stored = WriterControls(self._writer).read(kept_key(scope.scope_id, str(plan)))
        if stored is None:
            return []
        row = ForgetKeptPlanV1.model_validate(stored[1])
        at = self._clock() if accepted_at is None else accepted_at
        return [row] if row.plan == plan and row.expires_at > at else []

    def _planned(
        self, scope: ScopeV1, plan: ContentBindingDigest, *, accepted_at: int | None = None,
    ) -> _PlanRecord:
        """What a complete prepare recorded of its plan (`_remember_kept`): the memories it
        named and the targets it read past; none once the record is gone."""
        rows = self._kept_plan(scope, plan, accepted_at=accepted_at)
        return _PlanRecord(frozenset(memory_id for row in rows for memory_id in row.listed),
                           frozenset(memory_id for row in rows for memory_id in row.past),
                           frozenset(memory_id for row in rows for memory_id in row.allowed),
                           bool(rows), any(row.nickname for row in rows),
                           frozenset(memory_id for row in rows for memory_id in row.residue),
                           any(row.modifier for row in rows), any(row.name_or_all for row in rows),
                           any(row.whole for row in rows),
                           tuple(plan for row in rows for plan in row.rewordings),
                           frozenset(digest for row in rows for digest in row.asked),
                           any(row.name_asked for row in rows),
                           frozenset(digest for row in rows for digest in row.named),
                           frozenset(digest for row in rows for digest in row.told),
                           min((row.read_seq for row in rows if row.read_seq is not None),
                               default=None),
                           frozenset(digest for row in rows for digest in row.stones),
                           frozenset(entity for row in rows for entity in row.bound_people),
                           frozenset(entity for row in rows for entity in row.held_due),
                           next((row.words for row in rows if row.words is not None), None),
                           any(row.cut for row in rows),
                           max((row.unchecked_sentences for row in rows), default=0),
                           frozenset(memory_id for row in rows for memory_id in row.part_marked),
                           frozenset(memory_id for row in rows for memory_id in row.disclosed),
                           next((row.record for row in rows if row.record is not None), None),
                           frozenset(memory_id for row in rows for memory_id in row.standing))

    def _record_kept(
        self, scope: ScopeV1, start: int, *, plan: ContentBindingDigest | None = None,
        accepted_at: int | None = None, **judged: object,
    ) -> None:
        """End the kept record of a confirmed plan: its forget has run.

        Nothing else is written. A read shows a memory for its rows alone, so what a forget
        judged and kept needs no protection from the names the forget took.
        """
        del start, judged
        if plan is not None and self._kept_plan(scope, plan, accepted_at=accepted_at):
            self._writer.delete_controls([kept_key(scope.scope_id, str(plan))])

    def memory_repeats(
        self, scope: ScopeV1, memory_id: str,
    ) -> tuple[MemorySentences, list[str]]:
        """What tells the fact of one chosen memory besides it: the sentences its forget
        withholds, and the other memories, which stay and which the answer names.

        A linked change that names the chosen value tells it by the rule; an unlinked memory a
        word rule nominates (``ForgetOwner.nominations``) only once the forget judge confirms
        it states or presupposes the memory's statement (``_confirmed``). Where
        the chosen memory tells only a name, whatever shows that name tells it.

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer, or leaves one
                contested, about a nomination or a sentence that could still tell the value.
        """
        sentences = self.memory_sentences(scope, [memory_id])
        linked = self._owner.chains(
            scope, [memory_id], restating=sentences.spans, allowed=frozenset())
        named = self._owner.nominations(scope, [memory_id], restating=sentences.spans)
        heads = self._heads(scope, [memory_id, *linked, *named])
        target = heads.pop(memory_id, None)
        if target is None:
            return sentences, []
        bear = self._bearers_told(scope, memory_id, target)
        if not heads and not bear:
            return sentences, []
        found = self._confirmed(
            scope, [target.statement],
            [key for key in named if key in heads and key not in linked and key not in bear and any(
                id_quote(target, heads[key], text)
                for text in self._quote_texts(heads[key].quote_spans))],
            self._pick_sender())
        if found is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what else tells the fact")
        return sentences, sorted({*(heads.keys() & {*linked, *found[0]}), *bear})

    def _bearers_told(self, scope: ScopeV1, memory_id: str, target: MemorySnapshotV2) -> set[str]:
        """The other memories that show the name a naming memory tells, but for those about
        somebody else of that name."""
        tie = tied_name(target.statement) or bare_naming(target.statement)
        if tie is None:
            return set()
        about = _about(target)
        others = self._heads(scope, [
            row.memory_id for row in self._memories(scope) if row.memory_id != memory_id])
        return {key for key, head in others.items() if token_contained(tie[1], head.statement)
                and not (about and _about(head) and about.isdisjoint(_about(head)))}

    def told_clauses(
        self, scope: ScopeV1, memory_id: str, quotes: Sequence[QuoteSpanV1],
        others: Mapping[str, MemorySnapshotV2], leaving: Sequence[MemorySnapshotV2],
        cuts: Sequence[QuoteSpanV1], readings: ClauseReadings,
    ) -> Settled:
        """What the forget judge finds of a selected memory in the clauses of ``quotes``, where
        words alone do not part it from ``others``, the memories that stay: one of them, or the
        selected one, is told there in other words or in another language.

        The judge is asked about the selected memory, and about each that stays and whose words
        are not found (`divided`). It is not asked where the words of all are found, nor about a
        single clause that is all a memory without words of its own rests on. No answer could
        part that one. It stays for that memory where the words of the selected one are found,
        and is unread otherwise.

        Citations can tell the selected memory only together, none of them by itself. Where the
        judge finds it in no clause, it reads all of them as one text. Where that text tells the
        whole memory, each clause does.

        Args:
            scope: The scope of the memories.
            memory_id: The selected memory.
            quotes: Its citations to read.
            others: The memories that stay, by ID.
            leaving: The heads of all memories that go.
            cuts: What the forget hides already.
            readings: Takes what the judge finds in each clause.
        """
        target = self._heads(scope, [memory_id]).get(memory_id)
        if target is None:
            return Settled()
        statements = [head.statement for head in leaving]
        asked = [*cuts, *(span for head in leaving for span in head.quote_spans)]
        apart: set[str] = set()
        names: dict[QuoteSpanV1, str] = {}
        texts: dict[str, dict[str, str]] = {memory_id: {}}
        parts: list[tuple[list[QuoteSpanV1], list[str]]] = []
        settled: list[Settled] = []
        for quote, text in zip(quotes, self._quote_texts(quotes), strict=True):
            clauses = {span: words for span, words in passages(quote, text) if clause_words(words)}
            left = [span for span in clauses if any(map(clause_words, self._quote_texts(
                subtract_spans([span], cuts))))]
            if not left:
                continue
            unnamed = [key for key, head in others.items() if quote in head.quote_spans
                       and self._unnamed(head, quote, statements)]
            for key in tuple(unnamed):
                head = others[key]
                groups = [[head.quote_spans[i] for i in group] for group in head.support_groups]
                if rests_apart(groups, asked, lambda span: self._quote_texts([span])[0]):
                    unnamed.remove(key)
                elif len(head.quote_spans) > 1:
                    # The complete selection checks the surviving passages together.
                    apart.add(key)
            if not unnamed and bound_spans(target.statement, text, quote):
                continue
            if len(clauses) < 2 and (whole := [key for key in unnamed if key not in apart]):
                settled.append(Settled(unread=tuple(left)) if self._unnamed(target, quote, ())
                               else Settled(stays=tuple(StayV1(span=span, memory_id=key)
                                                        for key in whole for span in left)))
                continue
            parts.append((list(clauses), unnamed))
            for span, words in clauses.items():
                name = names.setdefault(span, f"clause-{len(names)}")
                for key in (memory_id, *unnamed):
                    texts.setdefault(key, {})[name] = words
        if parts:
            facts = {memory_id: target.statement} | {
                key: head.statement for key, head in others.items()}
            found = self._clause_answers(scope, memory_id, facts, texts)
            readings.update({(facts[key], span): found[key, name] for key in texts
                             for span, name in names.items() if (key, name) in found})
            if len(names) > 1 and all(
                    found[memory_id, name].answer == "no" for name in names.values()):
                joint, = self._read_whole(scope, [Page(target.statement, {SUPPORT: together(
                    names, lambda span: self._quote_texts([span])[0])})])
                if joint.whole or joint.answer == "unavailable":
                    found.update({(memory_id, name): joint for name in names.values()})
            for clauses, unnamed in parts:
                answers: dict[str, dict[QuoteSpanV1, Answer]] = {
                    key: {span: found[key, names[span]].answer for span in clauses}
                    for key in (memory_id, *unnamed)}
                settled.append(divided(answers.pop(memory_id), answers, apart))
        withheld = tuple(span for part in settled for span in part.withheld)
        stays = tuple(stay for part in settled for stay in part.stays)
        # A vote against a repeat cannot clear the selected fact's only citation.
        if not withheld and not stays and len(target.quote_spans) == 1:
            quote, = target.quote_spans
            stays = tuple(StayV1(span=quote, memory_id=key) for key, head in others.items()
                          if quote in head.quote_spans)
        return Settled(withheld, stays, tuple(span for part in settled for span in part.unread))

    def supported(
        self, scope: ScopeV1, checks: Sequence[Support], readings: ClauseReadings,
    ) -> tuple[SupportedV1, ...]:
        """The memories that stay and that the judge finds told whole in what a cut leaves of
        their citations. A clause it has read (``readings``) is not read again: one that tells
        the whole is enough, and one that is all that is left gives the answer."""
        found: list[SupportedV1] = []
        open_checks: list[Support] = []
        for check in checks:
            read = {span: one for (claim, span), one in readings.items() if (
                claim == check.claim and not subtract_spans([span], check.spans))}
            if whole := [span for span, one in read.items() if one.whole]:
                found.append(check.found(whole[:1]))
            elif len(read) != 1 or "unavailable" in {one.answer for one in read.values()} or any(
                    map(clause_words, self._quote_texts(subtract_spans(check.spans, read)))):
                open_checks.append(check)
        told = self._read_whole(scope, [support_page(check) for check in open_checks])
        return (*found, *(check.found() for check, one in zip(open_checks, told, strict=True)
                          if one.whole))

    def _read_whole(self, scope: ScopeV1, pages: Sequence[Page]) -> list[Retold]:
        """What the forget judge finds of the fact of each page in its one text."""
        book = self._readings()
        readings = retold(
            pages, send=self._retold_sender(self._pick_sender()), bind=self._writer.bind_content,
            book=book, scope_id=scope.scope_id, operation=self._writer.bind_content(
                "decide-operation", ["support", *(page.fact for page in pages)]),
            store_version=self._commit_seq())
        if not readings.waiting:
            book.finish(scope.scope_id)
        return [page[SUPPORT] for page in readings.pages]

    def _clause_answers(
        self, scope: ScopeV1, memory_id: str, facts: Mapping[str, str],
        texts: Mapping[str, Mapping[str, str]],
    ) -> dict[tuple[str, str], Retold]:
        """Whether the forget judge finds each of the ``facts`` in each of its ``texts``."""
        asked = [(key, Page(facts[key], dict(page))) for key, each in texts.items()
                 for page in batched(each.items(), MAX_FORGET_CANDIDATES)]
        book = self._readings()
        readings = retold(
            [page for _, page in asked],
            send=self._retold_sender(self._pick_sender()), bind=self._writer.bind_content,
            book=book, scope_id=scope.scope_id,
            operation=self._writer.bind_content("decide-operation", ["quote", memory_id]),
            store_version=self._commit_seq())
        found = {(key, name): one for (key, _), page in zip(
            asked, readings.pages, strict=True) for name, one in page.items()}
        if not readings.waiting:
            book.finish(scope.scope_id)
        return found

    def _unnamed(
        self, head: MemorySnapshotV2, quote: QuoteSpanV1, leaving: Sequence[str],
    ) -> bool:
        """Whether the words that tell a memory are not found in its citation, where the
        memories ``leaving`` go."""
        texts = dict(zip(head.quote_spans, self._quote_texts(head.quote_spans), strict=True))
        return kept_words(head, quote, texts.get, leaving, apart=False) is None

    def read_point(self) -> int:
        """The commit a prepare reads the scope after (`remember_memory_plan`)."""
        return self._commit_seq()

    def remember_memory_plan(self, scope: ScopeV1, intent_key: str, expires_at: int,
                             sentences: MemorySentences, taken: Set[str], *,
                             read_seq: int | None = None, parts: BoundWish | None = None,
                             wordings: Sequence[ForgetRewordV1] = ()) -> None:
        """Keep what a complete forget by memory id judged and kept (`memory_sentences`) until
        its intent is confirmed, as a forget by statement keeps its plan's: the check of
        what was stored meanwhile asks nothing about it again (`memory_swept`). With it, the
        commit its prepare read before reading the scope (``read_seq``) and the keyed digests
        of the statements of every version of the memories it takes (``taken``), which its
        tombstones state (`memory_swept`)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            stones = {writer.bind_content(STONE_PURPOSE, row["snapshot"]["statement"])
                      for memory_id in sorted(taken)
                      for row in txn.pages(RevisionRows(memory_id=memory_id))}
        # The consumed intent no longer carries its rewordings. Keep the
        # same projection as a statement plan for the post-write check.
        self._remember_kept(
            scope, self._memory_plan(intent_key), expires_at,
            {row.memory_id for row in self._memories(scope)} - set(taken),
            sentences.judged, read_seq=read_seq, stones=stones, parts=parts,
            rewordings=[ForgetRewordPlanV1(
                memory_id=row.memory_id, base_digest=row.base_digest,
                statement=row.statement, support=[list(group) for group in row.support],
                keywords=list(row.keywords), tie=row.tie) for row in wordings])
        if wordings:
            cache = self._wording_cache
            cache[scope.scope_id, str(self._memory_plan(intent_key))] = tuple(wordings)
            while len(cache) > PHRASE_CACHE:
                cache.pop(next(iter(cache)))

    def memory_wordings(
        self, scope: ScopeV1, intent_key: str, chosen: Sequence[str], *,
        accepted_at: int | None = None,
    ) -> tuple[ForgetRewordV1, ...]:
        """Recover the exact approved changes, including after a restart."""
        if not chosen:
            return ()
        plan = self._memory_plan(intent_key)
        record = self._planned(scope, plan, accepted_at=accepted_at)
        rows = self._wordings(scope, plan, record)
        if {row.memory_id for row in rows} != set(chosen):
            raise QuoteMemError("operation_conflict", "Prepare the rewording again")
        return rows

    def shared_repeats(self, scope: ScopeV1, memory_id: str, peers: Set[str]) -> set[str]:
        """A longer citation of the same assertion is part of the selected fact.

        Require the same bearer, a statement that restates the selection and
        an entire selected quote inside the other citation. This distinction
        can only narrow the admission list. It never authorizes a deletion.
        """
        if not peers:
            return set()
        heads = self._heads(scope, [memory_id, *sorted(peers)])
        target = heads.get(memory_id)
        if target is None:
            return set()
        terms = content_terms(target.statement)
        repeats = {key for key, other in heads.items()
                if key in peers and other.entity_id == target.entity_id
                and _restates(other.statement, [terms])
                and any(span.evidence_id == q.evidence_id and span != q
                        and q.byte_start <= span.byte_start and span.byte_end <= q.byte_end
                        for span in target.quote_spans for q in other.quote_spans)}
        # A session rollup belongs to the user even when the selected fact
        # belongs to an object. Require the exact same sole source.
        if len(target.quote_spans) == 1:
            span = target.quote_spans[0]
            for key, other in heads.items():
                if (key not in peers or other.origin != "session_rollup"
                        or len(other.quote_spans) != 1):
                    continue
                quote = other.quote_spans[0]
                if (span.evidence_id, span.byte_start) != (quote.evidence_id, quote.byte_start):
                    continue
                source, citation = self._quote_texts([span, quote])
                if rollup_repeat(target.statement, other.statement, source, citation):
                    repeats.add(key)
        return repeats

    def memory_cover(
        self, scope: ScopeV1, memory_id: str,
    ) -> tuple[tuple[QuoteSpanV1, ...], set[str]]:
        """The selected head's quotes and current neighbours that rely on the same bytes."""
        head = self._heads(scope, [memory_id]).get(memory_id)
        if head is None:
            return (), set()
        cover = tuple(head.quote_spans)
        shared = {key for key, other in self._current_heads(scope).items()
                  if key != memory_id and any(
                      q.evidence_id == span.evidence_id and q.byte_start < span.byte_end
                      and span.byte_start < q.byte_end
                      for q in other.quote_spans for span in cover)}
        return cover, shared - self.shared_repeats(scope, memory_id, shared)

    def record_memory_plan(
        self, scope: ScopeV1, intent_key: str, started: int, cover: Sequence[QuoteSpanV1],
        shared: Set[str], *, accepted_at: int | None = None,
    ) -> set[str]:
        """End the plan's kept record and report active heads the cut made unreadable."""
        self._record_kept(
            scope, started, plan=self._memory_plan(intent_key), accepted_at=accepted_at)
        # The selected head is absent on replay. The consumed intent still
        # binds each possible loss from the preview, even for an opaque plan.
        if not cover and (stored := self._writer.get_control(intent_key)) is not None:
            intent = ForgetIntentV1.model_validate(stored["value"])
            if intent.scope_id == scope.scope_id and intent.state == "consumed":
                shared = set(intent.listed or ()) - {intent.memory_id}
        if not shared:
            return set()
        # A restatement erased with the selection is gone by design, unlike
        # a current memory left without usable evidence.
        active = {key for key in shared
                  if (item := self._writer.get_row("item", key)) is not None
                  and item["scope_id"] == scope.scope_id and item["lifecycle_state"] == "active"}
        return active - self._current_heads(scope).keys()

    def _memory_plan(self, intent_key: str) -> ContentBindingDigest:
        """The key a forget by memory id keeps its judgments under: its intent's."""
        return self._writer.bind_content("forget-memory-plan", intent_key)


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    PHRASE_CACHE,
    MemorySentences,
    _about,
    _Asked,
    _Judged,
    _PlanRecord,
    _restates,
    _words,
    id_quote,
)

_SENTENCE_MARKS: Final = frozenset(
    ".,!?;:'\"()[]{}-"
    "\u2013\u2014\u2026\u3001\u3002\uff0c\uff01\uff1f\uff1b\uff1a\uff08\uff09"
    "\u201c\u201d\u2018\u2019\u300a\u300b\u300c\u300d")
"""Punctuation that only marks a sentence, which a request's key does not read."""


def _symbol(char: str) -> bool:
    """Whether a character is a symbol of a request's key: no letter, digit, combining mark,
    underscore or space, and no mark that only ends a sentence (`_SENTENCE_MARKS`)."""
    return not (char.isspace() or char == "_" or char in _SENTENCE_MARKS
                or unicodedata.category(char)[0] in "LNM")


def _symbol_runs(statement: str) -> list[tuple[int, str]]:
    """Each run of symbols in a statement (`_symbol`) with its place: how many of its tokens
    (`token_seq`) come before it, so the "+" after "a" and the "+" after "b" are told apart,
    as are ``C++`` and ``C#``; `_words` leaves them all out."""
    runs: list[tuple[int, str]] = []
    index = 0
    while index < len(statement):
        if not _symbol(statement[index]):
            index += 1
            continue
        end = index
        while end < len(statement) and _symbol(statement[end]):
            end += 1
        runs.append((len(token_seq(statement[:index])), statement[index:end]))
        index = end
    return runs
