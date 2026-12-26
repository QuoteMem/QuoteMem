"""The subjects a reply's facts name: each the one its own quotes name, and none left out.

`ground_people` keeps a quoted personal name separate from unrelated catalogue suggestions,
then links each fact to those the reply names in it, and to those whom it names in small letters
and the question beside the extraction calls somebody (``ingestion/plain_names.py``). `left_out`
finds whom a fact still writes without a capital and does not list, and `with_left_out` links those
whom the same question then calls somebody. All of it happens before admission, and the recorded
reply holds the result.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from quotemem.core.descriptor_repair import exact_name_spans
from quotemem.core.extraction_output import (
    NEW_ENTITY_HANDLES,
    UNRESOLVED_HANDLES,
    ExtractOutputV12,
    FactV12,
    NamingV12,
    NewEntityV12,
    UnresolvedReferentV12,
)
from quotemem.core.forget_reword import kin_word
from quotemem.core.forgotten_names import NEUTRAL, USER_TIE_PREFIX, kind_of
from quotemem.core.name_forms import name_located
from quotemem.core.plain_names import MAX_PLAIN_NAMES, SOMEBODY, PlainAnswer
from quotemem.core.privacy_rule import find as private_values
from quotemem.core.statement import (
    MAX_ANCHORS,
    is_name,
    own_token,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.core.subject_order import OWNER, name_places, owners
from quotemem.core.written_names import TITLES, checked_name, fold, name_words, written_name
from quotemem.ingestion.alias_naming import addressed_aliases, has_qualification
from quotemem.ingestion.context import ExtractionContext
from quotemem.ingestion.extraction_admission import is_question, not_a_subject
from quotemem.ingestion.first_person import first_person
from quotemem.ingestion.name_index import spelling_variant
from quotemem.ingestion.nomination import letter_scripts
from quotemem.ingestion.plain_names import (
    beside,
    is_initials,
    names_somebody,
    plain_names,
    sentence_at,
    written_words,
)

_BY: Final = re.compile(r"(?<![a-z])by $", re.IGNORECASE)
"""Right before whoever made something, or did it."""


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


def ground_people(
    reply: ExtractOutputV12, context: ExtractionContext,
    answers: Mapping[str, PlainAnswer] | None = None,
) -> ExtractOutputV12:
    """Check whom each fact names against its own supporting words, and link all of them.

    Args:
        reply: The decoded proposals, before admission or embedding.
        context: The sources, explicit bindings and readable catalogue at extraction.
        answers: What the names written in small letters name, by name.

    Returns:
        Proposals with conflicting references corrected or refused in place, and with every
        subject that a fact names among its anchors. The recorded result includes any new
        declarations, so replay needs no lookup or extra call.
    """
    grounded = _grounded(reply, context)
    answers = answers or {}
    somebody = frozenset(name for name, answer in answers.items() if answer in SOMEBODY)
    return _linked(_introduced(grounded, context, answers, somebody), context, somebody)


def _may_spell(name: str, others: Iterable[str]) -> bool:
    """Whether a name may be another spelling of one of ``others``, which the name check has to
    say. Initials a letter apart ("zc" and "zl") are two people's."""
    others = [other for other in others if not (is_initials(name) and is_initials(other))]
    return checked_name(name, others) or spelling_variant(name, others)


def _is_name_alone(mention: str, statement: str) -> bool:
    """Whether an unresolved mention is a name and nothing else: Latin words that can only be
    names (`written_name`, and `plain_names` for small letters), or words of a script the rest
    of the statement does not use, which it copies as the user wrote them. No pronoun or
    description is one ("him", "my friend")."""
    scripts = letter_scripts(mention)
    if scripts:
        return not scripts & letter_scripts(statement.replace(mention, " "))
    if mention == mention.lower():
        return mention in plain_names(mention) and any(
            names_somebody(statement[:start]) for start, _ in name_places([mention], statement))
    words = mention.split()
    return written_name(mention) is not None and (
        len(words) == 1 or all(name_words(word) == (word,) for word in words))


