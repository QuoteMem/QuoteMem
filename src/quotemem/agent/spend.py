"""Daily spend and call caps for the agent profile's provider calls.

A real agent's memory runs unattended for months, so its owner sets what one day may cost
(``core.settings``): the most one UTC day may spend (``daily_budget_usd``), and the most calls
one role may make in it (``daily_chat_calls`` and ``daily_embed_calls``). The guard asks for
them at each step, so a new cap holds from the next call on, and it counts without a cap too,
so a cap set at noon knows the morning.

Spend is the existing per-call accounting: the token usage each reply reports
(``ProviderRoutes`` estimates a missing embedding usage) times the price of the model that was
called (`Prices`), in US dollars per million tokens. A budget needs the prices of the models in
use (`unpriced`). Tokens of a model without a price are kept beside the model's name and are priced
once the price of that model is known, never with another's. The day's totals are kept in
``<data-dir>/spend.json`` (mode 0600), so a restart does not reset them.

When the budget or a call cap is reached the day is *exhausted*:

- chat calls are refused locally, without a network request, as a 429 the core
  treats like any provider pause: an Add in flight waits durably and resumes
  (with only the embedding call cap reached, embeddings are refused instead);
- the gateway answers a new Add 429 ``spend_cap_reached``, so a plugin keeps it queued
  (``status: deferred``) and asks again after `ASK_AGAIN_SECONDS`: a cap can be raised or lifted
  at any time, so nobody may wait for the next UTC midnight on trust. Any other request that
  the cap leaves without a model's answer is answered the same;
- Search keeps working on stored data: its optional model judges are skipped
  (they fail soft) and only the query embedding is sent. The embedding call cap,
  when set, also stops that embedding; Search then compares only the words until the reset;
- a start still opens the store: the few calls with which it checks the models are counted
  and never refused, for a refusal would keep Search from serving until the reset.

The early check of a recent message of a user who forgot something (``ingestion/early_check.py``)
has a share of the day of its own (`CheckSpend`): its calls count toward the caps like any
chat call, it uses at most `CHECK_SHARE` of the chat call cap and of the budget, and it stops
while less than `CHECK_RESERVE` of either is left (`SpendGuard.admit_check`).
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, Protocol, cast

from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file, replace_private
from quotemem.core.settings_table import TABLE

type Role = Literal["chat", "embedding"]

DAY_MS = 86_400_000
SPEND_FILE = "spend.json"
REFUSAL_CODE = "spend_cap_reached"
ASK_AGAIN_SECONDS: Final = 60
"""How soon a deferred Add may be sent again. A change of a cap acts within this time."""
CHECK_SHARE = 0.10
"""The most of a day's chat call cap or budget the early check may use."""
CHECK_RESERVE = 0.25
"""The early check stops while less than this share of the chat call cap or budget is left."""


class Settled(Protocol):
    """The settings a cap or a price is read from: a start, or what is in force."""

    def amount(self, name: str) -> float | None: ...


@dataclass(frozen=True)
class SpendLimits:
    """The caps; None for one that is not set.

    Attributes:
        budget_usd: The daily budget in US dollars.
        chat_calls: The daily chat call cap.
        embed_calls: The daily embedding call cap.
    """

    budget_usd: float | None = None
    chat_calls: int | None = None
    embed_calls: int | None = None

    @property
    def capped(self) -> bool:
        """Whether any cap is set."""
        return any(value is not None for value in (
            self.budget_usd, self.chat_calls, self.embed_calls,
        ))

    @classmethod
    def of(cls, settings: Settled) -> SpendLimits:
        """The caps that are set."""
        chat_calls, embed_calls = (settings.amount(name) for name in ("daily_chat_calls",
                                                                      "daily_embed_calls"))
        return cls(settings.amount("daily_budget_usd"),
                   None if chat_calls is None else int(chat_calls),
                   None if embed_calls is None else int(embed_calls))

    def describe(self) -> dict[str, object]:
        """A JSON-ready view; nothing secret."""
        return {"budget_usd": self.budget_usd, "chat_calls": self.chat_calls,
                "embed_calls": self.embed_calls}


@dataclass(frozen=True)
class Price:
    """What a million tokens cost, in US dollars: sent to a model, and answered by it."""

    sent: float
    answered: float = 0.0


@dataclass(frozen=True)
class Prices:
    """The price of each part's model; None for one that is not known. A judge without a price
    of its own is asked at chat's."""

    chat: Price | None = None
    judge: Price | None = None
    embedding: Price | None = None

    @classmethod
    def of(cls, settings: Settled, *, here: bool = False) -> Prices:
        """The prices that are set. Embeddings made on this computer (``here``) cost nothing."""
        chat, judge = (_price(settings, part) for part in ("chat", "judge"))
        embedding = settings.amount("embed_price_per_mtok")
        return cls(chat, chat if _unset(settings, "judge") else judge,
                   Price(0.0) if here else None if embedding is None else Price(embedding))


