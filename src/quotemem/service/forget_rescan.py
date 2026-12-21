"""Forget by statement: the sentences that tell a fact, and what an Add brings back."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import contextvars
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import batched
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from quotemem.api.bench_search import add_parsed
from quotemem.api.memory_forget import ForgetStatementOutcomeV1
from quotemem.core.calibration import calibration
from quotemem.core.controls import ForgetAddPartV1, ForgetAddV1
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_left import asked_fact
from quotemem.core.forget_match import exclusion, negated, probe
from quotemem.core.forget_match import ties as subject_ties
from quotemem.core.forget_pick import (
    MAX_FORGET_CANDIDATES,
    UNRELATED,
    ForgetPickV1,
    Send,
    pick_targets,
)
from quotemem.core.forget_remainder import readable_text, stored_remainder
from quotemem.core.forget_reword import code_forms, shows
from quotemem.core.forget_state import ReplyEchoV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.inference import MAX_JUDGE_CONCURRENCY
from quotemem.core.privacy import clause_pieces, clause_words, fact_terms, support_words
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import (
    ForgetShadow,
    ParsedRange,
    content_terms,
    forget_shadowed,
    request_sentences,
    shadow_terms,
)
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.relearn import Forgotten, Told, restates, separate_assertions
from quotemem.core.relearn import relearned as relearns
from quotemem.core.relearn import told as told_quote
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.session_rollup import RESTATED_SHARE
from quotemem.core.statement import own_token, statement_digest, token_contained, token_seq
from quotemem.core.vector_score import cosine, unit_vector
from quotemem.forget.request_record import (
    DONE,
    KEPT,
    PERSON,
    READ,
    AdminFacts,
    ForgetRequestV1,
)
from quotemem.forget.seams import Outcome
from quotemem.ingestion.extraction_admission import is_question
from quotemem.ingestion.forget_requests import (
    CONVERSING,
    asked_part,
    direct_object,
    is_request,
    old_value,
    request_reach,
    requested,
)
from quotemem.ingestion.part_gate import states_target
from quotemem.ingestion.relearn import asserts
from quotemem.providers.auth import PrincipalGrant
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
from quotemem.service.forget_evidence import original_evidence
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
from quotemem.service.forget_sequence import WriterStore
from quotemem.store.add_review import review_binding, reviewing
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import (
    CLAUSE_COSINE,
    DENSE_FLOOR,
    carries_forgotten,
    masked_forgotten,
    names_another,
    names_apart,
    value_phrases,
)
from quotemem.store.forget_ledger import ForgetPlanV2, ledger_of
from quotemem.store.forget_request import echo_sources, own_words, requests_of
from quotemem.store.forget_values import stored_forms
from quotemem.store.forget_wording import add_report_digest
from quotemem.store.indexed import EvidenceRows
from quotemem.store.occurrences import SentenceReader
from quotemem.store.withheld_bytes import original_row, original_rows, original_text

RELEARN_PICKS = 8
"""Tombstones a complete forget judges one Add's memories against (`_relearned`), those
restated by shared words first, then by the highest cosine."""


class StatementRescan(StatementForgetBase):
    """The readings of stored sentences, the check after an Add and the answers of an Add."""

    def forget_sentences(
        self, scope: ScopeV1, grant: PrincipalGrant, *, session_id: str, statement: str,
        spans: Sequence[QuoteSpanV1], enforces: int | None = None,
        vector: tuple[Sequence[float], str] | None = None,
    ) -> ForgetStatementOutcomeV1:
        """Forget ``spans`` under one tombstone of ``statement`` and its vector.

        A rebuild's replay of a forget whose words its journal withholds
        (``quotemem.agent.rebuild``), and a kept secret's forget: no judge is asked, and the
        sentences are withheld by one forget of sentences, so the tombstone, its forget shadow
        and the withheld ranges are made as the old store's forget made them. The tombstone's
        vector is ``vector`` (its floats and space) when given, and the statement is never
        embedded: a rebuild's, the old store's own (``AgentStore.forget_withheld``); else the
        statement is embedded once (else the first sentence's vector stands for it).
        ``enforces`` is as `_forget`'s: the admission time of the old store's forget this one
        stands for, when it adds to what the new store already forgot (the safety pass, a late
        marker).
        """
        phrase = (self._phrase(statement)[0] if vector is None else
                  _Phrase(unit_vector(vector[0]), tuple(vector[0]), vector[1]))
        return self._forget_spans(scope, grant, session_id, spans,
                                  seed=self._seed(scope, statement, spans, phrase),
                                  enforces=enforces)

    def forget_earlier(
        self, scope: ScopeV1, authorize: Callable[[], PrincipalGrant], *, session_id: str,
        statement: str, sources: Set[tuple[str, str]], enforces: int | None = None,
        keep: Set[str] = frozenset(), partly: Set[tuple[str, str]] = frozenset(),
        held: Set[tuple[str, str, int, int, int]] = frozenset(),
    ) -> int:
        """Forget ``statement`` again over the Evidence of ``sources`` alone; how many
        memories went (a rebuild's safety pass, ``quotemem.agent.rebuild``).

        ``sources`` are the (session id, request id) of the user's Adds the old store took
        at or before the forget. Only a current memory every quote of which lies in their
        Evidence is a candidate, so nothing drawn from a later Add (a restatement the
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
        rows = [row for row in self._memories(scope) if row.memory_id not in keep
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
        # Every nominated candidate is judged, a page at a time.
        for page in batched(shown if self._provider is not None else (), MAX_FORGET_CANDIDATES):
            shown = list(page)
            texts = [row.statement for row in shown]
            pick = pick_targets(masked_forgotten(statement, texts, others), texts,
                                self._sender(CHAT_FORGET_REASONING_EFFORT), rounds=_rounds)
            for i in sorted({*pick.targets,
                             *(i for i, role in enumerate(pick.roles) if role in _PARTS)}):
                if exclusion(statement, shown[i].statement) is None and carries_forgotten(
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
    def _detail_sources(
        self, scope: ScopeV1, session: str, request_id: str, row: _Candidate,
    ) -> list[QuoteSpanV1] | None:
        """Only a question about this revision can supply the earlier command."""
        bound = self._detail_limit(scope, session, ()).session
        own = add_report_digest(self._writer, scope.scope_id, request_id)
        with self._writer.write_scope():
            stored = self._writer.get_control(f"forget_add:{scope.scope_id}")
            if stored is None:
                return None
            entries = ForgetAddV1.model_validate(stored["value"]).entries
            found = [(entry, i) for entry in entries if entry.add != own and entry.question
                     and entry.question.session == bound
                     and entry.question.heads.get(row.memory_id) == row.revision_id
                     for i, request in enumerate(entry.requests) if request.detail]
            if len(found) != 1:
                return None
            entry, position = found[0]
            return self._opening_spans(scope, session, entry, position)

    def nominate_sentences(
        self, scope: ScopeV1, statements: Sequence[str], targets: Sequence[_Candidate], *,
        phrases: Sequence[_Phrase] = (),
        own: tuple[str | None, Sequence[ForgetAddPartV1]] | None = None,
    ) -> tuple[QuoteSpanV1, ...]:
        """The sentences that may tell what ``statements`` ask to forget, for a proposal
        (``forget.seams.Proposal.sentences``): found by words and by vector (`_scan`), judged
        by nobody. The core picks among them, and its record alone says which are withheld.

        ``targets`` are the rows the planner names: their statements and quotes widen the
        search, and a sentence one of them quotes is that row's own. The words of this request
        (the Add of ``own``) are no sentence here: the record knows them by their place. An
        earlier message that asked the same, or asked in words no reader took for a request,
        is a sentence like any other: it tells the fact too.
        """
        quoted = [span for row in targets for span in row.quotes]
        probes = [*statements, *(row.statement for row in targets), *self._quote_pieces(quoted)]
        same, sentences, _ = self._scan(scope, statements, probes, quoted, phrases=phrases,
                                        own=own, requests_too=True)
        return tuple(dict.fromkeys((*same, *(span for span, _ in sentences))))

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
        requests_too: bool = False,
    ) -> tuple[list[QuoteSpanV1], list[tuple[QuoteSpanV1, str]], list[QuoteSpanV1]]:
        """The request sentences, the bounded candidates and the sentences outside the scan.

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
        those by terms the rest, and either takes what the other leaves; they are returned
        with their text. With ``after``, only the parts ingested after that commit are read;
        with ``told_after``, a sentence the user told as their own statement after it,
        restating it, is no candidate. A local check also reads unscored sentences and
        value matches. It can clear exact quotes of distinct third-party facts. With
        ``requests_too``, a sentence of another Add that asks something is a candidate too,
        and this Add's own request is in neither list.
        """
        wanted = [terms for probe in probes if (terms := content_terms(probe))]
        # Every sentence naming a name the forget's shadow will hold is read, so what that
        # name hides from the interactive Search is what the judge took or never saw, not
        # what it would have kept (a correction naming the old city).
        named = {name for probe in probes for name in shadow_terms(probe).names}
        asked = {asked_part(statement) for statement in statements}
        held_quotes: dict[str, list[tuple[int, int]]] = {}
        for span in quoted:
            held_quotes.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        writer = self._writer
        cuts = SentenceReader(writer, request_sentences, _asks_complete)
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = [row for row in _evidence_pages(txn, EvidenceRows(scope_kind=scope.scope_kind,
                                                          scope_id=scope.scope_id))
                    if _active_evidence(row)
                    and (self._reach is None or row["object_id"] in self._reach.told
                         or self._command == (row["session_id"], row["request_id"]))
                    and (after is None or row["ingested_commit_seq"] > after)]
        complete = self._complete()
        near: dict[str, float] = {}
        for phrase in phrases:
            floor = calibration(phrase.space).cross(DENSE_FLOOR)
            for row in rows:
                # A complete forget reads a part an earlier forget withheld bytes of by its
                # remainder's vector (``ForgetRemainderV1``), never by the stored one.
                vector = (stored_remainder(row) if complete and row["withheld_spans"]
                          else row["embedding"])
                if local_others is not None and (not vector or not any(vector)
                                                 or row["embedding_space"] != phrase.space):
                    # With no comparable vector, every readable sentence needs review.
                    near[row["object_id"]] = 1.0
                elif vector is not None and row["embedding_space"] == phrase.space and any(
                        vector) and (score := cosine(phrase.vector, unit_vector(vector))
                                     ) >= max(floor, near.get(row["object_id"], -1.0)):
                    near[row["object_id"]] = score
        requests: list[QuoteSpanV1] = []
        found: list[tuple[float, QuoteSpanV1, str]] = []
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
            for start, end, asking in cut:
                sentence = text[start:end]
                if not asking:
                    continue
                asking_ranges.append((start, end))
                first = row["byte_start"] + len(text[:start].encode("utf-8"))
                stop = start + (request_reach(sentence) or len(sentence))
                last = row["byte_start"] + len(text[:stop].encode("utf-8"))
                if not (requests_too and mine) and not _spent(
                        sentence, first, last, withheld, asked) and any(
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
                if (mine and not requests_too and low < high and words in asked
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
                if self._reach is not None and not self._reach.before(span):
                    continue
                if (mine or not requests_too) and (
                        any(low < end and start < high for low, high in asking_ranges) or any(
                            low < last and first < high for low, high, *_ in read_here)):
                    continue
                if any(first < high and low < last for low, high in held):
                    # A complete forget judges the readable rest of a sentence an earlier
                    # forget withheld part of, as Search finds it (its remainder), never the
                    # withheld bytes: "... moved to Xiamen, and I live in Xiamen now."
                    if not complete or _covered(first, last, withheld) or any(
                            first < high and low < last for low, high in quotes):
                        continue
                    sentence = readable_text(sentence, first, [
                        (max(low, first), min(high, last)) for low, high in withheld
                        if first < high and low < last])
                    if local_others is not None and not sentence.strip().rstrip(".。"):
                        continue  # A withheld quote can leave just the sentence stop.
                # What a message making a forget request says besides restates nothing anew.
                if told_after is not None and restates(told_quote(
                        _Part.of(row), first, last, asserts), told_after) and not (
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
                    found.append((share, span, sentence))
                elif row["object_id"] in near:
                    dense.append((near[row["object_id"]], span, sentence))
        found.sort(key=lambda entry: (-entry[0], entry[1].evidence_id, entry[1].byte_start))
        dense.sort(key=lambda entry: (-entry[0], entry[1].evidence_id, entry[1].byte_start))
        bound = CHAT_SCAN_CHUNKS * MAX_FORGET_CANDIDATES
        by_vector = min(len(dense), max(bound // 2, bound - len(found)))
        selected = [*found[:bound - by_vector], *dense[:by_vector]]
        unseen = [span for _, span, _ in (*found[bound - by_vector:], *dense[by_vector:])]
        return requests, [(span, sentence) for _, span, sentence in selected], unseen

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
            QuoteMemError: ``provider_unavailable`` when a pick got fewer than two answered
                votes; the forget's own errors. Running it again finds what is left.
        """
        back, adds = self._relearned(scope, request_id, self._pick_sender())
        back = self._kept_new(back)
        with reviewing(self._reviewable(scope, adds, back)):
            return enforce(self._acts, scope, authorize, session_id=session_id, adds=adds,
                           found=back.by_stone(), calls=back.calls)

    def _reviewable(
        self, scope: ScopeV1, adds: Set[AddKey], back: _Back,
    ) -> list[ContentBindingDigest]:
        """The person's own statements a check after an Add withholds (``store.add_review``): each
        is offered to them for one decision, never lost in silence. Complete sentences of these
        Adds that nothing cut before, taken as sentences or as what a taken memory quotes (its
        quote may leave out the closing mark); a request is no statement."""
        wanted = {_key(span) for span in (*(span for span, _ in back.spans), *(
            quote for row, _ in back.memories for quote in row.quotes))}
        if not wanted:
            return []
        writer, found = self._writer, list[ContentBindingDigest]()
        with writer.write_scope():
            for part in original_rows(writer, (
                    row for row in writer.get_rows(
                        "evidence", sorted({evidence for evidence, _, _ in wanted}))
                    if row and row["scope_id"] == scope.scope_id
                    and (row["session_id"], row["request_id"]) in adds
                    and row["kind"] == _USER_MESSAGE and not row["withheld_spans"])):
                for span, text in self._readable(part):
                    if not asserts(text):
                        continue
                    for said in (text, _CLAUSE_END.sub("", text)):
                        end = span.byte_start + len(said.encode("utf-8"))
                        if (span.evidence_id, span.byte_start, end) in wanted:
                            found.append(review_binding(writer, part, span.byte_start, end, said))
                            break  # One statement, one offer: the whole sentence first.
        return found

    def _linked(
        self, scope: ScopeV1, request_id: str, parts: Sequence[Mapping[str, Any]],
    ) -> tuple[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]], ...]:
        """Place this Add's messages on the requests they asked or answered, by the turn each
        was read under: a tagged turn's binding, else the Add and the message's position."""
        turns: dict[str, tuple[str, str, int]] = {}
        for part in parts:
            if part["role"] == MESSAGE_ROLE_USER:
                bound = cast(Mapping[str, str | None], part["source_descriptor"] or {}).get(
                    "forget_turn_binding")
                turns[bound or chat_turn(request_id, part["ordinal"])] = (
                    part["session_id"], request_id, part["ordinal"])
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
                or self._forget_withheld(span) or not self._complete()):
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
        """For a request that found nothing: the last forget that took the very words it asks
        for. They show what is gone already as much as the message that told it. Words a
        memory still tells are no such words."""
        if (record.state not in (READ, KEPT, DONE) or record.origin != PERSON
                or record.said.imported or record.said.speaker is not None or record.about
                or record.question is not None or not self._complete()
                or self._forget_withheld(span)):
            return None
        if not asked or not all(content_terms(words) for words in asked) or any(
                token_contained(words, row.statement) for row in self._memories(scope)
                for words in asked):
            return None
        latest = sorted((stone for stone in stones if stone.object_id),
                        key=lambda stone: -stone.created_at)

        def said(stone: _Stone, texts: Iterable[str]) -> bool:
            taken = (stone.statement, *texts)
            return all(any(token_contained(words, text) for text in taken) for words in asked)

        # The statement says it mostly. Only then the messages are opened.
        if (stone := next((stone for stone in latest if said(stone, ())), None)) is not None:
            return stone
        requests = [other for other in requests_of(self._writer, scope) if other.origin == PERSON]
        return next((stone for stone in latest
                     if said(stone, self._taken_words(stone, requests))), None)

    def _taken_words(
        self, stone: _Stone, requests: Sequence[ForgetRequestV1],
    ) -> Iterator[str]:
        """What one forget took, in its own words, as it was said and as it was asked."""
        writer = self._writer
        with writer.write_scope():
            row = writer.get_row("tombstone", stone.object_id)
            if row is None or row["scope_id"] != stone.scope_id:
                return
            for part in original_rows(writer, (
                    part for part in writer.get_rows("evidence", row["source_evidence_ids"])
                    if part is not None and part["scope_id"] == stone.scope_id)):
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
                    if len(late) != 1:
                        continue
                    part = mine[late[0].evidence_id]
                    asked, places = self._asked_places(record, late[0], part, written)
                    prior = self._prior_confirmation(
                        scope, record, part, late[0], stones) or (self._asked_before(
                            scope, record, late[0], asked, stones)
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
        return replace(back, spans=tuple(
            entry for entry in back.spans if not self._told_new(entry[0])))

    def _same_cut(self, stone: _Stone, source: str, hidden: Sequence[Mapping[str, Any]],
                  base: int) -> bool:
        """An exact copy already hides the original cut and still has a readable rest."""
        writer = self._writer
        with writer.write_scope():
            row = writer.get_row("tombstone", stone.object_id)
            if not row or row["scope_id"] != stone.scope_id:
                return False
            for part in writer.get_rows("evidence", row["source_evidence_ids"]):
                if not part or part["scope_id"] != stone.scope_id:
                    continue
                cuts = [(item["byte_start"] - part["byte_start"],
                         item["byte_end"] - part["byte_start"])
                        for item in part["withheld_spans"]
                        if item["run_id"] == row["forget_run_id"]]
                if (cuts and original_text(writer, part) == source
                        and all(any(item["byte_start"] <= base + start
                                    and base + end <= item["byte_end"] for item in hidden)
                                for start, end in cuts)):
                    return True
        return False

    def _relearned(
        self, scope: ScopeV1, request_id: str, sender: Send,
    ) -> tuple[_Back, frozenset[AddKey]]:
        """What one Add restated of a forgotten statement: its memories and its sentences, each
        with the tombstone it restates, and the Add itself, which every act on them is bound
        to (`enforce_add`). It finds and judges; it takes nothing.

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
        No tombstone, no Evidence of the Add or no such memory or sentence makes no call.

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
        linked = self._linked(scope, request_id, parts)
        stones = self._tombstones(scope)
        if not parts or not stones:
            return _Back(), frozenset()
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
        local_echoes: list[ReplyEchoV1] = []
        # A value hidden before extraction can be the evidence linking a
        # paraphrase to the forget. Read it here only, never in a judge job.
        for part in parts:
            # Admission already sealed a complete restatement for review.
            # A second cut here would invalidate that decision.
            hidden = [item for item in part["withheld_spans"]
                      if item["reason"] == "forgotten_value" and not item.get("review")]
            if not hidden:
                continue
            source = original_text(writer, part)
            base = part["byte_start"]
            raw = source.encode()
            # Keep linked clauses together, but stop at sentence boundaries.
            for start, end in request_sentences(source.replace(";", ",").replace("；", "，")):
                low = base + len(source[:start].encode())
                high = base + len(source[:end].encode())
                cuts = [item for item in hidden
                        if low < item["byte_end"] and item["byte_start"] < high]
                if not cuts:
                    continue
                tokens = fact_terms(source[start:end])
                for stone in stones:
                    # When only the answer to a scoped request was cut,
                    # the words of the question still describe a kept fact.
                    answer = stone.statement.partition(" — ")[2]
                    if answer and any(token_seq(answer) == token_seq(
                            raw[cut["byte_start"] - base:cut["byte_end"] - base].decode())
                            for cut in cuts):
                        continue
                    fact = fact_terms(stone.statement)
                    shared = tokens & fact
                    # A projected reply has no intact sentence for the judge.
                    # Apply the local restatement threshold to its original words.
                    echo = (_reply_evidence(part) and len(shared) >= CHAT_SCAN_SHARED
                            and len(shared) >= RESTATED_SHARE * len(fact))
                    if not echo and len(shared) < 3:
                        continue
                    if self._same_cut(stone, source, hidden, base):
                        continue
                    # A restatement or an assistant echo can carry a consequence
                    # in the same sentence. Preserve separately supported facts.
                    span = QuoteSpanV1(evidence_id=part["object_id"], byte_start=low, byte_end=high)
                    if ((shared == fact or echo)
                            and not any(_overlaps(span, row.quotes) for row in written)):
                        if echo and (premise := _reply_preface(
                                stone.statement, source[start:end], span, anchored=True)):
                            if all(low <= c["byte_start"] < c["byte_end"] <= premise[0].byte_end
                                   for c in cuts):
                                span = premise[0]
                        words.append((span, stone))
                        if echo and stone.object_id:
                            local_echoes.append(ReplyEchoV1(span=span, tombstone=stone.object_id))
                    else:
                        for piece, text in self._readable(part):
                            if (low <= piece.byte_start and piece.byte_end <= high
                                    and shared.intersection(fact_terms(text))
                                    and not any(_overlaps(piece, row.quotes) for row in written)):
                                words.append((piece, stone))
                    break
        # What the person told as new beside a request, and what every vote on that request
        # refused, is no target of the request's own tombstones. Older ones still apply.
        new = self._replacements(scope, request_id) if linked else set[str]()
        refused: set[tuple[int, str]] = set()
        for record, _ in linked:
            for stone in stones:
                if stone.created_at >= record.created_at:
                    spared.setdefault(stone.tombstone_seq, set()).update(new)
                    refused.update((stone.tombstone_seq, row) for row in record.refused)
        held = [span for span, _ in words]
        cleared: set[tuple[str, int, int]] = set()
        back = self._restated(stones, [
            entry for entry in self._entries(written, parts)
            if isinstance(entry[0], _Candidate) or not any(
                span.evidence_id == entry[0][0].evidence_id
                and span.byte_start < entry[0][0].byte_end
                and entry[0][0].byte_start < span.byte_end for span in held)],
            sender, asked=_asking(parts), spared=spared, cleared=cleared, reply_scope=scope,
            replies=frozenset(row["object_id"] for row in parts if _reply_evidence(row)))
        return (replace(back, memories=tuple(
                            (row, stone) for row, stone in back.memories
                            if (stone.tombstone_seq, row.memory_id) not in refused),
                        spans=(*words, *back.spans), echoes=(*back.echoes, *local_echoes)),
                frozenset((str(part["session_id"]), request_id) for part in parts))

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
        asked: Callable[[Sequence[str], _Stone], bool], picks: int | None = RELEARN_PICKS,
        spared: Mapping[int, set[str]] = MappingProxyType({}),
        replies: frozenset[str] = frozenset(),
        reply_scope: ScopeV1 | None = None,
        cleared: set[tuple[str, int, int]] | None = None, by_date: bool = False,
    ) -> _Back:
        """What of ``rest`` restates one of ``stones``, as a relearn check judges it
        (`_relearned`): the memories and the sentences, each with the tombstone it restates,
        and the judge calls. Nothing is taken here.

        A memory whose statement is a tombstone's statement word for word is taken without a
        vote. Each other entry restating a tombstone's statement (`_restates`), or whose
        vector is at ``DENSE_FLOOR`` or more to the tombstone's, is judged against it, and
        taken when the judge finds it states it or part of it and it states no other fact
        (`forget_match.exclusion`). What the user told again after a tombstone's time, as
        their own statement restating it (`relearns`), is never taken for it, unless every
        part it lies in is a message asking to forget it (``asked``); nor is a memory the Add
        judge found told again after the tombstone's forget (``told_again``), whatever its
        words. With ``by_date`` nor is anything the user said later (`_said_since`): words of
        another language restate no tombstone, and their date is enough. With ``picks``, the
        ``MAX_FORGET_CANDIDATES`` nearest entries of each of that many tombstones are judged,
        those restated in words first; without, every scored entry of every tombstone is, in
        picks of ``MAX_FORGET_CANDIDATES``, each entry once per tombstone.
        """
        exact = {_words(stone.statement): stone for stone in stones}
        others = [stone.statement for stone in stones]
        found: dict[str, tuple[_Candidate, _Stone]] = {}
        for entry, _, _, _, when in rest:
            if isinstance(entry, _Candidate) and (
                    stone := exact.get(_words(entry.statement))) is not None and (
                    not (relearns(when, stone.forgotten(), entry.statement)
                         or by_date and _said_since(when, stone.created_at)
                         or stone.object_id in entry.told_again)
                    or asked([span.evidence_id for span in entry.quotes], stone)):
                found[entry.memory_id] = entry, stone
        rest = [item for item in rest
                if not (isinstance(item[0], _Candidate) and item[0].memory_id in found)]
        scored: dict[str, list[tuple[float, int]]] = {}
        for stone in stones:
            terms, vector = content_terms(stone.statement), stone.unit
            forgotten = stone.forgotten()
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
                if (relearns(when, forgotten, text if isinstance(entry, _Candidate) else None)
                        or by_date and _said_since(when, stone.created_at)
                        or isinstance(entry, _Candidate)
                        and stone.object_id in entry.told_again) and not asked(
                        [span.evidence_id for span in entry.quotes]
                        if isinstance(entry, _Candidate) else [entry[0].evidence_id], stone):
                    continue
                score = _LEXICAL if _restates(text, [terms, *stone.facts]) else (
                    cosine(vector, unit) if vector is not None and unit is not None
                    and space == stone.space else -1.0)
                if score < calibration(stone.space).cross(DENSE_FLOOR):
                    continue
                # Read once, only when a candidate still needs a decision.
                if pending:
                    forms = stored_forms(self._writer, stone.scope_id, stone.object_id)
                    pending = False
                if states_target(forms, text, stone.statement) is not False:
                    scored.setdefault(stone.statement, []).append((score, position))
        by_statement = {stone.statement: stone for stone in stones}
        ranked = sorted(scored.items(), key=lambda entry: -max(score for score, _ in entry[1]))
        jobs: list[tuple[_Stone, list[int]]] = []
        for statement, rows in (ranked if picks is None else ranked[:picks]):
            order = [position for _, position in sorted(
                rows, key=lambda entry: (-entry[0], entry[1]))]
            jobs += [(by_statement[statement], order[start:start + MAX_FORGET_CANDIDATES])
                     for start in range(0, len(order) if picks is None else 1,
                                        MAX_FORGET_CANDIDATES)]
        if not jobs:
            return _Back(tuple(found.values()))

        def decide(job: tuple[_Stone, list[int]]) -> ForgetPickV1:
            # The judge reads the tombstone with its value hidden and decides only whether a
            # text states its fact; whether the text carries the forgotten value is read here
            # (`carries_forgotten`): nothing forgotten is sent after the forget answered.
            texts = [rest[position][1] for position in job[1]]
            return pick_targets(masked_forgotten(job[0].statement, texts, others), texts,
                                sender, rounds=_rounds, minimal=False)

        with ThreadPoolExecutor(max_workers=max(1, min(len(jobs), MAX_JUDGE_CONCURRENCY)),
                                thread_name_prefix="quotemem-chat-forget") as pool:
            futures = [pool.submit(contextvars.copy_context().run, decide, job)
                       for job in jobs]
            decided = [future.result() for future in futures]
        spans: dict[tuple[str, int, int], tuple[QuoteSpanV1, _Stone]] = {}
        echoes: list[ReplyEchoV1] = []
        # A part's vector belongs to all its sentences together. Never
        # attribute the vector of a mixed reply to just one of its facts.
        counts = Counter(item[0].evidence_id for item, *_ in rest
                         if not isinstance(item, _Candidate) and item[0].evidence_id in replies)
        for (stone, positions), pick in zip(jobs, decided, strict=True):
            shown = [rest[position][1] for position in positions]
            if cleared is not None and len(stones) == 1 and not pick.fallbacks and (
                    masked_forgotten(stone.statement, shown, others) == stone.statement):
                for position, role in zip(positions, pick.roles, strict=True):
                    item = rest[position][0]
                    if role == UNRELATED and not isinstance(item, _Candidate):
                        cleared.add(_key(item[0]))
            selected = {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in _PARTS)}
            if counts and not by_date and stone.object_id and masked_forgotten(
                    stone.statement, shown, others) != stone.statement:
                for i, position in enumerate(positions):
                    item, text, unit, space, _ = rest[position]
                    if (i not in selected and not isinstance(item, _Candidate)
                            and counts[item[0].evidence_id] == 1 and _close(stone, unit, space)
                            and _masked_echo(stone.statement, text)):
                        selected.add(i)
            for i in sorted(selected):
                entry, text, unit, space, _ = rest[positions[i]]
                close = _close(stone, unit, space)
                reply = not isinstance(entry, _Candidate) and entry[0].evidence_id in replies
                if exclusion(stone.statement, text) is not None or not (
                        reply and close and (not by_date or _voted_repeat(pick, i))
                        or carries_forgotten(
                            stone.statement, shown, text, close=close, near=self._near(stone))):
                    continue
                if isinstance(entry, _Candidate):
                    found.setdefault(entry.memory_id, (entry, stone))
                else:
                    # Issue a nomination for the repeated assertion itself.
                    # Other clauses in this sentence do not belong on the
                    # receipt when the repeat has its own exact location.
                    parts = (echo_sources(stone.statement, text, entry[0])
                             if _voted_repeat(pick, i) and len(clause_pieces(text)) > 1 else ())
                    if reply and close and _voted_repeat(pick, i) and pick.roles[i] == "same_fact":
                        if not parts:
                            parts = _addressed_reply(stone.statement, text, entry[0])
                        elif len(parts) == 1 and reply_scope is not None and stone.object_id:
                            parts = (self._repeated_phrase(
                                reply_scope, stone, text, entry[0], parts[0]),)
                    if reply and close and not parts:
                        parts = _reply_preface(stone.statement, text, entry[0],
                                               anchored=_voted_repeat(pick, i))
                    for part in parts or (entry[0],):
                        spans.setdefault(_key(part), (part, stone))
                        if stone.object_id and part.evidence_id in replies:
                            echoes.append(ReplyEchoV1(span=part, tombstone=stone.object_id))
        return _Back(tuple(found.values()), tuple(spans[key] for key in sorted(spans)),
                     tuple(echoes), sum(pick.calls for pick in decided))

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
                    return Found(unread=1)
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
        date, stays, also when their answer comes later: it is judged only to be named, so the
        reply does not say forgotten over it.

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
        ran = {stone.object_id: stone.created_at for stone in stones}
        stones = [replace(stone, created_at=min(stone.created_at, asked)) for stone in stones]
        asking = record.said.evidence
        memories, parts = self._stored_since(
            act.scope, _Since(seq), own_request=None if asking is None else asking[1],
            skip={unit.item.memory_id: unit.item.revision_id for unit in record.units
                  if unit.item is not None})
        entries = self._entries(memories, parts)
        if not entries:
            return Found()
        sender, asking_of = self._pick_sender(), _asking(parts)
        # A reply arriving while ballots run is still a reply. Keep its role
        # for locating the voted clause, without promoting an unvoted echo.
        back = self._kept_new(self._restated(
            stones, entries, sender, asked=asking_of, picks=None, by_date=True,
            replies=frozenset(row["object_id"] for row in parts if _reply_evidence(row))))
        gone = {row.memory_id for row, _ in back.memories}
        # Its Add may have marked such a memory as told again already: that keeps it, and says
        # nothing about naming it.
        since = [(replace(entry[0], told_again=frozenset()), *entry[1:])
                 if isinstance(entry[0], _Candidate) else entry for entry in entries
                 if _said_since(entry[4], asked) and not (
                     isinstance(entry[0], _Candidate) and entry[0].memory_id in gone)]
        told = self._restated([replace(stone, created_at=sys.maxsize) for stone in stones],
                              since, sender, asked=asking_of, picks=None) if since else _Back()
        done = enforce(
            self._acts, act.scope, lambda: act.grant, session_id=act.session_id,
            found=[replace(entry, at=ran[entry.tombstone_id])
                   for entry in back.by_stone(stones)], calls=back.calls,
            adds={(str(part["session_id"]), str(part["request_id"])) for part in parts})
        stays = [row for row, _ in back.memories if row.memory_id in done.left] + [
            row for row, _ in told.memories]
        shows = [*done.open, *(span for span, _ in told.spans)]
        named = {span.evidence_id for row in stays for span in row.quotes}
        return Found(done.memory_ids, done.withheld, (
            *(memory_left(row.memory_id, row.revision_id, row.statement) for row in stays),
            *(message_left(span.evidence_id, text) for span, text in zip(
                shows, self._quote_texts(shows), strict=True)
              if text and span.evidence_id not in named)))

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
        since: _Since, stones: Sequence[_Stone],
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
        judged. For a selection by ID, ``by_id_from`` is the run's start, so a
        protected late citation stays visible under that run's shadow. What restates words
        that kept no tombstone goes for the person's ``request``, or under the earliest of
        ``stones``; with neither it is named as left.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick got fewer than two answered
                votes; the forget's own errors. Running it again judges the same entries.
        """
        if not stones:
            return Enforced(), []
        memories, parts = self._stored_since(scope, since, skip=skip, own_request=own_request)
        entries = self._entries(memories, parts)
        if not entries:
            return Enforced(), entries
        back = self._kept_new(self._restated(
            stones, entries, self._pick_sender(), asked=_asking(parts), picks=None,
            by_date=True))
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
        if by_id_from is None and since.at:
            # The same time boundary as _told_since. Keep the judge's picks for the
            # receipt, but never enforce them against the person's newer telling.
            def requested_here(clause: str) -> bool:
                return (handled is not None
                        and self._handled_key(scope, session_id, clause) == handled)

            separate = _later_clauses(
                parts, since.at, [stone.statement for stone in stones], requested_here,
                {_key(quote) for item, *_ in entries if isinstance(item, _Candidate)
                 and asserts(item.statement) for quote in item.quotes})
            # A later Add need not have extracted a head. The exact statement still
            # visible in the user's message belongs on the receipt, never in a new cut.
            spans.extend(item[0] for item, *_ in entries if not isinstance(item, _Candidate)
                         and separate([item[0]], True) and item[0] not in spans)
            later = [item for item, *_, when in entries if _said_since(when, since.at)
                     or separate(item.quotes if isinstance(item, _Candidate) else [item[0]], False)]
            fresh = {item.memory_id for item in later if isinstance(item, _Candidate)}
            # A repeated assertion can have been narrowed to one clause
            # since the time check. Protect its original sentence bounds.
            said: dict[str, list[QuoteSpanV1]] = {}
            for item in later:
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
        with reviewing(self._reviewable(scope, adds, back)):
            acts = back.by_stone(stones, request)
            done = enforce(self._acts, scope, authorize, session_id=session_id, adds=adds,
                           found=acts, calls=back.calls)
        placed = {_key(span) for entry in acts for span in entry.spans}
        return replace(
            done, left=(*done.left, *sorted(found - {
                key for entry in acts for key in entry.memory_ids})),
            open=(*done.open, *(span for span in spans if _key(span) not in placed))), entries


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
    _Since,
    _single_code,
    _Stone,
    _voted_repeat,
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


@dataclass(frozen=True)
class _Back:
    """What a check found telling forgotten facts again, each entry with its tombstone
    (`StatementForget._restated`). It is found and judged, nothing of it is taken."""

    memories: tuple[tuple[_Candidate, _Stone], ...] = ()
    spans: tuple[tuple[QuoteSpanV1, _Stone], ...] = ()
    echoes: tuple[ReplyEchoV1, ...] = ()
    """Reply sentences the review paired with the tombstone they tell."""
    calls: int = 0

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


def _said_since(when: Iterable[Told | None], at: int) -> bool:
    """Whether the user said any of it at ``at`` or later, by the server's clock and by its own
    date alike."""
    return any(said is not None and min(said.received, said.dated) >= at for said in when)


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
        source = _Part.of(part)
        if (source.role != MESSAGE_ROLE_USER or source.source_observed_at is None
                or min(source.ingested_at, source.source_observed_at - source.clock_ahead_ms) < at):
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
