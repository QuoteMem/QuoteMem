"""Ask whom the names a message writes in small letters name (``core/plain_names.py``).

`plain_names` finds them: words of Latin letters without a capital that are no common word of
English, French, Spanish or German (``core/early_check.marked_terms``), do not say what somebody
is ("my landlord", "a gecko", "hamsters") and are no part of a path, an address or an
identifier (`written_words`). A name that is also a common word ("rose", "will") is therefore
not asked about. In any other language most words look like names, so there nearly every message
asks. The sign decides only whether anything is asked. `ask` sends one
question for all of an extraction unit's fresh messages of the user, at the same time as the
extraction, and none for a name somebody listed already bears: the extraction knows them by it.
Where it leaves them out of a fact all the same, `about` asks the same question of that name,
also in a writing that has no capitals (``person_names.left_out``). A question without an answer
leaves the Add as the extraction made it. An answer given is kept for the Add (`ask`), so a
unit whose extraction is sent again, after a failure or for its fresh call, pays for it once.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Final, cast

from quotemem.core.category_terms import category_terms
from quotemem.core.descriptor_repair import DETERMINED
from quotemem.core.early_check import marked_terms
from quotemem.core.judge_structure import is_person_noun
from quotemem.core.plain_names import (
    MAX_PLAIN_NAMES,
    PLAIN_NAMES_PROMPT,
    PLAIN_NAMES_SCHEMA_ID,
    SOMEBODY,
    PlainAnswer,
    PlainNamesReplyV1,
    PlainNamesV1,
)
from quotemem.core.privacy_rule import MARKER
from quotemem.core.privacy_rule import find as private_values
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import UNSPACED_SCRIPTS, token_seq
from quotemem.core.written_names import fold
from quotemem.decide.book import MemoryBook
from quotemem.decide.typed_call import (
    Ballot,
    Bind,
    Candidate,
    Inputs,
    Send,
    Spec,
    call_kept,
    keeping,
)
from quotemem.ingestion.context import ExtractionContext
from quotemem.ingestion.extraction_admission import is_question
from quotemem.store.metadata import StrictModel

TIMEOUT_MS: Final = 10_000
"""The question's timeout: the extraction beside it takes about two seconds."""
_MAX_CHARS: Final = 1_000
"""Characters shown of one sentence."""
_PIECE: Final = re.compile(
    rf"[^\s\u2e80-\u9fff\uac00-\ud7af\uf900-\uffef{UNSPACED_SCRIPTS}"
    r",;()\[\]{}<>\"“”‘…—]+")
"""A run of characters between white space, brackets, quotation marks, dashes and writing without
spaces."""
_BEFORE: Final = 200
"""Characters read before a word for what says whose name it is."""
_ENDS: Final = ".:!?"
_EDGES: Final = ".:!?@&*~_-–'’"
_POSSESSIVE: Final = re.compile(r"['’]s?$")
_BESIDE: Final = re.compile(r"[/+&]")
"""What joins names to a list ("qmz/wqz"), and also the parts of a path."""
_LONGEST: Final = 3
"""Words of the longest name asked about as a whole."""
_GIVEN: Final = re.compile(
    r"\b(?:(?:is|are|was|were)(?:\s+(?:named|called|nicknamed))?|named|called|nicknamed)\s+$",
    re.IGNORECASE)
"""Right before a name that is given to one just mentioned."""
_TO_THE_USER: Final = re.compile(r"\bthe user\s+$", re.IGNORECASE)
_CLAUSE: Final = re.compile(r"[.!?;:\n。！？；：]")


def written_words(text: str) -> list[tuple[int, int]]:
    """Where the words of a text stand as they are written, without the punctuation at their
    edges and a possessive. One joined to more by a sign is no word of its own: "zc" of
    "src/zc.py" and "zc=1", "JB" of "JB-Weld". A hashtag is none."""
    found: list[tuple[int, int]] = []
    for match in _PIECE.finditer(text):
        piece = _POSSESSIVE.sub("", match.group().rstrip(_ENDS))
        if (word := piece.strip(_EDGES)) and "#" not in word:
            start = match.start() + piece.index(word)
            found.append((start, start + len(word)))
    return found


