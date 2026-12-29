"""The lean Add mode's local judge: judge-v8 verdicts without a model call.

The full Add mode reviews every extracted member with the memory judge, a
model call per member or per packet of four. On LoCoMo the judge
made 92% of all chat calls and 89% of the chat tokens: about 920 of 1,031 tokens
per source word. Nearly all of that review confirms what a fresh member already
is: 98.75% of member/target pairs were ``independent``, and 74% of members had
no relation, identity, support or form finding at all.

The lean mode (``judge_mode = "local-lean-v1"`` in the frozen extraction
policy) keeps extraction, source labels and every stage around the judge, and
answers each judge-batch-v8 request locally and deterministically:

- every support group is ``supported``, the fidelity ``complete`` and the
  atomicity ``atomic`` (``indivisible`` when the member's form excludes it);
- a ``nominated`` slot is confirmed; an ``open`` slot is ``ambiguous``, as the
  model judged every open slot, so its member settles
  ``identity_unresolved`` exactly as before;
- a sensitive member's attribution is ``direct`` (resolution still requires a
  user-supported quote for it);
- a current memory of the same kind, time (``_same_time``) and ordered identifiers whose
  statement is a near copy
  of the member's (token Jaccard at least ``SAME_JACCARD``), its words written with the same
  signs (``keeps_signs``: "$500" is not "€500"), is ``same``;
- when the member states an explicit correction (``judge_structure.explicit_correction``:
  the extraction wrote its ``corrects_text``, its statement says "<new>, not <old>",
  or a cited contrast identifies both numbers of a revised field), a
  unique matching current memory that gives no proper name, nominated by its
  ``revises`` or an exact correction cue and said strictly
  before the member's latest quote, is ``update``, with that quote as ``change_span``: the
  newer value ends the stale memory, which stays in its history, instead of standing beside
  it as a current fact. Its
  ``supersedes`` link records the explicit correction, so forgetting the correction also
  forgets the value it ended and both are tombstoned, as after a ``correct``. A
  bare ``revises`` hint stays ``independent``: updating on it ended memories that still
  hold (it cost 8.2 points on BEAM-100K multi-session), while an explicit
  correction left beside its stale value lost knowledge edits to the old value
  (72% of public MQuAKE-Remastered answers);
- every other target is ``independent``;
- with a repeat vote, only an identical statement from a later user assertion is
  ``told_again``. The vote decides which facts to withhold. Without that vote, a
  tombstone whose statement the member nearly restates (Jaccard at least
  ``RESTATES_JACCARD``, or the member holding ``RESTATES_CONTAINMENT`` of its
  tokens) is ``restates``, which rejects the member;
  any other tombstone is ``other``.

The verdicts pass the same acceptance, persistence, confirmation votes
and resolution as a model's, so identity, binding, idempotency and the strict
request queue are unchanged. They are recorded with ``LEAN_JUDGE_MODEL`` as both
requested and resolved model and zero usage, so a lean verdict is never mistaken
for, or reused as, a model verdict: the lean judge binding differs from the
model's (``providers/bindings.judge_binding_for_policy``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Final

from quotemem.core import forget_reword
from quotemem.core.descriptor_repair import descriptor_change, kind_assertion, named_kinds
from quotemem.core.errors import QuoteMemError
from quotemem.core.inference import ProviderUsage
from quotemem.core.judge_output import (
    JUDGE_BATCH_V8_SCHEMA_ID,
    CatalogEntryV8,
    JudgeAnchorV8,
    JudgeBatchOutputV8,
    JudgeBatchReplyItemV8,
    JudgeBatchRequestV8,
    JudgeEntityEntryV8,
    JudgeEntityVerdictV8,
    JudgeForgottenEntryV8,
    JudgeMemberV8,
    JudgeMemoryEntryV8,
    JudgeMessageEntryV8,
    JudgeRelationV8,
    JudgeTimeV8,
    JudgeTombstoneVerdictV8,
    JudgeV8,
    request_constraints,
)
from quotemem.core.judge_structure import (
    NO_CONSTRAINTS,
    MemberConstraintsV1,
    correction_parts,
    explicit_correction,
    recurring_schedule,
    same_field,
    without_time_phrases,
)
from quotemem.core.statement import folded, keeps_signs, token_seq
from quotemem.core.written_names import name_words
from quotemem.ingestion.temporal_lexicon import DAYS, fold_time, names_time_of_day
from quotemem.providers.bindings import LEAN_JUDGE_MODEL
from quotemem.providers.contracts import InferenceRequest, InferenceResult

SAME_JACCARD: Final = 0.9
"""Token Jaccard from which a current memory of the same kind and time is ``same``.

