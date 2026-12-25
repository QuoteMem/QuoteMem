"""Which parts of a text name a value as no longer the case.

One reader for every place that needs the replaced half of a sentence: the
forget's units (``forget.units``) and the older planners. It reads stored
text only, never the words of a request.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from quotemem.core import privacy_epoch
from quotemem.core.forget_match import negated
from quotemem.core.forget_reword import (
    _DANGLING,  # pyright: ignore[reportPrivateUsage]
    _LIGHT,  # pyright: ignore[reportPrivateUsage]
    CODE_RUN,
    HAN_CONTRAST,
    HAN_VOID,
    _contrasts,  # pyright: ignore[reportPrivateUsage]
    _ending,  # pyright: ignore[reportPrivateUsage]
    contrast_tail,
    reworded_statement,
)
from quotemem.core.judge_structure import ended_parts, replaced_ranges
from quotemem.core.privacy import clause_pieces
from quotemem.core.statement import token_seq

_HAN_RUN: Final = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
"""A run of Han characters, as an English statement copies a Han word ("芝麻汤圆")."""
_TITLE_WORDS: Final = ("Dr", "Mr", "Mrs", "Ms", "Mx", "Prof", "St", "Mt", "Jr", "Sr")
"""The titles a name is told with, whose period ends no sentence ("Dr. Lee")."""
_SENTENCE_DOT: Final = r"\." + "".join(rf"(?<!\b{title}\.)" for title in _TITLE_WORDS) + (
    r"(?=\s|$)")
"""A period that ends a sentence: before a space or the end, never after a title nor inside an
e-mail address or a number ("3.5")."""
_IN_CLAUSE: Final = (r"(?:[^,;.!?\n]|\.(?:(?!\s|$)|"
                     + "|".join(rf"(?<=\b{title}\.)" for title in _TITLE_WORDS) + r"))")
"""A character of an English clause: any but a clause mark, a period too when it ends no
sentence (`_SENTENCE_DOT`)."""
_EN_ENDED: Final = re.compile(
    r"\bno\s+longer\b[^,;]*"
    r"|(?:^|[,;])\s*(?P<gone>[^,;]*?\bany(?:\s?more|\s+longer))\b"
    r"|\b(?:stopped|quit)\s+[^,;]*"
    r"|\b(?:moved|switched|changed|transferred)\s+(?:away\s+)?(?P<left>from\s+[^,;]+?)"
    r"(?=\s+(?:to|into)\b|[,;]|$)"
    r"|\b(?P<before>used\s+to|previously|formerly)\b[^,;]*"
    r"|\b(?P<prior>previous|former)\s+\w+[^,;]*", re.IGNORECASE)
"""An English part that names a value as no longer the case with no contrast beside it: "no
longer freelances for Ostrander", "I don't live at 3 Quarry Lane anymore" (or "any more", "any
longer"), "stopped using an old address", "from Thistle Road" of "moved from Thistle Road to
Saffron Avenue", "used to work at Ruijin Hospital", "the previous one was 07700 900 552". The
rule reads them (`_named_values`); a part of `_EN_ENDED_MORE` never hides one."""
_EN_ENDED_MORE: Final = re.compile(
    r"\b(?P<went>left)\s+(?!(?:for|behind|over|with|to|on|in|at|after|before|early|late|home|"
    r"alone|me|him|her|them|us|it|a|an|my|our|his|their|your)\b)[^,;]*?"
    r"(?=\s+(?:for|to|and|with|after|before|at|because|since|when|so|but|then|early|late|"
    r"this|tonight|today|no\s+longer|stopped|quit|used\s+to|previously|formerly|previous|"
    r"former|moved|relocated|switched|changed|transferred)\b|[,;.!?]|$)"
    r"|\b(?:moved|relocated)\s+(?:away\s+|out\s+|back\s+)?"
    r"(?P<left>(?:from|out\s+of)\s+[^,;]+?)(?=\s+(?:to|into)\b|[,;]|$)"
    r"|\b(?:moved|switched|changed|transferred)\s+(?P<object>(?:(?:my|our|his|her|their|the|"
    r"the\s+user['’]s)\s+)?[a-z][\w'’-]*(?:\s+[a-z][\w'’-]*)?)\s+"
    r"(?P<moving>from\s+[^,;]+?)(?=\s+(?:to|into)\b|[,;]|$)"
    r"|(?:^|(?<=[.;!?\n]))\s*(?P<past>previously|formerly|in\s+the\s+past|until\s+recently)"
    r"\s*,[^,;]*", re.IGNORECASE)
"""More English parts that name a value as no longer the case: "left Saint Elwin" of "I left
Saint Elwin; ...", up to a word that names a value as ended too ("left because I" of "I left
because I no longer work there"), "from Thistle Road" of "We moved out of Thistle Road" ("moved
from" is `_EN_ENDED`'s), "from 5521" of "I changed my PIN from 5521 to 7730" (a change of the
thing it names, ``object``), "Previously, I worked at Ruijin Hospital.". The rule reads them
more narrowly than `_EN_ENDED`'s, and leavings not at all: the judge reads those
(`_ended_kinds`)."""
_ENDED_WORDS: Final = re.compile(
    r"no\s+longer|any(?:\s?more|\s+longer)|\b(?:stopped|quit|left|moved|relocated|switched|"
    r"changed|transferred|used\s+to|previous(?:ly)?|former(?:ly)?|in\s+the\s+past|"
    r"until\s+recently)\b", re.IGNORECASE)
"""The words every part of `_EN_ENDED` holds: a text with none of them has no such part."""
_EN_VOID: Final = re.compile(
    r"(?:^|(?<=[,;!?\n])|(?<=\.)(?=\s)"
    + "".join(rf"(?<!\b{title}\.)" for title in _TITLE_WORDS) + r")"
    rf"{_IN_CLAUSE}*?\b(?P<ends>"
    r"(?:is|are|was|were)\s+no\s+longer\s+(?P<mine>my|mine|our|ours|the\s+user['\u2019]s)\b"
    rf"(?![ \t]+[\w-]+['\u2019]s\b){_IN_CLAUSE}*"
    r"|(?:is|are|was|were)\s+no\s+longer\s+(?:valid|in\s+use|used|active|current|working|"
    r"correct|needed|available|in\s+service)\b"
    r"|no\s+longer\s+(?:works?|applies|apply|exists?)\b"
    r"(?!\s+(?:at|for|in|with|as|on|from|to|under)\b)"
    r"|(?:is|are|was|were|has\s+been|have\s+been|got)\s+(?:cancell?ed|expired|deactivated|"
    r"disabled|disconnected|replaced|invalid|void(?:ed)?|retired|discontinued|obsolete|"
    r"revoked|closed|out\s+of\s+"
    r"(?:date|use|service))\b"
    r"|(?:has|have)\s+expired\b|\b(?:expired|lapsed)\b"
    r"|(?:isn['\u2019]t|is\s+not|aren['\u2019]t|are\s+not|wasn['\u2019]t|was\s+not)\s+"
    r"(?:valid|in\s+use|active|current)\b"
    r"|(?:isn['\u2019]t|is\s+not|aren['\u2019]t|are\s+not|wasn['\u2019]t|was\s+not)\s+"
    r"(?P<ours>my|mine|our|ours|the\s+user['\u2019]s)\b(?![ \t]+[\w-]+['\u2019]s\b)"
    rf"{_IN_CLAUSE}*?\bany(?:\s?more|\s+longer)\b)", re.IGNORECASE)
"""An English clause naming a value before the words saying it no longer holds (``ends``):
"1745 is no longer valid" of "The door code changed to 2960, so 1745 is no longer valid.", "My
old locker code 4471 no longer works", an old e-mail address before "no longer works", "the
old 365102 is cancelled", "Dr. Vantreese is no longer my dentist" and "Brindle House
isn't my local anymore" (one of the user's own: ``mine``, ``ours``; never "no longer my
sister's dentist")."""
_VOID_WORDS: Final = re.compile(
    r"no\s+longer|cancel|expired|lapsed|deactivated|disabled|invalid|void|retired|"
    r"discontinued|obsolete|revoked|closed|disconnected|replaced|out\s+of|n['’]t\b|\bnot\b",
    re.IGNORECASE)
