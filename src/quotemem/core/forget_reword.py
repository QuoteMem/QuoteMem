"""A complete forget's rewording of a memory that tells the forgotten detail beside other facts.

"Forget my wife's name" takes the memories that give the name, and with them, before this
step, every other memory whose statement still showed it: "Lin Xiaoyu is an architect." went
with the name although the user asked to forget only the name. A correction lost its new
value the same way ("The user moved from Shanghai to Hangzhou last month." after "forget
that I lived in Shanghai"), and so did a statement bundling the forgotten detail with
another fact ("The user plays badminton at 星河体育馆 on weekends." after "forget which
sports hall I play at").

Such a memory is reworded instead: the forgotten name gives way to the tie the user has to
its bearer, as a stored naming memory states it ("The user's wife is an architect."), and
a forgotten detail leaves with the phrase that carries it ("The user moved to Hangzhou last
month.", "The user plays badminton on weekends."). This module is the pure text step:
`tie_descriptions` reads the ties, `forgotten_values` the details, `reworded_statement`
writes the new statement or refuses. The forget then admits the new statement only after
checking it again (``ForgetOwner._admit_wording``): it shows no forgotten word, it keeps the
statement's predicate, the memory's readable quotes still support what it says, and the
forget judge finds it does not state the forgotten fact. Anything else is taken as before
(fail closed). A tie stands for a name only when the user asked to forget the name.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

from quotemem.core.category_terms import category_terms
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_detail import (
    COLOURS,
    DetailRequest,
    detail_request,
    detail_reworded,
    quote_ranges,
)
from quotemem.core.forget_detail import (
    detail_values as attribute_values,
)
from quotemem.core.forget_match import (
    HONORIFIC,
    asked_by,
    asks_name,
    chain_ties,
    clauses,
    command_body,
    direct_user_tie,
    name_only,
    negated,
    quote_tie_conflict,
    tied_name,
    ties,
    told_tie,
    words_exclusion,
)
from quotemem.core.forget_parts import current_parts
from quotemem.core.judge_structure import (
    _CALENDAR,  # pyright: ignore[reportPrivateUsage]
    _REPLACEMENT_JOINS,  # pyright: ignore[reportPrivateUsage]
    _TIME_PHRASES,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.privacy_epoch import text_pattern
from quotemem.core.recall_agent import content_terms, name_question_rest
from quotemem.core.statement import (
    canonical_statement,
    entity_handle_spans,
    folded,
    own_token,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.core.written_names import latin_words

MAX_REWORDINGS: Final = 16
"""The most memories one forget rewords; the others are taken as before."""

_HAN_KIN: Final = (
    "男朋友", "女朋友", "表哥", "表姐", "表弟", "表妹", "堂哥", "堂姐", "堂弟", "堂妹", "哥哥",
    "姐姐", "弟弟", "妹妹", "爸爸", "妈妈", "父亲", "母亲", "老婆", "妻子", "老公", "丈夫",
    "儿子", "女儿", "奶奶", "爷爷", "外婆", "外公", "姥姥", "姥爷", "叔叔", "阿姨", "舅舅",
    "姑姑", "朋友", "同事", "室友", "邻居", "老板", "宠物", "猫", "狗",
)
"""The Han kin words an English statement may keep as its tie ("The user's 表哥 is named
志强."), longest first."""
_HAN_TIE: Final = "|".join(_HAN_KIN)
_SIDE: Final = r"(?: on (?:his|her|their|the user['’]s) (?:mother|father)['’]s side)"
"""The side of the family a tie may be told with ("older male cousin on his mother's side",
as a statement glosses "表哥")."""
_DESCRIPTION: Final = (r"(?P<description>[a-z][a-z-]*(?:(?:['’]s)? [a-z][a-z-]*){0,3}"
                       rf"{_SIDE}?|(?:{_HAN_TIE}))")
"""A tie as it reads after "the user's": "wife", "best friend", one of another person's
("brother's girlfriend", "daughter's piano teacher"), or a Han kin word ("表哥")."""
_NAME: Final = rf"(?P<name>{HONORIFIC}[^,.;:]{{1,64}}?)"
_TIES: Final = (
    re.compile(rf"The user's {_DESCRIPTION} is (?:named|called) {_NAME}\."),
    re.compile(rf"The user's {_DESCRIPTION}'s name is {_NAME}\."),
    re.compile(rf"The name of the user's {_DESCRIPTION} is {_NAME}\."),
    re.compile(rf"The user has (?:a|an) {_DESCRIPTION} (?:named|called) {_NAME}\."),
    re.compile(rf"{_NAME} is the user's {_DESCRIPTION}\."),
    re.compile(rf"{_NAME} is the (?P<role>[a-z][a-z-]*) of the user's {_DESCRIPTION}\."),
)
"""The statements that tie a name to a person or animal of the user's: "林晓雨 is the
user's wife.", "The user's dog is named Biscuit.", "Gregor is the husband of the user's
sister." (the user's sister's husband)."""
_APPOSITION: Final = re.compile(rf"The user's {_DESCRIPTION} (?!(?:his|her|their|its|the|a|an)\b)"
                                rf"{_NAME}(?= (?:is|was|has|had|"
                                r"works|lives|likes|loves|goes|plays|runs|studies|attends)\b)")
"""A memory naming the bearer after the tie it describes ("The user's boss Henrik works
from the Berlin office."): the tie is the memory's own."""
_NOT_TIES: Final = frozenset({"name", "names", "nickname", "real name", "full name"})
_NAMED_NOUN: Final = (r"(\b(?:a|an|the)\s+[a-z][a-z-]*)\s+(?:named|called)\s+{value}"
                      r"(?=[\s.,;]|$)")
"""A noun phrase the value names ("a company named 青柠科技"): the noun stays, the name goes."""
_NAMING_WORD: Final = r"\b(?:named|called|nicknamed|renamed|known\s+as|name\s+is)"
_NAMING_VERB: Final = re.compile(rf"{_NAMING_WORD}\s*$", re.IGNORECASE)
"""A name right after a naming verb states the name itself: such a memory is no rewording's."""
_NAMED_AGAIN: Final = re.compile(
    rf"(?:\s+(?:and|also|is|was))*\s+(?P<verb>{_NAMING_WORD})\s+", re.IGNORECASE)
"""What gives the same bearer another name right after the first (" and nicknamed ")."""
_POSSESSED: Final = re.compile(
    r"(?:\bthe user['’]s|\b(?:his|her|their|its))"
    rf"(?P<words>(?: (?:[a-z][a-z'’-]*|{_HAN_TIE})){{1,4}}{_SIDE}?)(?P<gap>,? )$", re.IGNORECASE)
"""A possessive description right before a name ("the user's dog ", "The user's paternal
grandmother "): when it describes the name's bearer by its tie, the name only identifies it
and leaves alone; any other description ("the user's son walks ") is not the bearer's."""
_PARENTHESIS: Final = re.compile(r"^\s*[(（][^)）]{1,64}[)）]")
"""A parenthesis right after a name or value: another form of it ("李伟 (Li Wei)")."""
_NEGATION: Final = re.compile(
    r"(?:\b(?:not|no|never|nor|without|no longer|neither)\b|n['’]t\b)", re.IGNORECASE)
"""A negated statement: no phrase of it leaves alone ("is not friends with Sofia")."""
_FROM_TO: Final = r"\s+from\s+(?:the\s+)?{value}(?=\s+to\b)"
_LEFT_AND: Final = r"\b(?:left|quit)\s+(?:the\s+)?{value}\s+and\s+"
_FIRST_OF_TWO: Final = (r"(\b(?:with|and|at|in|to|for|from|near|visited|visit|visits)\s+)"
                        r"(?:the\s+)?{value}\s+and\s+"
                        r"(?=(?:the user['’]s |the |a |an |my |his |her |their )\w"
                        r"|(?-i:[A-Z\u3400-\u9fff]))")
"""The forgotten value first of two ("with Tom and Lucas"): only it and its "and" leave, when
the "and" joins it to another noun phrase (never "works at 青柠科技 and lives in Seattle")."""
_LAST_OF_TWO: Final = r",?\s+and\s+(?:the\s+)?{value}(?=[\s.,;]|$)"
"""The forgotten value last of two ("with Lucas and Tom"): only "and" and it leave."""
_MEMBER: Final = r"(?-i:[Tt]he user|[A-Z][\w'’-]*|[\u3400-\u9fff]+)"
"""One member of a list of names: the user, a capitalized word or a Han run."""
_COUNTED: Final = re.compile(
    rf"\b(?:two|three|four|five|both|2|3|4|5)\s+(?P<noun>[a-z]+)s,?\s+{_MEMBER}$",
    re.IGNORECASE)
"""A counted plural tie before the one left ("two colleagues, 小王")."""
_PLURAL_SUBJECT: Final = re.compile(
    rf"(?P<owner>\s*the user['’]s\s+)(?P<noun>[a-z]+)s(?P<gap>\s+)(?P<verb>are|were)\s+"
    rf"{_MEMBER}$", re.IGNORECASE)
"""A plural tie the two are the complement of ("The user's colleagues are 小王")."""
_WHAT_THE_USER_IS: Final = re.compile(r"The user (?:is|was) (?:a|an) [a-z][a-z-]*\.",
                                      re.IGNORECASE)
"""What the user is, one noun: it says something of its own ("The user is a designer." of
"The user is a designer at Bluefin Labs.")."""
_SINGULAR: Final = {"are": "is", "were": "was", "have": "has"}
"""A verb agreeing with two, and its form agreeing with one."""
_AGREE_ANY: Final = frozenset({
    "came", "went", "did", "had", "saw", "made", "took", "got", "met", "said", "ran", "ate",
    "drove", "flew", "gave", "left", "sat", "spent", "won", "will", "would", "can", "could",
    "may", "might", "should", "must",
})
"""Verbs that agree with one as with two."""
_TOGETHER: Final = re.compile(
    r"\b(?:both|together|each other|one another|they|them|their|theirs)\b", re.IGNORECASE)
"""Words that still speak of two: a coordination left with one member cannot keep them."""
_PHRASE: Final = r"\s+(?:at|in|near|from|with|for)\s+(?:the\s+)?{value}(?=[\s.,;]|$)"
_BARE: Final = re.compile(
    r"\b(?:live|lives|lived|living|stay|stays|stayed|work|works|worked|working|is|was|are|"
    r"were|be|based|located|born|move|moves|moved|grew up|go|goes|went|study|studies|studied|"
    r"attend|attends|attended|friends|married|engaged|dating|together)$", re.IGNORECASE)
"""Words a place or company phrase completes ("lives in Shanghai", "works at 青柠科技",
"friends with Sofia"): without it they say nothing, so their phrase never leaves alone."""
_DANGLING: Final = re.compile(
    r"(?:\b(?:at|in|near|from|to|with|for|of|and|the|a|an)|['’]s|,)\s*[.!]?$", re.IGNORECASE)
_LIGHT: Final = frozenset({
    "the", "a", "an", "user", "s", "is", "are", "was", "were", "has", "have", "had", "and",
    "of", "to", "in", "at", "on", "for", "with", "from", "by", "this", "that", "be", "been",
    "also", "now", "i", "the user",
})
_REMOVABLE: Final = frozenset({"from", "at", "in", "near", "with", "for", "and", "the", "a",
                               "an", "left", "quit", "named", "called"})
"""The words a value's phrase takes with it ("from Shanghai", "left Northwind and", "named
Clover")."""
_KINDS: Final = (
    ("幼儿园", "kindergarten"), ("小学", "primary school"), ("初中", "middle school"),
    ("中学", "middle school"), ("高中", "high school"), ("大学", "university"),
    ("学院", "college"), ("学校", "school"), ("医院", "hospital"), ("诊所", "clinic"),
    ("体育馆", "sports hall"), ("健身房", "gym"), ("银行", "bank"), ("餐厅", "restaurant"),
    ("餐馆", "restaurant"), ("酒店", "hotel"), ("公司", "company"), ("科技", "company"),
    ("集团", "company"), ("Inc", "company"), ("Corp", "company"), ("Ltd", "company"),
    ("Corporation", "company"), ("Academy", "school"), ("Primary", "primary school"),
    ("Elementary", "elementary school"), ("面包店", "bakery"), ("商店", "shop"), ("Café", "cafe"),
    ("咖啡馆", "cafe"), ("咖啡店", "cafe"), ("理发店", "salon"), ("工作室", "studio"),
    *((kind.title(), kind) for kind in (
        "elementary school", "primary school", "middle school", "high school", "school",
        "preschool", "kindergarten", "university", "college", "hospital", "clinic", "bank",
        "restaurant", "hotel", "company", "bakery", "cafe", "shop", "store", "studio", "salon")),
)
"""The word a place's or an organisation's name ends with, and the kind it names."""
_LATIN_RUN: Final = re.compile(r"(?<![\w'’-])[A-Z][\w-]*(?: [A-Z][\w-]*)*")
_HAN_RUN: Final = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]{2,}")
_STARTS: Final = frozenset({"the", "a", "an", "this", "that", "my"})
"""Words a statement starts with only by its sentence case: no name or value."""


_ASKED_KINDS: Final = (
    (("school", "university", "college", "kindergarten"),
     ("学校", "小学", "中学", "大学", "学院", "幼儿园")),
    (("company",), ("公司", "单位", "employer", "firm", "workplace")),
    (("hospital", "clinic"), ("医院", "诊所")),
    (("sports hall", "gym"), ("体育馆", "健身房", "球馆")),
    (("restaurant",), ("餐厅", "餐馆", "饭店")),
    (("bank",), ("银行",)), (("hotel",), ("酒店", "宾馆")),
)
"""The kinds a request may ask a name of, and the words it asks them by ("学校" for 晨光小学)."""


def names_bearer(request: str, word: str) -> bool:
    """The request directly names this bearer or describes it by this noun.

    A place at the end of a longer description may locate somebody else. Require
    the whole object after "name of" or the last link of a possessive chain.
    """
    text = folded(command_body(request) or request)
    if _NAME_ASKED.search(text) is None:
        return False
    if asked_by(request, word, word, whole=True):
        return True
    matches = list(value_pattern(word).finditer(text))
    if len(matches) != 1:
        return False
    (match,) = matches
    owner, tail = text[:match.start()], text[match.end():]
    if not (asks_name(tail, whole=True) or (
            _NAME_ASKED.search(tail) and not name_question_rest(tail))):
        return False
    return not owner or bool(_OWNER_BEFORE.fullmatch(owner)) or bool(direct_user_tie(owner))


def asked_kinds(request: str) -> frozenset[str]:
    """The kinds a request asks a place of by their own word ("company" of "忘掉我在哪家公司
    上班", "sports hall" of "我在哪个体育馆打球"): a place standing as one of them tells no more
    than the request does."""
    text = request.casefold()
    return frozenset(name for names, words in _ASKED_KINDS for name in names
                     if any(word in text for word in (*names, *words)))


def _asks_for_name(request: str) -> bool:
    return _NAME_ASKED.search(request) is not None


def asked_sources(request: str, statements: Sequence[str]) -> list[str]:
    """What is forgotten of each of ``statements`` (the targets): the values of it the
    request shows, when it shows one ("上海" of "The user moved from 杭州 to 上海." for "忘掉我在
    上海住过": "杭州" is the value the user kept), else the names of the kind whose name it
    asks (`asked_values`: "Maple Grove Elementary" of "Ruby goes to Maple Grove Elementary."
    for "forget the name of my daughter's school", never "Ruby"), else the whole statement;
    and the request. Once one shows the kind asked, one showing none of it gives nothing:
    "Ruby is the user's daughter." only tells whose school it is."""
    found = [request]
    kinds = {statement: asked_values(statement, request) for statement in statements
             } if _asks_for_name(request) else dict[str, list[str]]()
    shown = any(kinds.values())
    for statement in statements:
        asked = [run for run in _runs(statement) if token_contained(run, request)]
        found += asked or kinds.get(statement, []) or ([] if shown else [statement])
    return found


_NAME_ASKED: Final = re.compile(r"\bnames?\b|名字|名称", re.IGNORECASE)
"""A request asking a name ("the name of my daughter's school", "学校的名字"), not which one
("which school my daughter goes to", "哪个学校": the kind goes too)."""


_DETAIL: Final = re.compile(r"\b(?:where|which|what)\b|哪|什么", re.IGNORECASE)
"""A request asking a detail of a fact ("forget where I work", "忘掉我在哪家公司上班")."""


def detail_values(statement: str, request: str) -> list[str]:
    """The values a request asking a detail ("where I work", "哪家公司") asks of a statement:
    its names and Han runs but the one it is about ("Leo" of "Leo attends Willowbrook
    Primary." for "which school my son goes to"), when the request asks such a detail; none
    otherwise."""
    if not _DETAIL.search(request):
        return []
    return [run for run in _runs(statement) if not re.match(
        rf"\s*(?:the user['’]s\s+(?:(?-i:[a-z-]+)\s+){{1,3}})?{re.escape(run)}(?![\w-])",
        statement, re.IGNORECASE)]


