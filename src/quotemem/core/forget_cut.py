"""Subtract a Wish from the statement and its bound evidence in the prepare snapshot."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence, Set
from dataclasses import dataclass, field, replace
from itertools import groupby
from typing import Final

from quotemem.core.ended_parts import (
    _QUALIFIERS,  # pyright: ignore[reportPrivateUsage]
    replaced_part,
)
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_left import (
    _PLACE_BEFORE,  # pyright: ignore[reportPrivateUsage]
    user_verb,
)
from quotemem.core.forget_match import denials, negated
from quotemem.core.forget_parts import (
    BEARER,
    COMPANION,
    NAME,
    NUMBER,
    PLACE,
    RELATION,
    TIME,
    VALUE,
    ForgetPartsReplyV1,
    Part,
    PartKind,
    Parts,
    PhraseV1,
    ReadingV1,
    Source,
    Wish,
    ground,
    has_content,
    unique_at,
)
from quotemem.core.forget_reword import (
    _DANGLING,  # pyright: ignore[reportPrivateUsage]
    _REMOVABLE,  # pyright: ignore[reportPrivateUsage]
    _STARTS,  # pyright: ignore[reportPrivateUsage]
    LIST_JOINS,
    Projection,
    code_ranges,
    listed_values,
    reworded_statement,
)
from quotemem.core.forgotten_names import written_form
from quotemem.core.judge_structure import (
    _DETERMINERS,  # pyright: ignore[reportPrivateUsage]
    _POSSESSIVES,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.recall_agent import content_terms, sentences
from quotemem.core.statement import canonical_statement, token_contained, token_seq, token_spans

_SEPARATORS = ",，、"
_SEPARATED: Final = re.compile(rf"\s*[{_SEPARATORS}]\s*")
_BESIDE: Final = re.compile(rf"\s*[{_SEPARATORS}]\s*|\s+")
"""What stands between two members of a list where no word joins them. In a quote whose
statement gives the whole list, a space is enough ("leeks onions radishes")."""
_OWN_WORDS: Final = _STARTS | _DETERMINERS | _POSSESSIVES - {"s"}
_OWNER: Final = re.compile(
    rf"(?:(?:{'|'.join(sorted(_STARTS))})\s+)?\w+['’]s\s+"
    rf"|(?:{'|'.join(sorted(_POSSESSIVES - {'s'}))})\s+", re.IGNORECASE)
"""Whose a thing is: "the user's", "Ana's", "my"."""
_CARRIED: Final = frozenset(
    word for word in _REMOVABLE if _DANGLING.fullmatch(word)) - _STARTS - {"and"}
"""The connectors a value's phrase takes with it ("at the mill", "from Leeds") that also leave
a sentence dangling when they end it: the prepositions of `_REMOVABLE`, without its articles
and its conjunction."""


@dataclass(frozen=True, slots=True)
class Cut:
    """One revision's preview. A missing statement takes the head and lists lost keep IDs."""

    memory_id: str
    revision_id: str
    statement: str | None = field(repr=False)
    support: tuple[QuoteSpanV1, ...]
    removed: tuple[QuoteSpanV1, ...]
    lost: tuple[str, ...]


def _pair(text: str, left: str, right: str) -> bool:
    listing = listed_values(text)
    return bool(listing and listing.values == frozenset(map(str.casefold, (left, right))))


def shared_clause_choice(source: Source, asked: str) -> list[str]:
    """Name a coordinated pair for clarification, never as permission to edit.

    A missing connector makes an otherwise plausible split opaque. The same
    coordinated objects in the original clause and the head still witness a
    choice. Separate source sentences have their own support and use the cut.
    """
    if len(source.quotes) != 1:
        return []
    span, text = source.quotes[0]
    if len(text.encode()) != span.byte_end - span.byte_start or len(sentences(text)) != 1:
        return []
    quote = listed_values(text)
    head = listed_values(source.statement)
    if (not quote or not head or quote.label or head.label
            or len(quote.values) != 2 or len(head.values) != 2):
        return []
    endings = [v for v in quote.values & head.values
               if len(places := written_form(v, text)) == 1 and not token_seq(text[places[0][1]:])]
    if len(endings) != 1:
        return []
    right, = endings
    first, = quote.values - {right}
    other, = head.values - {right}
    # Take only a shared suffix at a word boundary. Labels are always
    # literal substrings and may include the article preceding a noun.
    size = 0
    for a, b in zip(reversed(first), reversed(other), strict=False):
        if a != b:
            break
        size += 1
    left = first[len(first) - size:].strip()
    if not token_contained(left, first) or not token_contained(left, other):
        return []
    # Identical tracks can keep the field name in the common suffix. Compare
    # whole codes on both sides so naming both never looks like naming one.
    if code_ranges(right) == [(0, len(right))]:
        codes = code_ranges(left)
        if len(codes) == 1 and codes[0][1] == len(left):
            left = left[codes[0][0]:]
    offsets = [written_form(v, text) for v in (left, right)]
    if any(len(matches) != 1 for matches in offsets):
        return []
    names = [text[start:end] for positions in offsets for start, end in positions]
    matches = [token_contained(v, asked) or token_contained(asked, v) for v in names]
    return names if sum(matches) == 1 else []


def _separate_values(source: Source, reading: ReadingV1) -> ReadingV1:
    """Recover two assertion boundaries when the proposal bundled their objects."""
    if [p.kind for p in reading.parts] not in ([RELATION, VALUE], [BEARER, RELATION, VALUE]):
        return reading
    joint = reading.parts[-1]
    text = source.quotes[0][1]
    spans = sentences(text)
    value = joint.value
    if (len(spans) != 2 or not value or value != joint.quoted_value
            or not joint.text.startswith(value) or not joint.quoted.startswith(value)
            or not text.rstrip(".。").endswith(joint.quoted)):
        return reading
    first, second = (text[i:j].rstrip(".。") for i, j in spans)
    prefix = first.removesuffix(value)
    if not first.endswith(value) or not prefix or not second.startswith(prefix):
        return reading
    other = second[len(prefix):]
    if not other or not _pair(joint.text, value, other):
        return reading
    left = joint.model_copy(update={"text": value, "quoted": value})
    right = joint.model_copy(update={"text": joint.text[len(value):].strip(), "quoted": other,
                                     "value": other, "quoted_value": other})
    return reading.model_copy(update={"parts": [*reading.parts[:-1], left, right]})


