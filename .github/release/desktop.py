"""Add the tested desktop files' sizes and digests to the release npm tarball."""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path

MANIFEST = "package/desktop.json"
REGISTRY = "https://registry.npmjs.org/quotemem"
MAX_ARCHIVE = 16 << 20
Assets = Mapping[str, Mapping[str, object]]


def published(version: str) -> bytes | None:
    """A rebuild can differ. Only npm can pin the desktop files of an earlier run."""
    try:
        with urllib.request.urlopen(f"{REGISTRY}/{version}", timeout=30) as response:
            integrity = json.load(response)["dist"]["integrity"]
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    url = f"{REGISTRY}/-/quotemem-{version}.tgz"
    with urllib.request.urlopen(url, timeout=60) as response:
        archive: bytes = response.read(MAX_ARCHIVE + 1)
    digest = base64.b64encode(hashlib.sha512(archive).digest()).decode()
    if len(archive) > MAX_ARCHIVE or integrity != f"sha512-{digest}":
        raise ValueError("npm integrity check failed")
    return archive


def _assets(archive: bytes) -> Assets:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        info = tar.getmember(MANIFEST)
        if not info.isfile() or info.size > 1024:
            raise ValueError("Invalid published desktop.json")
        source = tar.extractfile(info)
        if source is None:
            raise ValueError("Missing published desktop.json")
        return json.load(source)


def finalize(dist: Path, version: str, built: Assets, existing: bytes | None) -> None:
    """Preserve all packed files and refuse any difference from a published archive."""
    files = (f"QuoteMem-{version}-windows-x64.zip", f"QuoteMem-{version}-macos-arm64.dmg")
    assets = built if existing is None else _assets(existing)
    if set(assets) != set(files):
        raise ValueError("Expected both desktop files for this release")
    for name, details in assets.items():
        size, digest = details.get("size"), details.get("sha256")
        if (set(details) != {"size", "sha256"} or type(size) is not int or not 0 < size <= 2**30
                or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError(f"Invalid size or SHA-256 for {name}")

    npm = dist / f"quotemem-{version}.tgz"
    data = io.BytesIO(gzip.decompress(npm.read_bytes()))
    content = (json.dumps(assets, sort_keys=True) + "\n").encode()
    with tarfile.open(fileobj=data, mode="a") as tar:
        if any(member.name.casefold() == MANIFEST for member in tar):
            raise ValueError("Input package already contains desktop.json")
        info = tarfile.TarInfo(MANIFEST)
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))

    result = gzip.compress(data.getvalue(), compresslevel=9, mtime=0)
    if existing is not None and result != existing:
        raise ValueError("Built package differs from the published npm package")
    if len(result) > MAX_ARCHIVE:
        raise ValueError("The npm archive exceeds the release size limit")
    npm.write_bytes(result)
    sums_file = dist / "SHA256SUMS"
    # The build's list was checked before this step. Only the npm archive has changed since.
    distributions = [line[66:] for line in sums_file.read_text("ascii").splitlines()]
    with sums_file.open("w", encoding="ascii", newline="\n") as sums:
        for name in distributions:
            with (dist / name).open("rb") as source:
                sums.write(f"{hashlib.file_digest(source, 'sha256').hexdigest()}  {name}\n")
        for name in files:
            sums.write(f"{assets[name]['sha256']}  {name}\n")


if __name__ == "__main__":
    version = os.environ["VERSION"]
    previous = published(version)
    finalize(Path("dist"), version, {
        f"QuoteMem-{version}-windows-x64.zip": {
            "size": int(os.environ["WINDOWS_SIZE"]), "sha256": os.environ["WINDOWS_SHA256"],
        },
        f"QuoteMem-{version}-macos-arm64.dmg": {
            "size": int(os.environ["MACOS_SIZE"]), "sha256": os.environ["MACOS_SHA256"],
        },
    }, previous)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"existing={str(previous is not None).lower()}\n")
