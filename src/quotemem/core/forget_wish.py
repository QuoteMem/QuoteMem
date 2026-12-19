"""Resolve an authenticated forget request over a single snapshot of parts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from quotemem.core.forget_parts import (
    BEARER,
    NAME,
    NUMBER,
    RELATION,
    VALUE,
    WHOLE,
    Part,
    Parts,
    Target,
    Wish,
)
from quotemem.core.forget_reword import listed_values
from quotemem.core.statement import token_contained
from quotemem.decide.policy import settle

Intent = Literal["forget", "none", "unclear"]


@dataclass(frozen=True, slots=True)
class Ballot:
    """A reader's proposal in plan-local IDs and exact UTF-8 request ranges.

    Each whole ID stands for its own row. Keep is explicit protection, not an
    instruction to erase everything else. Values are obligations of a request,
    never authority to take a row.
    """

    intent: Intent
    targets: tuple[str, ...] = ()
    keep: tuple[str, ...] = ()
    whole: tuple[str, ...] = ()
    values: tuple[tuple[int, int], ...] = ()


def _one_edit(left: str, right: str) -> bool:
    """One insertion, deletion, substitution or adjacent transposition."""
    if left == right or min(len(left), len(right)) < 3 or abs(len(left) - len(right)) > 1:
        return False
    if len(left) > len(right):
        left, right = right, left
    at = next((i for i, (a, b) in enumerate(zip(left, right, strict=False)) if a != b),
              len(left))
    if len(left) != len(right):
        return left[at:] == right[at + 1:]
    return (left[at + 1:] == right[at + 1:] or
            left[at:at + 2][::-1] == right[at:at + 2] and left[at + 2:] == right[at + 2:])


def _choices(request: str, parts: Sequence[Part], owners: dict[str, Parts]) -> str:
    """Name alternatives from the offered snapshot, never from generated text."""
    def safe(text: str) -> bool:
        return bool(text.strip()) and len(text) <= 80 and text.isprintable() and not any(
            c.isdigit() or c in "?？" for c in text)

    labels: list[str] = []
    different = len({owners[p.id].bearer for p in parts}) > 1
    for part in parts:
        bearer = next((p.value for p in owners[part.id].parts if p.kind == BEARER), "")
        label = part.value if part.kind not in (BEARER, RELATION, WHOLE, NUMBER) else ""
        if not safe(label):
            label = ""
        if different and safe(bearer):
            label = f"{bearer} ({label})" if label else bearer
        if label:
            labels.append(label)
    return part_question(request, list(dict.fromkeys(labels)))


def part_question(
    request: str, names: list[str], *, asked: str = "", part_only: bool = False,
    answered: bool = False, matches: int = 0,
) -> str:
    """Ask once for the detail, then point to the preview on the Memories page.

    ``matches``: how many memories are in doubt when none of them can be named (they are
    private). Over one, the question says how many and asks for other words, never a bare
    "which"."""
    chinese = any("\u4e00" <= c <= "\u9fff" for c in request)
    if part_only:
        if answered:
            if chinese:
                return "没有改动。请在“记忆”页选“忘记一件事”，输入细节，确认前核对范围。"
            return ("Nothing changed. On the Memories page, choose “Forget a fact” and enter "
                    "the detail. Check what will be removed before you confirm.")
        if not names:
            return ("没有改动。请写出想忘掉的细节原文。" if chinese else
                    "Nothing changed. Give the exact words of the detail to forget.")
        question = "只想忘掉哪一部分？" if chinese else "Which part should I forget?"
        return "\n".join([question, *names])
    if asked and len(names) == 2:
        selected = [v for v in names if token_contained(v, asked) or token_contained(asked, v)]
        if len(selected) == 1:
            take, = selected
            keep = names[1] if take == names[0] else names[0]
            if chinese:
                return f"只忘掉“{take}”并保留“{keep}”，忘掉整句，还是不改？"
            return f"Forget only {take} (keep “{keep}”), the whole sentence, or leave it?"
    if len(names) == 1:
        return f"你想忘掉的是“{names[0]}”吗？" if chinese else f"Did you mean {names[0]}?"
    if not names and matches > 1:
        if chinese:
            return f"有 {matches} 条私密记忆符合，没有改动。是哪一条？请换个说法，比如何时说的。"
        return (f"{matches} private memories match, so nothing changed. Which one do you mean? "
                "Say it in other words, for example when you said it.")
    if chinese:
        return "你想忘掉哪一项" + ("，" + "还是".join(names[:4]) if names else "") + "？"
    if names:
        return "Which should I forget, " + " or ".join(names[:4]) + "?"
    return "Which memory should I forget?"


def _named(request: str, spans: Sequence[tuple[int, int]]) -> tuple[str, ...]:
    raw = request.encode()
    end = 0
    values: list[str] = []
    for first, stop in sorted(spans):
        if type(first) is not int or type(stop) is not int or not end <= first < stop <= len(raw):
            raise ValueError("Invalid request range")
        value = raw[first:stop].decode()
        if not value.strip():
            raise ValueError("Empty value")
        values.append(value)
        end = stop
    return tuple(dict.fromkeys(values))


def _folded(words: Sequence[str]) -> set[str]:
    return {word.casefold() for word in words}


def _forms(part: Part) -> set[str]:
    return _folded((part.value, part.quoted_value)) - {""}


def _fact(row: Parts) -> tuple[str, str]:
    """Only a known bearer and an unchanged predicate can link two rows."""
    relation = next((p.value.casefold() for p in row.parts if p.kind == RELATION), "")
    subject = next((p.value.casefold() for p in row.parts if p.kind == BEARER), "")
    return row.bearer, (subject + "\0" + relation if subject and relation else row.memory_id)


def complete_assignment(row: Parts, target: Target) -> bool:
    """Every argument was selected and named. A subject and verb cannot stand alone."""
    syntax = {p.id for p in row.parts if p.kind in (BEARER, RELATION)}
    arguments = [p for p in row.parts if p.id not in syntax]
    if (target.whole or len(syntax) != 2 or set(row.required) != syntax
            or len(row.sources) != 1 or not arguments
            or {p.id for p in arguments} != set(target.part_ids)):
        return False
    if not (all(p.kind == VALUE for p in arguments) and len(arguments) >= 2
            or len(arguments) == 1 and arguments[0].kind == NUMBER):
        return False
    names = _folded(target.values)
    matches = [_forms(p) & names for p in arguments]
    return (len(names) == len(arguments) and all(len(m) == 1 for m in matches)
            and set[str]().union(*matches) == names)


def _complete_list(
    request: str, rows: tuple[Parts, ...], ballots: Sequence[Ballot],
) -> Wish | None:
    """Authorize only the complete set of independently named assignments.

    An enumeration can be translated as a group. No individual translation
    is inferred. Each reading must select every argument on the same subject
    and predicate, and attest to the entire explicit list in the request.
    """
    if len(rows) < 2 or len({_fact(row) for row in rows}) != 1:
        return None
    listing = listed_values(request)
    if not listing or not listing.inclusive or not listing.label:
        return None
    args: list[Part] = []
    for row in rows:
        syntax = {p.id for p in row.parts if p.kind in (BEARER, RELATION)}
        values = [p for p in row.parts if p.id not in syntax]
        if (len(syntax) != 2 or set(row.required) != syntax or len(row.sources) != 1
                or not values or any(p.kind != VALUE or not p.quote for p in values)):
            return None
        args.extend(values)
    ids = {p.id for p in args}
    if (len({p.value.casefold() for p in args}) != len(ids)
            or len(ids) != len(listing.values)
            or any(b.keep or b.whole or set(b.targets) != ids
                   or frozenset(_folded(_named(request, b.values))) != listing.values
                   for b in ballots)):
        return None
    # A single target binds the list as a unit. The plan may not attach
    # a translation to one head that the readers assigned to the group.
    return Wish((Target(rows[0].bearer, tuple(p.id for r in rows for p in r.parts),
                        _named(request, ballots[0].values), whole=True),), (),
                assignments=tuple((row.memory_id, row.revision_id) for row in rows))


def decide_wish(
    request: str, rows: tuple[Parts, ...], ballots: Sequence[Ballot], *, replacing: bool = False,
) -> Wish:
    """Bind settled part selections and every explicit obligation to the original rows."""
    parts = {p.id: p for row in rows for p in row.parts}
    owners = {p.id: row for row in rows for p in row.parts}
    unchanged = Wish(targets=(), keep=tuple(parts))
    if (len(parts) != sum(len(row.parts) for row in rows) or "" in parts
            or any(not r.bearer for r in rows)):
        raise ValueError("Unbound or repeated part")
    if not ballots or not request.strip() or any(v.intent == "none" for v in ballots):
        return unchanged

    def ask(ids: set[str]) -> Wish:
        choices = [p for p in parts.values() if p.id in ids]
        return Wish(targets=(), keep=tuple(parts), unclear=_choices(request, choices, owners))

    proposals: list[tuple[frozenset[str], frozenset[str], tuple[str, ...]]] = []
    protected: set[str] = set()
    for vote in ballots:
        if not set((*vote.targets, *vote.keep, *vote.whole)) <= parts.keys():
            raise ValueError("Unknown part")
        handles = (*vote.targets, *vote.keep, *vote.whole)
        if len(set(handles)) != len(handles):
            raise ValueError("Repeated or conflicting part")
        if any(parts[key].kind not in (BEARER, WHOLE) for key in vote.whole):
            raise ValueError("Only a row handle can select the whole fact")
        named = _named(request, vote.values)
        whole = frozenset(p.id for anchor in vote.whole for p in owners[anchor].parts)
        if whole.intersection((*vote.targets, *vote.keep)):
            raise ValueError("Conflicting whole and detail selections")
        protected.update(vote.keep)
        if any(parts[i].kind in (WHOLE, RELATION, BEARER) for i in vote.targets):
            return ask(set(vote.targets))
        selected = set(vote.targets) | whole
        # A list can be distributed over several revisions of the same fact.
        # A scope is established by a selected part, never by shared spelling.
        values = _folded(named)
        scopes = {(_fact(owners[i]), parts[i].kind) for i in vote.targets}
        selected.update(p.id for row in rows for p in row.parts
                        if (_fact(row), p.kind) in scopes and _forms(p) & values)
        proposals.append((frozenset(selected), whole, named))

    offered = set[str]().union(*(ids for ids, _, _ in proposals))
    values = tuple(dict.fromkeys(v for _, _, named in proposals for v in named))
    known = {form for part in parts.values() if part.kind == NAME for form in _forms(part)}
    spellings = {v: v.casefold() for v in values}
    unfamiliar = set(spellings.values()) - known
    near = {p.id for p in parts.values() if p.kind == NAME
            if any(_one_edit(v, form) for v in unfamiliar for form in _forms(p))}
    if near:
        return ask(near)
    # An agreement on several people does not prove that a shared value
    # belongs to all of them. Resolve one bearer per authenticated request.
    if len({owners[key].bearer for key in offered}) > 1:
        return ask(offered)
    if any(v.intent != "forget" for v in ballots) or offered & protected:
        return ask(offered)
    # A majority cannot silently switch the bearer, reverse an exception,
    # or turn a proposed detail cut into a whole loss.
    # A reader finding no match does not nominate a competing fact.
    # It still counts in the vote. It cannot support a whole-row deletion.
    if (len({frozenset(_fact(owners[i]) for i in ids) for ids, _, _ in proposals if ids}) > 1
            or len({whole for _, whole, _ in proposals}) > 1):
        return ask(offered)
    options = [tuple(sorted(ids)) for ids, _, _ in proposals]
    decision = settle("forget_ask", [str(options.index(option)) for option in options],
                      frozenset())
    if decision.value is None:
        return ask(offered)
    chosen, whole, _ = proposals[int(decision.value)]
    if not chosen:
        return unchanged
    if any(ids and chosen.isdisjoint(ids) for ids, _, _ in proposals):
        return ask(offered)
    if not replacing and (listed := _complete_list(request, rows, ballots)) is not None:
        return listed
    groups: dict[tuple[str, str, bool], list[str]] = {}
    for key in parts:
        if key in chosen:
            groups.setdefault((*_fact(owners[key]), key in whole), []).append(key)
    # Keep unmatched obligations without assigning the values of one person's
    # selected fact to another person's. If an unmatched value has no unique
    # fact, its owner needs a choice before the cut.
    unmatched = {v for v in values if not any(spellings[v] in _forms(parts[i]) for i in chosen)}
    if unmatched and len(groups) > 1:
        return ask(offered)
    targets = tuple(Target(
        bearer=bearer, part_ids=tuple(ids), whole=entire,
        values=tuple(v for v in values if v in unmatched or any(
            spellings[v] in _forms(parts[i]) for i in ids)))
        for (bearer, _, entire), ids in groups.items())
    wish = Wish(targets=targets, keep=tuple(i for i in parts if i not in chosen))
    # A keyed replacement can keep the field while retiring its old number.
    # Resolve this before binding any keep. Every voter must target that one
    # number and any competing independent keep still vetoes the proposal.
    if (replacing and len(rows) == len(targets) == 1 and len(chosen) == 1
            and complete_assignment(rows[0], targets[0])
            and any(not vote.keep for vote in ballots)
            and (not protected or protected == set(rows[0].required))
            and all(frozenset(vote.targets) == chosen for vote in ballots)):
        return wish
    return wish.protecting(rows, protected)
