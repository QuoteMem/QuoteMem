"""Score a batch of short texts against one user's current memories.

The general question behind a page that knows some things of its own (the shop's pieces, a
list of topics) and wants to know which memories speak of them. It reads as Search does, and
takes less: the stored vectors, the same calibration, one pinned read behind every accepted
forget and pending review, no chat model, no write, no activity count and no Search per text.

Only the caller's texts go to the embedding provider, never a memory. `TextVectors` keeps
their vectors for the store's embedding space, so a second read asks the provider nothing. The
answer holds ids, dates and numbers, no text of a memory.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import Any, Final, Literal, cast

import numpy as np

from quotemem.api.bench_search import Hiding, ShadowKey, quote_speakers, scope_hiding
from quotemem.api.memory_graph import (
    GRAPH_CACHE_TTL_MS,
    GraphEntityV1,
    GraphTimeV1,
    shown_memories,
)
from quotemem.core import privacy_epoch
from quotemem.core.calibration import calibration
from quotemem.core.delivery import AutomaticRead, memory_eligible
from quotemem.core.errors import QuoteMemError
from quotemem.core.inference import DEFAULT_PROVIDER_TIMEOUT_MS, default_retry_policy
from quotemem.core.query import ScopeV1
from quotemem.core.readability import Readability, WorldIndex
from quotemem.core.recall_corpora import MemoryDocument
from quotemem.core.recall_snapshot import RecallSnapshot
from quotemem.core.time_zone import local_offset
from quotemem.core.vector_score import SCORED_TOGETHER, UnitRows, UnitVector, unit_vector
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.providers.contracts import EmbeddingProvider, EmbeddingRequest
from quotemem.providers.egress_guard import current_request, texts_of
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.forgotten_needles import port as armed_needles
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer

type Array = np.ndarray[Any, np.dtype[np.float64]]
type VectorKey = tuple[str, tuple[object, ...], tuple[object, ...]]
type MatchKey = tuple[
    str, int, int, str, tuple[object, ...] | None, str, tuple[str, ...], VectorKey, int,
]

_ATTEMPTS: Final = 3
"""How often the read is made again because a forget was accepted meanwhile."""
_TURN_SECONDS: Final = 20.0
_BATCH_SIZE: Final = 20
_MAX_VECTOR_KEYS: Final = 8
_MAX_MATCH_KEYS: Final = 4


@dataclass(frozen=True, slots=True)
class MatchedMemory:
    """One current memory without its text.

    Attributes:
        memory_id: The id the memory list and the graph give it.
        subjects: Entity ids in the graph's order: whom it is about, then the others.
        kind: A lasting state or a dated event.
        time: Its date, when it has one.
        own: Whether the user said it rather than somebody the user quotes.
        automatic: Whether a read nobody asked for may show it: not sensitive, not
            restricted, not on demand and not inferred (`memory_eligible`). A caller
            must never show another one, nor say that it exists.
        utc_offset_minutes: The sender's UTC offset under which ``time`` was anchored.
    """

    memory_id: str
    subjects: tuple[str, ...]
    kind: Literal["state", "event"]
    time: GraphTimeV1 | None
    own: bool
    automatic: bool
    utc_offset_minutes: int | None = None


@dataclass(frozen=True, slots=True)
class MemoryMatch:
    """The memories' cosines with the texts, at one moment.

    Attributes:
        now_ms: The read's trusted clock.
        memories: Every current memory with a vector.
        entities: The entity of each subject, as the graph types it.
        cosines: One row per memory, one column per text.
        between: The cosine of every text with every text.
        space: The embedding space of all of them.
        utc_offset_minutes: The calendar UTC offset for evaluating ``now_ms``.
        scope_seq: The user's write sequence it was read at, as the graph gives it.
    """

    now_ms: int
    memories: tuple[MatchedMemory, ...]
    entities: Mapping[str, GraphEntityV1]
    cosines: Array
    between: Array
    space: str
    utc_offset_minutes: int | None = None
    scope_seq: int = 0

    def relevance(self, cosines: Array) -> Array:
        """Cosines in the reference units Search compares its bars with."""
        return calibration(self.space).query.inverse_many(cosines)


def _parse_space(space: str) -> Literal[1024, 2048]:
    try:
        model, canary, dimension_text = space.rsplit("@", 2)
        dimension = int(dimension_text)
    except (AttributeError, TypeError, ValueError):
        raise QuoteMemError("embedding_space_mismatch",
                            "Embedding space is malformed") from None
    if not model or not canary or dimension not in (1024, 2048):
        raise QuoteMemError("embedding_space_mismatch",
                            "Embedding space is unsupported")
    return dimension


def _provider_binding(provider: EmbeddingProvider) -> tuple[object, ...]:
    transport: object = getattr(provider, "_transport", None)
    client: object = getattr(transport, "_client", None)
    routes: object = getattr(client, "routes", None)
    endpoint: object = getattr(routes, "embedding", None)
    if endpoint is not None:
        return (getattr(endpoint, "base_url", None), getattr(endpoint, "model", None),
                getattr(endpoint, "send_dimensions", None),
                id(getattr(endpoint, "command", None)))
    base_url: object = getattr(transport, "_base_url", None)
    return (base_url,) if base_url is not None else ()


def _armed_binding() -> tuple[object, ...]:
    declared = current_request()
    needles = armed_needles()
    if declared is not None:
        plans = needles.armed(declared.scope_id)
        return (declared.scope_id, plans) if plans else ()
    scopes = needles.scope_ids()
    return tuple((sid, needles.armed(sid)) for sid in scopes)


def _vector_key(provider: EmbeddingProvider, space: str) -> VectorKey:
    return (space, _provider_binding(provider), _armed_binding())


@privacy_epoch.memo(maxsize=_MAX_VECTOR_KEYS)
def _between(packed: tuple[bytes, ...]) -> Array:
    """The cosine of every packed vector with every one."""
    vectors = [memoryview(vector).cast("d") for vector in packed]
    table = np.array(UnitRows(vectors).cosines_many(vectors), dtype=np.float64)
    table.flags.writeable = False
    return table


class TextVectors:
    """The unit vectors of a page's own texts, kept while the service runs.

    Isolated by embedding space, provider endpoint and armed scope needles, and cleared
    whenever the process privacy epoch advances. Missing texts are embedded in small
    batches outside the lock so partial progress survives a later batch refusal.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._entries: OrderedDict[VectorKey, dict[str, UnitVector]] = OrderedDict()
        self._filling: set[VectorKey] = set()
        self._generation = 0
        privacy_epoch.owned(self.clear)

    def clear(self) -> None:
        """Drop all kept vectors."""
        with self._condition:
            self._generation += 1
            self._entries.clear()
            self._condition.notify_all()

    def kept(self, provider: EmbeddingProvider, space: str, texts: Sequence[str],
             ) -> list[UnitVector] | None:
        """Each text's vector if all are kept for the current binding, else None."""
        key = _vector_key(provider, space)
        with self._condition:
            found = self._entries.get(key)
            if found is None or not all(text in found for text in texts):
                return None
            self._entries.move_to_end(key)
            return [found[text] for text in texts]

    def of(
        self, provider: EmbeddingProvider, space: str, texts: Sequence[str], *,
        stop: Callable[[], bool] | None = None,
    ) -> list[UnitVector]:
        """Each text's vector in ``space``, asking the provider once for those it lacks.

        Raises:
            QuoteMemError: The provider's refusals; ``embedding_space_mismatch`` for an
                unsupported space; ``provider_unavailable`` for an answer of another model
                or shape; ``delivery_busy`` while another visitor's question takes too long.
        """
        dimension = _parse_space(space)
        key = _vector_key(provider, space)
        unique = list(dict.fromkeys(texts))
        if not unique:
            return []
        deadline = time.monotonic() + _TURN_SECONDS
        with self._condition:
            while key in self._filling:
                if stop is not None and stop():
                    raise QuoteMemError("service_unhealthy", "The store is stopping")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise QuoteMemError("delivery_busy", "The texts are still being embedded")
                self._condition.wait(timeout=min(remaining, 0.25))
            kept = self._entries.get(key)
            if kept is not None and all(text in kept for text in unique):
                self._entries.move_to_end(key)
                return [kept[text] for text in texts]
            found = {} if kept is None else dict(kept)
            missing = [text for text in unique if text not in found]
            generation = self._generation
            self._filling.add(key)
        try:
            for start in range(0, len(missing), _BATCH_SIZE):
                if stop is not None and stop():
                    raise QuoteMemError("service_unhealthy", "The store is stopping")
                batch = missing[start:start + _BATCH_SIZE]
                epoch = privacy_epoch.current()
                request = EmbeddingRequest(
                    dimensions=dimension, texts=batch,
                    timeout_ms=DEFAULT_PROVIDER_TIMEOUT_MS, retry_policy=default_retry_policy())
                result = provider.embed(request)
                if (result.resolved_model != request.requested_model
                        or result.dimensions != dimension or len(result.vectors) != len(batch)):
                    raise QuoteMemError("provider_unavailable", "Unexpected embedding answer")
                rows = dict(zip(batch, map(unit_vector, result.vectors), strict=True))
                found.update(rows)
                with self._condition:
                    if (self._generation == generation and epoch == privacy_epoch.current()
                            and _vector_key(provider, space) == key):
                        bucket = self._entries.setdefault(key, {})
                        bucket.update(rows)
                        self._entries.move_to_end(key)
                        while len(self._entries) > _MAX_VECTOR_KEYS:
                            self._entries.popitem(last=False)
            return [found[text] for text in texts]
        finally:
            with self._condition:
                self._filling.discard(key)
                self._condition.notify_all()


