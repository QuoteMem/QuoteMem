"""Word a forget's account when it is delivered, with the texts the user's listing shows then.

A receipt holds ids and counts (``core.forget.ForgetAccountV1``). The statements it speaks of
are read from the current listing for every answer, a repeated one too, and are stored nowhere.
`account_message` is the one place that says an account in English; a client in another
language words it by its ``state`` and ``reason``.

A memory marked sensitive is counted here and never quoted: a reply can go to an agent with
nobody there, and the user opens the memory in their own list. A question has its person
(``service.forget_lines``) and shows it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from itertools import batched
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.forget_outcome import VERIFIED

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore

# Receipt protocol values used by both chat reports and keyed confirmations.
_SUCCESS_STATUSES = (VERIFIED, "forgotten")
_READABLE_REMAIN = "readable"
_HEAD, _LOST, _UNCHECKED, _HELD = "memory_head", "bundled", "unchecked", "protected"
_LIMIT = 5
_SHOWN = 3
"""The most statements one sentence of a message quotes."""

_NOTHING: Final[Mapping[str, str]] = {
    "refused": "Nothing was forgotten. What looked close was read as something else.",
    "held": "Nothing was forgotten. What you mean was found, but the program could not make sure "
            "that only this would go.",
    "undecided": "Nothing was forgotten, because it was not clear whether this was meant.",
    "unfinished": "Not finished: the service could not complete this. Ask again.",
    "unclear": "Nothing was forgotten, because the request could not be read. Say plainly what "
               "to forget.",
    "declined": "Nothing was forgotten, because no line that takes something was picked. The "
                "question is over.",
    "expired": "Nothing was forgotten, because the question is no longer open. Ask again.",
    "nothing_matched": "Nothing was forgotten, because no stored memory was read as telling it.",
}
"""What a request that changed nothing says, by its reason."""
_ABOUT: Final = ("held", "undecided", "unfinished")
"""The reasons that speak of the memories left, which stand beside them."""

_PARTLY: Final[Mapping[str, str]] = {
    "refused": "Part of it was read as something else.",
    "held": "The program could not make sure that nothing else would go with the rest.",
    "undecided": "It was not clear whether the rest was meant.",
    "unfinished": "The service could not complete all of it. Ask again.",
    "unclear": "Part of the request could not be read. Say plainly what to forget.",
    "declined": "The rest stays, because no line that takes something was picked. The question "
                "is over.",
    "expired": "The question about the rest is no longer open. Ask again.",
    "nothing_matched": "No stored memory was read as telling part of it.",
}
"""What a request that did not do all it asked for says, by its reason."""

_NO_LINE: Final = "May be meant too, but no line takes it"
_ASK_ALONE: Final = " Name it to ask about it."
_NO_LINE_HELD: Final = "No line takes this, because it would take words that stay"
"""What a question says of the memories it does not offer."""
_ONE_EACH: Final = ("That answer took nothing: it does not say for sure which lines you mean. Name "
                    "one number for each memory.")
"""What a question says when it comes back after an answer that picked no line for sure."""

UNREAD: Final = (
    "It is not known what this request did: part of it may be done. Send the same request again "
    "to see, or look at the list of memories. If the service keeps failing, start it again first.")
"""What an Add or a forget says when an error stood between its work and its answer."""
_ONCE_MORE: Final = ("then send the same request again: part of it may be done, and nothing that "
                     "was stored is lost.")
UNREAD_DISK: Final[Mapping[str, str]] = {
    "storage_full": f"The disk with the memories is full. Free some space, {_ONCE_MORE}",
    "storage_failed": "The disk with the memories cannot be read or written. Repair it, "
                      f"{_ONCE_MORE}"}
"""What the same request says when that error is the disk's."""

type _Texts = Mapping[str, str | None]
"""What the user's listing shows now, by memory id; None for a memory marked sensitive."""


def _object(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_object(entry) for entry in cast(list[object], value)]


def _heads(rows: Sequence[Mapping[str, Any]], *kinds: str) -> list[str]:
    """The memories among ``rows`` that may still be read, of these kinds when any are given."""
    return list(dict.fromkeys(
        mid for row in rows if row.get("surface") == _HEAD and row.get("kind") != _LOST
        and (not kinds or row.get("kind") in kinds)
        and isinstance(mid := row.get("row_ref"), str) and 0 < len(mid) <= 64))


def _statement(report: Mapping[str, Any]) -> dict[str, Any]:
    """What the receipt of an in-chat forget keeps of its confirmation."""
    return _object(_object(report.get("receipt")).get("statement"))


