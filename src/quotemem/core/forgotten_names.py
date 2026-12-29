"""A name the user asked to forget, as a later Add meets it again (``agent`` mode).

After "请忘掉我的猫的名字" the user still talks about the cat by the name the forget took:
"我昨天带bob去看兽医了". The extraction writes "The user took the user's cat bob to the vet
yesterday." and often "The user's cat is named bob." beside it. The second restates the forgotten
fact and is refused (settlement's tombstone rule, the judge, the commit fence); its quote is
withheld. The first is a new fact of its own: it must not be refused with it, and it must not
show the name either.

`forgotten_names` reads the names a forget took from the scope's tombstones: a non-user entity's
naming or tie statement ("The user's cat is named bob.", "Priya is the user's manager.") whose
name exactly one known entity bears and no memory of that one still says: a name that the user's
list goes on showing ("Priya's car is a Fiat." after the conversation that told of "my partner
Priya" was deleted) is not taken. The extraction may anchor such a statement on the user first
("The user has a sister named Anna."); its tombstone is then the user's, and the one it names is
the other entity it is about (`bearer_of`). A name another entity or the user also bears, a
single Han character, and an alias ("Ben is also known as Benjamin") are none: those memories go
on as before.

For one such name, `occurrences` finds it in a text in each of its forms (`name_forms`; a Latin
name as whole words, a capitalized one in Latin text as written or capitalized; a Han name as
written), `reword` writes a statement without it, and `cut` takes its bytes out of a quote span. A
statement that still `shows` the name in a form those rules produce is refused; a transliteration
they cannot produce ("鲍勃" for "bob") is left to the review judge, which reads each withheld
occurrence as whom it names (``statement_settlement.name_placeholders``). Settlement uses them
before review (``ingestion/statement_settlement._without_forgotten_names``), and the owner's
withholding transaction withholds the name's bytes a kept position's quotes were cut around
before that review, whatever it decides; the commit withholds those a written head's quote
was cut around too (``store/component_commit``). A sentence no position quotes ("Is Bob hungry
again?") is withheld in the same transaction (`unquoted`). Nothing here reads a withheld byte:
the name comes from a tombstone, which only Add reads.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_match import HONORIFIC, name_forms, subject_description, tied_name
from quotemem.core.forget_match import ties as tie_words
from quotemem.core.name_forms import name_located
from quotemem.core.privacy import naming_value
from quotemem.core.recall_agent import sentences
from quotemem.core.statement import canonical_statement, name_norm, own_token, token_seq
from quotemem.core.written_names import fold, latin_words, name_words

_HAN: Final = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_SUBJECT: Final = (
    re.compile(r"(?P<subject>(?:An?|The) .+?) is (?:also )?(?:named|called) .+"),
    re.compile(r"(?P<subject>(?:An?|The) .+?)['’]s name is .+"),
    re.compile(r"The name of (?P<subject>(?:an?|the) .+?) is .+"),
)
"""The subject of a statement that only names someone or something (`naming_value`): "The
user's cat" of "The user's cat is named bob.", "A person" of "A person is named Max."."""
_ALIAS: Final = re.compile(r"\b(?:also known as|known as|nicknamed|referred to as)\b")
NAME_LINK: Final = re.compile(
    r"\b(?:called|call|calls|named|name|names|known\s+as|goes\s+by)\b|叫|名字|取名|起名",
    re.IGNORECASE)
"""A word giving someone a name: the user's words teach a name again only with one ("我的猫
叫bob"), never by mentioning it ("我昨天带bob去看兽医了")."""
NEUTRAL: Final = "someone"
"""What a statement says in place of the name when nothing ties it to the forgotten one."""
USER_TIE_PREFIX: Final = "the user's "
"""The prefix that `tie_of` gives a relationship to the user."""
_ANIMALS: Final = tie_words("pet")
"""Every animal tie (`forget_match.TIES`): "pet" and "宠物" cover them all."""
_ANIMAL_WORDS: Final = frozenset({"animal", "animals", "creature", "kitty", "动物"})
"""Words for an animal that no tie word covers."""
_PERSON_WORDS: Final = frozenset({"person", "people", "human", "man", "woman", "guy", "lady",
                                  "人"})
"""Words, and entity types, for a person that no tie word covers."""


@dataclass(frozen=True, slots=True)
class ForgottenName:
    """A name a forget took from exactly one known entity.

    Attributes:
        entity_id: The entity that bore it.
        name: The name as the forgotten statement wrote it.
        tie: How a statement names that entity without the name ("the user's cat",
            "the user's manager", "a person"), in no form or word of it (`bare`).
        tombstone_id: The tombstone that forgot it.
    """

    entity_id: str
    name: str
    tie: str
    tombstone_id: str

    @property
    def han(self) -> bool:
        """Whether the name holds a Han character: it may be an ordinary word too ("可乐")."""
        return _HAN.search(self.name) is not None


def _says(word: str, text: str) -> bool:
    """Whether ``text`` holds ``word``: a Han word anywhere, a Latin one as a whole word."""
    if _HAN.search(word):
        return word in text
    return re.search(rf"(?<![A-Za-z]){re.escape(word)}(?![A-Za-z])", text,
                     re.IGNORECASE) is not None


