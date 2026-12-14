"""Opt-in, pinned local embedding bundles. Only this module knows the release layout."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Final, Literal, cast

import httpx
from pydantic import BaseModel

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory

RELEASE: Final = "embedding-v1.0.1"
BASE: Final = f"https://github.com/Haidass/Haidass_rs/releases/download/{RELEASE}/"
BLOCK: Final = 1024 * 1024


class Asset(BaseModel):
    file: str
    bytes: int
    sha256: str


class Bundle(BaseModel):
    precision: Literal["int4", "int8"]
    dimensions: int
    sha256: str
    parts: list[Asset]
    files: dict[str, str]


class Catalog(BaseModel):
    engines: dict[str, Asset]
    models: dict[str, Bundle]


def catalog() -> Catalog:
    return Catalog.model_validate_json(Path(__file__).with_name("embeddings.json").read_bytes())


def target() -> str:
    system, arch = platform.system(), platform.machine().lower()
    if system == "Darwin" and arch == "arm64":
        return "macos-arm64"
    if system in ("Windows", "Linux") and arch in ("amd64", "x86_64"):
        return system.lower() + "-x86_64"
    raise QuoteMemError("provider_unavailable",
                        "Local embeddings support Apple Silicon, Linux x64 and Windows x64")


def _verified(path: Path, expected: str) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def _download(asset: Asset, path: Path) -> None:
    """Download one immutable part, resuming a short transfer on the next attempt."""
    if _verified(path, asset.sha256):
        return
    partial = path.with_suffix(path.suffix + ".partial")
    if partial.is_symlink() or (partial.exists() and partial.stat().st_size >= asset.bytes):
        partial.unlink()
    offset = partial.stat().st_size if partial.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with httpx.stream("GET", BASE + asset.file, headers=headers, follow_redirects=True,
                      timeout=90) as reply:
        reply.raise_for_status()
        if reply.status_code == 200:
            offset = 0
        elif reply.headers.get("content-range", "") != (
            f"bytes {offset}-{asset.bytes - 1}/{asset.bytes}"
        ):
            raise ValueError("Unexpected release byte range")
        with partial.open("ab" if offset else "wb") as stream:
            for chunk in reply.iter_bytes(BLOCK):
                offset += len(chunk)
                if offset > asset.bytes:
                    raise ValueError("Oversized release asset")
                stream.write(chunk)
    if offset != asset.bytes or not _verified(partial, asset.sha256):
        partial.unlink(missing_ok=True)
        raise ValueError("Release asset checksum mismatch")
    partial.replace(path)


def _unpack(directory: Path, bundle: Bundle) -> None:
    if all(_verified(directory / name, digest) for name, digest in bundle.files.items()):
        return
    archive = directory / "bundle.zip"
    if not _verified(archive, bundle.sha256):
        parts: list[Path] = []
        for part in bundle.parts:
            path = directory / part.file
            _download(part, path)
            parts.append(path)
        if len(parts) == 1:
            parts[0].replace(archive)
        else:
            archive.unlink(missing_ok=True)
            with archive.open("xb") as out:
                for path in parts:
                    with path.open("rb") as stream:
                        shutil.copyfileobj(stream, out, BLOCK)
                    path.unlink()
        if not _verified(archive, bundle.sha256):
            archive.unlink(missing_ok=True)
            raise ValueError("Bundle checksum mismatch")
    # Only copy explicitly pinned members. Never interpret paths or modes from a ZIP.
    with zipfile.ZipFile(archive) as source, tempfile.TemporaryDirectory(dir=directory) as temp:
        for name, digest in bundle.files.items():
            staged = Path(temp) / name
            with source.open(name) as src, staged.open("xb") as dest:
                shutil.copyfileobj(src, dest, BLOCK)
            if not _verified(staged, digest):
                raise ValueError("Invalid bundled file")
        for name in bundle.files:
            (Path(temp) / name).replace(directory / name)
    archive.unlink()


def install(model: str) -> tuple[Path, Path, Bundle]:
    """Ensure only the selected model and host engine exist in the per-user cache."""
    assets = catalog()
    if model not in assets.models:
        raise QuoteMemError("schema_invalid", "Unknown local embedding model")
    bundle = assets.models[model]
    asset = assets.engines[target()]
    home = Path.home() / ".quotemem"
    root = home / "embeddings" / RELEASE
    directory = root / model
    try:
        for folder in (home, root.parent, root, directory):
            ensure_private_directory(folder)
        binary = root / asset.file
        with _install_lock(root):
            _download(asset, binary)
            if os.name != "nt":
                binary.chmod(0o700)
            _unpack(directory, bundle)
        return binary, directory, bundle
    except (OSError, ValueError, KeyError, httpx.HTTPError, zipfile.BadZipFile) as exc:
        raise QuoteMemError(
            "provider_unavailable",
            "Local embedding install failed. Check GitHub access, disk space and checksums, "
            "then run setup again. No remote embedding fallback was used.",
        ) from exc


class _install_lock:
    """A process lock released by the OS on exit, including interrupted downloads."""

    def __init__(self, root: Path):
        self.path = root / "install.lock"

    def __enter__(self) -> None:
        self.stream = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_EX)
        except BaseException:
            self.stream.close()
            raise

    def __exit__(self, *args: object) -> None:
        self.stream.close()


class Engine:
    """One persistent, authenticated child per service. The child also exits on pipe EOF."""

    def __init__(self, model: str):
        binary, directory, bundle = install(model)
        self.model = model
        self.token = secrets.token_urlsafe(32)
        self.process = subprocess.Popen(
            [str(binary), "serve", "--model-dir", str(directory), "--precision", bundle.precision,
             "--weights", str(directory / "model.himg"), "--truncate"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items()
                 if k.upper() in {"SYSTEMROOT", "TMP", "TEMP", "TMPDIR"}},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        timer = threading.Timer(60, self.process.kill)
        timer.start()
        try:
            assert self.process.stdin is not None and self.process.stdout is not None
            self.process.stdin.write((self.token + "\n").encode())
            self.process.stdin.flush()
            hello = cast(dict[str, object], json.loads(self.process.stdout.readline(4096)))
            url = str(hello["base_url"])
            if (not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1", url)
                    or hello["model"] != model or hello["dimensions"] != bundle.dimensions):
                raise ValueError("Unexpected local engine handshake")
            self.url = url
        except BaseException:
            self.close()
            raise
        finally:
            timer.cancel()

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        if self.process.stdout:
            self.process.stdout.close()


_lock = threading.Lock()
_active: Engine | None = None


@atexit.register
def stop() -> None:
    global _active
    with _lock:
        if _active is not None:
            _active.close()
            _active = None


def start(model: str) -> Engine:
    global _active
    with _lock:
        if _active and _active.process.poll() is None and _active.model == model:
            return _active
        try:
            engine = Engine(model)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise QuoteMemError("provider_unavailable",
                                "The local embedding engine failed to start") from exc
        if _active:
            _active.close()
        _active = engine
        return engine