def parallel_parts(source: Source, reading: ReadingV1) -> Parts | None:
    """Align a coordinated head with two independently quoted assertions.

    A shared subject and predicate occur twice in the quote, so the ordinary
    unique-substring binding fails. Require the same prefix on both clauses,
    unique values in source order and a positive enumeration in the head.
    The first prefix supplies offsets for the ballot only. The cut keeps
    the entire clause that actually supports the surviving value.
    """
    if len(source.quotes) != 1:
        return None
    reading = _separate_values(source, reading)
    kinds = [item.kind for item in reading.parts]
    if kinds not in ([RELATION, VALUE, VALUE], [BEARER, RELATION, VALUE, VALUE]):
        return None
    relation, left, right = reading.parts[-3:]
    if (not all(p.required for p in reading.parts[:-2])
            or any(p.q for p in reading.parts)
            or any((p.value, p.quoted_value) not in (("", ""), (p.text, p.quoted))
                   for p in reading.parts[:-2])):
        return None
    a, b = left.value or left.text, right.value or right.text
    if any(
        (piece.quoted_value or piece.quoted) != value
        or not piece.text.endswith(value) or not token_seq(value)
        for piece, value in ((left, a), (right, b))
    ):
        return None
    span, text = source.quotes[0]
    spans = sentences(text)
    if len(spans) != 2 or len(text.encode()) != span.byte_end - span.byte_start:
        return None
    head = source.statement
    if (left.text != a or not head.rstrip(".。").endswith(right.text)
            or any(head.count(v) != 1 or text.count(v) != 1 for v in (a, b))):
        return None
    start = head.index(a)
    if not _pair(head[start:], a, b):
        return None
    first, second = (text[i:j].rstrip(".。") for i, j in spans)
    # A reader may attach the second predicate to its object, or mark
    # the first object as necessary to complete the shared predicate.
    # Only a complete, repeated assertion can stand in for a bare value.
    for piece, value, clause in ((left, a, first), (right, b, second)):
        if piece.quoted != value and (
            piece.quoted not in text or piece.quoted.strip(" .。") != clause
        ):
            return None
    prefix = first.removesuffix(a)
    if (not first.endswith(a) or second != prefix + b
            or not prefix.strip().endswith(relation.quoted)):
        return None
    subject = prefix.strip().removesuffix(relation.quoted).rstrip()
    lead = head[:start].rstrip()
    bearer, _, verb = lead.rpartition(" ")
    if (not subject or not bearer or not verb or not relation.quoted.strip()
            or not token_contained(relation.quoted, prefix)
            or not token_contained(a, first) or not token_contained(b, second)):
        return None
    # A repeated prefix cannot turn a different subject or a negation
    # into the bearer. Only the user's first-person form may differ.
    if (subject, relation.quoted) != (bearer, verb):
        action = user_verb(first)
        if (source.bearer != USER or len(token_seq(subject)) != 1
                or len(token_seq(relation.quoted)) != 1 or not action or action != user_verb(head)):
            return None
    if kinds[0] == BEARER:
        given = reading.parts[0]
        if (given.text, given.quoted, relation.text) != (bearer, subject, verb):
            return None
    elif relation.text != lead:
        return None
    parts: list[Part] = []
    phrases: tuple[tuple[PartKind, str, str], ...] = (
        (BEARER, bearer, subject), (RELATION, verb, relation.quoted),
        (VALUE, a, a), (VALUE, b, b),
    )
    for kind, phrase, quote in phrases:
        if head.count(phrase) != 1 or first.count(quote) != (0 if quote == b else 1):
            return None
        offset = len(head[:head.index(phrase)].encode())
        low = span.byte_start + len(text[:text.index(quote)].encode())
        bound = span.model_copy(update={"byte_start": low, "byte_end": low + len(quote.encode())})
        parts.append(Part(f"{reading.id}p{len(parts)}", kind, phrase, offset,
                          offset + len(phrase.encode()), bound, quote, phrase, quote))
    return Parts(source.memory_id, source.revision_id, source.bearer, head, tuple(parts),
                 (parts[0].id, parts[1].id), source.quotes)


def repeated_objects(source: Source, handle: str, asked: str) -> Parts | None:
    """Recover an offer from two complete clauses with the same subject and verb.

    This cannot choose an object. Require a literal request for one of
    the two clauses and the ordinary parallel alignment on both tracks.
    """
    if source.bearer != USER or len(source.quotes) != 1:
        return None
    _, text = source.quotes[0]
    spans = sentences(text)
    if len(spans) != 2:
        return None
    first, second = (text[i:j].rstrip(".。") for i, j in spans)
    if token_contained(first, asked) == token_contained(second, asked):
        return None
    words = first.split(maxsplit=2)
    if len(words) != 3 or not user_verb(first) or user_verb(first) != user_verb(second):
        return None
    subject, action, a = words
    prefix = first.removesuffix(a)
    if not second.startswith(prefix):
        return None
    b = second[len(prefix):]
    lead, found, _ = source.statement.partition(a)
    bearer, _, verb = lead.rstrip().rpartition(" ")
    if not found or not bearer or not verb or not b:
        return None
    phrases = ((BEARER, bearer, subject), (RELATION, verb, action), (VALUE, a, a), (VALUE, b, b))
    reading = ReadingV1.model_validate(dict(id=handle, parts=[
        dict(kind=k, text=t, quoted=q, q=0, value="", quoted_value="", required=k != VALUE)
        for k, t, q in phrases]))
    return parallel_parts(source, reading)


def shared_objects(source: Source, names: list[str], asked: str) -> Parts | None:
    """Bind two objects to one explicit predicate on the same two tracks.

    An enumeration alone is insufficient. The source must be one user's
    assertion. The object phrases and their connector must be identical
    on both tracks, with the same predicate before them.
    """
    if source.bearer != USER or len(names) != 2 or len(source.quotes) != 1 or source.time_text:
        return None
    span, text = source.quotes[0]
    head = source.statement
    a, b = names
    if not a or not b or a not in text or b not in text:
        return None
    if user_verb(text):
        prefix, found, _ = text.partition(a)
        subject, space, action = prefix.strip().partition(" ")
        lead, _, _ = head.partition(a)
        bearer, _, verb = lead.strip().rpartition(" ")
        first, second = a.split(), b.split()
        if (not found or not space or not bearer or not verb or not action or space in action
                or user_verb(text) != user_verb(head) or not prefix.endswith(space)
                or not lead.endswith(space) or len(first) != len(second)
                or not 1 <= len(first) <= 2 or first[:-1] != second[:-1]):
            return None
    else:
        # No word boundary separates the verb from its object. Require
        # the request itself to witness the boundary of the left object.
        subject, bearer = "我", "用户"
        if head.startswith(subject):
            bearer = subject
        if not text.startswith(subject) or not head.startswith(bearer):
            return None
        a = asked.strip(" .。")
        if not a or not names[0].endswith(a) or a not in text:
            return None
        prefix, lead = text.partition(a)[0], head.partition(a)[0]
        action, verb = prefix[len(subject):], lead[len(bearer):]
        if (not action or action != verb or len(action) > 3 or len(a) != len(b)
                or not all("\u4e00" <= c <= "\u9fff" for c in a + b + action)):
            return None
    tail = text[len(prefix):].rstrip(".。")
    if (not tail.startswith(a) or not tail.endswith(b) or not _pair(tail, a, b)
            or head[len(lead):].rstrip(".。") != tail
            or any(text.count(v) != 1 or head.count(v) != 1 or code_ranges(v) for v in (a, b))
            or not all(word.isalpha() for word in (*a.split(), *b.split(), action))
            or len(text.encode()) != span.byte_end - span.byte_start or len(sentences(text)) != 1):
        return None
    parts: list[Part] = []
    phrases: tuple[tuple[PartKind, str, str], ...] = (
        (BEARER, bearer, subject), (RELATION, verb, action), (VALUE, a, a), (VALUE, b, b))
    for kind, phrase, literal in phrases:
        start = len(head[:head.index(phrase)].encode())
        low = span.byte_start + len(text[:text.index(literal)].encode())
        bound = span.model_copy(update={"byte_start": low, "byte_end": low + len(literal.encode())})
        parts.append(Part(f"c0p{len(parts)}", kind, phrase, start, start + len(phrase.encode()),
                          bound, literal, phrase, literal))
    return Parts(source.memory_id, source.revision_id, USER, head, tuple(parts),
                 (parts[0].id, parts[1].id), source.quotes)


def _shared_cut(row: Parts, selected: set[str]) -> Cut | None:
    """Withhold the selected object and connector, without joining evidence bytes."""
    if len(row.sources) != 1 or len(row.parts) != 4:
        return None
    left, right = row.parts[-2:]
    if selected not in ({left.id}, {right.id}) or not left.quote or not right.quote:
        return None
    source = Source(row.memory_id, row.revision_id, row.bearer, row.statement, row.sources)
    if shared_objects(source, [left.value, right.value], left.value) != row:
        return None
    span, _ = row.sources[0]
    raw = row.statement.encode()
    if left.id in selected:
        start, end = left.quote.byte_start, right.quote.byte_start
        support = (span.model_copy(update={"byte_end": start}),
                   span.model_copy(update={"byte_start": end}))
        kept = raw[:left.start] + raw[right.start:]
    else:
        start, end = left.quote.byte_end, right.quote.byte_end
        support = (span.model_copy(update={"byte_end": start}),)
        kept = raw[:left.end] + raw[right.end:]
    removed = span.model_copy(update={"byte_start": start, "byte_end": end})
    return Cut(row.memory_id, row.revision_id, canonical_statement(kept.decode()),
               support, (removed,), ())


