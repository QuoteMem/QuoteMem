"""Find copies of each requested value, independently of the planner that found it.

A hit locates a possible change. Only the normal decision and admission paths can
authorize it. Read back the actual readable bytes again after admission.
"""

from __future__ import annotations

import re
import time
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from itertools import batched, chain, zip_longest
from typing import TYPE_CHECKING, Any, Final

from quotemem.core import privacy_epoch
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import TopicSearchV1
from quotemem.core.forget_consent import VOTE_ASKED, VOTE_NOT_ASKED, VOTE_PART, ItemRef
from quotemem.core.forget_left import mail_domains, taken_codes, user_verb
from quotemem.core.forget_match import negated, only_joins
from quotemem.core.forget_outcome import MEMORY_HEAD, Reading, Requested
from quotemem.core.forget_reword import (
    LIST_JOINS,
    code_spans,
    contrast_tail,
    field_assignment,
    is_code,
    leaves_assignment,
    value_pattern,
)
from quotemem.core.forget_state import MAX_RESTATING_SPANS
from quotemem.core.placement import Says, Words
from quotemem.core.privacy import clause_pieces, fact_terms
from quotemem.core.recall_agent import FACT_TERMS, GENERIC, STOP, asked_terms, request_sentences
from quotemem.core.relearn import another_owner, other_person
from quotemem.core.request_budget import current_budget
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import statement_digest, token_contained, token_seq, token_spans
from quotemem.decide.policy import even, one_mind, verdict
from quotemem.forget.account import staying
from quotemem.forget.coverage import Readings, decided_texts, planned_sources, shared_descriptions
from quotemem.forget.effect import MAX_EFFECTS, Effect
from quotemem.forget.footprint import read_words
from quotemem.forget.guard import contrast_cut
from quotemem.forget.limits import limit_matches
from quotemem.forget.request_record import (
    DROP_ASIDE,
    MAX_RANGES,
    MAX_UNITS,
    NOTHING_MATCHED,
    REWORD,
    SENTENCE_ONLY,
    UNCHECKED,
    UNFINISHED,
    WHOLE,
    LeftOpen,
    UnitV1,
    left_span,
)
from quotemem.forget.source_context import as_shown, in_place, paired_loss, single_span
from quotemem.forget.units import (
    effect_key,
    effects,
    lost_words,
    remainder_key,
    subtract_spans,
)
from quotemem.forget_kernel.api import Surface
from quotemem.forget_kernel.surfaces import ReadableEvidenceState, Row, StoreSurfaces, message_rows
from quotemem.forget_kernel.views import (
    BARRIER,
    View,
    ViewText,
    apply,
    fold,
    fold_mapped,
    numeric_cover,
)
from quotemem.service.forget_after import Found, memory_left, message_left
from quotemem.service.forget_evidence import direct_answers, scope_parts, told_order
from quotemem.service.forget_parts import by_message_part, meets
from quotemem.store.forget_admission import reply_assertion

if TYPE_CHECKING:
    from quotemem.core.forget_consent import EffectAnswer
    from quotemem.core.query import ScopeV1
    from quotemem.forget.request_record import ForgetRequestV1
    from quotemem.forget.seams import OutcomeRow
    from quotemem.forget.units import CandidateRow
    from quotemem.service.forget_told import Reach
    from quotemem.store.writer import Writer


_PAGES: Final = 4
"""How many pages of votes a search has. While they find something it has two more, until
`reading_ends`."""
_QUIET: Final = 2
_LEADS: Final = _QUIET * MAX_EFFECTS
"""How much of what only stands near the request, or what a part of it leads to, is voted on
before a vote asks for some of it: two pages that find nothing end the search for it, as for a
topic (`forget_statement.read_on`)."""
_CLOSE_ROWS: Final = 40
"""The nearest memories that are always voted on, when the request asks for one thing."""
TOPIC_SECONDS: Final = 120.0
"""How long the readers of a request go on while they find something, and at most half of what
is left of its own time: the votes, the deletion and the check after it need the rest."""
MOST_READ: Final = MAX_UNITS
"""How many sentences one reading of a request shows its readers at most."""
MOST_TAKEN: Final = MAX_RESTATING_SPANS - MAX_RANGES
"""How many sentences one consent takes at most. One forget holds them, and beside them the
request's own words and what the memories that go with them quote."""
type Answers = Mapping[str, tuple[EffectAnswer, ...]]
type Judge = Callable[[Sequence[Effect]], Answers]
type Nearby = Callable[[ScopeV1, Sequence[str]], Sequence[
    tuple[Sequence[str], Sequence[QuoteSpanV1]]]]
"""For each of some words, the memories and the sentences near them, the nearest first."""


def reading_ends() -> float:
    """When a request stops reading on (`TOPIC_SECONDS`), by the monotonic clock."""
    budget = current_budget()
    return time.monotonic() + (TOPIC_SECONDS if budget is None
                               else min(TOPIC_SECONDS, budget.remaining() / 2))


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


@privacy_epoch.memo(maxsize=4096)
def _numeric_target(target: str) -> tuple[list[str], bool]:
    """`numeric_cover` of a value looked for, the same in every text of a scope."""
    return numeric_cover(target)


@dataclass(frozen=True, slots=True)
class _Target:
    """The same whole value and its alternate spellings in every row of a reading."""

    value: str
    literal: re.Pattern[str] | None
    numeric: re.Pattern[str] | None
    han: tuple[str, re.Pattern[str]] | None


@privacy_epoch.derived
def _target(target: str) -> _Target | None:
    value = fold(target).strip()
    if not value or BARRIER in value or not token_seq(value):
        return None
    literal = None if is_code(target) else value_pattern(value)
    numeric = None
    han = None
    if literal is not None or not value.isdecimal():
        if any(c.isdecimal() for c in value):
            values, whole = _numeric_target(value)
            if whole and values:
                numeric = value_pattern(max(values, key=len))
        if not value.isascii():
            wanted, = apply(value, (View.HANFOLD,))
            han = wanted.text, value_pattern(wanted.text)
    return _Target(value, literal, numeric, han)


