"""Deterministic line-start speaker labels: the code-settled part.

A transcript written into message text names each turn with a line-leading
``Name:`` label. This module finds those labels in the readable text of one
message and settles each one without a model call:

- ``speaker`` when the name equals the message's metadata speaker under
  ``name_norm``, or when it is a generic user form (``User:``) on a message
  without a metadata speaker, which can only designate the authenticated user;
- ``ambiguous`` otherwise: the label opens a turn whose speaker nobody may
  infer until a model pass settles it.

The grammar reads a label at the start of the message or of a line, after
optional spaces: a name, optional spaces, then a colon that ends the line or
is followed by whitespace (a full-width colon may be followed by anything, as
CJK text sets no space after it). It refuses:

- a colon inside a sentence, as only a line start can open a label, and
  a run of words that do not look like a name (a lowercase word that is not a
  name particle, a digit embedded in a word, or a sentence word such as ``Dear`` or
  ``Then``);
- times (``10:30``) and URLs (``https://``), whose colon is followed by text;
- a short list of non-name prefixes such as ``Note:``, ``P.S.:``, ``Q:`` and
  ``Update:``;
- a heading whose last word is a heading noun (``Action Items:``), and a CJK
  phrase holding a pronoun or particle that no personal name contains;
- a line start inside a quotation opened on an earlier line and closed later;
- a name of more than four words or eight tokens, or one that is not a name.

In an AMLB speaker slot, a name may end in one separate number or ``#number``
(``Speaker 2``). Outside an envelope, metadata must confirm a numbered name:
capitalisation alone cannot distinguish it from a numbered heading. A bare
``#number`` is accepted only in an envelope. Bare numerals and calendar dates
are not speaker labels.

An AMLB envelope header (``core/envelope.py``) at a line start is transparent:
the label is read after it, so ``[set][session_1][D1:2][text] Name:`` is found
like ``Name:``. The label's range then begins at the header, so the turn it opens
covers its own framing and a header never forms a source of its own. The
envelope's format places the turn's speaker in exactly that slot, so on a message
without a metadata speaker the label is settled ``speaker`` in code, with no
model pass; a metadata speaker still confirms or contradicts it. An envelope
label that only restates the message's wire role (``User:`` on a user message,
``Assistant:`` on an assistant message) names no one the role does not already
name, and is not a label: such a message reads as before.

A label whose name is the metadata speaker's needs only to be a name under
the name rules: the metadata confirms it, so a lowercase handle such as ``kit_99:`` is a
label of its own message.

A label it locates at worst blocks inheritance (``ambiguous``), while a label
it misses lets the previous speaker run on, so the exclusions stay narrow: an
opening quotation mark that is never closed (the apostrophe of ``'90s``)
quotes nothing.

Labels are read through ``render_masked``, so a label is never read in
withheld or unreadable text.

`label_view` is the one deterministic view builder: the locator plus
the durable model decisions (``store/source_labels.py`` stores and reads them)
for the labels the locator leaves ``ambiguous``, matched by exact byte range.
It calls no provider, and a located label without a decision stays
``ambiguous``.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from quotemem.core.add_read_view import (
    EntityRecord,
    EvidenceRecord,
    MessageKey,
    MessageRecord,
)
from quotemem.core.entities import EvidenceKind
from quotemem.core.envelope import envelope_end
from quotemem.core.readability import WITHHELD_MARKER, MaskedText, Readability
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT, MESSAGE_ROLE_USER
from quotemem.core.source_labels import SourceLabelState
from quotemem.core.statement import (
    COMBINING_MARKS,
    LABEL_MAX_TOKENS,
    bound_length,
    is_name,
    label_speaker_key,
    name_norm,
    token_contained,
    token_seq,
)
from quotemem.core.written_names import fold
from quotemem.ingestion.agent_provenance import session_host
from quotemem.ingestion.alias_naming import addressed_aliases
from quotemem.ingestion.boundary import placeholder_at, recognized_credential_value_spans
from quotemem.ingestion.catalog import Catalog
from quotemem.ingestion.source_assertion_tokens import assertion_tokens
from quotemem.ingestion.sources import (
    GENERIC_USER_FORMS,
    LabelState,
    LabelView,
    MessageLabels,
    RenderedSource,
    TurnLabel,
    message_key,
)

LABEL_MAX_WORDS: Final = 4
"""Words of a label name, so a sentence ending in a colon is not a name."""

NON_NAME_PREFIXES: Final = frozenset({
    # Notes, postscripts and asides.
    "btw", "caution", "edit", "edited", "fyi", "hint", "important", "n b", "nb", "note",
    "notes", "p p s", "p s", "pps", "ps", "reminder", "tip", "tips", "tl dr", "tldr", "todo",
    "update", "warning",
    # Questions, answers and list heads.
    "a", "actually", "agenda", "answer", "conclusion", "cons", "correcting", "correction",
    "example", "goal", "how", "plan", "pros", "q", "question", "result", "step", "steps",
    "summary", "what", "when", "where", "who", "why",
    # Message and form fields.
    "address", "bcc", "cc", "date", "e mail", "email", "error", "fw", "fwd", "input", "link",
    "location", "name", "output", "phone", "price", "re", "source", "status", "subject",
    "tel", "time", "total", "url", "website",
    # Days and times of day.
    "afternoon", "evening", "friday", "monday", "morning", "saturday", "sunday", "thursday",
    "today", "tomorrow", "tonight", "tuesday", "wednesday", "yesterday",
    # Chinese, Japanese and Korean notes, corrections, questions, answers and list heads.
    "\u5907 \u6ce8", "\u9644 \u8a00", "\u66f4 \u65b0", "\u95ee", "\u7b54", "\u95ee \u9898",
    "\u7b54 \u6848", "\u63d0 \u793a", "\u6ce8", "\u6ce8 \u610f", "\u603b \u7ed3",
    "\u30e1 \u30e2", "\u8cea \u554f", "\u7b54 \u3048", "\ucc38 \uace0", "\uc9c8 \ubb38",
    "\ub2f5", "\u66f4 \u6b63", "\u7ea0 \u6b63", "\u8865 \u5145", "\u8bf4 \u660e",
    "\u4f8b \u5982", "\u6bd4 \u5982", "\u539f \u56e0", "\u7ed3 \u679c", "\u8a02 \u6b63",
    "\u8ffd \u8a18", "\uc815 \uc815", "\ucd94 \uc2e0", "\uc694 \uc57d",
})
"""``name_norm`` forms of common line prefixes that are never a speaker's name."""

