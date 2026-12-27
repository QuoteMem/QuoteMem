"""Project a proposal onto the assertions and original bytes the request covers.

The inputs here precede vote promotion. A unit number binds an action together, never
its evidence. In particular a vote on one detail is not a judgment on its bearer.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from itertools import pairwise
from types import MappingProxyType

from quotemem.core.early_check import in_another_script, letter_scripts
from quotemem.core.ended_parts import replaced_part
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_consent import VOTE_NOT_ASKED, EffectAnswer
from quotemem.core.forget_detail import attribute_reworded
from quotemem.core.forget_left import asked_fact, untitled
from quotemem.core.forget_match import (
    chain_ties,
    direct_user_tie,
    negated,
    stated_role,
    told_tie,
)
from quotemem.core.forget_parts import BEARER, NAME, RELATION, has_content
from quotemem.core.forget_pick import IDENTITY, PART, UNRELATED
from quotemem.core.forget_reword import (
    existence_of,
    field_assignment,
    keeps_predicate,
    left_out,
    linked_projection,
    listed_values,
    member_removed,
    owned_by,
    owner_has,
    reworded_statement,
    thing_named,
    value_pattern,
)
from quotemem.core.forgotten_names import NEUTRAL, USER_TIE_PREFIX, gives_name, tie_of, user_tie
from quotemem.core.judge_structure import (
    _PLACE_PREPOSITIONS,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.own_name import own_statement, states_naming
from quotemem.core.placement import Placement, place
from quotemem.core.privacy import clause_pieces, clause_words, naming_value, support_words
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.relearn import other_person
from quotemem.core.statement import statement_digest, token_contained, token_seq
from quotemem.decide.policy import (
    SMALLER,
    TiePolicy,
    at_least,
    contested,
    even,
    full,
    one_mind,
    smaller_allowed,
    support,
    verdict,
    whole_allowed,
)
from quotemem.forget.coverage_aside import narrow_aside, supported_aside
from quotemem.forget.coverage_detail import DetailReadings
from quotemem.forget.effect import Effect
from quotemem.forget.guard import (
    bound_spans,
    coordinated_subject,
    denied_bearer,
    grounded_cut,
    paired_member_sources,
    same_statement,
    translated_cut,
    valid_edit,
)
from quotemem.forget.request_record import (
    ASKED,
    CUT,
    DROP_ASIDE,
    REWORD,
    SENTENCE_ONLY,
    WHOLE,
    BasisV1,
    ForgetRequestV1,
    UnitV1,
)
from quotemem.forget.seams import Classification, Proposal
from quotemem.forget.source_context import source_loss
from quotemem.forget.units import (
    CandidateRow,
    Offer,
    effect_key,
    initials_intro,
    lost_words,
    name_taken,
    refused_beside,
    remainder_key,
    said_in_order,
    standing,
    subtract_spans,
    support_left,
)

type Ballots = tuple[EffectAnswer, ...]
type Read = Callable[[Sequence[QuoteSpanV1]], Sequence[tuple[QuoteSpanV1, str]]]
type Keys = tuple[int, str]
type Retained = Mapping[QuoteSpanV1, tuple[str, bool]]


@dataclass(frozen=True, slots=True)
class Readings:
    """Exact propositions shown in one request, before grouping or rewording."""

    shown: Mapping[str, Effect]
    first: Mapping[str, Ballots]
    again: Mapping[str, Ballots]
    whole: Mapping[str, str]
    originals: Mapping[str, UnitV1]
    names: Mapping[tuple[int, str], str]
    details: Mapping[tuple[str, tuple[int, int]], str]
    partitions: Mapping[str, UnitV1]
    slots: Mapping[tuple[str, str], Classification]
    presented: frozenset[tuple[str, str]]
    split: bool
    broad: bool
    selects: bool
    linked: frozenset[str]
    itself: frozenset[str]
    apart: frozenset[str]
    naming: bool
    beside: Set[str]
    positive: Mapping[Keys, Sequence[QuoteSpanV1]]

    @classmethod
    def capture(
        cls, proposal: Proposal, units: Sequence[UnitV1], shown: Sequence[Effect],
        first: Mapping[str, Ballots], again: Mapping[str, Ballots],
        *, positive: Mapping[Keys, Sequence[QuoteSpanV1]] | None = None,
        lists: Mapping[str, Set[tuple[int, int]]] = MappingProxyType({}),
    ) -> Readings:
        displayed = {effect.memory_id: effect for effect in shown}
        return cls(
            displayed, first, again,
            {u.row: effect_key(u) for u in units if u.change in (WHOLE, SENTENCE_ONLY)},
            {u.row: u for u in units if u.item and u.change == WHOLE},
            {(u.n, name): effect_key(u) for u in units if u.change == REWORD
             and (name := name_taken(u)) and any(e.memory_id == effect_key(u) and e.now == name
                                                 for e in shown)},
            {(u.row, u.details[0]): effect_key(u) for u in units if len(u.details) == 1},
            {u.row: u for u in units if u.change == CUT and u.details and u.after
             and (rest := displayed.get(remainder_key(u.row))) and rest.now == u.after
             and rest.after is None},
            {(slot.memory_id, slot.revision_id): slot
             for slot in reversed(proposal.classifications) if slot.calls},
            frozenset((s.memory_id, s.revision_id) for s in proposal.classifications
                      if s.nominated and not s.calls),
            proposal.split, proposal.all_of or proposal.split, proposal.selects,
            frozenset((*proposal.itself, *proposal.same_fact, *proposal.part, *proposal.listed)),
            frozenset(proposal.itself), proposal.apart, proposal.naming,
            refused_beside(units, first, lists), positive or {})

    def whole_subject(self, record: ForgetRequestV1) -> bool:
        """The request and its readings agree on one subject without restrictions."""
        return (record.whole and self.broad and not (record.limits or record.selects
                or record.told or self.naming or self.selects))

    def votes(self, key: str, text: str | None, after: str | None = None) -> Ballots:
        shown = self.shown.get(key)
        if shown is None or shown.now != text or shown.after != after:
            return ()
        return self.first.get(key) or self.again.get(key, ())

    def decision(
        self, row: str, rows: Mapping[str, CandidateRow], *, unit: UnitV1 | None = None,
        reopen: bool = False,
    ) -> TiePolicy:
        """Resolve one primary ballot for both planning and final projection.

        Grouping, a classifier's role and a reread are not independent votes.
        A smaller edit still needs its own evidence, and neither outcome
        authorizes a different revision. Early unanimity can settle a new
        proposal. Replacing an existing decision needs the full ballot.
        Where most readers asked for some items of a list and refused
        another, those votes decide and never take the whole.
        """
        original = self.originals.get(row)
        current = rows.get(row)
        if (not self.broad or self.naming or not current or not current.readable
                or current.maybe or current.memory_id != row or not original
                or original.followed_by or original.protected or original.choosable):
            return "none"
        unit = unit or original
        key = effect_key(unit)
        if (unit.change != WHOLE or not unit.item or unit.item.part != WHOLE
                or original.item != unit.item or self.whole.get(row) != key
                or unit.item.revision_id != current.revision_id or unit.now != current.statement
                or unit.statement_digest != current.statement_digest or unit.after is not None
                or not self.first.get(key)):
            return "none"
        votes = self.votes(key, current.statement)
        if reopen and not full(votes):
            return "none"
        if whole_allowed(votes):
            if row in self.beside or (
                    reopen and not even(votes) and self._unrequested_parts(unit, current)):
                return "none"
            return "whole"
        return SMALLER if smaller_allowed(votes) else "none"

    def _unrequested_parts(self, unit: UnitV1, row: CandidateRow) -> bool:
        """Do not revive a whole when no loss in its exact partition was approved, nor when
        each was: then the details were meant, and not what the ballot keeps without them.

        A separate ballot can explicitly keep the assertion without its details.
        In that case at least one of those details must itself be asked for.
        A stand-alone aside or a reread supplies no such partition.
        """
        cut = self.partitions.get(unit.row)
        if (not cut or not cut.item or not unit.item or not unit.now
                or cut.item.revision_id != unit.item.revision_id or cut.now != unit.now
                or verdict(self.first.get(remainder_key(unit.row), ())) != VOTE_NOT_ASKED
                or not _rendered(cut)):
            return False
        raw = unit.now.encode()
        asked = [detail.now == _piece(raw, *pair).strip(" ,;，；、") and detail.after is None
                 and verdict(self.first.get(key, ())) == ASKED for pair in cut.details
                 if (detail := self.shown.get(key := self.details.get((unit.row, pair), "")))]
        if not any(asked):
            return True
        return (len(asked) == len(cut.details) and all(asked)
                and not _dependent_remainder(row, cut))

    def cited_part(self, unit: UnitV1) -> bool:
        """A classified member may contain the target without being wholly requested."""
        if (not self.broad or self.naming or unit.change != WHOLE or not unit.item
                or unit.row not in self.linked or unit.followed_by):
            return False
        proof = self.basis(unit)
        return (_member(proof) and proof.context == self.first.get(effect_key(unit))
                and PART in proof.context and verdict(proof.context) != ASKED
                and at_least(proof.context, PART))

    def basis(self, unit: UnitV1) -> BasisV1:
        row = unit.row
        key = effect_key(unit) if unit.change == SENTENCE_ONLY else self.whole.get(row, "")
        context = self.votes(key, unit.now)
        slot = None if unit.item is None else self.slots.get((row, unit.item.revision_id))
        roles = dict(slot.roles) if slot else {}
        detail = self.votes(effect_key(unit), unit.now, unit.after)
        if unit.details and unit.now:
            raw = unit.now.encode()
            parts = [self.votes(self.details.get((row, pair), ""),
                                _piece(raw, *pair).strip(" ,;，；、"))
                     for pair in unit.details]
            # Keep the weakest constituent: a combined cut needs every proof.
            detail = min(parts, key=lambda v: (verdict(v) == ASKED, support(v)))
        elif unit.after and unit.now and unit.change in (REWORD, DROP_ASIDE):
            name = name_taken(unit)
            lost = name or lost_words(unit.now, unit.after)
            key = self.names.get((unit.n, name), effect_key(unit)) if name else effect_key(unit)
            detail = self.votes(key, lost)
        rest = self.votes(remainder_key(row), unit.after)
        if not rest and len(unit.details) == 1 and unit.now and context:
            # Of a list the shortest text keeps one member, so for that member's own cut it is
            # no rest. What such a cut leaves was put to the same votes detail by detail, and
            # they stand for it if they say of every one that it was not asked for.
            stays = [self.votes(key, _piece(unit.now.encode(), *pair).strip(" ,;，；、"))
                     for (other, pair), key in self.details.items()
                     if other == row and pair not in unit.details]
            if stays and all(verdict(votes) == VOTE_NOT_ASKED for votes in stays):
                rest = stays[0]
        return BasisV1(
            context=context, effect=detail, remainder=rest,
            roles=(roles.get("same_fact", 0), roles.get(PART, 0), roles.get(IDENTITY, 0),
                   roles.get(UNRELATED, 0), slot.calls if slot else 0),
            nominated=bool(slot and slot.nominated), split=self.split,
            blocked=False, tied=even(detail), apart=row in self.apart)


def _piece(raw: bytes, start: int, end: int) -> str:
    if 0 <= start < end <= len(raw):
        try:
            return raw[start:end].decode()
        except UnicodeDecodeError:
            pass
    return ""


def _exact(value: str, phrases: Sequence[str]) -> bool:
    words = token_seq(value)
    return bool(words and any(not word.isnumeric() for word in words)) and any(
        token_seq(phrase) == words or (
            token_contained(value, phrase) and support_words(value) == support_words(phrase))
        for phrase in phrases)


def _member(proof: BasisV1) -> bool:
    same, part, identity, _, calls = proof.roles
    return same + part + identity >= 2 and 2 * (same + part + identity) > calls


def _relation(other: CandidateRow) -> tuple[str, str] | None:
    pair = tie_of(other.statement)
    if pair and user_tie(pair):
        # Preserve a gloss only when the stored relationship states it verbatim.
        _, prefix, tail = other.statement.rstrip(".").partition(pair[1])
        if prefix and tail.strip().startswith(("(", "（")) and tail.endswith((")", "）")):
            return pair[0], prefix + tail
        return pair
    named = told_tie(other.statement, any_tie=True)
    if named and (named[1] in other.names or (untitled(named[1]) or "") in other.names):
        return named[1], USER_TIE_PREFIX + named[0]
    return None


def _tie(row: CandidateRow, rows: Mapping[str, CandidateRow], after: str) -> str | None:
    """What the store calls the one a row names, as the wording ``after`` may say it."""
    if row.called:
        return row.called[1]
    bearers = {row.entity_id, *row.about} - {"", "user"}
    if not bearers:
        return None
    links = [(pair[1], other) for other in rows.values()
             if bearers.intersection((other.entity_id, *other.about))
             and (pair := _relation(other))
             and token_contained(pair[0], row.statement)]
    ties = {tie for tie, _ in links}
    if len(ties) > 1:
        # The same entity may represent two people. Only the relationship
        # stated in this citation's own sentence can disambiguate the name.
        ties = {tie for tie, other in links for span, _ in row.around
                for q in other.quotes if span.evidence_id == q.evidence_id
                and span.byte_start <= q.byte_start and q.byte_end <= span.byte_end}
        return next(iter(ties)) if len(ties) == 1 else None
    if not ties:
        # A stored tie can name an owner other than the speaker. Require
        # the same bearer and a unique relation, including any modifiers.
        for other in rows.values():
            if not bearers.intersection((other.entity_id, *other.about)):
                continue
            for name in left_out(row.statement, ""):
                if owned := owned_by(other.statement, name):
                    ties.add("'s ".join(owned))
        # Without a naming, the facts of the same bearer may state the tie.
        role = None if ties else stated_role(
            (other.statement for other in rows.values()
             if bearers <= {other.entity_id, *other.about}),
            left_out(row.statement, ""))
        if role and token_contained(USER_TIE_PREFIX + role, after):
            ties = {USER_TIE_PREFIX + role}
        if not ties and (intro := initials_intro(row, rows.values())):
            ties = {USER_TIE_PREFIX + intro[1]}
    return next(iter(ties)) if len(ties) == 1 else None


def _rendered(unit: UnitV1) -> bool:
    """Account for the exact union even when there was no structural assignment."""
    raw = (unit.now or "").encode()
    kept = bytearray()
    cursor = 0
    for start, end in sorted(unit.details):
        if not cursor <= start < end <= len(raw):
            return False
        kept.extend(raw[cursor:start])
        cursor = end
    kept.extend(raw[cursor:])
    try:
        return token_seq(kept.decode()) == token_seq(unit.after or "")
    except UnicodeDecodeError:
        return False


def _narrow_modifier(
    unit: UnitV1, row: CandidateRow, offers: Sequence[Offer],
) -> UnitV1 | None:
    """Keep an object shared by a named complement and its shorter source.

    The statement can expand an attributive modifier into a phrase after
    the noun. Verify the inverse ordering against the entire citation.
    The source contains no named complement and loses no bytes.
    """
    if (not unit.item or not unit.now or not unit.after or len(unit.details) != 1
            or not row.readable or row.statement != unit.now or row.earlier_quotes
            or unit.statement_digest != row.statement_digest
            or unit.item.revision_id != row.revision_id
            or unit.item.after_digest != statement_digest(unit.after)
            or len(row.quotes) != 1 or len(row.quote_texts) != 1
            or unit.sources != row.quotes or not _rendered(unit)):
        return None
    (start, end), = unit.details
    raw = unit.now.encode()
    detail = _piece(raw, start, end)
    noun, _, qualifier = detail.partition(" ")
    modifier, _, complement = qualifier.partition(" ")
    subject = USER_TIE_PREFIX.capitalize().partition("'")[0]
    left = _piece(raw, 0, start)
    right = _piece(raw, end, len(raw))
    quote = _surface(row, row.quotes[0], "")
    if (not left.startswith(subject + " ") or not left.endswith(" ")
            or not noun.isalpha() or not modifier.isalpha() or not has_content(complement)
            or not right.startswith(" ") or not has_content(right)
            or negated(detail) or len(clause_pieces(quote)) != 1):
        return None
    predicate = left.removeprefix(subject + " ")
    if (not has_content(predicate)
            or quote != predicate + modifier + " " + noun + right.removesuffix(".")
            or any(token_seq(text).count(word.casefold()) != 1
                   for word in (noun, modifier) for text in (unit.now, quote))):
        return None
    for offer in offers:
        parts = offer.assignment
        if (offer.memory_id != unit.row or offer.change != CUT or not parts
                or offer.after != unit.after or offer.details != unit.details
                or offer.sources != row.quotes
                or parts.sources and parts.sources != ((row.quotes[0], quote),)
                or any(p.quote and (p.quote != row.quotes[0] or p.quoted != quote)
                       for p in parts.parts)
                or parts.statement != unit.now or parts.memory_id != unit.row
                or parts.revision_id != row.revision_id):
            continue
        if not (any(p.kind == BEARER and p.text == subject for p in parts.parts)
                and any(p.kind == RELATION and p.text == predicate.strip() for p in parts.parts)
                and any(p.kind == NAME and p.id not in parts.required
                        and (p.start, p.end) == (start, end) and p.text == detail
                        and p.value and (complement == p.value
                                         or complement.endswith(" " + p.value))
                        and not token_contained(p.value, quote) for p in parts.parts)):
            continue
        after = left + noun + right
        bounds = ((start + len(noun.encode()) + 1, end),)
        if valid_edit(unit.now, after, (unit.now,), details=bounds):
            item = unit.item.model_copy(update={"after_digest": statement_digest(after)})
            return unit.model_copy(update={"item": item, "after": after, "details": bounds,
                                           "sources": (), "bindings": ()})
    return None


def _qualified_cut(unit: UnitV1, row: CandidateRow) -> bool:
    """A prior citation can supply a compound modifier retained on both sides.

    Remove the unchanged modifier for alignment only. The later citation must then
    state both the original assertion and its survivor at the very same cut.
    """
    if (unit.change != CUT or len(unit.details) != 1 or len(unit.sources) != 1
            or not unit.now or not unit.after or len(row.quotes) != 2
            or len(row.quote_texts) != 2 or row.groups and (0, 1) not in row.groups
            or not _rendered(unit)):
        return False
    earlier, later = row.quotes
    phrase, sentence = row.quote_texts
    if (earlier.evidence_id != later.evidence_id or earlier.byte_end > later.byte_start
            or len(phrase.encode()) != earlier.byte_end - earlier.byte_start
            or len(sentence.encode()) != later.byte_end - later.byte_start
            or negated(phrase) or negated(sentence)):
        return False
    start, end = unit.details[0]
    detail = _piece(unit.now.encode(), start, end)
    cut, = unit.sources
    if (not detail or sentence.count(detail) != 1 or unit.now.count(detail) != 1
            or _surface(row, cut, "") != detail or cut.byte_start < later.byte_start
            or not valid_edit(unit.now, unit.after, (unit.now,), details=unit.details)):
        return False
    left = sentence.replace(detail, "")
    for word in unit.after.split():
        parts = word.split("-")
        if (len(parts) < 2 or not all(w.isalpha() for w in parts)
                or phrase.split()[-len(parts):] != parts or unit.now.count(word) != 1
                or unit.after.count(word) != 1 or word in detail):
            continue
        if (same_statement(unit.now.replace(word, ""), sentence)
                and same_statement(unit.after.replace(word, ""), left)):
            return True
    return False


def _matches(unit: UnitV1, row: CandidateRow, offers: Sequence[Offer],
             rows: Mapping[str, CandidateRow], phrases: Sequence[str]) -> bool:
    if unit.item is None or unit.after is None or unit.now is None:
        return False
    if (unit.item.revision_id != row.revision_id or unit.now != row.statement
            or unit.item.after_digest != statement_digest(unit.after)):
        return False
    if (unit.change == CUT and not unit.details
            and (person := member_removed(unit.now, unit.after)) and _exact(person, phrases)
            and paired_member_sources(unit.now, unit.after, person)):
        # Bind the one name to the same complete event on the original turn.
        # A name-length interval on its own cannot identify the right speaker.
        return (len(unit.sources) == len(row.quotes) == len(row.quote_texts) == 1
                and _surface(row, unit.sources[0], "") == person
                and same_statement(unit.now, row.quote_texts[0])
                and valid_edit(unit.now, unit.after, row.quote_texts))
    if (unit.after in row.quote_texts and not unit.details and unit.change == CUT
            and keeps_predicate(unit.now, unit.after)):
        return True
    if unit.details:
        if any(not _piece(unit.now.encode(), *pair) for pair in unit.details):
            return False
        if _qualified_cut(unit, row):
            return True
        if (len(row.quotes) == len(row.quote_texts) == 1
                and translated_cut(unit, unit.now, unit.after, row.quotes[0], row.quote_texts[0])):
            return True
        # A translation shares no word with its citation. The readers have judged both halves;
        # here what is left must only read as a sentence.
        if unit.sources and _rendered(unit) and in_another_script(unit.now, row.quote_texts):
            return valid_edit(unit.now, unit.after, (unit.now,), details=unit.details)
        mapped = [o.assignment for o in offers if o.memory_id == unit.row
                  and o.assignment is not None and o.after == unit.after
                  and o.details == unit.details]
        if mapped and any(parts.sources for parts in mapped):
            if not any(grounded_cut(parts, unit.details, unit.after) for parts in mapped):
                return False
        elif not _rendered(unit):
            return False
    if unit.after == unit.now:
        return bool(unit.sources and unit.item.after_digest == unit.statement_digest)
    # Admission separately checks the surviving source group of every stored edit.
    quotes = row.quote_texts or (unit.now,)
    tie = _tie(row, rows, unit.after) if unit.change == REWORD else None
    if valid_edit(unit.now, unit.after, quotes, named=unit.change == REWORD,
                  tie=tie, details=unit.details, place_label=" ".join(phrases)):
        return True
    # A direct value can identify its one occurrence in a translated citation.
    # Its vote binds that occurrence to the exact deletion on the stored head.
    if (unit.details and unit.sources and len(unit.details) == 1
            and all(_surface(row, s, "") in phrases for s in unit.sources)
            and _rendered(unit) and subtract_spans(row.quotes, unit.sources)):
        return valid_edit(unit.now, unit.after, (unit.now,), details=unit.details)
    if unit.change == DROP_ASIDE:
        displaced = replaced_part(unit.now)
        # A confirmed old value is already separated on the stored head.
        # Its source may report the same change with a different syntax.
        return bool(displaced and displaced[0] == unit.after and support_left(row, unit)
                    and valid_edit(unit.now, unit.after, (unit.now,)))
    if unit.details:
        return False
    if unit.change == CUT and attribute_reworded(unit.now, unit.after):
        return True
    return _projection(unit.now, unit.after, row, tie, phrases, rows)


def _projection(
    before: str, after: str, row: CandidateRow, tie: str | None, phrases: Sequence[str],
    rows: Mapping[str, CandidateRow],
) -> bool:
    """Recompute the single replacement on an already supported translated assertion."""
    if member_removed(before, after) or coordinated_subject(before, after, row.people):
        return True
    if len(row.quote_texts) == len(row.names) == 1 and denied_bearer(before, after):
        # The other person's unchanged naming has its own citation. Only a
        # denial of the separately recorded role can be detached from it.
        name, source = row.names[0], row.quote_texts[0]
        prefix, found, rest = source.partition(name)
        if (found and not token_seq(rest) and not negated(source) and token_seq(prefix)
                and len(clause_pieces(source)) == 1 and after.rstrip(".").endswith(name)
                and letter_scripts(prefix).keys().isdisjoint(letter_scripts(after[:-len(name)-1]))
                and any(other.entity_id != row.entity_id and (role := _relation(other))
                        and role[0] == name and before.rstrip(".").endswith(role[1] + " " + name)
                        for other in rows.values())):
            return True
    names = {*row.names, *row.labels, *left_out(before, after)}
    if tie:
        names.update(pair[0] for q in rows.values() if (pair := _relation(q))
                     and pair[1] == tie and token_contained(pair[0], before))
    if row.called:
        names.add(row.called[0])
    names.update(p for p in phrases if p and token_contained(p, before))
    if after in (existence_of(before), existence_of(before, names), thing_named(before, names)):
        return True
    # A person without a tie is "someone", which claims no more than the name did.
    replacement = tie or (NEUTRAL if row.people else None)
    for name in names:
        if not name or token_contained(name, after) or not token_contained(name, before):
            continue
        if after == owner_has(before, name):
            return True
        if replacement:
            substitute = value_pattern(name).sub(replacement.replace("\\", "\\\\"), before)
            if substitute.casefold() == after.casefold():
                return True
        if not tie and not any(token_contained(name, q) for q in row.quote_texts) and (
                name not in (*row.names, *row.labels)):
            continue
        if (statement_digest(
                value_pattern(name).sub("", before)) == statement_digest(after)
                and valid_edit(before, after, (before,), named=True)):
            return True
        relation = user_tie((name, tie)) if tie else None
        for result in (
            reworded_statement(before, names={}, values=(name,), kinded=(name,)),
            reworded_statement(before, names={}, values=(name,)),
            reworded_statement(before, names={name: relation}, values=()) if relation else None,
        ):
            if (result and result[0] == after
                    and keeps_predicate(before, after, result[1], (name,))):
                return True
    return False


def _supported(
    unit: UnitV1, proof: BasisV1, readings: Readings, phrases: Sequence[str],
    votes: Ballots, details: DetailReadings, anchored: bool, named: bool,
) -> bool:
    """Check the unit the table selected. A vote on another row cannot promote it."""
    member = unit.row in readings.linked or _member(proof)
    approved = verdict(proof.effect) == ASKED
    refused = verdict(proof.context) == VOTE_NOT_ASKED
    direct = _exact(unit.now or "", phrases)
    _, _, identity, unrelated, calls = proof.roles
    if (unit.change == WHOLE and not readings.split and approved and unit.item
            and (unit.row, unit.item.revision_id) in readings.presented and readings.broad):
        return True
    # A broad search can expand from classified rows to a neighbour
    # through one shared term. The loss vote on that neighbour is not
    # another independent reading of its membership in the subject.
    if (unit.change == WHOLE and readings.broad and readings.slots and not calls
            and not named and not direct and unit.row not in readings.itself):
        return False
    # A direct judgment on the split is stronger than an earlier search
    # omission. All three propositions must refer to the same single cut.
    if (unit.change == CUT and len(unit.details) == 1 and approved
            and verdict(proof.remainder) == VOTE_NOT_ASKED
            and (verdict(proof.context) == PART or (
                readings.broad and unit.item and unit.row in readings.linked
                and (unit.row, unit.item.revision_id) in readings.presented
                and verdict(proof.context) == ASKED))):
        return True
    if (approved and unit.change == CUT and unit.now and unit.after
            and (person := member_removed(unit.now, unit.after)) and _exact(person, phrases)):
        if verdict(proof.context) == PART:
            return True
        # A refusal to take the whole event leaves its separate, voted
        # companion cut available. The source check keeps the entire event.
        if (refused and member and not proof.split and not unit.details
                and len(unit.sources) == 1
                and unit.sources[0].byte_end - unit.sources[0].byte_start == len(person.encode())
                and paired_member_sources(unit.now, unit.after, person)):
            return True
    if (approved and unit.change == CUT and unit.now and unit.after and not unit.details
            and len(unit.sources) == 1 and any(
                _exact(name, phrases) and value_pattern(name).subn(
                    NEUTRAL.capitalize() if unit.now.startswith(name) else NEUTRAL,
                    unit.now) == (unit.after, 1) for name in left_out(unit.now, unit.after))):
        return True
    if (readings.broad and unrelated == calls and calls and not proof.nominated and not named
            and not direct and unit.change in (WHOLE, CUT)):
        return False
    if unit.after is None:
        if unit.change == WHOLE:
            if (not direct and not readings.broad and not readings.naming
                    and identity * 2 > calls):
                # Identity may describe a pair of values, including the
                # superseded one. Both must be positively requested.
                return bool(approved and unit.now and replaced_part(unit.now) and any(
                    (listing := listed_values(p)) and all(
                        token_contained(v, unit.now) for v in listing.values)
                    for p in phrases))
            if proof.split and unrelated * 2 > calls and not direct:
                return False
            if anchored and not member and not direct:
                return False
            if proof.split and proof.roles[-1] and not member and not direct:
                return False
            if even(proof.context) and not member:
                return False
        return approved or member or verdict(votes) == ASKED and not proof.effect
    if unit.change == REWORD or unit.now == unit.after:
        return approved or verdict(votes) == ASKED
    if unit.change == DROP_ASIDE:
        # The same approved replacement may be represented by a separate older unit.
        return approved and (not refused or not calls and not readings.broad)
    # Nomination lets readers see a detail. It cannot overrule both readings of its owner.
    if unit.details and refused and unrelated * 2 > calls:
        return False
    if unit.details and refused and not member:
        if anchored or calls and not (
                proof.nominated and verdict(proof.remainder) == VOTE_NOT_ASKED):
            return False
    # A refined endpoint may have its own vote, separate from the original interval.
    return approved or details.proven(unit, proof) or (
        not proof.effect and verdict(votes) == ASKED)


def _surface(row: CandidateRow | None, span: QuoteSpanV1, text: str) -> str:
    if row is None:
        return text
    for quote, words in zip(row.quotes, row.quote_texts, strict=False):
        if (span.evidence_id == quote.evidence_id and quote.byte_start <= span.byte_start
                and span.byte_end <= quote.byte_end
                and len(words.encode()) == quote.byte_end - quote.byte_start):
            try:
                return words.encode()[span.byte_start - quote.byte_start:
                                      span.byte_end - quote.byte_start].decode()
            except UnicodeDecodeError:
                return ""
    return text


def _surfaces(
    spans: Sequence[QuoteSpanV1], rows: Mapping[str, CandidateRow], read: Read,
) -> dict[QuoteSpanV1, str]:
    """A second citation can supply the exact surface at the same original position."""
    if not spans:
        return {}
    texts = dict(read(spans))
    missing = [s for s in spans if len(texts.get(s, "").encode()) != s.byte_end - s.byte_start]
    if missing:
        indexed: dict[str, list[CandidateRow]] = {}
        for row in rows.values():
            for key in {quote.evidence_id for quote in row.quotes}:
                indexed.setdefault(key, []).append(row)
        for span in missing:
            possible = {_surface(r, span, "") for r in indexed.get(span.evidence_id, ())} - {""}
            if len(possible) == 1:
                texts[span] = possible.pop()
    return texts


def _selected_claim(
    record: ForgetRequestV1, unit: UnitV1, proof: BasisV1, rows: Mapping[str, CandidateRow],
    pieces: Sequence[UnitV1], readings: Readings, details: DetailReadings, eligible: bool,
) -> bool:
    """Distinguish selecting a complete assertion from asking about its adjunct.

    The full assertion and the assertion without that adjunct must independently
    answer the same selector. The adjunct alone acquires no authority elsewhere.
    """
    row = rows.get(unit.row)
    if (not record.whole or not readings.broad or record.told or record.limits
            or len(record.selects) != 1 or len(record.named) != 1
            or unit.change != WHOLE or not unit.now or row is None
            or verdict(proof.context) != ASKED
            or len(pieces) != 1 or len(clause_pieces(unit.now)) != 1):
        return False
    same, partial, identity, unrelated, calls = proof.roles
    if not (eligible and same >= 2 and same * 2 > calls):
        # An unanswered classification is not a vote against the match.
        # Require agreement on scope, two affirmative links, and both
        # independent loss ballots on the very same selected revision.
        if (not readings.selects or same + partial < 2 or identity or unrelated
                or readings.decision(unit.row, rows, unit=unit) != WHOLE):
            return False
    part, = pieces
    if (part.change != CUT or not part.item or part.item.revision_id != row.revision_id
            or not part.after or part.now != unit.now or not _rendered(part)
            or verdict(details.bind(part, readings.basis).remainder) != ASKED
            or not any(same_statement(unit.now, text) for text in row.quote_texts)):
        return False
    low, high = record.selects[0]
    start, end = record.named[0]
    if not start <= low < high <= end:
        return False
    selector = _piece((record.words or "").encode(), low, high)
    content = content_terms(selector)
    words = [word for word in token_seq(selector) if word in content]
    if (len(words) < 2 or frozenset(words) != content or all(w.isnumeric() for w in words)
            or content.intersection(content_terms(lost_words(unit.now, part.after)))):
        return False
    for text in (unit.now, part.after):
        tokens = token_seq(text)
        if sum(tokens[i:i + len(words)] == words for i in range(len(tokens))) != 1:
            return False
    return True


def _identified_predicate(
    row: CandidateRow, sources: tuple[QuoteSpanV1, ...],
    sentences: Sequence[tuple[QuoteSpanV1, str]], retained: Retained,
    cuts: Sequence[UnitV1],
) -> bool:
    """A directly voted claim may also be classified by its owner's identity."""
    if (row.entity_id != USER or row.about or row.names or len(row.quotes) != 1
            or len(row.quote_texts) != 1 or len(sources) != 1):
        return False
    quote, text, part = row.quotes[0], row.quote_texts[0], sources[0]
    if (not text or part.evidence_id != quote.evidence_id or part.byte_end != quote.byte_end
            or len(text.encode()) != quote.byte_end - quote.byte_start):
        return False
    if part == quote:
        if naming_value(row.statement) == text:
            # Both the naming and the specific detail at this occurrence
            # must be approved. A second mention of the name cannot bind it.
            return any(cut.sources == sources and cut.now and cut.after
                       and token_contained(text, cut.now) and not token_contained(text, cut.after)
                       for cut in cuts)
        # An independent ballot approved the exact sentence as well as the memory.
        speaker = USER_TIE_PREFIX.capitalize().partition("'")[0]
        return ((quote, text) in sentences and row.statement.endswith(": " + text)
                and row.statement.startswith(speaker + " "))
    # The guard has left the unasked subject citation intact. Only the
    # independently approved predicate after that subject can leave.
    lead = _piece(text.encode(), 0, part.byte_start - quote.byte_start)
    subject = quote.model_copy(update={
        "byte_end": quote.byte_start + len(lead.rstrip().encode())})
    return bool(direct_user_tie(lead) and subject in retained
                and same_statement(row.statement, text) and len(clause_pieces(text)) == 1)