@dataclass(frozen=True, slots=True)
class Kind:
    """What sort of one bore a forgotten name, as a later text can show it.

    Attributes:
        ties: The tie words' ties (`forget_match.ties`) of its tie and type ({"cat"}).
        head: The last word of its tie ("cat" of "the user's cat", "person" of "a person").
        animal: It is an animal.
        person: It is a person.
    """

    ties: frozenset[str]
    head: str
    animal: bool
    person: bool

    def shown(self, text: str) -> bool:
        """Whether ``text`` names its sort: a word of its ties ("cat", "猫", "pet", "宠物" for
        a cat), a word for any animal when it is one ("animal", "动物"), or its head word."""
        return bool(tie_words(text) & self.ties) or (
            self.animal and any(_says(word, text) for word in _ANIMAL_WORDS)) or bool(
            self.head and _says(self.head, text))


def kind_of(tie: str, entity_type: str = "") -> Kind:
    """The `Kind` of the one a tie or descriptor names, its entity type beside it: an animal
    when its tie words cover only animals or its type or head word is one ("pet", "animal"),
    a person when they cover only people or its type or head word is one ("person"), and
    neither when it cannot tell ("an individual", or both)."""
    words = [] if tie == NEUTRAL else tie.split()
    head = words[-1].casefold().strip(".,") if words else ""
    kind = entity_type.casefold().strip()
    found = tie_words(f"{tie} {kind}")
    animal = bool(found) and found <= _ANIMALS or head in _ANIMAL_WORDS or (
        kind in _ANIMAL_WORDS)
    person = bool(found) and not found & _ANIMALS or head in _PERSON_WORDS or (
        kind in _PERSON_WORDS)
    return Kind(found, head, animal and not person, person and not animal)


def other_kind(bearer: Kind, entity_type: str, descriptor: str) -> bool:
    """Whether an entity is clearly not the one that bore a forgotten name: neither its
    descriptor nor its type names the bearer's sort, and one of them is a person and the
    other an animal ("the user's coworker", a person, beside a cat). When it cannot tell,
    it is the bearer."""
    if bearer.shown(descriptor) or bearer.shown(entity_type):
        return False
    own = kind_of(descriptor, entity_type)
    return (bearer.animal and own.person) or (bearer.person and own.animal)


def declares_other(bearer: Kind, text: str) -> bool:
    """Whether a text declares someone of another sort than the bearer by a tie word ("the
    user's coworker" beside a cat; "the user's dog" beside a manager) and names nothing of
    the bearer's sort. An entity type or a bare noun ("person", "a man")
    declares no one: the extraction gives one to a bare name it cannot place ("Bob knocked my
    coffee over" after the forget of a cat's name)."""
    found = tie_words(text)
    if not found or bearer.shown(text):
        return False
    return (bearer.animal and not found & _ANIMALS) or (bearer.person and found <= _ANIMALS)


def declared_beside(text: str, name: ForgottenName, bearer: Kind) -> bool:
    """Whether a text puts a noun phrase declaring another sort than the bearer right beside
    the name (`declares_other`): "My coworker Bob knocked my coffee over." and "Bob, my
    coworker, called." do; "I took Bob to the doctor." and "Bob met my friend." do not."""
    return any(declares_other(bearer, phrase) for _start, _end, phrase in _apposed(text, name))


def declares_another(bearer: Kind, text: str) -> bool:
    """Whether a text declares another person than a person bearer by a tie word of its own:
    "the user's friend" beside a forgotten sister's name; "the user's sister", "a person" and
    a bare name do not. An animal's sort words name every animal, so none declares another."""
    found = tie_words(text)
    return bearer.person and bool(found - _ANIMALS) and not bearer.shown(text)


def declared_another_beside(text: str, name: ForgottenName, bearer: Kind) -> bool:
    """Whether a text puts a noun phrase declaring another one of the bearer's sort, or of
    another sort, right beside the name: "My friend Anna came over." after the forget of a
    sister's name Anna. A text that also puts the bearer's own sort beside it ("My new
    coworker Max and my cat Max") names two of that name, so it declares no other alone."""
    phrases = [phrase for _start, _end, phrase in _apposed(text, name)]
    return not any(bearer.shown(phrase) for phrase in phrases) and any(
        declares_another(bearer, phrase) or declares_other(bearer, phrase)
        for phrase in phrases)


_GIVING: Final = (
    r"(?:\b(?:is|was|are|were|be|been|being|got|get|gets|\w+['’]s)\s+(?:also\s+|now\s+|still\s+)?"
    r"(?:called|named)|\b(?:(?:re|nick)?named(?:\s+(?:her|him|it|them))?|known\s+as"
    r"|goes\s+by|go\s+by|went\s+by|by\s+the\s+name\s+of)"
    r"|\b(?:a|an|the|my|our|his|her|their)\s+[A-Za-z]+(?:\s+[A-Za-z]+)?\s+called"
    r"|\bcalls?\s+(?:her|him|it|them)|\bcalled\s+(?:her|him|it|them)"
    r"|\bname(?:['’]s|\s+is|\s+was|\s+will\s+be)|叫做|叫|名字(?:是|叫)?|取名(?:为|叫)?|起名(?:为|叫)?"
    r"|改名(?:为|叫)?)")


