"""Names as the user writes them: near spellings and written names (``agent`` mode).

A user writes a stored name a letter off ("Maxx" for the cat Max, "Jhon" for John). Three rules
read such a spelling, all pure and Latin-only (a Han, kana or Hangul name is never compared):

- `near_name` (wide) tells whether a name an extraction gives a stored one differs from one of
  its names by a letter or two. Such a name is given only on the name check's answer
  (``core/name_check.py``, ``ingestion/extraction_admission``).
- `near_spelling` (narrow) reads a written word as a misspelling of a stored name: a statement
  that writes it needs the name check too, and a fact under the user's spelling is held apart
  from the one who bears the name.
- `written_name` reads the name an unresolved mention writes. Such a fact is stored on an entity
  of its own, minted under `as_written_key` and shared by the unit's facts held apart from the
  same stored ones under one spelling, never bound to a stored one with a similar name
  (`STORE_AS_WRITTEN`).
"""

from __future__ import annotations

import functools
import hashlib
import re
from collections.abc import Iterable, Mapping
from typing import Final
from unicodedata import combining, normalize

from quotemem.core.entities import EntityChoiceV1, UnresolvedChoiceV1
from quotemem.core.identity import canonical_json
from quotemem.core.statement import own_token, token_contained, token_seq

STORE_AS_WRITTEN: bool = True
"""Whether an ``agent`` Add keeps a fact whose written name it cannot place, or whose person
review is unsure of while the fact writes another spelling of that person's name, on an entity
of its own (``ingestion/extraction_admission``, ``ingestion/review_round``,
``ingestion/judge``). False refuses such a fact ``identity_unresolved``, as the other Add modes
do. A forget takes what an Add stored so either way."""


def store_as_written() -> bool:
    """`STORE_AS_WRITTEN` as it is when called."""
    return STORE_AS_WRITTEN


_LATIN: Final = re.compile(r"^[a-zß-ɏ]+$")
_WORD: Final = re.compile(r"[^\W\d_]+")
_HAN_RUN: Final = re.compile(
    "[ᄀ-ᇿ々-〇〡-〩〱-〵〸-〼぀-ヿ"
    "㄰-㆏ㇰ-ㇿ㐀-䶿一-鿿ꥠ-꥿가-퟿"
    "豈-﫿\U00020000-\U0003ffff]+")
"""Han, kana or Hangul letters, which end a word of another script written against them."""


def _runs(text: str) -> list[str]:
    """The text's words: runs of letters, each split where Han, kana or Hangul letters stand in
    it ("Hannah" and "Hanna" of "Hannah以前叫Hanna")."""
    return [part for match in _WORD.finditer(text) for part in _HAN_RUN.split(match.group(0))
            if part]

COMMON_WORDS: Final[frozenset[str]] = frozenset("""
a about above after again against ago ah ahh all almost along already also although always am
among an and another any anybody anyone anything anyway anyways anywhere are around as ask asked
at aw aww away awesome back bad be became because become been before began being believe below
best better between big bit both bought brought but buy by call called came can cannot cant care
cause certainly change check close come comes coming cool could couldnt dad day days dear did
didnt do does doesnt doing done dont down during each early easy either else end enough even
ever every everybody everyone everything exactly far feel feels felt few finally find fine first
for found free from fun funny gave get gets getting give glad go goes going gone good got great
guess had haha hahaha hard has hate have having he hear heard hello help her here hers hey hi
him his hmm home honestly hope how however huh i if im important in indeed instead into is isnt
it its just keep kept kind knew know known last late later least left less let lets life like
liked likely little live long look looked looking lot lots love loved made make makes making
many may maybe me mean means meant might mine miss mom more most much must my myself near need
needed needs never new next nice night no nobody none nor not nothing now of off oh ok okay old
on once one only open or other others our ours out over own part people perhaps place please
plus pretty probably put quite rather read ready real really right said same saw say says see
seem seemed seems seen sent set she should since so some somebody someone something sometimes
soon sorry still such sure take taken taking talk tell than thank thanks that thats the their
theirs them then there these they thing things think this those though thought through thus
time to today together told tomorrow tonight too took totally true try trying turn two under
until up upon us use used very want wanted wants was wasnt way we well went were what whatever
when where whether which while who whole whom whose why will wish with within without wonder
wont work would wow yay yeah year years yep yes yesterday yet you your yours yourself
monday tuesday wednesday thursday friday saturday sunday january february march april june
july august september october november december mon tue wed thu fri sat sun
bear rock lucky mark grace rose lily daisy duke will bill pat sue ray joy hope may june
""".split()) | frozenset("""
user users friend friends coworker coworkers colleague colleagues boss manager sister brother
sisters brothers mother father mum mommy daddy parent parents cousin aunt uncle wife husband
son daughter partner boyfriend girlfriend fiance fiancee neighbor neighbour teacher doctor
nurse cat cats dog dogs pet pets kitten puppy baby babies kid kids child children grandma
grandpa grandmother grandfather niece nephew roommate ex team guy girl boy man woman lady
person someone family wifey hubby sis bro buddy pal mate classmate student landlord
""".split())
"""Words that are no name: frequent English words, day and month names, the few common words
that are also names, and the words for the user's people and animals."""

