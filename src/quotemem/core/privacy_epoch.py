"""Coordinate process-local caches that retain user text.

The epoch is one counter of the process: a cache keyed by text cannot tell whose text it holds,
so every privacy change clears them all. A change says which scopes it touched. Work done for
one scope ends with a change of that scope alone (`moved`).
"""

import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache, wraps
from threading import Lock, RLock
from types import MethodType
from typing import ParamSpec, Protocol, TypeVar, cast
from weakref import WeakMethod, finalize

_P = ParamSpec("_P")
_R = TypeVar("_R")
_R_co = TypeVar("_R_co", covariant=True)

_state_lock = RLock()
"""Guards the epoch and the registered clears. Reentrant: a memo that dies in a reference
cycle is unregistered by the garbage collector (`_discard`), at whatever point of whatever
thread the collection runs, also inside `advance`, `owned` or `_discard` while that thread
holds this lock."""
_advance_lock = Lock()
_epoch = 0
_moved_all = 0
"""The epoch of the last change that named no scope."""
_moved: dict[str, int] = {}
"""The epoch of the last change of each scope since `_moved_all`."""
_clears: dict[int, Callable[[], None]] = {}


class _CacheInfo(Protocol):
    @property
    def hits(self) -> int: ...

    @property
    def misses(self) -> int: ...

    @property
    def maxsize(self) -> int | None: ...

    @property
    def currsize(self) -> int: ...


class _Memoized(Protocol[_P, _R_co]):
    cache_clear: Callable[[], None]
    cache_info: Callable[[], _CacheInfo]

    def __call__(self, *args: _P.args, **kwargs: _P.kwargs) -> _R_co: ...


class Crossed(RuntimeError):
    """A privacy change of a scope crossed a reading of its text. The reading is void: it says
    nothing about the text, not even that nothing is there."""

    def __init__(self) -> None:
        super().__init__("A privacy change of its scope crossed a reading")


def current() -> int:
    """Return the current process privacy epoch."""
    with _state_lock:
        return _epoch


def moved(since: int, scope_id: str) -> bool:
    """Whether a privacy change touched a scope's text after the epoch ``since``. Text without
    a scope (an empty id) may be anyone's: every change touches it."""
    with _state_lock:
        return since < (max(_moved_all, _moved.get(scope_id, 0)) if scope_id else _epoch)


def advance(scopes: Iterable[str] | None = None) -> int:
    """Advance the epoch, clear its registered caches, and return the new epoch.

    Args:
        scopes: The ids of the scopes the change touched; None touches every scope.

    Raises:
        ExceptionGroup: One or more cache clears failed. All clears are attempted.
    """
    global _epoch, _moved_all
    touched = None if scopes is None else tuple(scopes)
    with _advance_lock:
        with _state_lock:
            _epoch += 1
            epoch = _epoch
            if touched is None:
                _moved_all = epoch
                _moved.clear()
            else:
                _moved.update(dict.fromkeys(touched, epoch))
            clears = tuple(_clears.values())
        errors: list[Exception] = []
        for clear in clears:
            try:
                clear()
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("Privacy cache clear failed", errors)
        return epoch


def owned(clear: Callable[[], None]) -> None:
    """Register a process-owned cache's clear operation.

    Args:
        clear: Callback that clears the cache under its own lock.
    """
    callback = clear
    if isinstance(clear, MethodType):
        try:
            method = WeakMethod(clear)
        except TypeError:
            pass  # Instances without weak-reference support keep a strong registration.
        else:
            def clear_if_alive() -> None:
                bound = method()
                if bound is not None:
                    bound()

            # A cache owned by a service instance must not keep that instance alive.
            finalize(clear.__self__, _discard, clear_if_alive).atexit = False
            callback = clear_if_alive
    with _state_lock:
        _clears[id(callback)] = callback


# The interpreter keeps the source of compiled patterns, including quoted values.
owned(re.purge)


def text_pattern(source: str, flags: int = 0) -> re.Pattern[str]:
    """Compile a pattern containing user text without refilling a cleared cache."""
    epoch = _epoch
    pattern = re.compile(source, flags)
    if epoch != _epoch:
        re.purge()
    return pattern


