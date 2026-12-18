"""The last look before a request may be called forgotten.

`look_before` keeps what only the store before the write can tell, and `last_look` reads every
readable surface once more after it: memories and their earlier versions, labels, values,
links and messages (`forget_outcome.check_outcome`, the check a confirmation gets), the
correction that still says an ended value, and the forget kernel's own verdict. The person's
asked words in other messages have a step of their own (``forget_messages``). Both only report;
nothing is taken, hidden or written here.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

from quotemem.core.forget_outcome import EVIDENCE, Finding, Observed, Reading, judge_outcome
from quotemem.core.forget_parts import Wish
from quotemem.core.forget_reword import denied_list
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import token_contained, token_spans
from quotemem.forget.seams import OutcomeRow
from quotemem.forget.units import cites_cut, lost_words
from quotemem.forget_kernel.api import Surface
from quotemem.ingestion.early_parts import known_early
from quotemem.ingestion.extraction_stage import withdrawn_memories
from quotemem.service import forget_hooks
from quotemem.service.forget_after import (
    STILL_MENTIONS,
    CarriedOut,
    Found,
    memory_left,
    message_left,
)
from quotemem.service.forget_core import asked_words
from quotemem.service.forget_messages import MESSAGE, taken_facts
from quotemem.service.forget_outcome import (
    Before,
    SharedCitation,
    check_outcome,
    from_selection,
    shared_citations,
    still_joined,
)
from quotemem.service.forget_sequence import WriterStore, prepare_facts, previous_parts
from quotemem.service.forget_who import NOBODY, Asked, names_left, who_was_asked
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EvidenceRows

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.service.forget_statement import StatementForget, _Candidate

_UNCHECKED = "unchecked"
_MESSAGES = frozenset({EVIDENCE, Surface.SEARCH_STATE.value})
"""A search shows a memory or a message under its own id."""


@dataclass(frozen=True, slots=True)
class SeenBefore:
    """What the last look needs from the store as it was before the write."""

    ended: Mapping[str, frozenset[str]] = field(
        default_factory=lambda: MappingProxyType({}), repr=False)
    """The old and the new value of a correction, by the rows that say them."""
    quotes: tuple[str, ...] = field(default=(), repr=False)
    """The person's own words for each memory that goes whole."""
    selection: Before = field(default_factory=Before.empty, repr=False)
    """The memories that go whole, each with its bearer, as a confirmation binds them."""
    who: Asked = NOBODY
    """Whom the request is about, by everything the store records of them."""
    cuts: tuple[str, ...] = field(default=(), repr=False)
    """The original wording of the details being removed from citations."""
    originals: tuple[tuple[QuoteSpanV1, str], ...] = field(default=(), repr=False)
    """The positions of the quoted clauses that go whole."""
    links: tuple[SharedCitation, ...] = ()
    """The nested naming quotes of an association the request takes."""


def _plan_ref(act: CarriedOut) -> str:
    return f"request:{act.record.id}"


def look_before(forget: StatementForget, act: CarriedOut) -> SeenBefore:
    """Read what a person's request is about to change. An administrator's act has routes that
    check it themselves."""
    record = act.record
    if record.admin_kind is not None:
        return SeenBefore()
    words = asked_words(record)
    going = [unit for unit in record.units if unit.n in act.taken]
    if forget_hooks.wants_facts():
        forget_hooks.prepared(prepare_facts(
            forget._writer, act.scope, clock=forget._clock, route="in_chat",
            plan_ref=_plan_ref(act), read_seq=forget._commit_seq(),
            take=[(unit.item.memory_id, unit.item.revision_id) for unit in going
                  if unit.item is not None and unit.item.part == "whole"],
            withheld=[span for unit in going for span in unit.sources],
            # What the votes or the person left is kept, and so is every name it needs.
            kept=sorted({unit.row for unit in record.units if unit.item is not None}
                        - {unit.row for unit in going}), requests=words, value_requests=words))
    ended: dict[str, frozenset[str]] = {}
    for text in words:
        for key, values in forget.ended_values(act.scope, text).items():
            ended[key] = ended.get(key, frozenset[str]()) | values
    whole = list(dict.fromkeys(
        unit.item.memory_id for unit in going
        if unit.item is not None and unit.item.part == "whole"))
    originals = tuple((span, text) for unit in going
                      if unit.item is not None and unit.item.part == "whole"
                      for span, text in zip(unit.sources, forget._quote_texts(unit.sources),
                                            strict=True) if text.strip())
    return SeenBefore(ended, tuple(dict.fromkeys(text for _, text in originals)),
        from_selection(forget._writer, act.scope, _plan_ref(act), whole,
                       clock=forget._clock, chat=True) if whole else Before.empty(),
        who_was_asked(forget, act.scope, record, act.taken),
        tuple(text for unit in going if unit.after
              for text in forget._quote_texts(unit.sources) if text.strip()), originals,
        shared_citations(act.scope, forget._candidate_rows.heads, record.units, set(whole)))


