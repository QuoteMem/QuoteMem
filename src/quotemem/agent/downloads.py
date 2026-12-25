"""Fetch pinned public files. Every download of a file with a known digest goes through here.

A `Download` names one immutable file by size and SHA-256 and lists the places that serve
it, best first. `fetch` returns once the file on disk holds exactly those bytes; `fill` does
the same for a file the caller has open. The caller owns the folder, its lock and what a
failure means to its own users.

The partial file holds the first bytes of the file and nothing else, so its size says how
much is kept, and any later call resumes it. A slow server is asked over up to
`_CONNECTIONS` connections at once: some give each connection only a small share of the
line. Pieces that arrive before the bytes in front of them wait in memory. A server that
ignores ranges is read once from its start, past the bytes already kept.

A source that fails, stalls or sends something else is left for the next one, and one that
would take too long is compared with the others. Once none answers, the wait grows from
`_DELAYS`. The attempt ends when every source has failed and no new byte came for
`patience`; while new bytes arrive there is no limit. Bytes sent a second time are not new.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import os
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from io import BufferedReader
from pathlib import Path
from typing import BinaryIO, Final, cast

import httpx

from quotemem.agent.proxy import provider_options
from quotemem.core.platform_files import open_private_file

_CONNECTIONS: Final = 8
_GROW_SECONDS: Final = 30.0
"""The number of connections doubles while the rest would take longer than this."""
_SETTLE_SECONDS: Final = 3.0
"""How long a new number of connections runs before its rate is read."""
_PIECE_SECONDS: Final = 8.0
_PIECE_BYTES: Final = (256 * 1024, 8 * 1024**2)
"""A piece is what one connection delivers in `_PIECE_SECONDS`, or its part of the rest if
that is less, within these bounds."""
_WINDOW_BYTES: Final = 64 * 1024**2
"""How far ahead of the bytes on disk a connection may start a piece."""
_STALL_SECONDS: Final = 30.0
_STALL_BYTES: Final = 64 * 1024
"""A source that delivers less than this in `_STALL_SECONDS` is left. So is one whose
connections all broke before it sent this much that is new."""
_SLOW_SECONDS: Final = 600.0
"""A source that needs longer than this for the rest is compared with the others."""
_COMPARE_SECONDS: Final = 20.0
_RATE_SECONDS: Final = 8.0
_DELAYS: Final = (5.0, 10.0, 20.0, 40.0, 60.0)
_TICK: Final = 0.25
_REDIRECTS: Final = 5
_AGENT: Final = "QuoteMem"
"""The same for everyone. ModelScope's file servers refuse a request that names none."""
PATIENCE: Final = 60.0


@dataclass(frozen=True, slots=True)
class Source:
    """One server of a file: what a person knows it as, and where it may redirect.

    ``hosts`` are the only other hosts a redirect may name. None accepts any, for a publisher
    whose file servers change. A redirect never leaves the scheme of ``url`` and never
    carries credentials or a port of its own.
    """

    name: str
    url: str
    hosts: frozenset[str] | None = frozenset()


GITHUB_HOSTS: Final = frozenset({"release-assets.githubusercontent.com",
                                 "objects.githubusercontent.com"})
"""Where GitHub keeps the files of a release."""


def github(url: str) -> Source:
    """A release file on GitHub."""
    return Source("GitHub", url, GITHUB_HOSTS)


@dataclass(frozen=True, slots=True)
class Download:
    """One immutable file, identified by its bytes and not by where they come from."""

    name: str
    size: int
    sha256: str
    sources: tuple[Source, ...]


class Problem(StrEnum):
    """Why a download ended without the file."""

    NETWORK = "network"
    CHECKSUM = "checksum"
    CANCELLED = "cancelled"


class DownloadError(Exception):
    """A download that ended without the file. No text names a URL.

    Attributes:
        problem: Why.
        sources: The names of the sources that were asked and did not deliver the file.
    """

    def __init__(self, problem: Problem, sources: Iterable[Source] = ()) -> None:
        super().__init__(problem.value)
        self.problem = problem
        self.sources = tuple(source.name for source in sources)


