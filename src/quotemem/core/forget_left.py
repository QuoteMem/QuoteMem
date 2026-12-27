"""The values a forget by statement takes, and whether a text still shows one.

A confirmed forget answers ``verified`` only when no read shows what it forgot. Besides the
sentences and memories it checks by their own rules, the confirmation reads every readable
text for the values of what it took ("taken" texts: its targets' statements, the sentences it
withholds, the memories it removes):

- the values the user's words name (`request_values`): a name, a code, an e-mail address, a
  date, an amount, or a Latin word of a Han request that is all of an address's local part,
  that a taken text gives too ("Halberd Choir" of "forget the Halberd Choir" beside "I sing in
  the Halberd Choir."), but a name given only as what an asked value belongs to ("Netflix" of
  "forget my Netflix password"). A request that
  states a fact ("forget that I work at Northwind Bank") names only its codes, addresses, dates
  and amounts this way: its other values may belong to other facts too;
- the names a request stating a fact gives (`fact_names`), read only in a memory the forget
  hides and in a text that still states the fact of the user with the request's verb
  (`fact_verbs`, `restates_fact`: "The user works at Northwind as an analyst." after
  "forget that I worked at Northwind");
- the codes and e-mail addresses a taken text gives as forgotten (`taken_codes`): every one of
  a text that gives no value as replaced, else those its contrasts and ended parts give
  ("BA 2250" of "The user's flight is BA 2318, not BA 2250.").

A text shows a value (`value_shown`) as whole words, a code in one of its written forms
(`code_spans`), an e-mail address whole, a date as the same day in digits with its year or
its month's name, an amount as the same sum in digits or in Chinese numerals of thousands or
ten-thousands, of the same currency where both name one (`_figure_shown`). A plan record
keeps only keyed digests of the asked values (`value_key`), so it holds no word of them: the
confirmation finds them again among the values of its taken texts (`value_candidates`).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from decimal import Decimal
from typing import Final, Literal

from quotemem.core import privacy_epoch
from quotemem.core.forget_match import TIES, tied_name
from quotemem.core.forget_reword import (
    CODE_RUN,
    MONTH_YEAR,
    WRITTEN_DAY,
    code_spans,
    forgotten_values,
    is_code,
    kind_word,
    lone_characters,
    named_part,
    year_at,
)
from quotemem.core.judge_structure import ended_parts
from quotemem.core.statement import token_contained, token_seq

_CODE: Final = re.compile(
    r"(?<![0-9A-Za-z])(?:[A-Z]{1,3} (?=[0-9]))?"
    + CODE_RUN.pattern)
"""A number or a code with the capital letters a short number opens with ("BA 249"): runs of
Latin letters and digits, each with a digit, joined by single spaces or hyphens."""
LATIN_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
"""An e-mail address, its characters Latin letters, digits and signs: one written right after
Chinese text is read without that text (the address alone of the Han "my e-mail is ...")."""
_LATIN_WORD: Final = re.compile(r"(?<![0-9A-Za-z])[A-Za-z][A-Za-z0-9]{2,}(?![0-9A-Za-z])")
_HAN: Final = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_UPPER: Final = "A-Z" + "".join(char for char in map(chr, range(0xC0, 0x250)) if char.isupper())
"""The capitals a name's word may open with: Latin and accented Latin ("\u00c1" of
"\u00c1lvarez")."""
_TITLE: Final = re.compile(r"(?:Dr|Mr|Mrs|Ms|Mx|Prof|St|Mt|Jr|Sr)\.?")
_SHORT_CAPITALS: Final = re.compile(r"[A-Z]{1,4}")
"""A word of four capital letters or fewer: a kind ("PIN", "ID") or the letters of a code."""
_KIND_CAPITALS: Final = frozenset({"I", "PIN", "ID", "NO", "REF"})
"""Capital words before a number that say what it is ("PIN 8842"), never a code's letters."""
_LETTERS: Final = re.compile(r"[A-Z]{1,3} (?=[0-9])")
"""The capital letters and the space a code's number may open with ("BA " of "BA 2250")."""
_ADDRESS: Final = re.compile(r"[\w.+-]*@[\w.-]*")
"""An e-mail address, or the part of one a sentence cut keeps ("liyan@songbai.")."""
_NAME_BEFORE: Final = re.compile(
    rf"(?:^|(?<=[^\w'\u2019-]))(?P<word>[{_UPPER}][\w'\u2019-]*)(?P<dot>\.?)\s+$")
"""The capitalized word right before a name in a text ("Ada" of "Ada Okonkwo")."""
_TITLES: Final = frozenset({
    "dr", "mr", "mrs", "ms", "mx", "prof", "st", "mt", "jr", "sr", "doctor", "professor",
    "mister", "miss", "madam", "sir", "dame", "lady", "lord", "coach", "captain", "officer",
    "judge", "rev", "reverend", "pastor", "rabbi", "imam", "father", "uncle", "aunt", "auntie",
    "grandma", "grandpa", "nurse", "teacher"})
"""Words a person's name may follow that are no part of it ("Professor Hartigan")."""
_OPENERS: Final = frozenset({
    "when", "then", "after", "before", "yesterday", "today", "tomorrow", "since", "while",
    "if", "and", "but", "so", "also", "now", "later", "once", "dear", "hi", "hello", "thanks",
    "sorry", "yes", "no", "oh", "well", "our", "your", "his", "her", "their", "its", "this",
    "that", "these", "those", "the", "a", "an", "my", "i", "last", "next", "every", "because",
    "although", "though", "as", "at", "in", "on", "with", "without", "for", "from", "to",
    "ask", "tell", "call", "email", "text", "meet", "met", "saw", "visit"})
"""Words a sentence may open with in capitals before a name, no part of it ("When
Hartigan retired")."""
_PLACE_WORD: Final = re.compile(r"\b(?:in|from|to|near|around|outside|across)\s+(?:the\s+)?$",
                                re.IGNORECASE)
"""The words a text gives a place with right before a name ("lives in Wrenfield")."""
_DATE: Final = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})\s*[-/.\u5e74]\s*(?P<month>\d{1,2})\s*[-/.\u6708]\s*"
    r"(?P<day>\d{1,2})\u65e5?"
    r"|(?P<first>\d{1,2})\s*[-/.]\s*(?P<second>\d{1,2})(?:\s*[-/.]\s*\d{2,4})?)(?!\d)")
"""A date ("2019-08-27", "27/08/2019", "08-27", the Han year, month and day)."""
_ORDINAL: Final = re.compile(r"\d{1,4}(?:st|nd|rd|th)")
"""A number told as a place in an order ("23rd" of "the 23rd floor"), no code of its own."""
_MONTHS: Final =("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                  "dec")
_SIGNS: Final = "$\u20ac\u00a3\u00a5\uffe5"
_FIGURE: Final = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SCALE: Final = r"(?:\s?(?P<scale>[kKmM](?![A-Za-z])|\u4e07))?"
_SUMS: Final = (
    re.compile(rf"[{_SIGNS}]\s?(?P<figure>{_FIGURE}){_SCALE}"),
    re.compile(rf"(?<![0-9A-Za-z.,])(?P<figure>{_FIGURE}){_SCALE}\s*"
               r"(?:(?:euros?|eur|dollars?|usd|pounds?|gbp|quid|bucks|yuan|rmb|cny|yen"
               r"|rupees?)\b|\u5143|\u5757|\u7f8e\u5143|\u6b27\u5143|\u82f1\u9551)",
               re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-z.,])(?P<figure>\d+(?:\.\d+)?)\s?(?P<scale>\u4e07)"),
)
"""An amount of money: after a currency sign ("\u00a352,000", "\u20ac3.2k"), before a currency word
("52000 pounds", the Han yuan), or of ten thousands (the Han "2.5 ten thousand")."""
_CURRENCIES: Final = (
    ("eur", re.compile("\u20ac|\\beur(?:os?)?\\b|\u6b27\u5143", re.IGNORECASE)),
    ("gbp", re.compile("\u00a3|\\b(?:gbp|pounds?|quid)\\b|\u82f1\u9551", re.IGNORECASE)),
    ("usd", re.compile("\\$|\\b(?:usd|dollars?|bucks)\\b|\u7f8e\u5143", re.IGNORECASE)),
    ("cny", re.compile("\\b(?:yuan|rmb|cny)\\b|(?<![\u7f8e\u6b27])\u5143|\u5757",
                       re.IGNORECASE)),
    ("jpy", re.compile("\\byen\\b", re.IGNORECASE)),
    ("inr", re.compile("\\brupees?\\b", re.IGNORECASE)),
)
"""The currency an amount's sign or word names ("\u00a3" and "pounds" name one); the yen sign
names none, the yuan and the yen sharing it."""
_HAN_SUM: Final = re.compile(
    "[\u4e00\u4e8c\u4e24\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u767e\u5343\u4e07]*"
    "[\u5343\u4e07][\u4e00\u4e8c\u4e24\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d]?")
