"""Fetch the official CPU server and Qwen weights into a private, resumable cache."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import cycle
from pathlib import Path
from time import monotonic, sleep
from typing import Final

import httpx

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import exclusive_owner, open_private_file

LOCAL_PROVIDER: Final = "local"
LOCAL_MODEL = "quotemem-qwen3-0.6b-q8-v1"
_BUILD = "b13304"
_RELEASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{_BUILD}/"
_WEIGHTS = "Qwen3-Embedding-0.6B-Q8_0.gguf"
_RESERVE = 256 * 1024**2  # Unpacked server, its libraries and working space.
_DOWNLOAD_SECONDS: Final = 25 * 60  # Leave 5 minutes of the desktop check for startup and probes.


@dataclass(frozen=True)
class Artifact:
    """One immutable upstream download, identified independently of the network."""

    name: str
    url: str
    size: int
    sha256: str


_MODEL = Artifact(
    _WEIGHTS,
    "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/"
    "370f27d7550e0def9b39c1f16d3fbaa13aa67728/" + _WEIGHTS,
    639150592, "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439",
)
_BUILDS = {
    ("linux", "arm64"): ("ubuntu-arm64.tar.gz", 19809353,
                         "4b7fc8c3cc08d5d9afbdc7036ad7e79e1dce1c2cfd4e0717d083b8bc7ca5a882"),
    ("linux", "x86_64"): ("ubuntu-x64.tar.gz", 24341592,
                          "d7de277f65d7238fd8751d9e784e20a87e6db1b2c89204f0d042378ad310c805"),
    ("darwin", "arm64"): ("macos-arm64.tar.gz", 17586324,
                          "6c4d5ed3789979c6fc1849fea865f81e1bb3cc076eda7c2dfeb5b8a00e27f769"),
    ("win32", "x86_64"): ("win-cpu-x64.zip", 27307322,
                          "8faafd3b3c02daf102bfcfba21714a6299b1d71511fea34f28cf6c262e90dead"),
}


class ModelSource(StrEnum):
    """The user's choice of download site for the same pinned Qwen file."""

    HUGGING_FACE = "huggingface"
    MODEL_SCOPE = "modelscope"

    def weights(self) -> Artifact:
        if self is ModelSource.HUGGING_FACE:
            return _MODEL
        return replace(_MODEL, url="https://modelscope.cn/models/Qwen/"
                       "Qwen3-Embedding-0.6B-GGUF/resolve/master/" + _MODEL.name)


def server_build() -> Artifact:
    """Select an official binary for the running Python architecture."""
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    build = _BUILDS.get((sys.platform, arch))
    if build is None:
        raise QuoteMemError("provider_unavailable", "Local embeddings need Apple silicon, "
                            "Windows x64 or Linux x64/arm64")
    suffix, size, digest = build
    name = f"llama-{_BUILD}-bin-{suffix}"
    return Artifact(name, _RELEASE + name, size, digest)


def _matches(path: Path, artifact: Artifact) -> bool:
    try:
        with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
            return (os.fstat(stream.fileno()).st_size == artifact.size
                    and hashlib.file_digest(stream, "sha256").hexdigest() == artifact.sha256)
    except FileNotFoundError:
        return False


def _partial(path: Path) -> Path:
    return path.with_name(path.name + ".part")


