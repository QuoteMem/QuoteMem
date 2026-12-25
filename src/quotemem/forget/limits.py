"""What a limit of a request holds: "forget my pottery class, but not my teacher Elio"."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass
from typing import Final

from quotemem.core.privacy import clause_pieces, clause_words
from quotemem.core.recall_agent import (
    GENERIC,
    STOP,
    content_terms,
    request_sentences,
    word_stem,
)
from quotemem.core.statement import own_token, token_spans
from quotemem.forget.request_record import ForgetRequestV1

type _Place = tuple[int, int]
_SENTENCE_START: Final = frozenset({"", *".!?\u3002\uff01\uff1f\"“"})
"""What stands before the first word of a sentence, nothing included."""


@dataclass(frozen=True, slots=True)
class Limits:
    """The limits of one request, read against the memories it was read with."""

    placed: bool
    """For every clause of every limit, one of those memories says all of it (`of`). None says
    "keep the rest", nor a limit in other words than its own: "keep my lessons" where "The user
    teaches fencing." stands."""
    said: frozenset[str]
    """Every word of the limits that can identify something."""
    own: frozenset[str]
    """The words of each limit that the asked thing lacks ("red" of "forget my blue bike, but
    not my red bike"); all words of a limit that no memory says."""
    named: frozenset[str]
    """The words of the asked thing that no limit says ("blue")."""

    @classmethod
    def of(cls, record: ForgetRequestV1, statements: Iterable[str]) -> Limits:
        """Read the limits of a request.

        A memory must say the entire clause, and at least one word must distinguish it from
        the request: "but not my teacher Elio" and "The user's teacher is Elio." One word is
        not enough: "The user listens to music." is no answer to "keep the rest of my music
        stuff". Quotes say none: "I keep it in a drawer" answers no "keep the rest" either.
        More than one memory may say it: `hold` keeps each of them.

        Args:
            record: The request.
            statements: The memories the request was read with.
        """
        raw = bytearray((record.words or "").encode())
        for a, b in record.limits:
            raw[a:b] = b" " * len(raw[a:b])
        asked = " ".join(raw[a:b].decode(errors="ignore") for a, b in record.named)
        clauses = _clauses(record)
        told = [*map(_terms, statements)] if clauses else []
        stand = [bool(terms - _terms(asked)) and any(terms <= text for text in told)
                 for terms in map(_terms, clauses)]
        named, said = identifying_terms(asked), identifying_terms(" ".join(clauses))
        return cls(
            placed=bool(stand) and all(stand), said=said,
            own=frozenset[str]().union(*(
                identifying_terms(clause) - (named if stands else frozenset[str]())
                for clause, stands in zip(clauses, stand, strict=True))),
            named=named - said)

    def hold(self, removed: Set[str]) -> bool:
        """Whether a change that removes these words may take what a limit keeps.

        One that says what is asked and no limit says ("the blue bike") is held by a limit's own
        words alone. Any other ("the bike") may be either thing.
        """
        return bool(removed & (self.own if removed & self.named else self.said))


def _clauses(record: ForgetRequestV1) -> list[str]:
    return [text.encode()[a:b].decode() for text in limit_texts(record)
            for a, b in clause_pieces(text) or ((0, len(text.encode())),)]


def limit_matches(record: ForgetRequestV1, statements: Mapping[str, str]) -> list[str]:
    """The rows to check for a limit, independent of any pick for removal."""
    parts = list(filter(bool, map(_terms, _clauses(record))))
    return [key for key, words in ((key, _terms(text)) for key, text in statements.items())
            if any(part <= words for part in parts)] if parts else []


def limit_texts(record: ForgetRequestV1) -> tuple[str, ...]:
    """The limits of a request, as its message says them."""
    raw = (record.words or "").encode()
    return tuple(raw[a:b].decode(errors="ignore") for a, b in record.limits)


def identifying_terms(text: str) -> frozenset[str]:
    """The words of a text that can identify what must stay, singular and plural alike.

    They are its search terms and its `marks`. A function word, a pronoun or a single Han sign
    identifies nothing.
    """
    return marks(text) | {word_stem(term) for term in content_terms(text)
                           if term in GENERIC or clause_words(term)}


def asked_elsewhere(words: str, named: _Place, asked: Iterable[_Place]) -> bool:
    """Whether the command stands in another sentence than the words it asks about.

    What stands beside those words then tells something, and does not limit the command.

    Args:
        words: The message.
        named: Where the asked thing stands in it, in bytes.
        asked: Where the request stands in it, in bytes.
    """
    for start, end in request_sentences(words):
        low, high = len(words[:start].encode()), len(words[:end].encode())
        if low <= named[0] < named[1] <= high:
            return any(b <= low or high <= a for a, b in asked)
    return False


def _terms(text: str) -> frozenset[str]:
    """The words by which a memory can be told to say a thing: no name or user word, and no Han
    pair with a light character: "my" and the first character of "sister" are no word."""
    return marks(text) | {
        term for term in content_terms(text) - GENERIC
        if (words := clause_words(term)) and (words.issuperset(term) or not own_token(term[0]))}


def marks(text: str) -> frozenset[str]:
    """The numbers and the capitals of a text, which may be no search terms: the B of "Vitamin
    B", the A of "gate A". "I" is none, nor the "A" that begins a sentence."""
    return frozenset(
        token for token, start, end in token_spans(text, original=True) if token.isascii()
        and (any(map(str.isdigit, token)) or text[start:end].isupper() and (
            end - start > 1 or token not in STOP
            or token != "i" and text[:start].rstrip()[-1:] not in _SENTENCE_START)))