class MatchCache:
    """Each recent user's last `MemoryMatch`, until a commit, a hold or a privacy change."""

    def __init__(self, ttl_ms: int = GRAPH_CACHE_TTL_MS) -> None:
        self._ttl_ms = ttl_ms
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, tuple[MatchKey, int, MemoryMatch | None]] = OrderedDict()
        privacy_epoch.owned(self.clear)

    def get(self, key: MatchKey, *, now: int) -> tuple[bool, MemoryMatch | None]:
        with self._lock:
            kept_key, at_ms, match = self._kept.pop(key[0], (None, 0, None))
            if (kept_key != key or key[-1] != privacy_epoch.current()
                    or not 0 <= now - at_ms < self._ttl_ms):
                return False, None
            self._kept[key[0]] = (key, at_ms, match)
            return True, None if match is None else replace(match, now_ms=now)

    def put(self, key: MatchKey, match: MemoryMatch | None, *, now: int) -> None:
        with self._lock:
            if key[-1] == privacy_epoch.current():
                self._kept.pop(key[0], None)
                self._kept[key[0]] = (key, now, match)
                while len(self._kept) > _MAX_MATCH_KEYS:
                    self._kept.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()


class MemoryMatcher:
    """Read one user's matches through the registered Search pin.

    Args:
        writer: The sole Writer, read only.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        embedding: Embeds the caller's texts, outside the pin.
        vectors: The texts' kept vectors.
        clock: Trusted wall clock in epoch milliseconds.
        cache: Optional bounded match cache.
        stop: Optional shutdown check consulted between embedding batches.
    """

    def __init__(
        self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider,
        embedding: EmbeddingProvider, vectors: TextVectors, *, clock: Callable[[], int],
        cache: MatchCache | None = None, stop: Callable[[], bool] | None = None,
    ) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "A match requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth = writer, publisher, auth
        self._embedding, self._vectors, self._clock = embedding, vectors, clock
        self._cache, self._stop = cache, stop
        self._shadow_key = ShadowKey(self._writer.bind_content)

    def match(self, scope: ScopeV1, texts: Sequence[str]) -> MemoryMatch | None:
        """The current memories' cosines with ``texts``; None for a user without memories,
        for whom no text is embedded.

        Raises:
            QuoteMemError: The refusals of a Search; ``delivery_busy`` when forgets kept
                changing what may be read.
        """
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            return None

        def read(root: RecallSnapshot, now: int, holds: int, hiding: Hiding,
                 ) -> MemoryMatch | str | None:
            """The match, None without a memory, or the space the texts have no vectors in."""
            space = root.embedding_space
            vectors = self._vectors.kept(self._embedding, space, texts)
            if vectors is None:
                return space if any(
                    memory.status == "current" and memory.document.vector is not None
                    for memory in hiding.listing(
                        root, scope, now=now, cache=self._publisher.recall_corpora(root))
                ) else None
            cache = self._cache
            if cache is None or hiding.identity is None:
                if cache is not None:
                    cache.clear()
                return self._read(root, scope, now, vectors, hiding)
            commits = self._writer.get_counter("commit_seq")
            key: MatchKey = (
                scope.scope_id, commits, holds, root.root_identity, hiding.identity, space,
                tuple(texts), _vector_key(self._embedding, space), privacy_epoch.current())
            hit, match = cache.get(key, now=now)
            if not hit:
                match = self._read(root, scope, now, vectors, hiding)
                if (self._writer.get_counter("commit_seq") == commits
                        and hold_generation(self._writer, scope.scope_id) == holds):
                    cache.put(key, match, now=now)
            return match

        with nullcontext() if current_request() is not None else texts_of(scope.scope_id):
            for _ in range(_ATTEMPTS):
                answer = self._at_one_pin(scope, read)
                if not isinstance(answer, str):
                    return answer
                self._vectors.of(self._embedding, answer, texts, stop=self._stop)
        raise QuoteMemError("delivery_busy", "The embedding model kept changing")

    def _at_one_pin[T](self, scope: ScopeV1,
                       step: Callable[[RecallSnapshot, int, int, Hiding], T]) -> T:
        """``step`` on one pinned read, made again while a forget is accepted meanwhile."""
        now = self._clock()
        context = self._publisher.begin_search(
            self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=now)), query_time=now)
        found: list[T] = []

        def operation(root: RecallSnapshot) -> None:
            for _ in range(_ATTEMPTS):
                holds = hold_generation(self._writer, scope.scope_id)
                hiding = scope_hiding(self._writer, root, scope, now=now, digest=self._shadow_key)
                answer = step(root, now, holds, hiding)
                if hold_generation(self._writer, scope.scope_id) == holds:
                    found.append(answer)
                    return
            raise QuoteMemError("delivery_busy", "Forgets kept changing the match")

        with self._publisher.pin_search(context) as guard:
            guard.consume_search(context, operation)
        return found[0]

    def _read(self, root: RecallSnapshot, scope: ScopeV1, now: int, texts: Sequence[UnitVector],
              hiding: Hiding) -> MemoryMatch | None:
        cache = self._publisher.recall_corpora(root)
        listed = hiding.listing(root, scope, now=now, cache=cache)
        if not any(memory.status == "current" and memory.document.vector is not None
                   for memory in listed):
            return None
        speakers = quote_speakers(
            self._writer, root, scope, [memory.document.snapshot for memory in listed], now=now)
        shown, entities = shown_memories(
            root, listed, scope, now=now, speakers=lambda _chunk: speakers)
        if not shown:
            return None
        vectors = [cast(UnitVector, memory.document.vector) for memory in shown]
        cosines = np.concatenate([
            np.array(UnitRows(vectors[start:start + SCORED_TOGETHER]).cosines_many(texts),
                     dtype=np.float64).T
            for start in range(0, len(vectors), SCORED_TOGETHER)])
        cosines.flags.writeable = False
        between = _between(tuple(np.asarray(text, np.float64).tobytes() for text in texts))
        read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
        index = cache.memory(scope.scope_id)
        return MemoryMatch(
            now,
            tuple(MatchedMemory(
                memory.document.memory_id, memory.subjects, memory.kind, memory.time,
                memory.own, _automatic(read, index, memory.document), memory.utc_offset_minutes)
                for memory in shown),
            entities, cosines, between, root.embedding_space,
            _scope_utc_offset(root, read, scope.scope_id, now),
            root.scope_fence(scope.scope_id).scope_seq)


def _scope_utc_offset(root: RecallSnapshot, read: Readability, scope_id: str,
                      now_ms: int) -> int:
    """The UTC offset the user's newest message was sent at, else this computer's."""
    sent = [(row.ingested_at, row.source_observed_at or 0, row.object_id, row.utc_offset_minutes)
            for row in root.scope_sources(scope_id)
            if row.role == "user" and row.utc_offset_minutes is not None and read.p_src(row)]
    return max(sent)[3] if sent else local_offset(now_ms)


def _automatic(read: Readability, index: WorldIndex, document: MemoryDocument) -> bool:
    head = document.snapshot
    return memory_eligible(
        document.world, mode="auto", read=read, index=index, automatic=AutomaticRead(
            document.row.activation_mode, head.security_level, head.trust_tier,
            tuple(head.sensitivity_classes)))