def _shared_subject(
    row: CandidateRow, rows: Mapping[str, CandidateRow],
    pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings,
) -> bool:
    """Check independent source support for a whole loss the voters already approved."""
    if not row.quotes or row.maybe or not row.entity_id:
        return False
    evidence = {q.evidence_id for q in row.quotes}
    words = support_words(row.statement)
    # A complete assertion can be repeated in several originals. Require
    # a full match and the same predicate in another independently cited turn.
    if len(evidence) > 1 and any(same_statement(row.statement, q) for q in row.quote_texts):
        repeated = {span.evidence_id
                    for span, text in zip(row.quotes, row.quote_texts, strict=False)
                    if len(terms := support_words(text)) >= 3 and terms <= words}
        if len(repeated) > 1:
            return True
    for unit, new in pairs:
        if unit.change != WHOLE or unit.row == row.memory_id:
            continue
        other = rows.get(unit.row)
        if (not other or other.maybe or not other.readable or other.entity_id != row.entity_id
                or not any(q.evidence_id in evidence for q in other.quotes)):
            continue
        common = words & support_words(other.statement)
        if not common:
            continue
        proof = readings.basis(unit)
        # Keeping the other assertion does not undo a settled
        # subject vote. It can identify only a separate, disjoint clause.
        if new.protected and not (
                _member(proof) and (proof.tied or verdict(proof.context) == ASKED)
                and subtract_spans(row.quotes, (*other.quotes, *new.sources)) == row.quotes):
            continue
        for span, text in zip(other.quotes, other.quote_texts, strict=False):
            if span.evidence_id not in evidence or not text:
                continue
            # An independently approved assertion is quoted inside this one.
            if (verdict(proof.context) == ASKED and len(common & support_words(text)) >= 2
                    and not subtract_spans((span,), row.quotes)):
                return True
            # Two clauses can omit their subject. Both assertions must
            # supply it. Across disjoint quotes require a classification.
            for q, quote in zip(row.quotes, row.quote_texts, strict=False):
                if q.evidence_id != span.evidence_id or not quote:
                    continue
                if not common - support_words(quote) - support_words(text):
                    continue
                if not readings.split and _member(proof):
                    return True
                if (q == span and other.statement != row.statement
                        and verdict(proof.context) == ASKED):
                    return True
    return False


