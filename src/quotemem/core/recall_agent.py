"""The interactive Search profile's ranking rules (``agent-v2``): relevance, forgets, order.

An agent plugin searches its user's memory silently, mid-conversation, often in another
language than the stored statements, and shows every hit to a model that takes it at its
word. The interactive profile (``quotemem bench serve --search-profile interactive``) therefore
ranks by its own rules (`quotemem.core.recall.recall_interactive`); the bench profile ranks byte for
byte as before.

1. **A score is a relevance.** Each candidate's score is `relevance`, in [0, 1): its
   cosine with the query above `DENSE_FLOOR` (scaled by `DENSE_SCALE`), joined with the
   share of the query's rarer words it holds (`coverage`, weighted `LEXICAL_WEIGHT`, taken
   over at least the weight of a word the scope never holds, so a query of common words
   alone moves little). A question asking for a name (`asks_name`) is fully covered by a
   memory giving a name that holds every other word it asks: "What is the name of the
   user's cat?" finds "The user's cat is named Max." before "The user has a cat.", which
   lies nearer it in meaning. It rises with both and depends on nothing but the query, the text
   and the scope's word frequencies, not on the other candidates or ``top_k``. A memory's
   cosine is the better of its statement's and that of a user part it mostly quotes
   (`QUOTE_SHARE` of it, `QUOTE_COVER`), so a Chinese question finds the English statement
   of a fact the user told in Chinese, and the reverse. Nothing below `RELEVANCE_FLOOR`, or below
   `RELATIVE_SHARE` of the best candidate's relevance, stays a candidate (`delivery_floor`), so
   a question the store knows nothing about usually answers no hit; a near topic can still
   pass ("What's my dog's name?" may find the cat). A user part counts `EVIDENCE_FACTOR` of its
   relevance, an assistant part `ASSISTANT_FACTOR`, a ``past`` memory `PAST_FACTOR`, and
   every score is times
   `freshness` (at most `RECENCY_WEIGHT` less for the scope's oldest support). No hit is
   delivered with a score below `RELEVANCE_FLOOR`, including one that joins another hit
   (rules 3 and 6) at that hit's score.
2. **A question is no fact.** A user part that only asks or instructs (`fact_free`: no
   sentence states a fact, as "Where do I live? One sentence, no tools.") is not
   delivered, unless the query asks what the user asked (`asks_own`). "Now I live in
   Suzhou." and "No, my sister is Lin Xue." state facts.
3. **A part brings its memories** (`draw_quoting`). When no memory quoting a delivered user
   part is ``current``, they come at its score with their statuses (and what replaces
   them), and a part whose memories are all ``past`` is not delivered; otherwise a memory
   quoting it comes when it is relevant itself (`RELEVANCE_FLOOR`).
4. **Check raw replies.** An assistant or tool part that echoes a forgotten fact can be
   withheld in interactive Search (``forget_shadowed``). The committed shadow never
   excludes a memory. The readable row determines the statement and its quotable sources.
5. **Statements first.** Every delivered memory precedes every Evidence part
   (`recency_order`); an assistant part is dropped unless the query asks what the
   assistant said. A part the query chose that its memories quote less than
   `COVERED_SHARE` of (`unstated_parts`) is shown whole with the delivered memory
   quoting it and takes no place of its own.
6. **A status from the store.** Each delivered memory's status (`Status`) is read from the
   whole scope by `StandingReader.read`, never from the other hits of the Search; a memory that
   replaces or may replace another goes directly above it when both are delivered.
7. **No near-duplicates** (`collapse`).

The ranking is computed to a fixed depth, the server's largest ``top_k``, and then cut, so
the hits of a smaller ``top_k`` are the first hits of a larger one. Delivered scores never
increase down the list (`non_increasing`).
"""

from __future__ import annotations

import bisect
import math
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_EVEN, Decimal
from itertools import pairwise
from types import MappingProxyType
from typing import Final, Literal

from quotemem.core import privacy_epoch
from quotemem.core.calibration import calibration
from quotemem.core.recall_corpora import sparse_terms
from quotemem.core.statement import (
    CARDINALS,
    keeps_signs,
    own_token,
    token_seq,
    token_spans,
    whole_numbers,
)
from quotemem.core.vector_score import UnitVector, cosine
from quotemem.core.written_names import latin_words, name_words
from quotemem.ingestion.temporal_lexicon import clock_value_spans

SHADOW_PURPOSE: Final = "forget-shadow-term"
"""The keyed-digest purpose of a forget shadow term (``forget_shadow:{s}``)."""

type Status = Literal["current", "past", "possibly_outdated"]
"""Whether a delivered memory still holds, read from the whole scope (`StandingReader.read`).

- ``current``: nothing in the store ends or questions it. A past event that stays true
  ("The user moved from Shanghai to Hangzhou last week") is current: it still happened.
- ``past``: the store says it no longer holds. The Add judge replaced, corrected or
  retracted it (its row is no longer active, or a current memory ``supersedes`` it), or
  it is a state whose validity ended before the query. What replaces it goes directly
  above it: the memories that supersede it and, when the judge linked only an event of the
  change, the newer state memories of its anchor close to it.
- ``possibly_outdated``: a newer live memory ``contradicts`` it (a conflict the Add judge
  saw and left open), unless that memory only adds a value (`AgentHit.adds`); or a newer
  user part that no memory quotes states a change (`states_change`) within
  `CORRECTION_COSINE` of it: the user said it changed, but no memory, so no judgement of
  the judge, holds the change ("更正：我已经从成都搬到深圳了" never extracted). A live memory
  is current and not past: a retracted or replaced memory questions nothing. Only a state
  memory can be outdated this way; an event cannot.

Whether a new value ends an old one depends on the attribute, never on shared words, a
change cue or a close meaning alone: one that holds a single value (where the user lives,
their employer, a favourite) changes, one that holds many (what they like, places visited,
friends, pets) grows. The Add judge reads that from both statements at Add time and records
its relation as structure: ``update``, ``correct`` or ``retract`` is a ``supersedes`` link
(``past``), an open conflict a ``contradicts`` link (``possibly_outdated``), ``independent``
no link (``current``); a user part that a memory quotes was judged through that memory, so
its words question nothing more. A value the user only adds ("我还喜欢爬泰山", "I also have
a dog": `ADDS`) questions nothing, a conflict included.

The status depends on the store at the read pin and the query time only (an ``as_of``
read's instant), never on the other hits of a Search or on ``top_k``.
"""

EVIDENCE_FACTOR: Final = Decimal("0.8")
"""Share of its relevance a user Evidence part keeps, so a statement of the same fact
ranks above the raw words it was drawn from."""
ASSISTANT_FACTOR: Final = Decimal("0.7")
"""Share an assistant Evidence part keeps when the query asks what the assistant said
(`asks_back`); any other query drops assistant parts. Below `EVIDENCE_FACTOR`, so the
user's own words still come first."""
ASKS_BACK: Final = re.compile(
    r"\b(?:did|have) you (?:\w+ )?(?:provide|give|recommend|suggest|mention|tell|list|share"
    r"|say|write|describe|explain|offer)\b"
    r"|你(?:之前|上次|刚才|以前)?(?:推荐|建议|说过|提到|告诉|给过|列过)", re.IGNORECASE)
"""Present-tense and Chinese wording that asks back what the assistant said ("What book did
you recommend?", "你之前推荐过什么书？"), beside the bench's `recalls_assistant`."""
RECENCY_WEIGHT: Final = Decimal("0.05")
"""Freshness prior (`freshness`): a score times ``1 - RECENCY_WEIGHT * (1 - r)``, r the rank
of the hit's newest support among the scope's distinct support commits, scaled to [0, 1]."""
DENSE_FLOOR: Final = Decimal("0.30")
"""Query cosine at or below which a text means nothing to the query (`relevance`). On the
real-tool replay (``qwen3.7-text-embedding``, 1024 dimensions) no unrelated statement of
a question the store cannot answer ("What is my blood type?") reached 0.33."""
DENSE_SCALE: Final = Decimal("0.25")
"""Cosine span over which a text's meaning closes 63% of its distance to a full match
(`relevance`): the replay's true hits lay at cosines 0.43 to 0.75."""
QUOTE_SHARE: Final = Decimal("0.9")
"""Share of a quoted user part's query cosine a memory may take as its own: a part may
state more than the memory, so it counts a little less than the statement."""
QUOTE_COVER: Final = 0.5
"""Share of a user part's bytes a memory must quote to take the part's cosine: a memory
drawn from one clause of a long message ("我叫周以宁，在上海做数据工程师，住在上海静安区")
does not inherit what the other clauses match."""
PAST_FACTOR: Final = Decimal("0.8")
"""Share of its score a ``past`` memory keeps, so what holds now ranks above what held
before."""
LEXICAL_WEIGHT: Final = Decimal("0.5")
"""Weight of the query words a text holds (`coverage`) beside its meaning (`relevance`);
above `RELEVANCE_FLOOR`, so a text holding every query word is delivered on that alone."""
RELEVANCE_FLOOR: Final = Decimal("0.25")
"""Smallest `relevance` a hit is delivered with: a cosine of about 0.37 alone. On the
real-tool replay (115 questions, ``qwen3.7-text-embedding``) every unrelated hit of a
question the store cannot answer ("What is my blood type?", "What is the capital of
Australia?", "我有几个孩子？") lay below 0.17, while true answers to loosely worded
questions ("What's my job?", "我是做什么的？", "What's my name?") lay from 0.25 to 0.38. A
near topic still passes ("What's my dog's name?" finds the cat at 0.42), so an empty result
means nothing related, not that every result answers."""
RELATIVE_SHARE: Final = Decimal("0.6")
"""Share of the best candidate's `relevance` a hit also needs (`delivery_floor`): a question
with a strong answer (0.8) does not trail weak neighbours (0.3) after it, and one whose
best match is weak keeps what lies near that match."""
CORRECTION_COSINE: Final = 0.55
"""Cosine from which a newer live state memory of its anchor holds what a ``past`` memory
held, when the judge linked only the event of the change, and from which a newer user part
no memory quotes that states a change may correct a state memory (`StandingReader.read`)."""
SHADOW_COSINE: Final = 0.86
"""Cosine to a forgotten statement's vector from which a memory restates it."""
NEAR_SAME_JACCARD: Final = 0.85
"""Minimum term overlap for a possible repeat about the same subject."""
COVERED_SHARE: Final = 0.7
"""Share of an Evidence part's bytes delivered memories quote from which it is not delivered."""
ECHO_JACCARD: Final = 0.8
"""Sparse-term Jaccard from which an Evidence part repeats a higher-ranked one."""
MIN_ECHO_CHARS: Final = 20
"""Shortest quoted text an assistant part's ``> `` lines must reproduce to echo a user part."""