def _forms(name: str) -> str:
    """A pattern of every form of ``name`` (`name_forms`), longest first, blanks between words
    loose."""
    return "|".join(r"\s+".join(re.escape(word) for word in form.split())
                    for form in sorted(name_forms(name), key=len, reverse=True))


_NEGATED: Final = re.compile(
    r"(?:(?<![0-9A-Za-z])(?:not|never|no\s+longer)|n['’]t|不是|并不|并非|不再|没有|不|没)\s*$",
    re.IGNORECASE)
"""Words right before a naming that deny it ("is not named Bob", "不叫豆豆")."""
_DENIED: Final = re.compile(
    r"(?<![0-9A-Za-z])(?:not|never)(?![0-9A-Za-z])|n['’]t(?![0-9A-Za-z])|不|没", re.IGNORECASE)
"""Words inside a naming that deny it ("Bob is not my cat's name")."""


def denial_start(text: str) -> int | None:
    """Where the denial immediately before a predicate begins, if present."""
    found = _NEGATED.search(text)
    return found.start() if found else None


def gives_name(text: str, name: str, *, initial: bool = False) -> bool:
    """Whether the user's words give a name to someone (`NAME_LINK`) and that name is
    ``name``: "My cat is called Bob.", "我的猫叫bob", "Her name is Anna.", "Anna is my sister's
    name."; "Anna called me yesterday." and "I called Anna." mention it and give none, and
    "my cat is called Max, not Bob", "is not named Bob" and "我的猫叫团团，不叫豆豆" deny it.
    With ``initial`` the naming verb must start the supplied phrase."""
    names = _forms(name)
    if not names:
        return False
    before = rf"{_GIVING}\s*[\"'“‘「『]?\s*(?:{names})(?![0-9A-Za-z])"
    after = (rf"(?<![0-9A-Za-z])(?:{names})\s*[\"'”’」』]?\s+(?:is|was)\s+(?:\w+['’]s\s+|my\s+"
             rf"|his\s+|her\s+|its\s+|their\s+|the\s+)?(?:[\w'’]+\s+){{0,3}}name\b"
             rf"|(?<![0-9A-Za-z])(?:{names})\s*(?:是|就是)[^。！？!?.]{{0,12}}名字")
    return any(not text[:found.start()].strip() if initial else
               _NEGATED.search(text[:found.start()]) is None
               for found in re.finditer(before, text, re.IGNORECASE)) or not initial and any(
        _DENIED.search(found.group(0)) is None
        for found in re.finditer(after, text, re.IGNORECASE))


_SET_ASIDE: Final = (
    r"(?:(?<![0-9A-Za-z])(?:(?:and\s+|but\s+)?not|rather\s+than|instead\s+of|(?:formerly"
    r"|previously|originally|wrongly|mistakenly)(?:\s+(?:called|named|known\s+as))?)"
    r"(?![0-9A-Za-z])|而不是|并不是|不是|并不叫|也不叫|不再叫|不叫)"
)
"""Words that set a name aside after the one the user gives: "my cat is called Max, not Bob",
"Max rather than Bob", "我的猫叫团团，不叫豆豆"."""
_ASIDE_EDGE: Final = r"[\s,;:，、；：(（]*"
_ASIDE_TAIL: Final = re.compile(rf"{_ASIDE_EDGE}{_SET_ASIDE}[\s\"'“‘「『]*$", re.IGNORECASE)
_ASIDE_GAP: Final = re.compile(rf"{_ASIDE_EDGE}{_SET_ASIDE}[\s\"'“‘「『]*", re.IGNORECASE)


def before_set_aside(text: str) -> str:
    """``text`` without the words at its end that set a name aside: "my cat is called Max" of
    "my cat is called Max, not ", the quote before a forgotten name they set aside."""
    found = _ASIDE_TAIL.search(text)
    return text if found is None else text[:found.start()].rstrip()


def given_aside(text: str, name: ForgottenName) -> str | None:
    """A name annotation without a forgotten name it sets aside: "Max" of "Max, not Bob";
    ``text`` itself when it does not show the name; None when nothing else is left ("Bob",
    "Bob Jr")."""
    found = occurrences(name.name, text)
    if not found:
        return text
    head = before_set_aside(text[:found[0][0]]).strip(" ,;:，；：(（")
    if not head or head == text[:found[0][0]].strip() or occurrences(name.name, head):
        return None
    return head


def without_set_aside(statement: str, name: ForgottenName) -> str | None:
    """A naming or tie statement that gives a name and then sets the forgotten one aside,
    without the setting aside: "The user's cat is named Max." of "The user's cat is named Max,
    not Bob." after a forget took Bob. None for any other statement."""
    names = _forms(name.name)
    if not names:
        return None
    found = re.fullmatch(
        rf"(?P<head>.+?){_ASIDE_EDGE}{_SET_ASIDE}\s*(?:(?:called|named)\s+)?[\"'“‘]?"
        rf"(?:{names})(?![0-9A-Za-z])[\"'”’]?\s*[)）]?\s*[.!。]?\s*", statement.strip(),
        re.IGNORECASE)
    if found is None:
        return None
    head = found["head"].rstrip(" ,;:，；：")
    kept = f"{head}."
    if not head or occurrences(name.name, head) or tie_of(kept) is None:
        return None
    return kept


