"""Local embeddings through a persistent model or a user-supplied command.

Both transports receive already scrubbed JSON and a minimal environment.
The manual command starts for each request. The managed server stays warm.
A vector may have any length here: routing fits it to the store, for every provider.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Final, Self

import httpx
from pydantic import BaseModel, Field, FiniteFloat, TypeAdapter, ValidationError

from quotemem.agent.model_cache import (
    LOCAL_MODEL,
    MODEL_ENV,
    OTHER_SERVER,
    LocalFiles,
    context_size,
    local_files,
)
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError, in_words
from quotemem.core.service_log import Place
from quotemem.core.settings_table import start_value
from quotemem.core.terminal import say

COMMAND_ENV = "QUOTEMEM_EMBED_COMMAND"
_HAIDASS = "haidass-embed"
_HAIDASS_SUBCOMMAND = "embed"
_ARGV = TypeAdapter(list[Annotated[str, Field(min_length=1)]])
_TRY_SECONDS: Final = 60.0
_START_SECONDS: Final = 120.0
_LOAD_BYTES_PER_SECOND: Final = 50e6
"""A slow disk's rate. A larger model gets longer to load."""
_ADDED_TOKENS: Final = 8
"""More than any tokenizer adds around a text."""


class _Row(BaseModel):
    index: int
    embedding: list[FiniteFloat]


class _Usage(BaseModel):
    prompt_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class _Reply(BaseModel):
    model: str
    data: list[_Row]
    usage: _Usage | None = None


def _environment() -> dict[str, str]:
    """Only runtime paths, locale and temporary directories go to the executable."""
    return {name: os.environ[name] for name in (
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
        "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
    ) if name in os.environ}


