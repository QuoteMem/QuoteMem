"""Bind a prepared warning to the actual pictures, including replaced portraits, and to the
place models built from them (``agent.place_models``): a model built from a memory photo
the forget removes is removed with it, and the warning names it (``model_fates``)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast
from weakref import WeakValueDictionary

from quotemem.agent.attachments import Fate
from quotemem.agent.media_vault import PhotoError
from quotemem.api.moment_reads import MomentPlan
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.photos import SubjectPhotos


def _key(confirmation: object) -> str:
    """Bind every field of the unmodified confirmation, independent of key order."""
    return hashlib.sha256(json.dumps(confirmation, sort_keys=True).encode()).hexdigest()


def _answered(store: AgentStore, user: str, fields: Mapping[str, Any]) -> bool:
    """Whether the store holds the outcome of this confirmation: sent again it takes nothing,
    and the user may have added photos since."""
    if isinstance(plan := fields.get("plan_binding"), str):
        return store.statement_outcome(user, plan) is not None
    # A malformed body names nothing here; its route refuses it.
    named = fields.get("memory_ids", [fields])
    entries = cast(list[object], named) if isinstance(named, list) else []
    targets = [memory for entry in entries if isinstance(entry, dict)
               and isinstance(memory := cast(dict[str, object], entry).get("memory_id"), str)]
    return not any(store.memory_heads(user, targets).values())


class ModelSources(Protocol):
    """What a forget needs of the place models (``agent.place_models``)."""

    def models_from(self, user: str, items: set[str]) -> list[tuple[str, str, str]]:
        """The ``(model_id, place, name)`` of each model built from a memory photo in
        ``items``."""
        ...

    def settle_user(self, user: str, live: set[str]) -> int:
        """Remove each model built from a memory photo not in ``live`` (the vault's items),
        with its files; the number removed."""
        ...


def _removed(fates: Mapping[str, Fate]) -> set[str]:
    return {item for item, fate in fates.items() if fate == Fate.DELETED}


@dataclass(frozen=True, slots=True)
class _Warning:
    plan: MomentPlan
    covered: dict[str, Fate]
    expiry: asyncio.TimerHandle
    models: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class PhotoCheck:
    """The vault identities present at confirmation, or an earlier receipt."""

    key: str
    before: set[str]
    replay: int | None


class PhotoForgets:
    """Serialize a user's console mutations with validation, forget and settlement."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._warnings: OrderedDict[tuple[bool, str], _Warning] = OrderedDict()
        self.models: ModelSources | None = None
        """The place models, when the service has them (``agent.serve``)."""

    async def fenced[T](self, user: str, operation: Callable[[], Awaitable[T]], *,
                        photo_write: bool = False) -> T:
        """A disconnected client must not release the fence while its worker runs."""
        lock = self._locks.setdefault(user, asyncio.Lock())
        # A forget may wait for a sweep. Bound only the wait to start a photo
        # write, never a confirmation or an operation that could have committed.
        try:
            async with asyncio.timeout(1 if photo_write else None):
                await lock.acquire()
        except TimeoutError:
            raise PhotoError("photos_settling", "Try the photos again") from None
        try:
            task = asyncio.ensure_future(operation())
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
        finally:
            lock.release()

    async def prepare(self, photos: SubjectPhotos, store: AgentStore, user: str,
                      prepared: Mapping[str, object], *, console: bool) -> dict[str, object]:
        """Remember the projected outcomes without putting private ids on the wire: the
        ``photo_fates``, and the ``model_fates`` of the place models built from a photo the
        forget removes (absent when there are none)."""
        plan = MomentPlan.model_validate(prepared)
        plan.cuts = await asyncio.to_thread(
            store.planned_cuts, user, cast("Mapping[str, object]", prepared["confirmation"]))
        covered: dict[str, Fate] = {}
        rows = await asyncio.to_thread(
            photos.preview, user, store, lambda: store.live_moments(user, plan=plan), covered,
            blocked=lambda: store.withholding(user))
        # A plugin preparing the same request cannot replace the user's warning.
        key = console, _key(prepared["confirmation"])
        self._drop(key)
        if len(self._warnings) >= 256:
            self._warnings.popitem(last=False)[1].expiry.cancel()
        expires = prepared.get("expires_at")
        delay = max(0, (expires - now_ms()) / 1000) if isinstance(expires, int) else 300
        timer = asyncio.get_running_loop().call_later(delay, self._drop, key)
        models = await asyncio.to_thread(self._models, user, _removed(covered))
        self._warnings[key] = _Warning(plan, covered, timer, frozenset(m[0] for m in models))
        fates: list[dict[str, object]] = [{"model_id": model, "place": place, "name": name,
                                           "fate": "removed"} for model, place, name in models]
        return {"photo_fates": rows, **({"model_fates": fates} if fates else {})}

    def _models(self, user: str, items: set[str]) -> list[tuple[str, str, str]]:
        models = self.models
        return [] if models is None or not items else models.models_from(user, items)

    async def settle_models(self, photos: SubjectPhotos, user: str) -> int:
        """Remove the place models whose memory photos the vault no longer holds."""
        models = self.models
        if models is None:
            return 0
        live = await asyncio.to_thread(photos.item_ids, user)
        return await asyncio.to_thread(models.settle_user, user, live)

    def _drop(self, key: tuple[bool, str]) -> None:
        warning = self._warnings.pop(key, None)
        if warning is not None:
            warning.expiry.cancel()

    async def check(self, photos: SubjectPhotos, store: AgentStore, user: str, body: bytes,
                    *, console: bool) -> PhotoCheck:
        """Recompute under the mutation fence. A smaller warning remains valid."""
        fields = json.loads(body)
        key = _key(fields)
        await asyncio.to_thread(photos.recover, user, store)
        replay = await asyncio.to_thread(photos.removal_count, user, key)
        if replay is not None:
            return PhotoCheck(key, set(), replay)
        warning = self._warnings.get((console, key))
        if warning is not None:
            current: dict[str, Fate] = {}
            await asyncio.to_thread(photos.preview, user, store, lambda: store.live_moments(
                user, plan=warning.plan), current, recheck=True,
                blocked=lambda: store.withholding(user))
            if any(item not in warning.covered or (
                    fate == Fate.DELETED and warning.covered[item] != Fate.DELETED)
                   for item, fate in current.items()):
                raise QuoteMemError("operation_conflict", "Prepare the forget again")
            # A model built from a removed photo since the warning was not announced.
            models = await asyncio.to_thread(self._models, user, _removed(current))
            if any(model not in warning.models for model, _, _ in models):
                raise QuoteMemError("operation_conflict", "Prepare the forget again")
        before = await asyncio.to_thread(photos.item_ids, user)
        if warning is None and before:
            if await asyncio.to_thread(_answered, store, user, fields):
                return PhotoCheck(key, set(), 0)
            # Eviction or restart must not turn an unseen MCP deletion into consent.
            raise QuoteMemError("operation_conflict", "Prepare the forget again")
        if before:
            await asyncio.to_thread(photos.begin_forget, user, store, key, len(before),
                                    plan=fields.get("plan_binding"), target=fields.get("memory_id"))
        return PhotoCheck(key, before, None)

    async def finish(self, photos: SubjectPhotos, store: AgentStore, user: str,
                     check: PhotoCheck, *, verified: bool) -> int:
        """Count actual deletions only, never holds, predicted losses or unrelated users."""
        self._drop((True, check.key))
        self._drop((False, check.key))
        if check.replay is not None:
            return check.replay
        if not check.before:
            # A person can have a figure without a portrait. It needs no warning
            # or photo receipt, but the same immediate settlement after confirmation.
            await asyncio.to_thread(photos.settle, user, store)
            await self.settle_models(photos, user)
            return 0
        removed = await asyncio.to_thread(photos.publish_forget, user, store, verified)
        # The photos are gone first; a model outliving them until here is never served
        # (its reads check its photos) and is removed at the next start before serving.
        await self.settle_models(photos, user)
        return removed
