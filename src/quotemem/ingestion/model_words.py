"""The words of a model's reply as they are stored for an Add that arrived with privacy data off.

A model writes in its own words. It spells out an address that was spoken ("dana at mail dot
example dot org"), joins a number that was said in two pieces, and may repeat a value of an
older memory it was shown. `without_values` reads those words by the one rule
(``core.privacy_rule``) before anything is made of the reply, so its record, the proposal, the
review, the vector and the memory all hold the same sentence.

A value stays where a message that the fact quotes still shows it as the switch hides that
message: "wifi: Marigold-77" is no password to the rule, so the memory of it stays readable
like the message. The same number may stand there with fewer breaks. A word that only a label
makes a value is one where a message gives it (``core.model_values``): "the password is
rejected" tells none. Quotes are the messages' own words and stay as they are; only what a quote
says that its message does not is the model's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

from quotemem.core.extraction_bounds import OUTPUT_CANONICAL_CHARS
from quotemem.core.extraction_output import ExtractOutputV12, FactV12, NewEntityV12
from quotemem.core.extraction_records import ExtractionRefused
from quotemem.core.identity import canonical_json
from quotemem.core.model_values import Message, shows, standing, tells, values_in
from quotemem.core.privacy_rule import MARKER, Found, written
from quotemem.core.privacy_words import MARKS
from quotemem.core.statement import fit_statement, folded
from quotemem.ingestion.context import ExtractionContext

type _Stays = Callable[[str], bool]
"""Whether a value may stay in a text."""


def _plain(value: str) -> bool:
    """Whether ordinary text holds the value by chance: a word, or a short number."""
    return value.isalpha() or value.isdigit() and len(value) < 8


def _values(texts: Iterable[str], messages: Sequence[Message]) -> dict[str, Found]:
    """Each value stated in one of ``texts``, with one place where it stands."""
    return {text[one.start:one.end]: one for text in texts for one in values_in(text, messages)}


def _copies(text: str, value: str) -> Iterable[tuple[int, int]]:
    """Where ``value`` stands in ``text``. A plain one counts only as the whole text."""
    if _plain(value):
        return [(0, len(text))] if folded(text.strip()) == folded(value) else []
    return [match.span() for match in standing(value).finditer(text)]


def _marked(text: str, values: Mapping[str, Found], messages: Sequence[Message],
            shown: _Stays, told: _Stays) -> str:
    """``text`` with its mark in place of every value it states, but those that are ``shown``
    and not ``told`` as one, and of every copy of the ``values`` of the reply's other words, but
    those that are ``shown``."""
    found = [one for one in values_in(text, messages)
             if told(value := text[one.start:one.end]) or not shown(value)]
    found += [one._replace(start=start, end=end) for value, one in values.items()
              for start, end in _copies(text, value) if not shown(value)]
    apart: list[Found] = []
    for one in sorted(found, key=lambda one: (one.start, -one.end)):
        if apart and one.start < apart[-1].end:
            apart[-1] = apart[-1]._replace(end=max(apart[-1].end, one.end))
        else:
            apart.append(one)
    return written(text, apart, lambda one: MARKS[one.group])


def _as_shown(text: str, values: Mapping[str, Found], messages: Sequence[Message],
              own: Sequence[Message]) -> str:
    """``text`` without the values that ``own``, the messages it speaks of, hide."""
    return _marked(text, values, messages, lambda value: shows((one.shown for one in own), value),
                   lambda value: tells(own, value))


def _entity(entity: NewEntityV12, mark: Callable[[str], str]) -> NewEntityV12:
    """``entity`` without a name that holds a value: nobody is called by a mark. A description
    that is nothing but a value gives way to the entity's type."""
    def name(text: str | None) -> str | None:
        return text if text is None or mark(text) == text else None

    kind, descriptor = mark(entity.type), mark(entity.descriptor)
    if descriptor != entity.descriptor and MARKER.fullmatch(descriptor.strip()):
        descriptor = kind
    return entity.model_copy(update={
        "name": name(entity.name), "called": name(entity.called), "type": kind,
        "descriptor": descriptor})


