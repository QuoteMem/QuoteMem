"""Decide one forget from the requested facts and an independent reading after the cut."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from quotemem.core import privacy_epoch
from quotemem.core.entities import USER
from quotemem.core.forget_left import (
    _MODIFIERS,  # pyright: ignore[reportPrivateUsage]
    ask_clause,
    currency_anchors,
    date_or_amount,
    states_fact,
    user_verb,
    value_shown,
)
from quotemem.core.forget_match import naming_tie
from quotemem.core.forget_parts import (
    BEARER,
    COMPANION,
    PLACE,
    RELATION,
    TIME,
    WHOLE,
    Part,
    Parts,
    Target,
    Wish,
)
from quotemem.core.forget_reword import (
    ValueList,
    change_parts,
    code_forms,
    contrast_tail,
    is_code,
    listed_values,
)
from quotemem.core.privacy import support_words
from quotemem.core.recall_agent import ASKING, GENERIC, content_terms, request_sentences
from quotemem.core.session_rollup import restates_forgotten, rollup_entries
from quotemem.core.statement import token_contained, token_seq, token_spans

type Status = Literal["verified", "incomplete"]

VERIFIED: Final = "verified"
INCOMPLETE: Final = "incomplete"
BUNDLED: Final = "bundled"
EVIDENCE: Final = "evidence"
REVISION: Final = "revision"
MEMORY_HEAD: Final = "memory_head"
_GAP: Final = "\x00"
"""Stands where words are withheld."""
_STORED: Final = frozenset({EVIDENCE, REVISION, MEMORY_HEAD})
_MAX_RUNS: Final = 32

type PartAt = tuple[int, str, int]
"""Where a part begins in a message's text (its character offset), its id and its byte there."""


@dataclass(frozen=True, slots=True)
class Finding:
    """An opaque witness. Never put a statement, a quote or a request in a receipt."""

    surface: str
    row_ref: str
    kind: str
    count: int = 1
    part_id: str | None = None
    spans: tuple[tuple[int, int], ...] = ()
    """The bytes of the message that show it. Empty: somewhere in it."""


def parts_between(text: str, parts: Sequence[PartAt], start: int,
                  end: int) -> tuple[PartAt, ...]:
    """The parts that the characters ``start`` to ``end`` of a message stand in, for a text of
    those characters alone."""
    found: list[PartAt] = []
    for index, (at, ref, byte) in enumerate(parts):
        stop = parts[index + 1][0] if index + 1 < len(parts) else len(text)
        low = max(at, start)
        if low < min(stop, end):
            found.append((low - start, ref, byte + len(text[at:low].encode())))
    return tuple(found)


def bytes_between(text: str, parts: Sequence[PartAt], start: int,
                  end: int) -> Iterator[tuple[str, int, int]]:
    """Each part that the characters ``start`` to ``end`` of a message stand in, with their
    bytes in it."""
    cut = text[start:end]
    inside = parts_between(text, parts, start, end)
    for index, (at, ref, byte) in enumerate(inside):
        stop = inside[index + 1][0] if index + 1 < len(inside) else len(cut)
        yield ref, byte, byte + len(cut[at:stop].encode())


def showing(text: str, reads: Callable[[str], bool]) -> list[tuple[int, int]]:
    """Every shortest run of ``text``, by its characters, that ``reads`` accepts. Empty when
    they are not all that it accepts."""
    tokens = token_spans(text, original=True)
    known: list[tuple[int, int]] = []

    def shows(start: int, end: int) -> bool:
        """Whether the characters ``start`` to ``end`` are accepted without the known runs."""
        seen, at = "", start
        for low, high in sorted(known):
            if at < high and low < end:
                seen, at = f"{seen}{text[at:max(at, low)]}{_GAP}", high
        return reads(seen + text[at:end])

    while tokens and shows(0, len(text)):
        last = bisect_left(range(len(tokens)), True, key=lambda at: shows(0, tokens[at][2]))
        if last == len(tokens) or len(known) == _MAX_RUNS:
            return []
        first = last - bisect_left(range(last), True, key=lambda back, last=last: (
            shows(tokens[last - back][1], tokens[last][2])))
        # Part of a longer code ("609142" of "609142-7") is no run of its own.
        if not shows(tokens[max(first - 1, 0)][1], tokens[min(last + 1, len(tokens) - 1)][2]):
            return []
        known.append((tokens[first][1], tokens[last][2]))
    return known