ROLE_FORMS: Final = {
    "user": GENERIC_USER_FORMS, "assistant": frozenset({"assistant", "the assistant"}),
}
"""``name_norm`` forms that restate a wire role; an envelope label of its own role is no label."""

HEADING_NOUNS: Final = frozenset({
    "agenda", "answers", "checklist", "conclusions", "contents", "decisions", "deliverables",
    "details", "findings", "goals", "guidelines", "highlights", "ideas", "ingredients",
    "instructions", "issues", "itinerary", "items", "learnings", "lessons", "notes",
    "objectives", "options", "overview", "points", "priorities", "questions",
    "recap", "recommendations", "reminders", "requirements", "results", "risks", "schedule",
    "steps", "summary", "takeaways", "tasks", "thoughts", "timeline", "todos", "updates",
})
"""``name_norm`` forms of the last word of a heading (``Action Items:``, ``Key Takeaways:``).

A line-start label whose last word is one of them reads as a heading, never a
name: settling it in code saves the model pass a call it would decide
``content``. Each is a common noun of lists and notes, not a surname.
"""

CJK_FUNCTION_CHARACTERS: Final = frozenset("们的着吗呢吧啊呀么我你您她他它")
"""Chinese pronouns and particles that no personal name contains.

A CJK run before a colon that holds one is a phrase, not a name.
Characters that also occur in names (``了``, ``过``, ``在``) are left out.
"""

CJK_ASIDE_PHRASES: Final = ("一下", "一句")
"""Chinese verbal measure phrases that no personal name contains.

Under the ``user-role-v1`` self-identity rule a label whose name holds one reads as
``content`` whatever the label call decided (`decided_turns`): ``更正一下：``,
``补充一下：`` and ``插一句：`` introduce the user's own words. The label call took
``更正一下：`` for a speaker in about one agent Add of two, so the move it introduced was
refused ``user_unattested``. The locator itself is unchanged, so the
benchmark modes locate and decide such a label as before.
"""

NAME_PARTICLES: Final = frozenset({
    "al", "bin", "binti", "da", "das", "de", "del", "della", "den", "der", "di", "do", "dos",
    "du", "el", "la", "le", "ter", "ten", "van", "von", "y",
})
"""Lowercase words a name may contain after its first word (the ``van`` of a Dutch surname)."""

SENTENCE_WORDS: Final = frozenset({
    "about", "after", "and", "as", "at", "because", "before", "but", "by", "dear", "for",
    "from", "hello", "hey", "hi", "i", "if", "in", "is", "it", "me", "my", "of", "on", "or",
    "our", "that", "the", "their", "then", "these", "they", "this", "those", "to", "was", "we",
    "when", "with", "you", "your",
})
"""Words no name contains, even capitalised at a sentence start (``Dear Odile:``, ``Then Odile:``).

Articles, pronouns, conjunctions, prepositions and greetings; words that are also
common surnames (``An``, ``So``) are left out, as a missed label is the costlier error.
"""

_NUMBERED_NON_NAMES: Final = frozenset({
    "jan", "january", "feb", "february", "mar", "march", "apr", "april", "may",
    "jun", "june", "jul", "july", "aug", "august", "sep", "sept", "september",
    "oct", "october", "nov", "november", "dec", "december", "score", "ratio",
})
"""Calendar dates and numeric fields must not become names through a numeric suffix."""

