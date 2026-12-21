"""Spelling candidates at one read pin. None of these keys establish identity."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Iterator
from functools import cache
from importlib.resources import files

from quotemem.core.add_read_view import EntityRecord
from quotemem.core.statement import MAX_NAME_CHARS, token_contained, token_spans
from quotemem.core.written_names import (
    fold,
    is_name_word,
    latin_words,
    near_either,
    possible_typo,
    unaccented,
)
from quotemem.forget_kernel.views import hanfold_text

_Key = tuple[str, int, int | str]
_TYPO_BUCKET, _GIVEN_BUCKET = -2, -3


@cache
def _groups() -> dict[str, list[int]]:
    """Index only static Unihan data. A character can have several shape neighbours."""
    data = json.loads(files("quotemem.ingestion").joinpath("han_groups.json").read_text("utf-8"))
    result: dict[str, list[int]] = defaultdict(list)
    for number, group in enumerate(data["readings"] + data["shapes"]):
        for char in group:
            result[char].append(number)
    return dict(result)


def _keys(name: str, *, lookup: bool = False) -> Iterator[_Key]:
    """Whole name, displaced letters, or one Han character of like reading or shape."""
    text = fold(name) if name.isascii() else hanfold_text(unaccented(name))
    if not text:
        return
    yield text, -1, -1
    # For short whole names a transposition can move more than one
    # letter. Preserve the initial and the full multiset of other letters.
    # Longer names still need to agree after moving just one letter.
    if 4 <= len(text) <= 7 and is_name_word(text):
        # A displaced spelling can arrive first. Index a familiar given name
        # separately so two familiar names never match by rearrangement alone.
        if lookup:
            buckets = (_TYPO_BUCKET, _GIVEN_BUCKET) if possible_typo(text) else (_TYPO_BUCKET,)
        else:
            buckets = (_TYPO_BUCKET if possible_typo(text) else _GIVEN_BUCKET,)
        for bucket in buckets:
            if len(text) <= 5:
                yield text[0] + "".join(sorted(text[1:])), bucket, -1
            else:
                for i in range(1, len(text)):
                    yield text[:i] + text[i + 1:], bucket, text[i]
    # Probe the exact keys in both directions for a doubled letter in a
    # three-letter name. Two different doublings are not equivalent.
    if lookup and len(text) == 3 and text.isascii():
        for i in range(3):
            doubled = text[:i] + text[i] + text[i:]
            if near_either(text, doubled):
                yield doubled, -1, -1
    elif lookup and len(text) == 4 and text.isascii():
        for i in range(3):
            shorter = text[:i] + text[i + 1:]
            if text[i] == text[i + 1] and near_either(text, shorter):
                yield shorter, -1, -1
    if len(text) in (2, 3) and not text.isascii() and all(c in _groups() for c in text):
        for i, char in enumerate(text):
            for group in _groups().get(char, ()):
                yield text[:i] + text[i + 1:], i, group


def spelling_variant(name: str, stored: Iterable[str]) -> bool:
    """Protect a repicked entity from acquiring the declaration's unverified name."""
    keys = set(_keys(name, lookup=True))
    return any(not keys.isdisjoint(_keys(other)) for other in stored)


def stated_variant(statement: str, names: Iterable[str], quotes: Iterable[str]) -> str | None:
    """Find one independently quoted variant when extraction selected a stored ID.

    Take offsets before case folding or normalization can move a boundary.
    A second spelling makes the offer ambiguous.
    """
    stored = tuple(names)
    if not stored:
        return None
    if any(token_contained(name, statement) for name in stored):
        return None
    keys = {key for name in stored for key in _keys(name)}
    widths = {len(token_spans(name, original=True)) for name in stored}
    spans = token_spans(statement, original=True)
    forms: set[str] = set()
    for width in widths:
        if not width:
            continue
        for i in range(len(spans) - width + 1):
            start, end = spans[i][1], spans[i + width - 1][2]
            word = statement[start:end]
            if len(word) > MAX_NAME_CHARS:
                continue
            if not keys.isdisjoint(_keys(word, lookup=True)) or (
                    width == 1 and any(near_either(word, name) for name in stored)):
                forms.add(word)
    if len(forms) != 1:
        return None
    (word,) = forms
    width = len(token_spans(word, original=True))
    for quote in quotes:
        if word not in quote:
            continue
        quoted = token_spans(quote, original=True)
        for i in range(len(quoted) - width + 1):
            if quote[quoted[i][1]:quoted[i + width - 1][2]] == word:
                return word
    return None


class NameIndex:
    """Read proper names once per pin, excluding participants and descriptive labels."""

    def __init__(self, entities: Iterable[EntityRecord]) -> None:
        self.forms: dict[_Key, set[str]] = defaultdict(set)
        self.words: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for entity in entities:
            if entity.participant_key is not None:
                continue
            for row in entity.names:
                for key in _keys(row.name):
                    self.forms[key].add(entity.entity_id)
                for word in latin_words(row.name):
                    token = fold(word)
                    self.words[token[0]].add((token, entity.entity_id))

    def near(self, texts: Iterable[str]) -> set[str]:
        """Preserve the Latin edit rule, whose first letters must agree."""
        words = {fold(word) for text in texts for word in latin_words(text)}
        return {entity for word in words for part, entity in self.words.get(word[0], ())
                if near_either(word, part)}

    def variants(self, name: str) -> set[str]:
        """Match the entire declared name or mention, never parts of a description."""
        return {entity for key in _keys(name, lookup=True) for entity in self.forms.get(key, ())}