def _named(remains: Iterable[Finding], memories: Mapping[str, str]) -> Iterable[OutcomeRow]:
    """Each finding by its ids: a memory by its own, any other row by its surface."""
    for row in remains:
        memory_id = memories.get(row.row_ref, "")
        yield OutcomeRow(
            0, memory_id, row.row_ref, "whole" if memory_id
            else MESSAGE if row.surface in _MESSAGES else row.surface, reason=STILL_MENTIONS,
            message=row.row_ref if not memory_id and row.surface in _MESSAGES else None)


def _declined(act: CarriedOut) -> frozenset[str]:
    """What the person was shown and did not pick: it stays by that choice, with its words."""
    record = act.record
    if record.answer is None or record.question is None:
        return frozenset()
    shown = {number for line in record.question.shown for number in line}
    return frozenset(unit.row for unit in record.units if unit.n in shown) - {
        unit.row for unit in record.units if unit.n in act.taken}


def _answer_left(forget: StatementForget, act: CarriedOut,
                 cuts: tuple[str, ...]) -> tuple[OutcomeRow, ...]:
    """A reply to a clarification still shows the detail when the next request repeats
    the entire reply and the original citation lost those same words."""
    asking = act.record.said.evidence
    if not cuts or asking is None or asking[0] != act.session_id:
        return ()
    store = WriterStore(forget._writer, forget._clock)
    reply = previous_parts(store, act.scope, act.session_id, asking[1], stored=True)
    if len(reply) != 1:
        return ()
    part = reply[0]
    if (part["state"] != "active" or part["withheld_spans"] or part["speaker_entity"] is not None
            or part.get("source_participant") is not None):
        return ()
    text = str(part["text"]).strip()
    if not any(token_contained(text, words) for words in asked_words(act.record)) or not any(
            token_contained(text, cut) for cut in cuts):
        return ()
    prior = previous_parts(store, act.scope, act.session_id, str(part["request_id"]), stored=True)
    if not prior:
        return ()
    with forget._writer.mutex:
        _, entry = forget._add_report_entry(act.scope, str(prior[0]["request_id"]))
    if entry is None or not any(row.status == "which_one" for row in entry.requests):
        return ()
    return (message_left(str(part["object_id"]), text),)


def _denied_left(forget: StatementForget, act: CarriedOut,
                 standing: Iterable[_Candidate]) -> Iterable[OutcomeRow]:
    """A memory the request's own message made that denies several things, one of them asked
    for: it stays, as no part of such a list can go alone, and is named."""
    asking = act.record.said.evidence
    said = asked_words(act.record)
    listed = [(row, denied) for row in standing
              if (denied := denied_list(row.statement)) is not None and denied.asked_of(said)]
    if not listed or asking is None or asking[0] != act.session_id:
        return
    writer = forget._writer
    with writer.write_scope():
        txn = TxnRows(writer, act.scope.scope_kind, act.scope.scope_id, 0, forget._clock(), "")
        own = {str(part["object_id"]) for part in txn.pages(EvidenceRows(
            scope_kind=act.scope.scope_kind, scope_id=act.scope.scope_id,
            session_id=asking[0], request_id=asking[1]))}
    for row, _ in listed:
        if any(quote.evidence_id in own for quote in row.quotes):
            yield memory_left(row.memory_id, row.revision_id, row.statement)


def _supplied(earlier: str, kept: str, statement: str, asked: tuple[str, ...]) -> bool:
    """The statement supplies the end of the preceding clause in place of a reference.
    Require the same description verbatim in the request, beyond the kept quote's words."""
    from quotemem.service.forget_statement import CHAT_SCAN_SHARED

    own = content_terms(kept)
    for _, start, _ in reversed(token_spans(earlier, original=True)):
        phrase = earlier[start:]
        if not token_contained(phrase, statement) or not any(
                token_contained(phrase, text) for text in asked):
            return False
        if len(content_terms(phrase) - own) >= CHAT_SCAN_SHARED:
            return True
    return False


