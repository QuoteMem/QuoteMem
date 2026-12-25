"""The secrets of a text: the values they are, where they are said again, and their placeholders.

Secrets are the passwords, keys, tokens, ID and card numbers a user writes; what counts as one
is written down in ``core.privacy_rule``, the detector (`secret_spans`). With the email
addresses and phone numbers (``quotemem.agent.pii``) they are the privacy data of the switch
``privacy_data``; ``quotemem.agent.privacy`` alone decides what is stored and shown of them.

Whatever the switch says, the values never go to a model provider: every chat and embedding
request has each email address and phone number (``agent.pii.Scrubbing``) and each recognized
or registered secret value replaced by a placeholder, such as ``[secret-1]``; a chat reply
has the placeholders its request issued put back on this computer (`SecretScrubbing`). In a
folder that keeps or kept privacy data the values found at Add are registered
(``agent.secret_registry``: sealed, with their long cuts, `registrations`), so a value the
model wrote again without its label is still recognized: a long one by its own characters
(``agent.exact_values``), a short one as a whole word (`SecretMatcher`). What stands where a
value was taken out is no value (``privacy_rule.MARKER``).

Nothing here logs or returns a value outside the text it was given.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Any, Final, Protocol, cast

from quotemem.agent.exact_values import ExactValues, alias_cuts
from quotemem.core import privacy_rule
from quotemem.core.privacy_rule import (
    HAN_FREE,
    MIN_DISTINCT,
    VALUE_RUN,
    VALUE_WORD,
    is_digit_value,
    is_label,
    placeholder,
    placeholders,
    without_marks,
)
from quotemem.core.privacy_rule import MIN_VALUE_CHARS as MIN_VALUE_CHARS
from quotemem.core.privacy_rule import candidate_tokens as candidate_tokens
from quotemem.core.privacy_rule import is_distinct as is_distinct
from quotemem.core.privacy_rule import normalize_value as normalize_value
from quotemem.core.privacy_words import MARKS

SECRETS_HEADER: Final = b"x-quotemem-secrets"
"""Sent by a service that keeps privacy data, and by a client whose content is not redacted."""
SALT_HEADER: Final = b"x-quotemem-value-salt"
"""A client's key for the digests of forgotten values (`value_digest`)."""
KEPT: Final = b"kept"
REDACTION: Final = MARKS["secret"]


def redact_text(text: str, before: str = "") -> tuple[str, bool, list[str]]:
    """A text as it may be saved with the switch off (``privacy_rule.hide``), whether too
    little stands beside its secrets to be worth saving, and what was hidden. ``before``: what
    was said right before it."""
    hidden, counts = privacy_rule.hide(text, before=before)
    return hidden, privacy_rule.only_secret(text, before), [
        group for group, count in counts.items() if count]


