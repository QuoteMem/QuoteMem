"""Decide whether an incoming assertion states a sealed forget, before inference."""

from __future__ import annotations

import secrets
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from quotemem.core.early_check import letter_scripts
from quotemem.core.entities import USER
from quotemem.core.forget_forms import FormIndexV1, form_digest
from quotemem.core.forget_gate import GateRecord, RoleIndex, Slot
from quotemem.core.forget_left import currency_anchors
from quotemem.core.forget_match import clauses
from quotemem.core.forget_parts import BEARER, PLACE, RELATION, TIME, WHOLE
from quotemem.core.privacy import clause_words
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import own_token, token_seq, token_spans
from quotemem.core.written_names import name_words, unaccented
from quotemem.store.forget_admission import after_action

if TYPE_CHECKING:
    from quotemem.core.entities import EntityBindingV1
    from quotemem.core.forget_parts import Part, Parts, Wish


def _index(key: bytes, part: Part) -> RoleIndex:
    phrases: dict[str, list[str]] = {}
    for source in dict.fromkeys((part.value, part.quoted_value)):
        words = token_seq(source)
        if words:
            phrases.setdefault(str(len(words)), []).append(form_digest(key, words))
    # A single character left by stemming a place name is not an identity.
    # Require the complete token sequence in unsegmented scripts.
    stems = [form_digest(key, [word]) for word in sorted(clause_words(part.value))
             if not own_token(word)]
    return RoleIndex(phrases=phrases, stems=stems)


def _slot(key: bytes, words: list[str], start: int, end: int) -> Slot | None:
    value = words[start:end]
    text = "".join(value)
    scripts = letter_scripts(text)
    if text.isdecimal() and len(text) <= 4:
        return Slot(start=start, end=end, context=form_digest(key, words[:start] + words[end:]),
                    script=form_digest(key, []), spellings=[form_digest(key, [str(int(text))])])
    if len(scripts) != 1 or scripts.total() != len(text):
        return None
    # Nearby Latin spellings of the same place must stay unresolved.
    folded = unaccented(text)
    variants = {folded}
    if len(value) == 1 and not own_token(text):
        if len(folded) > 64:
            return None
        variants.update(folded[:i] + folded[i + 1:] for i in range(len(folded)))
    return Slot(
        start=start, end=end, context=form_digest(key, words[:start] + words[end:]),
        script=form_digest(key, list(scripts)),
        spellings=[form_digest(key, [v]) for v in sorted(variants)],
    )


def _amount(statement: str) -> set[int]:
    """Token positions of a single stated price: its currency and the figure beside it."""
    tokens = token_spans(statement, original=True)
    found: set[int] = set()
    for _, low, high in currency_anchors(statement):
        for i, (_, start, end) in enumerate(tokens):
            if start < high and low < end:
                found.add(i)
                found.update(j for j in (i - 1, i + 1)
                             if 0 <= j < len(tokens) and tokens[j][0].isdecimal())
    return found


def _slots(key: bytes, row: Parts, taken: list[Part]) -> Iterator[Slot]:
    """Recognize a substitution inside a grounded time, place or priced item.

    A phrase may include its preposition. Keep every preceding word fixed
    for a spaced language and allow a run of ideographs as a single name.
    With one stated price, every located detail but the phrase that carries
    the price separates two purchases, whatever the reading called it.
    """
    raw = row.statement.encode()
    words = token_seq(row.statement)
    priced = len(list(currency_anchors(row.statement))) == 1
    amount = _amount(row.statement) if priced else set[int]()
    seen: set[tuple[int, int]] = set()
    for part in taken:
        if part.kind == RELATION or (not priced and part.kind not in {TIME, PLACE}):
            continue
        before, _, _ = part.text.partition(part.value)
        start = len(token_seq(raw[:part.start].decode() + before))
        value = token_seq(part.value)
        end = start + len(value)
        if not value or words[start:end] != value:
            continue
        if priced and not amount.isdisjoint(range(start, end)):
            continue
        if not priced and part.kind != TIME and any(word.isdecimal() for word in value):
            continue
        if not all(own_token(word) for word in value):
            start = end - 1
        if (start, end) in seen:
            continue
        seen.add((start, end))
        slot = _slot(key, words, start, end)
        if slot is not None:
            yield slot