"""An amount told in Han numerals of thousands or ten thousands ("two ten-thousand five")."""
_HAN_DIGITS: Final = {"\u4e00": 1, "\u4e8c": 2, "\u4e24": 2, "\u4e09": 3, "\u56db": 4,
                      "\u4e94": 5, "\u516d": 6, "\u4e03": 7, "\u516b": 8, "\u4e5d": 9}
_HAN_UNITS: Final = {"\u5341": 10, "\u767e": 100, "\u5343": 1000}
_AMOUNT_BEFORE: Final = re.compile("[$\u20ac\u00a3\u00a5\uffe5]\\s*$")
"""A currency sign before a number ("$4500")."""
_AMOUNT_AFTER: Final = re.compile(
    r"\s*(?:euros?|eur|dollars?|usd|pounds?|gbp|quid|bucks|yuan|rmb|cny|yen|rupees?"
    r"|k\b|km\b|kg\b|kilos?|grams?|miles?|metres?|meters?|feet|steps|calories|kcal|words"
    r"|pages|people|followers|views|points|percent|%"
    "|\u5143|\u5757|\u4e07|\u7f8e\u5143|\u6b27\u5143|\u82f1\u9551|\u516c\u91cc|\u6b65)",
    re.IGNORECASE)
"""A currency or a unit after a number ("1200 euros", "10000 steps", the Han yuan)."""
_NEW_CLAUSE: Final = re.compile(
    r"\s*(?:[,;:]|\s(?:and|but)\s)\s*(?:(?:and|but|so)\s+)?"
    r"(?=(?:please\s+)?(?:remember|note|keep)\b"
    r"|(?:i|we|he|she|they)(?:'m|'re|'ve|'d|'ll)?\s+[a-z]"
    r"|(?:it|that|this|which)(?:'s)?\s+[a-z]"
    r"|(?:my|our|the)\s+(?:[\w-]+\s+){0,3}?(?:is|are|was|were|has|have)\b"
    r"|(?:now|these days|since|because)\b)"
    "|\\s*[\uff0c\uff1b,;]\\s*(?=\u6211|\u4ed6|\u5979|\u5b83|\u73b0\u5728|\u76ee\u524d"
    "|\u5982\u4eca|\u65b0|\u56e0\u4e3a|\u5df2\u7ecf)"
    r"|(?:\s+-+\s+|\s*[\u2013\u2014]+\s*)"
    r"(?=(?:i|we|you|he|she|they|it|that|this)(?:'m|'re|'ve|'d|'ll|'s)?\s+[a-z]"
    r"|(?:the|my|our)\s+new\b|(?:now|these days|since|because)\b)"
    r"|\s+(?=(?:before|after|until|once|when|while|as\s+soon\s+as)\s+"
    r"(?:i|we|you|he|she|they)\b)"
    "|(?=(?:\u4ee5\u540e|\u4e4b\u540e)\u6211)|(?<=[\u5427\u4e86])(?=\u6211)", re.IGNORECASE)
"""Where a request's ask ends and a clause telling something new begins ("Forget Ironworks,
I train at Peak Fitness now.", "... and keep the new one", a dash before a clause of its own:
"Forget my ex \u2014 I'm with Sam now.", never one before the value it gives: "forget my old
number - 07700 900123"; a clause of its own subject: "Delete my old email before I give you
the new one.", the Han "..., I now ..." and "... after deleting it, I ...")."""
_NOT_VALUES: Final = frozenset({
    "i", "the user", "user", "the", "a", "an", "this", "that", "these", "those", "my", "our",
    "your", "his", "her", "its", "their", "we", "it", "sorry", "yes", "no", "ok", "okay"})
"""Words a sentence may open with in capitals that name nothing."""
CALENDAR_NAMES: Final = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january",
    "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december"})
_WHEN: Final = CALENDAR_NAMES | {"today", "tomorrow", "yesterday"}
_PLACE_BEFORE: Final = (r"(?:\b(?:in|from|to|near|around)\s+(?:the\s+)?(?:(?:St|Mt|Ft)\.?\s+)?"
                        "|\u4f4f\u5728|\u5728|\u4ece|\u5230|\u53bb)")
"""The words a request gives a place with ("in Leeds", "from Leeds" and the Han words for at,
from and to): a place that other facts may share."""
_VALUE_KINDS: Final = (r"(?:number|e-?mail|address|plate|licen[cs]e|passport|id|iban|pin"
                       r"|password|postcode|zip|code)")
"""The words a request names a kind of value by: the kinds the request turn reads a user's
old value by, and a code's ("password", "PIN", "number", "code")."""
_FACT_EN: Final = re.compile(
    r"\b(?:that|i|i'm|i've|i'd|we|we're|we've|he|she|they|is|are|was|were|am|has|had)\b",
    re.IGNORECASE)
"""The words of an English request that states a fact ("forget that I work at ...")."""
_FACT_HAN: Final = re.compile(
    "(?:\u6211\u4eec|\u6211|\u4ed6|\u5979)[^\uff0c,\u3002.]{0,4}?(?<!\u7684)"
    "(?:\u5728|\u662f|\u4f4f|\u6709|\u53eb|\u53bb|\u505a|\u517b|\u559c\u6b22|\u5de5\u4f5c"
    "|\u4e0a\u73ed|\u4e0a\u5b66)(?!\u7684)|\u662f")
"""The words of a Han request that states a fact: the user or another person doing, being or
having something, or a copula; never a noun after a possessive (the Han "my previous job"),
nor a thing a verb only describes (the Han "the district I used to live in")."""
_ASK: Final = re.compile(
    r"^\W*(?:(?:please|kindly|can you|could you|would you)\s+)*"
    r"(?:forget(?:\s+all)?(?:\s+about)?|delete|erase|remove|drop)\s+"
    "|^\\W*\u8bf7?(?:\u5e2e\u6211)?(?:\u5fd8\u6389|\u5fd8\u8bb0|\u5220\u6389|\u5220\u9664)",
    re.IGNORECASE)
"""The asking words a request opens with."""
_HAN_OBJECT: Final = re.compile(
    "^\\W*(?:\u8bf7|\u9ebb\u70e6)?\u4f60?(?:\u5e2e\u6211)?(?:\u628a(?P<moved>[^\\s]+?)\u7ed9?"
    "(?:\u5fd8\u6389|\u5fd8\u4e86|\u5fd8\u8bb0|\u5220\u6389|\u5220\u9664|\u53bb\u6389)"
    "|(?:\u5fd8\u6389|\u5fd8\u8bb0|\u5220\u6389|\u5220\u9664)(?P<object>[^\\s]+?))"
    "[\u5427\u4e86\u554a\u5440]*\\W*$")
"""A Han request whose object is one run of words, before or after its verb of forgetting."""
_HAN_OWN: Final = re.compile("\u6211|\u7684|\u4ee5\u524d|\u539f\u6765|\u73b0\u5728")
"""Han words of a request's object that make it the user's own thing or a time, no name."""
_WHERE_OWN: Final = re.compile(
    r"\bwhere\s+(?:i|we)\b|\bmy\s+(?:old|former|previous)\s+(?:home|address|town|city)\b"
    "|\u6211(?:\u4eec)?(?:\u4ee5\u524d|\u539f\u6765|\u4e4b\u524d|\u66fe\u7ecf)?"
    "(?:\u4f4f|\u5728)[^\uff0c,\u3002]{0,6}?(?:\u54ea|\u5730\u65b9|\u57ce\u5e02)",
    re.IGNORECASE)
"""A request asking where the user lives or lived ("forget where I used to live")."""
_OLD_THING: Final = re.compile(
    r"\b(?:my|our)\s+(?:old|former|previous|ex-?)\s*\w+"
    "|\u6211(?:\u4eec)?(?:\u4ee5\u524d|\u539f\u6765|\u4e4b\u524d|\u65e7)"
    "(?:\u7684)?[^\uff0c,\u3002\u4f4f]{1,6}$", re.IGNORECASE)
"""A request for a former thing of the user's by its kind ("forget my former employer", the
Han "my old boss"): the names the memories it takes give are what it asks."""
_LOCATED: Final = r"\b(?:in|at|from|to|near)\s+(?:the\s+)?(?:(?:St|Mt|Ft)\.?\s+)?"
"""The words a statement gives a place with ("lives in Brackenmoor")."""
_HELD_AT: Final = r"\b(?:in|near)\s+(?:the\s+)?(?:(?:St|Mt|Ft)\.?\s+)?"
"""The words a statement gives where a thing holds with ("an office in Leeds"); "at" and
"to" give the thing itself too ("works at Saint Elwin Hospital", "went to Ashgrove
Academy")."""
_KIN: Final = frozenset(TIES)
_NAME_ASKED: Final = re.compile(
    r"\b(?:nick)?names?\b|\u540d\u5b57|\u540d\u79f0|\u5c0f\u540d|\u6635\u79f0|\u5916\u53f7",
    re.IGNORECASE)
