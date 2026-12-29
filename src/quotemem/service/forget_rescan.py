"""Forget by statement: the sentences that tell a fact, and what an Add brings back."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import batched
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.api.bench_search import add_parsed
from quotemem.core import privacy_epoch
from quotemem.core.add_read_view import MessageKey
from quotemem.core.calibration import calibration
from quotemem.core.controls import ForgetAddPartV1
from quotemem.core.entities import PositionKey, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_left import asked_fact
from quotemem.core.forget_match import about_user, exclusion, negated, probe, said_parts
from quotemem.core.forget_match import ties as subject_ties
from quotemem.core.forget_pick import (
    FORGET_PICK_TELLS_SCHEMA_ID,
    MAX_FORGET_CANDIDATES,
    UNRELATED,
    ForgetPickV1,
    Send,
    pick_targets,
)
from quotemem.core.forget_remainder import readable_text
from quotemem.core.forget_reword import NumberedField, code_forms, shows
from quotemem.core.forget_state import ReplyEchoV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.privacy import (
    clause_pieces,
    clause_words,
    fact_terms,
    leads,
    shown_terms,
    support_words,
)
from quotemem.core.provider_budget import UNREAD_TRIES
from quotemem.core.query import ScopeV1
from quotemem.core.readmission import is_readmission
from quotemem.core.recall_agent import (
    ASKING,
    FACT_TERMS,
    GENERIC,
    STOP,
    ForgetShadow,
    ParsedRange,
    asked_terms,
    content_terms,
    forget_shadowed,
    request_sentences,
    shadow_terms,
)
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.relearn import (
    Forgotten,
    Told,
    after,
    another_actor,
    by_user,
    later,
    restates,
    separate_assertions,
    witnessed,
)
from quotemem.core.relearn import relearned as relearns
from quotemem.core.relearn import told as told_quote
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.session_rollup import RESTATED_SHARE
from quotemem.core.statement import (
    keeps_signs,
    own_token,
    statement_digest,
    token_contained,
    token_seq,
)
from quotemem.core.vector_score import SCORED_TOGETHER, UnitRows, cosine, unit_vector
from quotemem.decide.book import KeptBook
from quotemem.decide.records import DecisionRecordV1
from quotemem.decide.typed_call import Send as RetoldSend
from quotemem.decide.typed_call import SendReply, SendRequest
from quotemem.forget.account import Account
from quotemem.forget.request_record import (
    DONE,
    KEPT,
    PERSON,
    READ,
    UNFINISHED,
    AdminFacts,
    ForgetRequestV1,
)
from quotemem.forget.retold import Page, Readings, Retold, answers, retold
from quotemem.forget.seams import Outcome
from quotemem.forget.units import subtract_spans
from quotemem.forget_kernel.views import numeric_values
from quotemem.ingestion.confirmed_code import is_correction
from quotemem.ingestion.extraction_admission import is_question
from quotemem.ingestion.forget_requests import (
    CONVERSING,
    after_tie,
    asked_part,
    direct_object,
    is_request,
    old_value,
    points_at,
    request_reach,
    requested,
    whole_object,
)
from quotemem.ingestion.late_message import other_prices, user_action
from quotemem.ingestion.part_gate import states_target
from quotemem.ingestion.relearn import asserts
from quotemem.ingestion.repeat_check import NewFactV1, ToldSentenceV1
from quotemem.ingestion.repeat_check import Told as RepeatsTold
from quotemem.ingestion.unread import ProviderWatch, Unanswered
from quotemem.providers.auth import PrincipalGrant
from quotemem.providers.contracts import StructuredInferenceProvider
from quotemem.service.forget_after import (
    After,
    CarriedOut,
    Found,
    memory_left,
    message_left,
)
from quotemem.service.forget_answers import chat_turn
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_core import asked_words
from quotemem.service.forget_enforce import (
    REPLAY,
    AddKey,
    Enforced,
    Restatement,
    act,
    enforce,
)
from quotemem.service.forget_evidence import (
    embedded_original,
    original_evidence,
    part_units,
    told_order,
    withheld_texts,
)
from quotemem.service.forget_hooks import AddReadSource
from quotemem.service.forget_last import SeenBefore, last_look, look_before
from quotemem.service.forget_messages import (
    asked_phrases,
    messages_still_telling,
    short_mentions,
    source_values,
    taken_facts,
    taken_values,
)
from quotemem.service.forget_parts import exact_own_sentence
from quotemem.service.forget_replacement import origin
from quotemem.service.forget_sentences import SentencePick
from quotemem.service.forget_sequence import WriterStore, commit_seq
from quotemem.store.add_review import is_settled, review_binding, reviewing
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import (
    CLAUSE_COSINE,
    DENSE_FLOOR,
    carries_forgotten,
    claims_nothing,
    masked_forgotten,
    names_another,
    names_apart,
    shows_value,
    told_in_both,
    value_phrases,
)
from quotemem.store.forget_ledger import ForgetPlanV2, ledger_of
from quotemem.store.forget_request import (
    assertion_sources,
    echo_sources,
    own_words,
    requests_of,
    turn_key,
)
from quotemem.store.forget_values import stored_forms
from quotemem.store.indexed import EvidenceRows
from quotemem.store.metadata import StrictModel
from quotemem.store.occurrences import SentenceReader
from quotemem.store.withheld_bytes import original_row, original_rows

RELEARN_PICKS = 8
"""Tombstones a complete forget judges one Add's memories against (`_relearned`), those
restated by shared words first, then by the highest cosine."""
_NAMES_NOTHING: Final = fact_terms(" ".join(STOP | GENERIC | ASKING))
"""The words of a request that a memory of the thing need not tell ("how my lock opens")."""


class StatementRescan(StatementForgetBase):
    """The readings of stored sentences, the check after an Add and the answers of an Add."""

    def forget_earlier(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        statement: str, sources: Set[tuple[str, str]], enforces: int | None = None,
        keep: Set[str] = frozenset(), partly: Set[tuple[str, str]] = frozenset(),
        held: Set[tuple[str, str, int, int, int]] = frozenset(),
    ) -> int:
        """Forget ``statement`` again over the Evidence of ``sources`` alone; how many
        memories went (a rebuild's safety pass, ``quotemem.agent.rebuild``).

        ``sources`` are the (session id, request id) of the user's Adds the old store took
        at or before the forget. Only a memory, current or past, every quote of which lies in
        their Evidence is a candidate, so nothing drawn from a later Add (a restatement the
        relearn check admitted) is reached. A candidate whose words are the statement's
        (`_words`; a journal statement is the forgotten memory's own) is taken without a
        vote. One sharing a name or its topic with the statement (`_shadowed`) is only
        nominated: the judge decides. A memory of ``keep`` is no candidate: the old store held
        it after every forget (its statement and quoted words, ``journal.JournalHeldV1``).
        Each nominated candidate, and each restating the statement (`_restates`), is judged
        against it with its value hidden
        (`masked_forgotten`), ``MAX_FORGET_CANDIDATES`` at most, and taken when it states it or
        part of it, carries its value (`carries_forgotten`: in other words, near a value the
        replayed forget's tombstone stores) and states no other fact
        (`forget_match.exclusion`). The forgotten statement is never embedded or sent whole: a
        restatement in another script is read by the vector the replayed forget's tombstone
        already holds for it, and without one is left to the replay's relearn check. That
        vector also finds the candidates it lies within ``DENSE_FLOOR`` of (`_nearest`), beside
        those sharing its words: a rebuild in the old store's space carries the old vector of
        the statement there, one in another space a vector near no text
        (``AgentStore.forget_withheld``), so it reads by words alone.
        The targets go by one administrator's act bound to the old Adds
        (``store.forget_request.admin_consent``, kind ``replay``): the store drops each whose
        quotes do not all lie there, and no other memory goes with them. A repeat finds
        nothing left to forget. ``enforces`` is as `_forget`'s: the old store's forget's
        admission time, so the forget shadow keeps the stamps the replay gave it.

        A candidate the old store never held goes without a vote too (`_never_held`): every quote
        of it lies in an Add whose words the old store's forgets partly withheld (``partly``:
        session id, request id) and overlaps no range a memory the old store held quoted
        (``held``: session id, request id, message ordinal, byte start, byte end). The
        rebuild's model drew it from words beside the forgotten ones that the old store drew
        nothing from ("The user's flat is a short walk from the Forbidden City." beside a
        forgotten "I live in Beijing."), in whatever words.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick decision got fewer than two
                answered votes; the forget's own errors.
        """
        earlier = self._evidence_of(scope, sources)
        rows = [row for row in self._memories(scope, past=True) if row.memory_id not in keep
                and row.quotes and all(span.evidence_id in earlier for span in row.quotes)]
        if not rows:
            return 0
        words = _words(statement)
        drawn = self._never_held(scope, rows, partly, held)
        targets = {row.memory_id: row for row in rows
                   if _words(row.statement) == words or row.memory_id in drawn}
        rest = [row for row in rows if row.memory_id not in targets]
        # The statement is forgotten: no provider sees it again, so it is not embedded (the
        # journal keeps no vector of it) and the judge reads it with its value hidden; whether a
        # memory carries the value is read here (`masked_forgotten`, `carries_forgotten`).
        # The replayed forget's tombstone keeps the vector the store already had for the
        # statement: a restatement in another script is read by it (`_close`).
        stone = next((stone for stone in self._tombstones(scope)
                      if stone.statement == statement), None)
        terms = content_terms(statement)
        shown = [row for row in rest if _restates(row.statement, [terms])]
        if stone is not None and (unit := stone.unit) is not None:
            worded = {row.memory_id for row in shown}
            shown += self._nearest([row for row in rest if row.memory_id not in worded],
                                   _Phrase(unit, stone.raw, stone.space))
        near = {row.memory_id for row in shown}
        shown += [row for row in self._shadowed(scope, statement, None, rest)
                  if row.memory_id not in near]
        others = [stone.statement for stone in self._tombstones(scope)]
        thing = stone is not None and stone.topic
        alone = claims_nothing(thing, statement)
        # Every nominated candidate is judged, a page at a time.
        for page in batched(shown if self._provider is not None else (), MAX_FORGET_CANDIDATES):
            shown = list(page)
            texts = [row.statement for row in shown]
            target = masked_forgotten(statement, texts, others, thing=thing)
            pick = pick_targets(
                target, texts, self._sender(CHAT_FORGET_REASONING_EFFORT), rounds=_rounds,
                whole=alone and target == statement)
            for i in sorted({*pick.targets,
                             *(i for i, role in enumerate(pick.roles) if role in _PARTS)}):
                if alone or exclusion(statement, shown[i].statement) is None and carries_forgotten(
                        statement, texts, shown[i].statement, close=stone is not None and _close(
                            stone, unit_vector(shown[i].vector) if any(shown[i].vector)
                            else None, shown[i].space), near=None if stone is None
                        else self._near(stone)):
                    targets.setdefault(shown[i].memory_id, shown[i])
        if not targets:
            return 0
        outcome = act(
            self._acts, scope, authorize(), session_id=session_id, kind=REPLAY,
            facts=AdminFacts(
                memory_ids=tuple(targets), adds=tuple(sorted(sources)),
                tombstone_ids=() if stone is None else (stone.object_id,), seeded=stone is None,
                seeded_digest=statement_digest(statement) if stone is None else None),
            seed=None, enforces=enforces)
        return 0 if outcome is None else len(outcome.done)

    def _shadowed(
        self, scope: ScopeV1, statement: str, phrase: _Phrase | None,
        rows: Sequence[_Candidate],
    ) -> list[_Candidate]:
        """The ``rows`` the forget shadow of ``statement`` alone matches
        (`recall_agent.forget_shadowed`), each read as the interactive Search reads a
        memory: the `sparse_terms` of its statement, keywords and quotes, and its vector
        when it lies in the statement's space. A name the store's other memories still
        hold is not let off here, unlike in Search (`recall_agent.surviving_names`)."""
        shadow = ForgetShadow.of(shadow_terms(statement),
                                 vectors=() if phrase is None else (phrase.vector,))
        if not shadow:
            return []
        found: list[_Candidate] = []
        for row in rows:
            texts = (" ".join((row.statement, *row.keywords)), *self._quoted(scope, row.quotes))
            held = frozenset(term for text in texts for term in sparse_terms(text))
            vector = (row.unit if phrase is not None and any(row.vector)
                      and row.space == phrase.space else None)
            if forget_shadowed(held, vector, True, shadow, space=row.space):
                found.append(row)
        return found

    def _never_held(self, scope: ScopeV1, rows: Sequence[_Candidate],
                sources: Set[tuple[str, str]],
                held: Set[tuple[str, str, int, int, int]]) -> set[str]:
        """The ``rows`` every quote of which lies in the Evidence of ``sources`` and overlaps no
        range of ``held`` in the same message (`forget_earlier`)."""
        if not rows or not sources:
            return set()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = {cast(str, row["object_id"]): (
                cast(str, row["session_id"]), cast(str, row["request_id"]), int(row["ordinal"]))
                for row in _evidence_pages(txn, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if (row["session_id"], row["request_id"]) in sources}
        ranges: dict[tuple[str, str, int], list[tuple[int, int]]] = {}
        for session, request, ordinal, start, end in held:
            ranges.setdefault((session, request, ordinal), []).append((start, end))
        return {row.memory_id for row in rows if row.quotes and all(
            (part := parts.get(quote.evidence_id)) is not None and not any(
                start < quote.byte_end and quote.byte_start < end
                for start, end in ranges.get(part, ()))
            for quote in row.quotes)}

    def _evidence_of(self, scope: ScopeV1, sources: Set[tuple[str, str]]) -> set[str]:
        """The ids of the scope's Evidence parts of ``sources`` (session id, request id)."""
        if not sources:
            return set()
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return {cast(str, row["object_id"]) for row in _evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if (row["session_id"], row["request_id"]) in sources}

    # In-chat requests ---------------------------------------------------------------
    def sentence_pick(self) -> SentencePick:
        """The core's pick over nominated sentences (``ForgetCore``'s ``sentences``), with this
        workspace's pick sender. A withheld byte is never shown to it."""
        def pick(target: str, texts: Sequence[str]) -> ForgetPickV1:
            return pick_targets(target, texts, self._pick_sender(), rounds=_rounds, minimal=False)

        return SentencePick(
            read=lambda spans: [" ".join(self._quote_pieces([span])) for span in spans],
            pick=pick, veto=exclusion, run=_rounds)

    def own_clauses(
        self, scope: ScopeV1, statements: Sequence[str],
        said: Sequence[tuple[QuoteSpanV1, str]],
    ) -> dict[QuoteSpanV1, tuple[tuple[QuoteSpanV1, str], ...]]:
        """What a forget of one sentence alone would withhold of it, where a memory quotes the
        same sentence: "I drink green tea every morning and my sister lives in Berlin." without
        the sister's clause for a request about the tea (``ForgetOwner.told_of``, which keeps no
        word of the asked fact readable). A sentence that goes whole has no entry."""
        phrase = self._phrases([probe(statements[0])])[0][0]
        found: dict[QuoteSpanV1, tuple[tuple[QuoteSpanV1, str], ...]] = {}
        for span, _ in said:
            told = self._owner.told_of(scope, span, self._seed(
                scope, statements[0], [span], phrase))
            pieces = tuple((piece, text) for piece, text in zip(
                told, self._quote_texts(told), strict=True) if token_seq(text))
            if pieces and told != (span,):
                found[span] = pieces
        return found

    def _scan(
        self, scope: ScopeV1, statements: Sequence[str], probes: Sequence[str],
        quoted: Sequence[QuoteSpanV1], *, phrases: Sequence[_Phrase] = (),
        local_others: Mapping[tuple[str, int, int], str] | None = None,
        local_value: Callable[[str], bool] | None = None,
        after: int | None = None, told_after: Forgotten | None = None,
        own: tuple[str | None, Sequence[ForgetAddPartV1]] | None = None,
        settled: Collection[QuoteSpanV1] = (), by_id: bool = False,
    ) -> tuple[list[QuoteSpanV1], list[tuple[QuoteSpanV1, str]], list[tuple[QuoteSpanV1, str]],
               list[tuple[QuoteSpanV1, str]]]:
        """The request sentences, the bounded candidates, those past the bound that may restate
        a probe and the others past it, the nearest first and, of two as near, the one told
        first.

        Every sentence of the scope's active Evidence is read. A sentence that is a forget
        request is one of these requests (its asked statement is one of ``statements``, a
        named speaker's prefix aside), taken whole unless already withheld, even where a
        memory recording it keeps a name readable, or another request, never a candidate.
        Any other sentence overlapping a withheld range or a target's quote is skipped. Any
        other sentence sharing ``CHAT_SCAN_SHARED`` `content_terms` with a probe (all of a short
        probe's) is a candidate, ranked by the largest share of a probe's terms it holds; so
        is one naming a shadow name of a probe (`recall_agent.shadow_terms`), after those
        (``NAMED_SHARE``): the forget's names hide every sentence it did not judge and keep
        (`recall_agent.forget_shadowed`), so it judges what they would hide. Given
        ``phrases``, the requests' vectors, every other sentence of every part at
        ``DENSE_FLOOR`` or more to one of them is a candidate too, nearest part first: a fact
        told in another language than the request shares no term with it. Of the
        ``CHAT_SCAN_CHUNKS * MAX_FORGET_CANDIDATES`` places, those by vector take up to half,
        those by terms the rest, and either takes what the other leaves. For one selected
        ID, words have priority and vectors fill up to one spare page. Past those,
        a sentence holding ``RESTATED_SHARE`` of a probe's terms, and two at least or
        all that a statement has, may restate it. With ``after``, only the
        parts ingested after that commit are read; with ``told_after``, a sentence the user
        told as their own statement after it, restating it, is no candidate. A local check
        also reads unscored sentences and value matches. It can clear exact quotes of distinct
        third-party facts. Sentences in ``settled`` are excluded.
        """
        wanted = [terms for probe in probes if (terms := content_terms(probe))]
        statement_terms = set(map(content_terms, statements))
        # Every sentence naming a name the forget's shadow will hold is read, so what that
        # name hides from the interactive Search is what the judge took or never saw, not
        # what it would have kept (a correction naming the old city).
        named = {name for probe in probes for name in shadow_terms(probe).names}
        asked = {asked_part(statement) for statement in statements}
        known = frozenset(map(_key, settled))
        held_quotes: dict[str, list[tuple[int, int]]] = {}
        for span in quoted:
            held_quotes.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        writer = self._writer
        cuts = SentenceReader(writer, request_sentences, _asks_complete)
        shared = _selection(writer, scope) if (
            self._reach is None and not phrases and local_others is None and local_value is None
            and after is None and told_after is None and own is None and not settled) else None
        building = shared if shared is not None and shared.epoch is None else None
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            epoch = writer.storage_epoch
            parts = (_evidence_pages(txn, query) if shared is None or building is not None else
                     shared.rows(txn, query, shared.possible(wanted, named)))
            rows = [row for row in parts
                    if _active_evidence(row)
                    and (self._reach is None or row["object_id"] in self._reach.told
                         or self._command == (row["session_id"], row["request_id"]))
                    and (after is None or row["ingested_commit_seq"] > after)]
            rows.sort(key=told_order)
            told = {} if told_after is None else {
                key: _Part.of(part) for key in (row["object_id"] for row in rows)
                if (part := embedded_original(writer, key)) is not None}
        near: dict[str, float] = {}
        # An ID's extra vote needs the vector of the assertion itself. A part of
        # a longer message can start or end in the middle of that assertion.
        candidates = rows
        if by_id and phrases:
            def message_key(part: Mapping[str, Any]) -> MessageKey:
                return MessageKey(part["session_id"], part["request_id"], part["ordinal"])

            split = {message_key(r) for r in rows if r["byte_start"]}
            candidates = [r for r in rows if (not split or message_key(r) not in split)
                          and not r["withheld_spans"] and len(cuts(r)) == 1
                          and len(asked_terms(r["text"])) >= FACT_TERMS]
        for batch in batched(candidates, SCORED_TOGETHER) if phrases else ():
            units = part_units(writer, self._owner.published_source, batch)
            for space in {phrase.space for phrase in phrases}:
                floor = calibration(space).cross(DENSE_FLOOR)
                compared = [(row["object_id"], unit) for row, unit in zip(batch, units, strict=True)
                            if unit is not None and row["embedding_space"] == space]
                scores = UnitRows([unit for _, unit in compared]).cosines_many(
                    [phrase.vector for phrase in phrases if phrase.space == space])
                for (part, _), *reached in zip(compared, *scores, strict=True):
                    if (score := max(reached)) >= max(floor, near.get(part, -1.0)):
                        near[part] = score
                if local_others is not None:
                    # With no comparable vector, every readable sentence needs review.
                    near |= dict.fromkeys(
                        {row["object_id"] for row in batch} - {part for part, _ in compared}, 1.0)
        requests: list[QuoteSpanV1] = []
        found: list[tuple[float, bool, QuoteSpanV1, str]] = []
        dense: list[tuple[float, QuoteSpanV1, str]] = []
        read_requests = add_parsed(writer, scope, writer.bind_content)
        for row in rows:
            text: str = row["text"]
            withheld = [(span["byte_start"], span["byte_end"]) for span in row["withheld_spans"]]
            quotes = held_quotes.get(row["object_id"], [])
            held = [*withheld, *quotes]
            # A request sentence, as the plugins split a message ("... Dr. Sato."), is never
            # judged; it is taken when it asks one of these requests, only as far as the
            # request goes: a clear replacement said after it ("..., I live at 27 Birch Lane
            # now.") stays (`request_reach`).
            mine = own is not None and row["request_id"] == own[0]
            asking_ranges: list[tuple[int, int]] = []
            cut = cuts(row)
            if building is not None:
                building.observe(row, cut)
            for start, end, asking in cut:
                sentence = text[start:end]
                if not asking:
                    continue
                asking_ranges.append((start, end))
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                stop = start + (request_reach(sentence) or len(sentence))
                last = row["byte_start"] + len(text[:stop].encode("utf-8"))
                if not _spent(sentence, first, last, withheld, asked) and any(
                        statement == own or statement.endswith(f": {own}")
                        for own in map(asked_part, requested(sentence, complete=True))
                        for statement in asked):
                    requests.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=first,
                                                byte_end=last))
            # Nor is one the request parse read in the part's Add, whatever its wording; that
            # of ``own`` (an in-chat forget's Add and its parts) is taken as they are.
            read_here: Sequence[ParsedRange] = ()
            if row["kind"] == _USER_MESSAGE:
                read_here = [(found_.start, found_.end, found_.stop, tuple(
                    (low, high) for low, high in found_.asked))
                    for part in own[1] if part.ordinal == row["ordinal"]
                    for found_ in part.requests] if own is not None and mine else \
                    read_requests(str(row["request_id"])).get(int(row["ordinal"]), ())
            raw, base = text.encode("utf-8"), int(row["byte_start"])
            for first, last, _, quoted_ranges in read_here:
                low, high = max(first, base), min(last, base + len(raw))
                words = " ".join(raw[start - base:end - base].decode("utf-8", "ignore")
                                 for start, end in quoted_ranges if base <= start)
                if (mine and own is not None and own[0] and not quoted_ranges
                        and not quotes and not withheld
                        and exact_own_sentence(row, statements, read_here)):
                    words = text
                if (mine and low < high and words in asked
                        and not _spent(raw[low - base:high - base].decode("utf-8", "ignore"),
                                       low, high, withheld, asked) and not any(
                            span.evidence_id == row["object_id"] and span.byte_start < high
                            and low < span.byte_end for span in requests)):
                    requests.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=low,
                                                byte_end=high))
            if self._reach is not None:
                # Only the command itself may be withheld of what is told after it.
                self._reach = self._reach.with_commands(
                    r for r in requests if r.evidence_id == row["object_id"])
            for start, end, _ in cut:
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                last = row["byte_start"] + len(text[:end].encode("utf-8"))
                sentence = text[start:end]
                span = QuoteSpanV1(evidence_id=row["object_id"], byte_start=first, byte_end=last)
                if _key(span) in known or self._reach is not None and not self._reach.before(
                        span):
                    continue
                if (
                        any(low < end and start < high for low, high in asking_ranges) or any(
                            low < last and first < high for low, high, *_ in read_here)):
                    continue
                if any(first < high and low < last for low, high in held):
                    # A complete forget judges the readable rest of a sentence an earlier
                    # forget withheld part of, as Search finds it (its remainder), never the
                    # withheld bytes: "... moved to Xiamen, and I live in Xiamen now."
                    if _covered(first, last, withheld) or any(
                            first < high and low < last for low, high in quotes):
                        continue
                    sentence = readable_text(sentence, first, [
                        (max(low, first), min(high, last)) for low, high in withheld
                        if first < high and low < last])
                    if local_others is not None and not sentence.strip().rstrip(".。"):
                        continue  # A withheld quote can leave just the sentence stop.
                # What a message making a forget request says besides restates nothing anew.
                if told_after is not None and row["object_id"] in told and restates(told_quote(
                        told[row["object_id"]], first, last, asserts), told_after) and not (
                        row["role"] == "user" and requested(row["text"], complete=True)):
                    continue
                terms = content_terms(sentence)
                share = max((len(terms & probe) / len(probe) for probe in wanted
                             if len(terms & probe) >= min(CHAT_SCAN_SHARED, len(probe))),
                            default=0.0)
                if not share and named and not named.isdisjoint(sparse_terms(sentence)):
                    share = NAMED_SHARE
                if (local_others is not None and local_others.get(_key(span)) == sentence
                        and near.get(row["object_id"], -1.0)
                        < calibration(row["embedding_space"]).same(CLAUSE_COSINE)):
                    continue
                if share or local_value is not None and local_value(sentence):
                    found.append((share, share >= RESTATED_SHARE and any(
                        len(both := terms & probe) >= RESTATED_SHARE * len(probe)
                        and (len(both) >= CHAT_SCAN_SHARED or probe in statement_terms)
                        for probe in wanted), span, sentence))
                elif row["object_id"] in near:
                    dense.append((near[row["object_id"]], span, sentence))
        if building is not None:
            building.epoch = epoch
        found.sort(key=lambda entry: -entry[0])
        dense.sort(key=lambda entry: -entry[0])
        bound = CHAT_SCAN_CHUNKS * MAX_FORGET_CANDIDATES
        spare = max(0, bound - len(found))
        by_vector = min(len(dense), min(MAX_FORGET_CANDIDATES, spare) if by_id else
                        max(bound // 2, spare))
        first, rest = found[:bound - by_vector], found[bound - by_vector:]
        return (requests, [entry[-2:] for entry in (*first, *dense[:by_vector])],
                [entry[-2:] for entry in rest if entry[1]],
                [*(entry[-2:] for entry in rest if not entry[1]),
                 *(entry[-2:] for entry in dense[by_vector:])])

    def review_messages(
        self, scope: ScopeV1, grant: PrincipalGrant, session: str, ids: Sequence[str],
        spans: Sequence[QuoteSpanV1],
    ) -> None:
        """Finish a confirmed selection's unread messages under the late review rules.

        Only the nominated ranges of the original Adds are in scope. A memory
        that still rests on one keeps its words, even if it too states the fact.
        """
        stones = self._stones(scope, dict.fromkeys(ids, 0))
        if not stones:
            return
        writer = self._writer
        with writer.write_scope():
            parts = {key: part for key in {span.evidence_id for span in spans}
                     if (part := embedded_original(writer, key)) is not None
                     and part["scope_id"] == scope.scope_id and _active_evidence(part)}
            heads = self._owner.citing_heads(scope, set(parts))
            kept = [quote for head in heads.values() for quote in head.quote_spans]
            readable = _outermost(span for span in spans if span.evidence_id in parts
                                  and self._unheld(span, whole=True) and not _overlaps(span, kept))
            entries: list[_Entry] = []
            for span, text in zip(readable, self._quote_texts(readable), strict=True):
                if text and not requested(text, complete=True):
                    row = parts[span.evidence_id]
                    vector = row["embedding"]
                    entries.append(((span, text), text, unit_vector(vector) if any(vector)
                                    else None, row["embedding_space"], []))
        if not entries:
            return
        book = self._readings()
        back = self._kept_new(self._restated(
            stones, entries, self._pick_sender(), scope=scope, book=book, nominated=True,
            operation=self._check_name("review", *ids), asked=lambda _, __: False, by_date=True))
        back, offers = self._offered(scope, parts.values(), back, (), bounds=readable)
        with reviewing(offers):
            enforce(self._acts, scope, lambda: grant, session_id=session, kind=REPLAY,
                    adds={(part["session_id"], part["request_id"]) for part in parts.values()},
                    found=back.by_stone(stones), calls=back.calls)
        book.finish(scope.scope_id)

    def enforce_add(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        request_id: str,
    ) -> Enforced:
        """The check after every Add: what that Add tells again of a forgotten fact goes.

        It reads this Add's sentences and the memories changed since it arrived
        (`_relearned`), and hands what it found to the store as one act per tombstone, bound
        to this Add (`forget_enforce.enforce`). A memory that existed before the Add, and any
        byte of another message, is out of its reach: it is named in ``left``. What the user
        told as a new value beside a request stays (`_told_new`).

        Raises:
            QuoteMemError: ``provider_unavailable`` when readings are missing (`_restated`);
                the forget's own errors. Running it again finds what is left, and asks only
                for the readings it lacks. A provider that answers others and never this vote
                is given up on, as before the commit (``ingestion.repeat_check``).
        """
        def check() -> None:
            authorize()

        book = self._readings()
        heard = Unanswered(ProviderWatch(check).over(
            cast(StructuredInferenceProvider, self._provider)))
        back, adds, offers = self._relearned(
            scope, request_id, self._pick_sender(provider=heard), book,
            refused=lambda: not heard.failure().waits)
        with reviewing(offers):
            done = enforce(self._acts, scope, authorize, session_id=session_id, adds=adds,
                           found=back.by_stone(), calls=back.calls)
        book.finish(scope.scope_id)
        return done

    def before_commit(
        self, scope: ScopeV1, adds: Sequence[str], facts: Sequence[NewFactV1], *,
        sentences: bool, refused: Callable[[], bool],
    ) -> RepeatsTold:
        """The check after every Add, asked while its review still holds its facts
        (``ingestion.repeat_check``): which of ``facts`` state a forgotten one, each with the
        words that go with it (`_put_to_person`), and what a reply or a request says of it.
        Another fact that quotes some of those words keeps what it rests on (`_resting`).
        Asked about no fact, it names the sentences that tell a forgotten one with no refused
        fact resting on them. What the Adds wrote until then keeps what it rests on.

        It asks what `enforce_add` asks, which takes the answers as they are. Of what the user
        said after a forget (`_said_since`), of a forget this very Add asked for, and of a
        correction the user confirmed (`is_correction`), it asks only what the Add judge read
        as the forgotten fact (``NewFactV1.restates``). What a request of the Add itself asks
        for has no tombstone yet: a fact told in its sentence is read against the request's own
        words (`_asked_for`).

        Raises:
            QuoteMemError: ``provider_unavailable`` when readings are missing (`_decided`).
        """
        asked_for = self._asked_for(scope, adds, facts, refused)
        told = self._told_before(
            scope, adds, [fact for fact in facts if fact.position_key not in asked_for],
            sentences=sentences, refused=refused)
        return replace(told, repeats={**told.repeats, **dict.fromkeys(asked_for, ())})

    def _asked_for(
        self, scope: ScopeV1, adds: Sequence[str], facts: Sequence[NewFactV1],
        refused: Callable[[], bool],
    ) -> set[PositionKey]:
        """The ``facts`` that tell what the request beside them asks to forget: "it is 4471" of
        "Forget my locker code, it is 4471.", never "I adopted a grey cat" told there. One whose
        readings are given up on counts as told, for its request would leave it otherwise."""
        pages: dict[str, dict[str, PositionKey]] = {}
        for fact in facts:
            for words in fact.asked:
                pages.setdefault(words, {})[":".join((
                    min(quote.evidence_id for quote in fact.quote_spans),
                    self._writer.bind_content("relearn-asked", [fact.statement, words])))
                ] = fact.position_key
        if not pages:
            return set()
        said = {fact.position_key: fact.statement for fact in facts}
        asks = [(words, dict(page)) for words, texts in pages.items()
                for page in batched(texts.items(), MAX_FORGET_CANDIDATES)]
        readings = self._decided(
            [Page(words, {name: said[key] for name, key in page.items()}, thing=True)
             for words, page in asks], self._pick_sender(), scope=scope, book=self._readings(),
            operation=self._check_name("review", next(iter(adds))), refused=refused)
        return {page[name] for (_, page), votes in zip(asks, readings.pages, strict=True)
                for name, vote in votes.items() if vote.answer != "no"}

    def _told_before(
        self, scope: ScopeV1, adds: Sequence[str], facts: Sequence[NewFactV1], *,
        sentences: bool, refused: Callable[[], bool],
    ) -> RepeatsTold:
        """`before_commit` for what the user asked to forget before these Adds."""
        writer, stones = self._writer, self._tombstones(scope)
        if not stones:
            return RepeatsTold()
        rows = {fact.position_key: _Candidate(
            str(fact.position_key), "", "", fact.statement, fact.quote_spans, fact.vector,
            fact.space, groups=fact.support_groups,
            told_again=fact.told_again, restates=fact.restates, other_only=fact.other_only)
            for fact in facts}
        stored: dict[str, list[dict[str, Any]]] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for request_id in adds:
                parts = list(_evidence_pages(txn, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    request_id=request_id)))
                if parts:
                    stored[request_id] = parts
        told_in = {cast(str, part["object_id"]): request_id
                   for request_id, parts in stored.items() for part in parts}
        # A fact an earlier Add left open is checked with the last one, as `enforce_add` does.
        placed = {key: next((told_in[quote.evidence_id] for quote in row.quotes
                             if quote.evidence_id in told_in), next(reversed(stored), ""))
                  for key, row in rows.items()}
        saved: list[_Candidate] | None = None

        def written() -> list[_Candidate]:
            nonlocal saved
            if saved is None:
                first = min(p["ingested_commit_seq"] for rows in stored.values() for p in rows)
                saved = self._memories(scope, after=max(0, first - 1))
            return saved

        back = _Back()
        for request_id, parts in stored.items():
            own = {key: row for key, row in rows.items() if placed[key] == request_id}
            if not own and not sentences:
                continue
            turns = {turn_key(writer, scope, turn) for turn in _turns(request_id, parts)}
            asked_at = min((record.created_at for record in requests_of(writer, scope)
                            if record.turn in turns
                            or record.answer is not None and record.answer.turn in turns),
                           default=None)
            fresh = {stone.object_id for stone in stones if is_correction(request_id)
                     or asked_at is not None and stone.created_at >= asked_at}
            book, operation = self._readings(), self._check_name("review", request_id)
            told = self._kept_new(self._restated(
                # Of two forgets of one statement the earlier one speaks for it.
                sorted(stones, key=lambda stone: stone.object_id not in fresh),
                self._entries(list(own.values()), parts, rests=True), self._pick_sender(),
                scope=scope, operation=operation, book=book, asked=_asking(parts), by_date=True,
                by_judge=fresh, written=written,
                # A later round asks only about the facts the first one did not write.
                known=answers(book.recorded(scope.scope_id, operation)), refused=refused,
                messages=parts))
            back = replace(back, memories=(*back.memories, *told.memories),
                           spans=(*back.spans, *told.spans), echoes=(*back.echoes, *told.echoes),
                           beside={**back.beside, **told.beside})
        refused_rows = {row.memory_id: row for row, _ in back.memories}
        goes = set(refused_rows)
        if not goes and not back.spans:
            return RepeatsTold()
        # A fact the round does not write rests on nothing.
        rows = {fact.position_key: rows[fact.position_key] for fact in facts
                if fact.written or rows[fact.position_key].memory_id in goes}
        stays = [*(row for row in rows.values() if row.memory_id not in goes), *written()]
        parts = [part for some in stored.values() for part in some]
        puts = self._put_to_person(scope, parts, back, stays)
        bare = _bare([row for row in rows.values() if row.memory_id not in goes], parts, [
            (put.span, put.stone) for put in puts])
        along = {row.memory_id for row, _ in _along(bare, puts, back.beside)}
        # A fact that stays could not be written without its words. They go once it is.
        if along == {row.memory_id for row in bare}:
            goes |= along
        if facts and not goes:
            return RepeatsTold()
        if not facts:
            tells = {_key(echo.span): echo.tombstone for echo in back.echoes}
            return RepeatsTold(sentences=(
                *(ToldSentenceV1(put.span, statement_digest(put.words)
                                 if put.offer is not None else None) for put in puts),
                *(ToldSentenceV1(span, echoes=tells.get(_key(span))) for span, _ in back.spans
                  if not _overlaps(span, [put.sentence for put in puts]))))
        elsewhere = [*(put.sentence for put in puts), *(
            quote for row in stays for quote in row.quotes)]
        found: dict[PositionKey, tuple[QuoteSpanV1, ...]] = {}
        for key, row in rows.items():
            if row.memory_id not in goes:
                continue
            row = refused_rows.get(row.memory_id, row)
            here = [put for put in puts if _overlaps(put.sentence, row.quotes)]
            # The sentences no refused fact rests on go when every fact is written.
            puts = [put for put in puts if put not in here]
            found[key] = (*(put.span for put in here), *_outermost(
                piece for quote in row.quotes
                for piece in assertion_sources(writer, scope, quote, (row.statement,))
                if not _overlaps(piece, elsewhere)))
        cut = [span for spans in found.values() for span in spans]
        return RepeatsTold(found, {
            key: rests for key, row in rows.items()
            if key not in found and (rests := self._resting(scope, row, cut))})

    def _resting(
        self, scope: ScopeV1, row: _Candidate, cut: Sequence[QuoteSpanV1],
    ) -> dict[QuoteSpanV1, tuple[QuoteSpanV1, ...]]:
        """What ``row`` keeps of each quote that loses some of ``cut``: the clauses that say it,
        or, where the words do not show which, every clause that stays. A quote whose own clause
        goes is not named: the fact goes with it, and comes back with the person's decision."""
        rests: dict[QuoteSpanV1, tuple[QuoteSpanV1, ...]] = {}
        for quote in row.quotes:
            if not _overlaps(quote, cut):
                continue
            text, = self._quote_texts([quote])
            kept = assertion_sources(self._writer, scope, quote, (row.statement,)) or [
                piece for piece in _clauses(quote, text) if not _overlaps(piece, cut)]
            if kept and not any(_overlaps(piece, cut) for piece in kept):
                rests[quote] = tuple(kept)
        return rests

    def _put_to_person(
        self, scope: ScopeV1, parts: Iterable[dict[str, Any]], back: _Back,
        stays: Iterable[_Candidate], *, named: Sequence[QuoteSpanV1] = (),
        bounds: Sequence[QuoteSpanV1] = (),
    ) -> list[_Put]:
        """What goes of the person's own statements because of ``back``, each for them to decide
        on (``store.add_review``).

        A vote says that a sentence, or a fact told in it, repeats a forgotten one. It does not
        say that nothing else is told there, and it can be wrong or end without an answer. So no
        such sentence stays as it is, and none of its words are lost in silence: whole clauses
        go, and the person is asked about them. They are the clauses that hold the words known
        to repeat the fact (`assertion_sources`, `echo_sources`), or all of them where the words
        do not show which. A complete assertion that supports the fact on its own can repeat
        it in other words. A clause that a fact of ``stays`` rests on stays, unless no other
        could go.

        A request keeps its own rules, and ``named`` words go for another reason. A question of
        one clause tells nothing to decide on, unless a fact was read in it.
        """
        writer = self._writer
        mine = {cast(str, part["object_id"]): part for part in parts
                if part["kind"] == _USER_MESSAGE}
        survivors = list(stays)
        kept = [q for row in survivors for q in row.quotes if q.evidence_id in mine]

        def alone(quote: QuoteSpanV1, statement: str, forgotten: str) -> bool:
            """A whole assertion on its own, with no kept memory resting on it."""
            part = mine[quote.evidence_id]
            if not _active_evidence(part):
                return False
            for sentence, text in self._readable(part):
                if not _within(quote, (sentence,)) or quote.byte_start != sentence.byte_start:
                    continue
                end = sentence.byte_start + len(_CLAUSE_END.sub("", text).encode())
                return (quote.byte_end >= end and not _overlaps(sentence, kept)
                        and len(clause_pieces(text)) == 1 and asserts(text)
                        and by_user(text, len(text), statement) is True
                        and exclusion(forgotten, text) is None and keeps_signs(statement, text)
                        and negated(statement) == negated(text)
                        and numeric_values(statement) == numeric_values(text))
            return False

        def words(row: _Candidate, stone: _Stone | None = None) -> Sequence[QuoteSpanV1]:
            quotes = {i: quote for i, quote in enumerate(row.quotes) if quote.evidence_id in mine}
            found = [piece for quote in quotes.values() for piece in assertion_sources(
                writer, scope, quote, (row.statement,))]
            if found and stone and about_user(row.statement) and about_user(stone.statement):
                # An independent citation can tell the same fact in another language.
                # A fragment of a joint citation cannot speak for the group.
                for group in row.groups:
                    if len(group) != 1 or (quote := quotes.get(group[0])) is None:
                        continue
                    if not _overlaps(quote, found) and alone(quote, row.statement, stone.statement):
                        found.append(quote)
            return found or tuple(quotes.values())

        puts: list[_Put] = []
        with writer.write_scope():
            facts = [(span, stone) for row, stone in back.memories
                     for span in words(row, stone)]
            claims = [*facts, *back.spans]
            shared = [span for row in survivors for span in words(row)]
            for part in original_rows(writer, (mine[key] for key in dict.fromkeys(
                    span.evidence_id for span, _ in claims) if key in mine)):
                held = [QuoteSpanV1(
                    evidence_id=part["object_id"], byte_start=cut["byte_start"],
                    byte_end=cut["byte_end"]) for cut in part["withheld_spans"]]
                for sentence, text in self._readable({**part, "withheld_spans": ()}):
                    told = [claim for claim in claims if _overlaps(claim[0], (sentence,))]
                    if not told or requested(text, complete=True):
                        continue
                    offered = (asserts(text) or len(clause_pieces(text)) > 1
                               or any(_overlaps(span, (sentence,)) for span, _ in facts))
                    # A deferred citation can end inside the clause put to the person.
                    outside = subtract_spans([sentence], bounds) if bounds else ()
                    for span, said in _clauses_told(
                            sentence, text, told, shared, named, [*held, *outside]):
                        puts.append(_Put(
                            span, next((stone for claim, stone in told
                                        if _overlaps(claim, (span,))), told[0][1]), sentence, said,
                            review_binding(writer, part, span.byte_start, span.byte_end, said)
                            if offered else None))
        return puts

    def _offered(
        self, scope: ScopeV1, parts: Iterable[dict[str, Any]], back: _Back,
        written: Iterable[_Candidate], *, named: Sequence[QuoteSpanV1] = (),
        bounds: Sequence[QuoteSpanV1] = (),
    ) -> tuple[_Back, list[ContentBindingDigest]]:
        """``back`` as it goes once its Adds are stored, the person's own statements clause by
        clause (`_put_to_person`), and what offers those to them. ``written`` are the memories
        of the same Adds, and go with the last words that show them (`_along`)."""
        parts = list(parts)
        goes = {row.memory_id for row, _ in back.memories}
        rest = [row for row in written if row.memory_id not in goes]
        puts = self._put_to_person(scope, parts, back, rest, named=named, bounds=bounds)
        sentences = [put.sentence for put in puts]
        spans = (*((span, stone) for span, stone in back.spans if not _overlaps(span, sentences)),
                 *((put.span, put.stone) for put in puts))
        return replace(
            back, memories=(*back.memories, *_along(_bare(rest, parts, spans), puts, back.beside)),
            spans=spans), [put.offer for put in puts if put.offer is not None]

    def _linked(
        self, scope: ScopeV1, request_id: str, parts: Sequence[Mapping[str, Any]],
    ) -> tuple[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]], ...]:
        """Place this Add's messages on the requests they asked or answered, by the turn each
        was read under: a tagged turn's binding, else the Add and the message's position."""
        turns = _turns(request_id, parts)
        return self._acts.link(scope, turns) if turns else ()

    def _prior_confirmation(
        self, scope: ScopeV1, record: ForgetRequestV1, part: Mapping[str, Any],
        span: QuoteSpanV1, stones: Sequence[_Stone],
    ) -> _Stone | None:
        """Without a turn tag the Add reads a separate chat request. Only its exact asked
        range can join a previous confirmation in this session."""
        descriptor = cast(Mapping[str, str | None], part["source_descriptor"] or {})
        command = record.asked if record.command_ranges is None else record.command_ranges
        if (record.state != READ or record.said.route != "chat" or record.said.imported
                or record.said.speaker is not None or record.answer is not None
                or record.limits or record.selects or record.told
                or record.in_message(command) != ((span.byte_start, span.byte_end),)
                or descriptor.get("forget_turn_binding")
                or self._forget_withheld(span)):
            return None
        text = self._quote_texts([span])[0]
        if not text:
            return None
        raw, base = cast(str, part["text"]).encode("utf-8"), int(part["byte_start"])
        # The plugin sends the words its reading named, the turn says them in a sentence.
        named = [raw[start - base:end - base].decode("utf-8", "ignore")
                 for start, end in record.in_message(record.named)]
        session = part["session_id"]
        own = self._confirmed_stones(scope, self._handled_key(scope, session, text))
        # The plugin can key its confirmation on the full parsed request,
        # including a replacement. Only the shorter command is maskable.
        full = record.in_message(record.asked)
        if not own and command != record.asked and len(full) == 1:
            (low, high), = full
            if base <= low <= span.byte_start < span.byte_end <= high <= base + len(raw):
                try:
                    words = raw[low - base:high - base].decode("utf-8")
                except UnicodeDecodeError:
                    return None
                own = self._confirmed_stones(scope, self._handled_key(scope, session, words))
        if not own and named:
            each = [self._confirmed_stones(scope, self._handled_key(scope, session, words))
                    for words in named]
            own = set[str]().union(*each) if all(each) else own
        return next((stone for stone in stones if stone.object_id in own), None)

    @staticmethod
    def _asked_places(record: ForgetRequestV1, span: QuoteSpanV1, part: Mapping[str, Any],
                      written: Sequence[_Candidate]) -> tuple[list[str], list[QuoteSpanV1]]:
        """What a request asks for, in its own words, and where its message says them.

        The words that ask and all that stands beside stay: a new value told in the same
        sentence is no part of what was asked. What another memory of the message quotes is
        told as well, so a place ends before it."""
        raw, base = cast(str, part["text"]).encode("utf-8"), int(part["byte_start"])

        def said(start: int, end: int) -> str:
            return raw[start - base:end - base].decode("utf-8", "ignore")

        ranges = [place for place in record.in_message(record.named)
                  if span.byte_start <= place[0] < place[1] <= span.byte_end]
        if not ranges:
            text = said(span.byte_start, span.byte_end)
            for words in requested(text, complete=True) or (direct_object(text) or text,):
                at = text.find(words)
                if at < 0:
                    return [], []
                start = span.byte_start + len(text[:at].encode("utf-8"))
                ranges.append((start, start + len(words.encode("utf-8"))))
        asked, places = list[str](), list[QuoteSpanV1]()
        for start, end in ranges:
            words = said(start, end)
            reach = asked_part(words)
            asked.append(reach)
            if words.startswith(reach):
                end = start + len(reach.encode("utf-8"))
            place = span.model_copy(update={"byte_start": start, "byte_end": end})
            told = min((quote.byte_start for row in written for quote in row.quotes
                        if _overlaps(place, (quote,))), default=end)
            if kept := said(start, max(start, told)).rstrip():
                places.append(span.model_copy(update={
                    "byte_start": start, "byte_end": start + len(kept.encode("utf-8"))}))
        return asked, places

    def _asked_before(
        self, scope: ScopeV1, record: ForgetRequestV1, span: QuoteSpanV1, asked: Sequence[str],
        stones: Sequence[_Stone],
    ) -> _Stone | None:
        """For a request that took nothing: the forget that took what it asks for. They show
        what is gone already as much as the message that told it.

        That is the forget of another request of its message (`went_beside`), or the last one
        of another message that took its very words. Words a memory still tells are no such
        words, nor are those of a thing nobody forgot."""
        if (record.state not in (READ, KEPT, DONE) or record.origin != PERSON or record.about
                or record.question is not None
                or self._forget_withheld(span)):
            return None
        if stone := self.went_beside(scope, record.id, " ".join(asked)):
            return stone
        if (record.said.imported or record.said.speaker is not None or not asked
                or not all(content_terms(words) for words in asked)
                or any(token_contained(words, text) for text in self._still_told(scope, (span,))
                       for words in asked)):
            return None
        writer = self._writer
        requests = [other for other in requests_of(writer, scope) if other.origin == PERSON]
        beside = {run for other in requests for run in other.runs
                  if other.said.evidence == record.said.evidence is not None}
        latest = sorted((stone for stone in stones if stone.object_id and (
            row := writer.get_row("tombstone", stone.object_id)) is not None
                         and row["forget_run_id"] not in beside),
                        key=lambda stone: -stone.created_at)

        def said(stone: _Stone, texts: Iterable[str]) -> bool:
            taken = (stone.statement, *texts)
            return all(any(token_contained(words, text) for text in taken) for words in asked)

        # The statement says it mostly. Only then the messages are opened.
        if (stone := next((stone for stone in latest if said(stone, ())), None)) is not None:
            return stone
        return next((stone for stone in latest
                     if said(stone, self._taken_words(stone, requests))), None)

    def went_beside(
        self, scope: ScopeV1, record_id: str, words: str, *, remembered: bool = False,
    ) -> _Stone | None:
        """The tombstone of what another request of the same message took, for a request that
        asks for ``words``, took no memory and left nothing open.

        They went with it where that told them too, or that request has the very words, and no
        memory that stays tells them. What it told of a person or an animal they do not name is
        not theirs. ``remembered`` asks for a memory it took or reworded, as "forgotten" is said
        of memories."""
        writer, named = self._writer, subject_ties(words)
        asked = fact_terms(probe(words)) - _NAMES_NOTHING
        with writer.write_scope():
            records = {record.id: record for record in requests_of(writer, scope)
                       if record.origin == PERSON}
            # One character is a part of many words. It names no thing alone.
            if (mine := records.get(record_id)) is None or mine.said.evidence is None or not any(
                    len(term) > 1 for term in asked):
                return None
            account = Account.of(mine)
            took = {record.id: record for record in records.values()
                    if record.said.evidence == mine.said.evidence and record.changed is not None
                    and not (remembered and record.changed.words_only)}
            own = {key: own_words(writer, record) for key, record in (took | {
                record_id: mine}).items()}
            asking = [span for spans in own.values() for span in spans]
            if not account.no_memory or account.left or not took or any(
                    asked <= shown_terms(text) for text in self._still_told(scope, asking)):
                return None
            again = {run for key, record in took.items() if any(
                token_contained(words, text) for text in withheld_texts(writer, own[key]))
                for run in record.runs}
            runs = {run for record in took.values() for run in record.runs}
            skip = {span.evidence_id for span in asking}
            return next((stone for stone in self._tombstones(scope)
                         if (row := writer.get_row("tombstone", stone.object_id)) is not None
                         and (run := row["forget_run_id"]) in runs and (run in again or any(
                             asked <= shown_terms(told) and (points_at(words) or subject_ties(
                                 f"{stone.statement} {told}") <= named)
                             for told in (stone.statement, *self._taken_words(
                                 stone, (), skip=skip))))), None)

    def _still_told(self, scope: ScopeV1, asking: Sequence[QuoteSpanV1]) -> Iterator[str]:
        """What the memories that can be read tell, as they state it and as it was said. A quote
        of the words ``asking`` for a forget tells nothing."""
        for row in self._candidate_rows.pool(scope):
            yield row.statement
            yield from (text for quote, text in zip(row.quotes, row.quote_texts, strict=True)
                        if not _overlaps(quote, asking))

    def _taken_words(
        self, stone: _Stone, requests: Sequence[ForgetRequestV1], *,
        skip: Set[str] = frozenset(),
    ) -> Iterator[str]:
        """What one forget took, in its own words, as it was said (outside the message parts
        ``skip``) and as it was asked."""
        writer = self._writer
        with writer.write_scope():
            row = writer.get_row("tombstone", stone.object_id)
            if row is None or row["scope_id"] != stone.scope_id:
                return
            for part in original_rows(writer, (
                    part for part in writer.get_rows("evidence", row["source_evidence_ids"])
                    if part is not None and part["scope_id"] == stone.scope_id
                    and part["object_id"] not in skip)):
                raw, base = cast(str, part["text"]).encode("utf-8"), int(part["byte_start"])
                yield from (raw[item["byte_start"] - base:item["byte_end"] - base].decode(
                    "utf-8", "ignore") for item in part["withheld_spans"]
                    if item["run_id"] == row["forget_run_id"])
            for own in (own for request in requests if row["forget_run_id"] in request.runs
                        for own in own_words(writer, request)):
                part = original_row(writer, writer.get_row("evidence", own.evidence_id))
                if part is not None:
                    base = int(part["byte_start"])
                    yield cast(str, part["text"]).encode("utf-8")[
                        own.byte_start - base:own.byte_end - base].decode("utf-8", "ignore")

    def enforce_own_words(self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *,
                          session_id: str, request_id: str) -> None:
        """After an Add's own requests were settled: the words of one that found nothing,
        because an earlier forget took them already, go as that forget's do."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = list(_evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id)))
        linked = self._linked(scope, request_id, parts)
        stones = self._tombstones(scope) if linked else []
        if not stones:
            return
        written = self._memories(scope, after=max(
            0, min(row["ingested_commit_seq"] for row in parts) - 1))
        enforce(self._acts, scope, authorize, session_id=session_id,
                adds=frozenset((str(part["session_id"]), request_id) for part in parts),
                found=_Back(spans=tuple(
                    self._late_words(
                    scope, linked, parts, stones, written, settled=True))).by_stone())

    def _late_words(
        self, scope: ScopeV1, linked: Iterable[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]]],
        parts: Sequence[Mapping[str, Any]], stones: Sequence[_Stone], written: Sequence[_Candidate],
        *, settled: bool = False,
    ) -> list[tuple[QuoteSpanV1, _Stone]]:
        """This Add's own words of requests that were carried out before it was stored (the
        plugin forgets in its prompt hook and stores the turn at its end): each with the
        tombstone of its own forget, by its Run, receipt or confirmed request tag."""
        writer, mine = self._writer, {part["object_id"]: part for part in parts}
        found: list[tuple[QuoteSpanV1, _Stone]] = []
        for record, words in linked:
            late = [span for span in words if span.evidence_id in mine]
            if not late:
                continue
            with writer.write_scope():
                if not record.taken:
                    # A plugin may have sent a replacement as part of its request.
                    # This confirmation has no authority over a fact the Add just stored.
                    # A request said more than once has the same words at each place.
                    for span in late:
                        part = mine[span.evidence_id]
                        asked, places = self._asked_places(record, span, part, written)
                        prior = (self._prior_confirmation(scope, record, part, span, stones)
                                 if len(late) == 1 else None) or (self._asked_before(
                                     scope, record, span, asked, stones)
                                     if settled or record.state != READ else None)
                        if prior is not None:
                            found += [(place, prior) for place in places
                                      if not self._forget_withheld(place)]
                    continue
                receipt = None if record.receipt is None else writer.read_logical(
                    record.receipt, "receipt")
                stone = next((stone for stone in stones if isinstance(receipt, ForgetReceiptV3)
                              and stone.tombstone_seq == receipt.tombstone_seq or (
                                  (row := writer.get_row("tombstone", stone.object_id)) is not None
                                  and row["forget_run_id"] in record.runs)), None)
                if stone is not None:
                    found += [(span, stone) for span in late if not self._forget_withheld(span)]
        return found

    def _kept_new(self, back: _Back) -> _Back:
        """``back`` without the sentences that tell a new value beside a request."""
        return replace(
            back, spans=tuple(entry for entry in back.spans if not self._told_new(entry[0])))

    def _relearned(
        self, scope: ScopeV1, request_id: str, sender: Send, book: KeptBook, *,
        refused: Callable[[], bool],
    ) -> tuple[_Back, frozenset[AddKey], list[ContentBindingDigest]]:
        """What one Add restated of a forgotten statement: its memories and its sentences, each
        with the tombstone it restates, the Add itself, which every act on them is bound
        to (`enforce_add`), and what of it is put to the person (`_put_to_person`). It finds
        and judges, with its readings in ``book``; it takes nothing.

        The Add's memories are the current ones changed since its earliest Evidence was
        ingested; its sentences are the readable sentences of its own Evidence, user and
        assistant alike, so a restatement the extraction stored nowhere (a question about the
        forgotten fact, an acknowledgement of the forget) is found too. A memory whose
        statement is a tombstone's statement word for word (an entity forgotten with its last
        memory is minted anew, so the tombstone's own key no longer matches) is taken
        without a vote. Each other memory or sentence that restates a tombstone's statement
        (`_restates`), or whose vector (a sentence's: its Evidence part's) is at
        ``DENSE_FLOOR`` or more to the tombstone's (a restatement in another language), is
        judged against it, the ``MAX_FORGET_CANDIDATES`` nearest in one pick, and taken when
        it states it or part of it and states no other fact (`forget_match.exclusion`):
        ``RELEARN_PICKS`` tombstones at most, those restated in words first, then the nearest.
        No tombstone, no Evidence of the Add or no such memory or sentence makes no call, and
        nor do words the person decided to keep (`is_settled`).

        What the user told again after a tombstone's forget, as their own statement restating
        it (``core/relearn.py``: a dated user sentence received and dated after
        it, no forget request, no memory cue, no question, whose words state the tombstone; a
        memory one of whose support groups is only such sentences, or is such sentences
        stating the memory in full while it tells part of the tombstone), is never taken
        for that tombstone: the user says it now. The assistant's text, the request and its quoted
        words, a question, anything undated or dated before the forget, and a later sentence
        about something else still are.
        """
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = list(_evidence_pages(txn, EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=request_id)))
            settled = all(is_settled(txn, part) for part in parts)
        linked = self._linked(scope, request_id, parts)
        stones = self._tombstones(scope)
        if settled or not stones:
            return _Back(), frozenset(), []
        written = self._memories(scope, after=max(
            0, min(row["ingested_commit_seq"] for row in parts) - 1))
        words, spared = self._carried_requests(
            scope, request_id, parts, stones, written, [record for record, _ in linked])
        words += self._late_words(scope, linked, parts, stones, written)
        # A masked comparison cannot distinguish one code from another.
        # Protect only this confirmation's new code, on its own fresh
        # tombstone. Exact restatements and every other forget still apply.
        if (active := origin(request_id)) is not None:
            binding, request = active
            plan = ledger_of(writer, self._clock).plan(scope.scope_id, binding)
            if plan is not None and plan.request_key is not None:
                for sequence in self._verified_sequences(plan, plugin=True):
                    for part in parts:
                        text = part["text"]
                        if (part["role"] != "user" or part["session_id"] != request.session_id
                                or not _single_code(text) or part["withheld_spans"]
                                or not any(msg.content == text for msg in request.messages)):
                            continue
                        kept = {row.memory_id for row in written
                                if row.quotes and _single_code(row.statement) == _single_code(text)
                                and all(q.evidence_id == part["object_id"] for q in row.quotes)
                                and all(code_forms(text, quote)
                                        for quote in self._quote_texts(row.quotes))}
                        spared.setdefault(sequence, set()).update(kept)
        # What the person told as new beside a request, and what every vote on that request
        # refused, is no target of the request's own tombstones. Older ones still apply.
        new = self._replacements(scope, request_id) if linked else set[str]()
        declined: set[tuple[int, str]] = set()
        for record, _ in linked:
            for stone in stones:
                if stone.created_at >= record.created_at:
                    spared.setdefault(stone.tombstone_seq, set()).update(new)
                    declined.update((stone.tombstone_seq, row) for row in record.refused)
        held = [span for span, _ in words]
        back = self._restated(stones, [
            entry for entry in self._entries(written, parts, rests=True)
            if isinstance(entry[0], _Candidate) or not any(
                span.evidence_id == entry[0][0].evidence_id
                and span.byte_start < entry[0][0].byte_end
                and entry[0][0].byte_start < span.byte_end for span in held)],
            sender, scope=scope, operation=self._check_name("add", request_id), book=book,
            known=answers(book.recorded(scope.scope_id, self._check_name("review", request_id)))
            if stones else {}, asked=_asking(parts), spared=spared, refused=refused,
            messages=parts)
        back = self._kept_new(replace(back, memories=tuple(
            (row, stone) for row, stone in back.memories
            if (stone.tombstone_seq, row.memory_id) not in declined)))
        words = [entry for entry in words if not self._told_new(entry[0])]
        back, offers = self._offered(
            scope, parts, back, written, named=[span for span, _ in words])
        return (replace(back, spans=(*words, *back.spans)),
                frozenset((str(part["session_id"]), request_id) for part in parts), offers)

    def _carried_requests(
        self, scope: ScopeV1, request_id: str, parts: Iterable[Mapping[str, object]],
        stones: Sequence[_Stone], written: Sequence[_Candidate], linked: Sequence[ForgetRequestV1],
    ) -> tuple[list[tuple[QuoteSpanV1, _Stone]], dict[int, set[str]]]:
        """The readable words an Add's tagged requests asked to forget (``forget_add:{s}``),
        of each request whose plan took something (`ForgetLedger.turn`), with the tombstone
        nearest in words, the latest first: the Add's own message keeps them no more than the
        message that told them ("忘掉河源" after "The user grew up in Heyuan." was forgotten).
        Also return the memories each confirmation reworded or kept by the settled
        replacement range. Only its own fresh tombstones spare them in the fuzzy check.
        Earlier forgets and exact restatements still apply."""
        recorded = add_parsed(self._writer, scope, self._writer.bind_content)(request_id)
        ledger = ledger_of(self._writer, self._clock)
        spared: dict[int, set[str]] = {}
        applied: dict[str, dict[int, ForgetPlanV2]] = {}
        independent: set[str] | None = None

        def carried(binding: str) -> dict[int, ForgetPlanV2]:
            if binding not in applied:
                turn = ledger.turn(scope.scope_id, ContentBindingDigest(binding))
                applied[binding] = {
                    entry.request_start: plan for entry in (() if turn is None else turn.requests)
                    if (plan := ledger.lookup_request(
                        scope.scope_id, ContentBindingDigest(entry.request_key))) is not None
                    and plan.receipt is not None and plan.receipt.taken + plan.receipt.withheld}
            return applied[binding]

        found: list[tuple[QuoteSpanV1, _Stone]] = []
        for part in parts:
            binding = cast(Mapping[str, str | None], part["source_descriptor"] or {}).get(
                "forget_turn_binding")
            ranges = recorded.get(cast(int, part["ordinal"]), ())
            if not _active_evidence(part) or binding is None or not ranges:
                continue
            base, raw = cast(int, part["byte_start"]), cast(str, part["text"]).encode("utf-8")
            held = [(cast(int, span["byte_start"]), cast(int, span["byte_end"]))
                    for span in cast(list[dict[str, object]], part["withheld_spans"])]
            for start, end, stop, quoted in ranges:
                plan = carried(binding).get(start)
                if plan is None:
                    continue
                kept = set[str]()
                if start >= base and start < end < stop <= base + len(raw):
                    request = raw[start - base:end - base].decode("utf-8")
                    kept = self._bound_replacements(
                        written, binding, end, stop, content_terms(request))
                if plan.receipt is not None and plan.receipt.statement is not None:
                    kept.update(item.memory_id for item in plan.receipt.statement.affected
                                if item.effect in ("reworded", "requoted"))
                # A clean head needs no rewrite, so the receipt need not
                # list it. Its own new quote is still independent evidence.
                # Never ask the same Add's fuzzy sweep to vote it away.
                if independent is None:
                    independent = {
                        row.memory_id for row, span, _, values in self._add_assertions(
                            scope, cast(str, part["session_id"]), request_id)
                        if all(_within(q, [span]) for q in row.quotes)
                        and not any(shows(row.statement, value)
                                    or code_forms(value, row.statement) for value in values)}
                kept.update(independent)
                asks_old = any(old_value(raw[low - base:high - base].decode("utf-8"))
                               for low, high in quoted if base <= low < high <= base + len(raw))
                if kept or asks_old:
                    for sequence in self._verified_sequences(plan):
                        safe = spared.setdefault(sequence, set())
                        safe.update(kept)
                        if asks_old:
                            for stone in stones:
                                if stone.tombstone_seq == sequence:
                                    safe.update(_changed_codes(
                                        written, part, ranges, stone.statement))
                # _late_words has the stored command ranges for a linked request.
                # Replaying the whole parse window would erase the surrounding prose
                # and issue a second receipt even when all named words already went.
                if any(record.said.evidence == (part["session_id"], request_id, part["ordinal"])
                       and (record.command_offset is None or any(
                           a < end and start < b for a, b in record.in_message(record.asked)))
                       for record in linked):
                    continue
                for first, last in quoted:
                    low, high = max(first, start, base), min(last, end, base + len(raw))
                    if low >= high or _covered(low, high, held):
                        continue
                    terms = content_terms(raw[low - base:high - base].decode("utf-8", "ignore"))
                    found.append((QuoteSpanV1(
                        evidence_id=cast(str, part["object_id"]), byte_start=low, byte_end=high),
                        max(stones, key=lambda stone: (
                            len(terms & content_terms(stone.statement)), stone.created_at))))
        return found, spared

    def _restated(
        self, stones: Sequence[_Stone], rest: Sequence[_Entry], sender: Send, *,
        scope: ScopeV1, operation: str, book: KeptBook,
        asked: Callable[[Sequence[str], _Stone], bool], picks: int | None = RELEARN_PICKS,
        spared: Mapping[int, set[str]] = MappingProxyType({}),
        messages: Sequence[Mapping[str, Any]] = (),
        by_date: bool = False, nominated: bool = False,
        by_judge: Set[str] = frozenset(), known: Mapping[str, Retold] = MappingProxyType({}),
        written: Callable[[], Sequence[_Candidate]] = tuple,
        refused: Callable[[], bool] = lambda: False,
    ) -> _Back:
        """What of ``rest`` restates one of ``stones``, as a relearn check judges it
        (`_relearned`): the memories and the sentences, each with the tombstone it restates,
        and the judge calls. Nothing is taken here.

        A memory whose statement is a tombstone's statement word for word is taken without a
        vote. Each other entry restating a tombstone's statement (`_restates`), or whose
        vector is at ``DENSE_FLOOR`` or more to the tombstone's, is judged against it, and
        taken when the votes find it states it or part of it (`retold`) and it states no
        other fact (`forget_match.exclusion`), as far as it shows what the tombstone hides
        from the readers (`carries_forgotten`) or a second vote says so (`_standing`). The
        readings are kept in ``book`` for ``operation``, which finishes the book when nothing
        will read them again. What the user told again after a tombstone's time, as
        their own statement restating it (`relearns`), is never taken for it, unless every
        part it lies in is a message asking to forget it (``asked``); nor is a memory the Add
        judge found told again after the tombstone's forget (``told_again``), whatever its
        words. With ``by_date`` nor is anything the user said later (`_said_since`): words of
        another language restate no tombstone, and their date is enough. Each entry near a
        tombstone by its words is judged against it, in picks of ``MAX_FORGET_CANDIDATES``. Of
        those near by vector alone the nearest are, of ``picks`` tombstones a pick each; without
        ``picks`` each of them is.

        A different complete field number confirmed by the original words needs no masked
        vote. Otherwise a new fact the Add judge marked is judged however far it lies and
        whenever it was said. The votes alone decide: the judge has
        told a denial, another subject and what the user tells anew from it. Where the readers
        would see no word of the tombstone, it is taken for the person to decide. Of the
        tombstones ``by_judge`` nothing else is judged.

        What an earlier check of the same entries came to is ``known`` and not asked again.
        Readings the provider ``refused`` while it answers others are given up on after
        ``UNREAD_TRIES`` tries: what the Add judge read as the fact and what tells it by its own
        words (`_shows_unread`) is taken then, for the person to decide. A sentence of
        ``replies`` echoes its tombstone, for a later teaching to lift, when it was told after
        the forget (`_replies`).

        Raises:
            QuoteMemError: ``provider_unavailable`` while readings the provider did not give
                could still decide an entry.
        """
        replies = _replies(messages)
        user = {part["object_id"] for part in messages if part["kind"] == _USER_MESSAGE}
        facts = {words: stone for stone in stones for words in stone.told}
        facts |= {stone.statement: stone for stone in stones}
        # What a request asked about, and of it what claims nothing.
        topics = {words for words, stone in facts.items()
                  if stone.topic and words == stone.statement}
        things = {words for words in topics if claims_nothing(True, words)}
        exact = {_words(words): words for words in facts}
        others = list(facts)
        stated = {stone.object_id: stone.statement for stone in stones if stone.object_id}

        def named(entry: _Candidate | tuple[QuoteSpanV1, str], words: str) -> bool:
            return isinstance(entry, _Candidate) and any(
                stated.get(key) == words for key in entry.restates)

        def anew(when: Sequence[Told | None], words: str, own: str | None) -> bool:
            # What the user says after a forget is compared with its statement alone.
            stone = facts[words]
            return relearns(when, stone.forgotten(), own) or (
                by_date or words != stone.statement) and _said_since(
                    when, stone.created_at, stone.ran)

        evidence = rest
        separate: dict[str, _OtherActions] = {}
        independent: set[str] = set()

        def sources(row: _Candidate) -> Iterator[str]:
            if not row.other_only:
                return
            for part, sentence, *_ in evidence:
                if not isinstance(part, _Candidate) and any(
                        _within(q, (part[0],)) for q in row.quotes):
                    yield sentence

        def actors(stone: _Stone) -> _OtherActions:
            if stone.statement not in separate:
                separate[stone.statement] = _other_actions(
                    stone, evidence, user, written, independent)
            return separate[stone.statement]

        found: dict[str, tuple[_Candidate, _Stone]] = {}
        for entry, _, _, _, when in rest:
            if isinstance(entry, _Candidate) and (
                    words := exact.get(_words(entry.statement))) is not None and (
                    named(entry, words) or facts[words].object_id not in by_judge) and (
                    not (anew(when, words, entry.statement)
                         or facts[words].object_id in entry.told_again)
                    or asked([span.evidence_id for span in entry.quotes], facts[words])):
                found[entry.memory_id] = actors(facts[words]).cited(entry), facts[words]
        rest = [item for item in rest
                if not (isinstance(item[0], _Candidate) and item[0].memory_id in found)]
        originals = {(part[0].evidence_id, part[0].byte_start): (part[0], text)
                     for part, text, *_ in rest if not isinstance(part, _Candidate)
                     and part[0].evidence_id in user and part[1] == text
                     } if any(stone.number for stone in stones) else {}
        scored: dict[str, list[tuple[float, int]]] = {}
        for words, stone in facts.items():
            vector = stone.unit if words == stone.statement else None
            forms = None
            pending = bool(stone.scope_id and stone.object_id)
            kept = spared.get(stone.tombstone_seq, set[str]())
            quotes: set[tuple[str, int, int]] = {
                _key(span) for row, *_ in rest if isinstance(row, _Candidate)
                and row.memory_id in kept for span in row.quotes} if kept else set()
            for position, (entry, text, unit, space, when) in enumerate(rest):
                if isinstance(entry, _Candidate):
                    if entry.memory_id in kept:
                        continue
                elif quotes:
                    # The quote may omit final punctuation. Every word of the
                    # sentence must still lie inside the spared replacement.
                    span = entry[0]
                    end = span.byte_start + len(_CLAUSE_END.sub("", text).encode("utf-8"))
                    if any(key == span.evidence_id and start <= span.byte_start < end <= stop
                           for key, start, stop in quotes):
                        continue
                # A different command is not a retelling. It gets its
                # own decision even if a prior tombstone scored it highly.
                if (not isinstance(entry, _Candidate) and entry[0].evidence_id not in replies
                        and requested(text, complete=True)
                        and not asked([entry[0].evidence_id], stone)):
                    continue
                # A memory the user's later words state in full is relearned for the part
                # of the tombstone it tells; a sentence only when its words restate it.
                judged = named(entry, words)
                if not judged and (stone.object_id in by_judge or (
                        anew(when, words, text if isinstance(entry, _Candidate) else None)
                        or isinstance(entry, _Candidate)
                        and stone.object_id in entry.told_again) and not asked(
                        [span.evidence_id for span in entry.quotes]
                        if isinstance(entry, _Candidate) else [entry[0].evidence_id], stone)):
                    continue
                # A reply with the one word of a request tells nothing of the person. What the
                # person says after the forget of the same kind of thing, place or price is new,
                # unless it says the whole name.
                since = _said_since(when, stone.created_at, stone.ran)
                reply = not isinstance(entry, _Candidate) and entry[0].evidence_id in replies
                single = words in topics and len(fact_terms(words)) < CHAT_SCAN_SHARED
                # Where the words of a request went out of a sentence, its rest is asked about
                # for its own words.
                score = _LEXICAL if nominated or judged or near_in_words(
                    words, _read_as(rest[position]) if words in things else text, stone.facts,
                    value=not since, thing=words in things, alone=not (
                        reply and words in topics or since and not single)) else (
                    cosine(vector, unit) if vector is not None and unit is not None
                    and space == stone.space else -1.0)
                if score < calibration(stone.space).cross(DENSE_FLOOR):
                    continue
                if (words == stone.statement and stone.number
                        and _another_number(stone.number, rest[position], originals)):
                    continue
                # Read once, only when a candidate still needs a decision.
                if pending:
                    forms = stored_forms(self._writer, stone.scope_id, stone.object_id)
                    pending = False
                if judged or states_target(forms, text, words) is not False:
                    scored.setdefault(words, []).append((score, position))
        by_vector = {words: sorted(((-score, position) for score, position in rows
                                    if score != _LEXICAL)) for words, rows in scored.items()}
        asks = sorted((rows[0][0], words) for words, rows in by_vector.items() if rows)
        among = {words for _, words in asks[:picks]}
        jobs: list[tuple[str, list[int]]] = []
        for words, rows in scored.items():
            order = [position for score, position in rows if score == _LEXICAL]
            if words in among:
                order += [position for _, position in by_vector[words][
                    :None if picks is None else MAX_FORGET_CANDIDATES]]
            jobs += [(words, order[start:start + MAX_FORGET_CANDIDATES])
                     for start in range(0, len(order), MAX_FORGET_CANDIDATES)]
        # Of a thing whose every word is hidden from the readers, none could say what tells it.
        unseen = [(words, positions) for words, positions in jobs if words in topics
                  and not told_in_both(words, [_read_as(rest[position]) for position in positions],
                                       others, thing=True)]
        for words, positions in unseen:
            found |= {entry.memory_id: (entry, facts[words]) for position in positions
                      if isinstance(entry := rest[position][0], _Candidate) and named(entry, words)}
        jobs = [job for job in jobs if job not in unseen]
        if not jobs:
            return _Back(tuple(found.values()))

        def excluded(words: str, position: int) -> bool:
            # A denial still tells what a request only named.
            why = exclusion(words, rest[position][1])
            return why == "other_subject" or why is not None and words not in topics

        # A mixed page determines which words of the target the readers see.
        jobs = [(words, positions) for words, positions in jobs if words in things or any(
            named(rest[pos][0], words) or not excluded(words, pos) for pos in positions)]

        # The judge reads the tombstone with its value hidden and decides only whether a
        # text states its fact; whether the text carries the forgotten value is read here
        # (`carries_forgotten`): nothing forgotten is sent after the forget answered.
        ids = [[self._text_id(rest[position], facts[words], words) for position in positions]
               for words, positions in jobs]
        # An answer about a whole sentence says nothing of the rest of it.
        rests = {name for (words, positions), names in zip(jobs, ids, strict=True)
                 for position, name in zip(positions, names, strict=True)
                 if words in things and _is_cut(rest[position])}
        known = {name: vote for name, vote in known.items() if name not in rests}
        texts = [{name: _read_as(rest[position])
                  for name, position in zip(names, positions, strict=True) if name not in known}
                 for (_, positions), names in zip(jobs, ids, strict=True)]

        ask = partial(self._decided, sender=sender, scope=scope, book=book, operation=operation,
                      refused=refused)
        targets = [masked_forgotten(words, [*page.values()], others, thing=words in topics)
                   for (words, _), page in zip(jobs, texts, strict=True)]
        readings = ask([Page(target, page, thing=words in things and target == words)
                        for (words, _), page, target in zip(jobs, texts, targets, strict=True)])
        yes: list[_Yes] = []
        # A part's vector belongs to all its sentences together. Never
        # attribute the vector of a mixed reply to just one of its facts.
        counts = Counter(item[0].evidence_id for item, *_ in rest
                         if not isinstance(item, _Candidate) and item[0].evidence_id in replies)
        for (words, positions), names, page in zip(jobs, ids, readings.pages, strict=True):
            stone, thing = facts[words], words in things
            shown = [rest[position][1] for position in positions]
            votes = [known.get(name) or page[name] for name in names]
            read = [_read_as(rest[position]) for position in positions]
            whole = masked_forgotten(words, read, others, thing=words in topics) == words
            selected = {i for i, vote in enumerate(votes)
                        if vote.answer in ("yes", "unavailable")}
            # Where a text says every word of the fact that the readers saw, their "no" rests on
            # the hidden words alone and decides nothing.
            seen = clause_words(told_in_both(words, read, others, thing=words in topics))
            blind = set[int]() if thing or whole or not seen else {
                i for i, position in enumerate(positions)
                if i not in selected and not _is_cut(rest[position])
                and seen <= clause_words(rest[position][1])}
            if counts and not by_date and stone.object_id and not whole and not thing:
                for i, position in enumerate(positions):
                    item, text, unit, space, _ = rest[position]
                    if (i not in selected and not isinstance(item, _Candidate)
                            and counts[item[0].evidence_id] == 1 and _close(stone, unit, space)
                            and _masked_echo(words, text)):
                        selected.add(i)
            for i, vote in enumerate(votes):
                if i not in selected | blind:
                    continue
                entry, text, unit, space, _ = rest[positions[i]]
                unread = vote.answer == "unavailable"
                agreed = i in selected and named(entry, words)
                if thing:
                    if not unread or agreed or _shows_unread(
                            words, read[i], stone.facts, thing=True):
                        yes.append(_Yes(positions[i], words, stone, vote, names[i], stands=True))
                    continue
                if not agreed and excluded(words, positions[i]):
                    continue
                close = _close(stone, unit, space)
                reply = not isinstance(entry, _Candidate) and entry[0].evidence_id in replies
                # Only an answered vote can use values from elsewhere on its page.
                cut = _is_cut(rest[positions[i]])
                stands = agreed or i in selected and (
                    reply and close
                    or unread and not cut and _shows_unread(
                        words, text, stone.facts, thing=words in topics)
                    or carries_forgotten(
                        self._to_tell(words, stone, entry, cut=cut),
                        [text] if cut or unread else shown, text, close=close,
                        near=self._near(stone), cut=cut))
                if stands or not unread:
                    yes.append(_Yes(positions[i], words, stone, vote, names[i], stands))
        yes, calls = _standing(yes, rest, others, known, ask)
        # A proposed repeat cannot corroborate its own subject by changing the wording.
        if yes:
            repeated = {one.position for one in yes}
            independent = {row.memory_id for i, (row, *_) in enumerate(rest)
                           if i not in repeated and isinstance(row, _Candidate)}
            separate.clear()
        spans: dict[tuple[str, int, int], tuple[QuoteSpanV1, _Stone]] = {}
        echoes: list[ReplyEchoV1] = []
        closed: set[tuple[str, int, int]] = set()
        for one in yes:
            entry, text, unit, space, _ = rest[one.position]
            words, stone, vote = one.words, one.stone, one.vote
            actor = actors(stone)
            if isinstance(entry, _Candidate):
                cited = actor.cited(entry)
                if (cited.quotes or not entry.quotes
                        or not another_actor(actor.verb, text, confirmed=sources(entry))):
                    found.setdefault(entry.memory_id, (cited, stone))
                continue
            if _within(entry[0], actor.apart):
                continue
            voted = vote.answer in ("yes", "unavailable")
            close = _close(stone, unit, space)
            told_at = replies.get(entry[0].evidence_id)
            # Issue a nomination for the repeated assertion itself.
            # Other clauses in this sentence do not belong on the
            # receipt when the repeat has its own exact location.
            parts = (echo_sources(words, text, entry[0])
                     if voted and len(clause_pieces(text)) > 1 else ())
            if told_at is not None and close and vote.whole:
                if not parts:
                    parts = _addressed_reply(words, text, entry[0])
                elif len(parts) == 1 and not by_date and stone.object_id:
                    parts = (self._repeated_phrase(
                        scope, stone, text, entry[0], parts[0]),)
            if told_at is not None and close and not parts:
                parts = _reply_preface(words, text, entry[0], anchored=voted)
            for part in parts or (entry[0],):
                spans.setdefault(_key(part), (part, stone))
                if not stone.object_id or told_at is None:
                    continue
                # What was told before a forget stays closed when the fact is told anew.
                if told_at > max(stone.created_at, stone.ran or 0):
                    echoes.append(ReplyEchoV1(span=part, tombstone=stone.object_id))
                else:
                    closed.add(_key(part))
        return _Back(tuple(found.values()), tuple(spans[key] for key in sorted(spans)),
                     tuple(echo for echo in echoes if _key(echo.span) not in closed),
                     readings.calls + calls, {
                         entry.memory_id: facts[words] for words, rows in scored.items()
                         for _, position in rows
                         if isinstance(entry := rest[position][0], _Candidate)})

    def _to_tell(self, words: str, stone: _Stone, entry: _Candidate | tuple[QuoteSpanV1, str], *,
                 cut: bool) -> str:
        """What of a tombstone's ``words`` a text must show to tell them again. Where a sentence
        said a request's whole answer, the rest of it (``cut``) tells only what repeats the answer
        once more."""
        answer = words.partition(" — ")[2]
        if not cut or not answer or isinstance(entry, _Candidate):
            return words
        said, = withheld_texts(self._writer, [entry[0]])
        return answer if shows_value(answer, said) else words

    def _decided(
        self, pages: Sequence[Page], sender: Send, *, scope: ScopeV1, book: KeptBook,
        operation: str, refused: Callable[[], bool],
    ) -> Readings:
        """The answers to ``pages`` once nothing missing can change them, or once the provider
        ``refused`` them ``UNREAD_TRIES`` times while it answered others.

        Raises:
            QuoteMemError: ``provider_unavailable`` while readings that could decide are missing.
        """
        readings = retold(
            pages, send=self._retold_sender(sender), bind=self._writer.bind_content,
            book=book, scope_id=scope.scope_id, operation=operation,
            store_version=commit_seq(self._writer))
        if readings.waiting and (not refused() or min([
                book.unanswered(scope.scope_id, page) for page in readings.waiting
                ]) < UNREAD_TRIES):
            raise QuoteMemError("provider_unavailable",
                                "A check for forgotten facts has too few readings")
        return readings

    def _retold_sender(self, sender: Send) -> RetoldSend:
        """One reading of `retold` over the pick's own transport: its prompt, timeout and
        hedge."""
        model = self._judge_binding().requested_model

        def send(request: SendRequest) -> SendReply | None:
            stage = "tells" if request.schema_id == FORGET_PICK_TELLS_SCHEMA_ID else "classify"
            reply = sender(stage, request.user)
            return None if reply is None else SendReply(reply, model)

        return send

    def _readings(self) -> KeptBook:
        """Where the readings of one check are kept while it runs."""
        return KeptBook(_ReadingStore(self._writer, self._clock))

    def _text_id(self, entry: _Entry, stone: _Stone, words: str) -> str:
        """The name a reading gives an entry judged against the ``words`` of a tombstone. A fact
        is named by its first message and what it states, the same before it is stored and
        after."""
        item, bind = entry[0], self._writer.bind_content
        fact = stone.object_id if stone.object_id and words == stone.statement else (
            f"{stone.object_id}:{bind('relearn-told', words)}")
        if not isinstance(item, _Candidate):
            return ":".join(map(str, (*_key(item[0]), fact)))
        if not item.quotes:
            return f"{item.memory_id}:{fact}"
        return ":".join((min(quote.evidence_id for quote in item.quotes),
                         bind("relearn-fact", item.statement), fact))

    def _check_name(self, *parts: str) -> str:
        """The name one check's readings are recorded under."""
        return self._writer.bind_content("decide-operation", ["relearn", *parts])

    def _repeated_phrase(self, scope: ScopeV1, stone: _Stone, text: str, span: QuoteSpanV1,
                         matched: QuoteSpanV1) -> QuoteSpanV1:
        """A translated reply may align only the name. Recover an adjacent predicate
        only if the same phrase, name included, was already withheld in this request."""
        pieces = clause_pieces(text)
        if (len(pieces) != 2 or stone.scope_id != scope.scope_id
                or len(text.encode()) != span.byte_end - span.byte_start):
            return matched
        (a, b), (low, high) = pieces
        raw = text.encode()
        start = matched.byte_start - span.byte_start
        if (matched.byte_end != span.byte_start + high or start <= low
                or len(clause_words(raw[a:b].decode())) != 1):
            return matched
        before, anchor = raw[low:start].decode(), raw[start:high].decode()
        if not anchor or not all(own_token(c) for c in before + anchor):
            return matched
        prior: list[ForgetRequestV1] = []
        with self._writer.write_scope():
            row = self._writer.get_row("tombstone", stone.object_id)
            if row is None or row["scope_id"] != scope.scope_id:
                return matched
            for record in requests_of(self._writer, scope):
                change = record.changed
                if (record.origin == PERSON and change is not None
                        and row["forget_run_id"] in record.runs
                        and all(s in change.withheld for s in own_words(self._writer, record))):
                    prior.append(record)
        for old in self._taken_words(stone, prior):
            if old.count(anchor) != 1:
                continue
            prefix = old.partition(anchor)[0]
            n = 0
            while n < min(len(prefix), len(before)) and prefix[-1 - n] == before[-1 - n]:
                n += 1
            if n and len(clause_words(before[-n:])) >= 2:
                return matched.model_copy(update={
                    "byte_start": matched.byte_start - len(before[-n:].encode())})
        return matched

    # What follows a carry-out (``service.forget_after``) -----------------------------------
    def after_steps(self) -> After:
        """Every step that follows a forget, in order. A lane adds its own here."""
        return After({
            "answer_is_no_statement": self._answer_is_no_statement,
            "told_since": self._told_since,
            "summaries": self._summaries_told,
            "messages": self._read_messages,
            "last_look": lambda act: last_look(cast("StatementForget", self), act),
        })

    def look_before(self, act: CarriedOut) -> SeenBefore:
        """What the steps need from the store as it is before the write."""
        return look_before(cast("StatementForget", self), act)

    def _summaries_told(self, act: CarriedOut) -> Found:
        """Withdraw each overview of a session that tells what was carried out.

        An overview quotes a whole session, so no forget takes it: its quotes would go too.
        One the judge finds to tell a statement that went, whole or in part, is given out by no
        read any more (``forget_withdrawn:{s}``)."""
        gone = [unit.now for unit in act.record.units
                if unit.n in act.taken and unit.now is not None and unit.after is None]
        if not gone or not (summaries := self._summaries(act.scope)):
            return Found()
        told, _ = self._restating(gone, summaries, self._pick_sender())
        if told:
            revisions = {row.memory_id: row.revision_id for row in summaries}
            with self._writer.write_scope():
                current = {row.memory_id for row in self._summaries(act.scope)
                           if row.memory_id in told and revisions.get(row.memory_id)
                           == row.revision_id}
                if current and self._withdraw(act.scope, current) != len(current):
                    return Found(stop=UNFINISHED)
        return Found()

    def handled_here(self, scope: ScopeV1, session: str, record: ForgetRequestV1,
                     result: Outcome) -> None:
        """Note each request a chat carried out, under its words: the same request a plugin or
        a page brings in this session is then the same forget, and takes nothing more."""
        if record.said.route != "chat" or record.admin_kind is not None:
            return
        keys = dict.fromkeys(self._handled_key(scope, session, words)
                             for words in asked_words(record))
        for key in keys:
            self._record_handled(
                scope, key,
                chat_seq=self._commit_seq(), in_chat="forgotten", forgotten=result.removed,
                withheld=result.withheld)

    def _read_messages(self, act: CarriedOut) -> Found:
        """Every message is read again (``service.forget_messages``): one that still tells what
        was taken is named. An administrator's act is checked by its own route. After an answer
        that is all the request took, not only what the answer picked: what an earlier step
        named and nobody took since is named again."""
        record = act.record
        taken = act.taken | frozenset(record.taken)
        wish, rows = taken_facts(record.units, taken)
        if record.admin_kind is not None or not rows:
            return Found()
        quoted: dict[str, list[tuple[QuoteSpanV1, str]]] = {}
        for memory in self._all_memories(act.scope, past=True):
            for quote in memory.quotes:
                quoted.setdefault(quote.evidence_id, []).append((quote, memory.statement))
        asking, writer = record.said.evidence, self._writer
        with writer.write_scope():
            txn = TxnRows(writer, act.scope.scope_kind, act.scope.scope_id, 0, self._clock(), "")
            parts = list(_evidence_pages(txn, EvidenceRows(
                scope_kind=act.scope.scope_kind, scope_id=act.scope.scope_id)))
        # Imported here: the confirmation's module imports this one.
        from quotemem.service.forget_confirm import _request_cuts

        parsed = add_parsed(writer, act.scope, writer.bind_content)

        def requests(part: Mapping[str, object]) -> Sequence[tuple[int, int]]:
            return _request_cuts(part, parsed(str(part["request_id"])).get(
                cast(int, part["ordinal"])))

        return Found(left=messages_still_telling(
            parts, wish, rows, phrases=[*map(asked_fact, asked_phrases(record, taken)), *(
                act.before.quotes if isinstance(act.before, SeenBefore) else ())],
            session_id=None if asking is None else act.session_id,
            own_request=None if asking is None else asking[1], quoted=quoted,
            values=taken_values(record, taken), short=short_mentions(record.units, taken),
            removed=source_values(record.units, taken),
            requests=requests))

    def _answer_is_no_statement(self, act: CarriedOut) -> Found:
        """A message that picked what to forget in its own words ("the locker one") supports no
        memory when a later Add reads it as context. A number is marked before its Add is
        extracted (``ForgetChoices.note_answer``, ``read``)."""
        answer = act.record.answer
        if answer is not None and answer.evidence is not None:
            session, add, ordinal = answer.evidence
            store = WriterStore(self._writer, self._clock)
            store.mark_answer(act.scope.scope_id, AddReadSource(
                None, session, add, ordinal, lambda: None).record(store.bind_content))
        return Found()

    def _told_since(self, act: CarriedOut) -> Found:
        """What other Adds stored after the request was read and before it was carried out:
        while its votes ran, or between its question and the answer.

        Their own checks ran before this forget's tombstones existed. Their memories and
        sentences are judged against those now, as each Add's own check judges them
        (`_restated`), and what tells the fact again goes by acts bound to those Adds. A
        memory the request's votes were about is not judged again. One the store may not take
        (an older memory such an Add changed) is named.

        A request reaches what was told before it. What the person tells after asking, with its
        date, stays, also when their answer comes later or it shares the date of the message that
        asked: it is judged only to be named, so the reply does not say forgotten over it.

        An administrator's act names memories, not a fact; its routes check their own.
        """
        record, seq = act.record, act.record.said.received_seq
        if record.admin_kind is not None or not seq:
            return Found()
        stones = self._stones_of(act)
        if not stones:
            return Found()
        # The person can tell the fact again while the votes run: what counts is when they
        # asked, not when the forget ran.
        asked = record.created_at if record.said.told_at is None else record.said.told_at
        received, asking = self._asked_at(act.scope, record), record.said.evidence
        ran = {stone.object_id: stone.created_at for stone in stones}
        stones = [replace(stone, created_at=min(stone.created_at, asked), ran=received)
                  for stone in stones]
        memories, parts = self._stored_since(
            act.scope, _Since(seq), own_request=None if asking is None else asking[1],
            skip={unit.item.memory_id: unit.item.revision_id for unit in record.units
                  if unit.item is not None})
        entries = self._entries(memories, parts)
        if not entries:
            return Found()
        sender, asking_of = self._pick_sender(), _asking(parts)
        operation, book = self._check_name("since", record.id), self._readings()
        try:
            # A reply arriving while ballots run is still a reply. Keep its role
            # for locating the voted clause, without promoting an unvoted echo.
            back = self._kept_new(self._restated(
                stones, entries, sender, scope=act.scope, operation=operation, book=book,
                asked=asking_of, picks=None, by_date=True,
                messages=parts))
            gone = {row.memory_id for row, _ in back.memories}
            # Its Add may have marked such a memory as told again already: that keeps it, and
            # says nothing about naming it.
            since = [(replace(entry[0], told_again=frozenset()), *entry[1:])
                     if isinstance(entry[0], _Candidate) else entry for entry in entries
                     if _said_since(entry[4], asked, received) and not (
                         isinstance(entry[0], _Candidate) and entry[0].memory_id in gone)]
            told = self._restated(
                [replace(stone, created_at=sys.maxsize) for stone in stones], since, sender,
                scope=act.scope, operation=operation, book=book, asked=asking_of,
                picks=None) if since else _Back()
        finally:
            # This check follows a carry-out once and is never run again, also when the
            # provider did not answer.
            book.finish(act.scope.scope_id)
        back, offers = self._offered(act.scope, parts, back, memories)
        with reviewing(offers):
            done = enforce(
                self._acts, act.scope, lambda: act.grant, session_id=act.session_id,
                found=[replace(entry, at=ran[entry.tombstone_id])
                       for entry in back.by_stone(stones)], calls=back.calls,
                adds={(str(part["session_id"]), str(part["request_id"])) for part in parts})
        stays = [*(row for row, _ in back.memories if row.memory_id in done.left),
                 *(row for row, _ in told.memories)]
        shows = [*done.open, *(span for span, _ in told.spans)]
        named = {span.evidence_id for row in stays for span in row.quotes}
        return Found(done.memory_ids, done.withheld, (
            *(memory_left(row.memory_id, row.revision_id, row.statement) for row in stays),
            *(message_left(span.evidence_id, text, span) for span, text in zip(
                shows, self._quote_texts(shows), strict=True)
              if text and span.evidence_id not in named)))

    def before_newer(self, scope: ScopeV1, record: ForgetRequestV1) -> int | None:
        """Bound an undated chat plan when a later dated telling can already be a candidate.

        The check after the write cannot protect a memory the planner itself picked.
        With no later telling the ordinary check still has to cover concurrent writes.
        """
        query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                             after_ingested_commit_seq=record.said.received_seq)
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for part in txn.pages(query):
                date = part["source_observed_at"]
                if part["role"] != MESSAGE_ROLE_USER or date is None:
                    continue
                bound = witnessed(part)
                ran = self._asked_at(scope, record) if date == record.created_at or bound else None
                if later(part["ingested_at"], date, record.created_at, ran, after_write_ms=bound):
                    return record.created_at
        return None

    def _asked_at(self, scope: ScopeV1, record: ForgetRequestV1) -> int:
        """When the server received the message that asked."""
        if record.said.evidence is None:
            return record.created_at
        session, add, _ = record.said.evidence
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            return min((part["ingested_at"] for part in txn.pages(EvidenceRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, request_id=add))
                if part["session_id"] == session), default=record.created_at)

    def _stones_of(self, act: CarriedOut) -> list[_Stone]:
        """The tombstones a carry-out enforces: those its Runs wrote, and one it found already
        standing for the same fact, by its receipt."""
        writer, runs = self._writer, set(act.record.runs)
        with writer.write_scope():
            receipts = [writer.read_logical(receipt, "receipt") for receipt in act.receipts]
            known = {receipt.tombstone_seq for receipt in receipts
                     if isinstance(receipt, ForgetReceiptV3)}
            return [stone for stone in self._tombstones(act.scope)
                    if stone.tombstone_seq in known or (
                        (row := writer.get_row("tombstone", stone.object_id)) is not None
                        and row["forget_run_id"] in runs)]

    def _stored_since(
        self, scope: ScopeV1, since: _Since, *, skip: Mapping[str, str] = MappingProxyType({}),
        own_request: str | None = None,
    ) -> tuple[list[_Candidate], list[dict[str, Any]]]:
        """What was stored in the scope after a forget read it (``since``), which no Add's own
        relearn check judged against that forget's tombstones: the current memories a
        transaction after its commit changed (with no commit read, those whose head was
        recorded since its time or written by a Run admitted since its ``erase_epoch``), and
        the active Evidence parts ingested after its commit, with the parts of the requests
        those memories quote. A memory whose head a forget wrote (a requote, a rewording) is
        none, nor one still at the revision the forget read (``skip``), nor one every quote
        of which lies in the Add ``own_request`` (the in-chat forget's own, which its
        first check judges); nor is a part of that Add."""
        if self.source_before is not None:
            return [], []
        writer = self._writer
        rows = self._memories(scope, after=since.seq)
        memories: list[_Candidate] = []
        requests: set[tuple[str, str]] = set()
        runs: dict[str, dict[str, Any] | None] = {}

        def run_of(run_id: str) -> dict[str, Any] | None:
            if run_id not in runs:
                runs[run_id] = writer.get_row("run", run_id)
            return runs[run_id]

        with writer.write_scope():
            for row in rows:
                if skip.get(row.memory_id) == row.revision_id:
                    continue
                head = writer.get_row("revision", row.revision_id)
                if head is None:
                    continue
                run = run_of(head["origin_run_id"])
                if run is not None and run["run_kind"] == "forget":
                    continue
                if since.seq is None and not (
                        head["recorded_at"] >= since.at or run is None or (
                            (admitted := run.get("admitted_erase_epoch")) is not None
                            and admitted > since.epoch)):
                    continue
                sources = {(cast(str, part["session_id"]), cast(str, part["request_id"]))
                           for span in row.quotes
                           if (part := original_evidence(writer, span.evidence_id)) is not None}
                if own_request is not None and sources and all(
                        request == own_request for _, request in sources):
                    continue
                memories.append(row)
                requests |= sources
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            # A newly stored memory can quote an older request. Only push the
            # commit bound down to storage when there are no such requests.
            parts = list(original_rows(writer, (
                part for part in txn.pages(EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    after_ingested_commit_seq=None if requests else since.seq))
                if _active_evidence(part) and part["request_id"] != own_request and (
                    (since.seq is not None and part["ingested_commit_seq"] > since.seq)
                    or (part["session_id"], part["request_id"]) in requests))))
        return memories, parts

    def _swept(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        since: _Since, stones: Sequence[_Stone], asked_at: int,
        skip: Mapping[str, str] = MappingProxyType({}), own_request: str | None = None,
        by_id_from: int | None = None, request: str | None = None,
        handled: str | None = None,
    ) -> tuple[Enforced, list[_Entry]]:
        """Check what was stored after a forget read the scope (`_stored_since`) against the
        tombstones it enforces (``stones``, each at that forget's time at the earliest), as
        an Add's own relearn check judges its memories and sentences (`_restated`, every
        scored entry, each once per tombstone), and take what restates one as that check
        does: one act per tombstone, bound to the Adds read here, with the list the store
        consents to (`forget_enforce.enforce`). Returns what those acts did and what was
        judged. The person confirmed what was there at ``asked_at``, when they were shown it:
        what they told after that and restates it stays, and is named as left. A message
        without a date was told when it was received.

        For a selection by ID, ``by_id_from`` is the run's start, so a
        protected late citation stays visible under that run's shadow. What restates words
        that kept no tombstone goes for the person's ``request``, or under the earliest of
        ``stones``; with neither it is named as left.

        Raises:
            QuoteMemError: ``provider_unavailable`` when readings are missing (`_restated`);
                the forget's own errors. Running it again judges the same entries.
        """
        if not stones:
            return Enforced(), []
        memories, parts = self._stored_since(scope, since, skip=skip, own_request=own_request)
        entries = self._entries(memories, parts, arrived=True)
        if not entries:
            return Enforced(), entries
        book = self._readings()
        back = self._kept_new(self._restated(
            stones, entries, self._pick_sender(), asked=_asking(parts), picks=None,
            by_date=True, scope=scope, book=book, operation=self._check_name(
                "sweep", request or session_id, *(stone.object_id for stone in stones))))
        found = {row.memory_id for row, _ in back.memories}
        spans = [span for span, _ in back.spans]
        if by_id_from is not None and (found or spans):
            # An Add can arrive after the preview. The judge saw a batch of
            # statements, so check each proposed removal on its own citations.
            heads = self._heads(scope, list(found))
            spared = {key for key, head in heads.items() if not any(
                id_quote(stone, head, text) for text in self._quote_texts(head.quote_spans)
                for stone in stones)}
            if spared:
                # Newly stored memories were absent from the preview's kept
                # list. Preserve their own citations under this forget's shadow.
                self._record_kept(
                    scope, by_id_from, memories=spared,
                    judged=[_Judged(quote, text, UNRELATED, False) for key in spared
                            for quote in heads[key].quote_spans
                            for text in self._quote_texts([quote])])
                found -= spared
            cuts = self._id_restatements(scope, stones, found, spans, ())
            if spared or list(cuts.spans) != spans:
                # Leave vetoed picks for the independent receipt check.
                entries = [item for item in entries if (
                    item[0].memory_id not in spared if isinstance(item[0], _Candidate)
                    else item[0][0] not in spans or item[0][0] in cuts.spans)]
                spans = list(cuts.spans)
        back = replace(
            back, memories=tuple(item for item in back.memories if item[0].memory_id in found),
            spans=tuple((span, stone) for original, stone in back.spans
                        for span in spans if _within(span, (original,))))
        # The same time boundary as _told_since. Keep the judge's picks for the
        # receipt, but never enforce them against the person's newer telling.
        def requested_here(clause: str) -> bool:
            return (handled is not None
                    and self._handled_key(scope, session_id, clause) == handled)

        separate = _later_clauses(
            parts, asked_at, [stone.statement for stone in stones], requested_here,
            {_key(quote) for item, *_ in entries if isinstance(item, _Candidate)
             and asserts(item.statement) for quote in item.quotes})
        # A later Add need not have extracted a head. The exact statement still
        # visible in the user's message belongs on the receipt, never in a new cut.
        spans.extend(item[0] for item, *_ in entries if not isinstance(item, _Candidate)
                     and separate([item[0]], True) and item[0] not in spans)
        newer = [item for item, *_, when in entries if _said_since(when, asked_at, asked_at)
                 or separate(item.quotes if isinstance(item, _Candidate) else [item[0]], False)]
        fresh = {item.memory_id for item in newer if isinstance(item, _Candidate)}
        # A repeated assertion can have been narrowed to one clause
        # since the time check. Protect its original sentence bounds.
        said: dict[str, list[QuoteSpanV1]] = {}
        for item in newer:
            for quoted in item.quotes if isinstance(item, _Candidate) else [item[0]]:
                said.setdefault(quoted.evidence_id, []).append(quoted)
        asking = _request_cover(parts)
        back = replace(
            back, memories=tuple((row, stone) for row, stone in back.memories
                                 if row.memory_id not in fresh or asking(row.quotes, stone)),
            spans=tuple((span, stone) for span, stone in back.spans
                        if not _overlaps(span, said.get(span.evidence_id, ()))
                        or asking([span], stone)))
        adds = {(str(part["session_id"]), str(part["request_id"])) for part in parts}
        back, offers = self._offered(scope, parts, back, memories)
        with reviewing(offers):
            acts = back.by_stone(stones, request)
            done = enforce(self._acts, scope, authorize, session_id=session_id, adds=adds,
                           found=acts, calls=back.calls)
        book.finish(scope.scope_id)
        placed = [span for entry in acts for span in entry.spans]
        return replace(
            done, left=(*done.left, *sorted(found - {
                key for entry in acts for key in entry.memory_ids})),
            open=(*done.open, *(span for span in spans if not _overlaps(span, placed)))), entries


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    _CLAUSE_END,
    _PARTS,
    _USER_MESSAGE,
    CHAT_FORGET_REASONING_EFFORT,
    CHAT_SCAN_CHUNKS,
    CHAT_SCAN_SHARED,
    _active_evidence,
    _asks_complete,
    _Candidate,
    _close,
    _covered,
    _Entry,
    _evidence_pages,
    _Judged,
    _key,
    _overlaps,
    _Part,
    _Phrase,
    _reply_evidence,
    _restates,
    _rounds,
    _selection,
    _Since,
    _single_code,
    _Stone,
    _within,
    _words,
    id_quote,
)

