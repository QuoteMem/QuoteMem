"""Local embeddings through a persistent model or a user-supplied command.

Both transports receive already scrubbed JSON and a minimal environment.
The manual command starts for each request. The managed server stays warm.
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
from typing import Annotated, Self

import httpx
from pydantic import BaseModel, Field, FiniteFloat, TypeAdapter, ValidationError

from quotemem.agent.model_cache import LOCAL_MODEL, ModelSource, verified_files
from quotemem.core.errors import QuoteMemError

COMMAND_ENV = "QUOTEMEM_EMBED_COMMAND"
_HAIDASS = "haidass-embed"
_HAIDASS_SUBCOMMAND = "embed"
_ARGV = TypeAdapter(list[Annotated[str, Field(min_length=1)]])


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
        if COMMAND_ENV not in environment:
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
        try:
            workers = int(environment.get("QUOTEMEM_EMBED_WORKERS", "1"))
        except ValueError:
            workers = 0
        if not 1 <= workers <= 20:
            raise QuoteMemError("schema_invalid", "QUOTEMEM_EMBED_WORKERS must be 1 to 20")
        return cls(tuple(args), timeout, workers)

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
        raise httpx.ReadError("Embedding command failed")
    sent = json.loads(request.content)
    try:
        reply = _Reply.model_validate_json(output, strict=True)
    except ValidationError:
        raise httpx.RemoteProtocolError("Invalid embedding reply") from None
    size = len(sent["input"])
    if (reply.model != sent["model"] or len(reply.data) != size
            or {item.index for item in reply.data} != set(range(size))
            or any(len(row.embedding) != sent["dimensions"] or not any(row.embedding)
                   for row in reply.data)):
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

    def __init__(self, timeout: float, source: ModelSource) -> None:
        self.timeout = timeout
        self.source = source
        self._lock = threading.Lock()
        self._worker: subprocess.Popen[bytes] | None = None
        self._cleanup: Callable[[], object] | None = None
        self._port = 0
        self._token = ""

    def close(self) -> None:
        """Stop and reap the process before returning."""
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        if self._cleanup:
            self._cleanup()
        self._worker = None

    def prepare(self, dimensions: int) -> tuple[int, str]:
        """Start once, after binding validation, before any provider deadline."""
        if dimensions != 1024:
            raise QuoteMemError("workspace_binding_mismatch",
                                "Local Qwen embeddings require 1024 dimensions")
        with self._lock:
            if self._worker is None or self._worker.poll() is not None:
                self._stop()
                try:
                    self._start()
                except OSError:
                    self._stop()
                    raise QuoteMemError("provider_unavailable",
                                        "Cannot start the local embedding server") from None
                except BaseException:
                    self._stop()
                    raise
            return self._port, self._token

    def _start(self) -> None:
        archive, weights = verified_files(self.source)
        supervisor = Path(__file__).with_name("_model_worker.py").resolve()
        self._token = secrets.token_hex(32)
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")
               if key in os.environ}
        env["LLAMA_API_KEY"] = self._token
        child = self._worker = subprocess.Popen(
            [sys.executable, "-I", "-S", str(supervisor), str(archive), str(weights), LOCAL_MODEL],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=archive.parent, env=env, start_new_session=True,
        )
        self._cleanup = weakref.finalize(self, _stop, child)
        output = child.stdout
        assert output is not None
        ready: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=lambda: ready.put(output.readline()), daemon=True).start()
        try:
            line = ready.get(timeout=120).strip()
        except queue.Empty:
            raise QuoteMemError("provider_unavailable", "Local model startup timed out") from None
        if not line or not 0 < int(line) <= 65535:
            raise QuoteMemError("provider_unavailable", "Local embedding server failed to start. "
                                "Check system libraries and available memory")
        self._port = int(line)

    def send(self, request: httpx.Request, remaining: float | None) -> httpx.Response:
        """Forward only the scrubbed body to the authenticated loopback listener."""
        started = time.monotonic()
        sent = json.loads(request.content)
        if sent.get("model") != LOCAL_MODEL or sent.get("dimensions") != 1024:
            raise httpx.RemoteProtocolError("Wrong local embedding model or dimensions")
        try:
            port, token = self.prepare(1024)
        except QuoteMemError:
            raise httpx.ConnectError("Local embedding server unavailable") from None
        timeout = self.timeout
        if remaining is not None:
            timeout = min(timeout, remaining - (time.monotonic() - started))
        if timeout <= 0:
            raise httpx.ReadTimeout("Embedding deadline expired")
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            response = client.post(
                f"http://127.0.0.1:{port}/v1/embeddings", content=request.content,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
        return _response(request, 0 if response.is_success else 1, response.content)

    async def send_async(self, request: httpx.Request,
                         remaining: float | None) -> httpx.Response:
        """Run the same bounded request outside the service event loop."""
        return await asyncio.to_thread(self.send, request, remaining)