"""A request asking a name ("forget my sister's name"): the name rules read whose name a text
gives, so its names are theirs to take."""
_SPELLED: Final = re.compile(
    rf"(?<![\w'\u2019-])[{_UPPER}][\w-]*(?:['\u2019][{_UPPER}][\w-]*)*"
    rf"(?:(?: | & )[{_UPPER}][\w-]*(?:['\u2019][{_UPPER}][\w-]*)*)*")
"""A run of capitalized words, one with an apostrophe before a capital ("O'Neill") and two
joined by "&" ("Smith & Jones") among them."""
_ARTICLES: Final = frozenset({"the", "a", "an", "this", "that", "my"})
"""Words a text opens with in capitals only by its sentence case."""
_DETAIL_ASK: Final = re.compile(
    r"\W*(?:about\s+)?(?:where|which|when|who|whom|whose|how|why"
    r"|what(?!\s+(?:i|we)\s+(?:told|said|say|mentioned|shared|wrote)\b))\b"
    r"|\W*(?:the\s+)?(?:address|number|phone|birthday|age|school|job|workplace|e-?mail)"
    r"\s+of\b", re.IGNORECASE)
"""A request asking a detail of someone or something ("forget where Pavel lives", "forget
which school my son Leo goes to", "forget the address of Pavel"): the names it gives are
whose detail it asks, not the detail."""
_TOWN_OF: Final = rf"\d+[A-Za-z]?\s+(?:[{_UPPER}][\w'\u2019-]*\s+)*[{_UPPER}][\w'\u2019-]*,\s*"
"""A street address before a comma ("22 Baker Street, "): a name after it is its town, a
setting other facts share."""
_LATE_ASK: Final = re.compile(
    r"(?:[,;:\uff0c\uff1b]|\s(?=(?:so|and)\b))\s*"
    r"(?:(?:so|and|but|now|then|please|just)\s+)*(?=(?:forget|delete|erase|remove|wipe|drop)\b)"
    "|[\uff0c\uff1b,;]\\s*(?=[^\uff0c\uff1b,;\u3002]{1,40}?(?:(?:\u5fd8\u6389|\u5220\u6389"
    "|\u5220\u9664)\u5427?|\u5fd8\u4e86\u5427)\\W*$)", re.IGNORECASE)
"""Where an ask begins that comes after what a sentence tells first ("I moved to Kilbrae,
forget Tamsworth", "..., so please forget ...", the Han "..., forget the old one"; never a
Han clause telling what the user did, "..., I deleted the old photos")."""

_LATE_START: Final = re.compile(
    r"[,;:\uff0c\uff1b]|\s(?=(?:so|and)\b)", re.IGNORECASE)
"""Where `_LATE_ASK` can begin: a clause mark, or a space before "so" or "and"."""
_LATE_RUN: Final = re.compile(
    r"\s*+(?:(?:so|and|but|now|then|please|just)\s+)*+", re.IGNORECASE)
"""The spaces and joining words `_LATE_ASK` reads after where it begins (`_late_ask_at`)."""


def _late_ask_at(sentence: str) -> re.Match[str] | None:
    """`_LATE_ASK.search(sentence)`, each run of joining words read once ("and and and ..."):
    a place to begin inside the run that an earlier place began reads to the same end, so it
    asks only where that one did, and is not tried again."""
    read_to = -1
    for begin in _LATE_START.finditer(sentence):
        at = begin.start()
        if at < read_to:
            continue
        found = _LATE_ASK.match(sentence, at)
        if found is not None:
            return found
        run = _LATE_RUN.match(sentence, begin.end())
        read_to = run.end() if run is not None else at
    return None


_FACT_LEAD: Final = re.compile(r"\W*(?:all\s+)?(?:about\s+)?(?:the\s+fact\s+)?(?:that|how)?\s*",
                               re.IGNORECASE)
"""The words a request stating a fact may give before its subject ("that ", "about how ")."""
_USER_SUBJECT: Final = re.compile(
    r"\W*(?:the\s+user|i|we)(?=['\u2019](?:m|ve|d|re|ll)\b|\s)", re.IGNORECASE)
"""A text that opens with the user as its subject ("The user works ...", "I'm moving ..."),
never their thing or person ("The user's sister ...")."""
_OWN_SUBJECT: Final = re.compile(r"\W*(?:i|we)(?=['\u2019](?:m|ve|d|re|ll)\b|\s)",
                                 re.IGNORECASE)
_NAME_RUN: Final = (rf"(?-i:[{_UPPER}][\w'\u2019-]*)(?:\s+(?-i:[{_UPPER}][\w'\u2019-]*))*"
                    r"|[\u3400-\u9fff\uf900-\ufaff]+")
"""A name's run of capitalized Latin words, or a Han run."""
_BARE_FACT: Final = re.compile(
    r"\W*(?:i|we)(?:['\u2019](?:m|ve|d))?\s+(?:(?:used\s+to|have|has|had|was|were|did|once|ever"
    r"|really|previously|formerly|also|still)\s+)*[a-z]+"
    r"(?:\s+(?:at|in|on|to|for|from|with|of|the|a|an|my|our|out|up))*"
    rf"\s+(?>{_NAME_RUN})(?:\s*(?:,|and|or|&)\s*(?>{_NAME_RUN}))*+\W*", re.IGNORECASE)
"""A fact of the user's own told by its verb and its names alone: "I worked at Northwind",
"I used to live in Leeds", never "I lived in Shanghai as a kid". Each name is read once, as
long as it runs, and the list of names never gives back what it read, so a long list is read
in one pass."""
_AUXILIARIES: Final = {
    **dict.fromkeys(("am", "is", "are", "was", "were", "be", "been", "being", "m", "re", "isn",
                     "aren", "wasn", "weren"), "be"),
    **dict.fromkeys(("has", "have", "had", "ve", "hasn", "haven", "hadn"), "have"),
    **dict.fromkeys(("do", "does", "did", "don", "doesn", "didn"), "do"),
    **dict.fromkeys(("will", "would", "ll", "d", "can", "could", "cannot", "shall", "should",
                     "may", "might", "must", "won", "wouldn", "couldn", "shouldn"), "modal"),
}
"""The words before a verb that carry its tense or mood, by the verb they are a form of."""
_PAST: Final = frozenset({"was", "wasn", "were", "weren", "had", "hadn", "did", "didn"})
"""The words of `_AUXILIARIES` that tell what was the case."""
_MODIFIERS: Final = frozenset({
    "still", "now", "currently", "also", "just", "recently", "once", "already", "never", "not",
    "no", "longer", "t", "later", "finally", "really", "often", "sometimes", "usually",
    "always", "ever", "even", "only", "actually", "previously", "formerly", "originally",
    "first", "then", "soon", "both", "all"})
"""Words between a subject and its verb that are no verb ("no longer", "still")."""
_IRREGULAR: Final = {
    "went": "go", "gone": "go", "goes": "go", "going": "go", "was": "be", "were": "be",
    "is": "be", "are": "be", "am": "be", "been": "be", "being": "be", "had": "have",
    "has": "have", "having": "have", "did": "do", "does": "do", "done": "do", "doing": "do",
    "left": "leave", "met": "meet", "taught": "teach", "bought": "buy", "brought": "bring",
    "thought": "think", "ran": "run", "came": "come", "saw": "see", "seen": "see",
    "got": "get", "made": "make", "took": "take", "taken": "take", "wrote": "write",
    "written": "write", "drove": "drive", "driven": "drive", "spoke": "speak", "sold": "sell",
    "told": "tell", "said": "say", "paid": "pay", "lost": "lose", "kept": "keep",
    "slept": "sleep", "felt": "feel", "found": "find", "gave": "give", "given": "give",
    "knew": "know", "known": "know", "grew": "grow", "flew": "fly", "fell": "fall",
    "began": "begin", "swam": "swim", "sang": "sing", "sung": "sing", "won": "win",
    "sat": "sit", "stood": "stand", "built": "build", "sent": "send", "spent": "spend",
    "heard": "hear", "held": "hold", "led": "lead", "broke": "break", "chose": "choose",
    "wore": "wear", "ate": "eat", "drank": "drink", "rode": "ride", "taking": "take",
    "forgot": "forget", "forgotten": "forget"}
"""Verb forms whose stem the rules of `verb_stem` do not give."""
_PARTICIPLES: Final = frozenset({
    "gone", "been", "done", "seen", "taken", "given", "written", "driven", "known", "grown",
    "flown", "eaten", "spoken", "sold", "told", "left", "met", "taught", "bought", "brought",
    "thought", "found", "kept", "lost", "made", "paid", "said", "sent", "spent", "built",
    "held", "heard", "led", "run", "won", "sat", "stood", "begun", "sung", "swum", "worn",
    "chosen", "broken", "fallen", "forgotten", "hidden"})
"""Irregular past participles: after "is" or "has" they are the verb ("has left")."""
_SHORT_STEM: Final = re.compile(r"[^aeiou][aeiou][^aeiouwxy]")
"""A stem of three letters that loses its "e" before an ending ("dat" of "dated")."""

type TakenKind = Literal["statement", "sentence", "bundle"]
"""What a taken text is (`taken_codes`)."""