STOP: Final = frozenset(
    "a an the and or but of to in on at for with by from about as into over is are was were be "
    "been being am do does did have has had i me my mine myself you your yours we our it its "
    "that this these those please forget remember not no don't dont never any all some".split())
"""Function words that carry no content: one list for this ranking and the in-chat forget
(``ingestion/forget_requests``, ``service/forget_statement``)."""
SHORT_NOT_NAMES: Final = STOP | frozenset(
    "mr mrs ms dr st mt jr sr ok oh hi hey yes yet mom mum dad sir god his her him she they "
    "who why how one two new old big per via etc".split())
"""Capitalized words of two or three letters that are no given name (`_SHORT_NAMED`)."""
GENERIC: Final = frozenset({"user", "person", "someone", "people", "named", "name", "thing"})
"""Content terms that say nothing a more specific statement would not also say."""
ORG_SUFFIX: Final = frozenset({
    "labs", "inc", "ltd", "corp", "company", "group", "tech", "technologies", "ai", "data",
    "数据", "科技", "公司", "集团", "网络", "智能",
})
"""Words that end organization names; alone they name nothing."""
CALENDAR: Final = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday january february march april "
    "may june july august september october november december today tomorrow yesterday".split())
"""Capitalized words that are dates, not names."""
HAN_STOP: Final = frozenset(
    "我在 我们 你们 他们 她们 这件 件事 这个 那个 一个 一家 什么 怎么 可以 因为 所以 "
    "但是 已经 还是 就是 没有 不是 现在 最近 今天 明天 昨天 时候 以后 之前 准备 打算 "
    "喜欢 觉得 知道 我的 你的 的事 事情 东西 我最 了我 我也 我还 也是 一下 一点 不要 "
    "记得 忘掉 忘记 帮我 请帮".split())
"""Han bigrams too common to name a topic."""
ASKING: Final = frozenset(
    "what where when which who whom whose why how remember usually tell know recall "
    "什么 哪里 哪儿 哪个 哪家 哪些 怎么 怎样 为什 多少 记得 还记 平时 在哪 是什".split())
"""Question words and asking phrases: a query's `coverage` leaves them out, since the facts
it asks for never hold them."""
_QUESTION_END: Final = frozenset("?？")
_HAN_ASKING: Final = re.compile(
    r"什么|哪|怎么|怎样|为什么|为何|谁|几[个点岁天号月年次]|多少"
    r"|是否|有没有|是不是|能不能|可不可以")
"""Han words that make a clause a question."""
_HAN_TAIL: Final = re.compile(r"吗\s*[!！]?\s*$|(?:呢|么)\s*[!！]?\s*$")
"""A Han question particle that ends a sentence with no full stop after it ("你记得我住哪吗",
"我住在哪里呢"); 呢 and 么 make a question only beside a question word (`_HAN_ASKING`), since
"我在学日语呢。" states a fact."""
_LATIN_ASKING: Final = re.compile(
    r"^\W*(?:(?:and|or|but|also|so|then|ok(?:ay)?)\W+)*(?:what|where|when|which|who|whom|whose|why"
    r"|how|do|does|did|is|are|was|were|am|can|could|would|should|will|shall|may|have|has"
    r"|any)\b", re.IGNORECASE)
"""A Latin clause that opens with a question word or an auxiliary verb."""
_LATIN_REQUEST: Final = (
    r"(?:(?:please|pls|kindly|just|now|ok(?:ay)?|so|and|then)\W+)*"
    r"(?:please|pls|give|write|show|tell|list|explain|help|make|create|compute|count|calculate"
    r"|translate|summari[sz]e|use|find|search|let'?s|answer|reply|respond|keep|say|describe"
    r"|remind|recommend|suggest|draft)\b"
    r"|(?:in\s+)?(?:one|two|three|1|2|3)(?:\s*(?:or|to|-)\s*(?:two|three|four|2|3|4))?\s+"
    r"(?:short\s+|brief\s+)?(?:sentences?|lines?|words?|paragraphs?|bullets?)\b"
    r"|(?:in\s+)?a\s+(?:short|single|brief|quick|one-line)\s+(?:sentence|answer|reply|line)\b"
    r"|no\s+(?:tools?|need|markdown|explanations?|details?|lists?|bullets?|code|search(?:ing)?"
    r"|preamble|extra)\b"
    r"|(?:don'?t|do\s+not|never)\s+(?:use|call|search|look|explain|add|list|ask)\b")
"""Latin request shapes: an imperative verb (after an optional "please", "just" or "now"), an
answer length ("One sentence", "One or two sentences", "in a short sentence") or a "no
tools" / "don't search" instruction.
Each word ends at a word boundary, so "Now I live ...", "Justin ...", "Running ...",
"Users ..." and "No, my sister is ..." state facts."""
_HAN_REQUEST: Final = (
    r"请(?:你|帮|给|告诉|用|写|列|解释|计算|翻译|总结|回答|回复|只|不要|简单|直接|说|问|推荐|查)"
    r"|帮(?:我|忙)|给我(?:写|列|讲|说|推荐|找|算|查|解释|翻译|总结|来|一)|告诉我"
    r"|写(?:一|个|段|首|篇|份)|列(?:出|一|个|举)|解释(?:一下|下)|算(?:一下|下)"
    r"|翻译(?:一下|下|成|为|这)|总结(?:一下|下|这)|一句话|一两句|简短|简单(?:说|回答)"
    r"|不要(?:调用|用|使用|工具|搜索|解释|列|查)|不用(?:调用|用|工具|搜索|解释|查)"
    r"|别(?:调用|用工具|搜索|解释|查)|只(?:用|回答|说|给)|(?:直接|简单)?回答(?:我|一下|下)"
    r"|回复(?:我|一下|下)|用(?:中文|英文|一句话)(?:回答|回复|说)?")
"""Han request shapes: "请帮我…", "给我写…", "一句话", "不要调用工具", not a word that merely opens
with the same character ("别人都叫我小周", "写代码是我的工作", "计算机", "不用担心")."""
_REQUEST: Final = re.compile(rf"^\s*(?:{_LATIN_REQUEST}|{_HAN_REQUEST})", re.IGNORECASE)
"""A sentence or clause that asks for something instead of stating a fact."""
_CLAUSE: Final = re.compile(r"[,，、;；:：]")
"""Where a question sentence splits into clauses: "我上周搬到苏州了，附近有什么好吃的？" states a
move before it asks."""
FACT_TERMS: Final = 2
"""Content terms a clause of a question needs to state a fact (`fact_free`): "对了" and "By
the way" do not."""
_OWN_QUESTION: Final = re.compile(
    r"\b(?:did|have) I (?:\w+ )?(?:ask|asked|question)|\bwhat (?:questions? )?(?:did|have) I"
    r" (?:\w+ )?ask|\bmy (?:earlier|previous|last) questions?\b"
    r"|我(?:之前|上次|刚才|以前|都)?问(?:过|了)", re.IGNORECASE)
_CLAUSE_BREAK: Final = re.compile(r"(?<=[.!?;])\s+|(?<=[。！？；])|\n")
"""Where a sentence ends: Latin end punctuation before white space (not the dot of
"data.csv"), Chinese end punctuation, or a line break."""
_AROUND: Final = "\"'“”‘’()[]（）【】「」『』 "
"""Quotation marks and brackets around a sentence: they say nothing of what it does."""
_HAN_CUES: Final = ("更正", "搬到", "现在", "已经", "不再", "改成")
_LATIN_CUES: Final = re.compile(r"\b(?:now|moved|no longer|switched|actually|instead)\b",
                                re.IGNORECASE)
ADDS: Final = frozenset({"also", "too", "another", "还", "也", "又", ("as", "well"), ("另", "外")})
"""Additive cues: tokens and token pairs (`token_seq`) that say a statement adds a value
beside the ones already held, so it ends none."""
SENTENCE: Final = re.compile(r"[^.!?;\n。！？；]+[.!?;。！？；]*")
"""A sentence: a run up to and including its closing punctuation, in English or Chinese."""
_CAPITALIZED: Final = re.compile(r"(?<![\w'’])[A-Z][A-Za-z'’-]{3,}")
_SHORT = r"(?P<name>[A-Z][a-z]{1,2})"
_SHORT_NAMED: Final = (
    re.compile(rf"\b(?:named|called|nicknamed)\s+{_SHORT}\b"),
    re.compile(rf"(?:^|[.!?]\s+){_SHORT}(?:\s+[A-Z][a-z]+)?\s+is\s+(?:the\s+user's|my)\b"),
    re.compile(rf"\b(?:[Tt]he user's|[Mm]y)\s+(?:[a-z]+\s+){{0,2}}?{_SHORT}\b(?!['’])"),
    re.compile(rf"\b{_SHORT}['’]s\s+(?:(?:first|last|full|nick)\s*)?name\b"),
)
"""Where a text gives a person or an animal a given name of two or three letters (`_names`):
named so ("A person is named Tom.", "The user's dog is called Bo."), as the subject of a tie
("Amy is the user's coworker."), after one ("The user's coworker Amy", "My friends Tom and
Lucas") and as the owner of a name ("Ben's name"). A short capitalized word anywhere else ("Go",
"Up", ``LA``) is no name: it would hide every hit holding that word."""
_SENTENCE_END: Final = frozenset(".!?:;\n。！？：；")
CONTRACTED: Final = re.compile(r"(?:['’](?:s|t|m|d|ll|ve|re)|n['’]t)\b", re.IGNORECASE)
"""The ending of a contraction or a possessive."""
_SINGLE: Final = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9](?![A-Za-z0-9])")
_FULL_STOP: Final = frozenset(".!?。！？")
_WORD: Final = re.compile(r"\w+")
_LATIN_LETTER: Final = re.compile(r"[A-Za-z]")
_QUOTED_LINE: Final = re.compile(r"^>\s?(.*)$", re.MULTILINE)
_SIX: Final = Decimal("0.000001")
_ONE: Final = Decimal(1)


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_SIX, rounding=ROUND_HALF_EVEN)


def _identity(term: str) -> str:
    return term


def content_words(text: str) -> frozenset[str]:
    """The tokens of a text that carry its content (`token_seq` less `STOP` and single
    characters), so no Han, Kana or Hangul character: each is a token of its own."""
    return frozenset(token for token in token_seq(text) if token not in STOP and len(token) > 1)