def _same_bearer(
    row: CandidateRow, rows: Mapping[str, CandidateRow], elected: set[str],
    phrases: Sequence[str],
) -> bool:
    """A settled entity and the same unqualified subject in both original quotes."""
    if (row.maybe or row.about or row.entity_id in ("", USER) or len(row.names) != 1
            or len(row.quote_texts) != 1 or not same_statement(row.statement, row.quote_texts[0])):
        return False
    text, name = row.quote_texts[0], row.names[0]
    lead, found, rest = text.partition(name)
    role = direct_user_tie(lead)
    if not (found and rest.startswith(" ") and role and len(role) == 1):
        return False
    matches = [other for key in elected if (other := rows.get(key)) and not other.maybe
               and other.entity_id == row.entity_id and not set(other.about) - {USER}
               and len(other.names) == 1 and other.names[0] in phrases
               and (pair := _relation(other)) and pair[0] == other.names[0]
               and same_statement(pair[1], lead) and lead + pair[0] in other.quote_texts]
    return len(matches) == 1


def _role_prefix(
    row: CandidateRow, sources: tuple[QuoteSpanV1, ...], phrases: Sequence[str],
    kept: Sequence[QuoteSpanV1],
) -> tuple[QuoteSpanV1, ...]:
    """Complete a directly identified subject within its own elected citation."""
    pair = _relation(row)
    if (not pair or len(row.quotes) != 1 or len(row.quote_texts) != 1 or len(sources) != 1
            or len(row.people) != 1 or not (description := user_tie(pair))):
        return sources
    name, role = pair
    quote, text, part = row.quotes[0], row.quote_texts[0], sources[0]
    if (quote.evidence_id != part.evidence_id or text.count(name) != 1
            or len(text.encode()) != quote.byte_end - quote.byte_start):
        return sources
    lead, _, rest = text.partition(name)
    start = quote.byte_start + len(lead.encode())
    end = start + len(name.encode())
    prefix = _piece(text.encode(), 0, part.byte_start - quote.byte_start)
    owner = (prefix.rstrip().isalpha() and prefix.endswith(" ") and part.byte_start < start
             and part.byte_end == end and same_statement(USER_TIE_PREFIX, prefix)
             and same_statement(role, lead) and (not rest or rest[0].isspace()))
    explicit = (part.byte_start == quote.byte_start and part.byte_end == start and not rest
                and row.called == pair and name in phrases and (ties := direct_user_tie(lead))
                and (recorded := chain_ties(description)) and recorded <= ties)
    if not (owner or explicit):
        return sources
    subject = quote.model_copy(update={"byte_end": end})
    missing = subtract_spans((subject,), sources)
    return (subject,) if subtract_spans(missing, kept) == missing else sources


