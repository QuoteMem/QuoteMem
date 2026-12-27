"""Which characters of one user's stored texts a removal of kept privacy data takes out.

A short password may also be an ordinary word. A message loses it where a detector sees
its label or the registry recorded the labelled occurrence. A memory may repeat it without
a label when it quotes that message. Model records and old forgets have no such provenance
and still need the full list. A distinctive value is found wherever the user's text repeats
it as a whole word.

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
from copy import copy
from dataclasses import dataclass, field, replace
from typing import Any

from quotemem.agent.exact_values import views
from quotemem.agent.pii import name_has_pii
from quotemem.agent.secret_registry import KeptSecrets
from quotemem.agent.secrets import (
    SecretMatcher,
    ValueKey,
    is_distinct,
    match_tokens,
    replaced,
    said_values,
    span_values,
)
from quotemem.agent.value_port import Message
from quotemem.core import privacy_rule
from quotemem.core.privacy_rule import HAN_FREE, VALUE_WORD, normalize_value, without_marks
from quotemem.core.privacy_words import MARKS, Group
from quotemem.store.value_rows import Found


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


def runs_on(left: str, right: str) -> bool:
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
                if not runs_on(text[max(start - 1, 0):start], value[0]) and (
                        not runs_on(value[-1], text[end:end + 1])):
                    yield "", start, end
                start = text.find(value, start + 1)

    def spans(self, text: str) -> list[tuple[int, int]]:
        """Where ``text`` says one, in its written characters; what stands where a value was
        is none."""
        spaces = any(" " in value for value in self.others)
        return [view.raw_span(start, end) for view in views(text, spaces=spaces)
                for _, start, end in without_marks(view.text, list(self._in(view.text)))]


@dataclass(frozen=True)
class _Labelled:
    """Registered positions include a value whose label ended the preceding message."""

    key: ValueKey
    places: Sequence[tuple[str, int, int]]
    source: str = field(repr=False)

    def spans(self, text: str) -> list[tuple[int, int]]:
        if text != self.source:
            return []
        return [(start, end) for digest, start, end in self.places
                if end <= len(text) and self.key.digest(normalize_value(text[start:end])) == digest]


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

    unlabelled: set[tuple[str, int, int]] = field(
        default_factory=set[tuple[str, int, int]], repr=False)
    """Positions ruled out by a nearer answer, even after that answer is gone."""

    _places: dict[tuple[str, str, int], list[tuple[str, int, int]]] = field(
        default_factory=dict[tuple[str, str, int], list[tuple[str, int, int]]], repr=False)
    _sources: dict[str, set[tuple[str, int, int, bool]]] = field(
        default_factory=dict[str, set[tuple[str, int, int, bool]]], repr=False)
    _plain: SecretMatcher = field(init=False, repr=False)

    @classmethod
    def of(cls, kept: KeptSecrets, user: str,
           forms: Mapping[str, Group] | None = None) -> ValueFinder:
        """Read the user's values and the source positions of the ambiguous ones."""
        matcher = kept.matcher(user, forgotten=True, pieces=True)
        registry = kept.registry()
        known: dict[str, Group] = dict(forms or {})
        if registry is not None:
            for value in registry.user_values(user).values:
                known.setdefault(value, "secret")
        result = cls(matcher, known)
        if registry is not None:
            short = (digest for digest, small in matcher.digests.items() if small)
            for digest, session, request, ordinal, start, end in registry.occurrences(user, short):
                result._places.setdefault((session, request, ordinal), []).append(
                    (digest, start, end))
        return result

    def _sources_of(self, messages: Iterable[Sequence[dict[str, Any]]], key: ValueKey) -> None:
        """One label can answer in the next message, but cannot take two answers."""
        short = {digest for digest, small in self.registered.digests.items() if small}
        requests = {(session, request) for session, request, _ in self._places}
        groups: dict[tuple[str, str], dict[int, Message]] = {}
        for rows in messages:
            row = rows[0]
            group = row["session_id"], row["request_id"]
            part = Message(rows)
            if group in requests:
                groups.setdefault(group, {})[row["ordinal"]] = part
            else:
                self._source(part, key, short, ())
        for group, parts in groups.items():
            ordered = sorted(parts.items())
            joined = "\n".join(part.text for _, part in ordered)
            # Two grammars can read different answers from the same label.
            first: dict[int, int] = {}
            earlier: set[tuple[int, int]] = set()
            later: set[tuple[int, int]] = set()
            if len(ordered) > 1:
                for hit in privacy_rule.stated(joined):
                    end = first.setdefault(hit.form_start, hit.end)
                    target = later if "\n" in joined[end:hit.start] else earlier
                    target.add((hit.start, hit.end))
            offset = 0
            rejected = later - earlier
            for ordinal, part in ordered:
                message = (*group, ordinal)
                places = self._places.get(message, [])
                if places and part.parts:
                    identity = part.parts[0]["object_id"]
                    self.unlabelled.update(
                        (identity, start, end) for _, start, end in places
                        if (offset + start, offset + end) in rejected)
                    places = self._places[message] = [
                        place for place in places if (identity, *place[1:]) not in self.unlabelled]
                self._source(part, key, short, places)
                offset += len(part.text) + 1

    def _source(self, source: Message, key: ValueKey, digests: set[str],
                places: Sequence[tuple[str, int, int]]) -> None:
        """Map each use to its original byte range. A quote may contain both senses."""
        labelled = set(places)
        uses = set(labelled)
        for start, end in match_tokens(source.text):
            digest = key.digest(normalize_value(source.text[start:end]))
            if digest in digests:
                uses.add((digest, start, end))
        for digest, start, end in uses:
            if end <= source.known:
                marked = (digest, start, end) in labelled
                for part, ranges in source.ranges([(start, end)]).items():
                    self._sources.setdefault(part, set()).update(
                        (digest, lo, hi, marked) for lo, hi in ranges)

    def at(self, rows: Sequence[dict[str, Any]], *, body: str = "") -> ValueFinder:
        """The matcher for one message or revision. Messages precede their revisions."""
        matcher = self.registered
        if not rows or matcher.key is None or self._plain is matcher:
            return self
        row = rows[0]
        scoped = copy(self)
        scoped._read = {}
        scoped.registered = self._plain
        if body:
            places = self._places.get((row["session_id"], row["request_id"], row["ordinal"]))
            if places:
                labelled = _Labelled(matcher.key, places, body)
                scoped.registered = replace(self._plain, pieces=(*matcher.pieces, labelled))
        elif "snapshot" in row and "memory_id" in row:
            cited = {(digest, marked) for span in row["snapshot"]["quote_spans"]
                     for digest, lo, hi, marked in self._sources.get(span["evidence_id"], ())
                     if lo < span["byte_end"] and span["byte_start"] < hi}
            allowed = {value for value, marked in cited if marked and (value, False) not in cited}
            if allowed:
                scoped.registered = replace(self._plain, digests={
                    **self._plain.digests, **dict.fromkeys(allowed, True)})
        return scoped

    def __post_init__(self) -> None:
        """Know the given values at once."""
        self._plain = self.registered
        if any(self.registered.digests.values()):
            self._plain = replace(self.registered, digests={
                key: small for key, small in self.registered.digests.items() if not small})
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

    def close(self, messages: Iterable[Sequence[dict[str, Any]]] = ()) -> None:
        """The list is complete. Keep source positions for the preview, writes and proof."""
        if self._places and self.registered.key is not None:
            self._sources_of(messages, self.registered.key)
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
