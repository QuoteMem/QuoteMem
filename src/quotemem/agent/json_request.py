"""The JSON object a request carries, as every route the service answers itself reads it.

The memory routes have a contract of their own (``quotemem.adapters.http.models``). The routes of
the gateway and of the console read their body here, and nowhere else.
"""

from __future__ import annotations

import json
from typing import cast

from quotemem.core.request_json import request_json


def json_object(body: bytes | None) -> dict[str, object] | None:
    """One JSON object (`core.request_json`) whose every text is valid Unicode; None for
    anything else.

    ``json.loads`` takes the escape of a lone surrogate (``\\ud800``), which no later UTF-8
    encoding (the relay, a model call, the store) can carry, so such a body is refused as
    invalid as a whole. Escaped pairs are kept. A body nested too deep to read is refused too.

    Args:
        body: The body as received; None for one that was not read whole.
    """
    if body is None:
        return None
    try:
        value = request_json(body)
        if b"\\u" in body:
            json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        return None
    return cast(dict[str, object], value) if isinstance(value, dict) else None