def tie_of(statement: str) -> tuple[str, str] | None:
    """The name a naming or tie statement gives and how it names its subject without it:
    ("bob", "the user's cat") of "The user's cat is named bob.", ("Priya", "the user's
    manager") of "Priya is the user's manager.", ("Max", "a person") of "A person is named
    Max."; a subject that shows the name too gives its noun alone ("the user's daughter" of
    "The user's daughter Lily is named Lily Chen.", `bare`), or `NEUTRAL` when it has none.
    None for any other statement and for an alias, whose subject already has a name."""
    text = statement.strip()
    if _ALIAS.search(text) is not None:
        return None
    tied = tied_name(text)
    if tied is not None:
        return tied[1], bare(USER_TIE_PREFIX + tied[0], tied[1]) or NEUTRAL
    name = naming_value(text)
    if name is None:
        return None
    for pattern in _SUBJECT:
        match = pattern.fullmatch(text)
        if match is not None:
            subject = match["subject"]
            return name, bare(subject[:1].lower() + subject[1:], name) or NEUTRAL
    return None


def user_tie(called: tuple[str, str] | None) -> str | None:
    """Return the relationship to the user in a `tie_of` result, if it names one."""
    if called is None or not called[1].startswith(USER_TIE_PREFIX):
        return None
    return called[1].removeprefix(USER_TIE_PREFIX)


def names_of(statement: str, naming: Iterable[str] = ()) -> frozenset[str]:
    """The names a statement gives someone (folded): its `tie_of` name and its naming
    annotations'."""
    found = {name.casefold() for name in naming}
    tied = tie_of(statement)
    value = tied[0] if tied is not None else naming_value(statement.strip())
    if value is not None:
        found.add(value.casefold())
    return frozenset(found)


def bearer_of(entity_id: str, about: Iterable[str], statement: str) -> str | None:
    """The entity a forgotten naming or tie statement (`tie_of`) names, by its tombstone's
    anchors: the primary anchor, or, for a statement the extraction anchored on the user
    first ("The user has a sister named Anna.", about the sister), the one other entity it
    is about. None for any other statement, for the user's own name ("The user is named
    Ann."), and for a statement of the user's about no other entity or about several.

    Args:
        entity_id: The tombstone's primary anchor.
        about: Its other anchors (``about_entity_ids``).
        statement: Its statement.

    Returns:
        The named entity's id, or None.
    """
    tied = tie_of(statement)
    if tied is None:
        return None
    if entity_id != USER:
        return entity_id
    others = set(about) - {USER}
    if tied[1] == "the user" or len(others) != 1:
        return None
    return next(iter(others))


def gives(name: str, entity_id: str, about: Iterable[str], statement: str) -> bool:
    """Whether a tombstone's statement gives ``name`` (as `written_names.fold` compares names)
    to someone or something as `forgotten_names` reads it: a naming or tie statement
    (`tie_of`) with a bearer (`bearer_of`)."""
    tied = tie_of(statement)
    return tied is not None and fold(tied[0]) == fold(name) and bearer_of(
        entity_id, about, statement) is not None


def naming_statement(name: str) -> str | None:
    """The statement that gives ``name`` to a thing and says nothing else: "A thing is named
    瑞金医院.", whose tombstone `forgotten_names` reads as that name's (`tie_of`); None when it
    would not read back as exactly that name."""
    statement = canonical_statement(f"A thing is named {name}.")
    tied = tie_of(statement)
    return statement if tied is not None and tied[0] == name else None


def asked_name(words: str, told: Iterable[str]) -> str | None:
    """The name a request for all of who or what its words name asks ("瑞金医院", "Ruijin
    Hospital"), as the first statement of ``told`` (what its forget takes) showing the words
    writes them: a run of no Latin word, or one with a capitalised name word
    (`written_names.name_words`). A statement writes a description of the user's own
    otherwise ("my boss" is "the user's boss"), and "the hospital" holds no name word. None
    when no statement shows the words or they make no `naming_statement`."""
    for statement in told:
        for start, end in occurrences(words, statement):
            found = statement[start:end]
            if _reads_as_name(found) and naming_statement(found) is not None:
                return found
    return None


def _reads_as_name(words: str) -> bool:
    """Whether words are written as a name is: "瑞金医院", "Priya", and not "the hospital", nor
    the month of "moved to Oslo in May" (`written_names.name_words`)."""
    return not latin_words(words) or bool(name_words(words))


