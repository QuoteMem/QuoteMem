"""Per-reader parity between the confirm's older readers and the kernel, by ids only.

Each older reader of a confirm says whether it found something left readable. A reader is
covered by the kernel on a confirm when it found nothing, or when the kernel is not clear
either. A reader may be deleted only when it is covered on every confirm of the corpus and of
the live runs. The rows name the plan, the reader and two booleans; they hold no text.

Rows go to the ``quotemem.forget_kernel.parity`` logger and, when ``QUOTEMEM_KERNEL_PARITY``
names a file, to that file as JSON lines.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from enum import StrEnum, auto
from typing import Final

LOG: Final = logging.getLogger("quotemem.forget_kernel.parity")
ENV_FILE: Final = "QUOTEMEM_KERNEL_PARITY"
_WRITE_LOCK: Final = threading.Lock()


class Reader(StrEnum):
    """The confirm's older readers."""

    LEFT_TOLD = auto()
    LEFT_SHOWN = auto()
    LEFT_REWORDED = auto()
    LEFT_NAMED = auto()
    TIED_LEFT = auto()
    HELD_LEFT = auto()
    HELD_DUE = auto()
    LEFT_VERBATIM = auto()
    LEFT_RESTATING = auto()
    CONFIRM_SWEPT = auto()
    MEMORY_SWEPT = auto()


@dataclass(frozen=True, slots=True)
class ParityRow:
    """One reader on one confirm."""

    plan_ref: str
    reader: str
    reader_left: bool
    kernel_clear: bool

    @property
    def covered(self) -> bool:
        """Whether the kernel covers what the reader found."""
        return not self.reader_left or not self.kernel_clear


_NOTES: ContextVar[dict[Reader, bool] | None] = ContextVar("kernel_parity_notes", default=None)


def enabled() -> bool:
    """Whether parity rows are written."""
    return bool(os.environ.get(ENV_FILE)) or LOG.isEnabledFor(logging.INFO)


@contextmanager
def collecting() -> Iterator[dict[Reader, bool]]:
    """Collect the readers' answers of the confirm this context runs."""
    notes: dict[Reader, bool] = {}
    token = _NOTES.set(notes)
    try:
        yield notes
    finally:
        _NOTES.reset(token)


def note(reader: Reader, left: bool) -> bool:
    """Record one reader's answer for the running confirm; returns it unchanged."""
    notes = _NOTES.get()
    if notes is None:
        notes = dict[Reader, bool]()
        _NOTES.set(notes)
    notes[reader] = notes.get(reader, False) or left
    return left


def noted() -> dict[Reader, bool]:
    """The answers recorded so far in this context."""
    return dict(_NOTES.get() or {})


def taken() -> dict[Reader, bool]:
    """The answers recorded so far in this context, which starts afresh."""
    found = noted()
    _NOTES.set(None)
    return found


def report(plan_ref: str, notes: dict[Reader, bool], kernel_clear: bool) -> list[ParityRow]:
    """Write one row per reader that answered; the rows."""
    rows = [ParityRow(plan_ref, reader.value, left, kernel_clear)
            for reader, left in sorted(notes.items())]
    path = os.environ.get(ENV_FILE)
    for row in rows:
        LOG.info("forget kernel parity plan=%s reader=%s reader_left=%s kernel_clear=%s",
                 row.plan_ref, row.reader, row.reader_left, row.kernel_clear)
    if path and rows:
        with _WRITE_LOCK, open(path, "a", encoding="utf-8") as sink:
            for row in rows:
                sink.write(json.dumps(asdict(row), sort_keys=True) + "\n")
    return rows


def report_verdict(plan_ref: str, clear: bool, remains: list[tuple[str, str, str, int]]) -> None:
    """Write the kernel's verdict for a plan to the parity file: ids, surfaces, kinds, counts."""
    path = os.environ.get(ENV_FILE)
    if not path:
        return
    row = {"plan_ref": plan_ref, "kernel_clear": clear,
           "remains": [list(remain) for remain in remains]}
    with _WRITE_LOCK, open(path, "a", encoding="utf-8") as sink:
        sink.write(json.dumps(row, sort_keys=True) + "\n")