def _both(part: str) -> tuple[str, str]:
    return f"{part}_price_input_per_mtok", f"{part}_price_output_per_mtok"


def _unset(settings: Settled, part: str) -> bool:
    return all(settings.amount(name) is None for name in _both(part))


def _price(settings: Settled, part: str) -> Price | None:
    sent, answered = (settings.amount(name) for name in _both(part))
    return None if sent is None or answered is None else Price(sent, answered)


def _needed(settings: Settled, *, judge: bool, here: bool) -> tuple[str, ...]:
    """The prices a budget lacks, by the names of their settings; none without a budget."""
    if settings.amount("daily_budget_usd") is None:
        return ()
    names = (*_both("chat"),
             *(_both("judge") if judge and not _unset(settings, "judge") else ()),
             *(() if here else ("embed_price_per_mtok",)))
    return tuple(name for name in names if settings.amount(name) is None)


def unpriced(settings: Settled, *, judge: bool, here: bool) -> QuoteMemError | None:
    """The refusal of a budget that lacks the price of a model in use, or None. With ``judge``,
    the judge has a model of its own; ``here`` as `Prices.of`."""
    missing = _needed(settings, judge=judge, here=here)
    return None if not missing else QuoteMemError("price_needed", (
        "A daily budget needs the " + " and the ".join(
            f"{TABLE[name].label} ({TABLE[name].variables[0]})" for name in missing)
        + ". Give them, or take the budget away: `quotemem settings clear daily_budget_usd` drops "
        f"one that was chosen, and a start without {TABLE['daily_budget_usd'].variables[0]} has "
        "none"))


@dataclass(frozen=True)
class Asked:
    """Which model one call went to, and its price; None when that is not known."""

    name: str
    price: Price | None = None


@dataclass
class _Day:
    day: int
    incomplete: bool = False
    spent_usd: float = 0.0
    calls: dict[str, int] = field(default_factory=lambda: {"chat": 0, "embedding": 0})
    tokens: dict[str, int] = field(default_factory=lambda: {
        "chat_input": 0, "chat_output": 0, "embedding": 0,
    })
    refused: dict[str, int] = field(default_factory=lambda: {"chat": 0, "embedding": 0})
    deferred_adds: int = 0
    check_calls: int = 0
    check_spent_usd: float = 0.0
    check_refused: int = 0
    unpriced: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    """The tokens sent to each model whose price is not known, and answered by it; then the
    part of both that was the early check's."""
    waiting: set[tuple[str, str, str]] = field(default_factory=set[tuple[str, str, str]])
    """The deferred Adds counted since the service started, each once however often it asks."""


def _token_count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _cost(price: Price, sent: int, answered: int) -> float:
    return (sent * price.sent + answered * price.answered) / 1_000_000