@privacy_epoch.derived
def content_terms(text: str) -> frozenset[str]:
    """The terms of a text that carry its content, in every script.

    The `sparse_terms` of the text (its tokens, then the bigrams of adjacent Han, Kana and
    Hangul characters) less `STOP` and less single-character terms: a Chinese text keeps
    its two-character words, which `content_words` loses, since every Han character is a
    token of its own. An English text keeps exactly its `content_words`. The interactive
    ranking and the complete in-chat forget (``service/forget_statement``) match texts by
    these terms, so a Chinese request ("我在面试星河科技") shares "面试", "星河" and "科技"
    with every sentence restating it, whichever language the rest is in.

    Args:
        text: Any statement, quote or sentence.

    Returns:
        The content terms.

    Examples:
        ```python
        assert {"面试", "星河", "科技", "company"} <= content_terms("面试 星河科技 company")
        ```
    """
    return frozenset(term for term in sparse_terms(text) if term not in STOP and len(term) > 1)


def single_details(text: str) -> frozenset[str]:
    """A text's one-character details, which `content_terms` leaves out: each letter or digit
    standing alone ("type O", "vitamin D", "plan A", "2 cats"), once the endings of
    contractions and possessives ("'s", "n't", "'d") are cut, but the pronoun "I", a
    lowercase "a" or "i" and a sentence's opening "A" (an article)."""
    cut = CONTRACTED.sub(" ", text)
    found: set[str] = set()
    for single in _SINGLE.finditer(cut):
        letter = single.group()
        before = cut[:single.start()].rstrip()
        if letter in ("I", "a", "i") or letter == "A" and (
                not before or before[-1] in _FULL_STOP):
            continue
        found.add(letter.casefold())
    return frozenset(found)


@privacy_epoch.memo(maxsize=1 << 16)
def written_values(statement: str) -> frozenset[str]:
    """The numbers and names of a statement, as `word_stem` of its content: each term with a
    digit, each word written with a capital but the first, and each word a Latin statement
    writes in Han, Kana or Hangul ("3 May", "80 percent", "size M", "Celsius", "Mira",
    "梧桐路"). Statements that differ in one of them state two facts, however much of their
    other words they share."""
    capitals = {token for word in _WORD.findall(statement)[1:] if word[0].isupper()
                for token in token_seq(word)}
    latin = _LATIN_LETTER.match(statement) is not None
    return frozenset(word_stem(term) for term in _statement_terms(statement)
                     if term in capitals or latin and own_token(term[0])
                     or any(letter.isdigit() for letter in term))


def word_stem(term: str) -> str:
    """A Latin term without a plural or third-person ``s`` ("orders" -> "order", "lives" ->
    "live"), so a query and a statement in another inflection still share it; any other
    term unchanged."""
    if len(term) > 3 and term.isascii() and term.isalpha() and term.endswith("s") and (
            not term.endswith("ss")):
        return term[:-1]
    return term


@privacy_epoch.memo(maxsize=1 << 12)
def word_forms(stem: str) -> tuple[str, ...]:
    """The terms whose `word_stem` is ``stem`` (``stem`` itself and its ``s`` form)."""
    return (stem, stem + "s") if len(stem) >= 3 and stem.isascii() and stem.isalpha() else (
        stem,)


def _pieces(text: str) -> list[str]:
    """The sentences of a text (`_CLAUSE_BREAK`), without the marks around them (`_AROUND`)."""
    bare = (piece.strip().strip(_AROUND) for piece in _CLAUSE_BREAK.split(text))
    return [piece for piece in bare if piece]


def asked_terms(query: str) -> frozenset[str]:
    """The term stems (`word_stem`) of a query that a matching fact holds.

    The `content_terms` of its questions and statements, less `ASKING`, `HAN_STOP` and
    `GENERIC`; a request sentence ("One sentence, no tools.") is left out unless the query
    is nothing else, since a fact never holds how its answer should look.
    """
    pieces = _pieces(query)
    asked = [piece for piece in pieces if _question(piece) or not _request(piece)] or pieces
    return frozenset(word_stem(term) for term in content_terms(" ".join(asked))
                     if term not in ASKING and term not in HAN_STOP and term not in GENERIC)


def question_parts(query: str) -> list[frozenset[str]]:
    """Keep the words of each question together, including within a compound question."""
    parts: list[frozenset[str]] = []
    for sentence in _pieces(query):
        if not _question(sentence):
            return []
        cuts = [start for word, start, _ in token_spans(sentence, original=True)
                if word in ASKING and _LATIN_ASKING.fullmatch(word)]
        for start, end in pairwise([0, *cuts, len(sentence)]):
            if start < end and (terms := asked_terms(sentence[start:end])):
                parts.append(terms)
    return parts


def coverage(asked: Mapping[str, Decimal], held: Collection[str],
             least: Decimal = Decimal(0)) -> Decimal:
    """The weighted share of a query's term stems that a text holds.

    Args:
        asked: Each query term stem (`asked_terms`) with its weight, an inverse document
            frequency, so a rare name counts more than a common word.
        held: The text's terms; a stem is held when one of its `word_forms` is.
        least: The smallest total weight the share is taken over: a query whose only words
            are common ("Where do I work?" asks "work") then covers little in any text, so
            one shared common word cannot pass `RELEVANCE_FLOOR` or outrank the meaning. The
            interactive ranking passes the weight of a word the scope never holds.

    Returns:
        The held stems' weight over the larger of all the weight and ``least``, in [0, 1];
        0 when nothing is asked.
    """
    total = max(sum(asked.values(), Decimal(0)), least)
    if not total:
        return Decimal(0)
    return _quantize(sum((weight for term, weight in asked.items()
                          if any(form in held for form in word_forms(term))),
                         Decimal(0)) / total)


def relevance(cosine_value: Decimal | None, covered: Decimal) -> Decimal:
    """How well a text answers a query, in [0, 1): the score an interactive hit carries.

    The text's meaning is ``1 - exp(-(cosine - DENSE_FLOOR) / DENSE_SCALE)`` above
    `DENSE_FLOOR` and 0 below it, so it rises with the cosine without ever saturating; the
    held query words (`coverage`) join it as an independent chance of a match, squared so
    that a text must hold most of them to count: ``1 - (1 - meaning) * (1 -
    LEXICAL_WEIGHT * covered ** 2)``. It rises with the cosine and with the coverage and
    depends on nothing else. Without a query vector (the keyword fallback) the held words
    are the only evidence, and the relevance is the coverage itself.

    Args:
        cosine_value: The text's cosine with the query vector, or None without one.
        covered: The text's `coverage` of the query.

    Returns:
        The relevance, quantized to six places.
    """
    if cosine_value is None:
        return _quantize(covered)
    meaning = Decimal(0)
    if cosine_value > DENSE_FLOOR:
        meaning = _ONE - (-(cosine_value - DENSE_FLOOR) / DENSE_SCALE).exp()
    return _quantize(_ONE - (_ONE - meaning) * (_ONE - LEXICAL_WEIGHT * covered * covered))


def delivery_floor(best: Decimal) -> Decimal:
    """The smallest relevance a hit of a Search is delivered with, given the best candidate's
    relevance: `RELEVANCE_FLOOR`, or `RELATIVE_SHARE` of the best when that is higher. It
    depends on the query and the store only, never on ``top_k``."""
    return max(RELEVANCE_FLOOR, _quantize(RELATIVE_SHARE * best))


def freshness(rank: Decimal) -> Decimal:
    """The factor of a score whose support has the given rank among the scope's support
    commits, scaled to [0, 1] (1 the newest): ``1 - RECENCY_WEIGHT * (1 - rank)``."""
    return _ONE - RECENCY_WEIGHT * (_ONE - rank)


def _question(sentence: str) -> bool:
    """Whether a sentence asks: it ends with a question mark, with 吗, or with 呢 or 么 beside a
    Han question word, and no full stop after the particle."""
    stripped = sentence.rstrip()
    if not stripped:
        return False
    if stripped[-1] in _QUESTION_END:
        return True
    tail = _HAN_TAIL.search(stripped)
    return tail is not None and (tail.group().lstrip().startswith("吗")
                                 or _HAN_ASKING.search(stripped) is not None)


def _request(piece: str) -> bool:
    """Whether a sentence or clause opens with a request shape (`_REQUEST`)."""
    return _REQUEST.search(piece) is not None


def _asking_clause(clause: str) -> bool:
    """Whether a clause of a question sentence asks: it opens with a Latin question word or
    auxiliary, or holds a Han question word or particle."""
    return (_LATIN_ASKING.search(clause) is not None or _HAN_ASKING.search(clause) is not None
            or _HAN_TAIL.search(clause.rstrip("?？ ")) is not None)


def states_fact(sentence: str) -> bool:
    """Whether a sentence states something of the user, not only asks or instructs.

    A request (`_REQUEST`: "Please ...", "One sentence, no tools.", "请帮我...") states nothing.
    A sentence that does not ask (`_question`) states a fact. A question states one when a
    clause of it (split at commas, semicolons and colons) neither asks nor requests and holds
    `FACT_TERMS` content terms or more: "我上周搬到苏州了，附近有什么好吃的？" does, "Where do I
    live, and what do I drink?" does not.

    Args:
        sentence: One sentence.

    Returns:
        True when it states a fact.
    """
    if _request(sentence):
        return False
    if not _question(sentence):
        return True
    for clause in _CLAUSE.split(sentence):
        clause = clause.strip()
        if not clause or _asking_clause(clause) or _request(clause):
            continue
        if len(content_terms(clause) - ASKING - HAN_STOP - GENERIC) >= FACT_TERMS:
            return True
    return False


@privacy_epoch.memo(maxsize=1 << 16)
def fact_free(text: str) -> bool:
    """Whether a user part only asks or instructs, so it states no fact of the user.

    No sentence states a fact (`states_fact`): each is a question ("Where do I live now?",
    "你还记得我住在哪里吗") or a request ("One sentence, no tools.", "请...", "一句话..."). A plain
    statement opening with the letters of a request word ("Now I live in Suzhou.", "No, my
    sister is 林雪.", "Justin is my brother.", "写作是我的爱好。") states a fact, and so does a
    question with a stating clause ("我上周搬到苏州了，附近有什么好吃的？"). A message in
    quotation marks does what it does without them.

    Args:
        text: A user part's text.

    Returns:
        True for a part with at least one sentence, none of them stating a fact.
    """
    said = _pieces(text)
    return bool(said) and not any(states_fact(piece) for piece in said)