def untitled(run: str) -> str | None:
    """A capitalized run without the title it opens with ("Hartigan" of "Prof. Hartigan");
    None for a title alone."""
    if _TITLE.fullmatch(run):
        return None
    head, _, rest = run.partition(" ")
    return rest if rest and _TITLE.fullmatch(head) else run


def _key(code: str) -> str:
    """A code without its spaces and hyphens, in any case."""
    return re.sub(r"[\s-]", "", code).casefold()


def _is_code(value: str) -> bool:
    """Whether a value is one code (`is_code`), or one with the capital letters before its
    number ("BA 2250")."""
    found = _LETTERS.match(value)
    return is_code(value) or (found is not None and is_code(value[found.end():]))


def _addresses(text: str) -> Iterator[re.Match[str]]:
    return LATIN_EMAIL.finditer(text)


def mail_domains(text: str) -> list[tuple[int, int]]:
    """Character intervals from the address separator through the domain."""
    return [(mail.start() + mail.group().index("@"), mail.end()) for mail in _addresses(text)]


def _codes(text: str) -> list[str]:
    """The codes of a text (`_is_code`), each with the capital letters its number opens with,
    and its e-mail addresses."""
    found = [code.strip() for code in _CODE.findall(text) if _is_code(code.strip())]
    return [*found, *(mail.group().rstrip(".") for mail in _addresses(text))]


def _heads(text: str, codes: Sequence[str]) -> dict[str, str]:
    """Each code that a capitalized word heads ("Flat 4471", "Room 1108"), with that word."""
    found: dict[str, str] = {}
    for code in codes:
        head = re.search(r"(?<![\w'\u2019-])([A-Z][a-z]{2,12}) " + re.escape(code)
                         + r"(?![0-9A-Za-z])", text)
        if head is not None:
            found[code] = head[1]
    return found


def _spelled(text: str) -> list[str]:
    """The names of a text that plain capitalized runs cut or miss (`_SPELLED`): one with an
    apostrophe before a capital ("O'Neill", "Priya D'Souza"), a capital outside A-Z ("Jos\u00e9
    \u00c1lvarez") or an "&" ("Smith & Jones"), each without its title and without the
    article a text opens with."""
    found: list[str] = []
    for match in _SPELLED.finditer(text):
        run = match.group()
        if run.isascii() and "'" not in run and " & " not in run:
            continue
        if match.start() == 0 and run.split()[0].casefold() in _ARTICLES:
            run = run.partition(" ")[2]
        if (name := untitled(run)) and len(name) > 1:
            found.append(name)
    return found


def _runs(text: str) -> list[str]:
    """A text's capitalized Latin runs and Han runs, each without the title it opens with, but
    a word that heads a code ("Flat" of "Flat 4471": `_held` reads them together). A name a
    plain run cuts is read whole (`_spelled`: "Priya D'Souza", not "Priya D")."""
    heads = set(_heads(text, _codes(text)).values())
    runs = [run for found in forgotten_values(text, [text])
            if (run := untitled(found)) and run not in heads]
    spelled = _spelled(text)
    whole = [next((name for name in spelled if name != run and token_contained(run, name)), run)
             for run in runs]
    return list(dict.fromkeys([*whole, *spelled]))


def _year(found: str) -> int:
    """A date's year of four digits, or of two ("19" is 2019, "87" is 1987)."""
    year = int(found)
    return year if len(found) == 4 else 2000 + year if year < 70 else 1900 + year


type _Day = tuple[int | None, int, int]
"""A day by its year (None when a date gives none), month and day."""


def _days(match: re.Match[str]) -> frozenset[_Day]:
    """The days a `WRITTEN_DAY` match may be: one, or two for numbers alone with no year
    first ("3/11/2015" is 3 November or 11 March)."""
    groups = match.groupdict()
    found: list[_Day] = []
    if groups["y1"] is not None:
        found.append((int(groups["y1"]), int(groups["m1"]), int(groups["d1"])))
    elif groups["a2"] is not None:
        first, second, year = int(groups["a2"]), int(groups["b2"]), _year(groups["y2"])
        found += [(year, first, second), (year, second, first)]
    elif groups["m4"] is not None:
        found.append((None if groups["y4"] is None else int(groups["y4"]), int(groups["m4"]),
                      int(groups["d4"])))
    else:
        month = groups["m5"] or groups["m6"]
        day = groups["d5"] or groups["d6"]
        year = groups["y5"] or groups["y6"]
        found.append((None if year is None else int(year),
                      _MONTHS.index(month[:3].casefold()) + 1, int(day)))
    return frozenset((year, month, day) for year, month, day in found
                     if 1 <= month <= 12 and 1 <= day <= 31)


def _dated(text: str) -> list[tuple[str, frozenset[_Day]]]:
    """The dates of a day a text gives, each as written with the days it may be."""
    return [(match.group().strip(" .,"), days) for match in WRITTEN_DAY.finditer(text)
            if (days := _days(match))]


def _same_day(first: Collection[_Day], second: Collection[_Day]) -> bool:
    """Whether two dates may be one day: the same month and day, and the same year where both
    give one ("3 November" is "3/11/2015"; "12 June 2018" is not "12 June 2019")."""
    return any(one[1:] == other[1:] and (one[0] is None or other[0] is None or one == other)
               for one in first for other in second)


def _han_sum(numerals: str) -> int:
    """The number Han numerals of thousands or ten thousands tell ("two ten-thousand five" is
    25000: a digit after a unit is that unit's tenth)."""
    total = section = number = 0
    unit = 1
    for char in numerals:
        if char in _HAN_DIGITS:
            number = _HAN_DIGITS[char]
        elif char in _HAN_UNITS:
            unit = _HAN_UNITS[char]
            section += (number or 1) * unit
            number = 0
        else:
            unit = 10000
            total += (section + number) * unit
            section = number = 0
    if number and unit >= 100:
        number *= unit // 10
    return total + section + number


type _Sum = tuple[Decimal, str | None]
"""An amount of money by its value and the currency it names (None when it names none)."""


def currency_anchors(text: str) -> Iterator[tuple[str, int, int]]:
    """Known currency names and signs in existing precedence order and source coordinates."""
    for name, sign in _CURRENCIES:
        for match in sign.finditer(text):
            yield name, match.start(), match.end()


def sum_ranges(text: str) -> list[tuple[int, int]]:
    """Where a text gives an amount of money, with its currency (`_SUMS`)."""
    return [match.span() for pattern in _SUMS for match in pattern.finditer(text)]


def _sums(text: str) -> list[tuple[str, _Sum]]:
    """The amounts of money a text gives (`_SUMS`, `_HAN_SUM`), each as written with its
    value and currency ("\u00a352,000" and "52000 pounds" are 52000 pounds, "\u20ac3.2k" is 3200
    euros, the Han "2.5 ten thousand" is 25000 of no currency named)."""
    found: list[tuple[str, _Sum]] = []
    for pattern in _SUMS:
        for match in pattern.finditer(text):
            value = Decimal(match["figure"].replace(",", ""))
            scale = (match["scale"] or "").casefold()
            value *= {"k": 1000, "m": 1000000, "\u4e07": 10000}.get(scale, 1)
            form = match.group().strip()
            found.append((form, (value, next(
                (name for name, _, _ in currency_anchors(form)), None))))
    found += [(match.group(), (Decimal(_han_sum(match.group())), None))
              for match in _HAN_SUM.finditer(text)]
    return found


def _same_sum(first: _Sum, second: _Sum) -> bool:
    """Whether two amounts may be one sum: the same value, and the same currency where both
    name one ("52000 pounds" is "\u00a352,000"; "$1,200" is not "1200 euros")."""
    return first[0] == second[0] and (
        first[1] is None or second[1] is None or first[1] == second[1])


@privacy_epoch.memo(maxsize=4096)
def date_or_amount(value: str) -> bool:
    """Whether a value is a date of a day or an amount of money as a text writes it whole
    (`_dated`, `_sums`): a text shows it in another written form of the same day or amount
    too (`_figure_shown`)."""
    return any(form == value.strip() for form, _ in _dated(value)) or any(
        form == value.strip() for form, _ in _sums(value))


def _figure_shown(value: str, text: str) -> bool:
    """Whether ``text`` shows a date or an amount ``value``: a date of the same day, written
    in digits with its year or its month's name (`_same_day`: "3 November 2015" for
    "3/11/2015"), or an amount of the same sum, given as an amount (`_sums`, `_same_sum`:
    "52000 pounds" for "\u00a352,000"). A number alone is neither ("24/7", "in 2000")."""
    days = [found for form, found in _dated(value) if form == value.strip()]
    if days:
        return any(_same_day(days[0], found) for _, found in _dated(text))
    amounts = [found for form, found in _sums(value) if form == value.strip()]
    return bool(amounts) and any(_same_sum(amounts[0], found) for _, found in _sums(text))


