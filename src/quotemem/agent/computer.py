"""What this computer can run, as the pages of downloadable programs name it."""

from __future__ import annotations

import functools
import os
import platform


@functools.cache
def machine() -> str:
    """The processor architecture: ``x86_64``, ``arm64`` or the system's own name."""
    named = platform.machine().lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(named, named)


@functools.cache
def glibc() -> tuple[int, ...] | None:
    """The version of the GNU C library as (major, minor), or None on a system without it."""
    try:
        named = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (ValueError, OSError, AttributeError):
        return None
    _, _, number = named.partition(" ")
    try:
        return tuple(map(int, number.split(".")[:2]))
    except ValueError:
        return None