def _download(client: httpx.Client, artifact: Artifact, path: Path, deadline: float) -> None:
    part = _partial(path)
    with os.fdopen(open_private_file(part, os.O_RDWR | os.O_CREAT), "r+b") as stream:
        offset = stream.seek(0, os.SEEK_END)
        if offset > artifact.size:
            offset = stream.truncate(0)
        if offset < artifact.size:
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise httpx.TimeoutException("Download time expired")
            with client.stream("GET", artifact.url, headers=headers,
                               timeout=min(90, remaining)) as response:
                response.raise_for_status()
                expected = f"bytes {offset}-{artifact.size - 1}/{artifact.size}"
                if response.status_code == 200:
                    # The server ignored Range. Consume the prefix again without
                    # overwriting or truncating the bytes already on disk.
                    skip = offset
                elif (response.status_code != 206
                      or response.headers.get("Content-Range") != expected):
                    raise QuoteMemError("provider_unavailable", "Unexpected model download range")
                else:
                    skip = 0
                for chunk in response.iter_bytes():  # As it arrives, so a break loses nothing.
                    if skip:
                        skipped = min(skip, len(chunk))
                        chunk = chunk[skipped:]
                        skip -= skipped
                    if stream.tell() + len(chunk) > artifact.size:
                        raise QuoteMemError("provider_unavailable", "Model download too large")
                    stream.write(chunk)
                    if monotonic() >= deadline:
                        raise httpx.TimeoutException("Download time expired")
                if stream.tell() != artifact.size:
                    raise httpx.ReadError("Incomplete model download")
    if not _matches(part, artifact):
        part.unlink()
        raise QuoteMemError("provider_unavailable", "Model download failed SHA-256. Retry setup")
    os.replace(part, path)


def _notice(message: str) -> None:
    """Keep progress separate from the check's JSON. Never print redirect URLs or errors."""
    with suppress(OSError, ValueError):
        print(message, file=sys.stderr, flush=True)


def _fetch(client: httpx.Client, path: Path, sites: dict[str, Artifact], deadline: float) -> None:
    """Resume from the same partial file at each source of these pinned bytes."""
    delay = 5
    for site, artifact in cycle(sites.items()):
        if monotonic() >= deadline:
            break
        _notice(f"Downloading {artifact.name} from {site}.")
        try:
            return _download(client, artifact, path, deadline)
        except httpx.HTTPError:
            remaining = deadline - monotonic()
            if remaining <= delay:
                break
            held = _partial(path).stat().st_size
            _notice(f"Download interrupted. Kept {held:,} bytes. Retrying in {delay}s.")
            sleep(delay)
            delay = min(60, 2 * delay)
    raise QuoteMemError("provider_unavailable", f"Could not download {path.name} within "
                        f"{_DOWNLOAD_SECONDS // 60} minutes. Check access to "
                        f"{' and '.join(sites)} and retry to resume with quotemem check.")


def verified_files(source: ModelSource = ModelSource.HUGGING_FACE) -> tuple[Path, Path]:
    """Check both pins at every launch. A good cache requires no network access."""
    root = Path.home() / ".quotemem-models"
    server = server_build()
    weights = source.weights()
    sites = {"ModelScope": ModelSource.MODEL_SCOPE.weights()}
    if source is ModelSource.HUGGING_FACE:
        sites = {"Hugging Face": weights, **sites}
    try:
        with exclusive_owner(root):
            missing = [item for item in (server, weights) if not _matches(root / item.name, item)]
            needed = _RESERVE
            for item in missing:
                part = _partial(root / item.name)
                size = part.stat().st_size if part.exists() else 0
                needed += item.size - (size if size <= item.size else 0)
            if shutil.disk_usage(root).free < needed:
                raise QuoteMemError("provider_unavailable",
                                    f"Local embeddings need {needed:,} free bytes")
            if missing:
                deadline = monotonic() + _DOWNLOAD_SECONDS
                _notice(f"Local model setup allows {_DOWNLOAD_SECONDS // 60} minutes for "
                        "downloads. If interrupted, run quotemem check to resume.")
                with httpx.Client(follow_redirects=True,
                                  headers={"Accept-Encoding": "identity"}) as client:
                    for item in missing:
                        _fetch(client, root / item.name,
                               sites if item is weights else {"GitHub": server}, deadline)
        return root / server.name, root / weights.name
    except (OSError, httpx.HTTPError):
        raise QuoteMemError(
            "provider_unavailable", "Cannot prepare local embeddings. "
            "Check disk space and cache permissions, then retry to resume.",
        ) from None