def asked_values(statement: str, request: str, *, naming: bool = False) -> list[str]:
    """The names of places or organisations a statement shows whose kind (`kind_of`) the
    request asks a name of: "晨光小学" of "The user's daughter attends 晨光小学." for "忘掉我女儿
    学校的名字", whatever annotations the extraction gave."""
    # A search may offer related kinds. To take a name the requested noun must
    # describe this place itself, or its broader kind (a primary school is a school).
    if naming:
        kinds = tuple(" " + kind for word, kind in _KINDS if word.casefold() in request.casefold()
                      and names_bearer(request, word))
    else:
        kinds = tuple(asked_kinds(request))
    return [run for run in _runs(statement) if (kind := kind_of(run)) and kind.endswith(kinds)]


_SHORT_TITLES: Final = frozenset(
    "mr mrs ms mx dr prof sr jr st mt rev hon fr gen col capt lt sgt gov sen rep".split())
"""Titles written short before a period and a name ("Prof" of "Prof. Ingersoll"): no value of
their own, so forgetting one person's name never cuts another's title ("Prof. Marchetti")."""


def _word_boundaries(statement: str) -> str:
    """Leave offsets intact and keep each unspaced character apart from Latin words."""
    if statement.isascii():
        return statement
    return "".join("." if own_token(c) else c for c in statement)


def _runs(statement: str) -> list[str]:
    """The capitalized Latin runs of a statement, the sentence case of a leading article
    left out, and its runs of two or more Han characters. A short title before its period
    ("Dr" of "Dr. Okafor", `_SHORT_TITLES`) is no run."""
    runs: list[str] = []
    # Keep token boundaries across scripts. Otherwise a name written
    # against Han text loses its first word and only its ending is
    # considered forgotten, including in an unrelated replacement.
    for match in _LATIN_RUN.finditer(_word_boundaries(statement)):
        run = match.group()
        if run.casefold() in _SHORT_TITLES and statement[match.end():match.end() + 1] == ".":
            continue
        if match.start() == 0 and run.split()[0].casefold() in _STARTS:
            run = run.partition(" ")[2]
        if len(run) > 1 and run.casefold() not in _LIGHT:
            runs.append(run)
    return [*runs, *(match.group() for match in _HAN_RUN.finditer(statement))]


def _named_tie(text: str) -> tuple[str, str] | None:
    """The complete assertion, excluding appositions with more facts."""
    for pattern in _TIES:
        if match := pattern.fullmatch(text):
            description = match["description"]
            if role := match.groupdict().get("role"):
                description = f"{description}'s {role}"
            return match["name"].strip(), description
    return None


def tie_descriptions(statements: Sequence[str]) -> dict[str, str]:
    """The tie each name the ``statements`` give is borne under, as it reads after "the
    user's" ("wife", "best friend", "sister's husband"): from the statements that only tie a
    name to the user's person or animal, and from a memory's own leading description ("The
    user's boss Henrik works ..."). A name two statements tie differently gives none."""
    found: dict[str, set[str]] = {}
    for statement in statements:
        # A gloss in parentheses after the tie is no part of it ("志强 is the user's older male
        # cousin (表哥).").
        text = re.sub(r"\s*[(（][^)）]{1,32}[)）](?=\.$)", "", statement.strip())
        if tie := _named_tie(text):
            name, description = tie
            if description not in _NOT_TIES:
                found.setdefault(name, set()).add(description)
        else:
            # "The user's wife is Sofia." says who the wife is by her name alone.
            told = told_tie(statement)
            if told is not None:
                found.setdefault(told[1], set()).add(told[0])
                continue
            match = _APPOSITION.match(text)
            # No kin word is a name: "The user's paternal grandmother is also called 兰兰奶奶."
            if (match is not None and match["description"] not in _NOT_TIES
                    and not _kin_word(match["name"].strip())):
                found.setdefault(match["name"].strip(), set()).add(match["description"])
    return {name: next(iter(ties)) for name, ties in found.items() if len(ties) == 1}


def forgotten_values(statement: str, sources: Sequence[str]) -> list[str]:
    """The values a statement shares with what is forgotten (``sources``: the user's request,
    the forgotten memories' statements): each run of capitalized Latin words ("Shanghai",
    "Northwind") and of two or more Han characters ("星河体育馆", "上海"), whole, that a
    source shows (``token_contained``). A name the statement shows only after a title is one
    only where a source shows it after no title or the same one (`_titled_alike`: "Lee" of
    "The user's dentist is Dr. Lee." is none for a forgotten "Prof. Lee"). A run the statement
    shows only as the letters of a code is none (`_code_letters`: "BA" of "BA 1170 now, not
    BA 2490"): the code, digits and all, is the value."""
    return list(dict.fromkeys(run for run in _runs(statement)
                              if not _code_letters(run, statement)
                              and any(token_contained(run, source) and _titled_alike(
                                  run, statement, source) for source in sources)))


def _code_letters(run: str, statement: str) -> bool:
    """Whether every showing of a run in a statement is the capital letters right before a
    code's digits (`_codes`: "BA" of "BA 1170")."""
    starts = [code.start for code in _codes(statement) if code.lettered is not None]
    found = statement.find(run)
    if found < 0 or not starts:
        return False
    while found >= 0:
        end = found + len(run)
        if not any(start >= end and not statement[end:start].strip(" -") for start in starts):
            return False
        found = statement.find(run, end)
    return True


_TITLE_BEFORE: Final = re.compile(
    r"(?<![\w'’-])(?P<title>(?:Prof|Dr|Mrs?|Ms|Mx|Rev|Sgt|Capt|Lt|Gen|Col|Sr|Fr|Hon|Gov|Sen|Rep)"
    r"\.?|Professor|Doctor|Mister|Miss|Madam|Sir|Dame|Lady|Lord|Aunt|Auntie|Uncle|Coach|Captain|"
    r"Judge|Nurse|Officer|Detective|Sergeant|Reverend|Pastor|Rabbi|Father|Sister|Brother|Grandma|"
    r"Grandpa|Granny|Nana|Cousin|Mayor|Senator|Governor|President)\s+(?:[A-Z][\w'’-]*\s+){0,2}\Z")
"""A title in title case before a name, at most two given names between ("Dr. " of "Dr. Lee",
"Prof. Ann " of "Prof. Ann Lee")."""
_SHORT_FORMS: Final = {"professor": "prof", "doctor": "dr", "mister": "mr", "captain": "capt",
                       "sergeant": "sgt", "reverend": "rev", "auntie": "aunt"}


def title_before(text: str, start: int) -> str | None:
    """The title a name at ``start`` of a text stands after, in its short form ("prof" of
    "Professor Lee", "Prof. Lee" and "Prof. Ann Lee"); None for a name after no title."""
    title = _TITLE_BEFORE.search(text[max(0, start - 64):start])
    if title is None:
        return None
    word = title["title"].rstrip(".").casefold()
    return _SHORT_FORMS.get(word, word)


def _titles_before(run: str, text: str) -> set[str | None]:
    """The title each showing of a run in a text stands after (`title_before`); None for a
    showing after no title."""
    pattern = text_pattern(rf"(?<![\w'’-]){re.escape(run)}(?![\w'’-])")
    return {title_before(text, match.start()) for match in pattern.finditer(text)}


def _titled_alike(run: str, statement: str, source: str) -> bool:
    """Whether a source shows a run of a statement as the same person: the statement shows it
    after no title somewhere, or the source shows it after no title or a title the statement
    gives it ("Dr. Lee" and "Lee" are alike, "Dr. Lee" and "Prof. Lee" are not)."""
    own = _titles_before(run, statement)
    if not own or None in own:
        return True
    theirs = _titles_before(run, source)
    return not theirs or bool(theirs & (own | {None}))


HAN_CONTRAST: Final = re.compile(
    r"(?:不|没|非|以前|原来|原先|之前|曾经|代替|取代|替代)[^,;，；、。！？!?\n]*")
"""A Chinese clause's part from a word that says what is not, or no longer, the case: the
"not 14 Oak Street" of "I live at 27 Pine Lane now, not 14 Oak Street" said in Chinese, or a
"no longer at" a company. A word that names the new value ("switched to", "renamed") is
none."""


_CONTRAST_LEAD: Final = (
    r"(?:,\s+(?:not|no\s+longer|formerly|previously)|"
    r",?\s+(?:instead\s+of|rather\s+than|in\s+place\s+of|replacing|(?:and|but)\s+not))\s+")
_NOT_TAIL: Final = re.compile(
    _CONTRAST_LEAD + r"(?:(?:the|a|an)\s+)?"
    r"(?P<value>[^\s,;，；][^,;，；]{0,63}?)(?:\s+(?:any\s?more|any\s+longer))?"
    r"\s*[.!?。]?\s*(?=[,;，；]|$)", re.IGNORECASE)
"""A tail that names what is not, or no longer, the case, up to the next comma or the end:
"..., not 14 Oak Street.", "..., not Dr. Okafor.", "..., no longer 4471.", "..., not 3K728
anymore." (the value without "anymore"), "... rather than Arkwright Media.", "... BA1170 now
and not BA2490."."""
HAN_VOID: Final = re.compile(
    "(?:^|(?<=[,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]))"
    "(?P<lead>[^,;\uff0c\uff1b\u3001\u3002\uff01\uff1f!?\n]*?)"
    "(?:\u4e0d(?:\u518d)?(?:\u80fd)?(?:\u4f7f)?\u7528\u4e86|\u6ca1\u7528\u4e86|\u4f5c\u5e9f"
    "|\u5931\u6548|\u8fc7\u671f|\u6ce8\u9500|\u505c\u7528|\u4e0d\u7b97\u6570|\u4e0d\u4f5c\u6570"
    "|\u65e0\u6548)")
"""A Chinese clause naming a value before the words saying it no longer holds: "旧的 818256
不用了" of "借书证换了新号 18256，旧的 818256 不用了。" (不用了, 不能用了, 作废, 失效, 过期, 注销,
停用, 无效; `_han_void` reads which value)."""
_VOID_TAIL: Final = re.compile(
    r"(?P<tail>(?:,\s*|;\s*|\s+(?=(?:and|so|but|while)\s))(?:(?:and|so|but|while)\s+)?"
    r"(?P<value>[^\s,;，；][^,;，；]{0,63}?)\s+(?:is|was|are|were|has\s+been|have\s+been)\s+"
    r"(?:no\s+longer\s+(?:valid|in\s+use|used|active|current|working)|cancell?ed|expired|"
    r"deactivated|invalid|void|retired|discontinued|obsolete|revoked|out\s+of\s+service))"
    r"\s*[.!?。]?\s*(?=[,;，；]|$)", re.IGNORECASE)
"""A last clause saying a value is no longer valid, after a comma, a semicolon or "and", "so",
"but": ", so 1745 is no longer valid" of "The user's door code is 2960, so 1745 is no longer
valid.", ", and the old badge 365102 is cancelled" (`_void_values` reads its value)."""
CODE_RUN: Final = re.compile(
    r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*(?:[ -][0-9A-Za-z]*[0-9][0-9A-Za-z]*)*")
"""A number or a code: runs of Latin letters and digits, each with a digit, joined by single
spaces or hyphens ("3K728", "07700 900 123", "555-0142")."""


def _code_key(code: str) -> str:
    return re.sub(r"[ -]", "", code).casefold()


_PLATE_PROVINCES: Final = "京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼"
"""The characters a Chinese licence plate starts with, one per province ("浙" of "浙A3K728")."""
_PROVINCE: Final = re.compile(rf"[{_PLATE_PROVINCES}][\s·•]?$")
"""A plate's province character right before its letter ("浙" of "浙A3K728", "浙 A3K728")."""
_DATE: Final = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})\s*[-/.年]\s*(?P<month>\d{1,2})\s*[-/.月]\s*(?P<day>\d{1,2})日?"
    r"|(?P<first>\d{1,2})\s*[-/.]\s*(?P<second>\d{1,2})(?:\s*[-/.]\s*\d{2,4})?)(?!\d)")
"""A date ("2019-01-05", "05/01/2019", "01-05", "2019年1月5日"): its numbers are a date's."""
_LETTERS: Final = re.compile(r"(?<![0-9A-Za-z])[A-Z]{1,3}[ -]$")
"""One to three capital letters and a space or a hyphen right before a number, as "BA " in
"BA 2490": part of its code, as "BA2490" writes it."""
_CODE_CONTRAST: Final = re.compile(
    r"(?:,\s*(?:not|no\s+longer)|\b(?:instead\s+of|rather\s+than))\s[^,;.，；。!?！？]*"
    r"|(?:不|没|非|以前|原来|之前|曾经|代替|取代|替代)[^,;，；、。！？!?\n]*", re.IGNORECASE)
"""A part of a text that names what is not, or no longer, the case (", not 6284", "不是6284
那个了", "以前那个尾号6284的号码"): where a code may be given by its last characters."""


@dataclass(frozen=True)
class _Code:
    """One number or code of a text (`CODE_RUN`), read without its spaces and hyphens."""

    key: str
    """With the capital letters before it when its own characters are fewer than four ("ba249"
    of "BA 249", `_LETTERS`)."""
    groups: tuple[str, ...]
    core: str | None
    """A plate's part after its province and letter ("3k728" of "浙A3K728")."""
    dated: bool
    calendar: bool
    """Whether its date could be one, a month and a day in range (`_calendar`: "12-07"; never
    "40-47-84")."""
    lettered: str | None
    """Its key with the capital letters before it ("ba2490" of "BA 2490", `_LETTERS`)."""
    start: int
    """Where it starts in its text: its capital letters left out, but where its key holds
    them."""
    end: int


def _calendar(match: re.Match[str]) -> bool:
    """Whether a date (`_DATE`) could be one: a month of 1 to 12 and a day of 1 to 31, in
    either order when no year leads ("12-07", "2019-01-05"; never "40-47-84")."""
    if match["year"] is not None:
        return 1 <= int(match["month"]) <= 12 and 1 <= int(match["day"]) <= 31
    first, second = int(match["first"]), int(match["second"])
    return any(1 <= month <= 12 and 1 <= day <= 31
               for month, day in ((first, second), (second, first)))


def _dated(text: str, start: int, end: int) -> tuple[bool, bool]:
    """Whether ``text[start:end]`` lies in a date (`_DATE`), and whether that date could be
    one (`_calendar`)."""
    dates = [match for match in _DATE.finditer(text)
             if match.start() <= start and end <= match.end()]
    return bool(dates), any(_calendar(match) for match in dates)


def _plate_at(text: str, start: int) -> bool:
    """Whether a code starting at ``start`` follows a plate's province character."""
    return _PROVINCE.search(text[:start]) is not None


def _letters(text: str, start: int) -> int | None:
    """Where the capital letters that open the number at ``start`` begin (`_LETTERS`: "BA"
    of "BA 2490"); None when it opens with none."""
    if not text[start:start + 1].isdigit():
        return None
    found = _LETTERS.search(text, max(0, start - 5), start)
    return None if found is None else found.start()


def _codes(text: str) -> list[_Code]:
    """The numbers and codes of a text of four characters or more (`CODE_RUN`), with the capital
    letters a number opens with (`_LETTERS`: "BA 249")."""
    found: list[_Code] = []
    for match in CODE_RUN.finditer(text):
        key = _code_key(match.group())
        plate = (match.group()[:1].isalpha() and len(key) - 1 in (5, 6)
                 and _plate_at(text, match.start()))
        letters = _letters(text, match.start())
        lettered = None if letters is None else _code_key(text[letters:match.start()]) + key
        start = match.start()
        if len(key) < 4:
            # A short number is a code only with its letters ("BA 249"), as "BA249" is.
            if letters is None or lettered is None or len(lettered) < 4:
                continue
            key, lettered, start = lettered, None, letters
        dated, calendar = _dated(text, match.start(), match.end())
        found.append(_Code(
            key, tuple(group.casefold() for group in re.split(r"[ -]", text[start:match.end()])
                       if group),
            key[1:] if plate else None, dated, calendar, lettered, start, match.end()))
    return found


_COUNTRY_CODE: Final = 3
"""The most digits a country calling code has."""


