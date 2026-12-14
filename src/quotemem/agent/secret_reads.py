"""The pieces of what the service shows of kept privacy data (``QUOTEMEM_PRIVACY_DATA``); the
rule itself is ``agent.privacy_projection``.

- `describe`: how a forget prepare with the switch on names a value: by its kind and, for
  a value of 16 or more characters, its last four characters.
- `identifier`: the fields that hold identifiers and codes (ids, digests, handles,
  bindings, keys, cursors and a forget receipt's worker and source tokens), which the
  projection reads without the detector, so none is rewritten.
- `header`: one request header.
"""

from __future__ import annotations

from typing import Any, Final, cast

_ID_SUFFIXES: Final = ("_id", "_ids", "_digest", "_hash", "_ref", "_key", "_binding",
                       "_handle", "_handles", "_intent", "_mark", "cursor", "_at", "_ms")
_ID_KEYS: Final = frozenset({"id", "ids", "handle", "digest", "code", "status", "detail",
                             "outcome", "effect", "kind", "role", "action", "source_id",
                             "anchors", "revises", "schema_version", "retention_notice",
                             "confirmation", "worker_token", "source_token", "conversation"})
LAST_SHOWN: Final = 4
SHOWN_FROM: Final = 16
"""A value this long shows its last `LAST_SHOWN` characters in a forget prepare."""


def identifier(key: str) -> bool:
    """Whether a field holds an identifier or a code, never stored text."""
    return key in _ID_KEYS or key.endswith(_ID_SUFFIXES)


def describe(kind: str, value: str) -> str:
    """How a forget prepare names one value: ``[github token …3f9a]`` or ``[password]``."""
    label = kind.replace("_", " ") if kind not in {"registered", "credential"} else "secret"
    shown = value.strip()
    if len(shown) >= SHOWN_FROM:
        return f"[{label} …{shown[-LAST_SHOWN:]}]"
    return f"[{label}]"


def header(scope: dict[str, Any] | Any, name: bytes) -> bytes | None:
    """One request header's value, or None."""
    for key, value in cast(list[tuple[bytes, bytes]], scope.get("headers", [])):
        if key.lower() == name:
            return value
    return None
