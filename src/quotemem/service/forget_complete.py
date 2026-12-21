"""Find copies of each requested value, independently of the planner that found it.

A hit locates a possible change. Only the normal decision and admission paths can
authorize it. Read back the actual readable bytes again after admission.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched, zip_longest
from typing import TYPE_CHECKING, Any, Final

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import VOTE_ASKED, VOTE_NOT_ASKED, VOTE_PART
from quotemem.core.forget_left import mail_domains, taken_codes, user_verb
from quotemem.core.forget_reword import (
    code_spans,
    contrast_tail,
    is_code,
    leaves_assignment,
    value_pattern,
)
from quotemem.core.recall_agent import request_sentences
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import statement_digest, token_contained, token_seq
from quotemem.forget.coverage import Readings, planned_sources
from quotemem.forget.effect import MAX_EFFECTS, Effect
from quotemem.forget.guard import contrast_cut
from quotemem.forget.request_record import MAX_UNITS, REWORD, SENTENCE_ONLY, WHOLE, UnitV1
from quotemem.forget.units import effect_key, effects, lost_words, subtract_spans
from quotemem.forget_kernel.api import Surface
from quotemem.forget_kernel.surfaces import ReadableEvidenceState, Row, StoreSurfaces, message_rows
from quotemem.forget_kernel.views import BARRIER, View, apply, fold, fold_mapped, numeric_cover
from quotemem.service.forget_after import Found, memory_left, message_left
from quotemem.service.forget_evidence import scanned_parts
from quotemem.service.forget_parts import meets
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EvidenceRows
from quotemem.store.withheld_bytes import original_rows

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.forget.request_record import EffectAnswer, ForgetRequestV1
    from quotemem.forget.seams import OutcomeRow
    from quotemem.forget.units import CandidateRow
    from quotemem.service.forget_told import Reach
    from quotemem.store.writer import Writer


_ROUNDS: Final = 3
_PAGES: Final = 4
type Answers = Mapping[str, tuple[EffectAnswer, ...]]
type Judge = Callable[[Sequence[Effect]], Answers]
type Nearby = Callable[[ScopeV1, Sequence[str]], tuple[Sequence[str], Sequence[QuoteSpanV1], int]]


@dataclass(frozen=True, slots=True)
class Occurrence:
    """An exact interval in the original text, with the target that led to it."""

    target: str = field(repr=False)
    start: int
    end: int

    def sources(self, row: Row) -> tuple[QuoteSpanV1, ...]:
        """Map a match across contiguous parts, never across a gap or a withheld byte."""
        if BARRIER in row.text[self.start:self.end]:
            return ()
        spans: list[QuoteSpanV1] = []
        for i, (offset, ref) in enumerate(row.parts):
            stop = row.parts[i + 1][0] if i + 1 < len(row.parts) else len(row.text)
            low, high = max(self.start, offset), min(self.end, stop)
            if low >= high:
                continue
            start = row.byte_starts[i] + len(row.text[offset:low].encode())
            if spans and start != spans[-1].byte_end:
                return ()
            spans.append(QuoteSpanV1(evidence_id=ref, byte_start=start,
                                     byte_end=start + len(row.text[low:high].encode())))
        return tuple(spans)


def _equivalents(text: str, target: str) -> Iterator[tuple[int, int]]:
    """Whole dates and quantities, and alternate written forms of a Han value."""
    if any(c.isdecimal() for c in target):
        values, whole = numeric_cover(target)
        if whole and values:
            view, = apply(text, (View.NUMERIC,))
            for match in value_pattern(max(values, key=len)).finditer(view.text):
                start, end = view.raw_span(*match.span())
                raw = text[start:end]
                if BARRIER not in raw and numeric_cover(raw) == (values, True):
                    yield start, end
    if not target.isascii():
        han, = apply(text, (View.HANFOLD,))
        wanted, = apply(target, (View.HANFOLD,))
        for match in value_pattern(wanted.text).finditer(han.text):
            start, end = han.raw_span(*match.span())
            actual, = apply(text[start:end], (View.HANFOLD,))
            if BARRIER not in actual.text and actual.text == wanted.text:
                yield start, end


def occurrences(text: str, targets: Iterable[str]) -> Iterator[Occurrence]:
    """Whole values, preserving the original character ranges through Unicode folding."""
    view = fold_mapped(text)
    domains = mail_domains(text) if "@" in text else []
    for target in targets:
        value = fold(target).strip()
        if not value or BARRIER in value or not token_seq(value):
            continue
        code = is_code(target)
        places: list[tuple[int, int]]
        if code:
            places = code_spans(target, view.text)
        else:
            pattern = value_pattern(value)
            places = []
            at = 0
            while match := pattern.search(view.text, at):
                places.append(match.span())
                at = match.start() + 1
        found: set[tuple[int, int]] = set()
        for low, high in places:
            start, end = view.raw_span(low, high)
            if BARRIER in text[start:end]:
                continue
            # A normalization can expand one character to several. No partial match
            # may take the whole original character.
            if fold(text[start:end]) != view.text[low:high]:
                continue
            if not code and token_seq(value) and not token_contained(
                    value, view.text[max(0, low - 1):high + 1]):
                continue
            found.add((start, end))
        if not code or not value.isdecimal():
            found.update(_equivalents(text, value))
        for start, end in sorted(found):
            # A mailbox handle and the same characters in a host name identify
            # different things. A full address still matches its entire extent.
            if not any(low < start < high for low, high in domains):
                yield Occurrence(target, start, end)


def _eligible(
    parts: Iterable[dict[str, Any]], record: ForgetRequestV1, reach: Reach | None,
    now: int,
) -> Iterator[dict[str, Any]]:
    """Clip to this request's time boundary before joining parts of each message."""
    for part in parts:
        if part["state"] not in tuple(ReadableEvidenceState) or (
                part.get("expires_at") is not None and part["expires_at"] <= now):
            continue
        ref = part["object_id"]
        if reach is not None:
            if ref not in reach.replies:
                earlier = reach.part(part)
                if earlier is None:
                    continue
                part = earlier
            hidden = [(low, high) for key, low, high in reach.commands if key == ref]
        else:
            if (record.said.received_seq and part["role"] == MESSAGE_ROLE_USER
                    and part["ingested_commit_seq"] > record.said.received_seq):
                continue
            hidden = []
        if (part["session_id"], part["request_id"], part["ordinal"]) == record.said.evidence:
            if not record.asked:
                continue
            hidden.extend(record.in_message(record.asked))
            if record.told:
                hidden.extend(record.in_message((record.told,)))
        if hidden:
            part = {**part, "withheld_spans": [*(part.get("withheld_spans") or ()), *(
                {"byte_start": low, "byte_end": high} for low, high in hidden)]}
        yield part


