"""The files local embeddings run on: a llama.cpp server and a GGUF embedding model.

Unless the person names their own, both are pinned public files that are downloaded once
into ``~/.quotemem-models``, a private folder shared by every store: the CPU build of
llama.cpp from GitHub, and Qwen3 Embedding 0.6B from Hugging Face or ModelScope.

- ``QUOTEMEM_LOCAL_MODEL`` names another GGUF file. Its header must state how the model
  pools, which is what tells an embedding model from a chat model. A store is bound to the
  model's bytes, not to the file's name or place.
- ``QUOTEMEM_LOCAL_SERVER`` names another ``llama-server`` program, for a computer whose
  system libraries are too old for the pinned build.

One process downloads at a time. Another that needs the files waits for it.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from quotemem.agent import computer, downloads
from quotemem.agent.downloads import Download, Progress, Source
from quotemem.agent.gguf import Pooling, read_header
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError, SettingsRefused
from quotemem.core.platform_files import exclusive_owner, open_private_file
from quotemem.core.settings_table import TABLE, start_value
from quotemem.core.terminal import say

LOCAL_PROVIDER: Final = "local"
LOCAL_MODEL: Final = "quotemem-qwen3-0.6b-q8-v1"
MODEL_ENV: Final = TABLE["local_model"].variables[0]
SERVER_ENV: Final = TABLE["local_server"].variables[0]
PROGRESS_FILE: Final = "download.json"
"""In the shared folder while a file is downloaded: its ``Progress``, written every second. The
setup page and ``quotemem start`` read it, whichever process downloads."""
_BUILD: Final = "b13304"
_RELEASE: Final = f"https://github.com/ggml-org/llama.cpp/releases/download/{_BUILD}/"
_WEIGHTS: Final = "Qwen3-Embedding-0.6B-Q8_0.gguf"
_WEIGHTS_SHA256: Final = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
_RESERVE: Final = 256 * 1024**2  # Unpacked server, its libraries and working space.
_PATIENCE: Final = 300.0
"""Seconds without a new byte before a download gives up."""
_SAY_SECONDS: Final = 10.0
_WRITE_SECONDS: Final = 1.0
_LOOK_SECONDS: Final = 0.5
_MIN_GLIBC: Final = (2, 38)
"""What the pinned Linux builds were linked against."""
_CONTEXT: Final = 2048
"""The most tokens of one text a local model reads, if it can read that many. A stored
sentence is far shorter. The time for a long search text grows faster than its length: the
pinned model took 10 s for 2,000 tokens on eight busy cores and 100 s for 8,000."""
_MAX_NAME: Final = 60
OTHER_SERVER: Final = (
    f"You can instead install a compatible llama.cpp and set {SERVER_ENV} to its llama-server, or "
    "run any OpenAI-compatible embedding server and set QUOTEMEM_EMBED_BASE_URL to it")

_BUILDS: Final = {
    ("linux", "arm64"): ("ubuntu-arm64.tar.gz", 19809353,
                         "4b7fc8c3cc08d5d9afbdc7036ad7e79e1dce1c2cfd4e0717d083b8bc7ca5a882"),
    ("linux", "x86_64"): ("ubuntu-x64.tar.gz", 24341592,
                          "d7de277f65d7238fd8751d9e784e20a87e6db1b2c89204f0d042378ad310c805"),
    ("darwin", "arm64"): ("macos-arm64.tar.gz", 17586324,
                          "6c4d5ed3789979c6fc1849fea865f81e1bb3cc076eda7c2dfeb5b8a00e27f769"),
    ("win32", "x86_64"): ("win-cpu-x64.zip", 27307322,
                          "8faafd3b3c02daf102bfcfba21714a6299b1d71511fea34f28cf6c262e90dead"),
}
_HUGGING_FACE: Final = Source(
    "Hugging Face", "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/"
    "370f27d7550e0def9b39c1f16d3fbaa13aa67728/" + _WEIGHTS, None)
_MODEL_SCOPE: Final = Source(
    "ModelScope", "https://modelscope.cn/models/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/master/"
    + _WEIGHTS, None)


class ModelSource(StrEnum):
    """Which site the pinned model comes from first."""

    HUGGING_FACE = "huggingface"
    MODEL_SCOPE = "modelscope"


def model_download(source: ModelSource) -> Download:
    """The pinned model. Only the choice of Hugging Face falls back to the other site."""
    sources = ((_MODEL_SCOPE,) if source is ModelSource.MODEL_SCOPE
               else (_HUGGING_FACE, _MODEL_SCOPE))
    return Download(_WEIGHTS, 639150592, _WEIGHTS_SHA256, sources)


def server_download() -> Download:
    """The official build of the pinned server for this computer.

    Raises:
        QuoteMemError: ``provider_unavailable`` when none runs here.
    """
    build = _BUILDS.get((sys.platform, computer.machine()))
    if build is None:
        raise QuoteMemError("provider_unavailable", "The local embedding server is built for "
                            "Apple silicon, Windows x64 and Linux x64 or arm64. " + OTHER_SERVER)
    if sys.platform == "linux":
        found = computer.glibc()
        if found is None or found < _MIN_GLIBC:
            has = f"glibc {'.'.join(map(str, found))}" if found else "no glibc"
            raise QuoteMemError(
                "provider_unavailable", f"This Linux has {has}, and the local embedding server "
                f"needs {'.'.join(map(str, _MIN_GLIBC))} or newer. " + OTHER_SERVER)
    suffix, size, digest = build
    name = f"llama-{_BUILD}-bin-{suffix}"
    return Download(name, size, digest, (downloads.github(_RELEASE + name),))


@dataclass(frozen=True, slots=True)
class LocalFiles:
    """What the person chose. None stands for the pinned file.

    Attributes:
        model: The name the store is bound to.
        weights: The person's own GGUF file.
        server: The person's own ``llama-server``.
        source: Where the pinned model comes from first.
    """

    model: str = LOCAL_MODEL
    weights: Path | None = None
    server: Path | None = None
    source: ModelSource = ModelSource.HUGGING_FACE
    cache: Path | None = None
    cancel: Callable[[], bool] | None = None

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> LocalFiles:
        """Read the three settings, and the header and digest of the person's own model.

        Raises:
            QuoteMemError: ``schema_invalid`` naming the setting and what is wrong with it.
        """
        weights = _own_file(environment, "local_model", "a GGUF embedding model")
        return cls(model=LOCAL_MODEL if weights is None else _identity(weights), weights=weights,
                   server=_own_file(environment, "local_server", "a llama-server program"),
                   source=ModelSource(start_value("local_model_source", environment)))


def _own_file(environment: Mapping[str, str], setting: str, what: str) -> Path | None:
    if not (value := start_value(setting, environment)):
        return None
    name = TABLE[setting].variables[0]
    try:
        path = Path(value).expanduser()
        if path.is_absolute() and stat.S_ISREG(path.stat().st_mode):
            return path
    except FileNotFoundError:
        raise SettingsRefused((setting,),
                              f"{name} names a missing file. Check the full path") from None
    except (OSError, RuntimeError, ValueError):
        raise SettingsRefused((setting,), f"Check the path and permissions of {name}") from None
    raise SettingsRefused((setting,), f"{name} needs the full path of {what}")


def _identity(weights: Path) -> str:
    try:
        status = weights.stat()
        return _named(weights, status.st_size, status.st_mtime_ns)
    except QuoteMemError:
        raise
    except (OSError, ValueError):
        raise SettingsRefused(
            ("local_model",), f"{MODEL_ENV} names a file that is not a readable GGUF model",
        ) from None


@functools.lru_cache(maxsize=8)
def _named(weights: Path, _size: int, _changed: int) -> str:
    """The model's own name with the start of its digest, or ``LOCAL_MODEL`` for the same bytes.

    Read again when the file changes.
    """
    header = read_header(weights)
    if header.pooling not in (Pooling.MEAN, Pooling.CLS, Pooling.LAST):
        raise QuoteMemError(
            "schema_invalid", f"{MODEL_ENV} names a model that does not say how it embeds text, so "
            "it is most likely a chat or reranking model. Choose an embedding model")
    with open(weights, "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest == _WEIGHTS_SHA256:
        return LOCAL_MODEL
    plain = "".join(c if c.isascii() and (c.isalnum() or c in ".-") else "-"
                    for c in (header.name or weights.stem).lower())
    return "-".join([*filter(None, plain[:_MAX_NAME].split("-")), digest[:12]])


def context_size(weights: Path) -> int:
    """How many tokens of one text the server is started to read."""
    return min(read_header(weights).context or _CONTEXT, _CONTEXT)


# Progress ------------------------------------------------------------------------------------
class _Teller:
    """Says how the downloads into ``root`` go: a line now and then, and ``PROGRESS_FILE``."""

    def __init__(self, root: Path) -> None:
        self.path = root / PROGRESS_FILE
        self.said = self.written = float("-inf")
        self.shown: tuple[str, str, bool, bool] | None = None

    def __call__(self, progress: Progress) -> None:
        shown = (progress.name, progress.source, progress.retry_in is None,
                 progress.received == progress.size)
        now = time.monotonic()
        if shown != self.shown:
            self.shown, self.said, self.written = shown, float("-inf"), float("-inf")
        if now - self.said >= _SAY_SECONDS:
            self.said = now
            say(progress.sentence(), error=True)  # Apart from the check's JSON on stdout.
            service_log.phase("model_downloading", told=True,
                              percent=100 * progress.received // max(1, progress.size))
        if now - self.written >= _WRITE_SECONDS:
            self.written = now
            self._write(progress)

    def _write(self, progress: Progress) -> None:
        """Leave out one update rather than stop the download."""
        new = self.path.with_name(self.path.name + ".new")
        with suppress(OSError, QuoteMemError):
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            with open(open_private_file(new, flags), "w", encoding="utf-8") as stream:
                json.dump({**asdict(progress), "text": progress.sentence()}, stream)
            os.replace(new, self.path)

    def close(self) -> None:
        with suppress(OSError):
            self.path.unlink(missing_ok=True)


def _changed(root: Path) -> float | None:
    """When ``PROGRESS_FILE`` was last written, or None without one."""
    try:
        return (root / PROGRESS_FILE).stat().st_mtime
    except OSError:
        return None


# The cache -----------------------------------------------------------------------------------
def local_files(chosen: LocalFiles, runs: Callable[[Path], None]) -> tuple[Path, Path]:
    """The server and the weights, downloading what is missing.

    Both pins are checked at every launch, and that the person's own model is still the one the
    store is bound to. A complete cache needs no network. A new server is handed to ``runs``
    before the much larger model is fetched, so a computer that cannot run it says so early.
    While another process holds the folder, this one waits for as long as that download moves.

    Raises:
        QuoteMemError: ``provider_unavailable`` with what to do.
    """
    server = None if chosen.server else server_download()
    weights = None if chosen.weights else model_download(chosen.source)
    if chosen.weights and _identity(chosen.weights) != chosen.model:
        raise QuoteMemError(
            "provider_unavailable", f"The file that {MODEL_ENV} names is no longer {chosen.model}. "
            "Put that file back, or restart QuoteMem and rebuild the store for the new model")
    root = chosen.cache or Path.home() / ".quotemem-models"
    paths = (chosen.server or root / (server.name if server else ""),
             chosen.weights or root / _WEIGHTS)
    if server is None and weights is None:
        return paths
    news, since = _changed(root), time.monotonic()
    while True:
        try:
            with exclusive_owner(root):
                _download(root, server, weights, paths, runs, chosen.cancel)
            return paths
        except QuoteMemError as error:
            if error.code != "workspace_locked":
                raise
        except OSError:
            raise QuoteMemError(
                "provider_unavailable", "Cannot prepare local embeddings. "
                "Check disk space and cache permissions, then retry to resume.",
            ) from None
        if (seen := _changed(root)) != news:
            news, since = seen, time.monotonic()
        if time.monotonic() - since > _PATIENCE:
            raise QuoteMemError("provider_unavailable", "Another QuoteMem program has held the "
                                "local model's folder for too long. Stop it, then try again")
        time.sleep(_LOOK_SECONDS)


def _download(root: Path, server: Download | None, weights: Download | None,
              paths: tuple[Path, Path], runs: Callable[[Path], None],
              cancel: Callable[[], bool] | None = None) -> None:
    """Fetch what is missing or damaged. The caller owns ``root``."""
    missing = [(item, path) for item, path in zip((server, weights), paths, strict=True)
               if item is not None and not downloads.matches(path, item)]
    needed = _RESERVE + sum(downloads.missing(path, item) for item, path in missing)
    if shutil.disk_usage(root).free < needed:
        raise QuoteMemError("provider_unavailable",
                            f"Local embeddings need {needed:,} free bytes")
    teller = _Teller(root)
    try:
        for item, path in missing:
            if item is weights:
                runs(paths[0])
            if cancel is None:
                downloads.fetch(item, path, report=teller, patience=_PATIENCE)
            else:
                downloads.fetch(item, path, report=teller, patience=_PATIENCE, cancelled=cancel)
    except downloads.DownloadError as error:
        sites = " and ".join(error.sources)
        raise QuoteMemError(
            "provider_unavailable",
            f"What {sites} sent was not the expected file. Check the network and run "
            "quotemem check again" if error.problem is downloads.Problem.CHECKSUM else
            f"Nothing new came from {sites} for {_PATIENCE / 60:.0f} minutes. The bytes received "
            "are kept. Check the network, then run quotemem check to go on") from None
    finally:
        teller.close()