def still_said[Bearer: (str, str | None)](
    name: str, bearer: Bearer, bearers: Callable[[str], Iterable[str]],
    statements: Callable[[Bearer], Iterable[tuple[str, str]]], *, with_message: bool,
    tie: str | None,
) -> bool:
    """A bearer can still be named by their own memories. Only a message deletion lets
    another subject's memory speak for them. A rebuild may leave the bearer unknown."""
    if not set(bearers(name)) <= {bearer}:
        return True
    if bearer is None and not with_message:
        return False
    role = None
    if with_message and bearer and tie and name.istitle() and kind_of(tie).person:
        role = user_tie((name, tie))
    for subject, statement in statements(bearer):
        if subject != bearer and not with_message:
            continue
        if any(_reads_as_name(statement[a:b]) for a, b in occurrences(name, statement)):
            return True
        # Both a naming and an activity can identify a common word by its bearer's role.
        if role and subject == bearer and (
                tied_name(statement) == (role, name)
                or subject_description(statement, name) == role
                and statement.partition(f" {name} ")[2][:1].islower()):
            return True
    return False


def forgotten_names(
    tombstones: Iterable[tuple[str, str, Iterable[str], str]],
    bearers: Callable[[str], Iterable[str]],
    statements: Callable[[str], Iterable[tuple[str, str]]],
    with_message: Callable[[str], bool],
) -> tuple[ForgottenName, ...]:
    """The names the scope's forgets took, each from exactly one known entity.

    Args:
        tombstones: Each tombstone's ``(object_id, entity_id, about_entity_ids,
            statement)``, in ``object_id`` order.
        bearers: The active entities a name (its ``name_norm``'s source text) is readable
            on now, the user included.
        statements: What the active memories about an entity say, each with the entity that
            it is about first ("The user's sister Mei knows Priya.": Mei).
        with_message: Whether a tombstone, by its ``object_id``, was left by the deletion of a
            message or conversation (``forget_values.went_with_message``).

    Returns:
        One entry per name, by its first tombstone: a naming or tie statement (`tie_of`)
        of a non-user entity (`bearer_of`) whose name no other entity's tombstone gives and
        no other entity bears now, and that is more than one Han character. A name is not
        taken while a memory of its bearer himself says it as a name (`_reads_as_name`): the
        forget took one fact about him, and not who he is. One that went only with deleted
        messages, which nobody asked to forget, is not taken while anybody's memory about him
        says it. Where a forget asked, the tombstones of deleted messages do not count.
    """
    found: dict[str, list[ForgottenName]] = {}
    asked: dict[str, list[ForgottenName]] = {}
    for object_id, entity_id, about, statement in tombstones:
        tied = tie_of(statement)
        bearer = bearer_of(entity_id, about, statement)
        if bearer is None or tied is None:
            continue
        name, tie = tied
        tokens = token_seq(name)
        if not tokens or (len(tokens) == 1 and own_token(tokens[0])):
            continue
        given = ForgottenName(bearer, name, tie, object_id)
        found.setdefault(name.casefold(), []).append(given)
        if not with_message(object_id):
            asked.setdefault(name.casefold(), []).append(given)
    return tuple(
        entries[0] for key, entries in sorted((found | asked).items())
        if len({entry.entity_id for entry in entries}) == 1
        and not still_said(entries[0].name, entries[0].entity_id, bearers, statements,
                           with_message=key not in asked, tie=entries[0].tie))


def occurrences(name: str, text: str) -> list[tuple[int, int]]:
    """Where ``text`` shows ``name`` in any of its `name_forms` (character offsets, overlapping
    finds joined): a Han name as written; a Latin name as whole words, in any case in a text
    with Han characters or for a lowercase name, else as written or capitalized ("Pepper",
    never the "pepper" on eggs)."""
    joined: list[tuple[int, int]] = []
    for start, end in sorted(hit for form in name_forms(name) for hit in written_form(form, text)):
        if joined and start < joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def written_form(name: str, text: str, *, folded: bool | None = None) -> list[tuple[int, int]]:
    """Offsets of one spelling. A caller reading a mixed-script message can supply
    its case policy for the whole message before masking other names."""
    if _HAN.search(name) is not None:
        return [(match.start(), match.end()) for match in re.finditer(re.escape(name), text)]
    body = r"\s+".join(re.escape(word) for word in name.split())
    if not body:
        return []
    if folded is None:
        folded = name == name.casefold() or _HAN.search(text) is not None
    if folded:
        pattern = re.compile(rf"(?<![0-9A-Za-z]){body}(?![0-9A-Za-z])", re.IGNORECASE)
    else:
        spellings = {name, " ".join(word[:1].upper() + word[1:] for word in name.split())}
        alternatives = "|".join(r"\s+".join(re.escape(word) for word in form.split())
                                for form in sorted(spellings))
        pattern = re.compile(rf"(?<![0-9A-Za-z])(?:{alternatives})(?![0-9A-Za-z])")
    return [(match.start(), match.end()) for match in pattern.finditer(text)]


_OWNED: Final = r"(?:the user['\u2019]s|their|his|her|its|my|our|your)"
"""What opens a noun phrase that says whose one is."""
_LEAD: Final = rf"(?:{_OWNED}|the(?! user\b)|an?)"
"""What opens a noun phrase that may name someone: an article or a possessive, never the
subject "the user" ("The user took cat Bob ..." holds no phrase "The user took cat")."""
_PHRASE: Final = rf"{_LEAD}(?: [A-Za-z-]+){{1,3}}"
"""A noun phrase that may name the one bearing a name beside it ("the user's new colleague")."""