@dataclass(frozen=True, slots=True)
class ScopeReader:
    """Fresh scope inventory for planning and for the independent receipt check."""

    writer: Writer
    clock: Callable[[], int]
    reach: Reach | None = None
    after: int | None = None

    def messages(self, scope: ScopeV1, record: ForgetRequestV1) -> tuple[Row, ...]:
        """Every original turn, including assistant replies and older imports."""
        now = self.clock()
        with self.writer.write_scope():
            txn = TxnRows(self.writer, scope.scope_kind, scope.scope_id, 0, now, "")
            query = EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
            parts = scanned_parts(self.writer, scope.scope_kind, scope.scope_id,
                                  original_rows(self.writer, txn.pages(query)))
            eligible = _eligible(parts, record, self.reach, now)
            return tuple(message_rows(part for part in eligible if self.after is None
                                      or part["ingested_commit_seq"] > self.after))

    def fresh(self, key: str, history: Mapping[str, Sequence[Row]]) -> bool:
        """Respect an earlier read of this same request, including what it left alone."""
        return self.after is None or any(
            row.row_seq > self.after for row in history.get(key, ()))

    def history(self, scope: ScopeV1) -> dict[str, list[Row]]:
        """Include readable earlier versions, even when the head no longer says the value."""
        from quotemem.service.forget_sequence import WriterStore

        found: dict[str, list[Row]] = {}
        with self.writer.write_scope():
            surfaces = StoreSurfaces(WriterStore(self.writer, self.clock))
            versions: list[Row] = []
            for row in surfaces.memories(scope.scope_kind, scope.scope_id):
                if row.surface == Surface.REVISION:
                    versions.append(row)
                elif row.surface == Surface.MEMORY_HEAD:
                    found[row.row_ref] = [row]
            revisions = self.writer.get_rows("revision", [row.row_ref for row in versions])
            for row, revision in zip(versions, revisions, strict=True):
                if revision is not None:
                    found.setdefault(revision["memory_id"], []).append(row)
        return found

    def remaining(
        self, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
        taken: Collection[int], pool: Sequence[CandidateRow],
    ) -> Found:
        """Check the actual post-image. A changed head or a shared citation can still tell it."""
        if not phrases or record.admin_kind is not None:
            return Found()
        selected = [unit for unit in record.units if unit.n in taken]
        values = probes(phrases, selected)
        skipped = {unit.row for unit in record.units if record.answer and record.question
                   and not record.question.preview and unit.n not in taken
                   and any(unit.n in line for line in record.question.shown)}
        skipped -= {unit.row for unit in selected}
        declined = tuple(span for unit in record.units if unit.row in skipped
                         for span in unit.sources)
        # A value learned from one assertion is not a free-standing target.
        # A different bearer can have the same name. An independently refused
        # assertion still gets the literal scan, including its cited bytes.
        refused = {unit.row for unit in record.units if unit.item is not None
                   and unit.change == WHOLE and _agreed(unit.votes, VOTE_NOT_ASKED)}
        refused -= {unit.row for unit in selected}
        other = tuple(span for row in pool if row.memory_id in refused for span in row.quotes)
        # A completed negative read is not a partial removal. Keep its
        # evidence visible in the receipt. Another occurrence, even in the
        # same turn, still needs an independent decision.
        negative = tuple(s for u in record.units for s in u.sources) if (
            not taken and not record.answer and not record.unread and len(phrases) == 1
            and len(record.named) == 1 and all(
                len(u.votes) in (2, 4) and set(u.votes) == {VOTE_NOT_ASKED}
                for u in record.units)) else ()
        history = self.history(scope)
        left: list[OutcomeRow] = []
        for row in pool:
            if (row.memory_id in skipped or not row.readable
                    or not self.fresh(row.memory_id, history)):
                continue
            if record.said.received_seq and row.received_seq and (
                    row.received_seq > record.said.received_seq):
                continue
            wanted = phrases if row.memory_id in refused else values
            if any(occurrences(memory_text(row, history), wanted)):
                left.append(memory_left(row.memory_id, row.revision_id, ""))
        # A summary has a readable head but no ordinary row operation. Check it
        # after the summary owner has run, without inventing authority over it.
        ordinary = {row.memory_id for row in pool}
        if self.reach is None:
            for key, versions in history.items():
                if key in ordinary or key in skipped or not self.fresh(key, history):
                    continue
                if not any(any(occurrences(row.text, values)) for row in versions
                           if not record.said.received_seq
                           or row.row_seq <= record.said.received_seq):
                    continue
                item = self.writer.get_row("item", key)
                if item is not None:
                    left.append(memory_left(key, item["current_revision_id"], ""))
        for message in self.messages(scope, record):
            ruled_out: OutcomeRow | None = None
            for hit in _message_hits(message, values, phrases, selected):
                if ((matches := hit.sources(message)) and not _covered(matches, declined)
                        and (hit.target in phrases or hit.target not in values
                             or not _covered(matches, other))):
                    witness = message_left(matches[0].evidence_id, "")
                    if negative and _covered(matches, negative) and any(
                            low <= hit.start and hit.end <= high
                            and token_seq(message.text[low:high]) == token_seq(hit.target)
                            for low, high in _contexts(message)):
                        ruled_out = replace(witness, reason=VOTE_NOT_ASKED)
                        continue
                    left.append(witness)
                    break
            else:
                if ruled_out:
                    left.append(ruled_out)
        return Found(left=tuple(left[:MAX_UNITS]), unread=max(0, len(left) - MAX_UNITS))