def _parallel_cut(row: Parts, selected: set[str]) -> Cut | None:
    if len(row.sources) != 1 or [p.kind for p in row.parts] != [BEARER, RELATION, VALUE, VALUE]:
        return None
    left, right = row.parts[-2:]
    if selected not in ({left.id}, {right.id}):
        return None
    span, text = row.sources[0]
    ranges = sentences(text)
    if len(ranges) != 2:
        return None
    prefix = text[:text.index(left.quoted)] if left.quoted in text else ""
    tail = row.statement.encode()[left.start:].decode()
    if (not prefix or not _pair(tail, left.value, right.value)
            or any(text[i:j].rstrip(".。") != prefix + part.quoted
                   for (i, j), part in zip(ranges, (left, right), strict=True))):
        return None
    spans = [span.model_copy(update={
        "byte_start": span.byte_start + len(text[:i].encode()),
        "byte_end": span.byte_start + len(text[:j].encode()),
    }) for i, j in ranges]
    drop = int(right.id in selected)
    keep = left if drop else right
    raw = row.statement.encode()
    kept = raw[:left.start] + keep.value.encode() + raw[right.end:]
    statement = canonical_statement(kept.decode())
    return Cut(row.memory_id, row.revision_id, statement, (spans[1 - drop],), (spans[drop],), ())


def retained_support(row: Parts, selected: set[str]) -> Parts:
    """Bind repeated subject and predicate to the assertion that will stay readable."""
    edit = _parallel_cut(row, selected)
    if edit is None or row.parts[-2].id not in selected:
        return row
    original, text = row.sources[0]
    start = edit.support[0].byte_start
    raw = text.encode()
    parts = list(row.parts)
    for i, part in enumerate(parts[:2]):
        if part.quote is None:
            return row
        offset = part.quote.byte_start - original.byte_start
        low = start + offset
        high = low + len(part.quoted.encode())
        if (high > edit.support[0].byte_end or
                raw[low - original.byte_start:high - original.byte_start] != part.quoted.encode()):
            return row
        quote = part.quote.model_copy(update={"byte_start": low, "byte_end": high})
        parts[i] = replace(part, quote=quote)
    return replace(row, parts=tuple(parts))


def _selected(rows: tuple[Parts, ...], wish: Wish) -> set[str]:
    """Require a partition of this exact snapshot before considering any edit."""
    if len({row.memory_id for row in rows}) != len(rows):
        return set()
    owners = {part.id: row for row in rows for part in row.parts}
    if len(owners) != sum(len(row.parts) for row in rows):
        return set()
    selected: set[str] = set()
    for target in wish.targets:
        for key in target.part_ids:
            row = owners.get(key)
            if row is None or row.bearer != target.bearer:
                return set()
            if target.whole and any(p.id not in target.part_ids for p in row.parts):
                return set()
            if not target.whole and any(p.quote is None for p in row.parts):
                return set()
            selected.add(key)
    if selected.intersection(wish.keep) or selected.union(wish.keep) != owners.keys():
        return set()
    return selected


def _before_object(row: Parts, part: Part) -> bool:
    """An optional value immediately before a required object leaves that object in place."""
    if part.kind != VALUE or part.id in row.required or part.value != part.text:
        return False
    at = row.parts.index(part) + 1
    if at == len(row.parts):
        return False
    following = row.parts[at]
    return (following.kind == VALUE and following.id in row.required
            and following.text == following.value
            and not row.statement.encode()[part.end:following.start].strip())


def _detachable(row: Parts, selected: set[str], lists: Sequence[Enumeration]) -> bool:
    """Refuse a detail packed with an argument the model did not separate.

    A bare complement immediately following a predicate can leave a dangling
    preposition or verb. Only a distinct connector or an independently kept
    object witnesses the boundary there. Use the existing fallback on doubt.
    What is left of a list stands where the list stood, and a list that goes is one object.
    """
    placed = {part.id for listed in lists
              for part in listed.parts[1 if listed.leaves_all(selected) else 0:]}
    previous: Part | None = None
    for part in row.parts:
        if part.id in placed and part.id in selected:
            continue
        if part.id not in selected:
            # A time adjunct cannot supply a missing argument of the relation.
            if part.kind != TIME:
                previous = part
            continue
        before, _, after = part.text.partition(part.value)
        # A measure of an activity can go while its time or place still qualifies the verb.
        if (part.kind == NUMBER and previous and previous.kind == RELATION
                and part.text == part.value and content_terms(previous.text)
                and any(p.id not in selected and p.kind in (PLACE, TIME) for p in row.parts)):
            continue
        if part.kind == COMPANION and token_seq(after):
            return False
        if (previous and previous.kind == RELATION and part.kind in (PLACE, VALUE, NAME, NUMBER)
                and not token_seq(before + after) and not _before_object(row, part)):
            return False
    return True


def _prefixes(parts: list[Part], selected: set[str], *, source: bool) -> set[str] | None:
    """Transfer a list introducer to the first survivor, independently on each side.

    In 'with tea and milk', move 'with' to 'milk' when removing 'tea'.
    In [和甲][、乙], keep 和 and drop 、. A comma before a list item
    belongs to that item and does not move to the next one.
    """
    split: set[str] = set()
    for kind, group in groupby(parts, key=lambda p: p.kind):
        if kind != COMPANION:
            continue
        members = list(group)
        first = members[0]
        kept = [p for p in members if p.id not in selected]
        if not kept or len(kept) == len(members):
            continue
        text, value = ((first.quoted, first.quoted_value) if source else (first.text, first.value))
        prefix = text.removesuffix(value)
        if first.id in selected:
            survivor = kept[0]
            phrase, inner = ((survivor.quoted, survivor.quoted_value) if source
                             else (survivor.text, survivor.value))
            if not text.endswith(value) or not phrase.endswith(inner):
                return None
            if not token_seq(prefix):
                if not prefix and " " in text.strip():
                    return None
                continue
            if phrase == inner and " " in inner.strip():
                return None
            split.update((first.id, survivor.id))
        elif not source and len(kept) == 1 and text.strip()[:1] in _SEPARATORS:
            # Dropping the final conjunction would turn a co-subject into an apposition.
            return None
    return split


def _ranges(
    parts: list[Part], selected: set[str], lists: Sequence[Enumeration], *, source: bool,
) -> list[tuple[int, int, bool]] | None:
    """Partition the exact phrase spans on one track into kept and removed intervals. The
    members of a list share its separators, so a list is cut in one piece."""
    prefixes = _prefixes(parts, selected, source=source)
    if prefixes is None:
        return None
    joined = {part.id: listed for listed in lists if listed.cited or not source
              for part in listed.parts}
    result: list[tuple[int, int, bool]] = []
    for index, part in enumerate(parts):
        if (listed := joined.get(part.id)) is not None:
            if part.id == listed.parts[0].id:
                result.extend(listed.pieces(selected, source=source))
            continue
        if source:
            assert part.quote is not None
            start, end = part.quote.byte_start, part.quote.byte_end
            text, value = part.quoted, part.quoted_value
        else:
            start, end = part.start, part.end
            # Statement gaps contain only spaces and punctuation. A list separator
            # belongs to the following member. Evidence gaps have no such guarantee.
            if index and part.kind == parts[index - 1].kind == COMPANION:
                start = parts[index - 1].end
            text, value = part.text, part.value
        if part.id in prefixes and text.endswith(value):
            inner = end - len(value.encode())
            if start < inner:
                result.append((start, inner, part.id not in selected))
                start = inner
        result.append((start, end, part.id in selected))
    return result


def _statement(row: Parts, ranges: list[tuple[int, int, bool]]) -> str:
    raw = row.statement.encode()
    # Remove from the right so the original byte coordinates stay valid.
    trailing = True
    for start, end, remove in reversed(ranges):
        if not remove:
            trailing = False
            continue
        left, right = raw[:start].decode(), raw[end:].decode()
        # A delimiter can fall in the gap between two grounded phrases. Remove a
        # dangling delimiter or the pair enclosing an apposition, preserving the stop.
        before, after = left.rstrip(), right.lstrip()
        if not before or (before[-1] in _SEPARATORS and after and after[0] in _SEPARATORS):
            left = before.rstrip(_SEPARATORS)
            right = after.lstrip(_SEPARATORS)
        elif trailing or (after and after[0] in _SEPARATORS):
            left = before.rstrip(_SEPARATORS)
        if trailing and not after:
            # The final phrase can own the sentence stop in the model reply.
            right = row.statement[len(row.statement.rstrip(".。!！?？")):]
        raw = (left + right).encode()
    return canonical_statement(raw.decode())


