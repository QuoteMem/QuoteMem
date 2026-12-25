"""Readers of command-line words that several commands take (``type=`` of argparse)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Final

MAX_WAIT_SECONDS: Final = 1_000_000
"""The longest wait a command takes: beyond any use, and within what a socket can be told."""


def wait_seconds(text: str) -> float:
    """How long to wait, in seconds."""
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not 0 < value <= MAX_WAIT_SECONDS:  # NaN is neither
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a number of seconds above 0 and at most {MAX_WAIT_SECONDS}")
    return value


def path_word(text: str) -> Path:
    """A file or folder. An empty word, as of a variable that is not set, names none: as a path
    it would be the current folder."""
    if not text.strip():
        raise argparse.ArgumentTypeError("an empty path names no file or folder")
    return Path(text)