def _one_number(one: str, other: str) -> bool:
    """Whether two numbers of seven digits or more are one number, the longer written with a
    country code or the shorter with a trunk "0": the shorter ends the longer, or does
    without its "0" ("447700900123" of "+44 7700 900123" and "07700900123", "8613800001234"
    and "13800001234"). A number of the same length that shares only its last digits with
    it is another."""
    if not (one.isdigit() and other.isdigit()) or len(one) == len(other):
        return False
    shorter, longer = sorted((one, other), key=len)
    # A country code cannot account for more than three extra digits.
    if len(shorter) < 7 or len(longer) - len(shorter) > _COUNTRY_CODE + 1:
        return False
    return (longer.endswith(shorter) and len(longer) - len(shorter) <= _COUNTRY_CODE) or (
        shorter.startswith("0") and len(shorter) >= 8 and longer.endswith(shorter[1:]))


def _code_matches(value: str, text: str, *, ending: bool = False,
                  contrast: bool = False) -> list[tuple[_Code, int, int]]:
    """Each number or code of ``text`` that is one of ``value``'s (`code_forms`), with that one
    of the value and where ``text`` shows it."""
    wanted = _codes(value)
    if not wanted:
        return []
    given = _codes(text)
    tails = [] if contrast else [match.span() for match in _CODE_CONTRAST.finditer(text)]
    shown = {key for code in given for key in (code.key, code.lettered) if key is not None}
    found: list[tuple[_Code, int, int]] = []
    for code_of_text in given:
        key, groups, dated = code_of_text.key, code_of_text.groups, code_of_text.dated
        for code in wanted:
            # Its capital letters before it are part of it: "BA 2490" is "BA2490", and "LH
            # 2490" is another code.
            lettered = (code_of_text.lettered is not None
                        and code_of_text.lettered in (code.key, code.lettered)) or (
                key == code.lettered)
            other_letters = (code_of_text.lettered is not None and code.lettered is not None
                             and code_of_text.lettered != code.lettered)
            if (key == code.key and not other_letters) or lettered:
                # A date's numbers are a date's alone, but a number of six digits or more whose
                # date could be none is the same written either way ("40-47-84" of "404784").
                same = dated == code.dated or (
                    key.isdigit() and len(key) >= 6
                    and not (code_of_text.calendar or code.calendar))
            elif dated or code.dated:
                same = False  # A date's numbers are no other code's, nor another's a date's.
            elif _one_number(key, code.key):
                same = True
            elif code.key.endswith(key):
                # A shorter one is its ending only as two or more of its last groups, as a
                # plate's core, or where a contrast names it so and does not show it whole: one
                # last group alone is a number of its own ("0471" of "020 7946 0471").
                same = key == code.core or any(
                    key == "".join(code.groups[index:])
                    for index in range(1, len(code.groups) - 1)
                ) or ((contrast or any(
                    low <= code_of_text.start and code_of_text.end <= high
                    for low, high in tails)) and code.key not in shown
                    and code.lettered not in shown)
            elif key.endswith(code.key):
                # A longer one is it only as a plate whose core it is, or as a number whose
                # last groups are its groups; a tail may name a value by its last characters.
                same = ending or (
                    key[1:] == code.key and key[:1].isalpha() and len(code.key) in (5, 6)
                    and _plate_at(text, code_of_text.start)) or (
                    len(code.groups) > 1 and groups[-len(code.groups):] == code.groups)
            else:
                same = False
            if same:
                found.append((code, code_of_text.start, code_of_text.end))
                break
    return found


def code_forms(value: str, text: str, *, ending: bool = False,
               contrast: bool = False) -> list[str]:
    """The numbers and codes ``text`` shows that are one of ``value``'s, each as ``text``
    writes it. A number or code (`CODE_RUN`, read without its spaces and hyphens, with the
    capital letters before it: "BA 2490" is "BA2490") of four characters or more is one when
    it is the same ("07700900123" of "07700 900 123"); when it is shorter, as two or more of
    the value's last groups ("900 123" of "07700 900 123"), as a plate's part after its
    province and letter ("3K728" of "浙A3K728"), or as its last characters where a contrast
    names it so ("1234" of "以前那个尾号1234的号码" for "13800001234") and shows no copy of it
    whole; when it is longer, as a plate whose part after its letter it is ("浙A3K728" for
    "3K728") or a number whose last groups are its groups ("07700 900 123" for "900 123"). Two
    numbers of seven digits or more and of different lengths are one when the longer ends with
    the shorter, or with the shorter of eight digits or more without its trunk "0"
    ("07700 900123" of "+44 7700 900123"). Any other code is another: "10471", "B0471" or "020
    7946 0471" for "0471", "0471" for "020 7946 0471", "70215" for "770215", "LH 2490" for "BA
    2490". A date's numbers are a date's alone: "2019-01-05" is no form of "0105", nor "12-07"
    of "1207"; a number of six digits or more whose date could be none is the same written
    either way ("40-47-84" of "404784"). With ``ending`` (a tail naming a value by its last
    characters, `contrasted_values`), any longer code ending with one of the value's is one
    too ("13800001234" for "1234"); with ``contrast`` (``text`` is a contrast), any shorter
    one."""
    return list(dict.fromkeys(text[start:end] for _, start, end in _code_matches(
        value, text, ending=ending, contrast=contrast)))


def code_spans(value: str, text: str, *, contrast: bool = False) -> list[tuple[int, int]]:
    """Where ``text`` shows one of ``value``'s numbers or codes (`code_forms`): the character
    range of each."""
    return [(start, end) for _, start, end in _code_matches(value, text, contrast=contrast)]


_YEAR: Final = re.compile(r"(?:19|20)\d\d|2100")
"""A number a year may be (1900 to 2100)."""
_MONTH: Final = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
                 r"|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_SEASON: Final = r"(?:spring|summer|autumn|fall|winter)"
_YEAR_BEFORE: Final = re.compile(
    r"(?:\b(?:in|since|from|until|till|by|of|during|around|circa|before|after|between|and|to"
    rf"|through|year|class\s+of|{_MONTH}\.?|{_SEASON}(?:\s+of)?)"
    r"|\u5728|\u4e8e|\u4ece|\u5230|\u81ea)\s*$", re.IGNORECASE)
"""The words a year follows ("in 2019", "from 2019 to 2022", "June 2019", "spring 2018", the
Han "in" and "from")."""
MONTH_YEAR: Final = re.compile(rf"\b(?:{_MONTH}\.?|{_SEASON})\s+(?:of\s+)?(?:19|20)\d\d",
                                re.IGNORECASE)
"""A month or a season with its year ("June 2019", "Sept. 2015", "spring 2018"): a time that
other facts share, no value of its own."""
_OWNER_BEFORE: Final = re.compile(r"\b(?:a|an|the|my|his|her|their|our|your)\s+$",
                                  re.IGNORECASE)
"""An article or a possessive before a year that names what it dates ("a 2019 Golf")."""
WRITTEN_DAY: Final = re.compile(
    r"(?<!\d)(?<!\d[/.-])(?P<y1>\d{4})\s*[-/.\u5e74]\s*(?P<m1>\d{1,2})\s*[-/.\u6708]\s*"
    r"(?P<d1>\d{1,2})[\u65e5\u53f7]?(?!\d|[/.-]\d)"
    r"|(?<!\d)(?<!\d[/.-])(?P<a2>\d{1,2})\s*[-/.]\s*(?P<b2>\d{1,2})\s*[-/.]\s*"
    r"(?P<y2>\d{4}|\d{2})(?!\d|[/.-]\d)"
    r"|(?:(?P<y4>\d{4})\s*\u5e74\s*)?(?P<m4>\d{1,2})\s*\u6708\s*(?P<d4>\d{1,2})\s*"
    r"[\u65e5\u53f7]"
    rf"|\b(?P<d5>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m5>{_MONTH})\b\.?"
    r"(?:,?\s+(?P<y5>\d{4}))?"
    rf"|\b(?P<m6>{_MONTH})\.?\s+(?P<d6>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y6>\d{{4}}))?",
    re.IGNORECASE)
"""A date of a day, written with its year or with its month's name: "3/11/2015",
"2015-11-03", "14.09.2019", "3 November 2015", "November 3rd", the Han year, month and day.
Two numbers alone are none ("24/7", "9-5", "1/2")."""


def year_at(text: str, start: int, end: int) -> bool:
    """Whether the number at ``text[start:end]`` is given as a year: a number of 1900 to 2100
    after the words a year follows ("in 2019", "from 2019 to 2022", "June 2019", "spring
    2018"), in a date ("4 March 2016", "May 3rd, 2018"), before the Han "year"
    or as decades ("1990s"), or between an article or a possessive and what it dates ("a 2019
    Golf"); never one a code or PIN gives ("is 1930")."""
    if _YEAR.fullmatch(text[start:end]) is None:
        return False
    after = text[end:]
    return (after.startswith("\u5e74") or re.match(r"s\b", after) is not None
            or _YEAR_BEFORE.search(text[:start]) is not None
            or (_OWNER_BEFORE.search(text[:start]) is not None
                and re.match(r"\s+[A-Za-z]", after) is not None)
            or any(day.start() <= start and end <= day.end() for day in WRITTEN_DAY.finditer(text)))


_NUMBER_GROUPS: Final = re.compile(r"\d+(?:[ .-]\d+)*")
"""A number with its groups, as a phone or a card number is written: "020 7946 0471"."""


def in_longer_number(text: str, start: int, end: int) -> bool | None:
    """Whether the digits at ``text[start:end]`` are only a group of a longer number: "0471" of
    "020 7946 0471" or "555-0471". Digits alone decide. A letter or a label beside them is no
    part of a number ("Pin0471", "b0471", "0471号").

    None leaves the boundary unsettled. A possible copy blocks verification,
    but cannot establish a second occurrence for automatic withholding.
    """
    run = next((match for match in _NUMBER_GROUPS.finditer(text)
                if match.start() <= start and end <= match.end()), None)
    if run is None or run.span() == (start, end):
        return False
    date = _DATE.fullmatch(run.group())
    if date is not None and _calendar(date):
        return False
    # Independent codes have their own boundaries even if their widths differ.
    groups = run.group().split(" ")
    if all(group.isdecimal() for group in groups):
        if all(map(is_code, groups)):
            return False
        before, after = text[run.start():start], text[end:run.end()]
        if (before + after).strip().isdecimal():
            return None
    # The sign belongs to the whole run unless the prefix can be a calling code.
    prefix = text[run.start():start]
    country = prefix[:-1]
    if (text[:run.start()].endswith("+") and end == run.end()
            and country.isdecimal() and len(country) <= _COUNTRY_CODE
            and int(country[0]) != 0 and not prefix[-1].isdecimal()):
        return None
    return True


_OPENING_LETTERS: Final = re.compile(r"[A-Z]{1,3}[ -](?=[0-9])")
"""The capital letters a code opens with, as `_LETTERS` writes them ("BA " of "BA 249")."""


def is_code(value: str) -> bool:
    """Whether a value is one number or code (`CODE_RUN`) of four characters or more, a shorter
    number with the capital letters before it ("BA 249", `_LETTERS`), or a plate
    ("浙A3K728"), which a text shows only as a whole number or code or one of its forms
    (`code_forms`): "0471" is no part of "020 7946 0471"."""
    text = value.strip()
    if text[:1] in _PLATE_PROVINCES:
        text = text[1:].lstrip(" ·•")
    letters = _OPENING_LETTERS.match(text)
    if letters is not None:
        number = text[letters.end():]
        return (CODE_RUN.fullmatch(number) is not None and len(_code_key(number)) < 4
                and len(_code_key(text)) >= 4)
    return CODE_RUN.fullmatch(text) is not None and len(_code_key(text)) >= 4


def codes_of(text: str) -> list[str]:
    """The codes of a text that mix letters and digits, four characters or more without their
    spaces and hyphens (`CODE_RUN`): "B7Q2K9" of "粤B7Q2K9", "A7731"."""
    return list(dict.fromkeys(
        code for code in CODE_RUN.findall(text) if len(_code_key(code)) >= 4
        and any(char.isalpha() for char in code)))


def code_ranges(text: str) -> list[tuple[int, int]]:
    """Whole codes outside calendar dates, with a plate's province or a phone's plus."""
    ranges: list[tuple[int, int]] = []
    for code in _codes(text):
        if code.calendar:
            continue
        start = code.start
        if code.core is not None:
            start = len(text[:start].rstrip(" ·•")) - 1
        elif start and text[start - 1] == "+":
            start -= 1
        ranges.append((start, code.end))
    return ranges


def _contrasts(statement: str) -> list[re.Match[str]]:
    return list(_NOT_TAIL.finditer(statement))


def contrasted_values(statement: str, sources: Sequence[str]) -> list[str]:
    """The values a statement's contrast tails (`_NOT_TAIL`) name, whole, that are forgotten
    too: a ``sources`` text shows the tail's value, or a code of it by its core
    (`code_forms`: "3K728" beside a forgotten "浙A3K728"), or the value shows a name or value
    of the statement a source shows (`forgotten_values`). "14 Oak Street" of "The user lives
    at 27 Pine Lane now, not 14 Oak Street." beside a forgotten "The user used to live at 14
    Oak Street.": a rewording takes the tail with its value, number and all, and the statement
    keeps what it says of its own ("The user lives at 27 Pine Lane now.")."""
    shared = forgotten_values(statement, sources)
    return list(dict.fromkeys([
        *(value for match in _contrasts(statement)
          if (value := match["value"].strip())
          and (any(token_contained(value, source) or code_forms(value, source, ending=True)
                   for source in sources)
               or any(token_contained(run, value) for run in shared)
               or any("@" in word and token_contained(word, source)
                      for word in value.split() for source in sources))),
        *_void_values(statement, sources),
        *(value for match in _FROM_CODE.finditer(statement)
          if is_code(value := match["value"])
          and any(code_forms(value, source) for source in sources))]))


_FROM_CODE: Final = re.compile(r"\bfrom\s+(?P<value>[0-9A-Za-z][0-9A-Za-z -]*?)\s+to\b",
                               re.IGNORECASE)
"""A code a change names as the one it left ("3806" of "The user's storage unit code changed
from 3806 to 23806."): a rewording takes it with its "from" (`_FROM_TO`)."""


def _retirements(text: str) -> list[re.Match[str]]:
    """Clauses explicitly retiring a value, shared by admission and rewording."""
    return list(_VOID_TAIL.finditer(text))


def reports_retirement(text: str) -> bool:
    """A final clause reports the old value going out of use."""
    return bool(_retirements(text) or HAN_VOID.search(text))


def change_parts(source: str) -> tuple[str, str]:
    """Clauses on either side of a comma in a quoted change of value."""
    before, _, after = source.replace("，", ",").partition(",")
    return before, after


_DENIED_LIST: Final = re.compile(
    r"(?P<first>[^,;]+?)(?P<more>(?:,\s+[^,;]+?)*)(?P<join>,?\s+(?:and|or|nor)\s+)(?P<last>[^,;]+)",
    re.IGNORECASE)
"""Several things after one contrast: "Thai, Mexican, and vegetarian restaurants" of "..., not
Thai, Mexican, and vegetarian restaurants"."""


@dataclass(frozen=True, slots=True)
class DeniedList:
    """A contrast that denies several things at once (`denied_list`)."""

    start: int
    """Where the contrast starts in the statement, its comma or "and" included."""
    end: int
    members: tuple[str, ...]

    def asked_of(self, said: Sequence[str]) -> tuple[str, ...]:
        """The members one of the texts ``said`` names."""
        return tuple(member for member in self.members
                     if any(token_contained(member, text) for text in said))


def denied_list(statement: str) -> DeniedList | None:
    """The several things a statement's contrast denies: one "not" holds for all of them, so
    none can lose it. ", and walks the dog" after a single value is a clause, and so is what
    opens with a preposition ("not Leeds, with Ana and Bo")."""
    for match in _contrasts(statement):
        tail = re.split("[;\uff1b]", statement[match.start("value"):], maxsplit=1)[0]
        body = tail.rstrip(" .!?\u3002")
        found = _DENIED_LIST.fullmatch(body)
        if found is None or not found["more"] and "," in found["join"] and (
                found["join"].strip(" ,").casefold() == "and"):
            continue
        members = [re.sub(r"^(?:the|an?)\s+", "", part.strip(), flags=re.IGNORECASE) for part in (
            found["first"], *found["more"].split(","), found["last"]) if part.strip()]
        if not any((token_seq(member) or ("the",))[0] in _LIGHT for member in members):
            return DeniedList(match.start(), match.start("value") + len(body), tuple(members))
    return None


def without_denied(statement: str, denied: DeniedList) -> str:
    """The statement without the whole contrast."""
    return canonical_statement(statement[:denied.start].rstrip() + statement[denied.end:])


def _undenied(statement: str, result: str) -> bool:
    """Whether a rewording says as true what the statement denies: "The user likes tea, cocoa,
    and juice." of "The user likes tea, not coffee, cocoa, and juice."."""
    denied = denied_list(statement)
    if denied is None:
        return False
    head = statement[:denied.start]
    still = next((result[match.start():] for match in _contrasts(result)), "")
    return any(shows(result, member) and not shows(head, member) and not shows(still, member)
               for member in denied.members)