def _equivalents(text: str, target: _Target,
                 seen: Callable[[View], ViewText]) -> Iterator[tuple[int, int]]:
    """Whole dates and quantities, and alternate written forms of a Han value."""
    if target.numeric is not None:
        view = seen(View.NUMERIC)
        for match in target.numeric.finditer(view.text):
            start, end = view.raw_span(*match.span())
            raw = text[start:end]
            if BARRIER not in raw and numeric_cover(raw) == _numeric_target(target.value):
                yield start, end
    if target.han is not None:
        han = seen(View.HANFOLD)
        wanted, pattern = target.han
        for match in pattern.finditer(han.text):
            start, end = han.raw_span(*match.span())
            actual, = apply(text[start:end], (View.HANFOLD,))
            if BARRIER not in actual.text and actual.text == wanted:
                yield start, end


def occurrences(text: str, targets: Iterable[str]) -> Iterator[Occurrence]:
    """Whole values, preserving the original character ranges through Unicode folding."""
    view = fold_mapped(text)
    domains = mail_domains(text) if "@" in text else []
    views: dict[View, ViewText] = {}

    def seen(name: View) -> ViewText:
        if name not in views:
            views[name], = apply(text, (name,))
        return views[name]

    for target in targets:
        prepared = _target(target)
        if prepared is None:
            continue
        pattern = prepared.literal
        places: list[tuple[int, int]]
        if pattern is None:
            places = code_spans(target, view.text)
        else:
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
            if pattern is not None and not token_contained(
                    prepared.value, view.text[max(0, low - 1):high + 1]):
                continue
            found.add((start, end))
        if prepared.numeric is not None or prepared.han is not None:
            found.update(_equivalents(text, prepared, seen))
        for start, end in sorted(found):
            # A mailbox handle and the same characters in a host name identify
            # different things. A full address still matches its entire extent.
            if not any(low < start < high for low, high in domains):
                yield Occurrence(target, start, end)


def _eligible(
    parts: Iterable[dict[str, Any]], record: ForgetRequestV1, reach: Reach | None,
    now: int, asking: set[str] | None,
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
            if asking is not None:
                asking.add(ref)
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

    def messages(self, scope: ScopeV1, record: ForgetRequestV1, *,
                 asking: set[str] | None = None,
                 replies: dict[str, set[str]] | None = None) -> tuple[Row, ...]:
        """Read original turns and identify direct answers before clipping the conversation."""
        now = self.clock()
        with self.writer.write_scope():
            parts = scope_parts(self.writer, scope.scope_kind, scope.scope_id)
            if replies:
                turns = list(parts)
                for sources, answer in direct_answers(turns, set(replies)):
                    for ref in sources:
                        replies[ref].add(str(answer["object_id"]))
                parts = iter(turns)
            eligible = _eligible(parts, record, self.reach, now, asking)
            return tuple(message_rows(sorted(
                (part for part in eligible if self.after is None
                 or part["ingested_commit_seq"] > self.after), key=told_order)))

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
        before: Mapping[str, CandidateRow],
    ) -> Found:
        """Check the actual post-image. A changed head or a shared citation can still tell it.
        ``before`` holds the memories a person picked, as they were."""
        if not phrases or record.admin_kind is not None:
            return Found()
        selected = [unit for unit in record.units if unit.n in taken]
        changed = {unit.row for unit in selected}
        values = probes(phrases, selected)
        skipped = {unit.row for unit in record.units if record.answer and record.question
                   and not record.question.preview and unit.n not in taken
                   and any(unit.n in line for line in record.question.shown)}
        skipped -= changed
        declined = tuple(span for unit in record.units if unit.row in skipped
                         for span in unit.sources)
        # A value learned from one assertion is not a free-standing target.
        # A different bearer can have the same name. An independently refused
        # assertion still gets the literal scan, including its cited bytes.
        refused = {unit.row for unit in record.units if unit.item is not None
                   and unit.change == WHOLE and unit.refused}
        refused -= changed
        other = tuple(span for row in pool if row.memory_id in refused for span in row.quotes)
        # A completed negative read is not a partial removal. Keep its
        # evidence visible in the receipt. Another occurrence, even in the
        # same turn, still needs an independent decision.
        negative = tuple(s for u in record.units for s in u.sources) if (
            not taken and not record.answer and len(phrases) == 1 and len(record.named) == 1
            and not (record.left or record.unseen or record.unread or record.stop)
            and all(u.refused for u in record.units)) else ()
        history = self.history(scope)
        left: list[OutcomeRow] = []
        # An exact phrase scan cannot see the surviving member of a list. Check the current
        # assignments on their own field, even on a head the request just reworded, but not on
        # one that the request says to keep. Of one that the votes or an answer left, only a
        # value that the request lists counts: "my neighbour Tobias" can say who is meant.
        requested = Requested.read(" ".join(phrases))
        fields = frozenset(assignment[0] for unit in selected if unit.item
                           and (assignment := field_assignment(unit.now or "")))
        requested = replace(requested, fields=fields)
        whole = [unit.now for unit in selected if unit.item and unit.change == WHOLE]
        fact = whole[0] if len(whole) == 1 else None
        stays = set(limit_matches(record, {row.memory_id: row.statement for row in pool}))
        stays |= frozenset[str]() if requested.listing else staying(record, taken)
        unfinished = False
        for row in pool:
            if not row.readable or not self.fresh(row.memory_id, history):
                continue
            if record.said.received_seq and row.received_seq and (
                    row.received_seq > record.said.received_seq):
                continue
            if taken and row.lifecycle == "active" and row.memory_id not in stays and (
                    requested.remaining((Reading(MEMORY_HEAD, row.memory_id, row.statement),),
                                        selected=fact)):
                left.append(memory_left(row.memory_id, row.revision_id, ""))
                unfinished = True
                continue
            if row.memory_id in skipped:
                continue
            wanted = phrases if row.memory_id in refused else values
            if any(occurrences(memory_text(
                    row, history, keywords=row.memory_id not in changed), wanted)):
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
        messages = self.messages(scope, record)
        for message in messages:
            ruled_out: OutcomeRow | None = None
            starts: list[int] = []
            seen: set[int] = set()
            for hit in _message_hits(message, values, phrases, selected):
                if not starts:
                    starts = [low for low, _ in _contexts(message)]
                sentence = bisect_right(starts, hit.start)
                if sentence in seen:
                    continue
                if ((matches := hit.sources(message)) and not _covered(matches, declined)
                        and (hit.target in phrases or hit.target not in values
                             or not _covered(matches, other))):
                    witness = message_left(matches[0].evidence_id, "", matches[0])
                    if negative and _covered(matches, negative) and any(
                            low <= hit.start and hit.end <= high
                            and token_seq(message.text[low:high]) == token_seq(hit.target)
                            for low, high in _contexts(message)):
                        ruled_out = replace(witness, reason=VOTE_NOT_ASKED)
                        continue
                    left.append(witness)
                    seen.add(sentence)
            if ruled_out and not seen:
                left.append(ruled_out)
        # A pick has no independent reading of the sentences that share its words.
        # A literal match already accounts for its own sentence.
        if lost := _lost([u for u in selected
                          if verdict(u.votes) not in (VOTE_ASKED, VOTE_PART)], before):
            unquoted = _unquoted(messages, _may_tell(lost), (
                *(span for row in pool for span in row.quotes),
                *(span for unit in record.units if unit.row not in changed
                  for span in unit.sources)))
            hits = by_message_part(row.span for row in left if row.span)
            for places in dict.fromkeys(chain(*_echoes(lost, unquoted).values())):
                if not any(meets(s, hits.get(s.evidence_id, ())) for s in places):
                    first = places[0]
                    left.append(replace(message_left(first.evidence_id, "", first),
                                        reason=UNCHECKED))
        return Found(left=tuple(left), stop=UNFINISHED if unfinished else None)