def _names(name: ForgottenName) -> str:
    """A pattern matching the name in each of its `name_forms`, longest first, words joined by any
    blanks."""
    return "|".join(r"\s+".join(re.escape(word) for word in form.split())
                    for form in sorted(name_forms(name.name), key=len, reverse=True))


_NO_NOUN: Final = re.compile(rf"{_LEAD}?", re.IGNORECASE)
_PLAIN: Final = frozenset({"a", "an", "and", "of", "the"})
"""Words of a name that tell no one ("the" of "Winnie the Pooh")."""


def bare(phrase: str, name: str) -> str:
    """A noun phrase without the name: each of the name's `name_forms` and each word of one ("the
    user's daughter" of "the user's daughter Lily" and "Lily Chen", "the cat" of "the cat bob"),
    but a plain word or one for a sort ("the user's uncle" of "Uncle Bob" stays), in any case.

    Returns:
        The phrase; "" when no noun is left or a form or word of the name would be.
    """
    given = name_forms(name)
    parts = sorted({*given, *(
        word for form in given for word in re.split(r"[\s()（）·-]+", form)
        if word and word.casefold() not in _PLAIN and not tie_words(word))}, key=len, reverse=True)
    found = phrase
    for part in parts:
        body = r"\s+".join(re.escape(word) for word in part.split())
        found = re.sub(rf"(?:\s+(?:named|called))?\s*(?<![0-9A-Za-z]){body}(?![0-9A-Za-z])", "",
                       found, flags=re.IGNORECASE)
    found = " ".join(found.split()).strip(" ,")
    if _NO_NOUN.fullmatch(found) or any(name_located(part, [found]) for part in parts):
        return ""
    return found


def _naming_noun(phrase: str, name: ForgottenName, who: Sequence[str]) -> bool:
    """Whether a phrase's last word names someone or something's sort: a tie word ("cat",
    "colleague"), a word for an animal or a person, or the forgotten one's own tie word. Or
    the phrase ends as a description in ``who`` does ("her new yoga instructor" as "the user's
    yoga instructor")."""
    words = phrase.casefold().split()
    return bool(tie_words(words[-1])) or words[-1] in _ANIMAL_WORDS or (
        words[-1] in _PERSON_WORDS) or words[-1] == name.tie.split()[-1].casefold() or any(
        noun and words[-len(noun):] == noun
        for noun in (_NO_NOUN.sub("", said.casefold(), 1).split() for said in who))


def _apposed(statement: str, name: ForgottenName,
             who: Sequence[str] = ()) -> list[tuple[int, int, str]]:
    """Each occurrence of the name beside a noun phrase naming the one bearing it, as the
    character range to replace and what to put there: "the user's cat bob" and "the user's
    new colleague, Bob," keep the phrase, as does "bob, the user's cat," . ``who`` describes
    those who bear the name in the statement. Right after an article and a noun the name can
    open a clause ("the plumber Bob recommended"), so there it says nothing."""
    names = _names(name)
    found: list[tuple[int, int, str]] = []
    for match in re.finditer(rf"({_PHRASE})\s*(,?)\s*(?:{names})(?![0-9A-Za-z])(?:\s*,(?=\s))?",
                             statement, re.IGNORECASE):
        beside = match[2] or re.match(_OWNED, match[1], re.IGNORECASE)
        if _naming_noun(match[1], name, who if beside else ()):
            found.append((match.start(), match.end(), match[1]))
    for match in re.finditer(rf"(?<![0-9A-Za-z])(?:{names})\s*,\s*({_PHRASE})\s*,",
                             statement, re.IGNORECASE):
        if _naming_noun(match[1], name, who) and not any(
                start < match.end() and match.start() < end for start, end, _ in found):
            found.append((match.start(), match.end(), match[1]))
    return sorted(found)


def shows(text: str, name: ForgottenName) -> bool:
    """Whether a text shows the forgotten name in a form the name rules produce: one of its
    `name_forms` ("Lin Xiaoyu" of "林晓雨（Lin Xiaoyu）") as written (`occurrences`) or inflected
    (``name_forms.name_located``: "Роуэна" for "Роуэн"). A transliteration or a translation
    they cannot produce ("鲍勃" for "bob") is none: the review judge reads it unsupported.
    A Latin name with a capital that the text shows only in lowercase is a word there, never
    read as an inflection of the name ("black pepper" beside a dog called Pepper); any other
    case ("PEPPER") still shows it (`_lowercase_only`)."""
    return bool(occurrences(name.name, text)) or any(
        name_located(form, [text]) for form in name_forms(name.name)
        if not _lowercase_only(form, text))


def _lowercase_only(form: str, text: str) -> bool:
    """Whether a Latin ``form`` with a capital shows in ``text`` only in lowercase: each of
    its occurrences in any case (`occurrences` of its `name_norm`) is all lowercase."""
    found = [text[start:end] for start, end in occurrences(name_norm(form), text)]
    return form.isascii() and form != form.lower() and bool(found) and all(
        word == word.lower() for word in found)