def contrast_tail(statement: str) -> tuple[str, str] | None:
    """A final contrast and the statement before it, for a quoted replacement."""
    for match in _contrasts(statement):
        if match.end() == len(statement):
            return statement[:match.start()].rstrip() + ".", match["value"]
    return None


def only_denies(statement: str, clause: str) -> bool:
    """Whether a clause of a statement is no more than the value it says does not hold."""
    return any(token_seq(clause) == token_seq(match.group()) for match in _contrasts(statement))


_FIELD_OWNER: Final = "The user's "
_SPOKEN_OWNER: Final = "my "
_NEW_FIELD: Final = "new "
_OLD_FIELD: Final = "old "
_ASSIGNS: Final = " is "
_NEW_ASSIGNMENT: Final = _FIELD_OWNER + _NEW_FIELD


def _without_stop(text: str) -> str:
    """Use the same terminal punctuation for a command and its complete object."""
    return text.rstrip(" .。!！")


def _request_object(text: str) -> str:
    """The same list can arrive with or without its request verb."""
    return text.casefold().rstrip(" .。").removeprefix("forget ").removeprefix("忘掉")


def field_assignment(text: str) -> tuple[str, str, str] | None:
    """A single personal field, its value and the value it replaced, if recorded."""
    head, prior = contrast_tail(text) or (text, "")
    subject, sep, current = head.removesuffix(".").partition(_ASSIGNS)
    if not sep or not subject.startswith(_FIELD_OWNER):
        return None
    field = subject[len(_FIELD_OWNER):]
    if not field:
        return None
    return field, current, prior


@dataclass(frozen=True, slots=True)
class NumberedField:
    """A personal field whose entire value is a single numeric code."""

    label: str
    value: str

    @classmethod
    def of(cls, statement: str) -> NumberedField | None:
        assignment = field_assignment(statement)
        if not assignment:
            return None
        label, value, prior = assignment
        if (prior or not value.isascii() or not value.isdecimal() or not is_code(value)
                or any(char.isnumeric() for char in label) or negated(statement)
                or len(clauses(statement, min_terms=0)) != 1):
            return None
        return cls(label, value)

    def read(self, sentence: str) -> str | None:
        """Read only a direct assignment to this field with no words beside the number."""
        body = _without_stop(sentence)
        subject, link, number = body.partition(_ASSIGNS)
        if (not link or len(number) != len(self.value) or not number.isascii()
                or not number.isdecimal() or year_at(body, len(body) - len(number), len(body))):
            return None
        if any(subject.casefold() == (owner + self.label).casefold()
               for owner in (_SPOKEN_OWNER, _FIELD_OWNER)):
            return number
        return None

    def distinct(self, sentence: str, statement: str | None = None) -> bool:
        """A rendering and its complete source must give the same replacement."""
        value = self.read(sentence)
        return bool(value and value != self.value
                    and (statement is None or self.read(statement) == value))


def prior_assignment(sentence: str) -> tuple[str, str] | None:
    """The complete assignment a correction denies and the words it affirms."""
    pair = contrast_tail(sentence)
    if not pair:
        return None
    head, prior = pair
    head = head.removesuffix(".")
    subject, link, value = head.partition(_ASSIGNS)
    if (not value or not prior or folded(value) == folded(prior) or negated(head)
            or len(clauses(head, min_terms=0)) != 1):
        return None
    if subject.casefold().startswith(_SPOKEN_OWNER):
        subject = _FIELD_OWNER + subject[len(_SPOKEN_OWNER):]
    return subject + link + prior, head


def assigns_only(text: str, value: str) -> bool:
    """Whether a personal field assigns exactly this value with no prior value."""
    assignment = field_assignment(text)
    return bool(assignment and not assignment[2] and token_seq(assignment[1]) == token_seq(value))


def _field_prefixes(label: str) -> tuple[str, str]:
    return label + _ASSIGNS, label + "是"


def given_value(text: str, field: str, told: str) -> tuple[int, int] | None:
    """Where ``told`` gives the value ("it is 4471") that ``text`` already gives for the one
    field ``field`` names ("My locker code is 4471."); None when it says anything else.

    A list, a former value or any other word beside it is another assertion. So is a value
    told with words of its own ("I like coffee"): those say more than which value is meant.
    """
    wanted, spans = content_terms(field), token_spans(told, original=True)
    for link in _field_prefixes(""):
        label, found, value = folded(_without_stop(text)).partition(link)
        size = len(tokens := token_seq(value))
        if (not found or not size or not wanted or not wanted <= content_terms(label)
                or [token for token, _, _ in spans[-size:]] != tokens or negated(told)):
            continue
        start = spans[-size][1]
        lead = folded(told[:start]).rstrip()
        if content_terms(lead.removesuffix(link.rstrip())) <= content_terms(label):
            return start, spans[-1][2]
    return None


def assignment_link(label: str, gap: str) -> bool:
    """Whether the words just before a separate value end in the assignment itself."""
    return folded(label + gap).endswith(_field_prefixes("")) and (
        not gap.strip() or folded(gap) in _field_prefixes(""))


def leaves_assignment(suffix: str) -> bool:
    """Whether a source cut stops immediately before a field's assignment and value."""
    remaining = (" " if suffix[:1].isspace() else "") + " ".join(folded(suffix).split())
    return any(remaining.lstrip().startswith(link) if not link[:1].isspace()
               else remaining.startswith(link) for link in _field_prefixes(""))


def _ending(source: str) -> tuple[int, str, bool]:
    """Where a possible correction ends, its old value and whether it is a Han clause."""
    for match in _contrasts(source):
        if match.end() == len(source):
            return match.start(), match["value"].strip(), False
    at = max(source.rfind(","), source.rfind("，"))
    last = source[at + 1:].strip().rstrip(".。")
    return at, last, HAN_CONTRAST.fullmatch(last) is not None


def corrected_field(
    request: str, prior: str, correction: str, keywords: Sequence[str],
    source: str, revised: str,
) -> bool:
    """Bind the complete requested field across two versions and their source language.

    The two values may be translated. Require an identical predicate in the stored
    versions and the exact requested label in both quotes. The correction must
    retire the preceding value in both tracks, with no other clause.
    """
    changed = field_assignment(correction)
    if not request or not changed:
        return False
    label, new, old = changed
    if (not old or new == old or field_assignment(prior) != (label, old, "")
            or not {label, new, old}.issubset(keywords)):
        return False
    source = folded(source).rstrip(".。")
    boundary, retired, cited = _ending(revised)
    if boundary <= 0 or not cited and not contrast_tail(revised):
        return False
    current = folded(revised[:boundary].rstrip())
    for prefix in _field_prefixes(folded(request)):
        if not source.startswith(prefix) or not current.startswith(prefix):
            continue
        previous = source[len(prefix):]
        if cited:
            if not folded(retired).endswith(source[len(folded(request)):]):
                return False
        elif folded(retired) != previous:
            return False
        value = current[len(prefix):]
        return value != previous and all(
            v and "".join(token_seq(v)) == folded(v).replace(" ", "")
            for v in (value, previous, new, old))
    return False


def _without_time(value: str) -> Iterator[str]:
    """A new value without the words that only say when it holds: a phrase that names no other
    fact (`_TIME_PHRASES`), or a date with the word before it."""
    for phrase in _TIME_PHRASES:
        yield re.sub(rf"^{phrase}\s+|\s+{phrase}$", "", value, flags=re.IGNORECASE)
    words = value.split()
    for at in range(1, len(words) - 1):
        if words[at].casefold() in _REPLACEMENT_JOINS and all(
                word.casefold() in _CALENDAR or word.isdecimal() for word in words[at + 1:]):
            yield " ".join(words[:at])


@dataclass(frozen=True, slots=True)
class ValueList:
    """An enumeration in the request, independent of the classifier's role votes."""

    label: str
    values: frozenset[str]
    inclusive: bool = False

    def _names(self, value: str) -> bool:
        """Whether the request lists a value, or says that it stays."""
        value = value.casefold()
        return value in self.values or any(
            item.endswith(_kept_value(value)) for item in self.values)

    def _assignment(self, text: str) -> tuple[str, str, str] | None:
        """In a contrast, the time of the change is not part of the new value: a value the
        request names is told by "currently violet" and by "violet since May"."""
        assignment = field_assignment(text)
        if not assignment:
            return None
        field, current, prior = assignment
        if prior and not self._names(current):
            current = next((value for value in _without_time(current) if self._names(value)),
                           current)
        return field, current, prior

    def selects(self, text: str, quotes: Sequence[str]) -> str | None:
        """An explicit field with examples includes the other values of that field."""
        assignment = self._assignment(text)
        if assignment is None:
            return self.label if self.quoted(text, whole=True) else None
        field, current, prior = assignment
        for value in (current, prior):
            if not value or value.casefold() in self.values:
                continue
            if not self.inclusive or self._names(value):
                return None
        if not self.label:
            return field if prior else None
        if self.label.startswith(_SPOKEN_OWNER):
            return field if self.label == _SPOKEN_OWNER + field.casefold() else None
        if self.inclusive and any(
                token_contained(self.label + "是" + current, quote) for quote in quotes):
            return field
        if (current.casefold() not in self.values and prior.casefold() not in self.values
                and not self._said(quotes)):
            return None
        return field if any(self.quoted(q) for q in quotes) else None

    def covers(self, text: str, quotes: Sequence[str]) -> bool:
        """Only the values the assignment itself states can establish full coverage."""
        assignment = self._assignment(text)
        if assignment is None:
            return self.quoted(text, whole=True)
        return all(
            value.casefold() in self.values for value in assignment[1:] if value
        ) and self.selects(text, quotes) is not None

    def _said(self, quotes: Sequence[str]) -> bool:
        """Whether every quote gives the labeled field a listed value."""
        return bool(quotes) and all(self.quoted(quote) for quote in quotes)

    def quoted(self, text: str, *, whole: bool = False) -> bool:
        """A listed value qualified by the complete requested field.

        A mention can block verification. To select the memory itself,
        the field and its value must exhaust the stored assertion.
        """
        if not self.label:
            return False
        forms = (prefix + value for value in self.values
                 for prefix in _field_prefixes(self.label))
        if whole:
            return _without_stop(folded(text)) in forms
        return any(token_contained(form, text) for form in forms)

    def visible(self, text: str, fields: Collection[str]) -> bool:
        """A remaining assignment needs only one listed value to block verification."""
        if self.quoted(text):
            return True
        if assignment := self._assignment(text):
            field, current, prior = assignment
            if field in fields or self.label == _SPOKEN_OWNER + field.casefold():
                return any(value.casefold() in self.values for value in (current, prior))
        return any(token_contained(owner + field + _ASSIGNS + value, text)
                   for field in fields for owner in (_FIELD_OWNER, _SPOKEN_OWNER)
                   for value in self.values)


def _kept_value(value: str) -> tuple[str, ...]:
    """The other side of a correction is explicitly outside the request."""
    return "not " + value, "keep " + value, "不是" + value, "保留" + value


def possessive_reference(words: str) -> bool:
    """Whether an appended description refers back to a bearer, as in their details."""
    return bool(_TOGETHER.search(words) and _POSSESSED.search(words + " "))


def command_object(words: str) -> str:
    """A directly named object, before an explicit exception or keep clause."""
    body = command_body(_without_stop(words))
    if not body or body.endswith(("?", "？")):
        return ""
    before, rest = change_parts(body)
    if rest and not rest.strip().casefold().startswith(_kept_value("")):
        return ""
    return before.strip()


def selected_value(request: str, statements: Sequence[str]) -> str:
    """Keep an explicit exception out of the forget when a correction proves both sides."""
    requested, rest = change_parts(_request_object(request))
    if not rest:
        return request
    for text in statements:
        assignment = field_assignment(text)
        if assignment is None:
            continue
        _, current, prior = assignment
        if prior and prior.casefold() == requested.strip():
            value = current.casefold()
            if rest.strip() in _kept_value(value):
                return prior
    return request


def correction_pair(request: str, prior: str, correction: str, retained: str) -> bool:
    """The request drops one assignment and explicitly keeps its successor."""
    changed = field_assignment(correction)
    if changed is None:
        return False
    field, new, old = changed
    return bool(old and new and old.casefold() != new.casefold()
                and field_assignment(prior) == (field, old, "")
                and field_assignment(retained) == (field, new, "")
                and selected_value(request, [correction]) == old
                and request != old)


LIST_JOINS: Final = ("and", "和", "与")
"""The word before the last member of a list."""


def listed_values(request: str, *, require_personal_label: bool = True) -> ValueList | None:
    """Read a positive enumeration, leaving an exception or a replacement intact."""
    text = _request_object(request)
    before, join, last = max((text.rpartition(f" {word} " if word.isascii() else word)
                              for word in LIST_JOINS), key=lambda cut: bool(cut[1]))
    if not join or not before or not last:
        return None
    before = before.replace("，", ",").replace("、", ",").rstrip(" ,")
    label, start, items = before.partition("including " if join.isascii() else "包括")
    if not start:
        label, items = "", before
        if items.startswith(("my ", "我")) and "," in items:
            label, _, items = items.partition(",")
    label = label.rstrip(" ,")
    if require_personal_label and join.isascii() and "," not in items:
        items = items.strip().removeprefix("both ")
    values = frozenset(x.strip() for x in [*items.split(","), last])
    if "" in values or len(values) < 2 or (
            require_personal_label and label and not label.startswith(("my ", "我"))):
        return None
    # An exception or a following clause is not an example of the field.
    inclusive = bool(start and label and not change_parts(last)[1])
    return ValueList(label, values, inclusive)


def field_list_request(text: str) -> bool:
    """Only a direct request for a field can scope the names in its list."""
    listing = listed_values(text)
    return bool(listing and listing.label and not text.casefold().startswith(listing.label))


def numbered_change(statement: str, request: str) -> bool:
    """An existing numeric field and exactly one different number in the request."""
    assignment = field_assignment(statement)
    if assignment is None:
        return False
    field, current, prior = assignment
    values = [word for word in token_seq(request) if word.isdecimal()]
    old = [word for word in token_seq(current) if word.isdecimal()]
    return (not prior and len(values) == len(set(values)) == 2
            and token_contained(field, request) and len(old) == 1 and old[0] in values)


def new_numbered_assignment(statement: str, before: str, after: str) -> bool:
    """A numbered field whose entire new value occurs in the second quote alone."""
    label, sep, value = statement.removesuffix(".").partition(_ASSIGNS)
    return bool(sep and label.casefold().startswith(_NEW_ASSIGNMENT.casefold())
                and any(c.isdecimal() for c in value)
                and value in after and token_contained(value, after)
                and not token_contained(value, before))


def separate_assignments(current: str, retired: str, before: str, after: str) -> bool:
    """A new value and a distinct old one, each supported by its own clause.

    The old field may be abbreviated to its last words, or to "the old one".
    Require whole literals on opposite sides even when one ends in the other.
    """
    subject, sep, new = current.removesuffix(".").partition(_ASSIGNS)
    label = subject.removeprefix(_FIELD_OWNER).removeprefix(_NEW_FIELD)
    new = new.removeprefix("now ")
    if not sep or not subject.startswith(_FIELD_OWNER) or not label or not new:
        return False
    if not token_contained(new, before) or token_contained(new, after):
        return False
    value = retired.removesuffix(".")
    # A sibling can state the retirement as a standalone sentence.
    tail = ", " + value
    for match in _retirements(tail):
        if match.span() == (0, len(tail)):
            value = match["value"]
            break
    value = value.removeprefix("and ")
    field = value.removeprefix("The ").removeprefix("the ").removeprefix("user's ")
    old_field = field.removeprefix(_OLD_FIELD)
    if old_field == field:
        return False
    for index in range(len(label.split()) + 1):
        suffix = " ".join(label.split()[index:])
        old = old_field.removeprefix(suffix + " ") if suffix else old_field
        old = old.removeprefix("one ").removeprefix("is ")
        if old and token_contained(old, after) and not token_contained(old, before):
            return True
    return False


def number_replacement(statement: str, target: str, source: str) -> bool:
    """One field with two numbers, the retired number on the nominated head.

    Preserve both sides in Evidence so a later forget can account for the
    old number in the second clause. A contrast is not another event.
    """
    pair = contrast_tail(statement)
    if pair is None:
        return False
    head, contrast = pair
    subject, _, new = head.removesuffix(".").partition(_ASSIGNS)
    prior, _, old = target.removesuffix(".").partition(_ASSIGNS)
    if not (subject.startswith(_FIELD_OWNER) and prior.startswith(_FIELD_OWNER)
            and new.isdecimal() and old.isdecimal() and old != new):
        return False
    label = subject.removeprefix(_FIELD_OWNER).removeprefix(_NEW_FIELD)
    if (not label or prior.removeprefix(_FIELD_OWNER).removeprefix(_OLD_FIELD) != label
            or contrast.removeprefix(_OLD_FIELD) != old):
        return False
    before, after = change_parts(source)
    return (token_contained(new, before) and not token_contained(new, after)
            and token_contained(old, after) and not token_contained(old, before))