def _mentioning(report: Mapping[str, Any], *, local_only: bool) -> list[str]:
    """The memories a report says still mention it: what is left, and what was kept because it
    was read as something else. A count or a past loss is not one, and what is left beside a
    question is what no line of it takes."""
    account = _object(report.get("account"))
    if account:
        left = _items(account.get("left"))
        if local_only:
            # Local candidates have no verdict. Keep the unchecked count without quoting them.
            left = [row for row in left if row.get("kind") != _UNCHECKED]
        return list(dict.fromkeys((
            *_heads(left), *_heads(_items(account.get("kept"))))))
    if report.get("status") in _SUCCESS_STATUSES:
        return []
    rows = _items(report.get("remains")) or _items(_statement(report).get("remains"))
    for member in _items(report.get("outcomes")):
        if member.get("status") == "incomplete":
            rows.extend(_items(member.get("remains")))
    return _heads(rows, _READABLE_REMAIN)


def _reworded(report: Mapping[str, Any]) -> list[str]:
    rows = _object(report.get("account")).get("reworded")
    return [mid for mid in cast(list[object], rows) if isinstance(mid, str)] if isinstance(
        rows, list) else []


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _statements(ids: Sequence[str], texts: _Texts) -> list[tuple[str, str]]:
    """The memories of ``ids`` a reply may quote, with what they say."""
    return [(mid, text) for mid in ids if (text := texts.get(mid)) is not None]


def _quoted(ids: Sequence[str], texts: _Texts) -> str:
    """The first statements of ``ids`` the listing shows, how many more it shows, and how many
    are marked sensitive."""
    shown = [f"'{text}'" for _, text in _statements(ids, texts)]
    marked = sum(mid in texts for mid in ids) - len(shown)
    if not shown:
        return f"{_count(marked, 'memory', 'memories')} marked sensitive" if marked else ""
    more = [f"{len(shown) - _SHOWN} more"] if len(shown) > _SHOWN else []
    if marked:
        more.append(f"{marked} marked sensitive")
    return "; ".join(shown[:_SHOWN]) + (", and " + " and ".join(more) if more else "")


def account_message(account: Mapping[str, Any], texts: _Texts) -> str:
    """What one account says, in English.

    Args:
        account: The account as an answer carries it (``ForgetAccountV1``).
        texts: What the user's listing shows now. A memory it does not show is counted and
            not quoted.
    """
    state, reason = account.get("state"), account.get("reason")
    left, kept = _items(account.get("left")), _heads(_items(account.get("kept")))
    search = _object(account.get("search"))
    standing = _heads(left)
    places = sum(row.get("count", 1) for row in left if row.get("surface") != _HEAD
                 and row.get("kind") != _UNCHECKED)
    unread = sum(row.get("count", 1) for row in left if row.get("kind") == _UNCHECKED) + (
        account.get("unread") or 0)
    details: list[str] = []
    if places:
        details.append(f"{_count(places, 'place', 'places')} in Original text may still tell it.")
    if unread:
        details.append(f"{_count(unread, 'place was', 'places were')} not checked.")
    protected = _heads(left, _HELD)
    if any(mid in texts and texts[mid] is None for mid in protected):
        details.append("Check sensitive memories in Memories.")
    if state == "asks":
        held = [mid for mid in protected if texts.get(mid) is not None]
        return " ".join((*([_ONE_EACH] if reason == "unclear" else []), *(
            f"{why}: {named}.{more}" for why, more, ids in (
                (_NO_LINE, _ASK_ALONE, [mid for mid in standing if mid not in held]),
                (_NO_LINE_HELD, "", held)) if (named := _quoted(ids, texts))),
            *details,
            *([_searched(search)] if search else [])))
    gone, reworded = len(account.get("gone") or ()), _reworded({"account": account})
    lost = sum(row.get("kind") == _LOST for row in left)
    said: list[str] = []
    if gone:
        said.append(f"Forgot {_count(gone, 'memory', 'memories')}.")
    if reworded:
        said.append(f"Changed {_count(len(reworded), 'memory', 'memories')}.")
        if _statements(reworded, texts):
            now = _quoted(reworded, texts)
            said.append(f"{'It now reads' if len(reworded) == 1 else 'They now read'}: {now}.")
    if not gone and not reworded and (messages := account.get("messages")):
        if state == "nothing":
            said.append(f"Words in {_count(messages, 'message', 'messages')} are hidden.")
        else:
            said.append(f"This request hid words in {_count(messages, 'message', 'messages')} "
                        "and forgot no memories.")
    elif sentences := account.get("sentences"):
        said.append(f"Words in {_count(sentences, 'sentence', 'sentences')} are hidden.")
    if state == "forgotten" and not said:
        said.append("Forgot it.")
    about = state == "nothing" and reason in _ABOUT
    if state == "nothing":
        said.insert(0, _NOTHING.get(str(reason), "Nothing was changed."))
    if lost:
        said.append(f"{_count(lost, 'memory', 'memories')} lost more than you asked for.")
    unchecked = _heads(left, _UNCHECKED)
    standing = [mid for mid in standing if mid not in unchecked]
    if stays := _quoted(standing, texts):
        said.append(f"{'It is about' if about else 'This can still be read'}: {stays}.")
    if pending := _quoted(unchecked, texts):
        said.append(f"Not checked: {pending}.")
    unnamed = sum(mid not in texts for mid in standing)
    if unnamed:
        said.append(f"{_count(unnamed, 'memory', 'memories')} that the list does not show "
                    "may still tell it.")
    if state != "nothing" and reason is not None:
        said.append(_PARTLY.get(str(reason), "Not all of it was done."))
    said.extend(details)
    if account.get("review_pending"):
        said.append("QuoteMem will retry the message check automatically.")
    if near := _quoted(kept, texts):
        said.append(f"Kept, as close but not meant: {near}. Say so if you did mean it.")
    if search:
        if state == "nothing" and reason == "nothing_matched":
            said[0] = "No match was found among the memories checked."
        said.append(_searched(search))
    if account.get("unplaced"):
        said.append("Your request may still be visible in Original text." if state == "nothing"
                    else "I may have missed part of your request. Ask for it separately.")
    return " ".join(said)


