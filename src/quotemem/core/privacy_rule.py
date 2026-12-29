"""What counts as privacy data: the one rule, and the one reader of a text by it.

Privacy data is the secrets a text holds (passwords, keys, tokens, ID and card numbers) and
its contacts (email addresses, phone numbers). The rule is a table of forms (`FORMS`): a value
of a known shape, a value after a label, a number, a long random token, a contact. Its words
are in ``core.privacy_words``. Every question about a text is asked here:

- `find`: every value; `secrets` and `contacts`: those of one kind;
- `stated`: the values a text states outright, by a key of a known form or a strict label. A
  stored text that states one still holds what was to be erased, where a number or a word after
  a loose label (``token: …``) says nothing of the kind;
- `hide`: the text with a mark in each value's place, and `only_secret`: whether too little
  stands beside its secrets to be worth saving;
- `is_label`: whether a word is itself a label;
- `has_sign`: whether a value shows by itself that it is one, also without its label.

How a text is read:

1. What already stands in a value's place (`MARKER`) is blanked, so none is ever a value. A
   value with a mark inside it is its pieces outside the mark (`without_marks`). A label takes
   no value from beyond the blank of a secret (`_BLANKS`).
2. Keys of a known form and the values after labels are looked for. A value after a loose label
   gives way to a key that starts at the same place.
3. ID and card numbers are looked for in the same text, so a label that takes only the first
   group of one leaves none of it; a long random token in what step 2 left, and around a value
   of step 2 that begins within a word: by chance a random token holds the beginning of a key.
   A phone number of which one of these secrets is a part belongs to it whole.
4. Email addresses are looked for in what is left, then phone numbers. So the end of
   ``postgres://user:pass@db.example.com`` is no address.

The steps are repeated over what is left until they find nothing more. So a hidden text holds
nothing that would be hidden, unless in a long one more values than `READINGS` run into each
other without a space. Of a text that was said right after another one (``before``) a label at
the end of that one tells the value it begins with.

`table` is the rule as data. ``python -m quotemem.core.privacy_rule`` prints it, and
``integrations/core/privacy-forms.json`` holds what it prints: the plugins read a text by that
file (``integrations/core/redact.mjs``), step by step as here. Its patterns mean the same in
Python and in JavaScript (with the ``u`` flag), so they keep to what both read alike: the four
character classes `CLASSES` in place of ``\\s \\d \\w \\b``; both cases of a letter written out in
place of a flag; no ``$`` and no ``.``; no named, atomic or possessive group; look-behind of
fixed width. The value of a match is its first group that matched, else the whole match; the
second group of a labelled form is a value without quotation marks. No form takes time by the
square of a text's length, and neither does the reading.
"""

from __future__ import annotations

import json
import math
import re
import sys
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, NamedTuple

from quotemem.core.privacy_words import (
    CHANGE,
    CHECK_NUMBER_LABELS,
    CODE_LABELS,
    DETERMINERS,
    ENGLISH,
    KIND_MARK,
    LABELS,
    LANGUAGES,
    LOOSE_COPULAS,
    LOOSE_KEYS,
    LOOSE_LABELS,
    LOOSE_PASSWORDS,
    MARKS,
    MASK,
    OTHER_MARKS,
    PLACEHOLDERS,
    SCHEME,
    SHAPED_LABELS,
    SOURCE,
    TAKEN_OUT,
    TARGET,
    TOKEN,
    TYPED_SCHEMES,
    UNITS,
    Group,
    Language,
    ValueRule,
)
from quotemem.core.statement import folded
from quotemem.forget_kernel.automaton import Automaton

# The character classes ----------------------------------------------------------------------
CLASSES: Final[Mapping[str, str]] = {name: "".join(
    "-".join(re.sub(r"([\\\]^-])", r"\\\1", chr(int(end, 16))) for end in part.split("-"))
    for part in ranges.split()) for name, ranges in {
    "space": (
        "9-d 1c-20 85 a0 1680 2000-200a 2028-2029 202f 205f 3000 feff"),
    "digit": (
        "30-39 660-669 6f0-6f9 7c0-7c9 966-96f 9e6-9ef a66-a6f ae6-aef b66-b6f be6-bef c66-c6f "
        "ce6-cef d66-d6f de6-def e50-e59 ed0-ed9 f20-f29 1040-1049 1090-1099 17e0-17e9 1810-1819 "
        "1946-194f 19d0-19d9 1a80-1a89 1a90-1a99 1b50-1b59 1bb0-1bb9 1c40-1c49 1c50-1c59 "
        "a620-a629 a8d0-a8d9 a900-a909 a9d0-a9d9 a9f0-a9f9 aa50-aa59 abf0-abf9 ff10-ff19 "
        "104a0-104a9 10d30-10d39 10d40-10d49 11066-1106f 110f0-110f9 11136-1113f 111d0-111d9 "
        "112f0-112f9 11450-11459 114d0-114d9 11650-11659 116c0-116c9 116d0-116e3 11730-11739 "
        "118e0-118e9 11950-11959 11bf0-11bf9 11c50-11c59 11d50-11d59 11da0-11da9 11de0-11de9 "
        "11f50-11f59 16130-16139 16a60-16a69 16ac0-16ac9 16b50-16b59 16d70-16d79 1ccf0-1ccf9 "
        "1d7ce-1d7ff 1e140-1e149 1e2f0-1e2f9 1e4f0-1e4f9 1e5f1-1e5fa 1e950-1e959 1fbf0-1fbf9"),
    "word": (
        "30-39 41-5a 5f 61-7a aa b2-b3 b5 b9-ba bc-be c0-d6 d8-f6 f8-2c1 2c6-2d1 2e0-2e4 2ec 2ee "
        "370-374 376-37d 37f 386 388-3f5 3f7-481 48a-559 560-588 5d0-5f2 620-64a 660-669 66e-66f "
        "671-6d3 6d5 6e5-6e6 6ee-6fc 6ff 710 712-72f 74d-7a5 7b1-7ea 7f4-7f5 7fa 800-815 81a 824 "
        "828 840-858 860-887 889-88e 8a0-8c9 904-939 93d 950 958-961 966-96f 971-980 985-9b9 9bd "
        "9ce 9dc-9e1 9e6-9f1 9f4-9f9 9fc a05-a39 a59-a6f a72-a74 a85-ab9 abd ad0-ae1 ae6-aef af9 "
        "b05-b39 b3d b5c-b61 b66-b6f b71-b77 b83-bb9 bd0 be6-bf2 c05-c39 c3d c58-c61 c66-c6f "
        "c78-c7e c80 c85-cb9 cbd cdd-ce1 ce6-cf2 d04-d3a d3d d4e d54-d56 d58-d61 d66-d78 d7a-d7f "
        "d85-dc6 de6-def f00 f20-f33 f40-f6c f88-f8c 10a0-10fa 10fc-10ff 1200-135a 1369-138f "
        "13a0-13fd 1401-166c 166f-167f 1681-169a 16a0-16ea 16ee-1711 171f-1731 1740-1751 "
        "1760-1770 1810-1884 1887-18a8 18aa-191e 1946-194f 1a00-1a16 1b05-1b33 1b45-1b4c 1b50-1b59 "
        "1b83-1ba0 1bae-1be5 1c00-1c23 1c40-1c7d 1c80-1cbf 1ce9-1cec 1cee-1cf3 1cf5-1cf6 "
        "1cfa-1dbf 1e00-1fbc 1fbe 1fc2-1fcc 1fd0-1fdb 1fe0-1fec 1ff2-1ffc 2070-2079 207f-2089 "
        "2090-209c 2102 2107 210a-2113 2115 2119-211d 2124 2126 2128 212a-212d 212f-2139 "
        "213c-213f 2145-2149 214e 2150-2189 2460-249b 24ea-24ff 2776-2793 2c00-2ce4 2ceb-2cee "
        "2cf2-2cf3 2cfd 2d00-2d6f 2d80-2dde 2e2f 3006 3031-3035 303c 3105-312f 3192-3195 "
        "31a0-31bf 3220-3229 3248-324f 3251-325f 3280-3289 32b1-32bf a000-a48c a4d0-a4fd "
        "a500-a60c a610-a66e a67f-a69d a6a0-a6ef a717-a71f a722-a788 a78b-a801 a803-a805 "
        "a807-a80a a80c-a822 a830-a835 a840-a873 a882-a8b3 a8d0-a8d9 a8f2-a8f7 a8fb a8fd-a8fe "
        "a900-a925 a930-a946 a984-a9b2 a9cf-a9d9 aa00-aa28 aa40-aa42 aa44-aa4b aa50-aa59 "
        "aae0-aaea aaf2-aaf4 ab01-ab5a ab5c-ab69 ab70-abe2 abf0-abf9 fb00-fb1d fb1f-fb28 "
        "fb2a-fbb1 fbd3-fd3d fd50-fdc7 fdf0-fdfb fe70-fefc ff10-ff19 ff21-ff3a ff41-ff5a "
        "ff66-ffdc"),
    "letter": (
        "41-5a 61-7a aa b5 ba c0-d6 d8-f6 f8-2c1 2c6-2d1 2e0-2e4 2ec 2ee 300-374 376-37d 37f 386 "
        "388-3f5 3f7-481 483-559 560-588 591-5bd 5bf 5c1-5c2 5c4-5c5 5c7-5f2 610-61a 620-65f "
        "66e-6d3 6d5-6dc 6df-6e8 6ea-6ef 6fa-6fc 6ff 710-7b1 7ca-7f5 7fa-7fd 800-82d 840-85b "
        "860-887 889-88e 897-8e1 8e3-963 971-9e3 9f0-9f1 9fc 9fe-a5e a70-a75 a81-ae3 af9-b63 b71 "
        "b82-bd7 c00-c63 c80-c83 c85-ce3 cf1-d4e d54-d57 d5f-d63 d7a-ddf df2-df3 e01-e3a e40-e4e "
        "e81-ece edc-f00 f18-f19 f35 f37 f39 f3e-f84 f86-fbc fc6 1000-103f 1050-108f 109a-109d "
        "10a0-10fa 10fc-135f 1380-138f 13a0-13fd 1401-166c 166f-167f 1681-169a 16a0-16ea "
        "16f1-1734 1740-17d3 17d7 17dc-17dd 180b-180d 180f 1820-193b 1950-19c9 1a00-1a1b "
        "1a20-1a7f 1aa7 1ab0-1b4c 1b6b-1b73 1b80-1baf 1bba-1bf3 1c00-1c37 1c4d-1c4f 1c5a-1c7d "
        "1c80-1cbf 1cd0-1cd2 1cd4-1fbc 1fbe 1fc2-1fcc 1fd0-1fdb 1fe0-1fec 1ff2-1ffc 2071 207f "
        "2090-209c 20d0-20f0 2102 2107 210a-2113 2115 2119-211d 2124 2126 2128 212a-212d "
        "212f-2139 213c-213f 2145-2149 214e 2183-2184 2c00-2ce4 2ceb-2cf3 2d00-2d6f 2d7f-2dff "
        "2e2f 3005-3006 302a-302f 3031-3035 303b-303c 3041-309a 309d-309f 30a1-30fa 30fc-318e "
        "31a0-31bf 31f0-31ff 3400-4dbf 4e00-a48c a4d0-a4fd a500-a60c a610-a61f a62a-a672 "
        "a674-a67d a67f-a6e5 a6f0-a6f1 a717-a71f a722-a788 a78b-a827 a82c a840-a873 a880-a8c5 "
        "a8e0-a8f7 a8fb a8fd-a8ff a90a-a92d a930-a953 a960-a9c0 a9cf a9e0-a9ef a9fa-aa4d "
        "aa60-aa76 aa7a-aadd aae0-aaef aaf2-ab5a ab5c-ab69 ab70-abea abec-abed ac00-d7fb "
        "f900-fb28 fb2a-fbb1 fbd3-fd3d fd50-fdc7 fdf0-fdfb fe00-fe0f fe20-fe2f fe70-fefc "
        "ff21-ff3a ff41-ff5a ff66-ffdc"),
}.items()}
"""The body of each character class, written out, so that it does not depend on the Unicode
version of a language or of its release:

- ``space``: what either language takes for white space;
- ``digit``: the decimal digits of every script;
- ``word``: the letters and digits of the scripts that write spaces between their words
  (`core.statement.SPACED_WORD`), and the underscore;
- ``letter``: the letters and combining marks of every script.

The last two hold the first 65,536 characters; a run goes on over unassigned ones."""
_S, _D, _W, _L = "{{space}}", "{{digit}}", "{{word}}", "{{letter}}"
_BLANKS: Final[Mapping[Group, str]] = {"secret": "\0", "email": "\x01", "phone": "\x01"}
"""What a text read holds in place of each character of a value found before, or of a mark, by
its group. The words between a label and its value go around a contact, which says whose value
it is ("la contraseña de ana@example.com es …"). A number needs its link right after it.
A secret ends the search: it is already the value of the label before it."""
_SECRET, _CONTACT = _BLANKS["secret"], _BLANKS["email"]
READINGS: Final = 4
READ_UP_TO: Final = 65_536
"""How often any text is read at most, and how many characters are read before that counts. A
second reading finds what a value found before stood against; each of the values that run into
each other without a space needs one of its own, and only a short text gets as many. A reading
takes a time by the length of the text, so all of them do."""
_CASES: Final = ("iI\u0130\u0131", "sS\u017f", "kK\u212a")
"""The letters of which another one is read as a case."""