_LABEL = re.compile(
    r"[ \t\u00a0\u3000]*(?P<name>#[0-9]+|[^\W\d_]"
    rf"(?:[\w{COMBINING_MARKS}.'\u2019\u00b7\u30fb\- ]*[\w{COMBINING_MARKS}.])?(?: +#[0-9]+)?)"
    r"[ \t]*(?P<colon>[:\uff1a])",
)
"""A line-start name and colon. A name keeps its combining marks, so a
Devanagari, Bengali, Thai or vocalized Arabic name is a label name."""
_PAIRS: Final = {
    '"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "\u300c": "\u300d",
    "\u300e": "\u300f",
}
_MARKS: Final = frozenset(_PAIRS) | frozenset(_PAIRS.values())
_MARK: Final = re.compile("[" + re.escape("".join(sorted(_MARKS))) + "]")
_APOSTROPHES: Final = frozenset({"'", "\u2019"})


@dataclass(frozen=True, slots=True)
class LabelMatch:
    """One label found in a text, in character offsets of that text.

    Attributes:
        start (int): The first character of the label: its envelope header if
            one opens the line, else its name.
        end (int): The character after the colon.
        name (str): The name as written, without surrounding spaces or header.
        framed (bool): An envelope header opens the label's line.
    """

    start: int
    end: int
    name: str
    framed: bool = False


def _quote_changes(text: str) -> tuple[int, ...]:
    """Offsets of the opening and closing mark of every quotation, in text order.

    The quotation rule: a quotation runs from an opening mark to the next
    matching closing mark, and other marks inside it change nothing; a mark
    after a backslash and an apostrophe between two alphanumerics (``don't``)
    are not marks. Two changes keep a mark that cannot open from hiding the
    rest of the message: an apostrophe after an alphanumeric (``the dogs'``)
    never opens, and an opening mark with no closing mark after it opens
    nothing.
    """
    marks: list[tuple[int, str]] = []
    for mark in _MARK.finditer(text):
        index, char = mark.start(), mark.group()
        if index and text[index - 1] == "\\":
            continue
        if char in _APOSTROPHES and 0 < index < len(text) - 1 and (
            text[index - 1].isalnum() and text[index + 1].isalnum()
        ):
            continue
        marks.append((index, char))
    closers: dict[str, list[int]] = {}
    for index, char in marks:
        closers.setdefault(char, []).append(index)
    changes: list[int] = []
    closed = -1
    for index, char in marks:
        if index <= closed or char not in _PAIRS:
            continue
        if char in _APOSTROPHES and index and text[index - 1].isalnum():
            continue
        candidates = closers.get(_PAIRS[char], [])
        found = bisect_right(candidates, index)
        if found < len(candidates):
            closed = candidates[found]
            changes.extend((index, closed))
    return tuple(changes)


def _word_is_name(word: str, *, first: bool) -> bool:
    """Whether a word can be part of a name: letters, no digit, capitalised or uncased (CJK).

    A lowercase word is a name word only as a particle after the first word, and
    a word of `SENTENCE_WORDS` never is.
    """
    letters = [char for char in word if char.isalpha()]
    if not letters or any(char.isdigit() for char in word) or word.casefold() in SENTENCE_WORDS:
        return False
    return not letters[0].islower() or (not first and word.casefold() in NAME_PARTICLES)


def _addressee(text: str) -> str | None:
    """Read a possible name in the opening address, never in the body of a reply."""
    words = assertion_tokens(text[:64])
    if len(words) < 2 or not token_seq(words[0].text):
        return None
    # A standalone English exclamation ("Wow!") is too weak. Accept a
    # name after an opener, with an optional comma, or an uncased name.
    index = 2 if fold(words[1].text) == "," else 1
    if not words[0].text.isascii() and fold(words[1].text) in ",!?":
        index = 0
    if index + 1 >= len(words) or fold(words[index + 1].text) not in ",.!?":
        return None
    name = words[index].text
    if any(name_norm(name) in forms for forms in ROLE_FORMS.values()):
        return None
    return name if _names_a_speaker(name, None, framed=False) else None


def reciprocal_dialogue(sources: Sequence[RenderedSource], catalog: Catalog) -> bool:
    """Whether two alternating voices repeatedly address one another by distinct names.

    This only changes the role shown to extraction. An address never binds
    an identity, assigns a name or changes the evidence used for admission.
    """
    if catalog.truncated or len(catalog.entries) < 2:
        return False
    addressed: dict[str, Counter[str]] = {
        MESSAGE_ROLE_USER: Counter(), MESSAGE_ROLE_ASSISTANT: Counter(),
    }
    previous = None
    for source in sources:
        if not source.fresh:
            continue
        role = source.role
        if (role not in addressed or role == previous or source.run.label is not None
                or source.attribution.speaker is not None or source.attribution.speaker_conflict
                or source.attribution.participant_key is not None
                or source.attribution.authenticated_self != (role == MESSAGE_ROLE_USER)
                or WITHHELD_MARKER in source.text):
            return False
        previous = role
        if name := _addressee(source.text):
            addressed[role][name_norm(name)] += 1
    names = [{name for name, n in counts.items() if n >= 2} for counts in addressed.values()]
    if not all(len(group) == 1 for group in names) or not names[0].isdisjoint(names[1]):
        return False
    # An opening address names the listener. Without a prior identity the
    # extractor can easily assign the reply to its own addressee instead.
    people = [entry for entry in catalog.entries
              if any(row.name_norm in names[0] for row in entry.names + entry.labels)]
    return (len(people) == 1 and people[0].kind != "user"
            and people[0].entity_type == "person" and people[0].entity_id is not None)