def _unoffered_detail(forget: StatementForget, act: CarriedOut, before: SeenBefore,
                      standing: Iterable[_Candidate]) -> Iterable[OutcomeRow]:
    """Read back statements nobody voted on, by the same citation or its next clause."""
    units = act.record.units
    seen = {unit.row for unit in units}
    words = asked_words(act.record)
    edits = [(unit, lost_words(unit.now, unit.after)) for unit in units
             if unit.n in act.taken and unit.now and unit.after]
    for row in standing:
        if row.memory_id in seen or row.other_only:
            continue
        if any(token_contained(detail, row.statement)
               and not token_contained(detail, edit.after or "")
               and cites_cut(edit.sources, row.quotes)
               for edit, detail in edits):
            yield memory_left(row.memory_id, row.revision_id, row.statement)
            continue
        for span, text in before.originals:
            if not any(quote.evidence_id == span.evidence_id and quote.byte_start >= span.byte_end
                       for quote in row.quotes):
                continue
            kept = forget._quote_texts(row.quotes)
            if not _supplied(text, " ".join(kept), row.statement, words):
                continue
            for quote, said in zip(row.quotes, kept, strict=True):
                if (not said or quote.evidence_id != span.evidence_id
                        or quote.byte_start < span.byte_end):
                    continue
                gap = ""
                if quote.byte_start > span.byte_end:
                    between = span.model_copy(update={
                        "byte_start": span.byte_end, "byte_end": quote.byte_start})
                    gap, = forget._quote_texts([between])
                    if not gap:
                        continue
                if len(request_sentences(text + gap + said)) == 1:
                    yield memory_left(row.memory_id, row.revision_id, row.statement)
                    break
            else:
                continue
            break


def last_look(forget: StatementForget, act: CarriedOut) -> Found:
    """Everything readable that still shows what a person's request took, by its ids."""
    record, before = act.record, act.before
    # A row that only changed has no version a confirmation could bind: its old statement and
    # the codes it no longer says are looked for.
    changed, altered = taken_facts(
        [unit for unit in record.units if unit.after is not None], act.taken)
    if record.admin_kind is not None or not isinstance(before, SeenBefore):
        return Found()
    wish = Wish((*before.selection.wish.targets, *changed.targets), ())
    rows = (*before.selection.rows, *altered)
    if (early := known_early(forget._writer)) is not None:
        # Parts of a running Add and open searches are retired by their next read: now.
        early.purge(act.scope.scope_id)
    remains = list(forget.ended_remains(act.scope, before.ended))
    blocked = False
    if forget_hooks.verdict_wanted("in_chat"):
        plan_ref = _plan_ref(act)
        store = WriterStore(forget._writer, forget._clock)
        veto = forget_hooks.verdict(forget_hooks.VerdictInput(
            "in_chat", "in_chat", act.scope.scope_id, plan_ref, (),
            forget_hooks.facts_of(plan_ref), store=store), True)
        blocked = not veto.clear and not veto.remains
        remains += veto.remains
    found = [Finding(row.surface, row.row_ref, row.kind, row.count, row.part_id)
             for row in remains]
    stated = check_outcome(
        forget._writer, act.scope, wish, rows, applied=True, clock=forget._clock,
    ).remains if rows else ()
    # An overview the forget withdrew is given out by no read: it neither still tells the fact
    # nor keeps a message's words for itself.
    withdrawn = withdrawn_memories(forget._writer, act.scope.scope_id)
    everything = forget._all_memories(act.scope, past=True)
    standing = [row for row in everything if row.memory_id not in withdrawn]
    silent = {key for row in everything if row.memory_id in withdrawn
              for key in (row.memory_id, row.revision_id)} | withdrawn
    declined = _declined(act)
    theirs = {quote.evidence_id for row in standing if row.memory_id in declined
              for quote in row.quotes}
    # A name the person gave to somebody they did not pick is readable there by their choice.
    found = [row for row in found if row.row_ref not in theirs]
    found += stated

    def kept(ref: str) -> bool:
        # What a standing memory quotes of a message belongs to that memory: the votes left it.
        pieces = [Reading(EVIDENCE, ref, text, byte_start=quote.byte_start)
                  for row in standing for quote in row.quotes if quote.evidence_id == ref
                  for text in forget._quote_texts([quote])]
        return bool(pieces) and any(row.surface == EVIDENCE for row in judge_outcome(
            wish, rows, Observed(True, tuple(pieces))).remains)

    told = [row for row in dict.fromkeys(found)
            if row.kind != _UNCHECKED and row.row_ref not in silent
            and not (row.surface == EVIDENCE and rows and kept(row.row_ref))]
    unread = sum(row.kind == _UNCHECKED for row in found) + blocked
    memories = {key: row.memory_id for row in standing for key in (row.memory_id, row.revision_id)}
    others = _unoffered_detail(forget, act, before, standing)
    answers = _answer_left(forget, act, before.cuts)
    joined = still_joined(
        act.scope, forget._candidate_rows.heads, before.links, forget._quote_texts)
    names = names_left(forget, act.scope, before.who)
    denied = _denied_left(forget, act, standing)
    return Found(left=tuple(row for row in (*_named(told, memories), *answers, *others, *denied, *(
        message_left(ref, text) for ref, text in joined.items()), *(
        row for row in names.left if row.message not in theirs and not (
            row.change == MESSAGE and row.revision_id in theirs)))
        if row.memory_id not in declined), unread=unread,
                 matches=names.matches)