@dataclass(frozen=True, slots=True)
class ListBounds:
    """The ordered members and their character offsets, excluding shared separators."""

    text: str
    words: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]

    def without(self, gone: Set[int]) -> tuple[tuple[int, int], ...]:
        """The ranges that leave with the chosen members. A leading group takes its next
        separator. Every other member takes the preceding one."""
        spans, size = self.spans, len(self.spans)
        lead = next((at for at in range(size) if at not in gone), size)
        found = [(spans[0][0], spans[lead][0] if lead < size else spans[-1][1])] if lead else []
        for at in sorted(at for at in gone if at > lead):
            low, high = spans[at - 1][1], spans[at][1]
            if at - 1 in gone:
                low = found.pop()[0]
            found.append((low, high))
        return tuple(found)

    def lends_noun(self, gone: Set[int]) -> bool:
        """Whether the last member may take a noun with it that a remaining one needs ("red
        and green socks"). A remaining member needs none when it is as long, ends in the same
        word, or has an article, a preposition or a number of its own. Nor does a last member
        that is a name lend one ("Boston and New York")."""
        last = len(self.words) - 1
        if last not in gone or len(gone) > last:
            return False
        low, high = self.spans[last]
        tail = token_spans(self.text[low:high], original=True)
        if all(word.isdecimal() or self.text[low + at].isupper() for word, at, _ in tail):
            return False
        words = _bare_words(self.words[last])
        for at, word in enumerate(self.words):
            kept = _bare_words(word)
            if (at not in gone and kept == token_seq(word) and kept[-1] != words[-1]
                    and len(kept) < len(words)
                    and not (len(kept) > 1 and (kept[0].isdecimal() or kept[0] in _QUALIFIERS))):
                return True
        return False


def _bare_words(text: str) -> list[str]:
    """The words of a phrase without the article, owner or count it opens with ("car" of "the
    user's car" and of "my car")."""
    words = token_seq(text)
    while len(words) > 1 and words[0] in _OWN_WORDS:
        words = words[1:]
    return words[2:] if len(words) > 2 and words[1] == "s" else words


def list_bounds(text: str) -> ListBounds | None:
    """Locate each distinct member of a positive enumeration in source order."""
    parsed = listed_values(text, require_personal_label=False)
    if not parsed or parsed.label or denials(text):
        return None
    spans: list[tuple[int, int]] = []
    words: list[str] = []
    tokens = token_spans(text, original=True)
    at = 0
    candidates = sorted(parsed.values, key=len, reverse=True)
    for _ in candidates:
        if at >= len(tokens):
            return None
        start = tokens[at][1]
        word = next((w for w in candidates if text[start:start + len(w)].casefold() == w
                     and token_contained(w, text[start:])), None)
        if not word or word in words:
            return None
        end = start + len(word)
        words.append(word)
        spans.append((start, end))
        at += len(token_seq(word))
        if len(words) == len(parsed.values) - 1:
            if at >= len(tokens) or tokens[at][0] not in LIST_JOINS:
                return None
            at += 1
    if at != len(tokens):
        return None
    return ListBounds(text, tuple(words), tuple(spans))


def strands_member(statement: str, after: str) -> bool:
    """Whether the end that leaves a statement is the last of a list, with a noun that what
    stays of the list needs (`ListBounds.lends_noun`)."""
    told, left = token_spans(statement, original=True), token_seq(after)
    if not 0 < len(left) < len(told) or [word for word, _, _ in told[:len(left)]] != list(left):
        return False
    text = statement.rstrip(".。")
    for _, start, _ in reversed(told[:len(left)]):
        if bounds := list_bounds(text[start:]):
            return bounds.lends_noun({at for at, (_, end) in enumerate(bounds.spans)
                                      if start + end > told[len(left)][1]})
    return False


_Phrase = tuple[int, int, str, str]
"""A part on one track: its first and last byte, its words and the value in them."""


@dataclass(frozen=True, slots=True)
class _Track:
    """The bytes of a list on the statement or in a quote. An introducer that only the first
    member has stands before the list and is of all of them ("in" of "in Rome and Oslo")."""

    start: int
    first: int
    end: int
    bounds: ListBounds
    joined: bool

    def gone(self, members: Set[int]) -> tuple[tuple[int, int], ...]:
        """The byte ranges that leave with these members, by their order in the list."""
        if len(members) == len(self.bounds.words):
            return (self.start, self.end),
        text = self.bounds.text
        return tuple((self.first + len(text[:low].encode()), self.first + len(text[:high].encode()))
                     for low, high in self.bounds.without(members))


def introducer(kind: PartKind, phrase: str) -> int:
    """The length of what a member opens with that can hold for the ones after it as well: a
    preposition or an owner, with the space after it ("in Rome and Oslo", "my car and bike")."""
    words = phrase.lstrip(_SEPARATORS + " ")
    if (join := next((j for j in LIST_JOINS if words.startswith(f"{j} ")), None)) is not None:
        words = words[len(join):].lstrip()
    word, space, rest = words.partition(" ")
    if space and rest and word.casefold() in _QUALIFIERS:
        return len(phrase) - len(rest.lstrip())
    if (owner := _OWNER.match(words)) and owner.end() < len(words):
        return len(phrase) - len(words) + owner.end()
    found = re.match(_PLACE_BEFORE, words) if kind == PLACE and not words.isascii() else None
    return len(phrase) - len(words) + found.end() if found and found.end() < len(words) else 0


def _set_apart(
    raw: bytes, first: int, phrases: Sequence[_Phrase], between: re.Pattern[str],
) -> ListBounds | None:
    """A list without a word before its last member ("leeks, onions, radishes"): each phrase is
    a member, and nothing but ``between`` stands between two of them."""
    text = raw[first:phrases[-1][1]].decode()
    spans: list[tuple[int, int]] = []
    for low, high, _, _ in phrases:
        start, end = (len(raw[first:max(at, first)].decode()) for at in (low, high))
        member = text[start:end]
        start += len(member) - len(member.lstrip(_SEPARATORS + " "))
        if start >= end or spans and not between.fullmatch(text[spans[-1][1]:start]):
            return None
        spans.append((start, end))
    words = tuple(text[low:high].casefold() for low, high in spans)
    if len(set(words)) < len(words) or denials(text) or any(
            token_seq(word)[:1] and token_seq(word)[0] in LIST_JOINS for word in words):
        return None
    return ListBounds(text, words, tuple(spans))


def _track(
    raw: bytes, kind: PartKind, phrases: Sequence[_Phrase],
    between: re.Pattern[str] | None = None,
) -> _Track | None:
    """Each member occupies its own phrase. Only an article, an owner, a count, a preposition
    or a prefix that all of them share may precede its value. ``between`` tells what sets them
    apart where no word joins them (`_set_apart`)."""
    start, end = phrases[0][0], phrases[-1][1]
    previous = start
    for low, high, phrase, _ in phrases:
        if not 0 <= previous <= low < high <= len(raw) or raw[low:high] != phrase.encode():
            return None
        previous = high
    own = [introducer(kind, phrase) for _, _, phrase, _ in phrases]
    if own[0] and any(own[1:]) and not all(own):
        return None
    first = start + (0 if any(own[1:]) else len(phrases[0][2][:own[0]].encode()))
    text = raw[first:end].decode()
    joined = list_bounds(text)
    bounds = joined or between and _set_apart(raw, first, phrases, between)
    if not bounds or len(bounds.words) != len(phrases):
        return None
    prefixes: set[str] = set()
    for (low, high, _, value), (a, b) in zip(phrases, bounds.spans, strict=True):
        if low > first + len(text[:a].encode()) or first + len(text[:b].encode()) > high:
            return None
        member = text[a:b]
        if value in member and token_contained(value, member):
            prefix = _bare_words(member.partition(value)[0] + "x")[:-1]
        elif token_contained(member, value):
            prefix = []
        else:
            return None
        prefixes.add("" if set(prefix) <= _QUALIFIERS else " ".join(prefix))
    return _Track(start, first, end, bounds, joined is not None) if len(prefixes) == 1 else None