"""The words every clause of `_EN_VOID` holds: a text with none of them has no such clause."""
_HAN_ENDED: Final = re.compile(
    r"\u4ece[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?"
    r"(?=\u642c|\u6362|\u8f6c|\u6539)"
    r"|(?P<quit>\u4ece[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?)"
    r"(?=\u8f9e(?:\u804c|\u53bb|\u6389))"
    r"|(?:\u79bb\u5f00|\u505c\u7528|\u6362\u6389|\u8f9e\u53bb|\u8f9e\u6389)"
    r"[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*"
    r"|(?P<change>(?:^|(?<=[,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]))"
    r"[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n\u4ece]+?)"
    r"(?=(?:\u6362|\u6539)\u4e86?(?:\u6210|\u4e3a|\u5230))")
"""A Chinese part that names a value as no longer the case: the place moved away from, ahead of
the verb of moving or changing, the place resigned from, ahead of 辞职, 辞去 or 辞掉 (``quit``:
"从华美医院" of "我从华美医院辞职了"), what is left, resigned or no longer used, or what a
clause telling what a value changed to names ahead of its verb ("门禁密码1745" of "门禁密码
1745改成2960了", "我把手机号13912345678" of "我把手机号13912345678改成了13698765432")."""
_HAN_NOT_MINE: Final = re.compile(
    "(?:^|(?<=[,;，；、。！？!?\n]))"
    "(?P<lead>[^,;，；、。！？!?\n]+?)"
    "(?:不再是|(?:已经|早就|早已)不是)"
    "我们?的")