def _literal(text: str) -> str:
    """The pattern of ``text`` itself."""
    return re.sub(r"[\^$\\.*+?()\[\]{}|/]", r"\\\g<0>", text)


def _cased(text: str, space: str = " ") -> str:
    """The pattern of ``text`` in either case, a space read as ``space``."""
    def cased(char: str) -> str:
        cases = next((same for same in _CASES if char in same), None) or "".join(
            dict.fromkeys(form for form in (char, char.lower(), char.upper()) if len(form) == 1))
        return f"[{cases}]" if len(cases) > 1 else _literal(char)

    return "".join(space if char == " " else cased(char) for char in text)


def _any_of(words: Iterable[str], space: str) -> str:
    """The pattern of any of ``words``, composed or decomposed, the longest first."""
    forms = {unicodedata.normalize(form, word) for word in words for form in ("NFC", "NFD")}
    return "(?:" + "|".join(
        _cased(form, space) for form in sorted(forms, key=lambda form: (-len(form), form))) + ")"


# What stands in a value's place -------------------------------------------------------------
_KIND_MARKED: Final = _cased(KIND_MARK) + r"[A-Za-z_]+\]"
_MARKER: Final = "|".join((
    *map(_cased, (*TAKEN_OUT, *OTHER_MARKS)), _cased(MASK) + "+", _KIND_MARKED,
    _cased(PLACEHOLDERS["secret"]) + r"[0-9]+\]", "(" + "|".join(
        form for group in ("email", "phone")
        for form in (_cased(MARKS[group]), _cased(PLACEHOLDERS[group]) + r"[0-9]+\]")) + ")"))
"""Its first group is the mark of a contact."""
_WRITTEN: Final = (*TAKEN_OUT, *OTHER_MARKS, MARKS["email"], MARKS["phone"])
_BEGUN: Final = "(?:" + "|".join((
    _cased(KIND_MARK) + "[A-Za-z_]*",
    "(?:" + "|".join(map(_cased, PLACEHOLDERS.values())) + ")[0-9]*", *map(_cased, sorted(
        {mark[:end] for mark in (*_WRITTEN, KIND_MARK, *PLACEHOLDERS.values())
         for end in range(2, len(mark))}, key=lambda begun: (-len(begun), begun))),
)) + rf")(?=[^{_L}{_D}_\n]{{0,8}}(?:\n|(?![\s\S])))"
"""A mark that is only begun where a line ends, with at most the signs that close a quotation
after it: a text cut short or trimmed leaves no more of one."""


# The forms ----------------------------------------------------------------------------------
type Step = Literal["stated", "loose", "number", "token", "contact"]
type Check = Literal["value", "luhn", "prc_id", "random", "digits8", "column"]
type Needs = tuple[str, ...] | Literal["label", "digits"]


@dataclass(frozen=True, slots=True)
class Form:
    """One form of a value.

    Attributes:
        kind (str): What the value is called.
        group (Group): What it is hidden as.
        step (Step): When it is looked for (module docstring).
        pattern (str): What it looks like, the classes written ``{{name}}``.
        needs (Needs | None): What a text must hold for the pattern to be tried: one of these
            strings, one of its ``labels``, or as many digits as the shortest number has.
        check (Check | None): What a match must pass besides, and where it ends (`_end`).
        before (str): What the pattern needs in front of it, unless a value of the same form
            ends there, or one space earlier.
        labels (tuple[str, ...]): The labels that tell its value.
    """

    kind: str
    group: Group
    step: Step
    pattern: str
    needs: Needs | None = None
    check: Check | None = None
    before: str = ""
    labels: tuple[str, ...] = ()


def _told(kind: str, step: Step, words: Iterable[str], pattern: str) -> Form:
    """A form of a value that one of the labels ``words`` tells."""
    # A preceding value supplies its own word boundary.
    before = next((prefix for prefix in (_ALONE, _NAMED, f"(?<![{_W}])")
                   if pattern.startswith(prefix)), "")
    return Form(kind, "secret", step, pattern[len(before):], "label", "value", before,
                tuple(words))


_ALONE: Final = "(?<![A-Za-z0-9_])"
_NAMED: Final = "(?<![A-Za-z0-9])"
"""What stands before a label that may end a longer name (``MY_PIN=``)."""
_COLON: Final = "[:=\uff1a\uff1d]"
_IS: Final = f"(?<![{_W}]){_cased(ENGLISH.copulas[0])}(?![{_W}])"
_EITHER_DASH: Final = "[ _-]?"
"""What a space inside an English label reads as (``api_key``, ``apikey``)."""


def _mixed(sign: str) -> str:
    """What holds before a run of ``sign`` that has a digit and a letter."""
    return f"(?={sign}*?[0-9])(?={sign}*?[A-Za-z])"


def _in_class(signs: str) -> str:
    """``signs`` as they are written inside a character class."""
    return re.sub(r"([\]\[\\^-])", r"\\\1", signs)


# What stands between a label and its value. No two parts in a row take spaces.
_EDGES: Final = ("\"'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]{}<>"
                 "\u300c\u300d\u300e\u300f\uff08\uff09\u3010\u3011`*_~")
"""Quotation marks, brackets and Markdown marks: around a value, and no part of it."""
_WIDE_STOPS: Final = "\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u3001\u2026"
_TRAILING: Final = ".,;:!?" + _WIDE_STOPS
_LABEL_CLOSE: Final = "\"'\u201d\u2019\u00bb]\u300d\u300f\uff09\u3011`"
_EMPHASIS: Final = "*_~"
_CLOSERS: Final = _LABEL_CLOSE + ")}>\u300b"
_SEPARATORS: Final = ",;" + _WIDE_STOPS + "\u060c\u061b\u061f\u06d4\u0964\u0965"
_STOPS: Final = ".:" + _SEPARATORS
"""Sentence punctuation outside a bare password. ASCII ! and ? can be part of it."""
_CLOSED, _CLOSED_CODE = (
    "[" + _in_class(_LABEL_CLOSE + _EMPHASIS + more) + "]{0,4}"
    for more in ("", ")"))
"""What closes around a label before its separator (``"pin": …``, ``**PIN**: …``). A parenthesis
does so before the digits of a code alone (``(PIN): 4821``): in a program it closes a list of names
(``def login(name, password):``)."""
_BY_COLON: Final = f"(?:{_IS}[{_S}]*)?{_COLON}"
_BY_IS: Final = f"{_IS}(?![{_S}]*{_COLON})"
_NEAR: Final = f"(?:[*`]{{1,3}}[{_S}]+|[{_S}]*)"
"""What stands between a colon and a value of any form. Markdown that closes there around the
label and its colon (``**Password:** x``) is not the value."""
_AROUND: Final = f"[{_S}{_in_class(_EDGES)}]*"
"""What stands between a separator and the digits of a code."""
_OPENED: Final = (f"[{_S}]*[" + _in_class("\"'\u201c\u2018\u00ab([{<\u300c\u300e\uff08\u3010`*")
                  + "]{0,4}")
"""What stands between a label and the digits of a code that no separator states."""


_TOKEN_LENGTH: Final = 16
"""A token long enough to follow a scheme or stand as a word in prose."""
MIN_DISTINCT: Final = 8
"""The fewest characters of a value of letters and digits that counts without its label."""