@dataclass(frozen=True, slots=True)
class Enumeration:
    """Neighbouring parts that are the members of one list, on the statement and, where the
    quote lists them too, in the quote."""

    parts: tuple[Part, ...]
    said: _Track
    cited: _Track | None
    source: QuoteSpanV1 | None
    object_stays: bool

    def members(self, selected: Set[str]) -> frozenset[int]:
        """The chosen members, by their order in the list."""
        return frozenset(at for at, part in enumerate(self.parts) if part.id in selected)

    def leaves_all(self, selected: Set[str]) -> bool:
        """Whether the whole list goes and nothing stands in its place."""
        return not self.object_stays and len(self.members(selected)) == len(self.parts)

    def lends_noun(self, selected: Set[str]) -> bool:
        """Whether a remaining member may lose the noun it shares (`ListBounds.lends_noun`)."""
        return not self.object_stays and self.said.bounds.lends_noun(self.members(selected))

    def loses_noun(self, row: Parts, selected: Set[str]) -> bool:
        """A shared noun may also be a separate phrase after the last member."""
        if self.lends_noun(selected):
            return True
        if self.leaves_all(selected) or self.object_stays:
            return False
        following = next((part for part in row.parts if part.start >= self.said.end), None)
        if (not following or following.id not in selected or following.kind not in (NAME, VALUE)
                or following.text != following.value or introducer(PLACE, following.text)):
            return False
        raw = row.statement.encode()
        if raw[self.said.end:following.start].strip():
            return False
        together = list_bounds(raw[self.said.first:following.end].decode())
        return bool(together and len(together.words) == len(self.parts)
                    and together.lends_noun({len(self.parts) - 1}))

    def pieces(self, selected: Set[str], *, source: bool) -> list[tuple[int, int, bool]]:
        """The list in kept and removed intervals, on the statement or in the quote."""
        track = self.cited if source and self.cited else self.said
        gone = self.members(selected)
        found: list[tuple[int, int, bool]] = []
        at = track.start
        for low, high in track.gone(gone) if gone else ():
            if at < low:
                found.append((at, low, False))
            found.append((low, high, True))
            at = high
        if at < track.end:
            found.append((at, track.end, False))
        return found

    @property
    def place(self) -> QuoteSpanV1 | None:
        """Where the quote gives the whole list."""
        return self.source and self.cited and self.source.model_copy(update={
            "byte_start": self.cited.start, "byte_end": self.cited.end})

    def withheld(self, selected: Set[str]) -> tuple[QuoteSpanV1, ...]:
        """What leaves the quoted list with the chosen members."""
        if self.source is None or not self.members(selected):
            return ()
        return tuple(self.source.model_copy(update={"byte_start": low, "byte_end": high})
                     for low, high, gone in self.pieces(selected, source=True) if gone)


def _same_members(said: ListBounds, cited: ListBounds) -> bool:
    """Whether a quote gives the members in the order of the statement. Its words for one of
    them can differ, as the reading bound them, but none may stand in another member there."""
    ours, theirs = ([set(_bare_words(word)) for word in side.words] for side in (said, cited))
    return len(ours) == len(theirs) and not any(
        (one - other) & word for mine, given in ((ours, theirs), (theirs, ours))
        for at, (one, other) in enumerate(zip(mine, given, strict=True))
        for word in (*given[:at], *given[at + 1:]))


def itemized(source: Source, reading: ReadingV1) -> ReadingV1:
    """The reading with the members of a list told apart, where it gives several of them as one
    phrase, or the word that joins them as a phrase of its own. The statement and the quote
    both show the members, whatever the reader took for one."""
    statement = source.statement
    placed = [(at, piece) for piece in reading.parts if has_content(piece.text)
              if (at := unique_at(statement, piece.text)) is not None and piece.q < len(
                  source.quotes)]
    if len(placed) != sum(has_content(piece.text) for piece in reading.parts):
        return reading
    placed.sort(key=lambda pair: pair[0])
    found: list[PhraseV1] = []
    for syntax, run in groupby(placed, key=lambda pair: pair[1].kind in (BEARER, RELATION)):
        pairs = list(run)
        while pairs:
            size, told = 1, [pairs[0][1]]
            for length in range(0 if syntax else len(pairs), 0, -1):
                if members := _members(source, pairs[:length]):
                    size, told = length, members
                    break
            found += told
            del pairs[:size]
    if found == [piece for _, piece in placed]:
        return reading
    return reading.model_copy(update={"parts": found})


def _members(source: Source, pairs: Sequence[tuple[int, PhraseV1]]) -> list[PhraseV1]:
    """The members of the list that neighbouring phrases of a reading tell together, each with
    the word that joins it; none where the reading tells them apart, or needs them all."""
    first, last = pairs[0], pairs[-1]
    said = _run_of(source.statement, first[0], last[0] + len(last[1].text))
    text = source.quotes[first[1].q][1]
    places = [(at, at + len(piece.quoted)) for _, piece in pairs
              if piece.q == first[1].q and (at := unique_at(text, piece.quoted)) is not None]
    if (said is None or len(places) != len(pairs) or all(piece.required for _, piece in pairs)
            or places != sorted(places)):
        return []
    cited = _run_of(text, places[0][0], places[-1][1])
    if cited is None or not _same_members(said[1], cited[1]):
        return []
    held = [sum(at <= said[0] + low and said[0] + high <= at + len(piece.text)
                for low, high in said[1].spans) for at, piece in pairs]
    if not any(count > 1 or not count and set(token_seq(piece.text)) <= set(LIST_JOINS)
               for count, (_, piece) in zip(held, pairs, strict=True)):
        return []
    members = [piece for count, (_, piece) in zip(held, pairs, strict=True) if count]
    kinds = {piece.kind for piece in members}
    if len(kinds) != 1 or COMPANION in kinds or NAME in kinds and len(pairs) == 1:
        return []  # "Simon and Garfunkel", given as one name, is one.
    return [members[0].model_copy(update={
        "text": phrase, "quoted": quoted, "value": value, "quoted_value": quoted_value,
        "required": False}) for (phrase, value), (quoted, quoted_value) in zip(
            _phrases_of(*said), _phrases_of(*cited), strict=True)]


def _run_of(text: str, start: int, end: int) -> tuple[int, ListBounds] | None:
    """Where the words between two places start, and the list they are."""
    start += len(text[start:end]) - len(text[start:end].lstrip(f" {_SEPARATORS}"))
    bounds = list_bounds(text[start:end].rstrip(f" {_SEPARATORS}.。!！?？"))
    return bounds and (start, bounds)


def _phrases_of(start: int, bounds: ListBounds) -> list[tuple[str, str]]:
    """Each member of a list with the word that joins it, and the member alone."""
    found: list[tuple[str, str]] = []
    before = 0
    for low, high in bounds.spans:
        found.append((bounds.text[before:high].lstrip(f" {_SEPARATORS}"), bounds.text[low:high]))
        before = high
    return found