_ASKS_NAME: Final = re.compile(
    r"\b(?:name|names|named|called)\b|名字|叫什么|叫啥|名叫|称呼", re.IGNORECASE)
"""Words a question asks for a name with ("What is my cat's name?", "What is my cat
called?", "我的猫叫什么？")."""


_HAN_NAME_QUESTION: Final = re.compile(
    r"叫什么名字|什么名字|叫什么|叫啥|名字是什么|名字叫|名字|名叫|称呼|是什么|什么|用户|我们|我的|我|的|吗|呢|"
    r"[\s?？。.,，!！]")
"""The words of a Chinese question asking for a name that say nothing about whom it asks of
("用户的", "叫什么名字", "？")."""


def asks_name(query: str) -> bool:
    """Whether a query asks for a name (`_ASKS_NAME`): a memory giving one that holds every
    other word it asks covers it fully (`coverage`)."""
    return _ASKS_NAME.search(query) is not None


def name_question_rest(query: str) -> str:
    """A Chinese name question without its asking, user and possessive words
    (`_HAN_NAME_QUESTION`): "猫" of "用户的猫叫什么名字？"."""
    return _HAN_NAME_QUESTION.sub("", query)


def asks_own(query: str) -> bool:
    """Whether a query asks what the user asked ("What did I ask you yesterday?"), so a
    question part may answer it (`fact_free`)."""
    return _OWN_QUESTION.search(query) is not None


@privacy_epoch.memo(maxsize=1 << 16)
def change_cue(text: str) -> bool:
    """Whether a text carries a correction cue (`change_cue`), memoized."""
    return any(cue in text for cue in _HAN_CUES) or _LATIN_CUES.search(text) is not None


@privacy_epoch.memo(maxsize=1 << 16)
def _cues(text: str) -> tuple[bool, bool]:
    """Whether a sentence of a text states a change (a correction cue, `change_cue`, and
    no additive cue, `ADDS`), and whether one carries an additive cue."""
    found = [(change_cue(text[start:end]), not ADDS.isdisjoint([*tokens, *pairwise(tokens)]))
             for start, end in sentences(text)
        for tokens in (token_seq(text[start:end]),)]
    return any(change and not adds for change, adds in found), any(adds for _, adds in found)


def states_change(text: str) -> bool:
    """Whether a sentence of a text states a change: "I moved to Berlin." does, "I now also
    have a dog." adds a dog (`_cues`)."""
    return _cues(text)[0]


def adds_value(text: str) -> bool:
    """Whether a text only adds a value: a sentence carries an additive cue and none states
    a change (`_cues`)."""
    change, adds = _cues(text)
    return adds and not change


def sentences(text: str) -> list[tuple[int, int]]:
    """The character ranges of a text's sentences, without surrounding white space."""
    ranges: list[tuple[int, int]] = []
    for sentence in SENTENCE.finditer(text):
        piece = sentence.group()
        start = sentence.start() + len(piece) - len(piece.lstrip())
        end = sentence.end() - (len(piece) - len(piece.rstrip()))
        if start < end:
            ranges.append((start, end))
    return ranges


_TITLES: Final = frozenset(
    "mr mrs ms mx dr prof sr jr st mt rev hon fr gen col capt lt sgt gov sen rep".split())
_ABBREVIATIONS: Final = frozenset(
    "etc vs e.g i.e eg ie a.m p.m u.s u.k u.n no nos inc ltd co corp approx dept est fig vol "
    "jan feb mar apr jun jul aug sep sept oct nov dec".split())
_BOUNDARY: Final = re.compile(r"[.!?;]+|[。！？；]+|\n+")


def request_sentences(text: str) -> list[tuple[int, int]]:
    """The character ranges of a user's sentences without surrounding white space.

    A capital or an unspaced script can start a sentence immediately after a period.
    A period after a title or a single initial never ends one ("Dr. Sato",
    ``J. Smith``), and after an abbreviation only before a capital ("etc.", ``U.S.``)."""
    return list(_sentence_ranges(text))


@privacy_epoch.derived
def _sentence_ranges(text: str) -> tuple[tuple[int, int], ...]:
    """The ranges `request_sentences` gives, as one value an operation's readers share."""
    pieces: list[tuple[int, int]] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        end = match.end()
        joined = end < len(text) and not text[end].isspace() and match[0][0] in ".!?;"
        if joined and (match[0] != "." or not (text[end].isupper() or own_token(text[end]))):
            continue
        if match.group() == ".":
            words = text[start:match.start()].split()
            word = words[-1] if words else ""
            bare = word.lstrip("(\"'“‘").lower()
            # Check a space-delimited token for an address or a chain of
            # dots. In an unspaced script that slice can span many sentences.
            if joined and not own_token(text[end]):
                tail = text[end:].split(maxsplit=1)[0].rstrip(".!?;")
                if not word or "@" in word or "://" in word or "." in word or (
                        "@" in tail or "." in tail):
                    continue
            following = text[end:].lstrip()[:1]
            if bare in _TITLES or (len(word) == 1 and word.isupper()):
                continue
            if bare in _ABBREVIATIONS and following and not following.isupper():
                continue
        if end > start:
            pieces.append((start, end))
        start = end
    if start < len(text):
        pieces.append((start, len(text)))
    ranges: list[tuple[int, int]] = []
    for first, last in pieces:
        piece = text[first:last]
        lead = len(piece) - len(piece.lstrip())
        trail = len(piece) - len(piece.rstrip())
        if first + lead < last - trail:
            ranges.append((first + lead, last - trail))
    return tuple(ranges)


def _han_bigrams(text: str) -> list[str]:
    """The adjacent Han, Kana and Hangul character pairs of a text, in order."""
    terms = sparse_terms(text)
    return [term for term in terms if len(term) == 2 and all(own_token(c) for c in term)]


RUN_KEY: Final = ""
"""The term that marks a shadow topic as one Han run a name gave (`shadow_terms`): its
other terms are the run's bigrams, and they hide a hit only all together
(`forget_shadowed`). No text holds it, as no term is empty."""


def _han_runs(text: str) -> list[frozenset[str]]:
    """The bigrams of each run of three or more adjacent Han, Kana or Hangul characters of a
    text, one set a run: `_han_bigrams`' pairs in text order, chained while each next pair
    starts with the last one's end."""
    chains: list[list[str]] = []
    for pair in _han_bigrams(text):
        if chains and chains[-1][-1][-1] == pair[0]:
            chains[-1].append(pair)
        else:
            chains.append([pair])
    return [frozenset(chain) for chain in chains if len(set(chain)) > 1]


# Titles before a name name no one: as a shadow name, "Prof" would hide every memory of any
# professor (`_names`).
_NAME_TITLES: Final = frozenset({
    *_TITLES, "professor", "doctor", "captain", "coach", "judge", "aunt", "auntie", "uncle",
    "grandma", "grandpa", "granny", "nana", "cousin", "sir", "dame", "lady", "lord", "miss",
    "mister", "madam", "madame", "father", "reverend", "rabbi", "pastor", "bishop", "saint",
    "president", "senator", "governor", "mayor", "officer", "detective", "sergeant",
    "lieutenant", "colonel", "admiral"})


def _titled(before: str) -> bool:
    """Whether a text ends with the period of a title ("… Prof.", "… Dr."), so the word after
    it goes on the same sentence."""
    words = before[:-1].split() if before.endswith(".") else []
    return bool(words) and words[-1].lstrip("(\"'“‘").lower() in _TITLES


def _title_before_name(word: str, after: str) -> bool:
    """Whether a title word (`_NAME_TITLES`) stands as a title, before a name: a short one
    ("Prof", `_TITLES`) before its period or a space and a capital ("Prof. Hartigan"), a long
    one before a space and a capital ("Captain Merriweather"). The same word ending a sentence
    or before a lower-case word is a name ("is named Lady.", "Nana every Sunday")."""
    found = re.match(r"\.?[ \t]+(\w)" if word in _TITLES else r"[ \t]+(\w)", after)
    return found is not None and found.group(1).isupper()


def _names(text: str, *, anywhere: bool) -> set[str]:
    """Capitalized Latin words of four letters or more that are names, as their terms, and
    the shorter given names a text gives a person or an animal (`_SHORT_NAMED`: "A person is
    named Tom.", "Amy is the user's coworker.", "Ben's name").

    A word that opens a sentence is a name only when ``anywhere`` (a Han-dominant text,
    where a Latin word is a name wherever it stands); a date word never is, nor a title before
    a name (`_NAME_TITLES`: "Prof" of "Prof. Hartigan", "Captain" of "Captain Merriweather";
    `_title_before_name`), and the word after a title's period ("Prof. Hartigan") opens no
    sentence.
    """
    found: set[str] = set()
    for match in _CAPITALIZED.finditer(text):
        word = match.group().lower()
        if word in _NAME_TITLES and _title_before_name(word, text[match.end():]):
            continue
        before = text[:match.start()].rstrip(" \t\"'“‘(「『-—–")
        if not anywhere and (not before or (before[-1] in _SENTENCE_END and not _titled(before))):
            continue
        for term in token_seq(match.group()):
            if len(term) >= 4 and term not in CALENDAR and term not in ORG_SUFFIX:
                found.add(term)
    for pattern in _SHORT_NAMED:
        for match in pattern.finditer(text):
            if match["name"].lower() not in SHORT_NOT_NAMES:
                found.add(match["name"].lower())
    return found


def name_units(text: str) -> list[frozenset[str]]:
    """Each name a text shows, as the set of its name terms: a run of capitalized Latin
    words (`_CAPITALIZED`) parted by blanks alone ("Yinxing Road"), each of four letters or
    more, and a run of Han characters, by its bigrams ("银杏路"). A name of one short word
    or one Han character gives no unit."""
    units: list[frozenset[str]] = []
    run: list[str] = []
    end = -1
    for match in _CAPITALIZED.finditer(text):
        if run and text[end:match.start()].strip(" \t"):
            units.append(frozenset(run))
            run = []
        run.extend(term for term in token_seq(match.group()) if len(term) >= 4)
        end = match.end()
    if run:
        units.append(frozenset(run))
    han: list[str] = []
    for character in (*text, " "):
        if own_token(character):
            han.append(character)
            continue
        if len(han) > 1:
            units.append(frozenset(_han_bigrams("".join(han))))
        han = []
    return [unit for unit in units if unit]


