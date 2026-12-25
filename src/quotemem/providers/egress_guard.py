"""The provider egress guard: armed values are masked in every provider request.

Every request a provider receives (extraction, judges, embeddings, recall text) passes
through `mask_payload` before it is sent (``egress_filters``). Each string in the request is
matched against the armed values (``store.forgotten_needles``) of the request's declared scope,
or of every scope when it declares none, and each hit is replaced by `MASK` characters of the
same length. The scope is declared where work begins (`texts_of`): each HTTP request that names
a user, each background job and each question to the assistant. The guard has no exemption: the
only text it leaves is a user message of the ``agent`` Add mode's own exception, which the
extraction call declares with its sources' facts (`request_texts`, `extraction_texts`), in
its own scope, and the scope rule decides (``forgotten_needles.acts_on``). The guard counts
its masks per request; it records no text.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, cast

from quotemem.core.extraction_policy import learns_again
from quotemem.core.privacy_words import MASK
from quotemem.store.forgotten_needles import AddMode, ForgottenNeedles, TextRole, TextUnit

if TYPE_CHECKING:
    from quotemem.core.extraction_policy import ExtractionPolicyConfigV2
    from quotemem.ingestion.context import ExtractionContext


@dataclass(frozen=True, slots=True)
class RequestTexts:
    """What a provider request carries, for the scope rule.

    Attributes:
        scope_id: The scope whose armed values apply.
        mode: The Add mode of the request's messages.
        messages: The messages the request carries, with role, receipt and date. A text
            not among them (a prompt, a statement, a query) is masked wherever a value
            hits it.
    """

    scope_id: str
    mode: AddMode
    messages: tuple[TextUnit, ...] = field(default=(), repr=False)


_EGRESS_FACTS: ContextVar[RequestTexts | None] = ContextVar("quotemem_egress_request", default=None)


@contextmanager
def request_texts(texts: RequestTexts) -> Iterator[None]:
    """Declare, for the provider requests sent inside the block, what they carry."""
    token = _EGRESS_FACTS.set(texts)
    try:
        yield
    finally:
        _EGRESS_FACTS.reset(token)


def texts_of(scope_id: str) -> AbstractContextManager[None]:
    """Declare whose texts the provider requests sent inside the block carry. Every entrance of
    a request or of background work declares it; `request_texts` inside says more."""
    return request_texts(RequestTexts(scope_id, AddMode.FULL))


def current_request() -> RequestTexts | None:
    """The request facts declared for the current context, if any."""
    return _EGRESS_FACTS.get()


def extraction_texts(context: ExtractionContext, policy: ExtractionPolicyConfigV2,
                     ) -> RequestTexts:
    """The request facts of an extraction call: its scope, its Add mode and every source
    it shows, with role, receipt and date."""
    agent = learns_again(policy.parameters.chat_forget)
    return RequestTexts(context.scope_id, AddMode.AGENT if agent else AddMode.FULL, tuple(
        TextUnit(source.source_id, source.text, _role(source.role),
                 source.run.head.ingested_at,
                 source.run.head.ingested_at if source.observed_at is None
                 else source.observed_at)
        for source in context.sources))


def part_texts(texts: RequestTexts, parts: Sequence[str]) -> RequestTexts:
    """The facts of a request that carries only ``parts`` of those messages: each part has the
    role, receipt and date of the messages it is in."""
    return replace(texts, messages=tuple(
        replace(unit, text=part) for part in dict.fromkeys(parts) for unit in texts.messages
        if part in unit.text))


def _role(value: str) -> TextRole:
    try:
        return TextRole(value)
    except ValueError:
        return TextRole.SYSTEM


def _overlaps(start: int, end: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(low < end and start < high for low, high in ranges)


def _forms(text: str) -> set[str]:
    """A message's text as a request may carry it: as written, and as a JSON string's body."""
    return {text, json.dumps(text)[1:-1], json.dumps(text, ensure_ascii=False)[1:-1]}


def _spared(text: str, hits: Sequence[tuple[int, int]], port: ForgottenNeedles,
            texts: RequestTexts) -> set[tuple[int, int]]:
    """The hits of ``text`` that lie inside a declared message and that no plan acting
    on that message covers there."""
    spared: set[tuple[int, int]] = set()
    for unit in texts.messages:
        for form in _forms(unit.text) if unit.text else ():
            acting = port.char_ranges(texts.scope_id, replace(unit, text=form), texts.mode)
            offset = text.find(form)
            while offset >= 0:
                limit = offset + len(form)
                for start, end in hits:
                    if offset <= start and end <= limit and not _overlaps(
                            start - offset, end - offset, acting):
                        spared.add((start, end))
                offset = text.find(form, offset + 1)
    return spared


def _hits(text: str, port: ForgottenNeedles, scopes: Sequence[RequestTexts],
          ) -> list[tuple[int, int]]:
    """The ranges of ``text`` to mask: every scope's hits but those its declared messages
    spare."""
    masked: set[tuple[int, int]] = set()
    for texts in scopes:
        unit = TextUnit(unit_id="", text=text, role=TextRole.SYSTEM)
        hits = port.char_ranges(texts.scope_id, unit, texts.mode)
        if hits:
            spared = _spared(text, hits, port, texts) if texts.messages else set[
                tuple[int, int]]()
            masked.update(hit for hit in hits if hit not in spared)
    merged: list[tuple[int, int]] = []
    for start, end in sorted(masked):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _mask_text(text: str, port: ForgottenNeedles, scopes: Sequence[RequestTexts],
               ) -> tuple[str, int]:
    masked = _hits(text, port, scopes)
    if not masked:
        return text, 0
    pieces: list[str] = []
    done = 0
    for start, end in masked:
        pieces.append(text[done:start])
        pieces.append(MASK * (end - start))
        done = end
    pieces.append(text[done:])
    return "".join(pieces), len(masked)


def _walk(value: Any, port: ForgottenNeedles, scopes: Sequence[RequestTexts],
          ) -> tuple[Any, int]:
    if isinstance(value, str):
        return _mask_text(value, port, scopes)
    if isinstance(value, dict):
        items = cast("dict[str, Any]", value)
        out: dict[str, Any] = {}
        count = 0
        for key, item in items.items():
            out[key], added = _walk(item, port, scopes)
            count += added
        return out, count
    if isinstance(value, list | tuple):
        seq = cast("Sequence[Any]", value)
        masked: list[Any] = []
        count = 0
        for item in seq:
            new, added = _walk(item, port, scopes)
            masked.append(new)
            count += added
        return masked, count
    return value, 0


def mask_payload(payload: dict[str, Any], port: ForgottenNeedles,
                 ) -> tuple[dict[str, Any], int]:
    """Mask the armed values in a provider request.

    A request with declared facts (`request_texts`) is masked with its own scope's armed values
    only, sparing the agent mode's exception there; another scope's values are not its to
    mask. A request with no declared facts is masked with every scope's armed values.

    Args:
        payload: The JSON request body; it is not changed.
        port: The store's armed values.

    Returns:
        The body to send and the number of masked hits.
    """
    scope_ids = port.scope_ids()
    if not scope_ids:
        return payload, 0
    declared = current_request()
    # A request that declares its scope carries that scope's texts: only its armed values
    # apply (another user's forget covers that user's data, never this user's own mention).
    # An undeclared request masks every scope's (fail safe).
    scopes = [declared] if declared is not None else [
        RequestTexts(scope_id, AddMode.FULL) for scope_id in scope_ids]
    masked, count = _walk(payload, port, scopes)
    return cast("dict[str, Any]", masked), count