def _listed(row: Parts, parts: tuple[Part, ...], *, object_stays: bool) -> Enumeration | None:
    """Two comma phrases need an explicit list of the same members in the source."""
    kind = parts[0].kind
    said = _track(row.statement.encode(), kind, [(p.start, p.end, p.text, p.value) for p in parts],
                  _SEPARATED)
    if said is None:
        return None
    pair = len(parts) == 2 and not said.joined
    if pair and len(row.sources) != 1:
        return None
    if not row.sources:
        return Enumeration(parts, said, None, None, object_stays)
    held = [next((at for at, (span, _) in enumerate(row.sources)
                  if part.quote and part.quote.evidence_id == span.evidence_id
                  and span.byte_start <= part.quote.byte_start
                  and part.quote.byte_end <= span.byte_end), -1) for part in parts]
    if -1 in held:
        return None
    if len(set(held)) > 1:
        # Each quote tells its own members, and no list there joins them.
        return Enumeration(parts, said, None, None, object_stays)
    span, text = row.sources[held[0]]
    raw = text.encode()
    if len(raw) != span.byte_end - span.byte_start:
        return None
    cited = _track(raw, kind, [(p.quote.byte_start - span.byte_start,
                                p.quote.byte_end - span.byte_start, p.quoted, p.quoted_value)
                               for p in parts if p.quote], _BESIDE)
    if pair and (not cited or not cited.joined or said.bounds.words != cited.bounds.words):
        return None
    if cited is not None and _same_members(said.bounds, cited.bounds):
        low = span.byte_start
        return Enumeration(parts, said, replace(cited, start=cited.start + low,
                                                first=cited.first + low, end=cited.end + low),
                           span, object_stays)
    translated = all(p.value.isascii() != p.quoted_value.isascii() for p in parts)
    return Enumeration(parts, said, None, None, object_stays) if translated else None


def enumerations(row: Parts) -> tuple[Enumeration, ...]:
    """The lists among the parts of a memory: neighbours of one kind that the statement, and
    the one quote they stand in, enumerate. A noun after the list is no member of it ("Greek
    and Thai" of "Greek and Thai restaurants")."""
    found: list[Enumeration] = []
    for kind, group in groupby(row.parts, key=lambda part: part.kind):
        parts = tuple(group)
        if kind not in (VALUE, NAME, PLACE, TIME) or len(parts) < 2:
            continue
        listed = _listed(row, parts, object_stays=False)
        if listed is None and len(parts) > 2 and parts[-2].end < parts[-1].start:
            listed = _listed(row, parts[:-1], object_stays=parts[-1].id in row.required)
        if listed is not None:
            found.append(listed)
    return tuple(found)


def _strands_join(row: Parts, selected: set[str], lists: Sequence[Enumeration]) -> bool:
    """Whether a cut puts a conjunction behind something it does not join ("sees the dentist
    and June 7"). Lists and companions pass theirs on."""
    listed = {part.id for one in lists for part in one.parts if one.members(selected)}
    before: Part | None = None
    cut_here = False
    for part in row.parts:
        if part.id in selected:
            cut_here = True
            continue
        if (cut_here and before is not None and before.kind != part.kind
                and part.kind != COMPANION and part.id not in listed
                and token_seq(part.text)[:1] and token_seq(part.text)[0] in LIST_JOINS):
            return True
        before, cut_here = part, False
    return False


def statement_without(row: Parts, selected: set[str]) -> str | None:
    """The statement left when the selected optional phrases go; None when one of them is no
    optional phrase or cannot leave cleanly. Reads the statement's own split only."""
    remaining = {p.kind for p in row.parts if p.id not in selected}
    if not selected or not {BEARER, RELATION} <= remaining or selected.intersection(row.required):
        return None
    lists = enumerations(row)
    ranges = _ranges(list(row.parts), selected, lists, source=False)
    if (ranges is None or not _detachable(row, selected, lists)
            or _strands_join(row, selected, lists)
            or any(listed.loses_noun(row, selected) for listed in lists)):
        return None
    return _statement(row, ranges)


def bound_lists(
    row: Parts, selected: Set[str],
) -> Iterator[tuple[str, tuple[QuoteSpanV1, ...], tuple[tuple[Part, str], ...]]]:
    """What a memory says without members of one list and the other chosen phrases, the bytes
    the members take from the quote, and each other phrase with what the memory says without
    it alone. The kinds of the phrases are unknown: every run of neighbours that is one list
    on both sides is read, the longest first."""

    def left(gone: set[str], listed: Enumeration) -> str:
        ranges = _ranges(list(row.parts), gone, (listed,), source=False)
        return _statement(row, ranges) if ranges else row.statement

    size = len(row.parts)
    for length in range(size, 1, -1):
        for low in range(size - length + 1):
            run = row.parts[low:low + length]
            for kind in (VALUE, PLACE) if any(part.id in selected for part in run) else ():
                listed = _listed(row, tuple(replace(p, kind=kind) for p in run), object_stays=False)
                if (listed is None or listed.leaves_all(selected)
                        or listed.loses_noun(row, selected)):
                    continue
                if taken := listed.withheld(selected):
                    yield left(set(selected), listed), taken, tuple(
                        (part, left({part.id}, listed)) for part in row.parts
                        if part.id in selected and part not in run)


def denied(statement: str, before: str) -> bool:
    """Whether what follows ``before`` is denied by the statement: "no longer works at the
    dairy" without the dairy says the person stopped working. What a contrast sets apart as
    replaced is no denial of the rest."""
    return replaced_part(statement) is None and negated(before)


def optional_details(row: Parts) -> tuple[Parts, tuple[Part, ...]]:
    """The details a statement can lose one by one and still read as a sentence.

    A detail that names its connector ("at" of "at the mill") leaves by itself. One that
    does not, right after the predicate, can leave a required object in place, or the rest of
    the list it is a member of (`enumerations`). Otherwise
    the renderer must take out the same words. Beside a value the
    statement calls replaced ("in Leeds now, not in York"), only what stands after it is a
    detail: the rest belongs to the contrast. Nothing behind a denial is one (`denied`).

    Returns:
        The row with each such connector told apart, for `statement_without`, and the
        details in the order they stand.
    """
    if not {BEARER, RELATION} <= {part.kind for part in row.parts}:
        return row, ()
    row = _handed(row)
    row = replace(row, parts=tuple(_connected(row, part) for part in row.parts))
    # A sentence needs one member of a list, whichever: none is required beside an optional one.
    row = replace(row, required=tuple(key for key in row.required if not any(
        key in (ids := {part.id for part in listed.parts}) and ids - set(row.required)
        for listed in enumerations(row))))
    told = replaced_part(row.statement)
    start = 0 if told is None else len(row.statement[:row.statement.find(told[1])
                                                     + len(told[1])].encode())
    members = {part.id for listed in enumerations(row) for part in listed.parts}
    found: list[Part] = []
    for part in row.parts:
        after = statement_without(row, {part.id})
        before = row.statement.encode()[:part.start].decode()
        if (after is None or after == row.statement or part.start < start
                or denied(row.statement, before) or part.id not in members
                and not _before_object(row, part)
                and (_DANGLING.search(before) or not _apart(row, part))):
            continue
        found.append(part)
    return row, tuple(found)


def _handed(row: Parts) -> Parts:
    """Give a relation's last word to the bare detail right after it, when that word is a
    connector the detail's phrase takes with it (`_CARRIED`).

    A reading can end the relation with the connector ("works at" | "the mill" | "in Leeds").
    The bare detail then cannot leave alone, though "at the mill" can. The word moves only
    where the relation keeps a content word without it, the detail follows with nothing but
    space between them, is no required part, names no connector of its own, and another
    detail stands after it: the relation never stays with nothing to complete it. The quote
    gives the word over too, where it shows the same word right before the detail's quote;
    otherwise the quote's spans stay as they are.
    """
    parts = list(row.parts)
    raw = row.statement.encode()
    for at, relation in enumerate(parts[:-1]):
        detail = parts[at + 1]
        if (relation.kind != RELATION or relation.value != relation.text
                or detail.kind not in (PLACE, VALUE, NAME, NUMBER)
                or detail.id in row.required
                or token_seq(detail.text.partition(detail.value)[0])
                or not any(p.kind not in (BEARER, RELATION) for p in parts[at + 2:])
                or raw[relation.end:detail.start].strip()):
            continue
        cut = _last_connector(relation.text)
        if cut is None:
            continue
        head, word = cut
        start = relation.start + len(relation.text[:word].encode())
        parts[at] = replace(relation, text=head, value=head,
                            end=relation.start + len(head.encode()))
        parts[at + 1] = replace(detail, start=start,
                                text=raw[start:detail.end].decode())
        if (quoted := _handed_quote(row, relation, detail, token_seq(
                relation.text[word:])[0])) is not None:
            parts[at] = replace(parts[at], quote=quoted[0], quoted=quoted[1],
                                quoted_value=quoted[1])
            parts[at + 1] = replace(parts[at + 1], quote=quoted[2], quoted=quoted[3])
    return replace(row, parts=tuple(parts))


