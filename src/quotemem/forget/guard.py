"""Check proposed forget edits and citation boundaries against original text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from quotemem.core import forget_reword
from quotemem.core.ended_parts import replaced_part
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_cut import (
    _CARRIED,  # pyright: ignore[reportPrivateUsage]
    bound_lists,
    enumerations,
    list_bounds,
    optional_details,
    statement_without,
)
from quotemem.core.forget_detail import (
    _EN_ORDINALS,  # pyright: ignore[reportPrivateUsage]
    _FIRST_PERSON,  # pyright: ignore[reportPrivateUsage]
    _HAN_ONE,  # pyright: ignore[reportPrivateUsage]
    _LEAD,  # pyright: ignore[reportPrivateUsage]
    _MEMORY,  # pyright: ignore[reportPrivateUsage]
    _ZH_NUMBER,  # pyright: ignore[reportPrivateUsage]
    _number,  # pyright: ignore[reportPrivateUsage]
    _thing_words,  # pyright: ignore[reportPrivateUsage]
    attribute_reworded,
    quote_ranges,
    workplace_values,
)
from quotemem.core.forget_left import (
    _AUXILIARIES,  # pyright: ignore[reportPrivateUsage]
    _CLAUSE_CUT,  # pyright: ignore[reportPrivateUsage]
    _MODIFIERS,  # pyright: ignore[reportPrivateUsage]
    _PLACE_BEFORE,  # pyright: ignore[reportPrivateUsage]
    _PLACE_WORD,  # pyright: ignore[reportPrivateUsage]
    _WHEN,  # pyright: ignore[reportPrivateUsage]
    tells_now,
    user_verb,
    verb_stem,
)
from quotemem.core.forget_match import (
    _HAN_TIE_WORD,  # pyright: ignore[reportPrivateUsage]
    _ORDER,  # pyright: ignore[reportPrivateUsage]
    _QUOTED_HAN_TIE,  # pyright: ignore[reportPrivateUsage]
    _TOLD_NAME,  # pyright: ignore[reportPrivateUsage]
    TIES,
    chain_ties,
    direct_user_tie,
    negated,
    quote_tie_conflict,
    tied_name,
    told_tie,
)
from quotemem.core.forget_parts import BEARER, NAME, RELATION, VALUE, Part, Parts
from quotemem.core.forget_reword import (
    _ASSIGNS,  # pyright: ignore[reportPrivateUsage]
    _BARE,  # pyright: ignore[reportPrivateUsage]
    _DANGLING,  # pyright: ignore[reportPrivateUsage]
    _ENDED_AND,  # pyright: ignore[reportPrivateUsage]
    _HAN_LIGHT,  # pyright: ignore[reportPrivateUsage]
    _KINDS,  # pyright: ignore[reportPrivateUsage]
    _STARTS,  # pyright: ignore[reportPrivateUsage]
    _SUBJECT_GAP,  # pyright: ignore[reportPrivateUsage]
    _article,  # pyright: ignore[reportPrivateUsage]
    _ending,  # pyright: ignore[reportPrivateUsage]
    _escaped,  # pyright: ignore[reportPrivateUsage]
    _field_prefixes,  # pyright: ignore[reportPrivateUsage]
    _listing,  # pyright: ignore[reportPrivateUsage]
    _retirements,  # pyright: ignore[reportPrivateUsage]
    _runs,  # pyright: ignore[reportPrivateUsage]
    _value_form,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.forgotten_names import (
    NAME_LINK,
    NEUTRAL,
    USER_TIE_PREFIX,
    denial_start,
    gives_name,
    occurrences,
    tie_of,
)
from quotemem.core.judge_structure import (
    _APPOSITIVE_SUBJECT,  # pyright: ignore[reportPrivateUsage]
    _IDENTIFIED_SUBJECT,  # pyright: ignore[reportPrivateUsage]
    _PLACE_PREPOSITIONS,  # pyright: ignore[reportPrivateUsage]
    _PREPOSITIONS,  # pyright: ignore[reportPrivateUsage]
    _RECURRENCE,  # pyright: ignore[reportPrivateUsage]
    _SELF,  # pyright: ignore[reportPrivateUsage]
    _SELF_GRAMMAR,  # pyright: ignore[reportPrivateUsage]
    _SINGLE_ATTRIBUTE,  # pyright: ignore[reportPrivateUsage]
    _self_words,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.placement import denying_more, place
from quotemem.core.privacy import clause_pieces, clause_separator, clause_words
from quotemem.core.recall_agent import request_sentences
from quotemem.core.relearn import (
    _HAN_LINKING,  # pyright: ignore[reportPrivateUsage]
    _HAN_PRONOUN,  # pyright: ignore[reportPrivateUsage]
    other_person,
)
from quotemem.core.statement import folded, own_token, token_seq, token_spans
from quotemem.forget.request_record import UnitV1
from quotemem.store.forget_admission import (
    _HAN_PLACE,  # pyright: ignore[reportPrivateUsage]
    _HAN_TIME,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.store.readable_effect import remaining


def _continuous(needle: list[str], haystack: list[str]) -> list[int] | None:
    """A single intact occurrence takes precedence over any gapped reconstruction."""
    if not needle:
        return None
    size = len(needle)
    starts = (i for i, word in enumerate(haystack)
              if word == needle[0] and haystack[i:i + size] == needle)
    start = next(starts, None)
    if start is None or next(starts, None) is not None:
        return None
    return list(range(start, start + size))


def _positions(needle: list[str], haystack: list[str]) -> list[int] | None:
    """Compare the first and last possible monotone mappings, including repetitions."""
    if intact := _continuous(needle, haystack):
        return intact
    found: list[int] = []
    start = 0
    for word in needle:
        try:
            at = haystack.index(word, start)
        except ValueError:
            return None
        found.append(at)
        start = at + 1
    end = len(haystack)
    for index in reversed(range(len(found))):
        at = found[index]
        if haystack[at] in haystack[at + 1:end]:
            # A repeated connector belongs to the phrase immediately following it.
            # Taking the earlier occurrence would leave its object attached to a
            # stranded connector at the opposite boundary of the cut.
            if (not index or end == len(haystack) or at != found[index - 1] + 1
                    or haystack[at] not in _CARRIED
                    or haystack[end - 1] != haystack[at]
                    or haystack[at] in haystack[at + 1:end - 1]):
                return None
            found[index] = end - 1
        end = found[index]
    return found or None


def _agreement(word: str) -> str:
    if word in _AUXILIARIES:
        word = _SELF_GRAMMAR.get(word, word)
    stem = verb_stem(word)
    if word.endswith("s") and (word.startswith(stem) or word.endswith("ies")):
        return stem
    return word


def coordinated_subject(before: str, after: str, people: Sequence[Sequence[str]]) -> bool:
    """A pair of named subjects can share a single present-tense predicate."""
    old, new = token_seq(before), token_seq(after)
    if (len(people) != 2 or len(old) != 4 or len(new) != 2
            or old[1] not in forget_reword.LIST_JOINS or old[0] == old[2]
            or new[0] not in (old[0], old[2]) or new[1] == old[3]
            or not new[1].startswith(old[3]) or _agreement(new[1]) != old[3]):
        return False
    return all(any(token_seq(name) == [word] for name in aliases)
               for word, aliases in zip((old[0], old[2]), people, strict=True))


def _speaker_verb(spoken: list[tuple[str, int, int]], text: str, start: int) -> bool:
    """Follow the subject reader through modifiers, stopping at a clause break."""
    for word, low, high in reversed(spoken[-10:]):
        if not text[high:start].isspace():
            return False
        if word not in _MODIFIERS:
            return word == _SELF
        start = low
    return False


def _spoken(text: str) -> list[tuple[str, int, int]]:
    """Keep original character positions through the judge's speaker correspondence."""
    owner = token_seq(USER_TIE_PREFIX)
    speaker = owner[:-1]
    plural = [*speaker, *token_seq("and others")]
    spans = token_spans(text, original=True)
    tokens = [word for word, _, _ in spans]
    spoken: list[tuple[str, int, int]] = []
    at = 0
    while at < len(spans):
        word, low, high = spans[at]
        if own_token(word):
            if _MEMORY.fullmatch("".join(tokens[at:at + 2])):
                spoken.append((_SELF, low, spans[at + 1][2]))
                at += 2
                continue
            if _FIRST_PERSON.fullmatch(word):
                word = _SELF
            spoken.append((word, low, high))
            at += 1
            continue
        if tokens[at:at + len(owner)] == owner:
            at += len(owner)
            spoken.append((USER_TIE_PREFIX, low, spans[at - 1][2]))
            continue
        if tokens[at:at + len(speaker)] == speaker:
            # The collective subject in judge_structure.repeated_predicate
            # occupies one pronoun position, distinct from the speaker alone.
            if (at == 0 and tokens[:len(plural)] == plural and len(tokens) > len(plural)
                    and text[low:spans[len(plural) - 1][2]].casefold().split() == plural):
                at = len(plural)
                spoken.append(("we", low, spans[at - 1][2]))
                continue
            at += len(speaker)
            spoken.append((_SELF, low, spans[at - 1][2]))
            continue
        at += 1
        forms = _self_words(word, reporter=None, source=True)
        if forms and forms[0] == _SELF:
            spoken.append((USER_TIE_PREFIX if forms[1:] == owner[len(speaker):]
                           else "".join(forms), low, high))
            if at < len(spans) and text[high:spans[at][1]] in ("'", "’"):
                _, start, end = spans[at]
                joined = _self_words(text[low:end], reporter=None, source=True)
                if len(joined) == 2 and joined[0] == _SELF and joined[1] in _AUXILIARIES:
                    spoken.append((_agreement(joined[1]), start, end))
                    at += 1
            continue
        if _speaker_verb(spoken, text, low):
            word = _agreement(word)
        spoken.append((word, low, high))
    return spoken