def _keys() -> Iterator[Form]:
    """Keys and tokens of a known form. One whose beginning no word holds is found within a
    longer run too: what stands right against it is not looked at. Words in capitals hold that
    of an AWS key, so the key is no part of a longer run of them."""
    def key(kind: str, pattern: str, *needs: str) -> Form:
        return Form(kind, "secret", "stated", pattern, needs)

    begin, end = (f"-----{_cased(word)} [A-Za-z0-9 ]*{_cased('private key')}-----"
                  for word in ("begin", "end"))
    yield key("private_key", rf"{begin}[\s\S]*?(?:{end}|(?![\s\S]))", "-----")
    yield key("api_key", "(?<![A-Z])(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])", "AKIA", "ASIA")
    yield key("api_key", "gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}",
              "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")
    yield key("api_key", f"{_ALONE}sk-[A-Za-z0-9_-]{{20,}}", "sk-")
    yield key("api_key", f"{_ALONE}[sr]k_(?:live|test)_[A-Za-z0-9]{{10,}}",
              "sk_live_", "sk_test_", "rk_live_", "rk_test_")
    yield key("api_key", "hf_[A-Za-z0-9]{30,}", "hf_")
    yield key("api_key", "npm_[A-Za-z0-9]{36,}", "npm_")
    yield key("api_key", "xox[abposr]-[A-Za-z0-9-]{10,}", "xox")
    yield key("api_key", "AIza[0-9A-Za-z_-]{35}", "AIza")
    yield key("session_token", r"eyJ[A-Za-z0-9_-]{8,2048}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
              "eyJ")
    yield key("session_token", f"{_ALONE}(?:{'|'.join(TYPED_SCHEMES)})[{_S}]+"
              rf"([A-Za-z0-9._~+\/=-]{{{_TOKEN_LENGTH},}})", *TYPED_SCHEMES)
    yield key("password", rf"[A-Za-z0-9+.-]:\/\/([^{_S}\/:@]*:[^{_S}\/@]+)@", "://")
    yield Form("session_token", "secret", "stated",
               f"{_ALONE}{_cased(SCHEME)}[{_S}]+([A-Za-z0-9._~+\\/-]{{8,}}=*)", "label",
               labels=(SCHEME,))


def _labelled() -> Iterator[Form]:
    """Values after a label of English, or after a Chinese one that takes the same separators."""
    any_value = _direct(ENGLISH, colon=True)

    def form(kind: str, before: str, words: Iterable[str], stated: str) -> Form:
        return _told(kind, "stated", words, f"{before}{_any_of(words, _EITHER_DASH)}{stated}")

    either = f"[{_S}]*(?:{_BY_COLON}|{_BY_IS})"
    for kind, words in LABELS.items():
        yield form(kind, _ALONE, words, f"{_CLOSED}[{_S}]*{_BY_COLON}{_NEAR}{any_value}")
        yield form(kind, _ALONE, words, f"{_CLOSED}[{_S}]*{_BY_IS}{_NEAR}"
                   + _direct(ENGLISH, key=kind != "password"))
        yield form(kind, _NAMED, words, f":[ \t]*{_TYPE}[ \t]+=[ \t]*{any_value}")
    yield form("password", _NAMED, SHAPED_LABELS,
               f"{_CLOSED}[{_S}]*{_BY_COLON}{_NEAR}{any_value}")
    yield form("password", _NAMED, SHAPED_LABELS,
               f"{_CLOSED}[{_S}]*{_BY_IS}[{_S}]*(?:{_QUOTED}|{_SHAPED})")
    for kind, words in {**LABELS, "password": ENGLISH.passwords}.items():
        yield from _linked(ENGLISH, words, kind)
    # A qualified heading can also end in a colon. Only a whole mixed field counts there.
    for kind, words in LABELS.items():
        if kind == "password":
            continue
        yield _told(kind, "loose", words,
                    f"{_ALONE}{_any_of(words, _EITHER_DASH)}{_qualified(ENGLISH)}"
                    f"{_SPACE}{_COLON}{_SPACE}{_LINE_VALUE}")
    # In small letters a pin is also a thing somewhere: "the pin on the map is 4821 m away".
    own, any_opener = (_any_of(words, " ") for words in (("for", "of", TARGET), ENGLISH.openers))
    thing = f"(?!(?<=[Pp]in)[ \t]+(?!{own}[ \t]){any_opener}(?![{_W}]))"
    for words, digits in ((CODE_LABELS, "4,10"), (CHECK_NUMBER_LABELS, "3,4")):
        code = f"([0-9]{{{digits}}})(?![0-9])"
        alone = f"{_AROUND}{code}(?![-.:\\/]?[0-9A-Za-z])"
        yield form("verification_code", _NAMED, words, f"{_CLOSED_CODE}{either}{_AROUND}{code}")
        yield form("verification_code", _ALONE, words, f"{_OPENED}{code}")
        yield form("verification_code", _NAMED, words,
                   f"{thing}{_CLOSED_CODE}{_qualified(ENGLISH)}{_CLOSED}[{_S}]*{_COLON}{alone}")
        yield from _linked(ENGLISH, words, "verification_code", but=thing, value=alone)
        yield form("verification_code", _NAMED, words,
                   f"{_CLOSED_CODE}[{_S}]*{_any_of(LANGUAGES['zh'].copulas, ' ')}"
                   f"{_AROUND}{code}{_NO_UNIT}")
    word = f"{_LOOSE_WORD}{{4,}}"
    yield _told("credential", "loose", LOOSE_LABELS,
                f"{_any_of(LOOSE_LABELS, _EITHER_DASH)}[{_S}]*"
                f"(?:[:=\uff1a]|{_any_of(LOOSE_COPULAS, ' ')}"
                f"(?![{_S}]*[{_D}]+[{UNITS}]))[{_S}]*"
                f"(?:[\"']({word})[\"']|({word}))")
    # In quotation marks a file or a program names much that is no secret, without a digit and
    # a letter: "pad_token": "[PAD]", {'token': 'string'}, "jsonwebtoken": "^9.0.0".
    yield _told("credential", "loose", LOOSE_LABELS, f"{_any_of(LOOSE_LABELS, _EITHER_DASH)}"
                f"{_CLOSED}[{_S}]*[:=\uff1a][{_S}]*[\"']({_mixed(_BARE)}{_BARE}{{4,}})[\"']")
    # Any text says that a token is required: a plain word is no token, unless it is long.
    for words, value in (
            (LOOSE_PASSWORDS, _direct(ENGLISH, least=4)),
            (LOOSE_KEYS, _direct(ENGLISH, least=4, key=True)),
            ((TOKEN,), f"(?![*_`]*{_PLAIN_KEY}[.!?{_in_class(_EDGES)}]*(?!{_LOOSE_WORD}))"
             + _direct(ENGLISH, least=4))):
        yield _told("credential", "loose", words,
                    f"{_any_of(words, _EITHER_DASH)}[{_S}]*{_BY_IS}[{_S}]+{value}")


QUOTES: Final = dict(zip("\"'\u201c\u2018\u300c\u300e\u00ab",
                         "\"'\u201d\u2019\u300d\u300f\u00bb", strict=True))
_OPEN_QUOTE: Final = "[" + "".join(QUOTES) + "]"
_CLOSE_QUOTE: Final = "[" + "".join(QUOTES.values()) + "]"
_QUOTED: Final = (_OPEN_QUOTE + "([^\"'\u201d\u2019\u300d\u300f\u00bb\\r\\n]{1,2048})"
                  + _CLOSE_QUOTE)
"""A value in quotation marks, of a bounded length: a mark that is never closed is not looked
for to the end of the text after each label."""
_LOOSE_WORD: Final = f"[^{_S}\"'\uff0c\u3002,;\uff1b]"
_BARE: Final = f"[^{_S}\"',;<>]"
_TYPED: Final = rf"[!#-&(-+\--:=?-~\uff21-\uff3a\uff41-\uff5a{_D}]"
_TYPED_ALNUM: Final = rf"[0-9A-Za-z\uff21-\uff3a\uff41-\uff5a{_D}]"
_MARKED: Final = f"((?={_BARE}*?[#-&(-+\\-\\/:=@\\[-`{{-~{_D}]){_BARE}{{4,}})(?!{_BARE})"
_SIGN: Final = (rf"(?:[#-&+=@^|]|\\(?=[A-Za-z0-9])|[a-z][A-Z]|[!?_](?=[A-Za-z])|(?<=[A-Za-z])[!?]"
                rf"|(?<=[A-Za-z-])[{_D}]|[{_D}](?![{_D}]{{0,3}}-[A-Za-z]))")
_SHAPED: Final = f"((?={_BARE}*?{_SIGN}){_BARE}{{3,}}[^{_S}\"',;<>.\u3002][.\u3002]?)"
"""A digit, a symbol or a change of case shows a value. A hyphen, Markdown around
a word and a number before a unit do not (case-sensitive, **required**, 6-digit). The full
stop after it is none of its four characters."""
_NO_DATE, _NO_TYPED_DATE = (rf"(?!(?!{sign}*[A-Za-z])[0-9]+[-.:\/][0-9])"
                            for sign in (_BARE, _TYPED))
"""Not numbers joined by signs, which say a date, a time or a version."""
_NO_NUMBER: Final = f"(?={_BARE}*?[A-Za-z])"
"""A key or a token holds a letter; a number beside its label says how long it is or lasts."""
_TYPED_RUN: Final = f"((?={_TYPED}*?{_TYPED_ALNUM}){_TYPED}{{4,}})(?!{_TYPED})"
_KEY_RUN: Final = (f"((?={_TYPED}*?[{_D}]){_TYPED}{{4,}})(?!{_TYPED})"
                   f"(?:(?![ \t]?[{_L}])|(?<={_TYPED}{{12}}))")
"""Typed characters that look like a key: with a digit, and long unless the sentence ends there
(a Han sentence that names a cipher after its word for a key goes on)."""
_GAP_WORD: Final = (f"[^{_S}{_SECRET}.!?;:,|"
                    "\u060c\u061b\u061f\u0964\u3001\u3002\uff01\uff0c\uff1f]+")
_NO_UNIT: Final = f"(?!(?<=[{_D}])[{UNITS}])"
_TYPED_SHAPE: Final = f"{_NO_TYPED_DATE}(?={_TYPED}*?{_SIGN}){_TYPED_RUN}{_NO_UNIT}"
"""A shape in a text without spaces: a typed run ends where its own script goes on."""


def _label(language: Language, words: Iterable[str]) -> str:
    if language is ENGLISH:
        return _NAMED + _any_of(words, _EITHER_DASH)
    label = _any_of(words, f"[{_S}]+")
    if language.script == "spaced":
        return f"(?<![{_W}]){label}(?![{_W}])"
    return f"{label}(?![{_W}])" if language.script == "compound" else label


def _gap(language: Language, *, clause: bool = False, more: tuple[str, ...] = ()) -> str:
    """The words between a label and what follows it, in a ``clause`` never across a copula."""
    if not language.gap:
        return ""
    if language.script == "unspaced":
        return f"(?:[{_L}]| ){{0,{language.gap}}}?"
    if clause and language.openers:
        return f"(?:[ \t]+{_aside(language)}|{_qualified(language, more)})??"
    stops = _stops((*language.stops, *(language.copulas if clause else ()), *more))
    same_line = rf"(?!(?<={_CONTACT})[{_S}]*\n)"
    return f"(?:{same_line}[{_S}]+{stops}{_GAP_WORD}){{0,{language.gap}}}?"


def _stops(ends: tuple[str, ...]) -> str:
    """What holds before each word of a gap that none of ``ends`` may be in."""
    return f"(?!{_any_of(ends, f'[{_S}]+')}(?![{_W}]))" if ends else ""