def _head(parts: Sequence[EvidenceRecord]) -> EvidenceRecord | None:
    """The first part of a message that is not erased; it carries the message metadata."""
    placed = [part for part in parts if part.state != "erased"]
    return min(placed, key=lambda part: part.part_no) if placed else None


@dataclass(frozen=True, slots=True)
class _Addresses:
    """Addresses from a single readable two-voice exchange."""

    mine: Counter[str]
    theirs: Counter[str]
    written: dict[str, str]
    aliases: set[frozenset[str]]
    replies: list[str]
    reciprocal_opening: bool

    def same_listener(self, first: str, second: str) -> bool:
        """Require a direct alias or a short form with no competing reference.

        A shared initial alone is insufficient. If the other voice refers to
        either name, even a full prefix can be a different person in the room.
        """
        if first == second or frozenset((first, second)) in self.aliases:
            return True
        short, long = sorted((first, second), key=len)
        return (len(short) > 1 and long.startswith(short)
                and not any(token_contained(name, reply)
                            for reply in self.replies for name in (first, second)))


def _addresses(
    messages: Sequence[MessageRecord], labels: LabelView, read: Readability,
    *, speaker: str | None = None,
) -> _Addresses | None:
    """Whom the two voices of one request address in a plain two-voice exchange.

    The request must be nothing but two alternating voices, the authenticated user and
    the assistant slot, without labels or withheld text. Only a matching
    explicit second speaker may be present.
    Count only opening addresses. Keep replies for checking whether the listener
    also uses an addressed name elsewhere in the conversation.
    """
    addressed: dict[str, Counter[str]] = {
        MESSAGE_ROLE_USER: Counter(), MESSAGE_ROLE_ASSISTANT: Counter(),
    }
    written: dict[str, str] = {}
    texts: list[str] = []
    replies: list[str] = []
    openers: list[str] = []
    previous: str | None = None
    for message in messages:
        head = _head(message.parts)
        if head is None:
            return None
        role = head.role
        text = read.render_masked(message.parts).text
        if (role not in addressed or role == previous or labels.turns(message.key)
                or head.source_participant is not None
                or WITHHELD_MARKER in text):
            return None
        if head.speaker_entity is not None and (
                role != MESSAGE_ROLE_ASSISTANT or speaker is None
                or name_norm(head.speaker_entity) != speaker):
            return None
        previous = role
        texts.append(text)
        if role == MESSAGE_ROLE_ASSISTANT:
            replies.append(text)
        if name := _addressee(text):
            addressed[role][name_norm(name)] += 1
            if len(texts) <= 2:
                openers.append(fold(assertion_tokens(text[:64])[0].text))
            if role == MESSAGE_ROLE_USER:
                written.setdefault(name_norm(name), name)
    return _Addresses(addressed[MESSAGE_ROLE_USER], addressed[MESSAGE_ROLE_ASSISTANT],
                      written, addressed_aliases(texts, written), replies,
                      len(texts) >= 4 and len(openers) == 2 and openers[0] == openers[1])


def _counterpart(
    addresses: _Addresses, met: Callable[[str], bool],
    meetings: dict[tuple[str, str], set[str]], occupied: Callable[[str], bool],
) -> str | None:
    """Choose the listener before consulting earlier greetings.

    A bystander can receive a greeting too. A stored speaker or a speaker
    from a pending request can take the current listener's place only if
    the exchange supports both names for that listener. A borrowed decision
    never teaches another alias.
    """
    mine, theirs = addresses.mine, addresses.theirs
    repeated = [{name for name, count in counts.items() if count >= 2}
                for counts in (mine, theirs)]
    # A previous meeting cannot resolve two competing voices in today's replies.
    if not mine.keys().isdisjoint(theirs):
        return None
    callers = repeated[1] or theirs.keys()
    if len(callers) > 1:
        longest = max(callers, key=len)
        if any(len(name) < 2 or not longest.startswith(name) for name in callers):
            return None
    known = [name for name in mine if met(name)]
    if len(known) > 1:
        return None
    # A single known listener needs no second introduction. When several
    # names are equally prominent, each must point directly to that listener.
    if known and all(addresses.same_listener(known[0], name)
                     for name in repeated[0] or mine.keys()):
        return known[0]
    # Matching opening addresses locate both roles. Require a further address
    # in another exchange and no competing name on either side.
    if (addresses.reciprocal_opening and len(mine) == len(theirs) == 1
            and any(repeated) and not all(repeated)):
        return next(iter(mine))
    if not all(len(group) == 1 for group in repeated):
        return None
    (listener,), (speaker,) = repeated
    if any(map(occupied, mine)):
        return listener
    earlier = meetings.get((speaker, listener), set()) & mine.keys()
    matches = [name for name in earlier if addresses.same_listener(name, listener)]
    if matches:
        return matches[0] if len(matches) == 1 else None
    for address in mine:
        meetings.setdefault((speaker, address), set()).add(listener)
    return listener