def compile_gate(wish: Wish, rows: tuple[Parts, ...]) -> dict[str, GateRecord]:
    """Compile one record per grounded assertion, never widen an opaque detail."""
    result: dict[str, GateRecord] = {}
    if wish.unclear is not None:
        return result
    occurrences = Counter(row.memory_id for row in rows)
    for row in rows:
        if occurrences[row.memory_id] != 1:
            continue
        selected = [target for target in wish.targets if target.bearer == row.bearer
                    and any(part.id in target.part_ids for part in row.parts)]
        if not selected:
            continue
        whole = any(target.whole for target in selected)
        parts = row.gate_parts if whole and row.gate_parts else row.parts
        if (row.gate_parts and (row.gate_loose or any(p.kind == TIME for p in row.gate_parts))
                and len(list(currency_anchors(row.statement))) != 1):
            continue
        kinds = Counter(part.kind for part in parts)
        loose = parts is row.gate_parts and row.gate_loose
        if kinds[WHOLE] or kinds[BEARER] != 1 or not kinds[RELATION] or (
                kinds[RELATION] != 1 and not loose):
            continue
        relation = next(part for part in parts if part.kind == RELATION)
        ids = {pid for target in selected for pid in target.part_ids}
        if whole and any(part.id not in ids or part.id in wish.keep for part in row.parts):
            continue
        details = [part for part in parts if part.kind != BEARER and part is not relation]
        taken = [part for part in details if whole or part.id in ids]
        if (not whole and not taken) or any(part.id in wish.keep for part in taken):
            continue
        key = secrets.token_bytes(32)
        # An unmatched request value is an obligation to check, not evidence
        # that it is an alias of a different grounded part.
        result[row.memory_id] = GateRecord(
            key=key.hex(), whole=whole, slots=list(_slots(key, row, taken)) if whole else [],
            bearer=_index(key, next(part for part in parts if part.kind == BEARER)),
            relation=_index(key, relation),
            targets=[_index(key, part) for part in taken],
            retained=[_index(key, part) for part in details
                      if part not in taken and (not row.required or part.id in row.required)],
        )
    return result


@dataclass(frozen=True, slots=True)
class Decision:
    """Original character span and whether the user may review a whole assertion."""

    start: int
    end: int
    review: bool
    assertion: tuple[int, int]
    independent: bool = False


class _Reading:
    """Tokenize a clause once. Cache only widths actually used by the sealed parts."""

    def __init__(self, key: bytes, text: str) -> None:
        self.key = key
        self.tokens = token_spans(text, original=True)
        self.stems = {form_digest(key, [word]) for word in clause_words(text)}
        self.widths: dict[int, dict[str, list[tuple[int, int]]]] = {}

    def spans(self, part: RoleIndex) -> Iterator[tuple[int, int]]:
        for size, hashes in part.phrases.items():
            width = int(size)
            if width not in self.widths:
                table: dict[str, list[tuple[int, int]]] = {}
                for start in range(len(self.tokens) - width + 1):
                    tokens = self.tokens[start:start + width]
                    digest = form_digest(self.key, [token[0] for token in tokens])
                    table.setdefault(digest, []).append((tokens[0][1], tokens[-1][2]))
                self.widths[width] = table
            for value in hashes:
                yield from self.widths[width].get(value, ())

    def substituted(self, slots: list[Slot]) -> bool:
        words = [word for word, _, _ in self.tokens]
        for slot in slots:
            other = _slot(self.key, words, slot.start, slot.end)
            if (other and other.context == slot.context and other.script == slot.script
                    and len(words) >= slot.end and set(other.spellings).isdisjoint(slot.spellings)):
                return True
        return False

    def matches(self, part: RoleIndex) -> bool:
        return (bool(part.stems) and self.stems.issuperset(part.stems)
                or next(self.spans(part), None) is not None)