def _qualified(language: Language, more: tuple[str, ...] = ()) -> str:
    """The words that say whose or which value it is: "for my card"."""
    stops = _stops((*language.stops, *language.copulas, *more))
    return (f"[ \t]+{stops}{_any_of(language.openers, ' ')}(?![{_W}'-])"
            f"(?:[ \t]+{stops}[{_L}{_D}{_CONTACT}_'-]+){{1,{language.gap - 1}}}?")


def _aside(language: Language) -> str:
    """One of the adverbs beside a link, by its whole or by its ending."""
    endings = [word[1:] for word in language.asides if word[0] == "-"]
    words = [word for word in language.asides if word[0] != "-"]
    some = "|".join((_any_of(words, " "), *(f"[{_L}]+{_cased(ending)}" for ending in endings)))
    return f"(?:{some})" + ("" if language.script == "unspaced" else f"(?![{_W}])")


def _separator(language: Language, *, clause: bool = False) -> str:
    """What links a label to its value: a copula, and in a ``clause`` also a tense, with an
    aside beside it: after it, or where nothing separates words before it."""
    links = language.copulas + (language.tenses if clause else ())
    words = [copula for copula in links if copula[0].isalpha()]
    marks = [copula for copula in links if not copula[0].isalpha()]
    spaced = language.script in ("spaced", "compound")
    before = after = ""
    if clause and language.asides:
        before, after = (("", f"(?:[ \t]+{_aside(language)})?") if spaced
                         else (f"{_aside(language)}?", ""))
    choices: list[str] = []
    if words:
        choices.append(f"[{_S}]+{_any_of(words, f'[{_S}]+')}(?![{_W}])" if spaced
                       else f"[{_S}]*{before}{_any_of(words, f'[{_S}]+')}")
    if marks:
        # A mark ending in a word (Russian "— это") ends at that word's boundary.
        choices.append(f"[{_S}]*{_any_of(marks, f'[{_S}]*')}(?!(?<=[{_L}])[{_W}])")
    return f"(?:{'|'.join(choices)}){after}(?:[{_S}]*[:\uff1a])?"


_NAME: Final = "[A-Za-z_][A-Za-z_0-9]*"
_FIELD: Final = rf"(?:{_NAME}\.)+"
_VARIABLE: Final = re.compile(rf"\$\{{{_NAME}\}}")
"""A braced variable, also interpolated inside a quoted string."""


def _expression_end(*, literal: bool) -> str:
    """A separator or the end of a sentence, including its closing marks.

    A call with an unquoted argument can be a password. Keep a sign on it.
    A dot inside a longer run does not end the expression.
    """
    marks = _CLOSERS if literal else _CLOSERS + _EMPHASIS + "!?"
    terminal = _in_class(".:" + marks)
    separate = _SEPARATORS + "\u300d\u300f\uff09\u3011\u300b"
    return rf"(?=[{terminal}]*(?:[{CLASSES['space']}{separate}]|(?![\s\S])))"


_END_EXPR: Final = _expression_end(literal=False)
_END_AMBIGUOUS: Final = _expression_end(literal=True)
_FLAT: Final = r"[^\r\n()]{0,256}"
_ARGS: Final = rf"{_FLAT}(?:(?<=[A-Za-z_])\({_FLAT}\){_FLAT})?"
_EXPRESSION: Final = re.compile(
    rf"""(?:{_FIELD})?{_NAME}(?:\([ \t]*(?:["']{_ARGS}|\.\.\.)?\)"""
    rf"""|\[[ \t]*["'][^\r\n\]]{{1,256}}\]){_END_EXPR}"""
    rf"|{_FIELD}(?:{_NAME}\({_ARGS}\)|{_any_of(LOOSE_LABELS, _EITHER_DASH)}){_END_AMBIGUOUS}"
    rf"|{_NAME}[ \t]*\)[ \t]*(?:->|[:{{])")
"""An unquoted reference, call, index or end of a declaration."""
_BARE_VARIABLE: Final = re.compile(_VARIABLE.pattern + _END_EXPR)
_TYPE: Final = "[A-Za-z]+"
_ANNOTATION: Final = re.compile(rf"{_TYPE}[ \t]+=(?!=)")
_TYPED_LABEL: Final = re.compile(
    _NAMED + _any_of((word for names in LABELS.values() for word in names), _EITHER_DASH)
    + r":[ \t]*(?![\s\S])")
"""A type can precede the value only after a label that takes a typed initializer."""
_SHELL_OR_CALL: Final = re.compile(
    rf"\$(?:\({_ARGS}\)|{_NAME}(?![A-Za-z_0-9])){_END_EXPR}"
    rf"|{_NAME}\({_ARGS}\){_END_AMBIGUOUS}")
_BINDING: Final = re.compile(r"[:=][ \t]*(?![\s\S])")
_ASSIGN: Final = re.compile(r"=[ \t]*(?![\s\S])")
"""An unqualified call with a bare argument needs an assignment, unlike a dotted call."""
_PROSE: Final = re.compile("[A-Za-z][a-z]{0,6}[ \t]+[A-Za-z]")
_PLAIN_KEY: Final = f"[A-Za-z][a-z]{{0,{_TOKEN_LENGTH - 2}}}"


def _direct(language: Language, *, colon: bool = False, least: int = 1, key: bool = False) -> str:
    """The token right after a separator, a plain word too. After a copula an aside that more
    follows is none, nor for a ``key`` a word that more words follow, however long it is."""
    questions = (f"(?!{_any_of(language.questions, f'[{_S}]+')}(?![{_W}]))"
                 if language.questions else "")
    prose = (f"(?!{_aside(language)}[:\uff1a]?[ \t]+[^{_S}])"
             if language.asides and not colon else "")
    if key:
        prose += f"(?!{_PLAIN_KEY}[ \t]+[A-Za-z{_D}])"
    quoted = _QUOTED
    if language is ENGLISH:
        quoted = rf"""["']([^"'\r\n]{{{least},}})["']"""
    bare = _BARE if least == 1 else _LOOSE_WORD
    return f"{questions}(?:{quoted}|({prose}{bare}{{{least},}}))"


def _value(language: Language, rule: ValueRule) -> str:
    if rule == "any":
        return _direct(language, colon=True)
    if rule == "typed":
        return f"(?:{_QUOTED}|{_TYPED_RUN}{_NO_UNIT})"
    suffix = (f"(?!'(?!{_any_of(language.suffixes, ' ')}(?![{_W}])))"
              if language.suffixes else "")
    return f"(?:{_QUOTED}|{_MARKED}{suffix})"


def _linked(language: Language, words: Iterable[str], kind: str, value: str = "",
            but: str = "") -> Iterator[Form]:
    """A clause that states a value: more than a label and a copula tell it, so it needs a shape
    or quotation marks (or is ``value``). ``but`` is what may not follow the label."""
    label = _label(language, words) + but
    shape = (_TYPED_SHAPE if language.value == "typed"
             else (_NO_DATE if kind == "password" else _NO_NUMBER) + _SHAPED)
    value = value or f"[{_S}]*(?:{_QUOTED}|{shape})"
    yield _told(kind, "stated", words, f"{label}{_CLOSED}{_gap(language, clause=True)}"
                f"{_separator(language, clause=True)}{value}")
    if language is ENGLISH:
        verb = _any_of(CHANGE, " ")
        change = f"(?<![{_W}]){verb}{_gap(language)}[ \t]+{label}"
        target = f"[ \t]+{_cased(TARGET)}(?![{_W}])"
        yield _told(kind, "stated", words, change + _gap(language, clause=True, more=(TARGET,))
                    + target + value)
        if kind == "password":
            pair = f"(?:{change}|{label}[ \t]+{verb})[ \t]+{_cased(SOURCE)}[ \t]+"
            yield _told(kind, "stated", words, pair + _FIELD_VALUE.pattern + target)
            yield _told(kind, "stated", words,
                        f"{label}[ \t]+{verb}[ \t]+{_cased(SOURCE)}[ \t]+"
                        f"{_SIGN_IN_FIELD}{{{MIN_DISTINCT},}}{target}{value}")


_LINE: Final = r"(?<![^\r\n])"
_SPACE: Final = "[ \t]*"
_EOL: Final = (
    rf"(?:(?![\r\n])[{_in_class(_STOPS + _CLOSERS)}{CLASSES['space']}])*(?=[\r\n]|(?![\s\S]))")
"""A field belongs to one line. Indentation does not carry it to another."""


_FIELD_WORDS: Final = tuple(dict.fromkeys(
    word for language in (ENGLISH, *LANGUAGES.values()) for word in language.passwords))
_FIELD_LABEL: Final = _any_of(_FIELD_WORDS, "[ \t]+")
_SIGN_IN_FIELD: Final = "[A-Za-z0-9!#$%&*+.?@^_~/-]"
_NUMBERED: Final = f"{_FIELD_LABEL}[0-9]+"


def _mixed_field(sign: str) -> str:
    return (f"(?={sign}{{{MIN_DISTINCT}}})(?:(?={sign}*[0-9]{{3}})"
            f"|(?={sign}*[A-Z])(?={sign}*[0-9]{{2}}))([A-Za-z]{sign}*)")


_MIXED_FIELD: Final = _mixed_field(_SIGN_IN_FIELD)
_FIELD_VALUE: Final = re.compile(f"(?!{_NUMBERED}(?!{_SIGN_IN_FIELD})){_MIXED_FIELD}")
_BARE_FIELD: Final = rf"(?!{_NUMBERED}{_EOL}){_MIXED_FIELD}(?<!\.)"
_LINE_VALUE: Final = _BARE_FIELD + _EOL
"""The run sets the minimum length. Its final stops stay outside an unquoted line value."""
_EARLIER_FIELD: Final = re.compile(rf"\n{_SPACE}{_LINE_VALUE}\r?\n")
_AFTER_OWNER: Final = re.compile(rf"{_CONTACT}[ \t]+[^ \t\r\n]+[ \t]+[^ \t\r\n]")
_AMOUNT: Final = re.compile("[0-9]+")
_COLUMNS: Final = ("|", "\t", ",")
_CSV_CELL: Final = re.compile(
    rf'(?:{_SPACE}"(?:[^"\r\n]|"")*"(?!")(?:[ \t\r]*(?=,)|{_EOL}\r?(?![\s\S]))'
    r'|[^,"\n]*(?=,|(?![\s\S])))')
_CSV_SIGNS: Final = _SIGN_IN_FIELD.replace("[", '[ ",')
_CSV_VALUE: Final = re.compile(f"(?!{_NUMBERED}(?!{_CSV_SIGNS})){_mixed_field(_CSV_SIGNS)}")
_QUOTED_CELL: Final = r""""((?:[^"\r\n]|"")+)"(?!")|'([^'\r\n]+)'"""
_CELL: Final = re.compile(
    rf"{_SPACE}(?:{_QUOTED_CELL}|"
    r"""(?!\[[A-Za-z_]+\][ \t\r]*(?![\s\S]))([^ \t\r\n"']+))[ \t\r]*""")