def distinct_name_head(asked: str, replacement: str) -> str | None:
    """The distinguishing first word of two names with the same ending.

    Require two adjacent name words on each side, and no mention of the
    requested first word on the replacement side.
    """
    old = name_words(asked)
    if len(old) != 2 or " ".join(old) != asked or len(old[0]) < 3:
        return None
    words = latin_words(replacement)
    if words.count(old[1]) != 1:
        return None
    index = words.index(old[1])
    if not index:
        return None
    first = words[index - 1]
    if (len(first) < 3 or not (name_words(first) or name_units(first))
            or first + " " + old[1] not in replacement):
        return None
    terms = token_seq(old[0])
    return terms[0] if len(terms) == 1 and terms[0] not in token_seq(replacement) else None


@dataclass(frozen=True, slots=True)
class ForgetShadowTerms:
    """The plain shadow terms of forgotten texts, before they are digested.

    Attributes:
        names: Name terms: a hit holding one is about the forgotten fact.
        topics: Topic keywords, each the set of its terms: a hit holding every term of two
            of them is about the forgotten fact.
    """

    names: frozenset[str] = frozenset()
    topics: tuple[frozenset[str], ...] = ()

    def requested(self, text: str, asked: Callable[[str], bool]) -> ForgetShadowTerms:
        """Keep only the names this request bound, for both preview and execution.

        A short word or a word written against another script can
        distinguish two names without itself being a shadow term.
        """
        own = frozenset(name for name in self.names if asked(name))
        if not own and self.names:
            words = name_words(text)
            own = frozenset(term for first, last in pairwise(words)
                            if first + " " + last in text and last.lower() in self.names
                            for term in token_seq(first) if asked(term))
        return ForgetShadowTerms(own, self.topics) if own else self

    def __or__(self, other: ForgetShadowTerms) -> ForgetShadowTerms:
        """Both texts' terms, topics in first-seen order."""
        return ForgetShadowTerms(self.names | other.names,
                                 tuple(dict.fromkeys((*self.topics, *other.topics))))


def shadow_terms(text: str, keywords: Sequence[str] = ()) -> ForgetShadowTerms:
    """The shadow terms of one forgotten statement or sentence and its keywords.

    Names are the capitalized Latin words of four letters or more, and the given names of two
    or three letters a text gives someone (`_names`), that do not open a sentence (any of them
    in a mostly Han text),
    less `CALENDAR` and `ORG_SUFFIX`; in a mostly Latin text, a Han run is a name (an
    employer, a person) and gives its bigrams, less `ORG_SUFFIX`, and a run of three or more
    characters also gives the topic of all its bigrams marked `RUN_KEY`: the name is the
    whole run, so a hit sharing only part of it ("合唱团" of "白杨合唱团" beside a forgotten
    "红叶合唱团") is not about it (`forget_shadowed`). A mostly Han text gives a
    topic keyword per Han bigram, less `ORG_SUFFIX` and `HAN_STOP`. Each keyword with a name
    word gives its names; any other keyword is one topic keyword (its terms less `STOP`),
    unless it says only `GENERIC` words.

    Args:
        text: A forgotten statement or a sentence stating a forgotten fact.
        keywords: The statement's keywords, if any.

    Returns:
        The text's shadow terms.
    """
    han = sum(len(term) for term in token_seq(text) if own_token(term))
    latin = len(_LATIN_LETTER.findall(text))
    mostly_han = han > latin
    names = _names(text, anywhere=mostly_han)
    topics: list[frozenset[str]] = []
    bigrams = [term for term in _han_bigrams(text) if term not in ORG_SUFFIX]
    if mostly_han:
        topics.extend(frozenset(sparse_terms(term)) for term in bigrams if term not in HAN_STOP)
    else:
        names.update(bigrams)
        topics.extend(run | {RUN_KEY} for run in _han_runs(text))
    for keyword in keywords:
        named = _names(keyword, anywhere=True)
        if named:
            names |= named
            continue
        terms = frozenset(term for term in sparse_terms(keyword) if term not in STOP)
        if terms and not terms <= GENERIC:
            topics.append(terms)
    if names and not keywords and may_request(text):
        # A list qualified by the user's field names values of that field,
        # not people to hide across the scope. The individual forgets still
        # record their own terms. Import here because forget_match reads us.
        from quotemem.core.forget_reword import field_list_request

        if field_list_request(text):
            names.clear()
    return ForgetShadowTerms(frozenset(names), tuple(dict.fromkeys(topics)))


_NO_TIMES: Final[Mapping[str, int]] = MappingProxyType({})
_NO_TOPIC_TIMES: Final[Mapping[frozenset[str], int]] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class ForgetShadow:
    """What a Search withholds as being about a forgotten fact (`forget_shadowed`).

    Attributes:
        names: Name term keys (see ``digest``).
        topics: Topic keywords, each the keys of its terms.
        vectors: Unit vectors of forgotten statements in the Search's embedding space.
        digest: The key of a term: the workspace's keyed digest for recorded shadows, so
            the shadow names no forgotten word; the identity for plain terms.
        name_times: When a complete forget (the ``agent`` Add mode) last added a name; a
            name without one is never lifted.
        topic_times: The same for topic keywords.
        topic_seen: When the store had received what the complete forget that last added
            a topic keyword read, on the Writer's clock (a recorded keyword: its
            ``topic_times``). A hit already stored then is not hidden by that keyword: a
            kept memory sharing "drink" and "preference" with the forgotten tea. A keyword
            without one (a marked sentence's) hides every hit; a request's is seen when the
            request came. A name has no such time: it hides an older hit too, unless the
            forget that stamped it judged
            and kept that hit (`forget_shadowed`'s ``kept``).
    """

    names: frozenset[str] = frozenset()
    topics: tuple[frozenset[str], ...] = ()
    vectors: tuple[UnitVector, ...] = ()
    digest: Callable[[str], str] = field(default=_identity, compare=False)
    name_times: Mapping[str, int] = field(default=_NO_TIMES, compare=False)
    topic_times: Mapping[frozenset[str], int] = field(default=_NO_TOPIC_TIMES, compare=False)
    topic_seen: Mapping[frozenset[str], int] = field(default=_NO_TOPIC_TIMES, compare=False)

    @classmethod
    def of(cls, terms: ForgetShadowTerms, digest: Callable[[str], str] = _identity,
           vectors: Sequence[UnitVector] = (), *, at: int | None = None) -> ForgetShadow:
        """Key plain shadow terms with ``digest``; ``at`` stamps every term."""
        names = frozenset(map(digest, terms.names))
        topics = tuple(frozenset(map(digest, topic)) for topic in terms.topics)
        if at is None:
            return cls(names, topics, tuple(vectors), digest)
        return cls(names, topics, tuple(vectors), digest, dict.fromkeys(names, at),
                   dict.fromkeys(topics, at))

    def __bool__(self) -> bool:
        return bool(self.names or self.topics or self.vectors)

    def joined(self, other: ForgetShadow) -> ForgetShadow:
        """Both shadows under this one's ``digest`` (``other`` must use the same); a term
        both stamp keeps the later time, and one only one of them names keeps that one's."""
        def merged[K](mine: Mapping[K, int], theirs: Mapping[K, int]) -> Mapping[K, int]:
            if not theirs:
                return mine
            joined = dict(mine)
            for key, when in theirs.items():
                joined[key] = max(when, joined.get(key, when))
            return joined

        # A keyword either side names without a seen time hides every hit.
        unseen = {topic for side in (self, other) for topic in side.topics
                  if topic not in side.topic_seen}
        seen = {topic: when for topic, when in merged(self.topic_seen, other.topic_seen).items()
                if topic not in unseen}
        return ForgetShadow(self.names | other.names,
                            tuple(dict.fromkeys((*self.topics, *other.topics))),
                            (*self.vectors, *other.vectors), self.digest,
                            merged(self.name_times, other.name_times),
                            merged(self.topic_times, other.topic_times), seen)

    def names_only(self) -> ForgetShadow:
        """This shadow's names and the Han runs that gate them (`RUN_KEY`), without its
        topic keywords, vectors and their times."""
        mark = self.digest(RUN_KEY)
        return replace(self, topics=tuple(topic for topic in self.topics if mark in topic),
                       vectors=(), topic_times={}, topic_seen={})


def whole_shadow_name(
    name: str, keys: frozenset[str], runs: Sequence[frozenset[str]],
) -> bool:
    """A name supplied by a run matches only with a complete run in this candidate."""
    within = [run for run in runs if name in run]
    return not within or any(run <= keys for run in within)


def forget_shadowed(
    terms: frozenset[str], vector: UnitVector | None, is_memory: bool, shadow: ForgetShadow,
    lifted: Callable[[frozenset[str], int], bool] | None = None, stored: int | None = None,
    kept: Callable[[str], bool] | None = None, *, space: str = "",
) -> bool:
    """Whether a candidate hit is about a forgotten fact, so the interactive Search drops it.

    A candidate is shadowed when (a) one of its terms is a shadow name (a name a Han run gave
    only with every bigram of the run: `RUN_KEY`), (b) it holds every term of two or more
    topic keywords, or (c) it is a memory whose vector lies within `SHADOW_COSINE` of a
    forgotten statement's. A name or topic keyword a complete forget
    stamped that ``lifted`` lifts (the user stated it again, in the candidate's own words,
    after that forget: ``core/relearn.py``) does not count: what the user
    says now is not what the forget left. A candidate whose words lift nothing is still
    compared by vector.

    What a complete forget left is not hidden by it either, but only as far as that forget
    read it. A name does not count when ``kept`` says the forget that stamped it judged the
    candidate and kept it, every readable sentence of it naming that forget's names
    included (a correction naming the old city); a name hides every other candidate,
    older or not (an older message naming the forgotten pet that no pick read). A topic
    keyword does not count for a candidate ``stored`` before its forget read the scope
    (``topic_seen``): a memory kept beside the forgotten one ("The user never drinks
    coffee." sharing "drink" and "preference" with the forgotten tea). A request's own
    terms have neither, so "Please forget X" hides X before its forget has run.

    Args:
        terms: The candidate's `sparse_terms` (a memory's statement, keywords and quotes,
            an Evidence part's text).
        vector: The candidate's unit vector, if any.
        is_memory: Whether the candidate is a memory (only memories are compared by vector).
        shadow: The scope's forget shadow.
        space: The candidate's embedding space.
        lifted: Given a term's keys and its stamp, whether the user told it again in the
            candidate's words after that time; None lifts nothing.
        stored: When the store received the candidate (a memory's creation, a part's
            receipt), on the Writer's clock, or None.
        kept: Given a name key, whether the complete forget that stamped it judged and kept
            the candidate; None keeps none.

    Returns:
        True when the candidate must not be delivered.
    """
    if not shadow:
        return False
    keys = frozenset(map(shadow.digest, terms))
    lifts = 0

    def holds(key: frozenset[str], at: int | None) -> bool:
        """Whether a shadow term still shadows the candidate: not lifted for it."""
        nonlocal lifts
        if lifted is None or at is None or not lifted(key, at):
            return True
        lifts += 1
        return False

    def left(topic: frozenset[str]) -> bool:
        """Whether a topic keyword's forget read the scope after the candidate was stored."""
        seen = shadow.topic_seen.get(topic)
        return stored is not None and seen is not None and stored < seen

    # A name a Han run gave counts only with every other bigram of a run it lies in: the
    # whole run is the name (`RUN_KEY`, `shadow_terms`).
    mark = shadow.digest(RUN_KEY)
    runs = [topic - {mark} for topic in shadow.topics if mark in topic]

    if any([holds(frozenset({name}), shadow.name_times.get(name))
            for name in keys & shadow.names
            if (kept is None or not kept(name)) and whole_shadow_name(name, keys, runs)]):
        return True
    if sum(1 for topic in shadow.topics
           if mark not in topic and topic <= keys and not left(topic)
           and holds(topic, shadow.topic_times.get(topic))) >= 2:
        return True
    return is_memory and vector is not None and not lifts and any(
        cosine(vector, other) >= calibration(space).same(SHADOW_COSINE)
        for other in shadow.vectors)


