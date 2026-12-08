"""The closed table of neutral placeholders a reworded statement may use.

A forget that keeps a memory but leaves out a name, a tie or a value rewords its statement
by replacing exact recorded spans with one of these placeholders (`forget.substitute`). The
table is output only: it is never read against input text and decides nothing. Its keys are
closed codes: the tie kind and value kind the extraction names for a memory version's
structure, and an entity's canonical type (any other type stands in as ``something``).
Statements are English; the Chinese column serves a statement stored in Chinese.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

type Language = Literal["en", "zh"]
type TieKind = Literal[
    "friend", "partner", "spouse", "parent", "child", "sibling", "relative", "colleague", "boss",
    "teacher", "doctor", "neighbour", "pet", "other"]
"""The extraction's closed tie codes (the structure field's ``TieKind``)."""
type ValueKind = Literal["place", "time", "number", "money", "contact", "id", "other"]
"""The extraction's closed value codes (the structure field's ``ValueKind``)."""

TIES: Final[Mapping[TieKind, Mapping[Language, str]]] = {
    "friend": {"en": "a friend of the user", "zh": "用户的一位朋友"},
    "partner": {"en": "the user's partner", "zh": "用户的伴侣"},
    "spouse": {"en": "the user's spouse", "zh": "用户的配偶"},
    "parent": {"en": "a parent of the user", "zh": "用户的一位家长"},
    "child": {"en": "a child of the user", "zh": "用户的一个孩子"},
    "sibling": {"en": "a sibling of the user", "zh": "用户的一位兄弟姐妹"},
    "relative": {"en": "a relative of the user", "zh": "用户的一位亲戚"},
    "colleague": {"en": "a colleague of the user", "zh": "用户的一位同事"},
    "boss": {"en": "the user's boss", "zh": "用户的上司"},
    "teacher": {"en": "a teacher of the user", "zh": "用户的一位老师"},
    "doctor": {"en": "a doctor of the user", "zh": "用户的一位医生"},
    "neighbour": {"en": "a neighbour of the user", "zh": "用户的一位邻居"},
    "pet": {"en": "a pet of the user", "zh": "用户的一只宠物"},
    "other": {"en": "someone the user knows", "zh": "用户认识的一个人"},
}
"""A tie phrase per tie code: used only for a tie a current memory states."""

TYPES: Final[Mapping[str, Mapping[Language, str]]] = {
    "person": {"en": "a person", "zh": "某人"},
    "pet": {"en": "a pet", "zh": "一只宠物"},
    "animal": {"en": "an animal", "zh": "一只动物"},
    "place": {"en": "a place", "zh": "某个地方"},
    "organization": {"en": "an organization", "zh": "某个机构"},
    "thing": {"en": "something", "zh": "某样东西"},
}
"""A bare type noun per canonical entity type; any other type is ``thing``."""

VALUE_TABLE: Final[Mapping[ValueKind, Mapping[Language, str]]] = {
    "place": {"en": "a place", "zh": "某个地方"},
    "time": {"en": "a time", "zh": "某个时间"},
    "number": {"en": "a number", "zh": "某个数字"},
    "money": {"en": "an amount", "zh": "某个金额"},
    "contact": {"en": "a contact detail", "zh": "某个联系方式"},
    "id": {"en": "an identifier", "zh": "某个编号"},
    "other": {"en": "something", "zh": "某样东西"},
}
"""A value noun per value code: what a withheld value becomes."""

type PlaceholderKey = str
"""``tie:<TieKind>``, ``type:<entity type>``, ``value:<ValueKind>`` or ``drop``."""

DROP: Final = "drop"
"""The key of an empty replacement: the span is left out."""

DROP_TEXT: Final[Mapping[Language, str]] = {"en": "", "zh": ""}
"""What `DROP` writes: nothing, in either language."""


def type_key(entity_type: str) -> PlaceholderKey:
    """The placeholder key of an entity's type: its own when the table has it, else
    ``thing``."""
    return f"{_TYPE}{_SEP}{entity_type}" if entity_type in TYPES else _THING_KEY


_DEFAULT: Final[Language] = "en"
"""The placeholders' language when none is named (statements are English)."""
_SEP: Final = ":"
"""What parts a key's family from its code."""
_TIE: Final = "tie"
_TYPE: Final = "type"
_VALUE: Final = "value"
_THING_KEY: Final = "type:thing"
_ZH: Final[Language] = "zh"
_HAN: Final = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF))
"""The Han code point ranges: a statement holding one is Chinese."""


def language_of(statement: str) -> Language:
    """The placeholders' language for a statement: Chinese when it holds a Han character."""
    return _ZH if any(low <= ord(char) <= high for char in statement for low, high in _HAN) \
        else _DEFAULT


def placeholder(key: PlaceholderKey, language: Language = _DEFAULT) -> str | None:
    """The placeholder text of a key; the empty text for `DROP`; None for an unknown key."""
    if key == DROP:
        return DROP_TEXT[language]
    family, _, name = key.partition(_SEP)
    table = _FAMILIES.get(family)
    found = None if table is None else table.get(name)
    return None if found is None else found[language]


_TIE_TEXT: Final[Mapping[str, Mapping[Language, str]]] = {str(k): v for k, v in TIES.items()}
_VALUE_TEXT: Final[Mapping[str, Mapping[Language, str]]] = {
    str(k): v for k, v in VALUE_TABLE.items()}
_FAMILIES: Final[Mapping[str, Mapping[str, Mapping[Language, str]]]] = {
    _TIE: _TIE_TEXT,
    _TYPE: TYPES,
    _VALUE: _VALUE_TEXT,
}
"""Each key family's table."""
