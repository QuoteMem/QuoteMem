"""The console files' versioned addresses (standard library only).

Every file of the page is also served under a path that carries one digest of all of them,
``/console/files-<digest>/<name>``. An answer there never changes, so the browser keeps it for a
year and asks for it no more (`IMMUTABLE`): going from one page of the console to another loads
nothing again. A change of any file gives every file a new address.

The pages themselves (``.html``) are not served there. They keep their own addresses and are read
again on each visit, and `versioned_page` points their scripts, styles and images at the
versioned addresses. Modules and styles name each other relatively, so they follow.

An address of an older version is not known any more: it answers 404, and the page that still
asks for it loads itself again (``universe/main.js``).
"""

from __future__ import annotations

import hashlib
import posixpath
from collections.abc import Collection, Mapping
from typing import Final

ROOT: Final = "/console/"
PREFIX: Final = "files-"
"""The first part of a versioned address after `ROOT`, before its digest."""
DIGEST_LENGTH: Final = 20
IMMUTABLE: Final = "private, max-age=31536000, immutable"
"""The ``Cache-Control`` of a versioned address."""
_LINKS: Final = (" src", " href")


def files_digest(files: Mapping[str, bytes]) -> str:
    """One digest over every file's name and bytes, the same for the same files."""
    whole = hashlib.sha256()
    for name in sorted(files):
        whole.update(f"{name}\0{hashlib.sha256(files[name]).hexdigest()}\n".encode())
    return whole.hexdigest()[:DIGEST_LENGTH]


def split(name: str, digest: str) -> tuple[str, bool] | None:
    """The file a path under `ROOT` names, and whether by a versioned address.

    None for a versioned address of another version, or one that names a page.
    """
    head, slash, rest = name.partition("/")
    if not slash or not head.startswith(PREFIX):
        return name, False
    if head != PREFIX + digest or not rest or rest.endswith((".html", "/")):
        return None
    return rest, True


def versioned_page(name: str, data: bytes, names: Collection[str], digest: str) -> bytes:
    """The page `name` with each ``src`` and ``href`` that names one of the files, relative to
    the page, at its versioned address. Links to pages, and links with a fragment, stay."""
    folder = posixpath.dirname(name)
    parts = data.decode("latin-1").split('="')  # each part but the last ends with an attribute
    for at in range(1, len(parts)):
        value, quote, rest = parts[at].partition('"')
        target = posixpath.normpath(posixpath.join(folder, value))
        if (parts[at - 1].endswith(_LINKS) and target in names
                and not target.endswith(".html")):
            parts[at] = f"{ROOT}{PREFIX}{digest}/{target}{quote}{rest}"
    return '="'.join(parts).encode("latin-1")