if TYPE_CHECKING:
    from quotemem.service.forget_statement import StatementForget

NAMED_SHARE = 1e-6
"""The rank of a sentence judged only because it names a name of a probe (its shadow name):
after every sentence sharing terms, before the cap of ``CHAT_SCAN_CHUNKS`` picks."""
_LEXICAL = 2.0
"""The rank of a lexical restatement among cosines (`_relearned`)."""


def _clauses(span: QuoteSpanV1, text: str) -> list[QuoteSpanV1]:
    """The clauses of ``text``, which lies at ``span``."""
    return [span.model_copy(update={"byte_start": span.byte_start + low,
                                    "byte_end": span.byte_start + high})
            for low, high in clause_pieces(text)]


def near_in_words(words: str, text: str, facts: Iterable[frozenset[str]] = (), *,
                  value: bool = True, alone: bool = True, thing: bool = False) -> bool:
    """Whether a text is put to the vote on forgotten ``words`` because of its own words, or on
    one of the other ``facts`` of their tombstone. A fact told again can share its ``value``
    alone, whatever the script around it, and a request can name its thing in one word. Of
    longer words that only name a ``thing``, the one that says what it is counts (`_kind`).
    Where such a word says nothing ``alone``, only a text that restates the words counts."""
    if _restates(text, [content_terms(words), *facts]):
        return True
    if not alone:
        return False
    if value and shows_value(words, text) or repeats(words, text):
        return True
    shown = shown_terms(text)
    if "-" in text:
        shown |= shown_terms(text.replace("-", ""))
    return any(terms <= shown for terms in _named_things(words)) or thing and bool(
        kind := _kind(words)) and kind <= shown