def memory_text(row: CandidateRow, history: Mapping[str, Sequence[Row]]) -> str:
    """Separate fields with a barrier, including names and indexed keywords."""
    versions = history.get(row.memory_id, ())
    if any(version.surface == Surface.MEMORY_HEAD for version in versions):
        return BARRIER.join(version.text for version in versions)
    return BARRIER.join((row.statement, *row.names, *row.labels, *row.keywords,
                         *(earlier.text for earlier in versions)))


def probes(phrases: Sequence[str], agreed: Sequence[UnitV1]) -> tuple[str, ...]:
    """Search independently for each named thing and for values an agreed loss would take."""
    from quotemem.agent.secrets import secret_spans

    wanted = dict.fromkeys(phrases)
    for unit in agreed:
        if not unit.now or unit.protected or unit.now == unit.after:
            continue
        text = lost_words(unit.now, unit.after) if unit.after else unit.now
        # A source-only loss can be a sibling request's words. Its vote
        # binds those bytes alone and cannot introduce a new search subject.
        if unit.item is None and not any(token_contained(p, text) for p in phrases):
            continue
        # The private value sweep owns credentials. A code fragment split
        # from its label would send a private value to ordinary effect judges.
        if secret_spans(text):
            continue
        # An identifying name is not the target of every fact that mentions
        # its bearer. Keep the relation on the probe for a name-only rewrite.
        if unit.change == REWORD and not any(token_contained(text, p) for p in phrases):
            continue
        if text and token_seq(text):
            wanted[text] = None
        if unit.item is None or unit.change != WHOLE:
            continue
        # A field request can omit its value. A single code from the accepted
        # assertion is a lead for a separate vote on each possible echo.
        if any(token_contained(phrase, text) for phrase in phrases):
            codes = taken_codes([(text, (), "sentence")])
            if len(codes) == 1:
                wanted[codes[0]] = None
    return tuple(wanted)


