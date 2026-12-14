"""Coordinate process-local caches that retain user text."""

from collections.abc import Callable
from functools import lru_cache, wraps
from threading import Lock
from types import MethodType
from typing import ParamSpec, Protocol, TypeVar, cast
from weakref import WeakMethod, finalize

_P = ParamSpec("_P")
_R = TypeVar("_R")
_R_co = TypeVar("_R_co", covariant=True)

_state_lock = Lock()
_advance_lock = Lock()
_epoch = 0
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


def current() -> int:
    """Return the current process privacy epoch."""
    with _state_lock:
        return _epoch


def advance() -> int:
    """Advance the epoch, clear its registered caches, and return the new epoch.

    Raises:
        ExceptionGroup: One or more cache clears failed. All clears are attempted.
    """
    global _epoch
    with _advance_lock:
        with _state_lock:
            _epoch += 1
            epoch = _epoch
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