class SpendGuard:
    """One store's daily spend ledger and the caps it enforces; thread-safe.

    Args:
        limits: The caps now, asked at each step.
        path: The ledger file, or None to keep the day in memory only (tests).
        asked: The models in use with their prices, asked at each step (`Asked`).
        starting: Whether the service still checks its models and opens the store: no user's
            request runs then.
        clock_ms: The wall clock in epoch milliseconds.
    """

    def __init__(
        self, limits: Callable[[], SpendLimits], path: Path | None, *,
        asked: Callable[[], Iterable[Asked]] = tuple,
        starting: Callable[[], bool] = lambda: False,
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    ) -> None:
        self._limits = limits
        self._asked = asked
        self._starting = starting
        self._path = path
        self._clock_ms = clock_ms
        self._lock = threading.Lock()
        self._day = self._load()

    def _today(self) -> int:
        return self._clock_ms() // DAY_MS

    def _load(self) -> _Day:
        today = self._today()
        path = self._path
        if path is None:
            return _Day(today)
        try:
            try:
                path.lstat()
            except FileNotFoundError:
                return _Day(today)
            descriptor = open_private_file(path, os.O_RDONLY)
            with os.fdopen(descriptor, "rb") as stream:
                document: object = json.loads(stream.read())
            if not isinstance(document, dict):
                raise ValueError("Expected a daily spending record")
            raw = cast(dict[str, object], document)
            if type(raw.get("day")) is not int:
                raise ValueError("Expected the day of the spending record")
            return self._read_day(raw, today)
        except (OSError, ValueError, OverflowError, RecursionError, QuoteMemError) as error:
            service_log.fault(service_log.Place.SPEND_READ, error)
            return _Day(today, incomplete=True)

    @staticmethod
    def _read_day(raw: dict[str, object], today: int) -> _Day:
        """The recorded counts of this UTC day."""
        if raw.get("day") != today:
            return _Day(today)
        day = _Day(today)
        spent = raw.get("spent_usd")
        if (not isinstance(spent, int | float) or isinstance(spent, bool)
                or not math.isfinite(spent) or spent < 0):
            raise ValueError("Expected a daily spending total")
        day.spent_usd = float(spent)
        calls = raw.get("calls")
        if not isinstance(calls, dict):
            raise ValueError("Expected daily call counts")
        for role in day.calls:
            count = cast(dict[str, object], calls).get(role)
            if type(count) is not int or count < 0:
                raise ValueError("Expected a daily call count")
            day.calls[role] = count
        for name, target in (("tokens", day.tokens), ("refused", day.refused)):
            stored = raw.get(name)
            if isinstance(stored, dict):
                for key in target:
                    target[key] = _token_count(cast(dict[str, object], stored).get(key))
        day.deferred_adds = _token_count(raw.get("deferred_adds"))
        day.check_calls = _token_count(raw.get("check_calls"))
        day.check_refused = _token_count(raw.get("check_refused"))
        check_spent = raw.get("check_spent_usd")
        if isinstance(check_spent, int | float) and math.isfinite(check_spent) and (
                check_spent >= 0):
            day.check_spent_usd = float(check_spent)
        unpriced = raw.get("unpriced")
        if isinstance(unpriced, dict):
            for name, counts in cast(dict[str, object], unpriced).items():
                if isinstance(counts, list) and len(cast(list[object], counts)) == 4:
                    day.unpriced[name] = [_token_count(n) for n in cast(list[object], counts)]
        return day

    def _save(self) -> None:
        path = self._path
        # A probe or a deferred Add must not replace unknown totals with a partial day.
        if path is None or self._day.incomplete:
            return
        day = self._day
        document = {
            "format_version": 1, "day": day.day, "spent_usd": day.spent_usd,
            "calls": day.calls, "tokens": day.tokens, "refused": day.refused,
            "deferred_adds": day.deferred_adds, "check_calls": day.check_calls,
            "check_spent_usd": day.check_spent_usd, "check_refused": day.check_refused,
            "unpriced": day.unpriced,
        }
        try:
            replace_private(path, (json.dumps(document, sort_keys=True) + "\n").encode())
        except (OSError, QuoteMemError) as error:
            # The in-memory ledger still enforces the caps for this lifetime.
            service_log.fault(service_log.Place.SPEND_WRITE, error)

    def close(self) -> None:
        """Leave the file to the next service of the folder: what a call costs that ends later
        is counted for this process only."""
        with self._lock:
            self._path = None

    def _roll(self) -> _Day:
        today = self._today()
        if self._day.day != today:
            self._day = _Day(today)
        day = self._day
        if day.unpriced:
            for asked in self._asked():
                if asked.price is not None and asked.name in day.unpriced:
                    sent, answered, *check = day.unpriced.pop(asked.name)
                    day.spent_usd += _cost(asked.price, sent, answered)
                    day.check_spent_usd += _cost(asked.price, *check)
        return day

    def _exhausted(self, day: _Day) -> bool:
        limits = self._limits()
        if day.incomplete:
            return limits.budget_usd is not None or limits.chat_calls is not None
        return (
            (limits.budget_usd is not None and day.spent_usd >= limits.budget_usd)
            or (limits.chat_calls is not None and day.calls["chat"] >= limits.chat_calls)
        )

    def _embeddings_spent(self, day: _Day) -> bool:
        cap = self._limits().embed_calls
        return cap is not None and (day.incomplete or day.calls["embedding"] >= cap)

    def exhausted(self) -> bool:
        """Whether an Add could not finish today: the budget or either call cap is reached."""
        with self._lock:
            day = self._roll()
            return self._exhausted(day) or self._embeddings_spent(day)

    def retry_after_seconds(self) -> int:
        """Seconds until the next UTC midnight, at least one."""
        now = self._clock_ms()
        return max(1, math.ceil(((now // DAY_MS + 1) * DAY_MS - now) / 1000))

    def admit(self, role: Role) -> bool:
        """Whether one call of ``role`` may be sent now; a refusal is counted.

        Chat stops at the budget or its call cap; embeddings stop only at their
        own call cap, so Search can still embed its query on stored data. A start's
        calls are never refused.
        """
        starting = self._starting()
        with self._lock:
            day = self._roll()
            allowed = starting or not (
                self._exhausted(day) if role == "chat" else self._embeddings_spent(day))
            if not allowed:
                day.refused[role] += 1
                self._save()
            return allowed

    def admit_check(self) -> bool:
        """Whether one early check call may be sent now; a refusal is counted.

        It is refused once the day is exhausted, and, under a chat call cap or a budget,
        once the checks used `CHECK_SHARE` of it or less than `CHECK_RESERVE` of it is left.
        """
        limits = self._limits()
        with self._lock:
            day = self._roll()
            calls, budget = limits.chat_calls, limits.budget_usd
            over_calls = calls is not None and (
                day.check_calls >= CHECK_SHARE * calls
                or calls - day.calls["chat"] < CHECK_RESERVE * calls)
            over_budget = budget is not None and (
                day.check_spent_usd >= CHECK_SHARE * budget
                or budget - day.spent_usd < CHECK_RESERVE * budget)
            refused = (self._exhausted(day) or self._embeddings_spent(day) or over_calls
                       or over_budget)
            if refused:
                day.check_refused += 1
                self._save()
            return not refused

    def charge(self, role: Role, usage: object, asked: Asked, *, check: bool = False) -> None:
        """Count one call sent to ``asked`` and price the usage its reply reported; ``check``
        counts it toward the early check's share as well."""
        values = cast(dict[str, object], usage) if isinstance(usage, dict) else {}
        sent = _token_count(values.get("prompt_tokens"))
        answered = 0
        with self._lock:
            day = self._roll()
            day.calls[role] += 1
            if role == "chat":
                answered = _token_count(values.get("completion_tokens"))
                day.tokens["chat_input"] += sent
                day.tokens["chat_output"] += answered
            else:
                sent = sent or _token_count(values.get("total_tokens"))
                day.tokens["embedding"] += sent
            if check:
                day.check_calls += 1
            if asked.price is not None:
                cost = _cost(asked.price, sent, answered)
                day.spent_usd += cost
                day.check_spent_usd += cost if check else 0.0
            elif sent or answered:
                held = day.unpriced.setdefault(asked.name, [0, 0, 0, 0])
                for place, count in enumerate(
                        (sent, answered, sent * check, answered * check)):
                    held[place] += count
            self._save()

    def deferred(self, request: tuple[str, str, str] | None) -> bool:
        """Count an Add the gateway deferred, once a day. Whether it was counted now.

        Args:
            request: Its user, session and request id; None when it could not be read.
        """
        with self._lock:
            day = self._roll()
            if request is not None:
                if request in day.waiting:
                    return False
                day.waiting.add(request)
            day.deferred_adds += 1
            self._save()
            return True

    def snapshot(self) -> dict[str, object]:
        """Today's ledger and the caps, for ``/agent/status``."""
        with self._lock:
            day = self._roll()
            return {
                "day_utc": time.strftime("%Y-%m-%d", time.gmtime(day.day * DAY_MS / 1000)),
                "limits": self._limits().describe(),
                **({"totals_incomplete": True} if day.incomplete else {}),
                "spent_usd": round(day.spent_usd, 6),
                "unpriced_tokens": sum(sum(counts[:2]) for counts in day.unpriced.values()),
                "calls": dict(day.calls), "tokens": dict(day.tokens),
                "refused_calls": dict(day.refused), "deferred_adds": day.deferred_adds,
                "exhausted": self._exhausted(day) or self._embeddings_spent(day),
                "embeddings_spent": self._embeddings_spent(day),
                "resets_at_ms": (day.day + 1) * DAY_MS,
                "check": {"calls": day.check_calls,
                          "spent_usd": round(day.check_spent_usd, 6),
                          "refused_calls": day.check_refused},
            }


class CheckSpend:
    """The early check's view of a spend guard, its route view's ``spend``: its chat calls
    are admitted by `SpendGuard.admit_check` and counted toward its share.

    Args:
        guard: The service's spend guard.
    """

    def __init__(self, guard: SpendGuard) -> None:
        self.guard = guard

    def admit(self, role: Role) -> bool:
        """Whether one call of ``role`` may be sent now."""
        return self.guard.admit_check() if role == "chat" else self.guard.admit(role)

    def charge(self, role: Role, usage: object, asked: Asked) -> None:
        """Count one sent call toward the day and, for chat, toward the check's share."""
        self.guard.charge(role, usage, asked, check=role == "chat")

    def retry_after_seconds(self) -> int:
        """Seconds until the next UTC midnight, at least one."""
        return self.guard.retry_after_seconds()
