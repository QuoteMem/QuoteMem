"""Decide whether an incoming assertion states a sealed forget, before inference."""

from __future__ import annotations

import secrets
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Final

from quotemem.core.early_check import letter_scripts
from quotemem.core.entities import USER
from quotemem.core.forget_forms import FormIndexV1, form_digest
from quotemem.core.forget_gate import GateRecord, RoleIndex, Slot
from quotemem.core.forget_left import currency_anchors
from quotemem.core.forget_match import clauses
from quotemem.core.forget_parts import BEARER, PLACE, RELATION, TIME, WHOLE
from quotemem.core.forget_reword import HAN_CONTRAST, contrast_tail
from quotemem.core.privacy import clause_words, fact_terms
from quotemem.core.recall_agent import request_sentences
from quotemem.core.relearn import RESTATE_TERMS
from quotemem.core.statement import own_token, token_seq, token_spans
from quotemem.core.written_names import name_words, unaccented
from quotemem.forget_kernel.views import hanfold_text
from quotemem.ingestion.temporal_lexicon import WEEKDAYS
from quotemem.store.forget_admission import after_action

if TYPE_CHECKING:
    from quotemem.core.entities import EntityBindingV1
    from quotemem.core.forget_parts import Part, Parts, Wish

type Places = list[tuple[int, int]]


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


def _calendar_days() -> dict[str, int]:
    """Find bare days shared by the calendar's previous and following week forms."""
    days = {(phrase[1:], reading): day for phrase, (reading, day) in WEEKDAYS.items()
            if len(phrase) >= 3 and all(map(own_token, phrase))}
    return {text: day for (text, reading), day in days.items()
            if reading == "previous_week" and days.get((text, "following_week")) == day}


_DAYS: Final = _calendar_days()
_DAY_WIDTHS: Final = sorted({len(day) for day in _DAYS})


def _slot(key: bytes, words: list[str], start: int, end: int) -> Slot | None:
    value = words[start:end]
    text = "".join(value)
    scripts = letter_scripts(text)
    if text.isdecimal() and len(text) <= 4:
        return Slot(start=start, end=end, context=form_digest(key, words[:start] + words[end:]),
                    script=form_digest(key, []), spellings=[form_digest(key, [str(int(text))])])
    if len(scripts) != 1 or scripts.total() != len(text):
        return None
    if (day := _DAYS.get(text)) is not None:
        return Slot(start=start, end=end, context=form_digest(key, words[:start] + words[end:]),
                    script=form_digest(key, [*scripts, "weekday"]),
                    spellings=[form_digest(key, [str(day)])])
    # Nearby spellings of a place or a final priced item stay unresolved.
    # Older sealed slots contain only the spelling as originally indexed.
    original = unaccented(text)
    folded = hanfold_text(text) if own_token(text) else original
    variants = {original, folded}
    if (len(value) == 1 and not own_token(text)) or (
            end == len(words) and own_token(text) and any(w.isdecimal() for w in words[:start])):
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


def _priced_object(words: list[str], amount: set[int], part: Part) -> int | None:
    """Locate an object bundled with both predicates around a single price.

    Require the same light particle closing each predicate, an independently
    grounded price and a complete final object. A verb change or a partial
    overlap with the old object must not establish a new transaction.
    """
    if not amount or part.kind != RELATION or part.text != part.quoted:
        return None
    start, end = min(amount), max(amount) + 1
    relation = token_seq(part.text)
    if (start < 2 or end >= len(words) or len(relation) < len(words) - start + 2
            or words[-len(relation):] != relation or not own_token(words[start - 1])):
        return None
    particle = words[start - 1]
    if clause_words(particle) or words[end:].count(particle) != 1:
        return None
    boundary = words.index(particle, end) + 1
    if (boundary - end >= 2 and len(words) - boundary >= 2
            and all(map(own_token, words[end:])) and clause_words("".join(words[end:boundary]))):
        return boundary
    return None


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
    if amount and any(_amount(part.text) for part in taken if part.kind != RELATION):
        for relation in row.gate_parts or row.parts:
            if relation.kind != RELATION:
                continue
            # An initial calendar adjunct can be included in the
            # predicate. Only another calendar day may replace it.
            at = len(token_seq(raw[:relation.start].decode()))
            limit = min(len(token_seq(relation.text)), min(amount) - at)
            for width in _DAY_WIDTHS:
                if width < limit and "".join(words[at:at + width]) in _DAYS:
                    slot = _slot(key, words, at, at + width)
                    if slot is not None:
                        seen.add((at, at + width))
                        yield slot
                    break
            start = _priced_object(words, amount, relation)
            if start is not None and (slot := _slot(key, words, start, len(words))):
                seen.add((start, len(words)))
                yield slot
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


def word_places(text: str) -> Iterator[tuple[frozenset[str], int, int]]:
    """Each written word's stems and place. A contraction is one word ("don't", "Ana's")."""
    start = end = -1
    for _, low, high in token_spans(text, original=True):
        if end < 0 or text[end:low] not in ("'", "\u2019"):
            if end >= 0:
                yield clause_words(text[start:end]), start, end
            start = low
        end = high
    if end >= 0:
        yield clause_words(text[start:end]), start, end