"""A Chinese clause naming one that is no longer the user's: "李医生" of "李医生不再是我的牙医
了" (不再是, 已经不是 or 早就不是, then 我的 or 我们的; never "不再是我妈妈的")."""
_HAN_OLD_VALUE: Final = re.compile(
    "(?P<mark>旧|原来|原先|以前|之前|老(?=号|地址|账号|卡|邮箱|电话|手机|车牌|密码|门牌|工号|会员))"
    "[^我你他她在]{0,16}$")
"""An old mark (``mark``) opening the value right before the words that end it ("旧的 818256 "
of "旧的 818256 不用了", "老地址上海路18号已经" of "老地址上海路18号已经不用了"), with no clause of
its own between them (no 我, 你, 他, 她 or 在)."""
_HAN_THEIRS: Final = re.compile(
    "(?:他们|她们|他|她|它|别人|人家|儿子|孩子|妻子|女儿|丈夫|老公|老婆|妈妈|妈|爸爸|爸|姐姐|姐|"
    "妹妹|妹|哥哥|哥|弟弟|弟|爷爷|奶奶|外公|外婆|同事|同学|朋友|室友|邻居|老板|老师|领导)的")
"""Someone else's, in Chinese ("同事的" of "我同事的旧工牌", "他的", "姐姐的"): what follows is
another's thing."""
_EN_USER: Final = re.compile(
    r"\W*(?:(?:previously|formerly|in\s+the\s+past|until\s+recently)\s*,\s*)?"
    r"(?:[\w'\u2019-]+\.?\s+){0,3}?(?:i|we|the\s+user)\b(?!['\u2019]s)", re.IGNORECASE)
_CLAUSE_START: Final = re.compile(
    r"[!?;,\uff0c\uff1b\u3002\uff01\uff1f\n]|" + _SENTENCE_DOT)
"""Where a clause ends: a clause mark, or a period that ends a sentence (`_SENTENCE_DOT`)."""
EMAIL_VALUE: Final = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
"""An e-mail address as the value a sentence names, in letters of any script."""


def _clause_at(text: str, at: int) -> str:
    """The clause of ``text`` holding position ``at``: from its last clause mark before it."""
    return text[max((match.end() for match in _CLAUSE_START.finditer(text, 0, at)), default=0):]


_OWNER: Final = re.compile(
    r"\W*(?:(?:previously|formerly|in\s+the\s+past|until\s+recently)\s*,\s*)?"
    r"(?:(?:so|and|but|then)\s+)?(?P<owner>my|our|the\s+user['’]s|the)\s+", re.IGNORECASE)
"""How a clause's subject opens when it is a tie or thing of the user's ("My brother", "The
user's book club") or one named by its noun alone ("The club")."""
_MINE: Final = re.compile(r"\W*(?:(?:so|and|but|then)\s+)?(?:my|our|the\s+user['’]s)\s+$",
                          re.IGNORECASE)
"""All a clause holds before a "previous" or "former" one of the user's ("My " of "My former
employer was Northgate Freight.")."""
_PRIOR_WAS: Final = re.compile(
    r"\s+(?P<noun>(?-i:[a-z][\w'’-]*|[A-Z]{2,}s?)(?:\s+(?-i:[a-z][\w'’-]*|[A-Z]{2,}s?))?)"
    r"\s*,?\s*(?:(?:is|are|was|were)\s+)?(?:the\s+)?(?=(?-i:[A-Z0-9]))", re.IGNORECASE)
"""What follows "previous" or "former" when the clause names what that one was, up to the value:
its noun, then "was" or the value set beside it (" employer was " of "My former employer was
Northgate Freight.", " boss " of "My former boss Quentin Hale ...", " GP " of "My former GP Dr.
Varga ..."), never another word ("My former colleague works at ...", "My previous flat was
near ..."). A noun with a word opening a qualifier (`_QUALIFIERS`: "manager at" of "My former
manager at Northgate Freight retired.") names no value (`_ended_parts`)."""
_PAST_MINE: Final = re.compile(
    r"\s*,\s*(?:my|our)\s+(?![\w-]+['’]s\b)(?P<noun>(?:[a-z'’-]+\s+){0,3}?)(?:was|were)\s+"
    r"(?:the\s+)?(?=(?-i:[A-Z0-9]))", re.IGNORECASE)
