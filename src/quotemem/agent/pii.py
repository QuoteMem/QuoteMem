"""Email addresses and phone numbers: placeholders toward the providers, and the privacy-data
redactions. What counts as one is written down in ``core.privacy_rule`` (`contacts`).

Every chat message and embedding input leaving the process has its email addresses and
phone numbers replaced by placeholders such as ``[pii-email-1]`` (`Scrubbing`). A chat reply
has each placeholder its request issued restored to its original text before the core reads
it, so a quote that copies a placeholder still matches its source; one that mangles it fails
the core's quote check like any other wrong quote. A contact has one placeholder in all its
spellings (`contact_key`), so the model sees that a message and a memory name the same one; a
quote gets back the spelling that its source has. Embedding inputs are scrubbed without
restoration: stored vectors and query vectors both represent the scrubbed text, so they stay
comparable.

With the privacy-data setting off (``QUOTEMEM_PRIVACY_DATA``, ``agent.privacy``) the same
rule decides what an Add stores and what a read shows: each email address becomes
``[redacted email]`` and each phone number ``[redacted phone]`` (`redact_pii`, `mask_pii`;
`mask_name` for a name or an id that a program chose).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from os.path import commonprefix
from typing import Final

from quotemem.core.privacy_rule import (
    Found,
    contacts,
    hide,
    placeholder,
    placeholders,
    written,
)
from quotemem.core.privacy_words import MARKS, Group

# The signs that join a number, or an email address, to another word of a name. Those within a
# UUID, which names many chats, do not: its groups are no number.
_BESIDE_NUMBER = re.compile(
    r"((?<![A-Za-z0-9])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?![A-Za-z0-9]))"
    r"|(?<![\d._:/-])[._:/-]+(?=[\d+(])|(?<=\d)[._:/-]+(?![\d._:/-])")
_AFTER_EMAIL = re.compile(r"(@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})[_-]+")
_DIGITS = re.compile(r"\d+")
_CONTACTS: Final[tuple[Group, ...]] = ("email", "phone")
_PLACEHOLDER = placeholders(*_CONTACTS)
_AROUND: Final = 64
"""How many characters on either side of a contact tell which spelling a quote has."""

type _Around = tuple[str, str]
"""What stands before a placeholder and after it."""


def contact_key(contact: str) -> str:
    """What two spellings of one contact share: an address its characters without regard to
    capitals, a phone number its digits."""
    plain = unicodedata.normalize("NFKC", contact)
    return plain.casefold() if "@" in plain else "".join(filter(str.isdigit, plain))


def _around(text: str, start: int, end: int) -> _Around:
    return text[max(start - _AROUND, 0):start], text[end:end + _AROUND]


def _alike(one: _Around, other: _Around) -> int:
    """How many characters next to two placeholders are the same."""
    return (len(commonprefix((one[0][::-1], other[0][::-1])))
            + len(commonprefix((one[1], other[1]))))


@dataclass
class Scrubbing:
    """The placeholders one request issued, for restoring its reply.

    Attributes:
        originals: Each placeholder and the text it replaced, as it was spelled first.
        counts: How many emails and phone numbers were replaced.
    """

    originals: dict[str, str] = field(default_factory=dict[str, str])
    counts: dict[Group, int] = field(default_factory=lambda: dict.fromkeys(_CONTACTS, 0))
    _assigned: dict[tuple[Group, str], str] = field(default_factory=dict[tuple[Group, str], str])
    _taken: set[str] = field(default_factory=set[str])
    _said: dict[str, dict[str, set[_Around]]] = field(
        default_factory=dict[str, dict[str, set[_Around]]], repr=False)
    """Each placeholder's spellings, and what stood around each in the texts sent."""

    def reserve(self, text: str) -> None:
        """Never issue a placeholder that already occurs in the outgoing text."""
        self._taken.update(_PLACEHOLDER.findall(text))

    def _placeholder(self, kind: Group, original: str) -> str:
        key = kind, contact_key(original)
        found = self._assigned.get(key)
        if found is not None:
            return found
        index = self.counts[kind] + 1
        while (token := placeholder(kind, index)) in self._taken:
            index += 1
        self._taken.add(token)
        self._assigned[key] = token
        self.originals[token] = original
        self.counts[kind] += 1
        return token

    def scrub(self, text: str) -> str:
        """Replace the email addresses and phone numbers in ``text``."""
        found = contacts(text)
        sent = written(text, found, lambda one: self._placeholder(
            one.group, text[one.start:one.end]))
        longer = 0
        for one in found:
            original = text[one.start:one.end]
            token, start = self._placeholder(one.group, original), one.start + longer
            self._said.setdefault(token, {}).setdefault(original, set()).add(
                _around(sent, start, start + len(token)))
            longer += len(token) - len(original)
        return sent

    def restore(self, text: str) -> str:
        """Put back every placeholder this request issued: of several spellings the one that
        stood between the same words."""
        if not self.originals:
            return text

        def original(match: re.Match[str]) -> str:
            said = self._said.get(match[0])
            if said is None or len(said) == 1:
                return self.originals.get(match[0], match[0])
            here = _around(text, match.start(), match.end())
            return max(said, key=lambda one: max(_alike(here, place) for place in said[one]))

        return _PLACEHOLDER.sub(original, text)

    @property
    def replaced(self) -> int:
        """The number of replacements."""
        return sum(self.counts.values())