def _words(text: str) -> list[str]:
    return [word for word, _, _ in _spoken(text)]


def _reported_verb(required: list[str], words: list[str]) -> list[int] | None:
    """A cited relative repeats the speaker's verb and object in another tense."""
    if (len(required) < 4 or required[0] != USER_TIE_PREFIX or required[1] not in TIES
            or not clause_words(required[3])):
        return None
    subject, verb, obj = required[1:4]
    stem = verb_stem(verb)
    if words[:3] != [_SELF, stem, obj]:
        return None
    forms = [i for i in range(4, len(words) - 1) if words[i - 1] == subject
             and words[i + 1] == obj and verb_stem(words[i]) == stem]
    if len(forms) != 1:
        return None
    at = forms[0]
    return _positions(required, [*words[:at], verb, *words[at + 1:]])


def _aligned(
    required: list[str], sentence: str, spans: list[tuple[str, int, int]],
) -> list[int] | None:
    """Do not take a modifier or predicate across the boundary of its own clause."""
    places = _positions(required, [word for word, _, _ in spans])
    if places:
        for left, right in zip(places, places[1:], strict=False):
            if left + 1 < right:
                gap = sentence[spans[left][2]:spans[right][1]]
                if negated(gap) or _CLAUSE_CUT.search(gap):
                    return None
    return places


def _symbols(text: str) -> list[str]:
    return [c for c in text if unicodedata.category(c).startswith("S")]


def same_statement(left: str, right: str) -> bool:
    """Recognize a complete repetition, allowing speaker and verb agreement."""
    words = _words(left)
    return bool(words and words == _words(right) and negated(left) == negated(right)
                and _symbols(left) == _symbols(right))


def _same_tie(statement: str, sentence: str, spans: list[tuple[str, int, int]]) -> bool:
    """A direct naming and its inverse bind the same two ordered constituents."""
    if not spans or spans[0][0] != USER_TIE_PREFIX:
        return False
    apposed = _APPOSITIVE_SUBJECT.fullmatch(statement.rstrip("."))
    if apposed and _words(statement[apposed.end("name") + 1:])[:1] == [USER_TIE_PREFIX]:
        identified = _IDENTIFIED_SUBJECT.fullmatch(sentence.rstrip("."))
        if identified and apposed.groupdict() == identified.groupdict():
            return True
    naming = tied_name(statement) or told_tie(statement, any_tie=True)
    spoken = USER_TIE_PREFIX.capitalize() + sentence[spans[0][2]:].strip().rstrip(".") + "."
    return naming is not None and naming == (
        tied_name(spoken) or told_tie(spoken, any_tie=True))


def naming_assertion(claims: Iterable[str], text: str) -> bool:
    """A whole naming assertion can be read in either direction, with no other predicate."""
    return (not negated(text) and len(list(NAME_LINK.finditer(text))) == 1
            and any(tied_name(claim) and _same_tie(claim, text, _spoken(text))
                    for claim in claims))


def _short_subject(statement: str, claim: list[str], words: list[str]) -> bool:
    """A named subject can stand alone before its unchanged finite predicate."""
    if (len(words) < 3 or len(claim) < len(words) + 2 or claim[0] != words[0]
            or claim[1] not in _STARTS or words[1] not in _AUXILIARIES
            or claim[-len(words) + 1:] != words[1:]):
        return False
    descriptor = claim[1:-len(words) + 1]
    return (statement[:1].isupper() and not any(w in _AUXILIARIES for w in descriptor)
            and not _CLAUSE_CUT.search(" ".join(descriptor)) and not negated(" ".join(descriptor)))


def _name_start(quote: str, role: str, start: int, end: int) -> int:
    """Keep a naming connector with its object only for an exact naming phrase."""
    prefix = quote[:start]
    begin = 0
    if match := _QUOTED_HAN_TIE.fullmatch(prefix):
        roles = chain_ties(role)
        if len(roles) != 1 or direct_user_tie(prefix) != roles:
            return start
        begin = match.end("chain")
    link = prefix[begin:].strip().removeprefix(_ASSIGNS.lstrip())
    if NAME_LINK.fullmatch(link) and gives_name(
            quote[begin:end], quote[start:end], initial=True):
        return begin
    return start


def _asserts_ownership(noun: str, statement: str) -> bool:
    subject = USER_TIE_PREFIX.capitalize().partition("'")[0]
    return statement == f"{subject} has {_article(noun)} {noun}."


def _role_end(statement: str, quote: str) -> int | None:
    """Protect just the owner and noun in a direct naming of an existing thing."""
    noun = statement.rstrip(".").rpartition(" ")[-1]
    if not noun or not _asserts_ownership(noun, statement) or negated(quote):
        return None
    link = NAME_LINK.search(quote)
    if not link or not link.start() or not _QUOTED_HAN_TIE.fullmatch(quote[:link.end()]):
        return None
    name = quote[link.end():].rstrip("。.")
    if not re.fullmatch(_TOLD_NAME, name) and not (name.isascii() and name.isalpha()):
        return None
    begin = _name_start(quote, noun, link.end(), link.end() + len(name))
    return begin if begin == link.start() else None


def _quoted_identifier(statement: str, quote: str) -> tuple[int, int] | None:
    """Bind just a verbatim code in a single translated field assignment."""
    if (negated(statement) or negated(quote) or len(clause_pieces(quote)) != 1
            or len(clause_pieces(statement)) != 1 or not _FIRST_PERSON.match(quote)):
        return None
    tokens = token_spans(quote, original=True)
    if not tokens or not all(own_token(w) and not w.isnumeric() for w, _, _ in tokens[:-1]):
        return None
    _, start, end = tokens[-1]
    code = quote[start:end]
    if (not code.isascii() or not code.isalnum() or not any(c.isdigit() for c in code)
            or not any(c.isalpha() for c in code) or statement.count(code) != 1
            or not statement.isascii() or not forget_reword.assigns_only(statement, code)
            or any(c.isdigit() for c in statement.replace(code, ""))
            or not quote[:start].rstrip().endswith(_field_prefixes("")[1])):
        return None
    return start, end