@dataclass(frozen=True, slots=True)
class AgentHit:
    """One ranked candidate, or one memory or user part of the scope, as the rules read it.

    Attributes:
        key: The memory or Evidence id.
        kind: ``memory`` or ``evidence``.
        final: Its score.
        text: The memory's statement or the part's text.
        role: The part's role (Evidence only).
        anchor: The memory's primary entity (memories only).
        state: Whether the memory states a state (kind ``state``).
        current: Whether the store still holds the memory: its row is active and, for a
            state, its validity has not ended before the query time. One that is not is
            ``past``.
        support: The newest commit supporting it: a memory's newest quoted part's ingest
            commit, a part's own.
        quotes: The memory's quote spans as (evidence id, byte start, byte end).
        span: The part's own (evidence id, byte start, byte end).
        cue: Whether the user part states a change (`states_change`); a memory never does.
        adds: Whether every user part it quotes only adds a value (`adds_value`), so its
            ``contradicts`` links question nothing.
        supersedes: The memories this memory's head ends through its ``supersedes``
            links (an update, correction or retraction the Add judge decided).
        contradicts: The memories this memory's head ``contradicts`` (a conflict the Add
            judge saw but did not resolve).
    """

    key: str
    kind: Literal["memory", "evidence"]
    final: Decimal
    text: str = ""
    role: str | None = None
    anchor: str = ""
    state: bool = False
    current: bool = True
    support: int = 0
    quotes: tuple[tuple[str, int, int], ...] = ()
    span: tuple[str, int, int] | None = None
    supersedes: frozenset[str] = frozenset()
    contradicts: frozenset[str] = frozenset()
    cue: bool = False
    adds: bool = False


type Cosines = Callable[[AgentHit, Sequence[AgentHit]], Sequence[float]]
"""The cosine of one hit with each of several others, in order."""


def _jaccard(first: frozenset[str], second: frozenset[str]) -> float:
    union = first | second
    return len(first & second) / len(union) if union else 0.0


def _least_shared(jaccard: float, size: int) -> int:
    """The fewest of a set's ``size`` terms another set shares when their Jaccard is at least
    ``jaccard`` (in (0, 1]): the intersection is at least ``jaccard`` of the union, hence of
    ``size``. The tolerance absorbs the rounding of ``jaccard * size`` at a whole number."""
    return max(1, math.ceil(jaccard * size - 1e-9))


@privacy_epoch.memo(maxsize=1 << 16)
def _statement_terms(text: str) -> frozenset[str]:
    """`content_terms` and `single_details` of a statement, each number one term ("3.11"),
    memoized: every Search reads the scope's statements."""
    text = whole_numbers(text)
    return content_terms(text) | single_details(text)


def asks_back(query: str) -> bool:
    """Whether a query asks what the assistant said, in the wording `ASKS_BACK` adds."""
    return ASKS_BACK.search(query) is not None


def ended(memories: Iterable[AgentHit]) -> frozenset[str]:
    """The memories of a scope that are ``past``: the store no longer holds them
    (`AgentHit.current`), or a current memory of the scope ``supersedes`` them."""
    found: set[str] = set()
    for memory in memories:
        if not memory.current:
            found.add(memory.key)
        else:
            found.update(memory.supersedes)
    return frozenset(found)


@dataclass(frozen=True, slots=True)
class Standing:
    """Each memory's `Status` in the store, and what replaces or may replace it.

    Attributes:
        status: The status of every memory asked about.
        replacers: For a ``past`` or ``possibly_outdated`` memory, the memories and user
            parts that replace or may replace it, all newer than it.
    """

    status: Mapping[str, Status]
    replacers: Mapping[str, tuple[str, ...]]


def _places_of(places: Mapping[str, int], keys: Collection[str]) -> list[int]:
    """The places of the ``keys`` that ``places`` holds, ascending, walking the smaller of
    the two: a memory's reach can hold a few hundred keys where only a handful are cued
    parts, and walking the reach for every memory of a 5k listing took seconds."""
    if len(places) < len(keys):
        return sorted(place for key, place in places.items() if key in keys)
    return sorted(place for key in keys if (place := places.get(key)) is not None)


class StandingReader:
    """The scope's links and unjudged changes, read once per Search.

    Building it reads every memory and user part of the scope once; `read` then costs only
    the memories asked about, so a Search that asks twice (for what it selected, then for
    what joined) pays the scope once.

    A listing, and the interactive ranking, pass ``reach``: for an asked memory, the keys
    whose cosine with it may reach `CORRECTION_COSINE` (every other is below). Then the
    texts a memory is compared with by vector are only those keys, in the scope's own
    order, so every status and replacer is the one read without ``reach``.
    """

    def __init__(self, memories: Sequence[AgentHit], parts: Sequence[AgentHit],
                 cosines: Cosines,
                 reach: Callable[[AgentHit], Collection[str]] | None = None, *,
                 correction_cosine: float = CORRECTION_COSINE) -> None:
        """Index the scope for status reads.

        Args:
            memories: Every memory the Search may read in the scope.
            parts: Every user part it may read that states a fact.
            cosines: The cosine of a memory with each of several memories or parts.
            reach: The keys that may reach the correction threshold for a memory.
            correction_cosine: The minimum similarity for a correction.
        """
        gone = ended(memories)
        self._cosines = cosines
        self._correction_cosine = correction_cosine
        self._reach = reach
        self._places: dict[int, dict[str, int]] = {}
        self._states_keys = {memory.key for memory in memories if memory.state}
        self._support = {memory.key: memory.support for memory in memories}
        self._endings: dict[str, list[str]] = {}
        self._conflicts: dict[str, list[str]] = {}
        self._states: dict[str, list[AgentHit]] = {}
        quoted: dict[str, list[tuple[int, int]]] = {}
        for memory in memories:
            for evidence_id, low, high in memory.quotes:
                quoted.setdefault(evidence_id, []).append((low, high))
            if memory.current:
                for target in sorted(memory.supersedes):
                    self._endings.setdefault(target, []).append(memory.key)
            if not memory.current or memory.key in gone:
                continue
            if memory.state and memory.anchor:
                self._states.setdefault(memory.anchor, []).append(memory)
            if not memory.adds:
                for target in sorted(memory.contradicts):
                    self._conflicts.setdefault(target, []).append(memory.key)
        # A part a memory quotes was judged through that memory: its words add nothing.
        self._cued = [part for part in parts if part.cue and (
            part.span is None or not any(
                low < part.span[2] and part.span[1] < high
                for low, high in quoted.get(part.span[0], ())))]
        self._cued_places = {part.key: place for place, part in enumerate(self._cued)}
        self._cued_supports = [part.support for part in self._cued]
        self._cued_order = sorted(range(len(self._cued)), key=self._cued_supports.__getitem__)
        self._cued_sorted = [self._cued_supports[place] for place in self._cued_order]

    def read(self, asked: Sequence[AgentHit]) -> Standing:
        """Read each asked memory's `Status` from the whole scope.

        A memory is ``past`` when the store no longer holds it (`AgentHit.current`) or when a
        current memory of the scope ``supersedes`` it; what replaces it is those memories, and,
        when none of them is a state (the judge linked only the event of the change, "moved from
        Hangzhou to Suzhou"), every newer live state memory of its anchor within
        `CORRECTION_COSINE` of it: what holds now. A state memory that is not past is
        ``possibly_outdated`` when a newer live memory that does not only add a value
        (`AgentHit.adds`) ``contradicts`` it, or when a newer user part that no memory of the
        scope quotes states a change (`AgentHit.cue`) within `CORRECTION_COSINE` of it. A live
        memory is current and not past (`ended`): a retracted or replaced memory questions
        nothing. Every other memory is ``current``: shared words, a change cue in a judged
        memory or a close meaning never question a memory by themselves (see `Status`), so
        "我还喜欢爬泰山" leaves "我喜欢爬黄山" current. The other hits of a Search play no part,
        so a memory has one status at one pin.

        Args:
            asked: The memories whose status is wanted.

        Returns:
            The statuses and replacers.
        """
        status: dict[str, Status] = {}
        replacers: dict[str, tuple[str, ...]] = {}
        for memory in asked:
            if memory.kind != "memory" or memory.key in status:
                continue
            found = list(self._endings.get(memory.key, ()))
            if found or not memory.current:
                status[memory.key] = "past"
                if memory.state and memory.anchor and not any(
                        key in self._states_keys for key in found):
                    states = self._states.get(memory.anchor, ())
                    if self._reach is not None:
                        states = self._within(states, self._reach(memory))
                    newer = [other for other in states
                             if other.key != memory.key and other.support > memory.support
                             and other.key not in found]
                    if newer:
                        found.extend(other.key for other, value in zip(
                            newer, self._cosines(memory, newer), strict=True)
                            if value >= self._correction_cosine)
                if found:
                    replacers[memory.key] = tuple(found)
                continue
            if memory.state:
                found = self._outdating(memory)
            if found:
                status[memory.key] = "possibly_outdated"
                replacers[memory.key] = tuple(dict.fromkeys(found))
            else:
                status[memory.key] = "current"
        return Standing(status, replacers)

    def _within(self, members: Sequence[AgentHit], keys: Iterable[str]) -> list[AgentHit]:
        """The members of ``keys``, in their own order."""
        places = self._places.get(id(members))
        if places is None:
            places = self._places[id(members)] = {
                member.key: place for place, member in enumerate(members)}
        found = sorted({places[key] for key in keys if key in places})
        return [members[place] for place in found]

    def _outdating(self, memory: AgentHit) -> list[str]:
        """What questions a live state memory: newer conflicts and unjudged changes.

        A newer memory that ``contradicts`` it questions it unless that memory only adds a
        value (`AgentHit.adds`); a newer user part no memory quotes that states a change
        (`AgentHit.cue`) and that it does not quote questions it within `CORRECTION_COSINE`.
        """
        found = [key for key in self._conflicts.get(memory.key, ())
                 if self._support.get(key, 0) > memory.support]
        if self._reach is None:
            start = bisect.bisect_right(self._cued_sorted, memory.support)
            places = sorted(self._cued_order[start:])
        else:
            places = [place for place in _places_of(self._cued_places, self._reach(memory))
                      if self._cued_supports[place] > memory.support]
        own: dict[str, list[tuple[int, int]]] = {}
        for evidence_id, low, high in memory.quotes:
            own.setdefault(evidence_id, []).append((low, high))
        near = [part for part in (self._cued[place] for place in places) if (
            part.span is None or part.span[0] not in own or not any(
                low < part.span[2] and part.span[1] < high for low, high in own[part.span[0]]))]
        if near:
            found.extend(part.key for part, value in zip(
                near, self._cosines(memory, near), strict=True)
                if value >= self._correction_cosine)
        return found