def ties(statement: str, name: ForgottenName) -> bool:
    """Whether a statement names the forgotten one by a noun phrase beside the name ("the
    user's cat bob", "the user's pet, Bob,", "the pet bob", "bob, the user's cat,")."""
    return bool(_apposed(statement, name))


def _untitled(statement: str, name: ForgottenName) -> str:
    """Drop a title only where the name itself will be replaced."""
    if ". " not in statement:
        return statement
    starts = {start for start, _ in occurrences(name.name, statement)}
    return re.sub(rf"(?<![\w.-]){HONORIFIC}", lambda match: (
        "" if match.end() in starts else match[0]), statement)


def reword(statement: str, name: ForgottenName, tie: str, *,
           read_as_tie: bool = False, who: Sequence[str] = ()) -> str | None:
    """``statement`` with ``name`` in no form: a noun phrase beside the name naming its sort
    keeps the phrase alone ("the user's cat bob" -> "the user's cat", "the user's new
    colleague, Bob," -> "the user's new colleague", "bob, the user's cat," -> "the user's
    cat"), "named Bob" goes ("an animal named Bob" -> "an animal"), and every other
    occurrence says ``tie`` ("The user took bob to the vet." -> "The user took the user's cat
    to the vet.").

    With ``read_as_tie`` the review reads the name as ``tie`` ("[the user's cat]",
    ``statement_settlement.name_placeholders``), so a noun phrase beside the name or named by
    it that lacks the tie's last word says the tie instead ("Bob, a pet," and "a pet named
    Bob" -> "the user's cat"): the statement keeps what the judge reads.

    ``who`` describes those the message says bear the name, so a phrase that ends as one of
    them does is one beside the name too ("The user's yoga instructor Bob plays jazz.").

    Returns:
        The canonical statement; None when it would still show the name, would be empty, or
        would only name or tie someone (a naming statement is never a fact of its own).
    """
    if tie_of(statement) is not None or naming_value(statement.strip()) is not None:
        return None
    names = _names(name)
    head = tie.split()[-1].casefold()

    def kept(phrase: str) -> str:
        return tie if read_as_tie and head not in phrase.casefold().split() else phrase

    text = _untitled(statement, name)
    for start, end, phrase in reversed(_apposed(text, name, who)):
        text = text[:start] + kept(phrase) + text[end:]
    if read_as_tie:
        for match in reversed(list(re.finditer(
                rf"(?<![A-Za-z])({_PHRASE})\s+(?:named|called)\s+(?:{names})(?![0-9A-Za-z])",
                text, re.IGNORECASE))):
            text = text[:match.start()] + kept(match[1]) + text[match.end():]
    text = re.sub(rf"\s+(?:named|called)\s+(?:{names})(?![0-9A-Za-z])", "", text,
                  flags=re.IGNORECASE)
    for start, end in reversed(occurrences(name.name, text)):
        text = text[:start] + tie + text[end:]
    if text[:1].islower():
        text = text[:1].upper() + text[1:]
    try:
        text = canonical_statement(text)
    except ValueError:
        return None
    if not text or shows(text, name) or tie_of(text) is not None or (
            naming_value(text) is not None):
        return None
    return text


def untie(statement: str, name: ForgottenName, kind: Kind) -> str | None:
    """``statement`` saying "someone" for the one only the forgotten name told it about: the
    name, a noun phrase beside it, and every noun phrase naming the bearer's sort ("the
    user's cat") give way to `NEUTRAL` ("The user took the user's cat bob to the vet
    yesterday." -> "The user took someone to the vet yesterday."). None as `reword`'s, and
    when a word for the bearer's sort is left."""
    text = _untitled(statement, name)
    for start, end, _phrase in reversed(_apposed(text, name)):
        text = text[:start] + NEUTRAL + text[end:]
    phrases: list[tuple[int, int]] = []
    for lead in re.finditer(rf"\b{_LEAD}\b", text, re.IGNORECASE):
        if phrases and lead.start() < phrases[-1][1]:
            continue
        following = re.match(r"(?: [A-Za-z-]+){1,3}", text[lead.end():])
        if following is None:
            continue
        end = lead.end()
        for word in following.group().split():
            end = text.index(word, end) + len(word)
            if kind.shown(word):
                phrases.append((lead.start(), end))
                break
    for start, end in reversed(phrases):
        text = text[:start] + NEUTRAL + text[end:]
    found = reword(text, name, NEUTRAL)
    return None if found is None or kind.shown(found) else found


def without_name(text: str, name: ForgottenName, empty: str | None = None) -> str:
    """A description without the name ("the pet named bob" -> "the pet", `bare`), or, when
    nothing else is left, ``empty`` (the bearer's tie by default)."""
    found = text
    for start, end, phrase in reversed(_apposed(found, name)):
        found = found[:start] + phrase + found[end:]
    return bare(found, name.name) or (name.tie if empty is None else empty)