def bound_spans(
    statement: str, quote: str, span: QuoteSpanV1, *, protect: bool = False, told: bool = True,
) -> tuple[QuoteSpanV1, ...]:
    """Locate the assertion's own runs. Protection also has to cover the subject's role.

    The grammar reads the exact words. What it cannot align is placed by its stems, when the
    quote shows all of them (`place`). Stems do not say of whom it is told, so that needs a
    quote ``told`` to state the assertion: one its memory cites, or a voted repeat.
    """
    if len(quote.encode()) != span.byte_end - span.byte_start:
        return ()
    if protect and (end := _role_end(statement, quote)):
        return (span.model_copy(update={"byte_end": span.byte_start + len(quote[:end].encode())}),)
    claim = _words(statement)
    matches: list[list[tuple[int, int]]] = []
    for low, high in request_sentences(quote):
        sentence = quote[low:high]
        if protect:
            # Protect just the prefix of a marked contrast when it says
            # the entire retained claim, using the original character cut.
            boundary, _, marked = _ending(sentence)
            if (boundary > 0 and (marked or forget_reword.contrast_tail(sentence))
                    and (same_statement(statement, sentence[:boundary]) or _same_tie(
                        statement, sentence[:boundary], _spoken(sentence[:boundary])))):
                matches.append([(low, low + boundary)])
                continue
        spans = _spoken(sentence)
        words = [word for word, _, _ in spans]
        if negated(statement) != negated(sentence) and not contrast_cut(statement, sentence):
            continue
        # A citation may begin at the named subject, omitting an apposition.
        sub = _continuous(words, claim)
        symbols = _symbols(sentence)
        if ((not symbols or symbols == _symbols(statement))
                and (sub and clause_words(sentence) or _same_tie(statement, sentence, spans)
                     or _short_subject(statement, claim, words))):
            matches.append([(low, high)])
            continue
        positions = list(range(len(words))) if sub else _aligned(claim, sentence, spans)
        if positions is None and told and not protect and (report := _reported_verb(claim, words)):
            # Only a modifier of the role can intervene. Never add another speaker's object.
            gap = sentence[spans[report[0]][2]:spans[report[1]][1]]
            if (report[-1] - report[1] != len(report) - 2 or other_person(gap, token_seq(gap))
                    or negated(gap) or _CLAUSE_CUT.search(gap)):
                return ()
            positions = report
        if positions is None:
            continue
        # A gap never licenses the intervening characters or even their separators.
        runs: list[tuple[int, int]] = []
        previous = -2
        for at in positions:
            _, start, end = spans[at]
            if previous + 1 == at and not _symbols(sentence[spans[previous][2]:start]):
                runs[-1] = runs[-1][0], low + end
            else:
                runs.append((low + start, low + end))
            previous = at
        matches.append(runs)
    if not matches and not protect and (identifier := _quoted_identifier(statement, quote)):
        matches.append([identifier])
    tie = tie_of(statement)
    if not matches and not protect and not negated(quote) and tie:
        # A pure naming can identify a single name in a list. It does not own
        # the shared description or any other participant in the citation.
        name, role = tie
        places = occurrences(name, quote)
        description = role.removeprefix(USER_TIE_PREFIX)
        if len(places) == 1 and not quote_tie_conflict((quote,), name, description):
            start, end = places[0]
            if quote[start:end] == name:
                matches.append([(_name_start(quote, description, start, end), end)])
    if len(matches) > 1 and same_statement(statement, quote):
        # A single cited assertion can itself cover several sentence ranges.
        # No partial or repeated occurrence authorizes the intervening bytes.
        return (span,)
    if (told and not matches and tie is None
            and not (placed := place(quote, statement)).missing):
        return tuple(span.model_copy(update={
            "byte_start": span.byte_start + start, "byte_end": span.byte_start + end})
            for start, end in (placed.held if protect else placed.own))
    if len(matches) != 1:
        return ()
    runs = matches[0]
    if not protect:
        # What denies something beside the claim as well stays: "never" of "I never drink wine
        # or beer". So does, apart from the words it goes with, a pronoun.
        runs = [(start + len(said) - len(said.lstrip()), start + len(said.rstrip()))
                for start, end in remaining(runs, denying_more(quote, runs))
                if clause_words(said := quote[start:end])] or runs
    return tuple(QuoteSpanV1(
        evidence_id=span.evidence_id,
        byte_start=span.byte_start + len(quote[:start].encode()),
        byte_end=span.byte_start + len(quote[:end].encode()),
    ) for start, end in runs)


def contrast_cut(before: str, after: str) -> bool:
    """Recognize only the exact retained wording of an established contrast."""
    if _contrast_survivor(before, after):
        return True
    # A change of value may set apart the departure within the predicate.
    # Require its complete, unique range and retain both sides verbatim.
    if not clause_words(after) or negated(before) or negated(after):
        return False
    part = replaced_part(before)
    if (not part or part[0] != after or not part[1]
            or before.casefold().count(part[1].casefold()) != 1):
        return False
    left, _, right = before.partition(part[1])
    return bool(token_seq(left) and token_seq(right) and left.rstrip() + right == after)


def _contrast_survivor(before: str, after: str) -> bool:
    """Only an explicit contrast can license a shorter clause or a change of polarity."""
    if not clause_words(after):
        return False
    tail = forget_reword.contrast_tail(before)
    if tail and tail[0].rstrip(".") == after.rstrip("."):
        return True
    if denied_bearer(before, after):
        return True
    if any(match.end() == len(before) and before[:match.start()].rstrip() == after.rstrip(".")
           for match in _retirements(before)):
        return True
    # An independently ended last clause can repeat the whole predicate.
    # The earlier clause must remain in full, including its original polarity.
    if negated(before) and before.startswith(after.rstrip(".。")):
        replacement = replaced_part(before)
        if (replacement and replacement[0] == after and negated(replacement[1])
                and before.rstrip(".。").endswith(replacement[1])):
            return True
    if any(match.start() > 0 and clause_separator(before[:match.start()].rstrip()[-1:])
           and before[:match.start()].rstrip(" ，,。") == after.rstrip(" 。.")
           and not token_seq(before[match.end():])
           for match in forget_reword.HAN_CONTRAST.finditer(before)):
        return True
    denied = forget_reword.denied_list(before)
    return denied is not None and forget_reword.without_denied(before, denied) == after


def denied_bearer(before: str, after: str) -> bool:
    """A relative clause can deny that a namesake is the user's other relation."""
    kept = after.rstrip(".。")
    if not before.startswith(kept) or not NAME_LINK.search(kept):
        return False
    lead, sep, role = before[len(kept):].rstrip(".。").partition(USER_TIE_PREFIX)
    start = denial_start(lead)
    if not sep or start is None:
        return False
    join = lead[:start].strip(", ")
    if not join.endswith(_ASSIGNS.rstrip()) or not _CLAUSE_CUT.fullmatch(
            " " + join.removesuffix(_ASSIGNS.rstrip()) + " "):
        return False
    description, _, name = role.partition(" ")
    return bool(chain_ties(description) and name and kept.endswith(name)
                and re.fullmatch(_TOLD_NAME, name) and len(occurrences(name, before)) == 2
                and gives_name(kept, name))