def memory_text(row: CandidateRow, history: Mapping[str, Sequence[Row]], *,
                keywords: bool = True) -> str:
    """Separate fields with a barrier, including names and indexed keywords.

    Without ``keywords`` for a memory that a forget has changed: a keyword it keeps stands on a
    quote that still shows it (``forgotten_keywords``), and that sentence is the place to name."""
    versions = history.get(row.memory_id, ())
    if not keywords:
        versions = [version for version in versions if version.surface != Surface.MEMORY_HEAD]
        return BARRIER.join((row.statement, *row.names, *row.labels, *(
            earlier.text for earlier in versions)))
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
        # The words that set a replaced value apart stand only beside its successor.
        if unit.change == DROP_ASIDE and (words := _content(text)):
            text = text[words[0]:words[1]]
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
    beside: dict[str, set[tuple[int, int]]] = {}
    for span in near:
        beside.setdefault(span.evidence_id, set()).add((span.byte_start, span.byte_end))
    for row in messages:
        hits = sorted(_message_hits(row, wanted, phrases, agreed),
                      key=lambda hit: (hit.start, -hit.end))
        led = any(ref in beside for _, ref in row.parts)
        if not hits and not led:
            continue
        for low, high in _contexts(row):
            context = row.text[low:high]
            inside = [hit for hit in hits if low <= hit.start and hit.end <= high]
            if not inside and led:
                spans = Occurrence(context, low, high).sources(row)
                if spans and all((span.byte_start, span.byte_end) in beside.get(
                        span.evidence_id, ()) for span in spans):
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


def _affirmed_pair(text: str, name: Occurrence, description: Occurrence) -> bool:
    """Both values belong to the same assertion, with no intervening change of owner."""
    last = max((name, description), key=lambda hit: hit.start)
    if (negated(text) or other_person(text, token_seq(text))
            or another_owner(text, last.start, last.end, f"{name.target} {description.target}")):
        return False
    # A local denial must have its own object and end before the next
    # phrase. A denial after both values says nothing about either.
    words = Words(text)
    denied = None
    for at, (_, start, end) in enumerate(words.tokens):
        if at in words.denials:
            denied = at
        if denied is None:
            continue
        if any(start < hit.end and hit.start < end for hit in (name, description)):
            return False
        if words.lead[at] < at and any(words.stems[denied + 1:words.lead[at]]):
            denied = None
    return True


def _answer_copies(
    messages: Sequence[Row], descriptions: Sequence[tuple[str, str, str]],
    replies: Mapping[str, set[str]], settled: Sequence[UnitV1],
) -> Iterator[SourceChange]:
    """Offer a copied name and description together, less any settled name cut."""
    for key, name, common in descriptions:
        names = [s for u in settled if u.item is None and u.now and fold(u.now) == fold(name)
                 for s in u.sources if s.evidence_id in replies[key]]
        bounds = _content(common)
        if not bounds or len(_words(common)) < 2:
            continue
        value = common[bounds[0]:bounds[1]]
        for row in messages:
            if not any(ref in replies[key] for _, ref in row.parts):
                continue
            for change in _source_changes((row,), (value,), (), (), ()):
                text = change.now
                if len(clause_pieces(text)) != 1 or not reply_assertion(text):
                    continue
                hits = list(occurrences(text, (name,)))
                matches = list(occurrences(text, (value,)))
                if (len(hits) != 1 or len(matches) != 1
                        or not _affirmed_pair(text, hits[0], matches[0])):
                    continue
                if any(meets(s, names) for s in change.context):
                    yield change
                elif len(change.sources) == 1 and (span := single_span(change.context)) is not None:
                    start = span.byte_start + len(text[:hits[0].start].encode())
                    end = span.byte_start + len(text[:hits[0].end].encode())
                    found = span.model_copy(update={"byte_start": start, "byte_end": end})
                    cuts = tuple(sorted((*change.sources, found), key=lambda s: s.byte_start))
                    if loss := paired_loss(text, span, cuts):
                        yield SourceChange(cuts, loss[0], text, loss[1], context=change.context)


def _content(text: str) -> tuple[int, int] | None:
    """From the first content word of a text to its last; None where nothing but words that
    join two clauses is left."""
    words = [(start, end) for token, start, end in token_spans(text, original=True)
             if token not in STOP]
    if not words or not asked_terms(text) or only_joins(text[words[0][0]:words[-1][1]]):
        return None
    return words[0][0], words[-1][1]


