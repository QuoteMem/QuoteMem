"""Local Qwen3 embedding inference over the haidass-embed JSON CLI."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import anyio
import httpx

HAIDASS_BASE_URL = "https://haidass.agent-route.invalid/v1"
_DEFAULT_TIMEOUT = 120.0
_ENGINE_ENV = ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR")

type Precision = Literal["bf16", "int8"]


def _engine_env() -> dict[str, str]:
    # The engine needs neither the host token nor any upstream provider credentials.
    return {name: os.environ[name] for name in _ENGINE_ENV if name in os.environ}


@dataclass(frozen=True)
class HaidassEmbedding:
    """One local checkpoint. Only one inference process at a time uses its weights."""

    executable: str
    model_dir: Path
    precision: Precision
    int8_file: Path | None = None
    _busy: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def model(self) -> str:
        return f"qwen3-embedding-4b-{self.precision}"

    def _command(self) -> list[str]:
        command = [
            self.executable, "embed", "--model-dir", str(self.model_dir),
            "--precision", self.precision,
        ]
        if self.int8_file is not None:
            command.extend(("--int8-file", str(self.int8_file)))
        return command

    def send(self, request: httpx.Request, timeout: float | None) -> httpx.Response:
        """Run one bounded synchronous request, including its wait for the weights."""
        seconds = _DEFAULT_TIMEOUT if timeout is None else max(0, timeout)
        deadline = time.monotonic() + seconds
        if not self._busy.acquire(timeout=seconds):
            raise _timed_out(request)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _timed_out(request)
            result = subprocess.run(
                self._command(), input=request.content, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=_engine_env(), timeout=remaining, check=False,
            )
        except subprocess.TimeoutExpired:
            raise _timed_out(request) from None
        except OSError:
            raise _unavailable(request) from None
        finally:
            self._busy.release()
        return _reply(request, result)

    async def send_async(self, request: httpx.Request, timeout: float | None) -> httpx.Response:
        """Run one cancellable request using the same lock as synchronous inference."""
        seconds = _DEFAULT_TIMEOUT if timeout is None else max(0, timeout)
        try:
            with anyio.fail_after(seconds):
                while not self._busy.acquire(blocking=False):
                    await anyio.sleep(0.05)
                try:
                    result = await anyio.run_process(
                        self._command(), input=request.content, stderr=subprocess.DEVNULL,
                        env=_engine_env(), check=False,
                    )
                finally:
                    self._busy.release()
        except TimeoutError:
            raise _timed_out(request) from None
        except OSError:
            raise _unavailable(request) from None
        return _reply(request, result)


def _timed_out(request: httpx.Request) -> httpx.ReadTimeout:
    return httpx.ReadTimeout("The Haidass embedding engine timed out", request=request)


def _unavailable(request: httpx.Request) -> httpx.ConnectError:
    return httpx.ConnectError("Could not start the Haidass embedding engine", request=request)


def _reply(
    request: httpx.Request, result: subprocess.CompletedProcess[bytes],
) -> httpx.Response:
    if result.returncode:
        # Engine diagnostics can contain paths or input text.
        return httpx.Response(502, request=request, json={"error": {
            "code": "haidass_engine_failed", "message": "The Haidass embedding engine failed",
        }})
    return httpx.Response(200, content=result.stdout, request=request,
                          headers={"content-type": "application/json"})