def _label(speaker: str) -> str:
    """The public name before a chat import mark. Keep the mark in the identity key."""
    return speaker.partition(" (")[0] if speaker.endswith(")") else speaker


def _primary(
    fact: FactV12, context: ExtractionContext, referents: Sequence[UnresolvedReferentV12],
) -> tuple[str, str] | None:
    """Identify a missing subject by a speaker label or a relationship quoted verbatim."""
    mention = None
    if fact.anchors:
        handle = fact.anchors[0]
        refs = [r for r in referents if r.handle == handle]
        if handle in UNRESOLVED_HANDLES:
            if len(refs) != 1 or refs[0].candidates or refs[0].reason != "insufficient_context":
                return None
            mention = refs[0].mention.strip()
        elif handle not in NEW_ENTITY_HANDLES or refs:
            return None
    if (fact.naming or fact.revises or fact.corrects_text or len(fact.support_groups) != 1
            or len(fact.support_groups[0].quotes) != 1):
        return None
    quote = fact.support_groups[0].quotes[0]
    source = context.source(quote.source_id)
    if (not source or not source.fresh or source.role != "user" or not quote.quote
            or source.attribution.participant_key or source.text.count(quote.quote) != 1
            or not any(quote.quote in text for text in source.readable_texts())):
        return None
    speaker = source.attribution.speaker
    if speaker and speaker == source.attribution.metadata_speaker:
        name = _label(speaker)
        sentence = sentence_at(source.text, source.text.index(quote.quote))
        # A display name alone cannot join speakers across separate turns.
        if any(s is not source and s.fresh and s.attribution.metadata_speaker == speaker
               for s in context.sources):
            return None
        if (mention not in (None, name, speaker) or not is_name(name)
                or not fact.statement.startswith(name) or OWNER.match(fact.statement, len(name))
                or len(exact_name_spans(name, fact.statement)) != 1
                or quote.quote not in sentence or token_contained(name, sentence)
                or is_question(sentence)
                or not any(first_person(word) for word in token_seq(sentence))):
            return None
        return speaker, name
    if not source.attribution.authenticated_self or fact.anchors[1:] != ["user"]:
        return None
    # The possessive and its owner change together. The rest must be the user's words.
    words = token_seq(quote.quote)
    if (len(words) < 3 or words[0] != "my" or not kin_word(words[1], singular=True)
            or kind_of(words[1]).animal or not quote.quote.lower().startswith(f"my {words[1]} ")
            or not quote.quote.split()[2].islower()
            or mention is not None and token_seq(mention) != words[:2]
            or token_seq(fact.statement) != token_seq(USER_TIE_PREFIX) + words[1:]):
        return None
    tie = " ".join(words[:2])
    if sum(len(exact_name_spans(tie, text.lower())) for s in context.sources if s.fresh
           for text in s.readable_texts()) != 1:
        return None
    return quote.source_id, USER_TIE_PREFIX + words[1]


