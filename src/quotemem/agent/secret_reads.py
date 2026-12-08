"""What the service shows of kept secrets (``QUOTEMEM_KEEP_SECRETS``).

- With the switch off in a folder that kept secrets, every answer that carries stored
  text has each kept value replaced by ``[redacted credential]`` (`mask_body`), and a
  Search query has its kept values hidden first, so a Search by a value finds nothing.
- A forget's answers never show a value: a prepare with the switch on names each value by
  its kind and, for a value of 16 or more characters, its last four characters
  (`describe`); every other forget answer hides it.
- Identifier fields (ids, digests, handles, bindings, keys, cursors and a forget receipt's
  worker and source tokens) are never changed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Final, cast

from quotemem.agent.secrets import REDACTION, SecretMatcher, span_values

_ID_SUFFIXES: Final = ("_id", "_ids", "_digest", "_hash", "_ref", "_key", "_binding",
                       "_handle", "_handles", "_intent", "cursor", "_at", "_ms")
_ID_KEYS: Final = frozenset({"id", "ids", "handle", "digest", "code", "status", "detail",
                             "outcome", "effect", "kind", "role", "action", "source_id",
                             "anchors", "revises", "schema_version", "retention_notice",
                             "confirmation", "worker_token", "source_token"})
LAST_SHOWN: Final = 4
SHOWN_FROM: Final = 16
"""A value this long shows its last `LAST_SHOWN` characters in a forget prepare."""


def identifier(key: str) -> bool:
    """Whether a field holds an identifier or a code, never stored text."""
    return key in _ID_KEYS or key.endswith(_ID_SUFFIXES)


def mask_leaves(value: object, mask: Callable[[str], str]) -> tuple[object, bool]:
    """Every string of a JSON value passed through ``mask``, identifiers excepted."""
    if isinstance(value, str):
        masked = mask(value)
        return masked, masked != value
    if isinstance(value, list):
        changed = False
        items: list[object] = []
        for item in cast(list[object], value):
            new, moved = mask_leaves(item, mask)
            items.append(new)
            changed = changed or moved
        return items, changed
    if isinstance(value, dict):
        changed = False
        fields: dict[str, object] = {}
        for key, item in cast(dict[str, object], value).items():
            if identifier(key):
                fields[key] = item
                continue
            new, moved = mask_leaves(item, mask)
            fields[key] = new
            changed = changed or moved
        return fields, changed
    return value, False


def mask_body(body: bytes, mask: Callable[[str], str]) -> bytes:
    """An answer body with every stored text masked; a body that is not JSON is masked as
    text. An unchanged body is returned as it was."""
    try:
        document: object = json.loads(body)
    except (ValueError, RecursionError):
        text = body.decode("utf-8", errors="replace")
        masked = mask(text)
        return body if masked == text else masked.encode("utf-8")
    masked_document, changed = mask_leaves(document, mask)
    if not changed:
        return body
    return json.dumps(masked_document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def describe(kind: str, value: str) -> str:
    """How a forget prepare names one value: ``[github token …3f9a]`` or ``[password]``."""
    label = kind.replace("_", " ") if kind not in {"registered", "credential"} else "secret"
    shown = value.strip()
    if len(shown) >= SHOWN_FROM:
        return f"[{label} …{shown[-LAST_SHOWN:]}]"
    return f"[{label}]"


def described(matcher: SecretMatcher) -> Callable[[str], str]:
    """A mask that names each value as `describe` does."""
    def mask(text: str) -> str:
        spans = matcher.spans(text)
        if not spans:
            return text
        pieces: list[str] = []
        cursor = 0
        for kind, start, end in spans:
            # The value itself decides what shows: a label in the span ("password is") is
            # no part of its length.
            values = [value for _, value in span_values(text, [(kind, start, end)])]
            shown = max(values, key=len) if values else text[start:end]
            pieces.extend((text[cursor:start], describe(kind, shown)))
            cursor = end
        pieces.append(text[cursor:])
        return "".join(pieces)

    return mask


def hidden(matcher: SecretMatcher) -> Callable[[str], str]:
    """A mask that writes ``[redacted credential]`` over each value."""
    return lambda text: matcher.mask(text, REDACTION)


def header(scope: dict[str, Any] | Any, name: bytes) -> bytes | None:
    """One request header's value, or None."""
    for key, value in cast(list[tuple[bytes, bytes]], scope.get("headers", [])):
        if key.lower() == name:
            return value
    return None
