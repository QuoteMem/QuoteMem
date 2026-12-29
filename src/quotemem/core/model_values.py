"""The values of privacy data in a sentence that a model wrote.

The one rule (``core.privacy_rule``) reads what a person writes: after "my password is" any
word is a value, because somebody may tell one that is a word. A model writes about what was
said: "the password is rejected", "the token is case-sensitive", "password reset: 2026-12-10".
A word with no sign of a value in it (`plain`) needs a message that gives it or spells it
out in pieces ("t u l i p"), or a password label and quotation marks in the reply or a
memory the model saw. Everything else the rule finds counts as it does for a person.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from quotemem.core.privacy_rule import QUOTES, Found, find, has_sign, normalize_value, written
from quotemem.core.privacy_words import MARKS
from quotemem.core.statement import folded

_ALNUM: Final = "[^\\W_]"
_NUMBER: Final = re.compile(r"[\d\s.()/+-]*\d[\d\s.()/+-]*")
_BROKEN: Final = r"[\W_]{0,3}"
"""What may stand between two groups of one number."""


@dataclass(frozen=True)
class Message:
    """A text shown to a model. A memory supplies only explicit password literals."""

    said: str
    memory: bool = False

    @cached_property
    def _found(self) -> list[Found]:
        return find(self.said)

    @cached_property
    def shown(self) -> str:
        """The message as it is shown with privacy data off."""
        return written(self.said, self._found, lambda one: MARKS[one.group])

    @cached_property
    def values(self) -> frozenset[str]:
        """What the rule finds in it, folded."""
        if self.memory and not any(sign in self.said for sign in QUOTES):
            return frozenset()
        found = (bare(self.said, one) for one in self._found)
        return frozenset(folded(self.said[one.start:one.end]) for one in found
                         if not self.memory or _literal(self.said, one))


def _literal(text: str, one: Found) -> bool:
    """Whether a password is a word in matching quotation marks."""
    return (one.kind == "password" and 0 < one.start and one.end < len(text)
            and QUOTES.get(text[one.start - 1]) == text[one.end]
            and text[one.start:one.end].isalpha())


def bare(text: str, one: Found) -> Found:
    """``one`` without what stands around a secret: its quotation marks, the full stop of its
    sentence."""
    piece = text[one.start:one.end]
    value = normalize_value(piece) if one.group == "secret" else piece
    start = piece.find(value)
    return one if not value or start < 0 else one._replace(
        start=one.start + start, end=one.start + start + len(value))


def standing(value: str) -> re.Pattern[str]:
    """What finds ``value`` in a text where it stands by itself, whatever its case. A number may
    stand there with fewer breaks than ``value`` has, never with more."""
    if _NUMBER.fullmatch(value):
        groups = _BROKEN.join(re.findall(r"\d+", value))
        return re.compile(rf"(?<!\d){groups}(?!\d)")
    left = "(?<![a-z0-9])" if value[0].isalnum() else ""
    right = "(?![a-z0-9])" if value[-1].isalnum() else ""
    return re.compile(left + re.escape(value) + right, re.IGNORECASE)


def shows(texts: Iterable[str], value: str) -> bool:
    """Whether one of ``texts`` holds ``value``, whatever its case."""
    stands = standing(folded(value))
    return any(stands.search(folded(text)) for text in texts)


def tells(messages: Iterable[Message], value: str) -> bool:
    """Whether the rule finds ``value`` in one of ``messages``."""
    value = folded(value)
    return any(value in message.values for message in messages)


def plain(one: Found, value: str) -> bool:
    """Whether only a label makes ``value`` one: it is a word, words joined by hyphens or a
    date. The digits of a code are asked for by the form of its label."""
    return one.kind != "verification_code" and not has_sign(value) and not find(value)


def _spells(text: str, value: str) -> bool:
    """Whether ``text`` holds the letters of ``value``, both folded, in more pieces than it."""
    letters = r"[\W_]*".join(map(re.escape, re.findall(_ALNUM, value)))
    pieces = len(re.findall(f"{_ALNUM}+", value))
    return any(len(re.findall(f"{_ALNUM}+", match[0])) > pieces for match in re.finditer(
        f"(?<![a-z0-9]){letters}(?![a-z0-9])", text))


def values_in(text: str, messages: Sequence[Message]) -> list[Found]:
    """The values that ``text`` states, which a model wrote after it read ``messages``: apart
    and in order, each without what stands around it."""
    def given(value: str) -> bool:
        return tells(messages, value) or any(
            _spells(folded(message.said), folded(value)) for message in messages
            if not message.memory)

    return [one for one in (bare(text, one) for one in find(text))
            if _literal(text, one) or not plain(one, value := text[one.start:one.end])
            or given(value)]
