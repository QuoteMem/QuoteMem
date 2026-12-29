"""How a tool that used the service is named and shown to the user.

A tool names itself (`quotemem.agent.console.clients.caller`). `plain_name` is the one form its
name is kept and shown in; it keeps every letter, so what must not be shown is found in it.

The name is the tool's own choice and may hold words a forget took, a secret or personal data.
One rule covers every place that shows a tool or keeps its name on disk (`shown_tool`,
`settled_tool`): the service's own words (`own_name`) stand as they are; any other name is shown
as it is unless a check of the user's forgets and privacy setting hides it, and then it is
`OTHER_TOOL`, without its version.
"""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
from collections.abc import Callable
from itertools import dropwhile
from typing import Final

from pydantic_core import SchemaValidator, core_schema

KNOWN_AGENTS: Final = frozenset({
    "claude-code", "codex", "cursor", "gemini-cli", "cline", "goose", "devin", "opencode",
    "openclaw", "dsh", "continue"})
"""The agents the console has a title and a monogram for, and whose plugins name their
sessions ``<agent>:<id>``. No tool has to be here to be shown."""
DIARY_CLIENT: Final = "quotemem-diary"
DIARY_SESSION_NAMESPACE: Final = "qm-diary:"
AI_CHAT_HOST: Final = "qm-ai-chat"
"""Reserved for a chat with any AI that no agent's plugin saves, such as a script's: a session
``qm-ai-chat:<id>`` says that its other voice is an AI. It names no tool."""
SERVICE_CLIENTS: Final = frozenset({"mcp", "quotemem-cli", "console", DIARY_CLIENT, "unknown"})
"""The service's own clients and the client of a request that named none."""
OTHER_TOOL: Final = "other"
"""How a tool is shown whose name is hidden, or cannot be checked now."""
_AGENT_PREFIXES: Final = frozenset({"", "mcp", "import"})
"""How a known agent may be reached: directly, through MCP, or in a past-history import."""
_RELEASE: Final = re.compile(r"\d{1,4}(?:\.\d{1,4})+")
"""The numbers of a release (``1.12.0``), which are no words."""

MAX_NAME: Final = 48
"""The most characters of a tool's name."""
_SIGNS: Final = "._:-"
"""What stands in a plain name beside letters and digits."""
_COLON: Final = re.compile("[:\ufe13\ufe55\uff1a]")
"""A colon, also one a keyboard of another script writes."""
_UNSEEN: Final = SchemaValidator(core_schema.str_schema(
    pattern=r"^[\p{Cf}\p{Default_Ignorable_Code_Point}\u2800]+$"))
"""Format and default-ignorable characters and the blank Braille cell."""

type NameCheck = Callable[[str], bool | None]
"""Whether a name a tool chose may be shown: False when it holds words a forget took or what
the privacy setting hides, None when that cannot be told now."""


def unseen(text: str) -> bool:
    """Whether ``text`` holds nothing but characters nobody sees: those of format and those that
    Unicode has every font leave out, and the blank Braille cell."""
    return _UNSEEN.isinstance_python(text)


def after_reserved(name: str, word: str, *, limit: int = MAX_NAME) -> str | None:
    """What follows the ``<word>:`` a name begins with, as written; None for any other name.

    ``word`` is reserved however a person writes it: in any letter case, with spaces around
    it, full-width, or with characters nobody sees (`unseen`). The caller bounds the prefix."""
    colon = _COLON.search(name, 0, limit)
    if colon is None:
        return None
    said = unicodedata.normalize("NFKC", name[:colon.start()])
    seen = "".join(letter for letter in said if not unseen(letter))
    return name[colon.end():] if seen.strip().casefold() == word else None