On the LoCoMo calibration run at 0.9, 86% of the memory pairs flagged were judged ``same`` by the
model.
"""

RESTATES_JACCARD: Final = 0.5
RESTATES_CONTAINMENT: Final = 0.8
"""A tombstone is ``restates`` from this Jaccard, or when the member holds this share of
its tokens; lower than ``SAME_JACCARD`` because relearning a forgotten fact is worse than
a duplicate."""

LEAN_REASON: Final = "Lean local review: no model call; no near-identical target."
LEAN_SAME_REASON: Final = "Lean local review: a current memory states the same fact."
LEAN_UPDATE_REASON: Final = "Lean local review: the correction matches one earlier memory."


def _tokens(text: str) -> frozenset[str]:
    return frozenset(token_seq(text))


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _identifier_runs(text: str) -> list[re.Match[str]]:
    """Locate whole identifiers and their field boundaries in the same folded text."""
    if not any(char.isdecimal() for char in text):
        return []
    return list(forget_reword.CODE_RUN.finditer(folded(text)))


def _identifier_key(run: re.Match[str]) -> str:
    """Ignore separators but keep leading zeros."""
    return run.group().replace("-", "").replace(" ", "")


def _identifiers(text: str) -> list[str]:
    return [_identifier_key(run) for run in _identifier_runs(text)]


def _field(run: re.Match[str]) -> tuple[str, str]:
    """Return the label and suffix surrounding a single identifier."""
    return run.string[:run.start()], run.string[run.end():]


def _same_time(left: JudgeTimeV8, right: JudgeTimeV8) -> bool:
    """Compare resolved dates across languages. Keep the wording for undated times, hours
    and parts of a day that the date alone cannot distinguish."""
    if left.valid_from is None and left.valid_to is None or left.granularity == "HOUR" or any(
            names_time_of_day(time.text or "") for time in (left, right)):
        return left == right
    return (left.valid_from, left.valid_to, left.granularity) == (
        right.valid_from, right.valid_to, right.granularity)


def _same(member: JudgeMemberV8, words: frozenset[str], entry: CatalogEntryV8) -> bool:
    """Whether a target is a current memory stating the member's fact again."""
    return (
        isinstance(entry, JudgeMemoryEntryV8) and entry.kind == member.kind
        and _same_time(member.time, entry.time)
        and _jaccard(words, _tokens(entry.statement)) >= SAME_JACCARD
        and _identifiers(member.statement) == _identifiers(entry.statement)
        and keeps_signs(member.statement, entry.statement)
        and keeps_signs(entry.statement, member.statement)
    )


def _forgotten(member: JudgeMemberV8, words: frozenset[str], handle: str,
               entry: CatalogEntryV8, repeat_vote: bool) -> JudgeTombstoneVerdictV8:
    """An exact new telling can pass the commit fence. Only unvoted review uses overlap."""
    if isinstance(entry, JudgeForgottenEntryV8):
        if repeat_vote:
            if handle in member.told_after and member.statement == entry.statement:
                return JudgeTombstoneVerdictV8(tombstone=handle, verdict="told_again")
        else:
            forgotten = _tokens(entry.statement)
            held = len(words & forgotten) / len(forgotten) if forgotten else 0.0
            if _jaccard(words, forgotten) >= RESTATES_JACCARD or held >= RESTATES_CONTAINMENT:
                return JudgeTombstoneVerdictV8(tombstone=handle, verdict="restates")
    return JudgeTombstoneVerdictV8(tombstone=handle, verdict="other")