def _aliases(
    pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings, proposed: set[int],
    rows: Mapping[str, CandidateRow], phrases: Sequence[str],
) -> set[tuple[str, str]]:
    # A name change may be recorded in a second turn. The chosen old
    # name and the other recorded name must share that turn and bearer.
    return {(r.entity_id, span.evidence_id) for u, _ in pairs
               if readings.broad and not readings.split and u.n in proposed
               and u.change == WHOLE and u.row in readings.linked
               and verdict(readings.basis(u).effect) == ASKED
               and (r := rows.get(u.row)) and r.entity_id and not r.about
               and len(r.people) == 1 and len(r.names) == 1
               and any(token_contained(r.names[0], p) for p in phrases)
               for span in u.sources}


def _confirmed_rows(
    rows: Mapping[str, CandidateRow], elected: set[str], aliases: set[tuple[str, str]],
) -> set[str]:
    """Follow a confirmed name only across the same unambiguous bearer and explicit text."""
    if len({entity for entity, _ in aliases}) != 1:
        return set()
    entity = next(iter(aliases))[0]
    own = [r for key in elected if (r := rows.get(key)) and r.entity_id == entity
           and entity not in ("", USER) and not r.about and not r.maybe and len(r.people) == 1]
    names = {name for r in own for name in r.names}
    shared = {name for r in own if len(r.names) == 1 and token_contained(r.names[0], r.statement)
              for q, text in zip(r.quotes, r.quote_texts, strict=False)
              if (entity, q.evidence_id) in aliases and same_statement(text, r.statement)
              for name in names if name != r.names[0] and token_contained(name, text)
              and not any(other.entity_id != entity and name in other.names
                          for other in rows.values())}
    return {r.memory_id for r in own if any(token_contained(name, r.statement)
            and any(token_contained(name, q) for q in r.quote_texts) for name in shared)}


def _named_alias(
    unit: UnitV1, row: CandidateRow, proof: BasisV1, readings: Readings,
    aliases: set[tuple[str, str]],
) -> bool:
    """A second name is directly linked on the same evidence and bearer."""
    return bool(row.names and not row.about and len(row.people) == 1
                and unit.change == WHOLE and unit.row in readings.linked
                and verdict(proof.context) == ASKED and verdict(proof.effect) == ASKED
                and any((row.entity_id, q.evidence_id) in aliases for q in row.quotes))


def _same_review(
    reviewed: UnitV1 | None, old: UnitV1, new: UnitV1, answers: Ballots,
) -> bool:
    """Only the exact sealed range matched by the store can close without a judge ballot."""
    return bool(reviewed and old.n == reviewed.n and old.change == SENTENCE_ONLY
                and old.now is None and new.item is None and old.item is None
                and reviewed.sources and reviewed.sources == old.sources == new.sources
                and old.statement_digest == reviewed.statement_digest
                and answers == (ASKED,))


def _retained_sentence(unit: UnitV1, proof: BasisV1, retained: Retained) -> bool:
    """Keep a refused predecessor's citation when its correction is selected.

    Match the same occurrence even if the sentence omits punctuation. There
    is no second memory here for the person to choose between.
    """
    if unit.change != SENTENCE_ONLY or not unit.now or len(unit.sources) != 1:
        return False
    words = token_seq(unit.now)
    approved = verdict(proof.effect) == ASKED
    return any(unit.sources == (q,) or (not subtract_spans(unit.sources, (q,))
                                        and token_seq(text) == words)
               for q, (text, predecessor) in retained.items() if predecessor or not approved)


def _translated_detail(old: UnitV1, new: UnitV1, row: CandidateRow) -> bool:
    """Whether the translated cut has exactly the original detail bindings."""
    return bool(new.change == CUT and new.bindings and new.details == old.details
                and len(row.quotes) == len(row.quote_texts) == 1 and old.now
                and new.after is not None
                and tuple(p.quote for p in new.bindings if p.bounds in new.details) == old.sources
                and not subtract_spans(old.sources, new.sources)
                and translated_cut(old, old.now, new.after, row.quotes[0], row.quote_texts[0]))


def _witnesses(
    pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings,
    proposed: set[int], rows: Mapping[str, CandidateRow],
) -> tuple[dict[str, list[UnitV1]], set[str], set[str], list[QuoteSpanV1],
           list[tuple[QuoteSpanV1, str]], Retained, list[tuple[str, QuoteSpanV1]]]:
    refused: dict[str, list[UnitV1]] = {}
    for u, _ in pairs:
        if len(u.details) == 1 and verdict(readings.basis(u).effect) == VOTE_NOT_ASKED:
            refused.setdefault(u.row, []).append(u)
    # A rejected naming assertion can be a strict subrange of an
    # independently selected assertion. Do not promise its bytes in the
    # first place. Its evidence stays readable when the predicate goes.
    pending = {u.row for u, _ in pairs if u.n in proposed}
    going = {u.row for u, v in pairs if u.change == WHOLE and u.n in proposed and not v.protected}
    elected = {u.row for u, v in pairs if readings.broad and u.n in proposed and not v.protected
               and u.change == WHOLE and u.row in readings.linked
               and verdict(readings.basis(u).context) == ASKED}
    kept = [q for key, r in rows.items() if elected and key not in elected for q in r.quotes]
    sentences = [(u.sources[0], u.now) for u, v in pairs
                 if u.change == SENTENCE_ONLY and u.now and len(u.sources) == 1
                 and u.n in proposed and not v.protected and u.sources == v.sources
                 and verdict(readings.basis(u).effect) == ASKED]
    # A sentence can be the requested fact even when the memory quoting it
    # stays. Distinguish that from a rejected part of the selected chain.
    retained: dict[QuoteSpanV1, tuple[str, bool]] = {}
    for u, _ in pairs:
        if (u.change == WHOLE and u.row not in pending
                and verdict(readings.basis(u).context) == VOTE_NOT_ASKED):
            predecessor = u.followed_by in pending
            for q in u.sources:
                if predecessor or q not in retained:
                    retained[q] = _surface(rows.get(u.row), q, ""), predecessor
    kept_names = [(keeper.called[0], q) for u, _ in pairs if u.change == WHOLE
                  and u.row not in pending and (keeper := rows.get(u.row)) and keeper.called
                  and verdict(readings.basis(u).context) == VOTE_NOT_ASKED
                  for q, text in zip(keeper.quotes, keeper.quote_texts, strict=False)
                  if text and len(text.encode()) == q.byte_end - q.byte_start
                  and token_contained(keeper.called[0], text)]
    return refused, elected, going, kept, sentences, retained, kept_names


def _whole_and_remainder(
    record: ForgetRequestV1, unit: UnitV1, row: CandidateRow | None, readings: Readings,
    pairs: Sequence[tuple[UnitV1, UnitV1]], proof: BasisV1,
) -> bool:
    """A separate question about an adjunct cannot veto the entire assertion.

    Check the exact question without the offered details. A vote on a
    different remainder, a pooled reread or a side nomination alone fails.
    """
    if (not record.whole or record.limits or record.selects or record.told
            or not readings.broad or readings.naming or not unit.item or not row or row.maybe
            or unit.item.revision_id != row.revision_id or unit.now != row.statement
            or unit.followed_by or unit.choosable or unit.protected
            or verdict(proof.context) != ASKED
            or proof.context != readings.first.get(effect_key(unit))):
        return False
    key = remainder_key(unit.row)
    shown = readings.shown.get(key)
    if not shown or verdict(readings.first.get(key, ())) != ASKED:
        return False
    cuts = [u for u, _ in pairs if u.row == unit.row and u.change == CUT and u.details
            and u.item and u.item.revision_id == row.revision_id and u.now == unit.now]
    if not any(cut.after == shown.now and _rendered(cut) for cut in cuts):
        return False
    if _member(proof):
        return True
    if readings.split:
        # The first vote on the entire assertion decides it. A separate
        # confirmation of the remainder binds the link to this revision.
        return (unit.row in readings.linked and (unit.row, row.revision_id) in readings.presented
                and verdict(readings.again.get(key, ())) == ASKED)
    return (not proof.roles[-1] and full(proof.context) and one_mind(proof.context, ASKED)
            and len(cuts) == 1
            and verdict(readings.basis(cuts[0]).effect) == ASKED)


def _dependent_remainder(row: CandidateRow, cut: UnitV1) -> bool:
    """A detail may supply the object of a later citation in the same turn."""
    if not cut.after or not cut.sources or not row.quote_texts or not all(row.quote_texts):
        return False
    if len(row.quotes) == 1:
        told = ((row.statement,) if in_another_script(row.statement, row.quote_texts)
                else row.quote_texts)
        return not support_left(row, cut) and not valid_edit(
            row.statement, cut.after, told, details=cut.details)
    if len(row.quotes) != 2 or len(row.quote_texts) != 2 or len(cut.sources) != 1:
        return False
    earlier, later = row.quotes
    source, = cut.sources
    tail = token_seq(row.quote_texts[1])
    kept = token_seq(cut.after)
    # The statement resolves a reference at the end of the second
    # citation with the value in the first. Dropping the value alone
    # would leave a predicate missing that argument.
    return bool((not row.groups or row.groups == ((0, 1),))
                and earlier.evidence_id == later.evidence_id == source.evidence_id
                and earlier.byte_start <= source.byte_start < source.byte_end
                <= earlier.byte_end <= later.byte_start
                and len(tail) >= 3 and len(kept) >= 2 and tail[-3:-1] == kept[-2:]
                and not support_words(tail[-1])
                and support_words(row.quote_texts[1]) == support_words(cut.after)
                and support_words(_surface(row, source, ""))
                == support_words(lost_words(row.statement, cut.after)))