@dataclass(frozen=True, slots=True)
class Progress:
    """Where one download stands.

    ``rate`` is in bytes per second over the last seconds, None until it is known.
    ``retry_in`` is set while no source answers: the seconds until the next try.
    """

    name: str
    source: str
    received: int
    size: int
    rate: float | None = None
    retry_in: float | None = None

    @property
    def seconds_left(self) -> float | None:
        """At the present rate, or None when it is not known."""
        return (self.size - self.received) / self.rate if self.rate else None

    def sentence(self) -> str:
        """One line for a person."""
        if self.received == self.size:
            return f"Downloaded {self.name} from {self.source}. Checking it."
        have = f"{_mb(self.received)} of {_mb(self.size)} MB"
        if self.retry_in is not None:
            return (f"The download of {self.name} from {self.source} stopped. Kept {have}. "
                    f"Trying again in {self.retry_in:.0f} s.")
        text = (f"Downloading {self.name} from {self.source}: {have} "
                f"({100 * self.received // max(1, self.size)}%)")
        left = self.seconds_left
        if self.rate and left is not None:
            text += f", {self.rate / 1000:,.0f} KB/s, about {_duration(left)} left"
        return text + "."


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f}"


def _duration(seconds: float) -> str:
    return f"{max(1, round(seconds))} s" if seconds < 90 else f"{round(seconds / 60)} min"


def partial(path: Path) -> Path:
    """Where the first bytes of ``path`` are kept until all of them are there."""
    return path.with_name(path.name + ".part")


def held(path: Path) -> int:
    """How many bytes of ``path`` are kept from an unfinished download."""
    try:
        return partial(path).stat().st_size
    except FileNotFoundError:
        return 0


def missing(path: Path, item: Download) -> int:
    """How many bytes a download of ``item`` to ``path`` has yet to fetch."""
    kept = held(path)
    return item.size - kept if kept <= item.size else item.size


def matches(path: Path, item: Download) -> bool:
    """Whether the private file ``path`` holds exactly the pinned bytes."""
    try:
        with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
            return _same(stream, item)
    except FileNotFoundError:
        return False


def _same(stream: BinaryIO, item: Download) -> bool:
    if stream.seek(0, os.SEEK_END) != item.size:
        return False
    stream.seek(0)
    return hashlib.file_digest(cast(BufferedReader, stream), "sha256").hexdigest() == item.sha256


def _ignore(_: Progress) -> None:
    return


def _never() -> bool:
    return False


def fetch(item: Download, path: Path, *, report: Callable[[Progress], None] = _ignore,
          cancelled: Callable[[], bool] = _never, patience: float | None = None) -> None:
    """Download ``item`` to the private file ``path``, resuming what an earlier call kept.

    Raises:
        DownloadError: As ``fill``.
        OSError: For a full disk or a folder that cannot be written.
    """
    part = partial(path)
    try:
        with os.fdopen(open_private_file(part, os.O_RDWR | os.O_CREAT), "r+b") as stream:
            fill(item, stream, report=report, cancelled=cancelled, patience=patience)
    except DownloadError as error:
        if error.problem is Problem.CHECKSUM:
            part.unlink(missing_ok=True)
        raise
    os.replace(part, path)


def fill(item: Download, stream: BinaryIO, *, report: Callable[[Progress], None] = _ignore,
         cancelled: Callable[[], bool] = _never, patience: float | None = None) -> None:
    """Fill an open file, whose content is the start of ``item``, and check all of it.

    Wrong bytes are thrown away. A source that sent all of them is not asked again. When
    several sent them, each is asked alone, for nothing says whose bytes were wrong.

    Raises:
        DownloadError: ``network`` when no new byte came for ``patience`` seconds,
            ``checksum`` when no source has the pinned bytes, ``cancelled``.
        OSError: For a full disk.
    """
    plans = [item.sources]
    wrong: list[Source] = []
    while plans:
        kept = stream.seek(0, os.SEEK_END)
        if kept > item.size:
            stream.truncate(0)
            kept = stream.seek(0)
        used: list[Source] = []
        if kept < item.size:
            job = _Job(item, plans[0], stream, kept, report, cancelled,
                       PATIENCE if patience is None else patience)
            try:
                asyncio.run(job.run())
            except DownloadError as error:
                if error.problem is not Problem.NETWORK or len(plans) == 1:
                    raise
                del plans[0]
                continue
            used = job.used
        if _same(stream, item):
            return
        stream.seek(0)
        stream.truncate()
        if kept:
            continue  # The bytes kept from before may be the wrong ones.
        others = tuple(source for source in plans[0] if source not in used)
        alone = [(source,) for source in reversed(used)] if len(used) > 1 else []
        if not alone:
            wrong += used
        plans[:1] = [*alone, *([others] if others else [])]
    raise DownloadError(Problem.CHECKSUM, wrong)