def _latest_quote(
    member: JudgeMemberV8, catalog: Mapping[str, CatalogEntryV8],
) -> tuple[str, str] | None:
    """The member's latest quote handle and its message's ``said_at``; None without a dated one."""
    dated = [(entry.said_at, quote.handle) for quote in member.quotes
             if isinstance(entry := catalog.get(quote.source), JudgeMessageEntryV8)]
    if not dated:
        return None
    said_at, handle = max(dated, key=lambda pair: pair[0])
    return handle, said_at


def _number_change(statement: str, current: str, denied: str, prior: str, source: str, *,
                   cue_matches: bool) -> bool:
    """Match one complete value on each side of the same field in the cited direction. The
    ``statement`` says the ``current`` value and the ``denied`` one."""
    proposed, previous = _identifier_runs(current), _identifier_runs(prior)
    if len(proposed) != 1 or len(previous) != 1:
        return False
    new, old = _identifier_key(proposed[0]), _identifier_key(previous[0])
    if new == old or (denied and _identifiers(denied) != [old]):
        return False
    if forget_reword.number_replacement(statement, prior, source):
        return _identifiers(source) == [new, old]
    label, suffix = _field(proposed[0])
    prior_label, tail = _field(previous[0])
    if (not same_field(token_seq(label), token_seq(prior_label))
            or token_seq(suffix) != token_seq(tail)):
        return False
    stated, retired = correction_parts(source)
    if not retired and denied and forget_reword.reports_retirement(source):
        stated, retired = forget_reword.change_parts(source)
    if retired:
        return _identifiers(stated) == [new] and _identifiers(retired) == [old]
    return cue_matches and not denied and _identifiers(source) == [new]


def _named_kind_change(statement: str, current: str, prior: str, source: str) -> bool:
    """Match a quoted kind correction whose subject was named after the old kind."""
    change = descriptor_change(statement)
    assertion = kind_assertion(current)
    if change is None or change.naming or assertion is None:
        return False
    subject, new = assertion
    if new != change.new or token_seq(statement) != token_seq(source):
        return False
    # A name mentioned elsewhere in a longer fact cannot identify its changed field.
    name = token_seq(subject)
    return (tuple(subject.split()) == name_words(prior)
            and token_seq(prior)[-len(name):] == name
            and named_kinds(prior, (subject,)) == (change.old,))


def _matches(member: JudgeMemberV8, entry: JudgeMemoryEntryV8, source: str) -> bool:
    """Check the earlier assertion against the correction's field and displaced value.

    "The user's locker is now 12." and "... is 13, not 12." name one field: words that say only
    when a value holds are not compared. Such a word can be the value ("starts now, not at
    noon"), so the texts are compared as written first.
    """
    if any(_displaces(member, entry, source, read) for read in (str, without_time_phrases)):
        return True
    # The same schedule may appear only in the earlier time field.
    schedule = entry.time.text
    if not schedule or recurring_schedule(schedule) != schedule:
        return False
    current, _ = correction_parts(member.statement)
    if not current.endswith(" " + schedule):
        return False
    return _displaces(member, entry, source, lambda text: text.removesuffix(" " + schedule))