def merge(spans: Iterable[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """Overlapping or touching spans merged; the first kind names a merged span."""
    merged: list[list[Any]] = []
    for kind, start, end in sorted(spans, key=lambda span: (span[1], -span[2])):
        if merged and start <= merged[-1][2]:
            merged[-1][2] = max(merged[-1][2], end)
        else:
            merged.append([kind, start, end])
    return [(cast(str, kind), cast(int, start), cast(int, end)) for kind, start, end in merged]


def secret_spans(text: str) -> list[tuple[str, int, int]]:
    """The secrets of ``text`` (``privacy_rule.secrets``) as (kind, start, end), in code
    points. A label and its separator ("password is", "api key:", "Bearer") are no part of a
    span, so a placeholder or a mask leaves them in place."""
    return [(one.kind, one.start, one.end) for one in privacy_rule.secrets(text)]


def secret_spans_across(texts: Sequence[str]) -> list[list[tuple[str, int, int]]]:
    """`secret_spans` of consecutive texts read together (joined by ``\\n``), so a label at
    the end of one and its value at the start of the next are found; each span is cut to
    the text that holds it."""
    joined = "\n".join(texts)
    found = secret_spans(joined)
    result: list[list[tuple[str, int, int]]] = [[] for _ in texts]
    offset = 0
    for index, text in enumerate(texts):
        low, high = offset, offset + len(text)
        for kind, start, end in found:
            start, end = max(start, low), min(end, high)
            if start < end:
                result[index].append((kind, start - low, end - low))
        offset = high + 1
    return result


# Values -----------------------------------------------------------------------------------
_SPLIT: Final = re.compile(r"\]\(|[&?/=\\#]")
"""Where `match_tokens` cuts a token: a URL's path, query and fragment marks, a backslash
(an escape) and a Markdown link's ``](``."""
_JOINED: Final = 4
"""The most adjacent pieces of a cut token `match_tokens` takes together."""
_CUT_UP_TO: Final = 2048
"""The longest token (in code points) `match_tokens` cuts."""


def match_tokens(text: str) -> list[tuple[int, int]]:
    """The code point spans of the tokens of ``text`` a known value is looked for in: each
    of `candidate_tokens`, and within each one up to `_CUT_UP_TO` long, the pieces between
    the marks of `_SPLIT`, alone or up to `_JOINED` adjacent ones with the marks between
    them (``user/hunter22/x``, ``?pass=hunter22&user=sam``, ``[hunter22](x)``), each at
    least `MIN_VALUE_CHARS` long. A value is registered from `candidate_tokens` alone."""
    found = set(candidate_tokens(text))
    for start, end in sorted(found):
        if end - start > _CUT_UP_TO:
            continue
        piece = text[start:end]
        marks = list(_SPLIT.finditer(piece))
        if not marks:
            continue
        lows = [0, *(mark.end() for mark in marks)]
        highs = [*(mark.start() for mark in marks), len(piece)]
        for first, low in enumerate(lows):
            for high in highs[first:first + _JOINED]:
                if high - low >= MIN_VALUE_CHARS:
                    found.add((start + low, start + high))
    return sorted(found)


def value_of(token: str) -> str | None:
    """The normalized value a token stands for, or None for a label or a short word."""
    value = normalize_value(token)
    if len(value) < MIN_VALUE_CHARS:
        return None
    if is_label(value) and not any(character.isdigit() for character in value):
        return None
    return value


def value_if(token: str, known: Callable[[str], bool]) -> str | None:
    """`value_of` of ``token`` when ``known`` takes its normalized value, else None. The
    label check of `value_of`, the costly part, runs only for a known value."""
    value = normalize_value(token)
    if len(value) < MIN_VALUE_CHARS or not known(value):
        return None
    return value_of(token)


def is_short(value: str) -> bool:
    """A value matched only next to its label: under 8 characters, digits only (fewer than
    12: a longer number is found among a text's digits, ``exact_values.is_digit_value``),
    or a plain word (letters only, in one case or capitalized), which ordinary text also
    uses."""
    if is_digit_value(value):
        return False
    return len(value) < MIN_DISTINCT or value.isdigit() or is_plain(value)


def is_plain(value: str) -> bool:
    """A number of under 8 digits, or a plain word (letters only, in one case or
    capitalized)."""
    return value.isdigit() and len(value) < MIN_DISTINCT or value.isalpha() and (
        value.islower() or value.isupper() or value.istitle())


def span_entries(text: str, spans: Iterable[tuple[str, int, int]],
                 ) -> list[tuple[str, str, int, int]]:
    """Each value token inside ``spans`` of ``text`` as (kind, normalized value, start,
    end). In a span of several words (a quoted pass phrase) a short word (`is_short`) is no
    value of its own, so an ordinary word in it is never taken for a secret; a span that is
    one word (`VALUE_WORD`) is always a value as a whole, brackets and all (``k{9}Lm2#xQ``)."""
    found: list[tuple[str, str, int, int]] = []
    for kind, start, end in spans:
        piece = text[start:end]
        tokens = candidate_tokens(piece)
        words = len(VALUE_RUN.findall(piece))
        whole = [(word.start(), word.end()) for word in VALUE_WORD.finditer(piece)]
        for low, high in tokens:
            value = value_of(piece[low:high])
            if value is None or (words > 1 and is_short(value)
                                 and [(low, high)] != whole):
                continue
            found.append((kind, value, start + low, start + high))
    return found


def span_values(text: str, spans: Iterable[tuple[str, int, int]]) -> list[tuple[str, str]]:
    """The (kind, normalized value) of each value token inside ``spans`` of ``text``
    (`span_entries`), each once."""
    found: list[tuple[str, str]] = []
    for kind, value, _, _ in span_entries(text, spans):
        if (kind, value) not in found:
            found.append((kind, value))
    return found


@dataclass(frozen=True)
class Registered:
    """What one recognized value of an Add registers (``agent.secret_registry``).

    Attributes:
        kind: The kind of label it had.
        values: The value first, then its fellow long cuts (``exact_values.alias_cuts``):
            one identity, forgotten together.
        places: For a short value, each place it was said with its label: (value, message
            ordinal, character start, end).
    """

    kind: str
    values: tuple[str, ...]
    places: tuple[tuple[str, int, int, int], ...] = ()


def registrations(texts: Sequence[str]) -> list[Registered]:
    """What the messages ``texts`` (read together, `secret_spans_across`) register: each
    recognized value with its long cuts, and each short one with where it was said."""
    found: dict[tuple[str, str], tuple[list[str], list[tuple[str, int, int, int]]]] = {}
    for ordinal, (text, spans) in enumerate(zip(texts, secret_spans_across(texts),
                                                strict=True)):
        for kind, value, start, end in span_entries(text, spans):
            values, places = found.setdefault((kind, value), ([], []))
            for cut in alias_cuts(value, is_short):
                if cut not in values:
                    values.append(cut)
            if is_short(value):
                places.append((value, ordinal, start, end))
    return [Registered(kind, tuple(values), tuple(places))
            for (kind, _), (values, places) in found.items()]


@dataclass(frozen=True)
class ValueKey:
    """The keyed digest of values: HMAC-SHA256 under a key derived from the store's key."""

    key: bytes = field(repr=False)

    @classmethod
    def derive(cls, tenant_key: bytes) -> ValueKey:
        return cls(hmac.new(tenant_key, b"quotemem secret values v1", sha256).digest())

    def digest(self, value: str) -> str:
        return hmac.digest(self.key, value.encode("utf-8", errors="surrogatepass"),
                           "sha256").hex()


def value_digest(salt: bytes, value: str) -> str:
    """A client's digest of one forgotten value under the client's salt (``value-salt``)."""
    return hmac.new(salt, normalize_value(value).encode("utf-8", errors="surrogatepass"),
                    sha256).hexdigest()


class Pieces(Protocol):
    """What finds the pieces of cut values in a text (``agent.cut_values``)."""

    def spans(self, text: str) -> list[tuple[int, int]]: ...


@dataclass(frozen=True)
class SecretMatcher:
    """Finds kept values: what the detector recognizes, every registered long value by its
    own characters (``exact``, ``exact_values.ExactValues``) wherever it stands, and every
    token (`match_tokens`) whose digest is in ``digests``: the short values (`is_short`),
    and values the registry holds by digest alone, so a value the model wrote again without
    its label is still found. ``digests`` maps a digest to whether its value is short.
    Without ``detect`` it finds only the given values, not what the detector recognizes.
    ``pieces`` find what a text holds of a value that was cut (``agent.cut_values``).
    What stands where a value was (``privacy_rule.MARKER``) is never found."""

    key: ValueKey | None = None
    digests: Mapping[str, bool] = field(default_factory=dict[str, bool])
    exact: ExactValues | None = None
    detect: bool = True
    pieces: tuple[Pieces, ...] = ()

    @classmethod
    def holding(cls, values: Iterable[str]) -> SecretMatcher:
        """Finds ``values`` alone, as the registered ones are found: a short one as a whole
        word, every other by its own characters, and so is one that has no word of its own
        (it holds a blank, or a script that writes none)."""
        key = ValueKey(b"")  # The digests never leave this object.
        given = set(values)
        words = {value for value in given if is_short(value)
                 and HAN_FREE.fullmatch(value) and VALUE_WORD.fullmatch(value)}
        return cls(key, {key.digest(value): True for value in words},
                   ExactValues.of(given - words), detect=False)

    def recognized(self, text: str) -> list[tuple[str, int, int]]:
        """What the detector finds in ``text`` (`secret_spans`)."""
        return secret_spans(text) if self.detect else []

    def registered(self, text: str) -> Sequence[tuple[str, int, int]]:
        """Where the given values and the pieces of cut ones stand in ``text``."""
        extra: list[tuple[str, int, int]] = []
        if self.exact is not None:
            extra.extend(("registered", start, end) for start, end in self.exact.spans(text))
        if self.key is not None and self.digests:
            key, digests = self.key, self.digests

            def registered(value: str) -> bool:
                return key.digest(value) in digests

            known: dict[str, bool] = {}
            for start, end in match_tokens(text):
                token = text[start:end]
                hit = known.get(token)
                if hit is None:
                    hit = known[token] = value_if(token, registered) is not None
                if hit:
                    extra.append(("registered", start, end))
        for piece in self.pieces:
            extra.extend(("registered", start, end) for start, end in piece.spans(text))
        return without_marks(text, extra)

    def spans(self, text: str) -> list[tuple[str, int, int]]:
        """Everything the matcher finds in ``text``, merged, as `spans_across` finds it."""
        if found := self.recognized(text):
            return self._with_repeats((text,), [found])[0]
        return merge(extra) if (extra := self.registered(text)) else []

    def spans_across(self, texts: Sequence[str], names: Sequence[str] = (),
                     ) -> list[list[tuple[str, int, int]]]:
        """Everything the matcher finds in each of the consecutive ``texts``, merged: also
        where two of them split a label and its value (`secret_spans_across`), and wherever
        one says again, without its label, a distinct value (`is_distinct`) recognized in any
        of them (`said_values`). Then the same of each of the ``names`` they are said under: nothing
        said before a name is its label."""
        found = [self.recognized(text) for text in texts]
        if self.detect and len(texts) > 1:
            found = [merge([*own, *split]) for own, split in zip(
                found, secret_spans_across(texts), strict=True)]
        found.extend(self.recognized(name) for name in names)
        return self._with_repeats((*texts, *names), found)

    def _with_repeats(self, texts: Sequence[str], found: Sequence[list[tuple[str, int, int]]],
                      ) -> list[list[tuple[str, int, int]]]:
        """What was recognized in ``texts`` with the registered values and every place that
        says a distinct one of the recognized values again."""
        said = {form for text, spans in zip(texts, found, strict=True) if spans
                for value, forms in said_values(text, spans).items() if is_distinct(value)
                for form in forms}
        again = SecretMatcher.holding(said) if said else None
        return [merge([*spans, *self.registered(text),
                       *(() if again is None else again.registered(text))])
                for text, spans in zip(texts, found, strict=True)]

    def values(self, text: str) -> list[tuple[str, str]]:
        """The (kind, normalized value) of the kept values in ``text``."""
        return span_values(text, self.spans(text))

    def mask(self, text: str, replacement: str = REDACTION) -> str:
        """``text`` with each value found replaced."""
        return replaced(text, self.spans(text), replacement)


def replaced(text: str, spans: Iterable[tuple[str, int, int]],
             replacement: str = REDACTION) -> str:
    """``text`` with ``replacement`` in place of each of ``spans`` (in order, apart)."""
    out: list[str] = []
    cursor = 0
    for _, start, end in spans:
        out.extend((text[cursor:start], replacement))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def mask_across(texts: Sequence[str], matcher: SecretMatcher,
                names: Sequence[str] = ()) -> list[str]:
    """The consecutive ``texts``, then the ``names`` they are said under, each with every value
    found replaced (`SecretMatcher.spans_across`)."""
    return [replaced(text, spans) for text, spans in zip(
        (*texts, *names), matcher.spans_across(texts, names), strict=True)]


# Placeholders -----------------------------------------------------------------------------
_PLACEHOLDER: Final = placeholders("secret")
REFUSED_QUOTE: Final = "[secret-binding-refused]"
"""The quote of a fact whose placeholders were swapped: no source holds it."""
ID_KEYS: Final = frozenset({"id", "handle", "request_id", "digest", "source_id", "entity",
                            "memory_id", "anchors", "revises"})
"""Keys whose string values are identifiers: scrubbed of registered values only, never by
the detector, so a real id or digest stays as it is (`SecretScrubbing.scrub_leaves`)."""


def _id_key(key: str) -> bool:
    return key in ID_KEYS or key.endswith(("_id", "_handle", "_digest", "_ids", "_handles"))


def said_values(text: str, spans: Sequence[tuple[str, int, int]]) -> dict[str, set[str]]:
    """The values another text may repeat of what the detector found in ``text``: each span
    without what the text put around it (`_bare`; a pass phrase whole) and its value tokens
    (`span_entries`), normalized, with the forms they were said in. A plain word is none:
    ordinary text and a request's own fields say it too, so it counts only beside its label."""
    said = [text[slice(*_bare(text, start, end))] for _, start, end in spans]
    said.extend(entry[1] for entry in span_entries(text, spans))
    values: dict[str, set[str]] = {}
    for form in said:
        value = value_of(form)
        if value is not None and (value.isdigit() or not is_plain(value)):
            values.setdefault(value, set()).update((form, value))
    return values


_ENDS: Final = ".,;:\u3002\uff0c\uff1b\uff1a\u3001\u2026\uff01\uff1f"
"""What a sentence sets after a value. ASCII ``!`` and ``?`` are not here: they end many
passwords."""
_QUOTES: Final = {'"': '"', "'": "'", "`": "`", "\u201d": "\u201c", "\u2019": "\u2018",
                  "\u00bb": "\u00ab", "\u300d": "\u300c", "\u300f": "\u300e"}
"""What closes a quotation or a piece of code, with what opens it."""
_BRACKETS: Final = {")": "(", "]": "[", "}": "{", ">": "<", "\uff09": "\uff08",
                    "\u3011": "\u3010"}
_PAIRS: Final = {**_QUOTES, **_BRACKETS, "*": "*", "_": "_", "~": "~"}


def _opened(text: str, at: int, mark: str) -> bool:
    """Whether the pair that ``mark`` closes was opened before ``at`` on its line."""
    opening = _PAIRS[mark]
    found = text.rfind(opening, 0, at)
    if found < 0 or text.find("\n", found, at) >= 0:
        return False
    if opening != mark:
        return text.find(mark, found, at) < 0
    return not text[found + 1].isspace() and not text[found - 1:found].isalnum()


def _bare(text: str, start: int, end: int) -> tuple[int, int]:
    """The span without what the text put around its value: a stop that ends the sentence,
    the quotation, code or emphasis marks the value stands in, and a mark that closes what was
    opened before it ("(the password is X)"). Any other mark may be a character of the value
    ("Marigold77!"), and within quotation marks each one is."""
    low, high = start, end
    while low < high and text[low].isspace():
        low += 1
    while low < high:
        last, after = text[high - 1], text[high:high + 1]
        if low and after in _QUOTES and text[low - 1] == _QUOTES[after]:
            break
        if last.isspace() or last in _ENDS:
            high -= 1
        elif last not in _PAIRS:
            break
        elif last not in _BRACKETS and high - low > 1 and text[low] == _PAIRS[last]:
            low, high = low + 1, high - 1
        elif (last not in _BRACKETS or text.count(last, low, high) > text.count(
                _BRACKETS[last], low, high)) and _opened(text, low, last):
            high -= 1
        else:
            break
    return (low, high) if low < high else (start, end)


@dataclass
class SecretScrubbing:
    """The placeholders one provider request issued, for restoring its reply.

    Equal values get one placeholder and different values different ones, within this
    request only, wherever they stand: in a text, an identifier or an object key. The whole
    request is read first (`read`, `read_leaves`): a value the detector recognizes beside its
    label in one text is replaced in every text (`said_values`), so a source that says it another
    way and the statement made of it show the model the same placeholder. A placeholder
    stands for the value alone and for the whole of it (`_alone`).
    """

    matcher: SecretMatcher
    originals: dict[str, str] = field(default_factory=dict[str, str])
    _assigned: dict[str, str] = field(default_factory=dict[str, str])
    _taken: set[str] = field(default_factory=set[str])
    _found: dict[str, list[tuple[str, int, int]]] = field(
        default_factory=dict[str, list[tuple[str, int, int]]], repr=False)
    _values: dict[str, set[str]] = field(default_factory=dict[str, set[str]], repr=False)
    _alike: SecretMatcher | None = field(default=None, repr=False)
    _names: SecretMatcher | None = field(default=None, repr=False)

    def read(self, text: str) -> None:
        """Take in one outgoing text: the values the detector finds in it, and the
        placeholders it holds already, which are never issued."""
        self._taken.update(_PLACEHOLDER.findall(text))
        if text not in self._found:
            spans = self._found[text] = self.matcher.recognized(text)
            if spans:
                for value, forms in said_values(text, spans).items():
                    self._values.setdefault(value, set()).update(forms)
                self._alike = None

    def follow(self, matcher: SecretMatcher) -> None:
        """Look for the values of ``matcher`` from now on: more may be registered since. The
        placeholders issued stay."""
        if matcher is not self.matcher:
            self.matcher, self._names = matcher, None

    def alone(self) -> SecretScrubbing:
        """The same values with placeholders numbered anew: for one input of an embedding
        request, whose vector depends on its text and not on its place in the batch."""
        return SecretScrubbing(self.matcher, _found=self._found, _values=self._values,
                               _alike=self._repeated())

    def _repeated(self) -> SecretMatcher:
        """Finds the values read so far wherever a text of the request says them."""
        if self._alike is None:
            self._alike = SecretMatcher.holding(
                form for forms in self._values.values() for form in forms)
        return self._alike

    def _placeholder(self, original: str) -> str:
        found = self._assigned.get(original)
        if found is not None:
            return found
        index = len(self.originals) + 1
        while (token := placeholder("secret", index)) in self._taken:
            index += 1
        self._taken.add(token)
        self._assigned[original] = token
        self.originals[token] = original
        return token

    def scrub(self, text: str) -> str:
        self.read(text)
        return self._written(text, merge([
            *self._found[text], *self.matcher.registered(text),
            *self._repeated().registered(text)]))

    def scrub_name(self, text: str) -> str:
        """``text``, an identifier or an object key, with every registered value (forgotten
        ones too) replaced and nothing the detector alone recognizes: a real id or digest
        stays as it is, a kept value copied into one does not."""
        if self._names is None:
            self._names = replace(self.matcher, detect=False, pieces=())
        return self._written(text, self._names.spans(text))

    def _alone(self, text: str, start: int, end: int) -> tuple[int, int]:
        """The part of a found span that is the value: the longest form of it this request
        says beside its label, else the span as `_bare` reads it."""
        start, end = _bare(text, start, end)
        forms = self._values.get(normalize_value(text[start:end]), ())
        for form in sorted(forms, key=len, reverse=True):
            if (at := text.find(form, start, end)) >= 0:
                return at, at + len(form)
        return start, end

    def _written(self, text: str, spans: list[tuple[str, int, int]]) -> str:
        if not spans:
            return text
        pieces: list[str] = []
        cursor = 0
        for _, start, end in spans:
            start, end = self._alone(text, start, end)
            pieces.extend((text[cursor:start], self._placeholder(text[start:end])))
            cursor = end
        pieces.append(text[cursor:])
        return "".join(pieces)

    def restore(self, text: str, allowed: Set[str] | None = None) -> str:
        """``text`` with the placeholders this request issued put back; with ``allowed``,
        only those placeholders, every other one left as written."""
        if not self.originals:
            return text

        def put(match: re.Match[str]) -> str:
            token = match.group(0)
            if allowed is not None and token not in allowed:
                return token
            return self.originals.get(token, token)

        return _PLACEHOLDER.sub(put, text)

    def issued_in(self, text: str) -> set[str]:
        """The placeholders this request issued that ``text`` holds."""
        return {token for token in _PLACEHOLDER.findall(text) if token in self.originals}

    @property
    def replaced(self) -> int:
        return len(self.originals)

    def scrub_leaves(self, value: object, *, name: bool = False) -> tuple[object, bool]:
        """Scrub every string leaf of a JSON value (`scrub`), and every object key and every
        leaf under an identifier key as a name (`scrub_name`): a model may alias a kept
        value into either, so neither passes unread."""
        if isinstance(value, str):
            scrubbed = self.scrub_name(value) if name else self.scrub(value)
            return scrubbed, scrubbed != value
        if isinstance(value, list):
            changed = False
            items: list[object] = []
            for item in cast(list[object], value):
                new, moved = self.scrub_leaves(item, name=name)
                items.append(new)
                changed = changed or moved
            return items, changed
        if isinstance(value, dict):
            changed = False
            fields: dict[str, object] = {}
            for key, item in cast(dict[str, object], value).items():
                written = self.scrub_name(key)
                new, moved = self.scrub_leaves(item, name=name or _id_key(key))
                fields[written] = new
                changed = changed or moved or written != key
            return fields, changed
        return value, False

    def restore_leaves(self, value: object, allowed: Set[str] | None = None) -> object:
        """Every string leaf of a JSON value restored (`restore`, with ``allowed``)."""
        if isinstance(value, str):
            return self.restore(value, allowed)
        if isinstance(value, list):
            return [self.restore_leaves(item, allowed) for item in cast(list[object], value)]
        if isinstance(value, dict):
            return {key: self.restore_leaves(item, allowed)
                    for key, item in cast(dict[str, object], value).items()}
        return value

    def read_leaves(self, value: object, *, name: bool = False) -> None:
        """`read` every string leaf of a JSON value; of an object key and of a leaf under an
        identifier key only the placeholders, as `scrub_leaves` writes them."""
        if isinstance(value, str):
            if name:
                self._taken.update(_PLACEHOLDER.findall(value))
            else:
                self.read(value)
        elif isinstance(value, list):
            for item in cast(list[object], value):
                self.read_leaves(item, name=name)
        elif isinstance(value, dict):
            for key, item in cast(dict[str, object], value).items():
                self.read_leaves(key, name=True)
                self.read_leaves(item, name=name or _id_key(key))


def _fact_texts(fact: Mapping[str, Any], key: str) -> list[str]:
    value = fact.get(key)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        texts: list[str] = []
        for item in cast(list[object], value):
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict):
                texts.extend(text for text in cast(dict[str, object], item).values()
                             if isinstance(text, str))
        return texts
    return []


def _quotes(fact: Mapping[str, Any]) -> list[dict[str, Any]]:
    quotes: list[dict[str, Any]] = []
    groups = fact.get("support_groups")
    if isinstance(groups, list):
        for group in cast(list[object], groups):
            items = cast(dict[str, Any], group).get("quotes") if isinstance(group, dict) else None
            if isinstance(items, list):
                quotes.extend(cast(dict[str, Any], item) for item in cast(list[object], items)
                              if isinstance(item, dict))
    return quotes


@dataclass(frozen=True)
class ExtractionTexts:
    """The texts of one extraction request, scrubbed, that its reply may take values from:
    each listed memory's texts by its handle, every source's text, and the fresh sources'
    (the request's own batch)."""

    memories: Mapping[str, tuple[str, ...]]
    sources: tuple[str, ...]
    fresh: tuple[str, ...]


def restore_reply(document: object, scrubbing: SecretScrubbing,
                  request: ExtractionTexts | None = None) -> tuple[object, int]:
    """Restore a chat reply's JSON leaves, refusing swapped placeholders.

    For an extraction reply (``facts``), each placeholder a fact's statement, keywords or
    naming holds must occur in that fact's own quotes, and one its ``corrects_text`` holds
    in its quotes or in the texts of a memory it revises; a fact that fails is returned
    unrestored with every quote replaced by `REFUSED_QUOTE`, which no source holds, so the
    quote check refuses exactly that fact.

    With ``request`` (an extraction request's texts), each string gets back only the
    placeholders it may take: a fact's quotes those of any source, its statement, keywords
    and naming those of its quotes, its ``corrects_text`` those and the revised memories',
    its other fields (time, sensitivity) those of its quotes or of the fresh sources, and
    every other string of the reply (new entities, unresolved referents) those of the
    fresh sources only. A placeholder that names a value of another memory or of an
    earlier batch stays as written. A reply to any other request (a judge's, a reader's)
    gets every placeholder back.

    Returns:
        The restored document and how many facts were refused.
    """
    if not isinstance(document, dict) or not isinstance(
            cast(dict[str, Any], document).get("facts"), list):
        return scrubbing.restore_leaves(cast(object, document)), 0

    def issued(texts: Iterable[str]) -> set[str]:
        return set[str]().union(*(scrubbing.issued_in(text) for text in texts))

    sources = None if request is None else issued(request.sources)
    fresh = None if request is None else issued(request.fresh)
    refused = 0
    reply = cast(dict[str, Any], document)
    facts: list[object] = []
    for fact in cast(list[object], reply["facts"]):
        if not isinstance(fact, dict):
            facts.append(fact)
            continue
        values = cast(dict[str, Any], fact)
        quoted = issued(text for quote in _quotes(values)
                        if isinstance(text := quote.get("quote"), str))
        if sources is not None:
            quoted &= sources
        told = issued(text for key in ("statement", "keywords", "naming")
                      for text in _fact_texts(values, key))
        corrected = issued(_fact_texts(values, "corrects_text"))
        revised = set[str]() if request is None else issued(
            text for handle in cast(list[object], values.get("revises") or [])
            if isinstance(handle, str) for text in request.memories.get(handle, ()))
        if told <= quoted and corrected <= quoted | revised:
            allowed: dict[str, set[str] | None] = {
                "support_groups": sources, "statement": quoted, "keywords": quoted,
                "naming": quoted, "corrects_text": quoted | revised}
            other = None if fresh is None else quoted | fresh
            facts.append({key: scrubbing.restore_leaves(item, allowed.get(key, other))
                          for key, item in values.items()})
            continue
        refused += 1
        facts.append({**values, "support_groups": [
            {**group, "quotes": [{**quote, "quote": REFUSED_QUOTE} for quote in _quotes(
                {"support_groups": [group]})]}
            for group in cast(list[dict[str, Any]], values.get("support_groups") or [])]})
    rest: dict[str, Any] = {key: item for key, item in reply.items() if key != "facts"}
    restored = cast(dict[str, Any], scrubbing.restore_leaves(rest, fresh))
    restored["facts"] = facts
    return {key: restored[key] for key in reply}, refused