def _existence(before: str, after: str) -> tuple[str, str] | None:
    """Only the name of the possessed thing may leave a direct naming."""
    naming = tied_name(before)
    if naming:
        return naming if forget_reword.thing_named(before, (naming[1],)) == after else None
    if told := told_tie(before, any_tie=True):
        return told if forget_reword.existence_of(before) == after else None
    # An unsegmented noun can be preserved verbatim in the same possession
    # frame without a dictionary entry for that kind of thing.
    owner = USER_TIE_PREFIX.capitalize()
    if not before.startswith(owner):
        return None
    noun, separator, name = before[len(owner):].removesuffix(".").partition(" is named ")
    if (not separator or not noun or not all(own_token(c) for c in noun)
            or not re.fullmatch(_TOLD_NAME, name)):
        return None
    return (noun, name) if _asserts_ownership(noun, after) else None


def _owned(description: str, name: str, text: str) -> bool:
    """Check the surviving owner and noun even if the name is already masked."""
    if negated(text) or quote_tie_conflict((text,), name, description):
        return False
    if _continuous(_words(USER_TIE_PREFIX + description), _words(text)):
        return True
    return _direct_owner(description, text.partition(name)[0])


def _direct_owner(description: str, prefix: str) -> bool:
    """Match a direct relationship across scripts without inferring modifiers or owners."""
    roles = chain_ties(description)
    words = token_seq(description)
    if (not roles or not words or len(words) > 2 or len(words) == 2
            and (words[0] not in _ORDER or roles == chain_ties(words[1]))):
        return False
    cited = direct_user_tie(prefix.rstrip() + " ")
    return bool(cited and cited <= roles)


def names_bearer(tie: tuple[str, str], clause: str) -> bool | None:
    """True for a current direct tie, False for a past naming, None without either."""
    description, name = tie
    if negated(clause):
        return None
    for start, end in occurrences(name, clause):
        if clause[start:end] != name:
            continue
        prefix = clause[:start]
        # When the name is the subject, the tense follows it.
        if not prefix.strip() and not tells_now(clause[end:]):
            return False
        direct = _direct_owner(description, _HAN_ONE.sub("", prefix))
        if not direct and not gives_name(clause[:end], name):
            continue
        # The copula carries the tense of the naming, even before a later predicate.
        if not tells_now(NAME_LINK.sub("", prefix)):
            return False
        if direct:
            return True
    return None


def _attribute_support(before: str, after: str, quotes: Sequence[str]) -> bool:
    """Verify a direct possession or naming after stripping only a recognized attribute."""
    naming = tied_name(after)
    link = NAME_LINK.search(after)
    bare = after[:link.start()].strip() + "." if link else after
    if not naming and not _asserts_ownership(bare.rstrip(".").rpartition(" ")[-1], bare):
        return False
    change = attribute_reworded(before, after)
    if change is None:
        return False
    detail, values = change
    noun = detail.thing
    if not noun or not (_asserts_ownership(noun, bare) or naming and naming[0] == noun):
        return False
    _, forms = _thing_words(noun)
    # A citation can separate an attributed noun from its explicit naming.
    # Only join an adjacent naming fragment, never two independent assertions.
    candidates = list(quotes)
    if len(quotes) == 2 and naming and NAME_LINK.match(quotes[1]):
        candidates.append("".join(quotes))
    for text in candidates:
        if not text or negated(text):
            continue
        if same_statement(before, text) or same_statement(after, text):
            return True
        remaining = text
        for start, end in reversed(quote_ranges(text, values, detail)):
            remaining = remaining[:start] + remaining[end:]
        remaining = " ".join(remaining.split()).rstrip(".。")
        if _same_tie(after, remaining, _spoken(remaining)):
            return True
        if link and _asserts_ownership(noun, bare):
            # Match the entire attributed object including its name. The
            # original head already supplies its unchanged possession frame.
            if _MEMORY.match(after) and after.endswith(" " + remaining + ".") and (
                    remaining.startswith(_article(noun) + " " + noun + " ")
                    and NAME_LINK.search(remaining)):
                return True
            continue
        if not naming and _role_end(after, remaining) is not None:
            return True
        if naming:
            if not remaining.endswith(naming[1]):
                continue
            prefix = remaining.removesuffix(naming[1])
            link = NAME_LINK.search(prefix)
            if not link or link.end() != len(prefix):
                continue
            remaining = prefix[:link.start()]
        elif same_statement(USER_TIE_PREFIX + noun, remaining):
            return True
        for form in forms:
            if remaining.endswith(form) and _LEAD.fullmatch(remaining.removesuffix(form)):
                return True
    return False


def _kind_witness(
    before: str, after: str, name: str, place_label: str | None,
) -> str | None:
    """Keep a place's class only when its complete suffix survives in the same position."""
    kind = forget_reword.kind_of(name)
    head, found, tail = before.partition(name)
    words = token_seq(head)
    suffix = next((s for s, _ in _KINDS if name.endswith(s) and len(name) > len(s)), None)
    if not kind and place_label and words and words[-1] in _PLACE_PREPOSITIONS:
        # A request can explicitly supply the noun that classifies a place.
        # Require that exact noun at the end of the original proper name.
        title, _, last = name.rpartition(" ")
        noun = last.casefold()
        if (title.istitle() and last.istitle() and last.isalpha()
                and noun in token_seq(place_label)):
            kind, suffix = f"{_article(noun)} {noun}", last
    if (not kind or not found or name in tail or not words
            or words[-1] not in _CARRIED and not _PLACE_WORD.search(head)
            or head + kind + tail != after):
        return None
    if not suffix or token_seq(name)[-len(token_seq(suffix)):] != token_seq(suffix):
        return None
    return head + suffix + tail


def _time_before_place(text: str, left: int, right: int) -> bool:
    """A complete calendar phrase can end in a numeral without taking a unit."""
    place = _HAN_PLACE.match(text, left)
    return bool(place and right > left + 1 and right <= place.end()
                and not text[right].isnumeric()
                and any(m.end() == left for m in _HAN_TIME.finditer(text, 0, left)))


def paired_member_sources(before: str, after: str, removed: str) -> tuple[str, ...]:
    """Reconstruct a pair's citation before and after masking one named companion.

    The same plural role must introduce exactly two distinct names. Only its
    number, the conjunction and the selected name can differ in the memory.
    """
    found = _listing(before, removed)
    if (not found or len(found[0]) != 2
            or any(own_token(t) for t in token_seq(before))):
        return ()
    pair, index = found
    first, second = pair
    prefix, suffix = before[:first.start], before[second.end:]
    if (not first.plural or second.tie or not first.tie.casefold().startswith(USER_TIE_PREFIX)
            or pair[index].name != removed or not user_verb(prefix)
            or token_seq(prefix)[-1] not in _CARRIED
            or any(len(occurrences(p.name, before)) != 1 for p in pair)):
        return ()
    kept = pair[1 - index].name
    if (before[first.end:second.start].strip() not in forget_reword.LIST_JOINS
            or after != prefix + first.tie.removesuffix("s") + " " + kept + suffix):
        return ()
    end = pair[index].end
    masked = before[:end - len(removed)] + before[end:]
    return before, masked, prefix + first.tie + " " + kept + suffix


def _joint_subject(
    before: str, after: str, removed: str, quotes: Sequence[str],
) -> bool:
    """Recognize a first-person list reordered by the original statement writer."""
    saved = forget_reword.coordinated_remainder(before, removed)
    if not saved or len(saved.retained_names) != 1:
        return False
    retained = saved.retained_names[0]
    name, rest = _words(removed), _words(retained)
    old, new = _words(before), _words(after)
    if len(new) <= 3 + len(rest) or new[0] != _SELF or new[1] not in forget_reword.LIST_JOINS:
        return False
    join = new[1:2]
    predicate = new[2 + len(rest):]
    if (new != [_SELF] + join + rest + predicate
            or old != [_SELF] + name + join + rest + predicate):
        return False
    # Match the complete source, both before and after withholding the
    # selected member. No adjacent predicate or different participant fits.
    return any(_words(text) in (name + rest + join + [_SELF] + predicate,
                                rest + join + [_SELF] + predicate)
               and _symbols(text) == _symbols(after) for text in quotes)