@dataclass(frozen=True, slots=True)
class Drawn:
    """The memories delivered with the user parts that quote-source them (`draw_quoting`).

    Attributes:
        memories: Each memory to deliver, with the score it takes: the part's, or None for
            its own.
        dropped: The parts not delivered: every open memory quoting them is ``past``.
    """

    memories: tuple[tuple[str, Decimal | None], ...]
    dropped: frozenset[str]


def draw_quoting(
    parts: Sequence[tuple[str, Decimal]], quoting: Mapping[str, Sequence[str]],
    status: Mapping[str, Status], relevances: Mapping[str, Decimal], chosen: Collection[str],
) -> Drawn:
    """The memories a delivered user part brings with it.

    The part matched the query, and the memories quoting it state what it said. When every
    one of them no longer holds or is questioned (not ``current``), the part is only about
    them: they are delivered at the part's score with their statuses, so its words never
    stand without them ("Hi! 我住在杭州" beside the past Hangzhou memory and, above it, what
    replaced it), and a part whose memories are all ``past`` is not delivered. When the part
    also states what still holds, the query may have matched another of its clauses ("我叫
    周以宁，在上海做数据工程师，住在上海静安区" for "我做什么工作？"): a memory quoting it is
    delivered only when its own relevance reaches `RELEVANCE_FLOOR` (though not the share
    of the best match, `RELATIVE_SHARE`), with its own score, and the part stays.

    Args:
        parts: The delivered user parts with their scores, in rank order.
        quoting: The open memories quoting each part.
        status: The status of every memory in ``quoting`` (`StandingReader.read`).
        relevances: Each memory's own `relevance`.
        chosen: The memories already delivered.

    Returns:
        The memories to add and the parts to drop.
    """
    taken = set(chosen)
    memories: list[tuple[str, Decimal | None]] = []
    dropped: set[str] = set()
    for part, score in parts:
        keys = quoting.get(part, ())
        if not keys:
            continue
        sole = all(status[key] != "current" for key in keys)
        if all(status[key] == "past" for key in keys):
            dropped.add(part)
        for key in keys:
            if key in taken:
                continue
            if sole:
                memories.append((key, score))
            elif relevances[key] >= RELEVANCE_FLOOR:
                memories.append((key, None))
            else:
                continue
            taken.add(key)
    return Drawn(tuple(memories), frozenset(dropped))


def recency_order(
    hits: Sequence[AgentHit], replacers: Mapping[str, tuple[str, ...]], *,
    statements_first: bool = True,
) -> list[AgentHit]:
    """Order delivered candidates by score, statements first, replacements above.

    1. By score; every memory, then every Evidence part, each in score order (unless
       ``statements_first`` is False: a query asking what the assistant said).
    2. A memory, then a user part, that replaces or may replace a hit ranked above it
       (`Standing.replacers`) goes directly above the highest such hit, taking its score
       when that is higher; a user part does so only for a memory that no delivered
       memory replaces.

    Args:
        hits: The candidates, any order; assistant parts must already be dropped.
        replacers: What replaces or may replace each memory (`StandingReader.read`).
        statements_first: Put every memory before every Evidence part.

    Returns:
        The ordered hits.

    Raises:
        ValueError: When two hits share a key.
    """
    ranked = sorted(hits, key=lambda hit: -hit.final)
    order = [hit for hit in ranked if hit.kind == "memory"] + [
        hit for hit in ranked if hit.kind == "evidence"] if statements_first else ranked
    replaced: dict[str, set[str]] = {}
    for older, newer in replacers.items():
        for key in newer:
            replaced.setdefault(key, set()).add(older)
    movers = [hit for hit in order if hit.kind == "memory" and hit.key in replaced] + [
        hit for hit in order if hit.kind == "evidence" and hit.key in replaced]
    shown = {hit.key for hit in order if hit.kind == "memory"}
    # Each hit's place, kept up to date as hits move up.
    where = {hit.key: place for place, hit in enumerate(order)}
    if len(where) != len(order):
        raise ValueError("recency_order needs hits of distinct keys")
    answered: dict[str, bool] = {}

    def unanswered(key: str) -> bool:
        """Whether no delivered memory replaces the memory ``key``."""
        found = answered.get(key)
        if found is None:
            found = answered[key] = not any(other in shown for other in replacers.get(key, ()))
        return found

    for hit in movers:
        index = where[hit.key]
        above = [place for key in replaced[hit.key] if (place := where.get(key)) is not None
                 and place < index and (hit.kind == "memory" or unanswered(key))]
        if above:
            first = min(above)
            moved = order.pop(index)
            target = order[first]
            order.insert(first, replace(moved, final=max(moved.final, target.final)))
            for place in range(first, index + 1):
                where[order[place].key] = place
    return order


def unstated_parts(
    hits: Iterable[AgentHit], quotes: Callable[[str], Iterable[tuple[str, int, int]]],
) -> frozenset[str]:
    """The Evidence parts among ``hits`` whose words the scope's statements do not carry.

    `collapse` passes a part over when the memories delivered before it quote
    `COVERED_SHARE` of its bytes: its statements stand for it. By the same measure over
    every memory the read may show, a part quoted less than that holds words only the
    original text can deliver.

    Args:
        hits: The candidates of one read; only a part has a ``span``.
        quotes: The quote spans of the memories a read may show that quote a part, by
            the part's id.

    Returns:
        The ids of those parts.
    """
    return frozenset(
        hit.key for hit in hits
        if (span := hit.span) is not None and span[2] > span[1]
        and _covered(span, quotes(hit.key)) < COVERED_SHARE * (span[2] - span[1]))


def _covered(span: tuple[str, int, int], quotes: Iterable[tuple[str, int, int]]) -> int:
    """Bytes of ``span`` that the quotes cover (overlaps merged)."""
    evidence, start, end = span
    ranges = sorted((max(start, low), min(end, high)) for other, low, high in quotes
                    if other == evidence and low < end and start < high)
    covered, reach = 0, start
    for low, high in ranges:
        low = max(low, reach)
        if high > low:
            covered += high - low
            reach = high
    return covered


def quoted_share(span: tuple[str, int, int], quotes: Iterable[tuple[str, int, int]]) -> float:
    """The share of a part's bytes (``span``) that the quotes cover, overlaps merged."""
    size = span[2] - span[1]
    return _covered(span, quotes) / size if size > 0 else 0.0


def overlaps(span: tuple[str, int, int], quotes: Iterable[tuple[str, int, int]]) -> bool:
    evidence, start, end = span
    return any(other == evidence and low < end and start < high for other, low, high in quotes)


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


@privacy_epoch.memo(maxsize=1 << 16)
def _echo_terms(text: str) -> frozenset[str]:
    """The `sparse_terms` of a part's text, memoized: `collapse` compares each part with
    every kept one."""
    return frozenset(sparse_terms(text))


def _echoes(hit: AgentHit, kept: Sequence[AgentHit]) -> bool:
    """An Evidence part repeating a kept part: most of its terms, or a quoted user part."""
    terms = _echo_terms(hit.text)
    for other in kept:
        if other.kind != "evidence":
            continue
        if _jaccard(terms, _echo_terms(other.text)) >= ECHO_JACCARD:
            return True
        if hit.role == "assistant" and other.role == "user":
            quoted = _normalized(" ".join(_QUOTED_LINE.findall(hit.text)))
            said = _normalized(other.text)
            if len(quoted) >= MIN_ECHO_CHARS and (quoted in said or said in quoted):
                return True
    return False


_QUANTITY: Final = re.compile(
    r"(?<!\S)(?P<minus>minus |−|-)?(?P<value>\d+(?:[.,]\d+)*|[a-z]+(?:-[a-z]+)?)"
    r"(?=[.,;:!?]*(?!\S))")
_DIGITS: Final = re.compile(r"(?<!\S)-?\d+\b")


def _quantity(match: re.Match[str]) -> str:
    """Keep identifiers, capitalization and leading zeros as written."""
    word = match["value"]
    if word in CARDINALS:
        word = str(CARDINALS[word])
    elif not word[0].isdecimal():
        return match[0]
    return ("-" if match["minus"] else "") + word


@privacy_epoch.memo(maxsize=1 << 12)
def _value_spelling(text: str) -> str | None:
    """Compare whole statements with the same clocks and signed counts in place."""
    if re.search(r"\d ?[^\W\d_]", text):
        for start, end in reversed(clock_value_spans(text)):
            text = text[:start] + text[start:end].replace(" ", "") + text[end:]
    spelled = _QUANTITY.sub(_quantity, text)
    return spelled if re.search(r"\d", spelled) else None