"""One of the user's named, after "Previously," or "In the past,", as what it was, up to the
value (", my gym was " of "In the past, my gym was Ironworks."): the user's previous one, never
another's ("In the past, my sister's flat was ...") nor where it was ("In the past, my gym was
next to ...")."""
_RUN_WORD: Final = r"[A-Z0-9](?:[\w&@+'’-]|\.(?=\w))*"
_NAMED_RUN: Final = re.compile(
    rf"(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof|St|Mt)\.?[ \t]+)?{_RUN_WORD}"
    rf"(?:[ \t]+(?:(?:of|the|de|du|da|van|von|la|le|del|&)[ \t]+)*{_RUN_WORD})*")
"""A name, number or code a clause names one as: capitalized words or digits, with a title
before them and "of", "the" or "&" between them ("Northgate Freight", "Dr. Varga", "Bank of
Leeds", "9 Ravel Close", "07700 900 552"), never two names "and" joins."""
_VERBS: Final = frozenset({
    "no", "not", "is", "are", "was", "were", "has", "have", "had", "does", "do", "did",
    "doesn't", "don't", "didn't", "isn't", "aren't", "wasn't", "used", "stopped", "quit",
    "left", "moved", "relocated", "switched", "changed", "transferred", "will", "would", "can",
    "now",
    "still", "also", "just", "never", "got", "became", "previously", "formerly",
})
"""Words that end a clause's subject: an auxiliary, a negation or a verb of change."""
_SUBJECT_ENDS: Final = frozenset({
    *_VERBS, "the", "a", "an", "at", "in", "on", "of", "for", "with", "from", "to", "near",
    "by", "around", "about", "into", "onto", "over", "under", "after", "before", "since",
    "during", "and", "or", "but", "so", "then", "who", "which", "that", "whose", "where",
    "when", "there", "here", "these", "those", "this", "it", "its", "my", "our", "his", "her",
    "their", "i", "we", "he", "she", "they", "you",
})
"""Words that end a clause's subject besides `_VERBS`: a preposition or another function word
("at" of "The user's appointment at Saint Elwin Hospital is cancelled.")."""
_SUBJECT_VERBS: Final = frozenset({
    "live", "work", "meet", "play", "go", "attend", "teach", "train", "study", "drive", "own",
    "use", "take", "visit", "run", "sing", "swim", "rent", "stay", "coach", "volunteer",
    "rehearse", "practice", "practise", "belong", "come", "commute", "shop", "like", "love",
    "prefer", "need", "want", "sell", "buy", "make", "keep", "see", "call", "help", "manage",
    "lead", "write", "read", "get", "leave", "move",
})
"""Verbs that end a subject of more than one word ("live" of "The user's parents live in
...")."""
_PLAIN: Final = frozenset({
    "old", "older", "oldest", "elder", "eldest", "young", "younger", "youngest", "little",
    "big", "baby", "twin", "new", "current", "previous", "former", "ex", "late",
})
"""Words of a subject that tell nothing of which one it is ("older" of "My older brother",
"former" of "My former boss")."""
_KIN: Final = MappingProxyType({
    "dad": "father", "daddy": "father", "papa": "father", "pa": "father", "pop": "father",
    "mom": "mother", "mum": "mother", "mommy": "mother", "mummy": "mother", "mama": "mother",
    "ma": "mother", "hubby": "husband", "wifey": "wife", "grandma": "grandmother",
    "granny": "grandmother", "nana": "grandmother", "grandpa": "grandfather",
    "granddad": "grandfather", "grandad": "grandfather", "bro": "brother", "sis": "sister",
    "kids": "children", "kid": "child",
})
"""Kin words by the word statements name their tie with ("dad" as "father", "kids" as
"children")."""
_BARE_KIN: Final = re.compile(
    r"\W*(?:(?:so|and|but|then)\s+)?(?=(?:"
    + "|".join(sorted({*_KIN, *_KIN.values()} - {"kids", "kid", "children", "child"},
                      key=len, reverse=True))
    + r")(?:['’]s)?\b(?![ \t]+(?-i:[A-Z])))", re.IGNORECASE)
"""A clause opening with a kin word alone, as a name: "Mom no longer lives in Fenwick.", never
one opening a name ("Mother Teresa", "Father Michael")."""
_QUALIFIERS: Final = frozenset({
    "at", "in", "on", "of", "for", "with", "from", "to", "near", "by", "around", "about",
    "into", "onto", "over", "under", "after", "before", "since", "during",
})
"""Words that open a qualifier after a subject ("from" of "The children from my street ...",
"in" of "My sister in law ..."): it names another one, or one of several."""
_TRIP: Final = (
    r"breakfast|brunch|lunch|lunchtime|dinner|supper|coffee|drinks|work|school|class|"
    r"practice|training|rehearsal|church|mass|the\s+(?:meeting|checkup|appointment|party|show|"
    r"game|match|concert|movie|service|session|shift|day|night|weekend|airport|station|"
    r"conference)|my\s+(?:shift|workout|appointment|checkup|lesson|class)")