def _joint_translation(parts: list[str], index: int, quotes: Sequence[str]) -> bool:
    """Both named subjects must lead the same clause, in the same order.

    After masking the conjunction must still mark the missing member's position.
    The caller has already verified that the original predicate is unchanged.
    """
    first, _, second, predicate = parts
    if (len(quotes) != 1 or min(len(first), len(second)) < 2
            or not all(own_token(c) for c in first + second)
            or negated(predicate) != negated(quotes[0])):
        return False
    text = quotes[0].rstrip("。")
    for join in forget_reword.LIST_JOINS:
        if join.isascii() or text.count(join) != 1:
            continue
        subject = first + join + second
        if parts[index] not in text:
            subject = join + second if index == 0 else first + join
        rest = text.removeprefix(subject)
        if (rest != text and first not in rest and second not in rest
                and all(own_token(c) for c in rest) and len(clause_words(rest)) >= 2
                and len(clause_pieces(rest)) == len(clause_pieces(predicate)) == 1):
            return True
    return False


def _anonymous_member(before: str, after: str, quotes: Sequence[str]) -> bool:
    """Replacing one name by the neutral subject preserves a joint predicate."""
    parts = before.split(" ", 3)
    if (len(parts) != 4 or parts[1] not in forget_reword.LIST_JOINS
            or len(token_seq(parts[3])) < 2 or parts[0] == parts[2]
            or [parts[0], parts[2]] not in forget_reword.listed_names(before)):
        return False
    for index in (0, 2):
        if len(occurrences(parts[index], before)) != 1:
            continue
        kept = parts.copy()
        kept[index] = NEUTRAL if index else NEUTRAL.capitalize()
        if " ".join(kept) == after:
            del kept[index]
            return (any(same_statement(before, text) for text in quotes)
                    or same_statement(" ".join(kept), " ".join(quotes))
                    or _joint_translation(parts, index, quotes))
    return False


def _paired_objects(before: str, after: str, quotes: Sequence[str]) -> bool:
    """Two parallel objects share the same explicit finite verb on each track."""
    old, new = token_seq(before), token_seq(after)
    if (len(old) != 8 or len(new) != 5 or old[5] not in forget_reword.LIST_JOINS
            or old[3] != old[6] or old[3] not in _STARTS or old[4] == old[7]
            or not old[4].isalpha() or not old[7].isalpha()
            or new != old[:3] + old[6:] or not user_verb(before)
            or not _MEMORY.match(before)):
        return False
    return any(same_statement(before, q) or same_statement(after, q) for q in quotes) or (
        len(quotes) == 2 and same_statement(after, " ".join(quotes)))


def _list_gap(
    before: str, after: str, quotes: Sequence[str], positions: Sequence[int],
) -> int | None:
    """The first word of a list that ends the statement and loses some of its members. The
    citation, whole or in the pieces an earlier cut left of it, or the writer's surviving
    pieces must give the same list."""
    tokens = token_spans(before, original=True)
    gone = [at for at in range(len(tokens)) if at not in set(positions)]
    if not gone:
        return None
    # The list starts at the first removed word or at a remaining member before it.
    for first in range(gone[0], -1, -1):
        offset = tokens[first][1]
        text = before[offset:].rstrip(".。")
        bounds = list_bounds(text)
        if bounds is None:
            continue
        # A shared noun can follow the final member. No predicate may intervene at a comma.
        if (any(len(token_seq(word)) != 1 for word in bounds.words[:-1])
                or _CLAUSE_CUT.search(bounds.words[-1])
                or len(bounds.words) == 2 and len(token_seq(bounds.words[-1])) != 1):
            return None
        lost = {at for at, (low, _) in enumerate(bounds.spans)
                if any(tokens[word][1] == offset + low for word in gone)}
        if not lost or len(lost) == len(bounds.words) or bounds.lends_noun(lost):
            continue
        cuts = bounds.without(lost)
        edges = [0, *(offset + at for cut in cuts for at in cut), len(before)]
        pieces = [before[low:high] for low, high in zip(edges[::2], edges[1::2], strict=True)]
        if "".join(pieces) != after:
            continue
        spoken = [piece for piece in pieces if token_seq(piece)]
        if any(q.rstrip(".。").endswith(text) and same_statement(before, q)
               for q in (*quotes, " ".join(quotes))) or (
                len(quotes) == len(spoken) > 1 and all(
                    same_statement(piece, q) for piece, q in zip(spoken, quotes, strict=True))):
            return first
    return None


def _intact(
    before: str, after: str, positions: list[int], list_gap: int | None,
) -> bool:
    """Keep all original joins and refuse a cut that creates a new attachment."""
    old = token_spans(before, original=True)
    new = token_spans(after, original=True)
    if len(positions) != len(new):
        return False
    for i, at in enumerate(positions):
        _, start, end = old[at]
        _, low, high = new[i]
        if before[start:end].casefold() != after[low:high].casefold():
            return False
        if not i:
            continue
        left = old[positions[i - 1]][2]
        gap = before[left:start]
        join = after[new[i - 1][2]:low]
        if positions[i - 1] + 1 == at:
            if gap != join:
                return False
        elif (negated(gap) or _DANGLING.search(before[:left]) and new[i - 1][0] not in _STARTS
              or _CLAUSE_CUT.search(gap.strip()) and (
                  list_gap is None or positions[i - 1] + 1 < list_gap)
              or new[i - 1][0] in _STARTS and new[i][0] in _CARRIED
              or _DANGLING.search(gap) and new[i][0] in _STARTS
              or new[i - 1][0].isnumeric() and not _time_before_place(before, left, start)):
            return False
    return True


def _short_clause(before: str, after: str, contrast: bool) -> bool:
    """A simple finite predicate survives a separate place, companion or schedule."""
    head = _words(after)
    original = _words(before)
    verb = user_verb(after)
    if (len(head) < 2 or not verb or any(w in _AUXILIARIES for w in head[1:])
            or verb_stem(head[-1]) != verb or original[:len(head)] != head):
        return False
    tail = original[len(head):]
    if contrast or _RECURRENCE.match(" ".join(tail)):
        return True
    # A quantified object can complete a phrasal verb. Its preposition
    # alone is not evidence of a detachable location.
    if not tail or any(word.isnumeric() and tail[i + 1] not in _WHEN
                       for i, word in enumerate(tail[:-1])):
        return False
    return (tail[0] in _CARRIED or tail[0] in _PLACE_PREPOSITIONS
            or tail[0] in _WHEN or len(tail) == 2 and tail[1] in _WHEN)


def _quoted_rename(before: str, after: str, quotes: Sequence[str]) -> bool:
    """An inherited name in an aside can leave the new naming's own exact citation."""
    if after not in quotes or negated(before) or negated(after) or len(quotes) > 2:
        return False
    parts = before.rstrip(".").split(", ")
    if len(parts) != 3:
        return False
    subject, aside, present = parts
    owner, prior, current = _words(subject), _runs(aside), _runs(present)
    if (len(owner) != 2 or owner[0] != USER_TIE_PREFIX or len(prior) != 1
            or len(current) != 1 or prior == current or not aside.endswith(" " + prior[0])
            or not present.endswith(" " + current[0]) or _runs(after) != current
            or not gives_name(after, current[0]) or not NAME_LINK.search(present)):
        return False
    words = _words(after)
    name = _words(current[0])
    if (len(words) != 5 + len(name) or words[:2] != owner or words[4:-1] != name
            or words[2] != _ASSIGNS.strip() or not NAME_LINK.fullmatch(words[3])
            or words[-1] not in _MODIFIERS or words[-1] == aside.partition(" ")[0]
            or not present.startswith(words[-1] + " ")
            or aside.partition(" ")[0] not in _MODIFIERS):
        return False
    return all(text == after or (
        _words(text) == [*words[:4], *_words(prior[0])] and gives_name(text, prior[0]))
        for text in quotes)