@dataclass(slots=True, eq=False)
class _Piece:
    """The bytes from ``at`` to ``end``, and those before ``at`` that wait for the disk."""

    at: int
    end: int
    waiting: bytearray = field(default_factory=bytearray)
    line: object | None = None
    """The connection that fills it."""
    taken: tuple[float, int] = (0.0, 0)
    """When that connection took it, and where it began."""
    rival: object | None = None
    """A connection that takes the piece over if its first bytes find it still slow."""

    def take(self, line: object) -> None:
        self.line, self.taken, self.rival = line, (time.monotonic(), self.at), None

    def seconds_left(self) -> float:
        began, first = self.taken
        return (self.end - self.at) * (time.monotonic() - began) / max(1, self.at - first)


class _Wrong(Exception):
    """The server answered, but not with this file."""


class _Lookups(ThreadPoolExecutor):
    """Runs each host name lookup in its own thread, for which nothing waits: a lookup cannot
    be interrupted, and a cancelled download must not last as long as one."""

    def submit[**P, T](self, fn: Callable[P, T], /, *args: P.args,
                       **kwargs: P.kwargs) -> Future[T]:
        future = Future[T]()

        def run() -> None:
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(fn(*args, **kwargs))
                except BaseException as error:
                    future.set_exception(error)

        threading.Thread(target=run, daemon=True).start()
        return future