def retired_assignment(statement: str, source: str, *, revises: bool = False) -> str | None:
    """Keep just the grounded new assignment for the normal admission checks."""
    if not revises and not statement.startswith(_NEW_ASSIGNMENT):
        return None
    before, after = change_parts(source)
    if after:
        for match in _retirements(statement):
            current = statement[:match.start()].rstrip() + "."
            if match.end() == len(statement) and separate_assignments(
                    current, match["value"], before, after):
                return current
        head, separator, tail = statement.replace(";", ",").rpartition(",")
        if separator and _ASSIGNS in tail and separate_assignments(
                head, tail.strip(), before, after):
            return head.rstrip() + "."
    return None


def _void_values(statement: str, sources: Sequence[str]) -> list[str]:
    """The forgotten values a statement's last clause names as no longer valid
    (`_VOID_TAIL`): each number or code of it that is one of a ``sources`` text's
    (`code_forms`), and each name of it a source shows ("1745" of "The user's door code is
    2960, so 1745 is no longer valid." beside a forgotten "The user's door code is 1745.")."""
    return list(dict.fromkeys(
        found for match in _retirements(statement) for source in sources
        for found in (*code_forms(source, match["value"]),
                      *(run for run in _runs(match["value"]) if token_contained(run, source)))))


def _without_void(text: str, value: str) -> str:
    """``text`` without its last clause naming ``value`` as no longer valid (`_VOID_TAIL`), the
    clause's opening comma or "and" with it: "The user's door code is 2960." of "..., so 1745
    is no longer valid."."""
    for match in reversed(_retirements(text)):
        if value_pattern(value).search(match["value"]) or code_spans(value, match["value"]):
            text = text[:match.start("tail")] + text[match.end("tail"):]
    return text


def replaced_values(statement: str, sources: Sequence[str], *,
                    departures: bool = True) -> list[str]:
    """The forgotten values ``statement`` names as replaced, which a rewording drops with the
    phrase naming them: those its contrast tails name (`contrasted_values`), and each name or
    value a source shows (`forgotten_values`) that it names as no longer the case before what
    holds now ("Qiming Kindergarten" of "The user's son no longer attends Qiming Kindergarten
    and has transferred to Lanwan Kindergarten.") or, with ``departures``, as the place left
    for another ("Shanghai" of "The user moved from Shanghai to Hangzhou last month.")."""
    found = list(contrasted_values(statement, sources))
    for value in forgotten_values(statement, sources):
        escaped = _escaped(value)
        if _value_form(_ENDED_AND, escaped).search(statement) or (
                departures and _value_form(_FROM_TO, escaped).search(statement)):
            found.append(value)
    return list(dict.fromkeys(found))


def kind_word(text: str) -> bool:
    """Whether ``text`` is only the word a place's or an organisation's name ends with ("幼儿园"
    of "启明幼儿园" and of "蓝湾幼儿园", `_KINDS`): two names of one kind share it, and it
    names neither."""
    return any(text == suffix for suffix, _ in _KINDS)


def named_part(value: str) -> str:
    """A place's or an organisation's name without the word that ends it ("Qiming" of "Qiming
    Kindergarten", "启明" of "启明幼儿园", `_KINDS`): what names it. The value itself when no
    such word ends it, or when what is left names nothing ("The Shop", "A Cafe")."""
    text = value.strip()
    for suffix, _ in _KINDS:
        if text.endswith(suffix) and len(text) > len(suffix):
            rest = text[:-len(suffix)].strip()
            return text if len(rest) < 2 or rest.casefold() in _STARTS | _LIGHT else rest
    return text


def name_kinds(text: str) -> list[str]:
    """The words the names of places or organisations ``text`` shows end with ("Kindergarten"
    of "Lanwan Kindergarten", "幼儿园" of "蓝湾幼儿园", `_KINDS`)."""
    return list(dict.fromkeys(
        next(suffix for suffix, _ in _KINDS if run.endswith(suffix) and len(run) > len(suffix))
        for run in (run.strip() for run in _runs(text)) if kind_of(run) is not None))


_HAN_LIGHT: Final = re.compile(
    r"上个月|下个月|这个月|上周|下周|今天|昨天|明天|去年|今年|明年|现在|以前|之前|后来|然后"
    r"|我们|你们|他们|她们|它们|[我你他她它的了在是和与从到把被就也都很这那]")
"""Han words that name no place or thing: no run of a quote's that a value aligns with."""


def lone_characters(text: str) -> frozenset[str]:
    """The Han characters of ``text`` that are a word alone, its light characters aside: "猫" and
    "狗" of "我的猫和狗", none of "苹果"."""
    runs = re.findall(r"[\u3400-\u9fff\uf900-\ufaff]+", _HAN_LIGHT.sub(" ", text))
    return frozenset(run for run in runs if len(run) == 1)


def aligned_values(statement: str, quotes: Sequence[str], sources: Sequence[str]) -> list[str]:
    """The Latin values of an English statement that its Han quote tells as the Han words the
    ``sources`` share ("Shanghai" of "The user moved from Shanghai to Hangzhou last month."
    quoting "我上个月从上海搬到了杭州", for "我在上海住过"): the statement's capitalized runs and
    the quote's Han runs taken in order, when there are as many of each; none otherwise."""
    latin = [run for run in _runs(statement) if run.isascii()]
    found: list[str] = []
    for quote in quotes:
        han = [run for run in (_HAN_LIGHT.sub(" ", part) for part in _HAN_RUN.findall(quote))
               for run in run.split() if len(run) >= 2]
        if not latin or len(han) != len(latin):
            continue
        shared = set(han_forms(quote, list(sources)))
        found += [value for value, run in zip(latin, han, strict=True)
                  if any(form in run or run in form for form in shared)]
    return list(dict.fromkeys(found))


def left_out(statement: str, reworded: str) -> list[str]:
    """The names and values of ``statement`` its rewording no longer shows: each run of
    capitalized Latin words and of two or more Han characters that ``reworded`` does not
    show ("Shanghai" of "The user moved from Shanghai to Hangzhou last month." against "The
    user moved to Hangzhou last month.", "Li Wei" of a parenthesis left out)."""
    return list(dict.fromkeys(run for run in _runs(statement) if not shows(reworded, run)))


def han_forms(text: str, forgotten: Sequence[str]) -> list[str]:
    """The runs of two or more Han characters a quote shares with what is forgotten: the
    longest common runs of ``text`` and each forgotten text ("上海" of "我上个月从上海搬到了杭州"
    and "我在上海住"), by which a Latin value of a statement ("Shanghai") is located in its
    Han quote. Light characters alone are no run."""
    found: set[str] = set()
    for other in forgotten:
        for start in range(len(text)):
            end = start + 2
            while end <= len(text) and _HAN_RUN.fullmatch(text[start:end]) and (
                    text[start:end] in other):
                end += 1
            run = text[start:end - 1]
            if len(run) >= 2 and _HAN_RUN.fullmatch(run) and not any(
                    run in longer and run != longer for longer in found):
                found = {kept for kept in found if kept not in run} | {run}
    return sorted(found, key=text.find)


def keeps_predicate(statement: str, reworded: str, tie: str | None = None,
                    removed: Collection[str] | None = None) -> bool:
    """Whether a rewording keeps what a statement says but the ``removed`` names and values
    (all it leaves out, `left_out`, when not given): every other word of it stays, but the
    words a value's phrase takes with it ("from", "at", "left ... and"); it adds no word but
    the tie standing for a name ("the user's wife"), which it shows whole. "The user's son
    walks the user's dog every morning." keeps "The user's son walks Biscuit every
    morning."; "The user's son walks every morning." does not, nor does "The user went
    hiking on Sunday." keep "The user went hiking with Tom and Lucas on Sunday." when only
    Tom is removed."""
    gone = left_out(statement, reworded) if removed is None else removed
    if reworded in (existence_of(statement), existence_of(statement, gone),
                    thing_named(statement),
                    owner_has(statement, statement.partition(" is ")[0])):
        return True
    removed = {token for run in gone for token in token_seq(run)}
    # One member left of two agrees with one ("is the user's friend" of "are the user's
    # friends"): the words are read with no number.
    old, new = _number_free(token_seq(statement)), _number_free(token_seq(reworded))
    tied: set[str] = set() if tie is None else _number_free(token_seq(tie))
    # A removed value may stand as its kind ("a primary school" of "晨光小学").
    tied |= {token for run in gone if (kind := kind_of(run)) is not None
             for token in token_seq(kind)}
    if tie is not None and not token_contained(tie, reworded):
        return False
    # Both contrast forms leave as a unit, as does a last clause declaring a value void.
    contrast = {token for run in gone for form in (_CONTRAST, _ENDED_AND)
                for match in _value_form(form, _escaped(run)).finditer(statement)
                for token in token_seq(match.group())}
    contrast |= {token for match in _retirements(statement)
                 if any(value_pattern(run).search(match["value"]) or code_spans(
                     run, match["value"]) for run in gone)
                 for token in token_seq(match["tail"])}
    # The one left out of a counted plural stands as "another" ("two colleagues, 小王 and
    # another").
    counted = {"another"} if any(_COUNTED.search(reworded[:match.start()]) for match in
                                 re.finditer(r"\s+and another\b", reworded)) else set[str]()
    return (old - removed - _REMOVABLE - contrast - {"s"} <= new
            and new - old <= tied | counted | {"the", "user", "s"})


def shows(text: str, value: str) -> bool:
    """Whether ``text`` shows ``value``: its tokens in order, a Latin word whole and in any
    case, a Han text by its characters (``token_contained``)."""
    return token_contained(value, text)


def value_pattern(value: str) -> re.Pattern[str]:
    """Where a text shows ``value``: a Han value anywhere, a Latin one as whole words in any
    case, even right beside Han characters ("叫Biscuit，")."""
    escaped = r"\s+".join(re.escape(part) for part in value.split())
    whole = not all(own_token(token) for token in token_seq(value))
    if whole:
        escaped = rf"(?<![0-9A-Za-z_-]){escaped}(?![0-9A-Za-z_-])"
    return text_pattern(escaped, re.IGNORECASE if whole else 0)


def _joined(words: Sequence[str]) -> bool:
    """Whether a description joins more than one bearer or relationship."""
    return bool({"and", "or"}.intersection(words))


def _bearer(words: str, description: str) -> bool:
    """Whether a possessive description ("paternal grandmother", "dog") describes the bearer
    of the tie ``description``: the same head noun, and nothing but its modifiers before it."""
    found, tie = words.casefold().split(), description.casefold().split()
    return bool(found) and found[-1] == tie[-1] and len(found) <= len(tie) + 2 and not (
        _joined(found) or set(found) & {"with", "to", "of", "is", "was", "has", "had"})


_KIN: Final = frozenset({
    "mother", "mom", "mum", "father", "dad", "parent", "wife", "husband", "spouse", "partner",
    "fiance", "fiancee", "girlfriend", "boyfriend", "son", "daughter", "child", "kid",
    "sister", "brother", "sibling", "grandmother", "grandma", "grandfather", "grandpa",
    "grandparent", "grandson", "granddaughter", "aunt", "uncle", "cousin", "niece", "nephew",
    "friend", "roommate", "neighbor", "neighbour", "boss", "colleague", "coworker",
    "classmate", "dog", "puppy", "cat", "kitten", "bird", "parrot", "hamster", "rabbit",
    "horse", "turtle", "pet",
})
"""The ties to someone of the user's, and the kinds of animal, a rewording reads: its own
list, so a role word another rule reads as a tie ("doctor", "teacher") is none here."""


def _kin_word(word: str) -> bool:
    """Whether a word names a tie to someone or a kind of animal ("friend", "sons", "dog",
    `_KIN`; "children", and a Han kin word, too)."""
    word = word.casefold().removesuffix("'s").removesuffix("’s")
    return (word in _KIN or word == "children" or word in _HAN_KIN
            or (word.endswith("s") and word[:-1] in _KIN))


def kin_word(word: str, *, singular: bool = False) -> bool:
    """Whether a word names a tie to someone or a kind of animal ("儿子", "friend"): never a
    name (`_kin_word`). The singular form requires one base noun."""
    if singular:
        return word.casefold() in _KIN or word in _HAN_KIN
    return _kin_word(word)


_HAD: Final = frozenset({
    "teacher", "coach", "tutor", "trainer", "doctor", "dentist", "therapist", "mentor",
    "manager", "landlord", "plant",
})
"""Who or what else the user, or one of the user's, has by a name besides a kin or a pet: a
"piano teacher", a "plant"."""


_HAS_NAMED: Final = _TIES[3]
"""The naming that stands after the one it names: "The user has a cat named Bob."."""
_EXISTENCE: Final = (_TIES[0], _HAS_NAMED, _TIES[4])
"""The ties that also say the user has the one they name: "The user's cat is named Bob.",
"The user has a cat named Bob.", "Bob is the user's cat."."""


def tie_named(statement: str, names: Collection[str] | None = None) -> str | None:
    """What a statement that only names a thing of the user's calls it, as it reads after "the
    user's": "sister's dog" of "The user's sister's dog is named Biscuit."."""
    text = statement.strip().replace("’", "'")
    # The store reads nested owner links separately. Its lookup drops
    # parenthetical glosses, which a surviving assertion must preserve.
    if names is not None and (given := tied_name(text)) is not None:
        description, name = given
        _, stated, after = text.partition(description)
        if (stated and description not in _NOT_TIES and not _PARENTHESIS.match(after)
                and any(token_seq(n) == token_seq(name) for n in names)):
            return description
    match = next((match for pattern in _TIES[:5]
                  if (match := pattern.fullmatch(text)) is not None), None)
    if match is None or match["description"] in _NOT_TIES:
        return None
    if names is not None and not any(
            token_seq(name) == token_seq(match["name"]) for name in names):
        return None
    return match["description"]


def _owner_and_thing(description: str) -> tuple[str, str]:
    """Separate the full owner chain before the relation, keeping its qualifier intact."""
    qualifier = re.search(_SIDE, description)
    end = qualifier.start() if qualifier else len(description)
    owner, _, thing = description[:end].rpartition("'s ")
    return owner, thing + description[end:]


def thing_named(statement: str, names: Collection[str] | None = None) -> str | None:
    """What a statement that only names a thing of the user's says besides the name: "The user
    has a band." of "The user's band is named 铁皮青蛙.".

    For a memory whose stored naming fact gives the name, so the words before it are what
    bears it, whatever kind of thing that is. None when the statement says more, or is about
    no thing of the user's ("A person is named 婷婷.", "The user's nickname is Bobo.").
    """
    tie = tie_named(statement, names)
    if tie is None:
        return None
    owner, thing = _owner_and_thing(tie)
    had = f"The user's {owner}" if owner else "The user"
    return f"{had} has {_article(thing)} {thing}."


def owned_by(statement: str, name: str) -> tuple[str, str] | None:
    """Whose a statement says the bearer of a stored ``name`` is, and what that is: ("the user",
    "older male cousin (表哥)") of "志强 is the user's older male cousin (表哥).", ("Ben", "wife")
    of "Sarah is Ben's wife.".

    The stored name tells where the words begin, so no word has to be known as a tie. None when
    the statement says more ("Ben's wife and a teacher"), or of no owner ("a teacher").
    """
    told = statement.strip().replace("’", "'")
    if not told.startswith(f"{name} is ") or not told.endswith("."):
        return None
    whose, thing = _owner_and_thing(told[len(name) + len(" is "):-1])
    user = _FIELD_OWNER.partition("'s ")[0].lower()
    if not thing or not whose or whose[0].islower() and not whose.startswith(user):
        return None
    if "," in whose + thing or _joined(whose.split() + thing.split()):
        return None
    return whose, thing


def owner_has(statement: str, name: str) -> str | None:
    """What a statement that only says whose the bearer of ``name`` is says besides the name
    (`owned_by`): "Ben has a wife." of "Sarah is Ben's wife."."""
    owned = owned_by(statement, name)
    if owned is None:
        return None
    whose, thing = owned
    return f"{whose[0].upper()}{whose[1:]} has {_article(thing)} {thing}."