def pii_spans(text: str) -> list[tuple[int, int]]:
    """Where each email address and phone number stands in ``text``."""
    return [(one.start, one.end) for one in contacts(text)]


def redact_pii(text: str) -> tuple[str, int]:
    """``text`` with each email address and phone number replaced by its redaction, and how
    many were replaced. A redaction is never found again, so redacting twice changes nothing."""
    hidden, counts = hide(text, _CONTACTS)
    return hidden, sum(counts.values())


def may_say(text: str, keys: Iterable[str]) -> bool:
    """Whether ``text`` may say one of the contacts ``keys`` (`contact_key`): it holds the
    characters of an address or the digits of a number in their order."""
    plain = text if text.isascii() else unicodedata.normalize("NFKC", text)
    folded, digits = plain.casefold(), "".join(_DIGITS.findall(plain))
    return any(key in (folded if "@" in key else digits) for key in keys)


def contacts_said(texts: Iterable[str], keys: Collection[str]) -> dict[str, str]:
    """The first spelling in which the ``texts`` say each of the contacts ``keys``
    (`contact_key`) they say. No more texts are read than it takes."""
    said: dict[str, str] = {}
    for text in texts:
        for start, end in pii_spans(text):
            if (key := contact_key(text[start:end])) in keys:
                said.setdefault(key, text[start:end])
        if len(said) == len(keys):
            break
    return said


def has_pii(text: str) -> bool:
    """Whether ``text`` holds an email address or a phone number."""
    return bool(contacts(text))


def _spaced(sign: re.Match[str]) -> str:
    """A space for each sign of a match, behind what the match keeps."""
    kept = sign[1] or ""
    return kept + " " * (len(sign[0]) - len(kept))


def _name_contacts(name: str) -> list[Found]:
    """The email addresses and phone numbers of a name or an id that a program chose
    (``my-agent.v2``, ``whatsapp:+1...``), apart and in order. Signs join the words of a name,
    where a text has spaces: one between a number and a letter, or after an email address, is
    read as a space."""
    found: list[Found] = []
    for one in sorted((one for read in (
            name, _BESIDE_NUMBER.sub(_spaced, name), _AFTER_EMAIL.sub(_spaced, name))
            for one in contacts(read)), key=lambda one: (one.start, -one.end)):
        if found and one.start < found[-1].end:
            found[-1] = found[-1]._replace(end=max(found[-1].end, one.end))
        else:
            found.append(one)
    return found


def name_has_pii(name: str) -> bool:
    """Whether a name or an id that a program chose holds an email address or a phone number
    (`_name_contacts`)."""
    return bool(_name_contacts(name))


def mask_name(name: str) -> str:
    """A name or an id as a read shows it with the privacy-data setting off: `mask_pii`, with
    what `name_has_pii` finds."""
    return written(name, _name_contacts(name), lambda one: MARKS[one.group])


def mask_pii(text: str) -> str:
    """``text`` as a read shows it with the privacy-data setting off (`redact_pii`)."""
    return redact_pii(text)[0]