def _rests(
    messages: Sequence[Row], cuts: Sequence[QuoteSpanV1], decided: Sequence[QuoteSpanV1],
    read: Sequence[QuoteSpanV1],
) -> Iterator[SourceChange]:
    """Vote on the rest of a sentence touched by a memory change.

    A vote on a change covers its statement, including the part the change keeps. Leave
    that decision out of the new ballot. Other memories and separate votes supply context
    only. Neither can authorize another cut.
    """
    cut = {span.evidence_id for span in cuts}
    settled = (*cuts, *decided)
    for row in messages:
        if cut.isdisjoint(ref for _, ref in row.parts):
            continue
        for low, high in _contexts(row):
            whole = Occurrence("", low, high).sources(row)
            if not any(meets(span, cuts) for span in whole):
                continue
            data, start = row.text[low:high].encode(), whole[0].byte_start
            left = tuple(sorted(subtract_spans(whole, settled), key=lambda s: s.byte_start))
            raw = in_place(left, {span: data[
                span.byte_start - start:span.byte_end - start].decode(errors="ignore")
                for span in left})
            if raw is None:
                continue
            for piece in subtract_spans(left, read):
                text = data[piece.byte_start - start:piece.byte_end - start].decode(
                    errors="ignore")
                if (words := _content(text)) is None:
                    continue
                value = text[words[0]:words[1]]
                first = piece.byte_start + len(text[:words[0]].encode())
                last = first + len(value.encode())
                at = left[0].byte_start
                after = as_shown(raw[:first - at] + raw[last - at:])
                yield SourceChange(
                    (piece.model_copy(update={"byte_start": first, "byte_end": last}),), value,
                    as_shown(raw), after if token_seq(after) else None, context=left)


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
    left_open: LeftOpen = field(default_factory=LeftOpen)
    context: Mapping[str, tuple[QuoteSpanV1, ...]] = field(
        default_factory=dict[str, tuple[QuoteSpanV1, ...]])
    disputed: tuple[UnitV1, ...] = ()
    reviewed: tuple[UnitV1, ...] = ()
    led: frozenset[tuple[_Range, str]] = frozenset()
    """Each unplaced part of the request and the rows its words led to."""
    search: TopicSearchV1 | None = None
    """How far the readers went through what only stands near the request, or what its unplaced
    parts lead to, when not to its end. No vote says more of what is left."""
    messages: tuple[Row, ...] = field(default=(), repr=False)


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
    added: list[UnitV1] = []
    shown: list[Effect] = []
    answers = dict(extra.answers)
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
            if verdict(votes) != VOTE_ASKED:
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
                   shown=(*extra.shown, *shown), answers=answers)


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
        if texts.get(key) != unit.now or verdict(raw) != VOTE_ASKED:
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


type _Range = tuple[int, int]
_LISTED: Final = re.compile("|".join(word for word in LIST_JOINS if not word.isascii()))
"""What joins the last member of a list in a script without spaces."""
_TELLS_NOTHING: Final = fact_terms(" ".join(sorted(STOP | GENERIC)))


def _words(text: str) -> frozenset[str]:
    """The words by which a memory can be found to tell the same thing."""
    return frozenset(term for term in fact_terms(text) - _TELLS_NOTHING if len(term) > 1)


def unplaced(record: ForgetRequestV1, *, decided: bool = False) -> dict[_Range, str]:
    """The parts of the command that its reading put nowhere, with their bytes in the message.

    A clause mark or the join of a list ends a part. One that holds a word of what is asked,
    limits it, is chosen or is told instead says how that is put ("Can you forget my gym now"),
    and names no other thing. Once a change is decided, the words after the named phrase
    can tell it even without a clause break. They cannot start a search by themselves.
    """
    raw = (record.words or "").encode() if record.named else b""
    told = () if record.told is None else (record.told,)
    placed = (*record.named, *record.limits, *record.selects, *told)
    parts: dict[_Range, str] = {}
    for low, high in record.asked:
        text = raw[low:high].decode(errors="ignore")
        cut = list(text)
        for join in _LISTED.finditer(text):
            at = low + len(text[:join.start()].encode())
            if not any(start <= at < end for start, end in placed):
                cut[join.start()] = "\N{IDEOGRAPHIC COMMA}"
        for first, last in Words("".join(cut)).pieces:
            place = low + first, low + last
            if decided:
                start = max((b for a, b in record.named if place[0] <= a < b <= place[1]),
                            default=place[0])
                place = start, place[1]
            part = raw[place[0]:place[1]].decode()
            if _words(part) and not any(
                    start < place[1] and place[0] < end for start, end in placed):
                parts[place] = part
    return parts


def _may_tell(parts: Iterable[str]) -> Callable[[str], bool]:
    """Whether a text can tell a word of the ``parts``, before its stems are read: a stem is the
    beginning of its word, but for a last "y" ("carries", "carry")."""
    words = {re.escape(word.removesuffix("y")) for part in parts for word in _words(part)}
    begins = re.compile("|".join(sorted(words)))
    return lambda text: bool(words) and (
        not text.isascii() or begins.search(text.lower()) is not None)


type _Place = str | tuple[QuoteSpanV1, ...]
type _Near = str | QuoteSpanV1
"""A memory, or a sentence that none quotes."""


def _place(unit: UnitV1) -> _Place:
    return unit.sources if unit.item is None else unit.row


def _near_leads(places: Iterable[_Place]) -> set[_Near]:
    """Each place as `_Close` holds it: a sentence by where it begins."""
    return set(place if isinstance(place, str) else place[0] for place in places)


def _apart(leads: Iterable[_Near], read: Set[_Near]) -> set[_Near]:
    """The ``leads`` that none of the ``read`` ones holds or meets: two searches can cut one
    sentence each in its own way."""
    there = by_message_part(place for place in read if not isinstance(place, str))
    return set(lead for lead in leads if lead not in read and (
        isinstance(lead, str) or not meets(lead, there.get(lead.evidence_id, ()))))


def _marked(row: CandidateRow) -> UnitV1:
    """A memory marked sensitive that only unplaced words lead to: votes can say that it was
    asked for, so that the reply counts it, and never take it."""
    return UnitV1(
        n=1, item=ItemRef(memory_id=row.memory_id, revision_id=row.revision_id, part="whole"),
        now=row.statement, statement_digest=row.statement_digest, sources=row.quotes,
        protected=True)


