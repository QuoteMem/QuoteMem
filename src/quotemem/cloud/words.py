"""The recovery key's 24 words.

The words encode 32 random bytes with the published 2,048-word English mnemonic list: the
bytes and the first byte of their SHA-256 split into 24 indexes of 11 bits, most
significant first. Only that encoding is shared with wallet mnemonics; their seed
derivation is not used (``crypto`` derives the recovery key pair from the bytes themselves).

Typed words are read leniently: case, line numbers ("1.", "2)"), commas, semicolons and
full-width spaces are ignored, and a word may be given by a unique prefix of four or more
letters (the list's first four letters are unique).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from functools import cache
from pathlib import Path
from typing import Final

WORDLIST: Final = Path(__file__).with_name("wordlist-english.txt")
WORD_COUNT: Final = 24
ENTROPY_BYTES: Final = 32
_SPLIT: Final = re.compile(r"[\s,;]+")
_NUMBER: Final = re.compile(r"\d+[.)]?")


class RecoveryWordsError(ValueError):
    """Typed words that are not a recovery key; ``position`` is the 1-based word at fault."""

    def __init__(self, message: str, position: int | None = None) -> None:
        super().__init__(message)
        self.position = position


@cache
def word_list() -> tuple[str, ...]:
    """The 2,048 words in list order."""
    words = tuple(WORDLIST.read_text("utf-8").split("\n")[:-1])
    if len(words) != 2048:
        raise RuntimeError("The recovery word list is damaged")
    return words


@cache
def _index() -> dict[str, int]:
    return {word: number for number, word in enumerate(word_list())}


def encode(entropy: bytes) -> list[str]:
    """The 24 words of 32 bytes."""
    if len(entropy) != ENTROPY_BYTES:
        raise ValueError("A recovery key is 32 bytes")
    bits = int.from_bytes(entropy + hashlib.sha256(entropy).digest()[:1], "big")
    words = word_list()
    return [words[(bits >> (11 * (WORD_COUNT - 1 - position))) & 0x7FF]
            for position in range(WORD_COUNT)]


def tokens(text: str) -> list[str]:
    """The word tokens of typed text: normalized, lower case, line numbers dropped."""
    normalized = unicodedata.normalize("NFKC", text).lower()
    return [token for token in _SPLIT.split(normalized)
            if token and not _NUMBER.fullmatch(token)]


def match(token: str) -> int | None:
    """The list index of one typed word: exact, or a unique prefix of four or more letters."""
    found = _index().get(token)
    if found is not None:
        return found
    if len(token) < 4:
        return None
    hits = [number for number, word in enumerate(word_list()) if word.startswith(token)]
    return hits[0] if len(hits) == 1 else None


def decode(text: str) -> bytes:
    """The 32 bytes the typed words encode.

    Raises:
        RecoveryWordsError: For a word not on the list (its position), a count other than
            24, or a checksum that fails (a word is wrong or two are swapped).
    """
    typed = tokens(text)
    indexes: list[int] = []
    for position, token in enumerate(typed, start=1):
        found = match(token)
        if found is None:
            raise RecoveryWordsError(f"Word {position} is not a recovery word", position)
        indexes.append(found)
    if len(indexes) != WORD_COUNT:
        raise RecoveryWordsError(f"A recovery key has 24 words; {len(indexes)} were typed")
    bits = 0
    for index in indexes:
        bits = (bits << 11) | index
    entropy = (bits >> 8).to_bytes(ENTROPY_BYTES, "big")
    if hashlib.sha256(entropy).digest()[0] != bits & 0xFF:
        raise RecoveryWordsError("A word is wrong or two are swapped")
    return entropy


def same_word(typed: str, expected: str) -> bool:
    """Whether one typed-back word names ``expected`` (as `match` reads it)."""
    found = tokens(typed)
    return len(found) == 1 and (number := match(found[0])) is not None \
        and word_list()[number] == expected