"""What one goes out for, or comes back from, in a day ("lunch", "the checkup")."""
_GONE_OUT: Final = re.compile(
    rf"\s+(?:(?:after|before)\s+(?:{_TRIP}|noon|midnight|dawn|dusk|sunrise|sunset)\b"
    rf"|for\s+(?:{_TRIP}|a\s+(?:walk|run|meeting|conference|trip|checkup|break)|"
    rf"an\s+(?:appointment|errand|hour)|home|errands)\b"
    rf"|with\b"
    rf"|at\s+(?:noon|night|midnight|lunch(?:time)?|dinnertime|dawn|dusk|sunrise|sunset|"
    rf"\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm|a\.m\.|p\.m\.|o['’]clock)|\d{{1,2}}:\d{{2}}|"
    rf"(?:[1-9]|1[0-2])\b(?![:.]?\d))"
    rf"|(?:early|late)\b(?!\s+(?:last|this|next|in|on|that)\b)"
    rf"|(?:this\s+(?:morning|afternoon|evening)|tonight|today)\b)", re.IGNORECASE)
"""A time of day or an errand after a place left that makes it a trip out, no change: "We left the
Harbour Hotel after breakfast.", "I left the office early.", "... at 6pm", "... at noon",
"... with a prescription", "... for lunch". The judge reads any other leaving ("after six
years", "late last night"): the rule takes none (`_ended_kinds`)."""
type _Subject = tuple[str, tuple[str, ...]]
"""Whom a clause is about (`_subject_split`): ``("user", ())``, one of the user's (``"mine"``:
"My older brother" as ``("mine", ("brother",))``) or one named by its noun alone (``"the"``:
"The club" as ``("the", ("club",))``), with the words that name it."""


def _kin(word: str) -> str:
    """A kin word as the word statements name its tie with (`_KIN`: "dad's" as "father's"); any
    other word as it is."""
    base, mark = (word[:-2], "'s") if word.endswith(("'s", "’s")) else (word, "")
    return _KIN.get(base, base) + mark


@privacy_epoch.memo(maxsize=4096)
def _subject_split(clause: str, *, possession: bool = False) -> tuple[_Subject | None, int]:
    """Whom a clause is about and where its subject ends. For a possession, wait for
    a noun before treating a possible role as a verb ("my former coach").
    The user when its subject is the
    user (`_EN_USER`), else one of the user's or one named by its noun alone (`_OWNER`), by its
    words up to the first verb, preposition or other function word (`_VERBS`,
    `_SUBJECT_ENDS`, `_SUBJECT_VERBS`: "appointment" of "The user's appointment at Saint Elwin
    Hospital ..."), without the words that tell nothing of which one it is (`_PLAIN`), a kin
    word as statements name its tie (`_KIN`: "My dad" as "father", and "Mom" alone as
    "mother", `_BARE_KIN`); "The user's sister's dentist" is ``("mine", ("sister's",
    "dentist"))``. None for any other subject ("Tom", "Dr. Lee"), and for one a qualifier
    follows (`_QUALIFIERS`: "The children from my street ...", "My sister in law ...")."""
    user = _EN_USER.match(clause)
    if user is not None:
        return ("user", ()), user.end()
    opening = _OWNER.match(clause)
    kin = None if opening is not None else _BARE_KIN.match(clause)
    if opening is None and kin is None:
        return None, 0
    start = opening.end() if opening is not None else kin.end() if kin is not None else 0
    words: list[str] = []
    seen = False
    qualified = False
    end = start
    for match in re.finditer(r"\S+", clause[start:]):
        stripped = match.group().strip(",.;:!?\"()")
        folded = stripped.casefold()
        # The kin word a clause opens with names its tie as a name would ("Mom").
        word = folded if not seen and kin is not None else stripped
        if (folded in _VERBS or folded in _SUBJECT_ENDS
                or not re.fullmatch(r"[a-z][a-z'’-]*", word)
                or (seen and (words or not possession) and folded not in _PLAIN and (
                    re.search(r"(?:ed|[^s'’u]s)$", folded) is not None
                    or folded in _SUBJECT_VERBS))):
            qualified = folded in _QUALIFIERS
            break
        seen = True
        end = start + match.end()
        if folded not in _PLAIN:
            words.append(_kin(folded))
        if stripped != match.group():
            break
    if not words:
        return None, start
    if qualified:
        return None, end
    return ("the" if opening is not None and opening["owner"].casefold() == "the" else "mine",
            tuple(words)), end


def _subject(clause: str) -> _Subject | None:
    """Whom a clause is about (`_subject_split`)."""
    return _subject_split(clause)[0]


_MOVED_FROM: Final = re.compile(r"moved\s+(?:away\s+)?from\b", re.IGNORECASE)
"""A move away told as "moved from" or "moved away from"."""
_THEIR: Final = re.compile(r"(?:his|her|their)\s+", re.IGNORECASE)
"""A thing named as someone's by a pronoun ("her dentist", "their gym")."""