def _named(
    messages: Sequence[MessageRecord], labels: LabelView,
) -> dict[MessageKey, tuple[EvidenceRecord, str]]:
    """The assistant-slot messages whose caller names their speaker, each with its head
    part and that name: a metadata ``speaker`` that restates no wire role, without a
    participant tuple or a written label."""
    found: dict[MessageKey, tuple[EvidenceRecord, str]] = {}
    for message in messages:
        head = _head(message.parts)
        if (head is None or head.role != MESSAGE_ROLE_ASSISTANT or not head.speaker_entity
                or head.source_participant is not None or labels.turns(message.key)
                or not name_norm(head.speaker_entity)
                or any(name_norm(head.speaker_entity) in forms for forms in ROLE_FORMS.values())):
            continue
        found[message.key] = (head, head.speaker_entity)
    return found


def _complete_speakers(
    messages: Sequence[MessageRecord], labels: LabelView, read: Readability,
    named: dict[MessageKey, tuple[EvidenceRecord, str]],
) -> None:
    """Fill only unnamed replies supported by the caller and reciprocal addresses."""
    names = {name_norm(name) for _, name in named.values()}
    if len(names) != 1:
        return
    (norm,) = names
    missing = [(message.key, head) for message in messages if message.key not in named
               and (head := _head(message.parts)) is not None
               and head.role == MESSAGE_ROLE_ASSISTANT and head.speaker_entity is None]
    if not missing:
        return
    found = _addresses(messages, labels, read, speaker=norm)
    if (found is None or set(found.mine) != {norm} or len(found.theirs) != 1
            or norm in found.theirs):
        return
    _, name = next(iter(named.values()))
    for key, head in missing:
        named[key] = (head, name)


@dataclass(frozen=True, slots=True)
class DialogueLabels:
    """A `LabelView` with the speaker a dialogue settles for whole messages.

    Attributes:
        base (LabelView): The written labels: the locator and the durable decisions.
        speakers (Mapping[MessageKey, TurnLabel]): By message of the assistant slot, the
            implicit ``speaker`` label of the person who speaks it (`dialogue_labels`).
    """

    base: LabelView
    speakers: Mapping[MessageKey, TurnLabel]

    def turns(self, message: MessageKey) -> Sequence[TurnLabel]:
        """Return the message's implicit speaker label, else its written labels."""
        found = self.speakers.get(message)
        return self.base.turns(message) if found is None else (found,)