class _Job:
    """One attempt, on one event loop. Nothing of it runs once ``run`` has returned.

    ``pieces`` follow each other without a gap from ``done``, the bytes on disk, up to
    ``next``. ``have`` counts the bytes on disk and those that wait for them, ``most`` the most
    there ever were. Only a byte beyond ``most`` is new.
    """

    def __init__(self, item: Download, sources: tuple[Source, ...], stream: BinaryIO, kept: int,
                 report: Callable[[Progress], None], cancelled: Callable[[], bool],
                 patience: float) -> None:
        self.item = item
        self.sources = sources
        self.stream = stream
        self.done = self.next = self.have = self.most = kept
        self.report = report
        self.cancelled = cancelled
        self.patience = patience
        self.pieces: list[_Piece] = []
        self.used: list[Source] = []
        """Whose bytes are in the file, in the order of their first ones."""
        self.failed: set[Source] = set()
        self.rates: dict[Source, float] = {}
        self.ranges = False
        """Whether the present source has sent a range."""
        self.again = 0
        """How many of the kept bytes the present source has yet to send a second time."""
        self.targets: dict[Source, httpx.URL] = {}
        self.heard = 0
        self.moved = time.monotonic()
        self.samples: collections.deque[tuple[float, int]] = collections.deque()
        self.lines = 1

    async def run(self) -> None:
        """Until the file has its full size."""
        attempt = 0
        asyncio.get_running_loop().set_default_executor(_Lookups())
        async with _client() as client:
            while self.done < self.item.size:
                source = self._pick()
                if source is None:
                    left = self.patience - (time.monotonic() - self.moved)
                    if left <= 0:
                        raise DownloadError(Problem.NETWORK, self.sources)
                    await self._wait(min(left, _DELAYS[min(attempt, len(_DELAYS) - 1)]))
                    attempt += 1
                    self.failed.clear()
                    continue
                before = self.moved
                await self._read(client, source)
                if self.moved > before:
                    attempt = 0

    def _pick(self) -> Source | None:
        """The first source nothing is known of, else the fastest one, else None."""
        left = [source for source in self.sources if source not in self.failed]
        for source in left:
            if source not in self.rates:
                return source
        return max(left, key=lambda source: self.rates[source], default=None)

    def _tell(self, source: Source | None, retry_in: float | None = None) -> None:
        name = source.name if source else " and ".join(entry.name for entry in self.sources)
        known = retry_in is None and not self.again
        self.report(Progress(self.item.name, name, self.have, self.item.size,
                             self._rate() if known else None, retry_in))

    def _check(self) -> None:
        if self.cancelled():
            raise DownloadError(Problem.CANCELLED)

    async def _wait(self, delay: float) -> None:
        end = time.monotonic() + delay
        while (left := end - time.monotonic()) > 0:
            self._check()
            self._tell(None, left)
            await asyncio.sleep(min(_TICK, left))
        self._check()

    # One source ----------------------------------------------------------------------------
    async def _read(self, client: httpx.AsyncClient, source: Source) -> None:
        """Read from ``source`` until the file is complete or the source is to be left."""
        self.ranges = False
        self.samples.clear()
        began = grown = time.monotonic()
        wanted, mark = 1, self.most
        lines: set[asyncio.Task[None]] = set()
        try:
            while self.done < self.item.size:
                while len(lines) < wanted and (claim := self._claim()) is not None:
                    lines.add(asyncio.create_task(self._receive(client, source, *claim)))
                self.lines = max(1, len(lines))
                await asyncio.wait(lines, timeout=_TICK, return_when=asyncio.FIRST_COMPLETED)
                self._check()
                now = time.monotonic()
                self.samples.append((now, self.heard))
                while self.samples[0][0] < now - _STALL_SECONDS:
                    self.samples.popleft()
                self._tell(source)
                ended = {line for line in lines if line.done()}
                lines -= ended
                if any([self._failure(line) for line in ended]):
                    wanted = max(1, len(lines))
                    if not lines:
                        if self.most - mark < _STALL_BYTES:
                            self.failed.add(source)
                            return
                        mark = self.most
                if (now - began >= _STALL_SECONDS
                        and self.heard - self.samples[0][1] < _STALL_BYTES):
                    self.failed.add(source)
                    return
                if now - grown < _SETTLE_SECONDS or not (rate := self._rate()):
                    continue
                left = (self.item.size - self.done + self.again) / rate
                if self.ranges and wanted < _CONNECTIONS and left > _GROW_SECONDS:
                    wanted, grown = min(_CONNECTIONS, 2 * wanted), now
                elif left > _SLOW_SECONDS and now - began >= _COMPARE_SECONDS and (
                        self._better(source, rate)):
                    self.rates[source] = rate
                    return
        finally:
            for line in lines:
                line.cancel()
            await asyncio.gather(*lines, return_exceptions=True)
            for piece in self.pieces:
                piece.line = None

    @staticmethod
    def _failure(line: asyncio.Task[None]) -> bool:
        """Whether an ended connection failed. Anything but a network failure goes on up."""
        error = line.exception()
        if error is None:
            return False
        if isinstance(error, httpx.HTTPError | httpx.InvalidURL | _Wrong):
            return True
        raise error

    def _better(self, source: Source, rate: float) -> bool:
        """Whether another source may be faster: one not yet read, or one read at twice this."""
        return any(2 * rate < self.rates.get(other, float("inf")) for other in self.sources
                   if other != source and other not in self.failed)

    def _rate(self) -> float | None:
        """Bytes per second over the last `_RATE_SECONDS`, or None in the first second."""
        if not self.samples:
            return None
        now, total = self.samples[-1]
        first, before = next(entry for entry in self.samples if entry[0] >= now - _RATE_SECONDS)
        return (total - before) / (now - first) if now - first >= 1 else None

    # Pieces --------------------------------------------------------------------------------
    def _claim(self) -> tuple[_Piece, object] | None:
        """What a new connection reads: a piece nobody reads, the next one, or a slow one's."""
        line = object()
        open_ones = [piece for piece in self.pieces if piece.at < piece.end]
        for piece in open_ones:
            if piece.line is None:
                piece.take(line)
                return piece, line
        if self.next < self.item.size and self.next - self.done < _WINDOW_BYTES:
            low, high = _PIECE_BYTES
            fair = (self.item.size - self.next) / _CONNECTIONS
            length = min(high, max(low, int(min(fair, self._share() * _PIECE_SECONDS))))
            piece = _Piece(self.next, min(self.item.size, self.next + length))
            self.pieces.append(piece)
            self.next = piece.end
            piece.take(line)
            return piece, line
        for piece in open_ones:
            if piece.rival is None and self._slow(piece):
                piece.rival = line
                return piece, line
        return None

    def _share(self) -> float:
        """What one connection delivers on average, in bytes per second."""
        return (self._rate() or 0.0) / self.lines

    def _slow(self, piece: _Piece) -> bool:
        """Whether a new connection would most likely finish ``piece`` much sooner."""
        share = self._share()
        return bool(share) and time.monotonic() - piece.taken[0] > _SETTLE_SECONDS and (
            piece.seconds_left() > 2 * (piece.end - piece.at) / share + _SETTLE_SECONDS)

    async def _receive(self, client: httpx.AsyncClient, source: Source, piece: _Piece,
                       line: object) -> None:
        """Read one piece, or the whole file from a server that ignores ranges."""
        size, kept, before = self.item.size, self.done, (self.most, self.moved, [*self.used])
        at, last = piece.at, piece.end - 1
        length, whole = None, False
        try:
            async with self._open(client, source, f"bytes={at}-{last}") as response:
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise _Wrong
                if response.status_code == 200:
                    length = response.headers.get("content-length")
                    if self.ranges or length not in (None, str(size)):
                        raise _Wrong
                    whole, at, piece.end = True, 0, size
                    self.pieces, self.next, self.have = [piece], size, kept
                elif response.headers.get("content-range") == f"bytes {at}-{last}/{size}":
                    self.ranges = True
                else:
                    raise _Wrong
                async for chunk in response.aiter_raw():
                    if piece.rival is line and self._slow(piece):
                        piece.take(line)
                    if piece.line is not line:
                        return
                    self.heard += len(chunk)
                    at += len(chunk)
                    if at > piece.end:
                        raise _Wrong
                    if whole:
                        self.again = max(0, piece.at - at)
                    if at > piece.at:
                        self._take(piece, source, chunk[piece.at - at:])
            if piece.at < piece.end:
                if whole and length is None:  # It ended its reply, so its file is shorter.
                    raise _Wrong
                raise httpx.ReadError("The download stopped early")
        except _Wrong:
            if whole:  # Nothing of another file counts.
                self.stream.seek(kept)
                self.stream.truncate()
                self.done = self.have = kept
                self.most, self.moved, self.used = before
            raise
        finally:
            if whole:  # The rest is cut into pieces again.
                self.pieces, self.next, self.again = [], self.done, 0
            if piece.line is line:
                piece.line = None
            if piece.rival is line:
                piece.rival = None

    def _take(self, piece: _Piece, source: Source, data: bytes) -> None:
        """Add the next bytes of a piece."""
        if source not in self.used:
            self.used.append(source)
        piece.waiting += data
        piece.at += len(data)
        self.have += len(data)
        if self.have > self.most:
            self.most, self.moved = self.have, time.monotonic()
        self._write()

    def _write(self) -> None:
        """Put on disk whatever follows the bytes there."""
        while self.pieces:
            piece = self.pieces[0]
            if piece.waiting:
                self.stream.write(piece.waiting)
                self.stream.flush()
                self.done += len(piece.waiting)
                piece.waiting = bytearray()
            if piece.at < piece.end:
                return
            del self.pieces[0]

    @asynccontextmanager
    async def _open(self, client: httpx.AsyncClient, source: Source,
                    span: str) -> AsyncIterator[httpx.Response]:
        """Ask for a range with a bare request, a new one for every redirect.

        No cookie and no referrer goes out, and nothing about this computer. Where the last
        redirect led is asked first; when that place no longer answers, the source is asked
        again.
        """
        start = httpx.URL(source.url)
        url = self.targets.pop(source, start)
        remembered = url != start
        for _ in range(_REDIRECTS + 1):
            request = httpx.Request("GET", url, headers={
                "Accept-Encoding": "identity", "User-Agent": _AGENT, "Range": span})
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                if response.has_redirect_location:
                    url = url.join(response.headers["location"])
                    if url.scheme != start.scheme or url.userinfo or url.host != start.host and (
                            url.port is not None
                            or source.hosts is not None and url.host not in source.hosts):
                        raise _Wrong
                elif response.status_code in (200, 206):
                    self.targets[source] = url
                    yield response
                    return
                elif remembered:
                    url, remembered = start, False
                else:
                    raise _Wrong
            finally:
                await response.aclose()
        raise _Wrong


def _client() -> httpx.AsyncClient:
    timeout = httpx.Timeout(_STALL_SECONDS, connect=15.0, pool=None)
    return httpx.AsyncClient(**provider_options({"timeout": timeout}, asynchronous=True))