def _shows_unread(words: str, text: str, facts: Sequence[frozenset[str]], *, thing: bool) -> bool:
    """Whether a text whose readings the provider refused is left to the person by its own
    words: it says half of the forgotten ``words``, or shows the value they state, which words
    that only name a ``thing`` do not. One word or a price in common does not say so much ("The
    lamp cost me 35 pounds." beside "The user bought a kettle for 35 pounds on Tuesday.")."""
    told = fact_terms(words)
    shared = told & fact_terms(text)
    return _restates(text, facts) or not thing and shows_value(words, text) or bool(shared) and (
        shared == told
        or len(shared) >= CHAT_SCAN_SHARED and 2 * _weight(shared) >= _weight(told))


def repeats(words: str, text: str) -> bool:
    """Whether a text and forgotten ``words`` share two terms or more, and these are half of what
    the shorter of the two says: a repeat can leave out who did what ("The piano was 1200
    euros.")."""
    told, said = fact_terms(words), fact_terms(text)
    shared = told & said
    return len(shared) >= CHAT_SCAN_SHARED and 2 * _weight(shared) >= min(
        _weight(told), _weight(said))


def _weight(terms: Set[str]) -> int:
    """How much terms say. The pairs of a Han, Kana or Hangul run overlap, so there every
    character counts once, and a word of another script counts as two of them."""
    return sum(2 for term in terms if not own_token(term[0])) + len({
        character for term in terms if own_token(term[0]) for character in term})