@dataclass(frozen=True, slots=True)
class SourceChange:
    """One possible source loss, with the context needed to decide that exact loss."""

    sources: tuple[QuoteSpanV1, ...]
    value: str = field(repr=False)
    now: str = field(repr=False)
    after: str | None = field(repr=False)
    target: str = field(default="", repr=False)
    context: tuple[QuoteSpanV1, ...] = ()

    def unit(self, number: int) -> UnitV1:
        return UnitV1(n=number, item=None, change=SENTENCE_ONLY, now=self.value,
                      statement_digest=statement_digest(self.value), sources=self.sources,
                      exact_sources=True)


def _contexts(row: Row) -> Iterator[tuple[int, int]]:
    """Never send text across a redaction or a missing part."""
    start = 0
    for index, (offset, _) in enumerate(row.parts):
        stop = row.parts[index + 1][0] if index + 1 < len(row.parts) else len(row.text)
        if index and row.byte_starts[index] != row.byte_starts[index - 1] + len(
                row.text[row.parts[index - 1][0]:offset].encode()):
            for low, high in request_sentences(row.text[start:offset]):
                yield start + low, start + high
            start = offset
        for at in range(offset, stop):
            if row.text[at] == BARRIER:
                for low, high in request_sentences(row.text[start:at]):
                    yield start + low, start + high
                start = at + 1
    for low, high in request_sentences(row.text[start:]):
        yield start + low, start + high


def _message_hits(
    row: Row, values: Sequence[str], phrases: Sequence[str], agreed: Sequence[UnitV1],
) -> Iterator[Occurrence]:
    """A correction can repeat a prior value without repeating its old predicate."""
    yield from occurrences(row.text, values)
    prior = [unit.now for unit in agreed if unit.item and unit.now
             and unit.change == WHOLE and not unit.protected]
    if not prior:
        return
    for low, high in _contexts(row):
        sentence = row.text[low:high]
        tail = contrast_tail(sentence)
        if not tail:
            continue
        kept, value = tail
        verb = user_verb(sentence)
        if (not verb or value in values
                or not any(token_contained(value, ask) for ask in phrases)
                or not any(token_contained(value, text) and verb == user_verb(text)
                           for text in prior)):
            continue
        # Require a byte-preserving survivor of the original contrast. A bare
        # deletion of the old value would leave a dangling negation.
        if (sentence.startswith(kept[:-1]) and sentence.endswith(kept[-1:])
                and contrast_cut(sentence, kept)):
            yield Occurrence(value, low + len(kept) - 1, high - 1)