def _introduced(
    reply: ExtractOutputV12, context: ExtractionContext, answers: Mapping[str, PlainAnswer],
    somebody: frozenset[str],
) -> ExtractOutputV12:
    """Declare whoever a fact names and the reply left without an entity, when it is new.

    "An introduced entity no entry fits is new however sparse", yet the extraction sometimes
    writes one it knows by name alone as an unresolved referent without a candidate, which
    admission keeps only as a primary anchor, or writes the name and lists nobody. The first is
    an entity of its own when a fact lists it beside its primary, or writes it and lists it
    nowhere, and its mention is a name (`_is_name_alone`); the second, when the name's answer
    calls it a person and a fact tells of its bearer (`_tells_of`), who is then called as the
    statement spells the name. The answer "animal" or
    "group" alone introduces nobody: it is also given for plain words ("hens", "groupmates").
    A name that somebody listed or declared bears, in part or nearly, introduces nobody, nor
    does one whose answer is ``nobody``. A primary alone needs its own source to identify it
    (`_primary`). A possible match to somebody known stays open.
    Without an answer a referent is a person, as a forget reads whoever bears a name and has no
    kind: what a person did with others stays theirs when the person is forgotten, and a
    thing's memories go with it.
    """
    leads = {fact.anchors[0] for fact in reply.facts if fact.anchors}
    names = _names(context)
    known = [name for entry in names.values() for name in entry]
    known += [name for item in reply.new_entities for name in (item.name, item.called) if name]
    unresolved = {referent.handle for referent in reply.unresolved_referents}
    known += [naming.name for fact in reply.facts for naming in fact.naming
              if naming.entity not in unresolved]
    described = [token_seq(item.descriptor) for item in reply.new_entities]
    free = [handle for handle in NEW_ENTITY_HANDLES
            if handle not in {item.handle for item in reply.new_entities}
            and not any(handle in fact.anchors for fact in reply.facts)]
    placed: dict[str, NewEntityV12] = {}
    speakers: dict[str, set[str]] = {}
    for source in context.sources:
        if speaker := source.attribution.metadata_speaker:
            speakers.setdefault(fold(_label(speaker)), set()).add(speaker)

    def new(name: str) -> bool:
        return bool(free) and is_name(name) and answers.get(name.lower()) != "nobody" and not any(
            token_contained(name, other) or token_contained(other, name) for other in known
        ) and not _may_spell(name, known)

    def declared(name: str) -> NewEntityV12:
        known.append(name)
        kind = answers.get(name.lower(), "")
        return NewEntityV12(handle=free.pop(0), type=kind if kind in SOMEBODY else "person",
                            name=name, descriptor=name, name_type="proper")

    for referent in reply.unresolved_referents:
        handle, name = referent.handle, referent.mention.strip()
        if len(speakers.get(fold(name), ())) > 1:
            # A listener's mention cannot pick one of two speakers of the same name.
            continue
        said = [fact for fact in reply.facts if (
            token_contained(name, fact.statement) if handle in fact.anchors[1:]
            else handle not in leads and _stands_alone(name, fact.statement, known, somebody))]
        if (not _may_be_known(referent, names, name.lower() in somebody)
                and any(_is_name_alone(name, fact.statement) for fact in said) and new(name)):
            placed[handle] = declared(name)
    unplaced = [referent.mention for referent in reply.unresolved_referents
                if referent.handle not in placed]
    told: list[NewEntityV12] = []
    # The longest name of somebody first: "anna maria" before "anna".
    for name in sorted(answers, key=len, reverse=True):
        # A referent the reply could not place may be the same one.
        if (answers[name] != "person" or not new(name)
                or any(token_contained(name, mention) for mention in unplaced)
                or any(words[-len(token_seq(name)):] == token_seq(name) for words in described)):
            continue
        spelt = next((fact.statement[start:end] for fact in reply.facts
                      if fact.anchors and _tells_of(name, fact, known, somebody)
                      for start, end in name_places([name], fact.statement)
                      if names_somebody(fact.statement[:start])), None)
        if spelt is not None:
            told.append(declared(spelt))
    # Outside the catalog a stored person could still be the speaker or relative.
    primaries: dict[tuple[str, str], NewEntityV12] = {}
    replacements: dict[int, str] = {}
    if (not reply.new_entities and not context.catalog.truncated
            and all(e.kind == "user" for e in context.catalog.entries)):
        for index, fact in enumerate(reply.facts):
            if fact.anchors and fact.anchors[0] in placed:
                continue
            key = _primary(fact, context, reply.unresolved_referents)
            if key is None or key[1] in known:
                continue
            if not primaries and context.has_entities():
                break
            if key not in primaries:
                if not free:
                    continue
                primaries[key] = NewEntityV12(handle=free.pop(0), type="person",
                                             name=None, descriptor=key[1])
            replacements[index] = primaries[key].handle
    if not placed and not told and not primaries:
        return reply
    facts: list[FactV12] = []
    for index, fact in enumerate(reply.facts):
        anchors = [placed[h].handle if h in placed else h for h in fact.anchors]
        if index in replacements:
            anchors[:1] = [replacements[index]]
        facts.append(fact.model_copy(update={"anchors": anchors}))
    return _checked(reply, {"facts": facts, "new_entities": [
        *reply.new_entities, *placed.values(), *told, *primaries.values()]})