_LAST_CELL: Final = re.compile(rf"{_SPACE}(?:{_QUOTED_CELL}|{_BARE_FIELD}){_EOL}\r?")
_DIVIDER: Final = re.compile(r"[ \t]*:?-+:?[ \t\r]*")
"""A ruler under the heading gives the column a place even for a plain word."""


def _fields() -> Iterator[Form]:
    """A quoted password in prose, or the contents of a complete field.

    A missing separator needs the bounds of a record. A list of names and a version
    look like such a record too. Require a mixed run with a group of digits, longer
    without a capital, and exclude a numbered label.
    """
    sign = "[A-Za-z0-9!#$%&*+.?@^_~-]"
    quoted = f"{_mixed(sign)}[A-Za-z0-9]{sign}{{{MIN_DISTINCT - 1},}}"
    predicates: list[str] = []
    for language in (ENGLISH, *LANGUAGES.values()):
        yield _told("password", "stated", language.passwords,
                    f"{_label(language, language.passwords)}{_SPACE}"
                    f"{_OPEN_QUOTE}({quoted}){_CLOSE_QUOTE}")
        links = [link for link in (*language.copulas, *language.tenses) if link.isalpha()]
        if links:
            gap = _SPACE if language.script == "unspaced" else "[ \t]+"
            owner = f"(?:{_any_of(DETERMINERS, ' ')}{gap})?" if language is ENGLISH else ""
            predicates.append(f"{gap}{_any_of(links, ' ')}{gap}{owner}"
                              f"{_label(language, language.passwords)}")

    # A complete predicate can put the label last.
    begin = rf"(?:(?<![^\r\n\u3002\uff01]){_SPACE}|(?<=[.!])[ \t]+)"
    yield _told("password", "stated", _FIELD_WORDS,
                f"{begin}(?:{_QUOTED}|{_FIELD_VALUE.pattern})(?:{'|'.join(predicates)})!?{_EOL}")

    words, label, value = _FIELD_WORDS, _FIELD_LABEL, _FIELD_VALUE.pattern
    heading = rf"""(?<![\s\S]){_SPACE}["']?{label}["']?[ \t\r]*(?![\s\S])"""
    yield Form("password", "secret", "loose", heading, "label", "column", labels=words)
    line = _LINE + _SPACE
    gap = f"(?:[ \t]+|{_SPACE}(?:->|=>|[-\u2013\u2014\u2192]|\\r?\\n){_SPACE})"
    yield _told("password", "loose", words, f"{line}{label}{gap}{_LINE_VALUE}")
    bar = rf"{_SPACE}\|{_SPACE}"
    yield _told("password", "loose", words,
                rf"{line}\|{_SPACE}{label}{bar}{value}{_SPACE}\|{_EOL}")
    # Only a whole pair. Commas in prose and the next member of a longer list say nothing.
    pair = rf"""\[{_SPACE}['"]{label}['"]{_SPACE},{_SPACE}['"]{value}['"]{_SPACE}\]"""
    yield _told("password", "loose", words, pair)
    yield _told("password", "stated", words,
                rf"<{label}>{_SPACE}([^<> \t\r\n]+){_SPACE}</{label}>")

    # A translation often repeats the label. A short word can name the field's type.
    name = _any_of(LOOSE_PASSWORDS, _EITHER_DASH)
    char = r"""[^"'\r\n]"""
    plain = rf"""(?!{char}{{0,2048}}{name}){char}{{{MIN_DISTINCT},2048}}"""
    yield _told("credential", "loose", LOOSE_PASSWORDS,
                rf"""["']{_NAME}_{name}["']{_SPACE}:{_SPACE}["']({plain}|[0-9]{{4,}})["']""")


def _worded() -> Iterator[Form]:
    """Values as the other languages state them (``core.privacy_words``)."""
    for language in LANGUAGES.values():
        label, gap = _label(language, language.passwords), _gap(language)
        colon = f"{_CLOSED}[{_S}]*{_COLON}"
        own = _value(language, language.value)
        patterns = [label + gap + colon + _NEAR + _direct(language, colon=True)]
        if language.tenses:
            yield from _linked(language, language.passwords, "password")
        if language.copulas:
            before = _gap(language, clause=True)
            said = _direct(language) if language.value == "any" else own
            patterns.append(f"{label}{before}{_separator(language)}[{_S}]*{said}")
        if language.shaped:
            key = _label(language, language.shaped)
            patterns.append(f"{key}{colon}{_NEAR}(?:{_OPEN_QUOTE}{_TYPED_RUN}|{_TYPED_RUN})")
            patterns.append(f"{key}{_separator(language, clause=True)}[{_S}]*{_OPEN_QUOTE}?"
                            f"{_KEY_RUN}")
        if language.closings:
            patterns.append(f"{label}[{_S}]+{own}[{_S}]*"
                            f"{_any_of(language.closings, f'[{_S}]+')}(?![{_W}])")
        if language.bare:
            patterns.append(f"{label}[{_S}]+{own}")
        for pattern in patterns:
            yield _told("password", "stated", (*language.passwords, *language.shaped), pattern)
        if language.codes:
            # Words between a label and its code need a separator after them; without one the
            # code follows its label directly ("código de verificación 482913").
            stated = f"[{_S}]*{_COLON}"
            if language.copulas:
                stated = f"(?:{_separator(language, clause=True)}|{stated})"
            yield _told("verification_code", "stated", language.codes,
                        f"{_label(language, language.codes)}(?:{gap}{_CLOSED_CODE}{stated}{_AROUND}"
                        f"|{_OPENED})([{_D}]{{4,10}})(?![{_D}])")


_CARD: Final = ("(?!0|1|2[01]|97[89][0-9]{10}(?![0-9]))"
                "(?:[0-9]{4}(?:[ -]?[0-9]{4}){2,3}(?:[ -]?[0-9]{1,3})?"
                "|[0-9]{4}[ -][0-9]{6}[ -][0-9]{4,5}|[0-9]{6}[ -][0-9]{7,13})(?!-?[0-9])")
"""A card number as it is printed: in groups of four, of four and six, of six and the rest, or
in one piece. None begins as a year or a time in milliseconds does, or is the number of a book."""


def _numbers() -> Iterator[Form]:
    """ID and card numbers, and a long random token: a value by its shape alone."""
    yield Form("id_number", "secret", "number",
               "(?<![0-9-])(?!000|666|9[0-9][0-9])[0-9]{3}-(?!00)[0-9]{2}-(?!0000)[0-9]{4}"
               "(?![0-9-])", "digits")
    yield Form("card_number", "secret", "number", f"(?<![0-9-])(?=({_CARD}))[0-9]+", "digits",
               "luhn")
    yield Form("id_number", "secret", "number",
               "(?<![0-9A-Za-z])[0-9]{17}[0-9Xx](?![0-9A-Za-z])", "digits", "prc_id")
    yield Form("token", "secret", "token",
               r"(?<![A-Za-z0-9+\/_=-])[A-Za-z0-9+\/_=-]{40,}", None, "random")


def _contacts() -> Iterator[Form]:
    """Email addresses and phone numbers, in this order (`_digits`).

    The phone numbers are narrow, to leave identifiers, digests and timestamps alone: an
    international number (``+``), a separated local number (three groups, or an area code in
    parentheses), a landline with a leading-zero area code (``010-12345678``), a North American
    number with its leading 1 (``1-800-555-0199``), an 11-digit mainland China mobile number;
    every one of at least eight digits. A bare run of digits is none otherwise, and neither is
    a group of a longer run of groups (a card number, an address, a version): the group before
    or after it disqualifies the match. A number right behind another one is a number of its
    own when its ``+`` or ``(`` begins it, or when two local numbers each have their own
    three, three and four digits joined by dots or hyphens.

    A contact is no part of a longer word: an ASCII letter, an underscore or a digit of any
    script beside a match makes it part of an identifier or a longer number. A letter of
    another script does not: Chinese, Japanese and Thai write no space there, and Korean and
    Cyrillic text joins its words to a number. Nor does what follows say what a number is. An
    11-digit number before the word for yuan is found, because the same character also starts
    the word for New Year's Day: reading it as an amount would show a contact, and reading it
    as a contact hides an amount of thirteen billion.
    """
    yield Form("email", "email", "contact",
               r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
               f"(?![A-Za-z_{_D}-])", ("@",), before=f"(?<![A-Za-z_.+%{_D}-])")
    digit = f"[{_D}]"
    end = rf"(?![A-Za-z_\/:{_D}-]|[ .-]{digit})"
    area = f"0{digit}{{2,3}}"
    local = (f"(?:{digit}{{3}}[.-]{digit}{{3}}[.-]{digit}{{4}}"
             f"|{area}[.-](?:{digit}{{7,8}}|{digit}{{3,4}}[.-]{digit}{{4}}))")
    yield Form(
        "phone", "phone", "contact",
        f"(?:{local}(?= {local}{end})|"
        rf"(?:\+{digit}{{1,3}}(?:[ .-]?(?:\({digit}{{1,4}}\)|\((?!{digit}{{1,4}}\)){digit}{{1,4}}"
        rf"|{digit}{{1,4}}\)?)){{2,5}}"  # international
        rf"|\({digit}{{2,4}}\)[ .-]?{digit}{{3,4}}[ .-]?{digit}{{3,4}}"  # (area) local
        f"|{digit}{{3,4}}[ .-]{digit}{{3,4}}[ .-]{digit}{{3,4}}"  # separated groups
        f"|{area}[ .-]{digit}{{7,8}}"  # area code
        f"|1[3-9]{digit}{{9}}"  # mainland China mobile
        f"|1[ .-]{digit}{{3}}[ .-]{digit}{{3}}[ .-]{digit}{{4}}"  # North America
        f"){end})", "digits", "digits8",
        before=rf"(?<![A-Za-z_+\/.:{_D}-])(?<!{digit}[ .-])")


FORMS: Final = (*_keys(), *_labelled(), *_fields(), *_worded(), *_numbers(), *_contacts())
"""Every form, in the order it is looked for."""


def _full(pattern: str, classes: Mapping[str, str] = CLASSES) -> str:
    """``pattern`` with each ``{{name}}`` replaced by the class of that name."""
    for name, body in classes.items():
        pattern = pattern.replace("{{" + name + "}}", body)
    return pattern


def _small(text: str) -> str:
    """``text`` in small letters, each case of i, s and k (`_CASES`) one letter."""
    return text.lower().replace("i\u0307", "i").replace("\u0131", "i").replace("\u017f", "s")


type _Words = tuple[tuple[str, list[str]], ...]