def dialogue_labels(
    messages: Sequence[MessageRecord], labels: LabelView, read: Readability,
    scope_id: str, entities: Callable[[], Iterable[EntityRecord]],
    participant: Callable[[str], EntityRecord | None],
) -> LabelView:
    """Give the second voice of a two-person conversation its speaker.

    A conversation between the user and another person arrives as user and assistant
    messages. Nothing in a message says who speaks the assistant slot, so its turns had
    no speaker, no participant and no catalog entry, and extraction read them as an
    assistant's. Where the turns of one request address each other by two names, or the
    user addresses a person the scope met that way before (`_counterpart`), each
    assistant-slot message gets an implicit ``speaker`` label with the name the user
    calls that person. From there the message is a labelled speaker's
    turn like a written ``Name:`` line: one participant per scope and name
    (``label_speaker_key``), a catalog entry, a speaker and handle on the extraction
    request, and the same attribution for the judge.

    A caller may name that person itself: an assistant-slot message whose metadata
    carries a ``speaker`` and no participant tuple had a name but no participant either,
    so it gets the same implicit label under the name the caller gave. Fill a
    missing label only if both voices address each other unambiguously and
    every supplied name agrees with the user's address.

    It settles nothing in an AI agent's session (``agent_provenance.session_host``),
    where the assistant is never a second person, and nothing while a stored entity
    other than that participant bears the name: then the person is already known under
    another identity, which a second one must not split.

    Args:
        messages (Sequence[MessageRecord]): The owner's messages in order; the messages
            of one request are consecutive.
        labels (LabelView): Their written labels.
        read (Readability): The read their text is rendered under.
        scope_id (str): The scope, which keys a labelled speaker.
        entities (Callable[[], Iterable[EntityRecord]]): Reads the scope's active
            entities; called only when a request is such a dialogue.
        participant (Callable[[str], EntityRecord | None]): The scope's active participant
            with a key (``AddReadView.participant``).

    Returns:
        LabelView: ``labels``, or a `DialogueLabels` over it.
    """
    speakers: dict[MessageKey, TurnLabel] = {}
    borne: dict[str, set[str | None]] | None = None

    def bearers(norm: str) -> set[str | None]:
        """Load names only if a request actually identifies a speaker."""
        nonlocal borne
        if borne is None:
            borne = {}
            for record in entities():
                for row in (*record.names, *record.labels):
                    borne.setdefault(row.name_norm, set()).add(record.participant_key)
        return borne.get(norm, set())

    meetings: dict[tuple[str, str], set[str]] = {}
    requests: dict[tuple[str, str], list[MessageRecord]] = {}
    for message in messages:
        requests.setdefault((message.key.session_id, message.key.request_id), []).append(message)
    for (session_id, _request), members in requests.items():
        if session_host(session_id) is not None:
            continue
        named = _named(members, labels)
        if named:
            _complete_speakers(members, labels, read, named)
        else:
            found = _addresses(members, labels, read)
            if found is None:
                continue
            written = found.written

            def met(norm: str, written: Mapping[str, str] = written) -> bool:
                return participant(label_speaker_key(scope_id, written[norm])) is not None

            norm = _counterpart(found, met, meetings, lambda name: bool(bearers(name)))
            if norm is None:
                continue
            named = {message.key: (head, written[norm]) for message in members
                     if (head := _head(message.parts)) is not None
                     and head.role == MESSAGE_ROLE_ASSISTANT}
        for key, (head, name) in named.items():
            if not bearers(name_norm(name)) - {label_speaker_key(scope_id, name)}:
                speakers[key] = TurnLabel(head.byte_start, head.byte_start, name, "speaker")
    return DialogueLabels(labels, speakers) if speakers else labels


def _names_a_speaker(name: str, speaker: str | None, *, framed: bool) -> bool:
    """Whether a line-start ``name:`` is a label: a name, or the confirmed metadata speaker."""
    if not is_name(name):
        return False
    if name.startswith("#"):
        return framed and re.fullmatch(r"#[0-9]+", name) is not None
    norm = name_norm(name)
    if speaker is not None and norm == name_norm(speaker):
        return True
    words = name.split()
    numbered = re.fullmatch(r"#?[0-9]+", words[-1]) is not None
    if numbered and not framed:
        return False
    name_words = words[:-1] if numbered else words
    stem = name_norm(" ".join(name_words))
    if (
        len(words) > LABEL_MAX_WORDS or bound_length(token_seq(name)) > LABEL_MAX_TOKENS
        or stem in NON_NAME_PREFIXES or name_norm(name_words[-1]) in HEADING_NOUNS
        or (numbered and stem in _NUMBERED_NON_NAMES)
        or not CJK_FUNCTION_CHARACTERS.isdisjoint(name)
    ):
        return False
    return norm in GENERIC_USER_FORMS or all(
        _word_is_name(word, first=index == 0) for index, word in enumerate(name_words)
    )


def scan_labels(
    text: str, speaker: str | None = None, role: str | None = None,
) -> tuple[LabelMatch, ...]:
    """Find the line-start speaker labels of one text.

    Args:
        text (str): The text, read from its first character; a line starts at
            offset 0 and after each ``\\n``.
        speaker (str | None): The message's metadata speaker. A label with its
            name is accepted even when it does not look like a name.
        role (str | None): The message's wire role; an envelope label that
            restates it is not a label.

    Returns:
        tuple[LabelMatch, ...]: The labels in text order.
    """
    quotes = _quote_changes(text)
    starts = (0, *(match.end() for match in re.finditer("\n", text)))
    found: list[LabelMatch] = []
    for start in starts:
        if bisect_left(quotes, start) % 2 == 1:
            continue
        head = envelope_end(text, start)
        match = _LABEL.match(text, head)
        if match is None:
            continue
        end = match.end()
        if match["colon"] == ":" and end < len(text) and not text[end].isspace():
            continue
        name = match["name"]
        if head > start and name_norm(name) in ROLE_FORMS.get(role or "", frozenset()):
            continue
        if _labels_a_value(text, end):
            continue
        framed = head > start
        if _names_a_speaker(name, speaker, framed=framed):
            found.append(LabelMatch(start if framed else match.start("name"), end, name, framed))
    return tuple(found)


def _labels_a_value(text: str, end: int) -> bool:
    """Whether the colon ending at ``end`` labels a credential's value, not a turn: what
    follows it on its line is a value the service's credential detector reads after a
    label ("旧密码：1745 作废了"), or the placeholder that hid one ("旧密码：[redacted
    credential] 作废了"). No speaker's name is read there."""
    line = text[end:].split("\n", 1)[0]
    value = len(line) - len(line.lstrip())
    if placeholder_at(line, value):
        return True
    data = (text[:end] + line).encode("utf-8")
    at = len((text[:end] + line[:value]).encode("utf-8"))
    return any(start == at for _, start, _end in recognized_credential_value_spans(data))