def _source_changes(
    messages: Sequence[Row], wanted: Sequence[str], near: Collection[QuoteSpanV1],
    phrases: Sequence[str], agreed: Sequence[UnitV1],
) -> Iterator[SourceChange]:
    """Locate the smallest exact loss. Retrieval may nominate a sentence, never a whole turn."""
    for row in messages:
        hits = sorted(_message_hits(row, wanted, phrases, agreed),
                      key=lambda hit: (hit.start, -hit.end))
        if not hits and not near:
            continue
        for low, high in _contexts(row):
            context = row.text[low:high]
            inside = [hit for hit in hits if low <= hit.start and hit.end <= high]
            if not inside and near:
                spans = Occurrence(context, low, high).sources(row)
                if spans and all(span in near for span in spans):
                    yield SourceChange(spans, context, context, None)
            for hit in inside:
                # A field label identifies what to find. Withholding only the
                # label leaves its value readable and breaks the sentence.
                if leaves_assignment(row.text[hit.end:high]):
                    continue
                if spans := hit.sources(row):
                    after = row.text[low:hit.start] + row.text[hit.end:high]
                    whole = Occurrence(hit.target, low, high).sources(row)
                    if whole:
                        yield SourceChange(spans, row.text[hit.start:hit.end], context,
                                           after or None, hit.target, whole)


def _fair[T](by_target: Mapping[str, Sequence[T]]) -> Iterator[T]:
    """Give each target one place before any target receives a second one."""
    for group in zip_longest(*by_target.values()):
        yield from (value for value in group if value is not None)


