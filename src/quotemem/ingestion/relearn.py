"""The ``agent`` mode's test of a user sentence that states something.

``core/relearn.py`` decides when the user told a forgotten fact again; this module supplies
what counts as a statement: a sentence that is no forget request (``forget_requests``, the
``agent`` mode's forms), names no forgetting or erasing anywhere and no negated
remembering (`FORGET_CUE`: a request in a form those forms miss, "那个我每天早上喝绿茶的事你就
忘了吧", "Like I said, forget that ...", "I don't want you to remember that ..."), and is not
only questions (``no-question-support-v1``'s test). Such a sentence never lifts a forget:
refusing a real restatement that happens to name forgetting only keeps the fact forgotten.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final

from quotemem.core.forget_left import user_verb
from quotemem.core.relearn import Told, after
from quotemem.ingestion.extraction_admission import only_questions
from quotemem.ingestion.forget_requests import is_request
from quotemem.ingestion.resend_lexicon import asserts_personal_fact

FORGET_CUE: Final = re.compile(
    r"\b(?:forget|forgot|forgetting|erase|erasing|delete|deleting|remove|removing|wipe|"
    r"purge|unlearn)\b"
    r"|\b(?:don'?t|do not|never|no longer|stop|not)\b[^.!?。！？]{0,40}?"
    r"\b(?:remember\w*|keep|store|save|record|retain)\b"
    r"|忘|删|清除|抹掉|抹去|(?:不要|别|不用|不必|无需|不想让你|不希望你)再?(?:记|存|保存|保留)",
    re.IGNORECASE)
"""A word of forgetting or erasing anywhere in a sentence, or a negated remembering or
keeping ("I don't want you to remember ...", "以后不要再记得 ..."). Asking to remember ("I am
telling you again so that you remember it", "请记住 ...") is no cue: a user re-teaching a
forgotten fact says it that way."""


def asserts(text: str) -> bool:
    """Whether a user's sentence states something: no forget request, no forget cue
    (`FORGET_CUE`), not only questions."""
    return (bool(text.strip()) and FORGET_CUE.search(text) is None
            and not is_request(text, complete=True) and not only_questions([text]))


def only_names(run: Mapping[str, Any], words: str, stated: Callable[[], bool]) -> bool:
    """Whether the words that a forget ``run`` kept only name what to forget ("the old
    address"): its request found no memory, and what it asked says nothing of the person.
    ``stated`` is the tombstone's own word that they are what a memory said
    (``forget_values.memory_said``): "Boris is the user's neighbour." names no neighbour."""
    asked = words.partition(" — ")[0]
    return (run.get("target_kind") == "scope" and user_verb(asked) is None
            and not asserts_personal_fact(asked) and not stated())


def told_after(groups: Iterable[Told | None], at: int, ran: int | None) -> bool:
    """Whether one of a member's support groups is the user's own statement
    (``relearn.group_told``) told after a fact was forgotten from ``at`` by a forget that
    ``ran`` (``relearn.after``): the structural
    test that lets the judge find the forgotten fact ``told_again``. It reads no words; what
    those words say is the judge's to decide."""
    return any(group is not None and after(group, at, ran) for group in groups)