@dataclass(frozen=True, slots=True)
class Reading:
    """One displayed field or continuous piece of a message, scoped to this user."""

    surface: str
    row_ref: str
    text: str = field(repr=False)
    bearer: str | None = None
    relation: str | None = field(default=None, repr=False)
    byte_start: int | None = None
    time: str | None = field(default=None, repr=False)
    parts: tuple[PartAt, ...] = ()
    """Where the text stands in the parts of its message, when it is one."""

    def finds(self, words: Collection[str], part_id: str | None = None) -> list[Finding]:
        """That this text shows one of ``words``, with the bytes of each where the text is a
        message's."""
        parts = self.parts or (
            () if self.byte_start is None else ((0, self.row_ref, self.byte_start),))
        places: dict[str, set[tuple[int, int]]] = {}
        for start, end in showing(self.text, lambda text: any(
                _shows(word, text) for word in words)) if parts else ():
            for ref, low, high in bytes_between(self.text, parts, start, end):
                places.setdefault(ref, set()).add((low, high))
        return [Finding(self.surface, ref, "readable", part_id=part_id, spans=tuple(sorted(spans)))
                for ref, spans in places.items()] or [
                    Finding(self.surface, self.row_ref, "readable", part_id=part_id)]

    def supports(self, part: Part) -> bool:
        """Require the original occurrence, not an equal word elsewhere in a message."""
        quote = part.quote
        if quote is None or quote.evidence_id != self.row_ref or self.surface != EVIDENCE:
            return False
        if self.byte_start is None:
            return _shows(part.quoted, self.text)
        start, end = quote.byte_start - self.byte_start, quote.byte_end - self.byte_start
        return 0 <= start < end and self.text.encode()[start:end] == part.quoted.encode()


@dataclass(frozen=True, slots=True)
class Observed:
    """The result of the write and all reads, including gaps in their coverage."""

    applied: bool
    readings: tuple[Reading, ...] = ()
    findings: tuple[Finding, ...] = ()
    announced: frozenset[str] = frozenset()
    unchecked: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Outcome:
    """The answer for one request. Losses remain reportable even on success."""

    status: Status
    remains: tuple[Finding, ...] = ()
    losses: tuple[Finding, ...] = ()


@privacy_epoch.derived
def _match_kind(value: str) -> Literal["amount", "code", "tokens"]:
    """Classify the requested value once for all the places checked for it."""
    if (any(c.isdigit() for c in value) and date_or_amount(value)
            and any(currency_anchors(value))):
        return "amount"
    return "code" if is_code(value) else "tokens"


def _shows(value: str, text: str) -> bool:
    """Use the same token and code boundaries as the statement reader."""
    if not value or not text:
        return False
    if value == text:
        return True
    kind = _match_kind(value)
    if kind == "amount":
        return any(value_shown(value, piece) for piece in text.split(_GAP))
    if kind == "code":
        return bool(code_forms(value, text))
    # A withheld gap is never a join, even for tokenized matching.
    return any(token_contained(value, piece) for piece in text.split(_GAP))


type _Shown = tuple[Reading, str | None, Collection[str]]
"""A reading, the part it shows, and the words that show it."""


def _found(readings: Iterable[Reading], shown: Sequence[_Shown]) -> Iterator[Finding]:
    """The findings of what some of ``readings`` have ``shown``. What a label or a search shows
    of a row, or of the words a memory quotes, is found where that text itself is read."""
    heads = {read.row_ref for read in readings if read.surface == MEMORY_HEAD}
    stored = {(at, part_id) for read, part_id, _ in shown if read.surface in _STORED
              for at in (read.row_ref, read.surface)}
    for read, part_id, words in shown:
        if read.surface in _STORED or not ((read.row_ref, part_id) in stored or (
                read.row_ref in heads and (EVIDENCE, part_id) in stored)):
            yield from read.finds(words, part_id)