def _displaces(member: JudgeMemberV8, entry: JudgeMemoryEntryV8, source: str,
               read: Callable[[str], str]) -> bool:
    """`_matches`, with every text compared as ``read`` gives it."""
    current, denied = map(read, correction_parts(member.statement))
    prior = read(correction_parts(entry.statement)[0])
    cue = token_seq(read(member.corrects_text or ""))
    held, stated = token_seq(prior), token_seq(current)
    if not member.revises and cue != token_seq(read(entry.statement)):
        return False
    if _number_change(member.statement, current, denied, prior, source, cue_matches=cue == held):
        return True
    kept = _identifiers(current)
    lost = [number for number in _identifiers(prior) if number not in kept]
    if (not explicit_correction(member.statement, member.corrects_text)
            or denied and _identifiers(denied) != lost):
        return False
    replaced = token_seq(denied)
    label = held[:-len(replaced)] if replaced and not _identifiers(denied) else []
    if label and held[len(label):] == replaced and any(
            same_field(stated[:end], label) for end in range(1, len(stated))):
        return True
    # The contrast can repeat part of the predicate ("not in London"). Require
    # it to cover the first difference, even with a qualifier after the old value.
    pairs = zip(held, stated, strict=False)
    prefix = next((i for i, (a, b) in enumerate(pairs) if a != b), min(len(held), len(stated)))
    if prefix == 0 and denied:
        return _named_kind_change(member.statement, current, prior, source)
    if prefix < 2 or prefix == min(len(held), len(stated)):
        return False
    if _identifiers(held[prefix]) and _identifiers(stated[prefix]):
        return False  # The number itself differs: `_number_change` has decided.
    if replaced:
        return any(held[start:start + len(replaced)] == replaced
                   for start in range(max(0, prefix - len(replaced) + 1), prefix + 1))
    # A cue can end before an incidental qualifier in the issued memory.
    return len(cue) == prefix + 1 and held[:len(cue)] == cue


def _revised(member: JudgeMemberV8, catalog: Mapping[str, CatalogEntryV8],
             latest: tuple[str, str]) -> str | None:
    """Choose a unique earlier version for this bearer, leaving proper names to rename."""
    quote = next(item for item in member.quotes if item.handle == latest[0])
    bound = {anchor.entity for anchor in member.anchors if anchor.entity is not None}
    candidates = [(handle, entry) for handle in member.targets
                  if (not member.revises or handle in member.revises)
                  and isinstance(entry := catalog[handle], JudgeMemoryEntryV8)
                  and entry.said_at < latest[1] and entry.kind == member.kind
                  and entry.about and bound.issuperset(entry.about)
                  and not (entry.naming and _gives_name(member, catalog, entry))
                  and _matches(member, entry, quote.text)]
    if len(candidates) != 1:
        return None
    handle, prior = candidates[0]
    # A state has no end date. Its time text can still distinguish one day
    # from the schedule. Check this after finding a unique replacement.
    when = member.time
    if (member.kind == "state" and when.granularity == "DAY" and when.valid_from
            and fold_time(when.text or "") in DAYS and recurring_schedule(prior.time.text)
            and not recurring_schedule(correction_parts(member.statement)[0])):
        return None
    return handle


def _gives_name(member: JudgeMemberV8, catalog: Mapping[str, CatalogEntryV8],
                entry: JudgeMemoryEntryV8) -> bool:
    """Whether a naming memory may give a proper name, or the member does.

    Its annotation can also only describe what it is about: "the fish in the user's pond" of
    "The fish in the user's pond are goldfish.", which "... are koi, not goldfish." repeats. The
    rename route takes no member without a proper name, so the old value would stay current.
    A member and an entity entry list proper names only. The catalog may not show every entity
    the memory is about: a name in its statement that the correction doesn't repeat counts too.
    """
    entities = [shown for handle in entry.about
                if isinstance(shown := catalog.get(handle), JudgeEntityEntryV8)
                and shown.binding != "self"]
    return (not entities or bool(member.naming) or any(shown.names for shown in entities)
            or not set(name_words(entry.statement)) <= set(name_words(member.statement)))


def _entity(anchor: JudgeAnchorV8) -> JudgeEntityVerdictV8:
    verdict = "confirm" if anchor.binding == "nominated" else "ambiguous"
    return JudgeEntityVerdictV8(slot=anchor.slot, verdict=verdict, choice=None)