def _names(context: ExtractionContext) -> dict[str, list[str]]:
    """The names of everybody listed, by handle."""
    return {entry.handle: [*(row.name for row in entry.names), *entry.speaker_names]
            for entry in context.catalog.entries}


def _may_be_known(
    referent: UnresolvedReferentV12, names: Mapping[str, Sequence[str]], answered: bool,
) -> bool:
    """Whether the extraction left a name unresolved because it may be somebody it knows: it
    lists whom, or finds the name ambiguous. When the name's answer calls it somebody
    (``answered``), only a listed candidate counts, and none known by other initials alone."""
    if not answered:
        return bool(referent.candidates) or referent.reason != "insufficient_context"
    return any(not (is_initials(referent.mention.strip()) and names.get(handle)
                    and all(is_initials(name) for name in names[handle]))
               for handle in referent.candidates)


def _quotes(fact: FactV12) -> list[str]:
    return [quote.quote for group in fact.support_groups for quote in group.quotes]


def _is_whole(text: str, start: int, end: int, others: Iterable[str]) -> bool:
    """Whether a name stands in a text as a word of its own (`written_words`), or as one of a
    list of names ("qmz/wqz"; ``others`` are the names it may stand with). Chinese, Japanese,
    Korean and Thai writing shows no end of a word, so there each place counts, unless most
    letters of the text are of another writing: then all of "张三丰" is one word."""
    tokens = token_spans(text[start:end], original=True)
    first, last = own_token(tokens[0][0]), own_token(tokens[-1][0])
    if first and text[start - 1:start].isalnum() or last and text[end:end + 1].isalnum():
        letters = [own_token(one) for one in text if one.isalpha()]
        if 2 * sum(letters) < len(letters):
            return False
    if first and last:
        return True
    words = written_words(text)
    names = {token for name in others for token in token_seq(name)}
    words += [part for low, high in words for parts in [beside(text, low, high)]
              if all(token_seq(text[a:b]) and names.issuperset(token_seq(text[a:b]))
                     for a, b in parts) for part in parts]
    low, high = start + tokens[0][1], start + tokens[-1][2]
    return ((first or any(at in (start, low) for at, _ in words))
            and (last or any(at in (end, high) for _, at in words)))


def _stands_alone(
    name: str, text: str, longer: Sequence[str], somebody: frozenset[str],
) -> bool:
    """Whether a text writes a name for its bearer: somewhere it is a word of its own
    (`_is_whole`), neither an owner's ("Robin's parents"), nor part of a password, an address or
    a longer name or description, one of ``longer`` or one its neighbouring words make ("Anna" of
    "Anna Karenina"). A name after "of" or "by" says as a rule only whose or by whom something
    is ("a friend of Robin", "a novel by Marcus"). Of one in small letters whose answer calls it
    somebody (``somebody``) the answer has told that, and the place has to be one of a name
    (`names_somebody`), not "a zc" or "the zc store"."""
    answered = name.lower() in somebody
    places = name_places([name], text) if answered else exact_name_spans(name, text)
    if not places:
        return False
    others = [span for one in longer if one != name for span in exact_name_spans(one, text)]
    owned = owners(text, [*places, *others])
    covers = [*others, *((value.start, value.end) for value in private_values(text))]
    latin = not any(map(own_token, token_seq(name)))
    for start, end in places:
        before = re.search(r"([^\W\d_]+) $", text[:start])
        after = re.match(r" ([^\W\d_]+)", text[end:])
        near = [found[1] for found in (before, after) if found and fold(found[1]) not in TITLES]
        if (OWNER.match(text, end) is None
                and (names_somebody(text[:start]) if answered else
                     (start, end) not in owned and _BY.search(text[:start]) is None)
                and not any(low <= start and end <= high for low, high in covers)
                and not (latin and any(name_words(word) for word in near))
                and _is_whole(text, start, end, (name, *longer, *somebody))):
            return True
    return False