def stored_status(state: str | None, recheck: bool | None) -> Status:
    """Project the terminal answer. A recorded recheck supersedes the original."""
    if recheck is not None:
        return VERIFIED if recheck else INCOMPLETE
    return VERIFIED if state == VERIFIED else INCOMPLETE


def _visible(part: Part, text: str) -> bool:
    return _shows(part.value, text) or _shows(part.quoted_value, text)


def _different_fact(row: Parts, read: Reading) -> bool:
    """Only authenticated context can distinguish another fact sharing a detail."""
    for part in row.parts:
        if part.kind == RELATION and read.relation and not _visible(part, read.relation):
            return True
        if part.kind == TIME and read.time and not _visible(part, read.time):
            return True
    return False


def _unmatched_value(value: str, row: Parts, read: Reading, kept: frozenset[str]) -> bool:
    """A vote can echo the subject of a detail request as an additional value.

    Only the required subject at its original source coordinates is accounted
    for. A second occurrence, even in this same message, still needs a check.
    """
    if read.byte_start is not None:
        for part in row.parts:
            if (part.kind == BEARER and part.id in kept and part.id in row.required
                    and part.quote
                    and value == part.quoted and read.supports(part)):
                start = part.quote.byte_start - read.byte_start
                end = part.quote.byte_end - read.byte_start
                body = read.text.encode()
                return _shows(value, (body[:start] + b"\x00" + body[end:]).decode())
    return True


def _hit(target: Target, selected: tuple[tuple[Parts, Part], ...],
         read: Reading, kept: frozenset[str]) -> tuple[str, tuple[str, ...]] | None:
    """Return the selected part witnessed here, with the words that show it. An unknown bearer
    is not an exemption."""
    if read.bearer is not None and read.bearer != target.bearer:
        return None
    for row, part in selected:
        words = (part.value, part.quoted_value)
        if target.whole and (read.surface == "memory_head" and read.row_ref == row.memory_id
                             or read.surface == REVISION and read.row_ref == row.revision_id
                             or read.supports(part) and part.kind == WHOLE
                             or _shows(row.statement, read.text)):
            return part.id, (row.statement, part.quoted)
        if _different_fact(row, read):
            continue
        if part.kind in (WHOLE, BEARER):
            continue
        if part.kind == RELATION:
            if _visible(part, read.text) and (read.supports(part) or (
                    read.bearer == row.bearer and not any(
                        other.kind not in (BEARER, RELATION) for other in row.parts))):
                return part.id, words
            continue
        if not _visible(part, read.text):
            continue
        relation = next((p for p in row.parts if p.kind == RELATION), None)
        # An unresolved relation cannot clear a visible value. For a
        # whole assertion it takes the predicate or its actual support.
        if (not target.whole or read.supports(part)
                or relation is not None and _visible(relation, read.text)
                or any(is_code(value) and value in (part.value, part.quoted_value)
                       for value in target.values)):
            return part.id, words
    # Explicit requests survive a missed nomination. A grounded part above
    # also carries its relation, so do not discard that qualification here.
    for value in target.values:
        if not any(value in (p.value, p.quoted_value) for _, p in selected) and _shows(
                value, read.text):
            for row, part in selected:
                if not _different_fact(row, read) and (
                        target.whole or _unmatched_value(value, row, read, kept)):
                    return part.id, (value,)
    return None


def rollup_repeat(statement: str, rollup: str, source: str, citation: str) -> bool:
    """A dated session rendering backed solely by the selected assertion."""
    if not source or citation.rstrip(".。") != source.rstrip(".。"):
        return False
    entries = rollup_entries(rollup)
    if len(entries) != 1 or not restates_forgotten(entries[0], [statement]):
        return False
    date, sep, text = entries[0].partition(": ")
    if not sep or not date_or_amount(date) or not value_shown(date, rollup.split(": ", 1)[0]):
        return False
    terms = support_words(statement)
    return bool(terms and support_words(text) == terms == support_words(source))