def _key(span: QuoteSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


@dataclass(frozen=True, slots=True)
class Supplement:
    """New proposals and their original, contextual ballots, before the guard."""

    units: tuple[UnitV1, ...] = ()
    shown: tuple[Effect, ...] = ()
    answers: Answers = field(default_factory=dict[str, tuple["EffectAnswer", ...]])
    unread: int = 0
    context: Mapping[str, tuple[QuoteSpanV1, ...]] = field(
        default_factory=dict[str, tuple[QuoteSpanV1, ...]])
    disputed: tuple[UnitV1, ...] = ()
    reviewed: tuple[UnitV1, ...] = ()


def _covered(
    places: Sequence[QuoteSpanV1], sources: Iterable[QuoteSpanV1],
) -> bool:
    held: dict[str, list[tuple[int, int]]] = {}
    for span in sources:
        held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    for place in places:
        low = place.byte_start
        for start, end in sorted(held.get(place.evidence_id, ())):
            if start <= low:
                low = max(low, end)
        if low < place.byte_end:
            return False
    return True


def _agreed(votes: Sequence[EffectAnswer], answer: EffectAnswer) -> bool:
    """Keep a genuine early agreement. Never ask a disputed page again."""
    return (len(votes) == 2 and votes.count(answer) == 2
            or 3 <= len(votes) <= 4 and votes.count(answer) >= 3)


def voted_citations(
    extra: Supplement, record: ForgetRequestV1, units: Sequence[UnitV1],
    rows: Mapping[str, CandidateRow], readings: Readings, going: Collection[int],
    held: Collection[str], questions: Mapping[QuoteSpanV1, Effect], clauses: Answers,
) -> Supplement:
    """Give separately requested citations a number when the memory stays.

    The primary row judgment locates the subject. Only an independent
    clause judgment at the very same bytes can authorize a source loss.
    """
    if not questions or not record.whole or record.limits or record.told or record.selects:
        return extra
    used = [s for u in (*units, *extra.reviewed) if u.item is None or u.n in going
            for s in u.sources]
    number = max((u.n for u in (*units, *extra.reviewed)), default=0)
    room = MAX_UNITS - len(units) - len(extra.units) - len(extra.disputed)
    added: list[UnitV1] = []
    shown: list[Effect] = []
    answers = dict(extra.answers)
    unread = extra.unread
    for unit in units:
        if (unit.n in going or unit.row in held or unit.protected or unit.choosable
                or not unit.item or not readings.cited_part(unit)):
            continue
        row = rows.get(unit.row)
        if (not row or row.maybe or not row.readable or row.revision_id != unit.item.revision_id
                or row.statement != unit.now):
            continue
        for span, text in zip(row.quotes, row.quote_texts, strict=False):
            question = questions.get(span)
            if (not question or question.now != text or question.after is not None
                    or not text or len(text.encode()) != span.byte_end - span.byte_start
                    or subtract_spans((span,), unit.sources) or meets(span, used)
                    or any(key != unit.row and meets(span, peer.quotes)
                           for key, peer in rows.items())):
                continue
            votes = clauses.get(question.memory_id, ())
            if not _agreed(votes, VOTE_ASKED):
                continue
            if number >= MAX_UNITS or len(added) >= room:
                unread += 1
                continue
            number += 1
            source = SourceChange((span,), text, text, None).unit(number)
            key = effect_key(source)
            effect = replace(question, memory_id=key)
            source_reading = replace(readings, shown={key: effect}, first={key: votes})
            proof = source_reading.basis(source).model_copy(update={"majority": True})
            added.append(source.model_copy(update={"basis": proof}))
            shown.append(effect)
            answers[key] = votes
            used.append(span)
    return replace(extra, units=(*extra.units, *added), reviewed=(*extra.reviewed, *added),
                   shown=(*extra.shown, *shown), answers=answers, unread=unread)


def preview_names(
    units: Sequence[UnitV1], doubt: Collection[int], phrases: Sequence[str],
    shown: Sequence[Effect], answers: Answers,
) -> Sequence[UnitV1]:
    """Keep a grouped refusal from deciding which identically named subject was meant.

    Only the choice bounds see these original ballots. They are never added
    to the stored votes, so the person must choose a displayed whole row.
    """
    if len(phrases) != 1:
        return units
    texts = {e.memory_id: e.now for e in shown if e.after is None}
    alternatives: dict[str, tuple[EffectAnswer, ...]] = {}
    numbers = Counter(u.n for u in units)
    subjects: set[str] = set()
    for unit in units:
        if (unit.n not in doubt or numbers[unit.n] != 1
                or unit.item is None or unit.change != WHOLE
                or not unit.now or unit.protected or unit.votes):
            continue
        key = effect_key(unit)
        raw = answers.get(key, ())
        if texts.get(key) != unit.now or not _agreed(raw, VOTE_ASKED):
            continue
        hit = next(occurrences(unit.now, phrases), None)
        if hit and hit.start == 0 and token_seq(unit.now[hit.end:]):
            alternatives[key] = raw
            subjects.add(unit.row)
    if len(subjects) < 2:
        return units
    return [unit.model_copy(update={"votes": alternatives[key]})
            if (key := effect_key(unit)) in alternatives else unit for unit in units]


def quote_matches(
    rows: Sequence[CandidateRow], values: Sequence[str],
) -> list[tuple[QuoteSpanV1, str]]:
    """The exact quoted words that the regular cut renderer can place on a memory."""
    found: list[tuple[QuoteSpanV1, str]] = []
    for row in rows:
        for quote, text in zip(row.quotes, row.quote_texts, strict=False):
            for hit in occurrences(text, values):
                start = quote.byte_start + len(text[:hit.start].encode())
                value = text[hit.start:hit.end]
                found.append((quote.model_copy(update={
                    "byte_start": start, "byte_end": start + len(value.encode())}), value))
    return found


def _memory_changes(
    candidates: Sequence[str], built: Sequence[UnitV1], original: Sequence[UnitV1],
) -> Iterator[UnitV1]:
    """Do not split an owner's linked action or repeat a vote on the same proposal."""
    counts = Counter(unit.n for unit in built)
    known = {(u.row, u.now, u.after, u.change) for u in original}
    for unit in built:
        if (unit.row not in candidates or counts[unit.n] > 1 or unit.protected
                or not unit.now or (unit.row, unit.now, unit.after, unit.change) in known):
            continue
        yield unit


def _pages(batch: Sequence[tuple[UnitV1, Effect]]) -> Iterator[tuple[Effect, ...]]:
    """Use the normal separate detail and survivor page for a proposed memory cut."""
    memory = effects([unit for unit, _ in batch if unit.item is not None])
    sources = [effect for unit, effect in batch if unit.item is None]
    yield from batched([*(e for e in memory if not e.page), *sources], MAX_EFFECTS)
    yield from batched((e for e in memory if e.page), MAX_EFFECTS)


def _missing(
    phrases: Sequence[str], pool: Mapping[str, CandidateRow],
    history: Mapping[str, Sequence[Row]], messages: Sequence[Row],
) -> set[str]:
    """One located part of a list cannot settle another absent part."""
    missing = set(phrases) if len(phrases) > 1 else set[str]()
    for row in pool.values():
        if missing:
            missing -= {hit.target for hit in occurrences(memory_text(row, history), missing)}
    for message in messages:
        if missing:
            missing -= {hit.target for hit in occurrences(message.text, missing)
                        if hit.sources(message)}
    return missing


def complete(
    reader: ScopeReader, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
    pool: Mapping[str, CandidateRow], units: Sequence[UnitV1], going: Collection[int],
    answers: Answers, *, judge: Judge, nearby: Nearby | None,
    build: Callable[[Sequence[str], Sequence[str]], Sequence[UnitV1]],
) -> Supplement:
    """Expand a settled proposal to a fixed point, without retrying a refused effect."""
    if not phrases or not record.words or record.admin_kind is not None:
        return Supplement()
    # A name of a non-person needs a pick linking it to the request. A
    # naming entry alone cannot authorize a plan for an unqualified name.
    if (not units and len(phrases) == 1 and record.words.strip() == phrases[0] and any(
            row.readable and phrases[0] in row.names and not row.people for row in pool.values())
            and not any(phrases[0] in person for row in pool.values() for person in row.people)):
        return Supplement()
    history = reader.history(scope)
    messages = reader.messages(scope, record)
    pool = {key: row for key, row in pool.items() if reader.fresh(key, history)}
    missing = _missing(phrases, pool, history, messages)
    settled = [u for u in units if u.n in going and not u.protected and
               _agreed(answers.get(effect_key(u), ()), VOTE_ASKED)]
    seen = {u.row for u in units}
    # A smaller, different edit may cover a second value left by the first.
    seen -= {u.row for u in settled if u.after and any(occurrences(u.after, phrases))}
    considered = {_key(s) for u in units if u.item is None for s in u.sources}
    accepted = [s for u in units if u.n in going and not u.protected
                for s in planned_sources(u, pool.get(u.row), phrases)]
    # A separately numbered source cannot decide which of two memories was
    # meant, or overrule a refusal on a memory by taking its support instead.
    approved = {u.row for u in units if u.n in going and not u.protected}
    pending = {u.row for u in units if u.item is not None} - approved
    held = tuple(s for key in pending if key in pool for s in pool[key].quotes)
    # A fragment inside a disputed sentence cannot displace the question
    # about that sentence or stand in for the person's answer.
    held += tuple(s for u in units if u.item is None and u.n not in going
                  and VOTE_ASKED in answers.get(effect_key(u), u.votes) for s in u.sources)
    fresh: list[UnitV1] = []
    reviewed: list[UnitV1] = []
    disputed: list[UnitV1] = []
    shown: list[Effect] = []
    raw: dict[str, tuple[EffectAnswer, ...]] = {}
    context: dict[str, tuple[QuoteSpanV1, ...]] = {}
    number = max((unit.n for unit in units), default=0)
    unread = 0
    remaining = _PAGES
    close_rows: Sequence[str] = ()
    close_places: Sequence[QuoteSpanV1] = ()
    if nearby and (messages or pool):
        try:
            close_rows, close_places, missed = nearby(scope, phrases[:4])
            close_rows = [key for key in close_rows if key not in seen and key in pool]
            # A whole-sentence lead cannot extend a decision on the part already read.
            # Exact occurrences on either side are still checked independently below.
            cited = tuple(s for row in pool.values() for s in row.quotes)
            planned = tuple(s for unit in units for s in unit.sources)
            close_places = [s for s in close_places if not meets(s, cited)
                            and not meets(s, planned)]
            unread += (missed + max(0, len(phrases) - 4) + max(0, len(close_rows) - 40)
                       + max(0, len(close_places) - 40))
            close_rows, close_places = close_rows[:40], close_places[:40]
        except QuoteMemError as error:
            if error.code not in ("provider_unavailable", "budget_exceeded"):
                raise
            unread += 1
    for round_index in range(_ROUNDS):
        values = probes(phrases, settled)
        matches: dict[str, list[str]] = {}
        for key, row in pool.items():
            if key in seen or not row.readable:
                continue
            if hit := next(occurrences(memory_text(row, history), values), None):
                matches.setdefault(hit.target, []).append(key)
        ids = list(_fair(matches))
        exact = len(ids)
        ids += [key for key in close_rows if key not in seen and key in pool and key not in ids]
        changes: dict[str, list[SourceChange]] = {}
        for change in _source_changes(messages, values, close_places, phrases, settled):
            if any(_key(s) in considered or meets(s, held) or meets(s, accepted)
                   for s in change.sources):
                continue
            changes.setdefault(change.target, []).append(change)
        near = changes.pop("", [])
        places = [*_fair(changes), *near]
        if not ids and not places:
            break
        room = min(remaining * MAX_EFFECTS, MAX_UNITS - number,
                   MAX_UNITS - len(units) - len(fresh))
        if room <= 0:
            unread += len(ids) + len(places)
            break
        batch: list[tuple[UnitV1, Effect]] = []
        if ids:
            reserved = min(len(places) - len(near), max(room - exact, room // 2))
            candidates = ids[:room - reserved]
            seen.update(candidates)
            built = build(candidates, values)
            for unit in _memory_changes(candidates, built, units):
                if len(batch) == room:
                    unread += 1
                    continue
                number += 1
                numbered = unit.model_copy(update={"n": number})
                batch.append((numbered, Effect(effect_key(numbered), unit.now or "", unit.after)))
        proposed = [s for unit, _ in batch for s in unit.sources]
        for change in places:
            if len(batch) == room:
                break
            if any(_key(s) in considered for s in change.sources):
                continue
            if _covered(change.sources, proposed):
                continue
            considered.update(_key(s) for s in change.sources)
            number += 1
            unit = change.unit(number)
            if change.context:
                context[effect_key(unit)] = change.context
            batch.append((unit, Effect(effect_key(unit), change.now, change.after)))
        if not batch:
            unread += len(ids)
            break
        results: dict[str, tuple[EffectAnswer, ...]] = {}
        for page in _pages(batch):
            if not remaining:
                break
            remaining -= 1
            shown.extend(page)
            results.update(judge(page))
        raw.update(results)
        smaller = {u.row for u, e in batch if u.after and
                   _agreed(results.get(e.memory_id, ()), VOTE_ASKED)}
        for unit, effect in batch:
            votes = results.get(effect.memory_id, ())
            reviewed.append(unit)
            if _agreed(votes, VOTE_ASKED):
                fresh.append(unit)
                settled.append(unit)
                accepted.extend(planned_sources(unit, pool.get(unit.row), phrases))
            elif len(votes) == 4 and votes.count(VOTE_ASKED) == 2:
                # Preserve the ballots and location for a tied receipt. Nothing
                # disputed can seed a new round or count as an accepted change.
                disputed.append(unit)
            elif unit.change == WHOLE and unit.row in smaller and _agreed(votes, VOTE_PART):
                continue
            elif not _agreed(votes, VOTE_NOT_ASKED):
                unread += 1
        if round_index == _ROUNDS - 1 or not any(
                _agreed(v, VOTE_ASKED) for v in results.values()):
            # Alternative edits on the same memory cannot discharge an
            # unchecked source or an earlier retrieval gap.
            unread += len(set(ids) - {unit.row for unit, _ in batch if unit.item})
            unread += len(places) - sum(unit.item is None for unit, _ in batch)
            break

    if (going or fresh) and missing:
        unread += len(missing)
    return Supplement(tuple(fresh), tuple(shown), raw, unread,
                      {key: spans for key, spans in context.items() if key in raw},
                      tuple(disputed), tuple(reviewed))