def existence_of(statement: str, names: Collection[str] = ()) -> str | None:
    """What a statement tying a name to a person, animal or plant of the user's says besides
    the name ("The user has a cat." of "The user's cat is named Bob.", "The user's daughter
    has a piano teacher." of "陈雅琴 is the user's daughter's piano teacher."): the existence a
    forget of the name keeps when no other memory says it, "The user has a wife." of "The
    user's wife is Sofia." too (`told_tie`); None for any other statement, or a tie naming no
    one the user has (`_KIN`, `_HAD`).

    The stored ``names`` tell where the name ends: "The user has a cat named Bob from Leeds."
    also says where the cat is from. Another name goes with it, including where it is used.
    A separate pet after a known alias stays. A repeated name in the remainder may belong
    to either bearer, so the statement has no safe wording here.
    """
    matches = (pattern.fullmatch(statement.strip()) for pattern in _EXISTENCE)
    match = next((match for match in matches if match is not None), None)
    told = told_tie(statement) if match is None else None
    if match is None and told is None:
        return None
    description = re.sub(r"[’]", "'", match["description"] if match is not None
                         else told[0] if told is not None else "")
    head = description.split()[-1]
    if not (_kin_word(head) or head in _HAD) or description in _NOT_TIES:
        return None
    more = "" if match is None else _after_name(match["name"], names)
    if more and (match is None or match.re is not _HAS_NAMED
                 or token_seq(more)[0] not in _LIGHT or _NAMED_AGAIN.match(more)
                 or any(shows(more, name) for name in names)):
        return None
    owner, _, had = description.rpartition("'s ")
    article = _article(had)
    if owner:
        return f"The user's {owner} has {article} {had}{more}."
    return f"The user has {article} {had}{more}."


def _after_name(told: str, names: Collection[str]) -> str:
    """What follows one of the stored ``names`` where a statement gives it: " from Leeds" of
    "Bob from Leeds". Nothing where the name goes on ("Rose" of "Bob Rose", "of the Sea" of
    "Star of the Sea") or another one follows ("or Bobby", "and nicknamed Bobby")."""
    ends = [match.end() for name in names if (match := value_pattern(name).match(told))]
    more = told[max(ends):] if ends else ""
    if not more.lstrip()[:1].islower() or more.split()[0] in ("of", "or"):
        return ""
    again = _NAMED_AGAIN.match(more)
    if not again:
        return more
    alias = more[again.end():]
    end = max((match.end() for name in names if (match := value_pattern(name).match(alias))),
              default=0)
    if again["verb"] == "called" and alias[:1].islower():
        # "and called her in May" may be an activity, not a naming.
        if end != len(alias) or not more[:again.start("verb")].endswith(" is "):
            return more
    if end and (other := re.match(r" and an? ([a-z-]+)\b", alias[end:])):
        if _kin_word(other[1]) or "animal" in category_terms([other[1]]):
            return alias[end:]
    return ""


def _parenthesis_of(statement: str, value: str, form: str) -> bool:
    """Whether ``form`` is the parenthesis right after ``value`` in ``statement``."""
    return any(statement[match.end():].lstrip().startswith(("(" + form, "（" + form))
               for match in value_pattern(value).finditer(statement))


def _join_apposition(before: str, gap: str, after: str) -> str | None:
    """Take the name and its matching punctuation, leaving the role in place."""
    if "," in gap:
        if not after.startswith(","):
            return None
        after = after[1:]
    return before[:-len(gap)] + after


def _without_name(text: str, name: str, description: str) -> tuple[str, set[str]] | None:
    """``text`` with every occurrence of a forgotten name taken out, with a parenthesis of
    another form of it right after it ("李伟 (Li Wei)"): dropped after a possessive
    description of its bearer ("The user's dog Biscuit is a corgi." gives "The user's dog is
    a corgi."), else replaced by the bearer's tie wherever the name stands ("林晓雨 is an
    architect." gives "The user's wife is an architect.", "walks Biscuit every morning"
    "walks the user's dog every morning"); None after a naming verb or a possessive
    description of someone else. Also the descriptions that now stand for the bearer ("the
    user's dog", "the user's wife"), lowercased. A name one of two that the tie names
    together in the plural leaves with its "and", what agreed with the two agreeing with the
    one left (`_one_of_two`): "Alice is the user's friend." of "Alice and Ben are the user's
    friends.", where the tie would say "the user's friend" twice."""
    escaped = _escaped(name)
    if text_pattern(rf"\b{re.escape(description)}s\b", re.IGNORECASE).search(text):
        found: str | None = None
        tied = _without_member(text, name)
        if tied is None:
            return None
        if tied != text:
            found = tied
        elif _value_form(_FIRST_OF_TWO, escaped).search(text):
            found = _value_form(_FIRST_OF_TWO, escaped).sub(r"\1", text)
        elif _value_form(_LAST_OF_TWO, escaped).search(text):
            found = _one_of_two(text, escaped)
            if found is None:
                return None
        if found is not None:
            # The tie it still names the one left by is what it keeps of the two.
            phrase = f"the user's {description}"
            return found, {phrase} if token_contained(phrase, found) else set()
    if _NEGATION.search(text) and any(text[:match.start()].strip()
                                      for match in value_pattern(name).finditer(text)):
        return None  # "not friends with Sofia anymore": no tie stands where it is denied
    ties: set[str] = set()
    for match in reversed(list(value_pattern(name).finditer(text))):
        if match.group() != name:
            # The name stands only as it is written: "biscuit" of "means biscuit" is a word,
            # never the dog Biscuit, so it stays, and the statement shows the name still.
            continue
        before, after = text[:match.start()], text[match.end():]
        if (postmodifier := re.search(r"\b(?P<noun>[a-z]+)\s+(?:named|called)\s+$", before,
                                      re.IGNORECASE)) is not None and _bearer(
                postmodifier["noun"], description):
            # "adopted a rabbit named Clover": the bearer's own noun stays, its name leaves.
            text = before[:postmodifier.end("noun")] + after
            continue
        if _NAMING_VERB.search(before):
            return None
        if (parenthesis := _PARENTHESIS.match(after)) is not None:
            after = after[parenthesis.end():]
        possessed = _POSSESSED.search(before)
        if possessed is not None and not _bearer(possessed["words"], description):
            if _kin_word(possessed["words"].split()[-1]):
                return None  # someone else's description: "her friend Sofia" for a wife
            possessed = None  # the name is an object: "the user's son walks Biscuit"
        if possessed is not None:
            gap = possessed["gap"]
            rest = _join_apposition(before, gap, after)
            if rest is None:
                return None
            ties.add(possessed.group()[:-len(gap)].strip().lower())
            text = rest
            continue
        phrase = f"the user's {description}"
        owner = description.rpartition("'s ")[0]
        if owner and (kind := kind_of(name)) is not None and re.match(
                rf"\s*the user['’]s {re.escape(owner)}\b", before, re.IGNORECASE):
            # Its owner is the subject already: "The user's daughter attends a primary
            # school.", not "... attends the user's daughter's school.".
            text = before + kind + after
            continue
        ties.add(phrase)
        if not before.strip():
            phrase = phrase[:1].upper() + phrase[1:]
        # An appositive that already says who the bearer is takes the name's place alone:
        # "Anna, the user's sister, lives in Berlin." gives "The user's sister lives in
        # Berlin.", never "The user's sister, the user's sister, lives ...".
        apposed = re.match(r",\s*the user['’]s\s+(?P<words>(?:[a-z-]+\s+){0,2}?[a-z-]+)"
                           r"\s*(?P<end>,\s*|(?=[.;!?]|$))", after, re.IGNORECASE)
        if apposed is not None and _bearer(apposed["words"], description):
            own = f"{phrase[:len(phrase) - len(description)]}{apposed['words']}"
            ties.discard(f"the user's {description}")
            ties.add(own.lower())
            text = before + own + (" " if apposed["end"].strip() else "") + after[
                apposed.end():]
            continue
        text = before + phrase + after
    return text, ties


def _article(words: str) -> str:
    """The indefinite article before ``words``: "an uncle", "a university"."""
    if words.startswith(("uni", "use", "eu", "one")):
        return "a"
    return "an" if words[:1] in "aeiou" else "a"


def kind_of(value: str) -> str | None:
    """The kind a named place or organisation is of, by the word its name ends with ("a
    primary school" of "晨光小学", "a university" of "Fudan University", `_KINDS`); None when
    its name tells none."""
    text = value.strip()
    for suffix, kind in _KINDS:
        if text.endswith(suffix) and len(text) > len(suffix):
            return f"{_article(kind)} {kind}"
    return None


def _escaped(value: str) -> str:
    """A pattern of ``value`` inside a phrase rule, with a parenthesis of another form of it."""
    return value_pattern(value).pattern.removeprefix(r"(?<![0-9A-Za-z_-])").removesuffix(
        r"(?![0-9A-Za-z_-])") + r"(?:\s*[(（][^)）]{1,64}[)）])?"


@dataclass(frozen=True, slots=True)
class _Member:
    """One member of a list of people in a statement: where it stands, the tie right before its
    name ("the user's colleagues "), whether that tie speaks of several, and its name."""

    start: int
    end: int
    tie: str
    plural: bool
    name: str


def _member_at(words: Sequence[tuple[str, int]], at: int) -> tuple[_Member, int, bool] | None:
    """The member of a list starting at the word ``at``: the user, or a name with the tie right
    before it; with it the next word's place and whether a comma ends it. None for any other."""
    def word(index: int) -> str:
        return words[index][0] if index < len(words) else ""

    start, lowered = words[at][1], word(at).lower()
    owned = word(at + 1).lower().rstrip(",.;")
    if lowered == "the" and owned == "user":
        said, begun = word(at + 1), words[at + 1][1]
        end = begun + len(said.rstrip(",.;"))
        return _Member(start, end, "", False, "the user"), at + 2, said.endswith(",")
    first = at + 2 if lowered == "the" and owned.replace("’", "'") == "user's" else at
    place = first
    while place < len(words) and place < first + 3 and word(place).isascii() and (
            word(place).replace("-", "").isalpha() and word(place).islower()):
        place += 1
    noun = word(place - 1) if place > first else ""
    plural = noun.endswith("s") and _kin_word(noun[:-1])
    if noun and not _kin_word(noun) or (place - first > 1 if first == at else not noun):
        return None
    named, opened = place, False
    while named < len(words) and (opened or word(named)[0] in "(（" and named > place
                                  or word(named)[0].isupper() or _HAN_RUN.match(word(named))
                                  and not opened):
        said = word(named)
        opened = (opened or said[0] in "(（") and said.rstrip(",.;")[-1:] not in ")）"
        named += 1
        if not opened and said[-1] in ",.;":
            break
    if named == place or word(named - 1).replace("’", "'").rstrip(",.;").endswith("'s"):
        return None
    begun, last = words[place][1], word(named - 1)
    end = words[named - 1][1] + len(last.rstrip(",.;"))
    said = " ".join(word(index) for index in range(place, named)).rstrip(",.;")
    tie = " ".join(word(index) for index in range(at, place))
    return _Member(start if tie else begun, end, tie, plural, said), named, last.endswith(",")


def _member_lists(text: str) -> list[list[_Member]]:
    """The lists of two or more members ``text`` names ("the user's colleagues 小王 and 小李",
    "The user, the user's colleague 小李 and the user's colleague 小王"), in its order."""
    words: list[tuple[str, int]] = []
    for word in text.split():
        words.append((word, text.index(word, words[-1][1] + len(words[-1][0]) if words else 0)))
    lists: list[list[_Member]] = []
    at = 0
    while at < len(words):
        members: list[_Member] = []
        place = at
        while place < len(words) and (found := _member_at(words, place)) is not None:
            member, place, comma = found
            members.append(member)
            joined = place < len(words) and words[place][0] == "and"
            if not (comma or joined):
                break
            place += joined
        if len(members) > 1:
            lists.append(members)
        at = max(place, at + 1) if len(members) > 1 else at + 1
    return lists


def _listing(text: str, value: str) -> tuple[list[_Member], int] | None:
    """The one list of ``text`` naming ``value`` as a member, and its place in it."""
    found = [(members, index) for members in _member_lists(text)
             for index, member in enumerate(members)
             if value_pattern(value).match(member.name) is not None and (
                 member.name.casefold() == value.casefold()
                 or _PARENTHESIS.fullmatch(member.name[len(value):]) is not None)]
    return found[0] if len(found) == 1 else None


def _without_member(text: str, value: str) -> str | None:
    """``text`` without the member ``value`` of a list of people, the others going on with what
    it says of them: a tie several shared stays before the ones left, agreeing with one ("the
    user's colleague 小李"), and so does a verb. ``text`` itself when no list names it, or one
    told as a count or a complement ("two colleagues, 小王 and 小李", `_one_of_two`); None when
    what is left cannot agree: a word still speaking of several (``_TOGETHER``) with no one
    beside the one left, or a verb or noun of no known form."""
    listing = _listing(text, value)
    if listing is None:
        return text
    members, gone = listing
    before, after = text[:members[0].start], text[members[-1].end:]
    told = before.replace("’", "'").split()
    if before.rstrip().endswith(",") or told[-1:] in (["are"], ["were"]):
        return text
    if told[-2:-1] and told[-2].endswith("'s") and told[-1].endswith("s"):
        return None  # "The user's teammates Tom and Lucas": no tie the rules make agree
    # The member each one's tie is told with: itself, or the last before it that has one.
    owners: list[int] = []
    for index, member in enumerate(members):
        owned = index > 0 and not member.tie and member.name != "the user"
        owners.append(owners[-1] if owned else index)
    staying = [index for index in range(len(members)) if index != gone]
    left: list[str] = []
    for index in staying:
        member, owner = members[index], members[owners[index]]
        beside = [other for other in staying if owners[other] == owners[index]]
        tie = member.tie
        if owner.plural:
            tie = "" if index != beside[0] else (
                owner.tie if len(beside) > 1 else owner.tie.removesuffix("s"))
        left.append(f"{tie} {member.name}".strip() if tie or member.tie
                    else text[member.start:member.end])
    # The user, when they are the statement's subject outside the list, is one more.
    subject = before.lower().removeprefix("the user")
    others = len(left) + (subject != before.lower() and subject[:1] not in ("'", "’"))
    spoken = {match.group().lower() for match in _TOGETHER.finditer(text)}
    if spoken and (spoken != {"together"} or others < 2):
        return None
    if len(left) == 1 and not before.strip():
        agreed = _agreeing_with_one(after)
        if agreed is None:
            return None
        after = agreed
    return before + (", ".join(left[:-1]) + " and " if len(left) > 1 else "") + left[-1] + after


def _agreeing_with_one(after: str) -> str | None:
    """What a statement says of two (``after`` them) said of one: "is the user's friend" of
    "are the user's friends"; None for a verb or a noun the rules cannot make agree."""
    verb = re.match(r"(\s+)(are|were|have)\b", after, re.IGNORECASE)
    first = re.match(r"\s+([a-z]+)", after, re.IGNORECASE)
    if verb is None:
        # "The user and Sofia go swimming": a verb that agrees with two.
        return after if first is not None and (first.group(1).lower() in _AGREE_ANY
                                               or first.group(1).lower().endswith("ed")) else None
    after = verb.group(1) + _SINGULAR[verb.group(2).lower()] + after[verb.end():]
    complement = re.match(r"(\s+\w+\s+(?:the user['’]s\s+)?)([a-z]+)s\b", after)
    if complement is None:
        return after
    if not _kin_word(complement.group(2)):
        return None
    after = complement.group(1) + complement.group(2) + after[complement.end():]
    # Each plural tie it goes on with agrees too: "colleague and best friend".
    clause = re.match(r"[^.,;]*", after)
    words = "" if clause is None else clause.group()
    for match in reversed([match for match in re.finditer(r"\b([a-z]+)s\b", words)
                           if _kin_word(match.group(1))]):
        words = words[:match.start()] + match.group(1) + words[match.end():]
    return after if clause is None else words + after[clause.end():]


@dataclass(frozen=True, slots=True)
class CoordinatedRemainder:
    """The members a shared statement still names without one of them, and the tie it told
    the one left out by."""

    statement: str
    retained_names: tuple[str, ...]
    role: str


def coordinated_remainder(statement: str, removed_name: str) -> CoordinatedRemainder | None:
    """Remove one named member of a list, when the list names someone else besides the user."""
    if len(list(value_pattern(removed_name).finditer(statement))) != 1:
        return None
    listing = _listing(statement, removed_name)
    if listing is None:
        return None
    members, gone = listing
    retained = tuple(member.name for index, member in enumerate(members)
                     if index != gone and member.name != "the user")
    rendered = reworded_statement(statement, names={}, values=(removed_name,))
    if not retained or rendered is None or rendered[1] is not None:
        return None
    tie = next((member.tie for member in reversed(members[:gone + 1]) if member.tie), "")
    return CoordinatedRemainder(rendered[0], retained, tie.rpartition(" ")[2])