def _request_ref(request: str, value: str) -> str | None:
    """Locate the named value in the received sentence, without copying it to the receipt."""
    spans = token_spans(request, original=True)
    tokens = [token for token, _, _ in spans]
    wanted = token_seq(value)
    if not wanted:
        return None
    for first in range(len(tokens) - len(wanted), -1, -1):
        if tokens[first:first + len(wanted)] == wanted:
            start = len(request[:spans[first][1]].encode())
            stop = len(request[:spans[first + len(wanted) - 1][2]].encode())
            return f"request_{start}_{stop}"
    return None


@dataclass(frozen=True, slots=True)
class Requested:
    """Independent read of the original request. It can veto a cut, never authorize one."""

    sentence: str = field(repr=False)
    positive: str = field(repr=False)
    listing: ValueList | None = field(repr=False)
    fields: frozenset[str] = frozenset()

    @classmethod
    def read(cls, sentence: str) -> Requested:
        """The positive request ends before any replacement the user supplies."""
        ask = ask_clause(sentence)
        if ranges := request_sentences(ask):
            ask = ask[:ranges[0][1]]
        positive, _ = contrast_tail(ask) or (ask, "")
        return cls(sentence, positive, listed_values(positive))

    def unresolved_pair(self, row: Parts) -> bool:
        """A combined statement can hide two independent assertions behind one id.

        A whole-row plan gives no answer about the other object when a
        request separates them. Only use the original parallel utterances
        as evidence of that ambiguity, never as permission to split.
        """
        if len(row.sources) != 1 or self.listing or not change_parts(self.sentence)[1]:
            return False
        source = row.sources[0][1]
        sentences = [source[a:b] for a, b in request_sentences(source)]
        if len(sentences) != 2 or not (verb := user_verb(row.statement)):
            return False
        first, second = map(token_seq, sentences)
        if (len(first) < 3 or first[:-1] != second[:-1] or first[-1] == second[-1]
                or not all(user_verb(text) == verb for text in sentences)):
            return False
        values = frozenset((first[-1], second[-1]))
        listing = listed_values(" ".join(token_seq(row.statement)[-3:]))
        if not listing or listing.values != values:
            return False
        return not any(values <= set(token_seq(clause))
                       for clause in self.sentence.replace("，", ",").split(","))

    def detail(self, row: Parts, spans: tuple[Part, ...]) -> Part | None:
        """Identify a single adjunct independently of a plan that took the entire event.

        An exact interior selection (for example a name inside a companion)
        disambiguates a question that mentions other details as context.
        A full assertion or a required argument cannot supply this proof.
        """
        options = [p for p in row.parts if p.kind in (PLACE, TIME, COMPANION)
                   and p.id not in row.required and p.quote]
        if not options or self.listing or _shows(row.statement, self.positive) or any(
                _shows(source, self.positive) for _, source in row.sources):
            return None
        questions = content_terms(self.positive) & ASKING
        if questions:
            chosen = [p for p in options if p.quote and any(
                span.quote and span.quote.evidence_id == p.quote.evidence_id
                and p.quote.byte_start <= span.quote.byte_start
                and span.quote.byte_end <= p.quote.byte_end for span in spans)]
            if len(chosen) == 1:
                return chosen[0]
            if len(options) == 1 and any(p.kind == RELATION and _visible(p, self.positive)
                                         for p in row.parts):
                return options[0]
        if states_fact(self.positive):
            return None
        named = [p for p in options if _shows(p.kind, self.positive) or (
            _visible(p, self.positive) and not _shows(p.text, self.positive)
            and not _shows(p.quoted, self.positive))]
        return named[0] if len(named) == 1 else None

    def _identifies_subject(self, piece: str, label: str, selected: str) -> bool:
        """The name may identify the subject of a separately selected predicate."""
        if self.listing or not label.startswith("my "):
            return False
        claim = "The user's " + piece[3:] if piece[:3].casefold() == "my " else piece
        tie = naming_tie(claim)
        if not tie or token_contained(tie[1], selected):
            return False
        subject = token_seq(label)
        fact = token_seq(selected)
        owner = token_seq("The user's")
        if fact[:len(owner)] == owner:
            fact = ["my", *fact[len(owner):]]
        # Require the complete fact, with only this name inserted after the subject.
        end = len(subject)
        return (len(fact) > end and fact[:end] == subject
                and token_seq(self.positive) == subject + token_seq(tie[1]) + fact[end:])

    def _overlap(self, read: Reading, piece: str, selected: str | None) -> str | None:
        """Read from the surviving slot back into the request, even without a list.

        The request names a value of its field when it says every word of it, but for one like
        "now", or lists a value that this one says every word of. A word they share proves
        nothing: "my sister is a nurse in Leeds" does not name the value of "My sister is moving
        to Leeds." What a value replaced is no part of it.
        """
        label, sep, detail = piece.casefold().partition(" is ")
        if not sep:
            label, sep, detail = piece.partition("是")
        if label.startswith("the user's "):
            label = "my " + label.removeprefix("the user's ")
        if not sep or not label.startswith(("my ", "我")):
            if read.bearer != USER or not read.relation:
                return None
            label, detail = read.relation, piece
        if not label or not token_contained(label, self.positive):
            return None
        # A correction may *tell* the new assignment first and retire the
        # earlier value in the next clause. Its opening assertion is the keep.
        before, after = change_parts(self.sentence)
        if after and sep and before.casefold().startswith(label + sep):
            return None
        field_terms = content_terms(label)
        if not field_terms:
            return None
        current, _ = contrast_tail(detail) or (detail, "")
        value = content_terms(current) - field_terms - GENERIC - _MODIFIERS
        shared = value if value <= content_terms(self.positive) else frozenset[str]().union(*(
            terms for terms in map(content_terms, self.listing.values) if terms <= value
        ) if self.listing and self.listing.label == label else ())
        if shared and selected and self._identifies_subject(piece, label, selected):
            return None
        return next((word for word in sorted(shared) if _shows(word, detail)), None)

    def remaining(
        self, readings: tuple[Reading, ...], *, selected: str | None = None,
    ) -> list[Finding]:
        """A single named value on its own field suffices even if no vote picked it."""
        shown: list[_Shown] = []
        checks = [(value, ValueList(self.listing.label, frozenset((value,))))
                  for value in sorted(self.listing.values)] if self.listing else []
        for read in readings:
            if read.bearer not in (None, USER):
                continue
            for piece in read.text.split(_GAP):
                if not piece:
                    continue
                values = [value for value, check in checks
                          if _shows(value, piece) and check.visible(piece, self.fields)]
                if not values and (shared := self._overlap(read, piece, selected)):
                    values.append(shared)
                shown.extend((read, _request_ref(self.sentence, value), (value,))
                             for value in values)
        return list(_found(readings, shown))