def _searched(search: Mapping[str, Any]) -> str:
    """How far a search got that did not reach every memory. Only one that may still find
    something asks to go on, in the way that goes on. A place is a memory, or a sentence that
    no memory quotes."""
    checked, rest = search["checked"], search["remaining"]
    if search.get("stopped") == "filtered":
        return (f"{_count(rest, 'sentence was', 'sentences were')} outside the review. "
                "Check Original text for other wording.")
    if not search["near"]:
        return (f"Checked the {_count(checked, 'nearest place', 'nearest places')}. "
                f"{_count(rest, 'other was', 'others were')} not checked.")
    return (f"Checked {_count(checked, 'memory', 'memories')} for this topic. "
            f"{_count(rest, 'memory remains', 'memories remain')} to check. "
            "Send the same request again in this chat within 24 hours to continue.")


def _elsewhere(report: Mapping[str, Any]) -> str:
    """What the answer about a deleted conversation says of the others that share its words."""
    count = report.get("said_elsewhere")
    if not count:
        return ""
    others = _count(count, "other conversation", "other conversations")
    return f" Some of its words also stand in {others}, which you did not delete."


def _reports(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """Every report of an answer: an Add's in-chat forgets, or the answer and its receipt."""
    reports = _items(_object(answer.get("agent")).get("forgets"))
    return reports or [row for row in (answer, _object(answer.get("receipt"))) if row]


def _listed(store: AgentStore, user: str, wanted: Sequence[str]) -> dict[str, str | None]:
    """What the listing shows of these memories. A change of the user's view while it is read
    leaves nothing to quote."""
    from quotemem.api.memory_list import MAX_LIST_LIMIT, MemoryListRequestV1

    if not wanted or (mark := store.view_mark(user)) is None:
        return {}
    shown: dict[str, str | None] = {}
    for group in batched(wanted, MAX_LIST_LIMIT):
        request = MemoryListRequestV1(user_id=user, memory_ids=list(group), limit=len(group))
        page = _object(json.loads(store.list_memories(request)))
        for item in _items(page.get("memories")):
            shown[item["memory_id"]] = None if item.get("sensitivity") else item["statement"]
    return shown if store.view_mark(user) == mark else {}


def _asked(report: Mapping[str, Any], request: Mapping[str, Any]) -> set[object]:
    """The memories the request itself named: the targets its outcomes list, or the one a forget
    by id was confirmed for."""
    outcomes = _items(report.get("outcomes")) or _items(_statement(report).get("outcomes"))
    return {request.get("memory_id"), *(row.get("memory_id") for row in outcomes)}


def with_mentions(store: AgentStore, user: str, body: bytes, request: bytes | None = None,
                  ) -> dict[str, Any] | None:
    """Give a confirmation, a keyed replay or an Add's reports their words: each account's
    ``message``, and up to five current statements of other memories that still mention what
    was asked, with the count of the others. What still stands of the memories the request
    named is in the account alone.

    Args:
        request: The body of the confirmation this answers.
    """
    answer = _object(json.loads(body))
    confirmation = _object(json.loads(request)) if request else {}
    local = confirmation.get("local_only") is True
    selections = [(row, _mentioning(row, local_only=local)) for row in _reports(answer)]
    shown = _listed(store, user, list(dict.fromkeys(
        mid for row, ids in selections for mid in (*ids, *_reworded(row)))))
    told = False
    for report, ids in selections:
        account = _object(report.get("account"))
        if account and (message := account_message(account, shown)):
            account["message"] = message + _elsewhere(report)
            told = True
        asked = _asked(report, confirmation)
        others = [mid for mid in ids if mid in shown and mid not in asked]
        named = _statements(others, shown)[:_LIMIT]
        if named:
            report["still_mentions"] = [
                {"memory_id": mid, "statement": text} for mid, text in named]
            told = True
        if more := len(others) - len(named):
            report["still_mentions_more"] = more
            told = True
    return answer if told else None