GIVEN_NAMES: Final[frozenset[str]] = frozenset("""
james john jon robert rob michael mike william bill david dave richard rick joseph joe thomas
tom charles charlie mary maria marie patricia pat jennifer jenny linda elizabeth liz barbara
susan sue jessica jess sarah sara karen nick evan beth owen carl theo luke sean dan daniel
mark marc kate katie katy jake will ned ann anne anna annie emma ella mia liam noah leo zoe
lily rose hope grace dana tina lisa nate jack jane joan jean sam ben tim jim ron don amy eve
ivy ian ray kim lee alex chris matt josh adam ryan kyle rosa nina gina paul pete phil gary
greg fred ted kay may june max eric erik alan allan allen steven stephen steve sophie sophia
emily emilie claire clare grace molly holly lucy luce ana tony toni sean shawn shaun brian
bryan alec kris ellie lou lu mo moe paula daniela danielle erica ivan ivana christa christine
leon leona katherine catherine kathryn kathy cathy louis louise justin justine martin martina
carla carlo simon simone nicole nicola julia julian juliana julie adrian adriana andrea andrew
antonio antonia gabriel gabriela gabriella gabrielle michelle michaela roberta roberto
francesca frances francis lena lana lia
""".split())
"""Common given names: such a word is itself a name, never a misspelling of another
(`near_spelling`: "Sara" is no misspelling of "Sarah")."""

_PAIRS: Final = {("c", "k"), ("k", "c")}


def fold(word: str) -> str:
    """The word NFKC-folded and casefolded, as names compare."""
    return normalize("NFKC", word).casefold()


def unaccented(word: str) -> str:
    """Fold canonical accents for retrieval only. Keep the written form for decisions."""
    decomposed = normalize("NFD", fold(word))
    return normalize("NFC", "".join(c for c in decomposed if not combining(c)))


def _osa(first: str, second: str, cap: int) -> int:
    """The optimal string alignment distance of two words, or ``cap + 1`` past ``cap``."""
    if abs(len(first) - len(second)) > cap:
        return cap + 1
    earlier: list[int] | None = None
    previous = list(range(len(second) + 1))
    for i in range(1, len(first) + 1):
        current = [i] + [0] * len(second)
        for j in range(1, len(second) + 1):
            cost = 0 if first[i - 1] == second[j - 1] else 1
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            if (earlier is not None and i > 1 and j > 1 and first[i - 1] == second[j - 2]
                    and first[i - 2] == second[j - 1]):
                current[j] = min(current[j], earlier[j - 2] + 1)
        earlier, previous = previous, current
    return previous[len(second)]


def _gendered(first: str, second: str) -> bool:
    """Whether two folded names are one name in its two forms for a man and a woman: a common
    given name with "a" or "e" after it ("Paul" and "Paula", "Louis" and "Louise"), or one name
    ending in "o" and in "a", or in "a" and in "e" ("Antonio" and "Antonia", "Christina" and
    "Christine"). Such names are two names, never one spelled two ways."""
    shorter, longer = sorted((first, second), key=len)
    if shorter in GIVEN_NAMES and longer in (shorter + "a", shorter + "e"):
        return True
    return (len(first) == len(second) > 3 and first[:-1] == second[:-1]
            and {first[-1], second[-1]} in ({"o", "a"}, {"a", "e"}))