@dataclass(frozen=True)
class EmbeddingCommand:
    """The executable and its arguments, without a shell or an inherited provider key."""

    argv: tuple[str, ...] = field(repr=False)
    timeout: float
    workers: int = 1

    @classmethod
    def from_environment(cls, environment: Mapping[str, str], model: str,
                         timeout: float) -> Self | None:
        """Validate a launch command without opening any executable or model."""
        if not environment.get(COMMAND_ENV, "").strip():
            return None
        try:
            args = _ARGV.validate_json(environment[COMMAND_ENV], strict=True)
        except ValidationError:
            args = []
        if (not args or not Path(args[0]).is_absolute()
                or any("\0" in arg for arg in args)):
            raise QuoteMemError("schema_invalid",
                                f"{COMMAND_ENV} needs an absolute path first in its JSON array")
        # haidass-embed echoes the supplied model id even when its precision changes.
        if Path(args[0]).stem.lower() == _HAIDASS:
            precision = [args[i + 1] if arg == "--precision" and i + 1 < len(args)
                         else arg.partition("=")[2] for i, arg in enumerate(args)
                         if arg.partition("=")[0] == "--precision"]
            if (args[1:2] != [_HAIDASS_SUBCOMMAND] or precision not in (["int8"], ["bf16"])
                    or model != f"qwen3-embedding-4b-{precision[0]}"):
                raise QuoteMemError("schema_invalid", "Use haidass-embed embed and match "
                                    "QUOTEMEM_EMBED_MODEL to --precision int8 or bf16")
        return cls(tuple(args), timeout, int(start_value("embed_workers", environment)))

    def _parts(self, request: httpx.Request) -> list[httpx.Request]:
        """Partition only scrubbed inputs and retain their order across processes."""
        if self.workers == 1:
            return [request]
        payload = json.loads(request.content)
        texts = payload["input"]
        width = max(1, (len(texts) + self.workers - 1) // self.workers)
        return [
            httpx.Request(request.method, request.url,
                          json={**payload, "input": texts[start:start + width]})
            for start in range(0, len(texts), width)
        ] or [request]

    def _wait(self, remaining: float | None) -> float:
        if remaining is not None and remaining <= 0:
            raise httpx.ReadTimeout("Embedding deadline expired")
        return self.timeout if remaining is None else min(remaining, self.timeout)

    def send(self, request: httpx.Request, remaining: float | None) -> httpx.Response:
        """Write one batch and wait through exit. On timeout run kills and reaps the child."""
        deadline = time.monotonic() + self._wait(remaining)
        parts = self._parts(request)
        if len(parts) == 1:
            return self._run(request, deadline)
        with ThreadPoolExecutor(max_workers=len(parts)) as pool:
            futures = [pool.submit(self._run, part, deadline) for part in parts]
            return _combine(request, [future.result() for future in futures])

    def _run(self, request: httpx.Request, deadline: float) -> httpx.Response:
        try:
            result = subprocess.run(
                self.argv, input=request.content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=self._wait(deadline - time.monotonic()), env=_environment(),
            )
        except subprocess.TimeoutExpired:
            raise httpx.ReadTimeout("Embedding command timed out") from None
        except OSError:
            raise httpx.ConnectError("Cannot start embedding command") from None
        return _response(request, result.returncode, result.stdout)

    async def send_async(self, request: httpx.Request,
                         remaining: float | None) -> httpx.Response:
        """Run a budgeted batch and reap the child even when the caller cancels."""
        try:
            async with asyncio.timeout(self._wait(remaining)):
                parts = self._parts(request)
                if len(parts) == 1:
                    return await self._run_async(request)
                tasks = [asyncio.create_task(self._run_async(part)) for part in parts]
                try:
                    return _combine(request, await asyncio.gather(*tasks))
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except TimeoutError:
            raise httpx.ReadTimeout("Embedding command timed out") from None

    async def _run_async(self, request: httpx.Request) -> httpx.Response:
        try:
            process = await asyncio.create_subprocess_exec(
                *self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=_environment(),
            )
            try:
                output, _ = await process.communicate(request.content)
            finally:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
        except OSError:
            raise httpx.ConnectError("Cannot start embedding command") from None
        return _response(request, process.returncode, output)


def _combine(request: httpx.Request, parts: list[httpx.Response]) -> httpx.Response:
    """Offset validated per-process indexes. Estimate usage downstream if any part omitted it."""
    replies = [part.json() for part in parts]
    rows: list[dict[str, object]] = []
    for reply in replies:
        offset = len(rows)
        for row in reply["data"]:
            rows.append({**row, "index": offset + row["index"]})
    payload = {"model": replies[0]["model"], "data": rows}
    usage = [reply.get("usage") for reply in replies]
    if all(usage):
        payload["usage"] = {key: sum(part[key] for part in usage)
                            for key in ("prompt_tokens", "total_tokens")}
    return httpx.Response(200, json=payload, request=request)


def _response(request: httpx.Request, status: int | None, output: bytes) -> httpx.Response:
    """Validate the whole batch before routing can supply missing fields or pad vectors."""
    if status != 0:
        raise httpx.ReadError("Local embedding failed")
    sent = json.loads(request.content)
    try:
        reply = _Reply.model_validate_json(output, strict=True)
    except ValidationError:
        raise httpx.RemoteProtocolError("Invalid embedding reply") from None
    size = len(sent["input"])
    if (reply.model != sent["model"] or len(reply.data) != size
            or {item.index for item in reply.data} != set(range(size))
            or len({len(row.embedding) for row in reply.data}) > 1
            or not all(any(row.embedding) for row in reply.data)):
        raise httpx.RemoteProtocolError("Invalid embedding model, indexes or vectors")
    return httpx.Response(200, json=reply.model_dump(exclude_none=True), request=request)


def _stop(worker: subprocess.Popen[bytes]) -> None:
    """Give the supervisor EOF, even when the embedding route is replaced."""
    if worker.stdin:
        worker.stdin.close()
    worker.wait()
    if worker.stdout:
        worker.stdout.close()


class LocalModel:
    """One supervised server shared by the sync and async routes for this store."""

    def __init__(self, timeout: float, files: LocalFiles) -> None:
        self.timeout = timeout
        self.files = files
        self._lock = threading.Lock()
        self._worker: subprocess.Popen[bytes] | None = None
        self._cleanup: Callable[[], object] | None = None
        self._port = 0
        self._token = ""
        self._context = 0

    def known(self, texts: list[str]) -> list[list[float]] | None:
        """The release's own vectors, when it has every text for this very model."""
        if self.files.model != LOCAL_MODEL or self.files.server is not None:
            return None
        if self.files.weights is not None:
            try:
                checked = LocalFiles.from_environment({MODEL_ENV: str(self.files.weights)})
            except QuoteMemError:
                return None
            if checked.model != LOCAL_MODEL:
                return None
        from quotemem.agent.console.shop_catalogue import ready_vectors

        return ready_vectors(texts)

    def close(self) -> None:
        """Stop and reap the process before returning."""
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        if self._cleanup:
            self._cleanup()
        self._worker = None

    def prepare(self) -> tuple[int, str]:
        """Start once, after binding validation, before any provider deadline."""
        with self._lock:
            if self._worker is None or self._worker.poll() is not None:
                self._stop()
                try:
                    self._start()
                except BaseException as error:
                    self._stop()
                    if isinstance(error, QuoteMemError | OSError):
                        code = error.exit_code if isinstance(error, _StartFailure) else None
                        service_log.fault(Place.LOCAL_MODEL, error, told=True, exit_code=code)
                    if isinstance(error, OSError):
                        raise QuoteMemError("provider_unavailable",
                                            "Cannot start the local embedding server") from None
                    raise
            return self._port, self._token

    def _supervise(self, server: Path, *arguments: str) -> subprocess.Popen[bytes]:
        supervisor = Path(__file__).with_name("_model_worker.py").resolve()
        return subprocess.Popen(
            [sys.executable, "-I", "-S", str(supervisor), str(server), *arguments],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=server.parent, env={**_environment(), "LLAMA_API_KEY": self._token},
            start_new_session=True,
        )

    def _try(self, server: Path) -> None:
        """Refuse a server this computer cannot run."""
        worker = self._supervise(server)
        try:
            _answer(worker, _TRY_SECONDS)
        finally:
            _stop(worker)

    def _start(self) -> None:
        self._token = secrets.token_hex(32)
        server, weights = local_files(self.files, self._try)
        self._context = context_size(weights)
        size, threads = str(self._context), str(min(os.cpu_count() or 1, 8))
        say("Starting the local embedding model.", error=True)
        service_log.phase("model_starting", told=True)
        # The pooling is the model file's own. ``local_files`` accepts no file without one.
        self._worker = self._supervise(
            server, "-m", str(weights), "--alias", self.files.model, "--host", "127.0.0.1",
            "--port", "0", "--embedding", "--no-webui", "--no-slots", "--parallel", "1",
            "-c", size, "-b", size, "-ub", size,
            "--threads", threads, "--threads-batch", threads, "--no-warmup",
        )
        self._cleanup = weakref.finalize(self, _stop, self._worker)
        self._port = _answer(self._worker,
                             _START_SECONDS + weights.stat().st_size / _LOAD_BYTES_PER_SECOND)

    def _fit(self, client: httpx.Client, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Cut a text to what the model reads, keeping the model's own closing token.

        Without this the server refuses the whole batch. A token stands for at least one
        byte, so only a text with more bytes than that has to be counted.
        """
        most = self._context - 1  # The server keeps one place free.
        texts = [*payload["input"]]
        for place, text in enumerate(texts):
            if len(text.encode("utf-8")) + _ADDED_TOKENS <= most:
                continue
            counted = client.post(url + "/tokenize", json={"content": text, "add_special": True})
            tokens = counted.raise_for_status().json()["tokens"]
            if len(tokens) > most:
                texts[place] = [*tokens[:most - 1], tokens[-1]]
        return {**payload, "input": texts}

    def send(self, request: httpx.Request, remaining: float | None) -> httpx.Response:
        """Forward only the scrubbed body to the authenticated loopback listener."""
        started = time.monotonic()
        sent = json.loads(request.content)
        if sent.get("model") != self.files.model:
            raise httpx.RemoteProtocolError("Wrong local embedding model")
        if (vectors := self.known(sent["input"])) is not None:
            count = len(vectors)
            return httpx.Response(200, request=request, json={
                "model": self.files.model,
                "data": [{"index": i, "embedding": row} for i, row in enumerate(vectors)],
                "usage": {"prompt_tokens": count, "total_tokens": count}})
        try:
            port, token = self.prepare()
        except QuoteMemError as error:
            # Why, for the person at the terminal. The caller only learns that it failed.
            say(in_words(error), error=True)
            raise httpx.ConnectError("Local embedding server unavailable") from None
        timeout = self.timeout
        if remaining is not None:
            timeout = min(timeout, remaining - (time.monotonic() - started))
        if timeout <= 0:
            raise httpx.ReadTimeout("Embedding deadline expired")
        url = f"http://127.0.0.1:{port}"
        with httpx.Client(trust_env=False, timeout=timeout,
                          headers={"Authorization": f"Bearer {token}"}) as client:
            response = client.post(url + "/v1/embeddings", json=self._fit(client, url, sent))
        return _response(request, 0 if response.is_success else 1, response.content)

    async def send_async(self, request: httpx.Request,
                         remaining: float | None) -> httpx.Response:
        """Run the same bounded request outside the service event loop."""
        return await asyncio.to_thread(self.send, request, remaining)


class _StartFailure(QuoteMemError):
    """A supervisor refusal with the server's exit status, if it started."""

    def __init__(self, reason: str, exit_code: int | None) -> None:
        super().__init__("provider_unavailable", "The local embedding server did not start: "
                         f"{reason}. {OTHER_SERVER}")
        self.exit_code = exit_code


def _answer(worker: subprocess.Popen[bytes], seconds: float) -> int:
    """The supervisor's number. Its refusal is raised with the ways out of it."""
    output = worker.stdout
    assert output is not None
    ready: queue.Queue[bytes] = queue.Queue()
    threading.Thread(target=lambda: ready.put(output.readline()), daemon=True).start()
    try:
        line = ready.get(timeout=seconds).decode("utf-8", "replace").strip()
    except queue.Empty:
        raise QuoteMemError("provider_unavailable", "Local model startup timed out") from None
    if line.isdigit():
        return int(line)
    head, _, reason = line.partition(" ")
    code = int(head.removeprefix("failed:")) if head.startswith("failed:") else None
    raise _StartFailure(reason or "it said nothing", code)