def _last_connector(text: str) -> tuple[str, int] | None:
    """``text`` without its last word and where that word starts, when the word is a
    `_CARRIED` connector ending ``text`` and a content word stays before it."""
    words = token_spans(text, original=True)
    if len(words) < 2 or words[-1][0] not in _CARRIED or text[words[-1][2]:]:
        return None
    word = words[-1][1]
    head = text[:word].rstrip()
    if not content_terms(head) or head == text[:word]:
        return None
    return head, word


def repeated_activity(row: Parts, requests: Sequence[str]) -> Parts:
    """Keep the object of a repeated activity outside the companion's phrase.

    In "pick | berries with Ana", the companion's value is Ana. Move berries
    to the action only where both tracks agree and the request repeats it.
    """
    if len(row.sources) != 1 or len(row.parts) < 3:
        return row
    actor, action, companion, *rest = row.parts
    told, given = action.quote, companion.quote
    if ((actor.kind, action.kind, companion.kind) != (BEARER, RELATION, COMPANION)
            or companion.id in row.required or told is None or given is None
            or not companion.text.endswith(companion.value)
            or not companion.quoted.endswith(companion.quoted_value)
            or _bare_words(companion.value) != _bare_words(companion.quoted_value)):
        return row
    lead = companion.text.removesuffix(companion.value)
    if not lead.endswith(" ") or lead != companion.quoted.removesuffix(companion.quoted_value):
        return row
    split = _last_connector(lead.rstrip())
    if split is None or not _bound(row, *row.sources[0]):
        return row
    head, start = split
    spoken = action.quoted + " " + head
    if (row.statement.encode()[action.end:companion.start] != b" "
            or given.byte_start != told.byte_end + 1
            or not any(token_contained(spoken, words) for words in requests)):
        return row
    kept = action.text + " " + head
    moved = len(lead[:start].encode())
    action = replace(action, text=kept, value=kept, end=action.start + len(kept.encode()),
                     quoted=spoken, quoted_value=spoken, quote=told.model_copy(update={
                         "byte_end": told.byte_start + len(spoken.encode())}))
    companion = replace(companion, text=companion.text[start:], start=companion.start + moved,
                        quoted=companion.quoted[start:], quote=given.model_copy(update={
                            "byte_start": given.byte_start + moved}))
    result = replace(row, parts=(actor, action, companion, *rest))
    return result if _bound(result, *row.sources[0]) else row


def _handed_quote(
    row: Parts, relation: Part, detail: Part, connector: str,
) -> tuple[QuoteSpanV1, str, QuoteSpanV1, str] | None:
    """The relation's and the detail's quote spans and words with ``connector`` moved from one
    to the other, or None where the relation's quote does not end with it right before the
    detail's quote, with nothing but space between them."""
    told, given = relation.quote, detail.quote
    if (told is None or given is None or told.evidence_id != given.evidence_id
            or relation.quoted != relation.quoted_value or told.byte_end > given.byte_start):
        return None
    cut = _last_connector(relation.quoted)
    if cut is None or token_seq(relation.quoted[cut[1]:]) != [connector]:
        return None
    head, word = cut
    for span, text in row.sources:
        raw = text.encode()
        if (span.evidence_id != told.evidence_id or len(raw) != span.byte_end - span.byte_start
                or not span.byte_start <= told.byte_start <= given.byte_end <= span.byte_end):
            continue
        low = span.byte_start
        if (raw[told.byte_start - low:told.byte_end - low] != relation.quoted.encode()
                or raw[told.byte_end - low:given.byte_start - low].strip()):
            return None
        start = told.byte_start + len(relation.quoted[:word].encode())
        return (told.model_copy(update={"byte_end": told.byte_start + len(head.encode())}), head,
                given.model_copy(update={"byte_start": start}),
                raw[start - low:given.byte_end - low].decode())
    return None


def _apart(row: Parts, part: Part) -> bool:
    """Whether a phrase is beside the predicate and not its bare object, and can leave a list
    without leaving half of its connector behind."""
    at = row.parts.index(part)
    words = token_seq(part.text)
    connector = token_seq(part.text.partition(part.value)[0])
    if part.kind == COMPANION and at + 1 < len(row.parts) and (
            row.parts[at + 1].kind == COMPANION and len(connector) > 1):
        return False
    if part.kind in (TIME, NUMBER) or not at or row.parts[at - 1].kind != RELATION:
        return True
    return bool(connector) and words[0] not in _STARTS


def _connected(row: Parts, part: Part) -> Part:
    """Separate a quoted value or one that renders exactly the same loss as the whole phrase."""
    if part.kind in (BEARER, RELATION) or part.text != part.value:
        return part
    value = part.quoted_value
    if (part.quoted == part.text and value and value != part.text
            and part.text.count(value) == 1 and part.text.endswith(value)
            and token_contained(value, part.text)):
        return replace(part, value=value)
    if part.kind != TIME:
        raw = row.statement.encode()
        left = canonical_statement(raw[:part.start].decode().rstrip() + raw[part.end:].decode())
        words = token_spans(part.text, original=True)
        for _, start, _ in words[1:]:
            suffix = part.text[start:words[-1][2]]
            if reworded_statement(row.statement, names={}, values=[suffix]) == (left, None):
                return replace(part, value=suffix)
    return part


def _preview(row: Parts, selected: set[str]) -> Cut | None:
    statement = None
    remaining = {p.kind for p in row.parts if p.id not in selected}
    if {BEARER, RELATION} <= remaining and not selected.intersection(row.required):
        if paired := _parallel_cut(row, selected) or _shared_cut(row, selected):
            return paired
        if (statement := statement_without(row, selected)) is None:
            return None
    kept: list[QuoteSpanV1] = []
    removed: list[QuoteSpanV1] = []
    lists = enumerations(row)
    sources = sorted((p.quote.evidence_id, p.quote.byte_start, p)
                     for p in row.parts if p.quote is not None)
    for evidence_id, group in groupby(sources, key=lambda t: t[0]):
        parts = [p for _, _, p in group]
        spans = _ranges(parts, selected, lists, source=True)
        if spans is None:
            return None
        for start, end, remove in spans:
            span = QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end)
            (removed if remove else kept).append(span)
    return Cut(row.memory_id, row.revision_id, statement, tuple(kept) if statement else (),
               tuple(removed), () if statement else _lost(row, selected))


def _lost(row: Parts, selected: set[str]) -> tuple[str, ...]:
    return tuple(p.id for p in row.parts if p.id not in selected)


def cut(rows: tuple[Parts, ...], wish: Wish) -> tuple[Cut, ...]:
    """Preview changes in snapshot order on parts validated against the bound source.

    The caller rechecks the revision and evidence bytes before writing. Only the
    identified phrases grant authority to cut, even when the wish names more values.
    Return no edits for an unsafe split. The caller then retains the original plan.
    """
    if wish.unclear is not None or not wish.targets:
        return ()
    selected = _selected(rows, wish)
    if not selected:
        return ()
    edits: dict[str, Cut] = {}
    for row in rows:
        if any(p.id in selected for p in row.parts):
            preview = _preview(row, selected)
            if preview is None:
                return ()
            edits[row.memory_id] = preview
    removed: dict[str, list[QuoteSpanV1]] = {}
    for edit in edits.values():
        for span in edit.removed:
            removed.setdefault(span.evidence_id, []).append(span)
    result: list[Cut] = []
    for row in rows:
        edit = edits.get(row.memory_id)
        support = edit.support if edit else tuple(p.quote for p in row.parts if p.quote)
        if any(span.byte_start < other.byte_end and other.byte_start < span.byte_end
               for span in support for other in removed.get(span.evidence_id, ())):
            # The preview must include every dependent loss. Never enlarge the evidence
            # cut to encompass independent parts of the affected head.
            result.append(Cut(row.memory_id, row.revision_id, None, (),
                              edit.removed if edit else (), _lost(row, selected)))
        elif edit is not None:
            result.append(edit)
    return tuple(result)