def is_name_word(word: str) -> bool:
    """Whether a folded Latin word can be a name, including a familiar given name."""
    return _LATIN.match(word) is not None and word not in COMMON_WORDS


def possible_typo(word: str) -> bool:
    """A folded Latin word outside the common word and given name sets."""
    return is_name_word(word) and word not in GIVEN_NAMES


def near_spelling(token: str, name: str) -> bool:
    """Whether a written word reads as a misspelling of a stored one-word name.

    Both are Latin-letter words (after folding). The token differs from the name, starts with
    the same letter, has 3 letters or more, is no plural of it (or it of the token), is
    neither a common word nor a common given name itself ("Sara" is no misspelling of "Sarah"),
    and the two are not one name in its forms for a man and a woman (`_gendered`: "Daniela"
    is no misspelling of "Daniel"). By the name's length: 3 letters, the token is the name with
    one letter doubled ("Maxx"); 4 to 7 letters, one letter added, dropped, changed or swapped
    ("Jhon", "Bela", "Mjke"); 8 letters or more, two at most ("Cristina").
    """
    token, name = fold(token), fold(name)
    if (token == name or not possible_typo(token) or _LATIN.match(name) is None
            or token[0] != name[0] or len(token) < 3 or len(name) < 3
            or token in (name + "s", name + "es") or name in (token + "s", token + "es")
            or _gendered(token, name)):
        return False
    if len(name) == 3:
        return len(token) == 4 and any(
            token[i] == token[i + 1] and token[:i] + token[i + 1:] == name for i in range(3))
    return _osa(token, name, 2) <= (1 if len(name) <= 7 else 2)


def misspelt_in(text: str, name: str) -> frozenset[str]:
    """The words of ``text`` that write ``name`` a letter or two off: "Kathrin" for Katrin, and
    of a Chinese name one character that differs after the same first one ("陈小雨" for 陈晓雨).
    None when the text writes the name itself."""
    if token_contained(name, text):
        return frozenset()
    found = {word for word in latin_words(text)
             if any(near_either(word, other) for other in latin_words(name))}
    tokens = token_seq(name)
    if 2 <= len(tokens) <= 4 and all(own_token(token) for token in tokens):
        written = token_seq(text)
        found |= {"".join(run) for at in range(len(written) - len(tokens) + 1)
                  if (run := written[at:at + len(tokens)])[0] == tokens[0]
                  and all(own_token(token) for token in run)
                  and sum(a != b for a, b in zip(run, tokens, strict=True)) == 1}
    return frozenset(found)


def near_either(first: str, second: str) -> bool:
    """`near_spelling` in either direction."""
    return near_spelling(first, second) or near_spelling(second, first)


def writes_near(written: str, names: Iterable[str]) -> bool:
    """Whether a written name is a word of one of ``names`` or spells one a letter or two off
    (`near_either`): "Jhon" and "John" for John, "Bela" for Bella."""
    folded = fold(written)
    return any(folded == other or near_either(folded, other)
               for name in names for other in (fold(word) for word in latin_words(name)))


def spelled_apart(said: Iterable[str], names: Iterable[str]) -> frozenset[str]:
    """The name words of ``said`` (the texts a fact writes: its statement and its quotes),
    folded, that are none of the words of ``names`` (a stored entity's names) and spell one of
    them a letter or two off (`near_either`): "cristina" for Christina, "maxx" for Max; never
    another person's name the fact also writes ("Bella" of "Bella's vet" for the cat Max)."""
    known = {fold(word) for name in names for word in latin_words(name)}
    return frozenset(folded for text in said for word in name_words(text)
                     if (folded := fold(word)) not in known
                     and any(near_either(folded, other) for other in known))


def _lead(word: str) -> str:
    """The word with a leading "ph" read as "f", as names are spelt both ways."""
    return "f" + word[2:] if word.startswith("ph") else word