def joint_subject(statement: str) -> str | None:
    """Return the named person sharing the opening subject with the user, including their tie."""
    lists = _member_lists(statement)
    if len(lists) != 1 or len(lists[0]) != 2:
        return None
    first, second = lists[0]
    if first.start or not statement[second.end:].strip():
        return None
    for owner, other in ((first, second), (second, first)):
        if owner.name == "the user" and other.tie:
            return statement[other.start:other.end]
    return None


def listed_names(statement: str) -> list[list[str]]:
    """The names of each list of people ``statement`` tells of, the user left out (小王 and 小李
    of "The user climbed 黄山 with the user's colleagues 小王 and 小李.")."""
    return [[member.name for member in members if member.name != "the user"]
            for members in _member_lists(statement)]


def member_removed(statement: str, reworded: str) -> str | None:
    """The one person ``reworded`` leaves out of a list of ``statement`` when it is exactly that
    (`coordinated_remainder`, computed again from the statement): no word added, no other fact
    touched, no model asked. None for any other rewording."""
    return next((name for name in left_out(statement, reworded)
                 if (found := coordinated_remainder(statement, name)) is not None
                 and found.statement == reworded), None)


def _one_of_two(text: str, escaped: str) -> str | None:
    """``text`` without the forgotten value last of two (``_LAST_OF_TWO``, ``escaped``) that
    no list of people names (`_without_member`): one of a counted plural, of a plural tie's
    complement ("The user's colleague is 小王."), or of two things ("the dog and Max"). None
    when the rules cannot make what is left agree."""
    match = _value_form(_LAST_OF_TWO, escaped).search(text)
    if match is None:
        return text
    before, after = text[:match.start()], text[match.end():]
    counted = _COUNTED.search(before)
    if counted is not None:
        # A counted plural keeps its count, the one left out standing as "another" ("two
        # colleagues, 小王 and another" of "two colleagues, 小王 and 小李").
        return before + " and another" + after if _kin_word(counted["noun"]) else None
    plural = _PLURAL_SUBJECT.match(before)
    if plural is None:
        return before + after
    # The plural tie is the subject and the two its complement: "The user's colleague is
    # 小王." of "The user's colleagues are 小王 and 小李.".
    if not _kin_word(plural["noun"]) or _TOGETHER.search(text):
        return None
    return (plural["owner"] + plural["noun"] + plural["gap"]
            + _SINGULAR[plural["verb"].lower()] + before[plural.end("verb"):] + after)


def _number_free(tokens: Collection[str]) -> set[str]:
    """``tokens`` read with no number: "are" as "is", "friends" as "friend"."""
    return {_SINGULAR.get(token, token[:-1] if token.endswith("s") and _kin_word(token[:-1])
                          else token) for token in tokens}


_NO_VERB: Final = "|".join(sorted({
    "his", "hers", "its", "this", "theirs", "ours", "yours", "us", "others", "these", "those",
    "children", *(f"{word}s" for word in _KIN)}, key=len, reverse=True))
"""Words ending in "s" that are no verb: a determiner, a pronoun, a plural tie ("parents")."""
_ENDED_AND: Final = (r"\bno\s+longer\s+(?:[\w'’-]+\s+){{0,3}}?(?:the\s+)?{value}"
                     r"(?:\s+any\s?more|\s+any\s+longer)?,?\s+and\s+(?=(?-i:(?:now|also|"
                     rf"instead|currently)\s+)?(?!(?-i:{_NO_VERB})\b)"
                     r"(?-i:has|have|had|is|are|was|were|[a-z]+(?:ed|s))\b)")
"""A clause naming a value as no longer the case before the one saying what holds now, with
its "and" ("no longer attends Qiming Kindergarten and " of "The user's son no longer attends
Qiming Kindergarten and has transferred to Lanwan Kindergarten."): it leaves whole. The "and"
must open a clause, its verb right after it ("and has transferred", "and now lives"), never
join two names or a name and what follows ("with Marco and his parents")."""
_SUBJECT_GAP: Final = re.compile(
    rf"The user(?:['’]s [a-z-]+)?\s+(?:{_NO_VERB}|her|their|our|your|my|that|them|him|it|the|"
    r"a|an)\b")
"""A subject followed by no verb but a determiner, a pronoun or a plural tie ("The user his
parents."): what a rewording that cut the wrong words leaves."""
_CONTRAST: Final = (rf"(?:{_CONTRAST_LEAD}|,?\s+not\s+)"
                    r"(?:(?:the|a|an)\s+)?{value}(?:\s+(?:any\s?more|any\s+longer))?"
                    r"(?=[\s.,;]|$)")
"""A contrast tail naming the forgotten value as what is not, or no longer, the case ("lives in
Hangzhou, not Shanghai", "is a blue 卡罗拉, not a 思域", "is 8836 now, no longer 4471", "is
浙A9M105, not 3K728 anymore", "is BA1170 now and not BA2490"): it leaves whole, and the
statement says what it says besides."""


def _value_form(form: str, escaped: str) -> re.Pattern[str]:
    """Use the same case-insensitive value pattern for a cut and its predicate check."""
    return text_pattern(form.format(value=escaped), re.IGNORECASE)


def _as_kind(text: str, value: str, kind: str) -> str:
    """Replace the name and its optional gloss with its kind."""
    found = value_pattern(value).pattern + r"(?:\s*[(（][^)）]{1,64}[)）])?"
    # An appositive kind goes with it: "the company 青柠科技" is "a company".
    head = re.escape(kind.split()[-1])
    pattern = text_pattern(rf"(?:\b(?:the|a|an)\s+)?(?:{head}\s+)?" + found, re.IGNORECASE)
    return pattern.sub(kind, text)


def _without_value(text: str, value: str, *, keep_kind: bool = False,
                   apposed: bool = False) -> str | None:
    """``text`` without the phrase carrying a forgotten value, with a parenthesis of another
    form of it: a departure before an arrival ("moved to Hangzhou"), a former employer before a new
    one ("joined Fabrikam"), one of two ("with Tom and Lucas" gives "with Lucas"), or a place phrase
    after what it does not complete ("plays badminton at 星河体育馆"). A value the verb needs
    stands as its kind when its name tells one ("attends a primary school" of "attends
    晨光小学", `kind_of`). None for a negated statement, when the value stands anywhere else
    or its phrase completes a bare verb ("lives in Shanghai", "friends with Sofia"). A contrast
    tail naming it leaves whole ("lives in Hangzhou, not Shanghai"). With ``keep_kind`` (the
    request asks the name of its kind) it stands as its kind in its phrase too: "attends
    second grade at a primary school"."""
    escaped = _escaped(value)
    text = _value_form(_CONTRAST, escaped).sub("", text)
    # So does a last clause naming it as no longer valid: "The user's door code is 2960." of
    # "..., so 1745 is no longer valid.".
    text = _without_void(text, value)
    # A clause naming it as no longer the case leaves before the one saying what holds now:
    # "The user's son has transferred to Lanwan Kindergarten." of "... no longer attends
    # Qiming Kindergarten and has transferred to Lanwan Kindergarten.".
    text = _value_form(_ENDED_AND, escaped).sub("", text)
    # A noun the value names leaves its name only: "works at a company named 青柠科技" says
    # "works at a company".
    text = _value_form(_NAMED_NOUN, escaped).sub(r"\1", text)
    if _NEGATION.search(text) or any(_NAMING_VERB.search(text[:match.start()])
                                     for match in value_pattern(value).finditer(text)):
        return None  # "is not friends with Sofia"; "A company is named 青柠科技."
    # A name identifying the user's only companion can leave its tie in
    # place. The subject is still plural, even with a reciprocal verb.
    companion = apposed and [value] in listed_names(text)
    found = text if companion else _without_member(text, value)
    if found is None:
        return None
    text = found
    # With ``apposed`` (the request names the bearer by this name: "forget Amy's name"), a name
    # right after a possessive tie only identifies its bearer: it leaves, the tie stays ("The
    # user's coworker sits next to the user." of "The user's coworker Amy sits next to the
    # user."), as `_without_name` takes it out when the tie is known. A request by a tie
    # never does: the name may be a namesake's ("my cousin's name" beside "my colleague 志强").
    for match in reversed(list(value_pattern(value).finditer(text)) if apposed else []):
        possessed = _POSSESSED.search(text[:match.start()])
        if possessed is not None and _kin_word(possessed["words"].split()[-1]) and not (
                _NAMING_VERB.search(text[:match.start()])):
            rest = _join_apposition(text[:match.start()], possessed["gap"], text[match.end():])
            if rest is None:
                return None
            text = rest
    for form, keep in ((_FROM_TO, ""), (_LEFT_AND, ""), (_FIRST_OF_TWO, r"\1")):
        text = _value_form(form, escaped).sub(keep, text)
    found = _one_of_two(text, escaped)
    if found is None:
        return None
    text = found
    kind = kind_of(value)
    phrases: list[re.Match[str]] = [] if keep_kind and kind is not None else list(
        _value_form(_PHRASE, escaped).finditer(text))
    for match in reversed(phrases):
        if _BARE.search(text[:match.start()]) and not re.match(r"\s+as\b",
                                                               text[match.end():]):
            # "works at 青柠科技 as a product manager" says what the user works as without it.
            if kind is None:
                return None
            continue  # it stands as its kind below
        text = text[:match.start()] + " " + text[match.end():]
    if kind is not None:
        text = _as_kind(text, value, kind)
    return None if value_pattern(value).search(text) else text


def keeps_language(statement: str, result: str) -> bool:
    """Whether the words a rewording adds stand in a sentence of their language. A tie, a kind
    and "someone" are English: "学校叫a primary school。" keeps no English word of its own."""
    own = set(latin_words(statement))
    words = latin_words(result)
    return own.issuperset(words) or any(word in own and word.islower() for word in words)


def reworded_statement(statement: str, *, names: Mapping[str, str],
                       values: Collection[str], kinded: Collection[str] = (),
                       apposed: bool = False,
                       ) -> tuple[str, str | None] | None:
    """Reword a statement so it shows none of the forgotten ``names`` (each with the tie its
    bearer is borne under) and ``values``, keeping everything else it says.

    Each name goes as `_without_name` takes it out, then each value as `_without_value`
    does, longest first. The result is canonical, differs from the statement, shows none of
    the names and values, ends on no dangling word ("moved from."), still says something of
    its own (two words beyond "the user" and the copula) and keeps the statement's predicate
    and its other arguments (`keeps_predicate`). A statement that only gives a name ("A
    person is named 林晓雨.", "林晓雨 is the user's wife.") is never reworded.

    Returns:
        The reworded statement with the one description that stands for the forgotten names'
        bearer in it ("the user's wife"), or None when it names none; None when no safe
        rewording exists or two descriptions would stand for names.
    """
    if _named_tie(statement.strip()) is not None or told_tie(statement) is not None:
        return None
    text = statement
    ties: set[str] = set()
    for name in sorted(names, key=len, reverse=True):
        found = _without_name(text, name, names[name])
        if found is None:
            return None
        text, used = found
        ties |= used
    if len(ties) > 1:
        return None
    for value in sorted(values, key=len, reverse=True):
        found = _without_value(text, value, keep_kind=value in kinded, apposed=apposed)
        if found is None:
            return None
        text = found
    text = re.sub(r"\s+([.,;!?])", r"\1", " ".join(text.split()))
    text = re.sub(r",\s*\.", ".", text)
    try:
        result = canonical_statement(text)
    except ValueError:
        return None
    if result == statement or _DANGLING.search(result) or _SUBJECT_GAP.match(result) or any(
            shows(result, value) for value in (*names, *values)):
        return None
    if len([token for token in token_seq(result) if token not in _LIGHT]) < 2 and not (
            _WHAT_THE_USER_IS.fullmatch(result)):
        return None
    result = result[:1].upper() + result[1:]
    # Admission already resolved references. A description cannot introduce
    # a new local handle here. An original room or visa code may still stand.
    if any(match.group() not in {old.group() for old in entity_handle_spans(statement)}
           for match in entity_handle_spans(result)):
        return None
    if _undenied(statement, result) or not keeps_language(statement, result):
        return None
    tie = next(iter(ties), None)
    forms = [form for form in left_out(statement, result)
             if any(shows(form, value) or shows(value, form) or _parenthesis_of(
                 statement, value, form) for value in (*names, *values))]
    if not keeps_predicate(statement, result, tie, removed=[*names, *values, *forms]):
        return None
    return result, tie


@dataclass(frozen=True)
class Projection:
    """A deletion with its original source and statement coordinates."""

    value: str
    statement: str
    removed: QuoteSpanV1
    support: tuple[QuoteSpanV1, ...]
    bearers: tuple[str, ...]
    role: str = ""
    more: tuple[QuoteSpanV1, ...] = ()
    """The other clauses of the quote that tell the value (`linked_projection`)."""

    @property
    def cuts(self) -> tuple[QuoteSpanV1, ...]:
        """Every part of the quote that goes."""
        return self.removed, *self.more

    def told_by(self, text: str) -> bool:
        """Read the value in its original relation, including an inherited modifier."""
        if not self.bearers:
            if not shows(text, self.value):
                return False
            # A bare mention still needs checking. Only a different bearer
            # in the same text clears a namesake.
            if not self.role or shows(text, self.role) or ties(text) & ties(self.role):
                return True
            positions = list(value_pattern(self.value).finditer(text))
            if len(positions) != 1:
                return True
            tie = tied_name(text)
            if tie and tie[1] == self.value and chain_ties(tie[0]):
                return False
            prefix = text[:positions[0].start()]
            possessed = _POSSESSED.search(prefix)
            return not (quote_tie_conflict([text], self.value, self.role)
                        or direct_user_tie(prefix)
                        or possessed and chain_ties(possessed["words"].strip()))
        return any(shows(text, bearer) and attribute_values(
            text, DetailRequest("colour", name=bearer, claimed=(self.value,)))
            for bearer in self.bearers)

    def claim(self, request: str) -> str:
        """Keep the bearer and relation of the question together with its answer."""
        return canonical_statement(f"{request} — {self.value}")


def _apposed_name(request: str, statement: str, value: str, text: str) -> tuple[str, str] | None:
    """Read the role and the rest of a fact identifying its bearer in place.

    A label next to the name in a translated quote can identify a role
    missing from the tie vocabulary. Never infer one from a namesake.
    """
    before, _, tail = statement.partition(value)
    if not before and tail.startswith(", "):
        role, comma, after = tail[2:].partition(", ")
        if not comma:
            return None
        before, tail = role[:1].upper() + role[1:] + " ", " " + after
    match = _POSSESSED.search(before)
    if match is None:
        return None
    role = match["words"].strip()
    if quote_tie_conflict([text], value, role):
        return None
    if not shows(request, role):
        if request.isascii():
            return None
        label = request.removeprefix("我").removeprefix("的")
        label = label.removesuffix("名字").removesuffix("的")
        left, _, right = text.partition(value)
        if not label or not (left.endswith(label) or right.lstrip("，我的").startswith(label)):
            return None
    if not set(token_seq(before[:match.start()] + tail)) - _LIGHT:
        return None
    # Normalize a leading apposition to the ordinary role-first form.
    # Apply the same predicate and naming checks as for a stored tie.
    rendered = reworded_statement(before + value + tail, names={value: role}, values=[])
    if not rendered or rendered[0] != _join_apposition(before, match["gap"], tail):
        return None
    return role, rendered[0]


def _retired_value(tail: str, prior: str, kept: str) -> str:
    """Find a complete suffix repeated from the prior assertion but absent now."""
    tokens = token_spans(tail, original=True)
    if not tokens:
        return ""
    end = tokens[-1][2]
    for _, start, _ in tokens:
        value = tail[start:end]
        if token_contained(value, prior):
            return "" if token_contained(value, kept) else value
    return ""


def _replacement(statement: str) -> tuple[str, str] | None:
    """Split a final contrast or a separate clause that explicitly ends a value."""
    from quotemem.core.judge_structure import ended_parts
    from quotemem.core.privacy import clause_pieces

    if contrast := contrast_tail(statement):
        return contrast
    clauses = clause_pieces(statement)
    if len(clauses) != 2:
        return None
    raw = statement.encode()
    tail = raw[clauses[1][0]:].decode()
    if not ended_parts(tail):
        return None
    current = raw[:clauses[0][1]].decode().rstrip()
    return current + tail[len(tail.rstrip(".。")):], tail


def linked_projection(
    prior: str, source: str, statement: str, spans: Sequence[QuoteSpanV1], texts: Sequence[str],
) -> Projection | None:
    """Exactly one quote must support both sides of the replacement."""
    cuts = [cut for span, text in zip(spans, texts, strict=True)
            if (cut := _linked_clause(prior, source, statement, span, text))]
    return cuts[0] if len(cuts) == 1 else None