def _distinct(hit: AgentHit, other: AgentHit) -> bool:
    """A review link or a change in place distinguishes two otherwise similar facts."""
    if (hit.key in other.supersedes or hit.key in other.contradicts
            or other.key in hit.supersedes or other.key in hit.contradicts):
        return True
    if hit.text == other.text:
        return False
    first, second = _value_spelling(hit.text), _value_spelling(other.text)
    if first and second:
        if first == second:
            return False
        if _DIGITS.sub("#", first) == _DIGITS.sub("#", second):
            return True
    left = token_seq(whole_numbers(hit.text))
    right = token_seq(whole_numbers(other.text))
    if len(left) != len(right):
        return False
    # Keep function words in place. They bind values even when they carry no query weight.
    changes = [(a, b) for a, b in zip(left, right, strict=True) if word_stem(a) != word_stem(b)]
    if len(changes) == 1:
        a, b = changes[0]
        if a.isdecimal() != b.isdecimal():
            return a in CARDINALS or b in CARDINALS
        return a not in GENERIC and b not in GENERIC and not (a in STOP and b in STOP)
    # A moved phrase also moves its words. Exchanging values leaves the words in place.
    return bool(changes) and all(any(c.isdigit() for c in term)
                                 for pair in changes for term in pair)


def collapse(ranked: Sequence[AgentHit], count: int) -> list[AgentHit]:
    """Fill spare places after the main hits with distinct versions of similar facts."""
    kept, versions = separate_hits(ranked, count)
    return kept + versions[:count - len(kept)]


def separate_hits(
    ranked: Sequence[AgentHit], count: int,
) -> tuple[list[AgentHit], list[AgentHit]]:
    """Deliver at most ``count`` hits in rank order without near-duplicates.

    - A memory is passed over when a higher-ranked kept memory overlaps every one of
      its quote spans and states every content term it states (less `GENERIC`), with the
      same details.
    - Of memories with the same anchor and kind whose content terms reach
      `NEAR_SAME_JACCARD`, only the one with the newest support is delivered, and beside it
      an older one with a distinct value. Review links distinguish changes and conflicts.
    - An Evidence part is passed over when the quotes of the memories delivered before
      it cover `COVERED_SHARE` of its bytes (a memory delivered after it, or not at all,
      hides nothing).
    - An Evidence part is passed over when its sparse terms reach `ECHO_JACCARD` with a
      kept part, or when it is an assistant part whose ``> `` lines reproduce a kept user
      part.

    A passed-over hit's slot goes to the next candidate.

    Args:
        ranked: The candidates in delivery order.
        count: The most hits delivered.

    Returns:
        The main hits and the distinct alternatives, each in rank order.
    """
    memories = [hit for hit in ranked if hit.kind == "memory"]
    words = {hit.key: _statement_terms(hit.text) - GENERIC for hit in memories}
    # The near-same check compares only memories of one anchor and kind holding one of a
    # memory's rarest terms: a Jaccard of `NEAR_SAME_JACCARD` shares ``_least_shared`` of its
    # terms, so one of any ``n - _least_shared + 1`` of its ``n`` terms (prefix filtering).
    # The same one also holds each of its `written_values`: the shorter list is read.
    postings: dict[tuple[str, bool], dict[str, list[AgentHit]]] = {}
    spellings: dict[tuple[str, bool, str], list[AgentHit]] = {}
    for hit in memories:
        group = postings.setdefault((hit.anchor, hit.state), {})
        for term in words[hit.key]:
            group.setdefault(term, []).append(hit)
        spelling = _value_spelling(hit.text)
        if spelling is not None:
            spellings.setdefault((hit.anchor, hit.state, spelling), []).append(hit)

    def matches(hit: AgentHit) -> Iterator[AgentHit]:
        """Newer statements with the same subject and values, or an overlapping quote."""
        if spellings and (spelling := _value_spelling(hit.text)) is not None:
            for other in spellings.get((hit.anchor, hit.state, spelling), ()):
                if other.support > hit.support and other.text != hit.text:
                    yield other
        terms = words[hit.key]
        group = postings[(hit.anchor, hit.state)]
        rarest = sorted(terms, key=lambda term: (len(group.get(term, ())), term))
        values = written_values(hit.text)
        holding = [rarest[:len(terms) - _least_shared(NEAR_SAME_JACCARD, len(terms)) + 1],
                   *(word_forms(value) for value in values)]
        fewest = min(holding, key=lambda held: sum(len(group.get(term, ())) for term in held))
        for term in fewest:
            for other in group.get(term, ()):
                if (other.key != hit.key and other.support > hit.support
                        and _jaccard(words[other.key], terms) >= NEAR_SAME_JACCARD
                        and values <= {word_stem(held) for held in words[other.key]}
                        and keeps_signs(hit.text, other.text)):
                    yield other
        # A statement overlapping all quotes must overlap the first.
        if hit.quotes:
            for other in quoting.get(hit.quotes[0][0], ()):
                if (all(overlaps(quote, other.quotes) for quote in hit.quotes)
                        and words[hit.key] <= words[other.key]
                        and keeps_signs(hit.text, other.text)):
                    yield other

    quoting: dict[str, list[AgentHit]] = {}
    versions: list[AgentHit] = []
    quoted: list[tuple[str, int, int]] = []
    kept: list[AgentHit] = []
    for hit in ranked:
        if len(kept) == count:
            break
        if hit.kind == "memory":
            candidates = matches(hit)
            first = next(candidates, None)
            if first is None:
                kept.append(hit)
                quoted.extend(hit.quotes)
                for evidence_id in dict.fromkeys(quote[0] for quote in hit.quotes):
                    quoting.setdefault(evidence_id, []).append(hit)
            elif _distinct(hit, first) and all(_distinct(hit, other) for other in candidates):
                versions.append(hit)
            continue
        span = hit.span
        if span is not None and span[2] > span[1] and (
                _covered(span, quoted) >= COVERED_SHARE * (span[2] - span[1])):
            continue
        if _echoes(hit, kept):
            continue
        kept.append(hit)
    return kept, versions


def non_increasing[T](items: Sequence[T], score: Callable[[T], Decimal],
                      rescored: Callable[[T, Decimal], T]) -> list[T]:
    """The items with each score lowered to at most the one before it."""
    result: list[T] = []
    ceiling: Decimal | None = None
    for item in items:
        value = score(item)
        if ceiling is not None and value > ceiling:
            item = rescored(item, ceiling)
            value = ceiling
        result.append(item)
        ceiling = value
    return result


def request_ranges(
    text: str, requests: Callable[[str], Sequence[str]],
    reach: Callable[[str], int | None] = len,
) -> tuple[list[tuple[int, int]], list[str]]:
    """The byte ranges of a user part's forget requests and what they ask to forget.

    Args:
        text: The part's text.
        requests: The statements a text, read as one user message, asks to forget.
        reach: Where the request of a request sentence ends in it (characters); the whole
            sentence by default. A clear replacement said after the request in the same
            sentence ("Forget my old address, I live at 27 Birch Lane now.") stays readable.

    Returns:
        The requests' UTF-8 byte ranges within ``text`` and their statements.
    """
    if not requests(text):
        return [], []
    ranges: list[tuple[int, int]] = []
    asked: list[str] = []
    for start, end in request_sentences(text):
        found = requests(text[start:end])
        if found:
            stop = start + (reach(text[start:end]) or end - start)
            ranges.append((len(text[:start].encode("utf-8")), len(text[:stop].encode("utf-8"))))
            asked.extend(found)
    if not ranges:
        # A request that refers to an earlier sentence of its message: the whole part.
        ranges.append((0, len(text.encode("utf-8"))))
        asked.extend(requests(text))
    return ranges, asked


def replacement_ranges(
    text: str, requests: Callable[[str], Sequence[str]], reach: Callable[[str], int | None],
) -> list[tuple[int, int]]:
    """The UTF-8 byte ranges of a user part told after a request in the request's own
    sentence: the clear replacement ("..., I live at 27 Birch Lane now.") `request_ranges`
    leaves readable, a fact the user told with the request, not a restatement of it."""
    if not requests(text):
        return []
    found: list[tuple[int, int]] = []
    for start, end in request_sentences(text):
        sentence = text[start:end]
        stop = reach(sentence) if requests(sentence) else None
        if stop is not None and stop < len(sentence.rstrip()):
            found.append((len(text[:start + stop].encode("utf-8")),
                          len(text[:end].encode("utf-8"))))
    return found


def kind_factor(role: str | None, recalls_assistant: bool) -> Decimal | None:
    """The share of its fused score an Evidence part keeps; None when it is dropped."""
    if role == "assistant":
        return ASSISTANT_FACTOR if recalls_assistant else None
    return EVIDENCE_FACTOR


type ParsedRange = tuple[int, int, int, tuple[tuple[int, int], ...]]
"""A request the parse settled in a user message: UTF-8 byte offsets in the message of the
request (start, end), the end of its sentence (what the user told with it runs from the
request's end to there) and its asked quotes."""


def parsed_ranges(
    text: str, byte_start: int, parsed: Sequence[ParsedRange],
    held: Sequence[tuple[int, int]] = (),
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[str]]:
    """What one part of a message the request parse settled shows of its requests
    (``AgentContext.parsed``): the requests' and what was told with them's byte ranges in the
    message, clipped to the part (``byte_start`` is the part's in the message), and the
    asked quotes the part holds whole. The range of a request the stored part withholds whole
    (``held``, its withheld ranges) is left out: no reader is shown it, so the rest of the part
    stays readable."""
    data = text.encode("utf-8")
    low, high = byte_start, byte_start + len(data)
    requests: list[tuple[int, int]] = []
    told: list[tuple[int, int]] = []
    asked: list[str] = []
    for start, end, stop, quotes in parsed:
        if max(start, low) < min(end, high) and not any(
                first <= max(start, low) and min(end, high) <= last for first, last in held):
            requests.append((max(start, low), min(end, high)))
        if max(end, low) < min(stop, high):
            told.append((max(end, low), min(stop, high)))
        asked += [data[first - low:last - low].decode("utf-8", "replace")
                  for first, last in quotes if low <= first and last <= high]
    return requests, told, asked


@dataclass(frozen=True, slots=True)
class AgentContext:
    """A committed shadow affects raw replies in Search only."""

    replies: ForgetShadow = ForgetShadow()
    retaught: frozenset[str] = frozenset()


_FORGET_HINT: Final = re.compile(r"forget|remember|memor|record|notes|history|忘|记|清除",
                                 re.IGNORECASE)
"""Every request form names forgetting or remembering, or the memory, records, notes or
history it drops a fact from (``ingestion/forget_requests``)."""


def may_request(text: str) -> bool:
    """A cheap test that a text could hold a forget request (`AgentContext.requests`)."""
    return _FORGET_HINT.search(text) is not None