def _held(text: str, codes: Sequence[str], runs: Sequence[str]) -> list[str]:
    """Each code, with the capitalized word that heads it ("Flat 4471"), or the capitalized
    run that holds it ("KX19 RTA" for "KX19")."""
    heads = _heads(text, codes)
    return list(dict.fromkeys(
        f"{heads[code]} {code}" if code in heads
        else next((run for run in runs if run != code and token_contained(code, run)
                   and not _SHORT_CAPITALS.fullmatch(run)), code)
        for code in codes))


def _lettered(text: str) -> list[str]:
    """The Latin words of three letters or more a text may give as a value of their own: every
    one of a text that holds Han characters, else those inside one of its codes or addresses
    ("songbai" of an address at the songbai domain), never a plain word ("grace")."""
    words = _LATIN_WORD.findall(text)
    if _HAN.search(text):
        return words
    held = [*_codes(text), *_ADDRESS.findall(text)]
    return [word for word in words if any(token_contained(word, code) for code in held)]


def value_candidates(text: str) -> list[str]:
    """Every value a text may give: its capitalized Latin runs and Han runs, each without the
    title it opens with; its codes (`is_code`) with the capital letters a short number opens
    with, the capitalized word that heads one or the capitalized run that holds one (`_held`:
    "Flat 4471", "KX19 RTA"); its e-mail addresses; the Latin words it may give as values
    of their own (`_lettered`); and its dates and amounts as written (`_dated`, `_sums`)."""
    runs = _runs(text)
    return list(dict.fromkeys([*runs, *_held(text, _codes(text), runs), *_lettered(text),
                               *(form for form, _ in _dated(text)),
                               *(form for form, _ in _sums(text))]))


_ASK_VERB_DONE: Final = re.compile(
    "\\W*(?:\u8bf7|\u9ebb\u70e6\u4f60?)?\u4f60?(?:\u5e2e\u6211)?[\u5fd8\u5220]\u4e86")
"""A Han request's opening verb of forgetting with its "le" ("help me forget"): its object
follows it, so a clause of the user's own does not begin there."""


_LONG_SPACE: Final = re.compile(r"(\s\s)\s+")
"""A run of three spaces or more, its first two kept (`told_after`)."""


def has_separate_clause(words: str) -> bool:
    """A retained instruction can begin the message or follow a salutation."""
    return _NEW_CLAUSE.search(", " + words) is not None


def told_after(request: str) -> int | None:
    """Where a clause telling something new begins after a request's ask (`_NEW_CLAUSE`): at
    the comma of "Forget Ironworks, I train at Peak Fitness now.", at the dash of "Forget my
    ex \u2014 I'm with Sam now.", before "before" in "Delete my old email before I give you the
    new one."; never right after a Han request's opening verb (`_ASK_VERB_DONE`: the Han
    "help me forget my birthday, ..." asks the birthday); None when the request tells nothing
    after its ask. A run of three spaces or more is read as its first two (`_LONG_SPACE`):
    `_NEW_CLAUSE` asks one space or more, or exactly one, and begins where a run begins, so
    the clause found is the same, read in one pass."""
    short = _LONG_SPACE.sub(r"\1", request)
    starts: list[int] = []
    at = 0
    for found in _LONG_SPACE.finditer(request):
        starts.extend(range(at, found.start() + 2))
        at = found.end()
    starts.extend(range(at, len(request) + 1))
    for found in _NEW_CLAUSE.finditer(short):
        if not short[:found.start()].strip():
            return None
        if _ASK_VERB_DONE.fullmatch(short[:found.start()]) is None:
            return starts[found.start()]
    return None


def late_ask(sentence: str) -> tuple[int, int] | None:
    """Where the ask lies in a sentence that tells something first and asks to forget after it
    (`_LATE_ASK`): "forget Tamsworth" of "I moved from Tamsworth to Kilbrae, forget
    Tamsworth", up to what it tells after it (`told_after`). None for a sentence that opens
    with its ask, or makes no such ask."""
    if _ASK.match(sentence) is not None:
        return None
    found = _late_ask_at(sentence)
    if found is None:
        return None
    start = found.end()
    end = told_after(sentence[start:])
    return start, len(sentence) if end is None else start + end


def ask_clause(request: str) -> str:
    """A request's ask: its words before a clause that tells something new (`told_after`):
    "Forget Ironworks" of "Forget Ironworks, I train at Peak Fitness now.", "Delete my old
    work email ..." of "... and keep the new one, ...". The request itself when it tells
    nothing after its ask. An ask after what a request tells first is read from its asking
    word (`late_ask`): "forget Tamsworth" of "I moved from Tamsworth to Kilbrae, forget
    Tamsworth"."""
    span = late_ask(request)
    if span is not None:
        return request[span[0]:span[1]]
    end = told_after(request)
    return request if end is None else request[:end]


def without_ask(request: str) -> str:
    """Remove just the opening request verb and its polite lead, retaining all qualifiers."""
    return _ASK.sub("", request, count=1)


def asked_fact(request: str) -> str:
    """What a request asks to forget, without its command: "I only drink oolong tea" of
    "Please forget that I only drink oolong tea." """
    return _FACT_LEAD.sub("", without_ask(ask_clause(request)), count=1).strip(" .\u3002")


def field_words(asked: str) -> str:
    """What asks for a detail names it by, without the question word: "I paid" of "what I
    paid"."""
    return _DETAIL_ASK.sub("", asked, count=1)


def states_fact(request: str) -> bool:
    """Whether a request's ask (`ask_clause`) states a fact ("forget that I sing in a choir",
    the Han "forget that I work at ..."), not only the thing it asks to forget ("forget the
    Halberd Choir", "forget my old flight BA 2250", "Forget my old flat at 14 Rowan Terrace"
    of "..., I live at 9 Elm Close now.")."""
    body = without_ask(ask_clause(request))
    return bool(_FACT_EN.search(body) or _FACT_HAN.search(body))


def _named(request: str, value: str) -> bool:
    """Whether a request names a run as the thing it asks to forget: it shows the run whole,
    not as where something is ("in Leeds", the town after a street address: "London" of "22
    Baker Street, London") nor as whose thing it asks ("Leo's school")."""
    if not token_contained(value, request):
        return False
    escaped = r"\s+".join(re.escape(part) for part in value.split())
    return re.search(_PLACE_BEFORE + escaped, request, re.IGNORECASE) is None and re.search(
        escaped + r"['\u2019]s\b", request, re.IGNORECASE) is None and re.search(
        _TOWN_OF + escaped, request) is None


def _brand(request: str, value: str) -> bool:
    """Whether a request gives a capitalized Latin run as what a value it asks belongs to: a
    word naming a kind of value (`_VALUE_KINDS`) follows the run, two words or fewer apart
    ("Netflix" of "forget my Netflix password", "British Airways" of "forget my British
    Airways booking code"), as "Leo" of "Leo's school" is whose thing it asks."""
    if _HAN.search(value) or not value[:1].isupper():
        return False
    escaped = r"\s+".join(re.escape(part) for part in value.split())
    between = r"(?![\w'\u2019-])(?:\s+[\w'\u2019-]+){0,2}?\s+"
    return re.search(rf"{escaped}{between}{_VALUE_KINDS}s?\b", request,
                     re.IGNORECASE) is not None