def label_state(name: str, speaker: str | None, *, framed: bool = False) -> LabelState:
    """Settle one label without a model call.

    Args:
        name (str): The label's name as written.
        speaker (str | None): The message's metadata speaker.
        framed (bool): An envelope header opens the label's line, which puts
            the turn's speaker in the label's slot.

    Returns:
        LabelState: ``speaker`` when the name is the metadata speaker, or on a
            message without one when it is a generic user form or framed by an
            envelope header; else ``ambiguous``.
    """
    norm = name_norm(name)
    if speaker is not None:
        return "speaker" if norm == name_norm(speaker) else "ambiguous"
    return "speaker" if framed or norm in GENERIC_USER_FORMS else "ambiguous"


def locate_labels(
    text: str, speaker: str | None = None, role: str | None = None,
) -> tuple[TurnLabel, ...]:
    """Locate and settle the labels of a wholly readable message text.

    Args:
        text (str): The whole message text, from its first byte.
        speaker (str | None): The message's metadata speaker.
        role (str | None): The message's wire role.

    Returns:
        tuple[TurnLabel, ...]: The turn labels in message byte coordinates.
    """
    labels: list[TurnLabel] = []
    char = byte = 0
    for match in scan_labels(text, speaker, role):
        byte += len(text[char:match.start].encode("utf-8"))
        char = match.start
        end = byte + len(text[match.start:match.end].encode("utf-8"))
        state = label_state(match.name, speaker, framed=match.framed)
        labels.append(TurnLabel(byte, end, match.name, state, match.framed))
    return tuple(labels)


@dataclass(frozen=True, slots=True)
class LocatedLabel:
    """One label the locator found in a message's rendered text, before any model decision.

    Attributes:
        char_start (int): First rendered character of the label: its envelope
            header, if any, else its name.
        char_end (int): Rendered character after the colon.
        byte_start (int): First message byte of the label (header or name).
        byte_end (int): Message byte after the colon.
        name (str): The name as written.
        framed (bool): An envelope header opens the label's line.
        state (LabelState): The locator's settlement: ``speaker`` when the
            metadata confirms the name, or on a message without metadata when
            it is a generic user form or framed by an envelope header;
            ``ambiguous`` otherwise, which only a model decision can settle further.
    """

    char_start: int
    char_end: int
    byte_start: int
    byte_end: int
    name: str
    state: LabelState
    framed: bool = False

    @property
    def span(self) -> tuple[int, int]:
        """The label's message byte range, its identity for a durable decision."""
        return self.byte_start, self.byte_end


@dataclass(frozen=True, slots=True)
class LocatedMessage:
    """One message rendered through ``render_masked`` with the labels located in it.

    Attributes:
        key (MessageKey): The message.
        kind (EvidenceKind): The message's Evidence kind; it never names a speaker.
        speaker (str | None): The message's metadata speaker.
        masked (MaskedText): The rendered text; withheld and unreadable bytes
            are markers.
        labels (tuple[LocatedLabel, ...]): The located labels in text order.
    """

    key: MessageKey
    kind: EvidenceKind
    speaker: str | None
    masked: MaskedText
    labels: tuple[LocatedLabel, ...]

    @property
    def undecided(self) -> tuple[LocatedLabel, ...]:
        """The labels the locator leaves ``ambiguous``: the only ones a model may settle."""
        return tuple(label for label in self.labels if label.state == "ambiguous")


type LabelDecisions = Mapping[MessageKey, Mapping[tuple[int, int], SourceLabelState]]
"""Durable model decisions by message and label byte range."""


def locate_message(parts: Sequence[EvidenceRecord], read: Readability) -> LocatedMessage | None:
    """Render one message through ``render_masked`` and locate its labels.

    Args:
        parts (Sequence[EvidenceRecord]): Every part of the message, in any
            state; erased, expired and withheld bytes are never read.
        read (Readability): The read the labels are located under.

    Returns:
        LocatedMessage | None: The rendered message and its labels in message
            byte coordinates, or None when no part is placed. A label with an
            unreadable byte is not a label, and neither is one whose line start
            is unreadable: the message's first byte, or a readable newline with
            readable text up to the name.
    """
    head = _head(parts)
    if head is None:
        return None
    speaker = head.speaker_entity
    masked = read.render_masked(parts)
    segments = masked.segments
    opens_message = bool(segments) and segments[0].msg_byte_start == 0 and (
        segments[0].rendered_char_start == 0
    )
    labels: list[LocatedLabel] = []
    for match in scan_labels(masked.text, speaker, head.role):
        line = masked.text.rfind("\n", 0, match.start) + 1
        if line == 0 and not opens_message:
            continue
        indent = masked.spans(line, match.start) if line < match.start else ()
        spans = masked.spans(match.start, match.end)
        if indent is None or spans is None:
            continue
        labels.append(LocatedLabel(
            match.start, match.end, spans[0].byte_start, spans[-1].byte_end, match.name,
            label_state(match.name, speaker, framed=match.framed), match.framed,
        ))
    return LocatedMessage(message_key(head), head.kind, speaker, masked, tuple(labels))


