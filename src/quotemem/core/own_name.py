"""The name the user states for themself, and the words that may carry it.

A memory may say "The user is named Noor." because the user wrote "My name is Noor", because
someone else greeted them ("Hey, Noor!"), or because a group or a pet of theirs bears a name.
Only the first is a record of the user's own name. The extraction decides what a message
says; nothing here reads a sentence for it or gives anyone a name. This module holds the two
conditions the record must meet whatever the extraction wrote:

- the statement is one of the naming frames about the user and nothing else
  (`own_statement`), so a name of a group, an animal or a thing of the user's is none;
- the quote that carries the name lies in a message the user wrote (the callers know who
  wrote it) and writes the name inside a clause that says more than the name
  (`own_quote`): a name standing alone in its clause addresses someone, it states nothing.

The Add checks both before it keeps or gives the naming annotation
(``ingestion/extraction_admission``); Search checks them again on the readable bytes of the
memory's quotes before it credits a question that calls the user by that name
(``core/recall``), so a forget that takes the memory or its quote ends the credit with it.
"""

from __future__ import annotations

from typing import Final

from quotemem.core.judge_structure import repeated_predicate
from quotemem.core.recall_agent import sentences
from quotemem.core.statement import is_name, token_contained, token_seq

_FRAMES: Final = (
    "The user is {name}.", "The user is named {name}.", "The user is called {name}.",
    "The user's name is {name}.", "The user goes by {name}.",
)
"""The statements that give the user a name and say nothing else."""
_CLAUSE_ENDS: Final = str.maketrans(dict.fromkeys(",\uff0c;\uff1b:\uff1a\u3001", "\n"))
_EDGE: Final = " \t\r\n\"'\u201c\u201d\u2018\u2019\u300c\u300d\u300e\u300f.!?\u3002\uff01\uff1f"


def own_statement(statement: str, name: str) -> bool:
    """Whether a statement gives ``name`` to the user and says nothing else: "The user is
    named Noor.", "The user's name is Noor.", "The user goes by Nono."; never "The user's
    group is named Noor." or "Rhea calls the user Noor."."""
    said = statement.strip().replace("\u2019", "'").casefold()
    return is_name(name) and any(
        said == frame.format(name=name).casefold() for frame in _FRAMES)


def naming_statement(name: str) -> str:
    """The statement that gives the user ``name`` and says nothing else, as a correction of
    the user's name is stored: no earlier spelling stays in it."""
    return _FRAMES[3].format(name=name)


def states_naming(text: str, name: str) -> bool:
    """Whether ``text``, read in the first person, is the naming of the user by ``name`` and
    nothing else ("my name is Noor", "I am called Noor"), as the predicate reader compares a
    speaker's clause with a statement (``judge_structure.repeated_predicate``): never a
    clause about anyone else, a question, a denial or a report."""
    return is_name(name) and any(
        repeated_predicate(frame.format(name=name), text, None) for frame in _FRAMES)


def own_quote(text: str, start: int, end: int, name: str) -> bool:
    """Whether the quote ``text[start:end]`` of a message writes ``name`` inside a clause
    that says more than the name.

    Args:
        text: The readable text of the message.
        start: The quote's first character.
        end: The character after its last.
        name: The name.

    Returns:
        True when a clause the quote reaches holds the name and other words; False for a
        quote without the name and for a name that stands alone in its clause ("Thanks,
        Noor!", "My name is on the list, Noor.").
    """
    if not is_name(name) or not 0 <= start < end <= len(text):
        return False
    wanted = token_seq(name)
    if not token_contained(name, text[start:end]):
        return False
    for low, high in sentences(text):
        if end <= low or start >= high:
            continue
        cursor = low
        for piece in text[low:high].translate(_CLAUSE_ENDS).split("\n"):
            first, last = cursor, cursor + len(piece)
            cursor = last + 1
            if end <= first or start >= last:
                continue
            # Whole tokens: "already" writes no "Al".
            if token_contained(name, piece) and token_seq(piece) != wanted:
                return True
    return False
    for low, high in sentences(text):
        if end <= low or start >= high:
            continue
        cursor = low
        for piece in text[low:high].translate(_CLAUSE_ENDS).split("\n"):
            first, last = cursor, cursor + len(piece)
            cursor = last + 1
            if end <= first or start >= last:
                continue
            said = piece.strip(_EDGE).casefold()
            if wanted in said and said != wanted:
                return True
    return False
