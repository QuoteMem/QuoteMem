"""What the program tells the person at the terminal, in sentences.

The log of the service takes no sentence (`quotemem.core.service_log`), and while a service
runs the process's own output is replaced, so that a stray ``print`` leaves no text. This
module keeps the two real streams for what a person is meant to read: the answer of a command,
why a start failed and how to repair it, how the download of the local model goes, the code of
a cloud approval. Nothing written here enters the log or a report. The lines the log repeats
there go through a thread of their own (`Echo`).

Names and texts of others stand in what is said: a user's name, a folder, a message. A terminal
acts on some characters, so `say` and `notice` write those as escapes, and a name that must not
break its line goes through `printable`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from queue import SimpleQueue
from typing import Final, TextIO

__all__ = ["Echo", "notice", "printable", "replaced", "say", "stream"]

_kept: tuple[TextIO | None, TextIO | None] | None = None

_ESCAPED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
"""Characters a terminal may act on or that break a line: control and format characters
(escape sequences, bidirectional overrides), surrogates, private and unassigned code
points, and line or paragraph separators."""
_NO_ASCII_LETTER: Final = re.compile(r"[^ -~]")
_NAMED_ESCAPES: Final[Mapping[str, str]] = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


def printable(text: str) -> str:
    """``text`` with every character of `_ESCAPED_CATEGORIES` written as an escape.

    Stored text is untrusted: a user turn can carry terminal escape sequences (one
    writes the clipboard, one hides text) or newlines that forge listing lines. Spaces of every
    script stay as they are.
    """
    if text.isprintable():
        return text
    return "".join(
        character if unicodedata.category(character) not in _ESCAPED_CATEGORIES
        else _NAMED_ESCAPES.get(character) or (
            f"\\x{ord(character):02x}" if ord(character) < 0x100
            else f"\\u{ord(character):04x}" if ord(character) < 0x10000
            else f"\\U{ord(character):08x}")
        for character in text)


def stream(*, error: bool = False) -> TextIO | None:
    """The person's output or error stream; None when the process was given none."""
    if _kept is not None:
        return _kept[1 if error else 0]
    return sys.stderr if error else sys.stdout


@contextmanager
def replaced(output: TextIO, error: TextIO) -> Iterator[None]:
    """Let ``output`` and ``error`` take the process's prints; `stream` keeps the real ones."""
    global _kept
    before, shown = _kept, (sys.stdout, sys.stderr)
    _kept = before or shown
    sys.stdout, sys.stderr = output, error
    try:
        yield
    finally:
        sys.stdout, sys.stderr = shown
        _kept = before


def say(text: str, *, error: bool = False) -> bool:
    """Write one text and its line end; False when the stream is broken. The line breaks of
    ``text`` stay; every other character a terminal acts on is written as an escape."""
    target = stream(error=error)
    if target is None:
        return True
    try:
        target.write("\n".join(printable(line) for line in text.split("\n")) + "\n")
        target.flush()
    except (OSError, ValueError):
        return False
    return True


def notice(value: object, *, error: bool = False) -> None:
    """Write one JSON value as a line; a broken stream takes nothing (`say` tells).

    A file or a program reads ASCII. A terminal shows the letters it can, so that a person
    reads the name of a folder as it is. What neither can show stays JSON.
    """
    target = stream(error=error)
    encoding = (target.encoding if target is not None and target.isatty() else None) or "ascii"

    def shown(found: re.Match[str]) -> str:
        letter = found[0]
        if letter.isprintable() and letter.encode(encoding, "ignore"):
            return letter
        return "\\u007f" if letter == "\x7f" else json.dumps(letter)[1:-1]

    say(_NO_ASCII_LETTER.sub(shown, json.dumps(value, ensure_ascii=False)), error=error)


class Echo:
    """Lines that repeat at the output stream what already stands elsewhere, written by a
    thread of its own: a terminal that stands still, or a pipe nobody reads, holds up nobody
    who tells one.

    Args:
        most: How many lines wait for the terminal; the ones that come then are left out.
    """

    def __init__(self, most: int = 1000) -> None:
        self._most = most
        self._closed = False
        self._waiting: SimpleQueue[str | threading.Event | None] = SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="quotemem-echo", daemon=True)
        self._thread.start()

    def tell(self, line: str) -> None:
        """Hand on one line of ASCII; never waits."""
        if self._waiting.qsize() < self._most:
            self._waiting.put(line)

    def flush(self, seconds: float) -> None:
        """Wait until the lines told so far are written, at most ``seconds``."""
        written = threading.Event()
        self._waiting.put(written)
        written.wait(seconds)

    def close(self, seconds: float) -> None:
        """Write what waits, for at most ``seconds``; what still waits then is left out."""
        self._waiting.put(None)
        self._thread.join(seconds)
        self._closed = True

    def _run(self) -> None:
        while (told := self._waiting.get()) is not None and not self._closed:
            if isinstance(told, str):
                _write_past_the_buffer(told)
            else:
                told.set()


def _write_past_the_buffer(line: str) -> None:
    """Write one line into the descriptor of the output stream: an interpreter that ends while
    a thread holds the lock of the stream's buffer aborts."""
    target = stream()
    if target is None:
        return
    try:
        descriptor = target.fileno()
    except (OSError, ValueError):
        say(line)
        return
    data = (line + os.linesep).encode("ascii", "backslashreplace")
    try:
        while data:
            data = data[os.write(descriptor, data):]
    except OSError:
        pass  # The stream is broken: the line stands where it came from.