def _in_words(labels: Iterable[str]) -> _Words:
    """Each label, composed and decomposed as the forms read it, as its longest word and all of
    its words."""
    return tuple((max(label.split(), key=len), label.split()) for label in dict.fromkeys(
        _small(unicodedata.normalize(form, word)) for word in labels for form in ("NFC", "NFD")))


def _in_text(labels: _Words, small: str) -> bool:
    """Whether a text in small letters holds all words of one of ``labels``."""
    for longest, parts in labels:
        if longest in small and (len(parts) == 1 or all(part in small for part in parts)):
            return True
    return False


class _Read(NamedTuple):
    """A form ready to search with: its pattern, its pattern after another value, and the
    words of its labels."""

    form: Form
    pattern: re.Pattern[str]
    behind: re.Pattern[str] | None
    labels: _Words


def _reads(step: str, classes: Mapping[str, str] = CLASSES) -> tuple[_Read, ...]:
    return tuple(_Read(form, re.compile(_full(form.before + form.pattern, classes)),
                       re.compile(_full(form.pattern, classes)) if form.before else None,
                       _in_words(form.labels))
                 for form in FORMS if form.step == step)


class _Digits(NamedTuple):
    """What asks at every character of a text whether it is a digit.

    Attributes:
        enough: Matches a text of as many digits as the shortest number has, a phone number.
        email: The form of an email address.
        phone: The form of a phone number.
    """

    enough: re.Pattern[str]
    email: tuple[_Read, ...]
    phone: tuple[_Read, ...]


def _digits(digit: str) -> _Digits:
    classes = {**CLASSES, "digit": digit}
    email, phone = _reads("contact", classes)
    return _Digits(re.compile(f"(?:[^{digit}]*[{digit}]){{8}}"), (email,), (phone,))


_STATED: Final = _reads("stated")
_VALUES: Final = (*_STATED, *_reads("loose"))
_UNLABELLED: Final = tuple(read for read in _STATED if not read.form.labels)
_NUMBERS: Final = _reads("number")
_TOKENS: Final = _reads("token")
_ALL_DIGITS: Final = _digits(CLASSES["digit"])
_FIRST_DIGITS: Final = _digits(CLASSES["digit"][:CLASSES["digit"].index("\U000104a0")])
"""Without the digits beyond the first 65,536 characters, which each cost a comparison at every
character that is no digit: for the texts without such a character, nearly all."""
_BEYOND: Final = re.compile("[\U00010000-\U0010ffff]")
MARKER: Final = re.compile(_MARKER)
"""What stands in a text where a value was: what the service writes there, a masked run, a
placeholder of a provider request, and what other tools write."""
SECRET_MARK: Final = re.compile("|".join((
    *map(_cased, (MARKS["secret"], *OTHER_MARKS)), _KIND_MARKED)))
"""The marks of a stored text that stand where a secret was, or may: not those of a contact, of
a withheld passage or of a cut."""
_STOOD: Final = re.compile(_full(f"[{_SECRET}{_CONTACT}]+|{_BEGUN}"))
_SPACES: Final = re.compile(_full(f"[{_S}]+"))
_WITHIN: Final = re.compile("(?<=[A-Za-z0-9_])")
"""A place within a word."""


def _digits_of(text: str) -> _Digits:
    return _FIRST_DIGITS if text.isascii() or not _BEYOND.search(text) else _ALL_DIGITS


# Labels -------------------------------------------------------------------------------------
def _fold(text: str) -> str:
    """``text`` as labels are looked for in it: `folded`, and the dotless i, which the forms
    read as a case of i, as i."""
    return folded(text).replace("\u0131", "i")


_WORDED_LABELS: Final = tuple(dict.fromkeys(
    word for language in LANGUAGES.values()
    for word in (*language.passwords, *language.shaped, *language.codes)))
_LABEL_OF_LANGUAGE: Final = re.compile(_full("|".join(
    f"[{_S}]+".join(map(_literal, label.split()))
    for label in sorted(map(_fold, _WORDED_LABELS), key=lambda label: -len(label)))))
_BEGINNING_LABELS: Final = (
    SCHEME, *(word for words in LABELS.values() for word in words), *CODE_LABELS,
    *CHECK_NUMBER_LABELS, *SHAPED_LABELS)
"""The labels whose forms ask for them at the beginning of a word."""
_BEGINNING: Final = _NAMED + _any_of(_BEGINNING_LABELS, _EITHER_DASH)
_LABEL_OF_ENGLISH: Final = re.compile(
    _any_of((*_BEGINNING_LABELS, *LOOSE_LABELS, *TYPED_SCHEMES), _EITHER_DASH))


_LABELS: Final = _in_words((*_WORDED_LABELS, *LOOSE_LABELS))
_ASCII_LABELS: Final = tuple(pair for pair in _LABELS if pair[0].isascii())
_BEGINNINGS: Final = _in_words(_BEGINNING_LABELS)
_BEGINS: Final = re.compile(_BEGINNING)


def _holds_label(text: str) -> bool:
    """Whether ``text`` holds a label, or at least all of its words: without one no form of a
    label is tried. "mapping" and "hotplug" hold none of the short ones (`_BEGINNING_LABELS`)."""
    small = _small(text)
    return _in_text(_ASCII_LABELS if small.isascii() else _LABELS, small) or (
        _in_text(_BEGINNINGS, small) and _BEGINS.search(text) is not None)


def is_label(word: str) -> bool:
    """Whether ``word`` is a label, or holds one of the other languages, as a compound does
    (``Bankpasswort``). A label of English stands in names too (``Secret-Garden``), so it makes
    no longer word a label."""
    word = _fold(word)
    return (_LABEL_OF_LANGUAGE.search(word) or _LABEL_OF_ENGLISH.fullmatch(word)) is not None


# Values -------------------------------------------------------------------------------------
MIN_VALUE_CHARS: Final = 4
"""The fewest characters that are a value of their own."""
_WHITE: Final = re.sub(r"(.)-(.)", lambda ends: "".join(
    map(chr, range(ord(ends[1]), ord(ends[2]) + 1))), CLASSES["space"], flags=re.DOTALL)
"""The characters of the class ``space``."""


def normalize_value(text: str) -> str:
    """A value's comparable form: composed, outer quotes, brackets and Markdown marks
    (`` ` ``, ``*``, ``_``, ``~``) and trailing sentence punctuation removed ("hunter22.",
    "hunter22," and "**hunter22**" are one value)."""
    return _bared(unicodedata.normalize("NFC", text))


def _bared(value: str) -> str:
    value = value.strip(_WHITE)
    return value.lstrip(_EDGES).rstrip(_EDGES + _TRAILING)


_OWN: Final = re.compile("[^" + CLASSES["space"] + _in_class(_EDGES + _TRAILING) + "]")
"""A character that a value's comparable form keeps wherever it stands."""
_LONG_ENOUGH: Final = 64
"""More characters than this are enough for a value however many of them compose to one. A long
run of combining marks is so never composed, which takes a time by the square of its length."""


_HEX: Final = re.compile("[0-9a-fA-F]+")
_JOINED_WORDS: Final = re.compile(r"^(?:[A-Za-z]+|[0-9]+)(?:[-_](?:[A-Za-z]+|[0-9]+))+(?![\s\S])")
"""A name built of words and numbers. No piece mixes letters with digits."""
_KINDS_OF_SIGN: Final = tuple(map(re.compile, ("[a-z]", "[A-Z]", "[0-9]")))


VALUE_RUN: Final = re.compile(
    "[^" + CLASSES["space"] + "\x00\"'\uff0c\u3002,;\uff1b\uff1a\u3001\uff08\uff09"
    "\u300c\u300d()\\[\\]{}<>]+")
VALUE_WORD: Final = re.compile("[^" + CLASSES["space"] + "\x00\"'\uff0c\u3002,;\uff1b]+")
"""A word as a labeled value reads it: only whitespace, quotes, commas, semicolons and the
full-width comma, stop and semicolon end it, so a value holding brackets (``k{9}Lm2#xQ``)
is one word."""
HAN_FREE: Final = re.compile(r"[^\u2e80-\u2fdf\u3005\u3007\u3021-\u3029\u3038-\u303b"
                              r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
                              r"\uf900-\ufaff𠀀-𱍏]+")


def candidate_tokens(text: str) -> list[tuple[int, int]]:
    """The code point spans of the tokens of ``text`` that may be a value.

    A token is a maximal run of characters other than whitespace, quotes and listed
    delimiters (brackets among them), or a whole word (`VALUE_WORD`: brackets inside); within
    either also each maximal segment without Han, Kana or Hangul, and the part after its
    last ``=`` or ``:`` (``pwd=hunter22``, a Han label run into its value).
    """
    found: set[tuple[int, int]] = set()
    for run in (*VALUE_RUN.finditer(text), *VALUE_WORD.finditer(text)):
        found.add((run.start(), run.end()))
        piece = run.group(0)
        for segment in HAN_FREE.finditer(piece):
            found.add((run.start() + segment.start(), run.start() + segment.end()))
        cut = max(piece.rfind("="), piece.rfind(":"))
        if cut >= 0 and len(piece) - cut - 1 >= MIN_VALUE_CHARS:
            found.add((run.start() + cut + 1, run.end()))
    return sorted(found)


_COMPOSE_UP_TO: Final = 2048
MIN_DIGIT_VALUE: Final = 12
"""The fewest digits of a number that does."""
_DISTINCT: Final = (rf"^(?=[\s\S]{{{MIN_DISTINCT}}})(?=[^{_D}]*[{_D}])"
                    rf"(?:[{_D}]*[^{_D}]|[0-9]{{{MIN_DIGIT_VALUE}}}(?![\s\S]))")
_DISTINCT_VALUE: Final = re.compile(_full(_DISTINCT))


def is_digit_value(value: str) -> bool:
    """Whether a number is long enough to stand on its own."""
    return len(value) >= MIN_DIGIT_VALUE and value.isascii() and value.isdigit()


def is_distinct(value: str) -> bool:
    """A value with a digit, long enough to count without its label."""
    return _DISTINCT_VALUE.match(value) is not None


_SIGNED: Final = re.compile(_full(f"(?<!{_BARE}){_NO_DATE}{_SHAPED}"))
_TYPED_SIGNED: Final = re.compile(_full(f"(?<!{_TYPED}){_TYPED_SHAPE}"))
_UNSPACED: Final = re.compile(_full(f"(?![{_W}])[{_L}]"))
"""A letter of a script that writes no space between its words."""


def has_sign(value: str) -> bool:
    """Whether a run of ``value`` has the shape by which a clause tells a value (`_SHAPED`): a
    digit, a symbol or a change of case. A word, words joined by hyphens and a date have none."""
    value = unicodedata.normalize("NFC", value)
    shape = _TYPED_SIGNED if _UNSPACED.search(value) else _SIGNED
    return shape.search(value) is not None


_LEAST_CARD: Final = 13
"""The digits of the shortest card number."""