def _quoted(fact: FactV12, said: Mapping[str, Message]) -> tuple[str, ...]:
    """The messages of the request that ``fact`` quotes."""
    return tuple(dict.fromkeys(quote.source_id for group in fact.support_groups
                               for quote in group.quotes if quote.source_id in said))


def _own_words(fact: FactV12, own: Sequence[Message]) -> Iterator[str]:
    """What the model says in ``fact``: its words, and each quote that no message says."""
    yield from (fact.statement, *fact.keywords, *(naming.name for naming in fact.naming),
                fact.corrects_text or "", fact.time.text or "")
    yield from (quote for quote in (
        *(one.quote for group in fact.support_groups for one in group.quotes),
        *(one.quote for one in fact.sensitivity)) if not any(quote in one.said for one in own))


def _fact(fact: FactV12, own: Sequence[Message], messages: Sequence[Message],
          values: Mapping[str, Found]) -> FactV12:
    """``fact`` without the values that ``own``, the messages it quotes, hide."""
    def mark(text: str) -> str:
        return _as_shown(text, values, messages, own)

    def quote(text: str) -> str:
        said = [one.said for one in own]
        return text if any(text in message for message in said) else _marked(
            text, values, messages, lambda value: shows(said, value), lambda _value: False)

    statement = mark(fact.statement)
    keywords = [mark(word) for word in fact.keywords]
    return fact.model_copy(update={
        "statement": statement if statement == fact.statement else fit_statement(statement),
        "keywords": keywords if keywords == fact.keywords else list(dict.fromkeys(keywords)),
        "naming": [naming for naming in fact.naming if mark(naming.name) == naming.name],
        "corrects_text": fact.corrects_text and mark(fact.corrects_text),
        "time": fact.time.model_copy(update={"text": fact.time.text and mark(fact.time.text)}),
        "support_groups": [group.model_copy(update={"quotes": [
            one.model_copy(update={"quote": quote(one.quote)}) for one in group.quotes]})
            for group in fact.support_groups],
        "sensitivity": [one.model_copy(update={"quote": quote(one.quote)})
                        for one in fact.sensitivity]})


def without_values(reply: ExtractOutputV12, context: ExtractionContext) -> ExtractOutputV12:
    """``reply`` with a mark in place of each value of privacy data that the model wrote.

    A fact keeps the values that a message it quotes shows with the switch off; a declared
    entity or referent those that any message of the request shows so. A name that holds a
    value is left out.

    Args:
        reply: The whole reply, supplement and rollup included, as the provider gave it.
        context: What the model was shown.

    Returns:
        ``reply`` itself when it writes no value.

    Raises:
        ExtractionRefused: ``output_bound`` when the marks make the reply longer than one may be.
    """
    said = {source.source_id: Message(source.text) for source in context.sources}
    sources = list(said.values())
    messages = [*sources, *(Message(memory.version.snapshot.statement, memory=True)
                            for memory in context.memories)]
    quoted = [[said[one] for one in _quoted(fact, said)] for fact in reply.facts]
    values = _values((
        *(text for entity in reply.new_entities for text in (
            entity.name or "", entity.called or "", entity.descriptor, entity.type)),
        *(referent.mention for referent in reply.unresolved_referents),
        *(text for fact, own in zip(reply.facts, quoted, strict=True)
          for text in _own_words(fact, own))), messages)
    if not values:
        return reply

    def mark(text: str) -> str:
        return _as_shown(text, values, messages, sources)

    changed = reply.model_copy(update={
        "facts": [_fact(fact, own, messages, values)
                  for fact, own in zip(reply.facts, quoted, strict=True)],
        "new_entities": [_entity(entity, mark) for entity in reply.new_entities],
        "unresolved_referents": [referent.model_copy(update={"mention": mark(referent.mention)})
                                 for referent in reply.unresolved_referents]})
    if len(canonical_json(changed)) > OUTPUT_CANONICAL_CHARS:
        raise ExtractionRefused("output_bound", "The marks make the reply longer than its bound")
    return reply if changed == reply else changed
