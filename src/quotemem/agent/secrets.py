"""The privacy-data setting, the secret detector and the placeholders.

Privacy data is the passwords, keys, tokens, ID and card numbers (secrets) and the email
addresses and phone numbers (``quotemem.agent.pii``) a user writes. One setting decides what
the service stores of it (``QUOTEMEM_PRIVACY_DATA=keep|off``, ``--privacy-data keep|off``, or
the console's switch):

- ``off`` (the default): ``quotemem serve`` replaces the credentials it recognizes in an Add
  with ``[redacted credential]`` and its email addresses and phone numbers with their
  redactions (``quotemem.agent.ingest``), and the plugins redact before they send. Whatever a
  folder kept earlier is hidden at every read (``quotemem.agent.secret_reads``).
- ``keep``: both are stored as written and Search finds them.

The setting is saved in the data folder (`KEEP_SECRETS_FILE`); a start with the variable or
the flag changes it and pins it (the console's switch is then disabled), and the console
changes it while the service runs (`change_setting`). The file's existence says that the
folder has kept privacy data (a "kept store"), whatever the setting is now.

Whatever the setting, the values never go to a model provider: every chat and embedding
request has each email address and phone number replaced by a placeholder
(``agent.pii.Scrubbing``) and, in a kept store, each recognized or registered secret value
too, such as ``[secret-1]``; a chat reply has the placeholders its request issued put back
on this computer (`SecretScrubbing`). The detector is the union of the service's own
(``ingestion.boundary``) and a port of the plugins' redaction rules (`plugin_spans`), and the
values found at Add are registered (``agent.secret_registry``: sealed, with their long cuts,
`registrations`), so a value the model wrote again without its label is still recognized: a
long one by its own characters (``agent.exact_values``), a short one as a whole word
(`SecretMatcher`).

Nothing here logs or returns a value outside the text it was given.
"""

from __future__ import annotations

import bisect
import hmac
import json
import math
import os
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, Literal, Protocol, cast

from quotemem.agent.exact_values import ExactValues, alias_cuts, is_digit_value
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file
from quotemem.ingestion.boundary import bare_value_counts, recognized_credential_value_spans
from quotemem.ingestion.credential_lexicon import has_label

PRIVACY_DATA_ENV: Final = "QUOTEMEM_PRIVACY_DATA"
REPLACED_VARIABLES: Final = ("QUOTEMEM_KEEP_SECRETS", "QUOTEMEM_SCRUB_PII")
"""Variables the privacy-data setting replaced; a start names the new one when one is set."""
KEEP_SECRETS_FILE: Final = "kept-secrets.json"
"""The folder's saved setting; its existence marks a folder that has kept privacy data."""
SECRETS_HEADER: Final = b"x-quotemem-secrets"
"""Sent by a service that keeps privacy data, and by a client whose content is not redacted."""
SALT_HEADER: Final = b"x-quotemem-value-salt"
"""A client's key for the digests of forgotten values (`value_digest`)."""
KEPT: Final = b"kept"
REDACTION: Final = "[redacted credential]"
MIN_VALUE_CHARS: Final = 4
"""The shortest token taken as a value of its own (`candidate_tokens`)."""
KEEP: Final = "keep"
OFF: Final = "off"

type Source = Literal["flag", "environment", "data_dir", "default"]


# The setting ----------------------------------------------------------------------------
def parse_switch(value: str | None) -> bool | None:
    """``keep`` is True, ``off`` False, unset or empty None.

    Raises:
        QuoteMemError: ``schema_invalid`` for any other value.
    """
    if value is None or not value.strip():
        return None
    folded = value.strip().lower()
    if folded == KEEP:
        return True
    if folded == OFF:
        return False
    raise QuoteMemError("schema_invalid", f"{PRIVACY_DATA_ENV} is keep or off")


def replaced_variables(environment: Mapping[str, str]) -> list[str]:
    """The replaced variables (`REPLACED_VARIABLES`) ``environment`` sets; they do nothing."""
    return [name for name in REPLACED_VARIABLES if name in environment]


@dataclass(frozen=True)
class SecretsSetting:
    """One resolved privacy-data setting: the single input of what is stored and shown.

    A service holds one (``secret_registry.KeptSecrets.setting``), replaced whole under that
    object's lock when the console changes it, so a reader takes one consistent snapshot.

    Attributes:
        keep: Privacy data is kept and shown: secrets, email addresses and phone numbers alike
            (``keep``). False (``off``): an Add, a Search query and a forget's statement have
            them redacted before anything is stored, and reads hide what was kept earlier.
        source: Where ``keep`` came from: the flag, the environment (both pin it), the data
            folder or the default.
        marker: The folder has kept privacy data (`KEEP_SECRETS_FILE` exists): its registry
            of kept secret values exists or may, whatever ``keep`` is now.

    Derived: `kept_store` (``keep or marker``: the secret registry, the store's checks of
    forgotten values and the secret placeholders toward the providers apply), `hidden`
    (``marker and not keep``: kept secret values are hidden at read), `pinned`, `name`
    (``keep`` or ``off``) and `controls` (what ``/agent/status`` reports).
    """

    keep: bool = False
    source: Source = "default"
    marker: bool = False

    @property
    def kept_store(self) -> bool:
        """Whether the folder may hold kept secrets: keep, or off with the marker."""
        return self.keep or self.marker

    @property
    def hidden(self) -> bool:
        """Off in a folder that kept privacy data: its secrets are hidden at read."""
        return self.marker and not self.keep

    @property
    def pinned(self) -> bool:
        """Set by the flag or the variable: the console cannot change it."""
        return self.source in ("flag", "environment")

    @property
    def name(self) -> str:
        """``keep`` or ``off``."""
        return KEEP if self.keep else OFF

    def controls(self) -> dict[str, object]:
        """The setting as ``/agent/status`` ``controls`` and ``quotemem check`` report it."""
        return {"privacy_data": self.name, "privacy_data_source": self.source,
                "privacy_data_pinned": self.pinned, "privacy_data_hidden": self.hidden}