def beside(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Where the parts of a written word stand that a list may have joined: "qmz/wqz"."""
    found: list[tuple[int, int]] = []
    for part in _BESIDE.split(text[start:end]):
        found.append((start, start + len(part)))
        start += len(part) + 1
    return found


def names_somebody(before: str) -> bool:
    """Whether a word after ``before`` can be somebody's name there, and not the user's own: it
    follows no article and no possessive, and it is given only to another person whom the words
    before it mention ("The user's roommate is lyh", never "The user's name is rkd" or "calls
    the user zc")."""
    before = before[-_BEFORE:]
    given = _GIVEN.search(before)
    if given is None:
        return DETERMINED.search(before) is None and _TO_THE_USER.search(before) is None
    return any(map(is_person_noun, token_seq(_CLAUSE.split(before[:given.start()])[-1])))


def is_initials(name: str) -> bool:
    """Whether a name is short and without a vowel, as initials are ("zc", "JB")."""
    return len(name) <= 3 and name.isascii() and name.isalpha() and not (
        set("aeiou") & set(name.lower()))


def _may_name(word: str, before: str = "") -> bool:
    """Whether a word looks like a name in small letters, and not like what somebody or
    something is: a known kind of person or animal, or a word after an article."""
    return (word == word.lower() and marked_terms(word) == [word] and names_somebody(before)
            and not is_person_noun(word) and "animal" not in category_terms([word]))


def plain_names(text: str) -> tuple[str, ...]:
    """The words of a text that may be names written in small letters, as written and in order:
    "zc" of "我加了 zc 微信", never "Lena", "the", "my landlord" or "src/zc.py". Two or three
    words one space apart are asked about together and each alone ("zhang wei"); more of them are
    a sentence in another language. A password or an address, or what stands in its place when it
    is hidden, is no name."""
    found: list[str] = []
    run: list[tuple[int, int]] = []
    hidden = [mark.span() for mark in MARKER.finditer(text)]
    hidden += [(value.start, value.end) for value in private_values(text)]

    def ended() -> None:
        for at, (start, end) in enumerate(run):
            if at and len(run) <= _LONGEST:
                found.append(text[run[0][0]:end])
            found.append(text[start:end])
        run.clear()

    for start, end in written_words(text):
        if run and text[run[-1][1]:start] != " ":
            ended()
        if any(low < end and start < high for low, high in hidden):
            ended()
        elif _may_name(text[start:end], text[max(0, start - _BEFORE):start]):
            run.append((start, end))
        else:
            ended()
            parts = [text[low:high] for low, high in beside(text, start, end)]
            if len(parts) > 1 and all(map(_may_name, parts)):
                found += parts
    ended()
    return tuple(dict.fromkeys(found))


@dataclass(frozen=True, slots=True)
class PlainNames:
    """The answers of one question by name, and the record of them."""

    answers: Mapping[str, PlainAnswer]
    record: PlainNamesV1

    def joined(self, later: PlainNames) -> PlainNames:
        """These answers and those of a second question of the same extraction."""
        return PlainNames({**self.answers, **later.answers}, PlainNamesV1(
            answers=[*self.record.answers, *later.record.answers],
            model=self.record.model or later.record.model))


def _render(inputs: Inputs, ballot: Ballot) -> str:
    return json.dumps({"sentences": list(inputs.texts.values()), "names": [
        {"id": handle, **one.fields} for handle, one in ballot.shown(inputs)]},
        ensure_ascii=False)


def _read(reply: StrictModel, ballot: Ballot, inputs: Inputs) -> dict[str, str] | None:
    """One answer per name; None for a reply that leaves one out, repeats or adds one."""
    del inputs
    if not isinstance(reply, PlainNamesReplyV1) or not ballot.answered_once(
            [row.id for row in reply.names]):
        return None
    return {ballot.handles[row.id]: "unsure" if row.kind == "unsure" else (
        "nobody" if row.only_whose or row.kind not in SOMEBODY else row.kind)
        for row in reply.names}


_SPEC: Final = Spec(
    decision="plain_names", prompt_version=PLAIN_NAMES_SCHEMA_ID, prompt=PLAIN_NAMES_PROMPT,
    prompt_digest=hashlib.sha256(PLAIN_NAMES_PROMPT.encode("utf-8")).hexdigest(),
    schema_id=PLAIN_NAMES_SCHEMA_ID, reply=PlainNamesReplyV1, render=_render, read=_read,
    handle_prefix="n", timeout_ms=TIMEOUT_MS)


_ANSWERED: Final = MemoryBook()
"""The answers given to the Adds of this process, without the names."""


def sentence_at(text: str, position: int) -> str:
    """The sentence of a text around a position, as a question shows it."""
    return next((text[start:min(end, start + _MAX_CHARS)]
                 for start, end in request_sentences(text) if start <= position < end), "")


def _written(context: ExtractionContext) -> Iterator[tuple[str, list[str]]]:
    """Each sentence of the user's fresh messages with such names that nobody listed bears."""
    listed = {fold(name) for entry in context.catalog.entries
              for name in (*(row.name for row in entry.names), *entry.speaker_names)}
    for source in context.sources:
        if not (source.fresh and source.attribution.authenticated_self):
            continue
        for text in source.readable_texts():
            for start, end in request_sentences(text):
                sentence = text[start:min(end, start + _MAX_CHARS)]
                names = [name for name in plain_names(sentence) if fold(name) not in listed]
                if names:
                    yield sentence, names


def _offered(context: ExtractionContext) -> tuple[list[str], list[str]]:
    """The sentences to show and the names to ask about. Where there are too many, initials go
    first: they look like a name in every language, a word only where its language is known."""
    written = list(_written(context))
    names = list(dict.fromkeys(name for _, new in written for name in new))
    if len(names) > MAX_PLAIN_NAMES:
        names = sorted(names, key=lambda name: not is_initials(name))[:MAX_PLAIN_NAMES]
    chosen = set(names)
    return [sentence for sentence, new in written if chosen.intersection(new)], names


def question(context: ExtractionContext) -> Inputs | None:
    """What a unit has to ask, or None when no message writes such a name."""
    said, names = _offered(context)
    return about(said, names) if names else None


def about(sentences: Iterable[str], names: Iterable[str]) -> Inputs:
    """The question what names in these sentences name, each asked about once."""
    return Inputs(
        texts={f"s{at}": text for at, text in enumerate(dict.fromkeys(sentences))},
        candidates=[Candidate(str(at), {"text": name})
                    for at, name in enumerate(dict.fromkeys(names))])


def shown(asked: Inputs) -> list[str]:
    """Every text of the user that a question carries."""
    return [*asked.texts.values(), *(one.fields["text"] for one in asked.candidates)]


def tells_of_somebody(record: PlainNamesV1 | None, context: ExtractionContext) -> bool:
    """Whether the answers found a person and a sentence that is no question writes a name asked
    about: a reply without a fact then left out what the user told of them."""
    return record is not None and "person" in record.answers and any(
        not is_question(sentence) for sentence, _ in _written(context))


def ask(asked: Inputs, *, send: Send, bind: Bind, add: str,
        previous: PlainNamesV1 | None = None) -> PlainNames:
    """Ask one question of the Add whose owner run is ``add``, or read back the answer the Add
    was given before. Without a valid answer every name is ``unanswered``."""
    names = [one.fields["text"] for one in asked.candidates]
    if previous is not None:
        # The frozen unit asks these names first. A later question depends on the extraction.
        saved = previous.answers[:len(names)]
        if len(saved) == len(names) and "unanswered" not in saved:
            return PlainNames(dict(zip(names, saved, strict=True)),
                              PlainNamesV1(answers=saved, model=previous.model))
    with keeping(_ANSWERED, add):
        decision = call_kept(_SPEC, asked, send=send, bind=bind, operation="extract",
                             store_version=0)
    answers: list[PlainAnswer] = [
        cast("PlainAnswer", decision.outcomes[one.id].value or "unanswered")
        for one in asked.candidates]
    return PlainNames(dict(zip(names, answers, strict=True)), PlainNamesV1(
        answers=answers, model=next((vote.model for vote in decision.record.votes), None)))
