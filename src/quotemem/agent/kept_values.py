"""Which characters of one user's stored texts a removal of kept privacy data takes out.

They are what privacy data at Off hides (``agent.privacy``): what the one rule finds
(``core.privacy_rule``) and what the folder registered for the user
(``agent.secret_registry``), a short one and a plain word wherever this user's texts say it, as
Off hides it. A secret that only a text gives also goes wherever the same user's texts say it
again as a word of its own, without its label too: the mark in one sentence would say little
while the next one still tells the value. If it is short or a plain word, ordinary text says it
by chance (``secrets.is_distinct``), and it goes beside its label alone.

An address or a number needs no label, so the rule itself finds it everywhere it stands alone.
Where the same characters are part of a longer word, an order number or a link, they are not
that value: Off shows them, and they stay (`_Words`, ``privacy_rule``). What is taken out can
never come back, so a place in doubt is left as it is.

Another user's rows are never read with this user's list.

`ValueFinder` first reads every text (`ValueFinder.learn`), then knows the list
(`ValueFinder.close`) and gives the ranges (`ValueFinder.find`).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from quotemem.agent.exact_values import views
from quotemem.agent.pii import name_has_pii
from quotemem.agent.secrets import (
    SecretMatcher,
    is_distinct,
    match_tokens,
    replaced,
    said_values,
    span_values,
)
from quotemem.core import privacy_rule
from quotemem.core.privacy_rule import HAN_FREE, VALUE_WORD, normalize_value, without_marks
from quotemem.core.privacy_words import MARKS, Group
from quotemem.store.value_rows import Found

PROVABLE_CHARS: Final = 8


def _grown(ends: Sequence[tuple[int, int]], position: int) -> int:
    """``position`` of a text with marks as one of the text before them. ``ends`` are, for each
    mark, where it ends there and where its value ended before."""
    shift = 0
    for marked, plain in ends:
        if marked > position:
            break
        shift = plain - marked
    return position + shift


def read(text: str, matcher: SecretMatcher) -> list[tuple[Group, int, int]]:
    """What Off hides of ``text``, as `agent.privacy` reads it: the secrets first, then the
    contacts of what is left."""
    secrets = matcher.spans(text)
    marked = replaced(text, secrets)
    mark = len(MARKS["secret"])
    ends: list[tuple[int, int]] = []
    grown = 0
    for _, start, end in secrets:
        grown += mark - (end - start)
        ends.append((end + grown, end))
    found: list[tuple[Group, int, int]] = [("secret", start, end) for _, start, end in secrets]
    found.extend((one.group, _grown(ends, one.start), _grown(ends, one.end))
                 for one in privacy_rule.contacts(marked))
    return sorted(found, key=lambda one: one[1:])


def _runs_on(left: str, right: str) -> bool:
    """Whether two neighbouring characters belong to one word. Han, Kana and Hangul write no
    space between words, so they never say so."""
    return bool(left and right) and all(
        (character.isalnum() or character == "_") and HAN_FREE.fullmatch(character)
        for character in (left, right))


@dataclass(frozen=True)
class _Words:
    """Finds given values wherever a text says one as a word of its own, as written or encoded
    (``exact_values.views``). The range is the value alone, never the stop or the bracket
    beside it.

    Attributes:
        single: The values that are one word (``secrets.match_tokens``), each with the forms
            it was written in.
        others: Those that are none: a pass phrase, or a script without spaces.
    """

    single: Mapping[str, Sequence[str]]
    others: Sequence[str]

    @classmethod
    def of(cls, values: Iterable[str]) -> _Words:
        single: dict[str, list[str]] = {}
        others: list[str] = []
        for value in sorted({unicodedata.normalize("NFC", value) for value in values}):
            if VALUE_WORD.fullmatch(value) and HAN_FREE.fullmatch(value):
                single.setdefault(normalize_value(value), []).append(value)
            else:
                others.append(value)
        return cls(single, others)

    def _in(self, text: str) -> Iterator[tuple[str, int, int]]:
        if self.single:
            for start, end in match_tokens(text):
                for value in self.single.get(normalize_value(text[start:end]), ()):
                    if (at := text.find(value, start, end)) >= 0:
                        yield "", at, at + len(value)
        for value in self.others:
            start = text.find(value)
            while start >= 0:
                end = start + len(value)
                if not _runs_on(text[max(start - 1, 0):start], value[0]) and (
                        not _runs_on(value[-1], text[end:end + 1])):
                    yield "", start, end
                start = text.find(value, start + 1)

    def spans(self, text: str) -> list[tuple[int, int]]:
        """Where ``text`` says one, in its written characters; what stands where a value was
        is none."""
        spaces = any(" " in value for value in self.others)
        return [view.raw_span(start, end) for view in views(text, spaces=spaces)
                for _, start, end in without_marks(view.text, list(self._in(view.text)))]


@dataclass
class ValueFinder:
    """One user's values (`store.value_rows.Finder`).

    Args:
        registered: What finds a text's values: the rule with what the folder registered.
        forms: The values already known, each as it was written, with its group: those of the
            look a stopped removal goes on from.
    """

    registered: SecretMatcher
    forms: dict[str, Group] = field(default_factory=dict[str, Group], repr=False)
    _read: dict[str, tuple[tuple[Group, int, int], ...]] = field(
        default_factory=dict[str, tuple[tuple[Group, int, int], ...]], repr=False)
    _again: _Words | None = field(default=None, repr=False)
    _listed: _Words | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Know the given values at once."""
        self.close()

    def learn(self, text: str) -> bool:
        """Read one text and keep its values; whether it holds one."""
        if not text:
            return False
        found = self._read.get(text)
        if found is None:
            found = self._read[text] = tuple(read(text, self.registered))
            secrets = [("", start, end) for group, start, end in found if group == "secret"]
            for value, forms in said_values(text, secrets).items():
                for form in (value, *forms):
                    self.forms.setdefault(form, "secret")
            for _, value in span_values(text, secrets):
                self.forms.setdefault(value, "secret")
            for group, start, end in found:
                if group != "secret":
                    self.forms.setdefault(text[start:end], group)
        return bool(found)

    def close(self) -> None:
        """The list is complete: what `find` looks for from here on."""
        secrets = [form for form, group in self.forms.items() if group == "secret"]
        distinct = [form for form in secrets if is_distinct(form)]
        self._again = _Words.of(distinct) if distinct else None
        self._listed = _Words.of(secrets) if secrets else None

    def forget_texts(self) -> None:
        """Let go of the texts read so far; the list stays."""
        self._read.clear()

    def find(self, text: str) -> list[Found]:
        """The values in ``text``, in order and apart."""
        if not text:
            return []
        known = self._read.get(text)
        found = list(read(text, self.registered) if known is None else known)
        if self._again is not None:
            found.extend(("secret", start, end) for start, end in self._again.spans(text))
        merged: list[Found] = []
        for group, start, end in sorted(found, key=lambda one: one[1:]):
            if merged and start < merged[-1].end:
                last = merged[-1]
                merged[-1] = Found(last.start, max(last.end, end), last.mark)
            else:
                merged.append(Found(start, end, MARKS[group]))
        return merged

    def in_name(self, name: str) -> bool:
        """Whether an id that a program chose holds a value, also a number that a sign joins to
        another word (``pii.name_has_pii``)."""
        return bool(self.find(name)) or name_has_pii(name)

    def lists(self, text: str) -> bool:
        """Whether ``text`` says one of the secrets, a short one and a plain word too, as a word
        of its own, or any address or number. For the records of model calls, which only a
        stored text's words fill; one may hold them as JSON inside a text."""
        return bool(text) and (
            bool(self.registered.registered(text))
            or self._listed is not None and bool(self._listed.spans(text))
            or any(privacy_rule.contacts(view.text) for view in views(text)))

    def provable(self) -> frozenset[str]:
        """The values long enough to look for byte by byte in a file, and no plain word."""
        return frozenset(form for form in self.forms if len(form) >= PROVABLE_CHARS and (
            self.forms[form] != "secret" or is_distinct(form)))