def _linked_clause(
    prior: str, source: str, statement: str, span: QuoteSpanV1, text: str,
) -> Projection | None:
    """Bind a superseded row to its contrast in each language independently: the statement's
    final one, and every clause of the quote that tells the old value."""
    replacement = _replacement(statement)
    if not replacement or len(text.encode()) != span.byte_end - span.byte_start:
        return None
    current, tail = replacement
    if not _retired_value(tail, prior, current):
        return None
    # A statement that only tells an ending ("After moving, the user no longer ...") has no
    # current value of its own to keep.
    told = telling_clauses(source, text, kept=current) if contrast_tail(statement) else None
    boundary, retired, cited = _ending(text)
    kept = text[:boundary]
    if ((told is None or len(told[1]) < 2) and boundary > 0 and token_seq(kept)
            and (cited or contrast_tail(text))
            and (value := _retired_value(retired, source, kept))):
        return _projection(value, current, span, text, boundary, len(text), (), "")
    if told is None:
        return None
    value, ranges = told
    cuts = [_projection(value, current, span, text, low, high, (), "") for low, high in ranges]
    parts: list[QuoteSpanV1] = []
    for low, high in zip([0, *(high for _, high in ranges)],
                         [*(low for low, _ in ranges), len(text)], strict=True):
        if token_seq(text[low:high]):
            parts.append(span.model_copy(update={
                "byte_start": span.byte_start + len(text[:low].encode()),
                "byte_end": span.byte_start + len(text[:high].encode())}))
    removed = [cut.removed for cut in cuts if cut is not None]
    if not parts or len(removed) != len(ranges):
        return None
    return Projection(value, current, removed[0], tuple(parts), (), more=tuple(removed[1:]))


def telling_clauses(
    source: str, text: str, *, kept: str = "",
) -> tuple[str, list[tuple[int, int]]] | None:
    """The clauses of a quote that tell the value ``source`` told, wherever they stand.

    One of them says the value is no longer the case. What it repeats from ``source`` is the
    value, less the words at its ends that a clause telling something else says too: "地下室"
    of "不停在地下室了" beside "停在院子里". Every clause holding it goes with the mark that
    joins it. None when nothing marks one, or when no other clause is left.
    """
    from quotemem.core.judge_structure import ended_parts
    from quotemem.core.privacy import clause_pieces

    raw = text.encode()
    clauses = [(len(raw[:low].decode()), len(raw[:high].decode()))
               for low, high in clause_pieces(text)]
    marked = [bool(HAN_CONTRAST.search(text[low:high]) or ended_parts(text[low:high])
                   or contrast_tail("It is so, " + text[low:high]))
              for low, high in clauses]
    best: tuple[str, set[int]] | None = None
    for at, (low, high) in enumerate(clauses):
        if not marked[at]:
            continue
        run = _common_run(text[low:high], source)
        for beside, (start, stop) in enumerate(clauses):
            if marked[beside]:
                continue
            said = set(token_seq(text[start:stop]))
            tokens = token_spans(run, original=True)
            while tokens and tokens[0][0] in said:
                tokens.pop(0)
            while tokens and tokens[-1][0] in said:
                tokens.pop()
            if not {token for token, _, _ in tokens} - _LIGHT:
                continue
            value = run[tokens[0][1]:tokens[-1][2]]
            if len(value) == 1:
                value = run  # One character is no value of its own ("九" of "九点").
            told = {index for index, (first, last) in enumerate(clauses)
                    if token_contained(value, text[first:last])}
            if at in told and len(told) < len(clauses) and (
                    best is None or len(told) > len(best[1])):
                best = value, told
    if best is None:
        return None
    # A closing contrast can share a clause with the new fact. When it names the
    # old value by itself, a longer match in the opening words belongs to both facts.
    boundary, retired, cited = _ending(text)
    if (boundary > 0 and (cited or contrast_tail(text))
            and token_contained(best[0], text[:boundary])
            and (value := _retired_value(retired, source, text[:boundary]))
            # Only extend the cut to a shorter repeat when a separate assertion
            # survives and does not itself use those words.
            and not (kept and token_contained(best[0], value)
                     and not token_contained(best[0], kept))):
        return value, [(boundary, len(text))]
    ranges: list[tuple[int, int]] = []
    for index in sorted(best[1]):
        low = clauses[index - 1][1] if index else 0
        high = len(text) if index == len(clauses) - 1 else clauses[index + 1][0]
        if ranges and ranges[-1][1] >= low:
            ranges[-1] = ranges[-1][0], high
        else:
            ranges.append((low, high))
    return best[0], ranges


def _common_run(text: str, source: str) -> str:
    """The longest run of whole words ``text`` repeats from ``source``."""
    tokens = token_spans(text, original=True)
    found = ""
    size = 0
    for first in range(len(tokens)):
        for last in range(first + size, len(tokens)):
            run = text[tokens[first][1]:tokens[last][2]]
            if not token_contained(run, source):
                break
            found, size = run, last - first + 1
    return found


def ended_projection(
    request: str, statement: str, span: QuoteSpanV1, text: str,
) -> Projection | None:
    """Bind a correction's final, explicitly superseded clause in both tracks.

    A translated value may have a different spelling. In that case only
    the complete value in the user's quote can authorize its removal.
    Neither the current assertion nor any other clause can be a source.
    """
    from quotemem.core.ended_parts import ended_clause
    from quotemem.core.judge_structure import ended_parts

    if not text or not request or len(text.encode()) != span.byte_end - span.byte_start:
        return None
    closing = ended_clause(text)
    if closing is None:
        return None
    boundary, tail, cited = closing
    kept = text[:boundary].rstrip()
    asked, _ = change_parts(command_body(request) or request)
    asked = asked.strip().rstrip(".。")
    corrected = contrast_tail(statement)
    if corrected and ended_parts(statement):
        current, old = corrected
    else:
        stop, previous, marked = _ending(statement)
        old = asked
        if stop <= 0 or not marked or not previous.endswith(old):
            return None
        current = statement[:stop].rstrip() + "。"
    if not old or not token_seq(current) or token_contained(old, current):
        return None
    value = old
    if not token_contained(old, tail):
        value = asked
        if not cited or not token_contained(value, tail):
            return None
    if not token_contained(value, asked):
        # A spelling correction can change a single token of the name.
        prior = token_seq(value)
        suffix = token_seq(current)[-len(prior):]
        changed = [a for a, b in zip(prior, suffix, strict=False) if a != b]
        if (len(prior) < 2 or len(suffix) != len(prior) or len(changed) != 1
                or not token_contained(changed[0], asked)
                or token_contained(changed[0], current)):
            return None
    tokens = token_seq(value)
    if (not tokens or token_contained(value, kept) or token_contained(current, request)
            or token_seq(tail)[-len(tokens):] != tokens):
        return None
    if not cited and not any(token_contained(value, part) for part in ended_parts(text)):
        return None
    return _projection(value, current, span, text, boundary, len(text), (), "")


def project(request: str, statement: str, span: QuoteSpanV1, text: str, *,
            colour: bool, literal: bool = False) -> Projection | None:
    """Require one removable value and its unique occurrence in the user's own quote."""
    if not text or len(text.encode()) != span.byte_end - span.byte_start:
        return None
    bearers: tuple[str, ...] = ()
    role = ""
    asking_name = name_only(request)
    options: list[tuple[str, str, list[tuple[int, int]]]] = []
    if literal:
        # The answer to a detail question names its entire value. Only
        # remove a uniquely cited occurrence whose omission preserves the
        # predicate. No insertion, paraphrase or replacement is admissible.
        if not request or any(line.count(request) != 1 or not token_contained(request, line)
                              for line in (statement, text)):
            return None
        rendered = reworded_statement(statement, names={}, values=[request])
        before, _, after = statement.partition(request)
        if (not rendered or rendered[1] or not rendered[0].endswith(after)
                or not before.startswith(rendered[0].removesuffix(after))):
            return None
        start = text.index(request)
        end = start + len(request)
        # Trim a connector only if both tracks independently have the
        # identical phrase at the exact boundary selected by the renderer.
        connector = before[len(rendered[0].removesuffix(after)):].lstrip()
        if connector and text[:start].endswith(connector):
            start -= len(connector)
        return _projection(request, rendered[0], span, text, start, end, (), "")
    groups = listed_names(statement)
    for members in groups:
        names = [name for name in members if shows(request, name)]
        if len(names) == 1 and (cut := coordinated_remainder(statement, names[0])):
            options.append((names[0], cut.statement, [
                match.span() for match in value_pattern(names[0]).finditer(text)]))
    if colour:
        detail = detail_request(request) or DetailRequest("colour", request)
        for forms, chinese in COLOURS:
            for value in forms:
                _, present, after = statement.partition(f" {value} ")
                if not present or not token_seq(after):
                    continue
                ranges = quote_ranges(text, [value], detail)
                noun = token_seq(after)[0]
                # A translated pet noun may have its short form in the source
                # and its full form in the question. Require both to agree.
                if not ranges and detail.thing == noun:
                    for form in chinese:
                        left, mark, right = text.partition(form)
                        if mark and right and form not in right and right[0] + "子" in request:
                            ranges.append((len(left), len(left) + len(form)))
                if len(ranges) != 1:
                    continue
                # The noun immediately following the colour must be the one
                # asked for, either in the statement or in its original quote.
                tail = text[ranges[0][1]:]
                original = tuple(tail[i:i + 2] for i in range(min(3, len(tail) - 1))
                                 if own_token(tail[i]) and shows(request, tail[i:i + 2]))
                if not original and not shows(request, noun) and detail.thing != noun:
                    continue
                rest = detail_reworded(statement, detail, [value])
                if rest:
                    bearers = (noun, *original)
                    options.append((value, rest, ranges))
    else:
        kinds = asked_values(statement, request)
        candidates = detail_values(statement, request)
        label = request.rpartition("的")[2]
        where = token_contained("where", request) or len(label) == 2 and "地" in label
        for value in _runs(statement):
            if is_code(value) or any(value in group and len(group) > 1 for group in groups):
                continue
            before, _, tail = statement.partition(value)
            # A name supplied in the question or identifying an accompanying
            # person can be left out of an apposition without losing the tie.
            given = shows(request, value)
            named = given and _asks_for_name(request)
            companion = not given and (
                token_contained("who", request) or request.startswith("谁"))
            if not given and asking_name and (
                    apposition := _apposed_name(request, statement, value, text)):
                role, rest = apposition
                rendered = rest, None
            elif named or companion:
                rendered = reworded_statement(statement, names={}, values=[value], apposed=True)
                if not rendered or rendered[0] != before.rstrip() + tail:
                    continue
            elif not given and (value in candidates and (
                    value in kinds or token_contained(value.split()[-1], request)
                    or not value.isascii() and value[-2:] in request)
                    or where and before.endswith(" at ")
                    or not value.isascii() and value[-2:] in request and before.endswith(" at ")):
                rendered = reworded_statement(statement, names={}, values=[value])
            elif not given and (before.endswith(" on ") or before.endswith(" to ")):
                base, _, preposition = before.rstrip().rpartition(" ")
                bare, negated = _BARE.search(base), _NEGATION.search(statement)
                if negated:
                    continue
                if before.endswith(" on "):
                    # Keep the activity. Cut its day with the preposition
                    # only if the same phrase occurs once in the quote.
                    if (bare or value not in candidates or not token_contained("day", request)
                            or value.removesuffix("s") not in calendar.day_name):
                        continue
                    value = preposition + " " + value
                elif not (where and " to " in tail and bare):
                    # The second infinitive supplies the purpose of the trip.
                    continue
                rest = base + tail
                if not keeps_predicate(statement, rest, removed=[value]):
                    continue
                rendered = rest, None
            else:
                continue
            if (not rendered or rendered[1] or shows(rendered[0], value)
                    or set(token_seq(rendered[0])) - set(token_seq(statement))):
                continue
            options.append((value, rendered[0], [
                match.span() for match in value_pattern(value).finditer(text)]))
    if len(options) != 1:
        return None
    value, result, positions = options[0]
    if len(positions) != 1 or shows(result, value):
        return None
    start, end = positions[0]
    return _projection(value, result, span, text, start, end, bearers, role)


def _projection(
    value: str, result: str, span: QuoteSpanV1, text: str, start: int, end: int,
    bearers: tuple[str, ...], role: str,
) -> Projection | None:
    """Remove exactly one grounded occurrence and keep both sides as support."""
    low = span.byte_start + len(text[:start].encode())
    high = span.byte_start + len(text[:end].encode())
    removed = span.model_copy(update={"byte_start": low, "byte_end": high})
    support = tuple(span.model_copy(update={"byte_start": left, "byte_end": right})
                    for left, right, piece in ((span.byte_start, low, text[:start]),
                                               (high, span.byte_end, text[end:]))
                    if token_seq(piece))
    return Projection(value, result, removed, support, bearers, role) if support else None


def quoted_apposition(
    request: str, statement: str, value: str, quote: str,
) -> tuple[str, str | None] | None:
    """Omit a requested name when this head quotes the full surviving predicate."""
    if not _asks_for_name(request) or not shows(request, value) or statement.count(value) != 1:
        return None
    before, _, predicate = statement.partition(value)
    if (not token_seq(quote) or predicate.strip().rstrip(".。") != quote.strip().rstrip(".。")
            or shows(quote, value)):
        return None
    rest = reworded_statement(statement, names={}, values=[value], apposed=True)
    return rest if rest and rest[0] == before.rstrip() + predicate else None


def quoted_projections(
    request: str,
    rows: Mapping[str, tuple[str, Sequence[QuoteSpanV1], Sequence[str]]],
    *, colour: bool, literal: bool = False,
) -> dict[str, Projection]:
    """Bind a repeated modifier to its unique earlier source in the same message.

    The later quote supports the activity. Only a direct cut can supply the
    attribute, never another inferred link. Both must survive Writer admission.
    """
    cuts: dict[str, Projection] = {}
    for key, (statement, spans, texts) in rows.items():
        if not spans or len({span.evidence_id for span in spans}) != 1:
            continue
        if literal and len(spans) > 1:
            # A companion can have a second citation inside the sentence.
            # It must survive intact in one side of the cut.
            outer = max(range(len(spans)), key=lambda i: spans[i].byte_end - spans[i].byte_start)
            cut = project(request, statement, spans[outer], texts[outer], colour=colour,
                          literal=True)
            if cut and all(i == outer or any(
                    left.byte_start <= span.byte_start and span.byte_end <= left.byte_end
                    for left in cut.support) for i, span in enumerate(spans)):
                cuts[key] = cut
            continue
        cut = None if literal or len(spans) != 1 else ended_projection(
            request, statement, spans[0], texts[0])
        if cut is None:
            cut = project(request, statement, spans[0], texts[0], colour=colour, literal=literal)
        if (not literal and cut is None and len(spans) == 1
                and (reading := current_parts()) is not None):
            from quotemem.core.forget_cut import projection

            wish, bound_rows = reading
            cut = projection(bound_rows, wish, statement, spans[0], texts[0])
        if cut is None:
            continue
        # A later quote in the same support group may supply the predicate.
        if len(spans) > 1:
            if not colour or any(span.byte_start < spans[0].byte_end or not text.strip()
                                 or quote_ranges(text, [cut.value], DetailRequest("colour"))
                                 for span, text in zip(spans[1:], texts[1:], strict=True)):
                continue
            cut = replace(cut, support=(*cut.support, *spans[1:]))
        cuts[key] = cut
    if not cuts:
        return cuts
    direct = dict(cuts)
    for key, (statement, spans, texts) in rows.items():
        if key in direct or len(spans) != 1 or not texts[0].strip():
            continue
        span, = spans
        candidates = {cut.removed.byte_start: cut for source, cut in direct.items()
                      if cut.removed.evidence_id == span.evidence_id
                      and rows[source][1][0].byte_end <= span.byte_start
                      and words_exclusion(rows[source][0], statement) is None
                      and cut.told_by(statement)
                      and (cut.bearers or all(line.partition(cut.value)[0].endswith(" at ")
                                              for line in (rows[source][0], statement)))}
        if len(candidates) != 1:
            continue
        origin, = candidates.values()
        if colour and origin.bearers:
            detail = detail_request(request) or DetailRequest("colour", origin.bearers[0])
            if quote_ranges(texts[0], [origin.value], detail):
                continue
            rest = detail_reworded(statement, detail, [origin.value])
        else:
            if shows(texts[0], origin.value):
                continue
            rendered = reworded_statement(statement, names={}, values=[origin.value])
            rest = rendered[0] if rendered and not rendered[1] else None
        if rest and not origin.told_by(rest) and not shows(rest, origin.value):
            cuts[key] = replace(origin, statement=rest, support=(span,))
    return cuts
