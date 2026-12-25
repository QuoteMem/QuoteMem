"""The JSON of a request, as every route reads it: each field named once.

A body that names a field twice says two things. One reader would act on the first and another
on the last, so no route acts on it: the gateway passes it on as it came, and whoever answers
refuses it as an invalid request. The numbers JSON does not have (``NaN``) are refused too.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from pydantic import BaseModel

from quotemem.core.errors import QuoteMemError


def _named_once(fields: list[tuple[str, object]]) -> dict[str, object]:
    found = dict(fields)
    if len(found) != len(fields):
        raise ValueError("A field is named twice")
    return found


def _no_number(name: str) -> object:
    raise ValueError(f"{name} is not JSON")


def request_json(body: bytes | str, *,
                 parse_float: Callable[[str], object] | None = None) -> object:
    """The JSON value of a request's body.

    Raises:
        ValueError: When it is no JSON, or names a field twice at any depth.
        RecursionError: When it is nested too deep to read.
    """
    return json.loads(body, object_pairs_hook=_named_once, parse_constant=_no_number,
                      parse_float=parse_float)


def parsed[T: BaseModel](model: type[T], body: bytes, what: str) -> T:
    """``body`` as one request of ``model``.

    Raises:
        QuoteMemError: ``invalid_request``, naming ``what``, for any body it does not accept.
    """
    try:
        request_json(body)
        return model.model_validate_json(body)
    except (ValueError, RecursionError):
        raise QuoteMemError("invalid_request", f"{what} request is invalid") from None