def _decide(gate: GateRecord, forms: FormIndexV1, piece: str, offset: int,
            others: set[tuple[int, int]]) -> Iterator[Decision]:
    span = offset, offset + len(piece)
    read = _Reading(bytes.fromhex(gate.key), piece)
    if not read.matches(gate.bearer):
        return
    if others:
        # An explicit SDK binding counts only on the exact bearer, not
        # a person elsewhere, nor one of several ambiguous mentions.
        anchors = [(offset + left, offset + right) for left, right in read.spans(gate.bearer)]
        if anchors and all(anchor in others for anchor in anchors):
            yield Decision(*span, False, span, independent=True)
            return
    if gate.retained and not all(read.matches(part) for part in gate.retained):
        return
    translated = list(forms.matches(piece, bound=gate.whole))
    if gate.whole and not translated and read.substituted(gate.slots):
        # Every other word is the sealed assertion's own, the relation
        # included, even where a reading put the replaced detail inside it.
        yield Decision(*span, False, span, independent=True)
        return
    if not translated and not read.matches(gate.relation):
        return
    if gate.whole:
        # If a value was omitted there must be no replacement in its slot.
        # A shared qualifier alone (e.g. a day) cannot decide this.
        missing = [part for part in gate.targets if not read.matches(part)]
        if missing and not translated:
            if len(missing) == 1 and read.substituted(gate.slots):
                yield Decision(*span, False, span, independent=True)
                return
            covered = set(gate.bearer.stems + gate.relation.stems)
            for part in gate.targets:
                if part not in missing:
                    covered.update(part.stems)
            for part in (gate.bearer, gate.relation, *gate.targets):
                for left, right in read.spans(part):
                    covered.update(form_digest(read.key, [word])
                                   for word in clause_words(piece[left:right]))
            if read.stems - covered:
                return
        yield Decision(*span, True, span)
        return
    # A detail wish preserves the predicate. Hide the selected value only.
    for part in gate.targets:
        for low, high in read.spans(part):
            yield Decision(offset + low, offset + high, False, span)
    for low, high in translated:
        yield Decision(offset + low, offset + high, False, span)


def gate_ranges(gate: GateRecord, forms: FormIndexV1, text: str, *,
                entity: str | None = None,
                bindings: Sequence[EntityBindingV1] = ()) -> Iterator[Decision]:
    """Keep independent assertions apart, including in unspaced scripts."""
    others: set[tuple[int, int]] = set()
    if bindings and entity and entity != USER:
        # Input bindings are byte coordinates. All text matching here
        # (including a subject following non-ASCII text) uses characters.
        raw = text.encode()
        counts = Counter((item.byte_start, item.byte_end) for item in bindings)
        for item in bindings:
            if item.entity_id != entity and counts[item.byte_start, item.byte_end] == 1:
                others.add((len(raw[:item.byte_start].decode()), len(raw[:item.byte_end].decode())))
    for start, end in request_sentences(text):
        sentence = text[start:end]
        pieces = clauses(sentence)
        if len(pieces) < 2:
            yield from _decide(gate, forms, sentence, start, others)
            continue
        offset = 0
        for piece in pieces:
            at = sentence.index(piece, offset)
            yield from _decide(gate, forms, piece, start + at, others)
            offset = at + len(piece)


def uncovered(text: str, hits: Sequence[Decision]) -> str:
    """Leave offsets intact when an unresolved spelling needs the import guard."""
    if not hits:
        return text
    pieces: list[str] = []
    end = 0
    for low, high in sorted({hit.assertion for hit in hits}):
        if end < low:
            pieces.append(text[end:low])
        if end < high:
            pieces.append(" " * (high - max(end, low)))
            end = high
    pieces.append(text[end:])
    return "".join(pieces)


def different_action(forms: FormIndexV1, statement: str, member: str) -> bool:
    """A named person can act on the translated object in another capacity.

    Require a simple subject, a separate action and an attested object.
    Missing translations or an unrecognized object prove nothing.
    """
    names = name_words(statement)
    subject = " ".join(names)
    if (len(names) != 2 or len(token_seq(statement)) < 5
            or not statement.startswith(subject + " ")
            or not member.startswith(subject + " ") or len(clauses(member)) > 1
            or len(list(request_sentences(member))) != 1):
        return False
    tokens = token_spans(member[len(subject):], original=True)
    if len(tokens) < 2 or any(forms.match_tokens(tokens, bound=True)):
        return False
    action = tokens[0][0]
    if action in token_seq(statement):
        return False
    for start, end in forms.objects(tokens):
        if start == 1 and len(action) >= 3 and action.isalpha():
            return True
        if (start and after_action(action) and end >= len(tokens) - 1
                and all(own_token(word) for word, _, _ in tokens)):
            return True
    return False


def states_target(forms: FormIndexV1 | None, member: str, statement: str = "") -> bool | None:
    """Use the same decision for extraction and the final relearn sweep.

    Release only when every assertion is positively independent. An
    unresolved spelling still needs the ordinary comparison.
    """
    if forms and statement and different_action(forms, statement, member):
        return False
    if forms is None or forms.gate is None:
        return None
    hits = list(gate_ranges(forms.gate, forms, member))
    if any(not hit.independent for hit in hits):
        return True
    if hits and not uncovered(member, hits).strip():
        return False
    return None