def like_reserved(name: str, word: str, *, limit: int) -> bool:
    """Whether a name that is no ``<word>:`` (`after_reserved`) can be taken for one: a letter of
    another script stands among those of the word, another sign that is not ASCII stands for the
    colon, or something of it is written like ``%3A``, however often."""
    if after_reserved(name, word, limit=limit) is not None:
        return False
    said = name[:limit]
    # Width variants and invisible characters can divide an escape at any depth.
    while True:
        visible = "".join(letter for letter in unicodedata.normalize("NFKC", said)
                          if not unseen(letter))
        read = urllib.parse.unquote(visible)
        if read == visible:
            break
        said = read
    if after_reserved(said, word, limit=limit) is not None:
        return True
    # Each letter as it is compared, and the character that stands for it.
    seen = [(letter, own) for own in unicodedata.normalize("NFD", said)
            if not unseen(own) and unicodedata.category(own) != "Mn"
            for letter in unicodedata.normalize("NFKC", own).casefold()]
    seen = list(dropwhile(lambda pair: pair[0].isspace(), seen))
    sign = next((own for letter, own in seen[len(word):] if not letter.isspace()), "")
    pairs = [(letter, own) for (letter, _), own in zip(seen, word, strict=False)]
    return bool(_COLON.match(sign) or sign and not sign.isascii() and (
        not sign.isalnum() or unicodedata.category(sign) == "Lm")) and any(
        letter == own for letter, own in pairs) and all(
        letter == own or letter.isalpha() and not letter.isascii() for letter, own in pairs)


def _spelled(said: str) -> str:
    """``said`` in lower case, with one ``-`` for each run that holds anything but `_SIGNS` and
    the letters and digits of any script with their marks. Spelling it twice changes nothing."""
    lower = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", said).lower())
    written: list[str] = []
    word = False
    for character in lower:
        word = character.isalnum() or word and unicodedata.category(character)[0] == "M"
        written.append(character if word or character in _SIGNS else " ")
    return re.sub(r"[ -]+", lambda run: "-" if " " in run[0] else run[0], "".join(written))


def plain_name(said: str) -> str | None:
    """The plain form of a name as a tool said it: 1 to `MAX_NAME` characters, beginning and
    ending with a letter or a digit (`_spelled`); None when no word is left.

    A word of the name is in the plain form whole or not at all: no letter is left out, and a
    longer name ends before the word that crosses the limit. A check of the plain form for a
    word therefore misses none that it shows a part of."""
    plain = _spelled(said).strip(_SIGNS)
    if len(plain) > MAX_NAME:
        end = max(plain.rfind(sign, 0, MAX_NAME + 1) for sign in _SIGNS)
        plain = plain[:max(end, 0)].rstrip(_SIGNS)
    return plain or None


def is_plain_name(name: str) -> bool:
    """Whether ``name`` is spelled as `plain_name` spells one."""
    return 0 < len(name) <= MAX_NAME and name[0].isalnum() and _spelled(name) == name


def unchecked(_name: str) -> None:
    """The check of a place that cannot read the user's forgets."""
    return None


def name_check(labels: Callable[[str], str | None]) -> NameCheck:
    """A label reader (``store.session_labels``: the label, or None for one it withholds) as a
    `NameCheck`. A reader that withholds the empty label can tell nothing now."""
    if labels("") is None:
        return unchecked
    return lambda name: labels(name) is not None


def own_name(client: str) -> bool:
    """Whether ``client`` is one of the service's own words: its clients, `OTHER_TOOL`, or a
    known agent (also as ``mcp:<agent>`` or ``import:<agent>``)."""
    prefix, _, agent = client.rpartition(":")
    return (client in SERVICE_CLIENTS or client == OTHER_TOOL
            or agent in KNOWN_AGENTS and prefix in _AGENT_PREFIXES)


def shown_tool(client: str, version: str | None, check: NameCheck) -> tuple[str, str | None]:
    """The name and version a tool is shown by: its own, or `OTHER_TOOL` without a version
    unless ``check`` lets the name be shown. A version is dropped when what follows its release
    numbers may not be shown."""
    if not own_name(client) and check(client) is not True:
        return OTHER_TOOL, None
    if version is None:
        return client, None
    release = _RELEASE.match(version)
    rest = version[release.end():] if release else version
    return client, version if not rest or check(rest) is True else None


def settled_tool(client: str, version: str | None, check: NameCheck) -> tuple[str, str | None]:
    """The name and version a tool may be kept by on disk: as it is shown, except that a name
    that cannot be checked now stays until it can."""
    return shown_tool(client, version, lambda name: check(name) is not False)