def _led[K](parts: Iterable[str], told: Mapping[K, Iterable[str]]) -> list[list[K]]:
    """What the words of each part lead to, the nearest first.

    That is what tells two of them, or the only one there is. Where nothing does, it is what
    tells the word of them that is told least often: "tattoo" of "my ugly old tattoo".
    """
    says = {key: [fact_terms(text) for text in texts] for key, texts in told.items()}
    found: list[list[K]] = []
    for part in parts:
        wanted = _words(part)
        near = {key: min((-len(wanted & words), len(words)) for words in texts)
                for key, texts in says.items() if texts}
        keys = [key for key, (shared, _) in near.items() if -shared >= min(2, len(wanted))]
        if not keys:
            tells = {key: wanted & frozenset[str]().union(*says[key])
                     for key, (shared, _) in near.items() if shared}
            times = Counter(word for words in tells.values() for word in words)
            least = min(times.values(), default=0)
            keys = [key for key, words in tells.items()
                    if any(times[word] == least for word in words)]
        found.append(sorted(keys, key=near.__getitem__))
    return found


def _unquoted(
    messages: Iterable[Row], may_tell: Callable[[str], bool], quoted: Iterable[QuoteSpanV1],
) -> dict[tuple[QuoteSpanV1, ...], str]:
    """The sentences beside the ``quoted`` words, among those that ``may_tell`` something."""
    beside = by_message_part(quoted)
    found: dict[tuple[QuoteSpanV1, ...], str] = {}
    for message in messages:
        for low, high in _contexts(message):
            if not may_tell(text := message.text[low:high]):
                continue
            spans = Occurrence("", low, high).sources(message)
            if spans and not any(meets(s, beside.get(s.evidence_id, ())) for s in spans):
                found[spans] = text
    return found


def _filtered(
    messages: Sequence[Row], cited: Sequence[QuoteSpanV1], considered: Iterable[QuoteSpanV1],
) -> TopicSearchV1 | None:
    """Count unquoted statements outside the review without nominating them for removal."""
    quotes, shown = by_message_part(cited), by_message_part(considered)
    checked = skipped = 0
    for message in messages:
        for low, high in _contexts(message):
            spans = Occurrence("", low, high).sources(message)
            if not spans or any(meets(s, quotes.get(s.evidence_id, ())) for s in spans):
                continue
            if any(meets(s, shown.get(s.evidence_id, ())) for s in spans):
                checked += 1
            elif len(asked_terms(message.text[low:high])) >= FACT_TERMS:
                skipped += 1
    return TopicSearchV1(checked=checked, remaining=skipped, near=False,
                         stopped="filtered") if skipped else None


def _lost(units: Sequence[UnitV1], rows: Mapping[str, CandidateRow]) -> tuple[str, ...]:
    """What the changes take, as the memories say it and, where one goes whole, as its quotes
    do: a message can be in another language than its memory."""
    return probes((), [*units, *(
        unit.model_copy(update={"now": text}) for unit in units
        if unit.change == WHOLE and (row := rows.get(unit.row)) for text in row.quote_texts)])


def _echoes(
    lost: Iterable[str], told: Mapping[tuple[QuoteSpanV1, ...], str],
) -> dict[str, list[tuple[QuoteSpanV1, ...]]]:
    """The sentences that tell each ``lost`` text again: half of its words and at least two,
    the nearest first. A sentence can tell the value of a field and no word of the request."""
    says = {spans: fact_terms(text) for spans, text in told.items()}
    found: dict[str, list[tuple[QuoteSpanV1, ...]]] = {}
    for text in lost:
        wanted = _words(text)
        shared = {spans: len(wanted & words) for spans, words in says.items()}
        found[text] = sorted(
            (spans for spans, n in shared.items() if n >= 2 and 2 * n >= len(wanted)),
            key=lambda spans: (-shared[spans], len(says[spans])))
    return found


def _needed(refused: Sequence[bool], least: int) -> int:
    """How many more of a list need read before what follows them is past its end, given which
    of those read so far, the nearest first, were ``refused``."""
    last = next((n for n, no in enumerate(reversed(refused)) if not no), len(refused))
    need = max(least - len(refused), _LEADS - last, 0)
    return need if last or not refused else 2 * need


class _Close:
    """What only stands near the asked words, and which of it the votes refused.

    Each asked thing has a queue of its memories and one of its sentences, the nearest first.
    A queue is read up to its least number, and on until its last `_LEADS` were all refused:
    what follows them stands farther from the request than all these. One thing says nothing of
    another, and a memory nothing of a sentence.
    """

    def __init__(self, near: Sequence[tuple[Sequence[str], Sequence[QuoteSpanV1]]]) -> None:
        self.refused: dict[_Near, bool] = {}
        self.queues: list[tuple[Sequence[_Near], int]] = []
        for rows, places in near:
            self.queues += ((rows, _CLOSE_ROWS if len(near) == 1 else _LEADS), (places, _LEADS))
        self.places = frozenset(chain(*(places for _, places in near)))

    def _need(self, queue: Sequence[_Near], least: int) -> int:
        return _needed([self.refused[lead] for lead in queue if lead in self.refused], least)

    def _left(self, queue: Sequence[_Near], standing: Callable[[_Near], bool]) -> list[_Near]:
        return [lead for lead in queue if lead not in self.refused and standing(lead)]

    def due(self, standing: Callable[[_Near], bool]) -> int:
        """How many leads the open queues need read."""
        return sum(min(len(self._left(queue, standing)), self._need(queue, least))
                   for queue, least in self.queues)

    def wave(self, standing: Callable[[_Near], bool], room: int) -> list[_Near]:
        """The next leads to vote on: what each open queue needs first, then what has room."""
        needed: list[_Near] = []
        more: list[_Near] = []
        for queue, least in self.queues:
            if need := self._need(queue, least):
                left = self._left(queue, standing)
                needed += left[:need]
                more += left[need:]
        return list(dict.fromkeys((*needed, *more)))[:max(room, 0)]

    def rest(self, standing: Callable[[_Near], bool]) -> tuple[list[_Near], list[_Near]]:
        """What is unread: in a queue that needs more read, and past the end of one."""
        still: dict[_Near, None] = {}
        past: dict[_Near, None] = {}
        for queue, least in self.queues:
            (still if self._need(queue, least) else past).update(
                dict.fromkeys(self._left(queue, standing)))
        return list(still), [lead for lead in past if lead not in still]