def near_name(new: str, old: str) -> bool:
    """Whether one name word differs from another by a letter or two (wide, for names given).

    Both are Latin-letter words of 2 letters or more (after folding) and differ. Their first
    letters agree, or are C and K, or one starts "Ph" where the other starts "F"; the distance
    (`_osa`) is 1 for words of up to 4 letters and 2 or less from 5 letters. A pet form
    ("Tommy" for Tom) and two common given names ("Alec" and "Alex") count too: the name
    check reads whether the user gave such a name (``core/name_check.py``).
    """
    new, old = fold(new), fold(old)
    if new == old or _LATIN.match(new) is None or _LATIN.match(old) is None or (
            len(new) < 2 or len(old) < 2):
        return False
    new, old = _lead(new), _lead(old)
    if new == old:
        return True
    if new[0] != old[0] and (new[0], old[0]) not in _PAIRS:
        return False
    bound = 1 if max(len(new), len(old)) <= 4 else 2
    if new[0] != old[0]:
        return _osa(new[1:], old[1:], bound) <= bound - 1 if bound > 1 else new[1:] == old[1:]
    return _osa(new, old, bound) <= bound


def checked_name(name: str, names: Iterable[str]) -> bool:
    """Whether a name given to someone whose stored names are ``names`` is a near spelling of
    one of them that an ``agent`` Add gives only on the name check's answer: none of them, with a
    word that is none of their words and a letter or two off one (`near_name`, either way). The
    Add keeps such a name as their name only when both votes of the check certify a rename
    (``ingestion/extraction_admission``)."""
    stored = list(names)
    known = {fold(word) for found in stored for word in latin_words(found)}
    words = [fold(word) for word in latin_words(name)]
    if fold(name) in {fold(found) for found in stored} or all(word in known for word in words):
        return False
    return any(near_name(word, other) or near_name(other, word)
               for word in words if word not in known for other in known)


def name_words(text: str) -> tuple[str, ...]:
    """The text's capitalised Latin words that may be names, as written and in order: not all
    upper case (an acronym) and not common words (`COMMON_WORDS`). A Latin name written against
    Han text is a word of its own ("Hannah" of "Hannah以前叫Hanna")."""
    found: list[str] = []
    for word in _runs(text):
        folded = fold(word)
        if (not word[:1].isupper() or (len(word) > 1 and word.isupper())
                or not is_name_word(folded)):
            continue
        found.append(word)
    return tuple(found)


def latin_words(text: str) -> tuple[str, ...]:
    """Every Latin-letter word of the text, as written and in order, also one written against
    Han text."""
    return tuple(word for word in _runs(text) if _LATIN.match(fold(word)) is not None)


TITLES: Final[frozenset[str]] = frozenset(
    "dr mr mrs ms miss mx prof professor sir madam dame lord lady st rev fr sr jr coach captain "
    "capt officer pastor detective sergeant sgt judge chef".split())
"""Titles and roles before a name ("Dr. Lee", "Coach Bela"): never the name a mention
writes."""
_APPOSITION: Final = re.compile(r"\s*(?:,|\s[-–—]\s|[–—(])\s*")
"""What sets a description beside a name ("Bela, my coworker", "my coworker, Bela")."""
_POSSESSIVE: Final = re.compile(r"[^\W\d_]['’]s?(?![^\W\d_])")
"""A possessive ("Joe's wife", "James' sister"): a name before it is someone else's."""
_JOINS: Final[frozenset[str]] = frozenset(
    "from at of in on with who and or the by for to".split())
"""Words that may follow a name in a mention that still names it ("Jhon from work")."""


def written_name(mention: str | None) -> str | None:
    """The name an unresolved mention writes, or None.

    The first capitalised name word of a Latin mention after any title or role ("Jhon from
    work": "Jhon"; "Dr. Lee": "Lee"; "Coach Bela": "Bela"), or a mention that is one lower-case
    Latin word and no common word ("jhon"). A name beside a description gives the name ("Bela,
    my coworker", "my coworker, Bela"). Pronouns, descriptions ("my friend", "Joe's wife",
    "Uber driver") and mentions in other scripts ("小红") write none.
    """
    if mention is None or not mention.strip():
        return None
    parts = [part for part in _APPOSITION.split(mention.strip().rstrip(")")) if part]
    if len(parts) > 1:
        return next((name for part in parts if (name := written_name(part)) is not None), None)
    possessive = list(_POSSESSIVE.finditer(mention))
    if possessive:
        # Only a name after the possessive's noun names the one meant ("the user's cousin
        # Bela"); "Joe's wife" names her by someone else.
        mention = mention[possessive[-1].end():]
        if not name_words(mention):
            return None
    words = [word for word in _WORD.findall(mention) if fold(word) not in TITLES]
    if not words or any(_LATIN.match(fold(word)) is None for word in words):
        return None
    named = [word for word in name_words(mention) if fold(word) not in TITLES]
    if named:
        following = words[words.index(named[0]) + 1:]
        if following and following[0][:1].islower() and fold(following[0]) not in _JOINS:
            return None  # a name word that qualifies a noun ("Uber driver")
        return named[0]
    if len(words) == 1 and len(words[0]) >= 2 and fold(words[0]) not in COMMON_WORDS:
        return words[0]
    return None