def _tells_of(
    name: str, fact: FactV12, longer: Sequence[str], somebody: frozenset[str],
) -> bool:
    """Whether a fact's statement and quotes write a name, and the statement writes it for its
    bearer. When the name's answer calls it somebody (``somebody``), the user's own words can do
    so instead: a statement may put "我加了 zc 微信" as "added zc's WeChat"."""
    quotes, statement = _quotes(fact), fact.statement
    if not name_located(name, quotes):
        return False
    return _stands_alone(name, statement, longer, somebody) or (
        name.lower() in somebody
        and any(names_somebody(statement[:start])
                and _is_whole(statement, start, end, (name, *longer, *somebody))
                for start, end in name_places([name], statement))
        and any(_stands_alone(name, quote, longer, somebody) for quote in quotes))


def _mentions(
    name: str, fact: FactV12, sources: Mapping[str, Sequence[str]],
) -> set[tuple[str, int, int]]:
    """Where in the messages a fact's quotes write a name."""
    return {(quote.source_id, at, found.start() + low)
            for group in fact.support_groups for quote in group.quotes if quote.quote
            for low, _ in name_places([name], quote.quote)
            for at, text in enumerate(sources.get(quote.source_id, ()))
            for found in re.finditer(f"(?={re.escape(quote.quote)})", text)}


@dataclass(frozen=True, slots=True)
class _Subject:
    """Somebody listed or declared by one name that nobody else bears; ``new`` when declared."""

    handle: str
    name: str
    type: str
    new: bool


def _subjects(reply: ExtractOutputV12, context: ExtractionContext) -> list[_Subject]:
    """Everybody but the user whom a name of theirs tells from all others."""
    names = _names(context)
    found = [_Subject(entry.handle, name, entry.entity_type, new=False)
             for entry in context.catalog.entries for name in names[entry.handle]]
    found += [_Subject(item.handle, item.name, item.type, new=True)
              for item in reply.new_entities if item.name and not not_a_subject(item.type)]
    bearers: dict[str, set[str]] = {}
    for one in found:
        bearers.setdefault(fold(one.name), set()).add(one.handle)
    return [one for one in dict.fromkeys(found) if one.handle != "user"
            and not not_a_subject(one.type) and len(bearers[fold(one.name)]) == 1]


@dataclass(frozen=True, slots=True)
class _Unlisted:
    """A fact, by its position, that does not list a subject whose name it may write, the
    names that one could be a part of, and whether the reply itself tells that it names them."""

    fact: int
    subject: _Subject
    longer: Sequence[str]
    told: bool


def _unlisted(
    reply: ExtractOutputV12, context: ExtractionContext, somebody: frozenset[str],
) -> Iterator[_Unlisted]:
    """Each fact with each subject it does not list and may name, in the order of its statement.

    The reply tells that a fact names a subject when it declares one that no fact lists, when the
    name's answer calls it somebody, or when the fact quotes the very mention that a listing fact
    quotes. Otherwise it has said which facts are about them, and the same word elsewhere may be a
    city, a month or a brand ("My aunt Florence is a nurse. I flew to Florence.").
    """
    subjects = _subjects(reply, context)
    if not subjects:
        return
    names = _names(context)
    listed = [name for entry in names.values() for name in entry]
    declared = {item.handle: item for item in reply.new_entities}
    sources = {source.source_id: source.readable_texts() for source in context.sources}
    # A quote that writes the name twice does not say which of the two it lists.
    told = {one: [places for fact in reply.facts if one.handle in fact.anchors
                  if len(places := _mentions(one.name, fact, sources)) < 2] for one in subjects}
    unknown = {one.handle for one in subjects if one.new and not any(
        one.handle in fact.anchors for fact in reply.facts)}

    def meant(one: _Subject, fact: FactV12) -> bool:
        if one.handle in unknown or one.name.lower() in somebody:
            return True
        places = _mentions(one.name, fact, sources)
        return bool(places) and places <= set[tuple[str, int, int]]().union(*told[one])

    def apart(one: _Subject, fact: FactV12) -> bool:
        """Whether nobody the fact lists may be the same one under another spelling. A stored
        one is somebody else than a listed one whose name the fact writes too."""
        return not _may_spell(one.name, [
            name for handle in fact.anchors for name in names.get(handle, ())
            if one.new or not name_places([name], fact.statement)])

    for at, fact in enumerate(reply.facts):
        listing = [declared[handle] for handle in fact.anchors if handle in declared]
        written = sorted(((places[0], one) for one in subjects
                          if (places := name_places([one.name], fact.statement))),
                         key=lambda found: found[0])
        for _, one in written:
            if (not fact.anchors or one.handle in fact.anchors
                    # Another declaration of one kind that writes the name may be the same one.
                    or any(fold(other.type) == fold(one.type) and any(
                        token_contained(one.name, text) for text in (
                            other.name, other.called, other.descriptor) if text)
                        for other in listing)
                    or not apart(one, fact)):
                continue
            yield _Unlisted(at, one, [*listed, *(
                text for other in reply.new_entities if other.handle != one.handle
                for text in (other.name, other.descriptor) if text)], meant(one, fact))


