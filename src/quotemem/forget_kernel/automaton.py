"""Aho-Corasick over a needle set: every occurrence of every needle in one pass, no cap.

The automaton is built once per needle set and view. Its cost per scanned text is linear in the
text plus the number of hits, whatever the number of needles.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence


class Automaton:
    """A built needle automaton. Use `build`."""

    __slots__ = ("_goto", "_fail", "_out", "_lengths")

    def __init__(self) -> None:
        self._goto: list[dict[str, int]] = [{}]
        self._fail: list[int] = [0]
        self._out: list[tuple[int, ...]] = [()]
        self._lengths: list[tuple[int, str]] = []

    @property
    def size(self) -> int:
        """How many needles the automaton holds."""
        return len(self._lengths)

    @classmethod
    def of(cls, needles: Sequence[tuple[str, str]]) -> Automaton:
        """An automaton over ``(needle_id, text)`` pairs; empty texts are dropped."""
        automaton = cls()
        for needle_id, text in needles:
            if text:
                automaton._add(needle_id, text)
        automaton._link()
        return automaton

    def _add(self, needle_id: str, text: str) -> None:
        state = 0
        for char in text:
            following = self._goto[state].get(char)
            if following is None:
                following = len(self._goto)
                self._goto[state][char] = following
                self._goto.append({})
                self._fail.append(0)
                self._out.append(())
            state = following
        self._out[state] = (*self._out[state], len(self._lengths))
        self._lengths.append((len(text), needle_id))

    def _link(self) -> None:
        queue: deque[int] = deque(self._goto[0].values())
        while queue:
            state = queue.popleft()
            for char, following in self._goto[state].items():
                queue.append(following)
                fallback = self._fail[state]
                while fallback and char not in self._goto[fallback]:
                    fallback = self._fail[fallback]
                target = self._goto[fallback].get(char, 0)
                self._fail[following] = target if target != following else 0
                self._out[following] = self._out[following] + self._out[self._fail[following]]

    def find(self, text: str) -> Iterator[tuple[int, int, str]]:
        """Every occurrence in ``text``, overlapping ones included, as
        ``(start, end, needle_id)`` in character offsets, ordered by end."""
        goto = self._goto
        fail = self._fail
        out = self._out
        lengths = self._lengths
        state = 0
        for index, char in enumerate(text):
            while state and char not in goto[state]:
                state = fail[state]
            state = goto[state].get(char, 0)
            for needle in out[state]:
                length, needle_id = lengths[needle]
                yield index + 1 - length, index + 1, needle_id


def build(needles: Sequence[tuple[str, str]]) -> Automaton:
    """An automaton over ``(needle_id, text)`` pairs; empty texts are dropped."""
    return Automaton.of(needles)