def _bound(row: Parts, span: QuoteSpanV1, text: str) -> bool:
    """Both byte tracks must still be the ones offered to the reader."""
    raw = text.encode()
    if len(raw) != span.byte_end - span.byte_start:
        return False
    if row.sources != ((span, text),):
        return False
    statement = row.statement.encode()
    for part in row.parts:
        source = part.quote
        if (source is None or source.evidence_id != span.evidence_id
                or source.byte_start < span.byte_start or source.byte_end > span.byte_end):
            return False
        start, end = source.byte_start - span.byte_start, source.byte_end - span.byte_start
        if (raw[start:end] != part.quoted.encode()
                or not 0 <= part.start < part.end <= len(statement)
                or statement[part.start:part.end] != part.text.encode()):
            return False
    return True


def omitted_interval(request: str, quote: str) -> tuple[int, int] | None:
    """Return the interior range omitted from an otherwise complete quotation.

    Token alignment is only a candidate. It confers no authority to edit.
    """
    words = token_seq(request)
    spans = token_spans(quote, original=True)
    source = [t for t, _, _ in spans]
    if len(source) < 3 or source[0] == source[-1]:
        return None
    if words.count(source[0]) != 1 or words.count(source[-1]) != 1:
        return None
    kept = words[words.index(source[0]):words.index(source[-1]) + 1]
    if not 2 <= len(kept) < len(source):
        return None
    gap = len(source) - len(kept)
    for pos, word in enumerate(kept):
        if source[pos] != word:
            if source[pos + gap:] == kept[pos:]:
                return spans[pos][1], spans[pos + gap - 1][2]
            break
    return None


def quoted_companion(source: Source, request: str) -> Parts | None:
    """Prove a single omitted participant from three independent surfaces.

    Require the speaker's own event repeated verbatim, one removable name,
    and the same assertion in the head apart from the speaker's designation.
    Ground the whole partition again. Never consume fragments of a bad ballot.
    """
    if source.bearer != USER or len(source.quotes) != 1:
        return None
    span, text = source.quotes[0]
    gap = omitted_interval(request, text)
    if not gap or len(sentences(text)) != 1:
        return None
    start, end = gap
    fragment = text[start:end]
    before, after = text[:start].rstrip(), text[end:].lstrip().rstrip(".。")
    head = source.statement
    if not after or text.count(fragment) != 1 or head.count(fragment) != 1:
        return None
    phrases: list[tuple[PartKind, str, str]]
    if user_verb(text):
        subject, _, predicate = before.partition(" ")
        bearer, _, _ = head.partition(" " + predicate + " " + fragment)
        connector, _, name = fragment.partition(" ")
        if (not predicate or user_verb(head) != user_verb(text)
                or connector.casefold() != "with" or not name.istitle()
                or not all(w.isalpha() for w in name.split())):
            return None
        for line in (text, head):
            rendered = reworded_statement(line, names={}, values=[name])
            if not rendered or rendered[0] != line.replace(fragment + " ", ""):
                return None
        # Ground the word boundary too. A first-person pronoun can recur
        # inside a proper name even when it occurs only once as a word.
        phrases = [(BEARER, bearer + " ", subject + " "), (RELATION, predicate, predicate),
                   (COMPANION, fragment, fragment), (VALUE, after, after)]
    else:
        subject = before
        bearer = head.partition(fragment)[0]
        listing = listed_values(text[:end])
        if not listing or subject not in listing.values or len(listing.values) != 2:
            return None
        name, = listing.values - {subject}
        if (subject != "我" or bearer not in (subject, "用户") or not name.isalpha()
                or not fragment.endswith(name) or not _pair(bearer + fragment, bearer, name)):
            return None
        phrases = [(BEARER, bearer, subject), (COMPANION, fragment, fragment),
                   (RELATION, after, after)]
    if (not bearer or head[len(bearer):].rstrip(".。") != text[len(subject):].rstrip(".。")
            or token_contained(name, request) or text.count(name) != 1
            or head.count(name) != 1 or code_ranges(name)):
        return None
    remainder = " ".join((text[:start] + text[end:]).split()).rstrip(".。")
    context = request.replace(remainder, " ")
    if (request.count(remainder) != 1 or not token_contained(remainder, request)
            or not (token_contained("who", context) or "谁" in context)):
        return None
    reading = ReadingV1.model_validate(dict(id="c0", parts=[
        dict(kind=k, text=t, quoted=q, q=0, required=k != COMPANION,
             value=name if k == COMPANION else "", quoted_value=name if k == COMPANION else "")
        for k, t, q in phrases]))
    row, = ground((("c0", source),), ForgetPartsReplyV1(rows=[reading]))
    return row if _bound(row, span, text) else None


def witnessed_remainder(row: Parts, selected: set[str], request: str) -> Parts:
    """A request can itself quote the complete activity without its companion.

    This never selects a part. Both tracks still have to support the cut and
    every surviving word must be backed by the original evidence at admission.
    """
    if len(selected) != 1 or not selected.intersection(row.required) or len(row.sources) != 1:
        return row
    part = next((p for p in row.parts if p.id in selected), None)
    span, text = row.sources[0]
    if (not part or part.kind != COMPANION or not part.quote or not _bound(row, span, text)
            or not {BEARER, RELATION} <= {p.kind for p in row.parts if p.id not in selected}):
        return row
    lo = part.quote.byte_start - span.byte_start
    hi = part.quote.byte_end - span.byte_start
    raw = text.encode()
    remainder = " ".join((raw[:lo] + raw[hi:]).decode().split())
    # Ignore only outer punctuation. In particular, a reordered list of
    # overlapping tokens or a missing place is not the person's own wording.
    while remainder and not remainder[-1].isalnum():
        remainder = remainder[:-1]
    if (not remainder or request.count(remainder) != 1 or not token_contained(remainder, request)
            or token_contained(part.quoted_value, remainder)):
        return row
    return replace(row, required=tuple(i for i in row.required if i not in selected))


def projection(
    rows: tuple[Parts, ...], wish: Wish, statement: str, span: QuoteSpanV1, text: str,
) -> Projection | None:
    """Offer the Writer a single bound detail when its ordinary projection declined.

    The original path takes one contiguous interval and one claim. Never widen
    either to cover a second value, a shared bearer or an unselected word.
    """
    matches = [row for row in rows if row.statement == statement]
    if len(matches) != 1 or not matches[0].bearer or not _bound(matches[0], span, text):
        return None
    row = matches[0]
    selected = {i for target in wish.targets for i in target.part_ids}
    details = [p for p in row.parts if p.id in selected]
    if len(details) != 1:
        return None
    part = details[0]
    edits = cut(rows, wish)
    edit = next((e for e in edits if e.memory_id == row.memory_id), None)
    if edit is None or not edit.statement or not edit.support or not edit.removed:
        return None
    raw = text.encode()
    first = edit.removed[0]
    end = first.byte_end
    for other in edit.removed[1:]:
        if raw[end - span.byte_start:other.byte_start - span.byte_start].strip():
            return None
        end = other.byte_end
    for sibling in rows:
        if sibling.bearer == row.bearer:
            continue
        if any(p.quote and p.quote.evidence_id == span.evidence_id
               and p.quote.byte_start < end and first.byte_start < p.quote.byte_end
               for p in sibling.parts):
            return None
    left = raw[:first.byte_start - span.byte_start].decode()
    right = raw[end - span.byte_start:].decode()
    if (token_contained(part.value, edit.statement)
            or token_contained(part.quoted_value, left + " " + right)):
        return None
    removed = QuoteSpanV1(evidence_id=span.evidence_id, byte_start=first.byte_start, byte_end=end)
    return Projection(value=part.value, statement=edit.statement, removed=removed,
                      support=edit.support, bearers=())