def valid_edit(
    before: str, after: str, quotes: Sequence[str], *, named: bool = False,
    tie: str | None = None, details: Sequence[tuple[int, int]] = (),
    correspondence: str | None = None, place_label: str | None = None,
) -> bool:
    """Check one support group. A caller may supply its recomputed bilingual projection."""
    old, new = token_seq(before), token_seq(after)
    contrast = _contrast_survivor(before, after)
    if not quotes or not old or not new or old == new or not clause_words(after):
        return False
    if len(new) < len(old) and old[:len(new)] == new:
        # Lexical tokens split at apostrophes. Ending at that split can turn
        # a possessor into the object, even when every word occurs verbatim.
        spans = token_spans(before)
        if folded(before)[spans[len(new) - 1][2]:spans[len(new)][1]] in ("'", "’"):
            return False
    if removed := forget_reword.member_removed(before, after):
        if before in quotes or _joint_subject(before, after, removed, quotes):
            return True
        if any(same_statement(witness, " ".join(quotes))
               for witness in paired_member_sources(before, after, removed)):
            return True
    length = len(_words(after))
    short = _short_clause(before, after, contrast)
    if length < 3 and not short:
        return False
    if (_DANGLING.search(after) or _SUBJECT_GAP.match(after)
            or old[-1] != new[-1] and _BARE.search(after.rstrip(".!"))):
        return False
    if negated(before) != negated(after) and not contrast:
        return False
    if (_quoted_rename(before, after, quotes) or _paired_objects(before, after, quotes)
            or _attribute_support(before, after, quotes)
            or NEUTRAL in new and _anonymous_member(before, after, quotes)):
        return True

    def supported(words: str) -> bool:
        required = _words(words)

        def holds(sentence: str) -> bool:
            spans = _spoken(sentence)
            if contrast and not negated(sentence) and _same_tie(words, sentence, spans):
                return True
            positions = _aligned(required, sentence, spans)
            if not positions:
                return False
            # A negation can follow an intact contrast survivor, including
            # when only the terminal value was masked. It cannot precede it.
            stop = spans[positions[-1]][2] if contrast else len(sentence)
            return negated(words) == negated(sentence[:stop])

        def witness(text: str) -> bool:
            return sum(holds(text[low:high]) for low, high in request_sentences(text)) == 1

        # Repetitions in separate citations are independent witnesses. A single
        # citation may also be supplied in its surviving pieces after masking.
        return any(witness(text) for text in quotes) or (
            len(quotes) > 1 and witness(" ".join(quotes)))

    mapped = (correspondence == after and any(clause_words(text) for text in quotes)
              and (any(own_token(w) for text in quotes for w in token_seq(text))
                   or any(own_token(w) for w in old)))
    names = forget_reword.left_out(before, after)
    for name in names:
        if witness := _kind_witness(before, after, name, place_label):
            return mapped or supported(witness)
    if named:
        if naming := _existence(before, after):
            # The established possessive-to-existence rendering can only use
            # the complete, still visible owner chain and its original noun.
            role = USER_TIE_PREFIX + naming[0]
            return (not tie or same_statement(tie, role)) and any(
                _owned(naming[0], naming[1], text) for text in quotes)
        replacement = tie or NEUTRAL
        prefix, label, suffix = after.casefold().partition(replacement.casefold())
        if label and before.casefold().startswith(prefix) and before.casefold().endswith(suffix):
            # A single run in an unspaced script can include the entire predicate.
            name = before[len(prefix):len(before) - len(suffix)]
            if name and (re.fullmatch(_TOLD_NAME, name)
                    or all(own_token(word) for word in token_seq(name)) or any(
                    name.endswith(run) and forget_reword.title_before(name, len(name) - len(run))
                    for run in names)):
                names.append(name)
        for name in names:
            occurrence = forget_reword.value_pattern(name)
            replaced = occurrence.sub(lambda _: replacement, before)
            if replaced.casefold() == after.casefold():
                return mapped or supported(occurrence.sub(" ", before))
    positions = _positions(new, old)
    if details and _literal_cut(before.encode(), details, after):
        # The explicit occurrence resolves a repeated token at an exact cut boundary.
        indices = [i for i, (_, start, end) in enumerate(token_spans(before, original=True))
                   if not any(a <= len(before[:start].encode())
                              and len(before[:end].encode()) <= b for a, b in details)]
        if [old[i] for i in indices] == new:
            positions = indices
    list_gap = _list_gap(before, after, quotes, positions) if positions else None
    if positions is None:
        if not named or forget_reword.member_removed(before, after) is None:
            return False
    elif not _intact(before, after, positions, list_gap):
        return False
    verb = user_verb(before)
    # An adjunct between the subject and its verb can fool the first-word
    # reader. Require the original subject and the intact predicate beyond it.
    if (verb in _PREPOSITIONS and positions and len(positions) >= 4
            and positions[:2] == [0, 1] and positions[2] > 3
            and positions[3] == positions[2] + 1 and old[2] == verb
            and new[2] not in _PREPOSITIONS and user_verb(after) == verb_stem(new[2])):
        verb = user_verb(after)
    if verb and (not short and verb_stem(new[-1]) == verb or (
            user_verb(after) != verb and any(verb_stem(w) == verb for w in old[2:3]))):
        return False
    # The verb of a relative clause that leaves with it is not the predicate.
    if positions and any(w in _AUXILIARIES and i not in positions
            and not (contrast and i > positions[-1]) and not (
            w in _WHEN and i and (old[i - 1] in _PREPOSITIONS or old[i - 1].isdecimal()))
            and not (i and old[i - 1] in ("who", "which") and i - 1 not in positions)
            for i, w in enumerate(old)):
        return False
    literal = before in quotes or mapped or list_gap is not None
    return bool(positions and literal) or supported(after)


def _literal_cut(raw: bytes, details: Sequence[tuple[int, int]], after: str) -> bool:
    """Read an exact voted deletion even when the assignment has no source slots."""
    cursor = 0
    kept = bytearray()
    for start, end in sorted(details):
        if not cursor <= start < end <= len(raw):
            return False
        kept.extend(raw[cursor:start])
        cursor = end
    kept.extend(raw[cursor:])
    try:
        return bool(details) and token_seq(kept.decode()) == token_seq(after)
    except UnicodeDecodeError:
        return False


def _partition(raw: bytes, intervals: Sequence[tuple[int, int]]) -> bool:
    """Verify a disjoint partition of the content, in the order of this surface."""
    cursor = 0
    try:
        for start, end in sorted(intervals):
            if (not cursor <= start < end <= len(raw) or token_seq(raw[cursor:start].decode())
                    or not token_seq(raw[start:end].decode())):
                return False
            cursor = end
        return not token_seq(raw[cursor:].decode())
    except UnicodeDecodeError:
        return False


def _relative_place(after: str, prefix: str, predicate: str) -> bool:
    """A relative's unchanged, numbered attribute identifies the surviving clause."""
    subject, copula, value = after.partition(_ASSIGNS)
    if not copula or not subject.casefold().startswith(USER_TIE_PREFIX):
        return False
    role = subject[len(USER_TIE_PREFIX):]
    ties = TIES.get(role)
    words = token_seq(value)
    numbers = re.findall(_ZH_NUMBER, predicate)
    return (ties is not None and len(ties) == 1 and direct_user_tie(prefix) == ties
            and len(words) == 3 and words[0] in _PLACE_PREPOSITIONS
            and words[1] in _EN_ORDINALS and len(numbers) == 1
            and _number(numbers[0]) == _EN_ORDINALS.index(words[1]) + 1
            and len(clause_words(predicate)) > 1)