def _luhn(digits: str) -> bool:
    total = 0
    for position, digit in enumerate(reversed(digits)):
        value = int(digit) * (1 + position % 2)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _prc_id(number: str) -> bool:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(digit) * weight for digit, weight in zip(number[:17], weights, strict=True))
    return "10X98765432"[total % 11] == number[17].upper()


def _random(value: str) -> bool:
    """Whether a run of characters reads as a random one: letters of both cases and digits,
    with an entropy of more than 4.5 bits a character."""
    if _HEX.fullmatch(value) or not all(sign.search(value) for sign in _KINDS_OF_SIGN):
        return False
    if _JOINED_WORDS.match(value):
        return False
    shares = [value.count(sign) / len(value) for sign in set(value)]
    return -math.fsum(share * math.log2(share) for share in shares) > 4.5


def _variable(value: str, *, bare: bool) -> bool:
    """A quoted reference fills its quotes. A bare one may end a sentence."""
    if bare:
        return _BARE_VARIABLE.match(value) is not None
    return _VARIABLE.fullmatch(value) is not None


def _passes(check: Check | None, text: str, label: int, start: int, end: int, *, bare: bool,
            ) -> bool:
    """Whether what a pattern matched, ``text[start:end]``, is a value.

    ``value``, after a label: no variable or unquoted expression, nor, without
    quotation marks (``bare``), the first word of ordinary text: a plain word (fewer than 8
    ASCII letters, no capital after the first) that more words follow (spaces or tabs, then an
    ASCII letter): "password: what do I use". A word that ends the text or sentence is a value
    whatever it is ("password: kitten", "my password is long"), and so is one shaped like a
    secret that words follow ("my password is hunter2 for the gym").
    """
    if check is None:
        return True
    value = text[start:end]
    if check == "value":
        if "\n" in text[label:start] and _EARLIER_FIELD.search(text, label, start):
            return False
        if _variable(value, bare=bare):
            return False
        if not bare:
            return True
        # A bare amount after more words belongs to the next clause.
        if _AMOUNT.fullmatch(value) and _AFTER_OWNER.search(text, label, start):
            return False
        if _PROSE.match(text, start):
            return False
        if _ANNOTATION.match(text, start) and _TYPED_LABEL.search(text, label, start):
            return False
        if _EXPRESSION.match(text, start):
            return not _BINDING.search(text, max(0, start - 32), start)
        return not (_SHELL_OR_CALL.match(text, start)
                    and _ASSIGN.search(text, max(0, start - 32), start))
    if check == "prc_id":
        return _prc_id(value)
    if check == "random":
        return _random(value)
    return _ALL_DIGITS.enough.match(value) is not None


def _end(check: Check | None, text: str, match: re.Match[str], start: int, end: int) -> int:
    """Where the value ends that a pattern matched as ``text[start:end]``; ``start`` when it is
    none (`_passes`).

    What stands behind a card number, its expiry or its check number, reads as more groups of
    it. So the last group is left out until the check digit is right. A value without quotation
    marks (``bare``) does not hold the full stop of its sentence.
    """
    bare = match.lastindex == 2
    if check == "luhn":
        while len(digits := text[start:end].replace(" ", "").replace("-", "")) >= _LEAST_CARD:
            if _luhn(digits):
                return end
            end = max(text.rfind(" ", start, end), start)
        return start
    if not _passes(check, text, match.start(), start, end, bare=bare):
        return start
    if check == "value" and bare and end > start + 1 and text[end - 1] in ".。":
        return end - 1
    return end


# Reading a text -----------------------------------------------------------------------------
class Found(NamedTuple):
    """One value of a text: its kind, what it is hidden as, and where it stands."""

    kind: str
    group: Group
    start: int
    end: int


class Stated(NamedTuple):
    """One value a text states: where it stands, and where the whole form does that states it,
    label and separator included."""

    kind: str
    start: int
    end: int
    form_start: int
    form_end: int


class _Hit(NamedTuple):
    form: Form
    start: int
    end: int
    form_start: int
    form_end: int


def _holds(text: str, needs: Needs) -> bool:
    if isinstance(needs, tuple):
        return any(map(text.__contains__, needs))
    return _holds_label(text) if needs == "label" else bool(_digits_of(text).enough.match(text))


def _next(read: _Read, text: str, match: re.Match[str]) -> re.Match[str] | None:
    """The value of the same form right behind ``match``, or one space behind it."""
    if read.behind is None:
        return None
    end = match.end()
    return read.behind.match(text, end) or (
        read.behind.match(text, end + 1) if text.startswith(" ", end) else None)


def _cells(line: str, separator: str) -> list[str]:
    """Keep quoted commas inside their cells and preserve the original offsets."""
    if separator != "," or '"' not in line:
        return line.split(separator)
    cells: list[str] = []
    at = 0
    while at <= len(line):
        match = _CSV_CELL.match(line, at)
        if match is None:
            return line.split(separator)
        cells.append(match[0])
        at = match.end() + 1
    return cells


def _columns(read: _Read, text: str) -> Iterator[_Hit]:
    """A password column in consecutive rows of the same width.

    An unruled row needs a distinctive value. Each row takes one line. Offsets
    refer to the original lines, including any quotes or carriage returns.
    """
    if "\n" not in text:
        return
    for separator in _COLUMNS:
        if separator not in text:
            continue
        offset = width = 0
        columns: set[int] = set()
        ruled = False
        for line in text.split("\n"):
            cursor, offset = offset, offset + len(line) + 1
            cells = _cells(line, separator)
            if len(cells) != width or len(cells) < 2:
                columns.clear()
            if len(cells) < 2:
                continue
            if not columns:
                # A label beside a value on the same row is not a column heading.
                if _SECRET in line or any(_FIELD_VALUE.fullmatch(s.strip(" \t\r")) for s in cells):
                    continue
                columns = {i for i, raw in enumerate(cells) if read.pattern.fullmatch(raw)}
                width, ruled = len(cells), False
                continue
            if separator == "|" and "-" in line and all(
                    _DIVIDER.fullmatch(s) for s in cells if s.strip(" \t\r")):
                ruled = True
                continue
            for index, raw in enumerate(cells):
                at, cursor = cursor, cursor + len(raw) + 1
                if index not in columns:
                    continue
                last = not ruled and index == width - 1
                cell = _LAST_CELL if last else _CELL
                if not (match := cell.fullmatch(raw)):
                    continue
                group = match.lastindex or 0
                value = match[group]
                bare = group == 3
                shape = _CSV_VALUE if separator == "," and group == 1 else _FIELD_VALUE
                if not ruled and not (last and bare) and not shape.fullmatch(value):
                    continue
                if _variable(value, bare=bare) or bare and _EXPRESSION.match(value):
                    continue
                start, end = at + match.start(group), at + match.end(group)
                yield _Hit(read.form, start, end, start, end)


def _hits(reads: Iterable[_Read], text: str) -> Iterator[_Hit]:
    """What the forms find in ``text``, form by form."""
    held: dict[Needs | None, bool] = {None: True}
    if reads is _VALUES or reads is _STATED:
        if _holds_label(text):
            held["label"] = True
        else:
            reads = _UNLABELLED
    told: dict[tuple[str, ...], bool] = {}
    labels: list[tuple[Form, re.Pattern[str]]] = []
    ends: set[int] = set()
    small = ""
    for read in reads:
        form, needs = read.form, read.form.needs
        if (holds := held.get(needs)) is None:
            holds = held[needs] = _holds(text, needs) if needs is not None else True
        if holds and form.labels and (holds := told.get(form.labels)) is None:
            small = small or _small(text)
            holds = told[form.labels] = _in_text(read.labels, small)
        if holds and form.check == "column":
            yield from _columns(read, text)
            continue
        if holds and form.labels and read.behind is not None:
            labels.append((form, read.behind))
        match = read.pattern.search(text) if holds else None
        while match is not None:
            start, end = match.span(match.lastindex or 0)
            end = _end(form.check, text, match, start, end)
            if end > start:
                yield _Hit(form, start, end, *match.span())
                if form.labels and end == match.end():
                    ends.add(end)
            behind = None if form.labels else _next(read, text, match)
            match = behind or read.pattern.search(text, max(end, match.end()))
    # A touching label can use any separator or language. Visit each boundary once.
    pending = list(ends)
    while pending:
        at = pending.pop()
        if at == len(text) or text[at].isspace():
            continue
        for form, pattern in labels:
            if (match := pattern.match(text, at)) is None:
                continue
            start, stop = match.span(match.lastindex or 0)
            end = _end(form.check, text, match, start, stop)
            if end > start and end not in ends:
                yield _Hit(form, start, end, *match.span())
                ends.add(end)
                if end == match.end():
                    pending.append(end)


def _read_from(text: str) -> str:
    """``text`` as the forms read it: blank where a mark stands. A blank of its own is an
    ordinary character."""
    text = text.replace(_SECRET, "\ufffd").replace(_CONTACT, "\ufffd")
    if "[" not in text and MASK not in text:
        return text
    return MARKER.sub(lambda mark: (_CONTACT if mark[1] else _SECRET) * len(mark[0]), text)


def _pieces(text: str, least: int = MIN_VALUE_CHARS,
            ) -> Callable[[int, int], Iterable[tuple[int, int]]]:
    """What gives the pieces of a value of ``text`` (`_read_from`) outside the marks in it.

    A value that begins with a mark was taken out before: nothing of it is left, also where the
    sentence goes on without a space, as Chinese does. It begins with one when fewer than
    ``least`` characters stand before the mark, quotation marks, brackets and Markdown marks
    not counted. Any other value keeps its pieces of that length outside the marks. What
    reads as a mark only begun (`_BEGUN`) right after a character of the value is the value's
    own ("Tiger77[s]").
    """
    stood = [mark.span() for mark in _STOOD.finditer(text)] if (
        "[" in text or _SECRET in text or _CONTACT in text) else []
    if not stood:
        return lambda start, end: ((start, end),)
    lows, highs = zip(*stood, strict=True)

    def enough(start: int, end: int) -> bool:
        value = text[start:end]
        if len(value) > _LONG_ENOUGH:
            value = _bared(value)
        return len(value) > _LONG_ENOUGH or len(normalize_value(value)) >= least

    def pieces(start: int, end: int) -> list[tuple[int, int]]:
        inside = stood[bisect_right(highs, start):bisect_left(lows, end)]
        if inside:
            own = _OWN.search(text, start, end)
            inside = [mark for mark in inside if (
                text.startswith((_SECRET, _CONTACT), mark[0]) or own is None
                or own.start() >= mark[0] or text[mark[0] - 1] in _WHITE)]
        if not inside:
            return [(start, end)]
        starts = (start, *(high for _, high in inside))
        ends = (*(low for low, _ in inside), end)
        return [piece for piece in zip(starts, ends, strict=True) if enough(*piece)
                ] if enough(start, ends[0]) else []

    return pieces