def answered(
    record: ForgetRequestV1, phrases: Sequence[str], units: Iterable[UnitV1],
    rows: Mapping[str, CandidateRow], led: Collection[tuple[_Range, str]],
) -> tuple[_Range, ...]:
    """The words of the unplaced parts that tell one of these agreed changes.

    A change belongs to the asked phrase or the part that it tells the largest share of, and
    of two such the longer one. It tells two words of its part, unless the part's own search
    ``led`` to it. The other words of the part had no vote and stay.
    """
    asked = [_words(phrase) for phrase in phrases]
    parts = [(span, Words(text), _words(text))
             for span, text in unplaced(record, decided=True).items()]
    found: set[_Range] = set()
    for unit in units if parts else ():
        row = rows.get(unit.row)
        says = [Says(text) for text in decided_texts(unit, row)]
        told = frozenset[str]().union(*(say.stems | say.pairs for say in says))

        def fit(words: frozenset[str], told: frozenset[str] = told) -> tuple[float, int]:
            return len(words & told) / max(len(words), 1), len(words & told)

        span, text, wanted = max(parts, key=lambda part: fit(part[2]))
        said = [place for at, place in enumerate(text.places)
                if any(text.says(say, at) for say in says)]
        if said and fit(wanted) > max(map(fit, asked), default=(0.0, 0)) and (
                len(wanted & told) >= min(2, len(wanted)) or (span, unit.row) in led):
            found.add((span[0] + said[0][0], span[0] + said[-1][1]))
    return tuple(sorted(found))