def _local_part(word: str, address: str) -> bool:
    """Whether a word is all of an e-mail address's local part, the text before it aside
    ("liyan" of "liyan@example.com" and of the Han "my mailbox is liyan@example.com"): never
    a word of its domain ("songbai", "gmail"). The part is matched only from where it starts, so a
    long one is read in one pass."""
    local = re.search(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*$", address.partition("@")[0])
    return local is not None and word.casefold() == local.group().casefold()


def asked_characters(request: str) -> frozenset[str]:
    """The things a Han request names with one character each ("梨" of "忘掉梨。", "猫" and "狗"
    of "把猫和狗忘掉吧"). What only points at something ("忘掉这事") names none."""
    found = _HAN_OBJECT.match(request)
    value = (found["moved"] or found["object"] or "").strip() if found else ""
    return frozenset() if value.startswith(("这", "那")) else lone_characters(value)


def _han_object(request: str) -> str | None:
    """The object of a Han request when it is one name ("forget X", "X ... forget"), not the
    user's own thing ("my old phone number") or a time."""
    found = _HAN_OBJECT.match(request)
    if found is None:
        return None
    value = (found["moved"] or found["object"] or "").strip()
    return value if 2 <= len(value) <= 16 and _HAN_OWN.search(value) is None else None


_NAMED_PERSON: Final = re.compile(r"A (?:person|man|woman) is (?:also )?(?:named|called) (.+)\.")
_TIED_PERSON: Final = re.compile(
    r"The user['\u2019]s (?:(?:former|previous|old|new|current) )?(?P<tie>[a-z]+) (?:is|was) "
    r"(?:named |called )?(?P<name>[^,.;]{1,48})\.")
"""A statement of the person who holds a tie of the user's ("The user's supervisor is ...")."""


def _people(texts: Sequence[str]) -> set[str]:
    """The names the texts tie to someone of the user's ("Tobias" of "Tobias is the user's
    flatmate.", `tied_name`; the name a tie of `TIES` holds, "The user's supervisor is ...")
    or give a person ("A person is named Tobias.")."""
    found = {tied[1] for text in texts if (tied := tied_name(text)) is not None}
    found |= {match["name"].strip() for text in texts
              if (match := _TIED_PERSON.fullmatch(text.strip())) is not None
              and match["tie"] in _KIN}
    return found | {match[1].strip() for text in texts
                    if (match := _NAMED_PERSON.fullmatch(text.strip())) is not None}


def _about(value: str, text: str) -> bool:
    """Whether a statement is about a value: it opens with it, a title aside ("Prof. Hartigan
    retired." of "Hartigan")."""
    escaped = r"\s+".join(re.escape(part) for part in value.split())
    return re.match(rf"\W*(?:{_TITLE.pattern}\s+)?{escaped}(?![\w-])", text) is not None


def _own_name(run: str) -> bool:
    """Whether a run may be a name of its own: no title alone, the user, a day, a month, a tie
    or kind word, or a short capital word."""
    folded = run.casefold()
    return not (folded in _NOT_VALUES or folded.removesuffix("s") in _WHEN or run in _KIN
                or folded in _KIN or kind_word(run) or _SHORT_CAPITALS.fullmatch(run))


def _places(statement: str) -> list[str]:
    """The places a statement gives after "in", "at", "from", "to" or "near" ("Brackenmoor"
    of "The user used to live in Brackenmoor.")."""
    return [run for run in _runs(statement) if run.casefold() not in _NOT_VALUES
            and run.casefold().removesuffix("s") not in _WHEN and re.search(
                _LOCATED + r"\s+".join(re.escape(part) for part in run.split()), statement,
                re.IGNORECASE)]


def request_values(request: str, taken: Sequence[str], *, statements: Sequence[str] = (),
                   kept: Sequence[str] = (), addresses: Sequence[str] = ()) -> list[str]:
    """The values of the ``taken`` texts that the user's ``request`` names (`value_candidates`).

    Only the request's ask is read (`ask_clause`): what it tells after it is new ("Forget my
    old number 07700 900417, my new number is 07700 900552." names the old number alone). A
    code or an e-mail address counts when the ask shows it in one of its forms, a date of a
    day or an amount of money when the ask gives the same day or sum (`_same_day`,
    `_same_sum`: "3 November 2015" of "forget my son's birthday 3/11/2015"); a year only
    when it is all the ask names ("forget 2019"), never the time of a fact or a thing ("forget
    that I moved to Leeds in 2019", "forget my 2019 Golf"), the year of a date or a month
    ("4 March 2016", "June 2019") nor a month with its year. A name (a capitalized Latin run or
    a Han run) counts when the request asks to forget that thing, not a fact (`states_fact`)
    nor a detail of it (`_DETAIL_ASK`: "forget where Pavel lives" asks no name of Pavel's),
    and shows it whole, not as where something is ("in Leeds"); a day, a month, the user, a
    tie or kind word ("sister", "PIN") is none (`_own_name`), nor is a capitalized run given
    only as what a value it asks belongs to (`_brand`: "Netflix" of "forget my Netflix
    password"). A Latin word counts in a Han request that shows it whole where it is all of an
    e-mail address's local part (`_local_part`: "liyan" of a Han request to forget the liyan
    mailbox at liyan@example.com), never a word of its domain ("songbai", "gmail"). A Han
    request whose object is one name names it where a taken text shows it. Of the
    ``statements`` (what the forget takes for its own value: its targets' statements and the
    parts of its sentences that give a value as replaced or ended), a request asking where the
    user lives or lived names the places they give (`_places`), and a request for a former
    thing of the user's by its kind ("my former employer") the names they give that are not
    where they hold. Of these two, a value a ``kept`` text gives as the setting of another
    fact (not about it, `_about`) counts only when it is a person's name (`_people`): that
    fact may share it. A value inside a longer one asked is not asked on its own."""
    request = ask_clause(request)
    fact = states_fact(request)
    named = _NAME_ASKED.search(request) is not None
    body = without_ask(request)
    detail = _DETAIL_ASK.match(body) is not None
    han = _HAN.search(request) is not None
    words = {word.casefold() for word in _LATIN_WORD.findall(request)} if han else set[str]()
    days = [found for _, found in _dated(request)]
    amounts = [found for _, found in _sums(request)]
    found: list[str] = []
    brands: list[str] = []
    for text in taken:
        codes = _codes(text)
        dated = dict(_dated(text))
        summed = dict(_sums(text))
        for value in value_candidates(text):
            folded = value.casefold()
            if MONTH_YEAR.fullmatch(value):
                # A month's or a season's year is a time other facts share, as a year is.
                continue
            if value in dated:
                if any(_same_day(dated[value], day) for day in days):
                    found.append(value)
                continue
            if value in summed:
                if any(_same_sum(summed[value], amount) for amount in amounts):
                    found.append(value)
                continue
            if value in codes:
                if code_shown(value, request) and (not any(
                        year_at(request, *year.span())
                        for year in re.finditer(re.escape(value), request))
                        or _asks_year(request, value)):
                    found.append(value)
                continue
            if any(token_contained(code, value) for code in codes):
                # A run that holds a code ("KX19 RTA") is asked whole or not at all.
                if token_contained(value, request):
                    found.append(value)
                continue
            if folded in words:
                # A Latin word of a Han request names an address by its local part.
                if any(token_contained(value, address) and _local_part(value, address)
                       for address in _ADDRESS.findall(text)):
                    found.append(value)
                continue
            if (fact or named or detail or not (value[:1].isupper() or _HAN.search(value))
                    or not _own_name(value)):
                continue
            if _named(request, value):
                found.append(value)
                if _brand(request, value):
                    brands.append(value)
    if han and not named and (one := _han_object(request)) is not None and one not in _KIN and any(
            one in text for text in taken):
        found.append(one)
    # So does one that an address the scope holds shows as its local part, whatever the
    # forget takes.
    found += [word for word in _LATIN_WORD.findall(request) if han and any(
        token_contained(word, address) and _local_part(word, address) for text in addresses
        for address in _ADDRESS.findall(text))]
    owned: list[str] = []
    if _WHERE_OWN.search(request):
        owned += [place for statement in statements for place in _places(statement)]
    if _OLD_THING.search(request) and not fact and not named:
        owned += [run for statement in statements for run in _runs(statement)
                  if _own_name(run) and not re.search(
                      _HELD_AT + r"\s+".join(re.escape(part) for part in run.split()),
                      statement, re.IGNORECASE)]
    # What a kept memory gives as the setting of another fact is that fact's too ("Ashby" of
    # "The user lives at 12 Elm Road, Ashby."); a kept memory about the value itself, or
    # naming a person's name, still tells of it ("Tobias moved out.").
    people = _people([*statements, *taken])
    found += [value for value in owned if value in people or not any(
        value_shown(value, text) and not _about(value, text) for text in kept)]
    unique = list(dict.fromkeys(found))
    values = [value for value in unique if not any(
        other != value and token_contained(value, other) for other in unique)]
    # A name given only as what an asked value belongs to is not asked, unless another rule
    # asks it.
    values = [value for value in values if found.count(value) != brands.count(value)]
    # An organisation's or a place's name is told without the word it ends with too, a Han
    # one of three characters or more (two may be any word).
    return list(dict.fromkeys([*values, *(part for value in values
                                          if (part := named_part(value)) != value
                                          and len(part) > (2 if _HAN.search(part) else 1)
                                          and _own_name(part))]))


def reads_kept(request: str) -> bool:
    """Whether `request_values` reads the scope's memories (its ``kept`` and ``addresses``)
    for a request: one asking where the user lives or lived, or a former thing of theirs by
    its kind, or a Han request."""
    ask = ask_clause(request)
    return bool(_WHERE_OWN.search(ask) or _OLD_THING.search(ask) or _HAN.search(ask))


def _asks_year(request: str, value: str) -> bool:
    """Whether a request's ask names a year as all it asks to forget ("forget 2019", "forget
    the year 2019")."""
    body = without_ask(request)
    return re.fullmatch(r"\W*(?:the\s+)?(?:year\s+)?" + re.escape(value) + "(?:\u5e74)?\\W*",
                        body, re.IGNORECASE) is not None


def _calendar(date: re.Match[str]) -> bool:
    """Whether a date's numbers could be one: a month of 1 to 12 and a day of 1 to 31, in
    either order when no year leads ("12-07", "2019-08-27"; never the "30-91-57" of a code)."""
    if date["year"] is not None:
        return 1 <= int(date["month"]) <= 12 and 1 <= int(date["day"]) <= 31
    first, second = int(date["first"]), int(date["second"])
    return any(1 <= month <= 12 and 1 <= day <= 31
               for month, day in ((first, second), (second, first)))


def _incidental(code: str, text: str, *, amounts: bool = True) -> bool:
    """Whether a number a text gives is no value of its own there (`year_at`: a year, "in
    2019", "a 2019 Golf", "June 2019", the year of "4 March 2016"; the numbers of a date that
    could be one, "2019-08-27"; an ordinal, "the 23rd floor"; with ``amounts``, an amount of
    money or a measure, "$4500", "1200 euros", "10000 steps"): other facts share these. A code
    with letters never is one, nor a number glued to letters ("leo_1990"), nor one a code or
    PIN gives ("The user's door code is 1930.")."""
    key = _key(code)
    if _ORDINAL.fullmatch(key):
        return True
    if not key.isdigit():
        return False
    for found in re.finditer(re.escape(code), text):
        start, end = found.span()
        if re.match(r"[A-Za-z_]", text[start - 1:start] if start else "") or re.match(
                r"[A-Za-z_]", text[end:end + 1]):
            continue
        if year_at(text, start, end) or any(
                date.start() <= start and end <= date.end() and _calendar(date)
                for date in _DATE.finditer(text)):
            return True
        if amounts and (_AMOUNT_BEFORE.search(text[:start]) is not None
                        or _AMOUNT_AFTER.match(text, end) is not None):
            return True
    return False


def taken_codes(texts: Sequence[tuple[str, Iterable[str], TakenKind]]) -> list[str]:
    """The codes and e-mail addresses of what a forget takes, each as `value_candidates` gives
    it. Each text comes with its parts that give a value as replaced or ended (its contrasts
    and ended parts) and its kind: the codes of those parts count for every kind; a text that
    gives none gives every code of its own when it is the statement of a memory the forget
    takes for its own value (``statement``), the code a sentence gives when it gives one alone
    (``sentence``: it may tell other numbers beside), and none when it is a memory taken
    whole for the user's words (``bundle``: its own values are not forgotten). A number
    given as a year or a date is no value of its own anywhere, nor is an amount a text gives
    as its own (`_incidental`): "The user ran the Berlin Marathon in 2019." gives none, "The
    user's door code is 1930." gives "1930". A code inside a longer one found is not one of
    its own."""
    found: list[str] = []
    for text, parts, kind in texts:
        runs = _runs(text)
        given = [part for part in parts if part.strip() and part in text]
        if given:
            found += _held(text, [code for part in given for code in _codes(part)
                                  if not _incidental(code, part, amounts=False)], runs)
            continue
        codes = _held(text, [code for code in _codes(text) if not _incidental(code, text)],
                      runs)
        if kind == "statement" or (kind == "sentence" and len(codes) == 1):
            found += codes
    unique = list(dict.fromkeys(found))
    return [code for code in unique if not any(
        other != code and token_contained(code, other) for other in unique)]


_SEPARATOR: Final = "[\\s\\-\u00b7\u2022]?"
"""What a code's characters may be written apart with: one space, hyphen or dot."""


def _glued(value: str, text: str) -> bool:
    """Whether ``text`` shows a code of letters and digits however it groups its characters
    ("KX19BHT" and "KX19 BHT", a hyphen between its letters and digits too), or, eight
    characters or more of it, as the start or the end of a longer run where letters meet
    digits (the bank code "GB29 NWBK" and the account "6016 1331 9268 19" of
    "GB29NWBK60161331926819")."""
    key = _key(value)
    if len(key) < 4 or not re.fullmatch(r"[0-9a-z]+", key):
        return False
    if any(char.isalpha() for char in key) and re.search(
            r"(?<![0-9A-Za-z])" + _SEPARATOR.join(re.escape(char) for char in key)
            + r"(?![0-9A-Za-z])", text, re.IGNORECASE):
        return True
    if len(key) < 8:
        return False
    for run in re.findall(r"[0-9A-Za-z]+", text):
        folded = run.casefold()
        if len(folded) <= len(key):
            continue
        if folded.startswith(key) and key[-1].isalpha() != folded[len(key)].isalpha():
            return True
        if folded.endswith(key) and key[0].isalpha() != folded[-len(key) - 1].isalpha():
            return True
    return False


def code_shown(value: str, text: str) -> bool:
    """Whether ``text`` shows a code in one of its forms (`code_spans`: a date's numbers are a
    date's alone; `_glued`: a code with letters however its characters are grouped), but not
    as a number with other capital letters before it ("AF 2250" for "2250"; a Chinese plate's
    province letter is none: "\u6caaA 5K921" shows "5K921"), nor as the last digits of a
    longer number written as one run without a trunk zero ("2840916" for "52840916")."""
    if "@" in value:
        return value.casefold() in text.casefold()
    if _glued(value, text):
        return True
    want = _key(value)
    lettered = value.strip()[:1].isalpha()
    for start, end in code_spans(value, text):
        before = re.search(r"(?<![0-9A-Za-z])([A-Z]{1,3})\s?$", text[:start])
        if not lettered and before is not None and before[1] not in _KIND_CAPITALS and not (
                len(before[1]) == 1 and _HAN.match(text[before.start(1) - 1:before.start(1)])):
            continue
        form = text[start:end]
        key = _key(form)
        if key.isdigit() and want.isdigit() and len(key) != len(want):
            shorter = min(key, want, key=len)
            glued = (form if shorter == key else value).strip()
            if not shorter.startswith("0") and len(shorter) < 9 and _key(glued) == glued:
                continue
        return True
    return False


def in_longer_name(text: str, start: int, end: int) -> bool:
    """Whether the word at ``text[start:end]`` is part of a longer name: another capitalized
    word right before it that is no title or sentence opener ("Ada" of "Ada Okonkwo"; not
    "Prof." of "Prof. Hartigan" nor "When" of "When Hartigan retired"), or one right after it
    ("Hartigan Building")."""
    before = _NAME_BEFORE.search(text[:start])
    if before is not None:
        word = before["word"].casefold()
        if word not in _TITLES and word not in _OPENERS and not _TITLE.fullmatch(
                before["word"] + before["dot"]):
            return True
    return re.match(rf"[ \t]+[{_UPPER}][a-z]", text[end:]) is not None


def _whole(value: str, text: str) -> list[re.Match[str]]:
    """Where ``text`` shows a capitalized Latin ``value`` as whole words as written (an
    apostrophe either way: "O\u2019Neill" for "O'Neill"), a value of one word only where it
    stands alone, not inside a longer name (`in_longer_name`)."""
    body = re.sub("['\u2019]", "['\u2019]", r"\s+".join(re.escape(part) for part in value.split()))
    return [found for found in re.finditer(
        rf"(?<![\w'\u2019]){body}(?!\w)(?!['\u2019][{_UPPER}])", text)
            if len(value.split()) > 1 or not in_longer_name(text, *found.span())]


def value_shown(value: str, text: str) -> bool:
    """Whether ``text`` shows ``value``: a date of a day or an amount of money as
    `_figure_shown` reads it ("3 November 2015" for "3/11/2015", "52000 pounds" for "\u00a352,000");
    a code or an e-mail address as `code_shown` reads it
    (one with letters too: "KX19 BHT", "MX 55210"); a capitalized Latin value as whole words
    as written in a mostly Latin text, one word only where it stands alone ("Okonkwo" of
    "Okonkwo called", not of "Ada Okonkwo called", `_whole`), in any case in any other text;
    any other value as whole words in any case, a Han one by its characters."""
    if date_or_amount(value):
        return _figure_shown(value, text)
    if "@" in value or _is_code(value):
        return code_shown(value, text)
    if re.fullmatch(r"[0-9A-Za-z]+(?:[\s\-\u00b7\u2022][0-9A-Za-z]+)*", value.strip()) and any(
            char.isdigit() for char in value) and _glued(value, text):
        return True
    if not token_contained(value, text):
        return False
    if _HAN.search(value) or not value[:1].isupper() or _HAN.search(text):
        return True
    return bool(_whole(value, text))


def part_shown(part: str, text: str) -> bool:
    """Whether ``text`` shows a name told without the word that ends it ("Wrenfield" of
    "Wrenfield Cafe", `forget_reword.named_part`) as that name: where `value_shown` reads it,
    but never as a place ("lives in Wrenfield", "drove to Wrenfield"), where a town of that
    name stands."""
    if _HAN.search(part) or not part[:1].isupper() or _HAN.search(text):
        return value_shown(part, text)
    return any(_PLACE_WORD.search(text[:found.start()]) is None
               for found in _whole(part, text))


def fact_names(request: str, taken: Sequence[str]) -> list[str]:
    """The names a request that states a fact (`states_fact`) gives in its ask, whole, that a
    ``taken`` text gives too (`value_candidates`): a capitalized Latin run or a Han run, a place
    too ("Leeds" of "forget that I lived in Leeds"), but a day, a month, the user, a tie or a
    kind word (`_own_name`). None for any other request: its names are `request_values`'.
    Another fact may share them, so the confirmation reads them only in a memory the forget
    hides and in a text that states the fact of the user again (`restates_fact`)."""
    ask = ask_clause(request)
    if not states_fact(ask):
        return []
    found: list[str] = []
    for text in taken:
        codes = _codes(text)
        found += [value for value in value_candidates(text)
                  if value not in codes and (value[:1].isupper() or _HAN.search(value))
                  and _own_name(value) and not date_or_amount(value)
                  and token_contained(value, ask)]
    unique = list(dict.fromkeys(found))
    return [value for value in unique if not any(
        other != value and token_contained(value, other) for other in unique)]


def verb_stem(word: str) -> str:
    """A verb's stem, one for each of its forms: "work" of "worked", "live" of "lives" and
    "living", "study" of "studied", "go" of "went" (`_IRREGULAR`)."""
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if len(word) > 4 and word.endswith(("ies", "ied")):
        return word[:-3] + "y"
    for ending in ("ing", "ed"):
        if len(word) > len(ending) + 1 and word.endswith(ending) and not word.endswith("eed"):
            stem = word[:-len(ending)]
            if not re.search("[aeiouy]", stem):
                return word
            if len(stem) > 2 and stem[-1] == stem[-2] and stem[-1] not in "lsfz":
                return stem[:-1]
            if stem[-1] in "vzc" or len(stem) <= 2 or _SHORT_STEM.fullmatch(stem):
                return stem + "e"
            return stem
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _subject_verb(text: str, subject: re.Pattern[str]) -> str | None:
    """The stem (`verb_stem`) of the verb a text gives its opening ``subject``, past the words
    that carry its tense and the words between ("no longer", "used to"): "be" or "have" when
    one of them is the verb ("is an analyst", "has a dog"); None when the text opens with
    another subject."""
    match = subject.match(text)
    if match is None:
        return None
    return predicate_verb(text[match.end():])


_DERIVED_ADVERB: Final = re.compile(
    r"[^aeiouy]*[aeiouy][a-z]*(?:al|ant|ate|ed|ent|ful|ing|ive|less|ous)ly")
"""An English stem with both adjective and adverb endings. The last ending alone fits names."""


def action_modifier(word: str, *, derived: bool = True) -> bool:
    """A folded word between a subject and its action, or before an action on its own."""
    return word in _MODIFIERS or derived and _DERIVED_ADVERB.fullmatch(word) is not None


def predicate_verb(predicate: str, *, active: bool = False) -> str | None:
    """The verb after a subject. A passive subject does not establish the actor."""
    words = re.findall(r"[a-z]+", predicate.casefold())[:10]
    passive = False
    helper: str | None = None
    index = 0
    while index < len(words):
        word = words[index]
        if word == "used" and words[index + 1:index + 2] == ["to"]:
            index += 2
            continue
        if action_modifier(word, derived=active):
            index += 1
            continue
        if word in _AUXILIARIES:
            passive = _AUXILIARIES[word] == "be"
            helper = helper or _AUXILIARIES[word]
            index += 1
            continue
        if active and passive and not word.endswith("ing"):
            return None
        if helper in ("be", "have") and not (
                word.endswith(("ing", "ed", "en")) or word in _PARTICIPLES):
            return helper
        return verb_stem(word)
    return helper if helper in ("be", "have") else None


def completed_subject(words: Sequence[str], verb: str) -> str | None:
    """The last subject word before a completed action, past modifiers and perfect tense."""
    if len(words) < 2 or any(_AUXILIARIES.get(w.casefold()) == "modal" for w in words):
        return None
    action = words[-1].casefold()
    if verb_stem(action) != verb or not (action.endswith("ed") or action in _PARTICIPLES):
        return None
    for subject in reversed(words[:-1]):
        word = subject.casefold()
        if not action_modifier(word) and _AUXILIARIES.get(word) != "have":
            return subject
    return None


def fact_verbs(request: str) -> list[str]:
    """The stem of the verb a request stating a fact of the user's own gives them (`verb_stem`:
    "work" of "forget that I worked at Northwind", "live" of "Forget that I used to live in
    Leeds."); none for any other request."""
    ask = ask_clause(request)
    if not states_fact(ask):
        return []
    body = _FACT_LEAD.sub("", without_ask(ask), count=1)
    verb = _subject_verb(body, _OWN_SUBJECT)
    return [] if verb is None else [verb]


def bare_fact(request: str) -> bool:
    """Whether a request states a fact of the user's own by its verb and its names alone
    (`_BARE_FACT`: "forget that I worked at Northwind"): then every fact of the user with that
    verb and a name of it is the one asked (`restates_fact`). A request that adds a time, a
    role or anything else ("forget that I lived in Shanghai as a kid") asks one such fact
    among others ("The user lives in Shanghai.")."""
    ask = ask_clause(request)
    if not states_fact(ask):
        return False
    body = _FACT_LEAD.sub("", without_ask(ask), count=1)
    return _BARE_FACT.fullmatch(body) is not None


def opens_user_predicate(text: str, auxiliary: str, word: str) -> bool:
    """Whether the same auxiliary and predicate follow the user as subject."""
    subject = _USER_SUBJECT.match(text)
    return bool(subject and auxiliary in _AUXILIARIES
                and token_seq(text[subject.end():])[:2] == [auxiliary, word])


def user_verb(text: str) -> str | None:
    """The stem of the verb a text gives the user when it opens with them, as a memory states
    them ("The user works at ...") or as they tell of themself ("I worked at ...", "I'm
    moving ..."): None when it opens with anyone else ("The user's sister lives ...")."""
    return _subject_verb(text, _USER_SUBJECT)


OLD_EN: Final = "old|former|previous|earlier|prior|past"
OLD_ZH: Final = "以前|之前|原来|过去|旧|上一"
"""The words that call a thing of the user's an old one, in a request and in a statement."""
_CALLED_OLD: Final = re.compile(
    rf"\b(?:user['\u2019]s|my|our)\s+(?:{OLD_EN}|ex)\b|(?:用户|我们?)的?(?:{OLD_ZH})",
    re.IGNORECASE)


def tells_now(statement: str) -> bool:
    """Whether a stated text tells what it says as the case now, by the tense of its main
    clause: "The user's address today is 27 Birch Lane." and "The user lives at 27 Pine Lane
    now, not 14 Oak Street." do; "The user used to live at 14 Elm Street.", "The user no longer
    works at Northwind.", "The user parked in the basement." and one that calls its own thing
    an old one ("The user's old gym is Elm Hall.") do not."""
    clause = re.split(r"[,;]|[.!?](?:\s|$)", statement, maxsplit=1)[0]
    if ended_parts(clause) or _CALLED_OLD.search(clause):
        return False
    words = re.findall(r"[a-z]+(?:['\u2019]s\b)?", clause.casefold())
    for word in words:
        if word in _MODIFIERS:
            continue
        if word in _AUXILIARIES:
            return word not in _PAST
        if word.endswith("ed") or word in _IRREGULAR and not word.endswith(("s", "ing")):
            return False
        if word.endswith("s") and words[:2] == ["the", "user"]:
            return True
    return True


_CLAUSE_CUT: Final = re.compile(
    r"(?:\s*[,;:\uff0c\uff1b\uff1a]\s*|\s+(?:and|but|or|so|while|whereas|which|who|whom|whose"
    r"|although|though|because)\s+)(?!\s*(?:not|rather\s+than|instead\s+of|no\s+longer)\b)",
    re.IGNORECASE)
"""Where the clause of a text's first verb ends: at a comma, or before a word opening another
clause ("and works in London", "which competes with ..."); never before the contrast that
names what the verb's value replaced (", not Maple Avenue")."""


def restates_fact(text: str, verbs: Collection[str], names: Iterable[str]) -> bool:
    """Whether a text states a fact of the user with one of ``verbs`` (`user_verb`) and shows
    one of ``names`` (`value_shown`) in the clause of that verb (`_CLAUSE_CUT`), other than as
    the owner of another thing ("Tom" of "Tom's brother"): "The user works at Northwind as an
    analyst." restates "forget that I worked at Northwind"; "The user's brother works at
    Northwind.", "The user works at Fabrikam, which competes with Northwind." and, for
    "forget that I lived in London", "The user lives in Bristol and works in London." do
    not."""
    verb = user_verb(text)
    if verb is None or verb not in verbs:
        return False
    clause = _CLAUSE_CUT.split(text, maxsplit=1)[0]
    for name in names:
        if not value_shown(name, clause):
            continue
        if _HAN.search(name) or _HAN.search(clause) or not name[:1].isupper():
            return True
        if any(re.match(r"['\u2019]s\b", clause[found.end():]) is None
               for found in _whole(name, clause)):
            return True
    return False


ASKED_VALUE_PURPOSE: Final = "forget-asked-value"
"""The keyed-digest purpose of a value the user's words name (`value_key`)."""
FACT_NAME_PURPOSE: Final = "forget-fact-name"
"""The keyed-digest purpose of a name a request stating a fact gives (`fact_names`)."""
FACT_VERB_PURPOSE: Final = "forget-fact-verb"
"""The keyed-digest purpose of the verb a request stating a fact gives the user
(`fact_verbs`)."""


def value_key(value: str) -> str:
    """The words a keyed digest of an asked value is made of: the value in any case, its
    spaces single."""
    return " ".join(value.casefold().split())