def _the_user(text: str, at: int) -> bool:
    """Whether the clause of ``text`` holding position ``at`` has "the user" as its subject
    (`_EN_USER`), as a statement names the user: "his", "her" or "their" there is the user's."""
    found = _EN_USER.match(_clause_at(text, at))
    return found is not None and found.group().casefold().endswith("user")


def _object_subject(words: str, *, user: bool = False) -> _Subject | None:
    """Whom the object of a change is about, as a subject (`_subject_split`): "my shift" as
    ``("mine", ("shift",))``; a bare noun as one named by its noun alone, its plural's "s"
    left out ("gyms" as ``("the", ("gym",))``). A thing named with "his", "her" or "their"
    ("Mum changed her dentist ...") is another's, None, but in a clause about "the user"
    (``user``: "The user changed their dentist ...")."""
    pronoun = _THEIR.match(words)
    if pronoun is not None:
        if not user:
            return None
        words = f"my {words[pronoun.end():]}"
    subject = _subject(f"{words} was")
    if subject is not None:
        return subject
    noun = words.casefold().split()[-1]
    noun = noun[:-2] if noun.endswith(("ches", "shes", "sses", "xes")) else (
        noun[:-1] if noun.endswith("s") and not noun.endswith("ss") else noun)
    return "the", (noun,)


def _apposed(text: str, low: int) -> int:
    """Where the value of a clause naming it as no longer holding starts, when the clause holds
    nothing before its ending words but follows a value set off by commas ("5521" of "My old PIN,
    5521, no longer works."): at that value; else at ``low``."""
    if low < 1 or text[low - 1] != ",":
        return low
    start = len(text) - len(_clause_at(text, low - 1))
    if start < 2 or text[start - 1] != "," or not text[start:low - 1].strip():
        return low
    return start


type _EndedPart = tuple[int, int, bool, str, _Subject | None]
"""A part of a text naming a value as no longer the case (`_ended_parts`): its range, whether
the text alone gives it as the user's own, its kind and, for a change of a thing a clause
names after its verb, whom that thing is about."""


def _named_as(text: str, at: int, noun: str) -> list[_EndedPart]:
    """The value a clause names the user's previous one (``noun``) as, from ``at``
    (`_NAMED_RUN`: "Northgate Freight" of "My former employer was Northgate Freight.", "Quentin
    Hale" of "My former boss Quentin Hale now works at ..."), as a part of the user's own about
    that one (`_mine_noun`); none for a value told as another's ("Ruijin Hospital's" of
    "Previously, my roommate was Ruijin Hospital's head nurse.", "Ironworks'")."""
    run = _NAMED_RUN.match(text, at)
    if run is None or any(word.endswith(("'s", "’s", "'", "’")) for word in run.group().split()):
        return []
    return [(run.start(), run.end(), True, "", _mine_noun(noun))]


def _mine_noun(noun: str) -> _Subject | None:
    """Whom the user's one a clause names by ``noun`` is about, as a subject ("employer" as
    ``("mine", ("employer",))``, `_subject_split`), the words saying it no longer holds left
    out ("local" of "local anymore")."""
    return _subject(f"my {_ANY_MORE.split(noun)[0].strip()} was")


_ANY_MORE: Final = re.compile(r"\bany(?:\s?more|\s+longer)\b", re.IGNORECASE)
""""anymore", "any more" or "any longer"."""