class _Reading:
    """Tokenize a clause once. Cache only widths actually used by the sealed parts."""

    def __init__(self, key: bytes, text: str) -> None:
        self.key = key
        self.text = text
        self.tokens = token_spans(text, original=True)
        self.stems = {form_digest(key, [word]) for word in clause_words(text)}
        self.widths: dict[int, dict[str, list[tuple[int, int]]]] = {}

    @cached_property
    def stemmed(self) -> dict[str, Places]:
        """The places of each stem."""
        found: dict[str, Places] = {}
        for stems, start, end in word_places(self.text):
            for stem in stems:
                found.setdefault(form_digest(self.key, [stem]), []).append((start, end))
        return found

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

    def places(self, part: RoleIndex) -> list[Places]:
        """Every place of the part's written phrase, else of each of its stems."""
        if phrase := list(self.spans(part)):
            return [phrase]
        return [place for stem in part.stems if (place := self.stemmed.get(stem))]

    def mentions(self, part: RoleIndex) -> Places:
        """Every place that shows the part or one of its words."""
        return [*self.spans(part), *(place for stem in part.stems
                                     for place in self.stemmed.get(stem, ()))]

    def matches(self, part: RoleIndex) -> bool:
        return (bool(part.stems) and self.stems.issuperset(part.stems)
                or next(self.spans(part), None) is not None)


def mapped_tokens(tokens: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """Simplify Han tokens while preserving the original character coordinates."""
    return [(hanfold_text(word) if own_token(word) else word, low, high)
            for word, low, high in tokens]


def _translations(gate: GateRecord, forms: FormIndexV1,
                  read: _Reading) -> list[tuple[int, int]]:
    """Bind a translated object to a dictionary cue or the separate sealed predicate."""
    tokens = read.tokens
    hits = list(forms.match_tokens(tokens, bound=gate.whole))
    if not hits and (forms.values or forms.bound_values):
        mapped = mapped_tokens(tokens)
        if mapped != tokens:
            hits = list(forms.match_tokens(mapped, bound=gate.whole))
        if not hits and gate.whole:
            # A change of language can cover just the object. Require
            # the actual bearer and predicate before it, in this clause.
            starts = {lo: i for i, (_, lo, _) in enumerate(tokens)}
            subjects = {hi for _, hi in read.spans(gate.bearer)}
            predicates = {hi for lo, hi in read.spans(gate.relation)
                          if starts[lo] and tokens[starts[lo] - 1][2] in subjects}
            for start, end in forms.objects(mapped):
                if start and tokens[start - 1][2] in predicates:
                    hits.append((mapped[start][1], mapped[end - 1][2]))
    return hits


def _adds(text: str) -> bool:
    """Whether words beside a fact say something more: a name, a number or two terms."""
    return (len(fact_terms(text)) >= RESTATE_TERMS or bool(name_words(text))
            or any(map(str.isdecimal, text)))


def _shortest(parts: Sequence[Places]) -> tuple[int, int]:
    """The shortest stretch that shows a place of every part."""
    last: dict[int, tuple[int, int]] = {}
    found: list[tuple[int, int]] = []
    for place, part in sorted((place, i) for i, places in enumerate(parts) for place in places):
        last[part] = place
        if len(last) == len(parts):
            found.append((min(low for low, _ in last.values()),
                          max(high for _, high in last.values())))
    return min(found, key=lambda span: span[1] - span[0])


def own_stretch(piece: str, parts: Sequence[Places]) -> tuple[int, int, bool]:
    """The stretch of a clause that states a fact, without what the clause adds to it.

    Args:
        piece: A clause that states the fact.
        parts: The places of each part of the fact that the clause shows, at least one part.

    Returns:
        The shortest stretch that shows every part, with the fact's words beside it, the light
        words before it ("I'm", "my") and an end of the clause that adds nothing; and whether
        it states the fact. A clause can name a value only to set it aside for another
        ("Bergen now, not Oslo"). The stretch is then that value.
    """
    start, end = _shortest(parts)
    rest = list(piece)
    for low, high in (place for places in parts for place in places):
        rest[low:high] = " " * (high - low)
    other = "".join(rest)
    # A contrast sets a value aside when its own word is none of the fact's.
    at = aside = end
    if (denied := contrast_tail(piece)) is not None:
        at, aside = len(denied[0]) - 1, piece.rindex(denied[1])
    elif (contrast := HAN_CONTRAST.search(piece)) is not None:
        at = contrast.start()
        aside = at + 1
    if (start < at < aside < end and clause_words(other[start:at])
            and clause_words(other[at:aside]) and not _adds(other[aside:])):
        said = [place for places in parts for place in places if place[0] >= aside]
        return min(low for low, _ in said), max(high for _, high in said), False
    for stems, low, high in reversed(list(word_places(piece[:start]))):
        if stems and other[low:high].strip():
            break
        start = low
    last = end
    for _, low, high in word_places(piece[last:]):
        if other[last + low:last + high].strip():
            break
        end = last + high
    return start if _adds(other[:start]) else 0, end if _adds(other[end:]) else len(piece), True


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
    translated = _translations(gate, forms, read)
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
        # What another language adds to a translation has no words to compare.
        start, end, states = (0, len(piece), True) if translated else own_stretch(piece, [
            places for part in (gate.bearer, gate.relation, *gate.targets)
            for places in read.places(part)])
        yield Decision(offset + start, offset + end, states, span)
        # A value said again beside the fact is forgotten there too.
        for low, high in {place for part in gate.targets for place in read.mentions(part)}:
            if low < start or end < high:
                yield Decision(offset + low, offset + high, False, span)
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
    """Leave offsets intact when an unresolved spelling needs the import guard.

    A clause that was read is settled. One that states the fact is settled where it does.
    """
    if not hits:
        return text
    stated = {hit.assertion for hit in hits if hit.review}
    pieces: list[str] = []
    end = 0
    for low, high in sorted({(hit.start, hit.end) if hit.assertion in stated else hit.assertion
                             for hit in hits}):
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
    if (len(tokens) < 2 or any(forms.match_tokens(tokens, bound=True))
            or any(forms.match_tokens(mapped_tokens(tokens), bound=True))):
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