def _with_anchors(
    reply: ExtractOutputV12, added: Iterable[tuple[int, str]],
) -> ExtractOutputV12:
    """The reply with subjects added to facts, each by the fact's position. They go last, so the
    primary subject stays."""
    more: dict[int, list[str]] = {}
    for at, handle in dict.fromkeys(added):
        more.setdefault(at, []).append(handle)
    if not more:
        return reply
    return _checked(reply, {"facts": [
        fact.model_copy(update={"anchors": [*fact.anchors, *more[at]][
            :max(MAX_ANCHORS, len(fact.anchors))]}) if at in more else fact
        for at, fact in enumerate(reply.facts)]})


def _linked(
    reply: ExtractOutputV12, context: ExtractionContext, somebody: frozenset[str],
) -> ExtractOutputV12:
    """Add to each fact's anchors whomever the reply itself tells that it names (`_unlisted`),
    where the fact tells of them (`_tells_of`)."""
    return _with_anchors(reply, (
        (found.fact, found.subject.handle) for found in _unlisted(reply, context, somebody)
        if found.told and _tells_of(
            found.subject.name, reply.facts[found.fact], found.longer, somebody)))


@dataclass(frozen=True, slots=True)
class LeftOut:
    """A subject whose name a fact writes and whom it does not list.

    Attributes:
        fact: The fact's position in the reply.
        handle: The subject's handle.
        type: The subject's stored or declared type.
        name: The name as the user's message writes it.
        sentences: The sentences of the user that the fact quotes and that write it.
    """

    fact: int
    handle: str
    type: str
    name: str
    sentences: tuple[str, ...]


def _is_kind(answer: str, stored: str) -> bool:
    """Whether what an answer calls a name fits the type of the one known by it: a dog called
    like a friend is not the friend."""
    kind = kind_of(NEUTRAL, stored)
    return answer in SOMEBODY and (
        answer in token_seq(stored) or kind.person and answer == "person"
        or kind.animal and answer == "animal")