def complete(
    reader: ScopeReader, scope: ScopeV1, record: ForgetRequestV1, phrases: Sequence[str],
    pool: Mapping[str, CandidateRow], units: Sequence[UnitV1], going: Collection[int],
    answers: Answers, *, judge: Judge, nearby: Nearby | None,
    build: Callable[[Sequence[str], Sequence[str]], Sequence[UnitV1]],
    apart: Set[str] = frozenset(), judged: Sequence[QuoteSpanV1] = (),
    past: Sequence[QuoteSpanV1] = (), unread: Sequence[QuoteSpanV1] = (),
    primary: Readings | None = None, withheld: Sequence[QuoteSpanV1] = (),
) -> Supplement:
    """Expand a settled proposal to a fixed point, without retrying a refused effect.

    ``apart``: the memories that only stand beside the one asked fact, which goes
    (``forget.account.beside``). Votes that are not one leave nothing of the fact open there.
    ``judged`` and ``past`` are the sentences its readers judged and those they did not reach
    (`Proposal`): the search that the reply tells of counts them too, but not the ``unread``
    ones, which the reply names."""
    nothing = Supplement(search=TopicSearchV1.quiet(len(judged), len(past)))
    if not phrases or not record.words or record.admin_kind is not None:
        return nothing
    # A name of a non-person needs a pick linking it to the request. A
    # naming entry alone cannot authorize a plan for an unqualified name.
    if (not units and len(phrases) == 1 and record.words.strip() == phrases[0] and any(
            row.readable and phrases[0] in row.names and not row.people for row in pool.values())
            and not any(phrases[0] in person for row in pool.values() for person in row.people)):
        return nothing
    history = reader.history(scope)
    asking: set[str] = set()
    pool = {key: row for key, row in pool.items() if reader.fresh(key, history)}
    settled = [u for u in units if u.n in going and not u.protected and
               verdict(answers.get(effect_key(u), ())) == VOTE_ASKED]
    descriptions: list[tuple[str, str, str]] = []
    if primary and primary.whole_subject(record):
        wholes = (u for u in settled if u.change == WHOLE
                  and one_mind(answers.get(effect_key(u), ()), VOTE_ASKED))
        descriptions = list(shared_descriptions(wholes, primary, pool, withheld))
    replies: dict[str, set[str]] = {key: set() for key, _, _ in descriptions}
    messages = reader.messages(scope, record, asking=asking, replies=replies)
    missing = _missing(phrases, pool, history, messages)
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
    unread_rows: list[str] = []
    unread_spans: list[QuoteSpanV1] = []
    found_open = LeftOpen(stop=UNFINISHED if nearby and len(phrases) > 4 else None)
    # Where a memory quotes a sentence, or a change takes some of it, that one is voted on.
    cited = tuple(s for row in pool.values() for s in row.quotes)
    planned = tuple(s for unit in units for s in unit.sources)
    # Unplaced words can find an earlier fact. A memory quoting the request itself
    # is no independent match. Named facts and their values are still checked below.
    parts = unplaced(record, decided=True)
    # So is what the agreed changes take, in the sentences that no memory quotes.
    lost = _lost(settled, pool)
    may_tell = _may_tell((*parts.values(), *lost))
    unquoted = _unquoted(messages, may_tell, (*cited, *planned)) if parts or lost else {}
    texts: dict[_Place, tuple[str, ...]] = {
        key: told for key, row in pool.items() if parts and row.readable
        and not any(quote.evidence_id in asking for quote in row.quotes)
        and (told := tuple(filter(may_tell, (row.statement, *row.quote_texts))))}
    texts.update((spans, (text,)) for spans, text in unquoted.items())
    by_part = dict(zip(parts, _led(parts.values(), texts), strict=True))
    led: dict[str, Sequence[_Place]] = {
        **_echoes(lost, unquoted),
        **{text: by_part[span] for span, text in unplaced(record).items()}}
    close = _Close(())
    read_there = by_message_part((*cited, *planned))
    if nearby and (messages or pool):
        # A whole-sentence lead cannot extend a decision on the part already read.
        # Exact occurrences on either side are still checked independently below.
        try:
            close = _Close([
                ([key for key in rows if key not in seen and key in pool],
                 [s for s in places if not meets(s, read_there.get(s.evidence_id, ()))])
                for rows, places in nearby(scope, phrases[:4])])
        except QuoteMemError as error:
            if error.code not in ("provider_unavailable", "budget_exceeded"):
                raise
            found_open = LeftOpen(stop=UNFINISHED)
    # A vote on a fragment cannot settle the sentence across a storage boundary.
    nominated = by_message_part((*judged, *unread, *close.places))
    waiting = set(unread).intersection(judged)
    copies = tuple(_answer_copies(messages, descriptions, replies, settled))
    deferred = [change for change in copies
                if not any(meets(s, cited) or meets(s, withheld) for s in change.sources)]
    for message in messages:
        if (len(message.parts) < 2 and not waiting
                or not any(ref in nominated for _, ref in message.parts)):
            continue
        for low, high in _contexts(message):
            spans = Occurrence("", low, high).sources(message)
            if not spans or any(meets(s, read_there.get(s.evidence_id, ())) for s in spans):
                continue
            if (not waiting.isdisjoint(spans) or len(spans) > 1
                    and any(meets(s, nominated.get(s.evidence_id, ())) for s in spans)):
                text = message.text[low:high]
                deferred.append(SourceChange(spans, text, text, None))
    # The ballot on the parts is one more page: it takes none from the search for the asked words.
    pages = max(_PAGES, -(-close.due(lambda _: True) // MAX_EFFECTS)) + any(led.values())
    ends = reading_ends()
    heard = False
    near_changes: dict[QuoteSpanV1, SourceChange] = {}

    def open_change(change: SourceChange) -> bool:
        return not any(_key(s) in considered or meets(s, held) or meets(s, accepted)
                       for s in change.sources)

    def standing(lead: _Near) -> bool:
        if isinstance(lead, str):
            return lead not in seen
        change = near_changes.get(lead)
        return change is not None and open_change(change)

    def ahead() -> tuple[list[_Place], list[_Place], list[_Place], list[_Place]]:
        """Unseen leads: of the parts with a confirmed target those due next, all where the
        search goes on and all where it ended (`_needed`), and last the speculative matches."""
        voted, agreed = ({_place(unit) for unit in units} for units in (reviewed, fresh))
        told = (*accepted, *held, *(s for unit in reviewed for s in unit.sources))
        first: dict[str, list[_Place]] = {}
        due: list[_Place] = []
        rest: list[_Place] = []
        ended: list[_Place] = []
        for part, keys in led.items():
            left = [key for key in keys if key not in voted and (
                key not in seen if isinstance(key, str) else not any(meets(s, told) for s in key))]
            if agreed.isdisjoint(keys):
                first[part] = left
                continue
            need = _needed([key not in agreed for key in keys if key in voted], _LEADS)
            due += left[:need]
            (rest if need else ended).extend(left)
        return due, rest, ended, list(dict.fromkeys(_fair(first)))

    def leads() -> list[_Place]:
        """What the next round reads of `ahead`."""
        *confirmed, speculative = ahead()
        return list(dict.fromkeys((*chain(*confirmed), *speculative[:_LEADS])))

    def due() -> int:
        """How many pages the searches need that go on."""
        return -(-(close.due(standing) + len(dict.fromkeys(ahead()[0]))) // MAX_EFFECTS)

    def vote(batch: Sequence[tuple[UnitV1, Effect]]) -> Answers:
        nonlocal pages, found_open
        results: dict[str, tuple[EffectAnswer, ...]] = {}
        read: set[str] = set()
        for page in _pages(batch):
            if not pages:
                break
            pages -= 1
            read.update(effect.memory_id for effect in page)
            shown.extend(page)
            answers = judge(page)
            results.update(answers)
            if any(verdict(votes) == VOTE_ASKED for votes in answers.values()) and (
                    time.monotonic() < ends):
                pages = max(pages, _QUIET)
        raw.update(results)
        smaller = {u.row for u, e in batch if u.after and
                   verdict(results.get(e.memory_id, ())) == VOTE_ASKED}
        # Refused, what the asked change leaves says that a vote for the whole meant that change.
        meant = {row for row in smaller
                 if verdict(results.get(remainder_key(row), ())) == VOTE_NOT_ASKED}
        for unit, effect in batch:
            votes = results.get(effect.memory_id, ())
            reviewed.append(unit)
            if unit.change == WHOLE and unit.row in meant:
                continue
            if verdict(votes) == VOTE_ASKED:
                fresh.append(unit)
                settled.append(unit)
                accepted.extend(planned_sources(unit, pool.get(unit.row), phrases))
            elif even(votes):
                # Preserve the ballots and location for a tied receipt. Nothing
                # disputed can seed a new round or count as an accepted change.
                disputed.append(unit)
            elif unit.change == WHOLE and unit.row in smaller and verdict(votes) == VOTE_PART:
                continue
            elif verdict(votes) != VOTE_NOT_ASKED and unit.row not in apart:
                memory_id = unit.row if unit.item else None
                found_open = found_open.joined(
                    LeftOpen.voted(votes, memory_id, unit.sources) if effect.memory_id in read
                    else LeftOpen.unread([memory_id] if memory_id else (), unit.sources))
        return results

    def room() -> int:
        return pages * MAX_EFFECTS

    while True:
        values = probes(phrases, settled)
        matches: dict[str, list[str]] = {}
        for key, row in pool.items():
            if key in seen or not row.readable:
                continue
            if hit := next(occurrences(memory_text(row, history), values), None):
                matches.setdefault(hit.target, []).append(key)
        ids = list(_fair(matches))
        # What only a part leads to is no finding before a vote: the reply does not name it.
        lead = [key for key in leads() if key not in ids]
        near_spans = set(chain((s for s in close.places if s not in close.refused),
                               *(key for key in lead if not isinstance(key, str))))
        changes: dict[str, list[SourceChange]] = {}
        for change in _source_changes(messages, values, near_spans, phrases, settled):
            if open_change(change):
                changes.setdefault(change.target, []).append(change)
        near = {change.sources: change for change in changes.pop("", [])}
        near_changes = {s: change for sources, change in near.items() for s in sources
                        if s in close.places}
        if heard and time.monotonic() < ends:
            pages = max(pages, due())
        # An exact cut already offers the complete sentence and protects its other words.
        precise = {change.context for group in changes.values() for change in group}
        deferred = [change for change in deferred if change.sources not in precise
                    and open_change(change)]
        places = [*deferred, *_fair(changes)]
        places_left = room()
        if places_left <= 0:
            unread_rows += ids
            unread_spans += (s for change in places for s in change.sources)
            break
        wave = close.wave(standing, places_left - len(ids) - len(places))
        close_rows = [key for key in wave if isinstance(key, str) and key not in ids]
        close_changes = list(dict.fromkeys(
            near_changes[key] for key in wave if not isinstance(key, str)))
        led_rows = [key for key in lead if isinstance(key, str) and key not in close_rows]
        offered = [*places, *close_changes, *(
            near[key] for key in lead if not isinstance(key, str) and key in near
            and near[key] not in close_changes)]
        if not ids and not close_rows and not led_rows and not offered:
            break
        batch: list[tuple[UnitV1, Effect]] = []
        candidates: Sequence[str] = ()
        if ids or close_rows or led_rows:
            reserved = min(len(places), max(places_left - len(ids), places_left // 2)
                           ) + len(close_changes)
            candidates = [*ids, *close_rows, *led_rows][:places_left - reserved]
            seen.update(candidates)
            built = build(candidates, values)
            marked = [_marked(pool[key]) for key in led_rows
                      if key in candidates and pool[key].sensitive]
            for unit in (*_memory_changes(candidates, built, units), *marked):
                if len(batch) == places_left:
                    if unit.row in ids or any(unit.row == other.row for other, _ in batch):
                        unread_rows.append(unit.row)
                    else:
                        seen.discard(unit.row)
                    continue
                number += 1
                numbered = unit.model_copy(update={"n": number})
                batch.append((numbered, Effect(effect_key(numbered), unit.now or "", unit.after)))
        proposed = [s for unit, _ in batch for s in unit.sources]
        placed: dict[SourceChange, str] = {}
        for change in offered:
            if len(batch) == places_left:
                break
            if any(_key(s) in considered for s in change.sources):
                continue
            if _covered(change.sources, proposed):
                continue
            considered.update(_key(s) for s in change.sources)
            number += 1
            unit = change.unit(number)
            placed[change] = effect_key(unit)
            if change.context:
                context[effect_key(unit)] = change.context
            batch.append((unit, Effect(effect_key(unit), change.now, change.after)))
        if not batch:
            unread_rows += ids
            break
        results = vote(batch)
        no = {key for key, votes in results.items() if verdict(votes) == VOTE_NOT_ASKED}
        for key in close_rows:
            if voted := [effect.memory_id for unit, effect in batch
                         if unit.item and unit.row == key]:
                close.refused[key] = no.issuperset(voted)
            elif key in candidates:
                unread_rows.append(key)
        close.refused.update((s, key in no) for change, key in placed.items()
                             for s in change.sources if s in close.places)
        heard = any(results.values())
        if not any(verdict(v) == VOTE_ASKED for v in results.values()) and not (
                (heard and time.monotonic() < ends or pages) and due()):
            # Alternative edits on the same memory cannot discharge an
            # unchecked source or an earlier retrieval gap.
            read = {unit.row for unit, _ in batch if unit.item}
            unread_rows += (key for key in ids if key not in read)
            unread_spans += (s for change in places if change not in placed
                             for s in change.sources)
            break
    still, beyond = close.rest(standing)
    unread_rows += (lead for lead in still if isinstance(lead, str))
    unread_spans += (s for lead in still if not isinstance(lead, str)
                     for s in near_changes[lead].sources)
    _, unchecked, ended, speculative = ahead()
    agreed = {_place(unit) for unit in fresh}
    voted = {key for keys in led.values() if agreed.isdisjoint(keys) for key in keys
             }.difference(speculative)
    shown_near = _apart(chain(judged, close.refused), set(unread))
    checked = shown_near | _apart(_near_leads(voted), shown_near)
    # No vote linked these places to the request. Report the gap without naming them.
    unseen = _apart((*past, *beyond, *_near_leads((*ended, *speculative))), checked.union(
        still, unread, *(place for place in voted if not isinstance(place, str))))
    near = bool(speculative) and len(voted) < _LEADS
    search = TopicSearchV1(checked=len(checked), remaining=len(unseen), near=near,
                           stopped="budget" if near else "quiet") if unseen else None
    for key in unchecked:
        if isinstance(key, str):
            unread_rows.append(key)
        else:
            unread_spans += key

    # A memory that goes takes no more of a sentence than its quote. The rest of the sentence
    # is one more thing to vote on, once, on pages that no other search has used up.
    pages = _PAGES
    changed = [unit for unit in (*units, *fresh)
               if unit.item and not unit.protected and (unit.n in going or unit in fresh)]
    cuts = [span for unit in changed for span in unit.sources]
    changing = {unit.row for unit in changed}
    decided = tuple(read_words((pool[key] for key in changing if key in pool), cuts))
    read = [s for unit in (*units, *reviewed) if unit.item is None for s in unit.sources]
    read.extend(read_words((row for key, row in pool.items() if key not in changing), cuts))
    rests = list(_rests(messages, cuts, decided, read))
    size = max(room(), 0)
    unread_spans += (s for change in rests[size:] for s in change.sources)
    batch = []
    for change in rests[:size]:
        number += 1
        unit = change.unit(number)
        context[effect_key(unit)] = change.context
        batch.append((unit, Effect(effect_key(unit), change.now, change.after)))
    vote(batch)

    if changed:
        # A page stop and a word filter can skip different parts of the same request.
        counted = (s for s in unseen if not isinstance(s, str))
        filtered = _filtered(messages, (*cited, *unread, *unread_spans, *counted), chain(
            judged, planned, (s for unit in reviewed for s in unit.sources)))
        if search is None:
            search = filtered
        elif filtered:
            search = search.model_copy(update={"remaining": search.remaining + filtered.remaining})

    # Refusing a cut leaves the copied value readable. The receipt checks
    # the actual bytes again after all approved changes have been applied.
    copied = tuple(left_span(span) for copy in copies for span in copy.sources
                   if not _covered((span,), accepted))
    found_open = found_open.joined(LeftOpen(copied, given=copied))
    # A thing the request names beside others and that is nowhere has no place to show.
    absent = LeftOpen(stop=NOTHING_MATCHED if (going or fresh) and missing else None)
    counted = [unit for unit in fresh if unit.protected]
    return Supplement(tuple(unit for unit in fresh if not unit.protected), tuple(shown), raw,
                      found_open.joined(LeftOpen.unread(unread_rows, unread_spans), absent),
                      {key: spans for key, spans in context.items() if key in raw},
                      (*disputed, *counted), tuple(reviewed), frozenset(
                          (span, unit.row) for span, keys in by_part.items()
                          for unit in (*units, *reviewed) if _place(unit) in keys),
                      search, messages=messages)