@privacy_epoch.derived
@privacy_epoch.memo(maxsize=8192)
def _ended_parts(text: str) -> tuple[_EndedPart, ...]:
    """The parts of a text that name a value as no longer the case, whoever's they are
    (`_EN_ENDED`, `_EN_VOID`, `_HAN_ENDED`, `_han_void`, `_HAN_NOT_MINE`), each with whether the
    text alone gives it as the user's own, its kind and whom a change's object is about. The
    user's own: the value the user's previous or former one is named as, alone (`_PRIOR_WAS`,
    `_PAST_MINE`, `_named_as`: "Northgate Freight" of "My former employer was Northgate
    Freight.", "Ironworks" of "In the past, my gym was Ironworks.", none of "My former
    colleague works at ..."), the words naming one said to be no longer the user's ("Dr.
    Vantreese" of "Dr. Vantreese is no longer my dentist", "李医生不再是我的" of "李医生不再是我的
    牙医了") or a Chinese clause naming the old value itself ("旧的 818256 不用了"); its
    clause's other words are read as any other part's. The kind is ``"used"`` for a part
    saying what held before after "used to", "previously" or "formerly" (`_EN_ENDED`),
    ``"past"`` for a clause opening with "Previously," "In the past," or "Until recently,"
    (`_EN_ENDED_MORE`), ``"voided"`` for an English clause naming a value before
    the words saying it no longer holds ("1745 is no longer valid", with a value set off by
    commas before them: `_apposed`), ``"left"`` for leaving a place ("I left Ruijin
    Hospital.", "I left Ruijin Hospital after six years."), ``"moved"`` for moving away from a
    place told as "moved from" or "moved away from" (`_MOVED_FROM`), ``"moved out"`` for any
    other move away ("moved out of", "moved back from", "relocated from"), ``"object"`` for a
    change of a thing its clause names after the verb ("I changed my PIN from 5521 to 7730"),
    ``"void"`` for a Chinese clause naming a value before the words ending it, ``"quit"`` for
    the place a Chinese clause tells the user resigned from ("从华美医院"), ``"change"``
    for what a Chinese clause telling what a value changed to names ahead of its verb (a code
    there is whole, never the last characters of another: "5530" of "车位号5530换成了15530" is
    no form of 15530; none of someone else's thing, `_HAN_THEIRS`), else empty. Leaving with a
    time of day or on an errand ("left the hotel after breakfast", `_GONE_OUT`) is no
    change."""
    parts: list[_EndedPart] = []
    if _ENDED_WORDS.search(text):
        for match in _EN_ENDED.finditer(text):
            group = next((name for name in ("gone", "left") if match[name] is not None), None)
            low, high = match.span(group) if group is not None else match.span()
            kind = ("used" if match["before"] is not None
                    else "moved" if match["left"] is not None
                    and _MOVED_FROM.match(text, match.start()) else "")
            parts.append((low, high, False, kind, None))
            start = len(text) - len(_clause_at(text, low))
            if match["prior"] is not None and _MINE.fullmatch(text[start:low]) and (
                    named := _PRIOR_WAS.match(text, match.end("prior"))) is not None and not (
                    _QUALIFIERS.intersection(named["noun"].casefold().split())):
                parts += _named_as(text, named.end(), named["noun"])
        for match in _EN_ENDED_MORE.finditer(text):
            if (match["went"] is not None and _GONE_OUT.match(text, match.end())) or (
                    match["left"] is not None and _MOVED_FROM.match(text, match.start())):
                continue
            group = next((name for name in ("left", "moving") if match[name] is not None), None)
            low, high = match.span(group) if group is not None else match.span()
            kind = ("past" if match["past"] is not None
                    else "left" if match["went"] is not None
                    else "moved out" if match["left"] is not None else "object")
            parts.append((low, high, False, kind, None if match["object"] is None
                          else _object_subject(match["object"], user=_the_user(text, low))))
            if match["past"] is not None and (
                    named := _PAST_MINE.match(text, match.end("past"))) is not None:
                parts += _named_as(text, named.end(), named["noun"])
    if _VOID_WORDS.search(text):
        for match in _EN_VOID.finditer(text):
            named = bool(text[match.start():match.start("ends")].strip())
            low = match.start() if named else _apposed(text, match.start())
            if match["mine"] is None and match["ours"] is None:
                parts.append((low, match.end(), False, "voided", None))
            else:
                # One said to be no longer the user's: the words that name it, about the one
                # of the user's the words after "my" name.
                noun = _mine_noun(text[match.end("mine" if match["mine"] is not None
                                                 else "ours"):match.end()])
                if named:
                    parts.append((low, match.start("ends"), True, "voided", noun))
                elif low != match.start():
                    parts.append((low, match.start() - 1, True, "voided", noun))
    if not _HAN_RUN.search(text):
        return tuple(parts)
    parts += [(*match.span(), False, "change" if match["change"] is not None
               else "quit" if match["quit"] is not None else "", None)
              for match in _HAN_ENDED.finditer(text)
              if match["change"] is None or not _HAN_THEIRS.search(match["change"])]
    parts += [(low, high, old, "void", None) for low, high, old in _han_void(text)]
    parts += [(match.start("lead"), match.end(), True, "", None)
              for match in _HAN_NOT_MINE.finditer(text)]
    return tuple(parts)


def _han_void(text: str) -> list[tuple[int, int, bool]]:
    """The Chinese clauses of a text that name a value before the words saying it no longer
    holds (`HAN_VOID`), each with whether an old mark opens that value right before them
    (`_HAN_OLD_VALUE`): such a part names the old value itself, a name too ("旧的 818256 不用
    了", "老地址上海路18号已经不用了"). One without names a number, code or e-mail address alone
    ("那个 6620 的密码已经失效了"), and one with neither names nothing ("妈妈说周末去西湖不用了",
    "我在华美医院的停车卡过期了"): what is void there is another thing. One of someone else's
    (`_HAN_THEIRS`: "我同事的旧工牌1745作废了") names none. Whether a number, code or e-mail
    address one names is a forgotten fact's thing is read against that fact
    (`_han_void_held`)."""
    found: list[tuple[int, int, bool]] = []
    for match in HAN_VOID.finditer(text):
        lead = match["lead"]
        if _HAN_THEIRS.search(lead):
            continue
        old = _HAN_OLD_VALUE.search(lead)
        if old is not None:
            found.append((match.start("lead") + old.start(), match.end(), True))
        elif CODE_RUN.search(lead) is not None or EMAIL_VALUE.search(lead) is not None:
            found.append((match.start(), match.end(), False))
    return found