def placeholder(group: Group, number: int) -> str:
    """What stands for a value of ``group`` in a provider request."""
    return f"{PLACEHOLDERS[group]}{number}]"


def placeholders(*groups: Group) -> re.Pattern[str]:
    """What finds the placeholders of ``groups`` as they are written (`placeholder`)."""
    begins = "|".join(_literal(PLACEHOLDERS[group]) for group in groups)
    return re.compile(rf"(?:{begins})[0-9]+\]")


def without_marks(text: str, spans: Sequence[tuple[str, int, int]],
                  ) -> Sequence[tuple[str, int, int]]:
    """Values found in ``text`` another way, as (kind, start, end), each without the marks
    inside it (`_pieces`)."""
    if not spans or "[" not in text and MASK not in text:
        return spans
    pieces = _pieces(_read_from(text))
    return [(kind, *piece) for kind, start, end in spans for piece in pieces(start, end)]


def _merged(found: Iterable[Found]) -> list[Found]:
    """``found`` in order, secrets that overlap or touch made one, which the first kind names.
    Contacts never overlap, and two that touch are two."""
    merged: list[Found] = []
    for one in sorted(found, key=lambda one: (one.start, -one.end)):
        if (merged and one.group == merged[-1].group == "secret"
                and one.start <= merged[-1].end):
            merged[-1] = merged[-1]._replace(end=max(merged[-1].end, one.end))
        else:
            merged.append(one)
    return merged


def written(text: str, found: Iterable[Found], mark: Callable[[Found], str]) -> str:
    """``text`` with ``mark`` of each value in the place of the value; ``found`` are apart and
    in order, as `find` gives them."""
    out: list[str] = []
    cursor = 0
    for one in found:
        out.extend((text[cursor:one.start], mark(one)))
        cursor = one.end
    out.append(text[cursor:])
    return "".join(out)


def _blanked(text: str, found: Iterable[Found]) -> str:
    return written(text, found, lambda one: _BLANKS[one.group] * (one.end - one.start))


def _found(reads: Iterable[_Read], text: str) -> list[Found]:
    return [Found(hit.form.kind, hit.form.group, hit.start, hit.end)
            for hit in _hits(reads, text)]


def _values(text: str) -> list[Found]:
    """The keys and the labelled values of ``text`` (`_read_from`)."""
    known: set[int] = set()
    hits: list[_Hit] = []
    for hit in _hits(_VALUES, text):
        if hit.form.check is None:
            known.add(hit.start)
        if hit.form.step != "loose" or hit.start not in known:
            hits.append(hit)
    if not hits:
        return []
    pieces = _pieces(text)
    return _merged(Found(hit.form.kind, hit.form.group, *piece)
                   for hit in hits for piece in pieces(hit.start, hit.end))


def _copies(text: str, found: list[Found]) -> list[Found]:
    """Literal copies of distinct secrets, including earlier and overlapping copies."""
    values: dict[str, str] = {}
    for one in found:
        piece = text[one.start:one.end]
        if not is_distinct(piece):
            continue
        for start, end in ((0, len(piece)), *candidate_tokens(piece)):
            raw = _bared(piece[start:end])
            value = normalize_value(raw) if len(raw) <= _COMPOSE_UP_TO else raw
            if is_distinct(value):
                values.setdefault(piece[start:end], one.kind)
                values.setdefault(raw, one.kind)
                values.setdefault(value, one.kind)
    if not values:
        return found
    matcher = Automaton.of([(kind, value) for value, kind in values.items()])
    extra = (Found(kind, "secret", start, end) for start, end, kind in matcher.find(text))
    return _merged([*found, *extra])


def _secrets(text: str) -> list[Found]:
    values = _values(text)
    apart = [one for one in values if not _WITHIN.match(text, one.start)]
    found = _merged([*values, *_found(_NUMBERS, text),
                     *_found(_TOKENS, _blanked(text, apart))])
    if not found:
        return []
    ends = [secret.end for secret in found]
    whole: list[Found] = []
    for phone in _found(_digits_of(text).phone, text):
        first = bisect_right(ends, phone.start)
        if first < len(found) and found[first].start < phone.end:
            whole.append(found[first]._replace(start=phone.start, end=phone.end))
    return _copies(text, _merged([*found, *whole]))


def _contacts_in(text: str) -> list[Found]:
    digits = _digits_of(text)
    emails = _merged(_found(digits.email, text))
    return _merged([*emails, *_found(digits.phone, _blanked(text, emails))])


def _repeated(text: str, read: Callable[[str], list[Found]]) -> list[Found]:
    """What ``read`` finds in ``text``, and then in what is left of it, until it finds nothing
    more, within the bound of `READINGS`: what is taken out can leave the next value readable,
    as two numbers written in one."""
    found: list[Found] = []
    done = 0
    while done < READINGS or done * len(text) < READ_UP_TO:
        more = read(_blanked(text, found))
        if not more:
            break
        found = _merged([*found, *more])
        done += 1
    return found


def secrets(text: str) -> list[Found]:
    """The passwords, keys, tokens, ID and card numbers of ``text``, apart and in order. A
    label and its separator ("password is", "api key:", "Bearer") are no part of a value."""
    return [one for one in find(text) if one.group == "secret"]


def contacts(text: str) -> list[Found]:
    """The email addresses and phone numbers of ``text``, apart and in order."""
    return _repeated(_read_from(text), _contacts_in)


def find(text: str, before: str = "") -> list[Found]:
    """Every value of ``text``, apart and in order, which was said right after ``before``."""
    def both(left: str) -> list[Found]:
        found = _secrets(left)
        return [*found, *_contacts_in(_blanked(left, found))]

    found = _repeated(_read_from(text), both)
    if not before or not _holds_label(before):
        return found
    start = len(before) + 1
    named = [one._replace(start=max(one.start - start, 0), end=one.end - start)
             for one in secrets(f"{before}\n{text}") if one.end > start]
    # A contact of which a secret is a part belongs to it whole, as in step 3.
    return _merged([*named, *(one._replace(group="secret") if any(
        one.start < secret.end and secret.start < one.end for secret in named) else one
        for one in found)])


def stated(text: str) -> list[Stated]:
    """The values ``text`` states by a key of a known form or a strict label, in order; two may
    overlap. Of a value with a mark inside it every piece counts, however short, as a whole
    value of that length does: something of it is still said."""
    text = _read_from(text)
    hits = list(_hits(_STATED, text))
    pieces = _pieces(text, 1) if hits else None
    return [] if pieces is None else sorted(
        {Stated(hit.form.kind, *piece, hit.form_start, hit.form_end)
         for hit in hits for piece in pieces(hit.start, hit.end)},
        key=lambda one: (one.start, one.end, one.kind, one.form_start, one.form_end))


GROUPS: Final[tuple[Group, ...]] = ("secret", "email", "phone")


def hide(text: str, groups: Collection[Group] = GROUPS, before: str = "",
         ) -> tuple[str, dict[Group, int]]:
    """``text`` with the mark of its group in place of each value of ``groups``, and how many
    of each group were hidden (``before``: as `find`'s). A mark is no value, so a hidden text is
    hidden unchanged, within the bound of `READINGS`."""
    found = [one for one in (find(text, before) if "secret" in groups else contacts(text))
             if one.group in groups]
    counts = dict.fromkeys(groups, 0)
    for one in found:
        counts[one.group] += 1
    return written(text, found, lambda one: MARKS[one.group]), counts


def only_secret(text: str, before: str = "") -> bool:
    """Whether ``text`` is a secret with too little beside it to be worth saving: it holds a
    private key, or, with every value and mark taken out, fewer than 8 characters. A contact
    makes no text one. ``before``: as `find`'s."""
    found = find(text, before)
    if all(one.group != "secret" for one in found):
        return False
    left = _SPACES.sub("", MARKER.sub("", written(text, found, lambda _one: "")))
    return any(one.kind == "private_key" for one in found) or len(left) < 8


def table() -> dict[str, object]:
    """The rule as data: the marks that are written, the patterns of a mark that stands in a
    text (whole, its first group that of a contact, or only begun where a line ends), what is
    read in place of a value, how far a text is read, the character classes, the labels of
    each language as words, the pattern of the English ones that count at the beginning of a word
    alone, and the forms."""
    return {
        "marks": dict(MARKS),
        "marker": _MARKER,
        "begun": _BEGUN,
        "blanks": dict(_BLANKS),
        "copies": {"distinct": _DISTINCT, "edges": _EDGES, "trailing": _TRAILING,
                   "run": VALUE_RUN.pattern, "word": VALUE_WORD.pattern,
                   "hanFree": HAN_FREE.pattern, "compose": _COMPOSE_UP_TO},
        "readings": READINGS,
        "readUpTo": READ_UP_TO,
        "classes": dict(CLASSES),
        "joinedWords": _JOINED_WORDS.pattern,
        "columns": {"separators": list(_COLUMNS), "cell": _CELL.pattern,
                    "lastCell": _LAST_CELL.pattern, "divider": _DIVIDER.pattern,
                    "value": _FIELD_VALUE.pattern, "csv": _CSV_CELL.pattern,
                    "quoted": _CSV_VALUE.pattern},
        "valueChecks": {"variable": _VARIABLE.pattern, "expression": _EXPRESSION.pattern,
                        "field": _EARLIER_FIELD.pattern, "owner": _AFTER_OWNER.pattern,
                        "bareVariable": _BARE_VARIABLE.pattern,
                        "type": _ANNOTATION.pattern, "typedLabel": _TYPED_LABEL.pattern,
                        "amount": _AMOUNT.pattern,
                        "prose": _PROSE.pattern, "shellOrCall": _SHELL_OR_CALL.pattern,
                        "binding": _BINDING.pattern, "assign": _ASSIGN.pattern},
        "labels": {
            "en": {**{kind: list(words) for kind, words in LABELS.items()},
                   "password": [*LABELS["password"], *SHAPED_LABELS], "scheme": [SCHEME],
                   "verification_code": [*CODE_LABELS, *CHECK_NUMBER_LABELS],
                   "credential": list(LOOSE_LABELS)},
            **{name: {"password": [*language.passwords, *language.shaped],
                      "verification_code": list(language.codes)}
               for name, language in LANGUAGES.items()}},
        "beginning": _BEGINNING,
        "forms": [{"kind": form.kind, "group": form.group, "step": form.step,
                   "before": form.before, "pattern": form.pattern,
                   "needs": list(form.needs) if isinstance(form.needs, tuple) else form.needs,
                   "check": form.check, "labels": list(form.labels)} for form in FORMS],
    }


def table_text() -> str:
    """`table` as the plugins' file holds it, in ASCII."""
    return json.dumps(table(), indent=1) + "\n"


if __name__ == "__main__":
    sys.stdout.write(table_text())