def _place_cut(
    unit: UnitV1, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """Bind a single verbatim place modifier in a translated first-person assertion."""
    if (len(unit.details) != 1 or len(unit.sources) != 1 or not _MEMORY.match(before)
            or len(text.encode()) != source.byte_end - source.byte_start
            or not _FIRST_PERSON.search(text) or negated(text) or negated(before)
            or not _literal_cut(before.encode(), unit.details, after)):
        return False
    low, high = unit.details[0]
    phrase = before.encode()[low:high].decode(errors="ignore")
    preposition, _, name = phrase.partition(" ")
    if (preposition not in _PLACE_PREPOSITIONS or len(name) < 2
            or not all(own_token(c) for c in name) or before.count(name) != 1
            or text.count(name) != 1 or len(clause_pieces(before)) != 1):
        return False
    start = text.index(name)
    end = start + len(name)
    if user_verb(before):
        if (user_verb(before) != user_verb(after)
                or not any(m.start() + 1 == start and m.end() == end
                           for m in _HAN_PLACE.finditer(text))):
            return False
    elif (not start or len(clause_pieces(text)) != 1 or not forget_reword.kind_of(name)
          or not re.fullmatch(_PLACE_BEFORE, text[start - 1:start])
          or before != after.rstrip(".") + " " + phrase + "."
          or not _relative_place(after, text[:start - 1], text[end:])):
        return False
    offset = source.byte_start + len(text[:start].encode())
    if unit.sources != (source.model_copy(update={
            "byte_start": offset, "byte_end": offset + len(name.encode())}),):
        return False
    return valid_edit(before, after, [text], correspondence=after, details=unit.details)


def _job_cut(
    unit: UnitV1, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """A first-person workplace and role can appear in the opposite order."""
    places = workplace_values(before)
    subject, copula, role = after.rstrip(".").partition(_ASSIGNS)
    if (len(places) != 1 or not copula or not _MEMORY.fullmatch(subject)
            or not _SINGLE_ATTRIBUTE.fullmatch(copula.lstrip() + role)
            or not before.startswith(after.rstrip(".") + " ")
            or len(text.encode()) != source.byte_end - source.byte_start
            or negated(text) or negated(before) or text.count(places[0]) != 1):
        return False
    place = before[len(after.rstrip(".")) + 1:].rstrip(".")
    left, found, right = text.rstrip(".").partition(" " + place + " ")
    speaker, _, verb = left.partition(" ")
    if (not found or not place.endswith(" " + places[0])
            or _words(speaker) != [_SELF] or verb_stem(verb) != verb
            or not right.endswith(" " + role)
            or not _SINGLE_ATTRIBUTE.fullmatch(verb + " " + right)):
        return False
    start = source.byte_start + len(text[:text.index(places[0])].encode())
    return (unit.details == ((len(before[:before.index(place)].encode()),
                              len(before.rstrip(".").encode())),)
            and unit.sources == (source.model_copy(update={
                "byte_start": start, "byte_end": start + len(places[0].encode())}),))


def _opening_contrast(
    unit: UnitV1, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """A single shared subject can introduce an ended clause before its replacement."""
    if (len(unit.details) != 1 or len(unit.sources) != 1
            or len(text.encode()) != source.byte_end - source.byte_start
            or not before.casefold().startswith(USER_TIE_PREFIX)
            or negated(after) or not clause_words(after) or _DANGLING.search(after)):
        return False
    prior, current = forget_reword.left_out(before, after), _runs(after)
    if len(prior) != 1 or len(current) != 1:
        return False
    kind = forget_reword.kind_of(prior[0])
    ended = _value_form(_ENDED_AND, _escaped(prior[0])).search(before)
    if (not kind or kind != forget_reword.kind_of(current[0]) or not ended
            or before[:ended.start()] + before[ended.end():] != after
            or not _literal_cut(before.encode(), unit.details, after)
            or not after.rstrip(".").endswith(current[0])):
        return False
    role = before[len(USER_TIE_PREFIX):ended.start()].strip()
    ties = TIES.get(role)
    old = forget_reword.HAN_CONTRAST.search(text)
    pieces = clause_pieces(text)
    if (not old or len(pieces) != 2 or not negated(old.group()) or not ties
            or len(ties) != 1 or TIES.get(text[:old.start()]) != ties):
        return False
    start, end = len(text[:old.start()].encode()), len(text[:old.end()].encode())
    replacement = text.encode()[slice(*pieces[1])].decode()
    shared = forget_reword.han_forms(replacement, [old.group()])
    return (pieces[0] == (0, end) and not negated(replacement)
            and not _HAN_TIE_WORD.search(replacement) and not _FIRST_PERSON.search(replacement)
            and not _HAN_PRONOUN.search(replacement)
            and len(shared) == 1 and forget_reword.kind_word(shared[0])
            and forget_reword.kind_of(_HAN_LIGHT.sub(" ", old.group())) == kind
            and forget_reword.kind_of(replacement) == kind
            and unit.sources == (source.model_copy(update={
                "byte_start": source.byte_start + start, "byte_end": source.byte_start + end}),))


def _listed_cut(
    unit: UnitV1, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """Some members of a list the statement and its citation both give leave both of them,
    with the separators that joined them. Another detail leaves with them where it can leave
    alone, and nothing else does."""
    raw, quote = before.encode(), text.encode()
    if (len(quote) != source.byte_end - source.byte_start or negated(text) != negated(before)
            or not _partition(raw, [part.bounds for part in unit.bindings])):
        return False
    parts: list[Part] = []
    for part in unit.bindings:
        (start, end), cited = part.bounds, part.quote
        low, high = cited.byte_start - source.byte_start, cited.byte_end - source.byte_start
        if cited.evidence_id != source.evidence_id or not 0 <= low < high <= len(quote):
            return False
        words, said = raw[start:end].decode(), quote[low:high].decode(errors="ignore")
        parts.append(Part(str(len(parts)), VALUE, words, start, end, cited, said, words, said))
    selected = {part.id for part in parts if any(
        low <= part.start and part.end <= high for low, high in unit.details)}
    held = [part for part in parts if part.id not in selected]
    if any(low < part.end and part.start < high for part in held for low, high in unit.details):
        return False
    taken = [(span.byte_start, span.byte_end) for span in unit.sources
             if span.evidence_id == source.evidence_id]
    row = Parts("", "", "", before, tuple(parts), (), ((source, text),))
    for left, spans, others in bound_lists(row, selected):
        told = [span for part, _ in others if (span := part.quote)]
        gone = [(span.byte_start, span.byte_end) for span in (*spans, *told)]
        if (left == after and not list(remaining(gone, taken)) and not any(
                low < part.quote.byte_end and part.quote.byte_start < high
                for low, high in remaining(taken, gone) for part in held if part.quote)
                and all(_leaves_alone(unit, part, before, without, source, text)
                        for part, without in others)):
            return True
    return False


def _leaves_alone(
    unit: UnitV1, part: Part, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """Whether the statement and its citation can lose this one phrase of a joint cut."""
    place = (part.start, part.end)
    alone = unit.model_copy(update={"details": (place,), "sources": (part.quote,)})
    return (translated_cut(alone, before, after, source, text)
            or valid_edit(before, after, (text,), details=(place,)))


def translated_cut(
    unit: UnitV1, before: str, after: str, source: QuoteSpanV1, text: str,
) -> bool:
    """Reopen a complete alignment without enforcing English word order.

    Every word on either surface must have exactly one partner. The single voted
    detail must map to the exact mask, leaving all other partners untouched.
    Of a list, several members can go, and another detail with them (`_listed_cut`).
    """
    if unit.bindings and _listed_cut(unit, before, after, source, text):
        return True
    if not unit.bindings:
        return (_place_cut(unit, before, after, source, text)
                or _job_cut(unit, before, after, source, text)
                or _opening_contrast(unit, before, after, source, text))
    if (len(unit.details) != 1 or len(unit.sources) != 1 or len(unit.bindings) < 3
            or not any(w.isascii() and w.isalpha() for w in token_seq(before))
            or len(text.encode()) != source.byte_end - source.byte_start
            or any(p.quote.evidence_id != source.evidence_id for p in unit.bindings)
            or tuple(p.quote for p in unit.bindings if p.bounds in unit.details) != unit.sources):
        return False
    intervals = [(p.quote.byte_start - source.byte_start, p.quote.byte_end - source.byte_start)
                 for p in unit.bindings]
    if not (_partition(before.encode(), [p.bounds for p in unit.bindings])
            and _literal_cut(before.encode(), unit.details, after)):
        return False
    bounds = [p.bounds for p in unit.bindings]
    if (bounds != sorted(bounds) or negated(text) != negated(before)
            or any(not 0 <= a < b <= len(text.encode()) for a, b in intervals)):
        return False
    order = sorted(range(len(intervals)), key=intervals.__getitem__)
    first = order[0]
    time = before.encode()[slice(*bounds[first])].decode()
    fronted = (first > 1 and order[1] == 0 and bounds[first] not in unit.details
               and any(t.removesuffix("s") in _WHEN for t in token_seq(time)))
    chosen = bounds.index(unit.details[0])
    detail = before.encode()[slice(*bounds[chosen])].decode()
    if not any(own_token(w) for w in token_seq(text)):
        # Require a single time phrase moved to the front. Read the speaker
        # and verb together so only their ordinary agreement can differ.
        if (not fronted or order[1:] != [i for i in range(len(order)) if i != first]
                or not _partition(text.encode(), intervals)):
            return False
        pieces = [text.encode()[a:b].decode() for a, b in intervals]
        spoken = " ".join(pieces)
        return (detail == pieces[chosen] and same_statement(before, spoken)
                and valid_edit(before, after, [spoken], details=unit.details))
    if not _partition(text.encode(), intervals):
        # One unstressed link after the speaker can carry the fronted
        # recurrence. It stays visible, outside the selected place.
        start, end = intervals[0]
        next_start = intervals[order[2]][0]
        try:
            gap = text.encode()[end:next_start].decode()
            speaker = text.encode()[start:end].decode()
            schedule = text.encode()[slice(*intervals[first])].decode()
        except UnicodeDecodeError:
            return False
        if (not fronted or not _RECURRENCE.fullmatch(time) or _words(speaker) != [_SELF]
                or _words(before.encode()[slice(*bounds[0])].decode()) != [_SELF]
                or not any(m.end() == len(schedule) for m in _HAN_TIME.finditer(schedule))
                or len(gap) != 1 or not _HAN_LINKING.fullmatch(gap) or clause_words(gap)
                or gap == _field_prefixes("")[1] or NAME_LINK.fullmatch(gap)
                or bounds[0] in unit.details
                or not _partition(text.encode(), [(start, next_start), *intervals[1:]])):
            return False
    # Any names and numerals visible in both scripts must still be on
    # the same side of the split. A reordered phrase cannot exchange them.
    common = set(token_seq(before)).intersection(token_seq(text))
    # A place can contain characters also used in a translated activity.
    # Match the entire unique place run, never a second partial occurrence.
    prep, _, name = detail.partition(" ")
    cited = text.encode()[slice(*intervals[chosen])].decode()
    prefixed = (prep in _PLACE_PREPOSITIONS and cited[1:] == name
                and _HAN_PLACE.match(text, text.index(cited)))
    if ((prefixed or prep in _PREPOSITIONS and cited == name)
            and len(name) > 1 and all(own_token(c) for c in name)
            and before.count(name) == text.count(name) == 1
            and set(name).isdisjoint(token_seq(after))):
        common.difference_update(name)
    for part, (low, high) in zip(unit.bindings, intervals, strict=True):
        start, end = part.bounds
        claim = token_seq(before.encode()[start:end].decode())
        quote = token_seq(text.encode()[low:high].decode())
        if any(claim.count(token) != quote.count(token) for token in common):
            return False
    return valid_edit(before, after, [text], correspondence=after, details=unit.details)


def _named_apart(row: Parts, left: Part, right: Part) -> bool:
    """A complete cited object can precede a separate naming phrase ("a dog" | "named Juniper").
    Some of these phrases name only together with the object ("a dog" | "called Juniper")."""
    if (len(row.sources) != 1 or not left.quote or not right.quote or right.kind != NAME
            or left.text != left.quoted or right.text != right.quoted
            or right.value != right.quoted_value or left.quote.byte_end > right.quote.byte_start):
        return False
    span, quote = row.sources[0]
    pair = row.statement.encode()[left.start:right.end]
    return (pair == quote.encode()[left.quote.byte_start - span.byte_start:
                                   right.quote.byte_end - span.byte_start]
            and right.text != right.value and right.text.endswith(right.value)
            and (gives_name(right.text, right.value, initial=True)
                 or gives_name(pair.decode(), right.value)))


def grounded_cut(row: Parts, details: Sequence[tuple[int, int]], after: str) -> bool:
    """Check the voted wording against the statement and all available citation evidence."""
    raw = row.statement.encode()
    literal = _literal_cut(raw, details, after)
    limit = 0
    previous = (-1, -1)
    for index, part in enumerate(row.parts):
        span = part.quote
        if (not limit <= part.start < part.end <= len(raw)
                or raw[part.start:part.end] != part.text.encode()):
            return False
        limit = part.end
        if span is None or not row.sources or not part.quoted:
            continue
        found = [
            i for i, (source, quote) in enumerate(row.sources)
            if source.evidence_id == span.evidence_id
            and source.byte_start <= span.byte_start < span.byte_end <= source.byte_end
            and len(quote.encode()) == source.byte_end - source.byte_start
            and quote.encode()[span.byte_start - source.byte_start:
                               span.byte_end - source.byte_start] == part.quoted.encode()]
        if len(found) != 1 or (found[0], span.byte_start) < previous:
            return False
        previous = found[0], span.byte_end
        if not part.value or not part.quoted_value:
            continue
        if part.value not in part.text or part.quoted_value not in part.quoted:
            return False
        value, quoted = _words(part.value), _words(part.quoted_value)
        if part.kind == RELATION and value and quoted:
            if index:
                bearer = row.parts[index - 1]
                if (bearer.kind == BEARER and bearer.quote is not None
                        and bearer.quote.evidence_id == span.evidence_id
                        and bearer.quote.byte_end == span.byte_start
                        and _words(bearer.quoted) == [_SELF]):
                    quoted = _words(bearer.quoted + part.quoted_value)[1:]
                    if not quoted:
                        return False
            if _positions(value, quoted) is None:
                value[0], quoted[0] = _agreement(value[0]), _agreement(quoted[0])
        if _positions(value, quoted) is None:
            return False
    if not literal:
        row, optional = optional_details(row)
        selected = {p.id for p in optional if any(
            low <= p.start and p.end <= high for low, high in details)}
        if not selected or statement_without(row, selected) != after:
            return False
    else:
        selected = {p.id for p in row.parts if any(
            low <= p.start and p.end <= high for low, high in details)}
    lists = [{part.id for part in listed.parts} for listed in enumerations(row)
             if listed.members(selected)]
    if lists and statement_without(row, selected) != after:
        return False
    # An adjacent value can be a modifier of the named object. Removing the
    # head would turn that modifier into the object of the surviving predicate.
    for left, right in zip(row.parts, row.parts[1:], strict=False):
        if (left.kind == VALUE and right.kind in (NAME, VALUE)
                and left.id not in selected and right.id in selected
                and not raw[left.end:right.start].strip()
                and not any({left.id, right.id} <= members for members in lists)
                and not _named_apart(row, left, right)):
            return False
    # A statement-only split can verify a proposal. The caller checks it again
    # against the candidate's quotations and the writer's surviving evidence.
    quotes = [text for _, text in row.sources] if row.sources else [row.statement]
    return valid_edit(row.statement, after, quotes, details=details)
