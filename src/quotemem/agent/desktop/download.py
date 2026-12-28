"""The installed app names the download. The verified npm package pins its bytes."""

from __future__ import annotations

import errno
import os
import re
import shutil
import time
from contextlib import suppress
from pathlib import Path
from typing import Final, cast
from urllib.parse import urlsplit

import httpx

from quotemem.agent import downloads
from quotemem.core.platform_files import WorkspaceUnsafe, open_regular_file, validate_private_path
from quotemem.core.request_json import request_json

_ASSETS: Final = Path(__file__).parents[1] / "desktop-assets.json"
_KEYS: Final = {"windows-x64": "win32-x64", "macos-arm64": "darwin-arm64"}
_MAX_SIZE: Final = 1024**3
_MAX_SECONDS: Final = 30 * 60


class NetworkError(Exception):
    """The release could not be downloaded. A later attempt can resume."""


def _record(path: Path) -> dict[str, object]:
    try:
        with os.fdopen(open_regular_file(path, os.O_RDONLY), "rb") as source:
            raw = source.read(4097)
        if len(raw) <= 4096:
            record = request_json(raw)
            if isinstance(record, dict):
                return cast(dict[str, object], record)
    except (FileNotFoundError, RecursionError, ValueError):
        pass
    raise ValueError("Invalid desktop manifest")


def _asset(package: Path, platform: str, version: str) -> downloads.Download:
    if platform not in _KEYS or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid desktop release")
    template = _record(_ASSETS).get(_KEYS[platform])
    if not isinstance(template, str) or template.count("{version}") != 2:
        raise ValueError("Unknown desktop asset")
    url = template.replace("{version}", version)
    parts = urlsplit(url)
    name = parts.path.rsplit("/", 1)[-1]
    if (parts.scheme != "https" or parts.netloc != "github.com" or parts.query or parts.fragment
            or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(zip|dmg)", name)):
        raise ValueError("Invalid desktop URL")
    entry = _record(package / "desktop.json").get(name)
    if not isinstance(entry, dict):
        raise ValueError("Missing desktop asset")
    fields = cast(dict[str, object], entry)
    size, digest = fields.get("size"), fields.get("sha256")
    if (type(size) is not int or not 0 < size <= _MAX_SIZE or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("Invalid desktop size or digest")
    return downloads.Download(name, size, digest, (downloads.github(url),))


def fetch(package: Path, directory: Path, platform: str, version: str) -> Path:
    """Resume the named release in the caller's private directory and return its verified path.

    Raises:
        ValueError: Invalid release metadata or checksum.
        NetworkError: No usable response before the deadline.
        OSError: Unsafe files, insufficient disk space or an I/O error.
    """
    item = _asset(package, platform, version)
    path = directory / item.name
    try:
        for file in (path, downloads.partial(path)):
            with suppress(FileNotFoundError):
                validate_private_path(file)
        if downloads.matches(path, item):
            return path
        if shutil.disk_usage(directory).free < downloads.missing(path, item):
            raise OSError(errno.ENOSPC, "No room for the desktop download")
        deadline = time.monotonic() + _MAX_SECONDS
        downloads.fetch(item, path, cancelled=lambda: time.monotonic() >= deadline)
    except WorkspaceUnsafe:
        raise PermissionError("Unsafe desktop download path") from None
    except downloads.DownloadError as error:
        if error.problem == downloads.Problem.CHECKSUM:
            raise ValueError("Desktop checksum mismatch") from None
        raise NetworkError from None
    except (httpx.HTTPError, httpx.InvalidURL, ImportError, ValueError):
        # A proxy configuration error can contain credentials.
        raise NetworkError from None
    return path