def as_written_key(owner_run_id: str, unit_no: int, held: Iterable[str], first: int) -> str:
    """The content-free key of the entity one extraction unit of an Add stores facts on as
    written under one spelling, apart from the stored entities ``held``.

    ``sha256(canonical_json(["aml-mint-as-written-v3", owner_run_id, unit_no, sorted held ids,
    first]))`` in lowercase hex: ids and a position only, in its own namespace, so it never
    equals a declaration's ``mint_key`` and holds no name. ``first`` is the first position of
    the unit that writes the spelling (`first_writing`). Every fact of the unit held apart from
    the same stored ones under one spelling is stored on that one entity ("Jhon called me." and
    "Jhon got a new job." beside a brother John), and a fact under another spelling on another
    one ("Jonh got a new job."); the commit that stores the first mints it. A reader recognises
    such an entity by recomputing the keys a position that stored a fact on it may have used
    (`written_keys`) from its candidate row and its proposal, and comparing them with the
    entity's ``mint_key``.
    """
    data = canonical_json(["aml-mint-as-written-v3", owner_run_id, unit_no, sorted(set(held)),
                           first])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def position_written_key(owner_run_id: str, unit_no: int, position: int, slot: int) -> str:
    """The content-free key an entity held as written was minted under for one position and
    slot (``sha256(canonical_json(["aml-mint-as-written-v1", owner_run_id, unit_no, position,
    slot]))``); a reader still recognises such an entity by it."""
    data = canonical_json(["aml-mint-as-written-v1", owner_run_id, unit_no, position, slot])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@functools.lru_cache(maxsize=4096)
def written_keys(owner_run_id: str, unit_no: int, position: int, slot: int,
                 held: tuple[str, ...]) -> frozenset[str]:
    """Every key a slot of one position may have stored its fact apart from the stored
    entities ``held`` under: the `as_written_key` of each first position up to its own, and
    the position's own key (`position_written_key`)."""
    return frozenset((*(as_written_key(owner_run_id, unit_no, held, first)
                        for first in range(position + 1)),
                      position_written_key(owner_run_id, unit_no, position, slot)))


def position_spellings(statement: str, anchors: Iterable[EntityChoiceV1]) -> frozenset[str]:
    """The spellings one position of a unit writes, folded (`first_writing`): the name words of
    its statement, and the name each of its mentions kept as written writes."""
    found = {fold(word) for word in name_words(statement)}
    for choice in anchors:
        if isinstance(choice, UnresolvedChoiceV1) and choice.reason == "as_written" and (
                name := written_name(choice.mention)) is not None:
            found.add(fold(name))
    return frozenset(found)


def first_writing(spellings: Mapping[int, frozenset[str]], spelling: str | None,
                  position: int) -> int:
    """The first position of a unit that writes ``spelling``, never one after ``position``:
    ``spellings`` holds the unit's positions' spellings (`position_spellings`), and ``position``
    stands for itself when no earlier one writes it, or when there is no spelling. The facts of
    a unit held apart under one spelling share the entity of that first position
    (`as_written_key`)."""
    if spelling is None:
        return position
    folded = fold(spelling)
    return min((other for other, found in spellings.items()
                if other < position and folded in found), default=position)


def kept_as_written(choice: EntityChoiceV1) -> bool:
    """Whether an admitted anchor is an unresolved mention kept as written (reason
    ``as_written``): review stores its fact on an entity of its own."""
    return isinstance(choice, UnresolvedChoiceV1) and choice.reason == "as_written"