def lean_verdict(
    member: JudgeMemberV8, catalog: Mapping[str, CatalogEntryV8],
    constraints: MemberConstraintsV1 = NO_CONSTRAINTS, *, repeat_vote: bool = False,
) -> JudgeV8:
    """Return the lean local verdict of one member (see the module docstring).

    Args:
        member: The member as its request lists it.
        catalog: The request's catalog; it holds every handle the member reaches.
        constraints: The values the member's own form excludes.
        repeat_vote: The owner checks repeats before committing the round.

    Returns:
        JudgeV8: A verdict that judge-v8 acceptance accepts for the member.
    """
    words = _tokens(member.statement)
    same_handles = {handle for handle in member.targets if _same(member, words, catalog[handle])}
    latest = _latest_quote(member, catalog) if member.correction_requested else None
    updated = _revised(member, catalog, latest) if latest else None
    if updated is not None:
        same_handles.discard(updated)
    relations = [JudgeRelationV8(
        target=handle, relation="same" if handle in same_handles else (
            "update" if handle == updated else "independent"),
    ) for handle in member.targets]
    tombstones = [_forgotten(member, words, handle, catalog[handle], repeat_vote)
                  for handle in member.tombstones]
    atomicity = "indivisible" if "atomic" in constraints.atomicity else "atomic"
    attribution = None
    if member.sensitivity_classes:
        attribution = "none" if "direct" in constraints.attribution else "direct"
    same = bool(same_handles)
    reason = LEAN_UPDATE_REASON if updated else LEAN_SAME_REASON if same else LEAN_REASON
    return JudgeV8(
        support="supported", group_support=["supported"] * len(member.support_groups),
        fidelity="complete", atomicity=atomicity, sensitive_attribution=attribution,
        entities=[_entity(anchor) for anchor in member.anchors
                  if anchor.binding in ("nominated", "open")],
        relations=relations, restates_history=[], tombstones=tombstones,
        # Without a change relation the field is asked exactly when it is allowed.
        external_only=False if member.external_only_allowed and not updated else None,
        change_span=latest[0] if updated and latest else None, reason=reason,
    )


def lean_reply(request: JudgeBatchRequestV8, *, repeat_vote: bool = False) -> JudgeBatchOutputV8:
    """Answer one judge-batch-v8 request with each member's lean verdict, in order."""
    constraints = request_constraints(request)
    return JudgeBatchOutputV8(items=[JudgeBatchReplyItemV8(
        member_id=item.member_id,
        result=lean_verdict(item.member, request.catalog,
                            constraints.get(item.member_id, NO_CONSTRAINTS),
                            repeat_vote=repeat_vote).model_dump(mode="json"),
    ) for item in request.items])


class LeanLocalJudge:
    """A ``StructuredInferenceProvider`` that answers lean judge requests locally.

    It accepts only requests of a lean judge binding (``LEAN_JUDGE_MODEL``) and
    makes no network call; the result has zero usage.
    """

    def __init__(self, *, repeat_vote: bool = False) -> None:
        self._repeat_vote = repeat_vote

    def infer(self, request: InferenceRequest) -> InferenceResult:
        """Return the lean reply to one physical judge-batch-v8 request.

        Raises:
            QuoteMemError: ``binding_mismatch`` for any other request.
        """
        if (request.purpose != "judge" or request.schema_id != JUDGE_BATCH_V8_SCHEMA_ID
                or request.requested_model != LEAN_JUDGE_MODEL):
            raise QuoteMemError("binding_mismatch",
                                "The lean judge answers only lean judge requests")
        parsed = JudgeBatchRequestV8.model_validate_json(request.messages[-1].content)
        return InferenceResult(
            resolved_model=LEAN_JUDGE_MODEL, schema_id=JUDGE_BATCH_V8_SCHEMA_ID,
            output=lean_reply(parsed, repeat_vote=self._repeat_vote),
            usage=ProviderUsage(input_tokens=0, output_tokens=0),
        )