@privacy_epoch.memo(maxsize=8_192)
def _named_things(words: str) -> frozenset[frozenset[str]]:
    """What forgotten words name in one word, each as the terms that show it, written with a
    hyphen or without, and the name of someone of the person's ("my friend Tamsin")."""
    asked = whole_object(probe(words))
    parts = [fact_terms(part) for form in {asked, asked.replace("-", "")}
             for part in said_parts(form)]
    return frozenset({fact_terms(after_tie(asked) or ""), *(
        part for part in parts if len(part) < CHAT_SCAN_SHARED)}) - {frozenset[str]()}


@privacy_epoch.memo(maxsize=8_192)
def _kind(words: str) -> frozenset[str]:
    """The terms of the word that says what a named thing is, whatever else its name says:
    "burglary" of "the burglary at our old flat", "operation" of "my old knee operation", 赌债 of
    我以前欠的赌债. It ends the first words that say something, but for a word right before a
    determiner, which only leads on ("the lawsuit against my landlord"). In Han it is what comes
    after the last 的."""
    asked = whole_object(probe(words))
    if any(map(own_token, asked)):
        return fact_terms(asked.rpartition("的")[2])
    spoken = asked.split()
    first = next((at for at, word in enumerate(spoken) if fact_terms(word)), 0)
    last = next((at for at in range(first, len(spoken)) if not fact_terms(spoken[at])),
                len(spoken))
    if last < len(spoken) and leads(spoken[last].casefold()):
        last -= 1
    return fact_terms(spoken[last - 1]) if last > first else frozenset()


