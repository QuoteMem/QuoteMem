"""The reply of one parse vote and its strict provider schema (``forget-parse-reply-v1``).

The parse (``forget/parse.py``) reads these replies; the provider output registry
(``providers/contracts.py``, ``core/inference.py``) names them. This module imports only core
types, so the registry can name the reply without the parse.
"""

from __future__ import annotations

import json
from typing import Any, Final, Literal, cast, get_args

from pydantic import field_validator, model_validator

from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_output import AdvertisedRequest
from quotemem.store.metadata import StrictModel

RequestAnswer = Literal["yes", "no", "unsure"]
KindAnswer = Literal["entity", "names", "tie", "attribute", "value", "fact", "none", "unsure"]
AboutAnswer = Literal["user", "other", "unclear", "none"]
NoneAnswer = Literal["dismissal", "reminder", "question", "instruction", "plan", "report", "none",
                     "not_applicable"]
"""The answers a vote's reply may give (`ParseReplyV1`)."""
VALUE: Final = "value"
"""The kind of a request for one value (`KindAnswer`)."""

PARSE_SCHEMA_ID: Final = "forget-parse-reply-v1"
PREVIOUS: Final = "previous"
"""The id of the previous user message among a parse's quoted texts."""
HELD: Final = "held"
"""The key of the names the user's memories hold that a parse's message shows (a JSON list;
never quoted by a reply)."""


UNSOURCED: Final = ""
"""The source of a quote a reply wrote as its words alone (`QuoteV1`)."""


class QuoteV1(StrictModel):
    """Words of a reply, copied from one offered text (a sentence id or ``previous``).

    A provider in JSON object mode is not held to the advertised schema, and a vote often
    writes a quote as its words alone. Such a quote names no source: it is kept under
    `UNSOURCED`, and the parse accepts it only as exact words of its target sentence, as it
    accepts every sourced quote. Without this the whole vote was lost for how it wrote one
    optional quote.
    """

    source: str
    text: str

    @model_validator(mode="before")
    @classmethod
    def _words_alone(cls, value: object) -> object:
        return dict(source=UNSOURCED, text=value) if isinstance(value, str) else value


class ParseReplyV1(StrictModel):
    """One vote's reply about the target sentence (the prompt file defines each field)."""

    request: RequestAnswer
    kind: KindAnswer
    about: AboutAnswer
    asked: list[QuoteV1]
    scope: list[QuoteV1]
    replacement: QuoteV1 | None
    none_reason: NoneAnswer

    @field_validator("replacement", mode="before")
    @classmethod
    def _one_quote(cls, value: object) -> object:
        """A vote may write its one replacement as a list, like the quotes beside it."""
        if not isinstance(value, list):
            return value
        quotes = cast(list[object], value)
        if len(quotes) > 1:
            return quotes
        return quotes[0] if quotes else None


SCREEN_SCHEMA_ID: Final = "forget-screen-reply-v1"


class ScreenReplyV1(StrictModel):
    """One screen vote: the offered sentences that ask, or may ask, to forget (the prompt file
    defines each field)."""

    asks: list[str]
    unsure: list[str]


def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}


def _choices(answer: object) -> dict[str, Any]:
    return {"type": "string", "enum": list(get_args(answer))}


def advertise_forget_parse(request: AdvertisedRequest) -> dict[str, Any]:
    """The strict ``forget-parse-reply-v1`` schema of one request: a quote may cite only the
    sentences the request offers, or the previous message.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a request that lost its sentences.
    """
    try:
        payload = cast(dict[str, object], json.loads(request.messages[-1].content))
        rows = cast(list[dict[str, object]], payload["sentences"])
        offered = [str(row["id"]) for row in rows]
    except (IndexError, KeyError, TypeError, ValueError):
        raise QuoteMemError("binding_mismatch", "A forget parse request lost its sentences") \
            from None
    if not offered or len(set(offered)) != len(offered):
        raise QuoteMemError("binding_mismatch", "A forget parse request repeats a sentence")
    quote = _closed({"source": {"type": "string", "enum": [*offered, PREVIOUS]},
                     "text": {"type": "string", "minLength": 1}})
    return _closed({
        "request": _choices(RequestAnswer), "kind": _choices(KindAnswer),
        "about": _choices(AboutAnswer), "asked": {"type": "array", "items": quote},
        "scope": {"type": "array", "items": quote},
        "replacement": {"anyOf": [quote, {"type": "null"}]},
        "none_reason": _choices(NoneAnswer),
    })


def advertise_forget_screen(request: AdvertisedRequest) -> dict[str, Any]:
    """The strict ``forget-screen-reply-v1`` schema of one request: ids of the sentences the
    request offers only.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a request that lost its sentences.
    """
    try:
        payload = cast(dict[str, object], json.loads(request.messages[-1].content))
        rows = cast(list[dict[str, object]], payload["sentences"])
        offered = [str(row["id"]) for row in rows]
    except (IndexError, KeyError, TypeError, ValueError):
        raise QuoteMemError("binding_mismatch", "A forget screen request lost its sentences") \
            from None
    if not offered or len(set(offered)) != len(offered):
        raise QuoteMemError("binding_mismatch", "A forget screen request repeats a sentence")
    ids = {"type": "array", "maxItems": len(offered),
           "items": {"type": "string", "enum": offered}}
    return _closed({"asks": ids, "unsure": ids})