def decided_turns(
    located: LocatedMessage, decisions: Mapping[tuple[int, int], SourceLabelState] | None = None,
    *, self_spoken: bool = False,
) -> tuple[TurnLabel, ...]:
    """Settle a located message's turn labels from the locator and durable decisions.

    A locator ``speaker`` label stands. A locator ``ambiguous`` label takes the
    durable model decision of its exact byte range: ``speaker`` opens that
    speaker's turn, ``content`` opens no turn, ``ambiguous`` stays a barrier; a
    label without a decision stays ``ambiguous``. No provider is called.

    Args:
        located (LocatedMessage): The message.
        decisions (Mapping[tuple[int, int], SourceLabelState] | None): Its
            durable decisions by label byte range; None when it has none.
        self_spoken (bool): The ``user-role-v1`` self-identity rule applies to the
            message: it is a user-role message of the authenticated user (no
            metadata speaker, no participant). A label that stays ``ambiguous``
            then reads as ``content``, and so does one whose name holds a
            `CJK_ASIDE_PHRASES` phrase (``更正一下：``) whatever the model decided.
            Any other ``speaker`` label, the locator's or the model's, still opens
            its speaker's turn, so a relayed ``Alice: ...`` stays Alice's.

    Returns:
        tuple[TurnLabel, ...]: The turn labels in message byte order.
    """
    turns: list[TurnLabel] = []
    for label in located.labels:
        state: SourceLabelState = label.state
        if state == "ambiguous" and self_spoken and any(
                phrase in label.name for phrase in CJK_ASIDE_PHRASES):
            continue
        if state == "ambiguous" and decisions is not None:
            state = decisions.get(label.span, "ambiguous")
        if state == "content" or state == "ambiguous" and self_spoken:
            continue
        turns.append(TurnLabel(label.byte_start, label.byte_end, label.name, state, label.framed))
    return tuple(turns)


def self_spoken(parts: Sequence[EvidenceRecord]) -> bool:
    """Whether a message is the authenticated user's own by its metadata.

    Role ``user``, no metadata speaker and no participant tuple: the message the
    ``user-role-v1`` self-identity rule keeps the user's when a label stays ``ambiguous``.

    Args:
        parts (Sequence[EvidenceRecord]): Every part of the message, in any state.

    Returns:
        bool: False when no part is readable.
    """
    head = _head(parts)
    if head is None:
        return False
    return (head.role == "user" and head.speaker_entity is None
            and head.source_participant is None)


def message_labels(
    parts: Sequence[EvidenceRecord], read: Readability,
    decisions: Mapping[tuple[int, int], SourceLabelState] | None = None,
    *, user_self: bool = False,
) -> tuple[TurnLabel, ...]:
    """Locate and settle the turn labels of one message in its readable text only.

    Args:
        parts (Sequence[EvidenceRecord]): Every part of the message, in any
            state; erased, expired and withheld bytes are never read.
        read (Readability): The read the labels are located under.
        decisions (Mapping[tuple[int, int], SourceLabelState] | None): The
            message's durable model decisions by label byte range, if any.
        user_self (bool): The owner's policy has the ``user-role-v1`` self-identity
            rule; a label of a `self_spoken` message that stays ``ambiguous`` opens no turn.

    Returns:
        tuple[TurnLabel, ...]: The turn labels in message byte coordinates.
    """
    located = locate_message(parts, read)
    return () if located is None else decided_turns(
        located, decisions, self_spoken=user_self and self_spoken(parts),
    )


def label_view(
    parts: Iterable[EvidenceRecord], read: Readability, decisions: LabelDecisions | None = None,
    *, user_self: bool = False,
) -> MessageLabels:
    """Build the frozen label view of the messages an owner renders.

    This is the one deterministic view builder: the locator plus the durable
    model decisions, under the caller's readability; it never calls a provider,
    and a located label without a decision stays ``ambiguous``.

    Args:
        parts (Iterable[EvidenceRecord]): Every part of every message to label,
            such as the prefix and the previous batch, in any order and state.
        read (Readability): The read the labels are located under.
        decisions (LabelDecisions | None): Durable model decisions by message
            and label byte range; None when there are none.
        user_self (bool): The ``user-role-v1`` self-identity rule (`message_labels`).

    Returns:
        MessageLabels: The turn labels of every message that has any.
    """
    messages: dict[MessageKey, list[EvidenceRecord]] = {}
    for part in parts:
        messages.setdefault(message_key(part), []).append(part)
    return MessageLabels({
        key: labels for key, members in messages.items()
        if (labels := message_labels(
            members, read, None if decisions is None else decisions.get(key),
            user_self=user_self,
        ))
    })