def _read_setting(path: Path) -> dict[str, Any] | None:
    if not (path.exists() or path.is_symlink()):
        return None
    try:
        descriptor = open_private_file(path, os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as stream:
            raw: object = json.loads(stream.read(4096))
    except (OSError, ValueError) as error:
        raise QuoteMemError("schema_invalid",
                            f"{KEEP_SECRETS_FILE} in the data directory is unreadable") from error
    if not isinstance(raw, dict) or not isinstance(cast(dict[str, Any], raw).get("keep"), bool):
        raise QuoteMemError("schema_invalid",
                            f"{KEEP_SECRETS_FILE} in the data directory is invalid")
    return cast(dict[str, Any], raw)


def _write_setting(path: Path, document: Mapping[str, object]) -> None:
    staged = path.with_name(path.name + ".tmp")
    if staged.exists() or staged.is_symlink():
        staged.unlink()
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(dict(document), sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staged, path)


def _saved(path: Path, saved: dict[str, Any] | None, keep: bool, now: int) -> bool:
    """Write ``keep`` to the folder's file when it is on, or when the file exists and its
    ``keep`` changes; a folder that was never on gets no file. Whether the file exists."""
    if keep or (saved is not None and saved["keep"] != keep):
        first = saved.get("first_on_ms") if saved is not None else None
        _write_setting(path, {
            "version": 1, "keep": keep,
            "first_on_ms": first if isinstance(first, int) else now,
            "last_on_ms": now if keep else (saved or {}).get("last_on_ms", now),
        })
        return True
    return saved is not None


def resolve_setting(
    flag: bool | None, environment: Mapping[str, str], data_dir: Path, *, write: bool,
    clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
) -> SecretsSetting:
    """The setting of one start: the flag, else the environment, else the folder, else off.

    With ``write``, the folder's file is written when the result is keep, or when the file
    exists and its ``keep`` changes; a folder that was never on gets no file. ``check``
    resolves without writing.

    Raises:
        QuoteMemError: ``schema_invalid`` for an invalid variable or file.
        OSError: When the file cannot be written; the start is refused.
    """
    from_environment = parse_switch(environment.get(PRIVACY_DATA_ENV))
    path = data_dir.expanduser() / KEEP_SECRETS_FILE
    saved = _read_setting(path)
    keep: bool
    source: Source
    if flag is not None:
        keep, source = flag, "flag"
    elif from_environment is not None:
        keep, source = from_environment, "environment"
    elif saved is not None:
        keep, source = cast(bool, saved["keep"]), "data_dir"
    else:
        keep, source = False, "default"
    marker = saved is not None
    if write:
        marker = _saved(path, saved, keep, clock_ms())
    return SecretsSetting(keep, source, marker or (keep and not write))


def refuse_pinned(setting: SecretsSetting) -> None:
    """Refuse a change of a setting the flag or the variable pins.

    Raises:
        QuoteMemError: ``operation_conflict`` when ``setting`` is pinned.
    """
    if setting.pinned:
        raise QuoteMemError(
            "operation_conflict",
            f"The privacy-data setting is set by --privacy-data or {PRIVACY_DATA_ENV}; "
            "change it there and start the service again")


def change_setting(
    current: SecretsSetting, keep: bool, data_dir: Path, *,
    clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
) -> SecretsSetting:
    """The setting after the console changes it to ``keep``, saved in the folder's file as a
    start with the flag would save it; it then comes from the folder.

    Raises:
        QuoteMemError: ``operation_conflict`` for a setting the flag or the variable pins;
            ``schema_invalid`` for an invalid file.
        OSError: When the file cannot be written; nothing changed.
    """
    refuse_pinned(current)
    path = data_dir.expanduser() / KEEP_SECRETS_FILE
    saved = _read_setting(path)
    marker = _saved(path, saved, keep, clock_ms())
    return SecretsSetting(keep, "data_dir" if marker else "default", marker)


# The plugins' rules, ported ---------------------------------------------------------------
_JS_WS: Final = "\t\n\x0b\x0c\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
"""JavaScript's ``\\s``: the same set with or without the ``u`` flag."""
_SECRET_RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern, re.ASCII)) for kind, pattern in (
        ("private_key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
                        r"(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)"),
        ("aws_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        ("github_token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b"),
        ("api_key", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
        ("stripe_key", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}\b"),
        ("huggingface_token", r"\bhf_[A-Za-z0-9]{30,}\b"),
        ("npm_token", r"\bnpm_[A-Za-z0-9]{36,}\b"),
        ("slack_token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
        ("google_key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
        ("jwt", r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"),
        ("bearer", r"\b(?:Bearer|Token|Basic)[" + _JS_WS + r"]+[A-Za-z0-9._~+/=-]{16,}"),
    )
)
_ASSIGNMENT: Final = re.compile(
    r"((?:password|passwd|passphrase|pwd|secret|api[_ -]?key|access[_ -]?key|access[_ -]?token"
    r"|auth[_ -]?token|token|private[_ -]?key|client[_ -]?secret"
    r"|\u5bc6\u7801|\u53e3\u4ee4|\u5bc6\u94a5|\u4ee4\u724c)"
    r"[" + _JS_WS + r"]*(?:[:=\uff1a]|is[" + _JS_WS + r"]+|\u662f|\u4e3a)[" + _JS_WS + r"]*)"
    r"([\"']?)([^" + _JS_WS + r"\"'\uff0c\u3002,;\uff1b]{4,})\2",
    re.IGNORECASE,
)
_URL_CREDENTIALS: Final = re.compile(
    r"\b([a-z][a-z0-9+.-]*://)([^" + _JS_WS + r"/:@]+):([^" + _JS_WS + r"/@]+)@",
    re.ASCII | re.IGNORECASE)
_CARD: Final = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])", re.ASCII)
_SSN: Final = re.compile(r"(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])",
                         re.ASCII)
_PRC_ID: Final = re.compile(r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])", re.ASCII)
_LONG_TOKEN: Final = re.compile(r"[A-Za-z0-9+/_=-]{40,}", re.ASCII)
_HEX: Final = re.compile(r"[0-9a-fA-F]+")
_MARKER: Final = re.compile(r"\[REDACTED:[a-z_]+\]")
_FILL: Final = "\x00"


def _luhn(digits: str) -> bool:
    total = 0
    for position, character in enumerate(reversed(digits)):
        value = ord(character) - 48
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _prc_valid(number: str) -> bool:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum((ord(number[index]) - 48) * weight for index, weight in enumerate(weights))
    return "10X98765432"[total % 11] == number[17].upper()


def _entropy(text: str) -> float:
    counts: dict[str, int] = {}
    for character in text:
        counts[character] = counts.get(character, 0) + 1
    return -sum((n / len(text)) * math.log2(n / len(text)) for n in counts.values())


def _long_token(value: str) -> bool:
    if _HEX.fullmatch(value):
        return False
    classes = sum(bool(re.search(pattern, value)) for pattern in ("[a-z]", "[A-Z]", r"\d"))
    return classes >= 3 and _entropy(value) > 4.5


def _card(value: str) -> bool:
    digits = re.sub(r"\D", "", value, flags=re.ASCII)
    return 13 <= len(digits) <= 19 and _luhn(digits)


def _plugin_scan(text: str) -> tuple[list[tuple[str, int, int]], list[str]]:
    """`plugin_spans` and the kinds in the order the plugins first mark them."""
    work = text
    found: list[tuple[str, int, int]] = []
    kinds: list[str] = []

    def blank(kind: str, start: int, end: int) -> None:
        nonlocal work
        # A later match covering earlier ones replaces them, as it replaces their markers.
        found[:] = [span for span in found if not (start <= span[1] and span[2] <= end)]
        found.append((kind, start, end))
        if kind not in kinds:
            kinds.append(kind)
        work = work[:start] + _FILL * (end - start) + work[end:]

    for kind, pattern in _SECRET_RULES:
        for match in list(pattern.finditer(work)):
            blank(kind, match.start(), match.end())
    for match in list(_URL_CREDENTIALS.finditer(work)):
        blank("url_credentials", match.end(1), match.end(3))
    for match in list(_ASSIGNMENT.finditer(work)):
        # A bare value that starts ordinary text is no value (`bare_value_counts`).
        if not match.group(3).startswith(_FILL) and (
                match.group(2) or bare_value_counts(work, *match.span(3))):
            blank("credential", match.start(3), match.end(3))
    for match in list(_SSN.finditer(work)):
        blank("id_number", match.start(), match.end())
    for match in list(_CARD.finditer(work)):
        if _card(match.group(0)):
            blank("card_number", match.start(), match.end())
    for match in list(_PRC_ID.finditer(work)):
        if _prc_valid(match.group(0)):
            blank("id_number", match.start(), match.end())
    for match in list(_LONG_TOKEN.finditer(work)):
        if _long_token(match.group(0)):
            blank("token", match.start(), match.end())
    return sorted(found, key=lambda span: span[1]), kinds


def plugin_spans(text: str) -> list[tuple[str, int, int]]:
    """The spans the plugins' ``redactText`` replaces, in code points, in text order.

    Each rule runs over the text with the earlier rules' matches blanked, as the plugins
    run each rule over the text the earlier ones redacted; for an assignment only its value
    is a span. The spans never overlap.
    """
    return _plugin_scan(text)[0]


def redact_text(text: str) -> tuple[str, bool, list[str]]:
    """The plugins' ``redactText``: the text with ``[REDACTED:<kind>]`` markers, whether
    too little else is left to store, and the kinds found (shared fixture checks parity)."""
    spans, kinds = _plugin_scan(text)
    pieces: list[str] = []
    cursor = 0
    for kind, start, end in spans:
        pieces.extend((text[cursor:start], f"[REDACTED:{kind}]"))
        cursor = end
    pieces.append(text[cursor:])
    redacted = "".join(pieces)
    rest = re.sub("[" + _JS_WS + "]+", "", _MARKER.sub("", redacted))
    secret_only = "private_key" in kinds or (bool(kinds) and len(rest) < 8)
    return redacted, secret_only, kinds


# The union detector -----------------------------------------------------------------------
def _code_points(text: str) -> Callable[[int], int]:
    """Map a UTF-8 byte offset of ``text`` to its code point offset."""
    ends: list[int] = []
    total = 0
    for character in text:
        total += len(character.encode("utf-8", errors="surrogatepass"))
        ends.append(total)
    return lambda offset: bisect.bisect_right(ends, offset)


def core_spans(text: str) -> list[tuple[str, int, int]]:
    """The values the service's own detector finds (``ingestion.boundary``), in code
    points: for a labeled form ("password is X") the value alone, so the label stays."""
    data = text.encode("utf-8", errors="surrogatepass")
    found = recognized_credential_value_spans(data)
    if not found:
        return []
    point = _code_points(text)
    return [(str(kind), point(start), point(end)) for kind, start, end in found]


def merge(spans: Iterable[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """Overlapping or touching spans merged; the first kind names a merged span."""
    merged: list[list[Any]] = []
    for kind, start, end in sorted(spans, key=lambda span: (span[1], -span[2])):
        if merged and start <= merged[-1][2]:
            merged[-1][2] = max(merged[-1][2], end)
        else:
            merged.append([kind, start, end])
    return [(cast(str, kind), cast(int, start), cast(int, end)) for kind, start, end in merged]


_SCHEME_WORD: Final = re.compile(r"(?:Bearer|Token|Basic)[" + _JS_WS + r"]+", re.ASCII)


def _value_part(text: str, span: tuple[str, int, int]) -> tuple[str, int, int]:
    """A plugin span without the scheme word of an authorization value (``Bearer X``)."""
    kind, start, end = span
    if kind == "bearer" and (word := _SCHEME_WORD.match(text, start, end)) is not None:
        return kind, word.end(), end
    return span


def secret_spans(text: str) -> list[tuple[str, int, int]]:
    """The values either detector recognizes, merged, in code points. A label and its
    separator ("password is", "api key:", "Bearer") are no part of a span, so a
    placeholder or a mask leaves them in place."""
    if not text:
        return []
    return merge([*core_spans(text), *(_value_part(text, span) for span in plugin_spans(text))])


def secret_spans_across(texts: Sequence[str]) -> list[list[tuple[str, int, int]]]:
    """`secret_spans` of consecutive texts read together (joined by ``\\n``), so a label at
    the end of one and its value at the start of the next are found; each span is cut to
    the text that holds it."""
    joined = "\n".join(texts)
    found = secret_spans(joined)
    result: list[list[tuple[str, int, int]]] = [[] for _ in texts]
    offset = 0
    for index, text in enumerate(texts):
        low, high = offset, offset + len(text)
        for kind, start, end in found:
            start, end = max(start, low), min(end, high)
            if start < end:
                result[index].append((kind, start - low, end - low))
        offset = high + 1
    return result


# Values -----------------------------------------------------------------------------------
_RUN: Final = re.compile(
    "[^" + _JS_WS + "\"'\uff0c\u3002,;\uff1b\uff1a\u3001\uff08\uff09\u300c\u300d"
    "()\\[\\]{}<>\x00\x85\x1c-\x1f]+")
_WORD: Final = re.compile(
    "[^" + _JS_WS + "\"'\uff0c\u3002,;\uff1b\x00\x85\x1c-\x1f]+")
"""A word as a labeled value reads it: only whitespace, quotes, commas, semicolons and the
full-width comma, stop and semicolon end it, so a value holding brackets (``k{9}Lm2#xQ``)
is one word."""
_HAN_FREE: Final = re.compile(r"[^\u2e80-\u2fdf\u3005\u3007\u3021-\u3029\u3038-\u303b"
                              r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
                              r"\uf900-\ufaff\U00020000-\U0003134f]+")
_EDGES: Final = ("\"'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]{}<>"
                  "\u300c\u300d\u300e\u300f\uff08\uff09\u3010\u3011`*_~")
_TRAILING: Final = ".,;:!?\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u3001\u2026"
_STOP: Final = frozenset({"bearer", "token", "basic", "password", "passwd", "passphrase",
                          "secret", "apikey", "api_key", "api-key"})


def normalize_value(text: str) -> str:
    """A value's comparable form: composed, outer quotes, brackets and Markdown marks
    (`` ` ``, ``*``, ``_``, ``~``) and trailing sentence punctuation removed ("hunter22.",
    "hunter22," and "**hunter22**" are one value)."""
    value = unicodedata.normalize("NFC", text).strip()
    previous = None
    while value != previous:
        previous = value
        value = value.strip(_EDGES).rstrip(_TRAILING)
    return value


def candidate_tokens(text: str) -> list[tuple[int, int]]:
    """The code point spans of the tokens of ``text`` that may be a value.

    A token is a maximal run of characters other than whitespace, quotes and listed
    delimiters (brackets among them), or a whole word (`_WORD`: brackets inside); within
    either also each maximal segment without Han, Kana or Hangul, and the part after its
    last ``=`` or ``:`` (``pwd=hunter22``, a Han label run into its value).
    """
    found: set[tuple[int, int]] = set()
    for run in (*_RUN.finditer(text), *_WORD.finditer(text)):
        found.add((run.start(), run.end()))
        piece = run.group(0)
        for segment in _HAN_FREE.finditer(piece):
            found.add((run.start() + segment.start(), run.start() + segment.end()))
        cut = max(piece.rfind("="), piece.rfind(":"))
        if cut >= 0 and len(piece) - cut - 1 >= MIN_VALUE_CHARS:
            found.add((run.start() + cut + 1, run.end()))
    return sorted(found)


_SPLIT: Final = re.compile(r"\]\(|[&?/=\\#]")
"""Where `match_tokens` cuts a token: a URL's path, query and fragment marks, a backslash
(an escape) and a Markdown link's ``](``."""
_JOINED: Final = 4
"""The most adjacent pieces of a cut token `match_tokens` takes together."""
_CUT_UP_TO: Final = 2048
"""The longest token (in code points) `match_tokens` cuts."""


def match_tokens(text: str) -> list[tuple[int, int]]:
    """The code point spans of the tokens of ``text`` a known value is looked for in: each
    of `candidate_tokens`, and within each one up to `_CUT_UP_TO` long, the pieces between
    the marks of `_SPLIT`, alone or up to `_JOINED` adjacent ones with the marks between
    them (``user/hunter22/x``, ``?pass=hunter22&user=sam``, ``[hunter22](x)``), each at
    least `MIN_VALUE_CHARS` long. A value is registered from `candidate_tokens` alone."""
    found = set(candidate_tokens(text))
    for start, end in sorted(found):
        if end - start > _CUT_UP_TO:
            continue
        piece = text[start:end]
        marks = list(_SPLIT.finditer(piece))
        if not marks:
            continue
        lows = [0, *(mark.end() for mark in marks)]
        highs = [*(mark.start() for mark in marks), len(piece)]
        for first, low in enumerate(lows):
            for high in highs[first:first + _JOINED]:
                if high - low >= MIN_VALUE_CHARS:
                    found.add((start + low, start + high))
    return sorted(found)


def value_of(token: str) -> str | None:
    """The normalized value a token stands for, or None for a label or a short word."""
    value = normalize_value(token)
    if len(value) < MIN_VALUE_CHARS or value.lower() in _STOP:
        return None
    if has_label(value) and not any(character.isdigit() for character in value):
        return None
    return value


def value_if(token: str, known: Callable[[str], bool]) -> str | None:
    """`value_of` of ``token`` when ``known`` takes its normalized value, else None. The
    label and stop-word checks of `value_of`, the costly part, run only for a known value."""
    value = normalize_value(token)
    if len(value) < MIN_VALUE_CHARS or not known(value):
        return None
    return value_of(token)


def is_short(value: str) -> bool:
    """A value matched only next to its label: under 8 characters, digits only (fewer than
    12: a longer number is found among a text's digits, ``exact_values.is_digit_value``),
    or a plain word (letters only, in one case or capitalized), which ordinary text also
    uses."""
    if is_digit_value(value):
        return False
    return len(value) < 8 or value.isdigit() or is_plain(value)


def is_plain(value: str) -> bool:
    """A number of under 8 digits, or a plain word (letters only, in one case or
    capitalized)."""
    return value.isdigit() and len(value) < 8 or value.isalpha() and (
        value.islower() or value.isupper() or value.istitle())


def span_entries(text: str, spans: Iterable[tuple[str, int, int]],
                 ) -> list[tuple[str, str, int, int]]:
    """Each value token inside ``spans`` of ``text`` as (kind, normalized value, start,
    end). In a span of several words (a quoted pass phrase) a short word (`is_short`) is no
    value of its own, so an ordinary word in it is never taken for a secret; a span that is
    one word (`_WORD`) is always a value as a whole, brackets and all (``k{9}Lm2#xQ``)."""
    found: list[tuple[str, str, int, int]] = []
    for kind, start, end in spans:
        piece = text[start:end]
        tokens = candidate_tokens(piece)
        words = len(_RUN.findall(piece))
        whole = [(word.start(), word.end()) for word in _WORD.finditer(piece)]
        for low, high in tokens:
            value = value_of(piece[low:high])
            if value is None or (words > 1 and is_short(value)
                                 and [(low, high)] != whole):
                continue
            found.append((kind, value, start + low, start + high))
    return found


def span_values(text: str, spans: Iterable[tuple[str, int, int]]) -> list[tuple[str, str]]:
    """The (kind, normalized value) of each value token inside ``spans`` of ``text``
    (`span_entries`), each once."""
    found: list[tuple[str, str]] = []
    for kind, value, _, _ in span_entries(text, spans):
        if (kind, value) not in found:
            found.append((kind, value))
    return found


@dataclass(frozen=True)
class Registered:
    """What one recognized value of an Add registers (``agent.secret_registry``).

    Attributes:
        kind: The kind of label it had.
        values: The value first, then its fellow long cuts (``exact_values.alias_cuts``):
            one identity, forgotten together.
        places: For a short value, each place it was said with its label: (value, message
            ordinal, character start, end).
    """

    kind: str
    values: tuple[str, ...]
    places: tuple[tuple[str, int, int, int], ...] = ()


def registrations(texts: Sequence[str]) -> list[Registered]:
    """What the messages ``texts`` (read together, `secret_spans_across`) register: each
    recognized value with its long cuts, and each short one with where it was said."""
    found: dict[tuple[str, str], tuple[list[str], list[tuple[str, int, int, int]]]] = {}
    for ordinal, (text, spans) in enumerate(zip(texts, secret_spans_across(texts),
                                                strict=True)):
        for kind, value, start, end in span_entries(text, spans):
            values, places = found.setdefault((kind, value), ([], []))
            for cut in alias_cuts(value, is_short):
                if cut not in values:
                    values.append(cut)
            if is_short(value):
                places.append((value, ordinal, start, end))
    return [Registered(kind, tuple(values), tuple(places))
            for (kind, _), (values, places) in found.items()]


_CODE_KINDS: Final = frozenset({"verification_code"})


def kind_class(kind: str) -> str:
    """The kind of label a value had, as forgets compare it: ``code`` for a one-time or
    verification code, ``secret`` for every other kind (passwords, keys, tokens, ...)."""
    return "code" if kind in _CODE_KINDS or kind.endswith("_code") else "secret"


@dataclass(frozen=True)
class ValueKey:
    """The keyed digest of values: HMAC-SHA256 under a key derived from the store's key."""

    key: bytes = field(repr=False)

    @classmethod
    def derive(cls, tenant_key: bytes) -> ValueKey:
        return cls(hmac.new(tenant_key, b"quotemem secret values v1", sha256).digest())

    def digest(self, value: str) -> str:
        return hmac.digest(self.key, value.encode("utf-8", errors="surrogatepass"),
                           "sha256").hex()


def value_digest(salt: bytes, value: str) -> str:
    """A client's digest of one forgotten value under the client's salt (``value-salt``)."""
    return hmac.new(salt, normalize_value(value).encode("utf-8", errors="surrogatepass"),
                    sha256).hexdigest()


class Pieces(Protocol):
    """What finds the pieces of cut values in a text (``agent.cut_values``)."""

    def spans(self, text: str) -> list[tuple[int, int]]: ...


@dataclass(frozen=True)
class SecretMatcher:
    """Finds kept values: the union detector's spans, every registered long value by its
    own characters (``exact``, ``exact_values.ExactValues``) wherever it stands, and every
    token (`match_tokens`) whose digest is in ``digests``: the short values (`is_short`),
    and values the registry holds by digest alone, so a value the model wrote again without
    its label is still found. ``digests`` maps a digest to whether its value is short.
    Without ``detect`` it finds only the given values, not what the detector recognizes.
    ``pieces`` find what a text holds of a value that was cut (``agent.cut_values``)."""

    key: ValueKey | None = None
    digests: Mapping[str, bool] = field(default_factory=dict[str, bool])
    exact: ExactValues | None = None
    detect: bool = True
    pieces: tuple[Pieces, ...] = ()

    def spans(self, text: str) -> list[tuple[str, int, int]]:
        found = secret_spans(text) if self.detect else []
        extra: list[tuple[str, int, int]] = []
        if self.exact is not None:
            extra.extend(("registered", start, end) for start, end in self.exact.spans(text))
        if self.key is not None and self.digests:
            key, digests = self.key, self.digests

            def registered(value: str) -> bool:
                return key.digest(value) in digests

            known: dict[str, bool] = {}
            for start, end in match_tokens(text):
                token = text[start:end]
                hit = known.get(token)
                if hit is None:
                    hit = known[token] = value_if(token, registered) is not None
                if hit:
                    extra.append(("registered", start, end))
        for piece in self.pieces:
            extra.extend(("registered", start, end) for start, end in piece.spans(text))
        return merge([*found, *extra]) if extra else found

    def values(self, text: str) -> list[tuple[str, str]]:
        """The (kind, normalized value) of the kept values in ``text``."""
        return span_values(text, self.spans(text))

    def mask(self, text: str, replacement: str = REDACTION) -> str:
        """``text`` with each value found replaced, the `REDACTION` markers it holds left as
        they are (`_unmarked`)."""
        spans = self.spans(text)
        if not spans:
            return text
        return _replaced(text, _unmarked(text, spans), replacement)


def _unmarked(text: str, spans: Sequence[tuple[str, int, int]]) -> list[tuple[int, int]]:
    """``spans`` (in order, apart) less the `REDACTION` markers ``text`` already holds: a
    marker is no value, so masking a masked text changes nothing. A span reaching into a
    marker keeps its other, non-blank pieces."""
    held: list[tuple[int, int]] = []
    found = text.find(REDACTION)
    while found >= 0:
        held.append((found, found + len(REDACTION)))
        found = text.find(REDACTION, found + len(REDACTION))
    pieces: list[tuple[int, int]] = []
    for _, start, end in spans:
        for low, high in held:
            if start < high and low < end:
                if start < low and text[start:low].strip():
                    pieces.append((start, low))
                start = max(start, high)
        if start < end and text[start:end].strip():
            pieces.append((start, end))
    return pieces


def _replaced(text: str, pieces: Sequence[tuple[int, int]], replacement: str) -> str:
    out: list[str] = []
    cursor = 0
    for start, end in pieces:
        out.extend((text[cursor:start], replacement))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def mask_across(texts: Sequence[str], matcher: SecretMatcher) -> list[str]:
    """Each text masked as `SecretMatcher.mask` masks it, with labels and values that two
    consecutive texts split found too (`secret_spans_across`)."""
    across = secret_spans_across(texts)
    result: list[str] = []
    for text, extra in zip(texts, across, strict=True):
        spans = merge([*matcher.spans(text), *extra])
        result.append(_replaced(text, _unmarked(text, spans), REDACTION) if spans else text)
    return result


# Placeholders -----------------------------------------------------------------------------
_PLACEHOLDER: Final = re.compile(r"\[secret-\d+\]")
REFUSED_QUOTE: Final = "[secret-binding-refused]"
"""The quote of a fact whose placeholders were swapped: no source holds it."""
ID_KEYS: Final = frozenset({"id", "handle", "request_id", "digest", "source_id", "entity",
                            "memory_id", "anchors", "revises"})
"""Keys whose string values are identifiers: scrubbed of registered values only, never by
the detector, so a real id or digest stays as it is (`SecretScrubbing.scrub_leaves`)."""


def _id_key(key: str) -> bool:
    return key in ID_KEYS or key.endswith(("_id", "_handle", "_digest", "_ids", "_handles"))


@dataclass
class SecretScrubbing:
    """The placeholders one provider request issued, for restoring its reply.

    Equal values get one placeholder and different values different ones, within this
    request only, wherever they stand: in a text, an identifier or an object key.
    """

    matcher: SecretMatcher
    originals: dict[str, str] = field(default_factory=dict[str, str])
    _assigned: dict[str, str] = field(default_factory=dict[str, str])
    _taken: set[str] = field(default_factory=set[str])
    _names: SecretMatcher | None = field(default=None, repr=False)

    def reserve(self, text: str) -> None:
        """Never issue a placeholder that already occurs in the outgoing text."""
        self._taken.update(_PLACEHOLDER.findall(text))

    def _placeholder(self, original: str) -> str:
        found = self._assigned.get(original)
        if found is not None:
            return found
        index = len(self.originals) + 1
        token = f"[secret-{index}]"
        while token in self._taken:
            index += 1
            token = f"[secret-{index}]"
        self._taken.add(token)
        self._assigned[original] = token
        self.originals[token] = original
        return token

    def scrub(self, text: str) -> str:
        return self._written(text, self.matcher.spans(text))

    def scrub_name(self, text: str) -> str:
        """``text``, an identifier or an object key, with every registered value (forgotten
        ones too) replaced and nothing the detector alone recognizes: a real id or digest
        stays as it is, a kept value copied into one does not."""
        if self._names is None:
            self._names = replace(self.matcher, detect=False, pieces=())
        return self._written(text, self._names.spans(text))

    def _written(self, text: str, spans: list[tuple[str, int, int]]) -> str:
        if not spans:
            return text
        pieces: list[str] = []
        cursor = 0
        for _, start, end in spans:
            pieces.extend((text[cursor:start], self._placeholder(text[start:end])))
            cursor = end
        pieces.append(text[cursor:])
        return "".join(pieces)

    def restore(self, text: str, allowed: Set[str] | None = None) -> str:
        """``text`` with the placeholders this request issued put back; with ``allowed``,
        only those placeholders, every other one left as written."""
        if not self.originals:
            return text

        def put(match: re.Match[str]) -> str:
            token = match.group(0)
            if allowed is not None and token not in allowed:
                return token
            return self.originals.get(token, token)

        return _PLACEHOLDER.sub(put, text)

    def issued_in(self, text: str) -> set[str]:
        """The placeholders this request issued that ``text`` holds."""
        return {token for token in _PLACEHOLDER.findall(text) if token in self.originals}

    @property
    def replaced(self) -> int:
        return len(self.originals)

    def scrub_leaves(self, value: object, *, name: bool = False) -> tuple[object, bool]:
        """Scrub every string leaf of a JSON value (`scrub`), and every object key and every
        leaf under an identifier key as a name (`scrub_name`): a model may alias a kept
        value into either, so neither passes unread."""
        if isinstance(value, str):
            scrubbed = self.scrub_name(value) if name else self.scrub(value)
            return scrubbed, scrubbed != value
        if isinstance(value, list):
            changed = False
            items: list[object] = []
            for item in cast(list[object], value):
                new, moved = self.scrub_leaves(item, name=name)
                items.append(new)
                changed = changed or moved
            return items, changed
        if isinstance(value, dict):
            changed = False
            fields: dict[str, object] = {}
            for key, item in cast(dict[str, object], value).items():
                written = self.scrub_name(key)
                new, moved = self.scrub_leaves(item, name=name or _id_key(key))
                fields[written] = new
                changed = changed or moved or written != key
            return fields, changed
        return value, False

    def restore_leaves(self, value: object, allowed: Set[str] | None = None) -> object:
        """Every string leaf of a JSON value restored (`restore`, with ``allowed``)."""
        if isinstance(value, str):
            return self.restore(value, allowed)
        if isinstance(value, list):
            return [self.restore_leaves(item, allowed) for item in cast(list[object], value)]
        if isinstance(value, dict):
            return {key: self.restore_leaves(item, allowed)
                    for key, item in cast(dict[str, object], value).items()}
        return value

    def reserve_leaves(self, value: object) -> None:
        """`reserve` every string leaf and every object key of a JSON value."""
        if isinstance(value, str):
            self.reserve(value)
        elif isinstance(value, list):
            for item in cast(list[object], value):
                self.reserve_leaves(item)
        elif isinstance(value, dict):
            for key, item in cast(dict[str, object], value).items():
                self.reserve(key)
                self.reserve_leaves(item)


def _fact_texts(fact: Mapping[str, Any], key: str) -> list[str]:
    value = fact.get(key)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        texts: list[str] = []
        for item in cast(list[object], value):
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict):
                texts.extend(text for text in cast(dict[str, object], item).values()
                             if isinstance(text, str))
        return texts
    return []


def _quotes(fact: Mapping[str, Any]) -> list[dict[str, Any]]:
    quotes: list[dict[str, Any]] = []
    groups = fact.get("support_groups")
    if isinstance(groups, list):
        for group in cast(list[object], groups):
            items = cast(dict[str, Any], group).get("quotes") if isinstance(group, dict) else None
            if isinstance(items, list):
                quotes.extend(cast(dict[str, Any], item) for item in cast(list[object], items)
                              if isinstance(item, dict))
    return quotes


@dataclass(frozen=True)
class ExtractionTexts:
    """The texts of one extraction request, scrubbed, that its reply may take values from:
    each listed memory's texts by its handle, every source's text, and the fresh sources'
    (the request's own batch)."""

    memories: Mapping[str, tuple[str, ...]]
    sources: tuple[str, ...]
    fresh: tuple[str, ...]


def restore_reply(document: object, scrubbing: SecretScrubbing,
                  request: ExtractionTexts | None = None) -> tuple[object, int]:
    """Restore a chat reply's JSON leaves, refusing swapped placeholders.

    For an extraction reply (``facts``), each placeholder a fact's statement, keywords or
    naming holds must occur in that fact's own quotes, and one its ``corrects_text`` holds
    in its quotes or in the texts of a memory it revises; a fact that fails is returned
    unrestored with every quote replaced by `REFUSED_QUOTE`, which no source holds, so the
    quote check refuses exactly that fact.

    With ``request`` (an extraction request's texts), each string gets back only the
    placeholders it may take: a fact's quotes those of any source, its statement, keywords
    and naming those of its quotes, its ``corrects_text`` those and the revised memories',
    its other fields (time, sensitivity) those of its quotes or of the fresh sources, and
    every other string of the reply (new entities, unresolved referents) those of the
    fresh sources only. A placeholder that names a value of another memory or of an
    earlier batch stays as written. A reply to any other request (a judge's, a reader's)
    gets every placeholder back.

    Returns:
        The restored document and how many facts were refused.
    """
    if not isinstance(document, dict) or not isinstance(
            cast(dict[str, Any], document).get("facts"), list):
        return scrubbing.restore_leaves(cast(object, document)), 0

    def issued(texts: Iterable[str]) -> set[str]:
        return set[str]().union(*(scrubbing.issued_in(text) for text in texts))

    sources = None if request is None else issued(request.sources)
    fresh = None if request is None else issued(request.fresh)
    refused = 0
    reply = cast(dict[str, Any], document)
    facts: list[object] = []
    for fact in cast(list[object], reply["facts"]):
        if not isinstance(fact, dict):
            facts.append(fact)
            continue
        values = cast(dict[str, Any], fact)
        quoted = issued(text for quote in _quotes(values)
                        if isinstance(text := quote.get("quote"), str))
        if sources is not None:
            quoted &= sources
        told = issued(text for key in ("statement", "keywords", "naming")
                      for text in _fact_texts(values, key))
        corrected = issued(_fact_texts(values, "corrects_text"))
        revised = set[str]() if request is None else issued(
            text for handle in cast(list[object], values.get("revises") or [])
            if isinstance(handle, str) for text in request.memories.get(handle, ()))
        if told <= quoted and corrected <= quoted | revised:
            allowed: dict[str, set[str] | None] = {
                "support_groups": sources, "statement": quoted, "keywords": quoted,
                "naming": quoted, "corrects_text": quoted | revised}
            other = None if fresh is None else quoted | fresh
            facts.append({key: scrubbing.restore_leaves(item, allowed.get(key, other))
                          for key, item in values.items()})
            continue
        refused += 1
        facts.append({**values, "support_groups": [
            {**group, "quotes": [{**quote, "quote": REFUSED_QUOTE} for quote in _quotes(
                {"support_groups": [group]})]}
            for group in cast(list[dict[str, Any]], values.get("support_groups") or [])]})
    rest: dict[str, Any] = {key: item for key, item in reply.items() if key != "facts"}
    restored = cast(dict[str, Any], scrubbing.restore_leaves(rest, fresh))
    restored["facts"] = facts
    return {key: restored[key] for key in reply}, refused
