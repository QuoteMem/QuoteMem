"""Keep a quoted personal name separate from unrelated catalogue suggestions."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ValidationError

from quotemem.core.descriptor_repair import exact_name_spans
from quotemem.core.extraction_output import (
    NEW_ENTITY_HANDLES,
    ExtractOutputV12,
    FactV12,
    NamingV12,
    NewEntityV12,
)
from quotemem.core.statement import is_name, own_token, token_contained, token_seq, token_spans
from quotemem.core.written_names import checked_name
from quotemem.ingestion.alias_naming import addressed_aliases, has_qualification
from quotemem.ingestion.context import ExtractionContext
from quotemem.ingestion.extraction_admission import is_question
from quotemem.ingestion.name_index import spelling_variant


def _embedded(text: str) -> set[str]:
    """A single word next to unspaced text can be a name, even in lower case."""
    tokens = token_spans(text, original=True)
    found: set[str] = set()
    for index, (word, start, end) in enumerate(tokens):
        if own_token(word) or len(word) < 2 or not word[0].isalpha():
            continue
        # Either edge of a multiword spelling can touch an unspaced script.
        # That edge alone cannot identify a different person.
        neighbours: list[str] = []
        if index and not text[tokens[index - 1][2]:start].strip():
            neighbours.append(tokens[index - 1][0])
        if index + 1 < len(tokens) and not text[end:tokens[index + 1][1]].strip():
            neighbours.append(tokens[index + 1][0])
        if not any(own_token(n) for n in neighbours):
            continue
        if any(n[0].isalpha() and not own_token(n) for n in neighbours):
            continue
        if is_name(text[start:end]):
            found.add(text[start:end])
    return found


def _aligned(statement: str, old: str, quotes: Sequence[str]) -> set[str]:
    """Find a replacement between matching neighbours, counting sentence edges.

    An isolated capital letter or sentence-initial capital is insufficient. In spaced
    text require the same immediately adjacent words and a distinctive written form.
    """
    spans = exact_name_spans(old, statement)
    if len(spans) != 1:
        return set()
    start, end = spans[0]
    before = token_seq(statement[:start])[-1:]
    after = token_seq(statement[end:])[:1]
    found: set[str] = set()
    for text in quotes:
        tokens = token_spans(text, original=True)
        for i, (_, a, b) in enumerate(tokens):
            word = text[a:b]
            if (len(word) < 2 or not word[0].isalpha() or not is_name(word)
                    or not (i and word.istitle() or any(c.isdigit() for c in word))):
                continue
            if ([t[0] for t in tokens[max(0, i - 1):i]] == before
                    and [t[0] for t in tokens[i + 1:i + 2]] == after):
                found.add(word)
    return found


def _mentioned(names: Sequence[str], quotes: Sequence[str]) -> set[str]:
    # A literal name can end outside the last word token (for example a
    # punctuated suffix). Reserve offset matching for actual substitutions.
    return {name for name in names if any(name in text and token_contained(name, text)
                                          for text in quotes)}


def ground_people(reply: ExtractOutputV12, context: ExtractionContext) -> ExtractOutputV12:
    """Check a single person reference against the fact's own supporting words.

    Args:
        reply: The decoded proposals, before admission or embedding.
        context: The sources, explicit bindings and readable catalogue at extraction.

    Returns:
        Proposals with conflicting references corrected or refused in place. The recorded
        result includes any new declarations, so replay needs no lookup or extra call.
    """
    fresh = {s.source_id: s.readable_texts() for s in context.sources
             if s.fresh and s.attribution.authenticated_self}
    people = {e.handle: [n.name for n in e.names if n.name_kind in ("name", "alias")]
              for e in context.catalog.entries
              if e.kind == "entity" and e.entity_type.casefold() == "person"}
    stored = set(people)
    others = {n.name for e in context.catalog.entries if e.handle not in stored for n in e.names}
    declarations = list(reply.new_entities)
    # A name alone can repeat a catalogue entry. A declaration with its own
    # description or relationship can instead introduce a namesake. Preserve
    # that handle for all its facts and let admission and review decide.
    bare: set[str] = set()
    for item in declarations:
        if item.name and item.type.casefold() == "person":
            people[item.handle] = [item.name]
            if (item.descriptor == item.name and item.called in (None, item.name)
                    and not item.distinct_from and not item.owner):
                bare.add(item.handle)
        elif item.name:
            others.add(item.name)
    if not fresh or not people:
        return reply
    # Do not redirect just the naming fact and leave a pronoun on a second ID.
    for fact in reply.facts:
        for anchor in bare.intersection(fact.anchors):
            if not _mentioned(people[anchor], [q.quote for group in fact.support_groups
                                               for q in group.quotes]):
                bare.remove(anchor)
    reserved = {item.handle for item in declarations} | {h for f in reply.facts for h in f.anchors}
    names = tuple(sorted({n for values in people.values() for n in values}))
    # A proposed descriptor cannot import another catalogue person's name.
    for index, item in enumerate(declarations):
        if item.handle not in people or not item.name:
            continue
        if any(n != item.name and n in (item.called, item.descriptor)
               for h in stored for n in people[h]):
            declarations[index] = item.model_copy(update={"descriptor": item.name, "called": None})

    def resolve(name: str, quotes: Sequence[str]) -> str | None:
        known = [h for h in people if h in stored and name in people[h]]
        if not known:
            # A full, affirmative alias clause can introduce a new spelling in this turn.
            pairs = addressed_aliases(quotes, {n: n for n in (*names, name)})
            related = {n for pair in pairs if name in pair for n in pair}
            known = [h for h in stored if related.intersection(people[h])]
        local = [e for e in declarations if e.name == name and e.type.casefold() == "person"]
        if len(known) > 1 or len(local) > 1:
            return None
        if known and local and local[0].handle not in bare:
            return None
        if known:
            return known[0]
        if local:
            return local[0].handle
        handle = next((h for h in NEW_ENTITY_HANDLES if h not in reserved), None)
        if handle is None or len(declarations) >= len(NEW_ENTITY_HANDLES):
            return None
        reserved.add(handle)
        declarations.append(NewEntityV12(handle=handle, type="person", name=name,
                                         descriptor=name, name_type="proper"))
        return handle

    def repair(fact: FactV12) -> FactV12:
        anchors = [h for h in fact.anchors if h in people]
        if len(anchors) > 1:
            return fact
        support = [q for g in fact.support_groups for q in g.quotes]
        if not support or any(not q.quote or not any(
                q.quote in text for text in fresh.get(q.source_id, ())) for q in support):
            return fact
        if any(b.source_id == q.source_id and b.text in q.quote
               for q in support for b in context.bindings):
            return fact
        quotes = [q.quote for q in support]
        refused = fact.model_copy(update={"support_groups": []})
        written = _mentioned(names, quotes)
        stated = _mentioned(names, [fact.statement])
        handle = anchors[0] if anchors else None
        current = people[handle] if handle else []
        sources = [t for source_id in dict.fromkeys(q.source_id for q in support)
                   for t in fresh[source_id]]
        # A proposed alias is not proof of identity. Keep certified naming and rename
        # decisions with the existing name-check path.
        for label in fact.naming:
            if (label.entity == handle and handle in stored and current
                    and label.name_kind != "former" and label.name not in current
                    and _mentioned([label.name], quotes)):
                pair = {n: n for n in [*current, label.name]}
                if (checked_name(label.name, current) or spelling_variant(label.name, current)
                        or addressed_aliases(sources, pair)):
                    return fact
                # A naming assertion can be split into a rename and a nickname.
                # Keep the original checks when both sides occur in the source
                # and the statement names the old person or the linked new one.
                related = set(current)
                for sibling in reply.facts:
                    if any(n.entity == handle and n.name_kind == "former" and n.name in current
                           for n in sibling.naming):
                        related.update(n.name for n in sibling.naming if n.entity == handle
                                       and n.name_kind == "name")
                linked = _mentioned(sorted(related), [fact.statement]) & _mentioned(
                    sorted(related), sources)
                if label.name_kind == "alias":
                    # Two names in the same sentence do not assert an alias. Leave
                    # a written short form or a linked rename to the usual checks.
                    if any(is_question(t) or has_qualification(t) for t in sources):
                        return refused
                    linked = {n for n in linked if n not in current
                              or n.casefold().startswith(label.name.casefold())}
                if linked and _mentioned(current, sources) and token_contained(
                        label.name, fact.statement):
                    return fact
                return refused
        wrong = stated - written
        # Public text can still contain a local handle at this point. Admission
        # will render it as the stored name unless the quote uses that literal code.
        if (handle and current and exact_name_spans(handle, fact.statement)
                and not any(exact_name_spans(handle, t) for t in quotes)
                and not written.intersection(current)):
            wrong.add(handle)
        if written.intersection(current):
            if len(written) != 1:
                return fact
            spelling, = written
            # A shared spelling cannot select a bearer. Keep the supported
            # proposal intact so admission can separate a fresh introduction
            # and all its predicates, even if extraction suggested a stored ID.
            reuse = handle in bare and sum(spelling in people[h] for h in stored) == 1
            if not reuse and (not wrong or wrong.intersection(current)):
                stale = _mentioned(names, fact.keywords) - stated - written
                if stale and not set(current).intersection(stale):
                    return fact.model_copy(update={"keywords": [
                        k for k in fact.keywords if not any(token_contained(n, k) for n in stale)
                    ]})
                return fact
        # A missing name alone can be a speaker or pronoun. Require independent
        # evidence of a competing spelling in the same quote.
        if not current and not wrong:
            # A name mentioned in a user's fact need not be another subject.
            # Only repair a missing slot if a conflicting keyword points to
            # someone else. Preserve unrelated roles, keywords and revisions.
            mentioned = written.intersection(stated)
            if not mentioned:
                return fact
            if any(sum(n in people[h] for h in stored) > 1 for n in mentioned):
                return refused
            if not (_mentioned(names, fact.keywords) - written):
                return fact
        embedded = {n for text in quotes for n in _embedded(text)}
        candidates = written | embedded
        if not candidates and len(wrong) == 1 and handle:
            candidates = _aligned(fact.statement, next(iter(wrong)), quotes)
        if len(candidates) != 1:
            return refused if wrong and candidates and not stated.intersection(written) else fact
        name, = candidates
        if name in others or not is_name(name):
            return fact
        if not wrong and not token_contained(name, fact.statement):
            return fact
        if len(wrong) > 1 or (wrong and token_contained(name, fact.statement)):
            return fact
        if name not in current and (
            checked_name(name, current) or spelling_variant(name, current)
        ):
            return fact
        if wrong:
            old, = wrong
            # A listener can be the only named person in the speaker's quote. Catalogue
            # membership alone does not establish the role occupied by the missing name.
            if (name in written and name not in current and name not in embedded
                    and name not in _aligned(fact.statement, old, quotes)):
                return fact
            if current and old != handle and old not in current and name not in current:
                return refused
            spans = exact_name_spans(old, fact.statement)
            if len(spans) != 1:
                return refused
            low, high = spans[0]
            statement = fact.statement[:low] + name + fact.statement[high:]
        elif name not in fact.statement:
            # Preserve the source casing when the statement folded the handle.
            spans = [(a, b) for token, a, b in token_spans(fact.statement, original=True)
                     if token == name.casefold()]
            if len(spans) != 1:
                return refused
            low, high = spans[0]
            statement = fact.statement[:low] + name + fact.statement[high:]
        else:
            statement = fact.statement
        target = resolve(name, sources)
        if target is None:
            return refused
        if target == handle and not wrong and statement == fact.statement:
            return fact
        updated = [target if h == handle else h for h in fact.anchors]
        if handle is None:
            updated.append(target)
        labels = [n for n in fact.naming if n.entity not in (handle, target)]
        if target not in stored:
            labels.append(NamingV12(entity=target, name=name, name_kind="name"))
        stale = (_mentioned(names, fact.keywords) - written) | wrong
        keywords = [k for k in fact.keywords if not any(token_contained(n, k) for n in stale)]
        if name not in keywords:
            keywords.insert(0, name)
        return fact.model_copy(update={
            "statement": statement, "anchors": updated, "naming": labels,
            "keywords": keywords, "revises": [], "corrects_text": None,
        })

    facts = [repair(f) for f in reply.facts]
    if facts == reply.facts and declarations == reply.new_entities:
        return reply
    try:
        return ExtractOutputV12.model_validate({**reply.model_dump(), "facts": facts,
                                                "new_entities": declarations})
    except ValidationError:
        # A repair can exhaust the byte budget. Never fall back to a conflicting binding.
        safe = [a if a == b else a.model_copy(update={"support_groups": []})
                for a, b in zip(reply.facts, facts, strict=True)]
        return reply.model_copy(update={"facts": safe})