def classified_carriers(
    record: ForgetRequestV1, units: Sequence[UnitV1], readings: Readings,
    held: Collection[str], rows: Mapping[str, CandidateRow], *, final: bool = False,
) -> tuple[UnitV1, ...]:
    """Put independently voted whole assertions back on the decision table.

    Use the same revision and extent checks as projection. An unsupported
    survivor cannot authorize a removal. The whole must already have its
    own majority. The separate refusal still bounds the source bytes.
    Wait for all source questions before replacing a competing proposal.
    """
    if (not readings.broad or readings.naming or record.limits or record.selects or record.told):
        return tuple(units)
    counts = Counter(u.n for u in units)
    divided = {u.row for u in units if u.after and not u.details}
    cuts: dict[str, list[UnitV1]] = {}
    for unit in units:
        if unit.details:
            cuts.setdefault(unit.row, []).append(unit)
    result = list(units)
    for index, unit in enumerate(units):
        row = rows.get(unit.row)
        if (not row or counts[unit.n] != 1 or unit.row in held or unit.followed_by
                or unit.protected or unit.choosable):
            continue
        competing = unit.row in divided or unit.row in cuts
        supersedes = (final and competing and record.whole and unit.row in readings.linked
                      and (unit.row, row.revision_id) in readings.presented)
        if not supersedes and (unit.asked or unit.row in divided):
            continue
        if readings.decision(unit.row, rows, unit=unit, reopen=final) != WHOLE:
            continue
        proof = readings.basis(unit)
        if even(proof.context):
            continue  # tie_carriers records the policy resolution separately
        parts = cuts.get(unit.row, ())
        # Once the whole is elected, alternative edits still inform source
        # bounds but do not have to authorize the complete assertion again.
        if not supersedes and not parts and (not record.whole or not _member(proof)):
            continue
        if not supersedes and parts and not _whole_and_remainder(
                record, unit, row, readings, [(cut, cut) for cut in parts], proof):
            chosen = [cut for cut in parts if cut.asked and len(cut.details) == 1
                      and cut.item and cut.item.revision_id == row.revision_id
                      and cut.now == row.statement and _rendered(cut)
                      and verdict(readings.basis(cut).effect) == ASKED]
            if (not _member(proof) or len(chosen) != 1 or not (record.whole or readings.split)
                    or verdict(readings.first.get(remainder_key(unit.row), ())) != VOTE_NOT_ASKED
                    or not _dependent_remainder(row, chosen[0])):
                continue
        result[index] = unit.model_copy(update={
            "votes": proof.context, "basis": proof.model_copy(update={"majority": True})})
    return tuple(result)


def elected_units(
    units: tuple[UnitV1, ...], votes: dict[Keys, Ballots],
) -> tuple[tuple[UnitV1, ...], dict[Keys, Ballots]]:
    """Close only the elected alternative once its final source bounds are known.

    Leave shared numbers intact. Removing a member of a group could allow
    an unrelated action to run without all of its original votes.
    """
    # The store attaches the projected ballots after closing the units.
    elected = {(u.row, u.item.revision_id) for u in units
               if u.item and u.change == WHOLE and u.basis
               and (u.basis.majority or u.basis.resolution == WHOLE)
               and not (u.basis.blocked or u.protected or u.choosable)
               and u.model_copy(update={"votes": votes.get((u.n, u.row), ())}).asked}
    counts = Counter(u.n for u in units)
    omitted = {(u.n, u.row) for u in units if u.item and u.after and counts[u.n] == 1
               and (u.row, u.item.revision_id) in elected}
    return (tuple(u for u in units if (u.n, u.row) not in omitted),
            {k: v for k, v in votes.items() if k not in omitted})


def _smaller_change(
    unit: UnitV1, row: CandidateRow, readings: Readings, *, tied: bool,
) -> bool:
    """Whether the votes on a whole memory can go to this change of it: a single detail, bound
    to the same words at one original position. It needs a majority of its own. Where the
    votes on the whole are ``tied``, one reader who asked for it is enough, unless a majority
    refused it."""
    if (not unit.item or unit.item.revision_id != row.revision_id
            or unit.change != CUT or unit.now != row.statement or not unit.after
            or unit.statement_digest != row.statement_digest or unit.protected
            or unit.choosable or unit.followed_by or len(unit.details) != 1
            or len(unit.sources) != 1 or len(row.quotes) != 1 or len(row.quote_texts) != 1
            or not _rendered(unit) or unit.item.after_digest != statement_digest(unit.after)):
        return False
    proof = readings.basis(unit)
    detail = _piece(row.statement.encode(), *unit.details[0])
    settled = verdict(proof.effect)
    return ((settled == ASKED or tied and ASKED in proof.effect and settled != VOTE_NOT_ASKED)
            and proof.effect == readings.first.get(effect_key(unit))
            and has_content(detail) and row.statement.count(detail) == 1
            and row.quote_texts[0].count(detail) == 1
            and _surface(row, unit.sources[0], "") == detail
            and valid_edit(row.statement, unit.after, row.quote_texts, details=unit.details))


def tie_carriers(
    record: ForgetRequestV1, units: Sequence[UnitV1], readings: Readings,
    held: Collection[str], rows: Mapping[str, CandidateRow],
) -> tuple[UnitV1, ...]:
    """Resolve a divided primary ballot on a whole without pooling rereads or creating votes."""
    if (not readings.broad or readings.naming or not record.whole or record.limits
            or record.selects or record.told):
        return tuple(units)
    counts = Counter(u.n for u in units)
    result = list(units)
    members: dict[str, list[int]] = {}
    for index, unit in enumerate(units):
        members.setdefault(unit.row, []).append(index)
    for index, whole in enumerate(units):
        if (whole.change != WHOLE or not whole.item or whole.row in held
                or whole.protected or whole.choosable or whole.followed_by
                or whole.row not in readings.linked or counts[whole.n] != 1):
            continue
        row = rows.get(whole.row)
        context = readings.first.get(effect_key(whole), ())
        if not row or row.earlier_quotes or not contested(context):
            continue
        decision = readings.decision(whole.row, rows, unit=whole)
        if decision == WHOLE and verdict(context) != ASKED:
            choice = index
        elif decision == SMALLER:
            candidates = [i for i in members[whole.row] if i != index]
            if len(candidates) != 1 or not _smaller_change(
                    units[candidates[0]], row, readings, tied=even(context)):
                continue
            choice = candidates[0]
        else:
            continue
        unit = units[choice]
        if counts[unit.n] != 1:
            continue
        proof = readings.basis(unit).model_copy(update={
            "resolution": WHOLE if choice == index else SMALLER,
            "tied": choice != index and even(context)})
        result[choice] = unit.model_copy(update={"votes": proof.effect, "basis": proof})
    return tuple(result)


def carry_details(
    record: ForgetRequestV1,
    pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings, votes: Mapping[Keys, Ballots],
    rows: Mapping[str, CandidateRow], proposed: set[int],
    questions: Mapping[QuoteSpanV1, Effect], clauses: Mapping[str, Ballots],
) -> list[tuple[UnitV1, UnitV1]]:
    """Keep a subsumed edit's exact source placements in the whole proposal.

    Missing votes on a longer clause leave that clause open. They do not
    erase an independent grant for the detail. A conflicting source vote
    still holds the placement and the guard still checks every byte.
    """
    result = list(pairs)
    for index, (whole, plan) in enumerate(pairs):
        if (whole.change != WHOLE or whole.n not in proposed or not whole.basis
                or not whole.basis.majority or whole.protected or whole.choosable
                or plan.protected or plan.choosable or whole.item != plan.item
                or whole.now != plan.now or whole.sources == plan.sources):
            continue
        row = rows.get(whole.row)
        if not row or not _whole_and_remainder(
                record, whole, row, readings, pairs, readings.basis(whole)):
            continue
        held = [s for s, effect in questions.items() if (given := clauses.get(effect.memory_id))
                and verdict(given) != ASKED]
        extra: list[QuoteSpanV1] = []
        for cut, mapped in pairs:
            if (cut.row != whole.row or cut.change != CUT or cut.n in proposed
                    or cut.protected or mapped.protected or cut.choosable or mapped.choosable
                    or mapped.item != cut.item or mapped.details != cut.details
                    or not cut.item or cut.item.revision_id != row.revision_id
                    or cut.now != row.statement or len(cut.details) != 1 or not _rendered(cut)
                    or verdict(votes.get((cut.n, cut.row), ())) != ASKED
                    or verdict(readings.basis(cut).effect) != ASKED):
                continue
            detail = _piece(row.statement.encode(), *cut.details[0]).strip()
            for part in cut.sources:
                if (part in mapped.sources and has_content(detail)
                        and _surface(row, part, "") == detail
                        and not subtract_spans((part,), whole.sources)
                        and subtract_spans((part,), (*plan.sources, *held)) == (part,)):
                    extra.append(part)
        if extra:
            result[index] = whole, plan.model_copy(update={
                "sources": tuple(dict.fromkeys((*plan.sources, *extra))), "exact_sources": True})
    return result


def _detail_bounds(
    unit: UnitV1, row: CandidateRow, readings: Readings,
    pairs: Sequence[tuple[UnitV1, UnitV1]], sources: tuple[QuoteSpanV1, ...],
) -> tuple[QuoteSpanV1, ...]:
    """A whole assertion may go while the separate remainder ballot keeps its words."""
    key = remainder_key(unit.row)
    if verdict(readings.first.get(key, ())) != VOTE_NOT_ASKED:
        return sources
    approved: list[QuoteSpanV1] = []
    for cut, _ in pairs:
        if (cut.row != unit.row or not cut.item or cut.item.revision_id != row.revision_id
                or cut.now != row.statement or len(cut.details) != 1
                or verdict(readings.basis(cut).effect) != ASKED):
            continue
        detail = _piece(row.statement.encode(), *cut.details[0])
        for part in cut.sources:
            text = _surface(row, part, "")
            if (has_content(text) and token_contained(text, detail)
                    and sum(q.count(text) for q in row.quote_texts) == 1):
                approved.append(part)
    return subtract_spans(sources, subtract_spans(sources, approved))