def _discard(clear: Callable[[], None]) -> None:
    with _state_lock:
        _clears.pop(id(clear), None)


def memo(maxsize: int = 128) -> Callable[[Callable[_P, _R]], _Memoized[_P, _R]]:
    """Create an LRU memo that clears on privacy epoch changes.

    Args:
        maxsize: Maximum number of entries in the memo.

    Returns:
        A decorator that preserves the call signature and exposes cache controls.
    """

    def decorate(func: Callable[_P, _R]) -> _Memoized[_P, _R]:
        def compute(_epoch_key: int, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
            return func(*args, **kwargs)

        make_cache = lru_cache(maxsize)
        cache = make_cache(compute)
        lock = Lock()

        def cache_clear() -> None:
            nonlocal cache
            with lock:
                expired = cache
                # In-flight misses can only refill the detached cache.
                cache = make_cache(compute)
            expired.cache_clear()

        def cache_info() -> _CacheInfo:
            with lock:
                return cache.cache_info()

        @wraps(func)
        def call(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            with lock:
                epoch = current()
                active_cache = cache
            return active_cache(epoch, *args, **kwargs)

        wrapper = cast(_Memoized[_P, _R], call)
        wrapper.cache_clear = cache_clear
        wrapper.cache_info = cache_info
        owned(cache_clear)
        finalize(wrapper, _discard, cache_clear).atexit = False
        return wrapper

    return decorate


type _Tables = dict[object, dict[object, object]]


def _no_tables() -> _Tables:
    return {}


@dataclass(slots=True, eq=False)
class _Derived:
    """What one operation derived of the texts it read, by function (`operation`)."""

    epoch: int
    tables: _Tables = field(default_factory=_no_tables)
    ended: bool = False

    def clear(self) -> None:
        # A computation under way can only fill the detached tables.
        self.tables = {}


_OPERATION: ContextVar[_Derived | None] = ContextVar("privacy_epoch_operation", default=None)


@contextmanager
def operation() -> Iterator[None]:
    """Keep what `derived` functions compute of the texts one operation reads until it ends.

    An operation that reads the messages of a scope more than once (a forget; a selection of
    memories, once more for each member) derived the same readings of the same sentences
    on every pass, since a bounded memo holds a fraction of one pass over a large scope.
    Inside an operation each `derived` function computes once per argument list.

    The derivations are the operation's own. `advance` clears them as it clears every
    registered cache, a computation that was under way cannot put its value back, and they
    are dropped when the operation ends: a context copied inside it (a task, a worker) that
    outlives it computes as outside one. A nested operation is part of the outer one.
    """
    if _OPERATION.get() is not None:
        yield
        return
    kept = _Derived(current())
    key = id(kept)
    clear = kept.clear
    with _state_lock:
        _clears[key] = clear
    token = _OPERATION.set(kept)
    try:
        yield
    finally:
        _OPERATION.reset(token)
        kept.ended = True
        with _state_lock:
            if key in _clears:
                del _clears[key]
        kept.clear()


def derived[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Compute a pure function of its arguments once per argument list inside an `operation`.

    Outside an operation the function is called as it is. Every caller in the operation
    receives the same object, so the value is immutable, and the arguments are hashable.

    Args:
        func: A function of text that reads nothing but its arguments.

    Returns:
        The function, computed once per argument list while an operation keeps its values.
    """

    @wraps(func)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        kept = _OPERATION.get()
        if kept is None or kept.ended:
            return func(*args, **kwargs)
        epoch = _epoch
        if kept.epoch != epoch:
            # `advance` cleared the tables; one that began during an advance starts over.
            kept.epoch = epoch
            kept.clear()
        tables = kept.tables
        table = tables.get(call)
        if table is None:
            table = tables.setdefault(call, {})
        key = (args, tuple(sorted(kwargs.items()))) if kwargs else args
        try:
            return cast(R, table[key])
        except KeyError:
            pass
        except TypeError:  # An unhashable argument: there is nothing to keep it under.
            return func(*args, **kwargs)
        value = table[key] = func(*args, **kwargs)
        return value

    return call