def left_out(
    reply: ExtractOutputV12, context: ExtractionContext, answered: Collection[str] = (),
) -> tuple[LeftOut, ...]:
    """Find the persons, animals and groups whom the facts of a grounded reply write and do not
    list.

    A fact that writes the name of somebody known need not be about them: the word can be a city
    or say whose something is, and the extraction knew them and left them out. So a name that
    stands where a name can stand, in the statement and in what the fact quotes of the user's new
    messages, is only found here, and the question about names decides. A name that the user writes
    with a capital finds nobody: by the capital the extraction itself tells the friend Emma, whom
    it lists, from the film "Emma", which the question calls a person too. Small letters and the
    writings without capitals hide a name from it. A name that somebody else bears too, in full or
    as a part, finds nobody, and neither does one the reply left unresolved for other candidates:
    the answer would not say who of them is meant.

    Args:
        reply: The reply of `ground_people`.
        context: The context it was extracted from.
        answered: The names already asked about, as written.

    Returns:
        One entry for each fact and subject, in the order of the facts, with as many names as one
        extraction still may ask about.
    """
    said = {source.source_id: source.readable_texts() for source in context.sources
            if source.fresh and source.attribution.authenticated_self}
    open_names = {referent.handle: referent for referent in reply.unresolved_referents}
    borne = [(handle, name) for handle, names in _names(context).items() for name in names]
    borne += [(item.handle, item.name) for item in reply.new_entities if item.name]
    borne += [(naming.entity, naming.name) for fact in reply.facts for naming in fact.naming]
    found: list[LeftOut] = []
    asked = set(answered)
    for one in _unlisted(reply, context, frozenset()):
        fact, name, handle = reply.facts[one.fact], one.subject.name, one.subject.handle
        lead = open_names.get(fact.anchors[0])
        if (not any(_is_kind(answer, one.subject.type) for answer in SOMEBODY)
                or lead is not None and token_contained(name, lead.mention)
                or any(token_contained(name, referent.mention) and
                       not {handle}.issuperset(referent.candidates)
                       for referent in open_names.values())
                or any(token_contained(name, other) for bearer, other in borne
                       if bearer != handle)
                or not _tells_of(name, fact, one.longer, frozenset({name.lower()}))):
            continue
        shown = [(said[source][at][start:start + len(name)], sentence_at(said[source][at], start))
                 for source, at, start in sorted(_mentions(name, fact, said))]
        # The name as they are known, or in small letters where that is no common word ("will").
        shown = [(word, sentence) for word, sentence in shown
                 if word in sentence and word == word.lower()
                 and (word == name or word in plain_names(sentence))]
        if shown and shown[0][0] not in answered and (
                shown[0][0] in asked or len(asked) < MAX_PLAIN_NAMES):
            asked.add(shown[0][0])
            found.append(LeftOut(one.fact, handle, one.subject.type, shown[0][0], tuple(
                dict.fromkeys(sentence for _, sentence in shown))))
    return tuple(found)


def with_left_out(
    reply: ExtractOutputV12, found: Iterable[LeftOut], answers: Mapping[str, PlainAnswer],
) -> ExtractOutputV12:
    """Link each fact to those `left_out` found in it whom the name's answer calls what they
    are."""
    return _with_anchors(reply, ((one.fact, one.handle) for one in found
                                 if _is_kind(answers.get(one.name, ""), one.type)))


def _checked(reply: ExtractOutputV12, update: dict[str, object]) -> ExtractOutputV12:
    """The reply with an update applied, or as it was when the update exceeds its bounds."""
    try:
        return ExtractOutputV12.model_validate({**reply.model_dump(), **update})
    except ValidationError:
        return reply


def _grounded(reply: ExtractOutputV12, context: ExtractionContext) -> ExtractOutputV12:
    """Check a single person reference against the fact's own supporting words: conflicting
    ones are corrected or refused in place."""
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
        if len(anchors) > 1 and not bare.intersection(anchors):
            return fact
        support = [q for g in fact.support_groups for q in g.quotes]
        if not support or any(not q.quote or not any(
                q.quote in text for text in fresh.get(q.source_id, ())) for q in support):
            return fact
        if any(b.source_id == q.source_id and b.text in q.quote
               for q in support for b in context.bindings):
            return fact
        quotes = [q.quote for q in support]
        if len(anchors) > 1:
            # One mention can be listed twice, once by the catalogue and once by name.
            # A short quote can hide a second bearer, so count in the full messages.
            repeated: dict[str, str] = {}
            for local in bare.intersection(anchors):
                name, = people[local]
                known = resolve(name, quotes)
                if (known in stored and known in anchors and name in people[known]
                        and len(name_places([name], fact.statement)) == 1
                        and len(_mentions(name, fact, fresh)) == 1
                        and sum(len(name_places([name], text)) for texts in fresh.values()
                                for text in texts) == 1
                        and all(n.name == name and n.name_kind == "name"
                                for n in fact.naming if n.entity == local)):
                    repeated[local] = known
            if not repeated:
                return fact
            return fact.model_copy(update={
                "anchors": list(dict.fromkeys(repeated.get(h, h) for h in fact.anchors)),
                "naming": [n for n in fact.naming if n.entity not in repeated],
            })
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
