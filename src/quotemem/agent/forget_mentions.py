"""Resolve a receipt's remaining memories from the user's listing at delivery."""

from __future__ import annotations

import json
from itertools import batched
from typing import TYPE_CHECKING, Any, cast

from quotemem.core.forget_outcome import VERIFIED

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore

# Receipt protocol values used by both chat reports and keyed confirmations.
_SUCCESS_STATUSES = (VERIFIED, "forgotten")
_READABLE_REMAIN = "readable"
_LIMIT = 5


def _object(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_object(entry) for entry in cast(list[object], value)]


def _readable(report: dict[str, Any]) -> list[str]:
    """Keep only specific memory witnesses. A count or a past loss is not one."""
    if report.get("status") in _SUCCESS_STATUSES:
        return []
    statement = _object(_object(report.get("receipt")).get("statement"))
    rows = _items(report.get("remains")) or _items(statement.get("remains"))
    for member in _items(report.get("outcomes")):
        if member.get("status") == "incomplete":
            rows.extend(_items(member.get("remains")))
    return list(dict.fromkeys(
        mid for row in rows if row.get("surface") == "memory_head"
        and row.get("kind") == _READABLE_REMAIN and isinstance(mid := row.get("row_ref"), str)
        and 0 < len(mid) <= 64))


def with_mentions(store: AgentStore, user: str, body: bytes) -> dict[str, Any] | None:
    """Decorate a confirmation, keyed replay or Add with up to five current statements.

    A replay reads the listing again. Nothing is copied into the receipt, and a
    concurrent change of the user's view invalidates the entire enrichment.
    """
    from quotemem.api.memory_list import MAX_LIST_LIMIT, MemoryListRequestV1

    answer = _object(json.loads(body))
    reports = _items(_object(answer.get("agent")).get("forgets"))
    if not reports:
        reports = [answer, _object(answer.get("receipt"))]
    selections = [(row, _readable(row)) for row in reports]
    wanted = list(dict.fromkeys(mid for _, ids in selections for mid in ids))
    if not wanted or (mark := store.view_mark(user)) is None:
        return None
    shown: dict[str, str] = {}
    for group in batched(wanted, MAX_LIST_LIMIT):
        request = MemoryListRequestV1(user_id=user, memory_ids=list(group), limit=len(group))
        page = _object(json.loads(store.list_memories(request)))
        for item in _items(page.get("memories")):
            shown[item["memory_id"]] = item["statement"]
    if not shown or store.view_mark(user) != mark:
        return None
    for report, ids in selections:
        found = [mid for mid in ids if mid in shown]
        if found:
            report["still_mentions"] = [
                {"memory_id": mid, "statement": shown[mid]} for mid in found[:_LIMIT]]
        if len(found) > _LIMIT:
            report["still_mentions_more"] = len(found) - _LIMIT
    return answer