def judge_outcome(wish: Wish, rows: tuple[Parts, ...], observed: Observed, *,
                  request: Requested | None = None) -> Outcome:
    """Verify only a completed, authorized request with no unaccounted loss or gap."""
    whole_fact = (rows[0].statement if len(rows) == len(wish.targets) == 1
                and wish.targets[0].whole and rows[0].bearer == USER else None)
    found = request.remaining(observed.readings, selected=whole_fact) if request else []
    found.extend(observed.findings)
    found.extend(Finding(surface, surface, "unchecked") for surface in observed.unchecked)
    # A refusal can precede selection. Its own witness names the failure.
    if not observed.applied and not wish.targets and found:
        return _decision(found, frozenset())
    parts = {part.id: (row, part) for row in rows for part in row.parts}
    targets = {key for target in wish.targets for key in target.part_ids}
    if (not observed.applied and not observed.findings
            or not wish.targets or wish.unclear is not None
            or len(parts) != sum(len(row.parts) for row in rows)
            or len(targets) != sum(len(target.part_ids) for target in wish.targets)
            or len(set(wish.keep)) != len(wish.keep)
            or targets.intersection(wish.keep)
            or targets.union(wish.keep) != parts.keys()):
        found.append(Finding("plan", "plan", "unchecked"))
    kept = frozenset(wish.keep)
    keep = list(wish.keep)
    spans = tuple(p for row, p in parts.values() if not row.statement and p.kind == WHOLE
                  and p.quote and p.id in targets)
    for target in wish.targets:
        selected = tuple(parts[key] for key in target.part_ids if key in parts)
        if (not target.bearer or not selected
                or len(selected) != len(target.part_ids)
                or any(row.bearer != target.bearer for row, _ in selected)):
            found.append(Finding("plan", "target", "unchecked"))
            continue
        if any(not any(value in (p.value, p.quoted_value) for _, p in selected)
               for value in target.values) and not any(
                p.kind == RELATION for row, _ in selected for p in row.parts
        ) and not all(p.kind == WHOLE and all(_shows(value, row.statement)
                                              for value in target.values)
                      for row, p in selected):
            found.append(Finding("plan", "value", "unchecked"))
        # Validate the sealed partition above. Refinement is for this read only.
        row = selected[0][0]
        if request and target.whole and request.unresolved_pair(row):
            found.append(Finding("memory_head", row.memory_id, "unchecked"))
        if (request and target.whole and not target.values
                and set(target.part_ids) == {p.id for p in row.parts}
                and (detail := request.detail(row, spans))):
            selected = ((row, detail),)
            target = replace(target, whole=False, part_ids=(detail.id,))
            keep.extend(p.id for p in row.parts if p != detail and p.kind != BEARER)
        found.extend(_found(observed.readings, [
            (read, hit[0] or None, hit[1]) for read in observed.readings
            if (hit := _hit(target, selected, read, kept)) is not None]))
    if keep:
        heads: dict[str, Reading] = {}
        sources: dict[str, list[Reading]] = {}
        for read in observed.readings:
            if read.surface == "memory_head":
                heads.setdefault(read.row_ref, read)
            if read.surface == EVIDENCE:
                sources.setdefault(read.row_ref, []).append(read)
        required = {ob.part.id: ob for ob in wish.obligations}
        for key, obligation in required.items():
            entry = parts.get(key)
            if (key not in keep or entry is None or entry[1] != obligation.part
                    or entry[0].memory_id != obligation.memory_id
                    or entry[0].bearer != obligation.bearer or obligation.part.quote is None):
                found.append(Finding("plan", "keep", "unchecked"))
        for key in keep:
            if key not in parts:
                continue
            row, part = parts[key]
            head = heads.get(row.memory_id)
            if (head is None or head.bearer not in (None, row.bearer)
                    or not _shows(part.value, head.text)
                    or part.quote and not any(r.supports(part)
                                              for r in sources.get(part.quote.evidence_id, ()))):
                # No disclosure or accepted bundle can waive an explicit keep.
                kind = "unchecked" if key in required else BUNDLED
                found.append(Finding("memory_head", row.memory_id, kind, part_id=key))
    if not observed.applied and all(item.kind == BUNDLED and item.row_ref in observed.announced
                                    for item in found):
        found.append(Finding("plan", "plan", "unchecked"))
    return _decision(found, observed.announced)


def _decision(found: list[Finding], announced: frozenset[str]) -> Outcome:
    """One decision for an apply and for any new evidence attached on replay."""
    unique = tuple(dict.fromkeys(found))
    losses = tuple(item for item in unique if item.kind == BUNDLED)
    remains = tuple(item for item in unique if item.kind != BUNDLED
                    or item.surface != "memory_head" or item.row_ref not in announced)
    return Outcome(INCOMPLETE if remains else VERIFIED, remains, losses)


type ChatStatus = Literal["forgotten", "nothing_matched", "pending", "incomplete", "which_one"]