def ended_clause(text: str) -> tuple[int, str, bool] | None:
    """The last clause of a quoted sentence when it names a value as no longer the case.

    Where the clause starts, its words, and whether a contrast word opens it in
    Chinese. None when nothing stands before it or nothing marks it as ended.
    """
    boundary, tail, marked = _ending(text)
    if (boundary <= 0 or not text[:boundary].rstrip() or not tail
            or (not marked and not ended_parts(text))):
        return None
    return boundary, tail, marked


def replaced_text(text: str) -> tuple[tuple[int, int], ...]:
    """Where a quoted sentence sets a value apart as no longer the case.

    For the quotes of a memory known to have replaced a value. A closing contrast
    or ended clause runs to the end of the quote. Any other part is read where it
    stands, in each clause.
    """
    closing = ended_clause(text)
    if closing is not None and (closing[2] or ended_parts(text[closing[0]:])):
        return ((closing[0], len(text)),)
    found = {(low, high) for low, high, *_ in _ended_parts(text) if low < high}
    encoded = text.encode("utf-8")
    for start, end in clause_pieces(text):
        low = len(encoded[:start].decode("utf-8"))
        clause = encoded[start:end].decode("utf-8")
        high = low + len(clause)
        found |= {(low + first, low + last) for first, last in replaced_ranges(clause)}
        if marked := HAN_CONTRAST.search(clause):
            # What ended may stand before the words that say so. The clause goes with
            # them, unless it is all the quote says.
            alone = not token_seq(text[:low] + " " + text[high:])
            found.add((low + marked.start() if alone else low, low + marked.end()))
    return tuple(sorted(found))


_ONLY_DENIED: Final = re.compile("[不没非](?!.*[再了])")
"""A Chinese part that denies a thing and does not say that it ended ("不是榆树馆")."""


def over(text: str) -> tuple[tuple[int, int], ...]:
    """Where the person says that something is over: the closest parts of each clause that
    `replaced_text` finds ("left Elm Hall" of "I left Elm Hall for Birch Hall."), none that a
    word before it denies ("I never left Elm Hall.") and none that is only a denial."""
    raw, over = text.encode("utf-8"), list[tuple[int, int]]()
    for first, last in clause_pieces(text):
        at, clause = len(raw[:first].decode("utf-8")), raw[first:last].decode("utf-8")
        found = replaced_text(clause)
        over += [(at + low, at + high) for low, high in found if not any(
            low <= start and end <= high and (start, end) != (low, high) for start, end in found)
            and not negated(clause[:low]) and not _ONLY_DENIED.match(clause, low)]
    return tuple(over)


def still_told(text: str) -> str:
    """A text without what it says is over (`over`)."""
    kept, at = list[str](), 0
    for low, high in over(text):
        kept.append(text[at:max(at, low)])
        at = max(at, high)
    return "".join((*kept, text[at:]))


def replaced_part(statement: str) -> tuple[str, str] | None:
    """A stored statement without the value it replaced, and that value.

    Read from the statement alone: its closing contrast ("..., not the erhu.",
    in either script) or the value a change left ("moved from Oslo to Bergen").
    None when the statement sets no value apart.
    """
    tail = contrast_tail(statement)
    if tail is not None:
        return tail
    inner = _contrasts(statement)
    if len(inner) == 1:
        # It stands in the middle: what follows it stays with the rest.
        value = inner[0]["value"].strip()
        rest = reworded_statement(statement, names={}, values=[value])
        if rest is not None:
            return rest[0], value
    boundary, value, marked = _ending(statement)
    if marked and boundary > 0 and token_seq(statement[:boundary]):
        return statement[:boundary].rstrip() + "。", value
    ranges = replaced_ranges(statement)
    if len(ranges) == 1:
        start, end = ranges[0]
        if start and statement[end:].startswith(" to "):
            return statement[:start].rstrip() + statement[end:], statement[start:end]
    # A last clause of its own ("... by bank transfer and no longer pays by card."): what
    # stands before its joining word is a statement by itself.
    for low, high, *_ in _ended_parts(statement):
        joint = _DANGLING.search(statement[:low].rstrip())
        if joint is not None and not token_seq(statement[high:]):
            kept = statement[:joint.start()].rstrip()
            if len(set(token_seq(kept)) - _LIGHT) > 1:
                return kept + ".", statement[low:high].rstrip(" .。")
    return None
