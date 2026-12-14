"""Forget by statement: the plans kept for a confirmation and the requests handled."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping, Sequence, Set
from typing import Final, cast

from quotemem.api.memory_forget import ForgetStatementEarlierV1
from quotemem.core.controls import (
    HANDLED_PURPOSE,
    MAX_FORGET_HANDLED,
    MAX_FORGET_KEPT,
    MAX_FORGET_KEPT_HITS,
    MAX_HANDLED_ASKED,
    STONE_PURPOSE,
    ForgetHandledEntryV1,
    ForgetHandledV1,
    ForgetKeptEntryV1,
    ForgetKeptPlanV1,
    ForgetKeptV1,
    ForgetNameProtectionV1,
    ForgetPlanWordsV1,
    ForgetRewordPlanV1,
    ForgetShadowV1,
    HandledInChat,
    HandledStatement,
)
from quotemem.core.entities import USER, QuoteSpanV1, given_naming
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import probe
from quotemem.core.forget_reword import MAX_REWORDINGS
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import SHADOW_PURPOSE
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.statement import MAX_KEYWORDS, token_seq
from quotemem.core.technical_types import ContentDigest
from quotemem.ingestion.forget_requests import requested
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_evidence import original_evidence
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_ledger import WriterControls, kept_key, open_statement_plan
from quotemem.store.indexed import RevisionRows
from quotemem.store.writer import RowWrite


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
        """What both paths did for a request, as a response reports it (complete only)."""
        if not self._complete():
            return None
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
        """Record what a path did for one request (complete forgets only): a prepare's or a
        confirmation's result and the commit it read, an in-chat forget's forgets. A prepare
        opens its plan at the commit it read unless it already reserved the plan
        (``open_plan=False``)."""
        if (open_plan and statement == "prepared" and asked is not None
                and statement_seq is not None):
            open_statement_plan(self._writer, scope.scope_id, asked[2], statement_seq,
                                self._clock, request_key=request_key)
        if not self._complete():
            return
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

    def _write_kept(self, scope: ScopeV1, change: Callable[[ForgetKeptV1], ForgetKeptV1]) -> None:
        """Rewrite the scope's judged-and-kept record (``forget_kept:{s}``) by ``change``;
        nothing is written when it is unchanged."""
        writer = self._writer
        control_key = f"forget_kept:{scope.scope_id}"
        with writer.write_scope():
            stored = writer.get_control(control_key)
            current = ForgetKeptV1() if stored is None else ForgetKeptV1.model_validate(
                stored["value"])
            now = self._clock()
            value = change(current)
            if value == current:
                return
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
        part_marked: Set[str] = frozenset(),
        write: bool = True,
    ) -> ForgetKeptPlanV1:
        """Keep what a complete prepare judged and did not take until its plan is confirmed
        (``forget_kept:{s}``'s ``plans``): its confirmation records it (`_record_kept`), takes
        no memory outside ``listed`` (`_cascade`, ``ForgetOwner.prepare``), beyond the base
        links only what the judge confirmed (``allowed``), of the bare names only its
        ``residue`` (with the memories still showing them when its words ask a name or
        everything about someone, ``name_or_all``), forgets a modifier alone when the prepare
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
        staged row for the statement reservation.

        Raises:
            QuoteMemError: ``budget_exceeded`` when the plan names more than
                ``MAX_FORGET_KEPT_HITS`` memories or people in a set.
        """
        spans = sorted({(entry.span.evidence_id, entry.span.byte_start, entry.span.byte_end):
                        entry.span for entry in judged
                        if entry.role is not None and not entry.target}.items())
        if max(len(listed), len(past), len(allowed), len(residue), len(part_marked),
               len(bound_people), len(held_due)) > MAX_FORGET_KEPT_HITS:
            # Cut, the record would let the confirmation take less than the plan names.
            raise QuoteMemError(
                "budget_exceeded", "The forget plan names too many memories or people")
        entry = ForgetKeptPlanV1(
            plan=plan, expires_at=expires_at,
            part_marked=sorted(part_marked),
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
            unchecked_sentences=unchecked_sentences, name_protection=name_protection)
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

    def _kept_plan(self, scope: ScopeV1, plan: ContentBindingDigest) -> list[ForgetKeptPlanV1]:
        """The plan's kept record, while it has not expired."""
        stored = WriterControls(self._writer).read(kept_key(scope.scope_id, str(plan)))
        if stored is None:
            return []
        row = ForgetKeptPlanV1.model_validate(stored[1])
        return [row] if row.plan == plan and row.expires_at > self._clock() else []

    def _planned(self, scope: ScopeV1, plan: ContentBindingDigest) -> _PlanRecord:
        """What a complete prepare recorded of its plan (`_remember_kept`): the memories it
        named and the targets it read past; none once the record is gone."""
        rows = self._kept_plan(scope, plan)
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
                           frozenset(memory_id for row in rows for memory_id in row.part_marked))

    def _record_kept(
        self, scope: ScopeV1, start: int, *, plan: ContentBindingDigest | None = None,
        memories: Set[str] = frozenset(), judged: Sequence[_Judged] = (),
        cover: Sequence[QuoteSpanV1] = (), ours: Set[str] | None = None,
        held: Mapping[str, Sequence[tuple[int, int]]] | None = None, write: bool = True,
    ) -> tuple[frozenset[str], frozenset[str]]:
        """Record what a complete forget that began at ``start`` judged and kept, so the
        names it stamped do not hide it from the interactive Search; the names it
        stamped (keys) and the memories recorded kept, which the caller reports from
        (`_hidden`). A prepare foresees them (`_foreseen_hidden`): given the names its forgets
        will stamp (``ours``) and the ranges its plan withholds (``held``), it records
        nothing (``write`` False).

        The forget's names are the shadow names stamped since ``start``. A kept memory is
        recorded when each of its quotes naming one of them lies in a sentence the forget
        judged and kept, or is the readable rest of a quote of its targets (``cover``) that
        the forget's own cut left readable for it and that shows no stamped name but the names
        of what the memory is about ("My daughter Ruby" of a forgotten "My daughter Ruby goes
        to Maple Grove Elementary." for "The user's daughter is named Ruby."); a part holding a
        kept sentence when each of its readable sentences naming one of them is such a
        sentence. Anything else naming them stays hidden: the forget never read it (an older
        message naming the forgotten pet). A confirmation reads its prepare's judgments from
        ``plan`` (`_remember_kept`).
        """
        writer = self._writer
        found: list[ForgetKeptPlanV1] = []
        if plan is not None:
            found = self._kept_plan(scope, plan)
            memories = set(memories) | {memory_id for row in found for memory_id in row.memories}
            spans = [span for row in found for span in row.spans]
        else:
            spans = [entry.span for entry in judged if entry.role is not None
                     and not entry.target]
        end = self._clock()
        if ours is None:
            with writer.write_scope():
                stored = writer.get_control(f"forget_shadow:{scope.scope_id}")
            shadow = None if stored is None else ForgetShadowV1.model_validate(stored["value"])
            ours = set[str]() if shadow is None else {
                name for name, at in zip(shadow.names, shadow.name_times, strict=False)
                if start <= at <= end}
        planned = held or {}
        kept_memories: list[str] = []
        kept_parts: list[str] = []
        if ours and (memories or spans):
            keys = {(span.evidence_id, span.byte_start, span.byte_end) for span in spans}

            def naming(text: str) -> bool:
                return any(writer.bind_content(SHADOW_PURPOSE, term) in ours
                           for term in sparse_terms(text))

            def within(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> bool:
                return any(span.evidence_id == other.evidence_id
                           and other.byte_start <= span.byte_start
                           and span.byte_end <= other.byte_end for other in others)

            def meets(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> bool:
                return any(span.evidence_id == other.evidence_id
                           and other.byte_start < span.byte_end
                           and span.byte_start < other.byte_end for other in others)

            def outside(span: QuoteSpanV1, others: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
                pieces = [(span.byte_start, span.byte_end)]
                for other in others:
                    if other.evidence_id != span.evidence_id:
                        continue
                    pieces = [piece for low, high in pieces for piece in (
                        (low, min(high, other.byte_start)), (max(low, other.byte_end), high))
                        if piece[0] < piece[1]]
                return [QuoteSpanV1(evidence_id=span.evidence_id, byte_start=low,
                                    byte_end=high) for low, high in pieces]

            def stamped(text: str) -> set[str]:
                return {bound for term in sparse_terms(text)
                        if (bound := writer.bind_content(SHADOW_PURPOSE, term)) in ours}

            def inside(span: QuoteSpanV1, text: str, own: Set[str]) -> bool:
                if within(span, spans):
                    return True
                with writer.write_scope():
                    part = original_evidence(writer, span.evidence_id)
                if part is not None and not any(
                        span.byte_start < high and low < span.byte_end
                        for low, high in (*planned.get(span.evidence_id, ()), *(
                            (cast(int, range_["byte_start"]), cast(int, range_["byte_end"]))
                            for range_ in cast(list[dict[str, object]],
                                               part["withheld_spans"])))
                ) and stamped(text) <= own and (within(span, cover) or (
                        meets(span, cover) and not any(
                            naming(rest) for rest in self._quote_texts(outside(span, cover))))):
                    # The readable rest of a target's quote the forget's cut left for it, which
                    # shows no stamped name but the memory's own ("My daughter Ruby" for "The
                    # user's daughter is named Ruby."), with words of its own outside it that
                    # name none ("我女儿" of "我女儿大名叫林可欣" beside a forgotten "林可欣 is
                    # also known as 安安." quoting "大名叫林可欣，小名叫安安").
                    return True
                # A quote of several sentences ("I no longer work in Xuhui; I work in Pudong
                # now"): each of its readable sentences naming a forgotten name was judged
                # and kept.
                pieces = [] if part is None else [
                    (sentence, text) for sentence, text in self._readable(part)
                    if sentence.byte_start < span.byte_end and span.byte_start < sentence.byte_end]
                return bool(pieces) and all(
                    (sentence.evidence_id, sentence.byte_start, sentence.byte_end) in keys
                    or not naming(text) for sentence, text in pieces)

            with writer.write_scope():
                parts = {evidence_id: row for evidence_id in sorted(
                    {span.evidence_id for span in spans})
                    if (row := original_evidence(writer, evidence_id)) is not None
                    and (row["scope_kind"], row["scope_id"]) == (
                        scope.scope_kind, scope.scope_id) and row["state"] == "active"}
            kept_parts = [evidence_id for evidence_id, row in parts.items() if all(
                (span.evidence_id, span.byte_start, span.byte_end) in keys or not naming(text)
                for span, text in self._readable(row))]
            current = self._memories(scope)
            rows = [row for row in current if row.memory_id in memories]
            # Each entity's names, as the scope's naming memories give them: a kept memory's
            # own names are those of the entities it is about.
            entity_names: dict[str, set[str]] = {}
            for snapshot in self._heads(scope, [row.memory_id for row in current]).values():
                for entry in given_naming(snapshot.naming):
                    entity_names.setdefault(entry.entity_id, set()).add(entry.name)
            heads = self._heads(scope, [row.memory_id for row in rows])
            for row in rows:
                snapshot = heads.get(row.memory_id)
                names_ = set[str]() if snapshot is None else {
                    *(entry.name for entry in given_naming(snapshot.naming)),
                    *((tie[1],) if (tie := _head_tie(snapshot)) else ()),
                    *(name for entity in {snapshot.entity_id, *snapshot.about_entity_ids}
                      - {USER} for name in entity_names.get(entity, ()))}
                own = {writer.bind_content(SHADOW_PURPOSE, term) for name in names_
                       for term in sparse_terms(name)}
                # A prepare reads a quote as its plan leaves it: the readable parts used
                # to requote it.
                quotes = [piece for span in row.quotes for piece in outside(span, [
                    QuoteSpanV1(evidence_id=span.evidence_id, byte_start=low, byte_end=high)
                    for low, high in planned.get(span.evidence_id, ())])]
                if all(inside(span, text, own) or not naming(text) for span, text in zip(
                        quotes, self._quote_texts(quotes), strict=True)):
                    kept_memories.append(row.memory_id)
        entry = ForgetKeptEntryV1(
            start=start, end=end, memories=sorted(kept_memories)[:MAX_FORGET_KEPT_HITS],
            parts=sorted(kept_parts)[:MAX_FORGET_KEPT_HITS]) if (
            kept_memories or kept_parts) else None
        if not write or entry is None and not found:
            return frozenset(ours), frozenset(kept_memories)
        if entry is not None:
            self._write_kept(scope, lambda value: value.model_copy(update={
                "entries": [*value.entries, entry][-MAX_FORGET_KEPT:]}))
        if found and plan is not None:
            writer.delete_controls([kept_key(scope.scope_id, str(plan))])
        return frozenset(ours), frozenset(kept_memories)

    def memory_plan(self, scope: ScopeV1, memory_id: str) -> MemoryPlan:
        """What a complete forget of one memory by its id takes and withholds.

        Its forget takes its base links and the linked replacers naming the forgotten
        value by the rule; an unlinked memory a word rule nominates (``ForgetOwner.nominations``)
        only once the forget judge confirms it states or presupposes the memory's statement
        (``_confirmed``), asked once, after the sentences it withholds are known
        (``memory_sentences``).

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer, or leaves one
                contested, about a nomination or a sentence that could still tell the value;
                nothing is forgotten, and a later prepare asks again.
        """
        words = [row.statement for row in self._rows(scope, [memory_id])]
        sentences = self.memory_sentences(
            scope, [memory_id], self._owner.chains(scope, [memory_id], allowed=frozenset()))
        found = self._confirmed(scope, words, self._owner.nominations(
            scope, [memory_id], restating=sentences.spans), self._pick_sender())
        if found is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what the forget takes")
        chain = self._owner.chains(scope, [memory_id], restating=sentences.spans,
                                   allowed=found[0])
        return MemoryPlan(tuple(chain), sentences, frozenset(found[0]))

    def read_point(self) -> int:
        """The commit a prepare reads the scope after (`remember_memory_plan`)."""
        return self._commit_seq()

    def remember_memory_plan(self, scope: ScopeV1, intent_key: str, expires_at: int,
                             sentences: MemorySentences, taken: Set[str], *,
                             read_seq: int | None = None) -> None:
        """Keep what a complete forget by memory id judged and kept (`memory_sentences`) until
        its intent is confirmed, as a forget by statement keeps its plan's: the
        confirmation records it (`record_memory_plan`), so the forget's names do not hide
        from the interactive Search and the memory list a memory it read and left ("My coach
        left the Xuhui club." beside a forgotten badminton club in Xuhui). With it, the
        commit its prepare read before reading the scope (``read_seq``) and the keyed digests
        of the statements of every version of the memories it takes (``taken``), which its
        tombstones state (`memory_swept`)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            stones = {writer.bind_content(STONE_PURPOSE, row["snapshot"]["statement"])
                      for memory_id in sorted(taken)
                      for row in txn.pages(RevisionRows(memory_id=memory_id))}
        self._remember_kept(scope, self._memory_plan(intent_key), expires_at,
                            {row.memory_id for row in self._memories(scope)} - set(taken),
                            sentences.judged, read_seq=read_seq, stones=stones)

    def record_memory_plan(self, scope: ScopeV1, intent_key: str, started: int) -> None:
        """Record, after a complete forget by memory id that began at ``started``, what its
        prepare judged and kept (`remember_memory_plan`)."""
        self._record_kept(scope, started, plan=self._memory_plan(intent_key))

    def _memory_plan(self, intent_key: str) -> ContentBindingDigest:
        """The key a forget by memory id keeps its judgments under: its intent's."""
        return self._writer.bind_content("forget-memory-plan", intent_key)


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    MemoryPlan,
    MemorySentences,
    _Asked,
    _head_tie,
    _Judged,
    _PlanRecord,
    _words,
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