def _framed_value(
    row: CandidateRow, sources: tuple[QuoteSpanV1, ...], rows: Mapping[str, CandidateRow],
    selectors: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """A stored complementary quote can identify the slot between two fragments."""
    if (len(row.quotes) != 1 or len(row.quote_texts) != 1 or len(sources) not in (1, 2)
            or not row.groups):
        return ()
    quote, text = row.quotes[0], row.quote_texts[0]
    left, right = sources[0], sources[-1]
    lead = _surface(row, left, "")
    if (not has_content(lead) or right.byte_end != quote.byte_end
            or len(clause_pieces(text)) != 1):
        return ()
    if left == right:
        if left.byte_start <= quote.byte_start:
            return ()
        gap = quote.model_copy(update={"byte_end": left.byte_start})
    else:
        end = _surface(row, right, "")
        if not end or has_content(end) or left.byte_end >= right.byte_start:
            return ()
        gap = quote.model_copy(update={"byte_start": left.byte_end, "byte_end": right.byte_start})
    name = _surface(row, gap, "")
    if not name or text.count(name) != 1:
        return ()
    if (left != right and left.byte_start == quote.byte_start
            and any((lead + name) in p for p in selectors)):
        return (left,)
    if not any(
            other.memory_id != row.memory_id and other.readable and gap in other.quotes
            for other in rows.values()):
        return ()
    if (left != right and lead.strip().casefold() in _PLACE_PREPOSITIONS
            and token_contained(name, row.statement)
            and len(token_seq(name)) >= 2):
        return sources
    # A translated predicate in front of a separately cited referent.
    # Its trailing punctuation is outside this assertion.
    if ((left == right or left.byte_start == quote.byte_start) and len(token_seq(lead)) > 1
            and letter_scripts(lead).keys().isdisjoint(letter_scripts(row.statement) -
                                                       letter_scripts(name))
            and any(word in row.statement for word in token_seq(name))):
        return (left,)
    return ()


def _placements(
    row: CandidateRow, claim: str, rows: Mapping[str, CandidateRow], going: Set[str],
) -> dict[QuoteSpanV1, Placement]:
    """Where each citation tells the claim beside what the memories that stay cite there.

    Empty unless the citations together show every word of it: the rest of a claim can be told
    in the words nobody placed.
    """
    kept = [(other.statement, q) for other in rows.values() if other.readable
            and other.memory_id != row.memory_id and other.memory_id not in going
            for q in other.quotes]
    placed: dict[QuoteSpanV1, Placement] = {}
    for quote, text in zip(row.quotes, row.quote_texts, strict=False):
        if not has_content(text) or len(text.encode()) != quote.byte_end - quote.byte_start:
            continue
        placed[quote] = place(text, claim, [
            (statement, [(q.byte_start - quote.byte_start, q.byte_end - quote.byte_start)])
            for statement, q in kept if q.evidence_id == quote.evidence_id
            and q.byte_start < quote.byte_end and quote.byte_start < q.byte_end])
    missing = [found.missing for found in placed.values()]
    return placed if missing and not missing[0].intersection(*missing[1:]) else {}


def cited_in_full(row: CandidateRow, rows: Mapping[str, CandidateRow]) -> bool:
    """Whether its citations show every word of a memory, so that a cut finds them there."""
    return bool(_placements(row, row.statement, rows, frozenset()))


def _cited_names(
    row: CandidateRow, span: QuoteSpanV1, rows: Mapping[str, CandidateRow],
) -> set[str]:
    """Names identified by another citation in this sentence, including a masked name."""
    scope = (*row.quotes, *(q for q, _ in row.around))
    return {name for peer in rows.values() if peer.readable for name in peer.names
            if name and row.statement.count(name) == 1
            and any(q.evidence_id == span.evidence_id == context.evidence_id
                    and context.byte_start <= q.byte_start < q.byte_end <= context.byte_end
                    and context.byte_start <= span.byte_start < span.byte_end <= context.byte_end
                    for context in scope for q in peer.quotes)}


def _translated_slot(
    row: CandidateRow, sources: tuple[QuoteSpanV1, ...], span: QuoteSpanV1, text: str,
    phrases: Sequence[str],
) -> bool:
    """A single translated attribute placed within an explicitly named subject."""
    if (span != sources[0] or len(sources) > 2 or len(row.groups) != 1
            or not letter_scripts(text)):
        return False
    for q, original in zip(row.quotes, row.quote_texts, strict=False):
        if (q.evidence_id != span.evidence_id or q.byte_start >= span.byte_start
                or span.byte_end > q.byte_end or original.count(text) != 1
                or len(clause_pieces(original)) != 1):
            continue
        left, _, right = original.partition(text)
        if not right:
            # The same prefix names the owner and the start of the predicate.
            return len(sources) == 1 and any(
                p.startswith(left) and len(p) >= len(left) + 2 and original.startswith(p)
                for p in phrases)
        if len(sources) == 2:
            tail = sources[1]
            if (tail.evidence_id != q.evidence_id
                    or not span.byte_end < tail.byte_start < q.byte_end):
                return False
            right = _piece(original.encode(), span.byte_end - q.byte_start,
                           tail.byte_start - q.byte_start)
        flank = right if len(sources) == 2 else right[:2]
        return bool(flank and any(p.startswith(left[:1]) and flank in p[1:]
                                  and p.count(flank) == 1 for p in phrases))
    return False


def _named_subject(
    row: CandidateRow, span: QuoteSpanV1, name: str, text: str,
    rows: Mapping[str, CandidateRow],
) -> bool:
    """Match a translated subject to an independently cited relationship at this position."""
    if row.quotes != (span,) or text.count(name) != 1 or name not in row.names:
        return False
    original, _, remainder = text.partition(name)
    subject, _, predicate = row.statement.partition(name)
    return (has_content(original) and has_content(remainder) and has_content(predicate)
            and any(peer.memory_id != row.memory_id and peer.readable
                    and peer.quotes == (span,) and peer.quote_texts == (text,)
                    and (pair := _relation(peer)) and pair[0] == name
                    and same_statement(pair[1], subject)
                    for peer in rows.values()))


def _placed_source(
    unit: UnitV1, row: CandidateRow, sources: tuple[QuoteSpanV1, ...],
    span: QuoteSpanV1, text: str, phrases: Sequence[str], rows: Mapping[str, CandidateRow],
) -> bool:
    """Check a placed predicate against the current revision, including translations."""
    if (not unit.item or unit.item.revision_id != row.revision_id or not row.readable
            or row.statement != unit.now or not row.groups or not _surface(row, span, "")):
        return False
    if len(row.quotes) == 1 and row.quotes == unit.sources and sources == (span,):
        quote = row.quotes[0]
        if (span == quote and row.entity_id == USER and any(
                own_statement(row.statement, name) and states_naming(text, name)
                for name in row.names)):
            return True
        # A translated clause can share just its final value with both the
        # statement and the request. Only the placed value is covered.
        if (quote.byte_start < span.byte_start and quote.byte_end == span.byte_end
                and text.isalpha() and len(token_seq(text)) > 1
                and row.quote_texts[0].count(text) == row.statement.count(text) == 1
                and row.statement.rstrip(".").endswith(" " + text)
                and any(p.endswith(" " + text) for p in phrases)):
            return True
    pair = _relation(row)
    if (pair and text.endswith(pair[0]) and text.count(pair[0]) == 1
            and same_statement(pair[1], text.removesuffix(pair[0]))):
        return True
    if span not in unit.sources:
        return False
    if (len(token_seq(text)) > 1 and token_contained(text, row.statement)
            and sum(t.count(text) for t in row.quote_texts) == 1):
        return True
    if (len(text) > 2 and len(token_seq(text)) > 1 and text in row.quote_texts
            and token_contained(text[1:], row.statement)
            and any(text[0] in phrase for phrase in phrases)):
        return True
    # A literal name can be the only shared script in a translated assertion.
    # Compare the predicates without the independently cited name.
    scripts = letter_scripts(text)
    predicate = row.statement
    if len(letter_scripts(predicate)) > 1:
        for name in sorted(_cited_names(row, span, rows), key=lambda s: (-len(s), s)):
            if name not in text or name in phrases and _named_subject(row, span, name, text, rows):
                predicate = predicate.replace(name, "")
    target = letter_scripts(predicate)
    translated = bool(scripts and target and scripts.keys().isdisjoint(target))
    if translated and _translated_slot(row, sources, span, text, phrases):
        return True
    if len(row.quotes) != 1 or len(row.quote_texts) != 1:
        return False
    quote, original = row.quotes[0], row.quote_texts[0]
    if len(clause_pieces(original)) != 1:
        return False
    if (span == quote and sources == (quote,) and not bound_spans(row.statement, original, quote)
            and (translated or len(content_terms(original) & content_terms(row.statement)) >= 2)):
        return True
    return False


def _whole_bounds(
    unit: UnitV1, row: CandidateRow | None, sources: tuple[QuoteSpanV1, ...],
    rows: Mapping[str, CandidateRow], read: Read, phrases: Sequence[str], readings: Readings,
    selectors: Sequence[str], going: Set[str],
) -> tuple[QuoteSpanV1, ...]:
    """A fragment left by subtraction must still have a positive witness."""
    if not sources or not row or not unit.now:
        return ()
    positive = [*_framed_value(row, sources, rows, phrases or selectors), *row.wrong]
    reviewed = readings.positive.get((unit.n, unit.row), ())
    pair = _relation(row)
    for q, found in _placements(row, unit.now, rows, going).items():
        for a, b in (*found.own, *found.apart):
            own = q.model_copy(update={
                "byte_start": q.byte_start + a, "byte_end": q.byte_start + b})
            # A source that says no more takes the light words beside them along.
            positive.extend((own, *(
                s for s in sources if s.evidence_id == own.evidence_id
                and s.byte_start <= own.byte_start and own.byte_end <= s.byte_end
                and len(clause_pieces(text := _surface(row, s, ""))) == 1
                and clause_words(text) == clause_words(_surface(row, own, "")))))
    for q, text in zip(row.quotes, row.quote_texts, strict=False):
        if not has_content(text) or len(text.encode()) != q.byte_end - q.byte_start:
            continue
        if (pair and text.endswith(pair[0]) and text.count(pair[0]) == 1
                and same_statement(pair[1], text.removesuffix(pair[0]))):
            positive.append(q)
            continue
        bounds = bound_spans(unit.now, text, q)
        if bounds:
            positive.extend(bounds)
        elif negated(text) != negated(unit.now):
            continue
        elif said_in_order(text, (unit.now,)) and said_in_order(unit.now, (text,)):
            positive.append(q)
        else:
            # A claim told in other words, or in another language, still shows what it copies
            # from the message ("实验小学").
            for a, b in place(text, unit.now).told:
                part = _piece(text.encode(), a, b)
                if len(content_terms(part)) >= 2 and token_contained(part, unit.now):
                    positive.append(q.model_copy(update={
                        "byte_start": q.byte_start + a, "byte_end": q.byte_start + b}))
    missing = tuple(s for s in sources if not _surface(row, s, ""))
    texts = _surfaces(missing, rows, read)
    # Independently reviewed restatements neither enlarge nor disqualify
    # the separate citation on the original revision.
    pending = tuple(s for s in sources if s not in reviewed)
    for s in sources:
        text = _surface(row, s, texts.get(s, ""))
        if s in reviewed and has_content(text):
            positive.append(s)
            continue
        if not has_content(text) or len(text.encode()) != s.byte_end - s.byte_start:
            continue
        if (_exact(text, phrases) or same_statement(unit.now, text)
                or _placed_source(unit, row, pending, s, text, phrases, rows)):
            positive.append(s)
        elif s in missing:
            positive.extend(bound_spans(unit.now, text, s))
            # An earlier answer can have masked just the requested name.
            # Restore that one exact-width slot only for the comparison.
            if (unit.item and unit.item.revision_id == row.revision_id
                    and row.quotes == unit.sources == (s,) and unit.now == row.statement):
                for name in _cited_names(row, s, rows).intersection(phrases):
                    gap = " " * (len(name.encode()) + 2)
                    left, hole, right = text.partition(gap)
                    if (hole and left and right and not left[-1].isspace()
                            and not right[0].isspace() and hole not in right
                            and same_statement(unit.now, f"{left} {name} {right}")):
                        positive.append(s)
                        break
    outside = subtract_spans(sources, positive)
    return subtract_spans(sources, outside) if outside else sources


def _crossing_parts(chain: Sequence[CandidateRow]) -> list[QuoteSpanV1]:
    """Place one clause from left to right. Each citation must tell its own new words."""
    sentence = ""
    parts: list[QuoteSpanV1] = []
    for index, row in enumerate(chain):
        q, = row.quotes
        text = _surface(row, q, "")
        start = parts[-1].byte_end if parts else q.byte_start
        overlap = start - q.byte_start
        if not text or start >= q.byte_end or negated(text) != negated(row.statement):
            return []
        if index:
            common = _piece(text.encode(), 0, overlap)
            if (q.byte_start <= chain[index - 1].quotes[0].byte_start
                    or not clause_words(common) or not sentence.endswith(common)):
                return []
        # The preceding assertion may supply the subject of the next one.
        found = place(text, row.statement, [
            (chain[index - 1].statement, [(0, overlap)])] if index else [])
        if found.unknown or found.missing or not any(end > overlap for _, end in found.own):
            return []
        sentence += text.encode()[overlap:].decode()
        parts.append(q.model_copy(update={"byte_start": start}))
    if (len(request_sentences(sentence)) != 1 or len(clause_pieces(sentence)) != 1
            or other_person(sentence, token_seq(sentence))
            or any(unicodedata.category(c).startswith("S") for c in sentence)):
        return []
    return parts


def _whole_citation(
    unit: UnitV1, readings: Readings, rows: Mapping[str, CandidateRow],
) -> bool:
    """A current, agreed whole supported by a single quote and no reserved remainder."""
    if (unit.choosable or unit.protected or not unit.sources
            or readings.decision(unit.row, rows, unit=unit) != WHOLE):
        return False
    row = rows[unit.row]
    rest = remainder_key(unit.row)
    return (len(row.quotes) == 1 and row.groups == ((0,),) and not row.corrects
            and (rest not in readings.shown or one_mind(readings.first.get(rest, ()), ASKED)))


def _reserved(
    approved: Collection[str], rows: Mapping[str, CandidateRow], withheld: Collection[QuoteSpanV1],
) -> list[QuoteSpanV1]:
    """Citations held for another memory or decision."""
    return [*withheld, *(q for row in rows.values() for q in row.earlier_quotes),
            *(q for mid, row in rows.items() if mid not in approved for q in row.quotes)]


def _crossings(
    approved: Collection[str], rows: Mapping[str, CandidateRow], held: Collection[QuoteSpanV1],
) -> Iterator[tuple[list[CandidateRow], list[QuoteSpanV1]]]:
    """A whole clause with no citation held for another memory or decision."""
    selected = [rows[mid] for mid in approved]
    for span in subtract_spans((row.quotes[0] for row in selected), ()):
        if subtract_spans((span,), held) != (span,):
            continue
        chain = sorted((row for row in selected if not subtract_spans(row.quotes, (span,))),
                       key=lambda row: row.quotes[0].byte_start)
        if len(chain) >= 2 and (parts := _crossing_parts(chain)):
            yield chain, parts


def _compatible_bearers(first: CandidateRow, second: CandidateRow) -> bool:
    """An incidental reference cannot identify two different named objects."""
    def bearers(row: CandidateRow) -> set[str]:
        if row.entity_id and row.entity_id != USER:
            return {row.entity_id}
        return set(row.about) - {USER, ""}

    left, right = bearers(first), bearers(second)
    return not left or not right or not left.isdisjoint(right)


def _named_remainder(
    row: CandidateRow, field: str, value: str, readings: Readings,
) -> tuple[str, str] | None:
    """One assignment can supply both values through its voted partition."""
    cut = readings.partitions.get(row.memory_id)
    if (not cut or not cut.item or cut.item.revision_id != row.revision_id
            or cut.now != row.statement or not cut.after or not _rendered(cut)):
        return None
    rest = field_assignment(cut.after)
    if not rest or rest[0] != field or rest[2] or not value.startswith(rest[1]):
        return None
    suffix = value[len(rest[1]):].strip()
    names = [name for name in row.names if gives_name(suffix, name, initial=True)]
    return (names[0], rest[1]) if len(names) == 1 else None


def shared_descriptions(
    units: Iterable[UnitV1], readings: Readings, rows: Mapping[str, CandidateRow],
    withheld: Collection[QuoteSpanV1],
) -> Iterator[tuple[str, str, str]]:
    """A name and description of the same subject quoted in one message."""
    approved = {u.row for u in units
                if _whole_citation(u, readings, rows) and not rows[u.row].sensitive}
    if not approved:
        return
    held = _reserved(approved, rows, withheld)
    # A single field can have both a name and a value. Each can quote
    # just its part of the sentence, or both can quote all of it.
    subjects: dict[tuple[str, str], list[tuple[CandidateRow, str]]] = {}
    for key in sorted(approved):
        row = rows[key]
        assignment = field_assignment(row.statement)
        if assignment and not assignment[2] and row.quote_texts:
            subject = row.quotes[0].evidence_id, assignment[0]
            subjects.setdefault(subject, []).append((row, assignment[1]))
    for (source, field), facts in subjects.items():
        if any(subtract_spans(r.quotes, held) != r.quotes
               or not _surface(r, r.quotes[0], "")
               or any(negated(text) or other_person(text, token_seq(text))
                      for text in (*r.quote_texts, *(t for _, t in r.around)))
               for r, _ in facts):
            continue
        if len(facts) == 1:
            (owner, value), = facts
            named = _named_remainder(owner, field, value, readings)
            if not named:
                continue
            description = owner
            name, value = named
        elif len(facts) == 2:
            (owner, _), (description, value) = sorted(
                facts, key=lambda fact: naming_value(fact[0].statement) is None)
            # Only the placement of the entire clause can prove crossing quotes.
            a, b = sorted((owner.quotes[0], description.quotes[0]), key=lambda q: q.byte_start)
            if a.byte_start < b.byte_start < a.byte_end < b.byte_end:
                continue
            name = naming_value(owner.statement)
        else:
            continue
        if (name and name in owner.names and not naming_value(description.statement)
                and _compatible_bearers(owner, description)
                and not negated(description.statement) and not token_contained(name, value)
                and token_contained(name, owner.quote_texts[0])
                and token_contained(value, description.quote_texts[0])):
            yield source, name, value
    for chain, _ in _crossings(approved, rows, held):
        for first, second in pairwise(chain):
            if not _compatible_bearers(first, second):
                continue
            a, b = first.quotes[0], second.quotes[0]
            common = _surface(first, a.model_copy(update={"byte_start": b.byte_start}), "")
            for owner in (first, second):
                name = naming_value(owner.statement)
                if (name and name in owner.names and token_contained(name, owner.quote_texts[0])
                        and not token_contained(name, common)):
                    yield a.evidence_id, name, common


def _complete_crossings(
    units: list[UnitV1], readings: Readings, votes: Mapping[Keys, Ballots],
    rows: Mapping[str, CandidateRow], proposed: set[int], constrained: set[str],
    withheld: Collection[QuoteSpanV1],
) -> None:
    """Recover joint support that a plan for either memory alone must protect."""
    limited = {u.row for u in units if u.after and (u.n in proposed or not u.basis
               or not one_mind(u.basis.effect, ASKED))}
    approved: dict[str, int] = {}
    for index, u in enumerate(units):
        if (u.change != WHOLE or u.n not in proposed or u.row in constrained or u.row in limited
                or not u.basis or u.basis.blocked
                or not one_mind(u.basis.context, ASKED) or not one_mind(votes[u.n, u.row], ASKED)
                or not _whole_citation(u, readings, rows)):
            continue
        approved[u.row] = index
    if len(approved) < 2:
        return
    for chain, parts in _crossings(approved, rows, _reserved(approved, rows, withheld)):
        owners = [approved[row.memory_id] for row in chain]
        if any(subtract_spans((part,), units[i].sources) == (part,)
               for i, part in zip(owners, parts, strict=True)):
            continue
        for i, part in zip(owners, parts, strict=True):
            unit = units[i]
            if subtract_spans((part,), unit.sources):
                sources = subtract_spans((*unit.sources, part), ())
                units[i] = unit.model_copy(update={"sources": sources})


def _claim_sources(
    record: ForgetRequestV1, old: UnitV1, proof: BasisV1, row: CandidateRow | None,
    readings: Readings, details: DetailReadings, rows: Mapping[str, CandidateRow],
    going: Set[str], sources: tuple[QuoteSpanV1, ...], phrases: Sequence[str],
    claims: Sequence[str], eligible: bool, read: Read, refused: Mapping[str, list[UnitV1]],
    kept_names: Sequence[tuple[str, QuoteSpanV1]], *, entire: bool, selectors: Sequence[str],
) -> tuple[bool, tuple[QuoteSpanV1, ...]]:
    if (not entire and proof.split and old.row in refused and proof.roles[-1]
            and not any(same_statement(old.now or "", p) for p in phrases)):
        pieces: list[UnitV1] = refused[old.row]
        eligible = _selected_claim(record, old, proof, rows, pieces, readings, details, eligible)
        if eligible:
            rest = pieces[0].after or ""
            texts = _surfaces(sources, rows, read)
            sources = tuple(dict.fromkeys(
                bound for span in sources
                for bound in bound_spans(rest, _surface(
                    row, span, texts.get(span, "")), span)))
    elif (not readings.broad and old.row in refused and old.now and proof.nominated
          and any(p.after and _rendered(p) and any(same_statement(p.after, q)
                                                   for q in claims)
                  for p in refused[old.row])):
        # A request for precisely the shorter claim does not include
        # the detail the same readers explicitly declined to remove.
        eligible = False
    if (not readings.broad and old.now and sources and claims
            and len(clause_pieces(old.now)) == 1):
        # A name set into the subject can identify the speaker of the
        # exact requested predicate without being part of that request.
        names = [name for claim in claims for name in left_out(old.now, claim)
                 if not any(token_contained(name, p) for p in phrases)
                 and same_statement(value_pattern(name).sub("", old.now), claim)]
        if names:
            surfaces = _surfaces(sources, rows, read)
            keep = standing(((span, _surface(row, span, surfaces.get(span, "")))
                             for span in sources), names)
            sources = subtract_spans(sources, keep)
    if eligible and row and not row.called and kept_names:
        keepers = [q for name, q in kept_names if name in row.names
                   and any(q.evidence_id == span.evidence_id and q != span
                           and span.byte_start <= q.byte_start
                           and q.byte_end <= span.byte_end for span in row.quotes)]
        sources = subtract_spans(sources, keepers)
    return eligible, _whole_bounds(
        old, row, sources, rows, read, phrases, readings, selectors, going)


def _corrected_name(
    unit: UnitV1, row: CandidateRow, rows: Mapping[str, CandidateRow],
    pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings, phrases: Sequence[str],
) -> bool:
    """A voted old spelling, repeated in the correction of that very name."""
    if not unit.now or not unit.after or len(row.quote_texts) != 1 or len(unit.sources) != 1:
        return False
    aside = replaced_part(unit.now)
    right = naming_value(unit.after)
    if not aside or not right or not any(token_contained(aside[1], p) for p in phrases):
        return False
    wrong = aside[1]
    changed = _surface(row, unit.sources[0], "")
    if (not token_contained(wrong, changed) or token_contained(right, changed)
            or not token_contained(right, row.quote_texts[0])
            or not supported_aside(None, unit, rows, voted=True)):
        return False
    # An old assertion and the retained assertion must be identical
    # except for the spelling, and the latter must cite this exact text.
    for prior, planned in pairs:
        if (prior.n != unit.n or prior.change != WHOLE or planned.protected or not prior.now
                or verdict(readings.basis(prior).context) != ASKED
                or not any(token_contained(wrong, _surface(rows.get(prior.row), q, ""))
                           for q in planned.sources)):
            continue
        corrected, count = value_pattern(wrong).subn(lambda _: right, prior.now)
        if count == 1 and any(other.readable and other.statement == corrected
                              and other.quotes == row.quotes for other in rows.values()):
            return True
    return False


def _displaced_value(
    unit: UnitV1, row: CandidateRow, rows: Mapping[str, CandidateRow],
    accepted: Sequence[UnitV1], proposed: set[int],
) -> bool:
    """Bind an independently voted contrast to the approved value it repeats.

    The full correction can be unrelated. Its separate ballot names only
    the old value. The two original quotes must reproduce exactly the
    proposed cuts and the support of the current assertion.
    """
    if (not unit.now or not unit.after or not row.readable or row.maybe or not row.entity_id
            or len(row.quotes) != len(row.quote_texts) or unit.details):
        return False
    aside = replaced_part(unit.now)
    if not aside or aside[0] != unit.after:
        return False
    for prior in accepted:
        if (prior.change != WHOLE or prior.n not in proposed or prior.row == unit.row
                or prior.choosable or prior.protected or not prior.item or not prior.now
                or not prior.basis or prior.basis.blocked
                or verdict(prior.basis.context) != ASKED
                or not token_contained(aside[1], prior.now)):
            continue
        old = rows.get(prior.row)
        if (old is None or not old.readable or old.maybe or old.entity_id != row.entity_id
                or old.about != row.about or old.revision_id != prior.item.revision_id
                or old.statement != prior.now or len(old.quote_texts) != 1
                or len(old.quotes) != 1 or not old.quote_texts[0]
                or any(token_seq(_surface(old, part, ""))
                       for part in subtract_spans(old.quotes, prior.sources))):
            continue
        cut = linked_projection(prior.now, old.quote_texts[0], unit.now, row.quotes,
                                row.quote_texts)
        if (cut and cut.statement == unit.after and cut.cuts == unit.sources
                and cut.support in support_left(row, unit)):
            return True
    return False


def decided_texts(unit: UnitV1, row: CandidateRow | None) -> tuple[str, ...]:
    """Only what a projected change takes can identify more words of the command."""
    text = unit.now or ""
    return (lost_words(text, unit.after) if unit.after else text,
            *(_surface(row, span, "") for span in unit.sources))


def planned_sources(
    unit: UnitV1, row: CandidateRow | None, phrases: Sequence[str],
) -> tuple[QuoteSpanV1, ...]:
    """Count a citation as covered only where the guard can align it to the assertion."""
    if unit.change != WHOLE or not row or not row.quote_texts:
        return unit.sources
    covered: list[QuoteSpanV1] = []
    for span in unit.sources:
        text = _surface(row, span, "")
        if text and _exact(text, phrases):
            covered.append(span)
        elif text:
            covered.extend(bound_spans(unit.now or "", text, span))
    return tuple(dict.fromkeys(covered))


def _source_binder(
    contexts: Mapping[str, tuple[QuoteSpanV1, ...]], rows: Mapping[str, CandidateRow],
    read: Read, readings: Readings, details: DetailReadings,
) -> Callable[[UnitV1, UnitV1], tuple[BasisV1, bool, bool]]:
    """Keep a contextual source vote only for the exact loss the readers saw."""
    spans = tuple(dict.fromkeys(s for ctx in contexts.values() for s in ctx))
    texts = _surfaces(spans, rows, read)

    def bind(old: UnitV1, new: UnitV1) -> tuple[BasisV1, bool, bool]:
        proof = details.bind(old, readings.basis)
        key = effect_key(old)
        if key not in contexts:
            return proof, not new.protected, False
        effect = readings.shown.get(key)
        if (effect is None or old.sources != new.sources or old.now != new.now
                or not source_loss(new, effect, contexts[key], texts)):
            return proof, False, False
        ballots = readings.first.get(key, ())
        tied = even(ballots)
        proof = proof.model_copy(update={"context": ballots, "effect": ballots, "tied": tied})
        return proof, not new.protected and verdict(ballots) == ASKED, tied

    return bind


def _named_replacement(
    unit: UnitV1, row: CandidateRow, pairs: Sequence[tuple[UnitV1, UnitV1]],
    proposed: set[int], phrases: Sequence[str], readings: Readings,
) -> bool:
    """The old assertion has its own vote here. Another citation states the replacement."""
    sources = unit.sources
    return (unit.after in row.quote_texts and len(row.quotes) == 2
            and len(sources) == 1 and sources[0] in row.quotes
            and row.quote_texts[row.quotes.index(sources[0])] != unit.after and any(
                u.change == WHOLE and u.n in proposed and not v.protected
                and u.sources == v.sources == sources and u.now
                and (name := naming_value(u.now)) and name in phrases
                and name in row.names and not token_contained(name, unit.after or "")
                and verdict(readings.basis(u).context) == ASKED
                for u, v in pairs))


def _resolutions(
    record: ForgetRequestV1, pairs: Sequence[tuple[UnitV1, UnitV1]], readings: Readings,
    votes: Mapping[Keys, Ballots], constrained: set[str], rows: Mapping[str, CandidateRow],
    proposed: set[int],
) -> dict[int, BasisV1]:
    """Recheck a proposed tie on the final before/after pair and original ballot."""
    if not any(old.basis and old.basis.resolution for old, _ in pairs):
        return {}
    clean = [old.model_copy(update={"basis": None}) for old, _ in pairs]
    checked = tie_carriers(record, clean, readings, constrained, rows)
    return {old.n: unit.basis for unit, (old, new) in zip(checked, pairs, strict=True)
            if unit.basis and unit.basis.resolution and old.n in proposed
            and unit.basis == old.basis == new.basis and unit.votes == votes.get((old.n, old.row))
            and old.item == new.item and old.n == new.n and old.change == new.change
            and old.now == new.now and old.after == new.after and old.details == new.details
            and not new.protected and not new.choosable and (
                old.sources == new.sources or old.change == WHOLE
                and not subtract_spans(new.sources, old.sources))}


def _retained_tie(
    unit: UnitV1, proof: BasisV1, readings: Readings, divided: set[str], identified: set[str],
) -> bool:
    """Report a split even when the only smaller offer failed its source check."""
    if proof.resolution == SMALLER:
        return proof.tied
    if not proof.tied or unit.change != WHOLE:
        return False
    if unit.row not in divided and (unit.row in readings.itself or unit.row in identified):
        return True
    return bool(readings.broad and not readings.naming and unit.item
                and unit.row in readings.linked and full(proof.context)
                and (unit.row, unit.item.revision_id) in readings.presented
                and proof.context == readings.first.get(effect_key(unit)))


def project(
    record: ForgetRequestV1, pairs: Sequence[tuple[UnitV1, UnitV1]],
    readings: Readings, votes: Mapping[Keys, Ballots], *, phrases: Sequence[str],
    rows: Mapping[str, CandidateRow], offers: Sequence[Offer], read: Read,
    proposed: set[int], constrained: set[str], identified: set[str],
    reviewed: UnitV1 | None = None,
    detail_readings: DetailReadings | None = None,
    contexts: Mapping[str, tuple[QuoteSpanV1, ...]] | None = None,
    withheld: Collection[QuoteSpanV1] = (),
) -> tuple[tuple[UnitV1, ...], dict[Keys, Ballots]]:
    """Freeze eligibility on the numbered row and map votes to the final byte coordinates."""
    details = detail_readings or DetailReadings()
    bind = _source_binder(contexts or {}, rows, read, readings, details)
    resolved = _resolutions(record, pairs, readings, votes, constrained, rows, proposed)
    result: list[UnitV1] = []
    mapped: dict[Keys, Ballots] = {}
    divided = {u.row for _, u in pairs if u.after is not None}
    anchored = bool(readings.itself and any(
        u.row in readings.itself and u.now and any(same_statement(u.now, p) for p in phrases)
        for u, _ in pairs))
    raw = (record.words or "").encode()
    selectors = tuple(_piece(raw, a, b) for a, b in record.asked) if not phrases else ()
    aliases = _aliases(pairs, readings, proposed, rows, phrases or selectors)
    claims = [asked_fact(p) for p in phrases]
    terms = content_terms(" ".join(phrases) or record.words or "")
    refused, elected, going, kept, sentences, retained, kept_names = _witnesses(
        pairs, readings, proposed, rows)
    confirmed = _confirmed_rows(rows, elected, aliases)
    cuts: list[UnitV1] = []
    # Some replacements are shown once as the old assertion, under the same number.
    previous = {(u.n, u.followed_by): u for u, _ in pairs if u.followed_by
                and verdict(readings.basis(u).context) == ASKED}

    def is_named(unit: UnitV1, row: CandidateRow | None, proof: BasisV1, answers: Ballots,
                 sources: tuple[QuoteSpanV1, ...]) -> bool:
        """Membership can come from the words, a bearer or a confirmed spelling."""
        if row is None:
            return False
        if readings.broad and unit.change == WHOLE and any(
            terms.intersection(content_terms(text))
            for text in (row.statement, *row.quote_texts, *row.names, *row.labels)
        ):
            return True
        if (unit.change == WHOLE and not record.limits and not record.selects
                and verdict(proof.effect) == ASKED and verdict(answers) == ASKED):
            if (readings.broad and readings.slots and not proof.roles[-1]
                    and _shared_subject(row, rows, pairs, readings)):
                return True
            if not readings.split:
                if (row.confirmed_person and unit.row in identified and readings.broad
                        and verdict(proof.context) == ASKED):
                    return True
                if unit.row in elected and (unit.row in confirmed or row.quotes == sources
                        and _same_bearer(row, rows, elected, phrases)):
                    return True
        return _named_alias(unit, row, proof, readings, aliases)

    for old, new in pairs:
        proof, safe, source_tie = bind(old, new)
        answers = votes.get((old.n, old.row), ())
        row = rows.get(old.row)
        sources = new.sources
        majority = bool(old.basis and old.basis.majority and old.n in proposed)
        if majority and old.change == WHOLE:
            safe = (safe and answers == proof.context and old.item == new.item
                    and readings.decision(old.row, rows, unit=new) == WHOLE)
        named = is_named(old, row, proof, answers, sources)
        selection = selectors if old.change == CUT and not phrases else phrases
        eligible = _supported(old, proof, readings, selection, answers, details, anchored, named)
        if _same_review(reviewed, old, new, answers) or details.refined(old) and (
                verdict(answers) == ASKED):
            eligible = True
        if old.n in resolved:
            proof, eligible = resolved[old.n], True
        if new.after is not None:
            voted = verdict(proof.effect) == ASKED
            if old.change == DROP_ASIDE:
                new = narrow_aside(previous.get((old.n, old.row)), new, rows, voted=voted)
                sources = new.sources
            if (old.change == DROP_ASIDE and (not proof.effect or voted)
                    and (not voted or eligible or (
                        (aside := replaced_part(old.now or "")) and _exact(aside[1], phrases)))
                    and supported_aside(
                        previous.get((old.n, old.row)), new, rows, voted=voted)):
                eligible = True
            elif safe and row is not None:
                if _translated_detail(old, new, row):
                    # A surviving translation cannot expand the mapped mask.
                    sources = old.sources
                    new = new.model_copy(update={"sources": sources})
                    if (not readings.split and verdict(proof.context) == PART and voted
                            and len(terms.intersection(content_terms(row.quote_texts[0]))) >= 2):
                        eligible = True
                if (eligible and voted and old.change == CUT and old.n in proposed
                        and old.row not in constrained and not old.protected
                        and not old.choosable and not new.choosable and old.item == new.item
                        and old.details == new.details and old.sources == new.sources
                        and readings.broad and old.row in readings.linked and _member(proof)
                        and not (record.limits or record.selects or record.told)
                        and verdict(answers) == ASKED and verdict(proof.context) != ASKED
                        and (narrow := _narrow_modifier(new, row, offers))):
                    new, sources = narrow, narrow.sources
                else:
                    safe = _matches(new, row, offers, rows, phrases)
                if (safe and not eligible and voted and old.change == DROP_ASIDE
                        and old.now == new.now and old.after == new.after
                        and old.sources == sources and verdict(answers) == ASKED):
                    eligible = (_displaced_value(new, row, rows, result, proposed)
                                or _corrected_name(new, row, rows, pairs, readings, phrases))
                if (safe and not eligible and voted and old.change == CUT and not old.details
                        and verdict(proof.context) == PART and verdict(answers) == ASKED):
                    eligible = _named_replacement(new, row, pairs, proposed, phrases, readings)
            if new.n in proposed and not eligible:
                safe = False
            if (safe and eligible and voted and new.n in proposed and old.change == CUT
                    and old.row in readings.itself and len(old.details) == 1
                    and verdict(proof.context) == PART
                    and verdict(proof.remainder) == VOTE_NOT_ASKED):
                cuts.append(new)
        elif new.change == WHOLE:
            entire = old.n in resolved or (safe and old.n in proposed and old.row not in constrained
                      and old.item == new.item and old.now == new.now
                      and _whole_and_remainder(record, old, row, readings, pairs, proof))
            if (not eligible and safe and row and old.n in proposed and not readings.broad
                    and not anchored and old.row not in divided and not record.limits
                    and not record.selects and not record.told and proof.roles[2] >= 2
                    and proof.roles[2] * 2 > proof.roles[-1] and verdict(proof.context) == ASKED
                    and verdict(proof.effect) == ASKED and verdict(answers) == ASKED
                    and _identified_predicate(row, sources, sentences, retained, cuts)):
                eligible = True
            if (eligible and safe and row and old.row in elected and readings.broad
                    and not readings.split and not record.limits and not record.selects
                    and verdict(proof.effect) == ASKED and verdict(answers) == ASKED
                    and not subtract_spans(old.sources, sources)):
                sources = _role_prefix(row, sources, phrases, kept)
            eligible, sources = _claim_sources(
                record, old, proof, row, readings, details, rows, going, sources, phrases, claims,
                eligible or entire, read, refused, kept_names, entire=entire, selectors=selectors)
            if (safe and eligible and row and old.n in proposed and readings.broad
                    and old.row in divided and not (record.limits or record.selects)
                    and _member(proof) and verdict(proof.context) == ASKED):
                sources = _detail_bounds(old, row, readings, pairs, sources)
            if (eligible and old.row in readings.itself and not readings.broad
                    and old.row not in constrained and old.row not in divided
                    and (readings.linked <= readings.itself or anchored)
                    and not (record.limits or record.selects or new.choosable)
                    and contested(proof.context) and verdict(proof.context) == ASKED
                    and PART not in proof.context):
                majority = True
                answers = proof.context
        kept_source = _retained_sentence(new, proof, retained)
        safe = safe and not kept_source
        blocked = new.n in proposed and not new.protected and not (safe and eligible)
        tied = source_tie or _retained_tie(old, proof, readings, divided, identified)
        result.append(new.model_copy(update={
            "sources": sources, "exact_sources": True, "protected": not safe,
            "basis": proof.model_copy(update={
                "blocked": blocked, "majority": majority, "tied": tied}),
            "choosable": new.choosable or (blocked and not kept_source),
        }))
        mapped[new.n, result[-1].row] = answers
    if readings.whole_subject(record):
        _complete_crossings(result, readings, mapped, rows, proposed, constrained, withheld)
    return tuple(result), mapped