def cut(span: QuoteSpanV1, text: str, byte_start: int,
        found: Sequence[tuple[int, int]]) -> tuple[list[QuoteSpanV1], list[QuoteSpanV1]]:
    """A quote span without the name: its pieces around each occurrence it meets, blanks
    at their edges dropped, and the occurrences' own bytes inside it.

    Args:
        span: The quote span.
        text: Its Evidence part's text.
        byte_start: The part's first message byte.
        found: The name's `occurrences` in ``text`` (character offsets).

    Returns:
        ``(pieces, names)`` in message bytes; ``([span], [])`` when the span meets none.
    """
    data = text.encode("utf-8")
    cuts: list[tuple[int, int]] = []
    for start, end in found:
        first = byte_start + len(text[:start].encode("utf-8"))
        last = byte_start + len(text[:end].encode("utf-8"))
        if first < span.byte_end and span.byte_start < last:
            cuts.append((max(first, span.byte_start), min(last, span.byte_end)))
    if not cuts:
        return [span], []
    pieces: list[QuoteSpanV1] = []
    at = span.byte_start
    for first, last in [*cuts, (span.byte_end, span.byte_end)]:
        piece = data[at - byte_start:first - byte_start]
        lead = len(piece) - len(piece.lstrip())
        trail = len(piece.rstrip())
        if trail > lead:
            pieces.append(span.model_copy(update={"byte_start": at + lead,
                                                  "byte_end": at + trail}))
        at = last
    names = [span.model_copy(update={"byte_start": first, "byte_end": last})
             for first, last in cuts]
    return pieces, names


def _adjacent(gap: str) -> bool:
    """Whether a quote ending ``gap`` before a name touches it: only blanks between, or only
    words setting the name aside ("my cat is called Max" + ", not " + "Bob")."""
    return not gap.strip() or _ASIDE_GAP.fullmatch(gap) is not None


def touching(spans: Sequence[QuoteSpanV1], text: str, byte_start: int, evidence_id: str,
             found: Sequence[tuple[int, int]], kind: Kind) -> list[QuoteSpanV1]:
    """The occurrences of a forgotten name (character offsets in ``text``) that a head's
    quote was cut around: between two of its spans in the same part, or right before or
    after one in a sentence that names the bearer's sort (`Kind.shown`), with only blanks
    between, or after one with only words setting the name aside (`_adjacent`). A quote that
    merely ends before the name ("My new coworker" of "My new coworker Max ...") cut
    nothing."""
    data = text.encode("utf-8")
    own = [span for span in spans if span.evidence_id == evidence_id]
    bounds = sentences(text)
    found_spans: list[QuoteSpanV1] = []
    for start, end in found:
        first = byte_start + len(text[:start].encode("utf-8"))
        last = byte_start + len(text[:end].encode("utf-8"))
        if any(first < span.byte_end and span.byte_start < last for span in own):
            continue  # The head quotes the name itself: no cut was made here.
        after = any(not data[last - byte_start:span.byte_start - byte_start].strip()
                    and last <= span.byte_start for span in own)
        before = any(span.byte_end <= first and _adjacent(
            data[span.byte_end - byte_start:first - byte_start].decode("utf-8", "replace"))
            for span in own)
        sentence = next((text[low:high] for low, high in bounds if low <= start < high), text)
        if (after and before) or ((after or before) and kind.shown(sentence)):
            found_spans.append(QuoteSpanV1(evidence_id=evidence_id, byte_start=first,
                                           byte_end=last))
    return found_spans


def unquoted(name: ForgottenName, kind: Kind, text: str, byte_start: int, evidence_id: str,
             quoted: Sequence[QuoteSpanV1], *, named: bool = False) -> list[QuoteSpanV1]:
    """The occurrences of a forgotten name an Add withholds in a fresh part of the user's,
    in the sentences none of its positions quotes (``quoted``, the positions' spans): "Bob" of
    "Is Bob hungry again?" after "forget my cat's name", which no fact quotes and so no cut
    meets (``Settlement.unquoted_cut``). An occurrence is the bearer's, as settlement reads a
    quoted one: a Latin name unless the sentence puts someone clearly else beside it ("My
    coworker Bob fixed the printer.", `declared_another_beside`), a Han name only in a
    sentence naming the bearer's sort (`Kind.shown`) or when the Add's parse read it as the
    bearer's name elsewhere (``named``). A sentence giving the name anew ("My cat is called
    Bob.", `gives_name`) keeps it, as the relearn path does.

    Args:
        name: The name.
        kind: Its bearer's sort.
        text: The part's text.
        byte_start: The part's first message byte.
        evidence_id: The part.
        quoted: The spans the Add's positions quote.
        named: The Add withholds the name where a position quotes it.

    Returns:
        The occurrences as byte spans, in text order.
    """
    found = occurrences(name.name, text)
    spans: list[QuoteSpanV1] = []

    def at(offset: int) -> int:
        return byte_start + len(text[:offset].encode("utf-8"))

    for low, high in sentences(text) if found else ():
        inside = [(start, end) for start, end in found if low <= start < high]
        said = text[low:high]
        if not inside or any(span.evidence_id == evidence_id and at(low) < span.byte_end
                             and span.byte_start < at(high) for span in quoted):
            continue
        if gives_name(said, name.name) or declared_another_beside(said, name, kind) or (
                name.han and not named and not kind.shown(said)):
            continue
        spans.extend(QuoteSpanV1(evidence_id=evidence_id, byte_start=at(start),
                                 byte_end=at(end)) for start, end in inside)
    return spans