def _another_number(
    field: NumberedField, entry: _Entry,
    originals: Mapping[tuple[str, int], tuple[QuoteSpanV1, str]],
) -> bool:
    """Check the same numbered field in the complete source and any extracted fact."""
    item, text, *_ = entry
    if not isinstance(item, _Candidate):
        return not _is_cut(entry) and field.distinct(text)
    if len(item.quotes) != 1:
        return False
    quote, = item.quotes
    source = originals.get((quote.evidence_id, quote.byte_start))
    if not source:
        return False
    span, words = source
    end = span.byte_start + len(_CLAUSE_END.sub("", words).encode())
    return (end <= quote.byte_end <= span.byte_end and asserts(words)
            and field.distinct(words, text))


def _read_as(entry: _Entry) -> str:
    """What a judge reads of an entry: a sentence without the words of it that are hidden."""
    item, text, *_ = entry
    return text if isinstance(item, _Candidate) else item[1]


def _is_cut(entry: _Entry) -> bool:
    """Whether some words of an entry are hidden already, and only its rest is asked about."""
    return _read_as(entry) != entry[1]


def _replies(parts: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """The replies of an Add and when each was told, by the server's clock: 0 for one without a
    date, and for an Add that a forget overtook."""
    told: dict[str, int] = {}
    for row in parts:
        if _reply_evidence(row):
            part = _Part.of(row)
            told[row["object_id"]] = 0 if (
                part.source_observed_at is None or is_readmission(part.request_id)
            ) else part.source_observed_at - part.clock_ahead_ms
    return told


@dataclass(frozen=True, slots=True)
class _Yes:
    """An entry the readers found telling a forgotten fact, or part of it.

    Attributes:
        position: Its place among the entries.
        words: The words of the tombstone that it tells.
        stone: The tombstone.
        vote: What the readings came to.
        name: The name they gave the entry.
        stands: It needs no second question.
    """

    position: int
    words: str
    stone: _Stone
    vote: Retold
    name: str
    stands: bool


@dataclass(frozen=True, slots=True)
class _OtherActions:
    """Sources that explicitly attribute an act or its price to another person."""

    verb: str
    apart: Sequence[QuoteSpanV1]

    def cited(self, row: _Candidate) -> _Candidate:
        """Refuse an unsupported claim without taking the other person's words."""
        if not self.apart:
            return row
        indices = [i for i, q in enumerate(row.quotes) if not _within(q, self.apart)]
        if len(indices) == len(row.quotes):
            return row
        kept = tuple(row.quotes[i] for i in indices)
        remap = {before: after for after, before in enumerate(indices)}
        groups = tuple(tuple(remap[i] for i in g) for g in row.groups if all(i in remap for i in g))
        return replace(row, quotes=kept, groups=groups)


def _other_actions(
    stone: _Stone, rest: Sequence[_Entry], user: Set[str],
    written: Callable[[], Sequence[_Candidate]], independent: Set[str],
) -> _OtherActions:
    """Attribute complete user assertions, keeping the buyer local to a single message."""
    if stone.topic or not (verb := user_action(stone.statement)):
        return _OtherActions("", ())

    def claims(span: QuoteSpanV1, *, confirm: str = "") -> Iterator[str]:
        # A translation needs its claim. A name needs independent evidence.
        for row, *_ in rest:
            if isinstance(row, _Candidate) and any(_within(q, (span,)) for q in row.quotes):
                if not confirm or row.other_only or (
                        row.memory_id in independent and row.statement != confirm):
                    yield row.statement
        for row in written():
            if any(_within(q, (span,)) for q in row.quotes):
                if not confirm or row.other_only or row.statement != confirm:
                    yield row.statement

    apart: list[QuoteSpanV1] = []
    messages: dict[str, list[tuple[QuoteSpanV1, str]]] = {}
    for entry in rest:
        item, text, _, _, when = entry
        if isinstance(item, _Candidate) or _is_cut(entry):
            continue
        span = item[0]
        if not (when and when[0] and when[0].text == text) and not (
                span.evidence_id in user and asserts(text)):
            continue
        if another_actor(verb, text, claims(span), confirmed=claims(span, confirm=text)):
            apart.append(span)
        messages.setdefault(span.evidence_id, []).append((span, text))
    prices = [rows[i][0] for rows in messages.values()
              for i in other_prices(stone.statement, [text for _, text in rows])]
    return _OtherActions(verb, [*apart, *prices])


def _standing(
    yes: Sequence[_Yes], rest: Sequence[_Entry], others: Sequence[str],
    known: Mapping[str, Retold], ask: Callable[[Sequence[Page]], Readings],
) -> tuple[list[_Yes], int]:
    """Which of ``yes`` stand, and the calls made to know it.

    A reader sees the tombstone without the words that a text leaves out, so what it calls the
    same fact can be another one ("allergic to shellfish" beside "allergic to [value]"), and what
    it calls another one the same. The question turned round tells them apart. The reader sees
    all of the text, and of the forgotten fact what both say (`told_in_both`). Where that is all
    the text states, it is no other fact. Where both say nothing, no answer could be a yes, and
    nothing is asked. A memory needs no such answer where a sentence it was read in stands: the
    two tell one fact.
    """
    def together(some: Sequence[_Yes]) -> list[_Yes]:
        told = [(rest[one.position][0], one.stone.statement) for one in some if one.stands]

        def rested(one: _Yes) -> bool:
            entry = rest[one.position][0]
            return isinstance(entry, _Candidate) and any(
                statement == one.stone.statement and not isinstance(item, _Candidate)
                and _overlaps(item[0], entry.quotes) for item, statement in told)

        return [replace(one, stands=one.stands or rested(one)) for one in some]

    some = together(yes)
    turned = [(one, f"{one.name}:turned") for one in some if not one.stands]
    # In this direction the passage is the target. Each forgotten fact still shows
    # only what this passage says, regardless of which other facts share the page.
    by_position: dict[int, dict[str, str]] = {}
    for one, name in turned:
        if name in known:
            continue
        both = told_in_both(one.words, [_read_as(rest[one.position])], others,
                            thing=one.stone.topic and one.words == one.stone.statement)
        if both:
            by_position.setdefault(one.position, {})[name] = both
    readings = ask([Page(_read_as(rest[pos]), dict(batch), turned=True)
                    for pos, rows in by_position.items()
                    for batch in batched(rows.items(), MAX_FORGET_CANDIDATES)])
    votes = {name: vote for page in readings.pages for name, vote in page.items()}
    # Readings given up on count as a yes here: the first question was answered.
    agreed = {(one.position, one.words) for one, name in turned
              if (vote := known.get(name) or votes.get(name)) is not None
              and vote.answer in ("yes", "unavailable")}
    some = together([replace(one, stands=one.stands or (one.position, one.words) in agreed)
                     for one in some])
    return [one for one in some if one.stands], readings.calls


def _bare(
    rows: Iterable[_Candidate], parts: Iterable[Mapping[str, Any]],
    spans: Iterable[tuple[QuoteSpanV1, _Stone]],
) -> list[_Candidate]:
    """Those of ``rows`` that no words of the Original text show any more once ``spans`` go,
    because their words told a forgotten fact again."""
    held: dict[str, list[tuple[int, int]]] = {}
    again = [span for span, _ in spans]
    for part in parts:
        for cut in part["withheld_spans"]:
            held.setdefault(part["object_id"], []).append((cut["byte_start"], cut["byte_end"]))
            if cut["reason"] == "restated_forgotten":
                again.append(QuoteSpanV1(evidence_id=part["object_id"],
                                         byte_start=cut["byte_start"], byte_end=cut["byte_end"]))
    for span in again:
        held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    return [row for row in rows if any(_overlaps(span, row.quotes) for span in again) and all(
        _covered(quote.byte_start, quote.byte_end, held.get(quote.evidence_id, ()))
        for quote in row.quotes)]


def _along(
    bare: Iterable[_Candidate], puts: Sequence[_Put], beside: Mapping[str, _Stone],
) -> list[tuple[_Candidate, _Stone]]:
    """Those of the ``bare`` memories that go with their last words, each with its tombstone. A
    vote on such a memory alone decides nothing: it and its words are one fact, which goes and
    comes back as one. Of a sentence that tells several, only what lies ``beside`` a forgotten
    fact goes along."""
    return [(row, stone) for row in bare for stone in [next((
        put.stone for put in puts if _overlaps(put.span, row.quotes)
        and len(clause_pieces(put.words)) == 1), beside.get(row.memory_id))] if stone is not None]


def _clauses_told(
    sentence: QuoteSpanV1, text: str, told: Sequence[tuple[QuoteSpanV1, _Stone]],
    shared: Iterable[QuoteSpanV1], gone: Sequence[QuoteSpanV1], held: Sequence[QuoteSpanV1],
) -> list[tuple[QuoteSpanV1, str]]:
    """The clauses of a sentence that ``told`` its facts again, neighbours as one range, each
    with its words.

    Args:
        sentence: Where the sentence lies.
        text: Its words.
        told: The words that repeat a forgotten fact, each with its tombstone.
        shared: What the facts that stay rest on.
        gone: What goes for another reason. A clause it meets is passed over.
        held: What is withheld already. Of a clause it meets, the rest goes, each part of it
            for one decision that shows no hidden word.
    """
    raw = text.encode("utf-8")
    pieces = _clauses(sentence, text) or [sentence]

    def rest(span: QuoteSpanV1) -> list[tuple[QuoteSpanV1, str]]:
        found: list[tuple[QuoteSpanV1, str]] = []
        for part in subtract_spans([span], held):
            start = part.byte_start - sentence.byte_start
            words = raw[start:part.byte_end - sentence.byte_start].decode("utf-8")
            if part != span:
                start += len(words[:len(words) - len(words.lstrip())].encode("utf-8"))
                words = words.strip()
            if clause_words(words):
                low = sentence.byte_start + start
                found.append((part.model_copy(update={
                    "byte_start": low, "byte_end": low + len(words.encode("utf-8"))}), words))
        return found

    free = {at for at, piece in enumerate(pieces) if not _overlaps(piece, gone) and rest(piece)}

    def holding(spans: Iterable[QuoteSpanV1]) -> list[set[int]]:
        each = [{at for at in free if _overlaps(pieces[at], (span,))} for span in spans]
        return [some for some in each if some]

    goes: set[int] = set()
    for statement in dict.fromkeys(stone.statement for _, stone in told):
        each = holding(span for span, stone in told if stone.statement == statement)
        # Words that name some of the clauses say more than a vote on all of them.
        goes.update(*([some for some in each if len(some) < len(free)] or each))
    goes = goes.difference(*holding(shared)) or goes
    found: list[QuoteSpanV1] = []
    for at in sorted(goes):
        # The marks at the ends of the sentence go with its first and last clause.
        start = sentence.byte_start if at == 0 else pieces[at].byte_start
        end = sentence.byte_end if at == len(pieces) - 1 else pieces[at].byte_end
        if at - 1 in goes:
            start = found.pop().byte_start
        found.append(sentence.model_copy(update={"byte_start": start, "byte_end": end}))
    return [part for span in found for part in rest(span)]


def _outermost(spans: Iterable[QuoteSpanV1]) -> tuple[QuoteSpanV1, ...]:
    """The spans no other one holds."""
    each = list({_key(span): span for span in spans}.values())
    return tuple(span for span in each if not any(
        other is not span and _within(span, [other]) for other in each))


def _turns(
    request_id: str, parts: Iterable[Mapping[str, Any]],
) -> dict[str, tuple[str, str, int]]:
    """The turn each user message of an Add was read under, with its place."""
    turns: dict[str, tuple[str, str, int]] = {}
    for part in parts:
        if part["role"] == MESSAGE_ROLE_USER:
            bound = cast(Mapping[str, str | None], part["source_descriptor"] or {}).get(
                "forget_turn_binding")
            turns[bound or chat_turn(request_id, part["ordinal"])] = (
                part["session_id"], request_id, part["ordinal"])
    return turns


class _ReadingStore(WriterStore):
    """Where a check keeps its readings. One is written only while a text it was asked about is
    stored: a vote can end after its user was deleted, and nothing would remove it then."""

    def write_control(self, key: str, value: StrictModel) -> None:
        asked = [text_id.partition(":")[0]
                 for text_id in cast(DecisionRecordV1, value).offered]
        with self.writer.write_scope():
            if any(self.get_rows("item", asked)) or any(
                    row is not None and _active_evidence(row)
                    for row in self.get_rows("evidence", asked)):
                super().write_control(key, value)


@dataclass(frozen=True, slots=True)
class _Put:
    """Words of the person that repeat a forgotten fact, as they go
    (`StatementForget._put_to_person`)."""

    span: QuoteSpanV1
    stone: _Stone
    sentence: QuoteSpanV1
    """The sentence that holds them."""
    words: str
    offer: ContentBindingDigest | None
    """What offers them to the person for one decision; None where they tell nothing."""


@dataclass(frozen=True, slots=True)
class _Back:
    """What a check found telling forgotten facts again, each entry with its tombstone
    (`StatementForget._restated`). It is found and judged, nothing of it is taken."""

    memories: tuple[tuple[_Candidate, _Stone], ...] = ()
    spans: tuple[tuple[QuoteSpanV1, _Stone], ...] = ()
    echoes: tuple[ReplyEchoV1, ...] = ()
    """Reply sentences the review paired with the tombstone they tell."""
    calls: int = 0
    beside: Mapping[str, _Stone] = field(default_factory=dict[str, _Stone])
    """The memories near a forgotten fact, by id, each with its tombstone."""

    def by_stone(self, known: Sequence[_Stone] = (), request: str | None = None,
                 ) -> tuple[Restatement, ...]:
        """The entries of each tombstone, as the acts that may take them.

        Words of a request that kept no tombstone of their own go for that ``request``, or
        under the earliest of ``known``: the store compares with the time it was asked.
        """
        kept = sorted((stone for stone in known if stone.object_id),
                      key=lambda stone: stone.created_at)
        grouped: dict[str, tuple[_Stone, list[str], list[QuoteSpanV1]]] = {}
        for entry, stone in (*self.memories, *self.spans):
            if not stone.object_id and request is None:
                if not kept:
                    continue
                stone = replace(stone, object_id=kept[0].object_id)
            _, memories, spans = grouped.setdefault(
                stone.object_id + stone.statement, (stone, [], []))
            if isinstance(entry, _Candidate):
                memories.append(entry.memory_id)
            else:
                spans.append(entry)
        return tuple(Restatement(
            stone.object_id, replace(stone, echoes=tuple(
                echo for echo in self.echoes if echo.tombstone == stone.object_id)).seed(),
            stone.created_at, tuple(memories), tuple(spans),
            None if stone.object_id else request)
            for stone, memories, spans in grouped.values())


def _said_since(when: Iterable[Told | None], at: int, ran: int | None) -> bool:
    """Whether the user said any of it after a forget from ``at`` (`relearn.after`)."""
    return any(said is not None and after(said, at, ran) for said in when)


def _later_clauses(
    parts: Iterable[Mapping[str, object]], at: int, statements: Sequence[str],
    requested_here: Callable[[str], bool], cited: set[tuple[str, int, int]],
) -> Callable[[Sequence[QuoteSpanV1], bool], bool]:
    """A later assertion can share a sentence with words that do not assert it.

    The old preview has no authority over that clause. Keep its own citation and
    the sentence that carries it, without lifting a tombstone for a new Add.
    """
    targets = {tuple(token_seq(text)) for text in statements if text}
    separate: dict[str, list[tuple[int, int, bool]]] = {}
    for part in parts:
        source = _Part.of(part, arrived=True)
        if (source.role != MESSAGE_ROLE_USER or source.source_observed_at is None
                or not later(source.ingested_at,
                             source.source_observed_at - source.clock_ahead_ms, at, at,
                             after_write_ms=witnessed(part))):
            continue
        text = source.text
        for start, end in request_sentences(text):
            sentence = text[start:end]
            if asserts(sentence):
                continue
            for low, clause in separate_assertions(sentence, asserts):
                offset = source.byte_start + len(text[:start + low].encode())
                stop = offset + len(clause.encode())
                key = str(part["object_id"])
                # A separate citation can attest the statement even when
                # its surroundings read as a question or introduce a quote.
                if (key, offset, stop) not in cited:
                    lead = sentence[:low].rstrip()
                    if lead.endswith((":", "：")):
                        intro = lead[:-1].rstrip()
                        if asserts(intro) or direct_object(intro) or is_request(
                                sentence, complete=True):
                            continue
                    if is_question(sentence[low:]) and not any(
                            ch.isalnum() for ch in sentence[low + len(clause):]):
                        continue
                same = tuple(token_seq(clause)) in targets or requested_here(clause)
                separate.setdefault(key, []).append((offset, stop, same))

    def meets(spans: Sequence[QuoteSpanV1], exact: bool) -> bool:
        return any((same or not exact) and low < span.byte_end and span.byte_start < high
                   for span in spans for low, high, same in separate.get(span.evidence_id, ()))

    return meets


def _request_cover(
    parts: Iterable[Mapping[str, Any]],
) -> Callable[[Sequence[QuoteSpanV1], _Stone], bool]:
    """A later request covers only its own words about the same fact."""
    ranges: dict[str, list[tuple[int, int, frozenset[str]]]] = {}
    for part in parts:
        if part["role"] != MESSAGE_ROLE_USER:
            continue
        text = str(part["text"])
        for low, high in request_sentences(text):
            sentence = text[low:high]
            for statement in requested(sentence, complete=True):
                terms = frozenset(content_terms(asked_part(statement)))
                if terms:
                    start = int(part["byte_start"]) + len(text[:low].encode())
                    stop = request_reach(sentence) or len(sentence)
                    end = start + len(sentence[:stop].encode())
                    ranges.setdefault(part["object_id"], []).append((start, end, terms))

    def covers(spans: Sequence[QuoteSpanV1], stone: _Stone) -> bool:
        stated = content_terms(stone.statement)
        return bool(spans) and all(
            any(start <= span.byte_start < span.byte_end <= end and terms <= stated
                for start, end, terms in ranges.get(span.evidence_id, ()))
            for span in spans)

    return covers


def _asking(parts: Iterable[Mapping[str, object]]) -> Callable[[Sequence[str], _Stone], bool]:
    """Whether every one of some Evidence parts is a user message asking to forget a
    tombstone's fact (a request sharing a term with its statement), of ``parts``.

    A user message making a forget request restates nothing anew of the fact it asks to
    forget: "Please forget my locker code. It was 4521 anyway." tells the code, never a
    relearn. What it teaches of anything else is told anew as ever ("Forget my gym
    schedule. Also, my locker code is 4521 again.")."""
    asking = {cast(str, part["object_id"]): frozenset(
        term for statement in requested(cast(str, part["text"]), complete=True)
        for term in content_terms(statement))
        for part in parts if part["role"] == "user"}
    asking = {evidence_id: terms for evidence_id, terms in asking.items() if terms}

    def asked(evidence_ids: Sequence[str], stone: _Stone) -> bool:
        stated = content_terms(stone.statement)
        return bool(evidence_ids) and all(
            evidence_id in asking and asking[evidence_id] & stated
            for evidence_id in evidence_ids)
    return asked


def _addressed_reply(
    statement: str, text: str, span: QuoteSpanV1,
) -> tuple[QuoteSpanV1, ...]:
    """Separate a voted second-person translation from its short acknowledgment."""
    pieces = clause_pieces(text)
    if (len(pieces) != 2 or len(text.encode()) != span.byte_end - span.byte_start
            or any(own_token(w) for w in token_seq(statement)) or subject_ties(statement)):
        return ()
    (a, b), (start, end) = pieces
    preface = text.encode()[a:b].decode()
    said = text.encode()[start:end].decode()
    if (len(clause_words(preface)) != 1 or not said.startswith("你")
            or subject_ties(said) or not clause_words(said)
            or not all(own_token(w) for w in token_seq(said))
            or any(w.isdigit() for w in statement)):
        return ()
    return (span.model_copy(update={
        "byte_start": span.byte_start + start, "byte_end": span.byte_start + end}),)


def _reply_preface(
    statement: str, text: str, span: QuoteSpanV1, *, anchored: bool,
) -> tuple[QuoteSpanV1, ...]:
    """Separate a short personal premise from the reply that follows it."""
    parts, values = clause_pieces(text), value_phrases(statement)
    raw = text.encode()
    if (len(parts) != 2 or len(values) != 1 or len(raw) != span.byte_end - span.byte_start
            or subject_ties(statement) or subject_ties(text) or negated(statement)):
        return ()
    (first, end), (start, last) = parts
    if first or raw[end:start].strip() != b",":
        return ()
    before, after = raw[:end].decode(), raw[start:last].decode()
    words, value = clause_words(before), clause_words(values[0])
    if (not value or value & clause_words(after) or negated(before)
            or names_another(statement, text) or names_apart(statement, text)):
        return ()
    if anchored:
        if (not CONVERSING.search(before) or len(value) < 2 or not value <= words
                or len(words - value) > 2):
            return ()
    else:
        # With the value masked, locate only a single agent noun derived
        # from the object, introducing a clause addressed to the user.
        if len(words) != 1 or len(value) != 1 or not CONVERSING.match(after):
            return ()
        role, root = next(iter(words)), next(iter(value))
        if (not role.endswith("ist") or len(root) < 5 or not root.isalpha()
                or role[:-3] != root and not (root[-1] in "aeiou" and role[:-3] == root[:-1])):
            return ()
    return (span.model_copy(update={"byte_end": span.byte_start + end}),)


def _masked_echo(statement: str, text: str) -> bool:
    """Check a close reply when the vote could not see the target value.

    A translation can reorder unsegmented words. A paraphrase addressed
    to the user can change both predicate and object. A repeated predicate
    with a different object, another person or a number needs a positive vote.
    """
    if subject_ties(text) != subject_ties(statement) or any(map(str.isdigit, statement + text)):
        return False
    words = clause_words(statement)
    if not words:
        return False
    if any(own_token(word) for word in words):
        return len(words) >= CHAT_SCAN_SHARED and words <= clause_words(text)
    if (not CONVERSING.search(text) or names_another(statement, text)
            or names_apart(statement, text)):
        return False
    shared = words.intersection(support_words(text))
    return not shared or any(shared & support_words(value) for value in value_phrases(statement))


def _changed_codes(
    written: Sequence[_Candidate], part: Mapping[str, object],
    ranges: Sequence[ParsedRange], previous: str,
) -> set[str]:
    """A distinct code the user stated outside this turn's old-value requests.

    Both codes must be unambiguous. Require the whole new support in this
    message, with the new code and no copy or short form of the old one.
    """
    old = _single_code(previous)
    if old is None or len(old) < 4:
        return set()
    raw = cast(str, part["text"]).encode("utf-8")
    base = cast(int, part["byte_start"])
    kept: set[str] = set()
    for row in written:
        if not row.quotes or any(
                span.evidence_id != part["object_id"]
                or not base <= span.byte_start < span.byte_end <= base + len(raw)
                or any(span.byte_start < end and start < span.byte_end
                       for start, end, _, _ in ranges) for span in row.quotes):
            continue
        text = " ".join(raw[q.byte_start - base:q.byte_end - base].decode("utf-8")
                        for q in row.quotes)
        if (_single_code(row.statement) is not None and _single_code(text) is not None
                and code_forms(row.statement, text)
                and not code_forms(previous, text, ending=True)
                and not code_forms(previous, row.statement, ending=True)):
            kept.add(row.memory_id)
    return kept


def _spent(sentence: str, first: int, last: int, withheld: Sequence[tuple[int, int]],
           asked: Iterable[str]) -> bool:
    """Whether a request was carried out in its own words already: some of them are withheld and
    the rest tells nothing of what it asks ("Please forget that ...")."""
    gone = [(max(low, first), min(high, last)) for low, high in withheld
            if first < high and low < last]
    left = content_terms(readable_text(sentence, first, gone)) if gone else set[str]()
    return bool(gone) and not any(left & content_terms(words) for words in asked)
