"""Email addresses and phone numbers: placeholders toward the providers, and the privacy-data
redactions.

Every chat message and embedding input leaving the process has its email addresses and
phone numbers replaced by placeholders such as ``[pii-email-1]`` (`Scrubbing`). A chat reply
has each placeholder its request issued restored to its original text before the core reads
it, so a quote that copies a placeholder still matches its source; one that mangles it fails
the core's quote check like any other wrong quote. Embedding inputs are scrubbed without
restoration: stored vectors and query vectors both represent the scrubbed text, so they stay
comparable.

With the privacy-data setting off (``QUOTEMEM_PRIVACY_DATA``, ``agent.secrets``) the same
detector decides what an Add stores and what a read shows: each email address becomes
`[redacted email]` and each phone number `[redacted phone]` (`redact_pii`, `mask_pii`).

The patterns are deliberately narrow, to leave identifiers, digests and
timestamps in structured requests alone: an email address, an international
number (``+`` and at least eight digits), a separated local number (three groups joined
by spaces, dots or hyphens, or an area code in parentheses), a landline with a leading-zero
area code (``010-12345678``), a North American number with its leading 1
(``1-800-555-0199``), or an 11-digit mainland China mobile number; every one of at least
eight digits. A bare run of digits is never treated as a phone number otherwise, and
neither is a group of a longer run of groups (a card number, an address, a version): the
group before or after it disqualifies the match.

A contact is no part of a longer word: an ASCII letter, an underscore or a digit of any
script right beside a match makes it part of an identifier or a longer number. A letter of
another script does not: Chinese, Japanese and Thai write no space there, and Korean and
Cyrillic text joins its words to a number. Nor does what follows say what a number is. An
11-digit number before the word for yuan is redacted, because the same character also
starts the word for New Year's Day: reading it as an amount would show a contact, and
reading it as a contact hides an amount of thirteen billion.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

_EMAIL = re.compile(
    r"(?<![A-Za-z_\d.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
    r"(?![A-Za-z_\d-])")
_PHONE = re.compile(
    r"(?<![A-Za-z_\d+/.:-])(?<!\d[ .-])(?:"
    r"\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,5}"  # international
    r"|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}"  # (area) local
    r"|\d{3,4}[ .-]\d{3,4}[ .-]\d{3,4}|0\d{2,3}[ .-]\d{7,8}"  # separated groups; area code
    r"|1[3-9]\d{9}|1[ .-]\d{3}[ .-]\d{3}[ .-]\d{4}"  # mainland China mobile; North America
    r")(?![A-Za-z_\d/:-]|[ .-]\d)"
)
_PLACEHOLDER = re.compile(r"\[pii-(?:email|phone)-\d+\]")
REDACTIONS: Final[Mapping[str, str]] = {"email": "[redacted email]", "phone": "[redacted phone]"}
"""What the privacy-data redaction writes for each kind (`redact_pii`)."""


@dataclass
class Scrubbing:
    """The placeholders one request issued, for restoring its reply.

    Attributes:
        originals: Each placeholder and the text it replaced.
        counts: How many emails and phone numbers were replaced.
    """

    originals: dict[str, str] = field(default_factory=dict[str, str])
    counts: dict[str, int] = field(default_factory=lambda: {"email": 0, "phone": 0})
    _assigned: dict[tuple[str, str], str] = field(default_factory=dict[tuple[str, str], str])
    _taken: set[str] = field(default_factory=set[str])

    def reserve(self, text: str) -> None:
        """Never issue a placeholder that already occurs in the outgoing text."""
        self._taken.update(_PLACEHOLDER.findall(text))

    def _placeholder(self, kind: str, original: str) -> str:
        found = self._assigned.get((kind, original))
        if found is not None:
            return found
        index = self.counts[kind] + 1
        token = f"[pii-{kind}-{index}]"
        while token in self._taken:
            index += 1
            token = f"[pii-{kind}-{index}]"
        self._taken.add(token)
        self._assigned[(kind, original)] = token
        self.originals[token] = original
        self.counts[kind] += 1
        return token

    def scrub(self, text: str) -> str:
        """Replace email addresses, then phone numbers, in ``text``."""
        return _replaced(text, self._placeholder)

    def restore(self, text: str) -> str:
        """Put back every placeholder this request issued."""
        if not self.originals:
            return text
        return _PLACEHOLDER.sub(
            lambda match: self.originals.get(match.group(0), match.group(0)), text,
        )

    @property
    def replaced(self) -> int:
        """The number of replacements."""
        return sum(self.counts.values())


def _digits(value: str) -> int:
    return sum(character.isdigit() for character in value)


def _may_hold_phone(text: str) -> bool:
    """False for a text of fewer than eight digits, which holds no phone number: most texts,
    told without the pattern. A text beyond ASCII may write its digits in any script, so the
    pattern reads it."""
    if not text.isascii():
        return True
    data = text.encode("ascii")
    return len(data) - len(data.translate(None, b"0123456789")) >= 8


def _replaced(text: str, token: Callable[[str, str], str]) -> str:
    """``text`` with ``token`` (a kind and what was found) in place of each email address,
    then of each phone number. A pattern reads only a text that may hold what it finds."""
    def email(match: re.Match[str]) -> str:
        return token("email", match.group(0))

    def phone(match: re.Match[str]) -> str:
        found = match.group(0)
        return found if _digits(found) < 8 else token("phone", found)

    if "@" in text:
        text = _EMAIL.sub(email, text)
    if _may_hold_phone(text):
        text = _PHONE.sub(phone, text)
    return text


def pii_spans(text: str) -> list[tuple[int, int]]:
    """Where each email address and phone number stands in ``text`` (`Scrubbing.scrub`'s
    patterns)."""
    marked = _replaced(text, lambda _kind, found: "\x00" * len(found))
    found: list[tuple[int, int]] = []
    start = -1 if marked == text else marked.find("\x00")
    while start >= 0:
        end = len(marked) - len(marked[start:].lstrip("\x00"))
        found.append((start, end))
        start = marked.find("\x00", end)
    return found


def redact_pii(text: str) -> tuple[str, int]:
    """``text`` with each email address and phone number replaced by its redaction
    (`REDACTIONS`, `Scrubbing.scrub`'s patterns), and how many were replaced. A redaction is
    never found again, so redacting twice changes nothing."""
    count = 0

    def redaction(kind: str, _found: str) -> str:
        nonlocal count
        count += 1
        return REDACTIONS[kind]

    return _replaced(text, redaction), count


def has_pii(text: str) -> bool:
    """Whether scrubbing would replace something in ``text``: an email address, or a phone
    number of at least eight digits (`Scrubbing.scrub`'s patterns)."""
    return redact_pii(text)[1] > 0


def mask_pii(text: str) -> str:
    """``text`` as a read shows it with the privacy-data setting off (`redact_pii`)."""
    return redact_pii(text)[0]
